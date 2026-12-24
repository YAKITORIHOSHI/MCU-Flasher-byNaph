#!/usr/bin/env python3
"""Quick Bootstrap and first-compile board tools, in owned fixtures; never downloads.

Bootstrap prepares SCons, the board list and the default boards' build/upload
packages; any other board's packages are prepared the first time it is compiled
(src/modules/target_packages.py).
"""
from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.modules import board_packs, offline_bootstrap, target_packages
board_packs.MANIFEST = ROOT / "no-board-packs.json"  # These fixtures never fetch the real packs.


class TargetStampChecks(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        scratch = ROOT / "temp/audit/target-packages"
        scratch.mkdir(parents=True, exist_ok=True)
        self.core = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=scratch)))

    def publish(self, *, version="5.3.0", protocol=""):
        platform = self.core / "platforms/atmelavr"
        (platform / "boards").mkdir(parents=True)
        (platform / "platform.json").write_text(json.dumps({"name": "atmelavr", "version": version}))
        (platform / "boards/uno.json").write_text("{}")
        tool = self.core / "packages/toolchain-atmelavr"
        tool.mkdir(parents=True)
        for name in ("package.json", ".piopm"):
            (tool / name).write_text("{}")
        stamp = target_packages.stamp_path(self.core, "atmelavr", "uno", "arduino", protocol)
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(json.dumps({
            "schema": target_packages.SCHEMA, "host": sys.platform,
            "target": target_packages._key("atmelavr", "uno", "arduino", protocol),
            "platform_manifest": "platforms/atmelavr/platform.json", "platform_version": "5.3.0",
            "files": ["platforms/atmelavr/platform.json", "platforms/atmelavr/boards/uno.json",
                      "packages/toolchain-atmelavr/package.json", "packages/toolchain-atmelavr/.piopm"]}))
        return tool

    def test_unprepared_target_is_not_ready(self):
        self.assertFalse(target_packages.target_ready(self.core, "atmelavr", "uno", "arduino"))

    def test_prepared_target_is_ready_in_a_few_stat_calls(self):
        self.publish()
        self.assertTrue(target_packages.target_ready(self.core, "atmelavr", "uno", "arduino"))
        # Framework spelling and surrounding spaces never force another preparation.
        self.assertTrue(target_packages.target_ready(self.core, " atmelavr", "uno ", " arduino "))
        self.assertFalse(target_packages.target_ready(self.core, "atmelavr", "nano", "arduino"))
        self.assertFalse(target_packages.target_ready(self.core, "atmelavr", "uno", "arduino", "usbasp"))

    def test_removed_package_or_changed_platform_prepares_again(self):
        tool = self.publish()
        (tool / ".piopm").unlink()
        self.assertFalse(target_packages.target_ready(self.core, "atmelavr", "uno", "arduino"))
        (tool / ".piopm").write_text("{}")
        self.assertTrue(target_packages.target_ready(self.core, "atmelavr", "uno", "arduino"))
        (self.core / "platforms/atmelavr/platform.json").write_text(json.dumps({"version": "5.4.0"}))
        self.assertFalse(target_packages.target_ready(self.core, "atmelavr", "uno", "arduino"))

    def test_a_core_that_lost_arduino_ota_prepares_again(self):
        self.publish()
        stamp = target_packages.stamp_path(self.core, "atmelavr", "uno", "arduino")
        data = json.loads(stamp.read_text())
        framework = self.core / "packages/framework-arduinoespressif32"
        (framework / "libraries/ArduinoOTA").mkdir(parents=True)
        (framework / "package.json").write_text("{}")
        data["files"].append("packages/framework-arduinoespressif32/package.json")
        stamp.write_text(json.dumps(data))
        self.assertTrue(target_packages.target_ready(self.core, "atmelavr", "uno", "arduino"))
        (framework / "libraries/ArduinoOTA").rmdir()
        self.assertFalse(target_packages.target_ready(self.core, "atmelavr", "uno", "arduino"))

    def test_preparation_downloads_a_core_that_lost_arduino_ota_again(self):
        core, removed = self.core, []
        platform_dir = core / "platforms/espressif32"
        (platform_dir / "boards").mkdir(parents=True)
        (platform_dir / "platform.json").write_text(json.dumps({"version": "6.0.0"}))
        (platform_dir / "boards/esp32dev.json").write_text("{}")
        for name in ("tool-scons", "framework-arduinoespressif32"):
            (core / "packages" / name / "libraries").mkdir(parents=True)
            (core / "packages" / name / "package.json").write_text("{}")

        class Tools:
            def __init__(self, _path):
                pass

            def get_package(self, spec):
                path = core / "packages" / spec.name
                return SimpleNamespace(path=str(path)) if (path / "package.json").is_file() else None

            def uninstall(self, package, skip_dependencies=False):
                removed.append(Path(package.path).name)
                (Path(package.path) / "package.json").unlink()

            def install(self, spec):
                (core / "packages" / spec.name / "libraries/ArduinoOTA").mkdir(parents=True)
                (core / "packages" / spec.name / "package.json").write_text("{}")
                return self.get_package(spec)

            def memcache_reset(self):
                pass

        platform = SimpleNamespace(ensure_engine_compatible=lambda: None, board_config=lambda _board: {},
                                   configure_project_packages=lambda *_: None,
                                   packages={"framework-arduinoespressif32": {}},
                                   get_package_spec=lambda name: SimpleNamespace(name=name, humanize=lambda: name))
        installed = SimpleNamespace(path=str(platform_dir), metadata=SimpleNamespace(version="6.0.0"))
        config = core / "esp32.ini"
        config.write_text(target_packages.configuration_text("espressif32", "esp32dev", "arduino"))
        with patch("platformio.package.manager.platform.PlatformPackageManager",
                   return_value=SimpleNamespace(get_package=lambda _spec: installed)), \
                patch("platformio.package.manager.tool.ToolPackageManager", Tools), \
                patch("platformio.platform.factory.PlatformFactory.new", return_value=platform), \
                patch("platformio.dependencies.get_core_dependencies", return_value={"tool-scons": "~4"}), \
                patch.object(offline_bootstrap, "prefetch_package_archives"):
            report = target_packages.prepare(config, core, log=lambda _text: None)
        self.assertEqual(removed, ["framework-arduinoespressif32"])
        self.assertTrue(report["changed"])
        self.assertTrue(target_packages.target_ready(core, "espressif32", "esp32dev", "arduino"))

    def test_stamp_cannot_point_outside_the_store(self):
        self.publish()
        stamp = target_packages.stamp_path(self.core, "atmelavr", "uno", "arduino")
        data = json.loads(stamp.read_text())
        data["files"].append("../outside.json")
        stamp.write_text(json.dumps(data))
        (self.core.parent / "outside.json").write_text("{}")
        self.addCleanup(lambda: (self.core.parent / "outside.json").unlink(missing_ok=True))
        self.assertFalse(target_packages.target_ready(self.core, "atmelavr", "uno", "arduino"))

    def test_missing_platform_is_reported_without_installing(self):
        config = self.core / "platformio.ini"
        config.write_text(target_packages.configuration_text("atmelavr", "uno", "arduino"))
        from platformio.package.manager.platform import PlatformPackageManager
        with patch.object(PlatformPackageManager, "install", side_effect=AssertionError("Downloaded")):
            with self.assertRaises(target_packages.MissingPackage):
                target_packages.prepare(config, self.core, install=False)

    def test_child_refuses_the_workspace_runtime(self):
        with patch.dict(os.environ, {"MCU_FLASHER_WORKSPACE_RUNTIME": "1"}):
            self.assertEqual(target_packages.main(["--core", str(self.core), "--config", str(self.core / "x.ini")]), 2)


class QuickBootstrapChecks(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        scratch = ROOT / "temp/audit/target-packages"
        scratch.mkdir(parents=True, exist_ok=True)
        self.core = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=scratch)))

    def test_bootstrap_downloads_every_toolchain_only_for_offline_mode_or_an_explicit_plan(self):
        cases = ((True, False, None, ["--coverage-only"]),
                 (False, True, None, []),
                 (False, False, "plan.json", []),
                 (False, False, None, ["--catalog-only"]))
        for certified, offline, plan, expected in cases:
            with self.subTest(certified=certified, offline=offline, plan=plan), \
                    patch.object(offline_bootstrap, "ready", return_value=certified), \
                    patch.object(offline_bootstrap, "load_plan", return_value={"schema": 1, "platforms": ["x"]}), \
                    patch("src.modules.offline_mode.offline_enabled", return_value=offline):
                self.assertEqual(offline_bootstrap.board_stage_arguments(self.core, plan), expected)

    def test_bootstrap_prepares_default_boards_and_never_blocks_on_one(self):
        manifests = {"uno": {"name": "Arduino Uno", "upload.protocol": "arduino"},
                     "nodemcuv2": {"name": "NodeMCU 1.0", "upload.protocol": "esptool"},
                     "esp32dev": {"name": "Espressif ESP32 Dev Module", "upload.protocol": "esptool"}}
        packages = SimpleNamespace(get_package=lambda name: SimpleNamespace(name=name))
        factory = SimpleNamespace(new=lambda package: SimpleNamespace(board_config=lambda board: manifests[board]))
        calls = []

        def fake_prepare(config, core, *, protocol="", log=print, **_):
            text = Path(config).read_text(encoding="utf-8")
            calls.append((Path(config).name, protocol, text))
            if "nodemcuv2" in text:
                raise RuntimeError("mirror unavailable")
            return {"changed": True}

        plan = {"schema": 1, "platforms": ["atmelavr", "espressif8266", "espressif32", "ststm32"],
                "frameworks": ["arduino"]}
        logs = []
        with patch("platformio.package.manager.platform.PlatformPackageManager", return_value=packages), \
                patch("platformio.platform.factory.PlatformFactory", factory), \
                patch.object(target_packages, "prepare", side_effect=fake_prepare), \
                patch.object(target_packages, "target_ready",
                             side_effect=lambda core, platform, board, *_: board == "esp32dev"):
            ready = offline_bootstrap.prepare_default_targets(self.core, plan, log=logs.append)
        self.assertEqual(ready, ["uno", "esp32dev"])
        # The board's own protocol and the empty one the app uses when none is chosen.
        self.assertEqual([(name, protocol) for name, protocol, _ in calls],
                         [("bootstrap-target-uno.ini", "arduino"), ("bootstrap-target-uno.ini", ""),
                          ("bootstrap-target-nodemcuv2.ini", "esptool")])
        self.assertIn("board = uno\nframework = arduino\nupload_protocol = arduino\n", calls[0][2])
        self.assertNotIn("upload_protocol", calls[1][2])
        self.assertTrue(any("nodemcuv2" in line and "first compile" in line for line in logs))
        self.assertEqual(list((self.core / ".tmp").iterdir()), [])

    def test_bootstrap_prepares_every_esp32_board_in_the_index(self):
        self.assertIn("espressif32", offline_bootstrap.FULL_COVERAGE_PLATFORMS)
        boards = {"esp32dev": {"name": "ESP32 Dev", "upload.protocol": "esptool", "frameworks": ["arduino", "espidf"]},
                  "esp32-s3-devkitc-1": {"name": "ESP32-S3", "upload.protocol": "esptool", "frameworks": ["arduino"]},
                  "esp32-c3-devkitm-1": {"name": "ESP32-C3", "upload.protocol": "esptool", "frameworks": ["arduino"]},
                  "idf-only": {"name": "IDF only", "upload.protocol": "esptool", "frameworks": ["espidf"]}}
        platform = SimpleNamespace(title="Espressif 32", board_config=lambda board: boards[board],
                                   get_boards=lambda: boards)
        packages = SimpleNamespace(get_package=lambda name: SimpleNamespace(name=name))
        factory = SimpleNamespace(new=lambda package: platform)
        calls = []

        def fake_prepare(config, core, *, protocol="", log=print, **_):
            text = Path(config).read_text(encoding="utf-8")
            calls.append((text.split("board = ")[1].split("\n")[0], protocol))
            return {"changed": True}

        plan = {"schema": 1, "platforms": ["espressif32"], "frameworks": ["arduino"]}
        logs = []
        with patch("platformio.package.manager.platform.PlatformPackageManager", return_value=packages), \
                patch("platformio.platform.factory.PlatformFactory", factory), \
                patch.object(target_packages, "prepare", side_effect=fake_prepare), \
                patch.object(target_packages, "target_ready", return_value=False):
            ready = offline_bootstrap.prepare_default_targets(self.core, plan, log=logs.append)
        self.assertEqual(ready, ["esp32dev"])
        prepared = {board for board, _ in calls}
        self.assertEqual(prepared, {"esp32dev", "esp32-s3-devkitc-1", "esp32-c3-devkitm-1"})
        self.assertIn(("esp32-s3-devkitc-1", ""), calls)
        self.assertIn(("esp32-s3-devkitc-1", "esptool"), calls)
        self.assertTrue(any("every Espressif 32 board (3 boards)" in line for line in logs))
        self.assertTrue(any("all 3 boards are ready" in line for line in logs))

    def test_every_board_pass_stops_after_repeated_failures(self):
        boards = {f"board{index}": {"upload.protocol": "esptool", "frameworks": ["arduino"]} for index in range(8)}
        platform = SimpleNamespace(title="Espressif 32", board_config=lambda board: boards[board],
                                   get_boards=lambda: boards)
        tried = []

        def failing(config, core, *, protocol="", **_):
            tried.append(Path(config).read_text(encoding="utf-8"))
            raise RuntimeError("mirror unavailable")

        logs = []
        scratch = self.core / ".tmp"
        scratch.mkdir(parents=True, exist_ok=True)
        with patch.object(target_packages, "prepare", side_effect=failing), \
                patch.object(target_packages, "target_ready", return_value=False):
            result = offline_bootstrap.prepare_every_board(self.core, "espressif32", platform, "arduino",
                                                           scratch, log=logs.append)
        self.assertEqual(result, (0, 8))
        self.assertEqual(len(tried), offline_bootstrap.FULL_COVERAGE_FAILURES)
        self.assertTrue(any("0 of 8" in line and "first compile" in line for line in logs))
        self.assertEqual(list(scratch.iterdir()), [])

    def test_quick_store_needs_its_marker_files_and_this_host(self):
        self.assertFalse(offline_bootstrap.catalog_ready(self.core))
        (self.core / "platforms/atmelavr").mkdir(parents=True)
        (self.core / "platforms/atmelavr/platform.json").write_text("{}")
        marker = {"schema": offline_bootstrap.CATALOG_SCHEMA, "host": sys.platform,
                  "architecture": offline_bootstrap.host_platform.machine(),
                  "plan": offline_bootstrap.plan_hash(offline_bootstrap.load_plan()),
                  "files": ["platforms/atmelavr/platform.json"]}
        (self.core / offline_bootstrap.CATALOG_MARKER).write_text(json.dumps(marker))
        with patch.object(offline_bootstrap, "_store_metadata_readable", return_value=True):
            self.assertTrue(offline_bootstrap.catalog_ready(self.core))
            for key, value in (("host", "other"), ("architecture", "other"), ("plan", "0" * 64)):
                with self.subTest(key=key):
                    (self.core / offline_bootstrap.CATALOG_MARKER).write_text(json.dumps(dict(marker, **{key: value})))
                    self.assertFalse(offline_bootstrap.catalog_ready(self.core))
            (self.core / offline_bootstrap.CATALOG_MARKER).write_text(json.dumps(marker))
            (self.core / "platforms/atmelavr/platform.json").unlink()
            self.assertFalse(offline_bootstrap.catalog_ready(self.core))

    def test_offline_mode_still_requires_the_complete_certificate(self):
        with patch.object(offline_bootstrap, "ready", return_value=False), \
                patch.object(offline_bootstrap, "catalog_ready", return_value=True):
            with patch("src.modules.offline_mode.offline_enabled", return_value=False):
                self.assertTrue(offline_bootstrap.board_store_ready(self.core))
            with patch("src.modules.offline_mode.offline_enabled", return_value=True):
                self.assertFalse(offline_bootstrap.board_store_ready(self.core))

    def test_setup_lets_the_private_runtime_choose_the_mode(self):
        # System Python cannot import PlatformIO, so it must never decide readiness itself.
        for path in ("direct/ubuntu/setup.py",):
            text = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn('command += ["--auto"]', text, path)
            self.assertNotIn("ready(core, load_plan", text, path)


@unittest.skipIf(sys.platform == "win32", "Windows keeps Bootstrap's complete preparation")
class FirstCompileChecks(unittest.TestCase):
    """The workspace prepares a board's tools before its build takes the package lease."""

    @classmethod
    def setUpClass(cls):
        from main import web_bridge
        cls.bridge = web_bridge

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        scratch = ROOT / "temp/audit/target-packages"
        scratch.mkdir(parents=True, exist_ok=True)
        self.core = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=scratch)))
        self.events = []
        self.info = {"platform": "atmelavr", "board": "uno", "framework": "arduino"}
        self.stack.enter_context(patch.object(self.bridge, "_get_safe_platformio_core_dir", return_value=str(self.core)))
        self.stack.enter_context(patch("src.modules.offline_mode.offline_enabled", return_value=False))
        self.stack.enter_context(patch.object(self.bridge.sys, "platform", "linux"))

    def backend(self, info=None):
        return SimpleNamespace(current_board="Arduino Uno", _stop_requested=False, upload_speed="",
                               _active_process=None, _current_op_phase=None,
                               _resolve_requested_target=lambda action, **_options: True,
                               _resolve_board_info=lambda name=None: dict(info or self.info),
                               emit=lambda name, data: self.events.append((name, data)))

    def prepare(self, backend):
        return self.bridge.MCUWebBackendAPI._prepare_target_tools(backend, "Compile")

    def test_prepared_or_foreign_targets_start_no_process(self):
        with patch.object(self.bridge.subprocess, "Popen", side_effect=AssertionError("Preparation started")):
            with patch("src.modules.target_packages.target_ready", return_value=True):
                self.assertTrue(self.prepare(self.backend()))
            self.assertTrue(self.prepare(self.backend({"backend": "arduino-cli", "board": "x", "platform": "y"})))
            self.assertTrue(self.prepare(self.backend({"platform": "", "board": ""})))
            with patch("src.modules.offline_mode.offline_enabled", return_value=True):
                self.assertTrue(self.prepare(self.backend()))

    def test_windows_adds_a_boards_tools_on_first_compile_too(self):
        """Its Bootstrap prepares the default and the ESP32 boards, like Linux's."""
        with patch.object(self.bridge.sys, "platform", "win32"), \
                patch.object(self.bridge.subprocess, "Popen", side_effect=OSError("started")), \
                self.assertRaisesRegex(OSError, "started"):
            self.prepare(self.backend())

    def test_unprepared_target_runs_one_clean_preparation_process(self):
        started = []

        class Process:
            returncode = 0
            pid = 4321

            def __init__(self, command, **options):
                started.append((command, options))
                config = Path(command[command.index("--config") + 1])
                self.config_text = config.read_text(encoding="utf-8")
                self.stdout = iter(["Installing platformio/toolchain-atmelavr...\n", "Board tools are ready.\n", ""])
                self.stdout = SimpleNamespace(readline=lambda lines=self.stdout: next(lines))

            def wait(self):
                return 0

            def poll(self):
                return 0

        workspace = {"MCU_FLASHER_WORKSPACE_RUNTIME": "1", "MCU_FLASHER_OFFLINE_RUNTIME": "1", "PIP_NO_INDEX": "1"}
        with patch.dict(os.environ, workspace), patch.object(self.bridge.subprocess, "Popen", Process):
            backend = self.backend()
            self.assertTrue(self.prepare(backend))
        self.assertEqual(len(started), 1)
        command, options = started[0]
        self.assertEqual(command[2], str(self.bridge.SCRIPT_DIR / "src/modules/target_packages.py"))
        self.assertEqual(command[command.index("--core") + 1], str(self.core))
        for name in workspace:
            self.assertNotIn(name, options["env"])
        self.assertTrue(options.get("start_new_session"))
        self.assertEqual(list((self.core / ".tmp").glob("target-*.ini")), [])  # Config removed afterwards.
        logged = [data["text"] for name, data in self.events if name == "console:log"]
        self.assertTrue(any("Installing platformio/toolchain-atmelavr" in text for text in logged))
        self.assertIsNone(backend._active_process)

    def test_failed_preparation_stops_before_the_build(self):
        class Failed:
            returncode = 1
            pid = 1

            def __init__(self, command, **options):
                self.stdout = SimpleNamespace(readline=iter(["Board tool preparation failed: offline\n", ""]).__next__)

            def wait(self):
                return 1

        with patch.object(self.bridge.subprocess, "Popen", Failed):
            self.assertFalse(self.prepare(self.backend()))
        self.assertTrue(any(name == "notification" for name, _ in self.events))

    def test_compile_and_upload_threads_prepare_before_the_guarded_workers(self):
        api = self.bridge.MCUWebBackendAPI
        self.assertTrue(hasattr(api._compile_requested_worker, "__wrapped__"))
        self.assertTrue(hasattr(api._upload_requested_worker, "__wrapped__"))
        self.assertFalse(hasattr(api._compile_requested_entry, "__wrapped__"))
        self.assertFalse(hasattr(api._upload_requested_entry, "__wrapped__"))
        source = (ROOT / "main/web_bridge.py").read_text(encoding="utf-8")
        self.assertIn("target=self._compile_requested_entry", source)
        self.assertIn("target=self._upload_requested_entry", source)


if __name__ == "__main__":
    unittest.main()
