"""Open, create and save simulator projects: MCU Flasher's own project window over its own sketch folders."""

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFileDialog, QListWidget

from gui import schematic, theme
from gui.circuit_canvas import CircuitScene
from gui.sketch_project import Sketch, SketchFolder
from gui.uno_sketch import BLINK, EMPTY_SKETCH
from main.core.sketch_project import ARDUINO, inspect_sketch_root
from main.qt import project_dialog
from sim.esp32 import ESP_BOARDS
from sim.pinhub import MCU

SIMULATOR_FILE = ".mcusim"
ONLY_ARDUINO = ("{} sketch. For now the Simulator opens Standard Arduino C++ sketches only: "
                "a folder with a main .ino of the same name.")

# This window's own setup prepares the Arduino tools, whatever MCU Flasher was set up for.
project_dialog.arduino_ready = lambda: True


def new_project(*, board_key="uno"):
    sketch = Sketch(BLINK) if board_key == "uno" else Sketch(EMPTY_SKETCH, "Sketch.ino")
    return CircuitScene(board_key=board_key), sketch, None, "Ghost Sketch"


def _alone(path: Path) -> bool:
    """A simulator file that holds its own sketch, not one beside the sketch folder it belongs to."""
    return (path.suffix.lower() == SIMULATOR_FILE and path.is_file()
            and not (path.stem == path.parent.name and path.with_suffix(".ino").is_file()))


def open_project(path: Path):
    """Read a sketch folder with the .mcusim beside its main sketch, or a .mcusim that holds its own sketch.

    Nothing is written here. A folder without a linked .mcusim gets one when its window opens."""
    if _alone(path):
        scene, sketches = schematic.load(path)
        if isinstance(sketches, dict) and None in sketches.values():
            raise ValueError(f"This circuit belongs to {path.stem}.ino. Open it from that sketch's folder, "
                             f"which must be named {path.stem}.")
        return scene, sketches, path, path.stem
    folder = SketchFolder.open(path)
    sketch = folder.sketch()
    folder.mark_circuit()
    if not folder.circuit.is_file():
        scene = CircuitScene(board_key=_remembered_board(folder.root))
        return scene, {scene.board.uid: None}, folder.circuit, folder.root.name, folder
    data = schematic.read(folder.circuit)
    scene, sketches = schematic.restore(data)
    folder.linked = data["version"] == schematic.PROJECT_VERSION
    if isinstance(sketches, Sketch):
        sketches = {MCU: sketches}
    if not folder.linked and sketches:  # from before the simulator worked in sketch folders
        own = next((uid for uid, other in sketches.items() if other.text == sketch.text), next(iter(sketches)))
        sketches[own] = None
    return scene, sketches, folder.circuit, folder.root.name, folder


def _remembered_board(root: Path) -> str:
    """The board MCU Flasher has selected for this sketch, where the simulator has it."""
    from main.core.config import _load_raw_config

    try:
        boards = _load_raw_config().get("shared", {}).get("project_board_map", {})
        name = str(boards.get(str(root.resolve()), "")).lower()
    except (OSError, ValueError, AttributeError):
        name = ""
    for key in sorted({board.machine for board in ESP_BOARDS.values()}, key=len, reverse=True):
        if name.startswith(key) and not name[len(key):len(key) + 1].isalnum():
            return key
    return "uno"


def file_dialog(parent, title, filters):
    dialog = QFileDialog(parent, title, str(Path.home()))
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setNameFilters(filters)
    return dialog


def open_file_dialog(dialog, owner, selected):
    dialog.fileSelected.connect(lambda path: QTimer.singleShot(0, owner, lambda: selected(Path(path))))
    dialog.open()


def default_parent(folder: SketchFolder | None = None) -> str:
    if folder is not None:
        return str(folder.root.parent)
    documents = Path.home() / "Documents"
    return str(next((place for place in (documents / "Arduino", documents) if place.is_dir()), Path.home()))


class _Sketches:
    """What the project window asks of MCU Flasher's workspace, answered for the simulator."""

    is_busy = is_micropython = is_ghost_sketch = False
    active_operation = _current_op_phase = sketch_dir_path = ai_watcher = None
    active_file_path = ""

    def __init__(self, picker, folder):
        self.picker, self.folder = picker, folder
        self.modified_files = {}

    def get_recent_projects(self):
        from main.core.config import load_recent_projects
        return load_recent_projects()

    def clear_recent_projects(self):
        from main.web_bridge import MCUWebBackendAPI
        return MCUWebBackendAPI.clear_recent_projects(self)

    def get_default_project_parent(self) -> str:
        return default_parent(self.folder)

    def validate_existing_project_folder(self, folder) -> dict:
        folder = Path(folder)
        result = inspect_sketch_root(folder.parent if folder.is_file() else folder)
        kind = ("a MicroPython" if result.get("language") not in (None, ARDUINO) else
                {".c": "an Arduino C", ".S": "a PLC"}.get(Path(result.get("source") or "").suffix))
        return {"success": False, "error": "This is " + ONLY_ARDUINO.format(kind)} if kind else result

    def rename_arduino_sketch_folder(self, folder, name):
        from main.web_bridge import MCUWebBackendAPI
        return MCUWebBackendAPI.rename_arduino_sketch_folder(self, folder, name)

    def rename_sketch_project(self, folder, name):
        from main.web_bridge import MCUWebBackendAPI
        if self.folder is not None and self.folder.root == Path(folder).resolve():
            return {"success": False, "error": "This sketch is open here. Open another project before renaming it."}
        return MCUWebBackendAPI.rename_sketch_project(self, folder, name)

    def create_project(self, parent_dir, name, open_in_new_window=False, **options) -> dict:
        from main.core.project_scaffold import create_project_scaffold
        if not self.picker._confirm():
            return {"success": False, "error": "Your open project stays open."}
        try:
            created = create_project_scaffold(parent_dir, name, **options)
        except FileExistsError:
            return {"success": False, "error": "That project folder already exists. Open it as an existing project."}
        return self.picker.load(created, confirmed=True)

    def open_project(self, path, active_file=None) -> dict:
        return self.picker.load(Path(path))


class _NoCloud:
    """The Cloud page belongs to MCU Flasher's own window."""

    _busy = _waiting_for_save = False

    def apply_theme(self, _mode):
        pass

    def dispose(self):
        pass


class ProjectPicker(project_dialog.ProjectDialog):
    """MCU Flasher's project window. ``project`` holds what was chosen."""

    def __init__(self, parent=None, *, confirm=lambda: True, save=None, board_key="uno", folder=None):
        self.project = None
        self.opened_existing = False
        self._confirm, self._save_open, self._board_key, self._folder = confirm, save, board_key, folder
        super().__init__(_Sketches(self, folder), "", parent)
        self.setWindowTitle("MCU Simulator — Select Project")
        self.setWindowIcon(theme.sim_icon())

    def _setup_ui(self):
        super()._setup_ui()
        self._title_lbl.setText("MCU Simulator <span style='font-size: 11px'>BETA</span>")
        self._title_lbl.setAccessibleName("MCU Simulator, beta")
        self._sub_lbl.setText("Open a Standard Arduino C++ sketch to build a circuit around it, or start a new one.")
        self._brand_mark.setAccessibleName("MCU Simulator icon")
        self._folder_info.hide()
        if self._save_open is not None:
            footer = self.layout().itemAt(self.layout().count() - 1).layout()
            footer.addWidget(self._action("Save Project", "secondary", self._save_project, self))
        self._btn_ghost_sketch.setToolTip("Start an Arduino C++ sketch without a folder. Choose one when you save it.")

    def _apply_dialog_theme(self, theme_mode=None):
        super()._apply_dialog_theme(theme_mode or theme.Theme.active_theme)
        self._brand_mark.setPixmap(theme.sim_icon().pixmap(42, 42))

    def _setup_existing_tab(self):
        super()._setup_existing_tab()
        self._existing_content_layout.itemAt(0).widget().setText(
            "Choose the main .ino file, its project folder, or a simulator (.mcusim) file.")

    def _setup_new_tab(self):
        super()._setup_new_tab()
        types = self._language_combo
        for index in reversed(range(types.count())):
            if types.itemData(index) != ARDUINO:
                types.removeItem(index)
        types.setCurrentIndex(0)
        types.setToolTip("A .ino with setup() and loop(). For now the Simulator runs Arduino C++ sketches only.")

    def _setup_open_projects_tab(self):  # MCU Flasher's windows, which this one cannot switch to
        self._open_projects_list = QListWidget(self)
        self._open_projects_list.setItemDelegate(project_dialog.SketchRowDelegate(self._open_projects_list))
        self._open_projects_list.hide()
        self._open_tags_revision = 0

    def _setup_cloud_tab(self):
        self._cloud_panel = _NoCloud()

    def _update_existing_preview(self, text):
        super()._update_existing_preview(text)
        path = Path(text.strip()).expanduser()
        if text.strip() and _alone(path):
            self._existing_preview_timer.stop()
            self._existing_preview_pending = None
            self._existing_preview_lbl.setText("A simulator project that holds its own sketch.")

    def _browse_folder(self):
        selected, _ = QFileDialog.getOpenFileName(
            self, "Select a sketch or simulator file", self._recent_start_dir(),
            "Sketches and simulator files (*.ino *.mcusim);;All Files (*.*)")
        if selected:
            self._open_path_edit.setText(selected)

    def _open_existing(self):
        path = Path(self._open_path_edit.text().strip()).expanduser()
        if not _alone(path):
            super()._open_existing()
        elif not (result := self.load(path))["success"]:
            self.show_open_problem(result["error"])
        else:
            self.accept()

    def _create_ghost_sketch(self):
        if self._confirm():
            self.project = new_project(board_key=self._board_key)
            self.accept()

    def load(self, path: Path, *, confirmed=False) -> dict:
        try:
            project = open_project(path)
        except (OSError, ValueError, RecursionError) as exc:
            return {"success": False, "error": str(exc)}
        folder = project[4] if len(project) > 4 else None
        if folder is not None and (self._folder is None or self._folder.root != folder.root):
            from main.core.simulator_link import find_simulator
            if find_simulator(folder.root, show=True):
                return {"success": False, "error": "This sketch is already open in another Simulator window."}
        if not confirmed and not self._confirm():
            return {"success": False, "error": "Your open project stays open."}
        self.project = project
        self.opened_existing = not confirmed
        if folder is not None:
            from main.core.config import add_recent_project
            add_recent_project(str(folder.root))
        return {"success": True}

    def _save_project(self):
        action, parent = self._save_open, self.parentWidget()
        self.reject()
        QTimer.singleShot(0, parent, action)
