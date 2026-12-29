"""Diodes: rectifier, signal, Schottky, Zener and TVS. They differ in the voltage they lose and in what they stand."""

from __future__ import annotations

from ..solver import laws
from .base import CATALOG, Part, PropDef


class DiodePart(Part):
    """Passes current from A to K, along the curve of the type in its name."""
    KIND = "diode"
    LABEL = "1N4007 diode"
    SIZE = (60, 20)
    LAW = laws.junction(7.03e-9, 1.808, .0342)
    RATED_AMPS = 1.0
    REVERSE_VOLTS = 1000.0  # what it blocks before it breaks down

    def terminals(self):
        return {"A": {"kind": "digital", "label": "A (anode)"},
                "K": {"kind": "digital", "label": "K (cathode, the end with the band)"}}

    def conductors(self):
        return (("A", "K", 1.0, self.LAW),)

    def flow(self) -> tuple[float, float]:
        """The current now, forward and backward, in amperes."""
        amps = {"A": 0.0, "K": 0.0}
        for branch in self.hub.part_branches.get(self.id, ()) if self.live and not self.broken else ():
            amps[branch.pins[0]] += branch.means[1]
        return amps["A"], amps["K"]

    def state(self):
        forward, backward = self.flow()
        return {"forward": forward, "backward": backward}


class SignalDiodePart(DiodePart):
    KIND = "diode-signal"
    LABEL = "1N4148 diode"
    LAW, RATED_AMPS, REVERSE_VOLTS = laws.junction(2.52e-9, 1.752, .568), .2, 100.0


class SchottkyDiodePart(DiodePart):
    KIND = "diode-schottky"
    LABEL = "1N5819 Schottky"
    LAW, RATED_AMPS, REVERSE_VOLTS = laws.junction(31.7e-6, 1.373, .051), 1.0, 40.0


# Zener volts: the ohms that each further ampere adds at a quarter of a watt, typically, and how softly the curve begins. Up to
# about 5 V it bends slowly, and above that it breaks down in an avalanche, which is sharp.
ZENERS = ((1.8, (12, .2)), (3.3, (6, .16)), (5.1, (4, .06)), (6.2, (1.5, .03)), (9.1, (3, .03)), (12, (5, .03)), (15, (8, .03)),
          (24, (15, .04)), (36, (30, .05)), (75, (90, .08)), (200, (900, .2)))


def between(table, at) -> tuple:
    """The values of a table at a place between two of its rows."""
    for (low, first), (high, second) in zip(table, table[1:]):
        if at <= high:
            share = max(0.0, (at - low) / (high - low))
            return tuple(a + (b - a) * share for a, b in zip(first, second))
    return table[-1][1]


class _ClampPart(DiodePart):
    """Also conducts backward, once the voltage across it reaches the one it holds."""
    LAW = laws.junction(2e-9, 1.8, 1.0)
    REVERSE_VOLTS = None  # breaking down is its job, so only its power limits it
    RATED_WATTS = 1.0

    @property
    def hold_volts(self) -> float:
        return float(self.props["voltage"])

    @property
    def backward(self):
        """Its curve once it breaks down. The voltage that it is sold by counts at a quarter of a watt, as for the 1N4728 to 1N4764."""
        volts = self.hold_volts
        amps, (ohms, width) = .25 / volts, between(ZENERS, volts)
        ohms = max(.2, ohms - width / amps)  # the curve itself bends as well
        return laws.diode(volts - amps * ohms, amps, width, ohms)

    def conductors(self):
        return *super().conductors(), ("K", "A", 1.0, self.backward)

    def spec(self):
        return f"{self.hold_volts:g} V"

    def on_prop(self, name, value):
        if name == "voltage" and self.hub is not None:
            self.hub.conductors_changed()


class ZenerDiodePart(_ClampPart):
    KIND = "diode-zener"
    LABEL = "Zener diode"
    voltage = PropDef("float", 5.1, "Zener voltage (V)", minimum=1.8, maximum=200.0, step=.1)


class TvsDiodePart(_ClampPart):
    KIND = "diode-tvs"
    LABEL = "TVS diode"
    voltage = PropDef("float", 6.8, "Clamping voltage (V)", minimum=5.0, maximum=400.0, step=.1)
    RATED_WATTS = 5.0

    def terminals(self):
        return {"A": {"kind": "digital", "label": "1"}, "K": {"kind": "digital", "label": "2"}}

    def conductors(self):
        law = laws.diode(self.hold_volts, .01, .03, .5)
        return ("A", "K", 1.0, law), ("K", "A", 1.0, law)


DIODES = (DiodePart, SignalDiodePart, SchottkyDiodePart, ZenerDiodePart, TvsDiodePart)
CATALOG.update((cls.KIND, cls) for cls in DIODES)
