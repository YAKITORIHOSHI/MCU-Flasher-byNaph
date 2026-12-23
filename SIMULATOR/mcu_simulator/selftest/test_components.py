"""Every kind of part under a real Arduino sketch: what it shows, and that a burned board and its parts come
back with Reset alone, without another upload.

The sketches and their builds are in selftest/sketches. Rebuild one with
  arduino-cli compile --fqbn arduino:avr:uno --libraries <folder with Adafruit SSD1306, GFX, BusIO and Servo> <sketch>
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from sim.engine import SimulatorEngine
from sim.parts import create_part
from sim.pinhub import MCU, board_pin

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
REGISTER = [*power("r"), (V, ("r", "10")), (G, ("r", "13"))]
CASES = {
    "oled": ({"o": ("oled", None)}, OLED_WIRES, oled, .5, (True, 21)),
    "scroll": ({"o": ("oled", {"height": "32"})}, OLED_WIRES, scroll, .7, [6, 7, 8, 9]),
    "lcd": ({"l": ("lcd", {"cols": "20", "rows": "4"})},
            [(12, ("l", "RS")), (11, ("l", "E")), *zip((5, 4, 3, 2), (("l", f"D{bit}") for bit in range(4, 8))),
             *power("l")], lcd, .2,
            (["Hello, World!       ", "Row two 1234567\x01    ", "Third row           ", "                 end"],
             [".#.#.", "#####"], ["#...#", "#...#", "#...#", "#####"])),
    "servo2": ({"a": ("servo", None), "b": ("servo", None), "s": R},
               [*through("s", 9, ("a", "SIG")), (10, ("b", "SIG")), *power("a"), *power("b")], servos, 1.0, [150, 30]),
    "dht": ({"d": ("dht22", {"temperature": -7.5, "humidity": 61.2})}, [(2, ("d", "DATA")), *power("d")],
            printed, 1.2, "61.20 -7.50"),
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


def test_resistors():
    ohms = lambda value: ("resistor", {"ohms": value})
    volts = lambda engine, pin=14: engine.hub.pin_voltage(pin, logic_high=5)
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
    assert lines("mcu-2")[-1] == "0 ", "The other board goes on alone"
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


def main() -> int:
    failed = 0
    tests = {**{name: lambda name=name: test_sketch(name) for name in CASES}, "resistors": test_resistors,
             "ESP32 limit": test_esp_limit, "two Unos": test_two_unos}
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
