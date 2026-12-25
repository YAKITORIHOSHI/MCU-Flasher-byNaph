"""Source-tab file actions: a new file from the + chip, and rename from a tab's menu.

Both ask the backend, which validates names, refuses changes during actions and
records them as the user's own edits. A deleted file is moved to the project's
hidden ``bak`` folder by the backend; nothing here removes data.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from main.qt.glass import GlassDialog
from main.qt.responsive import fit_dialog

# .S is assembly with preprocessing; .md is a Markdown note that never builds.
ALLOWED_EXTENSIONS = (".h", ".cpp", ".ino", ".hpp", ".c", ".S", ".txt", ".md")
MICROPYTHON_EXTENSIONS = (".py", ".txt", ".md")
# What each file type is, shown under its extension on the type tiles.
FILE_TYPES = {
    ".ino": "Arduino tab", ".c": "C source", ".cpp": "C++ source", ".h": "Header",
    ".hpp": "C++ header", ".S": "Assembly", ".md": "Markdown note", ".txt": "Text note", ".py": "Python module",
    ".html": "Web page", ".css": "Page style", ".js": "Page script",
}
# One row of tiles for each kind of file.
_TILE_ROWS = (("Code", (".ino", ".c", ".cpp", ".S", ".py")), ("Headers", (".h", ".hpp")),
              ("Web page", (".html", ".css", ".js")), ("Notes", (".md", ".txt")))
_INVALID_NAME_CHARACTERS = set('<>:"/\\|?*')


def split_requested_name(raw: str, extension: str, extensions=ALLOWED_EXTENSIONS) -> str:
    """The typed name keeps an extension it already has; otherwise the chosen one is added."""
    name = raw.strip()
    if name.lower().endswith(tuple(extension.lower() for extension in extensions)):
        return name
    return name + extension


def name_problem(name: str) -> str:
    stem = Path(name).stem
    if not name or not stem or stem.startswith("."):
        return "Enter a file name."
    if any(character in _INVALID_NAME_CHARACTERS or ord(character) < 32 for character in name):
        return "A file name cannot contain < > : \" / \\ | ? * or control characters."
    if name.endswith((" ", ".")):
        return "A file name cannot end with a space or a dot."
    return ""


def _tile_sheet() -> str:
    """The type tiles: the theme's liquid glass, with the chosen tile ringed in its accent."""
    from main.core.theme import Theme, get_palette
    from main.qt.theme import liquid_button_sheet
    mode = Theme.active_theme
    accent = get_palette(mode).get("CYAN", "#00d2ff")
    return (liquid_button_sheet(mode, "glass", radius=12, selector="QToolButton#file-type-tile",
                                font_size=11, padding="6px 4px")
            + f"QToolButton#file-type-tile:checked {{ border: 2px solid {accent}; }}"
            + "QLabel#new-file-destination { font-size: 11px; }")


class NewFileDialog(GlassDialog):
    """A type, then a name, for a new sketch file. The type is always chosen explicitly."""

    def __init__(self, backend, parent=None, *, default_extension: str = ".h", extensions=ALLOWED_EXTENSIONS):
        super().__init__(parent)
        self._backend = backend
        python = getattr(backend, "is_micropython", False) is True
        self._extensions = MICROPYTHON_EXTENSIONS if python else extensions
        self.created_path = ""
        self.setObjectName("new-file-dialog")
        self.setWindowTitle("New file")
        self.setModal(True)
        self.setStyleSheet(_tile_sheet())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        title = QLabel("New file", self)
        title.setProperty("role", "title")
        layout.addWidget(title)
        caption = QLabel("Choose a file type, then name it. MCU Flasher keeps each type in its own folder.", self)
        caption.setWordWrap(True)
        layout.addWidget(caption)

        tiles = QWidget(self)
        grid = QGridLayout(tiles)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        self.type_group = QButtonGroup(self)
        self.type_group.setExclusive(True)
        self.extension_buttons: dict[str, QToolButton] = {}
        rows = [(kind, [extension for extension in row if extension in self._extensions]) for kind, row in _TILE_ROWS]
        for index, (kind, row) in enumerate((kind, row) for kind, row in rows if row):
            grid.addWidget(QLabel(kind, tiles), index, 0)
            for column, extension in enumerate(row, 1):
                tile = QToolButton(tiles)
                tile.setObjectName("file-type-tile")
                tile.setCheckable(True)
                tile.setText(f"{extension}\n{FILE_TYPES[extension]}")
                tile.setAccessibleName(f"{FILE_TYPES[extension]} ({extension})")
                tile.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
                tile.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                tile.setMinimumSize(100, 50)
                tile.toggled.connect(self._update_destination)
                self.type_group.addButton(tile)
                self.extension_buttons[extension] = tile
                grid.addWidget(tile, index, column)
                grid.setColumnStretch(column, 1)
        layout.addWidget(tiles)

        row = QWidget(self)
        fields = QHBoxLayout(row)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(8)
        self.name_edit = QLineEdit(row)
        self.name_edit.setPlaceholderText("File name, e.g. sensors")
        self.name_edit.setAccessibleName("File name")
        self.name_edit.textChanged.connect(self._sync_extension_from_name)
        self.name_edit.returnPressed.connect(self._create)
        fields.addWidget(self.name_edit, 1)
        layout.addWidget(row)
        self.destination = QLabel("", self)
        self.destination.setObjectName("new-file-destination")
        self.destination.setWordWrap(True)
        layout.addWidget(self.destination)
        self.status = QLabel("", self)
        self.status.setWordWrap(True)
        self.status.setObjectName("new-file-status")
        self.status.hide()
        layout.addWidget(self.status)
        layout.addStretch()
        buttons = QDialogButtonBox(self)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        self.create_button = buttons.addButton("Create", QDialogButtonBox.ButtonRole.AcceptRole)
        self.create_button.setProperty("role", "primary")
        self.create_button.setDefault(True)
        buttons.accepted.connect(self._create)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        start = default_extension if default_extension in self.extension_buttons else next(iter(self.extension_buttons))
        self.extension_buttons[start].setChecked(True)
        layout.activate()  # as tall as its rows of tiles, whatever the font, so that none of them is ever squeezed
        room = self.minimumSizeHint()
        width = max(560, room.width())
        fit_dialog(self, (width, max(room.height(), layout.totalHeightForWidth(width))), room.toTuple())
        self.name_edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def selected_extension(self) -> str:
        return next((extension for extension, tile in self.extension_buttons.items() if tile.isChecked()),
                    self._extensions[0])

    def select_extension(self, extension: str) -> None:
        if extension in self.extension_buttons:
            self.extension_buttons[extension].setChecked(True)

    def _sync_extension_from_name(self, text: str) -> None:
        # A typed extension and the tiles never disagree about what will be created.
        typed = text.strip().lower()
        for extension in sorted(self._extensions, key=len, reverse=True):
            if typed.endswith(extension.lower()):
                self.select_extension(extension)
                for tile in self.extension_buttons.values():
                    tile.setEnabled(tile is self.extension_buttons[extension])
                self._update_destination()
                return
        for tile in self.extension_buttons.values():
            tile.setEnabled(True)
        self._update_destination()

    def requested_name(self) -> str:
        return split_requested_name(self.name_edit.text(), self.selected_extension(), self._extensions)

    def _update_destination(self, *_args) -> None:
        name = self.requested_name() if self.name_edit.text().strip() else f"name{self.selected_extension()}"
        folder = ""
        if getattr(self._backend, "is_micropython", False) is not True:
            from main.core.file_utils import ORGANIZED_FOLDERS, WEB_FOLDER
            suffix = Path(name).suffix.lower()
            folder = WEB_FOLDER if suffix in (".html", ".css", ".js") else ORGANIZED_FOLDERS.get(suffix, "")
        where = f"{folder}/{name}" if folder else name
        note = " It is a note: it is never compiled or uploaded." if Path(name).suffix.lower() in (".md", ".txt") else ""
        self.destination.setText(f"Creates {where} in the sketch folder.{note}")

    def _show_problem(self, message: str) -> None:
        from main.core.log_colors import glass_inks
        from main.core.theme import Theme
        self.status.setStyleSheet(f"color: {glass_inks(Theme.active_theme)['error']};")
        self.status.setText(message)
        self.status.show()

    def _create(self) -> None:
        name = self.requested_name()
        problem = name_problem(name)
        if problem:
            self._show_problem(problem)
            self.name_edit.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        result = self._backend.add_project_file(name, activate=True) if self._backend else {
            "success": False, "error": "No project is open."}
        if not result.get("success"):
            self._show_problem(str(result.get("error") or "The file could not be created."))
            return
        self.created_path = str(result.get("path", ""))
        self.accept()
