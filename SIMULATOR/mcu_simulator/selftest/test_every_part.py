"""Every kind of part and every board, one after another, against the numbers of its data sheet.

Each check measures the part in a small circuit and compares that with figures that were written down here from the data
sheet, not taken from the part's own code. A kind without a check fails the test, so a new part needs one too.
Run it with kinds or groups to do only those: test_every_part.py led ic-74hc14 regulators
With --table FILE it writes the list of all parts with what was checked and against what.
"""

from __future__ import annotations

import sys
from itertools import product
from math import exp, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

from sim.boards import CHIP_BOARDS
from sim.engine import SimulatorEngine
from sim.esp32 import ESP_BOARDS
from sim.parts import CATALOG, create_part, storage
from sim.pinhub import MCU, board_pin

P, N = ("p", "V+"), ("p", "GND")
BOARDS = {**{key: board.board_name for key, board in CHIP_BOARDS.items()}, **{key: board.label for key, board in ESP_BOARDS.items()}}


class Check(NamedTuple):
    what: str
    against: str
    run: object
    group: str


CHECKS: dict[str, list[Check]] = {}


def every(*kinds, what, against):
    """The function below checks each of these kinds."""
    def keep(function):
        for kind in kinds:
            CHECKS.setdefault(kind, []).append(Check(what, against, function, function.__name__))
        return function
    return keep


# ── a bench ──────────────────────────────────────────────────────────────────
def bench(parts, wires, volts=5.0, boards=None, **supply):
    """A circuit on the supply "p". Its parts are {id: kind or (kind, properties)}."""
    engine = SimulatorEngine(usb_power=bool(boards))
    made = [create_part("dc-supply", "p", {"voltage": volts, **supply})] if volts is not None else []
    made += [create_part(*((kind, uid) if isinstance(kind, str) else (kind[0], uid, kind[1]))) for uid, kind in parts.items()]
    engine.replace_circuit(made, wires, board_keys=boards or {})
    return engine


def wait(engine, seconds=.1, step=.002):
    for _ in range(max(1, round(seconds / step))):
        engine.run_idle(step)
        engine.advance_stress(step)
    return engine


def volts(engine, part, pin, other=None):
    return engine.hub.volts((part, pin)) - (engine.hub.volts(other) if other else 0.0)


def amps(engine, part, path=0) -> float:
    """The current through one path of a part."""
    return sum(branch.means[1] for branch in engine.hub.part_branches.get(part, ()) if branch.index == path)


def gives(engine, uid="p") -> float:
    return engine.parts[uid].amps


def balanced(engine, uid="x") -> None:
    """The Inspector's power of a chip is what all supplies give that feed nothing else."""
    now = engine.measure()
    near(now.part(uid).watts, sum(now.part(part.id).watts for part in engine.parts.values() if part.GIVES), .001, 1e-6)


def alerts(engine, uid) -> str:
    return engine.alerts[uid][0] if uid in engine.alerts else ""


def near(value, wanted, by=.02, least=1e-9):
    assert abs(value - wanted) <= by * abs(wanted) + least, f"{value:.6g} instead of {wanted:.6g}, more than {by:.0%} off"


def within(value, low, high):
    assert low <= value <= high, f"{value:.6g} is not between {low:g} and {high:g}"


def powered(uid, vcc="VCC", ground="GND"):
    return [(P, (uid, vcc)), (N, (uid, ground))]


def lasts(kind, props, wires, volts, seconds=8.0, **supply) -> str:
    """What becomes of a part: "" while all is well, "warns", or "breaks"."""
    engine = wait(bench({"x": (kind, props)}, wires, volts, **supply), seconds, .1)
    return "breaks" if engine.parts["x"].broken else "warns" if alerts(engine, "x") else ""


def rail(kind, low, high, breaks=None, props=None, vcc="VCC", ground="GND", milliamps=None, works=None):
    """The supply that a part needs and stands: it runs from ``low`` to ``high`` volts, and breaks above ``breaks``."""
    works = works or (lambda part: part.powered)
    wires = [(P, ("x", vcc)), (N, ("x", ground))]
    for at, wanted in (low - .15, False), (low + .02, True), (high, True):
        engine = wait(bench({"x": (kind, props or {})}, wires, at), .1)
        assert bool(works(engine.parts["x"])) == wanted, f"{at:g} V: {'runs' if not wanted else 'does not run'}"
        assert not alerts(engine, "x"), f"{at:g} V: {alerts(engine, 'x')}"
    if breaks is not None and breaks > high:
        assert lasts(kind, props, wires, (high + breaks) / 2) == "warns"
    assert lasts(kind, props, wires, (breaks or high) * 1.3) == "breaks"
    assert lasts(kind, props, [(P, ("x", ground)), (N, ("x", vcc))], 5) == "breaks", "it stands a swapped supply"
    if milliamps is not None:
        near(1000 * gives(wait(bench({"x": (kind, props or {})}, wires, min(5.0, high)), .1)), milliamps, .03, 1e-4)


# ── light ────────────────────────────────────────────────────────────────────
@every("led", what="Forward voltage and current of all 11 colors at 5 V with 220 Ω, dark when reversed, warns above 20 mA, breaks above 30 mA and above 5 V reversed",
       against="Usual 5 mm LED data sheets (Kingbright WP7113 series, IR333)")
def light(kind):
    colors = {"infrared": 1.4, "red": 2.0, "orange": 2.1, "yellow": 2.1, "yellow-green": 2.1, "green": 3.0, "blue": 3.0,
              "uv-a": 3.4, "white": 3.0, "pink": 3.0, "purple": 3.0}
    row = [(P, ("r", "1")), (("r", "2"), ("x", "A")), (("x", "K"), N)]
    for color, forward in colors.items():
        engine = wait(bench({"r": ("resistor", {"ohms": 220}), "x": (kind, {"color": color})}, row))
        near(volts(engine, "x", "A"), forward, .04)
        near(amps(engine, "x"), (5 - forward) / 220, .09)
        assert engine.parts["x"].brightness > 0 and not alerts(engine, "x"), color
    back = wait(bench({"r": ("resistor", {"ohms": 220}), "x": kind}, [(P, ("r", "1")), (("r", "2"), ("x", "K")), (("x", "A"), N)], 3))
    assert back.parts["x"].brightness == 0 and amps(back, "x") < 1e-6
    for ohms, wanted in (220, ""), (120, "warns"), (47, "breaks"):
        engine = wait(bench({"r": ("resistor", {"ohms": ohms, "watts": 2.0}), "x": kind}, row), 6, .1)
        found = "breaks" if engine.parts["x"].broken else "warns" if alerts(engine, "x") else ""
        assert found == wanted, f"{ohms} Ω: {found or 'nothing'}"
    assert lasts(kind, {}, [(P, ("x", "K")), (N, ("x", "A"))], 9) == "breaks"


@every("rgbled", what="Current of each color at 5 V with 220 Ω, with a common cathode and a common anode, and 30 mA breaks it",
       against="Usual 5 mm RGB LED data sheet: red 2.0 V, green and blue 3.0 V, 20 mA")
@every("seven-segment", what="Current and light of each of the 8 segments, with a common cathode and a common anode, both COM pins joined",
       against="Kingbright SC56-11 and SA56-11: 2.0 V, 20 mA for each segment")
def lights_on_one_pin(kind):
    forward = {"R": 2.0, "G": 3.0, "B": 3.0} if kind == "rgbled" else dict.fromkeys("A B C D E F G DP".split(), 2.0)
    for common, plus in ("cathode", False), ("anode", True):
        parts = {f"r{pin}": ("resistor", {"ohms": 220}) for pin in forward} | {"x": (kind, {"common": common})}
        for lit in ({*forward}, {next(iter(forward))}):
            wires = [(P if plus else N, ("x", "COM"))]
            for pin in lit:
                wires += [(N if plus else P, (f"r{pin}", "1")), ((f"r{pin}", "2"), ("x", pin))]
            engine = wait(bench(parts, wires))
            for number, pin in enumerate(forward):
                near(amps(engine, "x", number), (5 - forward[pin]) / 220 if pin in lit else 0, .09, 1e-6)
            assert not alerts(engine, "x")
    if kind == "seven-segment":
        engine = wait(bench(parts, [(P, ("x", "COM2")), (N, ("rA", "1")), (("rA", "2"), ("x", "A"))]))
        near(amps(engine, "x", 0), 3 / 220, .05)
    assert lasts(kind, {}, [(P, ("x", next(iter(forward)))), (N, ("x", "COM"))], 5) == "breaks"


@every("light-bulb", what="Power and resistance when hot, about ten times less when cold, brightness, burns out at 1.3 times its voltage",
       against="Tungsten: resistance follows the temperature to the power 1.2, 2700 K hot")
def bulb(kind):
    ends = [(P, ("x", "1")), (N, ("x", "2"))]
    for rated, watts in (6.0, 1.0), (12.0, 5.0), (3.8, 1.0):
        engine = bench({"x": (kind, {"volts": rated, "watts": watts})}, ends, rated)
        within(gives(engine) * rated / watts, 8, 16)  # what a cold filament takes at first
        wait(engine, 1.0)
        near(gives(engine), watts / rated, .03)
        assert engine.parts["x"].light > .9 and not alerts(engine, "x")
    wait(dim := bench({"x": kind}, ends, 3), 1.0)
    assert dim.parts["x"].light < .3 and gives(dim) > .5 / 6
    assert lasts(kind, {}, ends, 9) == "breaks"


# ── resistors and what measures with one ─────────────────────────────────────
@every("resistor", what="Current by Ohm's law from 0.1 Ω to 100 MΩ, values outside that stop at the end, burns above its watts",
       against="Ohm's law, and the watts that each size is sold by")
def resistor(kind):
    ends = [(P, ("x", "1")), (N, ("x", "2"))]
    for ohms in .1, 1, 220, 4700, 1e6, 1e8:
        engine = wait(bench({"x": (kind, {"ohms": ohms, "watts": 50.0})}, ends, min(5, 2 * ohms)))
        near(amps(engine, "x"), min(5, 2 * ohms) / ohms, .001)
    for asked, given in (.01, .1), (1e9, 1e8), (0, 220), ("much", 220), (-5, 220), ("4k7", 4700):
        near(create_part(kind, "x", {"ohms": asked}).resistance, given, 0)
    for watts, load, wanted in (.25, .24, "warns"), (.25, .15, ""), (.25, .5, "breaks"), (2.0, 1.5, ""), (2.0, 3.0, "breaks"):
        assert lasts(kind, {"ohms": 100, "watts": watts}, ends, sqrt(100 * load), 9) == wanted, (watts, load)


@every("pot", what="Voltage at the wiper over the whole turn, alone and with a load of 10 kΩ, 10 kΩ from end to end",
       against="A linear 10 kΩ track (B10K)")
def potentiometer(kind):
    wires = [(P, ("x", "VCC")), (N, ("x", "GND"))]
    for percent in 0, 25, 50, 75, 100:
        engine = wait(bench({"x": (kind, {"percent": percent}), "m": "multimeter"}, wires + [(("x", "W"), ("m", "V")), (("m", "COM"), N)]))
        near(volts(engine, "x", "W"), .05 * percent, .005, .003)
        loaded = wait(bench({"x": (kind, {"percent": percent}), "r": ("resistor", {"ohms": 10_000})}, wires + [(("x", "W"), ("r", "1")), (("r", "2"), N)]))
        share = percent / 100
        below = share * 1e4 * 1e4 / (share * 1e4 + 1e4)
        near(volts(loaded, "x", "W"), 5 * below / (below + (1 - share) * 1e4) if share else 0, .01, .01)
    near(gives(wait(bench({"x": kind}, wires))), 5 / 10_000, .01)


@every("ldr", what="Voltage at S rises with the light, within the supply, and its current", against="A GL5528 above a resistor of 10 kΩ, as on the usual module")
def light_module(kind):
    seen = []
    for lux in 0, 25, 50, 75, 100:
        engine = wait(bench({"x": (kind, {"lux": lux})}, powered("x")))
        seen.append(volts(engine, "x", "S"))
        near(gives(engine), seen[-1] / 10_000, .03, 1e-6)
    assert seen == sorted(seen) and seen[0] < .5 and seen[-1] > 4.8, seen
    rail(kind, 3.0, 5.5)


@every("photoresistor", what="Resistance in the dark, in a room and in the sun", against="GL5528: 1 MΩ dark, 10 to 20 kΩ at 10 lux, gamma 0.7")
@every("flex", what="Resistance flat and bent by 90°", against="Spectra Symbol flex sensor: 25 kΩ flat, 45 to 125 kΩ bent, 0.5 W")
@every("force", what="Resistance from no force to 20 N", against="Interlink FSR 402: above 10 MΩ without force, starts at 0.2 N, about 10 kΩ at 1 N and 1 kΩ at 10 N")
def resistive_sensor(kind):
    name, table = {"photoresistor": ("lux", ((0, .9e6, 1.1e6), (50, 10e3, 20e3), (100, 100, 500))),
                   "flex": ("bend", ((0, 24e3, 26e3), (45, 45e3, 80e3), (90, 45e3, 125e3))),
                   "force": ("force", ((0, 9.9e6, 1e9), (.1, 9.9e6, 1e9), (.3, 15e3, 60e3), (1, 5e3, 15e3), (10, .7e3, 1.6e3), (20, .3e3, 1e3)))}[kind]
    for value, low, high in table:
        engine = wait(bench({"x": (kind, {name: value})}, [(P, ("x", "1")), (N, ("x", "2"))], 1))
        within(1 / amps(engine, "x"), low, high)
    assert lasts(kind, {name: table[-1][0]}, [(P, ("x", "1")), (N, ("x", "2"))], 120 if kind == "flex" else 20) == "breaks"


# ── contacts ─────────────────────────────────────────────────────────────────
def joined(engine, one, other) -> bool:
    nets = engine.hub.term_net
    return nets["x", one] == nets["x", other]


@every("breadboard", "breadboard-tiny", "breadboard-small", "breadboard-full-connected", "breadboard-full-split",
       what="Number of holes, that every column joins 5 and stops at the middle, and the rails",
       against="Boards of 170, 400 and 830 points, the split one with rails cut in the middle")
def breadboard(kind):
    columns, points, cut = {"breadboard": (15, 210, 0), "breadboard-tiny": (17, 170, 0), "breadboard-small": (30, 400, 0),
                            "breadboard-full-connected": (63, 830, 0), "breadboard-full-split": (63, 830, 25)}[kind]
    engine = bench({"x": kind}, [])
    nets = engine.hub.term_net
    holes = list(engine.parts["x"].terminals())
    assert len(holes) == points, len(holes)
    for column in range(1, columns + 1):
        upper, lower = ({nets["x", f"{row}{column}"] for row in rows} for rows in ("ABCDE", "FGHIJ"))
        assert len(upper) == len(lower) == 1 and upper != lower
    assert len({nets["x", hole] for hole in holes if hole[0] in "AF"}) == 2 * columns
    rails = {side: [nets["x", hole] for hole in holes if hole.startswith(side)] for side in ("T+", "T-", "B+", "B-")}
    if kind != "breadboard-tiny":
        assert all(len(set(rail)) == (2 if cut else 1) for rail in rails.values())
        assert not cut or all(len(set(rail[:cut])) == 1 for rail in rails.values())


@every("button", what="Legs 1 and 2 stay joined in pairs, both pairs join only while pressed, 50 mA", against="6 mm tactile switch (Omron B3F): 50 mA, 24 V")
@every("slide-switch", what="The middle pin goes to the side of the slider, never to both, 0.5 A", against="SS12D00: 0.5 A at 50 V")
@every("tilt", what="Closed upright, open from 45°, warns above 15 mA", against="SW-520D: 15 mA")
@every("dip-dpst", "dip-spst-4", "dip-spst-6", what="Every lever moves its own contacts and no other, warns above its rating", against="DIP switch 25 to 100 mA while it carries current")
def switch(kind):
    engine = bench({"x": kind}, [])
    part, terminals = engine.parts["x"], [*create_part(kind, "x").terminals()]
    pairs = lambda: {(a, b) for at, a in enumerate(terminals) for b in terminals[at + 1:] if joined(engine, a, b)}
    if kind == "button":
        engine = bench({"x": kind}, [(P, ("x", "P")), (N, ("x", "C2"))], 0)
        part = engine.parts["x"]
        assert pairs() == {("P", "P2"), ("C", "C2")}
        part.press(True)
        assert len(pairs()) == 6
        part.press(False)
        assert len(pairs()) == 2
        ends, close = ("P", "C"), {"pressed": True}
        most = .05
    elif kind == "slide-switch":
        assert pairs() == {("1", "C")}
        part.set_prop("position", "right")
        assert pairs() == {("C", "2")}
        ends, close, most = ("1", "C"), {}, .5
    elif kind == "tilt":
        assert pairs() == {("1", "2")}
        part.set_prop("tilt", 60)
        assert not pairs()
        ends, close, most = ("1", "2"), {}, .015
    else:
        assert not pairs()
        levers = {"dip-dpst": 1, "dip-spst-4": 4, "dip-spst-6": 6}[kind]
        for lever in range(1, levers + 1):
            part.set_prop(f"s{lever}", True)
            wanted = {("A1", "B1"), ("A2", "B2")} if kind == "dip-dpst" else {(f"A{lever}", f"B{lever}")}
            assert {tuple(sorted(pair)) for pair in pairs()} == wanted, (lever, pairs())
            part.set_prop(f"s{lever}", False)
        within(part.RATED_AMPS, .025, .1)
        ends, close, most = ("A1", "B1"), {"s1": True}, part.RATED_AMPS
    for share, wanted in (.8, False), (1.5, True):
        row = {"r": ("resistor", {"ohms": 5 / (most * share), "watts": 50.0}), "x": (kind, close)}
        engine = wait(bench(row, [(P, ("r", "1")), (("r", "2"), ("x", ends[0])), (("x", ends[1]), N)]), .3)
        near(gives(engine), most * share, .02)
        if kind != "button":
            assert bool(alerts(engine, "x")) == wanted, f"{1000 * most * share:g} mA: {alerts(engine, 'x')!r}"


@every("header-8", what="Eight pins that join nothing", against="A plain pin header")
def header(kind):
    engine = bench({"x": kind}, [])
    assert len({engine.hub.term_net["x", str(pin)] for pin in range(1, 9)}) == 8


@every("keypad-4x3", "keypad-4x4", "button-matrix", what="Every key joins its own row and column and no others, two keys at once, warns above its rating",
       against="Membrane keypad 3x4 and 4x4: 30 mA. 6 mm buttons: 50 mA")
def keypad(kind):
    layout = {"keypad-4x3": ("123", "456", "789", "*0#"), "keypad-4x4": ("123A", "456B", "789C", "*0#D"),
              "button-matrix": tuple(tuple(f"S{4 * row + column}" for column in range(1, 5)) for row in range(4))}[kind]
    engine = bench({"x": kind}, [])
    part, pins = engine.parts["x"], [*create_part(kind, "x").terminals()]
    pairs = lambda: {frozenset((a, b)) for at, a in enumerate(pins) for b in pins[at + 1:] if joined(engine, a, b)}
    engine.set_live(True)
    for row, keys in enumerate(layout, 1):
        for column, key in enumerate(keys, 1):
            part.set_key(key)
            assert pairs() == {frozenset((f"R{row}", f"C{column}"))}, key
    part.set_key("")
    assert not pairs()
    part.press(True, layout[0][0])
    part.press(True, layout[1][1])
    assert pairs() == {frozenset(("R1", "C1")), frozenset(("R2", "C2"))}


# ── diodes ───────────────────────────────────────────────────────────────────
def forward(kind, amperes, props=None, ends=("A", "K")):
    """The volts across a part that carries this current."""
    engine = wait(bench({"r": ("resistor", {"ohms": 1.0 if amperes > .5 else 10.0 if amperes > .01 else 1000.0, "watts": 50.0}), "x": (kind, props or {})},
                        [(P, ("r", "1")), (("r", "2"), ("x", ends[0])), (("x", ends[1]), N)], 60, current_limit=20))
    ohms = engine.parts["r"].resistance
    low, high = 0.0, 60.0
    for _ in range(40):
        middle = (low + high) / 2
        engine.parts["p"].set_prop("voltage", middle)
        engine.refresh_power()
        flow = (volts(engine, "r", "1") - volts(engine, "r", "2")) / ohms
        low, high = (middle, high) if flow < amperes else (low, middle)
    return volts(engine, "x", ends[0])


@every("diode", what="Forward voltage at 10 mA, 0.1 A and 1 A, blocks 1000 V, burns above 1 A", against="1N4007 (Vishay): 0.93 V typical and at most 1.1 V at 1 A")
@every("diode-signal", what="Forward voltage at 1, 10 and 100 mA, blocks 100 V, burns above 0.2 A", against="1N4148 (Vishay): at most 1 V at 10 mA, 0.72 V typical")
@every("diode-schottky", what="Forward voltage at 0.1 and 1 A, blocks 40 V, burns above 1 A", against="1N5819 (ST): at most 0.55 to 0.6 V at 1 A")
def diode(kind):
    table, back = {"diode": (((.01, .55, .75), (.1, .7, .85), (1.0, .85, 1.1)), None),
                   "diode-signal": (((.001, .55, .68), (.01, .65, .8), (.1, .8, 1.1)), None),
                   "diode-schottky": (((.1, .2, .4), (1.0, .35, .6)), 45)}[kind]
    for amperes, low, high in table:
        within(forward(kind, amperes), low, high)
    most = {"diode": 1.0, "diode-signal": .2, "diode-schottky": 1.0}[kind]
    ends = [(P, ("r", "1")), (("r", "2"), ("x", "A")), (("x", "K"), N)]
    for share, wanted in (.7, ""), (2.0, "breaks"):
        engine = wait(bench({"r": ("resistor", {"ohms": 20 / (most * share), "watts": 50.0}), "x": kind}, ends, 20.8), 5, .1)
        assert ("breaks" if engine.parts["x"].broken else alerts(engine, "x")) == wanted, share
    reverse = wait(bench({"x": kind}, [(P, ("x", "K")), (N, ("x", "A"))], 30))
    assert abs(gives(reverse)) < 1e-4 and not alerts(reverse, "x")
    if back:
        assert lasts(kind, {}, [(P, ("x", "K")), (N, ("x", "A"))], back) == "breaks"


@every("diode-zener", what="Holds its voltage at a quarter of a watt, from 3.3 to 24 V, drops 0.7 V forward, burns above 1 W",
       against="1N4728A to 1N4749A: ±5 % at the test current, 1 W")
@every("diode-tvs", what="Clamps in both directions, blocks below its voltage", against="A bidirectional TVS such as SMAJ and P6KE: its voltage at 10 mA")
def clamp(kind):
    for hold in (3.3, 5.1, 12, 24) if kind == "diode-zener" else (6.8, 24):
        near(forward(kind, .25 / hold if kind == "diode-zener" else .01, {"voltage": hold}, ("K", "A")), hold, .03)
        blocked = wait(bench({"x": (kind, {"voltage": hold})}, [(P, ("x", "K")), (N, ("x", "A"))], .8 * hold))
        assert gives(blocked) < (.03 if hold < 5 else 1e-3), gives(blocked)
    if kind == "diode-zener":
        within(forward(kind, .1), .6, 1.2)
        # The usual circuit: 5.1 V out of 9 V through 100 Ω, with and without a load of 1 kΩ.
        for load in 1e8, 1000:
            engine = wait(bench({"r": ("resistor", {"ohms": 100, "watts": 1.0}), "l": ("resistor", {"ohms": load}), "x": kind},
                                [(P, ("r", "1")), (("r", "2"), ("x", "K")), (("x", "A"), N), (("l", "1"), ("x", "K")), (("l", "2"), N)], 9))
            near(volts(engine, "x", "K"), 5.1, .03)
        engine = wait(bench({"r": ("resistor", {"ohms": 10, "watts": 10.0}), "x": kind}, [(P, ("r", "1")), (("r", "2"), ("x", "K")), (("x", "A"), N)], 9), 6, .1)
        assert engine.parts["x"].broken
    else:
        near(forward(kind, .01, {"voltage": 6.8}, ("A", "K")), 6.8, .03)


# ── stores ───────────────────────────────────────────────────────────────────
@every("capacitor-ceramic", "capacitor-film", "capacitor-electrolytic", "capacitor-tantalum", "capacitor-super",
       what="63 % after R·C and 86 % after twice that, keeps its charge, voltage rating, and polarity where it has one",
       against="V·(1 − e^(−t/RC)), and the usual ratings of each type")
def capacitor(kind):
    first, second = ("1", "2") if kind in ("capacitor-ceramic", "capacitor-film") else ("+", "-")
    probe = create_part(kind, "x")
    farads = float(probe.props["capacitance"]) * {"capacitor-ceramic": 1e-9, "capacitor-film": 1e-9, "capacitor-super": 1.0}.get(kind, 1e-6)
    inner = {"capacitor-super": 30.0, "capacitor-tantalum": 1.0, "capacitor-electrolytic": .2}.get(kind, .05)
    ohms = max(.05 / farads, 0) if farads < .01 else 1.0
    ohms = min(ohms, 1e7)
    tau = (ohms + inner) * farads
    engine = bench({"r": ("resistor", {"ohms": ohms, "watts": 50.0}), "x": kind}, [(P, ("r", "1")), (("r", "2"), ("x", first)), (("x", second), N)])
    engine.set_live(False)
    engine.set_live(True)
    began = engine.hub._now()
    for _ in 1, 2:
        wait(engine, tau, tau / 50)
        at = volts(engine, "x", first)
        near(at - (5 - at) / ohms * inner, 5 * (1 - exp(-(engine.hub._now() - began) / engine.freq / tau)), .01)
    rating = float(probe.props["rating"])
    assert lasts(kind, {}, [(P, ("x", first)), (N, ("x", second))], .9 * rating if rating < 60 else 50) == ""
    if rating < 45:
        assert lasts(kind, {}, [(P, ("x", first)), (N, ("x", second))], 1.4 * rating, 60 if kind == "capacitor-super" else 8) == "breaks"
    assert lasts(kind, {}, [(P, ("x", second)), (N, ("x", first))], 5, 60 if kind == "capacitor-super" else 8) == ("breaks" if first == "+" else "")


@every("inductor", what="63 % of its current after L/R, the resistance of its wire, warns above its rated current",
       against="I·(1 − e^(−tR/L)), and the wire resistance of usual 100 µH to 100 mH types")
def inductor(kind):
    for unit, value, rated, low, high in ("uH", 100, 1.0, .1, .5), ("mH", 10, .5, 1, 8), ("mH", 100, .1, 20, 100):
        engine = bench({"r": ("resistor", {"ohms": 10, "watts": 50.0}), "x": (kind, {"inductance": value, "unit": unit, "rating": rated})},
                       [(P, ("r", "1")), (("r", "2"), ("x", "1")), (("x", "2"), N)])
        engine.set_live(False)
        engine.set_live(True)
        wire = engine.parts["x"].OHMS
        within(wire, low, high)
        tau = value * {"uH": 1e-6, "mH": 1e-3}[unit] / (10 + wire)
        began = engine.hub._now()
        wait(engine, tau, tau / 50)
        near(volts(engine, "x", "1") * -.1 + .5, 5 / (10 + wire) * (1 - exp(-(engine.hub._now() - began) / engine.freq / tau)), .01)
    near(gives(wait(engine, .05)), 5 / (10 + wire), .01)
    assert lasts(kind, {}, [(P, ("x", "1")), (N, ("x", "2"))], .7, current_limit=1.3) == "warns"


@every("transformer", what="230 V to 23 V without a load, about 10 % less at full load, power on both sides, burns on direct current",
       against="An iron core of 24 VA: turns ratio, 10 % regulation, its own magnetizing current")
def transformer(kind):
    def on(load, supply="ac-supply", props=None):
        engine = SimulatorEngine(usb_power=False)
        engine.replace_circuit([create_part(supply, "s", props or {"voltage": 115, "frequency": 50, "current_limit": 5}),
                                create_part(kind, "x", {"primary": 115, "secondary": 12, "power": 24}), create_part("resistor", "r", {"ohms": load, "watts": 50.0})],
                               [(("s", "V~" if supply == "ac-supply" else "V+"), ("x", "P1")), (("s", "GND"), ("x", "P2")),
                                (("x", "S1"), ("r", "1")), (("x", "S2"), ("r", "2"))], board_keys={})
        return wait(engine, .5)

    idle, full = on(1e6), on(6.0)
    maximum = float(create_part("ac-supply", "s").prop_defs()["voltage"].maximum)
    assert maximum >= 115
    open_volts, loaded = idle.parts["x"].readings()["S1"][0], full.parts["x"].readings()["S1"]
    near(open_volts, 12 * 115 / 115, .12)
    within(loaded[0] / open_volts, .85, .97)
    near(loaded[0] / loaded[1], 6.0, .02)
    primary = full.parts["x"].readings()["primary"]
    within(loaded[0] * loaded[1] / (primary[0] * primary[1]), .75, .97)
    assert not alerts(full, "x")


# ── supplies and instruments ─────────────────────────────────────────────────
@every("dc-supply", what="Its voltage from 0 to 60 V, and that it holds back at its limits of current and watts", against="A bench supply with constant voltage and constant current")
def bench_supply(kind):
    for setting in 0, 3.3, 5, 12, 60:
        engine = wait(bench({"r": ("resistor", {"ohms": 1000, "watts": 50.0})}, [(P, ("r", "1")), (("r", "2"), N)], setting))
        near(volts(engine, "r", "1"), setting, .001)
        near(gives(engine), setting / 1000, .001)
    engine = wait(bench({"r": ("resistor", {"ohms": 10, "watts": 50.0})}, [(P, ("r", "1")), (("r", "2"), N)], 10, current_limit=.5))
    near(gives(engine), .5, .001)
    near(volts(engine, "r", "1"), 5, .001)
    engine = wait(bench({"r": ("resistor", {"ohms": 10, "watts": 50.0})}, [(P, ("r", "1")), (("r", "2"), N)], 20, power_limit=10))
    near(gives(engine) ** 2 * 10, 10, .01)


@every("ac-supply", what="Effective voltage, frequency and current with a resistor", against="A sine: its effective value is the peak through √2")
def ac_supply(kind):
    for setting, hertz in (12, 50), (12, 60), (24, 50):
        engine = SimulatorEngine(usb_power=False)
        engine.replace_circuit([create_part(kind, "s", {"voltage": setting, "frequency": hertz}), create_part("resistor", "r", {"ohms": 100, "watts": 50.0}),
                                create_part("multimeter", "m")],
                               [(("s", "V~"), ("r", "1")), (("r", "2"), ("s", "GND")), (("m", "V"), ("r", "1")), (("m", "COM"), ("r", "2"))], board_keys={})
        wait(engine, .3)
        near(engine.parts["s"].state()["volts"], setting, .01)
        near(engine.parts["s"].state()["amps"], setting / 100, .01)
        near(max(engine.parts["s"].levels), setting * sqrt(2), .01)
        engine.measure()
        assert engine.parts["m"].display() == (f"{setting:.1f}", "V AC"), engine.parts["m"].display()


@every("battery-9v", what="The volts of all seven types when they are full, sags by its inner resistance, hot when shorted", against="Energizer 522: 1.7 Ω inside, NH22: 8.4 V and 1 Ω")
@every("battery-aa", what="1.5 V for each of 1 to 4 cells in series and 1.5 V in parallel, 0.15 Ω each, the switch of its case", against="Energizer E91: 0.15 to 0.3 Ω inside, L91: 0.12 to 0.3 Ω, Eveready 1215: 0.5 Ω")
@every("battery-aaa", what="The same case for smaller cells, 0.25 Ω each", against="Energizer E92: 0.15 to 0.3 Ω inside")
@every("battery-cr2032", what="The volts of all seven types when they are full, sags by its inner resistance", against="Energizer CR2032: 10 to 20 Ω inside, A76 (LR44): 5 to 15 Ω, 357 (SR44): 3 to 10 Ω, PowerStream LIR2032: 4.2 V and less than 0.6 Ω")
@every("usb-cable", what="5 V, and its data wires are not on the supply", against="USB 2.0: 4.75 to 5.25 V, 0.5 A")
def battery(kind):
    cases = {"battery-9v": (({}, 9.0, 1.7),), "battery-cr2032": (({}, 3.0, 15.0),), "usb-cable": (({}, 5.0, .25),),
             **{size: tuple(case for cells in range(1, 5) for case in (({"cells": cells, "joined": "parallel"}, 1.5, inside / cells),
                                                                       ({"cells": cells}, 1.5 * cells, inside * cells)))
                for size, inside in (("battery-aa", .15), ("battery-aaa", .25))}}[kind]
    for chemistry, each, inside in {"battery-aa": (("zinc-carbon", 1.5, .5), ("NiMH", 1.2, .03), ("lithium", 1.5, .2)),
                                    "battery-aaa": (("zinc-carbon", 1.5, .8), ("NiMH", 1.2, .05), ("lithium", 1.5, .25))}.get(kind, ()):
        cases += ({"cells": 2, "chemistry": chemistry}, 2 * each, 2 * inside),
    cases += tuple(({"chemistry": name}, own, inside) for name, own, inside in {
        "battery-9v": (("zinc-carbon", 9.0, 8.0), ("lithium", 9.0, 4.0), ("NiMH", 8.4, 1.0), ("NiCd", 8.4, 1.0), ("Li-ion", 8.4, .4), ("LiFePO4", 10.08, .5)),
        "battery-cr2032": (("CR2016", 3.0, 20.0), ("CR2025", 3.0, 17.0), ("CR2450", 3.0, 10.0), ("LIR2032", 4.2, .6), ("LR44", 1.5, 8.0), ("SR44", 1.55, 6.0))}.get(kind, ()))
    for props, own, inside in cases:
        load = own / .02
        engine = wait(bench({"x": (kind, props), "r": ("resistor", {"ohms": load, "watts": 1.0})}, [(("x", "V+"), ("r", "1")), (("r", "2"), ("x", "GND"))], None))
        near(amps(engine, "r"), own / (load + inside), .005)
        near(volts(engine, "x", "V+"), own * load / (load + inside), .005)
        assert not alerts(engine, "x")
    short = wait(bench({"x": (kind, props)}, [(("x", "V+"), ("x", "GND"))], None), .3)
    assert alerts(short, "x") or short.alerts, "nothing says that it is shorted"
    if kind in ("battery-aa", "battery-aaa"):
        off = wait(bench({"x": (kind, {"enabled": False}), "r": "resistor"}, [(("x", "V+"), ("r", "1")), (("r", "2"), ("x", "GND"))], None))
        near(amps(off, "r"), 0)
    if kind == "usb-cable":
        nets = engine.hub.term_net
        assert len({nets["x", pin] for pin in ("V+", "D-", "D+", "GND")}) == 4


@every("function-generator", what="Mean and effective voltage of all three waves, 50 Ω inside, its frequency on the oscilloscope", against="Square, sine and triangle: peak, peak/√2, peak/√3")
@every("oscilloscope", what="Peak to peak volts and frequency of a square, a sine and a triangle", against="The settings of the generator at its input")
@every("multimeter", what="Effective volts, mean volts, current in line and watts on direct and alternating current, 10 MΩ inside, fuse at 10 A",
       against="A true RMS meter with a 10 A input")
def instruments(kind):
    if kind == "multimeter":
        row = [(P, ("x", "A")), (("x", "COM"), ("r", "1")), (("r", "2"), N)]
        for mode, wires, wanted in (("V", [(P, ("x", "V")), (("x", "COM"), N), (P, ("r", "1")), (("r", "2"), N)], ("5.00", "V DC")), ("A", row, ("5.00", "mA DC")),
                                    ("W", [*row, (("x", "V"), N)], ("25.0", "mW"))):
            engine = wait(bench({"x": (kind, {"mode": mode}), "r": ("resistor", {"ohms": 1000})}, wires), .3)
            engine.measure()
            assert engine.parts["x"].display() == wanted, (mode, engine.parts["x"].display())
        engine = wait(bench({"x": kind, "r": ("resistor", {"ohms": 10e6})}, [(P, ("r", "1")), (("r", "2"), ("x", "V")), (("x", "COM"), N)]), .3)
        engine.measure()
        assert engine.parts["x"].display() == ("2.50", "V DC"), "its own 10 MΩ load a source of 10 MΩ"
        engine = wait(bench({"x": (kind, {"mode": "A"})}, [(P, ("x", "A")), (("x", "COM"), N)], 5, current_limit=15), 6, .1)
        assert engine.parts["x"].broken
        return
    for wave, share in ("square", 1), ("sine", 1 / sqrt(2)), ("triangle", 1 / sqrt(3)):
        engine = SimulatorEngine(usb_power=False)
        engine.replace_circuit([create_part("function-generator", "s", {"waveform": wave, "frequency": 100, "amplitude": 4, "offset": 1}),
                                create_part("resistor", "r", {"ohms": 50}), create_part("oscilloscope", "o", {"time": "5 ms"})],
                               [(("s", "V~"), ("r", "1")), (("r", "2"), ("s", "GND")), (("o", "CH1"), ("r", "1")), (("o", "GND"), ("s", "GND"))], board_keys={})
        wait(engine, .3, .001)
        near(engine.parts["s"].state()["volts"], sqrt(1 + (2 * share) ** 2) / 2, .02)  # half of it stays in its own 50 Ω
        line, text = engine.parts["o"].picture()["CH1"]
        near(max(line) - min(line), 2, .05)
        assert "100 Hz" in text, text


# ── logic chips ──────────────────────────────────────────────────────────────
G4, G3, G2 = ({3: (1, 2), 6: (4, 5), 8: (9, 10), 11: (12, 13)}, {12: (1, 2, 13), 6: (3, 4, 5), 8: (9, 10, 11)}, {6: (1, 2, 4, 5), 8: (9, 10, 12, 13)})
SIX = {2: (1,), 4: (3,), 6: (5,), 8: (9,), 10: (11,), 12: (13,)}
AND, OR, ODD = all, any, lambda bits: sum(bits) % 2 == 1
NOT = lambda gate: lambda bits: not gate(bits)
GATES = {  # as the data sheets number them: {output: inputs}, and what the gate does
    "ic-74hc08": (G4, AND), "ic-74hc11": (G3, AND), "ic-74hc21": (G2, AND), "ic-74hc00": (G4, NOT(AND)), "ic-74hc10": (G3, NOT(AND)),
    "ic-74hc20": (G2, NOT(AND)), "ic-74hc30": ({8: (1, 2, 3, 4, 5, 6, 11, 12)}, NOT(AND)), "ic-74hc132": (G4, NOT(AND)),
    "ic-74hc02": ({1: (2, 3), 4: (5, 6), 10: (8, 9), 13: (11, 12)}, NOT(OR)), "ic-74hc27": (G3, NOT(OR)),
    "ic-74hc4002": ({1: (2, 3, 4, 5), 13: (9, 10, 11, 12)}, NOT(OR)), "ic-74hc04": (SIX, NOT(OR)), "ic-74hc14": (SIX, NOT(OR)),
    "ic-74hc32": (G4, OR), "ic-74hc4075": ({9: (1, 2, 8), 6: (3, 4, 5), 10: (11, 12, 13)}, OR), "ic-74hc86": (G4, ODD),
    "ic-74hc7266": ({3: (1, 2), 4: (5, 6), 10: (8, 9), 11: (12, 13)}, NOT(ODD)),
    "ic-74hc4050": ({2: (3,), 4: (5,), 6: (7,), 10: (9,), 12: (11,), 15: (14,)}, OR)}
FAMILY = {"ic-74ahct125": "AHCT", "ic-74lvc245": "LVC", "ic-74hct245": "HCT", "ic-cd4511": "4000", "ic-txs0108e": "TXS"}
RANGE = {"HC": (2.0, 6.0, 7.0), "HCT": (4.5, 5.5, 7.0), "AHCT": (4.5, 5.5, 7.0), "LVC": (1.65, 3.6, 6.5), "4000": (3.0, 18.0, 20.0)}
SMITTEN = "ic-74hc14", "ic-74hc132"


class Chip:
    """A chip whose inputs a board's pins drive, so that a test can set them one by one."""

    def __init__(self, kind, inputs, volts=5.0, ties=()):
        self.pins = {pin: number for number, pin in enumerate(inputs)}
        plus, self.engine = (MCU, "5V"), SimulatorEngine()
        wires = [(plus, ("u", "VCC")), ((MCU, "GND"), ("u", "GND")), *(((MCU, number), ("u", str(pin))) for pin, number in self.pins.items())]
        wires += [((MCU, "5V" if level else "GND"), ("u", str(pin))) for pin, level in ties]
        self.engine.replace_circuit([create_part(kind, "u")], wires, board_keys={MCU: "uno"})
        for number in self.pins.values():
            self.engine.hub.mcu_update(number, mode="out", level=0)

    def put(self, *levels, **named):
        for pin, level in (*zip(self.pins, levels), *((int(name[1:]), level) for name, level in named.items())):
            self.engine.hub.mcu_update(self.pins[pin], mode="out", level=int(level))
        return self

    def pulse(self, pin, times=1, idle=0):
        for _ in range(times):
            self.put(**{f"p{pin}": 1 - idle}).put(**{f"p{pin}": idle})
        return self

    def get(self, *pins) -> str:
        seen = []
        for pin in pins:
            at = self.engine.hub.volts(("u", str(pin)))
            seen.append("1" if at > 3.5 else "0" if at < 1 else "?")
        return "".join(seen)


@every(*GATES, what="Truth table of every gate at its pins, thresholds, supply range, limits of its supply, inputs and outputs",
       against="Nexperia and TI data sheets of the 74HC family at 2 to 6 V: thresholds near half the supply, 7 V and 25 mA at most")
def gates(kind):
    channels, wanted = GATES[kind]
    chip = Chip(kind, sorted(pin for inputs in channels.values() for pin in inputs))
    width = len(next(iter(channels.values())))
    for levels in product((0, 1), repeat=width):
        chip.put(**{f"p{pin}": level for inputs in channels.values() for pin, level in zip(inputs, levels)})
        assert chip.get(*channels) == str(int(wanted(levels))) * len(channels), (levels, chip.get(*channels))
    for output, inputs in channels.items():  # and each gate alone
        for other in channels.values():
            chip.put(**{f"p{pin}": 0 for pin in other})
        chip.put(**{f"p{pin}": 1 for pin in inputs})
        for at in channels:
            assert chip.get(at) == str(int(wanted([at == output] * width))), (output, at)


@every(*(kind for kind in CATALOG if kind.startswith("ic-74") or kind == "ic-cd4511"),
       what="Input thresholds going up and down, supply range, damage above its absolute maximum and when reversed, warning for signals above the supply and for overloaded outputs",
       against="Data sheets: HC 2.1/2.4 V at 4.5 V, with a Schmitt trigger 1.4/2.38 V, HCT and AHCT 0.8 to 2.0 V, LVC and CD4000 near half the supply")
def logic_limits(kind):
    family = FAMILY.get(kind, "HC")
    low, high, breaks = RANGE[family]
    first, output, ties = {
        "ic-74hc125": (2, 3, {1: 0}), "ic-74ahct125": (2, 3, {1: 0}), "ic-74lvc245": (2, 18, {1: 1, 19: 0}), "ic-74hct245": (2, 18, {1: 1, 19: 0}),
        "ic-74hc165": (11, None, {}), "ic-74hc595": (14, None, {}), "ic-74hc73": (2, None, {}), "ic-74hc74": (1, None, {}), "ic-74hc75": (2, 16, {13: 1}),
        "ic-74hc93": (2, None, {}), "ic-74hc283": (7, 4, {pin: 0 for pin in (5, 6, 3, 2, 14, 15, 12, 11)}), "ic-74hc4017": (15, None, {}),
        "ic-cd4511": (7, 13, {1: 0, 2: 0, 6: 0, 3: 1, 4: 1, 5: 0})}.get(kind) or (
        next(iter(GATES[kind][0].values()))[0], next(iter(GATES[kind][0])), {pin: int(GATES[kind][1] in (AND, GATES["ic-74hc00"][1]) or kind in ("ic-74hc132", "ic-74hc10", "ic-74hc20", "ic-74hc30"))
                                                                          for pin in next(iter(GATES[kind][0].values()))[1:]})
    tied = [(P if level else N, ("x", str(pin))) for pin, level in ties.items()]
    engine = bench({"x": kind, "s": ("dc-supply", {"voltage": 0})}, [*powered("x"), *tied, (("s", "GND"), N), (("s", "V+"), ("x", str(first)))], 4.5 if family != "LVC" else 3.3)
    supply, reads = 4.5 if family != "LVC" else 3.3, engine.parts["x"]
    if output is not None:
        def trips(rising):
            before = None
            for step in range(int(supply * 100) + 1):
                at = step / 100 if rising else supply - step / 100
                engine.parts["s"].set_prop("voltage", at)
                engine.refresh_power()
                now = engine.hub.volts(("x", str(output))) > supply / 2
                if before is not None and now != before:
                    return at
                before = now
            raise AssertionError("its input never switches")
        engine.run_idle(.001)
        up, down = trips(True), trips(False)
        typical = (2.38, 1.40) if kind in SMITTEN else (1.6, 1.2) if family in ("HCT", "AHCT") else (.48 * supply, .42 * supply) if family == "LVC" else (2.4, 2.1)
        near(up, typical[0], .08)
        near(down, typical[1], .08)
        assert (.8 <= down < up <= 2.0) if family in ("HCT", "AHCT") else .3 * supply < down < up < .7 * supply, (up, down)
    works = lambda part: bool(part._outputs)
    enabled = [(P if level else N, ("x", str(pin))) for pin, level in ties.items()]
    for at, wanted in (low - .1, False), (low + .02, True), (high, True):
        engine = wait(bench({"x": kind}, [*powered("x"), *enabled], at), .05)
        assert works(engine.parts["x"]) == wanted and not alerts(engine, "x"), f"{at:g} V: {alerts(engine, 'x')!r}"
    assert lasts(kind, {}, powered("x"), (high + breaks) / 2) == "warns"
    assert lasts(kind, {}, powered("x"), breaks * 1.2) == "breaks"
    assert lasts(kind, {}, [(P, ("x", "GND")), (N, ("x", "VCC"))], 5) == "breaks"
    # A signal of 5 V at a chip on 3.3 V: only the types that are made for it stand that.
    if family not in ("HCT", "AHCT"):
        engine = wait(bench({"x": kind, "s": "dc-supply"}, [*powered("x"), *enabled, (("s", "GND"), N), (("s", "V+"), ("x", str(first)))], 3.3), .3)
        assert ("Overvoltage" in alerts(engine, "x") or "high" in alerts(engine, "x")) == (kind not in ("ic-74hc4050", "ic-74lvc245")), alerts(engine, "x")
    if output is not None:  # a load that takes far more than an output gives
        for ohms, wanted in (1000, False), (30, True):
            both = [wait(bench({"x": kind, "r": ("resistor", {"ohms": ohms, "watts": 5.0})}, [*powered("x"), *enabled, (P if level else N, ("x", str(first))),
                                                                                             (("x", str(output)), ("r", "1")), (("r", "2"), N)], 5 if family != "LVC" else 3.6), .3) for level in (0, 1)]
            assert any("Overcurrent" in alerts(engine, "x") for engine in both) == wanted, (ohms, [alerts(engine, "x") for engine in both])


@every("ic-74hc125", "ic-74ahct125", what="Four buffers, each let go by its own enable pin", against="Pinout and function table of the 74HC125")
@every("ic-74lvc245", "ic-74hct245", what="Eight wires in both directions, let go by /OE", against="Pinout and function table of the 74HC245")
def buffers(kind):
    if kind.endswith("125"):
        for enable, data, out in (1, 2, 3), (4, 5, 6), (10, 9, 8), (13, 12, 11):
            chip = Chip(kind, (enable, data))
            for level in 0, 1:
                assert chip.put(0, level).get(out) == str(level)
                assert chip.engine.parts["u"].pin_drive(str(out))[0] == level
            chip.put(1, 1)
            assert chip.engine.parts["u"].pin_drive(str(out))[0] is None
        return
    left, right = [str(pin) for pin in range(2, 10)], [str(pin) for pin in range(18, 10, -1)]
    supply = 5 if kind == "ic-74hct245" else 3.3
    for direction, source, target in (1, left, right), (0, right, left):
        for at in range(8):
            wires = [*powered("x"), (P if direction else N, ("x", "1")), (N, ("x", "19")), *((P if at == other else N, ("x", pin)) for other, pin in enumerate(source))]
            engine = wait(bench({"x": kind}, wires, supply), .01)
            assert [engine.parts["x"].pin_drive(pin)[0] for pin in target] == [int(at == other) for other in range(8)]
        engine = wait(bench({"x": kind}, [*powered("x"), (P, ("x", "1")), (P, ("x", "19"))], supply), .01)
        assert all(engine.parts["x"].pin_drive(pin)[0] is None for pin in (*left, *right))


@every("ic-74hc165", what="Loads 8 inputs and shifts them out, D7 first", against="Function table of the 74HC165")
@every("ic-74hc595", what="Shifts 8 bits in, shows them on the storage clock, clear and enable, the ninth clock pushes the first bit out", against="Function table of the 74HC595")
@every("ic-74hc73", what="Hold, set, reset, toggle, on the falling edge, both halves, and /R", against="Function table of the 74HC73")
@every("ic-74hc74", what="Takes D on the rising edge, /S and /R, both halves", against="Function table of the 74HC74")
@every("ic-74hc75", what="Follows D while its enable is HIGH and keeps it after, all four", against="Function table of the 74HC75")
@every("ic-74hc93", what="Counts 0 to 15 with QA on /CPB, on falling edges, both MR reset it", against="Function table of the 74HC93")
@every("ic-74hc283", what="All 512 sums", against="Two numbers of four bits and a carry")
@every("ic-74hc4017", what="Ten outputs one after another, carry, enable, reset", against="Function table of the 74HC4017")
@every("ic-cd4511", what="All ten digits, dark above 9, lamp test, blanking, latch", against="Function table of the CD4511B")
def registers(kind):
    if kind == "ic-74hc165":
        chip = Chip(kind, (1, 2, 11, 12, 13, 14, 3, 4, 5, 6), ties=((15, 0), (10, 0)))
        for value in 0xA5, 0x01, 0x80, 0x3C:
            chip.put(0, 0, *(value >> bit & 1 for bit in range(8))).put(p1=1)
            seen = ""
            for _ in range(8):
                seen += chip.get(9)
                assert chip.get(7) != seen[-1]
                chip.pulse(2)
            assert int(seen, 2) == value, seen
    elif kind == "ic-74hc595":
        chip, outs = Chip(kind, (14, 11, 12, 13, 10)), (15, 1, 2, 3, 4, 5, 6, 7)
        chip.put(p10=1, p13=0)
        for value in 0xA5, 0x01, 0x80:
            before = chip.get(*outs)
            for bit in range(7, -1, -1):
                chip.put(p14=value >> bit & 1).pulse(11)
            assert chip.get(*outs) in (before, "?" * 8), "it shows them before the storage clock"
            chip.pulse(12)
            assert chip.get(*outs) == "".join(str(value >> bit & 1) for bit in range(8)), value
            assert chip.get(9) == str(value >> 7)
        chip.put(p13=1)
        assert all(chip.engine.parts["u"].pin_drive(str(pin))[0] is None for pin in outs)
        chip.put(p13=0, p10=0).put(p10=1).pulse(12)
        assert chip.get(*outs) == "0" * 8
    elif kind == "ic-74hc73":
        for clock, reset, j, k, q, inverted in (1, 2, 14, 3, 12, 13), (5, 6, 7, 10, 9, 8):
            chip = Chip(kind, (clock, reset, j, k))
            step = lambda a, b: chip.put(1, 1, a, b).put(0, 1, a, b).get(q, inverted)
            assert chip.put(1, 1, 0, 0).get(q, inverted) == "01"
            assert [step(1, 0), step(0, 0), step(0, 1), step(1, 1), step(1, 1), step(1, 0)] == ["10", "10", "01", "10", "01", "10"]
            assert chip.put(0, 0, 0, 0).get(q, inverted) == "01", "/R"
    elif kind == "ic-74hc74":
        for clear, data, clock, place, q, inverted in (1, 2, 3, 4, 5, 6), (13, 12, 11, 10, 9, 8):
            chip = Chip(kind, (clear, data, clock, place)).put(0, 0, 0, 1)
            assert chip.get(q, inverted) == "01"
            chip.put(1, 1, 0, 1)
            assert chip.get(q) == "0", "it takes D without a clock"
            assert chip.put(1, 1, 1, 1).get(q, inverted) == "10"
            assert chip.put(1, 0, 1, 1).put(1, 0, 0, 1).get(q) == "1", "only the rising edge counts"
            assert chip.put(1, 0, 1, 1).get(q, inverted) == "01"
            assert chip.put(1, 0, 0, 0).get(q, inverted) == "10" and chip.put(0, 0, 0, 0).get(q, inverted) == "11"
    elif kind == "ic-74hc75":
        for data, enable, q, inverted in (2, 13, 16, 1), (3, 13, 15, 14), (6, 4, 10, 11), (7, 4, 9, 8):
            chip = Chip(kind, (data, enable))
            assert [chip.put(*levels).get(q, inverted) for levels in ((0, 1), (1, 1), (1, 0), (0, 0), (0, 1))] == ["01", "10", "10", "10", "01"]
    elif kind == "ic-74hc93":
        chip = Chip(kind, (14, 1, 2, 3)).put(1, 1, 1, 1).put(1, 1, 0, 0)
        for count in range(1, 34):
            before = chip.get(12)
            chip.pulse(14, idle=1)
            if before == "1" and chip.get(12) == "0":
                chip.pulse(1, idle=1)  # QA is wired to /CPB
            assert chip.get(11, 8, 9, 12) == f"{count % 16:04b}", count
        assert chip.put(p2=1).get(11, 8, 9, 12) == f"{33 % 16:04b}" and chip.put(p3=1).get(11, 8, 9, 12) == "0000"
    elif kind == "ic-74hc283":
        chip = Chip(kind, (5, 3, 14, 12, 6, 2, 15, 11, 7))
        for a, b, carry in product(range(16), range(16), (0, 1)):
            chip.put(*(a >> bit & 1 for bit in range(4)), *(b >> bit & 1 for bit in range(4)), carry)
            assert int(chip.get(9, 10, 13, 1, 4), 2) == a + b + carry, (a, b, carry)
    elif kind == "ic-74hc4017":
        chip, outs = Chip(kind, (14, 13, 15)), (3, 2, 4, 7, 10, 1, 5, 6, 9, 11)
        chip.put(0, 0, 1).put(0, 0, 0)
        for count in range(23):
            assert chip.get(*outs) == "".join(str(int(count % 10 == at)) for at in range(10)) and chip.get(12) == str(int(count % 10 < 5)), count
            chip.pulse(14)
        held = chip.get(*outs)
        assert chip.put(p13=1).pulse(14, 3).get(*outs) == held and chip.put(p13=0, p15=1).get(*outs) == "1" + "0" * 9
    else:
        shapes = "abcdef bc abged abgcd fgbc afgcd fgedc abc abcdefg abcfg".split()  # its 6 and 9 come without a tail
        pins = dict(zip("abcdefg", (13, 12, 11, 10, 9, 15, 14)))
        chip = Chip(kind, (7, 1, 2, 6, 3, 4, 5))
        shown = lambda: "".join(name for name, pin in pins.items() if chip.get(pin) == "1")
        for digit in range(16):
            chip.put(*(digit >> bit & 1 for bit in range(4)), 1, 1, 0)
            assert shown() == ("".join(sorted(shapes[digit])) if digit < 10 else ""), digit
        chip.put(1, 0, 0, 0, 1, 1, 0).put(p5=1).put(p7=0, p1=1)
        assert shown() == "bc" and chip.put(p4=0) and shown() == "" and chip.put(p3=0) and shown() == "abcdefg"


@every("ic-txs0108e", what="Eight wires in both directions between 3.3 and 5 V, also with a load, a meter and an open drain, OE, both supplies and their limits",
       against="TXS0108E (TI): a pull-up of 4 kΩ on every HIGH pin, VCCA 1.4 to 3.6 V and at most 4.6 V, VCCB 1.65 to 5.5 V and at most 6.5 V, VCCA not above VCCB")
def level_shifter(kind):
    left, right = (1, 3, 4, 5, 6, 7, 8, 9), (20, 18, 17, 16, 15, 14, 13, 12)
    def on(wires, low=3.3, high=5.0):
        return wait(bench({"x": kind, "q": ("dc-supply", {"voltage": high})}, [*powered("x"), (("q", "GND"), N), (("q", "V+"), ("x", "VCCB")), *wires], low), .3)
    for a, b in zip(left, right):
        for level in 0, 1:
            engine = on([(P, ("x", "10")), (P if level else N, ("x", str(a)))])
            near(engine.hub.volts(("x", str(b))), 5.0 * level, .01, .06)  # a LOW keeps what its 40 kΩ bring through 400 Ω
            engine = on([(P, ("x", "10")), (("q", "V+") if level else N, ("x", str(b)))])
            near(engine.hub.volts(("x", str(a))), 3.3 * level, .01, .06)
            assert not alerts(engine, "x"), alerts(engine, "x")
    def loaded(*wires, **parts):
        return wait(bench({"x": kind, "q": "dc-supply", **parts}, [*powered("x"), (("q", "GND"), N), (("q", "V+"), ("x", "VCCB")), (P, ("x", "10")), *wires], 3.3), .3)
    side = {"1": (3.3, ("q", "V+"), "20"), "20": (5.0, P, "1")}  # output: its supply, a HIGH for the other side, and that side's pin
    for out, (top, high, given) in side.items():
        for load in 1000, 10_000:  # 4 kΩ against the load
            engine = loaded((high, ("x", given)), (("x", out), ("r", "1")), (("r", "2"), N), r=("resistor", {"ohms": load}))
            near(volts(engine, "x", out), top * load / (load + 4000), .001)
            balanced(engine)
        engine = loaded((high, ("x", given)), (("x", out), ("m", "V")), (("m", "COM"), N), m=("multimeter", {"mode": "V"}))
        near(volts(engine, "x", out), top, .001)
        # Open drains and buttons only pull down. Both sides are HIGH without them, whichever of them pulls.
        engine = loaded((("x", given), ("b", "P")), (("b", "C"), N), (("x", out), ("m", "V")), (("m", "COM"), N), b="button", m=("multimeter", {"mode": "V"}))
        for down in False, True, False:
            engine.parts["b"].press(down)
            assert (volts(engine, "x", out) < .1) == down and (down or volts(engine, "x", out) > top - .01), (out, down, volts(engine, "x", out))
    for enable, low in (N, 3.3), (P, 1.0):
        hub = on([(enable, ("x", "10")), (P, ("x", "1"))], low).hub
        assert hub.nets[hub.term_net["x", "20"]].floating
    assert alerts(on([], 4.0), "x") == "Overvoltage" and alerts(on([], 5.5), "x").startswith("Burning")
    assert alerts(on([], 3.3, 6.0), "x") == "Overvoltage"


# ── chips that work with voltages ────────────────────────────────────────────
def edges(engine, uid, pin, seconds, step=.0002):
    seen, before = [], None
    for _ in range(round(seconds / step)):
        engine.run_idle(step)
        now = engine.parts[uid]._bits.get(int(pin), 0)
        if before is not None and now != before:
            seen.append((engine.hub._now() / engine.freq, now))
        before = now
    return seen


@every("ic-ne555", "ic-ne556", what="Frequency and duty as an oscillator at 5, 9 and 15 V, a single pulse of 1.1·R·C, both halves, the output with and without a load, its own current, RESET, supply range",
       against="TI NE555 and NE556: f = 1.44/((Ra+2Rb)·C), 3 mA at 5 V and 10 mA at 15 V, 3.3 V HIGH at 5 V with 100 mA, 4.5 to 16 V, 18 V at most, 200 mA")
def timer(kind):
    halves = [dict(trig=2, out=3, reset=4, ctrl=5, thres=6, disch=7)] if kind == "ic-ne555" else [
        dict(trig=6, out=5, reset=4, ctrl=3, thres=2, disch=1), dict(trig=8, out=9, reset=10, ctrl=11, thres=12, disch=13)]
    for half in halves:
        at = {name: ("x", str(pin)) for name, pin in half.items()}
        for supply in 5, 9, 15:
            parts = {"x": kind, "a": ("resistor", {"ohms": 10_000}), "b": ("resistor", {"ohms": 47_000}), "c": ("capacitor-ceramic", {"capacitance": 100})}
            engine = bench(parts, [*powered("x"), (P, at["reset"]), (P, ("a", "1")), (("a", "2"), at["disch"]), (at["disch"], ("b", "1")), (("b", "2"), at["thres"]),
                                   (at["thres"], at["trig"]), (at["trig"], ("c", "1")), (("c", "2"), N)], supply)
            seen = edges(engine, "x", half["out"], .1)[2:]
            rises = [when for when, level in seen if level]
            falls = [when for when, level in seen if not level and when > rises[0]]
            near((rises[-1] - rises[0]) / (len(rises) - 1), .693 * (10_000 + 2 * 47_000) * 100e-9, .03)
            near(sum(fall - rise for rise, fall in zip(rises, falls)) / min(len(rises), len(falls)), .693 * 57_000 * 100e-9, .04)
        parts = {"x": kind, "a": ("resistor", {"ohms": 100_000}), "c": ("capacitor-ceramic", {"capacitance": 100}), "u": ("resistor", {"ohms": 10_000}), "s": ("button", {"pressed": True})}
        engine = bench(parts, [*powered("x"), (P, at["reset"]), (P, ("a", "1")), (("a", "2"), at["disch"]), (at["disch"], at["thres"]), (at["thres"], ("c", "1")), (("c", "2"), N),
                               (P, ("u", "1")), (("u", "2"), at["trig"]), (at["trig"], ("s", "P")), (("s", "C"), N)])
        engine.parts["s"].press(False)
        engine.parts["s"].set_pressed(False)
        edges(engine, "x", half["out"], .05)
        engine.parts["s"].press(True)
        started = engine.hub._now() / engine.freq
        engine.run_idle(.0002)
        engine.parts["s"].press(False)
        ends = [when for when, level in edges(engine, "x", half["out"], .03) if not level]
        near(ends[0] - started, 1.1 * 100_000 * 100e-9, .04)
        # Its output, HIGH with TRIG at ground and LOW with both at the supply.
        for supply, load, high, low in (5, 1e6, (3.4, 4.0), (0, .05)), (5, 33, (3.0, 3.6), (0, 1.5)), (15, 150, (12.75, 13.6), (0, 2.0)):
            for level, span in (1, high), (0, low):
                engine = wait(bench({"x": kind, "r": ("resistor", {"ohms": load, "watts": 5.0})}, [*powered("x"), (P, at["reset"]), (N if level else P, at["trig"]), (N if level else P, at["thres"]),
                                                                                                (at["out"], ("r", "1")), (("r", "2"), N if level else P)], supply), .05)
                within(volts(engine, "x", str(half["out"])), *span)
        engine = wait(bench({"x": kind}, [*powered("x"), (N, at["reset"]), (N, at["trig"])]), .05)
        assert volts(engine, "x", str(half["out"])) < .1, "RESET wins"
        near(volts(engine, "x", str(half["ctrl"])), 10 / 3, .01)
    count = len(halves)
    for supply, most in (5, 3e-3), (15, 10e-3):
        within(gives(wait(bench({"x": kind}, powered("x"), supply), .05)) / count, .6 * most, 1.25 * most)
    works = lambda part: part._supply() > 0
    for supply, wanted in (4.3, False), (4.6, True), (16, True):
        engine = wait(bench({"x": kind}, powered("x"), supply), .05)
        assert works(engine.parts["x"]) == wanted and not alerts(engine, "x"), supply
    assert lasts(kind, {}, powered("x"), 17) == "warns" and lasts(kind, {}, powered("x"), 22) == "breaks"


@every("ic-lm393", "ic-lm339", what="Every comparator pulls LOW at the right input, its open output, saturation at 4 mA, own current, supply range",
       against="LM393 and LM339 (TI): 130 mV typical and at most 400 mV at 4 mA, 2 to 36 V, 0.4 and 0.8 mA, 20 mA at most")
def comparator(kind):
    rows = {"ic-lm393": ((1, 3, 2), (7, 5, 6)), "ic-lm339": ((2, 5, 4), (1, 7, 6), (14, 9, 8), (13, 11, 10))}[kind]  # output, +, −
    for out, plus, minus in rows:
        for above in True, False:
            for gap in 1.0, .02:
                parts = {"x": kind, "r": ("resistor", {"ohms": 1200}), "a": ("dc-supply", {"voltage": 2 + (gap if above else 0)}), "b": ("dc-supply", {"voltage": 2 + (0 if above else gap)})}
                engine = wait(bench(parts, [*powered("x"), (P, ("r", "1")), (("r", "2"), ("x", str(out))), (("a", "GND"), N), (("b", "GND"), N),
                                            (("a", "V+"), ("x", str(plus))), (("b", "V+"), ("x", str(minus)))]), .02)
                at = volts(engine, "x", str(out))
                assert at > 4.9 if above else .05 < at < .4, (out, above, gap, at)
    near(1000 * gives(wait(bench({"x": kind}, powered("x")), .05)), .4 * len(rows) / 2, .3)
    for supply, wanted in (1.8, False), (2.1, True), (36, True):
        engine = wait(bench({"x": kind}, powered("x"), supply), .05)
        assert (engine.parts["x"]._supply() > 0) == wanted and not alerts(engine, "x")
    assert lasts(kind, {}, powered("x"), 45) == "breaks"


@every("ic-lm741", what="Follower, gain of 11 and of −10, how near its output comes to both supplies, short-circuit current, own current",
       against="LM741 (TI): ±14 V typical out of ±15 V, 25 mA short-circuited, 1.7 mA, gain 200000")
def op_amp(kind):
    def amplifier(value, feedback, top=15.0, load=10_000, inverts=False):
        parts = {"x": kind, "m": ("dc-supply", {"voltage": top}), "s": ("dc-supply", {"voltage": abs(value)}), "l": ("resistor", {"ohms": load, "watts": 5.0}),
                 "f": ("resistor", {"ohms": max(.1, feedback)}), "g": ("resistor", {"ohms": 1000})}
        ground = N
        source = ("s", "V+") if value >= 0 else ("s", "GND")
        wires = [(P, ("x", "VCC")), (("m", "V+"), ground), (("m", "GND"), ("x", "GND")), (("s", "GND") if value >= 0 else ("s", "V+"), ground),
                 (("x", "6"), ("f", "1")), (("f", "2"), ("x", "2")), (("x", "6"), ("l", "1")), (("l", "2"), ground)]
        wires += [(source, ("g", "1")), (("g", "2"), ("x", "2")), (ground, ("x", "3"))] if inverts else [(source, ("x", "3")), *([(("g", "1"), ("x", "2")), (("g", "2"), ground)] if feedback else [])]
        engine = wait(bench(parts, wires, top), .1)
        return volts(engine, "x", "6", ground), engine
    near(amplifier(2, 0)[0], 2, .01)
    near(amplifier(-3, 0)[0], -3, .01)
    near(amplifier(.5, 10_000)[0], 5.5, .01)
    near(amplifier(.5, 10_000, inverts=True)[0], -5, .01)
    within(amplifier(5, 10_000)[0], 13, 14.5)
    within(amplifier(-5, 10_000)[0], -14.5, -12.5)
    out, engine = amplifier(5, 0, load=10)
    within(out / 10, .015, .04)


@every("ic-4n35", what="Collector current for 10 mA of light, saturation, LED voltage, both sides apart, reversed LED",
       against="4N35 (Vishay): transfer ratio at least 100 %, 1.2 to 1.5 V at 10 mA, 0.3 V saturated, 60 mA and 6 V reversed at most")
def optocoupler(kind):
    def on(lit, pull, top=10.0):
        return wait(bench({"x": kind, "a": ("resistor", {"ohms": (5 - 1.18) / lit}), "c": ("resistor", {"ohms": pull}), "q": ("dc-supply", {"voltage": top})},
                          [(P, ("a", "1")), (("a", "2"), ("x", "1")), (("x", "2"), N), (("q", "V+"), ("c", "1")), (("c", "2"), ("x", "5")), (("x", "4"), ("q", "GND"))]), .05)
    engine = on(.01, 100)
    within(volts(engine, "x", "1", ("x", "2")), 1.0, 1.5)
    within(amps(engine, "c") / amps(engine, "a"), 1.0, 5.0)
    engine = on(.01, 5000)
    within(volts(engine, "x", "5", ("q", "GND")), .01, .35)
    dark = wait(bench({"x": kind, "c": ("resistor", {"ohms": 5000})}, [(P, ("c", "1")), (("c", "2"), ("x", "5")), (("x", "4"), N)]), .05)
    assert volts(dark, "x", "5") > 4.99
    assert lasts(kind, {}, [(P, ("x", "2")), (N, ("x", "1"))], 9) == "breaks"


@every("ic-pcf8574", what="Address from A0 to A2, weak HIGH of 100 µA, strong LOW, reads its pins, /INT, supply range",
       against="PCF8574 (TI): 0x20 to 0x27, 2.5 to 6 V, 7 V at most, 25 mA a pin")
def expander(kind):
    outs = ("4", "5", "6", "7", "9", "10", "11", "12")
    for jumpers in range(8):
        engine = wait(bench({"x": kind}, [*powered("x"), *((P if jumpers >> bit & 1 else N, ("x", str(bit + 1))) for bit in range(3))]), .01)
        assert engine.parts["x"].i2c_address == 0x20 + jumpers
    engine = wait(bench({"x": kind, "r": ("resistor", {"ohms": 10_000}), "l": ("resistor", {"ohms": 500})},
                        [*powered("x"), *((N, ("x", str(pin))) for pin in (1, 2, 3)), (("x", "4"), ("r", "1")), (("r", "2"), N), (P, ("l", "1")), (("l", "2"), ("x", "5"))]), .05)
    chip = engine.parts["x"]
    within(volts(engine, "x", "4") / 10_000, 30e-6, 300e-6)  # it gives about 100 µA
    chip.i2c_start(False)
    chip.i2c_write(0b11111101)
    chip.i2c_stop()
    wait(engine, .02)
    within(volts(engine, "x", "5"), 0, .5)
    for value in 0x00, 0xFF, 0xA5:
        chip.i2c_start(False)
        chip.i2c_write(value)
        chip.i2c_stop()
        wait(engine, .01)
        chip.i2c_start(True)
        seen, _ = chip.i2c_read()
        assert seen & 0b11111100 == value & 0b11111100, (value, seen)
    low, high = RANGE["HC"][0], 6.0
    for supply, wanted in (2.3, False), (2.6, True), (6, True):
        engine = wait(bench({"x": kind}, powered("x"), supply), .05)
        assert (engine.parts["x"]._supply() > 0) == wanted and not alerts(engine, "x"), supply
    assert lasts(kind, {}, powered("x"), 6.5) == "warns" and lasts(kind, {}, powered("x"), 8.5) == "breaks"


@every("ic-l293d", what="Both directions of a motor, volts lost at 0.6 A at both ends, enable, own current, overload",
       against="L293D (TI): 1.4 V lost above and 1.2 V below at 0.6 A, 0.6 A for each output, 4.5 to 36 V, inputs up to 7 V")
def bridge(kind):
    def on(one, two, enable=True, load=(12 - 2.6) / .6, motor=12.0):
        return wait(bench({"x": kind, "r": ("resistor", {"ohms": load, "watts": 50.0}), "q": ("dc-supply", {"voltage": motor})},
                          [(P, ("x", "VCC")), (N, ("x", "GND")), (("q", "GND"), N), (("q", "V+"), ("x", "VCC2")), (P if enable else N, ("x", "1")),
                           (P if one else N, ("x", "2")), (P if two else N, ("x", "7")), (("x", "3"), ("r", "1")), (("x", "6"), ("r", "2"))]), .1)
    engine = on(1, 0)
    near(amps(engine, "r"), .6, .05)
    within(12 - volts(engine, "x", "3"), 1.1, 1.8)
    within(volts(engine, "x", "6"), .9, 1.5)
    near(engine.measure().part("x").volts, 12)
    balanced(engine)
    near(amps(on(0, 1), "r"), -.6, .05)
    near(amps(on(1, 1), "r"), 0, 0, 1e-3)
    balanced(on(1, 1))
    near(amps(on(1, 0, enable=False), "r"), 0, 0, 1e-3)
    assert "Overcurrent" in alerts(wait(on(1, 0, load=5), .5), "x")
    within(1000 * gives(wait(bench({"x": kind}, powered("x")), .05)), 5, 40)


# ── regulators ───────────────────────────────────────────────────────────────
@every("lm7805", "l7806", "l7809", "l7812", "l7815", "l7824", "ld1117v33",
       what="Output with and without a load, dropout, current limit, own current, heat, highest input, swapped pins",
       against="L78xx (ST): ±4 %, 2 V dropout, 1.5 A, 35 V (7824: 40 V), 5 mA. LD1117V33 (ST): ±1 %, 1.1 V, 0.8 A, 15 V")
@every("lm317", what="1.25 V·(1 + R2/R1) from 1.25 to 12 V, dropout, current limit, heat, 40 V at most", against="LM317 (TI): 1.25 V, about 2 V dropout, 1.5 A, 50 µA at ADJ")
def regulators(kind):
    if kind == "lm317":
        def on(lower, supply, load=1000):
            return wait(bench({"x": kind, "a": ("resistor", {"ohms": 240}), "b": ("resistor", {"ohms": max(.1, lower)}), "l": ("resistor", {"ohms": load, "watts": 50.0})},
                              [(P, ("x", "IN")), (("x", "OUT"), ("a", "1")), (("a", "2"), ("x", "ADJ")), (("x", "ADJ"), ("b", "1")), (("b", "2"), N), (("x", "OUT"), ("l", "1")), (("l", "2"), N)], supply), .2)
        for lower, supply in (0, 5), (720, 9), (2064, 15), (2064, 20):
            near(volts(on(lower, supply), "x", "OUT"), 1.25 * (1 + lower / 240) + 50e-6 * lower, .015)
        within(9 - volts(on(2064, 9, 50), "x", "OUT"), 1.4, 2.5)
        within(amps(on(0, 5, .5), "l"), 1.4, 2.5)
        assert lasts(kind, {}, [(P, ("x", "IN")), (N, ("x", "OUT")), (N, ("x", "ADJ"))], 52, current_limit=.01) in ("warns", "breaks", "")
        return
    out, drop, most, top = {"lm7805": (5, 2, 1.5, 35), "l7806": (6, 2, 1.5, 35), "l7809": (9, 2, 1.5, 35), "l7812": (12, 2, 1.5, 35), "l7815": (15, 2, 1.5, 35),
                            "l7824": (24, 2, 1.5, 40), "ld1117v33": (3.3, 1.1, .8, 15)}[kind]
    def on(supply, load=1000.0, seconds=.05):
        return wait(bench({"x": kind, "l": ("resistor", {"ohms": load, "watts": 50.0})}, [*powered("x"), (("x", "V+"), ("l", "1")), (("l", "2"), N)], supply), seconds)
    for supply in out + drop + .1, out + 5, min(top, out + 10):
        engine = on(supply)
        near(volts(engine, "x", "V+"), out, .01)
        near(gives(engine), out / 1000 + .005, .02)
    near(volts(on(out + drop - 1), "x", "V+"), out - 1, .03)
    engine = on(out + drop + .5, out / .5)
    near(volts(engine, "x", "V+"), out, .04)
    hot = on(min(top, out + 10), out / min(.5, most), 40.0) if out < 24 else None
    assert hot is None or hot.parts["x"].resting or hot.parts["x"].celsius > 120, "10 V · 0.5 A without a heat sink stay cool"
    assert lasts(kind, {}, powered("x"), min(60, top * 1.25)) == "breaks"
    assert lasts(kind, {}, [(P, ("x", "GND")), (N, ("x", "VCC"))], 5) == "breaks"


# ── transistors ──────────────────────────────────────────────────────────────
@every("npn", "pnp", what="Current gain at 10 mA, volts from C to E when full on at 150 mA, base voltage, blocks without a base current, limits",
       against="2N2222A and 2N2907A (onsemi): gain 100 to 300 at 150 mA, at most 0.3 and 0.4 V at 150 mA, 0.6 to 1.2 V at the base, 0.6 to 0.8 A, 40 V and more")
@every("tip120", what="Gain above 1000 at 3 A, volts from C to E at 3 A, base voltage", against="TIP120 (onsemi): gain at least 1000, at most 2 V at 3 A and 2.5 V at the base, 5 A, 60 V")
def bipolar(kind):
    up = kind == "pnp"
    def on(base_ohms, load, supply=5.0, drive=5.0):
        parts = {"x": kind, "b": ("resistor", {"ohms": base_ohms}), "c": ("resistor", {"ohms": load, "watts": 50.0}), "d": ("dc-supply", {"voltage": drive})}
        if up:
            wires = [(P, ("x", "E")), (("d", "GND"), N), (("x", "B"), ("b", "1")), (("b", "2"), ("d", "V+")), (("x", "C"), ("c", "1")), (("c", "2"), N)]
        else:
            wires = [(N, ("x", "E")), (("d", "GND"), N), (("d", "V+"), ("b", "1")), (("b", "2"), ("x", "B")), (P, ("c", "1")), (("c", "2"), ("x", "C"))]
        return wait(bench(parts, wires, supply), .05)
    def gain(engine):
        return amps(engine, "c") / abs(amps(engine, "b"))
    drop = lambda engine: abs(volts(engine, "x", "C", ("x", "E")))
    if kind == "tip120":
        engine = on(330, 4, 12.0)
        within(gain(engine), 100, 1e6)
        within(drop(engine), .7, 2.0)
        within(abs(volts(engine, "x", "B", ("x", "E"))), 1.2, 2.5)
        within(gain(on(10_000, 1, 12.0)), 1000, 20_000)
    else:
        engine = on(430_000, 100, drive=0.0 if up else 5.0)
        within(gain(engine), 100, 300)
        engine = on(270, (5 - .2) / .15, drive=0.0 if up else 5.0)
        within(drop(engine), .03, .4)
        within(abs(volts(engine, "x", "B", ("x", "E"))), .6, 1.2)
    off = on(1000, 100, drive=5.0 if up else 0.0)
    near(amps(off, "c"), 0, 0, 1e-6)
    heavy = wait(on(100 if kind != "tip120" else 100, 1, 9.0, drive=0.0 if up else 5.0), 6, .1)
    assert heavy.parts["x"].broken, "nothing breaks it"


@every("nmos", "pmos", "nmos-small", "pmos-small", what="Resistance when on, closed below its threshold, its body diode, gate and current limits",
       against="IRLZ44N 22 mΩ, IRF9540N 117 mΩ, 2N7000 at most 5 Ω, BS250 at most 14 Ω, all at 10 V at the gate. Thresholds 1 to 2, 2 to 4, 0.8 to 3 and 1 to 3.5 V")
def field_effect(kind):
    up = kind.startswith("pmos")
    ohms_low, ohms_high, load, closed, gate_most = {"nmos": (.012, .025, 2.0, .9, 16), "pmos": (.06, .125, 2.0, 2.0, 20), "nmos-small": (.6, 5.0, 50.0, .8, 20), "pmos-small": (4.0, 14.0, 100.0, 1.0, 20)}[kind]
    def on(gate, supply=10.0, flipped=False):
        """The gate this many volts from the source, toward opening it."""
        parts = {"x": kind, "l": ("resistor", {"ohms": load, "watts": 50.0}), "g": ("dc-supply", {"voltage": abs(gate) if not up else supply - gate})}
        hot, cold = (P, N) if not up else (N, P)
        source = cold
        wires = [(("x", "S"), source), (("g", "GND"), N), (("g", "V+"), ("x", "G")), (("x", "D"), ("l", "1")), (("l", "2"), hot)]
        return wait(bench(parts, wires, supply), .1)
    engine = on(10)
    current = abs(amps(engine, "l"))
    within(abs(volts(engine, "x", "D", ("x", "S"))) / current, ohms_low, ohms_high)
    near(amps(on(closed), "l"), 0, 0, 1e-3)
    diode = wait(bench({"x": kind, "l": ("resistor", {"ohms": load, "watts": 50.0})}, [(P, ("l", "1")), (("l", "2"), ("x", "S" if not up else "D")), (("x", "D" if not up else "S"), N), (("x", "G"), ("x", "S"))]), .1)
    within(volts(diode, "l", "2"), .5, 1.3)
    assert wait(on(gate_most * 1.3, gate_most * 1.3), 6, .1).parts["x"].broken, "its gate stands too much"


@every("phototransistor", what="Current grows with the light, hardly with the voltage, limits", against="An ambient light sensor such as TEPT5700: 75 µA at 100 lux")
@every("photodiode", what="Current backward in proportion to the light, as a solar cell of 0.4 V", against="BPW34 (Vishay): 75 µA at 1000 lux, 350 mV open, 2 nA dark, 60 V")
def light_current(kind):
    ends = ("C", "E") if kind == "phototransistor" else ("K", "A")
    def current(level, supply=5.0):
        return gives(wait(bench({"x": (kind, {"lux": level})}, [(P, ("x", ends[0])), (N, ("x", ends[1]))], supply), .05))
    lux = lambda level: 10 ** (4 * level / 100)
    if kind == "photodiode":
        near(current(75), 75e-6, .1)
        near(current(100), 750e-6, .1)
        cell = wait(bench({"x": (kind, {"lux": 75}), "m": "multimeter"}, [(("x", "A"), ("m", "V")), (("x", "K"), ("m", "COM")), (N, ("x", "K"))]), .1)
        within(volts(cell, "x", "A"), .25, .5)
    else:
        within(current(50), 50e-6, 300e-6)
        near(current(50, 5) / current(50, 2), 1, .2)
    near(current(75) / current(50), 10, .15)
    assert current(0) < 1e-7


# ── motors, relays ───────────────────────────────────────────────────────────
@every("dc-motor", what="Current at the start and while running at 5 V, turns, both directions, stands still at 0 V, overvoltage", against="A 130 hobby motor: 3 to 6 V, about 0.1 A running and 1 A stalled")
@every("gearmotor", what="Current at the start and while running at 5 V, about 190 turns a minute, both directions", against="Yellow TT motor 1:48: 160 mA running, 200 rpm at 6 V, 3 to 6 V")
@every("vibration-motor", what="Current at the start and while running at 3 V, shakes, overvoltage", against="10 mm coin motor (Precision Microdrives 310-103): 3 V, about 60 mA, 12000 rpm")
def motors(kind):
    supply, run, stall, slow, fast = {"dc-motor": (5, .1, 1.0, 8000, 13_000), "gearmotor": (5, .16, 1.3, 150, 200), "vibration-motor": (3, .045, .136, 5000, 15_000)}[kind]
    ends = [(P, ("x", "M+")), (N, ("x", "M-"))]
    engine = bench({"x": kind}, ends, supply)
    peak = max(gives(wait(engine, .001, .0005)) for _ in range(10))
    within(peak / stall, .8, 1.02)
    wait(engine, 1.0)
    near(gives(engine), run, .03)
    within(engine.parts["x"].rpm, slow, fast)
    back = wait(bench({"x": kind}, [(P, ("x", "M-")), (N, ("x", "M+"))], supply), 1.0)
    near(back.parts["x"].rpm, -engine.parts["x"].rpm, .01)
    engine.parts["p"].set_prop("voltage", 0)
    engine.refresh_power()
    wait(engine, 1.0)
    assert abs(engine.parts["x"].rpm) < 50
    assert lasts(kind, {}, ends, {"dc-motor": 15, "gearmotor": 15, "vibration-motor": 9}[kind]) == "breaks"


@every("relay", "relay-board", what="Contacts move after the coil's time, HIGH or LOW trigger, coil and light current of each channel, stays off without a signal, supply range",
       against="A module with SRD-05VDC-SL-C: 71 mA coil, 10 A contacts, pulls in below 10 ms")
def relay_modules(kind):
    names = ("",) if kind == "relay" else ("1", "2", "3", "4")
    active = kind == "relay"  # the usual board of four switches on with a LOW
    wires = [*powered("x"), *((P if active else N, ("x", f"IN{name}")) for name in names)]
    engine = wait(bench({"x": kind}, wires), .1)
    part = engine.parts["x"]
    assert part.on == names
    near(gives(engine), len(names) * .0764, .03)
    for name in names:
        assert joined(engine, f"COM{name}", f"NO{name}") and not joined(engine, f"COM{name}", f"NC{name}")
    for idle in ([], [((N if active else P), ("x", f"IN{name}")) for name in names]):
        off = wait(bench({"x": kind}, [*powered("x"), *idle]), .1)
        assert off.parts["x"].on == () and all(joined(off, f"COM{name}", f"NC{name}") for name in names) and gives(off) < .002
    quick = bench({"x": kind}, wires)
    wait(quick, .003, .001)
    assert quick.parts["x"].on == ()
    wait(quick, .008, .001)
    assert quick.parts["x"].on == names
    rail(kind, 4.0, 6.0)


@every("relay-spdt", what="Pulls in at 3.75 V and lets go at 0.5 V, coil current, contact changes over, overvoltage", against="SRD-05VDC-SL-C: 70 Ω, 71 mA, 3.75 V, 0.5 V")
@every("relay-dpdt", what="Pulls in at 3.75 V and lets go at 0.5 V, coil current, both contacts change over", against="HK19F-DC5V and G5V-2 low power: 125 Ω, 40 mA")
def bare_relays(kind):
    ohms, poles = {"relay-spdt": (69, ("",)), "relay-dpdt": (125, ("1", "2"))}[kind]
    engine = wait(bench({"x": kind}, [(P, ("x", "COIL1")), (N, ("x", "COIL2"))]), .1)
    near(gives(engine), 5 / ohms, .02)
    part, supply = engine.parts["x"], engine.parts["p"]
    def at(value):
        supply.set_prop("voltage", value)
        engine.refresh_power()
        return wait(engine, .1) and part.on
    assert part.on and all(joined(engine, f"COM{pole}", f"NO{pole}") for pole in poles)
    assert at(1.0) and not at(.4) and not at(3.5) and at(3.9)
    assert not at(0) and all(joined(engine, f"COM{pole}", f"NC{pole}") for pole in poles)
    assert lasts(kind, {}, [(P, ("x", "COIL1")), (N, ("x", "COIL2"))], 12) == "breaks"


@every("stepper", what="Current of a coil, half and full steps, one turn, direction", against="28BYJ-48: 50 Ω, 5 V, 64 half steps times a gear of 64")
@every("uln2003", what="Every input pulls its own output LOW, volts lost at 100 mA, supply range", against="ULN2003A (TI): 0.9 to 1.1 V at 100 mA, 500 mA at most")
@every("stepper-set", what="Current with one input on, one turn of half steps", against="28BYJ-48 on its ULN2003 board")
def steppers(kind):
    if kind == "uln2003":
        for number, out in enumerate("ABCD", 1):
            for level in 0, 1:
                engine = wait(bench({"x": kind, "r": ("resistor", {"ohms": 41, "watts": 5.0})}, [*powered("x"), (P if level else N, ("x", f"IN{number}")), (P, ("r", "1")), (("r", "2"), ("x", out))]), .05)
                within(volts(engine, "x", out), *((.7, 1.1) if level else (4.99, 5.01)))
        engine = bench({"x": kind}, powered("x"), 4.3)
        assert not engine.parts["x"].powered
        assert lasts(kind, {}, powered("x"), 20) == "breaks"
        return
    coils = ("BLUE", "PINK", "YELLOW", "ORANGE")
    if kind == "stepper":
        for coil in coils:
            near(gives(wait(bench({"x": kind}, [(P, ("x", "RED")), (N, ("x", coil))]), .05)), 5 / 50, .01)
        rotor = create_part(kind, "x").rotor
        for backward in False, True:
            rotor.clear()
            order = [(1, 0, 0, 0), (1, 1, 0, 0), (0, 1, 0, 0), (0, 1, 1, 0), (0, 0, 1, 0), (0, 0, 1, 1), (0, 0, 0, 1), (1, 0, 0, 1)]
            order = order[::-1] if backward else order
            for step in range(4097):
                rotor.energize(order[step % 8], step * 32_000)
            within(abs(rotor.angle(4097 * 32_000)), 359, 361)
            before = rotor.angle(4097 * 32_000)
            assert (before < 0) == backward
        return
    engine = wait(bench({"x": kind}, [*powered("x"), (P, ("x", "IN1"))]), .05)
    within(gives(engine), .075, .1)
    assert lasts(kind, {}, [*powered("x"), (P, ("x", "IN1"))], 9) in ("warns", "breaks")


# ── servos and sensors ───────────────────────────────────────────────────────
class Clocked:
    """A part on an Uno whose pins the test drives by the clock, as its sketch would."""

    def __init__(self, kind, props=None, wires=(), extra=None):
        from test_new_parts import programmed
        self.engine = SimulatorEngine()
        parts = [create_part(kind, "x", props), *(create_part(name, uid, values) for uid, (name, values) in (extra or {}).items())]
        plus, minus = (MCU, "5V"), (MCU, "GND")
        supply = [(plus, ("x", "VCC")), (minus, ("x", "GND"))]
        self.engine.replace_circuit(parts, [*supply, *(((MCU, pin), ("x", name)) for pin, name in wires)], board_keys={MCU: "uno"})
        self.part, self.seen = self.engine.parts["x"], []
        programmed(self.engine)

    def put(self, pin, level):
        self.engine.hub.mcu_update(pin, mode="out", level=level)
        return self

    def let_go(self, pin):
        self.engine.hub.mcu_update(pin, mode="in", pull=True)
        return self

    def go(self, seconds):
        end = self.engine.cpu_cycles() + round(seconds * self.engine.freq)
        while (now := self.engine.cpu_cycles()) < end:
            self.engine.run_slice(min(20_000, end - now))
        return self

    def watch(self, pin):
        """Notes when the wire at this pin of the part changes, in µs."""
        net = self.engine.hub.nets[self.engine.hub.term_net["x", pin]]
        old = self.engine.hub.on_net_changed

        def look(changed):
            if changed is net and (not self.seen or self.seen[-1][1] != net.level):
                self.seen.append((self.engine.hub._now() / self.engine.freq * 1e6, net.level))
            if old is not None:
                old(changed)
        self.engine.hub.on_net_changed = look
        return self


@every("servo", what="Angle for pulses of 0.5 to 2.5 ms, holds between them, time for a turn, stall and idle current, stops below 3.5 V, breaks above 6 V",
       against="SG90 and FS90: 544 to 2400 µs of the Arduino library for 0 to 180°, 4.8 to 6 V, 5 mA idle, 0.7 A stalled")
@every("servo-360", what="Stands at 1.5 ms, full speed both ways, speed between, stops without pulses", against="FS90R: 700 to 2300 µs, 90 µs dead band, 100 to 130 rpm")
def servos(kind):
    bed = Clocked(kind, {}, [(9, "SIG")])
    def pulses(width, times=60):
        for _ in range(times):
            bed.put(9, 1).go(width * 1e-6).put(9, 0).go(.02 - width * 1e-6)
        return bed.part.state()
    if kind == "servo":
        for width, angle in (544, 0), (1000, 44.2), (1472, 90), (2000, 141.2), (2400, 180), (500, 0), (2500, 180):
            near(pulses(width)["angle"], angle, .01, .5)
        bed.go(.5)
        near(bed.part.angle, 180, .01)
        pulses(544, 5)
        assert 60 < bed.part.angle < 180, "it is there at once"
    else:
        near(pulses(1500, 5)["rpm"], 0)
        fast = pulses(700, 5)["rpm"]
        within(abs(fast), 90, 130)
        near(pulses(2300, 5)["rpm"], -fast, .01)
        assert 0 < abs(pulses(1300, 5)["rpm"]) < abs(fast)
        bed.go(.3)
        near(bed.part.state()["rpm"], 0)
    near(1000 * gives(wait(bench({"x": kind}, powered("x")), .3)), 5, .1)
    assert lasts(kind, {}, powered("x"), 5.9) == "" and lasts(kind, {}, powered("x"), 8.5) == "breaks"
    assert not wait(bench({"x": kind}, powered("x"), 3.3), .3).parts["x"].powered
    assert lasts(kind, {}, [(P, ("x", "GND")), (N, ("x", "VCC"))], 5) == "breaks"


@every("dht22", what="Bits, checksum and timing of its answer, −40 to 80 °C, asks for a start pulse, supply and current", against="AM2302 (Aosong): 80 + 80 µs, 50 µs LOW, 26 or 70 µs HIGH, 3.3 to 5.5 V, 1.5 mA")
@every("dht11", what="Bits, checksum and timing of its answer, 0 to 50 °C in whole degrees, asks for 18 ms, supply and current", against="DHT11 (Aosong): 80 + 80 µs, 50 µs LOW, 26 to 28 or 70 µs HIGH, 3 to 5.5 V, 2.5 mA at most")
def humidity(kind):
    for celsius, percent in ((-12.3, 45.6), (24.0, 55.0), (80.0, 99.9)) if kind == "dht22" else ((23.6, 61.2), (0, 20), (50, 90)):
        bed = Clocked(kind, {"temperature": celsius, "humidity": percent}, [(2, "DATA")])
        bed.let_go(2).go(.01).put(2, 0).go(.0015 if kind == "dht22" else .0181).watch("DATA").let_go(2).go(.006)
        seen = [(when, level) for when, level in bed.seen if level is not None]
        widths = [(after - when, level) for (when, level), (after, _) in zip(seen, seen[1:])]
        highs = [width for width, level in widths if level]
        lows = [width for width, level in widths if not level]
        near(lows[0], 80, .05)
        near(highs[1], 80, .05)
        bits = highs[2:42]
        assert len(bits) == 40 and all(abs(width - 26) < 3 or abs(width - 70) < 3 for width in bits), bits
        data = [int("".join("1" if width > 48 else "0" for width in bits[at:at + 8]), 2) for at in range(0, 40, 8)]
        assert sum(data[:4]) & 255 == data[4]
        if kind == "dht22":
            near((data[0] << 8 | data[1]) / 10, percent, 0, .051)
            near(((data[2] & 127) << 8 | data[3]) / 10 * (-1 if data[2] & 128 else 1), celsius, 0, .051)
        else:
            assert (data[0], data[2]) == (round(percent), round(celsius)), data
    rail(kind, 3.0, 5.5, milliamps={"dht22": 1.5, "dht11": 2.5}[kind])


@every("hcsr04", what="Echo of 58 µs for each cm from 2 to 400 cm, 38 ms without an echo, needs a trigger of 10 µs, supply and current", against="HC-SR04: 5 V, 15 mA, 2 to 400 cm, 15° cone")
@every("ping", what="Echo of 58 µs for each cm from 2 to 300 cm on one pin, 750 µs hold-off, supply and current", against="Parallax PING))): 5 V, 30 mA, 115 µs to 18.5 ms")
def sonar(kind):
    pins = [(7, "TRIG"), (8, "ECHO")] if kind == "hcsr04" else [(7, "SIG")]
    echo, far = ("ECHO", 400) if kind == "hcsr04" else ("SIG", 300)
    for distance in 2, 10, 100, far, 450:
        bed = Clocked(kind, {"distance": distance}, pins)
        bed.put(7, 0).go(.001).put(7, 1).go(12e-6).put(7, 0)
        if kind == "ping":
            bed.engine.hub.mcu_update(7, mode="in", pull=False)
        bed.watch(echo).go(.06)
        rise = next(at for at, (_, level) in enumerate(bed.seen) if level)
        width = bed.seen[rise + 1][0] - bed.seen[rise][0]
        near(width, 58 * distance if distance <= far else 38_000 if kind == "hcsr04" else 18_500, .01, 2)
    if kind == "hcsr04":
        bed = Clocked(kind, {}, pins).put(7, 0).go(.001).put(7, 1).go(3e-6).put(7, 0).watch(echo).go(.03)
        assert not any(level for _, level in bed.seen), "3 µs are enough for it"
    rail(kind, 4.5, 5.5, milliamps={"hcsr04": 15, "ping": 30}[kind])


@every("pir", what="OUT at 3.3 V after a movement and for how long, reach and angle, supply and current", against="HC-SR501: 4.5 to 20 V, 50 to 65 µA, 3.3 V out, 3 to 7 m, about 110°")
def motion(kind):
    engine = wait(bench({"x": (kind, {"hold": 2.0})}, powered("x")), .1)
    part = engine.parts["x"]
    near(volts(engine, "x", "OUT"), 0)
    part.set_prop("distance", 200)
    near(volts(wait(engine, .1), "x", "OUT"), 3.3, .01)
    near(volts(wait(engine, 1.7), "x", "OUT"), 3.3, .01)
    near(volts(wait(engine, .4), "x", "OUT"), 0)
    for name, value, wanted in ("distance", 690, 0), ("distance", 300, 3.3):
        part.set_prop(name, value)
        near(volts(wait(engine, .1), "x", "OUT"), wanted, .01)
    wait(engine, 3)
    part.set_prop("angle", 65)
    near(volts(wait(engine, .1), "x", "OUT"), 0)
    rail(kind, 4.5, 20.0, milliamps=.065)


GAS = {  # Rs in kΩ in clean air and at two amounts, read off the curves of the makers' data sheets, with how far they may be off
    "gas": ((200, 16, .5), (1000, 7.8, .5), 98), "gas-mq3": ((50, 10, .6), (200, 4, .5), 200), "gas-mq4": ((1000, 15, .5), (5000, 8.5, .5), 66),
    "gas-mq5": ((1000, 10, .5), (5000, 5.2, .5), 65), "gas-mq6": ((1000, 10, .5), (5000, 5, .5), 100), "gas-mq7": ((100, 8, .5), (1000, 1.8, .6), 220),
    "gas-mq8": ((1000, 5, .5), (5000, 1.6, .6), 350), "gas-mq9": ((100, 8, .5), (1000, 2.9, .5), 78), "gas-mq131": ((50, 60, .5), (200, 110, .6), 12),
    "gas-mq135": ((100, 10, .5), (200, 7.8, .5), 36), "gas-mq136": ((10, 12, .5), (100, 6.3, .5), 43), "gas-mq137": ((50, 12, .5), (200, 8.4, .5), 43),
    "gas-mq138": ((50, 11, .5), (200, 6.8, .5), 60)}


@every(*GAS, what="Voltage at AO in clean air and at two amounts of its gas, DO at its threshold, heater current, supply",
       against="Rs/R0 curves of the makers (Hanwei, Winsen) with 5 kΩ on the module, 5 V, heater 150 to 170 mA (MQ-7 and MQ-9: 70 mA)")
def gas(kind):
    *points, clean = GAS[kind]
    def at(amount, **props):
        return wait(bench({"x": (kind, {"ppm": amount, **props}), "u": ("resistor", {"ohms": 1e6})}, [*powered("x"), (("x", "DO"), ("u", "1")), (("u", "2"), N)]), .05)
    ohms = lambda engine: 5000 * (5 / volts(engine, "x", "AO") - 1)
    near(ohms(at(0)), clean * 1000, .02)
    for amount, kilohms, off in points:
        near(ohms(at(amount)), kilohms * 1000, off)
    amount = points[-1][0]
    level = volts(at(amount), "x", "AO")
    assert volts(at(amount, threshold=level - .1), "x", "DO") < .1 and volts(at(amount, threshold=level + .1), "x", "DO") > 4.9
    rail(kind, 4.5, 5.5)
    within(1000 * gives(at(0)), *((70, 90) if kind in ("gas-mq7", "gas-mq9") else (140, 185)))


@every("gas-mq214", what="Heater of 31 Ω, reads only once it is warm, resistance falls with methane", against="MQ-214 (Winsen): 31 Ω and 5 V at the heater, 10 to 60 kΩ at 5000 ppm")
def bare_gas(kind):
    def at(ppm, heater=5.0):
        return wait(bench({"x": (kind, {"ppm": ppm}), "h": ("dc-supply", {"voltage": heater}), "r": ("resistor", {"ohms": 10_000})},
                          [(("h", "V+"), ("x", "H1")), (("h", "GND"), ("x", "H2")), (P, ("x", "A")), (("x", "B"), ("r", "1")), (("r", "2"), N)]), .1)
    engine = at(5000)
    near(gives(engine, "h"), 5 / 31, .01)
    ohms = lambda engine: 10_000 * (5 / max(1e-6, volts(engine, "x", "B")) - 1)
    within(ohms(engine), 10e3, 60e3)
    assert ohms(at(1000)) > ohms(engine) > ohms(at(10_000)) and ohms(at(5000, 2)) > 1e6
    assert lasts(kind, {}, [(P, ("x", "H1")), (N, ("x", "H2"))], 9) == "breaks"


@every("tmp36", what="10 mV for each °C from −40 to 125 °C, supply and current", against="TMP36 (Analog Devices): 750 mV at 25 °C, 2.7 to 5.5 V, 7 V at most, 50 µA")
@every("soil", what="Voltage from dry to wet, supply and current", against="SparkFun soil moisture sensor: near 0 V dry, about 4.2 V in water at 5 V")
@every("ir-distance", what="Voltage at 10, 20, 40 and 80 cm, falls again nearer than 10 cm, supply and current", against="GP2Y0A21YK0F (Sharp): 2.3, 1.3, 0.75 and 0.4 V, 4.5 to 5.5 V, 7 V at most, 30 mA")
def analog_sensors(kind):
    pin, name, table, limits = {"tmp36": ("OUT", "celsius", ((-40, .1, .005), (0, .5, .005), (25, .75, .005), (100, 1.5, .005), (125, 1.75, .005)), (2.7, 5.5, 7.0, .05)),
                                "soil": ("SIG", "moisture", ((0, .05, .1), (100, 4.2, .3)), (3.0, 5.5, None, 5.0)),
                                "ir-distance": ("VO", "distance", ((10, 2.3, .1), (20, 1.3, .1), (40, .75, .08), (80, .4, .05)), (4.5, 5.5, 7.0, 30.0))}[kind]
    for value, wanted, off in table:
        near(volts(wait(bench({"x": (kind, {name: value})}, powered("x")), .05), "x", pin), wanted, 0, off)
    if kind == "ir-distance":
        assert volts(wait(bench({"x": (kind, {name: 4})}, powered("x")), .05), "x", pin) < 2
    low, high, breaks, milliamps = limits
    rail(kind, low, high, breaks, milliamps=milliamps)


@every("vl53l1x", what="Its number and distance over I2C, too far and off to the side, XSHUT, supply and current", against="VL53L1X (ST) on its board: address 0x29, model 0xEACC, 4 cm to 4 m, 2.6 to 5.5 V, 18 mA")
def time_of_flight(kind):
    bed = Clocked(kind, {"distance": 123.4}, [(18, "SDA"), (19, "SCL")])
    chip = bed.go(.01).part
    def read(at, count=1):
        chip.i2c_start(False)
        chip.i2c_write(at >> 8), chip.i2c_write(at & 255)
        chip.i2c_start(True)
        found = [chip.i2c_read(True)[0] for _ in range(count)]
        chip.i2c_stop()
        return found
    def write(at, *values):
        chip.i2c_start(False)
        for byte in (at >> 8, at & 255, *values):
            chip.i2c_write(byte)
        chip.i2c_stop()
    assert chip.i2c_address == 0x29 and read(0x010F, 2) == [0xEA, 0xCC]
    for distance, seen in (123.4, True), (4, True), (390, True), (450, False):
        chip.set_prop("distance", distance)
        write(0x0087, 0x40)
        bed.go(.15)
        status, high, low = read(0x0089)[0], *read(0x0096, 2)
        assert (status == 9) == seen, (distance, status)
        if seen:
            near(high << 8 | low, 10 * distance, .02, 2)
    rail(kind, 2.6, 5.5, milliamps=18)


@every("ir-receiver", what="LOW while it sees light, timing of a whole NEC message, repeats, supply and current", against="VS1838B, and NEC: 9 ms and 4.5 ms, 562 µs, 1687 µs for a one. 2.7 to 5.5 V, 6 V at most")
@every("ir-remote", what="The code of every key, and a repeat every 110 ms while a key is held", against="The 21-key remote of the usual kits: address 0x00 and its command, each with its inverse")
def infrared(kind):
    codes = {"0": 0x16, "1": 0x0C, "2": 0x18, "3": 0x5E, "4": 0x08, "5": 0x1C, "6": 0x5A, "7": 0x42, "8": 0x52, "9": 0x4A}
    from sim.parts.infrared import KEYS
    for key in codes if kind == "ir-remote" else ("5",):
        assert KEYS[key] == codes[key], key
        bed = Clocked("ir-receiver", {}, [(2, "OUT")], {"y": ("ir-remote", {})}).go(.001).watch("OUT")
        remote = bed.engine.parts["y"]
        bed.engine.set_live(True)
        remote.set_key(key)
        bed.go(.08)
        widths = [after - when for (when, _), (after, _) in zip(bed.seen, bed.seen[1:])]
        near(widths[0], 9000, .01)
        near(widths[1], 4500, .01)
        bits = ["1" if width > 1100 else "0" for width in widths[3:66:2]]
        value = int("".join(reversed(bits)), 2)
        assert value & 255 == 0 and value >> 8 & 255 == 255 and value >> 16 & 255 == codes[key] and value >> 24 == codes[key] ^ 255, hex(value)
    if kind == "ir-receiver":
        within(1000 * gives(wait(bench({"x": kind}, powered("x")), .05)), .3, 1.5)
        rail(kind, 2.7, 5.5, 6.0)


# ── sound, displays, storage ─────────────────────────────────────────────────
@every("buzzer", what="Sounds only with a changing signal and at its frequency, silent on direct voltage", against="A passive piezo buzzer: up to 25 V")
@every("buzzer-active", what="Its own tone of 2300 Hz on direct voltage, 25 mA, breaks above 8 V", against="TMB12A05: 4 to 8 V (5 V), at most 30 mA, 2300 ± 300 Hz")
def buzzers(kind):
    engine = wait(bench({"x": kind}, [(P, ("x", "S")), (N, ("x", "GND"))]), .1)
    frequency = engine.parts["x"].frequency
    if kind == "buzzer-active":
        within(frequency, 2000, 2600)
        within(gives(engine), .02, .03)
        assert lasts(kind, {}, [(P, ("x", "S")), (N, ("x", "GND"))], 12) == "breaks"
    else:
        assert frequency == 0
        assert lasts(kind, {}, [(P, ("x", "S")), (N, ("x", "GND"))], 12) == "" and lasts(kind, {}, [(P, ("x", "S")), (N, ("x", "GND"))], 45) == "breaks"
    board = SimulatorEngine()
    board.replace_circuit([create_part(kind, "x")], [((MCU, 9), ("x", "S")), ((MCU, "GND"), ("x", "GND"))], board_keys={MCU: "uno"})
    board.hub.mcu_update(9, mode="out", level=1, duty=.5, freq=1000)
    if kind == "buzzer":
        near(board.parts["x"].frequency, 1000, .01)
    board.hub.mcu_update(9, mode="out", level=0, duty=None)
    assert board.parts["x"].frequency == 0


MODULES = {  # lowest and highest supply, what breaks it, mA at 5 V as the board comes, and where the figures are from
    "oled": (3.0, 5.5, None, 20.0, "SSD1306 0.96 inch module: 3.3 to 5 V, about 20 mA. Pictures over I2C in test_components, test_libraries"),
    "lcd": (4.5, 5.5, 7.0, 21.5, "HD44780U (Hitachi): 4.5 to 5.5 V, 7 V at most, 1.5 mA and 20 mA of light. Text and characters in test_components"),
    "lcd-i2c": (4.5, 5.5, 7.0, 32.0, "PCF8574 board on an HD44780: 0x27, 5 V. Text and characters in test_components"),
    "tft-gmt130": (2.4, 3.6, 5.5, None, "ST7789V 1.3 inch 240x240: 2.4 to 3.3 V. Pictures over SPI in test_components"),
    "tft-touch": (2.6, 5.5, None, None, "ILI9341 2.8 inch with XPT2046: 3.3 to 5 V, 80 mA of light. Pictures, touch and card in test_more_parts"),
    "sd-card": (3.0, 5.5, None, 15.0, "SD card module with its own 3.3 V: 3.3 or 5 V. Files in test_more_parts"),
    "seven-segment-clock": (3.0, 5.5, None, 1.0, "HT16K33 (Holtek): 4.5 to 5.5 V, used from 3 V, 0x70 to 0x77")}


@every(*MODULES, what="Supply range, current, damage above it and when swapped", against="Data sheet of its driver chip, see the note beside its figures in the test")
def modules(kind):
    low, high, breaks, milliamps, _ = MODULES[kind]
    rail(kind, low, high, breaks, milliamps=milliamps)


@every("seven-segment-clock", what="Every digit, colon, brightness and blinking over I2C, and the current of what is lit", against="HT16K33: RAM of 16 bytes, 0x21, 0x81 and 0xE0 commands")
def clock_display(kind):
    engine = wait(bench({"x": kind}, powered("x")), .05)
    part = engine.parts["x"]
    def send(*data):
        part.i2c_start(False)
        for byte in data:
            assert part.i2c_write(byte)
        part.i2c_stop()
    assert part.i2c_address == 0x70 and part.state()["light"] == 0
    send(0x21), send(0x81), send(0xEF)
    send(0, 0x3F, 0, 0x06, 0, 0x02, 0, 0x5B, 0, 0x4F, 0)
    assert part.state()["digits"] == (0x3F, 0x06, 0x5B, 0x4F) and part.state()["colon"]
    bright = gives(wait(engine, .05))
    send(0xE0)
    assert gives(wait(engine, .05)) < bright and part.state()["light"] < 1
    send(0x80)
    assert part.state()["light"] == 0


@every(*(kind for kind in CATALOG if kind.startswith("neopixel")), what="Colors for every light from the bits on its wire, the rest goes on at DOUT, current dark and white, supply",
       against="WS2812B (Worldsemi): 24 bits green, red, blue, 0.4 and 0.8 µs, 12 mA for each color, 3.5 to 5.3 V (runs from 3.3 V)")
def neopixels(kind):
    count = 1 if kind == "neopixel" else int(kind.rsplit("-", 1)[-1])
    from test_new_parts import programmed
    engine = SimulatorEngine()
    engine.replace_circuit([create_part("dc-supply", "p"), create_part(kind, "x"), create_part("neopixel", "y")],
                           [(P, ("x", "VCC")), (N, ("x", "GND")), (P, ("y", "VCC")), (N, ("y", "GND")), (N, (MCU, "GND")), ((MCU, 6), ("x", "DIN")),
                            (("x", "DOUT"), ("y", "DIN"))], board_keys={MCU: "uno"})
    programmed(engine)
    wait(engine, .02)
    first, after = engine.parts["x"], engine.parts["y"]
    near(1000 * gives(engine), .7 * (count + 1), .02)
    colors = bytes(range(1, 3 * (count + 1) + 1))
    reader = first.reader
    at = 1000
    for byte in colors:
        for bit in range(7, -1, -1):
            reader.edge(1, at)
            reader.edge(0, at + (13 if byte >> bit & 1 else 6))  # 0.8 and 0.4 µs of an Uno's clock
            at += 20
    first.show(reader.finished(at + 16 * 300))
    assert first.colors == colors[:3 * count] and after.colors == colors[3 * count:], (first.colors, after.colors)
    first.show(b"\xff" * 3 * count)
    near(1000 * (gives(wait(engine, .05))), .7 * (count + 1) + 36 * count + 12 * sum(colors[3 * count:]) / 255, .02)
    rail(kind, 3.3, 5.5)


# ── what is no electrical part ───────────────────────────────────────────────
@every("wifi-router", "ble-phone", what="No pin and no current, one can be placed. What they do for an ESP32 is in test_esp32 and test_radio", against="They stand for a router and a phone, not for a circuit")
@every("text", "image", "drawing", what="No pin and no current, one can be placed", against="A note on the map")
def not_wired(kind):
    engine = wait(bench({"x": kind}, []), .05)
    part = engine.parts["x"]
    assert not part.terminals() and not part.conductors() and gives(engine) == 0 and not engine.alerts


# ── how often it is looked at ────────────────────────────────────────────────
def alike(one, other, way="") -> None:
    """Two readings of a part are the same, but for the last digits of a number."""
    if isinstance(one, dict):
        for name in one:
            alike(one[name], other[name], f"{way} {name}")
    elif isinstance(one, (list, tuple)) and len(one) == len(other):
        for first, second in zip(one, other):
            alike(first, second, way)
    elif isinstance(one, float):
        assert abs(one - other) <= .02 * max(abs(one), abs(other)) + 2e-3, f"{way.strip()}: {one:.6g} with short looks and {other:.6g} with long ones"
    else:
        assert one == other, f"{way.strip()}: {one!r} with short looks and {other!r} with long ones"


@every(*CATALOG, what="The same whether its circuit is looked at every millisecond or five times a second", against="Itself")
def seen_rarely(kind):
    """A slow window looks less often at the circuit. What the parts do must not depend on that."""
    pins = [*create_part(kind, "x").terminals()]
    if "VCC" in pins and "GND" in pins:
        wires = powered("x") + [(N, ("x", pin)) for pin in pins if pin.startswith("IN")]
    elif "VCC" in pins:
        wires = [(P, ("x", "VCC"))]
    elif {"V+", "GND"} <= {*pins} or {"V~", "GND"} <= {*pins}:
        wires = [(("x", "V+" if "V+" in pins else "V~"), ("r", "1")), (("r", "2"), ("x", "GND"))]
    elif kind.startswith("breadboard") or len(pins) < 2:
        wires = []
    else:
        ends = {"npn": ("B", "E"), "pnp": ("E", "B"), "tip120": ("B", "E"), "lm317": ("IN", "OUT"), "ic-4n35": ("1", "2"), "oscilloscope": ("CH1", "GND"),
                "multimeter": ("V", "COM"), "gas-mq214": ("H1", "H2"), "transformer": ("P1", "P2")}.get(kind, (pins[0], pins[1]))
        wires = [(P, ("r", "1")), (("r", "2"), ("x", ends[0])), (("x", ends[1]), N)]

    def run(step):
        engine = bench({"x": kind, "r": ("resistor", {"ohms": 47, "watts": 50.0})}, wires)
        engine.set_live(False)
        engine.set_live(True)
        for _ in range(round(1.2 / step)):
            engine.run_idle(step)
        state = engine.parts["x"].state()
        for name in ("phase", "time", "trace", "picture", "wave", "seen", "view", "angle", "file", "card") if kind not in ("servo", "ir-distance") else ():
            state.pop(name, None)  # where it is within a turn, and not what it does
        return {**state, "supply": gives(engine), "pins": [round(engine.hub.volts(("x", pin)), 2) for pin in pins
                                                          if engine.hub.nets[engine.hub.term_net["x", pin]].loose is None][:40] if kind not in ("ac-supply", "function-generator") else []}

    alike(run(.001), run(.2))


# ── boards ───────────────────────────────────────────────────────────────────
VOLTS = {"uno": 5.0, "attiny25": 5.0, "attiny45": 5.0, "attiny85": 5.0}


@every(*BOARDS, what="Rails, what a HIGH gives, an LED and its limit of current, a pin's limit of voltage, its own current, damage by a wrong supply",
       against="ATmega328P and ATtiny85: 40 mA a pin. ESP32, S3 and C3: 3.3 V, 40 mA, 3.6 V. nRF52833: 3.3 V, about 15 mA. Sketches run in the test of each board")
def boards(kind):
    high = VOLTS.get(kind, 3.3)
    bare = kind.startswith("attiny")
    pin = {"uno": 5, "microbit": 0, "microbit-breakout": 0}.get(kind, 0 if bare else 4)
    end, ground = (MCU, pin), (MCU, "GND")
    def on(parts, wires, volts=5.0):
        rail = "5V" if bare else None
        extra = [(P, (MCU, rail)), (N, ground)] if rail else [(N, ground)]
        engine = bench(parts, [*extra, *wires], volts, {MCU: kind})
        if not bare:
            engine.set_usb_power((MCU,))
        return engine
    for ohms, wanted in (220, ""), (30, "Overcurrent"):
        engine = on({"r": ("resistor", {"ohms": ohms, "watts": 5.0})}, [(end, ("r", "1")), (("r", "2"), ground)])
        engine.hub.mcu_update(pin, mode="out", level=1)
        wait(engine, .3)
        near(engine.hub.volts(end), high, .03)
        assert (alerts(engine, MCU) or "").endswith(wanted) and bool(alerts(engine, MCU)) == bool(wanted), (ohms, engine.alerts)
    engine = on({"r": ("resistor", {"ohms": 10_000}), "s": ("dc-supply", {"voltage": high + 2})}, [(("s", "GND"), N), (("s", "V+"), end)])
    engine.hub.mcu_update(pin, mode="in", pull=False)
    wait(engine, 9, .1)
    assert MCU in engine.damaged_boards, "a pin stands two volts more than it may get"
    if not bare:
        near(engine.hub.nets[engine.hub.term_net[MCU, "3V3"]].source or 3.3, 3.3, .02)
    if high < 5:
        engine = on({"h": "hcsr04"}, [((MCU, "5V") if kind not in ("microbit", "microbit-breakout") else P, ("h", "VCC")), (ground, ("h", "GND")), (("h", "ECHO"), end)])
        engine.hub.mcu_update(pin, mode="in", pull=False)
        engine.parts["h"].hub.set_part_drive("h", "ECHO", 1)
        wait(engine, .3)
        assert alerts(engine, MCU) == "Signal too high", engine.alerts


# ── and all of them ──────────────────────────────────────────────────────────
def main() -> int:
    arguments = sys.argv[1:]
    table = None
    if "--table" in arguments:
        at = arguments.index("--table")
        table, arguments = Path(arguments[at + 1]), arguments[:at] + arguments[at + 2:]
    kinds = [*CATALOG, *BOARDS]
    missing = [kind for kind in kinds if kind not in CHECKS]
    unknown = [kind for kind in CHECKS if kind not in kinds]
    failed, results = [], {}
    cards = TemporaryDirectory()  # not where the cards of the app are
    storage.default_folder = lambda: Path(cards.name)
    for kind in kinds:
        for check in CHECKS.get(kind, ()):
            if arguments and not {kind, check.group} & set(arguments):
                continue
            try:
                check.run(kind)
                results.setdefault(kind, []).append("ok")
            except Exception as problem:  # noqa: BLE001  the others still have to be looked at
                line = problem.__traceback__
                while line.tb_next is not None and line.tb_next.tb_frame.f_code.co_filename == __file__:
                    line = line.tb_next
                failed.append(f"{kind} ({check.group}, line {line.tb_lineno}): {type(problem).__name__} {problem}")
                results.setdefault(kind, []).append("wrong")
    cards.cleanup()
    if table is not None:
        name = lambda kind: CATALOG[kind].LABEL if kind in CATALOG else BOARDS[kind]
        table.write_text("\n".join(["| Part | What was checked | Against | Result |", "|---|---|---|---|", *(
            f"| {name(kind)} (`{kind}`) | {'. '.join(check.what for check in CHECKS.get(kind, ()))} | {'. '.join(dict.fromkeys(check.against for check in CHECKS.get(kind, ())))} | "
            f"{'right' if set(results.get(kind, ['not checked'])) == {'ok'} else ', '.join(results.get(kind, ['not checked']))} |" for kind in kinds)]) + "\n", encoding="utf-8")
    for line in failed:
        print("  FAIL ", line)
    for kind in missing:
        print(f"  FAIL  {kind} has no check. Add one from its data sheet")
    for kind in unknown:
        print(f"  FAIL  {kind} is checked and does not exist")
    print(f"{sum(set(found) == {'ok'} for found in results.values())} of {len(results)} parts and boards agree with their data sheets")
    return 1 if failed or missing or unknown else 0


if __name__ == "__main__":
    raise SystemExit(main())
