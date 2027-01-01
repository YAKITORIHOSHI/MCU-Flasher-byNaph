"""C++ sketch layout (src/h, src/cpp) and the + chip's Web Bundle, without a compiler."""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from main.core.file_utils import (get_project_root_source_files, get_sketch_files_fast,  # noqa: E402
                                  organized_destination, project_source_path)
from main.core.sketch_layout import _WEB_FILES, organize, web_bundle  # noqa: E402


class SketchLayout(unittest.TestCase):
    def setUp(self):
        self.sketch = Path(tempfile.mkdtemp(prefix="layout-")) / "LED_WEB"
        self.sketch.mkdir()
        self.addCleanup(shutil.rmtree, self.sketch.parent, True)

    def write(self, name, text):
        (self.sketch / name).write_bytes(text.encode("utf-8"))

    def test_headers_and_sources_move_and_every_include_follows(self):
        self.write("LED_WEB.ino", '#include <WiFi.h>\r\n#include "LED_WEB.h"\r\n#include "config.hpp"\r\nvoid setup(){}\r\nvoid loop(){}\r\n')
        self.write("LED_WEB.h", '#pragma once\n#include "pins.h"\n#include "config.hpp"\nvoid led();\n')
        self.write("pins.h", "#pragma once\n#define LED_PIN 2\n")
        self.write("LED_WEB.cpp", '#include "LED_WEB.h"\n#include <Arduino.h>\nvoid led(){ pinMode(LED_PIN, OUTPUT); }\n')
        self.write("config.hpp", "#pragma once\n")
        moved = organize(self.sketch)
        self.assertEqual(sorted(new.relative_to(self.sketch).as_posix() for _old, new in moved),
                         ["src/cpp/LED_WEB.cpp", "src/h/LED_WEB.h", "src/h/pins.h", "src/hpp/config.hpp"])
        ino = (self.sketch / "LED_WEB.ino").read_bytes().decode()
        self.assertIn('#include "src/h/LED_WEB.h"\r\n', ino)
        self.assertIn('#include "src/hpp/config.hpp"\r\n', ino)
        self.assertIn("#include <WiFi.h>", ino)
        header = (self.sketch / "src/h/LED_WEB.h").read_text()
        self.assertIn('#include "pins.h"', header)
        self.assertIn('#include "../hpp/config.hpp"', header)
        self.assertIn('#include "../h/LED_WEB.h"', (self.sketch / "src/cpp/LED_WEB.cpp").read_text())
        self.assertEqual(organize(self.sketch), [])
        self.assertFalse((self.sketch / "data").exists(), "data/ appears only from the + chip")
        names = sorted(path.name for path in get_sketch_files_fast(self.sketch))
        self.assertEqual(names, ["LED_WEB.cpp", "LED_WEB.h", "LED_WEB.ino", "config.hpp", "pins.h"])
        staged = sorted(path.relative_to(self.sketch).as_posix()
                        for path in get_project_root_source_files(self.sketch, (".ino", ".cpp", ".h", ".hpp")))
        self.assertIn("src/cpp/LED_WEB.cpp", staged)
        self.assertIsNotNone(project_source_path(self.sketch / "src/h/pins.h", self.sketch))
        self.assertIsNone(project_source_path(self.sketch / "src/h/LED_WEB.ino", self.sketch))
        self.assertIsNone(project_source_path(self.sketch / "src/other/x.h", self.sketch))
        self.assertEqual(organized_destination(self.sketch, "new.cpp"), self.sketch / "src/cpp/new.cpp")
        self.assertEqual(organized_destination(self.sketch, "notes.txt"), self.sketch / "notes.txt")

    def test_c_files_added_by_hand_anywhere_in_src_are_sketch_files(self):
        self.write("LED_WEB.ino", '#include "src/extra.h"\nvoid setup(){}\nvoid loop(){}\n')
        for name in ("src/extra.h", "src/h/util.hpp", "src/cpp/driver.c", "src/other/deep.h", "src/notes.md"):
            (self.sketch / name).parent.mkdir(parents=True, exist_ok=True)
            self.write(name, "// by hand\n")
        listed = sorted(path.relative_to(self.sketch).as_posix() for path in get_sketch_files_fast(self.sketch))
        self.assertEqual(listed, ["LED_WEB.ino", "src/cpp/driver.c", "src/extra.h", "src/h/util.hpp"])
        staged = sorted(path.relative_to(self.sketch).as_posix()
                        for path in get_project_root_source_files(self.sketch, (".ino", ".cpp", ".c", ".h", ".hpp")))
        self.assertEqual(staged, listed, "What the editor lists is what a build stages")
        for name in ("src/extra.h", "src/h/util.hpp", "src/cpp/driver.c"):
            self.assertIsNotNone(project_source_path(self.sketch / name, self.sketch), name)
        self.assertIsNone(project_source_path(self.sketch / "src/notes.md", self.sketch))
        self.assertEqual(organize(self.sketch), [], "Files already in src stay where the user put them")

    def test_a_taken_destination_keeps_the_root_file(self):
        (self.sketch / "src/h").mkdir(parents=True)
        self.write("src/h/LED.h", "// organized\n")
        self.write("LED.h", "// root\n")
        self.assertEqual(organize(self.sketch), [])
        self.assertEqual((self.sketch / "LED.h").read_text(), "// root\n")

    def test_a_second_copy_with_the_same_bytes_becomes_one_file(self):
        # An earlier Cloud pull left LED_WEB.h beside the src/h/LED_WEB.h that opening the sketch had made.
        self.write("LED_WEB.ino", '#include "LED_WEB.h"\nvoid setup(){}\nvoid loop(){}\n')
        self.write("LED_WEB.h", "#pragma once\n")
        (self.sketch / "src/h").mkdir(parents=True)
        (self.sketch / "src/h/LED_WEB.h").write_bytes(b"#pragma once\n")
        organize(self.sketch)
        self.assertFalse((self.sketch / "LED_WEB.h").exists())
        self.assertEqual((self.sketch / "src/h/LED_WEB.h").read_bytes(), b"#pragma once\n")
        self.assertIn('#include "src/h/LED_WEB.h"', (self.sketch / "LED_WEB.ino").read_text())

    def test_web_bundle_creates_data_files_listed_for_editing(self):
        self.write("LED_WEB.ino", "void setup(){}\nvoid loop(){}\n")
        created = web_bundle(self.sketch)
        self.assertEqual([path.name for path in created], ["index.html", "style.css", "app.js"])
        self.assertIn("<title>LED_WEB</title>", (self.sketch / "data/index.html").read_text())
        (self.sketch / "data/app.js").write_text("// mine\n")
        self.assertEqual(web_bundle(self.sketch), [])
        self.assertEqual((self.sketch / "data/app.js").read_text(), "// mine\n")
        listed = sorted(path.name for path in get_sketch_files_fast(self.sketch, {".ino", ".html", ".css", ".js"}))
        self.assertEqual(listed, ["LED_WEB.ino", "app.js", "index.html", "style.css"])
        self.assertIsNotNone(project_source_path(self.sketch / "data/style.css", self.sketch))
        self.assertIsNone(project_source_path(self.sketch / "data/LED_WEB.ino", self.sketch))
        # The welcome page is whole offline: a board in access-point mode and Preview load nothing else.
        pages = {name: text.replace("{name}", "LED_WEB") for name, text in _WEB_FILES.items()}
        self.assertNotRegex("".join(pages.values()), r"https?://|@import|url\((?!#)")
        self.assertLess(sum(len(text.encode()) for text in pages.values()), 24 * 1024, "Small boards store and serve it")
        # The Android app writes the same three files.
        kotlin = (ROOT / "MCU_Flasher_APK/app/src/main/kotlin/com/platformio/mcuflasher/sketches/SketchLayout.kt")
        templates = re.findall(r'const val (WEB_\w+) = """(.*?)"""', kotlin.read_text(encoding="utf-8"), re.DOTALL)
        self.assertEqual(dict(templates), dict(zip(("WEB_INDEX", "WEB_STYLE", "WEB_SCRIPT"), _WEB_FILES.values())))
        # A build's sources never include web files.
        self.assertEqual([path.name for path in get_sketch_files_fast(self.sketch)], ["LED_WEB.ino"])


if __name__ == "__main__":
    unittest.main()
