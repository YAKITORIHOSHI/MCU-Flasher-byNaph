"""What is wrong with a circuit, before it burns: shorts, and parts that cannot run.

``plan`` copies the open circuit. ``diagnose`` builds it once more beside the window's engine, switches everything on that
the person would, and tries the pins of the boards HIGH and LOW, because a sketch can do both. Nothing here changes the
open circuit, so it can run on a thread of its own.

An input on a loose wire is no finding: the owner wants no notice about those (see the skill simulator-circuit-rules).
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from itertools import chain

from .engine import SimulatorEngine
from .parts import create_part
from .parts.analog import Regulator
from .parts.base import PoweredPart
from .parts.basic import BreadboardPart, ButtonPart, HeaderPart, SlideSwitchPart
from .parts.batteries import BatteryPart
from .parts.coils import StepperPart
from .parts.integrated import ACSupply, DCSupply, LogicIC
from .parts.instruments import OscilloscopePart
from .parts.meter import MultimeterPart
from .parts.keypads import KeypadPart
from .parts.motors import MotorPart, RelayPart
from .parts.transistors import Transistor
from .pinhub import MCU, board_pin, native_pin, net_roots
from .power import ATTINYS, RAIL_VOLTS, input_label, input_limits
from .stress import LOW_BATTERY, PIN_SHORT_AMPS, pin_name, stress_readings

ERROR, WARNING = "error", "warning"
STEP = .002        # seconds that a trial runs at a time
SETTLES = .02, .6  # seconds until lamps and relays are where they stay, and at most until a rectifier has charged its capacitor
MOST_PINS = 40     # of all boards that are tried. A circuit with more keeps the rest as inputs
FLOWS = 2e-5       # amperes that count as a current
LIGHTS = "led", "rgbled", "seven-segment"
COIL_PINS = "COIL1", "COIL2"


@dataclass(frozen=True)
class Finding:
    severity: str                 # ERROR or WARNING
    code: str                     # such as E_SHORT_CIRCUIT, the same for every finding of its kind
    owner: object                 # the id of the part or board it is about
    text: str                     # what is wrong
    fix: str                      # what to do about it
    more: str = ""                # why, for somebody who has not met it before
    wires: tuple = ()             # wires that solve it, as pairs of terminals: "Wire it"
    remove: tuple = ()            # the wire that causes it, as its two terminals: "Delete the wire"
    drop: bool = False            # whether deleting the part is a solution

    @property
    def key(self):
        return self.code, self.owner, self.text


@dataclass
class Plan:
    boards: dict
    usb: frozenset
    amps: dict
    parts: list                   # (kind, id, properties)
    wires: list
    names: dict = field(default_factory=dict)  # what the window calls each board and part, such as LED2


def plan(engine, usb, names) -> Plan:
    """A copy of the circuit. The caller holds the engine's lock."""
    return Plan(dict(engine.board_keys), frozenset(usb), dict(engine.board_amps),
                [(part.KIND, part.id, dict(part.props)) for part in engine.parts.values()],
                [tuple(wire) for wire in engine.wires], dict(names))


def _build(plan: Plan) -> SimulatorEngine:
    engine = SimulatorEngine(usb_power=False)
    parts = [part for part in (create_part(kind, uid, props) for kind, uid, props in plan.parts) if part is not None]
    for part in parts:
        if (slot := getattr(part, "slot", None)) is not None:
            slot.insert = lambda: None  # a trial never opens the folder of a card
    engine.replace_circuit(parts, plan.wires, board_keys=plan.boards)
    engine.board_amps = dict(plan.amps)
    engine.esp_held = set(engine.esp_boards)  # no emulator moves this circuit's time
    engine.set_usb_power(plan.usb)
    return engine


class _Survey:
    def __init__(self, plan: Plan, cancelled):
        self.plan, self.cancelled = plan, cancelled
        self.engine = _build(plan)
        self.hub, self.parts = self.engine.hub, self.engine.parts
        self.nets = self.hub.term_net
        self.found: dict = {}
        self.shorted = set()  # parts and boards that a short explains already
        self.ran, self.lit = set(), defaultdict(float)  # modules that had power in some trial, and the most amperes of each path
        self.volts = {}       # the voltage across a path while the most of it was seen, also when nothing flowed
        self.members = defaultdict(list)
        for end, nid in self.nets.items():
            self.members[nid].append(end)

    # ── words ────────────────────────────────────────────────────────────────
    def name(self, uid) -> str:
        if uid in self.plan.names:
            return self.plan.names[uid]
        part = self.parts.get(uid)
        return part.LABEL if part is not None else "The board"

    def pin(self, end) -> str:
        """A terminal as the person sees it, such as "5V of U1"."""
        owner, key = end
        if owner == MCU:
            uid, pin = self.engine.board_of(key), native_pin(key)
            label = pin_name(self.plan.boards[uid], pin) if isinstance(pin, int) else input_label(self.plan.boards[uid], pin) if pin in RAIL_VOLTS else pin
            return f"{label} of {self.name(uid)}"
        if owner not in self.parts:
            return "a junction"
        label = self.parts[owner].terminals().get(key, {}).get("label", key)
        return f"{label} of {self.name(owner)}"

    def add(self, severity, code, owner, text, fix, more="", **extra) -> None:
        finding = Finding(severity, code, owner, text, fix, more, **extra)
        self.found.setdefault(finding.key, finding)

    # ── the graph ────────────────────────────────────────────────────────────
    def wired(self, end) -> bool:
        return end in self.hub.wired

    def route(self, start, end, extra=()) -> list | None:
        """The wires on the shortest way between two joined terminals."""
        steps = defaultdict(list)
        for wire in self.plan.wires:
            a, b = wire[0], wire[1]
            steps[a].append((b, (a, b)))
            steps[b].append((a, (a, b)))
        for part in self.parts.values():
            for a, b in part.internal_connections():
                steps[part.id, a].append(((part.id, b), None))
                steps[part.id, b].append(((part.id, a), None))
        for a, b in extra:
            steps[a].append((b, None))
            steps[b].append((a, None))
        came, left = {start: None}, deque([start])
        while left:
            here = left.popleft()
            if here == end:
                way = []
                while came[here] is not None:
                    here, wire = came[here]
                    if wire is not None:
                        way.append(wire)
                return way[::-1]
            for there, wire in steps[here]:
                if there not in came:
                    came[there] = here, wire
                    left.append(there)
        return None

    def sources(self):
        """What pushes current around by itself: (its plus, its minus, volts, who)."""
        for uid, key in self.plan.boards.items():
            state = self.engine.board_power.get(uid)
            if state is None or not (state.source or state.shorted):
                continue
            ground = MCU, board_pin(uid, "GND")
            for pin in ("5V", "3V3"):
                end = MCU, board_pin(uid, pin)
                if end in self.nets and (pin in state.outputs() or pin == state.shorted or state.source == "USB" and key not in ATTINYS):
                    yield end, ground, RAIL_VOLTS[pin], uid
        for part in self.parts.values():
            if isinstance(part, (DCSupply, ACSupply)):
                volts = part.props.get("voltage", 0.0) if part.is_on else 0.0
                yield (part.id, "V~" if isinstance(part, ACSupply) else "V+"), (part.id, "GND"), volts, part.id
            elif isinstance(part, BatteryPart) or part.KIND == "usb-cable":
                yield (part.id, "V+"), (part.id, "GND"), self.stacked(part), part.id
            elif isinstance(part, Regulator):
                yield (part.id, "V+"), (part.id, "GND"), float(getattr(part, "OUTPUT", 0) or 0), part.id

    def stacked(self, battery, below=()) -> float:
        """The volts at the plus of a battery, with those of the ones that it stands on."""
        minus = self.nets.get((battery.id, "GND"))
        under = next((part for part in self.parts.values() if isinstance(part, BatteryPart) and part is not battery
                      and part.id not in below and self.nets.get((part.id, "V+")) == minus), None)
        return (battery.VOLTS if battery.is_on else 0.0) + (self.stacked(under, (*below, battery.id)) if under is not None else 0.0)

    # ── shorts ───────────────────────────────────────────────────────────────
    def without(self, part, pin) -> dict:
        """The nets while a moving contact of the part touches nothing: it leaves one side before it comes to the other."""
        links = (((other.id, a), (other.id, b)) for other in self.parts.values() for a, b in other.internal_connections()
                 if other is not part or pin not in (a, b))
        return net_roots(chain(((wire[0], wire[1]) for wire in self.plan.wires), links))

    def contacts(self):
        """Every contact that the person or a relay can close: (part, pin, pin, how)."""
        for part in self.parts.values():
            name = self.name(part.id)
            if isinstance(part, ButtonPart):
                yield part, "P", "C", f"pressing {name}"
            elif isinstance(part, SlideSwitchPart):
                for pin, side in (("1", "left"), ("2", "right")):
                    yield part, "C", pin, f"{name} on the {side}"
            elif isinstance(part, KeypadPart):
                for a, b, key in part.contacts:
                    yield part, a, b, f"pressing {key} on {name}"
            elif hasattr(part, "contacts") and isinstance(part.contacts, tuple):
                for a, b, lever in part.contacts:
                    yield part, a, b, f"{name} with lever {lever[1:]} on"
            elif part.KIND == "tilt":
                yield part, "1", "2", f"{name} standing upright"
            pins = part.terminals()
            for pin in pins:
                if pin.startswith("COM") and f"NO{pin[3:]}" in pins:
                    for other in ("NO", "NC"):
                        if other + pin[3:] in pins:
                            yield part, pin, other + pin[3:], f"{name} {'switching on' if other == 'NO' else 'at rest'}"

    def shorts(self) -> None:
        sources = [source for source in self.sources() if source[0] in self.nets and source[1] in self.nets]
        for plus, minus, _volts, who in sources:
            if self.nets[plus] != self.nets[minus] or not (self.wired(plus) and self.wired(minus)):
                continue
            way = self.route(plus, minus) or ()
            culprit = way[-1] if way else ()
            self.shorted.update((who, *(end[0] for wire in way for end in wire if end[0] != MCU)))
            self.add(ERROR, "E_SHORT_CIRCUIT", who, f"{self.pin(plus)} is wired straight to {self.pin(minus)}. That is a short circuit.",
                     "Take this wire out, or put the part that should run between the two." if len(way) == 1 else
                     f"Take one of these {len(way)} wires out: {', '.join(f'{self.pin(a)} to {self.pin(b)}' for a, b in way[:4])}.",
                     "Nothing on the way limits the current, so the supply cuts off, and on a bench the wire gets hot. "
                     "There must always be a part between plus and minus.", remove=culprit)
        self.rails(sources)
        # What only a closed contact joins
        for part, a, b, how in self.contacts():
            nets = self.without(part, a)
            here = [nets.get((part.id, pin), (part.id, pin)) for pin in (a, b)]
            if here[0] == here[1]:
                continue
            for plus, minus, _volts, who in sources:
                if {nets.get(plus, plus), nets.get(minus, minus)} == set(here):
                    self.add(ERROR, "E_SHORT_WHEN_CLOSED", part.id, f"{how[0].upper() + how[1:]} joins {self.pin(plus)} straight to {self.pin(minus)}.",
                             "Put the load, or a resistor of 10 kΩ for an input, between the contact and one of the two.",
                             "The contact closes a circuit without anything in it, so the supply is shorted for as long as it is closed.")
            if isinstance(part, ButtonPart) and part.grounded and any(nets.get(plus, plus) == here[0] for plus, *_ in sources):
                self.add(ERROR, "E_SHORT_WHEN_CLOSED", part.id, f"{how[0].upper() + how[1:]} ties a supply to ground.",
                         "Wire the button between an input and GND.")

    def rails(self, sources) -> None:
        """Two supplies of different voltages on one wire."""
        on = defaultdict(list)
        for plus, _minus, volts, who in sources:
            if volts > 0 and self.wired(plus) and self.nets[plus] != self.nets[_minus]:
                on[self.nets[plus]].append((plus, volts, who))
        for together in on.values():
            for index, (plus, volts, who) in enumerate(together):
                for other, more, whose in together[index + 1:]:
                    if abs(volts - more) < .1 or who in self.shorted and whose in self.shorted:
                        continue
                    if any(owner == MCU and native_pin(key) in input_limits(self.plan.boards[uid]) and
                           input_limits(self.plan.boards[uid])[native_pin(key)][0] <= given <= input_limits(self.plan.boards[uid])[native_pin(key)][1]
                           for (owner, key), given, uid in ((plus, more, who), (other, volts, whose)) if uid in self.plan.boards):
                        continue  # a supply that runs this board
                    way = self.route(plus, other) or ()
                    self.add(ERROR, "E_SUPPLIES_JOINED", whose, f"{self.pin(plus)} ({volts:g} V) and {self.pin(other)} ({more:g} V) are on one wire.",
                             "Keep the two apart and join only their GND.",
                             "The higher voltage pushes current backward into the other supply, which can break it.",
                             remove=way[-1] if way else ())

    # ── power ────────────────────────────────────────────────────────────────
    def boards(self) -> None:
        for uid, key in self.plan.boards.items():
            state = self.engine.board_power.get(uid)
            if state is None or state.shorted or uid in self.shorted:
                continue
            if state.issue.startswith(("Conflicting", "Use one power")):
                self.add(ERROR, "E_SUPPLIES_JOINED", uid, f"{self.name(uid)} has more than one supply. {state.issue}", "Take one of them off.")
            elif not state.ready:
                self.add(WARNING, "W_NO_POWER", uid, f"{self.name(uid)} has no power, so its sketch will not run.",
                         state.issue or state.describe(key))

    def feeder(self, part, low, high):
        """A supply that suits this part, as (its plus, its minus): of a board on one of its signals, or of the first that fits."""
        pins = [(part.id, pin) for pin in part.terminals()]
        near = [self.engine.board_of(key) for end in pins if end in self.nets
                for owner, key in self.members[self.nets[end]] if owner == MCU]
        logic = min((self.hub.logic_volts.get(uid, 5.0) for uid in near), default=5.0)
        for uid in dict.fromkeys((*near, *self.plan.boards)):
            if self.plan.boards[uid] in ATTINYS or uid in self.shorted and not self.engine.powered(uid):
                continue
            for pin, volts in sorted((("5V", 5.0), ("3V3", 3.3)), key=lambda rail: abs(rail[1] - logic) if low <= rail[1] else 9):
                end = MCU, board_pin(uid, pin)
                if low <= volts <= high and end in self.nets:
                    return end, (MCU, board_pin(uid, "GND"))
        for supply in self.parts.values():
            if isinstance(supply, (DCSupply, BatteryPart)) and supply.id not in self.shorted:
                volts = float(supply.props.get("voltage", getattr(supply, "VOLTS", 0)))
                if low <= volts <= high:
                    return (supply.id, "V+"), (supply.id, "GND")
        return None

    def modules(self) -> None:
        for part in self.parts.values():
            chip = isinstance(part, LogicIC)
            if not (chip or isinstance(part, PoweredPart)) or part.id in self.shorted:
                continue
            uid, name = part.id, self.name(part.id)
            pins = part.terminals()
            used = [pin for pin in pins if self.wired((uid, pin))]
            if not used:
                self.loose(part)
                continue
            low, high = part.MODEL.supply_range if chip else (part.SUPPLY_MIN, part.SUPPLY_MAX)
            missing = [pin for pin in ("VCC", "GND") if pin in pins and pin not in used]
            feeder = self.feeder(part, low, high)
            labels = {pin: pins[pin].get("label", pin) for pin in pins}
            if missing:
                wires = ()
                if feeder is not None:
                    pair = dict(zip(("VCC", "GND"), feeder))
                    if missing == ["GND"]:  # the ground of whatever feeds it
                        pair["GND"] = next((minus for plus, minus, *_ in self.sources() if self.nets.get(plus) == self.nets[uid, "VCC"]), pair["GND"])
                    wires = tuple(((uid, pin), pair[pin]) for pin in missing)
                both = len(missing) == 2
                self.add(WARNING, "W_NO_POWER", uid, f"{name} has no power: {' and '.join(labels[pin] for pin in missing)} "
                         f"{'are' if both else 'is'} not connected.",
                         f"Wire {' and '.join(f'{labels[a[1]]} to {self.pin(b)}' for a, b in wires)}." if wires else
                         f"Wire {' and '.join(labels[pin] for pin in missing)} to a supply of {low:g} to {high:g} V.",
                         "The Simulator lends such a part a supply of its own, but a real one stays off." if both else "", wires=wires)
                continue
            if uid in self.ran or not {"VCC", "GND"} <= pins.keys():
                self.common_ground(part)
                continue
            plus, minus = self.nets[uid, "VCC"], self.nets[uid, "GND"]
            if self.dark({plus, minus}):
                continue
            if plus == minus:
                self.add(WARNING, "W_NO_POWER", uid, f"{name} will not run: {labels['VCC']} and {labels['GND']} are on the same wire.",
                         f"Wire {labels['VCC']} to {self.pin(feeder[0])}." if feeder else "Move one of them to the plus of a supply.")
                continue
            volts = abs(self.hub.volts((uid, "VCC")) - self.hub.volts((uid, "GND")))
            source = any(self.nets.get(end) == plus for end, *_ in self.sources())
            if source and not .1 < volts < low and self.nets.get(minus) is None and not self.hub.nets[minus].grounded:
                self.add(WARNING, "W_NO_POWER", uid, f"{name} will not run: {labels['GND']} does not lead to the GND of its supply.",
                         f"Wire {labels['GND']} to GND.", wires=(((uid, "GND"), feeder[1]),) if feeder else ())
            elif .1 < volts < low:
                self.add(WARNING, "W_LOW_VOLTAGE", uid, f"{name} will not run: it gets {volts:.1f} V and needs at least {low:g} V.",
                         f"Wire {labels['VCC']} to {self.pin(feeder[0])}." if feeder else f"Use a supply of {low:g} to {high:g} V.")
            else:
                self.add(WARNING, "W_NO_POWER", uid, f"{name} will not run: nothing gives {labels['VCC']} a voltage.",
                         f"Wire {labels['VCC']} to {self.pin(feeder[0])} and {labels['GND']} to {self.pin(feeder[1])}." if feeder else
                         f"Use a supply of {low:g} to {high:g} V and check that it is on.")

    def dark(self, nets) -> bool:
        """Whether this hangs on a board without power, which has a finding of its own."""
        return any(owner == MCU and not self.engine.powered(self.engine.board_of(key)) and native_pin(key) != "GND"
                   for nid in nets for owner, key in self.members[nid])

    def common_ground(self, part) -> None:
        """A part on a supply of its own whose signals come from a board that measures from another ground."""
        if (part.id, "GND") not in self.nets:
            return
        ground = self.nets[part.id, "GND"]
        for pin in part.terminals():
            if pin in ("VCC", "GND", "VCC2", "VCCB") or pin.startswith(("NO", "NC", "COM", "V+")):
                continue
            for owner, key in self.members[self.nets[part.id, pin]]:
                if owner != MCU or not isinstance(native_pin(key), int):
                    continue
                uid = self.engine.board_of(key)
                end = MCU, board_pin(uid, "GND")
                if self.nets[end] != ground and self.hub._refs.get((part.id, "part")) != self.hub.ground_of(uid):
                    self.add(WARNING, "W_NO_COMMON_GROUND", part.id, f"{self.name(part.id)} does not understand {self.name(uid)}: "
                             "they have no common GND.", f"Wire GND of {self.name(part.id)} to GND of {self.name(uid)}.",
                             "A signal is a voltage above GND, so both sides must measure from the same one. Their supplies stay apart.",
                             wires=(((part.id, "GND"), end),))
                    return

    # ── parts without a supply pin ───────────────────────────────────────────
    def loose(self, part) -> None:
        self.add(WARNING, "W_UNCONNECTED", part.id, f"{self.name(part.id)} is not connected to anything.", "Wire it, or delete it.", drop=True)

    def simple(self) -> None:
        skip = PoweredPart, LogicIC, BreadboardPart, HeaderPart, OscilloscopePart, MultimeterPart
        for part in self.parts.values():
            pins = part.terminals()
            if isinstance(part, skip) or not pins or part.id in self.shorted:
                continue
            uid, name = part.id, self.name(part.id)
            used = [pin for pin in pins if self.wired((uid, pin))]
            if not used:
                self.loose(part)
                continue
            missing = self.missing(part, pins, used)
            if missing:
                wires = ()
                if part.KIND in ("led", "buzzer", "buzzer-active", "dc-motor", "gearmotor", "vibration-motor") and missing[0] in ("K", "GND", "M-"):
                    uids = [board for board in self.plan.boards if self.plan.boards[board] not in ATTINYS and board not in self.shorted]
                    wires = (((uid, missing[0]), (MCU, board_pin(uids[0], "GND"))),) if uids else ()
                label = " and ".join(pins[pin].get("label", pin) for pin in missing)
                self.add(WARNING, "W_UNCONNECTED_PIN", uid, f"{name} will not work: {label} {'are' if len(missing) > 1 else 'is'} not connected to anything.",
                         f"Wire {label} to {self.pin(wires[0][1])}." if wires else f"Wire {label} too.",
                         "Current flows only around a closed way, from the plus of a supply through the part and back to GND.", wires=wires)
                continue
            self.idle(part, pins)

    def missing(self, part, pins, used) -> list:
        """The pins that this part cannot do without."""
        joined = part.fixed_connections()
        alive = set(used) | {b for a, b in joined if a in used} | {a for a, b in joined if b in used}
        if isinstance(part, ButtonPart):
            return []  # with one side wired it still pulls an input to ground here
        if isinstance(part, SlideSwitchPart):
            return ["C"] if "C" not in alive else [] if alive & {"1", "2"} else ["1"]
        if isinstance(part, KeypadPart):  # a sketch may use some of its keys, but each one needs a row and a column
            return [side + "1" for side in "RC" if not any(pin[0] == side for pin in alive)]
        if part.KIND in ("rgbled", "seven-segment"):
            commons = [pin for pin in pins if pin.startswith("COM")]
            return [] if alive & set(commons) and alive - set(commons) else commons[:1] if alive - set(commons) else [next(iter(pins))]
        if part.KIND == "transformer":  # of a center tap, one half does too
            ends = [pin for pin in pins if pin[0] in "SC"]
            left = [pin for pin in ends if pin not in alive]
            return [pin for pin in ("P1", "P2") if pin not in alive] + (left[:1] if len(ends) - len(left) < min(2, len(ends)) else [])
        if COIL_PINS[0] in pins:
            return [pin for pin in COIL_PINS if pin not in alive]
        if isinstance(part, StepperPart):
            return ["RED"] if "RED" not in alive else []
        if hasattr(part, "contacts"):
            return []
        if part.GIVES and set(pins) >= {"GND"}:
            return [pin for pin in pins if pin not in alive and pin not in ("D+", "D-")]
        return [pin for pin in pins if pin not in alive]

    def idle(self, part, pins) -> None:
        """A lamp, a motor or a coil through which no current can flow, whatever the sketch does."""
        load = part.KIND in (*LIGHTS, "light-bulb") or isinstance(part, (MotorPart, StepperPart)) or COIL_PINS[0] in pins
        if not load:
            return
        branches = self.hub.part_branches.get(part.id, ())
        uid, name = part.id, self.name(part.id)
        if all(self.nets[uid, a] == self.nets[uid, b] for a, b, *_ in part.conductors()):
            self.add(WARNING, "W_SAME_NET", uid, f"{name} will not run: both of its pins are on the same wire.",
                     "Move one pin to another row or wire.")
            return
        if not branches or self.dark({branch.a.nid for branch in branches} | {branch.b.nid for branch in branches}) or any(self.lit[part.id, branch.index] > FLOWS for branch in branches) or not self.knows(part):
            return
        if part.KIND in LIGHTS and min((self.volts.get((uid, branch.index), 0) for branch in branches), default=0) < -.5:
            for key in [key for key, other in self.found.items() if other.owner == uid and other.code.endswith("REVERSED")]:
                del self.found[key]  # the reading of its volts, which says the same in numbers
            self.add(WARNING, "W_REVERSED", uid, f"{name} is in backward, so it stays dark.",
                     "Swap its two legs. The longer one, the anode, goes to plus.",
                     "An LED lets current through in one direction only.")
        else:
            self.add(WARNING, "W_NO_CURRENT", uid, f"{name} will not run: there is no closed way for a current through it.",
                     f"Follow its two sides: one must reach a supply{' or a pin of a board' if self.plan.boards else ''}, the other GND.",
                     "Current flows only around a closed way, from the plus of a supply through the part and back to GND.")

    def knows(self, part) -> bool:
        """Whether the trials say everything about this part: nothing on its way depends on a chip or a sensor."""
        seen, left = set(), [self.nets[part.id, pin] for pin in part.terminals()]
        while left:
            nid = left.pop()
            if nid in seen:
                continue
            seen.add(nid)
            net = self.hub.nets[nid]
            if net.rail_voltage is not None or net.grounded:
                continue
            for owner, pin in self.members[nid]:
                if (other := self.parts.get(owner)) is None:
                    continue
                if isinstance(other, (LogicIC, Transistor, Regulator)) or isinstance(other, PoweredPart) and not isinstance(other, RelayPart):
                    return False
                if isinstance(other, (ButtonPart, SlideSwitchPart, RelayPart)) or hasattr(other, "contacts") or other.KIND == "tilt" or COIL_PINS[0] in other.terminals():
                    if other is not part:
                        return False  # it depends on a contact, which may close
                left += [self.nets[owner, b if pin == a else a] for a, b, *_ in other.conductors() if pin in (a, b)]
        return True

    # ── the trials ───────────────────────────────────────────────────────────
    def run(self, steps) -> None:
        for _ in range(steps):
            if self.cancelled():
                return
            self.engine.run_idle(STEP)

    def settle(self) -> None:
        """Until everything with a supply runs, or a supply behind a rectifier has had the time that it takes."""
        self.run(round(SETTLES[0] / STEP))
        slow = any(part.GIVES or isinstance(part, (Regulator, PoweredPart)) for part in self.parts.values())
        for turn in range(round((SETTLES[1] - SETTLES[0]) / STEP / 10) if slow else 0):
            waits = turn < 4 or any(not state.ready and not state.shorted for state in self.engine.board_power.values()) or any(
                isinstance(part, PoweredPart) and not part.powered for part in self.parts.values())
            if not waits or self.cancelled():
                return
            self.run(10)

    def look(self) -> None:
        for part in self.parts.values():
            if isinstance(part, PoweredPart) and part.powered or isinstance(part, LogicIC) and (
                    part.supply_volts >= part.MODEL.supply_range[0]):
                self.ran.add(part.id)
            for branch in self.hub.part_branches.get(part.id, ()):
                volts, amps, *_ = branch.means
                key = part.id, branch.index
                if abs(amps) >= self.lit[key]:
                    self.lit[key] = abs(amps)
                if abs(volts) > abs(self.volts.get(key, 0.0)):
                    self.volts[key] = volts

    def stresses(self, trial="", only=None) -> None:
        for uid, reading in stress_readings(self.engine).items():
            if uid in self.shorted or only is not None and not only(uid, reading):
                continue
            burns = reading.reading > reading.limit + 1e-6
            name = self.name(uid)
            here = name if reading.terminal in ("VCC", "Motor", "Resistor", "Diode", "Capacitor", getattr(self.parts.get(uid), "LABEL", None)) else f"{reading.terminal} of {name}"
            code, fix, more = ADVICE.get(reading.title, ("OVERLOAD", "Check the wiring around it.", ""))
            if reading.title == "Overcurrent" and uid not in self.parts:
                fix, more = PIN_ADVICE
            elif reading.title == "Overcurrent" and self.parts[uid].KIND not in LIGHTS:
                fix, more = "Put a resistor in its way, or use a part for more current.", ""
            elif reading.title == "Overheating" and self.parts[uid].KIND == "transformer":
                fix = "Take less from its secondary, or use a transformer for more VA. Direct current also heats it."
            amount = f"{reading.reading:.3g} {reading.unit}"
            limit = f"{reading.limit if burns else reading.warning:g} {reading.unit}"
            if reading.title == "Reverse polarity":
                text, fix = f"{here} has plus and minus swapped ({reading.reading:.3g} V backward).", fix
            elif reading.title == LOW_BATTERY:
                text = f"{name} is empty." if reading.reading >= 100 else f"{name} has {100 - reading.reading:.0f} % of its charge left."
            elif reading.title == "Reverse voltage":
                text = f"{here} gets {amount} in the wrong direction{trial}, and it takes {limit}."
            else:
                text = f"{here} {'burns' if burns else 'gets hot' if reading.title == 'Overheating' else 'is above its rating'}{trial}: {amount}, and it takes {limit}."
            finding = Finding(ERROR if burns else WARNING, ("E_" if burns else "W_") + code, uid, text, fix, more)
            if not any(other.owner == uid and other.code == finding.code for other in self.found.values()):
                self.found[finding.key] = finding

    def trials(self) -> None:
        hub, engine = self.hub, self.engine
        self.look()
        self.stresses()
        for uid, (title, message, *_) in {**engine.undervolt, **engine.overloads}.items():
            if uid not in self.shorted:
                self.add(WARNING, "W_SUPPLY_OVERLOAD", uid, f"{self.name(uid)}: {title.lower()}. {message}",
                         "Give the motors and other large loads a supply of their own, and join only the GND.")
        pins = []
        for uid in self.plan.boards:
            if not engine.powered(uid):
                continue
            for pin in engine._io_pins(uid):
                key = board_pin(uid, pin)
                end = MCU, key
                if not self.wired(end) or end not in self.nets:
                    continue
                net = hub.nets[self.nets[end]]
                rail = next((other for other in self.members[self.nets[end]] if other[0] == MCU and native_pin(other[1]) in ("GND", "5V", "3V3")), None)
                if rail is not None:
                    level = "HIGH" if native_pin(rail[1]) == "GND" else "LOW"
                    self.add(WARNING, "W_PIN_ON_RAIL", uid, f"{self.pin(end)} is wired straight to {self.pin(rail)}.",
                             f"Fine as an input. If the sketch makes it an output and sets it {level}, the pin burns: put 10 kΩ in between.")
                elif net.rail_voltage is None and not net.grounded and any(self.reaches(end)):
                    pins.append((key, pin_name(self.plan.boards[uid], pin)))
        pins = pins[:MOST_PINS]

        def lights(uid, reading):
            """What the sketch alone can do to a part. Two outputs that meet are the sketch's business, not the wiring's."""
            part = self.parts.get(uid)
            return part is not None and part.KIND in LIGHTS and "vercurrent" in reading.title or part is None and reading.reading != 1000 * PIN_SHORT_AMPS

        def put(level, *keys):
            for key in keys:
                hub.mcu_update(key, mode="out", level=level)

        for rest in (0, 1):
            put(rest, *(key for key, _ in pins))
            self.run(2)
            self.look()
            for key, label in pins:
                if self.cancelled():
                    return
                put(1 - rest, key)
                self.run(1)
                self.look()
                self.stresses(f" when {label} is {'LOW' if rest else 'HIGH'}", lights)
                put(rest, key)
        self.run(2)
        self.look()

    def reaches(self, end):
        """Whether anything on this pin's wire carries a current or listens."""
        for owner, _pin in self.members[self.nets[end]]:
            if owner in self.parts and not isinstance(self.parts[owner], (BreadboardPart, HeaderPart)):
                yield True

    def result(self) -> list[Finding]:
        self.shorts()
        self.settle()
        self.boards()
        self.trials()
        self.modules()
        self.simple()
        order = {ERROR: 0, WARNING: 1}
        return sorted(self.found.values(), key=lambda finding: order[finding.severity])


# What to do about each reading of sim/stress.py: the end of its code, the advice, and why.
ADVICE = {
    "Overcurrent": ("OVERCURRENT", "Put a resistor in series with it. 220 Ω suits an LED on 5 V.",
                    "An LED does not limit its own current. Without a resistor it takes all that it gets."),
    "Peak overcurrent": ("OVERCURRENT", "Use a larger resistor.", ""),
    "Base current": ("OVERCURRENT", "Put 1 kΩ between the pin and the base.", ""),
    "Overvoltage": ("OVERVOLTAGE", "Use a supply with a lower voltage, or a regulator before it.", ""),
    "Signal too high": ("OVERVOLTAGE", "Put a level shifter in between, or two resistors that divide the voltage, such as 1 kΩ and 2 kΩ.",
                        "An input stands little more than the supply of its own chip."),
    "Gate voltage": ("OVERVOLTAGE", "Drive the gate with a lower voltage.", ""),
    "Reverse voltage": ("REVERSED", "Swap its two legs, or use a diode for a higher voltage.", ""),
    "Reverse polarity": ("REVERSED", "Swap its plus and minus.", "Most parts survive this only for a moment."),
    "Overheating": ("OVERHEATING", "Use a larger resistor, or a part for more watts.", ""),
    LOW_BATTERY: ("BATTERY", "Put in new batteries: right-click it, or set its charge to 100 %.", "It gives less voltage and current the emptier it is."),
    "Charging": ("REVERSED", "Take the battery off the other supply. It cannot be charged this way.", ""),
}


PIN_ADVICE = ("Let a transistor, a relay module or a driver switch it, or put a resistor in series.",
              "A pin of a board gives 40 mA at most, and 20 mA is a good limit. Motors and coils take much more.")


def diagnose(plan: Plan, cancelled=lambda: False) -> list[Finding]:
    """Everything that is wrong with the circuit, the errors first."""
    if not plan.parts and not plan.boards:
        return []
    return _Survey(plan, cancelled).result()


def counts(findings) -> tuple[int, int]:
    errors = sum(finding.severity == ERROR for finding in findings)
    return errors, len(findings) - errors
