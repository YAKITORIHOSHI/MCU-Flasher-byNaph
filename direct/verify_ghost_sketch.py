#!/usr/bin/env python3
"""Ghost Sketch lifecycle checks using owned source trees and mocked persistence."""
from __future__ import annotations

import importlib
import errno
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from contextlib import ExitStack
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.dont_write_bytecode = True


class GhostSketchChecks(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("main.core.ghost_sketch"),
                             "Ghost Sketch lifecycle has not been implemented")
        self.ghost = importlib.import_module("main.core.ghost_sketch")
        (ROOT / "temp/audit").mkdir(parents=True, exist_ok=True)
        self.sandbox = tempfile.TemporaryDirectory(prefix="ghost-sketch-", dir=ROOT / "temp/audit")
        self.addCleanup(self.sandbox.cleanup)
        self.root = Path(self.sandbox.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(self.ghost, "_ghost_store_root", return_value=self.root / "owned"))

    def create(self):
        return self.ghost.create_ghost_project_path()

    def test_new_ghosts_are_independent_and_recognizable_across_store_instances(self):
        first, second = self.create(), self.create()
        self.assertNotEqual(first, second)
        self.assertEqual(sorted(p.name for p in first.iterdir()), ["GhostSketch.ino"])
        self.assertIn("void setup()", (first / "GhostSketch.ino").read_text())
        self.assertTrue(self.ghost.is_ghost_project(first))
        self.assertFalse(self.ghost.is_ghost_project(self.root))
        (first / "GhostSketch.ino").write_text("unsaved first ghost")
        self.assertIn("void setup()", (second / "GhostSketch.ino").read_text())

    def test_permanent_save_copies_only_exact_root_sources_and_retains_original(self):
        source = self.create()
        expected = {"GhostSketch.ino": b"// main\r\n", "notes.txt": b"\xef\xbb\xbfnotes\r\n",
                    "a.cpp": b"// cpp\n", "b.c": b"// c\n", "c.h": b"#pragma once\n",
                    "d.hpp": b"// compatible header\n"}
        for name, content in expected.items():
            (source / name).write_bytes(content)
        (source / "gui_config.json").write_text("private settings")
        (source / "picture.bin").write_bytes(b"unrecognized asset")
        cache = source / ".mcu_flasher_build_cache"
        cache.mkdir()
        (cache / "journal.txt").write_text("private recovery")
        nested = source / "nested"
        nested.mkdir()
        (nested / "hidden.cpp").write_text("nested source")
        target = self.root / "Saved sketch"
        saved = self.ghost.promote_ghost_project(source, target)
        self.assertEqual(saved, target)
        self.assertEqual({p.name: p.read_bytes() for p in saved.iterdir()}, expected)
        self.assertTrue(self.ghost.is_ghost_project(source))
        self.assertFalse(self.ghost.is_ghost_project(saved))
        self.assertEqual((source / "notes.txt").read_bytes(), expected["notes.txt"])
        self.assertEqual((cache / "journal.txt").read_text(), "private recovery")

    def test_existing_empty_destination_is_supported_but_occupied_is_preserved(self):
        source = self.create()
        target = self.root / "empty"
        target.mkdir()
        self.assertEqual(self.ghost.promote_ghost_project(source, target), target)
        with self.assertRaises((FileExistsError, ValueError)):
            self.ghost.promote_ghost_project(source, target)
        self.assertIn("void setup()", (target / "GhostSketch.ino").read_text())

    @unittest.skipIf(os.name == 'nt', 'POSIX network-directory replacement fallback')
    def test_share_can_refuse_rename_over_the_same_empty_save_destination(self):
        source = self.create()
        target = self.root / 'Empty network folder'
        target.mkdir()
        rename, calls = os.rename, []
        def publish(stage, destination):
            calls.append(destination)
            if len(calls) == 1:
                self.assertTrue(target.is_dir())
                raise OSError(errno.ENOTEMPTY, 'fixture SMB refuses directory replacement')
            self.assertFalse(target.exists())
            return rename(stage, destination)
        with patch.object(self.ghost.os, 'rename', side_effect=publish):
            self.assertEqual(self.ghost.promote_ghost_project(source, target), target)
        self.assertEqual(len(calls), 2)
        self.assertEqual((target / 'GhostSketch.ino').read_bytes(), (source / 'GhostSketch.ino').read_bytes())

    @unittest.skipIf(os.name == 'nt', 'POSIX network-directory replacement fallback')
    def test_share_fallback_preserves_new_contents_and_replaced_destination_owners(self):
        source = self.create()
        for replaced in (False, True):
            with self.subTest(replaced=replaced):
                target = self.root / ('Replaced folder' if replaced else 'Newly occupied folder')
                target.mkdir()
                other = self.root / 'Other owner'
                if replaced:
                    other.mkdir()
                rename = os.rename
                def changed_destination(stage, destination):
                    if replaced:
                        target.rmdir()
                        rename(other, target)
                    (target / 'User file.txt').write_bytes(b'keep this external content')
                    raise OSError(errno.ENOTEMPTY, 'fixture destination changed during save')
                with patch.object(self.ghost.os, 'rename', side_effect=changed_destination):
                    with self.assertRaises(OSError):
                        self.ghost.promote_ghost_project(source, target)
                self.assertEqual((target / 'User file.txt').read_bytes(), b'keep this external content')
                self.assertTrue(self.ghost.is_ghost_project(source))
                self.assertEqual(list(self.root.glob('.mcu-ghost-save-*')), [])

    def test_source_changes_during_staging_refuse_publication(self):
        source = self.create()
        target = self.root / "save"
        copyfile = shutil.copyfile
        def changed_copy(src, dst, *args, **kwargs):
            result = copyfile(src, dst, *args, **kwargs)
            Path(src).write_text("newer external source bytes")
            return result
        with patch.object(self.ghost.shutil, "copyfile", side_effect=changed_copy):
            with self.assertRaises((OSError, ValueError)):
                self.ghost.promote_ghost_project(source, target)
        self.assertFalse(target.exists())
        self.assertEqual((source / "GhostSketch.ino").read_text(), "newer external source bytes")

    def test_symlink_source_and_nested_save_target_are_refused(self):
        source = self.create()
        try:
            (source / "linked.h").symlink_to(source / "GhostSketch.ino")
        except OSError:
            self.skipTest("Host cannot create fixture symlinks")
        with self.assertRaises((OSError, ValueError)):
            self.ghost.promote_ghost_project(source, self.root / "linked-save")
        (source / "linked.h").unlink()
        with self.assertRaises((OSError, ValueError)):
            self.ghost.promote_ghost_project(source, source / "nested-save")

    def backend(self):
        from main import web_bridge
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        self.assertTrue(callable(getattr(api, "save_ghost_project", None)), "Backend promotion is missing")
        api._lock = threading.Lock()
        api.sketch_dir_path = None
        api.active_file_path = ""
        api.modified_files = {}
        api.is_busy = False
        api.active_operation = api._current_op_phase = None
        api._operation_worker = None
        api._cloud_project_operation = False
        api.current_board, api.current_port, api.current_baud = "User target", "User port", 57600
        api.ai_watcher = api.ai_review_manager = None
        api._cloud_project_link = None
        self.events = []
        api.emit = lambda name, data: self.events.append((name, data))
        for name in ("refresh_cloud_project_link", "_restore_project_compile_state", "_load_compat_cache",
                     "_sync_project_hardware_state", "update_skip_compile_availability"):
            setattr(api, name, lambda *args, **kwargs: None)
        api._detect_sketch_baud_rate = lambda: None
        self.recents, self.settings = [], []
        self.stack.enter_context(patch.object(web_bridge, "find_project_window", return_value=None))
        self.stack.enter_context(patch.object(web_bridge, "set_active_sketch_dir", return_value=True))
        self.stack.enter_context(patch.object(web_bridge, "add_recent_project", side_effect=self.recents.append))
        self.stack.enter_context(patch.object(web_bridge, "load_gui_config", return_value={}))
        self.stack.enter_context(patch.object(web_bridge, "save_gui_config", side_effect=lambda cfg: self.settings.append(dict(cfg)) or True))
        self.stack.enter_context(patch.object(web_bridge, "hide_internal_project_metadata"))
        return api

    def test_backend_creation_skips_temporary_history_and_normal_save_needs_no_picker(self):
        api = self.backend()
        result = api.create_ghost_project()
        self.assertTrue(result["success"], result)
        self.assertTrue(api.is_ghost_sketch)
        self.assertEqual(self.recents, [])
        # A new sketch starts with no board (RELEASE_NOTES): only that is saved, never the temporary folder.
        self.assertEqual(self.settings, [{"selected_board": ""}])
        self.assertEqual(api.current_board, "")
        path = api.active_file_path
        api.mark_modified(path)
        self.assertTrue(api.save_file(path, "void setup() {}\nvoid loop() {}\n")["success"])
        self.assertFalse(api.modified_files[path])
        self.assertTrue(api.is_ghost_sketch, "Compile flush must not permanently save Ghost")
        self.assertEqual(Path(path).read_text(), "void setup() {}\nvoid loop() {}\n")

    def test_backend_promotion_maps_active_files_and_preserves_hardware(self):
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        # The hardware chosen while the Ghost Sketch was open stays through its promotion.
        api.current_board, api.current_port, api.current_baud = "User target", "User port", 57600
        old_path = api.active_file_path
        api.modified_files[old_path] = False
        self.events.clear()
        target = self.root / "permanent"
        result = api.save_ghost_project(str(target))
        self.assertTrue(result["success"], result)
        new_path = str(target / "GhostSketch.ino")
        self.assertEqual(api.active_file_path, new_path)
        self.assertEqual(api.modified_files, {new_path: False})
        self.assertFalse(api.is_ghost_sketch)
        self.assertEqual(result["path_mapping"], {old_path: new_path})
        self.assertEqual((api.current_board, api.current_port, api.current_baud), ("User target", "User port", 57600))
        updates = [data for name, data in self.events if name == "project:updated"]
        self.assertEqual(len(updates), 1)
        self.assertTrue(updates[0]["preserve_buffers"])
        self.assertEqual(updates[0]["operation"], "ghost_saved")

    def test_saving_by_name_creates_the_folder_like_the_arduino_ide(self):
        # Default name, no folder prompt; the main .ino takes the folder's name.
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        ghost = api.sketch_dir_path
        (ghost / "helper.h").write_text("#pragma once\n", encoding="utf-8")
        old_main = api.active_file_path
        api.modified_files = {old_main: False, str(ghost / "helper.h"): False}
        parent = self.root / "Sketchbook"
        parent.mkdir()
        result = api.save_ghost_project(str(parent), sketch_name=self.ghost.DEFAULT_SKETCH_NAME)
        self.assertTrue(result["success"], result)
        target = parent / "MySketch"
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["MySketch.ino", "helper.h"])
        self.assertIn("void setup()", (target / "MySketch.ino").read_text(encoding="utf-8"))
        self.assertEqual(result["path_mapping"], {old_main: str(target / "MySketch.ino"),
                                                  str(ghost / "helper.h"): str(target / "helper.h")})
        self.assertEqual(api.active_file_path, str(target / "MySketch.ino"))
        self.assertTrue((ghost / "GhostSketch.ino").is_file(), "the temporary original is untouched")

    def test_taken_names_are_numbered_without_asking(self):
        parent = self.root / "Sketchbook"
        parent.mkdir()
        (parent / "MySketch").mkdir()
        (parent / "MySketch (1)").write_text("a file, not a folder", encoding="utf-8")
        source = self.create()
        target, renames = self.ghost.plan_ghost_save(source, parent)
        self.assertEqual(target, parent / "MySketch (2)")
        self.assertEqual(renames, {"GhostSketch.ino": "MySketch (2).ino"})
        saved = self.ghost.promote_ghost_project(source, target, renames=renames)
        self.assertEqual(sorted(p.name for p in saved.iterdir()), ["MySketch (2).ino"])
        self.assertEqual(sorted(p.name for p in parent.iterdir()), ["MySketch", "MySketch (1)", "MySketch (2)"])
        # A user-chosen name; a candidate whose .ino would collide with another source is skipped.
        (source / "Robot.ino").write_text("// a second tab\n", encoding="utf-8")
        target, renames = self.ghost.plan_ghost_save(source, parent, "Robot")
        self.assertEqual(target, parent / "Robot (1)")
        self.assertEqual(renames, {"GhostSketch.ino": "Robot (1).ino"})

    def test_the_main_sketch_is_the_ino_that_defines_setup_and_loop(self):
        from main.core.sketch_project import arduino_main_file as pick
        self.assertEqual(pick({"a.ino": b"void helper() {}", "b.ino": b"void setup() {}\nvoid loop() {}"}), "b.ino")
        self.assertIsNone(pick({"a.ino": b"void loop() {}", "b.ino": b"void setup() {}\nvoid loop() {}"}))
        self.assertIsNone(pick({"only.ino": b"// empty"}))
        self.assertIsNone(pick({"notes.txt": b""}))
        for bad in ("", "a/b", "x:y", " lead", "trail.", "con", "COM1.txt", "x" * 121):
            self.assertTrue(self.ghost.sketch_name_problem(bad), bad)
        for good in ("MySketch", "My Robot 2", "MySketch (3)", "über-sketch"):
            self.assertEqual(self.ghost.sketch_name_problem(good), "", good)
        with self.assertRaises(ValueError):
            self.ghost.plan_ghost_save(self.create(), self.root / "missing-folder")

    def test_busy_dirty_cancel_and_registration_failure_preserve_ghost(self):
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        original = api.sketch_dir_path
        for busy, operation, phase, cloud, dirty, destination in (
                (True, None, None, False, False, "busy"),
                (False, "upload", None, False, False, "upload"),
                (False, None, "flash", False, False, "phase"),
                (False, None, None, True, False, "cloud"),
                (False, None, None, False, True, "dirty"),
                (False, None, None, False, False, "")):
            api.is_busy, api.active_operation, api._current_op_phase = busy, operation, phase
            api._cloud_project_operation = cloud
            api.modified_files = {api.active_file_path: dirty}
            path = str(self.root / destination) if destination else ""
            self.assertFalse(api.save_ghost_project(path)["success"])
            self.assertEqual(api.sketch_dir_path, original)
        api.modified_files = {}
        from main import web_bridge
        with patch.object(web_bridge, "set_active_sketch_dir", return_value=False):
            failed = api.save_ghost_project(str(self.root / "registration-refused"))
        self.assertFalse(failed["success"])
        self.assertEqual(api.sketch_dir_path, original)
        self.assertTrue(api.is_ghost_sketch)
        self.assertIn("void setup()", Path(api.active_file_path).read_text())

    def test_post_publication_service_failures_still_return_the_model_mapping(self):
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        original = api.active_file_path
        def unavailable(*args, **kwargs):
            raise OSError("Fixture service unavailable")
        api.ai_watcher = SimpleNamespace(bind_project=unavailable)
        from main import web_bridge
        with patch.object(web_bridge, "save_gui_config", side_effect=unavailable):
            result = api.save_ghost_project(str(self.root / "saved-with-warning"))
        self.assertTrue(result["success"], result)
        self.assertEqual(result["project"]["path_mapping"][original], api.active_file_path)
        self.assertFalse(api.is_ghost_sketch)
        self.assertIn("warning", result)

    def test_promotion_reserves_backend_actions_until_copy_finishes(self):
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        copyfile = shutil.copyfile
        def while_saving(src, dst, *args, **kwargs):
            self.assertTrue(api.is_busy)
            self.assertFalse(api.save_file(api.active_file_path, "late edit")["success"])
            self.assertFalse(api.create_ghost_project()["success"])
            self.assertFalse(api.discard_ghost_project()["success"])
            return copyfile(src, dst, *args, **kwargs)
        with patch.object(self.ghost.shutil, "copyfile", side_effect=while_saving):
            self.assertTrue(api.save_ghost_project(str(self.root / "reserved"))["success"])
        self.assertFalse(api.is_busy)

    def test_discard_only_releases_the_exact_owned_temporary_session(self):
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        original = api.sketch_dir_path
        other = self.create()
        result = api.save_ghost_project(str(self.root / "kept-permanent"))
        self.assertTrue(result["success"])
        permanent = api.sketch_dir_path
        self.assertFalse(api.discard_ghost_project(str(permanent))["success"])
        self.assertTrue(permanent.is_dir())
        self.assertTrue(api.discard_ghost_project(str(original))["success"])
        self.assertFalse(original.exists())
        self.assertTrue(other.is_dir())
        self.assertTrue(permanent.is_dir())
        self.assertEqual(api.sketch_dir_path, permanent)

    def test_repeated_ghost_state_reads_never_probe_storage(self):
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        from main import web_bridge
        with patch.object(web_bridge, "is_ghost_project", side_effect=AssertionError("Unexpected storage probe")):
            for _ in range(100):
                self.assertTrue(api.is_ghost_sketch)
            api.sketch_dir_path = self.root / "ordinary-project"
            self.assertFalse(api.is_ghost_sketch)

    def test_failed_new_window_creation_releases_only_its_new_ghost(self):
        api = self.backend()
        new_path, other = self.create(), self.create()
        from main import web_bridge
        with patch.object(web_bridge, "create_ghost_project_path", return_value=new_path):
            api.open_project_window = lambda path: {"success": False, "error": "Fixture launch failure"}
            result = api.create_ghost_project(open_in_new_window=True)
        self.assertFalse(result["success"])
        self.assertFalse(new_path.exists())
        self.assertTrue(other.is_dir())

    def test_save_copies_src_and_web_bundle_files_and_moves_every_tab(self):
        # A C++ sketch keeps .h/.cpp in src/h and src/cpp and a Web Bundle in data/;
        # saving must carry them, or deleting the Ghost would lose them.
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        original = api.sketch_dir_path
        extra = {"src/h/pins.h": b"#pragma once\n", "src/cpp/pins.cpp": b"// pins\n",
                 "data/index.html": b"<p>hi</p>\n", "data/style.css": b"p{}\n", "data/app.js": b"// js\n"}
        for name, content in extra.items():
            (original / name).parent.mkdir(parents=True, exist_ok=True)
            (original / name).write_bytes(content)
        result = api.save_ghost_project(str(self.root), sketch_name="Bundle")
        self.assertTrue(result["success"], result)
        saved = self.root / "Bundle"
        for name, content in extra.items():
            self.assertEqual((saved / name).read_bytes(), content)
        self.assertTrue((saved / "Bundle.ino").is_file())
        mapping = result["path_mapping"]
        self.assertEqual(mapping[str(original / "GhostSketch.ino")], str(saved / "Bundle.ino"))
        for name in extra:
            self.assertEqual(mapping[str(original / name)], str(saved / name))
        self.assertTrue(all(not value.startswith(str(original)) for value in mapping.values()))
        self.assertTrue(api.release_saved_ghost(str(original))["success"])
        self.assertFalse(original.exists())
        self.assertFalse(original.parent.exists())
        self.assertEqual((saved / "data/index.html").read_bytes(), extra["data/index.html"])

    def test_automatic_release_deletes_ghost_even_with_ai_history(self):
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        original = api.sketch_dir_path
        history = original / ".mcu_flasher_build_cache/.mcu_ai_edits/session1/edit1.txt"
        history.parent.mkdir(parents=True)
        history.write_bytes(b"exact fixture recovery history\r\n")
        self.assertTrue(api.save_ghost_project(str(self.root / "saved-with-history"))["success"])
        release = getattr(api, "release_saved_ghost", None)
        self.assertTrue(callable(release), "Automatic release is missing")
        result = release(str(original))
        self.assertTrue(result["success"], result)
        self.assertFalse(result.get("retained"))
        # The owner wants the Ghost gone once saved; the saved copy stays whole.
        self.assertFalse(original.exists())
        self.assertTrue(api.sketch_dir_path.is_dir())
        self.assertFalse((api.sketch_dir_path / ".mcu_flasher_build_cache").exists())

    def test_automatic_release_removes_ghost_without_ai_history(self):
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        original = api.sketch_dir_path
        self.assertTrue(api.save_ghost_project(str(self.root / "saved-no-history"))["success"])
        release = getattr(api, "release_saved_ghost", None)
        self.assertTrue(callable(release), "Automatic release is missing")
        self.assertTrue(release(str(original))["success"])
        self.assertFalse(original.exists())

    def test_ai_edited_ghost_is_still_deleted_after_save(self):
        from main.core.ai_review import AIReviewManager
        api = self.backend()
        api.ai_review_manager = AIReviewManager()
        self.addCleanup(api.ai_review_manager.shutdown)
        self.assertTrue(api.create_ghost_project()["success"])
        original = api.sketch_dir_path
        self.assertFalse(self.ghost.has_ghost_recovery_history(original))
        source = Path(api.active_file_path)
        before = source.read_text(encoding="utf-8")
        after = before + "// Reviewed change\n"
        source.write_text(after, encoding="utf-8")
        self.assertTrue(api.ai_review_manager.queue_ai_edit_snapshot(source, before, after))
        self.assertTrue(self.ghost.has_ghost_recovery_history(original))
        self.assertTrue(api.save_ghost_project(str(self.root / "saved-with-review"))["success"])
        result = api.release_saved_ghost(str(original))
        self.assertTrue(result.get("success"), result)
        self.assertFalse(original.exists())

    def test_a_ghost_is_deleted_only_after_its_last_review_is_written(self):
        from main.core.ai_review import _JOURNAL
        api = self.backend()
        self.assertTrue(api.create_ghost_project()["success"])
        original = Path(api.sketch_dir_path or "")
        journal = original / ".mcu_flasher_build_cache" / ".mcu_ai_edits" / ".state" / "pending_reviews.json"

        def slow_write(path, _data):
            time.sleep(.2)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}", encoding="utf-8")

        written = _JOURNAL.submit(str(journal), slow_write, [journal], {}, lambda _error: None)
        result = api.discard_ghost_project(str(original))
        self.assertEqual(written.wait(5), "")
        self.assertTrue(result.get("success"), result)
        self.assertFalse(original.exists(), "The review's late write brought the deleted Ghost back")


if __name__ == "__main__":
    unittest.main()
