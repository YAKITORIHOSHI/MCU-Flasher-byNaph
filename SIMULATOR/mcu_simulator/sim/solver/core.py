"""One group of joined nets as equations.

Kirchhoff's current law gives one equation for each net that nothing holds. A path between two nets carries what its law
says: a resistor, a diode's exponential curve, a transistor's, a capacitor or a coil during a step of time. Newton's method
finds the voltages at which all of them agree: it puts a straight line in the place of each curve, solves that, and looks
again at the place that it led to.

This file runs as it is. `build_avr.py` also makes C of it, with the types in `core.pxd`, which is some fifty times as fast.
So everything here works on plain numbers in arrays, and `laws.py` is what the parts use.
"""

from array import array
from math import exp, floor, log, log1p, sin, sqrt, tanh

# What a path is. Each has WIDE numbers in `p`, which `laws.py` lists in the same order.
LINEAR, CAPACITOR, COIL, MOTOR, DIODE, BASE, BIPOLAR, MOSFET, REGULATOR, LIGHT, AMPLIFIER = range(11)
WIDE = 10

LEAK = 1e-12  # siemens from every net to the ground, so that one which nothing holds can be solved
CLOCK = 16e6  # cycles of a second
GAMMA = 1 - sqrt(.5)  # a step in two parts of this share each, the second from between them (SDIRK2), so that it is
# exact to the second order and still calm after a switch
MOST_TRIES = 60
CLOSE = 2e-5  # volts: a try that moves every curve less than this was the last one, because the next moves its square
STEEP = 5e-5  # siemens: on a flatter curve than this more volts are close enough, as a nanoampere is what counts there
TRACE = 2048  # steps that an oscilloscope gets at once
PIECES = 64  # of the time that passed, for whoever looks at it afterwards
FOREVER = 1e30
STEADY, PULSE, SINE, TRIANGLE = range(4)  # the shapes of a source


def _grown(exponent):
    """The exponential, which a first try far off must not take beyond the largest number."""
    return exp(exponent if exponent < 200.0 else 200.0)


def _climb(new, old, wide, knee):
    """A junction's current grows tenfold with every few hundredths of a volt, so a try may only climb a little."""
    if new > knee and new - old > 2 * wide:
        return knee if old < knee else old + wide * log1p((new - old) / wide)
    return new


class Core:
    """``paths``: (row, source, other row, other source, kind, mate, numbers). An end lies its source above its net."""

    def __init__(self, size, sources, paths, loads=()):
        self.size, self.count, self.sources = size, len(paths), sources
        ints, floats = (lambda many: array("i", [0]) * max(1, many)), (lambda many: array("d", [0.0]) * max(1, many))
        count = self.count
        self.kind, self.mate, self.on = ints(count), ints(count), ints(count)
        self.row_a, self.from_a, self.row_b, self.from_b = ints(count), ints(count), ints(count), ints(count)
        self.p = floats(count * WIDE)
        for k, (row, source, other, other_source, kind, mate, numbers) in enumerate(paths):
            self.kind[k], self.mate[k], self.on[k] = kind, mate, 1
            self.row_a[k], self.from_a[k] = -1 if row is None else row, source
            self.row_b[k], self.from_b[k] = -1 if other is None else other, other_source
            for at, number in enumerate(numbers):
                self.p[k * WIDE + at] = number
        self.x, self.y = floats(count), floats(count)  # where on its curve each path was found last
        self.g, self.gx, self.push = floats(count), floats(count), floats(count)  # amps = g · volts + gx · mate's volts + push
        self.steep = floats(count)  # how much its place on the curve matters, up to 1
        self.volts, self.amps = floats(count), floats(count)
        self.one, self.two = floats(count), floats(count)  # what a store keeps: volts, amperes, or both
        self.old_one, self.old_two = floats(count), floats(count)  # and what it had when the present part of the step began
        self.kept = floats(6 * count + size)
        self.nodes, self.right, self.hold = floats(size), floats(size), floats(size)
        self.base, self.rest = floats(size), floats(size)
        for row in range(size):
            self.base[row] = LEAK
        for row, siemens, volts in loads:
            self.base[row] += siemens
            self.rest[row] += siemens * volts
        self.given = floats(sources + 1)  # the last one is 0, for an end without a source
        # A source: its volts at ``begin``, and how many it gains in each cycle since then. With a period it is a pulse between two voltages, a sine or a
        # triangle, whose cycle began at ``begin``. All times are in cycles of the clock.
        self.shape = ints(sources + 1)
        self.level, self.slope, self.high = floats(sources + 1), floats(sources + 1), floats(sources + 1)
        self.width, self.period, self.begin = floats(sources + 1), floats(sources + 1), floats(sources + 1)
        self.gate_width, self.gate_period = floats(count), floats(count)  # the same for a path that switches
        self.curved = self.stores = self.amplifies = 0
        for k in range(count):
            self.curved += self.kind[k] > MOTOR or self.kind[k] == MOTOR
            self.stores += CAPACITOR <= self.kind[k] <= MOTOR or self.kind[k] == AMPLIFIER
            self.amplifies += self.kind[k] == AMPLIFIER
        self.negative = 0  # how many pivots of the last elimination were below zero
        self.solved = -1.0  # the step that the present elimination belongs to
        self.time = 0
        self.step = 64
        self.jumps = 0  # whether a pulse or a switch is among what drives it
        self.error = 0.0
        self.sum_v, self.sum_a, self.lengths, self.pieces = floats(PIECES * count), floats(PIECES * count), floats(PIECES), 0
        self.loss = floats(PIECES)
        self.quiet = 0  # while somebody only takes a look ahead
        self.watched = 0
        self.room(8)
        # Up to two nets whose every step an oscilloscope sees, how many of them, and how many steps it saw.
        self.trace_row, self.traced, self.traces = ints(2), 0, 0
        self.trace_time, self.trace_volts = floats(TRACE), floats(2 * TRACE)
        self.saved = floats(2 * (6 * count + size + 2))
        self.tries = 0  # counted for the tests
        for k in range(count):
            if self.kind[k] == LINEAR:
                self.resist(k, self.p[k * WIDE], self.p[k * WIDE + 1])
            self._start(k)
        self._plan()

    def room(self, many):
        """Make place for so many watches. Each waits for one end to lie ``watch_volts`` above ``watch_gain`` times another, or below."""
        ints, floats = (lambda: array("i", [0]) * many), (lambda: array("d", [0.0]) * many)
        self.watch_row, self.watch_from, self.watch_other, self.watch_other_from = ints(), ints(), ints(), ints()
        self.watch_gain, self.watch_volts, self.watch_side, self.watch_was = floats(), floats(), floats(), floats()

    def wait(self, w, row, source, other, other_source, gain, volts, side):
        """What the watch with this number waits for: above that for a ``side`` of 1, below it for -1. A row of -1 is only its source."""
        self.watch_row[w], self.watch_from[w], self.watch_other[w], self.watch_other_from[w] = row, source, other, other_source
        self.watch_gain[w], self.watch_volts[w], self.watch_side[w] = gain, volts, side

    def _start(self, k):
        """Where to look first on a curve: a regulator that hardly opens, and everything else at rest."""
        self.x[k] = -self.p[k * WIDE + 1] - 5 * self.p[k * WIDE] if self.kind[k] == REGULATOR else 0.0
        self.y[k] = 0.0

    def resist(self, k, siemens, volts):
        """Give a plain path its conductance, and the volts that it takes away. A battery's are below zero."""
        if self.g[k] != siemens or self.push[k] != -siemens * volts:
            self.g[k], self.push[k], self.solved = siemens, -siemens * volts, -1.0

    def hang(self, rows, siemens, volts):
        """Tie the first nets to a voltage through this conductance, or take that away again with one below zero."""
        for row in range(rows):
            self.base[row] += siemens
            self.rest[row] += siemens * volts
        self.solved = -1.0

    def number(self, k, at, value):
        """Change one number of a path's law."""
        if self.p[k * WIDE + at] != value:
            self.p[k * WIDE + at], self.solved = value, -1.0

    def switch(self, k, on):
        if self.on[k] != on:
            self.on[k], self.solved = on, -1.0

    # ── the order of the elimination ─────────────────────────────────────────
    def _plan(self):
        """Lay out the few places of the matrix that are not zero, and the order in which to get rid of them.

        As in SPICE, the net with the fewest neighbors goes first, which keeps nearly every other place empty. The nets
        around a transistor wait for the end, because everything before them only has resistors.
        """
        size = self.size
        places = [{row} for row in range(size)]
        last = set()
        ends = lambda k: [row for row in (self.row_a[k], self.row_b[k]) if row >= 0]
        for k in range(self.count):
            around = ends(k)
            if self.mate[k] >= 0:
                around = around + ends(self.mate[k])
                last.update(around)
            for row in around:
                places[row].update(around)
        slots = {}
        slot = lambda row, col: slots.setdefault((row, col), len(slots))
        for row in range(size):
            slot(row, row)
        rows = [set(place) for place in places]
        waiting = set(range(size))
        order, lower_from, lower_row, lower_slot, upper_from, upper_col, upper_slot, targets = [], [0], [], [], [0], [], [], []
        for row, place in enumerate(places):
            for col in place:
                slot(row, col)
        while waiting:
            pivot = min(waiting, key=lambda row: (row in last, len(rows[row]), row))
            waiting.discard(pivot)
            around = sorted(rows[pivot] - {pivot})
            order.append(pivot)
            for row in around:
                lower_row.append(row)
                lower_slot.append(slot(row, pivot))
                for col in around:
                    targets.append(slot(row, col))
                rows[row] |= rows[pivot]
                rows[row].discard(pivot)
            for col in around:
                upper_col.append(col)
                upper_slot.append(slot(pivot, col))
            lower_from.append(len(lower_row))
            upper_from.append(len(upper_col))
        whole = lambda values: array("i", values or [0])
        self.order, self.lower_from, self.lower_row, self.lower_slot = map(whole, (order, lower_from, lower_row, lower_slot))
        self.upper_from, self.upper_col, self.upper_slot, self.targets = map(whole, (upper_from, upper_col, upper_slot, targets))
        self.places = len(slots)
        self.matrix = array("d", [0.0]) * max(1, self.places)
        self.diagonal = whole([slot(row, row) for row in range(size)])
        spots = []  # where a path's conductance goes: aa bb ab ba, then ac ad bc bd for its mate
        for k in range(self.count):
            a, b = self.row_a[k], self.row_b[k]
            m = self.mate[k]
            c, d = self.row_a[m] if m >= 0 else -1, self.row_b[m] if m >= 0 else -1
            for row, col in ((a, a), (b, b), (a, b), (b, a), (a, c), (a, d), (b, c), (b, d)):
                spots.append(slots[row, col] if row >= 0 and col >= 0 else -1)
        self.spots = whole(spots)

    # ── the laws ─────────────────────────────────────────────────────────────
    def _bend(self, k, tau):
        """Lay a straight line on the curve of a path, at the place where it was found last."""
        at = k * WIDE
        p = self.p
        kind = self.kind[k]
        if kind == DIODE:  # width of the exponential, volts and amps of a known point, ohms, breakdown volts, amps and width
            x = self.x[k]
            rise = p[at + 2] * _grown((x - p[at + 1]) / p[at])
            amps = rise - p[at + 4]
            slope = rise / p[at] + LEAK
            if p[at + 5] > 0:
                fall = p[at + 6] * _grown((-x - p[at + 5]) / p[at + 7])
                amps -= fall
                slope += fall / p[at + 7]
            self.steep[k] = min(1.0, slope / STEEP)
            self.g[k] = slope / (1 + p[at + 3] * slope)
            self.push[k] = amps - self.g[k] * (x + p[at + 3] * amps)
        elif kind == BIPOLAR:
            self._bend_bipolar(k)
        elif kind == MOSFET:
            self._bend_mosfet(k)
        elif kind == REGULATOR:  # width, reference, amps at it, volts it keeps, ohms, most amps
            x, y, m = self.x[k], self.y[k], self.mate[k]
            a = p[at + 2] * _grown((x + p[at + 1]) / p[at])
            slope_a = a / p[at]
            over = (y - p[at + 3]) / .05
            soft = .05 * (over if over > 30 else log1p(exp(over)))
            slope_b = 1.0 if over > 30 else exp(over) / (1 + exp(over))
            most = p[at + 5]
            b = most * tanh(soft / p[at + 4] / most) + 1e-15
            slope_b *= (1 - (b / most) ** 2) / p[at + 4]
            left, right = a / (a + b), b / (a + b)
            amps = a * right
            self.gx[k] = slope_a * right * right
            self.g[k] = slope_b * left * left + LEAK
            self.push[k] = amps - self.gx[k] * x - self.g[k] * y
        elif kind == LIGHT:  # amps, and the volts from which on they flow. Without those they always do
            x, amps, wide = self.x[k], p[at], p[at + 1]
            if wide <= 0:
                self.g[k], self.push[k] = LEAK, amps
            elif x < 0:
                self.g[k], self.push[k] = LEAK, 0.0
            else:
                left = exp(-x / wide)
                self.g[k] = amps * left / wide + LEAK
                self.push[k] = amps * (1 - left) - amps * left / wide * x
        elif kind == AMPLIFIER:  # rad/s, volts/s, lowest, highest, most amps, ohms
            x, y = self.x[k], self.y[k]
            most = p[at + 4]
            turn = tanh(p[at] * x / p[at + 1])
            wants = self.old_one[k] + tau * p[at + 1] * turn
            gain = tau * p[at] * (1 - turn * turn)
            if wants > p[at + 3]:
                wants, gain = p[at + 3], 0.0
            elif wants < p[at + 2]:
                wants, gain = p[at + 2], 0.0
            load = y / (p[at + 5] * most)
            root = sqrt(1 + load * load)
            amps = most * load / root
            slope = 1 / (p[at + 5] * root * root * root) + LEAK
            self.g[k] = slope
            self.gx[k] = -slope * gain
            self.push[k] = amps - slope * (y + wants) + slope * gain * x
            self.two[k] = wants  # what it aims at now, see `_look`
        elif kind == MOTOR:  # ohms, henries, what turns count as in farads, amps lost to friction
            x = self.x[k]
            per = tau / p[at + 2]
            drag = tanh(x / .03)
            slope = p[at + 3] * (1 - drag * drag) / .03
            share = 1 + per * slope
            moved = (self.old_two[k] - per * (p[at + 3] * drag - slope * x)) / share
            coil = p[at + 1] / tau if tau > 0 else FOREVER
            self.g[k] = 1 / (p[at] + coil + per / share)
            self.push[k] = self.g[k] * ((coil * self.old_one[k]) - moved) if tau > 0 else self.old_one[k]
            self.gx[k] = per / share
            self.y[k] = moved
        elif kind == CAPACITOR:  # farads, ohms
            self.g[k] = 1 / (p[at + 1] + tau / p[at])
            self.push[k] = -self.g[k] * self.old_one[k]
        elif kind == COIL:  # henries, ohms
            if tau > 0:
                coil = p[at] / tau
                self.g[k] = 1 / (p[at + 1] + coil)
                self.push[k] = self.g[k] * coil * self.old_one[k]
            else:
                self.g[k], self.push[k] = 0.0, self.old_one[k]

    def _bend_bipolar(self, k):
        """A transistor after Gummel and Poon. ``x`` is the voltage of its base-emitter junction, ``y`` base-collector.

        Numbers: saturation amps, gain, gain backward, Early volts, amps where the gain drops, ohms of base, collector
        and emitter, volts at which base-emitter breaks down backward, thermal volts.
        """
        p, at, j = self.p, k * WIDE, self.mate[k]
        x, y, wide = self.x[k], self.y[k], p[at + 9]
        forward, backward = p[at] * _grown(x / wide), p[at] * _grown(y / wide)
        g_f, g_r = forward / wide, backward / wide
        forward -= p[at]
        backward -= p[at]
        early = 1 / max(.05, 1 - y / p[at + 3])
        d_early = early * early / p[at + 3] if early < 20 else 0.0
        crowd = sqrt(1 + 4 * max(0.0, forward) / p[at + 4])
        charge = early * (1 + crowd) / 2
        dq_x = early * g_f / (p[at + 4] * crowd) if forward > 0 else 0.0
        dq_y = d_early * (1 + crowd) / 2
        through = (forward - backward) / charge
        dt_x, dt_y = (g_f - through * dq_x) / charge, (-g_r - through * dq_y) / charge
        broken = 1e-3 * exp(min(60.0, (-x - p[at + 8]) / .1)) if p[at + 8] > 0 else 0.0
        base = forward / p[at + 1] + backward / p[at + 2] - broken
        db_x, db_y = g_f / p[at + 1] + broken / .1 + LEAK, g_r / p[at + 2] + LEAK
        collector = through - backward / p[at + 2]
        dc_x, dc_y = dt_x, dt_y - g_r / p[at + 2] - LEAK
        self.steep[k], self.steep[j] = min(1.0, (abs(dc_x) + db_x) / STEEP), min(1.0, (abs(dc_y) + db_y) / STEEP)
        r_b, r_c, r_e = p[at + 5], p[at + 6], p[at + 7]
        # The voltages between its legs, and how they follow x and y. Inverted, that gives the currents from the legs.
        m_xx, m_xy = 1 + (r_b + r_e) * db_x + r_e * dc_x, (r_b + r_e) * db_y + r_e * dc_y
        m_yx, m_yy = 1 + r_e * db_x + (r_c + r_e) * dc_x, -1 + r_e * db_y + (r_c + r_e) * dc_y
        bottom = m_xx * m_yy - m_xy * m_yx
        i_xx, i_xy, i_yx, i_yy = m_yy / bottom, -m_xy / bottom, -m_yx / bottom, m_xx / bottom
        u, v = x + r_b * base + r_e * (base + collector), x - y + r_c * collector + r_e * (base + collector)
        self.g[j], self.gx[j] = db_x * i_xx + db_y * i_yx, db_x * i_xy + db_y * i_yy
        self.gx[k], self.g[k] = dc_x * i_xx + dc_y * i_yx, dc_x * i_xy + dc_y * i_yy
        self.push[j] = base - self.g[j] * u - self.gx[j] * v
        self.push[k] = collector - self.gx[k] * u - self.g[k] * v

    def _bend_mosfet(self, k):
        """A MOSFET by its square law, which fades out below the threshold. ``x`` is gate-source, ``y`` drain-source.

        Numbers: amps for each volt squared, threshold, slope of the flat part, ohms of source and drain, width of the
        fading, twice as wide as in a square law because it is squared.
        """
        p, at = self.p, k * WIDE
        x, y = self.x[k], self.y[k]
        turned = y < 0
        if turned:  # it conducts just as well the other way around, from the leg that is the source then
            x, y = x - y, -y
        wide = p[at + 5]
        over = (x - p[at + 1]) / wide
        if over > 30:
            open_, d_open = over * wide, 1.0
        else:
            grown = exp(over)
            open_, d_open = wide * log1p(grown), grown / (1 + grown)
        longer = 1 + p[at + 2] * y
        if y < open_:
            amps = p[at] * (open_ - y / 2) * y
            by_x, by_y = p[at] * y * d_open * longer, p[at] * (open_ - y) * longer + amps * p[at + 2]
        else:
            amps = p[at] * open_ * open_ / 2
            by_x, by_y = p[at] * open_ * d_open * longer, amps * p[at + 2]
        amps *= longer
        if turned:
            amps, by_x, by_y = -amps, -by_x, by_x + by_y
        by_y += LEAK
        self.steep[k] = min(1.0, (abs(by_x) + abs(by_y)) / STEEP)
        r_s, r_all = p[at + 3], p[at + 3] + p[at + 4]
        share = 1 + by_x * r_s + by_y * r_all
        self.gx[k], self.g[k] = by_x / share, by_y / share
        self.push[k] = amps - self.gx[k] * (self.x[k] + r_s * amps) - self.g[k] * (self.y[k] + r_all * amps)

    def _look(self, k, tau):
        """Move a path along its curve to where the voltages are now. Returns by how much, or a volt where it was held back."""
        p, at, kind = self.p, k * WIDE, self.kind[k]
        volts, amps = self.volts[k], self.amps[k]
        if kind == DIODE:
            new, old, wide = volts - p[at + 3] * amps, self.x[k], p[at]
            to = _climb(new, old, wide, p[at + 1] - 3 * wide)
            if p[at + 5] > 0:
                to = -_climb(-to, -old, p[at + 7], p[at + 5] - 3 * p[at + 7])
            self.x[k] = to
            if to != new:
                return 1.0
            moved = abs(to - old)
            if moved > CLOSE > moved * self.steep[k]:  # it was flat where it came from, and may be steep here
                slope = p[at + 2] / wide * _grown((to - p[at + 1]) / wide)
                if p[at + 5] > 0:
                    slope += p[at + 6] / p[at + 7] * _grown((-to - p[at + 5]) / p[at + 7])
                return moved * min(1.0, slope / STEEP)
            return moved * self.steep[k]
        if kind == BIPOLAR:
            j = self.mate[k]
            wide, base = p[at + 9], self.amps[j]
            new_x = self.volts[j] - p[at + 5] * base - p[at + 7] * (base + amps)
            new_y = new_x - (volts - p[at + 6] * amps - p[at + 7] * (base + amps))
            old_x, old_y, knee = self.x[k], self.y[k], wide * log(1e-3 / p[at])
            x, y = _climb(new_x, old_x, wide, knee), _climb(new_y, old_y, wide, knee)
            if p[at + 8] > 0:
                x = -_climb(-x, -old_x, .1, p[at + 8] - .3)
            self.x[k], self.y[k] = x, y
            if x != new_x or y != new_y:
                return 1.0
            moved = max(abs(x - old_x) * self.steep[k], abs(y - old_y) * self.steep[j])
            if moved < CLOSE < max(abs(x - old_x), abs(y - old_y)):
                slope = p[at] / wide * max(_grown(x / wide), _grown(y / wide))
                if p[at + 8] > 0:
                    slope += 1e-2 * _grown((-x - p[at + 8]) / .1)
                return max(abs(x - old_x), abs(y - old_y)) * min(1.0, slope / STEEP)
            return moved
        if kind == MOSFET:
            new_x = self.volts[self.mate[k]] - p[at + 3] * amps
            new_y = volts - (p[at + 3] + p[at + 4]) * amps
            old_x, old_y, start = self.x[k], self.y[k], p[at + 1]
            x, y = new_x, new_y
            if x > start + .3 > old_x + .3:
                x = start + .3
            elif old_x >= start and x - old_x > 1 + 2 * (old_x - start):
                x = old_x + 1 + 2 * (old_x - start)
            elif old_x > start > x and old_x > start + .2:
                x = start + (old_x - start) / 4
            most = 2 + 2 * abs(old_y)
            y = max(old_y - most, min(old_y + most, y))
            if y * old_y < 0:  # stop where the drain and the source change places
                y = 0.0
            self.x[k], self.y[k] = x, y
            if x != new_x or y != new_y:
                return 1.0
            moved = max(abs(x - old_x), abs(y - old_y))
            if moved > CLOSE > moved * self.steep[k]:
                over = (max(x, x - y) - start) / p[at + 5]
                slope = p[at] * p[at + 5] * (over if over > 30 else log1p(exp(over)))
                return moved * min(1.0, slope / STEEP)
            return moved * self.steep[k]
        if kind == REGULATOR:
            new, old, wide = self.volts[self.mate[k]], self.x[k], p[at]
            x = _climb(new, old, wide, -p[at + 1] - 5 * wide)
            moved = max(abs(x - old), abs(volts - self.y[k]) * 1e-2)
            self.x[k], self.y[k] = x, volts
            return moved if x == new else 1.0
        if kind == LIGHT:
            old = self.x[k]
            if p[at + 1] <= 0 or old < 0 and volts < 0:
                self.x[k] = volts
                return 0.0
            self.x[k] = 0.0 if old < 0 else volts
            return 1.0 if old < 0 or volts < 0 else abs(volts - old)
        if kind == AMPLIFIER:
            new, old = self.volts[self.mate[k]], self.x[k]
            reach, start = tau * p[at + 1], self.old_one[k]
            before, after = start + reach * tanh(p[at] * old / p[at + 1]), start + reach * tanh(p[at] * new / p[at + 1])
            x = new
            for side in range(2):  # it comes back from its end by way of that very end
                edge = p[at + 2 + side]
                low, high = (before, after) if before < after else (after, before)
                outside = before > edge if side else before < edge
                if outside and low < edge < high and reach > 0:
                    share = max(-.999999, min(.999999, (edge - start) / reach))
                    x = p[at + 1] / p[at] * .5 * log((1 + share) / (1 - share))
            aims = min(p[at + 3], max(p[at + 2], start + reach * tanh(p[at] * x / p[at + 1])))
            y, old_y = volts - aims, self.y[k]
            if x != new:
                y = old_y
            elif y * old_y < 0 and abs(old_y) > p[at + 4] * p[at + 5]:
                y = 0.0
            self.x[k], self.y[k] = x, y
            beyond = (before <= p[at + 2] and after <= p[at + 2]) or (before >= p[at + 3] and after >= p[at + 3])
            moved = abs(y - old_y) if beyond else max(abs(y - old_y), abs(after - before))
            return moved if x == new and y == volts - aims else 1.0
        if kind == MOTOR:
            new = volts - p[at] * amps if tau >= FOREVER else self.y[k] + self.gx[k] * amps
            moved, self.x[k] = abs(new - self.x[k]), new
            return moved
        return 0.0

    # ── one solution ─────────────────────────────────────────────────────────
    def _fill(self, tie):
        """Put every conductance into the matrix. ``tie`` holds each net where it was, for a moment."""
        matrix, spots = self.matrix, self.spots
        for place in range(self.places):
            matrix[place] = 0.0
        for row in range(self.size):  # not all the same, or two halves that mirror each other could never part
            matrix[self.diagonal[row]] = self.base[row] + tie * (1 + .03 * (row % 7))
        for k in range(self.count):
            if not self.on[k]:
                continue
            g, at = self.g[k], 8 * k
            if spots[at] >= 0:
                matrix[spots[at]] += g
            if spots[at + 1] >= 0:
                matrix[spots[at + 1]] += g
            if spots[at + 2] >= 0:
                matrix[spots[at + 2]] -= g
                matrix[spots[at + 3]] -= g
            if self.kind[k] >= BASE and self.mate[k] >= 0:
                g = self.gx[k]
                if spots[at + 4] >= 0:
                    matrix[spots[at + 4]] += g
                if spots[at + 5] >= 0:
                    matrix[spots[at + 5]] -= g
                if spots[at + 6] >= 0:
                    matrix[spots[at + 6]] -= g
                if spots[at + 7] >= 0:
                    matrix[spots[at + 7]] += g

    def _eliminate(self):
        """Gaussian elimination in the planned order. The factors stay in the places that they cleared."""
        matrix = self.matrix
        target = 0
        self.negative = 0
        for step in range(self.size):
            pivot = matrix[self.diagonal[self.order[step]]]
            if pivot < 0:
                self.negative += 1
            if abs(pivot) < 1e-30:
                return False
            first, last = self.upper_from[step], self.upper_from[step + 1]
            for low in range(self.lower_from[step], self.lower_from[step + 1]):
                factor = matrix[self.lower_slot[low]] / pivot
                matrix[self.lower_slot[low]] = factor
                if factor:
                    for up in range(first, last):
                        matrix[self.targets[target + up - first]] -= factor * matrix[self.upper_slot[up]]
                target += last - first
        return True

    def _substitute(self, tie):
        """The voltages, from the currents that everything pushes into each net."""
        right, matrix, given = self.right, self.matrix, self.given
        for row in range(self.size):
            right[row] = self.rest[row] + tie * (1 + .03 * (row % 7)) * self.hold[row]
        for k in range(self.count):
            if not self.on[k]:
                continue
            push = self.push[k] + self.g[k] * (given[self.from_a[k]] - given[self.from_b[k]])
            if self.kind[k] >= BASE and self.mate[k] >= 0:
                push += self.gx[k] * (given[self.from_a[self.mate[k]]] - given[self.from_b[self.mate[k]]])
            if self.row_a[k] >= 0:
                right[self.row_a[k]] -= push
            if self.row_b[k] >= 0:
                right[self.row_b[k]] += push
        for step in range(self.size):
            value = right[self.order[step]]
            if value:
                for low in range(self.lower_from[step], self.lower_from[step + 1]):
                    right[self.lower_row[low]] -= matrix[self.lower_slot[low]] * value
        nodes = self.nodes
        for step in range(self.size - 1, -1, -1):
            row = self.order[step]
            value = right[row]
            for up in range(self.upper_from[step], self.upper_from[step + 1]):
                value -= matrix[self.upper_slot[up]] * nodes[self.upper_col[up]]
            nodes[row] = value / matrix[self.diagonal[row]]
        for k in range(self.count):
            self.volts[k] = ((nodes[self.row_a[k]] if self.row_a[k] >= 0 else 0.0) + given[self.from_a[k]]
                             - (nodes[self.row_b[k]] if self.row_b[k] >= 0 else 0.0) - given[self.from_b[k]])
        for k in range(self.count):
            if not self.on[k]:
                self.amps[k] = 0.0
            elif self.kind[k] >= BASE and self.mate[k] >= 0:
                self.amps[k] = self.g[k] * self.volts[k] + self.gx[k] * self.volts[self.mate[k]] + self.push[k]
            else:
                self.amps[k] = self.g[k] * self.volts[k] + self.push[k]

    def _agree(self, tau, tie):
        """Newton's method. True once every curve is met."""
        fresh = tau != self.solved or tie > 0
        for k in range(self.count):
            if self.kind[k] == CAPACITOR or self.kind[k] == COIL:
                self._bend(k, tau)
        for turn in range(MOST_TRIES):
            self.tries += 1
            for k in range(self.count):
                if self.kind[k] >= MOTOR and self.kind[k] != BASE:
                    self._bend(k, tau)
            if self.curved or fresh:
                self._fill(tie)
                if not self._eliminate():
                    self.solved = -1.0
                    return False
                self.solved = tau if tie == 0 else -1.0
            self._substitute(tie)
            if not self.curved:
                return True
            worst = 0.0
            for k in range(self.count):
                if self.on[k] and self.kind[k] >= MOTOR and self.kind[k] != BASE:
                    moved = self._look(k, tau)
                    if moved != moved:  # it ran away
                        return False
                    worst = max(worst, moved)
            if worst < CLOSE:
                return True
        return False

    def _keep(self):
        """Remember where every curve and net is."""
        count, kept = self.count, self.kept
        for k in range(count):
            kept[k], kept[count + k], kept[2 * count + k], kept[3 * count + k] = self.x[k], self.y[k], self.one[k], self.two[k]
        for row in range(self.size):
            kept[4 * count + row] = self.nodes[row]

    def _return(self, stores):
        count, kept = self.count, self.kept
        for k in range(count):
            self.x[k], self.y[k] = kept[k], kept[count + k]
            if stores:
                self.one[k], self.two[k] = kept[2 * count + k], kept[3 * count + k]
        for row in range(self.size):
            self.nodes[row] = kept[4 * count + row]

    def _settle(self, tau):
        """The voltages for these sources and this step. False when only a shorter step can tell.

        Newton's method also finds a place where a circuit balances on a needle, such as a flip-flop with both sides half
        open. There the matrix has turned over (an odd number of pivots below zero). A real circuit leaves it, because its
        wires hold a little charge. So then, and when no place was found at all, every net gets such a charge for a while.
        """
        if self._agree(tau, 0.0) and not self.negative % 2:
            return True
        if self.amplifies and tau > 2 / CLOCK:
            return False
        self._return(False)
        for row in range(self.size):
            self.hold[row] = self.nodes[row] if abs(self.nodes[row]) < 1e6 else 0.0
        for k in range(self.count):
            if not abs(self.x[k]) + abs(self.y[k]) < 1e6:
                self._start(k)
        tie, good = 1.0, 0
        for turn in range(400):
            if self._agree(tau, tie) and not self.negative % 2:
                still = tie < 1e-9
                for row in range(self.size):
                    self.hold[row] = self.nodes[row]
                if still:
                    break
                good += 1
                tie *= .3 if good > 2 else .7
            else:
                tie *= 5
                good = 0
                for row in range(self.size):
                    self.nodes[row] = self.hold[row]
                for k in range(self.count):
                    if not abs(self.x[k]) + abs(self.y[k]) < 1e6:
                        self._start(k)
                if tie > 1e9:
                    break
        return self._agree(tau, 0.0)

    def save(self, slot):
        """Put aside everything that time changes, and `load` it again. There are two places for it."""
        count, saved, at = self.count, self.saved, slot * (6 * self.count + self.size + 2)
        for k in range(count):
            saved[at + k], saved[at + count + k] = self.x[k], self.y[k]
            saved[at + 2 * count + k], saved[at + 3 * count + k] = self.one[k], self.two[k]
            saved[at + 4 * count + k], saved[at + 5 * count + k] = self.volts[k], self.amps[k]
        for row in range(self.size):
            saved[at + 6 * count + row] = self.nodes[row]
        saved[at + 6 * count + self.size], saved[at + 6 * count + self.size + 1] = self.time, self.step

    def load(self, slot):
        count, saved, at = self.count, self.saved, slot * (6 * self.count + self.size + 2)
        for k in range(count):
            self.x[k], self.y[k] = saved[at + k], saved[at + count + k]
            self.one[k], self.two[k] = saved[at + 2 * count + k], saved[at + 3 * count + k]
            self.volts[k], self.amps[k] = saved[at + 4 * count + k], saved[at + 5 * count + k]
        for row in range(self.size):
            self.nodes[row] = saved[at + 6 * count + row]
        self.time, self.step = int(saved[at + 6 * count + self.size]), int(saved[at + 6 * count + self.size + 1])
        self.solved = -1.0

    def drift(self, k, second):
        """How much a store's charge changes in a second, the way it goes now."""
        p, at, kind = self.p, k * WIDE, self.kind[k]
        if kind == CAPACITOR:
            return 0.0 if second else abs(self.amps[k]) / p[at]
        if kind == COIL:
            return 0.0 if second else abs(self.volts[k] - p[at + 1] * self.amps[k]) / p[at]
        if kind == MOTOR:
            if second:
                return abs(self.amps[k] - p[at + 3] * tanh(self.two[k] / .03)) / p[at + 2]
            return abs(self.volts[k] - p[at] * self.amps[k] - self.two[k]) / p[at + 1]
        return 0.0 if second else p[at + 1]  # an op-amp's output moves as fast as it can

    def restless(self):
        """How fast its stores still change, as a share of what counts as rest."""
        p, worst = self.p, 0.0
        for k in range(self.count):
            kind, at = self.kind[k], k * WIDE
            if kind == CAPACITOR:
                worst = max(worst, abs(self.amps[k]) / 1e-11)
            elif kind == COIL:
                volts = self.volts[k] - p[at + 1] * self.amps[k]
                worst = max(worst, abs(volts) / (2e-6 * max(1.0, abs(self.volts[k]))))
            elif kind == MOTOR:
                pull = self.amps[k] - p[at + 3] * tanh(self.two[k] / .03)
                worst = max(worst, abs(pull) / p[at + 2] / 2e-4, abs(self.volts[k] - p[at] * self.amps[k] - self.two[k]) / 1e-5)
            elif kind == AMPLIFIER:
                gap = self.volts[self.mate[k]]
                if not (self.one[k] >= p[at + 3] - 1e-9 and gap > 0 or self.one[k] <= p[at + 2] + 1e-9 and gap < 0):
                    worst = max(worst, abs(gap) / 1e-9)
        return worst

    def settle(self, steady=True):
        """Solve the circuit at once: as it ends up (capacitors full, coils only wire), or at this very instant."""
        self._sources(0.0)
        for k in range(self.count):
            self.old_one[k], self.old_two[k] = self.one[k], self.two[k]
        self._keep()
        if not self._settle(FOREVER if steady else 0.0):
            self._recover()

    def _recover(self):
        """Go back to before a try that ended in no number at all. A meter shows 0 for a moment then, and the circuit goes on."""
        lost = False
        for k in range(self.count):
            lost = lost or not abs(self.volts[k]) + abs(self.amps[k]) < FOREVER
        if lost:
            self._return(True)
            self.solved = -1.0
            for k in range(self.count):
                self.volts[k] = self.amps[k] = 0.0
                if not abs(self.x[k]) + abs(self.y[k]) < 1e6:
                    self._start(k)
            for row in range(self.size):
                if not abs(self.nodes[row]) < 1e6:
                    self.nodes[row] = 0.0

    # ── through time ─────────────────────────────────────────────────────────
    def _sources(self, passed):
        """What drives the group, so many cycles into the present step. No source jumps within one."""
        now = self.time
        for source in range(self.sources):
            shape = self.shape[source]
            if shape == STEADY:
                # It stays where its slope ends, also when the next step of an AC supply is late.
                self.given[source] = self.level[source] + self.slope[source] * min(now - self.begin[source] + passed, self.width[source])
                continue
            turn = (now - self.begin[source]) / self.period[source]
            turn -= floor(turn + 1e-9)
            if shape == PULSE:
                self.given[source] = self.high[source] if turn * self.period[source] < self.width[source] - .01 else self.level[source]
                continue
            turn += passed / self.period[source]
            if shape == SINE:
                self.given[source] = self.level[source] + self.high[source] * sin(6.283185307179586 * turn)
            else:
                turn -= floor(turn)
                turn = 4 * turn if turn < .25 else 2 - 4 * turn if turn < .75 else 4 * turn - 4
                self.given[source] = self.level[source] + self.high[source] * turn
        for k in range(self.count):
            if self.gate_period[k] > 0:
                on = 1 if now % self.gate_period[k] < self.gate_width[k] else 0
                if on != self.on[k]:
                    self.on[k], self.solved = on, -1.0

    def _edge(self):
        """Cycles until the next pulse begins or ends, or 0 without any."""
        found = 0.0
        for number in range(self.sources + self.count):
            k = number - self.sources
            if k < 0:
                if self.shape[number] == STEADY:
                    continue
                period = self.period[number]
                at = (self.time - self.begin[number]) / period
                at = (at - floor(at + 1e-9)) * period
                if self.shape[number] == PULSE:
                    width = self.width[number]
                    left = width - at if at < width - .01 else period - at
                else:  # its bends count as edges, and a few steps have to fit into it
                    width = period / (4 if self.shape[number] == TRIANGLE else 24)
                    left = width - (at + 1e-6 * period) % width
            else:
                period = self.gate_period[k]
                if period <= 0:
                    continue
                at = self.time % period
                left = self.gate_width[k] - at if at < self.gate_width[k] else period - at
            if left > 0 and (not found or left < found):
                found = left
        return found

    def _store(self, k, tau):
        """What a store holds after a part of a step, in ``one`` and ``two``."""
        p, at, kind = self.p, k * WIDE, self.kind[k]
        if kind == CAPACITOR:
            self.one[k] = self.old_one[k] + self.amps[k] * tau / p[at]
        elif kind == COIL:
            self.one[k] = self.amps[k]
        elif kind == MOTOR:
            self.one[k], self.two[k] = self.amps[k], self.x[k]
        elif kind == AMPLIFIER:
            self.one[k] = min(p[at + 3], max(p[at + 2], self.old_one[k] + tau * p[at + 1] * tanh(p[at] * self.x[k] / p[at + 1])))

    def _go(self, cycles):
        """Take one step. Its error, as a share of what is allowed, is in ``error``. False when it has no answer."""
        count, p = self.count, self.p
        seconds = cycles / CLOCK
        tau = GAMMA * seconds
        for k in range(count):
            self.old_one[k], self.old_two[k] = self.one[k], self.two[k]
        self._sources(GAMMA * cycles)
        if not self._settle(tau):
            return False
        kept, half = self.kept, 4 * count + self.size
        for k in range(count):
            kept[half + k], kept[half + count + k] = self.volts[k], self.amps[k]
        first = (1 - GAMMA) / GAMMA  # how far the second part starts beyond the beginning, in steps of the first
        for k in range(count):
            if CAPACITOR <= self.kind[k] <= MOTOR or self.kind[k] == AMPLIFIER:
                self._store(k, tau)
                self.old_one[k] += first * (self.one[k] - self.old_one[k])
                self.old_two[k] += first * (self.two[k] - self.old_two[k])
                if self.kind[k] == AMPLIFIER:
                    self.old_two[k] = 0.0
        self._sources(cycles)
        if not self._settle(tau):
            return False
        self.error = 0.0
        for k in range(count):
            kind = self.kind[k]
            if CAPACITOR <= kind <= MOTOR or kind == AMPLIFIER:
                before, before_two = kept[2 * count + k], kept[3 * count + k]
                self._store(k, tau)
                # Both parts of the step tell how fast the store changes. Where they differ, the step was long.
                bent = abs((self.one[k] - self.old_one[k]) - (self.old_one[k] - before) / first)
                top = max(abs(self.one[k]), abs(before))
                if kind == CAPACITOR:
                    allowed = 2e-3 + 5e-3 * top
                elif kind == AMPLIFIER:
                    allowed = 6e-3 + 5e-3 * top
                elif kind == COIL:
                    allowed = 5e-6 + 1.2e-2 * top
                else:
                    allowed = 4e-3 * p[k * WIDE + 3] + 2e-2 * top
                    bent = max(bent, abs((self.two[k] - self.old_two[k]) - (self.old_two[k] - before_two) / first) / 3e-2 * allowed)
                self.error = max(self.error, bent / allowed)
        return True

    def _note(self, cycles):
        """Add a step to the pieces of time that a meter sees, as the mean volts and amps of every path."""
        count, kept, half = self.count, self.kept, 4 * self.count + self.size
        if self.pieces == PIECES:
            self._merge()
        at = self.pieces * count
        self.lengths[self.pieces] = cycles
        for k in range(count):
            self.sum_v[at + k] = (1 - GAMMA) * kept[half + k] + GAMMA * self.volts[k]
            self.sum_a[at + k] = (1 - GAMMA) * kept[half + count + k] + GAMMA * self.amps[k]
        self.pieces += 1

    def _merge(self):
        """Make room among the pieces: neighbors that hardly differ become one, so that a spike keeps its height."""
        count, sum_v, sum_a, lengths = self.count, self.sum_v, self.sum_a, self.lengths
        total = 0.0
        for piece in range(PIECES - 1):
            a, b, apart = piece * count, (piece + 1) * count, 0.0
            for k in range(count):
                apart += (sum_v[a + k] - sum_v[b + k]) * (sum_v[a + k] - sum_v[b + k])
            self.loss[piece] = apart * lengths[piece] * lengths[piece + 1] / (lengths[piece] + lengths[piece + 1])
            total += self.loss[piece]
        most = total / (PIECES - 1) * (1 + 1e-9)
        self.loss[PIECES - 1] = FOREVER
        into = piece = 0
        while piece < PIECES:
            a, to = piece * count, into * count
            if self.loss[piece] <= most:
                b, first, second = a + count, lengths[piece], lengths[piece + 1]
                for k in range(count):
                    sum_v[to + k] = (sum_v[a + k] * first + sum_v[b + k] * second) / (first + second)
                    sum_a[to + k] = (sum_a[a + k] * first + sum_a[b + k] * second) / (first + second)
                lengths[into] = first + second
                piece += 2
            else:
                for k in range(count):
                    sum_v[to + k], sum_a[to + k] = sum_v[a + k], sum_a[a + k]
                lengths[into] = lengths[piece]
                piece += 1
            into += 1
        self.pieces = min(into, PIECES - 1)

    def gather(self, most):
        """Make so many pieces of them at most. Those that hardly differ become one, also with others between them."""
        count, sum_v, sum_a, lengths = self.count, self.sum_v, self.sum_a, self.lengths
        while self.pieces > most:
            least, into, other = FOREVER, 0, 1
            for first in range(self.pieces - 1):
                for second in range(first + 1, min(self.pieces, first + 17)):  # so that many of them do not take long
                    a, b, apart = first * count, second * count, 0.0
                    for k in range(count):
                        apart += (sum_v[a + k] - sum_v[b + k]) * (sum_v[a + k] - sum_v[b + k])
                    apart *= lengths[first] * lengths[second] / (lengths[first] + lengths[second])
                    if apart < least:
                        least, into, other = apart, first, second
            self.pieces -= 1
            a, b, last = into * count, other * count, self.pieces * count
            for k in range(count):
                sum_v[a + k] = (sum_v[a + k] * lengths[into] + sum_v[b + k] * lengths[other]) / (lengths[into] + lengths[other])
                sum_a[a + k] = (sum_a[a + k] * lengths[into] + sum_a[b + k] * lengths[other]) / (lengths[into] + lengths[other])
                sum_v[b + k], sum_a[b + k] = sum_v[last + k], sum_a[last + k]
            lengths[into] += lengths[other]
            lengths[other] = lengths[self.pieces]

    def flows(self):
        """What every path carried in these pieces, as [(share of the time, volts, amps), ...], and the cycles they took."""
        total = 0.0
        for piece in range(self.pieces):
            total += self.lengths[piece]
        found = []
        for k in range(self.count):
            found.append([(self.lengths[piece] / total, self.sum_v[piece * self.count + k], self.sum_a[piece * self.count + k])
                          for piece in range(self.pieces)])
        return found, total

    def _over(self, w):
        """By how many volts this watch has what it waits for, or below zero how many are missing."""
        row, other = self.watch_row[w], self.watch_other[w]
        volts = (self.nodes[row] if row >= 0 else 0.0) + self.given[self.watch_from[w]] - self.watch_volts[w]
        volts -= self.watch_gain[w] * ((self.nodes[other] if other >= 0 else 0.0) + self.given[self.watch_other_from[w]])
        return volts * self.watch_side[w]

    def _crossed(self):
        """The first watch that has what it waits for, or -1."""
        for w in range(self.watched):
            if self._over(w) >= 0:
                return w
        return -1

    def beyond(self):
        """The same at this very moment, before any time goes on."""
        self._sources(0.0)
        return self._crossed()

    def advance(self, until, longest, whole):
        """Go on to this cycle, or to where a watch gets what it waits for. Returns the number of that watch, or -1.

        Each step is as long as its error allows. Without ``whole`` a last piece that is shorter than a step waits.
        """
        while self.time < until:
            left = until - self.time
            step = min(self.step, longest)
            edge = self._edge()
            if edge > 0:
                step = min(step, max(1, int(edge + .5)))
            if step > left:
                if not whole:
                    break
                step = left
            self._keep()
            for w in range(self.watched):
                self.watch_was[w] = self._over(w)
            planned = step
            while True:
                found = self._go(step)
                if found and (self.error <= 1 or step <= 1):
                    break
                self._return(True)
                self.solved = -1.0
                if not found and step <= 1:
                    self._go(step)
                    self._recover()
                    break
                step = max(1, step // 4 if not found or self.error > 8 else step // 2)
            hit = self._crossed() if self.watched else -1
            if hit >= 0 and step > 1:
                step, hit = self._approach(hit, step)
            if not self.quiet:
                self._note(step)
            self.time += step
            if self.traced > 0 and not self.quiet:
                self._trace()
            if step < planned:
                self.step = step
            elif self.error < .2 and planned == min(self.step, longest):
                self.step = min(2 * self.step, longest)
            if edge > 0 and abs(edge - step) < 1 and self.jumps:
                self.step = max(1, min(self.step, 64))  # something switches now
            if hit >= 0:
                self.step = max(1, min(self.step, 64))
                return hit
        return -1

    def _trace(self):
        if self.traces == TRACE:  # every other one is left out
            for at in range(TRACE // 2):
                self.trace_time[at] = self.trace_time[2 * at + 1]
                self.trace_volts[2 * at], self.trace_volts[2 * at + 1] = self.trace_volts[4 * at + 2], self.trace_volts[4 * at + 3]
            self.traces = TRACE // 2
        self.trace_time[self.traces] = self.time
        for number in range(self.traced):
            self.trace_volts[2 * self.traces + number] = self.nodes[self.trace_row[number]]
        self.traces += 1

    def _approach(self, hit, step):
        """Find the step at whose end a watch just got what it waits for."""
        low, high = 0, step
        below, above = min(0.0, self.watch_was[hit]), self._over(hit)
        for turn in range(24):
            if high - low <= 1 or above < 1e-7:
                break
            share = below / (below - above) if turn % 3 < 2 and above > below else .5
            middle = min(high - 1, max(low + 1, low + int((high - low) * share + 1)))
            self._return(True)
            self._go(middle)
            value = self._over(hit)
            if value >= 0:
                high, above = middle, value
            else:
                low, below = middle, value
        self._return(True)
        self._go(high)
        return high, max(hit, self._crossed())
