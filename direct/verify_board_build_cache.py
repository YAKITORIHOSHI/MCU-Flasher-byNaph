#!/usr/bin/env python3
"""Verify retained exact-board builds using disposable, hardware-free fixtures.

The real compile worker stages fixture sources and launches a mocked compiler
that writes small images only into its captured working directory. Persistence,
package checks, GUI services and hardware access stay isolated from live state.
"""
from __future__ import annotations

import io
import json
import os
import platform
import stat
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

from main import web_bridge

# Windows asks `ver` the first time this runs, through the subprocess.run the compile
# fixture replaces. Asking now keeps that out of the fixture, which expects only compilers.
platform.uname()
from main.core import compiled_cache

API = web_bridge.MCUWebBackendAPI
AVR = "Fixture Uno"
ESP = "Fixture ESP32"
BOARDS = {
    AVR: {"platform": "atmelavr", "board": "uno", "framework": "arduino",
          "frameworks": ["arduino"], "pio_resolved": True, "backend": "platformio"},
    ESP: {"platform": "espressif32", "board": "esp32dev", "framework": "arduino",
          "frameworks": ["arduino", "espidf"], "pio_resolved": True, "backend": "platformio"},
}


class FixtureCompiler:
    """Finite output and an exit code, with no child process or serial port."""

    def __init__(self, returncode: int):
        self.returncode = returncode
        self.stdout = io.StringIO("RAM: [====] 12.0%\nFlash: [====] 23.0%\n"
                                 + ("[SUCCESS]\n" if returncode == 0 else "error: fixture failure\n"))

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -1


class BoardBuildCacheChecks(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        audit = ROOT / "temp" / "audit" / "board-build-cache"
        audit.mkdir(parents=True, exist_ok=True)
        self.sandbox = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=audit)))
        self.project = self.sandbox / "project"
        self.project.mkdir()
        self.source = self.project / "probe.cpp"
        self.source.write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
        self.cache = self.sandbox / "cache"
        self.cache.mkdir()
        self.core = self.sandbox / "core"
        self.core.mkdir()
        boot_app0 = self.core / "packages/framework-arduinoespressif32/tools/partitions/boot_app0.bin"
        boot_app0.parent.mkdir(parents=True)
        boot_app0.write_bytes(b"fixture boot_app0" * 128)
        self.stack.enter_context(patch.object(API, "_locate_esp32_boot_app0", return_value=boot_app0))
        self.library = self.sandbox / "libraries"
        self.calls = []
        self.returncode = 0
        self.compiler_effect = None
        self.stack.enter_context(patch.object(web_bridge, "SUPPORTED_BOARDS", BOARDS))
        self.stack.enter_context(patch.object(web_bridge, "load_gui_config", return_value={}))
        self.stack.enter_context(patch.object(web_bridge, "get_project_remembered_board", return_value=""))
        self.remember = self.stack.enter_context(patch.object(web_bridge, "set_project_remembered_board"))
        self.stack.enter_context(patch.object(web_bridge, "_refresh_platformio_core_environment",
                                             return_value=(self.core, {})))
        self.stack.enter_context(patch.object(web_bridge, "find_pio_executable", return_value=["fixture-pio"]))
        self.stack.enter_context(patch.object(web_bridge, "board_toolchain_ready", return_value=True))
        self.stack.enter_context(patch.object(web_bridge, "ensure_scons_ready", return_value=True))
        self.stack.enter_context(patch.object(web_bridge, "is_unc_or_network_path", return_value=False))
        self.stack.enter_context(patch.object(web_bridge, "hide_generated_directory"))
        self.stack.enter_context(patch.object(web_bridge, "_analyze_gpio_compatibility", return_value={"excluded": set()}))
        self.stack.enter_context(patch.object(web_bridge, "detect_board_compatibility", return_value=([], {})))
        self.stack.enter_context(patch.object(web_bridge, "classify_platformio_failure", return_value="code"))
        self.stack.enter_context(patch.object(web_bridge, "_iter_process_output",
                                             side_effect=lambda process, *_args, **_options: iter(process.stdout)))
        self.original_popen = web_bridge.subprocess.Popen
        self.stack.enter_context(patch.object(web_bridge.subprocess, "Popen", side_effect=self.compile_fixture))
        self.stack.enter_context(patch.object(web_bridge._HOST_RUNTIME, "compiler_working_directory",
                                             side_effect=lambda workspace: workspace, create=True))
        # An accidental hardware call should fail the verifier immediately.
        self.stack.enter_context(patch.object(web_bridge.serial, "Serial",
                                             side_effect=AssertionError("Fixture opened a serial port")))
        self.api = self.new_api()

    def new_api(self):
        api = API.__new__(API)
        api.sketch_dir_path = self.project
        api.current_board, api.current_port = AVR, ""
        api.current_baud, api.upload_speed = 115200, "460800"
        api._board_frameworks = {}
        api.modified_files = {}
        api._fixture_libraries = self.library
        api._fixture_direct_library = False
        api._build_metadata_by_board = {}
        api._last_source_hash = api._last_compiled_board = ""
        api._active_process = None
        api._stop_requested = False
        api.is_busy = False
        api.active_operation = api._current_op_phase = None
        api.emit = Mock()
        api._effective_cache_root = lambda *_args: self.cache
        api._validate_entry_points = Mock(return_value=(True, "probe.cpp"))
        api._get_jobs = Mock(return_value=2)
        api._generate_platformio_ini = lambda workspace: self.generate_ini(api, workspace)
        api._refresh_compatible_devices = Mock()
        api._print_info_box = Mock()
        api.update_skip_compile_availability = Mock()
        api._unmap_unc_after_build = Mock()
        return api

    @staticmethod
    def generate_ini(api, workspace):
        workspace = Path(workspace)
        workspace.mkdir(parents=True, exist_ok=True)
        info = api._resolve_board_info()
        libraries = ""
        if api._fixture_libraries.is_dir():
            libraries = (f"lib_deps =\n    symlink://{api._fixture_libraries.as_posix()}\n"
                         if api._fixture_direct_library else
                         f"lib_extra_dirs = {api._fixture_libraries.as_posix()}\n")
        (workspace / "platformio.ini").write_text(
            "[platformio]\ndefault_envs = mcu_env\n[env:mcu_env]\n"
            f"platform = {info['platform']}\nboard = {info['board']}\n"
            f"framework = {info['framework']}\nmonitor_speed = 115200\nupload_speed = 460800\n{libraries}",
            encoding="utf-8")

    def compile_fixture(self, command, **options):
        workspace = Path(options["cwd"])
        self.assertTrue(workspace.resolve().is_relative_to(self.sandbox.resolve()), "Compiler escaped its fixture")
        info = self.api._resolve_board_info()
        build = workspace / ".pio" / "build" / "mcu_env"
        build.mkdir(parents=True, exist_ok=True)
        image = "firmware.hex" if info["platform"] == "atmelavr" else "firmware.bin"
        (build / image).write_bytes((self.api.current_board.encode() + b"\n") * 256)
        if info["platform"] == "espressif32":
            (build / "bootloader.bin").write_bytes(b"boot fixture" * 128)
            (build / "partitions.bin").write_bytes(b"partition fixture" * 128)
        self.calls.append((workspace, list(command), dict(options)))
        if self.compiler_effect is not None:
            self.compiler_effect()
        return FixtureCompiler(self.returncode)

    def compile_board(self, board):
        self.api.current_board = board
        self.api._stop_requested = False
        self.assertTrue(self.api._compile_worker(False), self.logs())
        return self.api._board_build_dir(board)

    def logs(self):
        return "\n".join(str(call.args[1].get("text", "")) for call in self.api.emit.call_args_list
                         if call.args[0] == "console:log")

    @unittest.skipUnless(sys.platform == "win32", "Windows launch path")
    def test_short_compiler_cwd_keeps_receipts_and_firmware_in_canonical_board_workspace(self):
        from main.platforms import windows
        self.api.current_board = ESP
        workspace = self.api._board_workspace_dir(ESP)
        workspace.mkdir(parents=True, exist_ok=True)
        alias = self.sandbox / "compiler-alias"
        # Build a real fixture junction before installing the mocked compiler.
        with patch.object(windows.subprocess, "Popen", self.original_popen):
            self.assertTrue(windows._ensure_junction(alias, workspace))
        self.addCleanup(os.rmdir, alias)
        with patch.object(web_bridge._HOST_RUNTIME, "compiler_working_directory", return_value=alias):
            self.compile_board(ESP)
        self.assertEqual(self.calls[-1][0], alias)
        self.assertTrue((workspace / "build-receipt.json").is_file())
        self.assertTrue((workspace / ".pio/build/mcu_env/firmware.bin").is_file())
        self.assertTrue(self.api.check_can_skip_compile())
        self.assertEqual(self.api._find_cached_firmware_binary(), workspace / ".pio/build/mcu_env/firmware.bin")

    def test_switching_a_to_b_and_back_retains_both_real_worker_outputs(self):
        a = self.compile_board(AVR)
        a_bytes = (a / "firmware.hex").read_bytes()
        b = self.compile_board(ESP)
        self.assertNotEqual(a, b)
        self.assertEqual(self.calls[0][0], self.api._board_workspace_dir(AVR))
        self.assertEqual(self.calls[1][0], self.api._board_workspace_dir(ESP))
        self.assertEqual(a, self.calls[0][0] / ".pio/build/mcu_env")
        self.assertEqual(b, self.calls[1][0] / ".pio/build/mcu_env")
        self.assertEqual((a / "firmware.hex").read_bytes(), a_bytes)
        self.assertTrue((b / "firmware.bin").is_file())
        self.api.current_board = AVR
        self.assertTrue(self.api.check_can_skip_compile())
        self.assertEqual(self.api._find_cached_firmware_binary(), a / "firmware.hex")
        self.api.current_board = ESP
        self.assertTrue(self.api.check_can_skip_compile_for_upload())
        self.assertEqual(self.api._find_cached_firmware_binary(), b / "firmware.bin")
        self.assertFalse((self.cache / ".pio/build/mcu_env").exists())

    def test_restart_loads_requested_board_even_when_another_was_last(self):
        self.compile_board(AVR)
        self.compile_board(ESP)
        fresh = self.new_api()
        fresh.current_board = AVR
        self.assertTrue(fresh._load_compile_cache(AVR))
        self.assertEqual(fresh._last_compiled_board, AVR)
        self.assertTrue(fresh.check_can_skip_compile())
        self.assertTrue(fresh._find_cached_firmware_binary().is_relative_to(fresh._board_workspace_dir(AVR)))
        data = json.loads((self.cache / ".mcu_gui_cache.json").read_text(encoding="utf-8"))
        self.assertNotIn(AVR, data.get("boards", {}))
        self.assertNotIn(ESP, data.get("boards", {}))

    def test_framework_changes_use_another_workspace_and_can_return(self):
        self.compile_board(ESP)
        arduino_dir = self.api._board_workspace_dir()
        self.api._board_frameworks[ESP] = "espidf"
        self.assertNotEqual(self.api._board_workspace_dir(), arduino_dir)
        self.assertFalse(self.api.check_can_skip_compile())
        self.compile_board(ESP)
        self.api._board_frameworks[ESP] = "arduino"
        self.assertTrue(self.api.check_can_skip_compile())
        self.assertEqual(self.api._board_workspace_dir(), arduino_dir)

    def test_windows_and_ubuntu_workspaces_cannot_share_receipts(self):
        with patch.object(compiled_cache, "host_namespace", return_value="windows-x86_64"):
            self.compile_board(AVR)
            windows = self.api._board_workspace_dir()
        with patch.object(compiled_cache, "host_namespace", return_value="ubuntu-x86_64"):
            ubuntu = self.api._board_workspace_dir()
            self.assertNotEqual(windows, ubuntu)
            self.assertFalse(self.api.check_can_skip_compile())
            self.compile_board(AVR)
        with patch.object(compiled_cache, "host_namespace", return_value="windows-x86_64"):
            self.assertTrue(self.api.check_can_skip_compile())

    def test_source_same_size_and_timestamp_change_rejects_older_firmware(self):
        self.compile_board(AVR)
        old = self.source.stat()
        original = self.source.read_bytes()
        self.source.write_bytes(original.replace(b"setup", b"setUp"))
        os.utime(self.source, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertFalse(self.api.check_can_skip_compile())
        self.assertIn("changed", self.api._needs_recompile()[1].lower())

    def test_unsaved_editor_changes_reject_reuse(self):
        self.compile_board(AVR)
        self.api.modified_files = {str(self.source): True}
        self.assertFalse(self.api.check_can_skip_compile())

    def prepare_library(self):
        self.library.mkdir()
        header = self.library / "Library.h"
        header.write_bytes(b"#define FIXTURE_VALUE 1\n")
        return header

    def test_library_same_size_and_timestamp_edit_rejects_older_firmware(self):
        header = self.prepare_library()
        build = self.compile_board(AVR)
        stale_object = build / "old-library.o"
        stale_object.write_bytes(b"previous library object")
        self.assertTrue(self.api.check_can_skip_compile())
        old = header.stat()
        header.write_bytes(header.read_bytes().replace(b"1", b"2"))
        os.utime(header, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertFalse(self.api.check_can_skip_compile())
        self.assertIn("library", self.api._needs_recompile()[1].lower())
        self.compile_board(AVR)
        self.assertFalse(stale_object.exists())
        self.assertTrue(self.api.check_can_skip_compile())

    def test_failed_source_build_preserves_objects_with_unchanged_libraries(self):
        self.prepare_library()
        build = self.compile_board(AVR)
        previous_object = build / "library.o"
        previous_object.write_bytes(b"unchanged library object")
        self.returncode = 1
        self.assertFalse(self.api._compile_worker(False))
        self.assertTrue(previous_object.exists())
        self.returncode = 0
        self.compile_board(AVR)
        self.assertTrue(previous_object.exists())
        self.assertTrue(self.api.check_can_skip_compile())

    def test_comment_and_condition_edits_preserve_incremental_library_objects(self):
        self.prepare_library()
        build = self.compile_board(AVR)
        library_object = build / "library.o"
        library_object.write_bytes(b"retained compiler object")
        for content in ("// edited comment\nvoid setup() {}\nvoid loop() {}\n",
                        "void setup() { if (true) {} }\nvoid loop() {}\n"):
            self.source.write_text(content, encoding="utf-8")
            self.assertFalse(self.api.check_can_skip_compile())
            self.compile_board(AVR)
            self.assertEqual(library_object.read_bytes(), b"retained compiler object")
            self.assertEqual((self.api._board_workspace_dir() / "src" / self.source.name).read_bytes(),
                             self.source.read_bytes())
            self.assertTrue(self.api.check_can_skip_compile())

    def test_esp_skip_check_scans_library_bytes_once(self):
        self.prepare_library()
        self.compile_board(ESP)
        with patch.object(compiled_cache, "input_signature", wraps=compiled_cache.input_signature) as scan:
            self.assertTrue(self.api.check_can_skip_compile_for_upload())
        self.assertEqual(scan.call_count, 1, "Binary lookup repeated the complete library scan")

    def test_generated_ino_change_escapes_coarse_clock_without_rewriting_equal_code(self):
        destination = self.sandbox / "fixture.ino.cpp"
        self.api._stage_generated_source_text(destination, "old code\n")
        original = destination.stat()
        write = web_bridge.write_generated_text
        def coarse_write(path, content):
            write(path, content)
            os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        with patch.object(web_bridge, "write_generated_text", side_effect=coarse_write) as changed:
            self.assertTrue(self.api._stage_generated_source_text(destination, "new code\n"))
        self.assertEqual(changed.call_count, 1)
        self.assertGreaterEqual(destination.stat().st_mtime_ns, original.st_mtime_ns + 2_000_000_000)
        self.assertEqual(destination.read_bytes(), b"new code\n")
        with patch.object(web_bridge, "write_generated_text") as unchanged:
            self.assertFalse(self.api._stage_generated_source_text(destination, "new code\n"))
        unchanged.assert_not_called()

    def test_reset_metadata_does_not_scan_the_current_sketch_build(self):
        self.compile_board(ESP)
        reset_image = self.sandbox / "reset/.pio/build/mcu_flash/firmware.bin"
        with patch.object(compiled_cache, "input_signature", wraps=compiled_cache.input_signature) as scan:
            self.assertEqual(self.api._cached_build_metadata({"firmware": reset_image}), {})
        scan.assert_not_called()

    def test_failed_library_object_cleanup_never_records_new_input_signature(self):
        header = self.prepare_library()
        build = self.compile_board(AVR)
        workspace = self.api._board_workspace_dir()
        previous_inputs = compiled_cache.read_input_signature(workspace)
        stale_object = build / "old-library.o"
        stale_object.write_bytes(b"previous object")
        header.write_bytes(b"#define FIXTURE_VALUE 2\n")
        calls = len(self.calls)
        with patch.object(web_bridge, "robust_rmtree", return_value=False):
            self.assertFalse(self.api._compile_worker(False))
        self.assertEqual(len(self.calls), calls)
        self.assertEqual(compiled_cache.read_input_signature(workspace), previous_inputs)
        self.assertFalse(self.api.check_can_skip_compile())
        self.compile_board(AVR)
        self.assertFalse(stale_object.exists())

    def test_library_change_during_build_cannot_certify_output(self):
        header = self.prepare_library()
        self.compiler_effect = lambda: header.write_bytes(b"#define FIXTURE_VALUE 2\n")
        self.assertFalse(self.api._compile_worker(False))
        self.assertFalse(self.api.check_can_skip_compile())
        self.assertIsNone(compiled_cache.read_receipt(self.api._board_workspace_dir()))

    def test_direct_header_only_library_inventory_is_bound(self):
        header = self.prepare_library()
        self.api._fixture_direct_library = True
        self.compile_board(AVR)
        added = self.library / "Added.h"
        added.write_bytes(b"// new header\n")
        self.assertFalse(self.api.check_can_skip_compile())
        added.unlink()
        self.assertTrue(self.api.check_can_skip_compile())
        header.unlink()
        self.assertFalse(self.api.check_can_skip_compile())

    def test_custom_library_script_and_asset_bytes_are_bound(self):
        self.prepare_library()
        extras = self.library / "extras"
        extras.mkdir()
        asset = extras / "build-data.csv"
        asset.write_bytes(b"value,1\n")
        script = extras / "prepare.py"
        script.write_bytes(b"VALUE = 1\n")
        self.compile_board(AVR)
        script.write_bytes(b"VALUE = 2\n")
        self.assertFalse(self.api.check_can_skip_compile())
        script.write_bytes(b"VALUE = 1\n")
        self.assertTrue(self.api.check_can_skip_compile())
        asset.write_bytes(b"value,2\n")
        self.assertFalse(self.api.check_can_skip_compile())

    def test_special_library_file_is_rejected_before_reading(self):
        self.prepare_library()
        special = self.library / "device-input"
        special.write_bytes(b"fixture")
        self.api._generate_platformio_ini(self.api._board_workspace_dir())
        original_stat = Path.stat

        def fixture_stat(path, *args, **kwargs):
            if path == special:
                return os.stat_result((stat.S_IFIFO, 0, 0, 0, 0, 0, 0, 0, 0, 0))
            return original_stat(path, *args, **kwargs)

        with patch.object(Path, "stat", new=fixture_stat):
            with self.assertRaisesRegex(RuntimeError, "regular file"):
                compiled_cache.input_signature(self.api._board_workspace_dir())

    def test_same_size_and_timestamp_firmware_tamper_rejects_reuse(self):
        build = self.compile_board(AVR)
        firmware = build / "firmware.hex"
        old = firmware.stat()
        firmware.write_bytes(b"x" * old.st_size)
        os.utime(firmware, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertFalse(self.api.check_can_skip_compile())
        self.assertIsNone(self.api._find_cached_firmware_binary())

    def test_missing_firmware_or_esp_partition_rejects_reuse(self):
        build = self.compile_board(ESP)
        (build / "partitions.bin").unlink()
        self.assertFalse(self.api.check_can_skip_compile())
        self.compile_board(AVR)
        (self.api._board_build_dir() / "firmware.hex").unlink()
        self.assertFalse(self.api.check_can_skip_compile())

    def test_failed_rebuild_never_reuses_its_previous_success(self):
        a = self.compile_board(AVR)
        self.compile_board(ESP)
        b_bytes = (self.api._board_build_dir() / "firmware.bin").read_bytes()
        self.api.current_board = AVR
        self.returncode = 1
        self.assertFalse(self.api._compile_worker(False))
        self.assertFalse(self.api.check_can_skip_compile())
        self.assertIsNone(compiled_cache.read_receipt(self.api._board_workspace_dir()))
        self.api.current_board = ESP
        self.assertTrue(self.api.check_can_skip_compile())
        self.assertEqual((self.api._board_build_dir() / "firmware.bin").read_bytes(), b_bytes)

    def test_source_changed_during_compilation_cannot_certify_result(self):
        self.compiler_effect = lambda: self.source.write_text("void setup() { int x = 1; }\nvoid loop() {}\n", encoding="utf-8")
        self.api.current_board = AVR
        self.assertFalse(self.api._compile_worker(False))
        self.assertFalse(self.api.check_can_skip_compile())
        self.assertIsNone(compiled_cache.read_receipt(self.api._board_workspace_dir()))

    def test_recovery_cleanup_touches_selected_workspace_only(self):
        a = self.compile_board(AVR)
        b = self.compile_board(ESP)
        b_bytes = (b / "firmware.bin").read_bytes()
        a_object = a / "probe.cpp.o"
        a_object.write_bytes(b"object fixture")
        self.api.current_board = AVR
        self.assertTrue(self.api._clean_board_cache())
        self.assertFalse(a_object.exists())
        self.assertFalse(self.api.check_can_skip_compile())
        self.api.current_board = ESP
        self.assertEqual((b / "firmware.bin").read_bytes(), b_bytes)
        self.assertTrue(self.api.check_can_skip_compile())

    def test_partial_compile_cleanup_preserves_other_board(self):
        a = self.compile_board(AVR)
        b = self.compile_board(ESP)
        self.api.current_board = AVR
        self.api._clean_temporary_compile_artifacts(self.api._board_workspace_dir())
        self.assertFalse((a / "firmware.hex").exists())
        self.assertTrue((b / "firmware.bin").exists())
        self.assertTrue(self.api.check_can_skip_compile(ESP))

    def test_legacy_flat_images_and_name_only_cache_never_enable_skip(self):
        flat = self.cache / ".pio/build/mcu_env"
        flat.mkdir(parents=True)
        (flat / "firmware.hex").write_bytes(b"legacy image" * 256)
        source_hash = self.api._hash_sources()
        (self.cache / ".mcu_gui_cache.json").write_text(json.dumps({
            "last_board": AVR, "last_source_hash": source_hash,
            "boards": {AVR: {"board": AVR, "source_hash": source_hash}},
        }), encoding="utf-8")
        self.assertFalse(self.api._load_compile_cache())
        self.assertFalse(self.api.check_can_skip_compile())
        self.assertFalse(self.api._has_prior_build())
        self.assertIsNone(self.api._find_cached_firmware_binary())

    def test_only_upload_and_monitor_ini_options_are_ignored(self):
        self.compile_board(AVR)
        ini = self.api._board_workspace_dir() / "platformio.ini"
        original = ini.read_text(encoding="utf-8")
        ini.write_text(original.replace("monitor_speed = 115200", "monitor_speed = 9600")
                      .replace("upload_speed = 460800", "upload_speed = 115200") + "upload_port = COM99\n", encoding="utf-8")
        self.assertTrue(self.api.check_can_skip_compile())
        ini.write_text(ini.read_text(encoding="utf-8") + "build_flags = -DNEW_CONFIGURATION\n", encoding="utf-8")
        self.assertFalse(self.api.check_can_skip_compile())

    def prepare_native_upload(self):
        self.api._trigger_actual_board_reset = Mock(return_value=True)
        # No live monitor connection: the restart uses its passive one-shot open.
        self.api._serial_lock, self.api._serial_conn = threading.RLock(), None
        self.api._active_port_label = self.api.current_port = "COM-FIXTURE"
        self.api._active_board_info = self.api._resolve_board_info()
        self.api._check_write_connection = Mock()
        self.api._stop_serial_monitor = Mock()
        self.api._start_serial_monitor = Mock()
        self.api._compile_worker = Mock(side_effect=AssertionError("Reusable upload recompiled"))
        self.stack.enter_context(patch.object(web_bridge, "port_occupied_owner", return_value=None))

    def test_native_upload_after_switchback_uses_saved_board_folder(self):
        self.compile_board(AVR)
        self.compile_board(ESP)
        self.api.current_board = AVR
        workspace = self.api._board_workspace_dir()
        self.prepare_native_upload()
        self.api._native_upload_worker(can_skip=True)
        self.api._compile_worker.assert_not_called()
        self.assertEqual(self.calls[-1][0], workspace)
        self.assertIn("upload", self.calls[-1][1])
        self.assertIn("nobuild", self.calls[-1][1], "Verified upload repeated the build stage")
        self.assertTrue(any(call.args[0] == "notification" and call.args[1].get("title") == "Upload completed"
                            for call in self.api.emit.call_args_list))

    def test_change_after_skip_check_stops_before_native_programmer_launch(self):
        self.compile_board(AVR)
        self.assertTrue(self.api.check_can_skip_compile())
        self.source.write_text("void setup() { int changed = 1; }\nvoid loop() {}\n", encoding="utf-8")
        self.prepare_native_upload()
        previous_calls = len(self.calls)
        self.api._native_upload_worker(can_skip=True)
        self.assertEqual(len(self.calls), previous_calls)
        self.api._stop_serial_monitor.assert_not_called()
        self.assertIn("Saved build is unavailable", self.logs())

    def prepare_esp_upload(self):
        self.api.current_port = "FIXTURE_PORT"
        self.api.skip_compile = True
        self.api._is_port_present = Mock(return_value=True)
        self.api._get_compat_analysis = Mock(return_value=([], []))
        self.api._check_write_connection = Mock()
        self.api._stop_serial_monitor = Mock()
        self.api._start_serial_monitor = Mock()
        self.api._trigger_actual_board_reset = Mock()
        self.api._is_native_usb_port = Mock(return_value=False)
        self.api._append_connecting_progress = Mock()
        self.api._append_upload_boot_hint = Mock()
        self.api._finish_upload_connection_status = Mock()
        self.api._release_port_lines = Mock()
        self.api._compile_worker = Mock(side_effect=AssertionError("Reusable upload recompiled"))
        self.api._soft_reset_esptool_write = Mock(return_value=(True, "", 1))
        self.stack.enter_context(patch.object(web_bridge._HOST_RUNTIME, "use_native_upload", return_value=False))
        self.stack.enter_context(patch.object(web_bridge, "port_occupied_owner", return_value=None))
        self.stack.enter_context(patch.object(web_bridge.time, "sleep"))

    def test_complete_esp_skip_upload_has_candidate_and_final_byte_checks_only(self):
        self.prepare_library()
        self.compile_board(ESP)
        self.prepare_esp_upload()
        def write_fixture(images, _port):
            self.api._cached_build_metadata(images)
            return True, "", 1
        self.api._soft_reset_esptool_write.side_effect = write_fixture
        with patch.object(compiled_cache, "input_signature", wraps=compiled_cache.input_signature) as scan:
            self.api._start_resolved_upload({})
        self.api._soft_reset_esptool_write.assert_called_once()
        self.assertEqual(scan.call_count, 2, self.logs())

    def test_library_change_after_esp_skip_check_stops_before_esptool(self):
        header = self.prepare_library()
        self.compile_board(ESP)
        self.prepare_esp_upload()
        def compatibility_fixture():
            before = header.stat()
            header.write_bytes(header.read_bytes().replace(b"1", b"2"))
            os.utime(header, ns=(before.st_atime_ns, before.st_mtime_ns))
            return [], []
        self.api._get_compat_analysis.side_effect = compatibility_fixture
        self.api._start_resolved_upload({})
        self.api._soft_reset_esptool_write.assert_not_called()
        self.assertIn("Saved build is unavailable", self.logs())

    def add_web_bundle(self):
        (self.project / "data").mkdir()
        (self.project / "data" / "index.html").write_text("<p>LED</p>\n", encoding="utf-8")

    def test_esp32_web_bundle_rides_the_firmware_write(self):
        self.add_web_bundle()
        self.compile_board(ESP)
        self.prepare_esp_upload()
        image = {"offset": 0x290000, "size": 0x160000, "name": "spiffs", "image": str(self.sandbox / "fs.bin"),
                 "files": 1, "bytes": 11}
        self.api._write_web_bundle_image = Mock(side_effect=AssertionError("data/ got its own esptool session"))
        launched = len(self.calls)
        with patch("main.core.web_bundle_image.prepare", return_value=image):
            self.api._start_resolved_upload({})
        self.api._soft_reset_esptool_write.assert_called_once()
        self.assertEqual(self.api._soft_reset_esptool_write.call_args.args[0]["web_bundle"], image, self.logs())
        self.assertEqual(len(self.calls), launched, "PlatformIO ran besides the one esptool write")
        self.assertIn("data/ (1 file) written to LittleFS at 0x290000.", self.logs())

    def test_esp8266_web_bundle_follows_a_platformio_upload(self):
        self.add_web_bundle()
        board = "Fixture ESP8266"
        self.stack.enter_context(patch.dict(BOARDS, {board: {
            "platform": "espressif8266", "board": "nodemcuv2", "framework": "arduino",
            "frameworks": ["arduino"], "pio_resolved": True, "backend": "platformio"}}))
        self.compile_board(board)
        self.prepare_esp_upload()
        self.api._probe_chip_info = Mock(return_value={})
        self.api._upload_web_bundle = Mock(return_value=True)
        self.api._start_resolved_upload({})
        self.api._soft_reset_esptool_write.assert_not_called()
        self.assertIn("upload", self.calls[-1][1], self.logs())
        self.api._upload_web_bundle.assert_called_once()

    def test_empty_successful_compiler_output_cannot_be_certified(self):
        self.compiler_effect = lambda: (self.api._board_build_dir() / "firmware.hex").unlink()
        self.assertFalse(self.api._compile_worker(False))
        self.assertFalse(self.api.check_can_skip_compile())
        self.assertIsNone(compiled_cache.read_receipt(self.api._board_workspace_dir()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
