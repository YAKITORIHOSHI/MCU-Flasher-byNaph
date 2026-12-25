"""Nodal analysis: the voltages and currents that Kirchhoff's current law gives a group of joined nets.

Resistors, LEDs and potentiometers conduct between nets. `sim/pinhub.py` asks for the voltage of every net that nothing
drives directly, such as a pull-up, a divider or the lead between a resistor and an LED.
"""

LED_DROP = 2.0
LED_OHMS = 10.0
LEAK_SIEMENS = 1e-12  # keeps a node that nothing holds solvable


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


def solve(size, branches, loads=(), controls=None, *, leak=LEAK_SIEMENS):
    """Solve ``size`` unknown nodes. Returns their voltages, and the voltage and current of every branch.

    A branch is (row, volts, other row, other volts, siemens, drop). Each end lies ``volts`` above the unknown node
    ``row``, or above ground when the row is None. A drop makes it a diode that conducts from the first end to the
    second, and a drop below zero is a battery, which always conducts. A load is (row, siemens, volts), a resistor to a
    fixed voltage. ``controls`` names the paths of transistors: {branch: (other branch, siemens, volts)} lets at most
    siemens · (voltage of the other branch - volts) through.
    """
    controls = controls or {}
    # shortcut: a diode is a fixed drop and a slope, use SPICE models for part-specific curves.
    base = [[0.0] * (size + 1) for _ in range(size)]
    for row in range(size):
        base[row][row] = leak
    for row, siemens, volts in loads:
        base[row][row] += siemens
        base[row][size] += siemens * volts
    conducting = [0 if index in controls else drop <= 0 for index, (*_, drop) in enumerate(branches)]
    for attempt in range(80):
        matrix = [row[:] for row in base]
        for index, ((a, volts_a, b, volts_b, siemens, drop), on) in enumerate(zip(branches, conducting)):
            if not on:
                continue
            if on == 2 and index in controls:
                other, siemens, volts = controls[index]
                c, volts_c, d, volts_d, _, _ = branches[other]
                for row, sign in ((a, 1), (b, -1)):
                    if row is not None:
                        matrix[row][size] -= sign * siemens * (volts_c - volts_d - volts)
                        if c is not None:
                            matrix[row][c] += sign * siemens
                        if d is not None:
                            matrix[row][d] -= sign * siemens
                continue
            push = siemens * (volts_a - volts_b - drop)
            if a is not None:
                matrix[a][a] += siemens
                matrix[a][size] -= push
                if b is not None:
                    matrix[a][b] -= siemens
            if b is not None:
                matrix[b][b] += siemens
                matrix[b][size] += push
                if a is not None:
                    matrix[b][a] -= siemens
        nodes = _eliminate(matrix, size)
        across = [volts_a + (0.0 if a is None else nodes[a]) - volts_b - (0.0 if b is None else nodes[b])
                  for a, volts_a, b, volts_b, _, _ in branches]
        wanted = [branch[5] <= 0 or volts > branch[5] + 1e-9 for branch, volts in zip(branches, across)]
        for index, (other, siemens, volts) in controls.items():
            wanted[index] = turned(conducting[index], across[index], *branches[index][4:], siemens * (across[other] - volts))
        if wanted == conducting:
            break
        if attempt < 12:
            conducting = wanted
        else:  # diodes that wait for each other settle when they switch one at a time
            turn = next(index for index, on in enumerate(wanted) if on != conducting[index])
            conducting[turn] = wanted[turn]
    amps = [siemens * (volts - drop) if on else 0.0
            for (*_, siemens, drop), volts, on in zip(branches, across, conducting)]
    for index, (other, siemens, volts) in controls.items():
        if conducting[index] == 2:
            amps[index] = siemens * (across[other] - volts)
    return nodes, across, amps


def invert(matrix):
    """The inverse of such a matrix, for a circuit that is solved many times with other voltages."""
    size = len(matrix)
    columns = [_eliminate([[*row, float(index == col)] for index, row in enumerate(matrix)], size) for col in range(size)]
    return [list(row) for row in zip(*columns)]


def _eliminate(matrix, size):
    """Gaussian elimination. Every row holds the conductances at one node, so the diagonal is never zero."""
    for col, row in enumerate(matrix):
        for lower in matrix[col + 1:]:
            if lower[col]:
                factor = lower[col] / row[col]
                for j in range(col + 1, size + 1):
                    lower[j] -= factor * row[j]
    nodes = [0.0] * size
    for i in reversed(range(size)):
        row = matrix[i]
        nodes[i] = (row[size] - sum(row[j] * nodes[j] for j in range(i + 1, size))) / row[i]
    return nodes
