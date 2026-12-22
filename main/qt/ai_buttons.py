"""Clean, Compile, Upload and Web Bundle pressed by the sketch's AI with `mcu-flasher` (main/core/ai_buttons.py),
`mcu-flasher library NAME`, which installs a library the user asked the AI for (main/core/library_install.py), and
`mcu-flasher flavour`, which reads or sets the sketch's Flavour as the Flavour menu does (main/core/board_flavour.py).

Twice a second a worker looks for the command's request in the open sketch's build cache. MCU Flasher
presses the button as a click would, so the user watches the action in the Build Console, then answers
with its outcome and the Build Console's text, which the command prints for the AI.
"""
from __future__ import annotations

import time
from concurrent.futures.thread import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from main.core.ai_buttons import BUTTONS, EXPIRY_SECONDS, FOLDER, REQUEST, STATE, read_json, remove, write_json
from main.core.constants import PROJECT_BUILD_CACHE_DIR

OUTPUT_LIMIT = 64 * 1024  # Characters of Build Console text in an answer; the log file holds more.


def flavour_pick(state: dict, menu_name: str, option_name: str) -> tuple[dict, dict]:
    """The menu and option a request names, by ID or by name (any case); OPTION `default` is the menu's default."""
    fold = lambda text: " ".join(str(text).split()).casefold()
    menus = state.get("menus") or []
    menu = next((row for row in menus if fold(row["id"]) == fold(menu_name)), None) or next(
        (row for row in menus if fold(row["title"]) == fold(menu_name)), None)
    if menu is None:
        raise ValueError(f"{state.get('board') or 'This board'} has no option {menu_name!r}. "
                         f"Its menus: {', '.join(row['id'] for row in menus)}.")
    if fold(option_name) == "default":
        option_name = menu["default"]
    options = [row for row in menu["options"] if row.get("supported", True)]
    option = next((row for row in options if fold(row["id"]) == fold(option_name)), None) or next(
        (row for row in options if fold(row["label"]) == fold(option_name)), None)
    if option is None:
        raise ValueError(f"{menu['title']} ({menu['id']}) has no option {option_name!r} in this build. Its options: "
                         + ", ".join(f"{row['id']} ({row['label']})" for row in options) + ".")
    return menu, option


def flavour_text(state: dict) -> str:
    """The Flavour as the command prints it: each menu's ID, title and current option, then its options."""
    lines = [f"Flavour of {state.get('board') or 'the selected board'} for this sketch "
             f"({state.get('changed', 0)} changed from the defaults):"]
    for menu in state.get("menus") or []:
        labels = {row["id"]: row["label"] for row in menu["options"]}
        current = f"{menu['selected']} ({labels.get(menu['selected'], menu['selected'])})"
        default = "" if menu["selected"] == menu["default"] else f", default {menu['default']}"
        lines.append(f"- {menu['id']} · {menu['title']}: {current}{default}")
        lines.append("    options: " + ", ".join(
            f"{row['id']} ({row['label']})" + ("" if row.get("supported", True) else " [not in this build]")
            for row in menu["options"]))
    return "\n".join(lines)


def _take(folder: Path) -> dict | None:
    """The waiting request, removed so it is pressed once; the command may have withdrawn it."""
    request = read_json(folder / REQUEST)
    return request if request is not None and remove(folder / REQUEST) else None


class AIButtons(QObject):
    _found = Signal(object, object)  # The folder looked in and its request, from the worker.
    _installed = Signal(object, object)  # A library install's record and result, from its worker.

    def __init__(self, backend, toolbar, monitor_logs, sig_bus, parent: QObject | None = None, *,
                 upload_speed=None, flavour_restored=None):
        super().__init__(parent)
        self._backend, self._toolbar, self._logs, self._bus = backend, toolbar, monitor_logs, sig_bus
        # The window's own ways to change the upload speed and to follow a restore, as its Flavour menu does.
        self._upload_speed, self._flavour_restored = upload_speed, flavour_restored
        self._io = ThreadPoolExecutor(1, thread_name_prefix="MCU_AIButtons")
        self._library_io = ThreadPoolExecutor(1, thread_name_prefix="MCU_AILibrary")  # Downloads take a while.
        self._looking = False
        self._records: dict[Path, dict] = {}  # Per folder: the latest picked id, press and refusal.
        self._running: dict | None = None
        self._quiet = 0
        self._found.connect(self._on_request)
        self._installed.connect(self._on_installed)
        sig_bus.operation_phase.connect(self._on_phase)
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _folder(self) -> Path | None:
        project = getattr(self._backend, "sketch_dir_path", None)
        return Path(project) / PROJECT_BUILD_CACHE_DIR / FOLDER if project else None

    def _save(self, folder: Path) -> None:
        self._io.submit(write_json, folder / STATE, dict(self._records.get(folder, {})))

    def _note(self, folder: Path, **fields) -> None:
        self._records.setdefault(folder, {}).update(fields)
        self._save(folder)

    @Slot()
    def _tick(self) -> None:
        running = self._running
        if running is not None:
            if time.time() - running["alive"] >= 10:
                running["alive"] = time.time()
                self._note(running["folder"], pressed=self._public(running))
            # Every action ends with an idle phase; this only covers one that never arrives.
            # A library install runs beside the toolbar and answers from its own worker.
            self._quiet = 0 if running["button"] == "library" or self._toolbar._is_busy() else self._quiet + 1
            if self._quiet > 10:
                self._finish(False)
        folder = self._folder()
        if self._looking or folder is None:
            return
        self._looking = True

        def found(future, folder=folder):
            try:
                self._found.emit(folder, None if future.exception() else future.result())
            except RuntimeError:
                pass  # The window closed meanwhile.

        self._io.submit(_take, folder).add_done_callback(found)

    @staticmethod
    def _public(record: dict) -> dict:
        return {key: value for key, value in record.items() if key != "folder"}

    @Slot(object, object)
    def _on_request(self, folder: Path, request: dict | None) -> None:
        self._looking = False
        if not request:
            return
        ident, button = str(request.get("id") or ""), request.get("button")
        try:
            age = time.time() - float(request.get("created") or 0)
        except (TypeError, ValueError):
            return
        if not ident or button not in BUTTONS or not -EXPIRY_SECONDS < age < EXPIRY_SECONDS:
            return  # Malformed, or left by a command that has given up: never pressed late.
        self._note(folder, picked=ident)
        if self._running is not None:
            return self._refuse(folder, ident, button, f"MCU Flasher is still running "
                                f"{BUTTONS[self._running['button']]} from the AI. Wait for it: mcu-flasher wait")
        if folder != self._folder():
            return self._refuse(folder, ident, button, "MCU Flasher opened another sketch meanwhile.")
        if button == "web-bundle":
            return self._web_bundle(folder, ident)
        if button == "library":
            return self._library(folder, ident, str(request.get("library") or "").strip())
        if button == "flavour":
            flavour = request.get("flavour")
            return self._flavour(folder, ident, flavour if isinstance(flavour, dict) else {})
        self._toolbar.press(button, lambda reason: self._answer(folder, ident, button, reason))

    def _web_bundle(self, folder: Path, ident: str) -> None:
        """The + chip's Web Bundle. It is done at once, so the answer is its outcome."""
        result = self._backend.add_web_bundle()
        if not result.get("success"):
            return self._refuse(folder, ident, "web-bundle", str(result.get("error") or "it could not be created."))
        note = str(result.get("message") or "")
        self._tell("Web Bundle", note)
        now = time.time()
        self._note(folder, pressed={"id": ident, "button": "web-bundle", "state": "done", "ok": True, "note": note,
                                    "started": now, "alive": now, "finished": now})

    def _flavour(self, folder: Path, ident: str, request: dict) -> None:
        """List, set or restore the sketch's Flavour as the Flavour menu does; the answer lists it."""
        backend = self._backend
        try:
            state = backend.flavour_state()
        except Exception as error:
            return self._refuse(folder, ident, "flavour", f"The board's options could not be read: {error}")
        if not state.get("available"):
            return self._refuse(folder, ident, "flavour", str(state.get("reason") or "This board has no options."))
        restore, pairs = request.get("restore") is True, request.get("set") or []
        if (restore or pairs) and (backend.is_compile_or_upload_active() or self._toolbar._is_busy()):
            return self._refuse(folder, ident, "flavour", "Board options cannot change while MCU Flasher compiles "
                                                          "or uploads. Try again when it finishes.")
        try:
            wanted = [flavour_pick(state, menu, option) for menu, option in pairs]
        except (TypeError, ValueError) as error:
            return self._refuse(folder, ident, "flavour", str(error))
        changed = []
        try:
            if restore:
                backend.restore_flavour()
                if self._flavour_restored is not None:
                    self._flavour_restored()
                changed.append("every option back to its default")
            from main.core.board_flavour import UPLOAD_SPEED_MENU
            for menu, option in wanted:
                if menu["selected"] == option["id"]:
                    continue
                if menu["id"] == UPLOAD_SPEED_MENU and self._upload_speed is not None:
                    self._upload_speed(option["id"])  # Through Controls, as the menu does.
                else:
                    backend.set_flavour(menu["id"], option["id"])
                changed.append(f"{menu['title']}: {option['label']}")
            state = backend.flavour_state()
        except Exception as error:
            return self._refuse(folder, ident, "flavour", f"The Flavour did not change: {error}")
        note = flavour_text(state)
        if changed:
            note = "Changed " + "; ".join(changed) + ". The next Compile uses it.\n" + note
            self._backend.emit("notification", {"title": "The AI changed the Flavour",
                                                "message": "The AI set " + "; ".join(changed)
                                                + " for this sketch. Flavour > Restore to default undoes it.",
                                                "type": "info"})
        now = time.time()
        self._note(folder, pressed={"id": ident, "button": "flavour", "state": "done", "ok": True, "note": note,
                                    "started": now, "alive": now, "finished": now})

    def _library(self, folder: Path, ident: str, name: str) -> None:
        """Install the library the user asked the AI for, as the Library Manager's Download does."""
        if not name:
            return self._refuse(folder, ident, "library", 'Name the library: mcu-flasher library "Adafruit NeoPixel"')
        if self._backend.is_busy or self._backend.active_operation or self._toolbar._is_busy():
            return self._refuse(folder, ident, "library", "MCU Flasher is busy with another action. "
                                                          "Try again when it finishes.")
        now = time.time()
        running = {"id": ident, "button": "library", "library": name, "state": "running", "started": now,
                   "alive": now, "folder": folder}
        self._running = running
        self._backend.emit("notification", {"title": "The AI is installing a library",
                                            "message": f"The AI asked MCU Flasher to install {name}.", "type": "info"})
        self._note(folder, pressed=self._public(running))

        def done(future):
            try:
                result = future.result()
            except Exception as error:  # The install answers in its result; this covers the unexpected.
                result = {"success": False, "message": f"{name} could not be installed: {error}"}
            try:
                self._installed.emit(running, result)
            except RuntimeError:
                pass  # The window closed meanwhile.

        from main.core.library_install import install_library
        self._library_io.submit(install_library, name).add_done_callback(done)

    @Slot(object, object)
    def _on_installed(self, running: dict, result: dict) -> None:
        if self._running is not running:
            return
        self._running = None
        ok, note = result.get("success") is True, str(result.get("message") or "")
        running.update(state="done", ok=ok, note=note, output="", finished=time.time())
        self._note(running["folder"], pressed=self._public(running))
        self._backend.emit("notification", {"title": "Library installed" if ok else "Library not installed",
                                            "message": note, "type": "success" if ok else "error"})

    def _refuse(self, folder: Path, ident: str, button: str, reason: str) -> None:
        self._note(folder, refused={"id": ident, "button": button, "reason": reason})

    def _answer(self, folder: Path, ident: str, button: str, reason: str) -> None:
        if reason:
            return self._refuse(folder, ident, button, reason)
        now = time.time()
        self._running = {"id": ident, "button": button, "state": "running", "started": now, "alive": now,
                         "folder": folder}
        self._quiet = 0
        self._tell(BUTTONS[button])
        self._note(folder, pressed=self._public(self._running))

    def _tell(self, label: str, outcome: str = "") -> None:
        """A press by the AI is news for the user, not build output: it goes to the notifications,
        out of the Build Console the AI reads back."""
        self._backend.emit("notification", {"title": f"The AI pressed {label}",
                                            "message": outcome or f"The AI pressed {label} for this sketch.",
                                            "type": "info"})

    @Slot(dict)
    def _on_phase(self, payload: dict) -> None:
        backend, running = self._backend, self._running
        if running is None or running["button"] == "library" or payload.get("is_busy") or backend.is_busy \
                or backend.active_operation:
            return  # Still working, or an earlier action's idle arriving late.
        if payload.get("op") not in (None, "", running["button"]):
            return  # Another action's outcome (each button's operation is named after it).
        ok = payload.get("success") is True
        # Its last lines may still wait in the console queue; let them reach the screen first.
        QTimer.singleShot(300, self, lambda: self._finish(ok))

    def _finish(self, ok: bool) -> None:
        running, self._running = self._running, None
        if running is None:
            return
        try:
            self._bus.flush_pending_logs("console")
        except (AttributeError, RuntimeError):
            pass
        output = self._logs.build_console()[-OUTPUT_LIMIT:] if self._logs is not None else ""
        running.update(state="done", ok=ok, output=output, finished=time.time())
        self._note(running["folder"], pressed=self._public(running))
