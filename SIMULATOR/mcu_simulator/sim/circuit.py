"""Small circuits solved at once: what hangs on a supply (`sim/dc_load.py`), and the currents of a meter (`sim/metering.py`).

`sim/pinhub.py` and `sim/transient.py` use the equations of `sim/solver/core.py` directly, and so does `solve` here.
"""

from math import exp, log

from .solver import core as solver
from .solver import laws

LED_DROP = 2.0
LEAK_SIEMENS = 1e-12  # keeps a node that nothing holds solvable


def on_grid(value: float, step: float = .02) -> float:
    """The nearest of the values that lie this far apart. Loads that come back then find what was solved for them before."""
    return value and exp(round(log(value) / step) * step)


def solve(size, branches, loads=(), *, core=None):
    """Solve ``size`` unknown nodes. Returns their voltages, and the voltage and current of every branch.

    A branch is (row, volts, other row, other volts, siemens, drop). Each end lies ``volts`` above the unknown node ``row``,
    or above ground when the row is None. ``drop`` is below zero for a battery, above it for a diode that loses so much, or a
    law of `sim/solver/laws.py`. A load is (row, siemens, volts), a resistor to a fixed voltage. Whoever solves a circuit of
    the same shape again (see `shape`) gives back the ``core`` that came as the last answer.
    """
    found = []
    for _, _, _, _, siemens, drop in branches:
        law = drop if isinstance(drop, laws.Law) else laws.simple_diode(drop, 1 / siemens) if drop > 0 else None
        found.append((law.kind, law.numbers) if law is not None else (solver.LINEAR, (siemens, drop)))
    if core is None:
        core = solver.Core(size, 2 * len(branches), [(a, 2 * index, b, 2 * index + 1, kind, -1, numbers) for index, ((a, _, b, *_), (
            kind, numbers)) in enumerate(zip(branches, found))], loads)
    else:
        for index, (kind, numbers) in enumerate(found):
            if kind == solver.LINEAR:
                core.resist(index, *numbers)
                continue
            for at, number in enumerate(numbers):
                core.number(index, at, number)
    for index, (_, volts_a, _, volts_b, _, _) in enumerate(branches):
        core.level[2 * index], core.level[2 * index + 1] = volts_a, volts_b
    core.settle(True)
    return list(core.nodes[:size]), list(core.volts[:core.count]), list(core.amps[:core.count]), core


def shape(size, branches) -> tuple:
    """What two circuits have in common that can share a ``core``: which nodes each branch joins, and its kind."""
    return size, tuple([(a, b, drop.kind if isinstance(drop, laws.Law) else drop > 0) for a, _, b, _, _, drop in branches])


def invert(matrix, last=()):
    """The inverse of such a matrix, for a circuit that is solved many times with other voltages."""
    size = len(matrix)
    rows = [{col: value for col, value in enumerate(row) if value or matrix[col][index]} for index, row in enumerate(matrix)]
    steps = decompose(rows, last)
    columns = []
    for col in range(size):
        pushed = [0.0] * size
        pushed[col] = 1.0
        columns.append(substitute(steps, pushed))
    return [list(row) for row in zip(*columns)]


def decompose(rows, last=()) -> list:
    """Gaussian elimination of a sparse matrix, as steps for `substitute`. ``rows`` holds {column: value} and is used up.

    Every row holds the conductances at one node, so the diagonal is never zero. A node leads to two or three others, also
    in a large circuit. As in SPICE, the node with the fewest neighbors goes first, which keeps nearly every other place in
    the matrix empty, so the work grows with the number of parts and not with its cube. The rows in ``last`` wait for the end.
    """
    steps, waiting = [], [row for row in range(len(rows)) if row not in last]
    ends = sorted(last, reverse=True)
    while waiting or ends:
        if waiting:
            pivot, fewest = 0, len(rows) + 1
            for row in waiting:
                if (count := len(rows[row])) < fewest:
                    pivot, fewest = row, count
                    if count <= 2:  # an end, with itself and one neighbor
                        break
            waiting.remove(pivot)
        else:
            pivot = ends.pop()
        upper = rows[pivot]
        diagonal, lower = upper.pop(pivot), []
        for row in upper:
            other = rows[row]
            if factor := other.pop(pivot) / diagonal:
                lower.append((row, factor))
            for col, value in upper.items():
                other[col] = other.get(col, 0.0) - factor * value
        steps.append((pivot, diagonal, lower, tuple(upper.items())))
    return steps


def substitute(steps, pushed) -> list:
    """The voltages that these currents, one for each node, lead to. ``pushed`` is changed."""
    for pivot, _, lower, _ in steps:
        if amps := pushed[pivot]:
            for row, factor in lower:
                pushed[row] -= factor * amps
    for pivot, diagonal, _, upper in reversed(steps):
        volts = pushed[pivot]
        for col, value in upper:
            volts -= value * pushed[col]
        pushed[pivot] = volts / diagonal
    return pushed
