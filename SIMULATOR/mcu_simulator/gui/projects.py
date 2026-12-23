"""Open, create and save simulator projects: MCU Flasher's own project window over its own sketch folders."""

from functools import cache
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QListWidgetItem

from gui import schematic, theme
from gui.circuit_canvas import CircuitScene
from gui.sketch_project import ENTRY_EXTENSIONS, Sketch, SketchFolder, belongs
from gui.uno_sketch import BLINK, EMPTY_SKETCH
from main.core import config
from main.core.cloud_sketch_service import CloudSketchService, read_project_link
from main.core.ghost_sketch import sketch_name_problem
from main.core.simulator_link import find_simulator
from main.core.sketch_project import ARDUINO, inspect_sketch_root
from main.qt import project_dialog
from main.qt.cloud_sketch_panel import CloudSketchPanel
from main.qt.signals import signals
from sim.esp32 import ESP_BOARDS
from sim.pinhub import MCU

SIMULATOR_FILE = ".mcusim"
ONLY_ARDUINO = "This is {} sketch. The Simulator opens Standard Arduino C++ sketches only."

# This window's own setup prepares the Arduino tools, whatever MCU Flasher was set up for.
project_dialog.arduino_ready = lambda: True


def new_project(*, board_key="uno"):
    sketch = Sketch(BLINK) if board_key == "uno" else Sketch(EMPTY_SKETCH, "Sketch.ino")
    return CircuitScene(board_key=board_key), sketch, None, "Ghost Sketch"


def _alone(path: Path) -> bool:
    """A simulator file that holds its own sketch, not one beside the sketch folder it belongs to."""
    return (path.suffix.lower() == SIMULATOR_FILE and path.is_file()
            and not (path.stem == path.parent.name
                     and any(path.with_suffix(suffix).is_file() for suffix in ENTRY_EXTENSIONS)))


def _source_folder(path: Path) -> Path:
    """Recognize a selected companion file under src or data as part of its sketch."""
    for folder in path.parents:
        if belongs(path.relative_to(folder).as_posix()) and (folder / f"{folder.name}.ino").is_file():
            return folder
    return path.parent


def _local_project_windows():
    from gui.main_window import MainWindow

    return [window for window in QApplication.topLevelWidgets()
            if isinstance(window, MainWindow) and window.isVisible() and window._project_open]


def _project_path(window):
    return window._folder.root if window._folder is not None else window._schematic_path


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
    try:
        boards = config._load_raw_config().get("shared", {}).get("project_board_map", {})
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

    get_recent_projects = staticmethod(config.load_recent_projects)

    def __init__(self, picker, window):
        self.picker, self.window = picker, window

    @property
    def sketch_dir_path(self) -> Path | None:
        return self.window._folder.root if self.window is not None and self.window._folder is not None else None

    @property
    def is_busy(self) -> bool:
        return self.window is not None and self.window._project_action_busy()

    @property
    def cloud_sketch_service(self):
        return cloud_service()

    def clear_recent_projects(self):
        from main.web_bridge import MCUWebBackendAPI
        return MCUWebBackendAPI.clear_recent_projects(self)

    def get_default_project_parent(self) -> str:
        return default_parent(self.window._folder if self.window is not None else None)

    def validate_existing_project_folder(self, folder) -> dict:
        folder = Path(folder)
        result = inspect_sketch_root(folder.parent if folder.is_file() else folder)
        kind = ("a MicroPython" if result.get("language") not in (None, ARDUINO) or folder.suffix.lower() == ".py" else
                {".c": "an Arduino C", ".S": "a PLC"}.get(Path(result.get("source") or "").suffix))
        return {"success": False, "error": ONLY_ARDUINO.format(kind)} if kind else result

    def rename_arduino_sketch_folder(self, folder, name):
        from main.web_bridge import MCUWebBackendAPI
        if find_simulator(Path(folder)):
            raise ValueError("Close the sketch in MCU Simulator before renaming its folder.")
        return MCUWebBackendAPI.rename_arduino_sketch_folder(self, folder, name)

    def rename_sketch_project(self, folder, name):
        def rename():
            from main.web_bridge import MCUWebBackendAPI
            return MCUWebBackendAPI.rename_sketch_project(self, folder, name)

        current = self.sketch_dir_path
        if current != Path(folder).resolve():
            return rename()
        if name == current.name:
            return {"success": True, "path": str(current), "renamed": False}
        if problem := sketch_name_problem(name):
            return {"success": False, "error": problem}
        return self.window._rename_open_folder(name, rename)

    def create_project(self, parent_dir, name, open_in_new_window=False, **options) -> dict:
        from main.core.file_utils import ensure_hidden_read_first_md
        from main.core.project_scaffold import create_project_scaffold

        try:
            created = create_project_scaffold(parent_dir, name, **options)
        except FileExistsError:
            return {"success": False, "error": "That project folder already exists. Open it as an existing project."}
        ensure_hidden_read_first_md(created)
        return self.picker.load(created, new_window=open_in_new_window)

    def create_ghost_project(self, open_in_new_window=False) -> dict:
        return self.picker._choose(new_project(), open_in_new_window)

    def set_active_file(self, path: str) -> None:
        self.window._show_project_file(path)

    def open_project(self, path, active_file=None) -> dict:
        return self.picker.load(Path(path), active_file=active_file)

    def open_project_window(self, path: str) -> dict:
        selected = Path(path).resolve()
        if _alone(selected):
            return self.picker.load(selected, new_window=True)
        folder = _source_folder(selected) if selected.is_file() else selected
        validation = self.validate_existing_project_folder(str(folder))
        if not validation["success"]:
            return validation
        return self.picker.load(folder, active_file=str(selected), new_window=True)

    @staticmethod
    def emit(event, payload) -> None:
        if event == "notification":
            signals.notification.emit(payload)

    def refresh_cloud_project_link(self) -> None:
        root = self.sketch_dir_path
        if root is not None:
            signals.cloud_project_updated.emit({"path": str(root), "link": read_project_link(root)})


@cache
def cloud_service():
    return CloudSketchService()


class _ProjectCloudPanel(CloudSketchPanel):
    def _with_saved_project(self, root, callback):
        window = self._backend.window
        if window is not None and Path(root).resolve() == self._backend.sketch_dir_path:
            if not self._can_change_project() or self._busy or self._waiting_for_save:
                return
            window.sketch_panel.editor.sync()
            if window._unsaved() and not window._choose_save_project():
                return
        super()._with_saved_project(root, callback)


class ProjectPicker(project_dialog.ProjectDialog):
    """MCU Flasher's project window. ``project`` holds what was chosen."""

    def __init__(self, parent=None, *, save=None):
        self.project = None
        self._save_open = save
        super().__init__(_Sketches(self, parent), parent=parent,
                         open_in_new_window=parent is not None and parent._project_open)
        self.setWindowTitle("MCU Simulator — Select Project")
        self.setWindowIcon(theme.sim_icon())

    def _setup_ui(self):
        super()._setup_ui()
        self._title_lbl.setText("MCU Simulator <span style='font-size: 11px'>BETA</span>")
        self._title_lbl.setAccessibleName("MCU Simulator, beta")
        self._brand_mark.setAccessibleName("MCU Simulator icon")
        self._folder_info.hide()
        if self._save_open is not None:
            footer = self.layout().itemAt(self.layout().count() - 1).layout()
            save = self._action("Save Project", "secondary", self._save_project, self)
            save.setAutoDefault(False)
            footer.addWidget(save)
        self._btn_ghost_sketch.setToolTip("Start an Arduino C++ sketch without a folder. Choose one when you save it.")

    def _apply_dialog_theme(self, theme_mode=None):
        super()._apply_dialog_theme(theme_mode or theme.Theme.active_theme)
        self._brand_mark.setPixmap(theme.sim_icon().pixmap(42, 42))

    def _setup_existing_tab(self):
        super()._setup_existing_tab()
        self._existing_content_layout.itemAt(0).widget().setText(
            "Choose a sketch file, its project folder, or a simulator (.mcusim) file.")

    def _setup_new_tab(self):
        super()._setup_new_tab()
        types = self._language_combo
        for index in reversed(range(types.count())):
            if types.itemData(index) != ARDUINO:
                types.removeItem(index)
        types.setCurrentIndex(0)
        types.setToolTip("A .ino with setup() and loop(). For now the Simulator runs Arduino C++ sketches only.")

    def _choose_ghost_language(self):
        return ARDUINO

    def _setup_cloud_tab(self):
        self._cloud_panel = _ProjectCloudPanel(self._backend, self._tabs)
        self._tabs.addTab(self._cloud_panel, "Cloud")
        self._cloud_panel.cloud_opened.connect(self._cloud_opened)
        if self._backend.window is not None:
            self._cloud_panel.project_pulled.connect(lambda _path: self._backend.window._check_folder())
        signals.notification.connect(self._cloud_notice)

    def _cloud_notice(self, payload):
        if self._tabs.currentWidget() is self._cloud_panel:
            self._cloud_panel._status.setText(payload["message"])
        elif self.isVisible():
            self._recent_preview_lbl.setText(payload["message"])

    def _cloud_opened(self, path):
        if self._backend.window is None and self.project is not None:
            self._accept_selected_project(Path(path))
        else:
            super()._cloud_opened(path)

    def _is_busy(self):
        panel = getattr(self, "_cloud_panel", None)
        return super()._is_busy() or bool(panel and (panel._busy or panel._waiting_for_save))

    def _prepare_current_window_switch(self, target, callback, on_wait=None):
        window = self._backend.window
        same = Path(target).resolve() in (self._backend.sketch_dir_path, window._schematic_path)
        ready = same or window._confirm_project_change()
        callback(ready, "", not ready)

    def _update_existing_preview(self, text):
        super()._update_existing_preview(text)
        path = Path(text.strip()).expanduser()
        if _alone(path):
            self._existing_preview_timer.stop()
            self._existing_preview_pending = None
            self._existing_preview_lbl.setText("A simulator project that holds its own sketch.")
        elif path.is_file():
            self._existing_preview_pending = self._existing_preview_revision, str(_source_folder(path.absolute()))

    def _browse_folder(self):
        selected, _ = QFileDialog.getOpenFileName(
            self, "Select a sketch file", self._recent_start_dir(),
            "Project Files & Sketches (*.ino *.mcusim *.cpp *.c *.h *.hpp *.txt);;Arduino Sketches (*.ino);;"
            "Simulator Projects (*.mcusim);;C/C++ Source & Headers (*.cpp *.h *.hpp);;Text Files (*.txt);;All Files (*.*)")
        if selected:
            self._open_path_edit.setText(selected)

    def _open_validated_project(self, folder, status, active_file=None):
        if active_file:
            path = Path(active_file)
            if _alone(path):
                self._dispatch_project_action(str(path), path.stem, lambda new: self.load(path, new_window=new),
                                              lambda: self._accept_selected_project(path), status)
                return
            folder = _source_folder(path)
        super()._open_validated_project(folder, status, active_file)

    def _setup_open_projects_tab(self):
        super()._setup_open_projects_tab()
        self._open_projects_list.currentItemChanged.connect(self._enable_open_folder)
        self._enable_open_folder(self._open_projects_list.currentItem())

    def _enable_open_folder(self, item):
        self._open_folder_btn.setEnabled(bool(item and item.data(Qt.ItemDataRole.UserRole)["folder"]))

    def _load_open_projects(self):
        """Every open simulator project: this program's windows, then the recent sketches another one has open."""
        rows, roots = [], set()
        for window in _local_project_windows():
            roots.add(root := _project_path(window))
            folder = root if window._folder is not None else root and root.parent
            rows.append((window is not self._backend.window, str(folder or ""), window._project_label, window))
        for path in self._backend.get_recent_projects():
            if Path(path) not in roots and find_simulator(Path(path)):
                rows.append((True, path, Path(path).name, None))
        self._open_projects_list.clear()
        for other, folder, name, window in sorted(rows, key=lambda row: (row[0], row[1].casefold())):
            item = QListWidgetItem(f"{name}{'' if other else ' (this window)'}\n{folder}", self._open_projects_list)
            item.setToolTip(folder)
            item.setData(Qt.ItemDataRole.UserRole, {"folder": folder, "window": window})
        self._focus_project_btn.setEnabled(bool(rows))
        self._open_projects_list.setCurrentRow(0)
        self._open_projects_status.setText("" if rows else "No sketch windows are open yet.")

    def _focus_open_project(self, item=None):
        if self._is_busy():
            return
        item = item if isinstance(item, QListWidgetItem) else self._open_projects_list.currentItem()
        if item is None:
            return
        project = item.data(Qt.ItemDataRole.UserRole)
        window = project.get("window")
        if window in QApplication.topLevelWidgets() and window.isVisible():
            self.reject()
            self._show_window(window)
        elif window is None and project["folder"] and find_simulator(Path(project["folder"]), show=True):
            self.reject()
        else:
            self._load_open_projects()
            self._open_projects_status.setText("That project window has closed.")

    @staticmethod
    def _show_window(window):
        if window.isMinimized():
            window.showNormal()
        window.raise_()
        window.activateWindow()

    def load(self, path: Path, *, active_file=None, new_window=False) -> dict:
        window = self._backend.window
        try:
            path = path.resolve()
            if window is not None and path in (self._backend.sketch_dir_path, window._schematic_path):
                if active_file:
                    window._show_project_file(active_file)
                if new_window:
                    QTimer.singleShot(0, window, lambda: self._show_window(window))
                return {"success": True}
            project = open_project(path)
        except (OSError, ValueError, RecursionError) as exc:
            return {"success": False, "error": str(exc)}
        folder = project[4] if len(project) > 4 else None
        identity = folder.root if folder is not None else project[2]
        owner = next((owner for owner in _local_project_windows() if _project_path(owner) == identity), None)
        if owner is not None or (folder is not None and find_simulator(folder.root, show=True)):
            if owner is not None:
                QTimer.singleShot(0, owner, lambda: self._show_window(owner))
            elif new_window:
                QTimer.singleShot(0, lambda: find_simulator(folder.root, show=True))
            if new_window:
                return {"success": True}
            return {"success": False, "error": "This sketch is already open in another Simulator window.",
                    "already_open": True}
        if folder is not None:
            config.add_recent_project(str(folder.root))
            if active_file:
                project = (*project, active_file)
        return self._choose(project, new_window)

    def _choose(self, project, new_window):
        if new_window and self._backend.window is not None:
            self._backend.window.open_project_window(project)
        else:
            self.project = project
        return {"success": True}

    def _save_project(self):
        if self._is_busy():
            return
        action, parent = self._save_open, self.parentWidget()
        self.reject()
        QTimer.singleShot(0, parent, action)
