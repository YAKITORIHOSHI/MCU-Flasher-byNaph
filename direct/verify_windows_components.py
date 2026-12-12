#!/usr/bin/env python3
"""Verify Windows component sources and permission prompts with owned fixtures.

No installer, winget, network or prompt is used: archives are built here, commands
are recorded, and the Windows functions run extracted with recorded native calls.
"""
from __future__ import annotations

import ast
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

from src.modules import windows_components as components


def bootstrap_functions(names, scope):
    """Run named Bootstrap functions without importing Windows Bootstrap."""
    source = ROOT / "src/modules/bootstrap.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    for node in nodes:
        node.returns = None
        for argument in (*node.args.args, *node.args.kwonlyargs):
            argument.annotation = None
    assert {node.name for node in nodes} == set(names), names
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), scope)
    return scope


class Fixture(unittest.TestCase):
    def setUp(self):
        parent = ROOT / "temp/audit/windows-components"
        parent.mkdir(parents=True, exist_ok=True)
        fixture = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)


class LedgerChecks(Fixture):
    def setUp(self):
        super().setUp()
        self.ledger = components.PromptLedger(self.root / "state/machine_setup.json")

    def test_a_declined_or_failed_question_is_settled_for_the_same_installer(self):
        self.assertEqual(self.ledger.settled("ch34x", "a"), "")
        for outcome in ("declined", "failed"):
            self.ledger.record("ch34x", outcome, "a")
            self.assertEqual(self.ledger.settled("ch34x", "a"), outcome)
            self.assertEqual(components.PromptLedger(self.ledger.path).settled("ch34x", "a"), outcome)
        self.assertEqual(self.ledger.settled("ch34x", "b"), "", "A new installer is a new question")
        self.assertEqual(self.ledger.settled("cp210x", "a"), "")

    def test_setup_closed_during_the_question_asks_once_more_only(self):
        self.ledger.record("cp210x", "asked", "a")
        self.assertEqual(self.ledger.settled("cp210x", "a"), "")
        self.ledger.record("cp210x", "asked", "a")
        self.assertEqual(self.ledger.settled("cp210x", "a"), "unanswered")

    def test_success_and_explicit_setup_clear_the_answer(self):
        self.ledger.record("cp210x", "failed")
        self.ledger.record("cp210x", "done")
        self.assertEqual(self.ledger.settled("cp210x"), "")
        self.ledger.record("node", "declined")
        self.ledger.forget()
        self.assertEqual(self.ledger.settled("node"), "")
        self.ledger.forget()

    def test_damaged_state_asks_rather_than_failing(self):
        self.ledger.path.parent.mkdir(parents=True)
        for text in ("", "[]", '{"schema": 2}', '{"schema": 1, "components": {"node": 4}}'):
            self.ledger.path.write_text(text, encoding="utf-8")
            self.assertEqual(self.ledger.settled("node"), "")
            self.assertTrue(self.ledger.record("node", "declined"))
            self.assertEqual(self.ledger.settled("node"), "declined")
        with patch.object(components.os, "replace", side_effect=OSError("read only")):
            self.assertFalse(self.ledger.record("node", "failed"))
        self.assertEqual([item.name for item in self.ledger.path.parent.iterdir()], [self.ledger.path.name])

    def test_drivers_on_a_network_share_install_from_a_local_copy(self):
        # WCH reports "Driver Pre-install failure!" when started from \\server\share.
        self.assertTrue(components.on_network_share(r"\\natsuki\mcu-flasher\installers\CH34x\CH341SER.exe"))
        self.assertTrue(components.on_network_share(r"\\?\UNC\natsuki\mcu-flasher\installers"))
        self.assertFalse(components.on_network_share(r"\\?\C:\MCU_Flasher\installers"))
        installer = self.root / "share/CH34x/CH341SER.exe"
        installer.parent.mkdir(parents=True)
        installer.write_bytes(b"MZ wch")
        package = self.root / "share/CP210x_Universal_Windows_Driver"
        package.mkdir()
        (package / "silabser.inf").write_text("inf")
        local = self.root / "local-temp"
        self.assertEqual(components.local_driver_source(installer, temp_root=local, remote=lambda _p: False), installer)
        copied = components.local_driver_source(installer, temp_root=local, remote=lambda _p: True)
        self.assertEqual(copied, local / "MCU-Flasher/drivers/CH341SER.exe")
        self.assertEqual(copied.read_bytes(), b"MZ wch")
        staged = components.local_driver_source(package, temp_root=local, remote=lambda _p: True)
        self.assertEqual((staged / "silabser.inf").read_text(), "inf")
        source = (ROOT / "src/modules/bootstrap.py").read_text(encoding="utf-8-sig")
        self.assertIn("local = local_driver_source(package if complete else installer)", source)
        self.assertIn("package = local_driver_source(package)", source)

    def test_installers_are_named_by_their_bytes(self):
        first, second = self.root / "CH341SER.exe", self.root / "copy/ch341ser.EXE"
        second.parent.mkdir()
        first.write_bytes(b"MZ one")
        second.write_bytes(b"MZ one")
        self.assertEqual(components.installer_fingerprint(first), components.installer_fingerprint(second))
        second.write_bytes(b"MZ two")
        self.assertNotEqual(components.installer_fingerprint(first), components.installer_fingerprint(second))
        self.assertEqual(components.installer_fingerprint(self.root / "absent.exe"), "")


class WingetChecks(Fixture):
    def test_commands_name_one_exact_package_and_never_ask(self):
        for component, package in components.WINGET_IDS.items():
            command = components.winget_command("winget", component)
            self.assertEqual(command[:5], ["winget", "install", "--exact", "--id", package])
            for option in ("--silent", "--accept-source-agreements", "--accept-package-agreements", "--disable-interactivity"):
                self.assertIn(option, command)
            self.assertEqual(command[command.index("--source") + 1], "winget")
        with self.assertRaises(ValueError):
            components.winget_install("cp210x", winget="winget")

    def test_success_already_installed_failure_timeout_and_absence(self):
        def result(code, text=""):
            return lambda *_args, **_options: SimpleNamespace(returncode=code, stdout=text)
        self.assertEqual(components.winget_install("node", winget="winget", run=result(0)), (True, ""))
        self.assertEqual(components.winget_install("node", winget="winget", run=result(0x8A150061 - 2**32)), (True, ""))
        installed, detail = components.winget_install("node", winget="winget", run=result(0x8A150014 - 2**32, "No package found\n"))
        self.assertFalse(installed)
        self.assertIn("0x8a150014", detail)
        self.assertIn("No package found", detail)
        timeout = Mock(side_effect=subprocess.TimeoutExpired("winget", 5))
        self.assertIn("did not finish", components.winget_install("node", winget="winget", run=timeout, timeout=5)[1])
        with patch.object(components, "winget_path", return_value=None):
            self.assertEqual(components.winget_install("node"), (False, "winget is not available on this PC"))

    def test_node_certificate_failure_has_one_summary_and_keeps_the_raw_output(self):
        from src.modules.bootstrap_presentation import BootstrapPresentation

        raw = "-\r|\r██████░░░░  1024 KB / 3.97 MB\rUnexpected failure\n"
        run = Mock(return_value=SimpleNamespace(returncode=2316632158, stdout=raw))
        winget_install = components.winget_install
        gui = Mock()
        summary = BootstrapPresentation()
        gui._append.side_effect = lambda text, tag: summary.summaries(text, tag)
        scope = bootstrap_functions({"_install_nodejs_lts_with_winget", "_installer_diagnostics"}, {
            "_gui": gui, "section": Mock(), "ok": Mock(),
            "warn": lambda text: summary.summaries(text, "warn"), "_find_usable_npm_cmd": lambda: None,
        })
        with patch.object(components, "winget_install",
                          side_effect=lambda name, **options: winget_install(name, winget="winget", run=run, **options)):
            self.assertFalse(scope["_install_nodejs_lts_with_winget"]())
        details, tag = gui._append.call_args.args
        self.assertEqual(tag, "detail")
        self.assertIn("1024 KB / 3.97 MB", details)
        self.assertEqual(len(summary.events), 1)
        self.assertIn("rejected the server certificate (0x8a15005e)", summary.events[0].text)
        self.assertNotIn("1024 KB", summary.events[0].text)
        self.assertIn("--no-upgrade", run.call_args.args[0])

    def test_node_msi_progress_switches_from_download_to_install_to_check(self):
        gui = Mock()
        transitions = []
        gui.set_status.side_effect = transitions.append
        launch = Mock(return_value=0)
        digest = "a" * 64
        download = Mock(side_effect=lambda *args, **options: gui.set_status("Downloading Node.js… 100%"))
        scratch = SimpleNamespace(TemporaryDirectory=lambda **options: tempfile.TemporaryDirectory(dir=self.root, **options))
        scope = bootstrap_functions({"_install_nodejs_lts_direct"}, {
            "Path": Path, "tempfile": scratch,
            "sys": SimpleNamespace(platform="win32"), "_gui": gui, "section": transitions.append,
            "warn": Mock(), "status": Mock(), "ok": Mock(), "_download_file": download,
            "_is_valid_msi": lambda path: True, "_shell_execute_elevated_wait": launch,
            "_find_usable_npm_cmd": lambda: "C:/fixture/npm.cmd",
        })
        listing = f"{digest}  node-v22.16.0-x64.msi\n{digest}  node-v22.16.0-arm64.msi\n"
        with patch.object(components, "node_lts_release", return_value="v22.16.0"), \
                patch.object(components, "_fetch_text", return_value=listing):
            self.assertTrue(scope["_install_nodejs_lts_direct"]())
        self.assertEqual(transitions, ["Downloading the Node.js LTS installer", "Downloading Node.js… 100%",
                                       "Installing Node.js LTS with Windows Installer", "Checking Node.js and npm…"])
        self.assertEqual(download.call_args.kwargs["expected_sha256"], digest)
        self.assertEqual(launch.call_args.args[0], "msiexec")

    def test_windows_launcher_restores_python_only_from_the_committed_runtime(self):
        text = (ROOT / "direct/windows/run.vbs").read_text(encoding="utf-8")
        for gone in ("winget", "handsoff", "TargetDir="):
            self.assertNotIn(gone, text.replace("an installer or winget", ""), "the full Python installer is gone")
        refresh = text[text.index("Function RefreshPrivatePython"):]
        refresh = refresh[:refresh.index("End Function")]
        self.assertIn('source = rootDir & "src\\python-runtime"', refresh)
        self.assertLess(refresh.index("fso.MoveFolder target, previous"), refresh.index("fso.CopyFolder source, target"),
                        "The previous copy moves aside before anything is copied")
        self.assertLess(refresh.index("IsPythonExeValid(target"), refresh.index("For Each kept"),
                        "Packages move only into a copy that runs")
        self.assertIn('wanted = ReadFirstLine(rootDir & "src\\python-runtime\\mcu-runtime.txt")', text)
        self.assertTrue((ROOT / "src/python-runtime/mcu-runtime.txt").read_text(encoding="utf-8").startswith("Python 3.14"))
        self.assertNotIn("runas", text.lower())


class UserInstallChecks(Fixture):
    def archive(self, members):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as bundle:
            for name, content in members.items():
                bundle.writestr(name, content)
        return stream.getvalue()

    def publisher(self, name, payload, listing_name):
        digest = hashlib.sha256(payload).hexdigest()
        urls = []

        def fetch(url, **_options):
            urls.append(url)
            if url.endswith("index.json"):
                return json.dumps([{"version": "v27.0.0", "lts": False}, {"version": "v26.13.1", "lts": "Fixture"}])
            return f"{'0' * 64}  other.zip\n{digest}  {listing_name}\n"

        def download(url, target, expected):
            urls.append(url)
            self.assertEqual(expected, digest)
            self.assertTrue(url.endswith(name), url)
            Path(target).write_bytes(payload)
        return fetch, download, urls

    def test_arduino_cli_is_verified_and_replaces_only_its_own_files(self):
        folder = self.root / "Programs/Arduino CLI"
        name = "arduino-cli_1.6.0_Windows_64bit.zip"
        payload = self.archive({"arduino-cli.exe": b"MZ new", "LICENSE.txt": b"license", "unrelated.dll": b"x"})
        fetch, download, urls = self.publisher(name, payload, name)
        path = components.install_arduino_cli_for_user("1.6.0", folder=folder, download=download, fetch=fetch, machine="AMD64")
        self.assertEqual(path.read_bytes(), b"MZ new")
        self.assertEqual(sorted(item.name for item in folder.iterdir()), ["LICENSE.txt", "arduino-cli.exe"])
        self.assertEqual(urls[0], "https://github.com/arduino/arduino-cli/releases/download/v1.6.0/1.6.0-checksums.txt")
        (folder / "notes.txt").write_text("kept", encoding="utf-8")
        path.write_bytes(b"MZ old")
        components.install_arduino_cli_for_user("1.6.0", folder=folder, download=download, fetch=fetch, machine="AMD64")
        self.assertEqual(path.read_bytes(), b"MZ new")
        self.assertTrue((folder / "notes.txt").is_file())
        self.assertEqual([item.name for item in folder.parent.iterdir()], ["Arduino CLI"], "No staging folder may remain")

    def test_unlisted_unsafe_or_wrong_archives_leave_the_installed_copy(self):
        folder = self.root / "cli"
        folder.mkdir()
        (folder / "arduino-cli.exe").write_bytes(b"MZ current")
        name = "arduino-cli_1.6.0_Windows_ARM64.zip"
        for members, listing, error in (
            ({"arduino-cli.exe": b"MZ new"}, "something-else.zip", "no checksum"),
            ({"arduino-cli.exe": b"not a program"}, name, "no Windows executable"),
            ({"readme.txt": b"nothing"}, name, "arduino-cli.exe"),
        ):
            with self.subTest(error=error):
                fetch, download, _ = self.publisher(name, self.archive(members), listing)
                with self.assertRaisesRegex((OSError, ValueError), error):
                    components.install_arduino_cli_for_user("1.6.0", folder=folder, download=download, fetch=fetch, machine="arm64")
                self.assertEqual((folder / "arduino-cli.exe").read_bytes(), b"MZ current")
        for version in ("", "1.6", "../1.6.0", "1.6.0/evil"):
            with self.assertRaises(ValueError):
                components.install_arduino_cli_for_user(version, folder=folder, download=Mock(), fetch=Mock())
        with self.assertRaisesRegex(ValueError, "leaves its folder"):
            archive = self.root / "bad.zip"
            archive.write_bytes(self.archive({"../escaped.txt": b"x"}))
            components._unpack(archive, self.root / "cli")

    def test_a_locked_executable_is_renamed_aside(self):
        source, target = self.root / "new.exe", self.root / "tool.exe"
        source.write_bytes(b"new")
        target.write_bytes(b"old")
        real, calls = os.replace, []

        def locked(first, second):
            calls.append(Path(second).name)
            if len(calls) == 1:
                raise PermissionError("in use")
            real(first, second)
        with patch.object(components.os, "replace", side_effect=locked):
            components._publish(source, target)
        self.assertEqual(target.read_bytes(), b"new")
        source.write_bytes(b"newer")
        with patch.object(components.os, "replace", side_effect=[PermissionError("in use"), None, PermissionError("still"), None]), \
                self.assertRaises(PermissionError):
            components._publish(source, target)

    def test_node_is_unpacked_once_for_this_account(self):
        folder = self.root / "Programs/nodejs"
        stem = "node-v26.13.1-win-x64"
        payload = self.archive({f"{stem}/node.exe": b"MZ", f"{stem}/npm.cmd": b"@echo", f"{stem}/node_modules/npm/x": b""})
        fetch, download, _ = self.publisher(f"{stem}.zip", payload, f"{stem}.zip")
        path = components.install_node_for_user(folder=folder, download=download, fetch=fetch, machine="AMD64")
        self.assertEqual(path, folder / "node.exe")
        self.assertTrue((folder / "npm.cmd").is_file())
        with self.assertRaisesRegex(OSError, "already holds files"):
            components.install_node_for_user(folder=folder, download=download, fetch=fetch, machine="AMD64")
        self.assertEqual([item.name for item in folder.parent.iterdir()], ["nodejs"])


class WebView2Checks(Fixture):
    def setUp(self):
        super().setUp()
        self.installer = self.root / "MicrosoftEdgeWebview2Setup.exe"
        self.scope = bootstrap_functions({"ensure_webview2_runtime"}, {
            "sys": SimpleNamespace(platform="win32"),
            "check_webview2_runtime": Mock(return_value=False),
            "_is_process_elevated": Mock(return_value=False),
            "_wait_for_webview2_runtime": Mock(return_value=True),
            "_prepare_webview2_installer": Mock(return_value=self.installer),
            "_is_valid_exe": Mock(return_value=True),
            "subprocess": SimpleNamespace(run=Mock(return_value=subprocess.CompletedProcess(
                [], returncode=0, stdout="", stderr=""))),
            "ok": Mock(), "section": Mock(), "status": Mock(), "warn": Mock(),
        })
        self.ensure = self.scope["ensure_webview2_runtime"]
        self.winget = self.enterContext(patch.object(components, "winget_install", return_value=(True, "")))

    def test_installed_runtime_skips_installers(self):
        self.scope["check_webview2_runtime"].return_value = True
        self.assertTrue(self.ensure())
        self.winget.assert_not_called()
        self.scope["_prepare_webview2_installer"].assert_not_called()
        self.scope["_wait_for_webview2_runtime"].assert_not_called()

    def test_winget_checks_registration_and_uses_existing_permissions(self):
        for elevated, scope in ((False, "user"), (True, "machine")):
            with self.subTest(elevated=elevated):
                self.scope["_is_process_elevated"].return_value = elevated
                self.assertTrue(self.ensure())
                self.winget.assert_called_with("webview2", timeout=300, scope=scope)
                self.scope["_wait_for_webview2_runtime"].assert_called_with(timeout=45)
        self.scope["_prepare_webview2_installer"].assert_not_called()

    def test_silent_fallback_requires_registration_after_installer_success(self):
        wait = self.scope["_wait_for_webview2_runtime"]
        for registered in (True, False):
            with self.subTest(registered=registered):
                wait.side_effect = [False, registered]
                self.assertEqual(self.ensure(), registered)
                self.scope["subprocess"].run.assert_called_with(
                    [str(self.installer), "/silent", "/install"],
                    capture_output=True, text=True, timeout=180,
                )


class PromptChecks(Fixture):
    """The extracted Bootstrap functions, with recorded native calls."""

    def setUp(self):
        super().setUp()
        self.ledger = components.PromptLedger(self.root / "machine_setup.json")
        self.launched = []
        self.missing = ["ch34x"]
        self.messages = []
        say = lambda kind: lambda text="", *_: self.messages.append((kind, text))
        self.scope = {
            "Path": Path, "sys": SimpleNamespace(platform="win32"), "os": os, "subprocess": subprocess,
            "status": say("status"), "ok": say("ok"), "warn": say("warn"), "fail": say("fail"),
            "_prompt_ledger": lambda: self.ledger, "_component_installer": lambda name: f"{name}-installer",
            "_is_process_elevated": lambda: False, "_explicit_setup_requested": lambda: self.explicit,
            "_missing_machine_components": lambda: list(self.missing),
            "_ch34x_package": lambda: Path("CH34x"), "_ch34x_package_available": lambda _path: self.complete_ch34x,
            "_ORIGINAL_PYTHON_EXECUTABLE": "C:/app/src/_python/pythonw.exe", "__file__": str(ROOT / "src/modules/bootstrap.py"),
        }
        self.explicit = False
        self.complete_ch34x = False

    def request(self, elevated, gui=None):
        self.scope["_shell_execute_elevated_wait"] = elevated
        scope = bootstrap_functions({"_request_first_run_privileged_setup", "_machine_install_attempts"}, self.scope)
        return scope["_request_first_run_privileged_setup"](gui)

    def test_declined_setup_is_asked_once_until_repair(self):
        elevated = Mock(side_effect=PermissionError("UAC_DECLINED: fixture"))
        self.assertFalse(self.request(elevated))
        self.assertFalse(self.request(elevated), "Setup still needs a verified CH34x driver")
        self.assertFalse(self.request(elevated))
        elevated.assert_called_once()
        self.explicit = True
        self.assertFalse(self.request(elevated))
        self.assertEqual(elevated.call_count, 2)

    def test_installer_that_changes_nothing_is_not_repeated_on_every_start(self):
        elevated = Mock(return_value=0)
        self.assertFalse(self.request(elevated))
        for _ in range(3):
            self.assertFalse(self.request(elevated))
        elevated.assert_called_once()
        self.missing = ["ch34x", "cp210x"]
        self.assertFalse(self.request(elevated))
        elevated.assert_called_once()
        self.missing = ["cp210x"]  # The user installed CH34x outside Setup.
        self.request(elevated)
        self.assertEqual(elevated.call_count, 2, "A component never asked about is a new question")
        self.assertEqual(elevated.call_args.args[1][1:], ["--privileged-first-run", "cp210x"])

    def test_ch34x_wait_tells_the_user_to_use_the_vendor_window(self):
        gui = Mock()
        self.assertFalse(self.request(Mock(return_value=1), gui))
        self.assertIn("click Install", gui.log_status.call_args.args[0])
        self.assertEqual([call.args for call in gui.set_progress_percent.call_args_list], [(None,), (0,)])
        gui.start_busy.assert_not_called()

    def test_complete_ch34x_set_needs_only_the_permission(self):
        # The full WCH set installs from its INF: there is no window to click Install in.
        self.complete_ch34x = True
        gui = Mock()
        self.assertFalse(self.request(Mock(return_value=1), gui))
        gui.log_status.assert_not_called()
        self.assertIn("Administrator permission", gui.set_status.call_args.args[0])
        gui.start_busy.assert_called_once()
        gui.set_progress_percent.assert_not_called()

    def test_success_leaves_nothing_to_ask(self):
        def elevated(*_args, **_options):
            self.missing.clear()
            return 0
        self.assertTrue(self.request(elevated))
        self.assertEqual(self.ledger.settled("ch34x", "ch34x-installer"), "")
        self.assertTrue(self.request(Mock(side_effect=AssertionError("Nothing is missing"))))

    def test_only_drivers_are_worth_a_prompt(self):
        tree = ast.parse((ROOT / "src/modules/bootstrap.py").read_text(encoding="utf-8-sig"))
        node = next(item for item in tree.body if isinstance(item, ast.FunctionDef) and item.name == "_missing_machine_components")
        called = {ast.unparse(call.func) for call in ast.walk(node) if isinstance(call, ast.Call)}
        self.assertEqual(called & {"find_arduino_cli", "check_webview2_runtime", "_find_usable_npm_cmd"}, set())
        scope = bootstrap_functions({"_missing_machine_components"}, {
            "check_cp210x_driver": lambda: False, "check_ch34x_driver": lambda: False,
            "_cp210x_universal_driver": lambda: Path("CP210x Universal"), "_cp210x_package_available": lambda path: True,
            "_ch34x_bundled": lambda: False})
        self.assertEqual(scope["_missing_machine_components"](), ["cp210x"])

    def test_every_named_prompt_is_gated_and_records_its_answer(self):
        def launch(info):
            info._obj.hProcess = 137
            return True

        shell = SimpleNamespace(ShellExecuteExW=Mock(return_value=0))
        kernel = SimpleNamespace(WaitForSingleObject=Mock(return_value=0), CloseHandle=Mock(),
                                 GetExitCodeProcess=Mock(return_value=True), TerminateProcess=Mock())
        scope = bootstrap_functions({"_shell_execute_elevated_wait"}, dict(self.scope))
        run = scope["_shell_execute_elevated_wait"]
        modules = {"shell32": shell, "kernel32": kernel}
        with patch.object(ctypes, "WinDLL", side_effect=lambda name, **options: modules[name], create=True), \
                patch.object(ctypes, "get_last_error", return_value=1223, create=True):
            with self.assertRaisesRegex(PermissionError, "UAC_DECLINED"):
                run("installer.exe", [], component="ch34x")
            with self.assertRaisesRegex(PermissionError, "UAC_SETTLED"):
                run("installer.exe", [], component="ch34x")
            shell.ShellExecuteExW.assert_called_once()
            shell.ShellExecuteExW.side_effect = launch
            self.assertEqual(run("msiexec.exe", [], component="node"), 0)
            self.assertEqual(self.ledger.settled("node", "node-installer"), "")
            run("helper.exe", [])           # The first-run helper keeps its own record.
            kernel.CloseHandle.assert_called_with(137)
        source = (ROOT / "src/modules/bootstrap.py").read_text(encoding="utf-8-sig")
        calls = [call for call in ast.walk(ast.parse(source)) if isinstance(call, ast.Call)
                 and ast.unparse(call.func) == "_shell_execute_elevated_wait"]
        ungated = [ast.unparse(call) for call in calls if not any(word.arg == "component" for word in call.keywords)]
        self.assertEqual(len(ungated), 1, ungated)
        self.assertIn("--privileged-first-run", ungated[0])

    def test_private_runtime_is_never_repaired_with_a_prompt_or_under_itself(self):
        source = (ROOT / "src/modules/bootstrap.py").read_text(encoding="utf-8-sig")
        node = next(item for item in ast.parse(source).body
                    if isinstance(item, ast.FunctionDef) and item.name == "_heal_private_python_runtime")
        self.assertNotIn("_shell_execute_elevated_wait", ast.unparse(node))
        scope = bootstrap_functions({"_heal_private_python_runtime"}, {
            "Path": Path, "sys": SimpleNamespace(platform="win32"), "SCRIPT_DIR": self.root,
            "_ORIGINAL_PYTHON_EXECUTABLE": str((self.root / "src/_python/pythonw.exe").resolve()),
            "subprocess": SimpleNamespace(run=Mock(side_effect=AssertionError("A running runtime is not probed"))),
            "shutil": SimpleNamespace(rmtree=Mock(side_effect=AssertionError("A running runtime is not removed")))})
        self.assertTrue(scope["_heal_private_python_runtime"]())


class PublishedDriverChecks(Fixture):
    def test_requires_an_exact_published_package(self):
        store = self.root / "System32/DriverStore/FileRepository"
        unregistered = store / "ch341ser.inf_amd64_partial" / "ch341ser.inf"
        different = store / "wch-network.inf_amd64_fixture" / "wch-network.inf"
        for inf in (unregistered, different):
            inf.parent.mkdir(parents=True)
            inf.touch()
        published = self.root / "INF/oem13.inf"
        published.parent.mkdir()

        def find(inf, output, _size, _needed):
            if Path(inf) != unregistered:
                return False
            output.value = str(published)
            return True

        setup = SimpleNamespace(SetupGetInfPublishedNameW=Mock(side_effect=find))
        with patch.dict(os.environ, {"SystemRoot": str(self.root)}), \
                patch.object(ctypes, "WinDLL", return_value=setup, create=True):
            self.assertFalse(components.serial_driver_staged("ch341ser.inf"))
            published.touch()
            self.assertTrue(components.serial_driver_staged("ch341ser.inf"))
        self.assertTrue(all(Path(call.args[0]) == unregistered for call in setup.SetupGetInfPublishedNameW.call_args_list))

    def test_a_bare_published_name_is_found_in_the_inf_folder(self):
        # Windows 11 answers SetupGetInfPublishedNameW with "oem2.inf", not its path: an installed
        # CH34x driver was read as missing and Setup stopped on it.
        inf = self.root / "System32/DriverStore/FileRepository/ch341ser.inf_amd64_12fd7c1278610ffb/ch341ser.inf"
        inf.parent.mkdir(parents=True)
        inf.touch()
        published = self.root / "INF/oem2.inf"
        published.parent.mkdir()

        def find(_inf, output, _size, _needed):
            output.value = "oem2.inf"
            return True

        setup = SimpleNamespace(SetupGetInfPublishedNameW=Mock(side_effect=find))
        with patch.dict(os.environ, {"SystemRoot": str(self.root)}), \
                patch.object(ctypes, "WinDLL", return_value=setup, create=True):
            self.assertFalse(components.serial_driver_staged("ch341ser.inf"), "Only a package Windows published")
            published.touch()
            self.assertTrue(components.serial_driver_staged("ch341ser.inf"))


class CH34xChecks(Fixture):
    def setUp(self):
        super().setUp()
        self.installer = self.root / "CH341SER.exe"
        self.job = Mock()
        self.process = Mock()
        self.second = 0
        self.close_at = []
        self.stopped = False

    def sleep(self, seconds):
        self.second += seconds

    def close_windows(self, job):
        self.assertIs(job, self.job)
        self.close_at.append(self.second)
        self.stopped = True

    def stop(self):
        self.stopped = True

    def run_installer(self, driver_ready, *, timeout=600, open_until=600):
        from src.modules import windows_tool_session
        self.job.active_count.side_effect = lambda: not self.stopped and self.second < open_until
        self.job.stop.side_effect = self.stop
        clock = SimpleNamespace(monotonic=lambda: self.second, sleep=self.sleep)
        windows = SimpleNamespace(STARTUPINFO=lambda: SimpleNamespace(dwFlags=0), STARTF_USESHOWWINDOW=1,
                                  CREATE_NO_WINDOW=0x08000000, DEVNULL=subprocess.DEVNULL)
        with patch.object(windows_tool_session, "spawn_windows_job", return_value=(self.process, self.job)) as launch, \
                patch.object(components, "_close_installer_windows", side_effect=self.close_windows), \
                patch.object(components, "subprocess", windows), patch.object(components, "time", clock):
            try:
                return components.run_ch34x_installer(self.installer, driver_ready, timeout=timeout)
            finally:
                self.assertEqual(launch.call_args.args[0], [str(self.installer)])
                self.assertEqual(launch.call_args.kwargs["startupinfo"].wShowWindow, 1)
                self.process.wait.assert_called_once_with(timeout=2)
                self.job.close.assert_called_once()

    def test_waits_for_the_published_driver_and_then_closes_the_installer(self):
        self.assertTrue(self.run_installer(lambda: self.second >= 2))
        self.assertEqual(self.close_at, [2])
        self.job.stop.assert_not_called()

    def test_closed_installer_without_a_driver_cannot_report_success(self):
        self.process.wait.return_value = 0
        self.assertFalse(self.run_installer(lambda: False, open_until=3))
        self.assertGreaterEqual(self.second, 3)
        self.assertEqual(self.close_at, [])
        self.job.stop.assert_not_called()

    def test_windows_can_publish_the_package_just_after_the_installer_exits(self):
        self.assertTrue(self.run_installer(lambda: self.second >= 4, open_until=3))
        self.assertEqual(self.close_at, [])
        self.job.stop.assert_not_called()

    def test_timeout_retires_the_owned_installer(self):
        with self.assertRaises(TimeoutError):
            self.run_installer(lambda: False, timeout=4)
        self.assertEqual(self.second, 4)
        self.job.stop.assert_called_once()

    def test_closes_only_visible_windows_owned_by_the_installer_job(self):
        def get_pid(window, result):
            result._obj.value = window + 100
            return 1

        def in_job(process, job, result):
            result._obj.value = process == 110 and job == 12
            return True

        user = SimpleNamespace(
            EnumWindows=Mock(side_effect=lambda visit, _: [visit(window, 0) for window in (10, 20, 30, 40)]),
            IsWindowVisible=Mock(side_effect=lambda window: window != 30),
            IsWindowEnabled=Mock(side_effect=lambda window: window != 40),
            GetWindowThreadProcessId=Mock(side_effect=get_pid), PostMessageW=Mock(),
        )
        kernel = SimpleNamespace(
            OpenProcess=Mock(side_effect=lambda _access, _inherit, pid: pid),
            IsProcessInJob=Mock(side_effect=in_job), CloseHandle=Mock(),
        )
        from ctypes import wintypes
        job = SimpleNamespace(ctypes=ctypes, wintypes=wintypes, kernel=kernel, handle=12)
        with patch.object(ctypes, "WinDLL", return_value=user, create=True), \
                patch.object(ctypes, "WINFUNCTYPE", side_effect=lambda *args: lambda visit: visit, create=True):
            components._close_installer_windows(job)
        user.PostMessageW.assert_called_once_with(10, 0x0010, 0, 0)
        self.assertEqual([call.args for call in kernel.CloseHandle.call_args_list], [(110,), (120,)])


class CP210xChecks(Fixture):
    def setUp(self):
        super().setUp()
        self.package = self.root / "installers/CP210x Universal Windows Driver"
        self.package.mkdir(parents=True)
        for name in ("silabser.inf", "silabser.cat", "UpdateParameters.reg"):
            (self.package / name).touch()
        self.run = Mock()
        self.ready = Mock(side_effect=[False, True])
        self.scope = bootstrap_functions({"ensure_cp210x", "check_cp210x_driver", "_cp210x_package_available"}, {
            "Path": Path, "os": os, "sys": SimpleNamespace(platform="win32"),
            "subprocess": SimpleNamespace(run=self.run, CREATE_NO_WINDOW=0x08000000,
                                          PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT, DEVNULL=subprocess.DEVNULL),
            "_cp210x_universal_driver": lambda: self.package, "section": Mock(), "warn": Mock(),
            "ok": Mock(), "status": Mock(), "_installer_diagnostics": Mock(),
        })

    def ensure(self, *codes):
        self.run.side_effect = [SimpleNamespace(returncode=code, stdout="fixture output") for code in codes]
        with patch.object(components, "serial_driver_staged", self.ready):
            return self.scope["ensure_cp210x"]()

    def test_inf_only_installs_with_parameters_after_driver_publication(self):
        self.assertTrue(self.ensure(3010, 0))
        inf, reg = [call.args[0] for call in self.run.call_args_list]
        self.assertEqual(Path(inf[0]).name, "pnputil.exe")
        self.assertEqual(inf[1:], ["/add-driver", str(self.package / "silabser.inf"), "/install"])
        self.assertEqual(Path(reg[0]).name, "reg.exe")
        self.assertEqual(reg[1:], ["import", str(self.package / "UpdateParameters.reg")])
        self.assertIn("Restart Windows", self.scope["status"].call_args.args[0])

    def test_failed_staging_does_not_apply_parameters(self):
        self.assertFalse(self.ensure(5))
        self.run.assert_called_once()
        self.scope["ok"].assert_not_called()

    def test_no_matching_device_still_requires_a_published_driver(self):
        self.ready.side_effect = [False, False]
        self.assertFalse(self.ensure(259))
        self.run.assert_called_once()

    def test_parameter_import_failure_is_reported(self):
        self.assertFalse(self.ensure(259, 1))
        self.assertEqual(self.run.call_count, 2)
        self.assertIn("parameter import failed", self.scope["warn"].call_args.args[0])

    def test_existing_driver_skips_installs_and_parameter_changes(self):
        self.ready.side_effect = None
        self.ready.return_value = True
        self.assertTrue(self.ensure())
        self.run.assert_not_called()


class CH34xPackageChecks(Fixture):
    """WCH's complete CH341SER set installs from its INF; its SETUP.EXE window is the fallback."""

    def setUp(self):
        super().setUp()
        self.package = self.root / "installers/CH34x"
        (self.package / "DRVSETUP64").mkdir(parents=True)
        for name in ("CH341SER.INF", "CH341SER.CAT", "CH341SER.sys", "CH341S64.sys", "SETUP.EXE"):
            (self.package / name).touch()
        self.run = Mock()
        self.ready = Mock(side_effect=[False, True])
        self.windows = Mock(return_value=True)
        self.scope = bootstrap_functions(
            {"ensure_ch34x", "_install_ch34x_inf", "_ch34x_package_available", "_ch34x_installer"}, {
                "Path": Path, "os": os, "sys": SimpleNamespace(platform="win32"),
                "subprocess": SimpleNamespace(run=self.run, CREATE_NO_WINDOW=0x08000000, PIPE=subprocess.PIPE,
                                              STDOUT=subprocess.STDOUT, DEVNULL=subprocess.DEVNULL,
                                              SubprocessError=subprocess.SubprocessError),
                "_CH34X_PACKAGE_FILES": ("CH341SER.INF", "CH341SER.CAT", "CH341SER.sys", "CH341S64.sys"),
                "_ch34x_package": lambda: self.package, "_find_installer_dir": lambda _name: self.package,
                "_is_valid_exe": lambda path: path.is_file(), "check_ch34x_driver": lambda: self.ready(),
                "section": Mock(), "warn": Mock(), "ok": Mock(), "status": Mock(),
                "_installer_diagnostics": Mock(), "_gui": None,
            })

    def ensure(self, *codes, local=None):
        self.run.side_effect = [SimpleNamespace(returncode=code, stdout="fixture output") for code in codes]
        copy = (lambda source: local / source.name) if local else (lambda source: source)
        with patch.object(components, "run_ch34x_installer", self.windows), \
                patch.object(components, "local_driver_source", side_effect=copy) as source:
            result = self.scope["ensure_ch34x"]()
        self.source = source
        return result

    def test_complete_set_installs_from_its_inf_without_a_window(self):
        self.assertTrue(self.ensure(0))
        command = self.run.call_args.args[0]
        self.assertEqual(Path(command[0]).name, "pnputil.exe")
        self.assertEqual(command[1:], ["/add-driver", str(self.package / "CH341SER.INF"), "/install"])
        self.windows.assert_not_called()

    def test_a_network_share_installs_from_a_local_copy_of_the_whole_set(self):
        local = self.root / "local"
        self.assertTrue(self.ensure(3010, local=local))
        self.assertEqual(self.source.call_args.args[0], self.package, "SETUP.EXE needs its INF and drivers beside it")
        self.assertEqual(self.run.call_args.args[0][2], str(local / "CH34x/CH341SER.INF"))
        self.assertIn("Restart Windows", self.scope["status"].call_args.args[0])

    def test_refused_inf_opens_wchs_setup_window_from_the_same_copy(self):
        self.ready.side_effect = [False, False]
        local = self.root / "local"
        self.assertTrue(self.ensure(1, local=local))
        self.assertEqual(self.windows.call_args.args[0], local / "CH34x/SETUP.EXE")

    def test_setup_exe_is_the_window_and_the_old_installer_still_works(self):
        self.assertEqual(self.scope["_ch34x_installer"](), self.package / "SETUP.EXE")
        (self.package / "SETUP.EXE").unlink()
        self.assertIsNone(self.scope["_ch34x_installer"]())
        (self.package / "CH341SER.exe").touch()
        self.assertEqual(self.scope["_ch34x_installer"](), self.package / "CH341SER.exe")

    def test_a_lone_installer_still_waits_for_its_window(self):
        for name in ("CH341SER.INF", "CH341SER.CAT"):
            (self.package / name).unlink()
        self.ready.side_effect = [False]
        self.assertTrue(self.ensure())
        self.run.assert_not_called()
        self.assertEqual(self.windows.call_args.args[0], self.package / "SETUP.EXE")

    def test_the_bundled_set_is_complete_and_keeps_its_signed_bytes(self):
        bundled = ROOT / "installers/CH34x"
        self.assertTrue(self.scope["_ch34x_package_available"](bundled))
        self.assertTrue((bundled / "SETUP.EXE").is_file())
        inf = (bundled / "CH341SER.INF").read_bytes()
        self.assertIn(b"\r\n", inf, "The catalog signs the INF with its Windows line endings")
        self.assertNotIn(b"\n", inf.replace(b"\r\n", b""))


class EmbeddablePythonChecks(Fixture):
    def setUp(self):
        super().setUp()
        self.runtime = self.root / "src" / "_python"
        self.runtime.mkdir(parents=True)
        self.probe = Mock(return_value=SimpleNamespace(returncode=0))
        self.download = Mock()
        self.scope = bootstrap_functions({"_ensure_runtime_virtualenv"}, {
            "SCRIPT_DIR": self.root, "subprocess": subprocess, "_run_private_python": self.probe,
            "_download_file": self.download, "section": Mock(), "warn": Mock()})

    def ensure(self):
        from src.modules import windows_virtualenv
        with patch.object(windows_virtualenv, "sys", SimpleNamespace(platform="win32")):
            return self.scope["_ensure_runtime_virtualenv"]()

    def test_embedded_first_run_prepares_pinned_zipapp_without_bootstrapping_pip(self):
        from src.modules import windows_virtualenv
        (self.runtime / "python314._pth").touch()
        self.assertTrue(self.ensure())
        self.probe.assert_not_called()
        self.download.assert_called_once_with(
            windows_virtualenv.VIRTUALENV_URL, self.runtime / "virtualenv.pyz",
            expected_sha256=windows_virtualenv.VIRTUALENV_SHA256,
            expected_size=windows_virtualenv.VIRTUALENV_SIZE)

    def test_full_runtime_and_existing_virtualenv_do_not_download(self):
        self.assertTrue(self.ensure())
        self.probe.assert_not_called()
        (self.runtime / "python314._pth").touch()
        (self.runtime / "Lib" / "site-packages" / "virtualenv").mkdir(parents=True)
        self.assertTrue(self.ensure())
        self.probe.assert_called_once_with("-c", "import virtualenv.__main__", timeout=15)
        self.download.assert_not_called()

    def test_invalid_zipapp_is_never_run(self):
        from src.modules import windows_virtualenv
        archive = self.runtime / "virtualenv.pyz"
        archive.write_bytes(b"malformed fixture archive")
        base = self.runtime / "python.exe"
        with patch.object(windows_virtualenv, "VIRTUALENV_SIZE", archive.stat().st_size):
            self.assertFalse(windows_virtualenv.verified_zipapp(archive))
            arguments = windows_virtualenv.virtualenv_arguments(base, self.root / "env")
        self.assertEqual(arguments[:2], ["-m", "virtualenv"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
