"""The parts of the second list of 2026-12-26 in circuits that people build with them: the inductor, light, DIP switches,
probes, gas sensors, bare relays, the stepper motor, NeoPixels, the distance sensors, and the SD card.
Run it with names to do only those: test_more_parts.py inductor steppers
"""

from __future__ import annotations

import math
import shutil
import sys
from collections import namedtuple
from pathlib import Path
from tempfile import TemporaryDirectory

from test_new_parts import FREQ, G, MCU, V, bench, near, out, programmed, settle

from sim.engine import SimulatorEngine
from sim.parts import CATALOG, create_part
from sim.parts.neopixels import NEOPIXELS
from sim.parts.probes import GAS_SERIES


SKETCHES = Path(__file__).parent / "sketches"


def powered(part, plus="VCC", ground="GND"):
    return [(V, (part, plus)), (G, (part, ground))]


def loaded(engine, name):
    engine.load_firmware(SKETCHES / f"{name}.hex")
    engine.start()
    return engine


def seconds(engine, time):
    engine.run_slice(round(FREQ * time))


def volts(engine, part, pin):
    return engine.hub.volts((part, pin))


def test_inductor():
    """Its current climbs and falls as the formula says, it smooths fast PWM, and its spark needs a diode."""
    engine = programmed(bench({"r": ("resistor", {"ohms": 100}), "l": ("inductor", {"inductance": 1, "unit": "H", "rating": 1})},
                              [(9, ("r", "1")), (("r", "2"), ("l", "1")), (("l", "2"), G)]))
    coil = engine.parts["l"]
    assert near(coil.OHMS, 20) and coil.style == "iron"
    out(engine, 9)
    seconds(engine, .008)
    high = engine.hub.volts(("r", "1"))
    assert near(coil.amps, high / 120 * (1 - math.exp(-.96)), .04), coil.amps
    seconds(engine, .1)
    assert near(coil.amps, high / 120, .02)
    out(engine, 9, 0)
    seconds(engine, .008)
    volts(engine, "l", "1")  # which brings it to this very moment
    assert near(coil.amps, high / 120 * math.exp(-.96), .03), coil.amps

    # A buck converter: 40 % of 5 V at the Uno's fastest PWM give 2 V behind the coil.
    engine = programmed(bench({"l": ("inductor", {"inductance": 330}), "c": ("capacitor-electrolytic", {}), "r": ("resistor", {"ohms": 100})},
                              [(9, ("l", "1")), (("l", "2"), ("c", "+")), (("c", "-"), G), (("r", "1"), ("c", "+")), (("r", "2"), G)]))
    engine.hub.mcu_update(9, mode="out", level=1, duty=.4, freq=62_500)
    seconds(engine, .6)
    assert near(engine.parts["c"].volts, 2.0, .03), engine.parts["c"].volts

    # A transistor cuts its current. A diode beside it lets that fade, and without one the voltage jumps to where the transistor breaks down.
    for diode in True, False:
        parts = {"s": ("dc-supply", {"voltage": 9}), "b": ("resistor", {"ohms": 1000}), "q": ("npn", {}),
                 "l": ("inductor", {"inductance": 100, "unit": "mH", "rating": .5})}
        wires = [(9, ("b", "1")), (("b", "2"), ("q", "B")), (("q", "E"), G), (("s", "GND"), G), (("s", "V+"), ("l", "1")), (("l", "2"), ("q", "C"))]
        if diode:
            parts["d"], wires = ("diode", {}), [*wires, (("d", "A"), ("q", "C")), (("d", "K"), ("s", "V+"))]
        engine = programmed(bench(parts, wires))
        out(engine, 9)
        seconds(engine, .2)
        before = engine.parts["l"].amps
        out(engine, 9, 0)
        spike = 0.0
        for _ in range(400):
            seconds(engine, 5e-6)
            engine.hub.charge()
            spike = max(spike, volts(engine, "q", "C"))
        left = engine.parts["l"].amps
        assert before > .3 and (left > .5 * before and spike < 11 if diode else left < .01 * before and 60 < spike < 75), (diode, before, left, spike)

    looks = {engine.parts["l"].style}
    for value, unit, rating in (100, "nH", 1), (100, "uH", 1), (10, "mH", .5), (470, "uH", 5), (2, "H", .3), (1, "GH", .1), (1, "pH", 1):
        part = CATALOG["inductor"]("x", {"inductance": value, "unit": unit, "rating": rating})
        looks.add(part.style)
        assert part.conductors()[0][2] > 0 and part.SIZE
    assert looks == {"air", "axial", "drum", "ring", "iron"}


def test_transformer():
    """Its voltages follow its turns and its load, each type and both dots, and it feeds a rectifier. It gives nothing on
    direct current, burns when too much is taken from it, and works in a switching supply."""
    mains = lambda volts=230.0, hertz=50: ("ac-supply", {"voltage": volts, "frequency": hertz, "current_limit": 10.0})
    load = lambda ohms: ("resistor", {"ohms": ohms, "watts": 50.0})
    primary = [(("a", "V~"), ("t", "P1")), (("a", "GND"), ("t", "P2"))]

    def circuit(props=None, ohms=None, ends=("S1", "S2"), more=(), volts=230.0):
        wires = [(("t", ends[0]), ("l", "1")), (("t", ends[1]), ("l", "2"))] if ohms else []
        engine = bench({"a": mains(volts), "t": ("transformer", props or {}), **({"l": load(ohms)} if ohms else {})}, [*primary, *wires, *more])
        settle(engine, .2)
        return engine, {name: found[0] for name, found in engine.parts["t"].readings().items()}

    engine, seen = circuit()
    idle = engine.measure().part("t")
    assert near(seen["S1"], 23) and idle.ac and .01 < idle.amps < .04 and idle.watts < 1, (seen, idle)
    engine, full = circuit(ohms=22)
    taken, given = engine.measure().part("t"), engine.measure().part("l")
    assert 20 < full["S1"] < seen["S1"] and not engine.stress_alerts, (full, engine.stress_alerts)
    assert near(taken.watts, given.watts + engine.parts["t"].watts, .01), "What goes in comes out, or heats it"
    for ground in ("l", "1"), ("l", "2"):  # its secondary floats, so either end can be the ground
        assert near(circuit(ohms=22, more=[(ground, G)])[1]["S1"], full["S1"], .001)

    # Each type gives what it says, and the half of a center tap is half of it.
    assert near(circuit({"type": "Center tap"}, 220, ("S1", "CT"))[1]["S1"], 12, .03)
    assert near(circuit({"type": "Autotransformer"}, 10_000, ("S1", "P2"))[1]["S1"], 115, .03)
    assert near(circuit({"type": "Step-up"}, 22_000, volts=12.0)[1]["S1"], 230, .03)
    part = create_part("transformer", "t", {"type": "Step-up"})
    assert (part.props["primary"], part.props["secondary"]) == (12, 230) and part.spec() == "12 V to 230 V, 24 VA"
    part.set_prop("secondary", 6.0)
    assert part.props["type"] == "Step-down" and "CT" not in part.terminals()
    part.set_prop("type", "Autotransformer")
    part.set_prop("dots", "Inverted")
    assert part.props["dots"] == "In phase" and not part.inverted, "One winding cannot be the other way around"

    # In phase the two voltages add up, and with the other dot below they work against each other.
    for dots, wanted in ("In phase", 253), ("Inverted", 207):
        engine = bench({"a": mains(), "t": ("transformer", {"dots": dots}), "m": ("multimeter", {})},
                       [*primary, (("t", "S2"), ("a", "V~")), (("m", "V"), ("t", "S1")), (("m", "COM"), ("a", "GND"))])
        settle(engine, .2)
        assert near(engine.measure().meter(engine.parts["m"])[0].volts, wanted), (dots, engine.measure().meter(engine.parts["m"]))

    engine = bench({"s": ("dc-supply", {"voltage": 12.0}), "t": ("transformer", {}), "l": load(22)},
                   [(("s", "V+"), ("t", "P1")), (("s", "GND"), ("t", "P2")), (("t", "S1"), ("l", "1")), (("t", "S2"), ("l", "2"))])
    settle(engine, 1)
    assert engine.parts["t"].gets_dc and abs(engine.measure().part("l").volts) < .1, engine.parts["t"].readings()
    engine, _ = circuit(more=[(("t", "S1"), ("t", "S2"))])
    settle(engine, 1)
    assert engine.parts["t"].broken and "Overheating" in engine.stress_alerts["t"][1], engine.stress_alerts

    # The power supply of the owner's picture: bridge rectifier, filter capacitor and load.
    bridge = [(("t", "S1"), ("d0", "A")), (("t", "S2"), ("d1", "A")), (("d2", "K"), ("t", "S1")), (("d3", "K"), ("t", "S2")),
              (("d0", "K"), ("c", "+")), (("d1", "K"), ("c", "+")), (("d2", "A"), ("c", "-")), (("d3", "A"), ("c", "-")),
              (("l", "1"), ("c", "+")), (("l", "2"), ("c", "-"))]
    engine = bench({"a": mains(), "t": ("transformer", {}), **{f"d{at}": ("diode", {}) for at in range(4)}, "l": load(100),
                    "c": ("capacitor-electrolytic", {"capacitance": 1000.0, "rating": 63.0})}, [*primary, *bridge])
    settle(engine, 1)
    assert 26 < engine.parts["c"].volts < 31 and not engine.stress_alerts, (engine.parts["c"].volts, engine.stress_alerts)

    # A flyback supply: a transistor switches the primary, and the other dot lets the core give its energy when that is off.
    engine = bench({"s": ("dc-supply", {"voltage": 12.0}), "q": ("nmos", {}), "d": ("diode-schottky", {}), "l": load(47),
                    "t": ("transformer", {"core": "Ferrite", "dots": "Inverted", "primary": 12.0, "secondary": 12.0, "inductance": .1}),
                    "g": ("function-generator", {"waveform": "square", "frequency": 50e3, "amplitude": 10.0, "offset": 5.0}),
                    "c": ("capacitor-electrolytic", {"capacitance": 100.0, "rating": 63.0})},
                   [(("s", "V+"), ("t", "P1")), (("t", "P2"), ("q", "D")), (("q", "S"), ("s", "GND")), (("g", "V~"), ("q", "G")),
                    (("g", "GND"), ("s", "GND")), (("t", "S1"), ("d", "A")), (("d", "K"), ("c", "+")), (("t", "S2"), ("c", "-")),
                    (("l", "1"), ("c", "+")), (("l", "2"), ("c", "-"))])
    settle(engine, .3)
    assert near(engine.parts["c"].volts, 12.2, .06) and engine.parts["s"].state()["mode"] == "CV", (engine.parts["c"].volts, engine.parts["s"].state())


def test_light():
    """The bulb is bright at its rated voltage, dim below it, burns out above, and a cold one takes much more current."""
    def lit(supply, seconds=.6, **props):
        engine = bench({"s": ("dc-supply", {"voltage": supply}), "b": ("light-bulb", {"volts": 6.0, "watts": 3.0} | props)},
                       [(("s", "V+"), ("b", "1")), (("s", "GND"), ("b", "2"))])
        settle(engine, .004, .001)
        first = engine.hub.part_branches["b"][0].mean(lambda volts, amps: amps)
        settle(engine, seconds, .001)
        return engine.parts["b"], first
    bulb, first = lit(6)
    assert near(bulb.light, 1, .15) and near(bulb.taken, 3, .06) and first > 1, (bulb.light, bulb.taken, first)
    assert 0 < lit(4)[0].light < .4 and lit(1)[0].light < .02
    assert lit(12, 3.2)[0].broken
    engine = bench({"b": ("light-bulb", {})}, [(9, ("b", "1")), (("b", "2"), G)])
    out(engine, 9)
    settle(engine, 1.5)
    assert MCU in engine.damaged_boards  # a pin cannot feed it

    # The phototransistor and the photodiode against 10 kΩ and 100 kΩ.
    for kind, plus, minus, ohms in ("phototransistor", "C", "E", 10_000), ("photodiode", "K", "A", 100_000):
        engine = bench({"p": (kind, {"lux": 0.0}), "r": ("resistor", {"ohms": ohms})}, [(V, ("p", plus)), (("p", minus), ("r", "1")), (("r", "2"), G)])
        seen = []
        for lux in 0, 25, 50, 75, 100:
            engine.set_slider("p", "lux", float(lux))
            engine.run_slice(1)
            while engine.inbox:
                engine.inbox.popleft()()
            settle(engine, .01)
            seen.append(volts(engine, "r", "1"))
        assert seen == sorted(seen) and seen[0] < .05 and seen[-1] > 4.4 and seen[1] < seen[2] < 2.6, (kind, seen)
    engine = bench({"p": ("photodiode", {"lux": 80.0}), "r": ("resistor", {"ohms": 1_000_000})}, [(("p", "A"), ("r", "1")), (("p", "K"), G), (("r", "2"), G)])
    settle(engine, .01)
    assert .3 < volts(engine, "r", "1") < .5  # a small solar cell


def test_switches():
    """Each lever joins its own two pins, the double one two pairs, and the tilt sensor opens when it leans."""
    for kind, levers, contacts in ("dip-spst-4", 4, 4), ("dip-spst-6", 6, 6), ("dip-dpst", 1, 2):
        engine = bench({"d": (kind, {})}, [(V, ("d", f"A{n}")) for n in range(1, contacts + 1)] + [((1 + n), ("d", f"B{n}")) for n in range(1, contacts + 1)])
        for n in range(1, contacts + 1):
            engine.hub.mcu_update(1 + n, mode="in", pull=False)
        part = engine.parts["d"]
        assert len(part.LIVE) == levers and set(part.prop_defs()) == set(part.LIVE) and len(part.terminals()) == 2 * contacts
        part.set_prop(f"s{levers}", True)
        engine.run_idle(.01)
        engine._rewire_if_dirty()
        joined = [n for n in range(1, contacts + 1) if engine.hub.term_net["d", f"A{n}"] == engine.hub.term_net["d", f"B{n}"]]
        assert joined == ([1, 2] if levers == 1 else [levers]), (kind, joined)
    engine = bench({"t": ("tilt", {}), "r": ("resistor", {"ohms": 10_000})}, [(V, ("t", "1")), (("t", "2"), ("r", "1")), (("r", "2"), G)])
    settle(engine, .01)
    assert volts(engine, "r", "1") > 4.5
    engine.parts["t"].set_prop("tilt", 60.0)
    engine._rewire_if_dirty()
    settle(engine, .01)
    assert volts(engine, "r", "1") < .1


KEYPAD_PINS = {**{f"R{n}": 10 - n for n in range(1, 5)}, **{f"C{n}": 6 - n for n in range(1, 5)}}  # as in sketches/keypad.ino
MATRIX_PINS = {**{f"R{n}": 13 + n for n in range(1, 5)}, **{f"C{n}": 9 + n for n in range(1, 5)}}


def test_keypads():
    """A key joins its row and column while it is down. The library Keypad and a plain scan find it, also through resistors,
    several at once and a ghost with them. A held key stays down, and a stop lets all of them up."""
    def said(engine, text, *moves, wait=.12):
        """What the sketch prints after each move of a finger, as (part, key, held)."""
        lines = []
        for uid, key, *held in moves:
            before = len(text)
            engine.hold(uid, held[0], key) if held else engine.press(uid, bool(key), key)
            seconds(engine, wait)
            lines.append(text[before:].decode().split("\r\n")[:-1])
        return lines

    for kind, resistors in ("keypad-4x4", False), ("keypad-4x4", True), ("keypad-4x3", False):
        parts, wires = {"k": (kind, {}), "m": ("button-matrix", {})}, [(pin, ("m", name)) for name, pin in MATRIX_PINS.items()]
        for name in create_part(kind, "k").terminals():
            if resistors and name[0] == "C":
                parts["r" + name] = "resistor", {"ohms": 220}
                wires += (KEYPAD_PINS[name], ("r" + name, "1")), (("r" + name, "2"), ("k", name))
            else:
                wires.append((KEYPAD_PINS[name], ("k", name)))
        engine, text = bench(parts, wires), bytearray()
        engine.on("serial_tx", lambda byte, text=text, **_: text.append(byte))
        loaded(engine, "keypad")
        seconds(engine, .3)
        assert text.decode() == "ready\r\n", "Nobody pressed a key"
        for keys in engine.parts["k"].KEYS:
            for key in keys:
                assert said(engine, text, ("k", key), ("k", "")) == [["+" + key], ["-" + key]], (kind, key, text[-40:])
        for number in range(1, 17):
            assert said(engine, text, ("m", f"S{number}"), ("m", "")) == [[f"S {number}"], ["S"]], (number, text[-40:])
        # Three corners of a rectangle join the fourth, as there are no diodes: with 1, 2 and 4 the 5 seems to be down.
        assert said(engine, text, ("k", "1", True), ("k", "2", True), ("k", "4", True)) == [["+1"], ["+2"], ["+4", "+5"]], text[-60:]
        assert engine.parts["k"].state() == {"down": ("1", "2", "4"), "held": ("1", "2", "4")}
        assert said(engine, text, ("k", "2"), ("k", "")) == [[], ["-2", "-5"]], "A press takes a held key over"
        assert said(engine, text, ("m", "S1", True), ("m", "S16", True), ("m", "S6")) == [["S 1"], ["S 1 16"], ["S 1 6 16"]]
        assert not engine.stress_alerts and not any(part.broken for part in engine.parts.values())
        engine.set_live(False)
        engine.reset()
        assert not any(engine.parts[uid].down for uid in "km"), "A stop lets every key up"
        engine.parts["k"].press(True, "5")
        assert not engine.parts["k"].down, "Keys only work while the circuit runs"

    # An ESP32 answers a read between its own pins by itself, so it hears which ones a key joins, and never its own level.
    class Link:
        def join(self, _uid, groups):
            self.groups = list(groups)
            return True

    row, column, flag = 1 << 14, 1 << 33, 1 << 24
    for resistor, rest in (None, 2), ("3V3", 1), ("GND", 0):
        pull = {"r": ("resistor", {"ohms": 10_000})} if resistor else {}
        engine = bench({"k": ("keypad-4x4", {}), **pull}, [(14, ("k", "R2")), (33, ("k", "C2")), *([(14, ("r", "1")), (("r", "2"), (MCU, resistor))] if pull else [])],
                       {MCU: "esp32"})
        engine.air = Link()
        settle(engine, .1)
        clock = iter(range(engine.test_clock, 10 ** 12, 2_000_000))
        next(clock)
        for key, joins in ("", False), ("4", False), ("5", True), ("", False):
            engine.parts["k"].set_key(key)
            engine.apply_esp_gpio(next(clock), column, 0, row, 0, {})  # the column is LOW and the row has its pull-up
            high, low, _ = engine.esp_inputs()
            assert high & flag and engine.air.groups == ([(row | column, rest)] if joins else []), (key, engine.air.groups)
            seen = 2 if high & row and low & row or not (high | low) & row else int(bool(high & row))
            assert seen == (rest if joins else 1 if rest == 2 else seen), (resistor, key, seen)
    engine = bench({"b": ("button", {})}, [(14, ("b", "P")), (("b", "C"), G)], {MCU: "esp32"})
    assert not engine.esp_inputs()[0] & flag, "A button to ground needs none of this"

    # A key carries what flows through it, and stands no more than its foil.
    for ohms, broken in (330, False), (47, True):
        engine = bench({"k": ("keypad-4x4", {}), "r": ("resistor", {"ohms": ohms, "watts": 2.0}), "p": ("dc-supply", {"voltage": 5.0, "current": 2.0})},
                       [(("p", "V+"), ("k", "R1")), (("k", "C1"), ("r", "1")), (("r", "2"), ("p", "GND"))])
        engine.parts["k"].press(True, "2")
        settle(engine, .01)
        assert volts(engine, "r", "1") < .1, "Another key joins other pins"
        engine.parts["k"].press(True, "1")
        settle(engine, .01)
        assert near(engine.measure().edge(("k", "R1", "C1")).mean(), 5 / ohms, .02) and volts(engine, "r", "1") > 4.9
        settle(engine, 6)
        assert engine.parts["k"].broken == broken, (ohms, engine.stress_alerts)
        assert volts(engine, "r", "1") > 4.9 or broken


def test_probes():
    engine = bench({"t": ("tmp36", {"celsius": 25.0}), "s": ("soil", {"moisture": 0.0})}, [*powered("t"), *powered("s"), (18, ("t", "OUT")), (19, ("s", "SIG"))])
    assert near(engine.hub.pin_voltage(18), .75)
    engine.parts["t"].set_prop("celsius", -40.0)
    assert near(engine.hub.pin_voltage(18), .1)
    wet = []
    for moisture in 0, 30, 60, 100:
        engine.parts["s"].set_prop("moisture", float(moisture))
        wet.append(engine.hub.pin_voltage(19))
    assert wet == sorted(wet) and wet[0] < .1 and wet[-1] > 4, wet
    engine = bench({"t": ("tmp36", {})}, [(V, ("t", "VCC")), (18, ("t", "OUT"))])  # no ground
    settle(engine, .01)
    assert not engine.parts["t"].powered


def test_gas():
    """More gas moves AO the way of the data sheet, DO follows its trimmer, and the bare can needs its heater."""
    assert len(GAS_SERIES) == 12
    for part in GAS_SERIES:
        engine = bench({"g": (part.KIND, {})}, [*powered("g"), (18, ("g", "AO")), (2, ("g", "DO"))])
        seen = []
        for share in 0, .1, .4, 1:
            engine.parts["g"].set_prop("ppm", share * part.ppm.maximum)
            seen.append(engine.hub.pin_voltage(18))
        rising = part.SLOPE < 0
        assert seen == sorted(seen, reverse=not rising) and abs(seen[-1] - seen[0]) > .3 and max(seen) < 5, (part.LABEL, seen)
        engine.parts["g"].set_prop("threshold", (seen[0] + seen[-1]) / 2)
        assert engine.parts["g"].state()["alarm"] is rising
    engine = bench({"g": ("gas-mq214", {"ppm": 5000.0}), "r": ("resistor", {"ohms": 10_000})},
                   [(("g", "A"), V), (("g", "B"), ("r", "1")), (("r", "2"), G), (("g", "H2"), G), (("g", "H1"), ("s", "V+")), (("s", "GND"), G)][:4])
    settle(engine, .02)
    cold = volts(engine, "r", "1")
    engine = bench({"g": ("gas-mq214", {"ppm": 5000.0}), "r": ("resistor", {"ohms": 10_000})},
                   [(("g", "A"), V), (("g", "B"), ("r", "1")), (("r", "2"), G), (("g", "H2"), G), (("g", "H1"), V)])
    settle(engine, .02)
    assert cold < .1 and near(volts(engine, "r", "1"), 2.27, .06), (cold, volts(engine, "r", "1"))


def test_power_switches():
    """A TIP120 and the two small MOSFETs switch, and the bare relays move on their coil's voltage only."""
    engine = bench({"b": ("resistor", {"ohms": 1000}), "q": ("tip120", {}), "s": ("dc-supply", {"voltage": 12}), "l": ("resistor", {"ohms": 12, "watts": 25.0})},
                   [(9, ("b", "1")), (("b", "2"), ("q", "B")), (("q", "E"), G), (("s", "GND"), G), (("s", "V+"), ("l", "1")), (("l", "2"), ("q", "C"))])
    out(engine, 9)
    settle(engine, .05)
    assert near(engine.parts["q"].amps, .9, .06) and volts(engine, "q", "C") < 1.2, engine.parts["q"].state()
    out(engine, 9, 0)
    settle(engine, .01)
    assert engine.parts["q"].amps < 1e-3
    engine = bench({"q": ("nmos-small", {}), "l": ("resistor", {"ohms": 100, "watts": 1.0})}, [(9, ("q", "G")), (("q", "S"), G), (("l", "2"), ("q", "D")), (V, ("l", "1"))])
    out(engine, 9)
    settle(engine, .01)
    assert volts(engine, "q", "D") < .3
    engine = bench({"q": ("pmos-small", {}), "l": ("resistor", {"ohms": 1000})}, [(9, ("q", "G")), (("q", "S"), V), (("l", "1"), ("q", "D")), (G, ("l", "2"))])
    for level, wanted in (1, 0), (0, 5):
        out(engine, 9, level)
        settle(engine, .01)
        assert abs(volts(engine, "l", "1") - wanted) < .4

    for kind, poles in ("relay-spdt", ("",)), ("relay-dpdt", ("1", "2")):
        engine = bench({"k": (kind, {}), "b": ("resistor", {"ohms": 1000}), "q": ("npn", {}), "d": ("diode", {})},
                       [(9, ("b", "1")), (("b", "2"), ("q", "B")), (("q", "E"), G), (V, ("k", "COIL1")), (("k", "COIL2"), ("q", "C")),
                        (("d", "K"), ("k", "COIL1")), (("d", "A"), ("k", "COIL2")), *((V, ("k", f"COM{pole}")) for pole in poles)])
        relay, net = engine.parts["k"], engine.hub.term_net
        settle(engine, .05)
        assert not relay.on
        out(engine, 9)
        settle(engine, .05)
        engine._rewire_if_dirty()
        assert relay.on and all(net["k", f"COM{pole}"] == net["k", f"NO{pole}"] != net["k", f"NC{pole}"] for pole in poles)
        out(engine, 9, 0)
        settle(engine, .05)
        assert not relay.on
        engine = bench({"k": (kind, {})}, [(9, ("k", "COIL1")), (("k", "COIL2"), G)])
        out(engine, 9)
        settle(engine, 3)
        assert (MCU in engine.damaged_boards) is (kind == "relay-spdt")  # the coil of the double one takes just under 40 mA


def test_vibration():
    engine = bench({"s": ("dc-supply", {"voltage": 3}), "m": ("vibration-motor", {})}, [(("s", "V+"), ("m", "M+")), (("s", "GND"), ("m", "M-"))])
    settle(engine, .5)
    state = engine.parts["m"].state()
    assert state["shake"] > .9 and near(state["rpm"], 12_000, .12) and .04 < state["amps"] < .06, state
    engine.set_live(False)
    assert not engine.parts["m"].state()["shake"]


def test_usb_cable():
    """The bare end of a USB cable gives 5 V between red and black, and its data wires carry nothing."""
    engine = bench({"u": ("usb-cable", {}), "r": ("resistor", {"ohms": 100, "watts": .5})}, [(("u", "V+"), ("r", "1")), (("u", "GND"), ("r", "2"))])
    settle(engine, .05)
    assert near(engine.parts["u"].amps, .05) and set(engine.parts["u"].terminals()) == {"V+", "D-", "D+", "GND"}
    engine = bench({"u": ("usb-cable", {})}, [(("u", "V+"), V), (("u", "GND"), G)])
    engine.set_usb_power(())
    settle(engine, .05)
    assert engine.powered(MCU)


def test_steppers():
    """The Stepper library turns the motor by its number of steps, through the board and as one set."""
    pins = tuple(enumerate((8, 9, 10, 11), 1))
    motor = [(("d", a), ("m", b)) for a, b in zip("ABCD", ("BLUE", "PINK", "YELLOW", "ORANGE"))] + [(("d", "COM"), ("m", "RED"))]
    for parts, wires, uid in (({"d": ("uln2003", {}), "m": ("stepper", {})}, [*((pin, ("d", f"IN{n}")) for n, pin in pins), *powered("d"), *motor], "m"),
                              ({"m": ("stepper-set", {})}, [*((pin, ("m", f"IN{n}")) for n, pin in pins), *powered("m")], "m")):
        engine = loaded(bench(parts, wires), "stepper")
        seconds(engine, 1.0)
        assert float(engine.usb_reading(MCU).split(" · ")[2].split()[0]) > .1, engine.usb_reading(MCU)
        seconds(engine, .8)
        assert near(engine.parts[uid].state()["angle"], 45, .01) and not engine.damaged_boards, engine.parts[uid].state()
    engine = bench({"m": ("stepper", {})}, [(8, ("m", "BLUE")), (V, ("m", "RED"))])
    out(engine, 8, 0)
    settle(engine, 1.5)
    assert MCU in engine.damaged_boards


def test_neopixels():
    """Adafruit's library lights a ring behind a resistor, and one strip after the other. Without power they stay dark."""
    counts = sorted(part.COUNT for part in NEOPIXELS)
    assert counts == [1, 4, 6, 8, 10, 12, 12, 16, 16, 20, 24]
    engine = loaded(bench({"r": ("resistor", {"ohms": 330}), "ring": ("neopixel-ring-12", {}), "a": ("neopixel-strip-4", {}), "b": ("neopixel-strip-6", {}), "off": ("neopixel", {})},
                          [(6, ("r", "1")), (("r", "2"), ("ring", "DIN")), (5, ("a", "DIN")), (("a", "DOUT"), ("b", "DIN")), *powered("ring"), *powered("a"), *powered("b")]), "pixels")
    seconds(engine, .11)
    lights = lambda uid: [tuple(engine.parts[uid].colors[at:at + 3]) for at in range(0, len(engine.parts[uid].colors), 3)]
    assert lights("a") + lights("b")[:5] == [(200 - at, 10 * at, 77 if at == 8 else 3) for at in range(9)], lights("a")
    assert lights("b")[5] == (0, 0, 0) and sorted(lights("ring"))[-1] == (100, 255, 7) and lights("ring").count((0, 0, 0)) == 11
    assert engine.parts["ring"].load_amps(5) > .02
    engine.set_live(False)
    assert not any(engine.parts["a"].colors)
    # Another part on the same wire: its bits go through the nets then.
    engine = loaded(bench({"ring": ("neopixel-ring-12", {}), "l": ("led", {}), "r": ("resistor", {})}, [(6, ("ring", "DIN")), (6, ("l", "A")), (("l", "K"), ("r", "1")), (("r", "2"), G), *powered("ring")]), "pixels")
    seconds(engine, .06)
    assert sum(map(bool, engine.parts["ring"].colors)) == 3


def test_distance():
    """The IR sensor's voltage, and what Pololu's library reads from the VL53L1X."""
    engine = bench({"d": ("ir-distance", {"distance": 10.0})}, [*powered("d"), (18, ("d", "VO"))])
    seen = []
    for distance in 10, 20, 40, 80:
        engine.parts["d"].set_prop("distance", float(distance))
        seen.append(round(engine.hub.pin_voltage(18), 2))
    assert seen == sorted(seen, reverse=True) and near(seen[0], 2.33, .03) and near(seen[-1], .41, .05), seen
    engine = bench({"s": ("vl53l1x", {"distance": 123.4})}, [*powered("s"), (18, ("s", "SDA")), (19, ("s", "SCL"))])
    text = bytearray()
    engine.on("serial_tx", lambda byte, **_: text.append(byte))
    loaded(engine, "tof")
    for distance, wanted in (123.4, "1234 range valid"), (380.0, "3800 range valid"), (450.0, "0 signal fail"), (5.5, "55 range valid"):
        engine.set_slider("s", "distance", distance)
        seconds(engine, .4)
        assert text.decode().splitlines()[-2] == wanted, (wanted, text.decode()[-80:])


SD_WIRES = {"SCK": 13, "MOSI": 11, "MISO": 12, "CS": 10, "VCC": V, "GND": G}
TFT_WIRES = {"SCK": 13, "T_CLK": 13, "SD_SCK": 13, "MOSI": 11, "T_DIN": 11, "SD_MOSI": 11, "MISO": 12, "T_DO": 12, "SD_MISO": 12,
             "CS": 10, "DC": 9, "RESET": 8, "T_CS": 7, "SD_CS": 4, "LED": (MCU, "3V3"), "VCC": V, "GND": G}


def spoken(engine, name, until, most):
    """Run a sketch until it has said something, and give all that it said."""
    text = bytearray()
    engine.on("serial_tx", lambda byte, **_: text.append(byte))
    loaded(engine, name)
    for _ in range(round(most / .05)):
        seconds(engine, .05)
        if until in text:
            return text
    raise AssertionError(text.decode())


def test_sd_card():
    """The SD library formats nothing and keeps its files over starts, also bit by bit through the wires. The module says why a card is missing."""
    from sim import card_image
    from sim.card_image import SIZES, STORAGE, CardImage, CardProblem, default_folder, layout
    assert default_folder() == STORAGE and STORAGE.parent.joinpath("module.svg").is_file()
    assert "*" in STORAGE.joinpath(".gitignore").read_text().split(), "Nobody's card belongs in the repository"
    with TemporaryDirectory() as place:
        settings = {"folder": place, "card": "test"}
        for start, by_bits in (1, False), (2, False), (3, True):
            engine = bench({"c": ("sd-card", settings)}, [(end, ("c", pin)) for pin, end in SD_WIRES.items()])
            if by_bits:
                engine._rewire_i2c = lambda: None
            text = spoken(engine, "sd_card", b"done", 8).decode()
            assert f"starts {start} bytes 2048 wrong 0" in text and "DATA.BIN 2048" in text, text
            state = engine.parts["c"].state()
            assert state["card"] and state["reads"] and state["writes"] and not state["full"]
            other = bench({"c": ("sd-card", settings)}, powered("c"))
            other.start()
            assert "Another card module" in other.parts["c"].state()["problem"]
            engine.set_live(False)
            assert not engine.parts["c"].state()["card"], "Stop closes the file"
        # MicroPython's sdcard.py lets go of CS between a write command and its block. A real card goes on waiting for it.
        engine = bench({"c": ("sd-card", settings)}, powered("c"))
        engine.start()
        slot = engine.parts["c"].slot
        slot._idle = False
        for told in bytes((0x58, 0, 0, 0x30, 0, 1)), b"\xfe" + b"\x5a" * 512 + b"\xff\xff":  # CMD24, then the block
            slot.picked(True)
            slot.exchange_all(told)
            slot.picked(False)
        assert slot.image.read(0x3000) == b"\x5a" * 512
        slot.picked(True)
        slot.exchange_all(bytes((0x58, 0, 0, 0x30, 0, 1)) + b"\xfe" + b"\x11" * 100)
        slot.picked(False)
        slot.exchange_all(b"\x11" * 420)
        assert slot.image.read(0x3000) == b"\x5a" * 512, "A block that breaks off is lost"
        engine.set_live(False)
        image = Path(place, "test 4 GB.img")
        assert image.stat().st_size < 8_000_000, "It grows only as it is used"
        gone = bench({"c": ("sd-card", {"folder": str(Path(place, "gone")), "card": "test"})}, powered("c"))
        gone.start()
        assert "is not there" in gone.parts["c"].state()["problem"]

        # The numbers of each size that a computer checks before it opens a card.
        for size in SIZES:
            plan = layout(size)
            assert plan["clusters"] >= 65525 and plan["fat"] * 128 >= plan["clusters"] + 2
            assert plan["data"] + plan["clusters"] * plan["cluster"] <= plan["total"] <= size * 1_000_000_000 // 512
            card = CardImage(Path(place), "sizes", size)
            first = card.read(card_image.FIRST)
            assert first[82:90] == b"FAT32   " and first[510:512] == b"\x55\xaa" and int.from_bytes(card.read(0)[458:462], "little") == plan["inside"]
            card.close()

        # A drive that runs full keeps what it has.
        real, usage = shutil.disk_usage, namedtuple("usage", "total used free")
        card = CardImage(Path(place), "full", 4)
        try:
            shutil.disk_usage = lambda path: usage(1, 1, 1000)
            before = card.length
            assert not card.write(5_000_000, b"x" * 512) and card.full and card.length == before
            assert card.write(5_000_000, bytes(512)), "Zeros need no room"
            try:
                CardImage(Path(place), "new", 4)
            except CardProblem as problem:
                assert "is full" in str(problem)
            else:
                raise AssertionError("A full drive takes no new card")
        finally:
            shutil.disk_usage = real
            card.close()


def test_part_files():
    """A project holds its cards. An unsaved one uses the reserve, and what it made there moves in with the first use."""
    from sim import card_image
    from sim.part_files import PartFiles
    from sim.parts import storage
    usual = card_image.default_folder
    with TemporaryDirectory() as place:
        reserve, project, saved = Path(place, "reserve"), Path(place, "Robot"), []
        reserve.mkdir()
        project.mkdir()
        storage.default_folder = lambda: reserve
        try:
            engine = SimulatorEngine()
            engine.files = PartFiles(lambda: saved[0] if saved else None)
            part = create_part("sd-card", "c", {"card": "notes"})
            engine.add_part(part)
            slot = part.slot

            def card(mark=None):
                slot.insert()
                assert slot.image is not None, slot.problem
                if mark:
                    slot.image.write(9000, mark * 512)
                found = slot.image.path, slot.image.read(9000)[:1]
                slot.eject()
                return found

            image = "notes 4 GB.img"
            assert card(b"a") == (reserve / image, b"a") and part.usual_folder() == reserve
            saved.append(project)
            home = project / ".components" / "sd_card"
            assert part.usual_folder() == home and not home.exists(), "Nothing is made before a card is used"
            assert card() == (home / image, b"a") and not (reserve / image).exists(), "Its own card moved in"

            # A card from before projects held theirs is copied, since another project may use it.
            (home / image).replace(reserve / image)
            engine.files._made.clear()
            assert card(b"b") == (home / image, b"b") and (reserve / image).is_file()
            assert [path.name for path in home.iterdir()] == [image]
            assert card() == (home / image, b"b"), "The project's own card stays"

            # The project was moved, or came from Windows: its own folder, written out, is still its own folder.
            for old in str(Path(place, "Old name", ".components", "sd_card")), r"C:\Users\me\Robot\.components\sd_card":
                part.set_prop("folder", old)
                assert card() == (home / image, b"b"), old
            part.set_prop("folder", str(Path(place, "gone")))
            slot.insert()
            assert "is not there" in slot.problem
        finally:
            storage.default_folder = usual


def test_touch_tft():
    """Adafruit's libraries find the screen, the touch layer and the card on one bus, and a finger is where it presses."""
    with TemporaryDirectory() as place:
        engine = bench({"t": ("tft-touch", {"folder": place, "card": "test"})}, [(end, ("t", pin)) for pin, end in TFT_WIRES.items()])
        text = spoken(engine, "touch_tft", b"ready", 8)
        part = engine.parts["t"]
        assert b"id 9341" in text and b"card 5" in text, text
        assert part.display_on and part.backlight > .5 and part.state()["card"]
        for spot in (100, 200), (12, 15), (228, 305):
            text.clear()
            part.set_touch(spot)
            assert volts(engine, "t", "T_IRQ") < .5
            seconds(engine, .3)
            part.set_touch(None)
            seconds(engine, .3)
            found = [tuple(map(int, line.split()[1:3])) for line in text.decode().splitlines() if line.startswith("touch")]
            # The sketch gives what the chip measures: along the long side first, and from the other edge across.
            assert found and all(abs(x - spot[1]) < 3 and abs(240 - y - spot[0]) < 3 for x, y in found), (spot, text)
        engine.set_live(False)
        part.set_touch((5, 5))
        assert part.touched is None, "Only a circuit that runs feels a finger"


def main() -> int:
    tests = {name.removeprefix("test_"): test for name, test in globals().items() if name.startswith("test_")}
    for name in sys.argv[1:] or tests:
        tests[name]()
        print(f"  ok    {name}")
    print("The parts of the second list passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
