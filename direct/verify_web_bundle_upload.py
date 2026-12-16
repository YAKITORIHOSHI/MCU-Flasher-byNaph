#!/usr/bin/env python3
"""Upload writes a sketch's Web Bundle (data/) to the board's LittleFS: the image is built for the
partition scheme just compiled and joins the firmware's esptool write. No board, port or user data:
partition tables are made here, and the real mklittlefs runs only into a temporary folder."""
from __future__ import annotations

import hashlib
import inspect
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from main.core import web_bundle_image  # noqa: E402
from main.core.web_bundle_image import WebBundleError, filesystem_partition, prepare  # noqa: E402

ENTRY = struct.Struct("<HBBII16sI")


def table(*rows) -> bytes:
    """A partitions.bin: (type, subtype, offset, size, name) rows, the MD5 row, then erased bytes."""
    body = b"".join(ENTRY.pack(0x50AA, kind, subtype, offset, size, name.encode().ljust(16, b"\0"), 0)
                    for kind, subtype, offset, size, name in rows)
    body += b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(body).digest()
    return body + b"\xff" * (0xC00 - len(body))


DEFAULT = table((1, 0x02, 0x9000, 0x5000, "nvs"), (1, 0x00, 0xE000, 0x2000, "otadata"),
                (0, 0x10, 0x10000, 0x140000, "app0"), (0, 0x11, 0x150000, 0x140000, "app1"),
                (1, 0x82, 0x290000, 0x160000, "spiffs"), (1, 0x03, 0x3F0000, 0x10000, "coredump"))
NO_FILESYSTEM = table((1, 0x02, 0x9000, 0x5000, "nvs"), (0, 0x00, 0x10000, 0x3F0000, "app0"))


def real_core_dir() -> Path | None:
    """The PlatformIO core this computer's MCU Flasher uses, if Bootstrap installed tool-mklittlefs."""
    try:
        from main.core.toolchain import _refresh_platformio_core_environment
        from main.web_bridge import SCRIPT_DIR
        core, _ = _refresh_platformio_core_environment(SCRIPT_DIR)
    except Exception:
        return None
    return Path(core) if web_bundle_image.find_mklittlefs(core) else None


class PartitionTables(unittest.TestCase):
    def test_finds_the_filesystem_partition_of_the_scheme(self):
        self.assertEqual(filesystem_partition(DEFAULT), (0x290000, 0x160000, "spiffs"))
        littlefs = table((1, 0x02, 0x9000, 0x5000, "nvs"), (1, 0x83, 0x310000, 0xF0000, "littlefs"))
        self.assertEqual(filesystem_partition(littlefs), (0x310000, 0xF0000, "littlefs"))

    def test_a_scheme_without_one_has_none(self):
        self.assertIsNone(filesystem_partition(NO_FILESYSTEM))
        self.assertIsNone(filesystem_partition(b""))
        self.assertIsNone(filesystem_partition(b"\xff" * 64))


class Images(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="web-bundle-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = self.tmp / "Sketch" / "data"
        self.data.mkdir(parents=True)
        (self.data / "index.html").write_text("<h1>LED</h1>\n", encoding="utf-8")
        (self.data / "app.js").write_text("// app\n", encoding="utf-8")
        self.build = self.tmp / "build"
        self.build.mkdir()
        (self.build / "partitions.bin").write_bytes(DEFAULT)

    def test_no_filesystem_partition_says_so_plainly(self):
        (self.build / "partitions.bin").write_bytes(NO_FILESYSTEM)
        with self.assertRaisesRegex(WebBundleError, "no SPIFFS/LittleFS partition.*Controls"):
            prepare(self.data, self.build / "partitions.bin", None, self.build / "fs.bin")

    def test_missing_tool_and_empty_data_say_so(self):
        with self.assertRaisesRegex(WebBundleError, "tool-mklittlefs"):
            prepare(self.data, self.build / "partitions.bin", self.tmp / "no-core", self.build / "fs.bin")
        for path in self.data.iterdir():
            path.unlink()
        with self.assertRaisesRegex(WebBundleError, "no files"):
            prepare(self.data, self.build / "partitions.bin", None, self.build / "fs.bin")

    def test_real_mklittlefs_fills_the_whole_partition(self):
        core = real_core_dir()
        if core is None:
            self.skipTest("tool-mklittlefs is not installed on this computer")
        bundle = prepare(self.data, self.build / "partitions.bin", core, self.build / "fs.bin")
        self.assertEqual((bundle["offset"], bundle["size"], bundle["files"]), (0x290000, 0x160000, 2))
        image = Path(bundle["image"]).read_bytes()
        self.assertEqual(len(image), 0x160000, "The image covers the partition, so old files can't linger")
        self.assertIn(b"index.html", image)
        self.assertIn(b"<h1>LED</h1>", image)

    def test_data_too_big_for_the_partition_names_the_fix(self):
        core = real_core_dir()
        if core is None:
            self.skipTest("tool-mklittlefs is not installed on this computer")
        (self.data / "big.bin").write_bytes(os.urandom(64 * 1024))
        small = table((1, 0x82, 0x3F0000, 0x8000, "spiffs"))  # 32 KB
        (self.build / "partitions.bin").write_bytes(small)
        with self.assertRaisesRegex(WebBundleError, "does not fit|mklittlefs exited"):
            prepare(self.data, self.build / "partitions.bin", core, self.build / "fs.bin")


class UploadPaths(unittest.TestCase):
    """The upload paths that never wrote data/: the fast esptool write and Linux's PlatformIO upload."""

    def setUp(self):
        from main.web_bridge import MCUWebBackendAPI
        self.API = MCUWebBackendAPI
        self.tmp = Path(tempfile.mkdtemp(prefix="web-bundle-api-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "Sketch" / "data").mkdir(parents=True)
        (self.tmp / "Sketch" / "data" / "index.html").write_text("<p>hi</p>\n", encoding="utf-8")
        self.build = self.tmp / "build"
        self.build.mkdir()
        (self.build / "partitions.bin").write_bytes(DEFAULT)
        (self.build / "firmware.bin").write_bytes(b"\xe9" + b"\0" * 2047)

    def stub(self):
        api = mock.Mock()
        api.sketch_dir_path = self.tmp / "Sketch"
        api.events = []
        api.emit.side_effect = lambda name, payload: api.events.append((name, payload))
        for name in ("_web_bundle_dir", "_web_bundle_image", "_attach_web_bundle", "_web_bundle_written", "_data_summary",
                     "_new_upload_progress_state", "_select_upload_stage_for_address", "_littlefs_log", "_littlefs_row", "_littlefs_section", "_print_info_box",):
            member = inspect.getattr_static(self.API, name)
            setattr(api, name, member.__func__ if isinstance(member, staticmethod) else member.__get__(api))
        api._resolve_board_info.return_value = {"platform": "espressif32"}
        api.current_board = "ESP32S3 Dev Module"
        return api

    def fake_prepare(self, folder, partitions_bin, core_dir, image, **_options):
        offset, size, name = filesystem_partition(Path(partitions_bin).read_bytes())
        Path(image).write_bytes(b"\xff" * 16)
        return {"offset": offset, "size": size, "name": name, "image": str(image), "files": 1, "bytes": 10}

    def test_fast_write_carries_the_image_at_the_scheme_offset(self):
        api = self.stub()
        fast_bins = {"platform": "espressif32", "firmware": str(self.build / "firmware.bin"),
                     "partitions": str(self.build / "partitions.bin")}
        with mock.patch("main.core.web_bundle_image.prepare", side_effect=self.fake_prepare), \
             mock.patch("main.web_bridge._refresh_platformio_core_environment", return_value=(str(self.tmp), {})):
            api._attach_web_bundle(fast_bins, {"platform": "espressif32"})
        self.assertEqual(fast_bins["web_bundle"]["offset"], 0x290000)
        logs = " ".join(payload.get("text", "") for name, payload in api.events if name == "console:log")
        self.assertIn("LittleFS at : 0x290000", logs)
        self.assertIn("same write as the firmware", logs)
        # The progress row names the image as its own stage.
        state = api._new_upload_progress_state(fast_bins)
        self.assertEqual(state["stages"][-1]["label"], "LittleFS")
        api._select_upload_stage_for_address(state, "0x290000")
        self.assertEqual(state["stages"][state["active_index"]]["key"], "web_bundle")
        api._select_upload_stage_for_address(state, "0x10000")
        self.assertEqual(state["stages"][state["active_index"]]["key"], "firmware")

    def test_no_filesystem_partition_warns_and_keeps_the_firmware_upload(self):
        api = self.stub()
        (self.build / "partitions.bin").write_bytes(NO_FILESYSTEM)
        fast_bins = {"platform": "espressif32", "firmware": str(self.build / "firmware.bin")}
        with mock.patch("main.web_bridge._refresh_platformio_core_environment", return_value=(str(self.tmp), {})):
            api._attach_web_bundle(fast_bins, {"platform": "espressif32"})
        self.assertNotIn("web_bundle", fast_bins)
        errors = [payload["text"] for name, payload in api.events if name == "console:log" and payload.get("tag") == "error"]
        self.assertTrue(errors and "no SPIFFS/LittleFS partition" in errors[0], errors)
        self.assertTrue(any(name == "notification" for name, _payload in api.events))

    def test_without_data_nothing_changes(self):
        api = self.stub()
        shutil.rmtree(self.tmp / "Sketch" / "data")
        fast_bins = {"platform": "espressif32", "firmware": str(self.build / "firmware.bin")}
        api._attach_web_bundle(fast_bins, {"platform": "espressif32"})
        self.assertNotIn("web_bundle", fast_bins)
        self.assertEqual(api.events, [])
        self.assertEqual([s["key"] for s in api._new_upload_progress_state(fast_bins)["stages"]],
                         ["bootloader", "partitions", "boot_app0", "firmware"])

    def test_every_upload_path_reaches_the_web_bundle(self):
        source = (ROOT / "main" / "web_bridge.py").read_text(encoding="utf-8")
        fast = source[source.index("    def _soft_reset_esptool_write("):]
        fast = fast[:fast.index("launch_env = os.environ.copy()")]
        self.assertIn('bundle["image"]', fast, "The fast esptool write lists the image")
        native = source[source.index("    def _native_upload_worker("):]
        native = native[:native.index("PlatformIO reported a successful upload")]
        self.assertIn("self._send_web_bundle(", native, "Linux's PlatformIO upload writes data/ too")
        worker = source[source.index("    def _upload_worker("):]
        self.assertIn("self._attach_web_bundle(fast_bins, binfo)", worker)
        # data/ goes before the restart, which attaches the Serial Monitor to the port.
        for name, section in (("Linux", native), ("Windows fallback", worker)):
            sent = section.index("self._send_web_bundle(")
            self.assertLess(section.index("self._require_board_restart(", sent) - sent, 800, name)


class FakeEsptool:
    """A finished esptool run: its lines and exit code."""

    def __init__(self, code, lines=()):
        self.code, self.stdout = code, iter(lines)

    def poll(self):
        return self.code

    def wait(self):
        return self.code

    def terminate(self):
        pass


class SeparateWrite(unittest.TestCase):
    """The web-file write that runs on its own after a PlatformIO firmware upload."""

    def stub(self, runs):
        from main.web_bridge import MCUWebBackendAPI
        api = mock.Mock()
        api.events = []
        api.emit.side_effect = lambda name, payload: api.events.append((name, payload))
        for name in ("_write_web_bundle_image", "_run_web_bundle_esptool", "_wait_for_port",
                     "_web_bundle_retry_line", "_web_bundle_written", "_data_summary", "WEB_BUNDLE_TRIES", "_littlefs_log", "_littlefs_row", "_littlefs_section", "_print_info_box",
                     "_littlefs_bar", "_littlefs_progress", "_littlefs_failure", "_web_bundle_not_uploaded",
                     "_append_upload_progress"):
            member = inspect.getattr_static(MCUWebBackendAPI, name)
            if isinstance(member, staticmethod):
                member = member.__func__
            elif callable(member):
                member = member.__get__(api)
            setattr(api, name, member)
        api._esptool_target.return_value = ("esp32s3", None)
        api._get_esptool_cmd.return_value = ["esptool"]
        api._is_native_usb_port.return_value = True
        api._stop_requested = False
        api.serial_running = False
        api._serial_conn = None
        api.current_board = "ESP32S3 Dev Module"
        api.current_port = "/dev/ttyACM0"
        self.commands = []

        def popen(command, **_options):
            self.commands.append(command)
            return runs.pop(0)
        patches = (mock.patch("main.web_bridge.subprocess.Popen", side_effect=popen),
                   mock.patch("main.web_bridge.time.sleep"),
                   mock.patch("main.web_bridge.Path.exists", return_value=True))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return api

    bundle = {"offset": 0x670000, "size": 0x180000, "image": "/tmp/web_bundle_littlefs.bin"}

    def logs(self, api, tag=None):
        return [payload["text"] for name, payload in api.events
                if name == "console:log" and (tag is None or payload.get("tag") == tag)]

    def test_a_connect_that_fails_is_tried_again_by_itself(self):
        lost = ["ERROR: A fatal error occurred: No more data to read from the serial port."]
        api = self.stub([FakeEsptool(2, lost), FakeEsptool(0, ["Hash of data verified."])])
        self.assertTrue(api._write_web_bundle_image("/dev/ttyACM0", {}, self.bundle, reset_after=False))
        self.assertEqual(len(self.commands), 2)
        warnings = self.logs(api, "warning")
        self.assertTrue(warnings and "try 1 of 3" in warnings[0], warnings)
        # General wording: data/ may hold any files, not only web pages.
        self.assertIn("  data/ written to LittleFS at 0x670000.", self.logs(api, "littlefs"))
        # The failed try shows what esptool said; the upload itself is not reported as failed.
        self.assertEqual(self.logs(api, "error"), ["    " + lost[0]])
        # The app's own restart follows, so this write leaves the reset to it.
        command = self.commands[0]
        self.assertEqual(command[command.index("--after") + 1], "no-reset")
        self.assertEqual(command[command.index("--before") + 1], "usb-reset")

    def test_three_failures_report_once_with_the_fix(self):
        api = self.stub([FakeEsptool(2), FakeEsptool(2), FakeEsptool(2)])
        self.assertFalse(api._write_web_bundle_image("/dev/ttyACM0", {}, self.bundle))
        self.assertEqual(len(self.commands), 3)
        errors = self.logs(api, "error")
        self.assertEqual(len(errors), 1)
        self.assertIn("after 3 tries", errors[0])
        self.assertIn("Unplug and replug the board", errors[0])
        self.assertEqual(sum(1 for name, _p in api.events if name == "notification"), 1)
        command = self.commands[0]
        self.assertEqual(command[command.index("--after") + 1], "hard-reset")

    def test_stop_ends_the_retries(self):
        api = self.stub([FakeEsptool(2)])
        api._stop_requested = True
        self.assertFalse(api._write_web_bundle_image("/dev/ttyACM0", {}, self.bundle))
        self.assertEqual(self.commands, [])

    def test_an_open_serial_monitor_lets_go_of_the_port_and_comes_back(self):
        api = self.stub([FakeEsptool(0)])
        api.serial_running = True
        api._serial_conn = object()
        self.assertTrue(api._write_web_bundle_image("/dev/ttyACM0", {}, self.bundle))
        api._stop_serial_monitor.assert_called_once_with()
        api._start_serial_monitor.assert_called_once_with()


    def test_the_console_shows_its_own_rows_in_the_littlefs_color(self):
        esptool = ["esptool v5.6.0", "Serial port /dev/ttyACM0:", "Connecting.........",
                   "Connected to ESP32-S3 on /dev/ttyACM0:", "Chip type:          ESP32-S3 (QFN56) (revision v0.2)",
                   "Uploading stub flasher...", "Running stub flasher...", "Stub flasher running.",
                   "Changing baud rate to 460800...", "Changed.", "Configuring flash size...",
                   "Flash will be erased from 0x00670000 to 0x007effff...", "Compressed 1572864 bytes to 9081...",
                   "Writing at 0x00670000 ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━  50.0% 4.44kB/8.87kB [0s]",
                   "Writing at 0x007f0000 ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 100.0% 8.87kB/8.87kB [0s]",
                   "Wrote 1572864 bytes (9081 compressed) at 0x00670000 in 3.2 seconds (3930.2 kbit/s).",
                   "Verifying written data...", "Hash of data verified.", "Hard resetting via RTS pin..."]
        api = self.stub([FakeEsptool(0, esptool)])
        api._op_session_id = 7
        self.assertTrue(api._write_web_bundle_image("/dev/ttyACM0", {}, self.bundle, reset_after=False))
        shown = [(payload.get("tag"), payload["text"]) for name, payload in api.events if name == "console:log"]
        everything = "\n".join(text for _tag, text in shown)
        for raw in ("esptool v5", "stub flasher", "Changing baud", "Hard resetting", "Compressed 1572864"):
            self.assertNotIn(raw, everything, "esptool's own lines stay hidden when the write works")
        self.assertEqual({tag for tag, text in shown if text.strip()}, {"littlefs", "littlefs_header"})
        rows = [payload for name, payload in api.events if name == "console:log" and "Flashing LittleFS" in payload["text"]]
        self.assertEqual({row["progress_key"] for row in rows}, {"7:littlefs-flash"}, "one row, updated in place")
        self.assertIn("100.0% | 1536KB/1536KB | verified", rows[-1]["text"])
        self.assertTrue(any("50.0%" in row["text"] for row in rows))
        self.assertIn("  Connected to the bootloader", everything)
        self.assertIn("║ Result     : Written and verified", everything)
        self.assertIn("Written    : 1,572,864 bytes at 0x670000", everything)

    def test_the_littlefs_color_is_its_own(self):
        from main.core.log_colors import themed_log_colors
        for theme in ("default", "light"):
            try:
                colors = themed_log_colors(theme)
            except Exception:
                continue
            self.assertNotIn(colors["littlefs"], {colors["success"], colors["info"], colors["purple_header"],
                                                  colors["normal"], colors["dim"]}, theme)


if __name__ == "__main__":
    unittest.main(verbosity=1)
