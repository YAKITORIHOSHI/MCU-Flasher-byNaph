"""SPI flash regression checks. Pass --qemu to exercise the desktop UART with real QEMU."""

from __future__ import annotations

import os
import struct
import sys
import tempfile
import time
from pathlib import Path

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
    s3 = board.machine == "esp32s3"
    adc1, adc2, led_pin, servo_pin = (5, 12, 47, 40) if s3 else (34, 25, 23, 18)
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
    slider = window.parts_panel.findChild(QSlider)
    slider.setValue(25)

    example = Path(__file__).resolve().parents[2] / "examples" / "Esp32AnalogPwm"
    assert window._load_firmware(str(example / f"{board.machine}-analog-pwm.bin"))
    assert window.engine.part(servo).state()["powered"]

    scale = 3100 if s3 else 2450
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
    window._replace_project(*new_project())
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
            circuit, sketch, name, label = new_project(board_key=key)
            example = UART_EXAMPLES.get(board.machine)
            if example is not None:
                output, input_pin = EXAMPLE_GPIO[board.machine]
                for kind, position in (("led", (560, 117)), ("resistor", (433, 205)), ("button", (460, 295))):
                    circuit.add_part(create_part(kind, kind), QPointF(*position))
                assert circuit.wire((MCU, str(output)), ("resistor", "1"))
                assert circuit.wire(("resistor", "2"), ("led", "A"))
                assert circuit.wire(("led", "K"), (MCU, "GND"))
                assert circuit.wire((MCU, str(input_pin)), ("button", "P"))
            else:
                circuit.board.usb_enabled = False
                circuit.add_part(create_part("dc-supply", "supply", {"voltage": 4.7}), QPointF(430, 200))
                assert circuit.wire(("supply", "V+"), (MCU, "5V"))
                assert circuit.wire(("supply", "GND"), (MCU, "GND"))
            window._replace_project(circuit, sketch, name, label)
            session = window._programs[MCU].esp
            serial = window.serial_panel
            assert window.scene.board.esp == board and window.view.isVisible()
            assert not window._speed_action.isVisible()
            if example is not None:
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
                serial.eol.setCurrentIndex(serial.eol.findData("\n"))
                serial.input.setText("Built-in example")
                lamps = window.scene.board.lamps
                assert lamps["on"] == 1
                quiet = [lamp for lamp in lamps if lamp != "on"]
                until(lambda: not any(lamps[lamp] for lamp in quiet))
                serial.send_button.click()
                for lamp in reversed(quiet):  # it receives the line, then sends the echo
                    until(lambda: lamps[lamp])
                until(lambda: "Echo: Built-in example" in serial.view.toPlainText())

            firmware = example if board.machine == "esp32s3" else fixtures / f"micropython-{board.machine}.bin"
            if not firmware.is_file():  # These large images are not part of the simulator.
                if example is None:
                    print(f"{board.label} skipped: {firmware.name} is not here")
                    continue
                firmware = example
            assert window._load_firmware(str(firmware))
            if example is None:
                assert session.state == "empty" and window._status_text == "waiting for power"
                assert window._can_edit_properties(window.engine.part("supply"))
                window._prop_changed("supply", "voltage", 5.0)
            else:
                assert window.scene.board.usb_connected
            log = serial.view.toPlainText
            is_echo = firmware == example
            marker = "UART0 ready" if is_echo else ">>> "
            until(lambda: session.filename == firmware.name and marker in log() and session.can_send)
            if example is None:
                assert window.engine.board_power[MCU].source == "5V" and not window.scene.board.usb_connected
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
            window._replace_project(*new_project())
            assert not session._process.processId() and not flash_dir.exists()
            assert window._speed_action.isVisible()
            print(f"{board.label} firmware boot, UART round trip and QEMU controls passed")
            if example:
                window._replace_project(*new_project(board_key=key))
                check_analog_pwm(window, board, until)
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()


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
        assert all(not peers for peers in window._uart_links.values())
        assert window.scene.wire((MCU, "GND"), (receiver_id, "GND"))
        assert window._uart_links == {MCU: (receiver_id,), receiver_id: (MCU,)}
        with tempfile.TemporaryDirectory() as folder:
            window._set_usb_enabled(receiver_id, False)
            snapshot = window._circuit_snapshot()
            path = Path(folder) / "Linked.mcusim"
            schematic.save(path, snapshot)
            assert schematic.snapshot(*schematic.load(path)) == snapshot
            window._set_usb_enabled(receiver_id, True)
        window._play_btn.click()
        until(lambda: "UART round trip passed" in sender.serial.view.toPlainText(), seconds=150)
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


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        check_flash_images(Path(folder))
        os.environ["MCU_SIM_BUILD_CACHE"] = str(Path(folder) / "builds")
    print("ESP32 flash image checks passed")
    if "--qemu" in sys.argv:
        check_qemu()
    if "--sketches" in sys.argv:
        check_linked_sketches("esp32s3")
        check_linked_sketches("uno")
