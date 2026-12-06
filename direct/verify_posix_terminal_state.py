"""Hardware-free Linux terminal lifecycle checks; never start a real PTY."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget
from main.qt import posix_terminal_panel as terminal
from main.qt.garbage_collection import install_gui_garbage_collector

APP = QApplication.instance() or QApplication([])
COLLECTOR = install_gui_garbage_collector(APP)
PANELS = []
REAL_SESSION = terminal.PtySession


class FakeView(QWidget):
    loadFinished = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._page = Mock()
        self.setUrl = Mock()

    def page(self):
        return self._page


class FakeSession(QObject):
    output = Signal(str)
    ended = Signal(str)
    exited = Signal()
    zoomed = Signal(int)

    def __init__(self, cwd, argv, parent=None):
        super().__init__(parent)
        self.cwd, self.argv = cwd, argv
        self.start = Mock()
        self.close = Mock()


class FakeChannel:
    def __init__(self, parent):
        self.registerObject = Mock()


class PosixTerminalStateChecks(unittest.TestCase):
    def setUp(self):
        for name, value in (("QWebEngineView", FakeView), ("QWebChannel", FakeChannel), ("PtySession", FakeSession)):
            patcher = patch.object(terminal, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        font = patch("main.core.config.get_monitor_font_size", return_value=12)
        font.start()
        self.addCleanup(font.stop)
        shell = patch.object(terminal.shutil, "which", side_effect=lambda name: "/usr/bin/" + name)
        shell.start()
        self.addCleanup(shell.stop)
        self.backend = SimpleNamespace(sketch_dir_path=str(ROOT / "temp" / "fixture-sketch"))

    def panel(self, cls=terminal.PosixTerminalPanel):
        panel = cls(self.backend)
        PANELS.append(panel)
        self.addCleanup(panel.close)
        return panel

    def assert_empty(self, panel):
        self.assertEqual(panel._tabs.count(), 0)
        self.assertFalse(panel._sessions)
        self.assertFalse(panel._is_active)
        self.assertIs(panel._stack.currentWidget(), panel._empty)
        self.assertTrue(all(not button.isEnabled() for button in panel._session_actions))

    def test_initial_reveal_theme_and_visible_reset_never_create_shell(self):
        panel = self.panel()
        self.assert_empty(panel)
        panel.show()
        APP.processEvents()
        with patch.object(panel, "add_session") as create:
            panel._on_tab_revealed()
            panel._on_tab_hidden()
            panel._on_tab_revealed()
            panel.apply_theme("solarized")
            panel.set_font_size(18)
            panel.set_responsive_width(500)
            panel.reset_for_project(str(ROOT / "temp" / "another-fixture"))
            create.assert_not_called()
        self.assert_empty(panel)

    def test_new_bash_is_explicit_and_last_close_stays_empty(self):
        panel = self.panel()
        panel.add_session()
        self.assertEqual(panel._tabs.count(), 1)
        self.assertIs(panel._stack.currentWidget(), panel._tabs)
        self.assertTrue(all(button.isEnabled() for button in panel._session_actions))
        view = panel._tabs.currentWidget()
        session, channel = panel._sessions[view]
        self.assertEqual(session.argv, ["/usr/bin/bash", "-i"])
        self.assertEqual(session.cwd, self.backend.sketch_dir_path)
        session.start.assert_not_called()  # Only the local renderer's bridge starts it.
        view.loadFinished.emit(True)
        self.assertTrue(view.page().runJavaScript.called)
        panel._clear()
        self.assertEqual(view.page().runJavaScript.call_args.args[0], "window.clearTerminal?.()")
        panel._end_current()
        session.close.assert_called_once()
        self.assert_empty(panel)
        with patch.object(panel, "add_session") as create:
            panel._on_tab_revealed()
            create.assert_not_called()
        self.assert_empty(panel)

    def test_zoom_keys_in_any_session_size_every_session(self):
        panel = self.panel()
        panel.add_session()
        panel.add_session()
        first, second = (panel._tabs.widget(index) for index in range(2))
        panel._sessions[first][0].zoomed.emit(1)   # Ctrl+= twice in the first shell.
        panel._sessions[first][0].zoomed.emit(1)
        self.assertEqual(panel._font_size, 14)
        configured = [call.args[0] for call in second.page().runJavaScript.call_args_list
                      if call.args[0].startswith("window.configureTerminal")]
        self.assertIn(", 14, ", configured[-1], "The other session follows the zoom")
        panel._sessions[second][0].zoomed.emit(-1)
        self.assertEqual(panel._font_size, 13)
        panel._sessions[second][0].zoomed.emit(0)  # Ctrl+0: the app's terminal size again.
        self.assertEqual(panel._font_size, 12)

    def test_exit_disposes_only_that_session_tab(self):
        panel = self.panel()
        panel.add_session()
        panel.add_session()
        first, second = (panel._tabs.widget(index) for index in range(2))
        first_session = panel._sessions[first][0]
        first_session.exited.emit()  # `exit` or Ctrl+D in the first shell.
        APP.processEvents()
        self.assertEqual(panel._tabs.count(), 1)
        self.assertIs(panel._tabs.widget(0), second)
        self.assertNotIn(first, panel._sessions)
        first_session.close.assert_called_once()
        panel._sessions[second][0].exited.emit()
        APP.processEvents()
        self.assert_empty(panel)
        with patch.object(panel, "add_session") as create:
            panel._on_tab_revealed()
            create.assert_not_called()  # Nothing restarts or replays a shell.

    def test_renderer_failure_keeps_its_tab(self):
        panel = self.panel()
        panel.add_session()
        view = panel._tabs.currentWidget()
        panel._renderer_terminated(view)
        APP.processEvents()
        self.assertEqual(panel._tabs.count(), 1)
        self.assertIn("Terminal view stopped", panel._label.text())

    def test_terminal_bridge_opens_only_web_links(self):
        from PySide6.QtCore import QUrl
        self.assertEqual(terminal._web_link("https://example.com/a?b=c"), "https://example.com/a?b=c")
        for unsafe in ("file:///etc/passwd", "javascript:alert(1)", "https://", "http://exa mple.com",
                       "https://example.com/\x07", "ftp://example.com"):
            self.assertEqual(terminal._web_link(unsafe), "", unsafe)
        opened = []
        with patch.object(terminal.QDesktopServices, "openUrl", side_effect=lambda url: opened.append(url)):
            session = REAL_SESSION(str(ROOT), ["/bin/true"])
            session.openLink("file:///etc/passwd")
            session.openLink("https://example.com/docs")
        self.assertEqual(opened, [QUrl("https://example.com/docs")])

    def test_project_reset_closes_sessions_and_returns_to_empty(self):
        panel = self.panel()
        panel.show()
        panel.add_session()
        panel.add_session()
        sessions = [entry[0] for entry in panel._sessions.values()]
        destination = str(ROOT / "temp" / "next-fixture")
        panel.reset_for_project(destination)
        for session in sessions:
            session.close.assert_called_once()
        self.assert_empty(panel)
        panel.add_session()
        self.assertEqual(next(iter(panel._sessions.values()))[0].cwd, destination)

    def test_missing_shell_keeps_empty_without_browser_or_pty(self):
        panel = self.panel()
        with patch.object(terminal.shutil, "which", return_value=None), patch.object(terminal, "QWebEngineView") as view:
            panel.add_session()
            view.assert_not_called()
        self.assert_empty(panel)
        self.assertIn("Install Bash", panel._label.text())

    def test_assistant_compatibility_import_uses_the_dedicated_panel(self):
        from main.qt.posix_ai_panel import PosixAIPanel
        self.assertIs(terminal.PosixAIPanel, PosixAIPanel)
        self.assertFalse(issubclass(PosixAIPanel, terminal.PosixTerminalPanel))


if __name__ == "__main__":
    unittest.main(verbosity=2)
