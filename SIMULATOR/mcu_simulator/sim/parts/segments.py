"""Displays made of seven segments: a single digit, and four of them with a colon behind an HT16K33."""

from __future__ import annotations

from .base import CATALOG, PoweredPart, PropDef
from .basic import LED_TYPES, ColoredLight

COLORS = [color for color in LED_TYPES if color not in ("infrared", "uv-a")]  # nobody reads a digit that is not seen
SEGMENTS = "A", "B", "C", "D", "E", "F", "G", "DP"


class SevenSegmentPart(ColoredLight):
    """One digit, 0 to F, as eight LEDs on a shared pin. It shows whatever its pins light."""
    KIND = "seven-segment"
    LABEL = "7-segment hex display"
    SIZE = (80, 130)
    LIGHTS = SEGMENTS
    common = PropDef("choice", "cathode", "Common", choices=["cathode", "anode"])
    color = PropDef("choice", "red", "Color", choices=COLORS)
    protected = PropDef("bool", False, "Series resistors present")

    def terminals(self):
        return {**{pin: {"kind": "digital", "label": pin} for pin in SEGMENTS},
                "COM": {"kind": "digital", "label": "Common"}, "COM2": {"kind": "digital", "label": "Common"}}

    def internal_connections(self):
        return (("COM", "COM2"),)

    def conductors(self):
        anode = self.props["common"] == "anode"
        return tuple((("COM", pin) if anode else (pin, "COM")) + (1.0, self.law) for pin in SEGMENTS)

    def spec(self):
        return f"{self.props['color']}, common {self.props['common']}"

    def state(self):
        return {"segments": tuple(round(self.glow[pin].seen, 3) for pin in SEGMENTS)}


class ClockDisplayPart(PoweredPart):
    """Four digits and a colon on I2C, whose memory has 16 bits for each of its eight columns."""
    KIND = "seven-segment-clock"
    LABEL = "7-segment clock display"
    FAST_SIGNALS = True
    ESP_BUS = "I2C"
    SIZE = (305, 165)
    address = PropDef("choice", "0x70", "I2C address", choices=[f"0x{at:02X}" for at in range(0x70, 0x78)])
    color = PropDef("choice", "red", "Color", choices=COLORS)
    SEGMENT_AMPS = .008
    DIGITS = 0, 1, 3, 4  # the columns of the digits. The colon is bit 1 of column 2

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self._clear()

    def _clear(self):
        self.ram, self._at, self._first = bytearray(16), 0, True
        self.running = self.shown = False
        self.blink, self.level, self._time = 0, 16, 0.0

    def on_clock_reset(self):
        self._clear()

    def on_net(self, pin_name, net, cycles):
        if pin_name in ("VCC", "GND") and not self.powered:
            self._clear()

    @property
    def i2c_address(self) -> int:
        return int(self.props["address"], 16)

    def terminals(self):
        return {"SDA": {"kind": "i2c", "label": "SDA"}, "SCL": {"kind": "i2c", "label": "SCL"}, **super().terminals()}

    def i2c_start(self, read=False):
        self._first = True

    def i2c_write(self, byte):
        if not self.powered:
            return False
        if not self._first:
            self.ram[self._at] = byte
            self._at = (self._at + 1) % 16
        elif byte < 0x10:
            self._at = byte
        elif byte & 0xF0 == 0x20:
            self.running = bool(byte & 1)
        elif byte & 0xF0 == 0x80:
            self.shown, self.blink = bool(byte & 1), byte >> 1 & 3
        elif byte & 0xF0 == 0xE0:
            self.level = (byte & 15) + 1
        self._first = False
        self.takes_else()
        return True

    def i2c_read(self, ack=True):
        value, self._at = self.ram[self._at], (self._at + 1) % 16
        return value, True

    def i2c_stop(self):
        pass

    def tick(self, dt, cycles):
        self._time = (self._time + dt) % 60

    @property
    def lit(self) -> bool:
        """Whether the digits are on now. Blinking has 2, 1 or 0.5 turns in a second."""
        return self.powered and self.running and self.shown and (not self.blink or self._time * (0, 2, 1, .5)[self.blink] % 1 < .5)

    def load_amps(self, volts):
        if volts < self.SUPPLY_MIN:
            return 0.0
        count = sum(byte.bit_count() for byte in self.ram) if self.running and self.shown else 0
        return .001 + self.SEGMENT_AMPS / 4 * count * self.level / 16

    def state(self):
        if not self.lit:
            return {"digits": (0, 0, 0, 0), "colon": False, "light": 0.0, "color": self.props["color"], "powered": self.powered}
        return {"digits": tuple(self.ram[2 * column] for column in self.DIGITS), "colon": bool(self.ram[4] & 2),
                "light": .35 + .65 * self.level / 16, "color": self.props["color"], "powered": True}


SEGMENT_DISPLAYS = SevenSegmentPart, ClockDisplayPart
CATALOG.update((part.KIND, part) for part in SEGMENT_DISPLAYS)
