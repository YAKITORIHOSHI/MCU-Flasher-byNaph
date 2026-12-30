"""Sensors with one voltage for what they measure, the MQ gas sensors, and two that measure a distance with light."""

from __future__ import annotations

from ..transient import CLOCK_HZ
from .base import CATALOG, Part, PoweredPart, PropDef
from .sensors import GasSensorPart, _FieldSensor


class _ProbePart(PoweredPart):
    """VCC, GND, and an output whose voltage follows what a slider sets."""
    OUTPUT = "OUT"

    def terminals(self):
        found = super().terminals()
        return {"VCC": found["VCC"], self.OUTPUT: {"kind": "analog", "label": "Output"}, "GND": found["GND"]}

    def level(self) -> float:
        """The voltage at its output while it has power."""
        raise NotImplementedError

    @property
    def shown(self) -> float:
        return min(self.level(), self.supply_voltage) if self.powered else 0.0

    def _apply(self):
        if self.hub is not None:
            self.hub.set_part_analog(self.id, self.OUTPUT, self.shown if self.powered else None)

    def on_prop(self, name, value):
        self._apply()

    def on_net(self, pin_name, net, cycles):
        if pin_name in ("VCC", "GND"):
            self._apply()

    def on_rewire(self):
        self._apply()

    def state(self):
        return {**{name: self.props[name] for name in self.LIVE if name != "show_control"}, "volts": self.shown, "powered": self.powered}


class TemperaturePart(_ProbePart):
    """TMP36: 10 mV for each °C, and 0.5 V at 0 °C."""
    KIND, LABEL = "tmp36", "Temperature sensor TMP36"
    SIZE = (50, 65)
    SUPPLY_MIN, SUPPLY_BURNS, LOAD_AMPS = 2.7, 7.0, 50e-6
    READINGS = "OUT",
    LIVE = "celsius", "show_control"
    celsius = PropDef("float", 24.0, "Temperature (°C)", minimum=-40.0, maximum=125.0, step=.5)
    show_control = PropDef("bool", False, "Show control")

    def level(self):
        return .5 + self.props["celsius"] / 100


class SoilSensorPart(_ProbePart):
    """Two prongs and a transistor: the wetter the soil, the higher SIG."""
    KIND, LABEL = "soil", "Soil moisture sensor"
    SIZE = (70, 215)
    OUTPUT = "SIG"
    LOAD_AMPS = .005
    READINGS = "SIG",
    LIVE = "moisture", "show_control"
    DRY_OHMS, WET_OHMS = 1e6, 1500.0
    moisture = PropDef("float", 30.0, "Moisture (%)", minimum=0.0, maximum=100.0, step=1.0)
    show_control = PropDef("bool", False, "Show control")

    def level(self):
        """The soil between its prongs and a resistor of 10 kΩ share the supply, and in water it gives about 87 % of it."""
        wet = self.props["moisture"] / 100
        ohms = self.DRY_OHMS * (self.WET_OHMS / self.DRY_OHMS) ** (wet ** .45)
        return self.supply_voltage * 10_000 / (10_000 + ohms)


# ── the MQ series ────────────────────────────────────────────────────────────
class _MqModulePart(GasSensorPart):
    """An MQ sensor on the usual module. Its resistance is ``REFERENCE`` ohms at ``AT`` ppm and changes with ``SLOPE``,
    the straight line of its data sheet on paper with two logarithmic scales."""
    GAS, UNIT = "", "ppm"
    AT, REFERENCE, SLOPE = 1000.0, 10_000.0, -.45

    @property
    def volts(self) -> float:
        amount = self.props["ppm"]
        ohms = self.REFERENCE * (amount / self.AT) ** self.SLOPE if amount else self.CLEAN_OHMS
        ohms = min(self.CLEAN_OHMS, ohms) if self.SLOPE < 0 else max(self.CLEAN_OHMS, ohms)
        return self.supply_voltage * self.LOAD_OHMS / (self.LOAD_OHMS + ohms)


def _mq(number, gas, most, at, reference, slope, clean, *, heater=.15, unit="ppm", start=2.0):
    """One of the series. The figures are read from the curves of the makers' data sheets, for its main gas."""
    step = 1.0 if most <= 1000 else 10.0
    return type(f"Mq{number}Part", (_MqModulePart,), {
        "KIND": f"gas-mq{number}", "LABEL": f"Gas sensor MQ-{number}", "GAS": gas, "UNIT": unit, "__module__": __name__,
        "AT": at, "REFERENCE": reference, "SLOPE": slope, "CLEAN_OHMS": clean, "LOAD_AMPS": heater + .01,
        "ppm": PropDef("float", 0.0, f"{gas} ({unit})", minimum=0.0, maximum=float(most), step=step),
        "threshold": PropDef("float", start, "DO goes LOW above (V)", minimum=0.0, maximum=5.0, step=.1)})


GAS_SERIES = (
    _mq(3, "Alcohol", 500, 200, 4_000.0, -.66, 200_000.0),
    _mq(4, "Methane", 10_000, 1000, 15_000.0, -.36, 66_000.0),
    _mq(5, "Natural gas", 10_000, 1000, 10_000.0, -.40, 65_000.0),
    _mq(6, "LPG and butane", 10_000, 1000, 10_000.0, -.42, 100_000.0),
    _mq(7, "Carbon monoxide", 2_000, 100, 8_000.0, -.66, 220_000.0, heater=.07),
    _mq(8, "Hydrogen", 10_000, 1000, 5_000.0, -.69, 350_000.0),
    _mq(9, "Carbon monoxide", 1_000, 100, 8_000.0, -.45, 78_000.0, heater=.07),
    _mq(131, "Ozone", 1_000, 50, 60_000.0, .43, 12_000.0, unit="ppb", start=1.0),  # the only one whose resistance grows
    _mq(135, "Ammonia and smoke", 1_000, 100, 10_000.0, -.36, 36_000.0),
    _mq(136, "Hydrogen sulfide", 200, 10, 12_000.0, -.28, 43_000.0),
    _mq(137, "Ammonia", 500, 50, 12_000.0, -.26, 43_000.0),
    _mq(138, "Solvent vapors", 500, 50, 11_000.0, -.35, 60_000.0),
)


class Mq214Part(Part):
    """The bare can: a heater, and a layer whose resistance falls with methane once the heater has warmed it."""
    KIND, LABEL = "gas-mq214", "Gas sensor MQ-214"
    SIZE = (85, 115)
    GAS, UNIT, HUNGRY = "Methane", "ppm", True
    HEATER_OHMS, WARM_VOLTS, COLD_OHMS = 31.0, 4.0, 10e6
    SHOWS_WAVE = True
    LIVE = "ppm", "show_control"
    ppm = PropDef("float", 0.0, "Methane (ppm)", minimum=0.0, maximum=10_000.0, step=10.0)
    show_control = PropDef("bool", False, "Show control")

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.warm = False

    def terminals(self):
        return {"H1": {"kind": "digital", "label": "H (heater, 5 V)"}, "A": {"kind": "digital", "label": "A"},
                "B": {"kind": "digital", "label": "B"}, "H2": {"kind": "digital", "label": "H (heater, GND)"}}

    @property
    def resistance(self) -> float:
        if not self.warm:
            return self.COLD_OHMS
        ppm = self.props["ppm"]
        return min(80_000.0, 12_000 * (ppm / 5000) ** -.42) if ppm else 80_000.0

    def conductors(self):
        return ("H1", "H2", self.HEATER_OHMS, 0.0), ("A", "B", self.resistance, 0.0)

    @property
    def heater_volts(self) -> float:
        return sum(branch.mean(lambda volts, amps: abs(volts)) for branch in self.hub.part_branches.get(self.id, ())
                   if branch.index == 0) if self.live and not self.broken else 0.0

    def _changed(self):
        if self.hub is not None:
            self.hub.resistance_changed(self.id)

    def tick(self, dt, cycles):
        if (warm := self.heater_volts >= self.WARM_VOLTS) != self.warm:
            self.warm = warm
            self._changed()

    def on_prop(self, name, value):
        if name == "ppm":
            self._changed()

    def on_clock_reset(self):
        if self.warm:
            self.warm = False
            self._changed()

    def strain(self, engine):
        yield "Overvoltage", "Heater", self.heater_volts, 5.5, 7.0, "V"

    def state(self):
        return {"ppm": float(self.props["ppm"]), "ohms": self.resistance, "warm": self.warm}


# ── distance ─────────────────────────────────────────────────────────────────
class IrDistancePart(_FieldSensor):
    """Sharp GP2Y0A21YK: the nearer something is, the higher its voltage, from 10 to 80 cm."""
    KIND, LABEL = "ir-distance", "IR distance sensor GP2Y0A21"
    SIZE = (200, 105)
    SUPPLY_MIN, SUPPLY_BURNS, LOAD_AMPS = 4.5, 7.0, .030
    READINGS = "VO",
    FIELD = 10, 80, 5
    distance = PropDef("float", 30.0, "Distance cm", minimum=0.0, maximum=110.0, step=.5)
    angle = PropDef("float", 0.0, "Angle °", minimum=-20.0, maximum=20.0, step=1.0)

    def terminals(self):
        found = PoweredPart.terminals(self)
        return {"VO": {"kind": "analog", "label": "Output"}, "GND": found["GND"], "VCC": found["VCC"]}

    @property
    def volts(self) -> float:
        """The curve of its data sheet. Nearer than 10 cm it falls again, so a real one cannot tell 5 from 25 cm either."""
        if not self.powered:
            return 0.0
        distance = self.props["distance"] if abs(self.props["angle"]) <= self.FIELD[2] else 1e3
        at = lambda cm: (27.728 / cm) ** (1 / 1.2045)
        return at(distance) if distance >= 10 else at(10) * (.15 + .085 * distance)

    def _apply(self):
        if self.hub is not None:
            self.hub.set_part_analog(self.id, "VO", self.volts if self.powered else None)

    on_prop = lambda self, name, value: self._apply()
    on_rewire = _apply

    def on_net(self, pin_name, net, cycles):
        if pin_name != "VO":
            self._apply()

    def state(self):
        return {**self.place(), "volts": self.volts, "powered": self.powered}


class Vl53l1xPart(_FieldSensor):
    """VL53L1X: it times the flight of its own light, to the millimetre and up to 4 m. It speaks I2C with 16-bit registers.

    The libraries of Pololu, SparkFun and ST read the same registers. What only tunes a real chip is kept and read back.
    """
    KIND, LABEL = "vl53l1x", "ToF distance sensor VL53L1X"
    SIZE = (135, 105)
    SUPPLY_MIN, LOAD_AMPS = 2.6, .018
    FAST_SIGNALS = True
    ESP_BUS = "I2C"
    FIELD = 4, 400, 13
    ADDRESS = 0x29
    distance = PropDef("float", 120.0, "Distance cm", minimum=0.0, maximum=460.0, step=.1)
    angle = PropDef("float", 0.0, "Angle °", minimum=-30.0, maximum=30.0, step=1.0)
    # register: what it holds after the start
    DEFAULTS = {0x0006: 0xBC, 0x0007: 0xCC, 0x0030: 0x11, 0x0060: 0x0F, 0x006C: 0, 0x006D: 0, 0x006E: 0xA0, 0x006F: 0,
                0x00DE: 0x03, 0x00DF: 0x20, 0x00E5: 0x03, 0x010F: 0xEA, 0x0110: 0xCC, 0x0111: 0x10, 0x013E: 0xC7}
    REACH = {0x07: 136.0, 0x0B: 290.0}  # cm by its distance mode, short and medium. Long sees everything

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._engine = None
        self._forget()

    def _forget(self):
        self.registers = dict(self.DEFAULTS)
        self.i2c_address = self.ADDRESS
        self._at, self._taken, self._started, self._count = 0, 0, None, 0
        self.reading = None  # the latest distance in mm, or None before one and while nothing is in reach

    def terminals(self):
        return {"VCC": {"kind": "power", "label": "VCC (3.3 V or 5 V)"}, "GND": {"kind": "power", "label": "GND"},
                "SDA": {"kind": "i2c", "label": "SDA"}, "SCL": {"kind": "i2c", "label": "SCL"},
                "XSHUT": {"kind": "digital", "label": "XSHUT (LOW switches it off)"}, "GPIO1": {"kind": "digital", "label": "GPIO1 (interrupt)"}}

    def on_attached(self, engine):
        self._engine = engine

    @property
    def shut(self) -> bool:
        net = self.hub.nets.get(self.hub.term_net.get((self.id, "XSHUT"))) if self.hub is not None else None
        return net is not None and (self.id, "XSHUT") in self.hub.wired and net.loose is None and net.level == 0

    @property
    def powered(self) -> bool:
        return self.supply_voltage > 0 and not self.shut

    def on_net(self, pin_name, net, cycles):
        if pin_name in ("VCC", "GND", "XSHUT") and not self.powered:
            self._restart()

    def on_clock_reset(self):
        self._restart()

    def _restart(self):
        moved = self.i2c_address != self.ADDRESS
        self._forget()
        if moved and self._engine is not None:
            self._engine.post(self._engine._rewire_i2c)

    # ── measuring ────────────────────────────────────────────────────────────
    def _word(self, at) -> int:
        return self.registers.get(at, 0) << 8 | self.registers.get(at + 1, 0)

    @property
    def period(self) -> int:
        """Clock cycles from one reading to the next: what the sketch set, and never less than a reading takes."""
        ticks = self._word(0x006C) << 16 | self._word(0x006E)
        return round(max(.02, ticks / max(1, self._word(0x00DE) & 0x3FF) / 1065 if ticks < 1 << 28 else .05) * CLOCK_HZ)

    @property
    def ready(self) -> bool:
        return self._started is not None and self.hub is not None and not 0 <= self.hub._now() - self._started < self.period

    def _measure(self):
        """Put a finished reading into the registers: its state, the light that came back, and the millimetres."""
        cm, reach = self.props["distance"], self.REACH.get(self.registers.get(0x0060, 0), self.FIELD[1])
        seen = self.seen and cm <= reach
        self.reading = round(cm * 10) if seen else None
        # A driver that corrects the reading by 2011 / 2048 says so with its own target rate for the light.
        raw = round((self.reading or 0) * (2048 / 2011 if self._word(0x0024) == 0x0A00 else 1))
        self._count = self._count % 255 + 1
        signal = min(0xFFFF, round(128 * 40 / max(.1, cm / 30) ** 2)) if seen else 8
        words = 0x1000, signal, 0x0008, 0x0010 if seen else 0x0200, 0x0400, raw, signal
        self.registers |= {0x0088: 0x20, 0x0089: 9 if seen else 4, 0x008A: 0, 0x008B: self._count}
        for place, word in enumerate(words):
            self.registers |= {0x008C + 2 * place: word >> 8, 0x008D + 2 * place: word & 0xFF}

    # ── I2C ──────────────────────────────────────────────────────────────────
    def i2c_start(self, read):
        if not read:
            self._taken = 0

    def i2c_write(self, byte):
        if self._taken < 2:
            self._at = (self._at << 8 | byte) & 0xFFFF
        else:
            self._store(self._at, byte)
            self._at = self._at + 1 & 0xFFFF
        self._taken += 1
        return True

    def i2c_read(self, ack):
        at, self._at = self._at, self._at + 1 & 0xFFFF
        if at == 0x0031:  # its interrupt line, which is LOW or HIGH for a new reading, as the sketch chose
            return self.ready ^ (self.registers.get(0x0030, 0) >> 4 & 1), True
        if at == 0x0089 and self.ready:
            self._measure()
        elif at == 0x0096 and self.ready and self._taken == 2:
            self._measure()
        return self.registers.get(at, 0), True

    def i2c_stop(self):
        pass

    def _store(self, at, byte):
        if at == 0x0000 and not byte & 1:
            address = self.i2c_address
            self._forget()
            self.i2c_address = address
            return
        self.registers[at] = byte
        if at == 0x0001 and byte & 0x7F != self.i2c_address and self._engine is not None:
            self.i2c_address = byte & 0x7F
            self._engine.post(self._engine._rewire_i2c)
        elif at == 0x0087:
            self._started = self.hub._now() if byte & 0x70 else None
        elif at == 0x0086 and self._started is not None:
            self._started = self.hub._now()

    def state(self):
        return {**self.place(), "powered": self.powered, "mm": self.reading, "address": self.i2c_address, "ranging": self._started is not None}


PROBES = TemperaturePart, SoilSensorPart
CATALOG.update((part.KIND, part) for part in (*PROBES, *GAS_SERIES, Mq214Part, IrDistancePart, Vl53l1xPart))
