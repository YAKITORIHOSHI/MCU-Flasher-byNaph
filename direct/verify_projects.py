#!/usr/bin/env python3
"""Hardware-free multi-project checks; all writes stay in owned temp fixtures."""
from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, QRect, QTimer, QStandardPaths, QSize, Qt
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QMessageBox, QWidget
from main.core import config
from main.core.config_store import ConfigSnapshot
from main.core.cloud_sketch_service import CloudSketchService as _REAL_CLOUD_SERVICE
from main.qt.main_window import MCUMainWindow
from main.qt.project_dialog import ProjectDialog, QFileDialog, _RECENT_LANGUAGE_ROLE
from main.qt.sketch_row_delegate import SKETCH_CLOUD_ROLE
from main.qt.toolbar import PrimaryToolbar
from main.qt.theme import build_stylesheet, register_fonts
from main.qt.garbage_collection import install_gui_garbage_collector
from main import web_bridge
from src.modules.ui_metrics import WorkArea

APP = QApplication.instance() or QApplication([])
COLLECTOR = install_gui_garbage_collector(APP)
RENDER_DIR = None
REAL_INSTANCE_IS_ALIVE = config._instance_is_alive

class InertLayoutCloudService:
    """Unconfigured cloud state with no credentials, persistence or requests."""

    configured = False
    is_authenticated = False
    account_info = {}
    secure_storage_status = (False, "Credential saving is unavailable in this fixture.")

    def check_connection(self):
        return False

    def saved_login(self):
        return {}


def isolate_layout_cloud(checks, stack):
    """Keep the actual panel/worker while denying live cloud IO until teardown."""
    from main.qt.cloud_sketch_panel import CloudSketchPanel

    services = []
    previous_threads = set(threading.enumerate())

    def cloud_workers():
        return [thread for thread in threading.enumerate()
                if thread.name == "MCU_CloudSketch" and thread not in previous_threads]

    def create_service(*args, **kwargs):
        service = InertLayoutCloudService()
        services.append(service)
        return service

    guards = []
    for target in ("urllib.request.urlopen", "urllib.request.OpenerDirector.open",
                   "main.core.credential_store.CredentialStore.get",
                   "main.core.credential_store.CredentialStore.set",
                   "main.core.credential_store.CredentialStore.delete",
                   "main.core.credential_store.CredentialStore._windows_api",
                   "main.core.credential_store.CredentialStore._secret_tool"):
        guard = stack.enter_context(patch(target, side_effect=AssertionError(
            "Layout verification attempted live networking or credential access.")))
        guards.append(guard)
    guards.append(stack.enter_context(patch.object(
        _REAL_CLOUD_SERVICE, "__init__", side_effect=AssertionError(
            "Layout verification attempted to construct the live cloud service."))))
    # The panel imports a class alias; the backend property imports it lazily.
    for target in ("main.qt.cloud_sketch_panel.CloudSketchService",
                   "main.core.cloud_sketch_service.CloudSketchService"):
        stack.enter_context(patch(target, side_effect=create_service))

    def finish_cloud():
        panels = [widget for widget in APP.allWidgets()
                  if isinstance(widget, CloudSketchPanel)
                  and any(widget._service is service for service in services)]
        deadline = time.monotonic() + 3
        while (cloud_workers() or any(panel._busy for panel in panels)) and time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(.005)
        checks.assertFalse(cloud_workers(), "Fixture cloud thread outlived its isolation guards.")
        for panel in panels:
            checks.assertFalse(panel._busy, "Fixture cloud worker did not finish before teardown.")
            panel.dispose()
        # Cloud worker exceptions become UI status; check recorded guard calls
        # so an asynchronously caught exception still fails the check.
        for guard in guards:
            guard.assert_not_called()

    # Widget cleanup registered later runs first; patches remain in the stack
    # until panel completions and the isolation assertions have finished.
    checks.addCleanup(finish_cloud)


CHILD = '''
import sys, time, json
from pathlib import Path
from unittest.mock import patch
root, folder, label, operation = sys.argv[1:]
sys.path.insert(0, root)
from main.core import config
folder = Path(folder)
with patch.object(Path, "home", return_value=folder):
    config.LOCAL_GUI_CONFIG = folder / "portable.json"
    config._CONFIG_MEM_SIGNATURE = None
    snapshot = config._load_raw_config()
    (folder / (label + ".ready")).write_text("ready")
    deadline = time.monotonic() + 10
    while not (folder / "go").exists():
        if time.monotonic() > deadline: raise TimeoutError("parent gate")
        time.sleep(.01)
    if operation == "save":
        snapshot.setdefault("instances", {})[config._INSTANCE_ID] = {"label": label}
        snapshot.setdefault("shared", {})[label] = True
        result = config._save_raw_config(snapshot)
    else:
        with patch.object(config, "_instance_is_alive", return_value=True):
            if operation == "project":
                result = config.set_active_sketch_dir(str(folder / "sketch"))
            else:
                result = config.claim_serial_port("COM999")
    (folder / (label + ".result")).write_text(json.dumps(result))
'''


class ProjectChecks(unittest.TestCase):
    def setUp(self):
        (ROOT / "temp/audit").mkdir(parents=True, exist_ok=True)
        self.fixture = tempfile.TemporaryDirectory(dir=ROOT / "temp/audit", prefix="projects-")
        self.addCleanup(self.fixture.cleanup)
        self.folder = Path(self.fixture.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        isolate_layout_cloud(self, self.stack)
        self.stack.enter_context(patch.object(Path, "home", return_value=self.folder))
        self.stack.enter_context(patch.object(config, "LOCAL_GUI_CONFIG", self.folder / "portable.json"))
        self.stack.enter_context(patch.object(config, "_CONFIG_MEM_SIGNATURE", None))
        self.stack.enter_context(patch.object(config, "_CONFIG_MEM_CACHE", {}))
        self.stack.enter_context(patch.object(config, "_CONFIG_MEM_MTIME", 0))
        self.stack.enter_context(patch.object(config, "_INSTANCE_ID", "101"))
        self.stack.enter_context(patch.object(config, "_instance_is_alive", return_value=True))
        # The other product's registry stays inside the fixture too.
        (self.folder / "lite").mkdir()
        self.lite_registry = self.folder / "lite" / "settings.json"
        self.stack.enter_context(patch.object(config, "_peer_instance_registries",
                                              lambda: ((self.lite_registry,),)))
        (self.folder / "sketch").mkdir()
        (self.folder / "sketch/sketch.ino").write_text("void setup() {}\nvoid loop() {}\n")
        self.assertTrue(config._save_raw_config({"instances": {}, "shared": {}}))

    def backend(self):
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api.sketch_dir_path = self.folder / "original"
        api.current_board, api.current_port = "Original target", "COM888"
        api.active_file_path = str(api.sketch_dir_path / "unsaved.ino")
        api.modified_files = {api.active_file_path: True}
        api.is_busy, api.active_operation = True, "compile"
        api.emit = Mock()
        return api

    def wait_for_existing_preview(self, dialog, timeout=3.0):
        deadline = time.monotonic() + timeout
        while dialog._existing_preview_applied_revision != dialog._existing_preview_revision:
            APP.processEvents()
            if time.monotonic() >= deadline:
                self.fail("Existing-project file preview did not finish")
            time.sleep(.005)

    def assert_existing_preview_starts_below_path(self, dialog):
        path_bottom = dialog._open_path_edit.mapToGlobal(
            QPoint(0, dialog._open_path_edit.height())).y()
        preview_top = dialog._preview_box.mapToGlobal(QPoint(0, 0)).y()
        self.assertLessEqual(preview_top - path_bottom, 24)

    def test_startup_leaves_projects_unbound_and_never_creates_an_example(self):
        example = self.folder / "Documents" / "example"
        for saved_dir in ("", str(self.folder / "sketch"), str(example)):
            with self.subTest(saved_dir=saved_dir), \
                 patch.object(web_bridge, "load_gui_config", return_value={"last_sketch_dir": saved_dir}), \
                 patch.object(web_bridge, "get_reset_on_baud_change", return_value=False), \
                 patch.object(web_bridge, "get_project_remembered_board") as remembered:
                api = web_bridge.MCUWebBackendAPI()
                try:
                    self.assertIsNone(api.sketch_dir_path)
                    self.assertEqual(api.get_project_dir(), "")
                    self.assertEqual(api.get_project_files(), [])
                    self.assertEqual(api.get_initial_state()["project"], {
                        "path": "", "name": "", "files": [], "active_file": ""})
                    self.assertEqual(api.get_default_project_parent(), str(self.folder / "Documents"))
                    self.assertIsNone(api.ai_review_manager.project_dir)
                    self.assertIsNone(api.ai_watcher.project_dir)
                    self.assertFalse(api.ai_watcher._timer.isActive())
                    remembered.assert_not_called()
                    self.assertFalse(example.parent.exists())
                finally:
                    api.ai_watcher.shutdown()
                    api.ai_review_manager.shutdown()
                    api._serial_send_queue.stop()

        # Previously generated examples remain user-owned and selectable;
        # a remembered path must not silently bind or alter them at startup.
        example.mkdir(parents=True)
        source = example / "example.ino"
        source.write_text("// user changes\n", encoding="utf-8")
        with patch.object(web_bridge, "load_gui_config", return_value={"last_sketch_dir": str(example)}), \
             patch.object(web_bridge, "get_reset_on_baud_change", return_value=False):
            api = web_bridge.MCUWebBackendAPI()
            try:
                self.assertIsNone(api.sketch_dir_path)
                self.assertEqual(source.read_text(encoding="utf-8"), "// user changes\n")
                self.assertEqual(list(example.iterdir()), [source])
            finally:
                api.ai_watcher.shutdown()
                api.ai_review_manager.shutdown()
                api._serial_send_queue.stop()

    def test_existing_project_path_starts_empty_even_with_an_initial_directory(self):
        (self.folder / "Documents" / "example").mkdir(parents=True)
        for initial_dir in ("", str(self.folder / "sketch"), str(self.folder / "Documents")):
            with self.subTest(initial_dir=initial_dir):
                dialog = ProjectDialog(initial_dir=initial_dir)
                try:
                    self.assertEqual(dialog._open_path_edit.text(), "")
                    self.assertEqual(dialog._existing_preview_lbl.text(), "Choose a folder to preview its files.")
                    self.assertIsNone(dialog.selected_project)
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    APP.processEvents()

    def test_startup_selector_ghost_requires_explicit_activation(self):
        from PySide6.QtTest import QTest
        with patch("main.core.ghost_sketch.create_ghost_project_path",
                   return_value=self.folder / "StartupGhost") as create, \
             patch.object(ProjectDialog, "_browse_folder"):
            dialog = ProjectDialog()
            try:
                dialog.show()
                APP.processEvents()
                self.assertIsNone(dialog.selected_project)
                self.assertFalse(dialog._btn_ghost_sketch.autoDefault())
                self.assertFalse(dialog._btn_ghost_sketch.isDefault())
                # Return on page navigation or a field must leave the startup
                # picker open instead of creating a temporary project.
                for widget in (dialog._tabs.tabBar(), dialog._open_path_edit):
                    widget.setFocus()
                    QTest.keyClick(widget, Qt.Key.Key_Return)
                    APP.processEvents()
                create.assert_not_called()
                self.assertIsNone(dialog.selected_project)
                self.assertTrue(dialog.isVisible())
                # Space remains the explicit native button keyboard action.
                dialog._btn_ghost_sketch.setFocus()
                with patch.object(dialog, "_choose_ghost_language", return_value="arduino"):
                    QTest.keyClick(dialog._btn_ghost_sketch, Qt.Key.Key_Space)
                create.assert_called_once()
                self.assertEqual(dialog.selected_project, self.folder / "StartupGhost")
            finally:
                dialog.close()
                dialog.deleteLater()
                APP.processEvents()

    def test_selector_has_round_corners_and_keeps_what_its_title_bar_did(self):
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QHoverEvent, QWindow
        from PySide6.QtTest import QTest
        dialog = ProjectDialog()
        try:
            dialog.show()
            APP.processEvents()
            self.assertTrue(dialog.windowFlags() & Qt.WindowType.FramelessWindowHint)
            image = dialog.grab().toImage()
            for x in (0, image.width() - 1):
                for y in (0, image.height() - 1):
                    self.assertEqual(image.pixelColor(x, y).alpha(), 0, "a round corner shows what is behind it")
            self.assertEqual(image.pixelColor(image.rect().center()).alpha(), 255)
            header, right = dialog._header_card.geometry().center(), dialog.width() - 1
            top, middle, side = Qt.Edge.TopEdge, dialog.height() // 2, Qt.Edge.RightEdge
            with patch.object(QWindow, "startSystemMove") as move, \
                 patch.object(QWindow, "startSystemResize", return_value=True) as resize:
                QTest.mousePress(dialog._title_lbl, Qt.MouseButton.LeftButton)
                move.assert_called_once_with()
                resize.assert_not_called()
                for point, edges, cursor in ((QPoint(right, middle), side, Qt.CursorShape.SizeHorCursor),
                                             (QPoint(right - 7, 7), top | side, Qt.CursorShape.SizeBDiagCursor)):
                    APP.sendEvent(dialog, QHoverEvent(QEvent.Type.HoverMove, QPointF(point),
                                                      QPointF(dialog.mapToGlobal(point)), QPointF(header)))
                    self.assertEqual(dialog.cursor().shape(), cursor)
                    QTest.mousePress(dialog, Qt.MouseButton.LeftButton, pos=point)
                    resize.assert_called_with(edges)
                APP.sendEvent(dialog, QHoverEvent(QEvent.Type.HoverMove, QPointF(header),
                                                  QPointF(dialog.mapToGlobal(header)), QPointF(point)))
                self.assertEqual(dialog.cursor().shape(), Qt.CursorShape.ArrowCursor)
                move.assert_called_once_with()
            # A desktop without a compositor paints transparent corners black: the window is cut instead.
            dialog.hide()
            with patch("main.qt.frameless.blends_windows", return_value=False):
                dialog.show()
            dialog.resize(dialog.width() + 40, dialog.height())
            APP.processEvents()
            self.assertEqual(dialog.mask().boundingRect(), dialog.rect())
            self.assertFalse(dialog.mask().contains(QPoint(1, 1)))
            self.assertTrue(dialog.mask().contains(dialog.rect().center()))
            self.assertFalse(dialog._btn_close.autoDefault())
            dialog._btn_close.click()
            self.assertFalse(dialog.isVisible())
            self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        finally:
            dialog.close()
            dialog.deleteLater()
            APP.processEvents()

    def test_existing_project_preview_lists_root_files_and_highlights_setup_loop_main(self):
        project = self.folder / "WebConnect-GarbyController"
        project.mkdir()
        main_ino = project / "WebConnect-GarbyController.ino"
        main_ino.write_text(
            "void setup() { Serial.begin(115200); }\n"
            "void loop() { delay(10); }\n", encoding="utf-8")
        (project / "Function.cpp").write_text("void moveRobot() {}\n", encoding="utf-8")
        (project / "Header.h").write_text("void moveRobot();\n", encoding="utf-8")
        (project / "NOTE.txt").write_text("Project notes\n", encoding="utf-8")
        (project / "Helpers.ino").write_text("void printStatus() {}\n", encoding="utf-8")

        dialog = ProjectDialog()
        try:
            if RENDER_DIR:
                dialog.show()
                APP.processEvents()
                self.assertTrue(dialog._existing_files_list.isHidden())
                self.assertLess(dialog._preview_box.height(), 160)
                self.assert_existing_preview_starts_below_path(dialog)
                self.assertTrue(dialog.grab().save(
                    str(RENDER_DIR / "existing-project-empty-preview.png")))

            # A selected .ino previews its containing folder while keeping that
            # same file as the clearly identified setup()/loop() owner.
            dialog._open_path_edit.setText(str(main_ino))
            self.wait_for_existing_preview(dialog)
            names = [dialog._existing_files_list.item(i).text()
                     for i in range(dialog._existing_files_list.count())]
            self.assertEqual(dialog._existing_files_list.count(), 5)
            self.assertTrue(names[0].startswith("WebConnect-GarbyController.ino"))
            self.assertIn("MAIN · setup() + loop()", names[0])
            main_item = dialog._existing_files_list.item(0)
            self.assertTrue(main_item.data(Qt.ItemDataRole.UserRole + 1))
            self.assertEqual(main_item.data(Qt.ItemDataRole.UserRole), str(main_ino))
            self.assertFalse(main_item.icon().isNull())
            main_marker = main_item.icon().pixmap(QSize(16, 26)).toImage()
            self.assertGreater(main_marker.pixelColor(8, 22).alpha(), 0)
            self.assertTrue(any(name.startswith("Function.cpp") for name in names))
            self.assertTrue(any(name.startswith("Header.h") for name in names))
            self.assertTrue(any(name.startswith("NOTE.txt") for name in names))
            self.assertTrue(any(name.startswith("Helpers.ino") for name in names))
            self.assertTrue(dialog._existing_preview_lbl.isHidden())
            for theme in ("default", "light", "solarized_dark"):
                dialog._apply_dialog_theme(theme)
                self.assertEqual(
                    main_item.foreground().color().name(),
                    dialog._dialog_palette["GREEN"].lower(),
                )
                self.assertFalse(main_item.icon().isNull())
            dialog._apply_dialog_theme("default")
            if RENDER_DIR:
                APP.processEvents()
                self.assertGreater(dialog._existing_files_list.height(), 176)
                row_heights = [dialog._existing_files_list.visualItemRect(
                    dialog._existing_files_list.item(i)).height()
                    for i in range(dialog._existing_files_list.count())]
                self.assertTrue(row_heights)
                self.assertLess(max(row_heights), 30)
                self.assertTrue(
                    dialog._existing_files_list.visualItemRect(main_item).isValid())
                self.assertTrue(dialog.grab().save(
                    str(RENDER_DIR / "existing-project-main-preview.png")))

            single_project = self.folder / "single-file-project"
            single_project.mkdir()
            only_ino = single_project / "Only.ino"
            only_ino.write_text(
                "void setup() {}\nvoid loop() {}\n", encoding="utf-8")
            dialog._open_path_edit.setText(str(only_ino))
            self.wait_for_existing_preview(dialog)
            self.assertEqual(dialog._existing_files_list.count(), 1)
            single_marker = dialog._existing_files_list.item(0).icon().pixmap(
                QSize(16, 26)).toImage()
            self.assertEqual(single_marker.pixelColor(8, 0).alpha(), 0)
            self.assertEqual(single_marker.pixelColor(8, 25).alpha(), 0)
            if RENDER_DIR:
                APP.processEvents()
                self.assertLess(dialog._existing_files_list.height(), 60)
                self.assertLess(dialog._preview_box.height(), 160)
                self.assert_existing_preview_starts_below_path(dialog)
                self.assertTrue(dialog.grab().save(
                    str(RENDER_DIR / "existing-project-single-preview.png")))

            split_project = self.folder / "split-entrypoints"
            split_project.mkdir()
            (split_project / "setup.ino").write_text(
                "void setup() {}\n", encoding="utf-8")
            (split_project / "loop.ino").write_text(
                "void loop() {}\n", encoding="utf-8")
            dialog._open_path_edit.setText(str(split_project))
            self.wait_for_existing_preview(dialog)
            split_rows = [dialog._existing_files_list.item(i)
                          for i in range(dialog._existing_files_list.count())]
            self.assertFalse(any(item.data(Qt.ItemDataRole.UserRole + 1)
                                 for item in split_rows))
            self.assertTrue(any("setup()" in item.text() for item in split_rows))
            self.assertTrue(any("loop()" in item.text() for item in split_rows))
            self.assertTrue(all(not item.icon().isNull() for item in split_rows))
            self.assertIn("setup() and loop() in split-entrypoints.ino", dialog._existing_preview_lbl.text())

            no_source_project = self.folder / "no-root-source"
            no_source_project.mkdir()
            (no_source_project / "NOTE.txt").write_text(
                "notes only\n", encoding="utf-8")
            dialog._open_path_edit.setText(str(no_source_project))
            self.wait_for_existing_preview(dialog)
            self.assertFalse(dialog._existing_preview_lbl.isHidden())
            self.assertIn("Standard Arduino sketch (a root .ino", dialog._existing_preview_lbl.text())
            if RENDER_DIR:
                APP.processEvents()
                self.assertLess(dialog._existing_files_list.height(), 60)

            dialog._open_path_edit.clear()
            APP.processEvents()
            self.assertTrue(dialog._existing_files_list.isHidden())
            if RENDER_DIR:
                self.assertLess(dialog._preview_box.height(), 160)
        finally:
            dialog.close()
            dialog.deleteLater()
            APP.processEvents()

    def test_stale_settings_snapshot_preserves_other_window_and_nested_preferences(self):
        first = config._load_raw_config()
        stale = copy.deepcopy(first)
        first["instances"]["202"] = {"active_sketch_dir": "other", "selected_port": "COM2"}
        first["shared"]["theme_mode"] = "light"
        self.assertTrue(config._save_raw_config(first))
        stale["instances"]["101"] = {"active_sketch_dir": "current"}
        stale["shared"]["monitor_font_size"] = 14
        self.assertTrue(config._save_raw_config(stale))
        stale["shared"]["unwritten"] = True
        self.assertNotIn("unwritten", config._load_raw_config()["shared"])
        current = config._load_raw_config()
        self.assertIn("202", current["instances"])
        self.assertEqual(current["shared"], {"theme_mode": "light", "monitor_font_size": 14})
        current["shared"]["unsaved"] = True
        self.assertNotIn("unsaved", config._load_raw_config()["shared"])

    def test_project_and_port_claims_reject_second_owner_and_release_on_close(self):
        self.assertTrue(config.set_active_sketch_dir(str(self.folder / "sketch")))
        self.assertTrue(config.claim_serial_port("COM999"))
        with patch.object(config, "_INSTANCE_ID", "202"):
            self.assertFalse(config.set_active_sketch_dir(str(self.folder / "sketch")))
            self.assertFalse(config.claim_serial_port("COM999 - Fixture device"))
            self.assertTrue(config.set_active_sketch_dir(str(self.folder / "another")))
            self.assertTrue(config.claim_serial_port("COM998"))
        config.clean_instance_config("101")
        with patch.object(config, "_INSTANCE_ID", "202"):
            self.assertTrue(config.set_active_sketch_dir(str(self.folder / "sketch")))
            self.assertTrue(config.claim_serial_port("COM999"))

    def test_first_window_keeps_its_port_across_products(self):
        self.assertTrue(config.claim_serial_port("COM999"))
        self.lite_registry.write_text(json.dumps({"instances": {"303": {"selected_port": "COM997"}}}),
                                      encoding="utf-8")
        with patch.object(config, "_INSTANCE_ID", "202"):
            self.assertEqual(config.port_owner_window("COM999 - Fixture"), "another project window (PID 101)")
            self.assertEqual(config.port_owner_window("com997"), "MCU Lite (PID 303)")
            self.assertFalse(config.claim_serial_port("COM997"), "A Lite window's port is refused in main")
            marked = config.annotate_port_owners([{"device": "COM999"}, {"device": "COM997"}, {"device": "COM996"}])
            self.assertEqual([port["occupied"] for port in marked], [True, True, False])
        self.assertEqual(config.annotate_port_owners([{"device": "COM999"}])[0]["occupied"], False,
                         "A window's own selection is never shown as in use")
        # Lite cannot take main's port while the main window lives.
        lite_view = config._load_raw_config()
        self.assertEqual(lite_view["instances"]["101"]["selected_port"], "COM999")

    def test_settings_and_theme_share_one_transaction_without_overwriting_other_windows(self):
        from main.core.theme import Theme
        self.assertTrue(config._save_raw_config({
            "instances": {"101": {"window_maximized": False}, "202": {"selected_port": "COM2"}},
            "shared": {"monitor_font_size": 14, "theme_mode": "default"},
        }))
        config.load_gui_config()
        api = self.backend()
        original_theme = Theme.active_theme
        self.addCleanup(Theme.apply_theme, original_theme)
        with patch.object(config, "_save_raw_config", wraps=config._save_raw_config) as write:
            result = api.save_settings({"window_maximized": True, "theme_mode": "light"})
        self.assertTrue(result["success"])
        write.assert_called_once()
        current = config._load_raw_config(fresh=True)
        self.assertTrue(current["instances"]["101"]["window_maximized"])
        self.assertEqual(current["instances"]["202"], {"selected_port": "COM2"})
        self.assertEqual(current["shared"]["monitor_font_size"], 14)
        self.assertEqual(current["shared"]["theme_mode"], "light")
        self.assertFalse(current["shared"]["theme_follow_system"])
        self.assertEqual(Theme.active_theme, "light")

    def test_failed_settings_transaction_preserves_theme_and_reports_failure(self):
        from main.core.theme import Theme
        config.load_gui_config()
        api = self.backend()
        original_theme = Theme.active_theme
        before = config._load_raw_config(fresh=True)
        with patch.object(config, "_save_raw_config", return_value=False) as write, \
             patch.object(Theme, "apply_theme") as apply:
            result = api.save_settings({"window_maximized": True, "theme_mode": "light"})
        self.assertFalse(result["success"])
        self.assertIn("could not be written", result["error"])
        write.assert_called_once()
        apply.assert_not_called()
        self.assertEqual(Theme.active_theme, original_theme)
        self.assertEqual(config._load_raw_config(fresh=True), before)
        api.emit.assert_called_once()
        self.assertEqual(api.emit.call_args.args[0], "notification")
        self.assertEqual(api.emit.call_args.args[1]["type"], "error")

    def test_notification_storage_failure_warns_once_without_recursion_and_recovers(self):
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        bus = Mock()
        api._qt_signals, api._window = bus, None
        notice = {"type": "info", "title": "Original notice", "message": "Still visible"}
        from src.dbs import dbs_create
        # History is written by a background writer; flush between notices so
        # each one is its own write and the outage/recovery order is exact.
        with patch("src.dbs.dbs_create._append_records", side_effect=[False, False, True, False]) as create:
            for _ in range(4):
                api.emit("notification", notice)
                self.assertTrue(dbs_create.flush_notifications(5))
        self.assertEqual(create.call_count, 4, "Warnings must never persist recursively")
        delivered = [call.args[0] for call in bus.notification.emit.call_args_list]
        original_notices = [payload for payload in delivered if payload.get("title") == notice["title"]]
        self.assertEqual(len(original_notices), 4)
        self.assertNotIn("id", notice, "Dispatch must not mutate the caller's event")
        self.assertEqual(len({payload["id"] for payload in original_notices}), 4)
        for payload, call in zip(original_notices, create.call_args_list):
            self.assertEqual([payload["id"]], [record["id"] for record in call.args[1]])
        warnings = [payload for payload in delivered if payload.get("type") == "warning"]
        self.assertEqual(len(warnings), 2, "Warn once per outage, rearm after a successful write")
        self.assertIn("Activity history", warnings[0]["title"])

    def simultaneous(self, operation):
        processes = []
        try:
            for label in ("one", "two"):
                processes.append(subprocess.Popen(
                    [sys.executable, "-B", "-c", CHILD, str(ROOT), str(self.folder), label, operation],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0))
            deadline = time.monotonic() + 10
            while not all((self.folder / (label + ".ready")).exists() for label in ("one", "two")):
                self.assertLess(time.monotonic(), deadline, "child readiness timed out")
                time.sleep(.01)
            (self.folder / "go").write_text("go")
            for child in processes:
                out, err = child.communicate(timeout=10)
                self.assertEqual(child.returncode, 0, (out + err).decode(errors="replace"))
            return [json.loads((self.folder / (label + ".result")).read_text()) for label in ("one", "two")]
        finally:
            for child in processes:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)

    def test_simultaneous_process_writes_retain_both_registrations(self):
        self.assertEqual(self.simultaneous("save"), [True, True])
        data = config._load_raw_config(fresh=True)
        self.assertEqual(len(data["instances"]), 2)
        self.assertTrue(data["shared"]["one"] and data["shared"]["two"])

    def test_first_launch_concurrent_writes_preserve_new_instance_tables(self):
        self.assertTrue(config._save_raw_config({}))
        self.assertEqual(self.simultaneous("save"), [True, True])
        data = config._load_raw_config(fresh=True)
        self.assertEqual(len(data["instances"]), 2)
        self.assertTrue(data["shared"]["one"] and data["shared"]["two"])

    def test_simultaneous_project_claim_has_exactly_one_owner(self):
        self.assertEqual(sorted(self.simultaneous("project")), [False, True])

    def test_simultaneous_port_claim_has_exactly_one_owner(self):
        self.assertEqual(sorted(self.simultaneous("port")), [False, True])

    def test_new_window_open_is_rejected_while_action_running(self):
        api = self.backend()
        before = (api.sketch_dir_path, api.active_file_path, api.current_board, api.current_port, api.modified_files.copy())
        child = Mock(pid=303)
        child.poll.return_value = None
        with patch.object(web_bridge, "find_project_window", return_value=None), \
             patch.object(web_bridge.subprocess, "Popen", return_value=child) as spawn, \
             patch("src.modules.private_python_guard.is_running_private_python", return_value=True), \
             patch.object(QTimer, "singleShot"):
            result = api.open_project_window(str(self.folder / "sketch/sketch.ino"))
        self.assertFalse(result["success"])
        self.assertIn("action is in progress", result["error"])
        spawn.assert_not_called()
        self.assertEqual(before, (api.sketch_dir_path, api.active_file_path, api.current_board, api.current_port, api.modified_files))

    def test_project_selector_entrypoints_reject_active_actions(self):
        api = self.backend()
        self.assertFalse(api.open_project(str(self.folder / "sketch"))["success"])
        self.assertFalse(api.open_project_window(str(self.folder / "sketch"))["success"])
        self.assertEqual(api.open_project_picker(), "")
        result = api.create_project(str(self.folder), "blocked", open_in_new_window=True)
        self.assertFalse(result["success"])
        self.assertFalse((self.folder / "blocked").exists())

    def test_existing_project_focuses_without_launch_and_failed_child_is_reported(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        with patch.object(web_bridge, "find_project_window", return_value={"pid": 202, "hwnd": 1}), \
             patch.object(web_bridge, "focus_project_window", return_value=True), \
             patch.object(web_bridge.subprocess, "Popen") as spawn:
            self.assertTrue(api.open_project_window(str(self.folder / "sketch"))["success"])
            spawn.assert_not_called()
        child = Mock()
        child.poll.return_value = 1
        api._project_window_processes = [child]
        api._check_project_window_startup()
        self.assertEqual(api.emit.call_args.args[1]["type"], "error")
        self.assertEqual(api._project_window_processes, [])

    def test_lost_project_claim_returns_before_source_or_metadata_changes(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_project_files = Mock()
        sketch = self.folder / "sketch/sketch.ino"
        before = sketch.read_bytes()
        with patch.object(web_bridge, "find_project_window", side_effect=[None, {"pid": 202}]), \
             patch.object(web_bridge, "set_active_sketch_dir", return_value=False), \
             patch.object(web_bridge, "focus_project_window"), \
             patch.object(web_bridge, "hide_internal_project_metadata") as metadata:
            result = api.open_project(str(sketch.parent))
        self.assertFalse(result["success"])
        self.assertTrue(result["already_open"])
        metadata.assert_not_called()
        api.get_project_files.assert_not_called()
        self.assertEqual(sketch.read_bytes(), before)
        self.assertEqual(api.sketch_dir_path, self.folder / "original")

    def test_switching_sketch_unselects_board_and_port_without_touching_the_board(self):
        from unittest.mock import call
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.current_port, api.current_board, api.serial_running = "COM3", "ESP32S3 Dev Module", True
        api._language_boards = {"arduino": "ESP32S3 Dev Module"}
        api._stop_serial_monitor = Mock()
        api.select_board = Mock()
        api._sync_project_hardware_state = Mock()
        with patch.object(web_bridge, "claim_serial_port") as claim:
            api._release_hardware_for_new_sketch()
        api._stop_serial_monitor.assert_called_once_with()  # Changes no DTR/RTS line.
        claim.assert_called_once_with("")
        self.assertEqual(api.current_port, "")
        api.select_board.assert_called_once_with("")
        self.assertEqual(api._language_boards, {})
        self.assertIn(call("port:selected", {"port": ""}), api.emit.call_args_list)
        quiet = [c for c in api.emit.call_args_list if c.args and c.args[0] in ("serial:log", "notification")]
        self.assertEqual(quiet, [])

    def test_opening_another_sketch_starts_without_the_last_board_and_port(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_project_files = Mock(return_value=[])
        api.refresh_cloud_project_link = Mock()
        api._release_hardware_for_new_sketch = Mock()
        api._match_board_to_language = Mock()
        api.update_skip_compile_availability = Mock()
        api._skip_compile_check_lock = __import__('threading').Lock()
        sketch = self.folder / "sketch/sketch.ino"
        with patch.object(web_bridge, "find_project_window", return_value=None), \
             patch.object(web_bridge, "set_active_sketch_dir", return_value=True), \
             patch.object(web_bridge, "hide_internal_project_metadata"), \
             patch.object(web_bridge, "add_recent_project"), \
             patch.object(web_bridge, "load_gui_config", return_value={}), \
             patch.object(web_bridge, "save_gui_config"), \
             patch.object(web_bridge.threading, "Thread"):
            result = api.open_project(str(sketch.parent))
            self.assertTrue(result.get("success", True), result)
            api._release_hardware_for_new_sketch.assert_called_once_with()
            api._match_board_to_language.assert_not_called()
            # Opening the same sketch again keeps what was chosen for it.
            api._release_hardware_for_new_sketch.reset_mock()
            api.open_project(str(sketch.parent))
            api._release_hardware_for_new_sketch.assert_not_called()
            api._match_board_to_language.assert_called_once_with()

    def test_invalid_existing_project_never_claims_or_scaffolds(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_project_files = Mock()
        documents = self.folder / "Documents"
        documents.mkdir()
        document_source = documents / "unrelated.ino"
        document_source.write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
        empty = self.folder / "empty-project"
        empty.mkdir()
        empty_source = empty / "empty.ino"
        empty_source.write_text(" \n\t", encoding="utf-8")
        before = (api.sketch_dir_path, api.active_file_path, api.modified_files.copy())

        with patch.object(web_bridge, "_system_documents_directory", return_value=documents), \
             patch.object(web_bridge, "find_project_window") as find_owner, \
             patch.object(web_bridge, "set_active_sketch_dir") as claim, \
             patch.object(web_bridge, "add_recent_project") as add_recent, \
             patch.object(web_bridge, "hide_internal_project_metadata") as metadata, \
             patch.object(web_bridge.subprocess, "Popen") as spawn:
            documents_result = api.open_project(str(documents))
            current_result = api.open_project(str(empty))
            new_window_result = api.open_project_window(str(empty))

        self.assertFalse(documents_result["success"])
        self.assertIn("inside Documents", documents_result["error"])
        self.assertFalse(current_result["success"])
        self.assertIn("setup() and loop()", current_result["error"])
        self.assertFalse(new_window_result["success"])
        self.assertIn("setup() and loop()", new_window_result["error"])
        self.assertEqual(document_source.read_text(encoding="utf-8"), "void setup() {}\nvoid loop() {}\n")
        self.assertEqual(empty_source.read_text(encoding="utf-8"), " \n\t")
        self.assertEqual(sorted(item.name for item in empty.iterdir()), ["empty.ino"])
        self.assertEqual(before, (api.sketch_dir_path, api.active_file_path, api.modified_files))
        find_owner.assert_not_called()
        claim.assert_not_called()
        add_recent.assert_not_called()
        metadata.assert_not_called()
        api.get_project_files.assert_not_called()
        spawn.assert_not_called()

    def test_picker_rejects_invalid_project_before_window_choice_or_dirty_prompt(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_recent_projects = Mock(return_value=[])
        invalid = self.folder / "not-a-project"
        invalid.mkdir()
        parent = QWidget()
        dialog = ProjectDialog(api, initial_dir=str(self.folder / "sketch"), parent=parent, open_in_new_window=True)
        try:
            dialog._open_path_edit.setText(str(invalid))
            with patch.object(dialog, "_choose_project_window") as choose_window, \
                 patch.object(dialog, "_prepare_current_window_switch") as dirty_prompt:
                dialog._open_existing()
            choose_window.assert_not_called()
            dirty_prompt.assert_not_called()
            self.assertIn("Standard Arduino sketch (a root .ino", dialog._existing_status.text())
            self.assertIsNone(dialog.selected_project)
        finally:
            dialog.close()
            dialog.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_folder_rename_requires_consent_before_opening_an_arduino_sketch(self):
        from main.qt.project_dialog import _ProjectPrompt

        folder = self.folder / "ESP32Servo_test"
        folder.mkdir()
        sketch = folder / "servo.ino"
        sketch.write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
        (folder / "servo.txt").write_text("Notes.\n", encoding="utf-8")
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_recent_projects = Mock(return_value=[])
        api.open_project = Mock(return_value={"success": True})
        dialog = ProjectDialog(api)
        try:
            dialog._open_path_edit.setText(str(sketch))

            with patch.object(_ProjectPrompt, "exec"), patch.object(_ProjectPrompt, "clickedButton", return_value=None):
                dialog._open_existing()
            self.assertTrue(sketch.exists())
            api.open_project.assert_not_called()

            chosen = []
            def click_rename(prompt):
                chosen.append(next(button for button in prompt.buttons() if button.text() == "Rename Folder"))
            with patch.object(_ProjectPrompt, "exec", click_rename), \
                    patch.object(_ProjectPrompt, "clickedButton", lambda prompt: chosen[-1]):
                dialog._open_existing()
            renamed = self.folder / "servo"
            self.assertEqual(dialog.selected_project, renamed)
            self.assertFalse(folder.exists())
            self.assertTrue((renamed / "servo.txt").is_file())
            api.open_project.assert_called_once_with(str(renamed), active_file=str(renamed / "servo.ino"))
        finally:
            dialog.deleteLater()
            APP.processEvents()

    def test_new_project_creation_and_open_are_blocked_while_busy(self):
        api = self.backend()
        api.open_project_window = Mock(return_value={"success": True})
        with patch.object(web_bridge, "ensure_hidden_read_first_md"):
            result = api.create_project(str(self.folder), "new", include_h=True, open_in_new_window=True)
            self.assertFalse(result["success"])
            self.assertIn("action is in progress", result["error"])
            self.assertFalse((self.folder / "new").exists())
            api.open_project_window.assert_not_called()

            api.is_busy, api.active_operation = False, None
            result = api.create_project(str(self.folder), "new", include_h=True, open_in_new_window=True)
            self.assertTrue(result["success"])
            api.open_project_window.assert_called_once_with(str(self.folder / "new"))
            sketch = self.folder / "new/new.ino"
            sketch.write_text("user edits")
            self.assertFalse(api.create_project(str(self.folder), "new", open_in_new_window=True)["success"])
            self.assertEqual(sketch.read_text(), "user edits")

    def test_new_project_header_is_included_in_every_generated_sketch_source(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.open_project = Mock(return_value={"success": True})
        api.open_project_window = Mock(return_value={"success": True})
        for template in ("standard", "bare", "blink"):
            for include_h in (False, True):
                for include_cpp in (False, True):
                    for new_window in (False, True):
                        with self.subTest(template=template, header=include_h,
                                          cpp=include_cpp, new_window=new_window):
                            # Quotes, slashes and spaces must never enter an include
                            # or make the generated source escape its new root.
                            name = f'{template} / "{int(include_h)}{int(include_cpp)}{int(new_window)}"'
                            clean = f"{template}____{int(include_h)}{int(include_cpp)}{int(new_window)}_"
                            target = self.folder / clean
                            with patch.object(web_bridge, "ensure_hidden_read_first_md") as guidance:
                                result = api.create_project(
                                    str(self.folder), name, include_h=include_h,
                                    include_cpp=include_cpp, template_type=template,
                                    open_in_new_window=new_window,
                                )
                            self.assertTrue(result["success"], result)
                            guidance.assert_called_once_with(target)
                            opener = api.open_project_window if new_window else api.open_project
                            opener.assert_called_with(str(target))
                            source = (target / f"{clean}.ino").read_text(encoding="utf-8")
                            include = f'#include "{clean}.h"\n'
                            self.assertEqual(source.count(include), int(include_h))
                            self.assertEqual(source.count("#include"), int(include_h))
                            if include_h:
                                self.assertTrue(source.startswith(include + "\n"))
                                self.assertEqual((target / f"{clean}.h").read_text(), "#pragma once\n")
                            else:
                                self.assertFalse((target / f"{clean}.h").exists())
                            if include_cpp:
                                self.assertEqual((target / f"{clean}.cpp").read_text(),
                                                 include if include_h else "")
                            else:
                                self.assertFalse((target / f"{clean}.cpp").exists())
                            if template == "blink":
                                self.assertIn("pinMode(LED_BUILTIN, OUTPUT);", source)
                                self.assertEqual(source.count("delay(1000);"), 2)
                            else:
                                self.assertRegex(source, r"void setup\(\) \{\s*\}")
                                self.assertRegex(source, r"void loop\(\) \{\s*\}")
                            self.assertEqual(len(list(target.iterdir())), 1 + include_h + include_cpp)

    def test_standalone_new_project_creates_checked_header_and_refuses_existing_folder(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                dialog = ProjectDialog(initial_dir=str(self.folder / "sketch"))
                target = self.folder / ("existing_header" if existing else "standalone_header")
                if existing:
                    target.mkdir()
                    (target / f"{target.name}.ino").write_text("user source\n")
                    (target / f"{target.name}.h").write_text("user declarations\n")
                try:
                    dialog._new_parent_edit.setText(str(self.folder))
                    dialog._new_name_edit.setText(target.name)
                    dialog._language_combo.setCurrentIndex(dialog._language_combo.findData("arduino"))
                    dialog._cb_include_h.setChecked(True)
                    dialog._cb_include_cpp.setChecked(True)
                    self.assertIn(f'Sketch sources include "{target.name}.h".',
                                  dialog._new_preview_lbl.text())
                    with patch("main.core.file_utils.ensure_hidden_read_first_md") as guidance:
                        dialog._create_project()
                    if existing:
                        self.assertIsNone(dialog.selected_project)
                        self.assertIn("already exists", dialog._new_status.text())
                        guidance.assert_not_called()
                        self.assertEqual((target / f"{target.name}.ino").read_text(), "user source\n")
                        self.assertEqual((target / f"{target.name}.h").read_text(), "user declarations\n")
                        self.assertFalse((target / f"{target.name}.cpp").exists())
                    else:
                        self.assertEqual(dialog.selected_project, target)
                        guidance.assert_called_once_with(target)
                        include = f'#include "{target.name}.h"\n'
                        self.assertTrue((target / f"{target.name}.ino").read_text().startswith(include))
                        self.assertEqual((target / f"{target.name}.cpp").read_text(), include)
                        self.assertEqual((target / f"{target.name}.h").read_text(), "#pragma once\n")
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    APP.processEvents()

    def test_reused_process_id_does_not_restore_old_port_or_project_ownership(self):
        self.assertTrue(config._save_raw_config({"instances": {"101": {
            "create_time": 1, "selected_port": "COM999", "active_sketch_dir": "old"}}, "shared": {}}))
        with patch.object(config, "_own_create_time", return_value=100):
            settings = config.load_gui_config()
        self.assertFalse(settings.get("selected_port"))
        self.assertFalse(settings.get("active_sketch_dir"))
        self.assertEqual(settings["create_time"], 100)

    def test_new_window_missing_from_cached_inventory_is_still_considered_alive(self):
        import psutil
        # Use the real predicate rather than this fixture's ownership stub.
        with patch.object(psutil, "Process") as process:
            process.return_value.create_time.return_value = 123
            self.assertTrue(REAL_INSTANCE_IS_ALIVE("202", {"create_time": 123}, {"101": 100}))
            self.assertFalse(REAL_INSTANCE_IS_ALIVE("202", {"create_time": 1}, {"101": 100}))
            process.side_effect = psutil.NoSuchProcess(202)
            self.assertFalse(REAL_INSTANCE_IS_ALIVE("202", {"create_time": 123}, {"101": 100}))

    def test_picker_routes_new_window_choice_and_lists_running_projects_in_all_themes(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_recent_projects = Mock(return_value=[])
        api.open_project_window = Mock(return_value={"success": True})
        api.open_project = Mock()
        config.set_active_sketch_dir(str(self.folder / "sketch"))
        (self.folder / "sketch/sketch.ino").write_text(
            "#include <ArduinoOTA.h>\nvoid setup() { ArduinoOTA.begin(); }\nvoid loop() { ArduinoOTA.handle(); }\n")
        parent = QWidget()
        dialog = ProjectDialog(api, initial_dir=str(self.folder / "sketch"), parent=parent, open_in_new_window=True)
        try:
            self.assertFalse(dialog._is_busy())
            self.assertEqual(dialog._open_projects_list.count(), 1)
            running = dialog._open_projects_list.item(0)
            deadline = time.monotonic() + 3
            while not running.data(_RECENT_LANGUAGE_ROLE) and time.monotonic() < deadline:
                APP.processEvents()
                time.sleep(0.01)
            self.assertEqual(running.data(_RECENT_LANGUAGE_ROLE), ["Standard Arduino", "OTA"],
                             "Open windows (saved or Ghost) carry the language and OTA tags")
            dialog._tabs.setCurrentIndex(3)
            for theme in ("default", "light", "solarized_dark"):
                APP.setStyleSheet(build_stylesheet(theme))
                dialog._apply_dialog_theme(theme)
                dialog.show()
                APP.processEvents()
                if RENDER_DIR:
                    self.assertTrue(dialog.grab().save(str(RENDER_DIR / ("project-picker-" + theme + ".png"))))
            dialog._open_path_edit.setText(str(self.folder / "sketch"))
            with patch.object(dialog, "_choose_project_window", return_value=True):
                dialog._open_existing()
            api.open_project_window.assert_called_once()
            api.open_project.assert_not_called()
        finally:
            dialog.close()
            dialog.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_busy_project_picker_and_toolbar_are_blocked(self):
        api = self.backend()
        parent = QMainWindow()
        dialog = ProjectDialog(api, initial_dir=str(self.folder / "sketch"), parent=parent,
                               open_in_new_window=True)
        try:
            self.assertTrue(dialog._is_busy())
            with patch.object(QMessageBox, "warning") as warning:
                self.assertEqual(dialog.exec(), QDialog.DialogCode.Rejected)
            warning.assert_called_once()
            self.assertIsNone(dialog._choose_project_window("blocked"))

            toolbar = PrimaryToolbar(api, parent)
            toolbar.on_operation_phase({"phase": "reset", "is_busy": True,
                                        "can_stop": False, "op": "hard_reset"})
            self.assertFalse(toolbar.btn_project.isEnabled())
            self.assertFalse(toolbar.lbl_sketch_icon.isEnabled())
            self.assertFalse(toolbar.lbl_sketch.isEnabled())
            with patch("main.qt.project_dialog.ProjectDialog") as picker:
                toolbar._on_new_project()
                picker.assert_not_called()
        finally:
            dialog.close()
            dialog.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_ctrl_o_does_not_construct_picker_while_action_running(self):
        window = SimpleNamespace(_is_busy=lambda: True, _backend=self.backend())
        with patch("main.qt.project_dialog.ProjectDialog") as picker:
            MCUMainWindow._shortcut_open_project(window)
        picker.assert_not_called()

    def test_picker_routes_current_window_choice_after_switch_guard(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.modified_files.clear()
        api.get_recent_projects = Mock(return_value=[])
        api.open_project_window = Mock(return_value={"success": True})
        api.open_project = Mock(return_value={"success": True})
        parent = QWidget()
        dialog = ProjectDialog(api, initial_dir=str(self.folder / "sketch"), parent=parent, open_in_new_window=True)
        guarded_targets = []
        try:
            dialog._open_path_edit.setText(str(self.folder / "sketch"))
            dialog._prepare_current_window_switch = lambda target, done, on_wait=None: (guarded_targets.append(target), done(True, "", False))
            with patch.object(dialog, "_choose_project_window", return_value=False):
                dialog._open_existing()
            self.assertEqual(guarded_targets, [str(self.folder / "sketch")])
            api.open_project.assert_called_once_with(str(self.folder / "sketch"))
            api.open_project_window.assert_not_called()
        finally:
            dialog.close()
            dialog.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_sketch_browse_always_starts_in_system_documents_and_cancel_preserves_selection(self):
        api = self.backend()
        api.get_recent_projects = Mock(return_value=[])
        api.open_project = Mock()
        api.open_project_window = Mock()
        before = (api.sketch_dir_path, api.active_file_path, api.modified_files.copy())
        documents = self.folder / "redirected" / "Documents with spaces"
        documents.mkdir(parents=True)
        chosen_folder = self.folder / "chosen"
        chosen_folder.mkdir()
        sketch = chosen_folder / "chosen.ino"
        sketch.write_text("void setup() {}\nvoid loop() {}\n")
        dialog = ProjectDialog(api, initial_dir=str(self.folder / "sketch"), open_in_new_window=True)
        try:
            with patch.object(QStandardPaths, "writableLocation", return_value=str(documents)) as location, \
                 patch.object(QFileDialog, "getOpenFileName", side_effect=[(str(sketch), ""), ("", ""), ("", "")]) as picker:
                dialog._btn_browse.click()
                self.assertEqual(dialog._open_path_edit.text(), str(sketch))
                dialog._btn_browse.click()
                self.assertEqual(dialog._open_path_edit.text(), str(sketch))
                dialog._open_path_edit.setText(str(self.folder / "typed-folder"))
                dialog._btn_browse.click()
                self.assertEqual(dialog._open_path_edit.text(), str(self.folder / "typed-folder"))
            self.assertEqual(picker.call_count, 3)
            for call in picker.call_args_list:
                self.assertEqual(call.args[2], str(documents))
            for call in location.call_args_list:
                self.assertEqual(call.args, (QStandardPaths.StandardLocation.DocumentsLocation,))
            self.assertEqual(location.call_count, 3)
            self.assertIsNone(dialog.selected_project)
            api.open_project.assert_not_called()
            api.open_project_window.assert_not_called()
            self.assertEqual(before, (api.sketch_dir_path, api.active_file_path, api.modified_files))
        finally:
            dialog.close()
            dialog.deleteLater()
            APP.processEvents()

    def test_opening_a_selected_ino_keeps_that_file_as_the_initial_editor_file(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_recent_projects = Mock(return_value=[])
        api.open_project = Mock(return_value={"success": True})
        api.open_project_window = Mock(return_value={"success": True})
        project = self.folder / "multi-ino-project"
        project.mkdir()
        (project / "a-helper.ino").write_text("void helper() {}\n", encoding="utf-8")
        main_ino = project / f"{project.name}.ino"
        main_ino.write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
        parent = QWidget()
        dialog = ProjectDialog(api, parent=parent, open_in_new_window=True)
        try:
            dialog._open_path_edit.setText(str(main_ino))
            dialog._prepare_current_window_switch = lambda target, done, on_wait=None: done(True, "", False)
            with patch.object(dialog, "_choose_project_window", return_value=False):
                dialog._open_existing()
            api.open_project.assert_called_once_with(str(project), active_file=str(main_ino))
            self.assertEqual(dialog.selected_project, project)
        finally:
            dialog.close()
            dialog.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_recent_open_button_opens_the_selected_project(self):
        """The reported defect: "Open selected" received Qt's checked=False and did nothing."""
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        project = self.folder / "recent-project"
        project.mkdir()
        (project / "recent-project.ino").write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
        # A Cloud sketch's working copy: the same name elsewhere is told apart by its cloud mark.
        (project / ".mcu_cloud_link.json").write_text(json.dumps(
            {"schema": 1, "uid": "owner", "sketch_id": "sketch1", "revision": 1, "files": ["recent-project.ino"]}),
            encoding="utf-8")
        python = self.folder / "MicroPython project"
        python.mkdir()
        (python / "main.py").write_text("from machine import Pin\n", encoding="utf-8")
        api.get_recent_projects = Mock(return_value=[str(project), str(python)])
        api.open_project = Mock(return_value={"success": True})
        api.open_project_window = Mock(return_value={"success": True})
        parent = QWidget()
        dialog = ProjectDialog(api, parent=parent, open_in_new_window=True)
        try:
            recent = dialog._recent_list
            self.assertEqual(recent.count(), 2)
            deadline = time.monotonic() + 3
            while not recent.item(1).data(_RECENT_LANGUAGE_ROLE) and time.monotonic() < deadline:
                APP.processEvents()
                time.sleep(0.01)
            self.assertEqual([recent.item(row).data(_RECENT_LANGUAGE_ROLE) for row in range(2)],
                             [["Standard Arduino"], ["MicroPython"]])
            self.assertEqual([recent.item(row).data(SKETCH_CLOUD_ROLE) for row in range(2)], [True, None])
            self.assertIn("(Cloud sketch, Standard Arduino)", recent.item(0).data(Qt.ItemDataRole.AccessibleTextRole))
            dialog.show()
            self.assertFalse(recent.viewport().grab().isNull())  # paints the cloud mark beside the name
            self.assertEqual(recent.item(1).data(Qt.ItemDataRole.UserRole), str(python))
            self.assertTrue(dialog._btn_open_recent.isEnabled())
            dialog._prepare_current_window_switch = lambda target, done, on_wait=None: done(True, "", False)
            with patch.object(dialog, "_choose_project_window", return_value=False):
                dialog._btn_open_recent.click()
            api.open_project.assert_called_once()
            self.assertEqual(Path(api.open_project.call_args.args[0]), project)
            self.assertEqual(dialog.selected_project, project)
        finally:
            dialog.close()
            dialog.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_successful_local_and_cloud_selection_finish_the_selector(self):
        for workspace_picker in (False, True):
            for source in ("local", "cloud"):
                with self.subTest(workspace_picker=workspace_picker, source=source):
                    api = self.backend()
                    api.is_busy, api.active_operation = False, None
                    api.get_recent_projects = Mock(return_value=[])
                    dialog = ProjectDialog(api, open_in_new_window=workspace_picker)
                    try:
                        dialog.show()
                        APP.processEvents()
                        panel = dialog._cloud_panel
                        if source == "local":
                            # A passive Cloud connection check must not keep an
                            # already selected local project in a hidden exec().
                            panel._busy = True
                            dialog._accept_selected_project(self.folder / "sketch")
                            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                        else:
                            dialog._cloud_opened(str(self.folder / "cloud-sketch"))
                            self.assertTrue(dialog.cloud_window_opened)
                            self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
                        self.assertFalse(dialog.isVisible())
                        self.assertTrue(panel._closed)
                        self.assertFalse(dialog._existing_preview_timer.isActive())
                        self.assertFalse(any(timer.isActive() for timer in dialog._foreground_timers))
                        self.assertIsNone(dialog._existing_preview_pending)
                    finally:
                        dialog._cloud_panel._busy = False
                        dialog.close()
                        dialog.deleteLater()
                        APP.processEvents()

    def test_standalone_cloud_selector_finishes_after_opening_a_sketch(self):
        from main.qt.cloud_sketch_panel import CloudSketchDialog
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        dialog = CloudSketchDialog(api)
        try:
            dialog.show()
            deadline = time.monotonic() + 3
            while dialog.panel._busy and time.monotonic() < deadline:
                APP.processEvents()
                time.sleep(.005)
            self.assertFalse(dialog.panel._busy)
            dialog.panel.cloud_opened.emit(str(self.folder / "cloud-sketch"))
            self.assertFalse(dialog.isVisible())
            self.assertTrue(dialog.panel._closed)
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        finally:
            dialog.close()
            dialog.deleteLater()
            APP.processEvents()

    def test_selected_ino_is_preserved_for_new_window_and_same_project_navigation(self):
        project = self.folder / "selected-ino-project"
        project.mkdir()
        main_ino = project / f"{project.name}.ino"
        main_ino.write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")

        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_recent_projects = Mock(return_value=[])
        api.open_project = Mock(return_value={"success": True})
        api.open_project_window = Mock(return_value={"success": True})
        new_window = ProjectDialog(api, open_in_new_window=True)
        try:
            new_window._open_path_edit.setText(str(main_ino))
            self.wait_for_existing_preview(new_window)
            with patch.object(new_window, "_choose_project_window", return_value=True):
                new_window._open_existing()
            api.open_project_window.assert_called_once_with(str(main_ino))
            api.open_project.assert_not_called()
        finally:
            new_window.close()
            new_window.deleteLater()
            APP.processEvents()

        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.sketch_dir_path = project
        api.get_recent_projects = Mock(return_value=[])
        api.open_project = Mock(return_value={"success": True})
        api.set_active_file = Mock()
        parent = QWidget()
        parent._editor_panel = SimpleNamespace(open_file=Mock())
        same_project = ProjectDialog(api, parent=parent, open_in_new_window=True)
        try:
            same_project._open_path_edit.setText(str(main_ino))
            self.wait_for_existing_preview(same_project)
            with patch.object(same_project, "_choose_project_window", return_value=False):
                same_project._open_existing()
            api.set_active_file.assert_called_once_with(str(main_ino))
            parent._editor_panel.open_file.assert_called_once_with(str(main_ino))
            api.open_project.assert_not_called()
        finally:
            same_project.close()
            same_project.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_entrypoint_probe_reports_each_ino_owner_and_duplicate_definitions(self):
        project = self.folder / "entrypoint-project"
        project.mkdir()
        (project / "setup.ino").write_text("void setup() { }\n", encoding="utf-8")
        (project / "loop.ino").write_text("void loop() { }\n", encoding="utf-8")
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api.sketch_dir_path = project

        valid, details = api._validate_entry_points()
        self.assertTrue(valid)
        self.assertEqual(details, "setup() in setup.ino; loop() in loop.ino")

        (project / "setup.ino").write_text(
            "void setup() { }\nvoid setup() { }\n", encoding="utf-8")
        valid, details = api._validate_entry_points()
        self.assertFalse(valid)
        self.assertEqual(details, "setup() in setup.ino (2 definitions); loop() in loop.ino")

    def test_startup_sketch_browse_uses_documents_and_empty_os_location_has_fallback(self):
        dialog = ProjectDialog(initial_dir=str(self.folder / "sketch"))
        try:
            for location, expected in ((str(self.folder / "Localized Documents"), str(self.folder / "Localized Documents")),
                                       ("", str(self.folder / "Documents"))):
                with self.subTest(location=location), \
                     patch.object(QStandardPaths, "writableLocation", return_value=location), \
                     patch.object(QFileDialog, "getOpenFileName", return_value=("", "")) as picker:
                    dialog._btn_browse.click()
                    self.assertEqual(picker.call_args.args[2], expected)
                    self.assertEqual(dialog._open_path_edit.text(), "")
                    self.assertIsNone(dialog.selected_project)
        finally:
            dialog.close()
            dialog.deleteLater()
            APP.processEvents()

    def test_new_and_ghost_sketch_offer_the_same_four_sketch_types(self):
        from main.qt import project_dialog
        api = self.backend()
        api.get_recent_projects = Mock(return_value=[])
        dialog = ProjectDialog(api)
        try:
            combo = dialog._language_combo
            self.assertEqual([combo.itemText(index) for index in range(combo.count())],
                             ["Arduino C", "Arduino C++", "PLC", "MicroPython"])
            self.assertEqual(combo.currentIndex(), -1)  # The user chooses; nothing is preselected.
            self.assertFalse(hasattr(dialog, "_main_combo"))
            combo.setCurrentIndex(combo.findData(project_dialog.ARDUINO_C))
            self.assertIn("MySketch.c", dialog._new_preview_lbl.text())
            self.assertFalse(dialog._cb_include_cpp.isEnabled())
            seen = {}

            def answer(prompt):
                seen["buttons"] = [button.text() for button in prompt.buttons()]
                seen["escape"] = prompt.escapeButton()
                prompt.closable and prompt.close()  # The title bar's close button answers no sketch type.
                return 0
            with patch.object(project_dialog._ProjectPrompt, "exec", answer):
                self.assertIsNone(dialog._choose_ghost_language())
            self.assertEqual(sorted(seen["buttons"]), sorted(["Arduino C", "Arduino C++", "PLC", "MicroPython"]))
            self.assertNotIn("Cancel", " ".join(seen["buttons"]))

            def pick(prompt):
                next(button for button in prompt.buttons() if button.text() == "Arduino C").click()
                return 0
            with patch.object(project_dialog._ProjectPrompt, "exec", pick):
                self.assertEqual(dialog._choose_ghost_language(), project_dialog.ARDUINO_C)
        finally:
            dialog.close()

    def test_new_project_honors_selected_window(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.modified_files.clear()
        api.get_recent_projects = Mock(return_value=[])
        api.create_project = Mock(return_value={"success": True})
        parent = QWidget()
        dialog = ProjectDialog(api, parent=parent, open_in_new_window=True)
        dialog._new_parent_edit.setText(str(self.folder))
        dialog._new_name_edit.setText("new_project")
        try:
            # New Sketch waits for a sketch type (Arduino C, Arduino C++, PLC or MicroPython) before it creates anything.
            with patch.object(dialog, "_choose_project_window", return_value=True):
                dialog._create_project()
            api.create_project.assert_not_called()
            self.assertIn("Choose a sketch type", dialog._new_status.text())
            dialog._language_combo.setCurrentIndex(dialog._language_combo.findData("arduino"))
            with patch.object(dialog, "_choose_project_window", return_value=True):
                dialog._create_project()
            api.create_project.assert_called_once()
            self.assertTrue(api.create_project.call_args.kwargs["open_in_new_window"])
        finally:
            dialog.close()
            dialog.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_destination_prompt_exposes_current_new_and_cancel_choices(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_recent_projects = Mock(return_value=[])
        parent = QWidget()
        dialog = ProjectDialog(api, parent=parent, open_in_new_window=True)
        try:
            callback_errors = []
            def choose_current():
                box = next(widget for widget in APP.topLevelWidgets()
                           if isinstance(widget, QMessageBox) and widget.isVisible()
                           and widget.parentWidget() is dialog)
                try:
                    # Native styles may add mnemonic ampersands to button text.
                    labels = {button.text().replace("&", "").strip() for button in box.buttons()}
                    self.assertTrue({"This window", "New window", "Cancel"}.issubset(labels))
                    if RENDER_DIR:
                        self.assertTrue(box.grab().save(str(RENDER_DIR / "project-window-choice.png")))
                    next(button for button in box.buttons()
                         if button.accessibleName() == "Open in current window").click()
                except BaseException as error:
                    callback_errors.append(error)
                    box.reject()  # Report a failed check instead of hanging in exec().

            QTimer.singleShot(0, choose_current)
            self.assertFalse(dialog._choose_project_window("demo"))
            self.assertEqual(callback_errors, [])
        finally:
            dialog.close()
            dialog.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_glass_picker_pages_fit_and_preserve_inputs_through_themes_and_resizing(self):
        api = self.backend()
        api.get_recent_projects = Mock(return_value=[str(self.folder / "sketch")])
        api.get_default_project_parent = Mock(return_value=str(self.folder))
        config.set_active_sketch_dir(str(self.folder / "sketch"))
        dialog = ProjectDialog(api, initial_dir=str(self.folder / "sketch"), open_in_new_window=True)
        dialog._new_name_edit.setText("SensorLogger")
        dialog._language_combo.setCurrentIndex(dialog._language_combo.findData("arduino"))
        dialog._cb_include_h.setChecked(True)
        dialog._cb_include_cpp.setChecked(True)
        dialog._template_combo.setCurrentIndex(2)
        expected = (dialog._open_path_edit.text(), dialog._new_name_edit.text(),
                    dialog._new_parent_edit.text(), dialog._new_preview_lbl.text(),
                    dialog._template_combo.currentData(), dialog._cb_include_h.isChecked(),
                    dialog._cb_include_cpp.isChecked())
        # No Cancel actions: the window's own close button (and Esc) closes the selector.
        actions = ((dialog._btn_open_existing,),
                   (dialog._btn_create,),
                   (dialog._btn_clear_recents, dialog._btn_open_recent),
                   (dialog._btn_refresh_projects, dialog._focus_project_btn))
        pages = ("existing", "new", "recent", "open")
        try:
            with patch("main.qt.responsive.work_area", return_value=WorkArea(0, 0, 1920, 1080)):
                dialog.show()
                APP.processEvents()
                for theme in ("default", "light", "solarized_dark"):
                    APP.setStyleSheet(build_stylesheet(theme))
                    dialog._apply_dialog_theme(theme)
                    self.assertIsNotNone(dialog._header_card._colors)
                    scale = APP.primaryScreen().devicePixelRatio()
                    screen_area = APP.primaryScreen().availableGeometry()
                    max_width = min(int(1920 / scale) - 32, screen_area.width() - 16)
                    max_height = min(int(1080 / scale) - 70, screen_area.height() - 30)
                    for size_name, width, height in (("wide", min(1000, max_width), min(650, max_height)),
                                                    ("regular", min(720, max_width), min(560, max_height)),
                                                    ("compact", min(400, max_width), min(360, max_height)),
                                                    ("short", min(360, max_width), min(300, max_height))):
                        dialog.resize(width, height)
                        for page, buttons in enumerate(actions):
                            dialog._tabs.setCurrentIndex(page)
                            APP.processEvents()
                            rounding = 1 if sys.platform.startswith("linux") and scale % 1 else 0
                            self.assertLessEqual(abs(dialog.width() - width), rounding)
                            # A native window will not go below what its fixed rows need.
                            needed = dialog.minimumSizeHint().height()
                            self.assertTrue(abs(dialog.height() - height) <= rounding or dialog.height() == needed > height,
                                            f"{size_name} {pages[page]}: wanted {height} at scale {scale}, "
                                            f"got {dialog.height()}, minimum {dialog.minimumHeight()}, "
                                            f"hint {needed}, screen {screen_area.getRect()}")
                            for button in buttons:
                                self.assertTrue(button.isVisible())
                                rect = QRect(button.mapTo(dialog, QPoint()), button.size())
                                self.assertTrue(dialog.rect().contains(rect), f"{size_name} {pages[page]} {rect}")
                                ancestor = button.parentWidget()
                                while ancestor is not None and ancestor is not dialog:
                                    visible = QRect(button.mapTo(ancestor, QPoint()), button.size())
                                    self.assertTrue(ancestor.rect().contains(visible),
                                                    f"{button.text()} clipped by {type(ancestor).__name__}")
                                    ancestor = ancestor.parentWidget()
                                ink_width = button.fontMetrics().horizontalAdvance(button.text())
                                self.assertGreaterEqual(button.width(), ink_width + 20,
                                                        f"{size_name} {pages[page]} {button.text()!r}")
                            fields = ((dialog._open_path_edit,) if page == 0 else
                                      (dialog._new_name_edit, dialog._new_parent_edit, dialog._template_combo)
                                      if page == 1 else ())
                            for field in fields:
                                self.assertGreaterEqual(field.height(), field.fontMetrics().height() + 14,
                                                        f'{size_name} {pages[page]} clipped input text')
                            if RENDER_DIR:
                                name = f"project-{theme}-{size_name}-{pages[page]}.png"
                                self.assertTrue(dialog.grab().save(str(RENDER_DIR / name)))
                    current = (dialog._open_path_edit.text(), dialog._new_name_edit.text(),
                               dialog._new_parent_edit.text(), dialog._new_preview_lbl.text(),
                               dialog._template_combo.currentData(), dialog._cb_include_h.isChecked(),
                               dialog._cb_include_cpp.isChecked())
                    self.assertEqual(current, expected)
                dialog._tabs.setCurrentIndex(0)
                dialog._open_path_edit.setFocus()
                dialog._apply_dialog_theme("default")
                APP.processEvents()
                self.assertIs(dialog.focusWidget(), dialog._open_path_edit)
                self.assertEqual(dialog._recent_list.currentRow(), 0)
                dialog.reject()
                dialog.reject()
                self.assertIsNone(dialog.selected_project)
        finally:
            dialog.close()
            dialog.deleteLater()
            APP.processEvents()

    def test_current_window_save_choice_waits_for_save_ack_before_continue(self):
        from types import SimpleNamespace

        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_recent_projects = Mock(return_value=[])
        parent = QWidget()
        parent._active_operation = None
        save_all = Mock(side_effect=lambda callback, failure_callback: callback())
        parent._editor_panel = SimpleNamespace(trigger_save_all=save_all)
        dialog = ProjectDialog(api, parent=parent, open_in_new_window=True)
        outcomes, waiting = [], []
        try:
            def choose_save():
                box = next(widget for widget in APP.topLevelWidgets() if isinstance(widget, QMessageBox))
                labels = {button.text() for button in box.buttons()}
                self.assertIn("Save All", labels)
                self.assertIn("Discard", labels)
                if RENDER_DIR:
                    self.assertTrue(box.grab().save(str(RENDER_DIR / "project-dirty-choice.png")))
                next(button for button in box.buttons() if button.text() == "Save All").click()

            QTimer.singleShot(0, choose_save)
            dialog._prepare_current_window_switch(
                str(self.folder / "sketch"),
                lambda ready, error, cancelled: outcomes.append((ready, error, cancelled)),
                on_wait=lambda: waiting.append(True),
            )
            self.assertEqual(outcomes, [(True, "", False)])
            self.assertEqual(waiting, [True])
            save_all.assert_called_once()
        finally:
            dialog.close()
            dialog.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_glass_project_prompts_cancel_safely_in_all_themes(self):
        api = self.backend()
        api.is_busy, api.active_operation = False, None
        api.get_recent_projects = Mock(return_value=[])
        parent = QWidget()
        parent._active_operation = None
        parent._editor_panel = SimpleNamespace(trigger_save_all=Mock())
        dialog = ProjectDialog(api, parent=parent, open_in_new_window=True)
        before = (api.sketch_dir_path, api.modified_files.copy(), api.current_board, api.current_port)
        try:
            for theme in ('default', 'light', 'solarized_dark'):
                APP.setStyleSheet(build_stylesheet(theme))
                dialog._apply_dialog_theme(theme)

                def cancel_prompt(name):
                    prompt = next(widget for widget in APP.topLevelWidgets()
                                  if isinstance(widget, QMessageBox) and widget.isVisible())
                    try:
                        # The choice buttons are the theme's glass, like the selector's own.
                        from main.qt.theme import liquid_button_sheet
                        self.assertIn(liquid_button_sheet(theme, "glass", radius=11, selector="QMessageBox QPushButton",
                                                          padding="7px 12px"), prompt.styleSheet())
                        if RENDER_DIR:
                            self.assertTrue(prompt.grab().save(str(RENDER_DIR / f'project-{theme}-{name}.png')))
                    finally:
                        # A failed check must never leave the modal prompt waiting forever.
                        prompt.button(QMessageBox.StandardButton.Cancel).click()

                QTimer.singleShot(0, lambda: cancel_prompt('window-choice'))
                self.assertIsNone(dialog._choose_project_window('SensorLogger'))
                outcomes = []
                QTimer.singleShot(0, lambda: cancel_prompt('unsaved-choice'))
                dialog._prepare_current_window_switch(
                    str(self.folder / 'sketch'),
                    lambda ready, error, cancelled: outcomes.append((ready, error, cancelled)),
                )
                self.assertEqual(outcomes, [(False, '', True)])
                parent._editor_panel.trigger_save_all.assert_not_called()
                self.assertEqual(before, (api.sketch_dir_path, api.modified_files,
                                         api.current_board, api.current_port))
        finally:
            dialog.close()
            dialog.deleteLater()
            parent.deleteLater()
            APP.processEvents()

    def test_picker_foreground_retries_do_not_reopen_cancelled_picker_or_focus_over_prompt(self):
        dialog = ProjectDialog(initial_dir=str(self.folder / 'sketch'))
        try:
            with patch('main.qt.project_dialog.sys.platform', 'win32'), \
                 patch.object(config, 'focus_project_window') as focus:
                dialog.show()
                APP.processEvents()
                self.assertTrue(any(timer.isActive() for timer in dialog._foreground_timers))
                dialog.reject()
                self.assertFalse(any(timer.isActive() for timer in dialog._foreground_timers))
                focus.reset_mock()
                dialog._restore_foreground_focus()
                focus.assert_not_called()
                dialog.show()
                APP.processEvents()
                focus.reset_mock()
                with patch.object(QApplication, 'activeModalWidget', return_value=QWidget()):
                    dialog._restore_foreground_focus()
                focus.assert_not_called()
                with patch.object(QApplication, 'activeModalWidget', return_value=dialog):
                    dialog._restore_foreground_focus()
                focus.assert_called_once()
        finally:
            dialog.close()
            dialog.deleteLater()
            APP.processEvents()

    def test_half_screen_minimum_allows_wider_resize_and_restores_maximization(self):
        class Window(MCUMainWindow):
            def __init__(self):
                QMainWindow.__init__(self)
                self._layout_timer = QTimer(self)

            def showEvent(self, event):
                QMainWindow.showEvent(self, event)

            def closeEvent(self, event):
                QMainWindow.closeEvent(self, event)

            _minimum_width_for_display = staticmethod(MCUMainWindow._minimum_width_for_display)
            _update_minimum_window_size = MCUMainWindow._update_minimum_window_size
            _calculate_optimal_geometry = MCUMainWindow._calculate_optimal_geometry
            _restore_geometry = MCUMainWindow._restore_geometry
            _get_active_screen = lambda self: None
            _apply_responsive_layout = lambda self, width: None
        window = Window()

        def assert_half_frame_minimum(width):
            frame_width = max(0, window.frameGeometry().width() - window.geometry().width())
            handle = window.windowHandle()
            if handle is not None:
                margins = handle.frameMargins()
                frame_width = max(frame_width, margins.left() + margins.right())
            self.assertLessEqual(window.minimumWidth() + frame_width, width // 2,
                                 "A minimum-sized decorated window must fit its half-monitor frame")
            self.assertGreaterEqual(window.minimumWidth() + frame_width, width // 2 - 1,
                                    "Native frame clearance must preserve the half-monitor minimum")

        try:
            for width, height in ((1920, 1080), (1280, 720), (960, 540), (640, 480)):
                area = WorkArea(-width, 20, width, height)
                with patch("main.qt.main_window.work_area", return_value=area):
                    window._update_minimum_window_size()
                    assert_half_frame_minimum(width)
                    window.resize(width // 4, 400)
                    self.assertEqual(window.width(), window.minimumWidth())
                    window.resize(width * 3 // 4, 400)
                    self.assertEqual(window.width(), width * 3 // 4)
                    self.assertLessEqual(window.minimumWidth(), window.maximumWidth())
                    self.assertGreaterEqual(window._calculate_optimal_geometry().width(), width // 2)
            screen = SimpleNamespace(availableGeometry=lambda: QRect(-1920, 20, 1920, 1080))
            settings = {"window_geometry": [-1800, 30, 1800, 900], "window_maximized": False}
            window._backend = SimpleNamespace(get_settings=lambda: settings)
            with patch("main.qt.main_window.work_area", return_value=WorkArea(-1920, 20, 1920, 1080)), \
                 patch("main.qt.responsive.work_area", return_value=WorkArea(-1920, 20, 1920, 1080)), \
                 patch("main.qt.main_window.QGuiApplication.screens", return_value=[screen]):
                window._restore_geometry()
                assert_half_frame_minimum(1920)
                self.assertEqual(window.width(), 1800)
                self.assertFalse(window.isMaximized())
                settings["window_maximized"] = True
                window._restore_geometry()
                APP.processEvents()
                self.assertTrue(window.isMaximized())
                window.showNormal()
                APP.processEvents()
                self.assertFalse(window.isMaximized())
        finally:
            window.close()
            window.deleteLater()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render-dir", type=Path)
    args = parser.parse_args()
    RENDER_DIR = args.render_dir
    if RENDER_DIR:
        RENDER_DIR.mkdir(parents=True, exist_ok=True)
    register_fonts()
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ProjectChecks))
    raise SystemExit(0 if result.wasSuccessful() else 1)
