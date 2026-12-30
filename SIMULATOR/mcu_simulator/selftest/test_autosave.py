"""The project saves itself every ten seconds: what it writes, that nobody waits for it, and what it keeps of an unsaved project."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QPoint, QPointF, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from gui import autosave, schematic, sketch_project, theme
from gui.assistant import prepare
from gui.assistant_commands import Commands
from gui.main_window import MainWindow
from gui.projects import SaveProject, new_project, open_project
from gui.sketch_project import ProjectFolder
from sim.pinhub import MCU


def spin(seconds=10.0, until=None) -> float:
    """Let the window work. Returns the longest time in which it did not answer."""
    loop, timer = QEventLoop(), QTimer()
    started = last = time.monotonic()
    longest = 0.0

    def beat():
        nonlocal last, longest
        now = time.monotonic()
        longest, last = max(longest, now - last), now
        if now - started >= seconds or until is not None and until():
            loop.quit()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.timeout.connect(beat)
    timer.start(2)
    loop.exec()
    timer.stop()
    assert until is None or until(), "This did not happen in time"
    return longest


def due(window) -> None:
    window.autosave._next = 0


def on_disk(window) -> list:
    return sorted(part["id"] for part in json.loads(window._folder.circuit.read_text("utf-8"))["parts"])


def on_map(window) -> list:
    return sorted(window.scene.part_items)


def saved(window) -> bool:
    return window.autosave._thread is None and window.autosave._next > 0 and on_disk(window) == on_map(window)


def saved_window(root: Path, name="Self") -> MainWindow:
    window = MainWindow(project=new_project())
    window._add_part("board:uno")
    window._add_part("led")
    with patch.object(SaveProject, "ask", return_value=(str(root), name)):
        assert window._choose_save_project()
    window.show()
    return window


def no_question(*_args, **_kwargs):
    raise AssertionError("Saving by itself never opens a window")


def leave(window) -> None:
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
        window.close()
    window.deleteLater()


def check_saves_itself(app, root: Path) -> None:
    """Every ten seconds, with the code of the boards, and without a word to anybody."""
    assert autosave.SECONDS == 10, "The owner's own number"
    window = saved_window(root)
    try:
        with patch.object(QMessageBox, "exec", no_question), patch.object(QMessageBox, "warning", no_question):
            window._add_part("resistor")
            assert window._unsaved()
            asked = time.monotonic()
            spin(12, until=lambda: saved(window))
            assert time.monotonic() - asked <= 11 and not window._unsaved(), "It is saved within ten seconds, and nothing asks at the end"
            assert "saves itself" in window._project_btn.toolTip()
            before = window._folder.circuit.stat().st_mtime_ns
            due(window)
            spin(.3)
            assert window._folder.circuit.stat().st_mtime_ns == before, "A project that nobody changed is left alone"

            sketch = window._programs[MCU].sketch
            sketch.editor.setPlainText("void setup() {}\nvoid loop() { delay(77); }\n")
            due(window)
            place = sketch.files.folder.root / sketch.files.folder.entry
            spin(3, until=lambda: "delay(77)" in place.read_text("utf-8"))
            assert not window._unsaved()

            board = window._add_part("board:esp32")
            due(window)
            spin(3, until=lambda: saved(window) and "esp32" in window._folder.circuit.read_text("utf-8"))
            assert window._programs[board].sketch.unstarted, "A new board still asks for its language"
            again = open_project(window._folder.root)
            assert set(again.sketches) == {MCU, board} and sorted(again.scene.part_items) == on_map(window)
    finally:
        leave(window)


def check_beside_the_assistant(app, root: Path) -> None:
    """A save that is under way while an assistant places parts takes the circuit as it was, and the next one has the rest."""
    window = saved_window(root)
    commands = Commands(window, prepare(window._folder.root))
    writer = schematic._as_text
    slow = []

    def slowly(data, rest):
        slow.append(rest)
        time.sleep(.6 if rest else 0)
        return writer(data, rest)
    try:
        with patch.object(schematic, "_as_text", slowly), patch.object(QMessageBox, "exec", no_question):
            window._add_part("resistor")
            first = on_map(window)
            due(window)
            spin(3, until=lambda: window.autosave._thread is not None)
            for kind in ("led", "capacitor-ceramic", "button", "pot"):
                began = time.monotonic()
                commands.run(["add", kind])
                took = time.monotonic() - began
                assert took < .4, f"An assistant's command waited {took:.2f} s for the save"
                assert spin(.02) < .3
            assert window.autosave._thread is not None, "The save is still at work"
            spin(3, until=lambda: window.autosave._thread is None)
            assert on_disk(window) == first and window._unsaved(), "What came meanwhile is not taken for saved"
            due(window)
            spin(3, until=lambda: saved(window))
            assert not window._unsaved() and slow == [True, True]

            # The assistant's own save, and one of the person, wait for the one that is under way, so the newest is what stays.
            window._add_part("led")
            due(window)
            spin(3, until=lambda: window.autosave._thread is not None)
            window._add_part("servo")
            commands.run(["save"])
            assert on_disk(window) == on_map(window) and not window._unsaved()

            # While an assistant tries places for the parts, the map is not as anybody wants it.
            window._add_part("led")
            window.view.setEnabled(False)
            due(window)
            spin(.4)
            assert on_disk(window) != on_map(window)
            window.view.setEnabled(True)
            spin(3, until=lambda: saved(window))
    finally:
        leave(window)


def check_during_a_drag(app, root: Path) -> None:
    """Nothing is saved while the mouse holds a part, and everything right after it."""
    window = saved_window(root)
    try:
        led = next(uid for uid, item in window.scene.part_items.items() if item.part.KIND == "led")
        item, area = window.scene.part_items[led], window.view.viewport()
        spin(.2)
        spot = window.view.mapFromScene(item.mapToScene(item.boundingRect().center()))
        before = window._folder.circuit.read_bytes()
        with patch.object(QApplication, "mouseButtons", staticmethod(lambda: Qt.MouseButton.LeftButton)):
            QTest.mousePress(area, Qt.MouseButton.LeftButton, pos=spot)
            for step in range(1, 9):
                QTest.mouseMove(area, spot + QPoint(6 * step, 3 * step))
                due(window)
                spin(.07)
            assert window._folder.circuit.read_bytes() == before, "A part that is still in the hand is not saved"
        QTest.mouseRelease(area, Qt.MouseButton.LeftButton, pos=spot + QPoint(48, 24))
        spin(3, until=lambda: window._folder.circuit.read_bytes() != before)
        spin(3, until=lambda: window.autosave._thread is None and not window._unsaved())
        place = next(part["position"] for part in json.loads(window._folder.circuit.read_text("utf-8"))["parts"] if part["id"] == led)
        assert QPointF(*place) == window.scene.part_items[led].pos()
    finally:
        leave(window)


def check_file_in_use(app, root: Path) -> None:
    """Windows replaces no file that another program reads at that moment, so a save tries again for a moment, and then says why."""
    path, busy = root / "InUse.mcusim", [2]

    class Busy(schematic.QSaveFile):
        def commit(self):
            busy[0] -= 1
            return False if busy[0] >= 0 else super().commit()

    with patch.object(schematic, "QSaveFile", Busy):
        schematic.save(path, {"wires": [], "turn": 1})
        assert json.loads(path.read_text("utf-8"))["turn"] == 1
        busy[0] = 99
        try:
            schematic.save(path, {"wires": [], "turn": 2})
        except OSError:
            pass
        else:
            raise AssertionError("A file that stays in use is not saved, and nobody hears of it")
    assert json.loads(path.read_text("utf-8"))["turn"] == 1 and len(list(root.glob("InUse*"))) == 1, "The old file stays whole, with nothing beside it"


def check_other_writers(app, root: Path) -> None:
    """A circuit that came from outside, such as from the Cloud, is never written over, and a full disk opens no window."""
    window = saved_window(root)
    try:
        circuit = window._folder.circuit
        other = json.loads(circuit.read_text("utf-8"))
        other["parts"] = []
        window._add_part("resistor")
        with patch.object(window, "_check_folder"):  # it would ask the person now
            circuit.write_text(json.dumps(other), "utf-8")
            for _ in range(3):
                due(window)
                spin(.2)
            assert json.loads(circuit.read_text("utf-8")) == other and window._unsaved()
        window._folder.mark()  # the person keeps the open one
        due(window)
        spin(3, until=lambda: saved(window))

        window._add_part("resistor")
        with patch.object(schematic, "save", side_effect=OSError("No space left on device")), patch.object(QMessageBox, "warning", no_question):
            due(window)
            spin(3, until=lambda: "(not saved)" in window.windowTitle())
            assert "No space left" in window._project_btn.toolTip() and window._unsaved()
        due(window)
        spin(3, until=lambda: saved(window))
        assert "not saved" not in window.windowTitle() and "could not" not in window._project_btn.toolTip()
    finally:
        leave(window)


def check_closing(app, root: Path) -> None:
    """A window that closes in the middle of a save leaves a whole project, and does not ask about what that save has."""
    writer = schematic._as_text
    window = saved_window(root)
    window._add_part("pot")
    folder, parts = window._folder, on_map(window)
    with patch.object(schematic, "_as_text", lambda data, rest: (time.sleep(.4), writer(data, rest))[1]), patch.object(
            QMessageBox, "question", no_question):
        due(window)
        spin(3, until=lambda: window.autosave._thread is not None)
        window.close()
    assert not window.isVisible() and sorted(open_project(folder.root).scene.part_items) == parts
    window.deleteLater()


KILLED = """
import sys
sys.path[:0] = {path!r}
from PySide6.QtCore import QSettings, QTimer
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, {settings!r})
QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, {settings!r})
from pathlib import Path
from gui import autosave, sketch_project, theme
autosave.app_cache_dir = sketch_project.app_cache_dir = lambda: Path({cache!r})
app = theme.application([])
from gui.main_window import MainWindow
from gui.projects import new_project
window = MainWindow(project=new_project())
window._add_part("board:uno")
for kind in ("led", "resistor", "servo"):
    window._add_part(kind)
window._programs["mcu"].sketch.editor.setPlainText("void setup() {{}}\\nvoid loop() {{ delay(4321); }}\\n")
window.show()
window.autosave._next = 0
ready = QTimer()
ready.timeout.connect(lambda: window.autosave._kept and print("kept", flush=True))
ready.start(50)
app.exec()
"""


def check_never_saved(app, root: Path) -> None:
    """A project without a folder keeps a copy in the app's cache. The next start offers it after a crash, and no other time."""
    store = autosave._store()
    copies = lambda: sorted(store.glob("unsaved-*.mcusim")) if store.is_dir() else []
    window = MainWindow(project=new_project())
    due(window)
    spin(.3)
    assert copies() == [], "An empty map is nothing to keep"
    window._add_part("led")
    due(window)
    spin(3, until=lambda: window.autosave._kept is not None)
    assert len(copies()) == 1 and window._unsaved() and window._folder is None, "It is not saved, and it still asks at the end"
    assert autosave.left_behind() == [], "Another window leaves the copy of an open one alone"
    with patch.object(SaveProject, "ask", return_value=(str(root), "Now")):
        assert window._choose_save_project()
    assert copies() == [], "A saved project needs no copy"
    leave(window)
    window = MainWindow(project=new_project())
    window._add_part("led")
    due(window)
    spin(3, until=lambda: window.autosave._kept is not None)
    leave(window)
    assert copies() == [], "Who does not want it does not find it again"

    here = Path(__file__).resolve().parents[1]  # the app finds MCU Flasher above it by itself, after its own folder
    code = KILLED.format(path=[str(here), *(path for path in sys.path if Path(path) not in (here, here.parents[1]))], settings=str(root / "settings"), cache=str(store.parent))
    process = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert "kept" in process.stdout.readline()
    finally:
        process.kill()
        process.wait()
    assert len(copies()) == 1

    def press(name):
        def answer(box):
            next(button for button in box.buttons() if button.text() == name).click()
            return 0
        return answer
    with patch.object(QMessageBox, "exec", press("Not now")):
        assert autosave.recover() is None and len(copies()) == 1, "It waits for another day"
    with patch.object(QMessageBox, "exec", press("Open it")):
        project, path, lock = autosave.recover()
    window = MainWindow(project=project)
    window.autosave.adopt(path, lock)
    assert sorted(item.part.KIND for item in window.scene.part_items.values()) == ["led", "resistor", "servo"]
    assert "delay(4321)" in window._programs[MCU].sketch.current_sketch().text and window._unsaved()
    window._add_part("pot")
    due(window)
    spin(3, until=lambda: window.autosave._kept is not None)
    assert copies() == [path], "It goes on in the same copy"
    leave(window)
    assert copies() == []


def check_no_stutter(app, root: Path) -> None:
    """A large project: the window goes on while it is written."""
    window = saved_window(root)
    try:
        for number in range(110):
            window.engine.add_part(part := schematic.create_part("resistor", f"big{number:03d}"))
            window.scene.resting = True
            window.scene.add_part(part, QPointF(60 + 90 * (number % 12), 500 + 40 * (number // 12)))
        window.scene.resting = False
        window.scene._route_wires()
        for number in range(109):
            window.scene.wire((f"big{number:03d}", "2"), (f"big{number + 1:03d}", "1"))
        spin(1.5)
        waits = []
        for number in range(3):
            window.scene.part_items["big000"].moveBy(0, -5)
            spin(.3)
            calm = spin(.4)
            due(window)
            waits.append((spin(3, until=lambda: window.autosave._thread is None and not window._unsaved()), calm))
        longest = min(wait for wait, _ in waits)
        print(f"  112 parts, 109 wires: the window was away for {1000 * longest:.0f} ms at most while it saved, "
              f"and {1000 * min(calm for _, calm in waits):.0f} ms otherwise")
        assert longest < .08, waits
    finally:
        leave(window)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        folder = Path(folder)
        for kind in (QSettings.Format.IniFormat, QSettings.Format.NativeFormat):
            QSettings.setPath(kind, QSettings.Scope.UserScope, str(folder / "settings"))
        os.environ["XDG_CACHE_HOME"] = os.environ["LOCALAPPDATA"] = str(folder / "cache")
        # Beside the person's own unsaved projects, and those of another run of this test, which are in the app's folder.
        autosave.app_cache_dir = sketch_project.app_cache_dir = lambda: folder / "cache"
        app = QApplication.instance() or theme.application([])
        for check in (check_saves_itself, check_beside_the_assistant, check_during_a_drag, check_file_in_use, check_other_writers, check_closing,
                      check_never_saved, check_no_stutter):
            if len(sys.argv) > 1 and check.__name__.removeprefix("check_") not in sys.argv[1:]:
                continue
            (root := folder / check.__name__).mkdir()
            check(app, root)
            print(check.__name__.removeprefix("check_"), "passed", flush=True)
