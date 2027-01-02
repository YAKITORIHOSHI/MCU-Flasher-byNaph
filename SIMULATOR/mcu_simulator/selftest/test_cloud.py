"""A project goes to the Cloud and comes back on another computer: every part, wire and joint stands where it was.

Two computers share a stand-in Cloud that only lives in this program. Nothing reaches the internet or a real account."""

import importlib.util
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QPointF, QSettings, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from gui import board_sketches, schematic, theme
from gui.circuit_canvas import TracePoint
from gui.main_window import MainWindow
from gui.projects import ProjectPicker, SaveProject, new_project, open_project
from main.core import config
from main.core.cloud_sketch_service import CloudSketchService, read_project_link
from sim.parts import create_part
from sim.pinhub import MCU


def _stand_in(name="verify_cloud_sketch_service"):
    """The Cloud of MCU Flasher's own checks."""
    place = Path(theme._PROJECT_ROOT) / "direct" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, place)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Computer:
    """One computer of the same person, with its own Cloud folder."""

    def __init__(self, fixture, http, place: Path):
        self.place = place
        self.service = CloudSketchService(credential_store=fixture.MemoryStore(), transport=http, data_dir=place / "data",
                                          source_root_provider=lambda: place / "src")
        self.service.sign_in("user@example.com", "password")

    def upload(self, window) -> str:
        """Upload the open project, which gets the link to its copy, as the Cloud button does it."""
        sketch = self.service.upload_project(window._folder.root)["id"]
        self.pull(sketch, window)
        return sketch

    def push(self, sketch, root) -> None:
        self.service.push_project(root, sketch, read_project_link(root)["revision"])

    def pull(self, sketch, window, **options) -> None:
        self.service.pull_project(sketch, destination=window._folder.root, **options)
        window._check_folder()

    def open(self, sketch) -> MainWindow:
        return show(open_project(self.service.pull_project(sketch)))


def show(project) -> MainWindow:
    window = MainWindow(project=project)
    window.show()
    QApplication.processEvents()
    return window


def close(*windows) -> None:
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
        for window in windows:
            window.close()


def wait(ready) -> None:
    """Until the Cloud's thread is done, which looks at every program of this computer. QTest.qWait would hold it up."""
    loop, timer = QEventLoop(), QTimer(interval=20)
    timer.timeout.connect(lambda: ready() and loop.quit())
    timer.start()
    QTimer.singleShot(30000, loop, loop.quit)
    loop.exec()


def save_as(window, parent: Path, name: str) -> None:
    parent.mkdir(exist_ok=True)
    with patch.object(SaveProject, "ask", return_value=(str(parent), name)):
        assert window._choose_save_project()


def circuit(window) -> dict:
    """Everything that is on the map, and where its pins really are."""
    scene = window.scene
    pins = {(uid, pad.name): scene._terminal_point((uid, pad.name))
            for uid, item in (*scene.boards.items(), *scene.part_items.items()) for pad in item.pads()}
    return {**json.loads(json.dumps(schematic.circuit_snapshot(scene))), "pins": pins, "joined": sorted(map(str, scene._find_joints()))}


def same(first, second, what) -> None:
    first, second = (circuit(side) if isinstance(side, MainWindow) else side for side in (first, second))
    assert not (other := [name for name in first if first[name] != second[name]]), f"{what}: {', '.join(other)} changed"


def move(window, uid, x, y) -> None:
    window.scene.part_items[uid].moveBy(x, y)
    QTest.qWait(40)
    assert window._save_project()


def small(parent: Path, name="Robot") -> MainWindow:
    """A display, an LED and a resistor, with a wire that was led by hand and a joint on it."""
    window = show(new_project(board_key="uno"))
    scene = window.scene
    for kind, uid, x, y in (("lcd", "lcd", 700, 300), ("led", "led", 700, 750), ("resistor", "res", 900, 850)):
        add(window, kind, uid, x, y)
    scene.wire((MCU, "12"), ("lcd", "RS"))
    wire = scene.wire((MCU, "13"), ("led", "A"), waypoints=[(500, 650)])
    (ax, ay), (bx, by) = scene._routes[wire][1:3]
    scene._connect(("res", "2"), scene._snap_trace(TracePoint(wire, ((ax + bx) / 2, (ay + by) / 2))))
    QTest.qWait(40)
    assert scene._junctions and scene._manual_routes
    save_as(window, parent, name)
    return window


def add(window, kind, uid, x, y, **props) -> None:
    part = create_part(kind, uid, props)
    with window.engine_thread.lock:
        window.engine.add_part(part)
    window.scene.add_part(part, QPointF(x, y))


def check_round_trip(app, home, office, root) -> None:
    """Up, down on another computer, an edit there, and back into the window that is still open here."""
    here = small(root / "Documents")
    sketch = home.upload(here)
    there = office.open(sketch)
    same(here, there, "Another computer")
    move(there, "led", 100, 45)
    office.push(sketch, there._folder.root)
    before = circuit(here)
    home.pull(sketch, here)
    same(there, here, "An open window after a pull")
    home.pull(sketch, here, revision=1)
    same(before, here, "An older version")
    close(here, there)


def check_resized_parts(app, home, office, root) -> None:
    """A display that became larger, a battery case and a relay board, each turned or mirrored before and after that."""
    here = small(root / "Documents")
    scene = here.scene
    for number, (kind, props) in enumerate((("lcd", {"cols": "20", "rows": "4"}), ("lcd-i2c", {"cols": "20", "rows": "4"}),
                                            ("battery-aa", {"cells": 4}), ("battery-cr2032", {"chemistry": "CR2450"}),
                                            ("relay-board", {"channels": 9}), ("inductor", {"inductance": 1.0, "unit": "H"}))):
        for turn in range(3):
            uid = f"{kind}{turn}"
            add(here, kind, uid, 1500 + 900 * turn, 500 * number)
            item = scene.part_items[uid]
            scene._mirror_part(item) if turn == 2 else scene._rotate_part(item, 90 * turn)
            scene.wire((MCU, "GND"), (uid, item.pads()[0].name))
            here._set_properties(uid, props)
            scene.refresh_parts()
            QTest.qWait(20)
            scene._rotate_part(item, 90)
            QTest.qWait(20)
    assert here._save_project()
    there = office.open(home.upload(here))
    same(here, there, "Parts that took another size")
    close(here, there)


def check_large_circuit(app, home, office, root) -> None:
    """Three boards, four breadboards, 120 parts that are turned every way, and 450 wires with joints."""
    here = show(new_project(board_key="uno"))
    scene = here.scene
    here._add_part("board:esp32", QPointF(-900, 0))
    here._add_part("board:microbit", QPointF(-900, 900))
    scene.resting = True
    for number in range(4):
        add(here, "breadboard-full-split", f"bre{number}", 1000, 600 * number)
    board = list(scene.boards.values())
    for number in range(120):
        kind = ("resistor", "led", "ic-74hc00", "pot", "button", "capacitor-ceramic")[number % 6]
        add(here, kind, f"p{number}", 2300 + 150 * (number % 15), 180 * (number // 15))
        item = scene.part_items[f"p{number}"]
        scene._rotate_part(item, 90 * (number % 4))
        if number % 7 == 0:
            scene._mirror_part(item)
        if number % 3 == 0:  # into a breadboard
            strip = scene.part_items[f"bre{number % 4}"]
            hole = strip.pad_named(f"{'CF'[number % 2]}{4 + number // 3}")
            item.setPos(scene._onto_holes(item, item.pos() + strip.mapToScene(hole.pos) - item.mapToScene(item.pads()[0].pos)))
    ends = [(uid, pad.name) for uid, item in scene.part_items.items() if uid.startswith("p") for pad in item.pads()]
    pins = [(item.uid, pad.name) for item in board for pad in item.pads()]
    holes = [(f"bre{number % 4}", f"{'AJ'[number % 2]}{1 + number % 60}") for number in range(450)]
    for number in range(450):
        scene._insert_wire(ends[number * 7 % len(ends)], pins[number % len(pins)] if number % 3 else holes[number])
    scene.resting = False
    scene._route_wires()
    for wire in list(scene.wire_items)[::30]:
        (ax, ay), (bx, by) = scene._routes[wire][:2]
        scene._connect(pins[len(wire)], scene._snap_trace(TracePoint(wire, ((ax + bx) / 2, (ay + by) / 2))))
    scene.changed.emit()
    QTest.qWait(40)
    save_as(here, root / "Documents", "Large")
    there = office.open(home.upload(here))
    assert len(there.scene.wire_items) >= 450 and len(there.scene._find_joints()) > 40
    same(here, there, "A large circuit")
    print(f"  {len(there.scene.part_items)} parts, {len(there.scene.wire_items)} wires, {here._folder.circuit.stat().st_size // 1024} KiB, "
          f"{sum(map(len, scene._routes.values()))} bends")
    close(here, there)


def check_renamed_project(app, home, office, root) -> None:
    """Renamed on one computer while it is open on another: there stays one circuit, and the last save is what opens."""
    here = small(root / "Documents")
    sketch = home.upload(here)
    there = office.open(sketch)
    assert there.rename_project("Rover")["success"]
    move(there, "led", 100, 45)
    office.push(sketch, there._folder.root)
    home.service.pull_project(sketch, destination=here._folder.root)
    assert here._folder.changed()
    here.autosave._next = 0
    here.scene.part_items["res"].moveBy(0, 45)
    here.autosave.look()  # it comes round before the window has looked at the folder
    here.autosave.finish()
    circuits = lambda window: sorted(place.name for place in window._folder.root.glob("*.mcusim"))
    assert circuits(here) == ["Rover.mcusim"], "A save never brings the old name back"
    with patch.object(here, "_ask_version", return_value=True) as asked:
        here._check_folder()
    assert asked.called
    same(there, here, "An open window after the project was renamed elsewhere")
    move(here, "res", 0, 90)
    assert circuits(here) == ["Rover.mcusim"] and not here._folder.changed()
    home.push(sketch, here._folder.root)
    office.pull(sketch, there)
    same(here, there, "Back on the computer that renamed it")
    again = show(open_project(there._folder.root))
    same(here, again, "Opened again")
    close(here, there, again)

    # An earlier version left the old circuit beside the new one. The person hears of it and can open either.
    folder = here._folder.root
    (folder / f"{folder.name}.mcusim").write_bytes((folder / "Rover.mcusim").read_bytes())
    project = open_project(folder)
    assert project.folder.circuit.name == "Robot.mcusim" and "Rover.mcusim" in project.note
    assert open_project(folder / "Rover.mcusim").folder.circuit.name == "Rover.mcusim"


def check_copy_in_documents(app, home, office, root) -> None:
    """A project that was uploaded from Documents and changed since then is this computer's copy. The Cloud tab asks which one
    to open. It used to download a second copy, as the project was at the last push."""
    here = small(root / "Documents")
    sketch = home.upload(here)
    move(here, "led", 100, 45)
    folder = here._folder.root
    close(here)
    with patch("gui.projects.cloud_service", return_value=home.service):
        picker = ProjectPicker()
        panel = picker._cloud_panel
        picker._tabs.setCurrentWidget(panel)
        picker.show()
        wait(panel._sketches.count)
        panel._sketches.setCurrentRow(0)
        asked = []
        with patch.object(panel, "_resolve_local_copy", asked.append):
            panel._open_btn.click()
            wait(lambda: asked)
        assert asked and (asked[0]["root"], asked[0]["sketch_id"], asked[0]["edited"]) == (str(folder), sketch, True), (asked, panel._status.text())
        assert not list((home.place / "src").rglob("*.mcusim"))
        picker.reject()
        picker.deleteLater()


def check_sketch_with_circuit(app, home, office, root) -> None:
    """One board's sketch takes the circuit along. When that is another one the next time, the older project does not hide it."""
    here = small(root / "Documents")
    here._select_board(MCU)
    here.put_circuit_beside_sketch()
    folder = here.sketch_panel.files.folder.root
    sketch = home.service.upload_project(folder)["id"]
    home.service.pull_project(sketch, destination=folder)
    there = office.open(sketch)
    same(here, there, "A sketch with its circuit")
    save_as(there, root / "Office", "Mine")
    mine = circuit(there)
    close(there)
    copy = office.service.linked_folder(sketch)
    assert open_project(copy).folder.root == root / "Office" / "Mine", "The project that has the sketch already opens"

    move(here, "led", 100, 45)
    here.put_circuit_beside_sketch()
    home.push(sketch, folder)
    office.service.pull_project(sketch, destination=copy)
    project = open_project(copy)
    assert project.folder is None and "Mine" in project.note
    with patch.object(QMessageBox, "information"):
        there = show(project)
    same(here, there, "The newer circuit of a sketch")
    kept = show(open_project(root / "Office" / "Mine"))
    same(mine, kept, "The project from before")
    close(here, there, kept)


def check_shared_ids(app, home, office, root) -> None:
    """Someone else enters the ID of a project, or of a sketch for a board, and gets a copy of their own that opens."""
    from main.core import shared_sketches
    from main.qt.shared_sketch import SharedSketchDialog
    fixture = _stand_in("verify_shared_sketches")
    cloud, services = fixture.MemoryDatabase(), {}
    for name in ("owner", "friend"):
        services[name] = CloudSketchService(credential_store=fixture.MemoryStore(), transport=cloud, data_dir=root / name / "data",
                                            source_root_provider=lambda name=name: root / name / "src")
        services[name].create_account(f"{name}@example.com", "fixture-password")
    owner, friend = services.values()
    here = small(root / "Documents")
    project = owner.shared.create(owner.upload_project(here._folder.root)["id"], 1)["id"]
    sketch = owner.shared.create(owner.upload_project(here.sketch_panel.files.folder.root)["id"], shared_sketches.PERMANENT)["id"]
    assert project.startswith("mc-flshr-simul-") and sketch.startswith("mc-flshr-sktch-"), (project, sketch)

    def opened(share_id):
        def enter(dialog):
            dialog.show()
            dialog._id.setText(share_id)
            wait(lambda: dialog._found is not None)
            dialog._open.click()
            wait(lambda: dialog.folder is not None)
        with patch("gui.projects.cloud_service", return_value=friend), patch.object(SharedSketchDialog, "exec", enter):
            picker = ProjectPicker()
            picker.show()
            wait(lambda: not picker._is_busy())
            picker._btn_shared_sketch.click()
            assert picker.project is not None, picker._existing_status.text()
            picker.deleteLater()
        return picker.project

    shared = root / "friend" / "src" / "SHARED"
    there = show(opened(project))
    same(here, there, "A shared project")
    assert there._folder.circuit == shared / "Robot" / "Robot.mcusim" and read_project_link(there._folder.root) is None
    mine = opened(sketch)
    assert mine.folder is None and mine.label == here.sketch_panel.files.folder.root.name, "A shared sketch opens as a new project"
    assert (shared / mine.label).is_dir()
    close(here, there)


CHECKS = (check_round_trip, check_resized_parts, check_large_circuit, check_renamed_project, check_copy_in_documents,
          check_sketch_with_circuit, check_shared_ids)

if __name__ == "__main__":
    fixture = _stand_in()
    with TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        home = Path(temporary).resolve()
        config.LOCAL_GUI_CONFIG = config.GUI_CONFIG_FILE = home / "gui_config.json"  # not the owner's recents
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(home))
        keys = fixture.isolate_secret_keys(home)
        app = QApplication([])
        theme.apply_application_theme(app)
        for check in CHECKS:
            if sys.argv[1:] and check.__name__.removeprefix("check_") not in sys.argv[1:]:
                continue
            place = home / check.__name__
            place.mkdir()
            http = fixture.MemoryHTTP()
            board_sketches.set_recent_projects(())
            check(app, *(Computer(fixture, http, place / name) for name in ("home", "office")), place)
            app.processEvents()
            print(f"{check.__name__} passed")
        keys.close()
    print("Projects come back from the Cloud as they were")
