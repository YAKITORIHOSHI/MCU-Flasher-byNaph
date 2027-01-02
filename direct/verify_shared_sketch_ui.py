#!/usr/bin/env python3
"""The windows of Shared Sketch: making IDs in Cloud, and opening one beside Ghost Sketch. Offscreen, with a database in memory.

``--render-dir FOLDER`` also saves a picture of each window in a dark and a light theme."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from direct import verify_shared_sketches as fixture
from main.core import shared_sketches as shared
from main.qt.cloud_sketch_panel import CloudSketchPanel
from main.qt.project_dialog import ProjectDialog
from main.qt.shared_sketch import ShareDialog, SharedSketchDialog
from main.qt.theme import build_stylesheet, register_fonts

APP = QApplication.instance() or QApplication([])
register_fonts()
RENDER = Path(sys.argv.pop(sys.argv.index("--render-dir") + 1)) if "--render-dir" in sys.argv else None
if RENDER:
    sys.argv.remove("--render-dir")
setUpModule = fixture.setUpModule


class SharedWindowChecks(unittest.TestCase):
    person, sketch, files = fixture.SharedChecks.person, fixture.SharedChecks.sketch, fixture.SharedChecks.files

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="shared-ui-", dir=ROOT / "temp" / "audit"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.database = fixture.MemoryDatabase()
        self.owner, self.friend = self.person("owner"), self.person("friend")

    def until(self, condition, seconds=5):
        end = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), end, "The window did not get there")
            QTest.qWait(10)

    def panel(self, service, backend=None, **options):
        backend = backend or SimpleNamespace(sketch_dir_path=None, cloud_sketch_service=service)
        panel = CloudSketchPanel(backend, service=service, **options)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.dispose)
        panel.resize(700, 560)
        panel.show()
        self.until(lambda: panel._initialized and not panel._busy)
        return panel

    def share(self, panel, meta):
        dialog = ShareDialog(panel._service, meta, panel)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.until(lambda: not dialog._busy)
        return dialog

    def enter(self, service, parent=None, **options):
        dialog = SharedSketchDialog(self.panel(service), parent, **options)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        return dialog

    def picture(self, widget, name):
        if RENDER:
            RENDER.mkdir(parents=True, exist_ok=True)
            QTest.qWait(50)
            widget.grab().save(str(RENDER / f"{name}.png"))

    def test_the_owner_makes_copies_and_stops_ids(self):
        meta = self.sketch()
        panel = self.panel(self.owner)
        dialog = self.share(panel, meta)
        self.assertTrue(dialog._limited.isChecked() and dialog._uses.isEnabled() and dialog._list_title.isHidden())
        dialog._uses.setValue(3)
        dialog._make.click()
        self.assertFalse(dialog._make.isEnabled())
        self.until(lambda: not dialog._busy)
        first, = self.owner.shared.rows(meta["id"])
        self.assertEqual((first["limit"], QGuiApplication.clipboard().text()), (3, first["id"]))
        self.assertIn(first["id"], dialog._status.text())
        self.assertLessEqual(dialog._uses.lineEdit().geometry().bottom(), dialog._uses.height())
        dialog._permanent.click()
        self.assertFalse(dialog._uses.isEnabled())
        dialog._make.click()
        self.until(lambda: not dialog._busy)
        self.assertEqual({row["limit"] for row in self.owner.shared.rows(meta["id"])}, {3, shared.PERMANENT})
        self.assertEqual(dialog._list.count(), 2)
        self.picture(dialog, "share")
        buttons = {button.accessibleName(): button for button in dialog.findChildren(QPushButton) if button.isVisible()}
        buttons[f"Copy {first['id']}"].click()
        self.assertEqual(QGuiApplication.clipboard().text(), first["id"])
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.No):
            buttons[f"Stop sharing {first['id']}"].click()
        self.assertEqual(len(self.owner.shared.rows()), 2)
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes):
            buttons[f"Stop sharing {first['id']}"].click()
        self.until(lambda: not dialog._busy)
        self.assertEqual([row["limit"] for row in self.owner.shared.rows()], [shared.PERMANENT])
        self.assertEqual(dialog._list.count(), 1)

    def test_cloud_offers_to_share_the_chosen_and_the_open_sketch(self):
        meta = self.sketch()
        panel = self.panel(self.owner)
        self.assertFalse(panel._share_sketch_action.isEnabled())
        panel._sketches.setCurrentRow(0)
        self.assertTrue(panel._share_sketch_action.isEnabled())
        with patch("main.qt.shared_sketch.ShareDialog") as opened:
            panel._share_sketch_action.trigger()
            self.assertEqual(opened.call_args.args[1]["id"], meta["id"])
        root = self.owner.pull_project(meta["id"])
        backend = SimpleNamespace(sketch_dir_path=root, cloud_sketch_service=self.owner)
        open_sketch = self.panel(self.owner, backend, this_sketch=True)
        self.assertTrue(open_sketch._share_btn.isVisible() and open_sketch._share_btn.isEnabled())
        with patch("main.qt.shared_sketch.ShareDialog") as opened:
            open_sketch._share_btn.click()
            self.assertEqual(opened.call_args.args[1], {"id": meta["id"], "name": "Blink"})
        open_sketch.resize(360, 420)
        QTest.qWait(30)
        for button in (open_sketch._push_btn, open_sketch._pull_btn, open_sketch._history_btn, open_sketch._share_btn):
            self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()), button.text())
        self.picture(open_sketch, "cloud-open-sketch")

    def test_an_id_shows_its_sketch_before_it_takes_a_use(self):
        row = self.owner.shared.create(self.sketch()["id"], 2)
        dialog = self.enter(self.friend)
        self.assertFalse(dialog._open.isEnabled())
        dialog._id.setText("mc-flshr-sktch-")
        QTest.qWait(dialog.CHECK_AFTER_MS + 50)
        self.assertFalse(dialog._busy or dialog._open.isEnabled())
        dialog._id.setText(f" {row['id']} ")
        self.until(lambda: dialog._found is not None)
        self.assertIn("Blink", dialog._preview.text())
        self.assertIn("works 2 more times", dialog._preview.text())
        self.assertEqual(self.owner.shared.rows()[0]["used"], 0)
        self.picture(dialog, "open-id")
        dialog._open.click()
        self.assertFalse(dialog._cancel.isEnabled())
        dialog.reject()  # Escape while it is saved changes nothing
        self.assertTrue(dialog.isVisible())
        self.until(lambda: dialog.folder is not None)
        self.assertFalse(dialog.isVisible())
        self.assertEqual((dialog.folder.parent.name, dialog.folder.name), ("SHARED", "Blink"))
        self.assertEqual(self.owner.shared.rows()[0]["used"], 1)

    def test_a_wrong_or_used_id_says_so(self):
        row = self.owner.shared.create(self.sketch()["id"], 1)
        dialog = self.enter(self.friend)
        dialog._id.setText("mc-flshr-sktch-zzzzzzzz")
        self.until(lambda: "No shared sketch" in dialog._status.text())
        self.assertFalse(dialog._open.isEnabled())
        self.friend.shared.download(row["id"])
        dialog._id.setText(row["id"])
        self.assertEqual(dialog._status.text(), "")
        self.until(lambda: "it is used" in dialog._status.text())
        self.assertTrue(dialog._cancel.isEnabled())
        dialog.reject()
        self.assertIsNone(dialog.folder)

    def test_a_failed_download_can_be_tried_again(self):
        row = self.owner.shared.create(self.sketch()["id"], 2)
        dialog = self.enter(self.friend)
        dialog._id.setText(row["id"])
        self.until(lambda: dialog._found is not None)
        with patch.object(self.friend.shared, "download", side_effect=shared.CloudError("No room on the disk.")):
            dialog._open.click()
            self.until(lambda: not dialog._busy)
        self.assertEqual(dialog._status.text(), "No room on the disk.")
        self.assertTrue(dialog._cancel.isEnabled() and dialog._open.isEnabled() and not dialog._id.isReadOnly())
        dialog._open.click()
        self.until(lambda: dialog.folder is not None)

    def test_a_simulator_project_is_sent_to_the_simulator(self):
        meta = self.sketch("Robot", {"Robot.mcusim": "{}", "sketches/Arm/Arm.ino": fixture.BLINK})
        row = self.owner.shared.create(meta["id"], 1)
        dialog = self.enter(self.friend, refusal="Enter it in the Simulator.")
        dialog._id.setText(row["id"])
        self.until(lambda: dialog._status.text() == "Enter it in the Simulator.")
        self.assertFalse(dialog._open.isEnabled())
        self.assertEqual(self.owner.shared.rows()[0]["used"], 0)
        other = self.enter(self.friend, kinds=(shared.SKETCH, shared.SIMULATOR))
        other._id.setText(row["id"])
        self.until(lambda: other._found is not None)

    def test_someone_signed_out_signs_in_first(self):
        row = self.owner.shared.create(self.sketch()["id"], 1)
        email = self.friend.account_info["email"]
        self.friend.sign_out()
        dialog = self.enter(self.friend)
        dialog._id.setText(row["id"])
        self.until(lambda: dialog._open.text() == "Sign in" and dialog._open.isEnabled())
        self.assertIn("Sign in to your cloud account", dialog._status.text())

        def sign_in(window):
            self.assertIs(window.panel._service, self.friend)
            self.friend.sign_in(email, "fixture-password")
        with patch("main.qt.shared_sketch.CloudSketchDialog.exec", sign_in):
            dialog._open.click()
        self.until(lambda: dialog._found is not None)
        self.assertEqual(dialog._open.text(), "Open sketch")

    def test_the_project_window_opens_the_saved_copy_like_any_sketch(self):
        row = self.owner.shared.create(self.sketch()["id"], 1)
        backend = Mock(spec=["cloud_sketch_service", "sketch_dir_path", "is_busy", "active_operation", "_current_op_phase",
                             "get_recent_projects", "get_default_project_parent", "validate_existing_project_folder",
                             "open_project", "is_ghost_sketch"])
        backend.configure_mock(cloud_sketch_service=self.friend, sketch_dir_path=None, is_busy=False, active_operation=None,
                               _current_op_phase=None, is_ghost_sketch=False)
        backend.get_recent_projects.return_value = []
        backend.get_default_project_parent.return_value = str(self.folder)
        backend.validate_existing_project_folder.return_value = {"success": True, "language": "arduino"}
        backend.open_project.return_value = {"success": True}
        window = ProjectDialog(backend, parent=None)
        self.addCleanup(window.deleteLater)
        window.setStyleSheet(build_stylesheet())
        window._apply_dialog_theme()
        window.show()
        self.assertTrue(window._btn_shared_sketch.isVisible())
        self.assertFalse(window._btn_shared_sketch.autoDefault() or window._btn_shared_sketch.isDefault())
        self.assertGreater(window._btn_shared_sketch.x(), window._btn_ghost_sketch.geometry().right())
        self.picture(window, "project-window")

        def use(dialog):
            dialog.show()
            dialog._id.setText(row["id"])
            self.until(lambda: dialog._found is not None)
            dialog._open.click()
            self.until(lambda: dialog.folder is not None)
        with patch.object(SharedSketchDialog, "exec", use), \
                patch("main.qt.project_dialog.arduino_ready", return_value=True):
            window._btn_shared_sketch.click()
        saved = self.folder / "friend" / "_MCUFlasherByNaph_src" / "SHARED" / "Blink"
        backend.open_project.assert_called_once_with(str(saved))
        self.assertEqual(window.selected_project, saved)
        self.assertEqual(window._open_path_edit.text(), str(saved))


if __name__ == "__main__":
    unittest.main(verbosity=1)
