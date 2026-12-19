"""Standard Arduino sketches whose main is a .c or a PLC .S, duplicate mains, and the new source folders, without a compiler."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from main.core.cloud_sketch_service import _folder_name, _sketch_path, folder_entry  # noqa: E402
from main.core.file_utils import ORGANIZED_FOLDERS, SOURCE_FOLDERS, organized_destination  # noqa: E402
from main.core.project_scaffold import (C_MAIN_TEMPLATE, INO_MAIN_TEMPLATE,  # noqa: E402
                                        S_BLINK_TEMPLATE, S_MAIN_TEMPLATE, create_project_scaffold)
from main.core.sketch_layout import organize  # noqa: E402
from main.core.sketch_project import (defines_asm_main, defines_c_main,  # noqa: E402
                                      inspect_sketch_root, main_kind, main_sketch_files)

C_MAIN = ("#include <avr/io.h>\n#include <util/delay.h>\n\nint main(void) {\n    DDRB |= (1 << PB5);\n"
          "    while (1) {\n        PORTB ^= (1 << PB5);\n        _delay_ms(1000);\n    }\n}\n")
INO_MAIN = "void setup() {\n\n}\n\nvoid loop() {\n\n}\n"


class _Sketch(unittest.TestCase):
    def setUp(self):
        self.parent = Path(tempfile.mkdtemp(prefix="cmain-"))
        self.addCleanup(shutil.rmtree, self.parent, True)
        self.sketch = self.parent / "Blink"
        self.sketch.mkdir()

    def write(self, name, text):
        path = self.sketch / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class CMain(_Sketch):
    def test_main_detection_ignores_comments_strings_and_nested_text(self):
        self.assertTrue(defines_c_main(C_MAIN))
        self.assertTrue(defines_c_main("int main() { return 0; }"))
        self.assertTrue(defines_c_main("int\nmain ( void )\n{\n}"))
        self.assertFalse(defines_c_main("// int main(void) {}\nvoid f(void) {}"))
        self.assertFalse(defines_c_main('/* int main(void) { */\nconst char *s = "int main(void) {";'))
        self.assertFalse(defines_c_main("void f(void) { int main(void) { } }"))
        self.assertFalse(defines_c_main("int main(void);"))  # A declaration is not the main sketch.

    def test_c_main_named_after_the_folder_opens_as_standard_arduino(self):
        self.write("Blink.c", C_MAIN)
        self.write("helper.c", "int helper(void) { return 1; }\n")
        result = inspect_sketch_root(self.sketch)
        self.assertTrue(result["success"], result)
        self.assertEqual(result.get("language", "arduino"), "arduino")
        self.assertEqual(Path(result["source"]).name, "Blink.c")
        self.assertFalse(result.get("duplicate_main"))
        # The helper moves to src/c; the main stays at the root.
        moves = organize(self.sketch)
        self.assertEqual([(old.name, new.relative_to(self.sketch).as_posix()) for old, new in moves],
                         [("helper.c", "src/c/helper.c")])
        self.assertTrue((self.sketch / "Blink.c").is_file())

    def test_misnamed_c_main_offers_the_folder_rename(self):
        self.write("led.c", C_MAIN)
        result = inspect_sketch_root(self.sketch)
        self.assertFalse(result["success"])
        self.assertEqual(result.get("rename_to"), "led")

    def test_ino_and_c_mains_open_as_a_duplicate(self):
        self.write("Blink.ino", INO_MAIN)
        self.write("Blink.c", C_MAIN)
        self.assertEqual(main_sketch_files(self.sketch), ["Blink.ino", "Blink.c"])
        result = inspect_sketch_root(self.sketch)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["duplicate_main"], ["Blink.ino", "Blink.c"])
        self.assertIn("each define a main sketch", result["warning"])
        organize(self.sketch)
        self.assertTrue((self.sketch / "Blink.c").is_file())  # A main is never moved, duplicate or not.

    def test_two_c_mains_are_a_duplicate(self):
        self.write("Blink.c", C_MAIN)
        self.write("other.c", C_MAIN)
        self.assertEqual(inspect_sketch_root(self.sketch)["duplicate_main"], ["Blink.c", "other.c"])

    def test_new_sketch_templates(self):
        c_sketch = create_project_scaffold(str(self.parent), "CMain", main_extension=".c")
        self.assertEqual(sorted(p.name for p in c_sketch.iterdir()), ["CMain.c"])
        self.assertEqual((c_sketch / "CMain.c").read_text(), C_MAIN_TEMPLATE)
        self.assertEqual(C_MAIN_TEMPLATE,
                         "#include <avr/io.h>\n\nint main(void) {\n    \n    while (1) {\n\n    }\n\n}\n")
        self.assertTrue(defines_c_main(C_MAIN_TEMPLATE))
        ino_sketch = create_project_scaffold(str(self.parent), "InoMain")
        self.assertEqual((ino_sketch / "InoMain.ino").read_text(), INO_MAIN_TEMPLATE)
        self.assertEqual(INO_MAIN_TEMPLATE, "void setup() {\n\n}\n\nvoid loop() {\n\n}\n")
        self.assertTrue(inspect_sketch_root(c_sketch)["success"])
        with self.assertRaises(ValueError):
            create_project_scaffold(str(self.parent), "Bad", main_extension=".cpp")

    def test_source_folders_and_markdown_notes(self):
        self.assertEqual(ORGANIZED_FOLDERS, {".h": "src/h", ".hpp": "src/hpp", ".cpp": "src/cpp",
                                             ".c": "src/c", ".s": "src/S"})
        self.assertEqual(SOURCE_FOLDERS, ("src", "src/h", "src/hpp", "src/cpp", "src/c", "src/S"))
        self.assertEqual(organized_destination(self.sketch, "boot.S"), self.sketch / "src/S/boot.S")
        self.write("Blink.ino", INO_MAIN)
        self.write("README.md", "# Blink\n")
        self.write("config.hpp", "#pragma once\n")
        self.write("startup.S", "; asm\n")
        organize(self.sketch)
        self.assertTrue((self.sketch / "src/hpp/config.hpp").is_file())
        self.assertTrue((self.sketch / "src/S/startup.S").is_file())
        self.assertTrue((self.sketch / "README.md").is_file())  # Notes stay at the root.

    def test_cloud_names_for_notes_and_assembly(self):
        self.assertEqual(_folder_name("README.md", False), "note~README.md.txt")
        self.assertEqual(folder_entry("note~README.md.txt"), ("README.md", False))
        self.assertEqual(_sketch_path(self.sketch, "note~README.md.txt"), self.sketch / "README.md")
        self.assertEqual(_folder_name("src/S/boot.S", False), "src~S~boot.S.txt")
        self.assertEqual(folder_entry("src~S~boot.S.txt"), ("src/S/boot.S", False))


S_MAIN = "#include <avr/io.h>\n\n.global main\nmain:\n    sbi _SFR_IO_ADDR(DDRB), PB5\nloop:\n    rjmp loop\n"


class PlcMain(_Sketch):
    """PLC sketches: a Standard Arduino sketch whose main is a root .S that exports main."""

    def test_asm_main_detection(self):
        self.assertTrue(defines_asm_main(S_MAIN))
        self.assertTrue(defines_asm_main(".globl main\nmain:\n"))
        self.assertTrue(defines_asm_main("  .global setup, main\nmain:\n"))
        self.assertFalse(defines_asm_main("main:\n    ret\n"))  # A label alone is not exported.
        self.assertFalse(defines_asm_main(".global main\n"))  # An export with no label is not a main.
        self.assertFalse(defines_asm_main("; .global main\n// main:\n/* .global main\nmain: */\n"))
        self.assertFalse(defines_asm_main(".global toggle\ntoggle:\n    ret\n"))
        self.assertTrue(defines_asm_main(S_MAIN_TEMPLATE))
        self.assertTrue(defines_asm_main(S_BLINK_TEMPLATE))

    def test_s_main_named_after_the_folder_opens(self):
        self.write("Blink.S", S_MAIN)
        self.write("toggle.S", ".global toggle\ntoggle:\n    ret\n")
        result = inspect_sketch_root(self.sketch)
        self.assertTrue(result["success"], result)
        self.assertEqual(Path(result["source"]).name, "Blink.S")
        self.assertEqual(main_kind("Blink.S"), "plc")
        moves = organize(self.sketch)
        self.assertEqual([(old.name, new.relative_to(self.sketch).as_posix()) for old, new in moves],
                         [("toggle.S", "src/S/toggle.S")])
        self.assertTrue((self.sketch / "Blink.S").is_file())

    def test_lowercase_s_main_asks_for_uppercase(self):
        self.write("Blink.s", S_MAIN)
        result = inspect_sketch_root(self.sketch)
        self.assertFalse(result["success"])
        self.assertIn("uppercase .S", result["error"])

    def test_ino_and_s_mains_are_a_duplicate(self):
        self.write("Blink.ino", INO_MAIN)
        self.write("Blink.S", S_MAIN)
        result = inspect_sketch_root(self.sketch)
        self.assertEqual(result["duplicate_main"], ["Blink.ino", "Blink.S"])
        self.write("Blink.c", C_MAIN)
        self.assertEqual(len(inspect_sketch_root(self.sketch)["duplicate_main"]), 3)

    def test_plc_scaffold(self):
        sketch = create_project_scaffold(str(self.parent), "Plc", main_extension=".S")
        self.assertEqual(sorted(p.name for p in sketch.iterdir()), ["Plc.S"])
        self.assertEqual((sketch / "Plc.S").read_text(), S_MAIN_TEMPLATE)
        self.assertTrue(inspect_sketch_root(sketch)["success"])

    def test_plc_ghost_sketch_saves_with_its_s_main(self):
        from unittest import mock
        import main.core.ghost_sketch as ghost
        with mock.patch.object(ghost, "_ghost_store_root", return_value=self.parent / "ghosts"):
            project = ghost.create_ghost_project_path(main_extension=".S")
            self.assertTrue(ghost.ghost_project_unchanged(project))
            destination, renames = ghost.plan_ghost_save(project, self.parent, "Saved")
            self.assertEqual(destination, self.parent / "Saved")
            self.assertEqual(renames, {"GhostSketch.S": "Saved.S"})
            (project / "GhostSketch.ino").write_text(INO_MAIN, encoding="utf-8")
            with self.assertRaises(ValueError) as raised:
                ghost.plan_ghost_save(project, self.parent, "Saved")
            self.assertIn("Keep one main sketch", str(raised.exception))

    def test_arduino_c_ghost_sketch_starts_from_a_c_main_and_saves_with_it(self):
        from unittest import mock
        import main.core.ghost_sketch as ghost
        from main.core.project_scaffold import C_MAIN_TEMPLATE
        with mock.patch.object(ghost, "_ghost_store_root", return_value=self.parent / "ghosts"):
            project = ghost.create_ghost_project_path(main_extension=".c")
            self.assertEqual((project / "GhostSketch.c").read_text(encoding="utf-8"), C_MAIN_TEMPLATE)
            self.assertFalse((project / "GhostSketch.ino").exists())
            self.assertTrue(ghost.ghost_project_unchanged(project))
            destination, renames = ghost.plan_ghost_save(project, self.parent, "Saved")
            self.assertEqual(renames, {"GhostSketch.c": "Saved.c"})
            (project / "GhostSketch.c").write_text(C_MAIN_TEMPLATE + "\n", encoding="utf-8")
            self.assertFalse(ghost.ghost_project_unchanged(project))


if __name__ == "__main__":
    unittest.main()
