"""Bare relays, the stepper motor 28BYJ-48 with its ULN2003 driver board, and the vibration motor."""

from __future__ import annotations

from math import atan2, cos, exp, pi, sin

from ..pinhub import INPUT_HIGH_VOLTS
from ..solver import laws
from ..transient import CLOCK_HZ
from .base import CATALOG, Part, PoweredPart, PropDef
from .inductors import SPARK_OHMS, SPARK_VOLTS
from .motors import MotorPart


class VibrationMotorPart(MotorPart):
    """A coin motor: a weight beside its axle shakes it."""
    KIND, LABEL = "vibration-motor", "Vibration motor"
    SIZE = (65, 125)
    RPM_PER_VOLT, STALL_AT = 6000.0, 3.0
    running_ma = PropDef("float", 45.0, MotorPart.running_ma.label, minimum=1.0, maximum=20_000.0, step=1.0)
    stall_ma = PropDef("float", 136.0, "Starting and stall current at 3 V (mA)", minimum=1.0, maximum=20_000.0, step=1.0)
    WARN_VOLTS, MOST_VOLTS = 3.8, 6.0
    SPIN_UP = .06
    HALF_RPM = 4000.0

    def state(self):
        found = super().state()
        return {**found, "shake": round(1 - exp(-abs(found["rpm"]) / self.HALF_RPM), 3)}


# ── relays without a module ──────────────────────────────────────────────────
class BareRelayPart(Part):
    """A coil that moves a contact. It needs a transistor, because a pin of a board cannot feed it."""
    KIND, LABEL = "relay-spdt", "Relay SPDT 5 V"
    SIZE = (165, 115)
    HUNGRY = CALM = SHOWS_WAVE = True
    COIL_OHMS, HENRIES, PULLS_AT, LETS_GO_AT = 69.0, .2, 3.75, .5
    WARN_VOLTS, MOST_VOLTS = 6.5, 9.0
    MOST_AMPS = 3.0  # through a contact
    SWITCH_SECONDS = .005
    POLES = "",

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._engine, self.on, self._waited, self._amps = None, False, 0.0, 0.0

    def terminals(self):
        found = {"COIL1": {"kind": "digital", "label": "Coil"}, "COIL2": {"kind": "digital", "label": "Coil"}}
        for pole in self.POLES:
            found |= {f"COM{pole}": {"label": f"COM{pole}"}, f"NC{pole}": {"label": f"NC{pole} (opens)"}, f"NO{pole}": {"label": f"NO{pole} (closes)"}}
        return found

    def conductors(self):
        return (("COIL1", "COIL2", self.COIL_OHMS, laws.coil(self.HENRIES, self.COIL_OHMS)),
                *((*pins, SPARK_OHMS, SPARK_VOLTS) for pins in (("COIL1", "COIL2"), ("COIL2", "COIL1"))))

    def charge(self, index):
        return self._amps, 0.0

    def keep(self, index, one, two, volts, amps):
        self._amps = one

    def internal_connections(self):
        return tuple((f"COM{pole}", f"{'NO' if self.on else 'NC'}{pole}") for pole in self.POLES)

    def fixed_connections(self):
        return ()

    @property
    def coil_volts(self) -> float:
        """What holds its contact: the volts that would drive its present current. That lasts a little longer than the supply."""
        coil = next(iter(self.hub.part_branches.get(self.id, ())), None) if self.live and not self.broken else None
        return coil.mean(lambda volts, amps: abs(amps)) * self.COIL_OHMS if coil else 0.0

    def tick(self, dt, cycles):
        wanted = self.coil_volts >= (self.LETS_GO_AT if self.on else self.PULLS_AT)
        self._waited = self._waited + dt if wanted != self.on else 0.0
        if self._waited >= self.SWITCH_SECONDS:
            self._move(wanted)

    def _move(self, on):
        self.on, self._waited = on, 0.0
        if self._engine is not None:
            self._engine.contact_changed()

    def on_attached(self, engine):
        self._engine = engine

    def on_clock_reset(self):
        self._waited = self._amps = 0.0
        if self.hub is not None:
            self.hub.charge_changed()
        if self.on:
            self._move(False)

    def strain(self, engine):
        yield "Overvoltage", "Coil", self.coil_volts, self.WARN_VOLTS, self.MOST_VOLTS, "V"
        for pole in self.POLES:
            yield "Overcurrent", f"Contact COM{pole}", abs(engine.measure().edge((self.id, f"COM{pole}")).mean()), self.MOST_AMPS, 1.5 * self.MOST_AMPS, "A"

    def state(self):
        return {"on": self.on, "volts": round(self.coil_volts, 2)}


class DoubleRelayPart(BareRelayPart):
    """The same with two contacts that move together."""
    KIND, LABEL = "relay-dpdt", "Relay DPDT 5 V"
    SIZE = (150, 85)
    COIL_OHMS, HENRIES, MOST_AMPS = 125.0, .3, 2.0
    POLES = "1", "2"


BARE_RELAYS = BareRelayPart, DoubleRelayPart


# ── the stepper motor ────────────────────────────────────────────────────────
class Rotor:
    """The turning part of a 28BYJ-48. Its magnet follows the coils, and a gear of 1:64 makes 4096 half steps a turn.

    Four coils stand a quarter of a cycle apart, so a cycle is eight half steps. The magnet turns toward the middle of
    the coils that carry current, at most half a cycle away. When they run ahead of it further than that, it loses steps.
    """
    TURN = 4096
    FASTEST = 1700.0  # half steps a second, about what a real one follows without a load

    def __init__(self):
        self.clear()

    def clear(self):
        self.place = self.wanted = 0.0  # in half steps
        self.coils, self.since = (0, 0, 0, 0), 0

    def _go(self, now):
        left = self.wanted - self.place
        most = max(0, now - self.since) / CLOCK_HZ * self.FASTEST
        self.place += max(-most, min(most, left))
        self.since = now

    def energize(self, coils, now) -> None:
        """How strongly each coil pulls from now on, from 0 to 1."""
        if coils == self.coils:
            return
        self._go(now)
        self.coils = coils
        across, up = (sum(pull * turn(quarter * pi / 2) for quarter, pull in enumerate(coils)) for turn in (cos, sin))
        if across * across + up * up < .05:  # nothing pulls it, or all sides do
            self.wanted = self.place
            return
        ahead = (atan2(up, across) / (pi / 4) - self.place + 4) % 8 - 4
        self.wanted = self.place + (ahead if abs(ahead) < 3.99 else 0.0)

    def angle(self, now) -> float:
        """Where its axle points, in degrees."""
        self._go(now)
        return round(self.place * 360 / self.TURN, 3)


class StepperPart(Part):
    """28BYJ-48: four coils on one common wire. A pin of a board cannot feed them, so it needs its driver board."""
    KIND, LABEL = "stepper", "Stepper motor 28BYJ-48"
    SIZE = (150, 200)
    HUNGRY = CALM = True
    COILS = {"BLUE": "1 (blue)", "PINK": "2 (pink)", "YELLOW": "3 (yellow)", "ORANGE": "4 (orange)"}
    COIL_OHMS, MOVES_AT = 50.0, 3.0

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.rotor = Rotor()

    def terminals(self):
        return {**{name: {"kind": "digital", "label": label} for name, label in self.COILS.items()},
                "RED": {"kind": "digital", "label": "5 (red, 5 V)"}}

    def conductors(self):
        return tuple(("RED", name, self.COIL_OHMS, 0.0) for name in self.COILS)

    def _look(self, cycles):
        pulls = [0.0, 0.0, 0.0, 0.0]
        for branch in self.hub.part_branches.get(self.id, ()) if self.live and not self.broken else ():
            if (volts := abs(branch.means[0])) >= self.MOVES_AT:
                pulls[branch.index] = round(min(1.0, volts / 5), 1)
        self.rotor.energize(tuple(pulls), cycles)

    def on_current(self, pins, flow, strength, nominal, cycles):
        self._look(cycles)

    def on_net(self, pin_name, net, cycles):
        self._look(cycles)

    def on_rewire(self):
        self.rotor.coils = None

    def tick(self, dt, cycles):
        self._look(cycles)

    def on_clock_reset(self):
        self.rotor.clear()

    def strain(self, engine):
        for branch in self.hub.part_branches.get(self.id, ()):
            yield "Overvoltage", "Coil", branch.mean(lambda volts, amps: abs(volts)), 7.0, 14.0, "V"

    def state(self):
        coils = self.rotor.coils or (0, 0, 0, 0)
        return {"angle": self.rotor.angle(self.hub._now()) if self.hub is not None else 0.0, "coils": tuple(pull > 0 for pull in coils)}


class StepperDriverPart(PoweredPart):
    """The green ULN2003 board: a HIGH at IN1 to IN4 pulls the wire A to D of the motor down, and lights its LED."""
    KIND, LABEL = "uln2003", "Stepper driver ULN2003"
    SIZE = (150, 165)
    SUPPLY_MIN, SUPPLY_MAX, SUPPLY_WARNS = 4.5, 15.0, 12.0
    INPUT_MAX = 15.0
    INPUTS = "IN1", "IN2", "IN3", "IN4"
    OUTPUTS = "A", "B", "C", "D"
    LED_AMPS = .003
    LOSS, ON_OHMS = .7, 2.0  # volts and ohms of its Darlington transistors

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.switches = dict.fromkeys(range(4), 0)

    def terminals(self):
        found = {name: {"kind": "digital", "label": name} for name in self.INPUTS}
        found |= {"GND": {"kind": "power", "label": "− (GND)"}, "VCC": {"kind": "power", "label": "+ (5 to 12 V)"}}
        return found | {name: {"kind": "digital", "label": f"{name} (motor {number})"} for number, name in enumerate(self.OUTPUTS, 1)} | {
            "COM": {"kind": "power", "label": "Motor 5 (red)"}}

    def internal_connections(self):
        return (("COM", "VCC"),)

    def conductors(self):
        # Each output also has a diode to COM, which takes what a coil gives back.
        return (*((name, "GND", self.ON_OHMS, self.LOSS) for name in self.OUTPUTS), *((name, "COM", 1.0, .9) for name in self.OUTPUTS))

    def _wanted(self, name):
        net = self.hub.nets[self.hub.term_net[self.id, name]]
        if not self.powered or net.loose is not None or (self.id, name) not in self.hub.wired:
            return 0
        if net.pwm is not None and 0 < net.pwm[0] < 1:
            return net.pwm
        return int(self.hub.volts((self.id, name)) > min(1.9, INPUT_HIGH_VOLTS))

    def _evaluate(self):
        if self.hub is not None:
            self.hub.turn(self.id, {number: self._wanted(name) for number, name in enumerate(self.INPUTS)})

    def on_net(self, pin_name, net, cycles):
        if pin_name in (*self.INPUTS, "VCC", "GND"):
            self._evaluate()

    def on_rewire(self):
        self._evaluate()

    @property
    def lit(self) -> tuple:
        return tuple(self.powered and bool(self.switches[number]) for number in range(4))

    def load_amps(self, volts):
        return self.LED_AMPS * sum(map(bool, self.switches.values())) if volts >= self.SUPPLY_MIN else 0.0

    def strain(self, engine):
        for branch in self.hub.part_branches.get(self.id, ()):
            yield "Overcurrent", f"Output {branch.pins[0]}", branch.means[1] * 1000, 500, 800, "mA"

    def state(self):
        return {"powered": self.live and self.powered, "on": self.lit}


class StepperSetPart(StepperDriverPart):
    """The motor with its plug already in the driver board."""
    KIND, LABEL = "stepper-set", "Stepper motor with driver"
    SIZE = (330, 190)
    CALM = True
    SUPPLY_WARNS = 7.0

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.rotor = Rotor()

    def terminals(self):
        return {name: info for name, info in super().terminals().items() if name in (*self.INPUTS, "GND", "VCC")}

    def internal_connections(self):
        return ()

    def conductors(self):
        return tuple(("VCC", "GND", StepperPart.COIL_OHMS + self.ON_OHMS, self.LOSS) for _ in self.OUTPUTS)

    def _look(self, cycles):
        pull = round(min(1.0, (self.supply_voltage - self.LOSS) / 4.3), 1) if self.live and self.powered else 0.0
        self.rotor.energize(tuple(pull * (on[0] if isinstance(on, tuple) else on or 0) for on in self.switches.values()), cycles)

    def on_net(self, pin_name, net, cycles):
        super().on_net(pin_name, net, cycles)
        self._look(cycles)

    def on_rewire(self):
        super().on_rewire()
        self.rotor.coils = None

    def tick(self, dt, cycles):
        self._look(cycles)

    def on_clock_reset(self):
        self.rotor.clear()

    def state(self):
        return {**super().state(), "angle": self.rotor.angle(self.hub._now()) if self.hub is not None else 0.0}


STEPPERS = StepperPart, StepperDriverPart, StepperSetPart
CATALOG.update((part.KIND, part) for part in (VibrationMotorPart, *BARE_RELAYS, *STEPPERS))
