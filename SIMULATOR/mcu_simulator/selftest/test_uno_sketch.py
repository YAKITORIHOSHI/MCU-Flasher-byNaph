"""Verify the Uno board, Servo readout, Sketch colors, and optional Arduino CLI builds."""

import json
import os
import re
import shutil
import sys
import time
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")  # test_editor.py checks Monaco
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPointF, QRectF, QSettings, Qt, qInstallMessageHandler
from PySide6.QtGui import QImage, QPainter, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGroupBox, QLabel, QMessageBox

from gui import schematic, theme
from gui.canvas_items import (PICTURES, make_part_item, UNO_ART, BreadboardItem, CapacitorItem, LcdItem, MultimeterItem, LedItem,
                              ServoItem, TftItem,
                              _breadboard_svg, _lcd_art, _picture_svg, _servo_art)
from gui.circuit_canvas import CircuitScene
from gui.chip_programming import holds, steps
from gui.main_window import MainWindow
from gui.projects import Project, SaveProject, new_project
from gui.panels import PropertyDialog
from gui.sketch_project import BoardSketch, Sketch, SketchFolder
from gui.uno_sketch import EMPTY_SKETCH, _shared_arduino_inputs
from direct.verify_secret_keys import Computer, FakeVault
from main.core import secret_keys
from main.qt.secret_keys_window import SecretKeysWindow
from sim import host
from sim.avr import core, native_core_path
from sim.boards import CHIP_BOARDS
from sim.pinhub import MCU, PinHub
from sim.parts import create_part


BLINK = """void setup() {
    pinMode(LED_BUILTIN, OUTPUT);
}

void loop() {
    digitalWrite(LED_BUILTIN, HIGH);
    delay(500);
    digitalWrite(LED_BUILTIN, LOW);
    delay(500);
}
"""


def save_as(window, parent, name) -> Path:
    """Save a project that has no folder yet, without its question. Returns the folder."""
    with patch.object(SaveProject, "ask", return_value=(str(parent), name)):
        assert window._choose_save_project()
    return window._folder.root


def check_sketch_syntax(window) -> None:
    editor = window.sketch_panel.editor
    toggle = window._theme_toggle
    original_theme, original_source = toggle.mode(), editor.toPlainText()
    source = ('#include <Servo.h>\n/* Sweep\n😀 comment */ void setup() {\n'
              '    if (HIGH) delay(500);\n    Serial.print(R"msg(// part of the string\n'
              'more)msg"); // done\n}')
    editor.setPlainText(source)
    editor.moveCursor(QTextCursor.MoveOperation.End)
    editor.insertPlainText("\n")
    position = editor.textCursor().position()
    samples = (
        (0, "#include", "#5e4c3c", "#65a2d8"),
        (0, "<Servo.h>", "#00494b", "#7fcbcd"),
        (2, "comment", "#515b5d", "#959fa0"),
        (2, "void", "#00565a", "#22b0b5"),
        (3, "if", "#465700", "#c688c1"),
        (3, "delay", "#8f3600", "#f39c12"),
        (3, "500", "#00494b", "#7fcbcd"),
        (5, "more", "#00494b", "#7fcbcd"),
        (5, "// done", "#515b5d", "#959fa0"),
    )
    try:
        for mode in ("default", "light"):
            toggle.set_mode(mode)
            QApplication.processEvents()
            for line, token, light, dark in samples:
                block = editor.document().findBlockByNumber(line)
                prefix = block.text().split(token, 1)[0]
                offset = len(prefix.encode("utf-16-le")) // 2
                run = next(run for run in block.layout().formats() if run.start <= offset < run.start + run.length)
                expected = light if mode == "light" else dark
                assert run.format.foreground().color().name() == expected, (mode, token, expected)
            assert editor.textCursor().position() == position and editor.toPlainText() == source + "\n"
        editor.undo()
        assert editor.toPlainText() == source
    finally:
        toggle.set_mode(original_theme)
        editor.setPlainText(original_source)


def check_servo_picture() -> None:
    """The map draws a servo and its horn, and no words or numbers beside it."""
    servo = create_part("servo", "servo")
    servo.hub = PinHub({})
    servo.hub.live = True
    item, texts = ServoItem(servo), []

    class TextPainter(QPainter):
        def drawText(self, *args):
            texts.append(args)
            return super().drawText(*args)

    pictures = []
    for angle in (0, 90):
        servo.angle = angle
        image = QImage(160, 160, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = TextPainter(image)
        painter.translate(40, 40)
        item.paint(painter, None)
        painter.end()
        pictures.append(image)
    assert not texts and pictures[0] != pictures[1]


def check_property_menus(app) -> None:
    from PySide6.QtWidgets import QComboBox
    from gui.panels import PropertyDialog
    for kind in ("led", "rgbled", "button", "buzzer", "servo", "servo-360", "oled", "lcd"):
        dialog = PropertyDialog(create_part(kind, "fixture"))
        dialog.show()
        app.processEvents()
        try:
            for combo in dialog.findChildren(QComboBox):
                combo.showPopup()
                app.processEvents()
                QTest.qWait(180)
                view = combo.view()
                rows = [view.visualRect(view.model().index(row, 0)) for row in range(combo.count())]
                assert all(row.isValid() and view.viewport().rect().contains(row) for row in rows), (kind, rows)
                assert all(a.bottom() < b.top() for a, b in zip(rows, rows[1:])), (kind, rows)
                QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=rows[-1].center())
                assert combo.currentIndex() == combo.count() - 1 and not view.isVisible(), kind
        finally:
            dialog.close()


def check_board_library(window) -> None:
    from sim.esp32 import ESP_BOARDS

    window.palette.show_category("Boards")
    heading, *cards = window.palette._rows()
    assert heading.text() == "Boards" and len(cards) == len(ESP_BOARDS) + len(CHIP_BOARDS)
    assert all(card.flags() & Qt.ItemFlag.ItemIsEnabled for card in cards), "A second Uno fits too"


def check_board_art(window) -> None:
    assert UNO_ART.is_file()
    board = window.scene.board
    assert board._art is not None

    def render():
        image = QImage(830, 640, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            painter.scale(2, 2)
            board.paint(painter, None)
        finally:
            painter.end()
        return image

    warnings = []
    previous = qInstallMessageHandler(lambda _kind, _context, message: warnings.append(message))
    level = board.lamps["l"]
    try:
        board.set_lamps(l=0)
        off = render()
        board.set_lamps(l=1)
        on = render()
    finally:
        board.set_lamps(l=level)
        qInstallMessageHandler(previous)
    for pad in board.pads():
        x, y = (round(2 * value) for value in pad.pos.toTuple())
        assert board.pad_at(pad.pos) is pad, pad.name
        center = off.pixelColor(x, y)
        assert off.pixelColor(x - 2, y) == center == off.pixelColor(x + 1, y), pad.name
        assert off.pixelColor(x - 5, y) != center != off.pixelColor(x + 4, y), pad.name
    assert not any("render glyph failed" in warning for warning in warnings), warnings
    pcb = off.pixelColor(round(2 * 1410 * board.ART_SCALE), round(2 * 460 * board.ART_SCALE))
    assert pcb.blue() > pcb.green() > pcb.red(), pcb.name()
    assert any(off.pixelColor(x, y).red() > 205
               for x in range(376, 508) for y in range(230, 248)), "Uno lettering was not drawn"
    x, y = round(2 * 1092 * board.ART_SCALE), round(2 * (432 * board.ART_SCALE - 7))
    assert on.pixelColor(x, y).red() > off.pixelColor(x, y).red() + 40, "The L LED glow is misplaced"


def until(window, predicate, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        time.sleep(0.015)
    raise AssertionError(window.sketch_panel.console.toPlainText())


def check_secret_keys(window, root: Path) -> None:
    vault, password = FakeVault(), "sample unlock"
    secret_keys.set_password(vault, password)
    vault.is_authenticated = False
    panel = window.sketch_panel
    button, source = panel.files.secret_button, panel.current_sketch()
    click = lambda widget: QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    assert button.isVisible() and not button.icon().isNull() and button.width() <= 26, "a small key, not a wide button"
    with patch("gui.main_window.cloud_service", return_value=vault):
        click(button)
    keys = window._secret_keys_window
    assert isinstance(keys, SecretKeysWindow) and keys._gate_mode == "enter" and not keys._unlocked
    try:
        keys.password_edit.setText(password)
        click(keys.gate_button)
        assert keys._unlocked and not keys.save_button.isEnabled(), "A sketch without a folder has no Local Keys"
        click(keys.scope_buttons["cloud"])
        assert keys.sign_in_panel.isVisible() and not keys.table.isVisible()
        with patch("main.qt.cloud_sketch_panel.show_cloud_dialog") as sign_in:
            click(keys.sign_in_button)
            sign_in.assert_called_once_with(keys._backend, parent=keys, sign_in_only=True)
        click(keys.scope_buttons["local"])
        keys.close()

        folder = SketchFolder.create(root, "KeyEditor", source)
        panel.set_sketch(folder.sketch(), folder)
        vault.is_authenticated = True
        click(button)
        until(window, lambda: keys._gate_mode == "enter" and not keys._busy, 5)
        assert keys is window._secret_keys_window and not keys._unlocked
        keys.password_edit.setText(password)
        click(keys.gate_button)
        keys.name_edit.setText("SIM_EDITED")
        keys.value_edit.setText("made-up editor value")
        click(keys.save_button)
        assert secret_keys.reveal("local", "SIM_EDITED", folder.root) == "made-up editor value", (keys.status.text(), keys.hint.text())
        click(keys.scope_buttons["cloud"])
        until(window, lambda: not keys._busy, 5)
        assert not keys.sign_in_panel.isVisible() and keys.table.isVisible()
    finally:
        keys.close()
        panel.set_sketch(source)


def check_blink(window) -> None:
    panel = window.sketch_panel
    scene = window.scene
    board = scene.board

    assert window._sketch_pages.isVisible()
    resistor = window._add_part("resistor")
    led_id = window._add_part("led")
    external_led = window.engine.part(led_id)
    drive = scene.wire((MCU, 13), (resistor, "1"))
    load = scene.wire((resistor, "2"), (led_id, "A"))
    ground = scene.wire((led_id, "K"), (MCU, "GND2"))
    assert all((drive, load, ground))
    secret_keys.store("global", "SIM_BLINK_DELAY", "500", type_="int")
    panel.editor.setPlainText(BLINK.replace("delay(500)", "delay(SIM_BLINK_DELAY)"))
    panel.compile_button.click()
    toggle = window._theme_toggle
    original_theme = toggle.mode()
    toggle.set_mode("default")
    until(window, panel.compile_button.isEnabled, 30)
    toggle.set_mode(original_theme)
    assert "Compilation succeeded" in panel.console.toPlainText(), panel.console.toPlainText()
    window._play_btn.click()
    assert window.engine.machine is not None
    transitions = []
    until(window, lambda: board.lamps["l"] == external_led.brightness == 0, 10)
    for level in (1, 0, 1, 0):
        until(window, lambda: board.lamps["l"] == external_led.brightness == level, 10)
        transitions.append(time.monotonic())
        for uid in (drive, load):
            flow = scene.wire_items[uid]._flow
            assert (flow is not None and flow[0] == "+") if level else flow is None, (uid, flow)
        assert scene.wire_items[ground]._flow[0] == "−"
    if Path(core.__file__) == native_core_path():
        intervals = [b - a for a, b in zip(transitions, transitions[1:])]
        assert all(0.36 <= interval <= 0.66 for interval in intervals), intervals
        print("Visible Blink intervals:", ", ".join(f"{interval:.3f}s" for interval in intervals))
    print("Arduino CLI Blink used a typed Secret Key and toggled the Uno's L LED and the wired LED")

    panel.editor.setPlainText("void setup() { invalid_test_function(); }\nvoid loop() {}\n")
    panel.compile_button.click()
    until(window, panel.compile_button.isEnabled, 30)
    assert "invalid_test_function" in panel.console.toPlainText(), panel.console.toPlainText()
    assert window.engine.machine is not None and window.engine.running, "The uploaded code must keep running"
    window._stop_btn.click()
    assert window.scene.editable and window._play_btn.isEnabled()


def render_part(item, background: int) -> QImage:
    image = QImage(320, 240, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(background)
    painter = QPainter(image)
    try:
        painter.translate(45, 45)
        item.draw_body(painter, item.wire_body())
    finally:
        painter.end()
    return image


def lens_light(item) -> int:
    image = render_part(item, 0xFF18242F)
    return sum(image.pixelColor(x, y).lightness() for x in range(57, 89) for y in range(65, 88))


def check_low_duty_glow() -> None:
    for color in ("red", "white", "orange"):
        led = create_part("led", "glow", {"color": color})
        item = LedItem(led)
        centers, halos = [], []
        for level in (0.0, 0.031, 0.112, 1.0):
            led.glow["A"].seen = level
            centers.append([render_part(item, bg).pixelColor(74, 73).lightness()
                            for bg in (0xFF18242F, 0xFFE3EAF4)])
            halos.append(render_part(item, 0).pixelColor(106, 81).alpha())
        for off, low, high, full in zip(*centers):
            assert 10 <= low - off < high - low and high < full, (color, off, low, high, full)
            assert low < 0.60 * full, (color, low, full)
        assert halos[0] == 0 < halos[1] < halos[2] < halos[3], (color, halos)


def check_component_pictures() -> None:
    from gui.canvas_items import DCSupplyItem, ICItem, ModuleItem, PrintedItem, WirelessItem, _component_svg, _drawn
    from sim.parts import CATALOG

    scene = CircuitScene()
    for kind in CATALOG:
        part = create_part(kind, kind)
        assert re.fullmatch(r"[\w .,:°()/+-]+", part.LABEL) and part.LABEL.count("(") == part.LABEL.count(")"), part.LABEL
        scene.add_part(part)
        item = scene.part_items[kind]
        assert {pad.name for pad in item.pads()} == set(part.terminals())
        assert len({pad.pos.toTuple() for pad in item.pads()}) == len(item.pads()), kind
        if isinstance(item, BreadboardItem):
            if kind != "breadboard":
                assert _breadboard_svg(kind)[0].isValid(), kind
        elif isinstance(item, ICItem):
            assert _component_svg(f"INTEGRATED-CIRCUITS/{part.MODEL.asset}.svg").isValid(), kind
        elif isinstance(item, DCSupplyItem):
            assert _component_svg("DC-POWER-SUPPLY/dc-power-supply.svg").isValid()
        elif isinstance(item, CapacitorItem):
            assert _component_svg(f"CAPACITORS/{item.CASES[kind][0]}.svg").isValid(), kind
        elif isinstance(item, MultimeterItem):
            assert _component_svg("MULTIMETER/multimeter.svg").isValid()
        elif isinstance(item, TftItem):
            assert _component_svg(item.ART).isValid(), kind
        elif isinstance(item, ModuleItem):  # a relay board is drawn from one picture for each channel
            assert _component_svg(item.ART[kind][0] if kind != "relay-board" else "RELAYS/channel.svg").isValid(), kind
        elif isinstance(item, LcdItem):
            for size in ((16, 2), (20, 4)):
                assert _lcd_art(item.LOOK[kind][0], *size).isValid(), kind
        elif isinstance(item, WirelessItem):
            assert _component_svg(f"WIRELESS/{'router' if kind == 'wifi-router' else 'phone'}.svg").isValid(), kind
        elif isinstance(item, PrintedItem):
            assert "{" not in item.art() and _drawn(item.art()).isValid(), kind
        elif not isinstance(item, ServoItem) and not part.ONLY_WORDS:
            assert _picture_svg(item.art_key()).isValid(), kind
    assert all(_picture_svg(key).isValid() for key in PICTURES)
    assert _component_svg("BASIC/potentiometer-knob.svg").isValid() and _component_svg("MOTORS/gear.svg").isValid()


def check_black_chips() -> None:
    """Every IC is near black as it is drawn, not only in its file: Qt leaves filters out."""
    from gui.canvas_items import ICItem
    from sim.parts import CATALOG

    checked = 0
    for kind in CATALOG:
        item = make_part_item(create_part(kind, ""))
        if not isinstance(item, ICItem):
            continue
        area = item.wire_body()
        image = QImage(round(2 * area.width()), round(2 * area.height()), QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            painter.scale(2, 2)
            painter.translate(-area.topLeft())
            item.draw_body(painter, area)
        middle = sorted(image.pixelColor(x, y).lightness() for x in range(image.width() * 3 // 10, image.width() * 7 // 10, 3)
                        for y in range(image.height() * 35 // 100, image.height() * 65 // 100, 3) if image.pixelColor(x, y).alpha() > 200)
        assert middle and middle[len(middle) // 2] < 60, (kind, middle[len(middle) // 2:][:1])
        checked += 1
    assert checked > 25


def check_legs_reach_pins() -> None:
    """Under every pin there is the end of a leg, a hole or a contact, and never the plain face of a case."""
    from gui.canvas_items import make_part_item
    from sim.parts import CATALOG
    scale, wrong = 4, set()
    for kind in CATALOG:
        item = make_part_item(create_part(kind, kind))
        if isinstance(item, BreadboardItem):
            continue
        box = item.body_bounds()
        image = QImage(round(box.width() * scale), round(box.height() * scale), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        with QPainter(image) as painter:
            painter.scale(scale, scale)
            painter.translate(-box.topLeft())
            item.draw_body(painter, item.wire_body())
        for pad in item.pads():
            spot = (pad.pos - box.topLeft()) * scale
            around = [image.pixelColor(round(spot.x()) + x, round(spot.y()) + y) for x in range(-20, 21, 4) for y in range(-20, 21, 4)]
            shades = [color.lightness() for color in around if color.alpha() > 128]
            if not shades or len(shades) == len(around) and max(shades) - min(shades) < 25:
                wrong.add((kind, pad.name))
    assert not wrong, wrong


def check_servo_horns(window) -> None:
    window.palette.show_category("Motors and relays")
    assert "servo-360" in window.palette.kinds()
    scene = CircuitScene()
    for kind, choices in (("servo", ["1 arm", "2 arms", "4 arms"]),
                          ("servo-360", ["2 arms", "4 arms", "6 arms", "Disc"])):
        part = create_part(kind, kind)
        scene.add_part(part)
        item = scene.part_items[kind]
        dialog = PropertyDialog(part)
        _, combo = dialog._editors["horn"]
        assert [combo.itemText(i) for i in range(combo.count())] == choices
        images = []
        for horn in choices:
            combo.setCurrentText(horn)
            dialog._apply()
            part.set_prop("horn", dialog.values["horn"])
            assert _servo_art(kind, horn), (kind, horn)
            part.angle = 90
            image = render_part(item, 0)
            part.angle = 107
            assert image != render_part(item, 0) and all(image != previous for previous in images), (kind, horn)
            images.append(image)
    with TemporaryDirectory() as folder:
        path = Path(folder) / "Servo horns.mcusim"
        schematic.save(path, schematic.snapshot(scene, Sketch("void setup() {}\nvoid loop() {}")))
        loaded, _ = schematic.load(path)
        assert [item.part.props["horn"] for item in loaded.part_items.values()] == ["4 arms", "Disc"]


def check_pwm(window) -> None:
    panel, scene = window.sketch_panel, window.scene
    fast = scene.wire((MCU, 6), (MCU, 14))
    phase = scene.wire((MCU, 15), (MCU, 9))
    led_id = window._add_part("led")
    resistor_id = window._add_part("resistor")
    led = window.engine.part(led_id)
    window.engine.part(resistor_id).set_prop("ohms", 440)
    scene.wire((MCU, 6), (resistor_id, "1"))
    scene.wire((resistor_id, "2"), (led_id, "A"))
    scene.wire((led_id, "K"), (MCU, "GND2"))
    window._open_page(window._inspector_page)
    panel.editor.setPlainText("""void setup() {
    pinMode(A0, INPUT);
    pinMode(A1, INPUT);
}
void loop() {
    const uint8_t levels[] = {0, 8, 64, 200, 255};
    for (uint8_t level : levels) {
        analogWrite(6, level);
        analogWrite(9, level);
        delay(500);
    }
}
""")
    panel.compile_button.click()
    until(window, panel.compile_button.isEnabled, 30)
    assert "Compilation succeeded" in panel.console.toPlainText(), panel.console.toPlainText()
    window._play_btn.click()

    def flows():
        return tuple(scene._power_flows.get(uid) for uid in (fast, phase))

    def readout():
        card = next(card for card in window._inspector_page.findChildren(QGroupBox)
                    if card.title().endswith(led_id))
        return card.findChild(QLabel).text()

    item = scene.part_items[led_id]
    samples = []
    for value in (0, 8, 64, 200, 255):
        duty = (value + 1) / 256 if 0 < value < 255 else value / 255
        brightness = duty / 2
        pwm = value if 0 < value < 255 else None
        text = f"On, {max(1, round(brightness * 100))}% bright" if value else "Off"
        until(window, lambda: isclose(led.brightness, brightness)
              and isclose(led.state()["display_brightness"], brightness)
              and tuple(window.engine.hub.mcu[pin]["pwm_value"] for pin in (6, 9)) == (pwm, pwm)
              and readout() == text, 10)
        if pwm is not None:
            assert flows() == ((str(value), 1), (str(value), -1)), flows()
        assert item.caption() == "LED"
        samples.append(lens_light(item))
    assert all(a < b for a, b in zip(samples, samples[1:])), samples
    assert all(window.engine.hub.mcu[pin]["mode"] == "in" for pin in (14, 15))
    window._pause_btn.click()
    QTest.qWait(80)
    paused = [scene.wire_items[uid]._flow for uid in (fast, phase)]
    QTest.qWait(150)
    assert [scene.wire_items[uid]._flow for uid in (fast, phase)] == paused
    print("PWM values (0 to 255) moved from each output toward its input in both wire orientations")
    with TemporaryDirectory() as folder:
        path = save_as(window, folder, "PWM")
        window._open_project(path)
        window._open_page(window._inspector_page)
        led = window.engine.parts[led_id]
        until(window, lambda: readout() == f"{led.data()}\n{led.advice}", 2)
    print("Compiled PWM rendered five increasing light levels and preserved resistor attenuation")


def check_fade(window) -> None:
    example = Path(__file__).resolve().parents[2] / "examples" / "LedFade" / "LedFade.ino"
    with TemporaryDirectory() as folder:
        copy = Path(folder) / "LedFade"
        shutil.copytree(example.parent, copy)
        window._open_project(copy)
        assert not list(copy.glob("*.mcusim")), "The simulator works on a copy of the sketch"
        run_fade(window)
        window._replace_project(new_project(board_key="uno"))


def run_fade(window) -> None:
    scene, panel = window.scene, window.sketch_panel
    leds = []
    for pin in (6, 13):
        led = window._add_part("led")
        resistor = window._add_part("resistor")
        scene.wire((MCU, pin), (resistor, "1"))
        scene.wire((resistor, "2"), (led, "A"))
        scene.wire((led, "K"), (MCU, "GND2"))
        leds.append(window.engine.part(led))

    panel.compile_button.click()
    until(window, panel.compile_button.isEnabled, 30)
    assert "Compilation succeeded" in panel.console.toPlainText(), panel.console.toPlainText()
    window._play_btn.click()

    frames = []
    deadline = time.monotonic() + 30
    while window.engine.cpu_cycles() < window.engine.freq * 2.4 and time.monotonic() < deadline:
        QTest.qWait(25)
        frames.append(tuple(led.state()["display_brightness"] for led in leds) + (scene.board.lamps["l"],))
    assert frames and window.engine.cpu_cycles() >= window.engine.freq * 2.4
    for name, values in zip(("D6 hardware PWM", "D13 software PWM", "built-in LED"), zip(*frames)):
        assert min(values) < 0.12 and max(values) > 0.88, (name, values)
        differences = [b - a for a, b in zip(values, values[1:])]
        assert sum(0.006 < change < 0.2 for change in differences) >= 10, (name, values)
        assert sum(-0.2 < change < -0.006 for change in differences) >= 10, (name, values)
    print("Compiled LED Fade rose and fell progressively on hardware PWM, software PWM, and the Uno L LED")


def check_attiny(window) -> None:
    """A bare chip on a breadboard gets its program from the Uno, over the wires of an ArduinoISP programmer."""
    scene, tiny, holder = window.scene, window._add_part("board:attiny85"), window._add_part("breadboard")
    board, holes = scene.boards[tiny], {pad.name: pad for pad in scene.part_items[holder].pads()}
    pages, page = window._board_pages, window._chip_page
    names = lambda: [pages.tabText(index) for index in range(pages.count()) if pages.isTabVisible(index)]
    assert window._active_board == tiny and names() == ["Program", "Pins"] and page.isVisible(), names()
    top_left = next(pad for pad in board.pads() if pad.name == "5V")
    board.setPos(scene.part_items[holder].mapToScene(holes["E5"].pos) - top_left.pos)
    legs = {pin: hole for (uid, pin), (_, hole) in scene._find_joints() if uid == tiny}
    assert legs == {"5V": "E5", "2": "E6", "1": "E7", "0": "E8", "RES": "F5", "3": "F6", "4": "F7", "GND": "F8"}, legs
    led, resistor = window._add_part("led"), window._add_part("resistor")
    lit = lambda: window.engine.part(led).brightness > .5
    for start, end in (((MCU, "5V"), (tiny, "5V")), ((MCU, "GND1"), (tiny, "GND")), ((tiny, "4"), (resistor, "1")),
                       ((resistor, "2"), (led, "A")), ((led, "K"), (MCU, "GND2")), ((MCU, "10"), (tiny, "RES")), ((MCU, "11"), (tiny, "0")),
                       ((MCU, "13"), (tiny, "2"))):
        assert scene.wire(start, end), (start, end)
    until(window, lambda: [ok for ok, _ in steps(window, tiny)] == [True, False, True, True, False, True, True], 2)
    before = window._programs[MCU].sketch.current_sketch().name
    page.isp_button.click()
    assert window._programs[MCU].sketch.current_sketch().name == "ArduinoISP.ino" != before
    page.sketch_button.click()
    assert window._active_board == MCU and names() == ["Sketch", "Build", "Serial", "Pins"]
    row, panel, chip = window._target_row, window._programs[tiny].sketch, window._programs[tiny]
    assert row.isVisible() and row.combo.currentData() == tiny and window.sketch_panel is panel and panel.isVisible()
    panel.set_sketch(Sketch("""#include <Servo.h>
Servo motor;
void setup() { motor.attach(3); pinMode(4, OUTPUT); Serial.begin(9600); }
void loop() { digitalWrite(4, !digitalRead(4)); Serial.println("tiny"); delay(200); }
""", "ATtiny85.ino"))
    panel.compile_button.click()  # nothing runs yet, so the Uno starts its sketch first
    until(window, lambda: chip.compiled == "refused", 90)
    assert "Nothing answers on the wires" in panel.console.toPlainText() and panel.console.isVisible(), panel.console.toPlainText()
    assert not chip.image and "Empty" in holds(window, tiny)
    window._stop_btn.click()
    assert scene.wire((MCU, "12"), (tiny, "1"))
    panel.compile_button.click()
    until(window, lambda: chip.compiled == "upload", 90)
    window._pause_btn.click()
    assert chip.compiled == "refused" and "The Uno stopped" in panel.console.toPlainText() and not window._compiling
    panel.compile_button.click()  # the Uno goes on, and the upload starts from the beginning
    until(window, lambda: chip.compiled == "programmed", 90)
    text = panel.console.toPlainText()
    assert "signature 1e930b" in text and "Verifying" in text and "ATtiny85.ino" in holds(window, tiny), text
    for level in (True, False, True):
        until(window, lambda: lit() == level, 6)
    assert not board.usb_enabled and "VCC" in board.power_note
    assert window._programs[MCU].serial.view.toPlainText() == "", "The answers of the programmer are for the upload"
    window._stop_btn.click()

    # The chip keeps its program, in the project file too. The Uno is free for another sketch then.
    data = window._circuit_snapshot()
    scene, _ = schematic.restore(data)
    assert scene.chip_programs == {tiny: chip.image} and len(chip.image) > 500
    old = {name: value for name, value in data.items() if name != "programs"}
    assert schematic.restore(old)[0].chip_programs == {tiny: None}, "A project from before had no uploads"
    window._replace_project(Project(scene, {uid: BoardSketch(Sketch(EMPTY_SKETCH, f"{uid}.ino")) for uid in scene.boards}, "Again"))
    for start, end in (((MCU, "10"), (tiny, "RES")), ((MCU, "11"), (tiny, "0")), ((MCU, "12"), (tiny, "1")), ((MCU, "13"), (tiny, "2"))):
        scene.remove_wire(next(uid for uid, ends in scene.wire_signatures.items() if {start, end} == set(ends)))
    assert scene.wire((tiny, "0"), (MCU, "0"))
    window._programs[MCU].sketch.set_sketch(Sketch(
        "void setup() { Serial.begin(9600); }\nvoid loop() { if (Serial.available()) Serial.write(Serial.read()); }\n", "Uno.ino"))
    window._play_btn.click()
    until(window, lambda: "tiny\n" in window._programs[MCU].serial.view.toPlainText(), 60)
    assert not window._programs[tiny].sketch.console.toPlainText(), "Play does not touch the chip"
    window._stop_btn.click()

    window._programs[tiny].inherited, window._programs[tiny].image = True, None  # as in a project from before
    window._programs[tiny].sketch.set_sketch(Sketch(
        "void setup() { pinMode(4, OUTPUT); }\nvoid loop() { digitalWrite(4, !digitalRead(4)); delay(300); }\n", "Old.ino"))
    window._play_btn.click()
    until(window, lit, 60)
    assert window._programs[tiny].image and not window._programs[tiny].inherited
    window._stop_btn.click()
    print("An ATtiny85 on a breadboard was programmed by the Uno over four wires, kept its program and talked to the Uno")


def check_servo(window) -> None:
    example = Path(__file__).resolve().parents[2] / "examples" / "ServoSweep" / "ServoSweep.ino"
    with TemporaryDirectory() as folder:
        project = Path(folder) / "SweepProject"
        sources = project / "src"
        sources.mkdir(parents=True)
        sketch = project / "SweepProject.ino"
        sketch.write_text(example.read_text(encoding="utf-8").replace(
            "motor.attach(9)", "motor.attach(signalPin())"), encoding="utf-8")
        (project / "Pins.ino").write_text('#include "src/pin.h"\nint signalPin() { return servoPin(); }\n',
                                          encoding="utf-8")
        (sources / "pin.h").write_text("int servoPin();\n", encoding="utf-8")
        (sources / "pin.cpp").write_text("int servoPin() { return 9; }\n", encoding="utf-8")
        original = sketch.read_bytes()
        window._open_project(project)
        window._open_project(save_as(window, folder, "Sweep"))
        assert sketch.read_bytes() == original
        assert window.sketch_panel.current_sketch().name == sketch.name
    panel, scene = window.sketch_panel, window.scene
    part_id = window._add_part("servo")
    servo = window.engine.part(part_id)
    signal = scene.wire((MCU, 9), (part_id, "SIG"))
    supply = scene.wire((MCU, "5V"), (part_id, "VCC"))
    ground = scene.wire((part_id, "GND"), (MCU, "GND2"))
    assert all((signal, supply, ground))
    resistor, led_id = map(window._add_part, ("resistor", "led"))
    assert window.engine.part(resistor).resistance == 220.0
    scene.wire((MCU, 9), (resistor, "1"))
    scene.wire((resistor, "2"), (led_id, "A"))
    scene.wire((led_id, "K"), (MCU, "GND2"))
    led_item = scene.part_items[led_id]
    unlit_lens = lens_light(led_item)
    brightness = lambda: led_item.part.state()["display_brightness"]
    receipts = []

    def compilation_receipt(path):
        firmware = Path(path)
        commands = json.loads((firmware.parent / "compile_commands.json").read_text(encoding="utf-8"))
        receipts.append((firmware.name, [Path(command["file"]).resolve() for command in commands]))

    panel.firmware_ready.connect(compilation_receipt)
    try:
        panel.compile_button.click()
        until(window, panel.compile_button.isEnabled, 30)
    finally:
        panel.firmware_ready.disconnect(compilation_receipt)
    window._play_btn.click()
    console = panel.console.toPlainText()
    assert all(line in console for line in ("Compilation succeeded", "Sketch uses", "Global variables use")), console
    [(filename, sources)] = receipts
    core_source, libraries = _shared_arduino_inputs()
    library_roots = [libraries.resolve()]
    if data := host.avr_data():
        core_source = core_source or data / "packages/arduino/hardware/avr"
        library_roots.append((data.parent / "user/libraries").resolve())
    assert filename == "SweepProject.ino.hex"
    assert core_source is not None
    assert any(path.name == "wiring.c" and path.is_relative_to(core_source.resolve()) for path in sources)
    assert any(path.name == "Servo.cpp" and any(path.is_relative_to(root) for root in library_roots)
               for path in sources)
    assert any(path.name == "pin.cpp" for path in sources)
    assert window._frame_timer.isActive() and window._frame_timer.interval() == 16
    print(console.rstrip())
    until(window, lambda: 5 <= servo.angle <= 12 and 0.015 < brightness() < 0.040, 15)
    low_angle = round(servo.angle)
    low, dim_lens = brightness(), lens_light(led_item)
    until(window, lambda: servo.angle > 170 and 0.09 < brightness() < 0.15, 20)
    high, bright_lens = brightness(), lens_light(led_item)
    assert 0 < dim_lens - unlit_lens < bright_lens - dim_lens, (unlit_lens, dim_lens, bright_lens)
    until(window, lambda: 90 < servo.angle < 140 and low < brightness() < high, 15)
    assert dim_lens < lens_light(led_item) < bright_lens
    signal_value = scene.wire_items[signal]._flow[0]
    # Servo pulses of 0.5 to 2.5 ms every 20 ms are 6 to 32 on analogWrite()'s scale.
    assert signal_value.isdigit() and 6 <= int(signal_value) <= 32, signal_value
    assert scene.wire_items[supply]._flow[0] == "+"
    assert scene.wire_items[ground]._flow[0] == "−"

    window._pause_btn.click()
    QTest.qWait(80)
    angle = servo.angle
    drawn_angle = scene.part_items[part_id]._last_state["angle"]
    phases = [scene.wire_items[uid]._flow for uid in (signal, supply, ground)]
    QTest.qWait(200)
    assert not window._frame_timer.isActive() and servo.angle == drawn_angle == angle
    assert [scene.wire_items[uid]._flow for uid in (signal, supply, ground)] == phases
    window._play_btn.click()
    until(window, lambda: servo.angle < 15 and brightness() < 0.045, 15)
    print(f"Servo Sweep kept the D9 LED dim near {low_angle}°, then brightened and dimmed again "
          f"through 220 ohms ({low:.3f} to {high:.3f})")


def check_continuous_servo(window) -> None:
    panel = window.sketch_panel
    panel.set_sketch(Sketch('''#include <Servo.h>
Servo motor;
void setup() {
    motor.attach(9);
    motor.writeMicroseconds(700);
    delay(850);
    motor.writeMicroseconds(2300);
    delay(850);
    motor.writeMicroseconds(1500);
    delay(400);
    motor.writeMicroseconds(1200);
    delay(400);
    motor.detach();
}
void loop() {}
''', "Servo360.ino"))
    part_id = window._add_part("servo-360")
    scene = window.scene
    item = scene.part_items[part_id]
    assert scene.wire((MCU, 9), (part_id, "SIG"))
    assert scene.wire((MCU, "5V"), (part_id, "VCC"))
    assert scene.wire((part_id, "GND"), (MCU, "GND2"))
    panel.compile_button.click()
    until(window, panel.compile_button.isEnabled, 30)
    assert "Compilation succeeded" in panel.console.toPlainText()
    window._play_btn.click()
    # The USB voltage sags a little under the motor, so it runs just below its 100 RPM.
    for predicate in (lambda rpm: rpm > 95, lambda rpm: rpm < -95, lambda rpm: rpm == 0,
                      lambda rpm: 20 < rpm < 60, lambda rpm: rpm == 0):
        until(window, lambda: predicate(item._last_state["rpm"]), 10)
    angle = item._last_state["angle"]
    QTest.qWait(160)
    assert item._last_state["angle"] == angle
    print("Compiled Servo library controlled clockwise, counterclockwise, neutral, slow speed and detach")


if __name__ == "__main__":
    settings = TemporaryDirectory()
    os.environ["MCU_SIM_BUILD_CACHE"] = str(Path(settings.name) / "builds")
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, settings.name)
    app = QApplication([])
    app.setStyle("Fusion")
    theme.apply_application_theme(app)
    window = MainWindow()
    window.resize(1120, 660)
    window._replace_project(new_project(board_key="uno"))
    window.show()
    app.processEvents()
    try:
        with Computer(Path(settings.name) / "keys"):
            check_low_duty_glow()
            check_board_art(window)
            check_board_library(window)
            print("The Uno artwork renders at 2× and the board library shows uniform previews")
            check_component_pictures()
            check_legs_reach_pins()
            check_black_chips()
            check_servo_picture()
            check_property_menus(app)
            check_servo_horns(window)
            check_sketch_syntax(window)
            print("Servo readouts stay fixed, all horn choices render and save, and Arduino colors follow the theme")
            check_secret_keys(window, Path(settings.name))
            print("The Sketch button opens MCU Flasher's Secret Keys with its gate and sketch folder")
            for flag, check in (("--compile", check_blink), ("--pwm", check_pwm),
                                ("--fade", check_fade), ("--servo", check_servo), ("--attiny", check_attiny),
                                ("--servo-360", check_continuous_servo)):
                if flag in sys.argv:
                    window._replace_project(new_project(board_key="uno"))
                    check(window)
    finally:
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
            window.close()
        settings.cleanup()
