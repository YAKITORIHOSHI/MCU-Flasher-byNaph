"""Motors, and relays, whose coil moves a contact."""

from __future__ import annotations

from math import copysign, exp

from ..circuit import on_grid
from ..pinhub import INPUT_HIGH_VOLTS
from .base import CATALOG, Part, PoweredPart, PropDef


SHOWN_RPM = 110


class MotorPart(Part):
    """Its speed makes a voltage of its own against the supply. So it takes much current as it starts, and little later."""
    KIND, LABEL = "dc-motor", "DC motor"
    SIZE = (130, 110)
    CALM = True
    RPM_PER_VOLT = 2100.0
    WARN_VOLTS, MOST_VOLTS = 7.5, 12.0
    SPIN_UP, SPIN_DOWN = .03, .35  # seconds. The starting current is gone after about 100 ms
    HALF_RPM = 3000.0
    STALL_AT = 5.0  # volts
    running_ma = PropDef("float", 100.0, "Running current (mA)", minimum=1.0, maximum=20_000.0, step=1.0)
    stall_ma = PropDef("float", 1000.0, "Starting and stall current at 5 V (mA)", minimum=1.0, maximum=20_000.0, step=1.0)

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._own_volts, self._ohms, self.angle = 0.0, self.OHMS, 0.0

    @property
    def OHMS(self) -> float:  # noqa: N802  Its winding, which alone holds the current back while the axle stands still.
        return 1000 * self.STALL_AT / self.props["stall_ma"]

    @property
    def IDLE_AMPS(self) -> float:  # noqa: N802
        return self.props["running_ma"] / 1000

    def on_prop(self, name, value):
        if name in ("running_ma", "stall_ma"):
            self._ohms = self.OHMS
            if self.hub:
                self.hub.resistance_changed(self.id)

    def terminals(self):
        return {"M+": {"kind": "digital", "label": "+ (turns forward)"}, "M-": {"kind": "digital", "label": "−"}}

    def conductors(self):
        return (("M+", "M-", self._ohms, 0.0),)

    def _mean(self, reading) -> float:
        """Its volts (0) or amperes (1)."""
        return sum(branch.means[reading] for branch in self.hub.part_branches.get(self.id, ())) if self.live and not self.broken else 0.0

    @property
    def rpm(self) -> float:
        return self._own_volts * self.RPM_PER_VOLT

    def on_clock_reset(self):
        self._own_volts = 0.0
        self._resist(0.0)

    def _resist(self, volts) -> None:
        """Take in what the difference between the supply and the motor's own voltage drives through its winding."""
        # shortcut: a motor that turns faster than its supply asks for gives nothing back, and its winding makes no
        # spikes as it is switched off. Use an inductor once someone wants to see what the diode beside a motor is for.
        ohms = self.OHMS
        if abs(volts) > .05:
            left = abs(volts) - copysign(1, volts) * self._own_volts
            ohms *= abs(volts) / max(left, 1e-3 * abs(volts))
        if abs(ohms - self._ohms) > .03 * self._ohms:
            self._ohms = on_grid(ohms, .03) if ohms != self.OHMS else ohms
            if self.hub:
                self.hub.resistance_changed(self.id)

    def tick(self, dt, cycles):
        volts = self._mean(0)
        if not volts and not self._own_volts:
            return
        settled = copysign(max(0.0, abs(volts) - self.IDLE_AMPS * self.OHMS), volts)
        pushed = abs(settled) > abs(self._own_volts) or settled * self._own_volts < 0
        self._own_volts += (settled - self._own_volts) * (1 - exp(-dt / (self.SPIN_UP if pushed else self.SPIN_DOWN)))
        if abs(self._own_volts) < .02 and not settled:
            self._own_volts = 0.0
        # The picture turns slowly enough to be seen: a fast motor by less than one of its teeth in each frame.
        self.angle = (self.angle + copysign(SHOWN_RPM * (1 - exp(-abs(self.rpm) / self.HALF_RPM)), self.rpm) * 6 * dt) % 360
        self._resist(volts)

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
    """Up to sixteen of them on one board. The usual ones switch on with a LOW."""
    KIND, LABEL = "relay-board", "Relay board, 4 to 16 channels"
    trigger = PropDef("choice", "LOW", "Switches on at", choices=["LOW", "HIGH"])
    channels = PropDef("int", 4, "Channels", minimum=4, maximum=16, step=1)

    @property
    def names(self):
        return tuple(map(str, range(1, self.count + 1)))

    @property
    def count(self) -> int:
        return int(min(16, max(4, self.props["channels"])))

    @property
    def SIZE(self):
        return 70 + 70 * -(-self.count // 2), 300

    def spec(self):
        return f"{self.count} channels"

    def on_prop(self, name, value):
        if name == "channels" and self._engine is not None:
            self.on, self._waited = tuple(name for name in self.on if name in self.names), {}
            self._engine.terminals_changed(self)


RELAYS = RelayPart, RelayBoardPart
CATALOG.update((part.KIND, part) for part in (*MOTORS, *RELAYS))
