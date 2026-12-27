"""Verify Play, Compile & Upload and the stored builds with a stand-in for Arduino CLI."""

import json
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")  # test_editor.py checks Monaco
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from gui import theme
from gui.build_cache import WORKSPACES, Firmware, Workspace, _dependencies
from gui.esp_session import EspSession
from gui.main_window import MainWindow
from gui.projects import new_project, open_project
from gui.sketch_project import Sketch, SketchFolder
from gui.uno_sketch import ArduinoSketchPanel
from direct.verify_secret_keys import Computer, FakeVault
from main.core import secret_keys
from sim.pinhub import MCU

# "LIGHT" in a sketch turns D13 on, "BROKEN" fails, and every run is written to a log.
# The second line hands the script to Python, because a #! line cannot hold a path with spaces.
COMPILER = '''#!/bin/sh
"exec" "{python}" "$0" "$@"
import json, os, shlex, sys, time
from pathlib import Path
args = sys.argv
started = time.monotonic()
build, sketch = Path(args[args.index("--build-path") + 1]), Path(args[-1])
if os.name == "nt":
    open(os.path.join(os.environ["TEMP"], "one-build-only"), "a" if (build / "again").exists() else "x").close()
source = next(sketch.glob("*.ino"))
text = source.read_text(encoding="utf-8")
flags = [args[index + 1] for index, arg in enumerate(args) if arg == "--build-property"]
if ":esp32:" in args[args.index("--fqbn") + 1]:
    assert flags.pop().startswith("build.extra_libs=-Wl,--wrap="), "The simulated radio replaces the drivers"
    assert (sketch / "src" / "mcu_simulator" / "link.c").is_file()
injected, dependency = "", ""
if flags:
    assert [flag.split("=")[0] for flag in flags] == ["compiler.cpp.extra_flags", "compiler.c.extra_flags"]
    include, name, mark = shlex.split(flags[0].split("=", 1)[1])
    assert include == "-include" and mark.startswith("-DMCU_SECRET_KEYS_ID=k")
    assert flags[0].split("=", 1)[1] == flags[1].split("=", 1)[1]
    header = Path(name)
    assert header.name == "mcu_secret_keys.h" and not header.is_relative_to(sketch)
    injected = header.read_text(encoding="utf-8")
    dependency = " " + name.replace(" ", "\\\\ ")
    assert "#pragma GCC system_header" in injected, "A compiler message must never quote a key from the include"
reused = (build / "core.o").exists()
(build / "sketch").mkdir(parents=True, exist_ok=True)
if "STUMBLES" in text and not (build / "again").exists():
    (build / "again").touch()
    sys.exit("fatal error: opening dependency file Wire.cpp.libsdetect.d: No such file or directory")
(build / "core.o").touch()
time.sleep(.4)
print("Sketch uses 6 bytes")
if "BROKEN" not in text:
    lit = "#define SIM_LIGHT true" in injected if flags else "LIGHT" in text
    words = (0x9A25, 0x9A2D, 0xCFFF) if lit else (0xCFFF,)
    data = b"".join(word.to_bytes(2, "little") for word in words)
    row = bytes((len(data), 0, 0, 0)) + data
    (build / (source.name + ".hex")).write_text(
        ":" + (row + bytes((-sum(row) & 255,))).hex().upper() + "\\\\n:00000001FF\\\\n")
    (build / (source.name + ".merged.bin")).write_bytes((text + injected).encode())
    (build / "sketch" / "sketch.d").write_text("sketch.o: " + str(source).replace(" ", "\\\\ ")
                                               + " " + {header!r}.replace(" ", "\\\\ ") + dependency + "\\\\n")
with open({log!r}, "a") as log:
    log.write(json.dumps([args[args.index("--fqbn") + 1], str(build), reused, started, time.monotonic()]) + "\\\\n")
sys.exit("BROKEN" in text)
'''.replace("\\\\", "\\")


def until(predicate, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError("The simulator did not reach the expected state in time.")


def check_dependency_lists(folder: Path) -> None:
    (folder / "linux.d").write_text("a.o: \\\n /home/a\\ b/c.cpp /home/a\\ b/d.h \\\n /z/e.h\n\n/z/e.h:\n")
    (folder / "windows.d").write_text("C:\\t\\a.o: C:\\Users\\x\\ y\\c.cpp \\\r\n C:\\q.h\r\n")
    assert _dependencies(folder) == {"/home/a b/c.cpp", "/home/a b/d.h", "/z/e.h", "C:\\Users\\x y\\c.cpp", "C:\\q.h"}


def check_stored_builds(folder: Path) -> None:
    library = folder / "Libs" / "Demo"
    library.mkdir(parents=True)
    header = library / "Demo.h"
    header.write_text("one")
    build = folder / "build"
    build.mkdir()
    (build / "sketch.d").write_text(f"sketch.o: {str(header).replace(' ', chr(92) + ' ')}\n")
    (build / "image").write_bytes(b"program" * 1000)
    copy = folder / "copy"

    def stored(text="code", target="arduino:avr:uno"):
        return Firmware(Sketch(text), target, [], [library.parent])

    assert stored().restore(copy) is None
    stored().store(build / "image", build, folder / "elsewhere", "Sketch uses 6 bytes")
    assert stored().restore(copy) == "Sketch uses 6 bytes" and copy.read_bytes() == b"program" * 1000
    assert stored("other code").restore(copy) is None and stored(target="esp32:esp32:esp32").restore(copy) is None
    header.write_text("changed")
    assert stored().restore(copy) is None, "An edited library must be compiled again"
    stored().store(build / "image", build, folder / "elsewhere", "")
    (library.parent / "Another").mkdir()
    assert stored().restore(copy) is None, "A newly installed library can change which one is used"


def check_workspaces() -> None:
    first = Workspace.claim("board")
    sketch = first.stage(Sketch("one", "A.ino", {"b.h": "same"}))
    (first.path / "core.o").touch()
    before = (sketch / "b.h").stat().st_mtime_ns
    taken = [Workspace.claim("board") for _ in range(WORKSPACES - 1)]
    assert all(taken) and len({first.path, *(item.path for item in taken)}) == WORKSPACES
    assert Workspace.claim("board") is None, "Two builds must never share a folder"
    first.stage(Sketch("two", "A.ino", {"b.h": "same"}))
    assert (sketch / "b.h").stat().st_mtime_ns == before and (sketch / "A.ino").read_text() == "two"
    first.release(finished=True)
    again = Workspace.claim("board")
    assert again.path == first.path and (again.path / "core.o").exists()
    other = again.stage(Sketch("three", "C.ino"))
    assert [path.name for path in other.parent.iterdir()] == ["C"] and len(list(other.iterdir())) == 1
    again.release(finished=False)
    fresh = Workspace.claim("board")
    assert not (fresh.path / "core.o").exists(), "A stopped build must not leave its files to the next one"
    for item in (fresh, *taken):
        item.release(finished=True)


def check_play_and_upload(log: Path) -> None:
    def runs():
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    window = MainWindow()
    window.show()
    window._replace_project(new_project(board_key="uno"))
    panel, console = window.sketch_panel, window.sketch_panel.console
    light = lambda: window.scene.board.lamps["l"]
    window._set_usb_enabled(MCU, True)

    panel.editor.setPlainText("// LIGHT\nvoid setup() {}\nvoid loop() {}\n")
    panel.compile_button.click()
    until(panel.compile_button.isEnabled)
    assert "Compilation succeeded" in console.toPlainText() and "Press Play" in console.toPlainText(), console.toPlainText()
    assert not window.engine.running and window.scene.editable, "An upload must not start a stopped simulation"
    assert len(runs()) == 1
    window._play_btn.click()
    assert window.engine.running and not window._compiling and len(runs()) == 1, "Play must use the uploaded code"
    until(lambda: light() == 1)

    clock = window.engine.cpu_cycles()
    panel.editor.setPlainText("void setup() {}\nvoid loop() {}\n")
    panel.compile_button.click()
    assert window._compiling and window.engine.running and window._pause_btn.isEnabled()
    until(panel.compile_button.isEnabled)
    assert "restarted on the new code" in console.toPlainText() and window.engine.running
    assert window.engine.cpu_cycles() > clock, "The circuit's own time must carry on through an upload"
    until(lambda: light() == 0)

    card, notice = window._build_card, window._build_notice
    said = lambda uid=MCU: (*(label.text() for label in card._rows[uid][:2]), card._rows[uid][2].is_busy())
    assert said() == ("Arduino Uno R3", "Compilation Successful", False)
    panel.editor.setPlainText("BROKEN")
    page = window._board_pages.currentWidget()
    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=card._rows[MCU][0].geometry().center())
    assert window._board_pages.currentWidget() is page and card.isVisible(), "The list of builds only shows"
    card.close_button.click()
    window._show_builds()
    assert not card.isVisible(), "Closed with its x, it stays away"
    panel.compile_button.click()
    assert card.isVisible(), "The next build brings it back"
    assert said() == ("Arduino Uno R3", "Compiling", True) and not notice.isVisible()
    until(panel.compile_button.isEnabled)
    assert "could not compile" in console.toPlainText()
    assert said() == ("Arduino Uno R3", "Compilation Error", False)
    assert notice.isVisible() and notice.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert window._board_pages.currentWidget() is page, "A failed build must not switch pages by itself"
    next(button for button in notice.findChildren(QPushButton) if button.text() == "Open Build Console").click()
    assert not notice.isVisible() and window._board_pages.currentWidget() is window._build_pages and console.isVisible()
    assert window.engine.running and window.engine.machine is not None, "Code that fails must leave the old code running"

    window._pause_btn.click()
    panel.editor.setPlainText("// LIGHT\nvoid setup() {}\nvoid loop() {}\n")
    total = len(runs())
    panel.compile_button.click()
    assert "already compiled" in console.toPlainText() and len(runs()) == total
    assert not window.engine.running and window._programs[MCU].paused, "An upload must not resume a paused simulation"
    window._play_btn.click()
    until(lambda: light() == 1)

    window.engine.damaged_boards.add(MCU)
    window.engine.refresh_power()
    panel.compile_button.click()
    assert "burned out" in console.toPlainText() and MCU in window.engine.damaged_boards
    program = window._programs[MCU]
    program.serial.append_bytes(b"before the reset")
    window._reset_btn.click()
    assert console.toPlainText() == program.serial.view.toPlainText() == "", "Reset clears both consoles"
    assert said()[1] == "Compilation Successful", "The finished build still runs"
    until(lambda: light() == 1)

    window._stop_btn.click()
    second, third = (window._add_part(f"board:{key}", QPointF(600 + 500 * index, 0))
                     for index, key in enumerate(("esp32", "esp32-devkit-v4")))
    loaded = []
    with patch.object(EspSession, "load", lambda session, board, path, storage=None, source="": loaded.append(path.read_text())), \
            patch.object(os, "cpu_count", return_value=12):
        for uid in (second, third):
            window._programs[uid].sketch.editor.setPlainText(f"void setup() {{}} // {uid}")
        total = len(runs())
        window._play_btn.click()
        until(lambda: not window._compiling)
        first_run, second_run = runs()[total:]
        assert first_run[3] < second_run[4] and second_run[3] < first_run[4], "Boards must compile side by side"
        assert first_run[1] != second_run[1], "Boards must not share a build folder"
        assert {text.split("// ")[1] for text in loaded} == {second, third} and window.engine.running
        assert list(card._rows) == [MCU, second, third] and {said(uid)[1] for uid in card._rows} == {"Compilation Successful"}
        for uid in (second, third):  # the emulators do not run here
            window._programs[uid].serial.append_bytes(b"old")
            assert window._programs[uid].sketch.console.toPlainText()
        window._programs[third].compiled = "failed"
        window._reset_btn.click()
        assert not any(program.serial.view.toPlainText() or program.sketch.console.toPlainText()
                       for program in window._programs.values()), "Reset clears every board, running or not"
        assert said(third)[1] == "Not compiled", "An error without its text helps nobody"
        window._stop_btn.click()

        window._programs[second].sketch.editor.setPlainText("void setup() {} // edited")
        window._programs[second].sketch.compile_button.click()
        until(lambda: not window._compiling)
        assert runs()[-1][2], "An edited ESP32 sketch must reuse the finished board core"

        window._record_edit()
        total = len(runs())
        window._delete_part(second)
        window._record_edit()
        assert second not in window._programs
        window._undo_edit()
        assert "// edited" in window._programs[second].sketch.current_sketch().text
        window._play_btn.click()
        assert window.engine.running and len(runs()) == total, "Undoing a deleted board must bring its compiled sketch back"
        window._stop_btn.click()

        snapshot = [(uid, program.sketch.current_sketch()) for uid, program in window._programs.items()]
        total = len(runs())
        window._saved_schematic = window._circuit_snapshot()
        window.close()
        reopened = MainWindow()
        reopened.show()
        reopened._replace_project(new_project(board_key="uno"))
        for uid, sketch in snapshot:
            if uid == MCU:
                reopened._programs[uid].sketch.set_sketch(sketch)
        reopened._play_btn.click()
        assert reopened.engine.running and len(runs()) == total, "A reopened project must start from its stored build"
        reopened._saved_schematic = reopened._circuit_snapshot()
        reopened.close()


def check_second_try() -> None:
    """Arduino CLI for Windows sometimes misses a folder that it has yet to make. The sketch is not to blame."""
    panel, builds = ArduinoSketchPanel(), []
    panel.firmware_ready.connect(builds.append)
    panel.editor.setPlainText("void setup() {}\nvoid loop() {}  // STUMBLES\n")
    panel.compile_sketch()
    until(panel.compile_button.isEnabled)
    assert len(builds) == 1 and "compiles again" in panel.console.toPlainText(), panel.console.toPlainText()


def check_secret_key_builds(root: Path, log: Path) -> None:
    source = Sketch('#include "src/h/Keys.h"\nvoid setup() { if (SIM_LIGHT) pinMode(13, OUTPUT); }\nvoid loop() {}\n',
                    files={"src/h/Keys.h": "const char *label = SIM_LABEL;\nconstexpr int SIM_OWN = 3;\n"
                                            "#ifdef SIM_CLOUD\n#endif\n"})
    label = "simulator fixture label"
    secret_keys.store("global", "SIM_LABEL", label)
    secret_keys.store("global", "SIM_LIGHT", "false", type_="bool")
    secret_keys.store("global", "SIM_OWN", "42", type_="int")
    secret_keys.store_cloud(FakeVault(), "SIM_CLOUD", "86", type_="int")
    folder = SketchFolder.create(root, "KeyDemo", source)
    secret_keys.store("local", "SIM_LIGHT", "true", folder.root, type_="bool")

    window = MainWindow(project=open_project(folder.root))
    try:
        window.show()
        window._set_usb_enabled(MCU, True)
        panel = window.sketch_panel
        panel.compile_button.click()
        until(panel.compile_button.isEnabled)
        assert "Compilation succeeded" in panel.console.toPlainText() and label not in panel.console.toPlainText()
        window._play_btn.click()
        until(lambda: window.scene.board.lamps["l"] == 1)
        window._pause_btn.click()
        before = len(log.read_text().splitlines())
        secret_keys.store("global", "SIM_UNUSED", "unused fixture")
        window._play_btn.click()
        assert window.engine.running and len(log.read_text().splitlines()) == before
        window._pause_btn.click()
        secret_keys.remove("local", "SIM_LIGHT", folder.root)
        window._play_btn.click()
        until(lambda: not window._compiling)
        assert len(log.read_text().splitlines()) == before + 1, "Play must rebuild when the effective key changes"
        until(lambda: window.engine.running and window.scene.board.lamps["l"] == 0)
    finally:
        window.close()

    panel = ArduinoSketchPanel(board_key="esp32")
    panel.set_sketch(source)
    builds = []
    panel.firmware_ready.connect(lambda path: builds.append(panel.keep_build(path)))
    panel.compile_sketch()
    until(panel.compile_button.isEnabled)
    firmware = builds[-1].path.read_text()
    assert '#define SIM_LABEL "' + label + '"' in firmware and "#define SIM_LIGHT false" in firmware
    assert not any(f"#define {name}" in firmware for name in ("SIM_OWN", "SIM_CLOUD", "SIM_UNUSED"))
    secret_keys.copy_from_cloud("global", "SIM_CLOUD")
    panel.compile_sketch()
    until(panel.compile_button.isEnabled)
    assert len(builds) == 2 and "#define SIM_CLOUD ((int)86)" in builds[-1].path.read_text()
    compiled = len(log.read_text().splitlines())
    panel.compile_sketch()
    assert len(builds) == 3 and len(log.read_text().splitlines()) == compiled, "An unchanged key can reuse its build"
    assert label not in panel.console.toPlainText()

    panel.editor.setPlainText(source.text + "// BROKEN\n")
    panel.compile_sketch()
    until(panel.compile_button.isEnabled)
    assert "could not compile" in panel.console.toPlainText() and label not in panel.console.toPlainText()
    for build in builds:
        left = [path for path in Path(build.storage.name).rglob("*") if path.is_file() and path.name != "one-build-only"]
        assert left == [build.path], "A build must leave no header with the keys"
        build.storage.cleanup()
    assert all(label.encode() not in path.read_bytes() for path in folder.root.rglob("*") if path.is_file())
    for path in (root / "cache" / "firmware").glob("*.zip"):
        with ZipFile(path) as cache:
            assert label not in path.name and all(label.encode() not in cache.read(name)
                                                  for name in ("inputs.json", "report.txt"))


if __name__ == "__main__":
    with TemporaryDirectory(prefix="sim builds ") as name:
        root = Path(name)
        os.environ["MCU_SIM_BUILD_CACHE"] = str(root / "cache")
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(root / "settings"))
        app = QApplication([])
        app.setStyle("Fusion")
        theme.apply_application_theme(app)
        for number, check in enumerate((check_dependency_lists, check_stored_builds)):
            (root / str(number)).mkdir()
            check(root / str(number))
        check_workspaces()
        print("Stored builds follow their libraries, and each build owns its folder")
        header, compiler, log = root / "Demo.h", root / "arduino-cli", root / "runs.log"
        header.touch()
        compiler.write_text(COMPILER.format(python=Path(sys.executable).as_posix(), header=str(header), log=str(log)), encoding="utf-8")
        compiler.chmod(0o755)
        if os.name == "nt":
            script, compiler = compiler, root / "arduino-cli.cmd"
            compiler.write_text(f'@"{sys.executable}" -B -X utf8 "{script}" %*\n')
        os.environ.update(MCU_SIM_ARDUINO_CLI=str(compiler), ARDUINO_DIRECTORIES_DATA=str(root))
        with Computer(root / "keys"), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard), \
                patch("gui.uno_sketch._shared_arduino_inputs", return_value=(None, root / "Libs")):
            check_play_and_upload(log)
            check_second_try()
            check_secret_key_builds(root, log)
        print("Play reuses finished code, and Compile & Upload restarts only its own board")
        print("Uno and ESP32 builds use the shared key stores and keep key values out of build reports")
