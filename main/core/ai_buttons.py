"""`mcu-flasher`: the sketch's AI presses MCU Flasher's Clean, Compile and Upload buttons, and the + chip's Web Bundle,
installs a library and reads or sets the sketch's Flavour (the board's Arduino IDE options).

The command runs in an assistant's terminal (src/agent-bin puts it on PATH there). It leaves a request in
the open sketch's build cache; MCU Flasher (main/qt/ai_buttons.py) presses the button as a click would,
so the user watches the action in the Build Console, and answers with its outcome and the Build Console's
text, which the command prints. Standard library only: the launchers run this file with `python -I`.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

CACHE = ".mcu_flasher_build_cache"  # main.core.constants.PROJECT_BUILD_CACHE_DIR
FOLDER = "ai_buttons"
REQUEST = "request.json"
STATE = "state.json"
BUTTONS = {"clean": "Clean", "compile": "Compile", "upload": "Upload", "web-bundle": "Web Bundle",
           "library": "Install library", "flavour": "Flavour"}
SKETCH_VARIABLE = "MCU_FLASHER_SKETCH"  # Set for the app's terminals: the sketch they opened in.
PICKUP_SECONDS = 15.0  # MCU Flasher looks for a request twice a second.
EXPIRY_SECONDS = 30.0  # MCU Flasher never presses an older request: its command has given up.
ANSWER_SECONDS = 60.0  # From pickup to press: Compile and Upload save the editor first (30 s at most).
SILENCE_SECONDS = 60.0  # MCU Flasher renews a running press every 10 s.
SHOWN_LINES = 120
USAGE = """usage: mcu-flasher clean | compile | upload | web-bundle | wait
       mcu-flasher library NAME[@VERSION]
       mcu-flasher flavour [MENU=OPTION ...] | flavour default

Presses that button in MCU Flasher for the sketch it has open, so the user watches it in the Build Console,
then prints the outcome with the Build Console's last lines. `wait` waits for the press still running.
`web-bundle` adds the sketch's Web Bundle (data/index.html, style.css and app.js), as the + chip does.
`library` installs an Arduino library from the Arduino library index, as the Library Manager's Download does,
where every Compile finds it: its latest release, or the one after an @. Use it only when the user asks
for a library. NAME is the library's name (e.g. "Adafruit NeoPixel") or one of its headers.
`flavour` lists the sketch's Flavour, the selected board's Arduino IDE options (Tools menu), with each option's
ID; `flavour MENU=OPTION ...` keeps those options with this sketch for the next Compile (MENU and OPTION by ID or
by their names; OPTION `default` puts that menu back), and `flavour default` puts every option back.
Exit status: 0 succeeded, 1 failed, 2 not pressed (the reason is printed), 3 MCU Flasher did not answer."""


def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # Missing, or being replaced right now: the next look finds it.
    return data if isinstance(data, dict) else None


def write_json(path: Path, data: dict) -> bool:
    """Replace atomically; Windows refuses while the other side reads, so try again briefly."""
    scratch = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    for _attempt in range(20):
        try:
            scratch.write_text(json.dumps(data), encoding="utf-8")
            os.replace(scratch, path)
            return True
        except PermissionError:
            time.sleep(0.05)
        except OSError:
            break
    try:
        scratch.unlink()
    except OSError:
        pass
    return False


def remove(path: Path) -> bool:
    for _attempt in range(20):
        try:
            path.unlink()
            return True
        except PermissionError:
            time.sleep(0.05)
        except OSError:
            return False
    return False


def sketch_folder(start: Path, environment) -> Path | None:
    """The sketch around the working directory, else the one the terminal opened in."""
    for folder in (start, *start.parents):
        if (folder / CACHE).is_dir():
            return folder
    opened = environment.get(SKETCH_VARIABLE)
    if opened and (Path(opened) / CACHE).is_dir():
        return Path(opened)
    return None


def _say(text: str = "") -> None:
    print(text, flush=True)


def _outcome(record: dict) -> int:
    name = BUTTONS.get(record.get("button"), "The action")
    if record.get("note"):
        _say(str(record["note"]))
    lines = str(record.get("output") or "").rstrip("\n").splitlines()
    if lines:
        shown = lines[-SHOWN_LINES:]
        heading = "Build Console" if len(shown) == len(lines) else \
            f"Build Console, last {len(shown)} lines (all of it: {CACHE}/build_console.log)"
        _say(f"----- {heading} -----")
        for line in shown:
            _say(line)
        _say("-----")
    if record.get("button") == "library":
        _say("The library is installed." if record.get("ok") is True else "The library was not installed.")
        return 0 if record.get("ok") is True else 1
    if record.get("button") == "flavour":
        return 0 if record.get("ok") is True else 1
    if record.get("ok") is True:
        _say(f"{name} succeeded.")
        return 0
    _say(f"{name} failed or was stopped: the Build Console above says why.")
    return 1


def wait(folder: Path, ident: str | None) -> int:
    """Until the press finishes; without an id, the one MCU Flasher is running or ran last."""
    while True:
        record = (read_json(folder / STATE) or {}).get("pressed") or {}
        if ident is None:
            if not record.get("id"):
                _say("mcu-flasher: there is no button press to wait for.")
                return 2
            ident = record["id"]
        if record.get("id") != ident:
            _say("mcu-flasher: another button press followed this one. Read the Build Console's log "
                 f"({CACHE}/build_console.log) for its output.")
            return 1
        if record.get("state") == "done":
            return _outcome(record)
        if time.time() - float(record.get("alive") or 0) > SILENCE_SECONDS:
            _say("mcu-flasher: MCU Flasher stopped answering while the button ran. Ask the user whether it is open.")
            return 3
        time.sleep(0.5)


def flavour_request(words: list[str]) -> dict | None:
    """``flavour``'s words as a request: {} lists, {"restore": True} restores, {"set": [[MENU, OPTION], ...]}
    sets. None when a word is not MENU=OPTION."""
    if not words:
        return {}
    if [word.casefold() for word in words] in (["default"], ["defaults"]):
        return {"restore": True}
    pairs = []
    for word in words:
        menu, sign, option = word.partition("=")
        if not sign or not menu.strip() or not option.strip():
            return None
        pairs.append([menu.strip(), option.strip()])
    return {"set": pairs}


def press(folder: Path, button: str, library: str = "", flavour: dict | None = None) -> int:
    name = BUTTONS[button]
    request = folder / REQUEST
    try:
        folder.mkdir(exist_ok=True)
    except OSError as exc:
        _say(f"mcu-flasher: cannot reach the sketch's build cache: {exc}")
        return 3
    queued = read_json(request)
    if queued and abs(time.time() - float(queued.get("created") or 0)) < PICKUP_SECONDS:
        _say("mcu-flasher: another button press is waiting for MCU Flasher. Try again in a moment.")
        return 2
    ident = uuid.uuid4().hex
    entry = {"id": ident, "button": button, "created": time.time()}
    if library:
        entry["library"] = library
    if flavour is not None:
        entry["flavour"] = flavour
    if not write_json(request, entry):
        _say("mcu-flasher: cannot write the request into the sketch's build cache.")
        return 3
    deadline, extended, picked = time.monotonic() + PICKUP_SECONDS, False, None
    while True:
        state = read_json(folder / STATE) or {}
        refused = state.get("refused") or {}
        if refused.get("id") == ident:
            verb = ("install the library" if button == "library" else "change the Flavour" if button == "flavour"
                    else f"press {name}")
            _say(f"MCU Flasher did not {verb}: {refused.get('reason') or 'it is not ready.'}")
            return 2
        pressed = state.get("pressed") or {}
        if pressed.get("id") == ident:
            if pressed.get("state") != "done" and button == "library":
                _say(f"MCU Flasher is installing {library}; waiting for it to finish.")
            elif pressed.get("state") != "done":  # Web Bundle is done as it is pressed.
                _say(f"MCU Flasher pressed {name}. The user is watching it in the Build Console; waiting for it to finish.")
            return wait(folder, ident)
        if state.get("picked") == ident and picked is None:
            picked = time.monotonic()
        if picked is not None and time.monotonic() - picked > ANSWER_SECONDS:
            _say(f"mcu-flasher: MCU Flasher took the request but did not press {name}. Ask the user to check it.")
            return 3
        if picked is None and time.monotonic() > deadline:
            withdrawn = (read_json(request) or {}).get("id") == ident and remove(request)
            if withdrawn or extended:
                _say("mcu-flasher: MCU Flasher did not answer. Ask the user to open this sketch in MCU Flasher, "
                     "then try again.")
                return 3
            extended, deadline = True, time.monotonic() + PICKUP_SECONDS  # Taken just now: its answer follows.
        time.sleep(0.25)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    library = " ".join(args[1:]).strip() if args[:1] == ["library"] else ""
    flavour = flavour_request(args[1:]) if args[:1] == ["flavour"] else None
    if args[:1] == ["flavour"]:
        if flavour is None:
            _say(USAGE)
            return 2
    elif (args[:1] == ["library"] and not library) or (args[:1] != ["library"] and (
            len(args) != 1 or args[0] not in (*BUTTONS, "wait"))):
        _say(USAGE)
        return 0 if args in (["-h"], ["--help"], ["help"]) else 2
    sketch = sketch_folder(Path.cwd(), os.environ)
    if sketch is None:
        _say("mcu-flasher: run it in the sketch folder that MCU Flasher has open.")
        return 3
    folder = sketch / CACHE / FOLDER
    try:
        return wait(folder, None) if args[0] == "wait" else press(folder, args[0], library, flavour)
    except KeyboardInterrupt:
        return 130  # The press itself goes on in MCU Flasher: `mcu-flasher wait` follows it again.


if __name__ == "__main__":
    sys.exit(main())
