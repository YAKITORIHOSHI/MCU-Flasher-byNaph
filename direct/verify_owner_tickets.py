"""Hardware-free developer portal fixtures; never access live storage or Firebase."""
from __future__ import annotations

import argparse
import copy
import os
import sys
import threading
import time
import unittest
import warnings
from threading import Event
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt, QThread
from PySide6.QtGui import QPalette, QTextCursor, QTextOption
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMenu, QMessageBox, QStyle, QStyleOptionComboBox
from main.core.theme import Theme
from main.qt import owner_ticket_dialog as portal
from main.qt import toolbar as toolbar_module
from main.qt.toolbar import PrimaryToolbar, _DeveloperLogoLabel
from main.core.runtime_recovery import bootstrap_can_repair
from main.qt.owner_ticket_style import NeoCard, PortalDialog, WrappedLabel, portal_colors
from main.qt.glass import GlassWorkspace
from main.qt.setup_components import GlassCard
from main.core.log_colors import contrast_ratio
from main.qt.theme import build_stylesheet, register_fonts
from main.qt.garbage_collection import install_gui_garbage_collector

APP = QApplication.instance() or QApplication([])
COLLECTOR = install_gui_garbage_collector(APP)
register_fonts()
RENDER_DIR = None
TICKETS = [
    {"id": "fixture-1", "title": "Upload progress stays on Connecting after a board mismatch",
     "category": "PlatformIO / Toolchain", "severity": "Critical", "status": "Open",
     "description": "Selected ESP32-S3 while an ESP32 was attached. The upload stopped, but the progress row still asked for BOOT.",
     "created_at": "2026-10-09 10:12", "updated_at": "2026-10-09 10:12"},
    {"id": "fixture-2", "title": "Keep the serial reading position when changing themes",
     "category": "Serial Monitor", "severity": "Medium", "status": "In Progress",
     "description": "The selected text and scroll position should remain available when switching between smoked and frosted glass.",
     "created_at": "2026-10-08 16:40", "updated_at": "2026-10-09 09:30"},
    {"id": "fixture-3", "title": "Compact controls fit a shorter laptop screen",
     "category": "GUI / Interface", "severity": "Low", "status": "Resolved",
     "description": "Actions stay visible while the ticket notes scroll.",
     "created_at": "2026-10-08 14:20", "updated_at": "2026-10-09 08:10"},
]


def pump():
    for _ in range(4):
        APP.processEvents()
        time.sleep(.02)


def settle(widget, timeout=4000):
    deadline = time.monotonic() + timeout / 1000
    while widget._task_name and time.monotonic() < deadline:
        QTest.qWait(10)
    assert not widget._task_name, "A fixture service task did not complete"
    pump()


def show(widget, size=None):
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    if size:
        widget.resize(*size)
    widget.show()
    # Hidden native fixture windows need an explicit active focus scope.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        APP.setActiveWindow(widget)
    pump()


def capture(widget, name):
    if RENDER_DIR:
        assert widget.grab().save(str(RENDER_DIR / (name + ".png")))


class PortalChecks(unittest.TestCase):
    def setUp(self):
        Theme.apply_theme("default")
        APP.setStyleSheet(build_stylesheet("default"))
        self.tickets = copy.deepcopy(TICKETS)
        self.service = Mock()
        self.service.get_config.return_value = {"owner_email": "developer@example.com", "use_firebase": False}
        self.service.authenticate.return_value = (True, "Signed in")
        self.service.is_cloud_authenticated = False
        self.service.get_tickets.side_effect = lambda: copy.deepcopy(self.tickets)
        self.service.create_ticket.return_value = {"id": "created-fixture"}
        def update_ticket(ticket_id, updates):
            for ticket in self.tickets:
                if ticket["id"] == ticket_id:
                    ticket.update(updates)
            return True
        self.service.update_ticket.side_effect = update_ticket
        def delete_ticket(ticket_id):
            self.tickets[:] = [ticket for ticket in self.tickets if ticket["id"] != ticket_id]
            return True
        self.service.delete_ticket.side_effect = delete_ticket
        self.service.save_config.return_value = True
        self.service.test_firebase_connection.return_value = (True, "Connection verified in the fixture.")
        self.service.check_connection.return_value = (True, "Connected. Sign in to continue.")
        self.service.configure_local_access.return_value = (True, "Your local access key is saved.")
        self.service.restore_session.return_value = (False, "")
        self.service.sign_out.return_value = (True, "Signed out.")
        self.service._storage_dir = ROOT / "temp" / "audit" / "developer-portal-live"
        self.service._storage_dir.mkdir(parents=True, exist_ok=True)
        # Live updates are exercised explicitly; no fixture opens a real event stream.
        self.watchers = []
        def watcher(*args, **kwargs):
            created = Mock(name="TicketChangeWatcher", args=args, kwargs=kwargs)
            self.watchers.append(created)
            return created
        watcher_patch = patch.object(portal, "TicketChangeWatcher", side_effect=watcher)
        watcher_patch.start()
        self.addCleanup(watcher_patch.stop)
        patcher = patch.object(portal, "OwnerTicketService", return_value=self.service)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dialog = portal.OwnerTicketDialog()
        show(self.dialog)
        settle(self.dialog)
        self.addCleanup(self.dialog.close)
        self.addCleanup(self.dialog.deleteLater)

    def sign_in(self):
        self.dialog.txt_auth_pwd.setText("fixture-only")
        self.dialog._do_authenticate()
        settle(self.dialog)
        self.assertEqual(self.dialog.stack.currentIndex(), 1)

    def open_create(self, size=None):
        self.dialog.btn_new.click()
        create = self.dialog._active_create_dialog
        self.addCleanup(create.deleteLater)
        self.addCleanup(create.close)
        show(create, size)
        return create

    def settle_logo_gesture(self, toolbar):
        # A fixed 850 ms sleep races the native 800 ms timer on a busy/high-DPI
        # Windows runner. Wait for the actual gesture deadline, with a bound.
        deadline = time.monotonic() + 3
        while toolbar._logo_click_timer.isActive() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertFalse(toolbar._logo_click_timer.isActive(), "Logo gesture timer did not complete")
        pump()

    def assert_scroll_width(self, scroll):
        viewport = scroll.viewport()
        # A clamped resize can show the vertical scrollbar for a moment before
        # the wrapped card settles; judge the settled layout, within a bound.
        deadline = time.monotonic() + 1.5
        while scroll.widget().width() > viewport.width() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertLessEqual(scroll.widget().width(), viewport.width(),
                             (scroll.window().objectName(), scroll.window().size(), scroll.widget().minimumSizeHint(),
                              scroll.verticalScrollBar().isVisible()))
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)

    def reveal_full_widget(self, scroll, widget):
        # QScrollArea.ensureWidgetVisible honors QTextEdit's cursor rectangle.
        # Inspect the complete reading surface, not only its first text line.
        rect = QRect(widget.mapTo(scroll.widget(), QPoint()), widget.size())
        scroll.ensureVisible(rect.center().x(), rect.center().y(),
                             rect.width() // 2 + 2, rect.height() // 2 + 2)
        pump()

    def assert_wrapped_text(self, widget, *, fully_visible=True):
        self.assertEqual(widget.wordWrapMode(), QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.assertEqual(widget.horizontalScrollBar().maximum(), 0)
        available = widget.viewport().width() - 2 * widget.document().documentMargin()
        block = widget.document().firstBlock()
        lines = 0
        while block.isValid():
            layout = block.layout()
            for index in range(layout.lineCount()):
                self.assertLessEqual(layout.lineAt(index).naturalTextWidth(), available + 1, widget.toPlainText()[:80])
                lines += 1
            block = block.next()
        self.assertGreater(lines, 0)
        if fully_visible:
            self.assertLessEqual(widget.document().size().height(), widget.viewport().height() + 1)
            self.assertEqual(widget.verticalScrollBar().maximum(), 0)

    def test_windows_portal_offers_its_close_button_unless_a_form_is_modal(self):
        from main.qt import owner_ticket_style as style
        calls = []

        class User32:
            def __getattr__(self, name):
                function = Mock(side_effect=lambda *args: calls.append((name, args)) or (
                    0 if name == "IsWindowEnabled" else 7))
                setattr(self, name, function)
                return function

        dialog = PortalDialog()
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        dialog.show()
        try:
            with patch.object(style.sys, "platform", "win32"), \
                    patch("ctypes.WinDLL", return_value=User32(), create=True):
                style.offer_native_close(dialog)
                hwnd = int(dialog.winId())
                self.assertIn(("EnableMenuItem", (7, 0xF060, 0)), calls)
                self.assertIn(("EnableWindow", (hwnd, True)), calls)
                calls.clear()
                with patch.object(style.QApplication, "activeModalWidget", return_value=dialog):
                    style.offer_native_close(dialog)
                self.assertIn(("EnableMenuItem", (7, 0xF060, 0)), calls)
                self.assertNotIn("EnableWindow", [name for name, _ in calls])
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_unbroken_ticket_content_cannot_expand_dashboard_or_clip_card_actions(self):
        literal = '  Serial.println("' + "A" * 4096 + '");\nhttps://fixture.invalid/' + "path" * 512 + '\n<b>literal markup</b>\n  '
        ticket = dict(TICKETS[0], title="Title" * 512, description=literal,
                      category="CustomCategory" * 128, severity="UnexpectedSeverity" * 32,
                      status="UnknownStatus" * 128, created_at="Time" * 128, updated_at="Updated" * 128)
        self.tickets[:] = [ticket]
        self.sign_in()
        for widget in self.dialog.findChildren(WrappedLabel):
            if not (widget.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByKeyboard):
                self.assertEqual(widget.focusPolicy(), Qt.FocusPolicy.NoFocus)
        card = self.dialog.cards_layout.itemAt(0).widget()
        self.assertEqual(card.description_label.text(), literal)
        self.assertEqual(card.title_label.text(), ticket["title"])
        for size in ((880, 740), (520, 620), (380, 520), (360, 420), (880, 740)):
            self.dialog.resize(*size)
            pump()
            self.assertLessEqual(self.dialog.width(), size[0], size)
            self.assert_scroll_width(self.dialog.scroll)
            viewport = self.dialog.scroll.viewport()
            left = card.mapTo(viewport, QPoint(0, 0)).x()
            right = card.mapTo(viewport, QPoint(card.width(), 0)).x()
            self.assertGreaterEqual(left, 0, (size, card.objectName()))
            self.assertLessEqual(right, viewport.width(), (size, card.objectName()))
            for widget in (self.dialog.search_row, self.dialog.account_row, self.dialog.stats_grid):
                self.assertLessEqual(widget.width(), self.dialog.width(), (size, widget.objectName()))
            for widget in (card.title_label, card.description_label, card.metadata, card.severity_label):
                self.assert_wrapped_text(widget, fully_visible=False)
                self.assertLessEqual(widget.minimumSizeHint().width(), 2)
                self.assertLessEqual(widget.height(), widget.maximumHeight())
                self.assertGreater(widget.verticalScrollBar().maximum(), 0)
            self.assertLessEqual(card.height(), 720)
            for action in (card.edit_button, card.delete_button, card.status_cb):
                self.assertTrue(card.rect().contains(action.mapTo(card, action.rect().topLeft())), size)
                self.assertTrue(card.rect().contains(action.mapTo(card, action.rect().bottomRight())), size)
            self.assertLessEqual(card.status_cb.minimumSizeHint().width(), card.status_cb.maximumWidth())
            self.assertEqual(card.status_cb.currentText(), ticket["status"])
            self.assertEqual(card.status_cb.toolTip(), ticket["status"])
        cursor = card.description_label.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        card.description_label.setTextCursor(cursor)

        selected = cursor.selection().toPlainText()
        self.assertEqual(selected, literal)
        card.description_label.setFocus()
        QTest.keyClick(card.description_label, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
        pump()
        self.assertEqual(card.description_label.textCursor().position(), card.description_label.document().characterCount() - 1)
        self.assertEqual(card.description_label.verticalScrollBar().value(), card.description_label.verticalScrollBar().maximum())
        cursor = card.description_label.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        card.description_label.setTextCursor(cursor)
        displayed_document = card.description_label.document()
        measurement_document = card.description_label._measure
        for mode in ("light", "solarized_dark", "default"):
            self.dialog.apply_theme(mode)
            self.dialog.resize(380, 520)
            pump()
            self.assertEqual(card.description_label.textCursor().selection().toPlainText(), literal)
            self.assert_scroll_width(self.dialog.scroll)
            self.assert_wrapped_text(card.description_label, fully_visible=False)
            self.assertIs(card.description_label.document(), displayed_document)
            self.assertIs(card.description_label._measure, measurement_document)
            self.assertLessEqual(len(card.description_label._heights), 8)
        # Render a realistic long token while keeping title/actions visible.
        self.dialog.resize(880, 740)
        self.dialog._tickets = [dict(TICKETS[0], title="A long serial message and URL", description=literal)]
        self.dialog._render_tickets_list()
        pump()
        capture(self.dialog, "tickets-long-code-wide")
        self.dialog.resize(380, 520)
        pump()
        self.dialog.scroll.verticalScrollBar().setValue(self.dialog.cards_container.y())
        pump()
        capture(self.dialog, "tickets-long-code-compact")

    def test_half_laptop_dashboard_keeps_filters_together_and_short_dashboard_scrolls(self):
        self.sign_in()
        self.dialog.resize(683, 730)
        pump()
        filters = [self.dialog.filter_cb, self.dialog.category_filter, self.dialog.sort_cb]
        search = self.dialog.search_input
        tops = [control.mapTo(self.dialog, QPoint(0, 0)).y() for control in filters]
        self.assertLessEqual(max(tops) - min(tops), 1)
        lefts = [control.mapTo(self.dialog, QPoint(0, 0)).x() for control in filters]
        widths = [control.width() for control in filters]
        self.assertEqual(lefts[0], search.mapTo(self.dialog, QPoint(0, 0)).x())
        self.assertEqual(lefts[-1] + widths[-1], lefts[0] + search.width())
        self.assertLessEqual(max(widths) - min(widths), 1)
        self.assertEqual(lefts[1] - lefts[0] - widths[0], lefts[2] - lefts[1] - widths[1])
        for control in filters:
            self.assertEqual(control.height(), search.height())
            self.assertGreaterEqual(control.height(), control.minimumSizeHint().height())
        badges = (self.dialog.stat_total, self.dialog.stat_critical, self.dialog.stat_open,
                  self.dialog.stat_resolved)
        ribbon = self.dialog.stats_grid.parentWidget()
        paper = ribbon.rect().adjusted(10, 10, -17, -17)
        count_origins = []
        for badge in badges:
            self.assertTrue(paper.contains(badge.rect().translated(badge.mapTo(ribbon, QPoint()))))
            count = badge.findChild(QLabel, "val-label")
            count_origins.append(count.mapTo(ribbon, QPoint()).y())
        self.assertEqual(len(set(count_origins)), 1)
        self.assertGreaterEqual(self.dialog.scroll.viewport().height(), 300)
        capture(self.dialog, "tickets-half-laptop")
        self.dialog.resize(1040, 740)
        pump()
        self.assertEqual(
            len({control.mapTo(self.dialog, QPoint()).y() for control in [search, *filters]}), 1)
        capture(self.dialog, "tickets-wide-filters")
        self.dialog.resize(380, 420)
        pump()
        self.assertGreater(self.dialog.dashboard_scroll.verticalScrollBar().maximum(), 0)
        for badge in badges:
            self.assertGreaterEqual(badge.height(), 68)
        self.dialog.dashboard_scroll.ensureWidgetVisible(self.dialog.scroll)
        pump()
        self.assertGreaterEqual(self.dialog.scroll.viewport().height(), 200)
        capture(self.dialog, "tickets-short-scrolled")

    def test_long_edit_and_create_content_wraps_without_replacing_draft_widgets(self):
        self.sign_in()
        literal = '<b>literal</b>\nSerial.println("' + "x" * 8192 + '");\nhttps://fixture.invalid/' + "segment" * 256
        ticket = dict(TICKETS[0], title="LongTitle" * 512, category="LongCategory" * 256, description=literal)
        edit = portal.EditTicketDialog(ticket, self.service, self.dialog)
        self.addCleanup(edit.close)
        self.addCleanup(edit.deleteLater)
        show(edit, (380, 420))
        for size in ((680, 640), (380, 420), (360, 320)):
            edit.resize(*size)
            pump()
            # A native scaled monitor may cap the requested top-level width.
            # Retain strict wrapping/state checks inside that actual viewport.
            self.assertLessEqual(edit.width(), size[0])
            self.assert_scroll_width(edit.scroll)
            self.assert_wrapped_text(edit.txt_desc, fully_visible=False)
            self.assertEqual(edit.txt_title.text(), ticket["title"])
            self.assertEqual(edit.cb_category.currentText(), ticket["category"])
            self.assertEqual(edit.cb_category.toolTip(), ticket["category"])
            self.assertEqual(edit.txt_desc.toPlainText(), literal)
            self.assertLessEqual(edit.cb_category.minimumSizeHint().width(), 220)
        capture(edit, "edit-long-fields-compact")
        edit.scroll.ensureWidgetVisible(edit.txt_desc, 0, 0)
        pump()
        capture(edit, "edit-long-code-compact")
        edit.close()
        show(self.dialog)
        create = self.open_create()
        create.txt_title.setText(ticket["title"])
        create.txt_desc.setPlainText(literal)
        create.txt_desc.setFocus()
        cursor = create.txt_desc.textCursor()
        cursor.setPosition(10)
        cursor.setPosition(30, QTextCursor.MoveMode.KeepAnchor)
        create.txt_desc.setTextCursor(cursor)
        original = create.txt_desc
        for size in ((880, 740), (380, 520), (360, 420), (880, 740)):
            create.resize(*size)
            pump()
            self.assert_scroll_width(create.scroll)
            self.assert_wrapped_text(create.txt_desc, fully_visible=False)
            self.assertIs(create.txt_desc, original)
            self.assertEqual(create.txt_desc.toPlainText(), literal)
            self.assertEqual(create.txt_title.text(), ticket["title"])
            self.assertEqual(create.txt_desc.textCursor().anchor(), 10)
            self.assertEqual(create.txt_desc.textCursor().position(), 30)
            self.assertTrue(create.txt_desc.hasFocus())
        self.service.update_ticket.assert_not_called()
        self.service.create_ticket.assert_not_called()

    def test_wrapped_reading_widgets_keep_semantic_inks_and_keyboard_focus(self):
        self.sign_in()
        card = self.dialog.cards_layout.itemAt(0).widget()
        for mode in ("default", "light", "solarized_dark"):
            Theme.apply_theme(mode)
            APP.setStyleSheet(build_stylesheet(mode))
            self.dialog.apply_theme(mode)
            pump()
            colors = portal_colors(mode)
            for widget, token in ((card.title_label, "TEXT_BRIGHT"),
                                  (card.severity_label, "RED"),
                                  (card.description_label, "TEXT"),
                                  (card.metadata, "TEXT_DIM")):
                self.assertEqual(widget.palette().color(QPalette.ColorRole.Text).name(), colors[token], (mode, token))
            self.assertEqual(self.dialog.lbl_auth_error.palette().color(QPalette.ColorRole.Text).name(), "#141414")
            self.assertGreaterEqual(contrast_ratio("#141414", "#ff91d5"), 4.5)
            for action in (self.dialog.btn_diagnose, self.dialog.btn_auth_cloud):
                glyph = action.icon().pixmap(24, 24).toImage()
                self.assertTrue(any(glyph.pixelColor(x, y).alpha() > 128 and
                                    glyph.pixelColor(x, y).lightness() < 64
                                    for x in range(glyph.width()) for y in range(glyph.height())))
            self.assertEqual(self.dialog.access_label.focusPolicy(), Qt.FocusPolicy.NoFocus)
            self.assertEqual(card.description_label.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        # Reflow must not recreate the reading documents or their copied text.
        document = card.description_label.document()
        measurement = card.description_label._measure
        for width in (360, 460, 580, 880, 520, 380, 440, 640, 780, 880):
            self.dialog.resize(width, 620)
            pump()
            self.assertIs(card.description_label.document(), document)
            self.assertIs(card.description_label._measure, measurement)
            self.assertEqual(card.description_label.text(), TICKETS[0]["description"])
            self.assert_wrapped_text(card.description_label)
            self.assertLessEqual(len(card.description_label._heights), 8)

    def test_cached_non_string_metadata_still_renders_as_plain_text(self):
        # Cached ticket dictionaries are not guaranteed to normalize every field.
        for category in (None, 42):
            card = portal.TicketCard(dict(TICKETS[0], category=category), self.dialog.backdrop)
            self.assertEqual(card.metadata.text(), f"{category}\n{TICKETS[0]['created_at']}")
            self.assertIn(str(category), card.metadata.toolTip())
            card.deleteLater()

    def test_native_style_events_defer_measurement_and_preserve_literal_selection(self):
        self.sign_in()
        reading = self.dialog.cards_layout.itemAt(0).widget().description_label
        displayed = reading.document()
        measurement = reading._measure
        measured_font = measurement.defaultFont()
        measured_text = measurement.toPlainText()
        measured_width = measurement.textWidth()
        refreshes = []
        reading._measurement_refresh.timeout.connect(lambda: refreshes.append(True))
        literal = 'Serial.println("' + "A" * 4096 + '"); <literal>'
        reading.setText(literal)
        cursor = reading.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        reading.setTextCursor(cursor)
        reading.setStyleSheet("font-size: 15px; font-style: italic;")
        for _ in range(30):
            APP.sendEvent(reading, QEvent(QEvent.Type.FontChange))
            APP.sendEvent(reading, QEvent(QEvent.Type.StyleChange))
        # Nested Qt geometry requests must see the last complete measurement;
        # document mutations wait until native font/style dispatch has returned.
        self.assertTrue(reading._measurement_refresh.isActive())
        self.assertEqual(refreshes, [])
        self.assertEqual(measurement.defaultFont(), measured_font)
        self.assertEqual(measurement.toPlainText(), measured_text)
        reading.heightForWidth(reading.width() + 47)
        self.assertEqual(measurement.textWidth(), measured_width)
        pump()
        self.assertEqual(refreshes, [True])
        self.assertFalse(reading._measurement_refresh.isActive())
        self.assertIs(reading.document(), displayed)
        self.assertIs(reading._measure, measurement)
        self.assertEqual(measurement.defaultFont(), reading.font())
        self.assertEqual(measurement.toPlainText(), literal)
        self.assertEqual(reading.textCursor().selectedText(), literal)
        self.assert_wrapped_text(reading, fully_visible=False)
        reading.copy()
        self.assertEqual(APP.clipboard().text(), literal)

    def test_login_keyboard_mask_and_lock(self):
        self.dialog.stack.setCurrentWidget(self.dialog.auth_page)
        self.assertTrue(self.dialog.auth_brand.renderer.isValid())
        self.assertTrue(self.dialog.auth_trace.renderer.isValid())
        self.assertFalse(self.dialog.btn_unlock.icon().isNull())
        self.assertFalse(self.dialog.btn_toggle_eye.icon().isNull())
        capture(self.dialog, "login-default")
        self.dialog.txt_auth_email.setFocus()
        QTest.keyClick(self.dialog.txt_auth_email, Qt.Key.Key_Return)
        self.assertTrue(self.dialog.txt_auth_pwd.hasFocus())
        self.dialog.txt_auth_pwd.setText("fixture-only")
        self.dialog.btn_toggle_eye.click()
        self.assertEqual(self.dialog.txt_auth_pwd.echoMode(), QLineEdit.EchoMode.Normal)
        QTest.keyClick(self.dialog.txt_auth_pwd, Qt.Key.Key_Return)
        settle(self.dialog)
        self.service.authenticate.assert_called_once_with("developer@example.com", "fixture-only",
                                                          keep_signed_in=False)
        self.assertEqual(self.dialog.stack.currentIndex(), 1)
        self.assertEqual(self.dialog.txt_auth_pwd.text(), "")
        self.assertEqual(self.dialog.txt_auth_pwd.echoMode(), QLineEdit.EchoMode.Password)
        self.dialog._do_lock()
        settle(self.dialog)
        self.assertEqual(self.dialog.stack.currentIndex(), 2)
        self.service.sign_out.assert_called_once()
        self.service.authenticate.reset_mock()
        self.dialog.txt_auth_email.setFocus()
        self.dialog.txt_auth_pwd.setText("fixture-only")
        QTest.keyClick(self.dialog.txt_auth_email, Qt.Key.Key_Return)
        settle(self.dialog)
        self.service.authenticate.assert_called_once_with("developer@example.com", "fixture-only",
                                                          keep_signed_in=False)

    def test_deleting_a_ticket_removes_only_its_card_without_a_blink(self):
        self.sign_in()
        cards = {self.dialog.cards_layout.itemAt(index).widget().ticket["id"]: self.dialog.cards_layout.itemAt(index).widget()
                 for index in range(self.dialog.cards_layout.count())
                 if isinstance(self.dialog.cards_layout.itemAt(index).widget(), portal.TicketCard)}
        self.assertEqual(set(cards), {"fixture-1", "fixture-2", "fixture-3"})
        disabled = []
        original = self.dialog.cards_container.setEnabled
        self.dialog.cards_container.setEnabled = lambda value: (disabled.append(value), original(value))
        with patch.object(portal, "_portal_message", side_effect=lambda *args, **kwargs:
                          kwargs["on_finished"](int(QMessageBox.StandardButton.Yes))):
            cards["fixture-2"].delete_button.click()
            settle(self.dialog)
        self.service.delete_ticket.assert_called_once_with("fixture-2")
        remaining = [self.dialog.cards_layout.itemAt(index).widget()
                     for index in range(self.dialog.cards_layout.count())]
        remaining = [card for card in remaining if isinstance(card, portal.TicketCard)]
        # The surviving cards are the very same widgets, in the same order:
        # nothing was rebuilt, neither locally nor after the service replied.
        self.assertEqual([card.ticket["id"] for card in remaining], ["fixture-1", "fixture-3"])
        self.assertIs(remaining[0], cards["fixture-1"])
        self.assertIs(remaining[1], cards["fixture-3"])
        live_cards = [card for card in self.dialog.cards_container.findChildren(portal.TicketCard)
                      if not card.isHidden()]
        self.assertEqual(set(map(id, live_cards)), {id(cards["fixture-1"]), id(cards["fixture-3"])},
                         "Deleting one ticket recreated other cards")
        self.assertNotIn(False, disabled, "Deleting greyed out the whole ticket list")
        self.assertTrue(self.dialog.btn_new.isEnabled())
        self.assertEqual(self.dialog.stat_total.findChild(QLabel, "val-label").text(), "2")
        # A live refresh that started before the deletion cannot bring the card back.
        started = (self.dialog._live_generation, self.dialog._tickets_generation - 1)
        self.dialog._live_loaded(("live", copy.deepcopy(TICKETS), ""), started)
        self.assertEqual(len([w for w in (self.dialog.cards_layout.itemAt(i).widget()
                                          for i in range(self.dialog.cards_layout.count()))
                              if isinstance(w, portal.TicketCard)]), 2)

    def test_new_ticket_does_not_add_a_card_until_creation_completes_and_cancel_adds_nothing(self):
        self.sign_in()
        cards = tuple(self.dialog.cards_container.findChildren(portal.TicketCard))
        snapshot = copy.deepcopy(self.dialog._tickets)
        create = self.open_create()
        self.assertEqual(tuple(self.dialog.cards_container.findChildren(portal.TicketCard)), cards)
        self.assertEqual(self.dialog.scroll.findChildren(portal.TicketFields), [])
        self.assertEqual(self.dialog._tickets, snapshot)
        create.txt_title.setText("Cancelled draft")
        create.btn_cancel.click()
        settle(create)
        self.service.create_ticket.assert_not_called()
        self.assertEqual(self.dialog._tickets, snapshot)
        create = self.open_create()
        self.service.create_ticket.return_value = {}
        create.txt_title.setText("Failed draft")
        create.txt_desc.setPlainText("Keep these notes")
        with patch.object(portal, "_portal_message") as warning:
            create.btn_save.click()
            settle(create)
        warning.assert_called_once()
        self.assertTrue(create.isVisible())
        self.assertEqual(create.txt_title.text(), "Failed draft")
        self.assertEqual(create.txt_desc.toPlainText(), "Keep these notes")
        self.assertEqual(self.dialog._tickets, snapshot)
        create.btn_cancel.click()
        self.service.create_ticket.reset_mock()
        create = self.open_create()
        created = dict(TICKETS[0], id="new-fixture", title="Confirmed ticket")
        release = Event()
        self.addCleanup(release.set)
        def save(**_kwargs):
            if not release.wait(3):
                raise AssertionError("The fixture did not release creation")
            self.tickets.insert(0, created)
            return created
        self.service.create_ticket.side_effect = save
        create.txt_title.setText(created["title"])
        create.btn_save.click()
        self.assertTrue(create._task_name)
        create._do_save()  # A repeated keyboard submission cannot queue a duplicate.
        self.assertEqual(self.dialog._tickets, snapshot)
        self.assertEqual(tuple(self.dialog.cards_container.findChildren(portal.TicketCard)), cards)
        release.set()
        settle(create)
        settle(self.dialog)
        self.service.create_ticket.assert_called_once()
        self.assertEqual([ticket["id"] for ticket in self.dialog._tickets],
                         ["new-fixture", "fixture-1", "fixture-2", "fixture-3"])

    def test_failed_deletion_restores_the_card_and_reports_it(self):
        self.sign_in()
        self.service.delete_ticket.side_effect = None
        self.service.delete_ticket.return_value = False
        with patch.object(portal, "_portal_message") as warning:
            self.dialog._on_ticket_deleted("fixture-2")
            settle(self.dialog)
        warning.assert_called_once()
        self.assertIn("fixture-2", [ticket["id"] for ticket in self.dialog._tickets])
        self.assertEqual(self.dialog.stat_total.findChild(QLabel, "val-label").text(), "3")

    def test_delete_confirmation_is_nonblocking_and_only_yes_deletes(self):
        self.sign_in()
        card = self.dialog.cards_layout.itemAt(0).widget()
        card._on_delete()
        box = APP.activeModalWidget()
        self.assertIsInstance(box, QMessageBox)
        self.assertEqual(box.windowModality(), Qt.WindowModality.WindowModal)
        self.service.delete_ticket.assert_not_called()
        box.button(QMessageBox.StandardButton.No).click()
        pump()
        self.service.delete_ticket.assert_not_called()
        card._on_delete()
        box = APP.activeModalWidget()
        box.button(QMessageBox.StandardButton.Yes).click()
        settle(self.dialog)
        self.service.delete_ticket.assert_called_once_with(card._ticket_id)

    def test_search_filter_create_edit_and_delete_routes(self):
        self.sign_in()
        self.assertEqual(self.dialog.stat_total.findChild(QLabel, "val-label").text(), "3")
        self.dialog.search_input.setText("serial")
        pump()
        self.assertEqual(self.dialog.cards_layout.count(), 2)
        card = self.dialog.cards_layout.itemAt(0).widget()
        self.assertEqual(card.ticket["id"], "fixture-2")
        card.status_cb.setCurrentText("Resolved")
        settle(self.dialog)
        self.service.update_ticket.assert_called_with("fixture-2", {"status": "Resolved"})
        self.assertEqual(card.ticket["status"], "Resolved")
        card = self.dialog.cards_layout.itemAt(0).widget()
        with patch.object(portal, "_portal_message", side_effect=lambda *args, **kwargs:
                          kwargs["on_finished"](int(QMessageBox.StandardButton.Yes))):
            card.delete_button.click()
        settle(self.dialog)
        self.service.delete_ticket.assert_called_once_with("fixture-2")
        self.dialog.search_input.clear()
        self.dialog.filter_cb.setCurrentText("Resolved")
        self.assertEqual(self.dialog.cards_layout.itemAt(0).widget().ticket["id"], "fixture-3")
        create = self.open_create()
        create.txt_title.setText("Preserve draft")
        create.txt_desc.setPlainText("Reproduction steps\\nFixture notes")
        create.cb_category.setCurrentText("Serial Monitor")
        create.btn_save.click()
        settle(create)
        settle(self.dialog)
        self.service.create_ticket.assert_called_once_with(
            title="Preserve draft", category="Serial Monitor", severity="Medium",
            description="Reproduction steps\\nFixture notes", status="Open")
        self.assertEqual(create.result(), QDialog.DialogCode.Accepted)
        ticket = dict(TICKETS[0], category="Custom category", title="<plain title>")
        edit = portal.EditTicketDialog(ticket, self.service, self.dialog)
        show(edit)
        self.assertEqual(edit.cb_category.currentText(), "Custom category")
        self.assertEqual(edit.txt_title.text(), "<plain title>")
        edit.txt_desc.setPlainText("Updated notes")
        QTest.keyClick(edit.txt_desc, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        settle(edit)
        self.service.update_ticket.assert_called_with("fixture-1", {
            "title": "<plain title>", "category": "Custom category", "severity": "Critical",
            "status": "Open", "description": "Updated notes"})
        self.assertEqual(edit.result(), QDialog.DialogCode.Accepted)
        edit.deleteLater()

    def test_theme_preserves_drafts_focus_and_static_card_cache(self):
        self.sign_in()
        create = self.open_create()
        create.txt_title.setText("Unfinished report")
        create.txt_desc.setPlainText("Keep these notes")
        create.txt_title.setFocus()
        for mode in ("light", "solarized_dark", "default"):
            Theme.apply_theme(mode)
            APP.setStyleSheet(build_stylesheet(mode))
            self.dialog.apply_theme(mode)
            pump()
            self.assertEqual(create.txt_title.text(), "Unfinished report")
            self.assertEqual(create.txt_desc.toPlainText(), "Keep these notes")
            self.assertTrue(create.txt_title.hasFocus())
            self.assertTrue(create.isVisible())
            card = create.fields.parentWidget()
            card.grab()
            cached = card._cached_surface
            card.grab()
            self.assertIs(card._cached_surface, cached)
        self.assertIsNone(self.dialog.auth_card.graphicsEffect())

    def test_cloud_connection_is_fixed_and_retry_keeps_local_access_controls(self):
        cloud = portal.FirebaseSettingsDialog(self.service, self.dialog, config={
            "firebase_database_url": "https://stored-secret.firebasedatabase.app/",
            "firebase_api_key": "stored-secret-key",
        })
        show(cloud, (500, 360))
        self.assertFalse(hasattr(cloud, "db_input"))
        self.assertFalse(hasattr(cloud, "key_input"))
        self.assertFalse(hasattr(cloud, "save_button"))
        cloud._run_test()
        settle(cloud)
        self.assertTrue(cloud.test_button.isEnabled())
        self.assertTrue(cloud.local_save.isEnabled())
        self.assertTrue(cloud.isVisible())
        cloud.deleteLater()


    def test_connection_status_is_independent_from_package_offline_mode(self):
        self.dialog._config.update(use_firebase=True, firebase_database_url="https://fixture.invalid", firebase_api_key="fixture-key")
        with patch("src.modules.offline_runtime.network_access_disabled", return_value=True) as mode:
            self.dialog._update_cloud_badge()
            self.assertEqual(self.dialog.cloud_badge.text(), "Online")
            self.assertNotIn("Offline", self.dialog.connection_note.text())
            self.assertTrue(self.dialog.connection_note.isHidden())
            self.dialog._cloud_authenticated = True
            self.dialog._update_cloud_badge()
            self.assertEqual(self.dialog.cloud_badge.text(), "Signed in")
            mode.assert_not_called()
        self.dialog.stack.setCurrentWidget(self.dialog.auth_page)
        message = "The cloud connection timed out. Try again."
        self.service.authenticate.return_value = (False, message)
        self.dialog.txt_auth_pwd.setText(" fixture-only ")
        self.dialog._do_authenticate()
        settle(self.dialog)
        self.service.authenticate.assert_called_once_with("developer@example.com", " fixture-only ",
                                                          keep_signed_in=False)
        self.assertEqual(self.dialog.stack.currentIndex(), 2)
        self.assertEqual(self.dialog.lbl_auth_error.text(), message)
        self.assertFalse(self.dialog.lbl_auth_error.isHidden())

    def test_five_logo_clicks_open_ticket_portal_offline_and_six_do_not(self):
        backend = SimpleNamespace(
            is_busy=True, active_operation=None, _current_op_phase=None,
            current_board="", current_port="",
        )
        toolbar = PrimaryToolbar(backend)
        self.addCleanup(toolbar.deleteLater)
        owner_dialog = Mock()
        owner_dialog.isVisible.return_value = False
        with patch.object(portal, "OwnerTicketDialog", return_value=owner_dialog) as create_dialog:
            for _ in range(5):
                QTest.mouseClick(toolbar.logo, Qt.MouseButton.LeftButton)
            self.settle_logo_gesture(toolbar)
            create_dialog.assert_called_once_with(backend=backend, parent=toolbar)
            owner_dialog.show.assert_called_once()
            owner_dialog.raise_.assert_called_once()
            owner_dialog.activateWindow.assert_called_once()

        with patch.object(toolbar, "_open_owner_ticket_dialog") as open_portal:
            for _ in range(6):
                QTest.mouseClick(toolbar.logo, Qt.MouseButton.LeftButton)
            self.settle_logo_gesture(toolbar)
            open_portal.assert_not_called()

    def test_real_five_click_gesture_constructs_the_login(self):
        backend = SimpleNamespace(is_busy=False, active_operation=None, _current_op_phase=None,
                                  current_board="", current_port="")
        toolbar = PrimaryToolbar(backend)
        self.addCleanup(toolbar.deleteLater)
        real_dialog = portal.OwnerTicketDialog

        def construct(**kwargs):
            dialog = real_dialog(**kwargs)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            self.addCleanup(dialog.deleteLater)
            self.addCleanup(dialog.close)
            return dialog

        with patch.object(portal, "OwnerTicketDialog", side_effect=construct) as created:
            for _ in range(5):
                QTest.mouseClick(toolbar.logo, Qt.MouseButton.LeftButton)
            self.settle_logo_gesture(toolbar)
            created.assert_called_once()
        settle(toolbar._owner_dialog)
        self.assertIsInstance(toolbar._owner_dialog, real_dialog)
        self.assertTrue(toolbar._owner_dialog.isVisible())
        self.assertEqual(toolbar._owner_dialog.stack.currentIndex(), 2)
        self.assertEqual(toolbar._owner_dialog.stack.currentWidget(), toolbar._owner_dialog.auth_page)
        self.assertTrue(toolbar._owner_dialog.btn_unlock.isEnabled())

    def test_logo_counts_double_click_releases_once_and_ignores_incomplete_clicks(self):
        logo = _DeveloperLogoLabel("Fixture logo")
        self.addCleanup(logo.deleteLater)
        self.addCleanup(logo.close)
        show(logo, (220, 40))
        activated = Mock()
        logo.clicked.connect(activated)
        QTest.mouseClick(logo, Qt.MouseButton.LeftButton)
        QTest.mouseDClick(logo, Qt.MouseButton.LeftButton)
        QTest.mouseRelease(logo, Qt.MouseButton.LeftButton)
        self.assertEqual(activated.call_count, 2)
        QTest.mouseRelease(logo, Qt.MouseButton.LeftButton)
        QTest.mouseClick(logo, Qt.MouseButton.RightButton)
        QTest.mousePress(logo, Qt.MouseButton.LeftButton)
        QTest.mouseRelease(logo, Qt.MouseButton.LeftButton, pos=QPoint(-20, -20))
        self.assertEqual(activated.call_count, 2)

    def test_portal_and_all_its_forms_leave_the_sketch_window_accessible(self):
        workspace = QDialog()
        self.addCleanup(workspace.deleteLater)
        self.addCleanup(workspace.close)
        source = QLineEdit(workspace)
        source.setGeometry(20, 20, 240, 40)
        show(workspace, (360, 180))
        backend = SimpleNamespace(is_busy=False, active_operation=None, _current_op_phase=None,
                                  current_board="", current_port="")
        dialog = portal.OwnerTicketDialog(backend=backend, parent=workspace)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        show(dialog)
        settle(dialog)
        self.assertIsNone(dialog.parentWidget())
        self.assertIsNone(dialog.windowHandle().transientParent())
        self.assertEqual(dialog.windowType(), Qt.WindowType.Window)
        self.assertEqual(dialog.windowModality(), Qt.WindowModality.NonModal)
        self.assertIsNone(APP.activeModalWidget())

        def workspace_input(text):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                APP.setActiveWindow(workspace)
            source.setFocus()
            QTest.mouseClick(source, Qt.MouseButton.LeftButton)
            QTest.keyClicks(source, text)
            self.assertTrue(workspace.isEnabled())
            self.assertEqual(source.text(), text)
            source.clear()

        workspace_input("portal open")
        forms = [
            lambda: dialog._open_create_ticket_modal(),
            lambda: dialog._open_edit_ticket_modal(dict(TICKETS[0])),
            lambda: dialog._open_cloud_settings_modal(),
        ]
        for open_form in forms:
            form = open_form()
            self.assertIsNotNone(form)
            show(form)
            self.assertEqual(form.windowModality(), Qt.WindowModality.WindowModal)
            self.assertIs(form.windowHandle().transientParent(), dialog.windowHandle())
            self.assertIs(APP.activeModalWidget(), form)
            workspace_input("form open")
            form.reject()
            pump()
            settle(dialog)

        def inspect_notice(box):
            self.assertEqual(box.windowModality(), Qt.WindowModality.WindowModal)
            self.assertIs(box.parentWidget(), dialog)
            self.assertTrue(box.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen))
            workspace_input("notice open")
            box.close()
        with patch.object(QMessageBox, "open", new=inspect_notice):
            portal._portal_message(dialog, "Fixture error", "Retain access to the sketch")

    def test_toolbar_reuses_a_closed_portal_and_recreates_only_a_destroyed_one(self):
        toolbar = PrimaryToolbar(None)
        self.addCleanup(toolbar.deleteLater)
        dialog = Mock()
        dialog.isMinimized.return_value = False
        dialog.isVisible.return_value = False
        toolbar._owner_dialog = dialog
        with patch.object(portal, "OwnerTicketDialog") as create:
            toolbar._open_owner_ticket_dialog()
        create.assert_not_called()
        dialog.show.assert_called_once()
        dialog.showNormal.assert_not_called()
        dialog.auto_refresh.assert_called_once()
        dialog.isVisible.return_value = True
        toolbar._open_owner_ticket_dialog()
        dialog.showNormal.assert_not_called()  # A visible maximized portal stays maximized.
        dialog.isMinimized.return_value = True
        toolbar._open_owner_ticket_dialog()
        dialog.showNormal.assert_called_once()
        toolbar._owner_dialog_destroyed()
        self.assertIsNone(toolbar._owner_dialog)

    def test_workspace_destruction_closes_its_independent_portal(self):
        workspace = QDialog()
        dialog = portal.OwnerTicketDialog(parent=workspace)
        show(dialog)
        settle(dialog)
        destroyed = Mock()
        dialog.destroyed.connect(destroyed)
        with patch.object(dialog, "close", wraps=dialog.close) as close:
            workspace.deleteLater()
            QCoreApplication.sendPostedEvents(workspace, QEvent.Type.DeferredDelete)
            close.assert_called_once()
            self.assertFalse(dialog.isVisible())
        QCoreApplication.sendPostedEvents(dialog, QEvent.Type.DeferredDelete)
        destroyed.assert_called_once()

    def test_owner_can_close_during_a_portal_request_and_its_notice(self):
        workspace = QDialog()
        dialog = portal.OwnerTicketDialog(parent=workspace)
        show(dialog)
        settle(dialog)
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        def authenticate(*args, **kwargs):
            entered.set()
            if not release.wait(4):
                raise AssertionError("Fixture did not finish the request")
            return True, "Fixture sign-in completed"
        with patch.object(self.service, "authenticate", side_effect=authenticate):
            dialog.txt_auth_pwd.setText("fixture-only")
            dialog._do_authenticate()
            self.assertTrue(entered.wait(2))
            notice = portal._portal_message(dialog, "Fixture", "An owned background request is running")
            self.assertTrue(notice.isVisible())
            ended = Mock()
            dialog.destroyed.connect(ended)
            workspace.deleteLater()
            QCoreApplication.sendPostedEvents(workspace, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(dialog, QEvent.Type.DeferredDelete)
            ended.assert_called_once()
            release.set()
            deadline = time.monotonic() + 3
            while portal._SERVICE_TASKS and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertFalse(portal._SERVICE_TASKS)

    def test_repair_is_offered_for_missing_runtime_and_never_for_source_import_errors(self):
        runtime = ModuleNotFoundError("No module named 'PySide6.QtSvg'", name="PySide6.QtSvg")
        source = ImportError("cannot import name 'QRectF' from 'PySide6.QtGui'", name="PySide6.QtGui")
        self.assertTrue(bootstrap_can_repair(runtime))
        self.assertTrue(bootstrap_can_repair(ImportError("DLL load failed while importing QtGui", name="PySide6.QtGui")))
        self.assertFalse(bootstrap_can_repair(source))
        self.assertFalse(bootstrap_can_repair(ModuleNotFoundError("No module named 'main.missing'", name="main.missing")))
        self.assertFalse(bootstrap_can_repair(OSError("Access denied to a sketch file")))
        toolbar = PrimaryToolbar(None)
        self.addCleanup(toolbar.deleteLater)
        toolbar.restart_for_runtime_repair = Mock()
        for error, repairable in ((source, False), (runtime, True)):
            with self.subTest(repairable=repairable):
                buttons = {}
                def add_button(text, role):
                    buttons[text] = Mock()
                    return buttons[text]
                box = Mock()
                box.addButton.side_effect = add_button
                box.clickedButton.side_effect = lambda: buttons.get("Repair and restart")
                with patch.object(toolbar_module, "QMessageBox", return_value=box):
                    toolbar._show_owner_ticket_error(error)
                self.assertEqual("Repair and restart" in buttons, repairable)
                box.setDetailedText.assert_called_once_with(str(error))
                box.deleteLater.assert_called_once()
        toolbar.restart_for_runtime_repair.assert_called_once()

    def test_ticket_sort_choices_ignore_status_and_severity_and_keep_filters(self):
        self.sign_in()
        self.dialog._tickets = copy.deepcopy(TICKETS)
        self.dialog._tickets[2]['updated_at'] = '2026-11-10 10:00'
        for order, ids in (('Newest first',['fixture-1','fixture-2','fixture-3']),
                           ('Oldest first',['fixture-3','fixture-2','fixture-1']),
                           ('Recently updated',['fixture-3','fixture-1','fixture-2'])):
            self.dialog.sort_cb.setCurrentText(order)
            self.dialog._render_tickets_list(); pump()
            cards=[self.dialog.cards_layout.itemAt(index).widget() for index in range(self.dialog.cards_layout.count())]
            self.assertEqual([card.ticket['id'] for card in cards if isinstance(card,portal.TicketCard)],ids)
        self.dialog.search_input.setText('monitor'); pump()
        self.assertEqual(self.dialog.sort_cb.currentText(),'Recently updated')

    def test_create_and_edit_spinner_geometry_severity_and_category_removal_keep_drafts(self):
        self.sign_in()
        custom='Fixture custom category'
        for dialog in (portal.CreateTicketDialog(parent=self.dialog,service=self.service,categories=[*portal.CATEGORIES,custom]),
                       portal.EditTicketDialog(ticket=TICKETS[0],service=self.service,parent=self.dialog,categories=[*portal.CATEGORIES,custom])):
            self.addCleanup(dialog.deleteLater); self.addCleanup(dialog.close)
            show(dialog)
            fields=dialog.fields
            fields.title.setText('Retained title'); fields.description.setPlainText('Retained notes')
            fields.category.setCurrentText(custom)
            # Progress spins inside the Save button, in place of its icon: no
            # separate slot between Cancel and Save, and nothing moves.
            from main.qt.circular_spinner import ButtonSpinner, CircularSpinner
            self.assertIsInstance(dialog.spinner, ButtonSpinner)
            self.assertFalse([child for child in dialog.backdrop.findChildren(CircularSpinner) if child.isVisible()])
            idle_icon = dialog.btn_save.icon().cacheKey()
            save_rect, cancel_rect = dialog.btn_save.geometry(), dialog.btn_cancel.geometry()
            for busy in (True,False,True,False):
                dialog._set_busy(busy); pump()
                self.assertEqual(dialog.btn_save.geometry(), save_rect, "Saving moved or resized its button")
                self.assertEqual(dialog.btn_cancel.geometry(), cancel_rect)
                self.assertEqual(dialog.spinner.is_busy(), busy)
                if busy:
                    self.assertNotEqual(dialog.btn_save.icon().cacheKey(), idle_icon)
                    before = dialog.btn_save.icon().cacheKey()
                    deadline = time.monotonic() + 1
                    while dialog.btn_save.icon().cacheKey() == before and time.monotonic() < deadline:
                        pump(); time.sleep(.01)
                    self.assertNotEqual(dialog.btn_save.icon().cacheKey(), before, "The spinner did not turn")
                    capture(dialog,'input-update-'+dialog.objectName()+'-busy')
                else:
                    self.assertEqual(dialog.btn_save.icon().cacheKey(), idle_icon, "The Save icon was not restored")
            self.service.remove_ticket_category.return_value=(False,'Reassign existing tickets first',list(dialog.categories))
            fields.btn_remove_category.click(); settle(dialog)
            self.assertEqual(fields.category.currentText(),custom)
            self.service.remove_ticket_category.return_value=(True,'Category removed',list(portal.CATEGORIES))
            fields.btn_remove_category.click(); settle(dialog)
            self.assertEqual(fields.category.findText(custom),-1)
            self.assertEqual(fields.title.text(),'Retained title')
            self.assertEqual(fields.description.toPlainText(),'Retained notes')
            dialog.close()
        card=self.dialog.cards_layout.itemAt(0).widget()
        self.assertEqual(card.severity_label.alignment(),Qt.AlignmentFlag.AlignHCenter)
        self.assertLessEqual(abs(card.severity_label.geometry().center().y()-card.status_cb.geometry().center().y()),2)

    def test_category_creation_preserves_draft_and_filters_snapshot_categories(self):
        self.sign_in()
        create = self.open_create()
        fields = create.fields
        fields.title.setText("Keep my title")
        fields.description.setPlainText("Keep my notes")
        category = "Bluetooth / BLE"
        def add_category(value):
            self.assertIsNot(QThread.currentThread(), APP.thread())
            return True, "Category saved", self.dialog._category_options() + [value]
        self.service.add_ticket_category.side_effect = add_category
        fields.category_input.setText(category)
        fields.btn_add_category.click()
        settle(create)
        self.service.add_ticket_category.assert_called_once_with(category)
        self.assertEqual(fields.category.currentText(), category)
        self.assertEqual(fields.category_input.text(), "")
        self.assertEqual(fields.title.text(), "Keep my title")
        self.assertEqual(fields.description.toPlainText(), "Keep my notes")
        self.assertGreaterEqual(self.dialog.category_filter.findText(category), 0)
        ticket = dict(TICKETS[0], category="Snapshot only")
        self.dialog._tickets = [ticket, TICKETS[1]]
        self.dialog._sync_category_options()
        self.dialog.category_filter.setCurrentText("Snapshot only")
        self.assertEqual(self.dialog.cards_layout.itemAt(0).widget().ticket["category"], "Snapshot only")
        self.service.add_ticket_category.side_effect = None
        self.service.add_ticket_category.return_value = (False, "Category could not be saved", self.dialog._category_options())
        fields.category_input.setText("Unsaved category")
        fields.btn_add_category.click()
        settle(create)
        self.assertEqual(fields.category_input.text(), "Unsaved category")
        self.assertEqual(fields.title.text(), "Keep my title")

    def test_category_feedback_keeps_create_and_edit_classifications_aligned(self):
        self.sign_in()
        create = self.open_create()
        edit = portal.EditTicketDialog(TICKETS[0], self.service, self.dialog)
        self.addCleanup(edit.close)
        self.addCleanup(edit.deleteLater)
        show(edit)
        messages = (("", "muted"), ("Enter a category name first.", "warn"),
                    ("Category saved.", "ok"),
                    ("The category could not be saved. Your draft is still here. " * 5, "fail"))
        for name, window, fields, scroll in (
                ("create", create, create.fields, create.scroll),
                ("edit", edit, edit.fields, edit.scroll)):
            show(window)
            fields.title.setText("Keep this draft")
            fields.description.setPlainText("Keep these investigation notes")
            fields.category_input.setText("New category draft")
            controls = (fields.category, fields.severity, fields.status)
            original_widgets = tuple(fields.classifications._widgets)
            for mode in ("default", "light", "solarized_dark"):
                Theme.apply_theme(mode)
                APP.setStyleSheet(build_stylesheet(mode))
                window.apply_theme(mode)
                for size in ((880, 740), (600, 520), (380, 420), (880, 740)):
                    window.resize(*size)
                    pump()
                    fields.category_input.setFocus()
                    for message, tone in messages:
                        fields.show_category_feedback(message, tone)
                        pump()
                        self.assert_scroll_width(scroll)
                        captions, positions = {}, {}
                        for index, (box, control) in enumerate(zip(original_widgets, controls)):
                            caption = box.layout().itemAt(0).widget()
                            row = index // fields.classifications._columns
                            caption_y = caption.mapTo(fields.classifications, QPoint()).y()
                            control_y = control.mapTo(fields.classifications, QPoint()).y()
                            self.assertLessEqual(abs(caption_y - captions.setdefault(row, caption_y)), 1,
                                                 (name, mode, size, message, "captions"))
                            self.assertLessEqual(abs(control_y - positions.setdefault(row, control_y)), 1,
                                                 (name, mode, size, message, "controls"))
                            control_pos = control.mapTo(box, QPoint())
                            gap = control_pos.y() - (caption.y() + caption.height())
                            self.assertLessEqual(abs(gap - box.layout().spacing()), 1)
                            self.assertTrue(box.rect().contains(QRect(control_pos, control.size())))
                        if message:
                            self.assert_wrapped_text(fields.category_feedback)
                            self.assertGreaterEqual(fields.category_feedback.y(),
                                                    fields.classifications.geometry().bottom())
                        self.assertEqual(fields.title.text(), "Keep this draft")
                        self.assertEqual(fields.description.toPlainText(), "Keep these investigation notes")
                        self.assertEqual(fields.category_input.text(), "New category draft")
                        self.assertEqual(tuple(fields.classifications._widgets), original_widgets)
                        self.assertTrue(fields.category_input.hasFocus())
                    # Exercise the real empty-category validation route as well.
                    fields.category_input.clear()
                    fields.btn_add_category.click()
                    pump()
                    self.assertIn("Enter a category", fields.category_feedback.text())
                    self.reveal_full_widget(scroll, fields.category_feedback)
                    self.assertTrue(scroll.viewport().rect().contains(QRect(
                        fields.category_feedback.mapTo(scroll.viewport(), QPoint()),
                        fields.category_feedback.size())),
                        (name, mode, size, fields.category_feedback.size(),
                         fields.category_feedback.mapTo(scroll.viewport(), QPoint()), scroll.viewport().size()))
                    capture(window, f"{name}-validation-{mode}-{size[0]}")
                    fields.category_input.setText("New category draft")

    def test_login_and_connection_feedback_fit_without_clipping_actions(self):
        self.dialog.stack.setCurrentWidget(self.dialog.auth_page)
        cloud = portal.FirebaseSettingsDialog(self.service, self.dialog)
        self.addCleanup(cloud.close)
        self.addCleanup(cloud.deleteLater)
        show(cloud)
        for mode in ("default", "light", "solarized_dark"):
            Theme.apply_theme(mode)
            APP.setStyleSheet(build_stylesheet(mode))
            self.dialog.apply_theme(mode)
            cloud.apply_theme(mode)
            # The smallest size with room for the window's own title bar above it.
            for size in ((590, 580), (380, 420), (360, 354)):
                self.dialog.resize(*size)
                cloud.resize(*size)
                self.dialog.lbl_auth_error.setText("Sign-in could not finish. Your access key is unchanged. " * 4)
                self.dialog.lbl_auth_error.show()
                cloud._show_feedback("Connection could not be verified. Check the endpoint and retry. " * 4, "fail")
                pump()
                for window, scroll, feedback, action, name in (
                        (self.dialog, self.dialog.auth_scroll, self.dialog.lbl_auth_error,
                         self.dialog.btn_unlock, "login"),
                        (cloud, cloud.scroll, cloud.feedback, cloud.test_button, "connection")):
                    self.assert_scroll_width(scroll)
                    self.assert_wrapped_text(feedback)
                    self.reveal_full_widget(scroll, feedback)
                    self.assertTrue(scroll.viewport().rect().contains(QRect(
                        feedback.mapTo(scroll.viewport(), QPoint()), feedback.size())),
                        (name, mode, size, feedback.size(), feedback.mapTo(scroll.viewport(), QPoint()),
                         scroll.viewport().size()))
                    capture(window, f"{name}-feedback-{mode}-{size[0]}")
                    scroll.ensureWidgetVisible(action, 0, 0)
                    pump()
                    self.assertTrue(scroll.viewport().rect().contains(QRect(
                        action.mapTo(scroll.viewport(), QPoint()), action.size())))
                self.assertTrue(cloud.rect().contains(QRect(
                    cloud.close_button.mapTo(cloud, QPoint()), cloud.close_button.size())))

    def test_cloud_diagnosis_is_async_and_never_claims_sign_in(self):
        self.dialog.stack.setCurrentWidget(self.dialog.auth_page)
        self.dialog._config.update(use_firebase=True, firebase_database_url="https://fixture.firebasedatabase.app/", firebase_api_key="fixture-key")
        started, release = Event(), Event()
        self.addCleanup(release.set)
        def diagnose():
            self.assertIsNot(QThread.currentThread(), APP.thread())
            started.set()
            self.assertTrue(release.wait(2))
            return True, "Database endpoint reached; account access has not been verified."
        self.service.check_connection.side_effect = diagnose
        self.dialog._diagnose_cloud()
        self.assertTrue(started.wait(.5))
        QTest.qWait(60)
        self.assertEqual(self.dialog._task_name, "diagnose")
        self.assertFalse(self.dialog.btn_diagnose.isEnabled())
        self.dialog.txt_auth_email.setText("still-responsive@example.com")
        release.set()
        settle(self.dialog)
        self.assertEqual(self.dialog.cloud_badge.text(), "Online")
        self.assertIn("Sign in", self.dialog.connection_note.text())
        self.service.authenticate.assert_not_called()
        self.service.check_connection.side_effect = None
        self.service.check_connection.return_value = (False, "The database endpoint timed out.")
        self.dialog._diagnose_cloud()
        settle(self.dialog)
        self.assertEqual(self.dialog.cloud_badge.text(), "No connection")
        self.assertIn("timed out", self.dialog.connection_note.text())

    def test_storage_initialization_and_authentication_never_run_on_qt(self):
        def read_config():
            self.assertIsNot(QThread.currentThread(), APP.thread())
            return {"owner_email": "developer@example.com", "use_firebase": False}
        def authenticate(email, password, **_options):
            self.assertIsNot(QThread.currentThread(), APP.thread())
            return True, "Local access unlocked"
        self.service.get_config.side_effect = read_config
        self.service.authenticate.side_effect = authenticate
        self.dialog._initialize_service()
        settle(self.dialog)
        self.sign_in()
        self.assertEqual(self.dialog.cloud_badge.text(), "Online")

    def test_local_key_setup_keeps_passwords_out_of_config_updates(self):
        from PySide6.QtWidgets import QWidget
        unauth_dialog = QWidget()
        unauth_dialog._authenticated_access = False
        settings = portal.FirebaseSettingsDialog(self.service, unauth_dialog, config={"local_access_configured": False})
        show(settings, (420, 420))
        settings.local_key.setText("long-fixture-key")
        settings.local_confirm.setText("different-key")
        settings._configure_local_access()
        self.service.configure_local_access.assert_not_called()
        self.assertIn("match", settings.feedback.text())
        settings.local_confirm.setText("long-fixture-key")
        settings._configure_local_access()
        settle(settings)
        self.service.configure_local_access.assert_called_once_with("long-fixture-key")
        self.service.save_config.assert_not_called()
        self.assertEqual(settings.local_key.text(), "")
        self.assertEqual(settings.local_confirm.text(), "")
        self.assertFalse(settings.local_save.isEnabled())
        settings._configure_local_access()
        self.assertEqual(self.service.configure_local_access.call_count, 1)
        settings.close()
        settings.deleteLater()

    def test_closing_portal_during_endpoint_check_does_not_destroy_running_worker(self):
        self.dialog._config.update(use_firebase=True, firebase_database_url="https://fixture.firebasedatabase.app/", firebase_api_key="fixture-key")
        started, release = Event(), Event()
        self.addCleanup(release.set)
        def diagnose(*_):
            started.set()
            release.wait(2)
            return True, "Fixture endpoint reached"
        self.service.check_connection.side_effect = diagnose
        self.dialog._diagnose_cloud()
        self.assertTrue(started.wait(.5))
        self.dialog.close()
        self.assertTrue(portal._SERVICE_TASKS)
        release.set()
        settle(self.dialog)
        self.assertFalse(self.dialog.isVisible())

    def test_connection_checked_automatically_and_login_centered_after_resize(self):
        self.service.check_connection.assert_called_once_with()
        self.dialog.stack.setCurrentWidget(self.dialog.auth_page)
        pump()
        for size in ((590, 580), (880, 740), (380, 600)):
            self.dialog.resize(*size)
            pump()
            viewport = self.dialog.auth_scroll.viewport()
            center = self.dialog.auth_card.mapTo(viewport, self.dialog.auth_card.rect().center())
            self.assertLessEqual(abs(center.x() - viewport.rect().center().x()), 3, size)
            if self.dialog.auth_card.height() <= viewport.height() - 4:
                self.assertLessEqual(abs(center.y() - viewport.rect().center().y()), 3, size)
            self.assertLessEqual(self.dialog.auth_card.width(), viewport.width())
            self.assertEqual(self.dialog.auth_scroll.horizontalScrollBar().maximum(), 0)
        capture(self.dialog, "login-centered-compact")

    def test_keep_signed_in_reaches_the_service_and_log_out_forgets_it(self):
        self.dialog.stack.setCurrentWidget(self.dialog.auth_page)
        self.assertFalse(self.dialog.chk_keep_signed_in.isChecked())
        self.dialog.chk_keep_signed_in.setChecked(True)
        self.dialog.txt_auth_pwd.setText("fixture-only")
        self.dialog._do_authenticate()
        settle(self.dialog)
        self.service.authenticate.assert_called_once_with("developer@example.com", "fixture-only",
                                                          keep_signed_in=True)
        self.assertEqual(self.dialog.stack.currentIndex(), 1)
        self.assertTrue(self.dialog.btn_lock.isVisibleTo(self.dialog))
        self.assertEqual(self.dialog.btn_lock.text(), "Log out")
        self.dialog.btn_lock.click()
        settle(self.dialog)
        self.service.sign_out.assert_called_once()
        self.assertEqual(self.dialog.stack.currentIndex(), 2)
        self.assertFalse(self.dialog.chk_keep_signed_in.isChecked())
        self.assertEqual(self.dialog._tickets, [])

    def test_dialog_opens_with_loading_screen_and_lands_on_login_without_kept_session(self):
        dialog = portal.OwnerTicketDialog()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        # Starts on loading screen at index 0
        self.assertEqual(dialog.stack.currentIndex(), 0)
        self.assertEqual(dialog.stack.currentWidget(), dialog.loading_page)
        self.assertEqual(dialog.loading_page.objectName(), "developer-loading-page")
        self.assertIsInstance(dialog.loading_card, NeoCard)
        self.assertEqual(dialog.loading_card.objectName(), "developer-loading-card")
        self.assertIn("Checking developer environment", dialog.loading_status.text())
        self.assertFalse(dialog.portal_header.isVisible())

        # Completes initialization by landing on login page at index 2 when session is not restored
        show(dialog)
        settle(dialog)
        self.assertEqual(dialog.stack.currentIndex(), 2)
        self.assertEqual(dialog.stack.currentWidget(), dialog.auth_page)
        self.assertEqual(dialog.auth_page.objectName(), "developer-login-page")
        self.assertFalse(dialog.portal_header.isVisible())
        self.assertFalse(dialog.chk_keep_signed_in.isChecked())
        self.service.authenticate.assert_not_called()

    def test_a_kept_session_opens_straight_to_the_tickets(self):
        self.service.restore_session.return_value = (True, "Signed in from your kept session.")
        self.service.authenticate.reset_mock()
        dialog = portal.OwnerTicketDialog()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.stack.currentIndex(), 0)
        self.assertEqual(dialog.stack.currentWidget(), dialog.loading_page)
        show(dialog)
        settle(dialog)
        self.assertEqual(dialog.stack.currentIndex(), 1)
        self.assertEqual(dialog.stack.currentWidget(), dialog.dashboard_page)
        self.service.authenticate.assert_not_called()
        self.assertTrue(dialog.chk_keep_signed_in.isChecked())
        self.assertEqual(len(dialog.cards_container.findChildren(portal.TicketCard)), len(self.tickets))

    def test_refresh_reloads_and_live_changes_rerender_quietly(self):
        self.sign_in()
        self.assertEqual(self.dialog.btn_refresh.text(), "Refresh")
        self.assertIsNotNone(self.dialog._local_watch, "a local session watches its tickets folder")
        before = self.service.get_tickets.call_count
        self.tickets.append({**self.tickets[0], "id": "refreshed-fixture", "title": "Refreshed fixture"})
        self.dialog.btn_refresh.click()
        settle(self.dialog)
        self.assertEqual(self.service.get_tickets.call_count, before + 1)
        titles = lambda: [card.ticket.get("title") for card in self.dialog.cards_container.findChildren(portal.TicketCard)
                          if card.isVisibleTo(self.dialog)]
        self.assertIn("Refreshed fixture", titles())

        # Another client writes: one quiet re-read, the dashboard stays usable throughout.
        self.tickets.append({**self.tickets[0], "id": "pushed-fixture", "title": "Pushed from elsewhere"})
        cards = set(self.dialog.cards_container.findChildren(portal.TicketCard))
        self.dialog._live_signals.changed.emit(self.dialog._live_generation)
        self.dialog._live_signals.changed.emit(self.dialog._live_generation)
        self.assertTrue(self.dialog.btn_new.isEnabled())
        deadline = time.monotonic() + 4
        while "Pushed from elsewhere" not in titles() and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertIn("Pushed from elsewhere", titles())
        self.assertEqual(self.service.get_tickets.call_count, before + 2, "a burst of notices costs one read")
        self.assertTrue(self.dialog.btn_new.isEnabled())

        # Nothing changed: no rebuild. A stale watcher's notice is ignored.
        cards = [card for card in self.dialog.cards_container.findChildren(portal.TicketCard) if card.isVisibleTo(self.dialog)]
        self.dialog._live_signals.changed.emit(self.dialog._live_generation)
        self.dialog._live_signals.changed.emit(self.dialog._live_generation - 1)
        QTest.qWait(self.dialog.LIVE_REFRESH_DELAY_MS + 300)
        settle(self.dialog)
        self.assertEqual([card for card in self.dialog.cards_container.findChildren(portal.TicketCard)
                          if card.isVisibleTo(self.dialog)], cards)

    def test_cloud_sessions_watch_for_pushed_changes_until_log_out_or_close(self):
        self.service.is_cloud_authenticated = True
        self.sign_in()
        self.assertEqual(len(self.watchers), 1)
        watcher = self.watchers[0]
        watcher.start.assert_called_once()
        self.assertIs(watcher.args[0], self.service)
        self.assertIn("Live updates on", self.dialog.live_label.text())
        watcher.kwargs["on_end"]("session")
        settle(self.dialog)
        self.assertIn("session ended", self.dialog.live_label.text())
        self.dialog._start_live_updates()
        self.assertEqual(len(self.watchers), 2)
        self.dialog.btn_lock.click()
        settle(self.dialog)
        self.watchers[1].stop.assert_called()
        self.service.is_cloud_authenticated = True
        self.sign_in()
        self.dialog.close()
        settle(self.dialog)
        self.watchers[2].stop.assert_called()

    def test_render_all_themes_and_compact_forms(self):
        self.sign_in()
        for mode in ("default", "light", "solarized_dark"):
            Theme.apply_theme(mode)
            APP.setStyleSheet(build_stylesheet(mode))
            self.dialog.apply_theme(mode)
            self.dialog.resize(880, 740)
            self.dialog.scroll.verticalScrollBar().setValue(0)
            pump()
            capture(self.dialog, "tickets-" + mode)
            for control in [self.dialog.filter_cb] + [card.status_cb for card in self.dialog.findChildren(portal.TicketCard) if card.isVisible()]:
                option = QStyleOptionComboBox()
                control.initStyleOption(option)
                text_rect = control.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxEditField, control)
                self.assertGreaterEqual(text_rect.width(), control.fontMetrics().horizontalAdvance(control.currentText()), (mode, control.currentText()))
            self.dialog.stack.setCurrentWidget(self.dialog.auth_page)
            capture(self.dialog, "login-" + mode)
            self.dialog.stack.setCurrentWidget(self.dialog.dashboard_page)
            edit = portal.EditTicketDialog(TICKETS[0], self.service, self.dialog)
            show(edit)
            capture(edit, "edit-" + mode)
            cloud = portal.FirebaseSettingsDialog(self.service, self.dialog)
            show(cloud)
            capture(cloud, "cloud-" + mode)
            edit.close()
            cloud.close()
            edit.deleteLater()
            cloud.deleteLater()
        self.dialog.resize(380, 420)
        pump()
        self.assertEqual(self.dialog.width(), 380)
        self.assertLessEqual(self.dialog.minimumSizeHint().width(), 380)
        self.assertEqual(self.dialog.stats_grid._columns, 2)
        capture(self.dialog, "tickets-compact")
        create = self.open_create()
        create.resize(380, 420)
        create.txt_title.setText("A draft on a small screen")
        pump()
        self.assertEqual(create.fields.classifications._columns, 1)
        point = create.btn_save.mapTo(create, create.btn_save.rect().center())
        self.assertTrue(create.rect().contains(point))
        capture(create, "create-compact")
        create.close()
        self.dialog.stack.setCurrentWidget(self.dialog.auth_page)
        pump()
        self.dialog.auth_scroll.ensureWidgetVisible(self.dialog.btn_unlock)
        pump()
        self.assertLessEqual(self.dialog.auth_card.width(), self.dialog.auth_scroll.viewport().width())
        capture(self.dialog, "login-compact")
        self.dialog.stack.setCurrentWidget(self.dialog.dashboard_page)
        edit = portal.EditTicketDialog(TICKETS[0], self.service, self.dialog)
        show(edit, (380, 320))
        self.assertEqual(edit.width(), 380)
        self.assertTrue(edit.rect().contains(edit.btn_save.mapTo(edit, edit.btn_save.rect().center())))
        edit.scroll.ensureWidgetVisible(edit.txt_desc)
        pump()
        capture(edit, "edit-compact")
        edit.close()
        edit.deleteLater()

    def test_paper_cards_have_flat_fills_hard_shadows_and_readable_inks(self):
        for mode in ("default", "light", "solarized_dark"):
            c = portal_colors(mode)
            card = NeoCard()
            show(card, (400, 200))
            surface = card._cached_surface.toImage()
            dpr = surface.devicePixelRatio()
            pixel = lambda x, y: surface.pixelColor(round(x * dpr), round(y * dpr))
            samples = [pixel(x, y).name() for x in range(20, 380, 8) for y in range(16, 184, 8)]
            self.assertEqual(set(samples), {"#ffffff"}, mode)
            self.assertEqual(pixel(397, 100).name(), "#141414")
            self.assertEqual(pixel(200, 197).name(), "#141414")
            self.assertIsNone(card.graphicsEffect())
            for token in ("TEXT", "TEXT_DIM", "TEXT_BRIGHT", "CYAN", "RED", "GREEN", "ORANGE", "YELLOW"):
                self.assertGreaterEqual(min(contrast_ratio(c[token], background) for background in samples), 4.5, (mode, token))
            for token, fill in (("CYAN", "#e7f5ff"), ("RED", "#ffe4f4"),
                                ("YELLOW", "#fff5b8"), ("GREEN", "#e4f5e9")):
                self.assertGreaterEqual(contrast_ratio(c[token], fill), 4.5, (mode, token))
            card.close()
            card.deleteLater()

    def test_every_developer_surface_retains_neobrutalism_across_workspace_themes(self):
        self.sign_in()
        create = self.open_create()
        create.txt_title.setText("Keep this draft")
        edit = portal.EditTicketDialog(TICKETS[0], self.service, self.dialog)
        settings = portal.FirebaseSettingsDialog(self.service, self.dialog)
        for child in (edit, settings):
            self.addCleanup(child.deleteLater)
            self.addCleanup(child.close)
            show(child)
        for mode in ("default", "light", "solarized_dark"):
            Theme.apply_theme(mode)
            APP.setStyleSheet(build_stylesheet(mode))
            self.dialog.apply_theme(mode)
            pump()
            for surface in (self.dialog, create, edit, settings):
                self.assertIsInstance(surface, PortalDialog)
                self.assertNotIsInstance(surface.backdrop, GlassWorkspace)
                self.assertEqual(surface.backdrop.palette().color(QPalette.ColorRole.Window).name(), "#fffdf5")
                self.assertEqual(surface.findChildren(GlassCard), [])
                self.assertGreater(len(surface.findChildren(NeoCard)), 0)
                self.assertNotIn("qlineargradient", surface.styleSheet().lower())
                for action in surface.findChildren(portal.QPushButton):
                    if action.isEnabled():
                        self.assertEqual(action.palette().color(QPalette.ColorRole.ButtonText).name(), "#141414")
            self.assertEqual(create.txt_title.text(), "Keep this draft")
        settings.close()
        edit.close()
        create.close()
        self.dialog._tickets = []
        self.dialog._render_tickets_list()
        pump()
        self.assertIsInstance(self.dialog.cards_layout.itemAt(0).widget(), NeoCard)
        capture(self.dialog, "tickets-empty-neobrutalism")

    def test_native_menus_and_recovery_dialog_use_the_portal_style(self):
        from main.qt.theme import install_no_focus_lines
        install_no_focus_lines(APP)
        self.sign_in()
        category = self.dialog.category_filter
        view = category.view()
        view.window().setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        category.showPopup()
        pump()
        from main.core.theme import get_palette
        from main.qt.theme import glass_tokens
        material = category._mcu_glass_popup
        self.assertTrue(material.backdrop.isVisible())
        self.assertTrue(material.backdrop.paper)
        self.assertEqual(view.palette().color(QPalette.ColorRole.Text).name(), "#141414")
        self.assertEqual(view.palette().color(QPalette.ColorRole.Highlight).name(), "#ffe85b")
        capture(view.window(), "category-popup")
        category.hidePopup()

        menu = QMenu(self.dialog)
        menu.addAction("Edit ticket")
        menu.addAction("Delete ticket")
        self.addCleanup(menu.deleteLater)
        self.addCleanup(menu.close)
        show(menu)
        self.assertEqual(menu.palette().color(QPalette.ColorRole.Window).name(), "#ffffff")
        self.assertEqual(menu.palette().color(QPalette.ColorRole.WindowText).name(), "#141414")
        capture(menu, "ticket-menu")
        menu.close()

        toolbar = PrimaryToolbar(None)
        self.addCleanup(toolbar.deleteLater)
        toolbar.restart_for_runtime_repair = Mock()
        def inspect_message(box):
            show(box)
            self.assertEqual(box.palette().color(QPalette.ColorRole.Window).name(), "#fffdf5")
            self.assertTrue(any(button.text() == "Repair and restart" for button in box.buttons()))
            for action in box.buttons():
                self.assertEqual(action.palette().color(QPalette.ColorRole.ButtonText).name(), "#141414")
                if (action.text() in ("Retry", "Repair and restart")
                        or box.standardButton(action) == QMessageBox.StandardButton.Close):
                    self.assertFalse(action.icon().isNull())
                self.assertTrue(box.rect().contains(action.mapTo(box, action.rect().center())))
            self.assertFalse(box.iconPixmap().isNull())
            capture(box, "runtime-recovery")
            box.close()
            return 0
        with patch.object(QMessageBox, "exec", new=inspect_message):
            toolbar._show_owner_ticket_error(ModuleNotFoundError("No module named 'PySide6.QtSvg'", name="PySide6.QtSvg"))
        toolbar.restart_for_runtime_repair.assert_not_called()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--render-dir", type=Path)
    args, rest = parser.parse_known_args()
    if args.render_dir:
        RENDER_DIR = args.render_dir.resolve()
        if not RENDER_DIR.is_relative_to(ROOT / "temp"):
            parser.error("Captures must stay in the project's temp folder.")
        RENDER_DIR.mkdir(parents=True, exist_ok=True)
    checks = unittest.main(argv=[sys.argv[0]] + rest, exit=False)
    exit_code = 0 if checks.result.wasSuccessful() else 1
    for worker in threading.enumerate():
        if worker.name in ("developer-service", "MCU_CloudSketch"):
            worker.join(3)
            if worker.is_alive():
                print("Developer UI fixture worker survived owned cleanup.", file=sys.stderr)
                exit_code = 1
    raise SystemExit(exit_code)
