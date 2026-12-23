"""MCU Flasher beside MCU Simulator: whose save it was, the Simulate button, and which window opens."""
from __future__ import annotations

import os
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
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from main import web_bridge
from main.core import simulator_link as link
from main.core.ai_review import AIEditWatcher, AIReviewManager, flush_review_journals
from main.core.constants import PROJECT_BUILD_CACHE_DIR
from main.qt.toolbar import PrimaryToolbar

APP = QApplication.instance() or QApplication([])


class SimulatorLinkChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(flush_review_journals)
        self.project = Path(self.temp.name).resolve() / "Blink"
        (self.project / PROJECT_BUILD_CACHE_DIR).mkdir(parents=True)
        self.main = self.project / "Blink.ino"
        self.main.write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")

    def wait(self, ready, seconds=8):
        loop, deadline = QEventLoop(), time.monotonic() + seconds
        while not ready() and time.monotonic() < deadline:
            QTimer.singleShot(20, loop.quit)
            loop.exec()
        self.assertTrue(ready())

    def workspace(self):
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api.sketch_dir_path = self.project
        api.modified_files = {}
        api.emit, api._sync_project_hardware_state = Mock(), Mock()
        api.update_skip_compile_availability = Mock()
        api.ai_review_manager = AIReviewManager(self.project)
        api.ai_watcher = watcher = AIEditWatcher(self.project, api.ai_review_manager)
        watcher.has_unsaved_changes = api._file_has_unsaved_changes
        watcher.simulator_saved.connect(api._on_simulator_saved)
        self.addCleanup(watcher.shutdown)
        self.wait(lambda: watcher._baseline_ready)
        return api

    def saved(self, name, text):
        """As the Simulator saves: the note first, then the file."""
        link.note_saves(self.project, {name: text})
        path = self.project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink() if text is None else path.write_text(text, encoding="utf-8")

    @staticmethod
    def shown(api):
        return [(payload["operation"], Path(payload["file"]).name, payload.get("content"))
                for name, payload in (call.args for call in api.emit.call_args_list) if name == "project:files"]

    def test_a_simulator_save_refreshes_tabs_and_an_assistants_edit_is_still_reviewed(self):
        api = self.workspace()
        self.saved("Blink.ino", "// tried in the simulator\n")
        self.wait(lambda: self.shown(api))
        self.saved("src/h/Pins.h", "#pragma once\n")
        self.wait(lambda: len(self.shown(api)) == 2)
        self.saved("src/h/Pins.h", None)
        self.wait(lambda: len(self.shown(api)) == 3)
        self.assertEqual(self.shown(api), [("change", "Blink.ino", "// tried in the simulator\n"),
                                           ("add", "Pins.h", "#pragma once\n"), ("delete", "Pins.h", None)])
        self.assertFalse(api.ai_review_manager.has_any_pending_ai_edits())
        self.main.write_text("// an assistant wrote this\n", encoding="utf-8")
        self.wait(api.ai_review_manager.has_any_pending_ai_edits)
        self.assertEqual(len(self.shown(api)), 3)

    def test_unsaved_text_in_this_window_turns_the_save_into_a_review(self):
        api = self.workspace()
        api.modified_files[str(self.main)] = True
        self.saved("Blink.ino", "// tried in the simulator\n")
        self.wait(api.ai_review_manager.has_any_pending_ai_edits)
        self.assertEqual(self.shown(api), [])
        self.assertEqual([item["prompt"] for item in api.ai_review_manager.get_ai_changes()], ["Saved in MCU Simulator"])

    def test_notes_follow_line_endings_and_quick_saves_and_need_an_opened_sketch(self):
        for number in range(link._KEPT + 3):
            link.note_saves(self.project, {"Blink.ino": f"// {number}\r\n"})
        self.assertTrue(link.saved_by_simulator(self.project, "Blink.ino", f"\ufeff// {link._KEPT + 2}\n"))
        self.assertTrue(link.saved_by_simulator(self.project, "Blink.ino", "// 3\n"))
        self.assertFalse(link.saved_by_simulator(self.project, "Blink.ino", "// 0\n"))
        fresh = Path(self.temp.name) / "Fresh"
        fresh.mkdir()
        link.note_saves(fresh, {"Fresh.ino": "x"})
        self.assertEqual(list(fresh.iterdir()), [])

    def test_simulate_shows_the_open_window_or_starts_one(self):
        window = Mock(wraps=QWidget())
        started = []
        with patch.object(link.subprocess, "Popen", lambda command, **options: started.append((command, options))), \
                patch.dict(os.environ, {"MCU_FLASHER_APP_ROOT": "x"}):
            self.assertEqual(link.open_in_simulator(self.project), link.unsupported())
            host = QWidget()
            server = link.listen_for_flasher(host, self.project)
            host.raise_, host.activateWindow = window.raise_, window.activateWindow
            self.assertEqual(link.open_in_simulator(self.project), "")
            self.wait(lambda: window.activateWindow.called)
            server.close()
            self.assertFalse(link.find_simulator(self.project))
        if not link.unsupported():
            (command, options), = started
            self.assertEqual(command[-1], str(self.project))
            self.assertTrue(Path(command[-2 if os.name != "nt" else 0]).is_file())
            self.assertNotIn("MCU_FLASHER_APP_ROOT", options["env"])
        self.assertTrue(Path(next(part for part in link.flasher_command(self.project) if "direct" in part)).is_file())

    def test_the_button_saves_first_and_follows_the_sketch(self):
        backend = SimpleNamespace(is_busy=False, active_operation=None, _current_op_phase=None, current_board="", current_port="",
                                  is_micropython=False, is_ghost_sketch=False, open_in_simulator=Mock(), sketch_dir_path=self.project)
        toolbar = PrimaryToolbar(backend)
        self.addCleanup(toolbar.deleteLater)
        workspace = SimpleNamespace(_editor_panel=Mock(), _ghost_sketch=Mock())
        with patch.object(toolbar, "_workspace", return_value=workspace), \
                patch("main.qt.toolbar.unsupported", return_value=""):
            toolbar._update_action_button_states()
            self.assertTrue(toolbar.btn_simulate.isEnabled())
            toolbar.btn_simulate.click()
            backend.open_in_simulator.assert_not_called()
            workspace._editor_panel.trigger_save_all.call_args.kwargs["callback"]()
            backend.open_in_simulator.assert_called_once_with()
            backend.is_ghost_sketch = True
            toolbar.btn_simulate.click()
            self.assertIs(workspace._ghost_sketch.request_save.call_args.kwargs["callback"], backend.open_in_simulator)
            backend.is_micropython = True
            toolbar._update_action_button_states()
            self.assertFalse(toolbar.btn_simulate.isEnabled())
            self.assertIn("Standard Arduino", toolbar.btn_simulate.toolTip())
            backend.is_micropython, backend.is_busy = False, True
            toolbar._update_action_button_states()
            self.assertFalse(toolbar.btn_simulate.isEnabled())

    def test_a_sketch_open_in_the_simulator_is_not_renamed(self):
        api = self.workspace()
        api._operation_worker, api.active_file_path = None, ""
        host = QWidget()
        server = link.listen_for_flasher(host, self.project)
        self.addCleanup(server.close)
        with patch.object(web_bridge.MCUWebBackendAPI, "is_busy", False), \
                patch.object(api, "validate_existing_project_folder", return_value={
                    "success": True, "folder": str(self.project), "source": str(self.main)}), \
                patch.object(web_bridge, "find_project_window", return_value=None):
            answer = api.rename_sketch_project(str(self.project), "Robot")
        self.assertIn("MCU Simulator", answer["error"])
        self.assertTrue(self.main.is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
