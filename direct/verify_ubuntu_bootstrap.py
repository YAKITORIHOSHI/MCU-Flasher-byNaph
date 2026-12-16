#!/usr/bin/env python3
"""Hardware-free Ubuntu prerequisites/venv repair fixtures; no live installers."""
from __future__ import annotations

import os
import ast
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import venv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from direct.ubuntu import preflight, setup


class UbuntuReleasePackageChecks(unittest.TestCase):
    """OS-release/package fixtures also run on Windows, without Linux syscalls."""

    def test_release_packages_cover_supported_hosts_without_installing(self):
        for version, expected in (("24.04", ("libasound2t64", "libglib2.0-0t64")),
                                  ("26.04", ("libasound2t64", "libglib2.0-0t64"))):
            with self.subTest(version=version), \
                    patch.object(preflight.platform, "freedesktop_os_release", return_value={"ID": "ubuntu", "VERSION_ID": version}), \
                    patch.object(subprocess, "run", side_effect=AssertionError("Installer was invoked")):
                missing = preflight.MissingSystemDependencies(["libasound2", "libglib2.0-0", "libasound2"])
                self.assertEqual(missing.packages, expected)
                self.assertIn("sudo apt install " + " ".join(expected), str(missing))

    def test_ubuntu_26_python_314_wayland_host_reports_precise_missing_packages(self):
        # Every platform, native loader and package lookup is a fixture.
        with patch.object(preflight, "sys", SimpleNamespace(platform="linux", version_info=(3, 14))), \
                patch.object(preflight.platform, "freedesktop_os_release", return_value={"ID": "ubuntu", "VERSION_ID": "26.04"}), \
                patch.object(preflight.os, "uname", return_value=SimpleNamespace(machine="x86_64"), create=True), \
                patch.object(preflight.importlib.util, "find_spec", return_value=object()), \
                patch.object(preflight.shutil, "which", return_value="/fixture/tool"), \
                patch.object(preflight.ctypes.util, "find_library", side_effect=lambda name: None if name in {"asound", "glib-2.0"} else name), \
                patch.object(preflight.ctypes, "CDLL", return_value=object()), \
                patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": "wayland-fixture"}), \
                patch.object(subprocess, "run", side_effect=AssertionError("Installer was invoked")):
            with self.assertRaises(preflight.MissingSystemDependencies) as missing:
                preflight.host_preflight(require_display=True)
        self.assertEqual(missing.exception.packages, ("libglib2.0-0t64", "libasound2t64"))


class BootstrapEnvironmentChecks(unittest.TestCase):
    def test_click_compatibility_rejects_deprecated_or_outdated_platformio_dependencies(self):
        for version in ("8.0.4", "8.1.7", "8.2.0", "8.5.0", "9.0.0"):
            with self.subTest(version=version), \
                    patch.object(preflight, "sys", SimpleNamespace(platform="linux")), \
                    patch.object(preflight.metadata, "version", return_value=version), \
                    patch.object(subprocess, "run", side_effect=AssertionError("Installer was invoked")):
                with self.assertRaisesRegex(RuntimeError, "Setup installs Click >=8.1.8,<8.2 when MCU Flasher opens"):
                    preflight.check_platformio_click_compatibility()

    def test_click_compatibility_accepts_stable_81_and_preserves_windows_boundary(self):
        for version in ("8.1.8", "8.1.9", "8.1.8.post1", "8.1.8+ubuntu.1"):
            with self.subTest(version=version), \
                    patch.object(preflight, "sys", SimpleNamespace(platform="linux")), \
                    patch.object(preflight.metadata, "version", return_value=version):
                preflight.check_platformio_click_compatibility()
        with patch.object(preflight, "sys", SimpleNamespace(platform="win32")), \
                patch.object(preflight.metadata, "version", side_effect=AssertionError("Windows dependency checked")):
            preflight.check_platformio_click_compatibility()

    def test_unknown_click_dependency_has_actionable_repair(self):
        for result in (None, "unrecognized", "8.1.9rc1", "8.1.8.postbroken", preflight.metadata.PackageNotFoundError("click")):
            kwargs = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
            with self.subTest(result=str(result)), \
                    patch.object(preflight, "sys", SimpleNamespace(platform="linux")), \
                    patch.object(preflight.metadata, "version", **kwargs):
                with self.assertRaisesRegex(RuntimeError, "Setup repairs this when MCU Flasher opens"):
                    preflight.check_platformio_click_compatibility()

    def test_runtime_rejects_deprecated_click_before_native_imports(self):
        owning_root = ROOT / "temp/audit/click-compatibility-owner"
        private = str(owning_root / ".venv-linux")
        with patch.object(preflight, "sys", SimpleNamespace(platform="linux", version_info=(3, 14),
                                                            prefix=private, base_prefix="system")), \
                patch("direct.ubuntu.runtime_architecture.check_runtime_architecture"), \
                patch.object(preflight.importlib.util, "find_spec", return_value=None), \
                patch.object(preflight.metadata, "version", return_value="8.5.0"), \
                patch("src.modules.mbed_compat.prepare_dependencies", side_effect=AssertionError("Native imports ran")):
            with self.assertRaisesRegex(RuntimeError, "Click 8.5.0.*Setup installs Click"):
                preflight.runtime_preflight(owning_root)

    def test_qt_compatibility_rejects_old_python_before_native_imports(self):
        for python in ((3, 10), (3, 11)):
            with self.subTest(python=python), \
                    patch.object(preflight, "sys", SimpleNamespace(platform="linux", version_info=python)), \
                    patch.object(preflight.metadata, "version", return_value="6.12.0"), \
                    patch.object(subprocess, "run", side_effect=AssertionError("Installer was invoked")):
                with self.assertRaisesRegex(RuntimeError, "Setup installs PySide6 below 6.12"):
                    preflight.check_qt_python_compatibility()
        owning_root = ROOT / "temp/audit/qt-compatibility-owner"
        private = str(owning_root / ".venv-linux")
        with patch.object(preflight, "sys", SimpleNamespace(platform="linux", version_info=(3, 11),
                                                            prefix=private, base_prefix="system")), \
                patch.object(preflight.metadata, "version", return_value="6.12.0"), \
                patch("src.modules.mbed_compat.prepare_dependencies", side_effect=AssertionError("Native validation ran")):
            with self.assertRaisesRegex(RuntimeError, "incompatible"):
                preflight.runtime_preflight(owning_root)

    def test_supported_qt_versions_and_hosts_do_not_trigger_repair(self):
        for host, python, qt in (("linux", (3, 10), "6.11.2"), ("linux", (3, 11), "6.8.3"),
                                ("linux", (3, 12), "6.12.0"), ("linux", (3, 14), "6.12.0"),
                                ("win32", (3, 11), "6.12.0")):
            with self.subTest(host=host, python=python), \
                    patch.object(preflight, "sys", SimpleNamespace(platform=host, version_info=python)), \
                    patch.object(preflight.metadata, "version", return_value=qt):
                preflight.check_qt_python_compatibility()

    def test_unknown_old_python_qt_version_has_actionable_repair(self):
        for result in ("unrecognized", preflight.metadata.PackageNotFoundError("PySide6")):
            kwargs = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
            with self.subTest(result=str(result)), \
                    patch.object(preflight, "sys", SimpleNamespace(platform="linux", version_info=(3, 11))), \
                    patch.object(preflight.metadata, "version", **kwargs):
                with self.assertRaisesRegex(RuntimeError, "Setup repairs this when MCU Flasher opens"):
                    preflight.check_qt_python_compatibility()

    def test_native_requirements_and_direct_entry_preserve_compatibility_boundary(self):
        from pip._vendor.packaging.requirements import Requirement
        requirements = [Requirement(line) for line in (ROOT / "direct/ubuntu/requirements.txt").read_text().splitlines()
                        if line.strip() and not line.startswith("#")]
        qt = [item for item in requirements if item.name == "PySide6"]
        click = next(item for item in requirements if item.name.lower() == "click")
        for version, accepted in (("8.0.4", False), ("8.1.7", False), ("8.1.8", True),
                                  ("8.2.0", False), ("8.5.0", False)):
            self.assertEqual(version in click.specifier, accepted)
        for python in ("3.10", "3.11", "3.12", "3.14"):
            matching = [item for item in qt if item.marker.evaluate({"python_version": python})]
            self.assertEqual(len(matching), 1)
            self.assertIn("6.11.2", matching[0].specifier)
            self.assertEqual("6.12.0" in matching[0].specifier, python in ("3.12", "3.14"))
        entry = ast.parse((ROOT / "main/mcu_flash_gui.py").read_text(encoding="utf-8"))
        guarded = next(node.lineno for node in ast.walk(entry) if isinstance(node, ast.Call)
                       and isinstance(node.func, ast.Name) and node.func.id == "check_qt_python_compatibility")
        bridge = next(node.lineno for node in ast.walk(entry) if isinstance(node, ast.ImportFrom)
                      and node.module == "main.web_bridge")
        widgets = next(node.lineno for node in ast.walk(entry) if isinstance(node, ast.ImportFrom)
                       and node.module == "PySide6.QtWidgets")
        self.assertLess(guarded, min(bridge, widgets))

    def test_private_pip_and_platformio_interpreters_ignore_foreign_destinations(self):
        from platformio.proc import get_pythonexe_path

        values = {"PIP_TARGET": "/external-target", "PIP_PREFIX": "/external-prefix", "PIP_ROOT": "/external-root",
                  "PIP_USER": "1", "PIP_CONFIG_FILE": "/user/pip.conf", "PATH": "/account/bin:/usr/bin",
                  "PYTHONEXEPATH": "C:/copied/python.exe", "PIO_PYTHON_EXE": "C:/copied/python.exe",
                  "PLATFORMIO_PYTHON_EXE": "C:/copied/python.exe", "PLATFORMIO_PENV_DIR": "C:/copied/penv",
                  "HTTPS_PROXY": "https://proxy.invalid", "PIP_INDEX_URL": "https://packages.invalid/simple",
                  "PIP_CERT": "/account/certificate.pem", "REQUESTS_CA_BUNDLE": "/account/requests.pem"}
        with patch.dict(os.environ, values):
            env = setup.clean_native_bootstrap_environment()
        for name in ("PIP_TARGET", "PIP_PREFIX", "PIP_ROOT", "PIP_USER", "PYTHONEXEPATH",
                     "PIO_PYTHON_EXE", "PLATFORMIO_PYTHON_EXE", "PLATFORMIO_PENV_DIR"):
            self.assertNotIn(name, env)
        self.assertEqual(env["PIP_CONFIG_FILE"], os.devnull)
        for name in ("PATH", "HTTPS_PROXY", "PIP_INDEX_URL", "PIP_CERT", "REQUESTS_CA_BUNDLE"):
            self.assertEqual(env[name], values[name])
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(get_pythonexe_path(), os.path.normpath(sys.executable))
        self.assertEqual(env["PYTHONNOUSERSITE"], "1")


@unittest.skipUnless(sys.platform.startswith("linux"), "Native Linux venv and SONAME fixtures")
class UbuntuBootstrapChecks(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / "temp/audit/ubuntu-bootstrap"
        scratch.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_native_platformio_missing_platform_guard_survives_deprecations_as_errors(self):
        from src.modules.offline_bootstrap import clean_bootstrap_environment
        from src.modules.offline_runtime import offline_pio_command
        core = self.root / "core"
        core.mkdir()
        source = self.root / "src"
        source.mkdir()
        (source / "main.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
        (self.root / "platformio.ini").write_text(
            "[env:offline]\nplatform = atmelavr\nboard = uno\nframework = arduino\n", encoding="utf-8")
        env = clean_bootstrap_environment()
        for name in tuple(env):
            if name.startswith("PLATFORMIO_") and name.endswith("_DIR"):
                env.pop(name)
        env.update(PLATFORMIO_CORE_DIR=str(core),
                   XDG_CONFIG_HOME=str(self.root / "config"), XDG_DATA_HOME=str(self.root / "data"),
                   XDG_CACHE_HOME=str(self.root / "cache"), PYTHONDONTWRITEBYTECODE="1",
                   PYTHONWARNINGS="error::DeprecationWarning,error::ResourceWarning")
        result = subprocess.run(offline_pio_command() + ["run", "-d", str(self.root)],
                                cwd=self.root, env=env, capture_output=True, text=True, timeout=30, check=False)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bootstrap", output)
        self.assertNotIn("DeprecationWarning", output)
        self.assertNotIn("Traceback", output)
        self.assertFalse(any(core.rglob("package.json")))

    def host_mocks(self):
        patches = (
            patch.object(preflight.os, "uname", return_value=SimpleNamespace(machine="x86_64")),
            patch.object(preflight.importlib.util, "find_spec", return_value=object()),
            patch.object(preflight.shutil, "which", return_value="/fixture/native-tool"),
            patch.object(preflight.ctypes.util, "find_library", side_effect=lambda name: "lib" + name + ".so"),
            patch.object(preflight.ctypes, "CDLL", return_value=object()),
        )
        for mock in patches:
            mock.start()
            self.addCleanup(mock.stop)

    def test_available_native_prerequisites_never_start_installers(self):
        self.host_mocks()
        with patch.object(subprocess, "run", side_effect=AssertionError("Installer was invoked")):
            self.assertIsNone(preflight.host_preflight())

    def test_setup_stops_before_venv_and_pip_when_host_is_incomplete(self):
        output = io.StringIO()
        with patch.object(setup.os, "geteuid", return_value=1000), \
                patch("src.modules.runtime_resources.enforce_minimum_cpu_requirement", return_value=True), \
                patch.object(preflight, "host_preflight", side_effect=RuntimeError("sudo apt install libxcb-cursor0")), \
                patch.object(setup.venv, "EnvBuilder", side_effect=AssertionError("Live environment was touched")), \
                patch.object(subprocess, "run", side_effect=AssertionError("Installer was invoked")), \
                patch.dict(os.environ, {"MCU_FLASHER_OFFLINE_RUNTIME": "", "MCU_FLASHER_WORKSPACE_RUNTIME": ""}), \
                contextlib.redirect_stderr(output):
            self.assertEqual(setup.main([]), 1)
        from src.modules.ubuntu_release import linux_label  # This host's own name, on Mint and Fedora too.
        self.assertIn(f"{linux_label()} prerequisites", output.getvalue())
        self.assertIn("sudo apt install libxcb-cursor0", output.getvalue())

    def test_damaged_qt_files_get_one_forced_reinstall_before_the_final_check(self):
        calls = []

        def run(command, **options):
            calls.append(command)
            if len(calls) == 1 and options.get("check"):  # The first runtime check finds a missing Qt file.
                raise setup.subprocess.CalledProcessError(1, command)
            return SimpleNamespace(returncode=0, stdout="6.11.2\n")

        with patch.object(setup.subprocess, "run", side_effect=run), contextlib.redirect_stdout(io.StringIO()):
            setup.validate_runtime(Path("/env/bin/python"), "check()", env={})
        self.assertEqual(calls[0], calls[-1])
        pip = calls[2]
        self.assertIn("--force-reinstall", pip)
        self.assertEqual(pip[-4:], ["PySide6==6.11.2", "PySide6-Essentials==6.11.2",
                                    "PySide6-Addons==6.11.2", "shiboken6==6.11.2"])
        with patch.object(setup.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as healthy:
            setup.validate_runtime(Path("/env/bin/python"), "check()", env={})
        healthy.assert_called_once()

    def test_missing_native_libraries_show_exact_recovery_packages(self):
        self.host_mocks()
        with patch.object(preflight.ctypes.util, "find_library", side_effect=lambda name: None if name in ("asound", "xcb-cursor") else name), \
                patch.object(preflight.platform, "freedesktop_os_release", return_value={"ID": "ubuntu", "VERSION_ID": "24.04"}), \
                patch.object(subprocess, "run", side_effect=AssertionError("Installer was invoked")):
            with self.assertRaisesRegex(RuntimeError, "sudo apt install libasound2t64 libxcb-cursor0"):
                preflight.host_preflight()

    def test_missing_native_tools_report_once(self):
        self.host_mocks()
        with patch.object(preflight.shutil, "which", side_effect=lambda name: None if name in ("make", "gcc", "g++", "git") else name):
            with self.assertRaises(RuntimeError) as result:
                preflight.host_preflight()
        self.assertIn("sudo apt install git build-essential", str(result.exception))
        self.assertNotIn("python3-tk", str(result.exception))
        self.assertEqual(str(result.exception).split("sudo apt install ")[1].split("\n")[0].count("build-essential"), 1)

    def test_webengine_direct_libraries_are_detected_before_private_imports(self):
        self.host_mocks()
        names = {"Xcomposite", "Xdamage", "Xtst", "xkbfile", "gbm", "xcb-dri3", "glib-2.0"}
        with patch.object(preflight.ctypes.util, "find_library", side_effect=lambda name: None if name in names else name), \
                patch.object(preflight.platform, "freedesktop_os_release", return_value={"ID": "ubuntu", "VERSION_ID": "24.04"}):
            with self.assertRaises(preflight.MissingSystemDependencies) as missing:
                preflight.host_preflight()
        self.assertEqual(set(missing.exception.packages), {"libxcomposite1", "libxdamage1", "libxtst6",
                         "libxkbfile1", "libgbm1", "libxcb-dri3-0", "libglib2.0-0t64"})

    def test_ubuntu_22_is_rejected_before_package_guidance(self):
        with patch.object(preflight.platform, "freedesktop_os_release", return_value={"ID": "ubuntu", "VERSION_ID": "22.04"}):
            with self.assertRaisesRegex(RuntimeError, "requires Ubuntu 24.04 or newer"):
                preflight.normalize_packages(["libasound2", "libglib2.0-0"])

    def test_unsupported_architecture_stops_before_dependency_work(self):
        with patch.object(preflight.os, "uname", return_value=SimpleNamespace(machine="armv7l")), \
                patch.object(preflight.importlib.util, "find_spec", side_effect=AssertionError("Dependency work ran")), \
                patch.object(subprocess, "run", side_effect=AssertionError("Installer was invoked")):
            with self.assertRaisesRegex(RuntimeError, "64-bit Intel/AMD"):
                preflight.host_preflight()

    def test_launch_requires_a_desktop_but_setup_can_be_headless(self):
        self.host_mocks()
        with patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            preflight.host_preflight()
            with self.assertRaisesRegex(RuntimeError, "desktop session"):
                preflight.host_preflight(require_display=True)

    def test_runtime_must_use_the_owning_private_environment(self):
        with self.assertRaisesRegex(RuntimeError, "own .venv-linux"):
            preflight.runtime_preflight(self.root)

    def test_scons_only_install_requires_board_bootstrap_in_online_mode(self):
        with patch("main.platforms.ubuntu_arduino.find_arduino_cli", return_value="fixture-arduino"), \
                patch("main.platforms.ubuntu_opencode.find_opencode_cli", return_value="fixture-opencode"), \
                patch("src.modules.offline_bootstrap.ready", return_value=False) as boards, \
                patch("src.modules.offline_bootstrap.catalog_ready", return_value=False) as catalog, \
                patch("src.modules.offline_mode.offline_enabled", return_value=False), \
                patch("src.modules.offline_mode.startup_ready", return_value=True):
            self.assertFalse(preflight.bootstrap_ready(self.root))
        boards.assert_called_once_with(self.root, None)
        catalog.assert_called_once_with(self.root, None)

    def test_quick_board_list_opens_online_but_not_offline_mode(self):
        """Bootstrap's quick mode (board list, no toolchains) suffices unless Offline Mode is on."""
        for offline, expected in ((False, True), (True, False)):
            with self.subTest(offline=offline), \
                    patch("main.platforms.ubuntu_arduino.find_arduino_cli", return_value="fixture-arduino"), \
                    patch("main.platforms.ubuntu_opencode.find_opencode_cli", return_value="fixture-opencode"), \
                    patch("src.modules.offline_bootstrap.ready", return_value=False), \
                    patch("src.modules.offline_bootstrap.catalog_ready", return_value=True), \
                    patch("src.modules.offline_mode.offline_enabled", return_value=offline), \
                    patch("src.modules.offline_mode.startup_ready", return_value=True):
                self.assertIs(preflight.bootstrap_ready(self.root), expected)
                self.assertIs(preflight.lite_bootstrap_ready(self.root), expected)

    def test_certified_boards_still_require_selected_runtime_mode_ready(self):
        with patch("main.platforms.ubuntu_arduino.find_arduino_cli", return_value="fixture-arduino"), \
                patch("main.platforms.ubuntu_opencode.find_opencode_cli", return_value="fixture-opencode"), \
                patch("src.modules.offline_bootstrap.ready", return_value=True), \
                patch("src.modules.offline_mode.startup_ready", return_value=False):
            self.assertFalse(preflight.bootstrap_ready(self.root))
        with patch("main.platforms.ubuntu_arduino.find_arduino_cli", return_value="fixture-arduino"), \
                patch("main.platforms.ubuntu_opencode.find_opencode_cli", return_value="fixture-opencode"), \
                patch("src.modules.offline_bootstrap.ready", return_value=True), \
                patch("src.modules.offline_mode.startup_ready", return_value=True):
            self.assertTrue(preflight.bootstrap_ready(self.root))

    def test_missing_native_cli_routes_a_certified_installation_to_bootstrap(self):
        for arduino, opencode in ((None, "opencode"), ("arduino", None)):
            with self.subTest(arduino=arduino, opencode=opencode), \
                    patch("main.platforms.ubuntu_arduino.find_arduino_cli", return_value=arduino), \
                    patch("main.platforms.ubuntu_opencode.find_opencode_cli", return_value=opencode), \
                    patch("src.modules.offline_bootstrap.ready", return_value=True), \
                    patch("src.modules.offline_mode.startup_ready", return_value=True):
                self.assertFalse(preflight.bootstrap_ready(self.root))

    def test_clipboard_requirements_cover_x11_and_wayland_without_live_processes(self):
        self.host_mocks()
        for absent, expected in (({"xclip", "xsel"}, {"xclip"}),
                                 ({"wl-copy"}, {"wl-clipboard"}),
                                 ({"wl-paste"}, {"wl-clipboard"}),
                                 ({"xclip", "xsel", "wl-copy", "wl-paste"}, {"xclip", "wl-clipboard"})):
            with self.subTest(absent=absent), \
                    patch.object(preflight.shutil, "which", side_effect=lambda name: None if name in absent else name), \
                    patch.object(subprocess, "run", side_effect=AssertionError("Clipboard probe spawned a child")):
                with self.assertRaises(preflight.MissingSystemDependencies) as missing:
                    preflight.host_preflight()
                self.assertEqual(set(missing.exception.packages), expected)

    def test_missing_assistant_search_tool_is_prepared_through_bootstrap(self):
        self.host_mocks()
        with patch.object(preflight.shutil, "which", side_effect=lambda name: None if name == "rg" else name):
            with self.assertRaises(preflight.MissingSystemDependencies) as missing:
                preflight.host_preflight()
        self.assertEqual(missing.exception.packages, ("ripgrep",))

    def test_actual_qt_linker_failure_reports_the_missing_soname(self):
        library = self.root / "libqxcb.so"
        library.write_bytes(b"fixture")
        with patch.object(subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="libxcb-cursor.so.0 => not found\n", stderr="")):
            with self.assertRaisesRegex(RuntimeError, "libxcb-cursor.so.0 => not found"):
                preflight._check_linked_libraries((library,))

    def test_dead_interpreter_links_are_repaired_without_clearing_packages(self):
        directory = self.root / ".venv-linux"
        (directory / "bin").mkdir(parents=True)
        (directory / "pyvenv.cfg").write_text("home = /old/computer/python\n")
        retained = directory / "lib/retained-dependency.txt"
        retained.parent.mkdir()
        retained.write_bytes(b"keep the existing dependency bytes")
        names = {"python", "python3", f"python3.{sys.version_info[1]}", Path(sys._base_executable).name}
        for name in names:
            (directory / "bin" / name).symlink_to("/missing/old/python")
        setup.prepare_environment_directory(directory)
        self.assertFalse(any((directory / "bin" / name).is_symlink() for name in names))
        # This standard-library venv fixture installs no pip or application deps.
        venv.EnvBuilder(with_pip=False, symlinks=True).create(directory)
        result = subprocess.run([str(directory / "bin/python"), "-B", "-c", "import sys; print(sys.prefix)"],
                                capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(Path(result.stdout.strip()), directory)
        self.assertEqual(retained.read_bytes(), b"keep the existing dependency bytes")

    def test_unknown_content_and_external_links_are_preserved(self):
        directory = self.root / ".venv-linux"
        directory.mkdir()
        sentinel = directory / "user.txt"
        sentinel.write_text("user-owned")
        with self.assertRaisesRegex(RuntimeError, "unrecognized"):
            setup.prepare_environment_directory(directory)
        self.assertEqual(sentinel.read_text(), "user-owned")
        (directory / "pyvenv.cfg").write_text("home = /fixture\n")
        target = self.root / "outside"
        target.mkdir()
        (directory / "lib").symlink_to(target)
        with self.assertRaisesRegex(RuntimeError, "local directory"):
            setup.prepare_environment_directory(directory)
        self.assertTrue((directory / "lib").is_symlink())
        self.assertEqual(sentinel.read_text(), "user-owned")

    def test_escaped_metadata_and_lib64_are_rejected_before_link_repair(self):
        directory = self.root / ".venv-linux"
        (directory / "bin").mkdir(parents=True)
        metadata = self.root / "external.cfg"
        metadata.write_text("preserve me")
        (directory / "pyvenv.cfg").symlink_to(metadata)
        with self.assertRaisesRegex(RuntimeError, "local file"):
            setup.prepare_environment_directory(directory)
        self.assertEqual(metadata.read_text(), "preserve me")
        (directory / "pyvenv.cfg").unlink()
        (directory / "pyvenv.cfg").write_text("home = /fixture\n")
        (directory / "bin/python").symlink_to("/missing/python")
        (directory / "lib64").symlink_to(self.root / "external-library")
        with self.assertRaisesRegex(RuntimeError, "outside this environment"):
            setup.prepare_environment_directory(directory)
        self.assertTrue((directory / "bin/python").is_symlink())


if __name__ == "__main__":
    unittest.main(verbosity=2)
