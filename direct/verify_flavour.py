#!/usr/bin/env python3
"""Flavour: a board's Arduino IDE options, kept with each sketch.

Reads the boards.txt files of the prepared PlatformIO store (read-only) and, where
the AVR packages are prepared, runs real PlatformIO builds in owned temporary
sketches: a picked option reaches the build, the default changes nothing, Restore
to default forgets it, and a second backend that names the same sketch through a
private copy (as Lite does) reuses the first one's build instead of compiling.
No port is opened.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

from main.core import board_flavour as flavour  # noqa: E402
from main.core.board_catalog import _load_platformio_board_catalog, _native_board_entry  # noqa: E402
from src.modules.platform_runtime import native_platformio_dir  # noqa: E402


def store() -> Path | None:
    override = os.environ.get("MCU_FLASHER_VERIFY_PLATFORMIO_STORE")
    path = Path(override).expanduser().resolve() if override else native_platformio_dir()
    return path if (path / "platforms").is_dir() else None


def target(core: Path, platform: str, board: str) -> dict | None:
    for row in _load_platformio_board_catalog(core):
        if (row["platform"], row["id"]) == (platform, board):
            return _native_board_entry(row)
    return None


@unittest.skipUnless(store(), "No prepared PlatformIO store on this host")
class BoardOptions(unittest.TestCase):
    def setUp(self):
        self.core = store()
        self.sketch = Path(tempfile.mkdtemp(prefix="flavour-sketch-"))
        self.addCleanup(shutil.rmtree, self.sketch, True)

    def board(self, platform, board):
        info = target(self.core, platform, board)
        if info is None or flavour.locate_board(info, self.core) is None:
            self.skipTest(f"{platform}:{board} or its Arduino core is not prepared here")
        return info

    def test_esp32s3_lists_arduino_ides_menus_in_its_order(self):
        info = self.board("espressif32", "esp32-s3-devkitc-1")
        state = flavour.describe(self.sketch, info, self.core, board_name="S3")
        titles = [menu["title"] for menu in state["menus"]]
        for title in ("USB CDC On Boot", "CPU Frequency", "Core Debug Level", "Erase All Flash Before Sketch Upload",
                      "Flash Size", "Partition Scheme", "PSRAM", "Upload Mode", "Upload Speed", "USB Mode"):
            self.assertIn(title, titles)
        ids = [menu["id"] for menu in state["menus"]]
        self.assertEqual(ids, sorted(ids, key=str.casefold), "Arduino IDE sorts the menus by name")
        self.assertEqual(state["changed"], 0, "A new sketch starts at the board's defaults")
        # The defaults are the board's own definition: building with them changes nothing.
        size = next(menu for menu in state["menus"] if menu["id"] == "FlashSize")
        self.assertEqual(size["default"], "8M", "The PlatformIO board is the 8 MB DevKitC-1")
        self.assertEqual(flavour.build_settings(self.sketch, info, self.core)["options"], {})
        self.assertFalse(flavour.store_path(self.sketch).exists(), "Nothing is written until an option is picked")

    def test_a_pick_reaches_the_build_and_restore_forgets_it(self):
        info = self.board("espressif32", "esp32-s3-devkitc-1")
        for menu, option in (("CPUFreq", "80"), ("DebugLevel", "verbose"), ("CDCOnBoot", "cdc"),
                             ("PartitionScheme", "huge_app"), ("EraseFlash", "all")):
            flavour.choose(self.sketch, info, self.core, menu, option)
        stored = json.loads(flavour.store_path(self.sketch).read_text(encoding="utf-8"))
        self.assertEqual(stored["boards"]["espressif32:esp32-s3-devkitc-1"]["choices"]["CPUFreq"], "80")
        settings = flavour.build_settings(self.sketch, info, self.core)
        options = settings["options"]
        self.assertEqual(options["board_build.f_cpu"], "80000000L")
        self.assertEqual(options["board_build.partitions"], "huge_app.csv")
        self.assertIn("-DARDUINO_USB_CDC_ON_BOOT=1", options["board_build.extra_flags"].split())
        self.assertNotIn("CORE_DEBUG_LEVEL", options["board_build.extra_flags"],
                         "The framework defines it after board flags; it goes through the forced header")
        self.assertEqual(settings["header"], {"CORE_DEBUG_LEVEL": "5"})
        self.assertIn("#undef CORE_DEBUG_LEVEL\n#define CORE_DEBUG_LEVEL 5", flavour.header_text(settings["header"]))
        self.assertTrue(settings["erase_all"])
        # Picking the default again removes that setting; Restore to default removes them all.
        flavour.choose(self.sketch, info, self.core, "CPUFreq", "240")
        self.assertNotIn("CPUFreq", flavour.stored_choices(self.sketch, info))
        state = flavour.restore_defaults(self.sketch, info, self.core)
        self.assertEqual(state["changed"], 0)
        self.assertEqual(flavour.build_settings(self.sketch, info, self.core)["options"], {})

    def test_an_option_platformio_cannot_build_is_listed_but_refused(self):
        info = self.board("espressif32", "esp32-s3-devkitc-1")
        scheme = next(menu for menu in flavour.describe(self.sketch, info, self.core)["menus"]
                      if menu["id"] == "PartitionScheme")
        custom = next(option for option in scheme["options"] if option["id"] == "custom")
        self.assertFalse(custom["supported"])
        with self.assertRaises(flavour.FlavourError):
            flavour.choose(self.sketch, info, self.core, "PartitionScheme", "custom")

    def test_esp8266_choices_use_platformios_own_switches(self):
        info = self.board("espressif8266", "nodemcuv2")
        menus = {menu["id"]: menu for menu in flavour.describe(self.sketch, info, self.core)["menus"]}
        self.assertEqual([menu for menu in menus.values() if menu["title"] == "Upload Speed"][0]["id"],
                         flavour.UPLOAD_SPEED_MENU, "One Upload Speed, the one Controls shows")
        for menu, option in (("ip", "hb2f"), ("mmu", "4816"), ("exception", "enabled")):
            flavour.choose(self.sketch, info, self.core, menu, option)
        flags = flavour.build_settings(self.sketch, info, self.core)["options"]["board_build.extra_flags"].split()
        for flag in ("-DPIO_FRAMEWORK_ARDUINO_LWIP2_HIGHER_BANDWIDTH", "-DPIO_FRAMEWORK_ARDUINO_MMU_CACHE16_IRAM48",
                     "-DPIO_FRAMEWORK_ARDUINO_ENABLE_EXCEPTIONS"):
            self.assertIn(flag, flags)

    def test_upload_speed_is_kept_per_sketch_and_board(self):
        info = self.board("espressif32", "esp32dev")
        self.assertEqual(flavour.stored_upload_speed(self.sketch, info), "460800")
        flavour.remember_upload_speed(self.sketch, info, "921600")
        self.assertEqual(flavour.stored_upload_speed(self.sketch, info), "921600")
        other = Path(tempfile.mkdtemp(prefix="flavour-other-"))
        self.addCleanup(shutil.rmtree, other, True)
        self.assertEqual(flavour.stored_upload_speed(other, info), "460800", "Another sketch starts at the default")
        flavour.remember_upload_speed(self.sketch, info, "460800")
        self.assertEqual(flavour.stored_choices(self.sketch, info), {})


AVR_PACKAGES = ("framework-arduino-avr", "toolchain-atmelavr", "tool-scons", "tool-avrdude")


def avr_store() -> Path | None:
    path = store()
    needed = [path / "platforms/atmelavr/platform.json", *(path / "packages" / name / "package.json"
                                                         for name in AVR_PACKAGES)] if path else []
    return path if sys.platform.startswith("linux") and needed and all(item.is_file() for item in needed) else None


@unittest.skipUnless(avr_store(), "Real PlatformIO AVR packages are not prepared on this host")
class RealBuilds(unittest.TestCase):
    """The main window's backend and a Lite-style backend over a private copy share one build."""

    def setUp(self):
        from main import web_bridge
        self.web_bridge = web_bridge
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        audit = ROOT / "temp/audit/flavour"
        audit.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=audit)))
        self.core = self.root / "core"
        source = avr_store()
        for folder in ("platforms", "packages", "lib", ".tmp"):
            (self.core / folder).mkdir(parents=True)
        os.symlink(source / "platforms/atmelavr", self.core / "platforms/atmelavr")
        for name in AVR_PACKAGES:
            os.symlink(source / "packages" / name, self.core / "packages" / name)
        self.info = target(self.core, "atmelavr", "nanoatmega328")
        if self.info is None or flavour.locate_board(self.info, self.core) is None:
            self.skipTest("The Nano definition or its Arduino core is not prepared here")
        self.boards = {"Nano": dict(self.info)}
        home = self.root / "home"
        home.mkdir()
        self.stack.enter_context(patch.dict(os.environ, {"HOME": str(home), "XDG_CACHE_HOME": str(self.root / "xdg")}))
        os.environ.pop("PLATFORMIO_BUILD_CACHE_DIR", None)
        os.environ["PLATFORMIO_BUILD_CACHE_DIR"] = str(self.core / ".cache/build")
        wb = web_bridge
        for name, value in (("SUPPORTED_BOARDS", self.boards), ("SCRIPT_DIR", self.root)):
            self.stack.enter_context(patch.object(wb, name, value))
        for name, kwargs in (("load_gui_config", {"return_value": {}}),
                             ("get_project_remembered_board", {"return_value": ""}),
                             ("set_project_remembered_board", {}),
                             ("_get_safe_platformio_core_dir", {"return_value": str(self.core)}),
                             ("_refresh_platformio_core_environment", {"return_value": (self.core, {})}),
                             ("is_unc_or_network_path", {"return_value": False}),
                             ("hide_generated_directory", {}),
                             ("_analyze_gpio_compatibility", {"return_value": {"excluded": set()}})):
            self.stack.enter_context(patch.object(wb, name, **kwargs))
        self.stack.enter_context(patch.object(wb.serial, "Serial", side_effect=AssertionError("Opened a port")))
        self.sketch = self.root / "blink"
        self.sketch.mkdir()
        (self.sketch / "blink.ino").write_text(
            "#include <Arduino.h>\nvoid setup() { pinMode(13, OUTPUT); }\nvoid loop() { digitalWrite(13, HIGH); }\n",
            encoding="utf-8")

    def api(self, sketch, cache_owner=None):
        wb = self.web_bridge
        api = wb.MCUWebBackendAPI.__new__(wb.MCUWebBackendAPI)
        api.sketch_dir_path = sketch
        api.project_language = "arduino"
        api.current_board, api.current_port = "Nano", ""
        api.current_baud, api.upload_speed = 115200, "115200"
        api._board_frameworks, api.modified_files, api._build_metadata_by_board = {}, {}, {}
        api._last_source_hash = api._last_compiled_board = ""
        api._active_process, api._stop_requested, api.is_busy = None, False, False
        api.active_operation = api._current_op_phase = None
        api.emit = Mock()
        owner = cache_owner or sketch
        # As Lite does: its private copy builds in the original sketch's cache, with its Flavour.
        api._effective_cache_root = lambda *_args: owner / ".mcu_flasher_build_cache"
        api._flavour_project_dir = lambda: owner
        api._validate_entry_points = Mock(return_value=(True, "fixture"))
        api._get_jobs = Mock(return_value=4)
        api._refresh_compatible_devices = Mock()
        api._print_info_box = Mock()
        api.update_skip_compile_availability = Mock()
        api._unmap_unc_after_build = Mock()
        return api

    def compile(self, api):
        api.emit.reset_mock()
        result = api._compile_worker(False)
        logs = [call.args[1].get("text", "") for call in api.emit.call_args_list if call.args[0] == "console:log"]
        self.assertTrue(result, "\n".join(logs)[-3000:])
        return [line.strip() for line in logs if line.strip().startswith("Compiling ")], logs

    def test_flavour_reaches_platformio_and_lite_reuses_the_main_build(self):
        main = self.api(self.sketch)
        compiled, _ = self.compile(main)
        self.assertGreater(len(compiled), 10)
        ini = (main._board_workspace_dir() / "platformio.ini").read_text(encoding="utf-8")
        self.assertNotIn("board_upload.speed", ini, "Defaults add nothing to the build")
        self.assertFalse(main._needs_recompile()[0])

        # A private copy of the same sketch (Lite's) finds the main window's build valid.
        copy = self.root / "lite-copy" / "blink"
        copy.mkdir(parents=True)
        shutil.copy2(self.sketch / "blink.ino", copy / "blink.ino")
        lite = self.api(copy, cache_owner=self.sketch)
        # Lite searches its own library folders too; that alone must not rewrite platformio.ini.
        (self.root / "lite-libs").mkdir()
        lite._library_search_directories = lambda core: [Path(core) / "lib", self.root / "lite-libs"]
        self.assertEqual(lite._board_workspace_dir(), main._board_workspace_dir())
        self.assertFalse(lite._needs_recompile()[0], lite._needs_recompile()[1])
        before = (main._board_workspace_dir() / "platformio.ini").read_bytes()
        self.assertEqual(self.compile(lite)[0], [], "Lite rebuilt what the main window had built")
        self.assertEqual((main._board_workspace_dir() / "platformio.ini").read_bytes(), before)
        self.assertEqual(self.compile(main)[0], [], "The main window rebuilt after Lite's compile")

        # Lite picks an option: the sketch keeps it, the saved build is stale for both, and it builds.
        lite.set_flavour("cpu", "atmega328")
        self.assertEqual(flavour.stored_choices(self.sketch, self.info), {"cpu": "atmega328"})
        self.assertTrue(main._needs_recompile()[0])
        _compiled, logs = self.compile(main)
        self.assertTrue(any("Flavour: Processor: ATmega328P" in line for line in logs), logs[-20:])
        ini = (main._board_workspace_dir() / "platformio.ini").read_text(encoding="utf-8")
        self.assertIn("board_upload.speed = 115200", ini)
        self.assertFalse(lite._needs_recompile()[0], "Lite reuses the build made with its own choice")

        main.restore_flavour()
        self.assertEqual(flavour.stored_choices(self.sketch, self.info), {})
        self.compile(main)
        ini = (main._board_workspace_dir() / "platformio.ini").read_text(encoding="utf-8")
        self.assertNotIn("board_upload.speed", ini)

    def test_one_operation_at_a_time_across_windows(self):
        from main.core.compiled_cache import claim_operation
        main = self.api(self.sketch)
        held = claim_operation(main._effective_cache_root())
        try:
            with self.assertRaises(BlockingIOError):
                claim_operation(main._effective_cache_root())
            self.assertIsNone(main._claim_workspace("Compile"))
        finally:
            held.close()
        claim = main._claim_workspace("Compile")
        self.assertIsNotNone(claim)
        claim.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
