"""Batteries. Each is a voltage behind its own resistance, so a load pulls it down and a short circuit makes it hot.

Its minus is a ground, unless it sits on the plus of another supply. Batteries in a row add up like that.
"""

from __future__ import annotations

from .base import CATALOG, Part


class BatteryPart(Part):
    GIVES = STACKS = True
    grounded = True  # set by the hub
    VOLTS, OHMS = 9.0, 1.7
    WARN_AMPS, MOST_AMPS = 1.0, 2.5
    MOST_CHARGE = .15  # amperes backward, which it cannot store

    def terminals(self):
        return {"V+": {"kind": "power", "label": "Plus"}, "GND": {"kind": "power", "label": "Minus", "ground": True}}

    def conductors(self):
        return (("GND", "V+", self.OHMS, -self.VOLTS),)

    def pin_drive(self, pin):
        return (0 if pin == "GND" and self.grounded else None), None

    def spec(self):
        return f"{self.VOLTS:g} V"

    @property
    def amps(self) -> float:
        """What it delivers, or below zero what others push into it."""
        return sum(branch.mean(lambda volts, amps: amps) for branch in self.hub.part_branches.get(self.id, ())) if self.live else 0.0

    def state(self):
        amps = self.amps
        return {"volts": 0.0 if self.broken else self.VOLTS - amps * self.OHMS, "amps": amps}


class NineVoltPart(BatteryPart):
    KIND, LABEL = "battery-9v", "9 V battery"
    SIZE = (100, 180)


class PenlightPart(BatteryPart):
    KIND, LABEL = "battery-aa", "1.5 V AA battery"
    SIZE = (90, 300)
    VOLTS, OHMS, WARN_AMPS, MOST_AMPS = 1.5, .15, 3.0, 7.0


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


BATTERIES = NineVoltPart, PenlightPart, CoinCellPart
CATALOG.update((part.KIND, part) for part in (*BATTERIES, UsbCablePart))
