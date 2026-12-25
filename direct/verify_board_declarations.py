#!/usr/bin/env python3
"""Isolated Arduino declaration/PlatformIO evidence checks, with no hardware.

All catalogs, manifests and persistence live in temporary fixtures. These
checks never install packages, query registries or alter live sketch state.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from collections import OrderedDict
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
AUDIT = ROOT / "temp/audit/board-declarations"
AUDIT.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=AUDIT) as _import_directory, \
        patch("src.modules.platform_runtime.app_cache_dir", return_value=Path(_import_directory)):
    from main.core import board_catalog as catalog
    from src.modules import arduino_cli_support


class BoardDeclarationChecks(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=AUDIT)))
        self.core = self.root / "store"
        self.board_dir = self.core / "platforms/espressif32/boards"
        self.board_dir.mkdir(parents=True)
        self.arduino = self.root / "arduino"
        self.arduino.mkdir()
        self.cache = self.root / "catalog.json"
        for name, value in (
                ("_PIO_BOARD_CATALOG_RAM_CACHE", {}), ("_PIO_MANIFEST_RAM_CACHE", OrderedDict()),
                ("_PIO_MANIFEST_RAM_BYTES", 0), ("_ARDUINO_BOARDS_TXT_RAM_CACHE", OrderedDict()),
                ("_ARDUINO_BOARDS_TXT_RAM_BYTES", 0), ("_BOARD_CATALOG_CACHE_RAM", None),
                ("_BOARD_CATALOG_CACHE_RAM_PATH", None), ("_BOARD_CATALOG_PARSE_GENERATION", 0)):
            self.stack.enter_context(patch.object(catalog, name, value))
        self.stack.enter_context(patch.object(catalog, "_board_catalog_cache_path", return_value=self.cache))
        self.stack.enter_context(patch.object(catalog, "_get_safe_platformio_core_dir", return_value=str(self.core)))
        self.stack.enter_context(patch.object(catalog, "_get_arduino_board_search_roots", return_value=[self.arduino]))
        self.stack.enter_context(patch.object(catalog, "_prepared_catalog_fingerprint", return_value=()))
        self.stack.enter_context(patch.object(arduino_cli_support, "_core_directory", return_value=self.core))

    def declarations(self, text):
        (self.arduino / "boards.txt").write_text(text, encoding="utf-8")
        return catalog._parse_downloaded_arduino_board_files(self.arduino, force_read=True)

    def manifest(self, identifier, *, name="Fixture", mcu="esp32s3", variant="",
                 flags=None, arduino_flags=None, flash="4MB", frameworks=None):
        build = {"mcu": mcu, "variant": variant, "extra_flags": flags or []}
        if arduino_flags is not None:
            build["arduino"] = {"extra_flags": arduino_flags}
        (self.board_dir / f"{identifier}.json").write_text(json.dumps({
            "name": name, "vendor": "Espressif", "build": build,
            "frameworks": frameworks or ["arduino", "espidf"],
            "upload": {"flash_size": flash, "require_upload_port": True, "speed": 460800},
        }), encoding="utf-8")

    def test_usb_declarations_accept_official_and_existing_layouts(self):
        records = self.declarations("""
original.name=Original USB layout
original.vid.0=0x303A
original.pid.0=0x1001
official.name=Official upload layout
official.upload_port.0.vid=0x239A
official.upload_port.0.pid=0x80AB
official.upload_port.1.vid=0x303A
official.upload_port.1.pid=0x1001
legacy.name=Legacy upload layout
legacy.upload_port.vid.0=0x1A86
legacy.upload_port.pid.0=0x7523
""")
        identities = {row["arduino_id"]: row["hwids"] for row in records}
        self.assertEqual(identities["original"], {(0x303A, 0x1001)})
        self.assertEqual(identities["official"], {(0x239A, 0x80AB), (0x303A, 0x1001)})
        self.assertEqual(identities["legacy"], {(0x1A86, 0x7523)})

    def test_incomplete_or_invalid_usb_declarations_do_not_invent_pairs(self):
        records = self.declarations("""
partial.name=Separate incomplete declarations
partial.vid.0=0x303A
partial.upload_port.0.pid=0x1001
partial.upload_port.1.vid=invalid
partial.upload_port.1.pid=0x80AB
partial.upload_port.2.vid=0x239A
partial.upload_port.3.pid=0x80AB
""")
        self.assertEqual(records[0]["hwids"], set())

    def test_hidden_discovery_entries_are_excluded_from_cold_and_warm_parse(self):
        records = self.declarations("""
esp32_family.name=ESP32 Family Device
esp32_family.hide=true
esp32_family.vid.0=0x303A
esp32_family.pid.0=0x1001
hidden_case.name=Hidden case variation
hidden_case.hide= TRUE
visible.name=Visible board
visible.hide=false
default.name=Default visible board
""")
        self.assertEqual([row["arduino_id"] for row in records], ["visible", "default"])
        self.assertEqual(catalog._parse_downloaded_arduino_board_files(self.arduino), records)
        boards = catalog.load_dynamic_boards({})
        self.assertEqual(set(boards), {"Visible board", "Default visible board"})

    def test_all_compound_defines_and_nested_string_or_list_flags_are_retained(self):
        configurations = [
            ("-DBASE=1 -DARDUINO_TOP -D SECOND=2", "-DNESTED=1 -DARDUINO_NESTED"),
            (["-DBASE=1 -DARDUINO_TOP", "-D SECOND=2"],
             ["-DNESTED=1 -DARDUINO_NESTED"]),
        ]
        for index, (flags, arduino_flags) in enumerate(configurations):
            self.manifest(f"flags-{index}", flags=flags, arduino_flags=arduino_flags)
        rows = catalog._load_platformio_board_catalog(self.core, force_read=True)
        expected = {"base", "arduinotop", "second", "nested", "arduinonested"}
        self.assertEqual(len(rows), len(configurations))
        for row in rows:
            self.assertEqual(row["arduino_defines"], expected)

    def test_board_define_after_an_unrelated_nested_flag_resolves(self):
        record = self.declarations("""
generic.name=Requested declaration
generic.build.mcu=esp32s3
generic.build.board=UNIQUE_BOARD
""")[0]
        self.manifest("unique-target", name="Different display label",
                      arduino_flags="-DUSB_MODE=1 -DARDUINO_UNIQUE_BOARD")
        match = catalog._resolve_arduino_board_record(
            record, catalog._load_platformio_board_catalog(self.core, force_read=True))
        self.assertIsNotNone(match)
        self.assertEqual(match["id"], "unique-target")
        self.assertIn("arduino-define", match["match_reasons"])

    def development_targets(self):
        # Reviewed PlatformIO v7.0.1 identities: the generic Arduino variants
        # and defines are shared by different concrete development boards.
        for identifier, name, mcu, flash in (
                ("esp32-s3-devkitc-1", "Espressif ESP32-S3-DevKitC-1-N8 (8 MB QD, No PSRAM)", "esp32s3", "8MB"),
                ("esp32-s3-devkitm-1", "Espressif ESP32-S3-DevKitM-1", "esp32s3", "8MB"),
                ("esp32-c3-devkitc-02", "Espressif ESP32-C3-DevKitC-02", "esp32c3", "4MB"),
                ("esp32-c3-devkitm-1", "Espressif ESP32-C3-DevKitM-1", "esp32c3", "4MB")):
            self.manifest(identifier, name=name, mcu=mcu, variant=mcu, flash=flash,
                          flags=f"-DARDUINO_{mcu.upper()}_DEV")
        return catalog._load_platformio_board_catalog(self.core, force_read=True)

    def test_generic_s3_and_c3_use_the_leading_platformio_identity_when_not_tied(self):
        candidates = self.development_targets()
        records = self.declarations("""
esp32s3.name=ESP32S3 Dev Module
esp32s3.build.mcu=esp32s3
esp32s3.build.variant=esp32s3
esp32s3.build.board=ESP32S3_DEV
esp32s3.build.flash_size=4MB
esp32c3.name=ESP32C3 Dev Module
esp32c3.build.mcu=esp32c3
esp32c3.build.variant=esp32c3
esp32c3.build.board=ESP32C3_DEV
esp32c3.build.flash_size=4MB
""")
        for record in records:
            match = catalog._resolve_arduino_board_record(record, candidates)
            self.assertIsNotNone(match)
            diagnosis = catalog.diagnose_arduino_board_record(record, candidates)
            self.assertEqual(diagnosis["status"], "resolved")
            self.assertEqual(match["id"], diagnosis["match"]["id"])
            self.assertEqual(match["mcu"], record["mcu"])
            self.assertIn("variant", match["match_reasons"])
            self.assertEqual(len(diagnosis["candidates"]), 2)
            self.assertEqual(record["flash_size"], "4MB")
            single = next(candidate for candidate in candidates if candidate["mcu"] == record["mcu"])
            single_diagnosis = catalog.diagnose_arduino_board_record(record, [single])
            self.assertEqual(single_diagnosis["status"], "resolved")
            self.assertEqual(single_diagnosis["match"]["id"], single["id"])

    def test_exact_named_development_targets_still_resolve(self):
        candidates = self.development_targets()
        for target in candidates:
            record = {"arduino_id": "custom-declaration", "name": target["name"],
                      "mcu": target["mcu"], "variant": target["variant"],
                      "build_board": f"{target['mcu'].upper()}_DEV", "hwids": set()}
            match = catalog._resolve_arduino_board_record(record, candidates)
            self.assertIsNotNone(match)
            self.assertEqual(match["id"], target["id"])
            self.assertEqual(match["flash_size"], target["flash_size"])

    def test_matching_define_cannot_override_mcu_or_framework_constraints(self):
        record = {"arduino_id": "generic", "name": "Requested declaration", "mcu": "esp32s3",
                  "variant": "esp32s3", "build_board": "ESP32S3_DEV", "hwids": set()}
        self.manifest("wrong-mcu", mcu="esp32c3", variant="esp32s3", flags="-DARDUINO_ESP32S3_DEV")
        self.manifest("wrong-framework", mcu="esp32s3", variant="esp32s3",
                      flags="-DARDUINO_ESP32S3_DEV", frameworks=["espidf"])
        self.assertIsNone(catalog._resolve_arduino_board_record(
            record, catalog._load_platformio_board_catalog(self.core, force_read=True)))

    def test_each_chip_of_a_family_is_its_own_board(self):
        records = self.declarations("""
ATtinyX5.name=ATtiny25/45/85
ATtinyX5.vid.0=0x2341
ATtinyX5.pid.0=0x0c9f
ATtinyX5.menu.cpu.attiny25=ATtiny25
ATtinyX5.menu.cpu.attiny25.build.mcu=attiny25
ATtinyX5.menu.cpu.attiny85=ATtiny85
ATtinyX5.menu.cpu.attiny85.build.mcu=attiny85
ATtinyX5.menu.clock.internal1=Internal 1 MHz
ATtinyX5.menu.clock.internal1.build.f_cpu=1000000L
nano.name=Arduino Nano
nano.build.board=AVR_NANO
nano.build.variant=eightanaloginputs
nano.menu.cpu.atmega328=ATmega328P
nano.menu.cpu.atmega328.build.mcu=atmega328p
nano.menu.cpu.atmega328.upload.speed=115200
nano.menu.cpu.atmega328old=ATmega328P (Old Bootloader)
nano.menu.cpu.atmega328old.build.mcu=atmega328p
nano.menu.cpu.atmega328old.upload.speed=57600
bluepill.name=Generic F1
bluepill.build.mcu=cortex-m3
bluepill.menu.opt.fast=Fast
bluepill.menu.opt.fast.build.mcu=cortex-m3
""")
        self.assertEqual([row["arduino_id"] for row in records], [
            "ATtinyX5:cpu=attiny25", "ATtinyX5:cpu=attiny85", "nano:cpu=atmega328", "nano:cpu=atmega328old", "bluepill"])
        self.assertEqual([row["name"] for row in records][:2], ["ATtiny25/45/85: ATtiny25", "ATtiny25/45/85: ATtiny85"])
        self.assertEqual([row["family"] for row in records], ["ATtiny25/45/85", "", "Arduino Nano", "", ""])
        self.assertEqual([len(row["hwids"]) for row in records][:2], [1, 0], "The USB ID means the default chip")

        def pio(identifier, name, mcu, speed, variant="", define=""):
            return {"platform": "atmelavr", "id": identifier, "name": name, "vendor": "", "frameworks": {"arduino"},
                    "mcu": mcu, "variant": variant, "hwids": set(), "upload_speed": speed,
                    "arduino_defines": {catalog._normalize_arduino_define(define)} - {""}}
        nano = "eightanaloginputs", "AVR_NANO"
        installed = [pio("attiny25", "Generic ATtiny25", "attiny25", 19200), pio("attiny85", "Generic ATtiny85", "attiny85", 19200),
                     pio("nanoatmega328", "Arduino Nano ATmega328", "atmega328p", 57600, *nano),
                     pio("nanoatmega328new", "Arduino Nano ATmega328 (New Bootloader)", "atmega328p", 115200, *nano)]
        found = [(catalog.diagnose_arduino_board_record(row, installed)["match"] or {}).get("id") for row in records]
        self.assertEqual(found, ["attiny25", "attiny85", "nanoatmega328new", "nanoatmega328", None])

    def test_previous_catalog_schema_requires_fresh_declaration_discovery(self):
        self.cache.write_text(json.dumps({"version": 6, "prepared_catalog": [],
                                          "boards": {"ESP32 Family Device": {"board": ""}}}), encoding="utf-8")
        self.assertEqual(catalog._BOARD_CATALOG_CACHE_VERSION, 7)
        self.assertIsNone(catalog._load_board_catalog_cache())
        catalog._save_board_catalog_cache({"Verified fixture": {"board": "verified", "hwids": set()}})
        self.assertEqual(catalog._load_board_catalog_cache()["Verified fixture"]["board"], "verified")
        self.assertEqual(json.loads(self.cache.read_text(encoding="utf-8"))["version"], 7)


if __name__ == "__main__":
    unittest.main(verbosity=2)
