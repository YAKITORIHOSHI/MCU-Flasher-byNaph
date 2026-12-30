"""Batteries. Each is a voltage behind its own resistance, so a load pulls it down and a short circuit makes it hot.

Its minus is a ground, unless it sits on the plus of another supply. Batteries in a row add up like that.
"""

from __future__ import annotations

from .base import CATALOG, Part, PropDef


class BatteryPart(Part):
    GIVES = STACKS = True
    grounded = True  # set by the hub
    is_on = True
    VOLTS, OHMS = 9.0, 1.7
    WARN_AMPS, MOST_AMPS = 1.0, 2.5
    MOST_CHARGE = .15  # amperes backward, which it cannot store

    def terminals(self):
        return {"V+": {"kind": "power", "label": "Plus"}, "GND": {"kind": "power", "label": "Minus", "ground": True}}

    def conductors(self):
        return (("GND", "V+", self.OHMS, -self.VOLTS),)

    def pin_drive(self, pin):
        return (0 if pin == "GND" and self.grounded else None), None

    @property
    def setpoint(self) -> float:
        return self.VOLTS

    @property
    def shorted(self) -> bool:
        """Whether a wire joins its two ends."""
        return self.live and self.is_on and not self.broken and self.hub.term_net[self.id, "V+"] == self.hub.term_net[self.id, "GND"]

    def spec(self):
        return f"{self.VOLTS:g} V"

    @property
    def amps(self) -> float:
        """What it delivers, or below zero what others push into it."""
        if self.live and self.shorted:
            return self.VOLTS / self.OHMS
        return sum(branch.means[1] for branch in self.hub.part_branches.get(self.id, ())) if self.live else 0.0

    def state(self):
        amps = self.amps
        return {"volts": 0.0 if self.broken or not self.is_on else self.VOLTS - amps * self.OHMS, "amps": amps}


class NineVoltPart(BatteryPart):
    KIND, LABEL = "battery-9v", "9 V battery"
    SIZE = (100, 180)


class PenlightPart(BatteryPart):
    """One to four cells in a case with a switch. In series their volts add up, and in parallel their amperes."""
    KIND, LABEL = "battery-aa", "1.5 V AA battery"
    CELL, WIDE, HIGH = "AA", 90, 355  # its size, how much each one adds to the case, and how high that is
    CELL_OHMS, CELL_WARN, CELL_MOST, CELL_CHARGE = .15, 3.0, 7.0, .15
    LIVE = "enabled",
    cells = PropDef("choice", 1, "Batteries", choices=[1, 2, 3, 4])
    joined = PropDef("choice", "series", "Connected in", choices=["series", "parallel"])
    enabled = PropDef("bool", True, "Switched on")

    @property
    def count(self) -> int:
        return int(min(4, max(1, self.props["cells"])))

    @property
    def parallel(self) -> bool:
        return self.count > 1 and self.props["joined"] == "parallel"

    @property
    def SIZE(self):
        return 10 + self.WIDE * self.count, self.HIGH

    @property
    def VOLTS(self) -> float:
        return 1.5 if self.parallel else 1.5 * self.count

    @property
    def OHMS(self) -> float:
        return self.CELL_OHMS / self.count if self.parallel else self.CELL_OHMS * self.count

    @property
    def _rows(self) -> int:
        """How many cells share the current."""
        return self.count if self.parallel else 1

    @property
    def WARN_AMPS(self) -> float:
        return self.CELL_WARN * self._rows

    @property
    def MOST_AMPS(self) -> float:
        return self.CELL_MOST * self._rows

    @property
    def MOST_CHARGE(self) -> float:
        return self.CELL_CHARGE * self._rows

    @property
    def is_on(self) -> bool:
        return bool(self.props["enabled"])

    def conductors(self):
        return super().conductors() if self.is_on else ()

    def on_prop(self, name, value):
        if self.hub is not None:
            self.hub.conductors_changed()

    def spec(self):
        return f"{self.count} × 1.5 V {self.CELL}{' in parallel' if self.parallel else ''}, {self.VOLTS:g} V"


class TripleAPart(PenlightPart):
    """The same case for the smaller cells, which hold less and give less."""
    KIND, LABEL = "battery-aaa", "1.5 V AAA battery"
    CELL, WIDE, HIGH = "AAA", 70, 325
    CELL_OHMS, CELL_WARN, CELL_MOST, CELL_CHARGE = .25, 1.5, 4.5, .06


class CoinCellPart(BatteryPart):
    KIND, LABEL = "battery-cr2032", "3 V coin cell CR2032"
    SIZE = (120, 130)
    VOLTS, OHMS, WARN_AMPS, MOST_AMPS, MOST_CHARGE = 3.0, 15.0, .05, .12, .01


class UsbCablePart(BatteryPart):
    """The end of a USB-A cable with its four wires bare. Its plug is in a computer, so it gives 5 V."""
    KIND, LABEL = "usb-cable", "USB cable with bare wires"
    SIZE = (330, 85)
    VOLTS, OHMS, WARN_AMPS, MOST_AMPS = 5.0, .25, .5, 3.0

    def terminals(self):
        found = super().terminals()
        return {"V+": {**found["V+"], "label": "VCC (red, 5 V)"}, "D-": {"kind": "digital", "label": "D− (white)"},
                "D+": {"kind": "digital", "label": "D+ (green)"}, "GND": {**found["GND"], "label": "GND (black)"}}

    def spec(self):
        return "5 V, 0.5 A"


BATTERIES = NineVoltPart, PenlightPart, TripleAPart, CoinCellPart
CATALOG.update((part.KIND, part) for part in (*BATTERIES, UsbCablePart))
