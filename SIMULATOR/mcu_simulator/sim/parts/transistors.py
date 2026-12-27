"""Transistors, and the LM317 regulator, which is one with its own reference voltage.

Each has a path that opens as far as another path of it tells: the base current, the voltage at the gate, or the voltage
between OUT and ADJ. `sim/circuit.py::solve` works that out together with everything around it.
"""

from __future__ import annotations

from .analog import Warms
from .base import CATALOG, Part


class Transistor(Part):
    """Its first path controls the second one, which carries the load."""
    SIZE = (50, 65)
    GAIN, STARTS = 0.0, 0.0  # amperes for each volt beyond the voltage at which it starts to open
    ON_OHMS = 1.0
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
        path = self.path() if self.live else None
        return path.means[1] if path else 0.0

    @property
    def watts(self) -> float:
        return sum(branch.means[2] for branch in self.hub.part_branches.get(self.id, ())) if self.live else 0.0

    def on_current(self, pins, flow, strength, nominal, cycles):
        if pins != self.conductors()[self.LOAD][:2]:
            return
        if (path := self.path()) is not None and len(path.flows) > 1:  # behind an AC supply it opens and closes with every wave
            volts, amps, _ = path.means
            siemens = amps / volts if amps > 1e-9 and volts > 1e-9 else 0.0
        else:
            siemens = sum(share * amps / volts for share, volts, amps in flow if amps > 1e-9 and volts > 1e-9)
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
    BASE_OHMS, STARTS = 10.0, .65
    GAIN = 200 / BASE_OHMS  # it multiplies the base current by 200

    def conductors(self):
        return ("B", "E", self.BASE_OHMS, self.STARTS), ("C", "E", self.ON_OHMS, 0.0, (0, self.GAIN, self.STARTS))


class PnpPart(NpnPart):
    KIND, LABEL = "pnp", "2N2907 PNP transistor"

    def conductors(self):
        return ("E", "B", self.BASE_OHMS, self.STARTS), ("E", "C", self.ON_OHMS, 0.0, (0, self.GAIN, self.STARTS))


class DarlingtonPart(NpnPart):
    """TIP120: two transistors in one, so a pin's few milliamperes switch several amperes. It keeps more volts to itself."""
    KIND, LABEL = "tip120", "TIP120 Darlington transistor"
    SIZE = (60, 110)
    PINS = ("B", "Base"), ("C", "Collector"), ("E", "Emitter")
    STARTS, ON_OHMS, LOSS = 1.25, .25, .7
    GAIN = 1000 / NpnPart.BASE_OHMS
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS = 4.0, 5.0, 60.0, 2.0  # watts without a heat sink

    def conductors(self):
        return (("B", "E", self.BASE_OHMS, self.STARTS), ("C", "E", self.ON_OHMS, self.LOSS, (0, self.GAIN, self.STARTS)),
                ("E", "C", .1, .8))


class NmosPart(Transistor):
    KIND, LABEL = "nmos", "IRLZ44N MOSFET N-channel"
    SIZE = (60, 110)
    PINS = ("G", "Gate"), ("D", "Drain"), ("S", "Source")
    GATE_OHMS = 100e6  # a gate without a wire counts as LOW. A real one keeps any charge, so give it a resistor
    GAIN, STARTS, ON_OHMS = 10.0, 1.6, .025
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS = 30.0, 47.0, 55.0, 2.0  # watts without a heat sink
    MOST_GATE_VOLTS = 16.0

    def conductors(self):
        return ("G", "S", self.GATE_OHMS, 0.0), ("D", "S", self.ON_OHMS, 0.0, (0, self.GAIN, self.STARTS)), ("S", "D", .02, .7)


class PmosPart(NmosPart):
    KIND, LABEL = "pmos", "IRF9540N MOSFET P-channel"
    GAIN, STARTS, ON_OHMS = 5.0, 3.0, .117
    WARN_AMPS, MOST_AMPS, MOST_VOLTS = 15.0, 23.0, 100.0
    MOST_GATE_VOLTS = 20.0

    def conductors(self):
        return ("S", "G", self.GATE_OHMS, 0.0), ("S", "D", self.ON_OHMS, 0.0, (0, self.GAIN, self.STARTS)), ("D", "S", .02, .7)


class SmallNmosPart(NmosPart):
    KIND, LABEL = "nmos-small", "2N7000 small MOSFET N-channel"
    SIZE = (50, 65)
    PINS = ("S", "Source"), ("G", "Gate"), ("D", "Drain")
    GAIN, STARTS, ON_OHMS = .32, 2.1, 1.8
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS, MOST_GATE_VOLTS = .2, .35, 60.0, .4, 20.0


class SmallPmosPart(PmosPart):
    KIND, LABEL = "pmos-small", "BS250 small MOSFET P-channel"
    SIZE = (50, 65)
    PINS = ("D", "Drain"), ("G", "Gate"), ("S", "Source")
    GAIN, STARTS, ON_OHMS = .15, 2.2, 9.0
    WARN_AMPS, MOST_AMPS, MOST_VOLTS, MOST_WATTS, MOST_GATE_VOLTS = .18, .3, 45.0, .7, 20.0


class Lm317Part(Warms, Transistor):
    """The adjustable regulator: it opens until OUT is 1.25 V above ADJ. So 240 Ω from OUT to ADJ and R from ADJ to
    ground give 1.25 V · (1 + R / 240 Ω)."""
    KIND, LABEL = "lm317", "LM317 adjustable regulator"
    SIZE = (60, 110)
    ART = "REGULATOR_LM317"
    PINS = ("ADJ", "ADJ"), ("OUT", "OUT"), ("IN", "IN")
    REFERENCE, DROPOUT = 1.25, 1.7
    GAIN, ON_OHMS = 1000.0, .3
    MOST_VOLTS, MOST_AMPS, KELVIN_PER_WATT = 40.0, 1.5, 62.0  # volts between IN and OUT

    def conductors(self):
        if self.resting:
            return ()
        return ("ADJ", "OUT", 1e6, 0.0), ("IN", "OUT", self.ON_OHMS, self.DROPOUT, (0, self.GAIN, -self.REFERENCE))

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
