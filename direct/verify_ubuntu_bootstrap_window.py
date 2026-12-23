#!/usr/bin/env python3
"""Ubuntu Bootstrap window checks with the real Qt setup view, offscreen only.

Run with the private runtime: ``.venv-linux/bin/python -B direct/verify_ubuntu_bootstrap_window.py``.
``--render-dir temp/...`` saves what the window shows. No setup, update or
installer runs; the events come from fixtures, exactly as the launcher sends them.
"""
from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.pop("DISPLAY", None)
os.environ.pop("WAYLAND_DISPLAY", None)
os.environ["QT_QPA_PLATFORM"] = "offscreen"

RENDER_DIR: Path | None = None


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(["verify"])


def _settle(app, seconds=0.25):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def _events(*records) -> io.StringIO:
    return io.StringIO("".join(json.dumps({"event": name, "args": list(args)}) + "\n" for name, *args in records))


class WindowChecks(unittest.TestCase):
    def setUp(self):
        from direct.ubuntu import bootstrap_window
        self.module = bootstrap_window
        self.app = _app()
        self.replies = []
        self.window, self.state = bootstrap_window.build_window("Updating from GitHub", self.replies.append)
        self.window.show()
        self.window.bind_dispatcher()
        self.addCleanup(self._dispose)

    def _dispose(self):
        self.window._allow_close = True
        self.window.close()
        self.window.deleteLater()
        _settle(self.app, 0.05)

    def feed(self, *records, seconds=0.3, end=True):
        """Send records as the launcher does; ``end`` also closes its pipe afterwards."""
        if end:
            self.module.read_events(_events(*records), self.state, self.window)
        else:
            for line in _events(*records):
                self.module.forward_event(line, self.state, self.window)
        _settle(self.app, seconds)

    def render(self, name):
        if RENDER_DIR is not None:
            RENDER_DIR.mkdir(parents=True, exist_ok=True)
            self.window.grab().save(str(RENDER_DIR / f"{name}.png"))

    def test_launcher_events_appear_in_the_shared_setup_view(self):
        self.feed(("log", "  MCU Flasher — Setup & Verification", "section"),
                  ("log", "Updating MCU Flasher from GitHub", "section"),
                  ("log", "Reusing 905 unchanged files already installed.", "normal"),
                  ("status", "Downloading 15 changed files · 40% · 0:03 elapsed"),
                  ("progress", 40.0), ("cancellable", True))
        self.assertIn("Updating MCU Flasher from GitHub", self.window.summary_edit.toPlainText())
        # Only the setup's own banner is left out: the rename to "MCU Flasher" dropped every heading naming it.
        self.assertNotIn("Setup & Verification", self.window.summary_edit.toPlainText())
        self.assertIn("Reusing 905 unchanged files", self.window.log_edit.toPlainText())
        self.assertEqual(self.window.prog_bar.value(), 40)
        self.assertIn("Downloading 15 changed files", self.window.status_lbl.toolTip())
        self.assertEqual(self.window.sub_lbl.text(), "Updating from GitHub")
        # Updates are always on: the window has no Skip Updates box at all.
        self.assertFalse(hasattr(self.window, "skip_cb"))
        self.assertTrue(self.window.cancellable)
        self.render("update-in-progress")

    def test_setup_headings_keep_stage_events_with_unicode_or_ascii_output(self):
        from direct.ubuntu.bootstrap_view import BootstrapWindow, _show_line

        for rule in ("──", "--"):
            with self.subTest(rule=rule):
                stream = io.StringIO()
                bridge = BootstrapWindow(stream, pid=0)
                with patch.object(bridge, "alive", return_value=True):
                    _show_line(bridge, f"{rule} [3/8] Python packages {rule}\n".encode("utf-8"))
                records = [json.loads(line) for line in stream.getvalue().splitlines()]
                self.assertEqual(records, [
                    {"event": "log", "args": ["Python packages", "section"]},
                    {"event": "status", "args": ["Python packages…"]},
                    {"event": "progress", "args": [25.0]},
                ])
                self.feed(*((record["event"], *record["args"]) for record in records), end=False)
                self.assertIn("Python packages", self.window.summary_edit.toPlainText())
                self.assertEqual(self.window.prog_bar.value(), 25)
                self.assertEqual(self.window.status_lbl.toolTip(), "Python packages…")

    def test_the_native_window_is_never_recreated_after_it_appears(self):
        # Dropping a stay-on-top flag after show used to hide, destroy and recreate the
        # window a second in, which Linux desktops drew as a blinking black frame.
        from PySide6.QtCore import QEvent, QObject, Qt

        seen = []

        class Watch(QObject):
            def eventFilter(self, _obj, event):
                if event.type() in (QEvent.Type.WinIdChange, QEvent.Type.Hide):
                    seen.append(event.type())
                return False

        watch = Watch()
        self.window.installEventFilter(watch)
        self.feed(("log", "Python packages", "section"), ("progress", 30.0), seconds=1.5, end=False)
        self.window.removeEventFilter(watch)
        self.assertEqual(seen, [])
        self.assertTrue(self.window.isVisible())
        self.assertFalse(self.window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)

    def test_a_frameless_window_has_round_corners_and_a_way_out_after_a_failure(self):
        from PySide6.QtCore import Qt

        self.assertTrue(self.window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        image = self.window.grab().toImage()
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(image.rect().center()).alpha(), 255)
        self.window.reject()
        self.assertTrue(self.window.isVisible(), "Escape never hides a setup that is still running")
        self.feed(("finish", False, "Setup stopped"), end=False)
        self.assertEqual(self.window._micropython_later.text(), "Close")
        self.window._micropython_later.click()
        self.assertFalse(self.window.isVisible())

    def test_esp_idf_choice_and_cancel_live_inside_the_original_window(self):
        from src.modules.bootstrap_micropython import DESCRIPTION

        original = self.window.winId()
        top_levels = set(self.app.topLevelWidgets())
        self.window.resize(340, 300)
        self.feed(("progress", 85.0), ("micropython_offer", DESCRIPTION), end=False)
        self.assertEqual(self.replies, ["shown"])
        self.assertIs(self.window._micropython_install.window(), self.window)
        self.assertTrue(self.window._micropython_install.isVisible())
        self.assertTrue(self.window._micropython_later.isVisible())
        self.assertEqual(self.window._micropython_later.text(), "Not now")
        for button in (self.window._micropython_install, self.window._micropython_later):
            self.assertGreaterEqual(button.height(), button.sizeHint().height())
        label = self.window._micropython_description
        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        self.render("optional-esp-idf-original-window")

        self.window._micropython_install.click()
        self.assertEqual(self.replies, ["shown", "install"])
        self.assertEqual(self.window.pct_lbl.text(), "—")
        self.assertEqual(self.window._micropython_later.text(), "Cancel ESP-IDF setup")
        self.window.close()
        self.assertEqual(self.replies, ["shown", "install", "cancel"])
        self.assertTrue(self.window.isVisible())
        self.feed(("micropython_offer_done",), end=False)
        self.assertFalse(self.window._micropython_later.isVisible())
        self.assertEqual(self.window.prog_bar.value(), 85)
        self.assertEqual(self.window.winId(), original)
        self.assertEqual(set(self.app.topLevelWidgets()), top_levels)

    def test_esp_idf_setup_is_one_live_row_in_the_original_window(self):
        from src.modules import bootstrap_micropython as offer
        from src.modules.micropython_tools import SetupStatus

        self.window.resize(760, 620)
        self.feed(("progress", 85.0), ("micropython_offer", offer.DESCRIPTION, True), end=False)
        rows = [offer.progress_row(SetupStatus("Downloading", "ESP-IDF source", percent, percent / 10))
                for percent in (10, 40)]
        self.feed(("log", f"\n── {offer.TITLE} ──", "section"),
                  ("log", "    Cloning into 'esp-idf'...", "detail"),
                  *(("update_block", "pio", row) for row in rows), ("progress", 4.0), end=False)
        summary = self.window.summary_edit.toPlainText()
        details = self.window.log_edit.toPlainText()
        self.assertIn(offer.TITLE, summary)
        self.assertNotIn("Cloning into", summary)
        self.assertIn("Cloning into 'esp-idf'...", details)
        # One live row: the second update replaced the first instead of adding a line.
        self.assertEqual(details.count("Downloading — ESP-IDF source"), 1)
        self.assertIn(" 40%", details)
        self.assertNotIn(" 10%", details)
        card = self.window.package_rows[0]
        self.assertTrue(card.isVisible())
        self.assertEqual(self.window.pct_lbl.text(), "4%")
        self.render("esp-idf-one-live-row")
        self.feed(("clear_block",), ("log", "  MicroPython firmware tools are ready.", "ok"),
                  ("progress", 100.0), ("micropython_offer_done",), end=False)
        self.assertNotIn("Downloading — ESP-IDF source", self.window.log_edit.toPlainText())
        self.assertFalse(card.isVisible())
        self.assertEqual(self.window.prog_bar.value(), 100)

    def test_an_unknown_total_glides_the_windows_own_bars(self):
        overall = self.window.overall_row
        self.feed(("progress", 12.0), ("status", "Application update · Downloading the source archive"),
                  ("update_block", "pio", "Downloading the source archive · 27.00 MiB | 0.78 MiB/s · 0:34 elapsed\n"
                                          "  [░░░░░░░░░░░░░░░░░░░░░░░░░░░░]"),
                  ("progress", -1.0), end=False)
        card = self.window.package_rows[0]
        self.assertTrue(card.isVisible())
        self.assertNotIn("░", card.status_lbl.text(), "The card shows our bar, not a drawn one")
        self.assertIn("Downloading", card.status_lbl.text())
        for row in (overall, card):
            self.assertEqual(row.pct_lbl.text(), "—")
            self.assertIsNotNone(row.progress_bar._busy, "A running download with no size still moves")
        start = overall.progress_bar._busy.currentValue()
        _settle(self.app, 0.3)
        self.assertNotEqual(overall.progress_bar._busy.currentValue(), start)
        self.render("update-unknown-total")
        self.feed(("progress", 40.0), end=False)
        self.assertIsNone(overall.progress_bar._busy)
        self.assertEqual(overall.pct_lbl.text(), "40%")
        self.feed(("progress", -1.0), ("stop_spinner", "Update failed", False), end=False)
        self.assertIsNone(overall.progress_bar._busy, "Only a running operation glides")

    def test_each_board_firmware_gets_its_own_header_and_its_whole_log(self):
        self.window.resize(760, 620)
        detail = "MicroPython 1.29.0 · building with ESP-IDF v5.5.2"
        self.feed(("firmware", 0, 10, "ESP32 / WROOM", "ESP32_GENERIC", detail),
                  ("log", "    [1/2] Building C object esp32_first.c.obj", "detail"), end=False)
        self.assertIn("esp32_first", self.window.firmware_log.toPlainText())
        self.feed(("firmware", 1, 10, "ESP32-S2", "ESP32_GENERIC_S2", detail),
                  *(("log", f"    [{step}/900] Building C object s2.c.obj", "detail") for step in range(1, 901)),
                  end=False)
        log = self.window.firmware_log.toPlainText()
        # The next board starts clean, and nothing of a long build is dropped.
        self.assertNotIn("esp32_first", log)
        self.assertEqual(log.count("s2.c.obj"), 900)
        self.assertEqual((self.window.firmware_name.text(), self.window.firmware_tag.text(),
                          self.window.firmware_count.text()), ("ESP32-S2", "ESP32_GENERIC_S2", "2 of 10"))
        self.assertIs(self.window.log_stack.currentWidget(), self.window._firmware_page)
        self.render("micropython-firmware-board")
        self.feed(("clear_block",), end=False)
        self.assertIs(self.window.log_stack.currentWidget(), self.window.summary_edit)

    def test_close_defers_esp_idf_and_keeps_the_bootstrap_window(self):
        from src.modules.bootstrap_micropython import DESCRIPTION

        self.feed(("micropython_offer", DESCRIPTION), end=False)
        self.window.close()
        self.assertEqual(self.replies, ["shown", "later"])
        self.assertFalse(self.window._micropython_later.isVisible())
        self.assertTrue(self.window.isVisible())

    def test_explicit_esp_idf_request_starts_in_the_existing_window(self):
        from src.modules.bootstrap_micropython import DESCRIPTION

        native = self.window.winId()
        self.feed(("micropython_offer", DESCRIPTION, True), end=False)
        self.assertEqual(self.replies, ["shown", "install"])
        self.assertFalse(self.window._micropython_install.isVisible())
        self.assertEqual(self.window._micropython_later.text(), "Cancel ESP-IDF setup")
        self.assertEqual(self.window.winId(), native)

    def test_missing_board_firmware_builds_by_itself_and_can_be_cancelled(self):
        self.feed(("micropython_offer", "Build MicroPython firmware for ESP32-S3.", "firmware"), end=False)
        self.assertEqual(self.replies, ["shown", "install"])
        self.assertFalse(self.window._micropython_install.isVisible())
        self.assertEqual(self.window._micropython_later.text(), "Cancel firmware build")
        self.window._micropython_later.click()
        self.assertEqual(self.replies, ["shown", "install", "cancel"])
        self.assertEqual(self.window.status_lbl.toolTip(), "Stopping the firmware build…")

    def test_setup_cannot_be_closed_until_it_finishes(self):
        self.feed(("log", "Python packages", "section"), end=False)
        self.window.close()
        _settle(self.app)
        self.assertTrue(self.window.isVisible())
        self.assertIn("closes by itself", self.window.log_edit.toPlainText())

    def test_a_download_can_be_closed_which_skips_the_update(self):
        self.feed(("cancellable", True), end=False)
        self.assertTrue(self.window.isVisible())
        self.window.close()
        _settle(self.app)
        self.assertFalse(self.window.isVisible())

    def test_failure_stays_on_screen_and_success_closes_by_itself(self):
        self.feed(("log", "Ubuntu Bootstrap failed during Python dependencies: no network", "fail"),
                  ("finish", False, "Bootstrap failed. Correct the error above, then launch again."), seconds=1.2)
        self.assertTrue(self.window.isVisible())
        self.render("setup-failed")
        self.window.close()
        _settle(self.app)
        self.assertFalse(self.window.isVisible())

    def test_success_closes_the_window(self):
        self.feed(("finish", True, "MCU Flasher is open."),
                  seconds=(self.module.SUCCESS_CLOSE_DELAY_MS + 500) / 1000)
        self.assertFalse(self.window.isVisible())


class ProcessChecks(unittest.TestCase):
    def test_original_window_replies_to_the_launcher_on_the_optional_stage(self):
        from direct.ubuntu.bootstrap_view import BootstrapWindow
        from src.modules.bootstrap_micropython import DESCRIPTION

        program = """
from PySide6.QtCore import QTimer
from direct.ubuntu.bootstrap_window import main
from src.modules.bootstrap_qt import BootstrapDialog
show = BootstrapDialog.show_micropython_offer
def choose_later(window, description, reply, firmware=False):
    show(window, description, reply, firmware)
    QTimer.singleShot(0, window, window._micropython_later.click)
BootstrapDialog.show_micropython_offer = choose_later
raise SystemExit(main([]))
"""
        with subprocess.Popen([sys.executable, "-B", "-c", program], cwd=ROOT,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, env=dict(os.environ, QT_QPA_PLATFORM="offscreen")) as process:
            view = BootstrapWindow(process.stdin, process.pid, reply=process.stdout, process=process)
            try:
                view.status("Python packages verified")
                self.assertEqual(view.ask_micropython(DESCRIPTION), "later")
                self.assertTrue(view.alive())
                view.end_micropython_offer()
            finally:
                view.finish(True, "Opening MCU Flasher…")
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
            self.assertEqual(process.returncode, 0, process.stderr.read())

    def test_window_process_exits_after_success_and_at_end_of_input(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        for records in ((("log", "Preparing your workspace", "section"), ("finish", True, "Ready")),
                        (("log", "Launcher ended without finishing", "normal"),)):
            started = time.monotonic()
            result = subprocess.run([sys.executable, "-B", str(ROOT / "direct/ubuntu/bootstrap_window.py")],
                                    input=_events(*records).getvalue(), text=True, env=environment,
                                    capture_output=True, timeout=60, cwd=ROOT)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertLess(time.monotonic() - started, 30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--render-dir", type=Path)
    known, remaining = parser.parse_known_args()
    if known.render_dir is not None:
        RENDER_DIR = known.render_dir.resolve()
        if not RENDER_DIR.is_relative_to((ROOT / "temp").resolve()):
            raise SystemExit("--render-dir must be inside this checkout's temp/ folder")
    unittest.main(argv=[sys.argv[0], *remaining], verbosity=2)
