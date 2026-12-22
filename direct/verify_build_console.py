#!/usr/bin/env python3
"""Hardware-free integration checks for Build Console display and retained logs.

Uses real offscreen Qt widgets with persistence mocked. Starts no backend,
services, compiler, installer, serial connection, or live metadata generation.
"""
from __future__ import annotations

import os
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from main.core import config
from main.qt.console_panel import ConsolePanel, ConsolePanelContainer
from main.qt.log_colors import themed_log_colors
from src.modules.runtime_resources import performance_profile

APP = QApplication.instance() or QApplication([])


def flush(console):
    while console._queue:
        console._flush_queue()


class BuildConsoleChecks(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(config, "_load_raw_config", return_value={"shared": {}, "instances": {}}))
        self.stack.enter_context(patch.object(config, "load_gui_config", return_value={}))
        self.stack.enter_context(patch.object(config, "_save_raw_config", side_effect=AssertionError("live persistence write")))
        self.stack.enter_context(patch.object(config, "save_gui_config", side_effect=AssertionError("live settings write")))
        self.stack.enter_context(patch.object(config, "get_theme_mode", return_value="default"))
        self.stack.enter_context(patch.object(config, "get_monitor_font_size", return_value=11))
        self.stack.enter_context(patch.object(config, "get_hide_build_console_warnings", return_value=False))

    def widget(self, container=False):
        widget = ConsolePanelContainer() if container else ConsolePanel()
        widget.resize(960, 220)
        def dispose():
            widget.close()
            widget.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(dispose)
        return widget

    def add_unit(self, console, number):
        console.append_log({"text": f"  ⚙ Compiling source_{number:03d}.cpp.o...", "tag": "info", "timestamp": "[01:02:03]"})

    def test_original_journal_shows_every_compiling_file_and_copy_matches(self):
        panel = self.widget(container=True)
        console = panel.console
        for number in range(32):
            self.add_unit(console, number)
        flush(console)
        text = console.toPlainText()
        self.assertFalse(hasattr(panel.header, "_btn_details"))
        self.assertFalse(hasattr(console, "_activity_entries"))
        self.assertEqual(text.count("  Compiling source_"), 32)
        self.assertNotIn("⚙", text)
        for number in range(32):
            self.assertIn(f"source_{number:03d}.cpp.o...", text)
        raw = console.get_content_for_clipboard(False)
        self.assertEqual(text, raw)
        self.assertNotIn("Compiling source units", raw)
        with patch("main.qt.console_panel.QTimer.singleShot"):
            panel.header._copy_console()
        self.assertEqual(APP.clipboard().text(), raw)

    def test_original_dividers_worker_banner_and_timing_frame_stay_aligned(self):
        console = self.widget()
        width = 40
        def row(value):
            return '║ ' + value.ljust(width - 4) + ' ║'
        frame = [
            '╔' + '═' * (width - 2) + '╗',
            row('Compilation Time Breakdown'),
            '╠' + '═' * (width - 2) + '╣',
            row('Code Build & Compilation : 4.2s'),
            row('Total Elapsed Time       : 7.1s'),
            '╚' + '═' * (width - 2) + '╝',
        ]
        events = [
            ('=' * 50, 'header'),
            ('  ⚙  COMPILING (PlatformIO)', 'header'),
            ('=' * 50, 'header'),
            ('⚡ Running Parallel Compilation on 6 Logical Processors', 'header'),
            ('  ─' + '─' * 49, 'purple_dim'),
            *[(text, 'purple_header') for text in frame],
        ]
        for text, tag in events:
            console.append_log({'text': text, 'tag': tag})
        flush(console)
        from main.qt.log_buffer import app_text
        expected = '\n'.join(app_text(text) for text, _ in events)
        self.assertNotIn('⚡', expected)
        for size in (11, 18):
            console.set_font_size(size)
            for mode in ('default', 'light', 'solarized_dark'):
                console.apply_theme(mode)
                self.assertEqual(console.toPlainText(), expected)
                self.assertEqual(console.get_content_for_clipboard(False), expected)
                widths = []
                for text in frame:
                    block = console.document().find(text).block()
                    console.document().documentLayout().ensureBlockLayout(block)
                    widths.append(block.layout().lineAt(0).naturalTextWidth())
                self.assertLess(max(widths) - min(widths), 1.0, widths)

    def test_app_lines_show_no_emoji_and_keep_their_svg_gutter_icon(self):
        console = self.widget()
        rows = (
            ("  ℹ Note at OTA-Test.ino:931:35", "info", "  Note at OTA-Test.ino:931:35"),
            ("  ⚠️ Board is out of date", "warning", "  Board is out of date"),
            ("  ✅ Upload finished 👍🏽", "success", "  Upload finished 👍🏽"),
            ('  12 | Serial.println("✅ ok");', "normal", '  12 | Serial.println("✅ ok");'),
            ("  ▰▰▱ 66% → ok ─", "info", "  ▰▰▱ 66% → ok ─"),
        )
        for text, tag, _shown in rows:
            console.append_log({"text": text, "tag": tag})
        flush(console)
        lines = console.toPlainText().split("\n")
        self.assertEqual(lines, [shown for _text, _tag, shown in rows])
        block = console.document().firstBlock()
        self.assertEqual(console._gutter_icon(block)[0] != "", True, "The info line keeps its SVG icon")

    def test_serial_monitor_keeps_board_emoji_and_drops_app_emoji(self):
        from main.qt.serial_panel import SerialOutputView
        view = SerialOutputView()
        self.addCleanup(view.deleteLater)
        view.append_log({"text": "  ℹ Connected to COM3", "tag": "info", "stream": False})
        view.append_log({"text": "board says ✅ 🌡️ 21C\n", "tag": "normal", "stream": True})
        while view._queue:
            view._flush_queue()
        text = view.toPlainText()
        self.assertIn("Connected to COM3", text)
        self.assertNotIn("ℹ", text)
        self.assertIn("board says ✅ 🌡️ 21C", text)

    def test_a_busy_window_leaves_its_stack_in_the_stall_log(self):
        import tempfile, time
        from main.qt.stall_watch import StallWatch
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "gui-stall-test.log"
            watch = StallWatch(path=log)
            self.addCleanup(watch.stop)
            def busy_compile_step():
                time.sleep(2.8)
            busy_compile_step()
            QCoreApplication.processEvents()
            deadline = time.monotonic() + 3
            while not log.exists() and time.monotonic() < deadline:
                time.sleep(0.1)
            watch.stop()
            text = log.read_text(encoding="utf-8")
            self.assertIn("window busy for", text)
            self.assertIn("busy_compile_step", text)

    def test_wheel_over_the_tool_tabs_does_not_change_the_tool(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from main.qt.glass import PaneTabs, WorkspaceTabBar
        from PySide6.QtWidgets import QWidget
        tabs = PaneTabs()
        self.addCleanup(tabs.deleteLater)
        tabs.setTabBar(WorkspaceTabBar(tabs))
        for name in ("Build Console", "Serial Monitor", "Terminal"):
            tabs.addTab(QWidget(), name)
        tabs.resize(600, 200)
        tabs.show()
        QCoreApplication.processEvents()
        bar = tabs.tabBar()
        for delta in (-120, 120, -360):
            event = QWheelEvent(QPointF(20, 10), QPointF(bar.mapToGlobal(QPoint(20, 10))), QPoint(0, 0), QPoint(0, delta),
                                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            QCoreApplication.sendEvent(bar, event)
            self.assertEqual(tabs.currentIndex(), 0)

    def test_incremental_build_does_not_invent_compiling_file_events(self):
        console = self.widget()
        for text, tag in (
            ('=' * 50, 'header'),
            ('  ℹ Incremental build enabled; successful objects are preserved.', 'info'),
            ('  📏 Checking firmware size...', 'dim'),
            ('  ✔ Compilation successful! (7.1s)', 'success'),
        ):
            console.append_log({'text': text, 'tag': tag})
        flush(console)
        self.assertNotIn('Compiling source', console.toPlainText())
        self.assertNotIn('Compiling source units', console.toPlainText())
        self.assertIn('Checking firmware size', console.toPlainText())
        self.assertIn('=' * 50, console.toPlainText())

    def test_diagnostics_source_carets_and_unknown_rows_are_run_barriers(self):
        console = self.widget()
        self.add_unit(console, 0)
        self.add_unit(console, 1)
        preserved = [
            ("src/main.cpp:12: error: call is ambiguous", "error"),
            ('  12 | compile("first candidate");', "normal"),
            ("     | ^~~~~~~", "dim"),
            ("src/main.cpp:3: note: candidate declared here", "info"),
            ("Compiling failed to create target .o", "normal"),
        ]
        for text, tag in preserved:
            console.append_log({"text": text, "tag": tag})
        self.add_unit(console, 2)
        flush(console)
        displayed = console.toPlainText()
        self.assertEqual(displayed.count("  Compiling source_"), 3)
        for text, _ in preserved:
            self.assertIn(text, displayed)
            self.assertIn(text, console.get_content_for_clipboard(False))
        self.assertLess(displayed.index("source_001.cpp.o"), displayed.index(preserved[0][0]))
        self.assertLess(displayed.index(preserved[-1][0]), displayed.index("source_002.cpp.o"))

    def test_hidden_warnings_stay_in_history_and_copy(self):
        console = self.widget()
        console.set_hide_warnings(True)
        console.append_log({"text": "driver.cpp:7: warning: unused value", "tag": "warning"})
        console.append_log({"text": "fatal error context", "tag": "error"})
        console.append_log({"text": "[Display backlog: 2 older entries omitted to protect memory]", "tag": "system"})
        flush(console)
        self.assertNotIn("unused value", console.toPlainText())
        self.assertIn("fatal error context", console.toPlainText())
        self.assertIn("older entries omitted", console.toPlainText())
        self.assertIn("unused value", console.get_content_for_clipboard(False))
        console.set_hide_warnings(False)
        self.assertIn("unused value", console.toPlainText())
        self.assertEqual(len(console._entries), 3)

    def test_copy_flushes_pending_messages_without_waiting_for_timer(self):
        console = self.widget()
        console.append_log({"text": "pending compiler diagnostic", "tag": "error"})
        self.assertTrue(console._flush_timer.isActive())
        self.assertEqual(console.get_content_for_clipboard(False), "pending compiler diagnostic")
        self.assertFalse(console._queue)
        self.assertFalse(console._flush_timer.isActive())

    def test_compact_options_follow_external_preference_changes_without_writes(self):
        panel = self.widget(container=True)
        panel.header.sync_clear_on_action(False)
        panel.header.sync_clear_serial_on_action(True)
        self.assertFalse(panel.header.cb_auto_clear.isChecked())
        self.assertTrue(panel.header.cb_auto_clear_serial.isChecked())
        self.assertIn(panel.header.cb_auto_clear, panel.footer.checkboxes())

    def test_unknown_tags_and_progress_patterns_keep_caches_bounded(self):
        console = self.widget()
        for start in range(0, 320, 64):
            for number in range(start, start + 64):
                console.append_log({"text": f"unknown event {number}", "tag": f"unknown-{number}"})
            flush(console)
        self.assertLessEqual(len(console._formats), len(console._tag_colors) + 1)
        for start in range(0, 320, 64):
            for number in range(start, start + 64):
                console.append_log({"text": f"progress {number}", "tag": "info", "replace_pattern": rf"progress {number}\b"})
            flush(console)
        self.assertLessEqual(len(console._patterns), 128)
        self.assertLessEqual(len(console._progress_blocks), 128)
        # A cache-evicted progress row inside the bounded lookup horizon must
        # update by identity rather than duplicate itself in the document.
        console.append_log({"text": "progress 100 updated", "tag": "info", "replace_pattern": r"progress 100\b"})
        flush(console)
        self.assertEqual(console.toPlainText().count("progress 100"), 1)
        console.clear()
        self.assertFalse(console._patterns)
        self.assertFalse(console._progress_blocks)

    def test_producer_timestamps_and_multiline_content_survive_toggle(self):
        console = self.widget()
        console.append_log({"text": "first\n  3 | call();\n    ^~~~~", "timestamp": "[07:08:09]"})
        console.append_log({"text": "[01:02:03.125] diagnostic\n  9 | source();", "timestamp": "[10:11:12]"})
        flush(console)
        raw = "first\n  3 | call();\n    ^~~~~\ndiagnostic\n  9 | source();"
        self.assertEqual(console.get_content_for_clipboard(False), raw)
        console.set_timestamp_enabled(True)
        stamped = console.get_content_for_clipboard(True)
        self.assertEqual(stamped, "[07:08:09] first\n  3 | call();\n    ^~~~~\n[01:02:03.125] diagnostic\n  9 | source();")
        self.assertEqual(console.toPlainText(), stamped)
        console.set_timestamp_enabled(False)
        self.assertEqual(console.toPlainText(), raw)

    def test_fragmented_ansi_and_osc_controls_are_cleaned_and_clear_resets(self):
        console = self.widget()
        for text in ("\x1b[3", "1mred", "\x1b[0m normal", "\x1b]0;invisible title", "\x1b", "\\ visible"):
            console.append_log({"text": text, "newline": False})
        flush(console)
        self.assertEqual(console.toPlainText(), "red normal visible")
        self.assertEqual(console.get_content_for_clipboard(False), "red normal visible")
        console.append_log({"text": "\x1b[", "newline": False})
        console.clear()
        console.append_log({"text": "m new event"})
        flush(console)
        self.assertEqual(console.toPlainText(), "m new event")
        self.assertNotIn("red", console.get_content_for_clipboard(False))

    def test_progress_final_values_respect_diagnostic_barriers(self):
        console = self.widget()
        pattern = r"Writing \[firmware\.bin\]"
        for percent in range(100):
            console.append_log({"text": f"Writing [firmware.bin] {percent}%", "tag": "info", "replace_pattern": pattern})
        flush(console)
        self.assertEqual(console.toPlainText(), "Writing [firmware.bin] 99%")
        console.append_log({"text": "flash warning; preserve context", "tag": "warning"})
        console.append_log({"text": "  8 | Writing [firmware.bin] appears in source", "tag": "normal"})
        console.append_log({"text": "    ^~~~~", "tag": "dim"})
        console.append_log({"text": "Writing [firmware.bin] 100%", "tag": "success", "replace_pattern": pattern})
        flush(console)
        displayed = console.toPlainText()
        self.assertEqual(displayed.count("Writing [firmware.bin]"), 3)
        self.assertIn("Writing [firmware.bin] 99%", displayed)
        self.assertIn("appears in source", displayed)
        self.assertIn("    ^~~~~", displayed)
        self.assertTrue(displayed.endswith("Writing [firmware.bin] 100%"))

    def test_hard_reset_leaves_only_the_connected_boot_row(self):
        from types import SimpleNamespace
        from main.web_bridge import MCUWebBackendAPI
        console = self.widget()
        sent = []
        bridge = SimpleNamespace(emit=lambda name, payload: sent.append(payload))
        for step in range(1, 8):
            MCUWebBackendAPI._emit_boot_connection_progress(bridge, step)
            console.append_log(sent[-1])
            flush(console)
        self.assertEqual(console.toPlainText().count("Boot connection"), 1)
        self.assertIn("Hold BOOT", console.toPlainText())
        MCUWebBackendAPI._emit_boot_connection_progress(bridge, 7, connected=True)
        console.append_log(sent[-1])
        flush(console)
        full = "▰" * 30
        self.assertEqual(console.toPlainText(), f"  Boot connection [ {full} ] | Connected — release BOOT")
        # The same rows in one batch, before the console draws them, end the same way.
        console.clear()
        for payload in sent:
            console.append_log(payload)
        flush(console)
        self.assertEqual(console.toPlainText(), f"  Boot connection [ {full} ] | Connected — release BOOT")
        # Every row but the failure is a live row, which both consoles replace in place.
        self.assertTrue(all(payload["tag"] not in ("warning", "error") for payload in sent))

    def test_keyed_upload_rows_finish_across_output_and_diagnostics(self):
        console = self.widget()
        console.append_log({"text": "Hold BOOT now", "tag": "info", "progress_key": "1:upload-boot-hint", "timestamp": "[01:02:03]"})
        console.append_log({"text": "Connecting 8/10", "tag": "magenta", "progress_key": "1:upload-connection", "timestamp": "[01:02:03]"})
        flush(console)
        intervening = [
            ("Uploader output before failure", "dim"),
            ("This chip is ESP32, not ESP32-S3", "error"),
            ("  8 | Connecting appears in source", "normal"),
        ]
        for text, tag in intervening:
            console.append_log({"text": text, "tag": tag, "timestamp": "[04:05:06]"})
        flush(console)
        console.append_log({"text": "BOOT polling ended", "tag": "info", "progress_key": "1:upload-boot-hint", "timestamp": "[07:08:09]"})
        console.append_log({"text": "Connection failed", "tag": "error", "progress_key": "1:upload-connection", "timestamp": "[07:08:09]"})
        flush(console)
        expected = "\n".join(["BOOT polling ended", "Connection failed", *[text for text, _ in intervening]])
        self.assertEqual(console.toPlainText(), expected)
        self.assertEqual(console.get_content_for_clipboard(False), expected)
        self.assertEqual(len(console._entries), 5)
        for mode in ("default", "light", "solarized_dark"):
            console.apply_theme(mode)
            self.assertEqual(console.toPlainText(), expected)
            color = console.document().find("Connection failed").charFormat().foreground().color().name()
            self.assertEqual(color, themed_log_colors(mode)["error"])
            console.set_timestamp_enabled(True)
            stamped = "\n".join([
                "[07:08:09] BOOT polling ended", "[07:08:09] Connection failed",
                *["[04:05:06] " + text for text, _ in intervening],
            ])
            self.assertEqual(console.toPlainText(), stamped)
            self.assertEqual(console.get_content_for_clipboard(True), stamped)
            console.set_timestamp_enabled(False)
            self.assertEqual(console.toPlainText(), expected)

    def test_progress_keys_separate_operations_and_final_diagnostics_are_immutable(self):
        console = self.widget()
        for key in ("1:upload-connection", "2:upload-connection"):
            console.append_log({"text": "Connecting 1/10", "tag": "magenta", "progress_key": key})
        flush(console)
        self.assertEqual(console.toPlainText(), "Connecting 1/10\nConnecting 1/10")
        console.append_log({"text": "Connection failed", "tag": "error", "progress_key": "1:upload-connection"})
        console.append_log({"text": "Connected", "tag": "success", "progress_key": "2:upload-connection"})
        flush(console)
        self.assertEqual(console.toPlainText(), "Connection failed\nConnected")
        console.append_log({"text": "Late connecting update", "tag": "magenta", "progress_key": "1:upload-connection"})
        flush(console)
        self.assertEqual(console.toPlainText(), "Connection failed\nConnected\nLate connecting update")
        self.assertEqual(console.get_content_for_clipboard(False), console.toPlainText())

    def test_keyed_stop_status_is_visible_with_warning_filter_and_clear_resets_identity(self):
        console = self.widget()
        console.set_hide_warnings(True)
        console.append_log({"text": "Connecting", "tag": "magenta", "progress_key": "1:upload-connection"})
        flush(console)
        console.append_log({"text": "Ordinary warning", "tag": "warning"})
        console.append_log({"text": "Connection stopped", "tag": "warning", "progress_key": "1:upload-connection"})
        flush(console)
        self.assertEqual(console.toPlainText(), "Connection stopped")
        self.assertIn("Ordinary warning", console.get_content_for_clipboard(False))
        console.apply_theme("light")
        self.assertEqual(console.toPlainText(), "Connection stopped")
        console.clear()
        self.assertFalse(console._keyed_progress)
        console.append_log({"text": "Connecting again", "tag": "magenta", "progress_key": "1:upload-connection"})
        flush(console)
        self.assertEqual(console.toPlainText(), "Connecting again")
        self.assertEqual(console.get_content_for_clipboard(False), "Connecting again")

    def test_keyed_replacement_is_bounded_and_never_matches_ordinary_patterns(self):
        console = self.widget()
        pattern = r"Connecting"
        console.append_log({"text": "Connecting owned row", "replace_pattern": pattern, "progress_key": "1:upload-connection"})
        console.append_log({"text": "Connecting ordinary row", "replace_pattern": pattern})
        flush(console)
        self.assertEqual(console.toPlainText(), "Connecting owned row\nConnecting ordinary row")
        for number in range(251):
            console.append_log({"text": f"retained output {number}"})
        flush(console)
        console.append_log({"text": "Connection failed", "tag": "error", "progress_key": "1:upload-connection"})
        flush(console)
        self.assertTrue(console.toPlainText().startswith("Connection failed\nConnecting ordinary row\n"))
        self.assertNotIn("Connecting owned row", console.get_content_for_clipboard(False))
        self.assertLessEqual(len(console._progress_blocks), 128)
        self.assertLessEqual(console._entries.chars, console._entries.max_chars)

    def test_keyed_upload_rows_survive_long_output_and_generic_block_cache_eviction(self):
        console = self.widget()
        console.append_log({"text": "Connecting 8/10", "tag": "magenta", "progress_key": "1:upload-connection"})
        console.append_log({"text": "Hold BOOT now", "tag": "info", "progress_key": "1:upload-boot-hint"})
        flush(console)
        connection_id = console._keyed_progress["1:upload-connection"]["entry"]["id"]
        for number in range(160):
            console.append_log({"text": f"Generic progress {number}", "replace_pattern": rf"Generic progress {number}\b"})
        for number in range(200):
            console.append_log({"text": f"Unrelated uploader output {number}", "tag": "dim"})
        console.append_log({"text": "Wrong chip diagnostic", "tag": "error"})
        flush(console)
        self.assertNotIn(connection_id, console._progress_blocks)
        self.assertEqual(len(console._keyed_progress), 2)
        # Theme and timestamp rebuilds must preserve the separate keyed block
        # identities even though generic progress has exhausted its own cache.
        console.apply_theme("light")
        console.set_timestamp_enabled(True)
        self.assertNotIn(connection_id, console._progress_blocks)
        console.append_log({"text": "Board mismatch", "tag": "error", "progress_key": "1:upload-connection"})
        console.append_log({"text": "Select the matching board", "tag": "info", "progress_key": "1:upload-boot-hint"})
        flush(console)
        console.set_timestamp_enabled(False)
        displayed = console.toPlainText()
        self.assertTrue(displayed.startswith("Board mismatch\nSelect the matching board\n"))
        self.assertNotIn("Connecting", displayed)
        self.assertNotIn("Hold BOOT", displayed)
        self.assertIn("Generic progress 0", displayed)
        self.assertIn("Wrong chip diagnostic", displayed)
        self.assertEqual(console.get_content_for_clipboard(False), displayed)
        self.assertEqual(len(console._entries), 363)

    def test_keyed_progress_cache_is_bounded_and_expired_history_is_never_revived(self):
        console = self.widget()
        for number in range(300):
            console.append_log({"text": f"Keyed progress {number}", "progress_key": f"{number}:upload-connection"})
        flush(console)
        self.assertEqual(len(console._keyed_progress), 128)
        self.assertLessEqual(len(console._progress_blocks), 128)
        console.clear()
        console._entries.max_items = 5
        console.setMaximumBlockCount(5)
        key = "1:upload-connection"
        console.append_log({"text": "Expired connecting row", "progress_key": key})
        flush(console)
        expired = console._keyed_progress[key]["entry"]
        for number in range(10):
            console.append_log({"text": f"New output {number}"})
        flush(console)
        self.assertLess(expired["id"], next(iter(console._entries))["id"])
        console.append_log({"text": "Connection failed", "tag": "error", "progress_key": key})
        flush(console)
        self.assertEqual(expired["text"], "Expired connecting row")
        self.assertNotEqual(console._keyed_progress[key]["entry"]["id"], expired["id"])
        self.assertNotIn("Expired connecting row", console.toPlainText())
        self.assertNotIn("Expired connecting row", console.get_content_for_clipboard(False))
        self.assertEqual(console.toPlainText().count("Connection failed"), 1)
        self.assertEqual(console.get_content_for_clipboard(False).count("Connection failed"), 1)
        console.apply_theme("solarized_dark")
        self.assertEqual(len(console._keyed_progress), 1)
        self.assertEqual(console.toPlainText().count("Connection failed"), 1)

    def test_progress_keys_are_bounded_and_only_single_line_rows_are_mutable(self):
        console = self.widget()
        for invalid in ("", "x" * 161, 42, ["invalid"]):
            console.append_log({"text": "Invalid first", "progress_key": invalid})
            console.append_log({"text": "Invalid second", "progress_key": invalid})
        console.append_log({"text": "Multiline\ncontext", "progress_key": "valid"})
        console.append_log({"text": "Separate single line", "progress_key": "valid"})
        console.append_log({"text": "fragment", "newline": False, "progress_key": "valid"})
        flush(console)
        self.assertEqual(len(console._entries), 11)
        self.assertIn("Multiline\ncontext\nSeparate single linefragment", console.toPlainText())
        self.assertTrue(all(entry.get("progress_key") is None for entry in list(console._entries)[:8]))

    def test_progress_coalescing_supports_legacy_tuples_and_distinct_keys(self):
        from main.qt.log_buffer import coalesce_progress
        legacy = ("Connecting first", "info", True, r"Connecting", "[01:02:03]")
        legacy_last = ("Connecting last", "info", True, r"Connecting", "[01:02:04]")
        first = ("Connecting 1", "info", True, None, "", "1:upload-connection")
        first_last = ("Connecting 2", "info", True, None, "", "1:upload-connection")
        second = ("Connecting 1", "info", True, None, "", "2:upload-connection")
        final = ("Connection failed", "error", True, None, "", "2:upload-connection")
        self.assertEqual(coalesce_progress([legacy, legacy_last, first, first_last, second, final]),
                         [legacy_last, first_last, second, final])

    def test_invalid_patterns_fall_back_to_individual_messages(self):
        console = self.widget()
        for text in ("first fallback diagnostic", "second fallback diagnostic"):
            console.append_log({"text": text, "replace_pattern": "[invalid"})
        flush(console)
        self.assertEqual(console.toPlainText(), "first fallback diagnostic\nsecond fallback diagnostic")
        self.assertEqual(console.get_content_for_clipboard(False), console.toPlainText())

    def test_progress_never_moves_across_notes_or_ordinary_output(self):
        console = self.widget()
        console.clear()
        pattern = r"Writing firmware"
        console.append_log({"text": "Writing firmware 50%", "replace_pattern": pattern})
        console.append_log({"text": "candidate note: preserve its position", "tag": "info"})
        console.append_log({"text": "Writing firmware 100%", "replace_pattern": pattern})
        flush(console)
        expected = "Writing firmware 50%\ncandidate note: preserve its position\nWriting firmware 100%"
        self.assertEqual(console.toPlainText(), expected)
        self.assertEqual(console.get_content_for_clipboard(False), expected)

    def test_drain_and_clear_stop_idle_timer_and_never_resurrect_output(self):
        console = self.widget()
        self.assertFalse(console._flush_timer.isActive())
        console.append_log({"text": "queued build message"})
        self.assertTrue(console._flush_timer.isActive())
        flush(console)
        self.assertFalse(console._flush_timer.isActive())
        console.append_log({"text": "pending build message"})
        console.clear()
        self.assertFalse(console._flush_timer.isActive())
        self.assertFalse(console._queue)
        self.assertFalse(console._entries)
        console.set_timestamp_enabled(True)
        console.apply_theme("light")
        self.assertEqual(console.toPlainText(), "")
        self.assertEqual(console.get_content_for_clipboard(False), "")

    def test_queue_history_and_no_newline_streams_stay_bounded(self):
        for cores in (4, 6, 8):
            with self.subTest(cores=cores), patch("src.modules.runtime_resources.performance_profile", return_value=performance_profile(cores, 8)):
                console = self.widget()
                console.set_hide_warnings(True)
                console.append_log({"text": "early fatal diagnostic", "tag": "error"})
                for number in range(6000):
                    console.append_log({"text": f"ordinary {number}: " + "x" * 180, "newline": False})
                self.assertLessEqual(console._queue.chars, console._queue.max_chars)
                self.assertLessEqual(len(console._queue), console._queue.max_items)
                flush(console)
                self.assertIn("early fatal diagnostic", console.get_content_for_clipboard(False))
                self.assertIn("older entries omitted", console.get_content_for_clipboard(False))
                self.assertLessEqual(console.document().characterCount(), console._history_limit + 1)
                self.assertLessEqual(console.document().lastBlock().length(), 16384)
                for history in (console._entries,):
                    self.assertLessEqual(history.chars, history.max_chars)
                    self.assertLessEqual(len(history), history.max_items)
                self.assertFalse(console._flush_timer.isActive())

    def test_theme_timestamp_changes_preserve_selection_focus_and_reading_anchor(self):
        console = self.widget()
        console.show()
        console.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(console, 3000))
        APP.processEvents()
        for number in range(100):
            console.append_log({"text": f"Row {number:03d} " + "x" * 120, "timestamp": "[01:02:03]"})
        flush(console)
        APP.processEvents()
        console.set_autoscroll(False)
        console.setTextCursor(console.document().find("Row 040"))
        console.setFocus()
        APP.processEvents()
        self.assertTrue(console.hasFocus(), "fixture must have focus before checking preservation")
        console.verticalScrollBar().setValue(35)
        console.horizontalScrollBar().setValue(50)
        visible = console.firstVisibleBlock().text()
        horizontal = console.horizontalScrollBar().value()
        for mode in ("light", "solarized_dark", "default"):
            console.apply_theme(mode)
            self.assertEqual(console.firstVisibleBlock().text(), visible)
            self.assertEqual(console.textCursor().selectedText(), "Row 040")
            self.assertTrue(console.hasFocus())
            self.assertEqual(console.horizontalScrollBar().value(), horizontal)
            color = console.document().find("Row 040").charFormat().foreground().color().name()
            self.assertEqual(color, themed_log_colors(mode)["normal"])
        console.set_timestamp_enabled(True)
        self.assertTrue(console.firstVisibleBlock().text().endswith(visible),
                        f"timestamp anchor changed from {visible!r} to {console.firstVisibleBlock().text()!r}; "
                        f"scroll={console.verticalScrollBar().value()}")
        self.assertEqual(console.textCursor().selectedText(), "Row 040")
        console.set_timestamp_enabled(False)
        self.assertEqual(console.firstVisibleBlock().text(), visible)
        console.append_log({"text": "new output while reading"})
        flush(console)
        self.assertEqual(console.firstVisibleBlock().text(), visible)
        self.assertEqual(console.textCursor().selectedText(), "Row 040")
        self.assertTrue(console.hasFocus())
        console.close()


class MonitorLogChecks(unittest.TestCase):
    """Both monitors follow the screen into the open sketch's build cache, for its AI to read."""

    def test_monitor_logs_follow_clear_and_switch_sketches(self):
        import tempfile
        from types import SimpleNamespace
        from PySide6.QtCore import QObject, Signal
        from main.core.constants import PROJECT_BUILD_CACHE_DIR
        from main.qt import monitor_logs

        class Bus(QObject):
            console_log, serial_log, project_updated = Signal(dict), Signal(dict), Signal(dict)
            console_clear, serial_clear = Signal(), Signal()

        scratch = ROOT / "temp" / "audit"
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            first, second = Path(folder) / "First", Path(folder) / "Second"
            (first / PROJECT_BUILD_CACHE_DIR).mkdir(parents=True)
            second.mkdir()  # No build cache yet: a log never creates one.
            backend, bus = SimpleNamespace(sketch_dir_path=first), Bus()
            logs = monitor_logs.MonitorLogs(backend)
            logs.connect_signals(bus)
            self.addCleanup(logs._writer.shutdown)

            def written(project, name):
                logs.flush()
                logs._writer.submit(lambda: None).result(5)
                path = project / PROJECT_BUILD_CACHE_DIR / name
                return path.read_text(encoding="utf-8") if path.exists() else None

            bus.console_log.emit({"text": "\x1b[31mCompiling\x1b[0m sketch", "newline": True})
            bus.serial_log.emit({"text": "T=21.5", "newline": False})
            bus.serial_log.emit({"text": " C", "newline": True})
            self.assertEqual(written(first, monitor_logs.BUILD_LOG), "Compiling sketch\n", "Plain text, as on screen")
            self.assertEqual(written(first, monitor_logs.SERIAL_LOG), "T=21.5 C\n")
            with patch.object(monitor_logs, "LIMIT", 10):
                for number in range(6):
                    bus.serial_log.emit({"text": f"line{number}", "newline": True})
                self.assertEqual(written(first, monitor_logs.SERIAL_LOG),
                                 "".join(f"line{number}\n" for number in range(6))[-10:], "Only the newest output")
            bus.console_clear.emit()
            self.assertEqual(written(first, monitor_logs.BUILD_LOG), "", "Clear empties the file")
            bus.console_log.emit({"text": "old sketch", "newline": True})
            backend.sketch_dir_path = second
            bus.project_updated.emit({"path": str(second)})
            self.assertEqual(written(first, monitor_logs.BUILD_LOG), "old sketch\n")
            bus.console_log.emit({"text": "new sketch", "newline": True})
            self.assertIsNone(written(second, monitor_logs.BUILD_LOG))
            self.assertFalse((second / PROJECT_BUILD_CACHE_DIR).exists())
            (second / PROJECT_BUILD_CACHE_DIR).mkdir()
            bus.console_log.emit({"text": "again", "newline": True})
            self.assertEqual(written(second, monitor_logs.BUILD_LOG), "new sketch\nagain\n",
                             "Another sketch starts afresh, without the first one's output")



class LibraryInstallChecks(unittest.TestCase):
    """main/core/library_install.py: the library a name means, downloaded, checked and unpacked into Libs."""

    def setUp(self):
        import hashlib
        import io
        import tempfile
        import zipfile
        scratch = ROOT / "temp" / "audit"
        scratch.mkdir(parents=True, exist_ok=True)
        holder = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("Adafruit_NeoPixel-1.12.3/library.properties", "name=Adafruit NeoPixel\nversion=1.12.3\n")
            archive.writestr("Adafruit_NeoPixel-1.12.3/Adafruit_NeoPixel.h", "#pragma once\n")
        self.archive = buffer.getvalue()
        release = {"url": "https://downloads.arduino.cc/libraries/Adafruit_NeoPixel-1.12.3.zip",
                   "archiveFileName": "Adafruit_NeoPixel-1.12.3.zip", "size": len(self.archive),
                   "checksum": "SHA-256:" + hashlib.sha256(self.archive).hexdigest()}
        self.catalog = {
            "Adafruit NeoPixel": {"name": "Adafruit NeoPixel", "includes": ["Adafruit_NeoPixel.h"],
                                  "versions": [{"version": "1.12.3", **release},
                                               {"version": "1.12.2", **release, "url": ""}]},
            "Adafruit NeoMatrix": {"name": "Adafruit NeoMatrix", "includes": ["Adafruit_NeoMatrix.h"], "versions": []},
            "Servo": {"name": "Servo", "includes": ["Servo.h"], "versions": []},
        }

    def download(self, url, partial, metadata, cancel, progress):
        Path(partial).write_bytes(self.archive)

    def test_a_name_or_a_header_finds_one_library_and_close_names_are_offered(self):
        from main.core.library_install import find_library
        self.assertEqual(find_library("adafruit neopixel", self.catalog)[0]["name"], "Adafruit NeoPixel")
        self.assertEqual(find_library("Adafruit_NeoPixel.h", self.catalog)[0]["name"], "Adafruit NeoPixel")
        self.assertEqual(find_library("NeoPixel", self.catalog)[0]["name"], "Adafruit NeoPixel", "One close name")
        item, offered = find_library("Adafruit Neo", self.catalog)
        self.assertIsNone(item, "Two libraries fit: nothing is guessed")
        self.assertEqual(offered, ["Adafruit NeoPixel", "Adafruit NeoMatrix"])

    def test_the_library_lands_in_libs_where_compile_finds_it(self):
        from main.core import library_install
        from src.modules import arduino_lib_req, package_jobs
        with patch.object(arduino_lib_req, "_download_package_archive", self.download), \
                patch.object(package_jobs, "builds_running", return_value=False):
            result = library_install.install_library("Adafruit_NeoPixel.h", download_dir=str(self.root),
                                                     catalog=self.catalog)
            self.assertTrue(result["success"], result)
            folder = self.root / "Libs" / "Adafruit_NeoPixel-1.12.3"
            self.assertEqual(Path(result["folder"]), folder)
            self.assertTrue(any(folder.rglob("Adafruit_NeoPixel.h")))
            self.assertEqual(sorted(path.name for path in (self.root / "Libs").iterdir()), [folder.name],
                             "No partial download or staging folder is left behind")
            again = library_install.install_library("Adafruit NeoPixel", download_dir=str(self.root), catalog=self.catalog)
            self.assertTrue(again["success"] and again["already"], again)
            missing = library_install.install_library("Adafruit NeoPixel@1.12.2", download_dir=str(self.root),
                                                      catalog=self.catalog)
            self.assertFalse(missing["success"])
            self.assertIn("Releases: 1.12.3, 1.12.2.", missing["message"])
            self.assertIn("Did you mean", library_install.install_library(
                "Adafruit Neo", download_dir=str(self.root), catalog=self.catalog)["message"])
        self.archive = b"<html>Not found</html>"
        with patch.object(arduino_lib_req, "_download_package_archive", self.download), \
                patch.object(package_jobs, "builds_running", return_value=False):
            broken = dict(self.catalog)
            broken["Servo"] = {"name": "Servo", "includes": [], "versions": [
                {"version": "1.2.2", "url": "https://downloads.arduino.cc/libraries/Servo-1.2.2.zip",
                 "archiveFileName": "Servo-1.2.2.zip", "size": 0, "checksum": ""}]}
            result = library_install.install_library("Servo", download_dir=str(self.root), catalog=broken)
            self.assertFalse(result["success"], "An error page is never unpacked as a library")
            self.assertFalse((self.root / "Libs" / "Servo-1.2.2").exists())
        with patch.object(package_jobs, "builds_running", return_value=True):
            result = library_install.install_library("Servo", download_dir=str(self.root), catalog=self.catalog)
            self.assertFalse(result["success"])
            self.assertIn("compiling or uploading", result["message"])


class AIButtonChecks(unittest.TestCase):
    """`mcu-flasher` in an assistant's terminal presses Clean, Compile and Upload in MCU Flasher."""

    def setUp(self):
        import tempfile
        from types import SimpleNamespace
        from PySide6.QtCore import QObject, Signal
        from main.core import ai_buttons
        from main.core.constants import PROJECT_BUILD_CACHE_DIR
        from main.qt.ai_buttons import AIButtons

        class Bus(QObject):
            operation_phase = Signal(dict)

            def flush_pending_logs(self, stream):
                self.flushed = stream

        scratch = ROOT / "temp" / "audit"
        scratch.mkdir(parents=True, exist_ok=True)
        holder = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(holder.cleanup)
        self.sketch = Path(holder.name) / "Blink"
        (self.sketch / "src" / "h").mkdir(parents=True)
        (self.sketch / PROJECT_BUILD_CACHE_DIR).mkdir()
        self.folder = self.sketch / PROJECT_BUILD_CACHE_DIR / ai_buttons.FOLDER
        self.lines, self.notes, self.presses = [], [], []
        self.backend = SimpleNamespace(sketch_dir_path=self.sketch, is_busy=False, active_operation=None,
                                       emit=lambda name, payload: (self.notes.append(payload) if name == "notification"
                                                                   else self.lines.append(payload.get("text"))))
        toolbar = SimpleNamespace(press=lambda button, done: self.presses.append((button, done)),
                                  _is_busy=lambda: self.backend.is_busy)
        logs = SimpleNamespace(build_console=lambda: "Compiling Blink.ino\nRAM:   [=         ]  6.5%\n")
        self.bus = Bus()
        self.buttons = AIButtons(self.backend, toolbar, logs, self.bus)
        self.addCleanup(self.buttons._io.shutdown)
        self.addCleanup(self.buttons._library_io.shutdown)
        self.addCleanup(self.buttons._timer.stop)

    def command(self, *args):
        """The real launcher, as an assistant's terminal runs it, below the sketch's root."""
        import subprocess
        environment = {key: value for key, value in os.environ.items() if key not in ("DISPLAY", "WAYLAND_DISPLAY")}
        launcher = ROOT / "src/agent-bin" / ("mcu-flasher.cmd" if sys.platform == "win32" else "mcu-flasher")
        return subprocess.Popen([str(launcher), *args], cwd=self.sketch / "src" / "h",
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                env=environment)

    def until(self, condition, seconds=20):
        import time
        deadline = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), deadline, "Timed out")
            QTest.qWait(50)

    def outcome(self, process):
        self.until(lambda: process.poll() is not None)
        return process.returncode, process.stdout.read()

    def test_compile_runs_in_mcu_flasher_and_the_ai_reads_its_outcome(self):
        process = self.command("compile")
        self.until(lambda: self.presses)
        button, done = self.presses.pop()
        self.assertEqual(button, "compile")
        self.backend.is_busy = True
        done("")
        # The user sees who pressed it in a notification, not in the Build Console (December 16).
        self.assertEqual([note["title"] for note in self.notes], ["The AI pressed Compile"])
        self.assertFalse(any("AI pressed" in str(line) for line in self.lines), self.lines)
        QTest.qWait(300)
        self.bus.operation_phase.emit({"phase": "idle", "is_busy": False, "op": "compile", "success": False})
        self.backend.is_busy = False  # Above: an earlier action's late idle. Below: another action's outcome.
        self.bus.operation_phase.emit({"phase": "idle", "is_busy": False, "op": "upload", "success": False})
        QTest.qWait(500)
        self.bus.operation_phase.emit({"phase": "idle", "is_busy": False, "op": "compile", "success": True})
        code, output = self.outcome(process)
        self.assertEqual(code, 0, output)
        self.assertIn("MCU Flasher pressed Compile.", output)
        self.assertIn("RAM:   [=         ]  6.5%", output, "The Build Console's text reaches the AI")
        self.assertTrue(output.rstrip().endswith("Compile succeeded."), output)
        self.assertEqual(self.bus.flushed, "console", "Queued console lines land before the answer")
        from main.core import ai_buttons
        self.assertFalse((self.folder / ai_buttons.REQUEST).exists())
        code, output = self.outcome(self.command("wait"))
        self.assertEqual(code, 0, "wait repeats the last outcome")

    def test_the_ai_reads_and_sets_the_flavour_as_the_menu_does(self):
        import copy
        default = {"available": True, "reason": "", "board": "ESP32S3 Dev Module", "changed": 0, "menus": [
            {"id": "PSRAM", "title": "PSRAM", "default": "disabled", "selected": "disabled", "options": [
                {"id": "disabled", "label": "Disabled", "supported": True},
                {"id": "enabled", "label": "QSPI PSRAM", "supported": True},
                {"id": "opi", "label": "OPI PSRAM", "supported": True}]},
            {"id": "UploadSpeed", "title": "Upload Speed", "default": "460800", "selected": "460800", "options": [
                {"id": "460800", "label": "460800", "supported": True},
                {"id": "921600", "label": "921600", "supported": True}]},
            {"id": "ZigbeeMode", "title": "Zigbee Mode", "default": "default", "selected": "default", "options": [
                {"id": "default", "label": "Disabled", "supported": True},
                {"id": "custom", "label": "Custom", "supported": False}]}]}
        state, calls, speeds, restored = copy.deepcopy(default), [], [], []

        def flavour_state():
            current = copy.deepcopy(state)
            current["changed"] = sum(menu["selected"] != menu["default"] for menu in current["menus"])
            return current

        def pick(menu_id, option_id):
            calls.append((menu_id, option_id))
            next(menu for menu in state["menus"] if menu["id"] == menu_id)["selected"] = option_id

        def speed(value):
            speeds.append(value)
            state["menus"][1]["selected"] = value

        self.backend.flavour_state = flavour_state
        self.backend.set_flavour = pick
        self.backend.restore_flavour = lambda: (calls.append("restore"), state.update(copy.deepcopy(default)))
        self.backend.is_compile_or_upload_active = lambda: self.backend.is_busy
        self.buttons._upload_speed, self.buttons._flavour_restored = speed, lambda: restored.append(True)

        code, output = self.outcome(self.command("flavour"))
        self.assertEqual(code, 0, output)
        self.assertIn("Flavour of ESP32S3 Dev Module for this sketch (0 changed from the defaults):", output)
        self.assertIn("- PSRAM \u00b7 PSRAM: disabled (Disabled)", output)
        self.assertIn("options: disabled (Disabled), enabled (QSPI PSRAM), opi (OPI PSRAM)", output)
        self.assertIn("custom (Custom) [not in this build]", output)
        self.assertEqual((calls, self.notes), ([], []), "Reading changes nothing")

        # By ID or by the names it printed, any case; the upload speed goes through Controls.
        code, output = self.outcome(self.command("flavour", "psram=OPI PSRAM", "Upload Speed=921600"))
        self.assertEqual(code, 0, output)
        self.assertEqual((calls, speeds), ([("PSRAM", "opi")], ["921600"]))
        self.assertIn("Changed PSRAM: OPI PSRAM; Upload Speed: 921600. The next Compile uses it.", output)
        self.assertIn("- PSRAM \u00b7 PSRAM: opi (OPI PSRAM), default disabled", output)
        self.assertEqual([note["title"] for note in self.notes], ["The AI changed the Flavour"])

        # An unknown option, or one this build cannot make, changes nothing and lists the choices.
        for request in ("PSRAM=octal", "ZigbeeMode=custom", "Nonsense=1"):
            code, output = self.outcome(self.command("flavour", request, "UploadSpeed=460800"))
            self.assertEqual(code, 2, output)
            self.assertIn("MCU Flasher did not change the Flavour:", output)
        self.assertEqual((calls, speeds), ([("PSRAM", "opi")], ["921600"]))
        code, output = self.outcome(self.command("flavour", "PSRAM"))
        self.assertEqual(code, 2, output)
        self.assertIn("usage:", output)

        self.backend.is_busy = True
        code, output = self.outcome(self.command("flavour", "PSRAM=default"))
        self.assertEqual(code, 2, output)
        self.assertIn("cannot change while MCU Flasher compiles or uploads", output)
        self.backend.is_busy = False
        code, output = self.outcome(self.command("flavour", "PSRAM=default"))
        self.assertEqual((code, calls[-1]), (0, ("PSRAM", "disabled")), output)

        code, output = self.outcome(self.command("flavour", "default"))
        self.assertEqual(code, 0, output)
        self.assertEqual((calls[-1], restored), ("restore", [True]))
        self.assertIn("(0 changed from the defaults)", output)

        state["available"], state["reason"] = False, "MicroPython sketches have no board options."
        code, output = self.outcome(self.command("flavour"))
        self.assertEqual(code, 2, output)
        self.assertIn("MicroPython sketches have no board options.", output)

    def test_refusals_reach_the_ai_and_stale_requests_never_press(self):
        import time
        from main.core import ai_buttons
        self.folder.mkdir()
        ai_buttons.write_json(self.folder / ai_buttons.REQUEST,
                              {"id": "old", "button": "upload", "created": time.time() - 120})
        self.until(lambda: not (self.folder / ai_buttons.REQUEST).exists())
        QTest.qWait(200)
        self.assertEqual(self.presses, [], "A request its command gave up on is never pressed")

        process = self.command("upload")
        self.until(lambda: self.presses)
        self.presses.pop()[1]("Select a serial port to upload.")
        code, output = self.outcome(process)
        self.assertEqual(code, 2)
        self.assertIn("MCU Flasher did not press Upload: Select a serial port to upload.", output)

        cleaning = self.command("clean")
        self.until(lambda: self.presses)
        self.backend.is_busy = True
        self.presses.pop()[1]("")
        code, output = self.outcome(self.command("compile"))
        self.assertEqual(code, 2)
        self.assertIn("still running Clean from the AI. Wait for it: mcu-flasher wait", output)
        self.assertEqual(self.presses, [], "Never pressed meanwhile")
        self.backend.is_busy = False
        self.bus.operation_phase.emit({"phase": "idle", "is_busy": False, "op": "clean", "success": False})
        code, output = self.outcome(cleaning)
        self.assertEqual(code, 1)
        self.assertIn("Clean failed or was stopped", output)

    def test_the_ai_adds_the_web_bundle_and_reads_what_it_made(self):
        made = []

        def add_web_bundle():
            made.append(True)
            return ({"success": True, "created": ["index.html", "style.css", "app.js"],
                     "message": "Created data/index.html, data/style.css, data/app.js."} if len(made) == 1
                    else {"success": False, "error": "Modifying project files is not allowed while an action is in progress."})
        self.backend.add_web_bundle = add_web_bundle
        code, output = self.outcome(self.command("web-bundle"))
        self.assertEqual(code, 0, output)
        self.assertIn("Created data/index.html, data/style.css, data/app.js.", output)
        self.assertNotIn("watching it in the Build Console", output, "Nothing runs there: it is done at once")
        self.assertTrue(output.rstrip().endswith("Web Bundle succeeded."), output)
        self.assertEqual(self.presses, [], "No toolbar button is involved")
        self.assertEqual(self.notes, [{"title": "The AI pressed Web Bundle", "type": "info",
                                       "message": "Created data/index.html, data/style.css, data/app.js."}],
                         "The user sees who added it in a notification")
        self.assertFalse(any("AI pressed" in str(line) for line in self.lines), "Not in the Build Console")
        code, output = self.outcome(self.command("web-bundle"))
        self.assertEqual(code, 2, output)
        self.assertIn("MCU Flasher did not press Web Bundle: Modifying project files is not allowed", output)

    def test_the_ai_installs_the_library_the_user_asked_for(self):
        """`mcu-flasher library NAME` (December 19): the AI gets a library on the user's request."""
        from main.core import library_install
        asked = []

        def install(request):
            asked.append(request)
            return ({"success": True, "folder": "/libs/Adafruit_NeoPixel-1.12.3",
                     "message": "Installed Adafruit NeoPixel 1.12.3 in /libs/Adafruit_NeoPixel-1.12.3."}
                    if len(asked) == 1 else
                    {"success": False, "message": "No library is named exactly 'Neo'. Did you mean: Adafruit NeoPixel?"})
        with patch.object(library_install, "install_library", install):
            code, output = self.outcome(self.command("library", "Adafruit", "NeoPixel"))
            self.assertEqual(code, 0, output)
            self.assertEqual(asked, ["Adafruit NeoPixel"], "The words after library name it")
            self.assertIn("Installed Adafruit NeoPixel 1.12.3", output)
            self.assertTrue(output.rstrip().endswith("The library is installed."), output)
            self.assertNotIn("Build Console", output, "Nothing runs there")
            self.assertEqual(self.presses, [], "No toolbar button is involved")
            self.assertEqual([note["title"] for note in self.notes],
                             ["The AI is installing a library", "Library installed"])
            self.assertFalse(any("library" in str(line).lower() for line in self.lines), "Not in the Build Console")
            code, output = self.outcome(self.command("library", "Neo"))
            self.assertEqual(code, 1, output)
            self.assertIn("Did you mean: Adafruit NeoPixel?", output)
            self.assertTrue(output.rstrip().endswith("The library was not installed."), output)
            self.backend.is_busy = True
            code, output = self.outcome(self.command("library", "Servo"))
            self.assertEqual(code, 2, output)
            self.assertIn("MCU Flasher did not install the library: MCU Flasher is busy", output)
            self.assertEqual(len(asked), 2, "Never installed while an action runs")
        self.backend.is_busy = False
        code, output = self.outcome(self.command("library"))
        self.assertEqual(code, 2, "A library needs its name")
        self.assertIn("mcu-flasher library NAME[@VERSION]", output)

    def test_without_mcu_flasher_the_request_is_withdrawn(self):
        import contextlib
        import io
        from main.core import ai_buttons
        self.buttons._timer.stop()  # MCU Flasher is not looking.
        with patch.object(ai_buttons, "PICKUP_SECONDS", 0.3), contextlib.redirect_stdout(io.StringIO()) as out:
            code = ai_buttons.press(self.folder, "compile")
        self.assertEqual(code, 3)
        self.assertIn("did not answer", out.getvalue())
        self.assertFalse((self.folder / ai_buttons.REQUEST).exists(), "Withdrawn: it never fires later")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ai_buttons.wait(self.folder, None), 2, "Nothing to wait for")
        self.assertEqual(ai_buttons.sketch_folder(self.sketch / "src" / "h", {}), self.sketch)
        self.assertEqual(ai_buttons.sketch_folder(Path("/nonexistent/x"), {ai_buttons.SKETCH_VARIABLE: str(self.sketch)}),
                         self.sketch, "Else the sketch its terminal opened in")
        self.assertIsNone(ai_buttons.sketch_folder(Path("/nonexistent/x"), {}))

    def test_every_app_terminal_finds_the_command(self):
        from main.core import ai_buttons
        from main.core.constants import PROJECT_BUILD_CACHE_DIR
        from main.core.terminal_frames import terminal_environment
        self.assertEqual(ai_buttons.CACHE, PROJECT_BUILD_CACHE_DIR)
        environment = terminal_environment({"Path": "/usr/bin"}, sketch=self.sketch)
        self.assertEqual(environment["Path"].split(os.pathsep), [str(ROOT / "src/agent-bin"), "/usr/bin"],
                         "Windows spells it Path: no second PATH")
        self.assertEqual(environment["MCU_FLASHER_SKETCH"], str(self.sketch))
        self.assertTrue(os.access(ROOT / "src/agent-bin/mcu-flasher", os.X_OK))
        windows = (ROOT / "src/agent-bin/mcu-flasher.cmd").read_text(encoding="utf-8")
        for part in ("\\src\\_python\\python.exe", "\\main\\core\\ai_buttons.py", "-I -B -X utf8"):
            self.assertIn(part, windows)

    def test_app_terminals_never_activate_the_apps_python(self):
        from main.core.terminal_frames import terminal_environment
        environment = terminal_environment({"Path": "/usr/bin", "VIRTUAL_ENV": "/app/env", "Virtual_Env_Prompt": "env"})
        self.assertFalse({"VIRTUAL_ENV", "Virtual_Env_Prompt"} & set(environment),
                         "uv took the app's Python as the active environment, so Hermes's installer failed")


class HousekeepingGoesToNotifications(unittest.TestCase):
    """The Build Console holds what Compile, Upload, Clean and the other actions print.

    Housekeeping (sorting sketch files, saving project state, background services,
    the terminal, workspace closing) goes to Notifications instead.
    """
    MOVED = {
        "main/web_bridge.py": ("Organized ", "Could not organize .h, .hpp, .cpp, .c and .S files", "Background services could not start",
                               "Cached-build check could not start", "Project connection state",
                               "pending AI {noun} first"),
        "main/qt/terminal_panel.py": ("_on_control_failed",),
        "main/qt/ghost_sketch.py": ("Temporary sketch kept",),
        "main/qt/editor_panel.py": ("Editor recovery",),
        "main/qt/main_window.py": ("Cannot close while the operation is running", "Workspace not closed"),
        "src/modules/package_jobs.py": ("package-use marker",),
        "main/core/package_activity.py": ("Package progress could not be read",),
    }

    @staticmethod
    def console_calls(source: str) -> list[str]:
        import ast
        calls = []
        for node in ast.walk(ast.parse(source)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "emit"
                    and node.args and isinstance(node.args[0], ast.Constant)):
                calls.append((node.args[0].value, ast.unparse(node)))
        return calls

    def test_housekeeping_lines_are_notifications_not_build_output(self):
        for name, phrases in self.MOVED.items():
            source = (ROOT / name).read_text(encoding="utf-8")
            calls = self.console_calls(source)
            for phrase in phrases:
                if phrase == "_on_control_failed":
                    import ast
                    tree = ast.parse(source)
                    node = next(item for item in ast.walk(tree)
                                if isinstance(item, ast.FunctionDef) and item.name == phrase)
                    body = ast.unparse(node)
                    self.assertNotIn("console:log", body)
                    self.assertIn("notification", body)
                    continue
                with self.subTest(file=name, phrase=phrase):
                    console = [text for kind, text in calls if kind == "console:log" and phrase in text]
                    self.assertEqual(console, [], "Housekeeping must not print to the Build Console")
                    notices = [text for kind, text in calls if kind == "notification" and phrase in text]
                    self.assertTrue(notices, "It still reaches the person, as a notification")

    def test_opening_a_sketch_that_gets_organized_prints_nothing_to_the_console(self):
        source = (ROOT / "main/web_bridge.py").read_text(encoding="utf-8")
        start = source.index("from main.core.sketch_layout import organize")
        block = source[start:source.index("# Update config", start)]
        self.assertNotIn("console:log", block)
        self.assertIn('"title": "Sketch files organized"', block)

class LibrariesAreNamedNotLocated(unittest.TestCase):
    """Every line a person reads names a library by its name and version, never its folder."""

    FOLDER = "symlink://C:/Users/someone/Documents/_MCUFlasherByNaph_src/Libs/Adafruit_NeoPixel-1.16.0"

    def test_linked_libraries_read_as_name_and_version(self):
        from src.modules.library_names import hide_library_paths
        cases = {
            f"  Adding dependencies: {self.FOLDER}": "  Adding dependencies: Adafruit NeoPixel 1.16.0",
            f"Library Manager: Installing {self.FOLDER}": "Library Manager: Installing Adafruit NeoPixel 1.16.0",
            "Adding dependencies: symlink:///home/a/My Libs/DHT_sensor_library-1.4.6, "
            "symlink:///home/a/Libs/Adafruit_Unified_Sensor-1.1.14":
                "Adding dependencies: DHT sensor library 1.4.6, Adafruit Unified Sensor 1.1.14",
            "|-- Adafruit NeoPixel @ 1.16.0 (License: BSD, Path: /home/a/Libs/Adafruit_NeoPixel-1.16.0)":
                "|-- Adafruit NeoPixel @ 1.16.0 (License: BSD)",
            "src/main.cpp:3:10: fatal error: x.h: No such file or directory":
                "src/main.cpp:3:10: fatal error: x.h: No such file or directory",
        }
        for line, shown in cases.items():
            with self.subTest(line=line):
                self.assertEqual(hide_library_paths(line), shown)

    def test_the_library_declares_its_own_name(self):
        import tempfile
        from src.modules.library_names import library_label
        with tempfile.TemporaryDirectory() as parent:
            folder = Path(parent) / "neopixel-main"
            folder.mkdir()
            (folder / "library.properties").write_text("name=Adafruit NeoPixel\nversion=1.16.0\n", encoding="utf-8")
            self.assertEqual(library_label(f"symlink://{folder.as_posix()}"), "Adafruit NeoPixel 1.16.0")

    def test_the_console_and_notifications_never_show_a_library_folder(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from main.web_bridge import MCUWebBackendAPI
        bus = Mock()
        bridge = SimpleNamespace(_get_qt_signals=lambda: bus, _window=None)
        MCUWebBackendAPI.emit(bridge, "console:log", {"text": f"  Linking {self.FOLDER}", "tag": "info"})
        shown = bus.queue_log.call_args.args[1]["text"]
        self.assertEqual(shown, "  Linking Adafruit NeoPixel 1.16.0")
        self.assertNotIn("Users", shown)


if __name__ == "__main__":
    unittest.main(verbosity=2)
