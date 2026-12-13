#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.qt.toolbar — Top toolbar and secondary controls bar for MCU Flasher.

Native widgets stay owned by the toolbar or its compact popup. Resizing must
never expose an unparented label or action as an independent desktop window.

Structure:
  1. Primary Toolbar (QToolBar) — logo, action buttons (Compile, Upload,
     Stop, Clean, Save, Save All, Reload, Modify), sketch path label
  2. Secondary Controls (QWidget bar) — Board selector, Port selector,
     Upload Speed, Options checkboxes, view toggles, Settings, Workbench

All backend calls are dispatched via the MCUWebBackendAPI instance.
UI state updates (busy / idle) come from the MCUSignals bus.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from main.web_bridge import MCUWebBackendAPI

# pyrefly: ignore [missing-import]
from PySide6.QtCore import Qt, Slot, Signal, QTimer, QSize, QPoint, QEvent, QStandardPaths
# pyrefly: ignore [missing-import]
from PySide6.QtGui import QColor, QPainter, QPen, QIcon
# pyrefly: ignore [missing-import]
from PySide6.QtWidgets import (
    QToolBar, QWidget, QHBoxLayout, QVBoxLayout, QGridLayout, QBoxLayout,
    QPushButton, QLabel, QComboBox, QCheckBox,
    QSizePolicy, QFrame, QStyleOptionComboBox, QStyleOptionButton, QStylePainter, QStyle,
    QMessageBox, QApplication, QScrollArea, QFileDialog,
)

# ─────────────────────────────────────────────────────────────────────────────
# Constants (mirror main.core.constants defaults)
# ─────────────────────────────────────────────────────────────────────────────
from main.core.constants import ESP_UPLOAD_SPEEDS, MONITOR_BAUD_RATES
from main.core.ghost_sketch import ghost_sketch_title
from main.core.theme import Theme
from main.qt.icons import ActionButton as QPushButton, SketchStatusIcon, icon
from main.qt.theme import shortcut_tip

DEFAULT_BAUD          = 115200
DEFAULT_UPLOAD_SPEED  = 460800
VALID_BAUD_RATES      = list(MONITOR_BAUD_RATES)
UPLOAD_SPEEDS         = list(ESP_UPLOAD_SPEEDS)


from main.qt.icons import IconLabel as QLabel
from main.core.log_colors import glass_inks

# Space between a toolbar's contents and the edge of its sheet of glass.
_BAR_SHEET_PADDING = 12
_TINY_BAR_SHEET_PADDING = 6
# The least space between the title, the build actions and the project actions.
# Below this the three groups read as one crowded row, so a shorter layout is chosen.
_BAR_GROUP_GAP = 12
# Where there is room the build actions sit centered in the window, but never
# closer than this to either neighbour; with less room the two gaps stay equal.
_BAR_GROUP_GAP_WIDE = 48
# The Controls row's margins and spacing around what it measures.
_CONTROLS_CHROME = 50
_WORKBENCH_LABEL = "Workbench"
_HIDE_WORKBENCH_LABEL = "Hide Workbench"
# Export for Android returns with the Android app, which is still in progress (owner, 2026-12-07).
ANDROID_EXPORT_VISIBLE = False


def _css_color(value: str) -> QColor:
    """A color from a glass token, whose alpha QColor's own parser would not read."""
    if value.startswith("rgba("):
        red, green, blue, alpha = (int(part) for part in value[5:-1].split(","))
        return QColor(red, green, blue, alpha)
    return QColor(value)


class _DeveloperLogoLabel(QLabel):
    """Logo label that reports one activation for each completed left click."""

    clicked = Signal()

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self._left_pressed = False

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._left_pressed = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._left_pressed = True
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            activate = self._left_pressed and self.rect().contains(event.position().toPoint())
            self._left_pressed = False
            if activate:
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


# The window shortcuts (MainWindow._setup_shortcuts) of these buttons, named on hover.
_SHORTCUTS = {"btn-compile": ("Compile", "Ctrl+R"), "btn-upload": ("Upload", "Ctrl+U"),
              "btn-save": ("Save", "Ctrl+S"), "btn-save-all": ("Save All", "Ctrl+Shift+S"),
              "btn-project": ("Project", "Ctrl+O")}


class _ShortcutButton(QPushButton):
    """An action button whose hover card shows its shortcut beside whatever its state says."""

    def setToolTip(self, text):
        shortcut = _SHORTCUTS.get(self.objectName())
        if not shortcut:
            super().setToolTip(text)
            return
        super().setToolTip(shortcut_tip(*shortcut, text))
        # Assistive tools read the description as plain text, not the card's markup.
        self.setAccessibleDescription(f"{text} Shortcut: {shortcut[1]}." if text else f"Shortcut: {shortcut[1]}.")


def _make_action_btn(text: str, tooltip: str, object_name: str,
                     color: str = "", hover_color: str = "") -> QPushButton:
    """Create an action button for the primary toolbar."""
    btn = _ShortcutButton(text)
    btn.setObjectName(object_name)
    btn.setToolTip(tooltip)
    btn.setFixedHeight(30)
    btn.setStyleSheet("padding: 3px 8px;")
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


class CompactDropdownPopup(QWidget):
    """
    Frameless, floating dropdown menu for compact mode actions and options.
    Auto-closes on focus loss, outside click, or Escape key.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        from main.qt.combo_popup import PopupBackdrop, prepare_popup
        from main.qt.glass import _theme_name
        prepare_popup(self)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._dispatching = False
        self._backdrop = PopupBackdrop(self)
        self._backdrop.mode = _theme_name()
        self._backdrop.lower()
        body = QWidget(self)
        body.setObjectName("compact-popup-body")
        body.setStyleSheet("QWidget#compact-popup-body { background: transparent; border: none; }")
        self._layout = QVBoxLayout(body)
        self._layout.setContentsMargins(6, 6, 6, 6)
        self._layout.setSpacing(4)
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("compact-popup-scroll")
        self._scroll.setStyleSheet("QScrollArea#compact-popup-scroll, QScrollArea#compact-popup-scroll > QWidget { background: transparent; border: none; }")
        self._scroll.viewport().setAutoFillBackground(False)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(body)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._scroll)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._backdrop.setGeometry(self.rect())
        self._backdrop.lower()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        # Qt.Popup may dismiss through hide rather than close on an outside
        # click. Menus are rebuilt from live state and must not accumulate.
        self.deleteLater()

    def add_button(
        self,
        text: str,
        callback,
        normal_bg: str,
        hover_bg: str,
        enabled: bool = True,
        custom_style: str = "",
    ) -> QPushButton:
        btn = QPushButton(text, self)
        btn.setFixedHeight(28)
        btn.setCursor(
            Qt.CursorShape.PointingHandCursor
            if enabled
            else Qt.CursorShape.ArrowCursor
        )
        btn.setEnabled(enabled)
        from main.core.theme import Theme
        from main.qt.theme import glass_tokens
        from main.qt.glass import _theme_name
        glass = glass_tokens(_theme_name())

        if custom_style:
            btn.setStyleSheet(custom_style)
        else:
            style = (
                f"QPushButton {{"
                f"  background-color: {glass['well']};"
                f"  color: {Theme.TEXT};"
                f"  border: 1px solid {glass['rim']};"
                f"  border-radius: 6px;"
                f"  padding: 3px 12px;"
                f"  font-size: 11px;"
                f"  font-weight: 600;"
                f"  text-align: center;"
                f"}}"
                f"QPushButton:hover {{"
                f"  background-color: {glass['button_hover']};"
                f"  border: 1px solid {Theme.CYAN};"
                f"  color: {Theme.TEXT_BRIGHT};"
                f"}}"
                f"QPushButton:pressed {{"
                f"  background-color: {glass['chip']};"
                f"  color: {glass['chip_ink']};"
                f"  border: 1px solid {Theme.CYAN};"
                f"}}"
                f"QPushButton:disabled {{"
                f"  background-color: {glass['well']};"
                f"  color: {glass['disabled_ink']};"
                f"  border: 1px solid {glass['rim']};"
                f"}}"
            )
            btn.setStyleSheet(style)

        def _on_click():
            if self._dispatching:
                return
            self._dispatching = True
            # Let the native popup release its input grab and finish deletion
            # before an action opens a modal dialog (notably Settings on Windows).
            owner = self.parentWidget() or QApplication.instance()
            self.destroyed.connect(lambda: QTimer.singleShot(0, owner, callback))
            self.close()

        btn.clicked.connect(_on_click)
        self._layout.addWidget(btn)
        return btn

    def show_below(
        self,
        anchor_widget: QWidget,
        min_width: int = 0,
        alignment: str = "left",
    ) -> None:
        self.adjustSize()
        req_w = max(min_width, self._layout.sizeHint().width() + 16)
        req_h = self._layout.sizeHint().height()

        anchor_pos = anchor_widget.mapToGlobal(QPoint(0, 0))
        anchor_w = anchor_widget.width()
        anchor_h = anchor_widget.height()

        if alignment == "right":
            # Right-align with anchor: dropdown extends inward (leftward) into the window
            x = anchor_pos.x() + anchor_w - req_w
        elif alignment == "center":
            # Symmetrically center under anchor
            x = anchor_pos.x() + (anchor_w - req_w) // 2
        else:
            # Left-align with anchor
            x = anchor_pos.x()

        y = anchor_pos.y() + anchor_h + 2

        # 1. Constrain strictly within top-level parent window bounds
        win = anchor_widget.window()
        if win:
            win_pos = win.mapToGlobal(QPoint(0, 0))
            win_left = win_pos.x()
            win_right = win_left + win.width()
            if x + req_w > win_right - 6:
                x = max(win_left + 6, win_right - req_w - 6)
            if x < win_left + 6:
                x = win_left + 6

        from main.qt.responsive import work_area
        from src.modules.ui_metrics import fit_rect
        area = work_area(anchor_widget)
        opens_below = True
        if y + req_h > area.y + area.height - 8:
            y = anchor_pos.y() - req_h - 2
            opens_below = False
        self.setGeometry(*fit_rect(x, y, req_w, req_h, area, margin=8))
        self.show()
        self.raise_()
        # The menu fades in and slides from its button; the native window never moves.
        from main.qt.motion import PopupMotion
        self._motion = PopupMotion(self)
        self._motion.start((self._backdrop, self._scroll), opens_below=opens_below)


class PrimaryToolbar(QToolBar):
    """
    Top-level action toolbar: logo + action buttons + sketch path label.
    Mirrors UILayoutMixin title_frame + inner_actions.
    """

    # Emitted when user clicks sketch label or folder icon
    open_sketch_requested  = Signal()
    select_sketch_requested = Signal()

    def __init__(self, backend: "MCUWebBackendAPI", parent: QWidget | None = None):
        super().__init__("Primary Actions", parent)
        self._backend = backend
        # The native toolbar travels with the editor, but project state and
        # callbacks continue to belong to its original workspace.
        self._workspace_window = parent.window() if parent is not None else None
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMovable(False)
        self.setFloatable(False)
        self.setIconSize(__import__("PySide6.QtCore", fromlist=["QSize"]).QSize(16, 16))
        self.setObjectName("primary-toolbar")
        self._current_sketch_path: str = ""
        self._logo_click_count: int = 0
        self._logo_click_timer = QTimer(self)
        self._logo_click_timer.setSingleShot(True)
        self._logo_click_timer.timeout.connect(self._on_logo_click_timeout)
        self._owner_dialog: QWidget | None = None
        self._in_reflow = False
        self._reflow_timer = QTimer(self)
        self._reflow_timer.setSingleShot(True)
        self._reflow_timer.timeout.connect(lambda: self.set_responsive_width(self.width()))
        # An idle phase can arrive before the operation thread has finished
        # unmapping storage or restoring its serial session. The backend keeps
        # rejecting builds until that thread exits; reflect that same boundary
        # and recheck only while this short completion tail is still active.
        self._action_state_timer = QTimer(self)
        self._action_state_timer.setSingleShot(True)
        self._action_state_timer.setInterval(100)
        self._action_state_timer.timeout.connect(self._update_action_button_states)
        # The Resources window is another process: follow whether it is on screen.
        self._resources_up = False
        self._resources_timer = QTimer(self)
        self._resources_timer.setInterval(750)
        self._resources_timer.timeout.connect(self._follow_resources_window)
        self._resources_timer.start()
        self._setup_widgets()

    def _workspace(self):
        return self._workspace_window or self.window()

    def move_to_window(self, host, *, before=None) -> None:
        """Transfer this action row without duplicating actions or shortcuts."""
        if self._actions_popup is not None:
            self._actions_popup.close()
            self._actions_popup = None
        self._reflow_timer.stop()
        visible = not self.isHidden()
        previous = self.window()
        # Spacers fixed for this window must not overflow the next one's first layout.
        for spacer in (self.sp_left, self.sp_right):
            spacer.setFixedWidth(8)
        if previous is not host:
            previous.removeToolBar(self)
            if before is not None:
                host.insertToolBar(before, self)
                # insertToolBar shares the target's row. Preserve the separate
                # Controls row when restoring the workspace's native layout.
                host.insertToolBarBreak(before)
            else:
                host.addToolBar(Qt.ToolBarArea.TopToolBarArea, self)
        self.setVisible(visible)
        short = host.height() < 350
        if bool(self.property("shortScreen")) != short:
            self.setProperty("shortScreen", short)
            self.style().unpolish(self)
            self.style().polish(self)
        self.set_responsive_width(self.width())

    def _setup_widgets(self) -> None:
        # ── 1. Left: Logo / Title (Stealth trigger: exactly 5 clicks opens owner portal) ──
        self.logo = _DeveloperLogoLabel("MCU Flasher by Naph")
        self.logo.setStyleSheet(
            "color: #56cfbf; font-size: 14px; font-weight: 700; font-family: 'Montserrat', 'Segoe UI', sans-serif; background: transparent;"
        )
        self.logo.setContentsMargins(_BAR_SHEET_PADDING, 0, 0, 0)
        self.logo.setCursor(Qt.CursorShape.ArrowCursor)
        self.logo.clicked.connect(self._on_logo_click)
        self.addWidget(self.logo)

        # ── 2. Left Expanding Spacer ────────────────────────────────────────
        self.sp_left = QWidget()
        self.sp_left.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.addWidget(self.sp_left)

        # ── 3. Centered Actions Container ───────────────────────────────────
        self.actions_container = QWidget(self)
        self.actions_container.setStyleSheet("background: transparent;")
        ac_layout = QHBoxLayout(self.actions_container)
        ac_layout.setContentsMargins(0, 0, 0, 0)
        ac_layout.setSpacing(4)


        # Compile (Green)
        self.btn_compile = _make_action_btn("Compile", "Compile sketch", "btn-compile",
                                            "#1a5c3a", "#216e46")
        self.btn_compile.clicked.connect(self._do_compile)
        ac_layout.addWidget(self.btn_compile)

        # Upload (Blue/Purple)
        self.btn_upload = _make_action_btn("Upload", "Compile & upload", "btn-upload",
                                           "#1a4a6e", "#1f5a88")
        self.btn_upload.clicked.connect(self._do_upload)
        ac_layout.addWidget(self.btn_upload)

        # Stop (Red)
        self.btn_stop = _make_action_btn("Stop", "Cancel current operation", "btn-stop",
                                         "#6e2020", "#882828")
        self.btn_stop.clicked.connect(self._do_stop)
        self.btn_stop.setEnabled(False)
        ac_layout.addWidget(self.btn_stop)

        # Clean (Dark Gray)
        self.btn_clean = _make_action_btn("Clean", "Clean build cache", "btn-clean",
                                          "#2d3748", "#3a4a60")
        self.btn_clean.clicked.connect(self._do_clean)
        ac_layout.addWidget(self.btn_clean)

        # Separator between build actions and file actions
        sep = QFrame()
        sep.setObjectName("toolbar-sep")
        sep.setFrameShape(QFrame.Shape.VLine)
        ac_layout.addWidget(sep)
        self._action_sep = sep

        # Save (Green)
        self.btn_save = _make_action_btn("Save", "Save current file", "btn-save",
                                         "#1a5c3a", "#216e46")
        self.btn_save.clicked.connect(self._do_save)
        ac_layout.addWidget(self.btn_save)

        # Save All (Blue)
        self.btn_save_all = _make_action_btn("Save All", "Save all open files", "btn-save-all",
                                             "#1a4a6e", "#1f5a88")
        self.btn_save_all.clicked.connect(self._do_save_all)
        ac_layout.addWidget(self.btn_save_all)
        self._autosave_on = None
        self._saves_hidden = False
        try:
            from main.qt.signals import signals as _save_signals
            # A bound slot: Qt disconnects it when this toolbar is destroyed.
            _save_signals.autosave_settings_changed.connect(self._on_autosave_settings_changed)
        except Exception:
            pass

        # Reload (Dark Gray)
        self.btn_reload = _make_action_btn("Reload", "Reload current file from disk", "btn-reload",
                                           "#2d3748", "#3a4a60")
        self.btn_reload.clicked.connect(self._do_reload)
        ac_layout.addWidget(self.btn_reload)

        self.btn_export_android = _make_action_btn(
            "Export for Android", "Export a verified ESP32 build", "btn-export-android", "#2d3748", "#3a4a60",
        )
        self.btn_export_android.set_icon("save")
        self.btn_export_android.clicked.connect(self._do_export_android)
        self.btn_export_android.setEnabled(False)
        self.btn_export_android.setVisible(ANDROID_EXPORT_VISIBLE)
        ac_layout.addWidget(self.btn_export_android)

        # Files are added with the source tabs' + chip and renamed or deleted from a
        # tab's context menu, so the Actions row has no separate Modify button.

        # Secondary actions collapse only when their measured content cannot fit.
        self.btn_actions_dropdown = _make_action_btn(
            "Actions ",
            "More actions (Stop, Clean, Save, Reload" + (", Export for Android)" if ANDROID_EXPORT_VISIBLE else ")"),
            "btn-actions-dropdown",
            "#2d3748", "#3a4a60"
        )
        # Every other action in this row carries its mark; a text-only button looked
        # like a different kind of control. Not the Controls row's settings sliders.
        self.btn_actions_dropdown.set_icon("details")
        self.btn_actions_dropdown.clicked.connect(self._toggle_actions_menu)
        self.btn_actions_dropdown.setVisible(False)
        ac_layout.addWidget(self.btn_actions_dropdown)

        self._actions_popup = None
        self._is_compact = False

        self.addWidget(self.actions_container)

        # ── 4. Right Expanding Spacer ───────────────────────────────────────
        self.sp_right = QWidget()
        self.sp_right.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.addWidget(self.sp_right)

        # ── 5. Right Container (Sketch path + Project + Download) ────────────
        self.right_container = QWidget(self)
        self.right_container.setStyleSheet("background: transparent;")
        rc_layout = QHBoxLayout(self.right_container)
        # QToolBarLayout's own margins must stay equal, so the clearance from the rounded
        # sheet is here and on the logo. Without it the last button runs past the sheet.
        rc_layout.setContentsMargins(0, 0, _BAR_SHEET_PADDING, 0)
        rc_layout.setSpacing(4)

        # Windows only, until this copy lives in Program Files: Ubuntu's setup installs the copy All Apps runs.
        import sys
        from src.modules.platform_runtime import in_recommended_folder
        self.lbl_folder_info = QLabel()
        self.lbl_folder_info.setPixmap(icon("info").pixmap(16, 16))
        self.lbl_folder_info.setStyleSheet("background: transparent;")
        self.lbl_folder_info.setToolTip("Where to keep this MCU Flasher folder")
        self.lbl_folder_info.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lbl_folder_info.mousePressEvent = lambda e: self._show_folder_advice()
        self._folder_advice = sys.platform == "win32" and not in_recommended_folder()
        self.lbl_folder_info.setVisible(self._folder_advice)
        rc_layout.addWidget(self.lbl_folder_info)

        # Sketch path label
        self.lbl_sketch_icon = SketchStatusIcon(self.right_container)
        self.lbl_sketch_icon.setStyleSheet("color: #56cfbf; font-size: 13px; font-family: 'Segoe UI Emoji', sans-serif; background: transparent;")
        self.lbl_sketch_icon.setToolTip(shortcut_tip("Project", "Ctrl+O", "Open a project in this window or a new window"))
        self.lbl_sketch_icon.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lbl_sketch_icon.mousePressEvent = lambda e: self._on_new_project()
        rc_layout.addWidget(self.lbl_sketch_icon)

        self.lbl_sketch = QLabel("(no project)")
        self.lbl_sketch.setStyleSheet("color: #6b7280; font-size: 12px; font-family: Consolas; background: transparent;")
        self.lbl_sketch.setToolTip("Current sketch folder — left-click: open in Explorer • right-click: choose where a project opens")
        self.lbl_sketch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lbl_sketch.mousePressEvent = self._on_sketch_label_click
        rc_layout.addWidget(self.lbl_sketch)

        # Project
        self.btn_project = _make_action_btn("Project", "Choose where to open a project", "btn-project",
                                            "#2d3748", "#3a4a60")
        self.btn_project.clicked.connect(self._on_new_project)
        rc_layout.addWidget(self.btn_project)

        self.btn_cloud = _make_action_btn("Cloud", "Cloud sketches and account", "btn-cloud")
        self.btn_cloud.clicked.connect(self._on_cloud_sketches)
        rc_layout.addWidget(self.btn_cloud)

        # Download Boards/Libs button
        self.btn_download = _make_action_btn("Resources",
                                             "Download and manage Arduino boards and libraries",
                                             "btn-download", "#2d3748", "#3a4a60")
        self.btn_download.clicked.connect(self._open_download_manager)
        rc_layout.addWidget(self.btn_download)

        self.addWidget(self.right_container)

        # Apply initial button gating on startup (both board and port are empty)
        self._update_action_button_states()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_reflow_timer"):
            self._reflow_timer.start(0)

    def event(self, event):
        result = super().event(event)
        if (hasattr(self, "_reflow_timer") and not self._in_reflow
                and event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.FontChange,
                                     QEvent.Type.StyleChange, QEvent.Type.Show)):
            self._reflow_timer.start(0)
        return result

    def _balance_spacers(self) -> None:
        """Dynamically position the left spacer to keep Actions centered."""
        if not hasattr(self, "actions_container") or not hasattr(self, "logo") or not hasattr(self, "right_container"):
            return
        tb_w = self.width()
        margins = self.layout().contentsMargins()
        spacing = max(0, self.layout().spacing())
        left_w = self.logo.sizeHint().width()
        right_w = self.right_container.sizeHint().width()
        center_w = self.actions_container.sizeHint().width()
        spare = max(2 * _BAR_GROUP_GAP, tb_w - margins.left() - margins.right()
                    - 4 * spacing - left_w - center_w - right_w)
        desired = round((tb_w - center_w) / 2 - margins.left() - left_w - 2 * spacing)
        # Centering in the window wins only while both gaps stay comfortable. On a
        # narrow window it squeezed the gap before Project to 8 pixels while the one
        # after the title kept 30, so the actions looked pushed against Project.
        least = min(spare // 2, _BAR_GROUP_GAP_WIDE)
        left = max(least, min(spare - least, desired))
        changed = False
        for widget, width in ((self.sp_left, left), (self.sp_right, spare - left)):
            if widget.minimumWidth() != width or widget.maximumWidth() != width:
                widget.setFixedWidth(width)
                changed = True
        if changed:
            # A spacer fixed for a wider window can push the row into native overflow,
            # and Qt ignores size changes on the hidden items. Without this the
            # actions stay hidden after narrowing a window on a very wide monitor.
            self.layout().invalidate()

    def _add_separator(self) -> None:
        sep = QFrame()
        sep.setObjectName("toolbar-sep")
        sep.setFrameShape(QFrame.Shape.VLine)
        self.addWidget(sep)

    # ── Slots ─────────────────────────────────────────────────────────────────

    def _do_compile(self) -> None:
        self._save_and_build(upload=False)

    def _do_upload(self) -> None:
        self._save_and_build(upload=True)

    def _android_export_ready(self) -> bool:
        ready = getattr(self._backend, "android_export_available", None)
        return bool(callable(ready) and ready())

    def _do_export_android(self) -> None:
        from main.core.android_export import SUFFIX
        from main.qt.download_dialog import resources_window_open

        if self._is_busy() or resources_window_open() or not self._android_export_ready():
            return
        backend = self._backend
        project, board = backend.sketch_dir_path, backend.current_board
        editor = getattr(self._workspace(), "_editor_panel", None)
        if editor is None:
            return
        ghost = backend.is_ghost_sketch
        directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)) if ghost else project
        filename = ("Ghost Sketch" if ghost else project.name) + SUFFIX
        destination, _ = QFileDialog.getSaveFileName(
            self.window(), "Export for Android", str(directory / filename), f"MCU Flasher firmware (*{SUFFIX})",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not destination:
            return
        if not destination.lower().endswith(SUFFIX):
            destination += SUFFIX

        def ready():
            return (self._backend is backend and backend.sketch_dir_path == project and backend.current_board == board
                    and not self._is_busy() and not resources_window_open() and self._android_export_ready())

        def cancelled(message):
            backend.emit("notification", {"title": "Android export cancelled", "message": message, "type": "warning"})

        def export():
            if ready():
                backend.export_for_android(Path(destination))
            else:
                cancelled("The sketch, target or workspace state changed while saving. Try exporting again.")

        if ready():
            editor.trigger_save_all(
                callback=export,
                failure_callback=lambda: cancelled("The editor could not confirm the save. Save the sketch and try again."),
            )
        else:
            cancelled("The sketch, target or workspace state changed while choosing the destination. Try exporting again.")

    def _follow_resources_window(self) -> None:
        from main.qt.download_dialog import resources_window_open
        up = resources_window_open()
        if up != self._resources_up:
            self._resources_up = up
            self._update_action_button_states()

    def _save_and_build(self, upload: bool) -> None:
        def ready():
            from main.qt.download_dialog import resources_window_open
            return (not self._is_busy() and not resources_window_open()
                    and (self._upload_ready() if upload else self._compile_ready()))

        def run():
            # Saving editor models is asynchronous; selections or busy state
            # can change before the save acknowledgement reaches this callback.
            if ready():
                action = self._backend.upload_sketch if upload else self._backend.compile_sketch
                action()

        if ready():
            mw = self._workspace()
            if hasattr(mw, "_editor_panel") and mw._editor_panel:
                mw._editor_panel.trigger_save_all(callback=run)
            else:
                run()

    def _do_stop(self) -> None:
        if self._backend:
            op = getattr(self._backend, "active_operation", None)
            phase = getattr(self._backend, "_current_op_phase", None)
            if op in ("flash", "reset") or phase in ("flashing", "writing", "resetting", "erasing"):
                return
            self.btn_stop.setEnabled(False)
            self.btn_stop.setText("Stopping...")
            self._backend.stop_operation()

    def _do_clean(self) -> None:
        if not self._backend or self._is_busy():
            return
        sketch = getattr(self._backend, "sketch_dir_path", None)
        micropython = self._micropython_project()
        if micropython:
            title = "Refresh This MicroPython Sketch?"
            text = ("Clean rebuilds .venv with fresh mpy-cross and mpremote, and removes Python caches "
                    "(__pycache__) and old .venv copies.\n\n"
                    "Your files, AI assistant files, .git, the cloud link and MCU Flasher’s project "
                    "settings stay as they are.\n\n"
                    "This needs internet access; if the rebuild fails, your current .venv is kept.\n\n"
                    "Continue with Clean?")
        else:
            title = "Clear All Board Build Caches?"
            text = ("Clean will remove generated project configuration and ALL cached "
                    "builds for every board used with this sketch.\n\n"
                    "The next Compile or Upload for those boards may need a first-time rebuild. "
                    "Dedicated Hard/Soft Reset board caches are preserved.\n\n"
                    "Your .ino/.cpp/.c/.h source files, other user files, and shared "
                    "PlatformIO frameworks/toolchains will NOT be removed.\n\n"
                    "Continue with Clean?")
        ret = QMessageBox.question(self.window(), title, text,
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                   QMessageBox.StandardButton.No)
        if (ret == QMessageBox.StandardButton.Yes and not self._is_busy()
                and getattr(self._backend, "sketch_dir_path", None) == sketch
                and self._micropython_project() == micropython):
            self._backend.clean_cache()

    def _do_reload(self) -> None:
        mw = self._workspace()
        if hasattr(mw, "_shortcut_reload_file"):
            mw._shortcut_reload_file()
        elif hasattr(mw, "_editor_panel"):
            mw._editor_panel.trigger_reload()

    def _is_busy(self) -> bool:
        return bool(self._action_block_reason())

    def _action_block_reason(self) -> str:
        if self._backend and (self._backend.is_busy
                              or getattr(self._backend, "active_operation", None) is not None
                              or getattr(self._backend, "_current_op_phase", None) is not None):
            phase = (getattr(self._backend, "_current_op_phase", None)
                     or getattr(self._backend, "active_operation", None) or "current action")
            return f"Wait for {str(phase).replace('_', ' ')} to finish."
        if self._operation_worker_alive():
            return "Finishing the previous action. Compile and upload will be ready shortly."
        mw = self._workspace()
        if mw and getattr(mw, "_ghost_save_in_progress", False) is True:
            return "Finish saving the Ghost Sketch before compiling or uploading."
        if mw and getattr(getattr(mw, "_ghost_sketch", None), "needs_recovery", False) is True:
            return "Finish Ghost Sketch recovery before compiling or uploading."
        # The workspace's _active_operation is a display latch fed by queued
        # signals. The backend reservation and live worker own action safety;
        # a stale label must not indefinitely disable an otherwise idle target.
        return ""

    def _operation_worker_alive(self) -> bool:
        worker = getattr(self._backend, "_operation_worker", None) if self._backend else None
        return bool(worker is not None and worker.is_alive())

    def _do_save(self) -> None:
        mw = self._workspace()
        if hasattr(mw, "_shortcut_save"):
            mw._shortcut_save()
        elif hasattr(mw, "_editor_panel"):
            mw._editor_panel.trigger_save()

    def _do_save_all(self) -> None:
        mw = self._workspace()
        if hasattr(mw, "_shortcut_save_all"):
            mw._shortcut_save_all()
        elif hasattr(mw, "_editor_panel"):
            mw._editor_panel.trigger_save_all()

    def _on_sketch_label_click(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self._open_project_picker()
        elif self._backend:
            self._backend.open_in_explorer()

    def _on_logo_click(self) -> None:
        """Count a five-click gesture without relying on instance monkey-patching."""
        self._logo_click_count += 1
        self._logo_click_timer.start(800)

    def _on_logo_click_timeout(self) -> None:
        """Evaluate the gesture after the user pauses."""
        count = self._logo_click_count
        self._logo_click_count = 0
        if count == 5:
            self._open_owner_ticket_dialog()

    def _open_owner_ticket_dialog(self) -> None:
        """Launch or foreground the private ticket portal, including offline."""
        try:
            from main.qt.owner_ticket_dialog import OwnerTicketDialog
            parent_window = self.window() if self.window() else self
            if self._owner_dialog is None:
                self._owner_dialog = OwnerTicketDialog(backend=self._backend, parent=parent_window)
                self._owner_dialog.destroyed.connect(self._owner_dialog_destroyed)
                self._owner_dialog.show()
                self._owner_dialog.raise_()
                self._owner_dialog.activateWindow()
            else:
                if self._owner_dialog.isMinimized():
                    self._owner_dialog.showNormal()
                elif not self._owner_dialog.isVisible():
                    self._owner_dialog.show()
                self._owner_dialog.raise_()
                self._owner_dialog.activateWindow()
                if hasattr(self._owner_dialog, "auto_refresh"):
                    self._owner_dialog.auto_refresh()
        except Exception as exc:
            self._show_owner_ticket_error(exc)

    @Slot()
    def _owner_dialog_destroyed(self) -> None:
        self._owner_dialog = None

    def _show_owner_ticket_error(self, error: Exception) -> None:
        from main.core.runtime_recovery import bootstrap_can_repair

        parent = self.window()
        workspace = self._workspace()
        restart = getattr(workspace, "restart_for_runtime_repair", None)
        repairable = bootstrap_can_repair(error) and callable(restart)
        box = QMessageBox(parent)
        box.setWindowTitle("Developer access unavailable")
        try:
            from main.qt.owner_ticket_style import portal_stylesheet
            box.setStyleSheet(portal_stylesheet(Theme.active_theme))
        except (ImportError, SyntaxError):
            pass  # Recovery must still open if the portal's style module is damaged.
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowIcon(icon("brand", "#141414"))
        box.setIconPixmap(icon("repair" if repairable else "warning",
                               "#141414",
                               size=48).pixmap(QSize(48, 48)))
        box.setText("The Developer Access window could not be opened.")
        message = (
            "A required runtime component could not load. Repair and restart saves your sketch, "
            "then runs Bootstrap to repair dependencies."
            if repairable else
            "Retry after updating the application. Bootstrap cannot repair this application error."
        )
        if repairable:
            warning = getattr(workspace, "project_session_warning", lambda: "")()
            if warning:
                message += "\n\n" + warning
        box.setInformativeText(message)
        box.setDetailedText(str(error))
        box.setStandardButtons(QMessageBox.StandardButton.Close)
        retry = box.addButton("Retry", QMessageBox.ButtonRole.ActionRole)
        retry.setIcon(icon("reload", "#141414"))
        repair = box.addButton("Repair and restart", QMessageBox.ButtonRole.ActionRole) if repairable else None
        if repair is not None:
            repair.setIcon(icon("repair", "#141414"))
        box.button(QMessageBox.StandardButton.Close).setIcon(icon("close", "#141414"))
        box.exec()
        chosen = box.clickedButton()
        box.deleteLater()
        if chosen is retry:
            QTimer.singleShot(0, self, self._open_owner_ticket_dialog)
        elif repair is not None and chosen is repair:
            restart()

    def _on_new_project(self) -> None:
        if self._is_busy():
            return
        from main.qt.project_dialog import ProjectDialog
        dlg = ProjectDialog(self._backend, parent=self._workspace(), open_in_new_window=True)
        dlg.exec()
        dlg.deleteLater()

    def _open_project_picker(self) -> None:
        """Right-click: the system picker opens first, at the latest sketch's folder."""
        if self._is_busy():
            return
        from main.qt.project_dialog import ProjectDialog
        dlg = ProjectDialog(self._backend, parent=self._workspace(), open_in_new_window=True)
        try:
            if not dlg.open_with_native_picker():
                dlg.exec()
        finally:
            dlg.deleteLater()

    def _open_download_manager(self) -> None:
        if self._is_busy():
            return
        from main.qt.download_dialog import launch_download_manager
        launch_download_manager(parent=self.window())

    def _on_cloud_sketches(self) -> None:
        if self._is_busy():
            return
        from main.qt.cloud_sketch_panel import show_cloud_dialog
        window = self.window()
        show_cloud_dialog(self._backend, parent=window,
                          on_pulled=getattr(self._workspace(), "_on_cloud_project_pulled", None))

    @Slot(bool, int)
    def _on_autosave_settings_changed(self, enabled: bool, _delay_ms: int) -> None:
        self.refresh_save_actions(autosave=enabled)

    def refresh_save_actions(self, autosave: bool | None = None) -> None:
        """Save and Save All follow the sketch's storage and Auto-Save.

        - Ghost Sketch (no folder yet, no Auto-Save): only Save, which chooses its folder.
        - A sketch on disk with Auto-Save on: neither, and both are hidden; edits save themselves.
        - A sketch on disk with Auto-Save off: both.
        """
        if autosave is None:
            if self._autosave_on is None:
                try:
                    from main.core.config import get_autosave_settings
                    self._autosave_on = bool(get_autosave_settings()[0])
                except Exception:
                    self._autosave_on = False
        else:
            self._autosave_on = bool(autosave)
        ghost = getattr(self._backend, "is_ghost_sketch", False) is True
        if ghost:
            save, save_all = True, False
            title = ghost_sketch_title(micropython=self._micropython_project())
            save_tip = f"Save this {title} to a folder"
            all_tip = f"Use Save to choose a folder for this {title}"
        elif self._autosave_on:
            save = save_all = False
            save_tip = all_tip = "Auto-Save is on: changes are saved automatically"
        else:
            save = save_all = True
            save_tip, all_tip = "Save current file", "Save all open files"
        for button, enabled, tip in ((self.btn_save, save, save_tip), (self.btn_save_all, save_all, all_tip)):
            button.setEnabled(enabled)
            button.setToolTip(tip)
            button.setCursor(Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor)
        hidden = not ghost and self._autosave_on
        if hidden != self._saves_hidden:
            self._saves_hidden = hidden
            for button in (self.btn_save, self.btn_save_all):
                button.setVisible(not hidden and not getattr(self, "_is_compact", False))
            last = getattr(self, "_responsive_signature", None)
            if last is not None:
                self.set_responsive_width(last[0])  # Lay the row out again without (or with) them.

    def update_sketch_label(self, path: str) -> None:
        self.refresh_save_actions()
        self._update_action_button_states()
        self._current_sketch_path = path
        p = Path(path)
        text = p.name if p.name else path
        link = getattr(self._backend, "_cloud_project_link", None)
        link = link if isinstance(link, dict) else None
        temporary = getattr(self._backend, "is_ghost_sketch", False) is True
        self._refresh_sketch_icon()
        if temporary:
            text = ghost_sketch_title(micropython=self._micropython_project())
        elif link:
            text = str(link.get("name") or text)
        if len(text) > 40:
            text = "…" + text[-38:]
        self.lbl_sketch.setText(text)
        if self._is_busy():
            self.lbl_sketch.setToolTip("Project switching is unavailable while an action is running")
        elif temporary:
            self.lbl_sketch.setToolTip(f"Save this {text} to choose a permanent project folder.")
        else:
            self.lbl_sketch.setToolTip(f"{path} — left-click: open in Explorer • right-click: choose where a project opens" if path else "Current sketch folder — left-click: open in Explorer • right-click: choose where a project opens")
        self.set_responsive_width(self.width())

    @Slot(dict)
    def on_operation_phase(self, payload: dict) -> None:
        """Update button states and labels based on operation phase.

        Matches LATEST-WORKING-MCU- FLASHER layout_panes_mixin:
        - STOP: enabled during compile and initial build phase.
          DISABLED during flash/reset (direct flash write — brick risk).
        - Action button text reflects the running phase with visual spinners/icons.
        """
        is_busy: bool = payload.get("is_busy", False)
        phase: str = str(payload.get("phase", "")).lower()
        op: str = str(payload.get("op", "")).lower()
        can_stop: bool = bool(payload.get("can_stop", True))
        self.btn_cloud.setEnabled(not is_busy)

        if is_busy:
            self.btn_compile.setEnabled(False)
            self.btn_compile.setCursor(Qt.CursorShape.ArrowCursor)
            self.btn_upload.setEnabled(False)
            self.btn_upload.setCursor(Qt.CursorShape.ArrowCursor)
            self.btn_export_android.setEnabled(False)
            self.btn_clean.setEnabled(False)
            self.btn_clean.setCursor(Qt.CursorShape.ArrowCursor)
            self.btn_project.setEnabled(False)
            self.btn_project.setCursor(Qt.CursorShape.ArrowCursor)
            self.btn_project.setToolTip("Project switching is unavailable while an action is running")
            self.lbl_sketch_icon.setEnabled(False)
            self.lbl_sketch_icon.setCursor(Qt.CursorShape.ArrowCursor)
            self.lbl_sketch_icon.setToolTip(shortcut_tip("Project", "Ctrl+O", "Project switching is unavailable while an action is running"))
            self.lbl_sketch.setEnabled(False)
            if hasattr(self, "lbl_sketch"):
                self.lbl_sketch.setToolTip("Project switching is unavailable while an action is running")

            # STOP button: enabled during compile and build.
            # DISABLED during flash/reset (direct flash write — brick risk) and generic fallback.
            is_flash_or_reset = (
                phase in ("flash", "flashing", "reset", "resetting", "hard_reset", "soft_reset")
                or op in ("flash", "reset", "hard_reset", "soft_reset")
                or not can_stop
            )
            if is_flash_or_reset:
                self.btn_stop.setEnabled(False)
                self.btn_stop.setCursor(Qt.CursorShape.ArrowCursor)
            else:
                self.btn_stop.setEnabled(True)
                self.btn_stop.setText("Stop")
                self.btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)

            # Visual labels so user knows which op is active
            if phase == "compile" or (op == "compile" and phase not in ("flash", "flashing")):
                if op == "upload":
                    self.btn_compile.set_icon("compile")
                    self.btn_compile.setText("Compile")
                    self.btn_upload.set_icon("compile")
                    self.btn_upload.setText("Building...")
                else:
                    self.btn_compile.set_icon("compile")
                    self.btn_compile.setText("Compiling...")
                    self.btn_upload.set_icon("upload")
                    self.btn_upload.setText("Upload")
            elif phase in ("flash", "flashing", "upload") or op in ("upload", "flash"):
                self.btn_compile.set_icon("compile")
                self.btn_compile.setText("Compile")
                self.btn_upload.set_icon("upload")
                self.btn_upload.setText("Uploading...")
            elif phase in ("reset", "resetting", "hard_reset", "soft_reset") or op in ("reset", "hard_reset", "soft_reset"):
                self.btn_compile.set_icon("compile")
                self.btn_compile.setText("Compile")
                if op == "hard_reset" or phase == "hard_reset":
                    self.btn_upload.set_icon("upload")
                    self.btn_upload.setText("Hard Resetting...")
                elif op == "soft_reset" or phase == "soft_reset":
                    self.btn_upload.set_icon("upload")
                    self.btn_upload.setText("Soft Resetting...")
                else:
                    self.btn_upload.set_icon("upload")
                    self.btn_upload.setText("Resetting...")
            elif phase in ("clean", "cleaning") or op == "clean":
                self.btn_compile.set_icon("compile")
                self.btn_compile.setText("Compile")
                self.btn_upload.set_icon("upload")
                self.btn_upload.setText("Upload")
                self.btn_clean.set_icon("clean")
                self.btn_clean.setText("Cleaning...")
        else:
            self.btn_compile.set_icon("compile")
            self.btn_compile.setText("Compile")
            self.btn_upload.set_icon("upload")
            self.btn_upload.setText("Upload")
            self.btn_stop.setText("Stop")
            self.btn_clean.set_icon("clean")
            self.btn_clean.setText("Clean")
            self.btn_stop.setEnabled(False)
            self.btn_stop.setCursor(Qt.CursorShape.ArrowCursor)
            self.btn_clean.setEnabled(True)
            self.btn_clean.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_project.setEnabled(True)
            self.btn_project.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_project.setToolTip("Choose where to open a project")
            self.lbl_sketch_icon.setEnabled(True)
            self.lbl_sketch_icon.setCursor(Qt.CursorShape.PointingHandCursor)
            self.lbl_sketch_icon.setToolTip(shortcut_tip("Project", "Ctrl+O", "Open a project in this window or a new window"))
            self.lbl_sketch.setEnabled(True)
            if hasattr(self, "lbl_sketch"):
                cur_path = getattr(self, "_current_sketch_path", "")
                if cur_path:
                    self.lbl_sketch.setToolTip(f"{cur_path} — left-click: open in Explorer • right-click: choose where a project opens")
                else:
                    self.lbl_sketch.setToolTip("Current sketch folder — left-click: open in Explorer • right-click: choose where a project opens")
            # Delegate to action button gating (board/port awareness)
            self._update_action_button_states()

    def _compile_ready(self) -> bool:
        if not self._backend or not self._backend.current_board:
            return False
        if self._micropython_project():
            from main.core.micropython_backend import program_target
            return program_target(self._backend._resolve_board_info())
        return True

    def _upload_ready(self) -> bool:
        if not self._backend or not self._backend.current_board:
            return False
        if self._micropython_project():
            from main.core.micropython_backend import serial_chip
            return bool(self._backend.current_port and serial_chip(self._backend._resolve_board_info()))
        if self._backend.current_port:
            return True
        from main.core.target_profile import upload_target_ready
        resolver = getattr(self._backend, "_resolve_board_info", None)
        return upload_target_ready(resolver() if resolver else {})

    def _micropython_project(self) -> bool:
        return getattr(self._backend, "is_micropython", False) is True

    def _update_action_button_states(self) -> None:
        """Serial uploads require a port; verified native programmers use USB."""
        if self.btn_download.isHidden() != self._micropython_project():
            # Board and library Resources do not apply to MicroPython sketches.
            self.btn_download.setVisible(not self._micropython_project())
            QTimer.singleShot(0, lambda: self.set_responsive_width(self.width()))
        reason = self._action_block_reason()
        # Resources changes the boards and libraries a build uses: closed to builds, and
        # no build while it is on screen.
        self.btn_download.setEnabled(not reason)
        self.btn_download.setToolTip(reason or "Download and manage Arduino boards and libraries")
        if not reason and self._resources_up:
            reason = "Close the Resources window to compile or upload."
        if reason:
            # Selection updates and a stale idle event cannot make a running
            # operation clickable. Conversely, a live thread finishing after
            # idle needs one scheduled refresh once it really exits.
            finishing = bool(self._operation_worker_alive() and not (
                self._backend.is_busy
                or getattr(self._backend, "active_operation", None) is not None
                or getattr(self._backend, "_current_op_phase", None) is not None))
            for button in (self.btn_compile, self.btn_upload, self.btn_export_android):
                button.setEnabled(False)
                button.setCursor(Qt.CursorShape.ArrowCursor)
                button.setToolTip(reason)
            if finishing:
                self._action_state_timer.start()
            else:
                self._action_state_timer.stop()
            return

        self._action_state_timer.stop()

        board_selected = bool(self._backend and self._backend.current_board)
        upload_ready = self._upload_ready()
        native_upload = upload_ready and not self._backend.current_port
        python = self._micropython_project()
        compile_ready = self._compile_ready()

        if python:
            self.btn_compile.setToolTip("Compile MicroPython source files." if compile_ready else
                                        "Select a MicroPython board in Controls.")
            self.btn_upload.setToolTip("Upload sketch files to a board already running MicroPython."
                                       if upload_ready else "Select a MicroPython board and a serial port.")
        else:
            self.btn_compile.setToolTip("Compile sketch" if board_selected else "Select a board to compile.")
            self.btn_upload.setToolTip("Select a board to upload." if not board_selected else (
                "Compile & upload through this board's native USB/programmer interface." if native_upload else (
                    "Compile & upload" if upload_ready else "Select a serial port to upload.")
            ))

        self.btn_clean.setEnabled(True)
        self.btn_clean.setToolTip("Rebuild .venv with fresh tools and remove Python caches"
                                  if python else "Clean build cache")
        self.btn_compile.setEnabled(compile_ready)
        self.btn_compile.setCursor(Qt.CursorShape.PointingHandCursor if compile_ready else Qt.CursorShape.ArrowCursor)
        self.btn_upload.setEnabled(upload_ready)
        self.btn_upload.setCursor(Qt.CursorShape.PointingHandCursor if upload_ready else Qt.CursorShape.ArrowCursor)
        export_ready = self._android_export_ready()
        self.btn_export_android.setEnabled(export_ready)
        self.btn_export_android.setCursor(Qt.CursorShape.PointingHandCursor if export_ready else Qt.CursorShape.ArrowCursor)
        self.btn_export_android.setToolTip(
            "Export a verified build without connecting the board." if export_ready else
            "Select ESP32 Dev Module with Arduino in Controls to export for Android."
        )
        self.btn_stop.setCursor(Qt.CursorShape.PointingHandCursor if self.btn_stop.isEnabled() else Qt.CursorShape.ArrowCursor)

    def connect_signals(self, sig_bus, *, connect_theme: bool = True) -> None:
        sig_bus.operation_phase.connect(self.on_operation_phase)
        sig_bus.board_selected.connect(self._on_target_selection_changed)
        if hasattr(sig_bus, "port_selected"):
            sig_bus.port_selected.connect(self._on_target_selection_changed)
        sig_bus.project_updated.connect(
            lambda p: self.update_sketch_label(p.get("path", ""))
        )
        sig_bus.project_updated.connect(self._on_target_selection_changed)
        sig_bus.cloud_project_updated.connect(self._on_cloud_project_updated)
        sig_bus.cloud_autosave_activity.connect(self._on_cloud_autosave_activity)
        if connect_theme and hasattr(sig_bus, "theme_changed"):
            sig_bus.theme_changed.connect(self.apply_theme)

    @Slot(dict)
    def _on_target_selection_changed(self, _payload: dict) -> None:
        self._update_action_button_states()

    @Slot(dict)
    def _on_cloud_project_updated(self, payload: dict) -> None:
        if payload.get("path") == self._current_sketch_path:
            self.update_sketch_label(self._current_sketch_path)

    @Slot(dict)
    def _on_cloud_autosave_activity(self, payload: dict) -> None:
        if payload.get("backend") == id(self._backend):
            self._refresh_sketch_icon()

    def _refresh_sketch_icon(self) -> None:
        linked = isinstance(getattr(self._backend, "_cloud_project_link", None), dict)
        path = str(getattr(self._backend, "sketch_dir_path", "") or "")
        autosave = getattr(self._backend, "_cloud_autosave", None)
        pushing = bool(path and path == getattr(autosave, "pushing_path", ""))
        self.lbl_sketch_icon.set_cloud_state(linked, pushing)

    def _show_folder_advice(self) -> None:
        from src.modules.platform_runtime import APP_ROOT, recommended_folders
        QMessageBox.information(
            self.window(), "Where to keep MCU Flasher",
            f"It is recommended to keep this MCU Flasher folder inside Program Files ({recommended_folders()[0]}).\n\n"
            f"Everything MCU Flasher downloads and saves stays inside its folder:\n{APP_ROOT}\n"
            "so moving or deleting the folder takes all of it along.\n\n"
            "In Program Files, MCU Flasher asks once for permission to write to its own folder.")

    def apply_theme(self, theme_name: str) -> None:
        for button in self.findChildren(QPushButton):
            button.refresh_icon()
        if hasattr(self, "lbl_folder_info"):
            self.lbl_folder_info.setPixmap(icon("info").pixmap(16, 16))
        from main.core.theme import Theme
        if hasattr(self, "logo"):
            self.logo.setStyleSheet(
                f"color: {glass_inks(Theme.active_theme)['system']}; font-size: 14px; font-weight: 700; font-family: 'Montserrat', 'Segoe UI', sans-serif; background: transparent;"
            )
        if hasattr(self, "lbl_sketch_icon"):
            self.lbl_sketch_icon.refresh_icon()
            self.lbl_sketch_icon.setStyleSheet(
                f"color: {Theme.CYAN}; font-size: 13px; font-family: 'Segoe UI Emoji', sans-serif; background: transparent;"
            )
        if hasattr(self, "lbl_sketch"):
            self.lbl_sketch.setStyleSheet(
                f"color: {Theme.TEXT}; font-size: 12px; font-family: Consolas; background: transparent;"
            )
        if self._owner_dialog is not None:
            self._owner_dialog.apply_theme(theme_name)
        self._reflow_timer.start(0)
        self.update()

    def is_compact(self) -> bool:
        return getattr(self, "_is_compact", False)

    @staticmethod
    def _button_width(button, text: str, *, plain_icon: bool = False) -> int:
        """Measure a candidate independently of hidden widgets and old constraints."""
        button.ensurePolished()
        option = QStyleOptionButton()
        button.initStyleOption(option)
        option.text = text
        if plain_icon:
            option.icon = QIcon()
        # QPushButton.sizeHint measures this way; an advance can be a pixel narrower.
        content = option.fontMetrics.size(Qt.TextFlag.TextShowMnemonic, text)
        if not option.icon.isNull():
            content.setWidth(content.width() + option.iconSize.width() + 6)
            content.setHeight(max(content.height(), option.iconSize.height()))
        measured = button.style().sizeFromContents(
            QStyle.ContentsType.CT_PushButton, option, content, button).width()
        # Candidate text buttons always use 8px horizontal padding, including
        # while the currently painted button uses the 4px icon-only padding.
        return measured + (8 if button.styleSheet() == "padding: 3px 4px;" else 0)

    def set_responsive_width(self, width: int) -> None:
        """Fit intrinsic action groups inside the toolbar's actual logical allocation."""
        if self._in_reflow:
            return
        self._in_reflow = True
        try:
            # Native QToolBarLayout uses the left inset to position horizontal
            # rows vertically. Equal margins keep the buttons above the bottom
            # rim; even short screens need one logical pixel of clearance.
            height = self.window().height()
            inset = 1 if height < 350 else 2 if height < 500 else 4 if height < 800 else 7
            desired_margins = (inset, inset, inset, inset)
            margins = self.layout().contentsMargins()
            if (margins.left(), margins.top(), margins.right(), margins.bottom()) != desired_margins:
                self.layout().setContentsMargins(*desired_margins)
            width = min(max(1, int(width)), self.width()) if self.isVisible() else max(1, int(width))
            build = (self.btn_compile, self.btn_upload)
            saves = () if self._saves_hidden else (self.btn_save, self.btn_save_all)
            export = (self.btn_export_android,) if ANDROID_EXPORT_VISIBLE else ()
            secondary = (self.btn_stop, self.btn_clean, *saves, self.btn_reload, *export)
            named = (*build, self.btn_project, self.btn_cloud)
            # Busy captions come from the operation state machine. A tiny layout
            # may hide them, but restoring width must restore that same caption.
            labels = getattr(self, "_responsive_labels", {})
            for button, fallback in zip(named, ("Compile", "Upload", "Project", "Cloud")):
                labels[button] = button.text() or labels.get(button, fallback)
            self._responsive_labels = labels
            spacing = max(0, self.layout().spacing())
            margin_left = self.logo.contentsMargins().left()
            logo_frame = (self.logo.sizeHint().width() - margin_left
                          - self.logo.fontMetrics().horizontalAdvance(self.logo.text()))
            chrome = desired_margins[0] + desired_margins[2] + 4 * spacing + 2 * _BAR_GROUP_GAP + logo_frame
            action_spacing = self.actions_container.layout().spacing()
            right_spacing = self.right_container.layout().spacing()

            def required(compact, sketch, resource_text, logo, tiny):
                actions = [30 if tiny else self._button_width(button, labels[button]) for button in build]
                if compact:
                    actions.append(30 if tiny else self._button_width(self.btn_actions_dropdown, "Actions"))
                else:
                    actions.extend(self._button_width(button, button.text()) for button in secondary[:2])
                    actions.append(max(0, self._action_sep.sizeHint().width()))
                    actions.extend(self._button_width(button, button.text()) for button in secondary[2:])
                right = [30 if tiny else self._button_width(button, labels[button])
                         for button in (self.btn_project, self.btn_cloud)]
                if not self.btn_download.isHidden():
                    right.append(self._button_width(self.btn_download, "Resources") if resource_text else 28)
                if sketch:
                    right[:0] = [self.lbl_sketch_icon.sizeHint().width(), self.lbl_sketch.sizeHint().width()]
                if self._folder_advice:  # Measured in every layout: it stays when the caption yields.
                    right.insert(0, self.lbl_folder_info.sizeHint().width())
                # Both ends clear the rounded sheet the window paints under this bar.
                sheet = 2 * (_TINY_BAR_SHEET_PADDING if tiny else _BAR_SHEET_PADDING)
                return (self.logo.fontMetrics().horizontalAdvance(logo) + sum(actions)
                        + action_spacing * (len(actions) - 1) + sum(right)
                        + right_spacing * (len(right) - 1) + chrome + sheet)

            # The optional project caption yields before application actions.
            # Each candidate is measured afresh, never from a collapsed layout.
            candidates = (
                (False, True, True, "MCU Flasher by Naph", False),
                (False, False, True, "MCU Flasher by Naph", False),
                (True, True, True, "MCU Flasher by Naph", False),
                (True, False, True, "MCU Flasher by Naph", False),
                (True, False, False, "MCU Flasher by Naph", False),
                (True, False, False, "MCU Flasher", False),
                (True, False, False, "MCU", False),
                (True, False, False, "MCU", True),
            )
            requirements = tuple(required(*candidate) for candidate in candidates)
            state = next((candidate for candidate, needed in zip(candidates, requirements)
                          if needed <= width), candidates[-1])
            signature = (width, desired_margins, requirements, state, tuple(labels.values()), self._saves_hidden)
            if signature == getattr(self, "_responsive_signature", None):
                return
            self._responsive_signature = signature
            compact, sketch, resource_text, logo, tiny = state
            self._is_compact = compact
            for button in secondary:
                button.setVisible(not compact)
            if self._saves_hidden:  # Auto-Save saves every edit: Save and Save All have nothing to do.
                self.btn_save.hide()
                self.btn_save_all.hide()
            self._action_sep.setVisible(not compact)
            self.btn_actions_dropdown.setVisible(compact)
            if not compact and self._actions_popup is not None:
                self._actions_popup.close()
                self._actions_popup = None
            self.logo.setText(logo)
            sheet_padding = _TINY_BAR_SHEET_PADDING if tiny else _BAR_SHEET_PADDING
            if self.logo.contentsMargins().left() != sheet_padding:
                self.logo.setContentsMargins(sheet_padding, 0, 0, 0)
                self.right_container.layout().setContentsMargins(0, 0, sheet_padding, 0)
            self.lbl_sketch.setVisible(sketch)
            self.lbl_sketch_icon.setVisible(sketch)
            # Outside Program Files the folder advice stays at every width, beside Project.
            self.lbl_folder_info.setVisible(self._folder_advice)
            for button in named:
                text = "" if tiny else labels[button]
                if button.text() != text:
                    button.setText(text)
                minimum, maximum = (30, 30) if tiny else (0, 16777215)
                if (button.minimumWidth(), button.maximumWidth()) != (minimum, maximum):
                    button.setMinimumWidth(minimum)
                    button.setMaximumWidth(maximum)
                padding = "padding: 3px 4px;" if tiny else "padding: 3px 8px;"
                if button.styleSheet() != padding:
                    button.setStyleSheet(padding)
            text = "Resources" if resource_text else ""
            if self.btn_download.text() != text:
                self.btn_download.setText(text)
            minimum, maximum = (0, 16777215) if resource_text else (28, 28)
            if (self.btn_download.minimumWidth(), self.btn_download.maximumWidth()) != (minimum, maximum):
                self.btn_download.setMinimumWidth(minimum)
                self.btn_download.setMaximumWidth(maximum)
            download_padding = "padding: 3px 8px;" if resource_text else "padding: 3px 4px;"
            if self.btn_download.styleSheet() != download_padding:
                self.btn_download.setStyleSheet(download_padding)
            self.btn_actions_dropdown.setText("" if tiny else "Actions")
            self.btn_actions_dropdown.setAccessibleName("More actions")
            minimum, maximum = (30, 30) if tiny else (0, 16777215)
            self.btn_actions_dropdown.setMinimumWidth(minimum)
            self.btn_actions_dropdown.setMaximumWidth(maximum)
            action_padding = "padding: 3px 4px;" if tiny else "padding: 3px 8px;"
            if self.btn_actions_dropdown.styleSheet() != action_padding:
                self.btn_actions_dropdown.setStyleSheet(action_padding)
            self.actions_container.layout().invalidate()
            self.right_container.layout().invalidate()
            self._balance_spacers()
        finally:
            self._in_reflow = False

    def _toggle_actions_menu(self) -> None:
        """Show popup containing secondary actions that are collapsed in compact mode."""
        if hasattr(self, "_actions_popup") and self._actions_popup and self._actions_popup.isVisible():
            self._actions_popup.close()
            self._actions_popup = None
            return

        popup = CompactDropdownPopup(self)
        # Qt owns the popup; discard the Python reference after outside-click
        # dismissal too, so reopening cannot retain hidden native windows.
        popup.destroyed.connect(lambda: setattr(self, "_actions_popup", None)
                                if getattr(self, "_actions_popup", None) is popup else None)
        from main.core.theme import Theme

        # Stop (Red)
        popup.add_button(
            self.btn_stop.text() or "Stop",
            self.btn_stop.click,
            Theme.BTN_STOP,
            Theme.BTN_STOP_H,
            enabled=self.btn_stop.isEnabled(),
        )
        # Clean (Dark Gray)
        popup.add_button(
            "Clean",
            self.btn_clean.click,
            Theme.BTN_CLEAR,
            Theme.BTN_CLEAR_H,
            enabled=self.btn_clean.isEnabled(),
        )
        if not self._saves_hidden:
            # Save (Green)
            popup.add_button(
                "Save",
                self.btn_save.click,
                Theme.BTN_COMPILE,
                Theme.BTN_COMPILE_H,
                enabled=self.btn_save.isEnabled(),
            ).setToolTip(self.btn_save.toolTip())
            # Save All (Blue)
            popup.add_button(
                "Save All",
                self.btn_save_all.click,
                Theme.BTN_UPLOAD,
                Theme.BTN_UPLOAD_H,
                enabled=self.btn_save_all.isEnabled(),
            ).setToolTip(self.btn_save_all.toolTip())
        # Reload (Dark Gray)
        popup.add_button(
            "Reload",
            self.btn_reload.click,
            Theme.BTN_CLEAR,
            Theme.BTN_CLEAR_H,
            enabled=self.btn_reload.isEnabled(),
        )
        if ANDROID_EXPORT_VISIBLE:
            popup.add_button(
                "Export for Android",
                self.btn_export_android.click,
                Theme.BTN_CLEAR,
                Theme.BTN_CLEAR_H,
                enabled=self.btn_export_android.isEnabled(),
            )

        popup.show_below(self.btn_actions_dropdown, min_width=max(100, self.btn_actions_dropdown.width()), alignment="center")
        self._actions_popup = popup


class _MarqueeBehavior:
    """Keep optional text motion confined to an active, unconstrained window."""

    def _init_marquee_policy(self):
        from src.modules.runtime_resources import performance_profile
        self._marquee_constrained = performance_profile().constrained
        self._marquee_window = None

    def _marquee_animation_allowed(self):
        return (not self._marquee_constrained and self.isVisible()
                and self.isEnabled() and self.isActiveWindow() and not self.window().isMinimized())

    def _watch_marquee_window(self):
        owner = self.window()
        if owner is not self._marquee_window:
            if self._marquee_window is not None:
                try:
                    self._marquee_window.removeEventFilter(self)
                except RuntimeError:
                    pass  # Reparenting can outlive the previous native owner.
            self._marquee_window = owner
            owner.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self._marquee_window and event.type() == QEvent.Type.WindowStateChange:
            self._sync_marquee_timer()
        return super().eventFilter(watched, event)

    def _sync_marquee_timer(self):
        needed = self._check_marquee_needed()
        active = self._timer.isActive()
        if needed:
            if not active:
                self._timer.start()
        else:
            self._timer.stop()
            self._offset = 0
            self._dir = 1
            self._pause = 30
        if active != needed:
            self.update()

    def setToolTip(self, text):
        self._marquee_help = str(text)
        self._refresh_marquee_tooltip()

    def _refresh_marquee_tooltip(self):
        text = self.currentText()
        context = getattr(self, "_marquee_help", "")
        tooltip = f"{text}\n{context}" if text and context else text or context
        super().setToolTip(tooltip)

    def changeEvent(self, event):
        super().changeEvent(event)
        if (hasattr(self, "_timer") and event.type() in
                (QEvent.Type.EnabledChange, QEvent.Type.FontChange, QEvent.Type.StyleChange)):
            self._sync_marquee_timer()

    def event(self, event):
        result = super().event(event)
        if (hasattr(self, "_timer") and event.type() in
                (QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate)):
            self._sync_marquee_timer()
        return result


class MarqueeComboBox(_MarqueeBehavior, QComboBox):
    """
    QComboBox with smooth text marquee sliding when the text overflows.
    Mirrors the behavior of self._start_marquee() in the stable reference.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._init_marquee_policy()
        self._offset = 0
        self._dir = 1
        self._pause = 30  # initial pause ~1.2s
        self._is_popup_open = False

        self._timer = QTimer(self)
        self._timer.setInterval(40)  # ~25 FPS
        self._timer.timeout.connect(self._step)
        # Demand-driven: timer starts only when text overflows width

        self.currentTextChanged.connect(self.refresh_current_text)
        view = self.view()
        if view:
            view.setTextElideMode(Qt.TextElideMode.ElideNone)

    def _check_marquee_needed(self) -> bool:
        if not self._marquee_animation_allowed() or self._is_popup_open:
            return False
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox, opt,
            QStyle.SubControl.SC_ComboBoxEditField, self
        )
        avail = max(10, rect.width() - 8)
        fm = opt.fontMetrics
        text = opt.currentText or (self.placeholderText() if self.currentIndex() < 0 else "")
        if not text:
            return False
        return fm.horizontalAdvance(text) > avail

    def refresh_current_text(self) -> None:
        """Refresh after text changes, including signal-blocked port updates."""
        self._offset = 0
        self._dir = 1
        self._pause = 30
        self._refresh_marquee_tooltip()
        self.update()
        if self._check_marquee_needed():
            if not self._timer.isActive():
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()

    def showPopup(self) -> None:
        if not self.isEnabled():
            return
        self._is_popup_open = True
        self._offset = 0
        if self._timer.isActive():
            self._timer.stop()
        view = self.view()
        if view:
            view.setTextElideMode(Qt.TextElideMode.ElideNone)
            fm = self.fontMetrics()
            max_w = self.width()
            for i in range(self.count()):
                t = self.itemText(i)
                item_w = fm.horizontalAdvance(t) + 48
                if item_w > max_w:
                    max_w = item_w
            available = max(80, self.screen().availableGeometry().width() - 16)
            view.setMaximumWidth(available)
            view.setMinimumWidth(min(available, max(self.width(), max_w)))
        super().showPopup()

    def hidePopup(self) -> None:
        self._is_popup_open = False
        self._offset = 0
        self._dir = 1
        self._pause = 30
        super().hidePopup()
        if self._check_marquee_needed():
            if not self._timer.isActive():
                self._timer.start()

    def sizeHint(self) -> QSize:
        sh = super().sizeHint()
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        fm = opt.fontMetrics
        text = opt.currentText or (self.placeholderText() if self.currentIndex() < 0 else "")
        tw = fm.horizontalAdvance(text) if text else 90
        w = max(self.minimumWidth(), tw + 42)
        return QSize(min(self.maximumWidth(), w), max(26, sh.height()))

    def minimumSizeHint(self) -> QSize:
        sh = super().minimumSizeHint()
        return QSize(self.minimumWidth(), max(26, sh.height()))

    def resizeEvent(self, event) -> None:
        self._offset = 0
        self._dir = 1
        self._pause = 30
        super().resizeEvent(event)
        if self._check_marquee_needed():
            if not self._timer.isActive():
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._watch_marquee_window()
        if self._check_marquee_needed() and not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:
        if self._timer.isActive():
            self._timer.stop()
        super().hideEvent(event)

    def _step(self) -> None:
        if self._is_popup_open or not self.isEnabled():
            return
        if self._pause > 0:
            self._pause -= 1
            return
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox, opt,
            QStyle.SubControl.SC_ComboBoxEditField, self
        )
        avail = max(10, rect.width() - 8)
        fm = opt.fontMetrics
        text = opt.currentText or (self.placeholderText() if self.currentIndex() < 0 else "")
        if not text:
            return
        text_w = fm.horizontalAdvance(text)
        overflow = text_w - avail
        if overflow <= 0:
            if self._offset != 0:
                self._offset = 0
                self.update()
            if self._timer.isActive():
                self._timer.stop()
            return

        self._offset += self._dir
        if self._offset >= overflow:
            self._offset = overflow
            self._dir = -1
            self._pause = 30  # pause at right end (~1.2s)
        elif self._offset <= 0:
            self._offset = 0
            self._dir = 1
            self._pause = 30  # pause at left start (~1.2s)
        self.update()

    def paintEvent(self, event) -> None:
        p = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        text = opt.currentText
        is_placeholder = False
        if not text and self.currentIndex() < 0 and self.placeholderText():
            text = self.placeholderText()
            is_placeholder = True

        # Clear text so standard control doesn't paint elided text with an ellipsis
        opt.currentText = ""
        p.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, opt)

        rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox, opt,
            QStyle.SubControl.SC_ComboBoxEditField, self
        )
        text_rect = rect.adjusted(4, 0, -4, 0)
        p.setClipRect(text_rect)
        fm = opt.fontMetrics
        p.setFont(self.font())
        from main.core.theme import Theme
        if is_placeholder:
            color = QColor(Theme.TEXT_DIM)
        else:
            color = QColor(Theme.TEXT if self.isEnabled() else Theme.TEXT_DIM)
        p.setPen(color)

        avail = max(10, text_rect.width())
        text_w = fm.horizontalAdvance(text)
        if text_w <= avail:
            p.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        elif not self._timer.isActive():
            p.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(text, Qt.TextElideMode.ElideRight, avail))
        else:
            y = text_rect.y() + (text_rect.height() + fm.ascent() - fm.descent()) // 2
            p.drawText(text_rect.x() - self._offset, y, text)


class MarqueeBoardSelector(_MarqueeBehavior, QWidget):
    """
    Board display widget with marquee sliding text on overflow and click-to-open
    the BoardSearchDialog modal window.
    """
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._init_marquee_policy()
        self._text = ""
        self._offset = 0
        self._dir = 1
        self._pause = 30
        self._is_hovered = False

        self.setFixedHeight(28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to search & select MCU board")

        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._step)
        # Demand-driven: timer starts only when text overflows button width

    def _check_marquee_needed(self) -> bool:
        if not self._marquee_animation_allowed() or not self._text:
            return False
        fm = self.fontMetrics()
        text_w = fm.horizontalAdvance(self._text)
        avail = max(10, self.width() - 16)
        return text_w > avail

    def set_board(self, name: str) -> None:
        self._text = name or ""
        self._offset = 0
        self._dir = 1
        self._pause = 30
        self._refresh_marquee_tooltip()
        self.update()
        if self._check_marquee_needed():
            if not self._timer.isActive():
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()

    def setText(self, name: str) -> None:
        self.set_board(name)

    def text(self) -> str:
        return self._text

    def currentText(self) -> str:
        return self._text

    def _get_adaptive_width(self) -> int:
        """Choose a modest width from the actual logical screen, without DPR multiplication."""
        from main.qt.responsive import work_area
        width = work_area(self).width
        return max(140, min(210, round(width * .11)))

    def sizeHint(self) -> QSize:
        return QSize(self._get_adaptive_width(), 28)

    def minimumSizeHint(self) -> QSize:
        return QSize(max(150, int(self._get_adaptive_width() * 0.85)), 28)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._check_marquee_needed():
            if not self._timer.isActive():
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()
            self._offset = 0
            self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._watch_marquee_window()
        if self._check_marquee_needed() and not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:
        if self._timer.isActive():
            self._timer.stop()
        super().hideEvent(event)

    def _step(self) -> None:
        if not self.isEnabled() or not self._text:
            return
        if self._pause > 0:
            self._pause -= 1
            return
        fm = self.fontMetrics()
        text_w = fm.horizontalAdvance(self._text)
        avail = max(10, self.width() - 16)
        overflow = text_w - avail
        if overflow <= 0:
            if self._offset != 0:
                self._offset = 0
                self.update()
            if self._timer.isActive():
                self._timer.stop()
            return

        self._offset += self._dir
        if self._offset >= overflow:
            self._offset = overflow
            self._dir = -1
            self._pause = 30
        elif self._offset <= 0:
            self._offset = 0
            self._dir = 1
            self._pause = 30
        self.update()

    def mousePressEvent(self, event) -> None:
        if not self.isEnabled():
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def enterEvent(self, event) -> None:
        if not self.isEnabled():
            return
        self._is_hovered = True
        self.update()

    def leaveEvent(self, event) -> None:
        self._is_hovered = False
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect()

        # Background & Border
        from main.core.theme import Theme
        from main.qt.theme import glass_tokens
        from PySide6.QtCore import QRectF
        glass = glass_tokens(Theme.active_theme)
        bg = _css_color(glass["well"])
        border = QColor(Theme.CYAN) if self._is_hovered and self.isEnabled() else _css_color(glass["rim"])
        p.setBrush(bg)
        p.setPen(QPen(border, 1))
        p.drawRoundedRect(QRectF(r).adjusted(.5, .5, -.5, -.5), 10, 10)

        inner = r.adjusted(8, 2, -8, -2)
        p.setClipRect(inner)
        display_text = self._text if self._text else "Select Board"
        p.setFont(self.font())
        if not self._text:
            p.setPen(QColor(Theme.TEXT_DIM))
        else:
            p.setPen(QColor(Theme.TEXT if self.isEnabled() else Theme.TEXT_DIM))
        fm = p.fontMetrics()
        text_w = fm.horizontalAdvance(display_text)
        avail = inner.width()
        if text_w <= avail:
            p.drawText(inner, Qt.AlignmentFlag.AlignCenter, display_text)
        elif not self._timer.isActive():
            p.drawText(inner, Qt.AlignmentFlag.AlignCenter,
                       fm.elidedText(display_text, Qt.TextElideMode.ElideRight, avail))
        else:
            y = inner.y() + (inner.height() + fm.ascent() - fm.descent()) // 2
            p.drawText(inner.x() - self._offset, y, display_text)


class ControlsBar(QWidget):
    """
    Secondary controls bar: Board, Port, Upload Speed, Options checkboxes,
    view toggles, Settings, and Workbench.
    Mirrors UILayoutMixin ctrl_frame.
    """

    def __init__(self, backend: "MCUWebBackendAPI", parent: QWidget | None = None):
        super().__init__(parent)
        self._backend = backend
        self._upload_phase_locked = False
        self._updating_responsive = False
        self._controls_reflow_timer = QTimer(self)
        self._controls_reflow_timer.setSingleShot(True)
        self._controls_reflow_timer.timeout.connect(lambda: self.set_responsive_width(self.width()))
        self.setObjectName("controls-bar")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._setup_ui()
        self._populate_initial()
        self.set_responsive_width(self.width())

    def _setup_ui(self) -> None:
        layout = QGridLayout(self)
        self._grid = layout
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(6)

        # ── Board group ───────────────────────────────────────────────────────
        board_group = QVBoxLayout()
        board_group.setSpacing(1)
        lbl_board = QLabel("Board")
        lbl_board.setObjectName("controls-caption")

        board_row = QHBoxLayout()
        board_row.setSpacing(4)

        self.board_selector = MarqueeBoardSelector(self)
        adaptive_w = self.board_selector._get_adaptive_width()
        self.board_selector.setMinimumWidth(max(180, int(adaptive_w * 0.95)))
        self.board_selector.setMaximumWidth(420)
        self.board_selector.clicked.connect(self._open_board_search_dialog)

        # The board field is the picker's only entry: clicking it opens the search.
        board_row.addWidget(self.board_selector)

        board_group.addWidget(lbl_board)
        board_group.addLayout(board_row)
        layout.addLayout(board_group, 0, 0)

        # Backward compatibility alias
        self.board_combo = self.board_selector

        # ── Port group ────────────────────────────────────────────────────────
        port_group = QVBoxLayout()
        port_group.setSpacing(1)
        lbl_port = QLabel("Serial port")
        lbl_port.setObjectName("controls-caption")
        port_row = QHBoxLayout()
        port_row.setSpacing(4)
        self.port_combo = MarqueeComboBox(self)
        self.port_combo.setMinimumWidth(180)
        self.port_combo.setMaximumWidth(420)
        self.port_combo.setToolTip("Serial port for upload and monitoring")
        self.port_combo.setPlaceholderText("Select serial port")
        self.port_combo.showPopup = self._refresh_ports_and_show  # type: ignore
        self.port_combo.currentIndexChanged.connect(self._on_port_changed)
        port_row.addWidget(self.port_combo)
        port_group.addWidget(lbl_port)
        port_group.addLayout(port_row)
        layout.addLayout(port_group, 0, 1)

        # ── Upload speed group ────────────────────────────────────────────────
        spd_group = QVBoxLayout()
        spd_group.setSpacing(1)
        self.lbl_spd = QLabel("Upload speed")
        self.lbl_spd.setObjectName("controls-caption")
        self.upload_speed_combo = QComboBox()
        self.upload_speed_combo.addItems([str(s) for s in UPLOAD_SPEEDS])
        self.upload_speed_combo.setCurrentText(str(DEFAULT_UPLOAD_SPEED))
        self.upload_speed_combo.setFixedWidth(self._get_adaptive_upload_speed_width())
        self.upload_speed_combo.setToolTip("Upload baud rate for flashing firmware")
        self.upload_speed_combo.currentTextChanged.connect(self._on_upload_speed_changed)
        spd_group.addWidget(self.lbl_spd)
        spd_group.addWidget(self.upload_speed_combo)
        layout.addLayout(spd_group, 0, 2)

        # ── OPTIONS section ───────────────────────────────────────────────────
        opt_group = QVBoxLayout()
        opt_group.setSpacing(2)
        lbl_opt = QLabel("Workspace")
        lbl_opt.setObjectName("controls-caption")
        checkbox_row = QHBoxLayout()
        checkbox_row.setSpacing(3)
        opt_row = QHBoxLayout()
        opt_row.setSpacing(3)

        self.cb_timestamp = QCheckBox("Timestamps")
        self.cb_timestamp.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.cb_timestamp.setToolTip("Show timestamps in console and monitor output")
        from main.core.config import load_gui_config
        init_ts = bool(getattr(self._backend, "timestamp_enabled", False)) if (self._backend and hasattr(self._backend, "timestamp_enabled")) else bool(load_gui_config().get("timestamp_enabled", False))
        self.cb_timestamp.setChecked(init_ts)
        self.cb_timestamp.stateChanged.connect(self._on_timestamp_changed)
        checkbox_row.addWidget(self.cb_timestamp)

        self.cb_skip_compile = QCheckBox("Skip Compile")
        self.cb_skip_compile.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.cb_skip_compile.setToolTip("Reuse this board's saved build when its source files and target settings are unchanged")
        self._skip_compile_requested = bool(load_gui_config().get("skip_compile", True))
        self.cb_skip_compile.setEnabled(False)
        self.cb_skip_compile.stateChanged.connect(self._on_skip_compile_changed)
        checkbox_row.addWidget(self.cb_skip_compile)

        self.btn_detach_editor = QPushButton("Detach Editor")
        self.btn_detach_editor.setFixedHeight(26)
        self.btn_detach_editor.setObjectName("btn-detach-editor")
        self.btn_detach_editor.setToolTip("Pop out the code editor into an independent floating window")
        self.btn_detach_editor.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_detach_editor.clicked.connect(self._toggle_editor_detachment)
        opt_row.addWidget(self.btn_detach_editor)

        self.btn_toggle_editor = QPushButton("Hide Editor")
        self.btn_toggle_editor.setFixedHeight(26)
        self.btn_toggle_editor.setObjectName("btn-toggle-editor")
        self.btn_toggle_editor.setToolTip("Toggle visibility of the code editor pane")
        self.btn_toggle_editor.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_editor.clicked.connect(self._toggle_editor_pane)
        opt_row.addWidget(self.btn_toggle_editor)

        self.btn_toggle_monitors = QPushButton("Hide Monitors")
        self.btn_toggle_monitors.setFixedHeight(26)
        self.btn_toggle_monitors.setObjectName("btn-toggle-monitors")
        self.btn_toggle_monitors.setToolTip("Toggle visibility of the bottom console and monitor tabs")
        self.btn_toggle_monitors.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_monitors.clicked.connect(self._toggle_monitors_pane)
        opt_row.addWidget(self.btn_toggle_monitors)

        self.btn_settings = QPushButton("Settings", icon_name="settings")
        self.btn_settings.setFixedHeight(26)
        self.btn_settings.setObjectName("btn-settings")
        self.btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_settings.clicked.connect(self._open_settings)
        opt_row.addWidget(self.btn_settings)

        self.btn_ai = QPushButton(_WORKBENCH_LABEL, icon_name="side-panel")
        self.btn_ai.setFixedHeight(26)
        self.btn_ai.setObjectName("btn-ai-assistant")
        self.btn_ai.setToolTip("Show or hide Workbench with AI Assistant, HTML Preview, and Schematic")
        self.btn_ai.setCheckable(True)
        self.btn_ai.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai.clicked.connect(self._toggle_ai_panel)
        opt_row.addWidget(self.btn_ai)

        # Workspace actions collapse when their measured row cannot fit.
        self.btn_opt_dropdown = QPushButton("Options ")
        self.btn_opt_dropdown.setObjectName("btn-options-dropdown")
        self.btn_opt_dropdown.setFixedHeight(26)
        self.btn_opt_dropdown.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_opt_dropdown.setToolTip("Additional view options, Settings, and Workbench")
        self.btn_opt_dropdown.clicked.connect(self._toggle_options_menu)
        self.btn_opt_dropdown.setVisible(False)
        opt_row.addWidget(self.btn_opt_dropdown)

        self._opt_popup = None
        self._is_compact = False

        # Keep the caption in the actions column so spare width never separates
        # it from Detach Editor (or Options in compact layouts). The checkboxes
        # share the buttons' row and stay together at their natural widths.
        workspace_grid = QGridLayout()
        workspace_grid.setContentsMargins(0, 0, 0, 0)
        workspace_grid.setHorizontalSpacing(3)
        workspace_grid.setVerticalSpacing(2)
        workspace_grid.addLayout(checkbox_row, 1, 0)
        workspace_grid.setColumnStretch(1, 1)
        workspace_grid.addWidget(lbl_opt, 0, 2, alignment=Qt.AlignmentFlag.AlignLeft)
        workspace_grid.addLayout(opt_row, 1, 2)
        opt_group.addLayout(workspace_grid)
        layout.addLayout(opt_group, 0, 3)
        self._groups = (board_group, port_group, spd_group, opt_group)
        self._group_labels = (lbl_board, lbl_port, self.lbl_spd, lbl_opt)
        self._short_window = False
        self._tiny_window = False
        self._cramped_window = False
        self._row_mode = None

    def _populate_initial(self) -> None:
        """Populate board and port combos from backend initial state.

        Per stable reference (hardware_port_mixin.py:415), board and port
        are always empty on launch — user must explicitly select them.
        """
        if not self._backend:
            return

        # Board always starts empty / unconfigured on launch (per user requirement)
        self.board_selector.set_board("")
        if self._backend:
            self._backend.current_board = ""

        # Populate port dropdown but don't auto-select
        self._refresh_ports()
        if not self._backend.current_port:
            self.port_combo.setCurrentIndex(-1)
        else:
            idx = self.port_combo.findData(self._backend.current_port)
            if idx < 0:
                idx = self.port_combo.findText(self._backend.current_port)
            if idx >= 0:
                self.port_combo.setCurrentIndex(idx)
            else:
                self.port_combo.setCurrentIndex(-1)

        # Apply initial button gating
        self._update_action_button_states_on_controls()

        # Synchronize skip compile availability based on whether project is already compiled
        # Fingerprints may involve many source files. Use the already-coalesced
        # backend worker rather than blocking construction on a cache scan.
        self.on_skip_compile_availability(False)
        if self._backend and getattr(self._backend, "current_board", ""):
            self._backend.update_skip_compile_availability()

    def _open_board_search_dialog(self) -> None:
        """Open the BoardSearchDialog modal matching the stable release."""
        if getattr(self, "_upload_phase_locked", False) or not self.board_selector.isEnabled():
            return
        if self._backend and getattr(self._backend, "is_upload_phase_active", lambda: False)():
            return
        from main.qt.board_dialog import BoardSearchDialog

        current = self.board_selector.text() or (self._backend.current_board if self._backend else "")
        catalog = None
        if getattr(self._backend, "is_micropython", False) is True:
            from main.core.micropython_backend import boards
            catalog = boards()  # MicroPython sketches choose from MicroPython's own boards.
        dlg = BoardSearchDialog(
            parent=self.window(),
            current_board=current,
            board_list=None,
            on_select_callback=self._select_board_from_dialog,
            backend=self._backend,
            catalog=catalog,
        )
        dlg.exec()
        dlg.deleteLater()

    def _select_board_from_dialog(self, selected_board: str) -> None:
        if getattr(self, "_upload_phase_locked", False) or not selected_board:
            return
        if self._backend and getattr(self._backend, "is_upload_phase_active", lambda: False)():
            return
        self.board_selector.set_board(selected_board)
        self._on_board_changed(selected_board)

    def _update_hardware_defaults_for_board(self, board_name: str, *, update_monitor: bool = True) -> None:
        """Apply board family defaults for monitor baud and upload speed."""
        from main.core.board_catalog import SUPPORTED_BOARDS
        from main.core.constants import default_monitor_baud, board_reset_capabilities
        from main.core.target_profile import requires_upload_port, serial_upload_speed

        b_info = SUPPORTED_BOARDS.get(board_name)
        if not b_info:
            for k, v in SUPPORTED_BOARDS.items():
                if k.lower() == board_name.lower():
                    b_info = v
                    break
        b_info = b_info or {}

        fam = board_reset_capabilities(
            b_info.get("platform", ""),
            b_info.get("board", ""),
            board_name,
            b_info.get("framework", ""),
        ).get("family")

        # Upload speed configuration
        if getattr(self, "_upload_phase_locked", False):
            self.upload_speed_combo.setEnabled(False)
            self.upload_speed_combo.setToolTip("Upload speed is locked while compiling or uploading firmware.")
            return

        from main.core.constants import DEFAULT_UPLOAD_SPEED, ESP_UPLOAD_SPEEDS, esp_upload_speed

        def offer(items):
            # Exactly these entries: a board's fixed rate must not stay behind in the ESP list.
            if [self.upload_speed_combo.itemText(i) for i in range(self.upload_speed_combo.count())] != items:
                self.upload_speed_combo.clear()
                self.upload_speed_combo.addItems(items)

        previous = self.upload_speed_combo.blockSignals(True)
        if fam in {"espressif32", "espressif8266"} and requires_upload_port(b_info):
            self.upload_speed_combo.setEnabled(True)
            self.upload_speed_combo.setToolTip("Serial upload speed for this ESP board.")
            offer([str(speed) for speed in ESP_UPLOAD_SPEEDS])
            self.upload_speed_combo.setCurrentText(
                esp_upload_speed(getattr(self._backend, "upload_speed", "") if self._backend else "",
                                 DEFAULT_UPLOAD_SPEED))
        else:
            speed = serial_upload_speed(b_info) or "Auto"
            offer([speed])
            self.upload_speed_combo.setCurrentText(speed)
            self.upload_speed_combo.setEnabled(False)
            self.upload_speed_combo.setToolTip(
                f"Fixed by this board's bootloader: {speed} baud. Serial Monitor baud is separate."
                if speed != "Auto" else "Uses this board's USB/programmer recipe; no user-selected upload baud.")
        self.upload_speed_combo.blockSignals(previous)
        if not update_monitor:
            return

        # Default monitor baud rate configuration
        mon_baud = default_monitor_baud(
            b_info.get("platform", ""),
            b_info.get("board", ""),
            board_name,
        )
        if self._backend:
            try:
                # The sketch's own Serial.begin() rate wins over the board default;
                # the backend reads the sketch off the GUI thread.
                apply_default = getattr(self._backend, "apply_board_monitor_baud", None)
                if callable(apply_default):
                    apply_default(int(mon_baud))
                else:
                    self._backend.set_baud_rate(int(mon_baud))
            except Exception:
                pass

    def _refresh_ports(self) -> None:
        if not self._backend:
            return
        ports = getattr(self._backend, "_last_known_ports", [])
        if not isinstance(ports, list):
            ports = []
        # Mark ports other windows hold as the list opens, not up to a monitor
        # poll later: only the claiming PIDs are checked, so this stays cheap.
        try:
            from main.core.config import annotate_port_owners
            ports = annotate_port_owners(ports)
        except (OSError, ValueError):
            ports = getattr(self._backend, "_published_ports", ports)
        self.on_ports_updated(ports)

    def _refresh_ports_and_show(self) -> None:
        if getattr(self, "_upload_phase_locked", False) or not self.port_combo.isEnabled():
            return
        if self._backend:
            self._backend.request_port_scan()  # Wi-Fi boards answer within a couple of seconds.
        self._refresh_ports()
        MarqueeComboBox.showPopup(self.port_combo)

    def _on_board_changed(self, board_name: str) -> None:
        if getattr(self, "_upload_phase_locked", False):
            return
        if self._backend:
            self._backend.select_board(board_name)
        else:
            self._update_hardware_defaults_for_board(board_name)
        self._update_action_button_states_on_controls()

    def _on_port_changed(self, index: int) -> None:
        if getattr(self, "_upload_phase_locked", False):
            return
        if not self._backend:
            return
        port = self.port_combo.currentData() or ""
        from main.core.config import port_owner_window
        owner = port_owner_window(port) if port else None
        if owner:
            # Held by another MCU Flasher or Lite window: never select it here.
            self._backend.emit("notification", {
                "title": "Serial port unavailable",
                "message": f"{port} is selected in {owner}. Release it there first.",
                "type": "warning",
            })
        if owner or self._backend.select_port(port) is False:
            # Refused: show the backend's real selection, or none, never the
            # refused port, and gray the held port out at once.
            self.port_combo.blockSignals(True)
            owned = self._backend.current_port or ""
            self.port_combo.setCurrentIndex(self.port_combo.findData(owned) if owned else -1)
            self.port_combo.blockSignals(False)
            self.port_combo.refresh_current_text()
            if owner:
                self._refresh_ports()
        self._update_action_button_states_on_controls()

    def _on_upload_speed_changed(self, speed: str) -> None:
        if getattr(self, "_upload_phase_locked", False):
            return
        if not self._backend or not speed:
            return
        from main.core.constants import DEFAULT_UPLOAD_SPEED, UNCOMMON_UPLOAD_SPEED, esp_upload_speed
        kept = esp_upload_speed(getattr(self._backend, "upload_speed", ""), DEFAULT_UPLOAD_SPEED)
        if speed == str(UNCOMMON_UPLOAD_SPEED) and kept != speed and not self._confirm_uncommon_upload_speed(speed, kept):
            # Stay on the speed in use; nothing reached the backend.
            previous = self.upload_speed_combo.blockSignals(True)
            self.upload_speed_combo.setCurrentText(kept)
            self.upload_speed_combo.blockSignals(previous)
            return
        self._backend.set_upload_speed(speed)

    def _confirm_uncommon_upload_speed(self, speed: str, kept: str) -> bool:
        """Ask before an uncommon upload speed is used: it works, but not with every bridge."""
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self.window())
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("Upload speed")
        box.setText(f"Use {speed} baud for uploads?")
        box.setInformativeText(
            f"{speed} baud is an uncommon upload speed, and uploads at it might be unstable on "
            f"some boards, USB adapters or cables. If an upload fails, choose a lower speed "
            f"such as 921600 and upload again.")
        use = box.addButton(f"Use {speed}", QMessageBox.ButtonRole.AcceptRole)
        keep = box.addButton(f"Keep {kept}", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        self._speed_prompt = box  # Checks find the open question here.
        try:
            box.exec()
        finally:
            self._speed_prompt = None
        return box.clickedButton() is use

    def _on_timestamp_changed(self, state: int) -> None:
        enabled = bool(state)
        if self._backend and hasattr(self._backend, "set_timestamp_enabled"):
            if self._backend.set_timestamp_enabled(enabled) is False:
                from main.qt.preferences import restore_checkbox
                restore_checkbox(self.cb_timestamp, bool(self._backend.timestamp_enabled))
        else:
            from main.qt.preferences import save_display_preference, restore_checkbox
            if not save_display_preference("timestamp_enabled", enabled, "Timestamps"):
                restore_checkbox(self.cb_timestamp, not enabled)
                return
            from main.qt.signals import signals
            if hasattr(signals, "timestamp_toggled"):
                signals.timestamp_toggled.emit(enabled)

    def _on_skip_compile_changed(self, state: int) -> None:
        requested = bool(state)
        from main.qt.preferences import save_display_preference, restore_checkbox
        if not save_display_preference("skip_compile", requested, "Skip Compile"):
            restore_checkbox(self.cb_skip_compile, self._skip_compile_requested)
            return
        self._skip_compile_requested = requested
        if self._backend:
            self._backend.set_skip_compile(requested and self.cb_skip_compile.isEnabled())

    def _update_action_button_states_on_controls(self) -> None:
        """Notify the PrimaryToolbar to refresh compile/upload gating."""
        mw = self.window()
        if mw and hasattr(mw, '_primary_toolbar'):
            mw._primary_toolbar._update_action_button_states()

    def _open_settings(self) -> None:
        from main.qt.settings_dialog import SettingsDialog
        existing = getattr(self, "_settings_dialog", None)
        if existing is not None:
            existing.raise_()
            existing.activateWindow()
            return
        dlg = SettingsDialog(self._backend, parent=self.window())
        self._settings_dialog = dlg
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        def finished(result):
            self._settings_dialog = None
            if result == dlg.DialogCode.Accepted and getattr(dlg, "esp_idf_install_requested", False) is True:
                restart = getattr(self.window(), "restart_for_esp_idf", None)
                if callable(restart):
                    QTimer.singleShot(0, self, restart)
            elif result == dlg.DialogCode.Accepted and getattr(dlg, "arduino_install_requested", False) is True:
                restart = getattr(self.window(), "restart_for_arduino", None)
                if callable(restart):
                    QTimer.singleShot(0, self, restart)
            elif result == dlg.DialogCode.Accepted and dlg.offline_mode_restart_requested:
                window = self.window()
                if hasattr(window, "restart_for_offline_mode"):
                    window.restart_for_offline_mode(dlg.offline_mode_previous)
            elif result == dlg.DialogCode.Accepted and getattr(dlg, "interface_restart_requested", False):
                # Ask on a clean event-loop turn, never inside the dialog's own close.
                QTimer.singleShot(0, self, self._offer_interface_restart)

        dlg.finished.connect(finished)
        # Keep the main Qt loop running; never nest exec() inside a popup's
        # native close/mouse event. The owned dialog remains window-modal.
        dlg.open()

    def _offer_interface_restart(self) -> None:
        """Qt reads its scale factor at start-up: offer to reopen this window at the new size."""
        window = self.window()
        if not hasattr(window, "restart_to_apply_interface_size"):
            return
        from PySide6.QtWidgets import QMessageBox
        if getattr(self._backend, "is_ghost_sketch", False) is True:
            QMessageBox.information(window, "Interface size saved",
                                    "Save this Ghost Sketch to a folder first; the new interface size applies "
                                    "to every window opened after that.")
            return
        message = ("The interface size takes effect when a window starts. Save your sketch and "
                   "reopen this window at the new size now?\n\nOther open project windows change "
                   "size the next time they open.")
        warning = getattr(window, "project_session_warning", lambda: "")()
        if warning:
            message += "\n\n" + warning
        box = QMessageBox(QMessageBox.Icon.Question, "Apply the new interface size?",
                          message, QMessageBox.StandardButton.NoButton, window)
        restart = box.addButton("Restart now", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(restart)
        box.exec()
        if box.clickedButton() is restart:
            # The window's restart refuses, with a message, while an operation runs.
            window.restart_to_apply_interface_size()

    def _toggle_ai_panel(self, checked: bool) -> None:
        self.btn_ai.setText(_HIDE_WORKBENCH_LABEL if checked else _WORKBENCH_LABEL)
        mw = self.window()
        if hasattr(mw, "toggle_ai_panel"):
            mw.toggle_ai_panel(checked)

    def set_ai_panel_visible(self, visible: bool) -> None:
        self.btn_ai.blockSignals(True)
        self.btn_ai.setChecked(visible)
        self.btn_ai.setText(_HIDE_WORKBENCH_LABEL if visible else _WORKBENCH_LABEL)
        self.btn_ai.blockSignals(False)

    def _toggle_editor_detachment(self) -> None:
        mw = self.window()
        if hasattr(mw, "toggle_editor_detachment"):
            mw.toggle_editor_detachment()

    def _toggle_editor_pane(self) -> None:
        mw = self.window()
        if hasattr(mw, "toggle_editor_pane"):
            mw.toggle_editor_pane()

    def _toggle_monitors_pane(self) -> None:
        mw = self.window()
        if hasattr(mw, "toggle_monitors_pane"):
            mw.toggle_monitors_pane()

    def set_editor_detached(self, detached: bool) -> None:
        """Detached reads as an active Liquid Glass accent, sized exactly like the normal toggle.

        The monitors stay in the main window while the editor is detached, so Hide
        Monitors is neither shown nor clickable until the editor is attached again."""
        self._editor_detached_state = bool(detached)
        self.btn_toggle_monitors.setEnabled(not detached)
        if detached:
            self.btn_toggle_monitors.setVisible(False)
        elif not getattr(self, "_is_compact", False):
            self.btn_toggle_monitors.setVisible(True)
        if hasattr(self, "_controls_reflow_timer"):
            self._controls_reflow_timer.start(0)
        if detached:
            from main.qt.theme import liquid_button_sheet
            from main.core.theme import Theme
            self.btn_detach_editor.setText("Attach Editor")
            self.btn_detach_editor.setStyleSheet(liquid_button_sheet(
                Theme.active_theme, "accent", radius=11,
                selector="QPushButton#btn-detach-editor", font_size=10.5, padding="2px 6px"))
        else:
            self.btn_detach_editor.setText("Detach Editor")
            self.btn_detach_editor.setStyleSheet("")

    def set_editor_visible(self, visible: bool) -> None:
        self.btn_toggle_editor.setText("Hide Editor" if visible else "Show Editor")
        # Detach/Attach stays enabled regardless of editor pane visibility —
        # a hidden editor can still be popped out into its own window.

    def set_monitors_visible(self, visible: bool) -> None:
        self.btn_toggle_monitors.setText("Hide Monitors" if visible else "Show Monitors")

    @Slot(list)
    def on_ports_updated(self, ports: list) -> None:
        """Refresh port combo from signal, preserving selection if still present."""
        def port_label(port: dict) -> str:
            # Ports held by another MCU Flasher or Lite window are marked, not hidden.
            label = f"{port['device']}  -  {port['description']}"
            return f"{label}  (in use)" if port.get("occupied") else label

        current_port = self.port_combo.currentData() or (self._backend.current_port if self._backend else "")
        if (current_port and self._backend
                and not any(p.get("device") == current_port for p in ports)
                and getattr(self._backend, "_serial_handoff_pending", lambda _: False)(current_port)):
            ports = list(ports) + [{"device": current_port, "description": "Waiting for USB bootloader"}]

        # Diff against existing items to prevent closing an open popup or unnecessary redraws
        existing_items = []
        for i in range(self.port_combo.count()):
            d = self.port_combo.itemData(i)
            if d:
                existing_items.append((d, self.port_combo.itemText(i)))
        new_items = [(p["device"], port_label(p)) for p in ports]

        if existing_items == new_items and existing_items:
            if current_port:
                idx = self.port_combo.findData(current_port)
                if idx >= 0 and self.port_combo.currentIndex() != idx:
                    self.port_combo.blockSignals(True)
                    self.port_combo.setCurrentIndex(idx)
                    self.port_combo.blockSignals(False)
                    self.port_combo.refresh_current_text()
            self._update_action_button_states_on_controls()
            return

        self.port_combo.blockSignals(True)
        self.port_combo.clear()
        restore_idx = -1
        if ports:
            for i, p in enumerate(ports):
                # USB and Wi-Fi (OTA) rows, as the Arduino IDE marks them.
                self.port_combo.addItem(port_label(p), userData=p["device"])
                self._set_port_icon(i)
                if p.get("network"):
                    where = f"{p['device']}:{p.get('ota_port') or 3232}" + (f" · {p['hostname']}" if p.get("hostname") else "")
                    self.port_combo.setItemData(i, f"{p['description']}\n{where}\n" + (
                        "Wi-Fi upload asks for the board's OTA password" if p.get("auth") else "Wi-Fi upload, no password"),
                        Qt.ItemDataRole.ToolTipRole)
                owned = getattr(self._backend, "current_port", "") if self._backend else ""
                if p.get("occupied") and p["device"] != owned:
                    # Held by another MCU Flasher or Lite window: listed, not selectable.
                    item = self.port_combo.model().item(i)
                    if item is not None:
                        item.setEnabled(False)
                        item.setToolTip("Selected in another MCU Flasher or Lite window")
                    continue
                if current_port and p["device"] == current_port:
                    restore_idx = i

            # Display only. The port monitor owns a missing or returning board:
            # selecting or releasing here would drop this window's claim on it.
            self.port_combo.setCurrentIndex(restore_idx)
        else:
            self.port_combo.addItem("No ports detected", userData="")
            self.port_combo.setCurrentIndex(-1)
        self.port_combo.blockSignals(False)
        self.port_combo.refresh_current_text()
        self._update_action_button_states_on_controls()

    @Slot(dict)
    def on_board_selected(self, payload: dict) -> None:
        board = payload.get("board_name", "")
        self.board_selector.set_board(board)
        if board:
            self._update_hardware_defaults_for_board(board)
        # Source fingerprinting is already coalesced by the backend worker.
        # Never hash the sketch synchronously while handling board selection.
        self.on_skip_compile_availability(False)
        self._update_action_button_states_on_controls()

    @Slot(dict)
    def on_port_selected(self, payload: dict) -> None:
        port = payload.get("port", "")
        previous = self.port_combo.blockSignals(True)
        self.port_combo.setCurrentIndex(self.port_combo.findData(port) if port else -1)
        self.port_combo.blockSignals(previous)
        self.port_combo.refresh_current_text()
        self._update_action_button_states_on_controls()
        self._controls_reflow_timer.start(0)  # A Wi-Fi port hides Upload speed.

    def _speed_hidden(self, micropython: bool) -> bool:
        """MicroPython firmware always flashes at 460800, and a Wi-Fi (OTA) upload has no serial speed."""
        from main.core.ota import is_network_port
        return micropython or is_network_port(self.port_combo.currentData() or "")

    @Slot(bool)
    def on_skip_compile_availability(self, available: bool) -> None:
        effective = bool(available and self._skip_compile_requested)
        self.cb_skip_compile.setEnabled(available)
        previous = self.cb_skip_compile.blockSignals(True)
        self.cb_skip_compile.setChecked(effective)
        self.cb_skip_compile.blockSignals(previous)
        if self._backend:
            self._backend.set_skip_compile(effective)

    @Slot(dict)
    def _on_project_updated(self, payload: dict) -> None:
        """Handle project folder change: refresh board and compile cache state."""
        if not self._backend:
            return
        current = self._backend.current_board or ""
        self.board_selector.set_board(current)
        if current:
            self._update_hardware_defaults_for_board(current)
        self.on_skip_compile_availability(False)
        self._backend.update_skip_compile_availability()
        self._update_action_button_states_on_controls()
        self.set_responsive_width(self.width())

    def sync_timestamp(self, enabled: bool) -> None:
        if hasattr(self, "cb_timestamp") and self.cb_timestamp.isChecked() != enabled:
            self.cb_timestamp.blockSignals(True)
            self.cb_timestamp.setChecked(enabled)
            self.cb_timestamp.blockSignals(False)

    def set_upload_phase_locked(self, locked: bool) -> None:
        """Lock or unlock port, board, and upload speed selection during the upload phase."""
        if getattr(self, "_upload_phase_locked", False) == locked:
            return
        self._upload_phase_locked = locked

        # Board selection controls
        self.board_selector.setEnabled(not locked)
        self.board_selector.setCursor(Qt.CursorShape.ArrowCursor if locked else Qt.CursorShape.PointingHandCursor)
        self.board_selector.setToolTip(
            "Board selection is locked while compiling or uploading firmware."
            if locked else "Click to search & select MCU board"
        )

        # Port selection controls
        self.port_combo.setEnabled(not locked)
        self.port_combo.setCursor(Qt.CursorShape.ArrowCursor if locked else Qt.CursorShape.PointingHandCursor)
        self.port_combo.setToolTip(
            "Port selection is locked while compiling or uploading firmware."
            if locked else "Serial port for upload and monitoring"
        )
        if locked and hasattr(self.port_combo, "hidePopup"):
            try:
                self.port_combo.hidePopup()
            except Exception:
                pass

        # Upload speed controls
        if locked:
            self.upload_speed_combo.setEnabled(False)
            self.upload_speed_combo.setToolTip("Upload speed is locked while compiling or uploading firmware.")
            if hasattr(self.upload_speed_combo, "hidePopup"):
                try:
                    self.upload_speed_combo.hidePopup()
                except Exception:
                    pass
        else:
            board = self._backend.current_board if self._backend else ""
            self._update_hardware_defaults_for_board(board, update_monitor=False)

    @Slot(dict)
    def on_operation_phase(self, payload: dict) -> None:
        """Lock port, board, and upload speed during compiling and uploading phases."""
        is_busy: bool = bool(payload.get("is_busy", False))
        phase: str = str(payload.get("phase", "")).lower()
        op: str = str(payload.get("op", "")).lower()

        is_operation_phase = (
            is_busy
            and (
                phase in (
                    "compile", "compiling", "resolving", "installing",
                    "flash", "flashing", "upload", "connecting",
                    "writing", "erasing", "verifying", "toolchain",
                )
                or op in ("compile", "upload", "flash")
            )
        )

        self.set_upload_phase_locked(is_operation_phase)

    def connect_signals(self, sig_bus, *, connect_theme: bool = True) -> None:
        sig_bus.ports_updated.connect(self.on_ports_updated)
        if hasattr(sig_bus, "port_selected"):
            sig_bus.port_selected.connect(self.on_port_selected)
        sig_bus.board_selected.connect(self.on_board_selected)
        if hasattr(sig_bus, "project_updated"):
            sig_bus.project_updated.connect(self._on_project_updated)
        if hasattr(sig_bus, "skip_compile_availability_changed"):
            sig_bus.skip_compile_availability_changed.connect(self.on_skip_compile_availability)
        if hasattr(sig_bus, "timestamp_toggled"):
            sig_bus.timestamp_toggled.connect(self.sync_timestamp)
        if hasattr(sig_bus, "operation_phase"):
            sig_bus.operation_phase.connect(self.on_operation_phase)
        if connect_theme and hasattr(sig_bus, "theme_changed"):
            sig_bus.theme_changed.connect(self.apply_theme)

    def apply_theme(self, theme_name: str) -> None:
        for button in self.findChildren(QPushButton):
            button.refresh_icon()
        if getattr(self, "_editor_detached_state", False):
            self.set_editor_detached(True)  # Its local sheet carries theme colors.
        if hasattr(self, "board_selector"):
            self.board_selector.update()
        if hasattr(self, "port_combo"):
            for index in range(self.port_combo.count()):
                self._set_port_icon(index)
            self.port_combo.update()
        self._controls_reflow_timer.start(0)
        self.update()

    def _set_port_icon(self, index: int) -> None:
        """USB and Wi-Fi (OTA) rows, marked as the Arduino IDE marks them, in the current theme's ink."""
        from main.core.ota import is_network_port
        device = self.port_combo.itemData(index)
        if device:
            self.port_combo.setItemIcon(index, icon("wifi" if is_network_port(device) else "usb", size=16))

    def _get_adaptive_upload_speed_width(self, width: int | None = None) -> int:
        """Reserve text and arrow space in Qt logical pixels."""
        try:
            fm = self.upload_speed_combo.fontMetrics()
            text_w = max(fm.horizontalAdvance(str(s)) for s in UPLOAD_SPEEDS)
        except Exception:
            text_w = 48

        return max(86, text_w + 44)

    def update_adaptive_sizing(self) -> None:
        """Recalculate from the current window after a screen or font change."""
        self.set_responsive_width(self.width())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_groups"):
            self.set_responsive_width(event.size().width())

    def event(self, event):
        result = super().event(event)
        if (hasattr(self, "_groups") and not self._updating_responsive
                and event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.FontChange,
                                     QEvent.Type.StyleChange, QEvent.Type.Show)):
            self._controls_reflow_timer.start(0)
        return result

    def _reflow(self, width: int, micropython: bool) -> None:
        # Use actual content hints so translated labels and system fonts fit too.
        groups = self._groups
        tiny = self._is_tiny(width)
        # On a short window captions yield to the editor: their fields explain
        # themselves and keep their tooltips.
        short = tiny or self._short_window
        for index, group in enumerate(groups):
            group.setDirection(QBoxLayout.Direction.LeftToRight if short else QBoxLayout.Direction.TopToBottom)
            self._group_labels[index].setVisible(not short or (index == 2 and getattr(self, "_speed_caption_inline", False)))
        no_speed = self._speed_hidden(micropython)
        self.upload_speed_combo.setVisible(not no_speed)
        if no_speed:
            self.lbl_spd.setVisible(False)
        self.cb_timestamp.setVisible(not tiny)
        self.cb_skip_compile.setVisible(not tiny and not micropython)
        if tiny:
            self.board_selector.setMinimumWidth(70)
            self.port_combo.setMinimumWidth(100)
        self._grid.setContentsMargins(*(8, 2, 8, 2) if self._cramped_window else (14, 4, 14, 4) if short else (14, 6, 14, 6))
        self._grid.setSpacing(3 if short else 6)
        if getattr(self, "_options_short", None) != short:
            self.btn_opt_dropdown.setText("" if short else "Options ")
            self.btn_opt_dropdown.setIcon(icon("settings") if short else QIcon())
            self._options_short = short
        self.btn_opt_dropdown.setAccessibleName("Workspace options")
        self.btn_opt_dropdown.setMinimumWidth(30 if short else 0)
        self.btn_opt_dropdown.setMaximumWidth(30 if short else 16777215)
        # The action buttons' minimums would squeeze their labels, so they count at full width.
        required = sum(group.minimumSize().width() for group in groups[:3]) + groups[3].sizeHint().width() + _CONTROLS_CHROME
        if tiny or (short and width >= required):
            mode = 5
        elif short:
            mode = 4
        else:
            mode = 1 if width >= required else (2 if width >= 520 else 3)
        if mode != self._row_mode:
            for group in groups:
                self._grid.removeItem(group)
            for col in range(4):
                self._grid.setColumnStretch(col, 0)
                self._grid.setColumnMinimumWidth(col, 0)
            if mode in (1, 5):
                for col, group in enumerate(groups):
                    self._grid.addLayout(group, 0, col)
                if mode == 5:
                    # A long serial port name is as much worth reading as a long board name.
                    self._grid.setColumnStretch(0, 3)
                    self._grid.setColumnStretch(1, 2)
                else:
                    self._grid.setColumnStretch(3, 1)
            elif mode == 2:
                for col, group in enumerate(groups[:3]):
                    self._grid.addLayout(group, 0, col)
                self._grid.addLayout(groups[3], 1, 0, 1, 3)
                self._grid.setColumnStretch(1, 1)
            elif mode == 3:
                self._grid.addLayout(groups[0], 0, 0, 1, 2)
                self._grid.addLayout(groups[1], 1, 0)
                self._grid.addLayout(groups[2], 1, 1)
                self._grid.addLayout(groups[3], 2, 0, 1, 2)
                self._grid.setColumnStretch(0, 1)
            else:
                # Both rows reach both edges. The board row ends with the workspace
                # options; the port field runs on to the upload speed, which sits flush
                # right under the options button. In two plain columns the speed box
                # floated in the middle of the options' width with nothing lined up.
                self._grid.addLayout(groups[0], 0, 0)
                self._grid.addLayout(groups[3], 0, 1, 1, 2)
                self._grid.addLayout(groups[1], 1, 0, 1, 2)
                self._grid.addLayout(groups[2], 1, 2, 1, 1, Qt.AlignmentFlag.AlignRight)
                self._grid.setColumnStretch(0, 1)
            self._row_mode = mode
        if mode == 4:
            # Only the speed box's own width belongs to its column; the rest of the
            # options' width goes to the port field beside it.
            # Both columns are set outright: left to itself, Qt shares the options'
            # spanning width between them and the speed box floats in its column again.
            speed = groups[2].sizeHint().width()
            between = max(0, groups[3].sizeHint().width() - speed - self._grid.horizontalSpacing())
            if (self._grid.columnMinimumWidth(1), self._grid.columnMinimumWidth(2)) != (between, speed):
                self._grid.setColumnMinimumWidth(1, between)
                self._grid.setColumnMinimumWidth(2, speed)
        port_maximum = 16777215 if mode == 4 else 420
        if self.port_combo.maximumWidth() != port_maximum:
            self.port_combo.setMaximumWidth(port_maximum)
        self.setFixedHeight(max(30 if short else 54, self._grid.sizeHint().height()))

    def _is_tiny(self, width: int) -> bool:
        """One row of essentials: very short windows, or short ones too narrow to share a row."""
        return width < 900 and (self._tiny_window or (self._cramped_window and width < 520))

    def set_responsive_height(self, height: int) -> None:
        short = height < 800
        tiny = height < 350
        cramped = height < 420
        if (short, tiny, cramped) != (self._short_window, self._tiny_window, self._cramped_window):
            self._short_window = short
            self._tiny_window = tiny
            self._cramped_window = cramped
            self.set_responsive_width(self.width())

    def is_compact(self) -> bool:
        return getattr(self, "_is_compact", False)

    def set_responsive_width(self, width: int) -> None:
        """Choose a stable row from current logical font and native style metrics."""
        if self._updating_responsive:
            return
        self._updating_responsive = True
        try:
            width = min(max(1, int(width)), self.width()) if self.isVisible() else max(1, int(width))
            self._current_width = width
            micropython = getattr(self._backend, "is_micropython", False) is True
            no_speed = self._speed_hidden(micropython)
            for widget in (self.board_selector, self.port_combo, self.upload_speed_combo,
                           self.cb_timestamp, self.cb_skip_compile):
                widget.ensurePolished()
            board_width = max(140, self.board_selector._get_adaptive_width())
            port_width = max(140, self.port_combo.fontMetrics().horizontalAdvance("Select serial port") + 56)
            tiny = self._is_tiny(width)
            if tiny:
                board_width, port_width = 70, 100
            speed_width = self._get_adaptive_upload_speed_width()
            detached = getattr(self, "_editor_detached_state", False)
            actions = tuple(button for button in (self.btn_detach_editor, self.btn_toggle_editor,
                                                  self.btn_toggle_monitors, self.btn_settings, self.btn_ai)
                            if not (detached and button is self.btn_toggle_monitors))
            # Reserve the widest label for each toggle to keep Controls stable.
            for button, labels in ((self.btn_ai, (_WORKBENCH_LABEL, _HIDE_WORKBENCH_LABEL)),
                                   (self.btn_toggle_editor, ("Hide Editor", "Show Editor")),
                                   (self.btn_toggle_monitors, ("Hide Monitors", "Show Monitors")),
                                   (self.btn_detach_editor, ("Detach Editor", "Attach Editor"))):
                reserved = max(PrimaryToolbar._button_width(button, text) for text in labels)
                if button.minimumWidth() != reserved:
                    button.setMinimumWidth(reserved)

            def checkbox_width(widget, text):
                fm = widget.fontMetrics()
                return widget.sizeHint().width() + fm.horizontalAdvance(text) - fm.horizontalAdvance(widget.text())

            checkboxes = checkbox_width(self.cb_timestamp, "Timestamps")
            if not micropython:
                checkboxes += checkbox_width(self.cb_skip_compile, "Skip Compile") + 3
            workspace = checkboxes + sum(max(button.minimumWidth(), button.sizeHint().width()) for button in actions) + 18
            caption = self.lbl_spd.fontMetrics().horizontalAdvance("Upload speed")
            # Stacked above its field the caption shares the field's width. On one row it
            # needs its own, so it is the first thing to yield there.
            one_row = tiny or self._short_window
            fields = board_width + port_width + (
                0 if no_speed else speed_width if one_row else max(speed_width, caption))
            compact = tiny or width < fields + workspace + _CONTROLS_CHROME
            compact_workspace = checkboxes + PrimaryToolbar._button_width(
                self.btn_opt_dropdown, "Options", plain_icon=True) + 6
            abbreviate = compact and width < fields + compact_workspace + _CONTROLS_CHROME
            spare = max(0, width - (fields + (compact_workspace if compact else workspace) + _CONTROLS_CHROME))
            self._speed_caption_inline = one_row and not tiny and not no_speed and spare >= caption + 6
            if self._speed_caption_inline:
                spare -= caption + 6
            if not tiny:
                # Long board and port names read better than empty space on wide
                # monitors, and need no scrolling marquee once they fit.
                board_width += min(spare // 2, max(0, 420 - board_width))
                port_width += min(spare // 4, max(0, 320 - port_width))
            signature = (micropython, no_speed, detached, width, board_width, port_width, speed_width, fields, workspace,
                         compact, abbreviate, self._short_window, self._tiny_window, self._cramped_window,
                         self._speed_caption_inline, self.font().toString())
            previous_signature = getattr(self, "_controls_signature", None)
            if signature == previous_signature:
                return
            self._controls_signature = signature
            self.board_selector.setMinimumWidth(board_width)
            self.port_combo.setMinimumWidth(port_width)
            self.upload_speed_combo.setFixedWidth(speed_width)
            self._is_compact = compact
            for button in actions:
                button.setVisible(not compact)
            if detached:
                self.btn_toggle_monitors.setVisible(False)
            self.btn_opt_dropdown.setVisible(compact)
            language_changed = previous_signature is not None and previous_signature[0] != micropython
            if self._opt_popup is not None and (not compact or language_changed):
                self._opt_popup.close()
                self._opt_popup = None

            # Abbreviate only if even the compact single row needs the space.
            for widget, label in ((self.cb_timestamp, "TS" if abbreviate else "Timestamps"),
                                  (self.cb_skip_compile, "Skip" if abbreviate else "Skip Compile"),
                                  (self.lbl_spd, "SPD" if abbreviate else "Upload speed")):
                if widget.text() != label:
                    widget.setText(label)
            for group in self._groups:
                group.invalidate()
            self._reflow(width, micropython)
        finally:
            self._updating_responsive = False

    def _toggle_options_menu(self) -> None:
        """Show popup containing option buttons that are collapsed in compact mode."""
        if hasattr(self, "_opt_popup") and self._opt_popup and self._opt_popup.isVisible():
            self._opt_popup.close()
            self._opt_popup = None
            return

        popup = CompactDropdownPopup(self)
        popup.destroyed.connect(lambda: setattr(self, "_opt_popup", None)
                                if getattr(self, "_opt_popup", None) is popup else None)
        from main.core.theme import Theme
        mw = self.window()

        if self._row_mode == 5:
            micropython = getattr(self._backend, "is_micropython", False) is True
            checkboxes = [("Timestamps", self.cb_timestamp)]
            if not micropython:
                checkboxes.append(("Skip Compile", self.cb_skip_compile))
            for label, checkbox in checkboxes:
                popup.add_button(
                    ("" if checkbox.isChecked() else "") + label,
                    checkbox.click, Theme.BG_LIGHT, Theme.BG_HOVER,
                    enabled=checkbox.isEnabled(),
                )

        # 1. Detach / Attach Editor
        detached = getattr(mw, "_editor_detached", False) or (self.btn_detach_editor.text() == "Attach Editor")
        det_text = "Attach Editor" if detached else "Detach Editor"
        det_bg, det_hover = Theme.BTN_CLEAR, Theme.BTN_CLEAR_H  # Glass like its neighbors.
        popup.add_button(
            det_text,
            self.btn_detach_editor.click,
            det_bg,
            det_hover,
            enabled=self.btn_detach_editor.isEnabled(),
        )

        # 2. Hide / Show Editor
        editor_visible = getattr(mw, "_editor_pane_visible", True)
        ed_text = "Hide Editor" if editor_visible else "Show Editor"
        popup.add_button(
            ed_text,
            self.btn_toggle_editor.click,
            Theme.BTN_CLEAR,
            Theme.BTN_CLEAR_H,
            enabled=self.btn_toggle_editor.isEnabled(),
        )

        # 3. Hide / Show Monitors (absent while the editor is detached: the monitors stay)
        if not detached:
            monitors_visible = getattr(mw, "_monitors_pane_visible", True)
            mon_text = "Hide Monitors" if monitors_visible else "Show Monitors"
            popup.add_button(
                mon_text,
                self.btn_toggle_monitors.click,
                Theme.BTN_CLEAR,
                Theme.BTN_CLEAR_H,
                enabled=self.btn_toggle_monitors.isEnabled(),
            )

        # 4. Settings
        popup.add_button(
            "Settings",
            self.btn_settings.click,
            Theme.BTN_CLEAR,
            Theme.BTN_CLEAR_H,
            enabled=True,
        )

        # 5. Workbench
        workbench_visible = getattr(mw, "_ai_visible", False) or self.btn_ai.isChecked()
        workbench = popup.add_button(
            _HIDE_WORKBENCH_LABEL if workbench_visible else _WORKBENCH_LABEL,
            self.btn_ai.click,
            Theme.CYAN_DIM if workbench_visible else Theme.BTN_CLEAR,
            Theme.CYAN if workbench_visible else Theme.BTN_CLEAR_H,
        )
        workbench.setMinimumWidth(PrimaryToolbar._button_width(workbench, _HIDE_WORKBENCH_LABEL))

        popup.show_below(self.btn_opt_dropdown, min_width=max(125, self.btn_opt_dropdown.width()), alignment="right")
        self._opt_popup = popup
