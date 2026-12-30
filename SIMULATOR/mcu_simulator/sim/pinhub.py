"""Pin hub: wire nets between the MCU and part terminals.

A net joins MCU board pins and part terminals through wires. Each net resolves
one electrical story:

- driven: a supply, an output or a PWM pin sets its voltage. Two that disagree
  raise a short flag (the GUI paints those wires hot). A supply or ground wins
  over a pin, and two supplies leave no level.
- solved: nothing drives it, but resistors, LEDs or pull-ups lead to it. Its
  voltage follows from Kirchhoff's current law, see `sim/circuit.py`.
- loose: nothing holds it at all. It drifts, so an input reads HIGH and LOW at
  random until a pull-up or pull-down holds it.

Subscribers (parts) are called on every relevant change with the simulation
time in cycles, which is what pulse-measuring parts (servo, DHT22, HC-SR04)
key off.
"""

from __future__ import annotations

from collections import defaultdict, deque
from itertools import chain, product

from .circuit import LED_DROP, on_grid
from .solver import core as solver
from .solver import laws
from .transient import AIR_VOLTS, SHORT_PHASE, Charging, Equations
from .waves import Wave

MCU = "mcu"
JUNCTION = "junction"
# Board supply outputs. Two different rails on one net fight like any short.
RAIL_VOLTS = {"5V": 5.0, "3V3": 3.3}
PULL_SIEMENS = 1 / 35_000  # a pin's internal pull-up or pull-down
INPUT_HIGH_VOLTS = 2.2  # an input above this reads HIGH
LOW_LOGIC_VOLTS = 3.6  # up to here a supply counts as 3.3 V
TIE_SIEMENS = 1e-10  # keeps a supply without a common ground solvable
FEED_SECONDS = .05  # what a module sees of a supply that ripples: longer than one wave of 50 Hz
FEED_STEP = .03  # volts, so that ripple does not count as a change
IDLE_SIEMENS = 1e-6  # what a supply pin takes in before the engine has worked out its load
HELD_VOLTS = .5  # a net that moves less than this with the air around it is held
DRIFT_CYCLES = 48_000  # a loose wire heads for another voltage every 3 ms
AC_PHASES = 40  # steps in one cycle of an AC supply
SEEN_VOLTS = 5e-4  # a charging net tells its parts about steps from here on
MAX_PULSING = 4  # PWM outputs told apart in one group of joined nets
MOST_ROUNDS = 128  # of answers to one change, so that a loop without any delay ends
MOST_THRESHOLDS = 4000  # reached in one go. What oscillates faster than that falls behind
LOOK_AHEAD = 8192  # cycles, longer than the engine's step from one look to the next
METER_WINDOW = 1_600_000  # cycles: a meter averages what switches at least twice in 0.1 s
METER_PIECES = 300  # solved steps in one such average


def board_pin(board_id, pin):
    return pin if board_id == MCU else (board_id, pin)


def native_pin(key):
    return key[1] if isinstance(key, tuple) else key


def net_roots(connections):
    """Map each terminal in a set of direct connections to its electrical net."""
    parent = {}

    def find(terminal):
        parent.setdefault(terminal, terminal)
        while parent[terminal] != terminal:
            parent[terminal] = parent[parent[terminal]]
            terminal = parent[terminal]
        return terminal

    for a, b in connections:
        first, second = find(a), find(b)
        if first != second:
            parent[second] = first
    return {terminal: find(terminal) for terminal in parent}


class Net:
    __slots__ = ("nid", "members", "level", "pull_up", "pull_down", "shorted", "pwm", "analog", "rail_voltage",
                 "strength", "nominal", "floating", "subs", "source", "high", "ref", "phase", "rise", "lasts", "wave", "passive", "loose",
                 "ends", "grounded", "since", "noise")

    def __init__(self, nid: int):
        self.nid = nid
        self.members: set[tuple] = set()
        self.ends: tuple = ()  # the members that can drive it or listen to it, so not the holes of a breadboard
        self.grounded = False  # whether the ground of a board or a supply is on it
        self.level: int | None = None
        self.pull_up = False
        self.pull_down = False
        self.shorted = False
        self.pwm: tuple[float, float] | None = None  # (duty, freq)
        self.analog: float | None = None
        self.rail_voltage: float | None = None
        self.strength = 1.0  # how much of its usual LED current a sagging board still drives
        self.nominal = RAIL_VOLTS["5V"]  # what drives it at full strength, 3.3 V or 5 V
        self.floating = True
        self.subs: list = []
        self.source: float | None = None  # the voltage something drives here directly, averaged over PWM
        self.high = 0.0  # the voltage while a PWM output is on
        self.ref = None  # the ground that voltage is measured from
        self.phase: int | None = None  # the step within the cycle of an AC supply
        self.rise = 0.0  # how far its voltage goes in each cycle of the clock until the next step
        self.lasts = 0.0  # and in how many cycles that comes
        self.since = 0  # and when this one came
        self.wave: tuple | None = None  # a function generator's: (shape, middle, height, period, when it began)
        self.passive = False  # its level only arrives through resistors or LEDs
        self.loose: tuple[float, float] | None = None  # the voltages it drifts between while nothing holds it
        self.noise = nid  # which way it drifts then


def _sums(flow) -> tuple:
    """The volts, amperes and watts of one step, over its time."""
    volts = amps = watts = 0.0
    for share, across, through in flow:
        volts += share * across
        amps += share * through
        watts += share * across * through
    return volts, amps, watts


class Branch:
    """One conducting path of a part between two nets."""

    __slots__ = ("a", "b", "siemens", "drop", "law", "part", "pins", "index", "_flows", "store", "seen", "on", "control", "mates",
                 "_means", "x", "y")

    def __init__(self, a, b, conductor, part, index):
        self.a, self.b, self.part, self.index = a, b, part, index
        first, second, ohms, drop, *mate = conductor
        self.pins = first, second
        # A battery takes less than 0 V away. More than that is a diode, and a law of its own says whatever a resistance cannot.
        self.law = drop if isinstance(drop, laws.Law) else laws.simple_diode(drop, ohms) if drop > 0 else None
        self.drop = drop if self.law is None else 0.0
        self.siemens = 1 / ohms
        self.control = mate[0] if mate else None  # the other path of a transistor, which this one follows
        self.mates = self,  # the paths that only make sense together, so all those of a transistor or a transformer
        self.store = part if self.law is not None and self.law.stores else None  # a capacitor, a coil, a motor
        self.on = part.switches.get(index, 1) if part else 1  # 0 while a transistor is off, or its (duty, frequency)
        self.x = self.y = None  # where on its curve it was found last
        self.flows = ()
        self.seen = deque(maxlen=64)  # the latest of them: (start, length or None until the next, flow, what drove it)

    def path(self, place) -> tuple:
        """What `sim/solver/core.py` calls it: its kind, the number of its mate, and the numbers of its law."""
        if self.law is None:
            return solver.LINEAR, -1, (self.siemens, self.drop)
        return self.law.kind, place.get(self.control, -1), self.law.numbers

    @property
    def tells(self) -> bool:
        """Whether its part hears what it carries."""
        return self.law is not None

    @property
    def flows(self):
        """For each step of an AC cycle, or just one: [(share of the time, volts, amps), ...]"""
        return self._flows

    @flows.setter
    def flows(self, flows):
        self._flows, self._means = flows, None

    def record(self, flow, phase, start, drives, length=None):
        if phase is None:
            self.flows = [flow]
            seen = self.seen
            if seen and start < seen[-1][0]:  # the clock started again
                seen.clear()
            elif seen and start == seen[-1][0]:
                seen.pop()
            if length is not None or not seen or seen[-1][3] is not drives:
                seen.append((start, length, flow, drives))
        else:
            self.seen.clear()
            if len(self.flows) != AC_PHASES:
                self.flows = [flow] * AC_PHASES
            elif self._means is not None:
                # Several parts ask for the averages after every step, so only what this step changes is counted again.
                before, now, steps = _sums(self._flows[phase]), _sums(flow), len(self._flows)
                self._means = None if not phase else tuple([mean + (new - old) / steps for mean, old, new in zip(self._means, before, now)])
            self._flows[phase] = flow

    def lately(self, now) -> list:
        """What a meter sees as [(share of the time, volts, amps), ...].

        That is the present, or the last whole cycles while a sketch switches a pin faster than a meter follows.
        """
        present = [(share / len(self.flows), volts, amps) for flow in self.flows for share, volts, amps in flow]
        seen = tuple(self.seen)
        turns = [at for at in range(1, len(seen)) if seen[at][0] > now - METER_WINDOW and seen[at][3] != seen[at - 1][3]]
        if len(turns) < 4:  # slow changes stay sharp, as in the Blink sketch
            return present
        last, first, size = turns[-1], None, 0
        same = {at for at in turns if seen[at][3] == seen[last][3]}
        for at in range(last - 1, turns[0] - 1, -1):
            size += len(seen[at][2])
            if size > METER_PIECES and first is not None:
                break
            if at in same:
                first = at
        first = turns[0] if first is None else first
        span, passed = seen[last][0] - seen[first][0], {}
        if now - seen[last][0] > span:  # it has stopped, as after a few short pulses
            return present
        for at in range(first, last):
            start, length, flow, _ = seen[at]
            whole = seen[at + 1][0] - start
            length = whole if length is None else min(length, whole)
            _, held, rested = passed.get(id(flow), (flow, 0.0, 0.0))
            passed[id(flow)] = flow, held + length, rested + whole - length  # a full capacitor rests until the next change
        return [piece for flow, held, rested in passed.values() for piece in (
            *((share * held / span, volts, amps) for share, volts, amps in flow), (rested / span, *flow[-1][1:]))]

    @property
    def means(self) -> tuple:
        """The average volts, amperes and watts over time."""
        if self._means is None:
            steps = [_sums(flow) for flow in self._flows]
            self._means = tuple([sum(step[index] for step in steps) / max(1, len(steps)) for index in range(3)])
        return self._means

    def mean(self, reading):
        """The average of ``reading(volts, amps)`` over time."""
        return sum(share * reading(volts, amps) for flow in self.flows for share, volts, amps in flow) / max(1, len(self.flows))

    def peak(self, reading, lasting=0.0):
        """The highest ``reading(volts, amps)``, or the one that it reaches for more than this share of the time."""
        readings = [(reading(volts, amps), share) for flow in self.flows for share, volts, amps in flow if share > 0]
        if not lasting:
            return max(readings, default=(0.0,))[0]
        passed = 0.0
        for value, share in sorted(readings, reverse=True):
            passed += share / len(self.flows)
            if passed > lasting:
                return value
        return 0.0


class Island:
    """The nets and paths that are solved together, with what stays the same about them until a net gains or loses its drive."""

    __slots__ = ("nets", "branches", "held", "stores", "group", "bistable", "watchers")

    def __init__(self, nets, branches, beside=(), watchers=()):
        self.nets, self.branches = nets, branches
        ends = chain((end for branch in branches for end in (branch.a, branch.b)), beside)
        self.held = [net for net in {net: None for net in ends} if net.source is not None]
        self.watchers = watchers  # the parts that act once a voltage among these nets gets to a threshold
        self.stores = [branch for branch in branches if branch.store is not None]
        self.group = None  # the `Charging` that it is while something in it moves by itself
        # Two transistors can hold each other in one of two states, so what was solved before is no answer the next time.
        self.bistable = len({branch.part for branch in branches if branch.control is not None}) > 1


NET_STATE = tuple(name for name in Net.__slots__ if name not in ("nid", "members", "subs", "ends", "grounded"))


class PinHub:
    def __init__(self, board_pins: dict, header_modes: dict[str, str] | None = None):
        self.nets: dict[int, Net] = {}
        self.term_net: dict[tuple, int] = {}  # terminal -> net id
        self.mcu: dict[int | str, dict] = {}
        self.live = True  # while False nothing in the circuit has power, so every net floats
        self.sent = {}  # board pin: the bits of the newest byte on its wire, for the charges on the map
        self.sending = {}  # TX pin: the LineSender whose bits are on its wire now, so nothing else sets the pin
        self.wire_style_revision = 0
        self._next_nid = 1
        self.on_mcu_input = None  # callback(pin_num, level_bool) — engine wires
        self.on_net_changed = None  # callback(net) — engine notifies GUI
        self.on_load_changed = None
        self.measure = None  # the engine's own, for whoever only knows the hub
        self.stale = False  # a supply gives another voltage since the last measurement
        self._parts: dict[str, object] = {}
        self.wired = frozenset()  # the terminals that have a wire
        self.logic_volts = {}  # board: how high its pins drive, 5 V unless named here
        self._part_terminals: dict[str, dict] = {}  # part_id -> {pin_name: role dict}
        self.usb_boards = frozenset()  # boards on one computer share its ground
        self._refs = {}  # board or part: the ground net its voltages are measured from
        self._board_refs = frozenset()
        self._branches = {}  # net id: what conducts from it to other nets
        self.part_branches = {}
        self._solved = {}
        self._states = {}  # the same without a duty cycle
        self._equations = {}  # for each group of nets, as long as the wiring stays
        self._gone = {}  # the parts that were removed since the last rewiring
        self.kept = False  # whether the circuit went on through its last rewiring
        self._drifting = {}  # loose nets that something listens to: the level last told
        self._charging = {}  # branch of a capacitor: the group of nets that it is in now
        self._charging_nets = {}
        self._groups = {}  # groups met before, by their branches and nets
        self._across = frozenset()  # the nets around the paths between supplies without a common ground
        self.board_inputs = {}  # board: the pins that it can run from
        self.draws = {}  # (supply terminal, ground terminal): the path that stands for what a module or board takes in
        self.fed = {}  # the same: the steady voltage there, while it comes through other parts
        self._steady = {}  # the same before rounding
        self._layout = 0  # counts up whenever a net gains or loses its drive, or the wiring changes
        self._plans = {}  # net: what to work out after a change there, until then
        self._across_plan = None  # the same for `_settle_across`
        self._output_nets, self._turned = set(), {}  # what the parts answered: outputs, and transistors that switched
        self._settling_outputs = False
        self._waves = {}  # AC supply: the cycle that it goes through
        self.swinging = False  # while one of them moves
        self._scopes = ()  # the parts that see every step of theirs, also one that changes nothing
        self.scoped = {}  # net: the inputs of oscilloscopes there, as (part, pin)
        self._watching = {}  # net: the parts that act once its voltage gets to one of their thresholds
        self._compared = {}  # net: the ones that a part compares it with, so that they are followed through time together
        self._reaching = False  # while those parts act in order, or are asked what they wait for
        self.on_threshold = None  # callback(cycles): when the next of them is reached
        self.plans = lambda: False  # whether somebody wants to know that in advance
        self.turned = False  # whether a transistor switched since the supplies looked at their load
        modes = dict.fromkeys(board_pins, "in")
        modes.update(header_modes or {})
        self.configure_pins(modes)

    def configure_pins(self, modes, retained=()):
        self.mcu = {key: self.mcu[key] if key in retained and key in self.mcu else
                    {"mode": mode, "level": int(native_pin(key) in RAIL_VOLTS), "pull": mode == "pullup",
                     "duty": None, "freq": None, "pwm_value": None} for key, mode in modes.items()}
    # ── topology ─────────────────────────────────────────────────────────────
    def register_part(self, part) -> None:
        self._parts[part.id] = part
        self._part_terminals[part.id] = part.terminals()

    def unregister_part(self, part_id: str) -> None:
        if (part := self._parts.pop(part_id, None)) is not None:
            self._gone[part_id] = part
        self._part_terminals.pop(part_id, None)

    def rebuild(self, wires: list[tuple], *, keep: bool = False, still: bool = False) -> None:
        """Rebuild nets from wire list [(part_a, pin_a, part_b, pin_b)].

        Endpoints are MCU pins, part terminals or passive (JUNCTION, id) nodes.
        Unconnected terminals get singleton nets so parts still resolve their state.
        ``keep`` carries the levels over, for a circuit that is on while a button opens or closes, or somebody changes it.
        ``still`` says that no time passes there. Then what is seen and measured has to be right at once, too.
        """
        self.kept = keep
        before = {end: self.nets[nid] for end, nid in self.term_net.items()} if keep else {}
        read = self._paths() if keep else {}
        still = still and keep
        blinking = self._blinking() if still else {}
        fed = {(branch.part.id, branch.index, branch.pins): self._ends_fed(branch) for group in dict.fromkeys(self._charging.values())
               for branch in group.branches if branch.part is not None} if still else {}
        self.wire_style_revision += 1
        endpoints = {end for wire in wires for end in wire}
        self.wired = frozenset(endpoints)
        # MCU pins always exist as terminals
        for key in self.mcu:
            endpoints.add((MCU, key))
        # part terminals exist even unwired
        for pid, terms in self._part_terminals.items():
            for name in (*terms, *self._parts[pid].INNER):
                endpoints.add((pid, name))
        links = (((pid, a), (pid, b)) for pid, part in self._parts.items() for a, b in part.internal_connections())
        roots = net_roots(chain(wires, links))
        nets: dict[tuple, int] = {}
        self.nets.clear()
        self.term_net.clear()
        self._drifting.clear()
        for ep in endpoints:
            root = roots.get(ep, ep)
            if root not in nets:
                nets[root] = self._next_nid
                self.nets[self._next_nid] = Net(self._next_nid)
                self._next_nid += 1
            self.term_net[ep] = nets[root]
            self.nets[nets[root]].members.add(ep)
        joined, noises = [], set()  # terminals that just met a net that was already driven
        for net in self.nets.values() if keep else ():
            earlier = {id(old): old for end in net.members if (old := before.get(end)) is not None}
            if earlier:
                carried = next((old for old in earlier.values() if old.source is not None), next(iter(earlier.values())))
                for name in NET_STATE:
                    setattr(net, name, getattr(carried, name))
                if net.noise in noises:  # it broke in two
                    net.noise = net.nid
                noises.add(net.noise)
                joined += (end for end in net.members if before.get(end) not in (carried, None))
        joins = {pid for pid, part in self._parts.items() if part.ONLY_JOINS}
        self._watching, self._compared = {}, {}
        for part in self._parts.values():
            for pins in part.compares() if part.WATCHES else ():
                together = [self.nets[self.term_net[part.id, pin]] for pin in pins]
                for net in together:
                    self._watching.setdefault(net, {})[part] = None
                    if others := {other: None for other in together if other is not net}:
                        self._compared.setdefault(net, {}).update(others)
        self._scopes = tuple(part for part in self._parts.values() if hasattr(part, "on_swing"))
        self.scoped = {}
        for part in self._scopes:
            for pin in part.CHANNELS:
                self.scoped.setdefault(self.nets[self.term_net[part.id, pin]], []).append((part, pin))
        for net in self.nets.values():
            net.ends = tuple(end for end in net.members if end[0] not in joins)
        self._ground_stacks()
        for net in self.nets.values():
            for pid in [kind for kind, key in net.ends if key == "V+" and kind != MCU and hasattr(self._parts[kind], "floats")]:
                # A bench supply on top of another one, or with its plus on the ground, holds its volts between its own two
                # terminals and no longer against that ground. So two of them make 24 V, or +12 V and -12 V.
                part = self._parts[pid]
                part.floats = not part.grounded or any(
                    native_pin(key) == "GND" if kind == MCU else key == "GND" and kind != pid and self._parts[kind].GIVES and
                    getattr(self._parts[kind], "grounded", True) for kind, key in net.ends)
                self._part_terminals[pid]["V+"]["rail"] = not part.floats
            net.grounded = any(native_pin(key) == "GND" if kind == MCU else
                               self._part_terminals.get(kind, {}).get(key, {}).get("ground", False) for kind, key in net.ends)
        # register subscriptions
        for pid in self._parts.keys() - joins:
            terms = self._part_terminals.get(pid, {})
            for name in terms:
                net = self.nets[self.term_net[(pid, name)]]
                net.subs.append((pid, name))
        self._wire_branches()
        for name, branch in self._paths().items() if read else ():
            if (old := read.get(name)) is not None:  # its last reading holds until the next, unless something that fed it is gone
                branch.x, branch.y = old.x, old.y
                if name not in fed or all(map(set.issubset, fed[name], self._ends_fed(branch))):
                    branch.flows, branch.seen = old.flows, old.seen
        self._find_references()
        for part in self._parts.values():
            if hasattr(part, "on_rewire"):
                part.on_rewire()
        self.recompute_all()
        for end in joined:
            self._tell(end, self.nets[self.term_net[end]], self._now())
        for group in dict.fromkeys(self._charging.values()) if still else ():
            for at, branch in enumerate(group.branches) if group.phase is None and group.core is not None else ():
                if not branch.flows and all(self._ends_fed(branch)):  # it begins at this moment, also where the time stands still
                    branch.record([(1.0, group.core.volts[at], group.core.amps[at])], None, self._now(), group)
        # A light that blinks faster than the eye sees, such as a digit of a display, looks as before unless its own way changed.
        now = self._blinking(blinking) if blinking else {}
        for light, (level, past, drivers) in blinking.items():
            if light in now and abs(now[light][0] - level) < 1e-6 and all(map(set.issubset, drivers, now[light][2])):
                self._parts[light[0]].glow[light[1]].past = past
        self._gone.clear()

    def _blinking(self, lights=None) -> dict:
        """The lights that went on and off in the last moments, or these ones, and what drives either side of each."""
        return {(pid, pin): (glow.now, glow.past, [self._drivers(net) for net in (branch.a, branch.b)])
                for pid, part in self._parts.items() for pin, glow in getattr(part, "glow", {}).items()
                if ((pid, pin) in lights if lights is not None else len(glow.past[0]) > 1)
                for branch in self.part_branches.get(pid, ()) if pin in branch.pins}

    def _ends_fed(self, branch) -> list:
        return [self._drivers(net, past=branch) for net in (branch.a, branch.b)]

    def _drivers(self, net, past=None) -> set:
        """The outputs on this net, or on the first driven nets that anything but a light joins to it, or anything but ``past``."""
        def drives(kind, key) -> bool:
            part = self._parts.get(kind) or self._gone.get(kind)
            return kind == MCU or part is not None and (part.GIVES or key in part.drives)
        found, waiting = {net}, [net]
        for net in waiting:
            for branch in self._branches.get(net.nid, ()) if net.source is None else ():
                if (branch is not past if past is not None else not hasattr(branch.part, "glow")) and (more := {branch.a, branch.b} - found):
                    found |= more
                    waiting += more
        return {end for net in found for end in net.ends if drives(*end)}

    def _paths(self) -> dict:
        """Every conducting path, under a name that stays the same when the nets are built anew."""
        return {**{(pid, branch.index, branch.pins): branch for pid, branches in self.part_branches.items()
                   for branch in branches}, **self.draws}

    def _ground_stacks(self) -> None:
        """Find which batteries and bench supplies have a ground at their minus.

        One on the plus of another supply adds to it, so its minus is no ground there. And where a board or a generator grounds
        a net between supplies, only that net is the ground: a supply with its plus there gives a voltage below it.
        """
        stacks = [pid for pid, part in self._parts.items() if part.STACKS]
        ends = {pid: [self.nets[self.term_net[pid, pin]] for pin in ("GND", "V+")] for pid in stacks}
        fixed = {net for net in {net: None for pair in ends.values() for net in pair} if any(
            native_pin(key) == "GND" if kind == MCU else key == "GND" and self._parts[kind].GIVES and not self._parts[kind].STACKS
            for kind, key in net.ends)}
        reached = set(fixed)  # every net that such a ground holds, over the supplies between them
        while more := {net for pair in ends.values() if reached.intersection(pair) for net in pair} - reached:
            reached |= more
        for pid, (low, high) in ends.items():
            self._parts[pid].grounded = self._part_terminals[pid]["GND"]["ground"] = low in fixed or low not in reached and not any(
                native_pin(key) in (*RAIL_VOLTS, "VIN") if kind == MCU else key in ("V+", "V~") and kind != pid for kind, key in low.ends)
        # Two supplies with their plus on one net would each make a ground of their minus. The lowest of them is the ground.
        lowest = {}
        for start in {ends[pid][0]: None for pid in stacks if self._parts[pid].grounded}:
            if start in fixed or start in lowest:
                continue
            level, queue = {start: 0.0}, [start]
            for net in queue:
                for pid, (low, high) in ends.items():
                    volts = self._parts[pid].setpoint
                    for one, other, more in (low, high, volts), (high, low, -volts):
                        if one is net and other not in level:
                            level[other] = level[net] + more
                            queue.append(other)
            lowest |= dict.fromkeys(level, min((ends[pid][0] for pid in stacks if self._parts[pid].grounded and ends[pid][0] in level), key=level.get))
        for pid, (low, _) in ends.items():
            if low in lowest and lowest[low] is not low:
                self._parts[pid].grounded = self._part_terminals[pid]["GND"]["ground"] = False

    def _wire_branches(self) -> None:
        """List what conducts between two nets, such as a resistor or an LED."""
        self._forget_layout()
        for group in set(self._charging.values()):
            group.advance(self._now(), exact=True)
            group.leave()
        for equations in self._equations.values():
            equations.leave()
        self._equations = {}
        self._charging, self._charging_nets, self._groups, self._waves = {}, {}, {}, {}
        self._branches, self.part_branches = defaultdict(list), defaultdict(list)
        self._solved.clear()
        self._states.clear()
        for pid, part in self._parts.items():
            paths = {}
            for index, conductor in enumerate(() if part.broken else part.conductors()):
                a, b = (self.nets[self.term_net[(pid, pin)]] for pin in conductor[:2])
                if a is not b:
                    paths[index] = Branch(a, b, conductor, part, index)
                    if part.STACKS and not self.live:  # a battery brings its own voltage, so it has to rest by itself
                        paths[index].drop = 0.0
            for index, branch in tuple(paths.items()):
                if branch.control is None:
                    continue
                if branch.control in paths:
                    branch.control = paths[branch.control]
                elif branch.law.kind == laws.BASE.kind:  # collector and emitter are joined, so only a diode is left
                    branch.law, branch.control = laws.base_alone(part.conductors()[branch.control][3]), None
                else:  # its control is short-circuited, so it stays closed
                    del paths[index]
            if part.TOGETHER or any(branch.control is not None for branch in paths.values()):
                for branch in paths.values():
                    branch.mates = tuple(paths.values())
            for branch in paths.values():
                self.part_branches[pid].append(branch)
                self._branches[branch.a.nid].append(branch)
                self._branches[branch.b.nid].append(branch)
        # A board or module also runs from a net behind diodes, resistors and capacitors, and loads it.
        boards = {key[0] if isinstance(key, tuple) else MCU for key in self.mcu}
        inputs = [((MCU, board_pin(uid, pin)), (MCU, board_pin(uid, "GND"))) for uid in boards for pin in self.board_inputs.get(uid, ())]
        inputs += [((pid, pin), (pid, "GND")) for pid, pins in self._part_terminals.items()
                   for pin in ("VCC", "VCC2") if pin in pins and not self._parts[pid].broken]
        before, self.draws = self.draws, {}
        fed_nets = set(self._branches)
        for ends in inputs:
            if not self.wired.issuperset(ends) or self.term_net[ends[0]] not in fed_nets:
                continue
            a, b = (self.nets[self.term_net[end]] for end in ends)
            if a is not b:
                branch = self.draws[ends] = Branch(a, b, (ends[0][1], ends[1][1], 1.0, 0.0), None, 0)
                branch.siemens = before[ends].siemens if ends in before else IDLE_SIEMENS
                self._branches[a.nid].append(branch)
                self._branches[b.nid].append(branch)
        self.fed = {ends: volts for ends, volts in self.fed.items() if ends in self.draws}

    def _find_references(self) -> None:
        """Name the ground of every board and part. Without a common ground no current returns between two of them."""
        self._forget_layout()
        boards = {key[0] if isinstance(key, tuple) else MCU for key in self.mcu}
        grounds = {uid: self.term_net.get((MCU, board_pin(uid, "GND"))) for uid in boards}
        shared = {grounds[uid] for uid in self.usb_boards if uid in grounds}
        named = lambda nid: "usb" if nid in shared else nid
        self._board_refs = frozenset(map(named, grounds.values()))
        # A part whose ground has no wire uses the simulator's own supply, so it matches any reference.
        self._refs = {(pid, "part"): named(self.term_net[(pid, "GND")]) for pid, pins in self._part_terminals.items()
                      if (pid, "GND") in self.wired or pins.get("GND", {}).get("ground")}
        self._refs.update({(uid, MCU): named(nid) for uid, nid in grounds.items()})

    def ground_of(self, board_id):
        """The ground that a board measures from. Boards with the same one understand each other's signals."""
        return self._refs.get((board_id, MCU))

    def share_usb_ground(self, boards) -> None:
        boards = frozenset(boards)
        if boards != self.usb_boards:
            self.usb_boards = boards
            self._find_references()
            self.recompute_all()

    def resistance_changed(self, part_id: str) -> None:
        """Follow a part whose resistance is another one now."""
        if part_id not in self._part_terminals:
            return
        conductors = self._parts[part_id].conductors()
        for branch in self.part_branches.get(part_id, ()):
            _, _, ohms, drop, *_ = conductors[branch.index]
            branch.siemens = 1 / ohms
            if isinstance(drop, laws.Law):
                branch.law = drop
            elif drop <= 0:
                branch.drop = drop
        self.forget_solved()
        done = set()
        for branch in self.part_branches.get(part_id, ()):
            for net in (branch.a, branch.b):
                self._settle(net, done)
        self.load_changed()

    def forget_solved(self) -> None:
        """What was worked out so far no longer holds, because a path conducts better or worse now."""
        self._solved.clear()
        self._states.clear()

    def conductors_changed(self) -> None:
        """Follow a part that conducts another way now, such as an RGB LED with its common lead turned around."""
        self._wire_branches()
        self.recompute_all()
        self.load_changed()

    def charge_changed(self) -> None:
        """Follow a capacitor that was discharged from outside."""
        for wave in self._waves.values():
            wave.disturb()
        for group in set(self._charging.values()):
            group.recall()

    def load_changed(self):
        if self.on_load_changed is not None:
            self.on_load_changed()

    # ── MCU side ─────────────────────────────────────────────────────────────
    def mcu_update(self, pin_num: int, **fields) -> None:
        st = self.mcu.get(pin_num)
        if st is None:
            return
        if fields.items() <= st.items() or pin_num in self.sending:
            return
        st.update(fields)
        self._recompute_pin_nets(pin_num)

    def send_bit(self, pin_num, level: int) -> None:
        """Set a TX pin for one bit of a serial byte."""
        if (st := self.mcu.get(pin_num)) is not None and (st["mode"], st["level"]) != ("out", level):
            st.update(mode="out", level=level, pull=False, duty=None, freq=None, pwm_value=None)
            self._recompute_pin_nets(pin_num)

    def _recompute_pin_nets(self, pin_num: int) -> None:
        nid = self.term_net.get((MCU, pin_num))
        if nid is not None:
            self.recompute(self.nets[nid])

    # ── part side ────────────────────────────────────────────────────────────
    def set_part_drive(self, part_id: str, pin_name: str, level: int | None) -> None:
        """A part drives its terminal strongly (0/1) or releases (None)."""
        part = self._parts.get(part_id)
        if part is None:
            return
        part.drives[pin_name] = level
        nid = self.term_net.get((part_id, pin_name))
        if nid is not None:
            self.recompute(self.nets[nid])

    def set_part_analog(self, part_id: str, pin_name: str, volts: float) -> None:
        part = self._parts.get(part_id)
        if part is None:
            return
        part._analog_volts = volts
        nid = self.term_net.get((part_id, pin_name))
        if nid is not None:
            self.recompute(self.nets[nid])

    def outputs_changed(self, part_id, pins, switches=None):
        """Follow outputs of a part that have another level now, and conductors of it that switched, see turn()."""
        if switches:
            self.turn(part_id, switches)
        if self.live:
            self._output_nets.update(nid for pin in pins if (nid := self.term_net.get((part_id, pin))) is not None)
        self._answer()

    def swing(self, supply) -> None:
        """Follow an AC supply to its next step."""
        if (wave := self._waves.get(supply.id)) is None:
            wave = self._waves[supply.id] = Wave(self, supply, AC_PHASES)
        self.reach()  # what happened before it
        self.swinging = True
        try:
            wave.step()
        finally:
            self.swinging = False
        for part in self._scopes:
            part.on_swing(supply)

    def turn(self, part_id, switches) -> None:
        """Turn some of a part's conductors on (1) or off (0), or let them follow a PWM signal: {index: (duty, frequency)}.

        It happens with the next answers. So a part may do it when it hears of a current, while the circuit is worked out.
        """
        part = self._parts[part_id]
        for index, state in switches.items():
            if part.switches.get(index, 1) != state:
                part.switches[index] = self._turned[part_id, index] = state
                self.turned = True

    def _answer(self) -> None:
        """Put the outputs that parts changed on their nets, and then what other parts answer to that."""
        if self._settling_outputs:
            return
        self._settling_outputs = True
        try:
            for _ in range(MOST_ROUNDS):
                if not self._output_nets and not self._turned:
                    break
                pending, self._output_nets = self._output_nets, set()
                turned, self._turned = self._turned, {}
                done, switched = set(), []
                for (part_id, index), state in turned.items():
                    for branch in self.part_branches.get(part_id, ()):
                        if branch.index == index:
                            branch.on = state
                            switched.append(branch)
                for branch in switched:  # all of them switch at once
                    # What a supply holds stays, so the other paths from it do too.
                    undriven = next((end for path in branch.mates for end in (path.a, path.b) if end.source is None), None)
                    if undriven is not None:
                        self._settle(undriven, done)
                    elif branch in done:
                        continue
                    elif not self._between_grounds(branch.mates):
                        done.update(branch.mates)
                        self._work_out([], list(branch.mates))
                    elif "across" not in done:
                        done.add("across")
                        self._settle_across(done)
                for nid in pending:
                    self.recompute(self.nets[nid])
        finally:
            self._output_nets.clear()
            self._turned.clear()
            self._settling_outputs = False

    # ── resolution ───────────────────────────────────────────────────────────
    def recompute_all(self) -> None:
        nets = list(self.nets.values())
        for net in nets:
            self.recompute(net, settle=False)
        done = set()
        for net in nets:
            if net.nid in self._branches:
                self._settle(net, done)

    def recompute(self, net: Net, *, settle=True) -> None:
        """Find what drives a net, then the voltages that reach other nets from it."""
        pull_up = pull_down = shorted = False
        pwm = analog = rail = phase = wave = None
        rise = lasts = 0.0
        strength, high, ref, nominal = 1.0, 0.0, None, RAIL_VOLTS["5V"]
        stiff = {}  # the voltages that supplies and ground hold here, with their reference
        weak = {}  # HIGH and LOW outputs: their voltage and reference
        for kind, key in net.ends if self.live else ():
            if kind == MCU:
                st = self.mcu.get(key)
                if st is None:
                    continue
                if st["mode"] != "out":
                    if st["mode"] == "pulldown":
                        pull_down = True
                    elif st["pull"]:
                        pull_up = True
                    continue
                name, uid = native_pin(key), key[0] if isinstance(key, tuple) else MCU
                own = self._refs.get((uid, MCU))
                volts = st.get("rail_voltage", RAIL_VOLTS.get(name))
                if st["level"] or st["duty"] is not None:
                    strength, nominal = st.get("strength", 1.0), RAIL_VOLTS.get(name) or self._board_volts(key)
                if name == "GND":
                    stiff[0.0] = own
                elif volts is not None:
                    if st["level"]:
                        rail = volts
                        stiff[volts] = own
                else:
                    # A sagging supply takes its pins along.
                    volts = LED_DROP + strength * (self._board_volts(key) - LED_DROP) if strength < 1 else self._board_volts(key)
                    if st["duty"] is not None:
                        pwm, high, ref = (st["duty"], st["freq"] or 0), volts, own
                    else:
                        weak[st["level"]] = volts * st["level"], own
            else:
                part = self._parts.get(kind)
                if part is None or part.broken:
                    continue
                role = self._part_terminals.get(kind, {}).get(key) or part.INNER.get(key, {})
                own = self._refs.get((kind, "part"))
                if role.get("kind") == "analog" and part._analog_volts is not None:
                    analog, ref = part._analog_volts, own
                drive, volts = part.pin_drive(key)
                if drive and volts is not None and volts <= LOW_LOGIC_VOLTS:
                    nominal = RAIL_VOLTS["3V3"]
                if drive is not None:
                    pulse = part.pulses.get(key)
                    if role.get("ground"):
                        stiff[0.0] = own
                    elif role.get("rail"):
                        rail = volts
                        stiff[volts] = own
                        if role.get("ac"):
                            phase, rise, lasts, wave = part.phase, part.rise, part.lasts, part.wave
                    elif pulse is not None:
                        pwm, high, ref = pulse, volts, own
                    else:
                        if drive and volts is not None:
                            analog = volts
                        weak[int(bool(drive))] = (volts if volts is not None else RAIL_VOLTS["5V"]) if drive else 0.0, own
        level = volts = None
        if len(stiff) > 1:
            shorted = True
            volts = 0.0 if 0.0 in stiff else min(stiff)
            rail = analog = pwm = None
        elif stiff:
            (volts, ref), = stiff.items()
            level = int(volts > INPUT_HIGH_VOLTS)
            shorted = pwm is not None or any(output != level for output in weak)
            pwm = None
            analog = rail if rail != RAIL_VOLTS["5V"] and analog is None else analog  # the ADC reads 3.3 V (about 675)
        elif pwm is not None and not weak:
            volts = high * pwm[0]
        elif len(weak) > 1 or pwm is not None:
            shorted, pwm, analog = True, None, None
            volts = RAIL_VOLTS["5V"] / 2
        elif weak:
            (level, (volts, ref)), = weak.items()
        elif analog is not None:
            volts = analog
        net.pull_up = pull_up
        net.pull_down = pull_down
        previous = net.source, net.high, net.ref, net.phase, net.wave
        net.source, net.high, net.ref, net.phase, net.nominal, net.rise, net.lasts, net.wave, net.since = (
            volts, high, ref, phase, nominal, rise, lasts, wave, self._now())
        if ref != previous[2] or (volts is None) != (previous[0] is None):
            self._forget_layout()
        behind = net.nid in self._branches
        if volts is None:
            if behind:
                if settle:
                    self._settle_at(net)
                return
            level = 1 if pull_up else 0 if pull_down else None
        loose = (0.0, AIR_VOLTS) if volts is None and level is None else None
        changed = self._set(net, level, pwm, analog, rail, strength, shorted, loose=loose)
        if changed:
            self._propagate(net)
        if settle and (behind or net in self._compared) and (changed or previous != (net.source, net.high, net.ref, net.phase, net.wave)):
            self._settle_at(net)

    def _set(self, net, level, pwm, analog, rail_voltage=None, strength=1.0, shorted=False, passive=False,
             loose=None) -> bool:
        if shorted != net.shorted:
            self.wire_style_revision += 1
        state = level, pwm, analog, rail_voltage, strength, shorted, loose
        changed = state != (net.level, net.pwm, net.analog, net.rail_voltage, net.strength, net.shorted, net.loose)
        net.level, net.pwm, net.analog, net.rail_voltage, net.strength, net.shorted, net.loose = state
        net.passive = passive
        net.floating = level is None and pwm is None and not passive
        if loose is None:
            self._drifting.pop(net.nid, None)
        elif net.nid not in self._drifting and any(
                isinstance(native_pin(key), int) if kind == MCU else kind in self._parts and self._parts[kind].listens(key)
                for kind, key in net.members):
            self._drifting[net.nid] = None
        return changed

    def _board_volts(self, key) -> float:
        return self.logic_volts.get(key[0] if isinstance(key, tuple) else MCU, RAIL_VOLTS["5V"])

    def _pull_volts(self, net: Net) -> float:
        return max((self._board_volts(key) for kind, key in net.ends if kind == MCU), default=RAIL_VOLTS["5V"])

    def _forget_layout(self) -> None:
        self._layout += 1
        self._plans.clear()
        self._across_plan = None

    def _plan(self, net) -> tuple:
        """What `_settle` does after a change of this net alone: (paths that a supply feeds directly, islands, whether to go on
        with `_settle_across`). Which nets belong together takes longer to find than to solve, and seldom changes."""
        fed, islands, done, starts, across = [], [], set(), [], net in self._across
        if net.source is None and net.nid in self._branches:
            starts.append(net)
        else:
            starts += self._beside(net, driven=False)
            for branch in self._branches.get(net.nid, ()):
                undriven = [end for path in branch.mates for end in (path.a, path.b) if end.source is None]
                if undriven:
                    starts += undriven
                elif branch.part is None:
                    fed.append(branch)
                elif branch not in done:
                    if self._between_grounds(branch.mates):
                        across = True
                    else:
                        done.update(branch.mates)
                        islands.append(self._island([], list(branch.mates)))
        for start in starts:
            if start not in done:
                nets, branches = self._joined(start, done)
                if self._between_grounds(branches):
                    across = True
                else:
                    islands.append(self._island(nets, branches))
        return fed, islands, across, self._across

    def _beside(self, net, driven) -> list:
        """The nets that a chip compares with this one: those that something drives, or the others to which something conducts."""
        return [other for other in self._compared.get(net, ()) if (other.source is not None) == driven and (driven or other.nid in self._branches)]

    def _island(self, nets, branches) -> Island:
        watchers = {part: None for net in nets for part in self._watching.get(net, ())}
        return Island(nets, branches, [other for net in nets for other in self._beside(net, driven=True)] if watchers else (), tuple(watchers))

    def _settle_at(self, net: Net) -> None:
        """`_settle` for one net, which an AC supply or a sketch may ask for thousands of times in a second."""
        layout, plan = self._layout, self._plans.get(net)
        if plan is None or plan[3] is not self._across:
            plan = self._plans[net] = self._plan(net)
        fed, islands, across, _ = plan
        for branch in fed:
            branch.flows = ()
        for number, island in enumerate(islands, 1):
            self._work_out(island.nets, island.branches, island)
            if self._layout != layout:  # a part answered by driving another net, so the rest is found again
                self._settle(net, {place for one in islands[:number] for place in (*one.nets, *(() if one.nets else one.branches))})
                return
        if across:
            self._settle_across({"across"})

    def _settle(self, net: Net, done: set) -> None:
        """Work out the undriven nets around a net, and the parts that lie between two driven ones."""
        starts, across = [], net in self._across
        if net.source is None and net.nid in self._branches:
            starts.append(net)
        else:
            starts += self._beside(net, driven=False)
            for branch in self._branches.get(net.nid, ()):
                undriven = [end for path in branch.mates for end in (path.a, path.b) if end.source is None]
                if undriven:
                    starts += undriven
                elif branch.part is None:
                    branch.flows = ()  # a supply feeds this module or board directly, which `sim/power.py` counts
                elif branch not in done:
                    if self._between_grounds(branch.mates):
                        across = True
                    else:
                        done.update(branch.mates)
                        self._work_out([], list(branch.mates))
        for start in starts:
            if start in done:
                continue
            nets, branches = self._joined(start, done)
            if self._between_grounds(branches):
                across = True
            else:
                self._work_out(nets, branches)
        if across and "across" not in done:
            done.add("across")
            self._settle_across(done)

    def _joined(self, start, done) -> tuple[list, list]:
        """The undriven nets that lead to each other from here, and every path on them."""
        nets, branches = [start], {}
        done.add(start)
        for reached in nets:
            for branch in self._branches.get(reached.nid, ()):
                for path in branch.mates:
                    branches[path] = None
                    for other in (path.a, path.b):
                        if other.source is None and other not in done:
                            done.add(other)
                            nets.append(other)
            for other in self._beside(reached, driven=False):
                if other not in done:
                    done.add(other)
                    nets.append(other)
        return nets, list(branches)

    @staticmethod
    def _between_grounds(branches) -> bool:
        """Whether these paths lead from one supply to another that shares no ground with it."""
        return len({net.ref for branch in branches for net in (branch.a, branch.b) if net.source is not None} - {None}) > 1

    def _settle_across(self, done) -> None:
        """Solve every path between supplies without a common ground at once.

        What flows out through one of them returns through another, as in a rectifier behind an AC supply whose minus is a
        board's ground. So only all of them together tell the voltage between the two grounds.
        """
        if (plan := self._across_plan) is not None and plan[1] is self._across:
            island = plan[0]
            done.update(island.nets)
            if island.branches:
                self._work_out(island.nets, island.branches, island)
            return
        nets, branches, seen = [], {}, set()
        for branch in chain.from_iterable(self.part_branches.values()):
            start = next((end for path in branch.mates for end in (path.a, path.b) if end.source is None), None)
            if start is None:
                if self._between_grounds(branch.mates):
                    branches.update(dict.fromkeys(branch.mates))
                continue
            if start not in seen:
                more, paths = self._joined(start, seen)
                if self._between_grounds(paths):
                    nets += more
                    branches.update(dict.fromkeys(paths))
        before, self._across = self._across, frozenset(net for branch in branches for net in (branch.a, branch.b))
        done.update(nets)
        island = self._island(nets, list(branches))
        self._across_plan = island, self._across
        if branches:
            self._work_out(nets, island.branches, island)
        for net in before - self._across:
            if self.nets.get(net.nid) is net:
                self._settle(net, done)

    def _work_out(self, nets, branches, island=None) -> None:
        """Give one group of joined nets its voltages and its parts their currents."""
        for wave in self._waves.values():
            if wave.works is not None:
                wave.works.append((nets, branches))
            elif not wave.branches.isdisjoint(branches):
                wave.disturb()
        island = island or self._island(nets, branches)
        held = island.held
        if self.live and (island.stores or island.watchers and self._swings(island)):
            self._charge(island)
            return
        if branches and not island.stores:
            self._charging.pop(branches[0], None)
        for net in nets:
            self._charging_nets.pop(net, None)
        key = (*branches, *((net.nid, net.source, net.high, net.pwm, net.ref) for net in held),
               *((net.nid, net.pull_up, net.pull_down) for net in nets), *(branch.on for branch in branches))
        if island.bistable or (solved := self._solved.get(key)) is None:
            if len(self._solved) > 10_000:
                self._solved.clear()
            solved = self._solved[key] = self._solve(nets, branches, held, island.bistable)
        states, flows = solved
        strength, nominal = self.light_supply(branches)
        phase = next((net.phase for net in held if net.phase is not None), None)
        changed = [net for net, (level, pwm, analog, loose) in zip(nets, states)
                   if self._set(net, level, pwm, analog, strength=strength, passive=loose is None, loose=loose)]
        cycles = self._now()
        for branch, flow in zip(branches, flows):
            branch.record(flow, phase, cycles, solved)
            if branch.tells:
                branch.part.on_current(branch.pins, flow, strength, nominal, cycles)
        for net in changed:
            self._propagate(net)
        if self._turned:
            self._answer()

    @staticmethod
    def _swings(island) -> bool:
        """Whether a wave moves these nets while a chip waits for one of its thresholds there, also without a capacitor."""
        beats = any(part.BEATS for part in island.watchers)
        return any(net.phase is not None or net.wave is not None or beats and net.pwm is not None for net in island.held)

    def _charge(self, island) -> None:
        """The same for a group that moves by itself, such as one with a capacitor. It went on until now, by what drove it so far."""
        now, nets, stores = self._now(), island.nets, island.stores or island.branches[:1]
        active = {self._charging[branch] for branch in stores if branch in self._charging}
        for before in active:
            before.advance(now, exact=True)
        if (group := island.group) is None:
            key = frozenset(island.branches), frozenset(nets)
            if (group := self._groups.get(key)) is None:
                if len(self._groups) > 64:
                    self._groups.clear()
                group = self._groups[key] = Charging(nets, island.branches, island.watchers)
            island.group = group
        if group.nodes and group not in active:
            group.wake()
        for before in active - {group}:  # it no longer answers for its nets, or a reading would move the charge once more
            for net in before.nets:
                if self._charging_nets.get(net) is before:
                    del self._charging_nets[net]
        self._charging.update(dict.fromkeys(stores, group))
        self._charging_nets.update(dict.fromkeys(nets, group))
        if group.follow(self, island.held, now):
            group.look()
            self._show_charge(group, now)
            self._plan_ahead(group)

    def watch(self, part_id) -> None:
        """A part waits for other voltages now."""
        for net in {self.nets[self.term_net[part_id, pin]] for pin in self._part_terminals.get(part_id, ())}:
            if (group := self._charging_nets.get(net)) is not None:
                group.unsure()

    def _plan_ahead(self, group) -> None:
        """Tell the engine in advance when the next threshold is reached, where a processor's clock can stop just then."""
        if group.watchers and self.moment is None and self.plans():
            if not group.sees(self._now() + 1):
                self._watch(group, self._now() + LOOK_AHEAD)
            if group.due is not None and self.on_threshold is not None:
                self.on_threshold(group.due)

    def _watch(self, group, until) -> None:
        """Look ahead for the moment at which a part that waits for a voltage has it."""
        found, before, self._reaching = [], self._reaching, True
        for part in group.watchers:
            for pin, other, share, volts, side in () if part.broken else part.watches():
                nets = [self.nets[self.term_net[part.id, end]] if end is not None else None for end in (pin, other)]
                if any(self._charging_nets.get(net) is group for net in nets) and all(net is None or group.knows(net) for net in nets):
                    found.append(((part.id, pin), *nets, share, volts, side))
        self._reaching = before
        group.expect(found, until)

    def reach(self) -> None:
        """Let every part act at the very moment when a voltage gets to its threshold, in order, up to now."""
        if self._reaching or not self._watching:
            return
        now, before, self._reaching = self._now(), self.moment, True
        try:
            for _ in range(MOST_THRESHOLDS):
                groups = {*self._charging.values()}
                for group in groups:
                    if not group.sees(now):
                        self._watch(group, now)
                group = min((group for group in groups if group.due is not None and group.due <= now),
                            key=lambda group: group.due, default=None)
                if group is None:
                    return
                self.moment, end = group.due, group.end
                group.act(self.moment)
                self._show_charge(group, self.moment)
                self._tell(end, self.nets[self.term_net[end]], self.moment)
            for group in groups:  # too fast to follow
                group.drop(now)
        finally:
            self.moment, self._reaching = before, False

    @staticmethod
    def light_supply(branches) -> tuple[float, float]:
        """What the LEDs among these paths run from: how much of its usual current it still gives, and its usual voltage."""
        held = [net for branch in branches for net in (branch.a, branch.b) if net.source is not None]
        return (min((net.strength for net in held), default=1.0),
                max((net.nominal for net in held if net.source), default=RAIL_VOLTS["5V"]))

    def _show_charge(self, group, now) -> None:
        strength, nominal = self.light_supply(group.branches)
        for branch in group.branches:
            if branch.tells and (flows := branch.flows):
                # An AC supply that was switched on a moment ago has a phase before every step of its wave has a reading.
                whole = group.phase is not None and len(flows) == AC_PHASES
                branch.part.on_current(branch.pins, flows[group.phase if whole else -1], strength, nominal, now)
        nodes = group.nodes
        for net, volts in zip(group.nets, nodes):
            level = int(volts > INPUT_HIGH_VOLTS)
            if net.level == level and net.analog is not None and abs(net.analog - volts) < SEEN_VOLTS:
                continue
            if self._set(net, level, None, round(volts, 6), strength=strength, passive=True):
                self._propagate(net)
                if group.nodes is not nodes:
                    return  # a part answered and changed the group, which is on show already
        if self._turned:
            self._answer()

    @property
    def charges(self) -> bool:
        """Whether the circuit has a capacitor, so that it matters in which order things happen."""
        return bool(self._charging)

    def charge(self) -> None:
        """Let the capacitors charge and discharge up to now."""
        now = self._now()
        self.reach()
        for group in set(self._charging.values()):
            if group.phase is not None and now - group.time < SHORT_PHASE:
                continue  # the next step of the wave takes it along, in one piece
            if group.advance(now):
                self._show_charge(group, now)
            self._plan_ahead(group)

    def remembers(self, end) -> bool:
        """Whether a capacitor, a coil or something else with a memory is in the same part of the circuit as this terminal."""
        return self.nets.get(self.term_net.get(end)) in self._charging_nets

    def winds(self, *nets) -> bool:
        """Whether a coil keeps the current around one of these nets going."""
        return any(branch.law.kind == solver.COIL for net in nets if (group := self._charging_nets.get(net)) is not None for _, branch in group.stores)

    def traces(self, net) -> bool:
        """Whether a group with a store hands every step of this net to the oscilloscopes by itself."""
        return (group := self._charging_nets.get(net)) is not None and group.phase is None

    def _present(self, net) -> None:
        """Bring a net beside a capacitor to this very moment, for whoever reads it."""
        if self._charging_nets.get(net) is None or self._reaching and self.moment is None:
            return
        self.reach()
        if (group := self._charging_nets.get(net)) is not None:
            self._present_group(group)

    def _present_group(self, group) -> None:
        now = self._now()
        if group.glimpse(now) if group.phase is not None else group.advance(now, exact=True):
            self._show_charge(group, now)

    def present(self) -> None:
        """Bring everything that holds a charge or turns to this very moment, for a picture or for Pause."""
        self.reach()
        for group in dict.fromkeys(self._charging.values()):
            self._present_group(group)

    def unknowns(self, nets, held):
        """The rows of a group's equations: one for each net, and one for each supply on a ground of its own."""
        rows = {net: row for row, net in enumerate(nets)}
        grounds = {net.ref: None for net in held if net.ref is not None}
        main = next((ref for ref in grounds if ref in self._board_refs), next(iter(grounds), None))
        apart = {}  # a supply that shares no ground with the first one sits at an unknown voltage of its own
        for ref in grounds:
            if ref != main:
                apart[ref] = len(nets) + len(apart)
        loads = [(row, TIE_SIEMENS, 0.0) for row in apart.values()]
        for net, row in rows.items():
            if net.pull_up or net.pull_down:
                loads.append((row, PULL_SIEMENS, self._pull_volts(net) if net.pull_up else 0.0))
        return rows, apart, loads

    def _solve(self, nets, branches, held, bistable=False):
        # shortcut: PWM outputs count as independent, and past MAX_PULSING as their average. Use waveforms for
        # outputs that must stay in step.
        pulsing = [net for net in held if net.pwm is not None][:MAX_PULSING]
        pulses = [net.pwm for net in pulsing]
        chopping = {}  # the paths that one part switches by the same signal do it together
        for branch in branches:
            if isinstance(branch.on, tuple) and ((key := (branch.part, branch.on)) in chopping or len(chopping) < MAX_PULSING - len(pulsing)):
                chopping.setdefault(key, []).append(branch)
        pulses += [on for _, on in chopping]
        closed = {branch: branch.on[0] if isinstance(branch.on, tuple) else branch.on for branch in branches}
        volts = {net: net.source for net in held}
        wiring = (*branches, *((net.nid, net.ref) for net in held), *((net.nid, net.pull_up, net.pull_down) for net in nets))
        readings, flows = [[] for _ in nets], [[] for _ in branches]
        if (equations := self._equations.get(wiring)) is None:
            equations = self._equations[wiring] = Equations(self, nets, branches, held)
        equations.follow()
        for states in product((True, False), repeat=len(pulses)):
            share = 1.0
            for (duty, _), on in zip(pulses, states):
                share *= duty if on else 1 - duty
            if share <= 0:
                continue
            for net, on in zip(pulsing, states):
                volts[net] = net.high if on else 0.0
            for paths, on in zip(chopping.values(), states[len(pulsing):]):
                closed.update(dict.fromkeys(paths, float(on)))

            # A duty cycle only changes how long each state lasts, so a fade solves its circuit once.
            state = wiring, *volts.values(), *closed.values()
            if bistable or (solved := self._states.get(state)) is None:
                if len(self._states) > 20_000:
                    self._states.clear()
                solved = self._states[state] = equations.at_once(volts.values(), closed.values())
            still, across, amps, charged = solved
            for seen, low, high in zip(readings, still, charged):
                seen.append((share, low, high))
            for flow, *reading in zip(flows, across, amps):
                flow.append((share, *reading))
        return [self._reading(seen, pulses) for seen in readings], flows

    def half_waves(self) -> dict:
        """{part: the average amperes through its load in the first and in the second half of an AC cycle}"""
        found, half = {}, AC_PHASES // 2
        for uid, branches in self.part_branches.items():
            load = getattr(self._parts.get(uid), "LOAD", 0)
            flows = next((branch.flows for branch in branches if branch.index == load), ())
            if len(flows) == AC_PHASES:
                found[uid] = tuple(sum(share * amps for flow in flows[at:at + half] for share, _, amps in flow) / half for at in (0, half))
        return found

    def beat(self, *ends) -> float:
        """How often in a second what reaches these terminals repeats itself: with an AC supply around them, or with a PWM output."""
        for net in (self.nets[self.term_net[end]] for end in ends):
            for side in {net, *(side for branch in self._joined(net, set())[1] for side in (branch.a, branch.b))}:
                for pid, pin in side.ends if side.phase is not None else ():
                    if (part := self._parts.get(pid)) is not None and getattr(part, "SOURCE", None) == pin and "frequency" in part.props:
                        return part.props["frequency"]
        return self.pwm_rate(*ends)

    def pwm_rate(self, *ends) -> float:
        """The frequency of a PWM output that reaches one of these terminals, also through other parts."""
        for net in (self.nets[self.term_net[end]] for end in ends):
            around = (net,) if net.source is not None else (side for branch in self._joined(net, set())[1] for side in (branch.a, branch.b))
            if (rate := next((net.pwm[1] for net in around if net.source is not None and net.pwm is not None), None)) is not None:
                return rate
        return 1000

    @staticmethod
    def _reading(seen, pulses):
        """(level, PWM, voltage, drift) of a net from its voltage in each state of the PWM outputs around it.

        A net that something holds does not follow the charge in the air around it.
        """
        if all(high - low > HELD_VOLTS for _, low, high in seen):
            return None, None, None, (min(low for _, low, _ in seen), max(high for *_, high in seen))
        seen = [(share, volts) for share, volts, _ in seen]
        mean = round(sum(share * volts for share, volts in seen), 6)
        if len(pulses) == 1 and len({volts > INPUT_HIGH_VOLTS for _, volts in seen}) == 2:
            return None, (next(share for share, volts in seen if volts > INPUT_HIGH_VOLTS), pulses[0][1]), mean, None
        return int(mean > INPUT_HIGH_VOLTS), None, mean, None

    def loose_volts(self, net: Net) -> float:
        """The unsteady voltage of a net that nothing holds."""
        if not self.live:
            return 0.0
        low, high = net.loose
        step, passed = divmod(self._now(), DRIFT_CYCLES)
        first, second = (hash((net.noise, at)) % 997 / 996 for at in (step, step + 1))
        return low + (high - low) * (first + (second - first) * passed / DRIFT_CYCLES)

    def input_level(self, net: Net) -> int:
        """What a digital read sees. An analog voltage counts too, and a loose wire reads whatever it drifts to."""
        if self._charging_nets:
            self._present(net)
        if net.loose is not None:
            return int(self.loose_volts(net) > INPUT_HIGH_VOLTS)
        return int(net.analog is not None and net.analog > INPUT_HIGH_VOLTS) if net.level is None else int(bool(net.level))

    def drift(self) -> None:
        """Let the inputs on loose wires follow them."""
        for nid, seen in list(self._drifting.items()):
            net = self.nets[nid]
            level = self.input_level(net)
            if level == seen:
                continue
            self._drifting[nid] = level
            for kind, key in list(net.members):
                if kind == MCU or kind in self._parts and self._parts[kind].listens(key):
                    self._tell((kind, key), net, self._now())

    def _propagate(self, net: Net) -> None:
        """Tell everything on a net. The answers wait, because chips on one clock wire read their inputs all at once."""
        cycles = self._now()
        first, self._settling_outputs = not self._settling_outputs, True
        try:
            for end in net.ends:
                if end[0] == MCU:
                    self._tell(end, net, cycles)
            for end in net.subs:
                self._tell(end, net, cycles)
            if self.on_net_changed is not None:
                self.on_net_changed(net)
        finally:
            if first:
                self._settling_outputs = False
        if first:
            self._answer()

    def _tell(self, end, net, cycles) -> None:
        """Let a board input or a part see what its net does now."""
        kind, key = end
        if kind == MCU:
            state = self.mcu.get(key)
            if state is not None and state["mode"] != "out" and self.on_mcu_input is not None:
                self.on_mcu_input(key, self.input_level(net))
        elif (part := self._parts.get(kind)) is not None:
            try:
                part.on_net(key, net, cycles)
            except Exception:
                pass

    _now = lambda self: 0  # replaced by the engine
    moment = None  # the time that an AC supply goes through, while it catches up with the present

    # ── reads ────────────────────────────────────────────────────────────────
    def mcu_input_level(self, pin_num: int) -> int:
        nid = self.term_net.get((MCU, pin_num))
        if nid is None:
            return 0
        net = self.nets.get(nid)
        return 0 if net is None else self.input_level(net)

    def mcu_input_floating(self, pin_num: int) -> bool:
        nid = self.term_net.get((MCU, pin_num))
        if nid is None:
            return True
        return self.nets[nid].floating

    def analog_volts(self, channel: int) -> float:
        """ADC channel 0..5 → board pin A0..A5."""
        return self.pin_voltage(14 + channel)

    def amps_out(self, net: Net) -> float:
        """The current that a driven net delivers to the parts around it."""
        return max(0.0, self.net_amps(net))

    def net_amps(self, net: Net) -> float:
        """The same, or below zero what the net takes in."""
        if net.source is None or net.shorted:
            return 0.0
        return sum(branch.means[1] * (1 if branch.a is net else -1)
                   for branch in self._branches.get(net.nid, ()))

    def pin_voltage(self, pin_num) -> float:
        return self.volts((MCU, pin_num))

    def volts(self, end) -> float:
        """What a meter between this terminal and ground would show."""
        net = self.nets.get(self.term_net.get(end))
        if net is None or not self.live:
            return 0.0
        if self._charging_nets:
            self._present(net)
        if net.loose is not None:
            return self.loose_volts(net)
        if net.source is not None or net.analog is not None:
            return net.source if net.source is not None else net.analog
        return self._pull_volts(net) if net.level == 1 else 0.0

    def volts_now(self, end) -> float:
        """The voltage at this very moment, for a chip that compares it: also within a wave or a pulse, and with nothing rounded."""
        net = self.nets[self.term_net[end]]
        if not self.live or net.loose is not None:
            return self.volts(end)
        for at in (net, *self._compared.get(net, ())):
            if (group := self._charging_nets.get(at)) is not None:
                self._present(at)
                if group.knows(net):
                    return group.volts(net)
        if net.source is not None and net.rise:
            return net.source + net.rise * min(max(0, self._now() - net.since), net.lasts)
        return self.volts(end)

    def supply_voltage(self, part_id: str, pin="VCC", *, implicit=True) -> float:
        if not self.live:
            return 0.0
        vcc = self.nets.get(self.term_net.get((part_id, pin)))
        ground = self.nets.get(self.term_net.get((part_id, "GND")))
        # Legacy signal-only projects use the virtual Uno supply.
        if vcc is None or ground is None or len(vcc.members) == len(ground.members) == 1:
            return RAIL_VOLTS["5V"] if implicit else 0.0
        if ground.level == 0 and ground.pwm is None and (vcc.source is None or vcc.ref == ground.ref) and ground.grounded:
            return self.fed.get(((part_id, pin), (part_id, "GND")), 0.0) if vcc.source is None else vcc.rail_voltage or 0.0
        return 0.0

    def feed(self, seconds) -> bool:
        """Follow the voltage at every supply pin behind other parts. True when a board or module may notice the change."""
        changed = []
        for ends, branch in self.draws.items():
            if branch.a.source is not None:
                branch.flows, self._steady[ends] = (), 0.0  # a reading from before must not count as a present one later
            volts = self._present_volts(branch)
            before = self._steady.get(ends, 0.0)
            steady = self._steady[ends] = before + (volts - before) * min(1.0, seconds / FEED_SECONDS)
            if max(steady, volts) < FEED_STEP:
                steady = self._steady[ends] = 0.0  # what is left of a supply that went off is no supply
            shown = self.fed.get(ends, 0.0)
            if abs(steady - shown) >= FEED_STEP or shown and not steady:
                self.fed[ends] = round(steady, 2)
                changed.append(ends[0])
        for end in changed:
            if end[0] != MCU:
                self._tell(end, self.nets[self.term_net[end]], self._now())
        return bool(changed)

    def _present_volts(self, branch) -> float:
        """The voltage at a supply pin behind other parts. Zero while a supply or the board itself drives that net."""
        if branch.a.source is not None or not self.live:
            return 0.0
        seen = [volts for flow in branch.flows for _, volts, _ in flow]
        if not seen:  # it was driven until now, so only a capacitor there can tell
            return (branch.a.analog or 0.0) if branch.a in self._charging_nets else 0.0
        volts = branch.means[0]
        # shortcut: a supply that drops out in every wave counts with its lowest voltage, so its peaks damage nothing.
        return volts if min(seen) > .8 * volts else max(0.0, min(seen))

    def release(self, pin) -> float:
        """A board stops driving this supply pin, because its USB plug just went. Returns what the pin still has.

        A capacitor or a supply behind the pin holds its net from here on, so whatever takes its power there reads it at once.
        Otherwise a display on that net would restart and stay blank, although its board runs on.
        """
        net = self.nets.get(self.term_net.get((MCU, pin)))
        behind = {ends: branch for ends, branch in self.draws.items() if branch.a is net and net.source is not None}
        self.fed.update(dict.fromkeys(behind, 0.0 if net is None else net.source))
        self.mcu_update(pin, mode="in", level=0, rail_voltage=None)
        for ends, branch in behind.items():
            volts = self._present_volts(branch)
            self._steady[ends] = volts = volts if volts >= FEED_STEP else 0.0
            self.fed[ends] = round(volts, 2)
            if ends[0][0] != MCU:
                self._tell(ends[0], net, self._now())
        if net is not None and net.source is not None:
            return net.source  # another board or a supply is right on it
        return max((self.fed[ends] for ends in behind if ends[0] == (MCU, pin)), default=0.0)

    def set_draw(self, ends, siemens) -> bool:
        """Let a module or board take in what it needs now. True when that is another current than before."""
        branch = self.draws[ends]
        if abs(siemens - branch.siemens) <= .02 * branch.siemens:
            return False
        branch.siemens = on_grid(siemens)
        if branch.a.source is None:
            self.forget_solved()
            self._settle_at(branch.a)
        return True

    def behind_supply(self, pin, ground) -> bool:
        """Whether a board's supply pin leads to a bench supply through other parts."""
        if (MCU, pin) not in self.term_net or (MCU, ground) not in self.term_net:
            return False  # a pin without a wire
        start, end = (self.nets[self.term_net[MCU, key]] for key in (pin, ground))
        found, seen = [start], {start, end}
        for net in found:
            if any(self._part_terminals.get(kind, {}).get(key, {}).get("rail") or kind in self._parts and self._parts[kind].STACKS
                   for kind, key in net.members):
                return True
            for branch in self._branches.get(net.nid, ()):
                other = branch.b if branch.a is net else branch.a
                if branch.part is not None and other not in seen:
                    seen.add(other)
                    found.append(other)
        return False

    def loads_behind(self) -> tuple:
        """What boards and modules draw through other parts, as (net, ground net, siemens).

        A supply right on the net feeds them itself, also in the moment before its output comes on.
        """
        return tuple((branch.a.nid, branch.b.nid, branch.siemens) for branch in self.draws.values()
                     if branch.a.source is None and not any(
                         self._part_terminals.get(kind, {}).get(key, {}).get("rail") and self._parts[kind].is_on
                         for kind, key in branch.a.members))

    def is_shorted(self, pin_num: int) -> bool:
        nid = self.term_net.get((MCU, pin_num))
        return bool(nid and self.nets[nid].shorted)


class I2CBus:
    """Minimal I2C target bus: devices register by 7-bit address."""

    def __init__(self) -> None:
        self.devices: dict[int, object] = {}
        self.in_transaction = False
        self.current: object | None = None
        self.current_read = False

    def attach(self, address: int, device) -> None:
        self.devices[address & 0x7F] = device

    def detach(self, address: int) -> None:
        self.devices.pop(address & 0x7F, None)

    def start(self) -> None:
        self.in_transaction = True

    def restart(self) -> None:
        self.in_transaction = True

    def stop(self) -> None:
        if self.current is not None:
            try:
                self.current.i2c_stop()
            except Exception:
                pass
        self.current = None
        self.in_transaction = False

    def write_address(self, byte: int) -> bool:
        addr = byte >> 1
        self.current_read = bool(byte & 1)
        dev = self.devices.get(addr)
        if dev is None or not getattr(dev, "powered", True):
            self.current = None
            return False
        self.current = dev
        try:
            dev.i2c_start(read=self.current_read)
        except Exception:
            pass
        return True

    def write_byte(self, byte: int) -> bool:
        if self.current is None:
            return False
        try:
            return bool(self.current.i2c_write(byte))
        except Exception:
            return True

    def read_byte(self, ack: bool) -> tuple[int, bool]:
        if self.current is None:
            return 0xFF, False
        try:
            b, more = self.current.i2c_read(ack=ack)
            return b & 0xFF, bool(more)
        except Exception:
            return 0xFF, False
