#!/usr/bin/env python3
"""Exercise the shipped Qt sidebar with owned sketches and a loopback MCU."""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QTextCursor, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QLabel, QLineEdit, QTabWidget, QTreeWidget,
)
from shiboken6 import isValid

from direct.verify_runtime import PreviewBackend
from main.core import board_catalog, config, file_utils
from main.core.theme import Theme
from main.qt.main_window import MCUMainWindow
from main.qt.signals import signals
from main.qt.sketch_tools.boards import board_choice, reference_choice, reference_header
from main.qt.sketch_tools.browser import register_preview_scheme
from main.qt.sketch_tools.panel import _SketchReader
from main.qt.sketch_tools.parts import sketch_diagram
from main.qt.sketch_tools.public_catalog import read_public_catalog
from main.qt.sketch_tools.serial_links import find_links
from main.qt.sketch_tools.source import extract_pages
from main.qt.sketch_tools.wiring_dialogs import GroundSocketsDialog, open_schematic_guide, open_wiring_notice
from src.modules.application_sources import is_application_source
from src.modules.sketch_tool_assets import ASSET_FILES


UNO = {"platform": "atmelavr", "board": "uno", "framework": "arduino", "frameworks": ["arduino"], "pio_resolved": True}
S3 = {"platform": "espressif32", "board": "esp32-s3-devkitc-1", "framework": "arduino", "frameworks": ["arduino"]}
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

    def test_esp32_diagrams_use_documented_headers_only_for_named_boards(self):
        self.main_source.write_text(ESP32_LED, encoding="utf-8")
        _, analysis, _ = _SketchReader().read(self.project, {}, str(self.main_source))
        generic = board_choice("ESP32 Dev Module", ESP32)
        self.assertIsNone(generic.pinout)
        diagram = sketch_diagram(analysis.references, generic)
        board = diagram["parts"][0]
        self.assertEqual(board["type"], "esp32-board")
        self.assertEqual(board["caption"], "Logical GPIO layout")
        pin = diagram["connections"][0][0].split(":")[1]
        self.assertEqual(board["pinLabels"][pin], "GPIO 21")
        self.assertEqual(diagram["grounds"][0]["source"], "mcu:GND")
        for info in (
            {"platform": "espressif32", "arduino_board_id": "esp32"},
            {"backend": "arduino-cli", "arduino_fqbn": "esp32:esp32:esp32"},
        ):
            self.assertEqual(board_choice("ESP32 Dev Module", info).target, generic.target)

        for model, count, row, left_ground, right_ground in (
            ("esp32-devkitc-v4", 38, 6, 14, 7),
            ("esp32-c6-devkitc-1", 32, 7, 15, 12),
        ):
            with self.subTest(model=model):
                choice = reference_choice(("espressif32", model))
                self.assertIsNotNone(choice)
                diagram = sketch_diagram(analysis.references, choice)
                board, led = diagram["parts"]
                self.assertEqual(board["type"], "esp32-board")
                self.assertEqual(len(board["pins"]), count)
                right = [pin for pin in board["pins"] if board["pinSides"][pin] == "right"]
                self.assertEqual(diagram["connections"], [[f"mcu:{right[row - 1]}", f"{led['id']}:A"]])
                self.assertEqual(board["pinNumbers"][right[row - 1]], 21)
                self.assertEqual(diagram["grounds"][0]["source"], f"mcu:gnd-left-{left_ground}")
                rerouted = sketch_diagram(analysis.references, choice, {led["id"]: f"gnd-right-{right_ground}"})
                self.assertEqual(rerouted["grounds"][0]["source"], f"mcu:gnd-right-{right_ground}")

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
        self.assertEqual(diagram["parts"][0]["type"], "wokwi-arduino-uno")
        self.assertEqual(len(diagram["connections"]), 2)
        self.assertEqual(list(diagram["series"].values()), [1000.0])
        self.assertEqual({item["type"] for item in diagram["parts"][1:]}, {"chip-terminal-block"})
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

    def test_link_recognition_preserves_serial_text_and_requires_http(self):
        content = "📡 192.168.42.1/control, https://espressif.com/. www.arduino.cc. board.local:8080"
        links = list(find_links(content))
        self.assertEqual([link.opens_viewer for link in links], [True, False, False, True])
        self.assertEqual(content[links[0].start:links[0].end], "192.168.42.1/control")
        self.assertEqual(list(find_links("file:///tmp/board.html https://user@board.local ftp://x.com 3.14")), [])
        self.assertEqual(list(find_links("http://127.0.0.1:1234/")), [])
        self.assertTrue(list(find_links("http://127.0.0.1:1234/", ("http", "127.0.0.1", 1234)))[0].opens_viewer)
        self.assertEqual(extract_pages('const char* H = "<b>" "HTML</b>";', "sketch.ino")[0].markup, "<b>HTML</b>")


class _SketchBackend(PreviewBackend):
    def __init__(self, root, source):
        super().__init__()
        self.sketch_dir_path = root
        self.active_file_path = str(source)
        self.current_board = "Arduino Uno R3"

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
        until(self.panel.isVisible, "A device link should open HTML Preview after the sketch is checked")
        self.assertEqual(self.window._controls_bar.btn_ai.text(), "Hide Workbench")
        self.assertEqual(self.panel.viewer.address.text(), "http://192.168.4.1/control")
        self.assertIs(self.panel.currentWidget(), self.panel.viewer)
        self.assistant.ensure_started.assert_not_called()
        self.assertEqual([self.panel.tabBar().accessibleTabName(i) for i in range(3)],
                         ["AI Assistant", "HTML Preview", "Schematic"])
        self.assertEqual(self.panel.tabBar().accessibleName(), "Workbench")
        until(lambda: self.panel.isTabEnabled(2), "GPIO tab never enabled")
        viewer = self.panel.viewer
        self._check_narrow_controls(viewer, viewer.preview_button, viewer.live_button, viewer.address,
                                    viewer.page_picker, viewer._reload_button)
        self.window._editor_panel.bridge.snapshot_buffer(str(self.main_source), "void setup() {}")
        until(lambda: not self.panel.isTabEnabled(2), "Removing the pin configuration kept Schematic active")
        bar = self.panel.tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(2).center())
        prompt = next(dialog for dialog in self.window.findChildren(QDialog) if dialog.isVisible())
        self.assertEqual(prompt.windowTitle(), "No GPIO configured")
        self._check_fixed_dialog(prompt)
        prompt.close()
        self.panel.setCurrentWidget(self.assistant)
        self.assertTrue(self.assistant.isVisible())
        self.assertFalse(self.panel.viewer.isVisible())
        self.assertFalse(self.panel.isTabEnabled(1))
        self.assistant.ensure_started.assert_called_once()

    def test_html_preview_prompts_and_tracks_unsaved_html(self):
        self.main_source.write_text(PINS, encoding="utf-8")
        self.window.toggle_ai_panel(True)
        self.assertFalse(self.panel.isTabEnabled(1))
        bar = self.panel.tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
        prompt = until(lambda: next((dialog for dialog in self.window.findChildren(QDialog) if dialog.isVisible()), None),
                       "Clicking HTML Preview should explain the missing HTML")
        self.assertEqual(prompt.windowTitle(), "No HTML found")
        self._check_fixed_dialog(prompt)
        self.assertEqual(prompt.findChild(QDialogButtonBox).standardButtons(), QDialogButtonBox.StandardButton.Ok)
        self.assertEqual(len(prompt.findChild(QDialogButtonBox).buttons()), 1)
        self.assertTrue(self.panel.isTabEnabled(2))
        prompt.close()
        bridge = self.window._editor_panel.bridge
        bridge.snapshot_buffer(str(self.main_source), SOURCE)
        until(lambda: self.panel.isTabEnabled(1), "Unsaved HTML should enable the tab")
        self.panel.setCurrentWidget(self.panel.viewer)
        until(lambda: self.panel.viewer.preview is not None, "Unsaved HTML did not render")
        self.window.toggle_ai_panel(False)
        bridge.snapshot_buffer(str(self.main_source), PINS)
        self.window.toggle_ai_panel(True)
        self.assertIsNone(self.panel.viewer.preview, "Reopening the sidebar must wait for the current sketch")
        until(lambda: not self.panel.isTabEnabled(1), "Removing the HTML should disable the tab")
        self.assertIs(self.panel.currentWidget(), self.panel.wiring)
        self.assertIsNone(self.panel.viewer.preview)

    def test_both_tabs_follow_all_files_in_a_split_sketch(self):
        header = self.project / "Header.h"
        function = self.project / "Function.cpp"
        header_source = SPLIT_HEADER + 'static const char HELP[] = "<main>Help</main>";\n'
        self.main_source.write_text(SPLIT_INO, encoding="utf-8")
        header.write_text(header_source, encoding="utf-8")
        function.write_text(SPLIT_CPP, encoding="utf-8")
        self.window.toggle_ai_panel(True)
        until(lambda: self.panel.isTabEnabled(1) and self.panel.isTabEnabled(2),
              "Both Workbench tabs should find their code in the split sketch")
        viewer, wiring = self.panel.viewer, self.panel.wiring
        self.panel.setCurrentWidget(viewer)
        self.assertEqual(viewer.page_picker.currentText(), "DASHBOARD · Function.cpp")
        self.assertIn("Dashboard", viewer._rendered)
        self.assertEqual(viewer.page_picker.itemText(1), "HELP · Header.h")
        self.assertIsNone(wiring._drawing_data, "An inactive schematic must not build a diagram")
        self.panel.setCurrentWidget(wiring)
        self.assertEqual(wiring._drawing_data["connections"][0][0], "mcu:13")
        first_surface = wiring.surface
        reference = next(
            item for index in range(wiring.references.topLevelItemCount())
            if "pinMode" in (item := wiring.references.topLevelItem(index)).text(0)
        )
        editor = self.window._editor_panel
        with patch.object(editor, "goto_line") as go_to:
            wiring.references.itemActivated.emit(reference, 0)
            go_to.assert_called_once_with(str(function), 4)

        self.panel.setCurrentWidget(viewer)
        self.assertIsNone(wiring.surface, "An inactive schematic must release its renderer")
        until(lambda: not isValid(first_surface), "The inactive renderer is still alive")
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
        until(lambda: not self.panel.isTabEnabled(1) and not self.panel.isTabEnabled(2),
              "Removing the last HTML and pin configuration should disable both tabs")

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
        self.assertIsNone(wiring.surface)
        bar = self.panel.tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(2).center())
        notice = self.panel._tool_notice
        self.assertTrue(notice.isVisible())
        self.assertEqual(notice.windowTitle(), "No board selected")
        self._check_fixed_dialog(notice)
        instructions = notice.findChild(QLabel)
        self.assertIn("In Controls, click the Board field", instructions.text())
        self.assertIn("Select Board", instructions.text())
        self.assertIn("pinMode()", instructions.text())
        self.assertIn("Open Workbench and select Schematic", instructions.text())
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
        self.assertIsNone(wiring.surface)
        guide.close()

        select_board("ESP32-S3")
        self.assertTrue(self.panel.isTabEnabled(2))
        self.assertIsNone(wiring.surface)
        self.panel.setCurrentWidget(wiring)
        surface = until(lambda: wiring.surface, "The selected board should allow the schematic to open")
        alternate = until(lambda: wiring.board_picker.findText("Arduino Uno R3") + 1,
                          "The diagram's board overrides never became available") - 1
        wiring.board_picker.setCurrentIndex(alternate)
        self.assertEqual(wiring.board.target, ("atmelavr", "uno"))
        select_board("")
        self.assertIs(self.panel.currentWidget(), self.panel.viewer)
        self.assertFalse(self.panel.isTabEnabled(2))
        self.assertFalse(wiring.active)
        self.assertFalse(wiring.save_button.isEnabled())
        self.assertIsNone(wiring._drawing_data)
        self.assertIsNone(wiring.surface)
        self.panel.setCurrentWidget(wiring)
        self.assertIs(self.panel.currentWidget(), self.panel.viewer)
        until(lambda: not isValid(surface), "The schematic renderer should close when its board is cleared")

        select_board("Arduino Uno R3")
        self.assertTrue(self.panel.isTabEnabled(2))
        self.panel.setCurrentWidget(wiring)
        self.assertIsNotNone(wiring.surface)

    def _open_schematic(self):
        self.window.toggle_ai_panel(True)
        self.window._h_splitter.setSizes([570, 485])
        until(lambda: self.panel.isTabEnabled(2), "Sketch pins were not recognized")
        self.panel.setCurrentWidget(self.panel.wiring)
        wiring = self.panel.wiring
        until(lambda: wiring.surface is not None, "The schematic surface never opened")
        surface = wiring.surface
        until(lambda: javascript(surface, "typeof exportWiringPng === 'function'"), "The wiring renderer did not finish")
        return wiring, surface

    def test_per_device_ground_wire_hover_crossings_and_control_wheel(self):
        wiring, surface = self._open_schematic()
        led = next(part for part in wiring._drawing_data["parts"] if part["label"] == "LED")
        wiring.ground_button.click()
        dialog = wiring.findChild(GroundSocketsDialog)
        self._check_fixed_dialog(dialog)
        picker = dialog.pickers[led["id"]]
        picker.setCurrentIndex(picker.findData("GND.2"))
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        until(lambda: javascript(surface, "document.querySelector('#viewport')?.dataset.groundSockets") == "mcu:GND.1,mcu:GND.2",
              "The components did not get separate ground routes")
        self.assertEqual(wiring._drawing_data["grounds"][1]["sinks"], [f"{led['id']}:K"])
        hovered = ""
        for step in (6, 10, 14):
            javascript(surface, f"""
              (() => {{
                const viewport = document.querySelector('#viewport');
                const endpoint = {json.dumps(led['id'] + ':A')};
                const rect = document.querySelector('[data-endpoint="' + endpoint + '"]').getBoundingClientRect();
                const scale = new DOMMatrixReadOnly(getComputedStyle(document.querySelector('#parts')).transform).a;
                window.pointerSampled = false;
                viewport.dispatchEvent(new PointerEvent('pointermove', {{
                  clientX: rect.x + rect.width / 2 - {step} * scale, clientY: rect.y + rect.height / 2,
                  pointerType: 'mouse'
                }}));
                requestAnimationFrame(() => {{ window.pointerSampled = true; }});
              }})()
            """)
            until(lambda: javascript(surface, "pointerSampled"), "The hover frame was never sampled")
            hovered = javascript(surface, "document.querySelector('#wire-tooltip:not([hidden])')?.textContent ?? ''")
            if hovered:
                break
        self.assertEqual(hovered, "GPIO 13")
        self.assertEqual(javascript(surface, """
          (() => {
            const across = {net: 'signal', x1: 0, y1: 20, x2: 90, y2: 20};
            const vertical = {net: 'other', x1: 30, y1: 0, x2: 30, y2: 40};
            const junction = {net: 'signal', x1: 60, y1: 0, x2: 60, y2: 40};
            return JSON.stringify(SchematicRoutes.crosses([across, vertical, junction]).get(across));
          })()
        """), '[{"x":30,"radius":6,"direction":-1}]')
        transform = "getComputedStyle(document.querySelector('#parts')).transform"
        control_width = "document.querySelector('#more').getBoundingClientRect().width"
        fitted, width = javascript(surface, transform), javascript(surface, control_width)
        receiver = surface.focusProxy() or surface
        position = receiver.mapFrom(surface, QPoint(surface.width() // 2, surface.height() // 2))
        wheel = QWheelEvent(QPointF(position), QPointF(receiver.mapToGlobal(position)), QPoint(), QPoint(0, -120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        QCoreApplication.sendEvent(receiver, wheel)
        until(lambda: javascript(surface, "document.querySelector('#less').disabled"), "Ctrl+wheel missed the drawing")
        self.assertNotEqual(javascript(surface, transform), fitted)
        self.assertEqual(javascript(surface, control_width), width)
        self.assertEqual(surface.zoomFactor(), 1.0)

    def test_schematic_png_board_follow_theme_and_dialogs(self):
        wiring, surface = self._open_schematic()
        self.assertEqual(javascript(surface, "document.querySelector('#viewport').dataset.resistors"), "1 kΩ")
        self.assertTrue(javascript(surface, "Boolean(document.querySelector('wokwi-arduino-uno'))"))
        self.assertEqual(javascript(surface, "getComputedStyle(document.body).userSelect"), "none")
        self.assertTrue(javascript(surface, "document.querySelector('#less').click(); document.querySelector('#less').disabled"))
        pictures = self.root / "Pictures" / "MCU Flasher Snapshots"
        with patch("main.qt.sketch_tools.wiring._snapshots_directory", return_value=pictures):
            wiring.save_button.click()
            self.panel.setCurrentWidget(self.panel.viewer)
            pngs = until(lambda: list(pictures.glob("*.png")), "Save diagram did not export the PNG")
        self.assertIsNone(wiring.surface, "The export must release the hidden renderer when it finishes")
        self.assertEqual(pngs[0].read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.panel.setCurrentWidget(wiring)
        surface = wiring.surface
        until(lambda: wiring.board_picker.count() > 1500, "Public boards did not populate")
        self.backend.current_board = "ESP32-S3"
        signals.board_selected.emit({"board_name": self.backend.current_board})
        self.assertEqual(wiring.board.target, ("espressif32", "esp32-s3-devkitc-1"))
        self.assertEqual(wiring.board_picker.currentIndex(), 0)
        public_row = next(index for index in range(1, wiring.board_picker.count())
                          if wiring.board_picker.itemData(index).target == ("espressif32", "esp32-c3-devkitm-1"))
        wiring.board_picker.setCurrentIndex(public_row)
        self.assertTrue(wiring.board.public)
        self.assertEqual(self.backend.current_board, "ESP32-S3")
        wiring.board_picker.setCurrentIndex(0)
        signals.theme_changed.emit("solarized_dark")
        until(lambda: javascript(surface, "document.documentElement.dataset.theme === 'solarized_dark' && "
                                 "typeof exportWiringPng === 'function'"),
              "The schematic did not follow the workspace theme")
        self.assertTrue(javascript(surface, "!customElements.get('wokwi-arduino-uno')"))
        QTest.qWait(100)
        capture(self.window, "workspace-schematic")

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
                                    wiring.board_picker, wiring.ground_button, wiring.beta_tag)

    def test_esp32_wires_reach_the_sockets_on_each_rendered_pcb(self):
        self.main_source.write_text(ESP32_LED, encoding="utf-8")
        self.backend.current_board = "ESP32 Dev Module"
        signals.board_selected.emit({"board_name": self.backend.current_board})
        wiring, surface = self._open_schematic()
        until(lambda: wiring.board_picker.count() > 1500, "The offline board picker did not populate")

        def check_pcb(layout, pad_count):
            until(lambda: javascript(surface, f"""
                (() => {{
                  const board = document.querySelector('.esp32-board');
                  return board?.dataset.layout === {json.dumps(layout)}
                    && board.querySelectorAll('[data-board-pad]').length === {pad_count}
                    && typeof exportWiringPng === 'function';
                }})()
            """), f"The {layout} ESP32 board with {pad_count} sockets did not render")
            diagram = wiring._drawing_data
            endpoints = [diagram["connections"][0][0], diagram["grounds"][0]["source"]]
            self.assertTrue(javascript(surface, f"""
                (() => {{
                  const canvas = document.querySelector('#wires');
                  if (canvas.previousElementSibling.id !== 'parts' || canvas.nextElementSibling.id !== 'pins')
                    return false;
                  return {json.dumps(endpoints)}.every(endpoint => {{
                    const name = endpoint.split(':')[1];
                    const pad = document.querySelector('[data-board-pad="' + name + '"]').getBoundingClientRect();
                    const mark = document.querySelector('[data-endpoint="' + endpoint + '"][data-connected="true"]')
                      .getBoundingClientRect();
                    return Math.abs(pad.x + pad.width / 2 - mark.x - mark.width / 2) < .5
                      && Math.abs(pad.y + pad.height / 2 - mark.y - mark.height / 2) < .5;
                  }});
                }})()
            """))
            self.assertEqual(javascript(surface, "document.querySelector('#viewport').dataset.wireCount"), "2")
            self.assertEqual(javascript(surface, "document.querySelector('#viewport').dataset.resistors"), "1 kΩ")

        check_pcb("logical", 2)
        self.assertIn("Logical GPIO layout", wiring.caption.text())
        self.assertTrue(javascript(surface, "document.querySelector('.esp32-board').textContent.includes('GPIO 21')"))
        capture(self.window, "esp32-logical")
        for model, pin_count in (("esp32-devkitc-v4", 38), ("esp32-c6-devkitc-1", 32)):
            row = next(index for index in range(1, wiring.board_picker.count())
                       if wiring.board_picker.itemData(index).target == ("espressif32", model))
            self.assertIn(f"{pin_count}-pin", wiring.board_picker.itemText(row))
            wiring.board_picker.setCurrentIndex(row)
            check_pcb("physical", pin_count)
            capture(self.window, f"esp32-{pin_count}-pin")
        self.assertEqual(self.backend.current_board, "ESP32 Dev Module")

        pictures = self.root / "Pictures" / "MCU Flasher Snapshots"
        with patch("main.qt.sketch_tools.wiring._snapshots_directory", return_value=pictures):
            wiring.save_button.click()
            pngs = until(lambda: list(pictures.glob("*.png")), "The ESP32 diagram did not export")
        self.assertEqual(pngs[0].read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        exported = QImage(str(pngs[0])).convertToFormat(QImage.Format.Format_RGBA8888)
        self.assertIn(bytes.fromhex("bfae80ff"), bytes(exported.constBits()), "The PNG should include the PCB's socket rings")

    def test_device_link_requires_html_in_the_current_sketch(self):
        self.window.toggle_ai_panel(True)
        until(lambda: self.panel.isTabEnabled(1), "The first sketch should enable HTML Preview")
        self.panel.setCurrentWidget(self.panel.viewer)
        until(lambda: self.panel.viewer.preview is not None, "The first sketch did not show its HTML")
        self.window.toggle_ai_panel(False)
        self.assistant.ensure_started.reset_mock()

        project = self.root / "PinsOnly"
        project.mkdir()
        source = project / "PinsOnly.ino"
        source.write_text(PINS, encoding="utf-8")
        (project / "standalone.html").write_text("<button>Standalone</button>", encoding="utf-8")
        self.backend.sketch_dir_path = project
        self.backend.active_file_path = str(source)
        self.panel.project_changed({"path": str(project), "active_file": str(source)})
        with patch.object(QDesktopServices, "openUrl", return_value=True) as opened:
            self.window._route_serial_link("http://192.168.4.1/")
            notice = until(lambda: next((dialog for dialog in self.window.findChildren(QDialog)
                                         if dialog.isVisible() and dialog.windowTitle() == "No HTML found"), None),
                           "A device link should report the missing HTML in the current sketch")
            opened.assert_not_called()
        self.assertFalse(self.panel.isVisible())
        self.assertFalse(self.panel.isTabEnabled(1))
        self.assertTrue(self.panel.isTabEnabled(2))
        self.assertEqual(self.panel.viewer.address.text(), "")
        self.assertIsNone(self.panel.viewer.preview)
        self.assertIsNone(self.panel.viewer.live)
        self.assistant.ensure_started.assert_not_called()
        notice.close()

    def test_preview_is_local_and_live_only_contacts_the_selected_origin(self):
        hits = []

        class Device(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<button id='toggle' onclick=\"fetch('/gpio',{method:'POST'}).then(()=>this.textContent='LOW')\">HIGH</button>")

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
        self.panel.viewer.address.setText(address)
        self.window.toggle_ai_panel(True)
        until(lambda: self.panel.isTabEnabled(1), "The sketch did not enable HTML Preview")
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

        viewer.live_button.click()
        until(lambda: viewer.live is not None and viewer.status.text() == "Device controls enabled",
              "The live viewer did not open the loopback MCU")
        live = viewer.live
        javascript(live, "document.querySelector('#toggle').click()")
        until(lambda: "/gpio" in hits, "Live did not perform the user's GPIO action")
        until(lambda: javascript(live, "document.querySelector('#toggle').textContent === 'LOW'"), "Live state did not update")
        self.assertFalse(live.gate.permits(QUrl(f"http://localhost:{server.server_port}/"), navigation=True, main=True))
        self.window._editor_panel.bridge.snapshot_buffer(str(self.main_source), PINS)
        until(lambda: not self.panel.isTabEnabled(1), "Removing the sketch HTML should close Live")
        self.assertIsNone(viewer.live)
        self.assertIsNone(viewer.preview)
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
