#!/usr/bin/env python3
"""A prepared Arduino CLI row names one package, one board and one FQBN."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from src.modules import arduino_board_selection as selection
from src.modules.arduino_cli_support import valid_fqbn

METADATA = {"index_url": "https://vendor.invalid/package_index.json", "package": "attiny", "architecture": "avr",
            "version": "1.0.2"}


class SelectionChecks(unittest.TestCase):
    def test_bad_package_metadata_has_no_identity(self):
        self.assertTrue(selection.association_key(METADATA))
        for changes in ({"package": "../outside"}, {"architecture": "bad id"},
                        {"index_url": "https://user:secret@vendor.invalid/index.json"},
                        {"index_url": "https://vendor.invalid/index.json#fragment"},
                        {"index_url": "https://[broken"}, {"index_url": "file:///index.json"}):
            with self.subTest(changes=changes):
                self.assertEqual(selection.association_key(dict(METADATA, **changes)), "")
                self.assertEqual(selection.selection_identity(dict(METADATA, **changes)), {})
        self.assertEqual(selection.association_key(None), "")

    def test_any_exact_board_or_chip_of_a_family_is_a_target(self):
        for identifier in ("uno", "ATtinyX5:cpu=attiny85", "nano:cpu=atmega328old"):
            fqbn = f"attiny:avr:{identifier}"
            row = {"arduino_id": identifier, "arduino_fqbn": fqbn, "arduino_cli": {"fqbn": fqbn},
                   "arduino_cli_selection": selection.selection_identity(METADATA)}
            self.assertTrue(selection.row_allowed(row), identifier)
            self.assertTrue(valid_fqbn(fqbn), fqbn)
        for fqbn in ("attiny:avr", "attiny:avr:", "attiny:avr:a:b", "attiny:avr:a:b=c:d=e", "attiny:avr:a:b=c,d=e",
                     "attiny:avr:../a", "attiny:avr:a --port x", None, 5):
            self.assertFalse(valid_fqbn(fqbn), fqbn)

    def test_package_board_and_every_fqbn_must_agree(self):
        row = {"arduino_id": "uno", "arduino_fqbn": "attiny:avr:uno", "arduino_cli": {"fqbn": "attiny:avr:uno"},
               "arduino_cli_selection": selection.selection_identity(METADATA)}
        self.assertTrue(selection.row_allowed(row))
        for changes in ({"arduino_fqbn": "attiny:avr:two"}, {"arduino_id": "two"}, {"arduino_cli_selection": {}},
                        {"arduino_cli_selection": None}, {"arduino_cli": {"fqbn": "other:cpu:uno"}},
                        {"arduino_fqbn": None, "arduino_cli": []}, {"arduino_fqbn": None, "arduino_cli": "bad"}):
            with self.subTest(changes=changes):
                self.assertFalse(selection.row_allowed(dict(row, **changes)))
        self.assertFalse(selection.row_allowed(None))

    def test_original_source_receipt_must_bind_the_same_fqbn(self):
        row = {"arduino_id": "uno", "arduino_backend_role": "primary", "arduino_source_proof": {
            "core": "attiny:avr", "index_url": METADATA["index_url"], "fqbn": "attiny:avr:uno"}}
        self.assertTrue(selection.row_allowed(row))
        for key, value in (("core", "vendor:other"), ("fqbn", "attiny:avr:two"), ("index_url", "file:///index.json")):
            changed = copy.deepcopy(row)
            changed["arduino_source_proof"][key] = value
            self.assertFalse(selection.row_allowed(changed), key)
        for changes in ({"arduino_backend_role": "fallback"}, {"arduino_fqbn": "other:cpu:uno"},
                        {"arduino_cli": {"fqbn": "other:cpu:uno"}}):
            self.assertFalse(selection.row_allowed(dict(row, **changes)), changes)


if __name__ == "__main__":
    unittest.main()
