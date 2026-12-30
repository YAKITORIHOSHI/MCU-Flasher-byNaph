"""Transistors, and the LM317 regulator, which is one with its own reference voltage.

Each has a path that opens as far as another path of it tells: the base current, the voltage at the gate, or the voltage
between OUT and ADJ. The number after a path's law is that other path. `sim/solver/core.py` works both out together with
everything around them.
"""

from __future__ import annotations

from ..solver import laws
from .analog import Warms
from .base import CATALOG, Part


IDLE_AMPS = 1e-9  # what a closed one lets through at most


class Transistor(Part):
    """Its first path controls the second one, which carries the load."""
    SIZE = (50, 65)
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS = .6, .8, 40.0, .625
    PINS = ()  # from left to right, as (terminal, label)
    LOAD = 1  # the path that carries the load

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.lets_through = 0.0  # siemens, for a supply that adds up its load

    def terminals(self):
        return {name: {"kind": "digital", "label": f"{number} · {label}"} for number, (name, label) in enumerate(self.PINS, 1)}

    def path(self):
        """The path that carries the load, or None while its control or its own ends are short-circuited."""
        return next((branch for branch in self.hub.part_branches.get(self.id, ()) if branch.index == self.LOAD), None) if self.hub else None

    @property
    def amps(self) -> float:
        """What it carries, or below zero what comes back through the diode inside it."""
        path = self.path() if self.live else None
        amps = 0.0 if path is None else sum(branch.means[1] * (1 if branch.a is path.a else -1) for branch in self.hub.part_branches[self.id]
                                            if {branch.a, branch.b} == {path.a, path.b})
        return amps if abs(amps) > IDLE_AMPS else 0.0

    @property
    def watts(self) -> float:
        return max(0.0, sum(branch.means[2] for branch in self.hub.part_branches.get(self.id, ()))) if self.live else 0.0

    def on_current(self, pins, flow, strength, nominal, cycles):
        if (path := self.path()) is None or pins != path.pins or not path.flows:
            return
        if len(path.flows) > 1 or len(path.flows[0]) > 1 and self.hub.winds(path.a, path.b):
            # Behind an AC supply it opens and closes with every wave, and a coil never lets the whole current of an instant build up.
            volts, amps, _ = path.means
            siemens = amps / volts if amps > 1e-9 and volts > 1e-9 else 0.0
        else:
            siemens = sum(share * amps / volts for share, volts, amps in path.flows[0] if amps > 1e-9 and volts > 1e-9)
        if abs(siemens - self.lets_through) > .02 * max(siemens, self.lets_through):
            self.lets_through, self.hub.turned = siemens, True

    def on_rewire(self):
        self.lets_through = 0.0

    def state(self):
        path = self.path() if self.live else None
        return {"amps": self.amps, "volts": path.means[0] if path else 0.0, "watts": self.watts}


class NpnPart(Transistor):
    KIND, LABEL = "npn", "2N2222 NPN transistor"
    PINS = ("E", "Emitter"), ("B", "Base"), ("C", "Collector")
    LAW = laws.bipolar(1e-14, 200)  # it multiplies the base current by 200
    BREAKS_AT = 65.0  # volts between C and E, typically, where the datasheet only promises MOST_VOLTS

    def conductors(self):
        return ("B", "E", 1.0, laws.BASE, 1), ("C", "E", 1.0, self.LAW, 0), ("C", "E", 5.0, self.BREAKS_AT)


class PnpPart(NpnPart):
    KIND, LABEL = "pnp", "2N2907 PNP transistor"
    LAW = laws.bipolar(1e-14, 250, early=120)

    def conductors(self):
        return ("E", "B", 1.0, laws.BASE, 1), ("E", "C", 1.0, self.LAW, 0), ("E", "C", 5.0, self.BREAKS_AT)


class DarlingtonPart(NpnPart):
    """TIP120: two transistors in one, so a pin's few milliamperes switch several amperes. It keeps more volts to itself."""
    KIND, LABEL = "tip120", "TIP120 Darlington transistor"
    SIZE = (60, 110)
    PINS = ("B", "Base"), ("C", "Collector"), ("E", "Emitter")
    INNER = {"inside": {}}  # where the first one drives the second
    LOAD = 3
    FIRST = laws.bipolar(2e-13, 60, crowds=.5, base=5.0, collector=.5, emitter=.1)
    SECOND = laws.bipolar(3e-12, 40, crowds=3.0, base=1.0, collector=.12, emitter=.04)
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS = 4.0, 5.0, 60.0, 2.0  # watts without a heat sink

    def conductors(self):
        return (("B", "inside", 1.0, laws.BASE, 1), ("C", "inside", 1.0, self.FIRST, 0),
                ("inside", "E", 1.0, laws.BASE, 3), ("C", "E", 1.0, self.SECOND, 2),
                ("B", "inside", 8000.0, 0.0), ("inside", "E", 120.0, 0.0), ("E", "C", 1.0, laws.junction(1e-11, 1.1, .05, 75)))


class NmosPart(Transistor):
    KIND, LABEL = "nmos", "IRLZ44N MOSFET N-channel"
    SIZE = (60, 110)
    PINS = ("G", "Gate"), ("D", "Drain"), ("S", "Source")
    GATE_OHMS = 100e6  # a gate without a wire counts as LOW. A real one keeps any charge, so give it a resistor
    LAW, DIODE = laws.mosfet(50, 2.02, slope=.0026, source=.012, drain=.001), laws.junction(1e-11, 1.1, .01, 60)
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS = 30.0, 47.0, 55.0, 2.0  # watts without a heat sink
    MOST_GATE_VOLTS = 16.0

    def conductors(self):
        return ("G", "S", self.GATE_OHMS, 0.0), ("D", "S", 1.0, self.LAW, 0), ("S", "D", 1.0, self.DIODE)


class PmosPart(NmosPart):
    KIND, LABEL = "pmos", "IRF9540N MOSFET P-channel"
    LAW, DIODE = laws.mosfet(8, 3.4, slope=.01, source=.05, drain=.03), laws.junction(1e-11, 1.1, .01, 110)
    WARN_AMPS, MOST_AMPS, MOST_VOLTS = 15.0, 23.0, 100.0
    MOST_GATE_VOLTS = 20.0

    def conductors(self):
        return ("S", "G", self.GATE_OHMS, 0.0), ("S", "D", 1.0, self.LAW, 0), ("D", "S", 1.0, self.DIODE)


class SmallNmosPart(NmosPart):
    KIND, LABEL = "nmos-small", "2N7000 small MOSFET N-channel"
    SIZE = (50, 65)
    PINS = ("S", "Source"), ("G", "Gate"), ("D", "Drain")
    LAW, DIODE = laws.mosfet(.25, 2.1, source=.3, drain=.2), laws.junction(1e-11, 1.1, .1, 66)
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS, MOST_GATE_VOLTS = .2, .35, 60.0, .4, 20.0


class SmallPmosPart(PmosPart):
    KIND, LABEL = "pmos-small", "BS250 small MOSFET P-channel"
    SIZE = (50, 65)
    PINS = ("D", "Drain"), ("G", "Gate"), ("S", "Source")
    LAW, DIODE = laws.mosfet(.056, 2.3, slope=.01, source=3, drain=3), laws.junction(1e-11, 1.1, .5, 50)
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS, MOST_GATE_VOLTS = .18, .3, 45.0, .7, 20.0


class Lm317Part(Warms, Transistor):
    """The adjustable regulator: it opens until OUT is 1.25 V above ADJ. So 240 Ω from OUT to ADJ and R from ADJ to
    ground give 1.25 V · (1 + R / 240 Ω)."""
    KIND, LABEL = "lm317", "LM317 adjustable regulator"
    SIZE = (60, 110)
    ART = "REGULATOR_LM317"
    PINS = ("ADJ", "ADJ"), ("OUT", "OUT"), ("IN", "IN")
    LAW = laws.regulator(1.25, 1.7, .3, 2.2)  # the volts that it holds and loses, its ohms, and the most amperes
    ADJ_AMPS = laws.light(50e-6)  # what leaves at ADJ whatever happens
    MOST_VOLTS, MOST_AMPS, KELVIN_PER_WATT = 40.0, 1.5, 62.0  # volts between IN and OUT

    def conductors(self):
        if self.resting:
            return ()
        return ("ADJ", "OUT", 1e8, 0.0), ("IN", "OUT", 1.0, self.LAW, 0), ("IN", "ADJ", 1.0, self.ADJ_AMPS)

    def _regulate(self):
        self.hub.conductors_changed()

    @property
    def is_on(self) -> bool:
        return self.amps > 1e-6

    def state(self):
        return {**super().state(), "volts": self.hub.volts((self.id, "OUT")) if self.live and self.is_on else 0.0,
                "celsius": self.celsius, "resting": self.resting}


TRANSISTORS = NpnPart, PnpPart, DarlingtonPart, SmallNmosPart, SmallPmosPart, NmosPart, PmosPart
CATALOG.update((part.KIND, part) for part in (*TRANSISTORS, Lm317Part))
