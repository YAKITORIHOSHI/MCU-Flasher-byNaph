"""Verify MicroPython project admission, target compatibility and owned environments."""
from __future__ import annotations

import hashlib
import importlib
import io
from contextlib import contextmanager, nullcontext, redirect_stdout
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path, PureWindowsPath
import sys
import tempfile
import threading
from types import ModuleType
import unittest
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from main import web_bridge
from main.core import constants, ghost_sketch, micropython_backend, micropython_log, sketch_project
from main.core import python_project_import as importer
from main.core.project_scaffold import create_project_scaffold
from src.modules import bootstrap_micropython
from src.modules import micropython_tools as tools
from src.modules import micropython_windows
from src.modules.bootstrap_platformio import extended_windows_path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

APP = QApplication.instance() or QApplication([])


class SketchChecks(unittest.TestCase):
    def setUp(self):
        fixture = ROOT / "temp/audit"
        fixture.mkdir(parents=True, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(prefix="micropython-", dir=fixture)
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        # The real unpacked release is never touched: each test has its own.
        source = patch.object(tools, "micropython_source", return_value=self.root / "micropython-source")
        source.start()
        self.addCleanup(source.stop)
        # Nor the real store: with ESP-IDF installed there, a test once rebuilt every board in it.
        self.real_tool_store = tools.tool_store
        store = patch.object(tools, "tool_store", return_value=self.root / "store")
        store.start()
        self.addCleanup(store.stop)
        # Nor GitHub: a test that needs released firmware pins its own archive.
        self.real_firmware_assets = dict(tools._FIRMWARE_ASSETS)
        assets = patch.object(tools, "_FIRMWARE_ASSETS", {})
        assets.start()
        self.addCleanup(assets.stop)

    def unpacked_source(self):
        """An unpacked release whose ESP32 port already records its lockfiles."""
        source = tools.micropython_source()
        tools._write_record(source / tools._RELEASE_MARK, {"sha256": tools._MP_RELEASE.sha256})
        tag = source / f"ports/esp32/.git/refs/tags/v{tools.MICROPYTHON_VERSION}"
        tag.parent.mkdir(parents=True)
        tag.touch()
        return source

    def directory_alias(self, target):
        alias = self.root / "aliases" / target.name
        if os.name == "nt":
            from src.modules import windows_tool_paths as paths
            with patch.object(paths, "drive_tool_folder", return_value=alias):
                return paths.esp_idf_installation_alias(target)
        alias.parent.mkdir(exist_ok=True)
        alias.symlink_to(target, target_is_directory=True)
        return alias

    def test_clean_project_removes_only_python_caches_and_interrupted_venv_copies(self):
        project = self.root / "Sketch"
        previous = project / ".venv-previous-abcd1234"
        kept = {"main.py", "notes.TXT", "lib/util.py", "image.png", "data.bin", "AGENTS.md",
                ".opencode/skills/x/SKILL.md", ".venv/pyvenv.cfg", ".venv/lib/__pycache__/site.pyc", ".Git/config",
                ".mcu_flasher_build_cache/project_state.json", ".mcu_cloud_link.json",
                ".venv-previous-backup/notes.py", "lib/.venv-previous-deadbeef/.mcu-flasher-micropython.json",
                "odd/__pycache__/name."}
        caches = {"__pycache__/main.cpython-312.pyc", "lib/__pycache__/util.cpython-312.pyc",
                  ".opencode/skills/x/__pycache__/tool.pyc", f"{previous.name}/x.py"}
        fixture = Path(extended_windows_path(project))
        self.addCleanup((fixture / "odd/__pycache__/name.").unlink, missing_ok=True)
        for name in kept | caches:
            file = fixture / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(name, encoding="utf-8")
        tools._write_record(previous / tools._PROJECT_RECEIPT, {"schema": 1, "kind": "micropython"})
        (project / "lib/__pycache__/util.cpython-312.pyc").chmod(stat.S_IREAD)
        (previous / "x.py").chmod(stat.S_IREAD)

        outside = self.root / "outside"
        (outside / "__pycache__").mkdir(parents=True)
        sentinel = outside / "__pycache__" / "keep.pyc"
        sentinel.write_text("outside", encoding="utf-8")
        try:
            (project / "external").symlink_to(outside, target_is_directory=True)
            (previous / "external").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            pass

        removed, failures = tools.clean_project(project)
        self.assertCountEqual(removed, ["__pycache__", "lib/__pycache__", ".opencode/skills/x/__pycache__",
                                        previous.name])
        self.assertEqual(failures, [])
        self.assertEqual([name for name in kept if not (fixture / name).is_file()], [])
        self.assertFalse(any(os.path.lexists(project / name) for name in caches))
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "outside")

    def test_clean_refuses_unsafe_roots_before_scanning(self):
        app = self.root / "application"
        app.mkdir()
        home = self.root / "users" / "home"
        home.mkdir(parents=True)
        sentinel = self.root / "keep.bin"
        sentinel.touch()
        protected = [(self.root, "MCU Flasher application"), (app, "MCU Flasher application"),
                     (home, "home directory"), (home.parent, "home directory"),
                     (Path(self.root.anchor), "filesystem root"),
                     (sentinel, "real sketch directory")]
        alias = self.root / "alias"
        try:
            alias.symlink_to(home, target_is_directory=True)
        except (OSError, NotImplementedError):
            pass
        else:
            protected.append((alias, "real sketch directory"))
        with patch.object(tools.constants, "SCRIPT_DIR", app), patch.object(Path, "home", return_value=home), \
                patch.object(tools.os, "scandir", side_effect=AssertionError("Unsafe folder was scanned")):
            for path, reason in protected:
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, reason):
                    tools.clean_project(path)
        self.assertTrue(sentinel.is_file())

    def owned_venv(self):
        env = self.root / ".venv"
        tools._write_record(env / tools._PROJECT_RECEIPT, {"schema": 1, "kind": "micropython"})
        (env / "original.txt").write_text("original", encoding="utf-8")
        return env

    @patch.dict(os.environ, {"MCU_FLASHER_OFFLINE_RUNTIME": ""})
    def test_refresh_replaces_managed_venv_and_removes_previous_copy(self):
        env = self.owned_venv()

        def install(project, *, report, cancelled):
            self.assertFalse(env.exists())
            previous, = project.glob(".venv-previous-*")
            self.assertRegex(previous.name, r"^\.venv-previous-[0-9a-f]{8}$")
            self.assertTrue((previous / "original.txt").is_file())
            env.mkdir()
            (env / "fresh.txt").touch()
            return tools.venv_python(env)

        report, cancelled = Mock(), Mock(return_value=False)
        with patch.object(tools, "install_project_tools", side_effect=install) as installer:
            self.assertEqual(tools.refresh_project_venv(self.root, report=report, cancelled=cancelled),
                             tools.venv_python(env))
        installer.assert_called_once_with(self.root, report=report, cancelled=cancelled)
        self.assertTrue((env / "fresh.txt").is_file())
        self.assertFalse((env / "original.txt").exists())
        self.assertEqual(list(self.root.glob(".venv-previous-*")), [])

    @patch.dict(os.environ, {"MCU_FLASHER_OFFLINE_RUNTIME": ""})
    def test_refresh_restores_managed_venv_after_install_failure(self):
        env = self.owned_venv()
        error = RuntimeError("install fixture")
        remove_tree = tools._remove_clean_tree

        def install(*args, **kwargs):
            env.mkdir()
            (env / "partial.txt").touch()
            raise error

        def remove_partial(path):
            if remove.call_count == 1:
                raise OSError("fixture lock")
            remove_tree(path)

        with patch.object(tools, "install_project_tools", side_effect=install), \
                patch.object(tools, "_remove_clean_tree", side_effect=remove_partial) as remove, \
                patch.object(tools.time, "sleep") as sleep, self.assertRaises(RuntimeError) as raised:
            tools.refresh_project_venv(self.root, report=Mock(), cancelled=lambda: False)
        self.assertIs(raised.exception, error)
        self.assertEqual([call.args for call in remove.call_args_list], [(env,), (env,)])
        sleep.assert_called_once_with(0.5)
        self.assertEqual((env / "original.txt").read_text(encoding="utf-8"), "original")
        self.assertTrue(tools.project_environment_record(self.root))
        self.assertFalse((env / "partial.txt").exists())
        self.assertEqual(list(self.root.glob(".venv-previous-*")), [])

    def test_refresh_keeps_managed_venv_in_offline_mode(self):
        env = self.owned_venv()
        before = {path.name: path.read_bytes() for path in env.iterdir()}
        report = Mock()
        with patch.dict(os.environ, {"MCU_FLASHER_OFFLINE_RUNTIME": "1"}), \
                patch.object(tools, "install_project_tools") as install, \
                patch("src.modules.file_access.rename_exclusive") as rename:
            self.assertIsNone(tools.refresh_project_venv(self.root, report=report, cancelled=lambda: False))
        install.assert_not_called()
        rename.assert_not_called()
        report.assert_called_once_with("Offline Mode is on, so .venv was kept.")
        self.assertEqual({path.name: path.read_bytes() for path in env.iterdir()}, before)

    @patch.dict(os.environ, {"MCU_FLASHER_OFFLINE_RUNTIME": ""})
    def test_refresh_keeps_foreign_venv(self):
        env = self.root / ".venv"
        env.mkdir()
        (env / "pyvenv.cfg").write_text("foreign", encoding="utf-8")
        report = Mock()
        with patch.object(tools, "install_project_tools") as install:
            tools.refresh_project_venv(self.root, report=report, cancelled=lambda: False)
        install.assert_not_called()
        self.assertIn("MCU Flasher did not create it", report.call_args.args[0])
        self.assertEqual((env / "pyvenv.cfg").read_text(encoding="utf-8"), "foreign")
        self.assertEqual(list(self.root.glob(".venv-previous-*")), [])

    def test_environment_is_created_only_for_a_valid_sketch_and_reused(self):
        project = self.root / "Python"
        project.mkdir()
        main = project / "main.py"
        for invalid in ("# comment only\n", "return 1\n", "def broken(:\n"):
            main.write_text(invalid, encoding="utf-8")
            self.assertFalse(sketch_project.inspect_sketch_root(project)["success"])
            self.assertFalse((project / ".venv").exists())
        main.write_text("from machine import Pin\nprint(Pin)\n", encoding="utf-8")
        self.assertEqual(sketch_project.inspect_sketch_root(project)["language"], "micropython")
        python = tools.ensure_project_venv(project)
        actual = tools.run_tool([python, "-I", "-B", "-c",
                                 "import sys; assert sys.prefix != sys.base_prefix; print(sys.prefix)"],
                                cwd=project, capture=True)
        self.assertEqual(Path(actual[-1]), project / ".venv")
        with patch.object(tools, "run_tool", side_effect=AssertionError("repeated environment creation")):
            self.assertEqual(tools.ensure_project_venv(project), python)

    def test_foreign_venv_is_preserved(self):
        external = self.root / ".venv"
        external.mkdir()
        sentinel = external / "pyvenv.cfg"
        sentinel.write_text("from another application\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "already has a .venv"):
            tools.ensure_project_venv(self.root)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "from another application\n")

    def test_any_loose_python_file_becomes_a_sketch_with_its_own_venv(self):
        micro = self.root / "servo.py"
        code = b"from machine import Pin\nif __name__ == '__main__':\n    started = True\n"
        micro.write_bytes(code)
        plan = importer.inspect_python_import(micro)
        self.assertTrue(plan.micropython)
        self.assertFalse(plan.folder.exists())
        placed = importer.import_python_file(plan)
        self.assertEqual(placed, self.root / "servo" / "servo.py")
        self.assertEqual(placed.read_bytes(), code)
        self.assertFalse(micro.exists())
        self.assertTrue(sketch_project.inspect_sketch_root(placed.parent)["success"])
        self.assertFalse((self.root / ".venv").exists())
        self.assertTrue(tools.project_environment_record(placed.parent))

        # Open With opens a file without MicroPython APIs too (a host-side helper, say).
        plain = self.root / "report.py"
        plain.write_text("# from machine import Pin\nfrom pathlib import Path\n", encoding="utf-8")
        plan = importer.inspect_python_import(plain)
        self.assertEqual((plan.micropython, plan.problem), (True, ""))
        placed = importer.import_python_file(plan)
        self.assertEqual(sorted(path.name for path in placed.parent.iterdir()), [".venv", "main.py", "report.py"])
        self.assertTrue(sketch_project.inspect_sketch_root(placed.parent)["success"])
        broken = self.root / "broken.py"
        broken.write_text("def (:\n", encoding="utf-8")
        plan = importer.inspect_python_import(broken)
        self.assertFalse(plan.micropython)
        self.assertTrue(plan.problem)

    def test_loose_main_py_in_shared_folder_gets_a_new_isolated_folder(self):
        shared = self.root / "Documents"
        shared.mkdir()
        source = shared / "main.py"
        source.write_text("import machine\n", encoding="utf-8")
        backend = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        with patch.object(web_bridge, "_system_documents_directory", return_value=shared):
            result = backend.validate_existing_project_folder(str(source))
            self.assertFalse(result["success"])
            self.assertEqual(result["python_import"].folder, shared / "main")
            self.assertFalse(backend.validate_existing_project_folder(str(shared))["success"])
        path = importer.import_python_file(result["python_import"])
        self.assertEqual(path, shared / "main" / "main.py")
        self.assertTrue((path.parent / ".venv").is_dir())
        self.assertFalse((shared / ".venv").exists())

    def test_failed_import_keeps_the_source_and_preserves_destination_collisions(self):
        source = self.root / "servo.py"
        source.write_text("from machine import Pin\n", encoding="utf-8")
        plan = importer.inspect_python_import(source)
        plan.folder.mkdir()
        with self.assertRaises(FileExistsError):
            importer.import_python_file(plan)
        self.assertTrue(source.exists())
        plan.folder.rmdir()
        with patch.object(importer, "ensure_project_venv", side_effect=RuntimeError("fixture")):
            with self.assertRaisesRegex(RuntimeError, "fixture"):
                importer.import_python_file(plan)
        self.assertTrue(source.exists())
        self.assertFalse(plan.folder.exists())
        source.write_text("import machine\nprint('changed')\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed"):
            importer.import_python_file(plan)

    def test_sketch_move_recreates_the_environment_and_keeps_the_previous_one(self):
        old = self.root / "Old"
        old.mkdir()
        tools.ensure_project_venv(old)
        (old / ".venv" / "original.txt").write_text("preserve me")
        current = old.rename(self.root / "New")
        self.assertEqual(tools.ensure_project_venv(current), tools.venv_python(current / ".venv"))
        retained, = current.glob(".venv-previous-*")
        self.assertEqual((retained / "original.txt").read_text(), "preserve me")

    def test_python_ghost_and_permanent_scaffold_use_main_py(self):
        # The real layout: Ghost Sketches live in the app's own src/.user-data/<os>/cache.
        app = self.root / "application"
        with patch.object(ghost_sketch, "app_cache_dir", return_value=app / "src/.user-data/linux/cache"), \
                patch.object(constants, "SCRIPT_DIR", app):
            ghost = ghost_sketch.create_ghost_project_path("micropython")
            self.assertTrue(ghost_sketch.is_ghost_project(ghost))
            self.assertTrue(ghost_sketch.ghost_project_unchanged(ghost))
            api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
            opened = api.validate_existing_project_folder(str(ghost))
            self.assertTrue(opened["success"], opened.get("error"))
            (ghost / "driver.py").write_text("def run(): pass\n", encoding="utf-8")
            target, renames = ghost_sketch.plan_ghost_save(ghost, self.root)
            self.assertEqual(renames, {})
            ghost_sketch.promote_ghost_project(ghost, target)
            self.assertEqual({p.name for p in target.iterdir()}, {"main.py", "driver.py"})
            self.assertEqual(sketch_project.inspect_sketch_root(target)["language"], "micropython")
        new = create_project_scaffold(str(self.root), "PythonSketch", language="micropython")
        self.assertTrue((new / "main.py").is_file())
        self.assertTrue(tools.project_environment_record(new))

    def test_backend_refuses_to_create_a_micropython_ghost_without_idf(self):
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api.is_busy = False
        with patch.object(tools, 'idf_ready', return_value=False), \
                patch.object(web_bridge, 'create_ghost_project_path') as allocate:
            result = api.create_ghost_project(language='micropython')
        self.assertFalse(result['success'])
        self.assertIn('Install ESP-IDF', result['error'])
        allocate.assert_not_called()

    def test_arduino_folder_uses_definitions_and_refuses_existing_destination(self):
        project = self.root / "servo_test"
        project.mkdir()
        main = project / "servo.ino"
        main.write_text("void setup() {}\nvoid loop(void) {}\n", encoding="utf-8")
        (project / "servo_test.txt").write_text("Notes\n", encoding="utf-8")
        (project / "servo_test.ino").write_text(
            "/* void setup() {} */\nvoid loop();\nstruct Helper { void loop() {} };\n", encoding="utf-8")
        self.assertEqual(sketch_project.inspect_sketch_root(project).get("rename_to"), "servo")
        backend = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        destination = self.root / "servo"
        destination.mkdir()
        with patch("main.core.config_store.config_lock", return_value=nullcontext()), \
                patch.object(web_bridge, "find_project_window", return_value=None):
            with self.assertRaises(FileExistsError):
                backend.rename_arduino_sketch_folder(str(project), destination.name)
            self.assertTrue(project.is_dir() and destination.is_dir())
            destination.rmdir()
            self.assertEqual(backend.rename_arduino_sketch_folder(str(project), destination.name), destination)
        self.assertTrue(sketch_project.inspect_sketch_root(destination)["success"])
        self.assertFalse(project.exists())

    def test_arduino_main_requires_the_exact_lowercase_extension(self):
        project = self.root / "Sketch"
        project.mkdir()
        (project / "Sketch.INO").write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
        result = sketch_project.inspect_sketch_root(project)
        self.assertFalse(result["success"])
        self.assertNotIn("rename_to", result)
        self.assertIn("lowercase .ino", result["error"])

    def test_ghost_language_prompt_has_explicit_choices(self):
        from main.qt.project_dialog import ProjectDialog, _ProjectPrompt
        from main.qt.glass import GlassDialog

        # Four sketch types and no Cancel (December 19): closing the prompt chooses none.
        for answer, language in (("Arduino C", "arduino_c"), ("Arduino C++", "arduino"), ("PLC", "plc"),
                                 ("MicroPython", "micropython"), ("Cancel", None)):
            parent = GlassDialog()
            self.addCleanup(parent.deleteLater)
            parent._style_project_prompt = lambda prompt: None

            def click():
                prompt = APP.activeModalWidget()
                try:
                    button = next((button for button in prompt.buttons() if button.text().replace("&", "") == answer), None)
                    if button:
                        button.click()
                finally:
                    if prompt.isVisible():
                        prompt.reject()
            QTimer.singleShot(0, click)
            with patch.object(_ProjectPrompt, "paintEvent"):
                self.assertEqual(ProjectDialog._choose_ghost_language(parent), language)

    def test_bootstrap_installs_esp_idf_on_request_or_for_offline_mode(self):
        with patch.object(tools, "tool_store", return_value=self.root / "v5.5.2"), \
                patch("src.modules.offline_mode.offline_enabled", return_value=False), \
                patch.object(tools, "install_idf") as installer:
            self.assertFalse(bootstrap_micropython.offer_pending([]))
            self.assertFalse(bootstrap_micropython.offer_pending(["--lite"]))
            self.assertTrue(bootstrap_micropython.offer_pending(["--lite"], install_requested=True))
            self.assertFalse(bootstrap_micropython.offer_pending(["--new-window"], install_requested=True))
            self.assertTrue(bootstrap_micropython.offer_pending([], install_requested=True))
            view = Mock()
            self.assertFalse(bootstrap_micropython.complete_offer("later", view=view))
            installer.assert_not_called()
            self.assertEqual(view.method_calls, [])
        # Offline Mode prepares MicroPython unasked, until ESP-IDF and the sketch tools' wheels are kept.
        with patch.object(tools, "tool_store", return_value=self.root / "v5.5.2"), \
                patch("src.modules.offline_mode.offline_enabled", return_value=True):
            self.assertTrue(bootstrap_micropython.offer_pending([]))
            self.assertFalse(bootstrap_micropython.offer_pending(["--lite"]))
            with patch.object(tools, "idf_ready", return_value=True):
                self.assertTrue(bootstrap_micropython.offer_pending([]))
                with patch.object(tools, "tool_wheels_ready", return_value=True):
                    self.assertFalse(bootstrap_micropython.offer_pending([]))

    def test_kept_wheels_install_the_sketch_tools_without_internet(self):
        with patch.object(tools, "tool_store", return_value=self.root):
            python = self.root / "python"
            self.assertNotIn("--no-index", tools._pip_command(python, tools.PROGRAM_TOOLS))
            download = tools._pip_command(python, tools.PROGRAM_TOOLS, "download")
            self.assertEqual(download[download.index("--dest") + 1], str(self.root / "wheels"))
            (self.root / "wheels").mkdir()
            for spec in tools.PROGRAM_TOOLS:
                name, version = spec.split("==")
                self.assertFalse(tools.tool_wheels_ready())
                (self.root / "wheels" / f"{name.replace('-', '_')}-{version}-py3-none-any.whl").touch()
            self.assertTrue(tools.tool_wheels_ready())
            offline = tools._pip_command(python, tools.PROGRAM_TOOLS)
            self.assertEqual(offline[offline.index("--find-links") + 1], str(self.root / "wheels"))
            self.assertIn("--no-index", offline)
            self.assertNotIn("--no-index", tools._pip_command(python, [tools.MPY_CROSS, "esptool==4.8.1"]))
            # A sketch's tools install quietly: pip's lines name the wheel store's folder on this PC.
            self.assertNotIn("--quiet", offline)
            self.assertIn("--quiet", tools._pip_command(python, tools.PROGRAM_TOOLS, quiet=True))
            log = micropython_log.MicroPythonBuildLog(Mock(), self.root, "ESP32 / WROOM", "COM10")
            for line in (r"Looking in links: c:\Users\Admin\AppData\Local\MCU-Flasher\micropython\wheels",
                         r"Processing C:\Users\Admin\AppData\Local\MCU-Flasher\micropython\wheels\mpy_cross.whl",
                         "Processing /home/owner/.micropython/wheels/mpremote.whl",
                         r"Requirement already satisfied: pyserial in c:\sketch\.venv\lib\site-packages"):
                log.report(line)
            log.api.emit.assert_not_called()
            log.report("Installed mpy-cross 1.29.0 and mpremote 1.29.0")
            self.assertEqual(log.api.emit.call_count, 1)
            # A failed download is reported, never raised: firmware comes first. Cancelling still stops.
            report = Mock()
            with patch.object(tools, "run_tool", side_effect=FileNotFoundError("pip")):
                tools.prepare_tool_wheels(python, cwd=self.root, report=report)
            self.assertIn("were not kept", report.call_args.args[0])
            with patch.object(tools, "run_tool", side_effect=InterruptedError("cancelled")), \
                    self.assertRaises(InterruptedError):
                tools.prepare_tool_wheels(python, cwd=self.root, report=report)

    def test_sketch_rename_moves_the_folder_its_main_ino_and_recent_entry(self):
        project = self.root / "blink"
        project.mkdir()
        (project / "blink.ino").write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
        (project / "notes.h").write_text("// notes\n", encoding="utf-8")
        (project / "blink.mcusim").write_text("{}", encoding="utf-8")
        (self.root / "taken").mkdir()
        python = create_project_scaffold(str(self.root), "pysketch", language="micropython")
        backend = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        backend.is_busy, backend.sketch_dir_path, backend.modified_files = False, None, {}
        with patch("main.core.config_store.config_lock", return_value=nullcontext()), \
                patch.object(web_bridge, "find_project_window", return_value=None), \
                patch.object(web_bridge, "replace_recent_project") as recent:
            self.assertIn("already exists", backend.rename_sketch_project(str(project), "taken")["error"])
            self.assertFalse(backend.rename_sketch_project(str(project), "bad/name")["success"])
            with patch.object(web_bridge, "find_project_window", return_value={"pid": 1}):
                self.assertIn("Close", backend.rename_sketch_project(str(project), "blink_two")["error"])
            recent.assert_not_called()
            self.assertTrue((project / "blink.ino").is_file())
            result = backend.rename_sketch_project(str(project), "blink two")
            renamed = self.root / "blink two"
            self.assertEqual((result["success"], result["path"]), (True, str(renamed.resolve())))
            self.assertEqual(sorted(path.name for path in renamed.iterdir()), ["blink two.ino", "blink two.mcusim", "notes.h"])
            self.assertFalse(project.exists())
            recent.assert_called_once_with(str(project.resolve()), str(renamed.resolve()))
            # MicroPython renames only the folder: main.py keeps its name.
            result = backend.rename_sketch_project(python, "pysketch2")
            self.assertTrue(result["success"], result)
            self.assertTrue((self.root / "pysketch2/main.py").is_file())
            # A case-only rename goes through its intermediate name.
            result = backend.rename_sketch_project(str(renamed), "Blink Two")
            self.assertTrue(result["success"], result)
            self.assertEqual(sorted(path.name for path in (self.root / "Blink Two").iterdir()), ["Blink Two.ino", "Blink Two.mcusim", "notes.h"])

    def test_idf_environment_keeps_downloads_and_temporary_files_in_the_installation(self):
        store = self.real_tool_store()
        self.assertEqual(store.parents[2], ROOT / "src")
        env = tools._idf_environment(self.root)
        for name in ("TEMP", "TMP", "TMPDIR", "PIP_CACHE_DIR", "IDF_COMPONENT_CACHE_PATH",
                     "IDF_PATH", "IDF_TOOLS_PATH", "IDF_PYTHON_ENV_PATH"):
            self.assertTrue(Path(env[name]).is_relative_to(self.root), name)
        # Git never describes an enclosing checkout: not the store's, nor the unpacked release's.
        self.assertEqual(env["GIT_CEILING_DIRECTORIES"].split(os.pathsep),
                         [str(self.root), str(tools.micropython_source().parent)])

    def test_windows_store_uses_the_installation_and_enables_git_long_paths(self):
        with patch.object(sys, "platform", "win32"), patch.dict(os.environ, {"GIT_CONFIG_COUNT": "0"}):
            self.assertEqual(self.real_tool_store().parents[1], ROOT / "src" / "micropython")
            env = tools._idf_environment(self.root)
        self.assertEqual(env["GIT_CONFIG_KEY_1"], "core.longpaths")
        self.assertEqual(env["GIT_CONFIG_VALUE_1"], "true")
        self.assertEqual(env["GIT_CONFIG_KEY_2"], "core.autocrlf")
        self.assertEqual(env["GIT_CONFIG_VALUE_2"], "false")
        self.assertEqual(env["IDF_TOOLS_PATH"], str(self.root))

    def test_windows_store_on_a_network_share_moves_to_the_pcs_own_disk(self):
        # Junctions cannot point at a share, so GCC's short path needs the store on a local disk.
        from src.modules import windows_components

        local = r"C:\Users\Someone\AppData\Local"
        on_share = lambda path: str(path).startswith(("\\\\", "N:"))
        with patch.object(sys, "platform", "win32"), patch.dict(os.environ, {"LOCALAPPDATA": local}), \
                patch.object(windows_components, "on_network_share", side_effect=on_share), \
                patch.object(tools, "Path", lambda value="": PureWindowsPath(value)):
            self.assertEqual(tools._local_windows_store(PureWindowsPath(r"\\natsuki\mcu-flasher\src")),
                             PureWindowsPath(local, "MCU-Flasher", "micropython"))
            self.assertIsNone(tools._local_windows_store(PureWindowsPath(r"C:\MCUFlasher\src")))
        with patch.object(sys, "platform", "win32"), patch.dict(os.environ, {"LOCALAPPDATA": r"N:\Local"}), \
                patch.object(windows_components, "on_network_share", side_effect=on_share), \
                patch.object(tools, "Path", lambda value="": PureWindowsPath(value)):
            self.assertIsNone(tools._local_windows_store(PureWindowsPath(r"\\natsuki\mcu-flasher\src")))
        with patch.object(sys, "platform", "linux"):
            self.assertIsNone(tools._local_windows_store(PureWindowsPath(r"\\natsuki\mcu-flasher\src")))

    def released_firmware(self, board, chip, *, extra=()):
        """Pin a release archive for ``board`` that the store already downloaded, so no test goes online."""
        import zipfile

        release = tools._Release(f"micropython-{tools.MICROPYTHON_VERSION}-{board}.zip", 0, "", ())
        archive = tools.tool_store() / "dist" / "firmware" / release.name
        archive.parent.mkdir(parents=True)
        flasher = {"flash_files": {"0x0": "bootloader/bootloader.bin", "0x8000": "partition_table/partition-table.bin",
                                   "0x10000": "micropython.bin"}, "write_flash_args": [],
                   "extra_esptool_args": {"chip": chip, "before": "default_reset", "after": "hard_reset",
                                          "stub": True}}
        with zipfile.ZipFile(archive, "w") as bundle:
            for name in tools._PREBUILT_FILES:
                bundle.writestr(name, json.dumps(flasher) if name == "flasher_args.json" else b"image " + name.encode())
            for name in extra:
                bundle.writestr(name, b"other")
        data = archive.read_bytes()
        return patch.dict(tools._FIRMWARE_ASSETS, {board: (len(data), hashlib.sha256(data).hexdigest())})

    def test_released_firmware_takes_the_place_of_a_board_build(self):
        # Each board compiled for about ten minutes on every PC; its released images need none.
        board = next(entry for entry in tools.FIRMWARE_TARGETS if entry.id == "ESP32_GENERIC_C3")
        store = tools.tool_store()
        stale = store / "builds" / board.id
        (stale / "firmware").mkdir(parents=True)
        (stale / "firmware" / "old.bin").write_bytes(b"old")
        (stale / "windows-build.json").write_text("{}", encoding="utf-8")
        report = Mock()
        with self.released_firmware(board.id, board.chip), \
                patch.object(tools, "ensure_micropython_source", side_effect=AssertionError("compiled")):
            command, build = tools._build_firmware(store, board.id, {}, report=report, cancelled=None)
        self.assertEqual(build, store / "builds" / board.id / "firmware")
        self.assertEqual(sorted(path.relative_to(build).as_posix() for path in build.rglob("*") if path.is_file()),
                         sorted(tools._PREBUILT_FILES))
        self.assertFalse((stale / "windows-build.json").exists())
        self.assertFalse((stale / "firmware.prebuilt").exists())
        self.assertEqual(command[0], tools.venv_python(store / "python"))
        self.assertTrue(tools._firmware_built(store, board))
        self.assertIn("released ESP32_GENERIC_C3 firmware", report.call_args_list[-1].args[0])
        reset, images = micropython_backend._flash_recipe(build, board.chip, external_bridge=False)
        self.assertEqual(images[-6:-4], ["0x0", str((build / "bootloader/bootloader.bin").resolve())])

    def test_a_released_firmware_that_does_not_fit_its_board_is_built_instead(self):
        board = next(entry for entry in tools.FIRMWARE_TARGETS if entry.id == "ESP32_GENERIC_S3")
        store = tools.tool_store()
        for chip, extra in (("esp32c3", ()), (board.chip, ("../outside.bin",))):
            with self.subTest(chip=chip, extra=extra):
                shutil.rmtree(store, ignore_errors=True)
                report = Mock()
                with self.released_firmware(board.id, chip, extra=extra), \
                        patch.object(tools, "ensure_micropython_source", side_effect=LookupError("compiled")):
                    with self.assertRaisesRegex(LookupError, "compiled"):
                        tools._build_firmware(store, board.id, {}, report=report, cancelled=None)
                self.assertIn("building it here instead", report.call_args_list[-1].args[0])
                self.assertFalse((store / "builds" / board.id / "firmware.prebuilt").exists())
                self.assertFalse((store / "outside.bin").exists())
                self.assertFalse(tools._firmware_built(store, board))

    def test_every_released_firmware_is_pinned_for_a_known_board(self):
        for board, (size, sha256) in self.real_firmware_assets.items():
            with self.subTest(board=board), patch.dict(tools._FIRMWARE_ASSETS, self.real_firmware_assets):
                self.assertIn(board, tools.FIRMWARE_BOARDS)
                self.assertNotEqual(board, "ESP8266_GENERIC")
                self.assertGreater(size, 0)
                self.assertRegex(sha256, "^[0-9a-f]{64}$")
                self.assertTrue(tools._firmware_asset(board).urls[0].startswith(
                    "https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/download/"))

    def test_windows_git_checks_out_text_files_with_the_line_endings_lock_hashes_expect(self):
        git = shutil.which("git")
        if git is None:
            self.skipTest("Git is not installed")
        with patch.object(sys, "platform", "win32"), patch.dict(os.environ, {"GIT_CONFIG_COUNT": "0"}):
            env = tools._idf_environment(self.root)
        source = self.root / "tinyusb"
        source.mkdir()
        (source / ".gitattributes").write_text("* text=auto\n*.c text\n", encoding="utf-8")
        (source / "usb.c").write_bytes(b"int a;\nint b;\n")

        def git_run(*args, environment=env):
            subprocess.run([git, *args], cwd=self.root, env=environment, check=True,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        git_run("-C", str(source), "init", "-q")
        git_run("-C", str(source), "add", ".")
        git_run("-C", str(source), "-c", "user.name=fixture", "-c", "user.email=fixture@invalid",
                "commit", "-q", "-m", "fixture")
        without_eol = {key: value for key, value in env.items() if not key.startswith("GIT_CONFIG_")}
        # core.eol=crlf stands in for Windows Git's native line ending.
        for name, environment in (("windows-default", without_eol), ("setup", env)):
            git_run("clone", "-q", "-c", "core.eol=crlf", str(source), name, environment=environment)
        self.assertEqual((self.root / "windows-default/usb.c").read_bytes(), b"int a;\r\nint b;\r\n")
        self.assertEqual((self.root / "setup/usb.c").read_bytes(), b"int a;\nint b;\n")

    def test_opening_micropython_without_idf_preserves_the_project(self):
        (self.root / "main.py").write_text("from machine import Pin\n", encoding="utf-8")
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api.is_busy = False
        with patch.object(tools, "idf_ready", return_value=False):
            result = api.open_project(str(self.root))
        self.assertTrue(result["esp_idf_required"])
        self.assertFalse((self.root / ".venv").exists())

    def test_invalid_python_project_reports_its_problem_before_esp_idf(self):
        (self.root / "main.py").write_text("import pathlib\nprint(pathlib.Path.cwd())\n", encoding="utf-8")
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api.is_busy = False
        with patch.object(tools, "idf_ready", return_value=False):
            validation = api.validate_existing_project_folder(str(self.root))
            result = api.open_project(str(self.root))
        self.assertEqual(validation.get("language"), "micropython")
        self.assertFalse(validation["success"])
        self.assertFalse(result["success"])
        self.assertNotIn("esp_idf_required", result)
        self.assertEqual(result["error"], validation["error"])
        self.assertFalse((self.root / ".venv").exists())

    def test_idf_installer_requires_clean_bootstrap_outside_the_workspace(self):
        with patch.dict(os.environ, {"MCU_FLASHER_WORKSPACE_RUNTIME": "1"}), \
                patch.object(tools, "tool_store", side_effect=AssertionError("The guarded workspace reached the installer")):
            with self.assertRaisesRegex(RuntimeError, "setup runs in Bootstrap"):
                tools.install_idf(report=Mock(), cancelled=lambda: False)

    def test_ready_idf_repairs_missing_python_version_marker_without_reinstalling(self):
        python = tools.venv_python(self.root / "python")
        for path in (python, self.root / "esp-idf/tools/idf.py"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        (self.root / "tools").mkdir()
        (self.root / "build-tools.json").touch()
        base = tools.private_python()
        tools._write_record(self.root / "ready.json", dict(tools._SETUP_RECEIPT, base=str(base)))
        marker = self.root / "python/idf_version.txt"
        with patch.object(tools, "tool_store", return_value=self.root), \
                patch.object(tools, "run_tool") as run, \
                patch.dict(os.environ, {"MCU_FLASHER_WORKSPACE_RUNTIME": "", "MCU_FLASHER_OFFLINE_RUNTIME": ""}):
            self.assertTrue(tools.idf_ready())
            tools.install_idf(report=Mock(), cancelled=lambda: False)
            self.assertEqual(marker.read_text(encoding="utf-8"), "5.5")
            marker.write_text("5.4", encoding="utf-8")
            tools.install_idf(report=Mock(), cancelled=lambda: False)
            self.assertEqual(marker.read_text(encoding="utf-8"), "5.4")
            run.assert_not_called()

    def test_bootstrap_install_failure_is_optional_and_can_be_retried_in_settings(self):
        view = Mock()
        with patch.object(tools, "tool_store", return_value=self.root / "v5.5.2"), \
                patch.object(tools, "install_idf", side_effect=OSError("Network unavailable")) as install:
            self.assertFalse(bootstrap_micropython.complete_offer("install", view=view))
        install.assert_called_once_with(report=view.detail, cancelled=None, progress=view.progress,
                                        firmware=view.firmware)
        view.end_progress.assert_called_once_with()
        failed, retry = (call.args for call in view.result.call_args_list)
        self.assertEqual(failed, ("ESP-IDF setup failed: Network unavailable", "warn"))
        self.assertEqual(retry[1], "warn")
        self.assertIn("Settings → MicroPython setup", retry[0])
        self.assertIn(str(self.root / "v5.5.2" / "setup.log"), retry[0])

    def test_bootstrap_setup_names_firmware_that_did_not_build(self):
        view = Mock()
        with patch.object(tools, "tool_store", return_value=self.root), \
                patch.object(tools, "install_idf", return_value=["ESP32_GENERIC_C6"]):
            self.assertTrue(bootstrap_micropython.complete_offer("install", view=view))
        (_ready, tag), (warning, warning_tag) = (call.args for call in view.result.call_args_list)
        self.assertEqual((tag, warning_tag), ("ok", "warn"))
        self.assertIn("ESP32_GENERIC_C6", warning)

    def test_bootstrap_setup_view_gets_one_live_row_and_one_result(self):
        view = Mock()
        status = tools.SetupStatus("Downloading", "ESP-IDF source", 40, 3.2)

        headers = []

        def install(*, report, cancelled, progress, firmware):
            report("Cloning into 'esp-idf'...")
            progress(status)
            headers.append(firmware)

        with patch.object(tools, "idf_ready", return_value=False), \
                patch.object(tools, "install_idf", side_effect=install):
            self.assertTrue(bootstrap_micropython.complete_offer("install", view=view))
        self.assertEqual(headers, [view.firmware], "each board's firmware is headed in the setup view")
        lines = ("[3/9] Building C object esp-idf/mbedtls/library/error.c.obj", "FAILED: main.c.obj",
                 "main.c:4: error: fixture", "warning: fixture", "Project build complete.")
        self.assertEqual([bootstrap_micropython.firmware_line_tone(line) for line in lines],
                         ["dim", "error", "error", "warning", "info"])
        self.assertEqual([call[0] for call in view.method_calls],
                         ["section", "detail", "progress", "end_progress", "result"])
        self.assertEqual(view.result.call_args.args[1], "ok")
        head, bar = bootstrap_micropython.progress_row(status).splitlines()
        self.assertEqual(head, f"  ESP-IDF {tools.IDF_VERSION}: Downloading — ESP-IDF source")
        self.assertEqual((bar.count("▰"), bar.count("▱")), (20, 30))
        self.assertTrue(bar.endswith(" 40%"))
        from src.modules.bootstrap_presentation import parse_package_rows
        row, = parse_package_rows("pio", bootstrap_micropython.progress_row(status))
        self.assertEqual((row.name, row.status, row.percent), ("ESP-IDF source", "Downloading", 40))
        waiting = tools.SetupStatus("Preparing", "ESP-IDF Python environment", None, 70.0)
        self.assertEqual(bootstrap_micropython.progress_row(waiting),
                         f"  ESP-IDF {tools.IDF_VERSION}: Preparing — ESP-IDF Python environment")

    def test_esp_idf_setup_output_becomes_one_progress_line(self):
        events = []
        ticks = iter(range(1_000_000))
        tracker = tools.SetupProgress(events.append, clock=lambda: float(next(ticks)))
        tracker.skip("git")
        tracker.begin("esp-idf")
        tracker.fraction(0.5)
        self.assertEqual((events[-1].phase, events[-1].item, events[-1].percent), ("Downloading", "ESP-IDF", 50))
        self.assertFalse(tracker.consume("Downloading esp-idf-v5.5.2.zip (1,435 MB)…"))
        tracker.begin("esp-idf-unpack")
        tracker.fraction(1.0)
        tracker.skip("micropython")
        tracker.skip("micropython-unpack")
        tracker.begin("tools")
        for line in ("Installing tools: xtensa-esp-elf@1, cmake@2", "Installing xtensa-esp-elf@1",
                     "Downloading https://example.invalid/xtensa.tar.xz"):
            self.assertFalse(tracker.consume(line))
        self.assertTrue(all(tracker.consume(line) for line in ("10%", "60%", "100%", "Done")))
        self.assertFalse(tracker.consume("Skipping cmake@2 (already installed)"))
        tracker.begin("python")
        self.assertIsNone(events[-1].percent)
        self.assertFalse(tracker.consume("Collecting click"))
        tracker.begin("firmware")
        tracker.board(0, 2, "ESP32_GENERIC")
        self.assertFalse(tracker.consume("[50/100] Building C object esp-idf/main/CMakeFiles/main.c.obj"))
        self.assertEqual((events[-1].item, events[-1].percent), ("ESP32_GENERIC firmware (1 of 2)", 50))
        tracker.consume("[90/96] Linking bootloader.elf")  # The bootloader's nested build is not the firmware's.
        self.assertEqual(events[-1].percent, 50)
        tracker.board(1, 2, "ESP32_GENERIC_C6")
        self.assertEqual((events[-1].item, events[-1].percent), ("ESP32_GENERIC_C6 firmware (2 of 2)", 0))
        tracker.fraction(1.0)
        overall = [event.overall for event in events]
        self.assertEqual(overall, sorted(overall))
        self.assertEqual((events[-1].item, events[-1].percent, overall[-1]), ("ESP32_GENERIC_C6 firmware (2 of 2)", 100, 100.0))

    def test_esp_idf_progress_is_paced_and_never_moves_back(self):
        now = [0.0]
        events = []
        tracker = tools.SetupProgress(events.append, clock=lambda: now[0])
        tracker.begin("esp-idf")
        for percent in range(1, 100):
            tracker.fraction(percent / 100)
        self.assertEqual(len(events), 1)
        now[0] += 1
        tracker.fraction(0.10)
        self.assertEqual(len(events), 1)
        tracker.fraction(0.995)
        self.assertEqual([event.percent for event in events], [0, 99])

    def test_terminal_setup_view_prints_each_phase_once(self):
        import io
        stream = io.StringIO()
        view = bootstrap_micropython.TerminalSetupView(stream)
        for percent in (0, 10, 20):
            view.progress(tools.SetupStatus("Downloading", "ESP-IDF source", percent, percent / 10))
        view.detail("Cloning into 'esp-idf'...")
        view.progress(tools.SetupStatus("Installing", "ESP32-family toolchains", 5, 31.0))
        view.result("MicroPython firmware tools are ready.", "ok")
        self.assertEqual(stream.getvalue().splitlines(), [
            f"ESP-IDF {tools.IDF_VERSION} · Downloading ESP-IDF source · 0%",
            f"ESP-IDF {tools.IDF_VERSION} · Installing ESP32-family toolchains · 5%",
            "MicroPython firmware tools are ready."])

    def test_idf_setup_log_keeps_output_but_not_progress_counters(self):
        def prepare(root, report, cancelled, progress, _firmware):
            progress.begin("tools")
            for line in ("Installing tools: xtensa-esp-elf@1", "Installing xtensa-esp-elf@1", "40%", "Done"):
                report(line)

        report = Mock()
        statuses = []
        with patch.object(tools, "tool_store", return_value=self.root), \
                patch.object(tools, "_prepare_idf", side_effect=prepare), \
                patch.object(tools, "idf_ready", side_effect=[False, True]), \
                patch.dict(os.environ, {"MCU_FLASHER_WORKSPACE_RUNTIME": "", "MCU_FLASHER_OFFLINE_RUNTIME": ""}):
            tools.install_idf(report=report, cancelled=None, progress=statuses.append)
        log = (self.root / "setup.log").read_text(encoding="utf-8")
        self.assertIn("Installing xtensa-esp-elf@1", log)
        self.assertTrue(log.rstrip().endswith("ESP-IDF setup finished."))
        self.assertNotIn("40%", log)
        self.assertNotIn("40%", "".join(call.args[0] for call in report.call_args_list))
        self.assertEqual(statuses[0].item, "ESP32-family toolchains")

    def test_sdk_plan_preserves_pinned_compilers_and_omits_debug_tools(self):
        manifest = self.root / "esp-idf/tools/tools.json"
        manifest.parent.mkdir(parents=True)
        pinned = [{"name": name, "versions": [{"name": "pinned", "sha256": "expected"}]}
                  for name in sorted(tools._BUILD_TOOLS)]
        unexpected = [{"name": "openocd-esp32"}, {"name": "xtensa-esp-elf-gdb"}, {"name": "dfu-util"}]
        manifest.write_text(json.dumps({"version": 1, "tools": pinned + unexpected}), encoding="utf-8")
        result = tools._idf_build_tools(self.root)
        self.assertEqual(json.loads(result.read_bytes()), {"version": 1, "tools": pinned})
        self.assertEqual(len(json.loads(manifest.read_bytes())["tools"]), len(pinned) + len(unexpected))

    def test_idf_progress_keeps_changes_without_repeating_percentages(self):
        report = Mock()
        result = tools.run_tool(
            [sys.executable, "-I", "-B", "-c",
             "import sys; sys.stdout.write('15%\\r' * 500 + '16%\\rDone.\\n')"],
            cwd=self.root, report=report, capture=True,
        )
        self.assertEqual(result, ["15%", "16%", "Done."])
        self.assertEqual([event.args[0] for event in report.call_args_list], result)

    def toolchain_fixture(self, name="xtensa-esp-elf", version="esp-14.2.0_20251107",
                          multilibs=("", "esp32", "esp32s3/no-rtti")):
        """A minimal installed toolchain in the real on-disk layout."""
        folder = self.root / "tools" / name / version
        sysroot = folder / name / name
        gcc = folder / name / "lib/gcc" / name / "14.2.0"
        for multilib in multilibs:
            base = gcc / multilib if multilib else gcc
            base.mkdir(parents=True, exist_ok=True)
            (base / "libgcc.a").touch()
            headers = sysroot / "include/c++/14.2.0" / name
            if multilib:
                headers = headers / multilib
            headers.mkdir(parents=True, exist_ok=True)
            (headers / "bits").mkdir(exist_ok=True)
            for sentinel in tools._CPP_SENTINELS:
                (headers / sentinel).touch()
        return folder

    def test_windows_idf_runner_restores_script_imports_and_uses_utf8(self):
        tools_dir = self.root / "ESP-IDF with spaces" / "tools"
        tools_dir.mkdir(parents=True)
        (tools_dir / "python_version_checker.py").write_text("marker = 'sibling'\n", encoding="utf-8")
        script = tools_dir / "idf_tools.py"
        script.write_text("import sys, python_version_checker\n"
                          "print(__name__, python_version_checker.marker, sys.flags.utf8_mode)\n"
                          "print(sys.argv[0])\nprint(*sys.argv[1:])\nprint('\u0393')\n", encoding="utf-8")
        with patch.object(sys, "platform", "win32"):
            command = tools.idf_script_command(sys.executable, script, "export", "one argument")
        lines = tools.run_tool(command, cwd=self.root, capture=True,
                               environment=dict(tools._environment(), PYTHONIOENCODING="ascii", PYTHONUTF8="0"))
        self.assertEqual(lines, ["__main__ sibling 1", str(script), "export one argument", "\u0393"])

    def test_windows_idf_python_runs_scripts_that_import_their_siblings(self):
        # idf.py runs "python idf_tools.py check-python-dependencies" itself, without our runner.
        site_packages = self.root / "store/python/Lib/site-packages"
        site_packages.mkdir(parents=True)
        (site_packages / tools._SCRIPT_DIRECTORY_HOOK_NAME).write_text("damaged", encoding="utf-8")
        with patch.object(sys, "platform", "linux"):
            tools._ensure_script_directory_hook(self.root / "store")
        self.assertEqual((site_packages / tools._SCRIPT_DIRECTORY_HOOK_NAME).read_text(encoding="utf-8"), "damaged")
        with patch.object(sys, "platform", "win32"):
            tools._ensure_script_directory_hook(self.root / "store")
            tools._ensure_script_directory_hook(self.root / "store")
        self.assertEqual((site_packages / tools._SCRIPT_DIRECTORY_HOOK_NAME).read_text(encoding="utf-8"),
                         tools._SCRIPT_DIRECTORY_HOOK)

        tools_dir = self.root / "ESP-IDF with spaces" / "tools"
        tools_dir.mkdir(parents=True)
        (tools_dir / "python_version_checker.py").write_text("marker = 'sibling'\n", encoding="utf-8")
        script = tools_dir / "idf_tools.py"
        # -P is what the embeddable runtime's ._pth sets; addsitedir reads the hook as site does at startup.
        script.write_text(f"import site, sys\nsite.addsitedir({str(site_packages)!r})\n"
                          "import python_version_checker\nprint(sys.flags.safe_path, python_version_checker.marker)\n",
                          encoding="utf-8")
        result = subprocess.run([sys.executable, "-P", "-s", "-B", str(script)], cwd=self.root,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "True sibling"), result.stderr)
        result = subprocess.run([sys.executable, "-P", "-s", "-B", "-c",
                                 f"import site, sys; site.addsitedir({str(site_packages)!r}); print(sys.path[0] == '')"],
                                cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.stdout.strip(), "False", result.stderr)

    def test_windows_idf_export_uses_the_script_runner(self):
        with patch.object(sys, "platform", "win32"), \
                patch.object(tools, "run_tool", return_value=["PATH=exported"]) as run:
            env = tools._idf_export(self.root, sys.executable, {"PATH": "original"}, None)
        command = run.call_args.args[0]
        self.assertEqual(command[1:8], ["-I", "-B", "-u", "-X", "utf8", "-c", tools._IDF_SCRIPT_RUNNER])
        self.assertEqual(command[8], self.root / "esp-idf/tools/idf_tools.py")
        self.assertEqual(command[-3:], ["export", "--format", "key-value"])
        self.assertEqual(env["PATH"], os.pathsep.join((str(self.root / "python/Scripts"), "exported")))

    def test_firmware_builds_size_their_compiler_jobs_from_the_store_and_source_only(self):
        with patch("main.core.build_resources.get_optimal_compiler_jobs", return_value=5) as jobs:
            self.assertEqual(tools._firmware_jobs(self.root / "store"), 5)
        jobs.assert_called_once_with(storage_paths=(self.root / "store", tools.micropython_source()), storage_wait=True,
                                     storage_only=True)

    def test_idf_export_names_the_esp_idf_version_components_read(self):
        # esp_wifi_remote sources idf_v$ESP_IDF_VERSION/Kconfig*: without it the ESP32-P4 chose no
        # Wi-Fi co-processor and esp_hosted stopped at "Unknown Slave Target".
        with patch.object(tools, "run_tool", return_value=["PATH=exported", "ESP_IDF_VERSION=wrong"]):
            env = tools._idf_export(self.root, sys.executable, {"PATH": "original"}, None)
        self.assertEqual(env["ESP_IDF_VERSION"], "5.5")
        self.assertNotIn("ESP_IDF_VERSION", tools._environment())

    def test_windows_gcc_paths_shorten_the_bundle_and_keep_other_tools(self):
        from src.modules import windows_tool_paths as paths
        root = self.root / "SDK with spaces"
        xtensa = root / "tools/xtensa-esp-elf/esp-14.2.0_20251107/xtensa-esp-elf/bin"
        riscv = root / "tools/riscv32-esp-elf/esp-14.2.0_20251107/riscv32-esp-elf/bin"
        untouched = root / "tools/ninja/1.0/ninja/bin"
        outside = self.root / "other/riscv32-esp-elf/bin"
        for directory in (xtensa, riscv):
            directory.mkdir(parents=True)
        aliases = [PureWindowsPath(r"C:\.mcuflasher-app\gcc-0123456789ab"),
                   PureWindowsPath(r"C:\.mcuflasher-app\gcc-fedcba987654")]
        with patch.object(tools.os, "pathsep", ";"), \
                patch.object(paths, "esp_idf_installation_alias", side_effect=aliases) as junction:
            path = tools._windows_gcc_paths(root, ";".join(map(str, (xtensa, untouched, riscv, outside))))
        self.assertEqual(path.split(";"), [str(aliases[0] / "bin"), str(untouched),
                                          str(aliases[1] / "bin"), str(outside)])
        self.assertEqual([call.args for call in junction.call_args_list],
                         [(xtensa.parent.resolve(), "gcc"), (riscv.parent.resolve(), "gcc")])

    def test_windows_toolchain_repair_keeps_other_versions_and_replaces_missing_headers(self):
        name, version = "xtensa-esp-elf", "esp-14.2.0_20251107"
        folder = self.toolchain_fixture(name, version)
        previous = self.toolchain_fixture(name, "esp-older")
        header = folder / f"{name}/{name}/include/c++/14.2.0/{name}/esp32s3/no-rtti/bits/cpu_defines.h"
        header.unlink()
        tools._write_record(self.root / "build-tools.json", {"tools": [
            {"name": name, "versions": [{"name": version, "status": "recommended"}]}
        ]})

        def install(command, **_options):
            self.assertEqual(command[-2:], ["install", f"{name}@{version}"])
            self.assertFalse(folder.exists())
            self.assertTrue(previous.is_dir())
            self.toolchain_fixture(name, version)

        with patch.object(tools, "_install_idf_tools", side_effect=install) as installed:
            tools._repair_windows_toolchains(["python"], root=self.root, cwd=self.root,
                                             env={}, report=Mock(), cancelled=None)
            tools._repair_windows_toolchains(["python"], root=self.root, cwd=self.root,
                                             env={}, report=Mock(), cancelled=None)
        installed.assert_called_once()
        self.assertTrue(header.is_file())
        self.assertTrue(previous.is_dir())

    def test_download_runs_while_it_moves_and_stops_when_silent(self):
        # Output keeps a slow download alive past the stall limit; silence ends it.
        moving = "import sys, time\nfor n in range(8):\n    print(n, flush=True); time.sleep(0.25)"
        self.assertEqual(tools.run_tool([sys.executable, "-I", "-B", "-c", moving], cwd=self.root,
                                        timeout=30, stall=1), 0)
        with self.assertRaisesRegex(TimeoutError, "no progress for 1 seconds"):
            tools.run_tool([sys.executable, "-I", "-B", "-c", "import time; time.sleep(20)"],
                           cwd=self.root, timeout=30, stall=1)

    def test_sdk_archive_fallback_reuses_pinned_manifest_and_store(self):
        original = {"IDF_TOOLS_PATH": str(self.root)}
        command = ["python", "idf_tools.py", "--tools-json", "build-tools.json", "install"]
        report = Mock()
        with patch.object(tools, "run_tool", side_effect=[
            RuntimeError("ERROR: Failed to download, and retry count has expired"), 0,
        ]) as run:
            tools._install_idf_tools(command, cwd=self.root, env=original, report=report, cancelled=None)
        self.assertEqual(run.call_args_list[0].args, run.call_args_list[1].args)
        self.assertEqual(run.call_args_list[1].kwargs["environment"],
                         dict(original, IDF_GITHUB_ASSETS="dl.espressif.com/github_assets"))
        self.assertNotIn("IDF_GITHUB_ASSETS", original)

    def test_incomplete_sdk_records_failure_without_readiness(self):
        with patch.object(tools, "tool_store", return_value=self.root), \
                patch.object(tools, "_prepare_idf", side_effect=RuntimeError("source download failed")), \
                patch.dict(os.environ, {"MCU_FLASHER_WORKSPACE_RUNTIME": "", "MCU_FLASHER_OFFLINE_RUNTIME": ""}):
            with self.assertRaisesRegex(RuntimeError, "source download failed"):
                tools.install_idf(report=Mock(), cancelled=None)
            self.assertFalse(tools.idf_ready())
        self.assertIn("ESP-IDF setup failed: source download failed",
                      (self.root / "setup.log").read_text(encoding="utf-8"))
        with patch.object(tools, "tool_store", return_value=self.root):
            self.assertEqual(tools.setup_problem(), "ESP-IDF setup failed: source download failed")

    def _ready_store(self, base):
        for path in (tools.venv_python(self.root / "python"), self.root / "esp-idf/tools/idf.py",
                     self.root / "build-tools.json"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        (self.root / "tools").mkdir(exist_ok=True)
        tools._write_record(self.root / "ready.json", dict(tools._SETUP_RECEIPT, base=str(base)))

    def test_readiness_accepts_another_spelling_of_the_same_interpreter(self):
        application = self.root / "application"
        python = application / "runtime/python"
        python.parent.mkdir(parents=True)
        python.touch()
        alias = self.directory_alias(application)
        self._ready_store(alias / "runtime/python")
        with patch.object(tools, "tool_store", return_value=self.root), \
                patch.object(tools, "private_python", return_value=python):
            self.assertTrue(tools.idf_ready())
            self.assertEqual(tools.setup_problem(), "")
        moved = self.root / "moved/runtime/python"
        moved.parent.mkdir(parents=True)
        moved.touch()
        with patch.object(tools, "tool_store", return_value=self.root), \
                patch.object(tools, "private_python", return_value=moved):
            self.assertFalse(tools.idf_ready())

    def test_finished_install_must_pass_the_workspace_readiness_check(self):
        with patch.object(tools, "tool_store", return_value=self.root), \
                patch.object(tools, "_prepare_idf"), \
                patch.dict(os.environ, {"MCU_FLASHER_WORKSPACE_RUNTIME": "", "MCU_FLASHER_OFFLINE_RUNTIME": ""}):
            with self.assertRaisesRegex(RuntimeError, "readiness check"):
                tools.install_idf(report=Mock(), cancelled=None)
            self.assertIn("did not pass the readiness check", tools.setup_problem())

    def test_locked_download_folder_is_published_after_the_lock_clears(self):
        source, destination = self.root / "download", self.root / "published"
        source.mkdir()
        locked = PermissionError(13, "Access is denied")
        from src.modules import file_access
        with patch.object(file_access, "rename_exclusive", side_effect=[locked, locked, None]) as rename, \
                patch.object(tools.time, "sleep") as sleep:
            tools._rename_into_place(source, destination, attempts=60)
        self.assertEqual(rename.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        with patch.object(file_access, "rename_exclusive", side_effect=FileExistsError(17, "exists")) as rename:
            with self.assertRaises(FileExistsError):
                tools._rename_into_place(source, destination, attempts=60)
        rename.assert_called_once()

    def test_release_download_resumes_and_is_never_downloaded_twice(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        payload = os.urandom(300_000)
        ranges = []

        class Release(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/portal":  # A captive portal answers every request with its own page.
                    self.send_response(200)
                    self.send_header("Content-Length", "13")
                    self.end_headers()
                    self.wfile.write(b"<html></html>")
                    return
                ranges.append(self.headers.get("Range"))
                # /plain ignores Range, as some proxies do; the download then starts over.
                start = 0 if self.path == "/plain" else int((self.headers.get("Range") or "bytes=0-")[6:-1])
                self.send_response(206 if start else 200)
                if start:
                    self.send_header("Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}")
                self.send_header("Content-Length", str(len(payload) - start))
                self.end_headers()
                self.wfile.write(payload[start:])

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Release)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"
        digest = hashlib.sha256(payload).hexdigest()
        dist = self.root / "dist"
        dist.mkdir()
        report = Mock()
        with patch.dict(os.environ, {"no_proxy": "*", "NO_PROXY": "*"}):
            release = tools._Release("esp-idf.zip", len(payload), digest, (f"{url}/release",))
            (dist / "esp-idf.zip.part").write_bytes(payload[:100_000])
            self.assertEqual(tools._download(release, dist, report=report, cancelled=None), dist / "esp-idf.zip")
            self.assertEqual(ranges, ["bytes=100000-"])
            self.assertTrue(report.call_args_list[0].args[0].startswith("Resuming esp-idf.zip at "))
            tools._download(release, dist, report=report, cancelled=None)
            self.assertEqual(len(ranges), 1, "A verified archive is never downloaded again.")
            report.assert_called_with("Using the downloaded esp-idf.zip.")
            self.assertEqual((dist / "esp-idf.zip").read_bytes(), payload)

            plain = tools._Release("plain.zip", len(payload), digest, (f"{url}/plain",))
            (dist / "plain.zip.part").write_bytes(b"x" * 1000)
            self.assertEqual(tools._download(plain, dist, report=Mock(), cancelled=None).read_bytes(), payload)

            wrong = tools._Release("wrong.zip", len(payload), "0" * 64, (f"{url}/release",))
            with self.assertRaisesRegex(RuntimeError, "did not match its published SHA-256"):
                tools._download(wrong, dist, report=Mock(), cancelled=None)
            self.assertEqual(sorted(path.name for path in dist.iterdir()), ["esp-idf.zip", "plain.zip"])
            with self.assertRaises(InterruptedError):
                tools._download(wrong, dist, report=Mock(), cancelled=lambda: True)

            portal = tools._Release("portal.zip", len(payload), digest, (f"{url}/portal",))
            (dist / "portal.zip.part").write_bytes(payload[:1000])
            with patch.object(tools.time, "sleep"), self.assertRaisesRegex(RuntimeError, "could not be downloaded"):
                tools._download(portal, dist, report=Mock(), cancelled=None)
            self.assertEqual((dist / "portal.zip.part").read_bytes(), payload[:1000],
                             "a page that is not the release never replaces a partial download")

    def test_release_unpack_leaves_out_git_history_links_and_other_ports(self):
        import io
        import tarfile
        import zipfile
        archive = self.root / "esp-idf-v9.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            for name in ("esp-idf-v9/tools/idf.py", "esp-idf-v9/.git/HEAD", "esp-idf-v9/components/bt/.git",
                         "esp-idf-v9/components/bt/host.c"):
                bundle.writestr(name, name)
        target = self.root / "esp-idf"
        (target / "partial").mkdir(parents=True)
        fractions = []
        tools._unpack_release(target, archive, tools._Release(archive.name, 1, "f" * 64, ()),
                              cancelled=None, progress=fractions.append)

        def files(folder):
            return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())
        self.assertEqual(files(target), [tools._RELEASE_MARK, "components/bt/host.c", "tools/idf.py"])
        self.assertEqual(fractions[-1], 1.0)
        self.assertEqual(json.loads((target / tools._RELEASE_MARK).read_bytes()), {"sha256": "f" * 64})

        archive = self.root / "micropython-9.tar.xz"
        with tarfile.open(archive, "w:xz") as bundle:
            for name, link in (("lib/micropython-lib/README.md", None), ("lib/stm32lib/huge.c", None),
                               ("lib/tinyusb/AGENTS.md", None), ("lib/tinyusb/CLAUDE.md", "AGENTS.md"),
                               ("ports/esp32/CMakeLists.txt", None)):
                info = tarfile.TarInfo(f"micropython-9/{name}")
                if link:
                    info.type, info.linkname = tarfile.SYMTYPE, link
                else:
                    info.size = len(name)
                bundle.addfile(info, None if link else io.BytesIO(name.encode()))
        release = tools._Release(archive.name, archive.stat().st_size, "e" * 64, (), skip=("lib/stm32lib",))
        target = self.root / "micropython"
        with self.assertRaises(InterruptedError):
            tools._unpack_release(target, archive, release, cancelled=lambda: True, progress=Mock())
        self.assertFalse((target / tools._RELEASE_MARK).exists(), "An interrupted unpack is never marked finished.")
        tools._unpack_release(target, archive, release, cancelled=None, progress=Mock())
        self.assertEqual(files(target), [tools._RELEASE_MARK, "lib/micropython-lib/README.md",
                                         "lib/tinyusb/AGENTS.md", "ports/esp32/CMakeLists.txt"])
        self.assertTrue(any(path == "lib/stm32lib" for path in tools._MP_RELEASE.skip))
        self.assertNotIn("lib/micropython-lib", tools._MP_RELEASE.skip)
        self.assertNotIn("lib/berkeley-db-1.xx", tools._MP_RELEASE.skip)

    def test_setup_downloads_only_the_releases_it_does_not_already_hold(self):
        class Unpacked(Exception):
            pass

        def prepare():
            downloads, unpacked = [], []
            with patch.object(tools, "private_python", return_value=Path(sys.executable)), \
                    patch.object(tools, "_prepare_git"), \
                    patch.object(tools, "run_tool", return_value=["3.14.0"]), \
                    patch.object(tools, "_download", side_effect=lambda release, folder, **_: (
                        downloads.append(release.name), folder / release.name)[1]), \
                    patch.object(tools, "_unpack_release", side_effect=lambda path, *_args, **_kw: unpacked.append(path.name)), \
                    patch.object(tools, "_idf_build_tools", side_effect=Unpacked):
                with self.assertRaises(Unpacked):
                    tools._prepare_idf(self.root, Mock(), None)
            return downloads, unpacked

        source = tools.micropython_source()
        both = [tools._IDF_RELEASE.name, tools._MP_RELEASE.name]
        self.assertEqual(prepare(), (both, ["esp-idf", source.name]))
        for path, release in ((self.root / "esp-idf", tools._IDF_RELEASE), (source, tools._MP_RELEASE)):
            tools._write_record(path / tools._RELEASE_MARK, {"sha256": release.sha256})
        self.assertEqual(prepare(), ([], []))
        # A store set up from Git clones keeps its ESP-IDF; its own older MicroPython goes.
        (self.root / "esp-idf" / tools._RELEASE_MARK).unlink()
        (self.root / "esp-idf/.git").mkdir()
        (self.root / "build-tools.json").write_text("{}", encoding="utf-8")
        earlier = self.root / "micropython"
        tools._write_record(earlier / tools._RELEASE_MARK, {"sha256": "0" * 64})
        self.assertEqual(prepare(), ([], []))
        self.assertFalse(earlier.exists())
        # A store that unpacked this release itself moves it beside the archive instead of unpacking it again.
        shutil.rmtree(source)
        tools._write_record(earlier / tools._RELEASE_MARK, {"sha256": tools._MP_RELEASE.sha256})
        (earlier / "ports/esp32").mkdir(parents=True)
        self.assertEqual(prepare(), ([], []))
        self.assertFalse(earlier.exists())
        self.assertTrue((source / "ports/esp32").is_dir())

    def test_only_an_esp32c6_build_without_its_bluetooth_library_fetches_it(self):
        class Stop(Exception):
            pass

        commands = []

        def run(command, **_options):
            commands.append(command)
            raise Stop  # What follows is the build itself.

        self.unpacked_source()
        with patch.object(tools, "_git_path", return_value="git"), patch.object(tools, "_idf_command", return_value=["python"]), \
                patch.object(tools, "run_tool", side_effect=run):
            for board in ("ESP32_GENERIC_C6", "ESP32_GENERIC"):
                with self.assertRaises(Stop):
                    tools._build_firmware(self.root, board, {}, report=Mock(), cancelled=None)
            (self.root / "esp-idf" / tools._BT_LIBS["esp32c6"] / "esp32c6").mkdir(parents=True)
            with self.assertRaises(Stop):
                tools._build_firmware(self.root, "ESP32_GENERIC_C6", {}, report=Mock(), cancelled=None)
        self.assertEqual([command[-1] for command in commands if "submodule" in command], [tools._BT_LIBS["esp32c6"]],
                         "A Git clone from an earlier release fetches it once; a release archive already holds it.")

    def test_esp8266_flashes_micropythons_official_image_without_an_idf_build(self):
        image = self.root / "dist/ESP8266_GENERIC.bin"
        with patch.object(tools, "_download", return_value=image) as download, \
                patch.object(tools, "run_tool", side_effect=AssertionError("ESP8266 built with ESP-IDF")):
            command, build = tools._build_firmware(self.root, "ESP8266_GENERIC", {}, report=Mock(), cancelled=None)
        self.assertEqual((command, build), ([tools.venv_python(self.root / "python")], image))
        self.assertIs(download.call_args.args[0], tools._ESP8266_RELEASE)
        reset, write = micropython_backend._flash_recipe(image, "esp8266", external_bridge=False)
        self.assertIn("hard_reset", reset)
        self.assertEqual(write, ["write_flash", "--flash_size", "detect", "0x0", str(image)])

    def test_setup_builds_every_board_and_keeps_going_past_a_failed_one(self):
        tools._write_record(self.root / "esp-idf" / tools._RELEASE_MARK, {"sha256": tools._IDF_RELEASE.sha256})
        self.unpacked_source()
        probe = self.root / "builds/ESP32_GENERIC/submodules"
        probe.mkdir(parents=True)
        built, statuses, firmware = [], [], Mock()

        def build(_root, board, _env, **_options):
            built.append(board)
            if board == "ESP32_GENERIC_S2":
                raise RuntimeError("cmake exited with code 1.")

        with patch.object(tools, "private_python", return_value=Path(sys.executable)), \
                patch.object(tools, "_prepare_git"), \
                patch.object(tools, "run_tool", return_value=[f"ESP-IDF {tools.IDF_VERSION}"]), \
                patch.object(tools, "_idf_build_tools"), patch.object(tools, "_install_idf_tools"), \
                patch.object(tools, "_ensure_idf_python_version"), patch.object(tools, "_pip_install"), \
                patch.object(tools, "_idf_export", return_value={}), \
                patch.object(tools, "_released_firmware", return_value=False), \
                patch.object(tools, "_build_firmware", side_effect=build):
            failed = tools._prepare_idf(self.root, Mock(), None, tools.SetupProgress(statuses.append), firmware)
        self.assertEqual(built, list(tools.FIRMWARE_BOARDS))
        self.assertEqual(failed, ["ESP32_GENERIC_S2"])
        self.assertFalse(probe.exists())
        self.assertEqual(tools._record(self.root / "ready.json")["chips"], list(tools.CHIPS))
        count = len(tools.FIRMWARE_TARGETS)
        self.assertEqual(statuses[-1].item, f"{tools.FIRMWARE_TARGETS[-1].id} firmware ({count} of {count})")
        # Each board's header first, then its result: the S2 is the one that did not build.
        self.assertEqual([call.args for call in firmware.call_args_list],
                         [(board, index, count, result) for index, board in enumerate(tools.FIRMWARE_TARGETS)
                          for result in (None, board.id != "ESP32_GENERIC_S2")])
        # A store where no firmware builds is not ready: setup fails and is offered again.
        with patch.object(tools, "private_python", return_value=Path(sys.executable)), \
                patch.object(tools, "_prepare_git"), \
                patch.object(tools, "run_tool", return_value=[f"ESP-IDF {tools.IDF_VERSION}"]), \
                patch.object(tools, "_idf_build_tools"), patch.object(tools, "_install_idf_tools"), \
                patch.object(tools, "_ensure_idf_python_version"), patch.object(tools, "_pip_install"), \
                patch.object(tools, "_idf_export", return_value={}), \
                patch.object(tools, "_released_firmware", return_value=False), \
                patch.object(tools, "_build_firmware", side_effect=RuntimeError("cmake exited with code 1.")), \
                self.assertRaisesRegex(RuntimeError, "No MicroPython firmware built"):
            tools._prepare_idf(self.root, Mock(), None)
        self.assertFalse((self.root / "ready.json").exists())

    def test_released_firmware_downloads_side_by_side_and_a_bad_archive_builds_after(self):
        boards = [board for board in tools.FIRMWARE_TARGETS
                  if board.id in ("ESP32_GENERIC", "ESP32_GENERIC_S3", "ESP32_GENERIC_C3", "ESP8266_GENERIC")]
        boards.append(tools.Board("Fixture", "FIXTURE_NO_RELEASE", "esp32c3"))  # No archive: builds here.
        together = threading.Barrier(4, timeout=10)  # The four ready-made boards are fetched at once.
        lock, built, statuses, firmware, report = threading.Lock(), [], [], Mock(), Mock()

        def install(_root, board, *, report, cancelled):
            together.wait()
            report(f"fetched {board}")
            return board != "ESP32_GENERIC_C3"  # Its archive is unusable: a local build follows.

        def download(release, folder, *, report, cancelled, progress=None):
            together.wait()
            raise OSError("fixture network down")

        def build(_root, board, _env, **options):
            with lock:
                built.append((board, options.get("prebuilt")))

        progress = tools.SetupProgress(statuses.append)
        with patch.object(tools, "_FIRMWARE_ASSETS", self.real_firmware_assets), \
                patch.object(tools, "_install_prebuilt_firmware", side_effect=install), \
                patch.object(tools, "_download", side_effect=download), \
                patch.object(tools, "_build_firmware", side_effect=build), \
                patch.object(sys, "platform", "linux"):
            failed = tools._prepare_boards(self.root, boards, {}, report, None, progress, firmware)
            receipt = tools._firmware_failure_receipt()  # As this platform records it.
        self.assertEqual(failed, ["ESP8266_GENERIC"])
        self.assertEqual(built, [("ESP32_GENERIC_C3", False), ("FIXTURE_NO_RELEASE", False)])
        self.assertEqual(tools._record(self.root / "builds/ESP8266_GENERIC" / tools._FAILED_MARK), receipt)
        rows = [dict(status.boards) for status in statuses if status.boards]
        self.assertEqual(rows[0], {board.id: "Waiting" for board in boards[:4]})
        self.assertEqual(rows[-1], {"ESP32_GENERIC": "Ready", "ESP32_GENERIC_S3": "Ready",
                                    "ESP32_GENERIC_C3": "Builds next", "ESP8266_GENERIC": "Download failed"})
        lines = [call.args[0] for call in report.call_args_list]
        self.assertIn("[ESP32_GENERIC_S3] fetched ESP32_GENERIC_S3", lines)
        self.assertTrue(any(line.startswith("[ESP8266_GENERIC] MicroPython firmware for ESP8266_GENERIC could not "
                                            "be downloaded") for line in lines), lines)
        results = {call.args[0].id: call.args[3] for call in firmware.call_args_list if call.args[3] is not None}
        self.assertEqual(results, {"ESP32_GENERIC": True, "ESP32_GENERIC_S3": True, "ESP8266_GENERIC": False,
                                   "ESP32_GENERIC_C3": True, "FIXTURE_NO_RELEASE": True})

    def test_a_cancel_stops_every_firmware_download(self):
        boards = [board for board in tools.FIRMWARE_TARGETS if board.chip != "esp8266"][:5]
        cancel = threading.Event()

        def install(_root, board, *, report, cancelled):
            if board == boards[0].id:
                cancel.set()
                raise InterruptedError("MicroPython operation cancelled.")
            for _ in range(200):
                if cancelled():
                    raise InterruptedError("MicroPython operation cancelled.")
                threading.Event().wait(0.01)
            return True

        with patch.object(tools, "_FIRMWARE_ASSETS", self.real_firmware_assets), \
                patch.object(tools, "_install_prebuilt_firmware", side_effect=install), \
                patch.object(tools, "_build_firmware", side_effect=AssertionError("no build after a cancel")), \
                self.assertRaises(InterruptedError):
            tools._prepare_boards(self.root, boards, {}, Mock(), cancel.is_set, tools.SetupProgress())

    def built_firmware(self, board, port):
        """A finished build of ``board`` configured from ``port``."""
        build = self.root / "builds" / board / "firmware"
        build.mkdir(parents=True)
        (build / "firmware.bin").touch()
        (build / "CMakeCache.txt").write_text(f"CMAKE_CACHEFILE_DIR:INTERNAL={build.as_posix()}\n"
                                              f"CMAKE_HOME_DIRECTORY:INTERNAL={port.as_posix()}\n", encoding="utf-8")

    def test_bootstrap_prepares_boards_without_current_firmware(self):
        port = tools.micropython_source() / "ports/esp32"
        port.mkdir(parents=True)
        self.built_firmware("ESP32_GENERIC", port)
        # Built before the source moved out of the SDK folder: CMake would refuse it.
        self.built_firmware("ESP32_GENERIC_S3", self.root / "micropython/ports/esp32")
        tools._write_record(self.root / "builds/ESP32_GENERIC_C5" / tools._FAILED_MARK,
                            tools._firmware_failure_receipt())
        tools._write_record(self.root / "builds/ESP32_GENERIC_C6" / tools._FAILED_MARK, {"source": "/earlier/release"})
        image = self.root / "dist" / tools._ESP8266_RELEASE.name
        image.parent.mkdir()
        with image.open("wb") as stream:
            stream.truncate(tools._ESP8266_RELEASE.size)
        with patch.object(tools, "tool_store", return_value=self.root), patch.object(tools, "idf_ready", return_value=True):
            self.assertEqual([board.id for board in tools.firmware_pending()],
                             ["ESP32_GENERIC_S2", "ESP32_GENERIC_S3", "ESP32_GENERIC_C2", "ESP32_GENERIC_C3",
                              "ESP32_GENERIC_C6", "ESP32_GENERIC_H2", "ESP32_GENERIC_P4", "ESP32_GENERIC_S3-SPIRAM_OCT"])
            self.assertEqual(bootstrap_micropython.firmware_pending(["--new-window"]), [])
        with patch.object(tools, "tool_store", return_value=self.root), patch.object(tools, "idf_ready", return_value=False):
            self.assertEqual(tools.firmware_pending(), [], "Without ESP-IDF, setup is offered instead.")

    def test_windows_retries_firmware_failures_from_before_the_short_compiler_paths(self):
        board = next(board for board in tools.BOARDS if board.chip == "esp32s3")
        mark = self.root / "builds" / board.id / tools._FAILED_MARK
        tools._write_record(mark, {"source": str(tools.micropython_source() / "ports/esp32")})
        with patch.object(sys, "platform", "win32"), patch.object(tools, "idf_ready", return_value=True), \
                patch.object(tools, "tool_store", return_value=self.root), \
                patch.object(tools, "_firmware_built", side_effect=lambda _root, item: item != board):
            self.assertEqual(tools.firmware_pending(), [board])
            tools._write_record(mark, tools._firmware_failure_receipt())
            self.assertEqual(tools.firmware_pending(), [])

    def test_windows_firmware_reconfigures_once_and_builds_with_the_same_paths(self):
        self.unpacked_source()
        board = "ESP32_GENERIC_S3-SPIRAM_OCT"
        build = self.root / "builds" / board / "firmware"
        build.mkdir(parents=True)
        previous = build / "long-compiler-path"
        previous.touch()
        new_object = build / "short-compiler-path"
        env = {"PATH": "original"}

        def run(command, **options):
            self.assertEqual(options["environment"]["PATH"], "short")
            self.assertEqual(options["cwd"], tools._windows_project(self.root, board))
            self.assertFalse(previous.exists(), "Old CMake and Ninja files must be retired before building.")
            if command[-1] == "reconfigure":
                build.mkdir(exist_ok=True)
            elif "--build" in command:
                new_object.touch()
            elif options.get("capture"):
                return ["mpy-cross"]

        with patch.object(sys, "platform", "win32"), \
                patch.object(tools, "_windows_gcc_paths", return_value="short"), \
                patch.object(micropython_windows, "prepare_project", side_effect=lambda _, project: project.mkdir(
                    parents=True, exist_ok=True)), \
                patch.object(tools.shutil, "which", return_value="cmake.exe"), \
                patch.object(tools, "run_tool", side_effect=run):
            command, folder = tools._build_firmware(self.root, board, env, report=Mock(), cancelled=None)
            self.assertEqual(command[-2:], ["-D", "MICROPY_BOARD_VARIANT=SPIRAM_OCT"])
            self.assertEqual(folder, build)
            self.assertEqual(env["PATH"], "original")
            self.assertTrue(new_object.is_file())
            with patch.object(tools, "_remove_tree", wraps=tools._remove_tree) as cleanup:
                tools._build_firmware(self.root, board, env, report=Mock(), cancelled=None)
            self.assertNotIn(build, [call.args[0] for call in cleanup.call_args_list])

    def test_windows_qstr_passes_large_compiler_arguments_in_a_file(self):
        flags = [f"-Ipath with spaces/{n:03d}/{'a' * 90}" for n in range(128)]
        flags.append('-DVERSION="two words"')
        with micropython_windows._response_command(["gcc.exe", *flags], self.root) as command:
            self.assertEqual(len(command), 2)
            response = Path(command[1][1:])
            contents = response.read_text(encoding="utf-8")
            self.assertGreater(len(contents), 8191)
            self.assertIn(f'"{flags[0]}"\n', contents)
            self.assertIn(r'"-DVERSION=\"two words\""', contents)
        self.assertFalse(response.exists())

    def test_windows_firmware_queue_shares_compiler_jobs_and_keeps_board_results(self):
        boards = tools.BOARDS[:4]
        source = self.unpacked_source()
        first_pair = threading.Barrier(2, timeout=5)
        entered = set()
        lock = threading.Lock()
        maximum = 0
        events = []

        def build(root, board, env, *, report, cancelled, source, jobs, prebuilt):
            nonlocal maximum
            self.assertFalse(prebuilt)  # Bootstrap's downloads come first.
            with lock:
                entered.add(board)
                maximum = max(maximum, len(entered))
            self.assertEqual(jobs, 3)
            self.assertEqual(env["PATH"], "short")
            self.assertEqual(source, tools.micropython_source())
            report("[2/30] Building C object driver.c.obj")
            try:
                if board in (boards[0].id, boards[1].id):
                    first_pair.wait()
                if board == boards[2].id:
                    raise RuntimeError("fixture compiler failure")
            finally:
                with lock:
                    entered.remove(board)

        progress = tools.SetupProgress(events.append)
        with patch.object(sys, "platform", "win32"), \
                patch("main.core.build_resources.get_optimal_compiler_jobs", return_value=6), \
                patch.object(tools, "ensure_micropython_source", return_value=source) as prepare_source, \
                patch.object(tools, "_windows_gcc_paths", return_value="short"), \
                patch.object(tools, "_released_firmware", return_value=False), \
                patch.object(tools, "_build_firmware", side_effect=build):
            failed = tools._prepare_boards(self.root, boards, {}, Mock(), None, progress)
        prepare_source.assert_called_once()
        self.assertEqual(maximum, 2)
        self.assertEqual(failed, [boards[2].id])
        self.assertTrue(any(dict(status.boards).get(boards[3].id) == "Pending" for status in events))
        self.assertEqual(dict(events[-1].boards)[boards[2].id], "Build failed")
        self.assertEqual(dict(events[-1].boards)[boards[3].id], "Ready")

    def test_bootstrap_builds_pending_boards_and_remembers_a_failure(self):
        boards = [board for board in tools.BOARDS if board.id in ("ESP32_GENERIC_S3", "ESP32_GENERIC_C3")]
        tools._write_record(self.root / "builds/ESP32_GENERIC_S3" / tools._FAILED_MARK, {"source": "/earlier/release"})
        (self.root / "setup.log").write_text("ESP-IDF setup finished.\n", encoding="utf-8")
        built, statuses, firmware, report = [], [], Mock(), Mock()

        def build(_root, board, _env, **_options):
            built.append(board)
            if board == "ESP32_GENERIC_C3":
                raise RuntimeError("cmake exited with code 1.")

        with patch.object(tools, "tool_store", return_value=self.root), \
                patch.object(tools, "firmware_pending", return_value=boards), \
                patch.object(tools, "_firmware_environment", return_value=(self.root, {})), \
                patch.object(tools, "_released_firmware", return_value=False), \
                patch.object(tools, "_build_firmware", side_effect=build):
            failed = tools.prepare_firmware(report=report, cancelled=None, progress=statuses.append, firmware=firmware)
        self.assertEqual((built, failed), (["ESP32_GENERIC_S3", "ESP32_GENERIC_C3"], ["ESP32_GENERIC_C3"]))
        self.assertFalse((self.root / "builds/ESP32_GENERIC_S3" / tools._FAILED_MARK).exists())
        self.assertEqual(tools._record(self.root / "builds/ESP32_GENERIC_C3" / tools._FAILED_MARK),
                         tools._firmware_failure_receipt())
        self.assertEqual([call.args for call in firmware.call_args_list],
                         [(boards[0], 0, 2, None), (boards[0], 0, 2, True), (boards[1], 1, 2, None), (boards[1], 1, 2, False)])
        self.assertEqual(statuses[0].overall, 0.0, "The bar counts only the boards.")
        self.assertEqual(statuses[-1].item, "ESP32_GENERIC_C3 firmware (2 of 2)")
        log = (self.root / "setup.log").read_text(encoding="utf-8")
        self.assertTrue(log.startswith("ESP-IDF setup finished.\nPreparing MicroPython firmware for "
                                       "ESP32_GENERIC_S3, ESP32_GENERIC_C3…\n"), log)
        self.assertIn("MicroPython firmware for ESP32_GENERIC_C3 did not build: cmake exited with code 1.", log)

        view = Mock()
        with patch.object(tools, "tool_store", return_value=self.root), patch.object(tools, "idf_ready", return_value=True), \
                patch.object(tools, "install_idf", side_effect=AssertionError("ESP-IDF installed again")), \
                patch.object(tools, "prepare_firmware", return_value=["ESP32_GENERIC_C3"]) as prepare:
            self.assertTrue(bootstrap_micropython.complete_offer("install", view=view))
        prepare.assert_called_once_with(report=view.detail, cancelled=None, progress=view.progress, firmware=view.firmware)
        view.section.assert_called_once_with(bootstrap_micropython.FIRMWARE_TITLE)
        (warning, warning_tag), = (call.args for call in view.result.call_args_list)
        self.assertEqual(warning_tag, "warn")
        self.assertIn("ESP32_GENERIC_C3", warning)
        view = Mock()
        with patch.object(tools, "tool_store", return_value=self.root), patch.object(tools, "idf_ready", return_value=True), \
                patch.object(tools, "prepare_firmware", side_effect=InterruptedError("cancelled")):
            self.assertFalse(bootstrap_micropython.complete_offer("install", view=view))
        self.assertEqual(view.result.call_args.args[1], "warn")
        self.assertIn("next start continues", view.result.call_args.args[0])

    def test_an_esp32_s3_with_octal_psram_gets_its_own_firmware(self):
        command = tools._idf_command(self.root, "ESP32_GENERIC_S3-SPIRAM_OCT", self.root / "build")
        self.assertEqual([str(part) for part in command[-4:]],
                         ["-D", "MICROPY_BOARD=ESP32_GENERIC_S3", "-D", "MICROPY_BOARD_VARIANT=SPIRAM_OCT"])
        self.assertEqual([str(part) for part in tools._idf_command(self.root, "ESP32_GENERIC_C3", self.root)[-2:]],
                         ["-D", "MICROPY_BOARD=ESP32_GENERIC_C3"])
        report = Mock()
        header = "Chip type:          ESP32-S3 (QFN56) (revision v0.2)\nFeatures:           Wi-Fi, BT 5 (LE), Dual Core + LP Core, 240MHz, {}\n"
        cases = (("Embedded PSRAM 8MB (AP_3v3)", "ESP32_GENERIC_S3-SPIRAM_OCT"),   # N16R8, the R8 package
                 ("Embedded PSRAM 16MB (AP_1v8)", "ESP32_GENERIC_S3-SPIRAM_OCT"),  # R16V
                 ("Embedded PSRAM 2MB (AP_3v3)", "ESP32_GENERIC_S3"),              # Quad PSRAM, the default build
                 ("Embedded Flash 8MB (GD)", "ESP32_GENERIC_S3"))
        with patch.object(tools, "tool_store", return_value=self.root):
            for features, expected in cases:
                with self.subTest(features=features), \
                        patch.object(tools, "run_tool", return_value=header.format(features).splitlines()) as run:
                    self.assertEqual(tools.firmware_for_chip("ESP32_GENERIC_S3", "/dev/ttyACM0", report=report,
                                                             cancelled=None), expected)
                    self.assertEqual(run.call_args.args[0][-5:], ["--chip", "esp32s3", "--port", "/dev/ttyACM0", "chip_id"])
            with patch.object(tools, "run_tool", side_effect=RuntimeError("No serial data received.")):
                self.assertEqual(tools.firmware_for_chip("ESP32_GENERIC_S3", "COM3", report=report, cancelled=None),
                                 "ESP32_GENERIC_S3")
            self.assertIn("could not be read", report.call_args.args[0])
            with patch.object(tools, "run_tool", side_effect=AssertionError("Only an ESP32-S3 is asked")):
                self.assertEqual(tools.firmware_for_chip("ESP32_GENERIC_C3", "COM3", report=report, cancelled=None),
                                 "ESP32_GENERIC_C3")

    def test_a_firmware_build_configured_elsewhere_starts_again(self):
        build, port = self.root / "builds/ESP32_GENERIC/firmware", tools.micropython_source() / "ports/esp32"
        build.mkdir(parents=True)
        port.mkdir(parents=True)
        self.assertFalse(tools._stale_build(build, port))
        cache = build / "CMakeCache.txt"
        cache.write_text(f"CMAKE_CACHEFILE_DIR:INTERNAL={build.as_posix()}\n"
                         f"CMAKE_HOME_DIRECTORY:INTERNAL={port.as_posix()}\n", encoding="utf-8")
        self.assertFalse(tools._stale_build(build, port))
        link = self.directory_alias(build)
        cache.write_text(f"CMAKE_CACHEFILE_DIR:INTERNAL={link.as_posix()}\n",
                         encoding="utf-8")
        self.assertFalse(tools._stale_build(build, port), "Another spelling of the same folder is the same build.")
        cache.write_text("CMAKE_CACHEFILE_DIR:INTERNAL=/gone/builds/ESP32_GENERIC/firmware\n", encoding="utf-8")
        self.assertTrue(tools._stale_build(build, port))
        # Setups before the bundled archive built from the store's own copy of MicroPython.
        earlier = self.root / "micropython/ports/esp32"
        earlier.mkdir(parents=True)
        cache.write_text(f"CMAKE_CACHEFILE_DIR:INTERNAL={build.as_posix()}\n"
                         f"CMAKE_HOME_DIRECTORY:INTERNAL={earlier.as_posix()}\n", encoding="utf-8")
        self.assertTrue(tools._stale_build(build, port))

    def test_a_runtime_without_venv_creates_environments_with_virtualenv(self):
        for probe, tool in ((0, ["venv", "--without-pip"]), (1, ["virtualenv", "--no-periodic-update"])):
            with patch("src.modules.windows_virtualenv.embeddable_python", return_value=False), \
                    patch.object(tools, "run_tool", side_effect=[probe, 0]) as run:
                tools._create_venv(Path(sys.executable), self.root / "env", copies=True, cwd=self.root, timeout=1)
            self.assertIn("import venv, ensurepip", run.call_args_list[0].args[0])
            command = [str(part) for part in run.call_args.args[0]]
            self.assertEqual(command[4:6], tool)
            self.assertEqual(command[-2:], ["--copies", str(self.root / "env")])

        base, target = self.root / "python.exe", self.root / "env"
        with patch("src.modules.windows_virtualenv.embeddable_python", return_value=True), \
                patch("src.modules.windows_virtualenv.virtualenv_arguments", return_value=["-c", "fixture"]) as args, \
                patch("src.modules.windows_virtualenv.give_own_interpreter") as whole, \
                patch.object(tools, "run_tool") as run:
            tools._create_venv(base, target, copies=True, cwd=self.root, timeout=1)
        args.assert_called_once_with(base, target, copies=True)
        whole.assert_called_once_with(base, target)
        run.assert_called_once_with([base, "-I", "-B", "-c", "fixture"], cwd=self.root, timeout=1)

    def test_private_git_is_only_prepared_when_missing(self):
        with patch.object(sys, "platform", "win32"), patch.object(tools, "_git_path", return_value=None), \
                patch.object(tools, "_install_mingit", return_value=self.root / "mingit/cmd/git.exe") as install:
            env = {"PATH": "fixture-path"}
            git = tools._prepare_git(self.root, env, Mock(), None)
        install.assert_called_once()
        self.assertEqual(git, str(self.root / "mingit/cmd/git.exe"))
        self.assertEqual(env["PATH"], str(self.root / "mingit/cmd") + os.pathsep + "fixture-path")

    def test_windows_path_prefers_a_verified_short_spelling(self):
        from pathlib import PureWindowsPath
        from src.modules import windows_tool_paths as paths
        root = PureWindowsPath(r"D:\Install with spaces\src\micropython\win32-amd64\v5.5.2")
        base = PureWindowsPath(r"D:\Install with spaces\src\_python\python.exe")
        short_root = PureWindowsPath(r"D:\INSTAL~1\src\micropython\win32-amd64\v5.5.2")
        short_base = PureWindowsPath(r"D:\INSTAL~1\src\_python\python.exe")
        with patch.object(sys, "platform", "win32"), \
                patch.object(paths, "windows_short_path", side_effect=[short_root, short_base]), \
                patch.object(paths, "esp_idf_installation_alias") as alias:
            self.assertEqual(tools._idf_execution_paths(root, base), (short_root, short_base))
        alias.assert_not_called()

    def test_windows_store_stays_in_src_and_takes_back_a_relocated_store(self):
        from src.modules import file_access, windows_tool_paths as paths
        with patch.object(sys, "platform", "win32"), \
                patch.object(file_access, "is_sync_managed_path", return_value=True):
            self.assertEqual(self.real_tool_store().parents[1], ROOT / "src" / "micropython")
        store = self.root / "src/micropython"
        old = self.root / "drive/.mcuflasher-app/idf-0123456789ab"
        (old / "win32-amd64/v5.5.2/tools").mkdir(parents=True)
        (old / "win32-amd64/v5.4.0").mkdir()
        (old / "win32-amd64/v5.4.0/ready.json").write_text("{}", encoding="utf-8")
        (store / "win32-amd64/v5.5.2/esp-idf").mkdir(parents=True)
        (store / "win32-amd64/v5.4.0").mkdir()
        (store / "win32-amd64/v5.4.0/ready.json").write_text('{"kept": 1}', encoding="utf-8")
        with patch.object(sys, "platform", "win32"), \
                patch.object(tools, "tool_store", return_value=store / "win32-amd64/v5.5.2"), \
                patch.object(paths, "drive_tool_folder", return_value=old) as folder:
            tools.reclaim_relocated_store()
        folder.assert_called_once_with(store.resolve(), "idf")
        self.assertTrue((store / "win32-amd64/v5.5.2/tools").is_dir())
        self.assertFalse((store / "win32-amd64/v5.5.2/esp-idf").exists(), "An unfinished in-app copy yields.")
        self.assertEqual(json.loads((store / "win32-amd64/v5.4.0/ready.json").read_bytes()), {"kept": 1})
        self.assertFalse(old.exists())

    def test_a_long_windows_store_runs_through_its_own_short_link(self):
        from pathlib import PureWindowsPath
        from src.modules import windows_tool_paths as paths

        class Resolved(PureWindowsPath):
            def resolve(self, strict=False):
                return self

        # A reported store: 75 characters put the deepest toolchain file at 264, past Windows' 259.
        root = Resolved(r"C:\Users\Owner\Documents\MCU_Flasher-v11\src\micropython\win32-amd64\v5.5.2")
        base = Resolved(r"C:\Users\Owner\Documents\MCU_Flasher-v11\src\_python\python.exe")
        link = Resolved(r"C:\.mcuflasher-app\esp-0123456789ab")
        self.assertEqual(len(str(root)), 75)
        with patch.object(sys, "platform", "win32"), \
                patch.object(paths, "windows_short_path", side_effect=lambda path: path), \
                patch.object(paths, "esp_idf_installation_alias", return_value=link) as make_link:
            self.assertEqual(tools._idf_execution_paths(root, base), (link, base))
            make_link.assert_called_once_with(root, "esp")
            within = Resolved(r"C:\Users\Owner\MCU_Flasher-v11\src\micropython\win32-amd64\v5.5.2")
            make_link.reset_mock()
            self.assertEqual(tools._idf_execution_paths(within, base), (within, base))
            make_link.assert_not_called()

    def test_short_lite_python_outside_the_app_needs_no_alias(self):
        from pathlib import PureWindowsPath
        from src.modules import windows_tool_paths as paths

        class Resolved(PureWindowsPath):
            def resolve(self, strict=False):
                return self

        root = Resolved(r"C:\MCU\src\micropython\win32-amd64\v5.5.2")
        base = Resolved(r"C:\Py314\python.exe")  # MCU_LITE_PYTHON: too shallow to have an app folder
        with patch.object(sys, "platform", "win32"), \
                patch.object(paths, "esp_idf_installation_alias", side_effect=AssertionError("Short paths need no alias")):
            self.assertEqual(tools._idf_execution_paths(root, base), (root, base))

    def test_serial_requires_a_matching_interpreter_before_writing(self):
        mpremote = ModuleType("mpremote")
        transport = ModuleType("mpremote.transport_serial")
        transport.SerialTransport = object
        transport.TransportError = type("TransportError", (Exception,), {})
        with patch.dict(sys.modules, {"mpremote": mpremote, "mpremote.transport_serial": transport}):
            protocol = importlib.import_module("src.modules.micropython_serial")
        self.addCleanup(sys.modules.pop, "src.modules.micropython_serial", None)
        device = Mock()
        device.eval.return_value = ("esp32", "Board with ESP32-S3")
        with patch.object(protocol, "PassiveTransport", return_value=device):
            with self.assertRaisesRegex(RuntimeError, "device reports"):
                protocol.upload("fixture-port", "esp32", [])
        device.fs_writefile.assert_not_called()
        device.close.assert_called_once()
        # A board running other firmware never answers as a REPL: the workspace writes MicroPython then.
        silent, ready = Mock(is_pty=False), Mock()
        silent.stop_sketch.side_effect = transport.TransportError("could not enter raw repl")
        with patch.object(protocol, "PassiveTransport", return_value=silent), self.assertRaises(protocol.NoRepl), \
                redirect_stdout(io.StringIO()) as notes:
            protocol._raw_repl("fixture-port", 0)
        # Before it gives up, the board is restarted the way esptool does and interrupted while it boots.
        silent.hard_reset.assert_called_once()
        self.assertEqual([call.args for call in silent.stop_sketch.call_args_list],
                         [(protocol._STOP_SECONDS,), (protocol._BOOT_SECONDS,)])
        self.assertIn("restarting the board", notes.getvalue())
        silent.close.assert_called_once()
        # A sketch that stops for the interrupts is never restarted.
        calm = Mock(is_pty=False)
        with patch.object(protocol, "PassiveTransport", return_value=calm):
            self.assertIs(protocol._raw_repl("fixture-port", 0), calm)
        calm.hard_reset.assert_not_called()
        # Freshly written firmware gets time to start MicroPython.
        with patch.object(protocol, "PassiveTransport", side_effect=[silent, ready]), \
                patch.object(protocol.time, "sleep"), redirect_stdout(io.StringIO()):
            self.assertIs(protocol._raw_repl("fixture-port", 30), ready)

    def test_a_stalled_first_transfer_is_written_again_over_a_new_link(self):
        mpremote = ModuleType("mpremote")
        transport = ModuleType("mpremote.transport_serial")
        transport.SerialTransport = object
        transport.TransportError = type("TransportError", (Exception,), {})
        sys.modules.pop("src.modules.micropython_serial", None)
        with patch.dict(sys.modules, {"mpremote": mpremote, "mpremote.transport_serial": transport}):
            protocol = importlib.import_module("src.modules.micropython_serial")
        self.addCleanup(sys.modules.pop, "src.modules.micropython_serial", None)
        with tempfile.TemporaryDirectory() as folder:
            files = [Path(folder, "main.py"), Path(folder, "tcp_link.py")]
            files[0].write_bytes(b"import tcp_link\n")
            files[1].write_bytes(b"x = 1\n" * 400)

            def board():
                device = Mock(is_pty=False)
                device.eval.return_value = ("esp32", "Generic ESP32 module with ESP32")
                device.exec.return_value = b""
                device.read_until.side_effect = [b">>> ", b"soft reboot\r\n"]
                device.serial.in_waiting = 0
                written = {}
                device.fs_writefile.side_effect = lambda path, data, **_: written.__setitem__(path, data)
                device.fs_readfile.side_effect = lambda path, **_: written[path]
                return device

            first, second = board(), board()
            # The first link takes main.py, then stops granting the raw-paste window for tcp_link.py.
            accepted = first.fs_writefile.side_effect

            def stall(path, data, **options):
                if len(first.fs_writefile.call_args_list) == 2:
                    raise transport.TransportError("COM3 did not accept more of the command in time.")
                accepted(path, data, **options)

            first.fs_writefile.side_effect = stall
            with patch.object(protocol, "PassiveTransport", side_effect=[first, second]), \
                    patch.object(protocol.time, "sleep"), redirect_stdout(io.StringIO()) as notes:
                protocol.upload("COM3", "esp32", files)
            self.assertIn("writing tcp_link.py once more", notes.getvalue())
            first.close.assert_called()
            # The stalled paste is ended before the link closes; the new link writes the file whole.
            self.assertIn(call(b"\x04"), first.serial.write.call_args_list)
            self.assertEqual([c.args[1] for c in second.fs_writefile.call_args_list], [files[1].read_bytes()])
            self.assertIn("Uploaded tcp_link.py", notes.getvalue())
            # A second stall is reported, not retried again.
            first, second = board(), board()
            first.fs_writefile.side_effect = second.fs_writefile.side_effect = \
                transport.TransportError("COM3 did not accept more of the command in time.")
            with patch.object(protocol, "PassiveTransport", side_effect=[first, second]), \
                    patch.object(protocol.time, "sleep"), redirect_stdout(io.StringIO()), \
                    self.assertRaises(transport.TransportError):
                protocol.upload("COM3", "esp32", files)

    def test_usb_interrupts_until_boot_py_and_main_py_have_both_stopped(self):
        mpremote = ModuleType("mpremote")
        transport = ModuleType("mpremote.transport_serial")
        transport.SerialTransport = object
        transport.TransportError = type("TransportError", (Exception,), {})
        sys.modules.pop("src.modules.micropython_serial", None)
        with patch.dict(sys.modules, {"mpremote": mpremote, "mpremote.transport_serial": transport}):
            protocol = importlib.import_module("src.modules.micropython_serial")
        self.addCleanup(sys.modules.pop, "src.modules.micropython_serial", None)
        PassiveTransport = protocol.PassiveTransport

        class Booting:
            """A board in boot.py's Wi-Fi wait: the first Ctrl-C ends boot.py, main.py starts,
            and only the third reaches the REPL."""

            def __init__(self):
                self.pending, self.interrupts, self.lines = bytearray(), 0, []

            def write(self, data):
                if data == b"\r\x03":
                    self.interrupts += 1
                    self.pending += b"Running standalone | Wi-Fi connecting\r\n"
                elif data == b"\r\x01" and self.interrupts >= 3:
                    self.pending += b"\r\n>>> \r\nraw REPL; CTRL-B to exit\r\n>"

            def inWaiting(self):
                return len(self.pending)

            def read(self, size=1):
                data = bytes(self.pending[:size])
                del self.pending[:size]
                return data

            def __setattr__(self, name, value):
                if name in ("dtr", "rts"):
                    self.lines.append((name, value))
                object.__setattr__(self, name, value)

        board = Booting()
        device = PassiveTransport.__new__(PassiveTransport)
        device.device_name, device.serial, device.is_pty = "fixture-port", board, False
        device.in_raw_repl = False
        device.stop_sketch(5)
        self.assertTrue(device.in_raw_repl)
        self.assertEqual(board.interrupts, 3)
        self.assertEqual(board.pending, bytearray(b">"))
        # esptool's hard reset: EN pulled low by RTS while DTR leaves GPIO0 high, then released.
        with patch.object(protocol.time, "sleep"):
            device.hard_reset()
        # Each RTS change is followed by DTR's own state: Windows' usbser.sys sends RTS only with DTR.
        self.assertEqual(board.lines, [("dtr", False), ("rts", True), ("dtr", False), ("rts", False), ("dtr", False)])

    def test_compile_routes_around_platformio_and_only_micropython_boards_are_targets(self):
        backend = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        backend.project_language = "micropython"
        with patch.object(micropython_backend, "start") as start:
            backend.compile_sketch()
            backend.upload_sketch()
            backend.build_micropython_firmware(flash=True)
        self.assertEqual([call.args[1] for call in start.call_args_list], ["compile", "upload", "flash"])
        info = micropython_backend.board_info("ESP32 / WROOM")
        self.assertEqual((micropython_backend.firmware_board(info), micropython_backend.serial_chip(info)),
                         ("ESP32_GENERIC", "esp32"))
        # PlatformIO's targets, even the same devkit, are not MicroPython boards.
        self.assertEqual(micropython_backend.board_info("ESP32 Dev Module"), {})
        self.assertFalse(micropython_backend.firmware_board({"platform": "espressif32", "board": "esp32dev", "mcu": "esp32"}))
        # The picker lists one row per board; setup prepares each, and the variants chips call for.
        boards = micropython_backend.boards()
        self.assertEqual([micropython_backend.firmware_board(entry) for entry in boards.values()],
                         [board.id for board in tools.BOARDS])
        self.assertEqual(list(tools.FIRMWARE_BOARDS), [board.id for board in tools.BOARDS + tools.VARIANTS])
        self.assertTrue(all(micropython_backend.program_target(entry) and micropython_backend.serial_chip(entry)
                            for entry in boards.values()))
        self.assertEqual(boards["ESP8266"]["platform"], "espressif8266")

    def test_switching_sketch_language_keeps_a_board_that_language_can_use(self):
        from main.core.board_catalog import BoardCatalog
        catalog = BoardCatalog({"ESP32 Dev Module": {"platform": "espressif32", "board": "esp32dev", "mcu": "ESP32",
                                                     "framework": "arduino"}})
        backend = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        backend.current_board, backend.sketch_dir_path, backend._language_boards = "", self.root, {}
        backend.project_language = "arduino"
        quiet = {name: Mock() for name in ("emit", "_load_compile_cache", "update_skip_compile_availability",
                                           "_sync_project_hardware_state")}
        with patch.multiple(backend, create=True, is_compile_or_upload_active=Mock(return_value=False), **quiet), \
                patch.object(web_bridge, "SUPPORTED_BOARDS", catalog), \
                patch.object(web_bridge, "load_gui_config", return_value={}), \
                patch.object(web_bridge, "save_gui_config"), patch.object(web_bridge, "set_project_remembered_board"), \
                patch.object(web_bridge, "add_recent_board") as recent, \
                patch.object(web_bridge, "get_project_remembered_board", return_value="ESP32 Dev Module"):
            backend.select_board("ESP32 Dev Module")
            backend.project_language = "micropython"
            backend._match_board_to_language()
            self.assertEqual(backend.current_board, "ESP32 / WROOM", "the same chip's MicroPython board")
            self.assertIs(backend.select_board("ESP32 Dev Module"), False)
            backend.select_board("ESP32-S3")
            backend.project_language = "arduino"
            backend._match_board_to_language()
            self.assertEqual(backend.current_board, "ESP32 Dev Module", "this window's last Arduino board")
            backend.project_language = "micropython"
            backend._match_board_to_language()
            self.assertEqual(backend.current_board, "ESP32-S3", "this window's last MicroPython board")
            backend._language_boards.clear()
            backend.project_language = "arduino"
            backend._match_board_to_language()
            self.assertEqual(backend.current_board, "ESP32 Dev Module", "the sketch's remembered board")
        # Recent and remembered boards stay PlatformIO's.
        self.assertEqual([call.args[0] for call in recent.call_args_list], ["ESP32 Dev Module"] * 3)

    def micro_console_operation(self, operation, run_tool, *, target=None):
        api = Mock(is_busy=False, active_operation=None, current_board="ESP32 / WROOM", current_port="COM10",
                   sketch_dir_path=self.root, _stop_requested=False, _op_session_id=1, serial_running=False)
        api._operation_worker_alive.return_value = False
        api._block_if_pending_ai_edits.return_value = False
        api._lock = threading.Lock()
        api._resolve_board_info.return_value = target or micropython_backend.board_info("ESP32 / WROOM")
        (self.root / "main.py").write_text("from machine import Pin\n", encoding="utf-8")
        with patch.object(micropython_backend, "tool_store", return_value=self.root), \
                patch.object(micropython_backend, "idf_ready", return_value=True), \
                patch.object(micropython_backend, "load_gui_config", return_value={}), \
                patch.object(micropython_backend, "port_occupied_owner", return_value=None), \
                patch.object(micropython_backend, "install_project_tools", return_value=sys.executable), \
                patch("main.core.webrepl.app_password", return_value=""), \
                patch.object(micropython_backend, "run_tool", side_effect=run_tool):
            micropython_backend.start(api, operation)
            api._operation_worker.join(timeout=5)
            self.assertFalse(api._operation_worker.is_alive())
        console = [call.args[1] for call in api.emit.call_args_list if call.args[0] == "console:log"]
        return api, console

    def test_compile_refuses_avr_before_running_the_compiler(self):
        compiler = Mock()
        _api, console = self.micro_console_operation("compile", compiler, target={
            "platform": "atmelavr", "board": "uno", "mcu": "atmega328p",
        })
        compiler.assert_not_called()
        self.assertTrue(any("Select a MicroPython board" in row["text"] for row in console))

    def test_compile_console_uses_arduino_style_file_diagnostics(self):
        def compile_error(_command, *, report, **_options):
            for line in ('Traceback (most recent call last):', 'File "main.py", line 2', 'SyntaxError: invalid syntax'):
                report(line)
            return 1

        api, console = self.micro_console_operation("compile", compile_error)
        self.assertIn({"text": "   COMPILING (mpy-cross)", "tag": "header", "newline": True}, console)
        self.assertIn({"text": "  Error at main.py:2", "tag": "error", "newline": True}, console)
        text = "\n".join(row["text"] for row in console)
        self.assertIn("Compilation FAILED after", text)
        self.assertIn("ISSUES LISTED BY FILE:", text)
        self.assertIn("Line 2: SyntaxError: invalid syntax", text)
        self.assertNotIn('Traceback (most recent call last):', text)
        api.emit.assert_any_call("console:progress", {"action": "Failed"})

    def test_upload_console_reports_repl_results_and_preserves_serial_output(self):
        board = {"version": "v1.29.0 on 2026-11-30", "cpu": 240000000, "flash": 8 << 20, "heap_used": 32768,
                 "heap_free": 98304, "fs": 6 << 20, "id": "aa:bb:cc:dd:ee:ff"}

        def upload_success(command, *, report, **_options):
            if any(Path(argument).name == "micropython_serial.py" for argument in command):
                for line in ("BOARD " + json.dumps(board), "Connected to ESP32 module with ESP32 on COM10.",
                             'PROGRESS {"label": "Writing", "file": "main.py", "done": 512, "size": 1024, "percent": 25.0}',
                             "Uploaded main.py",
                             'MEMORY {"heap_used": 32768, "heap_free": 98304, "fs": 6291456, "fs_free": 6000000}',
                             "SERIAL Ready"):
                    report(line)
            return 0

        api, console = self.micro_console_operation("upload", upload_success)
        text = "\n".join(row["text"] for row in console)
        for expected in ("COMPILING (mpy-cross)", "Compiled 1 source file", "Compilation successful!",
                         "UPLOADING (MicroPython REPL)", "Uploaded main.py", "Upload successful!"):
            self.assertIn(expected, text)
        boxes = [call.args for call in api._print_info_box.call_args_list]
        self.assertEqual([title for title, _rows in boxes],
                         ["Target Board", "Compilation Time Breakdown", "Actual Board", "Upload Time"])
        self.assertIn(("Upload Speed", "115200 baud (MicroPython REPL)"), boxes[0][1])
        # The connected board's own report, not the selected board's catalog entry.
        self.assertEqual(boxes[2][1], [("Model", "ESP32 module with ESP32"), ("MicroPython", "v1.29.0 on 2026-11-30"),
                                       ("CPU", "240 MHz"), ("Flash Size", "8 MB"), ("RAM", "128 KB heap"),
                                       ("Filesystem", "6 MB"), ("MAC Address", "aa:bb:cc:dd:ee:ff"), ("Port", "COM10")])
        # "Connecting…" becomes "Connected" in place: one row, not two.
        connection = [row for row in console if "MicroPython REPL" in row["text"] and "Connect" in row["text"]]
        self.assertEqual([row["text"] for row in connection],
                         ["  Connecting to the MicroPython REPL…", "  Connected to the MicroPython REPL"])
        self.assertEqual({row.get("progress_key") for row in connection}, {"1:micropython-connection-1"})
        progress, = [row for row in console if row.get("progress_key") == "1:upload-progress"]
        self.assertIn("Writing", progress["text"])
        self.assertIn(" 25.0% | main.py · 512 bytes of 1 KB", progress["text"])
        self.assertIn("RAM:   [==        ]  25.0% (used 32768 bytes from 131072 bytes)", text)
        self.assertIn("(used 291456 bytes from 6291456 bytes) · files on the board's filesystem", text)
        self.assertNotIn("BOARD {", text)
        api.emit.assert_any_call("serial:log", {"text": "Ready", "tag": "serial", "newline": True, "stream": False})
        api.emit.assert_any_call("console:progress", {"action": "Completed"})

    def test_data_folder_goes_to_the_boards_littlefs_with_its_subfolders(self):
        data = self.root / "data"
        for name, content in (("index.html", b"<h1>Hi</h1>"), ("css/site.css", b"body{}" * 200),
                              ("img/icons/led.svg", b"<svg/>"), (".hidden", b"x"), (".git/HEAD", b"ref"),
                              ("css/.draft.css", b"x")):
            (data / name).parent.mkdir(parents=True, exist_ok=True)
            (data / name).write_bytes(content)
        board = {"version": "v1.29.0", "fs": 6 << 20, "vfs": "VfsLfs2"}
        sent = []

        def upload(command, *, report, cwd=None, **_options):
            if any(Path(argument).name == "micropython_serial.py" for argument in command):
                files = [Path(argument) for argument in command[command.index("esp32") + 1:]]
                sent.extend((file.relative_to(cwd).as_posix(), file.read_bytes()) for file in files)
                report("BOARD " + json.dumps(board))
                report("Connected to ESP32 module with ESP32 on COM10.")
                for name, _content in sent:
                    report(f"Uploaded {name}")
            return 0

        api, console = self.micro_console_operation("upload", upload)
        # Subfolders keep their place, hidden names stay home, and data/ goes ahead of main.py.
        self.assertEqual([name for name, _content in sent],
                         ["data/css/site.css", "data/img/icons/led.svg", "data/index.html", "main.py"])
        self.assertEqual(dict(sent)["data/css/site.css"], b"body{}" * 200)
        text = "\n".join(row["text"] for row in console)
        self.assertIn("Compiled 1 source file", text)
        self.assertIn("data/ (3 files, 1.2 KB) goes to the board's /data folder with the sketch.", text)
        self.assertIn({"text": "  Uploaded data/index.html", "tag": "littlefs", "newline": True}, console)
        self.assertIn({"text": "  Uploaded main.py", "tag": "success", "newline": True}, console)
        self.assertIn({"text": "   LITTLEFS (data/)", "tag": "littlefs_header", "newline": True}, console)
        self.assertIn({"text": "  data/ (3 files, 1.2 KB) written to /data on the board's LittleFS.",
                       "tag": "littlefs", "newline": True}, console)
        boxes = {call.args[0]: (call.args[1], call.kwargs) for call in api._print_info_box.call_args_list}
        self.assertEqual(boxes["LittleFS Upload"], ([("Result", "Written and verified"),
                                                     ("Files", "3 from data/ (1.2 KB)"), ("Board Folder", "/data")],
                                                    {"tag": "littlefs_header"}))
        # The sketch's own files are counted apart from data/.
        self.assertIn(("Written", "1 source file"), boxes["Upload Time"][0])
        self.assertIn(("Filesystem", "6 MB LittleFS"), boxes["Actual Board"][0])
        api.emit.assert_any_call("console:progress", {"action": "Completed"})

    def test_data_files_that_differ_only_by_case_are_refused(self):
        (self.root / "data").mkdir()
        (self.root / "data/Logo.png").write_bytes(b"a")
        (self.root / "data/logo.png").write_bytes(b"b")
        if len(list((self.root / "data").iterdir())) < 2:
            self.skipTest("This filesystem folds case.")
        _api, console = self.micro_console_operation("compile", lambda *_args, **_options: 0)
        self.assertTrue(any("Use distinct file names in data/" in row["text"] for row in console))

    def test_upload_makes_every_folder_above_a_data_file_once(self):
        mpremote = ModuleType("mpremote")
        transport = ModuleType("mpremote.transport_serial")
        transport.SerialTransport = object
        transport.TransportError = type("TransportError", (Exception,), {})
        sys.modules.pop("src.modules.micropython_serial", None)
        with patch.dict(sys.modules, {"mpremote": mpremote, "mpremote.transport_serial": transport}):
            protocol = importlib.import_module("src.modules.micropython_serial")
        self.addCleanup(sys.modules.pop, "src.modules.micropython_serial", None)
        with tempfile.TemporaryDirectory() as folder:
            files = [Path(folder, name) for name in ("data/css/a.css", "data/css/b.css", "data/index.html", "main.py")]
            for file in files:
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(file.name.encode())
            device = Mock(is_pty=False)
            device.eval.return_value = ("esp32", "Generic ESP32 module with ESP32")
            device.exec.return_value = b""
            device.read_until.side_effect = [b">>> ", b"soft reboot\r\n"]
            device.serial.in_waiting = 0
            written = {}
            device.fs_writefile.side_effect = lambda path, data, **_: written.__setitem__(path, data)
            device.fs_readfile.side_effect = lambda path, **_: written[path]
            here = Path.cwd()
            os.chdir(folder)
            self.addCleanup(os.chdir, here)
            with patch.object(protocol, "PassiveTransport", return_value=device), \
                    patch.object(protocol.time, "sleep"), redirect_stdout(io.StringIO()) as notes:
                protocol.upload("COM3", "esp32", files)
            os.chdir(here)
            codes = [c.args[0] for c in device.exec.call_args_list]
            folders = [code for code in codes if "os.mkdir" in code]
            self.assertEqual(folders, ["import os\nfor d in ['/data', '/data/css']:\n try:\n  os.mkdir(d)\n"
                                       " except OSError:\n  pass"])
            renames = [code.split("os.rename(")[1] for code in codes if "os.rename" in code]
            self.assertEqual([rename.split(", ")[1].rstrip(")") for rename in renames],
                             ["'/data/css/a.css'", "'/data/css/b.css'", "'/data/index.html'", "'/main.py'"])
            self.assertIn("Uploaded data/css/b.css", notes.getvalue())
            # The board names its filesystem: LittleFS on ESP32 builds.
            self.assertIn("vfs.mount()", protocol._FACTS)

    def test_upload_to_a_board_without_micropython_writes_its_firmware_first(self):
        commands, built = [], []

        def run(command, *, report, **_options):
            command = [str(part) for part in command]
            commands.append(command)
            if command[4].endswith("micropython_serial.py") and "--after-flash" not in command:
                failure = RuntimeError("python exited with code 3.")
                failure.returncode = 3
                raise failure
            return 0

        @contextmanager
        def firmware(board, *, report, cancelled):
            built.append(board)
            yield ["sdk-python"], self.root, {}, self.root / "build"

        for prepared in (False, True):
            commands.clear()
            built.clear()
            with self.subTest(prepared=prepared), \
                    patch.object(micropython_backend, "idf_firmware", side_effect=firmware), \
                    patch.object(micropython_backend, "firmware_ready", return_value=prepared), \
                    patch.object(micropython_backend, "_flash_recipe", return_value=(["--after", "hard_reset"], ["write_flash"])):
                api, console = self.micro_console_operation("upload", run)
                self.assertEqual(built, ["ESP32_GENERIC"])
                uploads = [command[5] for command in commands if command[4].endswith("micropython_serial.py")]
                self.assertEqual(uploads, ["COM10", "--after-flash"])
                writes = [command for command in commands if "esptool" in command]
                self.assertEqual(len(writes), 1)
                self.assertEqual(writes[0][writes[0].index("--baud") + 1], str(constants.DEFAULT_UPLOAD_SPEED))
                text = "\n".join(row["text"] for row in console)
                self.assertIn("MicroPython ESP32_GENERIC firmware written.", text)
                self.assertIn("Upload successful!", text)
                # One sketch upload, paused for the firmware: the esptool step and the rest are named apart.
                self.assertEqual(text.count("   UPLOADING (MicroPython REPL)"), 1)
                self.assertIn("   FLASHING MICROPYTHON FIRMWARE (esptool)", text)
                self.assertIn("   RESUMING UPLOAD (MicroPython REPL)", text)
                self.assertNotIn("UPLOADING (esptool)", text)
                # Firmware Bootstrap prepared is written as it is: no build heading, no build.
                self.assertEqual("BUILDING MICROPYTHON FIRMWARE" in text, not prepared)
                api.emit.assert_any_call("console:progress", {"action": "Completed"})

    def test_prepared_firmware_is_written_without_a_build(self):
        report = Mock()
        with patch.object(tools, "tool_store", return_value=self.root), \
                patch.object(tools, "idf_ready", return_value=True), \
                patch.object(tools, "firmware_ready", return_value=True), \
                patch.object(tools, "_firmware_environment", return_value=(self.root, {"IDF": "1"})), \
                patch.object(tools, "_build_firmware") as build:
            with tools.idf_firmware("ESP32_GENERIC_S3", report=report, cancelled=None) as (command, _project, env, folder):
                self.assertEqual((env, folder), ({"IDF": "1"}, self.root / "builds/ESP32_GENERIC_S3/firmware"))
                self.assertTrue(command)
            with tools.idf_firmware("ESP8266_GENERIC", report=report, cancelled=None) as (command, _project, _env, folder):
                self.assertEqual(command, [tools.venv_python(self.root / "python")])
                self.assertEqual(folder.parent, self.root / "dist")
        build.assert_not_called()
        self.assertIn("firmware Bootstrap prepared", report.call_args.args[0])

    def test_upload_swaps_a_generic_s3_build_for_the_chips_psram(self):
        mpremote = ModuleType("mpremote")
        transport = ModuleType("mpremote.transport_serial")
        transport.SerialTransport = object
        transport.TransportError = type("TransportError", (Exception,), {})
        with patch.dict(sys.modules, {"mpremote": mpremote, "mpremote.transport_serial": transport}):
            protocol = importlib.import_module("src.modules.micropython_serial")
        self.addCleanup(sys.modules.pop, "src.modules.micropython_serial", None)
        # The board-side check decodes the PSRAM eFuse as esptool's get_psram_cap does.
        expression = protocol._OCTAL_PSRAM.replace("__import__('machine').mem32", "memory")
        for word4, word5, octal in ((1 << 3, 0, True), (2 << 3, 0, False), (3 << 3, 0, True),
                                    (0, 1 << 19, False), (0xFFFFFFE7, 0, False)):
            self.assertIs(eval(expression, {"memory": {0x60007054: word4, 0x60007058: word5}}), octal)
        reached = type("Reached", (Exception,), {})
        generic, octal_build = "Generic ESP32S3 module with ESP32-S3", "Generic ESP32S3 module with Octal-SPIRAM with ESP32-S3"
        for name, octal, check, swapped in ((generic, True, True, True), (octal_build, False, True, True),
                                            (octal_build, True, True, False), (generic, False, True, False),
                                            (generic, True, False, False),  # right after flashing
                                            ("ESP32-S3-DevKitC with ESP32-S3", True, True, False)):  # its own firmware
            with self.subTest(name=name, octal=octal, check=check):
                device = Mock()
                device.eval.side_effect = [("esp32", name), octal]
                device.exit_raw_repl.side_effect = reached
                with patch.object(protocol, "PassiveTransport", return_value=device), \
                        self.assertRaises(protocol.WrongBuild if swapped else reached):
                    protocol.upload("fixture-port", "esp32s3", [], check_build=check)
                device.fs_writefile.assert_not_called()

    def test_upload_makes_a_filesystem_the_board_could_not_mount(self):
        mpremote = ModuleType("mpremote")
        transport = ModuleType("mpremote.transport_serial")
        transport.SerialTransport = object
        transport.TransportError = type("TransportError", (Exception,), {})
        with patch.dict(sys.modules, {"mpremote": mpremote, "mpremote.transport_serial": transport}):
            protocol = importlib.import_module("src.modules.micropython_serial")
        self.addCleanup(sys.modules.pop, "src.modules.micropython_serial", None)
        reached = type("Reached", (Exception,), {})
        board = "Generic ESP32S3 module with Octal-SPIRAM with ESP32-S3"
        # Firmware written over an Arduino sketch: nothing mounted at /, statvfs reports 0 blocks.
        for size, mount_reply, made in ((0, b"Performing initial setup\r\nmade\r\n", True), (0, b"", False),
                                        (4096 * 1500, None, False)):
            with self.subTest(size=size, mount_reply=mount_reply):
                device = Mock()
                device.eval.return_value = ("esp32", board)
                device.exit_raw_repl.side_effect = reached
                device.exec.side_effect = lambda code: (
                    repr({"version": "v1.29.0", "fs": size, "fs_free": size}).encode()
                    if code in (protocol._FACTS, protocol._FILESYSTEM) else mount_reply)
                output = io.StringIO()
                with patch.object(protocol, "PassiveTransport", return_value=device), \
                        redirect_stdout(output), self.assertRaises(reached):
                    protocol.upload("fixture-port", "esp32s3", [], check_build=False)
                codes = [call.args[0] for call in device.exec.call_args_list]
                self.assertEqual(protocol._MOUNT_OR_MAKE_FILESYSTEM in codes, size == 0)
                self.assertEqual("so a new, empty one was made" in output.getvalue(), made)

        def no_inisetup(code):
            if code == protocol._FACTS:
                return repr({"fs": 0}).encode()
            raise transport.TransportError("ImportError: no module named 'inisetup'")

        device = Mock()
        device.eval.return_value = ("esp32", board)
        device.exec.side_effect = no_inisetup
        with patch.object(protocol, "PassiveTransport", return_value=device), \
                self.assertRaisesRegex(RuntimeError, "has no filesystem, and none could be made"):
            protocol.upload("fixture-port", "esp32s3", [], check_build=False)
        # The board-side code: MicroPython's own first start, after blanking the block it checks.
        for part in ("vfs.mount(bdev, '/')", "bdev.writeblocks(0, b'\\xff' * bdev.ioctl(5, 0))", "inisetup.setup()"):
            self.assertIn(part, protocol._MOUNT_OR_MAKE_FILESYSTEM)

    def test_upload_to_an_s3_with_the_wrong_psram_build_writes_the_chips_build_first(self):
        commands, built = [], []

        def run(command, *, report, **_options):
            command = [str(part) for part in command]
            commands.append(command)
            if command[4].endswith("micropython_serial.py") and "--after-flash" not in command:
                failure = RuntimeError("python exited with code 5.")
                failure.returncode = 5
                raise failure
            return 0

        @contextmanager
        def firmware(board, *, report, cancelled):
            built.append(board)
            yield ["sdk-python"], self.root, {}, self.root / "build"

        with patch.object(micropython_backend, "idf_firmware", side_effect=firmware), \
                patch.object(micropython_backend, "firmware_for_chip", return_value="ESP32_GENERIC_S3-SPIRAM_OCT"), \
                patch.object(micropython_backend, "_flash_recipe", return_value=(["--after", "hard_reset"], ["write_flash"])):
            _api, console = self.micro_console_operation("upload", run, target=micropython_backend.board_info("ESP32-S3"))
        self.assertEqual(built, ["ESP32_GENERIC_S3-SPIRAM_OCT"])
        uploads = [command[5] for command in commands if command[4].endswith("micropython_serial.py")]
        self.assertEqual(uploads, ["COM10", "--after-flash"])
        text = "\n".join(row["text"] for row in console)
        self.assertIn("does not match its PSRAM", text)
        self.assertIn("Upload successful!", text)

    def test_upload_adds_a_webrepl_boot_only_to_a_sketch_without_one(self):
        from main.core import webrepl
        log, stage = Mock(), self.root / "stage"
        stage.mkdir()
        main, helper, own = self.root / "main.py", self.root / "helper.py", stage / "own" / "boot.py"
        main.write_text("import helper\n", encoding="utf-8")
        helper.write_text("x = 1\n", encoding="utf-8")
        own.parent.mkdir()
        own.write_text("pass\n", encoding="utf-8")
        add = lambda files: micropython_backend._with_webrepl(files, stage, log, self.root)
        with patch.object(webrepl, "app_password", return_value="Abc123xyz"):
            files = add([helper, main])
            self.assertEqual([path.name for path in files], ["helper.py", "boot.py", "main.py"])
            boot = (stage / "boot.py").read_text(encoding="utf-8")
            self.assertIn("webrepl.start(password='Abc123xyz')", boot)
            compile(boot, "boot.py", "exec")
            # A sketch's own boot.py, or its own webrepl.start, keeps its choice.
            self.assertEqual(add([helper, own, main]), [helper, own, main])
            helper.write_text("import webrepl\nwebrepl.start(password='mine1')\n", encoding="utf-8")
            self.assertEqual(add([helper, main]), [helper, main])
            # A password in the sketch's webrepl_cfg.py travels with it to every computer.
            helper.write_text("x = 1\n", encoding="utf-8")
            config = self.root / "webrepl_cfg.py"
            config.write_text("PASS = 'shared12'\n", encoding="utf-8")
            add([config, main])
            self.assertIn("webrepl.start(password='shared12')", (stage / "boot.py").read_text(encoding="utf-8"))
            config.unlink()
        helper.write_text("x = 1\n", encoding="utf-8")
        with patch.object(webrepl, "app_password", return_value=""):  # No credential store: nothing enabled.
            self.assertEqual(add([helper, main]), [helper, main])

    def test_app_webrepl_password_is_made_once_per_computer(self):
        from main.core import credential_store, webrepl
        saved = {}
        store = Mock(status=(True, ""), get=lambda name: saved.get(name),
                     set=lambda name, value: saved.__setitem__(name, value))
        with patch.object(credential_store, "CredentialStore", return_value=store):
            first = webrepl.app_password()
            self.assertRegex(first, r"^[A-Za-z0-9]{9}$")
            self.assertEqual(webrepl.app_password(), first)
            store.status = (False, "no vault")
            self.assertEqual(webrepl.app_password(), "")

    def test_hard_reset_reinstalls_micropython_after_erasing_flash(self):
        backend = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        backend.project_language = "micropython"
        backend.current_board, backend.current_port = "ESP32-S3", "COM99"
        backend.active_operation = None
        with patch.object(micropython_backend, "start") as start:
            backend.hard_reset()
        start.assert_called_once_with(backend, "flash", erase=True)

    def test_firmware_flash_ignores_the_arduino_upload_speed(self):
        # MicroPython has no Upload speed control; firmware always flashes at 460800.
        with patch.object(micropython_backend, "idf_firmware", side_effect=RuntimeError("fixture stops the build")):
            api, _console = self.micro_console_operation("flash", Mock(return_value=0))
        rows = dict(api._print_info_box.call_args_list[0].args[1])
        self.assertTrue(rows["Upload Speed"].startswith("460800 baud"), rows["Upload Speed"])

    def test_flash_recipe_uses_every_idf_image_and_retains_native_usb_reset(self):
        images = {
            "0x1000": "bootloader/bootloader.bin", "0x8000": "partition_table/partition-table.bin",
            "0x10000": "micropython.bin", "0xe000": "ota_data_initial.bin",
        }
        recipe = {
            "write_flash_args": ["--flash_mode", "dio"],
            "extra_esptool_args": {"before": "default_reset", "after": "hard_reset", "chip": "esp32", "stub": True},
            "flash_files": images,
        }
        (self.root / "flasher_args.json").write_text(json.dumps(recipe))
        for name in images.values():
            image = self.root / name
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_bytes(b"firmware fixture")

        native, arguments = micropython_backend._flash_recipe(self.root, "esp32", external_bridge=False)
        bridge, _ = micropython_backend._flash_recipe(self.root, "esp32", external_bridge=True)
        self.assertIn("hard_reset", native)
        self.assertIn("no_reset", bridge)
        for offset, name in images.items():
            self.assertEqual(arguments[arguments.index(offset) + 1], str(self.root / name))
        # esptool writes them in address order, the order the Console numbers them.
        self.assertEqual([item for item in arguments if item.startswith("0x")], ["0x1000", "0x8000", "0xe000", "0x10000"])
        with self.assertRaisesRegex(ValueError, "different chip"):
            micropython_backend._flash_recipe(self.root, "esp32s3", external_bridge=False)
        (self.root / images["0x8000"]).unlink()
        with self.assertRaisesRegex(ValueError, "missing flash image"):
            micropython_backend._flash_recipe(self.root, "esp32", external_bridge=False)


class _FakeWebRepl:
    """A board's WebREPL: its page for a plain request, the login, then an echo of what it is sent."""

    def __init__(self, password="mcu1234"):
        import socket
        self.password = password
        self.reply = lambda payload: b"echo:" + payload
        self.busy = False  # Another WebREPL session holds the board: it closes after the handshake.
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(4)
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def close(self):
        import socket

        try:
            # Closing a socket alone can leave an in-flight accept alive on Linux.
            self.listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # Windows closes its pending accept with the socket.
        self.listener.close()
        self.thread.join(timeout=2)

    @staticmethod
    def _send(sock, data):
        sock.sendall(bytes([0x81, len(data)]) + data)

    @staticmethod
    def _frames(sock):
        buffer = b""
        while True:
            while len(buffer) < 6 or len(buffer) < 6 + (buffer[1] & 0x7F):
                chunk = sock.recv(4096)
                if not chunk:
                    return
                buffer += chunk
            size, mask = buffer[1] & 0x7F, buffer[2:6]
            yield bytes(byte ^ mask[index % 4] for index, byte in enumerate(buffer[6:6 + size]))
            buffer = buffer[6 + size:]

    def _serve(self):
        import base64
        while True:
            try:
                sock, _ = self.listener.accept()
            except OSError:
                return
            request = b""
            while b"\r\n\r\n" not in request:
                chunk = sock.recv(1024)
                if not chunk:
                    break
                request += chunk
            if b"\r\n\r\n" not in request:
                sock.close()
                continue
            if b"Sec-WebSocket-Key: " not in request:
                sock.sendall(b'HTTP/1.0 200 OK\r\n\r\n<script src="webrepl_content.js"></script>\r\n')
                sock.close()
                continue
            key = request.split(b"Sec-WebSocket-Key: ")[1].split(b"\r\n")[0]
            accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
            sock.sendall(b"HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            if self.busy:
                sock.close()
                continue
            self._send(sock, b"Password: ")
            frames = self._frames(sock)
            if next(frames, b"").rstrip(b"\r") != self.password.encode():
                self._send(sock, b"\r\nAccess denied\r\n")
                sock.close()
                continue
            self._send(sock, b"\r\nWebREPL connected\r\n>>> ")
            for payload in frames:
                if payload == b"bye":
                    sock.sendall(bytes([0x88, 0]))
                    break
                self._send(sock, self.reply(payload))
            sock.close()


class WebReplChecks(unittest.TestCase):
    """MicroPython boards on Wi-Fi: WebREPL's login, its discovery and the upload's passwords."""

    def setUp(self):
        from main.core import webrepl
        self.webrepl = webrepl
        self.board = _FakeWebRepl()
        self.addCleanup(self.board.close)
        port = patch.object(webrepl, "PORT", self.board.port)
        port.start()
        self.addCleanup(port.stop)

    def test_a_board_is_found_logged_into_and_read_like_a_serial_port(self):
        self.assertTrue(self.webrepl.answers("127.0.0.1"), "WebREPL answers a plain request with its page")
        with self.assertRaises(self.webrepl.AccessDenied):
            self.webrepl.WebReplLink("127.0.0.1", "guess")
        link = self.webrepl.WebReplLink("127.0.0.1", "mcu1234", timeout=2)
        self.addCleanup(link.close)
        self.assertEqual(link.read(4), b">>> ")
        link.write(b"\r\x03")
        self.assertEqual(link.read(7), b"echo:\r\x03")
        link.write(b"bye")
        with self.assertRaises(ConnectionError):
            link.read(5)  # The board ended its session (a soft reboot does).
        self.assertTrue(link.ended)
        self.assertEqual(link.inWaiting(), 0, "mpremote's call reads an ended session as empty")
        with self.assertRaises(ConnectionError):
            link.in_waiting  # Serial Monitor's reader reconnects instead.
        self.board.close()
        self.assertFalse(self.webrepl.answers("127.0.0.1", timeout=0.5))

    def test_a_board_in_another_session_is_named_busy_not_refused(self):
        self.board.busy = True
        with self.assertRaisesRegex(self.webrepl.SessionBusy, "already in another WebREPL session"):
            self.webrepl.WebReplLink("127.0.0.1", "mcu1234", timeout=2)
        self.assertFalse(issubclass(self.webrepl.SessionBusy, self.webrepl.AccessDenied),
                         "A busy board never counts as a wrong password")

    def test_upload_waits_for_the_boards_raw_paste_reply(self):
        import io
        import time
        from contextlib import closing, redirect_stdout

        try:
            from src.modules.micropython_serial import WebReplTransport
        except ModuleNotFoundError as error:
            if error.name == "mpremote":
                self.skipTest("mpremote is installed with the MicroPython sketch tools")
            raise

        def reply(payload):
            if payload == b"\r\x03":
                return b""
            if payload == b"\r\x01":
                return b"\r\nraw REPL; CTRL-B to exit\r\n>"
            if payload == b"\x05A\x01":
                time.sleep(1.2)
                return b"R\x01\x80\x00\x01"
            if payload == b"\x04":
                return b"\x04123\r\n\x04\x04>"
            self.assertEqual(payload, b"print(123)")
            return b""

        self.board.reply = reply
        output = io.StringIO()
        with closing(WebReplTransport("127.0.0.1", "mcu1234")) as transport, redirect_stdout(output):
            transport.enter_raw_repl(soft_reset=False)
            self.assertEqual(transport.exec("print(123)"), b"123\r\n")
        self.assertEqual(output.getvalue(), "")

    def test_upload_skips_what_the_board_prints_before_its_replies(self):
        import io
        from contextlib import closing, redirect_stdout

        try:
            from src.modules.micropython_serial import WebReplTransport
        except ModuleNotFoundError as error:
            if error.name == "mpremote":
                self.skipTest("mpremote is installed with the MicroPython sketch tools")
            raise

        def reply(payload):
            # A WebREPL session that just ended prints dupterm's notice, and a running
            # sketch prints its own lines, ahead of the board's protocol replies.
            if payload == b"\r\x03":
                return b"tick 1\r\n"
            if payload == b"\r\x01":
                return b"tick 2\r\n\r\nraw REPL; CTRL-B to exit\r\n>"
            if payload == b"\x05A\x01":
                return b"dupterm: EOF received, deactivating\r\nR\x01\x80\x00\x01"
            if payload == b"\x04":
                return b"\x04OK\r\n\x04\x04>"
            return b""

        self.board.reply = reply
        output = io.StringIO()
        with closing(WebReplTransport("127.0.0.1", "mcu1234")) as transport, redirect_stdout(output):
            transport.enter_raw_repl(soft_reset=False)
            self.assertEqual(transport.exec("print('OK')"), b"OK\r\n")
        self.assertNotIn("dupterm", output.getvalue())

    def test_the_sketch_names_its_password_and_serial_output_names_its_address(self):
        folder = Path(tempfile.mkdtemp(dir=ROOT / "temp/audit"))
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / "boot.py").write_text('import webrepl\nwebrepl.start(password="garden42")\n', encoding="utf-8")
        self.assertEqual(self.webrepl.sketch_password(folder), "garden42")
        (folder / "boot.py").write_text("import webrepl\nwebrepl.start()\n", encoding="utf-8")
        (folder / "webrepl_cfg.py").write_text("PASS = 'shed9'\n", encoding="utf-8")
        self.assertEqual(self.webrepl.sketch_password(folder), "shed9")

        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api.project_language, api._webrepl_hosts, api._network_scan = "micropython", set(), threading.Event()
        api._note_board_addresses("WebREPL server started on http://192.168.18.64:8266/\r\nGateway 127.0.0.1 v1.29.0.1")
        self.assertEqual(api._webrepl_hosts, {"192.168.18.64"})
        self.assertTrue(api._network_scan.is_set(), "The next network look asks it at once")
        with patch.object(self.webrepl, "answers", side_effect=lambda host: host == "192.168.18.64"), \
                patch("main.core.config.get_webrepl_hosts", return_value=["10.0.0.9"]), \
                patch("main.core.config.remember_webrepl_host") as remember:
            boards = api._webrepl_boards()
        self.assertEqual([board["device"] for board in boards], ["192.168.18.64"])
        remember.assert_called_once_with("192.168.18.64")
        from main.core.ota import port_entry
        with patch("main.core.config.get_remembered_board_for_port", return_value=""):
            entry = port_entry(boards[0], 1.0)
        self.assertEqual(entry["description"], "MicroPython board (Wi-Fi WebREPL)")
        with patch.object(self.webrepl, "answers", return_value=False), \
                patch.object(self.webrepl, "find_on_lan", return_value=["192.168.18.77"]) as sweep, \
                patch("main.core.config.get_webrepl_hosts", return_value=[]), \
                patch("main.core.config.remember_webrepl_host") as remember:
            self.assertEqual(api._webrepl_boards(), [], "Only thorough looks sweep the network")
            sweep.assert_not_called()
            boards = api._webrepl_boards(lan=True)
        self.assertEqual([board["device"] for board in boards], ["192.168.18.77"],
                         "A board that printed nothing here (uploaded from the other app) is found on the network")
        remember.assert_called_once_with("192.168.18.77")
        api.project_language = "arduino"
        api._note_board_addresses("IP 192.168.18.70")
        self.assertEqual(api._webrepl_boards(lan=True), [], "Arduino sketches keep ArduinoOTA's ports only")

    def test_the_network_sweep_asks_private_neighbours_only(self):
        asked = []

        def listens(host, _timeout):
            asked.append(host)
            return host in ("192.168.18.64", "192.168.18.80")

        with patch.object(self.webrepl, "_listens", side_effect=listens), \
                patch.object(self.webrepl, "answers", side_effect=lambda host: host == "192.168.18.64"):
            found = self.webrepl.find_on_lan(interfaces=["192.168.18.194", "8.8.8.8", "127.0.0.1", "169.254.3.4"])
        self.assertEqual(found, ["192.168.18.64"], "A port 8266 that is not WebREPL is not a board")
        self.assertEqual(len(asked), 253, "Every neighbour on the /24 but this computer")
        self.assertNotIn("192.168.18.194", asked)
        self.assertTrue(all(host.startswith("192.168.18.") for host in asked), "Public and link-local networks are left alone")

    def test_wifi_upload_tries_saved_sketch_and_app_passwords_then_asks(self):
        attempts, asked = [], []

        def run_tool(_command, *, environment, **_options):
            attempts.append(environment["MCU_WEBREPL_PASSWORD"])
            if environment["MCU_WEBREPL_PASSWORD"] != "right":
                error = RuntimeError("The board refused the WebREPL password.")
                error.returncode = micropython_backend._DENIED
                raise error

        api = Mock(_stop_requested=False)
        api.emit.side_effect = lambda event, payload: (asked.append(payload), payload["callback"]("right"))
        log = Mock()
        with patch.object(micropython_backend, "run_tool", side_effect=run_tool), \
                patch("main.core.webrepl.saved_password", return_value="old"), \
                patch("main.core.webrepl.sketch_password", return_value="sketch"), \
                patch("main.core.webrepl.app_password", return_value="app"), \
                patch("main.core.webrepl.keep_password") as keep:
            micropython_backend._webrepl_upload(api, ["python", "upload"], Path("."), log, Path("."), "192.168.18.64")
        self.assertEqual(attempts, ["old", "sketch", "app", "right"])
        self.assertEqual([(payload["address"], payload["failed"], payload["webrepl"]) for payload in asked],
                         [("192.168.18.64", True, True)])
        keep.assert_called_once_with("192.168.18.64", "right")
        api.emit.side_effect = lambda event, payload: payload["callback"](None)
        with patch.object(micropython_backend, "run_tool", side_effect=run_tool), \
                patch("main.core.webrepl.saved_password", return_value=None), \
                patch("main.core.webrepl.sketch_password", return_value=""), \
                patch("main.core.webrepl.app_password", return_value=""), \
                self.assertRaises(InterruptedError):
            micropython_backend._webrepl_upload(api, ["python", "upload"], Path("."), log, Path("."), "192.168.18.64")


class MovedPythonEnvironmentChecks(unittest.TestCase):
    """An ESP-IDF Python environment whose base Python folder moved heals instead of failing setup."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "v5.5.2"
        self.environment = self.root / "python"
        self.python = tools.venv_python(self.environment)
        for python in (self.environment / "Scripts/python.exe", self.environment / "bin/python"):
            python.parent.mkdir(parents=True)
            python.touch()
        self.base_folder = Path(self.temp.name) / "Documents/MCU_Flasher/src/_python"
        (self.base_folder / "Lib").mkdir(parents=True)
        (self.base_folder / "Lib/os.pyc").touch()
        self.base = self.base_folder / "python.exe"
        self.base.touch()
        self.gone = Path(self.temp.name) / "Program Files/MCU_Flasher/src/_python"

    def write_config(self, home, version="3.14.0.final.0"):
        (self.environment / "pyvenv.cfg").write_text(
            f"home = {home}\nimplementation = CPython\nversion_info = {version}\n"
            f"include-system-site-packages = false\nexecutable = {home}\\python.exe\n", encoding="utf-8")

    def test_environment_with_missing_base_folder_is_not_ready(self):
        self.write_config(self.gone)
        self.assertTrue(tools._venv_home_lost(self.environment))
        self.write_config(self.base_folder)
        self.assertFalse(tools._venv_home_lost(self.environment))
        (self.environment / "pyvenv.cfg").unlink()
        self.assertFalse(tools._venv_home_lost(self.environment))

    def test_windows_base_folder_without_standard_library_counts_as_gone(self):
        empty = Path(self.temp.name) / "empty"
        empty.mkdir()
        with patch.object(tools.sys, "platform", "win32"):
            self.assertFalse(tools._home_has_stdlib(empty))
            self.assertTrue(tools._home_has_stdlib(self.base_folder))

    def test_moved_environment_is_pointed_at_current_python_and_keeps_packages(self):
        self.write_config(self.gone)
        package = self.environment / "Lib/site-packages/esptool/__init__.py"
        package.parent.mkdir(parents=True)
        package.touch()
        report = Mock()
        with patch.object(tools.sys, "platform", "win32"), \
                patch.object(tools, "run_tool", return_value=[]) as run:
            self.assertTrue(tools._heal_idf_python(self.root, self.base, "3.14.2", {}, report, lambda: False))
        config = tools._venv_config(self.environment)
        self.assertEqual(config["home"], str(self.base_folder))
        self.assertEqual(config["executable"], str(self.base))
        self.assertEqual(config["include-system-site-packages"], "false")
        self.assertTrue(package.is_file())
        self.assertIn("pointing it at", report.call_args_list[0].args[0])
        self.assertEqual(run.call_args.args[0][1:4], ["-I", "-B", "-c"])
        self.assertEqual(list(self.environment.glob(".pyvenv-*")), [])

    def test_environment_from_another_python_release_is_created_again(self):
        self.write_config(self.gone, version="3.12.4.final.0")
        report = Mock()
        with patch.object(tools.sys, "platform", "win32"), patch.object(tools, "run_tool", return_value=[]):
            self.assertFalse(tools._heal_idf_python(self.root, self.base, "3.14.2", {}, report, lambda: False))
        self.assertEqual(tools._venv_config(self.environment)["home"], str(self.gone))

    def test_environment_that_still_fails_after_healing_is_created_again(self):
        self.write_config(self.gone)
        with patch.object(tools.sys, "platform", "win32"), \
                patch.object(tools, "run_tool", return_value=["Fatal Python error"]):
            self.assertFalse(tools._heal_idf_python(self.root, self.base, "3.14.2", {}, Mock(), lambda: False))

    def test_working_environment_is_left_alone(self):
        self.write_config(self.base_folder)
        before = (self.environment / "pyvenv.cfg").read_text(encoding="utf-8")
        with patch.object(tools, "run_tool", return_value=[]):
            self.assertTrue(tools._heal_idf_python(self.root, self.base, "3.14.2", {}, Mock(), lambda: False))
        self.assertEqual((self.environment / "pyvenv.cfg").read_text(encoding="utf-8"), before)

    def test_python_that_cannot_start_is_reported_as_not_starting(self):
        with patch.object(tools, "run_tool", side_effect=OSError("No module named 'encodings'")):
            self.assertFalse(tools._python_starts(self.python, cwd=self.root, environment={}, cancelled=None))
        self.assertFalse(tools._python_starts(self.root / "missing.exe", cwd=self.root, environment={},
                                              cancelled=None))

    def test_missing_store_folders_are_created(self):
        tools._ensure_store_folders(self.root)
        for name in ("dist", "tmp", "builds", "wheels"):
            self.assertTrue((self.root / name).is_dir(), name)
        (self.root / "tmp").rmdir()
        (self.root / "tmp").write_text("", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "is a file"):
            tools._ensure_store_folders(self.root)


if __name__ == "__main__":
    unittest.main(verbosity=2)
