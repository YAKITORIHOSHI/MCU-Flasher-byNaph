"""The circuit solver: against another simulator, steady with diodes, and quick enough to run beside the window."""

import json
import random
import sys
from collections import deque
from math import inf
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sim import dc_load
from sim.circuit import solve
from sim.dc_load import DCLoad


def check_reference() -> None:
    """60 random circuits, solved by spice-lite (MIT, Hopexist on GitHub), which the owner asked to compare with.

    A diode there has another curve than the one here, which only knows the 0.7 V that it loses.
    """
    worst = {False: 0.0, True: 0.0}
    for case in json.loads(Path(__file__).with_name("spice_reference.json").read_text(encoding="utf-8")):
        branches = [(a, volts_a, b, volts_b, 1 / ohms, drop) for a, volts_a, b, volts_b, ohms, drop in case["branches"]]
        nodes, *_ = solve(len(case["volts"]), branches)
        diodes = any(branch[-1] for branch in branches)
        worst[diodes] = max(worst[diodes], *(abs(mine - theirs) for mine, theirs in zip(nodes, case["volts"])))
    assert worst[False] < 1e-3 and worst[True] < .2, worst
    print(f"60 circuits agree with spice-lite: {worst[False] * 1000:.1f} mV off with resistors, {worst[True]:.2f} V with diodes")


def _ladder(rng, supply):
    branches = []
    for node in range(rng.randint(1, 6)):
        branches.append((supply, node, 1 / rng.choice([.5, 10, 100, 1000]), rng.choice([0, 0, .7, 2])))
        branches.append((node, None, 1 / rng.choice([1, 10, 470]), rng.choice([0, .7])))
    return branches


def check_steady() -> None:
    """More volts never give less current, also through diodes in series, and also from what an earlier voltage left."""
    rng = random.Random(1)
    for _ in range(150):
        ladder = _ladder(rng, "V")
        size, kept, amps = len(ladder) // 2, None, {}
        steps = [.1 * step for step in range(1, 90)]
        rng.shuffle(steps)
        for volts in steps:
            branches = [(None if a == "V" else a, volts if a == "V" else 0, b, 0, siemens, drop) for a, b, siemens, drop in ladder]
            _, _, flows, kept = solve(size, branches, core=kept)
            amps[volts] = sum(flow for flow, (a, *_) in zip(flows, ladder) if a == "V")
        ordered = [amps[volts] for volts in sorted(steps)]
        assert all(after >= before - 1e-6 for before, after in zip(ordered, ordered[1:])), ladder
    print("More volts never give less current, whatever the diodes did before")


def check_limits() -> None:
    """A supply finds the voltage of its limit in a few tries. It took hundreds, and the window stood still meanwhile."""
    rng, tries, real = random.Random(2), [], dc_load.solve

    def counted(*arguments, **options):
        tries[-1] += 1
        return real(*arguments, **options)

    dc_load.solve = counted
    try:
        for _ in range(400):
            load = DCLoad("supply", (), {})
            load.positive, load.ground = "+", "-"
            ladder = _ladder(rng, "+")
            load.branches = tuple((a, "-" if b is None else b, siemens, drop) for a, b, siemens, drop in ladder)
            load.nodes = {node: node for node in range(len(ladder) // 2)}
            most, amps, watts = rng.choice([5, 9, 12.7, 30]), rng.choice([.02, .5, 2.8, 20]), rng.choice([inf, 3, 300])
            tries.append(0)
            volts = load.limit(most, amps, watts, 0)[0]
            drawn = load._amps_at(volts)
            assert drawn <= amps + 1e-6 and drawn * volts <= watts + 1e-4, (volts, drawn, amps, watts)
            if volts < most - 1e-3:  # a little more would be too much
                more = load._amps_at(volts + 2e-3)
                assert more > amps - 1e-9 or more * (volts + 2e-3) > watts - 1e-9, (volts, more, amps, watts)
    finally:
        dc_load.solve = real
    assert max(tries) <= 40 and sum(tries) / len(tries) < 12, (max(tries), sum(tries) / len(tries))
    print(f"A supply finds its limit in {sum(tries) / len(tries):.0f} tries on average, {max(tries)} at most")


def check_switched_off() -> None:
    """A pin drives nothing while the circuit is off, so what a chip answers at Stop leaves its loose pins alone. With 48 chips Stop took 34 s."""
    from sim.engine import SimulatorEngine
    from sim.parts import create_part
    from sim.pinhub import MCU

    engine = SimulatorEngine()
    engine.add_part(create_part("ic-74hc595", "chip"))
    engine.set_wires([((MCU, "5V"), ("chip", "VCC")), ((MCU, "GND"), ("chip", "GND"))])
    hub, solved = engine.hub, []
    real, hub.recompute = hub.recompute, lambda net, **options: (solved.append(net), real(net, **options))
    for live in (True, False):
        engine.set_live(live)
        solved.clear()
        hub.outputs_changed("chip", ("1", "2"))
        assert bool(solved) is live, (live, len(solved))
    print("A circuit that is off does not solve the outputs of its chips again")


def check_order() -> None:
    """Two nets on the same paths keep their own voltages, from whichever of them the circuit is solved."""
    from sim.engine import SimulatorEngine
    from sim.parts import create_part
    from sim.pinhub import MCU

    engine = SimulatorEngine()
    for part in (create_part("diode", "leaf"), create_part("resistor", "up", {"ohms": 10_000.0}), create_part("resistor", "down", {"ohms": 10_000.0})):
        engine.add_part(part)
    engine.set_wires([((MCU, "5V"), ("up", "1")), (("up", "2"), ("leaf", "A")), (("up", "2"), ("down", "1")), (("down", "2"), (MCU, "GND"))])
    engine.set_live(True)
    hub = engine.hub
    held, leaf = (hub.nets[hub.term_net["leaf", pin]] for pin in "AK")
    seen = []
    for start in (held, leaf, held):
        hub._settle(start, set())
        seen.append((held.loose, leaf.analog, leaf.loose is not None))
        assert seen[-1] == (None, None, True) and abs(held.analog - 2.5) < .01, seen
    print("Two nets on the same paths keep their own voltages")


def check_lately() -> None:
    """A meter shows the average while a pin switches quickly, and the present once that has stopped."""
    from sim.pinhub import METER_WINDOW, Branch

    branch = Branch.__new__(Branch)
    branch.flows, branch.seen, branch._means = [], deque(), None
    for at in range(8):  # 5 us HIGH and 5 us LOW
        branch.record([(1.0, 5.0 * (at % 2), .1 * (at % 2))], None, 80 * at, at % 2)
    amps = lambda now: sum(share * amps for share, _, amps in branch.lately(now))
    assert abs(amps(80 * 7 + 40) - .05) < .001 and amps(80 * 7 + 40_000) == .1, (amps(600), amps(40_560))
    assert 40_560 < METER_WINDOW


if __name__ == "__main__":
    check_reference()
    check_steady()
    check_limits()
    check_switched_off()
    check_order()
    check_lately()
