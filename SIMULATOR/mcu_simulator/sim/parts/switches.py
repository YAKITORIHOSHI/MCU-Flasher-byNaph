"""Switches that a person sets on the part itself: the DIP switches and the tilt sensor."""

from __future__ import annotations

from .base import CATALOG, Part, PropDef


class _ContactPart(Part):
    RATED_AMPS = .1

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._engine = None

    def fixed_connections(self):
        return ()

    def on_attached(self, engine):
        self._engine = engine

    def on_prop(self, name, value):
        if self._engine is not None and name in self.LIVE:
            self._engine.contact_changed()

    def strain(self, engine):
        for first, _ in self.internal_connections():
            if (self.id, first) in self.hub.wired:
                yield "Overcurrent", f"Contact {first}", abs(engine.measure().edge((self.id, first)).mean()) * 1000, self.RATED_AMPS * 1000, 2 * self.RATED_AMPS * 1000, "mA"


def _lever(number):
    return PropDef("bool", False, f"Switch {number} on")


class DipSwitchPart(_ContactPart):
    """Four switches in one case, each with a pin on both sides."""
    KIND, LABEL = "dip-spst-4", "DIP switch SPST x4"
    LEVERS, POLES = 4, 1  # and how many contacts each lever moves
    COLOR = "#1d62c9"
    s1, s2, s3, s4 = map(_lever, range(1, 5))

    def __init_subclass__(cls, **options):
        super().__init_subclass__(**options)
        cls._arrange()

    @classmethod
    def _arrange(cls):
        cls.LIVE = tuple(f"s{number}" for number in range(1, cls.LEVERS + 1))
        cls.SIZE = 15 * (cls.LEVERS * cls.POLES + 1), 85

    @property
    def contacts(self) -> tuple:
        """Its pins in pairs, with the lever of each."""
        return tuple((f"A{number}", f"B{number}", f"s{(number - 1) // self.POLES + 1}")
                     for number in range(1, self.LEVERS * self.POLES + 1))

    def terminals(self):
        return {name: {"kind": "digital", "label": f"{name[1:]} ({side})"}
                for at, side in ((1, "lower side"), (0, "upper side")) for pair in self.contacts for name in (pair[at],)}

    def internal_connections(self):
        return tuple((first, second) for first, second, lever in self.contacts if self.props[lever])

    def state(self):
        return {"on": tuple(bool(self.props[name]) for name in self.LIVE)}


DipSwitchPart._arrange()


class DipSwitchSixPart(DipSwitchPart):
    KIND, LABEL = "dip-spst-6", "DIP switch SPST x6"
    LEVERS, COLOR = 6, "#cf2f2b"
    s5, s6 = map(_lever, (5, 6))


class DipSwitchDoublePart(DipSwitchPart):
    """One lever that moves two contacts."""
    KIND, LABEL = "dip-dpst", "DIP switch DPST"
    LEVERS, POLES, COLOR = 1, 2, "#cf2f2b"
    s2 = s3 = s4 = None


class TiltSensorPart(_ContactPart):
    """SW-520D: two balls in a can join its legs while it stands upright, and roll away when it leans."""
    KIND, LABEL = "tilt", "Tilt sensor SW-520D"
    SIZE = (45, 95)
    LIVE = "tilt", "show_control"
    READINGS = "1", "2"
    OPENS = 45.0
    RATED_AMPS = .02
    tilt = PropDef("float", 0.0, "Tilt (°)", minimum=0.0, maximum=90.0, step=1.0)
    show_control = PropDef("bool", False, "Show control")

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.closed = self._upright()

    def _upright(self) -> bool:
        return self.props["tilt"] < self.OPENS

    def terminals(self):
        return {"1": {"kind": "digital", "label": "1"}, "2": {"kind": "digital", "label": "2"}}

    def internal_connections(self):
        return (("1", "2"),) if self.closed else ()

    def on_prop(self, name, value):
        if self._upright() != self.closed:  # the circuit only changes when the balls roll
            self.closed = not self.closed
            super().on_prop("tilt", value)

    def state(self):
        return {"tilt": float(self.props["tilt"]), "closed": self.closed}


DIP_SWITCHES = DipSwitchDoublePart, DipSwitchPart, DipSwitchSixPart
CATALOG.update((part.KIND, part) for part in (*DIP_SWITCHES, TiltSensorPart))
