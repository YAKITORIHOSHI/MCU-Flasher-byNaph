#!/usr/bin/env python3
"""Hardware-free Ubuntu launcher checks; setup, GUI and user registration are mocked."""
from __future__ import annotations

import json
import ast
import ctypes
import ctypes.util
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import quote
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from direct.ubuntu import launch, install_desktop, preflight
from src.modules import ubuntu_architecture
from src.modules import platform_runtime
# These checks run on the real account: its data never moves into this checkout.
platform_runtime.reclaim_outside_data = lambda report=None: None


class FirstLaunchPackagingChecks(unittest.TestCase):
    def test_linux_icon_reuses_exact_existing_256_pixel_png_artwork(self):
        ico = (ROOT / "src/assets/mcu_icon.ico").read_bytes()
        embedded = []
        for index in range(struct.unpack_from("<H", ico, 4)[0]):
            width, height, _, _, _, _, size, offset = struct.unpack_from("<BBBBHHII", ico, 6 + 16 * index)
            if (width or 256, height or 256) == (256, 256):
                embedded.append(ico[offset:offset + size])
        png = (ROOT / "src/assets/mcu_icon.png").read_bytes()
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn(png, embedded)

    def test_shipped_launchers_are_distinct_native_64_bit_executables(self):
        for name, machine, other_machine in (("LAUNCHER/UBUNTU", "x86_64", "aarch64"),
                                             ("LAUNCHER/UBUNTU_ARM64", "aarch64", "x86_64")):
            with self.subTest(launcher=name):
                launcher = ROOT / name
                self.assertTrue(ubuntu_architecture.elf_matches_host(launcher, machine))
                self.assertFalse(ubuntu_architecture.elf_matches_host(launcher, other_machine))
                header = launcher.read_bytes()[:20]
                self.assertIn(int.from_bytes(header[16:18], "little"), (2, 3))
                if os.name != "nt":
                    self.assertTrue(os.access(launcher, os.X_OK))

    def test_clean_checkout_copy_does_not_require_or_inherit_generated_guidance(self):
        tree = ast.parse((ROOT / "direct/verify_ubuntu_first_run.py").read_text(encoding="utf-8"))
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_copy_source")
        home_helper = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_home_isolation")
        scratch = ROOT / "temp/audit/ubuntu-launcher"
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as temporary:
            source = Path(temporary) / "source"
            for relative in ("main", "direct", "src/modules", "src/editor", "src/assets", "src/fonts", "src/dbs", "LAUNCHER"):
                (source / relative).mkdir(parents=True, exist_ok=True)
            for name in ("LAUNCHER/UBUNTU", "mcu_flash_gui.py", "README.md"):
                (source / name).write_text("fixture", encoding="utf-8")
            for name in ("verify_runtime.py", "verify_target_resolution.py"):
                (source / "direct" / name).write_text('sys.path.insert(0, str(ROOT))\n', encoding="utf-8")
            native_sources = ("direct/ubuntu/architecture_guard.sh", "direct/ubuntu/arm_qt5.py",
                              "direct/ubuntu/runtime_architecture.py", "src/modules/ubuntu_architecture.py")
            for relative in native_sources:
                path = source / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("native ARM64 support fixture\n", encoding="utf-8")
            (source / "src/dbs/bootstrap_config.json").write_text('{"live settings":true}\n', encoding="utf-8")
            (source / "main/mcu_flash_gui.py").write_text(
                'from main.web_bridge import MCUWebBackendAPI\n'
                'def launch():\n        window.show()\n', encoding="utf-8")
            scope = {"ROOT": source, "Path": Path, "shutil": shutil,
                     "HOME_ISOLATION": "# isolated home\n", "GUI_SERIAL_ISOLATION": "# isolated serial\n",
                     "GUI_SMOKE": "        # isolated smoke\n"}
            exec(compile(ast.Module(body=[home_helper, function], type_ignores=[]), "<first-launch-copy>", "exec"), scope)
            for has_guidance, has_arm64 in ((False, False), (True, True)):
                with self.subTest(local_guidance_present=has_guidance, arm64_present=has_arm64):
                    if has_guidance:
                        (source / "AGENTS.md").write_text("Local hardware/settings fixture", encoding="utf-8")
                    if has_arm64:
                        (source / "LAUNCHER/UBUNTU_ARM64").write_bytes(b"ARM64 executable fixture")
                    destination = Path(temporary) / ("with-guidance" if has_guidance else "clean-checkout")
                    scope["_copy_source"](destination)
                    self.assertTrue((destination / "LAUNCHER/UBUNTU").is_file())
                    self.assertEqual((destination / "LAUNCHER/UBUNTU_ARM64").exists(), has_arm64)
                    if has_arm64:
                        self.assertEqual((destination / "LAUNCHER/UBUNTU_ARM64").read_bytes(),
                                         (source / "LAUNCHER/UBUNTU_ARM64").read_bytes())
                    self.assertFalse((destination / "AGENTS.md").exists())
                    self.assertFalse((destination / "src/dbs/bootstrap_config.json").exists())
                    for relative in native_sources:
                        self.assertEqual((destination / relative).read_bytes(), (source / relative).read_bytes())
                    self.assertIn("isolated home", (destination / "src/__init__.py").read_text())


class LaunchEnvironmentChecks(unittest.TestCase):
    def test_foreign_interpreter_hints_cannot_override_platformio_children(self):
        from platformio.proc import get_pythonexe_path

        values = {"PYTHONHOME": "C:/Python", "PYTHONPATH": "foreign", "QT_PLUGIN_PATH": "Qt5",
                  "PYTHONEXEPATH": "C:/copied/python.exe", "PIO_PYTHON_EXE": "C:/copied/python.exe",
                  "PLATFORMIO_PYTHON_EXE": "C:/copied/python.exe", "PLATFORMIO_PENV_DIR": "C:/copied/penv",
                  "MCU_FLASHER_WORKSPACE_RUNTIME": "1", "PIP_NO_INDEX": "1", "PATH": "custom-cli-path"}
        with patch.dict(os.environ, values):
            # Exercise PlatformIO's actual interpreter selector, which otherwise
            # trusts PYTHONEXEPATH even when invoked by the native private Python.
            self.assertEqual(get_pythonexe_path(), values["PYTHONEXEPATH"])
            env = launch.clean_environment()
        self.assertEqual(env["PATH"], "custom-cli-path")
        for key in values.keys() - {"PATH"}:
            self.assertNotIn(key, env)
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(get_pythonexe_path(), os.path.normpath(sys.executable))
        self.assertEqual(env["PYTHONNOUSERSITE"], "1")


@unittest.skipUnless(sys.platform.startswith("linux"), "Native Bash architecture fixtures")
class ArchitectureEntryChecks(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        audit = ROOT / "temp/audit/ubuntu-launcher"
        audit.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=audit)))
        self.folder = self.root / "direct/ubuntu"
        self.folder.mkdir(parents=True)
        for name in ("run.sh", "build_launcher.sh", "architecture_guard.sh"):
            shutil.copy2(ROOT / "direct/ubuntu" / name, self.folder / name)
        (self.folder / "release_guard.sh").write_text(
            "require_supported_ubuntu() { return 0; }\n", encoding="utf-8")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = {**os.environ, "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", "")}

    def architecture(self, machine: str, bits: str = "64"):
        (self.bin / "uname").write_text(
            '#!/bin/bash\nif [[ "$1" == -s ]]; then printf Linux; else printf "%s" '
            + machine + '; fi\n', encoding="utf-8")
        (self.bin / "getconf").write_text('#!/bin/bash\nprintf "%s" ' + bits + '\n', encoding="utf-8")
        for name in ("uname", "getconf"):
            (self.bin / name).chmod(0o755)

    def run_script(self, name: str, *arguments: str):
        return subprocess.run(["/bin/bash", str(self.folder / name), *arguments],
                              env=self.env, capture_output=True, text=True, timeout=10)

    def test_amd64_arm64_and_aliases_reach_same_python_dispatch_with_literal_arguments(self):
        recorder = self.root / "python"
        recorder.write_text('#!/bin/bash\nexec /usr/bin/python3 -c '
                            "'import json,sys; print(json.dumps(sys.argv[1:]))' \"$@\"\n", encoding="utf-8")
        recorder.chmod(0o755)
        runner = self.folder / "run.sh"
        runner.write_text(runner.read_text().replace("/usr/bin/python3", shlex.quote(str(recorder))), encoding="utf-8")
        arguments = ["--project", 'Sketch Ω $(touch NEVER) "quoted"', "--check"]
        for machine in ("x86_64", "amd64", "aarch64", "arm64"):
            with self.subTest(machine=machine):
                self.architecture(machine)
                result = self.run_script("run.sh", *arguments)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), ["-B", str(self.folder / "launch.py"), *arguments])
        self.assertFalse((self.root / "NEVER").exists())

    def test_unsupported_or_32_bit_userspace_never_reaches_python_or_compiler(self):
        for machine, bits in (("armv7l", "32"), ("aarch64", "32"), ("riscv64", "64"), ("x86_64", "unknown")):
            with self.subTest(machine=machine, bits=bits):
                self.architecture(machine, bits)
                for name in ("run.sh", "build_launcher.sh"):
                    result = self.run_script(name, "--check")
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("64-bit Ubuntu", result.stderr)
                self.assertFalse((self.root / "--check").exists())

    def test_native_build_selects_host_filename_and_preserves_windows_entries(self):
        protected = {"MCU_Flasher.exe": b"MZ Windows launcher\n",
                     "direct/windows/run.vbs": b"Windows launcher fixture\r\n"}
        for name, contents in protected.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents)
        compiler = self.bin / "cc"
        compiler.write_text('#!/bin/bash\nwhile (( $# > 0 )); do\n'
                            '  if [[ "$1" == -o ]]; then shift; printf native-fixture > "$1"; exit 0; fi\n'
                            '  shift\ndone\nexit 9\n', encoding="utf-8")
        compiler.chmod(0o755)
        self.env["CC"] = str(compiler)
        for machine, architecture in (("x86_64", "amd64"), ("aarch64", "arm64")):
            with self.subTest(machine=machine):
                self.architecture(machine)
                result = self.run_script("build_launcher.sh")
                self.assertEqual(result.returncode, 0, result.stderr)
                expected = "MCU_Flasher" if architecture == "amd64" else "MCU_Flasher-arm64"
                self.assertEqual((self.root / expected).read_bytes(), b"native-fixture")
                for name, contents in protected.items():
                    self.assertEqual((self.root / name).read_bytes(), contents)
                # An ARM user may intentionally rebuild the root name locally.
                explicit = self.run_script("build_launcher.sh", str(self.root / "MCU_Flasher"))
                self.assertEqual(explicit.returncode, 0, explicit.stderr)
                self.assertEqual((self.root / "MCU_Flasher").read_bytes(), b"native-fixture")
                result = self.run_script("build_launcher.sh", str(self.root / "MCU_Flasher.exe"))
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual((self.root / "MCU_Flasher.exe").read_bytes(), protected["MCU_Flasher.exe"])

    def test_native_build_rejects_windows_output_aliases_and_preserves_previous_binary_on_failure(self):
        self.architecture("x86_64")
        windows = self.root / "MCU_Flasher.exe"
        windows.write_bytes(b"MZ Windows fixture")
        alias = self.root / "windows-alias"
        alias.symlink_to(windows)
        hard_link = self.root / "windows-hard-link"
        hard_link.hardlink_to(windows)
        for output in (self.root / "other.EXE", alias, hard_link):
            with self.subTest(output=output.name):
                result = self.run_script("build_launcher.sh", str(output))
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("Windows executables must remain unchanged", result.stderr)
                self.assertEqual(windows.read_bytes(), b"MZ Windows fixture")
        compiler = self.bin / "failing-cc"
        compiler.write_text("#!/bin/bash\nexit 19\n", encoding="utf-8")
        compiler.chmod(0o755)
        self.env["CC"] = str(compiler)
        previous = self.root / "MCU_Flasher"
        previous.write_bytes(b"previous native binary")
        result = self.run_script("build_launcher.sh")
        self.assertEqual(result.returncode, 19, result.stderr)
        self.assertEqual(previous.read_bytes(), b"previous native binary")
        self.assertEqual(list(self.root.glob(".mcu-launcher-build.*")), [])


def desktop_command(text: str, *, action: bool = False) -> list[str]:
    """Decode string/Exec quoting and literal percent escapes, leaving %k alone."""
    values = [line.removeprefix("Exec=") for line in text.splitlines() if line.startswith("Exec=")]
    value = values[1 if action else 0]
    escapes = {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}
    value = re.sub(r"\\([sntr\\])", lambda match: escapes[match.group(1)], value)
    arguments = []
    current = []
    quoted = False
    index = 0
    while index < len(value):
        char = value[index]
        if char == '"':
            quoted = not quoted
        elif quoted and char == "\\" and index + 1 < len(value) and value[index + 1] in '\\"`$':
            index += 1
            current.append(value[index])
        elif not quoted and char.isspace():
            if current:
                arguments.append("".join(current))
                current = []
        else:
            current.append(char)
        index += 1
    if quoted:
        raise ValueError("Unclosed desktop Exec argument")
    if current:
        arguments.append("".join(current))
    return [argument.replace("%%", "%") for argument in arguments]


class ShortcutChecks(unittest.TestCase):
    """Portable shortcut source/argument checks also run on the Windows host."""

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        audit = ROOT / "temp/audit/ubuntu-launcher"
        audit.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=audit)))
        self.bash = shutil.which("bash")
        if not self.bash and os.name == "nt":
            git = shutil.which("git")
            candidate = Path(git).parent.parent / "bin/bash.exe" if git else None
            if candidate is not None and candidate.is_file():
                self.bash = str(candidate)

    @staticmethod
    def shell_path(path):
        path = Path(path)
        if os.name == "nt":
            return "/" + path.drive.rstrip(":").lower() + path.as_posix()[2:]
        return str(path)

    def execute_portable(self, location=None, *, arguments=()):
        if not self.bash:
            self.skipTest("Native Bash or installed Git Bash is unavailable")
        command = desktop_command(install_desktop.desktop_entry(Path("/old/location"), portable=True))
        self.assertEqual(command[:2], ["/bin/bash", "-c"])
        self.assertEqual(command[2], install_desktop.PORTABLE_LAUNCH_CODE)
        self.assertEqual(command[3:], ["mcu-flasher", "%k"])
        env = os.environ.copy()
        env.pop("BASH_ENV", None)
        env.pop("ENV", None)
        # The dispatcher must reach the existing shell Bootstrap rescue without
        # finding Python (or any other command) through the account's PATH.
        env.update(PATH="", PYTHONHOME="missing-foreign-python", PYTHONPATH="missing-foreign-packages")
        return subprocess.run([self.bash, *command[1:4], *([location] if location is not None else []), *arguments],
                              cwd=self.root, env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=10, check=False)

    def launched_arguments(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.split("\0")[:-1]

    def fixture(self, name="Moved Ubuntu Ω %folder $cash `literal` & (safe)"):
        folder = self.root / name
        (folder / "direct/ubuntu").mkdir(parents=True)
        (folder / "direct/ubuntu/run.sh").write_text('printf \'%s\\0\' "$0" "$@"\n', encoding="utf-8")
        return folder

    def test_portable_shortcut_resolves_moved_folder_with_literal_path_characters(self):
        folder = self.fixture()
        child = self.execute_portable(self.shell_path(folder / "MCU Flasher.desktop"))
        self.assertEqual(self.launched_arguments(child), [self.shell_path(folder / "direct/ubuntu/run.sh"), "--desktop"])
        text = install_desktop.desktop_entry(Path("/old/location"), portable=True)
        self.assertNotIn("/old/location", text)
        self.assertNotIn("Path=", text)

    def test_dispatcher_reaches_shell_bootstrap_without_system_python(self):
        folder = self.fixture()
        # Both URI and filename dispatch use only Bash builtins before run.sh.
        self.assertNotIn("python", install_desktop.PORTABLE_LAUNCH_CODE.lower())
        uri = "file://" + quote(self.shell_path(folder / "MCU Flasher.desktop"))
        result = self.execute_portable(uri, arguments=["--repair"])
        self.assertEqual(self.launched_arguments(result), [self.shell_path(folder / "direct/ubuntu/run.sh"), "--desktop", "--repair"])

    def test_portable_shortcut_accepts_local_uri_and_decodes_percent_only_once(self):
        folder = self.fixture("Ubuntu Ω spaces %20 %k $cash `literal`")
        uri = "file://" + quote(self.shell_path(folder / "MCU Flasher.desktop"))
        child = self.execute_portable(uri)
        self.assertEqual(self.launched_arguments(child)[0], self.shell_path(folder / "direct/ubuntu/run.sh"))

    @unittest.skipIf(os.name == "nt", "Quoted filenames require native Linux")
    def test_portable_shortcut_preserves_quotes_and_shell_syntax_in_linux_filename(self):
        folder = self.fixture('Moved Ubuntu Ω %k $cash `literal` "quoted" $(touch NEVER)')
        child = self.execute_portable(self.shell_path(folder / "MCU Flasher.desktop"))
        self.assertEqual(self.launched_arguments(child), [self.shell_path(folder / "direct/ubuntu/run.sh"), "--desktop"])
        self.assertFalse((self.root / "NEVER").exists())

    def test_portable_shortcut_accepts_explicit_localhost_uri(self):
        folder = self.fixture()
        uri = "file://localhost" + quote(self.shell_path(folder / "MCU Flasher.desktop"))
        child = self.execute_portable(uri)
        self.assertEqual(self.launched_arguments(child)[0], self.shell_path(folder / "direct/ubuntu/run.sh"))

    def test_portable_shortcut_forwards_repair_and_literal_project_arguments(self):
        folder = self.fixture()
        args = ["--repair", "--project", 'Sketch Ω $(touch NEVER) "quotes"', "--new-window"]
        child = self.execute_portable(self.shell_path(folder / "MCU Flasher.desktop"), arguments=args)
        self.assertEqual(self.launched_arguments(child), [self.shell_path(folder / "direct/ubuntu/run.sh"), "--desktop", *args])
        repair = desktop_command(install_desktop.desktop_entry(self.root, portable=True), action=True)
        self.assertEqual(repair[3:], ["mcu-flasher", "%k", "--repair"])
        self.assertFalse((self.root / "NEVER").exists())

    def test_unknown_missing_relative_or_remote_shortcut_location_never_executes(self):
        for location in (None, "", "--repair", "shortcut.desktop", "file://remote-host/home/user/MCU.desktop",
                         "file://[malformed/MCU.desktop", "file:///tmp/MCU.desktop?query", "file:///tmp/MCU.desktop#fragment",
                         "file:///tmp/%00/MCU.desktop", "file:///tmp/%GG/MCU.desktop", "file:///tmp/%/MCU.desktop"):
            with self.subTest(location=location):
                result = self.execute_portable(location)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("cannot locate its application folder", result.stderr)

    def test_missing_application_script_never_executes(self):
        result = self.execute_portable(self.shell_path(self.root / "MCU Flasher.desktop"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("Keep this shortcut beside", result.stderr)

    def test_installer_creates_distinct_portable_folder_and_fixed_menu_shortcuts(self):
        (self.root / "direct/ubuntu").mkdir(parents=True)
        (self.root / "direct/ubuntu/run.sh").write_text("fixture", encoding="utf-8")
        (self.root / "src/assets").mkdir(parents=True)
        icon = (ROOT / "src/assets/mcu_icon.png").read_bytes()
        (self.root / "src/assets/mcu_icon.png").write_bytes(icon)
        data_home = self.root / "local-data"
        with patch.object(install_desktop, "ROOT", self.root), \
                patch.dict(os.environ, {"XDG_DATA_HOME": str(data_home)}):
            self.assertEqual(install_desktop.main(["--install"]), 0)
        local = (self.root / "MCU Flasher.desktop").read_text(encoding="utf-8")
        registered = (data_home / "applications/mcu-flasher.desktop").read_text(encoding="utf-8")
        self.assertEqual(desktop_command(local)[3:], ["mcu-flasher", "%k"])
        self.assertEqual(desktop_command(registered), ["/bin/bash", str(self.root / "direct/ubuntu/run.sh"), "--desktop"])
        self.assertNotIn("%k", registered)
        self.assertNotIn("MCU_Flasher\"", registered)
        for text in (local, registered):
            self.assertIn("Icon=mcu-flasher\n", text)
            self.assertIn("StartupWMClass=MCU Flasher by Naph\n", text)
            self.assertNotIn("mcu_icon.ico", text)
        self.assertEqual((data_home / "icons/hicolor/256x256/apps/mcu-flasher.png").read_bytes(), icon)

    def test_folder_only_registration_keeps_icon_after_relocation_and_skips_unchanged_writes(self):
        folder = self.fixture()
        (folder / "src/assets").mkdir(parents=True)
        shutil.copy2(ROOT / "src/assets/mcu_icon.png", folder / "src/assets/mcu_icon.png")
        data_home = self.root / "local-data"
        with patch.object(install_desktop, "ROOT", folder), \
                patch.dict(os.environ, {"XDG_DATA_HOME": str(data_home)}):
            self.assertEqual(install_desktop.main([]), 0)
            # A repeat registration needs no writable open for existing bytes.
            with patch.object(Path, "write_bytes", side_effect=AssertionError("Unchanged registration wrote bytes")):
                self.assertEqual(install_desktop.main([]), 0)
        icon = data_home / "icons/hicolor/256x256/apps/mcu-flasher.png"
        before = icon.read_bytes()
        moved = self.root / "relocated application"
        folder.rename(moved)
        self.assertIn("Icon=mcu-flasher\n", (moved / "MCU Flasher.desktop").read_text())
        self.assertEqual(icon.read_bytes(), before)
        self.assertFalse((data_home / "applications").exists())

    def test_shortcut_registration_refuses_relative_data_home_or_missing_icon_before_writes(self):
        folder = self.fixture()
        for arguments in ([], ["--install"]):
            with self.subTest(arguments=arguments), patch.object(install_desktop, "ROOT", folder), \
                    patch.object(install_desktop, "write_if_changed") as write:
                with patch.dict(os.environ, {"XDG_DATA_HOME": "relative-data"}), \
                        self.assertRaises(SystemExit) as stopped:
                    install_desktop.main(arguments)
                self.assertEqual(stopped.exception.code, 2)
                with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root / "local-data")}):
                    self.assertEqual(install_desktop.main(arguments), 1)
                write.assert_not_called()

    def test_shortcut_registration_reports_failed_icon_write(self):
        folder = self.fixture()
        (folder / "src/assets").mkdir(parents=True)
        shutil.copy2(ROOT / "src/assets/mcu_icon.png", folder / "src/assets/mcu_icon.png")
        with patch.object(install_desktop, "ROOT", folder), \
                patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root / "local-data")}), \
                patch.object(install_desktop, "write_if_changed", side_effect=PermissionError("fixture write denied")), \
                patch("sys.stderr.write") as error:
            self.assertEqual(install_desktop.main(["--install"]), 1)
        self.assertIn("fixture write denied", "".join(call.args[0] for call in error.call_args_list))
        self.assertFalse((folder / "MCU Flasher.desktop").exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Native Qt icon theme lookup")
    def test_registered_icon_resolves_in_qt_and_matches_running_app_identity(self):
        folder = self.fixture()
        (folder / "src/assets").mkdir(parents=True)
        shutil.copy2(ROOT / "src/assets/mcu_icon.png", folder / "src/assets/mcu_icon.png")
        data_home = self.root / "local-data"
        with patch.object(install_desktop, "ROOT", folder), \
                patch.dict(os.environ, {"XDG_DATA_HOME": str(data_home)}):
            self.assertEqual(install_desktop.main(["--install"]), 0)
        # Run Qt in a fresh process with an isolated account. Execute only the
        # actual startup identity statements, never import the app or services.
        code = '''import ast, json, sys
from pathlib import Path
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon, QImage
from PySide6.QtCore import QStandardPaths
app = QApplication(["mcu_flash_gui.py"])
tree = ast.parse(Path(sys.argv[1]).read_text(encoding="utf-8"))
startup = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
identity = [node for node in ast.walk(startup) if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute)
            and isinstance(node.value.func.value, ast.Name) and node.value.func.value.id == "app"
            and node.value.func.attr in ("setApplicationName", "setDesktopFileName")]
exec(compile(ast.Module(body=identity, type_ignores=[]), "<startup-identity>", "exec"))
# The offscreen plugin has no desktop platform theme. Supply the standard XDG
# icon search roots rather than asserting that a headless plugin discovers them.
QIcon.setThemeSearchPaths([str(Path(path) / "icons") for path in QStandardPaths.standardLocations(QStandardPaths.StandardLocation.GenericDataLocation)])
QIcon.setThemeName("hicolor")
icon = QIcon.fromTheme("mcu-flasher")
assert not icon.isNull(), QIcon.themeSearchPaths()
format = QImage.Format.Format_ARGB32_Premultiplied
assert icon.pixmap(256, 256).toImage().convertToFormat(format) == QImage(sys.argv[2]).convertToFormat(format)
print(json.dumps({"desktopFileName": app.desktopFileName(), "windowClass": app.applicationName(), "icon": icon.name()}))
'''
        env = {**os.environ, "HOME": str(self.root), "XDG_DATA_HOME": str(data_home),
               "XDG_CONFIG_HOME": str(self.root / "config"), "XDG_CACHE_HOME": str(self.root / "cache"),
               "XDG_DATA_DIRS": "/usr/local/share:/usr/share", "QT_QPA_PLATFORM": "offscreen",
               "QT_SCALE_FACTOR": "1", "QT_SCREEN_SCALE_FACTORS": "1", "QT_QPA_PLATFORMTHEME": ""}
        result = subprocess.run([sys.executable, "-B", "-c", code, str(ROOT / "main/mcu_flash_gui.py"),
                                 str(ROOT / "src/assets/mcu_icon.png")], env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"desktopFileName": "mcu-flasher",
                         "windowClass": "MCU Flasher by Naph", "icon": "mcu-flasher"})


@unittest.skipUnless(sys.platform.startswith("linux"), "Native Ubuntu launcher")
class LauncherChecks(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        audit = ROOT / "temp/audit/ubuntu-launcher"
        audit.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=audit)))
        self.stack.enter_context(patch.object(launch, "ROOT", self.root))
        self.stack.enter_context(patch.object(launch, "persistent_setup_root", return_value=self.root))
        # Never hand a fixture launch to this account's real installation or open a real window.
        self.stack.enter_context(patch.object(launch, "owned_installation_elsewhere", return_value=None))
        self.stack.enter_context(patch.object(launch.BootstrapWindow, "open", return_value=None))
        self.stack.enter_context(patch.object(launch.BootstrapWindow, "adopt", return_value=None))
        self.stack.enter_context(patch("src.modules.app_update.restore_missing_programs", return_value=""))
        self.stack.enter_context(patch("src.modules.bootstrap_micropython.offer_pending", return_value=False))
        self.stack.enter_context(patch("src.modules.bootstrap_micropython.firmware_pending", return_value=[]))
        self.stack.enter_context(patch("src.modules.default_board_folders.missing_defaults", return_value=[]))
        # The first-start question records an answer in the live configuration: never from a fixture.
        self.stack.enter_context(patch.object(launch, "choose_setup_purpose", return_value="arduino"))
        self.stack.enter_context(patch("src.modules.setup_purpose.apply_requests", return_value="arduino"))
        self.stack.enter_context(patch("direct.ubuntu.preflight.host_preflight"))
        self.stack.enter_context(patch("src.modules.runtime_resources.enforce_minimum_cpu_requirement", return_value=True))
        self.stack.enter_context(patch.object(launch.os, "geteuid", return_value=1000))
        self.stack.enter_context(patch.object(launch.sys, "stdin", SimpleNamespace(isatty=lambda: True)))

    def launcher_arguments(self, target: Path):
        recorder = target.parent / "direct/ubuntu/run.sh"
        recorder.parent.mkdir(parents=True, exist_ok=True)
        recorder.write_text('#!/bin/bash\nexec /usr/bin/python3 -c '
                            "'import json,sys; print(json.dumps(sys.argv[1:]))' \"$@\"\n", encoding="utf-8")
        arguments = ["--project", 'Sketch Ω with spaces $(touch NEVER) "quotes"', "--new-window", "", "line\nbreak"]
        result = subprocess.run([str(target), *arguments], cwd=self.root,
                                capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(json.loads(result.stdout), ["--desktop", *arguments])
        self.assertFalse((self.root / "NEVER").exists())

    def place_host_launcher(self, target):
        """Copy a shipped root launcher, or build the same source when none ships.

        Releases now ship LAUNCHER/UBUNTU entries (verify_launcher_folder.py)
        and no root binary; src/launcher_ubuntu.c keeps this behavior contract.
        """
        name = "MCU_Flasher-arm64" if ubuntu_architecture.host_architecture() == "arm64" else "MCU_Flasher"
        if (ROOT / name).is_file():
            shutil.copy2(ROOT / name, target)
            return
        compiler = shutil.which("cc")
        if compiler is None:
            self.skipTest("No shipped root launcher and no native C compiler to build one")
        subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Wpedantic", "-Wformat=2",
                        "-Wwrite-strings", "-Werror", str(ROOT / "src/launcher_ubuntu.c"), "-o", str(target)],
                       capture_output=True, text=True, timeout=30, check=True)

    def test_shipped_host_launcher_preserves_location_and_literal_arguments_after_relocation(self):
        folder = self.root / 'Moved Ubuntu Ω folder $cash `literal`'
        (folder / "direct/ubuntu").mkdir(parents=True)
        name = "MCU_Flasher-arm64" if ubuntu_architecture.host_architecture() == "arm64" else "MCU_Flasher"
        target = folder / name
        self.place_host_launcher(target)
        self.assertTrue(ubuntu_architecture.elf_matches_host(target))
        self.launcher_arguments(target)
        moved = self.root / 'Relocated Ubuntu Ω folder %literal "quoted"'
        folder.rename(moved)
        target = moved / name
        self.launcher_arguments(target)
        link = self.root / "linked-launcher"
        link.symlink_to(target)
        self.launcher_arguments(link)

    def test_shipped_host_launcher_is_an_executable_to_ubuntu_files(self):
        gio = shutil.which("gio")
        if not gio:
            self.skipTest("Ubuntu GLib file information CLI unavailable")
        name = "MCU_Flasher-arm64" if ubuntu_architecture.host_architecture() == "arm64" else "MCU_Flasher"
        target = self.root / name
        self.place_host_launcher(target)
        result = subprocess.run([gio, "info", "-a", "standard::content-type,access::can-execute", str(target)],
                                capture_output=True, text=True, timeout=10, check=True,
                                env={**os.environ, "LC_ALL": "C"})
        self.assertIn("standard::content-type: application/x-executable", result.stdout)
        self.assertIn("access::can-execute: TRUE", result.stdout)

    def test_rebuilt_native_wrapper_preserves_location_and_literal_arguments(self):
        compiler = shutil.which("cc")
        if compiler is None:
            self.skipTest("Native C compiler unavailable")
        folder = self.root / 'Native Ubuntu Ω folder $cash `literal`'
        folder.mkdir()
        target = folder / "MCU_Flasher-native"
        subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Wpedantic", "-Wformat=2",
                        "-Wwrite-strings", "-Werror",
                        str(ROOT / "src/launcher_ubuntu.c"), "-o", str(target)],
                       capture_output=True, text=True, timeout=30, check=True)
        self.launcher_arguments(target)

    def test_shipped_native_wrapper_reports_missing_resources_and_preserves_runner_failure(self):
        name = "MCU_Flasher-arm64" if ubuntu_architecture.host_architecture() == "arm64" else "MCU_Flasher"
        target = self.root / name
        self.place_host_launcher(target)
        result = subprocess.run([str(target)], cwd=self.root, capture_output=True,
                                text=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Keep MCU_Flasher beside", result.stderr)
        recorder = self.root / "direct/ubuntu/run.sh"
        recorder.parent.mkdir(parents=True)
        recorder.write_text("printf 'runner failure\\n' >&2\nexit 17\n", encoding="utf-8")
        recorder.chmod(0o644)
        result = subprocess.run([str(target)], cwd=self.root, capture_output=True,
                                text=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 17)
        self.assertIn("runner failure", result.stderr)

    def test_native_exec_failure_preserves_errno_across_diagnostic_output(self):
        compiler = shutil.which("cc")
        if compiler is None:
            self.skipTest("Native C compiler unavailable")
        recorder = self.root / "direct/ubuntu/run.sh"
        recorder.parent.mkdir(parents=True)
        recorder.write_text("exit 0\n", encoding="utf-8")
        shim = self.root / "exec_failure.c"
        shim.write_text(
            '#include <errno.h>\n#include <stdio.h>\n'
            'int __wrap_execv(const char *path, char *const argv[]) {\n'
            '    (void)path; (void)argv; errno = ENOENT; return -1;\n}\n'
            'void __wrap_perror(const char *message) {\n'
            '    fprintf(stderr, "%s: controlled missing shell\\n", message); errno = EIO;\n}\n',
            encoding="utf-8")
        target = self.root / "MCU_Flasher-exec-failure"
        subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
                        str(ROOT / "src/launcher_ubuntu.c"), str(shim),
                        "-Wl,--wrap=execv,--wrap=perror", "-o", str(target)],
                       capture_output=True, text=True, timeout=30, check=True)
        result = subprocess.run([str(target)], cwd=self.root, capture_output=True,
                                text=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 127, result.stderr)
        self.assertIn("Cannot start the Ubuntu launcher: controlled missing shell", result.stderr)

    def test_missing_runtime_repairs_once_then_launches_with_same_arguments(self):
        with patch.object(launch, "runtime_problem", side_effect=["Missing runtime", None]), \
                patch.object(launch.subprocess, "call", return_value=0) as setup, \
                patch.object(launch, "launch_workspace", return_value=0) as gui:
            self.assertEqual(launch.main(["--project", "Sketch With Spaces", "--new-window"]), 0)
        self.assertEqual(setup.call_count, 1)
        self.assertEqual(setup.call_args.args[0][-1], str(self.root / "direct/ubuntu/setup.py"))
        self.assertEqual(gui.call_args.args[0], ["--project", "Sketch With Spaces", "--new-window"])

    def test_persistent_install_forwarding_preserves_terminal_and_desktop_modes_and_literal_projects(self):
        installed = self.root / 'Installed application Ω'
        project = self.root / 'Sketch % literal $name'
        for desktop in (False,True):
            arguments = ['--project',str(project),'--new-window']
            if desktop:
                arguments.insert(0,'--bootstrap-window')
            with patch.object(launch,'runtime_problem',return_value='Missing runtime'), \
                 patch.object(launch,'persistent_setup_root',return_value=installed), \
                 patch.object(launch.subprocess,'call',return_value=0) as forwarded, \
                 patch.object(launch,'launch_workspace',side_effect=AssertionError('Portable source launched a workspace')):
                self.assertEqual(launch.main(arguments),0)
            command = forwarded.call_args.args[0]
            self.assertEqual(command[2],str(installed/'direct/ubuntu/launch.py'))
            self.assertEqual('--bootstrap-window' in command,desktop)
            self.assertEqual(command[-3:],['--project',str(project),'--new-window'])
            self.assertEqual(forwarded.call_args.kwargs['cwd'],installed)

    def test_post_setup_check_sees_new_prerequisites_without_restart(self):
        from importlib.machinery import PathFinder
        site = self.root / "system-packages"
        site.mkdir()

        def host(**kwargs):
            if PathFinder.find_spec("cold_prerequisite", [str(site)]) is None:
                raise preflight.MissingSystemDependencies(["python3-venv"])

        def install(*args, **kwargs):
            before = site.stat()
            (site / "cold_prerequisite.py").write_text("READY = True\n", encoding="utf-8")
            os.utime(site, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertIsNone(PathFinder.find_spec("cold_prerequisite", [str(site)]))
            return 0

        with patch.object(preflight, "host_preflight", side_effect=host), \
                patch.object(launch, "runtime_problem", return_value=None), \
                patch.object(launch.subprocess, "call", side_effect=install) as setup, \
                patch.object(launch, "launch_workspace", return_value=0) as gui:
            self.assertEqual(launch.main([]), 0)
        setup.assert_called_once()
        gui.assert_called_once()

    def test_ready_runtime_does_not_run_installer(self):
        with patch.object(launch, "runtime_problem", return_value=None), \
                patch.object(launch.subprocess, "call", side_effect=AssertionError("Installer ran")), \
                patch.object(launch, "launch_workspace", return_value=0) as gui:
            self.assertEqual(launch.main([]), 0)
        gui.assert_called_once()

    def test_available_application_update_refreshes_before_workspace_checks(self):
        candidate = SimpleNamespace(branch="main", commit="a" * 40)
        installed = SimpleNamespace(candidate=candidate, strategy="fixture", changed_files=3,
                                    preserved_files=2)
        events = []

        def check(*_args, **_kwargs):
            events.append("check")
            return SimpleNamespace(status="available", candidate=candidate, detail="")

        def apply(*_args, **_kwargs):
            events.append("apply")
            return installed

        def restart(*_args, **_kwargs):
            events.append("restart")
            raise OSError("fixture cannot exec")

        def runtime(_env):
            events.append("runtime")
            return None

        def workspace(*_args, **_kwargs):
            events.append("workspace")
            return 0

        with patch("src.modules.app_update.automatic_updates_enabled", return_value=True), \
                patch("src.modules.app_update.check_for_update", side_effect=check) as update_check, \
                patch("src.modules.app_update.apply_source_update", side_effect=apply) as update_apply, \
                patch.object(launch.os, "execvpe", side_effect=restart) as reexec, \
                patch.object(launch, "runtime_problem", side_effect=runtime), \
                patch.object(launch, "launch_workspace", side_effect=workspace):
            self.assertEqual(launch.main(["--project", "Sketch With Spaces"]), 0)

        # The runtime check runs beside GitHub's answer, finishes before any file is
        # replaced, and runs again for the replaced source before the workspace opens.
        self.assertEqual([event for event in events if event != "runtime"],
                         ["check", "apply", "restart", "workspace"])
        self.assertEqual(events.count("runtime"), 2)
        self.assertLess(events.index("runtime"), events.index("apply"))
        self.assertEqual(events[-2:], ["runtime", "workspace"])
        self.assertEqual(update_check.call_args.args[0], self.root)
        self.assertEqual(update_apply.call_args.args[:2], (self.root, candidate))
        self.assertTrue(callable(update_apply.call_args.kwargs["report"]))
        self.assertEqual(reexec.call_args.args[0], "/bin/bash")
        self.assertEqual(reexec.call_args.args[1], ["/bin/bash", str(self.root / "direct/ubuntu/run.sh"),
                                                    "--resume-application-update",
                                                    "--project", "Sketch With Spaces"])

    def test_running_workspace_defers_source_update_until_all_windows_close(self):
        with patch("src.modules.crash_detector.running_sessions", return_value=[{"pid": 1234}]) as sessions, \
                patch("src.modules.app_update.automatic_updates_enabled", return_value=True), \
                patch("src.modules.app_update.check_for_update", side_effect=AssertionError("Update checked")) as check, \
                patch.object(launch, "runtime_problem", return_value=None), \
                patch.object(launch, "launch_workspace", return_value=0) as gui:
            self.assertEqual(launch.main([]), 0)
        sessions.assert_called_once_with(self.root)
        check.assert_not_called()
        gui.assert_called_once()

    def test_runtime_with_only_scons_routes_to_native_board_bootstrap(self):
        python = self.root / ".venv-linux/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text("fixture")
        python.chmod(0o755)
        with patch.object(launch.subprocess, "run", side_effect=[
                SimpleNamespace(returncode=0, stderr=""), SimpleNamespace(returncode=1, stderr="")]) as run, \
                patch.object(ubuntu_architecture, "elf_matches_host", return_value=True):
            self.assertIn("native board packages", launch.runtime_problem({}))
        self.assertIn("bootstrap_ready", run.call_args.args[0][-1])

    def test_foreign_architecture_runtime_is_rejected_before_executing_it(self):
        python = self.root / ".venv-linux/bin/python"
        python.parent.mkdir(parents=True)
        for machine, foreign in (("x86_64", 183), ("aarch64", 62)):
            with self.subTest(machine=machine):
                header = bytearray(20)
                header[:6] = b"\x7fELF\x02\x01"
                header[18:20] = foreign.to_bytes(2, "little")
                python.write_bytes(header)
                python.chmod(0o755)
                with patch.object(ubuntu_architecture.platform, "machine", return_value=machine), \
                        patch.object(launch.subprocess, "run", side_effect=AssertionError("Foreign Python executed")):
                    self.assertIn("does not match this host", launch.runtime_problem({}))

    def test_failed_setup_never_starts_workspace(self):
        with patch.object(launch, "runtime_problem", return_value="Broken runtime"), \
                patch.object(launch.subprocess, "call", return_value=7) as setup, \
                patch.object(launch, "launch_workspace", side_effect=AssertionError("GUI launched")):
            self.assertEqual(launch.main(["--repair"]), 7)
        setup.assert_called_once()

    def test_check_never_installs_or_opens_a_dialog(self):
        with patch.object(launch.sys, "stdin", SimpleNamespace(isatty=lambda: False)), \
                patch("direct.ubuntu.preflight.host_preflight", side_effect=RuntimeError("Missing Qt library")), \
                patch.object(launch, "report_error") as error, \
                patch.object(launch.subprocess, "call", side_effect=AssertionError("Installer ran")):
            self.assertEqual(launch.main(["--desktop", "--check"]), 1)
        error.assert_called_once_with("Missing Qt library", desktop=False, window=None)

    def test_desktop_first_run_opens_one_setup_terminal(self):
        with patch.object(launch.sys, "stdin", SimpleNamespace(isatty=lambda: False)), \
                patch.object(launch, "open_first_run_window", return_value=(None, self.root)), \
                patch.object(launch, "runtime_problem", return_value="No runtime"), \
                patch.object(launch, "bootstrap_terminal", return_value=True) as terminal, \
                patch.object(launch, "launch_workspace", side_effect=AssertionError("GUI launched early")):
            self.assertEqual(launch.main(["--desktop", "--project", "Sketch Ω", "--new-window"]), 0)
        self.assertEqual(terminal.call_args.args[0], ["--project", "Sketch Ω", "--new-window"])

    def test_missing_system_libraries_enter_desktop_bootstrap_before_runtime_validation(self):
        missing = preflight.MissingSystemDependencies(["libxcb-cursor0", "libxcb-xinerama0"])
        with patch.object(launch.sys, "stdin", SimpleNamespace(isatty=lambda: False)), \
                patch.object(launch, "open_first_run_window", return_value=(None, self.root)), \
                patch.object(preflight, "host_preflight", side_effect=missing), \
                patch.object(launch, "runtime_problem", side_effect=AssertionError("Qt checked before OS repair")), \
                patch.object(launch, "bootstrap_terminal", return_value=True) as terminal, \
                patch.object(launch, "launch_workspace", side_effect=AssertionError("GUI started early")):
            self.assertEqual(launch.main(["--desktop", "--project", "Sketch Ω", "--new-window"]), 0)
        self.assertEqual(terminal.call_args.args[0], ["--project", "Sketch Ω", "--new-window"])

    def test_terminal_system_repair_rechecks_then_launches_without_restarting_bootstrap(self):
        missing = preflight.MissingSystemDependencies(["libxcb-cursor0"])
        with patch.object(preflight, "host_preflight", side_effect=[missing, None]) as host, \
                patch.object(launch, "runtime_problem", return_value=None) as runtime, \
                patch.object(launch.subprocess, "call", return_value=0) as setup, \
                patch.object(launch, "bootstrap_terminal", side_effect=AssertionError("Recursive terminal")), \
                patch.object(launch, "launch_workspace", return_value=0) as gui:
            self.assertEqual(launch.main(["--bootstrap-window", "--project", "Sketch Ω"]), 0)
        self.assertEqual(host.call_count, 2)
        runtime.assert_called_once()
        setup.assert_called_once()
        self.assertEqual(gui.call_args.args[0], ["--project", "Sketch Ω"])

    def test_missing_system_libraries_in_check_never_enter_bootstrap(self):
        missing = preflight.MissingSystemDependencies(["libxcb-cursor0"])
        with patch.object(preflight, "host_preflight", side_effect=missing), \
                patch.object(launch, "report_error") as error, \
                patch.object(launch, "bootstrap_terminal", side_effect=AssertionError("Terminal opened")), \
                patch.object(launch.subprocess, "call", side_effect=AssertionError("Setup invoked")):
            self.assertEqual(launch.main(["--desktop", "--check"]), 1)
        error.assert_called_once_with(str(missing), desktop=False, window=None)

    def test_check_takes_precedence_over_shortcut_registration_and_repair(self):
        with patch.object(launch, "runtime_problem", return_value=None), \
                patch.object(install_desktop, "main", side_effect=AssertionError("Shortcut written")), \
                patch.object(launch.subprocess, "call", side_effect=AssertionError("Setup invoked")):
            self.assertEqual(launch.main(["--check", "--install-shortcut", "--repair"]), 0)

    def test_root_shortcut_registration_is_rejected_without_writes(self):
        with patch.object(launch.os, "geteuid", return_value=0), \
                patch.object(launch, "report_error") as error, \
                patch.object(install_desktop, "main", side_effect=AssertionError("Root shortcut written")):
            self.assertEqual(launch.main(["--install-shortcut"]), 1)
        self.assertIn("normal Ubuntu desktop account", error.call_args.args[0])

    def test_setup_terminal_receives_arguments_without_shell_interpolation(self):
        arguments = ["--project", "Sketch $(not-a-command) with spaces", "--new-window"]
        with patch.object(launch.shutil, "which", side_effect=lambda name: "/usr/bin/gnome-terminal" if name == "gnome-terminal" else None), \
                patch.object(launch.subprocess, "Popen") as child:
            self.assertTrue(launch.bootstrap_terminal(arguments, {"PATH": "/usr/bin"}))
        self.assertEqual(child.call_args.args[0], ["/usr/bin/gnome-terminal", "--", "/bin/bash",
                         str(self.root / "direct/ubuntu/run.sh"), "--bootstrap-window", *arguments])
        self.assertNotIn("shell", child.call_args.kwargs)

    def test_ubuntu_26_prefers_standalone_ptyxis_and_preserves_literal_arguments(self):
        arguments = ["--repair", "--project", 'Sketch Ω $(touch NEVER) "quoted"', "--new-window"]
        env = {"PATH": "/fixture/bin"}
        with patch("src.modules.ubuntu_release.require_supported_ubuntu", return_value=(26, 4)), \
                patch.object(launch.shutil, "which", side_effect=lambda name: "/fixture/bin/" + name) as lookup, \
                patch.object(launch.subprocess, "Popen") as child:
            self.assertTrue(launch.bootstrap_terminal(arguments, env))
        lookup.assert_called_once_with("ptyxis")
        child.assert_called_once_with(["/fixture/bin/ptyxis", "--standalone", "--", "/bin/bash",
                                      str(self.root / "direct/ubuntu/run.sh"), "--bootstrap-window", *arguments],
                                     cwd=self.root, env=env, start_new_session=True)
        self.assertFalse((self.root / "NEVER").exists())

    def test_ubuntu_24_retains_existing_terminal_preference(self):
        with patch("src.modules.ubuntu_release.require_supported_ubuntu", return_value=(24, 4)), \
                patch.object(launch.shutil, "which", side_effect=lambda name: "/fixture/bin/" + name) as lookup, \
                patch.object(launch.subprocess, "Popen") as child:
            self.assertTrue(launch.bootstrap_terminal([], {}))
        lookup.assert_called_once_with("x-terminal-emulator")
        self.assertEqual(child.call_args.args[0][:2], ["/fixture/bin/x-terminal-emulator", "-e"])

    def test_ubuntu_26_missing_or_unlaunchable_ptyxis_falls_back(self):
        for installed in (False, True):
            with self.subTest(installed=installed), \
                    patch("src.modules.ubuntu_release.require_supported_ubuntu", return_value=(26, 4)), \
                    patch.object(launch.shutil, "which", side_effect=lambda name: "/fixture/bin/" + name
                                 if name == "x-terminal-emulator" or (installed and name == "ptyxis") else None), \
                    patch.object(launch.subprocess, "Popen", side_effect=[OSError("Cannot start Ptyxis"), object()]
                                 if installed else [object()]) as child:
                self.assertTrue(launch.bootstrap_terminal(["--repair"], {}))
            self.assertEqual(child.call_args.args[0][:2], ["/fixture/bin/x-terminal-emulator", "-e"])
            self.assertEqual(child.call_count, 2 if installed else 1)

    def test_no_terminal_available_reports_failure_without_spawning(self):
        with patch("src.modules.ubuntu_release.require_supported_ubuntu", return_value=(26, 4)), \
                patch.object(launch.shutil, "which", return_value=None), \
                patch.object(launch.subprocess, "Popen") as child:
            self.assertFalse(launch.bootstrap_terminal([], {}))
        child.assert_not_called()

    def test_native_shortcut_and_registration_use_fixture_locations(self):
        (self.root / "direct/ubuntu").mkdir(parents=True)
        (self.root / "direct/ubuntu/run.sh").write_text("fixture", encoding="utf-8")
        (self.root / "src/assets").mkdir(parents=True)
        shutil.copy2(ROOT / "src/assets/mcu_icon.png", self.root / "src/assets/mcu_icon.png")
        data_home = self.root / "local-data"
        with patch.object(install_desktop, "ROOT", self.root), \
                patch.dict(os.environ, {"XDG_DATA_HOME": str(data_home)}):
            self.assertEqual(install_desktop.main(["--install"]), 0)
        text = (self.root / "MCU Flasher.desktop").read_text(encoding="utf-8")
        registered = (data_home / "applications/mcu-flasher.desktop").read_text(encoding="utf-8")
        self.assertNotEqual(text, registered)
        self.assertIn(" %k", text)
        self.assertIn(str(self.root / "direct/ubuntu/run.sh"), registered)
        self.assertIn("Terminal=false", text)
        self.assertIn(" --repair", text)
        self.assertTrue(os.access(self.root / "MCU Flasher.desktop", os.X_OK))

    def test_desktop_parser_launches_moved_folder_without_script_execute_permission(self):
        library = ctypes.util.find_library("gio-2.0")
        if not library:
            self.skipTest("GLib desktop-entry API unavailable")
        gio = ctypes.CDLL(library)
        gio.g_desktop_app_info_new_from_filename.argtypes = [ctypes.c_char_p]
        gio.g_desktop_app_info_new_from_filename.restype = ctypes.c_void_p
        gio.g_app_info_launch.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                         ctypes.POINTER(ctypes.c_void_p)]
        gio.g_app_info_launch.restype = ctypes.c_int
        gio.g_object_unref.argtypes = [ctypes.c_void_p]
        gio.g_object_unref.restype = None
        gio.g_error_free.argtypes = [ctypes.c_void_p]
        gio.g_error_free.restype = None

        class GError(ctypes.Structure):
            _fields_ = [("domain", ctypes.c_uint), ("code", ctypes.c_int), ("message", ctypes.c_char_p)]

        folder = self.root / 'Ubuntu Ω %folder $cash `literal` "quoted"'
        folder.mkdir()
        (folder / "direct/ubuntu").mkdir(parents=True)
        recorder = folder / "direct/ubuntu/run.sh"
        # Check desktop path dispatch independently of the runner's separately
        # installed Python and inherited setup-python environment.
        recorder.write_text('#!/bin/bash\nprintf launched > "$MCU_LAUNCHER_FIXTURE_RECEIPT"\n',
                            encoding="utf-8")
        recorder.chmod(0o644)
        desktop = folder / "fixture.desktop"
        desktop.write_text(install_desktop.desktop_entry(folder, portable=True), encoding="utf-8")
        moved = self.root / 'Relocated Ω %folder $cash `literal` "quoted"'
        folder.rename(moved)
        desktop = moved / "fixture.desktop"
        receipt = self.root / "receipt.txt"
        # GLib's gio CLI through 2.80 creates this object from a keyfile without
        # its filename property, silently dropping %k. Use the desktop API,
        # which preserves the actual filename on Ubuntu 22/24/26 alike.
        app_info = gio.g_desktop_app_info_new_from_filename(os.fsencode(desktop))
        self.assertTrue(app_info, "GLib could not parse the generated desktop entry")
        error = ctypes.c_void_p()
        try:
            with patch.dict(os.environ, {"MCU_LAUNCHER_FIXTURE_RECEIPT": str(receipt)}):
                launched = gio.g_app_info_launch(app_info, None, None, ctypes.byref(error))
            message = ctypes.cast(error, ctypes.POINTER(GError)).contents.message.decode(errors="replace") if error.value else ""
            self.assertTrue(launched, message)
        finally:
            if error.value:
                gio.g_error_free(error)
            gio.g_object_unref(app_info)
        deadline = time.monotonic() + 3
        while not receipt.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertTrue(receipt.is_file(), "The native desktop API launched its child without a receipt")
        self.assertEqual(receipt.read_text(), "launched")


class UpdateProgressChecks(unittest.TestCase):
    """An update from All Apps shows a window; checks run beside GitHub's answer.

    zenity is always an owned recorder here: no real window may reach the desktop.
    """

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        audit = ROOT / "temp/audit/ubuntu-launcher"
        audit.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=audit)))
        self.stack.enter_context(patch.object(launch, "ROOT", self.root))
        self.stack.enter_context(patch.object(launch.os, "execvpe", side_effect=OSError("fixture cannot exec")))
        self.stack.enter_context(patch.object(launch, "owned_installation_elsewhere", return_value=None))
        self.stack.enter_context(patch.object(launch.BootstrapWindow, "open", return_value=None))
        self.stack.enter_context(patch.object(launch.BootstrapWindow, "adopt", return_value=None))
        self.stack.enter_context(patch("src.modules.app_update.restore_missing_programs", return_value=""))
        self.stack.enter_context(patch("src.modules.bootstrap_micropython.offer_pending", return_value=False))
        self.stack.enter_context(patch("src.modules.bootstrap_micropython.firmware_pending", return_value=[]))
        self.stack.enter_context(patch("src.modules.default_board_folders.missing_defaults", return_value=[]))
        # The first-start question records an answer in the live configuration: never from a fixture.
        self.stack.enter_context(patch.object(launch, "choose_setup_purpose", return_value="arduino"))
        self.stack.enter_context(patch("src.modules.setup_purpose.apply_requests", return_value="arduino"))
        self.record = self.root / "zenity-input.txt"

    def recorder(self, body=""):
        script = self.root / "zenity"
        script.write_text("#!/bin/sh\n" + body + f'cat > "{self.record}"\n', encoding="utf-8")
        script.chmod(0o755)
        self.stack.enter_context(patch.dict(os.environ, {"DISPLAY": ":fixture"}))
        self.stack.enter_context(patch.object(launch.shutil, "which",
                                              side_effect=lambda name: str(script) if name == "zenity" else None))
        self.stack.enter_context(patch.object(launch.sys, "stdout", SimpleNamespace(
            isatty=lambda: False, write=lambda _text: None, flush=lambda: None, encoding="utf-8")))

    def test_desktop_update_reports_into_a_progress_window_that_closes_after_install(self):
        from src.modules import app_update
        self.recorder()
        candidate = SimpleNamespace(branch="main", commit="a" * 40)

        def apply(*_args, report, progress, cancelled, **_kwargs):
            self.assertFalse(cancelled())
            report("Downloading only what changed <now>…")
            progress(app_update.TransferProgress("Downloading 3 changed files", 40.0, "1.00 MiB | 2.00 MiB/s", 4))
            progress(app_update.TransferProgress("Source downloaded", 100.0, "", 6))
            return SimpleNamespace(candidate=candidate, strategy="git-clone")

        with patch("src.modules.app_update.apply_source_update", side_effect=apply):
            self.assertTrue(launch.install_application_update(candidate, [], {}, desktop=True))
        lines = self.record.read_text(encoding="utf-8").splitlines()
        # The window closes at 100 only after the files are installed, never at the download's end.
        self.assertEqual([line for line in lines if not line.startswith("#")], ["40", "99", "100"])
        self.assertIn("# Downloading only what changed &lt;now&gt;…", lines)
        self.assertTrue(any(line.startswith("# Downloading 3 changed files · 40%") for line in lines))
        self.assertEqual(lines[-2], "# Update installed. Opening MCU Flasher…")

    def test_cancel_in_the_window_skips_the_update_and_opens_the_installed_version(self):
        from src.modules import app_update
        # Shows the window for a moment, then the person presses Cancel.
        self.recorder("sleep 1.3; exit 1\n")
        candidate = SimpleNamespace(branch="main", commit="a" * 40)

        def apply(*_args, cancelled, **_kwargs):
            deadline = time.monotonic() + 10
            while not cancelled():
                self.assertLess(time.monotonic(), deadline, "Cancel was never noticed")
                time.sleep(0.05)
            raise app_update.ApplicationUpdateError("The GitHub source update was cancelled.")

        with patch("src.modules.app_update.apply_source_update", side_effect=apply):
            self.assertFalse(launch.install_application_update(candidate, [], {}, desktop=True))

    def test_a_window_that_cannot_start_is_not_mistaken_for_cancel(self):
        script = self.root / "zenity"
        script.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        script.chmod(0o755)
        window = launch.DesktopProgress(str(script))
        time.sleep(0.3)
        self.assertFalse(window.cancelled())
        window.finish()

    def test_terminal_and_unattended_launches_never_open_a_window(self):
        with patch.dict(os.environ, {"DISPLAY": ":fixture"}), \
                patch.object(launch.shutil, "which", side_effect=AssertionError("zenity looked up")):
            self.assertIsNone(launch.DesktopProgress.open(desktop=False))
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(launch.shutil, "which", side_effect=AssertionError("zenity looked up")):
            self.assertIsNone(launch.DesktopProgress.open(desktop=True))

    def test_runtime_check_runs_while_github_answers(self):
        import threading
        runtime_started = threading.Event()
        overlapped = []

        def runtime(_env):
            runtime_started.set()
            return None

        def check(*_args, **_kwargs):
            # Sequential checks would leave this waiting for the whole timeout.
            overlapped.append(runtime_started.wait(5))
            return SimpleNamespace(status="current", candidate=None, detail="")

        with patch("direct.ubuntu.preflight.host_preflight"), \
                patch("src.modules.runtime_resources.enforce_minimum_cpu_requirement", return_value=True), \
                patch.object(launch.os, "geteuid", return_value=1000), \
                patch.object(launch.sys, "stdin", SimpleNamespace(isatty=lambda: True)), \
                patch("src.modules.app_update.automatic_updates_enabled", return_value=True), \
                patch("src.modules.app_update.check_for_update", side_effect=check), \
                patch.object(launch, "runtime_problem", side_effect=runtime) as runtime_problem, \
                patch.object(launch, "launch_workspace", return_value=0) as gui:
            self.assertEqual(launch.main([]), 0)
        self.assertEqual(overlapped, [True])
        runtime_problem.assert_called_once()
        gui.assert_called_once()


class _RecordedWindow:
    """Stands in for the Bootstrap window; records what the launcher shows."""

    def __init__(self):
        self.events = []
        self.finished = None
        self.handed_over = False

    def __getattr__(self, name):
        if name in ("log", "section", "status", "set_progress", "subtitle", "cancellable", "message"):
            return lambda *args: self.events.append((name, *args))
        raise AttributeError(name)

    def update(self, progress):
        self.events.append(("update", progress.phase))

    def cancelled(self):
        return False

    def alive(self):
        return self.finished is None

    def ask_micropython(self, description, *, install_requested=False, firmware=False):
        self.events.append(("micropython_offer", description, firmware))
        return "install" if install_requested else "later"

    def micropython_cancelled(self):
        return False

    def end_micropython_offer(self):
        self.events.append(("micropython_offer_done",))

    def hand_over(self, env):
        self.handed_over = True
        env[launch.ENVIRONMENT_KEY] = "9:1"
        return True

    def take_back(self, env):
        env.pop(launch.ENVIRONMENT_KEY, None)
        self.handed_over = False

    def finish(self, ok=True, text=""):
        self.finished = (ok, text)


class BootstrapWindowChecks(unittest.TestCase):
    """Desktop launches show setup and updates in the Windows Bootstrap window.

    No real window is ever opened: the window is a recorder process or object.
    """

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        audit = ROOT / "temp/audit/ubuntu-launcher"
        audit.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=audit)))
        self.stack.enter_context(patch.object(launch, "ROOT", self.root))
        self.stack.enter_context(patch.object(launch, "persistent_setup_root", return_value=self.root))
        self.stack.enter_context(patch.object(launch, "owned_installation_elsewhere", return_value=None))
        self.stack.enter_context(patch.object(launch.BootstrapWindow, "adopt", return_value=None))
        self.stack.enter_context(patch("src.modules.app_update.restore_missing_programs", return_value=""))
        self.stack.enter_context(patch("src.modules.bootstrap_micropython.offer_pending", return_value=False))
        self.stack.enter_context(patch("src.modules.bootstrap_micropython.firmware_pending", return_value=[]))
        self.stack.enter_context(patch("src.modules.default_board_folders.missing_defaults", return_value=[]))
        # The first-start question records an answer in the live configuration: never from a fixture.
        self.stack.enter_context(patch.object(launch, "choose_setup_purpose", return_value="arduino"))
        self.stack.enter_context(patch("src.modules.setup_purpose.apply_requests", return_value="arduino"))
        self.stack.enter_context(patch("direct.ubuntu.preflight.host_preflight"))
        self.stack.enter_context(patch("src.modules.runtime_resources.enforce_minimum_cpu_requirement", return_value=True))
        self.stack.enter_context(patch.object(launch.os, "geteuid", return_value=1000))
        self.stack.enter_context(patch.object(launch.sys, "stdin", SimpleNamespace(isatty=lambda: False)))
        self.stack.enter_context(patch.object(launch, "bootstrap_terminal",
                                              side_effect=AssertionError("A terminal opened beside the window")))

    def recorder(self, replies=False):
        record = self.root / "window-events.jsonl"
        program = """
import json, sys
with open(sys.argv[1], 'w', encoding='utf-8') as log:
    for line in sys.stdin:
        log.write(line)
        if json.loads(line)['event'] == 'micropython_offer':
            sys.stdout.write('sl')
            sys.stdout.flush()
"""
        process = subprocess.Popen([sys.executable, "-c", program, str(record)], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE if replies else None, text=True, encoding="utf-8")
        self.addCleanup(lambda: process.poll() is None and process.kill())
        return launch.BootstrapWindow(process.stdin, process.pid, reply=process.stdout, process=process), process, record

    @staticmethod
    def events(record):
        return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]

    def test_events_reach_the_window_as_json_lines_until_finish(self):
        from src.modules import app_update
        window, process, record = self.recorder()
        window.section("Updating MCU Flasher from GitHub")
        window.message("Downloading <only> what changed…")
        window.update(app_update.TransferProgress("Downloading 3 changed files", 40.0, "", 4))
        window.finish(True, "Opening MCU Flasher…")
        window.log("after finish is never sent")
        process.wait(timeout=10)
        events = self.events(record)
        self.assertEqual(events[0], {"event": "log", "args": ["Updating MCU Flasher from GitHub", "section"]})
        self.assertIn({"event": "log", "args": ["Downloading <only> what changed…", "normal"]}, events)
        self.assertIn({"event": "progress", "args": [40.0]}, events)
        self.assertEqual(events[-1], {"event": "finish", "args": [True, "Opening MCU Flasher…"]})
        self.assertFalse(window.cancelled())

    def test_window_survives_the_restart_after_an_update(self):
        window, process, record = self.recorder(replies=True)
        env = {}
        self.assertTrue(window.hand_over(env))
        descriptor, pid = (int(part) for part in env[launch.ENVIRONMENT_KEY].split(":"))
        reply_descriptor = int(env[launch.REPLY_ENVIRONMENT_KEY])
        self.assertEqual(pid, process.pid)
        # The restarted launcher is a new program in the same process; a child with the
        # inherited descriptor stands in for it here.
        adopter = ("import os, sys; sys.path.insert(0, sys.argv[1]); "
                   "from direct.ubuntu.bootstrap_view import BootstrapWindow; "
                   "window = BootstrapWindow.adopt({}); assert window is not None; "
                   "assert os.environ.get('MCU_FLASHER_BOOTSTRAP_WINDOW') is None; "
                   "assert os.environ.get('MCU_FLASHER_BOOTSTRAP_REPLY') is None; "
                   "assert window.ask_micropython('Optional firmware tools') == 'later'; "
                   "window.log('adopted after restart', 'ok'); window.finish(True, 'Ready')")
        subprocess.run([sys.executable, "-c", adopter, str(ROOT)], env=dict(os.environ, **env),
                       pass_fds=(descriptor, reply_descriptor), check=True, timeout=20)
        window.take_back(env)
        self.assertNotIn(launch.ENVIRONMENT_KEY, env)
        self.assertNotIn(launch.REPLY_ENVIRONMENT_KEY, env)
        window._stream.close()
        process.stdout.close()
        process.wait(timeout=10)
        events = self.events(record)
        self.assertEqual(events[-2:], [{"event": "log", "args": ["adopted after restart", "ok"]},
                                       {"event": "finish", "args": [True, "Ready"]}])

    def test_regular_desktop_launch_skips_optional_esp_idf(self):
        window = _RecordedWindow()
        from src.modules import bootstrap_micropython

        with patch.object(launch.BootstrapWindow, "adopt", return_value=window), \
                patch.object(launch.BootstrapWindow, "open", side_effect=AssertionError("Another Bootstrap window")), \
                patch.object(launch, "runtime_problem", return_value=None), \
                patch.object(launch, "available_application_update", return_value=None), \
                patch.object(bootstrap_micropython, "complete_offer") as choice, \
                patch("direct.ubuntu.user_install.refresh_menu_entries"), \
                patch.object(launch, "launch_workspace", return_value=0) as workspace:
            self.assertEqual(launch.main(["--desktop"]), 0)
        choice.assert_not_called()
        self.assertIs(workspace.call_args.kwargs["window"], window)

    def test_every_icon_start_shows_bootstrap_with_its_checks(self):
        """Main and Lite open Bootstrap first even when nothing needs setup or an update."""
        current = SimpleNamespace(status="current", candidate=SimpleNamespace(branch="main", commit="a" * 40), detail="")
        for arguments, check in ((["--desktop"], "runtime_problem"), (["--desktop", "--lite"], "lite_runtime_problem")):
            window = _RecordedWindow()
            with self.subTest(arguments=arguments), \
                    patch.object(launch.BootstrapWindow, "open", return_value=window) as opened, \
                    patch.object(launch, check, return_value=None), \
                    patch("src.modules.ubuntu_release.linux_distribution",
                          return_value=SimpleNamespace(family="ubuntu")), \
                    patch("src.modules.ubuntu_release.enforce_supported_ubuntu", return_value=True), \
                    patch("src.modules.ubuntu_release.linux_label", return_value="Ubuntu"), \
                    patch("src.modules.app_update.automatic_updates_enabled", return_value=True), \
                    patch("src.modules.app_update.check_for_update", return_value=current), \
                    patch("src.modules.setup_purpose.wants_arduino", return_value=True), \
                    patch("direct.ubuntu.user_install.refresh_menu_entries"), \
                    patch.object(launch, "launch_workspace", return_value=0) as workspace:
                self.assertEqual(launch.main(arguments), 0)
            opened.assert_called_once()
            self.assertEqual(opened.call_args.kwargs["lite"], "--lite" in arguments)
            self.assertIs(workspace.call_args.kwargs["window"], window)
            checks = [event[1] for event in window.events if event[0] == "log" and event[2] == "ok"]
            self.assertEqual(len(checks), 4, window.events)
            self.assertIn("MCU Flasher is up to date (main@aaaaaaaaaaaa).", checks)

    def test_installed_esp_idf_builds_missing_board_firmware_before_the_workspace(self):
        window = _RecordedWindow()
        from src.modules import bootstrap_micropython, micropython_tools

        boards = [micropython_tools.BOARDS[0], micropython_tools.BOARDS[2]]
        with patch.object(launch.BootstrapWindow, "adopt", return_value=window), \
                patch.object(launch, "runtime_problem", return_value=None), \
                patch.object(launch, "available_application_update", return_value=None), \
                patch.object(bootstrap_micropython, "offer_pending", return_value=False), \
                patch.object(bootstrap_micropython, "firmware_pending", return_value=boards), \
                patch.object(bootstrap_micropython, "complete_offer") as build, \
                patch("direct.ubuntu.user_install.refresh_menu_entries"), \
                patch.object(launch, "launch_workspace", return_value=0) as workspace:
            self.assertEqual(launch.main(["--desktop"]), 0)
        build.assert_called_once_with("install", view=unittest.mock.ANY, cancelled=window.micropython_cancelled)
        offer = next(event for event in window.events if event[0] == "micropython_offer")
        self.assertEqual(offer, ("micropython_offer", bootstrap_micropython.firmware_description(boards), True))
        self.assertIn("ESP32 / WROOM, ESP32-S3", offer[1])
        self.assertIs(workspace.call_args.kwargs["window"], window)

    def test_firmware_never_builds_unseen_before_the_workspace(self):
        from src.modules import bootstrap_micropython, micropython_tools

        with patch.object(launch.BootstrapWindow, "open", return_value=None) as open_window, \
                patch.object(bootstrap_micropython, "firmware_pending", return_value=micropython_tools.BOARDS[:1]), \
                patch.object(bootstrap_micropython, "complete_offer") as build:
            self.assertIsNone(launch.offer_micropython_setup(["--desktop"], {}, None))
        open_window.assert_called_once()
        build.assert_not_called()

    def test_settings_can_request_esp_idf_in_bootstrap_after_deferring_it(self):
        window = _RecordedWindow()
        from src.modules import bootstrap_micropython

        with patch.object(launch.BootstrapWindow, "open", return_value=window) as open_window, \
                patch.object(launch, "runtime_problem", return_value=None), \
                patch.object(launch, "available_application_update", return_value=None), \
                patch.object(bootstrap_micropython, "offer_pending", return_value=True) as pending, \
                patch.object(bootstrap_micropython, "complete_offer") as install, \
                patch("direct.ubuntu.user_install.refresh_menu_entries"), \
                patch.object(launch, "launch_workspace", return_value=0) as workspace:
            self.assertEqual(launch.main(["--desktop", "--install-esp-idf", "--project", "Sketch Ω"]), 0)
        pending.assert_called_once_with(unittest.mock.ANY, install_requested=True)
        open_window.assert_called_once()
        install.assert_called_once_with("install", view=unittest.mock.ANY, cancelled=window.micropython_cancelled)
        self.assertIsInstance(install.call_args.kwargs["view"], bootstrap_micropython.WindowSetupView)
        self.assertIn(("subtitle", "Optional setup · MicroPython firmware tools"), window.events)
        self.assertEqual(workspace.call_args.args[0], ["--project", "Sketch Ω"])
        self.assertIs(workspace.call_args.kwargs["window"], window)

    def test_closing_the_window_during_a_download_is_a_cancel(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.2)"],
                                   stdin=subprocess.PIPE, text=True)
        self.addCleanup(process.stdin.close)
        window = launch.BootstrapWindow(process.stdin, process.pid, process=process)
        process.wait(timeout=10)
        # Gone within the startup time: it never appeared, so the update carries on.
        self.assertFalse(window.cancelled())
        window._started -= 10
        self.assertTrue(window.cancelled())

    def test_setup_output_is_shown_by_stage_and_kept_in_a_run_log(self):
        window = _RecordedWindow()
        child = ("print('── [2/8] Private Python environment ──'); "
                 "print('\x1b[33mWARNING: slow mirror\x1b[0m'); "
                 "import sys; print('Ubuntu Bootstrap failed during Python dependencies: no network', file=sys.stderr)")
        log = self.root / "logs/bootstrap.log"
        code = launch.run_logged([sys.executable, "-c", child], cwd=self.root, env=dict(os.environ),
                                 window=window, log_path=log)
        self.assertEqual(code, 0)
        self.assertIn(("section", "Private Python environment"), window.events)
        self.assertIn(("set_progress", 12.5), window.events)
        self.assertIn(("log", "WARNING: slow mirror", "warn"), window.events)
        self.assertIn(("log", "Ubuntu Bootstrap failed during Python dependencies: no network", "fail"), window.events)
        self.assertIn("slow mirror", log.read_text(encoding="utf-8"))

    def test_setup_output_reaches_the_window_while_the_child_is_still_running(self):
        # A Python child writing to a pipe used to hold its output in 8 KB blocks, so
        # Linux Mint's window showed each step minutes after it happened.
        seen = []

        class Timed(_RecordedWindow):
            def __getattr__(self, name):
                if name == "log":
                    return lambda *args: seen.append((time.monotonic(), args[0]))
                return super().__getattr__(name)

        child = "import time; print('Preparing boards'); time.sleep(3); print('Boards ready')"
        started = time.monotonic()
        code = launch.run_logged([sys.executable, "-c", child], cwd=self.root, env=dict(os.environ),
                                 window=Timed(), log_path=None)
        self.assertEqual(code, 0)
        first = next(moment for moment, text in seen if text == "Preparing boards")
        self.assertLess(first - started, 2.0)

    def test_setup_output_uses_live_progress_rows_like_windows_bootstrap(self):
        from direct.ubuntu.bootstrap_view import SetupOutput

        class Window:
            def __init__(self):
                self.logs, self.rows, self.cleared, self.bar = [], [], 0, []

            def log(self, text, tag="normal"):
                self.logs.append((tag, text))

            def section(self, text):
                self.logs.append(("section", text))

            def status(self, _text):
                pass

            def set_progress(self, value):
                self.bar.append(value)

            def update_block(self, text):
                self.rows.append(text)

            def clear_block(self):
                self.cleared += 1

        window = Window()
        output = SetupOutput(window)
        output.feed("── [3/8] Python packages ──\n"
                    "Requirement already satisfied: pyserial<4 in ./.venv-linux (3.5)\n"
                    "Requirement already satisfied: psutil<8 in ./.venv-linux (7.2.2)\n"
                    "Collecting PySide6<7,>=6.7 (from -r requirements.txt (line 4))\n"
                    "  Downloading pyside6-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl.metadata (5.5 kB)\n"
                    "  Downloading pyside6_essentials-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl (84.6 MB)\n"
                    "     ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 84.6/84.6 MB 4.3 MB/s eta 0:00:00\n"
                    "Installing collected packages: shiboken6, PySide6-Essentials\n"
                    "Successfully installed PySide6-Essentials-6.12.1 shiboken6-6.12.1\n"
                    "── [7/8] Board toolchains ──\n"
                    "Platform Manager: Installing atmelavr\n"
                    "Downloading 0%")
        # PlatformIO writes its percentages without a newline: the row moves as they arrive.
        self.assertTrue(window.rows and window.rows[-1].endswith("0%"))
        output.feed(" 10% 20% 30%")
        self.assertIn("30%", window.rows[-1])
        output.feed(" 100%\nPlatform Manager: atmelavr@5.3.0 has been installed!\n")
        # The window's own bar moves with the longest step instead of standing at its start.
        self.assertEqual(window.bar[-1], 75.0)
        output.feed("Board tools: 40% (downloaded 60 of 206 MB)\n")
        self.assertAlmostEqual(window.bar[-1], 100 * 6.4 / 8)
        output.finish(succeeded=True)
        self.assertIn(("ok", "2 Python packages already installed"), window.logs)
        self.assertIn(("ok", "Installed 2 Python packages"), window.logs)
        self.assertIn(("ok", "Platform Manager: atmelavr@5.3.0 has been installed!"), window.logs)
        self.assertTrue(any("pyside6_essentials" in row and "100%" in row for row in window.rows))
        # One line per package is gone from the window; the run log keeps it.
        self.assertFalse(any("Requirement already satisfied" in text for _tag, text in window.logs))
        self.assertFalse(any(text.startswith(("Downloading", "Collecting")) for _tag, text in window.logs))
        self.assertGreater(window.cleared, 0)

    def test_desktop_update_uses_the_window_and_hands_it_to_the_restarted_launcher(self):
        candidate = SimpleNamespace(branch="main", commit="a" * 40)
        window = _RecordedWindow()
        handed = []

        def apply(*_args, report, progress, cancelled, **_kwargs):
            self.assertFalse(cancelled())
            report("Downloading only what changed…")
            return SimpleNamespace(candidate=candidate, strategy="git-clone")

        def restart(*args):
            handed.append(dict(args[2]))
            raise OSError("fixture cannot exec")

        with patch.object(launch.BootstrapWindow, "open", return_value=window) as opened, \
                patch("src.modules.app_update.automatic_updates_enabled", return_value=True), \
                patch("src.modules.app_update.check_for_update",
                      return_value=SimpleNamespace(status="available", candidate=candidate, detail="")), \
                patch("src.modules.app_update.apply_source_update", side_effect=apply), \
                patch.object(launch.os, "execvpe", side_effect=restart), \
                patch.object(launch, "runtime_problem", return_value=None), \
                patch.object(launch, "launch_workspace", return_value=0) as gui:
            self.assertEqual(launch.main(["--desktop"]), 0)
        opened.assert_called_once()
        self.assertEqual(handed[0][launch.ENVIRONMENT_KEY], "9:1")
        self.assertIn(("cancellable", True), window.events)
        self.assertIn(("message", "Downloading only what changed…"), window.events)
        self.assertIn(("log", "Update installed.", "ok"), window.events)
        # The exec failed, so this launcher keeps the window and opens the workspace with it.
        self.assertFalse(window.handed_over)
        self.assertIs(gui.call_args.kwargs["window"], window)

    def test_desktop_repair_runs_setup_in_the_window_without_a_terminal(self):
        window = _RecordedWindow()
        with patch.object(launch.BootstrapWindow, "open", return_value=window), \
                patch.object(launch, "runtime_problem", side_effect=["The LLVM parser is unavailable.", None]), \
                patch.object(launch, "run_logged", return_value=0) as setup, \
                patch.object(launch.subprocess, "call", side_effect=AssertionError("Setup ran outside the window")), \
                patch.object(launch, "launch_workspace", return_value=0) as gui:
            self.assertEqual(launch.main(["--desktop", "--project", "Sketch Ω"]), 0)
        self.assertEqual(setup.call_args.args[0][-1], str(self.root / "direct/ubuntu/setup.py"))
        self.assertIs(setup.call_args.kwargs["window"], window)
        self.assertIn(("log", "The LLVM parser is unavailable.", "dim"), window.events)
        self.assertEqual(gui.call_args.args[0], ["--project", "Sketch Ω"])
        self.assertIs(gui.call_args.kwargs["window"], window)

    def test_failed_setup_leaves_its_error_in_the_window_and_never_launches(self):
        window = _RecordedWindow()
        with patch.object(launch.BootstrapWindow, "open", return_value=window), \
                patch.object(launch, "runtime_problem", return_value="Broken runtime"), \
                patch.object(launch, "run_logged", return_value=4), \
                patch.object(launch, "report_error", side_effect=AssertionError("A second error dialog")), \
                patch.object(launch, "launch_workspace", side_effect=AssertionError("GUI launched")):
            self.assertEqual(launch.main(["--desktop"]), 4)
        self.assertEqual(window.finished[0], False)

    def test_first_run_falls_back_to_a_terminal_only_when_the_window_cannot_be_prepared(self):
        with patch.object(launch.BootstrapWindow, "open", return_value=None), \
                patch.object(launch, "open_first_run_window", return_value=(None, self.root)) as first, \
                patch.object(launch, "runtime_problem", return_value="No runtime"), \
                patch.object(launch, "bootstrap_terminal", return_value=True) as terminal, \
                patch.object(launch, "launch_workspace", side_effect=AssertionError("GUI launched early")):
            self.assertEqual(launch.main(["--desktop", "--repair"]), 0)
        first.assert_called_once()
        self.assertEqual(terminal.call_args.args[0], ["--repair"])

    def test_first_run_without_private_qt_opens_the_bootstrap_window_in_the_installation(self):
        """A first desktop run prepares the window's Qt and continues in the window, not a terminal."""
        window, process, record = self.recorder()
        installed = self.root / "Installed Ω"
        installed.mkdir()
        handed = []

        def forward(target, arguments, env, **options):
            handed.append((target, arguments, options))
            return 0

        with patch.object(launch.BootstrapWindow, "open", return_value=None), \
                patch.object(launch, "open_first_run_window", return_value=(window, installed)), \
                patch.object(launch, "runtime_problem", return_value="No runtime"), \
                patch.object(launch, "forward_to_installation", side_effect=forward), \
                patch.object(launch, "launch_workspace", side_effect=AssertionError("GUI launched early")):
            self.assertEqual(launch.main(["--desktop", "--lite", "--project", "Sketch Ω"]), 0)
        self.assertEqual(len(handed), 1)
        target, arguments, options = handed[0]
        self.assertEqual(target, installed)
        self.assertEqual(arguments, ["--lite", "--project", "Sketch Ω"])
        self.assertIs(options["window"], window)
        process.stdin.close()
        process.wait(timeout=10)

    def test_first_run_window_never_installs_without_a_desktop(self):
        with patch.dict(launch.os.environ, {}, clear=False), \
                patch.object(launch.subprocess, "Popen", side_effect=AssertionError("Installer started")), \
                patch.object(launch, "persistent_setup_root", side_effect=AssertionError("Installed")):
            launch.os.environ.pop("DISPLAY", None)
            launch.os.environ.pop("WAYLAND_DISPLAY", None)
            self.assertEqual(launch.open_first_run_window({}), (None, launch.ROOT))

    def test_terminal_launch_stays_a_terminal_launch_when_forwarded(self):
        installed = self.root / "Installed Ω"
        (installed / "direct/ubuntu").mkdir(parents=True)
        (installed / "direct/ubuntu/launch.py").write_text(
            'parser.add_argument("--lite")\n', encoding="utf-8")
        commands = []

        def exec_installed(path, command, env):
            commands.append(command)
            raise SystemExit(0)

        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        for terminal, mode in ((True, "--bootstrap-window"), (False, "--desktop")):
            with self.subTest(terminal=terminal), patch.object(launch.os, "execvpe", side_effect=exec_installed):
                with self.assertRaises(SystemExit):
                    launch.forward_to_installation(installed, ["--lite"], {}, repair=False, project=None,
                                                   window=None, terminal=terminal)
            self.assertEqual(commands[-1][3:], [mode, "--lite"])

    def test_portable_copy_with_a_stale_runtime_hands_over_to_the_installed_copy(self):
        installed = self.root / "Installed Ω"
        commands = []

        def exec_installed(path, command, env):
            commands.append((command, os.getcwd()))
            raise SystemExit(0)

        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        project = str(Path("Sketch $HOME").absolute())
        installed.mkdir()
        with patch.object(launch, "owned_installation_elsewhere", return_value=installed), \
                patch.object(launch.BootstrapWindow, "open", return_value=None), \
                patch.object(launch, "runtime_problem", return_value="No module named 'clang'"), \
                patch.object(launch.os, "execvpe", side_effect=exec_installed), \
                patch.object(launch, "launch_workspace", side_effect=AssertionError("Portable copy launched")):
            with self.assertRaises(SystemExit):
                launch.main(["--desktop", "--project", "Sketch $HOME"])
        command, directory = commands[0]
        self.assertEqual(command[2:5], [str(installed / "direct/ubuntu/launch.py"), "--desktop", "--project"])
        self.assertEqual(command[5], project)
        self.assertEqual(Path(directory), installed)

if __name__ == "__main__":
    unittest.main(verbosity=2)
