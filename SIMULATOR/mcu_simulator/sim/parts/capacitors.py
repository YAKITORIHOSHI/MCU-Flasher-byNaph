"""Capacitors: the common types, which differ in size, in their own resistance and in what they stand."""

from __future__ import annotations

from functools import cached_property

from .base import CATALOG, Part, PropDef


class CapacitorPart(Part):
    """Holds a charge. `sim/transient.py` moves it. The values are typical ones for the type."""
    KIND = "capacitor-ceramic"
    LABEL = "Ceramic capacitor"
    SIZE = (35, 45)
    STORES = True
    KEEPS = 0  # its voltage goes on when everything else changes. An inductor's current does
    UNIT, SYMBOL = 1e-9, "nF"
    OHMS = .05  # the resistance inside, its ESR
    POLARIZED = False
    capacitance = PropDef("float", 100.0, "Capacitance (nF)", minimum=.001, maximum=100_000.0, step=.001)
    rating = PropDef("float", 50.0, "Voltage rating (V)", minimum=1.0, maximum=3000.0, step=1.0)

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.volts = self.amps = 0.0  # across it now, and into its first terminal

    @cached_property
    def farads(self) -> float:
        return max(1e-12, float(self.props["capacitance"]) * self.UNIT)

    @property
    def size(self) -> float:
        return self.farads

    def companion(self, seconds) -> tuple[float, float]:
        """What it is during a step: siemens, and the voltage behind them."""
        return 1 / (self.OHMS + seconds / self.farads), self.volts

    def take(self, amps, seconds) -> None:
        self.volts += amps * seconds / self.farads
        self.amps = amps

    @property
    def settled(self) -> bool:
        """Whether nothing charges it any more."""
        return abs(self.amps) < 1e-11

    def terminals(self):
        if self.POLARIZED:
            return {"+": {"kind": "digital", "label": "+ (longer lead)"}, "-": {"kind": "digital", "label": "− (marked side)"}}
        return {"1": {"kind": "digital", "label": "1"}, "2": {"kind": "digital", "label": "2"}}

    def conductors(self):
        return ((*self.terminals(), self.OHMS, 0.0),)

    def spec(self):
        value, symbol = float(self.props["capacitance"]), self.SYMBOL
        for limit, larger in ((1000, "µF"), (1000, "mF")) if symbol == "nF" else ():
            if value >= limit:
                value, symbol = value / 1000, larger
        if symbol == "nF" and value < 1:
            value, symbol = value * 1000, "pF"
        return f"{value:g} {symbol}, {float(self.props['rating']):g} V"

    def on_prop(self, name, value):
        self.__dict__.pop("farads", None)
        if name == "capacitance" and self.hub is not None:
            self.hub.conductors_changed()

    def on_clock_reset(self):
        self.volts = self.amps = 0.0
        if self.hub is not None:
            self.hub.charge_changed()

    def state(self):
        return {"volts": self.volts, "amps": self.amps}


class FilmCapacitorPart(CapacitorPart):
    KIND = "capacitor-film"
    LABEL = "Film capacitor"
    SIZE = (50, 45)
    OHMS = .02
    rating = PropDef("float", 100.0, "Voltage rating (V)", minimum=1.0, maximum=3000.0, step=1.0)


class ElectrolyticCapacitorPart(CapacitorPart):
    KIND = "capacitor-electrolytic"
    LABEL = "Electrolytic capacitor"
    SIZE = (35, 60)
    UNIT, SYMBOL, OHMS, POLARIZED = 1e-6, "µF", .2, True
    capacitance = PropDef("float", 100.0, "Capacitance (µF)", minimum=.1, maximum=100_000.0, step=.1)
    rating = PropDef("float", 25.0, "Voltage rating (V)", minimum=1.0, maximum=500.0, step=1.0)


class TantalumCapacitorPart(ElectrolyticCapacitorPart):
    KIND = "capacitor-tantalum"
    LABEL = "Tantalum capacitor"
    SIZE = (35, 45)
    OHMS = 1.0
    capacitance = PropDef("float", 10.0, "Capacitance (µF)", minimum=.1, maximum=2_200.0, step=.1)
    rating = PropDef("float", 16.0, "Voltage rating (V)", minimum=1.0, maximum=125.0, step=1.0)


class SuperCapacitorPart(ElectrolyticCapacitorPart):
    KIND = "capacitor-super"
    LABEL = "Supercapacitor"
    SIZE = (50, 45)
    UNIT, SYMBOL, OHMS = 1.0, "F", 30.0  # a 5.5 V coin type
    capacitance = PropDef("float", .47, "Capacitance (F)", minimum=.01, maximum=3000.0, step=.01)
    rating = PropDef("float", 5.5, "Voltage rating (V)", minimum=1.0, maximum=16.0, step=.1)


CAPACITORS = (CapacitorPart, FilmCapacitorPart, ElectrolyticCapacitorPart, TantalumCapacitorPart, SuperCapacitorPart)
CATALOG.update((cls.KIND, cls) for cls in CAPACITORS)
