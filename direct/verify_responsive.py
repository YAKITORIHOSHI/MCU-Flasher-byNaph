#!/usr/bin/env python3
"""Hardware-free screen/scale checks. Set QT_SCALE_FACTOR before starting.

Use --render-dir for owned fixture images. No application backend, downloads,
firmware operations or live preference writes are started by these checks.
"""
from __future__ import annotations
import argparse
import os
import sys
import time
import traceback
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('PYTHONDONTWRITEBYTECODE', '1')
# Tk captures and negative monitor coordinates require the native Windows
# plugin; Qt's offscreen plugin offsets negative frame origins by its margins.
# Preserve an explicit platform choice for headless fixture runs.
if sys.platform == 'win32':
    os.environ.setdefault('QT_QPA_PLATFORM', 'windows')
from verify_controls import ControlChecks, APP, bootstrap_fixture
from PySide6.QtCore import QRect, QPoint, QSize, QObject, Signal, Qt, QTimer, QEvent
from PySide6.QtGui import QIcon, QColor, QImage, QPainter
from main.core.theme import glass_worst
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QComboBox, QAbstractButton,
                              QLineEdit, QToolButton, QStyle,
                              QApplication, QMainWindow, QHBoxLayout, QTabWidget)
from main.qt.toolbar import ControlsBar, PrimaryToolbar, CompactDropdownPopup
from main.qt.serial_panel import SerialPanel
from main.qt.theme import build_stylesheet, register_fonts, get_palette
from main.qt.responsive import (clamp_window, fit_dialog, ScreenWatcher,
                                EmbeddedGeometryWatcher)
from src.modules.ui_metrics import WorkArea, fit_rect, preferred_size

RENDER_DIR = None


def pump():
    for _ in range(5):
        APP.processEvents()
        time.sleep(.025)


def resize_within(widget, width, height):
    """Retry once when native pixel rounding exceeds a logical size budget."""
    widget.resize(width, height)
    pump()
    # At 75%, for example, 850 logical pixels can round through a 638px
    # native client area to 851. Keep the strict original budget assertions;
    # request the measured excess back rather than granting extra space.
    excess_width = max(0, widget.width() - width)
    excess_height = max(0, widget.height() - height)
    if excess_width or excess_height:
        widget.resize(max(1, width - excess_width), max(1, height - excess_height))
        pump()


def capture(widget, name):
    if RENDER_DIR:
        assert widget.grab().save(str(RENDER_DIR / (name + '.png')))


class QtResponsiveChecks(ControlChecks):
    def setUp(self):
        super().setUp()
        from verify_projects import isolate_layout_cloud
        isolate_layout_cloud(self, self.stack)
        register_fonts()
        APP.setStyleSheet(build_stylesheet('default'))

    def contained(self, widget, parent):
        rect = QRect(widget.mapTo(parent, QPoint()), widget.size())
        self.assertTrue(parent.rect().contains(rect),
                        f'{widget.objectName() or type(widget).__name__} {rect} outside {parent.rect()}')

    def terminal(self, parent=None):
        from main.qt.terminal_panel import TerminalPanel
        panel = self.own(TerminalPanel(self.backend, parent))
        for name in ('ensure_started', 'refresh_terminal', 'focus_terminal',
                     '_resize_embedded_terminal'):
            self.stack.enter_context(patch.object(panel, name))
        sent = self.stack.enter_context(patch.object(panel, '_send_control'))
        return panel, sent

    def test_tool_tabs_follow_allocated_pane_width_when_sidebar_changes(self):
        from main.qt.main_window import MCUMainWindow
        host = self.own(QMainWindow())
        host.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.X11BypassWindowManagerHint)
        central = QWidget(host)
        host.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        # The real tab bar and stylesheet: the labels' fit depends on their actual chrome.
        from main.qt.glass import WorkspaceTabBar
        APP.setStyleSheet(build_stylesheet('default'))
        tabs = QTabWidget(central)
        tabs.setObjectName('workspace-tabs')
        tabs.setTabBar(WorkspaceTabBar(tabs))
        for name in ('Build Console', 'Serial Monitor', 'Compatible Devices',
                     'Notifications', 'Terminal', 'AI Changes'):
            tabs.addTab(QWidget(), name)
        layout.addWidget(tabs, 1)
        sidebar = QWidget(central)
        sidebar.setFixedWidth(480)
        layout.addWidget(sidebar)
        sidebar.hide()
        host._bottom_tabs = tabs
        host._update_tab_titles_responsive = lambda: MCUMainWindow._update_tab_titles_responsive(host)
        host.resize(1280, 640)
        host.show()
        pump()
        MCUMainWindow._apply_responsive_layout(host, host.width())
        self.assertEqual(tabs.tabText(0), 'Build Console')
        original_width = host.width()
        sidebar.show()
        pump()
        self.assertEqual(host.width(), original_width)
        self.assertLess(tabs.width(), 850)
        MCUMainWindow._apply_responsive_layout(host, host.width())
        self.assertEqual(tabs.tabText(0), 'Build', 'Tool labels must follow their own pane after a sidebar opens')
        sidebar.hide()
        pump()
        MCUMainWindow._apply_responsive_layout(host, host.width())
        self.assertEqual(tabs.tabText(0), 'Build Console')

    def test_workspace_navigation_preserves_readable_targets_without_excess_chrome(self):
        from main.qt.glass import WorkspaceTabBar
        for mode in ('default', 'light', 'solarized_dark'):
            APP.setStyleSheet(build_stylesheet(mode))
            host = self.own(QMainWindow())
            toolbar = PrimaryToolbar(self.backend, host)
            host.addToolBar(toolbar)
            tabs = QTabWidget(host)
            tabs.setObjectName('workspace-tabs')
            tabs.setTabBar(WorkspaceTabBar(tabs))
            for name in ('Build', 'Serial', 'Devices', 'Alerts', 'Terminal', 'AI Changes'):
                tabs.addTab(QWidget(), name)
            host.setCentralWidget(tabs)
            host.resize(1280, 640)
            host.show()
            pump()
            with self.subTest(theme=mode):
                self.assertLessEqual(toolbar.height(), toolbar.btn_compile.height() + 10,
                                     'Toolbar padding should leave room for workspace content at scaled sizes')
                bar = tabs.tabBar()
                self.assertGreaterEqual(bar.height(), 28, 'Keep usable navigation targets')
                # The strip sits on the tool pane's sheet, so it needs a little clear space too.
                self.assertLessEqual(bar.height(), max(28, bar.fontMetrics().lineSpacing() + 20),
                                     'Tool tabs should not spend excessive height on padding')
                for index in range(bar.count()):
                    self.assertGreaterEqual(bar.tabRect(index).height(), bar.fontMetrics().height())
            host.hide()

    def test_selecting_a_tool_tab_keeps_its_box_and_label_still(self):
        from main.qt.glass import WorkspaceTabBar
        from main.qt.icons import icon
        from PySide6.QtWidgets import QStyleOptionTab

        def label_image(bar, index):
            # Paint the real native label control separately: fractional chip
            # rims must not be counted as text ink when selection changes fill.
            ratio = bar.devicePixelRatioF()
            image = QImage(round(bar.width() * ratio), round(bar.height() * ratio),
                           QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.scale(ratio, ratio)
            option = QStyleOptionTab()
            bar.initStyleOption(option, index)
            bar.style().drawControl(QStyle.ControlElement.CE_TabBarTabLabel, option, painter, bar)
            painter.end()
            return image

        def ink_rows(image, rect, ratio):
            """First and last row holding text ink inside a tab's label area."""
            # Inside the chip: its margins, rim and rounded corners would read as ink
            # against what is around them.
            left, right = round((rect.left() + 34) * ratio), round((rect.right() - 18) * ratio)
            top, bottom = round((rect.top() + 8) * ratio), round((rect.bottom() - 7) * ratio)
            rows = []
            for y in range(top, bottom):
                if any(image.pixelColor(x, y).alpha() > 128 for x in range(left, right)):
                    rows.append(y)
            self.assertTrue(rows, 'The fixture tab must paint a label')
            return rows[0], rows[-1]

        for mode in ('default', 'light', 'solarized_dark'):
            APP.setStyleSheet(build_stylesheet(mode))
            host = self.own(QWidget())
            layout = QVBoxLayout(host)
            layout.setContentsMargins(0, 0, 0, 0)
            tabs = QTabWidget(host)
            tabs.setObjectName('workspace-tabs')
            tabs.setTabBar(WorkspaceTabBar(tabs))
            for name, glyph in (('Build Console', 'compile'), ('Serial Monitor', 'serial'), ('Compatible Devices', 'devices')):
                tabs.addTab(QWidget(), icon(glyph), name)
            layout.addWidget(tabs)
            host.resize(640, 200)
            host.show()
            pump()
            bar = tabs.tabBar()
            ratio = bar.devicePixelRatioF()
            rect = bar.tabRect(1)
            for current in (0, 1, 2, 1, 0):
                with self.subTest(theme=mode, current=current):
                    tabs.setCurrentIndex(0 if current != 1 else 1)
                    pump()
                    self.assertEqual(bar.tabRect(1), rect, 'Selecting a tab must not change its box')
            tabs.setCurrentIndex(0)
            pump()
            resting = ink_rows(label_image(bar, 1), bar.tabRect(1), ratio)
            tabs.setCurrentIndex(1)
            pump()
            selected = ink_rows(label_image(bar, 1), bar.tabRect(1), ratio)
            self.assertEqual(selected, resting, f'The selected label jumped in {mode}: {resting} to {selected}')
            host.hide()

    def test_native_embeds_fill_actual_client_bounds_at_every_scale(self):
        from main.qt import terminal_panel, ai_panel
        constants = SimpleNamespace(**{name: 1 << index for index, name in enumerate((
            'SWP_FRAMECHANGED', 'SWP_NOZORDER', 'SWP_NOACTIVATE',
            'SWP_SHOWWINDOW', 'SWP_HIDEWINDOW', 'SW_SHOW', 'SW_SHOWNA', 'SW_HIDE'))})
        container = SimpleNamespace(winId=lambda: 44)
        for module, method, field in ((terminal_panel, terminal_panel.TerminalPanel._resize_embedded_terminal, '_term_hwnd'),
                                      (ai_panel, ai_panel.AIPanel._resize_embedded_ai, '_ai_hwnd')):
            for scale in (0.75, 1, 1.25, 1.5, 1.75, 2):
                # Native rounding belongs to the OS. Deliberately choose a
                # client rectangle unlike a rounded logical-size product.
                width, height = round(641 * scale) + 1, round(283 * scale) + 1
                native = Mock()
                native.IsWindow.return_value = True
                native.GetClientRect.return_value = (0, 0, width, height)
                panel = SimpleNamespace(_is_embedded=True, _embed_container=container,
                                        _is_ready=True, _sessions_meta={'audit': {}},
                                        _port=None, isVisible=lambda: True, **{field: 55})
                with self.subTest(panel=module.__name__, scale=scale), \
                     patch.object(module, 'win32gui', native), patch.object(module, 'win32con', constants):
                    method(panel)
                    native.GetClientRect.assert_called_once_with(44)
                    self.assertEqual(native.SetWindowPos.call_args.args[0:6], (55, 0, 0, 0, width, height))

    def test_embedded_geometry_changes_coalesce_after_native_dispatch(self):
        # Match the real embedded host: desktop window-manager limits belong to
        # its owning top-level, not this child's controlled geometry burst.
        window = self.own(QWidget())
        host = self.own(QWidget(window))
        changes = []
        watcher = EmbeddedGeometryWatcher(host, lambda: changes.append(host.size()))
        window.show()
        host.show()
        pump()
        changes.clear()
        for _ in range(30):
            APP.sendEvent(host, QEvent(QEvent.Type.DevicePixelRatioChange))
            APP.sendEvent(host, QEvent(QEvent.Type.ScreenChangeInternal))
        host.resize(640, 360)
        self.assertEqual(changes, [], 'Native child sizing must wait until Qt commits host geometry')
        pump()
        self.assertEqual(changes, [QSize(640, 360)])
        pump()
        self.assertEqual(changes, [QSize(640, 360)], 'Geometry watcher must be idle after the burst')
        self.assertFalse(watcher._timer.isActive())

    def test_coordinate_bounds(self):
        for area in (WorkArea(0, 0, 640, 480), WorkArea(-1280, 40, 1280, 680), WorkArea(1920, -900, 900, 900)):
            x, y, w, h = fit_rect(-4000, -4000, 4000, 4000, area, 8)
            self.assertGreaterEqual(x, area.x + 8)
            self.assertGreaterEqual(y, area.y + 8)
            self.assertLessEqual(x + w, area.x + area.width - 8)
            self.assertLessEqual(y + h, area.y + area.height - 8)
            width, height = preferred_size(area, 900, 660)
            self.assertLessEqual(width, area.width - 24)
            self.assertLessEqual(height, area.height - 48)
        widget = self.own(QWidget())
        with patch('main.qt.responsive.work_area', return_value=WorkArea(-640, 20, 640, 480)):
            fit_dialog(widget, (900, 660), (340, 300))
            widget.show()
            pump()
            widget.setGeometry(-900, -600, 900, 660)
            clamp_window(widget)
            frame = widget.frameGeometry()
            self.assertTrue(QRect(-640, 20, 640, 480).contains(frame), str(frame))

    def test_clamp_remeasures_native_frame_and_fits_minimum(self):
        class LateFrame:
            def __init__(self):
                self.client = QRect(-4000, -4000, 900, 660)
                self.minimum = (800, 500)
                self.geometry_changes = 0
                self.maximized = self.fullscreen = False

            def geometry(self):
                return QRect(self.client)

            def frameGeometry(self):
                return self.client.adjusted(-11, -49, 11, 11) if self.geometry_changes else QRect(self.client)

            def minimumWidth(self):
                return self.minimum[0]

            def minimumHeight(self):
                return self.minimum[1]

            def setMinimumSize(self, width, height):
                self.minimum = (width, height)

            def setGeometry(self, rect):
                self.client = QRect(rect.x(), rect.y(), max(rect.width(), self.minimum[0]),
                                    max(rect.height(), self.minimum[1]))
                self.geometry_changes += 1

            def isMaximized(self):
                return self.maximized

            def isFullScreen(self):
                return self.fullscreen

        for area in (WorkArea(-640, 20, 640, 312), WorkArea(1920, -900, 384, 640)):
            with self.subTest(area=area), patch('main.qt.responsive.work_area', return_value=area):
                widget = LateFrame()
                clamp_window(widget)
                self.assertTrue(QRect(area.x, area.y, area.width, area.height).contains(widget.frameGeometry()))
                self.assertEqual(widget.minimum, (area.width - 22, min(500, area.height - 60)))
                self.assertEqual(widget.geometry_changes, 2)
                fitted = widget.geometry()
                clamp_window(widget)
                self.assertEqual(widget.geometry(), fitted)
                self.assertEqual(widget.geometry_changes, 2)
                for state in ('maximized', 'fullscreen'):
                    setattr(widget, state, True)
                    widget.client = QRect(-4000, -4000, 900, 660)
                    clamp_window(widget)
                    self.assertEqual(widget.geometry(), QRect(-4000, -4000, 900, 660))
                    self.assertEqual(widget.geometry_changes, 2)
                    setattr(widget, state, False)

    def test_project_selector_glass_pages_and_frame(self):
        # Reuse the owned project fixtures, including safe action dispatch,
        # rather than constructing a backend that can touch live preferences.
        import verify_projects
        from main.qt.project_dialog import ProjectDialog
        with patch.object(verify_projects, 'RENDER_DIR', RENDER_DIR):
            verify_projects.ProjectChecks(
                'test_glass_picker_pages_fit_and_preserve_inputs_through_themes_and_resizing'
            ).debug()
        ratio = APP.primaryScreen().devicePixelRatio()
        for physical_width, physical_height in ((1920, 1040), (1366, 728), (1080, 1880)):
            area = WorkArea(0, 0, int(physical_width / ratio), int(physical_height / ratio))
            with patch('main.qt.responsive.work_area', return_value=area), \
                 patch('main.core.config.get_open_projects', return_value=[]), \
                 patch('main.core.config.get_theme_mode', return_value='default'):
                dialog = self.own(ProjectDialog(initial_dir=''))
                dialog.show()
                pump()
                clamp_window(dialog)
                for page in range(dialog._tabs.count()):
                    dialog._tabs.setCurrentIndex(page)
                    pump()
                    frame = dialog.frameGeometry()
                    self.assertTrue(QRect(area.x, area.y, area.width, area.height).contains(frame),
                                    f'{physical_width}x{physical_height} scale {ratio}: {frame}')
                    for button in dialog._tabs.currentWidget().findChildren(QAbstractButton):
                        # Scrolled page content may extend below its viewport;
                        # the page-owned footer actions must remain visible.
                        if button.isVisible() and button.parentWidget() is dialog._tabs.currentWidget():
                            self.contained(button, dialog)
                    if page == 1:
                        scroll = dialog._tab_scrolls[page]
                        scroll.ensureWidgetVisible(dialog._cb_include_cpp)
                        pump()
                        self.contained(dialog._cb_include_cpp, scroll.viewport())
                        scroll.verticalScrollBar().setValue(0)
                    if page in (0, 1):
                        capture(dialog, f'project-frame-{physical_width}-{physical_height}-{page}')
                dialog.close()

    def test_folder_advice_sits_on_the_project_selector_header_row(self):
        from main.qt import project_dialog
        self.assertNotIn('lbl_folder_info', (ROOT / 'main/qt/toolbar.py').read_text(encoding='utf-8'))
        for wanted in (True, False):
            with patch.object(project_dialog, '_folder_advice_wanted', return_value=wanted), \
                 patch('main.core.config.get_open_projects', return_value=[]), \
                 patch('main.core.config.get_theme_mode', return_value='light'):
                dialog = self.own(project_dialog.ProjectDialog(initial_dir=''))
                dialog.show()
                pump()
                info = dialog._folder_info
                self.assertEqual(info.isVisible(), wanted)
                if wanted:
                    card = dialog._header_card
                    self.assertIs(info.parentWidget(), card)
                    self.assertFalse(info.icon().isNull())
                    title = dialog._title_lbl.geometry()
                    self.assertGreater(info.geometry().left(), title.right())
                    self.assertLessEqual(card.width() - info.geometry().right(), 24)
                    self.assertLess(abs(info.geometry().center().y() - card.rect().center().y()), 4)
                dialog.close()

    def check_options_footer(self, footer, panel):
        """Monitor options: below the output, starting at the left edge, all shown and readable."""
        self.assertTrue(footer.isVisible())
        self.assertIs(footer.parentWidget(), panel)
        self.assertLessEqual(footer.parentWidget().height() - footer.geometry().bottom(), 2,
                             'The options row must be the bottom of its panel')
        left = min(box.geometry().left() for box in footer.checkboxes())
        self.assertLessEqual(left, 12, 'Options start at the bottom-left')
        for box in footer.checkboxes():
            self.assertTrue(box.isVisible(), box.text())
            self.contained(box, footer)
            self.assertGreaterEqual(box.width(), box.sizeHint().width() - 1, f'Option squeezed: {box.text()}')

    def test_monitor_options_stay_bottom_left_from_narrow_to_full_screen(self):
        from main.qt.console_panel import ConsolePanelContainer
        container = self.own(ConsolePanelContainer())
        serial = self.own(SerialPanel(self.backend))
        for width in (1920, 1100, 700, 360, 240):
            for panel, footer in ((container, container.footer), (serial, serial._options_footer)):
                with self.subTest(width=width, panel=type(panel).__name__):
                    panel.resize(width, 320)
                    panel.show()
                    pump()
                    self.check_options_footer(footer, panel)
                    if width == 1920:
                        self.assertEqual(len({box.geometry().top() for box in footer.checkboxes()}), 1)
                        self.assertIn("Clear", footer.checkboxes()[1].text())
                        self.assertGreater(footer.width() - max(b.geometry().right() for b in footer.checkboxes()), 400,
                                           'Full screen keeps the options at the left, not spread out')
        self.assertEqual(container.header.cb_auto_clear.text(), "Clear Build")
        container.resize(1920, 320)
        pump()
        self.assertEqual(container.header.cb_auto_clear.text(), "Clear Build Console on Action")

    def test_port_mark_stays_beside_serial_port_caption_at_every_size(self):
        host = self.own(QWidget())
        if sys.platform.startswith('linux'):
            host.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                                | Qt.WindowType.X11BypassWindowManagerHint)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        controls = ControlsBar(self.backend, host)
        layout.addWidget(controls)
        layout.addStretch(1)
        host.show()
        usb = {"device": "/dev/ttyACM0", "description": "USB Single Serial"}
        # A running MCU Flasher holding this port on the test machine must not refuse the pick here.
        owner = patch("main.core.config.port_owner_window", return_value=None)
        owner.start()
        self.addCleanup(owner.stop)
        controls.on_ports_updated([usb])
        controls.port_combo.setCurrentIndex(controls.port_combo.findData("/dev/ttyACM0"))
        controls.on_port_selected({"port": "/dev/ttyACM0"})
        pump()

        def rect(widget):
            return QRect(widget.mapTo(controls, QPoint()), widget.size())

        lbl_board, lbl_port, lbl_speed, _ = controls._group_labels
        for height, width in ((900, 1920), (760, 1920), (760, 1280), (700, 900), (600, 700),
                              (420, 640), (420, 320), (312, 800), (312, 320)):
            with self.subTest(width=width, height=height):
                controls.set_responsive_height(height)
                host.resize(width, height)
                pump()
                print(f"controls {width}x{height}: height {controls.height()} mode {controls._row_mode}")
                for caption, field in ((lbl_board, controls.board_selector),
                                       (lbl_port, controls.port_combo),
                                       (lbl_speed, controls.upload_speed_combo)):
                    self.assertTrue(caption.isVisible(), f'{caption.text()} caption must show on small screens')
                    self.contained(caption, controls)
                    self.assertLessEqual(rect(caption).bottom(), rect(field).top(),
                                         f'{caption.text()} caption must sit above its field')
                    # The user saw the port field centred well right of "Serial port".
                    self.assertLessEqual(abs(rect(caption).left() - rect(field).left()), 1,
                                         f'{caption.text()} caption must start at its field\'s left edge')
                    self.assertGreaterEqual(rect(caption).top(), 1 if height < 420 else 3,
                                            f'{caption.text()} caption must keep clear of the bar\'s top edge')
                fields = [rect(field) for field in (controls.board_selector, controls.port_combo,
                                                    controls.upload_speed_combo)]
                self.assertEqual(len({(area.top(), area.height()) for area in fields}), 1,
                                 f'The fields must share one line: {fields}')
                workspace = [rect(widget) for widget in (controls.cb_timestamp, controls.cb_skip_compile,
                                                         controls.btn_detach_editor, controls.btn_opt_dropdown)
                             if widget.isVisible()]
                self.assertLessEqual(abs(rect(controls._group_labels[3]).left() - min(a.left() for a in workspace)), 1,
                                     'Workspace caption must start over its first control')
                mark, caption = rect(controls.port_status), rect(lbl_port)
                self.assertTrue(controls.port_status.isVisible())
                self.assertGreaterEqual(mark.left(), caption.right(), 'The port mark follows the Serial port caption')
                self.assertLessEqual(mark.left() - caption.right(), 12, 'The port mark sits right beside its caption')
                self.assertTrue(caption.top() - 2 <= mark.center().y() <= caption.bottom() + 2,
                                'The port mark shares the caption line')
                self.assertLessEqual(mark.bottom(), rect(controls.port_combo).top())
                for field in (controls.board_selector, controls.port_combo, controls.upload_speed_combo):
                    area = rect(field)
                    self.assertFalse(area.top() < mark.bottom() and mark.top() < area.bottom(),
                                     'The port mark must never sit beside a field')
                if height < 800:
                    self.assertEqual(controls._row_mode, 5, 'Short windows keep one row of controls')
                    self.assertLessEqual(controls.height(), 52)
                for field in (controls.board_selector, controls.port_combo, controls.upload_speed_combo):
                    self.contained(field, controls)

    def test_port_mark_repaints_the_bar_under_it_when_it_changes(self):
        # Mint at Interface size 87.5%: the bottom rows of the old dot stayed under the Wi-Fi mark.
        from main.qt.toolbar import _PortStatus
        host = self.own(QWidget())
        host.resize(200, 60)
        mark = _PortStatus(host)
        mark.move(40, 10)
        host.show()
        pump()
        areas = []
        original = host.update
        host.update = lambda *args: areas.append(QRect(args[0]) if args else host.rect()) or original(*args)
        mark.set_status("/dev/ttyACM0", "connected")
        mark.set_status("192.168.18.64", "connecting")
        mark.move(60, 12)
        mark.set_status("", "disconnected")
        host.update = original
        geometry = QRect(40, 10, 14, 14)
        self.assertTrue(any(area.contains(geometry) and area != geometry for area in areas),
                        f'Changing the mark must repaint a little past its edges: {areas}')
        self.assertTrue(any(area.contains(QRect(40, 10, 14, 14)) for area in areas[2:]),
                        'Moving the mark must repaint where it was')
        self.assertTrue(any(area.contains(QRect(60, 12, 14, 14)) for area in areas[-1:]),
                        'Hiding the mark must repaint where it was')

    def test_port_mark_blinks_green_during_any_action(self):
        # The user saw a red "disconnected" dot while compiling with the board still plugged in.
        from main.core.log_colors import glass_inks
        from main.qt.toolbar import _PortStatus
        from main.core.theme import Theme
        host = self.own(QWidget())
        controls = ControlsBar(self.backend, host)
        host.resize(900, 80)
        host.show()
        pump()
        mark = controls.port_status
        mark.set_status("/dev/ttyACM0", "disconnected")
        from main.core.theme import glass_worst, is_light_theme

        def luminance(color):
            channels = [(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
                        for value in (color.redF(), color.greenF(), color.blueF())]
            return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]

        # Light glass: the deep colors stand out by themselves (dark glass draws a light halo around them).
        glass = luminance(QColor(glass_worst("light")["sheet"]))
        for name, color in _PortStatus._COLORS["light"].items():
            ratio = (max(luminance(QColor(color)), glass) + .05) / (min(luminance(QColor(color)), glass) + .05)
            self.assertGreaterEqual(ratio, 4.5, f"light {name} mark stands out from the glass")
        colors = _PortStatus._COLORS["light" if is_light_theme(Theme.active_theme) else "dark"]
        self.assertEqual(mark.ink().name(), colors["error"], 'A deep red, not the pale glass ink')
        mark.set_status("/dev/ttyACM0", "connected")
        self.assertEqual(mark.ink().name(), colors["success"])
        mark.set_status("/dev/ttyACM0", "connecting")
        self.assertEqual(mark.ink().name(), colors["warning"])
        mark.set_status("/dev/ttyACM0", "connected")
        clicks = []
        mark.clicked.connect(lambda: clicks.append(1))
        for phase, op in (("compiling", "compile"), ("uploading", "upload"), ("cloud_sync", "cloud_sync")):
            controls.on_operation_phase({"phase": phase, "op": op, "is_busy": True})
            self.assertTrue(mark.busy(), f'{phase} makes the mark busy')
            self.assertEqual(mark.ink().name(), colors["success"], 'Busy blinks green')
            self.assertTrue(mark._blink.isActive(), 'Busy blinks')
            self.assertIn("Busy", mark.toolTip())
            self.assertNotIn("Click to disconnect", mark.toolTip())
            QTest.mouseClick(mark, Qt.MouseButton.LeftButton)
            self.assertEqual(clicks, [], 'A busy mark does not disconnect')
            mark._toggle_blink()
            mark.grab()  # The faint half paints too.
            controls.on_operation_phase({"phase": "idle", "is_busy": False})
            self.assertFalse(mark.busy())
            self.assertFalse(mark._blink.isActive())
            self.assertEqual(mark.ink().name(), colors["success"])
        # A Wi-Fi board that refuses the monitor's port is up (Upload reaches it): it never reads "Reconnecting".
        controls.on_serial_status({"generation": 99, "connected": False, "state": "reconnecting", "online": True,
                                   "port": "192.168.1.50"})
        self.assertEqual(controls._serial_state[1], "no_server")
        mark.set_status("192.168.1.50", "no_server")
        self.assertEqual(mark.toolTip(), "192.168.1.50: Reachable over Wi-Fi; uploads reach it, but its sketch serves "
                                         "no Serial Monitor")
        self.assertEqual(mark.ink().name(), colors["warning"], "Reachable with an issue reads yellow")
        self.assertTrue(mark.blinking() and mark._blink.isActive(), "and blinks")
        controls.on_serial_status({"generation": 100, "connected": False, "state": "reconnecting", "online": True,
                                   "issue": "no_answer", "port": "192.168.1.50"})
        self.assertEqual(controls._serial_state[1], "no_answer")
        mark.set_status("192.168.1.50", "no_answer")
        self.assertIn("does not answer yet", mark.toolTip())
        self.assertTrue(mark.blinking())
        # Steady yellow while connecting, steady green when connected, steady red when not.
        for state, ink in (("reconnecting", "warning"), ("connected", "success"), ("disconnected", "error")):
            mark.set_status("/dev/ttyACM0", state)
            self.assertEqual(mark.ink().name(), colors[ink], state)
            self.assertFalse(mark.blinking() or mark._blink.isActive(), f"{state} is steady")
        # A reset blinks red: a reset action, and the DTR/RTS pulse after an upload.
        mark.set_status("/dev/ttyACM0", "connected")
        controls.on_operation_phase({"phase": "reset", "op": "hard_reset", "is_busy": True})
        self.assertEqual(mark.ink().name(), colors["error"], "A reset blinks red")
        self.assertTrue(mark._blink.isActive())
        self.assertIn("Resetting", mark.toolTip())
        controls.on_operation_phase({"phase": "idle", "is_busy": False})
        self.assertEqual(mark.ink().name(), colors["success"])
        controls.port_combo.currentData = lambda: "/dev/ttyACM0"
        controls.on_port_reset({"port": "/dev/ttyUSB9"})
        self.assertFalse(mark.resetting(), "Another port's reset leaves this mark alone")
        controls.on_port_reset({"port": "/dev/ttyACM0"})
        self.assertTrue(mark.resetting() and mark._blink.isActive())
        self.assertEqual(mark.ink().name(), colors["error"])
        mark._pulse_done()
        self.assertFalse(mark.blinking())
        self.assertEqual(mark.ink().name(), colors["success"])

    def test_a_window_below_full_scale_repaints_whole_on_linux(self):
        # Mint at Interface size 87.5% with the editor's web view: only part of a changed tab
        # reached the screen, so the old monitor tab kept its blue fill. At 112.5% every changed
        # pixel arrives, and a spinner repainted the whole window 50 times a second.
        from PySide6.QtCore import QCoreApplication
        from main.qt import glass
        window = self.own(QWidget())
        calls = []
        window.update = lambda *args: calls.append(args)
        for platform, ratio, expected in (("linux", 0.875, [()]), ("linux", 1.0, []), ("linux", 1.125, []),
                                          ("win32", 0.875, [])):
            calls.clear()
            window.setProperty("wholeWindowUpdates", False)
            window.removeEventFilter(glass._WHOLE_WINDOW_UPDATES) if glass._WHOLE_WINDOW_UPDATES else None
            window.devicePixelRatioF = lambda ratio=ratio: ratio
            original = glass.sys.platform
            glass.sys.platform = platform
            try:
                glass.keep_whole_window_updates(window)
            finally:
                glass.sys.platform = original
            QCoreApplication.sendEvent(window, QEvent(QEvent.Type.UpdateRequest))
            self.assertEqual(calls, expected, (platform, ratio))

    def test_control_rows_and_serial_reflow(self):
        host = self.own(QWidget())
        if sys.platform.startswith('linux'):
            # Exercise explicit synthetic client widths without GNOME's
            # automatic maximization of windows near the real monitor size.
            host.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                                | Qt.WindowType.X11BypassWindowManagerHint)
        layout = QVBoxLayout(host)
        toolbar = PrimaryToolbar(self.backend, host)
        controls = ControlsBar(self.backend, host)
        serial = SerialPanel(self.backend, host)
        layout.addWidget(toolbar)
        layout.addWidget(controls)
        layout.addWidget(serial)
        host.show()
        for width in (1920, 1366, 1372, 1371, 1350, 1349, 1024, 800, 640, 480, 464, 320, 800, 1920):
            resize_within(host, width, 620)
            toolbar.set_responsive_width(width)
            pump()
            self.assertLessEqual(host.width(), width, 'A layout minimum forced the window wider')
            for field in (controls.board_selector, controls.port_combo,
                          controls.upload_speed_combo, controls.cb_timestamp, controls.cb_skip_compile):
                self.contained(field, controls)
            if controls.cb_timestamp.isVisible() and controls.cb_skip_compile.isVisible():
                timestamp_right = controls.cb_timestamp.geometry().right()
                checkbox_gap = controls.cb_skip_compile.geometry().left() - timestamp_right - 1
                self.assertLessEqual(controls.cb_timestamp.width(), controls.cb_timestamp.sizeHint().width() + 2,
                                     'Timestamp checkbox must not stretch away from its label')
                self.assertLessEqual(controls.cb_skip_compile.width(), controls.cb_skip_compile.sizeHint().width() + 2,
                                     'Skip Compile checkbox must stay compact')
                self.assertGreaterEqual(checkbox_gap, 0)
                self.assertLessEqual(checkbox_gap, 8, 'Timestamp and Skip Compile should read as one option group')
            if controls.is_compact():
                self.contained(controls.btn_opt_dropdown, controls)
            workspace_actions = [button for button in (
                controls.btn_detach_editor, controls.btn_toggle_editor,
                controls.btn_toggle_monitors, controls.btn_settings,
                controls.btn_ai, controls.btn_opt_dropdown) if button.isVisible()]
            for button in workspace_actions:
                self.contained(button, controls)
            workspace_label = controls._group_labels[3]
            if workspace_label.isVisible():
                self.contained(workspace_label, controls)
                # Like every caption, the heading starts over the group's first control
                # (Timestamps while it shows), never part-way along the row.
                first_action = workspace_actions[0]
                first = min((widget for widget in (controls.cb_timestamp, controls.cb_skip_compile, first_action)
                             if widget.isVisible()), key=lambda widget: widget.mapTo(controls, QPoint()).x())
                heading_rect = QRect(workspace_label.mapTo(controls, QPoint()), workspace_label.size())
                action_rect = QRect(first_action.mapTo(controls, QPoint()), first_action.size())
                self.assertEqual(heading_rect.left(), first.mapTo(controls, QPoint()).x(),
                                 'Workspace heading must align with its first control at every width')
                self.assertLess(heading_rect.bottom(), action_rect.top(),
                                'Workspace heading must stay above its actions')
            for button in (toolbar.btn_compile, toolbar.btn_upload, toolbar.btn_actions_dropdown,
                           toolbar.btn_project, toolbar.btn_download):
                if button.isVisible():
                    self.contained(button, toolbar)
            if width < 560:
                self.assertTrue(toolbar.right_container.isVisible())
                self.contained(toolbar.btn_project, toolbar)
                self.contained(toolbar.btn_download, toolbar)
            for field in (serial.btn_reset, serial.btn_pause, serial.baud_combo, serial.btn_copy, serial.btn_clear):
                self.contained(field, serial._header)
            self.check_options_footer(serial._options_footer, serial)
            self.assertLess(controls.upload_speed_combo.width(), 130)
            self.assertLess(serial.baud_combo.width(), 130)
            for combo in (controls.upload_speed_combo, serial.baud_combo):
                text = max(combo.fontMetrics().horizontalAdvance(combo.itemText(i)) for i in range(combo.count()))
                self.assertGreaterEqual(combo.width(), text + 40, 'Digits must fit beside padding and the arrow')
            if width in (1920, 800, 480):
                capture(host, f'controls-{width}')
        self.assertEqual(controls._row_mode, 1)
        self.assertFalse(serial._header_stacked)
        workbench = controls.btn_ai
        self.assertEqual(workbench.text(), "Workbench")
        size = workbench.size()
        controls.set_ai_panel_visible(True)
        pump()
        self.assertEqual(workbench.text(), "Hide Workbench")
        self.assertEqual(workbench.size(), size)
        self.assertGreaterEqual(workbench.width(), PrimaryToolbar._button_width(workbench, workbench.text()))
        content_font = serial._output.font()
        controls.set_responsive_height(420)
        host.resize(320, 620)
        pump()
        self.assertLessEqual(controls.height(), 52, 'Short-window chrome must leave room for tool controls')
        print(f"controls at 420 high: width {controls.width()}, checkboxes shown {controls.cb_timestamp.isVisible()}")
        for field in (controls.board_selector, controls.port_combo,
                      controls.upload_speed_combo, controls.btn_opt_dropdown):
            self.assertTrue(field.isVisible())
            self.contained(field, controls)
        if controls.cb_timestamp.isVisible():
            for field in (controls.cb_timestamp, controls.cb_skip_compile):
                self.contained(field, controls)
        else:
            # Too narrow to share the one row: the checkboxes wait in Options.
            controls._toggle_options_menu()
            pump()
            labels = [button.text() for button in controls._opt_popup.findChildren(QAbstractButton)]
            self.assertTrue(any('Timestamps' in text for text in labels))
            self.assertTrue(any('Skip Compile' in text for text in labels))
            controls._opt_popup.close()
            pump()
        controls.set_responsive_height(312)
        pump()
        # One row, with each caption still above its field.
        self.assertLessEqual(controls.height(), 52)
        for field in (controls.board_selector, controls.port_combo, controls.upload_speed_combo,
                      controls.btn_opt_dropdown):
            self.assertTrue(field.isVisible())
            self.contained(field, controls)
        controls._toggle_options_menu()
        pump()
        option_buttons = {button.text(): button for button in controls._opt_popup.findChildren(QAbstractButton)}
        option_labels = option_buttons.keys()
        self.assertTrue(any('Timestamps' in text for text in option_labels))
        self.assertTrue(any('Skip Compile' in text for text in option_labels))
        compact_workbench = option_buttons["Hide Workbench"]
        self.assertGreaterEqual(compact_workbench.width(),
                                PrimaryToolbar._button_width(compact_workbench, compact_workbench.text()))
        controls._opt_popup.close()
        controls.set_ai_panel_visible(False)
        # Captions stay at every height.
        controls.set_responsive_height(900)
        host.resize(1920, 620)
        pump()
        self.assertTrue(all(label.isVisible() for label in controls._group_labels))
        self.assertEqual(serial._output.font(), content_font)

    def test_serial_options_keep_native_theme_ink_in_short_panes(self):
        from PySide6.QtGui import QPalette
        from main.core.log_colors import contrast_ratio
        host = self.own(QWidget())
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        serial = SerialPanel(self.backend, host)
        layout.addWidget(serial)
        host.show()
        for mode in ('default', 'light', 'solarized_dark'):
            APP.setStyleSheet(build_stylesheet(mode))
            serial.apply_theme(mode)
            host.resize(240, 110)  # Narrow enough for the compact header that carries Options.
            pump()
            button = serial._display_options
            self.assertTrue(button.isVisible())
            self.contained(button, serial._header)
            palette = get_palette(mode)
            self.assertGreaterEqual(contrast_ratio(palette['TEXT_BRIGHT'], palette['BG_DARK']), 4.5)
            self.assertEqual(button.palette().color(QPalette.ColorRole.ButtonText), QColor(palette['TEXT_BRIGHT']))
            painted = button.grab().toImage()
            ink = painted.pixelColor(round(4 * painted.devicePixelRatio()),
                                     round(button.height() / 2 * painted.devicePixelRatio()))
            self.assertLess(ink.alpha(), 255, 'The button is glass: its themed surface must let the scene through')
            self.assertGreater(ink.alpha(), 0, 'Native button must paint its themed surface')
            capture(host, f'serial-options-{mode}-short')

    def test_terminal_add_button_alignment_and_shell_choices(self):
        host = self.own(QWidget())
        layout = QVBoxLayout(host)
        panel, sent = self.terminal(host)
        layout.addWidget(panel)
        host.show()
        pump()
        button = panel._btn_add_tab
        self.assertIsInstance(button, QToolButton)
        self.assertEqual(button.popupMode(), QToolButton.ToolButtonPopupMode.InstantPopup)
        self.assertIs(button.menu(), panel._add_menu)
        cmd_action = next(action for action in panel._add_menu.actions() if 'cmd' in action.text().lower())

        def new_payload():
            calls = [call for call in sent.call_args_list if call.args[0] == 'new']
            self.assertTrue(calls, 'A shell choice must issue a new-session control')
            call = calls[-1]
            self.assertIn(call.args[1], panel._sessions_meta)
            return call.kwargs['extra']

        for mode in ('default', 'light', 'solarized_dark'):
            APP.setStyleSheet(build_stylesheet(mode))
            panel.apply_theme(mode)
            for width in (1920, 800, 480, 320, 800, 1920):
                with self.subTest(theme=mode, width=width):
                    host.resize(width, 240)
                    pump()
                    self.assertLessEqual(host.width(), width)
                    self.assertTrue(panel._tab_bar.isHidden())
                    self.assertTrue(button.isHidden(), 'An empty terminal offers its shells by name')
                    for action in (panel._btn_open_pwsh, panel._btn_open_cmd):
                        self.contained(action, panel._header)
                    if not panel._empty_title.isHidden():
                        self.contained(panel._empty_title, panel._header)
                        self.assertEqual(panel._empty_title.x(), panel._header_layout.contentsMargins().left())
                    self.assertIsNone(panel.findChild(QAbstractButton, 'btn-terminal-fullscreen'))
                    for control in panel._header.findChildren(QAbstractButton):
                        if control.isVisible():
                            self.contained(control, panel._header)
                            self.assertNotIn('Full', control.text())
                            self.assertNotIn('Restore', control.text())
                    if width in (1920, 480):
                        capture(host, f'terminal-{mode}-{width}-empty')

                    sent.reset_mock()
                    QTest.mouseClick(panel._btn_open_pwsh, Qt.MouseButton.LeftButton)
                    pump()
                    self.assertEqual(new_payload()['kind'], 'pwsh')
                    self.assertEqual(panel._tab_bar.count(), 1)
                    self.assertTrue(panel._tab_bar.isVisible())
                    self.contained(button, panel._header)

                    sent.reset_mock()
                    menu_was_visible = []
                    def dismiss_chooser():
                        menu_was_visible.append(panel._add_menu.isVisible())
                        panel._add_menu.close()
                    QTimer.singleShot(0, dismiss_chooser)
                    QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
                    pump()
                    self.assertEqual(menu_was_visible, [True])
                    self.assertFalse(any(call.args[0] == 'new' for call in sent.call_args_list),
                                     'Opening or dismissing + must not start a shell')
                    self.assertEqual(panel._tab_bar.count(), 1)
                    # QSS can reserve a wide tab-bar size while painting a much
                    # shorter tab. Measure the painted tab, not the outer bar.
                    tab_rect = panel._tab_bar.tabRect(0)
                    tab_right = panel._tab_bar.mapTo(panel._header, tab_rect.topRight()).x()
                    gap = button.mapTo(panel._header, QPoint()).x() - tab_right - 1
                    self.assertGreaterEqual(gap, 0)
                    self.assertLessEqual(gap, panel._header_layout.spacing() + 4,
                                         '+ must follow the actual painted tab without reserved blank width')
                    self.assertLessEqual(abs(button.geometry().center().y() - tab_rect.center().y()
                                             - panel._tab_bar.geometry().y()), 2,
                                         '+ must be vertically aligned with the actual session tab')

                    menu_was_visible = []
                    def choose_cmd():
                        menu_was_visible.append(panel._add_menu.isVisible())
                        cmd_action.trigger()
                        panel._add_menu.close()
                    # The chooser runs a nested event loop. Choose CMD there
                    # with all process/IPC calls still mocked.
                    QTimer.singleShot(0, choose_cmd)
                    QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
                    pump()
                    self.assertEqual(menu_was_visible, [True], '+ must open the shell menu')
                    self.assertEqual(new_payload()['kind'], 'cmd')
                    self.assertEqual(panel._tab_bar.count(), 2)
                    self.contained(panel._tab_bar, panel._header)
                    self.contained(button, panel._header)
                    last_tab_rect = panel._tab_bar.tabRect(panel._tab_bar.count() - 1)
                    last_tab_right = panel._tab_bar.mapTo(panel._header, last_tab_rect.topRight()).x()
                    gap = button.mapTo(panel._header, QPoint()).x() - last_tab_right - 1
                    self.assertGreaterEqual(gap, 0)
                    self.assertLessEqual(gap, panel._header_layout.spacing() + 4,
                                         '+ must remain adjacent to the last actual tab after adding another shell')
                    if width in (1920, 480):
                        capture(host, f'terminal-{mode}-{width}-sessions')

                    while panel._tab_bar.count():
                        panel._on_tab_close_requested(0)
                    pump()
                    self.assertTrue(panel._tab_bar.isHidden())
                    self.assertTrue(button.isHidden(), '+ leaves with the last session')
                    self.assertFalse(panel._btn_open_pwsh.isHidden())
                    self.assertFalse(panel._btn_clear.isEnabled())
                    self.assertFalse(panel._btn_kill.isEnabled())

    def test_terminal_show_reveal_and_project_reset_preserve_zero_tabs(self):
        panel, sent = self.terminal()
        panel.resize(800, 240)
        panel.show()
        pump()
        self.assertEqual(panel._tab_bar.count(), 0)
        panel._on_tab_revealed()
        panel.reset_for_project(str(ROOT / 'temp/audit/terminal-empty'))
        self.assertEqual(panel._tab_bar.count(), 0)
        self.assertFalse(panel._sessions_meta)
        self.assertIs(panel._stack.currentWidget(), panel._empty_card)
        self.assertTrue(panel._tab_bar.isHidden())
        self.assertFalse(panel._btn_clear.isEnabled())
        self.assertFalse(panel._btn_kill.isEnabled())
        new_calls = [call for call in sent.call_args_list if call.args[0] == 'new']
        self.assertEqual(new_calls, [])

    def test_remaining_tool_headers_and_history_fit_scaled_half_width(self):
        from main.qt.notif_panel import NotifPanel
        from main.qt.compat_panel import CompatPanel
        from main.qt.ai_changes_panel import AIChangesPanel
        self.stack.enter_context(patch('main.core.config.get_theme_mode', return_value='default'))
        self.stack.enter_context(patch('main.core.config.get_monitor_font_size', return_value=11))
        self.stack.enter_context(patch.object(NotifPanel, '_request_refresh'))
        record = dict(id='responsive-history', path=str(ROOT / 'temp/scratch/Controller.ino'),
            groupId='responsive-prompt', prompt='Update controller', timestamp='2026-10-13T08:00:00+00:00',
            beforeContent='before();\n' + 'long ' * 80, content='after();\n' + 'long ' * 80,
            status='pending')
        self.backend.ai_review_manager = Mock()
        self.backend.ai_review_manager.get_ai_changes.return_value = [record]
        self.backend.ai_review_manager.has_pending_ai_edit.return_value = True
        for cls in (NotifPanel, CompatPanel, AIChangesPanel):
            host = self.own(QWidget())
            layout = QVBoxLayout(host)
            layout.setContentsMargins(0, 0, 0, 0)
            panel = cls(parent=host) if cls is CompatPanel else cls(self.backend, host)
            layout.addWidget(panel)
            if isinstance(panel, CompatPanel):
                panel.search_input.setText('controller')
            if isinstance(panel, AIChangesPanel):
                panel._before.selectAll()
                preserved_selection = panel._before.textCursor().selectedText()
            host.show()
            for mode in ('default', 'light', 'solarized_dark'):
                APP.setStyleSheet(build_stylesheet(mode))
                panel.apply_theme(mode)
                focus_field = (panel.search_input if isinstance(panel, CompatPanel) else
                               panel._tree if isinstance(panel, AIChangesPanel) else panel._filter_combo)
                host.activateWindow()
                focus_field.setFocus()
                pump()
                for width, height in ((1440, 360), (640, 180), (480, 160), (320, 160), (500, 360), (1440, 360)):
                    with self.subTest(panel=cls.__name__, theme=mode, width=width, height=height):
                        host.resize(width, height)
                        pump()
                        # Native Windows applies the previous splitter minimum
                        # before delivering resize. Give the newly reflowed
                        # minimum a second real resize, like a continuous drag.
                        for _ in range(2):
                            if host.height() <= height:
                                break
                            host.resize(width, height)
                            pump()
                        self.assertLessEqual(host.width(), width, 'A tool header must not widen a compact window')
                        self.assertLessEqual(host.height(), height, 'Reading minima must fit short tool panes')
                        self.assertIs(APP.focusWidget(), focus_field, 'Tool reflow must retain keyboard focus')
                        for button in panel.findChildren(QAbstractButton):
                            if button.isVisible():
                                self.contained(button, panel)
                                self.assertTrue(button.visibleRegion().contains(button.rect().center()),
                                                f'{button.text()} was clipped by an ancestor')
                        if isinstance(panel, CompatPanel):
                            self.assertEqual(panel.search_input.text(), 'controller')
                        if isinstance(panel, AIChangesPanel):
                            self.assertEqual(panel._selected_id(), record['id'])
                            self.assertEqual(panel._before.textCursor().selectedText(), preserved_selection)
                            for preview, key in ((panel._before, 'beforeContent'), (panel._after, 'content')):
                                self.assertEqual(preview.toPlainText(), record[key])
                                self.assertEqual(preview.font().pointSize(), 11)
                                self.assertGreaterEqual(preview.viewport().height(),
                                    preview.fontMetrics().lineSpacing() + round(preview.document().documentMargin() * 2))
                            expected = (Qt.Orientation.Vertical if panel.width() < 650 and panel.height() >= 240
                                        else Qt.Orientation.Horizontal)
                            self.assertEqual(panel._splitter.orientation(), expected)
                        if width == 320:
                            capture(host, f'tool-{cls.__name__}-{mode}-compact')
            host.hide()
            if isinstance(panel, AIChangesPanel):
                host.show()
                for size in (15, 11):
                    panel.set_font_size(size)
                    host.resize(320, 180)
                    pump()
                    self.assertLessEqual(host.size().width(), 320)
                    self.assertLessEqual(host.size().height(), 180)
                    for reading in (panel._before, panel._after):
                        self.assertEqual(reading.font().pointSize(), size)
                        self.assertGreaterEqual(reading.viewport().height(), reading.fontMetrics().lineSpacing())
                    capture(host, f'tool-{cls.__name__}-font-{size}-short')
                host.hide()

    def test_terminal_many_tabs_scroll_without_pushing_add_button_outside_header(self):
        from main.core.log_colors import contrast_ratio
        from main.qt.terminal_panel import _SessionTabBar
        host = self.own(QWidget())
        layout = QVBoxLayout(host)
        native_icons = {'ScrollLeftButton': APP.style().standardIcon(QStyle.StandardPixmap.SP_ArrowLeft),
                        'ScrollRightButton': APP.style().standardIcon(QStyle.StandardPixmap.SP_ArrowRight)}
        self.assertTrue(all(not icon.isNull() for icon in native_icons.values()))
        layout_state = {'depth': 0, 'max_depth': 0, 'calls': 0}

        class NativeIconTabBar(_SessionTabBar):
            def tabLayoutChange(bar):
                # Register the virtual override before Qt constructs the bar.
                # Emulate styles assigning native icons before the app hook.
                layout_state['calls'] += 1
                layout_state['depth'] += 1
                layout_state['max_depth'] = max(layout_state['max_depth'], layout_state['depth'])
                try:
                    for name, icon in native_icons.items():
                        button = bar.findChild(QToolButton, name)
                        if button is not None:
                            button.setArrowType(Qt.ArrowType.NoArrow)
                            button.setIcon(icon)
                    super().tabLayoutChange()
                finally:
                    layout_state['depth'] -= 1

        self.stack.enter_context(patch('main.qt.terminal_panel._SessionTabBar', NativeIconTabBar))
        panel, sent = self.terminal(host)
        layout.addWidget(panel)
        host.show()
        pump()
        for index in range(16):
            panel.add_session('pwsh' if index % 2 == 0 else 'cmd')
        for mode in ('default', 'light', 'solarized_dark'):
            APP.setStyleSheet(build_stylesheet(mode))
            panel.apply_theme(mode)
            for width in (1920, 800, 480, 320, 800):
                with self.subTest(theme=mode, width=width):
                    host.resize(width, 140)
                    panel._tab_bar.setCurrentIndex(0)
                    pump()
                    panel._tab_bar.setCurrentIndex(panel._tab_bar.count() - 1)
                    pump()
                    settled_calls = layout_state['calls']
                    pump()
                    self.assertEqual(layout_state['calls'], settled_calls,
                                     'Replacing native icons must not cause recurring idle tab layouts')
                    self.assertEqual(layout_state['max_depth'], 1,
                                     'Replacing native icons must not reenter tab layout')
                    self.assertEqual(len(panel._tab_bar._scroll_icons), 2)
                    self.assertLessEqual(host.width(), width)
                    self.contained(panel._tab_bar, panel._header)
                    self.contained(panel._btn_add_tab, panel._header)
                    add_left = panel._btn_add_tab.mapTo(panel._header, QPoint()).x()
                    visible_rects = [panel._tab_bar.tabRect(index).intersected(panel._tab_bar.rect())
                                     for index in range(panel._tab_bar.count())]
                    visible_rects = [rect for rect in visible_rects if not rect.isEmpty()]
                    self.assertTrue(visible_rects)
                    painted_right = max(panel._tab_bar.mapTo(panel._header, rect.topRight()).x()
                                        for rect in visible_rects)
                    # Overflow scroll arrows are real chrome after the final
                    # painted tab. Include those visible controls, while still
                    # rejecting any extra reserved blank width after them.
                    scroll_buttons = [button for button in panel._tab_bar.findChildren(QToolButton)
                                      if button.isVisible()]
                    chrome_right = max([painted_right] + [
                        button.mapTo(panel._header, button.rect().topRight()).x()
                        for button in scroll_buttons])
                    gap = add_left - chrome_right - 1
                    self.assertGreaterEqual(gap, 0)
                    self.assertLessEqual(gap, panel._header_layout.spacing() + 4)
                    for button in (panel._btn_clear, panel._btn_kill):
                        self.contained(button, panel._header)
                        self.assertGreater(button.geometry().left(), panel._btn_add_tab.geometry().right())
                    if width == 480:
                        capture(host, f'terminal-{mode}-many-tabs')
                        # Qt keeps these scroll-action names when native styles
                        # render standard icons instead of setting arrowType.
                        buttons_by_name = {button.objectName(): button for button in scroll_buttons}
                        self.assertIn('ScrollLeftButton', buttons_by_name)
                        self.assertIn('ScrollRightButton', buttons_by_name)
                        left_button = buttons_by_name['ScrollLeftButton']
                        right_button = buttons_by_name['ScrollRightButton']
                        palette = get_palette(mode)
                        for button in (left_button, right_button):
                            self.assertEqual(button.arrowType(), Qt.ArrowType.NoArrow)
                            self.assertFalse(button.icon().isNull())
                            for icon_mode, token in ((QIcon.Mode.Normal, 'TEXT'),
                                                     (QIcon.Mode.Active, 'TEXT_BRIGHT'),
                                                     (QIcon.Mode.Disabled, 'TEXT_DIM')):
                                image = button.icon().pixmap(QSize(12, 12), 2.0, icon_mode).toImage()
                                ink = QColor(palette[token])
                                pixels = [image.pixelColor(x, y) for x in range(image.width())
                                          for y in range(image.height())
                                          if image.pixelColor(x, y).alpha() >= 200]
                                self.assertTrue(pixels, f'{button.objectName()} {icon_mode} has no readable glyph')
                                self.assertTrue(any(max(abs(pixel.red() - ink.red()),
                                                        abs(pixel.green() - ink.green()),
                                                        abs(pixel.blue() - ink.blue())) <= 1 for pixel in pixels),
                                                f'{button.objectName()} {icon_mode} lost {token} ink in {mode}')
                            # Check the pixels painted by QToolButton, not only
                            # its available QIcon modes. Ignore the border rim.
                            image = button.grab().toImage()
                            # The button is glass, so judge it over the surface it really sits on.
                            flat = QImage(image.size(), QImage.Format.Format_RGB32)
                            flat.fill(QColor(glass_worst(mode)['sheet']))
                            flat.setDevicePixelRatio(image.devicePixelRatio())
                            painter = QPainter(flat)
                            painter.drawImage(0, 0, image)
                            painter.end()
                            image = flat
                            ratio = image.devicePixelRatio()
                            cx, cy = image.width() // 2, image.height() // 2
                            half = max(1, round(5 * ratio))
                            background = image.pixelColor(round(2 * ratio), cy).name()
                            painted_contrast = max(contrast_ratio(image.pixelColor(x, y).name(), background)
                                                   for x in range(cx - half, cx + half)
                                                   for y in range(cy - half, cy + half))
                            self.assertGreaterEqual(painted_contrast, 3.0 if button.isEnabled() else 1.5,
                                                    f'{button.objectName()} painted glyph lacks contrast in {mode}')
                        before = panel._tab_bar.tabRect(0).left()
                        self.assertTrue(left_button.isEnabled())
                        QTest.mouseClick(left_button, Qt.MouseButton.LeftButton)
                        pump()
                        self.assertGreater(panel._tab_bar.tabRect(0).left(), before)
                        self.assertTrue(right_button.isEnabled())
                        QTest.mouseClick(right_button, Qt.MouseButton.LeftButton)
                        pump()
                        self.assertEqual(panel._tab_bar.tabRect(0).left(), before)
                        self.assertEqual(panel._tab_bar.currentIndex(), panel._tab_bar.count() - 1)
                        self.contained(panel._btn_add_tab, panel._header)
        print(f"Terminal native-icon layouts: {layout_state['calls']}; "
              f"max callback depth: {layout_state['max_depth']}; idle layouts: 0")

    def test_build_console_original_journal_preserves_saved_fonts(self):
        from main.core import config
        from main.core.theme import Theme
        from main.qt.console_panel import ConsolePanelContainer
        from PySide6.QtGui import QFontMetricsF, QTextCursor
        self.addCleanup(Theme.apply_theme, Theme.active_theme)

        cfg = {'timestamp_enabled': False, 'clear_console_on_action': True,
               'clear_serial_on_action': False}
        self.stack.enter_context(patch.object(config, 'load_gui_config', return_value=cfg))
        saved = self.stack.enter_context(patch.object(config, 'save_gui_config', return_value=True))
        theme_mode = self.stack.enter_context(patch.object(config, 'get_theme_mode', return_value='default'))
        self.stack.enter_context(patch.object(config, 'get_hide_build_console_warnings', return_value=False))
        clipboard = Mock()
        self.stack.enter_context(patch.object(QApplication, 'clipboard', return_value=clipboard))
        worker_title = 'Running Parallel Compilation on 6 Logical Processors'
        worker_width = 73
        worker_rows = [
            (' ╔' + '═' * worker_width + '╗', 'header'),
            ('   ' + worker_title.center(worker_width), 'header'),
            (' ╚' + '═' * worker_width + '╝', 'header'),
        ]
        timing_rows = [
            ('╔═════════════════════════════════╗', 'purple_header'),
            ('║    Compilation Time Breakdown   ║', 'purple_header'),
            ('╠═════════════════════════════════╣', 'purple_header'),
            ('║ Code Build & Compilation : 4.2s ║', 'purple_header'),
            ('║ Total Elapsed Time       : 7.1s ║', 'purple_header'),
            ('╚═════════════════════════════════╝', 'purple_header'),
        ]
        compile_rows = [(f'  ⚙ Compiling source{number}.cpp.o...', 'info') for number in range(12)]
        fixture = [
            ('=' * 50, 'header'),
            ('  ⚙  COMPILING (PlatformIO)', 'header'),
            ('=' * 50, 'header'),
            ('  Sketch : isolated responsiveness fixture', 'dim'),
            ('  Board  : ESP32 Dev Module (fixture)', 'dim'),
            ('  Tool   : PlatformIO', 'dim'),
            ('', 'normal'),
            ('  ℹ Incremental build enabled; successful objects are preserved.', 'info'),
            ('  ✔ Entry points OK — setup()/loop() found in: example.ino', 'success'),
            ('', 'normal'),
            *worker_rows,
            ('   >>> System Reserved — 6 Logical Processors <<<', 'dim'),
            ('', 'normal'),
            ('  ℹ Selected-board workspace is isolated from every other board.', 'info'),
            ('    PlatformIO will compile only missing or changed units.', 'dim'),
            ('', 'normal'),
            ('  ⚙ Initializing PlatformIO build engine & dependency tree...', 'purple'),
            ('    SCons is resolving header dependencies in memory...', 'purple_dim'),
            ('    Processing mcu_env (platform: espressif32; board: esp32dev; framework: arduino)', 'purple_dim'),
            ('  ' + '─' * 50, 'purple_dim'),
            *compile_rows,
            ('  ⚠ Warning at sketch.cpp:12:3', 'warning'),
            ('  12 | lookup("building / looking for");', 'warning'),
            ('       ^~~~~~', 'warning'),
            ('  ⚙ Compiling example.ino.cpp.o...', 'info'),
            ('  🔗 Linking...', 'dim'),
            ('  📏 Checking firmware size...', 'dim'),
            ('  RAM: 8.5% (used 28012 bytes from 327680 bytes)', 'success'),
            ('  Flash: 26.3% (used 344969 bytes from 1310720 bytes)', 'success'),
            ('  📦 Binary artifact: firmware.bin (337.2 KB) ready for upload', 'success'),
            ('', 'normal'),
            *timing_rows,
            ('', 'normal'),
            ('  ✔ Compilation successful! (7.1s)', 'success'),
        ]
        # The console shows app lines without a leading emoji; the SVG gutter carries the icon.
        from main.qt.log_buffer import app_text
        fixture = [(app_text(text), tag) for text, tag in fixture]
        original = '\n'.join(text for text, _ in fixture)

        def check_header(container):
            header = container.header
            self.assertFalse(hasattr(header, '_btn_details'), 'The original console has one output view')
            self.assertNotIn('Activity', header._title_lbl.text())
            for control in (header._btn_copy, header._btn_clear):
                if control.isVisible():
                    self.contained(control, header)
                    self.assertTrue(control.visibleRegion().contains(control.rect().center()),
                                    f'Build header control clipped: {control.text()}')
                    self.assertFalse(control.isWindow())
            self.assertTrue(header._btn_copy.isVisible())
            self.assertTrue(header._btn_clear.isVisible())
            self.assertFalse(hasattr(header, '_btn_options'), 'Options are in the footer, never a menu')
            self.assertEqual(container.footer.checkboxes(), [header.cb_autoscroll, header.cb_auto_clear,
                                                              header.cb_auto_clear_serial, header.cb_serial_on_success])
            self.check_options_footer(container.footer, container)

        def check_frame_metrics(console, point_size):
            widths = []
            reference = QFontMetricsF(console.document().defaultFont())
            for text, _ in worker_rows + timing_rows:
                # Search literal event text so indentation and box padding are
                # verified in the real document, rather than recreated here.
                cursor = console.document().find(text)
                self.assertFalse(cursor.isNull(), f'Missing original frame row: {text}')
                cursor.setPosition(cursor.selectionStart() + max(0, text.find('╔') if '╔' in text else 0))
                cursor.movePosition(QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor)
                font = cursor.charFormat().font().resolve(console.document().defaultFont())
                self.assertEqual(font.pointSize(), point_size)
                metrics = QFontMetricsF(font)
                self.assertAlmostEqual(metrics.horizontalAdvance('M'), reference.horizontalAdvance('M'), places=3,
                                       msg='Headers and box borders must use the saved monospace cell width')
                if text in [line for line, _ in timing_rows]:
                    widths.append(metrics.horizontalAdvance(text))
            self.assertTrue(all(len(text) == len(timing_rows[0][0]) for text, _ in timing_rows))
            self.assertLessEqual(max(widths) - min(widths), .01,
                                 'Every timing frame row must align to the same rendered right edge')

        for point_size in (11, 18):
            with patch.object(config, 'get_monitor_font_size', return_value=point_size):
                container = self.own(ConsolePanelContainer(self.backend))
            container.setObjectName('build-console-fixture')
            console, header = container.console, container.header
            container.resize(1920, 520)
            container.show()
            pump()
            content_font = console.font()
            self.assertEqual(content_font.pointSize(), point_size)
            for mode in ('default', 'light', 'solarized_dark'):
                from main.qt.theme import get_palette
                theme_mode.return_value = mode
                Theme.apply_theme(mode)
                background = get_palette(mode)['BG_DARKEST']
                APP.setStyleSheet(build_stylesheet(mode) +
                                 f'QWidget#build-console-fixture {{ background: {background}; }}')
                container.apply_theme(mode)
                console.clear()
                for text, tag in fixture:
                    console.append_log({'text': text, 'tag': tag, 'newline': True,
                                        'timestamp': '[12:34:56]'})
                while console._queue:
                    console._flush_queue()
                for width in (320, 400, 480, 640, 850, 1100, 1920, 480, 1920):
                    with self.subTest(theme=mode, font=point_size, width=width):
                        resize_within(container, width, 520)
                        self.assertLessEqual(container.width(), width,
                                             'Build header size hints must not force a wider window')
                        self.assertEqual(console.font(), content_font)
                        self.assertEqual(console.document().defaultFont().pointSize(), point_size)
                        self.assertGreaterEqual(console.viewport().height(), console.fontMetrics().lineSpacing())
                        self.contained(header, container)
                        check_header(container)
                        self.assertEqual(console.toPlainText(), original)
                        self.assertEqual(console.get_content_for_clipboard(False), original)
                        self.assertNotIn('Compiling source units', console.toPlainText())
                        check_frame_metrics(console, point_size)
                        if width in (320, 1100):
                            with patch('main.qt.console_panel.QTimer.singleShot') as later:
                                header._btn_copy.click()
                                pump()
                                self.assertEqual(clipboard.setText.call_args.args[0], original)
                                check_header(container)
                                later.call_args.args[1]()
                        if width in (480, 1920):
                            capture(container, f'build-{mode}-{point_size}pt-{width}-output')
                if RENDER_DIR:
                    container.resize(1280, 680)
                    pump()
                    console.verticalScrollBar().setValue(0)
                    pump()
                    capture(container, f'build-{mode}-{point_size}pt-start')
                    console.verticalScrollBar().setValue(console.verticalScrollBar().maximum())
                    pump()
                    capture(container, f'build-{mode}-{point_size}pt-compilation-timing')
                # Resizing/themes/output are read-only; explicit display
                # choices now persist so the next app run restores them.
                saved.assert_not_called()
                header.cb_autoscroll.setChecked(False)
                self.assertFalse(console._autoscroll)
                saved.assert_called_once()
                self.assertEqual(saved.call_args.kwargs['shared_updates'], {'build_autoscroll': False})
                saved.reset_mock()
                header.cb_autoscroll.setChecked(True)
                self.assertTrue(console._autoscroll)
                saved.assert_called_once()
                self.assertEqual(saved.call_args.kwargs['shared_updates'], {'build_autoscroll': True})
                saved.reset_mock()
                # An unchanged incremental build emits no source object rows.
                # The display must not manufacture compilation activity.
                console.clear()
                incremental = [item for item in fixture if not item[0].startswith('  Compiling ')]
                for text, tag in incremental:
                    console.append_log({'text': text, 'tag': tag})
                while console._queue:
                    console._flush_queue()
                expected_incremental = '\n'.join(text for text, _ in incremental)
                self.assertEqual(console.toPlainText(), expected_incremental)
                self.assertEqual(console.get_content_for_clipboard(False), expected_incremental)
                self.assertNotIn('.cpp.o', console.toPlainText())
                self.assertNotIn('Compiling source units', console.toPlainText())
                check_frame_metrics(console, point_size)
            header._btn_clear.click()
            self.assertEqual(console.toPlainText(), '')
            self.assertEqual(console.get_content_for_clipboard(), '')
            self.assertEqual(console.font(), content_font)
            container.hide()
        saved.assert_not_called()

    def test_settings_and_setup_small_workareas(self):
        for width, height in ((1280, 720), (800, 600), (640, 480), (480, 640)):
            area = WorkArea(0, 0, width, height)
            with patch('main.qt.responsive.work_area', return_value=area):
                settings = self.settings()
                settings.show()
                setup, _gui, _namespace = bootstrap_fixture()
                self.own(setup)
                setup.show()
                pump()
                for dialog in (settings, setup):
                    clamp_window(dialog)
                    self.assertTrue(QRect(0, 0, width, height).contains(dialog.frameGeometry()), str(dialog.frameGeometry()))
                for button in (settings.btn_save, settings.btn_cancel, settings.btn_reset):
                    self.contained(button, settings)
                content = settings.scroll.widget()
                self.assertLessEqual(content.width(), settings.scroll.viewport().width())
                for field in (settings.cpu_combo, settings.theme_combo, settings.autosave_spin, settings.cloud_autosave_spin):
                    self.contained(field, field.parentWidget())
                    self.assertGreaterEqual(field.width(), field.minimumSizeHint().width())
                setup._on_status("Preparing the selected board tools")
                setup._on_log("✔ Private Python runtime ready", "ok")
                setup._on_log("✔ Tool Manager: framework-arduino-avr-attiny@1.5.2 has been installed!", "ok")
                setup._on_log("– Preparing platformio/framework-arduino-avr-megacore @ ~3.1.0", "info")
                setup._on_update_block("package_progress", "  – Unpacking 60%\n")
                setup._on_progress(60)
                pump()
                for field in (setup.timer_lbl, setup.status_lbl, setup.auto_scroll_cb, setup.pct_lbl, setup.prog_bar):
                    self.contained(field, setup)
                self.assertGreater(setup.summary_edit.height(), 40)
                self.contained(setup.details_btn, setup)
                for row in setup.package_rows:
                    if row.isVisible():
                        self.contained(row, setup)
                capture(settings, f'settings-{width}x{height}')
                capture(setup, f'setup-{width}x{height}')
                setup._set_details_expanded(True)
                pump()
                self.assertGreater(setup.log_edit.height(), 40)
                self.contained(setup.log_edit, setup)
                capture(setup, f'setup-details-{width}x{height}')
                settings.hide()
                setup.hide()

    def test_setup_keeps_reading_space_on_high_scale_laptop_workareas(self):
        class Screen(QObject):
            availableGeometryChanged = Signal(QRect)
            logicalDotsPerInchChanged = Signal(float)

            def __init__(self, width, height):
                super().__init__()
                self.area = QRect(0, 0, width, height)

            def geometry(self):
                return QRect(0, 0, self.area.width(), self.area.height() + 48)

            def availableGeometry(self):
                return self.area

        # Physical 1366x768 and 1280x720 at 200%, with a 48 logical-pixel
        # taskbar. The fresh-process scale sweep exercises native DPR separately.
        for width, height in ((683, 336), (640, 312)):
            area = WorkArea(0, 0, width, height)
            screen = Screen(width, height)
            for mode in ('default', 'light', 'solarized_dark'):
                with self.subTest(area=(width, height), theme=mode), \
                     patch('main.qt.responsive.work_area', return_value=area), \
                     patch('main.qt.responsive.active_screen', return_value=screen):
                    setup, gui, namespace = bootstrap_fixture(mode)
                    self.own(setup)
                    setup._on_log('Python dependencies', 'section')
                    setup._on_update_block('pip', '\n'.join(
                        f'fixture-package-{i}    Downloading\n▰▱▱▱ 25%\n' for i in range(14)))
                    setup._on_status('Preparing board and library tools for the offline workspace')
                    gui._start_time = time.time() - 36001
                    setup._tick_clock()
                    setup.show()
                    pump()
                    clamp_window(setup)
                    pump()
                    font = setup.summary_edit.font()
                    for details in (False, True):
                        setup._set_details_expanded(details)
                        pump()
                        self.assertTrue(screen.area.contains(setup.frameGeometry()))
                        view = setup.log_edit if details else setup.summary_edit
                        self.assertGreaterEqual(view.viewport().height(), view.fontMetrics().lineSpacing() * 2)
                        for field in (setup.title_lbl, setup.timer_chip, setup.details_btn, setup.status_lbl,
                                      setup.pct_lbl, setup.prog_bar, setup.auto_scroll_cb, view):
                            self.contained(field, setup)
                        for row in setup.package_rows:
                            if row.isVisible():
                                self.contained(row, setup)
                                self.contained(row, row.parentWidget())
                        for row in [setup.overall_row] + [row for row in setup.package_rows if row.isVisible()]:
                            for label in (row.status_lbl, row.pct_lbl):
                                self.assertGreaterEqual(label.height(), max(label.fontMetrics().height(),
                                                                            label.heightForWidth(label.width())))
                            self.contained(row.progress_bar, row)
                        self.assertEqual(setup.summary_edit.font(), font)
                        capture(setup, f'setup-short-{width}x{height}-{mode}-{details}')
                    namespace['save_bootstrap_config'].assert_not_called()
                    setup.hide()

    def test_picker_and_modify_fit_narrow_workarea(self):
        from main.qt.board_dialog import BoardSearchDialog
        from main.qt.modify_dialog import ModifyFilesDialog
        from main.qt import board_dialog
        with patch('main.qt.responsive.work_area', return_value=WorkArea(0, 0, 480, 640)), \
             patch.object(board_dialog, 'load_recent_boards', return_value=[]):
            picker = self.own(BoardSearchDialog(board_list=['Demo target']))
            modify = self.own(ModifyFilesDialog(self.backend))
            for dialog in (picker, modify):
                dialog.show()
                pump()
                self.assertLessEqual(dialog.frameGeometry().width(), 480)
                for widget in dialog.findChildren(QAbstractButton):
                    if widget.isVisible() and not widget.objectName().startswith('qt_scrollarea'):
                        self.contained(widget, dialog)
                capture(dialog, 'picker-narrow' if dialog is picker else 'modify-narrow')
                dialog.hide()

    def test_popup_edges_and_watcher_quiet_idle(self):
        host = self.own(QWidget())
        toolbar = PrimaryToolbar(self.backend, host)
        QVBoxLayout(host).addWidget(toolbar)
        toolbar.set_responsive_width(480)
        host.setGeometry(0, 360, 480, 100)
        host.show()
        watcher = ScreenWatcher(host)
        pump()
        self.assertFalse(watcher._timer.isActive())
        with patch('main.qt.responsive.work_area', return_value=WorkArea(0, 0, 480, 160)):
            toolbar._toggle_actions_menu()
            popup = toolbar._actions_popup
            pump()
            self.assertTrue(QRect(0, 0, 480, 160).contains(popup.geometry()), str(popup.geometry()))
            self.assertGreater(popup._scroll.verticalScrollBar().maximum(), 0)
            popup.close()

    def test_workarea_and_monitor_changes_coalesce(self):
        class Screen(QObject):
            availableGeometryChanged = Signal(QRect)
            logicalDotsPerInchChanged = Signal(float)
            def __init__(self, rect):
                super().__init__()
                self.rect = rect
            def availableGeometry(self):
                return self.rect
        first = Screen(QRect(0, 0, 1280, 720))
        second = Screen(QRect(-900, 40, 900, 600))
        current = [first]
        widget = self.own(QWidget())
        if sys.platform.startswith('linux'):
            # These synthetic monitors need not exist on the real desktop.
            # Keep the native WM from moving this arithmetic fixture back to
            # a physical screen; decorated dialog fitting is checked separately.
            widget.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                                  | Qt.WindowType.X11BypassWindowManagerHint)
        refreshed = []
        watcher = ScreenWatcher(widget, refreshed.append)
        with patch('main.qt.responsive.active_screen', side_effect=lambda _widget=None: current[0]):
            fit_dialog(widget)
            widget.show()
            pump()
            refreshed.clear()
            first.rect = QRect(0, 40, 640, 440)
            for _ in range(50):
                first.availableGeometryChanged.emit(first.rect)
                first.logicalDotsPerInchChanged.emit(144)
            pump()
            self.assertEqual(refreshed, [first])
            self.assertTrue(first.rect.contains(widget.frameGeometry()))
            current[0] = second
            watcher._schedule()
            pump()
            self.assertIs(watcher._screen, second)
            self.assertTrue(second.rect.contains(widget.frameGeometry()), (second.rect, widget.frameGeometry()))
            self.assertFalse(watcher._timer.isActive())
            refreshed.clear()
            first.availableGeometryChanged.emit(first.rect)
            pump()
            self.assertEqual(refreshed, [], 'The old screen must be disconnected')


def main():
    global RENDER_DIR
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--render-dir', type=Path)
    parser.add_argument('--only', action='append', default=[],
                        help='Run checks whose method name contains this text (repeatable).')
    args = parser.parse_args()
    RENDER_DIR = args.render_dir
    if RENDER_DIR:
        RENDER_DIR.mkdir(parents=True, exist_ok=True)
    suite = unittest.TestSuite()
    for name in QtResponsiveChecks.__dict__:
        if name.startswith('test_') and (not args.only or any(fragment in name for fragment in args.only)):
            suite.addTest(QtResponsiveChecks(name))
    class ImmediateErrors(unittest.TextTestResult):
        def addError(self, test, error):
            # A native cleanup failure must not hide the Python exception that
            # preceded it until unittest's final summary.
            traceback.print_exception(*error, file=self.stream)
            super().addError(test, error)

    result = unittest.TextTestRunner(verbosity=2, resultclass=ImmediateErrors).run(suite)
    print(f'Qt display scale: {APP.primaryScreen().devicePixelRatio():g}')
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
