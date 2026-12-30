"""The transformer: windings around one core. An alternating voltage comes out of the secondary in the ratio of the turns."""

from __future__ import annotations

from math import pi, sqrt

from ..solver import laws
from .base import CATALOG, Part, PropDef

# How each core is drawn and made: how much of the rated current magnetizes it, at which frequency, and the share of its watts that it loses.
CORES = {"Air": (1.0, 100e3, .005), "Iron": (.4, 50.0, .12), "Laminated iron": (.2, 50.0, .03), "Ferrite": (.1, 50e3, .01)}
WINDS = .05  # the share of its rated voltage that each winding loses at full load
# What each type brings along: volts at the primary and the secondary.
TYPES = {"Step-down": (230.0, 23.0), "Step-up": (12.0, 230.0), "Isolation 1:1": (230.0, 230.0), "Center tap": (230.0, 24.0),
         "Autotransformer": (230.0, 115.0)}
INSULATES = 1e9  # ohms between the windings


class TransformerPart(Part):
    """Its usual equivalent circuit: the wire of the primary, behind it the inductance and the losses of the core, and secondary
    windings that follow the voltage there and pass their current on to it."""
    KIND, LABEL = "transformer", "Transformer"
    SIZE = (175, 150)
    HUNGRY = SHOWS_WAVE = TOGETHER = True
    INNER = {"core": {"kind": "digital"}}
    LEADS = "type",
    type = PropDef("choice", "Step-down", "Type", choices=list(TYPES))
    core = PropDef("choice", "Laminated iron", "Core", choices=list(CORES))
    dots = PropDef("choice", "In phase", "Secondary", choices=["In phase", "Inverted"])
    primary = PropDef("float", 230.0, "Primary voltage (V)", minimum=.1, maximum=1000.0, step=1.0)
    secondary = PropDef("float", 23.0, "Secondary voltage (V)", minimum=.1, maximum=1000.0, step=1.0)
    power = PropDef("float", 24.0, "Power (VA)", minimum=.1, maximum=1000.0, step=1.0)
    inductance = PropDef("float", 0.0, "Primary inductance (mH)", minimum=0, maximum=1e6, step=1.0, lowest="Usual for its core")

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._engine = None
        self.amps = 0.0  # what magnetizes the core

    def on_attached(self, engine):
        self._engine = engine

    def on_clock_reset(self):
        self.amps = 0.0
        if self.hub is not None:
            self.hub.charge_changed()

    def follow(self, name, values):
        return dict(zip(("primary", "secondary"), TYPES[values["type"]]))

    def on_prop(self, name, value):
        if name in ("primary", "secondary") and self.props["type"] in ("Step-down", "Step-up", "Isolation 1:1"):
            ratio = self.ratio
            self.props["type"] = "Isolation 1:1" if ratio == 1 else "Step-down" if ratio > 1 else "Step-up"
        if self.shares:
            self.props["dots"] = "In phase"
        if name == "type" and self._engine is not None:
            self._engine.terminals_changed(self)
        elif self.hub is not None:
            self.hub.conductors_changed()

    @property
    def ratio(self) -> float:
        """Turns of the primary for each one of the secondary."""
        return float(self.props["primary"]) / float(self.props["secondary"])

    @property
    def tapped(self) -> bool:
        return self.props["type"] == "Center tap"

    @property
    def shares(self) -> bool:
        """Whether it has a single winding, so that nothing keeps its two sides apart."""
        return self.props["type"] == "Autotransformer"

    @property
    def inverted(self) -> bool:
        """Whether the dot of its secondary is at the other end. A single winding has only one direction."""
        return self.props["dots"] == "Inverted" and not self.shares

    @property
    def henries(self) -> float:
        own, hertz, _ = CORES[self.props["core"]]
        return float(self.props["inductance"]) / 1000 or float(self.props["primary"]) ** 2 / (2 * pi * hertz * own * float(self.props["power"]))

    def terminals(self):
        first, second = {"P1": {"kind": "digital", "label": "1 (primary)"}}, {"S1": {"kind": "digital", "label": "3 (secondary)"}}
        if self.shares:
            return {**first, "P2": {"kind": "digital", "label": "2 (common)"}, "S1": {"kind": "digital", "label": "3 (output)"}}
        return {**first, "P2": {"kind": "digital", "label": "2 (primary)"}, **second,
                **({"CT": {"kind": "digital", "label": "CT (center tap)"}} if self.tapped else {}),
                "S2": {"kind": "digital", "label": "4 (secondary)"}}

    def ohms(self, side) -> float:
        """The wire of the primary or the secondary winding: longer for more volts, thicker for more watts."""
        return WINDS * float(self.props[side]) ** 2 / float(self.props["power"])

    @property
    def halves(self) -> tuple:
        """The ends of each secondary winding."""
        return (("S1", "CT"), ("CT", "S2")) if self.tapped else (("S1", "P2" if self.shares else "S2"),)

    def conductors(self):
        wire, volts, watts = self.ohms("primary"), float(self.props["primary"]), float(self.props["power"])
        found = [("P1", "core", wire, 0.0), ("core", "P2", wire / 1000, laws.coil(self.henries, wire / 1000)),
                 ("core", "P2", volts ** 2 / (CORES[self.props["core"]][2] * watts), 0.0)]
        turns = (-1 if self.inverted else 1) / self.ratio / len(self.halves)
        ohms = self.ohms("secondary") / len(self.halves)
        for top, bottom in self.halves:
            # A winding gives turns · volts of the core through its ohms, and the core gives what it takes. Six plain paths between
            # the four ends say exactly that. Some have less than no resistance, yet together they never give more than they get.
            found += [(top, bottom, ohms, 0.0), ("core", "P2", ohms / turns ** 2, 0.0), ("core", top, ohms / turns, 0.0),
                      ("core", bottom, -ohms / turns, 0.0), ("P2", top, -ohms / turns, 0.0), ("P2", bottom, ohms / turns, 0.0)]
        if not self.shares:
            found.append(("P2", self.halves[-1][1], INSULATES, 0.0))
        return tuple(found)

    def charge(self, index):
        return self.amps, 0.0

    def keep(self, index, one, two, volts, amps):
        self.amps = one

    def waves(self) -> dict:
        """{"primary" or the first pin of a secondary winding: [(share of the time, volts, amps, ohms of its wire), ...]}. A secondary
        counts what it gives, and the primary what it takes."""
        paths = {branch.index: branch.flows for branch in self.hub.part_branches.get(self.id, ())} if self.live and not self.broken else {}
        if not (first := paths.get(0)):
            return {}
        flat = lambda flows: [piece for flow in flows for piece in flow]
        still = [(share / len(first), 0.0, 0.0) for share, _, _ in flat(first)]
        core = flat(paths.get(1, ())) or still
        wire = self.ohms("primary")
        found = {"primary": [(share, volts + inner, amps, wire) for (share, *_), (_, volts, amps), (_, inner, _) in zip(still, flat(first), core)]}
        turns = (-1 if self.inverted else 1) / self.ratio / len(self.halves)
        ohms = self.ohms("secondary") / len(self.halves)
        for number, (top, _) in enumerate(self.halves):
            across = flat(paths.get(3 + 6 * number, ())) or still  # both ends on one wire leave no path between them
            found[top] = [(share, volts, (turns * inner - volts) / ohms, ohms) for (share, *_), (_, volts, _), (_, inner, _) in zip(still, across, core)]
        return found

    def readings(self) -> dict:
        """The same as {winding: (effective volts, effective amps)}."""
        return {name: tuple(sqrt(sum(piece[0] * piece[at] ** 2 for piece in pieces)) for at in (1, 2)) for name, pieces in self.waves().items()}

    @property
    def gets_dc(self) -> bool:
        pieces = self.waves().get("primary", ())
        volts, _ = self.readings().get("primary", (0.0, 0.0))
        return volts > .1 and abs(sum(share * across for share, across, *_ in pieces)) > .9 * volts

    @property
    def watts(self) -> float:
        """The heat in its wires and its core."""
        waves = self.waves()
        if not waves:
            return 0.0
        copper = sum(share * amps ** 2 * ohms for pieces in waves.values() for share, _, amps, ohms in pieces)
        iron = next((branch.means[2] for branch in self.hub.part_branches[self.id] if branch.index == 2), 0.0)
        return copper + iron

    def spec(self):
        first, second, power = (float(self.props[name]) for name in ("primary", "secondary", "power"))
        half = f"{second / 2:g}-0-{second / 2:g}" if self.tapped else f"{second:g}"
        return f"{first:g} V to {half} V, {power:g} VA"

    def strain(self, engine):
        power, volts = float(self.props["power"]), float(self.props["primary"])
        yield "Overheating", "Transformer", self.watts, .25 * power, .5 * power, "W"
        yield "Overvoltage", "Primary", self.readings().get("primary", (0.0, 0.0))[0], 1.2 * volts, 1.5 * volts, "V"

    def state(self):
        return {"amps": self.amps}


CATALOG[TransformerPart.KIND] = TransformerPart
