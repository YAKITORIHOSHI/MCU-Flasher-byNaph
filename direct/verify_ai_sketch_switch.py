#!/usr/bin/env python3
"""AI review and AI History across sketches, with the real editor page, backend and edit watcher.

Every sketch is an owned fixture in a temporary folder. No settings, hardware, cloud service or AI is used: a
plain write from outside the editor stands in for the assistant's edit."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

APP = QApplication.instance() or QApplication([])

from main import web_bridge
from main.core import ghost_sketch
from main.core.ai_review import AIEditWatcher, AIReviewManager, flush_review_journals
from main.qt.editor_panel import MonacoEditorPanel
from main.qt.signals import MCUSignals

BLINK = """// Blink the built-in LED once per second.

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
}

void loop() {
  digitalWrite(LED_BUILTIN, HIGH);
  delay(1000);
  digitalWrite(LED_BUILTIN, LOW);
  delay(1000);
}
"""

STATE = r"""(() => {
  const shown = id => getComputedStyle(document.getElementById(id)).display !== 'none';
  const editor = window.editorInstance, model = editor?.getModel(), file = window.__mcuProjectFileStore?.active();
  if (!model || !file) return null;
  const signs = model.getAllDecorations().filter(d => d.options.linesDecorationsClassName?.startsWith('ai-edit-'));
  const lines = kind => signs.filter(d => d.options.linesDecorationsClassName === `ai-edit-${kind}-gutter`)
    .flatMap(d => Array.from({length: d.range.endLineNumber - d.range.startLineNumber + 1},
      (_, i) => d.range.startLineNumber + i)).sort((a, b) => a - b);
  return {path: file.path, text: model.getValue(), dirty: file.isDirty, dot: shownDot(), bar: shown('ai-diff-banner'),
    toggle: shown('ai-banner-toggle'), title: document.getElementById('ai-review-title').textContent.trim(),
    message: document.getElementById('ai-review-message').title, undo: shown('ai-history-undo'),
    undoEnabled: !document.getElementById('ai-history-undo').disabled,
    accept: shown('ai-review-accept') && !document.getElementById('ai-review-accept').disabled,
    added: lines('added'), modified: lines('modified'), readOnly: !!editor.getRawOptions().readOnly,
    notice: document.querySelector('#editor-notice .editor-notice-text')?.textContent || ''};
  function shownDot() {
    const dot = document.querySelector('#tab-bar .tab.active .dirty-dot');
    return !!dot && dot.style.display !== 'none';
  }
})()"""


class SketchSwitchChecks(unittest.TestCase):
    auto = False

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mcu-ai-switch-")
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(flush_review_journals)
        self.root = Path(self.temp.name).resolve()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        stand_ins: tuple[tuple[Any, str, dict[str, Any]], ...] = (
            (ghost_sketch, "_ghost_store_root", {"return_value": self.root / "owned"}),
            (web_bridge, "find_project_window", {"return_value": None}),
            (web_bridge, "set_active_sketch_dir", {"return_value": True}),
            (web_bridge, "add_recent_project", {}),
            (web_bridge, "load_gui_config", {"return_value": {}}),
            (web_bridge, "save_gui_config", {"return_value": True}))
        for target, name, options in stand_ins:
            self.stack.enter_context(patch.object(target, name, **options))
        self.stack.enter_context(patch("main.core.config.get_ai_auto_mode", side_effect=lambda: self.auto))
        self.stack.enter_context(patch("main.core.config.get_autosave_settings", return_value=(False, 1500)))
        self.bus = MCUSignals()
        self.api = self.backend()
        self.assertTrue(self.api.create_ghost_project()["success"])
        self.panel = MonacoEditorPanel(self.api, ROOT)
        self.addCleanup(self.dispose)
        self.panel.connect_signals(self.bus, connect_theme=False)
        self.panel.resize(1000, 620)
        self.panel.show()
        self.wait_for_tab()

    def backend(self):
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api._lock, api._qt_signals, api._window = threading.Lock(), self.bus, None
        api.sketch_dir_path, api.active_file_path, api.modified_files = None, "", {}
        api.is_busy = api._cloud_project_operation = False
        api.active_operation = api._current_op_phase = api._operation_worker = api._cloud_project_link = None
        api.current_board = api.current_port = ""
        api.current_baud, api.skip_compile = 115200, False
        for name in ("refresh_cloud_project_link", "_restore_project_compile_state", "_load_compat_cache",
                     "_sync_project_hardware_state", "update_skip_compile_availability"):
            setattr(api, name, lambda *args, **kwargs: None)
        api._detect_sketch_baud_rate = lambda: None
        api.ai_review_manager = AIReviewManager(None)
        api.ai_review_manager.project_bound_callback = getattr(api, "_on_ai_project_bound", None)
        api.ai_watcher = AIEditWatcher(None, api.ai_review_manager)
        api.ai_watcher.ai_edit_detected.connect(api._on_ai_edit_detected)
        if hasattr(api, "_on_ai_edit_cancelled"):
            api.ai_watcher.ai_edit_cancelled.connect(api._on_ai_edit_cancelled)
        api.ai_watcher.has_unsaved_changes = api._file_has_unsaved_changes
        self.addCleanup(api.ai_review_manager.shutdown)
        self.addCleanup(api.ai_watcher.shutdown)
        return api

    def dispose(self):
        self.panel.close()
        self.panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()

    def until(self, ready, seconds=12, message=""):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            APP.processEvents()
            value = ready()
            if value:
                return value
            time.sleep(.01)
        self.fail(message or f"Not reached: {self.state()}")

    def rest(self, seconds=.8):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(.01)

    def js(self, script) -> Any:
        answer = []
        self.panel._view.page().runJavaScript(f"JSON.stringify(({script}) ?? null)", 0, answer.append)
        deadline = time.monotonic() + 8
        while not answer and time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(.005)
        self.assertTrue(answer, "The page did not answer")
        return json.loads(answer[0]) if answer[0] else None

    def state(self) -> dict[str, Any]:
        return self.js(STATE) or {}

    def wait_for_tab(self):
        """The sketch open now is on screen, and the watcher knows its files."""
        def ready():
            state = self.state()
            return state and Path(state["path"]).parent == self.api.sketch_dir_path and self.api.ai_watcher._baseline_ready
        self.until(ready)
        self.rest(.5)
        return Path(self.api.active_file_path or "")

    def new_ghost(self):
        self.assertTrue(self.api.create_ghost_project()["success"])
        return self.wait_for_tab()

    def assistant_writes(self, path, text=BLINK):
        path.write_text(text, encoding="utf-8", newline="")

    def type_text(self, text="", *, undo=False):
        """As a person types at the start of the file, and takes it back with ``undo``."""
        self.js(f"""(() => {{ const model = editorInstance.getModel();
          model.pushStackElement();
          model.pushEditOperations([], [{{range: new monaco.Range(1, 1, 1, 1), text: {json.dumps(text or 'x')}}}], () => null);
          if ({json.dumps(undo)}) model.undo(); return true; }})()""")
        self.until(lambda: any(self.api.modified_files.values()))

    def save_all(self):
        """What Save, Save All, Compile, Upload, Export, Cloud and a Ghost Sketch's save do with open text."""
        answer = []
        self.panel.trigger_save_all(callback=lambda: answer.append(True), failure_callback=lambda: answer.append(False))
        self.until(lambda: answer)
        return answer[0]

    def press(self, button):
        """A button is disabled while the action before it is still being finished."""
        self.until(lambda: self.js(f"!document.getElementById('{button}').disabled"))
        self.js(f"(document.getElementById('{button}').click(), true)")

    def accepted_edit(self):
        """An AI edit, accepted: its Undo stands in the bar, which is open."""
        path = Path(self.api.active_file_path or "")
        self.auto = True
        self.js("window.applyAiAutoMode(true) && true")
        self.assistant_writes(path)
        self.until(lambda: self.api.ai_review_manager.get_ai_history_state()["canUndo"])
        self.until(lambda: self.state()["toggle"] and "History" in self.state()["title"])
        if not self.state()["bar"]:
            self.js("(window.toggleAiBanner(), true)")
        state = self.until(lambda: (lambda now: now["bar"] and now["undo"] and now)(self.state()))
        self.assertEqual((state["text"], state["undoEnabled"]), (BLINK, True))
        return path

    def assert_no_history(self):
        self.rest()
        state = self.state()
        self.assertEqual((state["bar"], state["toggle"]), (False, False), state)
        history = self.api.ai_review_manager.get_ai_history_state()
        self.assertEqual((history["canUndo"], history["canRedo"]), (False, False))

    # One sketch after another in the same window

    def test_a_new_ghost_sketch_starts_without_the_history_of_the_one_before(self):
        first = self.accepted_edit()
        second = self.new_ghost()
        self.assertNotEqual(first, second)
        self.assert_no_history()
        # Its own edits get their own history.
        self.assistant_writes(second)
        self.until(lambda: self.api.ai_review_manager.get_ai_history_state()["canUndo"])
        self.until(lambda: self.state()["undo"] and self.state()["toggle"])
        self.press("ai-history-undo")
        self.until(lambda: "Blink" not in second.read_text(encoding="utf-8"))
        self.assertEqual(first.read_text(encoding="utf-8"), BLINK, "Undo reached the sketch before")

    def test_a_saved_sketch_keeps_its_edits_and_reviews_but_shows_no_other_history(self):
        saved = self.root / "Robot"
        saved.mkdir()
        (saved / "Robot.ino").write_text("void setup() {\n}\n\nvoid loop() {\n}\n", encoding="utf-8")
        self.accepted_edit()
        self.assertTrue(self.api.open_project(str(saved))["success"])
        self.wait_for_tab()
        self.assert_no_history()
        self.accepted_edit()
        changes = [item["id"] for item in self.api.ai_review_manager.get_ai_changes()]
        self.assertEqual(len(changes), 1)
        # A review left open waits for the sketch to come back.
        self.auto = False
        self.js("window.applyAiAutoMode(false) && true")
        self.assistant_writes(saved / "Robot.ino", BLINK + "// more\n")
        self.until(lambda: self.state()["accept"])
        self.new_ghost()
        self.assert_no_history()
        self.assertTrue(self.api.open_project(str(saved))["success"])
        self.wait_for_tab()
        self.assertEqual([item["id"] for item in self.api.ai_review_manager.get_ai_changes()][:1], changes)
        state = self.until(lambda: (lambda now: now["accept"] and now["added"] and now)(self.state()))
        self.assertEqual((state["text"], state["added"]), (BLINK + "// more\n", [13]))
        self.assertTrue(self.api.ai_review_manager.list_ai_sessions() or changes)

    def test_opening_the_same_sketch_again_keeps_undo_and_redo(self):
        path = self.accepted_edit()
        self.assertTrue(self.api.open_project(str(path.parent))["success"])
        self.wait_for_tab()
        self.until(lambda: self.state()["undo"] and self.state()["undoEnabled"])
        self.press("ai-history-undo")
        self.until(lambda: "Blink" not in path.read_text(encoding="utf-8"))
        self.until(lambda: "Blink" not in self.state()["text"])
        self.press("ai-history-redo")
        self.until(lambda: self.state()["text"] == BLINK and path.read_text(encoding="utf-8") == BLINK)

    def test_a_cloud_pull_into_the_open_sketch_leaves_no_undo_over_it(self):
        path = self.accepted_edit()
        with self.api.ai_watcher.user_file_operation(path):
            self.assistant_writes(path, "// from the cloud\n")
        self.api.invalidate_cloud_source_buffers()
        applied = []
        self.panel.reload_cloud_snapshot(callback=lambda: applied.append(True), failure_callback=lambda: applied.append(False))
        self.until(lambda: applied)
        self.assertEqual((applied, self.state()["text"]), ([True], "// from the cloud\n"))
        self.assert_no_history()

    def test_saving_a_ghost_sketch_clears_its_history_and_never_unlocks_the_editor(self):
        path = self.accepted_edit()
        self.js("(window.__mcuGhostReadOnly = false, editorInstance.updateOptions({readOnly: true}), true)")
        parent = self.root / "Sketchbook"
        parent.mkdir()
        result = []
        worker = threading.Thread(target=lambda: result.append(self.api.save_ghost_project(str(parent), sketch_name="Lamp")))
        worker.start()
        self.until(lambda: result)
        worker.join()
        self.assertTrue(result[0]["success"], result)
        self.until(lambda: Path(self.state()["path"]) == parent / "Lamp/Lamp.ino")
        self.assert_no_history()
        self.assertTrue(self.state()["readOnly"], "The save locks the editor until it is through")
        self.js("(delete window.__mcuGhostReadOnly, editorInstance.updateOptions({readOnly: false}), true)")
        # The tab moved with its text: typing and saving goes to the saved copy.
        self.type_text("// lamp\n")
        self.assertTrue(self.save_all())
        self.assertEqual((parent / "Lamp/Lamp.ino").read_text(encoding="utf-8"), "// lamp\n" + BLINK)
        self.assertEqual(path.read_text(encoding="utf-8"), BLINK)

    # An AI edit of a file that has unsaved text here

    def test_text_typed_and_taken_back_gives_way_to_the_ai_edit(self):
        """The owner's report: the tab was marked as changed with only the starter in it, and Compile saved it."""
        path = self.new_ghost()
        self.type_text(undo=True)
        self.assertTrue(self.state()["dot"])
        self.assistant_writes(path)
        state = self.until(lambda: (lambda now: now["accept"] and now["added"] and now)(self.state()))
        self.assertEqual((state["text"], state["dirty"]), (BLINK, False))
        self.assertEqual((state["added"], state["modified"]), ([1, 2, 9, 10, 11], [4, 8]))
        self.assertTrue(self.save_all())
        self.assertEqual(path.read_text(encoding="utf-8"), BLINK)
        while self.api.ai_review_manager.has_any_pending_ai_edits():
            waiting = self.api.ai_review_manager.get_ai_edit_reviews()[0]["revision"]
            self.press("ai-review-accept")
            self.until(lambda: not (now := self.api.ai_review_manager.get_ai_edit_reviews()) or now[0]["revision"] != waiting)
            self.rest(.3)
        self.assertEqual((path.read_text(encoding="utf-8"), self.state()["text"]), (BLINK, BLINK))

    def test_a_save_in_the_moment_after_the_ai_wrote_keeps_its_code(self):
        path = self.new_ghost()
        self.type_text(undo=True)
        self.assistant_writes(path)
        self.assertFalse(self.save_all())  # Before the watcher has looked.
        self.assertEqual(path.read_text(encoding="utf-8"), BLINK)
        self.assertIn("holds an AI edit", self.state()["notice"])
        self.until(lambda: self.state()["text"] == BLINK and self.state()["added"])

    def conflict(self):
        path = self.new_ghost()
        starter = path.read_text(encoding="utf-8")
        self.type_text("// my own line\n")
        self.assistant_writes(path)
        self.until(lambda: "Unsaved editor changes conflict" in self.state()["message"] and self.state()["accept"])
        self.assertFalse(self.save_all())
        self.assertEqual(path.read_text(encoding="utf-8"), BLINK)
        self.assertEqual(self.state()["text"], "// my own line\n" + starter)
        return path, starter

    def test_accept_takes_the_ai_edit_over_unsaved_text(self):
        path, _starter = self.conflict()
        self.press("ai-review-accept")
        self.until(lambda: self.state()["text"] == BLINK and not self.state()["dirty"])
        self.assertEqual(path.read_text(encoding="utf-8"), BLINK)
        self.type_text("// after\n")
        self.assertTrue(self.save_all())
        self.assertEqual(path.read_text(encoding="utf-8"), "// after\n" + BLINK)

    def test_reject_keeps_the_users_unsaved_text(self):
        path, starter = self.conflict()
        self.press("ai-review-reject")
        self.until(lambda: not self.api.ai_review_manager.has_any_pending_ai_edits())
        self.rest()
        self.assertEqual(path.read_text(encoding="utf-8"), starter)
        self.assertEqual((self.state()["text"], self.state()["dirty"]), ("// my own line\n" + starter, True))
        self.assertTrue(self.save_all())
        self.assertEqual(path.read_text(encoding="utf-8"), "// my own line\n" + starter)

    def test_text_typed_into_the_ai_edit_saves_as_before(self):
        path = self.new_ghost()
        self.assistant_writes(path)
        self.until(lambda: self.state()["accept"] and self.state()["text"] == BLINK)
        self.type_text("// my note\n")
        self.assertTrue(self.save_all())
        self.assertEqual(path.read_text(encoding="utf-8"), "// my note\n" + BLINK)
        # Shown again, the marks belong to the text on screen: my line is new too.
        self.panel.trigger_ai_review(str(path))
        self.rest()
        self.assertEqual(self.state()["added"][:1] + self.state()["modified"][:1], self.state()["added"][:1] + [1])

    def test_an_edit_the_ai_takes_back_leaves_the_bar_and_the_tab(self):
        path = self.new_ghost()
        starter = path.read_text(encoding="utf-8")
        self.assistant_writes(path)
        self.until(lambda: self.state()["accept"] and self.state()["text"] == BLINK)
        self.assistant_writes(path, starter)
        self.until(lambda: self.state()["text"] == starter and not self.state()["bar"])
        self.assertEqual((self.state()["added"], self.state()["modified"], self.state()["dirty"]), ([], [], False))

    def test_a_file_that_lost_the_ai_text_gets_it_back_on_accept(self):
        """An older version saved the earlier text over it; its marks never stand on that text."""
        path = self.new_ghost()
        starter = path.read_text(encoding="utf-8")
        self.assistant_writes(path)
        self.until(lambda: self.state()["accept"] and self.state()["text"] == BLINK)
        path.write_text(starter, encoding="utf-8", newline="")
        self.api.ai_watcher.note_user_save(path, starter)
        web_bridge._sketch_ram_cache.invalidate()
        self.js("window.reloadActiveFile() && true")
        self.until(lambda: self.state()["text"] == starter)
        self.panel.trigger_ai_review(str(path))
        state = self.until(lambda: (lambda now: now["text"] == starter and now["accept"] and now)(self.state()))
        self.assertEqual((state["added"], state["modified"]), ([], []))
        self.assertIn("Accept writes the AI edit into it", state["message"])
        self.press("ai-review-accept")
        self.until(lambda: self.state()["text"] == BLINK)
        self.assertEqual(path.read_text(encoding="utf-8"), BLINK)


if __name__ == "__main__":
    unittest.main(verbosity=2)
