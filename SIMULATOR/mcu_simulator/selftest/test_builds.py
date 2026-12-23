"""Verify Play, Compile & Upload and the stored builds with a stand-in for Arduino CLI."""

import json
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")  # test_editor.py checks Monaco
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPointF, QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from gui import theme
from gui.build_cache import WORKSPACES, Firmware, Workspace, _dependencies
from gui.esp_session import EspSession
from gui.main_window import MainWindow
from gui.sketch_project import Sketch
from sim.pinhub import MCU

# "LIGHT" in a sketch turns D13 on, "BROKEN" fails, and every run is written to a log.
COMPILER = '''#!{python}
import json, os, sys, time
from pathlib import Path
if os.name == "nt":
    open(os.path.join(os.environ["TEMP"], "one-build-only"), "x").close()
args = sys.argv
started = time.monotonic()
build, sketch = Path(args[args.index("--build-path") + 1]), Path(args[-1])
source = next(sketch.glob("*.ino"))
text = source.read_text(encoding="utf-8")
reused = (build / "core.o").exists()
(build / "sketch").mkdir(parents=True, exist_ok=True)
(build / "core.o").touch()
time.sleep(.4)
print("Sketch uses 6 bytes")
if "BROKEN" not in text:
    words = (0x9A25, 0x9A2D, 0xCFFF) if "LIGHT" in text else (0xCFFF,)
    data = b"".join(word.to_bytes(2, "little") for word in words)
    row = bytes((len(data), 0, 0, 0)) + data
    (build / (source.name + ".hex")).write_text(
        ":" + (row + bytes((-sum(row) & 255,))).hex().upper() + "\\\\n:00000001FF\\\\n")
    (build / (source.name + ".merged.bin")).write_bytes(text.encode())
    (build / "sketch" / "sketch.d").write_text("sketch.o: " + str(source).replace(" ", "\\\\ ")
                                               + " " + {header!r}.replace(" ", "\\\\ ") + "\\\\n")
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
    window._new_project()
    panel, console = window.sketch_panel, window.sketch_panel.console
    light = lambda: window.scene.board.builtin_led
    window._set_usb_enabled(MCU, True)

    panel.editor.setPlainText("// LIGHT\nvoid setup() {}\nvoid loop() {}\n")
    panel.compile_button.click()
    until(panel.compile_button.isEnabled)
    assert "Compilation succeeded" in console.toPlainText() and "Press Play" in console.toPlainText()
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

    panel.editor.setPlainText("BROKEN")
    panel.compile_button.click()
    until(panel.compile_button.isEnabled)
    assert "could not compile" in console.toPlainText()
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
    window._reset_btn.click()
    until(lambda: light() == 1)

    window._stop_btn.click()
    second, third = (window._add_part(f"board:{key}", QPointF(600 + 500 * index, 0))
                     for index, key in enumerate(("esp32", "esp32-devkit-v4")))
    loaded = []
    with patch.object(EspSession, "load", lambda session, board, path, storage=None: loaded.append(path.read_text())), \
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
        reopened._new_project()
        for uid, sketch in snapshot:
            if uid == MCU:
                reopened._programs[uid].sketch.set_sketch(sketch)
        reopened._play_btn.click()
        assert reopened.engine.running and len(runs()) == total, "A reopened project must start from its stored build"
        reopened._saved_schematic = reopened._circuit_snapshot()
        reopened.close()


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
        compiler.write_text(COMPILER.format(python=sys.executable, header=str(header), log=str(log)), encoding="utf-8")
        compiler.chmod(0o755)
        if os.name == "nt":
            script, compiler = compiler, root / "arduino-cli.cmd"
            compiler.write_text(f'@"{sys.executable}" -B -X utf8 "{script}" %*\n')
        os.environ.update(MCU_SIM_ARDUINO_CLI=str(compiler), ARDUINO_DIRECTORIES_DATA=str(root))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard), \
                patch("gui.uno_sketch._shared_arduino_inputs", return_value=(None, root / "Libs")):
            check_play_and_upload(log)
        print("Play reuses finished code, and Compile & Upload restarts only its own board")
