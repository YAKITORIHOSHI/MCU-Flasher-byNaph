"""Open, create and save simulator projects: MCU Flasher's own project window over its own sketch folders."""

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from PySide6.QtCore import QPoint, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QFileDialog, QFormLayout, QLabel, QListWidgetItem, QTabBar

from gui import look, schematic, theme
from gui.board_sketches import add_copy, copied, copy_of, recent_projects, set_recent_projects
from gui.circuit_canvas import CircuitScene
from gui.languages import C, MICROBIT_CPP, language_of, languages
from gui.sketch_project import CIRCUIT, SKETCHES, BoardSketch, ProjectFolder, Sketch, SketchFolder, find_entry
from gui.uno_sketch import empty_sketch
from main.core import config, shared_sketches
from main.core.cloud_sketch_service import SIMULATOR_PROJECT, CloudSketchService, read_project_link
from main.core.ghost_sketch import sketch_name_problem
from main.core.simulator_link import find_simulator
from main.core.sketch_project import ARDUINO, inspect_sketch_root
from main.core.project_scaffold import sanitized_project_name
from main.qt import project_dialog
from main.qt.cloud_sketch_panel import CloudSketchDialog, CloudSketchPanel
from main.qt.combo_popup import GlassMenu
from main.qt.ghost_sketch import GhostSaveDialog
from main.qt.signals import signals
from sim.esp32 import ESP_BOARDS
from sim.pinhub import MCU
from sim.power import MICROBITS

GHOST = "Ghost Sketch"  # the name of a project that is not saved yet
NO_PLC = "This is a PLC sketch. The Simulator opens Arduino C++, Arduino C and MicroPython sketches."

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
    return Project(scene, {uid: BoardSketch(empty_sketch(board_key), unstarted=True) for uid in scene.boards}, GHOST)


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
            and not (path.stem == path.parent.name and find_entry(path.parent)))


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
    return window._saved_folder.root if window._saved_folder is not None else None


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
                *folder.names(), *(other.sketch.label for other in boards.values())}))
    notes = ["These sketches of the project could not be read, so their boards have an empty sketch now:\n\n"
             + "\n".join(missing)] if missing else []
    if read_project_link(folder.root) is not None and (others := [
            place.name for place in sorted(folder.root.glob(f"*{CIRCUIT}")) if place != folder.circuit and project_circuit(place) == place]):
        notes.append(f"The folder of this project holds another circuit too: {', '.join(others)}. That happened in an "
                     f"earlier version when the project was renamed on another computer. {folder.circuit.name} is open now. To see "
                     "the other one, choose its file under Project, Existing. Then delete the one that you do not need.")
    return Project(scene, boards, folder.root.name, folder, note="\n\n".join(notes))


def _brought_another_circuit(origin: SketchFolder, project: Path, seen: str | None) -> bool:
    """Whether a sketch came back from the Cloud with another circuit than ``project`` has, which copied it once."""
    if seen is None or origin.circuit_digest() in ("", seen):
        return False
    try:
        return schematic.drawn(schematic.read(origin.circuit)) != schematic.drawn(schematic.read(project))
    except (OSError, ValueError, KeyError, RecursionError):
        return False  # the project opens, as it does without a circuit beside the sketch


def open_project(path: Path) -> Project:
    """Read a simulator project, a .mcusim that holds its own sketch, or a sketch folder.

    A sketch folder is copied into a new project, which stays unsaved until the person saves it. When a saved project
    has a copy of it already, that project opens, unless the sketch came back from the Cloud with another circuit.
    Nothing is written here."""
    path = path.resolve(strict=True)
    if (circuit := project_circuit(path)) is not None:
        return _open_folder(ProjectFolder(circuit))
    if _alone(path):
        scene, sketches = schematic.load(path)
        if isinstance(sketches, Sketch):
            sketches = {MCU: sketches}
        if None in sketches.values():
            raise ValueError(f"This circuit belongs to the sketch {path.stem}. Open it from that sketch's folder, "
                             f"which must be named {path.stem}.")
        return Project(scene, {uid: BoardSketch(sketch) for uid, sketch in sketches.items()}, path.stem)
    origin, note = SketchFolder.open(path), ""
    known = copy_of(origin.root)
    if known is not None and _brought_another_circuit(origin, known[0], known[3]):
        note = (f"{origin.root.name} came from the Cloud with another circuit than your project {known[0].parent.name} has. "
                f"It is open as a new project, and {known[0].parent.name} stays as it is.")
    elif known is not None:
        project = _open_folder(ProjectFolder(known[0]))
        board = next((board for board in project.sketches.values()
                      if board.folder is not None and board.folder.root.name == known[1]), None)
        if board is not None:
            board.origin, origin.seen, origin.seen_circuit = origin, known[2], origin.circuit_digest()
            return project
    mine = copied(origin)
    if not origin.circuit.is_file():
        scene = CircuitScene(board_key=_fitting_board(origin.root, mine.sketch))
        return Project(scene, {scene.board.uid: mine}, origin.root.name)
    scene, sketches = schematic.load(origin.circuit)
    if isinstance(sketches, Sketch):
        sketches = {MCU: sketches}
    if None not in sketches.values() and sketches:  # from before the simulator worked in sketch folders
        own = next((uid for uid, other in sketches.items() if other.text == mine.sketch.text), next(iter(sketches)))
        sketches[own] = None
    return Project(scene, {uid: mine if sketch is None else BoardSketch(sketch) for uid, sketch in sketches.items()},
                   origin.root.name, note=note)


def _fitting_board(root: Path, sketch: Sketch) -> str:
    """The board for a sketch that opens without a circuit: MCU Flasher's, when it takes the sketch's language."""
    board = _remembered_board(root)
    if language_of(sketch, next(iter(MICROBITS))) is MICROBIT_CPP or sketch.is_python and any(
            re.search(r"^[ \t]*(?:from|import)[ \t]+microbit\b", text, re.M) for text in sketch.all().values()):
        return next(iter(MICROBITS))
    if language_of(sketch, board) in languages(board):
        return board
    return "uno" if language_of(sketch) is C else "esp32"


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
    if "attiny25/45/85" in name or re.search(r"attiny[248]5\b", name):  # the whole family alone: its largest chip
        return next(iter(re.findall(r"attiny[248]5(?![/\w])", name)), "attiny85")
    return "uno"


def recent_sketches() -> list[str]:
    """Sketches opened lately, here or in MCU Flasher. Simulator projects have a list of their own."""
    return [path for path in dict.fromkeys((*recent_projects(), *config.load_recent_projects()))
            if find_entry(Path(path)) and not project_circuit(Path(path))]


PROJECTS, SKETCHES_ONLY = 0, 1


def _sections(parent, changed) -> QTabBar:
    """The two kinds of saved work: a whole project, or a sketch that a board can take."""
    bar = QTabBar(parent)
    bar.setDrawBase(False)
    bar.setExpanding(False)
    bar.setMinimumHeight(bar.fontMetrics().height() + 20)  # its own hint is from before the window's style reaches it
    bar.setAccessibleName("Simulator projects or sketches")
    bar.addTab("Simulator projects")
    bar.setTabToolTip(PROJECTS, "The circuit, with the sketch of each board")
    bar.addTab("Sketches")
    bar.setTabToolTip(SKETCHES_ONLY, "Arduino C++, Arduino C and MicroPython sketches, for a board on the map or a new project")
    bar.currentChanged.connect(changed)
    return bar


def default_parent(*, sketch=False) -> str:
    """The Documents folder, where every project starts to be saved. Sketches are in its Arduino folder."""
    documents = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or Path.home())
    places = (documents / "Arduino", documents) if sketch else (documents,)
    return str(next((place for place in places if place.is_dir()), Path.home()))


class SaveProject(GhostSaveDialog):
    """MCU Flasher's window that asks for a name and a place, for a simulator project."""
    moves_assistant = False

    @classmethod
    def ask(cls, parent, name="", *, moves_assistant=False) -> tuple[str, str] | None:
        dialog = cls(parent, default_parent(), name or "MyCircuit")
        dialog.moves_assistant = moves_assistant
        dialog._describe()
        dialog.setWindowTitle("Save project")
        dialog.findChild(QLabel).setText("Save project")
        dialog.save_button.style().polish(dialog.save_button)  # it became the main button after it got its look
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
                              f"sketch of each board. If that name is taken there, '{name} (1)' is used."
                              + (" The assistant starts a new conversation there." if self.moves_assistant else ""))


class _Sketches:
    """What the project window asks of MCU Flasher's workspace, answered for the simulator."""

    def __init__(self, picker, window):
        self.picker, self.window = picker, window

    def get_recent_projects(self) -> list[str]:
        if self.picker.recent_section() == SKETCHES_ONLY:
            return recent_sketches()
        return [path for path in recent_projects() if project_circuit(Path(path))]

    @property
    def sketch_dir_path(self) -> Path | None:
        """The folder of the open project."""
        return _project_path(self.window) if self.window is not None else None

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
        return {"success": False, "error": NO_PLC} if Path(result.get("source") or "").suffix == ".S" else result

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


class _CloudBackend(_Sketches):
    """The Cloud tab works on the open project, or on the sketch of the selected board."""

    section = PROJECTS

    @property
    def sketch_dir_path(self) -> Path | None:
        if self.section == PROJECTS or self.window is None:
            return super().sketch_dir_path
        return self.window.sketch_panel.files.sketch_dir_path


class _ProjectCloudPanel(CloudSketchPanel):
    """MCU Flasher's cloud with two lists: whole simulator projects, and the sketches that both apps share.

    Behind the Cloud button (``this_sketch``) it is about the open project alone, and leads to those lists."""

    show_all = Signal()
    _noun, _main_file = "project", CIRCUIT
    _upload_note = "The circuit and the sketch of each board are included."
    _board = ""  # the board that takes the sketch which is being opened
    _linking = ""  # the name of what was uploaded and now gets its link
    _saved_here = ()  # the projects that were open lately, the last one first

    def _setup_ui(self):
        super()._setup_ui()
        self._sections = _sections(self._sketch_header, self._section_changed)
        self._sketch_header.layout().replaceWidget(self._sketch_title, self._sections)
        self._sketch_header.layout().setStretch(0, 1)
        self._sketch_title.hide()
        self._account_title.setText("Cloud")
        self._name_actions()

    def apply_theme(self, mode=None):
        super().apply_theme(mode)
        look.ink_keys(self)

    def _update_controls(self):
        super()._update_controls()
        self._sections.setEnabled(not (self._busy or self._waiting_for_save))
        if self._this_sketch:
            self._open_btn.setEnabled(not (self._busy or self._waiting_for_save))

    def _name_actions(self):
        self._rename_sketch_action.setText(f"Rename {self._noun}…")
        self._delete_sketch_action.setText(f"Delete {self._noun}…")
        self._share_sketch_action.setText(f"Share {self._noun}…")
        self._name_primary(self.width() < 480)
        self._open_btn.setAccessibleName(f"Open cloud {self._noun}")
        self._upload_btn.setToolTip(f"Choose a local {self._noun} to upload to your account")
        self._sketches.setAccessibleName(f"Cloud {self._noun} list")
        if self._this_sketch:
            self._upload_btn.setToolTip("Save the open project to your cloud account")
            self._open_btn.setAccessibleName("Show all cloud projects and sketches")
            self._open_btn.setProperty("cloudPrimary", False)
            self._open_btn.show()

    def _name_primary(self, compact):
        super()._name_primary(compact)
        if self._this_sketch:
            self._upload_btn.setText("Upload" if compact else "Upload project")
            self._open_btn.setText("All projects…" if compact else "All cloud projects…")

    def _section_changed(self, section):
        kind = CloudSketchPanel if section == SKETCHES_ONLY else _ProjectCloudPanel
        self._noun, self._main_file = kind._noun, kind._main_file
        self._upload_note = ("Sketch source files, notes and the circuit are included." if section == SKETCHES_ONLY
                             else kind._upload_note)
        self._backend.section = section
        self._name_actions()
        self._history_box.hide()
        self._status.setText(f"Select a {self._noun} to open.")
        root = self._active_root()
        self._local_path.setText(root)
        self._apply_state({"root": root, "link": read_project_link(root) if root else None,
                           **({"sketches": self._state["sketches"]} if "sketches" in self._state else {})})

    def _cloud_rows(self):
        return self._service.list_sketches(simulator=True)

    def _shown_rows(self, rows):
        return [row for row in rows if (row.get("language") == SIMULATOR_PROJECT) == (self._noun == "project")]

    def _is_open(self, root) -> bool:
        here = self._backend.sketch_dir_path
        return bool(root and here and Path(root).resolve() == here.resolve())

    def _save_open(self) -> bool:
        window = self._backend.window
        window.sketch_panel.editor.sync()
        return window._saved_folder is not None and not window._unsaved() or window._choose_save_project()

    def _show_upload(self):
        window = self._backend.window
        if (self._noun == "project" and window is not None and window._project_open and window._saved_folder is None
                and self._state.get("authenticated") and not self._busy and not window._choose_save_project()):
            return  # an unsaved project has no folder to upload yet
        super()._show_upload()

    def _upload_local(self, *, root=None, name=None, options=None):
        root = root if root is not None else self._local_path.text().strip()
        if self._is_open(root):
            if not self._can_change_project() or self._busy or self._waiting_for_save or not self._save_open():
                return
            root = str(self._backend.sketch_dir_path)  # saving gave a sketch from elsewhere its own folder
        if root:
            circuit = project_circuit(Path(root))
            self._sections.setCurrentIndex(PROJECTS if circuit and circuit.parent == Path(root) else SKETCHES_ONLY)
            self._local_path.setText(root)
        super()._upload_local(root=root, name=name, options=options)

    def _with_saved_project(self, root, callback):
        if self._is_open(root):
            if not self._can_change_project() or self._busy or self._waiting_for_save or not self._save_open():
                return
            if self._noun == "sketch":
                self._backend.window.put_circuit_beside_sketch()
        super()._with_saved_project(root, callback)

    def _offer_cloud_copy(self, row):
        """What is open here stays open: it only learns which cloud copy it pushes to and pulls from."""
        root = self._local_path.text()
        if not self._is_open(root):
            super()._offer_cloud_copy(row)
        elif row.get("id") and read_project_link(root) is None:
            self._linking = row.get("name", self._noun)
            self._request("pull", "Linking it to its cloud copy…",
                          lambda: self._service.pull_project(row["id"], destination=root), project_io=True)

    def _reload_current(self, result):
        super()._reload_current(result)
        if (name := self._linking) and not result.get("error"):
            self._status.setText(f"Uploaded {name}. Push and Pull work from here now.")
        self._linking = ""

    def _open_cloud(self, row=None):
        if self._this_sketch:
            self.show_all.emit()
            return
        self._board = ""
        chosen = row or self._selected_sketch()
        if self._noun == "sketch" and chosen and self._state.get("authenticated") and not self._backend_busy():
            board = self._backend.picker.board_for(chosen.get("name", "this sketch"), self._open_btn)
            if board is None:
                return
            self._board = board
        self._saved_here = recent_projects() if self._noun == "project" else ()
        super()._open_cloud(row)

    def _working_folder(self, row, **options):
        """A project that was uploaded from here is this computer's copy, wherever it was saved. A second copy in the Cloud
        folder would open as it was at the last push."""
        uid = self._service.account_info.get("uid")
        return next((Path(path) for path in self._saved_here if (link := read_project_link(path)) is not None
                     and (link["uid"], link["sketch_id"]) == (uid, row["id"])), None) or super()._working_folder(row, **options)

    def _open_sketch(self, path):
        checked = self._backend.validate_existing_project_folder(path) if self._board else {}
        if not checked.get("success"):
            return checked if self._board else super()._open_sketch(path)
        problem = add_copy(self._backend.window, self._board, Path(path))
        return {"success": not problem, "error": problem}


class CloudDialog(CloudSketchDialog):
    """The Cloud button: upload the open project, then Push, Pull and Versions."""

    def __init__(self, window):
        super().__init__(_CloudBackend(None, window), window, on_pulled=lambda _path: window._check_folder(),
                         panel=_ProjectCloudPanel)
        self.setWindowTitle("Cloud — MCU Simulator")
        self.setWindowIcon(theme.sim_icon())
        signals.notification.connect(self._notice)

    def _notice(self, payload):
        self.panel._status.setText(payload["message"])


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
        self._title_lbl.setText("MCU Simulator")
        self._title_lbl.setAccessibleName("MCU Simulator")
        self._brand_mark.setAccessibleName("MCU Simulator icon")
        self._folder_info.hide()
        if self._save_open is not None:
            footer = self.layout().itemAt(self.layout().count() - 1).layout()
            save = self._action("Save Project", "secondary", self._save_project, self)
            save.setAutoDefault(False)
            footer.addWidget(save)
        self._btn_ghost_sketch.setToolTip("Start with an empty circuit. Choose a folder when you save it.")
        self._btn_shared_sketch.setToolTip("Enter the ID that someone gave you and get your own copy of their project or sketch.")

    def _apply_dialog_theme(self, theme_mode=None):
        super()._apply_dialog_theme(theme_mode or theme.Theme.active_theme)
        self.setStyleSheet(self.styleSheet() + look.picker_sheet())
        look.ink_keys(self)
        self._brand_mark.setPixmap(theme.sim_icon().pixmap(42, 42))

    def _setup_existing_tab(self):
        super()._setup_existing_tab()
        self._existing_content_layout.itemAt(0).widget().setText(
            "Choose a simulator project, or a sketch for a board or a new project.")

    def _setup_recents_tab(self):
        super()._setup_recents_tab()
        self._recent_hint_lbl.setText("Return to a project, or give a board a sketch you worked on.")
        self._recent_sections = _sections(self._recent_hint_lbl.parentWidget(), lambda _index: self._load_recents())
        self._recent_hint_lbl.parentWidget().layout().insertWidget(1, self._recent_sections)

    def recent_section(self) -> int:
        return self._recent_sections.currentIndex()

    def _load_recents(self):
        super()._load_recents()
        projects = self.recent_section() == PROJECTS
        self._btn_clear_recents.setVisible(projects)  # the sketches are MCU Flasher's own list too
        self._btn_rename_recent.setVisible(projects)
        if not self._recent_list.count():
            self._recent_preview_lbl.setText("No recent projects found." if projects else "No recent sketches found.")

    def board_for(self, name, anchor, folder: Path | None = None) -> str | None:
        """Where a sketch goes: a board on the map, "" for a new project, or None after a change of mind.
        With its ``folder``, the boards that do not take its language are gray."""
        window = self._backend.window
        if window is None or not window._project_open or not window._programs:
            return ""
        menu = GlassMenu(self)
        menu.addAction(f"Use {name} on").setEnabled(False)
        try:
            sketch = SketchFolder.open(folder).sketch() if folder is not None else None
        except (OSError, ValueError):
            sketch = None
        for uid, program in window._programs.items():
            action = menu.addAction(f"{window.scene.boards[uid].title}   (has {program.sketch.files.sketch().label})")
            action.setData(uid)
            if sketch is not None and (language := language_of(sketch, program.key)) not in languages(program.key):
                action.setText(f"{window.scene.boards[uid].title}   (takes no {language.label})")
                action.setEnabled(False)
        menu.addSeparator()
        menu.addAction("A new project").setData("")
        chosen = menu.exec(anchor.mapToGlobal(QPoint(0, anchor.height())))
        menu.deleteLater()
        return chosen.data() if chosen is not None else None

    def _setup_new_tab(self):
        super()._setup_new_tab()
        types = self._language_combo
        for index in reversed(range(types.count())):
            if types.itemData(index) != ARDUINO:
                types.removeItem(index)
        types.setCurrentIndex(0)  # a project starts without a board, and each board's Sketch page has its languages

    _shared_kinds = (shared_sketches.SKETCH, shared_sketches.SIMULATOR)

    def _choose_ghost_language(self):
        return ARDUINO

    def _setup_cloud_tab(self):
        self._cloud_panel = _ProjectCloudPanel(_CloudBackend(self, self._backend.window), self._tabs)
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
            "Project Files & Sketches (*.ino *.py *.mcusim *.cpp *.c *.h *.hpp *.txt);;Arduino Sketches (*.ino *.c);;"
            "MicroPython Sketches (*.py);;"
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
        if not project_circuit(folder) and self._validate_existing_project_folder(folder).get("success"):
            anchor = self._btn_open_recent if status is self._recent_preview_lbl else self._btn_open_existing
            if (board := self.board_for(folder.name, anchor, folder)) is None:
                return
            if board:
                if problem := add_copy(self._backend.window, board, folder):
                    self._set_label_tone(status, "error")
                    status.setText(problem)
                else:
                    self.reject()
                return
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
        for path in recent_projects():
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
