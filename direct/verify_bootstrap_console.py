#!/usr/bin/env python3
"""Verify the windowless setup view with no window toolkit, console, installers or live writes."""
from __future__ import annotations

import argparse
import ast
import contextlib
import importlib.abc
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from typing import Any, Optional
import unittest
from unittest.mock import MagicMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")


class NoQt(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "PySide6" or fullname.startswith("PySide6."):
            raise ModuleNotFoundError("Qt deliberately unavailable in the cold fixture", name=fullname)


sys.meta_path.insert(0, NoQt())
from main.core.theme import Theme
from src.modules.bootstrap_console import ConsoleBootstrapView
from src.modules.bootstrap_dispatch import BootstrapDispatcher

REPORT_DIR = None
CONTEXT = SimpleNamespace(lite=False, palette={f"T_{name}": color for name, color in Theme.PALETTES["light"].items()})


def fixture(mode="default", has_qt=False, *, preimport_qt=False, stream=None):
    """Use the real BootstrapGUI API while excluding all bootstrap import side effects."""
    source = ROOT / "src/modules/bootstrap.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    names = {"_BootstrapRootProxy", "BootstrapGUI", "_prepare_bootstrap_qt_path",
             "_load_bootstrap_qt", "_bootstrap_qt_context"}
    nodes = [node for node in tree.body
             if isinstance(node, (ast.ClassDef, ast.FunctionDef)) and node.name in names]
    palette = {"T_" + key: value for key, value in Theme.PALETTES[mode].items()}
    namespace = dict(globals(), HAS_PYSIDE6_BOOTSTRAP=has_qt, _BOOTSTRAP_THEME_MODE=mode,
                     SCRIPT_DIR=ROOT, _BOOTSTRAP_QT_IMPORT_ERROR="",
                     _resolve_bootstrap_theme=lambda: (palette, mode),
                     _T_PALETTE=palette, BOOTSTRAP_CLOSE_DELAY_S=0,
                     load_bootstrap_config=Mock(return_value={"other": "kept"}),
                     save_bootstrap_config=Mock(return_value=True),
                     _record_bootstrap_log=Mock(), _record_bootstrap_exception=Mock())
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), namespace)
    if preimport_qt:
        # Production bootstrap prepares the env path and imports QtWidgets at
        # module scope before BootstrapGUI opens its warm view. Exercise that
        # second path check with Qt's embedded support aliases already loaded.
        assert has_qt
        namespace["_prepare_bootstrap_qt_path"]()
        from PySide6.QtWidgets import QApplication
    with contextlib.redirect_stdout(stream or io.StringIO()):
        return namespace["BootstrapGUI"](), namespace


class ColdViewChecks(unittest.TestCase):
    def own(self, mode="default"):
        self.stream = io.StringIO()
        gui, namespace = fixture(mode, stream=self.stream)
        self.addCleanup(gui._native_window._on_close)
        return gui, namespace

    def output(self):
        return self.stream.getvalue()

    def test_cold_view_reports_without_qt_or_a_live_config_write(self):
        for mode in Theme.PALETTES:
            gui, namespace = self.own(mode)
            view = gui._native_window
            self.assertIsInstance(view, ConsoleBootstrapView)
            self.assertIsNone(gui._app)
            self.assertIn("MCU Flasher setup", self.output())
            namespace["save_bootstrap_config"].assert_not_called()
            view._on_close()
        self.assertFalse(any(name.startswith("PySide6") for name in sys.modules))

    def test_view_module_loads_without_any_window_toolkit(self):
        probe = """
import importlib.abc, sys
class NoToolkit(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'PySide6', 'shiboken6', 'tkinter', '_tkinter'}:
            raise AssertionError('Toolkit imported by the plain-text view: ' + fullname)
sys.meta_path.insert(0, NoToolkit())
from src.modules import bootstrap_console
"""
        result = subprocess.run([sys.executable, "-B", "-c", probe], cwd=ROOT, capture_output=True,
                                text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_worker_is_queued_and_callbacks_run_on_creating_thread(self):
        gui, namespace = self.own()
        callback_threads = []

        def worker():
            gui.log_section("Cold dependency preparation")
            gui.set_status("Installing missing packages")
            gui.root.after(0, lambda: callback_threads.append(threading.get_ident()))
            gui.set_progress_percent(60)
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertNotIn("Cold dependency preparation", self.output())
        gui.pump()
        self.assertIn("Cold dependency preparation", self.output())
        self.assertIn("Installing missing packages", self.output())
        self.assertEqual(callback_threads, [threading.get_ident()])
        self.assertEqual(gui._native_window._progress, round(gui._overall_progress))
        namespace["_record_bootstrap_exception"].assert_not_called()

    def test_summary_hides_raw_package_lines_but_keeps_them_for_the_window(self):
        gui, _ = self.own()
        gui.log_section("Preparing Python dependencies")
        gui.log_status("pyserial: Downloading pyserial-3.5.whl.metadata (1.6 kB)")
        gui.log_ok("Downloaded pyserial successfully.")
        gui.pump()
        self.assertNotIn(".whl.metadata", self.output())
        self.assertIn("Downloaded pyserial successfully.", self.output())
        self.assertTrue(any(".whl.metadata" in text for text, _tag in gui._native_window.snapshot()),
                        "Raw details must still reach the Qt window")

    def test_interleaved_prefetch_output_reads_coherently_in_the_console(self):
        """Package phase lines from ~6 parallel workers form one coherent story."""
        import random
        from src.modules.bootstrap_output import PackageOutput

        gui, _ = self.own()

        def worker(index):
            writes = ["Downloading 0%"]
            writes += [f" {n}%" for n in range(10, 101, 10)]
            writes.append("\nUnpacking 0%")
            writes += [f" {n}%" for n in range(10, 101, 10)]
            writes.append("\nPackage files: Copying 100%\nPackage files: Verifying 100%\n")
            return writes

        pending = [worker(index) for index in range(6)]
        rng = random.Random(0)
        pieces = []
        while any(pending):
            choice = rng.choice([index for index, item in enumerate(pending) if item])
            pieces.append(pending[choice].pop(0))
        completed = "Tool Manager: framework-arduino-avr @ 3.0.0 has been installed!"
        stream = "".join(pieces) + "\n" + completed + "\n"
        events = []
        output = PackageOutput(lambda *event: events.append(event))
        for start in range(0, len(stream), 512):
            output.feed(stream[start:start + 512])
        output.finish(succeeded=True)
        for kind, text in events:
            if kind == "progress":
                gui.update_platformio_progress_block(text)
                gui.set_status(text.splitlines()[0].strip())
            elif kind == "clear":
                gui.clear_platformio_progress_block()
            elif kind == "status":
                gui.set_status(text)
            else:
                getattr(gui, "log_" + kind)(text)
        gui.pump()
        console = self.output()
        self.assertEqual(console.count(completed), 1)
        self.assertNotIn("interrupted", console)
        self.assertNotIn("ended", console)

    def test_repeated_status_prints_once_and_long_status_stays_readable(self):
        gui, _ = self.own()
        for _ in range(5):
            gui.set_status("Same status")
            gui.pump()
        self.assertEqual(self.output().count("Same status"), 1)
        long = "Installing Python dependencies (" + ", ".join(f"fixture-{i}" for i in range(60)) + ")..."
        gui.set_status(long)
        gui.pump()
        self.assertIn("60 packages", self.output())

    def test_queued_display_bound_and_control_retention(self):
        gui, namespace = self.own()
        view = gui._native_window
        signals = view.signals
        signals.MAX_EVENTS = 12
        signals.MAX_CHARS = 4000

        def worker():
            for number in range(60):
                signals.sig_log.emit("Queue row " + str(number) + "x" * 120, "normal")
            signals.sig_log.emit("Important failure", "fail")
            signals.sig_status.emit("Retained control")
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertLessEqual(len(signals._events), 12)
        self.assertLessEqual(signals._chars, 4000)
        gui.pump()
        self.assertIn("Important failure", self.output())
        self.assertIn("Retained control", self.output())
        self.assertTrue(any("full output remains" in text for text, _tag in view.snapshot()))
        namespace["_record_bootstrap_exception"].assert_not_called()

    def test_history_given_to_the_window_is_bounded(self):
        gui, _ = self.own()
        view = gui._native_window
        view.MAX_SHOWN_EVENTS, view.MAX_SHOWN_CHARS = 5, 10000
        for number in range(20):
            view._on_log(f"Row {number}", "normal")
        self.assertEqual([text for text, _tag in view.snapshot()], [f"Row {n}" for n in range(15, 20)])
        view.MAX_SHOWN_CHARS = 8
        view._on_log("Last row", "normal")
        self.assertEqual(view.snapshot(), [("Last row", "normal")])

    def test_unwritable_console_never_stops_setup(self):
        gui, namespace = self.own()
        view = gui._native_window
        view._stream = Mock(write=Mock(side_effect=OSError("Console closed")))
        gui.log_ok("Still running")
        gui.pump()
        self.assertIsNone(view._stream)
        self.assertEqual(view.snapshot()[-1][0].strip(), "Still running")
        namespace["_record_bootstrap_exception"].assert_not_called()

    def test_mainloop_worker_close_ends_the_view(self):
        gui, namespace = self.own()

        def worker():
            gui.root.after(0, lambda: gui.log_ok("Cold view ready"))
            gui.stop_spinner("Ready", True)
            gui.close_after_delay(.05)
        thread = threading.Thread(target=worker)
        thread.start()
        gui.mainloop_until_done()
        thread.join(2)
        self.assertTrue(gui._closed)
        self.assertTrue(gui._native_window.closed)
        self.assertTrue(gui._done_event.is_set())
        self.assertIn("Cold view ready", self.output())
        namespace["_record_bootstrap_exception"].assert_not_called()


class WindowsNoConsoleChecks(unittest.TestCase):
    """Until Qt is restored, Windows opens no console: only a small native holding window."""

    def test_windows_view_never_opens_a_console_and_keeps_events_for_the_window(self):
        holding = MagicMock()
        holding.return_value.start.return_value = True
        record = Mock()
        with patch("src.modules.bootstrap_holding_window.HoldingWindow", holding), \
                patch("src.modules.app_identity.claim_process") as claim, \
                patch.object(sys, "platform", "win32"):
            view = ConsoleBootstrapView(Mock(), record, dispatcher=BootstrapDispatcher(), context=CONTEXT)
            view._on_log("Retained for the window", "ok")
            view._on_status("Installing PySide6 for the setup window...")
            view._on_progress(40)
            view.retire()
        self.assertIsNone(view._stream)
        claim.assert_called_once_with()
        window = holding.return_value
        window.start.assert_called_once_with()
        window.set_status.assert_called_once()
        self.assertIn("PySide6", window.set_status.call_args.args[0])
        window.close.assert_called_once_with()
        self.assertIsNone(view._holding)
        self.assertEqual(view.snapshot(), [("Retained for the window", "ok")])
        self.assertTrue(view.closed)
        record.assert_not_called()

    def test_holding_window_failure_never_stops_setup(self):
        holding = MagicMock(side_effect=OSError("no desktop"))
        record = Mock()
        with patch("src.modules.bootstrap_holding_window.HoldingWindow", holding), \
                patch("src.modules.app_identity.claim_process"), patch.object(sys, "platform", "win32"):
            view = ConsoleBootstrapView(Mock(), record, dispatcher=BootstrapDispatcher(), context=CONTEXT)
            view._on_status("Still running")
            view.retire()
        self.assertIsNone(view._holding)
        self.assertTrue(view.closed)
        record.assert_called_once()

    def test_holding_window_wears_the_look_of_the_setup_window_that_follows(self):
        holding = MagicMock()
        for lite, name, picture in ((False, None, "mcu_icon.ico"), (True, "MCU Lite", "lite.ico")):
            with patch("src.modules.bootstrap_holding_window.HoldingWindow", holding), \
                    patch("src.modules.app_identity.claim_process"), patch.object(sys, "platform", "win32"):
                ConsoleBootstrapView(Mock(), Mock(), dispatcher=BootstrapDispatcher(),
                                     context=SimpleNamespace(lite=lite, palette=CONTEXT.palette)).retire()
            [palette], options = holding.call_args
            self.assertEqual((options.get("title"), options["icon"].name), (name, picture))
            self.assertTrue(options["icon"].is_file() and options["icon"].with_suffix(".png").is_file())
            self.assertEqual(palette["T_BG_MID"] == CONTEXT.palette["T_BG_MID"], not lite)

    def test_holding_window_names_its_step_for_the_taskbar_and_screen_readers(self):
        from src.modules.bootstrap_holding_window import HoldingWindow, _format_elapsed
        window = HoldingWindow(CONTEXT.palette)
        window.set_status("PySide6: Downloading")
        self.assertEqual(window.caption(), "MCU Flasher setup: PySide6: Downloading")
        window.set_progress(42.6)
        self.assertEqual(window.caption(), "MCU Flasher setup: PySide6: Downloading 42%")
        self.assertEqual((_format_elapsed(4), _format_elapsed(125)), ("0:04", "2:05"))
        with patch.object(sys, "platform", "linux"):
            self.assertFalse(window.start())

    def test_holding_window_shows_the_qt_download_as_one_bar(self):
        holding = MagicMock()
        holding.return_value.start.return_value = True
        bar = "▰" * 21 + "▱" * 29
        with patch("src.modules.bootstrap_holding_window.HoldingWindow", holding), \
                patch("src.modules.app_identity.claim_process"), patch.object(sys, "platform", "win32"):
            view = ConsoleBootstrapView(Mock(), Mock(), dispatcher=BootstrapDispatcher(), context=CONTEXT)
            view._on_update_block("pip", f"PySide6  ⬇ Downloading\n  {bar}   42%")
            view.retire()
        window = holding.return_value
        window.set_progress.assert_called_once_with(42)
        self.assertIn("PySide6", window.set_status.call_args.args[0])


class QtFirstChecks(unittest.TestCase):
    """Only Qt is restored windowless; installers, packages and repairs show in the window."""

    def test_only_qt_loaded_from_env_blocks_its_own_repair(self):
        # The worker paths themselves run in verify_package_jobs.py's Windows setup fixture.
        source = (ROOT / "src/modules/bootstrap.py").read_text(encoding="utf-8-sig")
        node = next(node for node in ast.parse(source).body
                    if isinstance(node, ast.FunctionDef) and node.name == "_bootstrap_holds_target_qt")
        root = Path(tempfile.mkdtemp(dir=ROOT / "temp"))
        self.addCleanup(shutil.rmtree, root, True)
        loaded = lambda path: {"PySide6": SimpleNamespace(__file__=str(path)), "json": json}
        scope = {"os": os, "Path": Path, "SCRIPT_DIR": root,
                 "sys": SimpleNamespace(platform="win32", modules=loaded(root / "env/Lib/site-packages/PySide6/__init__.py"))}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "<qt owner>", "exec"), scope)
        self.assertTrue(scope["_bootstrap_holds_target_qt"]())
        scope["sys"].modules = loaded(root / "src/_python/Lib/site-packages/PySide6/__init__.py")
        self.assertFalse(scope["_bootstrap_holds_target_qt"](), "pip may replace env while Bootstrap runs on src/_python")
        scope["sys"].modules = {}
        self.assertFalse(scope["_bootstrap_holds_target_qt"]())

    def test_workspace_without_qt_hands_repair_to_the_bootstrap_window(self):
        gui = ast.parse((ROOT / "main/mcu_flash_gui.py").read_text(encoding="utf-8-sig"))
        launches = [{item.value for item in ast.walk(node) if isinstance(item, ast.Constant)}
                    for node in ast.walk(gui) if isinstance(node, ast.Call) and ast.unparse(node.func) == "subprocess.Popen"]
        self.assertIn({"wscript.exe", "direct", "runThisOnWindows.vbs", "--repair"}, launches)
        self.assertTrue((ROOT / "direct/runThisOnWindows.vbs").is_file())
        source = (ROOT / "src/modules/bootstrap.py").read_text(encoding="utf-8-sig")
        explicit = next(node for node in ast.parse(source).body
                        if isinstance(node, ast.FunctionDef) and node.name == "_explicit_setup_requested")
        self.assertIn("--repair", {item.value for item in ast.walk(explicit) if isinstance(item, ast.Constant)})


def main():
    global REPORT_DIR
    parser = argparse.ArgumentParser()
    parser.add_argument("--report-dir", type=Path)
    args = parser.parse_args()
    REPORT_DIR = args.report_dir
    if REPORT_DIR:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite((loader.loadTestsFromTestCase(ColdViewChecks), loader.loadTestsFromTestCase(WindowsNoConsoleChecks), loader.loadTestsFromTestCase(QtFirstChecks)))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
