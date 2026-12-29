"""A multimeter with a rotary switch. `sim/metering.py` works out what it shows."""

from __future__ import annotations

from .base import CATALOG, Part, PropDef


PREFIXES = ((1, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"))


def amount(value: float, unit: str) -> str:
    """Three digits and a prefix, such as 12.3 mA."""
    size = abs(value)
    if size < (1e-6 if unit == "V" else 5e-10):
        return f"0 {unit}"
    scale, prefix = next(((scale, prefix) for scale, prefix in PREFIXES if size >= scale * .9995), PREFIXES[-1])
    number = value / scale
    digits = 0 if abs(number) >= 99.95 else 1 if abs(number) >= 9.995 else 2
    return f"{number:.{digits}f} {prefix}{unit}"


class MultimeterPart(Part):
    """V measures beside a part, A and W measure in line with it, as with a real one."""
    KIND = "multimeter"
    LABEL = "Multimeter"
    SIZE = (110, 180)
    MODES = ("OFF", "V", "A", "W")
    INPUT_OHMS = 10e6
    MOST_VOLTS, MOST_AMPS = 1000.0, 10.0
    mode = PropDef("choice", "V", "Rotary switch", choices=list(MODES))

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._engine = None
        self.reading, self.over = None, False  # set by sim/metering.py

    def terminals(self):
        return {"A": {"kind": "digital", "label": "10A (in line, for A and W)"},
                "COM": {"kind": "digital", "label": "COM"},
                "V": {"kind": "digital", "label": "V (beside the part, for V and W)"}}

    @property
    def in_series(self) -> bool:
        return self.props["mode"] in ("A", "W")

    def internal_connections(self):
        return (("A", "COM"),) if self.in_series and not self.broken else ()

    def fixed_connections(self):
        return ()

    def conductors(self):
        return (("V", "COM", self.INPUT_OHMS, 0.0),) if self.props["mode"] in ("V", "W") else ()

    def on_attached(self, engine):
        self._engine = engine

    def on_prop(self, name, value):
        self.reading, self.over = None, False
        if self._engine is not None:
            self._engine.contact_changed()

    def display(self) -> tuple[str, str]:
        """The number and what stands beside it."""
        mode = self.props["mode"]
        if mode == "OFF":
            return "", ""
        if self.broken:
            return "FUSE", mode
        if self.over:
            return "OL", mode
        reading = self.reading
        value = 0.0 if reading is None else {"V": reading.volts, "A": reading.amps, "W": reading.watts}[mode]
        number, unit = amount(value, mode).split(" ")
        kind = "" if mode == "W" else " AC" if reading is not None and reading.ac else " DC"
        return "0.00" if number == "0" else number, unit + kind

    def state(self):
        return {"mode": self.props["mode"], "display": self.display()}


CATALOG[MultimeterPart.KIND] = MultimeterPart
