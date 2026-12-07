#!/usr/bin/env python3
"""Hardware-free board picker regressions and optional search benchmark.

Uses an isolated catalog, mocked preferences and no registry/network refresh.
Captures and benchmark reports belong in temp/. No firmware or services start.
"""
from __future__ import annotations

import argparse
import ast
import difflib
import json
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from collections import OrderedDict
from contextlib import ExitStack
from pathlib import Path
from typing import Optional
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
from PySide6.QtCore import Qt, QTimer, QCoreApplication, QEvent, QThread
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QListView, QComboBox, QLabel
from main.qt import board_dialog as module
from main.qt.signals import signals

APP = QApplication.instance() or QApplication([])
RENDER_DIR = None


def fixture(extra=0):
    def board(platform, identifier, mcu):
        return dict(platform=platform, board=identifier, mcu=mcu, framework="arduino",
                    frameworks=["arduino"], pio_resolved=True)
    boards = {
        "Arduino UNO": board("atmelavr", "uno", "atmega328p"),
        "Arduino Nano": board("atmelavr", "nanoatmega328", "atmega328p"),
        "ESP32 Dev Module": board("espressif32", "esp32dev", "esp32"),
        "ESP32S3 Dev Module": board("espressif32", "esp32-s3-devkitc-1", "esp32s3"),
        "Raspberry Pi Pico": board("raspberrypi", "pico", "rp2040"),
        "Definition pending": dict(board="pending", pio_resolved=False),
    }
    for number in range(extra):
        boards[f"Vendor {number:05d} ESP32 Development Kit"] = board("espressif32", f"vendor_{number}", "esp32")
    return boards


def wait_for(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(5)
    assert predicate(), "Timed out waiting for board search"


class BoardPickerChecks(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.boards = fixture()
        self.stack.enter_context(patch.object(module, "SUPPORTED_BOARDS", self.boards))
        self.stack.enter_context(patch.object(module, "load_recent_boards", return_value=["arduino uno", "Removed board"]))
        self.stack.enter_context(patch.object(module, "get_theme_mode", return_value="default"))
        self.recent = self.stack.enter_context(patch.object(module, "add_recent_board"))
        self.parent = QWidget()
        self.parent._backend = Mock(is_busy=False, active_operation=None)
        self.parent._backend._resolve_board_info = lambda name: self.boards.get(name, {})
        self.dialogs = []
        self.addCleanup(self.dispose)

    def dispose(self):
        for dialog in self.dialogs:
            dialog.close()
            if dialog._worker._thread:
                dialog._worker._thread.join(timeout=2)
            dialog.deleteLater()
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def picker(self, **kwargs):
        dialog = module.BoardSearchDialog(self.parent, **kwargs)
        self.dialogs.append(dialog)
        dialog.show()
        wait_for(lambda: not dialog._search_pending)
        return dialog

    def test_ranking_aliases_frameworks_categories_and_typo_fallback(self):
        index = module.BoardSearchIndex(self.boards, ["Arduino UNO"])
        for query, expected in (("uno", "Arduino UNO"), ("uno r3", "Arduino UNO"),
                                ("nano 328", "Arduino Nano"), ("ESP32-S3", "ESP32S3 Dev Module"),
                                ("esp32", "ESP32 Dev Module"), ("rp2040", "Raspberry Pi Pico"),
                                ("raspbery", "Raspberry Pi Pico")):
            self.assertEqual(index.search(query)[0], expected)
        self.assertEqual(index.search("esp32", "AVR"), [])
        self.assertEqual(index.search("", "RECENT"), ["Arduino UNO"])
        self.assertEqual(index.search("nothing matches 999999"), [])
        # Normal matching must not run fuzzy edit-distance comparisons.
        with patch.object(module.difflib, "SequenceMatcher", side_effect=AssertionError("Fuzzy normal search")):
            index.search("arduino")
            index.search("esp32 s3")

    def test_subset_recents_initial_selection_and_arrow_navigation(self):
        dialog = self.picker(board_list=["Arduino UNO", "Arduino Nano"], current_board="Arduino Nano")
        self.assertIsInstance(dialog.listbox, QListView)
        self.assertEqual(dialog.recent_boards, ["Arduino UNO"])
        self.assertEqual(dialog.listbox.currentIndex().data(Qt.ItemDataRole.UserRole), "Arduino Nano")
        self.assertFalse(dialog.findChildren(QComboBox), "Board picker must not contain a framework dropdown")
        self.assertFalse(any(label.text() == "Framework" for label in dialog.findChildren(QLabel)))
        dialog._select_item_by_name("Arduino UNO")
        QTest.keyClick(dialog.search_ent, Qt.Key.Key_Down)
        self.assertEqual(dialog.listbox.currentIndex().data(Qt.ItemDataRole.UserRole), "Arduino Nano")
        self.parent._backend.refresh_board_catalog.assert_not_called()

    def test_micropython_picker_lists_only_its_boards_by_firmware_id(self):
        from main.core.micropython_backend import boards
        catalog = boards()
        self.parent._backend._resolve_board_info = lambda name: catalog.get(name, {})
        selected = Mock()
        dialog = self.picker(catalog=catalog, on_select_callback=selected)
        self.assertEqual(dialog.windowTitle(), "Select MicroPython board")
        self.assertFalse(dialog.btn_refresh.isVisible() or dialog.chips_frame.isVisible())
        self.assertEqual(dialog.recent_boards, [])
        self.assertEqual(sorted(dialog._search_index.boards), sorted(catalog))
        dialog.search_ent.setText("ESP32_GENERIC_C3")
        QTest.keyClick(dialog.search_ent, Qt.Key.Key_Return)
        wait_for(lambda: dialog._closed)
        selected.assert_called_once_with("ESP32-C3")
        self.parent._backend.refresh_board_catalog.assert_not_called()

    def test_enter_during_search_selects_new_query_once(self):
        selected = Mock()
        dialog = self.picker(on_select_callback=selected)
        dialog.search_ent.setText("pico")
        self.assertFalse(dialog.btn_select.isEnabled())
        QTest.keyClick(dialog.search_ent, Qt.Key.Key_Return)
        wait_for(lambda: dialog._closed)
        selected.assert_called_once_with("Raspberry Pi Pico")
        dialog._confirm_selection()
        selected.assert_called_once()
        self.parent._backend.set_board_framework.assert_called_once_with("Raspberry Pi Pico", "arduino")

    def test_prepared_unavailable_framework_falls_back_to_arduino(self):
        reason = "Installed Zephyr has no board definition for the exact E77 target."
        self.boards["E77 fixture"] = dict(platform="ststm32", board="ebyte_e77_dev", framework="zephyr",
                                           frameworks=["arduino"], declared_frameworks=["arduino", "zephyr"],
                                           unavailable_frameworks={"zephyr": reason}, pio_resolved=True)
        selected = Mock()
        dialog = self.picker(current_board="E77 fixture", on_select_callback=selected)
        dialog._select_item_by_name("Arduino UNO")
        dialog._select_item_by_name("E77 fixture")
        dialog._confirm_selection()
        selected.assert_called_once_with("E77 fixture")
        self.parent._backend.set_board_framework.assert_called_once_with("E77 fixture", "arduino")

    def test_confirm_preserves_valid_saved_native_framework(self):
        name = "Saved native fixture"
        info = dict(platform="ststm32", board="saved_native", framework="arduino",
                    frameworks=["arduino", "cmsis"], pio_resolved=True)
        self.boards[name] = info
        self.parent._backend._resolve_board_info = lambda board: (
            dict(info, framework="cmsis") if board == name else self.boards.get(board, {}))
        selected = Mock()
        dialog = self.picker(current_board=name, on_select_callback=selected)
        self.parent._backend.set_board_framework.assert_not_called()
        dialog._confirm_selection()
        selected.assert_called_once_with(name)
        self.parent._backend.set_board_framework.assert_called_once_with(name, "cmsis")

    def test_confirm_selects_single_declared_native_framework(self):
        name = "Single native fixture"
        self.boards[name] = dict(platform="fixture", board="single_native", framework="",
                                frameworks=["fixture_sdk"], pio_resolved=True)
        selected = Mock()
        dialog = self.picker(current_board=name, on_select_callback=selected)
        self.parent._backend.set_board_framework.assert_not_called()
        dialog._confirm_selection()
        selected.assert_called_once_with(name)
        self.parent._backend.set_board_framework.assert_called_once_with(name, "fixture_sdk")

    def test_confirm_keeps_ambiguous_native_framework_unresolved(self):
        name = "Ambiguous native fixture"
        self.boards[name] = dict(platform="ststm32", board="ambiguous_native", framework="",
                                frameworks=["cmsis", "zephyr"], pio_resolved=True)
        selected = Mock()
        dialog = self.picker(current_board=name, on_select_callback=selected)
        dialog._confirm_selection()
        selected.assert_called_once_with(name)
        self.parent._backend.set_board_framework.assert_not_called()

    def test_confirm_filters_unavailable_framework_from_stale_allowed_list(self):
        name = "Stale availability fixture"
        self.boards[name] = dict(platform="ststm32", board="stale_availability", framework="zephyr",
                                frameworks=["cmsis", "zephyr"], pio_resolved=True,
                                unavailable_frameworks={"zephyr": "Exact target definition is absent."})
        selected = Mock()
        dialog = self.picker(current_board=name, on_select_callback=selected)
        dialog._confirm_selection()
        selected.assert_called_once_with(name)
        self.parent._backend.set_board_framework.assert_called_once_with(name, "cmsis")

    def test_slow_superseded_search_and_catalog_refresh_discard_stale_results(self):
        dialog = self.picker()
        entered, release = threading.Event(), threading.Event()
        original = module.BoardSearchIndex.search
        def slow_search(index, query, category="ALL"):
            if query == "hold":
                entered.set()
                release.wait(2)
            return original(index, query, category)
        with patch.object(module.BoardSearchIndex, "search", slow_search):
            dialog.search_ent.setText("hold")
            dialog._dispatch_search()
            wait_for(entered.is_set)
            dialog.search_ent.setText("uno")
            dialog._dispatch_search()
            release.set()
            wait_for(lambda: not dialog._search_pending)
        self.assertEqual(dialog.listbox.currentIndex().data(Qt.ItemDataRole.UserRole), "Arduino UNO")
        replacement = {"New UNO model": self.boards["Arduino UNO"]}
        dialog._catalog_updated({"boards": replacement})
        wait_for(lambda: not dialog._search_pending)
        self.assertEqual(dialog.all_boards, ["New UNO model"])
        self.assertEqual(dialog.listbox.currentIndex().data(Qt.ItemDataRole.UserRole), "New UNO model")

    def test_closed_dialog_stops_worker_and_ignores_late_catalog_updates(self):
        dialog = self.picker()
        dialog.close()
        dialog._worker._thread.join(timeout=1)
        self.assertFalse(dialog._worker._thread.is_alive())
        generation = dialog._generation
        signals.board_catalog_updated.emit({"boards": self.boards})
        self.assertEqual(dialog._generation, generation)

    def test_local_refresh_completion_is_queued_and_concurrent_requests_are_bounded(self):
        from main.core import board_catalog
        published = board_catalog.BoardCatalog(self.boards)
        entered, release = threading.Event(), threading.Event()
        replacement = {"Local UNO fixture": self.boards["Arduino UNO"]}
        calls, delivery_threads = [], []
        def discover(_seed, **_kwargs):
            calls.append(threading.get_ident())
            entered.set()
            release.wait(2)
            return replacement
        with patch.object(board_catalog, "SUPPORTED_BOARDS", published), \
                patch.object(board_catalog, "load_dynamic_boards", side_effect=discover):
            dialog = self.picker()
            original = dialog._catalog_updated
            def delivered(data):
                delivery_threads.append(QThread.currentThread())
                original(data)
            dialog._catalog_updated = delivered
            try:
                dialog._async_local_refresh()
                wait_for(entered.is_set)
                dialog._async_local_refresh()
                self.assertEqual(len(calls), 1)
                self.assertNotEqual(calls[0], threading.get_ident())
                self.assertEqual(delivery_threads, [])
                release.set()
                wait_for(lambda: not dialog._local_refresh_running and not dialog._search_pending)
                self.assertEqual(delivery_threads, [APP.thread()])
                self.assertEqual(dialog.all_boards, ["Local UNO fixture"])
                self.assertEqual(dict(published), replacement)
            finally:
                release.set()
                dialog._catalog_updated = original

    def test_explicit_refresh_invalidates_parsing_but_auto_refresh_reuses_warm_records(self):
        dialog = self.picker()
        backend = self.parent._backend
        backend.refresh_board_catalog.reset_mock()
        dialog._auto_refresh_boards()
        backend.refresh_board_catalog.assert_called_once_with(include_registry=True, invalidate_parsed=False)
        backend.refresh_board_catalog.reset_mock()
        dialog.btn_refresh.setEnabled(True)
        QTest.mouseClick(dialog.btn_refresh, Qt.MouseButton.LeftButton)
        backend.refresh_board_catalog.assert_called_once_with(include_registry=True, invalidate_parsed=True)
        with patch.object(dialog, "_get_backend", return_value=None), \
                patch.object(dialog, "_async_local_refresh") as local:
            dialog._auto_refresh_boards()
            local.assert_called_once_with(invalidate_parsed=False)
            local.reset_mock()
            dialog._request_catalog_refresh()
            local.assert_called_once_with(invalidate_parsed=True)

    def test_local_refresh_does_not_publish_after_newer_catalog_or_close(self):
        from main.core import board_catalog
        for close_dialog in (False, True):
            published = board_catalog.BoardCatalog(self.boards)
            entered, release, finished = threading.Event(), threading.Event(), threading.Event()
            stale = {"Stale UNO fixture": self.boards["Arduino UNO"]}
            newer = {"Newer Nano fixture": self.boards["Arduino Nano"]}
            def discover(_seed, **_kwargs):
                entered.set()
                release.wait(2)
                finished.set()
                return stale
            with patch.object(board_catalog, "SUPPORTED_BOARDS", published), \
                    patch.object(board_catalog, "load_dynamic_boards", side_effect=discover):
                dialog = self.picker()
                try:
                    dialog._async_local_refresh()
                    wait_for(entered.is_set)
                    if close_dialog:
                        dialog.close()
                    else:
                        published.replace(newer)
                        dialog._catalog_updated({"boards": newer})
                    generation = dialog._generation
                    release.set()
                    wait_for(finished.is_set)
                    if not close_dialog:
                        # Discovery's Event precedes its return and queued Qt
                        # delivery. Await the GUI completion, not a fixed delay.
                        wait_for(lambda: not dialog._local_refresh_running)
                    else:
                        QTest.qWait(50)
                    self.assertEqual(dialog._generation, generation)
                    self.assertEqual(dict(published), self.boards if close_dialog else newer)
                    if not close_dialog:
                        self.assertFalse(dialog._local_refresh_running)
                        self.assertEqual(dialog.all_boards, ["Newer Nano fixture"])
                finally:
                    release.set()

    def test_local_refresh_error_releases_request_for_retry(self):
        from main.core import board_catalog
        with patch.object(board_catalog, "load_dynamic_boards", side_effect=OSError("fixture read failed")):
            dialog = self.picker()
            dialog._async_local_refresh()
            wait_for(lambda: not dialog._local_refresh_running)
            self.assertTrue(dialog.btn_refresh.isEnabled())
            self.assertIn("fixture read failed", dialog.lbl_count.text())
            dialog._async_local_refresh()
            wait_for(lambda: not dialog._local_refresh_running)

    def test_reopening_reuses_index_without_rebuilding(self):
        first = self.picker()
        first.close()
        with patch.object(module.BoardSearchIndex, "_build_index", side_effect=AssertionError("Repeated index build")):
            second = self.picker()
        self.assertIs(second._search_index, first._search_index)

    def test_first_page_visible_before_full_index_and_progress_queue_bounded(self):
        self.boards.update(fixture(900))
        entered, release = threading.Event(), threading.Event()
        original = module.BoardSearchIndex._build_index
        def slow_index(index):
            callback = index._on_progress
            first = True
            def deliver(rows):
                nonlocal first
                result = callback(rows)
                if first:
                    first = False
                    entered.set()
                    release.wait(3)
                return result
            index._on_progress = deliver
            return original(index)
        with patch.object(module.BoardSearchIndex, "_build_index", slow_index):
            dialog = module.BoardSearchDialog(self.parent, current_board="Arduino Nano")
            self.dialogs.append(dialog)
            dialog.show()
            try:
                wait_for(entered.is_set)
                self.assertEqual(sum("name" in row for row in dialog._list_model.rows), 16)
                self.assertTrue(dialog._search_pending)
                self.assertFalse(dialog.btn_select.isEnabled())
                self.assertIsNone(dialog._worker._awaiting_progress)
                self.assertEqual(dialog.listbox.currentIndex().data(Qt.ItemDataRole.UserRole), "Arduino Nano")
                release.set()
                wait_for(lambda: not dialog._search_pending)
                self.assertEqual(sum("name" in row for row in dialog._list_model.rows), len(self.boards))
            finally:
                release.set()

    def test_partial_discovery_coalesces_and_final_aliases_are_authoritative(self):
        dialog = self.picker()
        partial = {"Native preview fixture": dict(self.boards["Arduino UNO"], board="preview_board"),
                   "Arduino Uno (preview copy)": dict(self.boards["Arduino UNO"])}
        for _ in range(20):
            dialog._catalog_updated({"batch": partial, "partial": True, "refresh_id": 7})
        generation = dialog._generation
        wait_for(lambda: "Native preview fixture" in dialog.all_boards and not dialog._search_pending)
        self.assertEqual(dialog._generation, generation + 1)
        self.assertNotIn("Arduino Uno (preview copy)", dialog.all_boards,
                         "A preview must not list a board the picker already shows")
        self.assertFalse(dialog.btn_select.isEnabled())
        dialog._catalog_updated({"boards": {"Stale fixture": {}}, "refresh_id": 6})
        self.assertNotIn("Stale fixture", dialog.all_boards)
        final = {"Final Arduino alias fixture": self.boards["Arduino UNO"]}
        dialog._catalog_updated({"boards": final, "refresh_id": 7})
        wait_for(lambda: not dialog._search_pending)
        self.assertEqual(dialog.all_boards, list(final))
        self.assertFalse(dialog._catalog_loading)
        self.assertTrue(dialog.btn_select.isEnabled())

    def test_local_partial_rows_show_before_final_and_never_publish_build_metadata(self):
        from main.core import board_catalog
        published = board_catalog.BoardCatalog(self.boards)
        entered, release = threading.Event(), threading.Event()
        replacement = {"Local incremental UNO": dict(self.boards["Arduino UNO"], board="incremental_uno")}
        def discover(_seed, *, on_batch, invalidate_parsed=False):
            self.assertFalse(invalidate_parsed)
            on_batch(replacement)
            entered.set()
            release.wait(3)
            return replacement
        with patch.object(board_catalog, "SUPPORTED_BOARDS", published), \
                patch.object(board_catalog, "load_dynamic_boards", side_effect=discover):
            dialog = self.picker()
            try:
                dialog._async_local_refresh()
                wait_for(lambda: entered.is_set() and "Local incremental UNO" in dialog.all_boards and
                         not dialog._search_pending)
                self.assertEqual(dict(published), self.boards)
                self.assertTrue(dialog._local_refresh_running)
                self.assertFalse(dialog.btn_select.isEnabled())
                release.set()
                wait_for(lambda: not dialog._local_refresh_running and not dialog._search_pending)
                self.assertEqual(dict(published), replacement)
                self.assertEqual(dialog.all_boards, list(replacement))
            finally:
                release.set()

    def test_failed_partial_discovery_restores_only_published_rows(self):
        dialog = self.picker()
        dialog._catalog_updated({"batch": {"Provisional fixture": dict(self.boards["Arduino UNO"], board="provisional")},
                                 "partial": True, "refresh_id": 4})
        wait_for(lambda: "Provisional fixture" in dialog.all_boards and not dialog._search_pending)
        dialog._catalog_updated({"error": "fixture discovery failed", "refresh_id": 4})
        wait_for(lambda: not dialog._search_pending)
        self.assertNotIn("Provisional fixture", dialog.all_boards)
        self.assertEqual(dialog.all_boards, sorted(self.boards))
        self.assertIn("fixture discovery failed", dialog.lbl_count.text())
        self.assertFalse(dialog._catalog_loading)

    def test_search_worker_start_failure_releases_pending_and_allows_retry(self):
        with patch.object(module.threading, "Thread", side_effect=RuntimeError("fixture start failed")):
            dialog = self.picker()
        self.assertIn("fixture start failed", dialog.lbl_count.text())
        self.assertIsNone(dialog._worker._thread)
        dialog._apply_filter("")
        wait_for(lambda: not dialog._search_pending)
        self.assertEqual(sum("name" in row for row in dialog._list_model.rows), len(self.boards))

    def test_selection_rechecks_busy_and_no_results_do_not_accept(self):
        selected = Mock()
        dialog = self.picker(on_select_callback=selected)
        self.parent._backend.is_busy = True
        dialog._confirm_selection()
        selected.assert_not_called()
        self.parent._backend.is_busy = False
        dialog.search_ent.setText("nothing matches 999999")
        dialog._confirm_selection()
        wait_for(lambda: not dialog._search_pending)
        selected.assert_not_called()
        self.assertFalse(dialog._closed)
        self.assertFalse(dialog.btn_select.isEnabled())

    def test_large_catalog_keeps_event_loop_responsive_and_results_complete(self):
        self.boards.update(fixture(6000))
        ticks = []
        timer = QTimer()
        timer.setInterval(5)
        timer.timeout.connect(lambda: ticks.append(time.monotonic()))
        self.addCleanup(timer.stop)
        timer.start()
        dialog = self.picker()
        dialog.search_ent.setText("ESP32")
        wait_for(lambda: not dialog._search_pending)
        self.assertEqual(len(dialog._list_model.rows), 6002)
        rect = dialog.listbox.visualRect(dialog.listbox.currentIndex())
        self.assertGreater(rect.width(), dialog.listbox.viewport().width() * .9)
        self.assertGreater(rect.height(), 0)
        self.assertGreater(len(ticks), 3)
        self.assertLess(max(b - a for a, b in zip(ticks, ticks[1:])), .25)
        if RENDER_DIR:
            QTest.qWait(100)
            self.assertTrue(dialog.grab().save(str(RENDER_DIR / "board-search-6000.png")))

    def test_empty_catalog_triggers_auto_refresh_on_open(self):
        with patch.object(module, "SUPPORTED_BOARDS", {}):
            dialog = self.picker()
            self.parent._backend.refresh_board_catalog.assert_called_with(include_registry=True, invalidate_parsed=False)

    def test_empty_subset_normalized_to_none_and_not_locked(self):
        with patch.object(module, "SUPPORTED_BOARDS", {}):
            dialog = self.picker(board_list=[])
            self.assertIsNone(dialog._board_subset)
            dialog._catalog_updated({"boards": self.boards})
            wait_for(lambda: not dialog._search_pending)
            self.assertEqual(len(dialog.all_boards), len(self.boards))

    def test_selection_preserved_across_catalog_refresh(self):
        dialog = self.picker()
        dialog._select_item_by_name("Arduino Nano")
        self.assertEqual(dialog.listbox.currentIndex().data(Qt.ItemDataRole.UserRole), "Arduino Nano")
        updated_boards = dict(self.boards)
        updated_boards["Brand New Target Board"] = dict(platform="espressif32", board="esp32", framework="arduino")
        dialog._catalog_updated({"boards": updated_boards})
        wait_for(lambda: not dialog._search_pending)
        self.assertEqual(dialog.listbox.currentIndex().data(Qt.ItemDataRole.UserRole), "Arduino Nano")


def benchmark(output):
    """Compare ranking against the pre-change class from this checkout's HEAD."""
    source = subprocess.check_output(["git", "show", "HEAD:main/qt/board_dialog.py"], cwd=ROOT, text=True, encoding="utf-8")
    tree = ast.parse(source)
    nodes = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and
             node.name in ("_normalize_text", "_extract_tokens", "BoardSearchIndex") or
             isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "_FLAGSHIP_MAPPINGS"]
    namespace = dict(re=re, difflib=difflib, Optional=Optional, OrderedDict=OrderedDict,
                     threading=threading)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "baseline-board-index", "exec"), namespace)
    boards = fixture(3000)
    report = {"board_count": len(boards), "queries": ["esp32", "raspbery", "noresult123456789"]}
    for label, cls in (("before", namespace["BoardSearchIndex"]), ("after", module.BoardSearchIndex)):
        started_index = time.perf_counter()
        index = cls(boards)
        report[label + "_index_ms"] = round((time.perf_counter() - started_index) * 1000, 2)
        times = []
        for query in report["queries"]:
            started = time.perf_counter()
            index.search(query)
            times.append(round((time.perf_counter() - started) * 1000, 2))
        report[label + "_ms"] = times
    pages = []
    started = time.perf_counter()
    module.BoardSearchIndex(boards, on_progress=lambda rows: pages.append(
        {"rows": len(rows), "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)}))
    report["incremental_pages"] = {"first": pages[0], "last": pages[-1], "count": len(pages)}
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--render-dir", type=Path)
    parser.add_argument("--benchmark", type=Path)
    parser.add_argument("--no-finalize", action="store_true")
    args, remaining = parser.parse_known_args()
    RENDER_DIR = args.render_dir
    if RENDER_DIR:
        RENDER_DIR.mkdir(parents=True, exist_ok=True)
    if args.benchmark:
        args.benchmark.parent.mkdir(parents=True, exist_ok=True)
        benchmark(args.benchmark)
    if args.no_finalize:
        # Isolated Qt stress runs can pass every assertion and still abort
        # while PySide finalizes at interpreter shutdown. Fixtures have
        # already stopped workers and deleted their dialogs before this point.
        checks = unittest.main(argv=[sys.argv[0], *remaining], verbosity=2, exit=False)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0 if checks.result.wasSuccessful() else 1)
    unittest.main(argv=[sys.argv[0], *remaining], verbosity=2)
