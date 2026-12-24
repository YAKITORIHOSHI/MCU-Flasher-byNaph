"""Part models: the electrical side of every component on the canvas.

Parts are engine objects (no Qt). Each declares its terminals, reacts to net
updates (`on_net`), can drive nets, and receives time via `tick`. The GUI
draws them and forwards interactions.
"""

from __future__ import annotations

from .base import Part, CATALOG
from .basic import LedPart, RgbLedPart, ButtonPart, PotPart, ResistorPart, BuzzerPart, LdrPart
from .sensors import ContinuousServoPart, ServoPart, Dht22Part, Hcsr04Part
from .displays import Ssd1306Part, Hd44780Part
from .diodes import DIODES
from .integrated import DCSupply, LogicIC

__all__ = [
    "Part", "CATALOG",
    "LedPart", "RgbLedPart", "ButtonPart", "PotPart", "ResistorPart",
    "BuzzerPart", "LdrPart", "ServoPart", "ContinuousServoPart", "Dht22Part", "Hcsr04Part",
    "Ssd1306Part", "Hd44780Part", "DIODES",
]


def create_part(kind: str, pid: str, props: dict | None = None) -> Part | None:
    """Instantiate a part by catalog kind."""
    cls = CATALOG.get(kind)
    if cls is None:
        return None
    return cls(pid, props)
