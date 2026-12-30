#!/usr/bin/env python3
"""The app's own title bars: every window and dialog has one, and it does what the system's did."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QInputDialog, QLabel, QMainWindow, QMenuBar,
                               QMessageBox, QVBoxLayout, QWidget)

from main.qt import window_frame
from main.qt.window_frame import DIALOG_BAR, FramedDialog, FramedWindow, TitleBar, frame_dialog, frame_window

APP = QApplication.instance() or QApplication([])


class Window(FramedWindow, QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Blink")
        self.menu = QMenuBar(self)
        self.menu.addMenu("Flavour")
        bar = TitleBar(self)
        bar.add(self.menu)
        self.setMenuWidget(bar)
        frame_window(self, bar)
        self.setCentralWidget(QWidget(self))


class Form(FramedDialog, QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Form")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Name", self))
        self.resize(320, 200)


class WindowFrameChecks(unittest.TestCase):
    def shown(self, widget):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        widget.show()
        APP.processEvents()
        return widget

    def window(self):
        window = Window()
        window.resize(700, 420)
        return self.shown(window)

    def test_the_bar_has_the_systems_three_buttons_and_the_windows_own_menu(self):
        window = self.window()
        bar = window.title_bar
        self.assertEqual(list(bar.buttons), ["minimize", "maximize", "close"])
        self.assertEqual([button.accessibleName() for button in bar.buttons.values()], ["Minimize", "Maximize", "Close"])
        self.assertTrue(bar.isVisible() and window.menu.isVisible())
        self.assertIs(bar.control_at(window.menu.geometry().center() + window.menu.parentWidget().mapTo(bar, QPoint())
                                     if window.menu.parentWidget() is not bar else window.menu.geometry().center()), window.menu)
        right = bar.buttons["close"].geometry().right()
        self.assertGreaterEqual(right, bar.width() - 12)

    def test_a_window_with_its_logo_in_the_toolbar_has_none_in_the_bar(self):
        window = self.window()
        self.assertTrue(window.title_bar._icon_room)
        self.assertFalse(TitleBar(window, icon=False)._icon_room)
        source = (ROOT / "main/qt/main_window.py").read_text(encoding="utf-8")
        self.assertIn("TitleBar(self, icon=False)", source)

    def test_its_buttons_do_what_they_say(self):
        window = self.window()
        bar = window.title_bar
        QTest.mouseClick(bar.buttons["maximize"], Qt.MouseButton.LeftButton)
        APP.processEvents()
        self.assertTrue(window.isMaximized())
        self.assertEqual(bar.buttons["maximize"].accessibleName(), "Restore")
        QTest.mouseClick(bar.buttons["maximize"], Qt.MouseButton.LeftButton)
        APP.processEvents()
        self.assertFalse(window.isMaximized())
        QTest.mouseClick(bar.buttons["minimize"], Qt.MouseButton.LeftButton)
        APP.processEvents()
        self.assertTrue(window.isMinimized())
        window.showNormal()
        QTest.mouseClick(bar.buttons["close"], Qt.MouseButton.LeftButton)
        APP.processEvents()
        self.assertFalse(window.isVisible())

    def test_a_double_click_maximizes_and_a_short_press_never_moves_the_window(self):
        if sys.platform == "win32":
            self.skipTest("Windows itself moves and maximizes: the bar answers as its caption")
        window = self.window()
        bar = window.title_bar
        place = QPoint(bar.width() // 2 + 60, bar.height() // 2)
        with mock.patch.object(type(window.windowHandle()), "startSystemMove", return_value=True) as moved:
            QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=place)
            QTest.mouseMove(bar, place + QPoint(1, 1))
            QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=place)
            self.assertFalse(moved.called)
            QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=place)
            for step in (QPoint(6, 0), QPoint(14, 3)):
                event = QMouseEvent(QEvent.Type.MouseMove, QPointF(place + step), QPointF(bar.mapToGlobal(place + step)),
                                    Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                APP.sendEvent(bar, event)
            self.assertTrue(moved.called, "a drag hands the window to the desktop")
            QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=place)
        QTest.mouseDClick(bar, Qt.MouseButton.LeftButton, pos=place)
        APP.processEvents()
        self.assertTrue(window.isMaximized())

    def test_a_dialog_gets_its_bar_when_it_opens_and_keeps_its_room(self):
        parent = self.window()
        dialog = self.shown(Form(parent))
        self.assertEqual(list(dialog.title_bar.buttons), ["close"])
        self.assertEqual(dialog.size().toTuple(), (320, 200 + DIALOG_BAR))
        self.assertIsNone(frame_dialog(dialog), "one bar, however often it is asked for")
        if sys.platform != "win32":
            self.assertTrue(dialog.windowFlags() & Qt.WindowType.FramelessWindowHint)
        dialog.hide()
        dialog.show()
        self.assertEqual(dialog.height(), 200 + DIALOG_BAR, "opening it again does not grow it")
        QTest.mouseClick(dialog.title_bar.buttons["close"], Qt.MouseButton.LeftButton)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected.value)

    def test_a_dialog_that_draws_its_own_frame_is_left_alone(self):
        dialog = Form()
        dialog.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.shown(dialog)
        self.assertIsNone(getattr(dialog, "title_bar", None))

    def test_qts_own_boxes_get_a_bar_and_still_answer(self):
        window_frame.frame_message_boxes()
        window_frame.frame_message_boxes()   # Once is enough; twice changes nothing.
        seen = []

        def answer(kind, act):
            def look():
                for box in APP.topLevelWidgets():
                    if isinstance(box, kind) and box.isVisible():
                        seen.append((box.title_bar.isVisible(), box.layout().menuBar() is box.title_bar, box.windowTitle()))
                        act(box)
                        return
                QTest.qWait(1)
            from PySide6.QtCore import QTimer
            QTimer.singleShot(60, look)

        parent = self.window()
        yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        answer(QMessageBox, lambda box: box.button(yes).click())
        self.assertEqual(QMessageBox.question(parent, "Delete file", "Delete a.h?", yes | no, no), yes)
        answer(QMessageBox, lambda box: box.title_bar.buttons["close"].click())
        self.assertEqual(QMessageBox.question(parent, "Delete file", "Delete a.h?", yes | no, no), no)
        answer(QMessageBox, lambda box: box.button(yes).click())
        self.assertEqual(QMessageBox.question(parent, "Delete file", "Delete a.h?"), yes, "Yes and No unless told otherwise")
        answer(QInputDialog, lambda box: (box.setTextValue("b.h"), box.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Ok).click()))
        self.assertEqual(QInputDialog.getText(parent, "Rename", "New name:", text="a.h"), ("b.h", True))
        self.assertEqual(seen, [(True, True, "Delete file")] * 3 + [(True, True, "Rename")])

    def test_no_window_of_main_or_the_simulator_is_left_with_the_systems_bar(self):
        """Every QDialog and QMainWindow class goes through window_frame.py, or draws a sheet of its own."""
        import re
        bare = []
        own = {"BuildNotice", "SheetDialog", "FramedDialog"}    # Shown as a sheet inside or over the window.
        for folder in (ROOT / "main", ROOT / "src/modules", ROOT / "SIMULATOR/mcu_simulator/gui"):
            for path in folder.rglob("*.py"):
                text = path.read_text(encoding="utf-8")
                for name, bases in re.findall(r"^\s*class (\w+)\(([^)]*)\):", text, re.M):
                    if re.search(r"\bQ(Dialog|MainWindow)\b", bases) and "Framed" not in bases and name not in own:
                        bare.append(f"{path.relative_to(ROOT)}: {name}")
        self.assertEqual(bare, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
