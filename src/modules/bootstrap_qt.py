"""Original Qt setup view, imported lazily after the target Qt install is ready."""
from __future__ import annotations
from functools import partial
import re
import sys
import time
from pathlib import Path
from typing import Optional
from PySide6.QtWidgets import (QApplication, QVBoxLayout, QHBoxLayout, QLabel,
    QPlainTextEdit, QCheckBox, QFrame, QPushButton, QStackedWidget, QWidget)
from PySide6.QtCore import Qt, QTimer, Slot, QPointF
from PySide6.QtGui import (QIcon, QTextCursor, QTextCharFormat, QColor, QFont,
    QTextBlockUserData, QPainter, QPainterPath, QPen, QLinearGradient)
from main.core.theme import Theme
from main.qt.frameless import RADIUS, move_window, remove_frame, round_corners
from main.qt.log_follow import LogFollow, preserve_log_view
from main.qt.glass import GlassDialog
from main.qt.icons import app_icon, icon
from main.qt.setup_components import GlassCard, VectorGlyph, StatusChip, SetupProgressRow
from main.qt.taskbar import window_hidden, window_shown
from main.qt.theme import tips_only_when_cut
from src.modules.bootstrap_micropython import firmware_line_tone
from src.modules.bootstrap_presentation import BootstrapPresentation, concise_status
from src.modules.ui_palette import setup_text_palette, frosted_palette


class _SetupHeading(QTextBlockUserData):
    def __init__(self, kind):
        super().__init__()
        self.kind = kind


class SetupActivityEdit(QPlainTextEdit):
    """Selectable journal text with static, viewport-sized circuit dividers."""

    def mark_heading(self, block, kind):
        if block.isValid() and block.text():
            block.setUserData(_SetupHeading(kind))

    def heading_dividers(self):
        """Only visible headings need painting, regardless of history size."""
        block = self.firstVisibleBlock()
        offset = self.contentOffset()
        while block.isValid():
            bounds = self.blockBoundingGeometry(block).translated(offset)
            if bounds.top() > self.viewport().height():
                break
            marker = block.userData()
            previous = block.previous()
            if (block.isVisible() and isinstance(marker, _SetupHeading)
                    and previous.isValid() and not previous.text()):
                gap = self.blockBoundingGeometry(previous).translated(offset)
                y = gap.center().y()
                if y >= 0:
                    fragment = block.begin().fragment()
                    color = fragment.charFormat().foreground().color()
                    right = self.viewport().width() - 10
                    if marker.kind == "subsection":
                        right = min(right, self.viewport().width() * .65)
                    if right > 44:
                        yield block.blockNumber(), y, right, color, marker.kind
            block = block.next()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for _, y, right, color, kind in self.heading_dividers():
            ink = QColor(color)
            ink.setAlpha(150 if kind == "section" else 95)
            rim = QColor(color)
            rim.setAlpha(70 if kind == "section" else 45)
            fade = QColor(color)
            fade.setAlpha(0)
            gradient = QLinearGradient(34, y, right, y)
            gradient.setColorAt(0, rim)
            gradient.setColorAt(1, fade)
            painter.setPen(QPen(gradient, 1))
            painter.drawLine(QPointF(34, y), QPointF(right, y))
            # A small etched trace echoes the app's original circuit-chip mark.
            trace = QPainterPath(QPointF(4, y))
            trace.lineTo(17, y)
            trace.lineTo(21, y - 3)
            trace.lineTo(29, y - 3)
            trace.lineTo(33, y)
            painter.setPen(QPen(ink, 1.25))
            painter.drawPath(trace)
        painter.end()


class BootstrapDialog(GlassDialog):
    SPINNER = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]

    def __init__(self, gui, context):
        super().__init__()
        self._gui = gui
        self._context = context
        # Lite opened this window: it wears Lite's paper look; everything else is unchanged.
        self._lite = bool(getattr(context, "lite", False))
        self._allow_close = False
        self._live_block_start: Optional[int] = None
        self._live_block_len: int = 0
        self._live_block_type: Optional[str] = None
        self._presentation = BootstrapPresentation()
        self.details_expanded = False
        # MicroPython setup's per-board page (header card and that board's output), built on first use.
        self._firmware_page = None
        self._firmware_active = False
        self.setWindowTitle("MCU Flasher — Setup")
        self.setObjectName("BootstrapDialog")
        try:
            from main.qt.theme import register_fonts
            register_fonts()
        except ImportError:
            pass  # Standalone setup can still use the system UI font.
        self.setFont(QFont("Montserrat", 10))

        # Match the reference setup's 70% full-screen sizing in Qt's
        # logical coordinates, then fit the native frame to the work area.
        from main.qt.responsive import active_screen, fit_dialog, ScreenWatcher, work_area
        area = work_area(self)
        screen = active_screen(self)
        screen_width = screen.geometry().width() if screen else area.width
        screen_height = screen.geometry().height() if screen else area.height
        preferred = (max(520, int(screen_width * 0.70)),
                     max(420, int(screen_height * 0.70)))
        fit_dialog(self, preferred, (340, 300))
        self._screen_watcher = ScreenWatcher(self)
        remove_frame(self)
        from src.modules.runtime_resources import performance_profile
        self._constrained = performance_profile().constrained
        self._display_char_limit = 256000 if self._constrained else 1000000

        from src.modules.bootstrap_paper import LOGO
        self.setWindowIcon(QIcon(str(LOGO)) if self._lite else app_icon())

        # Windows only: a launch from a console can open setup behind it, so it starts on
        # top for one second. Elsewhere, changing that flag on a shown window destroys and
        # recreates its native window, which Linux desktops draw as a black frame blinking
        # around it; Wayland cannot keep a window on top anyway.
        if sys.platform == "win32":
            try:
                self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
                QTimer.singleShot(1000, self._unset_topmost)
            except Exception:
                pass

        # Checkbox checkmark icons (dynamic multi-user discovery)
        icons_dir = self._context.root / "src" / "assets" / "icons"
        if not (icons_dir / "checkbox_checked.svg").exists():
            icons_dir = Path(__file__).resolve().parent.parent / "assets" / "icons"
        icon_checked = (icons_dir / "checkbox_checked.svg").as_posix()
        icon_checked_dim = (icons_dir / "checkbox_checked_disabled.svg").as_posix()

        pal, mode = self._context.resolve_theme()
        # The scene behind this window follows the same theme as everything drawn on it.
        Theme.apply_theme(mode)
        from src.modules.svg_icons import control_assets
        controls = control_assets(mode)
        icon_checked, icon_checked_hover = controls["hover"], controls["setup-hover"]
        icon_checked_dim = controls["disabled"]
        pal = setup_text_palette(frosted_palette(pal, prefix="T_"), glass=True)
        if self._lite:
            from src.modules import bootstrap_paper as paper
            from src.modules.lite_launch import lite_dark_mode
            pal = paper.palette(lite_dark_mode())
        self._theme_pal = pal
        self._theme_mode = mode

        from main.qt.theme import glass_tokens
        glass = glass_tokens(mode)
        bg_darkest  = pal["T_BG_DARKEST"]
        bg_dark     = pal["T_BG_DARK"]
        bg_mid      = pal["T_BG_MID"]
        bg_light    = pal["T_BG_LIGHT"]
        bg_hover    = pal["T_BG_HOVER"]
        border      = pal["T_BORDER"]
        border_lit  = pal.get("T_BORDER_LIT", pal["T_CYAN"])
        text        = pal["T_TEXT"]
        text_dim    = pal["T_TEXT_DIM"]
        text_bright = pal["T_TEXT_BRIGHT"]
        cyan        = pal["T_CYAN"]

        base_style = f"""
            QDialog#BootstrapDialog {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {bg_mid}, stop:1 {bg_darkest});
                color: {text};
                font-family: 'Montserrat', 'Segoe UI', system-ui, sans-serif;
            }}
            QFrame#setupHeader, QFrame#setupFooter {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {bg_light}, stop:1 {bg_dark});
                border: 1px solid {border};
                border-top: 1px solid {border_lit};
                border-radius: 12px;
            }}
            QLabel {{ background: transparent; border: none; color: {text}; }}
            QLabel#titleLabel {{
                color: {text_bright};
                font-family: 'Montserrat', 'Segoe UI', sans-serif;
                font-size: 17px;
                font-weight: bold;
                letter-spacing: 0.5px;
            }}
            QLabel#subLabel {{
                color: {text_dim};
                font-family: 'Montserrat', 'Segoe UI', sans-serif;
                font-size: 11px;
            }}
            QLabel#timerLabel {{
                color: {cyan};
                font-family: 'Consolas', monospace;
                font-size: 12px;
                font-weight: bold;
                background: {glass['well']};
                border: 1px solid {glass['rim']};
                border-radius: 10px;
                padding: 8px 12px;
                qproperty-alignment: AlignCenter;
            }}
            QLabel#spinLabel {{
                color: {cyan};
                font-size: 13px;
                font-weight: bold;
            }}
            QLabel#statusLabel {{
                color: {text_bright};
                font-family: 'Montserrat', 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 600;
            }}
            QLabel#pctLabel {{
                color: {cyan};
                font-size: 12px;
                font-weight: bold;
                font-family: 'Consolas', monospace;
            }}
            QProgressBar {{
                background-color: {bg_mid};
                border: 1px solid {border};
                border-radius: 2px;
                height: 6px;
                text-align: right;
            }}
            QProgressBar::chunk {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {cyan}, stop:1 {border_lit});
                border-radius: 2px;
            }}
            QPlainTextEdit#logEdit {{
                background: {glass['reading']};
                border: 1px solid {glass['reading_rim']};
                border-radius: 12px;
                color: {text};
                font-family: 'Consolas', 'Cascadia Code', monospace;
                font-size: 12px;
                padding: 12px;
            }}
            /* ── High-Visibility Modern Pill ScrollBars ────────── */
            QScrollBar:vertical {{
                background: transparent;
                width: 13px;
                margin: 0px;
                border: none;
            }}
            QScrollBar::handle:vertical {{
                background: {glass['handle']};
                min-height: 26px;
                border-radius: 4px;
                margin: 3px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {cyan};
            }}
            QScrollBar::handle:vertical:pressed {{
                background: {border_lit};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
                background: none;
                border: none;
            }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: none;
            }}
            QScrollBar:horizontal {{
                background: transparent;
                height: 13px;
                margin: 0px;
                border: none;
            }}
            QScrollBar::handle:horizontal {{
                background: {glass['handle']};
                min-width: 26px;
                border-radius: 4px;
                margin: 3px;
            }}
            QScrollBar::handle:horizontal:hover {{
                background: {cyan};
            }}
            QScrollBar::handle:horizontal:pressed {{
                background: {border_lit};
            }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
                width: 0px;
                background: none;
                border: none;
            }}
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
                background: none;
            }}
            /* ── High-Visibility CheckBoxes with Vector Checkmark ─ */
            QCheckBox {{
                background: transparent;
                color: {text};
                font-family: 'Montserrat', 'Segoe UI', sans-serif;
                font-size: 11px;
                font-weight: 500;
                spacing: 8px;
            }}
            QCheckBox:hover {{
                color: {text_bright};
            }}
            QCheckBox:focus {{
                color: {cyan};
            }}
            QCheckBox::indicator {{
                width: 15px;
                height: 15px;
                border-radius: 5px;
                border: 1px solid {glass['rim']};
                background: {glass['well']};
            }}
            QCheckBox::indicator:hover {{
                border-color: {cyan};
                background-color: {bg_hover};
            }}
            QCheckBox::indicator:pressed {{
                background-color: {bg_mid};
                border-color: {border_lit};
            }}
            QCheckBox::indicator:checked {{
                background-color: {cyan};
                border: 1px solid {border_lit};
                image: url("ICON_CHECKED");
            }}
            QCheckBox::indicator:checked:hover {{
                background-color: {border_lit};
                border-color: {cyan};
                image: url("ICON_CHECKED_HOVER");
            }}
            QCheckBox::indicator:checked:pressed {{
                background-color: {cyan};
                border-color: {border_lit};
                image: url("ICON_CHECKED");
            }}
            QCheckBox::indicator:disabled {{
                border-color: {border};
                background-color: {bg_dark};
            }}
            QCheckBox::indicator:checked:disabled {{
                background-color: {bg_mid};
                border-color: {border};
                image: url("ICON_CHECKED_DIM");
            }}
            QPushButton {{
                background-color: {bg_mid};
                color: {text_bright};
                border: 1px solid {border};
                border-radius: 4px;
                padding: 4px 10px;
                font-family: 'Montserrat', 'Segoe UI', sans-serif;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background-color: {bg_hover};
                border: 1px solid {border_lit};
                color: {text_bright};
            }}
        """
        self.setStyleSheet(
            base_style.replace("ICON_CHECKED_DIM", icon_checked_dim).replace("ICON_CHECKED_HOVER", icon_checked_hover).replace("ICON_CHECKED", icon_checked)
        )

        # Cached painted cards provide the same quiet depth as the workspace.
        self.setStyleSheet(self.styleSheet() + f"""
            QFrame#setupHeader, QFrame#setupFooter, QFrame#setupActivity {{
                background: transparent; border: none; border-radius: 12px;
            }}
            QPlainTextEdit#summaryEdit, QPlainTextEdit#logEdit {{
                background: transparent; border: none; padding: 2px 0px;
                color: {text}; selection-background-color: {bg_hover}; selection-color: {text_bright};
            }}
            QPlainTextEdit#summaryEdit {{ font-family: 'Montserrat', 'Segoe UI'; font-size: 12px; }}
            QLabel#activityLabel {{ color: {text_bright}; font-size: 12px; font-weight: 600; }}
            QPushButton#detailsButton {{ background: transparent; border-radius: 7px; padding: 5px 9px; font-size: 11px; }}
            QPushButton#detailsButton:checked {{ background: {bg_mid}; border-color: {border_lit}; }}
            QPushButton#detailsButton:focus {{ border: 1px solid {cyan}; }}
        """)
        if self._lite:
            self.setStyleSheet(paper.style_sheet(pal))
        card_type, chip_type, row_type, button_type = (
            (paper.PaperCard, paper.PaperChip, paper.PaperProgressRow, partial(paper.PaperButton, shadow=pal["T_SHADOW"]))
            if self._lite else (GlassCard, StatusChip, SetupProgressRow, QPushButton))
        self._button_type = button_type
        self._card_type = card_type
        self._purpose_panel = None
        self._purpose_blurred = []
        self._purpose_reply = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 10)
        layout.setSpacing(10)

        header = card_type(self, pal, accent=True)
        header.setObjectName("setupHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 14, 16, 14)
        header_layout.setSpacing(12)
        mark = QLabel(header)
        mark.setPixmap(self.windowIcon().pixmap(36, 36))
        header_layout.addWidget(mark)
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        self.title_lbl = QLabel("MCU Lite" if self._lite else "MCU Flasher", header)
        self.title_lbl.setObjectName("titleLabel")
        self.title_lbl.setWordWrap(True)
        self.sub_lbl = QLabel("Runtime setup · Prepare your workspace", header)
        self.sub_lbl.setWordWrap(True)
        self.sub_lbl.setObjectName("subLabel")
        title_col.addWidget(self.title_lbl)
        title_col.addWidget(self.sub_lbl)
        header_layout.addLayout(title_col, 1)
        self.timer_chip = chip_type("00:00", header, pal, icon_name="time")
        self.timer_lbl = self.timer_chip.label
        header_layout.addWidget(self.timer_chip)
        layout.addWidget(header)

        activity = card_type(self, pal)
        activity.setObjectName("setupActivity")
        activity_layout = QVBoxLayout(activity)
        activity_layout.setContentsMargins(16, 12, 16, 12)
        activity_layout.setSpacing(10)
        activity_header = QHBoxLayout()
        self.activity_lbl = QLabel("Setup activity", activity)
        self.activity_lbl.setObjectName("activityLabel")
        activity_header.addWidget(self.activity_lbl, 1)
        self.details_btn = button_type("Technical details", activity)
        self.details_btn.setObjectName("detailsButton")
        self.details_btn.setIcon(icon("details", text_dim))
        self.details_btn.setCheckable(True)
        self.details_btn.setToolTip("Show retained installer output. The detailed run log contains the full output.")
        self.details_btn.toggled.connect(self._set_details_expanded)
        activity_header.addWidget(self.details_btn)
        activity_layout.addLayout(activity_header)

        self.package_panel = QWidget(activity)
        packages = QVBoxLayout(self.package_panel)
        packages.setContentsMargins(0, 0, 0, 0)
        packages.setSpacing(8)
        self.package_rows = [row_type(self.package_panel, pal) for _ in range(3)]
        for row in self.package_rows:
            packages.addWidget(row)
            row.hide()
        self.package_note = QLabel(self.package_panel)
        self.package_note.setStyleSheet(f"color: {text_dim}; font-size: 11px;")
        self.package_note.setWordWrap(True)
        packages.addWidget(self.package_note)
        self.package_panel.hide()
        activity_layout.addWidget(self.package_panel)

        self.log_stack = QStackedWidget(activity)
        self.summary_edit = SetupActivityEdit(self.log_stack)
        self.summary_edit.setObjectName("summaryEdit")
        self.summary_edit.setReadOnly(True)
        self.summary_edit.setMaximumBlockCount(700)
        self.summary_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.log_edit = QPlainTextEdit(self.log_stack)
        self.log_edit.setObjectName("logEdit")
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumBlockCount(1000 if self._constrained else 4000)
        self.log_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log_stack.addWidget(self.summary_edit)
        self.log_stack.addWidget(self.log_edit)
        activity_layout.addWidget(self.log_stack, 1)
        layout.addWidget(activity, 1)
        self._follow = LogFollow(self.log_edit, resume_on_release=True)
        self._summary_follow = LogFollow(self.summary_edit, resume_on_release=True)
        from main.qt.svg_gutter import SvgLogGutter
        self._raw_svg_gutter = SvgLogGutter(self.log_edit, self._log_icon)
        self._summary_svg_gutter = SvgLogGutter(self.summary_edit, self._log_icon)
        self._step_start_cursor = QTextCursor(self.log_edit.document())
        self._step_start_cursor.setKeepPositionOnInsert(True)
        self._summary_step_start = QTextCursor(self.summary_edit.document())
        self._summary_step_start.setKeepPositionOnInsert(True)
        self._step_failed = False
        self._summary_failed = False
        self._setup_widgets = (card_type, chip_type, row_type)

        footer = card_type(self, pal, accent=True)
        footer.setObjectName("setupFooter")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(16, 12, 16, 12)
        footer_layout.setSpacing(10)
        self.overall_row = row_type(footer, pal)
        self.status_lbl = self.overall_row.status_lbl
        tips_only_when_cut(self.status_lbl)
        self.status_lbl.setObjectName("statusLabel")
        self.spin_lbl = self.overall_row.glyph
        self.pct_lbl = self.overall_row.pct_lbl
        self.prog_bar = self.overall_row.progress_bar
        self._on_status(gui._status_text)
        footer_layout.addWidget(self.overall_row)

        self._micropython_reply = None
        self._micropython_installing = False
        self._micropython_previous_progress = None
        self._micropython_description = QLabel(footer)
        self._micropython_description.setWordWrap(True)
        footer_layout.addWidget(self._micropython_description)
        self._micropython_description.hide()

        options_row = QHBoxLayout()
        options_row.setSpacing(12)
        # Updates always install by themselves, so there is nothing to skip here.
        self.auto_scroll_cb = QCheckBox("Auto-Scroll", footer)
        self.auto_scroll_cb.setChecked(True)
        self.auto_scroll_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_scroll_cb.setToolTip("Follow output; pause while holding the scrollbar and resume when released")
        self.auto_scroll_cb.toggled.connect(self._on_autoscroll_toggled)
        options_row.addWidget(self.auto_scroll_cb)
        options_row.addStretch()
        self._micropython_later = button_type("Not now", footer)
        self._micropython_later.clicked.connect(self._defer_micropython)
        self._micropython_install = button_type("Install ESP-IDF", footer)
        self._micropython_install.setProperty("tone", "primary")
        self._micropython_install.clicked.connect(self._install_micropython)
        for button in (self._micropython_later, self._micropython_install):
            button.setAutoDefault(False)
            button.setMinimumHeight(button.sizeHint().height())
            options_row.addWidget(button)
            button.hide()
        footer_layout.addLayout(options_row)
        layout.addWidget(footer)
        # Compatibility handle only: a static vector replaces the decorative spinner.
        self._spinner_timer = QTimer(self)
        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._clock_timer.start(1000)
        self._layout_density = None
        self._fit_density()

    def paintEvent(self, event):
        if self._lite:
            QPainter(self).fillRect(self.rect(), QColor(self._theme_pal["T_BG_MID"]))
        else:
            super().paintEvent(event)
        round_corners(self)

    def mousePressEvent(self, event):
        move_window(self, event)

    def bind_dispatcher(self):
        self._gui._signals.attach(self.dispatch)
        self._event_timer = QTimer(self)
        self._event_timer.timeout.connect(self._gui._signals.drain)
        self._event_timer.start(30)

    def _set_details_expanded(self, expanded):
        self.details_expanded = bool(expanded)
        self.details_btn.blockSignals(True)
        self.details_btn.setChecked(self.details_expanded)
        self.details_btn.blockSignals(False)
        self.details_btn.setText("Activity summary" if self.details_expanded else "Technical details")
        self.details_btn.setToolTip(
            "Show the concise setup activity summary." if self.details_expanded else
            "Show retained installer output. The detailed run log contains the full output.")
        with self._follow.update(), self._summary_follow.update():
            self.log_stack.setCurrentWidget(self.log_edit if self.details_expanded else self._activity_page())
            self.log_stack.layout().activate()
        self.activity_lbl.setText("Installer output" if self.details_expanded else "Setup activity")
        self._render_packages()

    def _render_packages(self):
        follow = getattr(self, "_summary_follow", None)
        if follow is None:
            self._render_package_rows()
        else:
            with follow.update():
                self._render_package_rows()
                self.package_panel.parentWidget().layout().activate()

    def _render_package_rows(self):
        rows = self._presentation.rows
        firmware_queue = self._presentation.block_type == "firmware"
        active = [row for row in rows if row.tone != "ok" and (not firmware_queue or row.tone != "fail")]
        active.sort(key=lambda row: {"fail": 0, "warn": 1, "normal": 2, "dim": 3}.get(row.tone, 2))
        count = 0 if self.height() < 320 else 1 if self.height() < 450 else 3
        visible = active[:count]
        for widget, row in zip(self.package_rows, visible):
            tone = {"normal": "active", "dim": "muted"}.get(row.tone, row.tone)
            widget.set_status(f"{row.name} · {row.status}", tone, "package" if tone == "active" else None)
            widget.set_progress(row.percent)
            widget.setToolTip(row.detail)
            widget.show()
        for widget in self.package_rows[len(visible):]:
            widget.hide()
        complete = len(rows) - len(active)
        if firmware_queue and rows:
            pending = sum(row.tone == "dim" for row in rows)
            ready = sum(row.tone == "ok" for row in rows)
            failed = sum(row.tone == "fail" for row in rows)
            note = f"{ready} ready · {failed} failed · {pending} pending"
        elif rows and not active:
            note = f"{complete} package{'s' if complete != 1 else ''} complete"
        elif len(active) > len(visible):
            note = (f"{len(active)} packages queued or in progress · Technical details" if not visible else
                    f"{complete} complete · {len(active) - len(visible)} more queued or in progress")
        elif complete:
            note = f"{complete} package{'s' if complete != 1 else ''} complete"
        else:
            note = ""
        self.package_note.setText(note)
        self.package_note.setVisible(bool(note))
        if self._firmware_active and active:
            self.firmware_row.set_progress(active[0].percent)  # The board header carries its live row.
        self.package_panel.setVisible(bool(rows) and not self.details_expanded and not self._firmware_active)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "package_panel"):
            self._fit_density()
            self._render_packages()
        if hasattr(self, "_micropython_description"):
            self._fit_micropython_description()
        self._place_purpose_panel()

    def _fit_density(self):
        # Qt already uses logical pixels. Spend less height on card chrome on
        # short work areas, without reducing the chosen display or text scale.
        compact = self.height() < 380
        if getattr(self, "_layout_density", None) == compact:
            return
        self._layout_density = compact
        self.layout().setContentsMargins(*(8, 6, 8, 6) if compact else (14, 14, 14, 10))
        self.layout().setSpacing(6 if compact else 10)
        for name in ("setupHeader", "setupActivity", "setupFooter"):
            card = self.findChild(QFrame, name)
            if card is None:
                continue
            normal = (16, 14, 16, 14) if name == "setupHeader" else (16, 12, 16, 12)
            card.layout().setContentsMargins(*(10, 6, 10, 6) if compact else normal)
            card.layout().setSpacing(6 if compact else 12 if name == "setupHeader" else 10)

    def _summary_format(self, tag, failed=False):
        palette = self._theme_pal
        keys = {"ok": "T_GREEN", "warn": "T_YELLOW", "fail": "T_RED",
                "failed_step": "T_RED", "section": "T_CYAN", "subsection": "T_CYAN", "dim": "T_TEXT_DIM",
                "update": "T_MAGENTA", "normal": "T_TEXT"}
        fmt = QTextCharFormat()
        fmt.setFontFamilies(["Montserrat", "Segoe UI", "sans-serif"])
        fmt.setFontPointSize(11 if tag == "section" else 10 if tag == "subsection" else 9)
        fmt.setFontWeight(QFont.Weight.Bold if tag in ("section", "subsection") else
                          QFont.Weight.DemiBold if tag in ("ok", "fail", "failed_step") or failed else QFont.Weight.Normal)
        fmt.setForeground(QColor(palette["T_RED"] if failed else palette[keys.get(tag, "T_TEXT")]))
        return fmt

    def _append_summaries(self, events):
        palette = self._theme_pal
        with self._summary_follow.update():
            doc = self.summary_edit.document()
            for event in events:
                cursor = QTextCursor(doc)
                cursor.movePosition(QTextCursor.MoveOperation.End)
                if event.tag in ("section", "subsection"):
                    if not doc.isEmpty() and cursor.block().previous().text():
                        cursor.insertText("\n", self._summary_format("dim"))
                if event.tag == "section":
                    self._summary_failed = False
                    self._summary_step_start = QTextCursor(cursor)
                    self._summary_step_start.setKeepPositionOnInsert(True)
                elif event.tag == "fail":
                    self._summary_failed = True
                    recolor = QTextCursor(doc)
                    # The tracking cursor's anchor can advance with appended
                    # text; start a collapsed selection at its stable position.
                    recolor.setPosition(max(0, min(self._summary_step_start.position(), doc.characterCount() - 1)))
                    recolor.setPosition(doc.characterCount() - 1, QTextCursor.MoveMode.KeepAnchor)
                    failed = QTextCharFormat()
                    failed.setForeground(QColor(palette["T_RED"]))
                    failed.setFontWeight(QFont.Weight.DemiBold)
                    recolor.mergeCharFormat(failed)
                prefix = "" if event.tag in ("section", "subsection") else "  "
                heading = cursor.block()
                cursor.insertText(prefix + event.text + "\n", self._summary_format(event.tag, self._summary_failed))
                if event.tag in ("section", "subsection"):
                    self.summary_edit.mark_heading(heading, event.tag)
            excess = doc.characterCount() - BootstrapPresentation.MAX_CHARS - 1
            if excess > 0:
                cursor = QTextCursor(doc)
                cursor.setPosition(0)
                cursor.setPosition(excess, QTextCursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()

    def dispatch(self, name, args):
        try:
            if name == "call":
                self._on_call(*args)
            elif name == "hide":
                self.hide()
            elif name == "close":
                self._on_close()
            else:
                getattr(self, "_on_" + name)(*args)
        except Exception as error:
            self._context.record_exception(f"Bootstrap Qt display event error: {error}")

    def restore_history(self, history):
        """Show what setup reported before this window could open."""
        for text, tag in history:
            self._on_log(text, tag)
        self._on_status(self._gui._status_text)
        self._on_progress(self._gui._overall_progress)
        self._tick_clock()

    def _unset_topmost(self):
        try:
            visible = self.isVisible() and not getattr(self._gui, "_closed", False)
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
            if visible:
                self.show()
        except Exception:
            pass

    def _tick_clock(self):
        elapsed = int(time.time() - self._gui._start_time)
        m, s = divmod(elapsed, 60)
        h, m = divmod(m, 60)
        if h > 0:
            t_str = f"{h:02d}:{m:02d}:{s:02d}"
        else:
            t_str = f"{m:02d}:{s:02d}"
        self.timer_lbl.setText(t_str)
        self.timer_lbl.adjustSize()

    def _log_icon(self, block):
        from src.modules.svg_icons import status_name
        palette = self._theme_pal
        # QTextBlock.charFormat() describes the paragraph separator, which
        # inherits the preceding insertion's format. Read the visible text so
        # stage/status marks stay beside their own line, including after restore
        # or failed-stage recoloring. Empty separators carry no status mark.
        if not block.text().strip():
            return "", palette["T_TEXT_DIM"]
        fragment = block.begin().fragment()
        if not fragment.isValid():
            return "", palette["T_TEXT_DIM"]
        color = fragment.charFormat().foreground().color().name()
        for key, tag in (("T_GREEN", "ok"), ("T_RED", "fail"), ("T_YELLOW", "warn"), ("T_CYAN", "section")):
            if color == palette.get(key):
                return status_name(tag), color
        return "", color

    def _tick_spinner(self):
        pass  # Status is a static vector; actual progress drives its state.

    def _on_autoscroll_toggled(self, checked: bool):
        self._follow.set_enabled(checked)
        self._summary_follow.set_enabled(checked)
        if self._firmware_page is not None:
            self._firmware_follow.set_enabled(checked)

    def _insert_with_bar_styling(self, cursor: QTextCursor, text: str, default_fmt: QTextCharFormat, color: Optional[str] = None):
        """Insert text with enlarged, bold glyph formatting for any progress bar characters."""
        if "▰" not in text and "▱" not in text:
            cursor.insertText(text, default_fmt)
            return
        bar_fmt = QTextCharFormat()
        bar_fmt.setForeground(QColor(color or self._theme_pal["T_CYAN"]))
        bar_fmt.setFontFamilies(["Segoe UI Symbol", "Segoe UI Variable Static Display", "Consolas", "monospace"])
        bar_fmt.setFontPointSize(12.0)
        bar_fmt.setFontWeight(QFont.Weight.Bold)

        for part in re.split(r"([▰▱]+)", text):
            if not part:
                continue
            if part[0] in ("▰", "▱"):
                cursor.insertText(part, bar_fmt)
            else:
                cursor.insertText(part, default_fmt)

    def _activity_page(self):
        return self._firmware_page if self._firmware_active else self.summary_edit

    def _build_firmware_page(self):
        card_type, chip_type, row_type = self._setup_widgets
        pal = self._theme_pal
        page = QWidget(self.log_stack)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        card = card_type(page, pal, accent=True)
        rows = QVBoxLayout(card)
        rows.setContentsMargins(14, 10, 14, 10)
        rows.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(VectorGlyph("memory", card, pal["T_CYAN"], 24))
        self.firmware_name = QLabel(card)
        self.firmware_name.setStyleSheet(f"color: {pal['T_TEXT_BRIGHT']}; font-size: 15px; font-weight: bold;")
        top.addWidget(self.firmware_name)
        self.firmware_tag = QLabel(card)
        self.firmware_tag.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ink = QColor(pal["T_CYAN"])
        pill = (f"border: 2px solid {pal['T_BORDER']}; border-radius: 0px; background: {pal['T_BG_HOVER']};" if self._lite
                else f"border: 1px solid {pal['T_CYAN']}; border-radius: 9px; "
                     f"background: rgba({ink.red()}, {ink.green()}, {ink.blue()}, 34);")
        self.firmware_tag.setStyleSheet(f"{pill} color: {pal['T_CYAN']}; padding: 2px 9px; font-family: 'Consolas', "
                                        "'Cascadia Code', monospace; font-size: 11px; font-weight: bold;")
        top.addWidget(self.firmware_tag)
        top.addStretch(1)
        self.firmware_count = chip_type("", card, pal, tone="active", icon_name="setup")
        top.addWidget(self.firmware_count)
        rows.addLayout(top)
        self.firmware_row = row_type(card, pal)
        rows.addWidget(self.firmware_row)
        layout.addWidget(card)
        self.firmware_log = QPlainTextEdit(page)
        self.firmware_log.setReadOnly(True)
        self.firmware_log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.firmware_log.setStyleSheet(
            f"QPlainTextEdit {{ background: transparent; border: none; padding: 2px 0px; color: {pal['T_TEXT']}; "
            f"selection-background-color: {pal['T_BG_HOVER']}; font-family: 'Consolas', 'Cascadia Code', monospace; "
            "font-size: 12px; }")
        layout.addWidget(self.firmware_log, 1)
        self.log_stack.addWidget(page)
        self._firmware_follow = LogFollow(self.firmware_log, resume_on_release=True)
        self._firmware_follow.set_enabled(self.auto_scroll_cb.isChecked())
        self._firmware_page = page

    @Slot(int, int, str, str, str)
    def _on_firmware(self, index: int, count: int, name: str, board_id: str, detail: str):
        """Start one board's page: its header, and only its own output below it."""
        if self._firmware_page is None:
            self._build_firmware_page()
        self.firmware_name.setText(name)
        self.firmware_tag.setText(board_id)
        self.firmware_count.setText(f"{index + 1} of {count}")
        self.firmware_row.set_status(detail, "active")
        self.firmware_row.set_progress(0)
        self.firmware_log.clear()
        self._firmware_active = True
        if not self.details_expanded:
            self.log_stack.setCurrentWidget(self._firmware_page)
        self._render_packages()

    def _end_firmware(self):
        if self._firmware_active:
            self._firmware_active = False
            if not self.details_expanded:
                self.log_stack.setCurrentWidget(self.summary_edit)
            self._render_packages()

    def _append_firmware_line(self, text):
        pal = self._theme_pal
        line = text[4:] if text.startswith("    ") else text
        key = {"error": "T_RED", "warning": "T_YELLOW", "dim": "T_TEXT_DIM"}.get(firmware_line_tone(line), "T_TEXT")
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(pal[key]))
        with self._firmware_follow.update():
            cursor = QTextCursor(self.firmware_log.document())
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(line + "\n", fmt)

    @Slot(str, str)
    @preserve_log_view()
    def _on_log(self, text: str, tag: str):
        if self._firmware_active and tag == "detail":
            self._append_firmware_line(text)
        self._append_summaries(self._presentation.summaries(text, tag))
        if tag == "section":
            self._presentation.clear_block()
            self._render_packages()
        self._sync_live_block()
        if len(text) > 8192:
            text = text[:8192] + " … [display shortened; full output retained in the setup log]"
        pal = getattr(self, "_theme_pal", self._context.palette)
        green    = pal.get("T_GREEN", "#10b981")
        yellow   = pal.get("T_YELLOW", "#f59e0b")
        red      = pal.get("T_RED", "#ef4444")
        cyan     = pal.get("T_CYAN", "#00e5ff")
        text_dim = pal.get("T_TEXT_DIM", "#64748b")
        magenta  = pal.get("T_MAGENTA", "#c084fc")
        text_c   = pal.get("T_TEXT", "#cbd5e1")
        color_map = {
            "ok": green,
            "warn": yellow,
            "fail": red,
            "section": cyan,
            "subsection": cyan,
            "dim": text_dim,
            "detail": text_dim,
            "update": magenta,
            "normal": text_c,
            "pip_row": cyan,
        }
        doc = self.log_edit.document()

        if tag == "section":
            start_pos = (self._live_block_start if self._live_block_start is not None and self._live_block_len
                         else doc.characterCount() - 1)
            self._step_start_cursor = QTextCursor(doc)
            self._step_start_cursor.setPosition(max(0, min(start_pos, doc.characterCount() - 1)))
            self._step_start_cursor.setKeepPositionOnInsert(True)
            self._step_failed = False

        if tag == "fail":
            self._step_failed = True
            # Recolour the whole output of this failed step in bold red
            cursor_recolor = QTextCursor(doc)
            start_p = max(0, min(self._step_start_cursor.position(), doc.characterCount() - 1))
            cursor_recolor.setPosition(start_p)
            cursor_recolor.setPosition(doc.characterCount() - 1, QTextCursor.MoveMode.KeepAnchor)
            fail_fmt = QTextCharFormat()
            fail_fmt.setForeground(QColor(red))
            fail_fmt.setFontWeight(QFont.Weight.Bold)
            cursor_recolor.mergeCharFormat(fail_fmt)

        # If this step already failed, display remaining output of the step in red
        if getattr(self, "_step_failed", False):
            color = red
        else:
            color = color_map.get(tag, text_c)

        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        if tag in ("section", "subsection", "ok", "fail") or getattr(self, "_step_failed", False):
            fmt.setFontWeight(QFont.Weight.Bold)
        fmt.setFontFamilies(["Consolas", "Cascadia Code", "Courier New", "monospace"])

        msg = text + "\n"
        if (
            self._live_block_start is not None
            and self._live_block_len > 0
            and self._live_block_start < doc.characterCount()
        ):
            cursor = QTextCursor(doc)
            pos = min(self._live_block_start, max(0, doc.characterCount() - 1))
            cursor.setPosition(pos)
            self._insert_with_bar_styling(cursor, msg, fmt, color)
        else:
            cursor = QTextCursor(doc)
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self._insert_with_bar_styling(cursor, msg, fmt, color)

        self._sync_live_block()

        self._trim_display()

    @Slot(str, str)
    @preserve_log_view()
    def _on_update_block(self, block_type: str, table_text: str):
        self._presentation.update_block(block_type, table_text)
        self._render_packages()
        self._sync_live_block()
        table_text = table_text[:65536]
        if not table_text.strip():
            return
        doc = self.log_edit.document()

        if self._live_block_type is not None and self._live_block_type != block_type:
            self._live_block_start = None
            self._live_block_len = 0
        self._live_block_type = block_type

        fmt = QTextCharFormat()
        color = self._theme_pal["T_RED" if self._step_failed else "T_CYAN"]
        fmt.setForeground(QColor(color))
        if self._step_failed:
            fmt.setFontWeight(QFont.Weight.Bold)
        fmt.setFontFamilies(["Consolas", "Cascadia Code", "Courier New", "monospace"])

        cursor = QTextCursor(doc)
        if (
            self._live_block_start is not None
            and self._live_block_len > 0
            and self._live_block_start < doc.characterCount()
        ):
            cursor.setPosition(self._live_block_start)
            end_pos = min(self._live_block_start + self._live_block_len, doc.characterCount() - 1)
            cursor.setPosition(end_pos, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        else:
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self._live_block_start = cursor.position()

        self._insert_with_bar_styling(cursor, table_text, fmt, color)
        # Persistent cursors follow insertion and removal of old log lines.
        # Integer offsets alone become stale when maximumBlockCount trims.
        self._live_end_cursor = QTextCursor(cursor)
        self._live_start_cursor = QTextCursor(doc)
        self._live_start_cursor.setPosition(max(0, cursor.position() - len(table_text.encode("utf-16-le")) // 2))
        self._sync_live_block()

        self._trim_display()

    def _sync_live_block(self):
        start = getattr(self, "_live_start_cursor", None)
        end = getattr(self, "_live_end_cursor", None)
        if start is not None and end is not None:
            self._live_block_start = start.position()
            self._live_block_len = max(0, end.position() - start.position())

    def _trim_display(self):
        doc = self.log_edit.document()
        excess = doc.characterCount() - self._display_char_limit - 1
        if excess > 0:
            cursor = QTextCursor(doc)
            cursor.setPosition(0)
            cursor.setPosition(excess, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            self._sync_live_block()

    def _forget_live_block(self):
        self._live_start_cursor = self._live_end_cursor = None
        self._live_block_start = None
        self._live_block_len = 0
        self._live_block_type = None

    @Slot()
    @preserve_log_view()
    def _on_commit_block(self):
        self._presentation.commit_block()
        self._render_packages()
        self._forget_live_block()
        doc = self.log_edit.document()
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText("\n")

    @Slot()
    @preserve_log_view()
    def _on_clear_block(self):
        self._end_firmware()  # The live row ends with setup's last board.
        self._presentation.clear_block()
        self._render_packages()
        self._sync_live_block()
        if self._live_block_start is not None and self._live_block_len > 0:
            doc = self.log_edit.document()
            if self._live_block_start < doc.characterCount():
                cursor = QTextCursor(doc)
                cursor.setPosition(self._live_block_start)
                end_pos = min(self._live_block_start + self._live_block_len, doc.characterCount() - 1)
                cursor.setPosition(end_pos, QTextCursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()
        self._forget_live_block()

    @Slot(str)
    def _on_status(self, text: str):
        self.overall_row.set_status(concise_status(text), "active")
        self.status_lbl.setToolTip(text)

    @Slot(float)
    def _on_progress(self, val: float):
        if val < 0:  # Running with an unknown total.
            self.overall_row.set_progress(None)
            return
        v = max(0, min(100, int(round(val))))
        # Reported ESP-IDF progress replaces the value shown before setup began.
        self._micropython_previous_progress = None
        self.overall_row.set_progress(v)

    def _on_progress_shown(self, shown: bool):
        self.overall_row.set_bar_shown(shown)

    @Slot(str, bool)
    def _on_stop_spinner(self, done_text: str, ok: bool):
        self._spinner_timer.stop()
        self.overall_row.set_status(concise_status(done_text), "ok" if ok else "fail")
        self.status_lbl.setToolTip(done_text)

    def show_purpose_offer(self, reply):
        """A floating panel, shown before anything downloads: Standard Arduino, MicroPython or both.

        ``reply`` receives "arduino", "micropython" or "both"; closing the window answers nothing.
        """
        from src.modules import setup_purpose
        self.end_purpose_offer()
        self._purpose_reply = reply
        pal = self._theme_pal
        scrim = QFrame(self)
        scrim.setObjectName("purposeScrim")
        scrim.setStyleSheet("QFrame#purposeScrim { background: rgba(0, 0, 0, 90); border: none;"
                            f" border-radius: {RADIUS}px; }}")
        # The same glass card as the window's own panes (paper in MCU Lite). The window
        # behind it is blurred, so the card reads as frosted glass and the log never
        # shows through as text.
        panel = self._card_type(scrim, pal, accent=True)
        panel.setObjectName("purposePanel")
        panel.setStyleSheet("QFrame#purposePanel QLabel { background: transparent; border: none; }")
        self._blur_behind_purpose(scrim)
        column = QVBoxLayout(panel)
        column.setContentsMargins(22, 20, 22, 20)
        column.setSpacing(10)
        title = QLabel(setup_purpose.QUESTION, panel)
        title.setObjectName("purposeTitle")
        title.setWordWrap(True)
        title.setStyleSheet(f"color: {pal['T_TEXT_BRIGHT']}; font-size: 16px; font-weight: 700;")
        note = QLabel(setup_purpose.EXPLANATION, panel)
        note.setObjectName("purposeNote")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {pal['T_TEXT_DIM']}; font-size: 12px;")
        column.addWidget(title)
        column.addWidget(note)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self._purpose_buttons = {}
        for purpose, text in ((setup_purpose.ARDUINO, "Standard Arduino"),
                              (setup_purpose.MICROPYTHON, "MicroPython"),
                              (setup_purpose.BOTH, "Both")):
            button = self._button_type(text, panel)
            button.setObjectName(f"purpose_{purpose}")
            button.setAutoDefault(False)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(max(34, button.sizeHint().height()))
            button.setAccessibleName(setup_purpose.LABELS[purpose])
            button.clicked.connect(lambda _checked=False, purpose=purpose: self._choose_purpose(purpose))
            buttons.addWidget(button, 1)
            self._purpose_buttons[purpose] = button
        column.addLayout(buttons)
        self._purpose_panel = scrim
        self._on_status("Choose what to prepare")
        self._place_purpose_panel()
        scrim.show()
        scrim.raise_()
        self._purpose_buttons[setup_purpose.ARDUINO].setFocus(Qt.FocusReason.OtherFocusReason)

    def _place_purpose_panel(self):
        scrim = getattr(self, "_purpose_panel", None)
        if scrim is None:
            return
        scrim.setGeometry(self.rect())
        panel = scrim.findChild(QFrame, "purposePanel")
        if panel is None:
            return
        width = max(260, min(520, self.width() - 32))
        panel.setFixedWidth(width)
        height = panel.layout().heightForWidth(width) if panel.layout().hasHeightForWidth() else -1
        height = max(height, panel.sizeHint().height(), panel.minimumSizeHint().height())
        panel.setFixedHeight(min(height, max(120, self.height() - 24)))
        panel.move(max(0, (self.width() - width) // 2), max(0, (self.height() - panel.height()) // 2))

    def _choose_purpose(self, purpose):
        reply = self._purpose_reply
        self.end_purpose_offer()
        if reply is not None:
            reply(purpose)

    def _blur_behind_purpose(self, scrim):
        """Frost the window's own panes while the question floats over them."""
        from PySide6.QtWidgets import QGraphicsBlurEffect
        self._clear_purpose_blur()
        for child in self.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if child is scrim or not child.isVisible() or child.graphicsEffect() is not None:
                continue
            blur = QGraphicsBlurEffect(child)
            blur.setBlurRadius(14)
            blur.setBlurHints(QGraphicsBlurEffect.BlurHint.PerformanceHint)
            child.setGraphicsEffect(blur)
            self._purpose_blurred.append(child)

    def _clear_purpose_blur(self):
        for child in self._purpose_blurred:
            try:
                child.setGraphicsEffect(None)
            except RuntimeError:  # Already deleted with the window.
                pass
        self._purpose_blurred = []

    def end_purpose_offer(self):
        scrim = getattr(self, "_purpose_panel", None)
        self._purpose_panel = None
        self._purpose_reply = None
        self._clear_purpose_blur()
        if scrim is not None:
            scrim.hide()
            scrim.deleteLater()

    def purpose_offer_open(self) -> bool:
        return getattr(self, "_purpose_panel", None) is not None

    def show_micropython_offer(self, description, reply, firmware=False):
        self._micropython_reply = reply
        self._micropython_installing = False
        self._micropython_firmware = bool(firmware)  # Boards to build: ESP-IDF itself is installed.
        self._micropython_description.setText(description)
        self._micropython_description.show()
        self._fit_micropython_description()
        self._micropython_install.show()
        self._micropython_later.setText("Not now")
        self._micropython_later.setToolTip("Install ESP-IDF later in Settings.")
        self._micropython_later.setEnabled(True)
        self._on_status("Optional MicroPython firmware tools")
        self._micropython_later.show()
        self._micropython_later.setFocus(Qt.FocusReason.OtherFocusReason)

    def _fit_micropython_description(self):
        label = self._micropython_description
        if not label.isHidden():
            footer = label.parentWidget()
            margins = footer.layout().contentsMargins()
            width = max(1, footer.width() - margins.left() - margins.right())
            label.setMinimumHeight(label.heightForWidth(width))

    def end_micropython_offer(self):
        # Setup that reported progress leaves the bar at its outcome; one
        # stopped before its first report shows the earlier value again.
        if self._micropython_installing and self._micropython_previous_progress is not None:
            self.overall_row.set_progress(self._micropython_previous_progress)
        self._micropython_installing = False
        self._micropython_previous_progress = None
        self._micropython_reply = None
        self._micropython_description.hide()
        self._micropython_install.hide()
        self._micropython_later.hide()

    def _install_micropython(self):
        if self._micropython_reply is None or self._micropython_installing:
            return
        self._micropython_installing = True
        self._micropython_previous_progress = self.prog_bar.value()
        self.overall_row.set_progress(None)
        self._micropython_description.hide()
        self._micropython_install.hide()
        firmware = getattr(self, "_micropython_firmware", False)
        self._micropython_later.setText("Cancel firmware build" if firmware else "Cancel ESP-IDF setup")
        self._micropython_later.setToolTip("")
        self._on_status("Building MicroPython firmware…" if firmware else "Installing ESP-IDF…")
        self._micropython_reply("install")

    def _defer_micropython(self):
        reply = self._micropython_reply
        if reply is None:
            return False
        if self._micropython_installing:
            if self._micropython_later.isEnabled():
                self._micropython_later.setEnabled(False)
                self._on_status("Stopping the firmware build…" if getattr(self, "_micropython_firmware", False)
                                else "Stopping ESP-IDF setup…")
                reply("cancel")
        else:
            self.end_micropython_offer()
            reply("later")
        return True

    @Slot(object, tuple)
    def _on_call(self, func, args):
        try:
            func(*args)
        except Exception as e:
            self._context.record_exception(f"Bootstrap callback error: {e}")

    def showEvent(self, event):
        super().showEvent(event)
        window_shown(self)

    def hideEvent(self, event):
        super().hideEvent(event)
        window_hidden(self, event)

    def reject(self):
        self.close()  # Escape asks what Alt+F4 asks: hiding the window would leave setup running unseen.

    def closeEvent(self, event):
        if getattr(self, "_allow_close", False) or getattr(self._gui, "_closed", False):
            event.accept()
        else:
            event.ignore()
            if self._defer_micropython():
                return
            if sys.platform == "win32":
                try:
                    import ctypes
                    ctypes.windll.user32.MessageBoxW(
                        int(self.winId()),
                        "The setup process is running and cannot be closed.\n\n"
                        "Please wait for it to complete.",
                        "Setup in Progress",
                        0x30,  # MB_ICONWARNING
                    )
                except Exception:
                    pass

    @Slot()
    def _on_close(self):
        self._allow_close = True
        self._spinner_timer.stop()
        self._clock_timer.stop()
        if hasattr(self, "_event_timer"):
            self._event_timer.stop()
        self._gui._signals.close()
        self.close()
        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(50, app.quit)
