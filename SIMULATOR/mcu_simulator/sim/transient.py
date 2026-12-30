"""Groups of joined nets, as the equations that `solver/core.py` solves.

A group without a store settles at once, so `sim/pinhub.py` solves it once per change with `Equations.at_once`. A store
remembers: a capacitor its charge, a coil its current, a motor how fast it turns, an op-amp where its output is. Such a group
is a `Charging`, which goes through time in steps that are as long as their error allows.
"""

from __future__ import annotations

from .solver import core as solver

CLOCK_HZ = 16_000_000
FIRST_STEP = 64  # cycles, 4 µs: how a group goes on after something switches
LONGEST_STEP = 16_384  # 1 ms
PHASE_PIECES = 4  # of time that a meter gets for each step of an AC cycle
DRAWN_WHOLE = 160_000  # cycles, 10 ms: an oscilloscope draws the turns of a shorter period as one that repeats itself
SHORT_PHASE = 16_000  # cycles, 1 ms. Meters take a step of an AC cycle that is shorter as a whole, once it has passed
MOST_SHAPES = 32  # sets of what drives a group whose equations are kept, because a circuit often goes back and forth
STILL_VOLTS = 2e-6  # a cycle that ends this close to where it began repeats itself
LEAPS = 160_000  # cycles, 10 ms: of a shorter period only one now and then is worked out, and the change over it goes on until the next
MOST_DEFERRED = 480_000  # cycles, 30 ms: how far such a group may lie behind while nobody reads it
RESPONSE = 16  # cycles, 1 µs: how soon a chip acts again whose own act brought its input back
AIR_SIEMENS = 1e-8  # how a loose wire picks up charge around it: 100 MΩ, so any usual resistor outweighs it
AIR_VOLTS = 5.0


class Equations:
    """What the nets of a group are to each other while the same ones are driven."""

    def __init__(self, hub, nets, branches, held):
        self.nets, self.branches, self.held = tuple(nets), tuple(branches), tuple(held)
        rows, apart, loads = hub.unknowns(nets, held)
        index = {net: number for number, net in enumerate(held)}

        def end(net):
            return (rows[net], len(index)) if net in rows else (apart.get(net.ref), index[net])

        self.end = end
        place = {branch: number for number, branch in enumerate(self.branches)}
        self.core = solver.Core(len(rows) + len(apart), len(index), [
            (*end(branch.a), *end(branch.b), *branch.path(place)) for branch in self.branches], loads)
        self._laws = [branch.law for branch in self.branches]
        self.carry([(branch.x, branch.y) for branch in self.branches], [net.analog or 0.0 for net in self.nets])

    def carry(self, places, nodes) -> None:
        """Begin where the curves and nets were before, so that a circuit with two states stays in the one it had."""
        core = self.core
        for k, (x, y) in enumerate(places):
            if x is not None:
                core.x[k], core.y[k] = x, y
        for row, volts in enumerate(nodes):
            core.nodes[row] = volts

    def leave(self) -> None:
        """Hand the places on their curves back to the paths, before the nets are built anew."""
        core = self.core
        for k, branch in enumerate(self.branches):
            branch.x, branch.y = core.x[k], core.y[k]

    def follow(self) -> None:
        """Take over what a path conducts now."""
        core, laws = self.core, self._laws
        for k, branch in enumerate(self.branches):
            if (law := branch.law) is None:
                core.resist(k, branch.siemens, branch.drop)
            elif law is not laws[k]:
                laws[k] = law
                for at, number in enumerate(law.numbers):
                    core.number(k, at, number)

    def at_once(self, volts, closed):
        """The voltages that this ends up with, those with some charge from the air, and the volts and amps of each path."""
        core, many = self.core, len(self.nets)
        for source, level in enumerate(volts):
            core.level[source] = level
        for k, on in enumerate(closed):
            core.switch(k, 1 if on else 0)
        core.settle(True)
        still, across, amps = list(core.nodes[:many]), list(core.volts[:core.count]), list(core.amps[:core.count])
        core.hang(many, AIR_SIEMENS, AIR_VOLTS)
        core.save(0)
        core.settle(True)
        charged = list(core.nodes[:many])
        core.hang(many, -AIR_SIEMENS, AIR_VOLTS)
        core.load(0)
        return still, across, amps, charged


class Charging:
    """A group with a store, which follows its charges through time."""

    def __init__(self, nets, branches, watchers=()):
        self.nets, self.branches = tuple(nets), tuple(branches)
        self.watchers = tuple(watchers)  # the parts that act once a voltage here gets to one of their thresholds
        self.stores = tuple((k, branch) for k, branch in enumerate(branches) if branch.store is not None)
        self.time = 0
        self.still = False
        self.nodes = ()
        self.period = 0  # of the slowest PWM output or wave around it, 0 without one
        self.phase = None  # the step within the cycle of an AC supply
        self.core = None
        self._shape = self._volts = None
        self._known = {}  # the equations for each set of driven nets that was met
        self._before = self._change = None  # the charges that the present cycle began with, and how the last one moved them
        self._told = None  # until when the paths have a reading of these cycles
        self._leap = 2  # periods to leave out next time
        self._leapt = 0  # and how many it was the last time
        self._turns = 0  # periods worked out since then
        self._guess = None  # how each charge was going to move after that
        self._asleep = None  # the state that a repeated wave shows, until something else happens
        self._next = None  # the voltages that follow in a kept cycle, and in how many cycles of the clock
        self._scoped, self._drawn = {}, 0  # the inputs of oscilloscopes, and up to when they saw everything
        self._glimpsed = None  # the time of the last look between two steps of an AC supply
        self._asked = False  # whether it knows what its watchers wait for since something changed
        self._ends = ()  # their terminals
        self._calm = False  # whether a whole cycle that repeats itself has nothing that they wait for
        self._acted = None  # when one of them acted last, and for which terminal
        self._ahead = None  # the time of the state that was worked out in advance
        self.due = self.end = None  # when a net gets to the threshold of a part, and that part's terminal

    def leave(self) -> None:
        if self.core is not None:
            self._rouse()
            self._equations.leave()

    # ── what drives it ───────────────────────────────────────────────────────
    def wake(self) -> None:
        """Go on from now. Something else drove these nets for a while, and that time must not be caught up with."""
        self._volts = None

    def recall(self) -> None:
        """Take the charges from the parts again, because somebody emptied one."""
        if self.core is None:
            return
        self._rouse()
        for k, branch in self.stores:
            self.core.one[k], self.core.two[k] = branch.store.charge(branch.index)
        self.still = False
        self.unsure()

    def _rouse(self) -> None:
        if self._asleep is not None:
            state, self._asleep = self._asleep, None
            core = self.core
            nodes, charges, _, places, *_ = state
            for row, volts in enumerate(nodes):
                core.nodes[row] = volts
            for (k, _), one, two in zip(self.stores, charges[::2], charges[1::2]):
                core.one[k], core.two[k] = one, two
            for k, (x, y) in enumerate(places):
                core.x[k], core.y[k] = x, y

    def sees(self, now) -> bool:
        """Whether it knows already what happens until then."""
        if not self._asked:
            return not self.watchers
        return self.due is not None or not self._ends or self._calm or self.still and not self.period or (
            self._ahead is not None and self._ahead[0] >= now)

    def unsure(self) -> None:
        """A part waits for something else now."""
        self._asked, self.due, self._ahead = False, None, None

    def drop(self, now) -> None:
        """Give up on the time until now."""
        self.unsure()
        self.time = self.core.time = now

    def volts(self, net) -> float:
        """The voltage of a net of this group, or of one beside it that something drives, at the moment that the group got to."""
        row, source = self._equations.end(net)
        return (self.core.nodes[row] if row is not None else 0.0) + self.core.given[source]

    def knows(self, net) -> bool:
        return self.core is not None and (net.source is None or (net.nid, net.ref) in self._shape[0])

    def follow(self, hub, held, now) -> bool:
        """Take over what drives the group from now on. False when that is what it did already."""
        held = sorted(held, key=lambda net: net.nid)
        shape = tuple([(net.nid, net.ref) for net in held]), tuple([(net.pull_up, net.pull_down) for net in self.nets])
        volts = (*[(net.source if net.wave is None else None, net.high, net.pwm, net.wave) for net in held], *[branch.on for branch in self.branches],
                 *[branch.law or (branch.siemens, branch.drop) for branch in self.branches])
        phase = next((net.phase for net in held if net.phase is not None and net.wave is None), None)
        if self.phase is not None and self.core.pieces:
            self._record()
        if shape == self._shape and volts == self._volts:
            if phase is not None:  # both steps at the top of a wave have the same voltage
                self._slopes(held)
                self.core.pieces = 0
            same, self.phase = phase == self.phase, phase
            return not same
        self._rouse()
        swings = phase is not None and self.phase is not None and shape == self._shape and all(net.phase is None or net.rise or net.wave for net in held)
        if shape != self._shape:
            before = self.core
            if (known := self._known.get(shape)) is None:
                if len(self._known) >= MOST_SHAPES:
                    del self._known[next(iter(self._known))]
                known = self._known[shape] = Equations(hub, self.nets, self.branches, held)
            self.core = core = known.core
            if before is None:
                for k, branch in self.stores:
                    core.one[k], core.two[k] = branch.store.charge(branch.index)
            else:
                known.carry(zip(before.x[:before.count], before.y[:before.count]), before.nodes[:len(self.nets)])
                for k, _ in self.stores:
                    core.one[k], core.two[k] = before.one[k], before.two[k]
            self._equations, self._shape = known, shape
        core = self.core
        self._equations.follow()
        self._scoped = hub.scoped
        rows = [row for row, net in enumerate(self.nets) if net in hub.scoped][:2]
        core.traced = len(rows)
        for number, row in enumerate(rows):
            core.trace_row[number] = row
        self._volts, self.phase, self.still, self.time = volts, phase, False, now
        core.time, core.pieces, core.traces = now, 0, 0
        if not swings:  # an AC supply only moves on a little, so its steps stay long
            core.step = min(core.step, FIRST_STEP)
        self._before = self._change = self._told = None
        self.unsure()
        self._leap, self._leapt, self._turns, self._guess, self.period, jumps = 2, 0, 0, None, 0, 0
        for source, net in enumerate(held):
            core.shape[source], core.level[source], core.slope[source] = solver.STEADY, net.source, 0.0
            if net.pwm is not None and 0 < net.pwm[0] < 1:
                period = max(2, round(CLOCK_HZ / (net.pwm[1] or 1000)))
                core.shape[source], core.level[source], core.high[source] = solver.PULSE, 0.0, net.high
                core.width[source], core.period[source], core.begin[source] = max(1, round(net.pwm[0] * period)), period, 0.0
                self.period, jumps = max(self.period, period), 1
            elif net.wave is not None:
                shape_of, middle, height, period, begin = net.wave
                core.shape[source], core.level[source], core.high[source] = shape_of, middle, height
                core.period[source], core.begin[source] = period, begin
                if shape_of == solver.PULSE:
                    core.level[source], core.high[source], core.width[source] = middle - height, middle + height, period / 2
                    jumps = 1
                self.period = max(self.period, _whole_turns(period))
        for k, branch in enumerate(self.branches):
            core.gate_period[k] = 0
            if isinstance(on := branch.on, tuple) and 0 < on[0] < 1:
                period = max(2, round(CLOCK_HZ / (on[1] or 1000)))
                core.gate_width[k], core.gate_period[k] = max(1, round(on[0] * period)), period
                self.period, jumps = max(self.period, period), 1
            else:
                core.switch(k, int((on[0] if isinstance(on, tuple) else on) > 0))
        core.jumps = jumps
        self._slopes(held)
        return True

    def _slopes(self, held) -> None:
        """Each step of an AC supply began when it came, also where something else in the circuit changes in the middle of it."""
        for source, net in enumerate(held):
            if net.phase is not None and net.wave is None:
                self.core.slope[source], self.core.begin[source], self.core.width[source] = net.rise, net.since, net.lasts

    # ── time ─────────────────────────────────────────────────────────────────
    def look(self) -> None:
        """See the voltages of this instant, before any charge has moved."""
        self.core.settle(False)
        self._show()

    def _show(self) -> None:
        self.nodes = list(self.core.nodes[:len(self.nets)])

    def _keep(self) -> None:
        """Tell the parts what they hold now."""
        core = self.core
        for k, branch in self.stores:
            branch.store.keep(branch.index, core.one[k], core.two[k], core.volts[k], core.amps[k])

    def _record(self) -> None:
        """Give each branch what it carried in these pieces of time, as shares of it."""
        if self.phase is not None:  # there are forty of these in a cycle
            self.core.gather(PHASE_PIECES)
        flows, total = self.core.flows()
        start = self.time - total if self._told is None or self._told > self.time else self._told
        for branch, flow in zip(self.branches, flows):
            branch.record(flow, self.phase, start, self._volts, self.time - start)

    def expect(self, watches, until) -> None:
        """Work out when a watcher first gets what it waits for, as in `sim/parts/base.py::Part.watches`:
        [(its terminal, the net there, another net or None, how much of that one counts, volts, 1 for above or -1 for below), ...]."""
        self.unsure()
        self._asked, self._calm = True, False
        self._ends = tuple([end for end, *_ in watches])
        if not watches:
            return
        self._rouse()
        core = self.core
        if len(watches) > len(core.watch_row):
            core.room(2 * len(watches))
        nothing = -1, core.sources
        for w, (_, net, other, share, volts, side) in enumerate(watches):
            (row, source), (row_b, source_b) = (nothing if at is None else self._equations.end(at) for at in (net, other))
            core.wait(w, -1 if row is None else row, source, -1 if row_b is None else row_b, source_b, share, volts, side)
        core.watched = len(watches)
        core.save(0)
        now, hit = core.time, core.beyond()
        if hit >= 0 and self._acted != (now, self._ends[hit]):
            self.due, self.end = now, self._ends[hit]
        elif not self.still or self.period:
            alone = not self.period and self.phase is None
            core.quiet = int(not alone)
            if alone:
                core.pieces = core.traces = 0
            if self.still:
                until = max(until, now + self.period)
            if hit >= 0:  # it just acted, and that brought its input back
                core.watched = 0
                core.advance(now + RESPONSE, LONGEST_STEP, True)
                core.watched = len(watches)
            hit = core.advance(until, LONGEST_STEP, True) if core.time < until else -1
            core.quiet = 0
            if alone:
                core.save(1)
                self._ahead = core.time, hit
            elif hit < 0:
                self._ahead, self._calm = (core.time, hit), self.still
            if hit >= 0:
                self.due, self.end = core.time, self._ends[hit]
        core.load(0)
        core.watched = 0

    def act(self, now) -> None:
        """Get to the moment at which a watcher has what it waits for."""
        self.advance(now, exact=True)
        self._acted = now, self.end
        self.unsure()

    def advance(self, now, *, exact=False) -> bool:
        """Follow the charges up to now. Without ``exact`` a last piece shorter than a step waits for the next call."""
        if now <= self.time:
            if self.time - now > CLOCK_HZ // 10:  # the clock started again
                self.time = now
                self.core.time = now
            return False
        core = self.core
        if core.traced and not core.traces:
            self._drawn = self.time
        if self.still:
            self.time += (now - self.time) // self.period * self.period if self.period else now - self.time
            core.time = self.time
            if not exact or now == self.time:
                return False
            self._rouse()
        elif not exact and self.period and self._turns == 2 and not self._ends and (
                now - self.time < min(self._leap * self.period, MOST_DEFERRED)):
            return False  # it goes on as it did, until somebody looks or there is a leap to make
        ahead, self._ahead = self._ahead, None
        if ahead is not None and not self.period and self.phase is None:
            if self.time < ahead[0] <= now:
                core.load(1)
            else:
                core.pieces = core.traces = 0
        if self.period:
            moved = self._through_cycles(now, exact)
        else:
            core.advance(now, LONGEST_STEP, exact)
            moved = core.time > self.time
        self.time = core.time
        if not moved:
            return False
        if core.traces and self.phase is None and not 0 < self.period < DRAWN_WHOLE:
            self._draw(0)
        self._show()
        self._keep()
        if not self.period:
            # A look in the middle of a charging pulse would take its peak for the whole step.
            if self.phase is None:
                self._record()
                core.pieces = 0
            elif sum(core.lengths[:core.pieces]) > SHORT_PHASE:
                self._record()
            if self.phase is None and core.restless() < 1:
                self.still = True
                core.settle(False)  # its last step still had some way to go, and this is what stays
                for k, branch in enumerate(self.branches):
                    branch.record([(1.0, core.volts[k], core.amps[k])], None, self.time, self._volts)
        return True

    def _draw(self, period) -> None:
        """Give the oscilloscopes every step since the last time, or one whole turn of this period."""
        core = self.core
        times = list(core.trace_time[:core.traces])
        for number in range(core.traced):
            volts = list(core.trace_volts[number:2 * core.traces:2])
            for scope, pin in self._scoped[self.nets[core.trace_row[number]]]:
                scope.trace(pin, times, volts, self._drawn, period)
        core.traces = 0

    def glimpse(self, now) -> bool:
        """See the voltages at this moment between two steps of an AC supply, and go on from where it was. So a look does not
        change how a cycle is cut into steps, and it can repeat itself."""
        if now <= self.time or self._glimpsed == now or self.still and not self._next:
            return False
        core, self._glimpsed = self.core, now
        if self.still:  # a kept cycle
            nodes, cycles = self._next
            share = min(1.0, (now - self.time) / cycles)
            self.nodes = [volts + (later - volts) * share for volts, later in zip(self._asleep[0], nodes)]
            return True
        core.save(0)
        core.quiet = 1
        core.advance(now, LONGEST_STEP, True)
        self._show()
        core.quiet = 0
        core.load(0)
        return True

    def _charges(self) -> list:
        core = self.core
        return [value for k, _ in self.stores for value in (core.one[k], core.two[k])]

    def _through_cycles(self, now, exact) -> bool:
        """The same with something that repeats itself, such as a PWM output or a function generator.

        A meter then shows the last whole cycle. A fast one is not worked out each time: how it moves the charges changes
        slowly, so that change goes on for some cycles before the next is looked at.
        """
        core, period, start = self.core, self.period, self.core.time
        while core.time < now:
            began = core.time % period
            if self._before is None and not began:
                self._before = self._charges()
                core.pieces = 0
                if period < DRAWN_WHOLE:
                    core.traces = 0
            end = min(now, core.time - began + period)
            core.advance(end, LONGEST_STEP, exact or end < now or not (end - began) % period)
            if core.time < end:
                break
            if core.time % period:
                continue
            if self._before is None:
                core.pieces = 0
                continue
            self.time = core.time
            after = self._charges()
            change = [new - old for new, old in zip(after, self._before)]
            self.still = self._change is not None and all(abs(value) < STILL_VOLTS for value in change)
            if self.still or self.time + (2 * self._leap + 1) * period > now:  # nobody sees the ones before the last
                self._record()
                self._told = self.time
                if core.traces and period < DRAWN_WHOLE:
                    self._draw(period)
            core.pieces = 0
            self._before = None
            if self.still:
                core.time += (now - core.time) // period * period
                break
            if period <= LEAPS:
                self._jump(change, after, now)
            self._change = change
        return core.time > start

    def _jump(self, change, after, now) -> None:
        """Leave out some cycles. Each charge goes on as in the last two, where it moved less in one than in the one before.

        What fades within a cycle needs one after the leap to do so. The one after that tells how good the guess was.
        """
        core, period = self.core, self.period
        if self._change is None:
            return
        if self._turns < 2:
            self._turns += 1
            return
        if self._guess is not None:
            wrong = max((abs(new - guess) * self._leapt / (2e-3 + 4e-3 * abs(at)) for new, guess, at in zip(change, self._guess, after)), default=0)
            self._leap = max(2, self._leap // 2) if wrong > 1 else min(1 << 16, self._leap * 2) if wrong < .25 else self._leap
        leapt = min(self._leap, (now - core.time) // period)
        if leapt < 2:
            return
        self._guess, moves = [], []
        for new, old in zip(change, self._change):
            ratio = min(1.0, max(0.0, new / old)) if old else 1.0
            left = ratio ** leapt
            moves.append(new * leapt if ratio > 1 - 1e-9 else new * ratio * (1 - left) / (1 - ratio))
            self._guess.append(new * left)
        for number, (k, _) in enumerate(self.stores):
            core.one[k] += moves[2 * number]
            core.two[k] += moves[2 * number + 1]
        core.time += leapt * period
        self._turns, self._leapt = 0, leapt

    # ── a cycle that repeats itself, see `sim/waves.py` ──────────────────────
    def state(self) -> tuple:
        """Everything that differs from one step of an AC cycle to the next, and how fast each charge moves in it."""
        core = self.core
        return (self.nodes, self._charges(), [core.drift(k, at) / CLOCK_HZ for k, _ in self.stores for at in (0, 1)],
                list(zip(core.x[:core.count], core.y[:core.count])), self._volts, self.phase,
                [(core.level[source], core.slope[source]) for source in range(len(self._shape[0]))])

    def restore(self, state, now, following) -> None:
        """Take over such a state, and rest in it. ``following`` are the voltages after it, and in how many cycles they come."""
        self._next = following
        self.nodes, charges, _, _, self._volts, self.phase, sources = self._asleep = state
        core = self.core
        for source, (volts, rise) in enumerate(sources):  # for whoever goes on from here
            core.level[source], core.slope[source], core.begin[source] = volts, rise, now
        for (_, branch), one, two in zip(self.stores, charges[::2], charges[1::2]):
            branch.store.keep(branch.index, one, two, None, None)
        self.time = core.time = now
        self.still, core.pieces = True, 0


    def go_on(self, since) -> None:
        """The kept cycle ends. Work out what followed its last step, which came at this time."""
        if self._asleep is not None:  # else the first kept step has not come yet, and it knows its time itself
            self.still, self.time = False, since


def _whole_turns(period) -> int:
    """The cycles of the clock after which a wave of this many comes back nearly to the same place."""
    for turns in range(1, 65):
        if abs((whole := turns * period) - round(whole)) < 2e-4 * period:
            return round(whole)
    return round(64 * period)
