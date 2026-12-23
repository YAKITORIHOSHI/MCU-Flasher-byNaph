"""Steady-state current drawn by the supported passive loads on a DC supply."""

from collections import defaultdict
from math import sqrt


LED_DROP = 2.0
LED_OHMS = 10.0


def diodes(part):
    if part.KIND == "led":
        return (("A", "K"),)
    if part.KIND == "rgbled":
        if part.props["common"] == "anode":
            return tuple(("COM", channel) for channel in "RGB")
        return tuple((channel, "COM") for channel in "RGB")
    return ()


def diode_resistance(part):
    return LED_OHMS + (220.0 if part.props["protected"] else 0.0)


class DCLoad:
    def __init__(self, supply, parts, nets, *, rail=None):
        positive, ground = rail or (nets.get((supply, "V+")), nets.get((supply, "GND")))
        self.positive, self.ground = positive, ground
        self.short = positive is not None and positive == ground
        branches = []
        neighbors = defaultdict(set)
        for part in parts:
            if part.broken:
                continue
            if part.KIND == "resistor":
                pins, ohms, drop = (("1", "2"),), part.resistance, 0.0
            elif pins := diodes(part):
                # shortcut: a fixed diode drop and slope for LED loads, use SPICE for part-specific curves.
                ohms, drop = diode_resistance(part), LED_DROP
            else:
                continue
            for first, second in pins:
                a, b = nets.get((part.id, first)), nets.get((part.id, second))
                if a is None or b is None or a == b:
                    continue
                branches.append((a, b, 1 / ohms, drop))
                neighbors[a].add(b)
                neighbors[b].add(a)

        reachable = {positive}
        pending = [positive]
        for node in pending:
            for neighbor in neighbors[node] - reachable:
                reachable.add(neighbor)
                pending.append(neighbor)
        self.branches = tuple(branch for branch in branches if ground in reachable and branch[0] in reachable)
        self.nodes = {node: row for row, node in enumerate(sorted(reachable - {positive, ground}))}
        self._sample = (None, None)
        self._linear = None if any(drop for _, _, _, drop in self.branches) else self._solve(1.0)

    def _solve(self, volts):
        if self._sample[0] != volts:
            self._sample = volts, self._solve_at(volts)
        return self._sample[1]

    def node_voltages(self, volts):
        if self._linear is not None:
            return {node: unit * volts for node, unit in self._linear[1].items()}
        solved = self._solve(volts)
        return solved[1] if solved is not None else {}

    def _solve_at(self, volts):
        if not self.branches:
            return 0.0, {}
        nodes = self.nodes
        size = len(nodes)
        conducting = tuple(not drop for _, _, _, drop in self.branches)
        for _ in range(24):
            matrix = [[0.0] * (size + 1) for _ in nodes]
            for (a, b, conductance, drop), on in zip(self.branches, conducting):
                # Small reverse conductance keeps otherwise floating diode islands solvable.
                g, bias = (conductance, drop * conductance) if on else (1e-12, 0.0)
                for other, node, offset in ((b, a, bias), (a, b, -bias)):
                    row = nodes.get(node)
                    if row is None:
                        continue
                    matrix[row][row] += g
                    matrix[row][-1] += offset
                    if other == self.positive:
                        matrix[row][-1] += g * volts
                    elif other in nodes:
                        matrix[row][nodes[other]] -= g

            # Eliminate internal nodes with the supply terminals held at 0 V and the test voltage.
            for col, row in enumerate(matrix):
                if row[col] <= 0:
                    return None
                for lower in matrix[col + 1:]:
                    if lower[col]:
                        factor = lower[col] / row[col]
                        for j in range(col + 1, size + 1):
                            lower[j] -= factor * row[j]
            solution = [0.0] * size
            for i in reversed(range(size)):
                row = matrix[i]
                solution[i] = (row[-1] - sum(row[j] * solution[j] for j in range(i + 1, size))) / row[i]
            voltage = {self.positive: volts, self.ground: 0.0}
            voltage.update((node, solution[i]) for node, i in nodes.items())
            states = tuple(not drop or voltage[a] - voltage[b] > drop + 1e-9 for a, b, _, drop in self.branches)
            if states == conducting:
                amps = sum(
                    (int(a == self.positive) - int(b == self.positive)) * g * (voltage[a] - voltage[b] - drop)
                    for (a, b, g, drop), on in zip(self.branches, states) if on
                )
                return max(0.0, amps), voltage
            conducting = states
        return None

    def limit(self, setpoint, max_amps, max_watts, extra_conductance=0.0):
        if not setpoint:
            return 0.0, 0.0, "CV"
        if self.short:
            return 0.0, max_amps if max_watts else 0.0, "CC" if max_watts else "CP"
        if self._linear is not None:
            conductance = self._linear[0] + extra_conductance
            if conductance <= 0:
                return setpoint, 0.0, "CV"
            cc = max_amps / conductance
            cp = sqrt(max_watts / conductance)
            v, mode = min(((setpoint, "CV"), (cc, "CC"), (cp, "CP")), key=lambda setting: setting[0])
            return v, v * conductance, mode

        def current(volts):
            solved = self._solve(volts)
            return None if solved is None else solved[0] + volts * extra_conductance

        amps = current(setpoint)
        if amps is None or amps <= max_amps and amps * setpoint <= max_watts:
            return setpoint, amps, "CV"
        low, high, actual = 0.0, setpoint, 0.0
        mode = "CC" if amps > max_amps else "CP"
        for _ in range(24):
            volts = (low + high) / 2
            amps = current(volts)
            if amps is None:
                return setpoint, None, "CV"
            if amps <= max_amps and amps * volts <= max_watts:
                low, actual = volts, amps
            else:
                high = volts
                mode = "CC" if amps > max_amps else "CP"
        return low, actual, mode
