"""Isolated slow-storage I/O checks; never write live settings or caches."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from main.core import board_compat, config, file_utils


class StorageIOChecks(unittest.TestCase):
    def setUp(self):
        audit = ROOT / "temp/audit/storage-io"
        audit.mkdir(parents=True, exist_ok=True)
        fixture = tempfile.TemporaryDirectory(dir=audit)
        self.addCleanup(fixture.cleanup)
        self.directory = Path(fixture.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(Path, "home", return_value=self.directory))
        self.stack.enter_context(patch.object(config, "LOCAL_GUI_CONFIG", self.directory / "portable.json"))
        self.stack.enter_context(patch.object(config, "_CONFIG_MEM_SIGNATURE", None))
        self.stack.enter_context(patch.object(config, "_CONFIG_MEM_CACHE", {}))
        self.stack.enter_context(patch.object(board_compat, "SUPPORTED_BOARDS", {
            "Fixture Uno": {"platform": "atmelavr", "board": "uno"},
            "Fixture ESP32": {"platform": "espressif32", "board": "esp32dev"},
        }))

    def test_equal_generated_text_creates_no_temp_or_replacement(self):
        target = self.directory / "metadata.json"
        file_utils.write_generated_text(target, "generated μ\r\n")
        stamp = target.stat().st_mtime_ns
        with patch.object(file_utils.tempfile, "mkstemp") as temporary, \
                patch.object(file_utils.os, "replace") as replace, \
                patch.object(file_utils.os, "chmod") as chmod:
            for _ in range(20):
                file_utils.write_generated_text(target, "generated μ\r\n")
        temporary.assert_not_called()
        replace.assert_not_called()
        chmod.assert_not_called()
        self.assertEqual(target.stat().st_mtime_ns, stamp)

    def test_equal_size_content_and_coarse_timestamp_do_not_hide_change(self):
        target = self.directory / "metadata.json"
        file_utils.write_generated_text(target, "old")
        old = target.stat()
        file_utils.unhide_hidden_attribute(target)
        target.write_text("bad", encoding="utf-8")
        os.utime(target, ns=(old.st_atime_ns, old.st_mtime_ns))
        with patch.object(file_utils.os, "replace", wraps=os.replace) as replace:
            file_utils.write_generated_text(target, "new")
        self.assertEqual(replace.call_count, 1)
        self.assertEqual(target.read_text(encoding="utf-8"), "new")

    @unittest.skipUnless(sys.platform == "win32", "Windows attributes")
    def test_equal_generated_text_repairs_readonly_without_rewriting(self):
        import ctypes
        target = self.directory / "metadata.json"
        file_utils.write_generated_text(target, "keep")
        file_utils._set_windows_file_attributes(target, 0x01)
        self.addCleanup(file_utils.ensure_file_writable, target)
        with patch.object(file_utils.os, "replace") as replace:
            file_utils.write_generated_text(target, "keep")
        replace.assert_not_called()
        flags = ctypes.windll.kernel32.GetFileAttributesW(str(target))
        self.assertEqual(flags & 0x03, 0x02)

    def test_repeated_settings_transactions_do_not_rewrite_the_one_copy(self):
        initial = {"shared": {"editor_font_size": 22}, "instances": {}}
        self.assertTrue(config._save_raw_config(initial))
        with patch.object(os, "replace", wraps=os.replace) as replace:
            for _ in range(20):
                self.assertTrue(config._save_raw_config(config._load_raw_config()))
        replace.assert_not_called()
        self.assertEqual(json.loads(config.LOCAL_GUI_CONFIG.read_text()), initial)
        self.assertFalse((self.directory / ".mcu_gui_config.json").exists(), "nothing is written to the home folder")

    def test_missing_settings_file_is_written_again(self):
        initial = {"shared": {"monitor_font_size": 18}}
        self.assertTrue(config._save_raw_config(initial))
        config.LOCAL_GUI_CONFIG.unlink()
        with patch.object(os, "replace", wraps=os.replace) as replace:
            self.assertTrue(config._save_raw_config(config._load_raw_config()))
        self.assertEqual(replace.call_count, 1)
        self.assertEqual(replace.call_args.args[1], config.LOCAL_GUI_CONFIG)

    def test_fresh_transaction_reads_content_even_if_timestamp_is_reused(self):
        initial = {"shared": {"editor_font_size": 22, "monitor_font_size": 18}}
        self.assertTrue(config._save_raw_config(initial))
        stale = config._load_raw_config()
        target = config.LOCAL_GUI_CONFIG
        old = target.stat()
        external = {"shared": {"editor_font_size": 24, "monitor_font_size": 18}}
        target.write_text(json.dumps(external, indent=2), encoding="utf-8")
        os.utime(target, ns=(old.st_atime_ns, old.st_mtime_ns))
        stale["shared"]["monitor_font_size"] = 20
        self.assertTrue(config._save_raw_config(stale))
        self.assertEqual(config._load_raw_config(fresh=True)["shared"],
                         {"editor_font_size": 24, "monitor_font_size": 20})

    def test_config_load_uses_one_stat(self):
        self.assertTrue(config._save_raw_config({"shared": {"editor_font_size": 22}}))
        targets = {config.LOCAL_GUI_CONFIG}
        original = Path.stat
        counts = {target: 0 for target in targets}
        def measured(path, *args, **kwargs):
            if path in counts:
                counts[path] += 1
            return original(path, *args, **kwargs)
        with patch.object(Path, "stat", measured):
            self.assertEqual(config._load_raw_config(fresh=True)["shared"]["editor_font_size"], 22)
        self.assertEqual(list(counts.values()), [1])

    def test_compatibility_and_gpio_share_one_source_read_and_directory_pass(self):
        target = self.directory / "sketch.ino"
        target.write_text("void setup(){ pinMode(999, OUTPUT); }\nvoid loop(){}", encoding="utf-8")
        (self.directory / "image.png").write_text("not code", encoding="utf-8")
        original_read = Path.read_text
        with patch.object(board_compat.os, "scandir", wraps=os.scandir) as scan, \
                patch.object(Path, "read_text", autospec=True, wraps=Path.read_text) as read:
            # Call the original implementation while recording paths.
            read.side_effect = lambda path, *args, **kwargs: original_read(path, *args, **kwargs)
            boards, reasons = board_compat.detect_board_compatibility(self.directory)
        self.assertEqual(scan.call_count, 1)
        self.assertEqual([call.args[0] for call in read.call_args_list], [target])
        self.assertTrue(reasons)

    def test_standalone_gpio_analysis_does_not_keep_stale_source(self):
        target = self.directory / "sketch.ino"
        target.write_text("pinMode(999, OUTPUT);", encoding="utf-8")
        before = target.stat()
        first = board_compat._analyze_gpio_compatibility(self.directory)
        target.write_text("pinMode(001, OUTPUT);", encoding="utf-8")
        os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
        second = board_compat._analyze_gpio_compatibility(self.directory)
        self.assertTrue(first["excluded"])
        self.assertNotEqual(first, second)

    def test_partial_source_scan_failure_retains_readable_sources(self):
        target = self.directory / "sketch.ino"
        target.write_text("pinMode(999, OUTPUT);", encoding="utf-8")
        good = SimpleNamespace(name=target.name, path=str(target), is_file=lambda: True)
        bad = SimpleNamespace(name="locked.h", path=str(self.directory / "locked.h"),
                              is_file=Mock(side_effect=OSError("temporary metadata failure")))
        def interrupted():
            yield good
            raise OSError("directory interrupted")
        for entries in ([good, bad], interrupted()):
            scan = MagicMock()
            scan.__enter__.return_value = entries
            with patch.object(board_compat.os, "scandir", return_value=scan):
                result = board_compat._analyze_gpio_compatibility(self.directory)
            self.assertEqual(result["excluded"], {"Fixture Uno", "Fixture ESP32"})


class AppFolderChecks(unittest.TestCase):
    """The app keeps its data in its own src folder (older outside data moves in once); downloads stay in Documents."""

    def setUp(self):
        from src.modules import platform_runtime
        self.runtime = platform_runtime
        audit = ROOT / "temp/audit/storage-io"
        audit.mkdir(parents=True, exist_ok=True)
        fixture = tempfile.TemporaryDirectory(dir=audit)
        self.addCleanup(fixture.cleanup)
        base = Path(fixture.name)
        self.home, self.app = base / "home", base / "app"
        (self.app / "src").mkdir(parents=True)
        self.home.mkdir()
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(Path, "home", return_value=self.home))
        stack.enter_context(patch.object(platform_runtime, "APP_ROOT", self.app))
        stack.enter_context(patch.object(platform_runtime.sys, "platform", "linux"))
        stack.enter_context(patch.dict(os.environ, {"MCU_FLASHER_STATE_DIR": ""}))
        for name in ("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
            stack.enter_context(patch.dict(os.environ, {name: ""}))

    def write(self, path, text="x"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_app_data_is_inside_src_and_downloads_in_documents(self):
        home = self.app / "src/.user-data/linux"
        self.assertEqual(self.runtime.app_cache_dir(), home / "cache")
        self.assertEqual(self.runtime.app_data_dir(), home / "data")
        self.assertEqual(self.runtime.app_state_dir(), home / "state")
        self.assertEqual(self.runtime.native_platformio_dir().parent, home / "platformio")
        self.assertEqual(self.runtime.default_download_dir(), self.home / "Documents/_MCUFlasherByNaph_src")
        self.assertEqual(self.runtime.app_home(self.app, system="win32"), self.app / "src/.user-data/windows")

    def test_older_outside_data_moves_in_and_the_old_folders_go(self):
        share = self.home / ".local/share"
        self.write(share / "mcu-flasher/platformio/x86_64/packages/tool/bin", "toolchain")
        self.write(share / "mcu-flasher/cloud/config.json", "cloud")
        self.write(share / "mcu-flasher/application/mcu_flash_gui.py", "installed copy")
        self.write(share / "mcu-flasher-lite/window.json", '{"dark": true}')
        self.write(self.home / ".cache/mcu-flasher/ghost-sketches/a/a.ino", "ghost")
        self.write(self.home / ".cache/mcu-flasher/board_catalog.json", "old catalog")
        self.write(self.home / ".local/state/mcu-flasher/application-updates/state.json")
        self.write(self.home / ".mcu_flasher/.owner_portal/.owner_config.json", "owner")
        self.write(self.home / "Documents/_MCUFlasherByNaph_src/Libs/Lib/library.properties", "lib")
        cloud = self.write(self.home / "Documents/_MCUFlasherByNaph_src/Cloud/Blink/Blink.ino").parent
        self.write(self.home / ".mcu_gui_config.json", json.dumps(
            {"shared": {"theme": "dark", "recent_projects": [str(cloud), "/elsewhere/Sketch"]}}))
        self.write(self.home / ".mcu_gui_config.json.lock", "")
        self.write(self.home / "AppData/Local/MCUFlasherByNaph/crash_marker.json")
        # What the app already holds wins over an older copy of the same file.
        self.write(self.app / "src/.user-data/linux/cache/board_catalog.json", "current catalog")
        outside = self.write(self.home / "elsewhere/keep.txt", "not the app's")
        (self.home / ".cache/mcu-flasher/link").symlink_to(outside.parent, target_is_directory=True)
        reports = []
        self.runtime.reclaim_outside_data(report=reports.append)

        user = self.app / "src/.user-data"
        self.assertEqual((user / "linux/platformio/x86_64/packages/tool/bin").read_text(), "toolchain")
        self.assertEqual((user / "linux/data/cloud/config.json").read_text(), "cloud")
        self.assertEqual((user / "linux/lite/window.json").read_text(), '{"dark": true}')
        self.assertEqual((user / "linux/cache/ghost-sketches/a/a.ino").read_text(), "ghost")
        self.assertEqual((user / "linux/cache/board_catalog.json").read_text(), "current catalog")
        self.assertTrue((user / "linux/state/application-updates/state.json").is_file())
        self.assertTrue((user / "linux/state/crash_marker.json").is_file())
        self.assertEqual((user / "linux/data/owner-portal/.owner_config.json").read_text(), "owner")
        # Boards, Libs and Cloud sketches stay in Documents, and Recent keeps pointing at them.
        self.assertEqual((self.home / "Documents/_MCUFlasherByNaph_src/Libs/Lib/library.properties").read_text(), "lib")
        self.assertEqual(json.loads((self.app / "src/gui_config.json").read_text()), {"shared": {
            "theme": "dark", "recent_projects": [str(cloud), "/elsewhere/Sketch"]}})
        self.assertTrue((cloud / "Blink.ino").is_file())
        self.assertFalse((user / "downloads").exists())
        self.assertEqual(stat.S_IMODE((user / "linux").stat().st_mode), 0o700)
        for gone in (".cache/mcu-flasher/ghost-sketches", ".local/state/mcu-flasher", ".local/share/mcu-flasher/platformio",
                     ".local/share/mcu-flasher-lite", ".mcu_flasher",
                     ".mcu_gui_config.json", ".mcu_gui_config.json.lock", "AppData"):
            self.assertFalse((self.home / gone).exists(), gone)
        # The installed Ubuntu copy and anything a link points at stay where they are.
        self.assertTrue((share / "mcu-flasher/application/mcu_flash_gui.py").is_file())
        self.assertTrue((self.home / ".cache/mcu-flasher/link").is_symlink())
        self.assertEqual(outside.read_text(), "not the app's")
        self.assertTrue(reports)
        reports.clear()
        self.runtime.reclaim_outside_data(report=reports.append)
        self.assertEqual(reports, [], "a second start finds nothing left to move")

    def test_downloads_an_earlier_version_moved_into_src_return_to_documents(self):
        inside, documents = self.app / "src/.user-data/downloads", self.home / "Documents/_MCUFlasherByNaph_src"
        documents.mkdir(parents=True)  # An empty default, as the app creates it, gives way.
        cloud = self.write(inside / "Cloud/Blink/Blink.ino").parent
        self.write(inside / ".private", "")
        self.write(self.app / "src/gui_config.json", json.dumps({"shared": {"recent_projects": [str(cloud)]}}))
        with patch.object(self.runtime.os, "rename", side_effect=PermissionError("in use")):
            self.runtime.reclaim_outside_data()
        self.assertTrue((cloud / "Blink.ino").is_file(), "a file in use leaves everything for the next start")
        self.runtime.reclaim_outside_data()
        self.assertTrue((documents / "Cloud/Blink/Blink.ino").is_file())
        self.assertFalse((documents / ".private").exists())
        self.assertFalse(inside.exists())
        self.assertEqual(json.loads((self.app / "src/gui_config.json").read_text())["shared"]["recent_projects"],
                         [str(documents / "Cloud/Blink")])
        # When Documents already holds a copy, neither copy is touched: nothing is merged or replaced.
        kept = self.write(inside / "Libs/Lib/library.properties", "src copy")
        self.runtime.reclaim_outside_data()
        self.assertEqual(kept.read_text(), "src copy")
        self.assertFalse((documents / "Libs").exists())

    def test_the_chosen_download_folder_wins_and_a_missing_one_is_recreated_in_documents(self):
        from main.core import board_catalog
        from src.modules import bootstrap
        chosen, documents = self.home / "Elsewhere/_MCUFlasherByNaph_src", self.home / "Documents/_MCUFlasherByNaph_src"
        for module, resolve in ((board_catalog, board_catalog._get_download_dir), (bootstrap, bootstrap._get_board_download_dir)):
            with patch.object(module, "SCRIPT_DIR", self.app):
                chosen.mkdir(parents=True)
                self.write(self.app / "src/dbs/arduino_browser_settings.json", json.dumps({"download_dir": str(chosen)}))
                self.assertEqual(Path(resolve()), chosen, module.__name__)
                self.assertFalse(documents.exists(), "a chosen folder leaves Documents alone")
                chosen.rmdir()
                for _ in ("the chosen folder is gone", "the default was deleted"):
                    self.assertEqual(Path(resolve()), documents, module.__name__)
                    self.assertTrue(documents.is_dir(), module.__name__)
                    documents.rmdir()

    def test_setup_keeps_the_pip_cache_inside_the_app(self):
        from src.modules.offline_bootstrap import clean_bootstrap_environment
        with patch.dict(os.environ, {"PIP_CACHE_DIR": ""}):
            del os.environ["PIP_CACHE_DIR"]
            self.assertEqual(clean_bootstrap_environment()["PIP_CACHE_DIR"],
                             str(self.app / "src/.user-data/linux/cache/pip"))

    def test_a_second_start_never_moves_while_the_first_one_is(self):
        self.write(self.home / ".cache/mcu-flasher/board_catalog.json", "catalog")
        lock = self.app / "src/.user-data/linux/.moving.lock"
        lock.parent.mkdir(parents=True)
        with open(lock, "a+b") as held:
            import fcntl
            fcntl.flock(held.fileno(), fcntl.LOCK_EX)
            self.runtime.reclaim_outside_data()
            self.assertTrue((self.home / ".cache/mcu-flasher/board_catalog.json").is_file())
        self.runtime.reclaim_outside_data()
        self.assertFalse((self.home / ".cache/mcu-flasher").exists())

    def test_a_move_to_another_drive_copies_then_publishes(self):
        old = self.write(self.home / "old/tree/file.txt", "data").parent.parent
        new = self.app / "src/.user-data/linux/data"
        real_rename = os.rename

        def cross_device(source, target):
            if Path(source).is_relative_to(self.home):
                raise OSError(18, "Invalid cross-device link")
            return real_rename(source, target)

        with patch.object(self.runtime.os, "rename", cross_device):
            self.runtime._adopt(old, new)
        self.assertEqual((new / "tree/file.txt").read_text(), "data")
        self.assertFalse(old.exists())
        self.assertEqual([path.name for path in new.iterdir() if path.name.endswith(".moving")], [])

    def test_the_folder_advice_hides_inside_program_files(self):
        with patch.object(self.runtime.sys, "platform", "win32"), \
                patch.dict(os.environ, {"ProgramW6432": "/fixture/Program Files", "ProgramFiles": "/fixture/Program Files"}):
            self.assertTrue(self.runtime.in_recommended_folder("/fixture/Program Files/MCU Flasher"))
            self.assertFalse(self.runtime.in_recommended_folder("/fixture/Downloads/MCU Flasher"))
            self.assertFalse(self.runtime.in_recommended_folder("/fixture/Program Files Old/MCU Flasher"))
        with patch.object(self.runtime.sys, "platform", "linux"), patch.dict(os.environ, {"XDG_DATA_HOME": "/fixture/share"}):
            self.assertTrue(self.runtime.in_recommended_folder("/fixture/share/mcu-flasher/application"))
            self.assertFalse(self.runtime.in_recommended_folder("/opt/mcu-flasher"))
            self.assertFalse(self.runtime.in_recommended_folder(self.app))

    def test_program_files_asks_once_only_when_the_folder_is_not_writable(self):
        with patch.object(self.runtime.sys, "platform", "win32"), \
                patch.object(self.runtime, "in_recommended_folder", return_value=True), \
                patch.dict(os.environ, {"USERDOMAIN": "DESK", "USERNAME": "Owner"}), \
                patch("subprocess.CREATE_NO_WINDOW", 0x08000000, create=True), \
                patch("subprocess.run") as run:
            self.assertTrue(self.runtime.grant_folder_access())
            run.assert_not_called()
            with patch.object(Path, "write_bytes", side_effect=PermissionError("denied")):
                # Declined: the launcher explains and stops instead of running unable to save.
                self.assertFalse(self.runtime.grant_folder_access())
            command = run.call_args.args[0][-1]
            self.assertIn("Start-Process icacls.exe -Verb RunAs", command)
            self.assertIn(f"'\"{self.app}\"'", command)
            self.assertIn("'\"DESK\\Owner:(OI)(CI)M\"'", command)


if __name__ == "__main__":
    unittest.main(verbosity=2)
