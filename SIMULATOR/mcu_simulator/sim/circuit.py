"""Nodal analysis: the voltages and currents that Kirchhoff's current law gives a group of joined nets.

Resistors, LEDs and potentiometers conduct between nets. `sim/pinhub.py` asks for the voltage of every net that nothing
drives directly, such as a pull-up, a divider or the lead between a resistor and an LED.
"""

from math import exp, log

LED_DROP = 2.0
LED_OHMS = 10.0
LEAK_SIEMENS = 1e-12  # keeps a node that nothing holds solvable


def on_grid(value: float, step: float = .02) -> float:
    """The nearest of the values that lie this far apart. Loads that come back then find what was solved for them before."""
    return value and exp(round(log(value) / step) * step)


def turned(state, volts, siemens, drop, limit) -> int:
    """How a transistor's path goes on: 0 closed, 1 fully open, so only its own resistance counts, or 2 as far open as
    ``limit``, the most amperes that its control lets through now."""
    if limit <= 1e-12:
        return 2 if state == 1 else 0  # fully open can be too far for a regulator, which then finds its place in between
    if state == 2:
        return 2 if siemens * (volts - drop) > limit else 1
    if volts <= drop - (1e-9 if state else 0.0):
        return 0
    return 2 if siemens * (volts - drop) > limit * (1 + 1e-9) else 1


def solve(size, branches, loads=(), controls=None, *, leak=LEAK_SIEMENS, conducting=None):
    """Solve ``size`` unknown nodes. Returns their voltages, and the voltage and current of every branch.

    A branch is (row, volts, other row, other volts, siemens, drop). Each end lies ``volts`` above the unknown node
    ``row``, or above ground when the row is None. A drop makes it a diode that conducts from the first end to the
    second, and a drop below zero is a battery, which always conducts. A load is (row, siemens, volts), a resistor to a
    fixed voltage. ``controls`` names the paths of transistors: {branch: (other branch, siemens, volts)} lets at most
    siemens · (voltage of the other branch - volts) through. ``conducting`` is a list for which branches are on. What it
    holds is tried first, so whoever solves nearly the same circuit again keeps it, and it holds the answer afterwards.
    """
    controls = controls or {}
    # shortcut: a diode is a fixed drop and a slope, use SPICE models for part-specific curves.
    base, rest = [{row: leak} for row in range(size)], [0.0] * size
    for row, siemens, volts in loads:
        base[row][row] += siemens
        rest[row] += siemens * volts
    # The nodes around a transistor's control go last and in their own order. Everything before them only has resistors.
    last = {row for index, (other, *_) in controls.items() for branch in (branches[index], branches[other])
            for row in (branch[0], branch[2]) if row is not None}
    kept = conducting
    conducting = list(kept) if kept else [0 if index in controls else drop <= 0 for index, (*_, drop) in enumerate(branches)]
    for attempt in range(80):
        matrix, pushed = [row.copy() for row in base], rest[:]
        for index, ((a, volts_a, b, volts_b, siemens, drop), on) in enumerate(zip(branches, conducting)):
            if not on:
                continue
            if on == 2 and index in controls:
                other, siemens, volts = controls[index]
                c, volts_c, d, volts_d, _, _ = branches[other]
                for row, sign in ((a, 1), (b, -1)):
                    if row is not None:
                        pushed[row] -= sign * siemens * (volts_c - volts_d - volts)
                        for col, value in ((c, sign * siemens), (d, -sign * siemens)):
                            if col is not None:
                                matrix[row][col] = matrix[row].get(col, 0.0) + value
                                matrix[col].setdefault(row, 0.0)  # `decompose` finds a column by its row
                continue
            push = siemens * (volts_a - volts_b - drop)
            if a is not None:
                matrix[a][a] += siemens
                pushed[a] -= push
                if b is not None:
                    matrix[a][b] = matrix[a].get(b, 0.0) - siemens
            if b is not None:
                matrix[b][b] += siemens
                pushed[b] += push
                if a is not None:
                    matrix[b][a] = matrix[b].get(a, 0.0) - siemens
        nodes = substitute(decompose(matrix, last), pushed)
        across = [volts_a + (0.0 if a is None else nodes[a]) - volts_b - (0.0 if b is None else nodes[b])
                  for a, volts_a, b, volts_b, _, _ in branches]
        # A diode that conducts next to nothing goes on. Otherwise two in a row, with nothing between them, take turns forever.
        wanted = [branch[5] <= 0 or volts > branch[5] + (-1e-9 if on else 1e-9) for branch, volts, on in zip(branches, across, conducting)]
        for index, (other, siemens, volts) in controls.items():
            wanted[index] = turned(conducting[index], across[index], *branches[index][4:], siemens * (across[other] - volts))
        if wanted == conducting:
            break
        if attempt < 12:
            conducting = wanted
        else:  # diodes that wait for each other settle when they switch one at a time
            turn = next(index for index, on in enumerate(wanted) if on != conducting[index])
            conducting[turn] = wanted[turn]
    if kept is not None:
        kept[:] = conducting
    amps = [siemens * (volts - drop) if on else 0.0
            for (*_, siemens, drop), volts, on in zip(branches, across, conducting)]
    for index, (other, siemens, volts) in controls.items():
        if conducting[index] == 2:
            amps[index] = siemens * (across[other] - volts)
    return nodes, across, amps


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
