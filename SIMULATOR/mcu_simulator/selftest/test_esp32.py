"""SPI flash regression checks. Pass --qemu to exercise the desktop UART with real QEMU."""

from __future__ import annotations

import os
import re
import struct
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sim.esp32 import ESP_BOARDS, EXAMPLE_GPIO, MIB, PARTITION_OFFSET, UART_EXAMPLES, prepare_flash
from sim.firmware import FirmwareError

APP_OFFSET = 0x10000


def header(chip: int) -> bytes:
    image = bytearray(24)
    image[:4] = b"\xe9\x01\x02\x20"
    struct.pack_into("<H", image, 12, chip)
    return bytes(image)


def check_flash_images(root: Path) -> None:
    board = ESP_BOARDS["esp32"]
    boot = header(board.chip_id)
    table = struct.pack("<HBBII16sI", 0x50AA, 0, 0x10, APP_OFFSET, MIB, b"app0", 0)
    merged = bytearray(b"\xff" * (APP_OFFSET + len(boot)))
    merged[board.boot_offset:board.boot_offset + len(boot)] = boot
    merged[PARTITION_OFFSET:PARTITION_OFFSET + len(table)] = table
    merged[APP_OFFSET:] = boot

    path = root / "merged.bin"
    path.write_bytes(merged)
    prepared = root / "flash.bin"
    prepare_flash(path, board, prepared)
    assert prepared.stat().st_size == 4 * MIB
    assert prepared.read_bytes() == merged + b"\xff" * (4 * MIB - len(merged))

    shifted = root / "esp32-micropython.bin"
    shifted.write_bytes(merged[board.boot_offset:])
    prepare_flash(shifted, board, root / "shifted-flash.bin")
    assert (root / "shifted-flash.bin").read_bytes() == prepared.read_bytes()

    (root / "bootloader.bin").write_bytes(boot)
    (root / "partitions.bin").write_bytes(table)
    path = root / "firmware.bin"
    path.write_bytes(boot)
    (root / "mcu-flash-images.json").write_text(
        '{"schema":1,"images":[["0x1000","bootloader.bin"],["0x8000","partitions.bin"]]}',
        encoding="utf-8")
    prepare_flash(path, board, root / "build-flash.bin")
    assert (root / "build-flash.bin").read_bytes() == prepared.read_bytes()
    assert path.read_bytes() == boot

    rejected = root / "rejected.bin"
    try:
        prepare_flash(path, ESP_BOARDS["esp32c3"], rejected)
    except FirmwareError:
        assert not rejected.exists()
    else:
        raise AssertionError("Accepted an ESP32 build for ESP32-C3")

    path.write_bytes(b"\x7fELF")
    try:
        prepare_flash(path, board, rejected)
    except FirmwareError:
        assert not rejected.exists()
    else:
        raise AssertionError("Accepted an invalid application alongside a valid bootloader")


def check_analog_pwm(window, board, until) -> None:
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QSlider

    from gui.projects import new_project
    from sim.pinhub import MCU

    session = window._programs[MCU].esp
    serial = window.serial_panel
    adc1, adc2, led_pin, servo_pin, scale = {
        "esp32": (34, 25, 23, 18, 2450), "esp32s3": (5, 12, 47, 40, 3100), "esp32c3": (4, 5, 7, 10, 2500)}[board.machine]
    power = "5V" if window.scene.board.pad_named("5V") else "VIN"
    pot = window._add_part("pot", QPointF(340, 127))
    led = window._add_part("led", QPointF(600, 170))
    resistor = window._add_part("resistor", QPointF(480, 268))
    servo = window._add_part("servo", QPointF(520, 390))
    for first, second in (
        ((MCU, "3V3"), (pot, "VCC")), ((MCU, "GND"), (pot, "GND")),
        ((pot, "W"), (MCU, str(adc1))), ((pot, "W"), (MCU, str(adc2))),
        ((MCU, str(led_pin)), (resistor, "1")), ((resistor, "2"), (led, "A")),
        ((led, "K"), (MCU, "GND")), ((MCU, str(servo_pin)), (servo, "SIG")),
        ((servo, "VCC"), (MCU, power)), ((servo, "GND"), (MCU, "GND")),
    ):
        assert window.scene.wire(first, second)
    window._open_page(window._inspector_page)
    slider = window._inspector_page.findChild(QSlider)
    slider.setValue(25)

    example = Path(__file__).resolve().parents[2] / "examples" / "Esp32AnalogPwm"
    assert window._load_firmware(str(example / f"{board.machine}-analog-pwm.bin"))
    assert window.engine.part(servo).state()["powered"]

    for position in (25, 60, 0):
        slider.setValue(position)
        raw = (position * 33 * 4095 + scale // 2) // scale
        duty = (raw * 255 // 4095) / 256
        pulse = 900 + raw * 1200 // 4095
        angle = (pulse - 544) * 180 / (2400 - 544)
        until(lambda: f"ADC1={raw} ADC2={raw}\n" in serial.view.toPlainText())
        until(lambda: abs(window.engine.part(led).state()["brightness"] - duty) < 0.005)
        until(lambda: abs(window.engine.part(servo).state()["angle"] - angle) < 1)
        assert abs(window.engine.hub.mcu[servo_pin]["freq"] - 50) < 0.1
        if duty:
            assert abs(window.engine.hub.mcu[led_pin]["freq"] - 5000) < 1

    window._open_page(window.pins_panel)
    panel = window.pins_panel
    until(lambda: adc1 in panel.readings and panel.readings[adc1].value == "0.00 V")
    assert adc1 in panel.used and "Potentiometer" in panel.connections[adc1]

    window._stop_btn.click()
    until(lambda: session.state == "stopped")
    assert window.engine.hub.mcu[servo_pin]["duty"] is None and window.scene.editable
    window._replace_project(new_project(board_key="uno"))
    print(f"{board.label} ADC1 and ADC2, LED dimming, and servo motion passed")


def check_qemu() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("MCU_SIM_EDITOR", "plain")
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from gui import schematic, theme
    from gui.main_window import MainWindow
    from gui.projects import new_project
    from sim.parts import create_part
    from sim.pinhub import MCU

    fixtures = (Path(__file__).resolve().parents[2] / "velxio-3.0.6" /
                "frontend" / "public" / "firmware")
    app = QApplication.instance() or QApplication([])
    theme.apply_application_theme(app, "light")
    window = MainWindow()
    window.show()

    def until(condition):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            app.processEvents()
            if condition():
                return
            time.sleep(0.01)
        raise AssertionError(window.serial_panel.view.toPlainText())

    try:
        for key, board in ESP_BOARDS.items():
            project = new_project(board_key=key)
            circuit = project.scene
            example = UART_EXAMPLES[board.machine]
            output, input_pin = EXAMPLE_GPIO[board.machine]
            for kind, position in (("led", (560, 117)), ("resistor", (433, 205)), ("button", (460, 295))):
                circuit.add_part(create_part(kind, kind), QPointF(*position))
            assert circuit.wire((MCU, str(output)), ("resistor", "1"))
            assert circuit.wire(("resistor", "2"), ("led", "A"))
            assert circuit.wire(("led", "K"), (MCU, "GND"))
            assert circuit.wire((MCU, str(input_pin)), ("button", "P"))
            window._replace_project(project)
            session = window._programs[MCU].esp
            serial = window.serial_panel
            assert window.scene.board.esp == board and window.view.isVisible()
            assert not window._speed_action.isVisible()
            assert window.scene.board._art.isValid() and window.scene.editable
            assert window._load_firmware(str(example))
            until(lambda: "UART0 ready" in serial.view.toPlainText() and session.can_send)
            assert session.gpio_ready and not window.scene.editable, serial.view.toPlainText()
            until(lambda: window.engine.hub.mcu[input_pin]["mode"] == "pullup")
            button = window.scene.part_items["button"]
            led = window.engine.part("led")
            target = window.view.mapFromScene(button.mapToScene(button.wire_body().center()))
            assert window.view.viewport().rect().contains(target)
            assert led.state()["brightness"] == 0
            QTest.mousePress(window.view.viewport(), Qt.MouseButton.LeftButton, pos=target)
            until(lambda: led.state()["brightness"] > 0 and window.engine.hub.mcu[output]["level"] == 1)
            QTest.mouseRelease(window.view.viewport(), Qt.MouseButton.LeftButton, pos=target)
            until(lambda: led.state()["brightness"] == 0 and window.engine.hub.mcu[output]["level"] == 0)
            with tempfile.TemporaryDirectory() as folder:
                project = Path(folder) / "Circuit.mcusim"
                original = window._circuit_snapshot()
                schematic.save(project, original)
                reopened, saved = schematic.load(project)
                assert reopened.board.esp == board and schematic.snapshot(reopened, saved) == original
            # Its reset button holds the board while it is down. The rest of the circuit goes on, and then the sketch starts anew.
            board_item = window.scene.board
            target = window.view.mapFromScene(board_item.mapToScene(board_item.reset_button_rect().center()))
            starts = serial.view.toPlainText().count("UART0 ready")
            QTest.mousePress(window.view.viewport(), Qt.MouseButton.LeftButton, pos=target)
            until(lambda: session.state == "stopped")
            before, wait = window.engine.cpu_cycles(), time.monotonic() + .3
            until(lambda: time.monotonic() > wait)
            assert session.state == "stopped" and window.engine.powered(MCU) and window._status_text == "running"
            assert window.engine.cpu_cycles() > before and window.engine.hub.mcu["3V3"]["mode"] == "out"
            QTest.mouseRelease(window.view.viewport(), Qt.MouseButton.LeftButton, pos=target)
            until(lambda: serial.view.toPlainText().count("UART0 ready") > starts and session.can_send)
            serial.eol.setCurrentIndex(serial.eol.findData("\n"))
            serial.input.setText("Built-in example")
            lamps = window.scene.board.lamps
            assert lamps["on"] == 1
            quiet = [lamp for lamp in lamps if lamp not in ("on", "rgb")]
            until(lambda: not any(lamps[lamp] for lamp in quiet))
            serial.send_button.click()
            for lamp in reversed(quiet):  # it receives the line, then sends the echo
                until(lambda: lamps[lamp])
            until(lambda: "Echo: Built-in example" in serial.view.toPlainText())

            firmware = example if board.machine == "esp32s3" else fixtures / f"micropython-{board.machine}.bin"
            if not firmware.is_file():  # These large images are not part of the simulator.
                firmware = example
            assert window._load_firmware(str(firmware))
            assert window.scene.board.usb_connected
            log = serial.view.toPlainText
            is_echo = firmware == example
            marker = "UART0 ready" if is_echo else ">>> "
            until(lambda: session.filename == firmware.name and marker in log() and session.can_send)
            serial.eol.setCurrentIndex(serial.eol.findData("\r"))
            serial.input.setText("Loaded image" if is_echo else "print(41+1)")
            serial.send_button.click()
            until(lambda: ("Echo: Loaded image" if is_echo else "\n42\n") in log())
            window._pause_btn.click()
            until(lambda: session.state == "paused" and session.can_control)
            assert not serial.send_button.isEnabled()
            window._play_btn.click()
            until(lambda: session.state == "running" and session.can_control)
            window._reset_btn.click()
            until(lambda: marker in log() and session.can_send)
            serial.input.setText("After reset" if is_echo else "print(58+1)")
            serial.send_button.click()
            until(lambda: ("Echo: After reset" if is_echo else "\n59\n") in log())
            window._stop_btn.click()
            until(lambda: session.state == "stopped" and session.can_control)
            assert window._play_btn.isEnabled() and not serial.send_button.isEnabled()
            assert window.scene.editable
            serial.clear()
            window._play_btn.click()
            until(lambda: session.state == "running" and marker in log())
            flash_dir = Path(session._folder.name)
            window._replace_project(new_project(board_key="uno"))
            assert not session._process.processId() and not flash_dir.exists()
            assert window._speed_action.isVisible()
            print(f"{board.label} firmware boot, UART round trip and QEMU controls passed")
            window._replace_project(new_project(board_key=key))
            check_analog_pwm(window, board, until)
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()


def check_nothing_left() -> None:
    """The emulator ends with the app, also when the app is killed. One that stays behind keeps a processor busy for ever."""
    import subprocess
    code = f"""
import sys, tempfile, time
from pathlib import Path
sys.path[:0] = {sys.path!r}
from PySide6.QtCore import QCoreApplication
from gui import theme  # it finds MCU Flasher's folders
from gui.esp_session import EspSession
from sim import micropython
from sim.esp32 import ESP_BOARDS
app, session = QCoreApplication([]), EspSession()
image = Path(tempfile.mkdtemp()) / "flash.bin"
image.write_bytes(micropython.build("esp32c3", {{"main.py": b"while True: pass"}}))
session.load(ESP_BOARDS["esp32c3"], image)
while not session._process.processId():
    session.poll()
    app.processEvents()
end = time.monotonic() + 1
while time.monotonic() < end:
    app.processEvents()
print(session._process.processId(), flush=True)
while True:
    app.processEvents()
    time.sleep(.01)
"""
    parent = subprocess.Popen([sys.executable, "-X", "utf8", "-c", code], stdout=subprocess.PIPE, text=True, cwd=Path(__file__).resolve().parents[1])
    pid = int(parent.stdout.readline())
    import psutil
    assert psutil.pid_exists(pid) and "qemu" in psutil.Process(pid).name()
    parent.kill()
    parent.wait()
    end = time.monotonic() + 10

    def runs():
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False

    while runs():
        assert time.monotonic() < end, "The emulator stayed behind"
        time.sleep(.05)
    print("The emulator ends when the app is killed")


def check_linked_sketches(receiver_key) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("MCU_SIM_EDITOR", "plain")
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QApplication

    from gui import schematic, theme
    from gui.main_window import MainWindow
    from gui.projects import new_project
    from sim.pinhub import MCU

    app = QApplication.instance() or QApplication([])
    theme.apply_application_theme(app, "light")
    window = MainWindow(project=new_project(board_key="esp32-devkit-v4"))
    window.show()
    receiver_id = window._add_part(f"board:{receiver_key}", QPointF(430, 100))
    sender, receiver = window._programs[MCU], window._programs[receiver_id]
    esp_receiver = receiver.esp
    sender.sketch.editor.setPlainText(r'''void setup() { Serial.begin(115200); Serial.setTimeout(30); }
void loop() {
  Serial.println("Sender ready");
  if (Serial.available() && Serial.readStringUntil('\n').startsWith("Receiver reply")) {
    Serial.println("UART round trip passed");
  }
  delay(300);
}
''')
    receiver.sketch.editor.setPlainText(r'''void setup() { Serial.begin(115200); Serial.setTimeout(30); }
void loop() {
  if (Serial.available() && Serial.readStringUntil('\n').startsWith("Sender ready")) {
    Serial.println("Receiver reply");
  }
  delay(15);
}
''')

    def until(condition, seconds=10):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            app.processEvents()
            if condition():
                return
            time.sleep(.01)
        raise AssertionError([(program.esp.state if program.esp else window.engine.running, program.sketch.console.toPlainText(),
                               program.serial.view.toPlainText()) for program in (sender, receiver)])

    try:
        receiver_tx, receiver_rx = window.scene.boards[receiver_id].esp.uart_pins if esp_receiver else (1, 0)
        for tx, rx in (("1", str(receiver_rx)), ("3", str(receiver_tx))):
            assert window.scene.wire((MCU, tx), (receiver_id, rx))
        window._set_usb_enabled(receiver_id, False)
        assert not window._uart_links, "Without USB or a wire the boards share no ground"
        assert window.scene.wire((MCU, "GND"), (receiver_id, "GND"))
        assert window._uart_links == {(MCU, 0): [(receiver_id, 0)], (receiver_id, 0): [(MCU, 0)]}
        window._set_usb_enabled(receiver_id, True)
        with tempfile.TemporaryDirectory() as folder:
            window._set_usb_enabled(receiver_id, False)
            snapshot = window._circuit_snapshot()
            path = Path(folder) / "Linked.mcusim"
            schematic.save(path, snapshot)
            assert schematic.snapshot(*schematic.load(path)) == snapshot
            window._set_usb_enabled(receiver_id, True)
        window._play_btn.click()
        until(lambda: "UART round trip passed" in sender.serial.view.toPlainText(), seconds=600)
        assert "Receiver reply" in receiver.serial.view.toPlainText()
        if esp_receiver:
            assert sender.esp._process.processId() != esp_receiver._process.processId()
            sender_pid = sender.esp._process.processId()
            window._toggle_usb(MCU)
            until(lambda: sender.esp.state == "stopped" and sender.esp.can_control)
            assert esp_receiver.can_send and window.scene.boards[receiver_id].usb_connected
            assert not window.scene.board.usb_connected and not window.engine.powered(MCU)
            sender.serial.clear()
            window._toggle_usb(MCU)
            until(lambda: "UART round trip passed" in sender.serial.view.toPlainText())
            assert sender.esp._process.processId() == sender_pid
        else:
            assert window.engine.uno_id == receiver_id and window.engine.running
        window._pause_btn.click()
        until(lambda: sender.esp.state == "paused" and
              (esp_receiver.state == "paused" if esp_receiver else not window.engine.running))
        window._play_btn.click()
        until(lambda: sender.esp.can_send and (esp_receiver.can_send if esp_receiver else window.engine.running))
        window._stop_btn.click()
        until(lambda: sender.esp.state == "stopped" and
              (esp_receiver.state == "stopped" if esp_receiver else not window.engine.running))
        assert window.scene.editable
        print(f"DevKit V4 and {receiver.sketch.board_name} compiled separate sketches and exchanged UART0 messages")
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()


def check_every_pin(key) -> None:
    """A sketch uses every header pin with its pull-ups, then lights the RGB LED of a board that has one."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("MCU_SIM_EDITOR", "plain")
    from PySide6.QtWidgets import QApplication

    from gui import theme
    from gui.main_window import MainWindow
    from gui.projects import new_project
    from gui.canvas_items import DATA_RGB
    from sim.pinhub import MCU

    app = QApplication.instance() or QApplication([])
    theme.apply_application_theme(app, "light")
    with patch.dict(os.environ, MCU_SIM_CORE="window"):  # it hears every change in the running circuit
        window = MainWindow(project=new_project(board_key=key))
    window.show()
    program, board = window._programs[MCU], ESP_BOARDS[key]
    # GPIO 34 to 39 of the first ESP32 only read, and have no pull of their own: a sketch that asks for one gets none.
    readers = tuple(pin for pin in board.gpio_pins if pin >= 34) if board.machine == "esp32" else ()
    pins = [pin for pin in board.gpio_pins if pin not in board.uart_pins + readers]
    for pin, rail in zip(readers, ("3V3", "GND", "GND", "3V3")):
        assert window.scene.wire((MCU, str(pin)), (MCU, rail)), (key, pin)
    lists = "".join(f"const int {name}[] = {{{', '.join(map(str, numbers))}}};\n" for name, numbers in
                    (("pins", pins), ("readers", readers or (pins[0],))))
    program.sketch.editor.setPlainText(lists + r"""void setup() {
  Serial.begin(115200);
  for (int pin : readers) {
    pinMode(pin, INPUT_PULLUP); delay(30); int up = digitalRead(pin);
    pinMode(pin, INPUT_PULLDOWN); delay(30); int down = digitalRead(pin);
    Serial.printf("READ%d %d%d\n", pin, up, down);
  }
  for (int pin : pins) {
    pinMode(pin, INPUT_PULLUP); delay(30); int up = digitalRead(pin);
    pinMode(pin, INPUT_PULLDOWN); delay(30); int down = digitalRead(pin);
    pinMode(pin, OUTPUT); digitalWrite(pin, HIGH); int high = digitalRead(pin);
    delay(40);
    digitalWrite(pin, LOW);
    Serial.printf("GPIO%d %d%d%d%d\n", pin, up, down, high, digitalRead(pin));
  }
}
void loop() {
""" + ("""  rgbLedWrite(LED_BUILTIN, 255, 0, 0); delay(150);
  rgbLedWrite(LED_BUILTIN, 0, 0, 64); delay(150);
  digitalWrite(LED_BUILTIN, LOW);""" if board.rgb_pin is not None else "") + """ Serial.println("round"); delay(150);
}
""")
    seen, colours, hub = {pin: set() for pin in board.gpio_pins}, [], window.engine.hub
    told = hub.mcu_update

    def update(pin, **fields):  # every change, however busy the computer is
        told(pin, **fields)
        if pin in seen:
            state = hub.mcu[pin]
            seen[pin].add("high" if state["mode"] == "out" and state["level"] else state["mode"])

    hub.mcu_update = update
    try:
        window._play_btn.click()
        end = time.monotonic() + 100
        while program.serial.view.toPlainText().count("round") < 3 and time.monotonic() < end:
            app.processEvents()
            if (colour := window.scene.board.lamps.get("rgb")) not in colours[-1:]:
                colours.append(colour)
            time.sleep(.004)
        log = program.serial.view.toPlainText()
        assert all(f"GPIO{pin} 1010\n" in log for pin in pins), log + program.sketch.console.toPlainText()
        assert all({"pullup", "pulldown", "high"} <= seen[pin] for pin in pins), ("the circuit misses a pin", seen)
        assert all(f"READ{pin} {read}\n" in log for pin, read in zip(readers, ("11", "00", "00", "11"))), log
        assert all(seen[pin] == {"in"} for pin in readers), ("a pin without a pull shows one", seen)
        if board.rgb_pin is not None:
            first = colours.index(0x00FF00)
            assert set(colours[:first]) <= {0, DATA_RGB}, colours  # until the sketch lights it, it blinks for serial data
            assert colours[first:first + 3] == [0x00FF00, 0x000040, 0] and DATA_RGB not in colours[first:], colours
        window._stop_btn.click()
        print(f"{board.label}: a sketch uses {len(pins)} pins, reads {len(readers)} more" +
              (" and lights the board's RGB LED" if board.rgb_pin is not None else ""))
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()


def check_radio(key) -> None:
    """A sketch with WiFi, a web server, Bluetooth, I2C and SPI at once, which needs the larger partitions. It joins the
    router, a second board joins its own network, a phone reads its value, and both displays show what it sends."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("MCU_SIM_EDITOR", "plain")
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor

    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QApplication

    from gui import theme
    from gui.main_window import MainWindow
    from gui.projects import new_project
    from sim.pinhub import MCU

    app = QApplication.instance() or QApplication([])
    theme.apply_application_theme(app, "light")
    window = MainWindow(project=new_project(board_key=key))
    window.show()
    sda, scl, sck, mosi, dc, reset = (21, 22, 18, 23, 16, 17) if key == "esp32" else (4, 5, 6, 7, 10, 3)
    router, phone, oled, tft = (window._add_part(kind, QPointF(300, 170 * row)) for row, kind in
                                enumerate(("wifi-router", "ble-phone", "oled", "tft-gmt130")))
    guest = window._add_part("board:esp32c3", QPointF(-400, 0))
    for pin, part, name in (("GND", oled, "GND"), ("3V3", oled, "VCC"), (sda, oled, "SDA"), (scl, oled, "SCL"),
                            ("GND", tft, "GND"), ("3V3", tft, "VCC"), (sck, tft, "SCK"), (mosi, tft, "SDA"),
                            (dc, tft, "DC"), (reset, tft, "RES")):
        assert window.scene.wire((MCU, str(pin)), (part, name)), (pin, name)
    window._programs[MCU].sketch.editor.setPlainText(f"const int SDA_ = {sda}, SCL_ = {scl}, SCK_ = {sck}, MOSI_ = {mosi}, "
                                                     f"DC_ = {dc}, RES_ = {reset};\n"
                                                     f"const uint8_t ballast[{90_000 if key == 'esp32' else 1}] = {{1}};" + r'''
#include <WiFi.h>
#include <WebServer.h>
#include <BLEDevice.h>
#include <BLE2902.h>
#include <Wire.h>
#include <SPI.h>
WebServer server(80);
void tft(uint8_t command, std::initializer_list<uint8_t> data) {
  digitalWrite(DC_, LOW); SPI.transfer(command); digitalWrite(DC_, HIGH);
  for (uint8_t one : data) SPI.write(one);
}
void setup() {
  Serial.begin(115200);
  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP("BoardNet", "boardpass");
  Serial.printf("networks %d, %d\n", WiFi.scanNetworks(), ballast[millis() % sizeof ballast]);
  WiFi.begin("Simulator", "12345678");
  while (WiFi.status() != WL_CONNECTED) delay(20);
  server.on("/", [] { server.send(200, "text/plain", "Hello from the board"); });
  server.begin();
  BLEDevice::init("Radio test");
  BLEService *service = BLEDevice::createServer()->createService("180F");
  BLECharacteristic *level = service->createCharacteristic("2A19", BLECharacteristic::PROPERTY_READ);
  level->setValue("57"); service->start();
  BLEDevice::getAdvertising()->addServiceUUID("180F"); BLEDevice::startAdvertising();
  Wire.begin(SDA_, SCL_);
  for (int address = 1; address < 127; address++) {
    Wire.beginTransmission(address);
    if (Wire.endTransmission() == 0) Serial.printf("I2C 0x%02X\n", address);
  }
  Wire.beginTransmission(0x3C); Wire.write(0); Wire.write(0xAF); Wire.endTransmission();
  pinMode(DC_, OUTPUT); pinMode(RES_, OUTPUT); digitalWrite(RES_, HIGH);
  SPI.begin(SCK_, -1, MOSI_, -1); SPI.beginTransaction(SPISettings(40000000, MSBFIRST, SPI_MODE3));
  tft(0x11, {}); tft(0x29, {}); tft(0x3A, {0x55}); tft(0x2C, {0xF8, 0x00, 0x07, 0xE0});
  uint16_t line[240]; for (auto &dot : line) dot = 0x001F;
  SPI.writePixels(line, sizeof line);
  SPI.endTransaction();
  Serial.println("ready");
}
void loop() {
  server.handleClient();
  delay(2);
}
''')
    window._programs[guest].sketch.editor.setPlainText(r'''#include <WiFi.h>
#include <HTTPClient.h>
void setup() {
  Serial.begin(115200);
  WiFi.begin("BoardNet", "boardpass");
}
void loop() {
  delay(200);
  if (WiFi.status() != WL_CONNECTED) return;
  HTTPClient http; http.begin("http://192.168.4.1/");
  if (http.GET() == 200) Serial.println("Guest read: " + http.getString());
}
''')
    air, host, visitor = window.engine.air, window._programs[MCU], window._programs[guest]
    shown = lambda program: program.serial.view.toPlainText()

    def until(condition, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            app.processEvents()
            if condition():
                return
            time.sleep(.01)
        raise AssertionError((air.status, shown(host), shown(visitor), host.sketch.console.toPlainText()[-3000:],
                              visitor.sketch.console.toPlainText()[-3000:]))

    try:
        window._play_btn.click()
        until(lambda: "ready" in shown(host) and "Guest read: Hello from the board" in shown(visitor), 1200)
        assert "networks 1" in shown(host) and "I2C 0x3C" in shown(host), shown(host)
        assert ("Huge APP" in host.sketch.console.toPlainText()) == (key == "esp32"), host.sketch.console.toPlainText()
        assert air.status[MCU].network == "Simulator" and air.status[MCU].access_point == "BoardNet"
        assert air.status[guest].network == "BoardNet" and window.engine.parts[router].boards().keys() == {MCU}
        until(lambda: air.status[MCU].page)
        assert not air.status[guest].page, "The visitor's sketch has no web server"
        with ThreadPoolExecutor(1) as browser:
            page = browser.submit(lambda: urllib.request.urlopen(f"http://127.0.0.1:{air.door(MCU)}/", timeout=8).read())
            until(page.done)
            assert page.result() == b"Hello from the board"
        parts = window.engine.parts
        until(lambda: list(parts[tft].ram[:3]) == [0xF800, 0x07E0, 0x001F] and parts[tft].display_on and parts[oled].display_on)
        until(lambda: parts[phone].view.found)
        assert len(parts[phone].nearby()) == 2, "The phone lists every board with Bluetooth"
        parts[phone].ask("open", parts[phone].view.found[0][0])
        until(lambda: parts[phone].view.state == "connected" and not parts[phone].view.message)
        level = next(one for one in parts[phone].view.characteristics if one.uuid == "0x2A19")
        parts[phone].ask("read", level.handle)
        until(lambda: any(one.value == b"57" for one in parts[phone].view.characteristics))
        window._pause_btn.click()
        until(lambda: host.esp.state == "paused")
        window._play_btn.click()
        until(lambda: host.esp.can_send)
        host.serial.clear()
        host.esp.reset()
        until(lambda: "ready" in shown(host), 30)
        window._stop_btn.click()
        until(lambda: host.esp.state == "stopped" and not air.status)
        print(f"{ESP_BOARDS[key].label}: WiFi, its own network, a web page, Bluetooth, I2C and SPI work in one sketch")
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()


def esp_window(key):
    """The app without a screen, with one board on the map."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("MCU_SIM_EDITOR", "plain")
    from PySide6.QtWidgets import QApplication

    from gui import theme
    from gui.main_window import MainWindow
    from gui.projects import new_project

    app = QApplication.instance() or QApplication([])
    theme.apply_application_theme(app, "light")
    window = MainWindow(project=new_project(board_key=key))
    window.show()
    return app, window


def check_web_page(key) -> None:
    """A web app: its page comes from the Web Bundle, the board joins the network of this computer, and the Web page of the
    board shows Preview before Play and the running page, which switches the LED, after it."""
    from sim import lan
    from sim.pinhub import MCU
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu")
    from gui import theme  # finds MCU Flasher's modules
    from main.qt.sketch_tools.browser import register_preview_scheme
    register_preview_scheme()
    assert theme.QApplication.instance() is None, "Qt takes the scheme before the application only"
    app, window = esp_window(key)
    from PySide6.QtCore import QPointF
    home = lan.Lan("10.77.8.2", "10.77.8.1", 24, "test")
    lan.current, lan.is_taken = (lambda: home), (lambda name: False)
    shots = os.environ.get("MCU_SIM_SHOTS")

    def until(condition, seconds=20):
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, (window.engine.air.status, program.serial.view.toPlainText()[-500:], program.sketch.console.toPlainText()[-2000:],
                                                 web and (viewer.status.text(), viewer.address.text()))
            app.processEvents()
            time.sleep(.005)

    def ask(script):
        found = []
        viewer.live.browser_page.runJavaScript(script, found.append)
        until(lambda: found)
        return found[0]

    program, pages, web = window._programs[MCU], window._board_pages, None
    tab = pages.indexOf(window._web_pages)
    try:
        assert not pages.isTabVisible(tab), "An ordinary sketch has no Web page"
        window._add_part("wifi-router", QPointF(400, 0))
        source = program.sketch.current_sketch()
        program.sketch.set_sketch(type(source)(r'''#include <WiFi.h>
#include <WebServer.h>
#include <LittleFS.h>
WebServer server(80), second(8123);
void setup() {
  Serial.begin(115200);
  Serial.println(LittleFS.begin(false) ? "files" : "no files");
  WiFi.begin("Simulator", "12345678");
  while (WiFi.status() != WL_CONNECTED) delay(50);
  server.on("/api/led", [] { server.send(200, "text/plain", "on"); });
  server.on("/", [] { File page = LittleFS.open("/index.html", "r"); server.streamFile(page, "text/html"); page.close(); });
  server.serveStatic("/", LittleFS, "/");
  second.on("/", [] { second.sendHeader("Access-Control-Allow-Origin", "*"); second.send(200, "text/plain", "second"); });
  server.begin(); second.begin();
  Serial.printf("http://%s via %s\n", WiFi.localIP().toString().c_str(), WiFi.gatewayIP().toString().c_str());
}
void loop() { server.handleClient(); second.handleClient(); }
''', source.name, {
            "data/index.html": '<!doctype html><title>Lamp</title><link rel="stylesheet" href="style.css"><h1>Lamp <span id=s>?</span></h1><script src="app.js"></script>',
            "data/style.css": "h1 { color: rgb(1, 2, 3) }",
            "data/app.js": "fetch('/api/led').then(r => r.text()).then(t => document.getElementById('s').textContent = t)"}))
        window._look_for_web_apps()
        web = program.web
        assert pages.isTabVisible(tab) and window.engine.air.ports[MCU] == (80, 8123), str(window.engine.air.ports)
        viewer = web.viewer
        window._open_page(window._web_pages)
        until(lambda: viewer.preview is not None and viewer.has_preview)
        assert viewer.page_picker.count() == 1 and "rgb(1, 2, 3)" in viewer._rendered, "Preview has the style and the script in place"
        if shots:
            [app.processEvents() or time.sleep(.01) for _ in range(150)]
            window.grab().save(shots + "/preview.png")
        window._play_btn.click()
        until(lambda: "http://" in program.serial.view.toPlainText(), 900)
        assert "The Web Bundle is in the board" in program.sketch.console.toPlainText(), program.sketch.console.toPlainText()
        log = program.serial.view.toPlainText()
        address = re.search(r"http://(10\.77\.8\.\d+) via 10\.77\.8\.1\b", log)
        assert address and "no files" not in log, log
        until(lambda: viewer.view_button.isChecked() and viewer.status.text() == "Device controls enabled", 30)
        assert viewer.address.text() == address[0].split()[0] + "/", viewer.address.text()
        until(lambda: ask("document.getElementById('s').textContent") == "on")
        assert ask("getComputedStyle(document.querySelector('h1')).color") == "rgb(1, 2, 3)" and ask("location.host") == address[1]
        ask("fetch('http://' + location.host + ':8123/').then(r => r.text()).then(t => window.other = t); 1")
        until(lambda: ask("window.other || ''") == "second")
        if shots:
            [app.processEvents() or time.sleep(.01) for _ in range(100)]
            window.grab().save(shots + "/view.png")
        window._stop_btn.click()
        until(lambda: viewer.live is None and "no page" in viewer.status.text())
        print(f"{ESP_BOARDS[key].label}: a web app from its Web Bundle, in Preview and at its address in the network")
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()


def check_card_and_touch(key) -> None:
    """A 2.8" board with its screen, touch layer and SD card on one bus: the sketch reads and writes files, tells what the
    screen says of itself, and draws where a finger is. The card has the files again after Stop."""
    app, window = esp_window(key)
    from PySide6.QtCore import QPointF

    from sim.pinhub import MCU
    sck, miso, mosi, cs, dc, reset, touch, card = (18, 19, 23, 15, 2, 4, 21, 5) if key in ("esp32", "esp32-devkit-v4") else (4, 5, 6, 7, 10, 3, 1, 0) if key == "esp32c3" else (12, 13, 11, 10, 9, 8, 7, 6)
    folder = tempfile.TemporaryDirectory()
    tft = window._add_part("tft-touch", QPointF(300, 0))
    window._set_properties(tft, {"folder": folder.name, "card": "test"})
    for pin, name in ((sck, "SCK"), (sck, "T_CLK"), (sck, "SD_SCK"), (miso, "MISO"), (miso, "T_DO"), (miso, "SD_MISO"),
                      (mosi, "MOSI"), (mosi, "T_DIN"), (mosi, "SD_MOSI"), (cs, "CS"), (dc, "DC"), (reset, "RESET"), (touch, "T_CS"),
                      (card, "SD_CS"), ("3V3", "VCC"), ("3V3", "LED"), ("GND", "GND")):
        assert window.scene.wire((MCU, str(pin)), (tft, name)), (pin, name)
    program = window._programs[MCU]
    program.sketch.editor.setPlainText(f"const int SCK_ = {sck}, MISO_ = {miso}, MOSI_ = {mosi}, CS_ = {cs}, DC_ = {dc}, RES_ = {reset}, "
                                       f"TOUCH_ = {touch}, CARD_ = {card};\n" + r'''
#include <SPI.h>
#include <SD.h>
#include <Adafruit_ILI9341.h>
#include <XPT2046_Touchscreen.h>
Adafruit_ILI9341 tft(&SPI, DC_, CS_, RES_);
XPT2046_Touchscreen ts(TOUCH_);
uint8_t block[6000];
void setup() {
  Serial.begin(115200);
  SPI.begin(SCK_, MISO_, MOSI_, -1);
  tft.begin();
  tft.setRotation(0);
  Serial.printf("id %02X%02X\n", tft.readcommand8(0xD3, 2), tft.readcommand8(0xD3, 3));
  tft.fillScreen(ILI9341_BLUE);
  ts.begin();
  ts.setRotation(0);
  if (!SD.begin(CARD_)) { Serial.println("no card"); return; }
  Serial.printf("size %llu\n", SD.cardSize());
  File file = SD.open("/starts.txt", FILE_APPEND);
  file.println("started");
  file.close();
  for (size_t i = 0; i < sizeof block; i++) block[i] = i * 7;
  SD.mkdir("/data");
  file = SD.open("/data/block.bin", FILE_WRITE);
  file.write(block, sizeof block);
  file.close();
  memset(block, 0, sizeof block);
  uint32_t before = millis();
  file = SD.open("/data/block.bin");
  int count = file.read(block, sizeof block), wrong = 0;
  for (int i = 0; i < count; i++) wrong += block[i] != (uint8_t)(i * 7);
  file.close();
  Serial.printf("read %d wrong %d in %lu ms\n", count, wrong, millis() - before);
  int lines = 0;
  file = SD.open("/starts.txt");
  while (file.available()) lines += file.read() == '\n';
  file.close();
  Serial.printf("starts %d\nready\n", lines);
}
void loop() {
  if (ts.touched()) {
    TS_Point p = ts.getPoint();
    int x = map(p.x, 240, 3860, 0, 240), y = map(p.y, 240, 3860, 0, 320);
    tft.fillCircle(x, y, 4, ILI9341_WHITE);
    Serial.printf("touch %d %d\n", x, y);
  }
  delay(100);
}
''')
    part, shown = window.engine.parts[tft], lambda: program.serial.view.toPlainText()

    def until(condition, seconds=20):
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, (shown(), part.state(), program.sketch.console.toPlainText()[-3000:])
            app.processEvents()
            time.sleep(.005)

    try:
        for start in 1, 2:
            program.serial.clear()
            window._play_btn.click()
            until(lambda: "ready" in shown() or "no card" in shown() or "No such file or directory" in program.sketch.console.toPlainText(), 900)
            assert "No such file or directory" not in program.sketch.console.toPlainText(), "this check needs Adafruit's ILI9341 and the XPT2046_Touchscreen library"
            log = shown()
            assert "id 9341" in log and "size 3999" in log and "read 6000 wrong 0" in log and f"starts {start}\n" in log, log
            window.engine.set_slider(tft, "touch", (60, 250))
            until(lambda: "touch" in shown())
            window.engine.set_slider(tft, "touch", None)
            x, y = map(int, re.search(r"touch (\d+) (\d+)", shown()).groups())
            assert abs(x - 60) < 3 and abs(y - 250) < 3, (x, y)
            until(lambda: part.ram[250 * 240 + 239 - 60] == 0xFFFF)
            assert part.ram[0] == 0x001F
            window._stop_btn.click()
            until(lambda: program.esp.state == "stopped" and part.slot.image is None)
        print(f"{ESP_BOARDS[key].label}: screen, touch and SD card share a bus, and the files are there after Stop. "
              + re.search(r"read .*", log)[0])
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()
        folder.cleanup()


def check_pixels(key: str) -> None:
    """Adafruit's library lights the RGB LED on the board, and a ring with a strip behind it. The core's own call does the first, too."""
    app, window = esp_window(key)
    from PySide6.QtCore import QPointF

    from sim.pinhub import MCU
    board = ESP_BOARDS[key]
    data, second = (16, 17) if board.machine == "esp32" else (2, 3) if key == "esp32c3" else (4, 5)
    supply = "VIN" if key in ("esp32", "esp32s3") else "5V"
    ring, strip, other = (window._add_part(kind, QPointF(300, y)) for kind, y in (("neopixel-ring-24", 0), ("neopixel-strip-8", 300), ("neopixel", 500)))
    for pin, uid, name in ((data, ring, "DIN"), (second, other, "DIN"), *(row for uid in (ring, strip, other) for row in ((supply, uid, "VCC"), ("GND", uid, "GND")))):
        assert window.scene.wire((MCU, str(pin)), (uid, name)), (pin, name)
    assert window.scene.wire((ring, "DOUT"), (strip, "DIN"))
    program = window._programs[MCU]
    on_board = board.rgb_pin
    program.sketch.editor.setPlainText(f"const int DATA = {data}, SECOND = {second}, BOARD = {-1 if on_board is None else on_board};\n" + r'''
#include <Adafruit_NeoPixel.h>
Adafruit_NeoPixel line(32, DATA, NEO_GRB + NEO_KHZ800), one(1, SECOND, NEO_GRB + NEO_KHZ800), own(1, BOARD, NEO_GRB + NEO_KHZ800);
void setup() {
  Serial.begin(115200);
  line.begin();
  one.begin();
  if (BOARD >= 0) own.begin();
}
void loop() {
  static int turn = 0;
  for (int i = 0; i < 32; i++) line.setPixelColor(i, i, 2 * i, turn);
  line.show();
  one.setPixelColor(0, 10, turn, 30);
  one.show();
  if (BOARD >= 0) {
    if (turn % 2) { own.setPixelColor(0, 200, 100, turn); own.show(); }
    else neopixelWrite(BOARD, 1, 2, turn);
  }
  Serial.printf("turn %d\n", turn);
  turn = (turn + 1) % 250;
  delay(100);
}
''')
    parts, shown = window.engine.parts, lambda: program.serial.view.toPlainText()
    seen = set()

    def until(condition, seconds=20):
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, (shown()[-300:], parts[ring].state(), program.esp.rgb, seen, program.sketch.console.toPlainText()[-3000:])
            app.processEvents()
            if on_board is not None and on_board in program.esp.rgb:
                seen.add(program.esp.rgb[on_board] >> 8)
            time.sleep(.005)

    try:
        window._play_btn.click()
        until(lambda: "turn 5" in shown(), 900)
        colors = parts[ring].colors + parts[strip].colors
        assert all(colors[3 * i:3 * i + 2] == bytes((2 * i, i)) for i in range(32)), colors.hex(" ", 3)
        assert len(set(colors[2::3])) == 1 and colors[2] > 0, "All of them come from one picture"
        assert parts[other].colors[1:] == bytes((10, 30)), parts[other].colors
        if on_board is not None:
            until(lambda: {0x64C8, 0x0201} <= seen)
        window._stop_btn.click()
        until(lambda: program.esp.state == "stopped")
        print(f"{board.label}: 32 NeoPixels on one wire, one on another" + (", and the RGB LED of the board" if on_board is not None else ""))
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()


def check_keypad(key: str, library: bool = False, python: bool = False) -> None:
    """A scan sets a column and reads the rows a microsecond later. It finds each key, two at once and no other, on every chip.

    ``library`` takes the one named Keypad, if it is installed. Without it the sketch does the same steps by itself, in
    Arduino C++ or in MicroPython."""
    app, window = esp_window(key)
    from PySide6.QtCore import QPointF

    from gui.sketch_project import Sketch
    from sim.pinhub import MCU
    rows, columns = ((0, 1, 3, 4), (5, 6, 7, 10)) if key == "esp32c3" else ((4, 5, 6, 7), (15, 16, 17, 18)) if key == "esp32s3" else ((13, 14, 27, 26), (25, 33, 32, 23))
    pad = window._add_part("keypad-4x4", QPointF(300, 0))
    for side, pins in ("R", rows), ("C", columns):
        for number, pin in enumerate(pins, 1):
            assert window.scene.wire((MCU, str(pin)), (pad, f"{side}{number}")), pin
    program = window._programs[MCU]
    pins = f"byte rowPins[4] = {{{', '.join(map(str, rows))}}}, colPins[4] = {{{', '.join(map(str, columns))}}};\n"
    program.sketch.editor.setPlainText("#include <Keypad.h>\n" * library + pins + r'''
char keys[4][4] = {{'1', '2', '3', 'A'}, {'4', '5', '6', 'B'}, {'7', '8', '9', 'C'}, {'*', '0', '#', 'D'}};
void report(const String &down) {
  static String before;
  if (down != before) Serial.println("down " + down + ".");
  before = down;
}
''' + (r'''
Keypad keypad(makeKeymap(keys), rowPins, colPins, 4, 4);
void setup() { Serial.begin(115200); Serial.println("ready"); }
void loop() {
  static bool now[16];
  if (keypad.getKeys())
    for (byte i = 0; i < LIST_MAX; i++)
      if (keypad.key[i].stateChanged && keypad.key[i].kchar)
        now[keypad.key[i].kcode] = keypad.key[i].kstate == PRESSED || keypad.key[i].kstate == HOLD;
  String down;
  for (byte i = 0; i < 16; i++) if (now[i]) down += keys[i / 4][i % 4];
  report(down);
  delay(1);
}
''' if library else r'''
void setup() {
  Serial.begin(115200);
  for (byte row : rowPins) pinMode(row, INPUT_PULLUP);
  Serial.println("ready");
}
void loop() {
  String down;
  for (byte row = 0; row < 4; row++)
    for (byte col = 0; col < 4; col++) {
      pinMode(colPins[col], OUTPUT);
      digitalWrite(colPins[col], LOW);
      if (digitalRead(rowPins[row]) == LOW) down += keys[row][col];
      digitalWrite(colPins[col], HIGH);
      pinMode(colPins[col], INPUT);
    }
  report(down);
  delay(1);
}
'''))
    if python:
        program.sketch.set_sketch(Sketch(f"rows, columns = {rows}, {columns}\n" + '''
from machine import Pin
import time
rows = [Pin(pin, Pin.IN, Pin.PULL_UP) for pin in rows]
columns = [Pin(pin, Pin.IN) for pin in columns]
before = None
print("ready")
while True:
    down = ""
    for row, keys in zip(rows, ("123A", "456B", "789C", "*0#D")):
        for column, name in zip(columns, keys):
            column.init(Pin.OUT, value=0)
            if not row.value():
                down += name
            column.value(1)
            column.init(Pin.IN)
    if down != (before or ""):
        print("down " + down + ".")
        before = down
    time.sleep_ms(1)
''', "main.py", title="Keys"))
    shown = lambda: program.serial.view.toPlainText()
    part = window.engine.parts[pad]

    def until(condition, seconds=20):
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, (shown()[-300:], part.state(), program.sketch.console.toPlainText()[-3000:])
            app.processEvents()
            time.sleep(.005)

    def wait(seconds):
        end = time.monotonic() + seconds
        until(lambda: time.monotonic() > end, seconds + 5)

    try:
        window._play_btn.click()
        until(lambda: "ready" in shown(), 900)
        wait(1)
        assert "down" not in shown(), shown()[-300:]
        names = [name for line in part.KEYS for name in line]
        for name in names:
            window.engine.press(pad, True, name)
            until(lambda: f"down {name}." in shown())
            wait(.15)
            window.engine.press(pad, False, name)
            until(lambda: shown().rstrip().endswith("down ."))
            wait(.15)
        said = [line for line in shown().splitlines() if line.startswith("down")]
        assert said == [line for name in names for line in (f"down {name}.", "down .")], said
        for name in "13":
            window.engine.hold(pad, True, name)
            wait(.3)
        until(lambda: shown().rstrip().endswith("down 13."))
        window.engine.hold(pad, True, "4")  # three corners of a rectangle join the fourth
        until(lambda: shown().rstrip().endswith("down 1346."))
        window._stop_btn.click()
        until(lambda: program.esp.state == "stopped")
        assert not part.down, "A stop lets every key up"
        print(f"{ESP_BOARDS[key].label}: 16 keys of a keypad, two at once and a ghost" + ", with the library Keypad" * library + ", in MicroPython" * python)
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()


PYTHON_PARTS = '''
from machine import ADC, I2C, PWM, Pin, SDCard, SoftI2C, SoftSPI, SPI
import framebuf, neopixel, os, sys, time

for bus in (SoftI2C(sda=Pin(SDA), scl=Pin(SCL)), I2C(0, sda=Pin(SDA), scl=Pin(SCL), freq=400000)):
    print("found", [hex(one) for one in bus.scan()])
screen = bytearray(1025)
picture = framebuf.FrameBuffer(memoryview(screen)[1:], 128, 64, framebuf.MONO_VLSB)
screen[0] = 0x40
for command in b"\\xae\\x20\\x00\\x8d\\x14\\xa1\\xc8\\xaf":
    bus.writeto(0x3C, bytes((0x80, command)))
picture.text("Hi", 0, 0)
picture.fill_rect(100, 40, 20, 20, 1)
bus.writeto(0x3C, screen)

chosen, data, reset = Pin(CS, Pin.OUT, value=1), Pin(DC, Pin.OUT), Pin(RES, Pin.OUT, value=1)
card_select = Pin(CARD, Pin.OUT, value=1)
def tft(command, body=b"", answer=0):
    chosen(0)
    data(0)
    spi.write(bytes((command,)))
    data(1)
    if body:
        spi.write(body)
    got = spi.read(answer) if answer else b""
    chosen(1)
    return got
for spi in (SoftSPI(baudrate=500000, sck=Pin(SCK), mosi=Pin(MOSI), miso=Pin(MISO)),
            SPI(1, baudrate=20000000, sck=Pin(SCK), mosi=Pin(MOSI), miso=Pin(MISO))):
    print("screen", tft(0xD3, answer=4))
tft(0x11)
tft(0x3A, b"\\x55")
tft(0x36, b"\\x08")  # this glass has blue and red the other way round
tft(0x29)
tft(0x2C, b"\\xf8\\x00\\x07\\xe0" + b"\\x00\\x1f" * 2000)

strip = neopixel.NeoPixel(Pin(STRIP), 8)
for at in range(8):
    strip[at] = (at, 20 * at, 255 - at)
strip.write()
sensor = ADC(Pin(POT), atten=ADC.ATTN_11DB)
servo = PWM(Pin(SERVO), freq=50, duty_u16=6554)  # 2 ms
print("ready")
while True:
    print("volts", sensor.read_uv() // 1000)
    time.sleep_ms(200)
'''


def check_python_parts(key: str) -> None:
    """One MicroPython sketch with an OLED, a TFT, a NeoPixel strip, a potentiometer and a servo, on both kinds of bus."""
    app, window = esp_window(key)
    from PySide6.QtCore import QPointF

    from gui.sketch_project import Sketch
    from sim.pinhub import MCU
    names = "SDA", "SCL", "SCK", "MOSI", "MISO", "CS", "DC", "RES", "CARD", "STRIP", "POT", "SERVO"
    pins = dict(zip(names, (8, 9, 4, 6, 5, 7, 10, 3, 20, 1, 0, 21) if key == "esp32c3" else
                    (8, 9, 12, 11, 13, 10, 14, 15, 16, 17, 4, 18) if key == "esp32s3" else (21, 22, 18, 23, 19, 5, 2, 4, 13, 25, 34, 26)))
    if key == "esp32c3":  # 20 and 21 are the port that the test reads
        pins |= {"CARD": 2, "SERVO": 2}
    oled, screen, strip, pot, servo = (window._add_part(kind, QPointF(300 + 260 * (row % 2), 220 * row)) for row, kind in
                                       enumerate(("oled", "tft-touch", "neopixel-strip-8", "pot", "servo")))
    wires = [(pins["SDA"], oled, "SDA"), (pins["SCL"], oled, "SCL"), ("3V3", oled, "VCC"), ("GND", oled, "GND"),
             (pins["SCK"], screen, "SCK"), (pins["MOSI"], screen, "MOSI"), (pins["MISO"], screen, "MISO"), (pins["CS"], screen, "CS"),
             (pins["DC"], screen, "DC"), (pins["RES"], screen, "RESET"), ("3V3", screen, "VCC"), ("3V3", screen, "LED"), ("GND", screen, "GND"),
             (pins["STRIP"], strip, "DIN"), ("GND", strip, "GND"), (pins["POT"], pot, "W"), ("3V3", pot, "VCC"), ("GND", pot, "GND"),
             (pins["SERVO"], servo, "SIG"), ("GND", servo, "GND")]
    volts = next(pad.name for pad in window.scene.board.pads() if pad.name in ("VIN", "5V"))
    for pin, part, name in (*wires, (volts, strip, "VCC"), (volts, servo, "VCC")):
        assert window.scene.wire((MCU, str(pin)), (part, name)), (pin, name)
    program, parts = window._programs[MCU], window.engine.parts
    program.sketch.set_sketch(Sketch("".join(f"{name} = {pin}\n" for name, pin in pins.items()) + PYTHON_PARTS, "main.py", title="Parts"))
    shown = lambda: program.serial.view.toPlainText()

    def until(condition, seconds=20):
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, (shown()[-1500:], program.sketch.console.toPlainText()[-1500:])
            app.processEvents()
            time.sleep(.005)

    try:
        window._play_btn.click()
        until(lambda: "ready" in shown(), 60)
        assert shown().count("found ['0x3c']") == 2, shown()
        assert shown().count("screen b'\\x00\\x00\\x93A'") == 2, shown()
        until(lambda: parts[oled].display_on and parts[screen].display_on)
        until(lambda: list(parts[screen].ram[:3]) == [0xF800, 0x07E0, 0x001F])
        until(lambda: parts[servo].state()["powered"] and abs(parts[servo].state()["angle"] - 141) < 3)
        until(lambda: "volts 1650" in shown())
        assert parts[strip].state()["colors"][:6] == bytes((0, 0, 255, 20, 1, 254)), parts[strip].state()  # green comes first
        print(f"{ESP_BOARDS[key].label}: an OLED, a TFT, a strip, a potentiometer and a servo work in MicroPython")
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        check_flash_images(Path(folder))
        os.environ["MCU_SIM_BUILD_CACHE"] = str(Path(folder) / "builds")
    print("ESP32 flash image checks passed")
    if "--qemu" in sys.argv:
        check_nothing_left()
        check_qemu()
    if "--sketches" in sys.argv:
        check_linked_sketches("esp32s3")
        check_linked_sketches("esp32c3")
        check_linked_sketches("uno")
        for key in ESP_BOARDS:
            check_every_pin(key)
    for key in (name for name in ("esp32", "esp32s3") if "--radio" in sys.argv or f"--radio={name}" in sys.argv):
        check_radio(key)
    for key in (name for name in ESP_BOARDS if "--card" in sys.argv or f"--card={name}" in sys.argv):
        check_card_and_touch(key)
    for key in (name for name in ESP_BOARDS if "--pixels" in sys.argv or f"--pixels={name}" in sys.argv):
        check_pixels(key)
    for key in (name for name in ESP_BOARDS if "--keypad" in sys.argv or f"--keypad={name}" in sys.argv):
        check_keypad(key, "--library" in sys.argv)
    for key in (name for name in ESP_BOARDS if "--python" in sys.argv or f"--python={name}" in sys.argv):
        check_keypad(key, python=True)
        check_python_parts(key)
    for key in (name for name in ("esp32", "esp32s3") if "--web" in sys.argv or f"--web={name}" in sys.argv):
        check_web_page(key)
