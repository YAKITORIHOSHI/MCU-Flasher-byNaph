"""The inductor, which keeps its current going: it smooths what flows, and answers with a high voltage when that is cut."""

from __future__ import annotations

from math import sqrt

from .base import CATALOG, Part, PropDef

UNITS = {"pH": 1e-12, "nH": 1e-9, "uH": 1e-6, "mH": 1e-3, "H": 1.0, "kH": 1e3, "MH": 1e6, "GH": 1e9}


class InductorPart(Part):
    KIND, LABEL = "inductor", "Inductor"
    STORES = HUNGRY = True
    KEEPS = 1  # its current goes on when everything else changes
    SPARK_VOLTS, SPARK_OHMS = 400.0, 10.0  # where its current finds a way through the air
    SHORTEST = 1e-9  # seconds: an instant, for whoever asks what happens before the current moves
    inductance = PropDef("float", 100.0, "Inductance", minimum=.01, maximum=1000.0, step=1.0)
    unit = PropDef("choice", "uH", "Unit", choices=list(UNITS))
    rating = PropDef("float", 1.0, "Current rating (A)", minimum=.01, maximum=100.0, step=.1)

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.volts = self.amps = 0.0  # across it now, and into its first terminal

    @property
    def henries(self) -> float:
        return max(1e-12, float(self.props["inductance"]) * UNITS[self.props["unit"]])

    size = henries

    @property
    def OHMS(self) -> float:
        """Its wire: longer for more turns, thicker for more amperes. About what the data sheets of each size say."""
        return max(1e-3, 20 * sqrt(self.henries) / float(self.props["rating"]))

    @property
    def style(self) -> str:
        """How such an inductor is made: air coil, axial with color bands, drum, ring, or a coil on an iron core."""
        henries, amps = self.henries, float(self.props["rating"])
        if henries < 1e-6:
            return "air"
        if henries >= .1:
            return "iron"
        return "ring" if amps > 1.5 else "axial" if henries < 1e-3 else "drum"

    @property
    def SIZE(self):
        return {"air": (75, 40), "axial": (60, 20), "drum": (45, 65), "ring": (80, 80), "iron": (120, 105)}[self.style]

    def terminals(self):
        return {"1": {"kind": "digital", "label": "1"}, "2": {"kind": "digital", "label": "2"}}

    def conductors(self):
        return (("1", "2", self.OHMS, 0.0), ("1", "2", self.SPARK_OHMS, self.SPARK_VOLTS), ("2", "1", self.SPARK_OHMS, self.SPARK_VOLTS))

    # ── its first path in `sim/transient.py` ─────────────────────────────────
    def companion(self, seconds) -> tuple[float, float]:
        """What it is during a step: siemens, and the voltage behind them that keeps the current going."""
        push = self.henries / max(seconds, self.SHORTEST)
        return 1 / (self.OHMS + push), -push * self.amps

    def take(self, amps, seconds) -> None:
        self.volts = self.OHMS * amps + self.henries * (amps - self.amps) / max(seconds, self.SHORTEST)
        self.amps = amps

    @property
    def settled(self) -> bool:
        """Whether its current stays as it is, so that only its wire is left of it."""
        return abs(self.volts - self.OHMS * self.amps) < 2e-6 * max(1.0, abs(self.volts))

    # ─────────────────────────────────────────────────────────────────────────
    def spec(self):
        return f"{float(self.props['inductance']):g} {self.props['unit'].replace('u', 'µ')}, {float(self.props['rating']):g} A"

    def strain(self, engine):
        rating = float(self.props["rating"])
        for branch in self.hub.part_branches.get(self.id, ())[:1]:
            yield "Overcurrent", "Inductor", branch.mean(lambda volts, amps: abs(amps)), rating, 2 * rating, "A"

    def on_prop(self, name, value):
        if self.hub is not None:
            self.hub.conductors_changed()

    def on_clock_reset(self):
        self.volts = self.amps = 0.0
        if self.hub is not None:
            self.hub.charge_changed()

    def state(self):
        return {"volts": self.volts, "amps": self.amps, "style": self.style}


INDUCTORS = InductorPart,
CATALOG.update((part.KIND, part) for part in INDUCTORS)
