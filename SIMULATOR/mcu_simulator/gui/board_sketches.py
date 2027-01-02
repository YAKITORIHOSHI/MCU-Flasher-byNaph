"""Which sketch each board runs: the menu on the Sketch page, and the sketches outside the project they came from."""

import json
import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialogButtonBox, QFileDialog, QInputDialog, QLabel, QLineEdit, QMessageBox, QRadioButton,
                               QVBoxLayout)

from gui import theme
from gui.languages import ALL, language_of, languages, names
from gui.sketch_project import C_MAIN, ENTRY_EXTENSIONS, PYTHON, PYTHON_MAIN, BoardSketch, ProjectFolder, Sketch, SketchFolder
from gui.uno_sketch import empty_sketch, new_sketch
from main.core import config
from main.core.cloud_folders import current
from main.core.ghost_sketch import sketch_name_problem
from main.core.project_bak import available_bak_name, ensure_bak_directory
from main.qt.window_frame import SheetDialog
from sim.boards import CHIP_BOARDS
from sim.esp32 import ESP_BOARDS

RECENT, COPIES = "recent_projects", "copied_sketches"
EMPTY = frozenset(("", *(language.empty.strip() for language in ALL)))
DEFAULT_NAMES = tuple(Path(empty_sketch(key).name).stem for key in (*CHIP_BOARDS, *ESP_BOARDS))


def _stored(key, kind):
    try:
        value = json.loads(theme.saved_settings().value(key, "", str) or "null")
    except ValueError:
        value = None
    return value if isinstance(value, kind) else None


def recent_projects() -> list[str]:
    """The simulator's own list. It starts with the sketches that already have a circuit beside them."""
    if (recent := _stored(RECENT, list)) is None:
        recent = [path for path in config.load_recent_projects()
                  if (Path(path) / f"{Path(path).name}.mcusim").is_file()]
    return list(dict.fromkeys(current(path) for path in recent if isinstance(path, str)))


def set_recent_projects(paths) -> None:
    theme.saved_settings().setValue(RECENT, json.dumps(list(dict.fromkeys(paths))[:20]))


def remember_project(folder: ProjectFolder, sketches) -> None:
    """Put a saved project first in the list, and note which of its sketches are copies of others."""
    set_recent_projects([str(folder.root), *recent_projects()])
    copies = _stored(COPIES, dict) or {}
    for files in sketches:
        if files.origin is not None and files.folder is not None:
            copies[str(files.origin.root)] = [str(folder.circuit), files.folder.root.name, files.origin.seen,
                                              files.origin.seen_circuit or ""]
    theme.saved_settings().setValue(COPIES, json.dumps(copies))


def copy_of(sketch: Path) -> tuple[Path, str, str, str | None] | None:
    """The project that holds a copy of the sketch folder, the copy's name, and the digests of the code that was copied and
    of the circuit that was beside it. That one is None from before it was noted."""
    rows = _stored(COPIES, dict) or {}
    # What was copied from a sketch in the Cloud folder is still noted under its place from before that folder had kinds.
    row = rows.get(str(sketch)) or next((row for path, row in rows.items() if path != current(path) == str(sketch)), None)
    if isinstance(row, list) and row and isinstance(row[0], str):
        row = [current(row[0]), *row[1:]]
    if isinstance(row, list) and len(row) in (3, 4) and all(isinstance(item, str) for item in row) and Path(row[0]).is_file():
        return Path(row[0]), row[1], row[2], row[3] if len(row) == 4 else None
    return None


def copied(origin: SketchFolder) -> BoardSketch:
    """A board's own copy of a sketch folder from outside the project."""
    sketch = origin.sketch()
    origin.seen, origin.seen_circuit = sketch.digest(), origin.circuit_digest()
    return BoardSketch(sketch, origin=origin)


def fill_menu(window, uid) -> None:
    """The choices for one board: the project's sketches, a new one, or a copy of any sketch."""
    program = window._programs[uid]
    menu, files, project = program.sketch.sketch_button.menu(), program.sketch.files, window._folder
    menu.clear()
    shown = lambda text: menu.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, program.sketch.sketch_button.width() - 48)
    users = {other.sketch.files.folder.root.name: name for name, other in window._programs.items()
             if other.sketch.files.folder is not None}
    dropped = {folder.root for folder, _ in window._dropped_sketches.values()}
    for name in project.names() if project is not None else ():
        if any(root.name == name for root in dropped):
            continue
        owner, other = users.get(name), _foreign(project, name, program.key)
        action = menu.addAction(shown(f"{name}   (runs on {window._short_title(owner)})" if owner not in (None, uid)
                                      else f"{name}   ({other})" if other else name))
        action.setCheckable(True)
        action.setChecked(owner == uid)
        action.setEnabled(owner == uid or owner is None and not other)  # one folder for each board, so an edit never reaches two
        action.triggered.connect(lambda _on, name=name: _use(window, uid, name))
    for left, sketch in window._kept_sketches.items():
        action = menu.addAction(shown(sketch.sketch.label), lambda left=left: _use_kept(window, uid, left))
        action.setCheckable(True)
        action.setEnabled(language_of(sketch.sketch, program.key) in languages(program.key))
    menu.addSeparator()
    menu.addAction("New sketch…", lambda: _new(window, uid))
    menu.addAction("Add a sketch project…", lambda: _add(window, uid))
    rename = menu.addAction("Rename…", lambda: _rename(window, uid))
    rename.setEnabled(files.folder is not None)


def _foreign(project, name, board_key) -> str:
    """The language of a sketch that this board does not take, or nothing."""
    try:
        sketch = project.sketch_folder(name).sketch()
    except (OSError, ValueError):
        return ""  # choosing it tells what is wrong
    language = language_of(sketch, board_key)
    return "" if language in languages(board_key) else language.label


def start_in(window, uid, language) -> None:
    """Start the empty sketch of a new board in the language that was chosen for it."""
    program = window._programs[uid]
    files = program.sketch.files
    sketch = files.sketch()
    try:
        if sketch.text.strip() not in EMPTY or sketch.files:
            program.sketch.started()  # somebody wrote in it meanwhile, such as an assistant
        elif files.folder is None:
            window.set_board_sketch(uid, BoardSketch(new_sketch(language, sketch.label)))
        else:
            if language is not language_of(sketch, program.key):
                files.folder.become(new_sketch(language, sketch.label))
            window.set_board_sketch(uid, BoardSketch(files.folder.sketch(), files.folder))
    except (OSError, ValueError, RuntimeError) as exc:
        QMessageBox.warning(window, "Sketch language", str(exc))
    program.sketch.files.editor.setFocus()


def may_delete_board(window, uid) -> bool:
    """Warn before a board goes, and ask what becomes of its sketch. Returns whether the board can go."""
    files = window._programs[uid].sketch.files
    files.editor.sync()
    sketch, name = files.board_sketch(), files.sketch().label
    box = QMessageBox(QMessageBox.Icon.Warning, "Delete board", f"Delete {window.scene.boards[uid].title}?", parent=window)
    box.setInformativeText(f"It runs the sketch {name}. Keep the sketch, and another board can use it from the list on "
                           "its Sketch page.\n\nUndo brings the board back with its sketch.")
    keep = box.addButton("Keep the sketch", QMessageBox.ButtonRole.AcceptRole)
    drop = box.addButton("Delete both", QMessageBox.ButtonRole.DestructiveRole)
    box.setDefaultButton(keep)
    box.setEscapeButton(box.addButton(QMessageBox.StandardButton.Cancel))
    box.exec()
    chosen = box.clickedButton()
    box.deleteLater()
    if chosen is keep:
        if sketch.folder is None:
            window._kept_sketches[uid] = sketch
            return True
        try:
            sketch.folder.write(sketch.sketch)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(window, "Save sketch", str(exc))
            return False
        return True
    if chosen is drop:
        if sketch.folder is not None:
            window._dropped_sketches[uid] = sketch.folder, None
        return True
    return False


def came_back(window, uid) -> None:
    """Undo brought a board back, so its sketch is neither left over nor deleted any more."""
    window._kept_sketches.pop(uid, None)
    folder, place = window._dropped_sketches.pop(uid, (None, None))
    if place is not None and place.is_dir() and not folder.root.exists():
        try:
            place.rename(folder.root)
        except OSError:
            pass  # the next save writes its code again


def settle_left(window) -> None:
    """With a save: the sketches that were kept get a folder, and the deleted ones go to the project's bak folder."""
    project = window._folder
    for uid, left in tuple(window._kept_sketches.items()):
        project.add(left.sketch, left.origin)
        del window._kept_sketches[uid]
    used = {files.folder.root for files in window._sketch_files() if files.folder is not None}
    for uid, (folder, place) in tuple(window._dropped_sketches.items()):
        if place is None and folder.root not in used and folder.root.parent.parent == project.root and folder.root.is_dir():
            try:
                place = available_bak_name(ensure_bak_directory(project.root), folder.root.name)
                os.rename(folder.root, place)
            except OSError:
                continue  # in use: the next save tries again
            window._dropped_sketches[uid] = folder, place


def _use_kept(window, uid, left) -> None:
    if _leave(window, uid):
        window.set_board_sketch(uid, window._kept_sketches.pop(left))


def _is_untouched(folder: SketchFolder) -> bool:
    """Whether a sketch folder still holds nothing but the empty sketch that a new board gets."""
    try:
        return ([path.name for path in folder.root.iterdir()] == [folder.entry]
                and folder.root.name.startswith(DEFAULT_NAMES) and folder.read()[folder.entry].strip() in EMPTY)
    except (OSError, ValueError):
        return False


def drop_replaced(window) -> None:
    """After a save: an existing sketch took the place of a board's empty one, so that one goes."""
    used = {files.folder.root for files in window._sketch_files() if files.folder is not None}
    for program in window._programs.values():
        folder, program.replaced = program.replaced, None
        if folder is not None and folder.root not in used and _is_untouched(folder):
            try:
                (folder.root / folder.entry).unlink()
                folder.root.rmdir()
            except OSError:
                pass  # it only stays in the list


def _leave(window, uid) -> bool:
    """Save what the board runs now, before it takes another sketch."""
    files = window._programs[uid].sketch.files
    files.editor.sync()
    sketch = files.sketch()
    if files.folder is not None:
        try:
            files.folder.write(sketch)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(window, "Save sketch", str(exc))
            return False
        return True
    if files.origin is not None and sketch.digest() == files.origin.seen or sketch.text.strip() in EMPTY:
        return True
    buttons = QMessageBox.StandardButton
    return QMessageBox.question(window, "Replace this sketch?", f"{sketch.label} is not saved yet and will be lost. "
                                "Save the project first to keep it.",
                                buttons.Discard | buttons.Cancel, buttons.Cancel) == buttons.Discard


def _use(window, uid, name) -> None:
    files = window._programs[uid].sketch.files
    if files.folder is not None and files.folder.root.name == name:
        return
    try:
        folder = window._folder.sketch_folder(name)
        if _leave(window, uid):
            window.set_board_sketch(uid, BoardSketch(folder.sketch(), folder))
    except (OSError, ValueError) as exc:
        QMessageBox.warning(window, "Choose sketch", str(exc))


def _ask_name(window, title, text="") -> str:
    name, accepted = QInputDialog.getText(window, title, "Sketch name:", text=text)
    name = name.strip()
    if not accepted or not name:
        return ""
    if problem := sketch_name_problem(name):
        QMessageBox.warning(window, title, problem)
        return ""
    return name


class NewSketch(SheetDialog):
    """The name of a new sketch and its language, which starts with the one that the board's sketch has now."""

    def __init__(self, window, board_key, now):
        super().__init__(window)
        self.setWindowTitle("New sketch")
        self.setMinimumWidth(320)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)
        layout.addWidget(QLabel("Sketch name:"))
        self.name = QLineEdit("MySketch")
        self.name.setAccessibleName("Sketch name")
        self.name.selectAll()
        layout.addWidget(self.name)
        layout.addSpacing(4)
        layout.addWidget(QLabel("Language:"))
        self.choices = {}
        for language in languages(board_key):
            self.choices[language] = choice = QRadioButton(language.label)
            choice.setToolTip(language.about)
            choice.setChecked(language is now)
            layout.addWidget(choice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        create = buttons.button(QDialogButtonBox.StandardButton.Ok)
        create.setText("Create")
        create.setProperty("role", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addSpacing(4)
        layout.addWidget(buttons)

    def language(self):
        return next(language for language, choice in self.choices.items() if choice.isChecked())


def _new(window, uid) -> None:
    program = window._programs[uid]
    ask = NewSketch(window, program.key, language_of(program.sketch.files.sketch(), program.key))
    if not ask.exec() or not (name := ask.name.text().strip()):
        return
    if problem := sketch_name_problem(name):
        QMessageBox.warning(window, "New sketch", problem)
    elif _leave(window, uid):
        window.set_board_sketch(uid, BoardSketch(new_sketch(ask.language(), name)))


def _add(window, uid) -> None:
    from gui.projects import default_parent

    path, _ = QFileDialog.getOpenFileName(window, "Add a sketch project", default_parent(sketch=True),
                                          f"Sketches ({' '.join('*' + suffix for suffix in (*ENTRY_EXTENSIONS, C_MAIN))} "
                                          f"{PYTHON_MAIN});;All Python files (*{PYTHON})")
    if path and (problem := add_copy(window, uid, Path(path))):
        QMessageBox.warning(window, "Add a sketch project", problem)


def add_copy(window, uid, path: Path) -> str:
    """Give the board its own copy of a sketch. Returns why that did not work, or nothing."""
    try:
        origin = SketchFolder.open(path)
        if window._folder is not None and window._folder.root in origin.root.parents:
            return "That sketch is in this project already. Choose it from the list."
        key = window._programs[uid].key
        if (language := language_of(origin.sketch(), key)) not in languages(key):
            return f"{origin.root.name} is written in {language.label}. {window.scene.boards[uid].title} takes {names(key)}."
        if _leave(window, uid):
            left = window._programs[uid].sketch.files.folder
            window.set_board_sketch(uid, copied(origin))
            window._programs[uid].replaced = left if left is not None and _is_untouched(left) else None
    except (OSError, ValueError) as exc:
        return str(exc)
    return ""


def _rename(window, uid) -> None:
    files = window._programs[uid].sketch.files
    old = files.folder.root.name
    name = _ask_name(window, "Rename sketch", old)
    if name and name != old and (problem := window.rename_board_sketch(uid, name)):
        QMessageBox.warning(window, "Rename sketch", problem)
