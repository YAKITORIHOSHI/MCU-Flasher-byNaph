"""CMD directory quoting/ownership; native shell and owned SMB fixtures on Windows."""
from __future__ import annotations
from contextlib import ExitStack
import os
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from main.platforms import windows_terminal as terminal


class CmdDirectories(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        audit = ROOT / "temp/audit/cmd-directory"
        audit.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=audit)))
        self.stack.enter_context(patch.object(tempfile, "tempdir", str(self.root)))

    def directory(self, target):
        item = terminal.CmdProjectDirectory(target, "cmd.exe", {})
        self.addCleanup(item.close)
        return item

    def test_unc_path_is_environment_data_and_cmd_starts_locally(self):
        target = r"\\server\share\project %PATH% ! & ^ Unicode Ω"
        with patch.object(terminal, "_remote", return_value=None):
            item = self.directory(target)
        self.assertEqual(item.env["MCU_TERMINAL_CWD"], target)
        self.assertFalse(item.cwd.startswith("\\\\"))
        script = Path(item.argv[-1]).read_text()
        self.assertIn('pushd "%MCU_TERMINAL_CWD%"', script)
        self.assertIn("popd", script)
        self.assertNotIn(target, script)
        self.assertIn("/V:OFF", item.argv)

    def test_invalid_path_never_enters_a_command(self):
        for value in ('bad"path', "bad\npath", "bad\rpath", "bad\0path"):
            with self.assertRaises(ValueError):
                self.directory(value)

    def test_cleanup_releases_only_the_recorded_new_mapping_to_this_share(self):
        remote = self.stack.enter_context(patch.object(terminal, "_remote", return_value=None))
        cancel = Mock(return_value=0)
        self.stack.enter_context(patch.object(terminal.ctypes, "windll",
            SimpleNamespace(mpr=SimpleNamespace(WNetCancelConnection2W=cancel)), create=True))
        item = self.directory(r"\\server\share\project")
        item.record.write_text("Z:\n")
        remote.return_value = r"\\server\share"
        item.close()
        cancel.assert_called_once_with("Z:", 0, False)

    def test_cleanup_preserves_preexisting_and_reassigned_drives(self):
        remote = self.stack.enter_context(patch.object(terminal, "_remote", return_value=r"\\server\share"))
        cancel = Mock(return_value=0)
        self.stack.enter_context(patch.object(terminal.ctypes, "windll",
            SimpleNamespace(mpr=SimpleNamespace(WNetCancelConnection2W=cancel)), create=True))
        item = self.directory(r"\\server\share\project")
        item.record.write_text("Z:\n")
        item.close()
        remote.return_value = None
        other = self.directory(r"\\server\share\project")
        other.record.write_text("Y:\n")
        remote.return_value = r"\\other\share"
        other.close()
        cancel.assert_not_called()

    def test_terminal_and_assistant_share_one_mapping_across_five_launches(self):
        share = r"\\server\share"
        with patch.object(terminal, "_temporary_drive", return_value="Z:") as create, \
                patch.object(terminal, "_remote", return_value=share), \
                patch.object(terminal.ctypes, "windll", create=True) as native:
            cancel = native.mpr.WNetCancelConnection2W
            cancel.return_value = 0
            for cycle in range(5):
                terminal_owner = self.root / f"terminal-{cycle}"
                assistant_owner = self.root / f"assistant-{cycle}"
                terminal_owner.mkdir()
                assistant_owner.mkdir()
                shell = terminal.CmdNetworkDrive(terminal_owner, share + r"\project % ! &")
                assistant = terminal.CmdNetworkDrive(assistant_owner, share + r"\project % ! &")
                self.assertEqual(shell.acquire(), r"Z:\project % ! &")
                self.assertEqual(shell.acquire(), r"Z:\project % ! &")
                self.assertEqual(assistant.acquire(), r"Z:\project % ! &")
                self.assertEqual(create.call_count, cycle + 1)
                shell.release()
                terminal.release_owned_cmd_directories(assistant_owner)  # Simulate a forced helper stop.
                self.assertEqual(cancel.call_count, cycle)
                shell.release()
                self.assertEqual(cancel.call_count, cycle + 1)
            cancel.assert_called_with("Z:", 0, False)

    def test_app_on_a_mapped_share_starts_cmd_through_the_drive_letter(self):
        from main.platforms import windows as platform
        mapped = Mock(return_value=r"N:\core\.tmp\owner")
        with patch.object(platform, "_mapped_drive_form", mapped):
            self.assertEqual(terminal._local_directory(r"\\nas\mcu\core\.tmp\owner"),
                             Path(r"N:\core\.tmp\owner"))
            self.assertEqual(terminal._local_directory(r"\\?\UNC\nas\mcu\core\.tmp\owner"),
                             Path(r"N:\core\.tmp\owner"))
        mapped.assert_called_with(r"\\nas\mcu\core\.tmp\owner")
        with patch.object(platform, "_mapped_drive_form", side_effect=lambda value: value):
            self.assertIsNone(terminal._local_directory(r"\\raspberrypi\mcu\core\.tmp"))
        self.assertEqual(terminal._local_directory(r"C:\Users\Me"), Path(r"C:\Users\Me"))

    def test_app_on_an_unmapped_share_keeps_the_script_on_this_pc_and_cleans_it(self):
        owner = self.root / "owner on share"
        owner.mkdir()
        scratch = self.root / "local scratch"
        scratch.mkdir()
        with patch.object(terminal, "_local_directory", return_value=None), \
                patch.object(terminal, "_local_scratch", return_value=scratch), \
                patch.object(terminal, "_remote", return_value=None):
            item = terminal.CmdProjectDirectory(r"C:\Sketches\Blink", "cmd.exe", {}, owner=owner)
            self.assertEqual(item.root.parent, scratch)
            self.assertEqual(item.cwd, str(item.root))
            receipt = json.loads((item.receipt / "owner.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["local"], str(item.root))
            item.close()
            self.assertFalse(item.root.exists())
            self.assertEqual(list(owner.glob("mcu-cmd-*")), [])

            leaked = terminal.CmdProjectDirectory(r"C:\Sketches\Blink", "cmd.exe", {}, owner=owner)
            terminal.release_owned_cmd_directories(owner)  # A forced helper stop.
            self.assertFalse(leaked.root.exists())
            self.assertEqual(list(owner.glob("mcu-cmd-*")), [])

    def test_no_opencode_or_terminal_start_refuses_a_network_temp_folder(self):
        source = (ROOT / "main/platforms/windows_terminal.py").read_text(encoding="utf-8")
        self.assertNotIn("CMD needs a local temporary directory to open a network project", source)

    @unittest.skipUnless(sys.platform == "win32", "native CMD")
    def test_native_cmd_keeps_literal_local_directory(self):
        target = self.root / "project %PATH% ! & Ω"
        target.mkdir()
        self.run_native(str(target))

    def run_native(self, target):
        executable = str(Path(os.environ["SystemRoot"]) / "System32/cmd.exe")
        item = terminal.CmdProjectDirectory(target, executable, os.environ)
        probe = self.root / "cwd_probe.py"
        probe.write_text('import json, os\nprint("MCU_CMD_DIRECTORY:" + json.dumps(os.getcwd(), ensure_ascii=True))\n')
        item.env.update(MCU_TEST_PYTHON=sys.executable, MCU_TEST_CWD_PROBE=str(probe))
        try:
            result = subprocess.run(item.argv, cwd=item.cwd, env=item.env,
                input='"%MCU_TEST_PYTHON%" -B "%MCU_TEST_CWD_PROBE%"\nexit\n', capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=0x08000000)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("UNC paths are not supported", result.stdout + result.stderr)
            lines = [line.removeprefix("MCU_CMD_DIRECTORY:") for line in result.stdout.splitlines()
                     if line.startswith("MCU_CMD_DIRECTORY:")]
            self.assertEqual(len(lines), 1, result.stdout)
            self.assertEqual(os.path.normcase(json.loads(lines[0])), os.path.normcase(target))
        finally:
            item.close()

    @unittest.skipUnless(sys.platform == "win32" and os.environ.get("CI") == "true", "owned Windows CI SMB share")
    def test_native_cmd_enters_and_releases_owned_unc_share(self):
        target = self.root / "network project"
        target.mkdir()
        share = "MCUFixture" + uuid.uuid4().hex[:12]
        created = subprocess.run(["net", "share", f"{share}={target}"], capture_output=True, timeout=15)
        if created.returncode:
            self.skipTest("Runner cannot create the owned SMB fixture")
        try:
            # A literal child command proves that CMD reads this share.
            (target / "MCU_SHARE_MARKER").write_text("fixture")
            executable = str(Path(os.environ["SystemRoot"]) / "System32/cmd.exe")
            item = terminal.CmdProjectDirectory(f"\\\\localhost\\{share}", executable, os.environ)
            try:
                result = subprocess.run(item.argv, cwd=item.cwd, env=item.env,
                    input="dir /b MCU_SHARE_MARKER\nexit\n", capture_output=True,
                    text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=0x08000000)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("MCU_SHARE_MARKER", [line.strip() for line in result.stdout.splitlines()])
                self.assertNotIn("UNC paths are not supported", result.stdout + result.stderr)
                drive = item.record.read_text().strip()
                self.assertIsNone(terminal._remote(drive), "Normal CMD exit leaked its pushd drive")
            finally:
                item.close()
        finally:
            subprocess.run(["net", "share", share, "/delete", "/y"], capture_output=True, timeout=15, check=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
