"""Diodes: rectifier, signal, Schottky, Zener and TVS. They differ in the voltage they lose and in what they stand."""

from __future__ import annotations

from .base import CATALOG, Part, PropDef


class DiodePart(Part):
    """Passes current from A to K. Values are typical ones from the datasheet of the type in its name."""
    KIND = "diode"
    LABEL = "1N4007 diode"
    SIZE = (60, 20)
    DROP = .7  # volts lost as it starts to conduct
    OHMS = .2  # and what each further ampere adds
    RATED_AMPS = 1.0
    REVERSE_VOLTS = 1000.0  # what it blocks before it breaks down

    def terminals(self):
        return {"A": {"kind": "digital", "label": "A (anode)"},
                "K": {"kind": "digital", "label": "K (cathode, the end with the band)"}}

    def conductors(self):
        return (("A", "K", self.OHMS, self.DROP),)

    def flow(self) -> tuple[float, float]:
        """The current now, forward and backward, in amperes."""
        amps = {"A": 0.0, "K": 0.0}
        for branch in self.hub.part_branches.get(self.id, ()) if self.live and not self.broken else ():
            amps[branch.pins[0]] += branch.mean(lambda volts, amps: amps)
        return amps["A"], amps["K"]

    def state(self):
        forward, backward = self.flow()
        return {"forward": forward, "backward": backward}


class SignalDiodePart(DiodePart):
    KIND = "diode-signal"
    LABEL = "1N4148 diode"
    DROP, OHMS, RATED_AMPS, REVERSE_VOLTS = .65, 1.0, .2, 100.0


class SchottkyDiodePart(DiodePart):
    KIND = "diode-schottky"
    LABEL = "1N5819 Schottky"
    DROP, OHMS, RATED_AMPS, REVERSE_VOLTS = .25, .2, 1.0, 40.0


class _ClampPart(DiodePart):
    """Also conducts backward, once the voltage across it reaches the one it holds."""
    REVERSE_VOLTS = None  # breaking down is its job, so only its power limits it
    RATED_WATTS = 1.0
    BACKWARD_OHMS = 5.0

    @property
    def hold_volts(self) -> float:
        return float(self.props["voltage"])

    def conductors(self):
        return *super().conductors(), ("K", "A", self.BACKWARD_OHMS, self.hold_volts)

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
    BACKWARD_OHMS = .5

    def terminals(self):
        return {"A": {"kind": "digital", "label": "1"}, "K": {"kind": "digital", "label": "2"}}

    def conductors(self):
        return tuple((*pins, self.BACKWARD_OHMS, self.hold_volts) for pins in (("A", "K"), ("K", "A")))


DIODES = (DiodePart, SignalDiodePart, SchottkyDiodePart, ZenerDiodePart, TvsDiodePart)
CATALOG.update((cls.KIND, cls) for cls in DIODES)
