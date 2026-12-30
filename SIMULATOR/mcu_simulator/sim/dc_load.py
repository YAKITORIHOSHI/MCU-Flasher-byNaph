"""Steady-state current drawn by the supported passive loads on a DC supply."""

from collections import defaultdict
from functools import cached_property
from math import hypot, inf, sqrt, tau

from .circuit import shape, solve
from .solver import core as solver
from .solver import laws


MOST_KNOWN = 64  # circuits that a supply remembers


def _steady(part, index, law, hertz):
    """What such a path is to a supply once nothing moves any more, or on alternating current: (ohms, volts that it takes away), or
    None for no load."""
    if law.kind == solver.BASE:
        return 1.0, laws.base_alone(part.conductors()[part.conductors()[index][4]][3], joined=False)
    if law.kind in (solver.BIPOLAR, solver.MOSFET, solver.REGULATOR, solver.LIGHT):
        # As far open as it was last. The supply looks again when that changes.
        return (1 / part.lets_through, 0.0) if index == getattr(part, "LOAD", None) and part.lets_through else None
    if law.kind == solver.COIL:
        henries, ohms = law.numbers
        return hypot(ohms, tau * hertz * henries), 0.0
    if law.kind == solver.MOTOR:
        return law.numbers[0], laws.plain(law.numbers[0], part.told)
    return None


class DCLoad:
    def __init__(self, supply, parts, nets, *, rail=None, behind=(), cores=None, hertz=0.0):
        self._cores = {} if cores is None else cores  # the equations of circuits like this one, which its supply keeps
        positive, ground = rail or (nets.get((supply, "V+")), nets.get((supply, "GND")))
        self.positive, self.ground = positive, ground
        self.short = positive is not None and positive == ground
        branches = []
        neighbors = defaultdict(set)
        for part in parts:
            for index, (first, second, ohms, drop, *_) in enumerate(() if part.broken else part.conductors()):
                a, b = (nets.get((part.id, pin if pin not in part.INNER else part.tied(pin) or pin)) for pin in (first, second))
                on = part.switches.get(index, 1)
                if a is None or b is None or a == b or not on:
                    continue
                if isinstance(drop, laws.Law) and drop.kind != solver.DIODE:
                    if (found := _steady(part, index, drop, hertz)) is None:
                        continue
                    ohms, drop = found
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

    @cached_property
    def _linear(self):
        """The conductance of a circuit without diodes, or None."""
        return None if any(drop for _, _, _, drop in self.branches) else self._amps_at(1.0)

    def _amps_at(self, volts):
        if volts not in self._samples:
            end = lambda node: (self.nodes.get(node), volts if node == self.positive else 0.0)
            size, branches = len(self.nodes), [(*end(a), *end(b), siemens, drop) for a, b, siemens, drop in self.branches]
            like = shape(size, branches)
            _, _, amps, core = solve(size, branches, core=self._cores.pop(like, None))
            if len(self._cores) >= MOST_KNOWN:
                del self._cores[next(iter(self._cores))]
            self._cores[like] = core
            self._samples[volts] = max(0.0, sum(((a == self.positive) - (b == self.positive)) * flow
                                                for (a, b, *_), flow in zip(self.branches, amps)))
        return self._samples[volts]

    def among(self, known: dict) -> "DCLoad":
        """This circuit, or the same one from before with what it worked out. Loads come and go, so a few are kept."""
        key = self.positive, self.ground, self.branches
        if (found := known.get(key)) is None:
            if len(known) >= MOST_KNOWN:
                del known[next(iter(known))]
            found = known[key] = self
        return found

    def most_volts(self, volts, max_amps) -> float:
        """The highest voltage up to this one at which the circuit takes no more than these amperes. It takes less from less."""
        return self.limit(volts, max_amps, inf)[0]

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
        wanted, mode = amps, "CC" if amps > max_amps else "CP"

        def excess(volts, amps):
            """By how much it is over a limit, as a share of that limit."""
            return max(amps / max_amps if max_amps else inf if amps else 0.0, amps * volts / max_watts if max_watts else inf if amps else 0.0) - 1

        # More volts drive more current, along a line that only bends where a diode starts to conduct. So the straight way
        # between a point below the limit and one above it soon hits it, where halving the distance took 24 solved circuits.
        low, high, actual = 0.0, setpoint, 0.0
        under, over, before = -1.0, excess(setpoint, amps), 0
        for _ in range(24):
            volts = high - (high - low) * over / (over - under) if over < inf else (low + high) / 2
            amps = current(volts)
            if (much := excess(volts, amps)) <= 0:
                low, actual, under = volts, amps, much
                over = over / 2 if before < 0 else over  # an end that stays where it is must not hold the other back
                before = -1
            else:
                high, over, mode = volts, much, "CC" if amps > max_amps else "CP"
                under = under / 2 if before > 0 else under
                before = 1
            if -1e-7 < much <= 0 or high - low < 1e-7 * setpoint:
                break
        return low, actual, mode, wanted
