"""The ATtiny25/45/85 with sketches that ATTinyCore 1.5.2 compiled, on the chip alone and in a circuit.

  arduino-cli compile --fqbn ATTinyCore:avr:attinyx5:chip=85,clock=16pll <sketch>

Run:  python selftest/test_attiny.py
"""

import os
import sys
from math import isclose
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sim.avr.attiny import AVR_BOARDS
from sim.avr.machine import UNO_RESET
from sim.engine import SimulatorEngine
from sim.firmware import load_firmware
from sim.isp import WIRES
from sim.parts import create_part
from sim.pinhub import MCU, board_pin
from sim.power import ATTINYS

SKETCHES = Path(__file__).resolve().parent / "sketches"
MS = 16_000


def chip(sketch, key="attiny85"):
    """A chip that runs this sketch, and what each of its pins has put out: (milliseconds, level or None)."""
    kind = AVR_BOARDS[key]
    machine = kind(load_firmware(SKETCHES / f"{sketch}.hex", kind.FLASH_BYTES)[0])
    seen = {pin: [] for pin in kind.PINS}

    def look(level, _old):
        for pin, edges in seen.items():
            now = level >> pin & 1 if machine.port_b.last_ddr >> pin & 1 else None
            if not edges or edges[-1][1] != now:
                edges.append((machine.cpu.cycles / MS, now))

    machine.port_b.listeners.append(look)
    machine.volts = {4: 1.25, 1: 5.0}
    machine.attach_volts(lambda pin: machine.volts.get(pin, 0.0), lambda: 5.0)
    return machine, seen


def bytes_sent(edges, rate=9600):
    """The bytes of a serial line: a start bit, eight bits from the lowest up and a stop bit."""
    level_at = lambda ms: next((level for at, level in reversed(edges) if at <= ms), 1)
    found, end, bit = [], 0.0, 1000 / rate
    for at, level in edges:
        if level == 0 and at >= end and level_at(at - bit / 9) != 0:  # a pin that is not driven yet rests high
            found.append(sum(level_at(at + (n + 1.5) * bit) << n for n in range(8)))
            end = at + 9.5 * bit
    return bytes(found)


def check_units() -> None:
    for key in ATTINYS:
        machine, seen = chip(f"tiny{key[-2:]}", key)
        machine.set_external_input(2, True)
        machine.set_external_input(1, True)
        machine.run_cycles(20 * MS)
        for level in (False, True, False, True):
            machine.set_external_input(2, level)
            machine.run_cycles(MS)
        bit = 16e6 / 9600
        for level in (0, *(ord("A") >> n & 1 for n in range(8)), 1):
            machine.volts[1] = 5.0 * level  # its Serial listens with the comparator
            machine.set_external_input(1, bool(level))
            machine.run_cycles(round(bit))
        machine.run_cycles(500 * MS)
        assert machine.eeprom.mem[:3] == bytes((0, 1, 2)), (key, machine.eeprom.mem[:3])  # 1.25 of 5 V is 256
        blink = [(at, level) for at, level in seen[3] if at > 20]
        assert [level for _, level in blink] == [1, 0, 1] and all(
            isclose(at, wanted, abs_tol=1.5) for (at, _), wanted in zip(blink, (100, 200, 500))), (key, blink)
        assert isclose(machine.pin_info(4)["duty"], 64 / 255, abs_tol=.01), machine.pin_info(4)
        assert bytes_sent(seen[0]) == b"HiB", (key, bytes_sent(seen[0]))
    print("millis, analogRead, analogWrite, EEPROM, interrupts and Serial work on each ATtiny")


def check_nap() -> None:
    machine, seen = chip("tinynap")
    machine.run_cycles(3500 * MS)
    assert [level for _, level in seen[3]][-3:] == [1, 0, 1], seen[3]
    assert isclose(seen[3][-1][0] - seen[3][-2][0], 1024, rel_tol=.01), seen[3]
    print("The watchdog wakes it from power-down")


def bench(sketch, wires, parts=(), supply="5V", key="attiny85"):
    engine = SimulatorEngine()
    engine.configure_boards({"uno": "uno", "tiny": key})
    for part in parts:
        engine.add_part(part)
    pin = lambda board, name: (MCU, board_pin(board, name))
    engine.set_wires([(pin("uno", supply), pin("tiny", "5V")), (pin("uno", "GND"), pin("tiny", "GND")), *wires(pin)])
    engine.load_firmware(str(SKETCHES / f"{sketch}.hex"), board_id="tiny")
    return engine, engine.unos["tiny"].machine


def check_wire() -> None:
    oled = create_part("oled", "oled")
    engine, machine = bench("tinywire", lambda pin: [
        (("oled", "SDA"), pin("tiny", 0)), (("oled", "SCL"), pin("tiny", 2)),
        (("oled", "VCC"), pin("uno", "5V")), (("oled", "GND"), pin("uno", "GND"))], [oled])
    engine.run_slice(400 * MS)
    assert machine.pin_info(3)["level"] and not machine.pin_info(4)["level"], "Only the display's address answers"
    assert oled.display_on and [oled.fb[page * 128 + 5] for page in range(8)] == [0, 0xFF] * 4, oled.fb[5::128].hex()
    print("Wire reaches an I2C display over PB0 and PB2")


def check_spi() -> None:
    for lamp in (False, True):  # with a lamp on the data line every bit goes through the nets, without one whole bytes do
        display, got = create_part("tft-gmt130", "tft"), []
        display.spi_bytes = lambda data, _idle: got.extend(data)
        display.spi_byte = lambda byte, *_: got.append(byte)
        engine, _ = bench("tinyspi", lambda pin: [
            (("tft", "SCK"), pin("tiny", 2)), (("tft", "SDA"), pin("tiny", 1)), (("tft", "DC"), pin("tiny", 3)),
            (("tft", "VCC"), pin("uno", "5V")), (("tft", "GND"), pin("uno", "GND")), (("tft", "RES"), pin("uno", "5V")),
            *([(("led", "A"), pin("tiny", 1))] if lamp else [])], [display, *([create_part("led", "led")] if lamp else [])])
        engine.run_slice(20 * MS)
        assert bytes(got[:4]) == b"\xa5\x3c\xa5\x3c", (lamp, got)
    print("SPI reaches a display over PB1 and PB2")


def check_programming() -> None:
    """An Uno with Arduino's own ArduinoISP sketch writes a program into a blank chip, over the wires alone."""
    image = bytes(load_firmware(SKETCHES / "tiny85.hex", 8192)[0]).rstrip(b"\xff")

    def program(key="attiny85", sketch="arduinoisp", without=None, sent=image):
        engine, said = SimulatorEngine(), []
        engine.configure_boards({"uno": "uno", "tiny": key})
        pin = lambda board, name: (MCU, board_pin(board, name))
        engine.set_wires([(pin("uno", "5V"), pin("tiny", "5V")), (pin("uno", "GND"), pin("tiny", "GND")),
                          *((pin("uno", pad), pin("tiny", UNO_RESET if leg is None else leg)) for _, pad, name, leg in WIRES
                            if name != without)])
        engine.on("chip_upload", lambda **news: said.append(news))
        engine.load_firmware(str(SKETCHES / f"{sketch}.hex"), board_id="uno")
        engine.start({"uno", "tiny"})
        engine.program_chip("uno", "tiny", sent)
        for _ in range(100):
            engine.run_slice(100 * MS)
            if said and (said[-1]["done"] or said[-1]["problem"]):
                return engine, said[-1]["problem"]
        raise AssertionError(said)

    engine, problem = program()
    tiny = engine.unos["tiny"]
    assert not problem and tiny.flash.rstrip(b"\xff") == image and engine.runs("tiny") and tiny.loader is None, problem
    engine.run_slice(120 * MS)
    assert tiny.machine.pin_info(3)["mode"] == "out", "The chip runs its new program"
    engine.set_usb_power(())
    engine.set_usb_power({"uno"})
    assert tiny.flash.rstrip(b"\xff") == image, "It keeps its program without power"
    for name in ("RESET", "PB0", "PB1", "PB2"):
        engine, problem = program(without=name)
        assert "Nothing answers on the wires" in problem and not engine.unos["tiny"].flash, (name, problem)
    engine, problem = program("attiny45", sent=image[:64])
    assert not problem and engine.unos["tiny"].flash[:64] == image[:64], problem
    engine, problem = program(sketch="io")
    assert "ArduinoISP" in problem and not engine.unos["tiny"].flash, problem
    print("An Uno with ArduinoISP programs the chip over RESET, PB0, PB1 and PB2, and says what is missing")


def check_power() -> None:
    engine, machine = bench("tiny85", lambda pin: [], supply="3V3")
    engine.run_slice(120 * MS)
    assert engine.board_power["tiny"].ready and isclose(engine.hub.pin_voltage(board_pin("tiny", 3)), 3.3, abs_tol=.05), (
        engine.board_power["tiny"], engine.hub.pin_voltage(board_pin("tiny", 3)))
    engine.set_usb_power(())
    assert not engine.powered("tiny"), "It takes power from its VCC pin alone"

    engine = SimulatorEngine()
    engine.configure_boards({"tiny": "attiny85"})
    engine.add_part(create_part("dc-supply", "supply", {"voltage": 9.0}))
    engine.set_wires([(("supply", "V+"), (MCU, board_pin("tiny", "5V"))), (("supply", "GND"), (MCU, board_pin("tiny", "GND")))])
    engine.load_firmware(str(SKETCHES / "tiny85.hex"), board_id="tiny")
    for _ in range(40):
        engine.advance_stress(.1)
    title, detail, broken = engine.alerts["tiny"]
    assert broken and "VCC" in detail, (title, detail)
    print("It runs from 3.3 to 5 V at VCC, never from USB, and 9 V destroys it")


if __name__ == "__main__":
    check_units()
    check_nap()
    check_wire()
    check_spi()
    check_programming()
    check_power()
