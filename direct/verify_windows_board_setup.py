#!/usr/bin/env python3
"""Verify Windows board setup without live installers, settings or hardware.

The production preparation block is extracted from Bootstrap's worker. Every
external action is mocked, and fixture files live only below temp/.
"""
from __future__ import annotations

import ast
from contextlib import contextmanager, ExitStack
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.modules import offline_bootstrap as setup, offline_mode as mode
from src.modules import bootstrap_board_coverage, platformio_locks


def preparation_code():
    """Extract the real package phase without importing Windows Bootstrap."""
    source = ROOT / "src/modules/bootstrap.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    worker = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == "_run_setup_in_thread")
    statements = next(node.body for node in worker.body if isinstance(node, ast.Try))
    # Board preparation runs only for Standard Arduino (the first start's purpose question).
    arduino = next((node.body for node in statements if isinstance(node, ast.If)
                    and ast.unparse(node.test) == "arduino_wanted"), None)
    if arduino is not None:
        statements = arduino
    start = next(index for index, node in enumerate(statements)
                 if isinstance(node, ast.Assign) and any(
                     isinstance(target, ast.Name) and target.id == "offline_core"
                     for target in node.targets))
    end = next(index for index in range(start, len(statements))
               if isinstance(statements[index], ast.With) and any(
                   isinstance(item.context_expr, ast.Call)
                   and isinstance(item.context_expr.func, ast.Name)
                   and item.context_expr.func.id == "_bootstrap_tool_store_lease"
                   for item in statements[index].items))
    function = ast.parse("def run_preparation(gui):\n    pass\n").body[0]
    function.body = copy.deepcopy(statements[start:end + 1])
    function.body.append(ast.Return(value=ast.Constant(value=True)))
    module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
    return compile(module, str(source), "exec")


class WindowsBoardSetupChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code = preparation_code()

    def setUp(self):
        parent = ROOT / "temp/audit/windows-board-setup"
        parent.mkdir(parents=True, exist_ok=True)
        fixture = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.core = self.root / "core"
        self.core.mkdir()
        self.plan = {"schema": 1, "platforms": ["atmelavr", "espressif32", "espressif8266"],
                     "frameworks": ["arduino"], "libraries": []}

    def run_preparation(self, *, offline=False, initial_ready=False, final_ready=True,
                        explicit=False, plan_path=None, board_sources=(), child_exit=0,
                        closed=False, close_during_child=False, missing=(), seed_remaining=0,
                        certified=False, folders=True):
        """``initial_ready`` and ``final_ready`` answer for the mode's own record: the complete certificate
        in Offline Mode or with a plan, quick mode's otherwise. ``certified``: an earlier version's
        complete certificate is there too."""
        gui = Mock()
        gui._closed = closed
        gui.root.after.side_effect = lambda delay, callback: callback()
        state = {"leased": False}

        @contextmanager
        def lease(*args):
            self.assertFalse(state["leased"])
            state["leased"] = True
            try:
                yield
            finally:
                state["leased"] = False

        @contextmanager
        def package_lock():
            self.assertTrue(state["leased"])
            yield

        process = SimpleNamespace(wait=Mock(return_value=child_exit), pid=os.getpid())

        def spawn(command, **kwargs):
            self.assertTrue(state["leased"], "Preparation child escaped the package-store lease")
            self.assertNotIn("--runtime-only", command)
            return process

        def finish(*args):
            self.assertTrue(state["leased"], "Readiness must be finalized before releasing the store")

        launch = Mock(side_effect=spawn)
        streamed = []
        def stream_child(*args):
            streamed.append(args)
            if close_during_child == len(streamed):  # True: the first child; 2: the default-tools restore.
                gui._closed = True
            return child_exit
        fail = Mock()
        finish_setup = Mock(side_effect=finish)
        scope = dict(Path=Path, os=os,
                     sys=SimpleNamespace(executable=str(self.root / "private-python.exe"), platform="win32"),
                     subprocess=SimpleNamespace(Popen=launch, PIPE=subprocess.PIPE,
                         STDOUT=subprocess.STDOUT, CREATE_NO_WINDOW=0x08000000),
                     SCRIPT_DIR=self.root, _bootstrap_tool_store_lease=lease,
                     _get_board_download_dir=Mock(return_value=self.root / "download"),
                     _heal_board_preparation=Mock(return_value=[]),
                     _get_safe_platformio_core_dir=Mock(return_value=str(self.core)),
                     _ensure_platformio_core_prebuilt=Mock(return_value=True),
                     _SEED_REMAINING=seed_remaining,
                     ensure_arduino_cli=Mock(return_value=True), ensure_platformio=Mock(return_value=True),
                     ensure_arduino_avr_board=Mock(return_value=folders),
                     ensure_esp32_board_folder=Mock(return_value=folders),
                     _record_bootstrap_exception=Mock(), _fail_and_exit=fail,
                     _explicit_setup_requested=Mock(return_value=explicit),
                     _apply_bootstrap_compiler_budget=Mock(return_value=2),
                     _stream_offline_setup_output=Mock(side_effect=stream_child))
        exec(self.code, scope)
        config = {"shared": {"offline_enabled": offline}}
        original_config = copy.deepcopy(config)
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {"PLATFORMIO_CORE_DIR": str(self.core)}))
            stack.enter_context(patch("src.modules.default_board_folders.missing_defaults", return_value=list(missing)))
            stack.enter_context(patch.object(platformio_locks, "package_locks", package_lock))
            stack.enter_context(patch.object(setup, "requested_plan", return_value=(self.plan, plan_path)))
            # A failed attempt is retried once, so the certificate may be checked after both.
            complete = offline or bool(plan_path)
            ready = stack.enter_context(patch.object(setup, "ready" if complete else "catalog_ready",
                                                     side_effect=[initial_ready, final_ready, final_ready]))
            if not complete:
                stack.enter_context(patch.object(setup, "ready", return_value=certified))
            stack.enter_context(patch.object(bootstrap_board_coverage, "requested_board_sources", return_value=board_sources))
            stack.enter_context(patch.object(setup, "clean_bootstrap_environment", return_value={"FIXTURE": "1"}))
            stack.enter_context(patch.object(setup, "install_runtime_guard",
                side_effect=AssertionError("SCons-only setup cannot prepare Windows board support")))
            stack.enter_context(patch.object(mode, "_configuration", return_value=config))
            stack.enter_context(patch.object(mode, "finish_bootstrap", finish_setup))
            stack.enter_context(patch("main.core.config._save_raw_config",
                side_effect=AssertionError("Preparation must not change the saved Online/Offline Mode")))
            result = scope["run_preparation"](gui)
        self.assertFalse(state["leased"])
        self.assertEqual(config, original_config)
        return SimpleNamespace(result=result, launch=launch, ready=ready, fail=fail, finish=finish_setup,
                               process=process, gui=gui, seed=scope["_ensure_platformio_core_prebuilt"])

    def assert_full_child(self, result):
        result.launch.assert_called_once()
        command = result.launch.call_args.args[0]
        self.assertEqual(command[:3], [str(self.root / "private-python.exe"), "-B",
                                      str(self.root / "src/modules/offline_bootstrap.py")])
        self.assertEqual(command[command.index("--core") + 1], str(self.core))
        self.assertEqual(command[command.index("--jobs") + 1], "2")
        self.assertNotIn("--runtime-only", command)
        self.assertEqual(result.launch.call_args.kwargs["env"], {"FIXTURE": "1", "PYTHONUNBUFFERED": "1"})
        result.finish.assert_called_once_with(self.core)
        result.fail.assert_not_called()
        self.assertTrue(result.result)
        return command

    def test_empty_online_setup_prepares_common_board_plan(self):
        result = self.run_preparation()
        command = self.assert_full_child(result)
        self.assertEqual(command[-1], "--catalog-only", "Quick, as on Linux")
        self.assertEqual(result.ready.call_args_list[0].args, (self.core, None))
        result.seed.assert_not_called()

    def test_empty_offline_setup_keeps_full_preparation(self):
        result = self.run_preparation(offline=True)
        self.assertNotIn("--catalog-only", self.assert_full_child(result))
        result.seed.assert_called_once()

    def test_a_refused_board_folder_only_leaves_resources_without_it(self):
        result = self.run_preparation(folders=False)
        self.assert_full_child(result)
        warnings = " ".join(str(call.args[0]) for call in result.gui.log_warn.call_args_list)
        for name in ("Arduino AVR", "ESP32"):
            self.assertIn(f"The {name} board folder is not in Resources yet", warnings)

    def test_closed_setup_never_starts_board_preparation_or_finalizes_readiness(self):
        result = self.run_preparation(closed=True)
        result.launch.assert_not_called()
        result.finish.assert_not_called()
        result.fail.assert_not_called()

    def test_setup_closed_during_child_never_finalizes_readiness(self):
        result = self.run_preparation(close_during_child=True)
        result.launch.assert_called_once()
        result.finish.assert_not_called()
        result.ready.assert_called_once()
        result.fail.assert_not_called()

    def test_explicit_ready_online_repair_reuses_certified_packages(self):
        command = self.assert_full_child(self.run_preparation(certified=True, explicit=True))
        self.assertIn("--coverage-only", command)
        self.assertEqual(self.assert_full_child(self.run_preparation(initial_ready=True, explicit=True))[-1], "--catalog-only")

    def test_ready_online_normal_setup_reuses_certificate_without_child(self):
        result = self.run_preparation(initial_ready=True)
        result.launch.assert_not_called()
        result.ready.assert_called_once_with(self.core, None)
        result.finish.assert_called_once_with(self.core)
        result.fail.assert_not_called()
        self.assertTrue(result.result)

    def test_packages_missing_after_a_platform_change_are_prepared_despite_the_record(self):
        command = self.assert_full_child(self.run_preparation(offline=True, initial_ready=True, seed_remaining=6))
        self.assertNotIn("--coverage-only", command)

    def test_custom_plan_and_every_board_source_are_forwarded(self):
        plan_path = self.root / "Custom plan.json"
        sources = (self.root / "Boards one", self.root / "Boards two")
        result = self.run_preparation(plan_path=plan_path, board_sources=sources)
        command = self.assert_full_child(result)
        self.assertEqual(command[command.index("--plan") + 1], str(plan_path))
        self.assertEqual([command[index + 1] for index, value in enumerate(command)
                          if value == "--board-source"], list(map(str, sources)))
        self.assertEqual([call.args for call in result.ready.call_args_list],
                         [(self.core, self.plan), (self.core, self.plan)])

    def test_ready_custom_plan_source_refresh_uses_coverage_only(self):
        plan_path = self.root / "custom.json"
        plan_path.write_text(json.dumps(self.plan), encoding="utf-8")
        command = self.assert_full_child(self.run_preparation(
            initial_ready=True, plan_path=plan_path, board_sources=(self.root / "Boards",)))
        self.assertIn("--coverage-only", command)

    def test_failed_child_never_finalizes_successful_setup(self):
        result = self.run_preparation(child_exit=1)
        self.assertEqual(result.launch.call_count, 2, "One automatic retry")
        result.ready.assert_called_once_with(self.core, None)
        result.finish.assert_not_called()
        result.fail.assert_called_once()
        self.assertIsNone(result.result)

    def test_incomplete_certificate_after_child_never_finalizes_setup(self):
        result = self.run_preparation(final_ready=False)
        self.assertEqual(result.launch.call_count, 2, "One automatic retry")
        self.assertEqual(result.ready.call_count, 3)
        result.finish.assert_not_called()
        result.fail.assert_called_once()
        self.assertIsNone(result.result)

    def test_default_board_tools_are_restored_after_the_board_packs_under_the_lease(self):
        missing = ("Board tools for uno are missing.", "Board tools for esp32dev are missing.")
        result = self.run_preparation(missing=missing)  # A fresh install: the seed left no target stamps.
        packs, restore = (call.args[0] for call in result.launch.call_args_list)
        self.assertEqual(packs[2], str(self.root / "src/modules/offline_bootstrap.py"))
        # Bootstrap holds the tool store; a restore taking its own lease waited on Bootstrap forever.
        self.assertEqual(restore[-3:], ["--core", str(self.core), "--leased"])
        result.finish.assert_called_once_with(self.core)
        result.fail.assert_not_called()
        ready = self.run_preparation(initial_ready=True, missing=missing)
        self.assertEqual([call.args[0][-1] for call in ready.launch.call_args_list], ["--leased"])
        ready.finish.assert_called_once_with(self.core)
        closed = self.run_preparation(initial_ready=True, missing=missing, close_during_child=True)
        closed.launch.assert_called_once()
        closed.finish.assert_not_called()

    def test_setup_closed_during_the_restore_never_finalizes_readiness(self):
        result = self.run_preparation(missing=("Board tools for uno are missing.",), close_during_child=2)
        self.assertEqual(result.launch.call_count, 2)
        result.finish.assert_not_called()
        result.fail.assert_not_called()

    def test_windows_online_startup_requires_a_board_certificate_or_the_quick_record(self):
        for certified, quick, offline in ((False, False, False), (True, False, False), (False, True, False),
                                          (False, True, True), (True, False, True)):
            with self.subTest(certified=certified, quick=quick, offline=offline), \
                    patch.object(mode.sys, "platform", "win32"), \
                    patch.object(setup, "ready", return_value=certified) as ready, \
                    patch.object(setup, "catalog_ready", return_value=quick):
                self.assertEqual(mode.startup_ready(self.core, self.plan, config={"shared": {"offline_enabled": offline}}),
                                 certified or (quick and not offline))
                ready.assert_called_once_with(self.core, self.plan)

    def test_pending_windows_transition_stops_before_readiness_check(self):
        with patch.object(mode.sys, "platform", "win32"), patch.object(setup, "ready") as ready:
            self.assertFalse(mode.startup_ready(self.core, config={"shared": {"offline_preparation_pending": True}}))
            ready.assert_not_called()

    def test_linux_online_runtime_gate_retains_its_existing_policy(self):
        for name in ("packages/tool-scons/package.json", "packages/tool-scons/.piopm", "packages/tool-scons/scons.py"):
            target = self.core / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("fixture", encoding="utf-8")
        with patch.object(mode.sys, "platform", "linux"), patch.object(mode, "ROOT", self.root), \
                patch.object(setup, "ASSETS", ()), patch.object(setup, "ready") as ready:
            self.assertTrue(mode.startup_ready(self.core, config={}))
            ready.assert_not_called()
            (self.core / "packages/tool-scons/scons.py").unlink()
            self.assertFalse(mode.startup_ready(self.core, config={}))


class ArduinoExecutableSetupChecks(unittest.TestCase):
    def ensure_cli(self, *, existing, msi=True, for_user=False, expected=True):
        source = ROOT / "src/modules/bootstrap.py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        function = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in (
            "ensure_arduino_cli", "_working_arduino_cli", "_install_arduino_cli_with_msi")]
        state = {"installed": existing}

        def installs(result):
            def run(*_args):
                state["installed"] = state["installed"] or result
                return result
            return run
        cache = Mock()
        installer = Mock(side_effect=installs(msi))
        spawn = Mock(side_effect=AssertionError("Executable setup cannot install Arduino cores"))
        self.for_user = Mock(side_effect=installs(for_user))
        scope = dict(Path=Path, SCRIPT_DIR=ROOT / "temp/audit/windows-board-setup",
                     find_arduino_cli=lambda: "fixture-arduino-cli.exe" if state["installed"] else None,
                     _user_arduino_cli=lambda: None, _search_arduino_cli_install_dirs=lambda: None,
                     _arduino_cli_version_of=lambda cli: "1.5.1" if cli else None,
                     _cache_arduino_cli_path=cache, _is_valid_msi=Mock(return_value=True),
                     _is_process_elevated=Mock(side_effect=AssertionError("The MSI is used either way")),
                     _install_arduino_cli_for_user=self.for_user,
                     _refresh_bundled_msi=Mock(), _run_arduino_cli_msi=installer,
                     subprocess=SimpleNamespace(run=spawn, Popen=spawn),
                     _prewarm_arduino_cli_cores=spawn, _LAST_ARDUINO_CLI_ERROR="",
                     section=Mock(), ok=Mock(), warn=Mock(), fail=Mock())
        exec(compile(ast.Module(body=function, type_ignores=[]), str(source), "exec"), scope)
        self.scope = scope
        self.assertEqual(scope["ensure_arduino_cli"](), expected)
        if expected:
            cache.assert_called_once_with("fixture-arduino-cli.exe")
        spawn.assert_not_called()
        return installer

    def test_existing_cli_does_not_prewarm_global_arduino_core(self):
        self.ensure_cli(existing=True).assert_not_called()

    def test_new_cli_is_the_account_copy_that_asks_for_no_permission(self):
        # winget's source can be missing on a fresh Windows (0x8a15000f), so it is never used.
        self.ensure_cli(existing=False, for_user=True).assert_not_called()
        self.for_user.assert_called_once()
        text = (ROOT / "src/modules/bootstrap.py").read_text(encoding="utf-8-sig")
        self.assertNotIn('winget_install("arduino_cli"', text)
        self.assertNotIn('winget_install("webview2"', text)

    def test_the_bundled_installer_only_when_the_account_copy_fails(self):
        self.ensure_cli(existing=False, for_user=False, msi=True).assert_called_once()
        self.for_user.assert_called_once()
        self.ensure_cli(existing=False, msi=False, for_user=False, expected=False)

    def test_a_download_that_falls_back_to_the_installer_shows_no_failure(self):
        """A failure line paints the whole Arduino-CLI step red, so only a final failure writes one."""
        self.ensure_cli(existing=False, for_user=False, msi=True)
        self.scope["fail"].assert_not_called()
        self.ensure_cli(existing=False, msi=False, for_user=False, expected=False)
        self.scope["fail"].assert_called_once()

    def msi_function(self, *names, **values):
        source = ROOT / "src/modules/bootstrap.py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        body = [node for node in tree.body if (isinstance(node, ast.FunctionDef) and node.name in names) or (
            isinstance(node, ast.Assign) and any(getattr(t, "id", "") in ("_LFS_POINTER_PREFIX", "_MSIEXEC_ERROR_CODES")
                                                 for t in node.targets))]
        scope = dict(Path=Path, _LAST_ARDUINO_CLI_ERROR="", status=Mock(), ok=Mock(), warn=Mock(), fail=Mock(),
                     _is_process_elevated=Mock(return_value=False), **values)
        exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), scope)
        return scope

    def test_a_declined_administrator_prompt_warns_and_leaves_the_account_copy(self):
        for code in (-2, 1603, 1618):
            scope = self.msi_function("_run_arduino_cli_msi", _run_msiexec=Mock(return_value=(code, "log line")))
            self.assertFalse(scope["_run_arduino_cli_msi"](Path("arduino-cli.msi")))
            scope["fail"].assert_not_called()
            scope["warn"].assert_called()
            self.assertTrue(scope["_LAST_ARDUINO_CLI_ERROR"], "The final failure still has the reason")

    def test_the_setup_window_says_why_the_bundled_installer_was_not_used(self):
        scope = self.msi_function("_bundled_msi_problem")
        with tempfile.TemporaryDirectory() as folder:
            installer = Path(folder) / "arduino-cli.msi"
            self.assertIn("not in the installers folder", scope["_bundled_msi_problem"](installer))
            installer.write_bytes(b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"0" * 64 + b"\nsize 18468864\n")
            self.assertIn("Git LFS placeholder", scope["_bundled_msi_problem"](installer))
            installer.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"short")
            self.assertIn("incomplete or damaged", scope["_bundled_msi_problem"](installer))


if __name__ == "__main__":
    unittest.main(verbosity=2)
