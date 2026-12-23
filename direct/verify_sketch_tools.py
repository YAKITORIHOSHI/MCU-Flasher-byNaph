#!/usr/bin/env python3
"""Exercise the shipped Qt sidebar with owned sketches and a loopback MCU."""
from __future__ import annotations

import argparse
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QPainter, QTextCursor, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QLabel, QLineEdit, QMessageBox, QPushButton, QTabWidget,
    QTreeWidget,
)
from shiboken6 import isValid

from direct.verify_runtime import PreviewBackend
from main.core import board_catalog, config, file_utils
from main.core.theme import Theme
from main.qt.main_window import MCUMainWindow
from main.qt.signals import signals
from main.qt.sketch_tools.boards import board_choice, reference_header
from main.qt.sketch_tools.browser import register_preview_scheme
from main.qt.sketch_tools.panel import _SketchReader
from main.qt.sketch_tools.parts import sketch_diagram
from main.qt.sketch_tools.public_catalog import read_public_catalog
from main.qt.sketch_tools.serial_links import find_links, parse_address
from main.qt.sketch_tools.source import extract_pages
from main.qt.sketch_tools.wiring_art import paint_component
from main.qt.sketch_tools.wiring_dialogs import GroundSocketsDialog, open_schematic_guide, open_wiring_notice
from main.qt.sketch_tools.wiring_model import analyze_project_gpio, gpio_references
from main.qt.sketch_tools.wiring_scene import WiringScene
from src.modules.application_sources import is_application_source
from src.modules.sketch_tool_assets import ASSET_FILES


UNO = {"platform": "atmelavr", "board": "uno", "framework": "arduino", "frameworks": ["arduino"], "pio_resolved": True}
S3 = {"platform": "espressif32", "board": "esp32-s3-devkitc-1", "framework": "arduino", "frameworks": ["arduino"]}
S3_FQBN = {"backend": "arduino-cli", "arduino_fqbn": "esp32:esp32:esp32s3"}
ESP32 = {"platform": "espressif32", "board": "esp32dev", "framework": "arduino"}
ESP32_LED = (
    "#define LED_PIN 21 //<start-%LED%OUTPUT%RESISTOR#1000%-end>\n"
    "void setup() { pinMode(LED_PIN, OUTPUT); }\n"
    "void loop() {}\n"
)
PINS = (
    "#define INDICATOR 13 //<start-%LED%OUTPUT%RESISTOR#1000%-end>\n"
    "#define SOUND 4 //<start-%BUZZER%OUTPUT%-end>\n"
)
SOURCE = PINS + 'const char* PAGE = R"HTML(<main><button>Hello</button></main>)HTML";\n'
SPLIT_INO = '#include "Header.h"\nvoid setup() { configurePins(); }\nvoid loop() {}\n'
SPLIT_HEADER = (
    "#pragma once\n"
    "constexpr int INDICATOR = 13; //<start-%LED%OUTPUT%RESISTOR#1000%-end>\n"
    "void configurePins();\n"
)
SPLIT_CPP = (
    '#include <Arduino.h>\n#include "Header.h"\n'
    'const char DASHBOARD[] = R"HTML(<main><button>Dashboard</button></main>)HTML";\n'
    "void configurePins() { pinMode(INDICATOR, OUTPUT); }\n"
)
CAPTURES = None


def until(predicate, detail, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        result = predicate()
        if result:
            return result
        QTest.qWait(15)
    raise AssertionError(detail)


def javascript(surface, expression):
    result = []
    surface.browser_page.runJavaScript(expression, result.append)
    until(lambda: len(result), "The web page did not reply")
    return result[0]


def capture(widget, name):
    if CAPTURES is not None:
        QApplication.processEvents()
        assert widget.grab().save(str(CAPTURES / f"{name}.png"))


class OwnedSketch(unittest.TestCase):
    def setUp(self):
        audit = ROOT / "temp/audit/sketch-tools"
        audit.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=audit)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "PreviewSketch"
        self.project.mkdir()
        self.main_source = self.project / "PreviewSketch.ino"
        self.main_source.write_text(SOURCE, encoding="utf-8")

class SourceChecks(OwnedSketch):
    def test_assets_and_boards_are_available_without_packages(self):
        for path in ASSET_FILES:
            self.assertTrue((ROOT / path).is_file(), path)
            self.assertTrue(is_application_source(path.as_posix()), path)
        records = read_public_catalog()
        self.assertGreater(len(records), 1500)
        for platform, board in (("atmelavr", "uno"), ("espressif32", "esp32-s3-devkitc-1"),
                                ("espressif32", "esp32-c3-devkitm-1"), ("renesas-ra", "uno_r4_wifi")):
            self.assertTrue(any((row["platform"], row["id"]) == (platform, board) for row in records))
        self.assertTrue(board_choice("S3", S3).pinout)

    def test_both_languages_draw_the_same_generic_espressif_board(self):
        from main.core.micropython_backend import board_info
        pairs = (
            ("ESP32 Dev Module", {"platform": "espressif32", "board": "esp32dev", "arduino_board_id": "esp32"},
             "ESP32 / WROOM"),
            # The catalog resolves these Arduino rows to other PlatformIO boards (or none).
            ("ESP32S3 Dev Module", {"platform": "espressif32", "board": "esp32-s3-devkitm-1",
                                    "arduino_board_id": "esp32s3", "mcu": "esp32s3"}, "ESP32-S3"),
            ("ESP32S3 Dev Module Octal (WROOM2)", {"platform": "espressif32", "board": "",
                                                   "arduino_board_id": "esp32s3-octal", "mcu": "esp32s3"}, "ESP32-S3"),
            ("ESP32C3 Dev Module", {"platform": "espressif32", "board": "rymcu-esp32-c3-devkitm-1",
                                    "arduino_board_id": "esp32c3", "mcu": "esp32c3"}, "ESP32-C3"),
            ("ESP32C6 Dev Module", {"platform": "espressif32", "board": "", "arduino_board_id": "esp32c6"}, "ESP32-C6"),
        )
        for arduino, info, micropython in pairs:
            with self.subTest(board=arduino):
                one, other = board_choice(arduino, info), board_choice(micropython, board_info(micropython))
                self.assertEqual((one.target, one.pin_count, one.esp_model), (other.target, other.pin_count, other.esp_model))
                self.assertIsNotNone(one.esp_model)
        self.assertTrue(board_choice(*pairs[2][:2]).octal)
        self.assertFalse(board_choice(*pairs[1][:2]).octal)

    def test_the_s3_boards_own_neopixel_is_drawn_on_the_board(self):
        s3 = board_choice("ESP32S3 Dev Module", {"platform": "espressif32", "arduino_board_id": "esp32s3"})
        octal = board_choice("ESP32S3 Dev Module Octal (WROOM2)",
                             {"platform": "espressif32", "arduino_board_id": "esp32s3-octal"})
        sources = {
            "Blink.ino": "void setup() { pinMode(LED_BUILTIN, OUTPUT); }\n"
                         "void loop() { digitalWrite(LED_BUILTIN, HIGH); }\n",
            "Rgb.ino": "void setup() {}\nvoid loop() { rgbLedWrite(RGB_BUILTIN, 0, 0, 64); }\n",
            "Strip.ino": "#include <Adafruit_NeoPixel.h>\nAdafruit_NeoPixel strip(1, 48, NEO_GRB + NEO_KHZ800);\n"
                         "void setup() { strip.begin(); }\nvoid loop() {}\n",
            "main.py": "from machine import Pin\nimport neopixel\nled = neopixel.NeoPixel(Pin(38), 1)\n",
        }
        for name, text in sources.items():
            with self.subTest(sketch=name):
                references = gpio_references(text, name)
                self.assertTrue(references, name)
                drawing = sketch_diagram(references, s3)
                board = drawing["parts"][0]
                self.assertTrue(board["rgbLedLit"])
                self.assertEqual(len(drawing["parts"]), 1, "No external NeoPixel or LED for the board's own")
                self.assertEqual(drawing["connections"], [])
        # An external strip on another pin is still a part with its wire.
        external = gpio_references("void loop() { neopixelWrite(5, 255, 0, 0); }\n", "Strip.ino")
        drawing = sketch_diagram(external, s3)
        self.assertEqual([part["type"] for part in drawing["parts"]], ["esp32-board", "wokwi-neopixel"])
        self.assertNotIn("rgbLedLit", drawing["parts"][0])
        # On the Octal WROOM-2 board the LED is on GPIO38; RGB_BUILTIN (GPIO48) gets a warning.
        rgb = gpio_references(sources["Rgb.ino"], "Rgb.ino")
        self.assertTrue(any("GPIO38" in warning for warning in sketch_diagram(rgb, octal)["warnings"]))
        right_pin = gpio_references("void loop() { rgbLedWrite(38, 0, 0, 64); }\n", "Rgb.ino")
        self.assertFalse(any("1.8 V" in warning for warning in sketch_diagram(right_pin, octal)["warnings"]))
        self.assertEqual(sketch_diagram(right_pin, octal)["parts"][0]["rgbLedPin"], "GPIO38")
        surface = QImage(260, 360, QImage.Format.Format_RGB32)
        surface.fill(Qt.GlobalColor.black)
        scene = WiringScene(sketch_diagram(rgb, s3))
        with QPainter(surface) as painter:
            from main.qt.sketch_tools.wiring_theme import drawing_theme
            scene.paint(painter, drawing_theme("light"), scene.board.rect)

    def test_esp32_diagrams_use_documented_headers_only_for_named_boards(self):
        self.main_source.write_text(ESP32_LED, encoding="utf-8")
        _, analysis, _ = _SketchReader().read(self.project, {}, str(self.main_source))
        generic = board_choice("ESP32 Dev Module", ESP32)
        self.assertIsNone(generic.pinout)
        diagram = sketch_diagram(analysis.references, generic)
        board = diagram["parts"][0]
        self.assertEqual(board["type"], "esp32-board")
        self.assertTrue(board["logical"])
        pin = diagram["connections"][0][0].split(":")[1]
        self.assertEqual(board["pinLabels"][pin], "GPIO 21")
        self.assertEqual(diagram["grounds"][0]["source"], "mcu:GND")
        for info in (
            {"platform": "espressif32", "arduino_board_id": "esp32"},
            {"backend": "arduino-cli", "arduino_fqbn": "esp32:esp32:esp32"},
        ):
            self.assertEqual(board_choice("ESP32 Dev Module", info).target, generic.target)

        # The default ground is the lowest on the header facing the parts; any other socket can be chosen.
        for model, count, row, left_ground, right_ground in (
            (replace(generic, pin_count=38), 38, 6, 14, 7),
            (replace(board_choice("ESP32S3 Dev Module", S3_FQBN), pin_count=44), 44, 18, 22, 22),
            (board_choice("ESP32-C6", {"platform": "espressif32", "board": "esp32-c6-devkitc-1"}),
             32, 7, 15, 15),
        ):
            with self.subTest(model=model.label):
                self.assertIsNotNone(model.pinout)
                diagram = sketch_diagram(analysis.references, model)
                board, led = diagram["parts"]
                self.assertEqual(board["type"], "esp32-board")
                self.assertEqual(len(board["pins"]), count)
                right = [pin for pin in board["pins"] if board["pinSides"][pin] == "right"]
                self.assertEqual(diagram["connections"], [[f"mcu:{right[row - 1]}", f"{led['id']}:A"]])
                self.assertEqual(board["pinNumbers"][right[row - 1]], 21)
                self.assertEqual(diagram["grounds"][0]["source"], f"mcu:gnd-right-{right_ground}")
                left_pin = next(pin for pin in board["pins"]
                                if board["pinSides"][pin] == "left" and pin in board["pinNumbers"])
                _, facing, _ = _SketchReader().read(self.project, {str(self.main_source): (
                    f"#define LED_PIN {board['pinNumbers'][left_pin]} //<start-%LED%OUTPUT%-end>\n")}, "")
                self.assertEqual(sketch_diagram(facing.references, model)["grounds"][0]["source"],
                                 f"mcu:gnd-left-{left_ground}", "A part on the left header uses that header's ground")
                rerouted = sketch_diagram(analysis.references, model, {led["id"]: f"gnd-left-{left_ground}"})
                self.assertEqual(rerouted["grounds"][0]["source"], f"mcu:gnd-left-{left_ground}")
        for model, count in ((generic, 32), (board_choice("ESP32-S3", S3), 36)):
            model = replace(model, pin_count=count)
            self.assertIsNone(model.pinout)
            drawing = sketch_diagram(analysis.references, model)
            self.assertEqual(drawing["parts"][0]["headerCount"], count)
            self.assertTrue(drawing["parts"][0]["logical"])
            self.assertEqual(drawing["grounds"][0]["source"], "mcu:GND")

            snapshot = "\n".join(f"#define SIGNAL_{pin} {pin} //<start-%LED%OUTPUT%-end>" for pin in range(22))
            _, pins, _ = _SketchReader().read(self.project, {str(self.main_source): snapshot}, "")
            populated = sketch_diagram(pins.references, model)
            scene = WiringScene(populated)
            self.assertEqual(len(populated["connections"]), 22)
            self.assertEqual(len(scene.board.pads), 23)
            self.assertEqual(sum(pad.side == "right" for pad in scene.board.pads.values()), count // 2)
            self.assertEqual(scene.board.pads["GND"].side, "right")

    def test_literals_and_wiring_follow_current_sketch_source_and_unsaved_text(self):
        (self.project / "example.txt").write_text('PAGE = """<button>Text preview</button>"""', encoding="utf-8")
        (self.project / "notes.py").write_text("PAGE = '''<main>Python preview</main>'''", encoding="utf-8")
        (self.project / "example.html").write_text("<b>Standalone</b>", encoding="utf-8")
        buffer = SOURCE.replace("Hello", "Unsaved")
        pages, analysis, notice = _SketchReader().read(self.project, {str(self.main_source): buffer}, str(self.main_source))
        self.assertEqual([path.name for path, _ in pages], [self.main_source.name, "example.txt", "notes.py"])
        self.assertIn("Unsaved", pages[0][1].markup)
        self.assertEqual(notice, "")
        self.assertIn("Hello", self.main_source.read_text(encoding="utf-8"))
        diagram = sketch_diagram(analysis.references, board_choice("Uno", UNO))
        self.assertEqual(diagram["parts"][0]["type"], "uno-board")
        self.assertEqual(len(diagram["connections"]), 2)
        self.assertEqual(list(diagram["series"].values()), [1000.0])
        self.assertEqual({item["type"] for item in diagram["parts"][1:]}, {"LED", "BUZZER"})
        self.assertEqual(len(diagram["grounds"][0]["sinks"]), 2)
        reroute = {diagram["parts"][1]["id"]: "GND.2"}
        self.assertEqual(len(sketch_diagram(analysis.references, board_choice("Uno", UNO), reroute)["grounds"]), 2)

    def test_pin_resolution_across_headers_and_independent_cpp_files(self):
        self.main_source.write_text(SPLIT_INO, encoding="utf-8")
        (self.project / "Header.h").write_text(
            '#pragma once\n#include "Pins.hpp"\nextern const int AUX_PIN;\nvoid configurePins();\n',
            encoding="utf-8",
        )
        pins = self.project / "Pins.hpp"
        pins.write_text(
            SPLIT_HEADER.replace("void configurePins();", "constexpr int SENSOR = A0;"),
            encoding="utf-8",
        )
        function = self.project / "Function.cpp"
        function.write_text(
            SPLIT_CPP + "void configureAux() { pinMode(SENSOR, INPUT); pinMode(AUX_PIN, OUTPUT); }\n",
            encoding="utf-8",
        )
        other = self.project / "Other.cpp"
        other.write_text(
            "#include <DHT.h>\nstatic constexpr int INDICATOR = 7;\nextern const int AUX_PIN = 6;\n"
            "DHT sensor(INDICATOR, DHT22);\n",
            encoding="utf-8",
        )

        pages, analysis, _ = _SketchReader().read(self.project, {}, str(function))
        self.assertEqual([path for path, _ in pages], [function])
        refs = {(ref.path, ref.argument): ref for ref in analysis.references}
        self.assertEqual(refs[function, "INDICATOR"].number, 13)
        self.assertEqual(refs[other, "INDICATOR"].number, 7)
        self.assertEqual(refs[other, "INDICATOR"].part.name, "DHT22 sensor")
        self.assertEqual(refs[function, "AUX_PIN"].number, 6)
        self.assertEqual(refs[pins, "13"].declaration, "INDICATOR")
        self.assertEqual(reference_header(refs[function, "SENSOR"], board_choice("Uno", UNO).pinout).label, "A0")

    def test_opening_project_through_alias_preserves_unsaved_source_text(self):
        alias = self.root / "Alias"
        try:
            alias.symlink_to(self.project, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("Directory symlinks are unavailable on this host")
        function = self.project / "Function.cpp"
        function.write_text(SPLIT_CPP, encoding="utf-8")
        self.main_source.write_text(SPLIT_INO, encoding="utf-8")
        updated = SPLIT_CPP.replace("Dashboard", "Unsaved dashboard")
        pages, _, _ = _SketchReader().read(alias, {str(function.resolve()): updated}, str(alias / function.name))
        self.assertEqual([path for path, _ in pages], [alias / function.name])
        self.assertIn("Unsaved dashboard", pages[0][1].markup)
        self.assertEqual(function.read_text(encoding="utf-8"), SPLIT_CPP)

    def test_web_bundle_pages_preview_with_their_own_stylesheets_and_scripts(self):
        from main.core.sketch_layout import web_bundle
        web_bundle(self.project)
        data = self.project / "data"
        (data / "settings.html").write_text('<!doctype html><html><head><script src="/app.js" defer></script>'
                                            '<link rel="icon" href="logo.png"></head><body><p id="status">'
                                            '</p></body></html>', encoding="utf-8")
        unsaved = (data / "style.css").read_text(encoding="utf-8") + "main { color: teal; }\n"
        pages, _, _ = _SketchReader().read(self.project, {str(data / "style.css"): unsaved}, "")
        markup = {path.name: page.markup for path, page in pages if path.parent == data}
        self.assertEqual(sorted(markup), ["index.html", "settings.html"], "Each data/ page, and no other data/ file")
        index = markup["index.html"]
        self.assertIn("main { color: teal; }", index, "The stylesheet goes inline, unsaved text included")
        self.assertIn('fetch("/api/led", { method })', index, "So does the script")
        self.assertNotIn('src="app.js"', index)
        self.assertNotIn('href="style.css"', index)
        settings = markup["settings.html"]
        self.assertLess(settings.index('<p id="status">'), settings.index("<script defer>"),
                        "A deferred script still runs after the page it reads")
        self.assertIn('<link rel="icon" href="logo.png">', settings, "Files Preview cannot inline stay as written")

    def test_link_recognition_preserves_serial_text_and_requires_http(self):
        content = "📡 192.168.42.1/control, https://espressif.com/. www.arduino.cc. board.local:8080"
        links = list(find_links(content))
        self.assertEqual([link.opens_viewer for link in links], [True, False, False, False])
        self.assertEqual(content[links[0].start:links[0].end], "192.168.42.1/control")
        self.assertEqual(list(find_links("file:///tmp/board.html https://user@board.local ftp://x.com 3.14")), [])
        self.assertEqual(list(find_links("http://127.0.0.1:1234/")), [])
        for url in ("192.168.4.1:8080/control", "172.16.0.2", "10.0.0.1", "[fdca::1]:8080", "[::ffff:10.0.0.1]"):
            self.assertTrue(parse_address(url).device_ip, url)
        for url in ("127.0.0.1:1234", "8.8.8.8", "arduino.cc", "board.local", "[fe80::1]"):
            self.assertFalse(parse_address(url).device_ip, url)
        self.assertIsNone(parse_address("255.255.255.255"))
        self.assertEqual(extract_pages('const char* H = "<b>" "HTML</b>";', "sketch.ino")[0].markup, "<b>HTML</b>")
        # Command usage text names tags but closes none: it is not a page.
        self.assertEqual(extract_pages('sendBack(src, "ERR usage: RGB <r> <g> <b>  (each 0-255)");\n'
                                       'Serial.println("<p>Temp ");', "sketch.ino"), [])

    def test_requested_component_art_is_present_and_distinct(self):
        kinds = (
            "RESISTOR", "DIODE", "SCHOTTKY_DIODE", "ZENER_DIODE", "BIDIRECTIONAL_TVS_DIODE", "PHOTODIODE",
            "LASER_DIODE", "CERAMIC_CAPACITOR", "ELECTROLYTIC_CAPACITOR", "FILM_CAPACITOR",
            "DHT11", "DHT22", "HC_SR04", "SOUND_SENSOR", "SOIL_MOISTURE", "WATER_SENSOR",
            "DIP_SWITCH", "PUSH_BUTTON", "JOYSTICK", "LCD_I2C", "FUSE", "TRANSISTOR", "RELAY",
            "RFID_READER", "POTENTIOMETER", "TWO_WAY_SWITCH", "INDUCTOR", "LED",
        )
        self.main_source.write_text("".join(f"#define PART_{i} {i} //<start-%{kind}%OUTPUT%-end>\n"
                                           for i, kind in enumerate(kinds)), encoding="utf-8")
        _, analysis, _ = _SketchReader().read(self.project, {}, str(self.main_source))
        diagram = sketch_diagram(analysis.references, None)
        self.assertEqual({part["type"] for part in diagram["parts"][1:]}, set(kinds))
        images = set()
        for part in diagram["parts"][1:]:
            image = QImage(72, 44, QImage.Format.Format_RGB32)
            image.fill(0xffeeeeee)
            with QPainter(image) as painter:
                paint_component(painter, QRectF(0, 0, 72, 44), part["type"], part["style"])
            pixels = bytes(image.constBits())
            self.assertNotIn(pixels, images, part["type"])
            images.add(pixels)

    def test_dense_schematic_routes_keep_wires_and_art_separate(self):
        self.main_source.write_text("".join(
            f"#define SIGNAL_{i} {i % 20} //<start-%LED%OUTPUT%RESISTOR#330%-end>\n" for i in range(36)
        ), encoding="utf-8")
        _, analysis, _ = _SketchReader().read(self.project, {}, str(self.main_source))
        uno = board_choice("Arduino Uno R3", UNO)
        parts = sketch_diagram(analysis.references, uno)["parts"][1:]
        assigned = {part["id"]: f"GND.{i % 3 + 1}" for i, part in enumerate(parts)}
        dense = sketch_diagram(analysis.references, uno, assigned)
        self.main_source.write_text("".join(
            f"#define SIGNAL_{pin} {pin} //<start-%OLED%OUTPUT%ID#oled{i // 2}%PIN#S{i % 2}%-end>\n"
            for i, pin in enumerate((23, 32, 22, 33, 34, 35, 21, 19, 25, 26, 18, 5))), encoding="utf-8")
        _, analysis, _ = _SketchReader().read(self.project, {}, str(self.main_source))
        headers = sketch_diagram(analysis.references, replace(board_choice("ESP32 Dev Module", ESP32), pin_count=38))
        for diagram, both_sides in ((dense, False), (dense, True), (headers, False), (headers, True)):
            with self.subTest(board=diagram["parts"][0]["label"], both_sides=both_sides):
                scene = WiringScene(diagram, both_sides=both_sides)
                self.assertEqual(len(scene.resistors), len(diagram["series"]))
                self.assertFalse(scene.bridges.isEmpty())
                self._check_routes(scene)
                board = scene.board.rect
                self.assertEqual(any(part.rect.right() < board.left() for part in scene.parts), both_sides)
                for net, targets in scene.nets.items():
                    # Walk the net from its board pin, through any series resistor, to every terminal.
                    lines = [(wire.start, wire.end) for wire in scene.segments if wire.net == net]
                    lines += [((x - 18, y), (x + 18, y)) for x, y, _, owner, _ in scene.resistors if owner == net]
                    part, pad = scene.endpoints[net]
                    reached = [((part.rect.left() + pad.x, part.rect.top() + pad.y),) * 2]
                    for line in reached:
                        joined = [other for other in lines if any(
                            min(a[0], b[0]) <= x <= max(a[0], b[0]) and min(a[1], b[1]) <= y <= max(a[1], b[1])
                            for (a, b), ends in ((line, other), (other, line)) for x, y in ends)]
                        reached += joined
                        lines = [other for other in lines if other not in joined]
                    ends = {end for line in reached for end in line}
                    for target in targets:
                        part, pad = scene.endpoints[target]
                        self.assertIn((part.rect.left() + pad.x, part.rect.top() + pad.y), ends, (net, target))

    def _check_routes(self, scene):
        """No two nets share a line, and no wire runs through a part."""
        tracks = {}
        for wire in scene.segments:
            axis = int(wire.start[0] != wire.end[0])
            fixed = wire.start[axis]
            start, end = sorted((wire.start[1 - axis], wire.end[1 - axis]))
            for low, high, net in tracks.get((axis, fixed), ()):
                if net != wire.net:
                    self.assertLessEqual(min(high, end), max(low, start), (wire, net))
            tracks.setdefault((axis, fixed), []).append((start, end, wire.net))
            for part in scene.parts:
                inside = part.rect.adjusted(11, 11, -11, -11)
                cross_start, cross_end = (inside.left(), inside.right()) if axis else (inside.top(), inside.bottom())
                inner_low, inner_high = (inside.top(), inside.bottom()) if axis else (inside.left(), inside.right())
                if inner_low < fixed < inner_high:
                    self.assertLessEqual(min(cross_end, end), max(cross_start, start), (wire, part.data["label"]))

    def test_wire_colors_read_on_every_theme(self):
        from main.core.log_colors import contrast_ratio
        from main.core.theme import Theme
        from main.qt.sketch_tools.wiring_theme import drawing_theme
        for mode in Theme.PALETTES:
            colors = drawing_theme(mode)
            self.assertEqual(len({*colors["wires"], colors["ground"]}), 7, mode)
            for ink in colors["wires"]:
                self.assertGreaterEqual(contrast_ratio(ink, colors["paper"]), 3, (mode, ink))


class _SketchBackend(PreviewBackend):
    def __init__(self, root, source):
        super().__init__()
        self.sketch_dir_path = root
        self.active_file_path = str(source)
        self.current_board = "Arduino Uno R3"
        self.is_ghost_sketch = False

    def get_project_files(self):
        return [{"name": Path(self.active_file_path).name, "path": self.active_file_path,
                 "extension": ".ino", "is_main": True, "is_modified": False}]

    def read_file(self, path):
        return {"success": True, "content": Path(path).read_text(encoding="utf-8")}


class WorkspaceChecks(OwnedSketch):
    def setUp(self):
        super().setUp()
        for module, name, value in (
            (file_utils, "hide_internal_project_metadata", None),
            (config, "_load_raw_config", {"shared": {}, "instances": {}}),
            (config, "_save_raw_config", None), (config, "save_gui_config", None),
            (config, "get_theme_mode", "default"), (config, "focus_project_window", False),
        ):
            self.enterContext(patch.object(module, name, return_value=value))
        old = board_catalog.SUPPORTED_BOARDS.snapshot()[1]
        board_catalog.SUPPORTED_BOARDS.replace({"Arduino Uno R3": UNO, "ESP32-S3": S3, "ESP32 Dev Module": ESP32})
        self.addCleanup(board_catalog.SUPPORTED_BOARDS.replace, old)
        self.backend = _SketchBackend(self.project, self.main_source)
        self.window = MCUMainWindow(self.backend)
        self.addCleanup(self._close_window)
        self.assistant = self.window._ai_panel
        self.assistant.ensure_started = Mock()
        self.panel = self.window._workspace_tools
        self.window.resize(1160, 740)
        self.window.show()
        QApplication.processEvents()
        self.backend.current_board = "Arduino Uno R3"
        signals.board_selected.emit({"board_name": self.backend.current_board})

    def _close_window(self):
        self.backend.is_ghost_sketch = False
        self.backend.modified_files.clear()
        with patch("main.qt.main_window._project_root", self.root):
            self.window.close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.processEvents()

    def _check_narrow_controls(self, pane, *widgets):
        self.window._h_splitter.setSizes([1500, 120])
        QApplication.processEvents()
        self.assertLess(pane.width(), 145)
        for widget in widgets:
            self.assertTrue(widget.isVisible(), widget.accessibleName())
            x = widget.mapTo(pane, QPoint()).x()
            self.assertGreaterEqual(x, 0)
            self.assertLessEqual(x + widget.width(), pane.width(), widget.accessibleName())

    def _check_fixed_dialog(self, dialog):
        self.assertEqual(dialog.minimumSize(), dialog.maximumSize())
        self.assertFalse(dialog.isSizeGripEnabled())
        self.assertFalse(dialog.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint)
        until(lambda: dialog.screen().availableGeometry().contains(dialog.frameGeometry()),
              f"{dialog.windowTitle()} extends outside the monitor")
        size = dialog.size()
        for offset in (QSize(50, 50), QSize(-50, -50)):
            dialog.resize(size + offset)
            self.assertEqual(dialog.size(), size)
        buttons = dialog.findChild(QDialogButtonBox)
        self.assertTrue(dialog.rect().contains(buttons.geometry()))

    def test_actual_sidebar_serial_routes_and_gpio_gate(self):
        from main.qt.sketch_tools.browser import BrowserSurface
        load = patch.object(BrowserSurface, "load").start()  # no fixture contacts a LAN address
        self.addCleanup(patch.stopall)
        self.assertEqual(self.window._controls_bar.btn_ai.text(), "Workbench")
        self.assertFalse(self.panel.isVisible())
        serial = self.window._serial_panel._output
        self.window._bottom_tabs.setCurrentWidget(self.window._serial_panel)
        serial.append_log({"text": "📡 http://192.168.4.1/control  www.arduino.cc", "newline": True, "tag": "normal"})
        until(lambda: "www.arduino.cc" in serial.toPlainText(), "The real serial view did not receive output")
        for text in ("www.arduino.cc", "192.168.4.1"):
            cursor = serial.document().find(text)
            self.assertFalse(cursor.isNull())
            cursor.setPosition(cursor.selectionStart() + 1, QTextCursor.MoveMode.MoveAnchor)
            serial.setTextCursor(cursor)
            with patch.object(QDesktopServices, "openUrl", return_value=True) as opened:
                QTest.keyClick(serial, Qt.Key.Key_Return)
                if text == "www.arduino.cc":
                    self.assertEqual(opened.call_args.args[0].host(), "www.arduino.cc")
                    self.assertFalse(self.panel.isVisible())
                else:
                    opened.assert_not_called()
        until(self.panel.isVisible, "A device link should open View")
        self.assertEqual(self.window._controls_bar.btn_ai.text(), "Hide Workbench")
        self.assertEqual(self.panel.viewer.address.text(), "http://192.168.4.1/control")
        self.assertIs(self.panel.currentWidget(), self.panel.viewer)
        self.assistant.ensure_started.assert_not_called()
        self.assertEqual([self.panel.tabBar().accessibleTabName(i) for i in range(3)],
                         ["AI Assistant", "HTML Preview", "Schematic"])
        self.assertEqual(self.panel.tabBar().accessibleName(), "Workbench")
        until(lambda: self.panel.isTabEnabled(2), "GPIO tab never enabled")
        viewer = self.panel.viewer
        self.assertTrue(viewer.view_button.isChecked())
        self.assertIsNotNone(viewer.live, "Picking a serial address opens its page")
        load.assert_called_once_with(QUrl("http://192.168.4.1/control"))
        self._check_narrow_controls(viewer, viewer.preview_button, viewer.view_button, viewer.address,
                                    viewer.open_button)
        viewer.preview_button.click()
        self.assertFalse(viewer.address.isVisible())
        self._check_narrow_controls(viewer, viewer.page_picker, viewer._reload_button)
        self.window._editor_panel.bridge.snapshot_buffer(str(self.main_source), "void setup() {}")
        until(lambda: not self.panel.isTabEnabled(2), "Removing the pin configuration kept Schematic active")
        bar = self.panel.tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(2).center())
        prompt = until(lambda: self.panel._tool_notice, "Schematic did not ask for a wiring comment")
        self.assertEqual(prompt.windowTitle(), "No wiring comment found")
        self._check_fixed_dialog(prompt)
        prompt.close()
        self.panel.setCurrentWidget(self.assistant)
        self.assertTrue(self.assistant.isVisible())
        self.assertFalse(self.panel.viewer.isVisible())
        self.assertTrue(self.panel.isTabEnabled(1), "The printed board address keeps HTML Preview reachable")
        self.assistant.ensure_started.assert_called_once()

    def test_html_preview_requires_markup_from_the_current_sketch(self):
        self.main_source.write_text(PINS, encoding="utf-8")
        viewer = self.panel.viewer
        bar = self.panel.tabBar()
        self.assertFalse(self.panel.isTabEnabled(1))
        with patch("main.qt.sketch_tools.viewer.BrowserSurface") as start_browser:
            self.window.toggle_ai_panel(True)
            until(lambda: self.panel._applied == self.panel._revision, "The empty sketch was not scanned")
            QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
            self.assertIs(self.panel.currentWidget(), self.assistant)
            self.assertIsNone(self.panel._tool_notice)
            QTest.keyClick(bar, Qt.Key.Key_Right)
            self.assertIs(self.panel.currentWidget(), self.panel.wiring)
        start_browser.assert_not_called()
        self.assertFalse(self.panel.isTabEnabled(1))
        self.assertIn("No HTML", self.panel.tabToolTip(1))
        self.assertTrue(self.panel.isTabEnabled(2))
        bridge = self.window._editor_panel.bridge
        bridge.snapshot_buffer(str(self.main_source), SOURCE)
        until(lambda: self.panel.isTabEnabled(1), "Unsaved HTML did not enable the tab")
        self.assertIsNone(viewer.preview)
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
        until(lambda: viewer.preview is not None, "Unsaved HTML did not render")
        self.window.toggle_ai_panel(False)
        bridge.snapshot_buffer(str(self.main_source), PINS)
        self.window.toggle_ai_panel(True)
        self.assertIsNone(viewer.preview, "Reopening the sidebar must wait for the current sketch")
        until(lambda: not self.panel.isTabEnabled(1), "Removing the last HTML should disable the tab")
        self.assertIs(self.panel.currentWidget(), self.panel.wiring)
        self.assertIsNone(viewer.preview)

    def test_switch_to_a_sketch_without_html_drops_the_previous_preview(self):
        self.window.toggle_ai_panel(True)
        until(lambda: self.panel.isTabEnabled(1), "The original sketch did not enable HTML Preview")
        self.panel.setCurrentWidget(self.panel.viewer)
        preview = until(lambda: self.panel.viewer.preview, "The original preview did not open")

        project = self.root / "PythonSketch"
        project.mkdir()
        source = project / "main.py"
        source.write_text("import micropython\n", encoding="utf-8")
        self.backend.sketch_dir_path = project
        self.backend.active_file_path = str(source)
        self.backend.is_micropython = True
        self.backend.current_board = "ESP32 Dev Module"
        self.panel.project_changed({"path": str(project)})
        self.assertFalse(self.panel.isTabEnabled(1))
        self.assertIsNot(self.panel.currentWidget(), self.panel.viewer)
        until(lambda: not isValid(preview), "The preview for the old project was retained")
        until(lambda: self.panel._applied == self.panel._revision, "The Python sketch was not scanned")
        self.assertFalse(self.panel.isTabEnabled(1))
        bar = self.panel.tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(2).center())
        notice = self.panel._tool_notice
        self.assertIn("# wiring comment", notice.findChild(QLabel).text())
        buttons = notice.findChild(QDialogButtonBox)
        next(button for button in buttons.buttons() if button.text() == "Pin comments").click()
        guide = until(lambda: self.window.findChild(QDialog, "wiring-guide-dialog"),
                      "The GPIO notice did not open the MicroPython guide")
        self.assertIn("MicroPython", guide.windowTitle())
        self.assertEqual(guide.findChild(QTabWidget).currentIndex(), 1)
        capture(guide, "schematic-micropython-pin-comments")
        guide.close()

    def test_both_tabs_follow_all_files_in_a_split_sketch(self):
        header = self.project / "Header.h"
        function = self.project / "Function.cpp"
        header_source = SPLIT_HEADER + 'static const char HELP[] = "<main>Help</main>";\n'
        self.main_source.write_text(SPLIT_INO, encoding="utf-8")
        header.write_text(header_source, encoding="utf-8")
        function.write_text(SPLIT_CPP, encoding="utf-8")
        self.window.toggle_ai_panel(True)
        until(lambda: self.panel._applied == self.panel._revision and self.panel.isTabEnabled(2),
              "Both Workbench tabs should find their code in the split sketch")
        viewer, wiring = self.panel.viewer, self.panel.wiring
        self.panel.setCurrentWidget(viewer)
        self.assertEqual(viewer.page_picker.currentText(), "DASHBOARD · Function.cpp")
        self.assertIn("Dashboard", viewer._rendered)
        self.assertEqual(viewer.page_picker.itemText(1), "HELP · Header.h")
        self.assertIsNone(wiring._drawing_data, "An inactive schematic must not build a diagram")
        self.panel.setCurrentWidget(wiring)
        self.assertEqual(wiring._drawing_data["connections"][0][0], "mcu:13")
        self.assertIsNotNone(wiring.canvas.viewport.scene)
        reference = next(
            item for index in range(wiring.references.topLevelItemCount())
            if "pinMode" in (item := wiring.references.topLevelItem(index)).text(0)
        )
        editor = self.window._editor_panel
        with patch.object(editor, "goto_line") as go_to:
            wiring.references.itemActivated.emit(reference, 0)
            go_to.assert_called_once_with(str(function), 4)

        self.panel.setCurrentWidget(viewer)
        self.assertIsNone(wiring.canvas.viewport.scene, "An inactive schematic must release its drawing")
        editor.bridge.set_active_file(str(header))
        until(lambda: self.panel._applied == self.panel._revision, "The active source change never settled")
        self.assertEqual(viewer.page_picker.currentText(), "DASHBOARD · Function.cpp")
        editor.bridge.snapshot_buffer(str(header), header_source.replace("= 13", "= 8"))
        editor.bridge.snapshot_buffer(str(function), SPLIT_CPP.replace("Dashboard", "Updated dashboard"))
        until(lambda: viewer._rendered and "Updated dashboard" in viewer._rendered,
              "HTML Preview did not reflect the unsaved edit")
        self.panel.setCurrentWidget(wiring)
        self.assertEqual(wiring._drawing_data["connections"][0][0], "mcu:8")
        self.assertEqual(header.read_text(encoding="utf-8"), header_source)
        self.assertEqual(function.read_text(encoding="utf-8"), SPLIT_CPP)

        editor.bridge.snapshot_buffer(str(function), 'void configurePins() {}\n')
        editor.bridge.snapshot_buffer(str(header), "void configurePins();\n")
        until(lambda: not self.panel.isTabEnabled(2), "Removing all GPIO configuration should disable Schematic")
        self.assertIsNone(viewer.preview)
        self.assertFalse(self.panel.isTabEnabled(1))

    def test_preview_reload_reads_before_navigating(self):
        self.window.toggle_ai_panel(True)
        until(lambda: self.panel.isTabEnabled(1), "The sketch did not enable HTML Preview")
        viewer = self.panel.viewer
        self.panel.setCurrentWidget(viewer)
        preview = until(lambda: viewer.preview, "The sketch did not open its preview")
        original_revision = preview.revision
        self.main_source.write_text(SOURCE.replace("Hello", "Reloaded"), encoding="utf-8")
        viewer.reload_current()
        until(lambda: "Reloaded" in (viewer._rendered or ""), "Reload did not read the changed source")
        self.assertEqual(preview.revision, original_revision + 1, "Reload navigated to stale markup first")

    def test_schematic_requires_a_board_selected_in_controls(self):
        def select_board(name):
            self.backend.current_board = name
            signals.board_selected.emit({"board_name": name})

        select_board("")
        self.window.toggle_ai_panel(True)
        until(lambda: self.panel.isTabEnabled(1), "HTML Preview should open without a selected board")
        wiring = self.panel.wiring
        self.assertFalse(self.panel.isTabEnabled(2))
        self.assertEqual(self.panel.tabToolTip(2), "No board selected")
        self.assertIsNone(wiring._drawing_data)
        self.assertIsNone(wiring.canvas.viewport.scene)
        bar = self.panel.tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(2).center())
        notice = self.panel._tool_notice
        self.assertTrue(notice.isVisible())
        self.assertEqual(notice.windowTitle(), "No board selected")
        self._check_fixed_dialog(notice)
        instructions = notice.findChild(QLabel)
        self.assertIn("In Controls, click the Board field", instructions.text())
        self.assertIn("Select Board", instructions.text())
        self.assertGreaterEqual(instructions.height(), instructions.heightForWidth(instructions.width()))
        capture(notice, "schematic-board-instructions")
        buttons = notice.findChild(QDialogButtonBox)
        next(button for button in buttons.buttons() if button.text() == "Instructions").click()
        guide = until(lambda: self.window.findChild(QDialog, "wiring-guide-dialog"),
                      "The instructions button did not open the Schematic guide")
        self.assertFalse(isValid(notice))
        self._check_fixed_dialog(guide)
        self.assertEqual(guide.findChild(QTabWidget).currentIndex(), 0)
        self.assertFalse(self.panel.isTabEnabled(2))
        self.assertIsNone(wiring.canvas.viewport.scene)
        guide.close()

        select_board("ESP32-S3")
        until(lambda: self.panel.isTabEnabled(2), "A selected board and wiring comment should enable Schematic")
        self.assertTrue(self.panel.isTabEnabled(2))
        self.assertIsNone(wiring.canvas.viewport.scene)
        self.panel.setCurrentWidget(wiring)
        self.assertIsNotNone(wiring.canvas.viewport.scene)
        self.assertEqual(wiring.board.target, ("espressif32", "esp32-s3-devkitc-1"))
        select_board("")
        self.assertIs(self.panel.currentWidget(), self.panel.viewer)
        self.assertFalse(self.panel.isTabEnabled(2))
        self.assertFalse(wiring.active)
        self.assertFalse(wiring.save_button.isEnabled())
        self.assertIsNone(wiring._drawing_data)
        self.assertIsNone(wiring.canvas.viewport.scene)
        self.panel.setCurrentWidget(wiring)
        self.assertIs(self.panel.currentWidget(), self.panel.viewer)

        select_board("Arduino Uno R3")
        self.assertTrue(self.panel.isTabEnabled(2))
        self.panel.setCurrentWidget(wiring)
        self.assertIsNotNone(wiring.canvas.viewport.scene)

    def _open_schematic(self):
        self.window.toggle_ai_panel(True)
        self.window._h_splitter.setSizes([570, 485])
        until(lambda: self.panel.isTabEnabled(2), "Sketch pins were not recognized")
        wiring = self.panel.wiring
        with patch("main.qt.sketch_tools.viewer.BrowserSurface", side_effect=AssertionError("Schematic started WebEngine")):
            self.panel.setCurrentWidget(wiring)
            until(lambda: wiring.canvas.viewport.scene, "The native diagram did not open")
        return wiring, wiring.canvas.viewport

    def _hover_wire(self, viewport, wire, label):
        midpoint = (QPointF(*wire.start) + QPointF(*wire.end)) / 2
        QTest.mouseMove(viewport, QPoint(2, 2))
        QTest.mouseMove(viewport, viewport.view_transform().map(midpoint).toPoint())
        card = viewport.findChild(QLabel, "schematic-wire-card")
        until(lambda: card.isVisible() and card.text() == label, f"Hover card did not show {label}")
        self.assertTrue(viewport.rect().contains(card.geometry()))
        self.assertTrue(card.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        return card

    def test_per_device_ground_wire_hover_crossings_and_control_wheel(self):
        wiring, viewport = self._open_schematic()
        led = next(part for part in wiring._drawing_data["parts"] if part["label"] == "LED")
        wiring.ground_button.click()
        dialog = wiring.findChild(GroundSocketsDialog)
        self._check_fixed_dialog(dialog)
        picker = dialog.pickers[led["id"]]
        picker.setCurrentIndex(picker.findData("GND.2"))
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        self.assertEqual(viewport.scene.grounds, {"mcu:GND.2", "mcu:GND.3"}, "Others keep the GND nearest the parts")
        chosen = next(ground for ground in wiring._drawing_data["grounds"] if ground["source"] == "mcu:GND.2")
        self.assertEqual(chosen["sinks"], [f"{led['id']}:K"])
        self.assertFalse(viewport.scene.bridges.isEmpty())
        terminal = f"{led['id']}:A"
        wire = next(wire for wire in viewport.scene.segments if wire.target == terminal)
        card = self._hover_wire(viewport, wire, "GPIO 13")
        self.assertIn("GPIO 13", wiring.canvas.status.text())
        capture(viewport, "schematic-wire-card")
        ground = next(wire for wire in viewport.scene.segments if wire.target == f"{led['id']}:K")
        self._hover_wire(viewport, ground, "GND")
        fitted, width = viewport.view_transform(), wiring.canvas.more_button.width()
        position = QPointF(viewport.width() / 2, viewport.height() / 2)
        wheel = QWheelEvent(position, viewport.mapToGlobal(position), QPoint(), QPoint(0, 120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        QCoreApplication.sendEvent(viewport, wheel)
        self.assertGreater(viewport.view_transform().m11(), fitted.m11())
        self.assertTrue(card.isHidden())
        self.assertEqual(wiring.canvas.more_button.width(), width)
        wiring.canvas.fit_button.click()
        self.assertEqual(viewport.view_transform(), fitted)

    def test_schematic_png_board_follow_theme_and_dialogs(self):
        wiring, viewport = self._open_schematic()
        self.assertEqual(viewport.scene.resistors[0][2], "1 kΩ")
        self.assertEqual(viewport.scene.board.data["type"], "uno-board")
        wiring.canvas.less_button.click()
        self.assertFalse(wiring.canvas.less_button.isEnabled())
        pictures = self.root / "Pictures" / "MCU Flasher Snapshots"
        with patch("main.qt.sketch_tools.wiring._snapshots_directory", return_value=pictures):
            wiring.save_button.click()
            self.panel.setCurrentWidget(self.panel.viewer)
            self.assertIsNone(viewport.scene, "A hidden Schematic must release its drawing even during export")
            pngs = until(lambda: list(pictures.glob("*.png")), "Save diagram did not export the PNG")
        self.assertEqual(pngs[0].read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.panel.setCurrentWidget(wiring)
        self.backend.current_board = "ESP32-S3"
        signals.board_selected.emit({"board_name": self.backend.current_board})
        self.assertEqual(wiring.board.target, ("espressif32", "esp32-s3-devkitc-1"))
        self.assertEqual(wiring.pin_count.currentData(), 44)
        scene = viewport.scene
        signals.theme_changed.emit("solarized_dark")
        self.assertEqual(viewport.colors["mode"], "solarized_dark")
        self.assertIs(viewport.scene, scene)
        capture(self.window, "workspace-schematic")
        signals.theme_changed.emit("light")
        self.assertEqual(viewport.colors["mode"], "light")
        capture(self.window, "workspace-schematic-light")
        # A wide pane spreads the parts around the board, a narrow one stacks them.
        parts = "".join(f"#define PART_{pin} {pin} //<start-%LED%OUTPUT%-end>\n" for pin in (4, 5, 6, 7, 1, 2, 42, 41))
        _, analysis, _ = _SketchReader().read(self.project, {str(self.main_source): parts}, "")
        wiring.set_source(self.main_source, analysis.references)
        tall, wide = wiring._scenes
        viewport.resize(300, 900)
        self.assertIs(viewport.scene, tall)
        viewport.resize(900, 260)
        self.assertIs(viewport.scene, wide)

        dialog = open_wiring_notice(wiring)
        self._check_fixed_dialog(dialog)
        heading = dialog.findChild(QLabel, "wiring-warning-heading")
        self.assertEqual(heading.text(), "Warning")
        capture(dialog, "schematic-warning")
        dialog.close()
        guide = open_schematic_guide(wiring)
        self._check_fixed_dialog(guide)
        tabs = guide.findChild(QTabWidget)
        self.assertEqual([tabs.tabText(index) for index in range(3)], ["Quick start", "Pin comments", "Device types"])
        tabs.setCurrentIndex(1)
        examples = guide.findChild(QComboBox)
        examples.setCurrentText("Two signals on one OLED")
        self.assertTrue(any("OLED_SDA" in label.text() and "OLED_SCL" in label.text() for label in tabs.findChildren(QLabel)))
        capture(guide, "schematic-pin-comments")
        tabs.setCurrentIndex(2)
        filter_box = guide.findChild(QLineEdit)
        catalog = guide.findChild(QTreeWidget)
        filter_box.setText("DHT22")
        self.assertEqual([catalog.topLevelItem(index).text(0) for index in range(catalog.topLevelItemCount())
                          if not catalog.topLevelItem(index).isHidden()], ["DHT22"])
        capture(guide, "schematic-device-reference")
        guide.close()
        self._check_narrow_controls(wiring, wiring.save_button, wiring.warning_button, wiring.help_button,
                                    wiring.pin_count, wiring.ground_button, wiring.beta_tag)

    def test_esp32_wires_reach_the_sockets_on_each_rendered_pcb(self):
        self.main_source.write_text(ESP32_LED, encoding="utf-8")
        self.backend.current_board = "ESP32 Dev Module"
        signals.board_selected.emit({"board_name": self.backend.current_board})
        wiring, viewport = self._open_schematic()

        def check_pcb(logical, count, rgb):
            scene = viewport.scene
            board = scene.board.data
            self.assertEqual(board["logical"], logical)
            self.assertEqual(board["headerCount"], count)
            self.assertEqual(board["rgbLed"], rgb)
            if not logical:
                self.assertEqual(len(scene.board.pads), count)
            else:
                surface = QImage(scene.board.rect.size().toSize(), QImage.Format.Format_RGB32)
                surface.fill(Qt.GlobalColor.black)
                with QPainter(surface) as painter:
                    scene.paint(painter, viewport.colors, scene.board.rect)
                self.assertEqual(surface.pixelColor(119, 94), surface.pixelColor(14, 94),
                                 "The GPIO pads and module must share one painted PCB")
            endpoints = [wiring._drawing_data["connections"][0][0], wiring._drawing_data["grounds"][0]["source"]]
            for endpoint in endpoints:
                part, pad = scene.endpoints[endpoint]
                self.assertIs(part, scene.board)
                start = (part.rect.left() + pad.x, part.rect.top() + pad.y)
                self.assertTrue(any(wire.net == endpoint and wire.start == start for wire in scene.segments))
            self.assertEqual(scene.resistors[0][2], "1 kΩ")
            self.assertIn("Logical GPIO" if logical else "Sketch wiring", wiring.caption.text())

        self.assertEqual(wiring.pin_count.count(), 2)
        check_pcb(True, None, False)
        capture(self.window, "esp32-logical-pcb")
        for count in (32, 38):
            wiring.pin_count.setCurrentIndex(wiring.pin_count.findData(count))
            check_pcb(count == 32, count, False)
            capture(self.window, f"esp32-{count}-pin")
        self.assertEqual(self.backend.current_board, "ESP32 Dev Module")
        self.backend.current_board = "ESP32-S3"
        signals.board_selected.emit({"board_name": self.backend.current_board})
        self.assertEqual(wiring.pin_count.count(), 2)
        for count in (36, 44):
            wiring.pin_count.setCurrentIndex(wiring.pin_count.findData(count))
            check_pcb(count == 36, count, True)
            capture(self.window, f"esp32-s3-{count}-pin")
        self.assertEqual(self.backend.current_board, "ESP32-S3")
        for width in (135, 245, 365, 545):
            splitter = self.window._h_splitter
            splitter.setSizes([max(1, splitter.width() - width), width])
            QApplication.processEvents()
            positions = []
            for control in (wiring.save_button, wiring.ground_button, wiring.pin_count):
                point = control.mapTo(wiring, QPoint())
                self.assertTrue(control.isVisible())
                self.assertLessEqual(point.x() + control.width(), wiring.width())
                positions.append(point)
            self.assertEqual(len({point.y() for point in positions}), 1)
            self.assertEqual([point.x() for point in positions], sorted(point.x() for point in positions))

        pictures = self.root / "Pictures" / "MCU Flasher Snapshots"
        with patch("main.qt.sketch_tools.wiring._snapshots_directory", return_value=pictures):
            wiring.save_button.click()
            pngs = until(lambda: list(pictures.glob("*.png")), "The ESP32 diagram did not export")
        exported = QImage(str(pngs[0])).convertToFormat(QImage.Format.Format_RGBA8888)
        self.assertFalse(exported.isNull())
        self.assertIn(bytes.fromhex("bfae80ff"), bytes(exported.constBits()), "PNG should include the socket rings")

    def test_ghost_schematic_requires_board_and_wiring_comment_in_both_languages(self):
        from main.core import ghost_sketch
        from main.core.sketch_project import ARDUINO, MICROPYTHON

        sketches = (
            (ARDUINO, "GhostSketch.ino", ESP32_LED + SOURCE.splitlines()[-1], 1),
            (MICROPYTHON, "main.py",
             'from machine import Pin\nLED_PIN = 21  #<start-%LED%OUTPUT%RESISTOR#1000%-end>\n'
             'led = Pin(LED_PIN, Pin.OUT)\nPAGE = "<button>Hello</button>"\n', 2),
        )
        with (
            patch.object(ghost_sketch, "_ghost_store_root", return_value=self.root / "ghost"),
            patch.object(ghost_sketch, "ensure_project_venv"),
        ):
            for language, name, contents, pin_line in sketches:
                with self.subTest(language=language):
                    project = ghost_sketch.create_ghost_project_path(language)
                    self.assertTrue(ghost_sketch.is_ghost_project(project))
                    source = project / name
                    original = source.read_text(encoding="utf-8")
                    self.backend.sketch_dir_path = project
                    self.backend.active_file_path = str(source)
                    self.backend.is_ghost_sketch = True
                    self.backend.is_micropython = language == MICROPYTHON
                    self.backend.current_board = ""
                    self.window._on_project_updated({"name": project.name, "path": str(project),
                                                     "preserve_buffers": True})
                    title = "MicroPython Ghost Sketch" if language == MICROPYTHON else "Ghost Sketch"
                    self.assertIn(f"{title} [Unsaved]", self.window.windowTitle())
                    self.assertEqual(self.window._primary_toolbar.lbl_sketch.text(), title)
                    self.panel.project_changed({"path": str(project), "is_ghost": True})
                    self.window.toggle_ai_panel(True)
                    self.assertFalse(self.panel.isTabEnabled(1))
                    wiring = self.panel.wiring
                    editor = self.window._editor_panel
                    editor.bridge.snapshot_buffer(str(source), contents)
                    until(lambda: self.panel.isTabEnabled(1), "HTML Preview should work without a board")
                    current = self.panel.currentWidget()
                    self.assertFalse(self.panel.isTabEnabled(2))
                    self.assertIsNone(wiring.canvas.viewport.scene)
                    bar = self.panel.tabBar()
                    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(2).center())
                    notice = until(lambda: self.panel._tool_notice, "Schematic did not ask for a board")
                    self.assertIs(self.panel.currentWidget(), current)
                    self.assertEqual(notice.windowTitle(), "No board selected")
                    self.assertIn("Select Board", notice.findChild(QLabel).text())
                    next(button for button in notice.findChild(QDialogButtonBox).buttons()
                         if button.text() == "Instructions").click()
                    guide = until(lambda: self.window.findChild(QDialog, "wiring-guide-dialog"),
                                  "The board prompt did not open the guide")
                    tabs = guide.findChild(QTabWidget)
                    self.assertEqual(tabs.currentIndex(), 0)
                    comment = "# wiring comment" if language == MICROPYTHON else "// wiring comment"
                    self.assertTrue(any(comment in label.text() for label in tabs.currentWidget().findChildren(QLabel)))
                    tabs.setCurrentIndex(1)
                    picker = guide.findChild(QComboBox)
                    copy = next(button for button in guide.findChildren(QPushButton) if button.text() == "Copy example")
                    prefix = " # " if language == MICROPYTHON else " //"
                    for index in range(picker.count()):
                        picker.setCurrentIndex(index)
                        copy.click()
                        example = QApplication.clipboard().text()
                        lines = example.splitlines()
                        self.assertTrue(lines and all(f"{prefix}<start-" in line for line in lines))
                        analysis = analyze_project_gpio({source: example})
                        self.assertFalse(analysis.issues)
                        self.assertEqual(len(analysis.references), len(lines))
                        self.assertTrue(all(ref.part and ref.number is not None for ref in analysis.references))
                    guide.close()
                    self.backend.current_board = "ESP32 Dev Module"
                    signals.board_selected.emit({"board_name": self.backend.current_board})
                    self.window._h_splitter.setSizes([570, 485])
                    until(lambda: self.panel.isTabEnabled(2), "Selecting a board did not enable the tagged sketch")
                    self.panel.setCurrentWidget(wiring)
                    viewport = wiring.canvas.viewport
                    until(lambda: viewport.scene, "The unsaved Ghost Sketch has no wiring diagram")
                    self.assertEqual(wiring.board.label, self.backend.current_board)
                    self.assertIn("GPIO 21", wiring._drawing_data["parts"][0]["pinLabels"].values())
                    signal = wiring._drawing_data["connections"][0][1]
                    wire = next(wire for wire in viewport.scene.segments if wire.target == signal)
                    self._hover_wire(viewport, wire, "GPIO 21")
                    capture(viewport, f"schematic-{language}-wire-card")
                    with patch.object(editor, "goto_line") as go_to:
                        wiring.references.itemActivated.emit(wiring.references.topLevelItem(0), 0)
                        go_to.assert_called_once_with(str(source), pin_line)
                    self.assertTrue(self.panel.isTabEnabled(1))
                    self.panel.setCurrentWidget(self.panel.viewer)
                    viewer = self.panel.viewer
                    until(lambda: viewer.preview is not None, "The unsaved Ghost Sketch has no HTML preview")
                    self.assertFalse(viewer.address.isVisible())
                    self.assertIn("Hello", viewer._rendered)
                    without_tag = "\n".join(line.split(" //<start-", 1)[0].split(" #<start-", 1)[0]
                                            for line in contents.splitlines())
                    editor.bridge.snapshot_buffer(str(source), without_tag)
                    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(2).center())
                    notice = until(lambda: self.panel._tool_notice, "Schematic did not ask for a wiring comment")
                    self.assertEqual(notice.windowTitle(), "No wiring comment found")
                    self.assertIs(self.panel.currentWidget(), viewer)
                    self.assertIsNone(viewport.scene)
                    notice.close()
                    self.assertEqual(source.read_text(encoding="utf-8"), original)

    def test_wifi_port_opens_view_and_self_signed_https_asks_first(self):
        from main.qt.signals import signals
        from main.qt.sketch_tools.browser import BrowserSurface
        load = patch.object(BrowserSurface, "load").start()  # no fixture contacts a LAN address
        self.addCleanup(patch.stopall)
        self.main_source.write_text(PINS, encoding="utf-8")
        viewer, address = self.panel.viewer, self.panel.viewer.address
        self.window._controls_bar.btn_ai.click()
        until(lambda: self.panel.isVisible() and self.panel._applied == self.panel._revision,
              "The source scan did not settle")
        self.assertFalse(self.panel.isTabEnabled(1), "Without sketch HTML or a Wi-Fi port, HTML Preview waits")
        for port, expected in (("192.168.1.50", "http://192.168.1.50/"), ("192.168.1.51", "http://192.168.1.51/"),
                               ("192.168.1.51", "http://192.168.1.51/"), ("/dev/ttyUSB0", "http://192.168.1.51/")):
            signals.port_selected.emit({"port": port})
            self.assertEqual(address.text(), expected, "View follows the selected Wi-Fi (OTA) board")
        self.assertEqual(load.call_args_list, [call(QUrl("http://192.168.1.50/")), call(QUrl("http://192.168.1.51/"))],
                         "Each board's page loads once, in the background")
        self.assertFalse(self.panel.isTabEnabled(1), "A USB port closes HTML Preview again")
        signals.port_selected.emit({"port": "192.168.1.51"})
        self.assertTrue(self.panel.isTabEnabled(1), "A Wi-Fi port opens View without sketch HTML")
        self.assertEqual(load.call_count, 2, "The open page stays")
        self.panel.setCurrentIndex(1)
        until(viewer.view_button.isChecked, "View did not replace Preview")
        self.assertFalse(viewer.preview_button.isEnabled(), "Preview is grayed out without sketch HTML")
        self.assertIs(viewer.content.currentWidget(), viewer.live)
        address.clear()
        QTest.keyClicks(address, "http://192.168.1.60/status")
        signals.port_selected.emit({"port": "192.168.1.52"})
        self.assertEqual(address.text(), "http://192.168.1.60/status", "A typed address is never replaced")
        self.assertEqual(load.call_count, 2)

        surface = BrowserSurface(self.window, origin=parse_address("https://192.168.4.1/").origin)
        self.addCleanup(surface.deleteLater)

        def certificate(url, *, overridable=True, click=QMessageBox.StandardButton.Cancel):
            error, shown = Mock(), []
            error.url.return_value = QUrl(url)
            error.isOverridable.return_value = overridable
            error.description.return_value = "The certificate is self-signed"

            def show(box):
                shown.append(box.text())
                box.button(click).click()

            with patch.object(QMessageBox, "open", show):
                surface._certificate_error(error)
            return error, shown

        error, shown = certificate("https://192.168.4.1/", click=QMessageBox.StandardButton.Open)
        error.acceptCertificate.assert_called_once()
        error.rejectCertificate.assert_not_called()
        self.assertIn("192.168.4.1", shown[0])
        error, _ = certificate("https://192.168.4.1/")
        error.rejectCertificate.assert_called_once()
        error.acceptCertificate.assert_not_called()
        for url, overridable in (("https://192.168.4.2/", True), ("https://192.168.4.1/", False)):
            error, shown = certificate(url, overridable=overridable)
            error.rejectCertificate.assert_called_once()
            self.assertEqual(shown, [], "Other hosts and fatal errors are refused without asking")

    def test_device_link_opens_view_without_sketch_html(self):
        from main.qt.sketch_tools.browser import BrowserSurface
        self.main_source.write_text(PINS, encoding="utf-8")
        with patch.object(QDesktopServices, "openUrl", return_value=True) as opened, \
                patch.object(BrowserSurface, "load") as load:
            self.window._route_serial_link("http://192.168.4.1/")
            opened.assert_not_called()
        viewer = self.panel.viewer
        self.assertTrue(self.panel.isVisible())
        self.assertIs(self.panel.currentWidget(), viewer)
        self.assertTrue(viewer.view_button.isChecked())
        self.assertTrue(viewer.address.isVisible())
        self.assertEqual(viewer.address.text(), "http://192.168.4.1/")
        self.assertIsNone(viewer.preview)
        load.assert_called_once_with(QUrl("http://192.168.4.1/"))
        self.assertIs(viewer.content.currentWidget(), viewer.live, "A clicked address loads without pressing Enter")
        self.assertEqual(viewer.status.text(), "Connecting to the device…")
        self.assistant.ensure_started.assert_not_called()
        until(lambda: self.panel._applied == self.panel._revision, "The source scan did not settle")
        self.assertTrue(self.panel.isTabEnabled(1), "The tab of an open device page is enabled too")
        self.assertFalse(viewer.preview_button.isEnabled())
        viewer.preview_button.click()
        self.assertTrue(viewer.view_button.isChecked())
        self.assertTrue(viewer.address.isVisible())
        self.assertEqual(viewer.address.text(), "http://192.168.4.1/")
        with patch.object(QDesktopServices, "openUrl", return_value=True) as opened:
            for text in ("arduino.cc", "http://board.local:8080", "http://127.0.0.1:8080"):
                viewer.address.setText(text)
                QTest.keyClick(viewer.address, Qt.Key.Key_Return)
                self.assertEqual(opened.call_args.args[0], QUrl(parse_address(text).url))
                self.assertIsNone(viewer.live)
            self.assertEqual(opened.call_count, 3)
            viewer.address.setText("http://999.168.0.1")
            viewer.open_button.click()
            self.assertEqual(opened.call_count, 3)
            self.assertEqual(viewer.status.text(), "Invalid address")

    def test_printed_board_address_enables_html_preview_without_loading_it(self):
        from main.qt.sketch_tools.browser import BrowserSurface
        self.main_source.write_text(PINS, encoding="utf-8")
        self.window._controls_bar.btn_ai.click()
        until(lambda: self.panel.isVisible() and self.panel._applied == self.panel._revision,
              "The source scan did not settle")
        self.assertFalse(self.panel.isTabEnabled(1))
        output = self.window._serial_panel._output
        with patch.object(BrowserSurface, "load") as load:
            output.appendPlainText("Gateway lookup failed, retrying")
            self.assertFalse(self.panel.isTabEnabled(1))
            output.appendPlainText("WiFi connected. IP address: 192.168.18.64")
            self.assertTrue(self.panel.isTabEnabled(1), "A printed board address enables HTML Preview")
            self.assertEqual(self.panel.viewer.address.text(), "http://192.168.18.64/")
            load.assert_not_called()  # Nothing on the network is contacted until someone opens it.

    def test_preview_is_local_and_live_only_contacts_the_selected_origin(self):
        hits = []

        class Device(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                if self.path == "/":
                    self.wfile.write(b"<button id='toggle' onclick=\"fetch('/gpio',{method:'POST'}).then(()=>this.textContent='LOW')\">HIGH</button>"
                                     b"<script>setInterval(()=>fetch('/poll',{cache:'no-store'}),150)</script>")

            def do_POST(self):
                hits.append(self.path)
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Device)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

        self.addCleanup(stop)
        address = f"http://127.0.0.1:{server.server_port}/"
        markup = (f'<button onclick="this.textContent=\'Clicked\';parent.postMessage(\'pressed\',\'*\');'
                  f'fetch(\'{address}preview\').catch(()=>parent.postMessage(\'blocked\',\'*\'))">Preview</button>')
        self.window._editor_panel.bridge.snapshot_buffer(
            str(self.main_source), f'const char* PAGE = R"HTML({markup})HTML";')
        self.window.toggle_ai_panel(True)
        until(lambda: self.panel.isTabEnabled(1), "The unsaved HTML did not enable the tab")
        self.panel.setCurrentWidget(self.panel.viewer)
        viewer = self.panel.viewer
        until(lambda: viewer.preview is not None, "The unsaved HTML did not get a preview")
        preview = viewer.preview
        until(lambda: javascript(preview, "Boolean(document.querySelector('iframe'))"), "Preview frame was not rendered")
        javascript(preview, "window.messages=[]; addEventListener('message', event=>messages.push(event.data))")
        target = preview.focusProxy() or preview
        QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=QPoint(31, 18))
        until(lambda: javascript(preview, "messages.includes('pressed') && messages.includes('blocked')"),
              "The preview button did not update locally with device requests blocked")
        self.assertEqual(hits, [])
        capture(self.window, "workspace-preview")

        viewer.view_button.click()
        self.assertFalse(isValid(preview) and preview.isVisible())
        self.assertIsNone(viewer.live)
        viewer.address.setText(address)
        # Promote just the owned loopback server to a device for the transport
        # fixture. The routing checks exercise the production IP rule separately.
        with patch("main.qt.sketch_tools.viewer.parse_address",
                   return_value=replace(parse_address(address), device_ip=True)):
            viewer.open_button.click()
        until(lambda: viewer.live is not None and viewer.status.text() == "Device controls enabled",
              "The live viewer did not open the loopback MCU")
        live = viewer.live
        javascript(live, "document.querySelector('#toggle').click()")
        until(lambda: "/gpio" in hits, "Live did not perform the user's GPIO action")
        until(lambda: javascript(live, "document.querySelector('#toggle').textContent === 'LOW'"), "Live state did not update")
        polls = hits.count("/poll")
        viewer.preview_button.click()
        self.assertIs(viewer.content.currentWidget(), preview, "Preview kept its page while View showed")
        until(lambda: hits.count("/poll") > polls + 2, "The device page stopped refreshing behind Preview")
        viewer.view_button.click()
        self.assertIs(viewer.content.currentWidget(), live, "Preview and back lost the device page")
        self.assertEqual(viewer.status.text(), "Device controls enabled")
        self.assertTrue(javascript(live, "document.querySelector('#toggle').textContent === 'LOW'"),
                        "Preview and back reloaded the device page")
        self.assertEqual(hits.count("/"), 1)
        self.assertFalse(live.gate.permits(QUrl(f"http://localhost:{server.server_port}/"), navigation=True, main=True))
        self.window._editor_panel.bridge.snapshot_buffer(str(self.main_source), PINS)
        until(lambda: self.panel._applied == self.panel._revision, "The new source snapshot did not settle")
        self.assertFalse(self.panel.isTabEnabled(1))
        self.assertFalse(viewer.preview_button.isEnabled())
        self.assertIs(self.panel.currentWidget(), viewer)
        self.assertIs(viewer.live, live, "View should stay independent of the sketch HTML")
        viewer.preview_button.click()
        self.assertIs(viewer.live, live)
        loads = hits.count("/")
        self.panel.setCurrentWidget(self.assistant)
        self.assertIs(viewer.live, live, "A device page keeps its connection across workbench tabs")
        self.assertIsNone(viewer.preview)
        self.panel.setCurrentWidget(viewer)
        self.assertIs(viewer.content.currentWidget(), live)
        self.assertTrue(javascript(live, "document.querySelector('#toggle').textContent === 'LOW'"),
                        "Returning to View reloaded the device page")
        self.assertEqual(hits.count("/"), loads)
        viewer.reset_for_project()
        self.assertIsNone(viewer.live)
        until(lambda: not isValid(live), "The retired Live page was retained")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--render-dir", type=Path)
    options, unittest_args = parser.parse_known_args()
    if options.render_dir:
        CAPTURES = options.render_dir.resolve()
        if not CAPTURES.is_relative_to((ROOT / "temp").resolve()):
            parser.error("Use a render directory under temp/")
        CAPTURES.mkdir(parents=True, exist_ok=True)
    register_preview_scheme()
    app = QApplication(["MCU Flasher sketch tools verification"])
    suite = unittest.main(argv=[sys.argv[0], *unittest_args], verbosity=2, exit=False)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    raise SystemExit(0 if suite.result.wasSuccessful() else 1)
