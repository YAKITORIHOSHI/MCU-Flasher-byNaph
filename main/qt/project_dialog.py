#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.qt.project_dialog — Project selector / creator dialog for MCU Flasher.

Replaces the Tkinter ProjectSelectorDialog.
Shows recent projects, allows browsing for existing folders with live file
content preview, and can scaffold a new sketch folder with templates. The
existing-project preview lists root files and identifies the MAIN .ino file.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from main.web_bridge import MCUWebBackendAPI

from PySide6.QtCore import Qt, QTimer, QStandardPaths, QObject, QRunnable, QThreadPool, Signal, QSize, QUrl
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTabWidget,
    QWidget, QListWidget, QListWidgetItem, QPushButton, QLabel,
    QLineEdit, QFileDialog, QComboBox, QCheckBox, QGroupBox, QFormLayout,
    QFrame, QApplication, QMessageBox, QScrollArea, QSizePolicy, QLayout,
    QAbstractItemView, QStyledItemDelegate, QToolButton,
)
from main.qt.frameless import move_window, remove_frame, round_corners
from main.qt.icons import ActionButton as QPushButton, IconLabel as QLabel, app_icon, icon
from main.qt.setup_components import GlassCard
from main.qt.glass import GlassDialog, WorkspaceTabBar, paint_scene
from main.qt.sketch_row_delegate import (
    SKETCH_CLOUD_ROLE, SketchRowDelegate, SKETCH_LANGUAGE_ROLE as _RECENT_LANGUAGE_ROLE,
)
from main.qt.taskbar import window_hidden, window_shown
from main.qt.theme import tips_only_when_cut
from src.modules.ui_palette import setup_text_palette

from main.core.cloud_sketch_service import read_project_link
from main.core.constants import is_application_codebase_dir
from main.core.file_utils import get_project_root_source_files, is_app_instruction_note
from main.core.ghost_sketch import ghost_sketch_title
from main.core.python_project_import import inspect_python_import, is_shared_folder
from main.core.sketch_project import ARDUINO, MICROPYTHON, PROJECT_SOURCES, inspect_sketch_root
from main.core.ota import ota_tags
from src.modules.micropython_tools import project_environment_record

# The project selector opens at this share of the usable screen height.
PROJECT_SELECTOR_HEIGHT = 0.8
from main.core.project_scaffold import create_project_scaffold, sanitized_project_name

PROJECT_PREVIEW_MAX_FILES = 256
_LANGUAGE_LABELS = {ARDUINO: "Standard Arduino", MICROPYTHON: "MicroPython"}
# PLC is a sketch type, not a language: a Standard Arduino sketch whose main is a .S (AVR assembly).
PLC = "plc"
# Arduino C is a Standard Arduino sketch whose main is a .c with main(); ARDUINO alone means Arduino C++ (.ino).
ARDUINO_C = "arduino_c"
# New Sketch and Ghost Sketch offer the same four sketch types, in this order.
SKETCH_TYPES = (("Arduino C", ARDUINO_C), ("Arduino C++", ARDUINO), ("PLC", PLC), ("MicroPython", MICROPYTHON))
# Each sketch type's language and main sketch file.
SKETCH_MAINS = {ARDUINO_C: (ARDUINO, ".c"), ARDUINO: (ARDUINO, ".ino"), PLC: (ARDUINO, ".S"),
                MICROPYTHON: (MICROPYTHON, "main.py")}


def arduino_ready() -> bool:
    """Whether this installation was set up for Standard Arduino (not MicroPython only).

    A setup that cannot be read never blocks a sketch: Bootstrap repairs what is missing."""
    try:
        from src.modules.setup_purpose import wants_arduino
        return wants_arduino()
    except Exception:
        return True


class _ProjectPreviewSignals(QObject):
    finished = Signal(int, object)


def _scan_existing_project_preview(raw_path: str) -> dict:
    """Read a selected project's shallow root contents away from the GUI thread."""
    try:
        requested = Path(raw_path).expanduser().absolute()
        path = requested.resolve()
        folder = path.parent if path.is_file() else path
        python_file = requested.is_file() and requested.suffix.lower() == ".py"

        def preview_import():
            plan = inspect_python_import(requested)
            hint = f"Open this file to prepare a sketch in {plan.folder.name}." if plan.micropython else plan.problem
            return {"folder": str(folder), "files": [path.name], "error": hint}

        if python_file and is_shared_folder(folder):
            return preview_import()
        entries = [] if is_application_codebase_dir(folder) else get_project_root_source_files(folder, PROJECT_SOURCES)
        result = inspect_sketch_root(folder, entries)
        if python_file and (not result["success"] or result.get("language") != MICROPYTHON):
            return preview_import()
        main = Path(result["source"]).name if result.get("source") else ""
        files = ([main] if main else []) + [item.name for item in entries if item.name != main]
        return dict(result, main_file=main, files=files[:PROJECT_PREVIEW_MAX_FILES],
                    files_omitted=max(0, len(files) - PROJECT_PREVIEW_MAX_FILES))
    except Exception as exc:
        return {"error": f"Could not preview this project. {exc}"}


def _scan_recent_languages(paths: list[str]) -> dict[str, tuple[list[str], bool]]:
    """Each sketch's tags (its language, plus OTA when it updates over Wi-Fi) and whether it is a Cloud sketch."""
    languages = {}
    for path in paths:
        folder = Path(path)
        try:
            cloud = read_project_link(folder) is not None
            result = inspect_sketch_root(folder)
            language = result.get("language")
            if language == MICROPYTHON and not result["success"] and not project_environment_record(folder):
                tags = []
            else:
                tags = [_LANGUAGE_LABELS[language]] if language in _LANGUAGE_LABELS else []
                if result.get("main_extension") == ".S":
                    tags = ["PLC"]
                if language != MICROPYTHON:
                    tags += ota_tags(folder)
            if tags or cloud:
                languages[path] = (tags, cloud)
        except (OSError, ValueError, RecursionError):
            continue
    return languages


def _apply_tags(widget: QListWidget, tags: dict[str, tuple[list[str], bool]], path_of) -> None:
    for row in range(widget.count()):
        item = widget.item(row)
        path = path_of(item)
        if path not in tags:
            continue
        found, cloud = tags[path]
        if found:
            item.setData(_RECENT_LANGUAGE_ROLE, found)
        if cloud:
            item.setData(SKETCH_CLOUD_ROLE, True)
        described = ["Cloud sketch"] * cloud + found
        item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{Path(path).name} ({', '.join(described)}), {path}")


class _ProjectPreviewWorker(QRunnable):
    def __init__(self, revision: int, scan: Callable[[], dict]):
        super().__init__()
        self.revision = revision
        self.scan = scan
        self.signals = _ProjectPreviewSignals()

    def run(self):
        self.signals.finished.emit(self.revision, self.scan())


class _ProjectFileRowDelegate(QStyledItemDelegate):
    """Keep file rows compact so adjacent marker segments meet cleanly."""

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        hint.setHeight(max(28, option.fontMetrics.height() + 4))
        return hint


class _ProjectTabBar(WorkspaceTabBar):
    """Project pages share the workspace tab bar under their own accessible name."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Project selection pages")


class _ProjectPrompt(QMessageBox):
    """Native message-box semantics over the same cached static glass."""

    # A prompt of choices with no Cancel button still closes from its title bar or with Esc,
    # answering no button (QMessageBox alone would ignore both).
    closable = False

    def __init__(self, parent=None):
        super().__init__(parent)

    def paintEvent(self, event):
        paint_scene(self, veiled=True)

    def closeEvent(self, event):
        if self.closable and self.clickedButton() is None:
            event.accept()
            self.done(0)
            return
        super().closeEvent(event)

    def keyPressEvent(self, event):
        if self.closable and event.key() == Qt.Key.Key_Escape:
            self.done(0)
            return
        super().keyPressEvent(event)


def confirm_arduino_folder_rename(parent, folder: Path, validation: dict, style=None) -> bool:
    prompt = _ProjectPrompt(parent)
    if style:
        style(prompt)
    prompt.setTextFormat(Qt.TextFormat.PlainText)
    prompt.setWindowTitle("Rename sketch folder?")
    prompt.setText(f"The main sketch is {Path(validation['source']).name}.")
    prompt.setInformativeText(f"Rename the folder “{folder.name}” to “{validation['rename_to']}” to open this sketch?")
    rename = prompt.addButton("Rename Folder", QMessageBox.ButtonRole.AcceptRole)
    cancel = prompt.addButton(QMessageBox.StandardButton.Cancel)
    prompt.setDefaultButton(cancel)
    prompt.setEscapeButton(cancel)
    prompt.exec()
    confirmed = prompt.clickedButton() is rename
    prompt.deleteLater()
    return confirmed


def _get_project_files_fast(folder_path: Path | str) -> list[str]:
    """Scan folder for sketch source files and return sorted names."""
    try:
        p = Path(folder_path)
        if not p.is_dir() or is_application_codebase_dir(p):
            return []
        found: list[tuple[int, str]] = []
        for item in p.iterdir():
            if item.is_file():
                ext = item.suffix.lower()
                if ext in PROJECT_SOURCES and not is_app_instruction_note(item):
                    prio = 0 if ext == ".ino" or item.name == "main.py" else 1
                    found.append((prio, item.name))
        found.sort(key=lambda x: (x[0], x[1].lower()))
        return [name for _, name in found]
    except Exception:
        return []


def _folder_advice_wanted() -> bool:
    """Windows only, until this copy of MCU Flasher lives in Program Files."""
    from src.modules.platform_runtime import in_recommended_folder
    return sys.platform == "win32" and not in_recommended_folder()


class ProjectDialog(GlassDialog):
    """
    Open / Create Project dialog for MCU Flasher.

    Tabs:
      1. Existing Project — browse for folder with root-file and entry-point preview
      2. New Project      — scaffold a new sketch with template
      3. Recent Projects  — list of recently opened projects
      4. Open Windows     — show a workspace or its actual sketch folder
      5. Cloud            — account and private cloud sketches
    """

    def __init__(
        self,
        backend: Optional["MCUWebBackendAPI"] = None,
        initial_dir: str = "",
        parent: QWidget | None = None,
        open_in_new_window: bool = False,
    ):
        super().__init__(parent)
        self._backend = backend
        # True means the dialog was opened from an existing workspace and
        # should ask where each selected project belongs. Startup pickers have
        # no active workspace to switch, so they keep the direct current path.
        self._allow_window_choice = bool(open_in_new_window)
        self.selected_project: Optional[Path] = None
        self.cloud_window_opened = False
        self._recent_languages_revision = 0
        self._existing_preview_revision = 0
        self._existing_preview_applied_revision = 0
        self._existing_preview_running = False
        self._existing_preview_pending: tuple[int, str] | None = None
        self._existing_preview_timer = QTimer(self)
        self._existing_preview_timer.setSingleShot(True)
        self._existing_preview_timer.setInterval(140)
        self._existing_preview_timer.timeout.connect(self._start_existing_preview_scan)
        self._foreground_timers = []
        for interval in (50, 200):
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(interval)
            timer.timeout.connect(self._restore_foreground_focus)
            self._foreground_timers.append(timer)

        self.setWindowTitle("MCU Flasher — Select Project")
        remove_frame(self, resizable=True)

        from main.qt.responsive import fit_dialog, ScreenWatcher
        fit_dialog(self, (720, 560), (360, 280))
        self.setModal(True)

        self._setup_ui()
        self._screen_watcher = ScreenWatcher(self)
        self._load_recents()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        round_corners(self)

    def mousePressEvent(self, event) -> None:
        move_window(self, event)

    def show_open_problem(self, message: str, path: str = "") -> None:
        if path:
            self._open_path_edit.setText(path)
        self._set_label_tone(self._existing_status, "error")
        self._existing_status.set_icon("error")
        self._existing_status.setText(message)

    def _is_busy(self) -> bool:
        if self._backend and (self._backend.is_busy
                              or getattr(self._backend, "active_operation", None) is not None
                              or getattr(self._backend, "_current_op_phase", None) is not None):
            return True
        p = self.parent()
        if p and callable(getattr(p, "_is_busy", None)) and p._is_busy():
            return True
        if p and getattr(p, "_active_operation", None) is not None:
            return True
        return False

    def exec(self) -> int:
        if self._is_busy():
            QMessageBox.warning(
                self.parent() if isinstance(self.parent(), QWidget) else None,
                "Action in Progress",
                "Changing project is not allowed while an action is in progress.\n\n"
                "Please wait for the current action to finish or stop it first.",
            )
            return QDialog.DialogCode.Rejected
        return super().exec()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        window_shown(self)
        # Ensure centered on active screen work area on initial show
        if not getattr(self, "_centered", False):
            self._centered = True
            from main.qt.responsive import active_screen
            screen = active_screen(self)
            if screen:
                avail = screen.availableGeometry()
                # Open at 80% of the usable screen height (taskbars and panels excluded).
                height = min(avail.height(), max(self.minimumHeight(), round(avail.height() * PROJECT_SELECTOR_HEIGHT)))
                if height != self.height():
                    self.resize(self.width(), height)
                x = avail.x() + max(0, (avail.width() - self.width()) // 2)
                y = avail.y() + max(0, (avail.height() - self.height()) // 2)
                self.move(x, y)

        self.raise_()
        self.activateWindow()
        if hasattr(self, "_open_btn") and self._open_btn.isEnabled():
            self._open_btn.setFocus()
        elif hasattr(self, "_open_path_edit"):
            self._open_path_edit.setFocus()
        if sys.platform == "win32":
            self._restore_foreground_focus()
            for timer in self._foreground_timers:
                timer.start()

    def _restore_foreground_focus(self) -> None:
        """Never reactivate a dismissed picker or steal its child prompt's focus."""
        if sys.platform != "win32" or not self.isVisible():
            return
        modal = QApplication.activeModalWidget()
        if modal is not None and modal is not self:
            return
        try:
            from main.core.config import focus_project_window
            hwnd = int(self.winId())
            if hwnd:
                focus_project_window(hwnd)
        except (OSError, RuntimeError, ValueError):
            pass

    def hideEvent(self, event) -> None:
        for timer in self._foreground_timers:
            timer.stop()
        super().hideEvent(event)
        window_hidden(self, event)

    def _setup_ui(self) -> None:
        self.setObjectName("project-selector")
        self._glass_cards = []
        self._tab_scrolls = []

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        self._header_card = GlassCard(self, radius=12, accent=True)
        self._glass_cards.append(self._header_card)
        header = QHBoxLayout(self._header_card)
        header.setContentsMargins(14, 12, 14, 12)
        header.setSpacing(12)
        self._brand_mark = QLabel(self._header_card)
        self._brand_mark.setFixedSize(42, 42)
        self._brand_mark.setPixmap(app_icon().pixmap(42, 42))
        self._brand_mark.setAccessibleName("MCU Flasher icon")
        header.addWidget(self._brand_mark, 0, Qt.AlignmentFlag.AlignVCenter)
        heading = QVBoxLayout()
        heading.setSpacing(3)
        self._title_lbl = QLabel("MCU Flasher", self._header_card)
        self._title_lbl.setObjectName("project-heading")
        self._sub_lbl = QLabel(
            "Open a sketch here or in a separate workspace."
            if self._allow_window_choice else "Open a sketch project, or start a new one.",
            self._header_card,
        )
        self._sub_lbl.setObjectName("project-subheading")
        self._sub_lbl.setWordWrap(True)
        heading.addWidget(self._title_lbl)
        heading.addWidget(self._sub_lbl)
        header.addLayout(heading, 1)
        # Windows only, until this copy lives in Program Files: the 'i' sits on the
        # header's row, at its right end. Ubuntu's setup installs the copy All Apps runs.
        self._folder_info = QToolButton(self._header_card)
        self._folder_info.setObjectName("project-folder-info")
        self._folder_info.setAutoRaise(True)
        self._folder_info.setIconSize(QSize(18, 18))
        self._folder_info.setFixedSize(28, 28)
        self._folder_info.setCursor(Qt.CursorShape.PointingHandCursor)
        self._folder_info.setToolTip("Where to keep this MCU Flasher folder")
        self._folder_info.setAccessibleName("Where to keep this MCU Flasher folder")
        self._folder_info.clicked.connect(self._show_folder_advice)
        self._folder_info.setVisible(_folder_advice_wanted())
        header.addWidget(self._folder_info, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self._header_card)

        self._body_card = GlassCard(self, radius=12)
        self._glass_cards.append(self._body_card)
        body = QVBoxLayout(self._body_card)
        body.setContentsMargins(8, 8, 8, 8)
        self._tabs = QTabWidget(self._body_card)
        self._tabs.setObjectName("project-tabs")
        self._tabs.setTabBar(_ProjectTabBar(self._tabs))
        self._tabs.setDocumentMode(True)
        self._tabs.tabBar().setDrawBase(False)
        body.addWidget(self._tabs)
        root.addWidget(self._body_card, 1)

        self._setup_existing_tab()
        self._setup_new_tab()
        self._setup_recents_tab()
        self._setup_open_projects_tab()
        self._setup_cloud_tab()
        ghost_actions = QHBoxLayout()
        self._btn_ghost_sketch = self._action("Ghost Sketch", "secondary", self._create_ghost_sketch, self)
        self._btn_ghost_sketch.setObjectName("btn-ghost-sketch")
        # Temporary projects require an explicit activation. Qt must never
        # promote this persistent footer action to a dialog-wide Return default
        # while the selected page's actions are hidden or disabled.
        self._btn_ghost_sketch.setAutoDefault(False)
        self._btn_ghost_sketch.setDefault(False)
        self._btn_ghost_sketch.setToolTip(
            "Start a temporary sketch. Compile and upload now; choose its permanent folder when saving.")
        ghost_actions.addWidget(self._btn_ghost_sketch)
        self._btn_shared_sketch = self._action("Shared Sketch", "secondary", self._open_shared_sketch, self)
        self._btn_shared_sketch.setObjectName("btn-shared-sketch")
        self._btn_shared_sketch.setAutoDefault(False)
        self._btn_shared_sketch.setDefault(False)
        self._btn_shared_sketch.setToolTip("Enter the ID that someone gave you and get your own copy of their sketch.")
        ghost_actions.addWidget(self._btn_shared_sketch)
        ghost_actions.addStretch(1)
        self._btn_close = self._action("Close", "secondary", self.reject, self)
        self._btn_close.setAutoDefault(False)
        ghost_actions.addWidget(self._btn_close)
        root.addLayout(ghost_actions)
        self._apply_dialog_theme()
        try:
            from main.qt.signals import signals
            signals.theme_changed.connect(self._apply_dialog_theme)
        except Exception:
            pass

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not hasattr(self, "_header_card"):
            return
        compact = self.width() < 560 or self.height() < 430
        self.layout().setContentsMargins(10 if compact else 14, 8 if compact else 12,
                                        10 if compact else 14, 8 if compact else 12)
        self._header_card.layout().setContentsMargins(12, 8 if compact else 12,
                                                     12, 8 if compact else 12)
        self._new_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows
                                       if self.width() < 560 else QFormLayout.RowWrapPolicy.DontWrapRows)
        self._btn_clear_recents.setText("Clear" if self.width() < 500 else "Clear history")
        self._btn_clear_recents.setAccessibleName("Clear recent project history")
        if hasattr(self, "_btn_open_recent"):
            self._btn_open_recent.setText("Open" if compact else "Open selected")
            self._btn_open_recent.setAccessibleName("Open selected recent project")
        if hasattr(self, "_focus_project_btn"):
            self._focus_project_btn.setText("Show" if compact else "Show window")
            self._focus_project_btn.setAccessibleName("Show selected sketch window")

    def _make_tab(self, title: str):
        """Keep actions visible while short-screen page content can scroll."""
        tab = QWidget(self._tabs)
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(6, 12, 6, 6)
        outer.setSpacing(10)
        scroll = QScrollArea(tab)
        scroll.setObjectName("project-page-scroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(scroll)
        content.setObjectName("project-page-content")
        content.setMinimumWidth(0)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(10)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        scroll.setWidget(content)
        self._tab_scrolls.append(scroll)
        outer.addWidget(scroll, 1)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        outer.addLayout(actions)
        self._tabs.addTab(tab, title)
        return tab, layout, actions

    def _reading_label(self, text: str = "", parent=None) -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName("project-reading")
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        return label

    def _action(self, text: str, role: str, callback, parent=None) -> QPushButton:
        button = QPushButton(text, parent)
        button.setProperty("projectAction", role)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(callback)
        return button

    def _set_label_tone(self, label: QLabel, tone: str) -> None:
        label.setProperty("projectTone", tone)
        colors = getattr(self, "_dialog_palette", {})
        key = {"muted": "TEXT_DIM", "error": "RED", "ok": "GREEN", "warn": "YELLOW"}.get(tone, "TEXT")
        label.setStyleSheet(f"color: {colors.get(key, '#e3edf6')};")

    def _set_existing_preview_expanded(self, expanded: bool) -> None:
        vertical_policy = (
            QSizePolicy.Policy.Expanding if expanded else QSizePolicy.Policy.Maximum
        )
        self._preview_box.setSizePolicy(QSizePolicy.Policy.Preferred, vertical_policy)
        self._existing_content_layout.setStretchFactor(
            self._preview_box, 1 if expanded else 0)
        self._existing_content_layout.setStretch(
            self._existing_preview_bottom_stretch_index, 0 if expanded else 1)

    def _project_file_marker_icon(
        self, kind: str, connect_above: bool, connect_below: bool,
    ) -> QIcon:
        """Draw a themed tree connector and marker without changing file labels."""
        palette = getattr(self, "_dialog_palette", {})
        kind = kind if kind in {"main", "entry"} else "file"
        connect_above = bool(connect_above)
        connect_below = bool(connect_below)
        key = (self._theme_mode, kind, connect_above, connect_below)
        cache = getattr(self, "_project_file_marker_icons", None)
        if cache is None:
            cache = self._project_file_marker_icons = {}
        if key in cache:
            return cache[key]

        tone = "GREEN" if kind == "main" else "CYAN" if kind == "entry" else "TEXT_DIM"
        color = QColor(palette.get(tone, "#aebdca"))
        rail = QColor(palette.get("CYAN", "#73d9d0"))
        rail.setAlpha(150)
        pixmap = QPixmap(16, 26)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(rail, 1.2, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap))
        if connect_above:
            top_edge = 6 if kind == "main" else 8 if kind == "entry" else 9
            painter.drawLine(8, 0, 8, top_edge)
        if connect_below:
            bottom_edge = 20 if kind == "main" else 18 if kind == "entry" else 17
            painter.drawLine(8, bottom_edge, 8, 25)

        painter.setPen(Qt.PenStyle.NoPen)
        if kind == "main":
            halo = QColor(color)
            halo.setAlpha(38)
            ring = QColor(color)
            ring.setAlpha(185)
            painter.setBrush(halo)
            painter.drawEllipse(1, 6, 14, 14)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ring, 1.2))
            painter.drawEllipse(1, 6, 14, 14)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(5, 10, 6, 6)
        elif kind == "entry":
            painter.setPen(QPen(color, 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(3, 8, 10, 10)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(6, 11, 4, 4)
        else:
            painter.setBrush(color)
            painter.drawEllipse(5, 10, 6, 6)
        painter.end()
        cache[key] = QIcon(pixmap)
        return cache[key]

    def _style_existing_file_items(self) -> None:
        """Style file rows and mark MAIN/entry-point ownership at a glance."""
        palette = getattr(self, "_dialog_palette", {})
        if not palette or not hasattr(self, "_existing_files_list"):
            return
        item_count = self._existing_files_list.count()
        for index in range(item_count):
            item = self._existing_files_list.item(index)
            is_main = bool(item.data(Qt.ItemDataRole.UserRole + 1))
            entry_roles = item.data(Qt.ItemDataRole.UserRole + 2) or ()
            marker = "main" if is_main else "entry" if entry_roles else "file"
            item.setIcon(self._project_file_marker_icon(
                marker, index > 0, index < item_count - 1))
            if is_main:
                item.setBackground(QColor(palette["GREEN_DIM"]))
                item.setForeground(QColor(palette["GREEN"]))
            else:
                item.setBackground(QColor(0, 0, 0, 0))
                item.setForeground(QColor(palette["CYAN"] if entry_roles else palette["TEXT"]))
            font = item.font()
            font.setBold(is_main)
            item.setFont(font)

    def _show_folder_advice(self) -> None:
        from src.modules.platform_runtime import APP_ROOT, recommended_folders
        QMessageBox.information(
            self, "Where to keep MCU Flasher",
            f"It is recommended to keep this MCU Flasher folder inside Program Files ({recommended_folders()[0]}).\n\n"
            f"Everything MCU Flasher downloads and saves stays inside its folder:\n{APP_ROOT}\n"
            "so moving or deleting the folder takes all of it along.\n\n"
            "In Program Files, MCU Flasher asks once for permission to write to its own folder.")

    def _apply_dialog_theme(self, theme_mode: str | None = None) -> None:
        if not theme_mode:
            from main.core.config import get_theme_mode
            theme_mode = get_theme_mode()
        from main.qt.theme import get_palette, glass_tokens
        original = get_palette(theme_mode)
        # Reading inks are checked against all static glass/reflection bounds.
        adjusted = setup_text_palette({"T_" + key: value for key, value in original.items()}, glass=True)
        pal = dict(original)
        pal.update({key[2:]: value for key, value in adjusted.items() if key.startswith("T_")})
        self._dialog_palette = pal
        self._theme_mode = theme_mode
        for card in self._glass_cards:
            card.set_palette(original)
        self._folder_info.setIcon(icon("info", pal["CYAN"], size=18))
        self._folder_info.setStyleSheet("QToolButton#project-folder-info { background: transparent; border: none; }")
        self._tabs.tabBar()._focus_ink = pal["CYAN"]
        glass = glass_tokens(theme_mode)
        # Actions are the theme's glass like every other button: the primary one is accent
        # glass with the theme's bright text, never a solid block with a computed ink.
        primary_ink = pal["TEXT_BRIGHT"]
        from main.qt.theme import _liquid
        accent_fill = _liquid(glass["accent_top"], glass["accent_bottom"], glass["accent_top"], glass["accent_inner"])
        accent_hover = _liquid(glass["accent_hover_top"], glass["accent_hover_bottom"], glass["accent_hover_top"],
                               glass["accent_inner"])
        self.setStyleSheet(f"""
            QDialog#project-selector {{ color: {pal['TEXT']}; }}
            QLabel {{ background: transparent; color: {pal['TEXT']}; font-size: 12px; }}
            QLabel#project-heading {{ color: {pal['TEXT_BRIGHT']}; font-size: 17px; font-weight: 700; }}
            QLabel#project-subheading {{ color: {pal['TEXT_DIM']}; font-size: 11px; }}
            QTabWidget#project-tabs {{ background: transparent; }}
            QTabWidget#project-tabs::pane {{ border: 0; background: transparent; }}
            QTabBar {{ background: transparent; border: 0; }}
            QTabBar::tab {{
                background: {glass['button']};
                color: {pal['TEXT']}; border: 1px solid {glass['rim']}; border-radius: 11px;
                padding: 8px 10px; margin-right: 4px; font-size: 11px; font-weight: 600;
            }}
            QTabBar::tab:selected {{ background: {glass['chip']}; color: {glass['chip_ink']}; border-color: {glass['chip']}; }}
            QTabBar::tab:hover:!selected {{ background: {glass['button_hover']}; color: {pal['TEXT_BRIGHT']}; }}
            QTabBar QToolButton {{ background: {glass['button']}; color: {pal['TEXT']}; border: 1px solid {glass['rim']}; }}
            QScrollArea#project-page-scroll, QWidget#project-page-content {{ background: transparent; }}
            QLineEdit, QComboBox {{
                background: {glass['well']}; color: {pal['TEXT_BRIGHT']};
                border: 1px solid {glass['rim']}; border-radius: 10px; padding: 7px 9px; font-size: 12px;
                selection-background-color: {glass['selection']}; selection-color: {pal['TEXT_BRIGHT']};
            }}
            QLineEdit:focus, QComboBox:focus {{ border-color: {pal['CYAN']}; }}
            QComboBox QAbstractItemView {{ background: {pal['BG_MID']}; color: {pal['TEXT']};
                selection-background-color: {pal['BG_HOVER']}; selection-color: {pal['TEXT_BRIGHT']}; }}
            QGroupBox#project-form {{ background: transparent; border: 0; margin: 0; padding: 0; }}
            QLabel#project-section-title {{ color: {pal['TEXT_BRIGHT']}; font-weight: 600; font-size: 12px; }}
            QLabel#project-reading {{ background: {glass['reading']}; color: {pal['TEXT']};
                border: 1px solid {glass['reading_rim']}; border-radius: 10px; padding: 9px 10px; font-size: 11px; }}
            QListWidget {{ background: {glass['reading']}; color: {pal['TEXT']}; border: 1px solid {glass['reading_rim']};
                border-radius: 10px; padding: 4px; font-size: 12px; outline: none; }}
            QListWidget::item {{ padding: 8px 9px; border: 1px solid transparent; border-radius: 7px; }}
            QListWidget::item:hover {{ background: {glass['hover']}; }}
            QListWidget::item:selected {{ background: {glass['selection']}; color: {pal['TEXT_BRIGHT']}; border-color: {pal['BORDER_LIT']}; }}
            QListWidget:focus {{ border-color: {pal['CYAN']}; }}
            QListWidget#existing-project-files::item {{ padding: 0px 7px; border-width: 0px; }}
            QCheckBox {{ color: {pal['TEXT']}; font-size: 12px; background: transparent; }}
            QPushButton {{ min-height: 18px; padding: 7px 12px; border: 1px solid {glass['button_rim']};
                border-top-color: {glass['button_spec']}; border-bottom-color: {glass['button_floor']};
                border-radius: 11px; color: {pal['TEXT_BRIGHT']}; font-size: 12px; font-weight: 600;
                background: {glass['button']}; }}
            QPushButton:hover {{ background: {glass['button_hover']}; border-color: {pal['BORDER_LIT']}; }}
            QPushButton:pressed {{ background: {glass['button_pressed']}; }}
            QPushButton:focus {{ border: 2px solid {pal['CYAN']}; padding: 6px 11px; }}
            QPushButton[projectAction="primary"]:enabled {{ color: {primary_ink}; background: {accent_fill};
                border: 1px solid {pal['BORDER_LIT']}; border-top-color: {glass['accent_spec']}; }}
            QPushButton[projectAction="primary"]:enabled:hover {{ background: {accent_hover}; border-color: {pal['CYAN']}; }}
            QPushButton[projectAction="primary"]:enabled:focus {{ border: 2px solid {pal['CYAN']}; padding: 6px 11px; }}
            QPushButton:disabled {{ background: {glass['button_disabled_liquid']}; color: {glass['disabled_ink']};
                border: 1px solid {glass['button_disabled_rim']}; border-top-color: {glass['button_disabled_spec']}; }}
        """)
        for label in self.findChildren(QLabel):
            tone = label.property("projectTone")
            if tone:
                self._set_label_tone(label, tone)
        self._set_label_tone(self._existing_preview_lbl,
                             self._existing_preview_lbl.property("projectTone") or "muted")
        for widget in self.findChildren(QPushButton):
            if getattr(widget, "_icon_name", ""):
                ink = primary_ink if widget.property("projectAction") == "primary" else pal["TEXT_BRIGHT"]
                widget.setIcon(icon(widget._icon_name, ink))
        self._style_existing_file_items()
        for listing in (self._recent_list, self._open_projects_list):
            listing.itemDelegate().set_colors(pal)
            listing.viewport().update()
        self._cloud_panel.apply_theme(theme_mode)
        self._tabs.tabBar().update()
        for field in (self._open_path_edit, self._new_name_edit, self._new_parent_edit, self._template_combo):
            # Native styles may otherwise compress a line edit to its frame
            # while the short page shrinks. Scroll the form instead of text.
            field.setMinimumHeight(max(32, field.fontMetrics().height() + 18))

    def _setup_existing_tab(self) -> None:
        tab, layout, actions = self._make_tab("Existing")
        self._existing_content_layout = layout
        hint = QLabel("Choose the main .ino or main.py file, or enter its project folder.", tab)
        hint.setWordWrap(True)
        hint.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout.addWidget(hint)
        path_row = QHBoxLayout()
        self._open_path_edit = QLineEdit(tab)
        self._open_path_edit.setPlaceholderText("Sketch file or project folder")
        self._open_path_edit.setAccessibleName("Existing project file or folder")
        self._open_path_edit.setMinimumWidth(0)
        self._open_path_edit.textChanged.connect(self._update_existing_preview)
        path_row.addWidget(self._open_path_edit, 1)
        self._btn_browse = self._action("Browse…", "secondary", self._browse_folder, tab)
        path_row.addWidget(self._btn_browse)
        layout.addLayout(path_row)
        self._preview_box = GlassCard(tab, radius=9)
        self._preview_box.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._glass_cards.append(self._preview_box)
        preview = QVBoxLayout(self._preview_box)
        preview.setContentsMargins(10, 9, 10, 10)
        preview.setSpacing(7)
        self._p_title = QLabel("Sketch files", self._preview_box)
        self._p_title.setObjectName("project-section-title")
        preview.addWidget(self._p_title)
        self._existing_preview_lbl = self._reading_label("Choose a folder to preview its files.", self._preview_box)
        self._existing_preview_lbl.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Maximum)
        preview.addWidget(self._existing_preview_lbl)
        self._existing_files_list = QListWidget(self._preview_box)
        tips_only_when_cut(self._existing_files_list)
        self._existing_files_list.setObjectName("existing-project-files")
        self._existing_files_list.setAccessibleName("Files in selected sketch project")
        self._existing_files_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._existing_files_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._existing_files_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._existing_files_list.setSpacing(0)
        self._existing_files_list.setIconSize(QSize(16, 26))
        self._existing_files_list.setItemDelegate(
            _ProjectFileRowDelegate(self._existing_files_list))
        self._existing_files_list.setUniformItemSizes(True)
        self._existing_files_list.setMinimumHeight(0)
        self._existing_files_list.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._existing_files_list.hide()
        preview.addWidget(self._existing_files_list, 1)
        layout.addWidget(self._preview_box)
        self._existing_status = QLabel("", tab)
        self._existing_status.setWordWrap(True)
        self._existing_status.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout.addWidget(self._existing_status)
        self._existing_preview_bottom_stretch_index = layout.count()
        layout.addStretch(1)
        actions.addStretch()
        self._btn_open_existing = self._action("Open project", "primary", self._open_existing, tab)
        actions.addWidget(self._btn_open_existing)

    def _setup_new_tab(self) -> None:
        tab, layout, actions = self._make_tab("New")
        title = QLabel("Create a sketch project", tab)
        title.setObjectName("project-section-title")
        layout.addWidget(title)
        self._form_box = QGroupBox(tab)
        self._form_box.setObjectName("project-form")
        form = self._new_form = QFormLayout(self._form_box)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._new_name_edit = QLineEdit(self._form_box)
        self._new_name_edit.setPlaceholderText("MySketch")
        self._new_name_edit.setText("MySketch")
        self._new_name_edit.setMinimumWidth(0)
        self._new_name_edit.textChanged.connect(self._update_new_preview)
        form.addRow("Project name", self._new_name_edit)
        parent_row = QHBoxLayout()
        self._new_parent_edit = QLineEdit(self._form_box)
        self._new_parent_edit.setText(self._backend.get_default_project_parent()
                                      if self._backend else str(Path.home() / "Documents" / "Arduino"))
        self._new_parent_edit.setMinimumWidth(0)
        self._new_parent_edit.textChanged.connect(self._update_new_preview)
        parent_row.addWidget(self._new_parent_edit, 1)
        self._btn_browse_parent = self._action("Browse…", "secondary", self._browse_parent, self._form_box)
        parent_row.addWidget(self._btn_browse_parent)
        form.addRow("Location", parent_row)
        # Four sketch types, the same as Ghost Sketch offers. Nothing is preselected: the user chooses one.
        self._language_combo = QComboBox(self._form_box)
        self._language_combo.setAccessibleName("Sketch type")
        for label, data in SKETCH_TYPES:
            self._language_combo.addItem(label, data)
        self._language_combo.setPlaceholderText("Choose a sketch type")
        self._language_combo.setCurrentIndex(-1)
        self._language_combo.setToolTip("Arduino C: a .c main() in plain C, with no C++. Arduino C++: a .ino with "
                                        "setup() and loop(). PLC: AVR assembly (.S). MicroPython: main.py.")
        form.addRow("Sketch type", self._language_combo)
        self._template_combo = QComboBox(self._form_box)
        self._template_combo.setMinimumWidth(0)
        self._template_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._template_combo.addItem("Empty sketch (setup and loop)", "standard")
        self._template_combo.addItem("Blink (LED_BUILTIN)", "blink")
        form.addRow("Template", self._template_combo)
        self._cb_include_h = QCheckBox("Include header file (.h)", self._form_box)
        self._cb_include_h.stateChanged.connect(self._update_new_preview)
        form.addRow(self._cb_include_h)
        self._cb_include_cpp = QCheckBox("Include implementation file (.cpp)", self._form_box)
        self._cb_include_cpp.stateChanged.connect(self._update_new_preview)
        form.addRow(self._cb_include_cpp)
        layout.addWidget(self._form_box)
        self._new_preview_lbl = self._reading_label(parent=tab)
        layout.addWidget(self._new_preview_lbl)
        self._language_combo.currentIndexChanged.connect(self._update_new_preview)
        self._update_new_preview()
        self._new_status = QLabel("", tab)
        self._new_status.setWordWrap(True)
        layout.addWidget(self._new_status)
        layout.addStretch()
        actions.addStretch()
        self._btn_create = self._action("Create project", "primary", self._create_project, tab)
        actions.addWidget(self._btn_create)

    def _choose_ghost_language(self) -> str | None:
        prompt = _ProjectPrompt(self)
        self._style_project_prompt(prompt)
        prompt.setWindowTitle("Ghost Sketch")
        prompt.setText("Choose a sketch type for this Ghost Sketch.")
        # Four sketch types and no Cancel: the title bar's close button or Esc leaves without one.
        buttons = {prompt.addButton(label, QMessageBox.ButtonRole.ActionRole): data for label, data in SKETCH_TYPES}
        for button in buttons:
            button.setMinimumWidth(button.fontMetrics().horizontalAdvance(button.text()) + 36)
        prompt.closable = True
        prompt.exec()
        language = buttons.get(prompt.clickedButton())
        prompt.deleteLater()
        return language

    def offer_arduino_setup(self, status: QLabel | None = None, *, ghost=False) -> None:
        """Ask before a Standard Arduino sketch opens on an installation set up for MicroPython only."""
        from main.core.runtime_recovery import start_workspace_restart

        status = status if status is not None else self._current_status_label()
        workspace = self.parentWidget()
        restart = getattr(workspace, "restart_for_arduino", None)
        action = "creating a Standard Arduino Ghost Sketch" if ghost else "opening a Standard Arduino sketch"
        message = ("Bootstrap will download the Standard Arduino boards, libraries, toolchains and PlatformIO. "
                   "Select your Standard Arduino sketch again after setup.")
        if callable(restart):
            current = getattr(workspace, "_ghost_sketch", None)
            untouched = current is not None and current.temporary and current.unchanged()
            message = (("Bootstrap will download the Standard Arduino tools, then reopen MCU Flasher. The unchanged "
                        "Ghost Sketch closes without saving. " if untouched else
                        "Bootstrap will download the Standard Arduino tools and reopen your current sketch. ")
                       + "Open Project to select your Standard Arduino sketch again after setup.")
            warning = workspace.project_session_warning()
            if warning:
                message += f"\n\n{warning}"
        prompt = _ProjectPrompt(self)
        self._style_project_prompt(prompt)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setWindowTitle("Standard Arduino tools required")
        prompt.setText(f"Install the Standard Arduino tools before {action}.")
        prompt.setInformativeText(message)
        download = prompt.addButton("Download Standard Arduino tools", QMessageBox.ButtonRole.AcceptRole)
        cancel = prompt.addButton(QMessageBox.StandardButton.Cancel)
        prompt.setDefaultButton(cancel)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        confirmed = prompt.clickedButton() is download
        prompt.deleteLater()
        if not confirmed or self._is_busy() or arduino_ready():
            return
        if callable(restart):
            self.reject()
            QTimer.singleShot(0, workspace, restart)
            return
        try:
            child = start_workspace_restart(Path(__file__).resolve().parents[2], mode="--install-arduino")
            if child.poll() is not None:
                raise OSError("The restart helper stopped before Bootstrap could open.")
        except OSError as error:
            self._set_label_tone(status, "error")
            status.set_icon("error")
            status.setText(f"Could not open Bootstrap. {error}")
            return
        self.reject()

    def offer_esp_idf_setup(self, status: QLabel | None = None, *, ghost=False) -> None:
        from main.core.runtime_recovery import start_workspace_restart
        from src.modules.micropython_tools import IDF_VERSION, idf_ready, setup_problem, tool_store

        status = status if status is not None else self._current_status_label()
        workspace = self.parentWidget()
        restart = getattr(workspace, "restart_for_esp_idf", None)
        action = "creating a MicroPython Ghost Sketch" if ghost else "opening a MicroPython sketch"
        message = "Bootstrap will download ESP-IDF. Select your MicroPython sketch again after setup."
        if callable(restart):
            current = getattr(workspace, "_ghost_sketch", None)
            untouched = current is not None and current.temporary and current.unchanged()
            message = (("Bootstrap will download ESP-IDF, then reopen MCU Flasher. The unchanged Ghost Sketch "
                        "closes without saving. " if untouched else
                        "Bootstrap will download ESP-IDF and reopen your current sketch. ")
                       + "Open Project to select your MicroPython sketch again after setup.")
            warning = workspace.project_session_warning()
            if warning:
                message += f"\n\n{warning}"
        # Say why the last setup stopped instead of offering the same download blindly.
        problem = setup_problem()
        if problem:
            message = (f"The last ESP-IDF setup did not complete:\n{problem}\n\n"
                       f"Full log: {tool_store() / 'setup.log'}\n\n{message}")
        prompt = _ProjectPrompt(self)
        self._style_project_prompt(prompt)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setWindowTitle("ESP-IDF required")
        prompt.setText(f"Install ESP-IDF {IDF_VERSION} before {action}.")
        prompt.setInformativeText(message)
        download = prompt.addButton("Retry ESP-IDF setup" if problem else "Download ESP-IDF",
                                    QMessageBox.ButtonRole.AcceptRole)
        cancel = prompt.addButton(QMessageBox.StandardButton.Cancel)
        prompt.setDefaultButton(cancel)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        confirmed = prompt.clickedButton() is download
        prompt.deleteLater()
        if not confirmed or self._is_busy() or idf_ready():
            return
        if callable(restart):
            self.reject()
            QTimer.singleShot(0, workspace, restart)
            return
        try:
            child = start_workspace_restart(Path(__file__).resolve().parents[2], mode="--install-esp-idf")
            if child.poll() is not None:
                raise OSError("The restart helper stopped before Bootstrap could open.")
        except OSError as error:
            self._set_label_tone(status, "error")
            status.set_icon("error")
            status.setText(f"Could not open Bootstrap. {error}")
            return
        self.reject()

    def _create_ghost_sketch(self) -> None:
        """Create temporary source storage only after workspace choice and protection."""
        if self._is_busy():
            return
        language = self._choose_ghost_language()
        if not language or self._is_busy():
            return
        # Stay on the page the user is viewing; report on that page's status line.
        status = self._current_status_label()
        if language == MICROPYTHON:
            from src.modules.micropython_tools import idf_ready
            if not idf_ready():
                self.offer_esp_idf_setup(status, ghost=True)
                return
        elif language in (ARDUINO, ARDUINO_C, PLC) and not arduino_ready():
            self.offer_arduino_setup(status, ghost=True)
            return
        # Arduino C and PLC are Standard Arduino Ghost Sketches whose main is a .c or a .S.
        main_extension = {ARDUINO_C: ".c", PLC: ".S"}.get(language)
        result = {}
        def create(in_new_window):
            if self._backend:
                options = ({"language": language} if language == MICROPYTHON else
                           {"main_extension": main_extension} if main_extension else {})
                reply = self._backend.create_ghost_project(open_in_new_window=in_new_window, **options)
            else:
                from main.core.ghost_sketch import create_ghost_project_path
                path = (create_ghost_project_path(ARDUINO, main_extension=main_extension) if main_extension
                        else create_ghost_project_path(language))
                reply = {"success": True, "path": str(path)}
            result.update(reply)
            return reply
        def accepted():
            path = result.get("path") or result.get("project", {}).get("path")
            if path:
                self.selected_project = Path(path)
            self.accept()
        # A new temporary project can never be the current project's identity.
        import tempfile
        import uuid
        target = str(Path(tempfile.gettempdir()) / ("ghost-sketch-" + uuid.uuid4().hex))
        title = ghost_sketch_title(micropython=language == MICROPYTHON)
        self._dispatch_project_action(target, title, create, accepted, status)

    _shared_kinds = ("sktch",)  # shared_sketches.SKETCH; MCU Simulator opens its own projects too
    _shared_refusal = "This ID opens a project of MCU Simulator. Enter it under Shared Sketch there."

    def _open_shared_sketch(self) -> None:
        """Save the sketch that an ID opens in the SHARED folder, then open it like any existing project."""
        if self._is_busy():
            return
        from main.qt.shared_sketch import SharedSketchDialog
        dialog = SharedSketchDialog(self._cloud_panel, self, kinds=self._shared_kinds, refusal=self._shared_refusal)
        dialog.exec()
        folder = dialog.folder
        dialog.deleteLater()
        if folder is not None:
            self._tabs.setCurrentIndex(0)  # Existing shows the saved copy, also when it cannot open right away
            self._open_path_edit.setText(str(folder))
            self._open_validated_project(folder, self._existing_status)

    def _current_status_label(self):
        page = self._tabs.currentWidget()
        for label in (getattr(self, "_existing_status", None), getattr(self, "_new_status", None),
                      getattr(self, "_open_projects_status", None)):
            if label is not None and page is not None and page.isAncestorOf(label):
                return label
        return self._new_status

    def _setup_recents_tab(self) -> None:
        tab, layout, actions = self._make_tab("Recent")
        self._recent_hint_lbl = QLabel("Return to a recently opened sketch.", tab)
        self._recent_hint_lbl.setWordWrap(True)
        layout.addWidget(self._recent_hint_lbl)
        self._recent_list = QListWidget(tab)
        tips_only_when_cut(self._recent_list)
        self._recent_list.setMinimumHeight(90)
        self._recent_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._recent_list.setItemDelegate(SketchRowDelegate(self._recent_list, recent=True))
        self._recent_list.itemClicked.connect(self._on_recent_clicked)
        self._recent_list.itemDoubleClicked.connect(self._open_selected_recent)
        layout.addWidget(self._recent_list, 1)
        self._recent_preview_lbl = self._reading_label("Choose a project to preview its files.", tab)
        layout.addWidget(self._recent_preview_lbl)
        self._btn_clear_recents = self._action("Clear history", "secondary", self._clear_recents, tab)
        actions.addWidget(self._btn_clear_recents)
        self._btn_rename_recent = self._action("Rename…", "secondary", self._rename_selected_recent, tab)
        self._btn_rename_recent.setToolTip("Rename the sketch: its folder and its main .ino (setup and loop) together")
        actions.addWidget(self._btn_rename_recent)
        actions.addStretch()
        self._btn_open_recent = self._action("Open selected", "primary", self._open_selected_recent, tab)
        actions.addWidget(self._btn_open_recent)

    # ─────────────────────────────────────────────────────────────────────────
    # Helpers & Event Handlers
    # ─────────────────────────────────────────────────────────────────────────

    def _update_existing_preview(self, text: str) -> None:
        raw = text.strip()
        self._existing_preview_revision += 1
        revision = self._existing_preview_revision
        self._existing_preview_timer.stop()
        self._existing_preview_pending = None
        self._existing_files_list.clear()
        self._existing_files_list.hide()
        self._existing_files_list.setMinimumHeight(0)
        self._existing_files_list.setMaximumHeight(16777215)
        self._set_existing_preview_expanded(False)
        if not raw:
            self._existing_preview_lbl.setText("No folder selected")
            self._set_label_tone(self._existing_preview_lbl, "muted")
            self._existing_preview_lbl.show()
            return
        self._existing_preview_lbl.setText("Reading the project's root files…")
        self._set_label_tone(self._existing_preview_lbl, "muted")
        self._existing_preview_lbl.show()
        self._existing_preview_pending = (revision, raw)
        if not self._existing_preview_running:
            self._existing_preview_timer.start()

    def _start_existing_preview_scan(self) -> None:
        if self._existing_preview_running or not self._existing_preview_pending:
            return
        revision, path = self._existing_preview_pending
        self._existing_preview_pending = None
        worker = _ProjectPreviewWorker(revision, lambda: _scan_existing_project_preview(path))
        worker.signals.finished.connect(self._on_existing_preview_scanned, Qt.ConnectionType.QueuedConnection)
        self._existing_preview_running = True
        # Never a pool of this window: deleting it would wait for a slow scan, which waits for Python in turn.
        QThreadPool.globalInstance().start(worker)

    def _on_existing_preview_scanned(self, revision: int, result: dict) -> None:
        self._existing_preview_running = False
        if revision == self._existing_preview_revision:
            self._existing_preview_applied_revision = revision
            self._show_existing_preview(result)
        if self._existing_preview_pending:
            self._existing_preview_timer.start(0)

    def _show_existing_preview(self, result: dict) -> None:
        self._existing_files_list.clear()
        self._existing_files_list.hide()
        self._existing_files_list.setMinimumHeight(0)
        self._existing_files_list.setMaximumHeight(16777215)
        self._set_existing_preview_expanded(False)
        self._existing_preview_lbl.hide()
        if result.get("error") and not result.get("files"):
            self._existing_preview_lbl.setText(result["error"])
            self._set_label_tone(self._existing_preview_lbl, "error")
            self._existing_preview_lbl.show()
            return

        files = list(result.get("files", ()))
        main_file = result.get("main_file", "")
        if main_file in files:
            files.remove(main_file)
            files.insert(0, main_file)
        entrypoints = result.get("entrypoints", {})
        for name in files:
            roles = tuple(role for role in ("setup", "loop")
                          if entrypoints.get(name, {}).get(role, 0))
            is_main = name == main_file
            if is_main and set(roles) == {"setup", "loop"}:
                badge = "MAIN · setup() + loop()"
            elif is_main and roles:
                missing = "loop()" if "loop" not in roles else "setup()"
                badge = f"MAIN · {', '.join(f'{role}()' for role in roles)} · {missing} missing"
            elif is_main:
                badge = "MAIN · MicroPython" if result.get("language") == MICROPYTHON else "MAIN SKETCH"
            else:
                badge = " · ".join(f"{role}()" for role in roles)
            text = f"{name}  —  {badge}" if badge else name
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, str(Path(result["folder"]) / name))
            item.setData(Qt.ItemDataRole.UserRole + 1, is_main)
            item.setData(Qt.ItemDataRole.UserRole + 2, roles)
            functions = ", ".join(f"{role}()" for role in roles)
            item.setToolTip(
                str(Path(result["folder"]) / name)
                + (f"\nDefines: {functions}" if functions else "")
            )
            self._existing_files_list.addItem(item)

        if files:
            row_height = self._existing_files_list.iconSize().height()
            if len(files) == 1:
                self._existing_files_list.setFixedHeight(row_height + 16)
            else:
                visible_rows = min(len(files), 4)
                self._existing_files_list.setMinimumHeight(
                    visible_rows * row_height + 16)
                self._set_existing_preview_expanded(True)
            self._existing_files_list.setVisible(True)
            self._existing_files_list.scrollToTop()
            self._style_existing_file_items()

        notices = [result["error"]] if result.get("error") else []
        if result.get("files_omitted"):
            notices.append(f"{result['files_omitted']} additional files are not shown.")
        if notices:
            self._existing_preview_lbl.setText("\n".join(notices))
            self._set_label_tone(self._existing_preview_lbl, "warn")
            self._existing_preview_lbl.show()

    def _update_new_preview(self) -> None:
        name = sanitized_project_name(self._new_name_edit.text(), fallback="MySketch")
        parent = self._new_parent_edit.text().strip() or str(Path.home() / "Documents")
        target = Path(parent) / name
        choice = self._language_combo.currentData()
        python = choice == MICROPYTHON
        plc = choice == PLC
        for widget in (self._template_combo, self._cb_include_h, self._cb_include_cpp):
            self._new_form.setRowVisible(widget, not python and not (plc and widget is not self._template_combo))
        if python:
            self._new_preview_lbl.setText(f"{target}\nCreates main.py and a private .venv.")
            return
        if plc:
            for index, label in enumerate(("Empty program (main and loop)", "Blink (PB5 on AVR)")):
                self._template_combo.setItemText(index, label)
            self._new_preview_lbl.setText(f"Target: {target}\nFiles to create: {name}.S "
                                          "(AVR assembly for Uno, Nano and Mega)")
            return
        main = SKETCH_MAINS[choice][1] if choice in SKETCH_MAINS else None
        c_main = main == ".c"
        labels = ((("Empty sketch (main and while loop)", "standard"), ("Blink (PB5 on AVR)", "blink")) if c_main
                  else (("Empty sketch (setup and loop)", "standard"), ("Blink (LED_BUILTIN)", "blink")))
        for index, (label, _value) in enumerate(labels):
            self._template_combo.setItemText(index, label)
        # Arduino C stays 100% C: no .cpp beside a .c main.
        self._cb_include_cpp.setEnabled(not c_main)
        if c_main:
            self._cb_include_cpp.setChecked(False)
        self._cb_include_cpp.setToolTip("Arduino C sketches stay 100% C, with no C++ files." if c_main else "")
        if main is None:
            self._new_preview_lbl.setText(f"Target: {target}\nChoose a sketch type: Arduino C, Arduino C++, "
                                          "PLC or MicroPython.")
            return
        files = [f"{name}{main}"]
        if self._cb_include_h.isChecked():
            files.append(f"{name}.h")
        if self._cb_include_cpp.isChecked():
            files.append(f"{name}.cpp")
        include_note = (f'\nSketch sources include "{name}.h".'
                        if self._cb_include_h.isChecked() else "")
        self._new_preview_lbl.setText(
            f"Target: {target}\n"
            f"Files to create: {', '.join(files)}{include_note}"
        )

    def _recent_start_dir(self) -> str:
        """Start browsing where the latest sketch lives; Documents only without history."""
        try:
            recents = self._backend.get_recent_projects() if self._backend else []
        except Exception:
            recents = []
        for entry in recents or []:
            try:
                project = Path(entry)
                if project.is_dir() and not is_application_codebase_dir(project):
                    return str(project.parent if project.parent.is_dir() else project)
            except (OSError, TypeError, ValueError):
                continue
        return (
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
            or str(Path.home() / "Documents")
        )

    def open_with_native_picker(self) -> bool:
        """Open a sketch straight from the system file picker.

        Returns False when the built-in selector must be shown to report a
        problem or to wait for a pending save; True when nothing is left to show.
        """
        self._tabs.setCurrentIndex(0)
        self._open_path_edit.clear()
        self._existing_status.setText("")
        self._browse_folder()
        if not self._open_path_edit.text().strip():
            return True
        self._open_existing()
        if self.result() == QDialog.DialogCode.Accepted:
            return True
        return bool(self.isEnabled() and not self._existing_status.text().strip())

    def _browse_folder(self) -> None:
        start = self._recent_start_dir()
        # Selecting a source file keeps that exact file as the editor's initial
        # tab; backend validation still applies to its containing project root.
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select a sketch file",
            start,
            "Project Files & Sketches (*.ino *.py *.cpp *.c *.h *.hpp *.txt);;"
            "Arduino Sketches (*.ino);;"
            "MicroPython Sources (*.py);;"
            "C/C++ Source & Headers (*.cpp *.h *.hpp);;"
            "Text Files (*.txt);;"
            "All Files (*.*)"
        )
        if selected:
            p = Path(selected)
            folder = p.parent if p.is_file() else p
            if is_application_codebase_dir(folder):
                self._set_label_tone(self._existing_status, "error")
                self._existing_status.set_icon("error")
                self._existing_status.setText("Cannot select MCU Flasher application folder.")
                return
            self._open_path_edit.setText(str(p))

    def _browse_parent(self) -> None:
        start = self._new_parent_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Select Location", start)
        if folder:
            self._new_parent_edit.setText(folder)

    def _open_existing(self) -> None:
        if self._is_busy():
            self._set_label_tone(self._existing_status, "error")
            self._existing_status.set_icon("error")
            self._existing_status.setText("Changing project is not allowed while an action is in progress.")
            QMessageBox.warning(
                self,
                "Action in Progress",
                "Changing project is not allowed while an action is in progress.\n\n"
                "Please wait for the current action to finish or stop it first.",
            )
            return
        path = self._open_path_edit.text().strip()
        if not path:
            self._set_label_tone(self._existing_status, "error")
            self._existing_status.set_icon("error")
            self._existing_status.setText("Please select a folder path.")
            return
        requested_path = Path(path).expanduser().absolute()
        selected_python = (str(requested_path) if requested_path.suffix.lower() == ".py" and requested_path.is_file()
                           else None)
        try:
            requested_path = requested_path.resolve()
        except (OSError, RuntimeError):
            requested_path = requested_path.absolute()
        selected_file = selected_python or (str(requested_path) if requested_path.is_file() else None)
        p = requested_path
        if p.is_file():
            p = p.parent
        if is_application_codebase_dir(p):
            self._set_label_tone(self._existing_status, "error")
            self._existing_status.set_icon("error")
            self._existing_status.setText("The MCU Flasher application folder cannot be opened as a project.")
            return
        if not p.is_dir():
            self._set_label_tone(self._existing_status, "error")
            self._existing_status.set_icon("error")
            self._existing_status.setText("The specified folder does not exist.")
            return
        self._open_validated_project(p, self._existing_status, selected_file)

    def _open_validated_project(self, folder: Path, status: QLabel, active_file: str | None = None) -> None:
        requested = Path(active_file) if active_file and Path(active_file).suffix.lower() == ".py" else folder
        validation = self._validate_existing_project_folder(requested)
        if validation.get("success") and validation.get("language") == MICROPYTHON:
            from src.modules.micropython_tools import idf_ready
            if not idf_ready():
                self.offer_esp_idf_setup(status)
                return
        if ((validation.get("success") and validation.get("language") == ARDUINO)
                or (not validation.get("success") and validation.get("rename_to"))) and not arduino_ready():
            self.offer_arduino_setup(status)
            return
        if validation.get("python_import"):
            self._offer_python_import(validation["python_import"], status)
            return
        if validation.get("duplicate_main") and not self._confirm_duplicate_main(validation, status):
            return
        rename_to = validation.get("rename_to", "")
        opened = folder
        if not validation.get("success"):
            self._set_label_tone(status, "error")
            status.set_icon("error")
            status.setText(validation.get("error", "Could not open project."))
            if (not rename_to or self._backend is None
                    or not confirm_arduino_folder_rename(self, folder, validation, self._style_project_prompt)):
                return

        def open_selected(in_new_window):
            nonlocal opened, active_file
            if rename_to:
                opened = self._backend.rename_arduino_sketch_folder(str(folder), rename_to)
                if active_file:
                    active_file = str(opened / Path(active_file).name)
                self._open_path_edit.setText(active_file or str(opened))
            return self._open_project(str(opened), in_new_window, active_file)

        self._dispatch_project_action(str(folder), rename_to or folder.name, open_selected,
                                      lambda: self._accept_selected_project(opened), status)

    def _confirm_duplicate_main(self, validation: dict, status: QLabel) -> bool:
        """Two root files each claim the main sketch: open them side by side so the user keeps one."""
        names = validation["duplicate_main"]
        prompt = _ProjectPrompt(self)
        self._style_project_prompt(prompt)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setWindowTitle("Two main sketches")
        prompt.setText(validation.get("warning") or "This sketch has more than one main sketch.")
        prompt.setInformativeText("Open the sketch to compare " + " and ".join(names)
                                  + ". Their tabs show in bold red until you delete all but one.")
        open_button = prompt.addButton("Open to compare", QMessageBox.ButtonRole.AcceptRole)
        cancel = prompt.addButton(QMessageBox.StandardButton.Cancel)
        prompt.setDefaultButton(open_button)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        chosen = prompt.clickedButton() is open_button
        prompt.deleteLater()
        if not chosen:
            self._set_label_tone(status, "error")
            status.set_icon("error")
            status.setText(validation.get("warning", ""))
        return chosen

    def _offer_python_import(self, plan, status: QLabel) -> None:
        if plan.micropython:
            from src.modules.micropython_tools import idf_ready
            if not idf_ready():
                self.offer_esp_idf_setup(status)
                return
        if plan.folder == plan.source.parent and not plan.micropython:
            status.setText(plan.problem)
            return
        prompt = _ProjectPrompt(self)
        self._style_project_prompt(prompt)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setWindowTitle("Create MicroPython sketch?" if plan.micropython else "Organize Python file?")
        if plan.folder != plan.source.parent:
            prompt.setText(f"Move {plan.source.name} into a new folder named “{plan.folder.name}”?")
            prompt.setInformativeText(str(plan.folder))
        else:
            prompt.setText(f"Prepare {plan.source.name} in “{plan.folder.name}”?")
        if plan.micropython:
            prompt.setInformativeText(f"The sketch folder will contain main.py and its own .venv.\n\n{plan.folder}")
        label = "Create Sketch" if plan.micropython else "Move File"
        confirm = prompt.addButton(label, QMessageBox.ButtonRole.AcceptRole)
        cancel = prompt.addButton(QMessageBox.StandardButton.Cancel)
        prompt.setDefaultButton(cancel)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        accepted = prompt.clickedButton() is confirm
        prompt.deleteLater()
        if not accepted or self._is_busy():
            return

        def move():
            if self._backend:
                path = self._backend.import_standalone_python(plan)
            else:
                from main.core.python_project_import import import_python_file
                path = import_python_file(plan)
            self._open_path_edit.setText(str(path))
            return path

        if plan.micropython:
            def open_import(in_new_window):
                path = move()
                return self._open_project(str(path.parent), in_new_window, str(path))

            self._dispatch_project_action(str(plan.folder), plan.folder.name, open_import,
                                          lambda: self._accept_selected_project(plan.folder), status)
        else:
            try:
                path = move()
                self._set_label_tone(status, "muted")
                status.set_icon("ok")
                status.setText(f"Moved {path.name} into {path.parent.name}. {plan.problem}")
            except (OSError, ValueError, RuntimeError) as error:
                self._set_label_tone(status, "error")
                status.set_icon("error")
                status.setText(str(error))

    def _create_project(self) -> None:
        if self._is_busy():
            self._set_label_tone(self._new_status, "error")
            self._new_status.set_icon("error")
            self._new_status.setText("Creating or changing project is not allowed while an action is in progress.")
            QMessageBox.warning(
                self,
                "Action in Progress",
                "Creating or changing project is not allowed while an action is in progress.\n\n"
                "Please wait for the current action to finish or stop it first.",
            )
            return
        name = self._new_name_edit.text().strip()
        parent = self._new_parent_edit.text().strip()
        if not name or not parent:
            self._set_label_tone(self._new_status, "error")
            self._new_status.set_icon("error")
            self._new_status.setText("Project name and location are required.")
            return
        if is_application_codebase_dir(parent):
            self._set_label_tone(self._new_status, "error")
            self._new_status.set_icon("error")
            self._new_status.setText("Cannot create sketch inside MCU Flasher application folder.")
            return

        clean_name = sanitized_project_name(name)
        target = Path(parent).resolve() / clean_name
        tmpl = self._template_combo.currentData() or "standard"
        choice = self._language_combo.currentData()
        if choice not in SKETCH_MAINS:
            self._set_label_tone(self._new_status, "error")
            self._new_status.set_icon("error")
            self._new_status.setText("Choose a sketch type: Arduino C, Arduino C++, PLC or MicroPython.")
            self._language_combo.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        language, main_extension = SKETCH_MAINS[choice]
        if language == MICROPYTHON:
            from src.modules.micropython_tools import idf_ready
            if not idf_ready():
                self.offer_esp_idf_setup(self._new_status)
                return
        elif language == ARDUINO and not arduino_ready():
            self.offer_arduino_setup(self._new_status)
            return

        def create(in_new_window: bool) -> dict:
            options = {
                "include_h": self._cb_include_h.isChecked(),
                "include_cpp": self._cb_include_cpp.isChecked(),
                "template_type": tmpl,
            }
            if language == MICROPYTHON:
                options["language"] = language
            elif main_extension in (".c", ".S"):
                options["main_extension"] = main_extension
                options["include_cpp"] = False
                if main_extension == ".S":
                    options["include_h"] = False
            if self._backend:
                return self._backend.create_project(
                    parent_dir=parent, name=name,
                    open_in_new_window=in_new_window, **options,
                )
            try:
                created = create_project_scaffold(parent, name, **options)
                from main.core.file_utils import ensure_hidden_read_first_md
                ensure_hidden_read_first_md(created)
                return {"success": True}
            except FileExistsError:
                return {"success": False, "error": "That project folder already exists. Open it as an existing project."}

        self._dispatch_project_action(
            str(target),
            clean_name,
            create,
            lambda: self._accept_selected_project(target),
            self._new_status,
        )

    def _load_recents(self) -> None:
        self._recent_languages_revision += 1
        self._recent_list.clear()
        if not self._backend:
            self._btn_open_recent.setEnabled(False)
            self._btn_open_recent.setCursor(Qt.CursorShape.ArrowCursor)
            self._btn_clear_recents.setEnabled(False)
            self._btn_rename_recent.setEnabled(False)
            self._btn_clear_recents.setCursor(Qt.CursorShape.ArrowCursor)
            return
        try:
            recents = self._backend.get_recent_projects()
            paths = []
            for r in recents:
                p = Path(r)
                if p.is_dir() and not is_application_codebase_dir(p):
                    item = QListWidgetItem(f"{p.name}\n{r}")
                    item.setToolTip(r)
                    item.setData(Qt.ItemDataRole.UserRole, r)
                    self._recent_list.addItem(item)
                    paths.append(r)
            has_recents = self._recent_list.count() > 0
            self._btn_open_recent.setEnabled(has_recents)
            self._btn_open_recent.setCursor(Qt.CursorShape.PointingHandCursor if has_recents else Qt.CursorShape.ArrowCursor)
            self._btn_clear_recents.setEnabled(has_recents)
            self._btn_clear_recents.setCursor(Qt.CursorShape.PointingHandCursor if has_recents else Qt.CursorShape.ArrowCursor)
            self._btn_rename_recent.setEnabled(has_recents)
            if has_recents:
                self._recent_list.setCurrentRow(0)
                self._on_recent_clicked(self._recent_list.item(0))
                worker = _ProjectPreviewWorker(self._recent_languages_revision, lambda: _scan_recent_languages(paths))
                worker.signals.finished.connect(self._apply_recent_languages, Qt.ConnectionType.QueuedConnection)
                QThreadPool.globalInstance().start(worker)
            else:
                self._recent_preview_lbl.setText("No recent projects found.")
        except Exception:
            pass

    def _apply_recent_languages(self, revision: int, languages: dict[str, tuple[list[str], bool]]) -> None:
        if revision != self._recent_languages_revision:
            return
        _apply_tags(self._recent_list, languages, lambda item: item.data(Qt.ItemDataRole.UserRole))

    def _apply_open_project_tags(self, revision: int, tags: dict[str, tuple[list[str], bool]]) -> None:
        if revision == self._open_tags_revision:
            _apply_tags(self._open_projects_list, tags,
                        lambda item: str((item.data(Qt.ItemDataRole.UserRole) or {}).get("folder", "")))

    def _on_recent_clicked(self, item: QListWidgetItem | None) -> None:
        if not item:
            self._btn_open_recent.setEnabled(False)
            self._btn_open_recent.setCursor(Qt.CursorShape.ArrowCursor)
            return
        self._btn_open_recent.setEnabled(True)
        self._btn_open_recent.setCursor(Qt.CursorShape.PointingHandCursor)
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        if is_application_codebase_dir(path):
            self._recent_preview_lbl.setText(f"Path: {path}\nApplication codebase (invalid project)")
            return
        files = _get_project_files_fast(path)
        if files:
            summary = ", ".join(files[:6])
            if len(files) > 6:
                summary += f" (+{len(files) - 6} more)"
            self._recent_preview_lbl.setText(f"Path: {path}\nFiles ({len(files)}): {summary}")
        else:
            self._recent_preview_lbl.setText(f"Path: {path}\n(No source files found)")

    def _open_selected_recent(self, item: QListWidgetItem | None = None) -> None:
        if self._is_busy():
            self._recent_preview_lbl.set_icon("error")
            self._recent_preview_lbl.setText("Changing project is not allowed while an action is in progress.")
            QMessageBox.warning(
                self,
                "Action in Progress",
                "Changing project is not allowed while an action is in progress.\n\n"
                "Please wait for the current action to finish or stop it first.",
            )
            return
        # QPushButton.clicked passes its checked state (False) here, which is not an item:
        # "Open selected" used to return at once and never open anything.
        if not isinstance(item, QListWidgetItem):
            item = self._recent_list.currentItem()
        if not item:
            self._recent_preview_lbl.set_icon("warning")
            self._recent_preview_lbl.setText("Choose a recent project to open.")
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        p = Path(path)
        if not p.is_dir():
            self._recent_preview_lbl.set_icon("warning")
            self._recent_preview_lbl.setText(f"Folder no longer exists: {path}")
            return
        if is_application_codebase_dir(p):
            self._recent_preview_lbl.set_icon("error")
            self._recent_preview_lbl.setText("The MCU Flasher application folder cannot be opened as a project.")
            return
        self._open_validated_project(p, self._recent_preview_lbl)

    def _rename_selected_recent(self) -> None:
        item = self._recent_list.currentItem()
        path = item.data(Qt.ItemDataRole.UserRole) if item else ""
        if not path or self._is_busy() or self._backend is None:
            return

        def renamed(new_path: str) -> None:
            if new_path:
                self._load_recents()  # The refresh: the list shows the new name.

        rename = getattr(self.parent(), "rename_sketch_project", None)
        if callable(rename):
            rename(path, done=renamed)
        else:
            from main.qt.sketch_rename import rename_closed_sketch
            renamed(rename_closed_sketch(self, self._backend, path))

    def _clear_recents(self) -> None:
        if self._backend:
            self._backend.clear_recent_projects()
        self._recent_languages_revision += 1
        self._recent_list.clear()
        self._recent_preview_lbl.setText("Recent projects history cleared.")
        self._btn_open_recent.setEnabled(False)
        self._btn_open_recent.setCursor(Qt.CursorShape.ArrowCursor)
        self._btn_clear_recents.setEnabled(False)
        self._btn_rename_recent.setEnabled(False)
        self._btn_clear_recents.setCursor(Qt.CursorShape.ArrowCursor)

    def _choose_project_window(self, project_name: str) -> bool | None:
        """Ask whether this project belongs in this workspace or another."""
        if self._is_busy():
            return None
        if not self._allow_window_choice:
            return False

        prompt = _ProjectPrompt(self)
        self._style_project_prompt(prompt)
        prompt.setIconPixmap(icon("project", self._dialog_palette["CYAN"], size=36).pixmap(36, 36))
        prompt.setWindowTitle("Choose Project Window")
        prompt.setText(f"Where would you like to open ‘{project_name}’?")
        prompt.setInformativeText(
            "Current window switches this workspace to the selected project. "
            "New window keeps this project, editor and hardware selection open here."
        )
        current = prompt.addButton("This window", QMessageBox.ButtonRole.AcceptRole)
        current.setAccessibleName("Open in current window")
        new_window = prompt.addButton("New window", QMessageBox.ButtonRole.ActionRole)
        new_window.setAccessibleName("Open in a new window")
        cancel = prompt.addButton(QMessageBox.StandardButton.Cancel)
        prompt.setDefaultButton(current)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        clicked = prompt.clickedButton()
        if clicked is current:
            return False
        if clicked is new_window:
            return True
        return None

    def _style_project_prompt(self, prompt: QMessageBox) -> None:
        """Keep native choice prompts readable and aligned with the active glass theme."""
        try:
            from main.core.config import get_theme_mode
            from main.qt.theme import get_palette
            mode = getattr(self, "_theme_mode", None) or get_theme_mode()
            pal = get_palette(mode)
        except Exception:
            mode, pal = "light", {}
        text = pal.get("TEXT", "#e0e6ed")
        cyan = pal.get("CYAN", "#00d2ff")
        from main.qt.theme import liquid_button_sheet
        prompt.setStyleSheet(f"""
            QMessageBox {{ background: transparent; color: {text}; }}
            QMessageBox QLabel {{ color: {text}; background: transparent; font-size: 12px; }}
        """ + liquid_button_sheet(mode, "glass", radius=11, selector="QMessageBox QPushButton",
                                  padding="7px 12px") + f"""
            QMessageBox QPushButton {{ min-width: 82px; }}
            QMessageBox QPushButton:focus, QMessageBox QPushButton:default {{ border: 2px solid {cyan}; padding: 6px 11px; }}
        """)

    def _prepare_current_window_switch(
        self,
        target: str,
        callback: Callable[[bool, str, bool], None],
        on_wait: Callable[[], None] | None = None,
    ) -> None:
        """Protect the current editor before replacing its active project."""
        backend = self._backend
        parent = self.parent()
        if (backend and (backend.is_busy or getattr(backend, "active_operation", None) is not None)) or \
                (parent and getattr(parent, "_active_operation", None) is not None):
            callback(False, "Changing project is not allowed while an action is in progress.", False)
            return

        try:
            current_dir = Path(backend.sketch_dir_path).resolve() if backend else None
            target_dir = Path(target).resolve()
            if current_dir == target_dir:
                callback(True, "", False)
                return
        except (OSError, TypeError, ValueError):
            pass

        ghost = getattr(parent, "_ghost_sketch", None)
        if backend and getattr(backend, "is_ghost_sketch", False) is True and ghost is not None:
            ghost.confirm_leave(lambda ready: callback(ready, "", not ready))
            return

        warning = getattr(parent, "project_session_warning", lambda: "")()
        dirty = bool(backend and any(getattr(backend, "modified_files", {}).values()))
        if not dirty:
            from main.qt.session_confirmation import confirm_session_end
            ready = not warning or confirm_session_end(
                self, "Switch project?", warning, "End Sessions and Switch")
            callback(ready, "", not ready)
            return

        prompt = _ProjectPrompt(self)
        self._style_project_prompt(prompt)
        prompt.setIconPixmap(icon("warning", self._dialog_palette["YELLOW"], size=36).pixmap(36, 36))
        prompt.setWindowTitle("Unsaved Editor Changes")
        prompt.setText("The current project has unsaved editor changes.")
        message = "Save them before switching, discard them and continue, or cancel this project change."
        prompt.setInformativeText(message + ("\n\n" + warning if warning else ""))
        save = prompt.addButton("Save All", QMessageBox.ButtonRole.AcceptRole)
        save.setAccessibleName("Save all changes and continue")
        discard = prompt.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        discard.setAccessibleName("Discard changes and continue")
        cancel = prompt.addButton(QMessageBox.StandardButton.Cancel)
        prompt.setDefaultButton(save)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        clicked = prompt.clickedButton()
        if clicked is discard:
            callback(True, "", False)
            return
        if clicked is not save:
            callback(False, "", True)
            return

        editor = getattr(parent, "_editor_panel", None)
        save_all = getattr(editor, "trigger_save_all", None)
        if not callable(save_all):
            callback(False, "The editor could not confirm that its changes were saved.", False)
            return
        if on_wait:
            on_wait()
        save_all(
            callback=lambda: callback(True, "", False),
            failure_callback=lambda: callback(False, "Save All failed or timed out; the project was left open.", False),
        )

    def _accept_selected_project(self, project: Path) -> None:
        self.selected_project = project
        self.accept()

    def _dispatch_project_action(
        self,
        target: str,
        project_name: str,
        action: Callable[[bool], dict],
        on_success: Callable[[], None],
        status_label: QLabel,
    ) -> None:
        if self._is_busy():
            status_label.set_icon("error")
            status_label.setText("Changing project is not allowed while an action is in progress.")
            return
        in_new_window = self._choose_project_window(project_name)
        if in_new_window is None:
            return

        state = {"finished": False, "waiting": False}

        def begin_wait() -> None:
            if state["waiting"]:
                return
            state["waiting"] = True
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            self.setEnabled(False)
            QApplication.processEvents()

        def end_wait() -> None:
            if not state["waiting"]:
                return
            state["waiting"] = False
            QApplication.restoreOverrideCursor()
            self.setEnabled(True)

        def finish(result: dict | None = None, error: str = "", cancelled: bool = False) -> None:
            if state["finished"]:
                return
            if result is None and not error and cancelled:
                state["finished"] = True
                end_wait()
                return
            if result is not None and result.get("success"):
                state["finished"] = True
                end_wait()
                on_success()
                return

            state["finished"] = True
            end_wait()
            message = error or (result or {}).get("error", "Could not open project")
            self._set_label_tone(status_label, "error")
            status_label.set_icon("error")
            status_label.setText(f"{message}")
            if result and result.get("already_open"):
                QMessageBox.information(
                    self,
                    "Project Already Open",
                    f"The sketch project '{project_name}' is already open in another window.\n\n"
                    "Switched focus to the active window.",
                )

        def perform() -> None:
            if self._is_busy():
                finish(error="Changing project is not allowed while an action is in progress.")
                return
            begin_wait()
            try:
                old_ghost = (str(self._backend.sketch_dir_path) if self._backend
                             and getattr(self._backend, "is_ghost_sketch", False) is True else "")
                result = action(bool(in_new_window))
                if result.get("success") and not in_new_window and old_ghost:
                    owner = getattr(self.parent(), "_ghost_sketch", None)
                    if owner is not None:
                        owner.release_after_switch(old_ghost)
                finish(result)
            except Exception as exc:
                finish(error=str(exc))

        if not in_new_window and self._allow_window_choice:
            self._prepare_current_window_switch(
                target,
                lambda ready, error, cancelled: perform() if ready else finish(error=error, cancelled=cancelled),
                on_wait=begin_wait,
            )
        else:
            perform()

    def _open_project(
        self,
        path: str,
        open_in_new_window: bool = False,
        active_file: str | None = None,
    ) -> dict:
        if not self._backend:
            return {"success": True}
        if open_in_new_window:
            result = self._backend.open_project_window(active_file or path)
            if result.get("success") and result.get("already_open"):
                from main.core.config import focus_project_window
                # Closing a modal picker can reactivate its parent; focus the
                # requested project after the dialog has finished closing.
                hwnd, pid = result.get("owner_hwnd", 0), result.get("owner_pid", 0)
                QTimer.singleShot(250, lambda: focus_project_window(hwnd, pid))
            return result
        try:
            same_project = Path(self._backend.sketch_dir_path).resolve() == Path(path).resolve()
        except (OSError, TypeError, ValueError):
            same_project = False
        if same_project:
            if active_file:
                set_active_file = getattr(self._backend, "set_active_file", None)
                if callable(set_active_file):
                    set_active_file(active_file)
                editor = getattr(self.parentWidget(), "_editor_panel", None)
                if editor and hasattr(editor, "open_file"):
                    editor.open_file(active_file)
            return {"success": True, "already_current": True}
        if active_file:
            return self._backend.open_project(path, active_file=active_file)
        return self._backend.open_project(path)

    def _validate_existing_project_folder(self, folder: Path) -> dict:
        """Use the backend's no-mutation project check before window prompts."""
        if self._backend and hasattr(self._backend, "validate_existing_project_folder"):
            try:
                return self._backend.validate_existing_project_folder(str(folder))
            except Exception as exc:
                return {"success": False, "error": str(exc)}
        if folder.is_file() and folder.suffix.lower() == ".py":
            result = inspect_sketch_root(folder.parent)
            if not result["success"] or result.get("language") != MICROPYTHON or is_shared_folder(folder.parent):
                return {"success": False, "python_import": inspect_python_import(folder)}
            return result
        return inspect_sketch_root(folder)

    def _setup_open_projects_tab(self) -> None:
        tab, layout, actions = self._make_tab("Open windows")
        hint = QLabel("Open the selected sketch folder, or show its workspace.", tab)
        hint.setWordWrap(True)
        hint.setMinimumWidth(0)
        hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        folder_row = QHBoxLayout()
        folder_row.addWidget(hint, 1)
        self._open_folder_btn = self._action("Open folder", "secondary", self._open_project_folder, tab)
        folder_row.addWidget(self._open_folder_btn)
        layout.addLayout(folder_row)
        self._open_projects_list = QListWidget(tab)
        tips_only_when_cut(self._open_projects_list)
        self._open_projects_list.setItemDelegate(SketchRowDelegate(self._open_projects_list))
        self._open_tags_revision = 0
        self._open_projects_list.setMinimumHeight(90)
        self._open_projects_list.itemDoubleClicked.connect(self._open_project_folder)
        layout.addWidget(self._open_projects_list, 1)
        self._open_projects_status = QLabel(tab)
        self._open_projects_status.setWordWrap(True)
        layout.addWidget(self._open_projects_status)
        self._btn_refresh_projects = self._action("Refresh", "secondary", self._load_open_projects, tab)
        self._focus_project_btn = self._action("Show window", "primary", self._focus_open_project, tab)
        actions.addWidget(self._btn_refresh_projects)
        actions.addStretch()
        actions.addWidget(self._focus_project_btn)
        self._tabs.currentChanged.connect(lambda index: self._load_open_projects()
                                          if self._tabs.widget(index) is tab else None)
        self._load_open_projects()

    def _load_open_projects(self) -> None:
        from main.core.config import get_open_projects
        self._open_projects_list.clear()
        self._open_tags_revision += 1
        folders = []
        for project in get_open_projects():
            folder = Path(project["folder"])
            label = folder.name + (" (this window)" if project["current"] else "")
            item = QListWidgetItem(f"{label}\n{folder}")
            item.setToolTip(str(folder))
            item.setData(Qt.ItemDataRole.UserRole, project)
            self._open_projects_list.addItem(item)
            folders.append(str(folder))
        if folders:
            # Saved and Ghost sketches alike: the tags come from each window's sketch folder.
            worker = _ProjectPreviewWorker(self._open_tags_revision, lambda: _scan_recent_languages(folders))
            worker.signals.finished.connect(self._apply_open_project_tags, Qt.ConnectionType.QueuedConnection)
            QThreadPool.globalInstance().start(worker)
        has_projects = self._open_projects_list.count() > 0
        self._focus_project_btn.setEnabled(has_projects)
        self._open_folder_btn.setEnabled(has_projects)
        if has_projects:
            self._open_projects_list.setCurrentRow(0)
        self._open_projects_status.setText("" if has_projects else "No sketch windows are open yet.")

    def _open_project_folder(self, item=None) -> None:
        if not isinstance(item, QListWidgetItem):
            item = self._open_projects_list.currentItem()
        if item is None:
            return
        project = item.data(Qt.ItemDataRole.UserRole)
        folder = str(project.get("folder", ""))
        if folder and not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
            self._open_projects_status.setText("The project folder could not open. Check that your file manager is available.")

    def _setup_cloud_tab(self) -> None:
        from main.qt.cloud_sketch_panel import CloudSketchPanel
        self._cloud_panel = CloudSketchPanel(self._backend, self._tabs)
        self._tabs.addTab(self._cloud_panel, "Cloud")
        self._cloud_panel.cloud_opened.connect(self._cloud_opened)

    def _cloud_opened(self, path: str) -> None:
        self.cloud_window_opened = True
        # Cloud always opens an independent workspace. Finish the selector in
        # both startup and workspace flows once that window owns the sketch.
        self.reject()

    def done(self, code) -> None:
        panel = getattr(self, "_cloud_panel", None)
        if (panel and (panel._busy or panel._waiting_for_save)
                and self.selected_project is None and not self.cloud_window_opened):
            panel._status.setText("Wait for the cloud operation to finish before closing the project selector.")
            return
        if panel:
            panel.dispose()
        self._recent_languages_revision += 1
        self._open_tags_revision += 1
        self._existing_preview_timer.stop()
        self._existing_preview_revision += 1
        self._existing_preview_pending = None
        super().done(code)

    def _focus_open_project(self, item=None) -> None:
        if self._is_busy():
            self._open_projects_status.setText("Project switching is unavailable while an action is running.")
            return
        from main.core.config import find_project_window, focus_project_window
        if not isinstance(item, QListWidgetItem):
            item = self._open_projects_list.currentItem()
        if item is None:
            return
        project = item.data(Qt.ItemDataRole.UserRole)
        owner = find_project_window(project["folder"])
        if not owner:
            self._load_open_projects()
            self._open_projects_status.setText("That project window has closed.")
            return
        if project["current"] and self.parentWidget():
            self.reject()
            self.parentWidget().raise_()
            self.parentWidget().activateWindow()
        elif focus_project_window(owner.get("hwnd", 0), owner.get("pid", 0)):
            self.reject()
            hwnd, pid = owner.get("hwnd", 0), owner.get("pid", 0)
            QTimer.singleShot(250, lambda: focus_project_window(hwnd, pid))
        else:
            self._open_projects_status.setText("Select this project window from your desktop.")
