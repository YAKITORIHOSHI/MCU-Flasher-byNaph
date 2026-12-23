"""Lite's Secret Keys window: the main app's Local, Global and Cloud Keys, opened as the main app opens them.

With an account signed in, or a Secret Keys password on this computer, every opening asks for that password
first. Otherwise Local and Global Keys open at once and Cloud Keys asks to sign in on the Cloud tab.
An account that does not answer never locks Local and Global Keys: only the Cloud tab waits for it.
Cloud Keys are a wallet that builds never read; "add_from_cloud" copies one to Local or Global Keys.
Each request answers with one "secret_keys" event that describes the whole window.
"""
from __future__ import annotations

import queue
import threading

SCOPES = (("local", "Local Keys"), ("global", "Global Keys"), ("cloud", "Cloud Keys"))
HINTS = {
    "local": "Only this sketch can use these keys. They are encrypted in its hidden build folder and work "
             "only on this computer.",
    "global": "Every sketch on this computer can use these keys, e.g. your Wi-Fi name and password.",
    "cloud": "Your MCU Flasher account keeps these keys like a wallet, on every computer you sign in on. "
             "Builds don't use them directly: add one to Local Keys or Global Keys with Add from Cloud. "
             "Signing out removes them from this computer only.",
}
USAGE = ("Use a key by its name. C++: WiFi.begin(WIFI_SSID, WIFI_PASSWORD); with no #include. "
         "MicroPython: from secret_keys import WIFI_SSID. Values never enter the sketch's files.")
ACTIONS = frozenset(("open", "retry", "unlock", "set_password", "skip", "scope", "store", "remove", "close",
                     "add_from_cloud", "priority"))
UNREACHABLE = "Cloud Keys could not reach your account"


def _keys():
    from main.core import secret_keys  # The engine's module: isolation points it at the main app's keys.
    return secret_keys


def _gate_texts(keys):
    length = f"{keys.MIN_PASSWORD} to {keys.MAX_PASSWORD} characters"
    return {  # mode: title, text, password fields, button
        "checking": ("Opening Secret Keys…", "", 0, ""),
        "retry": ("Secret Keys could not reach your account", "", 0, "Try again"),
        "enter": ("Enter your Secret Keys password",
                  "Forgot it? Enter your MCU Flasher account password instead (this needs the internet).",
                  1, "Unlock"),
        "create": ("Create your Secret Keys password",
                   f"Secret Keys will ask for it every time it opens, on every computer you sign in on. "
                   f"Use {length}.", 2, "Create password"),
        "change": ("Change your Secret Keys password?",
                   f"You opened Secret Keys with your account password. Choose a new Secret Keys password "
                   f"({length}), or keep the one you have.", 2, "Change password"),
    }


class LiteKeys:
    """Requests run one at a time, in order, off the command loop: account checks may wait on the network."""

    def __init__(self, output, cloud, sketch):
        self.output = output
        self.cloud = cloud
        self.sketch = sketch  # () -> this window's open sketch folder, or None
        self.scope = "local"
        self.unlocked = False
        self.gate = "checking"
        self.open_check = ""  # The password check that opened it; "" when it opened with no account.
        self.cloud_problem = ""  # Why the account did not answer at this opening; Local and Global still open.
        self._requests = queue.Queue()
        self._thread = None

    def request(self, request):
        if str(request.get("action", "")) not in ACTIONS:
            raise ValueError("Unknown Secret Keys request")
        self._requests.put(dict(request))
        if self._thread is None:
            self._thread = threading.Thread(target=self._serve, name="LiteKeys", daemon=True)
            self._thread.start()

    def _serve(self):
        while True:
            request = self._requests.get()
            try:
                view = getattr(self, "_" + request["action"])(request)
            except Exception as error:  # A store or account problem shows in the window.
                message = str(error) or "Secret Keys could not finish. Try again."
                if not self.unlocked and self.gate == "checking":
                    self.gate = "retry"  # Opening failed: offer Try again, never a spinner that waits forever.
                try:
                    view = self.view(message, True)
                    if self.gate == "retry" and "gate" in view and not self.cloud_problem:
                        view["gate"]["title"] = "Secret Keys could not open"
                except Exception:
                    # The window itself could not be read: answer anyway, so it never waits on a spinner,
                    # and keep the problem in the window rather than the Build monitor.
                    view = {"unlocked": False, "scope": self.scope, "status": message, "problem": True,
                            "scopes": [{"id": scope, "label": label} for scope, label in SCOPES],
                            "gate": {"mode": "retry", "title": "Secret Keys could not open", "text": message,
                                     "fields": 0, "button": "Try again", "skip": False}}
                    self.unlocked, self.gate = False, "retry"
            self.output.send("secret_keys", view)

    # Opening -------------------------------------------------------------------------------------

    def _account(self):
        try:
            return self.cloud.account()
        except Exception:  # No Cloud in this copy, or it could not restore its session.
            return None

    def _open(self, _request=None):
        self.unlocked, self.open_check, self.gate, self.cloud_problem = False, "", "checking", ""
        keys = _keys()
        service = self._account()
        if service is not None:
            try:
                keys.refresh_cloud(service)
            except Exception as error:
                failure = str(error) or "Your account did not answer."
            else:
                failure = None
            if keys.cached_password(service.account_id):
                self.gate = "enter"
                return self.view("" if failure is None else
                                 "Your account did not answer, so only your Secret Keys password opens it now.")
            if failure is None:
                self.gate = "create"
                return self.view()
            # Cloud Keys wait for the account; Local and Global Keys are this computer's and open now.
            self.cloud_problem = failure
            self._enter()
            return self.view("" if self.scope == "cloud" else
                             f"{UNREACHABLE}, so Cloud Keys are not open. Local and Global Keys work as usual.")
        if keys.cached_password():
            self.gate = "enter"
            return self.view("You are signed out, so only your Secret Keys password opens it.")
        return self._enter()

    _retry = _open

    def _unlock(self, request):
        keys, password = _keys(), str(request.get("password", ""))
        if not password:
            return self.view("Enter your Secret Keys password.", True)
        service = self._account()
        if keys.password_matches(password, keys.cached_password(service.account_id if service else None)):
            return self._enter()
        if service is None:
            return self.view("Wrong password.", True)
        try:
            matched = service.verify_account_password(password)
        except Exception as error:
            return self.view(f"Wrong password. Your account password could not be checked: {error}", True)
        if not matched:
            return self.view("Wrong password.", True)
        self.gate = "change"  # Opened with the account password: offer a new Secret Keys password.
        return self.view()

    def _set_password(self, request):
        keys = _keys()
        new, again = str(request.get("password", "")), str(request.get("again", ""))
        problem = keys.password_problem(new)
        if problem:
            return self.view(problem, True)
        if new != again:
            return self.view("The two passwords do not match.", True)
        service = self._account()
        if service is None:
            return self.view("Sign in on the Cloud tab first.", True)
        keys.set_password(service, new)
        return self._enter()

    def _skip(self, _request):
        return self._enter() if self.gate == "change" else self.view()

    def _enter(self):
        service = self._account()
        self.unlocked = True
        self.open_check = _keys().cached_password(service.account_id if service else None)
        return self.view()

    def _close(self, _request):
        self.unlocked, self.open_check, self.gate = False, "", "checking"  # The next opening asks again.
        self.cloud_problem = ""
        return self.view()

    # Keys ----------------------------------------------------------------------------------------

    def _scope(self, request):
        scope = str(request.get("scope", ""))
        if scope not in dict(SCOPES):
            raise ValueError("Unknown Secret Keys list")
        self.scope = scope
        if scope == "cloud" and self.unlocked and not self.cloud_problem:
            service = self._account()
            if service is not None and self.open_check != _keys().cached_password(service.account_id):
                return self._open()  # Opened with no account (or another one's password): this account's opens it.
            if service is not None:
                self.output.send("secret_keys", self.view("Working with your Cloud Keys…"))
                _keys().refresh_cloud(service)
        return self.view()

    def _store(self, request):
        keys = _keys()
        name = str(request.get("name", "")).strip()
        value = str(request.get("value", ""))
        type_ = str(request.get("type") or keys.DEFAULT_TYPE)
        problem = keys.name_problem(name) or keys.value_problem(type_, value)
        if problem:
            return self.view(problem, True)
        where = dict(SCOPES)[self.scope]
        taken = any(row[0] == name for row in self._rows())
        if taken and name != str(request.get("editing", "")) and request.get("replace") is not True:
            return {**self.view(f"{name} already exists in {where}. Do you want to replace it?"), "confirm": name}
        if self.scope == "cloud":
            service = self._signed_in()
            keys.store_cloud(service, name, value, type_)
        else:
            keys.store(self.scope, name, value, self._sketch_for_scope(), type_)
        return {**self.view(f"Saved {name} in {where}."), "saved": True}

    def _remove(self, request):
        keys = _keys()
        name = str(request.get("name", "")).strip()
        if not name:
            return self.view("Choose a key to delete.", True)
        if self.scope == "cloud":
            keys.remove_cloud(self._signed_in(), name)
        else:
            keys.remove(self.scope, name, self._sketch_for_scope())
        return {**self.view(f"Deleted {name} from {dict(SCOPES)[self.scope]}."), "saved": True}

    def _cloud_open(self):
        """The account's Cloud Keys are open here: signed in, and opened with that account's password."""
        service = self._account()
        return bool(service is not None and self.open_check
                    and self.open_check == _keys().cached_password(service.account_id))

    def _add_from_cloud(self, request):
        keys = _keys()
        names = [str(name) for name in request.get("names") or ()]
        if self.scope == "cloud" or not self._cloud_open():
            return self.view("Open Cloud Keys with your account's Secret Keys password first.", True)
        where = dict(SCOPES)[self.scope]
        existing = {row[0] for row in self._rows()}
        taken = [name for name in names if name in existing]
        replace = request.get("replace")  # None until the question below is answered.
        if taken and replace is None:
            one = len(taken) == 1
            return {**self.view(f"{', '.join(taken)} already exist{'s' if one else ''} in {where}. "
                                f"Do you want to replace {'it' if one else 'them'}?"),
                    "confirm": taken[0] if one else f"{len(taken)} keys", "confirm_from_cloud": names}
        kept = [] if replace else taken
        added, problems = [], []
        for name in names:
            if name in kept:
                continue
            try:
                keys.copy_from_cloud(self.scope, name, self._sketch_for_scope())
                added.append(name)
            except keys.SecretKeyError as error:
                problems.append(str(error))  # The other keys are still added.
        said = [f"Added {', '.join(added)} from Cloud Keys to {where}."] if added else []
        said += [f"{name} was kept as it was." for name in kept]
        return {**self.view(" ".join(said + problems), bool(problems)), "saved": bool(added)}

    def _priority(self, request):
        scope = str(request.get("scope", ""))
        _keys().set_priority(self.sketch(), scope)
        return self.view(f"This sketch now uses {dict(SCOPES)[scope]} for a name that both have.")

    def _signed_in(self):
        service = self._account()
        if service is None:
            raise RuntimeError("Sign in on the Cloud tab to use Cloud Keys.")
        return service

    def _sketch_for_scope(self):
        if self.scope != "local":
            return None
        sketch = self.sketch()
        if sketch is None:
            raise RuntimeError("Open a sketch to keep keys for it.")
        return sketch

    def _rows(self):
        keys = _keys()
        if self.scope == "local":
            sketch = self.sketch()
            return keys.entries("local", sketch) if sketch is not None else []
        if self.scope == "cloud":
            return keys.entries("cloud") if self._account() is not None else []
        return keys.entries("global")

    def view(self, status="", problem=False):
        """The whole window: the password gate while locked, else the open list and its keys."""
        keys = _keys()
        view = {"unlocked": self.unlocked, "scope": self.scope, "status": status, "problem": bool(problem),
                "scopes": [{"id": scope, "label": label} for scope, label in SCOPES]}
        if not self.unlocked:
            title, text, fields, button = _gate_texts(keys)[self.gate]
            view["gate"] = {"mode": self.gate, "title": title, "text": text, "fields": fields, "button": button,
                            "skip": self.gate == "change"}
            return view
        sketch = self.sketch()
        hint = HINTS[self.scope]
        if self.scope == "local":
            hint = f"Sketch {sketch.name}. {hint}" if sketch is not None else "Open a sketch to keep keys for it."
        signed_in = self.scope != "cloud" or self._account() is not None
        if not signed_in:
            hint = "Sign in on the Cloud tab to use Cloud Keys."
        cloud_problem = self.cloud_problem if self.scope == "cloud" and signed_in else ""
        if cloud_problem:  # This opening could not reach the account: only this tab waits for it.
            view.update(hint="", usage=USAGE, signed_in=True, usable=False, rows=[], types=[],
                        default_type=keys.DEFAULT_TYPE, cloud_problem=cloud_problem,
                        cloud_problem_title=UNREACHABLE, cloud_add=False, cloud_keys=[])
            return view
        priority = ""  # The list that wins a name both have; empty where there is nothing to choose.
        if sketch is not None and self.scope != "cloud":
            try:
                priority = keys.priority(sketch)
            except keys.SecretKeyError:
                pass  # The sketch's key file cannot be read; Local Keys says so.
        cloud_add, cloud_keys = self.scope != "cloud" and self._cloud_open(), []
        if cloud_add:
            try:
                cloud_keys = [{"name": name, "label": keys.type_label(type_)}
                              for name, type_, _value in keys.entries("cloud")]
            except (keys.SecretKeyError, OSError):
                cloud_keys = []
        try:
            rows = self._rows()
        except (keys.SecretKeyError, OSError) as error:
            rows, status, problem = [], status or str(error), True
            view.update(status=status, problem=True)
        view.update(hint=hint, usage=USAGE, signed_in=signed_in,
                    usable=signed_in and (self.scope != "local" or sketch is not None),
                    rows=[{"name": name, "type": type_, "label": keys.type_label(type_), "value": value}
                          for name, type_, value in rows],
                    types=[{"id": type_, "label": keys.type_label(type_)}
                           for type_ in (*keys.CPP_TYPES, *("py:" + name for name in keys.PY_TYPES))],
                    default_type=keys.DEFAULT_TYPE, cloud_add=cloud_add, cloud_keys=cloud_keys,
                    priority=priority)
        return view
