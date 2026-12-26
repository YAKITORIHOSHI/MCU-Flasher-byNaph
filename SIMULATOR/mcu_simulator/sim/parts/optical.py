"""Parts that turn a current into light, or light into a current: the light bulb, the phototransistor and the photodiode."""

from __future__ import annotations

from .base import CATALOG, Part, PropDef
from .transistors import Transistor


class LightBulbPart(Part):
    """A filament. Cold it takes far more current than hot, and it glows as its temperature tells."""
    KIND, LABEL = "light-bulb", "Light bulb"
    SIZE = (80, 130)
    HUNGRY = True
    COLD, HOT = 293.0, 2700.0  # kelvin
    SECONDS = .06  # about what a small one needs to get bright
    volts = PropDef("choice", 6.0, "Rated voltage (V)", choices=[2.5, 3.8, 6.0, 12.0, 24.0, 120.0, 230.0])
    watts = PropDef("float", 1.0, "Rated power (W)", minimum=.1, maximum=100.0, step=.1)

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.kelvin = self.COLD
        self._ohms = self._resistance()

    def _resistance(self) -> float:
        hot = float(self.props["volts"]) ** 2 / float(self.props["watts"])
        return hot * (self.kelvin / self.HOT) ** 1.2

    def terminals(self):
        return {"1": {"kind": "digital", "label": "1"}, "2": {"kind": "digital", "label": "2"}}

    def conductors(self):
        return (("1", "2", self._ohms, 0.0),)

    @property
    def taken(self) -> float:
        """The watts that it takes now."""
        return sum(branch.mean(lambda volts, amps: volts * amps) for branch in self.hub.part_branches.get(self.id, ())) if self.live and not self.broken else 0.0

    def tick(self, dt, cycles):
        taken, rated = self.taken, float(self.props["watts"])
        if not taken and self.kelvin <= self.COLD:
            return
        left = dt
        while left > 0:  # it loses heat with the fourth power of its temperature, so a long step must be cut up
            step = min(left, .004)
            lost = rated * (self.kelvin / self.HOT) ** 4 + rated * .02 * (self.kelvin - self.COLD) / self.HOT
            self.kelvin = max(self.COLD, self.kelvin + (taken - lost) / rated * (self.HOT / self.SECONDS) * step)
            left -= step
        self._heat()

    def _heat(self):
        ohms = self._resistance()
        if abs(ohms - self._ohms) > .02 * self._ohms:
            self._ohms = ohms
            if self.hub is not None:
                self.hub.resistance_changed(self.id)

    @property
    def light(self) -> float:
        """Its light, where 1 is what it gives at its rated voltage."""
        return 0.0 if self.broken else min(1.6, (self.kelvin / self.HOT) ** 8)

    def on_prop(self, name, value):
        self._heat()

    def on_clock_reset(self):
        self.kelvin = self.COLD
        self._heat()

    def strain(self, engine):
        rated = float(self.props["volts"])
        yield "Overvoltage", "Filament", (self.taken * self._ohms) ** .5, 1.15 * rated, 1.3 * rated, "V"

    def spec(self):
        return f"{float(self.props['volts']):g} V, {float(self.props['watts']):g} W"

    def state(self):
        light = self.light
        return {"light": round(light, 3) if light > .002 else 0.0, "watts": round(self.taken, 3)}


class _LightCurrent(Transistor):
    """Its second path lets through what the light on it frees, whatever the voltage. The first one only carries that number."""
    LIVE = "lux", "show_control"
    lux = PropDef("float", 50.0, "Light level", minimum=0.0, maximum=100.0, step=1.0)
    show_control = PropDef("bool", False, "Show control")
    AMPS_PER_LUX, DARK_AMPS = 2e-6, 3e-9
    HOLDER = 1e-9  # siemens
    LEAST_VOLTS, ON_OHMS = .1, 50.0

    @property
    def freed(self) -> float:
        """The current that its light frees. The slider goes from the dark over a room, 100 lux, to the sun."""
        level = float(self.props["lux"])
        return self.DARK_AMPS + (self.AMPS_PER_LUX * 10 ** (4 * level / 100) if level else 0.0)

    def light_path(self, plus, minus):
        return ((plus, minus, 1 / self.HOLDER, 0.0),
                (plus, minus, self.ON_OHMS, self.LEAST_VOLTS, (0, self.HOLDER, -self.freed / self.HOLDER)))

    def on_prop(self, name, value):
        if name == "lux" and self.hub is not None:
            self.hub.conductors_changed()

    def state(self):
        return {**super().state(), "lux": float(self.props["lux"])}


class PhototransistorPart(_LightCurrent):
    KIND, LABEL = "phototransistor", "Ambient light sensor (phototransistor)"
    SIZE = (45, 80)
    PINS = ("C", "Collector (short leg)"), ("E", "Emitter (long leg)")
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS = .02, .05, 15.0, .1

    def conductors(self):
        return self.light_path("C", "E")


class PhotodiodePart(_LightCurrent):
    """Light drives its current from K to A inside it. Without a supply it is a tiny solar cell of about 0.4 V."""
    KIND, LABEL = "photodiode", "Photodiode BPW34"
    SIZE = (60, 70)
    PINS = ("A", "Anode"), ("K", "Cathode (tab)")
    AMPS_PER_LUX, DARK_AMPS = 75e-9, 2e-9
    LEAST_VOLTS, ON_OHMS = -.4, 100.0
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS = .03, .08, 32.0, .215

    def conductors(self):
        return (*self.light_path("K", "A"), ("A", "K", 10.0, .6))


OPTICAL = PhototransistorPart, PhotodiodePart
CATALOG.update((part.KIND, part) for part in (LightBulbPart, *OPTICAL))
