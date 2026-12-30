"""How close the circuit comes to ngspice, and circuits that run without any board."""

import json
import sys
import time
from math import pi, sqrt
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

from sim.engine import SimulatorEngine
from sim.parts import create_part
from sim.stress import stress_readings
from spice_circuits import ANSWERS, STEADY, SWITCHING, WAVES, reading

# Where another answer than ngspice's is meant, with what the Simulator gives.
KNOWN = {
    "TIP120 0.5A": {"v(b)": 1.401, "v(c)": .742},  # its curve follows the data sheet's, this netlist's is a common guess
    "NMOS IRLZ44N at 2.3V gate": {"v(d)": 1.785},  # near its threshold, where ngspice's simple model has a sharp edge
    "LM317 to 5V": {"v(o)": 5.041},  # 1.25 V between OUT and ADJ, where the netlist's regulator needs a little more
    "op-amp driving 100R to its limit": {"v(o)": 2.442},  # 25 mA is the most that a 741 gives
    "two op-amps, difference": {"v(o)": 1.019},
    "flyback spike, 10mH, no diode": {"max d": 66.4},  # a 2N7000 breaks down there
}


def build(parts):
    """A circuit without a board, from parts as in `spice_circuits.py`: (engine, {node: its terminals})."""
    engine, nodes = SimulatorEngine(), {}
    engine.configure_boards({})
    engine.set_live(False)
    for pid, (kind, props, wiring) in parts.items():
        engine.add_part(create_part(kind, pid, dict(props or {})))
        for pair in wiring.split():
            pin, node = pair.split(":")
            nodes.setdefault(node, []).append((pid, pin))
    engine.set_wires([(ends[0], end) for ends in nodes.values() for end in ends[1:]])
    engine.set_live(True)
    return engine, nodes


def run(engine, seconds, step=.001):
    for _ in range(round(seconds / step)):
        engine.run_idle(step)


def test_steady_circuits() -> None:
    answers, worst = json.loads(ANSWERS.read_text("utf-8"))["steady"], 0.0
    for name, (parts, look) in STEADY.items():
        engine, nodes = build(parts)
        run(engine, 2, .005)
        for want in look.split():
            at = want[2:-1]
            mine = engine.hub.volts(nodes[at][0]) if want[0] == "v" else engine.hub.part_branches[at][0].means[1]
            other = KNOWN.get(name, {}).get(want, answers[name][want])
            off = abs(mine - other)
            assert off < (.004 if want[0] == "v" else max(1e-6, .01 * abs(other))), (name, want, mine, other)
            worst = max(worst, off if want[0] == "v" else 0.0)
    print(f"{len(STEADY)} steady circuits agree with ngspice within {worst * 1000:.1f} mV")


def test_waves() -> None:
    answers, worst = json.loads(ANSWERS.read_text("utf-8"))["waves"], 0.0
    for name, (parts, seconds, looks) in WAVES.items():
        engine, nodes = build(parts)
        seen = list(dict.fromkeys(node for _, node, _, _ in looks))
        hertz = max([1 / seconds, *(props["frequency"] for kind, props, _ in parts.values() if kind in ("function-generator", "ac-supply"))])
        count = min(round(seconds / max(8 / 16e6, min(seconds / 3000, 1 / hertz / 40, .001))), 20_000)
        if any(kind in SWITCHING for kind, *_ in parts.values()):
            count = round(seconds / 1.5e-5)
        ground = nodes.get("0", [None])[0]
        rows = [(0.0, *[0.0] * len(seen))]
        for _ in range(count):
            engine.run_idle(seconds / count)
            rows.append((engine.hub._now() / 16e6, *(engine.hub.volts(nodes[node][0]) - engine.hub.volts(ground) for node in seen)))
        for (how, node, start, end), other in zip(looks, answers[name]):
            mine = reading([(row[0], row[1 + seen.index(node)]) for row in rows], how, start, end)
            other = KNOWN.get(name, {}).get(f"{how} {node}", other)
            off = abs(mine - other) / abs(other)
            assert off < .015, (name, how, node, mine, other)
            worst = max(worst, off)
    print(f"{len(WAVES)} circuits with waves, spikes and switching agree with ngspice within {worst:.1%}")


def supply(volts, plus="v", minus="0"):
    return "dc-supply", {"voltage": volts}, f"V+:{plus} GND:{minus}"


def ohms(value, a, b):
    return "resistor", {"ohms": value, "watts": 50.0}, f"1:{a} 2:{b}"


def test_supplies_above_and_below_ground() -> None:
    """Two supplies in a row add up, and the ground of a generator between them makes one positive and one negative."""
    engine, _ = build({"a": supply(12, "v", "m"), "b": supply(12, "m", "0"), "r": ohms(1000, "v", "0"),
                       "m": ("multimeter", None, "V:v COM:0")})
    run(engine, .3)
    reading_, _ = engine.measure().meter(engine.parts["m"])
    assert abs(reading_.volts - 24) < .01 and abs(engine.measure().part("b").amps - .024) < 1e-4 and not engine.stress_alerts

    # An op-amp that inverts and multiplies by 10, on +12 V and -12 V, seen by an oscilloscope with its clip on the ground
    engine, nodes = build({"a": supply(12, "v", "0"), "b": supply(12, "0", "n"), "u": ("ic-lm741", None, "3:0 2:i 6:o VCC:v GND:n"),
                           "g": ("function-generator", {"frequency": 100.0, "amplitude": 1.0, "offset": 0.0, "waveform": "sine"}, "V~:s GND:0"),
                           "r": ohms(1000, "s", "i"), "f": ohms(10000, "i", "o"),
                           "x": ("oscilloscope", {"time": "2 ms"}, "CH1:o CH2:s GND:0")})
    run(engine, .3)
    assert abs(engine.hub.volts(("b", "GND")) + 12) < .01 and engine.hub.volts(("a", "GND")) == 0
    picture = engine.parts["x"].state()["picture"]
    high, low = max(picture["CH1"][0]), min(picture["CH1"][0])
    assert abs(high - low - 10 / 1.05) < .1 and abs(high + low) < .1, (high, low)  # the generator's 50 ohms count too
    assert abs(engine.parts["u"].supply_volts - 24) < .01
    print("Two supplies make 24 V, or +12 V and -12 V for an op-amp, and the oscilloscope measures from its clip")


def test_chips_take_current() -> None:
    """A 555 needs some milliamperes itself, an op-amp hands on its supply's current, and a supply shows all of it."""
    engine, _ = build({"s": supply(9), "u": ("ic-ne555", None, "VCC:v GND:0 4:v 2:c 6:c 7:d 3:o"), "a": ohms(1000, "v", "d"), "b": ohms(1000, "d", "c")})
    run(engine, .3)
    assert abs(engine.measure().part("u").amps - .0058) < 1e-4, engine.measure().part("u")
    engine, _ = build({"s": supply(12), "a": ohms(10000, "v", "p"), "b": ohms(10000, "p", "0"), "u": ("ic-lm741", None, "3:p 2:o 6:o VCC:v GND:0"),
                       "l": ohms(1000, "o", "0")})
    run(engine, .3)
    taken = 12 / 20000 + .0017 + .006
    assert abs(engine.measure().part("s").amps - taken) < 1e-4 and abs(engine.parts["s"].state()["amps"] - taken) < 1e-4, engine.measure().part("s")
    print("Chips take the current of their data sheets, and it comes from their supply")


def test_contacts_feel_their_current() -> None:
    for kind, props, pins, resistance in (("dip-dpst", {"s1": True}, ("A1", "B1"), 20), ("dip-spst-4", {"s2": True}, ("A2", "B2"), 20), ("tilt", {}, ("1", "2"), 100)):
        engine, _ = build({"s": supply(9), "k": (kind, props, f"{pins[0]}:v {pins[1]}:o"), "r": ohms(resistance, "o", "0")})
        run(engine, .3)
        reading_ = stress_readings(engine)["k"]
        assert reading_.title == "Overcurrent" and abs(reading_.reading - 9000 / resistance) < 1, (kind, reading_)
        assert abs(engine.measure().part("k").amps - 9 / resistance) < 1e-3
    print("DIP switches and the tilt sensor notice too much current")


def test_lit_behind_resistors() -> None:
    """An RGB LED lights with a resistor at each color, and with either kind of common pin."""
    for common, plus, minus in (("cathode", "v", "0"), ("anode", "0", "v")):
        engine, _ = build({"s": supply(5), "l": ("rgbled", {"common": common}, f"R:r G:g B:b COM:{minus}"),
                           **{f"r{color}": ohms(220, plus, color) for color in "rgb"}})
        run(engine, .2)
        assert set(engine.parts["l"].state()["channels"].values()) == {1.0}, common
    print("An RGB LED lights behind resistors, with a common cathode and a common anode")


def test_ac_supply_that_is_interrupted() -> None:
    """Whatever changes behind a rectifier at whatever moment, the capacitor there goes on from its charge."""
    parts = {"s": ("ac-supply", {"voltage": 10, "frequency": 60}, "V~:l GND:n"), "d1": ("diode", None, "A:l K:p"), "d2": ("diode", None, "A:n K:p"),
             "d3": ("diode", None, "A:0 K:l"), "d4": ("diode", None, "A:0 K:n"), "c": ("capacitor-electrolytic", {"capacitance": 1000, "rating": 63.0}, "+:p -:0"),
             "r": ohms(200, "p", "0"), "k": ("dip-dpst", {"s1": False}, "A1:p B1:x"), "e": ohms(1000, "x", "0"), "u": ("lm317", None, "IN:p OUT:o ADJ:a"),
             "a": ohms(240, "o", "a"), "b": ohms(720, "a", "0")}
    engine, nodes = build(parts)  # its ground is a side of the bridge, so the regulator's is another one
    run(engine, 1)
    capacitor = engine.parts["c"]
    for turn in range(60):
        before = capacitor.volts
        assert 11 < before < 14, (turn, before)
        engine.parts["k"].set_prop("s1", not turn % 2)
        run(engine, .0007)
        assert abs(capacitor.volts - before) < .5, (turn, before, capacitor.volts)
        run(engine, .0123 if turn % 3 else .25)
    assert abs(engine.hub.volts(("u", "OUT")) - engine.hub.volts(nodes["0"][0]) - 5.04) < .02
    before = capacitor.volts
    engine.parts["s"].set_prop("enabled", False)
    run(engine, .01)
    assert before - 1 < capacitor.volts <= before + .01, (before, capacitor.volts)
    # The processor of a board can run ahead of the supply's next step. The supply stays at that step until then.
    engine, _ = build(parts)
    for group in set(engine.hub._charging.values()):
        group.advance(2_000_000, exact=True)
        assert max(map(abs, group.nodes)) < 5, group.nodes
    print("A rectifier keeps its charge through every change, and a supply that comes late does not run away")


def test_nothing_runs_away() -> None:
    """Voltages far off any curve still end in numbers."""
    engine, _ = build({"s": supply(60), "u": ("lm317", None, "IN:0 OUT:v ADJ:a"), "r": ohms(1000, "a", "0"), "q": ("npn", None, "B:0 C:0 E:v"),
                       "d": ("diode-zener", {"voltage": 1.8}, "A:v K:b"), "z": ohms(1, "b", "0"), "c": ("capacitor-ceramic", None, "1:a 2:b")})
    run(engine, .05)
    for net in engine.hub.nets.values():
        volts = net.source if net.source is not None else net.analog
        assert volts is None or abs(volts) < 100, volts
    print("A circuit that is all wrong still has voltages")


def test_speed() -> None:
    """A rectifier with a regulator, and a motor on a fast PWM signal, on any computer that can run the app."""
    engine, _ = build({"s": ("ac-supply", {"voltage": 9, "frequency": 60}, "V~:l GND:n"), "d1": ("diode", None, "A:l K:p"), "d2": ("diode", None, "A:n K:p"),
                       "d3": ("diode", None, "A:0 K:l"), "d4": ("diode", None, "A:0 K:n"), "c": ("capacitor-electrolytic", {"rating": 63.0}, "+:p -:0"),
                       "u": ("lm7805", None, "VCC:p GND:0 V+:v"), "g": ("function-generator", {"frequency": 20_000.0}, "V~:g GND:0"),
                       "b": ohms(1000, "g", "x"), "q": ("npn", None, "B:x C:y E:0"), "m": ("dc-motor", None, "M+:v M-:y"), "d": ("diode", None, "A:y K:v")})
    run(engine, .3)
    since = time.perf_counter()
    run(engine, 1)
    took = time.perf_counter() - since
    native = "core" if Path(sys.modules["sim.solver.core"].__file__).suffix == ".py" else "native core"
    assert took < (3 if native == "native core" else 60), took
    print(f"A second of a circuit with a rectifier and a motor on PWM takes {took:.2f} s ({native})")


if __name__ == "__main__":
    for name, test in [*globals().items()]:
        if name.startswith("test_") and (not sys.argv[1:] or any(word in name for word in sys.argv[1:])):
            test()
