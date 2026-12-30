"""The chips beyond plain gates, each in a circuit from its datasheet: flip-flops, counters, an adder, decoders, timers,
an op-amp, comparators, an optocoupler, a motor driver, a port expander and the voltage regulators."""

from __future__ import annotations

import sys
from math import log
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

from sim.engine import SimulatorEngine
from sim.parts import create_part
from sim.pinhub import MCU
from test_components import G, V, bench, power, run, through

K10 = ("resistor", {"ohms": 10_000})
R220 = ("resistor", {"ohms": 220})


def on(parts, wires, **setup):
    """The circuit with power. A board pin that is named by its number drives its wire LOW until put() says otherwise."""
    engine = bench(parts, wires, **setup)
    engine.set_live(False)
    for end in {end for wire in engine.wires for end in wire if end[0] == MCU and isinstance(end[1], int)}:
        engine.hub.mcu_update(end[1], mode="out", level=0)
    engine.set_live(True)
    return engine


def put(engine, **levels):
    for pin, level in levels.items():
        engine.hub.mcu_update(int(pin[1:]), mode="out", level=level)


def pulse(engine, pin, times=1):
    for _ in range(times):
        put(engine, **{f"p{pin}": 1})
        put(engine, **{f"p{pin}": 0})


def reads(engine, *pins, chip="u"):
    return "".join(str(int(engine.hub.volts((chip, str(pin))) > 2.2)) for pin in pins)


def go(engine, seconds, step=.0005):
    for _ in range(round(seconds / step)):
        engine.run_idle(step)


def edges(engine, end, seconds, step=.0005):
    """When a pin rose and fell, in seconds, going by the parts' own clock."""
    seen, before = [], []
    old = engine.hub.on_net_changed

    def look(net):
        if net is engine.hub.nets[engine.hub.term_net[end]]:
            level = net.source is not None and net.source > 2 or net.source is None and (net.analog or 0) > 2
            if not before or before[-1] != level:
                before.append(level)
                seen.append((engine.hub._now() / engine.freq, level))
        if old is not None:
            old(net)

    engine.hub.on_net_changed = look
    go(engine, seconds, step)
    engine.hub.on_net_changed = old
    return seen


def test_flip_flops():
    engine = on({"u": ("ic-74hc74", None)}, [*power("u"), (2, ("u", "2")), (3, ("u", "3")), (4, ("u", "4")), (5, ("u", "1")),
                                            (3, ("u", "11")), (("u", "5"), ("u", "12")), (V, ("u", "10")), (V, ("u", "13"))])
    put(engine, p4=1, p5=1)
    put(engine, p5=0)
    put(engine, p5=1)
    assert reads(engine, 5, 6) == "01", "reset"
    put(engine, p2=1)
    assert reads(engine, 5, 9) == "00", "D alone changes nothing"
    pulse(engine, 3)
    assert reads(engine, 5, 6, 9) == "100", "the second one takes what the first had before the clock"
    put(engine, p2=0)
    pulse(engine, 3)
    assert reads(engine, 5, 9) == "01"
    put(engine, p4=0)
    assert reads(engine, 5, 6) == "10", "set needs no clock"
    put(engine, p5=0)
    assert reads(engine, 5, 6) == "11", "both inputs at once"

    engine = on({"u": ("ic-74hc73", None)}, [*power("u"), (2, ("u", "14")), (3, ("u", "3")), (4, ("u", "1")), (V, ("u", "2")),
                                            (("u", "12"), ("u", "5")), *((V, ("u", pin)) for pin in ("6", "7", "10"))])
    seen = []
    for j, k in ((1, 0), (0, 0), (0, 1), (1, 1), (1, 1), (1, 1)):
        put(engine, p2=j, p3=k, p4=1)
        held = reads(engine, 12)
        put(engine, p4=0)
        seen.append(held + reads(engine, 12, 13, 9))
    assert seen == ["0100", "1100", "1011", "0101", "1010", "0100"], seen

    engine = on({"u": ("ic-74hc75", None)}, [*power("u"), (2, ("u", "2")), (3, ("u", "13")), (V, ("u", "4")), (V, ("u", "6")),
                                            (G, ("u", "3")), (G, ("u", "7"))])
    put(engine, p3=1)
    put(engine, p2=1)
    assert reads(engine, 16, 1, 15, 10, 11, 9) == "100100", "open latches follow"
    put(engine, p3=0)
    put(engine, p2=0)
    assert reads(engine, 16) == "1", "a closed one keeps its bit"


def test_counters():
    engine = on({"u": ("ic-74hc93", None)}, [*power("u"), (3, ("u", "14")), (("u", "12"), ("u", "1")), (4, ("u", "2")), (4, ("u", "3"))])
    seen = [reads(engine, 11, 8, 9, 12)]
    for _ in range(17):
        pulse(engine, 3)
        seen.append(reads(engine, 11, 8, 9, 12))
    assert [int(bits, 2) for bits in seen] == [*range(16), 0, 1], seen
    put(engine, p4=1)
    assert reads(engine, 11, 8, 9, 12) == "0000"

    ring = "3", "2", "4", "7", "10", "1", "5", "6", "9", "11"
    engine = on({"u": ("ic-74hc4017", None)}, [*power("u"), (3, ("u", "14")), (4, ("u", "13")), (5, ("u", "15"))])
    for number in range(12):
        lit = reads(engine, *ring)
        assert lit.count("1") == 1 and lit.index("1") == number % 10 and reads(engine, 12) == str(int(number % 10 < 5)), (number, lit)
        pulse(engine, 3)
    put(engine, p4=1)
    pulse(engine, 3)
    assert reads(engine, "4") == "1", "CE stops it"
    put(engine, p5=1)
    assert reads(engine, "3") == "1", "MR sends it back to 0"


def test_adder_and_decoder():
    a, b, total = (5, 3, 14, 12), (6, 2, 15, 11), (9, 10, 13, 1, 4)
    pins = dict(zip((*a, *b, 7), range(2, 11)))
    engine = on({"u": ("ic-74hc283", None)}, [*power("u"), *((pin, ("u", str(leg))) for leg, pin in pins.items())])
    for x, y, carry in ((0, 0, 0), (5, 3, 0), (15, 1, 0), (9, 6, 1), (15, 15, 1)):
        put(engine, **{f"p{pins[leg]}": x >> bit & 1 for bit, leg in enumerate(a)},
            **{f"p{pins[leg]}": y >> bit & 1 for bit, leg in enumerate(b)}, p10=carry)
        assert int(reads(engine, *total), 2) == x + y + carry, (x, y, carry)

    engine = on({"u": ("ic-cd4511", None)}, [*power("u"), *((2 + bit, ("u", leg)) for bit, leg in enumerate(("7", "1", "2", "6"))),
                                             (6, ("u", "5")), (7, ("u", "4")), (8, ("u", "3"))])
    put(engine, p7=1, p8=1)
    digit = lambda number: put(engine, **{f"p{2 + bit}": number >> bit & 1 for bit in range(4)})
    shown = lambda: "".join(name for name, on_ in zip("abcdefg", reads(engine, 13, 12, 11, 10, 9, 15, 14)) if on_ == "1")
    expected = "abcdef bc abged abgcd fgbc afgcd fgcde abc abcdefg abfgc".split()
    for number in range(10):
        digit(number)
        assert set(shown()) == set(expected[number]), (number, shown())
    assert 4.2 < engine.hub.volts(("u", "13")) < 4.4, "its outputs lose a diode"
    digit(11)
    assert not shown(), "no digit"
    digit(4)
    put(engine, p6=1)
    digit(8)
    assert set(shown()) == set("fgbc"), "the latch holds"
    put(engine, p7=0)
    assert not shown()
    put(engine, p8=0)
    assert len(shown()) == 7, "lamp test wins"


def astable(ra, rb, farads, kind="ic-ne555", **legs):
    """The usual oscillator. Returns its parts and wires."""
    pin = dict(trig="2", out="3", reset="4", thres="6", disch="7") | legs
    parts = {"u": (kind, None), "ra": ("resistor", {"ohms": ra}), "rb": ("resistor", {"ohms": rb}),
             "c": ("capacitor-ceramic", {"capacitance": farads * 1e9})}
    wires = [*power("u"), (V, ("u", pin["reset"])), *through("ra", V, ("u", pin["disch"])),
             *through("rb", ("u", pin["disch"]), ("u", pin["thres"])), (("u", pin["thres"]), ("u", pin["trig"])),
             (("u", pin["thres"]), ("c", "1")), (("c", "2"), G)]
    return parts, wires


def test_timers():
    for ra, rb, farads, seconds in ((10_000, 100_000, 1e-6, 1.0), (1000, 10_000, 1e-7, .05), (4700, 4700, 1e-8, .01)):
        engine = on(*astable(ra, rb, farads))
        rises = edges(engine, ("u", "3"), seconds)
        high = [fall - rise for (rise, up), (fall, _) in zip(rises, rises[1:]) if up][1:]
        low = [rise - fall for (fall, up), (rise, _) in zip(rises, rises[1:]) if not up][1:]
        assert len(high) > 1 and all(abs(width / (.6931 * (ra + rb) * farads) - 1) < .01 for width in high), (ra, high)
        rest, ohms = 5 * 15 / (ra + 15), rb + 15 * ra / (ra + 15)  # DISCH pulls to almost 0 V, through its transistor
        assert all(abs(width / (ohms * farads * log((10 / 3 - rest) / (5 / 3 - rest))) - 1) < .01 for width in low), (ra, low)
    assert abs(engine.hub.volts(("u", "5")) - 10 / 3) < .001

    # One pulse for each press, as long as R and C say.
    parts = {"u": ("ic-ne555", None), "r": ("resistor", {"ohms": 91_000}), "c": ("capacitor-ceramic", {"capacitance": 1000})}
    engine = on(parts, [*power("u"), (V, ("u", "4")), (2, ("u", "2")), *through("r", V, ("u", "7")), (("u", "7"), ("u", "6")),
                        (("u", "6"), ("c", "1")), (("c", "2"), G)])
    put(engine, p2=1)
    go(engine, .3)
    assert reads(engine, 3) == "0", "it waits"
    put(engine, p2=0)
    put(engine, p2=1)
    start = engine.hub._now()
    assert reads(engine, 3) == "1"
    seen = edges(engine, ("u", "3"), .2)
    assert len(seen) == 1 or seen[0][1], seen
    length = seen[-1][0] - start / engine.freq
    assert abs(length / .1 - 1) < .01, length

    # The 556 has two of them, and RESET holds one still.
    one = astable(1000, 10_000, 1e-7, "ic-ne556", trig="6", out="5", reset="4", thres="2", disch="1")
    engine = on(one[0], [*one[1], (V, ("u", "10")), (2, ("u", "8")), (G, ("u", "12"))])
    assert len(edges(engine, ("u", "5"), .02)) > 20 and reads(engine, 9) == "1", "TRIG is LOW"


def test_servo_tester():
    """One half of a 556 starts the other 50 times in a second, and a knob at its CTRL sets how long that one's pulse is.

    No pulse may differ from the others, however rarely the circuit is looked at, or the servo trembles while nobody turns the knob.
    """
    ohms, nano = lambda value: ("resistor", {"ohms": value}), lambda value: ("capacitor-ceramic", {"capacitance": value})
    plus, minus = ("s", "V+"), ("s", "GND")
    parts = {"s": ("dc-supply", {"voltage": 5}), "u": ("ic-ne556", None), "p": ("pot", {"percent": 0}), "m": ("servo", None),
             "a": ohms(270_000), "b": ohms(6800), "c": nano(100), "d": nano(10), "e": ohms(22_000), "f": nano(100), "g": nano(10),
             "h": ohms(1000), "l": ohms(910), "k": ohms(1600)}
    wires = [*((plus, end) for end in (("u", "VCC"), ("p", "VCC"), ("m", "VCC"), ("u", "4"), ("u", "10"))),
             *((minus, end) for end in (("u", "GND"), ("p", "GND"), ("m", "GND"))),
             *through("a", plus, ("u", "1")), *through("b", ("u", "1"), ("u", "2")), (("u", "2"), ("u", "6")), *through("c", ("u", "6"), minus),
             *through("d", ("u", "3"), minus), (("u", "5"), ("u", "8")),
             *through("e", plus, ("u", "13")), (("u", "13"), ("u", "12")), *through("f", ("u", "12"), minus), *through("g", ("u", "11"), minus),
             *through("h", plus, ("u", "11")), *through("l", ("u", "11"), minus), *through("k", ("p", "W"), ("u", "11")), (("u", "9"), ("m", "SIG"))]
    # What ngspice makes of the same circuit, in microseconds: its pulse at four places of the knob
    for percent, width in ((0, 1110.8), (30, 1437.0), (60, 1566.4), (100, 2033.9)):
        for look, longest in ((.0005, 16_000), (.1, 16_000), (.007, 10**9), (.05, 10**9)):
            engine = SimulatorEngine()
            engine.configure_boards({})
            engine.set_live(False)
            engine.LONGEST_LOOK = longest
            for uid, (kind, props) in parts.items():
                engine.add_part(create_part(kind, uid, props))
            engine.set_wires(wires)
            engine.parts["p"].set_prop("percent", percent)
            engine.set_live(True)
            go(engine, .5, max(look, .007))  # until the servo got there
            angle = engine.parts["m"].angle
            seen = edges(engine, ("u", "9"), .2, look)[1:]
            pulses = [(fall - rise) * 1e6 for (rise, up), (fall, _) in zip(seen, seen[1:]) if up]
            turns = [later - rise for (rise, up), _, (later, _) in zip(seen, seen[1:], seen[2:]) if up]
            assert len(pulses) > 7 and all(abs(pulse / width - 1) < .002 for pulse in pulses), (percent, look, width, pulses)
            assert max(pulses) - min(pulses) < .5 and all(abs(turn * 50.85 - 1) < .002 for turn in turns), (percent, look, pulses, turns)
            assert abs(engine.parts["m"].angle - angle) < .1, (percent, look, angle, engine.parts["m"].angle)


def test_comparators():
    for kind, channels in (("ic-lm393", (("1", "3", "2"), ("7", "5", "6"))),
                           ("ic-lm339", (("2", "5", "4"), ("1", "7", "6"), ("14", "9", "8"), ("13", "11", "10")))):
        for out, plus, minus in channels:
            engine = on({"u": (kind, None), "p": ("pot", {"percent": 40}), "q": ("pot", {"percent": 60}), "r": K10},
                        [*power("u"), *power("p"), *power("q"), (("p", "W"), ("u", plus)), (("q", "W"), ("u", minus)),
                         *through("r", V, ("u", out))])
            assert engine.hub.volts(("u", out)) < .05, (kind, out)
            engine.parts["p"].set_prop("percent", 70)
            assert engine.hub.volts(("u", out)) > 4.9, (kind, out)
    alone = on({"u": ("ic-lm393", None)}, [*power("u"), (V, ("u", "3")), (G, ("u", "2")), (("u", "1"), 14)])
    alone.hub.mcu_update(14, mode="in", level=0)
    assert alone.hub.nets[alone.hub.term_net["u", "1"]].loose, "without a pull-up nothing makes it HIGH"
    engine = on({"u": ("ic-lm393", None), "r": K10, "q": ("pot", {"percent": 50})},
                [*power("u"), *power("q"), (9, ("u", "3")), (("q", "W"), ("u", "2")), *through("r", V, ("u", "1"))])
    engine.hub.mcu_update(9, mode="out", level=1, duty=.25, freq=490)
    duty, rate = engine.hub.nets[engine.hub.term_net["u", "1"]].pwm
    assert abs(duty - .25) < .001 and rate == 490, "it passes PWM on"


def test_op_amp():
    ohms = lambda value: ("resistor", {"ohms": value})
    twelve = [(("s", "V+"), ("u", "VCC")), (("s", "GND"), ("u", "GND")), (("s", "GND"), G)]
    supply = {"s": ("dc-supply", {"voltage": 12}), "u": ("ic-lm741", None)}
    def out(engine):
        """Its output a millisecond later, as that moves by half a volt in a microsecond."""
        engine.run_idle(.0005)
        engine.run_idle(.0005)
        return engine.hub.volts(("u", "6"))

    divider = {"a": ohms(9000), "b": ohms(3000)}
    three = [*through("a", ("s", "V+"), ("u", "3")), *through("b", ("u", "3"), G)]  # 3 V at IN+
    follower = on({**supply, **divider, "l": ohms(1000)}, [*twelve, *three, (("u", "2"), ("u", "6")), *through("l", ("u", "6"), G)])
    assert abs(out(follower) - 3) < .001, out(follower)
    amplifier = on({**supply, **divider, "f": ohms(20_000), "g": ohms(10_000)},
                   [*twelve, *three, *through("f", ("u", "6"), ("u", "2")), *through("g", ("u", "2"), G)])
    assert abs(out(amplifier) - 9) < .001, out(amplifier)
    amplifier.parts["f"].set_prop("ohms", 90_000)
    assert abs(out(amplifier) - 11) < .02, "it stops a volt below its supply"
    comparator = on({**supply, **divider, "l": ohms(1000)}, [*twelve, *three, (2, ("u", "2")), *through("l", ("u", "6"), G)])
    assert 10 < out(comparator) < 10.5, "without feedback it compares, and a load takes some of its last volts"
    put(comparator, p2=1)
    assert .8 < out(comparator) < 1
    # Into 100 Ω it gives its 25 mA and no more, where the same follower would hold 3 V.
    weak = on({**supply, **divider, "l": ohms(100)}, [*twelve, *three, (("u", "2"), ("u", "6")), *through("l", ("u", "6"), G)])
    assert 2.2 < out(weak) < 2.6, out(weak)

    # An inverting Schmitt trigger with a capacitor oscillates.
    schmitt = {"a": ohms(10_000), "b": ohms(10_000), "h": ohms(10_000), "r": ohms(10_000), "c": ("capacitor-ceramic", {"capacitance": 1000})}
    engine = on({**supply, **schmitt}, [*twelve, *through("a", ("s", "V+"), ("u", "3")), *through("b", ("u", "3"), G),
                                        *through("h", ("u", "6"), ("u", "3")), *through("r", ("u", "6"), ("u", "2")),
                                        (("u", "2"), ("c", "1")), (("c", "2"), G)])
    now = lambda: engine.hub.volts(("u", "6"))
    turns, before = [], now()
    for _ in range(4000):
        engine.run_idle(.00001)
        if abs(now() - before) > 6:
            before = 11 if now() > 6 else 1
            turns.append(engine.hub._now() / engine.freq)
    # Between 1 V and 11 V out, IN+ sits at (12 + out) / 3, so the capacitor swings from 4.333 V to 7.667 V.
    half = .01 * log((11 - 13 / 3) / (11 - 23 / 3))
    steps = [b - a for a, b in zip(turns, turns[1:])][1:]  # the first one began at 0 V
    assert len(steps) > 2 and all(abs(step / half - 1) < .02 for step in steps), (steps, half)


def test_optocoupler():
    parts = {"u": ("ic-4n35", None), "r": ("resistor", {"ohms": 330}), "p": K10}
    led = [*through("r", 9, ("u", "1")), (("u", "2"), G)]
    engine = on(parts, [*led, *through("p", V, ("u", "5")), (("u", "4"), G)])
    out = lambda pin: engine.hub.volts(("u", pin))
    assert out("5") > 4.9
    put(engine, p9=1)
    assert out("5") < .2 and .01 < engine.hub.part_branches["u"][0].flows[0][0][2] < .013
    engine.hub.mcu_update(9, mode="out", level=1, duty=.25, freq=980)
    duty, rate = engine.hub.nets[engine.hub.term_net["u", "5"]].pwm
    assert abs(duty - .75) < .001 and rate == 980, "the other side follows the PWM, upside down"
    engine = on(parts, [*led, (V, ("u", "5")), *through("p", ("u", "4"), G)])
    assert out("4") < .1
    put(engine, p9=1)
    assert out("4") > 4.8, "the same transistor in the upper place"

    # Nothing joins the two sides, so the second one may have a supply and a ground of its own.
    engine = on({**parts, "s": ("dc-supply", {"voltage": 12})}, [*led, *through("p", ("s", "V+"), ("u", "5")), (("u", "4"), ("s", "GND"))])
    assert abs(engine.hub.volts(("u", "5")) - 12) < .1
    put(engine, p9=1)
    assert engine.hub.volts(("u", "5")) < .2


def test_motor_driver():
    engine = on({"u": ("ic-l293d", None), "s": ("dc-supply", {"voltage": 9})},
                [*power("u"), (("s", "V+"), ("u", "VCC2")), (("s", "GND"), ("u", "13")), (9, ("u", "1")), (2, ("u", "2")), (3, ("u", "7"))])
    out = lambda: [round(engine.hub.volts(("u", pin)), 2) for pin in ("3", "6")]
    loose = lambda pin: engine.hub.nets[engine.hub.term_net["u", pin]].loose is not None
    assert loose("3") and loose("6"), "off without its enable pin"
    put(engine, p9=1, p2=1)
    # Its upper transistor keeps 1.4 V at 0.6 A and its lower one 1.2 V, so a motor gets that much less.
    load = lambda ohms: engine.set_wires([*engine.wires[:wired], *through("l", ("u", "3"), ("u", "6"))]) or engine.parts["l"].set_prop("ohms", ohms)
    wired = len(engine.wires)
    engine.add_part(create_part("resistor", "l", {"ohms": 100, "watts": 50}))
    load(100)
    assert 7.9 < out()[0] < 8.1 and .7 < out()[1] < .85, out()
    load((9 - 2.6) / .6)
    assert abs(out()[0] - 7.6) < .12 and abs(out()[1] - 1.2) < .12, out()
    load(100)
    put(engine, p2=0, p3=1)
    assert out()[1] > 7.9 and out()[0] < .9, "backward"
    engine.hub.mcu_update(9, mode="out", level=1, duty=.5, freq=490)
    amps = engine.hub.part_branches["l"][0].means[1]
    assert abs(amps + .5 * .0725) < .001, (amps, "PWM at its enable pin sets the speed")


def test_port_expander():
    from sim.pinhub import I2CBus
    engine = on({"u": ("ic-pcf8574", None), "b": ("button", None), "l": ("led", None), "r": R220, "i": K10},
                [*power("u"), (V, ("u", "1")), (G, ("u", "2")), (V, ("u", "3")), (18, ("u", "SDA")), (19, ("u", "SCL")),
                 (("u", "4"), ("b", "P")), (("b", "C"), G), *through("r", V, ("l", "A")), (("l", "K"), ("u", "5")),
                 *through("i", V, ("u", "13"))])
    chip = engine.parts["u"]
    assert chip.i2c_address == 0x25
    bus = I2CBus()
    bus.attach(chip.i2c_address, chip)

    def talk(byte=None):
        assert bus.write_address(chip.i2c_address << 1 | (byte is None))
        found = bus.read_byte(False)[0] if byte is None else bus.write_byte(byte)
        bus.stop()
        return found

    assert talk() == 0xFF and engine.parts["l"].brightness == 0 and reads(engine, 13) == "1"
    talk(0b11111101)
    assert engine.parts["l"].brightness > .8, "a 0 lights the LED"
    engine.parts["b"].set_pressed(True)
    assert reads(engine, 13) == "0", "INT says that an input changed"
    assert talk() == 0b11111100 and reads(engine, 13) == "1"


def test_with_a_sketch():
    """An Uno talks to the port expander over Wire, and measures a 555 of 687 Hz that runs beside it."""
    engine = bench({"u": ("ic-pcf8574", None), "b": ("button", None), "l": ("led", None), "r": R220, "t": ("ic-ne555", None),
                    "x": ("resistor", {"ohms": 1000}), "y": K10, "c": ("capacitor-ceramic", {"capacitance": 100})},
                   [*power("u"), (V, ("u", "1")), (G, ("u", "2")), (V, ("u", "3")), (18, ("u", "SDA")), (19, ("u", "SCL")),
                    (("u", "4"), ("b", "P")), (("b", "C"), G), *through("r", V, ("l", "A")), (("l", "K"), ("u", "5")),
                    *power("t"), (("t", "4"), V), *through("x", V, ("t", "7")), *through("y", ("t", "7"), ("t", "6")),
                    (("t", "6"), ("t", "2")), (("t", "2"), ("c", "1")), (("c", "2"), G), (("t", "3"), 8)])
    engine.load_firmware(HERE / "sketches" / "chips.hex")
    run(engine, .2)
    engine.parts["b"].set_pressed(True)
    run(engine, .2)
    lines = [line.split() for line in bytes(engine.serial).decode().splitlines()[1:-1]]
    assert len(lines) > 8 and {error for error, *_ in lines} == {"0"}, lines
    assert {seen for _, seen, *_ in lines[:3]} <= {"11111101", "11111111"}, lines[:3]
    assert {seen for _, seen, *_ in lines[-3:]} == {"11111100", "11111110"}, lines[-3:]
    high, low = ([int(line[at]) for line in lines[2:]] for at in (2, 3))
    assert all(abs(one - 762) < 30 for one in high) and all(abs(one - 693) < 30 for one in low), (high, low)


def test_regulators():
    for kind, given, dropout, burns in (("lm7805", 5.0, 2.0, 50), ("ld1117v33", 3.3, 1.1, 24)):
        engine = on({"s": ("dc-supply", {"voltage": 9}), "u": (kind, None), "r": ("resistor", {"ohms": 100, "watts": 5.0})},
                    [(("s", "V+"), ("u", "VCC")), (("s", "GND"), ("u", "GND")), (("s", "GND"), G), *through("r", ("u", "V+"), G)])
        out = lambda: engine.hub.volts(("u", "V+"))
        assert out() == given and abs(engine.parts["u"].amps - given / 100) < 1e-6
        engine.measure()
        assert abs(engine.measure().part("s").amps - given / 100 - .005) < 1e-4, "what goes in comes out"
        engine.parts["s"].set_prop("voltage", 4)
        assert abs(out() - min(given, 4 - dropout)) < .01, "too little to work with"
        engine.parts["s"].set_prop("voltage", burns)
        engine.refresh_power()
        for _ in range(60):
            engine.advance_stress(.1)
        assert engine.parts["u"].broken and not out()
    # A board runs from it, and too much heat makes it rest.
    engine = bench({"s": ("dc-supply", {"voltage": 9}), "u": ("lm7805", None), "r": ("resistor", {"ohms": 10, "watts": 50.0})},
                   [(("s", "V+"), ("u", "VCC")), (("s", "GND"), ("u", "GND")), (("u", "V+"), V), (("u", "GND"), G)])
    engine.set_usb_power(())
    assert engine.board_power[MCU].ready and engine.board_power[MCU].source == "5V", engine.board_power
    hot = on({"s": ("dc-supply", {"voltage": 12}), "u": ("lm7805", None), "r": ("resistor", {"ohms": 10, "watts": 50.0})},
             [(("s", "V+"), ("u", "VCC")), (("s", "GND"), ("u", "GND")), *through("r", ("u", "V+"), ("s", "GND"))])
    assert hot.parts["u"].is_on
    rested = []
    for _ in range(400):
        hot.run_idle(.01)
        rested.append(hot.parts["u"].resting)
    assert True in rested and not hot.parts["u"].broken, hot.parts["u"].celsius


TESTS = {name.removeprefix("test_"): test for name, test in list(globals().items()) if name.startswith("test_") and callable(test)}


def main() -> int:
    failed = 0
    for name in sys.argv[1:] or TESTS:
        try:
            TESTS[name]()
        except Exception as error:  # noqa: BLE001 - every chip gets its turn
            import traceback
            failed += 1
            print(f"  FAIL  {name}  {error!r}")
            print("        " + "".join(traceback.format_tb(error.__traceback__)[-1:]).strip().replace("\n", "\n        "))
        else:
            print(f"  ok    {name}")
    print(f"\n{len(sys.argv[1:] or TESTS) - failed} passed, {failed} failed")
    return failed > 0


if __name__ == "__main__":
    raise SystemExit(main())
