#!/usr/bin/env python3
"""A library's own dependencies build from local copies, offline, through PlatformIO itself.

Adafruit SSD1306 declares Adafruit BusIO. Compile pins every dependency a collection holds;
PlatformIO asks for one by name before its pin, and the guard links the pinned folder. A
dependency nothing holds fails with a library message, not "prepare it in Bootstrap".
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def library(collection: Path, folder: str, properties: str) -> Path:
    path = collection / folder
    (path / "src").mkdir(parents=True)
    (path / "library.properties").write_text(properties + "\nversion=1.0.0\n", encoding="utf-8")
    (path / "src" / f"{folder}.h").write_text("#pragma once\n", encoding="utf-8")
    return path


class LibraryDependencyChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.libs = self.root / "Libs"
        self.core = self.root / "core-libraries"
        self.display = library(self.libs, "Adafruit_SSD1306-2.5.9",
                               "name=Adafruit SSD1306\ndepends=Adafruit GFX Library, Adafruit BusIO (>=1.0), SPI")
        self.gfx = library(self.libs, "Adafruit_GFX_Library-1.11.9", "name=Adafruit GFX Library\ndepends=Adafruit BusIO")
        self.busio = library(self.libs, "Adafruit_BusIO-1.16.1", "name=Adafruit BusIO")
        library(self.core, "SPI", "name=SPI")

    def tearDown(self):
        self.temp.cleanup()

    def test_closure_pins_local_copies_and_names_what_is_missing(self):
        from src.modules.library_dependencies import closure
        found, missing = closure([self.display], [self.libs], self.core)
        self.assertEqual({self.gfx, self.busio}, set(found))
        self.assertEqual([], missing)
        library(self.libs, "Sensor", "name=Sensor\ndepends=Adafruit Unified Sensor")
        found, missing = closure([self.libs / "Sensor"], [self.libs], self.core)
        self.assertEqual([("Adafruit Unified Sensor", "Sensor")], missing)
        # A copy turned off in Resources does not count.
        disabled = {os.path.normcase(os.path.normpath(str(self.busio)))}
        found, missing = closure([self.display], [self.libs], self.core, disabled)
        self.assertEqual(["Adafruit BusIO"], [name for name, _needed_by in missing])

    def test_platformio_links_a_pinned_dependency_without_its_registry(self):
        from platformio.package.exception import PackageException
        from platformio.package.manager.library import LibraryPackageManager
        from src.modules.offline_runtime import guard_platformio
        # The core's SPI is PlatformIO's own business (is_builtin_lib); this core has none.
        (self.display / "library.properties").write_text(
            "name=Adafruit SSD1306\ndepends=Adafruit GFX Library, Adafruit BusIO\nversion=1.0.0\n", encoding="utf-8")
        project = self.root / "project"
        project.mkdir()
        pins = "\n".join(f"    symlink://{path.as_posix()}" for path in (self.display, self.gfx, self.busio))
        (project / "platformio.ini").write_text(f"[env:mcu_env]\nlib_deps =\n{pins}\n", encoding="utf-8")
        previous = Path.cwd()
        os.environ["PLATFORMIO_CORE_DIR"] = str(self.root / "pio-core")
        os.chdir(project)
        try:
            guard_platformio()
            manager = LibraryPackageManager(str(project / ".pio/libdeps/mcu_env"))
            manager.install(f"symlink://{self.display.as_posix()}")
            linked = {item.metadata.name for item in manager.get_installed()}
            self.assertEqual({"Adafruit SSD1306", "Adafruit GFX Library", "Adafruit BusIO"}, linked)
            orphan = library(self.libs, "Orphan", "name=Orphan\ndepends=Nowhere Library")
            with self.assertRaisesRegex(PackageException, "Library unavailable: Nowhere Library"):
                LibraryPackageManager(str(project / ".pio/libdeps/other")).install(f"symlink://{orphan.as_posix()}")
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    unittest.main(verbosity=2)
