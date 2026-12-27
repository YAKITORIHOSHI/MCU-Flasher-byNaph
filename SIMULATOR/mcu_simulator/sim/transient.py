"""Joined nets that hold a capacitor or an inductor. Their voltages follow its charge or its current through time.

Every other circuit settles at once, so `sim/pinhub.py` solves it once per change. A capacitor remembers, so its group is
solved again and again in small steps (backward Euler: during a step a capacitor is a source of its present voltage behind
its own resistance and step / capacitance). The charge that leaves one capacitor arrives in the others exactly, which is
what makes smoothing, voltage doublers and charge pumps come out right. An inductor is the same with its present current.
Both say what they are during a step in ``companion``, and ``take`` what it did to them.
"""

from math import expm1, inf, log

from .circuit import LEAK_SIEMENS, invert, turned

CLOCK_HZ = 16_000_000
FIRST_STEP = 64  # cycles: 4 µs after something switches, then each step is four times as long
LONGEST_STEP = 4096  # 256 µs
MOST_STEPS = 200  # for one advance, however long it waited
# shortcut: PWM above 2 kHz charges capacitors as if it ran at 2 kHz, which keeps the average and shows more ripple.
# Step its real edges if someone measures the ripple of fast PWM.
SHORTEST_PERIOD = CLOCK_HZ // 2000
SHORT_PHASE = 16_000  # cycles, 1 ms. Meters take a step of an AC cycle that is shorter as a whole, once it has passed
MOST_SHAPES = 32  # sets of resistances whose solved steps are kept, because a load often goes back and forth
STILL_VOLTS = 2e-6  # a PWM cycle that ends this close to where it began repeats itself


class Charging:
    def __init__(self, nets, branches):
        self.nets, self.branches = tuple(nets), tuple(branches)
        self.stores = tuple(branch.store for branch in branches if branch.store is not None)
        self.time = 0
        self.still = False
        self.nodes = ()
        self.period = 0  # of the slowest PWM output around it, 0 without one
        self.phase = None  # the step within the cycle of an AC supply
        self._shape = self._volts = None
        self._matrices, self._rests, self._shapes = {}, {}, {}  # the last holds both for the shapes met before
        self._controls = {index: (self.branches.index(branch.control[0]), *branch.control[1:])  # as in `sim/circuit.py::solve`
                          for index, branch in enumerate(branches) if branch.control is not None}
        self._conducting = tuple(0 if branch.control is not None else branch.drop <= 0 for branch in branches)
        self._grown = 0
        self._cycle, self._before = [], None  # the steps of the present PWM cycle, and the charges it began with
        self._wave = []  # the steps since the AC supply's last one, however often someone looked in between
        self._coils = tuple(store for store in self.stores if store.KEEPS)  # those that hold a current, not a voltage
        self.stretch = 1.0  # how much slower than in reality fast PWM goes here
        self._gates = tuple((1, 0) for _ in branches)  # for each branch: how long it is on in each period
        self.due = self.end = None  # when a net gets to the threshold of a part, and that part's terminal

    def wake(self) -> None:
        """Go on from now. Something else drove these nets for a while, and that time must not be caught up with."""
        self._volts = None

    def follow(self, hub, held, now) -> None:
        """Take over what drives the group from now on."""
        held = sorted(held, key=lambda net: net.nid)
        # The current of a coil would swing too far in a cycle that is longer than the real one. Everything here is slower
        # by as much then, so each cycle has its real shape and only the way there takes longer.
        self.stretch = 1.0 if not self._coils else max(
            [1.0, *(pwm[1] * SHORTEST_PERIOD / CLOCK_HZ for pwm in (*(net.pwm for net in held), *(branch.on for branch in self.branches))
                    if isinstance(pwm, tuple) and pwm[1])])
        shape = (tuple((net.nid, net.ref) for net in held), tuple((net.pull_up, net.pull_down) for net in self.nets),
                 tuple(branch.siemens for branch in self.branches), self.stretch)
        volts = (*((net.source, net.high, net.pwm) for net in held), *(branch.on for branch in self.branches))
        phase = next((net.phase for net in held if net.phase is not None), None)
        if self._wave and self.phase is not None:
            self._record(self._wave)
        if shape != self._shape:
            if (known := self._shapes.get(shape)) is None:
                self._arrange(hub, held)
                if len(self._shapes) >= MOST_SHAPES:
                    del self._shapes[next(iter(self._shapes))]
                known = self._shapes[shape] = self._size, self._matrices, self._rests, self._terms, self._base, self._rest, self._last
            self._size, self._matrices, self._rests, self._terms, self._base, self._rest, self._last = known
        elif volts == self._volts:
            self.phase, self._wave = phase, []  # both steps at the top of a wave have the same voltage
            return
        if phase is None or self.phase is None or shape != self._shape:
            self._grown = 0  # an AC supply only moves on a little, so its steps stay long
        self._shape, self._volts, self.phase, self.still, self.time = shape, volts, phase, False, now
        self._cycle, self._before, self.period, self._wave = [], None, 0, []

        def pulse(pwm):
            period = max(SHORTEST_PERIOD, round(CLOCK_HZ / (pwm[1] or 1000)))
            self.period = max(self.period, period)
            return max(1, round(pwm[0] * period)), period

        self._drives = [(source, 0, 0) if pwm is None or not 0 < pwm[0] < 1 else (high, *pulse(pwm))
                        for source, high, pwm in volts[:len(held)]]
        self._gates = tuple(pulse(on) if isinstance(on, tuple) and 0 < on[0] < 1 else (on[0] if isinstance(on, tuple) else on, 0)
                            for on in volts[len(held):])

    def _arrange(self, hub, held) -> None:
        rows, apart, loads = hub.unknowns(self.nets, held)
        index = {net: number for number, net in enumerate(held)}

        def end(net):
            return (rows[net], -1) if net in rows else (apart.get(net.ref), index[net])

        self._size, self._matrices, self._rests = len(rows) + len(apart), {}, {}
        self._terms = [(*end(branch.a), *end(branch.b), branch.drop, branch.store) for branch in self.branches]
        self._base = [LEAK_SIEMENS] * self._size
        self._rest = [0.0] * self._size
        self._last = {row for index, (other, *_) in self._controls.items() for term in (self._terms[index], self._terms[other])
                      for row in (term[0], term[2]) if row is not None}  # as in `sim/circuit.py::solve`
        for row, siemens, volts in loads:
            self._base[row] += siemens
            self._rest[row] += siemens * volts

    def _span(self, step, conducting) -> float:
        """The length of a step for the backward Euler rule. Stretched like this, one capacitor alone comes out exact."""
        if len(self.stores) != 1 or not 0 < step < inf:
            return step
        slow = self._slowness(conducting)
        return slow * expm1(min(step / slow, 30.0))

    def _seconds(self, span) -> float:
        """How long a step of so many cycles is for the stores."""
        return span / (CLOCK_HZ * self.stretch)

    def _slowness(self, conducting) -> float:
        """The time constant of the only capacitor or inductor, in cycles."""
        inverse, _, _ = self._matrices.get((inf, conducting)) or self._matrix(inf, conducting)
        (a, _, b, _, _, store), = (term for term in self._terms if term[5] is not None)
        ohms = sum(sign * inverse[row][col] for row, col, sign in ((a, a, 1), (b, b, 1), (a, b, -1), (b, a, -1))
                   if row is not None and col is not None)
        if store.KEEPS:  # its own resistance was part of what this measured, beside everything else
            around = 1 / max(1e-12, 1 / max(1e-12, ohms) - 1 / store.OHMS)
            return max(1e-9, CLOCK_HZ * self.stretch * store.size / (store.OHMS + around))
        return max(1e-9, CLOCK_HZ * store.size * (store.OHMS + ohms))

    def _matrix(self, step, conducting):
        if len(self._matrices) > 400:
            self._matrices.clear()
        span = self._span(step, conducting)
        limited = [(index, *control) for index, control in self._controls.items() if conducting[index] == 2]
        seconds = self._seconds(span)
        siemens = [0.0 if not on or on == 2 and index in self._controls else branch.siemens if branch.store is None else
                   branch.store.companion(seconds)[0]
                   for index, (branch, on) in enumerate(zip(self.branches, conducting))]
        matrix = [[self._base[row] if row == col else 0.0 for col in range(self._size)] for row in range(self._size)]
        for (a, _, b, *_), value in zip(self._terms, siemens):
            for row, other in ((a, b), (b, a)):
                if row is not None:
                    matrix[row][row] += value
                    if other is not None:
                        matrix[row][other] -= value
        for index, other, value, _ in limited:
            (a, _, b, *_), (c, _, d, *_) = self._terms[index], self._terms[other]
            for row, sign in ((a, value), (b, -value)):
                if row is not None:
                    if c is not None:
                        matrix[row][c] += sign
                    if d is not None:
                        matrix[row][d] -= sign
        found = self._matrices[step, conducting] = invert(matrix, self._last), siemens, span
        return found

    def _sources(self, now) -> list:
        """The voltages that drive the group at this moment, and 0 for an end without a source, which finds it at -1."""
        return [*(high if not period or now % period < on else 0.0 for high, on, period in self._drives), 0.0]

    def _readings(self, volts, inverse, siemens, conducting, span):
        pushed, seconds = self._rest[:], self._seconds(span)
        for index, (other, value, over) in self._controls.items():
            if conducting[index] == 2:
                (a, _, b, *_), (_, from_c, _, from_d, *_) = self._terms[index], self._terms[other]
                push = value * (volts[from_c] - volts[from_d] - over)
                if a is not None:
                    pushed[a] -= push
                if b is not None:
                    pushed[b] += push
        for (a, from_a, b, from_b, drop, store), value in zip(self._terms, siemens):
            if value:
                push = value * (volts[from_a] - volts[from_b] - (drop if store is None else store.companion(seconds)[1]))
                if a is not None:
                    pushed[a] -= push
                if b is not None:
                    pushed[b] += push
        nodes = [sum(map(float.__mul__, row, pushed)) for row in inverse]
        return nodes, [volts[from_a] + (0.0 if a is None else nodes[a]) - volts[from_b] - (0.0 if b is None else nodes[b])
                       for a, from_a, b, from_b, _, _ in self._terms]

    def _amps(self, siemens, across, conducting, span) -> list:
        seconds = self._seconds(span)
        amps = [value * (volts_across - (term[4] if term[5] is None else term[5].companion(seconds)[1]))
                for term, value, volts_across in zip(self._terms, siemens, across)]
        for index, (other, value, over) in self._controls.items():
            if conducting[index] == 2:
                amps[index] = value * (across[other] - over)
        return amps

    def _at_rest(self, now):
        """The nodes, and the volts and amps of each branch, that the present drives would lead to in the end."""
        volts = self._sources(now)
        key = self._conducting, *volts
        if (found := self._rests.get(key)) is None:
            if len(self._rests) > 100:
                self._rests.clear()
            inverse, siemens, _ = self._matrices.get((inf, self._conducting)) or self._matrix(inf, self._conducting)
            nodes, across = self._readings(volts, inverse, siemens, self._conducting, inf)
            found = self._rests[key] = nodes, across, self._amps(siemens, across, self._conducting, inf)
        return found

    def _solve(self, step, now):
        """The nodes, the volts and amps of each branch at the end of a step, and how long it counts for the charges.

        A step of 0 shows the instant itself.
        """
        volts = self._sources(now)
        closed = [on > 0 if not period else now % period < on for on, period in self._gates]
        conducting = tuple([shut and (on or term[4] <= 0 and index not in self._controls)
                            for index, (term, shut, on) in enumerate(zip(self._terms, closed, self._conducting))])
        for attempt in range(80):
            inverse, siemens, span = self._matrices.get((step, conducting)) or self._matrix(step, conducting)
            nodes, across = self._readings(volts, inverse, siemens, conducting, span)
            # A diode that conducts next to nothing goes on, or a floating group would switch it back and forth.
            wanted = [shut and (term[4] <= 0 or value > term[4] + (-1e-9 if on else 1e-9))
                      for term, value, on, shut in zip(self._terms, across, conducting, closed)]
            for index, (other, value, over) in self._controls.items():
                wanted[index] = turned(conducting[index], across[index], self.branches[index].siemens, self._terms[index][4],
                                       value * (across[other] - over))
            wanted = tuple(wanted)
            if wanted == conducting:
                break
            if attempt < 12:
                conducting = wanted
            else:  # diodes that wait for each other settle when they switch one at a time
                turn = next(index for index, on in enumerate(wanted) if on != conducting[index])
                conducting = (*conducting[:turn], wanted[turn], *conducting[turn + 1:])
        if conducting != self._conducting:
            self._conducting, self.due = conducting, None
        return nodes, across, self._amps(siemens, across, conducting, span), span

    def expect(self, thresholds) -> None:
        """Work out when the first of these is reached: [(row of the net, volts, the terminal that waits for it), ...]."""
        self.due = self.end = None
        # shortcut: only beside one capacitor and without PWM. Otherwise a part notices with the next look, 0.26 ms later
        # at most. Step up to the crossing if someone needs a precise oscillator with two capacitors.
        if not thresholds or len(self.stores) != 1 or self.period or not self.nodes:
            return
        rest, _, _ = self._at_rest(self.time)
        slow = self._slowness(self._conducting)
        for row, volts, end in thresholds:
            here, there = self.nodes[row] - volts, rest[row] - volts
            if here * there < 0:
                at = self.time + max(1, int(slow * log((there - here) / there)) + 1)
                if self.due is None or at < self.due:
                    self.due, self.end = at, end

    def state(self) -> tuple:
        """Everything that differs from one step of an AC cycle to the next."""
        return (self.nodes, self._drives, self._volts, self.phase, self._conducting,
                tuple([(store.volts, store.amps) for store in self.stores]))

    def restore(self, state, now) -> None:
        """Take over such a state, and rest in it."""
        self.nodes, self._drives, self._volts, self.phase, self._conducting, charges = state
        for store, (volts, amps) in zip(self.stores, charges):
            store.volts, store.amps = volts, amps
        self.time, self.still = now, True

    def look(self) -> None:
        """See the voltages of this instant, before any charge has moved."""
        self.nodes = self._solve(0, self.time)[0]

    def _record(self, steps) -> None:
        """Give each branch what it carried in these steps, as shares of their time."""
        total = sum(step for step, _, _ in steps)
        for index, branch in enumerate(self.branches):
            branch.record([(step / total, across[index], amps[index]) for step, across, amps in steps], self.phase,
                          self.time - total, self._volts, total)

    def advance(self, now, *, exact=False) -> bool:
        """Follow the charges up to now. Without ``exact`` a last piece shorter than a step waits for the next call."""
        if now <= self.time:
            if self.time - now > CLOCK_HZ // 10:  # the clock started again
                self.time = now
            return False
        if self.still:
            self.time += (now - self.time) // self.period * self.period if self.period else now - self.time
            if not exact or now == self.time:
                return False
        longest = LONGEST_STEP * ((now - self.time) // (MOST_STEPS * LONGEST_STEP) + 1)
        steps = []
        while (left := now - self.time) > 0:
            step = min(longest, FIRST_STEP << 2 * self._grown)
            edge = min((on - at if (at := self.time % period) < on else period - at
                        for *_, on, period in (*self._drives, *self._gates) if period), default=0)
            if edge:
                step = min(step, edge)
            if step > left:
                if not exact:
                    break
                step = left
            self.nodes, across, amps, span = self._solve(step, self.time)
            for (*_, store), flowing in zip(self._terms, amps):
                if store is not None:
                    store.take(flowing, self._seconds(span))
            if span != step:  # all voltages and currents move together, so their average over the step is known too
                _, volts_then, amps_then = self._at_rest(self.time)
                across = [then + (value - then) * span / step for value, then in zip(across, volts_then)]
                amps = [then + (value - then) * span / step for value, then in zip(amps, amps_then)]
            self.time += step
            self._grown = 0 if step == edge else min(self._grown + 1, 12)
            steps.append((step, across, amps))
            if self.period:
                self._cycle.append(steps[-1])
                if self.time % self.period == 0:
                    self._end_cycle()
        if not steps:
            return False
        if not self.period:
            if self.phase is not None:
                self._wave += steps
                steps = self._wave
            # A look in the middle of a charging pulse would take its peak for the whole step.
            if self.phase is None or sum(step for step, _, _ in steps) > SHORT_PHASE:
                self._record(steps)
            self.still = self.phase is None and all(store.settled for store in self.stores)
        return True

    def _end_cycle(self) -> None:
        cycle, self._cycle = self._cycle, []
        charges = [store.amps if store.KEEPS else store.volts for store in self.stores]
        if sum(step for step, _, _ in cycle) == self.period:
            self._record(cycle)
            self.still = self._before is not None and all(
                abs(after - before) < STILL_VOLTS for after, before in zip(charges, self._before))
        self._before = charges
