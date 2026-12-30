"""The transistors, the adjustable regulator, batteries, motors, relays, sensors, displays and instruments of 2026-12-26,
in circuits that people build with them. Run it with names to do only those: test_new_parts.py transistors batteries
"""

from __future__ import annotations

import sys
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sim.engine import SimulatorEngine
from sim.parts import create_part
from sim.parts.basic import LED_TYPES
from sim.parts.sensors import FREQ
from sim.pinhub import MCU, board_pin

G, V, V3 = (MCU, "GND"), (MCU, "5V"), (MCU, "3V3")


def bench(parts, wires, boards=None):
    engine = SimulatorEngine()
    engine.replace_circuit([create_part(kind, pid, props) for pid, (kind, props) in parts.items()],
                           [((MCU, a) if isinstance(a, int) else a, (MCU, b) if isinstance(b, int) else b) for a, b in wires],
                           board_keys=boards or {MCU: "uno"})
    return engine


def settle(engine, seconds=.1, step=.002):
    for _ in range(round(seconds / step)):
        for uid in engine.esp_boards:  # one that runs moves the time on with its samples
            engine.test_clock = getattr(engine, "test_clock", 0) + round(step * 1e9)
            engine.apply_esp_gpio(engine.test_clock, 0, 0, 0, 0, {}, board_id=uid)
        engine.run_idle(step)
        engine.advance_stress(step)


def out(engine, pin, level=1, duty=None):
    engine.hub.mcu_update(pin, mode="out", level=level, duty=duty, freq=None if duty is None else 490)


def programmed(engine):
    """An empty loop on the Uno, whose clock the waveforms of a part follow."""
    flash = bytearray(b"\xff" * 32768)
    flash[:2] = b"\xff\xcf"  # rjmp .-2
    engine._build_machine(engine.unos[MCU], bytes(flash))
    engine.start()
    return engine


def near(value, wanted, by=.02):
    return abs(value - wanted) <= by * abs(wanted) + 1e-9


def test_led_colors():
    """Each color has the voltage of its row in the owner's table, so its resistor there gives about 10 mA at 5 V."""
    for color, kind in LED_TYPES.items():
        low, high = kind.volts
        assert low <= kind.typical[1] <= high and (kind.nanometers is None or kind.nanometers[0] <= kind.typical[0] <= kind.nanometers[1]), color
        for part, pins in (("led", ("A", "K")), ("seven-segment", ("A", "COM"))):
            if part == "seven-segment" and color in ("infrared", "uv-a"):
                continue
            engine = bench({"r": ("resistor", {"ohms": kind.ohms}), "d": (part, {"color": color})},
                           [(V, ("r", "1")), (("r", "2"), ("d", pins[0])), (("d", pins[1]), G)])
            amps = engine.measure().part("d").amps
            assert .008 < amps < .0112 and not engine.stress_alerts, (color, amps)
    # A part keeps what somebody set, whether alone or together with its color, and an old project gets the color's data.
    led = create_part("led", "d", {"color": "blue"})
    assert (led.props["forward_volts"], led.props["wavelength"]) == LED_TYPES["blue"].typical[::-1]
    led.set_props({"forward_volts": 2.9, "color": "green"})
    assert led.props["forward_volts"] == 2.9 and led.props["wavelength"] == 525, led.props
    led.set_prop("color", "red")
    assert led.props["forward_volts"] == 2.0 and create_part("led", "d", {"color": "red", "forward_volts": 1.7}).props["forward_volts"] == 1.7
    # What it stands follows its highest current.
    for most, breaks in ((5, True), (20, False)):
        engine = bench({"s": ("dc-supply", {"voltage": 5}), "r": ("resistor", {"ohms": 220}), "d": ("led", {"most_ma": most})},
                       [(("s", "V+"), ("r", "1")), (("r", "2"), ("d", "A")), (("d", "K"), ("s", "GND"))])
        settle(engine, 8, .02)
        assert engine.parts["d"].broken == breaks, (most, engine.stress_alerts)


def test_transistors():
    """As a switch, half open, in PWM, on the high side, and with their base or gate left alone."""
    # A 2N2222 behind 1 kΩ switches an LED from 9 V, which its supply notices as a load.
    engine = bench({"s": ("dc-supply", {"voltage": 9}), "r": ("resistor", {"ohms": 1000}), "l": ("resistor", {"ohms": 100, "watts": 5}), "q": ("npn", {})},
                   [((MCU, 9), ("r", "1")), (("r", "2"), ("q", "B")), (("q", "E"), G), (("s", "GND"), G),
                    (("s", "V+"), ("l", "1")), (("l", "2"), ("q", "C"))])
    q = engine.parts["q"]
    assert q.amps == 0 and near(engine.hub.volts(("q", "C")), 9), q.state()
    out(engine, 9)
    settle(engine)
    assert near(q.amps, 9 / 101) and engine.hub.volts(("q", "C")) < .13, q.state()
    assert near(engine.measure().part("s").amps, 9 / 101) and near(engine.parts["s"].amps, 9 / 101), engine.parts["s"].amps
    out(engine, 9, duty=.25)
    settle(engine)
    assert near(q.amps, .25 * 9 / 101, .05), q.state()
    engine.part("r").set_prop("ohms", 100_000)  # 43 µA into the base can only bring 8.7 mA
    out(engine, 9)
    assert near(q.amps, 200 * (5 - .65) / 100_010, .03) and near(engine.hub.volts(("q", "C")), 9 - 100 * q.amps), q.state()
    out(engine, 9, 0)
    assert q.amps == 0

    # A PNP on the high side conducts while its base is pulled LOW.
    engine = bench({"r": ("resistor", {"ohms": 1000}), "l": ("resistor", {"ohms": 100}), "q": ("pnp", {})},
                   [((MCU, 9), ("r", "1")), (("r", "2"), ("q", "B")), (("q", "E"), V), (("q", "C"), ("l", "1")), (("l", "2"), G)])
    out(engine, 9, 1)
    assert engine.parts["q"].amps == 0
    out(engine, 9, 0)
    assert near(engine.parts["q"].amps, 5 / 101), engine.parts["q"].state()

    # A logic-level MOSFET from an Uno pin and from the 3.3 V of an ESP32, and with a loose gate.
    for board, pin in (("uno", 9), ("esp32", 13)):
        engine = bench({"s": ("dc-supply", {"voltage": 12}), "l": ("resistor", {"ohms": 12, "watts": 25}), "q": ("nmos", {})},
                       [((MCU, pin), ("q", "G")), (("q", "S"), G), (("s", "GND"), G), (("s", "V+"), ("l", "1")), (("l", "2"), ("q", "D"))],
                       {MCU: board})
        assert engine.parts["q"].amps < 1e-6, "A gate without a voltage"
        out(engine, pin)
        assert near(engine.parts["q"].amps, 12 / 12.025), engine.parts["q"].state()
        out(engine, pin, 0)
        assert engine.parts["q"].amps < 1e-6
    # A P-channel one on the high side, whose body diode lets current back into the supply side.
    engine = bench({"l": ("resistor", {"ohms": 100}), "q": ("pmos", {})}, [((MCU, 9), ("q", "G")), (("q", "S"), V), (("q", "D"), ("l", "1")), (("l", "2"), G)])
    out(engine, 9, 1)
    assert engine.parts["q"].amps < 1e-6
    out(engine, 9, 0)
    assert near(engine.parts["q"].amps, .05), engine.parts["q"].state()

    # Two transistors and two capacitors make a blinker without any board.
    engine = bench({"s": ("dc-supply", {"voltage": 5}), "a": ("npn", {}), "b": ("npn", {}), "r1": ("resistor", {"ohms": 470}), "r2": ("resistor", {"ohms": 470}),
                    "r3": ("resistor", {"ohms": 47_000}), "r4": ("resistor", {"ohms": 43_000}),
                    "c1": ("capacitor-electrolytic", {"capacitance": 10}), "c2": ("capacitor-electrolytic", {"capacitance": 10})},
                   [*((("s", "V+"), (r, "1")) for r in ("r1", "r2", "r3", "r4")), (("s", "GND"), G), (("a", "E"), G), (("b", "E"), G),
                    (("r1", "2"), ("a", "C")), (("r2", "2"), ("b", "C")), (("r3", "2"), ("b", "B")), (("r4", "2"), ("a", "B")),
                    (("a", "C"), ("c1", "+")), (("c1", "-"), ("b", "B")), (("b", "C"), ("c2", "+")), (("c2", "-"), ("a", "B"))])
    turns, high = 0, None
    for _ in range(1500):
        engine.run_idle(.002)
        now = engine.hub.volts(("a", "C")) > 2.5
        turns, high = turns + (high is not None and now != high), now
    assert 6 <= turns <= 12, f"0.69 · (0.47 + 0.43) s each time around, so about 9 changes in 3 s: {turns}"


def test_regulators():
    """The 78xx row from a supply 5 V above them, and an LM317 with its two resistors."""
    for kind, volts in (("lm7805", 5), ("l7806", 6), ("l7809", 9), ("l7812", 12), ("l7815", 15), ("l7824", 24)):
        engine = bench({"s": ("dc-supply", {"voltage": volts + 5}), "u": (kind, {}), "l": ("resistor", {"ohms": 1000, "watts": 1})},
                       [(("s", "V+"), ("u", "VCC")), (("s", "GND"), ("u", "GND")), (("u", "V+"), ("l", "1")), (("l", "2"), ("u", "GND"))])
        assert near(engine.hub.volts(("u", "V+")), volts) and near(engine.measure().part("l").amps, volts / 1000), (kind, engine.parts["u"].state())

    # 240 Ω and 720 Ω make 5 V, for an ESP32 and its display. With ADJ on the ground it is the 1.25 V reference.
    parts = {"s": ("dc-supply", {"voltage": 9}), "u": ("lm317", {}), "a": ("resistor", {"ohms": 240}), "b": ("resistor", {"ohms": 720}),
             "t": ("tft-gmt130", {}), "l": ("resistor", {"ohms": 50, "watts": 5})}
    wires = [(("s", "V+"), ("u", "IN")), (("s", "GND"), G), (("u", "OUT"), ("a", "1")), (("a", "2"), ("u", "ADJ")), (("u", "ADJ"), ("b", "1")),
             (("b", "2"), G), (("u", "OUT"), V), (V3, ("t", "VCC")), (G, ("t", "GND")), (("u", "OUT"), ("l", "1")), (("l", "2"), G)]
    engine = bench(parts, wires, {MCU: "esp32s3"})
    engine.set_usb_power(())
    settle(engine, .6)
    assert engine.powered(MCU) and engine.parts["t"].powered and near(engine.board_power[MCU].volts, 5), engine.board_power[MCU]
    assert .15 < engine.parts["u"].amps < .22 and near(engine.parts["s"].amps, engine.parts["u"].amps, .05), (engine.parts["u"].state(), engine.parts["s"].amps)
    engine.part("b").set_prop("ohms", .1)
    settle(engine, .5)
    assert near(engine.hub.volts(("u", "OUT")), 1.25) and not engine.powered(MCU)
    engine.part("b").set_prop("ohms", 2400)  # it wants 13.75 V and has only 9 V, less what it needs itself
    assert 7 < engine.hub.volts(("u", "OUT")) < 7.35, engine.hub.volts(("u", "OUT"))
    engine.part("l").set_prop("ohms", 6)
    engine.part("b").set_prop("ohms", .1)
    settle(engine, 20, .05)
    assert engine.parts["u"].resting or engine.parts["u"].celsius > 100, "7.75 V at 0.2 A are over 1.5 W without a heat sink"


def test_batteries():
    """Alone, in a row, side by side, under a load, short-circuited, and as the supply of a board."""
    resistor = lambda ohms: ("resistor", {"ohms": ohms, "watts": 50})
    engine = bench({"b": ("battery-9v", {}), "l": resistor(88.3)}, [(("b", "V+"), ("l", "1")), (("l", "2"), ("b", "GND"))])
    assert near(engine.parts["b"].amps, .1) and near(engine.parts["b"].state()["volts"], 8.83), engine.parts["b"].state()
    reading = engine.measure().part("b")
    assert reading.gives and near(reading.volts, 8.83) and near(reading.amps, .1) and near(reading.watts, .883), reading

    four = {f"b{at}": ("battery-aa", {}) for at in range(4)}
    row = [((f"b{at}", "V+"), (f"b{at + 1}", "GND")) for at in range(3)]
    engine = bench({**four, "l": resistor(5.4), "m": ("multimeter", {})},
                   [*row, (("b3", "V+"), ("l", "1")), (("l", "2"), ("b0", "GND")), (("m", "V"), ("b3", "V+")), (("m", "COM"), ("b0", "GND"))])
    assert near(engine.parts["b2"].amps, 1) and near(engine.measure().meter(engine.parts["m"])[0].volts, 5.4), engine.parts["b2"].state()
    engine.set_wires([wire for wire in engine.wires if ("b0", "GND") not in wire[:1]])
    # Two of them on a board's 3.3 V are too little, four at its 5 V pin run it.
    for kind, count, pin, runs in (("battery-aa", 4, "5V", True), ("battery-aa", 2, "5V", False), ("battery-9v", 1, "VIN", True), ("battery-cr2032", 1, "VIN", False)):
        cells = {f"b{at}": (kind, {}) for at in range(count)}
        engine = bench(cells, [*(((f"b{at}", "V+"), (f"b{at + 1}", "GND")) for at in range(count - 1)),
                               ((f"b{count - 1}", "V+"), (MCU, pin)), (("b0", "GND"), G)])
        engine.set_usb_power(())
        settle(engine, .6)
        assert engine.powered(MCU) == runs, (kind, count, engine.board_power[MCU])
        engine.set_live(False)
        assert engine.planned_power(())[MCU].issue or runs

    # Four in one case do the same as four in a row, and its switch takes them off.
    engine = bench({"b": ("battery-aa", {"cells": 4}), "l": resistor(5.4)}, [(("b", "V+"), ("l", "1")), (("l", "2"), ("b", "GND"))])
    case = engine.parts["b"]
    assert case.spec() == "4 × 1.5 V AA, 6 V" and near(case.amps, 1) and near(case.state()["volts"], 5.4), case.state()
    for on in False, True:
        engine.change_part("b", {"enabled": on}, control=True)
        settle(engine, .1)
        assert (case.state()["volts"] > 5) == (engine.measure().part("l").amps > .9) == on, (on, case.state(), engine.measure().part("l"))
    engine.change_part("b", {"cells": 2})
    assert near(engine.measure().part("l").volts, 3 * 5.4 / 5.7), engine.measure().part("l")
    # Three side by side keep 1.5 V and stand three times the current of one, as three cases wired in parallel do.
    for joined, volts, inside, ohms, title in (("series", 4.5, .45, .8, "Overcurrent"), ("parallel", 1.5, .05, .2, ""), ("parallel", 1.5, .05, .1, "Overcurrent")):
        engine = bench({"b": ("battery-aa", {"cells": 3, "joined": joined}), "l": resistor(ohms)}, [(("b", "V+"), ("l", "1")), (("l", "2"), ("b", "GND"))])
        case, amps = engine.parts["b"], volts / (inside + ohms)
        settle(engine, .2)
        assert case.spec() == ("3 × 1.5 V AA, 4.5 V" if joined == "series" else "3 × 1.5 V AA in parallel, 1.5 V"), case.spec()
        assert near(case.amps, amps) and near(case.state()["volts"], amps * ohms) and (title in str(engine.alerts.get("b"))) == bool(title or "b" not in engine.alerts), (joined, case.state(), engine.alerts)

    # An AAA cell gives less than an AA before it gets hot, in a smaller case with the same switch.
    for kind, hot in (("battery-aa", ""), ("battery-aaa", "Overcurrent")):
        engine = bench({"b": (kind, {}), "l": resistor(.5)}, [(("b", "V+"), ("l", "1")), (("l", "2"), ("b", "GND"))])
        settle(engine, .2)
        assert (hot in str(engine.alerts.get("b"))) == bool(hot or "b" not in engine.alerts), (kind, engine.alerts)
    small, large = create_part("battery-aaa", "s", {"cells": 3}), create_part("battery-aa", "l", {"cells": 3})
    assert small.spec() == "3 × 1.5 V AAA, 4.5 V" and all(a < b for a, b in zip(small.SIZE, large.SIZE)), (small.spec(), small.SIZE)

    # An LED on batteries alone, without any board, stays dark before Play and after Stop.
    lamp = [*row, (("b3", "V+"), ("d", "A")), (("d", "K"), ("b0", "GND"))]
    engine = SimulatorEngine()
    engine.set_live(False)
    engine.replace_circuit([*(create_part("battery-aa", pid) for pid in four), create_part("led", "d")], lamp, board_keys={})
    for live in (False, True, False):
        engine.set_live(live)
        engine.set_wires(engine.wires)
        settle(engine, .1)
        engine.parts["d"].sample_light(engine.cpu_cycles())
        assert (engine.parts["d"].state()["display_brightness"] > 0) == live == (engine.parts["b0"].amps > 0), (live, engine.parts["d"].state())

    # A battery on top of a bench supply adds to it, and one below the ground makes a negative voltage.
    engine = bench({"s": ("dc-supply", {"voltage": 5}), "b": ("battery-9v", {}), "l": resistor(1000)},
                   [(("s", "GND"), G), (("s", "V+"), ("b", "GND")), (("b", "V+"), ("l", "1")), (("l", "2"), G)])
    assert near(engine.hub.volts(("b", "V+")), 14, .005), engine.hub.volts(("b", "V+"))
    engine = bench({"b": ("battery-9v", {}), "l": resistor(1000), "m": ("multimeter", {})},
                   [(("b", "V+"), G), (("b", "GND"), ("l", "1")), (("l", "2"), G), (("m", "V"), ("b", "GND")), (("m", "COM"), G)])
    assert near(engine.measure().meter(engine.parts["m"])[0].volts, -9, .005), engine.measure().meter(engine.parts["m"])

    # Two side by side share the load. A short circuit ruins it, and a coin cell drives an LED without a resistor.
    engine = bench({"a": ("battery-9v", {}), "b": ("battery-9v", {}), "l": resistor(44)},
                   [(("a", "V+"), ("l", "1")), (("b", "V+"), ("l", "1")), (("l", "2"), ("a", "GND")), (("b", "GND"), ("a", "GND"))])
    assert near(engine.parts["a"].amps, engine.parts["b"].amps) and near(engine.parts["a"].amps, .1, .03), engine.parts["a"].state()
    engine = bench({"b": ("battery-aa", {})}, [(("b", "V+"), ("b", "GND"))])
    engine = bench({"b": ("battery-9v", {}), "l": resistor(.1)}, [(("b", "V+"), ("l", "1")), (("l", "2"), ("b", "GND"))])
    settle(engine, 4, .05)
    assert engine.parts["b"].broken and engine.parts["b"].amps == 0, engine.alerts
    engine = bench({"b": ("battery-cr2032", {}), "l": ("led", {})}, [(("b", "V+"), ("l", "A")), (("l", "K"), ("b", "GND"))])
    settle(engine, 2, .05)
    assert .9 < engine.parts["l"].brightness and not engine.parts["b"].broken and not engine.parts["l"].broken, engine.alerts


def test_draining_batteries():
    """A battery holds so many ampere hours. What it delivers empties it, and near the end its volts fall."""
    def loaded(kind, props, ohms=10):
        return bench({"b": (kind, props), "l": ("resistor", {"ohms": ohms, "watts": 50})}, [(("b", "V+"), ("l", "1")), (("l", "2"), ("b", "GND"))])

    fast = {"drain": "an hour in a second"}
    engine = loaded("battery-aa", fast)
    battery, seen = engine.parts["b"], []
    while battery.props["charged"] and len(seen) < 30:
        settle(engine, 1.0, .004)
        seen.append((battery.props["charged"], battery.state()["volts"], engine.map_alerts.get("b", ("",))[0]))
    assert 17 <= len(seen) <= 23, f"2.5 Ah give 0.13 A for about 19 hours, not {len(seen)}"
    assert all(after[1] <= before[1] + 1e-6 for before, after in zip(seen, seen[1:])) and seen[0][1] > 1.4, seen
    assert all((left <= 20) == title.startswith("Low battery") for left, _, title in seen) and "empty" in seen[-1][2], seen
    settle(engine, .1)
    assert battery.state()["volts"] < .05 and battery.amps < .01, "An empty one gives nothing"
    battery.set_prop("charged", 100)
    settle(engine, .1)
    assert battery.state()["volts"] > 1.4 and "b" not in engine.alerts, "And a new one all of it"

    left = {}
    for name, kind, props in (("never", "battery-aa", {"drain": "never"}), ("real time", "battery-aa", {}), ("one", "battery-aa", fast),
                              ("two in parallel", "battery-aa", fast | {"cells": 2, "joined": "parallel"}), ("small", "battery-aaa", fast),
                              ("zinc-carbon", "battery-aa", fast | {"chemistry": "zinc-carbon"}), ("off", "battery-aa", fast | {"enabled": False}),
                              ("9 V", "battery-9v", fast), ("coin", "battery-cr2032", fast)):
        engine = loaded(kind, props, 100)
        settle(engine, 1.0, .004)
        left[name] = engine.parts["b"].fullness
    assert left["never"] == left["off"] == 100 and 99.999 < left["real time"] < 100, left
    assert left["zinc-carbon"] < left["small"] < left["one"] < left["two in parallel"] < 100 and left["9 V"] < left["coin"] < 95, left

    # Only a rechargeable one takes back what another supply pushes into it.
    for chemistry, fuller in ("NiMH", True), ("alkaline", False):
        engine = bench({"b": ("battery-aa", fast | {"chemistry": chemistry, "charged": 40}), "s": ("dc-supply", {"voltage": 3}), "l": ("resistor", {"ohms": 10, "watts": 50})},
                       [(("s", "V+"), ("l", "1")), (("l", "2"), ("b", "V+")), (("s", "GND"), ("b", "GND"))])
        settle(engine, 1.0, .004)
        assert (engine.parts["b"].fullness > 41) == fuller and engine.parts["b"].fullness >= 40, (chemistry, engine.parts["b"].fullness)
    # The owner's tables: volts and milliampere hours of each type, and what can be charged.
    table = {"battery-9v": {"zinc-carbon": (9, 400, 400), "alkaline": (9, 550, 550), "lithium": (9, 1200, 1200), "NiMH": (8.4, 175, 300), "NiCd": (8.4, 120, 120),
                            "Li-ion": (7.4, 600, 650), "LiFePO4": (9.6, 200, 320)},
             "battery-cr2032": {"CR2016": (3, 90, 90), "CR2025": (3, 165, 165), "CR2032": (3, 225, 225), "CR2450": (3, 540, 540), "LIR2032": (3.7, 40, 40),
                                "LR44": (1.5, 110, 130), "SR44": (1.55, 150, 200)}}
    for kind, types in table.items():
        assert create_part(kind, "n").prop_defs()["chemistry"].choices == list(types), kind
        for name, (volts, least, most) in types.items():
            battery = create_part(kind, "n", {"chemistry": name})
            assert battery.NOMINAL == volts and least - .01 <= battery.AMP_HOURS * 1000 <= most + .01, (name, battery.spec())
            assert battery.cell.recharges == (name in ("NiMH", "NiCd", "Li-ion", "LiFePO4", "LIR2032")), name
            shown = [(battery.set_prop("charged", left), battery.VOLTS)[1] for left in range(100, -1, -5)]
            assert shown == sorted(shown, reverse=True) and shown[-1] < .1 * volts, (name, shown)
    engine = loaded("battery-9v", {}, 1000)
    for name, volts in ("NiMH", 8.4), ("alkaline", 9.0):  # another type changes a circuit that runs
        engine.change_part("b", {"chemistry": name})
        settle(engine, .1)
        assert near(engine.parts["b"].state()["volts"], volts, .01), (name, engine.parts["b"].state())
    names = {name: create_part("battery-aa", "n", {"cells": 4, "chemistry": name}).spec() for name in ("alkaline", "NiMH")}
    assert names == {"alkaline": "4 × 1.5 V AA, 6 V", "NiMH": "4 × 1.2 V NiMH AA, 4.8 V"}, names
    assert "charged" not in create_part("usb-cable", "u").props, "A computer does not run down"


def test_motors():
    """Speed and current, both directions, PWM through a transistor, too much voltage, and a pin that drives one alone."""
    for kind, volts, rpm in (("dc-motor", 5, 9400), ("gearmotor", 6, 199)):
        engine = bench({"s": ("dc-supply", {"voltage": volts}), "m": (kind, {})}, [(("s", "V+"), ("m", "M+")), (("s", "GND"), ("m", "M-"))])
        motor = engine.parts["m"]
        settle(engine, .0015, .0005)  # its winding lets the current through within a millisecond
        first = motor.state()["amps"]
        settle(engine, 1)
        state = motor.state()
        assert near(state["rpm"], rpm, .03) and near(first, volts / motor.OHMS, .08) and near(state["amps"], motor.IDLE_AMPS, .2), (kind, first, state)
        assert near(engine.parts["s"].amps, state["amps"], .1), engine.parts["s"].amps
        engine.set_wires([(("s", "V+"), ("m", "M-")), (("s", "GND"), ("m", "M+"))])
        settle(engine, 1)
        assert near(motor.state()["rpm"], -rpm, .03), motor.state()
        engine.part("s").set_prop("enabled", False)
        settle(engine, 3)
        assert motor.state()["rpm"] == 0 and not motor.broken, motor.state()
    engine = bench({"s": ("dc-supply", {"voltage": 6}), "m": ("dc-motor", {}), "r": ("resistor", {"ohms": 220}), "q": ("npn", {}), "d": ("diode", {})},
                   [(("s", "V+"), ("m", "M+")), (("m", "M-"), ("q", "C")), (("q", "E"), G), (("s", "GND"), G), ((MCU, 9), ("r", "1")), (("r", "2"), ("q", "B")),
                    (("d", "K"), ("m", "M+")), (("d", "A"), ("m", "M-"))])
    seen = []
    for duty in (.5, .9):
        out(engine, 9, duty=duty)
        settle(engine, 1.5)
        seen.append(engine.parts["m"].state()["rpm"])
    # Its 100 mA are gone long before the next pulse, and then nothing holds it back. So without a load half the pulses are
    # enough for most of its speed, as with a real one.
    assert 9000 < seen[0] < 10_000 and 10_700 < seen[1] < 11_500 and not engine.alerts, (seen, engine.alerts)
    engine = bench({"m": ("dc-motor", {})}, [((MCU, 9), ("m", "M+")), (("m", "M-"), G)])
    out(engine, 9)
    settle(engine, .3)
    assert "D9" in str(engine.alerts[MCU]), engine.alerts
    settle(engine, 8, .02)
    assert MCU in engine.damaged_boards, "A pin cannot turn a motor"
    engine = bench({"s": ("dc-supply", {"voltage": 24}), "m": ("dc-motor", {})}, [(("s", "V+"), ("m", "M+")), (("s", "GND"), ("m", "M-"))])
    settle(engine, 3, .02)
    assert engine.parts["m"].broken and engine.parts["m"].state()["rpm"] == 0


def test_relays():
    """One channel, a board of sixteen, their coils' current, and a contact that carries too much."""
    lamp = {"s": ("dc-supply", {"voltage": 12}), "l": ("resistor", {"ohms": 24, "watts": 25})}
    engine = bench({"k": ("relay", {}), **lamp}, [(V, ("k", "VCC")), (G, ("k", "GND")), ((MCU, 7), ("k", "IN")), (("s", "V+"), ("k", "COM")),
                                                 (("k", "NO"), ("l", "1")), (("l", "2"), ("s", "GND"))])
    relay, amps = engine.parts["k"], lambda: engine.measure().part("l").amps
    settle(engine)
    assert not relay.on and amps() == 0
    out(engine, 7)
    settle(engine)
    assert relay.on == ("",) and near(amps(), .5) and near(engine.measure().edge(("k", "COM")).mean(), .5, .01), (relay.on, amps())
    assert near(engine.measure().part("k").amps, .0764), engine.measure().part("k")
    relay.set_prop("trigger", "LOW")
    settle(engine)
    assert not relay.on
    engine.set_wires([wire for wire in engine.wires if wire[1] != ("k", "VCC")])
    out(engine, 7, 0)
    settle(engine)
    assert not relay.on, "Without 5 V its coil does nothing"

    engine = bench({"k": ("relay-board", {"channels": 16}), **lamp}, [(V, ("k", "VCC")), (G, ("k", "GND")), ((MCU, 7), ("k", "IN16")), ((MCU, 8), ("k", "IN1")),
                   (("s", "V+"), ("k", "COM16")), (("k", "NO16"), ("l", "1")), (("l", "2"), ("s", "GND"))])
    board = engine.parts["k"]
    out(engine, 7, 0)
    out(engine, 8, 1)
    settle(engine)
    assert board.on == ("16",) and near(amps(), .5) and len(board.terminals()) == 2 + 4 * 16, board.on
    sizes = {}
    for count in range(2, 17):
        sizes[count] = create_part("relay-board", "k", {"channels": count}).SIZE
    assert all(sizes[count] == (70 + 70 * count, 170) for count in range(2, 9)) and {sizes[count] for count in range(9, 17)} == {(630, 300)}, sizes
    board.set_prop("channels", 6)
    settle(engine)
    assert len(board.terminals()) == 26 and not any("16" in str(end[1]) for wire in engine.wires for end in wire) and amps() == 0, engine.wires
    engine = bench({"k": ("relay", {}), "s": ("dc-supply", {"voltage": 12, "current_limit": 20}), "l": ("resistor", {"ohms": .65, "watts": 50})},
                   [(V, ("k", "VCC")), (G, ("k", "GND")), (("s", "V+"), ("k", "COM")), (("k", "NC"), ("l", "1")), (("l", "2"), ("s", "GND"))])
    settle(engine, .5, .02)
    assert "Contact" in str(engine.alerts.get("k")), engine.alerts


def test_sensors():
    """Light, bend and force through a divider, gas, motion, and both ultrasonic sensors as a sketch reads them."""
    for kind, prop, low, high in (("photoresistor", "lux", 0, 100), ("flex", "bend", 0, 90), ("force", "force", 0, 20)):
        engine = bench({"x": (kind, {prop: low}), "r": ("resistor", {"ohms": 10_000})},
                       [(V, ("x", "1")), (("x", "2"), (MCU, 14)), ((MCU, 14), ("r", "1")), (("r", "2"), G)])
        volts = [engine.hub.pin_voltage(14)]
        assert near(volts[0], 5 * 10_000 / (10_000 + engine.parts["x"].resistance), .01), (kind, volts)
        engine.set_slider("x", prop, high)
        engine.run_slice(1)
        settle(engine, .01)
        volts.append(engine.hub.pin_voltage(14))
        assert volts[1] > volts[0] + .3 if kind != "flex" else volts[1] < volts[0] - .5, (kind, volts)
    engine = bench({"x": ("gas", {})}, [(V, ("x", "VCC")), (G, ("x", "GND")), (("x", "AO"), (MCU, 14)), (("x", "DO"), (MCU, 2))])
    readings = []
    for ppm in (0, 1000, 10_000):
        engine.parts["x"].set_prop("ppm", ppm)
        readings.append((round(engine.hub.pin_voltage(14), 1), engine.hub.mcu_input_level(2)))
    assert readings == [(.2, 1), (2.0, 1), (3.2, 0)] and engine.measure().part("x").amps > .15, readings

    engine = bench({"x": ("pir", {"hold": 1})}, [(V, ("x", "VCC")), (G, ("x", "GND")), (("x", "OUT"), (MCU, 2))])
    pir, level = engine.parts["x"], lambda: engine.hub.mcu_input_level(2)
    settle(engine)
    assert level() == 0
    for metres, warm in ((4, 0), (7, 1)):  # its sensitivity trimmer, with somebody at 5 and then 5.1 m
        pir.set_prop("reach", metres)
        pir.set_prop("distance", 500 + metres)
        assert level() == warm, metres
    settle(engine, 1.2)
    pir.set_prop("reach", 6)
    assert level() == 0, "Nobody moved"
    pir.set_prop("angle", 65)
    assert level() == 0, "A move outside of the field"
    pir.set_prop("angle", 10)
    assert level() == 1 and engine.hub.pin_voltage(2) == 3.3
    settle(engine, .6)
    pir.set_prop("distance", 200)
    settle(engine, .6)
    assert level() == 1, "Another move starts the time again"
    settle(engine, .6)
    assert level() == 0


def test_switch_and_header():
    """The slider joins the middle pin to its side, and a header only passes on what stands in it."""
    engine = bench({"k": ("slide-switch", {}), "h": ("header-8", {}), "r": ("resistor", {"ohms": 1000})},
                   [(V, ("k", "1")), (("k", "C"), ("r", "1")), (("r", "2"), G), ((MCU, 2), ("k", "C"))])
    level = lambda: engine.hub.mcu_input_level(2)
    assert level() == 1 and near(abs(engine.measure().edge("k").mean()), .005, .01), engine.measure().edge("k").mean()
    engine.parts["k"].set_prop("position", "right")
    assert level() == 0 and engine.measure().part("r").amps == 0
    assert len(engine.parts["h"].terminals()) == 8 and engine.measure().part("h") is None


def test_segments():
    """A digit with either common pin, and the clock display's memory, brightness and current."""
    for common, on in (("cathode", 1), ("anode", 0)):
        engine = bench({"d": ("seven-segment", {"common": common, "protected": True})},
                       [((MCU, 2), ("d", "A")), ((MCU, 3), ("d", "B")), ((MCU, 4), ("d", "G")), (G if on else V, ("d", "COM2"))])
        for pin, level in ((2, on), (3, 1 - on), (4, on)):
            out(engine, pin, level)
        settle(engine)
        engine.parts["d"].sample_light(engine.cpu_cycles())
        seen = engine.parts["d"].state()["segments"]
        assert seen[0] > .5 and seen[6] > .5 and not any(seen[1:6]) and not seen[7], (common, seen)
    engine = bench({"d": ("seven-segment", {})}, [((MCU, 2), ("d", "A")), (("d", "COM"), G)])
    out(engine, 2)
    settle(engine, 6, .05)
    assert "Segment A" in str(engine.alerts.get("d")) or engine.parts["d"].broken, engine.alerts

    engine = bench({"d": ("seven-segment-clock", {})}, [(V, ("d", "VCC")), (G, ("d", "GND"))])
    clock = engine.parts["d"]

    def send(*data):
        clock.i2c_start()
        assert all(map(clock.i2c_write, data))
        clock.i2c_stop()
    send(0x21), send(0xEF), send(0x81), send(0, 0x3F, 0, 0x06, 0, 2, 0, 0x5B, 0, 0x4F, 0)
    state = clock.state()
    assert state["digits"] == (0x3F, 0x06, 0x5B, 0x4F) and state["colon"] and state["light"] == 1, state
    bright = engine.measure().part("d").amps
    send(0xE0)
    assert clock.load_amps(5) < bright / 5 and .02 < bright < .06, (clock.load_amps(5), bright)
    send(0x80)
    assert clock.state()["light"] == 0
    send(0x85)  # one turn in a second
    seen = []
    for _ in range(10):
        settle(engine, .1)
        seen.append(clock.lit)
    assert 4 <= sum(seen) <= 6, seen


def test_infrared():
    """A key reaches every receiver as one NEC frame, and a held one repeats."""
    engine = programmed(bench({"i": ("ir-receiver", {}), "k": ("ir-remote", {})}, [(V, ("i", "VCC")), (G, ("i", "GND")), (("i", "OUT"), (MCU, 2))]))
    seen, level = [], engine.hub.mcu_input_level(2)
    assert level == 1, "It rests HIGH"

    def watch(seconds):
        nonlocal level
        cpu = engine.unos[MCU].machine.cpu
        for _ in range(round(seconds / 50e-6)):
            engine.run_idle(50e-6)
            if (now := engine.hub.mcu_input_level(2)) != level:
                seen.append((now, cpu.cycles / FREQ * 1e6))
                level = now
    engine.parts["k"].set_key("5")
    watch(.08)
    lengths = [round(b[1] - a[1]) for a, b in zip(seen, seen[1:])]
    assert len(seen) == 68 and abs(lengths[0] - 9000) < 120 and abs(lengths[1] - 4500) < 120, (len(seen), lengths[:4])
    bits = sum((length > 1100) << at for at, length in enumerate(lengths[3::2]))
    assert bits & 0xFF == 0 and bits >> 8 & 0xFF == 0xFF and bits >> 16 & 0xFF == 0x1C and bits >> 24 & 0xFF == 0xE3, hex(bits)
    del seen[:]
    watch(.05)
    assert len(seen) == 4 and abs(seen[2][1] - seen[1][1] - 2250) < 120, seen
    engine.parts["k"].set_key("")
    del seen[:]
    watch(.15)
    assert not seen


def test_libraries():
    """IRremote and Adafruit's LED Backpack in a real sketch, `sketches/parts.ino`, with the PING))) and the gas sensor."""
    engine = bench({"i": ("ir-receiver", {}), "k": ("ir-remote", {}), "c": ("seven-segment-clock", {}), "p": ("ping", {"distance": 120}), "g": ("gas", {"ppm": 1000})},
                   [((MCU, 2), ("i", "OUT")), ((MCU, 18), ("c", "SDA")), ((MCU, 19), ("c", "SCL")), ((MCU, 7), ("p", "SIG")), ((MCU, 14), ("g", "AO")),
                    *(((pid, pin), rail) for pid in "icpg" for pin, rail in (("VCC", V), ("GND", G)))])
    said = bytearray()
    engine.on("serial_tx", lambda byte, **_: said.append(byte))
    engine.load_firmware(Path(__file__).parent / "sketches" / "parts.hex")

    def run(seconds):
        for _ in range(round(seconds * 200)):
            engine.run_slice(FREQ // 200)

    run(.5)
    clock = engine.parts["c"].state()
    assert clock["digits"] == (0x06, 0x5B, 0x4F, 0x66) and clock["colon"] and clock["light"] == 1, clock
    engine.parts["k"].set_key("5")
    run(.35)
    engine.parts["k"].set_key("")
    run(.4)
    text = said.decode()
    assert "ready" in text and text.count("key 1C") == 1 and 1 <= text.count("again 1C") <= 4, text
    assert any(f"cm {cm}" in text for cm in (119, 120, 121)) and "gas " in text, text
    volts = engine.parts["g"].volts
    assert near(int(text.split("gas ")[-1].split()[0]), volts / engine.hub.volts(V) * 1023, .02), (text, volts)


def test_instruments():
    """The generator's waves on a meter, at a pin and on the oscilloscope, up to 1 MHz, and what a sketch's PWM looks like there."""
    scope = {"o": ("oscilloscope", {}), "m": ("multimeter", {})}
    probes = [(("g", "V~"), ("o", "CH1")), (("g", "GND"), ("o", "GND")), (("m", "V"), ("g", "V~")), (("m", "COM"), ("g", "GND")), (("g", "GND"), G)]
    for wave, volts in (("square", 2.5), ("sine", 2.5 / 2 ** .5), ("triangle", 2.5 / 3 ** .5)):
        for hertz, base in ((50, "10 ms"), (1000, "500 µs"), (2000, "200 µs"), (20_000, "20 µs"), (1_000_000, "1 µs")):
            engine = programmed(bench({"g": ("function-generator", {"waveform": wave, "offset": 0, "frequency": hertz}), **scope}, probes))
            engine.parts["o"].props["time"] = base
            began = time.perf_counter()
            for turn in range(60):
                engine.run_slice(FREQ // 200 - 311 * turn)  # the window's slices are not even, either
            took = time.perf_counter() - began
            line, text = engine.parts["o"].picture()["CH1"]
            meter = engine.measure().meter(engine.parts["m"])[0]
            assert near(meter.volts, volts, .05) and meter.ac, (wave, hertz, meter)
            assert near(max(line), 2.5, .06) and near(min(line), -2.5, .06), (wave, hertz, max(line), min(line))
            assert near(float(text.split("  ")[1].split()[0]) * (1000 if "kHz" in text else 1), hertz, .01), (wave, hertz, text)
            middle = [at for at in range(400) if line[at] <= 0 < line[at + 1]]
            gaps = [after - at for at, after in zip(middle, middle[1:])]
            assert max(gaps) - min(gaps) <= 2, (wave, hertz, gaps)
            assert took < 3, (wave, hertz, took)
    # Its offset lifts it, and its knobs work while it runs.
    engine = programmed(bench({"g": ("function-generator", {}), **scope}, probes))
    engine.run_slice(FREQ // 10)
    line, text = engine.parts["o"].picture()["CH1"]
    assert min(line) == 0 and near(max(line), 5) and abs(engine.measure().meter(engine.parts["m"])[0].volts - 2.5) < .1, text
    # A wave below 0 V harms a pin of the Uno, but not the oscilloscope. One from 0 to 5 V harms neither.
    for offset, harmed in ((2.5, False), (0, True)):
        engine = programmed(bench({"g": ("function-generator", {"offset": offset}), "o": ("oscilloscope", {})}, [*probes[:2], (("g", "V~"), (MCU, 14)), probes[-1]]))
        settle(engine, 3)
        assert not engine.parts["o"].broken and bool(engine.damaged_boards or engine.alerts) == harmed, (offset, engine.alerts)
    # PWM, a capacitor that charges, and an input without a wire.
    engine = programmed(bench({"o": ("oscilloscope", {}), "r": ("resistor", {"ohms": 1000}), "c": ("capacitor-film", {"farads": 1})},
                              [((MCU, 9), ("o", "CH1")), (G, ("o", "GND"))]))
    out(engine, 9, duty=.25)
    engine.run_slice(FREQ // 10)
    picture = engine.parts["o"].picture()
    line, text = picture["CH1"]
    assert list(picture) == ["CH1"] and near(sum(line) / len(line), 1.25, .1) and "490 Hz" in text, text
    # A picture reads the end of what the oscilloscope saw. With 40,000 changes, four of them took the window 30% of its time.
    read, part = [], engine.parts["o"]

    class Seen(deque):
        def __reversed__(self):
            for entry in super().__reversed__():
                read.append(entry)
                yield entry

    now = engine.cpu_cycles()
    part._seen["CH1"] = Seen((now - 50 * back, "ramp", back % 100 / 20) for back in reversed(range(40_000)))
    line, _text = part.picture()["CH1"]
    assert near(max(line), 4.95, .1) and len(read) < 11_000, (max(line), len(read))
    engine.set_live(False)
    assert not engine.parts["o"].picture()


def test_power_draw():
    """The owner's circuit of 2026-12-26 on one bench supply, with the currents that they gave for each part."""
    parts = {"p": ("dc-supply", {"voltage": 5}), "lcd": ("lcd-i2c", {"cols": "20", "rows": "4"}), "k": ("relay-board", {}),
             "gear": ("gearmotor", {}), "motor": ("dc-motor", {}), "r": ("resistor", {"ohms": 220}), "led": ("led", {})}
    plus, minus = ("p", "V+"), ("p", "GND")
    wires = [(plus, V), (minus, G), (plus, (MCU, board_pin("tiny", "5V"))), (minus, (MCU, board_pin("tiny", "GND")))]
    wires += [(end, (uid, pin)) for uid in ("lcd", "k") for end, pin in ((plus, "VCC"), (minus, "GND"))]
    wires += [((MCU, 14 + channel), ("k", f"IN{channel + 1}")) for channel in range(4)]
    wires += [(plus, ("k", "COM1")), (("k", "NO1"), ("gear", "M+")), (("gear", "M-"), minus),
              (plus, ("k", "COM2")), (("k", "NO2"), ("motor", "M+")), (("motor", "M-"), minus),
              (plus, ("k", "COM4")), (("k", "NO4"), ("r", "1")), (("r", "2"), ("led", "A")), (("led", "K"), minus)]

    def switched_on(changes=None, **limits):
        """The circuit with its relays off, and what the supply gave until now."""
        engine = bench(parts | {"p": ("dc-supply", {"voltage": 5, **limits})}, wires, {MCU: "uno", "tiny": "attiny85"})
        engine.board_amps = changes or {}
        engine.set_usb_power(())
        relays(engine, on=False)
        settle(engine, .3)
        return engine, engine.parts["p"]

    def relays(engine, on):
        for channel in range(4):
            out(engine, 14 + channel, not on)  # the board switches on with a LOW

    engine, supply = switched_on()
    assert abs(supply.amps - .135) < .002 and supply.peak == supply.amps, (supply.amps, supply.peak)
    relays(engine, on=True)
    settle(engine, .03)
    assert engine.parts["k"].on == ("1", "2", "3", "4") and near(supply.peak, 2.75), supply.peak
    settle(engine, .1)
    assert supply.amps < .8, f"{supply.amps} A, 0.1 s after the start"
    settle(engine, .5)
    state = supply.state()
    assert near(state["amps"], .71) and near(state["watts"], 5 * state["amps"]) and near(state["peak"], 2.75), state
    found = {uid: 1000 * engine.measure().part(uid).amps for uid in parts}
    typical = {"lcd": 80, "k": 4 * (71.4 + 5), "gear": 160, "motor": 100, "led": (5 - 2) / 220 * 1000}
    assert all(near(found[uid], amps, .03) for uid, amps in typical.items()), found
    assert not engine.alerts, engine.alerts
    relays(engine, on=False)
    settle(engine, .5)
    assert near(supply.amps, .135) and near(supply.peak, 2.75), "The peak stays until the next Play"
    engine.set_live(False)
    engine.set_live(True)
    assert supply.peak < .2, supply.peak

    engine, supply = switched_on(current_limit=2.6)  # a supply that is too small says so
    relays(engine, on=True)
    settle(engine, .04)
    title, detail, burned = engine.alerts["p"]
    assert "2.6 A" in title and "2.75 A" in title and not burned and supply.peak <= 2.6 + 1e-6, (title, detail, supply.peak)
    settle(engine, 2.5)
    assert "p" not in engine.alerts and near(supply.amps, .71), (engine.alerts, supply.amps)
    engine, supply = switched_on({MCU: .080, "tiny": .001})  # every figure can be changed
    assert near(supply.amps, .161), supply.amps
    for uid, name, value in (("gear", "running_ma", 300), ("motor", "stall_ma", 400), ("k", "coil_ma", 40), ("k", "led_ma", 0), ("lcd", "lit_ma", 20)):
        engine.parts[uid].set_prop(name, value)
    relays(engine, on=True)
    settle(engine, .6)
    assert near(supply.amps, .081 + .020 + .160 + .300 + .100 + .0136, .03) and near(supply.peak, .081 + .020 + .160 + 1.3 + .4 + .0136, .03), (supply.amps, supply.peak)


def main() -> int:
    tests = {name.removeprefix("test_"): test for name, test in globals().items() if name.startswith("test_")}
    for name in sys.argv[1:] or tests:
        tests[name]()
        print(f"  ok    {name}")
    print("The new parts passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
