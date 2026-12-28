#!/usr/bin/env python3
"""Isolated cloud account, project synchronization and compact Qt UI checks."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QEvent, QCoreApplication, QPoint, QRect, QTimer, QObject, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QDialog, QMessageBox, QLineEdit, QStyle, QStyleOptionFrame, QScrollArea
from main.qt.cloud_sketch_panel import (
    CloudSketchPanel, CloudSketchDialog, _CloudUploadDialog,
    _CloudSketchActionDialog, _CloudLocalReplaceDialog,
)
from main.core.cloud_sketch_service import CloudLocalConflict
from main.qt.project_dialog import ProjectDialog
from main.qt.sketch_row_delegate import SKETCH_LANGUAGE_ROLE
from main.qt.theme import build_stylesheet, register_fonts
from main.qt.garbage_collection import install_gui_garbage_collector

APP = QApplication.instance() or QApplication([])
COLLECTOR = install_gui_garbage_collector(APP)
register_fonts()
RENDER_DIR = ROOT / "temp/audit/cloud-sketch-ui"


class FakeService:
    def __init__(self, root):
        self.root = root
        self.authenticated = True
        self.saved = {}
        self.calls = []
        self.threads = []
        self.rows = [{"id": "fixture", "name": "Sensor sketch", "revision": 3,
                      "file_count": 2, "updated_at": 1791619200000, "language": "Standard Arduino"}]
        self.list_error = False
        self.hold = None
        self._store = object()
        self.connectivity = True
        self.linked = {}

    def record(self, method, *args, **kwargs):
        self.threads.append(threading.get_ident())
        self.calls.append((method, args, kwargs))
        if self.hold is not None:
            self.hold.wait(3)

    @property
    def configured(self):
        self.threads.append(threading.get_ident())
        return True

    @property
    def is_authenticated(self):
        return self.authenticated

    @property
    def account_info(self):
        return {"uid": "fixture-user", "email": "fixture@example.invalid", "remember_me": False}

    @property
    def secure_storage_status(self):
        self.threads.append(threading.get_ident())
        return True, "Encrypted operating system credential vault"

    def list_sketches(self):
        self.record("list")
        if self.list_error:
            raise ValueError("Fixture disconnected while refreshing")
        return self.rows

    def sketch(self, sketch_id):
        self.record("sketch", sketch_id)
        if self.list_error:
            raise ValueError("Fixture disconnected while refreshing")
        return next(row for row in self.rows if row["id"] == sketch_id)

    def saved_login(self):
        self.record("saved")
        return self.saved

    def restore_session(self):
        self.record("restore_session")
        return self.authenticated

    def check_connection(self):
        self.record("connectivity")
        return self.connectivity

    def sign_in(self, email, password, **kwargs):
        self.record("sign_in", email, password, **kwargs)
        self.authenticated = password != "bad-password"
        if not self.authenticated:
            raise ValueError("Sign-in failed")
        return self.account_info

    create_account = sign_in

    def sign_out(self, **kwargs):
        self.record("sign_out", **kwargs)
        self.authenticated = False
        if kwargs.get("forget_saved"):
            self.saved = {}

    def send_password_reset(self, email):
        self.record("reset", email)

    def change_password(self, current, new):
        self.record("change_password", current, new)

    def delete_account(self, password):
        self.record("delete", password)
        self.authenticated = False
        self.rows = []

    def working_directory(self, sketch_id, sketch_name=None, *, is_project_open=None, simulator=None):
        return self.root / "cloud-copy"

    def local_copy_state(self, root, sketch_id):
        """(edited here, changed in Cloud): the fixture's cloud snapshot never moves on."""
        self.record("state", root, sketch_id)
        return (Path(root) / "Sensor.ino").read_text(encoding="utf-8") != "// cloud snapshot\n", False

    def pull_project(self, sketch_id, destination=None, revision=None, **kwargs):
        self.record("pull", sketch_id, destination, revision)
        folder = Path(destination or self.working_directory(sketch_id))
        folder.mkdir(exist_ok=True)
        guard = kwargs.get("source_guard")
        with guard([folder / "Sensor.ino"]) if guard else nullcontext():
            if kwargs.get("publication_guard"):
                kwargs["publication_guard"]()
            (folder / "Sensor.ino").write_text("// cloud snapshot\n", encoding="utf-8")
            link = {"schema": 1, "uid": "fixture-user", "sketch_id": "fixture", "revision": 3,
                    "files": ["Sensor.ino"], "provider": "fixture"}
            (folder / ".mcu_cloud_link.json").write_text(json.dumps(link), encoding="utf-8")
        return folder

    def push_project(self, folder, sketch_id, revision):
        self.record("push", folder, sketch_id, revision)
        return {"revision": 4, "updated_at": 1791622800000}

    def upload_project(self, folder, name=None, **options):
        self.record("upload", folder, name, **options)
        return {"id": "fixture", "revision": 1}

    def linked_folder(self, sketch_id):
        return self.linked.get(sketch_id)

    def rename_sketch(self, sketch_id, name, revision, *, root=None):
        self.record("rename_sketch", sketch_id, name, revision, root=root)
        self.rows = [dict(row, name=name, revision=revision + 1) if row["id"] == sketch_id else row for row in self.rows]
        return next(row for row in self.rows if row["id"] == sketch_id)

    def delete_sketch(self, sketch_id, revision):
        self.record("delete_sketch", sketch_id, revision)
        self.rows = [row for row in self.rows if row["id"] != sketch_id]

    def list_revisions(self, sketch_id):
        self.record("history", sketch_id)
        return [{"revision": 3, "created_at": 1791619200000}, {"revision": 2, "created_at": 1791532800000}]


class CloudUIChecks(unittest.TestCase):
    def setUp(self):
        output = RENDER_DIR
        output.mkdir(parents=True, exist_ok=True)
        self.output = output
        self.fixture = tempfile.TemporaryDirectory(prefix="cloud-ui-", dir=ROOT / "temp/audit")
        self.addCleanup(self.fixture.cleanup)
        self.root = Path(self.fixture.name)
        self.local = self.root / "local"
        self.local.mkdir()
        (self.local / "Sensor.ino").write_text("// local fixture\n", encoding="utf-8")
        self.service = FakeService(self.root)
        self.backend = SimpleNamespace(cloud_sketch_service=self.service, sketch_dir_path=self.local,
            is_busy=False, active_operation=None, _current_op_phase=None, _cloud_project_operation=False,
            modified_files={}, ai_review_manager=None, ai_watcher=None, emit=Mock(),
            open_project_window=Mock(return_value={"success": True}), refresh_cloud_project_link=Mock(),
            get_recent_projects=Mock(return_value=[]), get_default_project_parent=Mock(return_value=str(self.root)))
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("main.core.config.get_open_projects", return_value=[]))
        self.stack.enter_context(patch("main.core.config.find_project_window", return_value=None))
        self.stack.enter_context(patch("main.core.config.get_theme_mode", return_value="default"))
        # A question no test answers is declined, never waited on.
        self.stack.enter_context(patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.No))
        self.widgets = []
        self.addCleanup(self.cleanup_widgets)

    def cleanup_widgets(self):
        self.service.hold = None
        for widget in reversed(self.widgets):
            panel = getattr(widget, "panel", widget)
            if hasattr(panel, "dispose") and not panel._busy:
                panel.dispose()
            widget.close()
            widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def wait(self, predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while not predicate():
            APP.processEvents()
            if time.monotonic() > deadline:
                self.fail("Cloud UI fixture did not finish")
            time.sleep(.003)
        APP.processEvents()

    def panel(self, parent=None):
        panel = CloudSketchPanel(self.backend, parent, service=self.service)
        self.widgets.append(panel)
        panel.resize(720, 650)
        panel.show()
        if not panel._initialized:
            panel._initialize()
        self.wait(lambda: not panel._busy)
        self.choose(panel)
        return panel

    def choose(self, panel):
        """Choose the first sketch, as a person would: opening Cloud never chooses one."""
        self.assertEqual(panel._selected_sketch(), {})
        self.assertFalse(panel._sketch_actions.isEnabled())
        if panel._sketches.count():
            panel._sketches.setCurrentRow(0)

    def settle_layout(self):
        deadline = time.monotonic() + .1
        while time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(.003)

    def assert_native_coordinate(self, actual, expected):
        # Native fractional Linux scaling can round decorated client bounds by
        # one logical pixel. Keep frame fit, reading and visibility checks exact.
        rounding = 1 if sys.platform.startswith("linux") and APP.devicePixelRatio() % 1 else 0
        self.assertLessEqual(abs(actual - expected), rounding, (actual, expected))

    def assert_native_size(self, widget, expected):
        for axis, actual, wanted in zip(("width", "height"), (widget.width(), widget.height()), expected):
            with self.subTest(axis=axis, minimum=widget.minimumSize(),
                              hint=widget.minimumSizeHint(), platform=APP.platformName(),
                              dpr=widget.devicePixelRatioF()):
                self.assert_native_coordinate(actual, wanted)

    def assert_visible_in_ancestors(self, widget):
        self.assertTrue(widget.isVisible(), widget.objectName())
        ancestor = widget.parentWidget()
        while ancestor is not None:
            bounds = QRect(widget.mapTo(ancestor, QPoint()), widget.size())
            self.assertTrue(ancestor.rect().contains(bounds),
                            (widget.objectName() or getattr(widget, "text", lambda: "")(),
                             bounds, ancestor.objectName(), ancestor.size()))
            if ancestor.isWindow():
                break  # A separate dialog is not clipped by its owner's client area.
            ancestor = ancestor.parentWidget()

    def reveal_in_scroll_ancestors(self, widget):
        # A native high-DPI monitor can leave less room than a requested dialog
        # size. Verify full action reachability through both the account scroll
        # body and the project selector's enclosing page, retaining font sizes.
        ancestor = widget.parentWidget()
        while ancestor is not None:
            if isinstance(ancestor, QScrollArea):
                rect = QRect(widget.mapTo(ancestor.widget(), QPoint()), widget.size())
                ancestor.ensureVisible(rect.center().x(), rect.center().y(),
                                       rect.width() // 2 + 2, rect.height() // 2 + 2)
                self.settle_layout()
            if ancestor.isWindow():
                break
            ancestor = ancestor.parentWidget()

    def has_room_for_full_sketch_list(self, panel):
        return (panel._scroll.viewport().height() >= panel._scroll.widget().minimumSizeHint().height()
                + panel._sketch_header.height() * 2)

    def assert_only_scrolling_content_yields(self, dialog, panel):
        """Below its layout's advisory minimum, only the Cloud scroll viewport may shorten."""
        fixed = [(dialog.layout(), dialog._body_card), (panel.layout(), None)]
        for layout, holder in fixed:
            for index in range(layout.count()):
                item = layout.itemAt(index)
                widget = item.widget()
                if widget is not None and (widget is holder or widget.isHidden() or isinstance(widget, QScrollArea)):
                    continue
                self.assertGreaterEqual(item.geometry().height(), item.minimumSize().height(),
                                        (type(widget or item.layout() or item).__name__, item.geometry().getRect(),
                                         item.minimumSize().toTuple(), dialog.size().toTuple()))

    def assert_compact_sketch_header(self, panel):
        card, header, listing = panel._sketches_card, panel._sketch_header, panel._sketches
        layout = card.layout()
        self.assertEqual(header.y(), layout.contentsMargins().top())
        self.assertLessEqual(header.height(), panel._refresh_btn.sizeHint().height() + 2)
        self.assertEqual(listing.x(), header.x())
        self.assertEqual(listing.width(), header.width())
        self.assertEqual(listing.y(), header.geometry().bottom() + layout.spacing() + 1)
        self.assertEqual(listing.maximumHeight(), 16777215)
        if not panel._linked_section.isVisible() and not panel._empty.isVisible():
            self.assertEqual(listing.geometry().bottom(), card.height() - layout.contentsMargins().bottom() - 1)
        if listing.count() and listing.verticalScrollBar().value() == 0:
            self.assertEqual(listing.visualItemRect(listing.item(0)).top(), 0)
        self.assertEqual(listing.horizontalScrollBar().maximum(), 0)

    def test_secure_storage_network_and_source_work_stays_off_gui(self):
        panel = self.panel()
        self.assertTrue(self.service.threads)
        self.assertNotIn(threading.get_ident(), self.service.threads)
        self.assertIn("connectivity", [row[0] for row in self.service.calls])
        self.assertEqual(panel._sketches.count(), 1)
        self.assertEqual(panel._password.echoMode(), QLineEdit.EchoMode.Password)
        self.assertFalse(hasattr(panel, "_configuration_card"))
        self.assertFalse(hasattr(panel, "_configure_toggle"))
        self.assertFalse(hasattr(panel, "_connection_section"))
        self.assertFalse(panel._pull_btn.isEnabled())

    def test_cloud_rows_expose_language_and_keep_their_two_line_size(self):
        arduino = self.service.rows[0]
        micropython = dict(arduino, id="python", name="Python sketch", language="MicroPython")
        legacy = dict(arduino, id="legacy", name="Legacy sketch")
        del legacy["language"]
        self.service.rows = [arduino, micropython, legacy]
        listing = self.panel()._sketches
        self.assertEqual(listing.count(), 3)
        for row, (name, tag) in enumerate((("Sensor sketch", "Standard Arduino"),
                                           ("Python sketch", "MicroPython"), ("Legacy sketch", None))):
            with self.subTest(tag=tag):
                item = listing.item(row)
                detail = f"Updated {datetime.fromtimestamp(1791619200).strftime('%b %d, %Y %H:%M')} · 2 files"
                self.assertEqual(item.text(), f"{name}\n{detail}")
                self.assertFalse(item.icon().isNull())
                self.assertEqual(listing.sizeHintForRow(row), listing.sizeHintForRow(2))
                self.assertEqual(item.data(SKETCH_LANGUAGE_ROLE), tag)
                self.assertEqual(item.data(Qt.ItemDataRole.AccessibleTextRole),
                                 f"{name} ({tag}), {detail}" if tag else None)

    def test_failed_sign_in_clears_previous_private_sketch_list(self):
        panel = self.panel()
        panel._email.setText("fixture@example.invalid")
        panel._password.setText("bad-password")
        panel._sign_in()
        self.wait(lambda: not panel._busy)
        self.assertFalse(panel._state["authenticated"])
        self.assertEqual(panel._sketches.count(), 0)
        self.assertFalse(panel._open_btn.isEnabled())

    def test_failed_sign_in_keeps_the_typed_email_password_and_choices(self):
        self.service.authenticated = False
        panel = self.panel()
        panel._email.setText("typed@example.invalid")
        panel._password.setText("bad-password")
        panel._save_login.setChecked(True)
        panel._remember.setChecked(True)
        panel._sign_in()
        self.wait(lambda: not panel._busy)
        self.assertFalse(panel._state["authenticated"])
        self.assertEqual(panel._email.text(), "typed@example.invalid")
        self.assertEqual(panel._password.text(), "bad-password")
        self.assertTrue(panel._save_login.isChecked())
        self.assertTrue(panel._remember.isChecked())

    def test_password_fields_have_a_show_password_eye(self):
        import main.qt.cloud_sketch_panel as module
        self.service.authenticated = False
        panel = self.panel()
        for field in (panel._password, panel._register_password, panel._register_confirm):
            toggle = field.password_toggle
            self.assertIn(toggle, field.actions())
            self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password)
            self.assertEqual(toggle.toolTip(), "Show password")
            toggle.trigger()
            self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Normal)
            self.assertEqual(toggle.toolTip(), "Hide password")
            toggle.trigger()
            self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password)
        panel._password.password_toggle.trigger()
        panel._email.setText("fixture@example.invalid")
        panel._password.setText("fixture pass")
        panel._sign_in()
        self.wait(lambda: not panel._busy)
        self.assertEqual(panel._password.text(), "")
        self.assertEqual(panel._password.echoMode(), QLineEdit.EchoMode.Password,
                         "A shown password is hidden again after sign-in")
        dialog = module._CloudPasswordDialog(panel)
        self.addCleanup(dialog.close)
        for field in dialog.fields:
            self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password)
            field.password_toggle.trigger()
            self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Normal)

    def test_sign_in_that_could_not_save_says_it_lasts_this_session_only(self):
        from main.core.cloud_sketch_service import KEYRING_SAVE_WARNING
        self.service.authenticated = False
        original = self.service.sign_in

        def sign_in(email, password, **kwargs):
            return dict(original(email, password, **kwargs), storage_warning=KEYRING_SAVE_WARNING)

        self.service.sign_in = sign_in
        panel = self.panel()
        panel._email.setText("fixture@example.invalid")
        panel._password.setText("fixture pass")
        panel._save_login.setChecked(True)
        panel._remember.setChecked(True)
        panel._sign_in()
        self.wait(lambda: not panel._busy)
        self.assertTrue(panel._state["authenticated"])
        self.assertEqual(panel._status.text(), KEYRING_SAVE_WARNING)
        self.assertFalse(panel._save_login.isChecked())
        self.assertFalse(panel._remember.isChecked())

    def test_provider_configuration_has_no_editing_controls(self):
        panel = self.panel()
        self.assertFalse(hasattr(panel, "_configuration_card"))
        self.assertFalse(hasattr(panel, "_configure_toggle"))
        self.assertFalse(hasattr(panel, "_connection_section"))
        self.assertFalse(hasattr(panel, "_edit_config_btn"))
        self.assertFalse(hasattr(panel, "_save_configuration"))
        self.assertFalse(hasattr(panel, "_edit_configuration"))
        self.assertFalse(hasattr(panel, "_check_connection_btn"))


    def test_cloud_prompts_fit_changed_work_areas_and_keep_complete_field_lines(self):
        class Screen(QObject):
            availableGeometryChanged = Signal(QRect)
            logicalDotsPerInchChanged = Signal(float)

            def __init__(self, area):
                super().__init__()
                self.area = area

            def availableGeometry(self):
                return self.area

        # Keep the styling parent unshown: a real window manager centers modal
        # children over a visible parent, which would retain its larger work area.
        panel = CloudSketchPanel(self.backend, service=self.service)
        self.widgets.append(panel)
        native_area = APP.primaryScreen().availableGeometry()
        for mode in ("default", "light", "solarized_dark"):
            APP.setStyleSheet(build_stylesheet(mode))
            panel.apply_theme(mode)
            for kind in ("upload",):
                screen = Screen(QRect(native_area.x(), native_area.y(), 1280, 720))
                with self.subTest(theme=mode, prompt=kind), \
                     patch("main.qt.responsive.active_screen", return_value=screen):
                    dialog = _CloudUploadDialog(str(self.local), panel)
                    self.widgets.append(dialog)
                    fields = (dialog.folder, dialog.name)
                    for index, field in enumerate(fields):
                        field.setText(f"fixture literal {index} Ω " + "x" * 80)
                    texts = [field.text() for field in fields]
                    dialog.show()
                    self.settle_layout()
                    fonts = [field.font() for field in fields]
                    actions = (dialog.cancel_button, dialog.upload_button)
                    # Frame decoration differs between offscreen and native
                    # platforms. Retain fixed work areas, then require scrolling
                    # with a body budget below its measured minimum content.
                    scroll = dialog._body_scroll
                    content_height = scroll.widget().minimumSizeHint().height()
                    field_height = max(field.height() for field in fields)
                    viewport_budget = max(field_height, content_height - field_height)
                    self.assertLess(viewport_budget, content_height)
                    scroll_height = dialog.frameGeometry().height() - scroll.viewport().height() + viewport_budget
                    work_areas = ((683, 336, False), (640, 312, False), (480, 270, False),
                                  (480, scroll_height, True), (384, 640, False), (1280, 720, False))
                    for width, height, requires_scroll in work_areas:
                        screen.area = QRect(native_area.x(), native_area.y(), width, height)
                        screen.availableGeometryChanged.emit(screen.area)
                        self.wait(lambda: screen.area.contains(dialog.frameGeometry()))
                        self.settle_layout()
                        self.assertTrue(screen.area.contains(dialog.frameGeometry()),
                                        (width, height, dialog.frameGeometry(), dialog.geometry(),
                                         dialog.minimumSize(), dialog.minimumSizeHint()))
                        self.assertEqual(dialog._body_scroll.horizontalScrollBar().maximum(), 0)
                        for action in actions:
                            self.assert_visible_in_ancestors(action)
                        for index, field in enumerate(fields):
                            # QScrollArea.ensureWidgetVisible uses a line edit's
                            # input-method cursor rectangle. Scroll the complete
                            # field before checking every clipping ancestor.
                            scroll = dialog._body_scroll
                            center = field.mapTo(scroll.widget(), QPoint(field.width() // 2, field.height() // 2))
                            scroll.ensureVisible(center.x(), center.y(),
                                                 (field.width() + 1) // 2, (field.height() + 1) // 2)
                            self.settle_layout()
                            self.assert_visible_in_ancestors(field)
                            self.assertEqual(field.text(), texts[index])
                            self.assertEqual(field.font(), fonts[index])
                            option = QStyleOptionFrame()
                            field.initStyleOption(option)
                            reading = field.style().subElementRect(QStyle.SubElement.SE_LineEditContents,
                                                                  option, field)
                            self.assertGreaterEqual(reading.height(), field.fontMetrics().height())
                        if requires_scroll:
                            self.assertLess(dialog._body_scroll.viewport().height(),
                                            dialog._body_scroll.widget().minimumSizeHint().height())
                            self.assertGreater(dialog._body_scroll.verticalScrollBar().maximum(), 0)
                        self.assertTrue(dialog.grab().save(str(self.output / f"{mode}-{kind}-prompt-{width}-{height}.png")))
                    dialog.close()

    def test_selected_sketch_actions_rename_delete_and_busy_guards(self):
        panel = self.panel()
        self.assertTrue(panel._sketch_actions.isEnabled())
        def rename(dialog):
            dialog.name.setText("Renamed sensor")
            return QDialog.DialogCode.Accepted
        with patch.object(_CloudSketchActionDialog, "exec", rename):
            panel._rename_sketch()
        self.wait(lambda: not panel._busy)
        self.assertEqual(self.service.rows[0]["name"], "Renamed sensor")
        self.assertEqual(next(call for call in self.service.calls if call[0] == "rename_sketch")[1][1], "Renamed sensor")
        # A linked local copy takes the new name first, folder and main .ino, then the cloud link follows it.
        self.service.calls.clear()
        self.service.linked["fixture"] = self.local
        moved = str(self.local.with_name("Linked sensor"))
        self.backend.rename_sketch_project = Mock(return_value={"success": True, "renamed": True, "path": moved})
        def rename_linked(dialog):
            dialog.name.setText("Linked sensor")
            return QDialog.DialogCode.Accepted
        with patch.object(_CloudSketchActionDialog, "exec", rename_linked):
            panel._rename_sketch()
        self.wait(lambda: not panel._busy)
        self.backend.rename_sketch_project.assert_called_once_with(str(self.local), "Linked sensor")
        call = next(call for call in self.service.calls if call[0] == "rename_sketch")
        self.assertEqual((call[1][1], call[2]), ("Linked sensor", {"root": moved}))
        self.service.calls.clear()
        self.backend.rename_sketch_project.return_value = {"success": False, "error": "Close it first."}
        with patch.object(_CloudSketchActionDialog, "exec", rename_linked), \
                patch.object(QMessageBox, "warning") as refused:
            panel._rename_sketch()
        refused.assert_called_once()
        self.assertFalse(any(call[0] == "rename_sketch" for call in self.service.calls))
        self.service.linked.clear()
        del self.backend.rename_sketch_project
        self.backend.is_busy = True
        panel._delete_sketch()
        panel._rename_sketch()
        self.assertFalse(any(call[0] == "delete_sketch" for call in self.service.calls))
        self.backend.is_busy = False
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.No):
            panel._delete_sketch()
        self.assertFalse(any(call[0] == "delete_sketch" for call in self.service.calls))
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes):
            panel._delete_sketch()
        self.wait(lambda: not panel._busy)
        self.assertFalse(self.service.rows)
        self.assertFalse(panel._sketch_actions.isEnabled())
        self.assertEqual((self.local / "Sensor.ino").read_text(), "// local fixture\n")

    def test_duplicate_upload_decisions_are_serialized_and_cancel_preserves_sketches(self):
        from main.core.cloud_sketch_service import CloudNameConflict
        panel = self.panel()
        panel._local_path.setText(str(self.local))
        panel._name.setText("Sensor sketch")
        conflict = {"root": str(self.local), "name": "Sensor sketch", "matches": list(self.service.rows)}
        for choice in ("copy", "replace", ""):
            self.service.calls.clear()
            self.service.upload_project = Mock(side_effect=[CloudNameConflict(**conflict), {"name": "Sensor sketch", "revision": 4}])
            def choose(dialog):
                self.assertFalse(panel._busy)
                self.assertFalse(self.backend._cloud_project_operation)
                dialog.choice = choice
                return QDialog.DialogCode.Accepted if choice else QDialog.DialogCode.Rejected
            with patch.object(_CloudSketchActionDialog, "exec", choose):
                panel._upload_local()
                self.wait(lambda: not panel._busy)
            self.assertEqual(self.service.upload_project.call_count, 2 if choice else 1)
            if choice:
                kwargs = self.service.upload_project.call_args.kwargs
                self.assertEqual(kwargs, {"name": "Sensor sketch", **({"duplicate": True} if choice == "copy" else
                    {"replace_id": self.service.rows[0]["id"], "expected_revision": self.service.rows[0]["revision"]})})
            else:
                self.assertIn("cancelled", panel._status.text())

    def test_sketch_action_prompts_fit_compact_palettes(self):
        panel = self.panel()
        for mode in ("default", "light", "solarized_dark"):
            panel.apply_theme(mode)
            multiple = [dict(self.service.rows[0], name="LongSketchName" * 7),
                        dict(self.service.rows[0], id="other", name="LongSketchName" * 7)]
            for matches in (None, list(self.service.rows), multiple):
                dialog = _CloudSketchActionDialog("測定" * 50, panel, matches=matches)
                self.widgets.append(dialog)
                dialog.resize(340, 220)
                dialog.show()
                self.settle_layout()
                self.assert_visible_in_ancestors(dialog.confirm_button)
                self.assertLessEqual(dialog._body_scroll.widget().width(), dialog._body_scroll.viewport().width())
                if not matches:
                    self.assert_visible_in_ancestors(dialog.name)
                    self.assertEqual(dialog.name.maxLength(), 100)
                elif len(matches) > 1:
                    dialog._body_scroll.ensureWidgetVisible(dialog.target)
                    self.settle_layout()
                    self.assert_visible_in_ancestors(dialog.target)
                self.assertTrue(dialog.grab().save(str(self.output / f"{mode}-{'collision' if matches else 'rename'}-compact.png")))
                dialog.close()

    def test_login_literal_password_options_and_forget_flow(self):
        self.service.authenticated = False
        panel = self.panel()
        panel._email.setText("fixture@example.invalid")
        panel._password.setText("  fixture pass  ")
        panel._save_login.setChecked(True)
        panel._remember.setChecked(True)
        panel._sign_in()
        self.wait(lambda: not panel._busy)
        call = next(row for row in self.service.calls if row[0] == "sign_in")
        self.assertEqual(call[1][1], "  fixture pass  ")
        self.assertEqual(call[2], {"save_login": True, "remember_me": True})
        self.assertEqual(panel._password.text(), "")
        self.assertTrue(panel._management.isVisible())
        # An unlinked project shows no Push in the selector's compact footer.
        self.assertFalse(panel._push_btn.isVisible())
        self.assertFalse(panel._save_login.isVisible())
        self.assertFalse(panel._remember.isVisible())
        self.assertFalse(panel._security.isVisible())
        self.assertFalse(panel._local_path.isVisible())
        self.assertFalse(panel._name.isVisible())
        panel._forget_login()
        self.wait(lambda: not panel._busy)
        self.assertTrue(next(row for row in self.service.calls if row[0] == "sign_out")[2]["forget_saved"])

    def test_account_loading_and_sign_in_show_a_still_loader_in_place_of_the_form(self):
        self.service.authenticated = False
        self.service.hold = threading.Event()
        panel = CloudSketchPanel(self.backend, None, service=self.service)
        self.widgets.append(panel)
        panel.resize(720, 650)
        panel.show()
        self.wait(lambda: panel._loading.isVisible())
        self.assertEqual(panel._loading_title.text(), "Loading your cloud account")
        self.assertFalse(panel._auth_pages.isVisible(), "the form steps aside while the account loads")
        self.assertFalse(panel._auth_action_pages.isVisible())
        panel._on_job_phase(panel._generation, 1)
        self.assertIn("connection", panel._loading_detail.text())
        panel._on_job_phase(panel._generation - 1, 2)
        self.assertIn("connection", panel._loading_detail.text(), "a stale job cannot move the loader")
        self.assertFalse(panel._loading_elapsed.isVisible())
        with patch.object(CloudSketchPanel, "LOADING_ELAPSED_AFTER_SECONDS", 0):
            panel._tick_loading()
        self.assertTrue(panel._loading_elapsed.isVisible())
        self.assertIn("Still working", panel._loading_elapsed.text())
        self.assertTrue(panel.grab().save(str(self.output / "cloud-account-loading.png")))
        self.service.hold.set()
        self.wait(lambda: not panel._busy)
        self.assertFalse(panel._loading.isVisible())
        self.assertFalse(panel._loading_clock.isActive())
        self.assertTrue(panel._auth_pages.isVisible())

        self.service.hold = threading.Event()
        panel._email.setText("fixture@example.invalid")
        panel._password.setText("fixture pass")
        panel._sign_in()
        self.wait(lambda: panel._loading.isVisible())
        self.assertEqual(panel._loading_title.text(), "Signing in")
        self.assertFalse(panel._auth_pages.isVisible())
        self.assertFalse(panel._forget_btn.isVisible())
        self.assertEqual(panel._password.text(), "fixture pass", "the typed form is kept, only hidden")
        self.service.hold.set()
        self.wait(lambda: not panel._busy)
        self.assertFalse(panel._loading.isVisible())
        self.assertTrue(panel._management.isVisible())

    def test_push_and_pull_stay_available_when_the_sketch_list_cannot_load(self):
        # The reported "missing" buttons: one failed list refresh hid them for a linked sketch.
        self.service.pull_project("fixture", destination=self.local)
        self.service.list_error = True
        panel = self.panel()
        self.assertIn("refresh failed", panel._status.text())
        for button in (panel._push_btn, panel._pull_btn, panel._history_btn):
            self.assertTrue(button.isVisible(), button.text())
            self.assertTrue(button.isEnabled(), button.text())
        self.assertEqual(panel._linked.text(), "Open sketch: Current cloud sketch", "No version number, and no time yet")

    def test_sign_in_only_dialog_closes_once_signed_in_and_lists_no_sketches(self):
        # Secret Keys' Cloud Keys opens the Cloud window only to sign in: the sketch list never opens.
        self.service.authenticated = False
        dialog = CloudSketchDialog(self.backend, sign_in_only=True)
        self.widgets.append(dialog)
        dialog.show()
        panel = dialog.panel
        self.wait(lambda: not panel._busy)
        self.assertTrue(panel._login_fields.isVisible())
        panel._email.setText("fixture@example.invalid")
        panel._password.setText("bad-password")
        panel._sign_in()
        self.wait(lambda: not panel._busy)
        self.assertTrue(dialog.isVisible(), "A failed sign-in keeps the window open")
        panel._password.setText("fixture pass")
        panel._sign_in()
        self.wait(lambda: not dialog.isVisible())
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertNotIn("list", [call[0] for call in self.service.calls])
        # A kept sign-in restored as the window opens closes it as well.
        again = CloudSketchDialog(self.backend, sign_in_only=True)
        self.widgets.append(again)
        again.show()
        self.wait(lambda: not again.isVisible())
        self.assertEqual(again.result(), QDialog.DialogCode.Accepted)
        self.assertNotIn("list", [call[0] for call in self.service.calls])

    def test_cloud_button_offers_upload_for_a_local_sketch_and_push_pull_for_a_cloud_one(self):
        dialog = CloudSketchDialog(self.backend)
        self.widgets.append(dialog)
        dialog.show()
        panel = dialog.panel
        self.wait(lambda: not panel._busy)
        self.assertTrue(panel._state.get("authenticated"))
        sync = (panel._push_btn, panel._pull_btn, panel._history_btn)
        self.assertEqual([button.isVisible() for button in sync], [False] * 3)
        self.assertTrue(panel._upload_btn.isVisible() and panel._upload_btn.isEnabled())
        self.assertIn("local sketch", panel._linked.text())
        self.service.pull_project("fixture", destination=self.local)
        panel._refresh()
        self.wait(lambda: not panel._busy)
        self.assertTrue(all(button.isVisible() and button.isEnabled() for button in sync))
        self.assertFalse(panel._upload_btn.isVisible())
        for widget in (panel._sketches, panel._sketch_header, panel._open_btn, panel._empty):
            self.assertFalse(widget.isVisible(), "the Cloud button shows no list of sketches")
        self.assertNotIn("list", [call[0] for call in self.service.calls], "and never loads one")
        self.assertEqual(panel._linked.text(), "Open sketch: Sensor sketch\nUpdated "
                         + datetime.fromtimestamp(1791619200).strftime("%b %d, %Y %H:%M"))

    def upload_and_answer(self, answer, *, warning="", confirmed=True):
        workspace = QWidget()
        self.widgets.append(workspace)
        workspace.project_session_warning = lambda: warning
        self.backend.open_project = Mock(return_value={"success": True})
        dialog = CloudSketchDialog(self.backend, workspace)
        self.widgets.append(dialog)
        dialog.show()
        self.wait(lambda: not dialog.panel._busy)
        with patch.object(QMessageBox, "exec", return_value=answer) as asked, \
                patch("main.qt.session_confirmation.confirm_session_end", return_value=confirmed):
            dialog.panel._upload_btn.click()
            self.wait(lambda: asked.called)
            self.wait(lambda: not dialog.panel._busy)
        return dialog

    def test_upload_offers_to_work_on_the_cloud_copy_in_this_window(self):
        dialog = self.upload_and_answer(QMessageBox.StandardButton.Yes)
        call = next(row for row in self.service.calls if row[0] == "upload")
        self.assertEqual(call[1], (str(self.local), None), "the open sketch itself, without a folder question")
        self.backend.open_project.assert_called_once_with(str(self.root / "cloud-copy"))
        self.backend.open_project_window.assert_not_called()
        self.assertFalse(dialog.isVisible())
        self.assertEqual((self.local / "Sensor.ino").read_text(encoding="utf-8"), "// local fixture\n")

    def test_declining_the_cloud_copy_keeps_the_local_sketch_open(self):
        dialog = self.upload_and_answer(QMessageBox.StandardButton.No)
        self.assertNotIn("pull", [row[0] for row in self.service.calls])
        self.backend.open_project.assert_not_called()
        self.assertTrue(dialog.isVisible())
        self.assertIn("Uploaded", dialog.panel._status.text())

    def test_live_sessions_are_named_before_the_cloud_copy_replaces_the_sketch(self):
        dialog = self.upload_and_answer(QMessageBox.StandardButton.Yes, warning="This will end Bash.", confirmed=False)
        self.backend.open_project.assert_not_called()
        self.backend.open_project_window.assert_not_called()
        self.assertIn("stays open", dialog.panel._status.text())

    def test_auth_screens_are_separate_and_sketch_actions_require_sign_in(self):
        self.service.authenticated = False
        panel = self.panel()
        self.assertTrue(panel._login_fields.isVisible())
        self.assertFalse(panel._register_fields.isVisible())
        self.assertTrue(panel._create_btn.isVisible())
        self.assertFalse(panel._management.isVisible())
        self.assertFalse(panel._sync_actions.isVisible())
        for button in (panel._refresh_btn, panel._upload_btn, panel._open_btn,
                       panel._push_btn, panel._pull_btn, panel._history_btn):
            self.assertFalse(button.isVisible(), button.text())
        before = len(self.service.calls)
        panel._upload_local()
        panel._open_cloud()
        panel._push_current()
        panel._pull_current()
        panel._load_history()
        self.assertEqual(len(self.service.calls), before)
        panel._show_create_account()
        self.assertFalse(panel._login_fields.isVisible())
        self.assertTrue(panel._register_fields.isVisible())
        self.assertTrue(panel._register_btn.isVisible())
        self.assertTrue(panel._back_to_sign_in.isVisible())
        panel._register_email.setText("new@example.invalid")
        panel._register_password.setText("secret1")
        panel._register_confirm.setText("different")
        panel._create_account()
        self.assertIn("do not match", panel._status.text())
        self.assertEqual(len(self.service.calls), before)

    def test_open_uses_separate_window_and_preserves_existing_working_copy(self):
        panel = self.panel()
        panel._open_cloud()
        self.wait(lambda: not panel._busy)
        working = str(self.service.working_directory("fixture"))
        self.backend.open_project_window.assert_called_once_with(working)
        # The same sketch, unchanged on both sides: it opens without asking.
        panel._open_cloud()
        self.wait(lambda: not panel._busy)
        self.assertEqual(self.backend.open_project_window.call_count, 2)
        path = self.service.working_directory("fixture") / "Sensor.ino"
        path.write_text("// unsaved closed local changes\n")
        # Changed here: the prompt says the sketch is already on this computer and offers to open it.
        with patch("main.qt.cloud_sketch_panel._CloudLocalReplaceDialog") as dialog:
            dialog.OPEN_LOCAL = _CloudLocalReplaceDialog.OPEN_LOCAL
            dialog.return_value.exec.return_value = _CloudLocalReplaceDialog.OPEN_LOCAL
            panel._open_cloud()
            self.wait(lambda: not panel._busy)
        prompt = dialog.call_args.args[0]
        self.assertEqual((prompt["root"], prompt["edited"], prompt["moved"]), (working, True, False))
        self.assertEqual(self.backend.open_project_window.call_args.args, (working,))
        self.assertEqual(self.backend.open_project_window.call_count, 3)
        self.assertEqual(sum(row[0] == "pull" for row in self.service.calls), 1)
        self.assertEqual(path.read_text(), "// unsaved closed local changes\n")
        # Use cloud replaces it, only when chosen.
        with patch("main.qt.cloud_sketch_panel._CloudLocalReplaceDialog") as dialog:
            dialog.OPEN_LOCAL = _CloudLocalReplaceDialog.OPEN_LOCAL
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            panel._open_cloud()
            self.wait(lambda: not panel._busy)
        self.assertEqual([row[2].get("destination", row[1][1]) for row in self.service.calls if row[0] == "pull"][-1],
                         working)
        self.assertEqual(path.read_text(), "// cloud snapshot\n")
        self.assertEqual(self.backend.open_project_window.call_count, 4)

    def test_local_name_collision_can_open_the_local_project_instead(self):
        panel = self.panel()
        existing = self.root / "existing"
        existing.mkdir()
        collision = CloudLocalConflict(existing, "fixture", "Sensor sketch", "fixture-state", 3)
        self.service.working_directory = Mock(side_effect=collision)
        with patch("main.qt.cloud_sketch_panel._CloudLocalReplaceDialog") as dialog:
            dialog.OPEN_LOCAL = _CloudLocalReplaceDialog.OPEN_LOCAL
            dialog.return_value.exec.return_value = _CloudLocalReplaceDialog.OPEN_LOCAL
            panel._open_cloud()
            self.wait(lambda: not panel._busy)
        self.assertFalse(any(row[0] == "pull" for row in self.service.calls))
        self.backend.open_project_window.assert_called_once_with(str(existing))

    def test_open_passes_worker_window_lookup_and_focuses_legacy_copy(self):
        panel = self.panel()
        original = self.root / "legacy-copy"
        original.mkdir()
        source = original / "Sensor.ino"
        source.write_bytes(b"// saved legacy edit\n")
        owner_thread = threading.get_ident()
        def resolve(sketch_id, sketch_name=None, *, is_project_open=None, simulator=None):
            self.assertNotEqual(threading.get_ident(), owner_thread)
            self.assertTrue(is_project_open(original))
            return original
        with patch.object(self.service, "working_directory", side_effect=resolve), \
             patch("main.core.config.find_project_window", return_value=object()):
            panel._open_cloud()
            self.wait(lambda: not panel._busy)
        self.backend.open_project_window.assert_called_once_with(str(original))
        self.assertFalse(any(row[0] == "pull" for row in self.service.calls))
        self.assertEqual(source.read_bytes(), b"// saved legacy edit\n")

    def test_local_name_collision_cancel_never_downloads_or_opens(self):
        panel = self.panel()
        collision = CloudLocalConflict(self.root / "existing", "fixture", "Sensor sketch", "fixture-state", 3)
        self.service.working_directory = Mock(side_effect=collision)
        with patch("main.qt.cloud_sketch_panel._CloudLocalReplaceDialog") as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
            panel._open_cloud()
            self.wait(lambda: not panel._busy)
        self.assertFalse(any(row[0] == "pull" for row in self.service.calls))
        self.backend.open_project_window.assert_not_called()
        self.assertIn("cancelled", panel._status.text())
        self.assertFalse(self.backend._cloud_project_operation)

    def test_local_name_collision_replace_passes_both_guards_and_opens_existing_path(self):
        panel = self.panel()
        existing = self.root / "existing"
        collision = CloudLocalConflict(existing, "fixture", "Sensor sketch", "fixture-state", 3)
        self.service.working_directory = Mock(side_effect=collision)
        original_pull = self.service.pull_project
        self.service.pull_project = Mock(side_effect=original_pull)
        with patch("main.qt.cloud_sketch_panel._CloudLocalReplaceDialog") as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            panel._open_cloud()
            self.wait(lambda: not panel._busy)
        self.service.pull_project.assert_called_once()
        args, kwargs = self.service.pull_project.call_args
        kwargs = dict(kwargs)
        self.assertEqual(args, ("fixture",))
        guard = kwargs.pop("publication_guard")
        self.assertTrue(callable(guard))
        self.assertEqual(kwargs, dict(destination=str(existing), replace_existing=True,
                                     expected_local_state="fixture-state", expected_revision=3))
        self.backend.open_project_window.assert_called_once_with(str(existing))
        self.assertFalse(self.backend._cloud_project_operation)

    def test_local_replacement_rechecks_open_window_at_publication(self):
        panel = self.panel()
        existing = self.root / "existing"
        conflict = {"root": str(existing), "name": "Sensor sketch", "sketch_id": "fixture",
                    "local_state": "fixture-state", "revision": 3}
        with patch("main.core.config.find_project_window", side_effect=[None, None, object()]), \
             patch("main.qt.cloud_sketch_panel._CloudLocalReplaceDialog") as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            panel._resolve_local_conflict(conflict)
            self.wait(lambda: not panel._busy)
        self.assertIn("Close its workspace", panel._status.text())
        self.backend.open_project_window.assert_not_called()
        self.assertFalse((existing / "Sensor.ino").exists())
        self.assertFalse(self.backend._cloud_project_operation)

    def test_local_name_collision_refuses_an_open_target(self):
        panel = self.panel()
        existing = self.root / "existing"
        conflict = {"root": str(existing), "name": "Sensor sketch", "sketch_id": "fixture",
                    "local_state": "fixture-state", "revision": 3}
        with patch("main.core.config.find_project_window", return_value=object()), \
             patch("main.qt.cloud_sketch_panel._CloudLocalReplaceDialog") as dialog:
            panel._resolve_local_conflict(conflict)
            dialog.assert_not_called()
        self.assertIn("Close that workspace", panel._status.text())
        self.assertFalse(any(row[0] == "pull" for row in self.service.calls))

    def test_local_replacement_prompt_defaults_to_open_local_and_fits_compact_palettes(self):
        panel = self.panel()
        conflict = {"root": str(self.root / ("long name Ω " * 15)), "name": "Long sketch Ω " * 6}
        linked = dict(conflict, edited=True, moved=True)
        dialog = _CloudLocalReplaceDialog(linked, panel)
        self.widgets.append(dialog)
        self.assertEqual(dialog.windowTitle(), "Sketch already on this computer")
        self.assertEqual(dialog.replace_button.text(), "Use cloud")
        dialog.close()
        for mode in ("default", "light", "solarized_dark"):
            APP.setStyleSheet(build_stylesheet(mode))
            panel.apply_theme(mode)
            dialog = _CloudLocalReplaceDialog(conflict, panel)
            self.widgets.append(dialog)
            dialog.show()
            self.settle_layout()
            self.assertTrue(dialog.open_button.isDefault())
            self.assertFalse(dialog.cancel_button.isDefault())
            self.assertFalse(dialog.replace_button.isDefault())
            self.assert_visible_in_ancestors(dialog.cancel_button)
            self.assert_visible_in_ancestors(dialog.replace_button)
            self.assert_visible_in_ancestors(dialog.open_button)
            self.assertEqual(dialog._body_scroll.horizontalScrollBar().maximum(), 0)
            scale = os.environ.get("QT_SCALE_FACTOR", "1")
            self.assertTrue(dialog.grab().save(str(self.output / f"{mode}-local-replace-scale-{scale}.png")))
            dialog.close()

    def test_signed_in_cloud_dialog_is_simple_and_names_current_sketch(self):
        APP.setStyleSheet(build_stylesheet("default"))
        self.service.pull_project("fixture", destination=self.local)
        self.service.saved = {"email": "fixture@example.invalid", "password": "fixture pass"}
        dialog = CloudSketchDialog(self.backend)
        dialog.panel.apply_theme("default")
        self.widgets.append(dialog)
        dialog.show()
        self.wait(lambda: not dialog.panel._busy)
        panel = dialog.panel
        self.assertIn("Sensor sketch", panel._linked.text())
        self.assertNotIn("local", panel._linked.text())
        self.assertFalse(hasattr(panel, "_connection"))
        self.assertNotIn("Sign in", panel._status.text())
        self.assertTrue(panel._push_btn.isVisible())
        compact = panel.width() < 480
        self.assertEqual(panel._push_btn.text(), "Push" if compact else "Push changes")
        self.assertEqual(panel._pull_btn.text(), "Pull" if compact else "Pull latest")
        for button in (panel._push_btn, panel._pull_btn, panel._history_btn):
            geometry = QRect(button.mapTo(panel, QPoint()), button.size())
            self.assertTrue(panel.rect().contains(geometry), (button.text(), geometry, panel.size()))
            self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 16)
        for widget in (panel._save_login, panel._remember, panel._security,
                       panel._forget_btn, panel._local_path, panel._name):
            self.assertFalse(widget.isVisible(), widget.objectName())
        self.assertTrue(panel._forget_action.isVisible())
        from main.qt.responsive import work_area
        from src.modules.ui_metrics import preferred_size
        fitted_size = preferred_size(work_area(dialog), 540, 360)
        from main.qt.window_frame import DIALOG_BAR
        # The app's own title bar stands above the room the page asked for.
        self.assert_native_size(dialog, (fitted_size[0], fitted_size[1] + DIALOG_BAR))
        self.assertTrue(dialog.screen().availableGeometry().contains(dialog.frameGeometry()))
        if fitted_size == (540, 360):
            self.assertEqual(panel._scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(dialog.grab().save(str(self.output / "simple-cloud-window.png")))

    def test_upload_folder_name_are_only_shown_when_requested(self):
        panel = self.panel()
        dialog = _CloudUploadDialog(str(self.local), panel)
        self.widgets.append(dialog)
        self.assertEqual(dialog.folder.text(), str(self.local))
        self.assertEqual(dialog.name.text(), "local")
        dialog.name.setText("My sensor")
        with patch("main.qt.cloud_sketch_panel._CloudUploadDialog", return_value=dialog), \
                patch.object(dialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel._show_upload()
        self.wait(lambda: not panel._busy)
        call = next(row for row in self.service.calls if row[0] == "upload")
        self.assertEqual(call[1], (str(self.local), "My sensor"))
        self.assertFalse(panel._local_path.isVisible())
        self.assertFalse(panel._name.isVisible())

    def test_source_busy_save_ack_and_editor_freeze_are_scoped(self):
        parent = QWidget()
        self.widgets.append(parent)
        editor = QWidget(parent)
        editor._autosave_enabled = True
        editor._autosave_timer = QTimer(editor)
        editor._autosave_timer.start(1000)
        callbacks = []
        editor.trigger_save_all = lambda **kwargs: callbacks.append(kwargs)
        parent._editor_panel = editor
        self.backend.modified_files = {str(self.local / "Sensor.ino"): True}
        panel = self.panel(parent)
        panel._upload_local()
        self.assertTrue(panel._waiting_for_save)
        self.assertFalse(any(row[0] == "upload" for row in self.service.calls))
        self.backend.modified_files.clear()
        self.service.hold = threading.Event()
        callbacks[0]["callback"]()
        self.assertTrue(self.backend._cloud_project_operation)
        self.assertFalse(editor.isEnabled())
        self.assertFalse(editor._autosave_timer.isActive())
        self.assertFalse(editor._autosave_enabled)
        self.service.hold.set()
        self.wait(lambda: not panel._busy)
        self.assertFalse(self.backend._cloud_project_operation)
        self.assertTrue(editor.isEnabled())
        self.assertTrue(editor._autosave_enabled)
        self.backend.emit.assert_any_call("operation:phase", {"phase": "cloud_sync", "op": "cloud_sync", "is_busy": True, "can_stop": False})

    def test_busy_action_and_pending_review_refuse_source_mutation(self):
        panel = self.panel()
        self.backend.active_operation = "compile"
        panel._upload_local()
        self.assertFalse(any(row[0] == "upload" for row in self.service.calls))
        self.backend.active_operation = None
        self.backend.ai_review_manager = SimpleNamespace(has_any_pending_ai_edits=lambda: True)
        panel._upload_local()
        self.assertFalse(any(row[0] == "upload" for row in self.service.calls))
        self.assertIn("pending AI", panel._status.text())

    def test_history_revision_restore_and_push_revision_refresh(self):
        self.service.pull_project("fixture", destination=self.local)
        panel = self.panel()
        panel._push_current()
        self.wait(lambda: not panel._busy)
        call = next(row for row in self.service.calls if row[0] == "push")
        self.assertEqual(call[1], (str(self.local), "fixture", 3))
        self.assertEqual(panel._status.text(),
                         f"Cloud sketch updated {datetime.fromtimestamp(1791622800).strftime('%b %d, %Y %H:%M')}.")
        self.backend.refresh_cloud_project_link.assert_called_once_with()
        panel._load_history()
        self.wait(lambda: not panel._busy)
        self.assertEqual([panel._revisions.itemText(i) for i in range(2)],
                         [datetime.fromtimestamp(seconds).strftime("%b %d, %Y %H:%M:%S")
                          for seconds in (1791619200, 1791532800)])
        panel._revisions.setCurrentIndex(1)
        with patch("main.qt.cloud_sketch_panel.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            panel._restore_revision()
        self.wait(lambda: not panel._busy)
        pulls = [row for row in self.service.calls if row[0] == "pull"]
        self.assertEqual(pulls[-1][1][2], 2)

    def test_connection_retry_uses_existing_service_without_configuration_writes(self):
        panel = self.panel()
        self.assertFalse(hasattr(panel, "_check_connection"))
        self.assertFalse(hasattr(panel, "_check_connection_btn"))
        self.wait(lambda: not panel._busy)
        self.assertIn("connectivity", [call[0] for call in self.service.calls])
        self.assertNotIn("configuration", [call[0] for call in self.service.calls])


    def test_account_delete_requires_confirmation_and_literal_password(self):
        panel = self.panel()
        with patch("main.qt.cloud_sketch_panel.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            panel._delete_account()
        self.assertFalse(any(row[0] == "delete" for row in self.service.calls))
        with patch("main.qt.cloud_sketch_panel.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
                patch("main.qt.cloud_sketch_panel.QInputDialog.getText", return_value=(" fixture password ", True)):
            panel._delete_account()
        self.wait(lambda: not panel._busy)
        self.assertEqual(next(row for row in self.service.calls if row[0] == "delete")[1], (" fixture password ",))
        self.assertFalse(panel._state["authenticated"])
        self.assertEqual(panel._sketches.count(), 0)

    def test_forgot_password_mails_the_typed_address_only(self):
        self.service.authenticated = False
        panel = self.panel()
        self.assertTrue(panel._forgot_btn.isVisible())
        self.assertTrue(panel._forgot_btn.isEnabled())
        before = len(self.service.calls)
        panel._email.clear()
        panel._forgot_password()
        self.assertEqual(len(self.service.calls), before, "Without an address nothing is sent")
        self.assertIn("Enter your email address", panel._status.text())
        panel._email.setText(" fixture@example.invalid ")
        panel._forgot_password()
        self.wait(lambda: not panel._busy)
        self.assertEqual(next(row for row in self.service.calls if row[0] == "reset")[1], ("fixture@example.invalid",))
        self.assertIn("password reset email", panel._status.text())
        panel._show_create_account()
        self.assertFalse(panel._forgot_btn.isVisible(), "Forgot password belongs to the sign-in screen")

    def test_change_password_asks_current_and_matching_new_passwords(self):
        import main.qt.cloud_sketch_panel as module
        panel = self.panel()
        self.assertTrue(panel._change_password_action.isEnabled())
        answers = []

        def answer(dialog):
            dialog.current.setText(" old secret ")
            dialog.new.setText("new secret")
            dialog.confirm.setText("new secrex")
            answers.append((dialog.confirm_button.isEnabled(), dialog.problem.text()))
            dialog.confirm.setText("new secret")
            answers.append((dialog.confirm_button.isEnabled(), dialog.problem.text()))
            self.assertEqual(dialog.new.echoMode(), QLineEdit.EchoMode.Password)
            return QDialog.DialogCode.Accepted

        with patch.object(module._CloudPasswordDialog, "exec", new=answer):
            panel._change_password()
        self.wait(lambda: not panel._busy)
        self.assertEqual(answers, [(False, "The new passwords do not match."), (True, "")])
        self.assertEqual(next(row for row in self.service.calls if row[0] == "change_password")[1],
                         (" old secret ", "new secret"))
        self.assertIn("Password changed", panel._status.text())
        self.assertTrue(panel._state["authenticated"])
        with patch.object(module._CloudPasswordDialog, "exec", new=lambda dialog: QDialog.DialogCode.Rejected):
            panel._change_password()
        self.assertEqual(sum(row[0] == "change_password" for row in self.service.calls), 1, "Cancel changes nothing")

    def test_successful_pull_survives_failed_list_refresh_and_waits_for_reload(self):
        self.service.pull_project("fixture", destination=self.local)
        parent = QWidget()
        self.widgets.append(parent)
        editor = QWidget(parent)
        editor._autosave_enabled = True
        editor._autosave_timer = QTimer(editor)
        editor._autosave_timer.start(1000)
        editor.reload_from_disk = Mock()
        parent._editor_panel = editor
        reload_callbacks = []
        parent._on_cloud_project_pulled = lambda path, **kwargs: reload_callbacks.append((path, kwargs))
        panel = self.panel(parent)
        pulled = Mock()
        panel.project_pulled.connect(pulled)
        self.service.list_error = True
        with patch("main.qt.cloud_sketch_panel.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            panel._pull_current()
        self.assertTrue(panel._busy, panel._status.text())
        self.wait(lambda: bool(reload_callbacks))
        self.assertTrue(panel._busy)
        self.assertTrue(self.backend._cloud_project_operation)
        self.assertFalse(editor.isEnabled())
        self.assertFalse(editor._autosave_enabled)
        pulled.assert_not_called()
        editor.reload_from_disk.assert_not_called()
        # A page that cannot take the files starts afresh from disk; it never leaves this window locked.
        reload_callbacks[0][1]["failure_callback"]()
        reload_callbacks[0][1]["failure_callback"]()
        editor.reload_from_disk.assert_called_once_with()
        self.assertEqual(len(reload_callbacks), 1)
        self.assertFalse(panel._busy)
        self.assertFalse(self.backend._cloud_project_operation)
        self.assertTrue(editor.isEnabled())
        self.assertFalse(editor._autosave_timer.isActive())
        pulled.assert_called_once_with(str(self.local))
        self.assertIn("refresh failed", panel._status.text().lower())

    def test_busy_cloud_job_blocks_close_and_other_view_worker(self):
        dialog = CloudSketchDialog(self.backend)
        self.widgets.append(dialog)
        dialog.show()
        self.wait(lambda: not dialog.panel._busy)
        other = self.panel()
        self.service.hold = threading.Event()
        dialog.panel._refresh()
        dialog.reject()
        self.assertTrue(dialog.isVisible())
        other._refresh()
        self.assertIn("Another cloud operation", other._status.text())
        self.service.hold.set()
        self.wait(lambda: not dialog.panel._busy)
        dialog.reject()
        self.assertFalse(dialog.isVisible())

    def test_partial_pull_recovery_error_keeps_editor_frozen_until_disk_reload(self):
        self.service.pull_project("fixture", destination=self.local)
        parent = QWidget()
        self.widgets.append(parent)
        editor = QWidget(parent)
        editor._autosave_enabled = True
        editor._autosave_timer = QTimer(editor)
        parent._editor_panel = editor
        reload_callbacks = []
        parent._on_cloud_project_pulled = lambda path, **kwargs: reload_callbacks.append(kwargs)
        panel = self.panel(parent)
        from main.core.cloud_sketch_service import CloudRecoveryError
        error = CloudRecoveryError("Recovery copy remains in the user profile.", project_root=self.local, recovery_dir=self.root / "recovery")
        with patch.object(self.service, "pull_project", side_effect=error), \
                patch("main.qt.cloud_sketch_panel.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            panel._pull_current()
            self.wait(lambda: bool(reload_callbacks))
        self.assertTrue(self.backend._cloud_project_operation)
        self.assertFalse(editor.isEnabled())
        reload_callbacks[0]["callback"]()
        self.assertFalse(self.backend._cloud_project_operation)
        self.assertTrue(editor.isEnabled())
        self.assertIn("Recovery copy", panel._status.text())

    def test_disposed_completion_does_not_open_window(self):
        panel = self.panel()
        self.service.hold = threading.Event()
        panel._open_cloud()
        panel.dispose()
        self.service.hold.set()
        self.wait(lambda: not panel._busy)
        self.backend.open_project_window.assert_not_called()

    def test_project_selector_cloud_tab_and_actual_folder_action(self):
        records = [{"folder": str(self.local), "current": True}]
        with patch("main.core.config.get_open_projects", return_value=records):
            dialog = ProjectDialog(self.backend)
        self.widgets.append(dialog)
        self.assertEqual(dialog._tabs.tabText(dialog._tabs.count() - 1), "Cloud")
        with patch("main.qt.project_dialog.QDesktopServices.openUrl", return_value=True) as opened:
            dialog._open_project_folder()
            self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), self.local)
        dialog.show()
        dialog._tabs.setCurrentIndex(dialog._tabs.count() - 1)
        self.wait(lambda: not dialog._cloud_panel._busy)
        self.choose(dialog._cloud_panel)
        dialog._cloud_panel._open_cloud()
        self.wait(lambda: not dialog._cloud_panel._busy)
        self.assertTrue(dialog.cloud_window_opened)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertIsNone(dialog.selected_project)

    def test_actual_selector_cloud_heading_list_and_actions_stay_aligned(self):
        from src.modules.ui_metrics import WorkArea
        with patch("main.qt.responsive.work_area", return_value=WorkArea(0, 0, 1600, 1000)):
            dialog = ProjectDialog(self.backend)
            self.widgets.append(dialog)
            dialog.show()
            cloud_index = dialog._tabs.count() - 1
            dialog._tabs.setCurrentIndex(cloud_index)
            panel = dialog._cloud_panel
            self.wait(lambda: not panel._busy)
            self.choose(panel)
            for mode in ("default", "light", "solarized_dark"):
                APP.setStyleSheet(build_stylesheet(mode))
                dialog._apply_dialog_theme(mode)
                panel.apply_theme(mode)
                for width, height in ((720, 560), (900, 650), (400, 360), (400, 312)):
                    if APP.platformName() == "windows" or (sys.platform.startswith("linux") and APP.platformName() == "xcb"):
                        # Couple native DPI with this monitor's real work area;
                        # offscreen fixtures retain the exact 720x560 selector.
                        area = dialog.screen().availableGeometry()
                        width, height = min(width, area.width() - 24), min(height, area.height() - 48)
                    dialog.resize(width, height)
                    self.settle_layout()
                    # Native Qt can apply the previous tab/layout minimum before
                    # resizeEvent dispatches compact margins and action labels.
                    # Request the same size once after that reflow, retaining
                    # exact final dimensions and all reading/visibility checks.
                    dialog.resize(width, height)
                    self.settle_layout()
                    # fit_dialog declares the hard minimum explicitly. Qt may
                    # size below the layout's advisory minimumSizeHint on a
                    # short monitor (Windows at 200% clamps this dialog to 312):
                    # only the sketch list's scroll viewport may give up height,
                    # and the checks below prove every action stays reachable.
                    expected_height = max(dialog.minimumHeight(), height)
                    if APP.platformName() == "windows" and dialog.height() != expected_height:
                        # Windows' minimum track size may instead follow the layout's
                        # advisory minimum (330 rather than 312 at 200%, run to run).
                        # Either fits the work area; nothing taller than the advisory minimum is allowed.
                        advisory = max(expected_height, dialog.minimumSizeHint().height())
                        self.assertGreaterEqual(dialog.height(), expected_height)
                        self.assertLessEqual(dialog.height(), advisory)
                        self.assertLessEqual(dialog.height(), dialog.screen().availableGeometry().height())
                        expected_height = dialog.height()
                    self.assert_native_size(dialog, (width, expected_height))
                    self.assert_only_scrolling_content_yields(dialog, panel)
                    self.assert_compact_sketch_header(panel)
                    self.reveal_in_scroll_ancestors(panel._refresh_btn)
                    self.assert_visible_in_ancestors(panel._refresh_btn)
                    for button in (panel._upload_btn, panel._open_btn):
                        self.reveal_in_scroll_ancestors(button)
                        self.assert_visible_in_ancestors(button)
                    if width > 400 and self.has_room_for_full_sketch_list(panel):
                        self.assertEqual(panel._scroll.verticalScrollBar().maximum(), 0)
                        self.assertGreater(panel._sketches.height(), panel._sketch_header.height() * 3)
                        account_bounds = QRect(panel._account_card.mapTo(panel, QPoint()), panel._account_card.size())
                        for widget in (panel._sync_actions, panel._status):
                            bounds = QRect(widget.mapTo(panel, QPoint()), widget.size())
                            self.assert_native_coordinate(bounds.left(), account_bounds.left())
                            self.assert_native_coordinate(bounds.right(), account_bounds.right())
                    self.assertTrue(dialog.grab().save(str(self.output / f"{mode}-selector-cloud-{width}-{height}.png")))
                dialog.resize(720, 560)
                dialog._tabs.setCurrentIndex(0)
                dialog._tabs.setCurrentIndex(cloud_index)
                self.settle_layout()
                self.assert_compact_sketch_header(panel)
                self.assertEqual(panel._selected_sketch()["id"], "fixture")

    def test_compact_cloud_dialog_long_values_keep_reading_space(self):
        from src.modules.ui_metrics import WorkArea
        with patch("main.qt.responsive.work_area", return_value=WorkArea(0, 0, 1600, 1000)):
            self.service.pull_project("fixture", destination=self.local)
            dialog = CloudSketchDialog(self.backend)
            self.widgets.append(dialog)
            dialog.show()
            self.wait(lambda: not dialog.panel._busy)
            self.check_long_values(dialog.panel, "cloud")  # The Cloud button's window: this sketch alone.
            self.check_long_values(self.panel(), "cloud-list")  # The Project window's list.

    def check_long_values(self, panel, label):
        window, lists = panel.window(), panel._sketches.isVisible()
        buttons = [panel._push_btn, panel._pull_btn, panel._history_btn]
        if lists:
            buttons += [panel._upload_btn, panel._open_btn, panel._refresh_btn]
        name = "LongCloudSketchName" * 15
        email = "long.cloud.account." * 10 + "@example.invalid"
        status = "\n".join(["Cloud refresh failed. Check the connection and try refreshing again."] * 5)
        state = dict(panel._state)
        state["account"] = dict(state["account"], email=email)
        state["sketches"] = [dict(self.service.rows[0], name=name)]
        state["link"] = dict(state["link"], name=name)
        panel._apply_state(state)
        panel._status.setText(status)
        for mode in ("default", "light", "solarized_dark"):
            APP.setStyleSheet(build_stylesheet(mode))
            panel.apply_theme(mode)
            for width, height in ((590, 580), (400, 360), (360, 300)):
                window.resize(width, height)
                self.settle_layout()
                if lists:
                    self.assert_compact_sketch_header(panel)
                self.assertEqual(panel._scroll.horizontalScrollBar().maximum(), 0)
                for widget in (panel._account_summary, panel._status):
                    self.assert_visible_in_ancestors(widget)
                    self.assertFalse(widget.wordWrap())
                    shortened = widget.fontMetrics().elidedText(widget.text(), Qt.TextElideMode.ElideRight,
                                                               widget.contentsRect().width())
                    self.assertNotEqual(shortened, widget.text())
                self.assertEqual(panel._status.height(), panel._status.fontMetrics().height())
                for button in buttons:
                    self.assert_visible_in_ancestors(button)
                self.assertIn(name, panel._sketches.item(0).toolTip())
                self.assertEqual(panel._account_summary.toolTip(), email)
                self.assertEqual(panel._status.toolTip(), status)
                self.assertIn(name, panel._linked.toolTip())
                if height >= 360:
                    self.assertEqual(panel._scroll.verticalScrollBar().maximum(), 0)
                    if lists:
                        self.assertGreaterEqual(panel._sketches.height(), 48)
                self.assertTrue(window.grab().save(str(self.output / f"{mode}-{label}-long-values-{width}-{height}.png")))

    def test_cards_follow_viewport_changes_without_resizing_the_panel(self):
        panel = self.panel()
        for mode in ("default", "light", "solarized_dark"):
            APP.setStyleSheet(build_stylesheet(mode))
            panel.apply_theme(mode)
            self.settle_layout()
            original = panel.size()
            for gutter in (90, 0):
                # A native scroll gutter/screen transition can narrow only the
                # viewport; fixed cards used to retain their previous widths.
                panel._scroll.setViewportMargins(0, 0, gutter, 0)
                self.settle_layout()
                self.assertEqual(panel.size(), original)
                width = min(700, panel._scroll.viewport().width() - 16)
                self.assertEqual(panel._account_card.width(), width)
                self.assertEqual(panel._management.width(), width)
                self.assertEqual(panel._scroll.horizontalScrollBar().maximum(), 0)
                self.assertFalse(panel._content_fit_timer.isActive())
        panel.dispose()
        self.assertFalse(panel._content_fit_timer.isActive())

    def test_many_sketches_scroll_inside_card_and_empty_header_stays_at_top(self):
        from src.modules.ui_metrics import WorkArea
        self.service.rows = [dict(self.service.rows[0], id=f"fixture-{index}", name=f"Sensor sketch {index + 1}")
                             for index in range(20)]
        with patch("main.qt.responsive.work_area", return_value=WorkArea(0, 0, 1600, 1000)):
            APP.setStyleSheet(build_stylesheet("default"))
            dialog = ProjectDialog(self.backend)
            self.widgets.append(dialog)
            dialog.show()
            dialog._tabs.setCurrentIndex(dialog._tabs.count() - 1)
            panel = dialog._cloud_panel
            panel.apply_theme("default")
            self.wait(lambda: not panel._busy)
            self.settle_layout()
            self.assert_compact_sketch_header(panel)
            if self.has_room_for_full_sketch_list(panel):
                self.assertEqual(panel._scroll.verticalScrollBar().maximum(), 0)
            self.assertGreater(panel._sketches.verticalScrollBar().maximum(), 0)
            header_geometry, footer_geometry = panel._sketch_header.geometry(), panel._sync_actions.geometry()
            outer_position = panel._scroll.verticalScrollBar().value()
            panel._sketches.setCurrentRow(19)
            panel._sketches.scrollToBottom()
            self.settle_layout()
            self.assertEqual(panel._sketch_header.geometry(), header_geometry)
            self.assertEqual(panel._sync_actions.geometry(), footer_geometry)
            self.assertEqual(panel._scroll.verticalScrollBar().value(), outer_position)
            self.reveal_in_scroll_ancestors(panel._refresh_btn)
            self.assert_visible_in_ancestors(panel._refresh_btn)
            self.reveal_in_scroll_ancestors(panel._open_btn)
            self.assert_visible_in_ancestors(panel._open_btn)
            self.assertTrue(dialog.grab().save(str(self.output / "selector-cloud-many-sketches.png")))
            self.service.rows = []
            panel._refresh()
            self.wait(lambda: not panel._busy)
            self.settle_layout()
            self.assert_compact_sketch_header(panel)
            self.assertTrue(panel._empty.isVisible())
            self.assertFalse(panel._open_btn.isEnabled())
            self.reveal_in_scroll_ancestors(panel._refresh_btn)
            self.assert_visible_in_ancestors(panel._refresh_btn)
            self.reveal_in_scroll_ancestors(panel._upload_btn)
            self.assert_visible_in_ancestors(panel._upload_btn)
            self.assertTrue(dialog.grab().save(str(self.output / "selector-cloud-empty.png")))

    def test_signed_out_selector_keeps_centered_account_view(self):
        from src.modules.ui_metrics import WorkArea
        self.service.authenticated = False
        with patch("main.qt.responsive.work_area", return_value=WorkArea(0, 0, 1600, 1000)):
            dialog = ProjectDialog(self.backend)
            self.widgets.append(dialog)
            dialog.show()
            dialog._tabs.setCurrentIndex(dialog._tabs.count() - 1)
            panel = dialog._cloud_panel
            self.wait(lambda: not panel._busy)
            for register in (False, True):
                if register:
                    panel._show_create_account()
                else:
                    panel._show_sign_in()
                dialog.resize(720, 560)
                self.settle_layout()
                self.assertFalse(panel._management.isVisible())
                self.assertFalse(panel._sync_actions.isVisible())
                viewport = panel._scroll.viewport()
                content = panel._scroll.widget()
                account_center = panel._account_card.mapTo(content, QPoint()).y() + panel._account_card.height() / 2
                if content.height() <= viewport.height():
                    self.assertLessEqual(abs(account_center - viewport.height() / 2), 2)
                else:
                    # A form taller than the view (larger fonts at 200%, as on Windows) cannot be
                    # centred: it scrolls, and every field stays reachable.
                    self.assertGreater(panel._scroll.verticalScrollBar().maximum(), 0)
                    self.assertGreaterEqual(panel._account_card.mapTo(content, QPoint()).y(), 0)
                    self.assertLessEqual(panel._account_card.mapTo(content, QPoint()).y()
                                         + panel._account_card.height(), content.height())
                self.assertTrue(panel._account_summary.wordWrap())
                self.assertTrue(dialog.grab().save(str(self.output / f"selector-cloud-{'register' if register else 'sign-in'}.png")))

    def test_startup_cloud_login_and_connection_sections_render_all_palettes(self):
        self.service.authenticated = False
        panel = self.panel()
        self.assertFalse(hasattr(panel, "_configure_toggle"))
        self.assertFalse(hasattr(panel, "_configuration_card"))
        self.assertFalse(hasattr(panel, "_connection_section"))
        for mode in ("default", "light", "solarized_dark"):
            APP.setStyleSheet(build_stylesheet(mode))
            panel.apply_theme(mode)
            panel.resize(720, 650)
            panel._scroll.verticalScrollBar().setValue(0)
            APP.processEvents()
            self.assertTrue(panel._email.isVisible())
            self.assertTrue(panel._password.isVisible())
            self.assertTrue(panel._save_login.isVisible())
            self.assertTrue(panel._remember.isVisible())
            self.assertTrue(panel.grab().save(str(self.output / f"{mode}-login.png")))
        viewport_center = panel._scroll.viewport().mapTo(panel, panel._scroll.viewport().rect().center())
        card_center = panel._account_card.mapTo(panel, panel._account_card.rect().center())
        self.assertLessEqual(abs(card_center.x() - viewport_center.x()), 2)
        panel._show_create_account()
        APP.processEvents()
        self.assertTrue(panel._register_fields.isVisible())
        self.assertTrue(panel.grab().save(str(self.output / "create-account.png")))

    def test_palettes_compact_actions_and_sensitive_field_capture_masking(self):
        self.service.pull_project("fixture", destination=self.local)
        panel = self.panel()
        if sys.platform.startswith("linux"):
            # This bare-panel fixture measures synthetic widths. Decorated
            # cloud dialogs/monitor fitting have their own native checks.
            panel.hide()
            panel.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                                 | Qt.WindowType.X11BypassWindowManagerHint)
            panel.show()
        for mode in ("default", "light", "solarized_dark"):
            APP.setStyleSheet(build_stylesheet(mode))
            panel.apply_theme(mode)
            for width, height in ((720, 650), (400, 360), (330, 270)):
                panel.resize(width, height)
                self.settle_layout()
                # Native resizing can apply the previous layout minimum before
                # delivering compact reflow. Retry once after that dispatch.
                panel.resize(width, height)
                self.settle_layout()
                self.assert_native_size(panel, (width, height))
                if (width, height) == (400, 360):
                    self.wait(lambda: panel._scroll.verticalScrollBar().maximum() == 0)
                for button in (panel._upload_btn, panel._open_btn,
                               panel._push_btn, panel._pull_btn, panel._history_btn):
                    geometry = QRect(button.mapTo(panel, QPoint()), button.size())
                    self.assertTrue(panel.rect().contains(geometry), (mode, width, height, button.text(), geometry))
                    self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 16,
                                            (mode, width, height, panel.size(), button.text(), button.size()))
                for button in (panel._refresh_btn,):
                    self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 16)
                if (width, height) == (400, 360):
                    self.assertEqual(panel._scroll.verticalScrollBar().maximum(), 0)
                self.assertFalse(panel._save_login.isVisible())
                self.assertFalse(panel._security.isVisible())
                self.assertEqual(panel._password.echoMode(), QLineEdit.EchoMode.Password)
                self.assertFalse(hasattr(panel, "_configuration_card"))
                self.assertFalse(hasattr(panel, "_configure_toggle"))
                self.assertFalse(hasattr(panel, "_connection_section"))
                self.assertTrue(panel.grab().save(str(self.output / f"{mode}-{width}-{height}.png")))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--render-dir", type=Path, default=RENDER_DIR)
    args, remaining = parser.parse_known_args()
    RENDER_DIR = args.render_dir.resolve()
    if not RENDER_DIR.is_relative_to(ROOT / "temp"):
        parser.error("Cloud UI captures must remain under this checkout's temp directory")
    checks = unittest.main(argv=[sys.argv[0], *remaining], verbosity=2, exit=False)
    exit_code = 0 if checks.result.wasSuccessful() else 1
    for worker in threading.enumerate():
        if worker.name == "MCU_CloudSketch":
            worker.join(3)
            if worker.is_alive():
                print("Cloud UI fixture worker survived owned cleanup.", file=sys.stderr)
                exit_code = 1
    raise SystemExit(exit_code)
