"""The red 2.8" board: a glass of 240x320 dots with an ILI9341, an XPT2046 that reads the touch layer, and an SD slot."""

from __future__ import annotations

from ..spi import SpiDevice
from .base import CATALOG
from .displays import TFT_ARGUMENTS, TftPart
from .storage import CardSlot


class TouchChip(SpiDevice):
    """XPT2046. Each control byte asks for one voltage of the touch layer, and its 12 bits follow in the next two bytes."""
    LOW, HIGH = 240, 3860  # what a finger at the two edges of a real board gives
    PRESSURE = 1100, 2700  # Z1 and Z2 under a finger
    REST = {1: 4095, 3: 0, 4: 4095, 5: 0, 0: 1900, 7: 2300, 2: 0, 6: 0}  # by channel, while nothing touches

    def __init__(self, part, pins):
        super().__init__(part, pins)
        self._left = b""

    def _sample(self, channel) -> int:
        spot = self.part.touched
        if spot is None or channel not in (1, 3, 4, 5):
            return self.REST[channel]
        if channel in (3, 4):
            return self.PRESSURE[channel - 3]
        across, down = spot[0] / self.part.COLUMNS, spot[1] / self.part.GLASS
        return round(self.LOW + (self.HIGH - self.LOW) * (down if channel == 1 else 1 - across))

    def peek(self):
        return self._left[0] if self._left else 0

    def take(self, value):
        self._left = self._left[1:]
        if value & 0x80:  # with bit 3 it gives 8 bits, which come first
            sample = self._sample(value >> 4 & 7)
            self._left = (sample >> 4 << 7 if value & 8 else sample << 3).to_bytes(2, "big")

    def picked(self, selected):
        self._left = b""


class TouchTftPart(CardSlot, TftPart):
    KIND = "tft-touch"
    LABEL = "Touch TFT 2.8 in with SD slot"
    SIZE = (295, 505)
    LIVE = "touch",
    LOAD_AMPS, LIGHT_AMPS = .010, .080
    SUPPLY_MIN, SUPPLY_WARNS = 2.6, 5.5  # it has its own regulator
    BUS_PINS = {"SCK": "SCK", "MOSI": "MOSI", "MISO": "MISO", "CS": "CS", "RES": "RESET", "DC": "DC"}
    TOUCH_PINS = {"SCK": "T_CLK", "MOSI": "T_DIN", "MISO": "T_DO", "CS": "T_CS"}
    CARD_PINS = {"SCK": "SD_SCK", "MOSI": "SD_MOSI", "MISO": "SD_MISO", "CS": "SD_CS"}
    LABELS = {"MOSI": "SDI (MOSI)", "MISO": "SDO (MISO)", "LED": "LED (backlight)"}
    READINGS = "MISO", "T_DO", "T_IRQ", "SD_MISO"
    GLASS = 320
    LIGHT_PIN, LIGHT_RESTS = "LED", 0.0  # dark until LED goes to 3.3 V
    ARGUMENTS = {**{name: count for name, count in TFT_ARGUMENTS.items() if name != 0xC6}, 0xB1: 2, 0xD9: 1}
    RED_FIRST = 0x08

    def __init__(self, pid, props=None):
        self.touched = None  # where a finger is, in dots from the upper left corner of the glass
        self.touch, self.slot = None, None
        super().__init__(pid, props)
        self.touch = TouchChip(self, self.TOUCH_PINS)
        self.slot = self.new_card(self.CARD_PINS)
        self.spi_devices = self, self.touch, self.slot

    def terminals(self):
        names = "GND", "CS", "RESET", "DC", "MOSI", "SCK", "LED", "MISO", "T_CLK", "T_CS", "T_DIN", "T_DO", "T_IRQ", "SD_CS", "SD_MOSI", "SD_MISO", "SD_SCK"
        return {"VCC": {"kind": "power", "label": "VCC (3.3 or 5 V)"}, "GND": {"kind": "power", "label": "GND"},
                **{name: {"kind": "digital", "label": self.LABELS.get(name, name)} for name in names[1:]}}

    # ── the finger ───────────────────────────────────────────────────────────
    def set_touch(self, spot) -> None:
        """A finger on the glass, or None as it leaves."""
        self.touched = tuple(spot) if spot is not None and self.live else None
        self._call()

    def _call(self) -> None:
        """T_IRQ is LOW while something touches the glass. A resistor on the board holds it HIGH otherwise."""
        if self.hub is not None:
            self.hub.set_part_drive(self.id, "T_IRQ", None if not self.powered else int(self.touched is None))

    # ─────────────────────────────────────────────────────────────────────────
    def on_net(self, pin_name, net, cycles):
        super().on_net(pin_name, net, cycles)
        if pin_name in ("VCC", "GND"):
            self.slot.follow_power()
            self._call()
        else:
            self.touch.on_net(pin_name, net)
            self.slot.on_net(pin_name, net)

    def on_rewire(self):
        self.slot.follow_power()
        self._call()

    def on_clock_reset(self):
        self.touched = None
        super().on_clock_reset()
        if self.slot is not None:
            self.touch.restart()
            self.slot.follow_power()
            self.slot.restart()

    def _restart(self):
        super()._restart()
        self._index = 0
        self._frame = 0, 0x1B

    def _apply(self):
        if self._command == 0xD9:  # which byte of a longer answer the next command gives, as Adafruit's library uses it
            self._index = self._args[0] & 15
        elif self._command == 0xB1:
            self._frame = self._args[0] & 3, self._args[1] & 31
        super()._apply()

    def reply(self, command):
        whole = {0x04: (0, 0, 0, 0), 0x09: (0, 0, 0x61, 0, 0), 0x0A: (0, 0x9C if self.display_on else 0x08), 0x0B: (0, self._access),
                 0x0C: (0, 0x55 if self._pixel_bytes == 2 else 0x66), 0x0D: (0, 0), 0x0E: (0, 0), 0x0F: (0, 0xC0),
                 0xD3: (0, 0, 0x93, 0x41), 0xDA: (0, 0), 0xDB: (0, 0), 0xDC: (0, 0)}.get(command)
        if whole is None:
            return b""
        index, self._index = self._index, 0
        # A single byte comes right away, and a longer answer after an empty one.
        return bytes(whole[index:] if index else whole[1:] if len(whole) == 2 else whole)

    @property
    def refresh_rate(self):
        """FRMCTR1 of the ILI9341: 615 kHz over the clocks of a line and the 326 lines with their pauses."""
        divide, clocks = self._frame
        return int(615_000 / (max(16, clocks) * 326 << divide))

    def spec(self):
        return f"240×320 ILI9341, {self.props['capacity']} GB card"

    def state(self):
        return {**super().state(), "touched": self.touched, "powered": self.powered, **self.card_state()}


CATALOG[TouchTftPart.KIND] = TouchTftPart
