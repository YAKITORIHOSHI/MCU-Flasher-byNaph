"""Steady-state current drawn by the supported passive loads on a DC supply."""

from collections import defaultdict
from functools import cached_property
from math import inf, sqrt

from .circuit import solve


MOST_KNOWN = 64  # circuits that a supply remembers


class DCLoad:
    def __init__(self, supply, parts, nets, *, rail=None, behind=()):
        positive, ground = rail or (nets.get((supply, "V+")), nets.get((supply, "GND")))
        self.positive, self.ground = positive, ground
        self.short = positive is not None and positive == ground
        branches = []
        neighbors = defaultdict(set)
        for part in parts:
            for index, (first, second, ohms, drop, *control) in enumerate(() if part.broken or part.STORES and not part.KEEPS else part.conductors()):
                a, b, on = nets.get((part.id, first)), nets.get((part.id, second)), part.switches.get(index, 1)
                if a is None or b is None or a == b or not on:
                    continue
                if control:  # as far open as it was last. The supply looks again when that changes
                    if not (siemens := part.lets_through):
                        continue
                    ohms, drop = 1 / siemens, 0.0
                branches.append((a, b, (on[0] if isinstance(on, tuple) else 1) / ohms, drop))
                neighbors[a].add(b)
                neighbors[b].add(a)

        for a, b, siemens in behind:  # boards and modules that this supply feeds through other parts
            branches.append((a, b, siemens, 0.0))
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
        self._samples = {}
        self._conducting = []

    @cached_property
    def _linear(self):
        """The conductance of a circuit without diodes, or None."""
        return None if any(drop for _, _, _, drop in self.branches) else self._amps_at(1.0)

    def _amps_at(self, volts):
        if volts not in self._samples:
            end = lambda node: (self.nodes.get(node), volts if node == self.positive else 0.0)
            _, _, amps = solve(len(self.nodes), [(*end(a), *end(b), siemens, drop) for a, b, siemens, drop in self.branches],
                               conducting=self._conducting)
            self._samples[volts] = max(0.0, sum(((a == self.positive) - (b == self.positive)) * flow
                                                for (a, b, *_), flow in zip(self.branches, amps)))
        return self._samples[volts]

    def among(self, known: dict) -> "DCLoad":
        """This circuit, or the same one from before with what it worked out. Loads come and go, so a few are kept."""
        key = self.positive, self.ground, self.branches
        if (found := known.get(key)) is None:
            last = next(reversed(known.values()), None)
            if last is not None and [branch[::3] for branch in last.branches] == [branch[::3] for branch in self.branches]:
                self._conducting = last._conducting[:]  # other resistances seldom turn a diode around
            if len(known) >= MOST_KNOWN:
                del known[next(iter(known))]
            found = known[key] = self
        return found

    def fits(self, volts, max_amps) -> bool:
        """Whether the circuit takes no more than this at any voltage up to here. A smaller voltage drives less."""
        return not self.short and self._amps_at(volts) <= max_amps

    def limit(self, setpoint, max_amps, max_watts, extra_conductance=0.0):
        """The voltage, the current and what limits them, and the current that the circuit would take without a limit."""
        if not setpoint:
            return 0.0, 0.0, "CV", 0.0
        if self.short:
            return 0.0, max_amps if max_watts else 0.0, "CC" if max_watts else "CP", inf
        if self._linear is not None:
            conductance = self._linear + extra_conductance
            if conductance <= 0:
                return setpoint, 0.0, "CV", 0.0
            cc = max_amps / conductance
            cp = sqrt(max_watts / conductance)
            v, mode = min(((setpoint, "CV"), (cc, "CC"), (cp, "CP")), key=lambda setting: setting[0])
            return v, v * conductance, mode, setpoint * conductance

        def current(volts):
            return self._amps_at(volts) + volts * extra_conductance

        amps = current(setpoint)
        if amps <= max_amps and amps * setpoint <= max_watts:
            return setpoint, amps, "CV", amps
        low, high, actual, wanted = 0.0, setpoint, 0.0, amps
        mode = "CC" if amps > max_amps else "CP"
        for _ in range(24):
            volts = (low + high) / 2
            amps = current(volts)
            if amps <= max_amps and amps * volts <= max_watts:
                low, actual = volts, amps
            else:
                high = volts
                mode = "CC" if amps > max_amps else "CP"
        return low, actual, mode, wanted
