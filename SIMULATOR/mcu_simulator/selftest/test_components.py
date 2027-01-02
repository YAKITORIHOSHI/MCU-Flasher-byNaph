"""Every kind of part under a real Arduino sketch: what it shows, and that a burned board and its parts come
back with Reset alone, without another upload.

The sketches and their builds are in selftest/sketches. Rebuild one with
  arduino-cli compile --fqbn arduino:avr:uno --libraries <folder with Adafruit SSD1306, GFX, BusIO and Servo> <sketch>
"""

from __future__ import annotations

import sys
import time
from itertools import product
from math import exp
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from sim import waves
from sim.avr import peripherals as p
from sim.engine import SimulatorEngine
from sim.esp32 import ESP_BOARDS
from sim.parts import create_part
from sim.pinhub import MCU, board_pin
from sim.power import input_limits
from sim.tools import AvrAssembler

G, V = (MCU, "GND"), (MCU, "5V")
SDA, SCL = 18, 19
BITS_595 = ("15", "1", "2", "3", "4", "5", "6", "7")  # QA to QH


def bench(parts, wires, boards=None):
    engine = SimulatorEngine()
    if boards:
        engine.configure_boards(boards)
    for pid, (kind, props) in parts.items():
        engine.add_part(create_part(kind, pid, props))
    engine.set_wires([tuple((MCU, end) if not isinstance(end, tuple) else end for end in wire) for wire in wires])
    engine.serial = bytearray()
    engine.on("serial_tx", lambda byte, **_: engine.serial.append(byte))
    return engine


def run(engine, seconds):
    end = engine.cpu_cycles() + int(seconds * engine.freq)
    while engine.cpu_cycles() < end:
        assert engine.run_slice(160_000), "the board stopped"


def printed(engine):
    """The last whole line the sketch printed."""
    lines = bytes(engine.serial).decode().split("\r\n")
    engine.serial.clear()
    return lines[-2]


def power(pid, vcc="VCC"):
    return [(V, (pid, vcc)), (G, (pid, "GND"))]


def through(resistor, pin, target):
    return [(pin, (resistor, "1")), ((resistor, "2"), target)]


def level(engine, pid, pin):
    return engine.hub.nets[engine.hub.term_net[(pid, pin)]].level


def rgb(parts):
    return [round(value, 1) for value in parts["rgb"].state()["channels"].values()]


def oled(engine):
    part = engine.parts["o"]
    assert part.display_on
    lit = [(x, page) for page in range(8) for x in range(128) if part.fb[page * 128 + x]]
    return part.fb[:8] == b"\xff" * 8 and part.fb[-1] == 0x80, len(lit)


def scroll(engine):
    return [x for x, column in enumerate(engine.parts["o"].fb) if column]


def lcd(engine):
    part = engine.parts["l"]
    heart = ["".join(".#"[dot] for dot in row) for row in part.glyph(1)]
    letter = ["".join(".#"[dot] for dot in row) for row in part.glyph(ord("H"))]
    return ["".join(map(chr, row)) for row in part.render()], heart[1:3], letter[:4]


def tft(engine):
    """Every dot that the sketch lit, as {(column, row): color}."""
    part = engine.parts["d"]
    words = memoryview(part.picture()).cast("H")
    return part.state()["on"], part.low_clock, {(at % 240, at // 240): word for at, word in enumerate(words) if word}


def servos(engine):
    return [round(engine.parts[pid].angle) for pid in "ab"]


def basics(engine):
    """Read a potentiometer and an LDR, then hold a button that starts a tone and let it go."""
    parts = engine.parts
    seen = [printed(engine), rgb(parts), parts["z"].state()["frequency"]]
    parts["b"].set_pressed(True)
    run(engine, .12)
    seen += [printed(engine)[0], round(parts["z"].state()["frequency"], -1)]
    parts["b"].set_pressed(False)
    run(engine, .12)
    return seen + [printed(engine)[0], parts["z"].state()["frequency"]]


def spi(engine):
    parts = engine.parts
    engine.serial.clear()
    run(engine, .05)
    seen = [printed(engine)]
    parts["b"].set_pressed(True)
    run(engine, .05)
    seen.append(printed(engine))
    parts["b"].set_pressed(False)
    return seen + [[level(engine, "r", pin) for pin in BITS_595], rgb(parts),
                   round(parts["z"].state()["frequency"], -2)]


def shift(engine):
    return printed(engine), [level(engine, "r", pin) for pin in BITS_595]


R = ("resistor", None)
OLED_WIRES = [(SDA, ("o", "SDA")), (SCL, ("o", "SCL")), *power("o")]
TFT_WIRES = [((MCU, "3V3"), ("d", "VCC")), (G, ("d", "GND")), (13, ("d", "SCK")), (11, ("d", "SDA")),
             (10, ("d", "DC")), (9, ("d", "RES"))]
TFT_DOTS = {**{(x, y): 0xF800 for x in (10, 11, 12) for y in (20, 21)}, (239, 239): 0x07E0,
            (239, 5): 0x001F, (239, 6): 0x001F, (0, 0): 0x001F, (100, 100): 0xFFE0}
REGISTER = [*power("r"), (V, ("r", "10")), (G, ("r", "13"))]
CASES = {
    "oled": ({"o": ("oled", None)}, OLED_WIRES, oled, .5, (True, 21)),
    "scroll": ({"o": ("oled", {"height": "32"})}, OLED_WIRES, scroll, .7, [6, 7, 8, 9]),
    "lcd": ({"l": ("lcd", {"cols": "20", "rows": "4"})},
            [(12, ("l", "RS")), (11, ("l", "E")), *zip((5, 4, 3, 2), (("l", f"D{bit}") for bit in range(4, 8))),
             *power("l")], lcd, .2,
            (["Hello, World!       ", "Row two 1234567\x01    ", "Third row           ", "                 end"],
             [".#.#.", "#####"], ["#...#", "#...#", "#...#", "#####"])),
    "lcdi2c": ({"l": ("lcd-i2c", {"cols": "20", "rows": "4"})}, [(SDA, ("l", "SDA")), (SCL, ("l", "SCL")), *power("l")],
               lcd, .2, (["Hello, World!       ", "Row two 1234567\x01    ", "Third row           ", "                 end"],
                         [".#.#.", "#####"], ["#...#", "#...#", "#...#", "#####"])),
    "tft": ({"d": ("tft-gmt130", None)}, TFT_WIRES, tft, .1, (True, False, TFT_DOTS)),
    "servo2": ({"a": ("servo", None), "b": ("servo", None), "s": R},
               [*through("s", 9, ("a", "SIG")), (10, ("b", "SIG")), *power("a"), *power("b")], servos, 1.0, [150, 30]),
    "dht": ({"d": ("dht22", {"temperature": -7.5, "humidity": 61.2})}, [(2, ("d", "DATA")), *power("d")],
            printed, 1.2, "61.20 -7.50"),
    "dht11": ({"d": ("dht11", {"temperature": 23.6, "humidity": 61.2})}, [(2, ("d", "DATA")), *power("d")],
              printed, 1.3, "silent 61.0 24.0"),
    "sonar": ({"h": ("hcsr04", {"distance": 58})}, [(7, ("h", "TRIG")), (8, ("h", "ECHO")), *power("h")],
              lambda engine: round(float(printed(engine))), .3, 58),
    "io": ({"b": ("button", None), "p": ("pot", {"percent": 25}), "q": ("ldr", None), "z": ("buzzer", None),
            "rgb": ("rgbled", None), "r1": R, "r2": R, "r3": R},
           [(2, ("b", "P")), (14, ("p", "W")), *power("p"), (15, ("q", "S")), *power("q"), (6, ("z", "S")),
            (G, ("z", "GND")), *through("r1", 9, ("rgb", "R")), *through("r2", 10, ("rgb", "G")),
            *through("r3", 11, ("rgb", "B")), (G, ("rgb", "COM"))],
           basics, .2, ["0 256 438", [1.0, .5, 0.0], 0.0, "1", 1000.0, "0", 0.0]),
    "more": ({"r": ("ic-74hc595", None), "b": ("button", None), "pd": ("resistor", {"ohms": 10_000}),
              "z": ("buzzer", None), "rgb": ("rgbled", {"common": "anode"}), "r1": R, "r2": R, "r3": R},
             [(11, ("r", "14")), (10, ("r", "12")), (13, ("r", "11")), *REGISTER, (V, ("b", "C")), (2, ("b", "P")),
              *through("pd", 2, G), (7, ("z", "S")), (G, ("z", "GND")), (V, ("rgb", "COM")),
              *through("r1", 3, ("rgb", "R")), *through("r2", 5, ("rgb", "G")), *through("r3", 6, ("rgb", "B"))],
             spi, .1, ["0", "1", [1, 1, 0, 0, 0, 0, 1, 1], [1.0, .5, 0.0], 4000.0]),
    "shift": ({"r": ("ic-74hc595", None), "s": ("ic-74hc165", None)},
              [(4, ("r", "14")), (3, ("r", "12")), (5, ("r", "11")), *REGISTER, (6, ("s", "1")), (7, ("s", "2")),
               (8, ("s", "9")), *power("s"), (G, ("s", "15")), (G, ("s", "10")),
               *((V if index % 2 else G, ("s", pin))
                 for index, pin in enumerate(("11", "12", "13", "14", "3", "4", "5", "6")))],
              shift, .15, ("AA", [1, 0, 1, 0, 0, 1, 0, 1])),
}


def test_sketch(name):
    parts, wires, look, seconds, expected = CASES[name]
    engine = bench(parts, wires)
    engine.load_firmware(HERE / "sketches" / f"{name}.hex")
    run(engine, seconds)
    seen = look(engine)
    assert seen == expected, f"{name}: {seen} instead of {expected}"

    # The board and every part burn out. Reset alone must bring all of it back.
    engine.damaged_boards.add(MCU)
    for part in engine.parts.values():
        part.broken = True
    engine.refresh_power()
    engine._update_after_damage(list(engine.parts.values()))
    assert not engine.start(), "a burned board runs"
    engine.run_idle(.2)
    engine.reset()
    engine.serial.clear()
    assert engine.start(), "Reset did not repair the board"
    run(engine, seconds)
    seen = look(engine)
    assert seen == expected, f"{name} after Reset: {seen} instead of {expected}"


def test_dht_limits():
    """Both sensors in the same air: each tells what it can measure, and measures only as often as it can."""
    air = {"temperature": 61.27, "humidity": 12.34}
    small, large = (create_part(kind, kind, air) for kind in ("dht11", "dht22"))
    assert small.reading() == (50, 20) and large.reading() == (61.3, 12.3)
    small.props["temperature"] = large.props["temperature"] = -7.5
    assert small.reading() == (0, 20) and large.reading() == (-7.5, 12.3)
    parts, wires, look, _, _ = CASES["dht"]
    engine = bench(parts, wires)
    engine.load_firmware(HERE / "sketches" / "dht.hex")  # it asks twice a second
    run(engine, 1.2)
    engine.part("d").set_prop("temperature", 30.0)
    engine.serial.clear()
    run(engine, .6)
    assert look(engine) == "61.20 -7.50", f"measured again too soon: {look(engine)}"
    run(engine, 1.4)
    assert look(engine) == "61.20 30.00", f"kept an old reading: {look(engine)}"


def test_memory():
    """The EEPROM keeps its bytes over a reset, and an analog reading fits in ten bits and in eight."""
    engine = bench({"p": ("pot", {"percent": 80})}, [(14, ("p", "W")), *power("p")])
    engine.load_firmware(HERE / "sketches" / "eeprom.hex")
    run(engine, .1)
    assert bytes(engine.serial) == b"42 7 255 123456789 818 204\r\n", bytes(engine.serial)
    engine.reset(preserve_circuit=True)
    assert engine.machine.eeprom.mem[3:6] == b"\x2a\x07\xff"


def test_display_pins():
    """The pins of a display besides its data, and an ST7789 that shares its wires with another part."""
    names = [("l", f"D{bit}") for bit in range(4, 8)]
    wires = [(12, ("l", "RS")), (11, ("l", "E")), *zip((5, 4, 3, 2), names), *power("l")]
    for contrast, light, lit in ((G, V, True), (V, G, False)):
        engine = bench({"l": ("lcd", {"cols": "20", "rows": "4"}), "r": ("resistor", {"ohms": 220})},
                       [*wires, (contrast, ("l", "VO")), (G, ("l", "K")), *through("r", light, ("l", "A"))])
        engine.load_firmware(HERE / "sketches" / "lcd.hex")
        run(engine, .1)
        state = engine.parts["l"].state()
        assert (state["contrast"] == 1.0, state["light"] > .4) == (lit, lit) and state["contrast"] in (0, 1), state
    knob = bench({"l": ("lcd-i2c", None)}, power("l")).parts["l"]
    seen = []
    for volts in (0, .9, 2.0, 5.0):
        knob.set_prop("contrast_knob", volts)
        seen.append((knob.state()["contrast"], knob.state()["shadow"]))
    assert seen[:2] == [(1.0, 1.0), (1.0, 0.0)] and 0 < seen[2][0] < 1 and seen[3] == (0.0, 0.0), seen
    unread = bench({"l": ("lcd", {"cols": "20", "rows": "4"})}, [*wires, (V, ("l", "RW"))])
    unread.load_firmware(HERE / "sketches" / "lcd.hex")
    run(unread, .1)
    assert not unread.parts["l"].display_on, "R/W is HIGH, so the display does not listen"

    shared = bench({"d": ("tft-gmt130", None), "r": ("resistor", None)},
                   [*TFT_WIRES, (G, ("d", "BLK")), *through("r", 13, G)])
    shared.load_firmware(HERE / "sketches" / "tft.hex")
    run(shared, .1)
    assert shared.unos[MCU].machine.spi.sink is None and tft(shared) == (True, False, TFT_DOTS), tft(shared)
    assert shared.parts["d"].state()["light"] == 0.0


def test_shifted_display():
    """An ST7789 behind the buffers of a 74HC4050, as on a real 3.3 V display. It must cost no more than a direct wire."""
    lines = [(13, "3", "2", "SCK"), (11, "5", "4", "SDA"), (10, "7", "6", "DC"), (9, "9", "10", "RES")]
    direct = {pin: end for pin, end in TFT_WIRES if isinstance(pin, int)}
    assert direct == {pin: ("d", name) for pin, _, _, name in lines}, direct
    wires = [wire for wire in TFT_WIRES if not isinstance(wire[0], int)] + [(("u", "GND"), G)]
    for pin, enters, leaves, name in lines:
        wires += (pin, ("u", enters)), (("u", leaves), ("d", name))
    engine = bench({"d": ("tft-gmt130", None), "u": ("ic-74hc4050", None)}, [*wires, ((MCU, "3V3"), ("u", "VCC"))])
    engine.load_firmware(HERE / "sketches" / "tft.hex")
    run(engine, .1)
    assert tft(engine) == (True, False, TFT_DOTS), tft(engine)
    spi, slow = engine.unos[MCU].machine.spi, bench({"d": ("tft-gmt130", None)}, TFT_WIRES)
    assert spi.sink is engine.parts["d"].waiting, "the display gets whole bytes"
    slow._rewire_i2c = lambda: None  # every bit through the nets
    slow.load_firmware(HERE / "sketches" / "tft.hex")
    run(slow, .1)
    assert slow.unos[MCU].machine.spi.sink is None and slow.parts["d"].ram == engine.parts["d"].ram
    engine.set_wires([wire for wire in engine.wires if ("u", "VCC") not in wire])
    engine.reset()
    engine.start()
    run(engine, .1)
    assert spi.sink is None and not engine.parts["d"].display_on, "a buffer without its supply lets nothing through"


def test_resistors():
    ohms = lambda value: ("resistor", {"ohms": value})
    volts = lambda engine, pin=14: engine.hub.pin_voltage(pin)
    divider = bench({"a": ohms(10_000), "b": ohms(20_000)}, [*through("a", V, 14), *through("b", 14, G)])
    assert abs(volts(divider) - 10 / 3) < 1e-3 and divider.hub.mcu_input_level(14) == 1
    divider.parts["b"].set_prop("ohms", 1000)
    assert abs(volts(divider) - 5 / 11) < 1e-3 and divider.hub.mcu_input_level(14) == 0

    up = bench({"r": ohms(10_000)}, through("r", V, 2))
    assert up.hub.mcu_input_level(2) == 1 and not up.hub.mcu_input_floating(2)
    down = bench({"r": ohms(1000)}, through("r", G, 2))
    down.hub.mcu_update(2, mode="pullup", pull=True)
    assert down.hub.mcu_input_level(2) == 0, "1k to ground beats the internal pull-up"

    ladder = bench({**{f"bit{bit}": ohms(20_000) for bit in range(3)}, "end": ohms(20_000),
                    "low": ohms(10_000), "high": ohms(10_000)},
                   [wire for bit in range(3) for wire in through(f"bit{bit}", 2 + bit, (f"bit{bit}", "2"))
                    if wire[0] != wire[1]]
                   + [*through("end", ("bit0", "2"), G), *through("low", ("bit0", "2"), ("bit1", "2")),
                      *through("high", ("bit1", "2"), ("bit2", "2")), (("bit2", "2"), 14)])
    for value in range(8):
        for bit in range(3):
            ladder.hub.mcu_update(2 + bit, mode="out", level=value >> bit & 1)
        assert abs(volts(ladder) - 5 * value / 8) < 1e-3, value

    esp = bench({"r": ohms(1000)}, [((MCU, board_pin("esp", 4)), ("r", "1")), (("r", "2"), 14)],
                {MCU: "uno", "esp": "esp32"})
    esp.hub.mcu_update(board_pin("esp", 4), mode="out", level=1)
    assert abs(volts(esp) - 3.3) < 1e-6, "an ESP32 pin drives 3.3 V through a resistor"


def wait(engine, seconds):
    """Let the circuit go on without a program."""
    before = engine.cpu_cycles()
    engine._esp_cycles = before + round(seconds * engine.freq)
    engine._tick_parts(before)


def reads(engine, pin, times=300):
    """The share of digital reads, one each millisecond, that see HIGH."""
    seen = 0
    for _ in range(times):
        wait(engine, .001)
        seen += engine.hub.mcu_input_level(pin)
    return seen / times


def test_inputs():
    """A loose input wanders until something holds it: a resistor, a pressed button or the internal pull-up."""
    ohms = lambda value: ("resistor", {"ohms": value})
    for engine in (bench({}, []), bench({"b": ("button", None)}, [(2, ("b", "P")), (V, ("b", "C"))]),
                   bench({"r": ohms(10_000)}, [(2, ("r", "1"))])):
        assert .2 < reads(engine, 2) < .8, "nothing holds this pin"
        assert not engine.alerts, "and no notice says so"
    for rail, away, idle in ((V, G, 0), (G, V, 1)):  # pull-down, pull-up; the button takes any leg of each side
        for near, far in (("P", "C"), ("P2", "C2")):
            engine = bench({"b": ("button", None), "r": ohms(10_000)},
                           [(2, ("b", near)), (rail, ("b", far)), *through("r", 2, away)])
            assert reads(engine, 2, 50) == idle and engine.hub.pin_voltage(2) == 5 * idle
            engine.parts["b"].set_pressed(True)
            assert reads(engine, 2, 50) == 1 - idle
            engine.parts["b"].set_pressed(False)
            assert reads(engine, 2, 50) == idle
    across = bench({"b": ("button", None)}, [(V, ("b", "C")), (("b", "C2"), 2)])
    assert reads(across, 2, 20) == 1, "both legs of a side always connect"
    held = bench({"b": ("button", None)}, [(2, ("b", "P"))])
    held.hub.mcu_update(2, mode="pullup", pull=True)
    assert reads(held, 2, 50) == 1
    held.parts["b"].set_pressed(True)
    assert reads(held, 2, 50) == 0

    # The same on an ESP32: a button to ground without a resistor is loose with INPUT, and only its sketch can hold it.
    esp = bench({"b": ("button", None)}, [(42, ("b", "P")), (("b", "C"), G)], {MCU: "esp32s3"})
    clock = 0
    for up, down, idle in ((0, 0, None), (1 << 42, 0, 1), (0, 1 << 42, 0)):
        seen = []
        for _ in range(400):
            clock += 1_000_000
            esp.apply_esp_gpio(clock, 0, 0, up, down, {})
            net = esp.hub.nets[esp.hub.term_net[MCU, 42]]
            seen.append(esp.hub.input_level(net))
        assert (net.loose is not None) == (idle is None), (up, down, net.loose)
        assert .2 < sum(seen) / len(seen) < .8 if idle is None else set(seen) == {idle}, (up, down, sum(seen))
    esp.parts["b"].set_pressed(True)
    assert esp.hub.input_level(esp.hub.nets[esp.hub.term_net[MCU, 42]]) == 0


def test_shorts():
    """5 V straight to ground takes the board down until the short is gone. A shorted pin burns the board."""
    engine = bench({"b": ("button", None)}, [(V, ("b", "P")), (G, ("b", "C"))])
    engine.load_firmware(HERE / "sketches" / "shift.hex")
    run(engine, .01)
    engine.parts["b"].set_pressed(True)
    assert not engine.powered(MCU) and not engine.start() and "Short circuit" in engine.alerts[MCU][0]
    engine.parts["b"].set_pressed(False)
    assert engine.powered(MCU) and engine.start() and not engine.alerts
    assert not bench({}, [(V, G)]).powered(MCU)
    rail = bench({}, [((MCU, "3V3"), G)])
    assert rail.powered(MCU) and rail.hub.nets[rail.hub.term_net[(MCU, "3V3")]].shorted, "the Uno runs on 5 V"
    assert not bench({}, [((MCU, board_pin("e", "3V3")), (MCU, board_pin("e", "GND")))], {"e": "esp32"}).powered("e")
    engine = bench({}, [(8, G)])
    engine.hub.mcu_update(8, mode="out", level=1)
    for _ in range(20):
        engine.advance_stress(.1)
    assert MCU in engine.damaged_boards


def test_rgb_mix():
    """Each color follows its own PWM value, whichever lead is shared and wherever the resistors sit."""
    mix = {9: 255, 10: 128, 11: 20}
    for common, rail in (("cathode", G), ("anode", V)):
        engine = bench({"rgb": ("rgbled", {"common": common}), "r": R, "g": R, "b": R},
                       [(rail, ("rgb", "COM")), *(wire for pin, name in zip(mix, "RGB")
                                                  for wire in through(name.lower(), pin, ("rgb", name)))])
        for pin, value in mix.items():
            duty = value / 255 if common == "cathode" else 1 - value / 255
            engine.hub.mcu_update(pin, mode="out", level=int(duty > 0), duty=duty if 0 < duty < 1 else None, freq=490)
        for _ in range(100):
            wait(engine, .001)
            engine.parts["rgb"].sample_light(engine.cpu_cycles())
        shown = engine.parts["rgb"].state()["display_channels"].values()
        assert [round(value * 255) for value in shown] == list(mix.values()), (common, list(shown))
    shared = bench({"rgb": ("rgbled", None), "r": R}, [(9, ("rgb", "B")), (10, ("rgb", "G")), (11, ("rgb", "R")), *through("r", ("rgb", "COM"), G)])
    shared.hub.mcu_update(9, mode="out", level=1)
    alone = shared.parts["rgb"].state()["channels"]["B"]
    shared.hub.mcu_update(10, mode="out", level=1)
    both = shared.parts["rgb"].state()["channels"]
    assert alone > .9 and .4 < both["B"] == both["G"] < .6, "one resistor for all colors shares its current"
    shared.hub.mcu_update(11, mode="out", level=1)
    colors = shared.parts["rgb"].state()["channels"]
    assert colors["R"] > .9 and max(colors["G"], colors["B"]) < .01, "red needs a volt less, so it leaves the others nothing"


def test_gates():
    """Every AND and OR gate with a button per input, on its datasheet pins, plus open and pulsing inputs."""
    quad = ((3, (1, 2)), (6, (4, 5)), (8, (9, 10)), (11, (12, 13)))
    chips = {"ic-74hc08": (all, quad), "ic-74hc32": (any, quad),
             "ic-74hc4075": (any, ((6, (3, 4, 5)), (9, (1, 2, 8)), (10, (11, 12, 13))))}
    for kind, (rule, gates) in chips.items():
        for out, inputs in gates:
            engine = bench({"u": (kind, None), "l": ("led", None), "r": R,
                            **{f"b{pin}": ("button", None) for pin in inputs},
                            **{f"d{pin}": ("resistor", {"ohms": 10_000}) for pin in inputs}},
                           [*power("u"), *through("r", ("u", str(out)), ("l", "A")), (("l", "K"), G),
                            *(wire for pin in inputs for wire in (
                                (V, (f"b{pin}", "P")), ((f"b{pin}", "C"), ("u", str(pin))),
                                *through(f"d{pin}", ("u", str(pin)), G)))])
            for pressed in product((False, True), repeat=len(inputs)):
                for pin, down in zip(inputs, pressed):
                    engine.parts[f"b{pin}"].set_pressed(down)
                assert (engine.parts["l"].brightness > .9) == rule(pressed), (kind, out, pressed)
    for kind, open_input in (("ic-74hc08", .5), ("ic-74hc32", 1)):
        engine = bench({"u": (kind, None)}, [*power("u"), (V, ("u", "1")), (("u", "3"), 4), (5, ("u", "4")), (V, ("u", "5")),
                                             (("u", "6"), 6)])
        assert abs(reads(engine, 4) - open_input) < .3, f"{kind}: an open input is LOW and HIGH in turn"
        engine.hub.mcu_update(5, mode="out", level=1, duty=.25, freq=490)
        assert engine.hub.pin_voltage(6) == (1.25 if kind == "ic-74hc08" else 5), "a gate passes PWM on"


def test_ac():
    """The AC supply swings through zero, shares no ground unless wired, and breaks a board it is wired to."""
    parts = {"s": ("ac-supply", {"voltage": 3, "frequency": 50}), "l": ("led", None), "r": ("resistor", {"ohms": 220})}
    wires = [*through("r", ("s", "V~"), ("l", "A")), (("l", "K"), ("s", "GND"))]
    engine = bench(parts, [*wires, (("s", "GND"), G)])
    seen, light = [], []
    for _ in range(400):  # ten cycles
        wait(engine, .0005)
        seen.append(engine.hub.volts(("s", "V~")))
        light.append(engine.parts["l"].brightness)
    assert abs(max(seen) - 4.24) < .02 and abs(min(seen) + 4.24) < .02 and abs(sum(seen)) < 1
    assert abs((sum(volts ** 2 for volts in seen) / len(seen)) ** .5 - 3) < .02, "the setting is the RMS voltage"
    assert max(light) > .5 and light.count(0.0) > 200, "an LED lights in one half of each cycle at most"
    state = engine.parts["s"].state()
    assert state["mode"] == "AC" and state["volts"] == 3 and .001 < state["amps"] < .006
    assert not engine.alerts
    apart = bench(parts, [*wires, (("s", "V~"), 14)])
    assert apart.hub.nets[apart.hub.term_net[(MCU, 14)]].ref != apart.hub.nets[apart.hub.term_net[G]].ref
    engine.parts["s"].set_prop("voltage", 12)
    engine.set_wires([*engine.wires, (("s", "V~"), V)])
    for _ in range(20):
        engine.advance_stress(.1)
    assert MCU in engine.damaged_boards
    engine.parts["s"].set_prop("enabled", False)
    assert engine.parts["s"].state()["volts"] == 0


def settle(engine, seconds):
    for _ in range(round(seconds / .002)):
        engine.run_idle(.002)
        engine.advance_stress(.002)
    return engine.measure()


def test_capacitors():
    """A capacitor charges through its resistor, and with diodes it smooths, doubles and pumps a voltage up."""
    supply = {"voltage": 5}
    rc = bench({"s": ("dc-supply", supply), "r": ("resistor", {"ohms": 1000}), "c": ("capacitor-electrolytic", {"capacitance": 100})},
               [*through("r", ("s", "V+"), ("c", "+")), (("c", "-"), ("s", "GND"))])
    for seconds, part in ((.1, 1 - exp(-1)), (.1, 1 - exp(-2)), (.8, 1)):
        settle(rc, seconds)
        assert abs(rc.parts["c"].volts - 5 * part) < .03, (rc.parts["c"].volts, 5 * part)
    rc.set_wires([wire for wire in rc.wires if ("s", "V+") not in wire])
    settle(rc, .5)
    assert rc.parts["c"].volts > 4.9, "without a way back it keeps its charge"
    rc.set_live(False)
    assert rc.parts["c"].volts == 0

    ac = {"voltage": 12, "frequency": 50}
    parts = {"s": ("ac-supply", ac), "a": ("diode", None), "b": ("diode", None), "l": ("resistor", {"ohms": 10_000}),
             "c": ("capacitor-electrolytic", {"capacitance": 100}), "d": ("capacitor-electrolytic", {"capacitance": 100, "rating": 50})}
    doubler = bench(parts, [(("s", "V~"), ("c", "-")), (("c", "+"), ("a", "K")), (("a", "A"), ("s", "GND")),
                            (("c", "+"), ("b", "A")), (("b", "K"), ("d", "+")), (("d", "-"), ("s", "GND")),
                            (("d", "+"), ("l", "1")), (("l", "2"), ("s", "GND"))])
    load = settle(doubler, 2).part("l")
    assert 30 < load.volts < 32.6, f"{load.volts} V behind a doubler at 12 V RMS, with its peak at 17 V"
    assert abs(load.amps - load.volts / 10_000) < 1e-6 and not load.ac

    pump = bench({"a": ("diode-schottky", None), "b": ("diode-schottky", None), "c": ("capacitor-ceramic", {"capacitance": 1000}),
                  "d": ("capacitor-electrolytic", {"capacitance": 10}), "r": ("resistor", {"ohms": 100_000})},
                 [(9, ("c", "1")), (V, ("a", "A")), (("a", "K"), ("c", "2")), (("c", "2"), ("b", "A")), (("b", "K"), ("d", "+")),
                  (("d", "-"), G), (("d", "+"), ("r", "1")), (("r", "2"), G)])
    pump.hub.mcu_update(9, mode="out", level=1, duty=.5, freq=1000)
    settle(pump, 1)
    assert 9.6 < pump.parts["d"].volts < 9.9, f"a charge pump lifts 5 V to {pump.parts['d'].volts} V"

    wrong = bench({"s": ("dc-supply", {"voltage": 12}), "c": ("capacitor-electrolytic", None), "t": ("capacitor-tantalum", {"rating": 6})},
                  [(("s", "V+"), ("c", "-")), (("c", "+"), ("s", "GND")), (("s", "V+"), ("t", "+")), (("t", "-"), ("s", "GND"))])
    settle(wrong, 6)
    assert wrong.parts["c"].broken and wrong.parts["t"].broken
    assert "Reverse polarity" in wrong.alerts["c"][1] and "Overvoltage" in wrong.alerts["t"][1]


def test_repeated_wave():
    """A rectifier that came to rest repeats its cycle instead of working it out, and nobody can tell from its values."""
    line, neutral, plus, minus = ("s", "V~"), ("s", "GND"), ("c", "+"), ("c", "-")

    def run(alike):
        with patch.object(waves, "ALIKE_CYCLES", alike):
            engine = bench({"s": ("ac-supply", {"voltage": 6, "frequency": 60}), **{f"d{at}": ("diode", None) for at in range(4)},
                            "c": ("capacitor-electrolytic", {"capacitance": 100}), "r": ("resistor", {"ohms": 1000}),
                            "l": ("led", None), "k": ("resistor", {"ohms": 1000}), "b": ("button", None)},
                           [(line, ("d0", "K")), (line, ("d1", "A")), (neutral, ("d2", "K")), (neutral, ("d3", "A")), (("d0", "A"), minus),
                            (("d2", "A"), minus), (("d1", "K"), plus), (("d3", "K"), plus), *through("r", plus, minus),
                            (plus, ("b", "P")), *through("k", ("b", "C"), ("l", "A")), (("l", "K"), minus)])
            values, repeated = [], []
            for change in (lambda: None, lambda: engine.parts["b"].set_pressed(True), lambda: engine.parts["s"].set_prop("voltage", 9)):
                change()
                engine.refresh_power()
                for _ in range(500):
                    engine.run_idle(.001)
                    engine.advance_stress(.001)
                    values.append([engine.parts["c"].volts, engine.hub.volts(plus), engine.hub.volts(minus)])
                measured = engine.measure()
                values.append([1000 * measured.part(part).amps for part in ("s", "d0", "r", "l")])
                repeated.append(any(wave.repeats for wave in engine.hub._waves.values()))
            return values, repeated

    (repeats, share), (worked_out, never) = run(waves.ALIKE_CYCLES), run(10 ** 9)
    assert share == [True] * 3 and never == [False] * 3, (share, never)
    assert repeats[-1][3] > 3, repeats[-1]  # the LED went on, and shines brighter with more volts
    for at, (one, other) in enumerate(zip(repeats, worked_out)):
        # The capacitor's charge is the same. A net can be a part of a step ahead, and the pulses of the supply fall there.
        limits = (.02, .5, .5) if len(one) == 3 else (.05 * other[0], .05 * other[1], .05 * other[2], .05 * other[3] + .01)
        assert all(abs(a - b) <= limit for a, b, limit in zip(one, other, limits)), (at, one, other)


def test_supply_behind_parts():
    """Boards and modules run from a rectifier, a Zener diode or a plain diode, and load it."""
    def rectified(ohms, volts=6, key="esp32s3"):
        parts = {"s": ("ac-supply", {"voltage": volts, "frequency": 60}), **{f"d{at}": ("diode-schottky", None) for at in range(4)},
                 "c": ("capacitor-electrolytic", {"capacitance": 3300}), "r": ("resistor", {"ohms": ohms, "watts": 2.0}),
                 "z": ("diode-zener", {"voltage": 4.8}), "o": ("capacitor-electrolytic", {"capacitance": 470}), "t": ("tft-gmt130", None),
                 "m": ("multimeter", None)}
        line, neutral, plus, vin, three = ("s", "V~"), ("s", "GND"), ("c", "+"), (MCU, "5V"), (MCU, "3V3")
        # The bridge's minus is the board's ground, and the AC supply has a ground of its own.
        engine = bench(parts, [(line, ("d0", "K")), (line, ("d1", "A")), (neutral, ("d2", "K")), (neutral, ("d3", "A")),
                               (("d0", "A"), G), (("d2", "A"), G), (("d1", "K"), plus), (("d3", "K"), plus), (("c", "-"), G),
                               *through("r", plus, vin), (("z", "K"), vin), (("z", "A"), G), (("o", "+"), vin), (("o", "-"), G),
                               (("m", "V"), vin), (("m", "COM"), G), (three, ("t", "VCC")), (G, ("t", "GND"))], {MCU: key})
        engine.set_usb_power(())
        return engine

    bare = SimulatorEngine(usb_power=False)
    bare.set_live(False)
    assert "Use USB" in bare.planned_power(())[MCU].describe("uno")
    good = rectified(33)
    assert not good.powered(MCU)
    good.set_live(False)
    assert "through other parts" in good.planned_power(())[MCU].describe("esp32s3")
    good.set_wires([wire for wire in good.wires if ("r", "1") not in wire])
    assert "Use USB" in good.planned_power(())[MCU].describe("esp32s3")
    good = rectified(33)
    settle(good, .5)

    clock = 0

    def pump(engine, seconds, step=.002):  # an ESP32 that runs moves the time on with its samples
        nonlocal clock
        for _ in range(round(seconds / step)):
            clock += round(step * 1e9)
            engine.apply_esp_gpio(clock, 0, 0, 0, 0, {})
            engine.run_idle(step)

    pump(good, .5)
    power, load = good.board_power[MCU], good.measure().part("r")
    assert power.ready and power.source == "5V" and 4.4 <= power.volts <= 5.1, power
    assert 6.5 < good.parts["c"].volts < 8.1 and good.parts["t"].powered, good.parts["c"].volts
    assert load.amps > .055, f"the board and its display are a load: {load}"
    each = [good.measure().part(f"d{at}") for at in range(4)]
    assert max(one.amps for one in each) - min(one.amps for one in each) < 2e-3 and not any(one.ac for one in each), each
    # Turning a meter or pressing a button builds the paths anew, and the board does not notice, however slowly it reports.
    for mode in ("A", "V", "W", "OFF"):
        good.parts["m"].set_prop("mode", mode)
        for _ in range(3):
            pump(good, .03, .03)
            assert good.powered(MCU) and good.board_power[MCU].volts > 4.4, (mode, good.board_power[MCU])
    # USB beside the supply changes nothing, and neither does unplugging it, at any moment of the wave.
    for at in range(24):
        good.set_usb_power((MCU,) if at % 2 == 0 else ())
        pump(good, .0037, .0037)
        assert good.powered(MCU) and good.board_power[MCU].source == "5V", (at, good.board_power[MCU])
    # Without the supply the board runs as long as USB is plugged in, also when the capacitors are not empty yet.
    for at in range(6):
        good.set_usb_power((MCU,))
        good.parts["s"].set_prop("enabled", False)
        pump(good, .4 + .003 * at, .003)
        assert good.board_power[MCU].source == "USB", (at, good.board_power[MCU])
        good.set_usb_power(())
        pump(good, .3, .003)
        assert not good.powered(MCU), (at, good.board_power[MCU])
        good.set_usb_power((MCU,))
        assert good.powered(MCU), (at, good.board_power[MCU])
        good.parts["s"].set_prop("enabled", True)
        good.parts["m"].set_prop("mode", ("V", "A", "W", "OFF")[at % 4])
        pump(good, 1)
        assert good.powered(MCU), (at, good.board_power[MCU])
        good.set_usb_power(())  # the supply is up, so the board runs on without a restart
        for _ in range(100):
            assert good.board_power[MCU].source == "5V" and good.powered(MCU), (at, good.board_power[MCU])
            pump(good, .005, (.005, .0025)[at % 2])
    good.parts["s"].set_prop("enabled", False)
    pump(good, 1)
    assert not good.powered(MCU) and not good.parts["t"].powered, good.board_power[MCU]
    pump(good, 8, .01)
    assert not good.hub.fed.get((good.hub.term_net[MCU, "5V"], good.hub.term_net[G])), f"a supply that is off leaves {good.hub.fed}"

    # A little less voltage is enough too: a real board's regulator still makes 3 V or more from it.
    for key in ("uno", *ESP_BOARDS):
        low = rectified(22 if key == "esp32-cam" else 33, 5, key)  # its camera and PSRAM need more current
        settle(low, .5)
        for _ in range(100):
            pump(low, .02, .004)
            assert low.powered(MCU) and low.parts["t"].powered, (key, low.board_power[MCU])
        assert 3.6 < low.board_power[MCU].volts < 4.5, (key, low.board_power[MCU])

    weak = rectified(330)
    settle(weak, 1)
    assert not weak.powered(MCU) and "gets only" in weak.board_power[MCU].describe("esp32s3"), weak.board_power[MCU]
    weak.set_usb_power((MCU,))
    assert weak.powered(MCU) and weak.board_power[MCU].source == "USB", "a supply that is too weak leaves the board to USB"

    # A bench supply right on the pin, switched off and on again, sees what it feeds once and not twice.
    direct = bench({"s": ("dc-supply", {"voltage": 5}), "t": ("tft-gmt130", None)},
                   [(("s", "V+"), V), (("s", "GND"), G), ((MCU, "3V3"), ("t", "VCC")), (G, ("t", "GND"))], {MCU: "esp32s3"})
    direct.set_usb_power(())
    before = direct.parts["s"].state()["amps"]
    for off_on in range(3):
        for enabled in (False, True):
            direct.parts["s"].set_prop("enabled", enabled)
            direct.refresh_power()
        assert direct.powered(MCU) and abs(direct.parts["s"].state()["amps"] - before) < 1e-6, (before, direct.parts["s"].state())

    for ohms, works in ((10, True), (10_000, False)):
        module = bench({"d": ("diode-schottky", None), "r": ("resistor", {"ohms": ohms}), "o": ("oled", None)},
                       [(V, ("d", "A")), *through("r", ("d", "K"), ("o", "VCC")), (("o", "GND"), G)])
        settle(module, .5)
        assert module.parts["o"].powered == works, (ohms, module.hub.fed)

    # What leaves the AC supply through an LED comes back through a resistor, over the ground of the board.
    loop = bench({"s": ("ac-supply", {"voltage": 6}), "l": ("led", None), "a": ("resistor", {"ohms": 220}), "b": ("resistor", {"ohms": 220})},
                 [*through("a", ("s", "V~"), ("l", "A")), (("l", "K"), G), *through("b", G, ("s", "GND"))])
    settle(loop, .2)
    assert max(branch.peak(lambda volts, amps: amps) for branch in loop.hub.part_branches["l"]) > .01


class Powered:
    """A board on a supply of each kind, with its own display on each rail and a running clock."""
    SUPPLY = {"VIN": 9, "5V": 5, "3V3": 3.3}  # volts right on the pin, then behind a diode, then through a bridge and a Zener diode
    BEHIND = {"VIN": 9, "5V": 5.4, "3V3": 3.6}
    ZENER = {"VIN": (10, 9), "5V": (5.1, 6.5), "3V3": (3.3, 5)}

    def __init__(self, key, pin, kind, *, displays=False):
        pin = (MCU, pin)
        name = pin[1]
        parts, wires = {"m": ("multimeter", None)}, [(("m", "V"), pin), (("m", "COM"), G)]
        if kind == "bridge":
            zener, volts = self.ZENER[name]
            line, neutral, plus = ("s", "V~"), ("s", "GND"), ("c", "+")
            parts.update({"s": ("ac-supply", {"voltage": volts, "frequency": 60}), "r": ("resistor", {"ohms": 22, "watts": 5}),
                          **{f"d{at}": ("diode-schottky", None) for at in range(4)}, "z": ("diode-zener", {"voltage": zener}),
                          "c": ("capacitor-electrolytic", {"capacitance": 3300, "rating": 25})})
            wires += [(line, ("d0", "K")), (line, ("d1", "A")), (neutral, ("d2", "K")), (neutral, ("d3", "A")), (("d0", "A"), G),
                      (("d2", "A"), G), (("d1", "K"), plus), (("d3", "K"), plus), (("c", "-"), G), *through("r", plus, pin),
                      (("z", "K"), pin), (("z", "A"), G)]
        else:
            parts["s"] = ("dc-supply", {"voltage": (self.SUPPLY if kind == "direct" else self.BEHIND)[name], "current_limit": 3})
            wires += [(("s", "GND"), G)]
            if kind == "direct":
                wires += [(("s", "V+"), pin)]
            else:
                parts["d"] = ("diode-schottky", None)
                wires += [(("s", "V+"), ("d", "A")), (("d", "K"), pin)]
        if kind in ("bridge", "diode and capacitor"):
            parts["o"] = ("capacitor-electrolytic", {"capacitance": 470, "rating": 25})
            wires += [(("o", "+"), pin), (("o", "-"), G)]
        if displays:
            parts.update({"t": ("tft-gmt130", None), "l": ("lcd-i2c", None)})
            wires += [((MCU, "3V3"), ("t", "VCC")), (G, ("t", "GND")), *power("l")]
        self.engine = bench(parts, wires, {MCU: key})
        self.engine.set_usb_power(())
        self.esp, self.clock = key != "uno", 0

    def run(self, seconds, step=.004):
        """True while the board has power all the time."""
        steady = self.engine.powered(MCU)
        for _ in range(round(seconds / step)):
            self.clock += round(step * 1e9)
            if self.esp and self.engine.powered(MCU):  # an ESP32 that runs moves the time on with its samples
                self.engine.apply_esp_gpio(self.clock, 0, 0, 0, 0, {})
            self.engine.run_idle(step)
            steady = steady and self.engine.powered(MCU)
        return steady

    def usb(self, plugged):
        self.engine.set_usb_power((MCU,) if plugged else ())

    def switch(self, on):
        self.engine.parts["s"].set_prop("enabled", on)
        self.engine.refresh_power()


def test_supply_beside_usb():
    """Every board on every supply pin: it runs on while USB comes and goes beside a good supply, and so do its displays."""
    for key, kind in product(("uno", *ESP_BOARDS), ("direct", "diode", "diode and capacitor", "bridge")):
        for pin in input_limits(key):
            one, name = Powered(key, pin, kind), (key, pin, kind)
            state = lambda: (*name, one.engine.board_power[MCU])
            one.run(1.2)
            assert one.engine.board_power[MCU].source == pin and one.engine.powered(MCU), state()
            for at in range(3):
                one.usb(True)
                assert one.run(.2), ("USB comes", at, *state())
                one.engine.measure()
                one.usb(False)
                assert one.run(.2), ("USB goes", at, *state())
            # Off and on again while USB runs the board: the supply has to be there again when the plug goes.
            one.usb(True)
            one.switch(False)
            assert one.run(.4) and one.engine.board_power[MCU].source == "USB", state()
            one.switch(True)
            assert one.run(1), state()
            one.engine.parts["m"].set_prop("mode", "V")
            one.usb(False)
            assert one.run(.4) and one.engine.board_power[MCU].source == pin, ("back beside USB", *state())
            one.switch(False)
            one.run(1)
            assert not one.engine.powered(MCU), state()
            one.usb(True)
            assert one.run(.2), state()

    # A display notices none of it. Only USB makes the 5 V of a board that runs from 3.3 V, so its LCD goes with the plug.
    for key, pin, kind in (("uno", "5V", "direct"), ("uno", "VIN", "bridge"), ("esp32", "5V", "diode and capacitor"),
                           ("esp32-devkit-v4", "3V3", "diode and capacitor"), ("esp32c3", "3V3", "direct"), ("esp32s3", "3V3", "bridge")):
        one = Powered(key, pin, kind, displays=True)
        engine, rails = one.engine, ("t",) if pin == "3V3" else ("t", "l")
        one.run(1.2)
        assert all(engine.parts[pid].powered for pid in rails), (key, pin, kind)
        for pid in rails:
            engine.parts[pid].display_on = True  # a restart would turn it off
        for at, step in enumerate((lambda: one.usb(True), lambda: one.usb(False), lambda: one.usb(True), lambda: one.switch(False),
                                   lambda: one.switch(True), lambda: one.run(1), lambda: one.usb(False))):
            step()
            for _ in range(2):
                assert all(engine.parts[pid].powered and engine.parts[pid].display_on for pid in rails), (key, pin, kind, at)
                assert one.run(.1), (key, pin, kind, at, engine.board_power[MCU])
        if pin == "3V3":
            assert not engine.parts["l"].powered
            one.usb(True)
            assert engine.parts["l"].powered and engine.powered(MCU), f"USB beside 3.3 V gives a {key} no 5 V"

    # Boards that share a rail, each with a source of its own.
    far = lambda pin: (MCU, board_pin("far", pin))
    ground, store = (G, far("GND")), {"c": ("capacitor-electrolytic", {"capacitance": 470, "rating": 25})}
    for near, other, pin, volts, joined, parts in (
            ("uno", "esp32", "VIN", 9, "5V", {}), ("uno", "uno", "VIN", 9, "5V", store), ("esp32c3", "esp32", "5V", 5, "3V3", {}),
            ("esp32-devkit-v4", "esp32c3", "5V", 5, "5V", store), ("esp32s3", "uno", "5V", 5, "5V", {})):
        wires = [(("s", "V+"), (MCU, pin)), (("s", "GND"), G), ground, ((MCU, joined), far(joined))]
        if parts:
            wires += [(("c", "+"), (MCU, joined)), (("c", "-"), G)]
        engine = bench({"s": ("dc-supply", {"voltage": volts}), **parts}, wires, {MCU: near, "far": other})
        for boards in ((), ("far",), (MCU, "far"), (MCU,), ("far",), ()):
            engine.set_usb_power(boards)
            for _ in range(10):
                assert engine.powered(MCU) and engine.powered("far"), (near, other, joined, boards, engine.board_power)
                engine.run_idle(.01)


def test_multimeter():
    """The meter shows volts beside a part, and amperes and watts in line with it, on DC, AC and PWM."""
    def meters(source, props, ohms, volts):
        engine = bench({"s": (source, props), "r": ("resistor", {"ohms": ohms}), "v": ("multimeter", {"mode": "V"}),
                        "a": ("multimeter", {"mode": "A"}), "w": ("multimeter", {"mode": "W"})},
                       [(("s", volts), ("a", "A")), (("a", "COM"), ("w", "A")), (("w", "COM"), ("r", "1")), (("r", "2"), ("s", "GND")),
                        (("v", "V"), ("r", "1")), (("v", "COM"), ("r", "2")), (("w", "V"), ("r", "2"))])
        settle(engine, .3)
        return engine

    dc = meters("dc-supply", {"voltage": 9}, 1000, "V+")
    shows = lambda engine: [" ".join(engine.parts[pid].display()) for pid in "vaw"]
    assert shows(dc) == ["9.00 V DC", "9.00 mA DC", "81.0 mW"], shows(dc)
    assert shows(meters("ac-supply", {"voltage": 12, "frequency": 60}, 1000, "V~")) == ["12.0 V AC", "12.0 mA AC", "144 mW"]
    reading = dc.measure()
    assert reading.part("r").texts() == ("9.00 V", "9.00 mA", "81.0 mW") and reading.part("s").texts() == reading.part("r").texts()
    dc.parts["a"].set_prop("mode", "OFF")
    settle(dc, .2)
    assert shows(dc) == ["0.00 V DC", " ", "0.00 W"], "a meter that is off opens the circuit"
    dc.parts["a"].set_prop("mode", "A")
    dc.set_wires([(("s", "V+"), ("a", "COM")), (("a", "A"), ("r", "1")), (("r", "2"), ("s", "GND"))])
    settle(dc, .2)
    assert dc.parts["a"].display() == ("-9.00", "mA DC"), "swapped leads turn the sign around"

    short = bench({"s": ("dc-supply", {"voltage": 5, "current_limit": 4}), "a": ("multimeter", {"mode": "A"})},
                  [(("s", "V+"), ("a", "A")), (("a", "COM"), ("s", "GND"))])
    settle(short, 3)
    assert short.parts["a"].display() == ("4.00", "A DC") and not short.parts["a"].broken
    short.parts["s"].set_prop("current_limit", 20)
    settle(short, 5)
    assert short.parts["a"].broken and short.parts["a"].display()[0] == "FUSE"

    # Modules draw what their datasheets say, and a board takes in what it hands on plus its own share.
    board = bench({"a": ("multimeter", {"mode": "A"}), "o": ("oled", None), "d": ("dht22", None), "r": ("resistor", {"ohms": 500})},
                  [(V, ("a", "A")), (("a", "COM"), ("o", "VCC")), (("a", "COM"), ("d", "VCC")), (("o", "GND"), G), (("d", "GND"), G),
                   (V, ("r", "1")), (("r", "2"), G)])
    readings = settle(board, 2)
    takes, gives = readings.board(MCU)
    assert board.parts["a"].display() == ("21.5", "mA DC") and gives.amps == readings.part("o").amps + .0115
    assert abs(takes.amps - gives.amps - .050) < 1e-3, (takes, gives)

    pwm = bench({"r": ("resistor", {"ohms": 1000}), "a": ("multimeter", {"mode": "A"}), "v": ("multimeter", None)},
                [(9, ("r", "1")), (("r", "2"), ("a", "A")), (("a", "COM"), G), (("v", "V"), 9), (("v", "COM"), G)])
    pwm.hub.mcu_update(9, mode="out", level=1, duty=.25, freq=490)
    settle(pwm, .2)
    assert [pwm.parts[pid].display() for pid in "av"] == [("1.25", "mA DC"), ("1.25", "V DC")], "a meter shows the average of PWM"


def test_fast_signals():
    """Each part reads its own duty cycle, and a pin that the sketch switches fast reads as PWM of that duty does."""
    pins = {9: .1, 10: .9, 11: .3}
    parts = {f"r{pin}": ("resistor", {"ohms": 1000}) for pin in pins}
    together = bench(parts, [wire for pin in pins for wire in through(f"r{pin}", pin, G)])
    for pin, duty in pins.items():
        together.hub.mcu_update(pin, mode="out", level=1, duty=duty, freq=490)
    readings = settle(together, .2)
    for pin, duty in pins.items():
        reading = readings.part(f"r{pin}")
        assert all(abs(got - 5 * duty) < 1e-6 for got in (reading.volts, reading.amps * 1e3)), (pin, reading)
        assert abs(reading.watts - .025 * duty) < 1e-9, (pin, reading)

    parts = {"r": ("resistor", {"ohms": 1000}), "c": ("capacitor-ceramic", {"capacitance": 100}), "l": ("resistor", {"ohms": 500})}
    wires = [*through("l", 9, G), (9, ("r", "1")), (("r", "2"), ("c", "1")), (("c", "2"), G)]

    def switched(on, off, seconds):
        engine = bench(parts, wires)
        for number in range(round(seconds / (on + off)) * 2):
            engine.hub.mcu_update(9, mode="out", level=number % 2 ^ 1)
            engine.run_idle(off if number % 2 else on)
            engine.advance_stress(off if number % 2 else on)
        return engine.measure()

    timer = bench(parts, wires)
    timer.hub.mcu_update(9, mode="out", level=1, duty=.25, freq=500)
    timer, sketch = settle(timer, .6), switched(.0005, .0015, .6)
    for uid in parts:
        one, other = sketch.part(uid), timer.part(uid)
        assert all(abs(a - b) <= .005 * abs(b) + 1e-6 for a, b in zip((one.volts, one.amps, one.watts), (other.volts, other.amps, other.watts))), (uid, one, other)
    assert sketch.board(MCU)[1].texts() == timer.board(MCU)[1].texts()
    assert abs(sketch.part("c").volts - 1.25) < .01 and sketch.part("c").watts < 1e-6, sketch.part("c")
    assert switched(.5, .5, 2).part("l").volts == 0, "a slow blink stays sharp"


def test_hardware_pwm():
    """A servo, a buzzer and an LED on timer 1 itself, without a library: the registers are all that the sketch writes."""
    def on_timer1(parts, wires, control_a, control_b, compare, top=0):
        values = (p.TCCR1A, control_a), (p.TCCR1B, control_b), (p.ICR1H, top >> 8), (p.ICR1L, top & 255), \
            (p.OCR1AH, compare >> 8), (p.OCR1AL, compare & 255)
        source = "\n".join(["sbi 0x04, 1", *(f"ldi r16, {value}\nsts {address}, r16" for address, value in values), "end:", "rjmp end"])
        engine = bench(parts, wires)
        with TemporaryDirectory() as folder:
            program = Path(folder) / "timer1.bin"
            program.write_bytes(AvrAssembler().assemble_to_bytes(source, 1024))
            engine.load_firmware(str(program))
        run(engine, .8)
        return engine.parts["x"]

    def servo(kind, *registers):
        return on_timer1({"x": (kind, None)}, [(9, ("x", "SIG")), *power("x")], *registers)

    # Non-inverting on pin 9, fast PWM up to ICR1 at 2 MHz: 39999 is 50 Hz and 19999 is 100 Hz.
    for us, angle in (1000, 44), (1500, 93), (2000, 141):
        for top in 39_999, 19_999:
            found = servo("servo", 0x82, 0x1A, us * 2 - 1, top)
            assert round(found.angle) == angle and round(found.pulse_us) == us, (us, top, found.angle, found.pulse_us)
    slow = servo("servo", 0x81, 0x05, 12)  # analogWrite() with the slowest prescaler: 31 Hz
    assert round(slow.pulse_us) == 1536 and round(slow.angle) == 96, (slow.pulse_us, slow.angle)
    assert servo("servo", 0x81, 0x03, 5).angle == 90, "a pulse of 40 µs is none for a servo"
    assert servo("servo", 0x82, 0x1A, 9999, 39_999).angle == 90, "and one of 5 ms neither"
    assert servo("servo-360", 0x82, 0x1A, 1399, 39_999).state()["rpm"] > 95
    assert servo("servo-360", 0x82, 0x1A, 2999, 39_999).state()["rpm"] == 0
    # What analogWrite(9, 102) does.
    hum = on_timer1({"x": ("buzzer", None)}, [(9, ("x", "S")), (G, ("x", "GND"))], 0x81, 0x03, 102)
    assert round(hum.state()["frequency"]) == 490, hum.state()
    led = on_timer1({"x": ("led", None), "r": ("resistor", {"ohms": 220})}, [*through("r", 9, ("x", "A")), (G, ("x", "K"))], 0x81, 0x03, 102)
    assert abs(led.state()["brightness"] - .4) < .005, led.state()


def test_two_unos():
    """Two Unos run in step: one times the other's pulse and reads its serial text, and each has its own reset."""
    peer = lambda pin: (MCU, board_pin("mcu-2", pin))
    engine = bench({}, [(12, G), (3, peer(2)), (5, peer(4)), (G, peer("GND"))], {MCU: "uno", "mcu-2": "uno"})
    said = {MCU: bytearray(), "mcu-2": bytearray()}
    engine.on("serial_tx", lambda byte, board_id: said[board_id].append(byte))
    lines = lambda uid: said[uid].decode(errors="replace").split("\r\n")[:-1]
    for uid in said:
        engine.load_firmware(HERE / "sketches" / "pair.hex", board_id=uid)
    run(engine, .5)
    assert set(lines(MCU)) == {"sent"}, lines(MCU)
    width, text = lines("mcu-2")[-1].split(" ")
    assert abs(int(width) - 1500) < 40 and text == "ping", lines("mcu-2")
    clocks = [uno.machine.cpu.cycles for uno in engine.unos.values()]
    assert abs(clocks[0] - clocks[1]) < 100, clocks

    engine.hold_reset_button(True, "mcu-2")
    run(engine, .05)
    said["mcu-2"].clear(), said[MCU].clear()
    run(engine, .1)
    assert not said["mcu-2"] and lines(MCU), "RESET holds only its own board"
    engine.hold_reset_button(False, "mcu-2")
    run(engine, .3)
    assert lines("mcu-2")[-1].endswith(" ping")

    engine.damaged_boards.add(MCU)
    engine.refresh_power()
    said["mcu-2"].clear()
    assert engine.running and not engine.runs(MCU) and engine.runs("mcu-2")
    run(engine, .5)
    assert len(lines("mcu-2")) > 3 and not lines("mcu-2")[-1].endswith("ping"), "The other board goes on alone"
    engine.reset()
    engine.start({"mcu-2"})
    run(engine, .1)
    assert engine.unos[MCU].machine.cpu.pc == 0, "A board that was not started keeps still"
    engine.start()
    run(engine, .3)
    assert lines("mcu-2")[-1].endswith(" ping")
    engine.configure_boards({"mcu-2": "uno"})
    engine.set_wires([])
    assert engine.uno_id == "mcu-2" and engine.start() and engine.run_slice(100_000) >= 100_000


def test_esp_limit():
    """A part that talks in microseconds says so when an ESP32 is wired to it, and only then."""
    parts = {"d": ("dht22", None), "u": ("dht22", None), "l": ("led", None), "r": ("ic-74hc595", None)}
    esp = bench(parts, [((MCU, board_pin("esp", 4)), ("d", "DATA")), (2, ("u", "DATA")),
                        ((MCU, board_pin("esp", 5)), ("l", "A")), ((MCU, board_pin("esp", 18)), ("r", "11"))],
                {MCU: "uno", "esp": "esp32"})
    assert [esp.parts[pid].beyond_esp for pid in parts] == [True, False, False, True]


def test_esp_buses():
    """An ESP32's I2C and SPI reach the displays on its wires, with the levels its other pins have at that moment."""
    pin = lambda number: (MCU, board_pin("esp", number))
    engine = bench({"l": ("lcd-i2c", None), "o": ("oled", None), "t": ("tft-gmt130", None)},
                   [(pin("5V"), ("l", "VCC")), *((pin("3V3"), (part, "VCC")) for part in "ot"),
                    *((pin("GND"), (part, "GND")) for part in "lot"),
                    *((pin(21), (part, "SDA")) for part in "lo"), *((pin(22), (part, "SCL")) for part in "lo"),
                    (pin(18), ("t", "SCK")), (pin(23), ("t", "SDA")), (pin(16), ("t", "DC")), (pin(17), ("t", "RES"))],
                   {"esp": "esp32"})
    engine.refresh_power()
    lcd, oled, tft = (engine.parts[pid] for pid in "lot")
    assert engine.powered("esp") and oled.beyond_esp and tft.beyond_esp
    found = [address for address in range(1, 127) if engine.esp_i2c("esp", 21, 22, address, b"", 0) is not None]
    assert found == [0x27, 0x3C] and engine.esp_i2c("esp", 22, 21, 0x3C, b"", 0) is None, found
    assert not oled.beyond_esp
    assert engine.esp_i2c("esp", 21, 22, 0x3C, b"\x00\xaf", 0) == b"" and oled.display_on
    assert engine.esp_i2c("esp", 21, 22, 0x3C, b"", 2) == b"\x00\x00"
    high = 1 << 17
    engine.esp_spi("esp", True, [(18, 23, 0, b"\x11")])
    assert tft.asleep, "RES is LOW, so it hears nothing"
    engine.esp_spi("esp", True, [(18, 23, high, b"\x11\x29\x3a")])
    engine.esp_spi("esp", True, [(18, 23, high | 1 << 16, b"\x55")])
    engine.esp_spi("esp", True, [(18, 23, high, b"\x2c")])
    engine.esp_spi("esp", False, [(18, 23, high | 1 << 16, b"\xf8\x00\x07\xe0")])
    assert not tft.asleep and tft.display_on and list(tft.ram[:2]) == [0xF800, 0x07E0] and tft.low_clock
    engine.set_live(False)
    assert engine.esp_i2c("esp", 21, 22, 0x27, b"", 0) is None
    engine.set_live(True)
    assert oled.beyond_esp, "a new start waits for the board again"


def test_display_speed():
    """Whole runs of dots land where single bytes put them, for each way that a sketch can turn the picture, and the
    display tells its refresh rate and the pictures that the sketch draws."""
    engine = bench({"a": ("tft-gmt130", None), "b": ("tft-gmt130", None)},
                   [(rail, (part, pin)) for part in "ab" for rail, pin in (((MCU, "3V3"), "VCC"), (G, "GND"))])
    engine.refresh_power()
    bulk, single = engine.parts["a"], engine.parts["b"]
    dots = bytes(number * 37 & 0xFF for number in range(2 * 50 * 31))  # more than the window holds, so it starts again
    for access in range(0, 0x100, 8):
        for command, data in ((0x11, b""), (0x3A, b"\x55"), (0x36, bytes((access,))), (0x2A, bytes((0, 5, 0, 44))),
                              (0x2B, bytes((0, 7, 0, 26))), (0x2C, dots)):
            for part in bulk, single:
                part.line("DC", 0)
                part.spi_byte(command)
                part.line("DC", 1)
            for value in data:
                single.spi_byte(value)
            for at in range(0, len(data), 333):  # an odd number, so a dot is often split
                bulk.spi_bytes(data[at:at + 333])
        assert bulk.ram == single.ram and bulk._drawn == single._drawn > 0, hex(access)
    started = time.perf_counter()
    for _ in range(10):
        bulk.spi_bytes(bytes(2 * 240 * 240))
    assert time.perf_counter() - started < .2, "ten pictures take far less than a real display needs for them"
    assert bulk.refresh_rate == 60
    for value in 0x2C, 0, 0:
        bulk.line("DC", int(value != 0x2C))
        bulk.spi_byte(value)
    for number in range(30):
        bulk._drawn += 1
        bulk.sample_picture(number / 30)
    assert bulk.fps == 30, bulk.fps
    bulk.line("DC", 0)
    bulk.spi_byte(0xC6)
    bulk.line("DC", 1)
    bulk.spi_byte(0x1F)
    bulk.sample_picture(9)
    assert (bulk.refresh_rate, bulk.fps) == (39, 0), (bulk.refresh_rate, bulk.fps)


def main() -> int:
    failed = 0
    tests = {**{name: lambda name=name: test_sketch(name) for name in CASES}, "resistors": test_resistors,
             "inputs": test_inputs, "shorts": test_shorts, "RGB mix": test_rgb_mix, "gates": test_gates, "AC": test_ac,
             "capacitors": test_capacitors, "supply behind parts": test_supply_behind_parts,
             "repeated wave": test_repeated_wave, "supply beside USB": test_supply_beside_usb, "multimeter": test_multimeter, "fast signals": test_fast_signals, "hardware PWM": test_hardware_pwm,
             "DHT limits": test_dht_limits, "memory": test_memory, "display pins": test_display_pins, "shifted display": test_shifted_display, "ESP32 limit": test_esp_limit, "ESP32 buses": test_esp_buses, "display speed": test_display_speed, "two Unos": test_two_unos}
    for name in sys.argv[1:] or tests:
        try:
            tests[name]()
            print(f"  ok    {name}")
        except AssertionError as problem:
            failed += 1
            print(f"  FAIL  {name}  {problem}")
    print(f"\n{len(sys.argv[1:] or tests) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
