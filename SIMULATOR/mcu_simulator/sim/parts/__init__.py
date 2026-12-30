"""Part models: the electrical side of every component on the canvas.

Parts are engine objects (no Qt). Each declares its terminals, reacts to net
updates (`on_net`), can drive nets, and receives time via `tick`. The GUI
draws them and forwards interactions.
"""

from __future__ import annotations

from .base import Part, CATALOG
from .basic import LedPart, RgbLedPart, ButtonPart, PotPart, ResistorPart, ActiveBuzzerPart, BuzzerPart, LdrPart
from .sensors import ContinuousServoPart, ServoPart, Dht11Part, Dht22Part, Hcsr04Part
from .displays import Ssd1306Part, Hd44780Part, I2cLcdPart, TftPart
from .storage import SdModulePart
from .touch_display import TouchTftPart
from .diodes import DIODES
from .capacitors import CAPACITORS
from .inductors import INDUCTORS
from .transformers import TransformerPart
from .meter import MultimeterPart
from .integrated import DCSupply, LogicIC
from .analog import REGULATORS
from .transistors import TRANSISTORS
from .batteries import BATTERIES
from .instruments import INSTRUMENTS
from .motors import MOTORS, RELAYS
from .segments import SEGMENT_DISPLAYS
from .optical import OPTICAL
from .switches import DIP_SWITCHES
from .keypads import KEYPADS
from .probes import PROBES
from .coils import STEPPERS
from .neopixels import NEOPIXELS
from .infrared import INFRARED
from .wireless import WIRELESS
from .notes import DrawingPart, ImagePart, TextPart

__all__ = [
    "Part", "CATALOG",
    "LedPart", "RgbLedPart", "ButtonPart", "PotPart", "ResistorPart",
    "ActiveBuzzerPart", "BuzzerPart", "LdrPart", "ServoPart", "ContinuousServoPart", "Dht11Part", "Dht22Part", "Hcsr04Part",
    "Ssd1306Part", "Hd44780Part", "I2cLcdPart", "TftPart", "DIODES", "CAPACITORS", "MultimeterPart", "TransformerPart", "WIRELESS", "TextPart", "ImagePart", "DrawingPart",
]


def create_part(kind: str, pid: str, props: dict | None = None) -> Part | None:
    """Instantiate a part by catalog kind."""
    cls = CATALOG.get(kind)
    if cls is None:
        return None
    return cls(pid, props)
