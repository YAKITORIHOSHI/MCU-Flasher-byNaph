"""An infrared receiver and the remote control for it. They speak NEC, as nearly every small remote does."""

from __future__ import annotations

from .base import CATALOG, Part, PoweredPart
from .sensors import _us

# The usual 21-key remote sends address 0 and these commands.
KEYS = {"CH−": 0x45, "CH": 0x46, "CH+": 0x47, "PREV": 0x44, "NEXT": 0x40, "PLAY": 0x43, "VOL−": 0x07, "VOL+": 0x15, "EQ": 0x09,
        "0": 0x16, "100+": 0x19, "200+": 0x0D, "1": 0x0C, "2": 0x18, "3": 0x5E, "4": 0x08, "5": 0x1C, "6": 0x5A,
        "7": 0x42, "8": 0x52, "9": 0x4A}
REPEAT_SECONDS = .110


def nec_frame(address: int, command: int) -> list:
    """What a receiver's output does for one key, as (level, µs)."""
    bits = address | (address ^ 255) << 8 | command << 16 | (command ^ 255) << 24
    found = [(0, 9000), (1, 4500)]
    for at in range(32):
        found += (0, 562), (1, 1687 if bits >> at & 1 else 562)
    return [*found, (0, 562)]


NEC_REPEAT = [(0, 9000), (1, 2250), (0, 562)]


class IrReceiverPart(PoweredPart):
    """A VS1838B: OUT is HIGH until it sees 38 kHz light."""
    KIND = "ir-receiver"
    LABEL = "IR receiver VS1838B"
    SIZE = (50, 90)
    LOAD_AMPS = .0004
    READINGS = "OUT",
    FAST_SIGNALS = True
    SUPPLY_MIN, SUPPLY_BURNS = 2.7, 6.0

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._schedule, self._until, self.command = None, 0, None

    def terminals(self):
        return {"OUT": {"kind": "digital", "label": "OUT"}, "GND": super().terminals()["GND"], "VCC": super().terminals()["VCC"]}

    def on_attached(self, engine):
        self._schedule = lambda at, fn: engine.add_scheduled(self.id, at, fn)

    def on_rewire(self):
        self._drive(1 if self.drives.get("OUT") is None else self.drives["OUT"])  # it may be in the middle of a code

    def on_clock_reset(self):
        self._until, self.command = 0, None
        self._drive(1)

    def on_net(self, pin_name, net, cycles):
        if pin_name in ("VCC", "GND") and (self.drives.get("OUT") is None) == self.powered:
            self._drive(1)

    def _drive(self, level):
        if self.hub is not None:
            self.hub.set_part_drive(self.id, "OUT", level if self.powered else None)

    def receive(self, frame, command) -> None:
        now = self.hub._now()
        if not self.powered or now < self._until:
            return
        self.command, at = command, now + _us(100)
        for level, length in frame:
            self._schedule(at, lambda level=level: self._drive(level))
            at += _us(length)
        self._until = at
        self._schedule(at, lambda: self._drive(1))

    def state(self):
        return {"powered": self.powered, "command": self.command, "busy": self.hub is not None and self.hub._now() < self._until}


class IrRemotePart(Part):
    """It reaches every IR receiver around, and sends as long as a key is held."""
    KIND = "ir-remote"
    LABEL = "IR remote"
    SIZE = (150, 315)
    LIVE = "key",

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._engine, self.key, self._waited = None, "", 0.0

    def on_attached(self, engine):
        self._engine = engine

    def set_key(self, key) -> None:
        """Press a key, or let go with an empty one."""
        self.key, self._waited = key if key in KEYS and self.live else "", 0.0
        if self.key:
            self._send(nec_frame(0, KEYS[self.key]))

    def press(self, down: bool, key: str = "") -> None:
        """A key of the keyboard pushes one of its keys or lets go. It sends one key at a time, the newest."""
        if down or key == self.key:
            self.set_key(key if down else "")

    def _send(self, frame):
        for part in self._engine.parts.values():
            if isinstance(part, IrReceiverPart):
                part.receive(frame, KEYS[self.key])

    def tick(self, dt, cycles):
        if self.key:
            self._waited += dt
            if self._waited >= REPEAT_SECONDS:
                self._waited -= REPEAT_SECONDS
                self._send(NEC_REPEAT)

    def on_clock_reset(self):
        self.key = ""

    def state(self):
        return {"key": self.key}


INFRARED = IrReceiverPart, IrRemotePart
CATALOG.update((part.KIND, part) for part in INFRARED)
