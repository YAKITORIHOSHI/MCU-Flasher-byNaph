#!/usr/bin/env python3
"""Hardware-free integration checks in owned disposable Lite fixtures."""
from __future__ import annotations
from contextlib import nullcontext
import hashlib
import importlib.util
import json
import os
import queue
import shutil
import threading
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import psutil  # Load the native backend before host-policy fixtures change sys.platform.

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from isolation import child_setup, environment
from worker import (ORIGINAL, Worker, _first_root_file, snapshot_engine, snapshot_sources, project_source_inventory,
                    read_project_sources, host_check, hold_lock, live_workers, try_lock)


class Recorder:
    def __init__(self):
        self.events = []

    def send(self, event, data=None):
        self.events.append((event, data))


def verify_cloud(check, worker, base):
    """The Open sketch dialog's Cloud tab, worker side, against a stand-in account: no network or keyring."""
    import cloud as lite_cloud
    from main.core.cloud_sketch_service import LINK_NAME, CloudLocalConflict, CloudNameConflict, _root_snapshot, _source_hashes
    downloads = base / "cloud-downloads"
    working = downloads / "Cloud" / "MCU" / "Rover"
    pulls, uploads = [], []

    class Account:
        configured = True
        is_authenticated = True
        account_info = {"uid": "u1", "email": "maker@example.com"}
        secure_storage_status = (False, "fixture vault")

        def list_sketches(self):
            return [{"id": "s1", "name": "Rover", "revision": 2, "updated_at": 1765360800000, "file_count": 1,
                     "language": "Standard Arduino"}]

        def working_directory(self, sketch_id, name, simulator=None):
            working.mkdir(parents=True, exist_ok=True)
            return working

        def local_copy_state(self, root, sketch_id):
            link = json.loads((Path(root) / LINK_NAME).read_text(encoding="utf-8"))
            return link.get("sha256") != _source_hashes(_root_snapshot(root)), link["revision"] < 2

        def pull_project(self, sketch_id, destination=None):
            pulls.append(Path(destination))
            (Path(destination) / "Rover.ino").write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
            return Path(destination)

        def upload_project(self, root, **options):
            uploads.append(options)
            if not options.get("duplicate"):
                raise CloudNameConflict(root, "Rover", [{"id": "s1", "name": "Rover", "revision": 2}])
            return {"name": "Rover (1)"}

    output = Recorder()
    source = [None]
    tab = lite_cloud.LiteCloud(output, downloads, lambda: source[0], service=Account())

    def ask(**request):
        output.events.clear()
        tab.request({**request, "id": 41})  # The window numbers every request in "id", as send() does.
        deadline = time.monotonic() + 10
        while not any(event == "cloud" for event, _ in output.events) and time.monotonic() < deadline:
            time.sleep(.01)
        return dict(output.events)

    with patch.object(worker.cloud, "request") as routed:
        worker.api.is_busy = True
        worker.dispatch({"cmd": "cloud", "action": "list"})
        worker.api.is_busy = False
    check(routed.call_count == 1, "Cloud requests reach their own thread even while an action runs")
    listed = ask(action="state")["cloud"]
    check(listed["signed_in"] and [row["name"] for row in listed["sketches"]] == ["Rover"]
          and listed["sketches"][0]["detail"].endswith("· 1 file"), "the Cloud tab lists the account's sketches")
    opened = ask(action="open", sketch="s1")
    check(pulls == [working] and opened.get("cloud:open") == {"path": str(working)},
          "a Cloud sketch without a copy here downloads into the main app's Cloud folder and opens")
    link = {"schema": 1, "uid": "u1", "sketch_id": "s1", "provider": "fixture", "revision": 1, "files": ["Rover.ino"],
            "sha256": _source_hashes(_root_snapshot(working))}
    (working / LINK_NAME).write_text(json.dumps(link), encoding="utf-8")
    with patch.object(lite_cloud, "_open_in_another_window", return_value=False):
        ask(action="open", sketch="s1")
        check(len(pulls) == 2, "an unedited copy behind the Cloud takes the newest revision before it opens")
        (working / "Rover.ino").write_text("void setup() { /* edited here */ }\nvoid loop() {}\n", encoding="utf-8")
        edited = ask(action="open", sketch="s1")
    check(len(pulls) == 2 and "changes that are not in Cloud" in edited["cloud"]["message"]
          and edited.get("cloud:open") == {"path": str(working)}, "an edited copy opens as it is and is never pulled over")
    same_name = working.parent / "Rover (local)"
    with patch.object(tab.service, "working_directory",
                      side_effect=CloudLocalConflict(same_name, "s1", "Rover", "state", 2)):
        kept = ask(action="open", sketch="s1")
    check(len(pulls) == 2 and kept.get("cloud:open") == {"path": str(same_name)}
          and "already saved on this computer" in kept["cloud"]["message"],
          "a same-name sketch on this computer opens instead of being replaced")
    refused = ask(action="upload")["cloud"]
    check(refused["failed"] and "Open a sketch first" in refused["message"] and not uploads,
          "Save to Cloud needs an open sketch")
    source[0] = working
    conflict = ask(action="upload")["cloud"]
    check(conflict["conflict"]["name"] == "Rover" and conflict["conflict"]["matches"][0]["id"] == "s1",
          "Save to Cloud asks before it replaces a Cloud sketch of the same name")
    saved = ask(action="upload", copy=True)["cloud"]
    check(not saved["failed"] and saved["message"] == "Saved Rover (1) to Cloud." and uploads[-1] == {"duplicate": True},
          "Save a copy keeps both Cloud sketches")
    verify_shared(check, lite_cloud, base)


def verify_shared(check, lite_cloud, base):
    """Shared Sketch, worker side, with two people on the stand-in database of direct/verify_shared_sketches.py."""
    place = ROOT.parent / "direct" / "verify_shared_sketches.py"
    spec = importlib.util.spec_from_file_location("verify_shared_sketches", place)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    from main.core.cloud_sketch_service import CloudSketchService
    database, output, tabs = fixture.MemoryDatabase(), Recorder(), {}
    for person in ("owner", "friend"):
        downloads = base / f"shared-{person}"
        service = CloudSketchService(credential_store=fixture.MemoryStore(), transport=database, data_dir=base / f"data-{person}",
                                     source_root_provider=lambda downloads=downloads: downloads)
        service.create_account(f"{person}@example.com", "fixture-password")
        tabs[person] = lite_cloud.LiteCloud(output, downloads, lambda: None, service=service)

    def ask(person, **request):
        output.events.clear()
        tabs[person].request({**request, "id": 41})
        deadline = time.monotonic() + 10
        while not any(event == "cloud" for event, _ in output.events) and time.monotonic() < deadline:
            time.sleep(.01)
        answer = dict(output.events)
        return answer["cloud"], answer.get("cloud:open")

    project = base / "shared-local" / "Blink"
    project.mkdir(parents=True)
    (project / "Blink.ino").write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
    sketch = tabs["owner"].service.upload_project(project)["id"]
    made, _ = ask("owner", action="share", sketch=sketch, uses=1)
    share = made["made"]
    check(share.startswith("mc-flshr-sktch-") and share in made["message"] and made["shares"]["sketch"] == sketch
          and made["shares"]["ids"][0]["detail"].startswith("Used 0 of 1 time"), "an ID for a Cloud sketch is made and listed")
    check("made" not in ask("owner", action="list")[0], "an ID is copied once, when it is made")
    seen, opened = ask("friend", action="shared_look", share=share)
    check(seen["shared"] == {"id": share, "detail": "Blink · 1 file\nThis ID works 1 more time. Opening it takes one."} and not opened,
          "an entered ID shows its sketch before it takes a use")
    done, opened = ask("friend", action="shared_open", share=share)
    folder = base / "shared-friend" / "SHARED" / "Blink"
    check(opened == {"path": str(folder)} and (folder / "Blink.ino").is_file() and not done["shared"],
          "the shared sketch is saved in the SHARED folder and opens")
    used, opened = ask("friend", action="shared_look", share=share)
    check(used["failed"] and "used" in used["message"] and not opened, "an ID that is used up opens nothing")
    wrong, _ = ask("friend", action="shared_look", share="mc-flshr-simul-AbCd2345")
    check(wrong["failed"] and "MCU Simulator" in wrong["message"], "the ID of a simulator project is sent to MCU Simulator")
    stopped, _ = ask("owner", action="unshare", sketch=sketch, share=share)
    check(not stopped["shares"]["ids"] and not ask("owner", action="share", sketch=sketch, uses=0)[0]["failed"],
          "an ID stops, and a permanent one is made")
    refused, _ = ask("owner", action="share", sketch=sketch, uses="many")
    check(refused["failed"], "a share without a count of uses is refused")


def verify_cloud_keys(check, ask, window, secret_keys, sketch, base):
    """An account that does not answer, and Cloud Keys as a wallet added to Local or Global Keys."""
    class Vault:
        account_id, is_authenticated = "account0001", True

        def __init__(self):
            self.data, self.down = {}, False

        def verify_account_password(self, password):
            return False

        def secret_vault(self, method, path="", payload=None):
            if self.down:
                raise RuntimeError("Fixture outage")
            node, parts = self.data, [part for part in path.split("/") if part]
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            if method == "GET":
                for part in parts:
                    node = node.get(part, {})
                return node or None
            if method == "PUT":
                node[parts[-1]] = payload
            elif method == "DELETE":
                node.pop(parts[-1], None)
            return payload

    class SignedIn:
        def account(self):
            return vault

    vault, signed_out = Vault(), window.cloud
    window.cloud = SignedIn()
    secret_keys.forget_cloud()
    try:
        vault.down = True
        ask(action="close")
        window.scope = "global"
        opened = ask(action="open")
        check(opened["unlocked"] and "could not reach your account" in opened["status"] and not opened["cloud_add"]
              and any(row["name"] == "WIFI_SSID" for row in opened["rows"]),
              "an account that does not answer opens Local and Global Keys at once")
        cloud = ask(action="scope", scope="cloud")
        check(cloud["unlocked"] and cloud["cloud_problem"] == "Fixture outage" and cloud["rows"] == []
              and not cloud["usable"], "only the Cloud tab waits for the account, with its reason")
        vault.down = False
        retried = ask(action="retry")
        check(not retried["unlocked"] and retried["gate"]["mode"] == "create",
              "Try again reaches the account, which asks for its Secret Keys password")
        secret_keys.set_password(vault, "open sesame")
        secret_keys.store_cloud(vault, "API_PORT", "443", "py:int")
        ask(action="close")
        window.scope = "global"
        ask(action="open")
        shared = ask(action="unlock", password="open sesame")
        check(shared["cloud_add"] and shared["cloud_keys"] == [{"name": "API_PORT", "label": "int (MicroPython)"}],
              "with Cloud Keys open, Global Keys offers them to add")
        added = ask(action="add_from_cloud", names=["API_PORT"])
        check(added.get("saved") and secret_keys.reveal("global", "API_PORT") == "443"
              and secret_keys.entries("global")[0][:2] == ("API_PORT", "py:int"), "Add from Cloud copies key and type")
        again = ask(action="add_from_cloud", names=["API_PORT"])
        check(again.get("confirm") == "API_PORT" and again.get("confirm_from_cloud") == ["API_PORT"],
              "a taken name asks first")
        ask(action="scope", scope="local")
        ask(action="add_from_cloud", names=["API_PORT"])
        check(secret_keys.reveal("local", "API_PORT", sketch) == "443", "Local Keys add from the cloud too")
        for name, value in (("API_PORT", "8443"), ("API_HOST", "example.test"), ("API_TOKEN", "abc")):
            secret_keys.store_cloud(vault, name, value, "const char*")
        several = {"action": "add_from_cloud", "names": ["API_PORT", "API_HOST"]}
        asked = ask(**several)
        check(asked["confirm"] == "API_PORT" and asked["confirm_from_cloud"] == several["names"]
              and [row["name"] for row in asked["rows"]] == ["API_PORT"], "several keys at once wait for one question")
        kept = ask(**several, replace=False)
        check(secret_keys.reveal("local", "API_PORT", sketch) == "443" and "API_PORT was kept" in kept["status"]
              and secret_keys.reveal("local", "API_HOST", sketch) == "example.test", "Keep it still adds the new ones")
        several["names"].append("API_TOKEN")
        check(ask(**several)["confirm"] == "2 keys", "the question counts the names already taken")
        ask(**several, replace=True)
        check([secret_keys.reveal("local", name, sketch) for name in several["names"]]
              == ["8443", "example.test", "abc"], "Replace adds every chosen key")
        for name in several["names"][1:]:
            secret_keys.remove("local", name, sketch)
        cloud = ask(action="scope", scope="cloud")
        check(not cloud["cloud_add"] and cloud["priority"] == ""
              and ask(action="add_from_cloud", names=["API_PORT"])["problem"], "Cloud Keys itself has no Add from Cloud")
        sources = [sketch / "KeysSketch.ino"]
        sources[0].write_text("int p = API_PORT;\nvoid setup() {}\nvoid loop() {}\n", encoding="utf-8")
        secret_keys.remove("local", "API_PORT", sketch)
        secret_keys.remove("global", "API_PORT")
        check(secret_keys.build_values(sketch, sources) == {}, "builds never read Cloud Keys directly")
        sources[0].write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
    finally:
        window.cloud = signed_out
        secret_keys.forget_cloud()
        (base / "secret-keys-home" / "cloud.json").write_text('{"password": "' + secret_keys._password_check(
            "open sesame", b"0123456789abcdef") + '"}', encoding="utf-8")
        ask(action="close")
        ask(action="open")
        ask(action="unlock", password="open sesame")


def verify_secret_keys(check, worker, base):
    """The Secret Keys window, worker side: the main app's keys in a private key home; no account, no network."""
    import keys as lite_keys
    from main.core import secret_keys
    sketch = base / "KeysSketch"
    sketch.mkdir(parents=True, exist_ok=True)
    (sketch / "KeysSketch.ino").write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")

    class Output:
        def __init__(self):
            self.sent = []

        def send(self, event, data=None):
            self.sent.append((event, data))

    class SignedOut:
        def account(self):
            return None

    with patch.object(secret_keys, "_home", lambda: base / "secret-keys-home"), \
            patch.object(secret_keys, "_computer_key_cache", None):
        window = lite_keys.LiteKeys(Output(), SignedOut(), lambda: sketch)

        def ask(**request):
            return getattr(window, "_" + request["action"])(request)

        opened = ask(action="open")
        check(opened["unlocked"] and opened["scope"] == "local" and opened["rows"] == []
              and opened["hint"].startswith("Sketch KeysSketch."),
              "Secret Keys opens on the sketch's Local Keys with no account and no password")
        refused = ask(action="store", name="PORT", value="eighty", type="int")
        check(refused["problem"] and "whole number" in refused["status"], "a value its type cannot hold is refused")
        saved = ask(action="store", name="PORT", value="8080", type="int")
        check(saved.get("saved") and saved["rows"] == [{"name": "PORT", "type": "int", "label": "int", "value": "8080"}]
              and secret_keys.entries("local", sketch) == [("PORT", "int", "8080")],
              "Lite saves a typed key into the main app's Local Keys")
        asked = ask(action="store", name="PORT", value="9090", type="int")
        check(asked.get("confirm") == "PORT" and not asked.get("saved")
              and secret_keys.reveal("local", "PORT", sketch) == "8080", "a taken name asks before it is replaced")
        ask(action="store", name="PORT", value="9090", type="int", replace=True)
        replaced = secret_keys.reveal("local", "PORT", sketch)
        ask(action="store", name="PORT", value="7070", type="int", editing="PORT")
        check(replaced == "9090" and secret_keys.reveal("local", "PORT", sketch) == "7070",
              "Replace, or saving the key picked from the list, writes the new value")
        shared = ask(action="scope", scope="global")
        ask(action="store", name="WIFI_SSID", value="Workshop")
        check(shared["unlocked"] and shared["usable"] and secret_keys.reveal("global", "WIFI_SSID") == "Workshop",
              "Global Keys save for every sketch on this computer")
        check(shared["priority"] == "local", "a sketch's own key wins a shared name until the sketch says otherwise")
        preferred = ask(action="priority", scope="global")
        check(preferred["priority"] == "global" == secret_keys.priority(sketch) and "Global Keys" in preferred["status"],
              "the sketch can prefer Global Keys for a name both lists have")
        ask(action="priority", scope="local")
        cloud = ask(action="scope", scope="cloud")
        check(not cloud["signed_in"] and not cloud["usable"] and cloud["rows"] == [] and "Cloud tab" in cloud["hint"],
              "signed out, Cloud Keys asks to sign in on the Cloud tab")
        ask(action="scope", scope="local")
        removed = ask(action="remove", name="PORT")
        check(removed["rows"] == [] and secret_keys.entries("local", sketch) == [], "Delete removes the key")
        check(not ask(action="close")["unlocked"], "closing the window locks it for the next opening")
        secret_keys.store("global", "OTHER", "x")
        (base / "secret-keys-home" / "cloud.json").write_text('{"password": "' + secret_keys._password_check(
            "open sesame", b"0123456789abcdef") + '"}', encoding="utf-8")
        gate = ask(action="open")
        check(not gate["unlocked"] and gate["gate"]["mode"] == "enter" and gate["gate"]["fields"] == 1
              and "rows" not in gate, "with a Secret Keys password on this computer, an opening asks for it first")
        wrong = ask(action="unlock", password="wrong one")
        check(not wrong["unlocked"] and wrong["problem"] and wrong["status"] == "Wrong password.",
              "a wrong password keeps the keys hidden")
        check(ask(action="unlock", password="open sesame")["unlocked"], "the right password opens the keys")
        check(ask(action="scope", scope="global")["cloud_add"] is False,
              "signed out, Local and Global Keys have no Add from Cloud")
        verify_cloud_keys(check, ask, window, secret_keys, sketch, base)
        # The worker routes the window's requests to their own thread, which answers with one event.
        probe = Output()
        worker.keys.output = probe
        routed = worker.dispatch({"cmd": "secret_keys", "action": "close"})
        deadline = time.monotonic() + 5
        while not probe.sent and time.monotonic() < deadline:
            time.sleep(.02)
        check(routed is True and [event for event, _data in probe.sent] == ["secret_keys"]
              and probe.sent[0][1]["unlocked"] is False, "the worker answers Secret Keys requests on their own thread")
    try:
        worker.dispatch({"cmd": "secret_keys", "action": "format the disk"})
    except ValueError as error:
        refused_action = str(error)
    else:
        refused_action = ""
    check(refused_action == "Unknown Secret Keys request", "the worker refuses an unknown Secret Keys request")


def verify_code_editor(check, worker, output, base):
    """Every text file of the sketch opens in the code editor, and only its Save changes one."""
    from isolation import writable_here
    source = base / "EditorSketch"
    main = source / "EditorSketch.ino"
    for name, data in ((main.name, b"void setup() {}\r\nvoid loop() {}\r\n"), ("src/h/pins.h", b"#define LED 2\n"),
                       ("README.md", b"# Notes\n"), ("AGENTS.md", b"For the AI\n"), ("log.txt", b"x" * (1024 * 1024 + 1)),
                       ("CLAUDE.md", b"Auto-generated by MCU Flash GUI\n"), ("data/logo.png", b"\x89PNG\0")):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_bytes(data)
    worker.dispatch({"cmd": "project", "path": str(source)})
    files = [data for event, data in output.events if event == "project"][-1]["files"]
    check(files == [main.name, "README.md", "data/logo.png", "src/h/pins.h"],
          "the file list has the user's notes, not the AI's instructions or a text too large to edit")
    check(Path(worker.api.active_file_path).name == main.name, "an action never starts from a note")

    def ask(cmd, name, **request):
        before = len(output.events)
        worker.dispatch({"cmd": cmd, "name": name, **request})
        (answer,) = (data for event, data in output.events[before:] if event == "source")
        return answer, [event for event, _ in output.events[before:]]

    opened, _ = ask("source_open", main.name)
    check(opened["text"] == "void setup() {}\nvoid loop() {}\n" and opened["path"] == str(source), "a file opens")
    check("text" not in ask("source_open", main.name, base=opened["base"])[0], "an unchanged file is not sent again")
    with patch.object(worker, "busy", return_value=True):
        saved, _ = ask("source_save", main.name, base=opened["base"], text="void setup() { }\nvoid loop() {}\n")
    check(saved.get("saved") and main.read_bytes() == b"void setup() { }\r\nvoid loop() {}\r\n",
          "Save works during a build and keeps the file's own line ends")
    saved, events = ask("source_save", main.name, base=saved["base"], text="void setup() {}\nvoid loop() { delay(1); }\n")
    staged = worker.api.sketch_dir_path / main.name
    check(staged.read_bytes() == main.read_bytes() and "project:files" in events and "console:log" not in events,
          "a save reaches the build's own copy at once and quietly")
    with writable_here(source):
        main.write_text("// outside\n", encoding="utf-8")
    conflict, _ = ask("source_save", main.name, base=saved["base"], text="// mine\n")
    check(conflict["conflict"] and conflict["text"] == "// outside\n" and main.read_text() == "// outside\n",
          "Save never overwrites a change made outside Lite")
    check(ask("source_save", main.name, base=conflict["base"], text="// mine\n")[0].get("saved")
          and main.read_text() == "// mine\n", "keeping one's own version saves it")
    with writable_here(source):
        main.unlink()
    conflict, _ = ask("source_save", main.name, base=hashlib.sha256(b"// mine\n").hexdigest(), text="// again\n")
    check(conflict["conflict"] and conflict["text"] is None and not main.exists(), "a deleted file is asked about, too")
    check(ask("source_save", main.name, base=conflict["base"], text="// again\n")[0].get("saved")
          and main.read_text() == "// again\n", "a deleted file can be saved again")
    for cmd, name in (("source_open", "../EditorSketch/AGENTS.md"), ("source_open", "AGENTS.md"), ("source_open", "log.txt"),
                      ("source_open", "data/logo.png"), ("source_save", "README.md"), ("source_save", "../new.ino")):
        check("error" in ask(cmd, name, base="", text="x")[0], f"{cmd} refuses {name}")
    check((source / "README.md").read_text() == "# Notes\n", "a file that was never opened cannot be saved")
    try:
        main.write_text("x", encoding="utf-8")
    except PermissionError:
        check(True, "nothing but Save writes into the sketch")
    else:
        check(False, "nothing but Save writes into the sketch")
    worker.protected.remove(source)  # The fixture deletes it afterwards.


def verify_ai_review(check, worker, output, base):
    """Edits made while the terminal is open wait for Accept or Reject, one change at a time, as in the main app."""
    from isolation import writable_here
    source = base / "ReviewSketch"
    main, header = source / "ReviewSketch.ino", source / "src/h/Pins.h"
    old = "".join(f"line {number}\r\n" for number in range(1, 13))
    for path, text in ((main, old), (header, "#define LED 2\n"), (source / "latin.h", "// caf\xe9\n")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("latin-1"))
    worker.dispatch({"cmd": "project", "path": str(source)})
    worker._stop_source_watch.set()  # This check looks for edits itself.
    worker._source_watch.join(10)

    def outside(path, text):
        """What an AI CLI does: another program writes or deletes a file."""
        with writable_here(source):
            path.unlink() if text is None else path.write_bytes(text.encode("latin-1"))

    def look():
        """The window's edits after they settled: name to edit, and the names that wait."""
        start, edits, deadline = len(output.events), {}, time.monotonic() + 5
        worker._refresh_idle_sources()
        while worker.review.scan() and time.monotonic() < deadline:
            time.sleep(.1)
        for event, data in output.events[start:]:
            if event == "review:edit":
                edits[data["edit"]["name"]] = data["edit"]
        return edits

    def decide(cmd, edit, **request):
        start = len(output.events)
        worker.dispatch({"cmd": f"review_{cmd}", "name": edit["name"], "revision": edit["revision"], **request})
        events = output.events[start:]
        edits = {data["edit"]["name"]: data["edit"] for event, data in events if event == "review:edit"}
        (answer,) = (data for event, data in events if event == "review")
        return edits.get(edit["name"]), answer

    outside(main, old.replace("line 2", "LINE 2"))
    check(not look() and not worker.review.manager.has_any_pending_ai_edits(),
          "with the terminal closed, a save from another editor loads without a question")
    outside(main, old)
    look()
    worker.dispatch({"cmd": "review_watch", "on": True})
    new = old.replace("line 2\r", "LINE 2\r").replace("line 5\r\nline 6\r\n", "").replace("line 9\r\n", "line 9\r\nadded\r\n")
    outside(main, new)
    edit = look()[main.name]
    kinds = [(change["kind"], change["first"], change["last"]) for change in edit["changes"]]
    check(kinds == [("modified", 2, 2), ("removed", 5, 5), ("added", 8, 8)] and edit["changes"][1]["before"] == ["line 5", "line 6"]
          and (edit["added"], edit["modified"], edit["removed"], edit["accepted"]) == (1, 1, 2, 0),
          "an edit names its changed, deleted and added lines, with the deleted text")
    check(edit["base"] == hashlib.sha256(new.encode()).hexdigest(), "an edit names the text on the disk it belongs to")
    for action in ("compile", "upload"):
        try:
            worker.dispatch({"cmd": action})
        except ValueError as exc:
            check(str(exc) == f"{action.capitalize()} waits: accept or reject the AI edit first", f"{action} waits for the decision")
        else:
            check(False, f"{action} waits for the decision")
    rest, answer = decide("accept", edit, change=5)
    check(rest["accepted"] == 1 and [change["kind"] for change in rest["changes"]] == ["modified", "added"]
          and answer["waiting"] == [main.name] and main.read_bytes() == new.encode(),
          "Accept takes one change, writes nothing and leaves the others in review")
    stale, answer = decide("accept", edit)
    check("changed while" in answer["error"] and answer["waiting"] == [main.name], "a decision on an older version is refused")
    worker.dispatch({"cmd": "source_open", "name": main.name})
    start = len(output.events)
    rest, answer = decide("reject", rest)
    kept = old.replace("line 5\r\nline 6\r\n", "")
    texts = [data for event, data in output.events[start:] if event == "source"]
    check(main.read_bytes() == kept.encode() and not answer["waiting"] and texts[-1]["text"] == kept.replace("\r\n", "\n")
          and (worker.api.sketch_dir_path / main.name).read_bytes() == kept.encode(),
          "Reject keeps the accepted change, restores the rest with its line ends and reaches the editor and the build's copy")
    check(not look(), "what Lite restored is not an edit of its own")

    outside(header, None)
    outside(source / "extra.cpp", "int extra;\n")
    outside(source / "latin.h", "// caf\xe9s\n")
    edits = look()
    check(set(edits) == {"extra.cpp", "src/h/Pins.h"}, "new and deleted files wait, too; text the editor cannot show does not")
    gone, extra = edits["src/h/Pins.h"], edits["extra.cpp"]
    check(gone["deleted"] and gone["text"] == "#define LED 2\n" and extra["new"] and extra["changes"][0]["kind"] == "added",
          "a deleted file brings its text, a new one is all added")
    _, answer = decide("reject", gone)
    check(header.read_text() == "#define LED 2\n" and answer["waiting"] == ["extra.cpp"], "Reject brings a deleted file back")
    _, answer = decide("reject", extra)
    check(not (source / "extra.cpp").exists() and not answer["waiting"], "Reject removes a new file")

    outside(header, None)
    _, answer = decide("accept", look()["src/h/Pins.h"])
    check(not header.exists() and not answer["waiting"], "Accept lets a deleted file go")

    # The user's own typing and saving during a review.
    text = kept.replace("line 1\r", "AI 1\r")
    outside(main, text)
    edit = look()[main.name]
    base = hashlib.sha256(text.encode()).hexdigest()
    start = len(output.events)
    worker.dispatch({"cmd": "source_save", "name": main.name, "base": base, "text": text.replace("\r\n", "\n") + "mine\n"})
    edits = [data["edit"] for event, data in output.events[start:] if event == "review:edit"]
    check(edits and edits[-1]["modified"] == 1 and edits[-1]["added"] == 1, "Save during a review adds the user's lines to it")
    outside(main, main.read_bytes().decode() + "late\r\n")
    _, answer = decide("reject", edits[-1])
    check("changed again" in answer["error"] and main.read_bytes().endswith(b"late\r\n"),
          "Reject never drops an edit that nobody has seen yet")
    edit = look()[main.name]
    outside(main, kept)
    check(not look() and not worker.review.manager.has_any_pending_ai_edits(), "an edit the AI takes back leaves the review")

    # Closed before the decision: it still waits next time, unless the file changed since.
    outside(main, text)
    look()
    worker.review.close()
    journals = list((worker.state / "reviews").glob("*.json"))
    check(len(journals) == 1 and not (source / ".mcu_flasher_build_cache/.state").exists()
          and sorted(path.name for path in source.iterdir() if not path.name.startswith(".")) == ["ReviewSketch.ino", "latin.h", "src"],
          "edits that wait are kept in Lite's state, not in the sketch")
    from review import LiteReview
    for change, waiting in ((None, [main.name]), (kept + "other\r\n", [])):
        if change is not None:
            outside(main, change)
        again, notes = Recorder(), []
        LiteReview(worker.state, again, notes.append).open(source)
        check(again.events[-1][1]["waiting"] == waiting and bool(notes) == (change is not None),
              "an undecided edit waits for the next start" if change is None else "a file changed since then is kept as it is")
    outside(main, kept)
    worker.dispatch({"cmd": "review_watch", "on": False})
    look()
    worker.protected.remove(source)  # The fixture deletes it afterwards.
    worker._stop_source_watch.clear()
    worker._source_watch = None  # The next sketch starts the watch again.


def verify_wifi_board(check, worker, output, uno, esp32):
    """A Wi-Fi (OTA) board: its address is a port, Upload uses ArduinoOTA, the monitor a TCP command server."""
    import socket

    def seen(predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not any(predicate(event, data) for event, data in list(output.events)):
            if time.monotonic() > deadline:
                return False
            time.sleep(.02)
        return True

    wifi = [{"device": "127.0.0.1", "description": "ESP32 (Wi-Fi OTA)", "network": True}]
    with patch.object(worker.api, "_scan_ports", return_value=wifi):
        worker.dispatch({"cmd": "port", "value": "127.0.0.1"})
        check(worker.api.current_port == "127.0.0.1", "a Wi-Fi board's address is a selectable port")
        worker.api.current_board = uno
        try:
            worker.require_action_ready("upload")
        except ValueError as exc:
            check("ESP32 and ESP8266" in str(exc), "Upload to a Wi-Fi port is refused before preparation for other boards")
        else:
            check(False, "Upload to a Wi-Fi port is refused before preparation for other boards")
        worker.api.current_board = esp32
        worker.require_action_ready("upload")
        check(True, "an ESP32 Arduino sketch uploads to a Wi-Fi port")

        answers = []
        worker.api.emit("compat_confirm:requested", {"title": "Check your sketch", "message": "Upload anyway?",
                                                     "callback": answers.append})
        confirm = [data for event, data in output.events if event == "question"][-1]
        worker.api.is_busy = True  # The upload waits for these answers.
        worker.dispatch({"cmd": "answer", "id": confirm["id"], "value": "yes"})
        worker.dispatch({"cmd": "answer", "id": confirm["id"], "value": True})
        worker.api.emit("ota_password:requested", {"address": "127.0.0.1", "hostname": "garage", "failed": True,
                                                   "callback": answers.append})
        password = [data for event, data in output.events if event == "question"][-1]
        worker.dispatch({"cmd": "answer", "id": confirm["id"], "value": "stale"})
        worker.dispatch({"cmd": "answer", "id": password["id"], "value": "ota-secret"})
        worker.api.is_busy = False
        check((confirm["kind"], confirm["message"], password["kind"], password["failed"]) == ("confirm", "Upload anyway?", "password", True)
              and "garage" in password["title"] and not any(event.endswith(":requested") for event, _ in output.events),
              "the Wi-Fi upload's questions reach the window without their callbacks")
        check(answers == [False, "ota-secret"], "each question takes one answer of its own kind, also during the upload")

        from types import SimpleNamespace
        ran = []
        for code, said in ((0, "is now in the dialout group"), (126, "was not added to dialout")):
            with (patch("src.modules.platform_runtime.serial_access_command", return_value=["allow", "dialout"]),
                  patch("subprocess.run", side_effect=lambda command, **_: ran.append(command) or SimpleNamespace(returncode=code))):
                worker.api.emit("serial_access:needed", {"port": "/dev/ttyUSB0", "group": "dialout"})
                access = [data for event, data in output.events if event == "question"][-1]
                check(access["accept"] == "Allow" and "/dev/ttyUSB0" in access["message"] and len(ran) == (code != 0),
                      "a port this account may not open asks before anything runs")
                worker.dispatch({"cmd": "answer", "id": access["id"], "value": True})
                for thread in threading.enumerate():
                    if thread.name == "LiteSerialAccess":
                        thread.join(5)
            check(ran[-1] == ["allow", "dialout"] and any(event == "console:log" and said in data["text"]
                  for event, data in output.events), f"the system's answer {code} is reported")

        board = socket.create_server(("127.0.0.1", 0))
        received = []

        def serve():
            client, _ = board.accept()
            with client:
                client.sendall(b"boot ok\r\n")
                while data := client.recv(64):
                    received.append(data)
                    if b"ping\n" in b"".join(received):
                        client.sendall(b"pong\r\n")
        threading.Thread(target=serve, daemon=True).start()
        try:
            with patch("main.core.monitor_connection.COMMAND_PORT", board.getsockname()[1]):
                worker.dispatch({"cmd": "monitor", "connect": True})
                check(seen(lambda event, data: event == "serial:status" and data.get("connected")),
                      "Connect opens the Wi-Fi board's command server")
                link = worker.api._serial_conn
                worker.dispatch({"cmd": "baud", "value": 9600})
                check(worker.api._serial_conn is link, "a baud change leaves the Wi-Fi monitor alone")
                worker.dispatch({"cmd": "send", "text": "ping", "ending": "nl"})

                def stream():
                    return "".join(data["text"] for event, data in list(output.events)
                                   if event == "serial:log" and data.get("stream"))
                check(seen(lambda *_: "pong" in stream()) and "boot ok" in stream() and b"".join(received) == b"ping\n",
                      "the monitor shows what the board sends and Send writes the command line")
                worker.dispatch({"cmd": "monitor", "connect": False})
                check(not link.is_open, "Disconnect closes the Wi-Fi link")
        finally:
            board.close()
        worker.dispatch({"cmd": "port", "value": ""})


def verify_esp_upload(check, worker, board, base):
    """The whole wired ESP32 write as Lite starts it, with a stand-in for esptool's program only."""
    from importlib import util
    images = base / "esp-images"
    images.mkdir()
    binaries = {"platform": "espressif32", "bootloader_addr": "0x1000", "upload_speed": "460800"}
    for name in ("bootloader", "partitions", "boot_app0", "firmware"):
        binaries[name] = images / f"{name}.bin"
        binaries[name].write_bytes(b"\xe9" * 64)
    program = images / "esptool-stand-in.py"
    program.write_text(
        "import sys\n"
        "print('esptool v5.1.0\\nConnecting....\\nConnected to ESP32 on fixture-port:')\n"
        "for address in [value for value in sys.argv if value.startswith('0x')]:\n"
        "    print('Wrote 64 bytes (16 compressed) at 0x%08x in 0.1 seconds (5.1 kbit/s).' % int(address, 16))\n"
        "    print('Hash of data verified.')\n", encoding="utf-8")
    started, popen, find_spec = [], subprocess.Popen, util.find_spec

    def start(command, *args, **options):
        if list(command[1:3]) != ["-m", "esptool"]:
            return popen(command, *args, **options)
        started.append((list(command), options["env"]))
        return popen([command[0], "-B", str(program), *command[3:]], *args, **options)

    # src/bridge.rs starts the worker with this interpreter; Python knows an environment by its prefix.
    interpreter = nullcontext() if os.name == "nt" else patch.object(sys, "prefix", str(ORIGINAL / ".venv-linux"))
    previous = worker.api.current_board, worker.api.current_port
    worker.api.current_board, worker.api.current_port = board, "fixture-port"
    try:
        with (interpreter, patch("subprocess.Popen", side_effect=start),
              patch.object(util, "find_spec", side_effect=lambda name, *rest: object() if name == "esptool" else find_spec(name, *rest)),
              patch("main.core.connection_loss.SerialConnectionGuard")):
            written, error, attempts = worker.api._soft_reset_esptool_write(binaries, "fixture-port")
    finally:
        worker.api.current_board, worker.api.current_port = previous
    check(written and not error and attempts == 1, f"a wired ESP32 upload reaches the board from Lite's backend copy {error}".rstrip())
    command, env = started[0]
    check(len(started) == 1 and command[0] == sys.executable and command[command.index("--port") + 1] == "fixture-port"
          and [value for value in command if value.startswith("0x")] == ["0x1000", "0x8000", "0xe000", "0x10000"]
          and env["PYTHONPATH"] == str(worker.state / "engine"),
          "that upload runs the app's own esptool once, with every image of the build")
    from src.modules import private_python_guard as guard
    check(guard.LINUX_ENV_DIR == ORIGINAL / ".venv-linux" and guard.PRIVATE_PYTHON_DIR == ORIGINAL / "src/_python"
          and guard.ENV_PYTHON_DIR == ORIGINAL / "env",
          "the check for the app's own Python looks in the main app, never in the backend copy")


def verify_micropython(check, worker, base, esp, uno, refusal):
    from main.core import micropython_backend
    from src.modules import micropython_tools as tools

    project = base / "PythonSketch"
    project.mkdir()
    code = b"from machine import Pin\nled = Pin(21, Pin.OUT)\n"
    (project / "main.py").write_bytes(code)
    (project / "boot.py").write_text("# boot configuration\n", encoding="utf-8")
    (project / "notes.txt").write_text("Fixture", encoding="utf-8")
    worker.api.current_board, worker.api.current_port = esp, ""
    with patch.object(tools, "idf_ready", return_value=True):
        worker.dispatch({"cmd": "project", "path": str(project / "main.py")})
    staged = worker.api.sketch_dir_path
    check(worker.api.is_micropython and worker.source == project and staged != project
          and (staged / "main.py").read_bytes() == code and (staged / "boot.py").is_file()
          and (staged / "notes.txt").is_file() and not (project / ".venv").exists(),
          "Lite recognizes a MicroPython main.py and stages only root sources")
    # Another sketch starts with no board, as in the main app (_release_hardware_for_new_sketch);
    # MicroPython's own boards then replace PlatformIO's while the sketch is open.
    check(not worker.api.current_board, "another sketch opens with no board selected, as in the main app")
    esp = "ESP32 / WROOM"
    with patch.object(tools, "idf_ready", return_value=True):
        worker.dispatch({"cmd": "board", "name": esp})
    check(worker.api.current_board == esp, "a MicroPython sketch takes MicroPython's ESP32 / WROOM")
    before = len(worker.output.events)
    worker.dispatch({"cmd": "boards", "query": "c3"})
    found = [data for event, data in worker.output.events[before:] if event == "boards"][-1]["items"]
    check(found and found[0]["name"] == "ESP32-C3" and found[0]["tag"] == "ESP32_GENERIC_C3",
          "Lite's picker lists MicroPython's boards with their firmware IDs")
    check("exact board" in refusal({"cmd": "board", "name": uno}), "a MicroPython sketch refuses PlatformIO boards")

    commands = []
    base_python = Path(sys.executable).absolute()

    def run(command, **options):
        commands.append(list(command))
        if options.get("cwd").name.startswith("sketch-"):
            check((options["cwd"] / "main.py").read_bytes() == code,
                  "MicroPython tools use the certified private snapshot")
        return 0

    with (patch.object(micropython_backend, "idf_ready", return_value=True),
          patch.object(micropython_backend, "tool_store", return_value=base),
          patch.object(micropython_backend, "install_project_tools", return_value=base_python) as prepare,
          patch.object(micropython_backend, "run_tool", side_effect=run),
          patch.object(worker, "prepare_board", side_effect=AssertionError("MicroPython entered PlatformIO")),
          patch.object(worker.api, "_check_write_connection"),
          patch.object(worker.api, "_stop_serial_monitor"),
          patch.object(worker.api, "_start_serial_monitor"),
          patch.object(worker.api, "_scan_ports", return_value=[{"device": "fixture-port"}])):
        worker.api.current_board = ""
        check("Select a board" in refusal({"cmd": "compile"}), "MicroPython Compile requires a board")
        worker.api.current_board = uno
        check("MicroPython board" in refusal({"cmd": "compile"}), "MicroPython Compile refuses AVR")
        worker.api.current_board = esp
        worker.dispatch({"cmd": "compile"})
        worker.catalog_thread.join(timeout=5)
        worker.api._operation_worker.join(timeout=5)
        check(len(commands) == 2 and all("mpy_cross" in command for command in commands),
              "ESP32 MicroPython Compile uses Main's mpy-cross for both Python files")
        check(prepare.call_args.args == (staged,), "MicroPython project tools stay in Lite's private copy")
        (staged / "__pycache__").mkdir(exist_ok=True)
        (staged / "__pycache__" / "main.cpython.pyc").write_bytes(b"cache")
        refreshed = []
        with patch.object(tools, "refresh_project_venv",
                          side_effect=lambda project, **_options: refreshed.append(Path(project))):
            check(refusal({"cmd": "clean"}) == "", "MicroPython Clean is offered")
            worker.catalog_thread.join(timeout=5)
            worker.api._operation_worker.join(timeout=5)
        check(not (staged / "__pycache__").exists() and (staged / "main.py").read_bytes() == code
              and refreshed == [staged] and (project / "main.py").read_bytes() == code
              and not (project / ".venv").exists(),
              "MicroPython Clean clears and refreshes only Lite's private copy")
        worker.api.current_board, worker.api.current_port = uno, "fixture-port"
        check("MicroPython board" in refusal({"cmd": "upload"}), "MicroPython Upload refuses an Arduino-only target")
        worker.api.current_board = esp
        worker.api.current_port = ""
        check("serial port" in refusal({"cmd": "upload"}), "MicroPython Upload requires a port")
        worker.api.current_port = "fixture-port"
        commands.clear()
        worker.dispatch({"cmd": "upload"})
        worker.catalog_thread.join(timeout=5)
        worker.api._operation_worker.join(timeout=5)
        check(len(commands) == 3 and Path(commands[-1][4]).name == "micropython_serial.py"
              and commands[-1][5:7] == ["fixture-port", "esp32"]
              and [item.name for item in commands[-1][7:]] == ["boot.py", "main.py"],
              "MicroPython Upload compiles then uses Main's raw-REPL source uploader")

    shared = base / "main-data"
    with patch.dict(os.environ, {"MCU_LITE_MICROPYTHON_PYTHON": str(base_python),
                                "MCU_LITE_MICROPYTHON_STORE": str(shared)}):
        store = tools.tool_store()
        check(store.is_relative_to(shared) and tools.private_python() == base_python and not tools.idf_ready(),
              "Lite reads Main's ESP-IDF store without preparing it automatically")
        probe = subprocess.run([sys.executable, "-I", "-B", "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from src.modules.micropython_tools import private_python; print(private_python())",
            str(worker.state / "engine")], capture_output=True, text=True, check=True, timeout=10)
        check(Path(probe.stdout.strip()) == base_python, "isolated project-tool children use the same private Python")

        def install(*, report, cancelled, progress=None, firmware=None):
            report("Installing a fixture receipt")
            for percent in (10, 60):
                progress(tools.SetupStatus("Downloading", "ESP-IDF source", percent, percent / 10))
            for index, board in enumerate(tools.BOARDS[:2]):
                firmware(board, index, 2, None)
                progress(tools.SetupStatus("Building", f"{board.id} firmware", 50, 90))
                report(f"[1/2] Building {board.id}")
                report("FAILED: fixture" if index else "Project build complete.")
                firmware(board, index, 2, not index)
            for path in (store / "esp-idf/tools/idf.py", tools.venv_python(store / "python")):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            (store / "tools").mkdir()
            (store / "build-tools.json").touch()
            tools._write_record(store / "ready.json", dict(tools._SETUP_RECEIPT, base=str(base_python)))

        started = threading.Event()

        def pending_install(*, report, cancelled, **_options):
            started.set()
            if not worker.cancel.wait(5) or not cancelled():
                raise AssertionError("Lite did not cancel ESP-IDF setup")
            raise InterruptedError("ESP-IDF setup cancelled")

        with patch.object(tools, "install_idf", side_effect=pending_install):
            before = len(worker.output.events)
            worker.dispatch({"cmd": "micropython_install"})
            check(started.wait(5) and worker.stop_state()["enabled"], "Stop is offered during optional ESP-IDF setup")
            worker.dispatch({"cmd": "stop"})
            worker.catalog_thread.join(timeout=5)
            check(not worker.busy() and not tools.idf_ready()
                  and all(event != "resource:installed" for event, _ in worker.output.events[before:]),
                  "Stopped ESP-IDF setup publishes no success and can be retried")

        with patch.object(tools, "install_idf", side_effect=install) as installer:
            worker.dispatch({"cmd": "status"})
            check(not installer.called, "Lite startup and status never install the optional SDK")
            before = len(worker.output.events)
            worker.dispatch({"cmd": "micropython_install"})
            worker.catalog_thread.join(timeout=5)
            check(installer.call_count == 1 and tools.idf_ready(),
                  "explicit Lite setup uses Main's ESP-IDF installer and readiness receipt")
            rows = [data for event, data in worker.output.events[before:]
                    if event == "console:log" and "ESP-IDF source" in data.get("text", "")]
            check(len(rows) == 2 and rows[0].get("progress_key")
                  and rows[0]["progress_key"] == rows[1]["progress_key"] and "60%" in rows[1]["text"]
                  and not any("fixture receipt" in str(data) for _event, data in worker.output.events[before:]),
                  "Lite shows ESP-IDF setup as one replace-in-place line; setup.log keeps the output")
            events = worker.output.events[before:]
            headers = [data for event, data in events if event == "firmware"]
            logged = [(data["text"], data["tag"]) for event, data in events if event == "console:log"]
            first, second = tools.BOARDS[:2]
            check([event for event, _ in events].count("console:clear") == 2
                  and headers[0] == {"name": first.name, "tag": first.id, "step": "Board 1 of 2",
                                     "detail": headers[0]["detail"], "percent": 0}
                  and headers[1]["percent"] == 50 and headers[-1] is None
                  and (f"[1/2] Building {second.id}", "dim") in logged and ("FAILED: fixture", "error") in logged
                  and (f"{first.name} · {first.id} firmware ready", "success") in logged
                  and (f"{second.name} · {second.id} firmware did not build", "warning") in logged,
                  "each board's firmware gets a cleared log under its own header, with every output line")

        with (patch.object(worker.api, "build_micropython_firmware") as firmware,
              patch.object(worker.api, "_scan_ports", return_value=[{"device": "fixture-port"}])):
            check("Unknown Lite command" in refusal({"cmd": "micropython_firmware"}) and not firmware.called,
                  "Lite does not build firmware: ESP-IDF setup already built it")
            check("Unknown Lite command" in refusal({"cmd": "micropython_flash", "source": str(project),
                                                    "board": esp, "port": "fixture-port",
                                                    "firmware": "ESP32_GENERIC"})
                  and not firmware.called, "Lite has no Flash firmware action")
    check((project / "main.py").read_bytes() == code and not (project / ".venv").exists(),
          "every MicroPython operation preserves the original sketch and its runtime")
    worker.protected.remove(project)


def main():
    scratch = ROOT / "temp"
    scratch.mkdir(exist_ok=True)
    checks = []

    def check(condition, name):
        if not condition:
            raise AssertionError(name)
        checks.append(name)
        print("PASS", name)

    with tempfile.TemporaryDirectory(dir=scratch) as folder:
        # Lite's default state is inside the app folder; the read-only guard must still let Lite write it.
        app = Path(folder) / "app"
        state = app / "src/.user-data/linux/lite"
        state.mkdir(parents=True)
        probe = ("import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; "
                 "from isolation import protect_original; protect_original(sys.argv[2]); "
                 "Path(sys.argv[3], 'settings.json').write_text('{}')\n"
                 "try:\n    Path(sys.argv[2], 'src', 'gui_config.json').write_text('{}')\n"
                 "except PermissionError:\n    print('refused')")
        result = subprocess.run([sys.executable, "-B", "-c", probe, str(ROOT / "python"), str(app), str(state)],
                                env=dict(os.environ, MCU_LITE_STATE=str(state)), capture_output=True, text=True, timeout=30)
        check(result.returncode == 0 and result.stdout.strip() == "refused" and (state / "settings.json").is_file(),
              "the read-only guard lets Lite write its state inside the app folder and nothing else there")
        # The Secret Keys window writes the main app's keys folder: this computer's key on first use included.
        keys_home = app / "src/.user-data/linux/data/secret-keys"
        keys_home.parent.mkdir(parents=True)  # The main app's data folder exists; its keys folder may not yet.
        probe = ("import os, sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; "
                 "from isolation import protect_original; protect_original(sys.argv[2], writable=(sys.argv[3],)); "
                 "Path(sys.argv[3]).mkdir(parents=True, exist_ok=True); "
                 "os.close(os.open(Path(sys.argv[3], 'computer.key'), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))")
        result = subprocess.run([sys.executable, "-B", "-c", probe, str(ROOT / "python"), str(app), str(keys_home)],
                                env=dict(os.environ, MCU_LITE_STATE=str(state)), capture_output=True, text=True, timeout=30)
        worker_source = (ROOT / "python/worker.py").read_text(encoding="utf-8")
        check(result.returncode == 0 and (keys_home / "computer.key").is_file()
              and "_secret_keys_home()) if path is not None" in worker_source,
              "Secret Keys may create this computer's key in the main app's keys folder")
        # A Secret Keys problem answers in the window, never as a traceback in the Build monitor or a spinner.
        import keys as lite_keys
        sent = []

        class Output:
            def send(self, kind, view):
                sent.append((kind, view))

        class Broken:
            MIN_PASSWORD, MAX_PASSWORD = 6, 18

            def __getattr__(self, name):
                raise PermissionError("Lite keeps original files read-only: computer.key")

        window = lite_keys.LiteKeys(Output(), type("Cloud", (), {"account": lambda self: None})(), lambda: None)
        with patch.object(lite_keys, "_keys", lambda: Broken()):
            window.request({"action": "open"})
            for _ in range(100):
                if sent:
                    break
                time.sleep(0.05)
        check(sent and sent[0][0] == "secret_keys" and sent[0][1]["problem"]
              and "read-only" in sent[0][1]["status"] and sent[0][1]["gate"]["button"] == "Try again",
              "a Secret Keys failure answers in the window with Try again, never as a hang or a traceback")
        # The Cloud tab's thread alone may write the shared download folder, and only while it downloads.
        downloads = Path(folder) / "downloads"
        downloads.mkdir()
        probe = ("import sys, threading; sys.path.insert(0, sys.argv[1]); from pathlib import Path; "
                 "from isolation import protect_original, writable_here\n"
                 "protect_original(sys.argv[2]).append(Path(sys.argv[3]).resolve())\n"
                 "def write(name, results):\n"
                 "    try:\n        Path(sys.argv[3], name).write_text('x'); results.append('wrote')\n"
                 "    except PermissionError:\n        results.append('refused')\n"
                 "results = []\n"
                 "with writable_here(sys.argv[3]):\n"
                 "    write('granted', results)\n"
                 "    other = threading.Thread(target=write, args=('other', results)); other.start(); other.join()\n"
                 "write('after', results)\nprint(' '.join(results))")
        result = subprocess.run([sys.executable, "-B", "-c", probe, str(ROOT / "python"), str(app), str(downloads)],
                                env=dict(os.environ, MCU_LITE_STATE=str(state)), capture_output=True, text=True, timeout=30)
        check(result.returncode == 0 and result.stdout.split() == ["wrote", "refused", "refused"],
              "a write grant covers only its own thread and only while it lasts")
    for release in ({"ID": "ubuntu", "VERSION_ID": "24.04"}, {"ID": "linuxmint", "VERSION_ID": "22.3", "UBUNTU_CODENAME": "noble"},
                    {"ID": "pop", "VERSION_ID": "24.04", "UBUNTU_CODENAME": "noble"}, {"ID": "fedora", "VERSION_ID": "44"}):
        with patch("sys.platform", "linux"), patch("platform.freedesktop_os_release", return_value=release), patch("psutil.cpu_count", return_value=4):
            host_check()
            check(True, "Lite's worker admits what the main app admits: " + release["ID"])
    for release in ({"ID": "zorin", "ID_LIKE": "ubuntu", "VERSION_ID": "18"}, {"ID": "fedora", "VERSION_ID": "43"}, {"ID": "ubuntu", "VERSION_ID": "invalid"}):
        with patch("sys.platform", "linux"), patch("platform.freedesktop_os_release", return_value=release):
            try:
                host_check()
            except RuntimeError:
                check(True, "unsupported or malformed Linux release is refused: " + release["ID"] + "/" + release["VERSION_ID"])
            else:
                check(False, "unsupported or malformed Linux release is refused")
    with patch("sys.platform", "darwin"):
        try:
            host_check()
        except RuntimeError:
            check(True, "macOS is outside Lite's two-OS policy")
        else:
            check(False, "macOS is outside Lite's two-OS policy")
    with patch("sys.platform", "win32"), patch("platform.machine", return_value="ARM64"):
        try:
            host_check()
        except RuntimeError:
            check(True, "Windows ARM64 is refused before any runtime mutation")
        else:
            check(False, "Windows ARM64 is refused before any runtime mutation")

    with tempfile.TemporaryDirectory(prefix="verify-", dir=scratch) as temporary:
        base = Path(temporary)
        state = base / "state"
        state.mkdir()
        for folder in ("tmp", "data", "cache", "config"):
            (state / folder).mkdir()
        engine = snapshot_engine(ORIGINAL, state)
        check((engine / "main/web_bridge.py").read_bytes() == (ORIGINAL / "main/web_bridge.py").read_bytes(), "backend source is reused byte-for-byte")
        check((engine / "src/dbs/dbs_create.py").is_file(), "headless persistence modules are present in the snapshot")
        os.environ.update(environment(state))
        sys.path.insert(0, str(engine))
        child_setup()
        source = base / "FixtureSketch"
        source.mkdir()
        sketch = source / "FixtureSketch.ino"
        sketch.write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
        (source / "pins.h").write_text("#define PIN 2\n", encoding="utf-8")
        nested = source / "unrelated"
        nested.mkdir()
        (nested / "ignore.cpp").write_text("not part of the root sketch")
        digest = hashlib.sha256(sketch.read_bytes()).hexdigest()
        original, staged, files, _, language = snapshot_sources(source, state)
        check(original == source and staged != source and language == "arduino", "source project is staged separately")
        check(files == ["FixtureSketch.ino", "pins.h"], "only supported root source files are captured")
        check(hashlib.sha256(sketch.read_bytes()).hexdigest() == digest, "original sketch bytes are preserved")
        check((staged / sketch.name).read_bytes() == sketch.read_bytes(), "staged bytes match the saved source")
        sketch.write_text("void setup() {}\nvoid loop() { delay(1); }\n")
        snapshot_sources(source, state)
        check((staged / sketch.name).read_bytes() == sketch.read_bytes(), "saved source changes are captured before a build")
        (source / "pins.h").unlink()
        snapshot_sources(source, state)
        check(not (staged / "pins.h").exists(), "deleted sources do not linger in the staged sketch")
        old_inventory = project_source_inventory(source)
        extra = source / "added.cpp"
        extra.write_text("int example = 1;\n", encoding="utf-8")
        try:
            read_project_sources(source, inventory=old_inventory)
        except ValueError as exc:
            check("changed during capture" in str(exc), "a source added mid-capture invalidates the whole snapshot")
        else:
            check(False, "a source added mid-capture invalidates the whole snapshot")
        extra.unlink()
        if os.name != "nt":
            (source / "linked.cpp").symlink_to(sketch)
            try:
                snapshot_sources(source, state)
            except ValueError:
                check(True, "linked root sources are refused")
            else:
                check(False, "linked root sources are refused")
            (source / "linked.cpp").unlink()
        # The main app's sketch layout: src/h, src/cpp and data/ travel with the staged copy.
        for name, text in (("src/h/LED.h", "#pragma once\n"), ("src/cpp/LED.cpp", '#include "../h/LED.h"\n'),
                           ("data/index.html", "<p>LED</p>\n"), ("data/.hidden", "x"), ("src/h/deeper/skip.h", "x"),
                           ("data/css/style.css", "p { color: red; }\n"),
                           ("src/extra.h", "// added by hand\n"), ("src/notes.md", "x")):
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_text(text, encoding="utf-8")
        _, staged, files, _, language = snapshot_sources(source, state)
        check(language == "arduino" and files == ["FixtureSketch.ino", "data/css/style.css", "data/index.html",
                                                  "src/cpp/LED.cpp", "src/extra.h", "src/h/LED.h"],
              "src, src/h, src/cpp and all of data/ are captured, without dotfiles, other files or deeper code folders")
        check(all((staged / name).read_bytes() == (source / name).read_bytes() for name in files),
              "layout files are staged in the same folders")
        check(_first_root_file(["data/index.html", "src/h/LED.h", "FixtureSketch.ino"]) == "FixtureSketch.ino",
              "an action starts from a root source, never a layout file")
        (source / "src/h/LED.h").unlink()
        (source / "src/extra.h").unlink()
        (source / "data/css/style.css").unlink()
        snapshot_sources(source, state)
        check(not (staged / "src/h/LED.h").exists() and not (staged / "src/extra.h").exists()
              and not (staged / "data/css").exists() and (staged / "src/cpp/LED.cpp").is_file(),
              "a deleted layout file (or data/ subfolder) does not linger in the staged sketch")
        from main.core import secret_keys
        system = "windows" if os.name == "nt" else "linux"
        check(secret_keys._home() == ORIGINAL / "src/.user-data" / system / "data/secret-keys",
              "Lite reads Secret Keys where the main app keeps them")
        if os.name != "nt":  # Windows keeps the computer key in Credential Manager: never touch it in a test.
            keys_home = base / "secret-keys"
            secret_keys._computer_key_cache = None
            with patch.object(secret_keys, "_home", lambda: keys_home):
                secret_keys.store("local", "WIFI_SSID", "home-net", sketch_dir=source)
                secret_keys.set_priority(source, "global")
                snapshot_sources(source, state)
                check(secret_keys.priority(staged) == "global", "a build of the staged copy prefers what the sketch does")
                check(secret_keys.local_path(staged).read_bytes() == secret_keys.local_path(source).read_bytes()
                      and secret_keys.reveal("local", "WIFI_SSID", sketch_dir=staged) == "home-net"
                      and b"home-net" not in secret_keys.local_path(staged).read_bytes(),
                      "a sketch's Local Keys reach its staged copy still sealed, and open there")
                secret_keys.local_path(source).unlink()
                snapshot_sources(source, state)
                check(not secret_keys.local_path(staged).exists(), "removed Local Keys leave the staged copy too")
            secret_keys._computer_key_cache = None
        for name in ("src", "data"):
            shutil.rmtree(source / name)
        snapshot_sources(source, state)
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication.instance() or QCoreApplication([])
        from main.core.config import load_gui_config, save_gui_config
        records = json.loads((ROOT / "assets/boards.json").read_text(encoding="utf-8"))
        multi = next(record for record in records if record["id"] == "esp32dev" and record["platform"] == "espressif32")
        multi_name = f"{multi['name']} [{multi['platform']}:{multi['id']}]"
        settings = load_gui_config()
        settings["board_frameworks"] = {multi_name: "espidf"}
        save_gui_config(settings)
        with patch("serial.tools.list_ports.comports", return_value=[]), \
                patch("main.web_bridge.MCUWebBackendAPI._scan_ports", return_value=[]):
            output = Recorder()
            worker = Worker(state, output)
            worker.ports()
            check(not worker.api.current_board and not worker.api.current_port, "no board or port is automatically selected")
            check([data for event, data in output.events if event == "ports"][-1] == [], "port enumeration uses a hardware-free fixture")
            check(output.events[-1] == ("sketches", {"open_elsewhere": []}), "the port poll reports sketches open in other Lite windows")
            # The list refreshes itself: a board plugged in shows without a request, once.
            plugged, sent = [], len(output.events)
            with patch("worker.PORT_REFRESH_SECONDS", .01), \
                    patch.object(worker.api, "_scan_ports", side_effect=lambda: [dict(port) for port in plugged]):
                watcher = threading.Thread(target=worker._watch_ports, daemon=True)
                watcher.start()
                time.sleep(.2)
                quiet = len(output.events) == sent
                plugged.append({"device": "/dev/ttyFIXTURE9"})
                time.sleep(.5)
                worker.api._stop_port_monitor.set()
                watcher.join(5)
                worker.api._stop_port_monitor.clear()
            seen = [[port["device"] for port in data] for event, data in output.events[sent:] if event == "ports"]
            check(quiet and seen == [["/dev/ttyFIXTURE9"]] and not watcher.is_alive(),
                  "a plugged-in board appears by itself, and an unchanged list is not sent again")
            worker.ports()
            worker.dispatch({"cmd": "boards", "query": "Arduino Uno [atmelavr:uno]"})
            found = [data for event, data in output.events if event == "boards"][-1]["items"]
            uno_rows = [item for item in found if (item["platform"], item["id"]) == ("atmelavr", "uno")]
            check(len(uno_rows) == 1 and found[0] == uno_rows[0], "an exact board is searchable before packages are installed, as one row")
            uno = uno_rows[0]["name"]
            check(worker.boards.canonical("Arduino Uno [atmelavr:uno]") == uno, "a board saved under its earlier name is still the same row")
            check(len(worker.boards) > 1000, "bundled catalog supplies a broad board picker")
            from main.core.board_catalog import board_target
            targets = [board_target(name, info) for name, info in worker.boards.items()]
            check(len(targets) == len(set(targets)), "the picker lists every build target once")
            multi_name = worker.boards.canonical(multi_name)
            first = len(output.events)
            for unknown in ("", "A board that was removed", "Arduino Uno [another:core]"):
                worker.dispatch({"cmd": "board", "name": unknown, "restore": True})
            check(not worker.api.current_board and {event for event, _ in output.events[first:]} == {"state"},
                  "a saved board the catalog no longer knows stays unselected without an error")
            worker.dispatch({"cmd": "board", "name": "Arduino Uno [atmelavr:uno]", "restore": True})
            check(worker.api.current_board == uno and [data for event, data in output.events if event == "target"][-1]["name"] == uno,
                  "the board a window was left with returns as its current row")
            worker.dispatch({"cmd": "board", "name": multi_name, "restore": True})
            check(worker.api.current_board == uno, "restoring never replaces a board chosen in this window")
            sent = [data for event, data in output.events if event == "state"][-1]
            check(sent["upload_speed"] == int(worker.api.upload_speed) and sent["starting"] is False,
                  "the window receives the upload speed the backend uses")
            check((sent["board"], sent["platform"], sent["framework"]) == (uno, "atmelavr", "arduino"),
                  "a restored board's framework reaches the window without a target event, so Compile is offered")
            (state / "window.json").write_text(json.dumps({"dark": True, "baud": 74880, "upload_speed": 921600}))
            worker._restore_speeds()
            check(worker.api.current_baud == 74880 and worker.api.upload_speed == "921600",
                  "the monitor baud and upload speed a window was left with reach the backend")
            for damaged in ("", "not json", "[]", json.dumps({"baud": 1, "upload_speed": "921600"}),
                            json.dumps({"baud": True, "upload_speed": -1}), "[" * 5000, " " * 20000):
                (state / "window.json").write_text(damaged)
                worker._restore_speeds()
            check(worker.api.current_baud == 74880 and worker.api.upload_speed == "921600",
                  "a damaged or impossible window file changes no speed")
            (state / "window.json").unlink()
            worker.api.current_baud, worker.api.upload_speed = 115200, "460800"
            worker.dispatch({"cmd": "board", "name": multi_name})
            target = [data for event, data in output.events if event == "target"][-1]
            check(target["framework"] == worker.boards[multi_name]["framework"] == "arduino",
                  "board selection uses the main catalog default despite a saved Lite framework override")
            check(worker.api._resolve_board_info(multi_name)["framework"] == "arduino",
                  "preparation and builds use the same automatic framework as the interface")
            try:
                worker.dispatch({"cmd": "framework", "value": "espidf"})
            except ValueError:
                check(True, "the retired framework command cannot change the automatic target")
            else:
                check(False, "the retired framework command cannot change the automatic target")
            worker.source = source
            worker.api.sketch_dir_path = staged
            for cmd, method in [("compile", "compile_sketch"), ("upload", "upload_sketch"), ("clean", "clean_cache")]:
                worker.api.current_board = uno
                worker.api.current_port = "fixture-port" if cmd == "upload" else ""
                with patch.object(worker.api, "_scan_ports", return_value=[{"device": "fixture-port"}]), patch.object(worker.api, method) as called, patch.object(worker, "prepare_board", return_value={}) as prepared, \
                        patch.object(worker.output, "send", wraps=worker.output.send) as sent:
                    choices = (cmd != "upload", cmd == "upload")
                    worker.dispatch({"cmd": cmd, "clear_build": choices[0], "clear_serial": choices[1]})
                    cleared = [call.args[0] for call in sent.call_args_list].count("console:clear")
                    # The build monitor clears before preparation, never again once the backend starts.
                    check((cleared, worker.api.clear_console_on_action, worker.api.clear_serial_on_action) == (choices[0], False, choices[1]),
                          f"{cmd} follows this window's Clear on action choices")
                    deadline = time.monotonic() + 5
                    while worker.catalog_thread and worker.catalog_thread.is_alive() and time.monotonic() < deadline:
                        time.sleep(.01)
                    check(called.call_count == 1, f"{cmd} delegates to the original backend action")
                    if cmd != "clean":
                        check(prepared.call_count == 1, f"{cmd} automatically prepares tools before dispatch")
            with patch.object(worker.api, "set_baud_rate") as baud:
                worker.dispatch({"cmd": "baud", "value": 9600})
                check(baud.call_args.kwargs == {"allow_reset": False}, "baud changes do not request a reset")
            with patch.object(worker.api, "_start_serial_monitor") as monitor:
                worker.api.current_port = "fixture-port"
                worker.dispatch({"cmd": "monitor", "connect": True})
                check(monitor.call_count == 1, "Connect delegates to the original passive monitor")
            with patch.object(worker.api, "serial_send") as send:
                worker.dispatch({"cmd": "send", "text": "hello", "ending": "nl"})
                check(send.call_args.args == ("hello", "nl"), "serial sends retain the requested line ending")
            verify_wifi_board(check, worker, output, uno, multi_name)
            verify_esp_upload(check, worker, multi_name, base)
            worker.api.current_port = ""
            worker.api.is_busy = True
            try:
                worker.dispatch({"cmd": "board", "name": uno})
            except RuntimeError:
                check(True, "target changes are refused during an active operation")
            else:
                check(False, "target changes are refused during an active operation")
            worker.api.is_busy = False
            worker.api._catalog_refresh_running = True
            check(worker.busy(), "catalog refresh retains operation ownership until target definitions settle")
            check(worker.starting_up() and not worker.stop_state()["enabled"]
                  and "board list" in worker.stop_state()["reason"],
                  "a board list refresh is Lite's own work, without Stop")
            worker.api.is_busy = True
            check(not worker.starting_up(), "an operation the user started is never called Lite's own work")
            worker.api.is_busy = False
            worker.api._catalog_refresh_running = False
            check(not worker.stop_state()["enabled"], "idle and Developer Access do not advertise a cancellable operation")
            with patch.object(worker.api, "stop_operation") as stop:
                worker.api.is_busy = True
                worker.api.active_operation = "upload"
                for phase in ("resolving", "compiling", "connecting"):
                    worker.api._current_op_phase = phase
                    worker.api._stop_requested = False
                    check(worker.stop_state()["enabled"], "Stop is enabled during " + phase)
                    worker.dispatch({"cmd": "stop"})
                    check(stop.call_count > 0, "Stop reaches the cancellable backend during " + phase)
                for operation, phase in (("upload", "flashing"), ("upload", "writing"), ("upload", "erasing"), ("upload", "resetting"), ("clean", "cleaning")):
                    worker.api.active_operation = operation
                    worker.api._current_op_phase = phase
                    stop.reset_mock()
                    check(not worker.stop_state()["enabled"] and bool(worker.stop_state()["reason"]), "protected " + phase + " explains why Stop is disabled")
                    worker.resource_busy = True
                    check(not worker.stop_state()["enabled"], "protected " + phase + " takes precedence during preparation handoff")
                    worker.resource_busy = False
                    worker.dispatch({"cmd": "stop"})
                    check(not stop.called, "Stop never interrupts " + phase)
                worker.api.active_operation = "compile"
                worker.api._current_op_phase = "compiling"
                worker.api._stop_requested = True
                check(not worker.stop_state()["enabled"], "a repeated Stop is disabled while cancellation completes")
                worker.api._stop_requested = False
                worker.api._framework_download_active = True
                check(not worker.stop_state()["enabled"], "native package publication retains the backend Stop guard")
                worker.api._framework_download_active = False
                worker.api.is_busy = False
                worker.api.active_operation = worker.api._current_op_phase = None
                worker.resource_busy = True
                check(worker.stop_state()["enabled"], "resource preparation remains cancellable")
                worker.dispatch({"cmd": "stop"})
                check(worker.cancel.is_set() and not worker.stop_state()["enabled"], "resource Stop reports cancellation in progress without repeated handoffs")
                worker.resource_busy = False
                worker.cancel.clear()
                worker.api.emit("operation:phase", {"is_busy": False, "phase": "idle"})
                check(output.events[-1] == ("stop:state", worker.stop_state()), "operation transitions publish Stop authority without waiting for polling")
            try:
                worker.dispatch({"cmd": "arbitrary_python_method"})
            except ValueError:
                check(True, "protocol rejects arbitrary method dispatch")
            else:
                check(False, "protocol rejects arbitrary method dispatch")
            worker.api.emit("boards:updated", {"boards": dict(worker.boards)})
            check(output.events[-1][0] != "boards:updated", "full catalogs never overflow the bounded UI protocol")
            worker.api.emit("serial:log", {"text": "user unicode: \u03bb \U0001f680\n", "stream": True})
            check(output.events[-1][1]["text"].endswith("\U0001f680\n"), "user Unicode serial data is preserved")
            worker.api.emit("console:log", {"text": "\U0001f680 Ready"})
            check("\U0001f680" not in output.events[-1][1]["text"], "generated status messages do not contain decorative emoji")
            table_line = "║ Restart : ✓ Ready             ║"
            worker.api.emit("console:log", {"text": table_line})
            check(len(output.events[-1][1]["text"]) == len(table_line), "decorative-mark removal preserves boxed log columns")
            worker.api.emit("console:log", {"text": "Writing 10%", "replace_pattern": "Writing", "newline": True})
            progress_key = output.events[-1][1].get("progress_key")
            worker.api.emit("console:log", {"text": "Writing 100%", "replace_pattern": "Writing", "newline": True})
            check(bool(progress_key) and progress_key == output.events[-1][1].get("progress_key"), "legacy progress updates carry a stable operation-owned row key")
            worker.api.emit("console:log", {"text": "Verified", "progress_key": "fixture:verify", "newline": True})
            check(output.events[-1][1]["progress_key"] == "fixture:verify", "uploader progress identities reach the Rust monitor unchanged")
            # Run the real Clean worker against disposable caches only. Lite builds in the
            # original sketch's own cache, the one the main app uses, so Clean empties that one.
            cache = source / ".mcu_flasher_build_cache"
            check(worker.api._effective_cache_root(staged) == cache,
                  "Lite builds in the original sketch's cache, shared with the main app")
            (cache / "boards/dummy").mkdir(parents=True)
            (cache / "boards/dummy/object.o").write_bytes(b"fixture")
            protected = cache / ".mcu_ai_edits"
            protected.mkdir()
            (protected / "retained.txt").write_text("retained history fixture")
            worker.dispatch({"cmd": "clean"})
            deadline = time.monotonic() + 10
            while worker.api._operation_worker_alive() and time.monotonic() < deadline:
                time.sleep(.01)
                app.processEvents()
            check(not worker.busy(), "real Clean completes and releases operation ownership")
            check(not (cache / "boards").exists(), "real Clean removes only the sketch's build workspaces")
            check(not (staged / ".mcu_flasher_build_cache" / "boards").exists(), "the private copy gets no build cache")
            check((protected / "retained.txt").read_text() == "retained history fixture", "Clean preserves private AI recovery history")
            check(sketch.read_bytes() == (staged / sketch.name).read_bytes(), "Clean preserves original and staged source files")
            check(not (ORIGINAL / "src" / "lite-settings.json").exists(), "Lite does not create settings in the original source tree")
            check((state / "settings.json").exists(), "settings are redirected to private Lite state")
            # Check actual Python child startup and package-manager environment.
            env = worker.pio_environment()
            probe = subprocess.run([sys.executable, "-B", "-c", "import main.core.config as c; print(c.LOCAL_GUI_CONFIG)"],
                env=env, capture_output=True, text=True, timeout=15, check=True)
            check(str(state / "settings.json") in probe.stdout, "Python tool children inherit isolated settings")
            check("Error in sitecustomize" not in probe.stderr, "Python child isolation initializes without startup errors")
            try:
                (ORIGINAL / "src/lite-write-probe-never-created.txt").write_text("must be refused")
            except PermissionError:
                check(True, "audit guard refuses writes to original application files before mutation")
            else:
                check(False, "audit guard refuses writes to original application files before mutation")
            # Ports are shared with the main app; sketches between Lite windows.
            from main.core import config as lite_config

            def refusal(request):
                try:
                    worker.dispatch(request)
                except (ValueError, RuntimeError) as exc:
                    return str(exc)
                return ""
            holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
            try:
                created = psutil.Process(holder.pid).create_time()
                peer = base / "main-home" / ".mcu_gui_config.json"
                peer.parent.mkdir()
                peer.write_text(json.dumps({"instances": {str(holder.pid): {
                    "create_time": created, "selected_port": "/dev/ttyFIXTURE0"}}}), encoding="utf-8")
                with patch.object(lite_config, "_peer_instance_registries", lambda: ((peer,),)):
                    check(lite_config.port_occupied_owner("/dev/ttyFIXTURE0") == str(holder.pid),
                          "a port selected in a live main window is occupied for Lite")
                    check(not lite_config.claim_serial_port("/dev/ttyFIXTURE0"), "Lite cannot claim the main window's port")
                    fixture_ports = [{"device": "/dev/ttyFIXTURE0"}, {"device": "/dev/ttyFIXTURE1"}]
                    with patch.object(worker.api, "_scan_ports", return_value=fixture_ports), \
                            patch.object(worker.api, "_stop_serial_monitor"):
                        worker.ports()
                        listed = {item["device"]: item["occupied"] for item in [data for event, data in output.events if event == "ports"][-1]}
                        check(listed == {"/dev/ttyFIXTURE0": True, "/dev/ttyFIXTURE1": False},
                              "the port list marks ports selected in other windows")
                        check(f"selected in MCU Lite (PID {holder.pid})" in refusal({"cmd": "port", "value": "/dev/ttyFIXTURE0"})
                              and worker.api.current_port != "/dev/ttyFIXTURE0", "selecting another window's port is refused")
                        worker.dispatch({"cmd": "port", "value": "/dev/ttyFIXTURE1"})
                        check(worker.api.current_port == "/dev/ttyFIXTURE1", "a free port can be selected")
                    with patch.object(worker.api, "_scan_ports", return_value=fixture_ports[:1]), \
                            patch.object(worker.api, "_stop_serial_monitor"):
                        worker.ports()
                    check(worker.api.current_port == "" and lite_config.load_gui_config().get("selected_port") == "/dev/ttyFIXTURE1",
                          "a USB drop keeps this window's claim so no other window can take the port")
                    worker.api._restore_returned_port("/dev/ttyFIXTURE1")
                    check(worker.api.current_port == "/dev/ttyFIXTURE1" and not worker.api.serial_running,
                          "a returning port is reselected without connecting")
                    with patch.object(worker.api, "_scan_ports", return_value=fixture_ports), \
                            patch.object(worker.api, "_stop_serial_monitor"):
                        worker.api.current_port = "/dev/ttyFIXTURE0"
                        check(refusal({"cmd": "monitor", "connect": True}) and not worker.api.serial_running,
                              "Connect rechecks that no other window selected the port")
                        worker.api.current_port = ""
                    peer_lock = try_lock(peer.with_name(peer.name + ".lock"))
                    started = time.monotonic()
                    claimed = lite_config.claim_serial_port("/dev/ttyFIXTURE1")
                    check(not claimed and time.monotonic() - started < 6,
                          "a busy main settings lock ends a claim within its budget instead of deadlocking")
                    peer_lock.close()
                    check(lite_config.claim_serial_port(""), "Lite releases its port claim")
                main_view = base / "main-view"
                from src.modules import platform_runtime
                lite_settings = platform_runtime.app_home(main_view) / "lite" / "settings.json"
                lite_settings.parent.mkdir(parents=True)
                lite_settings.write_text(json.dumps({"instances": {str(holder.pid): {
                    "create_time": created, "selected_port": "COM7"}}}), encoding="utf-8")
                with patch.object(platform_runtime, "APP_ROOT", main_view):
                    check(lite_config.port_occupied_owner("COM7") == str(holder.pid),
                          "the main app reads ports selected in live Lite windows")
                data = lite_config._load_raw_config(fresh=True)
                data.setdefault("instances", {})[str(holder.pid)] = {"create_time": created, "active_sketch_dir": str(source)}
                lite_config._save_raw_config(data)
                check("already open in another Lite window" in refusal({"cmd": "project", "path": str(source)}),
                      "a sketch open in another Lite window is refused")
                with patch.object(worker.api, "_scan_ports", return_value=[]):
                    worker.ports()
                check(output.events[-1] == ("sketches", {"open_elsewhere": [str(source)]}),
                      "the UI learns which sketches other Lite windows hold")
            finally:
                holder.kill()
                holder.wait()
            lite_config._pid_create_times_cache = None  # The backend caches process inventory for 2 s.
            with patch.object(lite_config, "_peer_instance_registries", lambda: ((peer,),)):
                check(lite_config.port_occupied_owner("/dev/ttyFIXTURE0") is None, "a closed window releases its port")
            check(not refusal({"cmd": "project", "path": str(source)}) and worker.source == source,
                  "a closed window releases its sketch")
            worker.protected.remove(source)  # Opened for real; the fixture may delete it afterwards.
            waiting = threading.Event()
            held = try_lock(state / "packages.lock")
            waiting.set()
            try:
                hold_lock(state / "packages.lock", budget=5, cancel=waiting)
            except InterruptedError:
                check(True, "Stop ends a wait for another window's package work")
            else:
                check(False, "Stop ends a wait for another window's package work")
            held.close()
            portal = try_lock(state / "developer-access.lock")
            with patch("subprocess.Popen") as launched:
                check("already open in another Lite window" in refusal({"cmd": "developer_access"}) and not launched.called,
                      "Developer Access opens in only one Lite window")
            portal.close()
            # A finished helper's watcher racing a relaunch must not drop the new lock,
            # and a failed launch reports its own error and frees the lock.
            stale, current = object(), object()
            worker.developer_lock = try_lock(state / "developer-access.lock")
            worker.developer_process = current
            worker._release_developer_lock(stale)
            check(worker.developer_lock is not None, "a stale portal watcher cannot release a newer launch's lock")
            worker.developer_process = None
            with patch("subprocess.Popen", side_effect=OSError("fixture launch failure")):
                try:
                    worker.dispatch({"cmd": "developer_access"})
                except OSError as exc:
                    launched = str(exc)
                else:
                    launched = ""
            probe = try_lock(state / "developer-access.lock")
            check(launched == "fixture launch failure" and worker.developer_lock is None and probe is not None,
                  "a failed portal launch reports its error and frees the portal lock")
            probe.close()
            verify_code_editor(check, worker, output, base)
            verify_ai_review(check, worker, output, base)
            verify_micropython(check, worker, base, multi_name, uno, refusal)
            verify_cloud(check, worker, base)
            verify_secret_keys(check, worker, base)
            worker.close()
            child_state = base / "protocol-state"
            program = (
                "import sys; sys.path.insert(0, sys.argv[1]); "
                # Host admission is checked above. The protocol fixture must not
                # depend on the hosted VM's physical/logical CPU topology.
                "import psutil; psutil.cpu_count=lambda logical=True: 4; "
                "import serial.tools.list_ports; serial.tools.list_ports.comports=lambda: []; "
                "import main.web_bridge; main.web_bridge.MCUWebBackendAPI._scan_ports=lambda self: []; "
                "import worker; worker.main()"
            )
            child_env = dict(os.environ, MCU_LITE_STATE=str(child_state))
            child = subprocess.run([sys.executable, "-B", "-u", "-c", program, str(ROOT / "python")],
                env=child_env, input='{"cmd":"status","id":101}\ninvalid-json\n{"cmd":"shutdown","id":102}\n',
                capture_output=True, text=True, timeout=20, check=False)
            assert child.returncode == 0, f"Worker fixture exited {child.returncode}:\n{child.stdout}\n{child.stderr}"
            frames = [json.loads(line) for line in child.stdout.splitlines()]
            check(any(frame["event"] == "ready" for frame in frames), "real worker startup publishes a protocol handshake")
            acknowledgements = [frame["data"]["id"] for frame in frames if frame["event"] == "ack"]
            check(acknowledgements == [101, 102], "command acknowledgements match exact requests and do not replay on malformed JSON")
            check(any(frame["event"] == "error" for frame in frames) and frames[-1]["event"] == "closed", "malformed requests report errors without preventing graceful shutdown")
            check(max(len(json.dumps(frame)) for frame in frames) < 1024 * 1024, "all real protocol frames fit the Rust reader budget")
            shared_state = base / "shared-state"
            multi_env = dict(child_env, MCU_LITE_STATE=str(shared_state), HOME=str(base / "multi-home"))
            (base / "multi-home").mkdir()
            first = subprocess.Popen([sys.executable, "-B", "-u", "-c", program, str(ROOT / "python")], env=multi_env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            try:
                lines = queue.Queue()
                threading.Thread(target=lambda: [lines.put(line) for line in first.stdout], daemon=True).start()
                deadline = time.monotonic() + 60
                ready = False
                while not ready and time.monotonic() < deadline:
                    try:
                        ready = json.loads(lines.get(timeout=1)).get("event") == "ready"
                    except queue.Empty:
                        pass
                check(ready and len(live_workers(shared_state)) == 1, "a Lite window registers its worker in shared state")
                second = subprocess.run([sys.executable, "-B", "-u", "-c", program, str(ROOT / "python")], env=multi_env,
                    input='{"cmd":"status","id":201}\n{"cmd":"shutdown","id":202}\n', capture_output=True, text=True,
                    timeout=60, check=False)
                frames = [json.loads(line) for line in second.stdout.splitlines()]
                check(second.returncode == 0 and any(frame["event"] == "ready" for frame in frames),
                      "a second Lite window starts beside a running one")
                check("shares its backend snapshot" in second.stderr, "a second window never rewrites the running window's backend")
                first.stdin.write('{"cmd":"shutdown"}\n')
                first.stdin.flush()
                first.wait(timeout=30)
            finally:
                if first.poll() is None:
                    first.kill()
                    first.wait()
            check(not live_workers(shared_state), "closed windows release their registration")
    print(f"\n{len(checks)} hardware-free checks passed. No device was opened and no package was downloaded.")


if __name__ == "__main__":
    main()
