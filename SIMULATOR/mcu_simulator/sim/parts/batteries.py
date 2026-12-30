"""Batteries. Each is a voltage behind its own resistance, so a load pulls it down and a short circuit makes it hot.
What it delivers also empties it, see `DrainingBattery`.

Its minus is a ground, unless it sits on the plus of another supply. Batteries in a row add up like that.
"""

from __future__ import annotations

import math
from typing import NamedTuple

from .base import CATALOG, Part, PropDef
from .diodes import between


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
        return f"{getattr(self, 'NOMINAL', self.VOLTS):g} V"

    @property
    def amps(self) -> float:
        """What it delivers, or below zero what others push into it."""
        if self.live and self.shorted:
            return self.VOLTS / self.OHMS
        return sum(branch.means[1] for branch in self.hub.part_branches.get(self.id, ())) if self.live else 0.0

    def state(self):
        amps = self.amps
        return {"volts": 0.0 if self.broken or not self.is_on else self.VOLTS - amps * self.OHMS, "amps": amps}


# The share of its nominal volts that a battery still gives by itself, for each percent of its charge, as its datasheet's curve
# for a small load tells. At 0 % it is at the voltage where the datasheet stops to count.
ALKALINE = (0, (.53,)), (3, (.6,)), (10, (.71,)), (30, (.79,)), (50, (.84,)), (70, (.88,)), (90, (.95,)), (100, (1.0,))
ZINC_CARBON = (0, (.53,)), (5, (.58,)), (20, (.69,)), (50, (.8,)), (80, (.9,)), (100, (1.0,))
NICKEL = (0, (.75,)), (3, (.87,)), (10, (.96,)), (20, (1.0,)), (100, (1.0,))
LITHIUM = (0, (.53,)), (4, (.87,)), (10, (.97,)), (20, (1.0,)), (100, (1.0,))
COIN = (0, (.67,)), (10, (.87,)), (25, (.96,)), (100, (1.0,))  # lithium with manganese dioxide, 3 V for each cell
SILVER = (0, (.77,)), (5, (.9,)), (10, (.97,)), (20, (1.0,)), (100, (1.0,))
LI_ION = (0, (.81,)), (5, (.92,)), (20, (.97,)), (50, (1.0,)), (80, (1.07,)), (100, (1.135,))  # 3.0, 3.7 and 4.2 V for each cell
IRON_PHOSPHATE = (0, (.78,)), (5, (.94,)), (20, (1.0,)), (90, (1.03,)), (100, (1.05,))
PACES = {"never": 0, "in real time": 1, "an hour in a minute": 60, "an hour in a second": 3600}
LOW = 20  # percent, from where a battery counts as low


class Cell(NamedTuple):
    """One type of battery: its volts and their curve, ampere hours, ohms, and the amperes that make it hot, that damage it, and
    that it takes backward."""
    volts: float
    curve: tuple
    amp_hours: float
    ohms: float
    warn: float
    most: float
    backward: float
    recharges: bool = False


# The ampere hours are in the middle of what is sold. Ohms and amperes are from datasheets: Energizer E91, E92, L91, L92, NH15, 522,
# NH22, CR2032, A76 and 357, Eveready 1215, GP 20R8H and PowerStream LIR2032. Those of the 9 V zinc-carbon, lithium, NiCd, Li-ion and
# LiFePO4 types and of the CR2016, CR2025 and CR2450 are estimates.
AA_CELLS = {"zinc-carbon": Cell(1.5, ZINC_CARBON, .8, .5, 1.0, 2.5, .05), "alkaline": Cell(1.5, ALKALINE, 2.5, .15, 3.0, 7.0, .15),
            "NiMH": Cell(1.2, NICKEL, 2.3, .03, 5.0, 10.0, 2.3, True), "lithium": Cell(1.5, LITHIUM, 3.0, .2, 2.5, 4.0, .02)}
AAA_CELLS = {"zinc-carbon": Cell(1.5, ZINC_CARBON, .4, .8, .5, 1.5, .03), "alkaline": Cell(1.5, ALKALINE, 1.0, .25, 1.5, 4.5, .06),
             "NiMH": Cell(1.2, NICKEL, .85, .05, 2.5, 6.0, .85, True), "lithium": Cell(1.5, LITHIUM, 1.2, .25, 1.5, 2.5, .02)}
NINE_VOLT = {"zinc-carbon": Cell(9.0, ZINC_CARBON, .4, 8.0, .3, .8, .02), "alkaline": Cell(9.0, ALKALINE, .55, 1.7, 1.0, 2.5, .15),
             "lithium": Cell(9.0, COIN, 1.2, 4.0, .4, 1.2, .02), "NiMH": Cell(8.4, NICKEL, .24, 1.0, .6, 2.0, .24, True),
             "NiCd": Cell(8.4, NICKEL, .12, 1.0, .6, 2.0, .12, True), "Li-ion": Cell(7.4, LI_ION, .625, .4, 1.2, 3.0, .6, True),
             "LiFePO4": Cell(9.6, IRON_PHOSPHATE, .26, .5, .8, 2.5, .26, True)}
COIN_CELLS = {"CR2016": Cell(3.0, COIN, .09, 20.0, .04, .1, .01), "CR2025": Cell(3.0, COIN, .165, 17.0, .045, .11, .01),
              "CR2032": Cell(3.0, COIN, .225, 15.0, .05, .12, .01), "CR2450": Cell(3.0, COIN, .54, 10.0, .08, .2, .01),
              "LIR2032": Cell(3.7, LI_ION, .04, .6, .07, .3, .035, True), "LR44": Cell(1.5, ALKALINE, .12, 8.0, .05, .12, .005),
              "SR44": Cell(1.55, SILVER, .175, 6.0, .05, .12, .005)}


class DrainingBattery(BatteryPart):
    """A battery with so many ampere hours in it. What it delivers empties it, and then its volts fall and its resistance grows."""
    CALM = True
    LIVE = "charged", "drain"
    TYPES: dict[str, Cell]  # each one has a property `chemistry` that chooses among them
    charged = PropDef("int", 100, "Charge (%)", minimum=0, maximum=100)
    drain = PropDef("choice", "in real time", "Runs down", choices=list(PACES))

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._gone = 0.0  # what is gone of the last percent that it shows
        self._told = self.VOLTS, self.OHMS

    @property
    def type(self) -> str:
        return self.props["chemistry"] if self.props["chemistry"] in self.TYPES else type(self).chemistry.default

    @property
    def cell(self) -> Cell:
        return self.TYPES[self.type]

    @property
    def NOMINAL(self) -> float:
        return self.cell.volts

    @property
    def INSIDE(self) -> float:
        return self.cell.ohms

    @property
    def _rows(self) -> int:
        """How many cells share the current."""
        return 1

    @property
    def AMP_HOURS(self) -> float:
        return self.cell.amp_hours * self._rows

    @property
    def WARN_AMPS(self) -> float:
        return self.cell.warn * self._rows

    @property
    def MOST_AMPS(self) -> float:
        return self.cell.most * self._rows

    @property
    def MOST_CHARGE(self) -> float:
        return self.cell.backward * self._rows

    @property
    def fullness(self) -> float:
        return min(100.0, max(0.0, float(self.props["charged"]) - self._gone))

    @property
    def VOLTS(self) -> float:
        full = self.fullness
        return self.NOMINAL * (between(self.cell.curve, full)[0] if full else .02)

    @property
    def OHMS(self) -> float:
        return self.INSIDE * (1 + 3 * (1 - self.fullness / 100) ** 3)

    def tick(self, dt, cycles):
        amps = self.amps if self.is_on and not self.broken else 0.0
        hours = dt / 3600 * PACES.get(self.props["drain"], 1)
        if not hours or not (amps > 0 or amps < 0 and self.cell.recharges):
            return
        full = min(100.0, max(0.0, self.fullness - 100 * amps * hours / self.AMP_HOURS))
        self.props["charged"] = math.ceil(full)
        self._gone = self.props["charged"] - full
        self._tell()

    def _tell(self):
        volts, ohms = self._told
        if abs(self.VOLTS - volts) > .004 * self.NOMINAL or abs(self.OHMS - ohms) > .05 * ohms:
            self._told = self.VOLTS, self.OHMS
            if self.hub is not None:
                self.hub.resistance_changed(self.id)

    def on_prop(self, name, value):
        if name == "charged":
            self._gone = 0.0
        self._tell()
        if name not in DrainingBattery.LIVE and self.hub is not None:  # a switch is worked in a run too, but it opens the circuit
            self.hub.conductors_changed()


class NineVoltPart(DrainingBattery):
    KIND, LABEL = "battery-9v", "9 V battery"
    SIZE, TYPES = (100, 180), NINE_VOLT
    chemistry = PropDef("choice", "alkaline", "Type", choices=list(TYPES))

    def spec(self):
        return f"{self.NOMINAL:g} V {self.type}, {self.AMP_HOURS * 1000:g} mAh"


class PenlightPart(DrainingBattery):
    """One to four cells in a case with a switch. In series their volts add up, and in parallel their amperes."""
    KIND, LABEL = "battery-aa", "1.5 V AA battery"
    CELL, WIDE, HIGH = "AA", 90, 355  # its size, how much each one adds to the case, and how high that is
    TYPES = AA_CELLS
    LIVE = "enabled", *DrainingBattery.LIVE
    cells = PropDef("choice", 1, "Batteries", choices=[1, 2, 3, 4])
    chemistry = PropDef("choice", "alkaline", "Type", choices=list(TYPES))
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
    def _rows(self) -> int:
        return self.count if self.parallel else 1

    @property
    def NOMINAL(self) -> float:
        return self.cell.volts * self.count / self._rows

    @property
    def INSIDE(self) -> float:
        return self.cell.ohms / self.count if self.parallel else self.cell.ohms * self.count

    @property
    def is_on(self) -> bool:
        return bool(self.props["enabled"])

    def conductors(self):
        return super().conductors() if self.is_on else ()

    def spec(self):
        kind = "" if self.type == "alkaline" else self.type + " "
        return f"{self.count} × {self.cell.volts:g} V {kind}{self.CELL}{' in parallel' if self.parallel else ''}, {self.NOMINAL:g} V"


class TripleAPart(PenlightPart):
    """The same case for the smaller cells, which hold less and give less."""
    KIND, LABEL = "battery-aaa", "1.5 V AAA battery"
    CELL, WIDE, HIGH = "AAA", 70, 325
    TYPES = AAA_CELLS


class CoinCellPart(DrainingBattery):
    """A coin or button cell in its holder, which is as large as the cell needs."""
    KIND, LABEL = "battery-cr2032", "Coin cell"
    TYPES = COIN_CELLS
    chemistry = PropDef("choice", "CR2032", "Type", choices=list(TYPES))

    @property
    def SIZE(self):
        return {"CR2450": (140, 150), "LR44": (80, 90), "SR44": (80, 90)}.get(self.type, (120, 130))

    def spec(self):
        return f"{self.type}, {self.NOMINAL:g} V, {self.AMP_HOURS * 1000:g} mAh"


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
