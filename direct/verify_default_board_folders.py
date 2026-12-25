#!/usr/bin/env python3
"""Linux setup fills Resources with the default cores and survives a failure."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.modules import default_board_folders as folders


class DefaultBoardFolderChecks(unittest.TestCase):
    def test_native_setup_prepares_the_folders_after_the_toolchains(self):
        source = (ROOT / "direct/ubuntu/setup.py").read_text(encoding="utf-8")
        self.assertLess(source.index("finish_bootstrap(core)\n"), source.index("prepare_default_board_folders(python"))

    def test_failed_download_warns_without_stopping_setup(self):
        for result in (subprocess.CompletedProcess([], 1), OSError("no runtime")):
            with patch.object(subprocess, "run", side_effect=[result]), patch("builtins.print") as shown:
                self.assertFalse(folders.prepare_default_board_folders("python"))
            self.assertIn("Compile and Upload are not affected", shown.call_args.args[0])

    def test_one_failed_core_does_not_skip_the_other(self):
        from src.modules import bootstrap
        with patch.object(bootstrap, "ensure_arduino_avr_board", side_effect=RuntimeError("offline")), \
                patch.object(bootstrap, "ensure_esp32_board_folder", return_value=True) as esp32, \
                patch.object(folders, "ensure_default_libraries", return_value=True) as libraries, \
                patch("sys.stderr"):
            self.assertEqual(folders.main(), 1)
        esp32.assert_called_once()
        libraries.assert_called_once()

    def test_bootstrap_restores_after_the_board_packs_under_its_own_lease(self):
        source = (ROOT / "src/modules/bootstrap.py").read_text(encoding="utf-8")
        start = source.index("with _bootstrap_tool_store_lease(gui, offline_core), package_locks():")
        packs = source.index('gui.log_section("Preparing configured board/library packs")', start)
        restore = source.index("restore_command(sys.executable, offline_core, leased=True)", start)
        finished = source.index("bootstrap_recovery.finish(offline_core)", start)
        self.assertLess(packs, restore, "A first start installs the default boards' packages with the board packs")
        self.assertLess(restore, finished, "The restore runs under this start's lease and recovery journal")
        self.assertEqual(folders.restore_command("python", "core", leased=True)[-3:], ["--core", "core", "--leased"])
        self.assertEqual(folders.restore_command("python", "core")[-2:], ["--core", "core"])


class LeaseChecks(unittest.TestCase):
    def test_a_restore_under_bootstraps_lease_never_waits_for_it(self):
        import os
        import tempfile
        import threading
        from src.modules import offline_bootstrap, package_jobs, target_packages
        scratch = ROOT / "temp/audit/default-boards"
        scratch.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(folder.cleanup)
        core = Path(folder.name) / "core"
        core.mkdir()
        prepared = []
        with patch.dict(os.environ, {"MCU_PACKAGE_EVENTS_ROOT": str(Path(folder.name) / "events")}), \
                patch.object(target_packages, "_environment"), \
                patch.object(offline_bootstrap, "load_plan", return_value={"platforms": []}), \
                patch.object(offline_bootstrap, "prepare_default_targets",
                             side_effect=lambda *args, **kwargs: prepared.append(True) or []):
            with package_jobs.package_store_lease(core, "prepare"):  # Bootstrap's lease for this start
                leased = threading.Thread(target=folders.restore_default_targets, args=(core,),
                                          kwargs={"leased": True}, daemon=True)
                leased.start()
                leased.join(10)
                self.assertFalse(leased.is_alive(), "A restore started under Bootstrap's lease waited for it")
                self.assertEqual(prepared, [True])
                # Without the flag it waits on its caller forever: the hang a fresh Windows install showed.
                waiting = threading.Thread(target=folders.restore_default_targets, args=(core,), daemon=True)
                waiting.start()
                waiting.join(1.5)
                self.assertTrue(waiting.is_alive())
            waiting.join(10)
            self.assertFalse(waiting.is_alive(), "A standalone restore goes ahead once the store is free")
            self.assertEqual(prepared, [True, True])


class StartCheckChecks(unittest.TestCase):
    def setUp(self):
        import json
        import tempfile
        from src.modules import offline_bootstrap, target_packages
        scratch = ROOT / "temp/audit/default-boards"
        scratch.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.core, self.download = self.root / "core", self.root / "download"
        for name in ("avr-1.8.6", "arduino-esp32-3.0.7"):
            (self.download / "Boards" / name).mkdir(parents=True)
            (self.download / "Boards" / name / "boards.txt").write_text("", encoding="utf-8")
        for platform, board in offline_bootstrap.DEFAULT_TARGETS.items():
            (self.core / "platforms" / platform).mkdir(parents=True)
            tool = self.core / "packages" / f"tool-{board}" / "package.json"
            tool.parent.mkdir(parents=True)
            tool.write_text("{}", encoding="utf-8")
            stamp = target_packages.stamp_path(self.core, platform, board, "arduino", "esptool")
            stamp.parent.mkdir(parents=True, exist_ok=True)
            stamp.write_text(json.dumps({"target": [platform, board, "arduino", "esptool"],
                                         "files": [f"packages/tool-{board}/package.json"]}), encoding="utf-8")
        for name in folders.DEFAULT_LIBRARIES:
            (self.download / "Libs" / name).mkdir(parents=True)
            (self.download / "Libs" / name / "library.properties").write_text(f"name={name}\nversion=1.0\n", encoding="utf-8")
        self.ota = self.core / "packages/framework-arduinoespressif32/libraries/ArduinoOTA"
        self.ota.mkdir(parents=True)
        patcher = patch("src.modules.bootstrap_board_coverage.board_download_dir", return_value=self.download)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_deleted_default_board_its_tools_or_arduino_ota_is_reported(self):
        import shutil
        self.assertEqual(folders.missing_defaults(self.core), [])
        (self.core / "packages/tool-nodemcuv2/package.json").unlink()
        (self.core / "platforms/espressif8266").rmdir()
        self.assertEqual(folders.missing_defaults(self.core), [], "A platform outside the plan has nothing to restore")
        shutil.rmtree(self.download / "Boards" / "arduino-esp32-3.0.7")
        (self.core / "packages/tool-uno/package.json").unlink()
        self.ota.rmdir()
        self.assertEqual(folders.missing_defaults(self.core), [
            "The ESP32 board folder is missing from Resources.", "Board tools for uno are missing.",
            "ArduinoOTA is missing from the framework-arduinoespressif32 core."])

    def test_a_missing_default_library_is_downloaded_once(self):
        import shutil
        from main.core import library_install
        shutil.rmtree(self.download / "Libs" / "ST7789 AVR")
        self.assertEqual(folders.missing_defaults(self.core), ["The ST7789 AVR library is missing from Resources."])
        with patch.object(library_install, "install_library", return_value={"success": True, "message": "ok"}) as install, \
                patch("builtins.print"):
            self.assertTrue(folders.ensure_default_libraries())
        install.assert_called_once_with("ST7789 AVR", download_dir=str(self.download), catalog=folders.DEFAULT_LIBRARIES)
        with patch.object(library_install, "install_library", return_value={"success": False, "message": "offline"}), \
                patch("builtins.print"):
            self.assertFalse(folders.ensure_default_libraries())

    def test_each_start_restores_missing_defaults_and_still_opens(self):
        from direct.ubuntu import launch
        with patch.object(folders, "missing_defaults", return_value=[]), patch.object(subprocess, "call") as call:
            self.assertIsNone(launch.restore_default_boards([], {}, None))
        call.assert_not_called()
        with patch.object(folders, "missing_defaults", return_value=["The ESP32 board folder is missing."]), \
                patch.object(subprocess, "call", return_value=1) as call, patch("sys.stdin") as stdin, \
                patch("builtins.print"):
            stdin.isatty.return_value = True
            self.assertIsNone(launch.restore_default_boards([], {}, None))
        from src.modules.platform_runtime import native_platformio_dir
        self.assertEqual(call.call_args.args[0][-2:], ["--core", str(native_platformio_dir(launch.ROOT))])
        with patch.object(folders, "missing_defaults", side_effect=OSError("unreadable")), \
                patch.object(subprocess, "call") as call:
            self.assertIsNone(launch.restore_default_boards([], {}, None), "A failed check never blocks the start")
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
