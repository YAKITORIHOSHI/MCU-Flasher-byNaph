"""What the window sees of a circuit that runs in a process of its own.

The circuit's process has the real engine and makes a frame many times a second: whatever a person can see of it that is
another than in the frame before. The window keeps the same parts, nets and boards, which stand still by themselves, and
puts each frame into them. So whatever draws or reads the circuit there works as if it ran in the window."""

from __future__ import annotations

import pickle
import time
from operator import attrgetter
from types import SimpleNamespace

from .card_image import CardImage
from .metering import Reading
from .parts.basic import _LightPart
from .parts.integrated import ACSupply
from .pinhub import Branch, Net, NET_STATE
from .spi import SpiDevice

# What a part has for the engine alone, or what each side has one of its own of.
LEFT_OUT = frozenset(("hub", "emit", "files", "_engine", "_schedule", "schedule", "_cores", "_known", "_load", "_loads", "part",
                      "spi_devices", "canvas_position", "next_in_line"))
SLOWLY = .06  # seconds from one look at the readings and the pins, which a person reads and does not watch, to the next
SHARE = 10  # or this many times as long as the look took, so that a large circuit has the time for itself
LONG = .001  # seconds that a part may take in every frame
NOTHING = Reading(0.0, 0.0, 0.0)
_net_state = attrgetter(*NET_STATE)


class ShownCard:
    """The card of an SD module, as far as the window tells about it. Its file is open in the circuit's process."""

    def __init__(self, path, length, full):
        self.path, self.length, self.full = path, length, full


class Inside(dict):
    """The state of a chip that is a part of a part, such as the card in a module."""


def state_of(thing, shown=False) -> dict:
    """Everything that a part, or a chip in it, remembers, or what the window needs of it to show it."""
    found = dict(vars(thing))
    if shown:
        found |= thing.for_window()
    for name in LEFT_OUT:
        found.pop(name, None)
    for name in ("slot", "touch"):
        if isinstance(chip := found.get(name), SpiDevice):
            found[name] = Inside(state_of(chip))
    if isinstance(image := found.get("image"), CardImage):
        found["image"] = ShownCard(image.path, image.length, image.full)
    return found


def put_state(thing, state: dict) -> None:
    """Let a part, or a chip in it, remember this instead."""
    own = vars(thing)
    for name in own.keys() - state.keys() - LEFT_OUT:
        del own[name]
    for name, value in state.items():
        if type(value) is Inside:
            put_state(own[name], value)
        elif name == "props" and type(own.get(name)) is dict:
            own[name].clear()
            own[name].update(value)
        else:
            own[name] = value


class Seen:
    """The readings of all parts and boards at one moment, in place of `sim/metering.py::Currents`."""

    def __init__(self, parts=(), boards=(), halves=()):
        self.parts, self.boards, self.halves = dict(parts), dict(boards), dict(halves)

    @classmethod
    def of(cls, engine) -> "Seen":
        now = engine.measure()
        return cls({uid: now.part(uid) for uid in engine.parts}, (),
                   {uid: now.edge(uid).halves() for uid, part in engine.parts.items() if isinstance(part, ACSupply)})

    def part(self, uid):
        return self.parts.get(uid)

    def board(self, uid):
        return self.boards.get(uid, (NOTHING, NOTHING))

    def edge(self, uid):
        return SimpleNamespace(halves=lambda: self.halves.get(uid, (0.0, 0.0)))


class ShownPath(Branch):
    """What a path of a part carries. Its nets are only numbers here, since nothing is solved with it. The steps of a wave come
    only for a part that says SHOWS_WAVE, because they are most of what a frame would have in it."""

    __slots__ = ()

    def __init__(self, index, pins, a, b, means, flows):
        self.index, self.pins, self.a, self.b = index, pins, a, b
        self.flows = flows or (((1.0, *means[:2]),),)
        self._means = means


def net_amps(hub, net) -> float:
    """`PinHub.net_amps` from the paths that the window has, whose nets are numbers."""
    if net.source is None or net.shorted:
        return 0.0
    return sum(path.means[1] * ((path.a == net.nid) - (path.b == net.nid)) for paths in hub.part_branches.values() for path in paths)


class Watcher:
    """Makes the frames, in the circuit's process."""

    def __init__(self, engine):
        self.engine = engine
        self._parts, self._nets, self._pins, self._paths, self._rest = {}, {}, {}, {}, {}
        self._wiring = None
        self._words = {}
        self._later, self._long = {}, set()  # parts that take long, and when each of them has its next turn
        self._measured, self._slowly = None, 0.0
        self._flash = {uid: uno.flash for uid, uno in engine.unos.items()}
        self._lights = [part for part in engine.parts.values() if isinstance(part, _LightPart)]

    def hurry(self) -> None:
        """Tell everything in the next frame, also what usually comes less often."""
        self._slowly = 0.0
        self._later.clear()

    def frame(self) -> dict:
        engine, hub, now = self.engine, self.engine.hub, time.monotonic()
        cycles = engine.cpu_cycles()
        if hub.live:
            hub.present()
        for part in self._lights:
            part.sample_light(cycles)
        found = {"cycles": cycles, "seconds": engine.circuit_seconds, "running": engine.running,
                 "clocks": {uid: uno.machine.cpu.cycles for uid, uno in engine.unos.items() if uno.machine is not None},
                 "light": {uid: uno.light.brightness_at(uno.machine.cpu.cycles) for uid, uno in engine.unos.items()
                           if uno.machine is not None}}
        self._see_wiring(found)
        nets, pins, parts = {}, {}, {}
        for nid, net in hub.nets.items():
            if (state := _net_state(net)) != self._nets.get(nid):
                nets[nid] = self._nets[nid] = state
        for key, state in hub.mcu.items():
            if state != self._pins.get(key):
                pins[key] = self._pins[key] = dict(state)
        began = time.perf_counter()
        for uid, part in engine.parts.items():
            if now < self._later.get(uid, 0.0):
                continue
            if part.ONLY_WORDS:  # only a person changes it, and its picture may be large
                if (look := {**vars(part), "props": dict(part.props)}) == self._words.get(uid):
                    continue
                self._words[uid] = look
            if (state := pickle.dumps(state_of(part, True), 5)) != self._parts.get(uid):
                parts[uid] = self._parts[uid] = state
            began, took = (ended := time.perf_counter()), ended - began
            if took > LONG:  # such as an oscilloscope at a slow time base, whose picture hardly moves in between
                self._long.add(uid)
                self._later[uid] = now + SHARE * took * len(self._long)
            else:
                self._long.discard(uid)
        found |= {"nets": nets, "pins": pins, "parts": parts}
        if hub.sent:
            found["sent"], hub.sent = hub.sent, {}
        for name, value in self._others(now):
            if name not in self._rest or value != self._rest[name]:
                found[name] = self._rest[name] = value
        for uid, uno in engine.unos.items():
            if uno.flash is not self._flash.get(uid):
                self._flash[uid] = uno.flash
                found.setdefault("flash", {})[uid] = uno.flash
        return found

    def _see_wiring(self, found) -> None:
        """The nets themselves, which are other ones after each press of a button."""
        hub = self.engine.hub
        if (wiring := (hub.wire_style_revision, dict(hub._refs), hub.usb_boards)) == self._wiring:
            return
        if self._wiring is None or wiring[0] != self._wiring[0]:
            self._nets.clear()
        self._wiring = wiring
        found["wiring"] = {"nets": {nid: (net.members, net.ends, net.grounded) for nid, net in hub.nets.items()},
                           "term_net": hub.term_net, "wired": hub.wired, "refs": hub._refs, "usb": hub.usb_boards,
                           "roles": hub._part_terminals, "revision": hub.wire_style_revision}

    def _others(self, now):
        """Whatever else the window shows, by name."""
        engine, hub = self.engine, self.engine.hub
        yield "board_power", dict(engine.board_power)
        yield "logic_volts", dict(hub.logic_volts)
        yield "fed", dict(hub.fed)
        yield "damaged_boards", set(engine.damaged_boards)
        yield "browned_out", dict(engine.browned_out)
        yield "stress_alerts", dict(engine.stress_alerts)
        yield "exposure", dict(engine.stress_exposure)
        yield "undervolt", engine.undervolt
        yield "overloads", engine.overloads
        yield "usb", {uid: engine.usb_reading(uid) for uid in engine.board_keys}
        yield "started", {uid: uno.started for uid, uno in engine.unos.items()}
        yield "resets", {uid: uno.reset_held for uid, uno in engine.unos.items()}
        yield "display", {uid: lights for uid in engine.unos if (lights := engine.board_lights(uid))}
        if now >= self._slowly:
            paths = {uid: [(path.index, path.pins, path.a.nid, path.b.nid, path.means, tuple(path.flows) if engine.parts[uid].SHOWS_WAVE else ())
                           for path in branches] for uid, branches in hub.part_branches.items()}
            yield "paths", {uid: found for uid, found in paths.items() if found != self._paths.get(uid)} | {
                uid: [] for uid in self._paths.keys() - paths.keys()}
            self._paths = paths
            yield "infos", {uid: {pin: uno.machine.pin_info(pin) for pin in uno.chip.PINS}
                            for uid, uno in engine.unos.items() if uno.machine is not None}
            if (measured := engine.measure()) is not self._measured:
                self._measured = measured
                yield "seen", Seen.of(engine)
                yield "waves", hub.half_waves()
            yield "boards", {uid: measured.board(uid) for uid in engine.board_keys}
            self._slowly = time.monotonic() + max(SLOWLY, SHARE * (time.monotonic() - now))


class ShownChip:
    """The processor of a board that runs in the circuit's process."""

    def __init__(self, display=False):
        self.cpu, self.infos, self.shown = SimpleNamespace(cycles=0), {}, ()
        if display:
            self.lights = lambda: self.shown

    def pin_info(self, pin) -> dict:
        return self.infos.get(pin) or {"num": pin, "name": str(pin), "mode": "in", "level": 0, "duty": None, "freq": None, "pwm_value": None}


class ShownLight:
    """The light of such a board."""
    level = 0.0

    def brightness_at(self, _cycles) -> float:
        return self.level

    def clear(self) -> None:
        self.level = 0.0


def show(engine, frame: dict) -> None:
    """Put a frame into the window's engine."""
    hub, unos = engine.hub, engine.unos
    engine._esp_cycles, engine.circuit_seconds, engine.running = frame["cycles"], frame["seconds"], frame["running"]
    for uid, uno in unos.items():
        if uid not in frame["clocks"]:
            uno.machine = None
            continue
        if uno.machine is None:
            uno.machine = ShownChip(hasattr(uno.chip, "lights"))
        uno.machine.cpu.cycles, uno.light.level = frame["clocks"][uid], frame["light"][uid]
    if (wiring := frame.get("wiring")) is not None:
        if wiring["revision"] != hub.wire_style_revision or hub.nets.keys() != wiring["nets"].keys():
            hub.nets.clear()
            hub.nets.update((nid, Net(nid)) for nid in wiring["nets"])
        for nid, (members, ends, grounded) in wiring["nets"].items():
            net = hub.nets[nid]
            net.members, net.ends, net.grounded = members, ends, grounded
        hub.term_net.clear()
        hub.term_net.update(wiring["term_net"])
        hub.wired, hub._refs, hub.usb_boards = wiring["wired"], wiring["refs"], wiring["usb"]
        hub._part_terminals, hub.wire_style_revision = wiring["roles"], wiring["revision"]
    for nid, state in frame["nets"].items():
        net = hub.nets[nid]
        for name, value in zip(NET_STATE, state):
            setattr(net, name, value)
    hub.mcu.update(frame["pins"])
    for uid, state in frame["parts"].items():
        if (part := engine.parts.get(uid)) is not None:
            put_state(part, pickle.loads(state))
    for uid, paths in frame.get("paths", {}).items():
        hub.part_branches[uid] = [ShownPath(*path) for path in paths]
    hub.sent.update(frame.get("sent", ()))
    for uid, flash in frame.get("flash", {}).items():
        unos[uid].flash = flash
    for uid, started in frame.get("started", {}).items():
        unos[uid].started = started
    for uid, held in frame.get("resets", {}).items():
        unos[uid].reset_held = held
    for uid, infos in frame.get("infos", {}).items():
        if (uno := unos.get(uid)) is not None and uno.machine is not None:
            uno.machine.infos = infos
    for uid, lights in frame.get("display", {}).items():
        if (uno := unos.get(uid)) is not None and uno.machine is not None:
            uno.machine.shown = lights
    for name in ("board_power", "damaged_boards", "browned_out", "stress_alerts"):
        if name in frame:
            setattr(engine, name, frame[name])
    if "exposure" in frame:
        engine._stress_exposure = frame["exposure"]
    for name in ("logic_volts", "fed"):
        if name in frame:
            setattr(hub, name, frame[name])
    if "boards" in frame:
        frame.setdefault("seen", engine.shown.get("seen") or Seen()).boards = frame["boards"]
    engine.shown.update({name: frame[name] for name in ("undervolt", "overloads", "usb", "seen", "waves") if name in frame})
