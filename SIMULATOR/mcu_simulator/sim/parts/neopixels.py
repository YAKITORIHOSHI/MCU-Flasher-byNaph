"""NeoPixels: WS2812B lights that take their colors from one wire, bit by bit, and hand the rest on to the next one."""

from __future__ import annotations

from ..transient import CLOCK_HZ
from .base import CATALOG, PoweredPart

LONG = round(.55e-6 * CLOCK_HZ)  # a longer pulse is a 1
LATCH = round(50e-6 * CLOCK_HZ)  # after that much silence the colors show, and the next bit is for the first light


class PulseReader:
    """Turns the edges on a data wire into bytes."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.rise = self.last = None
        self.bits, self.count = 1, 0
        self.data = bytearray()

    def edge(self, level, cycles) -> bytes | None:
        """An edge. Returns the colors of a finished picture when this one begins the next."""
        done = self.finished(cycles) if level else None
        if level:
            self.rise = cycles
        elif self.rise is not None:
            self.bits = self.bits << 1 | (cycles - self.rise >= LONG)
            if self.bits & 0x100:
                self.data.append(self.bits & 0xFF)
                self.bits = 1
            self.rise = None
        self.last = cycles
        return done

    def finished(self, cycles) -> bytes | None:
        if self.last is None or self.rise is not None or 0 <= cycles - self.last < LATCH:
            return None
        data = bytes(self.data)
        self.clear()
        return data or None


class NeoPixelPart(PoweredPart):
    """One light on its board. The strips and rings are the same with more of them."""
    KIND, LABEL = "neopixel", "NeoPixel"
    COUNT, SHAPE = 1, "board"
    SIZE = (75, 90)
    SUPPLY_MIN, SUPPLY_MAX = 3.3, 5.5
    IDLE_AMPS, COLOR_AMPS = .0007, .012  # for each light, and for each of its three colors at full brightness
    FAST_SIGNALS = True
    ESP_BUS = "RMT"

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.colors = bytes(3 * self.COUNT)  # green, red, blue of each, as they come
        self.reader = PulseReader()
        self.edges = []  # (cycles, level) straight from the pin of an Uno, until the next look
        self.direct = False  # whether they come that way
        self.next_in_line = None  # set by the engine: the NeoPixel at DOUT

    def terminals(self):
        found = super().terminals()
        return {"DIN": {"kind": "digital", "label": "DIN (data in)"}, "VCC": {"kind": "power", "label": "5 V"},
                "GND": found["GND"], "DOUT": {"kind": "digital", "label": "DOUT (to the next one)"}}

    # ── its data ─────────────────────────────────────────────────────────────
    def show(self, data: bytes) -> None:
        """Take in a whole picture, and hand the rest to whatever is at DOUT."""
        part, seen = self, set()
        while part is not None and part not in seen and data:
            seen.add(part)
            if not part.powered:
                return
            mine = data[:3 * part.COUNT]
            if (colors := mine + part.colors[len(mine):]) != part.colors:
                part.colors = colors
                if part.hub is not None:
                    part.hub.load_changed()
            data, part = data[len(mine):], part.next_in_line

    def on_net(self, pin_name, net, cycles):
        if pin_name in ("VCC", "GND"):
            if not self.powered:
                self._dark()
        elif pin_name == "DIN" and not self.direct and net.level is not None and self.powered:
            if (data := self.reader.edge(net.level, cycles)) is not None:
                self.show(data)

    def take_edges(self, cycles) -> None:
        """Work through the edges that came on the short way."""
        edges, self.edges = self.edges, []
        for at, level in edges:
            if (data := self.reader.edge(level, at)) is not None:
                self.show(data)
        if (data := self.reader.finished(cycles)) is not None:
            self.show(data)

    def tick(self, dt, cycles):
        if self.edges or self.reader.last is not None:
            self.take_edges(cycles)

    def _dark(self):
        self.reader.clear()
        self.edges = []
        self.colors = bytes(3 * self.COUNT)

    def on_clock_reset(self):
        self._dark()

    # ─────────────────────────────────────────────────────────────────────────
    def load_amps(self, volts):
        return self.IDLE_AMPS * self.COUNT + self.COLOR_AMPS * sum(self.colors) / 255 if volts >= self.SUPPLY_MIN else 0.0

    def spec(self):
        return f"{self.COUNT} WS2812B"

    def state(self):
        return {"colors": self.colors, "powered": self.powered}


def _several(shape, count, size):
    return type(f"NeoPixel{shape.capitalize()}{count}Part", (NeoPixelPart,), {
        "KIND": f"neopixel-{shape}-{count}", "LABEL": f"NeoPixel {shape} {count}", "COUNT": count, "SHAPE": shape,
        "SIZE": size, "__module__": __name__})


NEOPIXELS = (NeoPixelPart,
             *(_several("ring", count, (wide, wide + 15)) for count, wide in ((12, 135), (16, 165), (24, 225))),
             *(_several("strip", count, (30 * count + 30, 50)) for count in (4, 6, 8, 10, 12, 16, 20)))
CATALOG.update((part.KIND, part) for part in NEOPIXELS)
