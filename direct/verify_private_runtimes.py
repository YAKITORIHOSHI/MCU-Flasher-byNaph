#!/usr/bin/env python3
"""Isolated host-runtime selection and native Windows relocation checks.

All writable fixtures stay in temp/. Never install Python, launch Bootstrap,
touch live settings, or open hardware from this verifier.
"""
from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.modules import private_python_guard as guard


class PrivateRuntimeChecks(unittest.TestCase):
    def setUp(self):
        parent = ROOT / "temp/audit/private-runtimes"
        parent.mkdir(parents=True, exist_ok=True)
        fixture = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.windows = self.root / "src/_python"
        self.env = self.root / "env"
        self.linux = self.root / ".venv-linux"
        self.scope = ExitStack()
        self.addCleanup(self.scope.close)
        for name, value in (("_PROJECT_ROOT", self.root), ("PRIVATE_PYTHON_DIR", self.windows),
                            ("ENV_PYTHON_DIR", self.env), ("LINUX_ENV_DIR", self.linux)):
            self.scope.enter_context(patch.object(guard, name, value))

    def write(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture; never execute")
        return path

    def test_linux_identity_uses_only_its_native_environment(self):
        with patch.object(guard.sys, "platform", "linux"), patch.object(guard.sys, "base_prefix", "/usr"):
            for prefix, accepted in ((self.linux, True), (self.env, False), (self.windows, False)):
                with patch.object(guard.sys, "prefix", str(prefix)):
                    self.assertEqual(guard.is_running_private_python(), accepted)

    def test_windows_identity_rejects_linux_and_external_python(self):
        with patch.object(guard.sys, "platform", "win32"):
            for exe, accepted in ((self.windows / "python.exe", True),
                                  (self.env / "Scripts/python.exe", True),
                                  (self.linux / "bin/python", False),
                                  (self.root / "external/python.exe", False)):
                with patch.object(guard.sys, "executable", str(exe)):
                    self.assertEqual(guard.is_running_private_python(), accepted)

    def test_linux_does_not_borrow_windows_env_when_native_runtime_is_missing(self):
        self.write(self.env / "bin/python")
        self.write(self.windows / "python.exe")
        with patch.object(guard.sys, "platform", "linux"), patch.object(guard.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "runtime is missing or damaged.*setup repairs it"):
                guard.get_private_python_exe(allow_repair=True)
            run.assert_not_called()

    def test_linux_selects_native_python_with_foreign_resources_present(self):
        native = self.write(self.linux / "bin/python")
        self.write(self.windows / "python.exe")
        self.write(self.env / "Scripts/python.exe")
        with patch.object(guard.sys, "platform", "linux"), \
                patch.object(guard.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(guard.get_private_python_exe(), native)
            self.assertEqual(run.call_args.args[0][0], str(native))
            self.assertIn("-I", run.call_args.args[0])

    def test_windows_missing_runtime_never_selects_linux(self):
        self.write(self.linux / "bin/python")
        with patch.object(guard.sys, "platform", "win32"), patch.object(guard.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "Windows private Python"):
                guard.get_private_python_exe()
            run.assert_not_called()

    def test_windows_checks_private_python_in_isolated_mode(self):
        private = self.write(self.windows / "python.exe")
        with patch.object(guard.sys, "platform", "win32"), \
                patch.object(guard.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                patch.object(guard.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(guard.get_private_python_exe(), private)
            self.assertEqual(run.call_args.args[0][0], str(private))
            self.assertIn("-I", run.call_args.args[0])

    def test_windows_runtime_is_restored_from_the_committed_copy_with_its_packages(self):
        source = self.root / "src/python-runtime"
        for name in ("python.exe", "python314.dll", "python314._pth", "Lib/os.pyc"):
            self.write(source / name)
        for name in ("python.exe", "python314.dll", "DLLs/_ssl.pyd", "Lib/site-packages/serial/__init__.py",
                     "Scripts/pip.exe"):
            self.write(self.windows / name)  # The full Python earlier copies installed.
        with patch.object(guard, "RUNTIME_SOURCE", source), patch.object(guard.sys, "platform", "win32"), \
                patch.object(guard.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                patch.object(guard.subprocess, "run", return_value=SimpleNamespace(returncode=1)) as run:
            self.assertFalse(guard.restore_private_runtime(self.windows))
            self.assertTrue((self.windows / "DLLs/_ssl.pyd").is_file(), "A copy that does not run is rolled back")
            self.assertEqual(run.call_args.args[0][0], str(self.windows / "python.exe"))
            run.return_value = SimpleNamespace(returncode=0)
            self.assertTrue(guard.restore_private_runtime(self.windows))
        self.assertTrue((self.windows / "python314._pth").is_file())
        self.assertFalse((self.windows / "DLLs").exists())
        self.assertTrue((self.windows / "Lib/site-packages/serial/__init__.py").is_file(), "Packages stay")
        self.assertTrue((self.windows / "Scripts/pip.exe").is_file())
        previous, = self.root.glob("src/_python.previous-*")
        self.assertTrue((previous / "DLLs/_ssl.pyd").is_file(), "Bootstrap deletes the old copy once it runs")
        self.assertFalse(list(source.glob("Lib/site-packages")), "The committed copy is never changed")

    @unittest.skipUnless(sys.platform == "win32", "Native Windows Script Host required")
    def test_native_windows_moved_venv_and_contaminated_environment(self):
        # Execute the production WSH environment setup and helper definitions,
        # with no app launch, CPU-policy bypass or live runtime installation.
        source = (ROOT / "direct/windows/run.vbs").read_text(encoding="utf-8-sig")
        environment_setup = source.split("' Bootstrap may", 1)[1].split("' Reject unsupported", 1)[0]
        environment_setup = "' Bootstrap may" + environment_setup
        helpers = []
        # A MsgBox waits forever in a session nobody can click in, so report through stdout:
        # a gap in this script then fails with its message rather than timing out.
        environment_setup = environment_setup.replace("MsgBox ", "WScript.Echo ")
        environment_setup = environment_setup.replace(', vbCritical, "MCU Flasher"', "")
        for name, kind in (("IsPythonExeValid", "Function"), ("RepairVenvInPlace", "Sub"),
                           ("ReadLauncherArguments", "Function"),
                           ("ClearLauncherArgumentPayload", "Sub")):
            pattern = rf"^{kind} {name}\(.*?^End {kind}"
            helpers.append(re.search(pattern, source, re.M | re.S).group())
        clean = os.environ.copy()
        for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE"):
            clean.pop(name, None)
        subprocess.run([sys.executable, "-I", "-B", "-m", "venv", str(self.env)],
                       env=clean, check=True, timeout=90, capture_output=True)
        config = self.env / "pyvenv.cfg"
        text = config.read_text()
        text = re.sub(r"^home\s*=.*$", "home = Z:/missing-old-copy", text, flags=re.M)
        text = re.sub(r"^executable\s*=.*$", "executable = Z:/missing-old-copy/python.exe", text, flags=re.M)
        config.write_text(text)
        base = Path(sys.base_prefix) / "python.exe"
        env_python = self.env / "Scripts/python.exe"
        def literal(value):
            return '"' + str(value).replace('"', '""') + '"'
        script = self.root / "relocation.vbs"
        script.write_text('\n'.join([
            'Dim fso, shell',
            'Set fso = CreateObject("Scripting.FileSystemObject")',
            'Set shell = CreateObject("WScript.Shell")', environment_setup, *helpers,
            f'If Not IsPythonExeValid({literal(base)}) Then WScript.Quit 10',
            f'RepairVenvInPlace {literal(self.env)}, {literal(base)}',
            f'If Not IsPythonExeValid({literal(env_python)}) Then WScript.Quit 11',
            'WScript.Echo "Native Windows runtime and moved env: OK"',
        ]), encoding="utf-8")
        contaminated = dict(clean, PYTHONHOME=str(self.linux), PYTHONPATH=str(self.linux))
        result = subprocess.run(["cscript.exe", "//nologo", str(script)], env=contaminated,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(str(base.parent), config.read_text())
        print(result.stdout.strip())


if __name__ == "__main__":
    unittest.main(verbosity=2)
