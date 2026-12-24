"""Open, create and save simulator projects: MCU Flasher's own project window over its own sketch folders."""

from dataclasses import dataclass
from functools import cache
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QFormLayout, QLabel, QListWidgetItem

from gui import schematic, theme
from gui.board_sketches import copied, copy_of, recent_projects, set_recent_projects
from gui.circuit_canvas import CircuitScene
from gui.sketch_project import CIRCUIT, ENTRY_EXTENSIONS, SKETCHES, BoardSketch, ProjectFolder, Sketch, SketchFolder
from gui.uno_sketch import empty_sketch
from main.core import config
from main.core.cloud_sketch_service import CloudSketchService, read_project_link
from main.core.ghost_sketch import sketch_name_problem
from main.core.simulator_link import find_simulator
from main.core.sketch_project import ARDUINO, inspect_sketch_root
from main.core.project_scaffold import sanitized_project_name
from main.qt import project_dialog
from main.qt.cloud_sketch_panel import CloudSketchPanel
from main.qt.ghost_sketch import GhostSaveDialog
from main.qt.signals import signals
from sim.esp32 import ESP_BOARDS
from sim.pinhub import MCU

GHOST = "Ghost Sketch"  # the name of a project that is not saved yet
ONLY_ARDUINO = "This is {} sketch. The Simulator opens Standard Arduino C++ sketches only."

# This window's own setup prepares the Arduino tools, whatever MCU Flasher was set up for.
project_dialog.arduino_ready = lambda: True


@dataclass
class Project:
    """What a window opens."""
    scene: CircuitScene
    sketches: dict[str, BoardSketch]
    label: str
    folder: ProjectFolder | None = None  # None until it is saved
    active_file: str | None = None
    note: str = ""  # something the person should know about it


def new_project(*, board_key=None):
    """An empty map, or one board with an empty sketch."""
    scene = CircuitScene(board_key=board_key)
    return Project(scene, {uid: BoardSketch(empty_sketch(board_key)) for uid in scene.boards}, GHOST)


def project_circuit(path: Path) -> Path | None:
    """The circuit of the simulator project that a file or folder is, or that the sketch there belongs to."""
    inside = [folder.parent for folder in (path, *path.parents) if folder.name == SKETCHES][:1]
    places = [path] if path.suffix.lower() == CIRCUIT and not inside else []
    for folder in (*inside, *([path] if path.is_dir() else [])):
        places += [folder / f"{folder.name}{CIRCUIT}", *sorted(folder.glob(f"*{CIRCUIT}"))]
    for place in dict.fromkeys(places):
        try:
            if place.is_file() and schematic.read(place)["version"] == schematic.PROJECT_VERSION:
                return place
        except (OSError, ValueError, RecursionError):
            continue
    return None


def _alone(path: Path) -> bool:
    """A simulator file that holds its own sketch, not one beside the sketch folder it belongs to."""
    return (path.suffix.lower() == CIRCUIT and path.is_file()
            and not (path.stem == path.parent.name
                     and any(path.with_suffix(suffix).is_file() for suffix in ENTRY_EXTENSIONS)))


def _source_folder(path: Path) -> Path:
    """Recognize a selected companion file under src or data as part of its sketch."""
    for folder in path.parents:
        try:
            SketchFolder.open(folder)
        except (OSError, ValueError):
            continue
        return folder
    return path.parent


def _local_project_windows():
    from gui.main_window import MainWindow

    return [window for window in QApplication.topLevelWidgets()
            if isinstance(window, MainWindow) and window.isVisible() and window._project_open]


def _project_path(window) -> Path | None:
    return window._folder.root if window._folder is not None else None


def _summary(circuit: Path) -> str:
    names = ProjectFolder(circuit).names()
    return "Simulator project " + (f"with {', '.join(names)}." if names else "without sketches.")


def _open_folder(folder: ProjectFolder) -> Project:
    folder.mark()
    scene, sketches = schematic.load(folder.circuit)
    boards, missing, used = {}, [], set()
    for uid, sketch in sketches.items():
        if isinstance(sketch, Sketch):
            boards[uid] = BoardSketch(sketch)
            continue
        try:
            own = folder.sketch_folder(sketch)
            # Two boards never edit one folder: the second one gets its own at the next save.
            boards[uid] = BoardSketch(own.sketch(), None if sketch in used else own)
            used.add(sketch)
        except (OSError, ValueError) as exc:
            missing.append(f"{sketch}: {exc}")
            boards[uid] = BoardSketch(empty_sketch(scene.boards[uid].board_key, {
                *folder.names(), *(Path(other.sketch.name).stem for other in boards.values())}))
    note = ("These sketches of the project could not be read, so their boards have an empty sketch now:\n\n"
            + "\n".join(missing) if missing else "")
    return Project(scene, boards, folder.root.name, folder, note=note)


def open_project(path: Path) -> Project:
    """Read a simulator project, a .mcusim that holds its own sketch, or a sketch folder.

    A sketch folder is copied into a new project, which stays unsaved until the person saves it. When a saved project
    has a copy of it already, that project opens. Nothing is written here."""
    path = path.resolve(strict=True)
    if (circuit := project_circuit(path)) is not None:
        return _open_folder(ProjectFolder(circuit))
    if _alone(path):
        scene, sketches = schematic.load(path)
        if isinstance(sketches, Sketch):
            sketches = {MCU: sketches}
        if None in sketches.values():
            raise ValueError(f"This circuit belongs to {path.stem}.ino. Open it from that sketch's folder, "
                             f"which must be named {path.stem}.")
        return Project(scene, {uid: BoardSketch(sketch) for uid, sketch in sketches.items()}, path.stem)
    origin = SketchFolder.open(path)
    if (known := copy_of(origin.root)) is not None:
        project = _open_folder(ProjectFolder(known[0]))
        board = next((board for board in project.sketches.values()
                      if board.folder is not None and board.folder.root.name == known[1]), None)
        if board is not None:
            board.origin, origin.seen = origin, known[2]
            return project
    mine = copied(origin)
    if not origin.circuit.is_file():
        scene = CircuitScene(board_key=_remembered_board(origin.root))
        return Project(scene, {scene.board.uid: mine}, origin.root.name)
    scene, sketches = schematic.load(origin.circuit)
    if isinstance(sketches, Sketch):
        sketches = {MCU: sketches}
    if None not in sketches.values() and sketches:  # from before the simulator worked in sketch folders
        own = next((uid for uid, other in sketches.items() if other.text == mine.sketch.text), next(iter(sketches)))
        sketches[own] = None
    return Project(scene, {uid: mine if sketch is None else BoardSketch(sketch) for uid, sketch in sketches.items()},
                   origin.root.name)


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


def default_parent(*, sketch=False) -> str:
    """Where new projects go: beside the newest one. Sketches are in the Arduino folder."""
    documents = Path.home() / "Documents"
    first = documents / "Arduino" if sketch else next((Path(path).parent for path in recent_projects()
                                                       if project_circuit(Path(path))), documents)
    return str(next((place for place in (first, documents) if place.is_dir()), Path.home()))


class SaveProject(GhostSaveDialog):
    """MCU Flasher's window that asks for a name and a place, for a simulator project."""

    @classmethod
    def ask(cls, parent, name="") -> tuple[str, str] | None:
        dialog = cls(parent, default_parent(), name or "MyCircuit")
        dialog.setWindowTitle("Save project")
        dialog.findChild(QLabel).setText("Save project")
        dialog.name_edit.setAccessibleName("Project name")
        dialog.findChild(QFormLayout).labelForField(dialog.name_edit).setText("Project name")
        try:
            if dialog.exec() != cls.DialogCode.Accepted:
                return None
            return dialog.save_parent(), dialog.sketch_name()
        finally:
            dialog.deleteLater()

    def problem(self) -> str:
        return super().problem().replace("save the sketch in", "save the project in")

    def _describe(self, *_args) -> None:
        super()._describe()
        if not (problem := self.problem()):
            name = self.sketch_name()
            self.note.setText(f"Creates the folder '{name}' with the circuit in {name}{CIRCUIT} and a folder for the "
                              f"sketch of each board. If that name is taken there, '{name} (1)' is used.")


class _Sketches:
    """What the project window asks of MCU Flasher's workspace, answered for the simulator."""

    get_recent_projects = staticmethod(recent_projects)

    def __init__(self, picker, window):
        self.picker, self.window = picker, window

    @property
    def sketch_dir_path(self) -> Path | None:
        """The folder of the open project."""
        return self.window._folder.root if self.window is not None and self.window._folder is not None else None

    @property
    def is_busy(self) -> bool:
        return self.window is not None and self.window._project_action_busy()

    @property
    def cloud_sketch_service(self):
        return cloud_service()

    def clear_recent_projects(self):
        set_recent_projects(())
        return {"success": True}

    @staticmethod
    def get_default_project_parent() -> str:
        return default_parent()

    def validate_existing_project_folder(self, folder) -> dict:
        folder = Path(folder)
        if project_circuit(folder):
            return {"success": True, "folder": str(folder), "language": ARDUINO}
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
        """Rename a project. A sketch folder in the list belongs to MCU Flasher, which renames it itself."""
        root = Path(folder).resolve()
        if problem := sketch_name_problem(name):
            return {"success": False, "error": problem}
        if (circuit := project_circuit(root)) is None:
            return {"success": False, "error": "Rename a sketch in MCU Flasher. This list renames simulator projects."}
        if name == root.name:
            return {"success": True, "path": str(root), "renamed": False}
        owner = next((window for window in _local_project_windows() if _project_path(window) == root), None)
        if owner is not None:
            result = owner.rename_project(name)
        elif find_simulator(root):
            return {"success": False, "error": "Close the project in the other Simulator window before renaming it."}
        else:
            project = ProjectFolder(circuit)
            try:
                project.rename(name, ())
            except (OSError, ValueError) as exc:
                return {"success": False, "error": str(exc)}
            result = {"success": True, "path": str(project.root), "renamed": True}
        if result["success"]:
            set_recent_projects([result["path"] if Path(path) == root else path for path in recent_projects()])
        return result

    def create_project(self, parent_dir, name, open_in_new_window=False, **_options) -> dict:
        if (Path(parent_dir) / name).exists():
            return {"success": False, "error": "That project folder already exists. Open it as an existing project."}
        try:
            folder = ProjectFolder.create(Path(parent_dir), name)
            schematic.save(folder.circuit, schematic.in_folders(schematic.snapshot(CircuitScene(board_key=None), {}), {}))
        except (OSError, ValueError) as exc:
            return {"success": False, "error": str(exc)}
        return self.picker.load(folder.root, new_window=open_in_new_window)

    def create_ghost_project(self, open_in_new_window=False) -> dict:
        return self.picker._choose(new_project(), open_in_new_window)

    def set_active_file(self, path: str) -> None:
        self.window._show_project_file(path)

    def open_project(self, path, active_file=None) -> dict:
        return self.picker.load(Path(path), active_file=active_file)

    def open_project_window(self, path: str) -> dict:
        selected = Path(path).resolve()
        if _alone(selected) or project_circuit(selected):
            return self.picker.load(selected, active_file=str(selected) if selected.is_file() else None, new_window=True)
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


class _BoardSketchBackend(_Sketches):
    """The cloud keeps sketches, so its tab works on the sketch of the selected board."""

    @property
    def sketch_dir_path(self) -> Path | None:
        return self.window.sketch_panel.files.sketch_dir_path if self.window is not None else None


class _ProjectCloudPanel(CloudSketchPanel):
    def _with_saved_project(self, root, callback):
        window = self._backend.window
        if window is not None and Path(root).resolve() == self._backend.sketch_dir_path:
            if not self._can_change_project() or self._busy or self._waiting_for_save:
                return
            window.sketch_panel.editor.sync()
            if window._unsaved() and not window._choose_save_project():
                return
            window.put_circuit_beside_sketch()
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
        self._btn_ghost_sketch.setToolTip("Start with an empty circuit. Choose a folder when you save it.")

    def _apply_dialog_theme(self, theme_mode=None):
        super()._apply_dialog_theme(theme_mode or theme.Theme.active_theme)
        self._brand_mark.setPixmap(theme.sim_icon().pixmap(42, 42))

    def _setup_existing_tab(self):
        super()._setup_existing_tab()
        self._existing_content_layout.itemAt(0).widget().setText(
            "Choose a simulator project, or an Arduino sketch to copy into a new one.")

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
        self._cloud_panel = _ProjectCloudPanel(_BoardSketchBackend(self, self._backend.window), self._tabs)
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
        target = Path(target).resolve()
        circuit = project_circuit(target)  # a sketch in the open project is that project
        ready = (circuit.parent if circuit else target) == _project_path(window) or window._confirm_project_change()
        callback(ready, "", not ready)

    def _update_existing_preview(self, text):
        super()._update_existing_preview(text)
        path = Path(text.strip()).expanduser()
        circuit = project_circuit(path) if text.strip() and path.exists() else None
        if circuit or _alone(path):
            self._existing_preview_timer.stop()
            self._existing_preview_pending = None
            self._existing_preview_lbl.setText(_summary(circuit) if circuit else
                                               "A simulator project that holds its own sketch.")
        elif path.is_file():
            self._existing_preview_pending = self._existing_preview_revision, str(_source_folder(path.absolute()))

    def _on_recent_clicked(self, item):
        super()._on_recent_clicked(item)
        path = item.data(Qt.ItemDataRole.UserRole) if item else ""
        if path and (circuit := project_circuit(Path(path))):
            self._recent_preview_lbl.setText(f"Path: {path}\n{_summary(circuit)}")

    def _update_new_preview(self):
        super()._update_new_preview()
        for widget in (self._language_combo, self._template_combo, self._cb_include_h, self._cb_include_cpp):
            self._new_form.setRowVisible(widget, False)
        name = sanitized_project_name(self._new_name_edit.text(), fallback="MyCircuit")
        self._new_preview_lbl.setText(f"Target: {Path(self._new_parent_edit.text().strip() or default_parent()) / name}\n"
                                      f"Creates {name}{CIRCUIT} with an empty circuit, and a folder for the sketches.")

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
            if _alone(path) or project_circuit(path):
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
            rows.append((window is not self._backend.window, str(root or ""), window._project_label, window))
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
        self._open_projects_status.setText("" if rows else "No projects are open yet.")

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
        try:
            project = open_project(path)
        except (OSError, ValueError, RecursionError) as exc:
            return {"success": False, "error": str(exc)}
        # The same project, or an unsaved one made from the same sketch, is never open twice.
        places = {project.folder.root} if project.folder is not None else {
            board.origin.root for board in project.sketches.values() if board.origin is not None}
        owner = next((owner for owner in _local_project_windows() if places & owner._links.keys()), None)
        if owner is not None and owner is self._backend.window:
            if active_file:
                owner._show_project_file(active_file)
            QTimer.singleShot(0, owner, lambda: self._show_window(owner))
            return {"success": True}
        if owner is not None or any(find_simulator(place, show=True) for place in places):
            if owner is not None:
                QTimer.singleShot(0, owner, lambda: self._show_window(owner))
            elif new_window:
                QTimer.singleShot(0, lambda: [find_simulator(place, show=True) for place in places])
            if new_window:
                return {"success": True}
            return {"success": False, "error": "This project is already open in another Simulator window.",
                    "already_open": True}
        project.active_file = active_file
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
