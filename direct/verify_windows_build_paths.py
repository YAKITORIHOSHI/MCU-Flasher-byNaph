#!/usr/bin/env python3
"""Native Windows short-cwd regression checks in disposable temp/ fixtures.

The GCC probe compiles a tiny C file with the prepared compiler, without
PlatformIO, libraries, downloads, accounts, metadata generation or hardware.
Use --compiler to select an existing compiler from an owned checkout temp/ fixture.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from main.platforms import windows
from main.core.cloud_sketch_service import _io_path


@unittest.skipUnless(sys.platform == "win32", "Native Windows execution required")
class WindowsBuildPaths(unittest.TestCase):
    compiler = None

    def setUp(self):
        audit = ROOT / "temp" / "audit" / "windows-build-paths"
        audit.mkdir(parents=True, exist_ok=True)
        self.fixture = tempfile.TemporaryDirectory(dir=audit)
        self.addCleanup(self.fixture.cleanup)
        self.root = Path(self.fixture.name)
        self.fixture.name = str(_io_path(self.root))
        self.workspace = self.root / "Cloud" / "BLE_Receiver-Final" / "board"
        self.workspace.mkdir(parents=True)
        # Keep canonical workspaces long, but put the independent alias
        # namespace directly under owned temp/. Hosted NTFS volumes may disable
        # 8.3 names; nesting the alias below audit/ can itself exceed the real
        # production 100-UTF-16-unit compiler limit.
        namespace_fixture = tempfile.TemporaryDirectory(prefix="w-", dir=ROOT / "temp")
        self.addCleanup(namespace_fixture.cleanup)
        from src.modules.windows_tool_paths import python_install_path
        self.short_root = python_install_path(Path(namespace_fixture.name))
        self.namespace = self.short_root / "a"
        alias_units = len(str(self.namespace / "builds" / ("0" * 24)).encode("utf-16-le")) // 2
        self.assertLessEqual(alias_units, 100, "Use a shorter checkout temp/ path for this native fixture")
        patcher = patch.object(windows, "_mcuflasher_app_root", return_value=self.namespace)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.aliases = []
        self.addCleanup(self.remove_aliases)

    def remove_aliases(self):
        for alias, canonical in self.aliases:
            if (windows._is_windows_reparse_point(alias)
                    and alias.resolve() == canonical):
                os.rmdir(alias)  # Remove only the fixture junction entry.

    def alias(self, workspace=None):
        workspace = workspace or self.workspace
        alias = windows.compiler_working_directory(workspace)
        if alias != workspace:
            self.aliases.append((alias, workspace.resolve()))
        return alias

    def test_alias_reuses_the_same_workspace_and_separates_exact_boards(self):
        first = self.alias()
        self.assertNotEqual(first, self.workspace)
        self.assertEqual(first.resolve(), self.workspace.resolve())
        self.assertEqual(first, self.alias())
        (first / "probe.txt").write_bytes(b"same canonical cache")
        self.assertEqual((self.workspace / "probe.txt").read_bytes(), b"same canonical cache")
        other = self.workspace.with_name("other-board")
        other.mkdir()
        second = self.alias(other)
        self.assertNotEqual(first, second)
        self.assertEqual(second.resolve(), other.resolve())

    def test_occupied_alias_is_never_adopted_or_repointed(self):
        import hashlib
        key = hashlib.sha256(os.path.normcase(str(self.workspace.resolve())).encode()).hexdigest()[:24]
        occupied = self.namespace / "builds" / key
        occupied.mkdir(parents=True)
        (occupied / "keep.txt").write_bytes(b"unrelated material")
        with self.assertRaisesRegex(RuntimeError, "unrelated material"):
            self.alias()
        self.assertEqual((occupied / "keep.txt").read_bytes(), b"unrelated material")

    def test_alias_failure_stops_before_compiler_launch(self):
        with patch.object(windows, "_create_compiler_junction", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "could not create"):
                self.alias()

    def test_compiler_junction_preserves_literal_shell_characters(self):
        canonical = self.workspace / "percent% literal & quote'"
        canonical.mkdir()
        alias = self.alias(canonical)
        self.assertEqual(alias.resolve(), canonical.resolve())

    def test_installed_gcc_long_dependency_failure_is_fixed_by_short_cwd(self):
        gcc = self.compiler or ROOT / "src/.platformio-mcu-gui/packages/toolchain-xtensa-esp32/bin/xtensa-esp32-elf-gcc.exe"
        if self.compiler is None and not gcc.is_file():
            self.skipTest("Prepared ESP32 compiler is unavailable")
        self.assertTrue(gcc.is_file(), "Selected fixture compiler is unavailable")
        relative = Path(".pio/build/mcu_env/libc62/NimBLE_Arduino-2.5.1/nimble/nimble/transport/esp_ipc_legacy/src/hci_esp_ipc_legacy.c.d")
        self.workspace = self.workspace / ("w" * 32)
        _io_path(self.workspace / relative.parent).mkdir(parents=True)
        _io_path(self.workspace / "probe.c").write_bytes(b"int cloud_path_probe(void) { return 1; }\n")
        self.assertGreater(len(str(self.workspace / relative)), 260)
        command = [str(gcc), "-MMD", "-MF", relative.as_posix(), "-c", "probe.c", "-o", "probe.o"]
        failed = subprocess.run(command, cwd=self.workspace, capture_output=True, text=True, timeout=20,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertNotEqual(failed.returncode, 0, failed.stderr)
        self.assertIn("opening dependency file", failed.stderr)
        alias = self.alias()
        self.assertLess(len(str(alias / relative)), 260)
        fixed = subprocess.run(command, cwd=alias, capture_output=True, text=True, timeout=20,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(fixed.returncode, 0, fixed.stderr)
        self.assertTrue(_io_path(self.workspace / relative).is_file())
        self.assertTrue((self.workspace / "probe.o").is_file())
        print(f"Native GCC ({gcc.name}): dependency path {len(str(self.workspace / relative))} chars fails; "
              f"{len(str(alias / relative))} chars succeeds.")



class MappedNetworkDriveCore(unittest.TestCase):
    """Run from a mapped network drive, the PlatformIO core keeps its drive letter."""

    SHARE = "\\\\natsuki\\mcu-flasher"

    def test_unc_store_is_spelled_through_its_drive_letter(self):
        with patch.object(windows, "_remote_drive_roots", return_value=[("N:\\", self.SHARE)]):
            self.assertEqual(windows._mapped_drive_form(self.SHARE + "\\src\\.platformio-mcu-gui"),
                             "N:\\src\\.platformio-mcu-gui")
            self.assertEqual(windows._mapped_drive_form(self.SHARE), "N:\\")

    def test_other_shares_and_local_paths_are_unchanged(self):
        with patch.object(windows, "_remote_drive_roots", return_value=[("N:\\", self.SHARE)]):
            other = "\\\\natsuki\\mcu-flasher-old\\src"
            self.assertEqual(windows._mapped_drive_form(other), other)
            self.assertEqual(windows._mapped_drive_form("C:\\Users\\Admin\\src"), "C:\\Users\\Admin\\src")

    def test_unmapped_share_is_unchanged(self):
        with patch.object(windows, "_remote_drive_roots", return_value=[]):
            self.assertEqual(windows._mapped_drive_form(self.SHARE + "\\src"), self.SHARE + "\\src")

    def test_core_alias_fallback_uses_the_drive_letter(self):
        with patch.object(windows.sys, "platform", "win32"), \
                patch.object(windows, "_remote_drive_roots", return_value=[("N:\\", self.SHARE)]), \
                patch.object(windows, "_mcuflasher_app_root", return_value=None):
            self.assertEqual(
                windows._short_platformio_core_alias(Path(self.SHARE + "\\src\\.platformio-mcu-gui")),
                str(Path("N:\\src\\.platformio-mcu-gui")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path,
                        help="Existing GCC executable inside this checkout's temp/ fixture tree")
    args, remaining = parser.parse_known_args()
    if args.compiler is not None:
        try:
            compiler = args.compiler.resolve(strict=True)
        except OSError as error:
            parser.error(f"Cannot resolve the fixture compiler: {error}")
        if not compiler.is_file() or not compiler.is_relative_to((ROOT / "temp").resolve()):
            parser.error("--compiler must select an existing file inside this checkout's temp/ fixture tree")
        WindowsBuildPaths.compiler = compiler
    unittest.main(argv=[sys.argv[0], *remaining], verbosity=2)
