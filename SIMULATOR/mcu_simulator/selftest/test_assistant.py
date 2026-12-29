#!/usr/bin/env python3
"""The AI tab: its ``sim`` commands reach the window from another program, and its instructions are in the project."""
import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parents[1])]

from PySide6.QtCore import QEvent, QSettings, Qt, Signal
from PySide6.QtGui import QImage, QKeyEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from gui import palette, theme
from gui.assistant import SIM, SOURCE, AssistantPage
from gui.board_sketches import recent_projects
from gui.main_window import MainWindow
from gui.projects import SaveProject, new_project
from main.qt.ai_panel import AIPanel
from main.core import config, file_utils
from main.core.simulator_link import ASSISTANT_FOLDER
from main.platforms.ubuntu_assistant import prepare_context
from sim.host import WINDOWS

SKETCH = """void setup() { Serial.begin(115200); pinMode(13, OUTPUT); pinMode(2, INPUT); }
void loop() {
  digitalWrite(13, digitalRead(2));
  Serial.println(digitalRead(2) ? "down" : "up");
  if (Serial.available()) Serial.println("got " + Serial.readStringUntil('\\n'));
  delay(100);
}
"""


class Panel(QWidget):
    """Stands in for MCU Flasher's panel, which would look for the computer's assistants."""

    def __init__(self):
        super().__init__()
        self.running, self.calls = False, []

    def resume_project(self, path, restart):
        self.calls.append((Path(path).name, restart))
        self.running = self.running or restart

    def retire_for_project_change(self):
        was, self.running = self.running, False
        return was, ()

    def apply_theme(self, _mode):
        pass

    def shutdown(self):
        self.calls.append("shutdown")


def start(root, *words):
    shell = [str(root / ASSISTANT_FOLDER / "sim.cmd")] if WINDOWS else ["sh", str(root / ASSISTANT_FOLDER / "sim")]
    return subprocess.Popen([*shell, *words], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8")


def answer(app, process, seconds=120):
    said, end = [], time.monotonic() + seconds
    reader = threading.Thread(target=lambda: said.extend(process.communicate()), daemon=True)
    reader.start()  # a pipe on Windows holds 4 KB, and `sim help` is longer
    while reader.is_alive():
        assert time.monotonic() < end, process.args
        app.processEvents()
        time.sleep(.005)
    out, error = said
    return process.returncode, (out or error).strip()


def check_ghost(app, folder, window, page, panel) -> Path:
    """The assistant works in a project that is not saved yet. Saving moves the work, and leaving it removes it."""
    ghost = window._folder.root
    assert ghost.is_relative_to(Path(folder) / "cache") and panel.calls[-1] == (ghost.name, False), page._message.text()
    assert window._saved_folder is None and not window._unsaved() and "Ghost Sketch" in window.windowTitle()
    board = answer(app, start(ghost, "add", "board:uno"))[1].split()[0]
    source = next((ghost / "sketches").glob("*/*.ino"))
    source.write_text(SKETCH, encoding="utf-8")
    assert "did not save" in answer(app, start(ghost, "status"))[1] and "Ctrl+S" in answer(app, start(ghost, "save"))[1]
    assert window._programs[board].sketch.files.sketch().text == SKETCH and window._unsaved()
    assert str(ghost) not in recent_projects()

    (ghost / "plan.md").write_text("Blink first", encoding="utf-8")
    panel.running = True
    with patch.object(SaveProject, "ask", return_value=(str(folder), "First")) as ask:
        assert window._choose_save_project() and ask.call_args.kwargs == {"moves_assistant": True}
    first = Path(folder) / "First"
    assert not ghost.exists() and panel.calls[-1] == ("First", True) and not window._unsaved()
    assert (first / "First.mcusim").is_file() and (first / "plan.md").is_file() and recent_projects()[0] == str(first)
    assert window._programs[board].sketch.files.folder.root == first / source.parent.relative_to(ghost)
    assert (first / source.relative_to(ghost)).read_text(encoding="utf-8") == SKETCH

    def new():
        window._replace_project(new_project())
        assert window._folder is None, "A project gets a ghost folder when the AI tab opens"
        window.tabs.setCurrentWidget(page)
        app.processEvents()
        return window._folder.root

    ghost = new()
    assert ghost.is_dir() and not window._unsaved()
    (ghost / "plan.md").write_text("Blink first", encoding="utf-8")
    assert window._unsaved(), "What the assistant wrote is not dropped without a question"
    other = new()
    assert not ghost.exists() and other.is_dir()
    panel.running = False
    page._restart = False
    with patch.object(SaveProject, "ask", return_value=(str(folder), "Lamp")):
        assert window._choose_save_project()
    print("An assistant works in a ghost sketch, and the work moves when it is saved")
    return Path(folder) / "Lamp"


def check_session(app, folder) -> None:
    window = MainWindow(project=new_project())
    page, panel = window.assistant, Panel()
    page._make_panel = lambda: (page._pages.addWidget(panel), panel)[1]
    window.show()
    window.tabs.setCurrentWidget(page)
    app.processEvents()
    root = check_ghost(app, folder, window, page, panel)
    assert page._pages.currentWidget() is panel and panel.calls[-1] == ("Lamp", False), page._message.text()

    def sim(*words, ok=True):
        code, text = answer(app, start(root, *words))
        assert (code == 0) == ok, (words, text)
        return text

    try:
        help_text = sim()
        assert all(f"sim {name}" in help_text for name in ("add KIND", "wire ID.PIN", "upload", "serial", "screenshot"))
        assert "empty" in sim("circuit") and "no part 'lamp'" in sim("add", "lamp", ok=False)
        assert "no command 'format'" in sim("format", ok=False) and "Use: sim move ID X Y" in sim("move", "mcu", ok=False)
        assert "choice" not in sim("parts", "led") and "board:uno" in sim("parts")

        # Its board gets a sketch folder at once, and the person stays on the AI tab.
        board = sim("add", "board:uno").split()[0]
        source = next((root / "sketches").glob("*/*.ino"))
        assert board in window._programs and window.tabs.currentWidget() is page
        assert source.relative_to(root).as_posix() in sim("status")

        # An ATtiny has no serial port, and gets its program through the Uno. Putting ArduinoISP there keeps the Uno's own sketch.
        chip = sim("add", "board:attiny85", "1500", "60").split()[0]
        assert "RX pin of another board" in sim("serial", chip, ok=False) and "needs no programmer" in sim("isp", board, ok=False)
        assert "missing Wire D10" in (list_ := sim("isp", chip)) and "done    ArduinoISP" in list_, list_
        sim("wire", f"{board}.10", f"{chip}.RES")
        assert "done    Wire D10 of the Uno to RESET" in sim("isp", chip)
        sim("delete", chip)

        # The buttons of a micro:bit are its own, and they work while the circuit runs.
        micro = sim("add", "board:microbit", "1500", "60").split()[0]
        assert "sim play" in sim("press", f"{micro}.A", ok=False) and "is a board" in sim("press", micro, ok=False)
        window.scene.set_editable(False)
        sim("hold", f"{micro}.A")
        assert window.scene.boards[micro].held_buttons == {"A"}
        sim("release", f"{micro}.A")
        assert not window.scene.boards[micro].held_buttons
        window.scene.set_editable(True)
        keys = sim("add", "keypad-4x4", "900", "900").split()[0]
        assert f"{keys}.1" in sim("press", keys, ok=False) and "has no key E" in sim("press", f"{keys}.E", ok=False)
        assert "sim play" in sim("press", f"{keys}.5", ok=False)
        window.scene.set_editable(False)
        window.engine.set_live(True)
        sim("hold", f"{keys}.5"), sim("hold", f"{keys}.#")
        assert window.engine.part(keys).held == ("5", "#")
        sim("release", f"{keys}.5"), sim("press", f"{keys}.A", "0.05")
        assert window.engine.part(keys).down == ("#",)
        window.engine.set_live(False)
        window.engine.part(keys).hold(False)
        window.scene.set_editable(True)

        # A key of the person's keyboard for a button or a switch. One in use only moves when that is said.
        button = sim("add", "button", "900", "1300").split()[0]
        assert "no key" in sim("key", button) and sim("key", button, "q").endswith(": Q") and sim("key", f"{micro}.a", "Space").endswith("button A: Space")
        assert f"already works Pushbutton · {button}" in sim("key", f"{keys}.5", "Q", ok=False)
        assert sim("key", f"{keys}.5", "Q", "move").endswith("key 5: Q") and "no key" in sim("key", button)
        assert len(sim("key", keys).splitlines()) == 16 and "keys 5:Q" in sim("circuit")
        assert "cannot be used" in sim("key", button, "F5", ok=False) and "such as" in sim("key", keys, "W", ok=False)
        assert "no button" in sim("key", sim("add", "led", "1200", "1300").split()[0], "W", ok=False)
        assert "no key" in sim("key", f"{keys}.5", "none") and "keys 5" not in sim("circuit")
        sim("undo")
        assert "keys 5:Q" in sim("circuit")
        sim("delete", button, next(uid for uid, item in window.scene.part_items.items() if item.part.KIND == "led"))
        sim("delete", micro, keys)
        # A sketch in each language of the board, by one word.
        assert f"sketches/Plain/Plain.c runs on {board}" in sim("sketch", board, "new", "Plain", "c")
        assert "Name one of: arduino, c" in sim("sketch", board, "new", "Snake", "micropython", ok=False)
        assert f"sketches/Lamp/Lamp.c runs on {board}" in sim("sketch", board, "new", "Lamp"), "The language stays"
        assert f"sketches/Lamp/Lamp.ino runs on {board}" in (sim("sketch", board, "rename", "Old"), sim("sketch", board, "new", "Lamp", "arduino"))[1]
        chip = sim("add", "board:esp32", "3500", "0").split()[0]
        assert f"sketches/Snake/main.py runs on {chip}" in sim("sketch", chip, "new", "Snake", "micropython")
        assert "Snake is written in MicroPython" in (sim("delete", chip), sim("sketch", board, "use", "Snake", ok=False))[1]
        source = root / "sketches/Lamp/Lamp.ino"

        bread = sim("add", "breadboard-small", "700", "60").split()[0]
        button = sim("add", "button", "900", "420").split()[0]
        lamp = sim("add", "led", "1200", "60", "color=green").split()[0]
        resistor, pull = (sim("add", "resistor", x, "420", "ohms=" + ohms).split()[0] for x, ohms in (("1000", "220"), ("1100", "10000")))
        # The first button comes with what it needs in practice, and the second one without a repetition.
        assert "in practice: always with a 10 kΩ resistor" in sim("parts", "button")
        assert "in practice" in (spare := sim("add", "pot")) and "in practice" not in (second := sim("add", "pot"))
        sim("delete", spare.split()[0], second.split()[0])
        assert "watts=4" in sim("set", pull, "watts=4") and "off limits" in sim("help")
        assert window.engine.part(lamp).props["color"] == "green"
        before = sim("circuit")
        assert "no property" in sim("add", "led", "0", "0", "colour=red", ok=False) and sim("circuit") == before
        pins = [pad.name for pad in window.scene.part_items[button].pads()]
        plugged = sim("plug", f"{resistor}.1", f"{bread}.A3")
        assert f"{resistor} into {bread}: 1 in A3" in plugged, plugged
        assert f"{bread}.A3 at" in sim("pins", bread)
        for ends in ((f"{board}.13", f"{bread}.B3", "blue"), (f"{resistor}.2", f"{lamp}.A"), (f"{lamp}.K", f"{board}.GND1"),
                     (f"{board}.5V", f"{button}.{pins[0]}"), (f"{button}.{pins[-1]}", f"{board}.2"),
                     (f"{board}.2", f"{pull}.1"), (f"{pull}.2", f"{board}.GND2")):
            sim("wire", *ends)
        assert f"{resistor}.1" in sim("pins", board), "A pin is joined through the breadboard"
        phone, router, meter = (sim("add", kind, str(x), "700").split()[0] for x, kind in
                                ((0, "ble-phone"), (200, "wifi-router"), (500, "multimeter")))
        sim("wire", f"{meter}.V", f"{board}.5V"), sim("wire", f"{meter}.COM", f"{board}.GND")
        wires = len(window.scene.wire_items)
        sim("delete", next(iter(window.scene.wire_items)))
        assert len(window.scene.wire_items) == wires - 1
        sim("undo")
        assert len(window.scene.wire_items) == wires

        # It sees how the schematic and the map are drawn, and arranges both. No part and no wire goes away.
        kept = dict(window.scene.wire_signatures)
        drawn = sim("schematic")
        assert f"wire of {lamp}." in drawn and f"{resistor} R" in drawn and bread not in drawn.split("\nnet")[0], drawn
        assert " at 700,210" in sim("schematic", "move", lamp, "701", "212") and window.scene.schematic_layout is not None
        assert "turned 45°" in sim("turn", lamp, "45") and "turned 45°" not in sim("turn", lamp, "315")
        assert "steps of 45" in sim("turn", lamp, "30", ok=False) and "steps of 90" in sim("turn", bread, "45", ok=False)
        assert "turned 90°" in sim("schematic", "turn", lamp) and "mirrored" in sim("schematic", "mirror", lamp)
        rows = sim("schematic", "align", "row", lamp, resistor).splitlines()[:2]
        assert len({row.partition(" at ")[2].partition(",")[2].partition(" ")[0].strip(",") for row in rows}) == 1, rows
        assert "800,400" in (led := sim("schematic", "route", f"{resistor}.2", "800,400", "900,300")) and "by hand" in led, led
        across = sim("schematic", "route", f"{resistor}.2", "2000,40", "-60,40")
        assert "cross at" in across, across
        assert "by hand" not in sim("schematic", "route", f"{resistor}.2", "auto")
        window._canvas_tabs.setCurrentWidget(window._schematic_tab)
        drawing = window._schematic_canvas.viewport
        sim("schematic", "move", lamp, "700", "420")
        assert drawing.scene.symbol(lamp).position.y() == 420, "The person sees it at once"
        window._canvas_tabs.setCurrentWidget(window.view)
        assert window.scene.wire_signatures == kept
        assert f"{board}.12" in sim("schematic", "rewire", f"{board}.13", f"{board}.12") and window.scene.wire_signatures != kept
        sim("schematic", "rewire", f"{board}.12", f"{board}.13")
        assert "is not in the schematic" in sim("schematic", "turn", bread, ok=False)
        assert "schematic align" in sim("schematic", "paint", ok=False)
        sim("schematic", "arrange")
        assert window.scene.schematic_layout is None
        wire = next(uid for uid, ends in window.scene.wire_signatures.items() if (lamp, "K") in ends)
        assert "1200,500" in sim("route", wire, "1200,500") and "by hand" in sim("circuit")
        assert "by hand" not in sim("route", wire, "auto") and "not a place" in sim("route", wire, "12", ok=False)
        sim("align", "column", lamp, pull)
        spots = [item.mapRectToScene(item.wire_body()).center().x() for item in
                 (window.scene.part_items[uid] for uid in (lamp, pull))]
        assert abs(spots[0] - spots[1]) <= 8, spots

        # It reads what is untidy on the map, and rearranges the loose parts. The wires stay on their pins.
        sim("move", lamp, "-600", "900", pull, "1500", "-400", button, "-700", "-500")
        far = window.scene.part_items[pull].pos()
        assert abs(far.x() - 1500) < 8 and "three words" in sim("move", lamp, "1", "2", "3", ok=False)
        told, kept, place = sim("layout"), window.scene.wire_signatures.copy(), window.scene.part_items[bread].pos()
        assert " crossings, " in told and f"{lamp}.K" in told, told
        found = sim("arrange")
        crossings = [int(line.split(": ")[1].split()[0]) for line in found.splitlines()[:2]]
        assert found.startswith("before: ") and crossings[1] <= crossings[0], found
        assert window.scene.wire_signatures == kept and window.scene.part_items[bread].pos() == place
        assert abs(window.scene.part_items[pull].x()) < 1400 and "is a board" in sim("arrange", board, ok=False)
        sim("undo")
        assert window.scene.part_items[pull].pos() == far, "All of it is one step"
        sim("redo")

        # Several commands in one call are one after the other, and the rest waits when one is refused.
        told = sim("batch", f"move {lamp} 900 700", f"move {pull} 1000 700", "circuit")
        assert told.count("[move ") == 2 and "[circuit]" in told and window.scene.part_items[lamp].pos().x() == 900, told
        told = sim("batch", f"move {lamp} 960 700", "move nothing 1 2", f"move {pull} 0 0", ok=False)
        assert "1 of 3 commands were done" in told and window.scene.part_items[lamp].pos().x() == 960, told
        assert window.scene.part_items[pull].pos().x() == 1000 and "in quotes" in sim("batch", "batch", ok=False)

        # The code is edited in its file, as in MCU Flasher.
        source.write_text("void setup() { oops }\nvoid loop() {}\n", encoding="utf-8")
        assert "oops" in sim("upload", board, ok=False) and "oops" in window.sketch_panel.editor.toPlainText()
        source.write_text(SKETCH, encoding="utf-8")
        assert "Compilation succeeded" in sim("play") and window.engine.running
        assert window.tabs.currentWidget() is page and "running" in sim("status")
        assert "cannot change" in sim("add", "led", ok=False)
        assert "up" in sim("wait", "1") + sim("serial", board)
        sim("hold", button)
        sim("wait", "0.5")
        assert "down" in sim("serial", board, "2") and window.engine.part(lamp).state()["brightness"] > 0
        reading = sim("inspect")
        assert "held down" in reading and "pin 13 to" in reading and "HIGH" in reading, reading
        assert "5.00 V" in reading or "4.9" in reading, reading  # the multimeter
        assert "mode=OFF" in sim("set", meter, "mode=off") and "short" in sim("set", router, "password=short") + sim("inspect", router)
        assert "scanning" in sim("phone", phone) and "scanning" in sim("phone", phone, "leave")
        assert "sees no value" in sim("phone", phone, "read", "0x2A19", ok=False) and "not a phone" in sim("phone", lamp, ok=False)
        sim("release", button)
        sim("press", button, "0.3")
        assert "got hi" in sim("send", board, r"hi\n") + sim("serial", board)
        assert "9600 baud" in sim("baud", board, "9600") and "Choose one of" in sim("baud", board, "1234", ok=False)
        for what in ("circuit", "schematic", "window"):
            picture = QImage(sim("screenshot", what))
            assert not picture.isNull() and picture.width() > 400, what
        sim("stop")
        assert window.scene.editable
        sim("save")
        assert not window._unsaved()
        sim("sketch", board, "rename", "Lamp1")
        assert (root / "sketches" / "Lamp1" / "Lamp1.ino").is_file()
        sim("sketch", board, "new", "Second")
        assert "sketches/Lamp1 runs on no board" in sim("sketch", board, "use", "Lamp1").replace("Second", "x") or \
            window.sketch_panel.files.folder.root.name == "Lamp1"

        # A question in the window waits for the person, and other requests are told so.
        box = QMessageBox(window)
        box.open()
        waiting = start(root, "status")
        end = time.monotonic() + .6
        while time.monotonic() < end:
            app.processEvents()
        assert waiting.poll() is None
        box.close()
        assert answer(app, waiting)[0] == 0

        # Keys that the window uses elsewhere stay with the assistant.
        key = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_R, Qt.KeyboardModifier.ControlModifier)
        key.ignore()
        app.sendEvent(panel, key)
        assert key.isAccepted()

        # The session ends for a rename and starts again in the new place.
        panel.running = True
        assert window.rename_project("Lantern")["success"]
        root = Path(folder) / "Lantern"
        assert panel.calls[-1] == ("Lantern", True) and "Lantern" in sim("status")
        late = start(root, "wait", "50")
        end = time.monotonic() + 1
        while time.monotonic() < end:
            app.processEvents()
        window._replace_project(new_project())
        assert "closed this project" in answer(app, late)[1] and page._channel is None
        window.tabs.setCurrentWidget(page)
        app.processEvents()
        ghost = page._channel.root
        assert ghost.is_dir()
    finally:
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
            window.close()
    assert panel.calls[-1] == "shutdown" and not ghost.exists()
    print("The sim command builds, runs and reads a circuit from another program")


def check_instructions(folder) -> None:
    root = Path(folder) / "Lantern"
    skills = sorted(path.parent.name for path in (SOURCE / "skills").glob("*/SKILL.md"))
    assert skills == ["mcu-simulator", "simulator-circuit", "simulator-parts", "simulator-schematic", "simulator-sketch"]
    for place in (".agents", ".claude"):
        for name in skills:
            text = (root / place / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            assert text.startswith(f"---\nname: {name}\ndescription: ") and "{sim}" not in text and SIM in text
            assert file_utils._is_generated_skill(root / place / "skills" / name / "SKILL.md")
    notes = root / "AGENTS.md"
    text = notes.read_text(encoding="utf-8")
    assert "MCU Simulator project" in text and SIM in text
    for rule in (text, (SOURCE / "skills/mcu-simulator/SKILL.md").read_text(encoding="utf-8")):
        assert "off limits" in rule and "ask for permission" in rule, "An assistant never works on the Simulator itself"
    # MCU Flasher's own panel leaves these instructions alone.
    assert prepare_context(None, str(root))
    file_utils.ensure_hidden_read_first_md(root)
    assert notes.read_text(encoding="utf-8") == text and not (root / ".agents/skills/sketch-workflow").exists()

    # Every command that the skills name exists.
    from gui.assistant_commands import Commands
    import re
    named = set()
    for path in (SOURCE / "skills").glob("*/SKILL.md"):
        named |= set(re.findall(r"\{sim\} ([a-z]+)", path.read_text(encoding="utf-8")))
    assert named and all(hasattr(Commands, "do_" + name) for name in named), named
    # Every kind of part and board has its practice, and no entry is about a kind that does not exist.
    from fnmatch import fnmatch
    from gui.assistant_commands import PRACTICE, _in_practice
    from gui.component_library import CATEGORIES
    kinds = [kind for group in CATEGORIES.values() for kind in group]
    assert not [kind for kind in kinds if not _in_practice(kind)], "a part without a line in the skill simulator-parts"
    entries = re.findall(r"^- ((?:`[^`]+`(?:, )?)+):", PRACTICE.read_text(encoding="utf-8"), re.M)
    assert not [name for entry in entries for name in re.findall(r"`([^`]+)`", entry) if not any(fnmatch(kind, name) for kind in kinds)]
    assert "10 kΩ" in _in_practice("button")[0] and "millis()" in _in_practice("button")[0] and len(_in_practice("ic-74hc595")) == 2
    # The person's own notes stay.
    from gui.assistant import prepare
    notes.unlink()  # hidden on Windows, where nothing can write over a hidden file
    notes.write_text("My notes", encoding="utf-8")
    prepare(root)
    assert notes.read_text(encoding="utf-8") == "My notes"
    print("The project holds the assistant's instructions, and MCU Flasher leaves them alone")


def check_windows_terminal(app, folder) -> None:
    """On Windows the terminal is a program of its own. It takes this window's look, also while it runs."""
    sys.path.append(str(HERE.parents[3] / "src" / "modules"))
    import private_python_guard
    with patch.object(private_python_guard, "enforce_private_python"):  # only the program itself runs in that Python
        from src.modules import dedicated_AI as helper
    folder.mkdir()
    panel = AIPanel()
    panel._tool_session = SimpleNamespace(directory=folder)
    pages = {}
    server = helper.TerminalServer.__new__(helper.TerminalServer)
    server.owner = folder
    for _label, mode in theme.THEMES:
        panel.apply_theme(mode)
        server.look = look = server._requested_look()
        pages[mode] = page = helper.get_ai_html("Codex", True, embedded=True, look=look)
        assert look["surface"]["frost"].startswith("data:"), "Our panel is plain, without MCU Flasher's picture"
        assert palette.PALETTES[mode]["BG_DARK"] in page and look["colors"]["foreground"] in page
    assert len(set(pages.values())) == len(theme.THEMES)

    async def switch():
        frames = []

        async def send(frame):
            frames.append(json.loads(frame))

        server.is_running = True
        watching = asyncio.create_task(server._watch_look(SimpleNamespace(send=send)))
        await asyncio.sleep(.05)
        assert not frames, "The page already has the look it started with"
        panel.apply_theme("light")
        for _ in range(100):
            await asyncio.sleep(.02)
            if frames:
                break
        server.is_running = False
        await watching
        assert [(frame["type"], frame["mode"]) for frame in frames] == [("look", "light")]

    asyncio.run(switch())
    panel._tool_session = None
    panel.deleteLater()


def check_hidden(app) -> None:
    """The workspace is hidden while an assistant works. Its panel keeps the session, its size and its project."""
    window = MainWindow(project=new_project())
    page, panel = window.assistant, Panel()
    asked = []
    panel.release_input = lambda: asked.append(panel.isVisible())
    page._make_panel = lambda: (page._pages.addWidget(panel), panel)[1]
    window.show()
    window.tabs.setCurrentWidget(page)
    app.processEvents()
    panel.running, size, calls = True, panel.size(), len(panel.calls)

    def rest(until):
        end = time.monotonic() + 5
        while not until():
            assert time.monotonic() < end
            app.processEvents()
            time.sleep(.005)
        app.processEvents()

    drawer = window._drawer
    for _ in range(2):
        drawer.handle.click()
        rest(lambda: drawer._slide is None)
        assert drawer.isHidden() and panel.running and panel.size() == size, panel.size()
        drawer.handle.click()
        rest(lambda: drawer._slide is None)
        assert panel.isVisible() and panel.running and panel.size() == size, panel.size()
    assert asked == [True, True], "The keyboard comes back before anything is hidden"
    assert all(call[1] is False for call in panel.calls[calls:]), "Showing it again starts nothing new"
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
        window.close()


def check_no_window(folder) -> None:
    """Without the window the program gives up and takes its request back."""
    root = Path(folder) / "Lantern"
    import runpy
    program = runpy.run_path(str(root / ASSISTANT_FOLDER / "sim.py"))
    program["ask"].__globals__.update(PICKED_UP=.2)
    ok, text = program["ask"](["status"])
    assert not ok and "does not answer" in text and not list((root / ASSISTANT_FOLDER / "inbox").iterdir())


def main() -> int:
    with TemporaryDirectory() as home, TemporaryDirectory(prefix="AI tab ") as folder:
        config.LOCAL_GUI_CONFIG = config.GUI_CONFIG_FILE = Path(home) / "gui_config.json"
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, home)
        app = QApplication([])
        theme.apply_application_theme(app)
        with (patch("gui.assistant.unavailable", return_value=""),  # this needs no part of MCU Flasher on Windows
              patch("gui.sketch_project.app_cache_dir", return_value=Path(folder) / "cache")):
            check_session(app, Path(folder))
            check_hidden(app)
        check_instructions(folder)
        check_no_window(folder)
        check_windows_terminal(app, Path(home) / "terminal")
    return 0


if __name__ == "__main__":
    sys.exit(main())
