"""Sketch folders shared with MCU Flasher: files, the .mcusim beside the sketch, the project window and file tabs."""

import json
import os
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from gui import schematic, theme
from gui.main_window import MainWindow
from gui.projects import ProjectPicker, open_project
from gui.sketch_project import Sketch, SketchFolder, belongs
from main.core import config
from main.core.simulator_link import find_simulator, saved_by_simulator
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
    for name in ("a.ino", "a.h", "src/h/a.h", "src/S/a.S", "src/deep/er/a.cpp", "data/a.html", "a.md", "a.txt", "a b.cpp"):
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


def check_flasher_link(app, root: Path) -> None:
    """MCU Flasher and the simulator on one sketch: each sees what the other saves, and opens the other."""
    project = make(root)
    main = project / "OTA_TEST.ino"
    window = MainWindow(project=open_project(project))
    window.show()
    files = window.sketch_panel.files
    text = lambda: window.sketch_panel.current_sketch().text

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

        cache = project / ".mcu_flasher_build_cache"
        cache.mkdir()
        window._request_run(())
        assert main.read_text().endswith("// typed here\n"), "What runs is saved first, so MCU Flasher flashes the same"
        assert saved_by_simulator(project, "OTA_TEST.ino", main.read_text())
        assert not saved_by_simulator(project, "OTA_TEST.ino", main.read_text() + "// an assistant's line\n")
        window._folder.delete("README.md")
        assert saved_by_simulator(project, "README.md", None) and not saved_by_simulator(project, "OTA_TEST.ino", None)

        # A cloud pull in MCU Flasher replaces the circuit.
        assert window._choose_save_project()
        data = json.loads((project / "OTA_TEST.mcusim").read_text())
        assert not window.scene.part_items
        scene, sketches, *_ = open_project(project)
        scene.add_part(create_part("led", "LED1"))
        schematic.save(project / "OTA_TEST.mcusim", schematic.link(schematic.snapshot(scene, {MCU: Sketch(MAIN)}), MCU))
        assert json.loads((project / "OTA_TEST.mcusim").read_text()) != data
        until(lambda: "LED1" in window.scene.part_items)

        assert find_simulator(project) and not find_simulator(root)
        started = []
        with patch("main.core.simulator_link.subprocess.Popen", lambda command, **_options: started.append(command)):
            window._flash_btn.click()
            assert started[0][-2:] == ["--project", str(project)], started
            assert config._load_raw_config(fresh=True)["shared"]["project_board_map"][str(project)] == "Arduino UNO"
            with patch.object(config, "find_project_window", return_value={"hwnd": 1, "pid": 2}), \
                    patch.object(config, "focus_project_window", return_value=True) as focus:
                window._flash_btn.click()
            focus.assert_called_once_with(1, 2)
            assert len(started) == 1, "An open MCU Flasher window comes to the front instead of a second one"
        assert ProjectPicker().load(project)["error"].startswith("This sketch is already open")
    finally:
        close(window)
    assert not find_simulator(project)


def check_old_files(app, root: Path) -> None:
    """A .mcusim from before the simulator worked in sketch folders still opens, and nothing of it is lost."""
    project = make(root, "Older")
    scene, _sketch, *_ = open_project(project)
    led = "LED1"
    scene.add_part(create_part("led", led))
    old = project / "Older.mcusim"
    schematic.save(old, schematic.snapshot(scene, Sketch("// the copy inside the file\n", "Older.ino")))
    before = old.read_bytes()
    assert json.loads(before)["version"] == 2
    window = MainWindow(project=open_project(old))
    try:
        assert window.sketch_panel.current_sketch().text == MAIN and led in window.scene.part_items
        data = json.loads(old.read_text())
        assert data["version"] == 4 and data["sketches"] == {MCU: {"folder": True}}
        kept = [path for path in project.rglob("*.mcusim*") if path != old and path.read_bytes() == before]
        assert len(kept) == 1, "The old file, with the sketch it held, is kept in bak"
    finally:
        close(window)
    alone = root / "Alone.mcusim"
    alone.write_bytes(before)
    _scene, sketch, path, label = open_project(alone)
    assert sketch.text.startswith("// the copy") and path == alone and label == "Alone"
    moved = root / "Moved.mcusim"
    moved.write_bytes(old.read_bytes())
    refuses(lambda: open_project(moved), "belongs to Moved.ino")
    future = json.loads(old.read_text())
    future["version"] = 5
    moved.write_text(json.dumps(future))
    refuses(lambda: open_project(moved), "not a supported")


def close(window) -> None:
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
        window.close()


def check_picker(app, root: Path) -> None:
    project = make(root, "Picked")
    python = root / "Python"
    python.mkdir()
    (python / "main.py").write_text("print(1)\n")
    plain_c = root / "PlainC"
    plain_c.mkdir()
    (plain_c / "PlainC.c").write_text("int main(void) { while (1) {} }\n")

    picker = ProjectPicker()
    picker.show()
    app.processEvents()
    shown = [picker._tabs.tabText(i) for i in range(picker._tabs.count())]
    assert shown == ["Existing", "New", "Recent"], shown
    assert picker._language_combo.count() == 1 and "BETA" in picker._title_lbl.text()
    for folder in (python, plain_c):
        picker._open_path_edit.setText(str(folder))
        picker._open_existing()
        assert picker.project is None and "Standard Arduino C++" in picker._existing_status.text(), folder
        assert not list(folder.glob("*.mcusim")), "A project that is refused gets no simulator file"
    picker._open_path_edit.setText(str(project / "Picked.ino"))
    picker._open_existing()
    assert picker.result() and picker.project[2] == project / "Picked.mcusim" and picker.opened_existing
    assert not (project / "Picked.mcusim").exists(), "Choosing a sketch writes nothing yet"

    window = MainWindow(project=picker.project)
    try:
        assert (project / "Picked.mcusim").is_file() and not window._unsaved()
    finally:
        close(window)
    picker = ProjectPicker(confirm=lambda: False)
    picker._open_path_edit.setText(str(project))
    picker._open_existing()
    assert picker.project is None, "Cancel keeps the open project"
    assert any(str(project) in str(entry) for entry in picker._backend.get_recent_projects())
    picker.deleteLater()

    picker = ProjectPicker()
    picker._new_name_edit.setText("Made Here")
    picker._new_parent_edit.setText(str(root))
    picker._create_project()
    (made,) = root.glob("Made*")
    assert picker.project and (made / f"{made.name}.ino").is_file() and not picker.opened_existing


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
    window = MainWindow(project=open_project(project))
    window.show()
    app.processEvents()
    try:
        files = window.sketch_panel.files
        names = lambda: [files.bar.tabData(i) for i in range(files.bar.count())]
        assert names()[0] == "Tabs.ino" and set(names()) == {"Tabs.ino", "README.md", "src/h/Pins.h", "data/index.html"}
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
        assert window._save_schematic(window._schematic_path)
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

        # The folder's sketch stays with the project when its board is deleted, and goes to the next one.
        window._delete_part(MCU)
        assert window._open_folder_sketch().text == MAIN
        window._add_part("board:uno")
        assert window._programs[window._folder_board].sketch.current_sketch().text == MAIN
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
        window._new_project()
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
        for check in (check_folder, check_flasher_link, check_old_files, check_picker, check_closing_during_scan, check_tabs, check_resources):
            root = folder / check.__name__
            root.mkdir()
            check(root) if check is check_folder else check(app, root)
            print(check.__name__.removeprefix("check_"), "passed")
