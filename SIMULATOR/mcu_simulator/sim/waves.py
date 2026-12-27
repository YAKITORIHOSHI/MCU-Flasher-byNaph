"""An AC supply in a circuit that came to rest. Each cycle is like the last one then, so it is not worked out again.

A rectifier, its smoothing capacitor and what runs from them cost thousands of solved steps in a second of the circuit, and
all of them only repeat the cycle before. `Wave` keeps what every step of a cycle led to. Once a few cycles in a row were
alike, it puts the kept steps back on the nets, until anything else changes the same part of the circuit.
"""

from .transient import CLOCK_HZ, SHORT_PHASE

ALIKE_VOLTS = 1e-3  # between a net and the same one in the kept cycle. Its steps can be one clock cycle longer
ALIKE_CHARGE = 2e-5  # the same for a capacitor, in volts. It drifts for a long time when it is large
ALIKE_CYCLES = 4  # in a row before the kept cycle goes on by itself. More of them notice a slower drift
IDLE_AMPS = 1e-9
_DRIVEN = ("source", "high", "ref", "phase", "nominal")
_SEEN = ("level", "pwm", "analog", "rail_voltage", "strength", "shorted", "passive", "loose")


class Wave:
    def __init__(self, hub, supply, phases):
        self.hub, self.supply, self.phases = hub, supply, phases
        self.gives = None  # the voltages and the frequency that the kept cycle belongs to
        self.steps = [None] * phases  # for each step: what is on the nets, and the state of each group with a capacitor
        self.alike = 0  # steps in a row that were like the kept ones
        self.works = None  # what the present step works out: [(nets, branches), ...]
        self.branches = frozenset()
        self.lights = ()
        self.at = 0

    @property
    def repeats(self) -> bool:
        return self.alike >= ALIKE_CYCLES * self.phases

    def step(self) -> None:
        """Bring the circuit to the supply's present step."""
        gives = self.supply.levels, self.supply.props["frequency"]
        if gives != self.gives:
            self.disturb()
            self.gives = gives
        if self.repeats:
            self._repeat()
        else:
            self._work()

    def disturb(self) -> None:
        """Something else changed this part of the circuit. Go on from the last step, and work out what follows."""
        if self.repeats:
            for group, _ in self.steps[self.supply.phase][1]:
                group.still, group.time = False, self.at
        self.alike = 0

    def _work(self) -> None:
        hub, supply = self.hub, self.supply
        self.works = []
        try:
            hub.outputs_changed(supply.id, ("V~",))
        finally:
            works, self.works = self.works, None
        branches = frozenset(branch for _, branches in works for branch in branches)
        nets = dict.fromkeys((hub.nets[hub.term_net[supply.id, "V~"]], *(net for nets, _ in works for net in nets)))
        groups = {hub._charging[branch] for branch in branches if branch in hub._charging}
        step = [(net, tuple(getattr(net, name) for name in _DRIVEN), tuple(getattr(net, name) for name in _SEEN))
                for net in nets], [(group, group.state()) for group in groups]
        if branches != self.branches:
            self.branches, self.alike = branches, 0
        steady = not hub._watching and not any(group.period for group in groups) and (
            not groups or CLOCK_HZ < SHORT_PHASE * self.phases * self.gives[1])
        if not steady or not self._is_alike(step):
            self.alike, self.steps[supply.phase] = 0, step
            return
        self.alike += 1
        if self.repeats:
            self.lights = [(branch, *hub.light_supply(branches)) for _, branches in works for branch in branches if branch.drop]

    def _is_alike(self, step) -> bool:
        if (kept := self.steps[self.supply.phase]) is None or len(kept[0]) != len(step[0]) or len(kept[1]) != len(step[1]):
            return False
        for (net, driven, seen), (old_net, old_driven, old_seen) in zip(step[0], kept[0]):
            if net is not old_net or driven != old_driven or seen[3:] != old_seen[3:]:
                return False
            if (seen[0] != old_seen[0] or abs((seen[2] or 0.0) - (old_seen[2] or 0.0)) > ALIKE_VOLTS) and self._carries(net):
                return False
        old = dict(kept[1])
        return all(group in old and all(
            abs(now[store.KEEPS] - before[store.KEEPS]) < ALIKE_CHARGE + 3 * abs(now[1 - store.KEEPS]) / (CLOCK_HZ * store.size)
            for store, now, before in zip(group.stores, state[-1], old[group][-1])) for group, state in step[1])

    def _carries(self, net) -> bool:
        """Whether current flows here. An end that hangs behind an open button takes any voltage, another in each cycle."""
        return any(net in (branch.a, branch.b) and branch.peak(lambda volts, amps: abs(amps)) > IDLE_AMPS for branch in self.branches)

    def _repeat(self) -> None:
        hub, phase = self.hub, self.supply.phase
        nets, groups = self.steps[phase]
        self.at = now = hub._now()
        for group, state in groups:
            group.restore(state, now)
        changed = []
        for net, driven, (level, pwm, analog, rail, strength, shorted, passive, loose) in nets:
            net.source, net.high, net.ref, net.phase, net.nominal = driven
            if hub._set(net, level, pwm, analog, rail, strength, shorted, passive, loose):
                changed.append(net)
        for branch, strength, nominal in self.lights:
            branch.part.on_current(branch.pins, branch.flows[phase], strength, nominal, now)
        for net in changed:
            hub._propagate(net)
