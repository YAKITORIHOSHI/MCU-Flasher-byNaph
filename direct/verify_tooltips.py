#!/usr/bin/env python3
"""Every tooltip is the theme's glass, whatever sheet the widget under the mouse carries.

Offscreen only: no window reaches the desktop.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for name in ("DISPLAY", "WAYLAND_DISPLAY"):
    os.environ.pop(name, None)
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from unittest.mock import patch

from PySide6.QtCore import QEvent, QEventLoop, QPoint, Qt, QTimer
from PySide6.QtGui import QHelpEvent, QKeySequence, QTextDocument, QTextDocumentFragment
from PySide6.QtWidgets import (QApplication, QLabel, QListWidget, QListWidgetItem, QMainWindow, QPushButton, QToolTip,
                               QWidget)

APP = QApplication.instance() or QApplication([])

from main.core.theme import Theme, get_palette
from main.qt.theme import build_stylesheet, install_no_focus_lines, shortcut_tip, tips_only_when_cut, tooltip_sheet
from src.modules.ui_palette import contrast_ratio

install_no_focus_lines(APP)
MODES = ("light", "default", "solarized_dark")


def pump(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class Tooltips(unittest.TestCase):
    def tearDown(self):
        QToolTip.hideText()
        pump(20)

    def test_text_shows_its_own_tooltip_only_where_it_is_cut(self):
        rows, label = QListWidget(), QLabel()
        rows.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tips_only_when_cut(rows, label)
        for text in ("Servo", "Adafruit NeoPixel " * 8):
            QListWidgetItem(text, rows).setToolTip(text)
        for widget in (rows, label):
            self.addCleanup(widget.deleteLater)
            self.addCleanup(widget.close)
            widget.resize(200, 120)
            widget.show()
        pump(50)

        def hovered(target, spot):
            QToolTip.hideText()
            pump(400)
            APP.sendEvent(target, QHelpEvent(QEvent.Type.ToolTip, spot, target.mapToGlobal(spot)))
            return QToolTip.isVisible()

        for row, cut in enumerate((False, True)):
            spot = rows.visualItemRect(rows.item(row)).center()
            self.assertEqual(hovered(rows.viewport(), spot), cut, rows.item(row).text())
            label.setToolTip(rows.item(row).text())
            self.assertEqual(hovered(label, QPoint(20, 20)), cut, "label")

    def shown_tip(self, mode: str, panel_sheet: str = "", text: str = "Upload to the selected board"):
        Theme.apply_theme(mode)
        APP.setStyleSheet(build_stylesheet(mode))
        host = QWidget()
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        host.setStyleSheet(panel_sheet)
        host.resize(300, 120)
        button = QPushButton("Upload", host)
        host.show()
        pump(50)
        QToolTip.showText(button.mapToGlobal(QPoint(8, 30)), text, button)
        pump(150)
        tip = next(widget for widget in APP.topLevelWidgets()
                   if widget.metaObject().className() == "QTipLabel" and widget.isVisible())
        return tip

    def test_a_panel_that_clears_label_backgrounds_cannot_strip_the_tooltip(self):
        hostile = "QLabel { background: transparent; color: black; border: none; }"
        for mode in MODES:
            with self.subTest(mode=mode):
                tip = self.shown_tip(mode, hostile)
                self.assertEqual(tip.styleSheet(), tooltip_sheet(mode))
                image = tip.grab().toImage()
                fill = image.pixelColor(5, image.height() // 2)  # Padding, clear of the text.
                self.assertGreater(fill.alpha(), 230, "a tooltip floats over anything, so it is nearly opaque")
                ink = get_palette(mode)["TEXT_BRIGHT"]
                self.assertGreaterEqual(contrast_ratio(ink, fill.name()), 7.0, mode)
                self.assertEqual(image.pixelColor(0, 0).alpha(), 0, "rounded, transparent corners")
                self.assertTrue(tip.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
                # Windows blends per-pixel alpha only for frameless windows; others show black corners.
                self.assertTrue(tip.windowFlags() & Qt.WindowType.FramelessWindowHint)
                self.assertTrue(tip.windowFlags() & Qt.WindowType.NoDropShadowWindowHint)
                self.assertEqual(tip.windowType(), Qt.WindowType.ToolTip)
                for effect in (Qt.UIEffect.UI_FadeTooltip, Qt.UIEffect.UI_AnimateTooltip):
                    self.assertFalse(QApplication.isEffectEnabled(effect), "effects draw an opaque copy")

    def test_each_theme_has_its_own_tooltip(self):
        sheets = {mode: tooltip_sheet(mode) for mode in MODES}
        self.assertEqual(len(set(sheets.values())), len(MODES))
        for mode in MODES:
            self.assertIn(tooltip_sheet(mode).replace("QToolTip, QLabel", "QToolTip"), build_stylesheet(mode))


def caps(keys: str) -> str:
    """The key caps as a card's plain text reads them, in this platform's form."""
    return " + ".join(QKeySequence(keys).toString(QKeySequence.SequenceFormat.NativeText).split("+"))


def card(html: str) -> str:
    return " ".join(QTextDocumentFragment.fromHtml(html).toPlainText().split())


class ShortcutCards(unittest.TestCase):
    tearDown = Tooltips.tearDown

    def test_key_caps_are_their_own_readable_chips_on_every_theme(self):
        text = shortcut_tip("Upload", "Ctrl+U", "Select a serial port to upload.")
        self.assertEqual(card(text), f"Upload {caps('Ctrl+U')} Select a serial port to upload.")
        document = QTextDocument()
        document.setHtml(text)
        cursor = document.find("Upload")
        for key in caps("Ctrl+U").split(" + "):
            cursor = document.find(key, cursor)
            chip = cursor.charFormat()
            self.assertEqual(chip.background().color().getRgb(), (128, 128, 128, 72), key)
            self.assertGreaterEqual(chip.fontWeight(), 600)
        self.assertEqual(document.find("Select").charFormat().background().style(), Qt.BrushStyle.NoBrush)
        self.assertEqual(card(shortcut_tip("Find", "Ctrl+F", "a < b & c")), f"Find {caps('Ctrl+F')} a < b & c")
        for mode in MODES:
            with self.subTest(mode=mode):
                tip = Tooltips.shown_tip(self, mode, text=text)
                fill = tip.grab().toImage().pixelColor(5, tip.height() // 2)
                alpha = 72 / 255  # The chip's gray over the tooltip's own glass.
                chip = "#" + "".join(f"{round(value * (1 - alpha) + 128 * alpha):02x}"
                                     for value in (fill.red(), fill.green(), fill.blue()))
                self.assertGreaterEqual(contrast_ratio(get_palette(mode)["TEXT_BRIGHT"], chip), 7.0, mode)

    def test_toolbar_actions_name_their_shortcut_in_every_state(self):
        from main.qt import download_dialog
        from main.qt.toolbar import PrimaryToolbar
        from verify_runtime import PreviewBackend

        stack = [patch.object(download_dialog, "resources_window_open", return_value=False),
                 patch("main.core.config.get_autosave_settings", return_value=(False, 1200))]
        for item in stack:
            item.start()
            self.addCleanup(item.stop)
        backend = PreviewBackend()
        info = {"platform": "espressif32", "board": "esp32dev", "framework": "arduino", "pio_resolved": True}
        backend._resolve_board_info = lambda _name=None: info if backend.current_board else {}
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        toolbar = PrimaryToolbar(backend, window)
        window.addToolBar(toolbar)
        compile_, upload = toolbar.btn_compile, toolbar.btn_upload

        def expect(button, action, keys, detail):
            self.assertEqual(card(button.toolTip()), f"{action} {caps(keys)} {detail}")

        toolbar._update_action_button_states()
        expect(compile_, "Compile", "Ctrl+R", "Select a board to compile.")
        expect(upload, "Upload", "Ctrl+U", "Select a board to upload.")
        self.assertEqual(compile_.accessibleDescription(), "Select a board to compile. Shortcut: Ctrl+R.")
        backend.current_board = "Demo"
        toolbar._update_action_button_states()
        expect(compile_, "Compile", "Ctrl+R", "Compile sketch")
        expect(upload, "Upload", "Ctrl+U", "Select a serial port to upload.")
        backend.current_port = "COM99"
        toolbar._update_action_button_states()
        expect(upload, "Upload", "Ctrl+U", "Compile & upload")
        backend.is_busy, backend.active_operation = True, "compile"
        toolbar._update_action_button_states()
        expect(compile_, "Compile", "Ctrl+R", "Wait for compile to finish.")
        expect(upload, "Upload", "Ctrl+U", "Wait for compile to finish.")
        toolbar.on_operation_phase({"phase": "compile", "is_busy": True, "op": "compile"})
        unavailable = "Project switching is unavailable while an action is running"
        expect(toolbar.btn_project, "Project", "Ctrl+O", unavailable)
        expect(toolbar.lbl_sketch_icon, "Project", "Ctrl+O", unavailable)
        backend.is_busy, backend.active_operation = False, None
        toolbar.on_operation_phase({"phase": "idle", "is_busy": False})
        expect(toolbar.btn_project, "Project", "Ctrl+O", "Choose where to open a project")
        expect(toolbar.lbl_sketch_icon, "Project", "Ctrl+O", "Open a project in this window or a new window")
        backend.is_micropython = True
        toolbar._update_action_button_states()
        for button, action, keys in ((compile_, "Compile", "Ctrl+R"), (upload, "Upload", "Ctrl+U")):
            self.assertTrue(card(button.toolTip()).startswith(f"{action} {caps(keys)} "), button.toolTip())
            self.assertIn("MicroPython", button.toolTip())
        backend.is_micropython = False

        toolbar.refresh_save_actions(autosave=False)
        expect(toolbar.btn_save, "Save", "Ctrl+S", "Save current file")
        expect(toolbar.btn_save_all, "Save All", "Ctrl+Shift+S", "Save all open files")
        toolbar._toggle_actions_menu()
        popup = toolbar._actions_popup
        entries = {button.text(): button for button in popup.findChildren(QPushButton)}
        self.assertEqual(entries["Save"].toolTip(), toolbar.btn_save.toolTip())
        self.assertEqual(entries["Save All"].toolTip(), toolbar.btn_save_all.toolTip())
        popup.close()
        backend.is_ghost_sketch = True
        toolbar.refresh_save_actions()
        self.assertTrue(card(toolbar.btn_save.toolTip()).startswith(f"Save {caps('Ctrl+S')} Save this "))
        backend.is_ghost_sketch = False
        toolbar.refresh_save_actions(autosave=True)
        expect(toolbar.btn_save, "Save", "Ctrl+S", "Auto-Save is on: changes are saved automatically")


if __name__ == "__main__":
    unittest.main(verbosity=2)
