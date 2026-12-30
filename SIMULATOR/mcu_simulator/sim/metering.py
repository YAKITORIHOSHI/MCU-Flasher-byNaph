"""How many volts, amperes and watts each part of a running circuit receives or delivers.

What a resistor, LED, diode or capacitor carries comes from the solver, and what a module draws from its datasheet. The
current through everything that joins two nets without resistance, such as an ammeter, a pressed button, a supply or a
board's pin, follows from Kirchhoff's current law: what flows into a net also flows out of it.
"""

from collections import defaultdict
from dataclasses import dataclass
from itertools import accumulate, chain
from math import copysign, sqrt

from .circuit import LEAK_SIEMENS, invert
from .parts.base import PoweredPart
from .parts.analog import AmplifierIC, OptocouplerIC, Regulator
from .parts.basic import ButtonPart, BuzzerPart, SlideSwitchPart
from .parts.capacitors import CapacitorPart
from .parts.keypads import KeypadPart
from .parts.integrated import SUPPLIES, ACSupply, DCSupply, LogicIC
from .parts.switches import ContactPart
from .parts.transistors import Transistor
from .parts.meter import MultimeterPart, amount
from .parts.motors import RelayPart
from .parts.transformers import TransformerPart
from .pinhub import AC_PHASES, MCU, board_pin, native_pin, net_roots
from .power import usb_amps

try:
    from math import sumprod
except ImportError:  # before Python 3.12
    def sumprod(first, second):
        return sum(a * b for a, b in zip(first, second))


@dataclass(frozen=True)
class Reading:
    volts: float
    amps: float
    watts: float
    ac: bool = False  # volts and amps are effective values (RMS)
    gives: bool = False  # it feeds others

    def texts(self) -> tuple[str, str, str]:
        kind = " AC" if self.ac else ""
        return amount(self.volts, "V") + kind, amount(self.amps, "A") + kind, amount(self.watts, "W")

    def text(self) -> str:
        return " · ".join(self.texts())


class Wave:
    """A value through time, as one number for each piece of the measured span."""

    def __init__(self, shares, values):
        self.shares, self.values = shares, values

    def mean(self, other=None) -> float:
        values = self.values if other is None else [a * b for a, b in zip(self.values, other.values)]
        return sumprod(self.shares, values)

    def halves(self) -> list[float]:
        """The averages of the first and the second half of the span."""
        found, passed = [0.0, 0.0], 0.0
        for share, value in zip(self.shares, self.values):
            found[passed + share / 2 > .5] += 2 * share * value
            passed += share
        return found

    def shown(self) -> tuple[float, bool]:
        """What a meter displays: the average, or the effective value once the current keeps turning around."""
        mean, effective = self.mean(), sqrt(self.mean(self))
        low, high = -min(self.values), max(self.values)
        # The next to nothing that leaks through a diode backward does not make its pulses alternating current.
        alternating = min(low, high) > 1e-3 * max(low, high) and abs(mean) < .5 * effective
        return (effective, True) if alternating else (mean, False)


class Currents:
    """The currents of one moment, or of one cycle where the circuit repeats itself."""

    def __init__(self, engine):
        self.engine, self.hub = engine, engine.hub
        parts = engine.parts.values()
        contacts = ButtonPart, MultimeterPart, SlideSwitchPart, RelayPart, ContactPart
        open_links = {(part.id, link) for part in parts if isinstance(part, contacts) for link in part.internal_connections()}
        # The nets again, with every ammeter, button, switch and relay contact taken out.
        links = (((part.id, a), (part.id, b)) for part in parts for a, b in (
            part.fixed_connections() if isinstance(part, contacts) else part.internal_connections()))
        self._roots = net_roots(chain(engine.wires, links))
        now = self.hub._now()
        self._lately = {branch: branch.lately(now) for branches in self.hub.part_branches.values() for branch in branches}
        self._grids = {branch: tuple([piece[0] for piece in pieces]) for branch, pieces in self._lately.items()}
        self._cuts = self._time_grid()
        self._places = {grid: self._place(grid) for grid in set(self._grids.values())}
        self._shares = [end - start for start, end in zip([0.0, *self._cuts], self._cuts)]
        self._rows, self._edges, self._flows = {}, {}, defaultdict(lambda: [0.0] * len(self._shares))
        for uid, (a, b) in open_links:
            fixed = {pair for pair in engine.parts[uid].fixed_connections()}
            if (a, b) not in fixed:
                part = engine.parts[uid]
                key = (uid, a, b) if isinstance(part, KeypadPart) else (uid, a) if isinstance(part, (RelayPart, ContactPart)) else uid
                self._edges[key] = self._row((uid, a)), self._row((uid, b))
        self._add_parts()
        self._add_boards()
        self._solve()

    def _root(self, end):
        return self._roots.get(end, end)

    def _row(self, end) -> int:
        """The place of a net, or of a board or supply as a whole, in the equations."""
        return self._rows.setdefault(self._root(end), len(self._rows))

    def _time_grid(self) -> list:
        """Where the pieces of time end that every branch is constant in."""
        ac = any(isinstance(part, ACSupply) and part.levels for part in self.engine.parts.values())
        cuts = {round(phase / AC_PHASES, 9) for phase in range(1, AC_PHASES)} if ac else set()
        for grid in set(self._grids.values()):  # the same for all paths of one part of the circuit
            cuts.update([round(end, 9) for end in accumulate(grid)])
        return [*sorted(cut for cut in cuts if 0 < cut < 1 - 1e-8), 1.0]

    def _place(self, grid) -> list:
        """Which of the pieces that take these shares of the time goes on in each piece that all branches agree on."""
        ends, at, places = [round(end, 9) for end in accumulate(grid)], 0, []
        for cut in self._cuts:
            while at < len(ends) - 1 and ends[at] < cut:
                at += 1
            places.append(at)
        return places

    def _wave(self, values) -> Wave:
        """The values in the steps of an AC cycle, laid over the time that all branches agree on."""
        return Wave(self._shares, [values[at] for at in self._place((1 / AC_PHASES,) * AC_PHASES)])

    def _waves(self, branch) -> tuple[Wave, Wave]:
        pieces, places = self._lately[branch], self._places[self._grids[branch]]
        if not pieces:
            return Wave(self._shares, [0.0] * len(places)), Wave(self._shares, [0.0] * len(places))
        return Wave(self._shares, [pieces[at][1] for at in places]), Wave(self._shares, [pieces[at][2] for at in places])

    def _push(self, start, end, amps) -> None:
        """Known current from one net to another, through a part."""
        amps = amps if isinstance(amps, list) else [amps] * len(self._shares)
        for row, sign in ((self._row(start), -1), (self._row(end), 1)):
            self._flows[row] = [flow + sign * value for flow, value in zip(self._flows[row], amps)]

    def _add_parts(self) -> None:
        engine = self.engine
        self._waves_of = {}
        for uid, part in engine.parts.items():
            if part.broken or not self.hub.live:
                continue
            self._waves_of[uid] = waves = [(branch, *self._waves(branch)) for branch in self.hub.part_branches.get(uid, ())]
            for branch, _, amps in waves:
                self._push((uid, branch.pins[0]), (uid, branch.pins[1]), amps.values)
            if isinstance(part, SUPPLIES) and not getattr(part, "floats", False):
                line, ground = part.SOURCE, "GND"
                if self.hub.term_net[uid, line] != self.hub.term_net[uid, ground]:
                    self._edges[uid] = self._row((uid, ground)), self._row((uid, line))
                elif isinstance(part, ACSupply):
                    self._push((uid, ground), (uid, line), self._wave([copysign(amps, volts) for volts, amps in part.waves]).values)
                else:  # a short circuit takes whatever the supply lets through
                    self._push((uid, ground), (uid, line), part.amps)
            elif isinstance(part, PoweredPart) and (amps := self._module(part)[1]):
                self._push((uid, "VCC"), (uid, "GND"), amps)
                if isinstance(part, Regulator) and part.is_on:
                    self._edges[uid] = self._row((uid, "GND")), self._row((uid, "V+"))
            elif isinstance(part, BuzzerPart) and part.active:
                self._push((uid, "S"), (uid, "GND"), part.SOUND_AMPS)
            if isinstance(part, LogicIC):
                if own := part.load_amps(part.supply_volts):
                    self._push((uid, "VCC"), (uid, "GND"), own)
                for pin, role in (part.terminals() | part.INNER).items():
                    level, _ = part.pin_drive(pin)
                    if level is None and role.get("kind") == "analog" and part._analog_volts is not None:
                        level = 1
                    if level is not None:
                        self._edges[uid, pin] = self._row((uid, part.feeds(pin) if level else "GND")), self._row((uid, pin))

    def _module(self, part) -> tuple[float, float]:
        volts = self.hub.supply_voltage(part.id, implicit=False)
        return volts, part.load_amps(volts) if volts else 0.0

    def _add_boards(self) -> None:
        """A board is one place that all its pins lead to. USB brings its power, so what leaves it also comes back."""
        engine, self._pins = self.engine, defaultdict(list)
        for key, state in self.hub.mcu.items():
            end, pin = (MCU, key), native_pin(key)
            if end not in self._roots:
                continue
            uid = engine.board_of(key)
            power = engine.board_power.get(uid)
            if power is not None and power.shorted == pin:
                self._push((MCU, board_pin(uid, "GND")), end, usb_amps(engine.board_keys[uid]))
            if power is None or not power.ready or pin != "GND" and state["mode"] != "out" and not state["pull"]:
                continue
            board = ("board", "usb" if uid in self.hub.usb_boards else uid)
            self._edges[end] = self._row(board), self._row(end)
            self._pins[uid].append(end)

    def _solve(self) -> None:
        for _ in range(3):  # a board that another board feeds adds to what that one delivers
            self._answer = self._settle()
            drawn = {}
            for uid, power in self.engine.board_power.items():
                if power.ready and power.source != "USB" and uid in self._pins:
                    given = sum(max(0.0, self.edge((MCU, key[1])).mean()) for key in self._pins[uid] if native_pin(key[1]) != "GND")
                    drawn[uid] = self.engine.board_draw(uid), given
            if drawn == getattr(self, "_drawn", {}):
                break
            before, self._drawn = getattr(self, "_drawn", {}), drawn
            for uid, (own, given) in drawn.items():
                old_own, old_given = before.get(uid, (0.0, 0.0))
                source = MCU, board_pin(uid, self.engine.board_power[uid].source)
                self._push(source, (MCU, board_pin(uid, "GND")), own - old_own)
                self._push(source, ("board", "usb" if uid in self.hub.usb_boards else uid), given - old_given)

    def _settle(self) -> dict:
        """The current through every edge. A net that one edge leads to sends all of its current that way."""
        flows = {row: list(amps) for row, amps in self._flows.items()}
        still = [0.0] * len(self._shares)
        edges, around, found = dict(self._edges), defaultdict(set), {}
        for key, (a, b) in self._edges.items():
            if a == b:
                del edges[key]
                continue
            around[a].add(key)
            around[b].add(key)
        ends = [row for row, keys in around.items() if len(keys) == 1]
        for row in ends:
            if not around[row]:
                continue
            key, = around[row]
            a, b = edges.pop(key)
            other = b if row == a else a
            carried = flows.get(row, still)
            found[key] = carried if row == a else [-amps for amps in carried]
            flows[other] = [mine + more for mine, more in zip(flows.get(other, still), carried)]
            around[row].clear()
            around[other].discard(key)
            if len(around[other]) == 1:
                ends.append(other)
        # What is left lies in loops, such as two GND wires to the same net. Those share the current evenly.
        rows = {row: index for index, row in enumerate(dict.fromkeys(row for pair in edges.values() for row in pair))}
        matrix = [[LEAK_SIEMENS * 1e3 if row == col else 0.0 for col in range(len(rows))] for row in range(len(rows))]
        for a, b in (tuple(rows[row] for row in pair) for pair in edges.values()):
            matrix[a][a] += 1
            matrix[b][b] += 1
            matrix[a][b] -= 1
            matrix[b][a] -= 1
        pushed = [flows.get(row, still) for row in rows]
        volts = [[sum(share * flow[step] for share, flow in zip(line, pushed)) for step in range(len(still))]
                 for line in invert(matrix)]
        for key, (a, b) in edges.items():
            found[key] = [first - second for first, second in zip(volts[rows[a]], volts[rows[b]])]
        return found

    def edge(self, key) -> Wave:
        """The current through an ammeter or button, out of a supply's first terminal, or out of a board's pin."""
        return Wave(self._shares, self._answer.get(key) or [0.0] * len(self._shares))

    # ── readings ─────────────────────────────────────────────────────────────
    def part(self, uid) -> Reading | None:
        """What a part receives, or what a supply gives. None for one that only connects."""
        part = self.engine.parts[uid]
        if part.broken or not self.hub.live:
            return Reading(0.0, 0.0, 0.0, gives=part.GIVES)
        if isinstance(part, SUPPLIES) and not getattr(part, "floats", False):
            return self._supply(part)
        if isinstance(part, (ButtonPart, SlideSwitchPart)):
            amps, ac = self.edge(uid).shown()
            return Reading(0.0, abs(amps), 0.0, ac)
        if isinstance(part, ContactPart):  # all that goes through its contacts together
            shown = [self.edge((uid, *link) if isinstance(part, KeypadPart) else (uid, link[0])).shown() for link in part.internal_connections()]
            return Reading(0.0, sum(abs(amps) for amps, _ in shown), 0.0, any(ac for _, ac in shown))
        if part.ONLY_JOINS or part.KIND == "multimeter":
            return None
        if isinstance(part, Transistor):  # what lies across it, what it lets through, and the heat
            waves = [wave for wave in self._waves_of.get(uid, ()) if wave[0].index == part.LOAD]
            (volts, ac), (amps, _) = (waves[0][1].shown(), waves[0][2].shown()) if waves else ((0.0, False), (0.0, False))
            return Reading(volts, amps, part.watts, ac)
        if isinstance(part, TransformerPart):  # what its primary takes in
            if not (waves := {branch.index: wave for branch, *wave in self._waves_of.get(uid, ())}):
                return Reading(0.0, 0.0, 0.0)
            (wire, amps), (core, _) = waves[0], waves.get(1, (Wave(self._shares, [0.0] * len(self._shares)), None))
            volts = Wave(self._shares, [a + b for a, b in zip(wire.values, core.values)])
            return Reading(volts.shown()[0], amps.shown()[0], volts.mean(amps), volts.shown()[1])
        if part.STACKS:
            state = part.state()
            return Reading(state["volts"], state["amps"], state["volts"] * state["amps"], gives=True)
        if (waves := self._waves_of.get(uid)) and not (isinstance(part, LogicIC) and not isinstance(part, OptocouplerIC) or isinstance(part, BuzzerPart) and not part.TONE):
            shown = [(volts.shown(), amps.shown(), volts.mean(amps)) for _, volts, amps in waves]
            (volts, ac), _, _ = max(shown, key=lambda row: abs(row[0][0]))
            if isinstance(part, CapacitorPart):  # it gives back what it took, so a whole cycle only costs what its own resistance loses
                (_, _, amps), = waves
                return Reading(volts, amps.shown()[0], abs(volts * amps.mean()) + part.OHMS * amps.mean(amps), ac)
            if part.KIND in ("rgbled", "seven-segment", "pot"):
                total = max if part.KIND == "pot" else sum
                return Reading(sum(row[0][0] for row in shown) if part.KIND == "pot" else volts,
                               total(abs(row[1][0]) for row in shown), sum(row[2] for row in shown), ac)
            return Reading(volts, sum(abs(row[1][0]) if row[1][1] else row[1][0] * (1 if branch.pins[0] == waves[0][0].pins[0] else -1)
                                      for (branch, *_), row in zip(waves, shown)), abs(sum(row[2] for row in shown)), ac)
        if isinstance(part, BuzzerPart):
            volts, amps = self.hub.volts((uid, "S")) - self.hub.volts((uid, "GND")), part.SOUND_AMPS if part.active else 0.0
            if part.pulsed:  # the sketch switches it on and off
                volts = self.hub.nets[self.hub.term_net[uid, "S"]].nominal / 2
        elif isinstance(part, AmplifierIC):
            _, volts, amps = next((wave for wave in self._waves_of.get(uid, ()) if wave[0].index == part.LOAD), (None, None, None))
            volts, amps = (volts.mean(), amps.mean()) if volts else (0.0, 0.0)
        elif isinstance(part, LogicIC):
            return self._chip(part)
        elif isinstance(part, PoweredPart):
            volts, amps = self._module(part)
        else:
            return None
        return Reading(volts, amps, volts * amps)

    def _chip(self, part) -> Reading:
        """What a chip takes in at all of its supply pins, with the volts of the one that gives it the most, such as an L293D's motor supply."""
        uid, takes = part.id, {pin: 0.0 for pin in ("VCC", "VCC2", "VCCB") if (part.id, pin) in self.hub.term_net}
        takes["VCC"] = part.load_amps(part.supply_volts)
        for pin in (*part.terminals(), *part.INNER):
            if (uid, pin) in self._edges:
                takes[part.feeds(pin)] += max(0.0, self.edge((uid, pin)).mean())
        for branch, _, amps in self._waves_of.get(uid, ()):
            for pin, sign in zip(branch.pins, (1, -1)):
                if pin in takes:
                    takes[pin] += sign * amps.mean()
        volts = {pin: part.supply_volts if pin == "VCC" else self.hub.supply_voltage(uid, pin, implicit=False) for pin in takes}
        most = max(takes, key=lambda pin: volts[pin] * takes[pin])
        return Reading(volts[most], sum(takes.values()), sum(volts[pin] * takes[pin] for pin in takes))

    def _supply(self, part) -> Reading:
        amps, ac = self.edge(part.id).shown()
        if part.mode in ("CC", "CP") or not amps:  # at its limit, or into a short circuit
            state = part.state()
            return Reading(state["volts"], state["amps"] or 0.0, state["watts"] or 0.0, "hertz" in state, True)
        if isinstance(part, DCSupply):
            return Reading(part.output_voltage, amps, part.output_voltage * amps, gives=True)
        if part.INNER:  # behind its own resistance, so its terminals tell
            (_, _, amps), (_, volts, _) = self._waves_of[part.id]
            (shown, ac), (through, _) = volts.shown(), amps.shown()
            return Reading(shown, through, abs(volts.mean(amps)), ac, True)
        volts = self._wave(part.levels)
        return Reading(round(sqrt(volts.mean(volts)), 4), sqrt((wave := self.edge(part.id)).mean(wave)), abs(volts.mean(wave)), True, True)

    def board(self, uid) -> tuple[Reading, Reading]:
        """What a board takes in, and what its pins and supply outputs hand on."""
        power = self.engine.board_power.get(uid)
        if power is None or not power.ready:
            return Reading(0.0, 0.0, 0.0), Reading(0.0, 0.0, 0.0, gives=True)
        volts, given, watts = power.volts, 0.0, 0.0
        for end in self._pins.get(uid, ()):
            if native_pin(end[1]) != "GND" and (amps := self.edge(end).mean()) > 1e-9:
                net = self.hub.nets[self.hub.term_net[end]]
                given += amps
                watts += amps * (net.high if net.pwm else net.source or self.hub._board_volts(end[1]))  # it gives while it is on
        rail = next((rail for rail in self.engine.usb_rails if uid in rail.uids), None)
        amps = self.engine.board_draw(uid) + given
        if rail is not None and len(rail.boards) == 1:
            volts, amps = rail.reading.volts, rail.reading.amps
        return Reading(volts, amps, volts * amps), Reading(watts / given if given else 0.0, given, watts, gives=True)

    def meter(self, part) -> tuple[Reading | None, bool]:
        """What a multimeter reads between its leads, and whether that is more than it can show."""
        volts = next((wave for _, wave, _ in self._waves_of.get(part.id, ())), Wave(self._shares, [0.0] * len(self._shares)))
        if not part.in_series:
            shown, ac = volts.shown()
            return Reading(shown, 0.0, 0.0, ac), False
        amps, ac = (wave := self.edge(part.id)).shown()
        shown, volts_ac = volts.shown()
        return Reading(shown, amps, abs(volts.mean(wave)), ac or volts_ac), abs(amps) > part.MOST_AMPS
