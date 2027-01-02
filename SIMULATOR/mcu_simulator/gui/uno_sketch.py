"""Edit and compile the sketch of a simulated board, in the languages that the board takes."""

from __future__ import annotations

import codecs
import os
import re
import shutil
import signal
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from itertools import chain, count
from pathlib import Path

from PySide6.QtCore import QPoint, QProcess, QProcessEnvironment, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QIcon, QTextCursor
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
                               QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from gui import theme
from gui.board_tabs import BoardTabs
from gui.build_cache import Firmware, Workspace
from gui.code_editor import CodeEditor
from gui.languages import ARDUINO, C, MICROBIT_CPP, Language, language_of, languages, names
from gui.sketch_project import C_MAIN, ENTRY_EXTENSIONS, PYTHON, PYTHON_MAIN, BoardSketch, Sketch, is_web_bundle_file
from gui.web_bundle import add_web_bundle, web_files
from main.core import secret_keys
from main.core.file_utils import ORGANIZED_FOLDERS, WEB_FOLDER, get_sketch_files_fast, is_app_instruction_note
from main.core.sketch_project import duplicate_main_message, python_source_tree
from main.qt.combo_popup import GlassMenu
from main.qt.icons import icon
from sim import esp_link, host, micropython
from sim.boards import CHIP_BOARDS
from sim.esp32 import ESP_BOARDS
from sim.firmware import FirmwareError
from sim.power import ATTINYS, MICROBITS

EMPTY_SKETCH = ARDUINO.empty


def new_sketch(language: Language, name: str) -> Sketch:
    """An empty sketch called ``name``."""
    if language.main == PYTHON_MAIN:
        return Sketch(language.empty, PYTHON_MAIN, title=name)
    return Sketch(language.empty, name + language.main)


def empty_sketch(board_key, taken=()) -> Sketch:
    """What a new board runs, named after the board: Arduino-UNO-R3.ino, or ESP32-S3-2.ino when ``taken`` has the first."""
    board, taken = ESP_BOARDS.get(board_key), {name.casefold() for name in taken}
    name = (board.label.replace(" ", "-") if board else "Arduino-UNO-R3" if board_key == "uno" else
            "micro-bit" if board_key in MICROBITS else CHIP_BOARDS[board_key].board_name)
    names = chain((name,), (f"{name}-{number}" for number in count(2)))
    return Sketch(EMPTY_SKETCH, next(name for name in names if name.casefold() not in taken) + ".ino")


RADIO_FILE = "src/mcu_simulator/link.c"
ROOMY = ",PartitionScheme=huge_app"  # Arduino CLI cannot join --board-options to a board that has options already
# The core's own link options without the one that warns about sections at every build.
MICROBIT_LINK = "-mcpu={build.mcu} -mthumb -Wl,--cref -Wl,--check-sections -Wl,--gc-sections -Wl,--unresolved-symbols=report-all"


@dataclass(frozen=True)
class _CompileSource(Sketch):
    key_digest: str | None = ""


    @classmethod
    def of(cls, sketch: Sketch, key_digest) -> "_CompileSource":
        return cls(sketch.text, sketch.name, sketch.files, sketch.title, key_digest)


@dataclass(frozen=True)
class BuiltSketch:
    path: Path
    source: Sketch
    storage: tempfile.TemporaryDirectory


def _shared_arduino_inputs() -> tuple[Path | None, Path]:
    from src.modules.bootstrap_board_coverage import board_download_dir

    configured = board_download_dir()
    for shared in dict.fromkeys((configured, Path.home() / "_MCUFlasherByNaph_src")):
        boards = shared / "Boards"
        versions = {}
        for core in (*boards.glob("avr-*"), boards / "avr",
                     *boards.glob("packages/arduino/hardware/avr/*")):
            platform, definitions = core / "platform.txt", core / "boards.txt"
            if not (platform.is_file() and definitions.is_file()):
                continue
            version = re.search(r"^version=(\d+(?:\.\d+)*)\s*$", platform.read_text(encoding="utf-8"), re.M)
            if version and "uno.build.mcu=atmega328p" in definitions.read_text(encoding="utf-8-sig").splitlines():
                versions[core] = tuple(map(int, version[1].split(".")))
        if versions:
            libraries = configured / "Libs"
            if not libraries.is_dir() and (shared / "Libs").is_dir():
                libraries = shared / "Libs"
            return max(versions, key=lambda core: (versions[core], core.name)), libraries
    return None, configured / "Libs"


FILE_ICONS = Path(__file__).resolve().parents[3] / "src" / "assets" / "icons" / "sketch_files"
# The owner's file pictures, by the types MCU Flasher shows each one for.
ICON_NAMES = {".ino": "ino", ".pde": "ino", ".c": "cpp", ".cpp": "cpp", ".h": "h", ".hpp": "h", ".hh": "h",
              ".html": "html", ".htm": "html", ".css": "css", ".js": "js"}
NEW_FILE_TYPES = (".h", ".cpp", ".ino", ".hpp", ".c", ".S", ".txt", ".md", ".html", ".css", ".js")


def _file_home(name: str, python: bool = False) -> str:
    """Where a new file goes: each kind of source in its own folder, as MCU Flasher keeps them. Python modules stay
    beside main.py."""
    suffix = Path(name).suffix.lower()
    if python and suffix == PYTHON:
        return name
    folder = WEB_FOLDER if suffix in (".html", ".css", ".js") else ORGANIZED_FOLDERS.get(suffix)
    return f"{folder}/{name}" if folder else name


class SketchFiles(QWidget):
    """The Sketch page's editor: one tab for each file, as in MCU Flasher."""

    edited = Signal()
    secret_keys_requested = Signal(object)

    def __init__(self, label, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        self.label = label
        self.folder = None      # the SketchFolder these files are saved in, if there is one
        self.origin = None      # the SketchFolder outside the project that they were copied from
        self._name, self._title = "Blink.ino", ""
        self._current = self._name
        self._texts = {self._name: ""}   # each file as it was opened
        self._editors = {}      # file -> (its editor, the text it showed when it was opened)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.tabs = BoardTabs(self, name="sim-file-tabs", label="Sketch files")
        self.tabs.setViewportMargins(0, 0, 0, 0)
        self.bar = self.tabs.bar
        self.bar.currentChanged.connect(self._tab_changed)
        self.bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.bar.customContextMenuRequested.connect(self._show_menu)
        row.addWidget(self.tabs, 1)
        self.preview_button = QPushButton("Preview", self)
        self.preview_button.setProperty("look", "quiet")
        self.preview_button.setCheckable(True)
        self.preview_button.setToolTip("Switch this Markdown file between its source and a formatted view")
        self.preview_button.toggled.connect(self._preview)
        self.preview_button.hide()
        row.addWidget(self.preview_button, 0, Qt.AlignmentFlag.AlignTop)
        self.add_button = QToolButton(self)
        self.add_button.setAutoRaise(True)
        self.add_button.setToolTip("New file")
        self.add_button.setAccessibleName("New sketch file")
        self.add_button.clicked.connect(self._new_file)
        row.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.secret_button = QPushButton(self)  # the key alone, as MCU Flasher shows it in a narrow editor
        self.secret_button.setObjectName("tab-secrets")
        self.secret_button.setAccessibleName("Secret Keys")
        self.secret_button.setToolTip("Secret Keys")
        self.secret_button.setFixedSize(26, 26)
        self.secret_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.secret_button.clicked.connect(lambda: self.secret_keys_requested.emit(self.sketch_dir_path))
        row.addWidget(self.secret_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(row)
        self._stack = QStackedWidget(self)
        layout.addWidget(self._stack, 1)
        self._marks = QTimer(self)
        self._marks.setSingleShot(True)
        self._marks.setInterval(250)
        self._marks.timeout.connect(self.mark_tabs)
        self._list_files()

    # ── what the sketch holds ────────────────────────────────────────────────
    @property
    def editor(self) -> CodeEditor:
        return self._editors[self._current][0]

    @property
    def is_micropython(self) -> bool:
        """For MCU Flasher's New file window."""
        return self._name == PYTHON_MAIN

    @property
    def sketch_dir_path(self) -> Path | None:
        place = self.folder or self.origin
        return place.root if place is not None else None

    def _file(self, name) -> str:
        editor, opened = self._editors.get(name, (None, ""))
        if editor is None:
            return self._texts[name]
        text = editor.toPlainText()  # Qt turns a few characters into others, so an untouched file keeps its own text
        return self._texts[name] if text == opened else text

    def sketch(self) -> Sketch:
        files = {name: self._file(name) for name in self._texts}
        return Sketch(files.pop(self._name), self._name, files, self._title)

    def board_sketch(self) -> BoardSketch:
        return BoardSketch(self.sketch(), self.folder, self.origin)

    def open(self, sketch: Sketch, folder=None, origin=None) -> None:
        self.folder, self.origin = folder, origin
        self._name = self._current = sketch.name
        self._title = sketch.title
        for name in tuple(self._editors):
            self._close(name)
        self._texts = sketch.all()
        self._list_files()

    def update_files(self, sketch: Sketch) -> None:
        """Take the files another app changed, without touching the others' undo steps and cursors."""
        files = sketch.all()
        for name in tuple(self._texts):
            if name not in files:
                self._close(name)
                del self._texts[name]
        for name, text in files.items():
            if name not in self._texts or self._file(name) != text:
                self._texts[name] = text
                if name in self._editors:
                    editor = self._editors[name][0]
                    editor.setPlainText(text)
                    self._editors[name] = editor, editor.toPlainText()
        self._list_files()
        self.edited.emit()

    def move_to(self, folder) -> None:
        """The sketch now has its own folder, which names its main file."""
        new = lambda name: folder.entry if name == self._name else name
        self._texts = {new(name): text for name, text in self._texts.items()}
        self._editors = {new(name): row for name, row in self._editors.items()}
        self._current, self._name, self._title, self.folder = new(self._current), folder.entry, folder.title, folder
        self._list_files()

    def _close(self, name) -> None:
        editor, _opened = self._editors.pop(name, (None, ""))
        if editor is not None:
            self._stack.removeWidget(editor)
            editor.hide()
            editor.setParent(None)
            editor.deleteLater()

    # ── the tabs ─────────────────────────────────────────────────────────────
    def _list_files(self) -> None:
        if self._current not in self._texts:
            self._current = self._name
        names = [self._name, *sorted((name for name in self._texts if name != self._name),
                                     key=lambda name: (Path(name).suffix.lower() not in ENTRY_EXTENSIONS, name.casefold()))]
        web = [name for name in names if is_web_bundle_file(name)]
        if web:
            names = [name for name in names if not is_web_bundle_file(name)] + [None, *web]
        with QSignalBlocker(self.bar):
            while self.bar.count():
                self.bar.removeTab(0)
            for name in names:
                index = self.bar.addTab(Path(name).name if name is not None else "")
                if name is None:
                    self.bar.setTabEnabled(index, False)
                    self.bar.setTabToolTip(index, "Web Bundle files")
                    self.bar.setAccessibleTabName(index, "Web Bundle files")
                else:
                    self.bar.setTabData(index, name)
        self.mark_tabs()
        self._show(self._current)

    def mark_tabs(self) -> None:
        mains = self.sketch().mains()
        for index in range(self.bar.count()):
            name = self.bar.tabData(index)
            if name is None:
                continue
            unsaved = self.folder is not None and not self.folder.saved(name, self._file(name))
            title = Path(name).name + (" •" if unsaved else "")
            if self.bar.tabText(index) != title:
                self.bar.setTabText(index, title)
            duplicate = len(mains) > 1 and name in mains
            self.bar.setTabToolTip(index, duplicate_main_message(mains) if duplicate else
                                   name + (" (not saved)" if unsaved else ""))
            self.bar.setTabIcon(index, icon("error", theme.danger_color(), size=15) if duplicate else self._picture(name))
        self.tabs.fit()

    @staticmethod
    def _picture(name) -> QIcon:
        shade = "light" if theme.glass_is_light() else "dark"
        return QIcon(str(FILE_ICONS / shade / f"{ICON_NAMES.get(Path(name).suffix.lower(), 'txt')}.svg"))

    def _tab_changed(self, index) -> None:
        if index >= 0 and (name := self.bar.tabData(index)) is not None:
            self._show(name)

    def _show(self, name) -> None:
        self._current = name
        if name not in self._editors:
            editor = CodeEditor(name=name)
            editor.setObjectName("sim-sketch-editor")
            main = name == self._name
            editor.setAccessibleName(f"{self.label} sketch source" if main else f"{self.label} sketch file {name}")
            editor.setPlainText(self._texts[name])
            self._editors[name] = editor, editor.toPlainText()
            editor.textChanged.connect(self._typed)
            self._stack.addWidget(editor)
        editor = self._editors[name][0]
        self._stack.setCurrentWidget(editor)
        with QSignalBlocker(self.bar), QSignalBlocker(self.preview_button):
            self.bar.setCurrentIndex(next(i for i in range(self.bar.count()) if self.bar.tabData(i) == name))
            self.preview_button.setVisible(editor.language == "markdown")
            self.preview_button.setChecked(editor.preview)
            self.preview_button.setText("Edit" if editor.preview else "Preview")
        self.tabs.reveal(self.bar.currentIndex())

    def show_file(self, name) -> bool:
        if name not in self._texts:
            return False
        self._show(name)
        return True

    def _typed(self) -> None:
        self._marks.start()
        self.edited.emit()

    def _preview(self, on) -> None:
        self.editor.set_preview(on)
        self.preview_button.setText("Edit" if on else "Preview")

    def refresh_theme(self) -> None:
        from main.qt.theme import glass_tokens, liquid_button_sheet

        rim = glass_tokens(theme.Theme.active_theme)["rim"]
        self.bar.setStyleSheet(f"QTabBar#sim-file-tabs::tab:disabled {{ background: {rim}; width: 1px; "
                               "border: none; border-radius: 0; padding: 0; margin: 4px; }")
        self.add_button.setIcon(icon("add", theme.accent(), size=16))
        self.secret_button.setIcon(icon("key", theme.danger_color(), size=14))
        self.secret_button.setStyleSheet(liquid_button_sheet(theme.Theme.active_theme, "glass", radius=13,
                                                             padding="0"))
        for editor, _opened in self._editors.values():
            editor.refresh_theme()
        self.mark_tabs()

    # ── new, renamed and deleted files ───────────────────────────────────────
    def _new_file(self) -> None:
        from main.qt.new_file_dialog import NewFileDialog

        dialog = NewFileDialog(self, self.window(), extensions=tuple(
            kind for kind in NEW_FILE_TYPES if not (kind == ".ino" and self._name.endswith(C_MAIN))))
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def _taken(self, name, but=None) -> bool:
        return any(Path(other).name.casefold() == Path(name).name.casefold() for other in self._texts if other != but)

    def add_project_file(self, filename: str, *, activate=True) -> dict:
        """The New file window's request. A sketch in a folder gets the file on disk at once, as in MCU Flasher."""
        if "/" in filename:
            return {"success": False, "error": "Enter a file name, not a folder."}
        name = _file_home(filename.strip(), self.is_micropython)
        suffix = Path(name).suffix.lower()
        text = "#pragma once\n" if suffix in (".h", ".hpp") else f"# {Path(name).stem}\n" if suffix == ".md" else ""
        if self._taken(name):
            return {"success": False, "error": f"File '{Path(name).name}' already exists."}
        try:
            Sketch("", self._name, {name: text})
            if self.folder is not None:
                self.folder.add(name, text)
        except (OSError, ValueError, RuntimeError) as exc:
            return {"success": False, "error": str(exc)}
        self._texts[name] = text
        if activate:
            self._current = name
        self._list_files()
        self.edited.emit()
        return {"success": True, "path": name}

    def rename_file(self, old: str, filename: str) -> str:
        """Rename a file and keep what is typed in it. Returns why it could not be done, or nothing."""
        filename = filename.strip()
        if "/" in filename or filename in (".", ".."):
            return "Enter a file name, not a folder."
        new = Path(old).with_name(filename).as_posix()
        if Path(new).suffix.lower() != Path(old).suffix.lower():
            new = _file_home(filename, self.is_micropython)
        if new == old:
            return ""
        if self._taken(new, but=old):
            return f"File '{Path(new).name}' already exists."
        try:
            Sketch("", self._name, {new: ""})
            text = self._file(old)
            if self.folder is not None:
                self.folder.rename(old, new)
        except (OSError, ValueError, RuntimeError) as exc:
            return str(exc)
        self._close(old)
        del self._texts[old]
        self._texts[new] = text
        self._current = new
        self._list_files()
        self.edited.emit()
        return ""

    def delete_file(self, name: str) -> str:
        try:
            if self.folder is not None and (self.folder.root / name).is_file():
                self.folder.delete(name)
        except OSError as exc:
            return str(exc)
        self._close(name)
        del self._texts[name]
        self._list_files()
        self.edited.emit()
        return ""

    def _show_menu(self, position) -> None:
        index = self.bar.tabAt(position)
        if index < 0 or (name := self.bar.tabData(index)) is None:
            return
        menu = GlassMenu(self)
        rename, delete = menu.addAction("Rename…"), menu.addAction("Delete…")
        for action in (rename, delete):  # the main sketch names its folder, so the project window renames both
            action.setEnabled(name != self._name)
        chosen = menu.exec(self.bar.mapToGlobal(position))
        menu.deleteLater()
        problem = ""
        if chosen is rename:
            new, accepted = QInputDialog.getText(self, "Rename file", f"New name for {Path(name).name}:",
                                                 text=Path(name).name)
            problem = self.rename_file(name, new) if accepted and new.strip() else ""
        elif chosen is delete:
            kept = ("It moves to the hidden bak folder in the sketch." if self.folder is not None
                    else "This sketch has no folder yet, so the file cannot be brought back.")
            buttons = QMessageBox.StandardButton
            if QMessageBox.question(self, "Delete file", f"Delete {Path(name).name}? {kept}",
                                    buttons.Yes | buttons.Cancel, buttons.Cancel) == buttons.Yes:
                problem = self.delete_file(name)
        if problem:
            QMessageBox.warning(self, "Sketch files", problem)


class SketchChoice(QComboBox):
    """Looks like the app's other dropdowns, and opens a menu as wide as itself."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._menu, self._closed = GlassMenu(self), 0.0
        self._menu.aboutToHide.connect(self._menu_closed)
        self.setMinimumContentsLength(1)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)

    def menu(self) -> GlassMenu:
        return self._menu

    def text(self) -> str:
        return self.currentText()

    def setText(self, name: str) -> None:  # noqa: N802
        self.clear()
        self.addItem(name)

    def _menu_closed(self) -> None:
        self._closed = time.monotonic() if self.rect().contains(self.mapFromGlobal(QCursor.pos())) else 0.0

    def showPopup(self) -> None:  # noqa: N802
        if time.monotonic() - self._closed < .2:
            return  # Qt sends the click that closed the menu to this box again
        self._menu.setFixedWidth(self.width())
        self._menu.popup(self.mapToGlobal(QPoint(0, self.height())))


class StartPage(QWidget):
    """What a new board's Sketch page asks first: the language of its sketch."""

    chosen = Signal(object)

    def __init__(self, board_name, choices, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(6)
        layout.addStretch(1)
        title = QLabel(f"Choose a language for the {board_name}")
        title.setProperty("role", "title")
        title.setWordWrap(True)
        layout.addWidget(title)
        self.buttons = {}
        for language in choices:
            layout.addSpacing(8)
            self.buttons[language] = button = QPushButton(language.label)
            if language is choices[0]:
                button.setProperty("look", "key")
            button.setMinimumHeight(34)
            button.clicked.connect(lambda _on=False, language=language: self.chosen.emit(language))
            layout.addWidget(button)
            about = QLabel(language.about + ".")
            about.setProperty("simRole", "muted")
            about.setWordWrap(True)
            layout.addWidget(about)
        layout.addSpacing(10)
        hint = QLabel("For a sketch that you have already, open the list above.")
        hint.setProperty("simRole", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(2)


class ArduinoSketchPanel(QWidget):
    firmware_ready = Signal(str)
    compiling = Signal(bool)
    upload_requested = Signal()
    named = Signal()  # the board has another sketch, or its sketch another name
    language_chosen = Signal(object)

    def __init__(self, parent=None, *, board_key="uno"):
        super().__init__(parent)
        self.board_key = board_key
        self.board = ESP_BOARDS.get(board_key)
        self.attiny = board_key if board_key in ATTINYS else None
        self.microbit = board_key in MICROBITS
        self.board_name = self.board.label if self.board else CHIP_BOARDS[board_key].board_name
        theme.no_background(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(8)
        self.sketch_button = SketchChoice()
        self.sketch_button.setToolTip("The sketch this board runs. Choose another, start a new one, or add a sketch project.")
        self.language_label = QLabel()
        self.language_label.setProperty("simRole", "muted")
        choices = QHBoxLayout()
        choices.setSpacing(8)
        choices.addWidget(self.sketch_button, 1)
        choices.addWidget(self.language_label)
        layout.addLayout(choices)
        self.files = SketchFiles(self.board_name, self)
        self.files.refresh_theme()
        self.files.edited.connect(self._edited)
        self.start_page = StartPage(self.board_name, languages(board_key))
        self.start_page.chosen.connect(self.language_chosen)
        self._pages = QStackedWidget()
        self._pages.addWidget(self.files)
        self._pages.addWidget(self.start_page)
        layout.addWidget(self._pages, 1)

        self.compile_button = QPushButton("Compile && Upload")
        self.compile_button.setProperty("look", "key")
        self.compile_button.setAccessibleName(f"Compile and upload the {self.board_name} sketch")
        self.compile_button.setToolTip(
            "Compile this sketch and write it into the chip, through the Arduino Uno with the ArduinoISP sketch." if self.attiny else
            "Compile this sketch and load it onto this board. A running simulation keeps going, and only this board restarts.")
        self.compile_button.clicked.connect(self.upload_requested)
        layout.addWidget(self.compile_button)

        self.console = QPlainTextEdit()
        self.console.setObjectName("build-console")
        self.console.setAccessibleName("Arduino CLI build output")
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(1500)
        self.console.setFont(theme.mono_font(9))
        self.console.setPlaceholderText("Arduino CLI build output appears here.")
        self.build_page = QWidget()  # the window shows it on the board's own Build page
        theme.no_background(self.build_page)
        build = QVBoxLayout(self.build_page)
        build.setContentsMargins(10, 8, 10, 10)
        build.setSpacing(8)
        head = QHBoxLayout()
        title = QLabel(f"Build Console of the {self.board_name}")
        title.setProperty("simRole", "section")
        head.addWidget(title)
        head.addStretch(1)
        clear = QPushButton("Clear")
        clear.setObjectName("btn-clear-console")
        clear.clicked.connect(self.console.clear)
        head.addWidget(clear)
        build.addLayout(head)
        build.addWidget(self.console, 1)

        self._scratch = None
        self._key_digest = ""
        self._retried = False
        self._roomy = ""  # the sketch that needs more room than the usual partitions give a program
        self._workspace = None
        self._stored = None
        self._report = ""
        self._compile_source = None
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._process_group = os.name == "posix" and hasattr(QProcess, "UnixProcessParameters")
        if self._process_group:
            params = QProcess.UnixProcessParameters()
            params.flags = QProcess.UnixProcessFlag.CreateNewSession
            self._process.setUnixProcessParameters(params)
        self._process.readyReadStandardOutput.connect(self._read_output)
        self._process.finished.connect(self._finished)
        self._process.errorOccurred.connect(self._process_error)
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.timeout.connect(self._timed_out)

    @property
    def editor(self) -> CodeEditor:
        """The open file's editor."""
        return self.files.editor

    def refresh_theme(self) -> None:
        self.files.refresh_theme()

    def current_sketch(self) -> Sketch:
        return self.files.sketch()

    def current_code(self) -> _CompileSource:
        """The part of the sketch a build depends on."""
        source = self.files.sketch().code()
        return _CompileSource.of(source, self._key_digest)

    def _read_build_keys(self, source: Sketch) -> tuple[dict, str]:
        try:
            with tempfile.TemporaryDirectory(prefix="mcu-sim-key-sources-") as directory:
                root = Path(directory)

                def paths():
                    # The shared store opens source files only when a key store exists.
                    sketch = source.stage(root)
                    yield from (path for path in get_sketch_files_fast(sketch, strict=True)
                                if not is_app_instruction_note(path))

                values = secret_keys.build_values(self.files.sketch_dir_path or root, paths())
            return values, secret_keys.digest(values)
        except secret_keys.SecretKeyError as exc:
            raise ValueError(str(exc)) from None
        except Exception:
            raise ValueError("Could not read Secret Keys.") from None

    def refresh_key_digest(self) -> None:
        """Check for key edits before deciding whether a board can reuse its build."""
        try:
            _, self._key_digest = self._read_build_keys(self.current_code())
        except ValueError:
            self._key_digest = None  # An unreadable store must not make an old build look current.

    @property
    def unstarted(self) -> bool:
        """The board is new, and its page still asks for the language of its sketch."""
        return self._pages.currentWidget() is self.start_page

    def started(self) -> None:
        """Show the sketch: its language is chosen, or somebody wrote in it or ran it, and then it is what it holds."""
        self._pages.setCurrentWidget(self.files)
        self.show_language()

    def board_sketch(self) -> BoardSketch:
        return replace(self.files.board_sketch(), unstarted=self.unstarted)

    def _edited(self) -> None:
        if self.unstarted:
            self.started()
        elif self.microbit:
            self.show_language()

    def set_sketch(self, sketch: Sketch, folder=None, origin=None, unstarted=False) -> None:
        self.cancel()
        self._key_digest = ""
        self.files.open(sketch, folder, origin)
        self._pages.setCurrentWidget(self.start_page if unstarted else self.files)
        self.console.clear()
        self.show_name()

    def show_name(self) -> None:
        sketch = self.files.sketch()
        self.sketch_button.setText(sketch.label)
        self.sketch_button.setAccessibleName(f"Sketch of the {self.board_name}: {sketch.label}")
        self.show_language()
        self.named.emit()

    def show_language(self) -> None:
        """A sketch for the micro:bit is in its own C++ as soon as it includes MicroBit.h."""
        label = language_of(self.files.sketch(), self.board_key).label
        self.language_label.setText("" if self.unstarted else label)
        self.language_label.setHidden(self.unstarted)
        self.language_label.setAccessibleName(f"Language of the sketch on the {self.board_name}: {label}")

    def keep_build(self, path: str) -> BuiltSketch:
        storage, self._scratch = self._scratch, None
        return BuiltSketch(Path(path), self._compile_source, storage)

    def compile_sketch(self, jobs: int = 2) -> None:
        if self._scratch is not None or self._process.state() != QProcess.ProcessState.NotRunning:
            return
        self.started()
        self.compile_button.setEnabled(False)
        self.compiling.emit(True)
        self.console.clear()
        self._decoder.reset()
        self._report, self._retried = "", False
        source = self.current_code()
        if self._roomy != source.name:
            self._roomy = ""
        mains = source.mains()
        if not source.text.strip() or len(mains) > 1:
            self.console.setPlainText(duplicate_main_message(mains) if len(mains) > 1
                                      else "Enter a sketch before compiling.")
            self._release()
            return
        language = language_of(source, self.board_key)
        if language not in languages(self.board_key):
            self.console.setPlainText(f"This sketch is written in {language.label}. The {self.board_name} takes "
                                      f"{names(self.board_key)}.")
            self._release()
            return
        if source.is_python:
            self._build_python(source)
            return
        override = os.environ.get("MCU_SIM_ARDUINO_CLI")
        program = shutil.which(override) if override else host.arduino_cli()
        if program is None:
            self.console.setPlainText("Arduino CLI is missing. " + host.SETUP_HINT)
            self._release()
            return
        program = str(Path(program).resolve())
        env = QProcessEnvironment.systemEnvironment()
        # A private toolchain counts only when its avr-gcc runs on this OS (the folder may be shared with a VM).
        data = host.esp_arduino_data() if self.board else host.avr_data()
        if not env.value("ARDUINO_DIRECTORIES_DATA") and data is not None:
            env.insert("ARDUINO_DIRECTORIES_DATA", str(data))
        if self.board and not env.value("ARDUINO_DIRECTORIES_DATA"):
            self._append("The ESP32 compiler is not installed. Close MCU Simulator, start it again and choose "
                         "Install ESP32 compiler in the setup window.\n")
            self._release()
            return
        tiny = host.attiny_core() if self.attiny else None
        nordic = (host.microbit_runtime() if language is MICROBIT_CPP else host.microbit_core()) if self.microbit else None
        if self.attiny and tiny is None or self.microbit and nordic is None:
            self._append(f"The {'ATtiny' if self.attiny else 'micro:bit'} compiler is missing. {host.SETUP_HINT}\n")
            self._release()
            return

        try:
            values, self._key_digest = self._read_build_keys(source)
        except ValueError as exc:
            self._key_digest = None
            self.console.setPlainText(str(exc))
            self._release()
            return
        source = replace(source, key_digest=self._key_digest)
        secret_flags = ""
        try:
            core, libraries = _shared_arduino_inputs()
            collections = [libraries]
            for folder in dict.fromkeys((data, host.avr_data())):
                if folder is not None:
                    collections.append(folder.parent / "user" / "libraries")
            collections = [folder for folder in collections if folder.is_dir()]
            if self.board:
                fqbn = self.board.fqbn
                core_source = env.value("ARDUINO_DIRECTORIES_DATA")
                platforms = Path(core_source).glob("packages/esp32/hardware/esp32/*")
            elif tiny:
                fqbn = f"ATTinyCore:avr:attinyx5:chip={self.attiny[-2:]},clock=16pll"
                core, core_source, platforms = None, str(tiny), [tiny]
            elif nordic:
                fqbn = "dal:dal:microbit" if language is MICROBIT_CPP else "sandeepmistry:nRF5:BBCmicrobit:softdevice=none"
                core, core_source, platforms = None, str(nordic), [nordic]
            else:
                fqbn = "arduino:avr:uno"
                core_source = str(core) if core is not None else "Arduino CLI's Arduino AVR Boards"
                platforms = ([core] if core is not None else
                             data.glob("packages/arduino/hardware/avr/*") if data is not None else [])
            library_sources = ", ".join(map(str, collections)) or "None found"
            self._append(f"Compiling for {self.board_name}…\nBoard core: {core_source}\n"
                         f"Libraries: {library_sources}\n\n")
            # Recoloring can advance the document revision, so compare the actual build input.
            self._compile_source = source
            if self.board:  # the simulated radio is a part of the program
                source = replace(source, files={**source.files, RADIO_FILE: esp_link.sources(self.board.camera is not None)})
            elif language is C:  # Arduino CLI wants a .ino, and the main() of the .c takes the place of Arduino's own
                source = replace(source, name=f"{source.label}.ino", text=f"// {source.name} has the main() of this sketch.\n",
                                 files={**source.files, source.name: source.text})
            # Windows keeps a file while a stopped compiler still ends, so a leftover must not be an error.
            self._scratch = tempfile.TemporaryDirectory(prefix="mcu-sim-sketch-", ignore_cleanup_errors=True)
            root = Path(self._scratch.name)
            self._stored = Firmware(source, fqbn, [Path(program), *(
                folder / name for folder in sorted(platforms)
                for name in ("platform.txt", "platform.local.txt", "boards.txt"))], collections,
                key_digest=source.key_digest)
            image = root / self._firmware_name()
            if (report := self._stored.restore(image)) is not None:
                self._append(f"{report.strip()}\n\nThis sketch was already compiled, so that build is used.\n")
                self._add_web_bundle(image)
                self.firmware_ready.emit(str(image))
                self._release()
                return

            # Compiler options in build_opt.h also change the board core, so such a sketch builds from scratch.
            if self.board and "build_opt.h" not in source.files:
                self._workspace = Workspace.claim(self.board.target.partition(":")[0] or self.board.machine)
            if self._workspace is not None:
                root = self._workspace.path
                sketch = self._workspace.stage(source)
                (root / "build" / self._firmware_name()).unlink(missing_ok=True)
            else:
                sketch = source.stage(root)
            if mark := secret_keys.write_header(root, values):
                secret_flags = f'-include "{(root / secret_keys.HEADER).as_posix()}" {mark}'
            hardware = root / "sketchbook/hardware/arduino/avr"
            if core is not None and self.board is None and not host.WINDOWS:
                hardware.parent.mkdir(parents=True)
                hardware.symlink_to(core.resolve(), target_is_directory=True)
            config = root / "arduino-cli.json"
            config.write_text("{}", encoding="utf-8")
        except (OSError, ValueError, RecursionError, secret_keys.SecretKeyError) as exc:
            self._release()
            self.console.setPlainText(f"Could not prepare the sketch. {exc}")
            return

        env.insert("ARDUINO_DIRECTORIES_USER", str(root / "sketchbook"))
        env.insert("ARDUINO_DIRECTORIES_DOWNLOADS", str(root / "downloads"))
        env.insert("ARDUINO_DIRECTORIES_BUILTIN_LIBRARIES", str(root / "builtin-libraries"))
        env.insert("ARDUINO_BUILD_CACHE_PATH", str(root / "cache"))
        env.insert("ARDUINO_UPDATER_ENABLE_NOTIFICATION", "false")
        if not host.WINDOWS:
            env.insert("PYTHONPATH", str(host.PYSERIAL))
            # The ESP32 tools run "python3": the simulator's own, never another one on the PATH.
            env.insert("PATH", str(Path(sys.executable).parent) + os.pathsep + env.value("PATH"))
        if host.WINDOWS:
            # Arduino's ctags picks the same temporary file name in two builds at once, and then one of them fails.
            for name in ("TEMP", "TMP"):
                env.insert(name, self._scratch.name)
        self._process.setProcessEnvironment(env)
        self._process.setWorkingDirectory(str(sketch))
        # An ESP32's first build with WiFi and Bluetooth takes minutes on a slow computer.
        self._deadline.start(900_000 if self.board else 180_000)
        arguments = ["compile", "--config-file", str(config), "--fqbn", fqbn + ROOMY * bool(self._roomy),
                     "--jobs", str(jobs), "--no-color", "--build-path", str(root / "build")]
        if secret_flags:
            for language in ("cpp", "c"):
                arguments.extend(("--build-property", f"compiler.{language}.extra_flags={secret_flags}"))
        if self.board:
            arguments.extend(("--build-property", f"build.extra_libs={esp_link.linker_options(has_camera=self.board.camera is not None)}"))
            if self.board.target and self.board.machine == "esp32s3":  # Serial is the port that the emulator has, not the chip's own USB
                arguments.extend(("--build-property", "build.cdc_on_boot=0"))
        if nordic:
            arguments.extend(("--build-property", f"compiler.path={host.arm_gcc().parent.as_posix()}/"))
            if language is not MICROBIT_CPP:
                arguments.extend(("--build-property", f"compiler.ldflags={MICROBIT_LINK}"))
        # Arduino CLI prefers an installed Servo to the one that ATTinyCore has for its own timers.
        own = [("--library", folder) for folder in sorted(tiny.glob("libraries/*"))
               if any((collection / folder.name).is_dir() for collection in collections)] if tiny else []
        for option, folder in (*own, *(("--libraries", folder) for folder in collections)):
            path = str(folder)
            arguments.extend((option, '"' + path.replace('"', '""') + '"' if "," in path else path))
        if not collections:
            self._append("Install the libraries a sketch needs with the Resources button.\n\n")
        arguments.append(str(sketch))
        if host.WINDOWS:
            launcher = Path(__file__).resolve().parents[1] / "windows_compile.py"
            arguments = ["-B", "-X", "utf8", str(launcher), str(core or "") if self.board is None else "",
                         str(hardware), program, *arguments]
            program = sys.executable
        self._process.start(program, arguments)

    def _build_python(self, source: _CompileSource) -> None:
        """Check a MicroPython sketch and put its files beside the board's firmware. The board compiles them itself."""
        self._append(f"Checking the MicroPython sketch for {self.board_name}…\n")
        try:
            values, self._key_digest = self._read_build_keys(source)
            self._compile_source = source = replace(source, key_digest=self._key_digest)
            files = {name: text.encode("utf-8") for name, text in source.all().items() if name.endswith(PYTHON)}
            for name, code in files.items():
                python_source_tree(code, name)
            if values and f"{secret_keys.MODULE}{PYTHON}" in files:
                self._append(f"This sketch has its own {secret_keys.MODULE}.py, so Secret Keys were not added.\n")
            elif values:
                files[f"{secret_keys.MODULE}{PYTHON}"] = secret_keys.python_module(values).encode("utf-8")
            pages = web_files(source.all(), self.files.sketch_dir_path)
            if pages and self.microbit:
                self._append("The micro:bit has no folders, so the files in data/ stay off it.\n")
            elif pages:
                files.update(pages)
            chip = "microbit" if self.microbit else self.board.machine
            image = micropython.build(chip, files)
            # Windows keeps a file while a stopped program still ends, so a leftover must not be an error.
            self._scratch = tempfile.TemporaryDirectory(prefix="mcu-sim-sketch-", ignore_cleanup_errors=True)
            firmware = Path(self._scratch.name) / self._firmware_name()
            firmware.write_bytes(image)
        except (OSError, ValueError, RecursionError, secret_keys.SecretKeyError) as exc:
            if isinstance(exc, ValueError) and self._key_digest == "":
                self._key_digest = None
            self._append(f"\n{exc}\n\nThe sketch did not get onto the board.\n")
            self._release()
            return
        listed = ", ".join(f"{name} ({len(data)} bytes)" for name, data in sorted(files.items()) if "/" not in name)
        self._append(f"\nMicroPython {micropython.VERSIONS.get(chip, micropython.ESP_VERSION)} runs on the board, with {listed}"
                     f"{f' and {len(pages)} files in data/' if pages and not self.microbit else ''}.\n"
                     "The Serial tab has its >>> prompt. Stop there ends main.py, and Restart starts it again.\n")
        self.firmware_ready.emit(str(firmware))
        self._release()

    def _add_web_bundle(self, firmware: Path) -> None:
        if self.board:
            folder = self.files.folder or self.files.origin
            self._append(add_web_bundle(firmware, self._compile_source.all(), folder.root if folder is not None else None))

    def _firmware_name(self) -> str:
        source = self._compile_source
        if source.is_python:
            return f"{source.label}.bin"
        main = f"{source.label}.ino" if source.name.endswith(C_MAIN) else source.name
        return f"{main}.{'merged.bin' if self.board else 'hex'}"

    def _append(self, text: str) -> None:
        cursor = self.console.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self.console.setTextCursor(cursor)

    def _read_output(self) -> None:
        text = self._decoder.decode(bytes(self._process.readAllStandardOutput()))
        self._report += text
        self._append(text)

    def _finished(self, code: int, status: QProcess.ExitStatus) -> None:
        if self._scratch is None:
            return
        self._read_output()
        self._append(self._decoder.decode(b"", final=True))
        # Failed code leaves whole files behind. A crash or a stop can leave half of one.
        finished = status == QProcess.ExitStatus.NormalExit
        if finished and code != 0 and self.board and not self._roomy and "exceeds available space" in self._report:
            self._roomy, self._report = self._compile_source.name, ""
            self._append("\nThe sketch needs more room than the usual 1.25 MB, as WiFi and Bluetooth together do. It is compiled "
                         "again with the partitions Huge APP (3 MB, no OTA). Choose them for the real board as well.\n\n")
            self._deadline.start()
            arguments = self._process.arguments()
            arguments[arguments.index("--fqbn") + 1] += ROOMY
            self._process.start(self._process.program(), arguments)
            return
        if finished and code != 0 and not self._retried and "libsdetect.d: No such file" in self._report:
            # On Windows, Arduino CLI can look into a library before it has made the folder for what it finds there.
            self._retried, self._report = True, ""
            self._append("\nArduino CLI missed one of its own folders, so it compiles again.\n\n")
            self._deadline.start()
            self._process.start(self._process.program(), self._process.arguments())
            return
        if finished and code == 0:
            self.refresh_key_digest()
        try:
            if code != 0 or status != QProcess.ExitStatus.NormalExit:
                self._append("\nArduino CLI could not compile the sketch.\n")
                if "avr-gcc" in self.console.toPlainText() and host.avr_data() is None:
                    self._append(f"The Uno compiler is missing. {host.SETUP_HINT}\n")
            elif self.current_code() != self._compile_source:
                self._append("\nThe sketch or its Secret Keys changed during compilation. Compile again.\n")
            else:
                root = self._workspace.path if self._workspace else Path(self._scratch.name)
                firmware = root / "build" / self._firmware_name()
                if firmware.is_file():
                    if self._stored is not None:
                        self._stored.store(firmware, root / "build", root, self._report)
                    if self._workspace is not None:
                        # The next build reuses this folder, so the board gets its own copy.
                        firmware = Path(shutil.copy(firmware, self._scratch.name))
                    self._add_web_bundle(firmware)
                    self.firmware_ready.emit(str(firmware))
                else:
                    self._append(f"\nArduino CLI returned no {self._firmware_name()} for {self.board_name}.\n")
        except OSError as exc:
            self._append(f"\nCould not keep the compiled sketch. {exc}\n")
        finally:
            self._release(finished=finished)

    def _process_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._append(f"\nCould not start Arduino CLI. {self._process.errorString()}\n")
            self._release()

    def _timed_out(self) -> None:
        self.cancel()
        self._append("\nArduino CLI took too long to compile this sketch.\n")

    def cancel(self) -> None:
        if self._scratch is None:
            return
        with QSignalBlocker(self._process):
            if self._process.state() != QProcess.ProcessState.NotRunning:
                pid = self._process.processId()
                if self._process_group and pid:
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        self._process.kill()
                else:
                    self._process.kill()
                self._process.waitForFinished(750)
        self._release()

    def _release(self, *, finished=False) -> None:
        self._deadline.stop()
        self._compile_source = self._stored = None
        if self._workspace is not None:
            self._workspace.release(finished=finished)
            self._workspace = None
        if self._scratch is not None:
            self._scratch.cleanup()
            self._scratch = None
        self.compile_button.setEnabled(True)
        self.compiling.emit(False)
