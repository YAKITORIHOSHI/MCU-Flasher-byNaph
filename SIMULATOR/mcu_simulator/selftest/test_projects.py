"""Sketch folders shared with MCU Flasher: files, the .mcusim beside the sketch, the project window and file tabs."""

import json
import os
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPointF, QSettings, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox, QPushButton

from gui import board_sketches, schematic, theme
from gui.main_window import MainWindow
from gui.projects import ProjectPicker, SaveProject, default_parent, new_project, open_project
from main.core.cloud_sketch_service import LINK_NAME
from main.qt.combo_popup import GlassMenu
from gui.sketch_project import Sketch, SketchFolder, belongs
from gui.uno_sketch import EMPTY_SKETCH
from main.core import config
from main.core.simulator_link import find_simulator, saved_by_simulator
from main.qt.combo_popup import GlassMenu
from main.qt.project_dialog import ProjectDialog
from sim.parts import create_part
from sim.pinhub import MCU

MAIN = '#include "src/h/Pins.h"\nvoid setup() { pinMode(LED, OUTPUT); }\nvoid loop() {}\n'


def make(root: Path, name="OTA_TEST") -> Path:
    project = root / name
    (project / "src" / "h").mkdir(parents=True)
    (project / "data").mkdir()
    (project / f"{name}.ino").write_bytes(b"\xef\xbb\xbf" + MAIN.replace("\n", "\r\n").encode())
    (project / "src" / "h" / "Pins.h").write_text("#pragma once\n#define LED 13\n")
    (project / "README.md").write_text("# OTA\n")
    (project / "AGENTS.md").write_text("notes for an assistant\n")
    (project / "data" / "index.html").write_text("<!doctype html>\n")
    return project


def refuses(call, *words):
    try:
        call()
    except (ValueError, RuntimeError) as exc:
        assert all(word in str(exc) for word in words), exc
    else:
        raise AssertionError(f"Expected a refusal about {words}")


def check_names() -> None:
    for name in ("a.ino", "a.h", "src/h/a.h", "src/S/a.S", "src/deep/er/a.cpp", "data/a.html", "data/old.HTM",
                 "data/site.json", "data/a.txt", "a.md", "a.txt", "a b.cpp"):
        assert belongs(name), name
    for name in ("../a.h", "/a.h", "src/../a.h", "lib/a.h", "data/a.cpp", "data/x/a.css", "a.py", "CON.h", "a\\b.h", ""):
        assert not belongs(name), name
    refuses(lambda: Sketch("", "../x.ino"), "entry point")
    refuses(lambda: Sketch("", "A.ino", {"a.INO": ""}), "Invalid")
    both = Sketch(MAIN, "A.ino", {"B.ino": MAIN, "note.md": "x"})
    assert both.mains() == ["A.ino", "B.ino"] and "note.md" not in both.code().files


def check_folder(root: Path) -> None:
    project = make(root)
    folder = SketchFolder.open(project)
    sketch = folder.sketch()
    main = project / "OTA_TEST.ino"
    original = main.read_bytes()
    assert sketch.text == MAIN and set(sketch.files) == {"src/h/Pins.h", "README.md", "data/index.html"}
    folder.write(sketch)
    assert main.read_bytes() == original, "Saving an untouched sketch leaves every byte alone"
    mine = Sketch(sketch.text + "// mine\n", sketch.name, sketch.files)
    folder.write(mine)
    assert main.read_bytes() == original + b"// mine\r\n", "The mark at the start and the line endings stay"

    # Another app saves one file while a different one is edited here, then both change the same one.
    assert not folder.changed()
    (project / "README.md").write_text("# Changed in MCU Flasher\n")
    (project / "src" / "h" / "New.h").write_text("#pragma once\n")
    edited = Sketch(mine.text + "// more\n", mine.name, mine.files)
    assert folder.changed()
    merged, _other, both = folder.merge(edited)
    assert not both and merged.text == edited.text and merged.files["README.md"].startswith("# Changed")
    assert "src/h/New.h" in merged.files
    main.write_bytes(b"theirs\n")
    refuses(lambda: SketchFolder.write(folder, merged), "changed")
    assert main.read_bytes() == b"theirs\n", "A file changed outside is never overwritten unasked"
    keep, take, both = folder.merge(merged)
    assert both == ["OTA_TEST.ino"] and keep.text == merged.text and take.text == "theirs\n"
    folder.write(keep)
    assert folder.sketch().text == keep.text

    (project / "README.md").unlink()
    gone, _other, both = folder.merge(keep)
    assert not both and "README.md" not in gone.files, "A file deleted outside closes when it was not edited here"

    (project / "Latin.h").write_bytes(b"// caf\xe9\n")
    refuses(lambda: SketchFolder.open(project), "Latin.h", "UTF-8")
    (project / "Latin.h").unlink()
    (project / "page.txt").write_bytes(b"caf\xe9\n")
    assert "page.txt" not in SketchFolder.open(project).sketch().files

    first = SketchFolder.create(root, "Fresh", Sketch(MAIN))
    second = SketchFolder.create(root, "Fresh", Sketch(MAIN))
    assert first.entry == "Fresh.ino" and second.root.name == "Fresh (1)" and second.entry == "Fresh (1).ino"
    assert SketchFolder.open(second.root).sketch().text == MAIN
    refuses(lambda: SketchFolder.create(Path(theme._PROJECT_ROOT), "Inside", Sketch(MAIN)), "outside")
    refuses(lambda: SketchFolder.create(root, "a/b", Sketch(MAIN)))


def save_as(window, parent: Path, name: str) -> Path:
    """Save a project that has no folder yet, without its question. Returns the folder."""
    with patch.object(SaveProject, "ask", return_value=(str(parent), name)):
        assert window._choose_save_project()
    return window._folder.root


def check_flasher_link(app, root: Path) -> None:
    """MCU Flasher and the simulator see each other's saves and can find the open simulator window."""
    sketch = make(root)
    window = MainWindow(project=open_project(sketch))
    window.show()
    text = lambda: window.sketch_panel.current_sketch().text
    assert window._folder is None and text() == MAIN and not list(sketch.glob("*.mcusim")), "The sketch gets a copy"
    project = save_as(window, root, "Bench")
    copy = project / "sketches" / "OTA_TEST"
    main = copy / "OTA_TEST.ino"

    def until(ready, seconds=6):
        deadline = time.monotonic() + seconds
        while not ready() and time.monotonic() < deadline:
            QTest.qWait(20)
        assert ready()

    try:
        with patch.object(MainWindow, "isActiveWindow", return_value=False), \
                patch.object(QMessageBox, "exec", side_effect=AssertionError("No question behind another window")):
            main.write_text("// from MCU Flasher\n" + MAIN)
            until(lambda: text().startswith("// from MCU Flasher"))
            assert not window._unsaved()
            window.sketch_panel.editor.setPlainText(text() + "// typed here\n")
            main.write_text("// both\n" + MAIN)
            QTest.qWait(2300)
            assert text().endswith("// typed here\n"), "Unsaved edits stay until the person can choose"
        with patch.object(QMessageBox, "exec"), patch.object(QMessageBox, "clickedButton", return_value=None):
            window._check_folder()  # Keep mine
        assert text().endswith("// typed here\n")

        cache = copy / ".mcu_flasher_build_cache"
        cache.mkdir(exist_ok=True)
        with patch.object(window, "_next_build"):
            window._request_run((MCU,))
        window._cancel_builds()
        assert main.read_text().endswith("// typed here\n"), "What runs is saved first, so MCU Flasher flashes the same"
        assert saved_by_simulator(copy, "OTA_TEST.ino", main.read_text())
        assert not saved_by_simulator(copy, "OTA_TEST.ino", main.read_text() + "// an assistant's line\n")
        window._programs[MCU].sketch.files.folder.delete("README.md")
        assert saved_by_simulator(copy, "README.md", None) and not saved_by_simulator(copy, "OTA_TEST.ino", None)

        # A file sync replaces the circuit.
        assert window._choose_save_project() and not window.scene.part_items
        other = open_project(project)
        other.scene.add_part(create_part("led", "LED1"))
        schematic.save(project / "Bench.mcusim", schematic.in_folders(
            schematic.snapshot(other.scene, {MCU: Sketch(MAIN)}), {MCU: "OTA_TEST"}))
        until(lambda: "LED1" in window.scene.part_items)

        assert all(map(find_simulator, (project, copy))) and not find_simulator(root)
        assert all(button.text() != "Flash" for button in window._toolbar.findChildren(QPushButton))
        assert ProjectPicker().load(project)["error"].startswith("This project is already open")
    finally:
        close(window)
    assert not find_simulator(project)


def check_original_sketch(app, root: Path) -> None:
    """The project works on a copy. When MCU Flasher changes the original, the copy can take the newer code."""
    sketch = make(root, "Original")
    (sketch / "data" / "logo.png").write_bytes(b"\x89PNG\xff")
    window = MainWindow(project=open_project(sketch))
    text = lambda: window.sketch_panel.current_sketch().text
    answer = lambda take: patch.object(MainWindow, "_ask_version", return_value=take)
    try:
        assert find_simulator(sketch), "A second start with the same sketch finds this window"
        project = save_as(window, root, "Copying")
        copy = project / "sketches" / "Original"
        assert (copy / "data" / "logo.png").read_bytes() == b"\x89PNG\xff" and not (copy / "AGENTS.md").exists()
        (sketch / "Original.ino").write_text("// newer\n" + MAIN)
        with patch.object(MainWindow, "_ask_version", side_effect=AssertionError("An untouched copy just follows")):
            window._check_folder()
        assert text().startswith("// newer")
        window.sketch_panel.editor.setPlainText("// my own\n" + MAIN)
        (sketch / "Original.ino").write_text("// newest\n" + MAIN)
        with answer(False) as asked:
            window._check_folder()
            window._check_folder()
        assert asked.call_count == 1 and text().startswith("// my own")
        assert window._choose_save_project() and (sketch / "Original.ino").read_text().startswith("// newest")
    finally:
        close(window)

    (sketch / "Original.ino").write_text("// changed while closed\n" + MAIN)
    again = open_project(sketch)
    assert again.folder.root == project, "Simulating the sketch again opens the project that has its copy"
    window = MainWindow(project=again)
    try:
        with answer(True) as asked:
            window._check_folder()
        assert asked.called and text().startswith("// changed while closed")
        assert window._programs[MCU].sketch.files.folder.root == copy
    finally:
        close(window)


def check_board_names(app, root: Path) -> None:
    """A new board's sketch has the board's name, and an existing sketch keeps its own and takes that place."""
    window = MainWindow(project=new_project())
    name = lambda uid: window._programs[uid].sketch.current_sketch().name
    try:
        boards = [window._add_part(f"board:{key}") for key in ("uno", "esp32s3", "esp32s3", "esp32c3", "esp32", "esp32-devkit-v4",
                                                              "microbit", "microbit-breakout")]
        assert [name(uid) for uid in boards] == ["Arduino-UNO-R3.ino", "ESP32-S3.ino", "ESP32-S3-2.ino", "ESP32-C3.ino",
                                                 "ESP32-DevKit-V1.ino", "ESP32-DevKitC-V4.ino", "micro-bit.ino", "micro-bit-2.ino"]
        sketches = save_as(window, root, "Named") / "sketches"
        edited = window._programs[boards[3]].sketch
        edited.editor.setPlainText(MAIN + "// mine\n")
        original = make(root, "OTA-Test")
        before = {path: path.read_bytes() for path in original.rglob("*") if path.is_file()}
        for uid in (boards[1], boards[3]):
            assert board_sketches.add_copy(window, uid, original) == ""
        assert name(boards[1]) == "OTA-Test.ino" and (sketches / "ESP32-S3").is_dir(), "Nothing goes before a save"
        assert window._choose_save_project() and (sketches / "OTA-Test" / "OTA-Test.ino").is_file()
        assert not (sketches / "ESP32-S3").exists(), "The board's empty sketch stays beside the one that replaced it"
        assert "// mine" in (sketches / "ESP32-C3" / "ESP32-C3.ino").read_text(), "Code that a person wrote was deleted"
        assert {path: path.read_bytes() for path in original.rglob("*") if path.is_file()} == before

        empty = window._programs[boards[2]].sketch
        said = board_sketches.add_copy(window, boards[2], original)
        assert said == "" and empty.sketch_button.text().startswith("OTA-Test"), (said, empty.sketch_button.text())
        window._select_board(boards[2])
        button = window.sketch_panel.sketch_button
        window.show()
        app.processEvents()
        QCursor.setPos(window.mapToGlobal(window.rect().topLeft()))
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        assert isinstance(button.menu(), GlassMenu) and button.menu().isVisible() and button.menu().width() == button.width()
        next(action for action in button.menu().actions() if action.text() == "ESP32-S3-2").trigger()
        button.menu().hide()
        assert name(boards[2]) == "ESP32-S3-2.ino" and window._choose_save_project()
        assert (sketches / "ESP32-S3-2" / "ESP32-S3-2.ino").is_file(), "A board runs the empty sketch again, so it must stay"
    finally:
        close(window)

    window = MainWindow(project=open_project(make(root, "Unsaved")))
    try:  # Secret Keys of a copy that has no folder yet
        with patch.object(SaveProject, "ask", return_value=None), \
                patch("main.qt.secret_keys_window.SecretKeysWindow", side_effect=AssertionError("keys for the original")):
            window._open_secret_keys(window.sketch_panel.files.sketch_dir_path)
    finally:
        close(window)


def check_board_folders(app, root: Path) -> None:
    """Each board runs a sketch folder of its own inside the simulator project."""
    project = new_project()
    assert not project.scene.boards and not project.scene.part_items and not project.sketches, "A new project is empty"
    window = MainWindow(project=project)
    program = lambda uid: window._programs[uid].sketch
    def menu(uid):
        board_sketches.fill_menu(window, uid)
        return {action.text(): action for action in program(uid).sketch_button.menu().actions()}
    try:
        uno, esp = window._add_part("board:uno"), window._add_part("board:esp32")
        assert program(uno).current_sketch().text == EMPTY_SKETCH
        assert board_sketches.add_copy(window, esp, make(root, "Receiver")) == ""
        folder = save_as(window, root, "Two Boards")
        data = json.loads((folder / "Two Boards.mcusim").read_text())
        assert data["version"] == 5 and data["sketches"] == {uno: {"folder": "Arduino-UNO-R3"}, esp: {"folder": "Receiver"}}
        assert (folder / "sketches" / "Receiver" / "src" / "h" / "Pins.h").is_file() and not window._unsaved()
        choices = menu(uno)
        assert choices["Arduino-UNO-R3"].isChecked() and not choices[next(t for t in choices if t.startswith("Receiver"))].isEnabled()

        with patch.object(board_sketches.NewSketch, "exec", lambda ask: ask.name.setText("Sender") or 1):
            choices["New sketch…"].trigger()  # in the language of the sketch that the board has now
        assert program(uno).current_sketch().name == "Sender.ino" and window._unsaved()
        assert window._choose_save_project() and "Arduino-UNO-R3" in menu(uno), "The sketch it ran before stays in the project"
        window.sketch_panel.editor.sync()
        program(uno).editor.setPlainText(MAIN + "// typed\n")
        menu(uno)["Arduino-UNO-R3"].trigger()
        assert (folder / "sketches" / "Sender" / "Sender.ino").read_text().endswith("// typed\n"), "Switching saves first"
        assert program(uno).sketch_button.text() == "Arduino-UNO-R3"
        with patch.object(QInputDialog, "getText", return_value=("Main", True)):
            menu(uno)["Rename…"].trigger()
        assert (folder / "sketches" / "Main" / "Main.ino").is_file() and not (folder / "sketches" / "Arduino-UNO-R3").exists()
        assert not window._unsaved() and program(uno).sketch_button.text() == "Main"

        # Undo brings a board back with the folder it had.
        window._history_timer.stop()
        window._record_edit()
        window._delete_part(esp)
        window._record_edit()
        window._undo_edit()
        assert program(esp).files.folder.root.name == "Receiver" and not window._unsaved()
        assert window.rename_project("Renamed Pair")["success"]
        folder = root / "Renamed Pair"
        assert (folder / "Renamed Pair.mcusim").is_file() and not window._unsaved()
        program(esp).editor.appendPlainText("// after the rename")
        assert window._choose_save_project() and "after the rename" in (
            folder / "sketches" / "Receiver" / "Receiver.ino").read_text()
    finally:
        close(window)

    circuit = folder / "Renamed Pair.mcusim"
    data = json.loads(circuit.read_text())
    data["sketches"] = {uno: {"folder": "Receiver"}, esp: {"folder": "Receiver"}}
    circuit.write_text(json.dumps(data))
    shared = open_project(folder)
    assert [board.folder is None for board in shared.sketches.values()] == [False, True], "Two boards share no folder"
    for bad in ("../outside", "..", "Gone", "a/b"):
        data["sketches"][uno] = {"folder": bad}
        circuit.write_text(json.dumps(data))
        opened = open_project(circuit)
        assert bad in opened.note and opened.sketches[uno].folder is None, bad
    assert open_project(folder / "sketches" / "Receiver").folder.root == folder, "A sketch inside opens its project"


def check_deleting_a_board(app, root: Path) -> None:
    """A board on the map goes only after a question about its sketch. A kept sketch can run on another board."""
    window = MainWindow(project=new_project(board_key="uno"))
    asked = []

    def answer(label):
        def press():
            box = QApplication.activeModalWidget()
            asked.append(f"{box.text()} {box.informativeText()}")
            next(button for button in box.buttons() if button.text().replace("&", "") == label).click()
        QTimer.singleShot(0, press)

    def menu(uid):
        board_sketches.fill_menu(window, uid)
        return {action.text(): action for action in window._programs[uid].sketch.sketch_button.menu().actions() if action.text()}

    def delete(uid, label):
        window._history_timer.stop()
        window._record_edit()
        answer(label)
        window.scene.part_deleted.emit(uid)
        window._record_edit()

    try:
        window.show()
        first, second = MCU, window.scene.add_board("esp32", QPointF(900, 0))
        window._sync_programs()
        window._programs[first].sketch.editor.setPlainText(MAIN + "// first\n")
        delete(first, "Cancel")
        assert first in window._programs and "Arduino Uno" in asked[-1] and "Arduino-UNO-R3" in asked[-1], asked

        # In a project without a folder the sketch waits in the list.
        delete(first, "Keep the sketch")
        assert first not in window._programs
        window._undo_edit()
        assert first in window._programs and not window._kept_sketches
        delete(first, "Keep the sketch")
        menu(second)["Arduino-UNO-R3"].trigger()
        assert "// first" in window._programs[second].sketch.current_sketch().text and not window._kept_sketches
        with patch.object(SaveProject, "ask", return_value=(str(root), "Boards")):
            assert window._choose_save_project()
        sketches = root / "Boards" / "sketches"
        assert [path.name for path in sketches.iterdir()] == ["Arduino-UNO-R3"]

        # Kept and never used again: a save gives it a folder.
        third = window.scene.add_board("uno", QPointF(0, 900))
        window._sync_programs()
        name = Path(window._programs[third].sketch.current_sketch().name).stem
        delete(third, "Keep the sketch")
        assert window._choose_save_project() and (sketches / name).is_dir() and name in menu(second)

        # Deleted with its board: gone from the list at once, and in the bak folder after a save. Undo brings both back.
        delete(second, "Delete both")
        assert (sketches / "Arduino-UNO-R3").is_dir(), "Nothing moves before a save"
        assert window._choose_save_project() and not (sketches / "Arduino-UNO-R3").exists()
        assert "// first" in (root / "Boards" / "bak" / "Arduino-UNO-R3" / "Arduino-UNO-R3.ino").read_text()
        window._undo_edit()
        assert (sketches / "Arduino-UNO-R3" / "Arduino-UNO-R3.ino").is_file() and window._choose_save_project()
        assert "// first" in window._programs[second].sketch.current_sketch().text
        opened = open_project(root / "Boards")
        assert not opened.note and [board.folder.root.name for board in opened.sketches.values()] == ["Arduino-UNO-R3"]
    finally:
        close(window)


def check_old_files(app, root: Path) -> None:
    """Every .mcusim from before projects had their own folder still opens, and stays as it is."""
    sketch = make(root, "Older")
    scene = open_project(sketch).scene
    scene.add_part(create_part("led", "LED1"))
    old = sketch / "Older.mcusim"
    inside = schematic.snapshot(scene, Sketch("// the copy inside the file\n", "Older.ino"))
    for data in (inside, schematic.link(inside, MCU)):
        schematic.save(old, data)
        before = old.read_bytes()
        assert json.loads(before)["version"] in (2, 4)
        window = MainWindow(project=open_project(old))
        try:
            assert window.sketch_panel.current_sketch().text == MAIN and "LED1" in window.scene.part_items
            folder = save_as(window, root, "Newer")
            assert old.read_bytes() == before and (folder / "sketches" / "Older" / "Older.ino").is_file()
            theme.saved_settings().remove(board_sketches.COPIES)
        finally:
            close(window)
    alone = root / "Alone.mcusim"
    schematic.save(alone, inside)
    project = open_project(alone)
    assert project.sketches[MCU].sketch.text.startswith("// the copy") and project.folder is None and project.label == "Alone"
    picker = ProjectPicker()
    picker._open_path_edit.setText(str(alone))
    picker._btn_open_existing.click()
    assert picker.result() and picker.project.label == "Alone"
    picker.deleteLater()
    moved = root / "Moved.mcusim"
    moved.write_bytes(old.read_bytes())
    refuses(lambda: open_project(moved), "belongs to the sketch Moved")
    future = json.loads(old.read_text())
    future["version"] = 6
    moved.write_text(json.dumps(future))
    refuses(lambda: open_project(moved), "not a supported")


def close(window) -> None:
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
        window.close()


def check_picker(app, root: Path) -> None:
    project = make(root, "Picked")
    python = root / "Python"
    python.mkdir()
    (python / "main.py").write_text("from microbit import display\ndisplay.show(1)\n")
    plain_c = root / "PlainC"
    plain_c.mkdir()
    (plain_c / "PlainC.c").write_text("int main(void) { while (1) {} }\n")

    picker = ProjectPicker()
    picker.show()
    app.processEvents()
    shown = [picker._tabs.tabText(i) for i in range(picker._tabs.count())]
    assert isinstance(picker, ProjectDialog) and shown == ["Existing", "New", "Recent", "Open windows", "Cloud"], shown
    assert picker._language_combo.count() == 1 and picker._title_lbl.text() == "MCU Simulator"
    assert picker.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert picker.grab().toImage().pixelColor(0, 0).alpha() == 0 and picker._btn_close.isVisible()
    plc = root / "Relay"
    plc.mkdir()
    (plc / "Relay.S").write_text(".global main\nmain:\n    rjmp main\n")
    picker._open_path_edit.setText(str(plc))
    picker._open_existing()
    assert picker.project is None and "Arduino C and MicroPython" in picker._existing_status.text(), picker._existing_status.text()
    assert not list(plc.glob("*.mcusim")), "A project that is refused gets no simulator file"
    for folder, board in ((python, "microbit"), (plain_c, "uno")):
        opened = open_project(folder)
        assert (opened.label, opened.scene.board.board_key) == (folder.name, board), folder
        assert opened.sketches[MCU].sketch.label == folder.name and not list(folder.glob("*.mcusim"))
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(project / "Picked.ino"), "")) as browse:
        picker._btn_browse.click()
        assert "*.mcusim" in browse.call_args.args[-1] and Path(picker._open_path_edit.text()) == project / "Picked.ino"
    path = project / "src" / "h" / "Pins.h"
    picker._open_path_edit.setText(str(path))
    picker._btn_open_existing.setFocus()
    QTest.keyClick(picker._btn_open_existing, Qt.Key.Key_Return)
    assert picker.result() and picker.project.sketches[MCU].origin.root == project
    window = MainWindow(project=picker.project)
    picker.deleteLater()
    window.show()
    try:
        assert not list(project.glob("*.mcusim")), "Opening a sketch writes nothing"
        sketch, project = project, save_as(window, root, "Circuit")
        assert window.sketch_panel.files._current == "src/h/Pins.h"
        window._add_part("led")
        assert window._unsaved()
        other_project = make(root, "Other")
        window.show_project_picker()
        picker = window._project_picker
        picker._open_path_edit.setText(str(other_project))
        # A sketch goes onto a board of the map, or into a new project.
        asked = []
        with patch.object(GlassMenu, "exec", lambda menu, _at: asked.extend(menu.actions())):
            picker._btn_open_existing.click()
        assert [action.text().split("   ")[0] for action in asked if not action.isSeparator()] == [
            "Use Other on", window.scene.boards[MCU].title, "A new project"] and picker.isVisible() and picker.project is None
        with patch.object(ProjectPicker, "board_for", return_value=""), \
                patch.object(ProjectDialog, "_choose_project_window", return_value=False), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as prompt:
            picker._btn_open_existing.click()
        assert prompt.called and picker.project is None and window._folder.root == project and window._unsaved()
        assert not window._drop_links() and not window._sync_links()

        with patch.object(ProjectPicker, "board_for", return_value=""), \
                patch.object(ProjectDialog, "_choose_project_window", return_value=True), \
                patch.object(QMessageBox, "question", side_effect=AssertionError("The current circuit stays open")):
            picker._btn_open_existing.click()
        app.processEvents()
        (other_window,) = MainWindow._project_windows
        try:
            assert other_window._folder is None and window._folder.root == project and window._unsaved()
            window.show_project_picker()
            picker = window._project_picker
            rows = picker._open_projects_list
            assert rows.count() == 2 and "(this window)" in rows.item(0).text() and "Other" in rows.item(1).text()
            rows.setCurrentRow(1)
            with patch.object(other_window, "activateWindow") as focus:
                picker._focus_project_btn.click()
            focus.assert_called_once()
        finally:
            close(other_window)

        window.show_project_picker()
        picker = window._project_picker
        listing = picker._recent_list
        listing.setCurrentItem(next(listing.item(i) for i in range(listing.count())
                                    if listing.item(i).data(Qt.ItemDataRole.UserRole) == str(project)))
        with patch("main.qt.sketch_rename.ask_sketch_name", return_value="Renamed"), \
                patch.object(QMessageBox, "warning", side_effect=AssertionError("The project should rename")):
            picker._btn_rename_recent.click()
        renamed = root / "Renamed"
        assert window._folder.root == renamed and (renamed / "sketches" / "Picked" / "Picked.ino").is_file()
        assert (renamed / "Renamed.mcusim").is_file() and not project.exists()
        assert window.scene.part_items and not window._unsaved()
        assert board_sketches.recent_projects()[0] == str(renamed)
        with patch("main.core.config.load_recent_projects", return_value=[str(other_project), str(renamed)]):
            picker._recent_sections.setCurrentIndex(1)
        listing = picker._recent_list
        assert [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())] == [str(other_project)]
        with patch.object(ProjectPicker, "board_for", return_value=MCU):
            picker._btn_open_recent.click()
        files = window.sketch_panel.files
        assert not picker.isVisible() and files.origin.root == other_project and window._folder.root == renamed
        (other_project / LINK_NAME).write_text('{"schema": 1}', encoding="utf-8")
        assert window._choose_save_project()
        assert (renamed / "sketches" / "Other" / LINK_NAME).is_file(), "The board's copy pushes to the same cloud sketch"
    finally:
        close(window)

    picker = ProjectPicker()
    picker._new_name_edit.setText("Made Here")
    picker._new_parent_edit.setText(str(root))
    picker._create_project()
    (made,) = root.glob("Made*")
    assert picker.result() and picker.project.folder.root == made and (made / f"{made.name}.mcusim").is_file()
    assert not picker.project.scene.boards, "A new project is an empty map"
    picker.deleteLater()

    mismatched = make(root, "Mismatched")
    (mismatched / "Mismatched.ino").rename(mismatched / "Match.ino")
    picker = ProjectPicker()
    picker._open_path_edit.setText(str(mismatched))
    with patch("main.qt.project_dialog.confirm_arduino_folder_rename", return_value=True) as confirm:
        picker._btn_open_existing.click()
    assert confirm.called and picker.result() and picker.project.label == "Match" and not mismatched.exists()
    picker.deleteLater()


def check_places(app, root: Path) -> None:
    """Saving starts in Documents, wherever the last project was. Projects that moved to Cloud/SIMULATOR stay known."""
    from main.core.cloud_folders import organize

    documents = root / "My documents"
    documents.mkdir()
    window = MainWindow(project=new_project(board_key="uno"))
    try:
        (root / "Cloud").mkdir()
        with patch.object(SaveProject, "ask", return_value=(str(root / "Cloud"), "Robot")):
            assert window._choose_save_project()
    finally:
        close(window)
    old, new = root / "Cloud" / "Robot", root / "Cloud" / "SIMULATOR" / "Robot"
    assert board_sketches.recent_projects()[0] == str(old)
    with patch("gui.projects.QStandardPaths.writableLocation", return_value=str(documents)):
        assert default_parent() == ProjectPicker()._new_parent_edit.text() == str(documents)
        assert default_parent(sketch=True) == str(documents)
        with patch.object(SaveProject, "exec", return_value=SaveProject.DialogCode.Accepted):
            assert SaveProject.ask(None, "Robot") == (str(documents), "Robot")
    assert organize(root / "Cloud", opened=lambda _folder: False) == {str(old): str(new)}
    assert board_sketches.recent_projects()[0] == str(new) and open_project(new).folder.root == new


def check_cloud_picker(app, root: Path) -> None:
    project = make(root, "CloudSketch")
    service = SimpleNamespace(configured=True, is_authenticated=True, account_info={"uid": "owner"},
                              secure_storage_status=(False, "Unavailable"), check_connection=lambda: True,
                              list_sketches=lambda **_kwargs: [
                                  {"id": "sketch", "name": "CloudSketch", "language": "Standard Arduino"},
                                  {"id": "robot", "name": "Robot", "language": "Simulator project"}],
                              saved_login=lambda: None,
                              working_directory=lambda *_args, **_kwargs: project, pull_project=lambda _sketch: project)
    with patch("gui.projects.cloud_service", return_value=service):
        picker = ProjectPicker()
    cloud = picker._cloud_panel
    picker._tabs.setCurrentWidget(cloud)
    picker.show()
    for _ in range(200):
        if cloud._sketches.count():
            break
        QTest.qWait(20)
    assert cloud._sketches.count() and not cloud._sketches.selectedItems() and not cloud._open_btn.isEnabled(), \
        "Nothing is chosen until the person chooses it"
    cloud._sketches.setCurrentRow(0)
    assert cloud._open_btn.isEnabled(), cloud._status.text()
    listed = lambda: [cloud._sketches.item(row).text().splitlines()[0] for row in range(cloud._sketches.count())]
    assert (listed(), cloud._open_btn.text()) == (["Robot"], "Open project")
    cloud._sections.setCurrentIndex(1)
    assert (listed(), cloud._open_btn.text()) == (["CloudSketch"], "Open sketch")
    assert not cloud._open_btn.isEnabled()
    cloud._sketches.setCurrentRow(0)
    cloud._open_btn.click()
    for _ in range(200):
        if not picker.isVisible():
            break
        QTest.qWait(20)
    assert picker.result() and picker.project.label == "CloudSketch", cloud._status.text()
    picker.deleteLater()


def check_about(app, root: Path) -> None:
    """One click on the icon in the top bar tells who made it, and five open the developer's tickets."""
    window = MainWindow(project=new_project(board_key="uno"))
    window.show()

    def click(times):
        for _ in range(times):
            QTest.mouseClick(window._brand_icon, Qt.MouseButton.LeftButton)
        QTest.qWait(1000)

    try:
        click(1)
        box = QApplication.activeModalWidget()
        text = box.text() + box.informativeText()
        assert all(word in text for word in ("MCU Simulator", "Developer", "Naphtali Williams F. Go", "Credits", "Disclaimer")), text
        if folder := os.environ.get("MCU_SIM_SHOTS"):
            box.grab().save(f"{folder}/about.png")
        box.close()
        click(3)
        assert QApplication.activeModalWidget() is None and window._ticket_window is None
        with patch("main.qt.owner_ticket_dialog.OwnerTicketDialog._initialize_service"):  # no network in a test
            click(5)
        tickets = window._ticket_window
        assert tickets is not None and tickets.isVisible() and "ticket" in tickets.windowTitle().lower()
        tickets.close()
        click(5)
        assert window._ticket_window is tickets and tickets.isVisible(), "The same window comes back"
    finally:
        close(window)
    assert not tickets.isVisible(), "It closes with the Simulator's window"


def check_cloud_button(app, root: Path) -> None:
    """Upload an unsaved project from the top bar, then push and pull it there."""
    uploaded, pushed = [], []

    def upload(source, name="", **_options):
        uploaded.append(Path(source))
        return {"id": "robot", "name": name or Path(source).name, "revision": 1, "language": "Simulator project"}

    def pull(_sketch, destination=None, **_options):
        (Path(destination) / LINK_NAME).write_text(json.dumps({
            "schema": 1, "uid": "owner", "provider": "test", "sketch_id": "robot", "revision": 1, "name": "Robot",
            "files": []}))
        return Path(destination)

    service = SimpleNamespace(configured=True, is_authenticated=True, account_info={"uid": "owner"},
                              secure_storage_status=(False, "Unavailable"), check_connection=lambda: True,
                              list_sketches=lambda **_kwargs: [], saved_login=lambda: None, upload_project=upload,
                              pull_project=pull, sketch=lambda _id: {"id": "robot", "name": "Robot", "revision": 1},
                              push_project=lambda source, *_args, **_options: pushed.append(Path(source)) or {
                                  "id": "robot", "name": "Robot", "revision": 2})
    with patch("gui.projects.cloud_service", return_value=service):
        window = MainWindow(project=new_project(board_key="uno"))
        window.show()
        try:
            mark = window._cloud_btn  # the owner wants no second button that says where the project is
            assert not [button for button in window.title_bar.findChildren(QPushButton)]
            assert "only on this computer" in mark.toolTip() and "not saved" in window._project_btn.toolTip()
            local = mark.icon().pixmap(16, 16).toImage()
            window._cloud_btn.click()
            dialog = window._project_picker
            panel, wait = dialog.panel, lambda ready: [QTest.qWait(20) for _ in range(200) if not ready()]
            wait(lambda: panel._upload_btn.isEnabled())
            shown = [button.text() for button in panel.findChildren(QPushButton) if button.isVisible()]
            assert "Upload project" in shown and "All cloud projects…" in shown and "Push changes" not in shown, shown
            assert not panel._sketches.isVisible()
            assert panel._linked.isVisible() and "Nothing is here yet" in panel._linked.text(), "An empty box tells why it is empty"
            with patch("gui.main_window.SaveProject.ask", return_value=None):
                panel._upload_btn.click()
                assert not uploaded, "Nothing is uploaded before the project has a folder"
            with patch("gui.main_window.SaveProject.ask", return_value=(str(root), "Robot")):
                panel._upload_btn.click()
            wait(lambda: panel._push_btn.isVisible() and panel._push_btn.isEnabled())
            assert uploaded == [root / "Robot"] and panel._push_btn.isEnabled(), panel._status.text()
            assert not panel._upload_btn.isVisible()
            assert "linked to its copy" in mark.toolTip() and mark.icon().pixmap(16, 16).toImage() != local, "The Cloud button tells a Cloud project from a local one"
            link = root / "Robot" / LINK_NAME
            kept = link.read_bytes()
            link.unlink()
            window._check_folder()
            assert "only on this computer" in mark.toolTip() and mark.icon().pixmap(16, 16).toImage() == local
            link.write_bytes(kept)
            window._check_folder()
            assert "linked to its copy" in mark.toolTip()
            if folder := os.environ.get("MCU_SIM_SHOTS"):
                window.grab().save(f"{folder}/cloud-window.png")
                dialog.grab().save(f"{folder}/cloud-dialog.png")
            panel._push_btn.click()
            wait(lambda: pushed and not panel._busy)
            assert pushed == [root / "Robot"], panel._status.text()
            panel._open_btn.click()
            picker = window._project_picker
            assert picker is not dialog and picker._tabs.currentWidget() is picker._cloud_panel
            wait(lambda: not picker._is_busy())
            picker.reject()
            assert window._project_picker is None
        finally:
            close(window)
        app.processEvents()


def check_closing_during_scan(app, _root) -> None:
    """A slow folder is still being read when the window goes. This used to freeze the whole application."""
    picker = ProjectPicker()
    started = threading.Event()

    def slow_scan(_path) -> dict:
        started.set()
        time.sleep(.3)
        return {"error": "late"}

    with patch("main.qt.project_dialog._scan_existing_project_preview", slow_scan):
        picker._existing_preview_pending = (picker._existing_preview_revision, "slow")
        picker._start_existing_preview_scan()
        assert started.wait(5)
        picker.reject()
        picker.deleteLater()
        QTest.qWait(500)


def check_tabs(app, root: Path) -> None:
    project = make(root, "Tabs")
    (project / "data" / "About.HTM").write_text("<p>Hello</p>\n")
    (project / "data" / "site.json").write_text("{}\n")
    window = MainWindow(project=open_project(project))
    window.show()
    app.processEvents()
    project = save_as(window, root, "Tabbed") / "sketches" / "Tabs"
    try:
        files = window.sketch_panel.files
        names = lambda: [files.bar.tabData(i) for i in range(files.bar.count())]
        assert names() == ["Tabs.ino", "README.md", "src/h/Pins.h", None,
                           "data/About.HTM", "data/index.html", "data/site.json"]
        divider = names().index(None)
        assert not files.bar.isTabEnabled(divider) and files.bar.tabToolTip(divider) == "Web Bundle files"
        files.show_file("src/h/Pins.h")
        QTest.keyClick(files.bar, Qt.Key.Key_Right)
        assert files.bar.currentIndex() == divider + 1, "The divider is skipped by the keyboard"
        assert files.editor.language == "html"
        files.editor.appendPlainText("<p>Saved here</p>")
        assert window._choose_save_project()
        assert "Saved here" in (project / "data" / "About.HTM").read_text()
        files.show_file("README.md")
        assert files.preview_button.isVisible() and files.editor.syntax is None
        files.preview_button.click()
        assert "OTA" in files.editor._page.toPlainText() and files.editor._page.isVisible()
        files.preview_button.click()
        assert not files.editor._page.isVisible()

        files.editor.appendPlainText("more")
        QTest.qWait(300)
        assert files.bar.tabText(files.bar.currentIndex()) == "README.md •" and window._unsaved()
        built = window.sketch_panel.current_code()
        files.editor.appendPlainText("and more")
        assert window.sketch_panel.current_code() == built, "A note never makes compiled code out of date"
        assert window._choose_save_project()
        assert (project / "README.md").read_text().endswith("and more") and not window._unsaved()
        assert files.bar.tabText(files.bar.currentIndex()) == "README.md"

        for name, home in (("Motor.h", "src/h/Motor.h"), ("Motor.cpp", "src/cpp/Motor.cpp"), ("style.css", "data/style.css"),
                           ("app.js", "data/app.js"), ("Notes.txt", "Notes.txt"), ("Wifi.ino", "Wifi.ino")):
            assert files.add_project_file(name) == {"success": True, "path": home}
            assert (project / home).is_file() and files.bar.tabData(files.bar.currentIndex()) == home
        assert not files.add_project_file("motor.h")["success"] and not files.add_project_file("a/b.h")["success"]
        files.show_file("src/h/Motor.h")
        files.editor.appendPlainText("// typed before the rename")
        assert files.rename_file("src/h/Motor.h", "Engine.h") == ""
        assert (project / "src/h/Engine.h").is_file() and not (project / "src/h/Motor.h").exists()
        assert "typed before the rename" in files.editor.toPlainText()
        assert files.rename_file("src/h/Engine.h", "Pins.h").endswith("already exists.")
        assert files.delete_file("Notes.txt") == "" and not (project / "Notes.txt").exists()
        assert [path for path in project.rglob("Notes*") if path.is_file()], "A deleted file is kept in bak"

        # MCU Flasher saves a file while this window is in the back.
        (project / "src/h/Pins.h").write_text("#pragma once\n#define LED 6\n")
        window._check_folder()
        assert window.sketch_panel.current_sketch().files["src/h/Pins.h"].endswith("LED 6\n")
        files.show_file("Wifi.ino")
        files.editor.setPlainText(MAIN)
        QTest.qWait(300)
        assert len(window.sketch_panel.current_sketch().mains()) == 2
        window.sketch_panel.compile_sketch(1)
        assert "Wifi.ino" in window.sketch_panel.console.toPlainText(), "Two main files are refused, as in MCU Flasher"
    finally:
        close(window)


def check_resources(app, root: Path) -> None:
    """Resources lists libraries only, and installs into the folder that compiling reads."""
    from src.modules import arduino_lib_req as engine

    release = {"name": "Tiny Blink", "version": "1.2.0", "author": "Naph", "maintainer": "Naph", "sentence": "Blinks.",
               "paragraph": "", "website": "https://example.com", "category": "Other", "architectures": ["*"],
               "types": ["Contributed"], "repository": "https://example.com/tiny.git",
               "url": "https://example.com/Tiny_Blink-1.2.0.zip", "archiveFileName": "Tiny_Blink-1.2.0.zip",
               "size": 100, "checksum": "SHA-256:" + "0" * 64}
    index = root / "index"
    index.mkdir()
    (index / "library_index.json").write_text(json.dumps({"libraries": [release]}))
    shared = root / "_MCUFlasherByNaph_src"
    for folder, properties in (("Libs/Tiny_Blink-1.2.0", "name=Tiny Blink\nversion=1.2.0\n"),
                               ("Boards/avr-1.8.6/libraries/Wire", "name=Wire\nversion=1.0\n")):
        (shared / folder).mkdir(parents=True)
        (shared / folder / "library.properties").write_text(properties)
    (shared / "Boards/avr-1.8.6/platform.txt").write_text("name=Arduino AVR Boards\nversion=1.8.6\n")
    with patch.multiple(engine, INDEX_CACHE_DIR=str(index), LIBRARY_CACHE_FILE=str(index / "library_index.json"),
                        SETTINGS_FILE=str(index / "settings.json")), \
            patch.object(engine.BrowserEngine, "_load_index", side_effect=AssertionError("No network for a fresh index")):
        engine._save_settings({"download_dir": str(shared)})
        window = MainWindow()
        window._replace_project(new_project(board_key="uno"))
        window.show()
        try:
            window._resources_btn.click()
            resources = window._resources
            for _ in range(800):
                QTest.qWait(25)
                if not resources._busy and resources._installed_items:
                    break
            book = resources.notebook
            shown = [book.tabText(i) for i in range(book.count()) if book.isTabVisible(i)]
            assert shown == ["Library index", "Installed libraries"], shown
            assert not resources.sources_btn.isVisible() and not resources.board_tab.all_items
            assert list(resources.lib_tab.all_items) == ["Tiny Blink"], resources.status_label.text()
            assert [item["name"] for item in resources._installed_items] == ["Tiny Blink"], (
                "No boards, no core's libraries", resources._installed_items)
            resources.installed_tab.listbox.setCurrentIndex(resources.installed_tab.model.index(0))
            assert not resources.installed_tab.use_toggle.isVisible()
            with patch.object(type(window), "_compiling", True):
                assert resources._build_running(), "Libraries stay as they are while a sketch compiles"
            resources.close()
            assert not resources.isVisible()
            window._resources_btn.click()
            assert resources.isVisible() and window._resources is resources
        finally:
            close(window)
        app.processEvents()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        folder = Path(folder).resolve()
        config.LOCAL_GUI_CONFIG = config.GUI_CONFIG_FILE = folder / "gui_config.json"
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(folder / "settings"))
        app = QApplication([])
        app.setStyle("Fusion")
        theme.apply_application_theme(app)
        check_names()
        for check in (check_folder, check_flasher_link, check_original_sketch, check_board_names, check_board_folders,
                      check_old_files, check_deleting_a_board,
                      check_picker, check_places, check_cloud_picker, check_cloud_button, check_about,
                      check_closing_during_scan, check_tabs, check_resources):
            root = folder / check.__name__
            root.mkdir()
            check(root) if check is check_folder else check(app, root)
            print(check.__name__.removeprefix("check_"), "passed")
