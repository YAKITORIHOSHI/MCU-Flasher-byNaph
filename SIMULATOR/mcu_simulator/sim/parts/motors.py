"""Motors, and relays, whose coil moves a contact."""

from __future__ import annotations

from math import copysign, exp

from ..pinhub import INPUT_HIGH_VOLTS
from ..solver import laws
from .base import CATALOG, Part, PoweredPart, PropDef


SHOWN_RPM = 110


class MotorPart(Part):
    """Its speed makes a voltage of its own against the supply. So it takes much current as it starts, and little later.

    That voltage stays while it runs out, and its winding answers with a spike when its current is cut.
    """
    KIND, LABEL = "dc-motor", "DC motor"
    SIZE = (130, 110)
    CALM = True
    RPM_PER_VOLT = 2100.0
    WARN_VOLTS, MOST_VOLTS = 7.5, 12.0
    SPIN_UP = .03  # seconds. The starting current is gone after about 100 ms
    HALF_RPM = 3000.0
    STALL_AT = 5.0  # volts
    running_ma = PropDef("float", 100.0, "Running current (mA)", minimum=1.0, maximum=20_000.0, step=1.0)
    stall_ma = PropDef("float", 1000.0, "Starting and stall current at 5 V (mA)", minimum=1.0, maximum=20_000.0, step=1.0)

    COIL_SECONDS = 3e-4  # how long its winding keeps a current going: inductance through resistance

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._amps = self._own_volts = self.angle = 0.0
        self.told = self._last = 0.0  # its own voltage when the supplies last looked at their load, and at the last tick
        self._law = self._make_law()

    @property
    def OHMS(self) -> float:  # noqa: N802  Its winding, which alone holds the current back while the axle stands still.
        return 1000 * self.STALL_AT / self.props["stall_ma"]

    @property
    def IDLE_AMPS(self) -> float:  # noqa: N802
        return self.props["running_ma"] / 1000

    def _make_law(self):
        ohms = self.OHMS
        return laws.motor(ohms, self.COIL_SECONDS * ohms, self.SPIN_UP / ohms, self.IDLE_AMPS)

    def on_prop(self, name, value):
        if name in ("running_ma", "stall_ma"):
            self._law = self._make_law()
            if self.hub:
                self.hub.resistance_changed(self.id)

    def terminals(self):
        return {"M+": {"kind": "digital", "label": "+ (turns forward)"}, "M-": {"kind": "digital", "label": "−"}}

    def conductors(self):
        return (("M+", "M-", self.OHMS, self._law),)

    def charge(self, index):
        return self._amps, self._own_volts

    def keep(self, index, one, two, volts, amps):
        self._amps, self._own_volts = one, two

    def _mean(self, reading) -> float:
        """Its volts (0) or amperes (1)."""
        return sum(branch.means[reading] for branch in self.hub.part_branches.get(self.id, ())) if self.live and not self.broken else 0.0

    @property
    def rpm(self) -> float:
        return self._own_volts * self.RPM_PER_VOLT if abs(self._own_volts) > 1e-3 else 0.0

    def on_clock_reset(self):
        self._amps = self._own_volts = self.told = self._last = 0.0
        if self.hub is not None:
            self.hub.charge_changed()

    def tick(self, dt, cycles):
        if not self._own_volts and not self.told:
            return
        apart, steady = abs(self._own_volts - self.told), abs(self._own_volts - self._last) < 5e-4
        self._last = self._own_volts
        if self.hub is not None and (apart > .1 or apart > 2e-3 and steady):  # it takes less from its supply now, or more
            self.told, self.hub.turned = self._own_volts, True
        # The picture turns slowly enough to be seen: a fast motor by less than one of its teeth in each frame.
        self.angle = (self.angle + copysign(SHOWN_RPM * (1 - exp(-abs(self.rpm) / self.HALF_RPM)), self.rpm) * 6 * dt) % 360

    def state(self):
        return {"rpm": self.rpm if self.live and not self.broken else 0.0, "angle": self.angle,
                "volts": self._mean(0), "amps": self._mean(1)}


class GearmotorPart(MotorPart):
    """The yellow TT motor: the same with a 1:48 gear."""
    KIND, LABEL = "gearmotor", "Hobby gearmotor 1:48"
    SIZE = (170, 245)
    RPM_PER_VOLT = 38.0
    HALF_RPM = 90.0
    running_ma = PropDef("float", 160.0, MotorPart.running_ma.label, minimum=1.0, maximum=20_000.0, step=1.0)
    stall_ma = PropDef("float", 1300.0, MotorPart.stall_ma.label, minimum=1.0, maximum=20_000.0, step=1.0)


MOTORS = MotorPart, GearmotorPart


class RelayPart(PoweredPart):
    """A relay module: a coil that takes 5 V moves the contact COM from NC to NO."""
    KIND, LABEL = "relay", "Relay module"
    SIZE = (200, 150)
    CALM = True
    SUPPLY_MIN, SUPPLY_MAX = 4.0, 6.0
    MOST_AMPS = 10.0  # through a contact
    SWITCH_SECONDS = .006
    trigger = PropDef("choice", "HIGH", "Switches on at", choices=["HIGH", "LOW"])
    coil_ma = PropDef("float", 71.4, "Current of each coil that is on (mA)", minimum=0.0, maximum=1000.0, step=.1)
    led_ma = PropDef("float", 5.0, "Lights of each channel that is on (mA)", minimum=0.0, maximum=100.0, step=.1)

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._engine, self.on, self._waited = None, (), {}

    @property
    def names(self) -> tuple:
        """What each channel's pins end with."""
        return "",

    def terminals(self):
        found = {"VCC": {"kind": "power", "label": "VCC (5 V)"}, "GND": {"kind": "power", "label": "GND"}}
        for name in self.names:
            found[f"IN{name}"] = {"kind": "digital", "label": f"IN{name}"}
        for name in self.names:
            found |= {f"NO{name}": {"label": f"NO{name} (closes)"}, f"COM{name}": {"label": f"COM{name}"}, f"NC{name}": {"label": f"NC{name} (opens)"}}
        return found

    def internal_connections(self):
        return tuple((f"COM{name}", f"NO{name}" if name in self.on else f"NC{name}") for name in self.names)

    def fixed_connections(self):
        return ()

    def _wanted(self, name) -> bool:
        """Whether its input asks for the coil. One that nothing holds does not."""
        net = self.hub.nets[self.hub.term_net[self.id, f"IN{name}"]]
        if net.loose is not None or (self.id, f"IN{name}") not in self.hub.wired:
            return False
        high = net.pwm[0] > .5 if net.pwm is not None else self.hub.volts((self.id, f"IN{name}")) > INPUT_HIGH_VOLTS
        return high == (self.props["trigger"] == "HIGH")

    def tick(self, dt, cycles):
        powered, on = self.powered, set(self.on)
        for name in self.names:
            if (powered and self._wanted(name)) == (name in on):
                self._waited.pop(name, None)
                continue
            self._waited[name] = self._waited.get(name, 0.0) + dt
            if self._waited[name] >= self.SWITCH_SECONDS:
                del self._waited[name]
                on ^= {name}
        if on != set(self.on):
            self._move(tuple(name for name in self.names if name in on))

    def _move(self, on) -> None:
        self.on = on
        if self._engine is not None:
            self._engine.contact_changed()

    def on_attached(self, engine):
        self._engine = engine

    def on_clock_reset(self):
        self._waited = {}
        if self.on:
            self._move(())

    def load_amps(self, volts):
        """Each coil that is on takes its current at 5 V, and so do the lights of its channel. The others take nothing."""
        return (self.props["coil_ma"] + self.props["led_ma"]) / 1000 * len(self.on) * volts / 5 if volts >= self.SUPPLY_MIN else 0.0

    def state(self):
        return {"powered": self.live and self.powered, "on": self.on}


class RelayBoardPart(RelayPart):
    """Two to sixteen of them on one board, up to eight in a row as on the real ones. The usual ones switch on with a LOW."""
    KIND, LABEL = "relay-board", "Relay board, 2 to 16 channels"
    ROW = 8
    trigger = PropDef("choice", "LOW", "Switches on at", choices=["LOW", "HIGH"])
    channels = PropDef("choice", 4, "Channels", choices=list(range(2, 17)))

    @property
    def names(self):
        return tuple(map(str, range(1, self.count + 1)))

    @property
    def count(self) -> int:
        return int(min(16, max(2, self.props["channels"])))

    @property
    def SIZE(self):
        return 70 + 70 * min(self.ROW, self.count), 170 if self.count <= self.ROW else 300

    def spec(self):
        return f"{self.count} channels"

    def on_prop(self, name, value):
        if name == "channels" and self._engine is not None:
            self.on, self._waited = tuple(name for name in self.on if name in self.names), {}
            self._engine.terminals_changed(self)


RELAYS = RelayPart, RelayBoardPart
CATALOG.update((part.KIND, part) for part in (*MOTORS, *RELAYS))
