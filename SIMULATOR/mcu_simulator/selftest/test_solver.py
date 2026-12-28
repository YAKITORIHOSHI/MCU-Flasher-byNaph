"""The circuit solver: against another simulator, steady with diodes, and quick enough to run beside the window."""

import json
import random
import sys
from math import inf
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sim import dc_load
from sim.circuit import solve
from sim.dc_load import DCLoad


def check_reference() -> None:
    """60 random circuits, solved by spice-lite (MIT, Hopexist on GitHub), which the owner asked to compare with.

    A diode there follows its real curve, so its drop differs a little from the fixed 0.7 V here.
    """
    worst = {False: 0.0, True: 0.0}
    for case in json.loads(Path(__file__).with_name("spice_reference.json").read_text(encoding="utf-8")):
        branches = [(a, volts_a, b, volts_b, 1 / ohms, drop) for a, volts_a, b, volts_b, ohms, drop in case["branches"]]
        nodes, *_ = solve(len(case["volts"]), branches, leak=1e-12)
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
        size, kept, amps = len(ladder) // 2, [], {}
        steps = [.1 * step for step in range(1, 90)]
        rng.shuffle(steps)
        for volts in steps:
            branches = [(None if a == "V" else a, volts if a == "V" else 0, b, 0, siemens, drop) for a, b, siemens, drop in ladder]
            flows = solve(size, branches, conducting=kept)[2]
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


if __name__ == "__main__":
    check_reference()
    check_steady()
    check_limits()
