#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.qt.main_window — PySide6 QMainWindow for MCU Flasher.

This is the top-level application window.  It assembles all panels and
toolbars into the final layout and wires the signal bus to each widget.

Layout (top-to-bottom):
  ┌─────────────────────────────────────────────────────────┐
  │  PrimaryToolbar  (action buttons, logo, sketch label)   │
  ├─────────────────────────────────────────────────────────┤
  │  ControlsBar  (board, port, baud, options)              │
  ├─────────────────────────────────────────────────────────┤
  │  ┌──────────────────────┬──────────────────────────┐   │
  │  │  QSplitter (horiz)   │   Workbench               │   │
  │  │  ┌────────────────┐  │   (optional, collapsible) │   │
  │  │  │ Monaco Editor  │  │                           │   │
  │  │  │ (QWebEngineView│  │                           │   │
  │  │  ├────────────────┤  │                           │   │
  │  │  │ QTabWidget     │  │                           │   │
  │  │  │ ·Build Console │  │                           │   │
  │  │  │ ·Serial Monitor│  │                           │   │
  │  │  │ ·Compat Devices│  │                           │   │
  │  │  └────────────────┘  │                           │   │
  │  └──────────────────────┴──────────────────────────┘   │
  ├─────────────────────────────────────────────────────────┤
  │  QStatusBar  (status, progress, telemetry)              │
  └─────────────────────────────────────────────────────────┘
"""
from __future__ import annotations

import sys
import os
import time
from pathlib import Path

# pyrefly: ignore [missing-import]
from PySide6.QtCore import Qt, QTimer, Slot, QRect, QEvent, QMargins, QSize
# pyrefly: ignore [missing-import]
from PySide6.QtGui import (
    QKeySequence, QShortcut, QCloseEvent,
    QGuiApplication, QScreen, QFont,
    QFontMetrics,
)
# pyrefly: ignore [missing-import]
from PySide6.QtWidgets import (
    QMainWindow, QMenuBar, QWidget, QVBoxLayout, QSplitter,
    QTabWidget, QStatusBar, QLabel, QProgressBar, QApplication,
    QMessageBox, QSizePolicy,
)

from main.core.ghost_sketch import ghost_sketch_title
from main.qt.signals import signals as sig_bus
from main.qt.responsive import active_screen, work_area, clamp_window, ScreenWatcher
from main.qt.glass import (PaneContainer, PaneStack, PaneTabs, bar_pane, invalidate_scene, paint_scene,
                           pane_for, pane_gutters, pane_radius)
from main.qt.taskbar import window_hidden, window_shown
from main.qt.window_frame import FramedWindow, TitleBar, frame_window

# ── Project root resolution ───────────────────────────────────────────────────
_this_file = Path(__file__).resolve()
# main/qt/main_window.py → project root is 2 levels up
_project_root = _this_file.parent.parent.parent


from main.qt.icons import IconLabel as QLabel

# Full title, compact title and icon for each workspace tool, in tab order.
_TOOL_TABS = (
    ("Build Console", "Build", "compile"),
    ("Serial Monitor", "Serial", "serial"),
    ("Compatible Devices", "Devices", "devices"),
    ("Notifications", "Alerts", "alerts"),
    ("Terminal", "Terminal", "terminal"),
    ("AI Changes", "AI Changes", "edit"),
)


# A stacked assistant keeps its header and a few terminal rows on any window.
_STACKED_ASSISTANT_MINIMUM = 85

# Icon-only tabs have a fixed width in main/qt/theme.py, so they center their icon:
# 18px content, 7px side padding, two 1px borders and a 4px margin.
_ICON_TAB_WIDTH = 38
# Padding of the tool pane's sheet, in main/qt/theme.py, on each side of a tool.
_TOOL_PANE_PADDING = 7
_COMPACT_TOOL_PANE_PADDING = 3
# How far the tab strip sits inside that sheet, from the same stylesheet.
_TAB_STRIP_INSET = 8
_COMPACT_TAB_STRIP_INSET = 4
# A compact text tab's padding is 1px less on each side and its margin 1px less.
_COMPACT_TAB_CHROME_SAVING = 3
# Below this window height the chrome gives its spare pixels to the code.
_SHORT_WINDOW_HEIGHT = 800


def _tool_pane_padding(tabs) -> int:
    return _COMPACT_TOOL_PANE_PADDING if tabs.property("compactPane") else _TOOL_PANE_PADDING


def _tab_strip_inset(tabs) -> int:
    return _COMPACT_TAB_STRIP_INSET if tabs.property("compactPane") else _TAB_STRIP_INSET


def _tab_strip_width(bar, titles, icon_only=False) -> int:
    """Predict the tab strip's width for these titles from its real tab chrome."""
    font = QFont(bar.font())
    font.setPixelSize(12)  # QTabBar::tab in the workspace stylesheet.
    font.setWeight(QFont.Weight.DemiBold)
    metrics = QFontMetrics(font)
    compact = bool(bar.parent().property("compactPane")) if bar.parent() is not None else False
    if not hasattr(bar, "_text_tab_chrome"):
        bar._text_tab_chrome = {}
    if not bar.property("iconOnly"):
        # Only a text tab reports its chrome. Keep the value for when the bar shows icons.
        # A compact tab has less of it, so a value from one mode says nothing about the other.
        bar._text_tab_chrome[compact] = max((bar.tabSizeHint(index).width() - metrics.horizontalAdvance(bar.tabText(index))
                                             for index in range(bar.count())), default=45)
    if icon_only:
        return len(titles) * _ICON_TAB_WIDTH
    known = bar._text_tab_chrome
    chrome = known[compact] if compact in known else known[not compact] + (
        -_COMPACT_TAB_CHROME_SAVING if compact else _COMPACT_TAB_CHROME_SAVING) if known else 45
    # One spare pixel per tab absorbs fractional advances at scaled displays.
    return sum(chrome + metrics.horizontalAdvance(title) + 1 for title in titles)


def _reading_line_height(output) -> int:
    """Height of one complete line in a log view, including frame and padding."""
    metrics = QFontMetrics(output.document().defaultFont())
    margin = int(output.document().documentMargin())
    scrollbar = output.horizontalScrollBar().sizeHint().height() if (
        output.lineWrapMode().value == 0  # NoWrap, in both Qt text edit classes.
        and output.horizontalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAlwaysOff) else 0
    return max(24, metrics.lineSpacing() + margin + 2 * output.frameWidth() + scrollbar + 1)


class MCUMainWindow(FramedWindow, QMainWindow):
    """
    Main application window for MCU Flasher (PySide6).

    Assembles all Qt panels, connects signals, and manages the window lifecycle.
    """

    def __init__(self, backend=None):
        super().__init__()
        # An accepted close must retire the owned WebEngine pages before Qt's
        # application/profile shutdown, even when Python callbacks retain us.
        # Qt defers deletion until the current event/callback has unwound and
        # leaves the window alive when closeEvent refuses the close.
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._backend = backend
        self._ai_visible = False
        self._editor_pane_visible = True
        self._monitors_pane_visible = True
        self._editor_detached = False
        self._is_attaching_editor = False
        self._editor_pane_visible_before_detach = True
        self._divided_panes = (True, True)
        self._detached_window = None
        self._active_operation: str | None = None
        self._operation_generation = 0
        self._startup_complete = False
        self._startup_scheduled = False
        self._pending_catalog = None
        self._pending_operation_close = None
        self._operation_close_timer = QTimer(self)
        self._operation_close_timer.setInterval(150)
        self._operation_close_timer.timeout.connect(self._finish_operation_close)
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.setInterval(60)
        self._layout_timer.timeout.connect(self._settle_embedded_layout)

        self._setup_window()
        self._build_ui()
        from main.qt.ghost_sketch import GhostSketchController
        self._ghost_sketch = GhostSketchController(self)
        self._connect_signals()
        from main.core.theme import Theme
        self._apply_theme_to_panels(Theme.active_theme)
        from main.qt.cursor_visibility import WorkspacePointerGuard
        self._pointer_guard = WorkspacePointerGuard(self)
        self._restore_geometry()
        self._screen_watcher = ScreenWatcher(self, self._on_screen_changed)

    # ─────────────────────────────────────────────────────────────────────────
    # Window setup & Screen Adaptation
    # ─────────────────────────────────────────────────────────────────────────

    def _get_active_screen(self) -> QScreen | None:
        """Use the window's monitor, falling back to the cursor before show."""
        return active_screen(self)

    def _calculate_optimal_geometry(self, screen: QScreen | None = None) -> QRect:
        """Calculate initial window geometry adapted to screen work area dimensions."""
        if screen is None:
            screen = self._get_active_screen()
        area = work_area(self, screen)
        avail = QRect(area.x, area.y, area.width, area.height)
        avail_w = avail.width()
        avail_h = avail.height()

        from src.modules.ui_metrics import WorkArea, workspace_size
        target_w, target_h = workspace_size(WorkArea(avail.x(), avail.y(), avail_w, avail_h))
        from src.modules.ui_metrics import tiling_area_width
        target_w = max(target_w, self._minimum_width_for_display(
            tiling_area_width(avail_w, self._panels_reported(screen)), avail_h))

        # Center within the available work area (respecting taskbar location)
        x = avail.x() + max(0, (avail_w - target_w) // 2)
        y = avail.y() + max(0, (avail_h - target_h) // 2)
        return QRect(x, y, target_w, target_h)

    @staticmethod
    def _minimum_width_for_display(
        screen_width: int, screen_height: int, display_scale: float = 1.0
    ) -> int:
        """Return the half-monitor frame budget; Qt already applies display scale."""
        from src.modules.ui_metrics import workspace_minimum_width
        return workspace_minimum_width(screen_width)

    @staticmethod
    def _panels_reported(screen: QScreen | None) -> bool:
        """Wayland gives clients the whole monitor; docks it occupies go unreported."""
        if screen is None:
            return True
        from PySide6.QtGui import QGuiApplication
        if not QGuiApplication.platformName().lower().startswith("wayland"):
            return True
        return screen.availableGeometry() != screen.geometry()

    def _update_minimum_window_size(self, screen: QScreen | None = None) -> None:
        """Fit the complete normal-window minimum to the logical work area."""
        if screen is None:
            screen = self._get_active_screen()
        area = work_area(self, screen)
        avail = QRect(area.x, area.y, area.width, area.height)
        sw = avail.width()
        sh = avail.height()
        # Native tiling gives half the monitor to the complete decorated frame,
        # while QWidget's minimumWidth constrains only its client area. On
        # Wayland, QWindow can expose its client-side margins before QWidget's
        # cached frameGeometry catches up with the first native resize.
        frame_width = max(0, self.frameGeometry().width() - self.geometry().width())
        frame_height = max(0, self.frameGeometry().height() - self.geometry().height())
        handle = self.windowHandle()
        if handle is not None:
            margins = handle.frameMargins()
            frame_width = max(frame_width, margins.left() + margins.right())
            frame_height = max(frame_height, margins.top() + margins.bottom())
        from src.modules.ui_metrics import tiling_area_width
        tiling_width = tiling_area_width(sw, self._panels_reported(screen))
        new_min_w = max(1, self._minimum_width_for_display(tiling_width, sh) - frame_width)
        # The complete frame keeps at least three quarters of the usable height, so a
        # shrunken window still shows real code above the tools. Title bars count.
        from src.modules.ui_metrics import workspace_minimum_height
        new_min_h = max(1, min(sh, workspace_minimum_height(sh)) - frame_height)
        self.setMaximumWidth(16777215)
        self.setMinimumSize(new_min_w, new_min_h)

    def _setup_window(self) -> None:
        self.setWindowTitle("MCU Flasher")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        # The app's own title bar, with the Flavour menu in it, where the system's was. The logo is in the toolbar.
        self.setMenuWidget(frame_window(self, TitleBar(self, icon=False)))

        # Logical work-area bounds permit compact and portrait desktops.
        screen = self._get_active_screen()
        self._update_minimum_window_size(screen)

        # Apply optimal initial geometry
        initial_geom = self._calculate_optimal_geometry(screen)
        self.setGeometry(initial_geom)

    def paintEvent(self, event) -> None:
        paint_scene(self, self._glass_panes())
        self.finish_frame()

    def _glass_panes(self) -> list:
        """The sheets of glass, each under a widget that paints no background of its own."""
        if not hasattr(self, "_bottom_tabs"):
            return []
        radius = pane_radius(self.height())
        panes = []
        for bar in (self._primary_toolbar, self._controls_toolbar):
            if bar.isVisible() and bar.window() is self:
                panes.append((bar_pane(bar, self), radius))
        if self._editor_area.isVisible():
            # The page draws this sheet itself; this one shows while the page catches up.
            panes.append((pane_for(self._editor_area, self), radius))
        if self._bottom_tabs.isVisible():
            panes.append((pane_for(self._bottom_tabs, self), radius))
        if getattr(self, "_ai_visible", False) and self._workspace_tools.isVisible():
            panes.append((pane_for(self._workspace_tools, self), radius))
        return panes

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        window_hidden(self, event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        window_shown(self)
        if not self._startup_scheduled:
            self._startup_scheduled = True
            QTimer.singleShot(100, self._on_startup)
        self._update_minimum_window_size()
        self._apply_responsive_layout(self.width())

        self.raise_()
        self.activateWindow()
        if sys.platform == "win32":
            try:
                from main.core.config import focus_project_window
                hwnd = int(self.winId())
                if hwnd:
                    focus_project_window(hwnd)
                    QTimer.singleShot(50, lambda: focus_project_window(hwnd))
                    QTimer.singleShot(200, lambda: focus_project_window(hwnd))
            except Exception:
                pass

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_controls_bar"):
            self._controls_bar.set_responsive_height(event.size().height())
        tight = event.size().height() < _SHORT_WINDOW_HEIGHT
        side, edge, handle = pane_gutters(event.size().width(), event.size().height())
        for splitter_name in ("_v_splitter", "_h_splitter"):
            splitter = getattr(self, splitter_name, None)
            if splitter is not None and splitter.handleWidth() != handle:
                splitter.setHandleWidth(handle)
        if hasattr(self, "_central_layout"):
            margins = self._central_layout.contentsMargins()
            if (margins.left(), margins.top()) != (side, edge):
                self._central_layout.setContentsMargins(side, edge, side, edge)
            # A very short window spends its gutters on code.
            compact = event.size().height() < 500
            if hasattr(self, "_bottom_tabs") and bool(self._bottom_tabs.property("compactPane")) != compact:
                self._bottom_tabs.setProperty("compactPane", compact)
                # The tabs' rule selects on this property from above them, so the bar must
                # be polished too, or it keeps the old chrome and reports it as the new one.
                for widget in (self._bottom_tabs, self._bottom_tabs.tabBar()):
                    widget.style().unpolish(widget)
                    widget.style().polish(widget)
        if tight != getattr(self, "_short_screen", None):
            self._short_screen = tight
            for name in ("primary-toolbar", "controls-toolbar"):
                toolbar = self.findChild(QWidget, name)
                if toolbar is not None and toolbar.window() is self:
                    if not hasattr(toolbar, "_full_height_margins"):
                        toolbar._full_height_margins = toolbar.contentsMargins()
                    margins = toolbar._full_height_margins
                    toolbar.setProperty("shortScreen", tight)
                    toolbar.style().unpolish(toolbar)
                    toolbar.style().polish(toolbar)
                    toolbar.setContentsMargins(margins.left(), 0 if tight else margins.top(),
                                               margins.right(), 0 if tight else margins.bottom())
                    toolbar.updateGeometry()
        self._fit_controls_toolbar()
        self._apply_responsive_layout(event.size().width())
        # The bars have just asked for new gaps. Left to the event loop, that layout comes after this
        # size's first paint, and every step of a resize shows the bars at their old places first.
        # A window not on screen yet drops such requests: its first layout stays with the event loop.
        if self.isVisible():
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        self._layout_timer.start()

    def _fit_controls_toolbar(self) -> None:
        """Apply the height budget to the Controls row's native toolbar layout.

        PrimaryToolbar.set_responsive_width alone owns that bar's insets. A second
        owner here restored stale margins on every settle, and the pair moved the
        whole workspace 8 pixels down and back on each tab change. Stylesheet
        polish can reset QToolBarLayout margins later, so write only real changes.
        """
        toolbar = getattr(self, "_controls_toolbar", None)
        layout = toolbar.layout() if toolbar is not None else None
        if layout is None or toolbar.window() is not self:
            return
        toolbar.ensurePolished()
        # QToolBarLayout positions horizontal rows from its left inset, so the
        # insets stay equal. Short windows spend these pixels on the editor.
        inset = 0 if self.height() < _SHORT_WINDOW_HEIGHT else 4
        desired = QMargins(inset, inset, inset, inset)
        if layout.contentsMargins() != desired:
            layout.setContentsMargins(desired)

    def _size_hidden_tool_pages(self) -> None:
        """Keep hidden tools at the pane's size, as QStackedWidget sizes only the current one.

        A page still at its construction size reflows for the wrong height and
        reports a stale minimum, which then moves the pane on first reveal.
        """
        if not hasattr(self, "_bottom_tabs"):
            return
        current = self._bottom_tabs.currentWidget()
        if current is None:
            return
        from main.qt.monitor_options import MonitorOptionsFooter
        for index in range(self._bottom_tabs.count()):
            page = self._bottom_tabs.widget(index)
            if page is not current and page.size() != current.size():
                page.resize(current.size())
            if page is not current:
                for footer in page.findChildren(MonitorOptionsFooter):
                    footer.fit_width(page.width())  # Its rows count toward the pane's minimum.

    def _settle_embedded_layout(self) -> None:
        """Fit embedded views once after a burst of resize/state events."""
        self._fit_controls_toolbar()
        self._arrange_ai_panel()
        self._size_hidden_tool_pages()
        self._apply_responsive_layout(self.width())
        self._fit_panes_for_height()
        if hasattr(self, "_editor_panel") and self._editor_panel and self._editor_panel.isVisible():
            if hasattr(self._editor_panel, "force_layout"):
                self._editor_panel.force_layout()
        if hasattr(self, "_terminal_panel") and self._terminal_panel and self._terminal_panel.isVisible():
            self._terminal_panel._resize_embedded_terminal()
        if hasattr(self, "_ai_panel") and getattr(self, "_ai_visible", False):
            self._ai_panel._resize_embedded_ai()
        self.update()  # The sheets follow whatever this pass moved.

    def _fit_panes_for_height(self) -> None:
        if not hasattr(self, "_bottom_tabs") or self._editor_detached:
            return
        # Measure from the central area: the splitter's own height follows the
        # minimums set below, and a short window would never recover from that.
        available = self.centralWidget().height()
        if self._ai_visible and self._h_splitter.orientation() == Qt.Orientation.Vertical:
            available -= _STACKED_ASSISTANT_MINIMUM + self._h_splitter.handleWidth()
        if available <= 0:
            return
        if not self._editor_pane_visible or not self._monitors_pane_visible:
            editor_min = min(150, available)
            if self._editor_area.minimumHeight() != editor_min:
                self._editor_area.setMinimumHeight(editor_min)
            return
        for output in (getattr(self, "_console_panel", None),
                       getattr(getattr(self, "_serial_panel", None), "_output", None)):
            if output is not None:
                minimum = _reading_line_height(output)
                if output.minimumHeight() != minimum:
                    output.setMinimumHeight(minimum)
        # Reserve tab navigation, fixed header/send rows, and one output line for
        # the tallest tool, not the active one. A budget that followed the active
        # tab moved the divider on every switch, away from where the user put it.
        from main.qt.monitor_options import MonitorOptionsFooter
        pages = [self._bottom_tabs.widget(index) for index in range(self._bottom_tabs.count())]
        tallest = max((page.minimumSizeHint().height() for page in pages), default=0)
        # Monitor options count one row in a page's minimum; their other rows scroll when they do not fit.
        every_row = max((page.minimumSizeHint().height() + sum(footer.sizeHint().height() - footer.minimumHeight()
                                                               for footer in page.findChildren(MonitorOptionsFooter))
                         for page in pages), default=0)
        chrome = self._bottom_tabs.tabBar().sizeHint().height() + _tool_pane_padding(self._bottom_tabs)
        required = chrome + max(24, tallest)
        gap = self._v_splitter.handleWidth()
        # Keep the active tool's fixed controls and first reading line intact
        # on a scaled, short monitor. The editor receives the remaining height
        # and regains its normal minimum as soon as more room is available.
        monitor_min = min(required, max(0, available - gap))
        # Every row of monitor options too, while the editor keeps its normal minimum.
        monitor_min = max(monitor_min, min(chrome + max(24, every_row), available - gap - 150))
        editor_min = min(150, max(0, available - monitor_min - gap))
        if self._editor_area.minimumHeight() != editor_min:
            self._editor_area.setMinimumHeight(editor_min)
        if self._bottom_tabs.minimumHeight() != monitor_min:
            self._bottom_tabs.setMinimumHeight(monitor_min)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._apply_responsive_layout(self.width())
            self._layout_timer.start()

    def _update_tab_titles_responsive(self) -> None:
        """Choose the longest titles that fit, so the strip never has to scroll."""
        if not hasattr(self, "_bottom_tabs"):
            return
        tabs = self._bottom_tabs
        bar = tabs.tabBar()
        # The pane's own width, which the window's says little about once a side panel is open.
        width = tabs.width() - 2 * _tab_strip_inset(tabs)
        # Icons are rendered for the inks of one theme: the unselected text color and the
        # selected chip's ink. Rendering them once and keeping them through a theme change
        # left a white glyph on a white chip, so they follow the theme's inks themselves.
        from main.qt.icons import tab_icon, tab_icon_inks
        inks = tab_icon_inks()
        if getattr(self, "_tab_icon_inks", None) != inks:
            for index, (name, _short, glyph) in enumerate(_TOOL_TABS[:tabs.count()]):
                tabs.setTabIcon(index, tab_icon(glyph))
                bar.setAccessibleTabName(index, name)
            self._tab_icon_inks = inks
        count = min(tabs.count(), len(_TOOL_TABS))
        dense = width < count * _ICON_TAB_WIDTH
        if bool(bar.property("denseIcons")) != dense:
            bar.setProperty("denseIcons", dense)
            bar.setIconSize(QSize(16 if dense else 18, 16 if dense else 18))
            bar.style().unpolish(bar)
            bar.style().polish(bar)
        full = [_TOOL_TABS[index][0] for index in range(count)]
        short = [_TOOL_TABS[index][1] for index in range(count)]
        # Icon-only tabs keep their full names in tooltips and accessible names.
        icons_only = [""] * count
        for titles in (full, short, icons_only):
            if _tab_strip_width(bar, titles, titles is icons_only) <= width:
                break
        if bool(bar.property("iconOnly")) != (titles is icons_only):
            bar.setProperty("iconOnly", titles is icons_only)
            bar.style().unpolish(bar)
            bar.style().polish(bar)
        for index, title in enumerate(titles):
            if tabs.tabText(index) != title:
                tabs.setTabText(index, title)
        # Compact panes slide the selected tool open to show its name beside its icon,
        # but only when even the widest name fits: the strip must never scroll.
        if hasattr(bar, "set_compact_labels"):
            reveal = None
            if titles is icons_only and not dense:
                widest = max((bar.label_extent(label) for label in short), default=0)
                if _tab_strip_width(bar, icons_only, True) + widest <= width:
                    reveal = short
            bar.set_compact_labels(reveal)

    def _apply_responsive_layout(self, w: int) -> None:
        """Propagate responsive width changes to all window components and child panels."""
        # Native toolbar chrome, splitters, font/theme changes and side panes
        # can change child budgets without changing the outer window width.
        if hasattr(self, "_primary_toolbar") and self._primary_toolbar:
            self._primary_toolbar.set_responsive_width(self._primary_toolbar.width())
        if hasattr(self, "_controls_bar") and self._controls_bar:
            self._controls_bar.set_responsive_width(self._controls_bar.width())

        # Panel content width (accounting for open AI side panel or splitters)
        panel_w = w
        if hasattr(self, "_bottom_tabs") and self._bottom_tabs and self._bottom_tabs.width() > 100:
            panel_w = self._bottom_tabs.width() - 2 * _tool_pane_padding(self._bottom_tabs)
        self._update_tab_titles_responsive()

        if hasattr(self, "_console_container") and hasattr(self._console_container, "set_responsive_width"):
            self._console_container.set_responsive_width(panel_w)
        if hasattr(self, "_serial_panel") and hasattr(self._serial_panel, "set_responsive_width"):
            self._serial_panel.set_responsive_width(panel_w)
        if hasattr(self, "_compat_panel") and hasattr(self._compat_panel, "set_responsive_width"):
            self._compat_panel.set_responsive_width(panel_w)
        if hasattr(self, "_notif_panel") and hasattr(self._notif_panel, "set_responsive_width"):
            self._notif_panel.set_responsive_width(panel_w)
        if hasattr(self, "_terminal_panel") and hasattr(self._terminal_panel, "set_responsive_width"):
            self._terminal_panel.set_responsive_width(panel_w)

        if hasattr(self, "_lbl_telemetry"):
            if w < 750:
                self._lbl_telemetry.setVisible(False)
            else:
                self._lbl_telemetry.setVisible(True)

    def _on_screen_changed(self, new_screen: QScreen | None) -> None:
        """Adapt geometry when window moves to a monitor with different dimensions or scale."""
        if not new_screen:
            return
        try:
            self._update_minimum_window_size(new_screen)
            clamp_window(self, new_screen)
            if hasattr(self, "_controls_bar") and hasattr(self._controls_bar, "update_adaptive_sizing"):
                self._controls_bar.update_adaptive_sizing()
            if hasattr(self, "_serial_panel") and hasattr(self._serial_panel, "update_adaptive_sizing"):
                self._serial_panel.update_adaptive_sizing()
            self._apply_responsive_layout(self.width())
            if hasattr(self, "_ai_panel") and self._ai_panel:
                QTimer.singleShot(100, self._ai_panel._resize_embedded_ai)
        except Exception:
            pass

    # ─────────────────────────────────────────────────────────────────────────
    # UI construction
    # ─────────────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        from main.qt.toolbar import PrimaryToolbar, ControlsBar
        from main.qt.editor_panel import MonacoEditorPanel
        from main.qt.console_panel import ConsolePanelContainer
        from main.qt.serial_panel import SerialPanel
        from main.qt.compat_panel import CompatPanel
        from main.qt.notif_panel import NotifPanel
        if sys.platform != "win32":
            from main.qt.posix_terminal_panel import PosixTerminalPanel as TerminalPanel
        else:
            from main.qt.terminal_panel import TerminalPanel
        from main.qt.glass import WorkspaceTabBar
        from main.qt.theme import build_stylesheet, register_fonts
        from main.core.config import get_theme_mode
        from main.core.theme import Theme

        # Apply global stylesheet for active theme
        active_theme = get_theme_mode()
        Theme.apply_theme(active_theme)
        register_fonts()
        app = QApplication.instance()
        if app and app.property("mcuAppliedTheme") != active_theme:
            app_font = QFont("Montserrat", 10)
            app_font.setStyleHint(QFont.StyleHint.SansSerif)
            app.setFont(app_font)
            app.setStyleSheet(build_stylesheet(active_theme))
            app.setProperty("mcuAppliedTheme", active_theme)

        # ── Primary Toolbar ──────────────────────────────────────────────────
        self._primary_toolbar = PrimaryToolbar(self._backend, self)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self._primary_toolbar)

        # ── Controls Bar ─────────────────────────────────────────────────────
        self._controls_bar = ControlsBar(self._backend, self)
        # The native toolbar owns the controls; no temporary top-level container.
        self.addToolBarBreak(Qt.ToolBarArea.TopToolBarArea)
        # pyrefly: ignore [missing-import]
        from PySide6.QtWidgets import QToolBar
        controls_toolbar = QToolBar("Controls", self)
        controls_toolbar.setObjectName("controls-toolbar")
        controls_toolbar.setMovable(False)
        controls_toolbar.setFloatable(False)
        controls_toolbar.addWidget(self._controls_bar)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, controls_toolbar)
        self._controls_toolbar = controls_toolbar

        # The board selector, Upload and the other actions are always shown:
        # neither toolbar can be hidden, moved or torn off.
        self._pin_toolbars()
        # Flavour: the selected board's Arduino IDE options for this sketch.
        self._setup_flavour_menu()

        # ── Central widget ────────────────────────────────────────────────────
        central = PaneContainer()
        self.setCentralWidget(central)
        central_layout = QVBoxLayout(central)
        # Gutters that let the scene show between the panes.
        central_layout.setContentsMargins(6, 2, 6, 2)
        self._central_layout = central_layout
        central_layout.setSpacing(0)

        # ── Horizontal splitter: main area | AI side panel ────────────────────
        from main.core.config import _load_raw_config
        from src.modules.runtime_resources import performance_profile
        constrained = performance_profile().constrained
        try:
            _cfg = _load_raw_config()
            g_accel = _cfg.get("shared", {}).get("graphics_acceleration", "OFF" if constrained else "ON") == "ON"
        except Exception:
            g_accel = not constrained

        self._h_splitter = QSplitter(Qt.Orientation.Horizontal)
        self._h_splitter.setHandleWidth(8)
        self._h_splitter.setChildrenCollapsible(False)
        self._h_splitter.setOpaqueResize(g_accel)
        central_layout.addWidget(self._h_splitter, stretch=1)

        # ── Main vertical splitter: Editor | Bottom tabs ──────────────────────
        self._v_splitter = QSplitter(Qt.Orientation.Vertical)
        # Tool size hints change on first reveal. Column sizing belongs to the
        # user's splitter position and these explicit, compact minima.
        self._v_splitter.setMinimumWidth(180)
        self._v_splitter.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._v_splitter.setHandleWidth(8)
        self._v_splitter.setChildrenCollapsible(False)
        self._v_splitter.setOpaqueResize(g_accel)
        self._h_splitter.addWidget(self._v_splitter)

        # ── Top Editor Area (Host for Docked Editor or Detached Placeholder) ──
        # pyrefly: ignore [missing-import]
        self._editor_area = PaneStack(self)
        self._editor_area.setObjectName("editor-area-stacked")
        self._editor_area.setMinimumHeight(150)

        # Page 0: Monaco Editor Panel
        self._editor_panel = MonacoEditorPanel(self._backend, _project_root, self._editor_area)
        self._editor_panel.setObjectName("monaco-editor-panel")
        self._editor_area.addWidget(self._editor_panel)
        # The source tabs' + chip and context menu. Queued, so the page's call has returned
        # before a dialog or menu runs its own event loop.
        bridge = self._editor_panel.bridge
        bridge.new_file_requested.connect(self._request_new_project_file, Qt.ConnectionType.QueuedConnection)
        bridge.secret_keys_requested.connect(self._open_secret_keys, Qt.ConnectionType.QueuedConnection)
        bridge.file_menu_requested.connect(self._show_project_file_menu, Qt.ConnectionType.QueuedConnection)
        # The title's spinner turns until the editor shows the sketch and the board list arrives.
        self._loading_parts = {"editor", "boards"}
        bridge.project_view_ready.connect(lambda: self._loading_done("editor"))
        QTimer.singleShot(90000, self, lambda: self._loading_done(None))

        # Page 1: Detached Placeholder

        self._editor_area.setCurrentWidget(self._editor_panel)
        self._v_splitter.addWidget(self._editor_area)

        # ── Bottom tab widget ─────────────────────────────────────────────────
        self._bottom_tabs = PaneTabs()
        self._bottom_tabs.setObjectName("workspace-tabs")
        self._bottom_tabs.setTabBar(WorkspaceTabBar(self._bottom_tabs))
        self._bottom_tabs.setDocumentMode(True)
        self._bottom_tabs.tabBar().setDrawBase(False)
        self._bottom_tabs.setTabPosition(QTabWidget.TabPosition.North)
        self._bottom_tabs.setUsesScrollButtons(True)
        self._v_splitter.addWidget(self._bottom_tabs)

        # The editor takes every spare pixel. Tools get about a third of the window, enough
        # on a laptop and no more than they can use on a large monitor at low scaling.
        self._v_splitter.setStretchFactor(0, 1)
        self._v_splitter.setStretchFactor(1, 0)
        tools_height = max(170, min(420, round(self.height() * .3)))
        self._v_splitter.setSizes([max(1, self.height() - tools_height), tools_height])

        # ── Build Console tab ─────────────────────────────────────────────────
        self._console_container = ConsolePanelContainer(backend=self._backend)
        self._console_panel = self._console_container.console
        self._bottom_tabs.addTab(self._console_container, "Build Console")
        self._primary_toolbar.action_status.connect(self._console_container.show_action_status)
        self._console_container.show_action_status(self._primary_toolbar._action_status())

        # ── Serial Monitor tab (placed beside Build Console) ──────────────────
        self._serial_panel = SerialPanel(self._backend)
        # The mark beside the Serial port caption replaces the monitor's status label, its click too.
        self._controls_bar.port_status.clicked.connect(self._serial_panel._on_status_clicked)
        self._bottom_tabs.addTab(self._serial_panel, "Serial Monitor")

        # ── Compatible Devices tab ────────────────────────────────────────────
        self._compat_panel = CompatPanel()
        self._bottom_tabs.addTab(self._compat_panel, "Compatible Devices")

        # ── Notifications tab ─────────────────────────────────────────────────
        self._notif_panel = NotifPanel(self._backend)
        self._bottom_tabs.addTab(self._notif_panel, "Notifications")

        # ── Terminal tab ──────────────────────────────────────────────────────
        self._terminal_panel = TerminalPanel(self._backend, self)
        self._bottom_tabs.addTab(self._terminal_panel, "Terminal")

        from main.qt.ai_changes_panel import AIChangesPanel
        self._ai_changes_panel = AIChangesPanel(self._backend, self)
        self._bottom_tabs.addTab(self._ai_changes_panel, "AI Changes")

        # Set helpful hover tooltips across all bottom tabs
        from main.qt.theme import shortcut_tip
        self._bottom_tabs.setTabToolTip(0, "<br>".join(("Build Console", shortcut_tip("Compile", "Ctrl+R"),
                                                        shortcut_tip("Upload", "Ctrl+U"))))
        self._bottom_tabs.setTabToolTip(1, "Serial Monitor & Real-time MCU Communication")
        self._bottom_tabs.setTabToolTip(2, "Compatible Microcontroller Devices")
        self._bottom_tabs.setTabToolTip(3, "Notifications & Event Log")
        self._bottom_tabs.setTabToolTip(4, "<br>".join((
            "Integrated Bash terminal" if sys.platform != "win32" else "Integrated PowerShell / CMD terminal",
            shortcut_tip("Zoom in", "Ctrl+="), shortcut_tip("Zoom out", "Ctrl+-"), shortcut_tip("Reset zoom", "Ctrl+0"))))
        self._bottom_tabs.setTabToolTip(5, "AI file changes grouped by prompt, with timestamps and before/after previews")

        # Ensure Build Console is always the default active bottom tab on startup
        self._bottom_tabs.setCurrentIndex(0)
        self._bottom_tabs.currentChanged.connect(self._on_bottom_tab_changed)

        # Pin tab-bar cursor to Arrow — prevents IBeam bleed-through from child widgets
        # (QWebEngineView, QPlainTextEdit) propagating their text-edit cursor upward.
        self._bottom_tabs.tabBar().setCursor(Qt.CursorShape.ArrowCursor)

        def _on_v_splitter_moved(pos: int, index: int) -> None:
            if hasattr(self, "_terminal_panel") and self._terminal_panel and self._terminal_panel.isVisible():
                self._terminal_panel._resize_embedded_terminal()
                QTimer.singleShot(50, self._terminal_panel._resize_embedded_terminal)
                QTimer.singleShot(150, self._terminal_panel._resize_embedded_terminal)

        self._v_splitter.splitterMoved.connect(_on_v_splitter_moved)

        # ── Shared side panel (hidden by default) ─────────────────────────────
        if sys.platform != "win32":
            from main.qt.posix_ai_panel import PosixAIPanel as AIPanel
        else:
            from main.qt.ai_panel import AIPanel
        self._ai_panel = AIPanel(self._backend, self)
        self._ai_panel.setMinimumWidth(120)
        self._ai_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        from main.qt.sketch_tools.panel import WorkspaceTools
        self._workspace_tools = WorkspaceTools(self._ai_panel, self._backend, self._editor_panel, self)
        self._workspace_tools.setMinimumHeight(_STACKED_ASSISTANT_MINIMUM)
        self._workspace_tools.hide()
        self._serial_panel._output.link_activated.connect(self._route_serial_link)
        self._serial_panel._output.device_seen.connect(self._workspace_tools.device_seen)
        self._workspace_tools.reveal_requested.connect(self._reveal_workbench)
        self._h_splitter.addWidget(self._workspace_tools)
        self._h_splitter.setStretchFactor(0, 3)
        self._h_splitter.setStretchFactor(1, 1)
        self._h_splitter.splitterMoved.connect(self._on_h_splitter_moved)

        # ── Status bar ────────────────────────────────────────────────────────
        self._build_status_bar()
        from main.qt.package_progress import PackageProgressCard
        self._package_card = PackageProgressCard(self)
        self._package_card.details_requested.connect(self._show_package_details)

        # ── Keyboard shortcuts ────────────────────────────────────────────────
        self._setup_shortcuts()

        # ── Connect Global Signals ───────────────────────────────────────────
        from main.qt.signals import signals
        if hasattr(signals, "compat_confirm_requested"):
            signals.compat_confirm_requested.connect(self._on_compat_confirm_requested)
        if hasattr(signals, "ota_password_requested"):
            signals.ota_password_requested.connect(self._on_ota_password_requested)
        if hasattr(signals, "serial_access_needed"):
            signals.serial_access_needed.connect(self._on_serial_access_needed)

    def _show_package_details(self):
        self._bottom_tabs.setCurrentWidget(self._notif_panel)
        job = self._package_card.current_job()
        if job.get("details", {}).get("coverage_report"):
            from main.qt.package_coverage import open_package_coverage
            open_package_coverage(self, job["job_id"])

    def _on_compat_confirm_requested(self, payload: dict) -> None:
        title = payload.get("title", "Compatibility Warning")
        message = payload.get("message", "")
        callback = payload.get("callback")
        ret = QMessageBox.question(
            self,
            title,
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if callable(callback):
            callback(ret == QMessageBox.StandardButton.Yes)

    def _on_serial_access_needed(self, payload: dict) -> None:
        """Offer to add this Linux account to the group that owns the board's serial port."""
        from src.modules.platform_runtime import serial_access_command
        port, group = payload.get("port", ""), payload.get("group", "")
        command = serial_access_command(group)
        manual = f"sudo usermod -aG {group} $USER"
        if command is None:
            QMessageBox.information(
                self, "USB access needed",
                f"MCU Flasher cannot open {port} because your account is not in the {group} group.\n\n"
                f"Run this in a terminal, then close MCU Flasher and open it again:\n{manual}")
            return
        answer = QMessageBox.question(
            self, "Allow USB access?",
            f"MCU Flasher cannot open {port} because your account is not in the {group} group, "
            "which owns the boards' serial ports.\n\nAdd your account to it now? Your system asks for "
            "your password. Afterwards MCU Flasher reopens once so uploads and the serial monitor "
            "can open the port.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes)
        if answer != QMessageBox.StandardButton.Yes:
            return
        from PySide6.QtCore import QProcess
        process = QProcess(self)
        self._serial_access_process = process

        def finished(code, _status=None):
            self._serial_access_process = None
            process.deleteLater()
            from src.modules.platform_runtime import serial_access_group
            if code == 0 and not serial_access_group(port):
                # This window started without the group; reopened, it starts inside it.
                again = QMessageBox.question(
                    self, "USB access added",
                    f"Your account is now in the {group} group. Reopen MCU Flasher now so uploads and the "
                    "serial monitor can open the board's port? Your sketch is saved first.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes)
                if again == QMessageBox.StandardButton.Yes:
                    self._restart_through_bootstrap(repair=False)
            else:
                QMessageBox.warning(
                    self, "USB access not added",
                    f"Your account was not added to {group}. To allow it later, run this in a terminal, "
                    f"then close MCU Flasher and open it again:\n{manual}")

        process.finished.connect(finished)
        process.errorOccurred.connect(
            lambda error: finished(1) if error == QProcess.ProcessError.FailedToStart else None)
        process.start(command[0], command[1:])

    def _on_ota_password_requested(self, payload: dict) -> None:
        from PySide6.QtWidgets import QInputDialog, QLineEdit
        address = payload.get("address", "")
        name = payload.get("hostname") or address
        if payload.get("webrepl"):
            prompt = ("That password was not accepted. " if payload.get("failed") else "") + (
                f"The MicroPython board at {address} asks for its WebREPL password, the one its sketch passes to "
                "webrepl.start(password=...). MCU Flasher keeps it in this computer's credential store.")
            title = "WebREPL password"
        else:
            prompt = ("That password was not accepted. " if payload.get("failed") else "") + (
                f"The board {name} ({address}) asks for its OTA password, the one its sketch sets with "
                "ArduinoOTA.setPassword(). MCU Flasher keeps it in this computer's credential store.")
            title = "OTA password"
        password, accepted = QInputDialog.getText(self, title, prompt, QLineEdit.EchoMode.Password)
        callback = payload.get("callback")
        if callable(callback):
            callback(password if accepted and password else None)

    def _on_bottom_tab_changed(self, index: int) -> None:
        widget = self._bottom_tabs.widget(index)
        if hasattr(self, "_terminal_panel") and self._terminal_panel:
            if widget is self._terminal_panel:
                self._terminal_panel._on_tab_revealed()
            else:
                self._terminal_panel._on_tab_hidden()
        # Switching tools moves nothing outside the tool pane: no pane budget,
        # toolbar or editor layout depends on which tab is showing.
        if widget is getattr(self, "_ai_changes_panel", None):
            # Hidden history changes are deferred to its reveal; nothing else
            # rebuilds the tree or its two previews on a tab switch.
            self._ai_changes_panel.refresh_if_stale()

    def _apply_theme_to_panels(self, theme_name: str) -> None:
        """Panels start with fixed inks, so they need this at startup as well as on a change."""
        if hasattr(self, "_primary_toolbar") and self._primary_toolbar:
            self._primary_toolbar.apply_theme(theme_name)
        if hasattr(self, "_controls_bar") and self._controls_bar:
            self._controls_bar.apply_theme(theme_name)
        if hasattr(self, "_terminal_panel") and self._terminal_panel:
            self._terminal_panel.apply_theme(theme_name)
        if hasattr(self, "_ai_panel") and hasattr(self._ai_panel, "apply_theme"):
            self._ai_panel.apply_theme(theme_name)
        if hasattr(self, "_workspace_tools"):
            self._workspace_tools.apply_theme(theme_name)
        if hasattr(self, "_console_container") and hasattr(self._console_container, "apply_theme"):
            self._console_container.apply_theme(theme_name)
        if hasattr(self, "_serial_panel") and hasattr(self._serial_panel, "apply_theme"):
            self._serial_panel.apply_theme(theme_name)
        if hasattr(self, "_compat_panel") and hasattr(self._compat_panel, "apply_theme"):
            self._compat_panel.apply_theme(theme_name)
        if hasattr(self, "_notif_panel") and hasattr(self._notif_panel, "apply_theme"):
            self._notif_panel.apply_theme(theme_name)
        if hasattr(self, "_ai_changes_panel"):
            self._ai_changes_panel.apply_theme(theme_name)

    def _on_theme_changed(self, theme_name: str) -> None:
        focused = QApplication.focusWidget()
        preserve_focus = bool(focused and self._pointer_guard.owns(focused))
        from main.core.theme import Theme
        from main.qt.theme import build_stylesheet
        Theme.apply_theme(theme_name)
        if hasattr(self, "_package_card"):
            self._package_card.apply_theme(theme_name)
        invalidate_scene(self)
        self._update_tab_titles_responsive()
        app = QApplication.instance()
        if app:
            # Every open workspace hears this signal; the first one restyles the
            # application and the others find the same sheet already applied.
            sheet = build_stylesheet(theme_name)
            if app.styleSheet() != sheet:
                app.setStyleSheet(sheet)
            app.setProperty("mcuAppliedTheme", Theme.active_theme)
        if getattr(self, "_notification_type", None):
            self._apply_notification_color(self._notification_type)
        self._apply_telemetry_color(theme_name)
        from main.qt.icons import ActionButton
        for button in self.findChildren(ActionButton):
            button.refresh_icon()
        if hasattr(self, "_editor_panel") and self._editor_panel:
            self._editor_panel.set_theme(theme_name)
        self._apply_theme_to_panels(theme_name)
        self._apply_responsive_layout(self.width())
        self._layout_timer.start()
        if preserve_focus and focused.isVisible() and focused.isEnabled():
            focused.setFocus(Qt.FocusReason.OtherFocusReason)

    def _pin_toolbars(self) -> None:
        """Keep both top toolbars on screen: no hide toggle, no move, no floating copy."""
        for toolbar in (self._primary_toolbar, self._controls_toolbar):
            toolbar.setMovable(False)
            toolbar.setFloatable(False)
            toggle = toolbar.toggleViewAction()
            toggle.setEnabled(False)
            toggle.setVisible(False)
            toolbar.setVisible(True)

    def createPopupMenu(self):
        """Qt's toolbar menu would offer to hide a toolbar; the toolbars always stay."""
        return None

    def _setup_flavour_menu(self) -> None:
        """Flavour, Arduino IDE's Tools options for the selected board, kept with this sketch."""
        menu_bar = self._menu_bar = QMenuBar(self.title_bar)
        menu_bar.setNativeMenuBar(False)
        menu_bar.setObjectName("workspace-menu-bar")

        from main.qt.combo_popup import GlassMenu
        self._flavour_menu = GlassMenu("&Flavour", menu_bar)
        self._flavour_menu.setObjectName("flavour-menu")
        self._flavour_menu.setToolTipsVisible(True)
        menu_bar.addMenu(self._flavour_menu)
        # Built when it opens: the board, the sketch and their options are read then.
        self._flavour_menu.aboutToShow.connect(self._populate_flavour_menu)
        self.title_bar.add(menu_bar)

    def menuBar(self):
        """The menu inside the title bar; Qt's own would put a new, empty one in the bar's place."""
        return self._menu_bar

    def _populate_flavour_menu(self) -> None:
        from PySide6.QtGui import QActionGroup, QFont
        menu = self._flavour_menu
        menu.clear()
        try:
            state = self._backend.flavour_state() if self._backend else {}
        except Exception as error:
            state = {"available": False, "reason": f"This board's options could not be read: {error}", "menus": []}
        header = menu.addAction(state.get("board") or "No board selected")
        bold = QFont(header.font())
        bold.setBold(True)
        header.setFont(bold)
        header.setEnabled(False)
        if not state.get("available"):
            note = menu.addAction(state.get("reason") or "Select a board in Controls to see its options.")
            note.setEnabled(False)
            return
        menu.addSeparator()
        locked = bool(state.get("locked"))
        for row in state["menus"]:
            labels = {option["id"]: option["label"] for option in row["options"]}
            current = labels.get(row["selected"], row["selected"])
            submenu = menu.addMenu(f'{row["title"]}: "{current}"')
            submenu.setToolTipsVisible(True)
            changed = row["selected"] != row["default"]
            if changed:
                submenu.menuAction().setFont(bold)
                submenu.menuAction().setToolTip(f'Changed for this sketch. Default: {labels.get(row["default"], "")}')
            group = QActionGroup(submenu)
            group.setExclusive(True)
            for option in row["options"]:
                default = option["id"] == row["default"]
                action = submenu.addAction(option["label"] + ("  (default)" if default else ""))
                action.setCheckable(True)
                action.setChecked(option["id"] == row["selected"])
                action.setActionGroup(group)
                action.setEnabled(option["supported"] and not locked)
                if not option["supported"]:
                    action.setToolTip("Arduino IDE only: MCU Flasher's PlatformIO build has no equivalent.")
                action.triggered.connect(
                    lambda _checked=False, menu_id=row["id"], option_id=option["id"], title=row["title"],
                    label=option["label"]: self._choose_flavour(menu_id, option_id, title, label))
        menu.addSeparator()
        restore = menu.addAction("Restore to default")
        restore.setStatusTip("Put every option of this board back to its default for this sketch")
        restore.setEnabled(bool(state.get("changed")) and not locked)
        restore.triggered.connect(self._restore_flavour)
        if locked:
            note = menu.addAction("Locked while compiling or uploading")
            note.setEnabled(False)

    def _choose_flavour(self, menu_id: str, option_id: str, title: str, label: str) -> None:
        if not self._backend:
            return
        from main.core.board_flavour import UPLOAD_SPEED_MENU
        if menu_id == UPLOAD_SPEED_MENU:
            # The same speed as Controls, through Controls, so it asks about an uncommon speed.
            self._controls_bar.upload_speed_combo.setCurrentText(option_id)
            return
        try:
            self._backend.set_flavour(menu_id, option_id)
        except Exception as error:
            self._set_status_text(str(error), "warning")
            return
        self._set_status_text(f"{title}: {label}. Kept with this sketch; the next Compile uses it.", "success")

    def _restore_flavour(self) -> None:
        if not self._backend:
            return
        try:
            self._backend.restore_flavour()
        except Exception as error:
            self._set_status_text(str(error), "warning")
            return
        self._show_restored_flavour()
        self._set_status_text("Board options are back to their defaults for this sketch.", "success")

    def _show_restored_flavour(self) -> None:
        """Controls follow a restored Flavour (its upload speed is the board's default again)."""
        board = self._backend.current_board or "" if self._backend else ""
        if board:
            self._controls_bar._update_hardware_defaults_for_board(board, update_monitor=False)

    def _build_status_bar(self) -> None:
        sb = QStatusBar()
        sb.setSizeGripEnabled(False)
        self.setStatusBar(sb)
        sb.setFixedHeight(26)

        self._status_label = QLabel("Ready")
        self._status_label.setWordWrap(False)
        self._status_label.setFixedHeight(18)
        sb.addWidget(self._status_label, stretch=1)
        self._notification_type = None
        self._status_base_text = "Ready"
        self._notification_timer = QTimer(self)
        self._notification_timer.setSingleShot(True)
        self._notification_timer.setInterval(5000)
        self._notification_timer.timeout.connect(self._clear_notification_status)
        self._temporary_status_timer = QTimer(self)
        self._temporary_status_timer.setSingleShot(True)
        self._temporary_status_timer.timeout.connect(self._finish_temporary_action)

        self._progress_bar = QProgressBar()
        self._progress_bar.setFixedWidth(180)
        self._progress_bar.setMaximumHeight(12)
        self._progress_bar.setRange(0, 0)
        self._progress_bar.setTextVisible(False)
        self._progress_bar.setVisible(False)
        sb.addPermanentWidget(self._progress_bar)

        self._lbl_telemetry = QLabel("CPU: --  RAM: -- GB free")
        from main.core.theme import Theme
        self._apply_telemetry_color(Theme.active_theme)
        sb.addPermanentWidget(self._lbl_telemetry)

    def _apply_telemetry_color(self, theme_name: str) -> None:
        from main.qt.log_colors import themed_log_colors
        color = themed_log_colors(theme_name)["dim"]
        self._lbl_telemetry.setStyleSheet(f"color: {color}; font-size: 11px; margin-right: 8px;")

    def _set_status_text(self, text: str, notification_type: str | None = None) -> None:
        """Replace status text and invalidate older transient callbacks."""
        self._notification_timer.stop()
        self._temporary_status_timer.stop()
        self._notification_type = notification_type
        if notification_type:
            self._apply_notification_color(notification_type)
        else:
            self._status_base_text = text
            self._status_label.setStyleSheet("")
        from src.modules.svg_icons import action_name, status_name
        self._status_label.set_icon(status_name(notification_type) if notification_type else action_name(text))
        self._status_label.setText(text)

    def _setup_shortcuts(self) -> None:
        # Window shortcuts follow the existing action row into the detached
        # editor while their callbacks retain this workspace's save/busy policy.
        self._workspace_shortcuts = [
            QShortcut(QKeySequence("Ctrl+R"), self, activated=self._shortcut_compile),
            QShortcut(QKeySequence("Ctrl+U"), self, activated=self._shortcut_upload),
            QShortcut(QKeySequence("Ctrl+S"), self, activated=self._shortcut_save),
            QShortcut(QKeySequence("Ctrl+Shift+S"), self, activated=self._shortcut_save_all),
        ]
        self._find_all_shortcut = QShortcut(QKeySequence("Ctrl+Shift+F"), self,
                                          activated=self._editor_panel.show_project_search)
        self._project_shortcut = QShortcut(QKeySequence("Ctrl+O"), self,
                                         activated=self._shortcut_open_project)
        self._workspace_shortcuts.extend((self._find_all_shortcut, self._project_shortcut))
        if sys.platform != "win32":
            # Native coding CLIs own these keys while their Qt view is focused,
            # just as Windows' embedded foreign assistant receives them.
            self._native_cli_shortcuts = self.findChildren(QShortcut)
            QApplication.instance().focusChanged.connect(self._update_native_cli_shortcuts)

    def _set_action_shortcut_host(self, host) -> None:
        # Use the host window rather than the toolbar as parent: hiding the
        # action row must not disable saving or the other keyboard actions.
        for shortcut in self._workspace_shortcuts:
            shortcut.setParent(host)

    def _update_native_cli_shortcuts(self, *_args):
        focused = any(getattr(panel, "has_input_focus", lambda: False)()
                      for panel in (self._ai_panel, self._terminal_panel))
        for shortcut in self._native_cli_shortcuts:
            shortcut.setEnabled(not focused)

    # ─────────────────────────────────────────────────────────────────────────
    # Signal connections
    # ─────────────────────────────────────────────────────────────────────────

    def _connect_signals(self) -> None:
        """Wire all Qt signal bus connections for this window and child panels."""
        # Connect status bar
        sig_bus.operation_phase.connect(self._on_operation_phase)
        sig_bus.console_progress.connect(self._on_console_progress)
        sig_bus.telemetry.connect(self._on_telemetry)
        sig_bus.notification.connect(self._on_notification)
        sig_bus.package_progress.connect(self._package_card.update_job)
        sig_bus.project_updated.connect(self._on_project_updated)
        sig_bus.cloud_project_updated.connect(self._on_cloud_project_updated)
        sig_bus.window_closable.connect(self._set_window_closable)
        sig_bus.board_catalog_updated.connect(self._on_catalog_updated)

        # Connect child panels
        # The workspace owns one theme propagation pass. Standalone panels may
        # still subscribe directly when they are not hosted in this window.
        self._console_container.connect_signals(sig_bus, connect_theme=False)
        self._serial_panel.connect_signals(sig_bus, connect_theme=False)
        # The sketch's AI may read both monitors (sketch_guidance): they follow the screen into its build cache.
        from main.qt.monitor_logs import MonitorLogs
        self._monitor_logs = MonitorLogs(self._backend, self)
        self._monitor_logs.connect_signals(sig_bus)
        # ...and press Clean, Compile and Upload with `mcu-flasher`, so the user watches what it builds.
        from main.qt.ai_buttons import AIButtons
        self._ai_buttons = AIButtons(
            self._backend, self._primary_toolbar, self._monitor_logs, sig_bus, self,
            upload_speed=lambda speed: self._controls_bar.upload_speed_combo.setCurrentText(speed),
            flavour_restored=self._show_restored_flavour)  # ...and set the Flavour as its menu does.
        self._notif_panel.connect_signals(sig_bus, connect_theme=False)
        self._compat_panel.connect_signals(sig_bus, connect_theme=False)
        self._terminal_panel.connect_signals(sig_bus, connect_theme=False)
        self._editor_panel.connect_signals(sig_bus, connect_theme=False)
        self._primary_toolbar.connect_signals(sig_bus, connect_theme=False)
        self._controls_bar.connect_signals(sig_bus, connect_theme=False)
        sig_bus.project_updated.connect(self._workspace_tools.project_changed)
        sig_bus.board_selected.connect(self._workspace_tools.refresh_board)
        sig_bus.port_selected.connect(self._workspace_tools.port_changed)
        sig_bus.project_files_updated.connect(self._workspace_tools.invalidate_source)
        sig_bus.ai_review_requested.connect(self._workspace_tools.invalidate_source)
        sig_bus.ai_edits_reverted.connect(self._workspace_tools.invalidate_source)
        sig_bus.cloud_project_updated.connect(self._workspace_tools.invalidate_source)

        # Toolbar action signals
        sig_bus.file_reload_requested.connect(self._shortcut_reload_file)
        sig_bus.modify_files_requested.connect(self._open_modify_files_dialog)

        # Settings and theme signals
        sig_bus.theme_changed.connect(self._on_theme_changed)
        sig_bus.font_size_changed.connect(self._on_content_font_changed)
        sig_bus.font_size_changed.connect(self._ai_changes_panel.set_font_size)
        if hasattr(sig_bus, "graphics_accel_changed"):
            sig_bus.graphics_accel_changed.connect(self._on_graphics_accel_changed)

    @Slot(int)
    def _on_content_font_changed(self, _size: int) -> None:
        self._layout_timer.start()

    @Slot(dict)
    def _loading_done(self, part) -> None:
        """One part of the first load finished (None: stop waiting); the last stops the spinner."""
        parts = getattr(self, "_loading_parts", set())
        if part is None:
            parts.clear()
        parts.discard(part)
        if not parts and getattr(self, "_primary_toolbar", None) is not None:
            self._primary_toolbar.set_loading(False)

    def _on_catalog_updated(self, data):
        # Incremental previews belong to the picker, never to target controls.
        if data.get("partial"):
            return
        self._loading_done("boards")
        if "error" in data:
            self._set_status_text(f"Board catalog unavailable: {data['error']}")
            return
        self._pending_catalog = data
        self._apply_pending_catalog()

    def _apply_pending_catalog(self):
        # Keep only the latest authoritative result during an operation. Its
        # completion signal applies it; no per-result recursive polling timers.
        if not self._pending_catalog or (self._backend and self._backend.is_busy):
            return
        data, self._pending_catalog = self._pending_catalog, None
        from main.core.board_catalog import SUPPORTED_BOARDS
        SUPPORTED_BOARDS.replace(data.get("boards", {}))
        if self._backend and hasattr(self._backend, "adopt_catalog_labels"):
            self._backend.adopt_catalog_labels()
        self._workspace_tools.refresh_board()
        self._primary_toolbar._update_action_button_states()
        if self._backend and self._backend.current_board:
            self._controls_bar._update_hardware_defaults_for_board(self._backend.current_board, update_monitor=False)
        if data.get("warning"):
            self._set_status_text("Showing locally prepared boards. Use Boards & Libraries Manager for new packs.")
            self._status_label.setToolTip(data["warning"])

    @Slot(bool)
    def _on_graphics_accel_changed(self, enabled: bool) -> None:
        """Update live splitter resize behavior dynamically."""
        if hasattr(self, "_h_splitter") and self._h_splitter:
            self._h_splitter.setOpaqueResize(enabled)
        if hasattr(self, "_v_splitter") and self._v_splitter:
            self._v_splitter.setOpaqueResize(enabled)

    # ─────────────────────────────────────────────────────────────────────────
    # Slots
    # ─────────────────────────────────────────────────────────────────────────

    @Slot(bool)
    def _set_window_closable(self, closable: bool) -> None:
        """Grey out (or restore) the window's native [X] close button and
        Alt+F4 at the OS level on Windows. Matches LATEST-WORKING-MCU- FLASHER."""
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            if not hwnd:
                return
            import ctypes
            from ctypes import wintypes
            MF_BYCOMMAND = 0x00000000
            MF_GRAYED    = 0x00000001
            MF_ENABLED   = 0x00000000
            SC_CLOSE     = 0xF060
            user32 = ctypes.windll.user32
            hmenu = user32.GetSystemMenu(wintypes.HWND(hwnd), False)
            if hmenu:
                flag = MF_ENABLED if closable else MF_GRAYED
                user32.EnableMenuItem(hmenu, SC_CLOSE, MF_BYCOMMAND | flag)
        except Exception:
            pass

    @Slot(dict)
    def _on_operation_phase(self, payload: dict) -> None:
        if hasattr(self, "_controls_bar") and self._controls_bar:
            self._controls_bar.on_operation_phase(payload)
        is_busy: bool = payload.get("is_busy", False)
        phase: str    = payload.get("phase", "idle")
        op: str       = payload.get("op", "")
        if is_busy:
            if hasattr(self, "_project_shortcut"):
                self._project_shortcut.setEnabled(False)
            self._operation_generation += 1
            self._active_operation = op or phase
            phase_map = {
                "compile": "Compiling",
                "upload": "Uploading",
                "flash": "Flashing Firmware",
                "flashing": "Flashing Firmware",
                "clean": "Cleaning Cache",
                "reset": "Resetting Board",
                "hard_reset": "Hard Resetting",
                "soft_reset": "Soft Resetting",
                "toolchain": "Preparing Toolchain",
                "save": "Saving",
                "save_all": "Saving All",
                "reload": "Reloading",
            }
            effective_key = (op or phase).lower()
            display_phase = phase_map.get(effective_key, phase_map.get(phase.lower(), phase.replace("_", " ").title()))
            self._set_status_text(f"{display_phase}…")
            self._progress_bar.setRange(0, 0)
            self._progress_bar.setTextVisible(False)
            self._progress_bar.setVisible(True)

            is_reset = (
                phase in ("reset", "resetting", "hard_reset", "soft_reset")
                or op in ("reset", "hard_reset", "soft_reset")
            )
            is_compile_phase = (
                phase in ("compile", "compiling")
                or (op == "compile" and phase not in ("flash", "flashing", "upload"))
            )
            is_upload_or_flash = (
                (phase in ("flash", "flashing", "upload") or (op in ("upload", "flash") and phase != "compile"))
                and not is_compile_phase
            )

            # Switch to Build Console when a build/upload or reset starts
            if is_compile_phase or is_upload_or_flash or is_reset:
                if not self._monitors_pane_visible:
                    self.toggle_monitors_pane()
                if not getattr(self, "_active_operation_started", False) or is_upload_or_flash or is_reset:
                    self._bottom_tabs.setCurrentWidget(self._console_container)
                    self._active_operation_started = True

            # Phase-aware Serial Monitor tab accessibility:
            # During compile or compile-phase, the Serial Monitor tab MUST remain active and accessible.
            # It should ONLY be disabled during actual uploading/flashing write operations or hardware resets.
            serial_idx = self._bottom_tabs.indexOf(self._serial_panel)
            if is_upload_or_flash or is_reset:
                if self._bottom_tabs.currentWidget() == self._serial_panel:
                    self._bottom_tabs.setCurrentWidget(self._console_container)
                if serial_idx >= 0:
                    self._bottom_tabs.setTabEnabled(serial_idx, False)
                if hasattr(self, "_serial_panel") and self._serial_panel:
                    self._serial_panel.setEnabled(False)
            elif is_compile_phase:
                if serial_idx >= 0:
                    self._bottom_tabs.setTabEnabled(serial_idx, True)
                if hasattr(self, "_serial_panel") and self._serial_panel:
                    self._serial_panel.setEnabled(True)
        else:
            if hasattr(self, "_project_shortcut"):
                self._project_shortcut.setEnabled(True)
            self._apply_pending_catalog()
            self._set_status_text("Ready")
            self._progress_bar.setVisible(False)
            self._progress_bar.setRange(0, 0)
            self._active_operation_started = False

            # Re-enable Serial Monitor tab and panel
            serial_idx = self._bottom_tabs.indexOf(self._serial_panel)
            if serial_idx >= 0:
                self._bottom_tabs.setTabEnabled(serial_idx, True)
            if hasattr(self, "_serial_panel") and self._serial_panel:
                self._serial_panel.setEnabled(True)

            # If an upload, flash, or hard/soft reset just finished, switch focused tab to Serial Monitor after a 500ms delay
            prev_op = getattr(self, "_active_operation", None) or payload.get("op")
            # Only a reported success counts: a build that fails inside Upload ends without one.
            is_success = payload.get("success") is True
            self._active_operation = None
            generation = self._operation_generation
            target = self._post_upload_target()
            if (prev_op in ("upload", "flash", "hard_reset", "soft_reset", "reset") and is_success
                    and self._console_container.header.cb_serial_on_success.isChecked()):
                QTimer.singleShot(500, self, lambda: self._finish_upload_ui(generation, target))

    def _post_upload_target(self):
        if not self._backend:
            return None
        return (self._backend.current_board, self._backend.current_port,
                str(self._backend.sketch_dir_path))

    def _finish_upload_ui(self, generation, target):
        # A previous successful upload must not refocus or reset a new target,
        # even if a second operation has already started AND finished meanwhile.
        if (generation != self._operation_generation or target != self._post_upload_target()
                or self._active_operation is not None
                or (self._backend and self._backend.is_busy)):
            return
        # Restart is complete before the worker publishes success. Delayed UI
        # callbacks only focus the view; they never drive hardware.
        self._focus_serial_monitor()

    def _focus_serial_monitor(self) -> None:
        """Switch bottom tab to Serial Monitor and set focus (e.g. after upload completes)."""
        if getattr(self, "_active_operation", None) is not None:
            return
        if not self._monitors_pane_visible:
            self.toggle_monitors_pane()
        self._bottom_tabs.setCurrentWidget(self._serial_panel)
        if hasattr(self._serial_panel, "setFocus"):
            self._serial_panel.setFocus()

    @Slot(dict)
    def _on_console_progress(self, payload: dict) -> None:
        action = payload.get("action", "")
        if action.lower() in ("failed", "error", "cancelled"):
            self._set_status_text(action)
            self._progress_bar.setVisible(False)
            return
        if action.lower() in ("completed", "ready", "idle", "done", "success"):
            if not getattr(self, "_active_operation", None) or getattr(self, "_active_operation", None) in ("clean", "reset", "soft_reset", "hard_reset"):
                self._set_status_text("Ready")
                self._progress_bar.setVisible(False)
                self._progress_bar.setRange(0, 0)
            return

        # Keep smooth circulation loading without displaying percentages
        self._progress_bar.setRange(0, 0)
        self._progress_bar.setTextVisible(False)
        self._progress_bar.setVisible(True)
        if action:
            low = action.lower()
            if low in ("flashing", "uploading"):
                display_action = "Uploading"
            elif low in ("compiling", "building"):
                display_action = "Compiling"
            elif low in ("cleaning", "cleaning build cache"):
                display_action = "Cleaning Cache"
            else:
                display_action = action

            if not (display_action.endswith("…") or display_action.endswith("...")):
                display_action = f"{display_action}…"
            self._set_status_text(display_action)

    def _trigger_temporary_action(self, action_name: str, duration_ms: int = 700) -> None:
        """Display an indeterminate circulation loading indicator for quick UI actions (e.g. Save, Reload)."""
        if getattr(self, "_active_operation", None):
            return

        display_text = action_name.strip()
        if not (display_text.endswith("…") or display_text.endswith("...")):
            display_text = f"{display_text}…"

        self._set_status_text(display_text)
        self._status_base_text = "Ready"
        self._progress_bar.setRange(0, 0)
        self._progress_bar.setTextVisible(False)
        self._progress_bar.setVisible(True)

        self._temporary_status_timer.start(duration_ms)

    def _finish_temporary_action(self) -> None:
        if self._active_operation is None:
            self._progress_bar.setVisible(False)
            self._progress_bar.setRange(0, 0)
            self._set_status_text("Ready")

    @Slot(dict)
    def _on_telemetry(self, payload: dict) -> None:
        cpu = payload.get("cpu_percent", 0)
        ram = payload.get("ram_free_gb", 0)
        self._lbl_telemetry.setText(f"CPU: {cpu:.0f}%  RAM: {ram:.1f} GB free")

    @Slot(dict)
    def _on_notification(self, payload: dict) -> None:
        title = payload.get("title", "")
        msg   = payload.get("message", "")
        ntype = payload.get("type") or "info"

        # Guard against multi-line text expanding status bar
        if "\n" in msg:
            first_line = msg.split("\n", 1)[0].strip()
            display_text = f"{title}: {first_line}" if title and first_line and not first_line.startswith("•") else (title or first_line)
        else:
            display_text = msg or title

        self._set_status_text(display_text, ntype)
        if not self._active_operation:
            self._progress_bar.setVisible(False)
        self._notification_timer.start()

    def _apply_notification_color(self, notification_type: str) -> None:
        from main.core.theme import Theme
        from main.qt.log_colors import themed_log_colors
        tag = notification_type if notification_type in ("success", "error", "warning") else "info"
        color = themed_log_colors(Theme.active_theme)[tag]
        self._status_label.setStyleSheet(f"color: {color};")

    def _clear_notification_status(self) -> None:
        if self._notification_type is not None:
            self._set_status_text(self._status_base_text)

    @Slot(dict)
    def _on_project_updated(self, payload: dict) -> None:
        name = payload.get("name", "")
        if name:
            self._set_project_window_title(name)
        path = payload.get("path", "")
        if path and hasattr(self, "_primary_toolbar"):
            self._primary_toolbar.update_sketch_label(path)
        if payload.get("preserve_buffers"):
            return
        if hasattr(self, "_editor_panel"):
            active = payload.get("active_file", "")
            if active:
                self._editor_panel.open_file(active)
        if hasattr(self, "_ai_panel"):
            self._ai_panel.reset_for_project(path)
        if hasattr(self, "_terminal_panel"):
            self._terminal_panel.reset_for_project(path)

    def project_session_warning(self):
        shells = self._terminal_panel.running_session_names()
        agent = self._ai_panel.running_session_name()
        sessions = []
        if shells:
            names = ", ".join(shells[:6])
            if len(shells) > 6:
                names += f" and {len(shells) - 6} more"
            sessions.append(f"terminal sessions ({names})")
        if agent:
            sessions.append(f"the {agent} Assistant session")
        return f"This will end {' and '.join(sessions)}." if sessions else ""

    def retire_project_sessions(self):
        """Stop writers in the Ghost folder before taking its final source snapshot."""
        workers = self._terminal_panel.reset_for_project(str(self._backend.sketch_dir_path))
        restart, assistant_workers = self._ai_panel.retire_for_project_change()
        return restart, (*workers, *assistant_workers)

    def retiring_project_sessions(self):
        return (*self._terminal_panel.retiring_sessions(), *self._ai_panel.retiring_sessions())

    def resume_project_sessions(self, path, restart_assistant):
        self._terminal_panel.reset_for_project(path)
        self._ai_panel.resume_project(path, restart_assistant)

    def _set_project_window_title(self, name: str) -> None:
        link = getattr(self._backend, "_cloud_project_link", None)
        link = link if isinstance(link, dict) else None
        display_name = str(link.get("name") or name) if link else name
        if getattr(self._backend, "is_ghost_sketch", False) is True:
            title = ghost_sketch_title(micropython=getattr(self._backend, "is_micropython", False) is True)
            display_name = f"{title} [Unsaved]"
        self.setWindowTitle(f"MCU Flasher — {display_name}" + (" [Cloud]" if link else ""))

    @Slot(dict)
    def _on_cloud_project_updated(self, payload: dict) -> None:
        path = str(getattr(self._backend, "sketch_dir_path", "") or "")
        if payload.get("path") == path:
            self._set_project_window_title(Path(path).name)

    def _on_cloud_project_pulled(self, path: str, *, callback=None, failure_callback=None) -> None:
        if not self._backend or str(self._backend.sketch_dir_path) != str(path):
            if failure_callback:
                failure_callback()
            return
        self._backend.invalidate_cloud_source_buffers()
        self._backend.refresh_cloud_project_link()
        def applied():
            self._backend.update_skip_compile_availability()
            if callback:
                callback()
        self._editor_panel.reload_cloud_snapshot(callback=applied, failure_callback=failure_callback)

    # ─────────────────────────────────────────────────────────────────────────
    # Keyboard shortcut handlers
    # ─────────────────────────────────────────────────────────────────────────

    def _shortcut_compile(self) -> None:
        self._primary_toolbar._do_compile()

    def _shortcut_upload(self) -> None:
        self._primary_toolbar._do_upload()

    def _shortcut_save(self) -> None:
        if (getattr(self._backend, "is_ghost_sketch", False) is True
                or getattr(getattr(self, "_ghost_sketch", None), "needs_recovery", False) is True):
            self._ghost_sketch.request_save()
            return
        self._trigger_temporary_action("Saving", 700)
        self._editor_panel.trigger_save()

    def _shortcut_save_all(self) -> None:
        if (getattr(self._backend, "is_ghost_sketch", False) is True
                or getattr(getattr(self, "_ghost_sketch", None), "needs_recovery", False) is True):
            self._ghost_sketch.request_save()
            return
        self._trigger_temporary_action("Saving All", 800)
        self._editor_panel.trigger_save_all()

    def restart_for_offline_mode(self, previous_mode: bool) -> None:
        self._restart_through_bootstrap(previous_mode=previous_mode)

    def restart_for_runtime_repair(self) -> None:
        """Save the workspace and request host Bootstrap dependency repair."""
        self._restart_through_bootstrap()

    def restart_to_apply_interface_size(self) -> None:
        """Save, close and reopen this project so Qt starts at the new interface size."""
        self._restart_through_bootstrap(repair=False)

    def restart_for_esp_idf(self) -> None:
        """Save this workspace and reopen it after Bootstrap installs ESP-IDF."""
        self._restart_through_bootstrap(repair=False, install_esp_idf=True)

    def restart_for_arduino(self) -> None:
        """Save this workspace and reopen it after Bootstrap installs the Standard Arduino tools."""
        self._restart_through_bootstrap(repair=False, install_arduino=True)

    def _restart_through_bootstrap(self, previous_mode=None, repair=True, *, install_esp_idf=False,
                                   install_arduino=False) -> None:
        """Save acknowledged editor bytes before handing restart to Bootstrap.

        repair=False reopens the same project through the normal launcher; only
        this window restarts, so other project windows do not block it.
        """
        from main.core.runtime_recovery import start_workspace_restart
        from src.modules.offline_mode import transition_blocker as _transition_blocker

        def transition_blocker(backend):
            if repair:
                return _transition_blocker(backend)
            if backend is not None and (getattr(backend, "is_busy", False) or getattr(backend, "active_operation", None)):
                return "Wait for the current operation to finish before restarting."
            return ""

        def failed(message="The sketch could not be saved. The workspace remains open."):
            self.setEnabled(True)
            if previous_mode is not None:
                from main.core.config import _load_raw_config, _save_raw_config
                data = _load_raw_config(fresh=True)
                data.setdefault("shared", {})["offline_enabled"] = bool(previous_mode)
                data["shared"]["offline_preparation_pending"] = False
                if _save_raw_config(data) is False:
                    message += " The previous mode could not be restored; run Bootstrap on the next launch."
            QMessageBox.warning(self, "Restart cancelled", message)

        def saved():
            blocker = transition_blocker(self._backend)
            if blocker or self._is_busy():
                failed(blocker or "An operation started before restart. Wait for it to finish.")
                return
            mode = ("--install-esp-idf" if install_esp_idf else "--install-arduino" if install_arduino
                    else "" if repair else "--reopen")
            # A Ghost Sketch still open here was left untouched: closing discards it, so reopen nothing.
            project = ("" if getattr(self._backend, "is_ghost_sketch", False) is True
                       else getattr(self._backend, "sketch_dir_path", "") or "")
            try:
                child = start_workspace_restart(_project_root, mode=mode, project=project)
            except OSError as exc:
                failed(f"{'Bootstrap restart' if repair else 'The restart'} could not start: {exc}")
                return
            def close_after_handoff():
                if child.poll() is not None:
                    failed("The restart helper stopped before the workspace closed.")
                elif transition_blocker(self._backend) or self._is_busy():
                    child.terminate()
                    failed("An operation or another project window opened before restart.")
                else:
                    if not self.close():
                        child.terminate()
                        failed("The workspace could not close safely. Wait for the current action to finish.")
            QTimer.singleShot(250, close_after_handoff)

        blocker = transition_blocker(self._backend)
        if blocker or self._is_busy():
            failed(blocker or "Wait for the current operation to finish before restarting.")
            return
        ghost = getattr(self, "_ghost_sketch", None)
        # An untouched Ghost Sketch has nothing to keep: no save question, it is discarded on close.
        if ghost is not None and ghost.temporary and not ghost.unchanged():
            ghost.request_save(callback=saved, failure_callback=failed, leaving=True,
                               confirmed_warning=self.project_session_warning())
            return
        self.setEnabled(False)
        try:
            self._editor_panel.trigger_save_all(callback=saved, failure_callback=failed)
        except (OSError, RuntimeError) as exc:
            failed(f"The editor could not save before restart: {exc}")

    def _is_busy(self) -> bool:
        if getattr(self, "_ghost_save_in_progress", False):
            return True
        if getattr(getattr(self, "_ghost_sketch", None), "needs_recovery", False) is True:
            return True
        if self._backend and (self._backend.is_busy
                              or getattr(self._backend, "active_operation", None) is not None
                              or getattr(self._backend, "_current_op_phase", None) is not None):
            return True
        if getattr(self, "_active_operation", None) is not None:
            return True
        return False

    def _shortcut_open_project(self) -> None:
        if self._is_busy():
            return
        from main.qt.project_dialog import ProjectDialog
        dlg = ProjectDialog(self._backend, parent=self, open_in_new_window=True)
        dlg.exec()
        dlg.deleteLater()

    def _open_modify_files_dialog(self) -> None:
        """Open the Modify Project Files dialog."""
        if self._is_busy():
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(
                self,
                "Action in Progress",
                "Modifying project files is not allowed while an action is in progress.\n\n"
                "Please wait for the current action to finish or stop it first.",
            )
            return
        from main.qt.modify_dialog import ModifyFilesDialog
        dlg = ModifyFilesDialog(self._backend, parent=self)
        dlg.exec()

    # ── Source-tab file actions ──────────────────────────────────────────────

    def _file_action_parent(self):
        """Dialogs open over the editor, including when it is detached."""
        panel = getattr(self, "_editor_panel", None)
        return panel.window() if panel is not None else self

    def _refuse_file_change_while_busy(self) -> bool:
        if not self._is_busy():
            return False
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(
            self._file_action_parent(), "Action in Progress",
            "Project files cannot be added, renamed or deleted while an action is in progress.\n\n"
            "Please wait for the current action to finish or stop it first.")
        return True

    def _open_secret_keys(self) -> None:
        """Secret Keys has a window of its own; asking again brings that window forward."""
        window = getattr(self, "_secret_keys_window", None)
        if window is None:
            from main.qt.secret_keys_window import SecretKeysWindow
            window = self._secret_keys_window = SecretKeysWindow(self._backend, parent=self)
        else:
            window.show_scope(window._scope)  # The open sketch may have changed since.
        window.show()
        window.raise_()
        window.activateWindow()

    def _request_new_project_file(self) -> None:
        """The tab bar's + chip: a new file, or a Web Bundle (data/ for the board's LittleFS)."""
        if self._refuse_file_change_while_busy():
            return
        from PySide6.QtGui import QCursor
        from main.qt.combo_popup import GlassMenu
        from main.qt.icons import icon
        # A sketch that already has its Web Bundle gets no second one: the chip opens New file.
        has_bundle = bool(getattr(self._backend, "has_web_bundle", lambda: False)())
        if has_bundle:
            new_file, bundle, chosen = True, None, True
        else:
            menu = GlassMenu(self._file_action_parent())
            menu.setObjectName("new-source-menu")
            new_file = menu.addAction(icon("add"), "New file…")
            bundle = menu.addAction(icon("add"), "Web Bundle")
            bundle.setToolTip("Create data/ with index.html, style.css and app.js; uploads write it to the board's LittleFS")
            chosen = self._exec_file_menu(menu, QCursor.pos())
            menu.deleteLater()
        if chosen is new_file:
            from main.qt.new_file_dialog import NewFileDialog
            dialog = NewFileDialog(self._backend, parent=self._file_action_parent())
            dialog.exec()
            dialog.deleteLater()
        elif chosen is bundle:
            result = self._backend.add_web_bundle()
            message = str(result.get("message") or result.get("error") or "The Web Bundle could not be created.")
            self._backend.emit("notification", {"title": "Web Bundle", "message": message,
                                                "type": "success" if result.get("success") else "warning"})

    def _show_project_file_menu(self, path: str) -> None:
        from PySide6.QtGui import QCursor
        from main.qt.combo_popup import GlassMenu
        from main.qt.icons import icon
        name = Path(path).name if path else ""
        if not name:
            return
        menu = GlassMenu(self._file_action_parent())
        menu.setObjectName("source-tab-menu")
        rename = menu.addAction(icon("edit"), "Rename…")
        delete = menu.addAction(icon("clear"), "Delete")
        delete.setToolTip("Move this file to the project's hidden bak folder")
        menu.addSeparator()
        new_file = menu.addAction(icon("add"), "New file…")
        rename_sketch = menu.addAction(icon("edit"), "Rename sketch…")
        rename_sketch.setToolTip("Rename the sketch: its folder and its main .ino (setup and loop) together")
        busy = self._is_busy()
        for action in (rename, delete, new_file, rename_sketch):
            action.setEnabled(not busy)
        rename_sketch.setEnabled(not busy and getattr(self._backend, "is_ghost_sketch", False) is not True)
        chosen = self._exec_file_menu(menu, QCursor.pos())
        menu.deleteLater()
        if chosen is rename_sketch:
            self.rename_sketch_project()
        elif chosen is rename:
            self._rename_project_file(name)
        elif chosen is delete:
            self._delete_project_file(name)
        elif chosen is new_file:
            self._request_new_project_file()

    def _exec_file_menu(self, menu, position):
        return menu.exec(position)

    def _rename_project_file(self, name: str) -> None:
        if self._refuse_file_change_while_busy():
            return
        if name == f"{Path(str(self._backend.sketch_dir_path or '')).name}.ino":
            # The main sketch is named after its folder: renaming it renames the sketch.
            self.rename_sketch_project()
            return
        from PySide6.QtWidgets import QInputDialog, QLineEdit, QMessageBox
        parent = self._file_action_parent()
        new_name, accepted = QInputDialog.getText(parent, "Rename file", f"New name for '{name}':",
                                                  QLineEdit.EchoMode.Normal, name)
        new_name = (new_name or "").strip()
        if not accepted or not new_name or new_name == name:
            return
        if Path(new_name).suffix == "":
            new_name += Path(name).suffix
        result = self._backend.rename_project_file(name, new_name)
        if not result.get("success"):
            QMessageBox.warning(parent, "Rename file", str(result.get("error") or "The file could not be renamed."))

    def rename_sketch_project(self, folder: str = "", name: str = "", done=None, *, cloud=True) -> None:
        """Rename a sketch's folder and main .ino, and its cloud copy; ``done(path)`` gets the new folder, or ""
        when nothing changed. This window's own sketch first ends its sessions and saves, then reopens under its
        new name (the refresh)."""
        from main.core.cloud_sketch_service import read_project_link
        from main.platforms.session_retirement import wait_for_sessions
        from main.qt.session_confirmation import confirm_session_end
        from main.qt.sketch_rename import ask_sketch_name, rename_closed_sketch, rename_cloud_copy
        done = done or (lambda _path: None)
        backend = self._backend
        current = str(getattr(backend, "sketch_dir_path", "") or "")
        folder = folder or current
        parent = QApplication.activeModalWidget() or self._file_action_parent()
        if not folder or self._refuse_file_change_while_busy():
            done("")
            return
        try:
            own = bool(current) and Path(folder).resolve() == Path(current).resolve()
        except OSError:
            own = False
        if not own:
            done(rename_closed_sketch(parent, backend, folder, name, cloud=cloud))
            return
        if getattr(backend, "is_ghost_sketch", False) is True:
            QMessageBox.information(parent, "Rename sketch", "Save the Ghost Sketch to give it a name.")
            done("")
            return
        name = name or ask_sketch_name(parent, Path(folder).name)
        warning = self.project_session_warning() if name else ""
        if not name or (warning and not confirm_session_end(
                parent, "Rename sketch?", warning + "\n\nNew sessions open in the renamed folder.",
                "End Sessions and Rename")):
            done("")
            return
        link = read_project_link(folder) if cloud else None
        # Nothing may hold the folder while it is renamed: Windows refuses a folder a shell runs in.
        try:
            restart, workers = self.retire_project_sessions()
        except Exception as error:
            QMessageBox.warning(parent, "Rename sketch", f"The sketch keeps its name: its sessions did not stop.\n\n{error}")
            done("")
            return
        deadline = time.monotonic() + 12.0

        def failed(message):
            self.resume_project_sessions(folder, restart)
            QMessageBox.warning(parent, "Rename sketch", message)
            done("")

        def rename():
            result = backend.rename_sketch_project(folder, name)
            if not result.get("success"):
                failed(str(result.get("error") or "The sketch could not be renamed."))
                return
            self.resume_project_sessions(result["path"], restart)
            if result.get("warning"):
                self._on_notification({"type": "warning", "message": result["warning"]})
            if link and result.get("renamed"):
                rename_cloud_copy(backend, link["sketch_id"], link["revision"], name, result["path"])
            done(result["path"])

        def sessions_ended():
            if any(not worker.done() for worker in workers) and time.monotonic() < deadline:
                QTimer.singleShot(100, sessions_ended)
                return
            try:
                wait_for_sessions(workers, timeout=0)
            except Exception as error:
                failed(f"The sketch keeps its name: its sessions did not stop.\n\n{error}")
                return
            self._editor_panel.trigger_save_all(
                callback=rename, failure_callback=lambda: failed("The sketch keeps its name: its files could not be saved."))

        sessions_ended()

    def _delete_project_file(self, name: str) -> None:
        if self._refuse_file_change_while_busy():
            return
        from PySide6.QtWidgets import QMessageBox
        parent = self._file_action_parent()
        box = QMessageBox(parent)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Delete file")
        box.setText(f"Delete '{name}' from this sketch?")
        box.setInformativeText("It moves to the hidden 'bak' folder inside the project, "
                               "so you can restore it from there later.")
        delete = box.addButton("Move to bak", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is not delete:
            return
        result = self._backend.delete_project_file(name)
        if not result.get("success"):
            QMessageBox.warning(parent, "Delete file", str(result.get("error") or "The file could not be deleted."))
            return
        self._on_notification({"type": "info",
                               "message": f"'{name}' moved to the project's bak folder: {result.get('bak', '')}"})

    def _shortcut_reload_file(self) -> None:
        """Reload the active file in the editor from disk."""
        self._on_console_progress({"action": "Reloading"})
        self._editor_panel.trigger_reload()

    # ─────────────────────────────────────────────────────────────────────────
    # AI panel toggle
    # ─────────────────────────────────────────────────────────────────────────

    def _ai_panel_stacks(self) -> bool:
        """The attached workspace always keeps OpenCode in its right column."""
        return False

    def _arrange_ai_panel(self) -> None:
        """Follow the window across the stacked/side-by-side boundary."""
        if not getattr(self, "_ai_visible", False) or self._editor_detached:
            return
        wanted = Qt.Orientation.Vertical if self._ai_panel_stacks() else Qt.Orientation.Horizontal
        if self._h_splitter.orientation() != wanted:
            self._place_ai_panel(wanted)

    def _place_ai_panel(self, orientation) -> None:
        self._h_splitter.setOrientation(orientation)
        self._h_splitter.setStretchFactor(0, 3)
        self._h_splitter.setStretchFactor(1, 2 if orientation == Qt.Orientation.Vertical else 1)
        central = self.centralWidget()
        if orientation == Qt.Orientation.Vertical:
            total = max(300, central.height())
            self._h_splitter.setSizes([int(total * .60), int(total * .40)])
        else:
            total = max(800, central.width())
            self._h_splitter.setSizes([int(total * .70), int(total * .30)])
        QTimer.singleShot(80, self._ai_panel._resize_embedded_ai)

    def _on_h_splitter_moved(self, pos: int, index: int) -> None:
        if hasattr(self, "_ai_panel") and getattr(self, "_ai_visible", False):
            self._ai_panel._resize_embedded_ai()
        if hasattr(self, "_terminal_panel") and self._terminal_panel and self._terminal_panel.isVisible():
            self._terminal_panel._resize_embedded_terminal()
        self._apply_responsive_layout(self.width())

    def _sync_ai_and_editor_layout(self) -> None:
        """Synchronize the main window layout based on whether the code editor is detached
        and whether the shared side panel is visible.

        Faithfully aligned with the original stable release:
        - When editor is DETACHED:
          1. Hide editor area on the main window (_editor_area.setVisible(False)), so no
             space is wasted on placeholders.
          2. If the side panel is visible:
             Keep _h_splitter HORIZONTAL: the tool tabs / monitors on the left and
             the side panel on the right, side by side, the same order as the attached layout.
          3. If the side panel is hidden:
             _bottom_tabs takes 100% of the main window space.
        - When editor is ATTACHED (docked):
          1. Preserve the user's editor visibility choice.
          2. Configure _h_splitter to orient=HORIZONTAL, placing the side panel
             in a right-side column alongside the main vertical pane.
        """
        detached = getattr(self, "_editor_detached", False)
        ai_visible = getattr(self, "_ai_visible", False)

        if detached:
            # 1. Editor is detached to separate window:
            # Hide editor area in main window so it consumes zero space
            self._divided_panes = None
            self._editor_area.setMinimumHeight(0)
            self._editor_area.setVisible(False)

            # Ensure monitors / bottom tabs are visible
            self._monitors_pane_visible = True
            self._bottom_tabs.setVisible(True)

            if ai_visible:
                # Monitors and OpenCode side by side: tools left, assistant right.
                # Each keeps the window's full height for log lines and terminal rows.
                self._h_splitter.setOrientation(Qt.Orientation.Horizontal)
                self._h_splitter.insertWidget(0, self._v_splitter)
                self._h_splitter.insertWidget(1, self._workspace_tools)
                self._workspace_tools.setVisible(True)

                self._h_splitter.setStretchFactor(0, 3)
                self._h_splitter.setStretchFactor(1, 2)

                w_total = max(500, self.centralWidget().width())
                self._h_splitter.setSizes([int(w_total * 0.58), int(w_total * 0.42)])
                self._v_splitter.setSizes([0, max(1, self.centralWidget().height())])

                if hasattr(self, "_ai_panel"):
                    QTimer.singleShot(80, self._ai_panel._resize_embedded_ai)
            else:
                # AI is hidden: ensure _bottom_tabs fills the entire window
                self._workspace_tools.setVisible(False)
                self._h_splitter.setOrientation(Qt.Orientation.Horizontal)
                self._h_splitter.insertWidget(0, self._v_splitter)
                self._h_splitter.insertWidget(1, self._workspace_tools)

                self._h_splitter.setStretchFactor(0, 1)
                self._h_splitter.setStretchFactor(1, 0)
                self._v_splitter.setSizes([0, 1000])
                self._h_splitter.setSizes([1000, 0])

            if hasattr(self, "_controls_bar"):
                self._controls_bar.set_editor_detached(True)
                # Editor is in its own window — hide/show toggle has no meaning.
                self._controls_bar.set_editor_visible(False)
                self._controls_bar.btn_toggle_editor.setEnabled(False)
                self._controls_bar.set_monitors_visible(True)
                self._controls_bar.set_ai_panel_visible(ai_visible)

        else:
            # Editor is ATTACHED (docked):
            if not ai_visible:
                self._h_splitter.setOrientation(Qt.Orientation.Horizontal)
            self._h_splitter.insertWidget(0, self._v_splitter)
            self._h_splitter.insertWidget(1, self._workspace_tools)

            editor_visible = getattr(self, "_editor_pane_visible", True)
            monitors_visible = getattr(self, "_monitors_pane_visible", True)

            self._editor_area.setVisible(editor_visible)
            self._bottom_tabs.setVisible(monitors_visible)

            if editor_visible:
                self._editor_panel.setVisible(True)
                self._editor_panel.show()
                if hasattr(self._editor_panel, "force_layout"):
                    self._editor_panel.force_layout()

            # The divider belongs to the user until a pane actually appears or
            # disappears; opening the assistant must not move it.
            panes = (editor_visible, monitors_visible)
            if panes != getattr(self, "_divided_panes", None):
                self._divided_panes = panes
                v_total = max(500, self.centralWidget().height())
                if editor_visible and monitors_visible:
                    self._v_splitter.setSizes([int(v_total * 0.58), int(v_total * 0.42)])
                elif editor_visible:
                    self._v_splitter.setSizes([v_total, 0])
                else:
                    self._v_splitter.setSizes([0, v_total])

            if ai_visible:
                self._workspace_tools.setVisible(True)
                self._place_ai_panel(Qt.Orientation.Vertical if self._ai_panel_stacks()
                                     else Qt.Orientation.Horizontal)
            else:
                self._workspace_tools.setVisible(False)
                self._h_splitter.setStretchFactor(0, 1)
                self._h_splitter.setStretchFactor(1, 0)
                self._h_splitter.setSizes([1000, 0])

            if hasattr(self, "_controls_bar"):
                self._controls_bar.set_editor_detached(False)
                # Re-enable Hide/Show Editor toggle when back in docked mode.
                self._controls_bar.btn_toggle_editor.setEnabled(True)
                self._controls_bar.set_editor_visible(editor_visible)
                self._controls_bar.set_monitors_visible(monitors_visible)
                self._controls_bar.set_ai_panel_visible(ai_visible)

        self._fit_panes_for_height()
        self._layout_timer.start()

        # Ensure terminal embedded child is notified if visible
        if hasattr(self, "_terminal_panel") and self._terminal_panel and self._terminal_panel.isVisible():
            QTimer.singleShot(30, self._terminal_panel._resize_embedded_terminal)
            QTimer.singleShot(100, self._terminal_panel._resize_embedded_terminal)
            QTimer.singleShot(250, self._terminal_panel._resize_embedded_terminal)

    def toggle_ai_panel(self, visible: bool) -> None:
        if not visible and hasattr(self._ai_panel, "release_input"):
            self._ai_panel.release_input()
        self._ai_visible = visible
        self._sync_ai_and_editor_layout()

    def _reveal_workbench(self) -> None:
        if not self._ai_visible:
            self.toggle_ai_panel(True)

    def _route_serial_link(self, url: str) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from main.qt.sketch_tools.serial_links import parse_address

        address = parse_address(url)
        if address is None:
            return
        if not address.device_ip or not self._workspace_tools.show_device(address):
            QDesktopServices.openUrl(QUrl(address.url))

    # ── Pane and Editor Layout / Detachment handlers ─────────────────────────

    def reveal_editor_for_navigation(self) -> None:
        """Expose the existing embedded editor for an explicit source jump."""
        if not self._editor_detached and not self._editor_pane_visible:
            self._editor_pane_visible = True
            self._sync_ai_and_editor_layout()

    def toggle_editor_pane(self) -> None:
        """Show/hide the embedded code editor pane.
        If the editor is currently detached, clicking this re-attaches it to the main window."""
        if self._editor_detached:
            self.attach_editor()
            return

        if self._editor_pane_visible:
            if not self._monitors_pane_visible:
                self._monitors_pane_visible = True
            self._editor_pane_visible = False
        else:
            self._editor_pane_visible = True

        self._sync_ai_and_editor_layout()

    def toggle_monitors_pane(self) -> None:
        """Show/hide the Monitors pane (Build Console / Serial Monitor tabs)."""
        if self._editor_detached:
            return  # The monitors stay with the main window while the editor is detached.

        if self._monitors_pane_visible:
            if not self._editor_pane_visible and not self._editor_detached:
                self._editor_pane_visible = True
            self._monitors_pane_visible = False
        else:
            self._monitors_pane_visible = True

        self._sync_ai_and_editor_layout()

    def toggle_editor_detachment(self) -> None:
        """Toggle between docked and detached floating code editor."""
        if self._editor_detached:
            self.attach_editor()
        else:
            self.detach_editor()

    def detach_editor(self) -> None:
        """Pop the Monaco editor out into an independent floating window."""
        if self._editor_detached:
            return
        self._editor_had_focus_before_detach = self._editor_panel.has_input_focus()
        self._editor_detached = True
        # Remember the user's editor visibility choice so re-attaching restores
        # it exactly (hidden stays hidden, shown stays shown).
        self._editor_pane_visible_before_detach = self._editor_pane_visible
        # Mark the embedded pane as "not visible" so the toolbar shows
        # "Show Editor" and so that reattaching restores the correct state.
        self._editor_pane_visible = False

        from main.qt.detached_editor import DetachedEditorWindow
        if self._detached_window is None:
            self._detached_window = DetachedEditorWindow(self)
            self._detached_window.closing.connect(self.attach_editor)
        self._detached_window.set_action_toolbar(self._primary_toolbar)
        self._set_action_shortcut_host(self._detached_window)

        # Center detached window over main window, clamped to the screen work
        # area so it never overflows small displays or hidden taskbars
        geo = self.geometry()
        w, h = 1000, 700
        screen = self._get_active_screen()
        avail = screen.availableGeometry() if screen else None
        if avail:
            w = min(w, avail.width())
            h = min(h, avail.height())
            x = max(avail.left(), min(geo.x() + (geo.width() - w) // 2, avail.right() - w))
            y = max(avail.top(), min(geo.y() + (geo.height() - h) // 2, avail.bottom() - h))
        else:
            x = max(0, geo.x() + (geo.width() - w) // 2)
            y = max(0, geo.y() + (geo.height() - h) // 2)
        self._detached_window.setGeometry(x, y, w, h)

        # Reparent editor to detached window and ALWAYS ensure it is visible
        self._editor_panel.setParent(self._detached_window)
        self._detached_window.setCentralWidget(self._editor_panel)
        self._editor_panel.setVisible(True)
        self._detached_window.show()
        self._detached_window.raise_()
        self._detached_window.activateWindow()

        # Synchronize layout in the main window
        self._sync_ai_and_editor_layout()
        if self._editor_had_focus_before_detach:
            self._editor_panel.restore_input_focus()
        self._on_notification({"type": "info", "message": "Code editor detached to separate window."})

    def attach_editor(self) -> None:
        """Re-embed the detached Monaco editor back into the main window."""
        if not self._editor_detached or self._is_attaching_editor:
            return
        self._is_attaching_editor = True
        try:
            restore_editor_focus = (self._editor_panel.has_input_focus()
                                    or getattr(self, "_editor_had_focus_before_detach", False))
            self._editor_detached = False

            # Take (NOT delete) the editor panel out of the detached window
            # before reparenting.  setCentralWidget(QWidget()) would queue a
            # deleteLater() on the editor panel and destroy it — the editor
            # would be gone for good instead of re-attaching.
            if self._detached_window is not None:
                if self._detached_window.centralWidget() is self._editor_panel:
                    self._detached_window.takeCentralWidget()
                self._detached_window.release_action_toolbar()
                self._primary_toolbar.move_to_window(self, before=self._controls_toolbar)
                self._set_action_shortcut_host(self)
                self._detached_window.hide()

            # Place editor back inside _editor_area
            if self._editor_panel.layout() is not None:
                self._editor_panel.layout().setContentsMargins(0, 0, 0, 0)
            self._editor_area.addWidget(self._editor_panel)
            self._editor_area.setCurrentWidget(self._editor_panel)

            # Restore the editor pane visibility the user had before detaching:
            # if the editor was hidden when popped out, it stays hidden after
            # re-attach so the docked container doesn't eat space.
            self._editor_pane_visible = getattr(
                self, "_editor_pane_visible_before_detach", True
            )

            # Synchronize layout back to docked
            self._sync_ai_and_editor_layout()

            # The retained WebEngine page only needs one coalesced geometry pass.
            self._editor_panel.show()
            if hasattr(self._editor_panel, "force_layout"):
                self._editor_panel.force_layout()

            if restore_editor_focus and self._editor_pane_visible:
                self.activateWindow()
                self._editor_panel.restore_input_focus()

            if self._editor_pane_visible:
                self._on_notification({"type": "info", "message": "Code editor re-attached to main window."})
            else:
                self._on_notification({"type": "info", "message": "Code editor re-attached (pane hidden — use Show Editor)."})
        finally:
            self._is_attaching_editor = False


    # ─────────────────────────────────────────────────────────────────────────
    # Startup & Lifecycle
    # ─────────────────────────────────────────────────────────────────────────

    def _on_startup(self) -> None:
        """Post-show initialization: update sketch label and precompiled state."""
        if self._startup_complete:
            return
        self._startup_complete = True
        if self._backend:
            path = str(self._backend.sketch_dir_path)
            self._primary_toolbar.update_sketch_label(path)
            name = Path(path).name
            if name:
                self._set_project_window_title(name)

            self._backend.update_skip_compile_availability()
            if hasattr(self._backend, "start_services"):
                self._backend.start_services()

            # Enforce project file hygiene and initial hardware state sync in background worker
            # to prevent mechanical HDD seek stalls from blocking the GUI thread during window show
            def _bg_startup_hygiene():
                try:
                    from main.core.file_utils import hide_internal_project_metadata, SCRIPT_DIR
                    hide_internal_project_metadata(SCRIPT_DIR)
                    if self._backend and self._backend.sketch_dir_path:
                        hide_internal_project_metadata(self._backend.sketch_dir_path)
                    if hasattr(self._backend, "_sync_project_hardware_state"):
                        self._backend._sync_project_hardware_state()
                except Exception:
                    pass

            import threading
            threading.Thread(target=_bg_startup_hygiene, name="MCU_StartupHygiene", daemon=True).start()

            # Load active file into Monaco immediately without sluggish delay
            self._load_initial_file()

    def _load_initial_file(self) -> None:
        if self._backend and self._backend.active_file_path:
            self._editor_panel.open_file(self._backend.active_file_path)

    def _restore_geometry(self) -> None:
        """Restore window size/position from saved config with multi-monitor validation."""
        if not self._backend:
            return
        try:
            cfg = self._backend.get_settings()
            geom = cfg.get("window_geometry")
            was_maximized = bool(cfg.get("window_maximized", False))

            if geom and len(geom) == 4:
                x, y, w, h = int(geom[0]), int(geom[1]), int(geom[2]), int(geom[3])
                saved_rect = QRect(x, y, w, h)

                # Validate that saved_rect visibly intersects any currently connected display
                matching_screen = None
                screens = QGuiApplication.screens()
                for scr in screens:
                    intersect = scr.availableGeometry().intersected(saved_rect)
                    # Minimum 150x100px visible on the monitor
                    if intersect.width() >= 150 and intersect.height() >= 100:
                        matching_screen = scr
                        break

                if matching_screen:
                    self._update_minimum_window_size(matching_screen)
                    avail = matching_screen.availableGeometry()
                    # Clamp dimensions to the available work area
                    w = min(w, avail.width())
                    h = min(h, avail.height())
                    # Ensure window titlebar and top-left are on-screen
                    x = max(avail.left(), min(x, avail.right() - 200))
                    y = max(avail.top(), min(y, avail.bottom() - 100))
                    self.setGeometry(x, y, w, h)
                else:
                    # Monitor disconnected or coordinates out-of-bounds; center on active screen
                    optimal = self._calculate_optimal_geometry()
                    self.setGeometry(optimal)

            clamp_window(self)
            if was_maximized:
                self.showMaximized()
        except Exception:
            pass

    def _save_geometry(self) -> None:
        """Persist window geometry and maximized state to config on close."""
        if not self._backend:
            return
        try:
            cfg = self._backend.get_settings()
            is_max = self.isMaximized()
            cfg["window_maximized"] = is_max
            # If maximized, save normalGeometry so unmaximizing later restores cleanly
            if is_max:
                g = self.normalGeometry()
            else:
                g = self.geometry()
            cfg["window_geometry"] = [g.x(), g.y(), g.width(), g.height()]
            self._backend.save_settings(cfg)
        except Exception:
            pass

    def _operation_children_alive(self) -> bool:
        """A finished process can still have a resolving/cleanup worker."""
        backend = self._backend
        if backend is None:
            return False
        worker = getattr(backend, "_operation_worker", None)
        process = getattr(backend, "_active_process", None)
        try:
            return bool((worker is not None and worker.is_alive()) or
                        (process is not None and process.poll() is None))
        except Exception:
            return True

    def _defer_operation_close(self) -> None:
        """Wait on Qt's event loop after requesting safe cancellation."""
        if self._pending_operation_close is not None:
            return
        backend = self._backend
        self._pending_operation_close = (
            getattr(backend, "_op_session_id", 0),
            getattr(backend, "_operation_worker", None), time.monotonic() + 20.0,
        )
        try:
            backend.stop_operation()
        except Exception as exc:
            self._pending_operation_close = None
            backend.emit("notification", {"title": "Workspace not closed", "type": "error",
                                          "message": f"Cannot close while the operation is running: {exc}"})
            return
        self._operation_close_timer.start()

    def _finish_operation_close(self) -> None:
        pending = self._pending_operation_close
        if pending is None:
            self._operation_close_timer.stop()
            return
        backend = self._backend
        session, worker, deadline = pending
        phase = getattr(backend, "_current_op_phase", None)
        changed = (getattr(backend, "_op_session_id", 0) != session or
                   getattr(backend, "_operation_worker", None) is not worker)
        unsafe = (phase in {"flashing", "writing", "erasing", "resetting", "cleaning"} or
                  getattr(backend, "_framework_download_active", False))
        if changed or unsafe or time.monotonic() >= deadline:
            self._operation_close_timer.stop()
            self._pending_operation_close = None
            text = ("Close cancelled because the active operation changed." if changed or unsafe else
                    "The operation is still stopping. The workspace remains open; close it again after the worker exits.")
            backend.emit("notification", {"title": "Workspace not closed", "message": text, "type": "warning"})
            return
        if self._operation_children_alive():
            return
        self._operation_close_timer.stop()
        self._pending_operation_close = None
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        if getattr(self, "_ghost_save_in_progress", False):
            event.ignore()
            return
        if self._backend and getattr(self._backend, "_cloud_project_operation", False):
            self._set_status_text("Wait for cloud synchronization and editor refresh to finish.")
            event.ignore()
            return
        # ── Read current backend operation state ─────────────────────────
        phase = getattr(self._backend, "_current_op_phase", None) if self._backend else None
        op    = getattr(self._backend, "active_operation",   None) if self._backend else None
        kind  = getattr(self._backend, "_active_reset_kind", None) if self._backend else None

        # Destructive phases that must NEVER be interrupted.
        # "compiling" alone (pure compile, not the compile step of an upload)
        # is NOT in this set — it's safe to cancel.
        DESTRUCTIVE_PHASES = {"flashing", "writing", "erasing", "resetting", "cleaning"}
        DESTRUCTIVE_OPS    = {"flash", "reset", "clean"}

        # ── Framework / toolchain downloads (flagged by bootstrap module) ─
        if getattr(self._backend, "_framework_download_active", False):
            QMessageBox.warning(
                self,
                "Cannot Close — Download In Progress",
                "A critical toolchain / framework download is currently running.\n\n"
                "Closing the app now may corrupt the PlatformIO core installation.\n"
                "Please wait for the download to complete before exiting.",
            )
            event.ignore()
            return

        if self._backend and (self._backend.is_busy or self._operation_children_alive()):
            proc = getattr(self._backend, "_active_process", None)

            # ── Safe stale-busy auto-recovery ────────────────────────────
            # Exclude op == "upload": the upload flow transitions internally from
            # compile → flash; the compile process may have exited while flash
            # hasn't launched yet, so we must NOT clear busy in that window.
            stale = (
                (proc is None or proc.poll() is not None)
                and not self._operation_children_alive()
                and op not in DESTRUCTIVE_OPS
                and op != "upload"
                and phase not in DESTRUCTIVE_PHASES
            )
            if stale:
                self._backend.is_busy = False
                # Fall through to normal clean exit below.

            else:
                # Safe cancellation must finish before child-panel teardown.
                if ((op == "compile" and phase in {None, "resolving", "compiling"}) or
                        (op == "upload" and phase in {"resolving", "compiling", "connecting"}) or
                        (op is None and phase is None and proc is None)):
                    self._defer_operation_close()
                    event.ignore()
                    return

                else:
                    # ── Destructive operation — block the close ──────────
                    if op == "upload" and phase == "compiling":
                        msg = (
                            "Upload In Progress — Compiling Firmware\n\n"
                            "The application is compiling firmware and is about to write it to "
                            "your MCU.\nInterrupting this process now may corrupt the board "
                            "firmware.\n\n"
                            "Please wait for the upload to complete."
                        )
                    elif phase in ("flashing", "writing"):
                        msg = (
                            "Firmware is actively being written to the MCU memory.\n\n"
                            "Closing the app mid-write can leave your board in a corrupted, "
                            "unbootable state.\n\n"
                            "Please wait for the upload to finish."
                        )
                    elif phase == "erasing":
                        msg = (
                            "The MCU flash memory is being erased.\n\n"
                            "Interrupting an erase operation can brick the board.\n\n"
                            "Please wait for the erase to finish."
                        )
                    elif phase == "resetting":
                        if kind == "hard":
                            msg = (
                                "A hardware reset / bootloader sequence is in progress.\n\n"
                                "Interrupting this can leave the board stuck in bootloader mode "
                                "and may require a manual power cycle.\n\n"
                                "Please wait for the reset to complete."
                            )
                        else:
                            msg = (
                                "A firmware rewrite / soft reset is in progress.\n\n"
                                "Interrupting this can leave the board in a broken state.\n\n"
                                "Please wait for the reset to complete."
                            )
                    elif phase == "cleaning":
                        msg = (
                            "The build cache is being cleaned.\n\n"
                            "Interrupting a cache clean mid-operation may corrupt cached build "
                            "objects, forcing a full rebuild on next compile.\n\n"
                            "Please wait for the clean to finish."
                        )
                    else:
                        msg = (
                            "A critical operation is currently running.\n\n"
                            "Closing the app now may leave your MCU or build environment in "
                            "an inconsistent state.\n\n"
                            "Please wait for the operation to complete."
                        )

                    QMessageBox.warning(self, "Cannot Close — Operation In Progress", msg)
                    event.ignore()
                    return

        ghost = getattr(self, "_ghost_sketch", None)
        if ghost is not None and (ghost.temporary or ghost.needs_recovery):
            # Saving is asynchronous; a second close is attempted only after
            # disk publication and retained renderer models acknowledge it.
            decision = []
            prompting = [True]
            def after_prompt(ready):
                if prompting[0]:
                    decision.append(ready)
                elif ready:
                    QTimer.singleShot(0, self.close)
            ghost.confirm_leave(after_prompt, closing=True)
            prompting[0] = False
            if not decision or not decision[0]:
                event.ignore()
                return

        # Instantly hide UI window so the user experiences zero visual latency on exit
        try:
            self.hide()
            if sys.platform == "win32":
                try:
                    import ctypes
                    hwnd = int(self.winId())
                    if hwnd:
                        ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE = 0
                except Exception:
                    pass
        except Exception:
            pass

        self._save_geometry()
        # Clean up child panels
        self._workspace_tools.shutdown()
        session_retirements = []
        sessions_failed = False
        if hasattr(self, "_terminal_panel"):
            try:
                session_retirements.extend(self._terminal_panel._stop_shell())
            except Exception:
                sessions_failed = True
        if hasattr(self, "_ai_panel"):
            try:
                session_retirements.extend(self._ai_panel.shutdown())
            except Exception:
                sessions_failed = True
        if getattr(self, "_detached_window", None) is not None and self._detached_window.isVisible():
            try:
                # App is shutting down — drop the floating window without
                # re-attaching (closeEvent would otherwise emit closing → attach).
                try:
                    self._detached_window.closing.disconnect(self.attach_editor)
                except (TypeError, RuntimeError):
                    pass
                self._detached_window.hide()
                self._detached_window.close()
            except Exception:
                pass
        # Stop all background workers cleanly (signals Events, joins threads)
        if self._backend:
            try:
                self._backend.stop_services()
            except Exception:
                pass

        if ghost is not None and (ghost.temporary or ghost.needs_recovery) and not sessions_failed:
            ghost.discard_after_close(session_retirements)

        # Signal any sleeping Download Manager process to terminate if this is the last window
        try:
            app = QApplication.instance()
            top_levels = [w for w in app.topLevelWidgets() if isinstance(w, MCUMainWindow) and w is not self] if app else []
            if not top_levels:
                if sys.platform != "win32":
                    from main.core.config import clean_instance_config
                    from src.modules.ubuntu_download_manager import quit_if_last_workspace
                    clean_instance_config()
                    if not quit_if_last_workspace(_project_root, os.getpid()):
                        from main.qt.download_dialog import stop_starting_posix_download_manager
                        stop_starting_posix_download_manager()
                else:
                    from main.qt.download_dialog import stop_windows_download_manager
                    stop_windows_download_manager()
        except Exception:
            pass

        event.accept()
