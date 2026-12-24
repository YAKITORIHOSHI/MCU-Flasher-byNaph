"""Serial lines: what a receiver reads at another baud rate, SoftwareSerial, and which pins an ESP32's UARTs are on."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from math import ceil


def received(data: bytes, sent: float | None, read: float | None) -> bytes:
    """The bytes that arrive when ``data`` is sent at one baud rate and read at another, both 8N1."""
    if not sent or not read or abs(sent / read - 1) < .03:
        return bytes(data)
    line = []  # the level during each bit of the sender
    for byte in data:
        line += 0, *(byte >> bit & 1 for bit in range(8)), 1
    step = sent / read  # how many of the sender's bits pass during one of the receiver's
    result, at = bytearray(), 0.0

    def level(time):
        return line[int(time)] if time < len(line) else 1

    while True:
        start = next((index for index in range(int(at), len(line)) if not line[index]), None)
        if start is None:
            return bytes(result)
        at = max(at, start)
        result.append(sum(level(at + step * (1.5 + bit)) << bit for bit in range(8)))
        at += step * 9.5
        while at < len(line) and not level(at):  # no stop bit: wait until the line rests
            at = int(at) + 1.0


def likely_rate(rates: list[float], usual, named) -> float:
    """The rate a sketch means, when its registers fit several: one that it names, or the lower usual one."""
    known = [rate for rate in rates if any(abs(rate / other - 1) < .01 for other in usual)]
    return next((rate for rate in known if rate_name(rate, usual) in named), (known or rates[:1])[-1])


def rate_name(baud: float, rates) -> int:
    """The usual name of a rate that a clock divider only gets close to, such as 117647 for 115200."""
    nearest = min(rates, key=lambda rate: abs(rate - baud))
    return nearest if abs(nearest / baud - 1) < .045 else round(baud)


class LineSender:
    """Puts the bytes of a hardware TX on its wire bit by bit, for an Uno that reads them with SoftwareSerial."""
    LIMIT = 4096  # bytes that may wait, such as while the Uno falls behind

    def __init__(self, engine, key, uno: str):
        self.engine, self.key, self.uno = engine, key, uno
        self.waiting, self.bits = deque(), deque()

    def send(self, data: bytes, rate: float) -> None:
        width = self.engine.freq / rate
        self.waiting += [(byte, width) for byte in data[:self.LIMIT - len(self.waiting)]]
        if self.engine.hub.sending.get(self.key) is not self:
            self.engine.hub.sending[self.key] = self
            self.bits.clear()
            self.at = self.engine.unos[self.uno].machine.cpu.cycles
            self.engine.at_uno_cycle(self.uno, self.at, self._step)

    def _step(self) -> None:
        hub = self.engine.hub
        if hub.sending.get(self.key) is not self:
            return
        if not self.bits:
            if not self.waiting:
                del hub.sending[self.key]
                return
            byte, width = self.waiting.popleft()
            self.bits += [(level, width) for level in (0, *(byte >> bit & 1 for bit in range(8)), 1)]
        level, width = self.bits.popleft()
        hub.send_bit(self.key, level)
        self.at += width
        self.engine.at_uno_cycle(self.uno, self.at, self._step)


class LineReader:
    """Reads what an Uno sends with SoftwareSerial to a hardware RX, at the rate of that RX."""

    def __init__(self, engine, port: tuple[str, int], rate: float, drivers: tuple):
        self.engine, self.port, self.width, self.drivers = engine, port, engine.freq / rate, drivers
        self.wanted = port, rate, drivers
        self.uno = None
        self.level, self.bit = 1, None

    def edge(self, level: int) -> None:
        fell, self.level = level < self.level, level
        if not fell or self.bit is not None:
            return
        driver = next((key for key in self.drivers if self.engine.hub.mcu.get(key, {}).get("mode") == "out"), None)
        if driver is None:
            return  # a loose wire is no start bit
        self.uno = self.engine.board_of(driver)
        self.bit = self.byte = 0
        self.at = self.engine.unos[self.uno].machine.cpu.cycles + 1.5 * self.width
        self.engine.at_uno_cycle(self.uno, self.at, self._sample)

    def _sample(self) -> None:
        if self.bit is None:
            return
        if self.bit == 8:  # the stop bit
            self.bit = None
            board, uart = self.port
            self.engine.emit("line_byte", byte=self.byte, board_id=board, uart=uart)
            return
        self.byte |= self.level << self.bit
        self.bit += 1
        self.at += self.width
        self.engine.at_uno_cycle(self.uno, self.at, self._sample)


@dataclass(frozen=True)
class EspUarts:
    """Where a chip keeps its UART settings. The signals are the numbers of TX and RX in the GPIO matrix."""
    bases: tuple[int, ...]
    signals: tuple[int, ...]
    matrix: int
    pins: int
    direct: tuple[int, int, int, int, int]  # UART, TX, RX, the pad settings of both, and their function
    crystal: bool = True  # the UARTs run on the 40 MHz crystal, behind one more divider

    def queries(self) -> dict[str, str]:
        """Commands for QEMU's monitor that read the pins."""
        _, tx, rx, base, _ = self.direct
        inputs = {f"rx{uart}": f"xp /1wx {self.matrix - 0x400 + 4 * signal:#x}" for uart, signal in enumerate(self.signals)}
        return {"matrix": f"xp /{self.pins}wx {self.matrix:#x}", "pads": f"xp /2wx {base:#x}", **inputs}

    def rate_query(self, uart: int) -> str:
        return f"xp /4wx {self.bases[uart] + 0x14:#x}"

    def rates(self, words: list[int]) -> list[float]:
        """The baud rates that fit the registers of rate_query(), the highest first."""
        divider = (words[0] & 0xFFFFF) + (words[0] >> 20 & 15) / 16
        if not divider:
            return []
        if not self.crystal:
            if words[0] == 0xB000E1:  # the boot log's 115200, set before the main clock runs
                return [115200.0]
            return [(80e6 if words[3] >> 27 & 1 else 1e6) / divider]
        # QEMU does not keep the first divider. The chip's software picks the smallest that leaves 12 bits here.
        # shortcut: takes Arduino's crystal clock. A finished ESP-IDF image on the 80 MHz clock reads as half its rate.
        fits = ((40e6 / divider / first, first) for first in range(1, 40))
        return [rate for rate, first in fits if ceil(40e6 / 4095 / rate) == first]

    def ports(self, default: tuple[int, int], words: dict[str, list[int]]) -> dict:
        """{UART: (TX, RX)} from the answers to queries(). A pin that the sketch leaves out is None."""
        sending, reading = {0: default[0]}, {0: default[1]}
        for pin, setting in enumerate(words["matrix"]):
            if (signal := setting & 0x1FF) in self.signals:
                uart = self.signals.index(signal)
                if (uart, pin) != (0, default[0]):
                    sending[uart] = pin
        uart, tx, rx, _, function = self.direct
        pads = words["pads"] if tx < rx else words["pads"][::-1]
        for pins, pin, pad in ((sending, tx, pads[0]), (reading, rx, pads[1])):
            if pad >> 12 & 7 == function:
                pins[uart] = pin
        routed = 0x40 if self.pins == 22 else 0x80  # the bit that sends RX through the matrix, above the pin and its inverter
        for uart in range(len(self.signals)):
            setting = words[f"rx{uart}"][0]
            if setting & routed and (pin := setting & (routed >> 1) - 1) < self.pins:
                reading[uart] = pin
        return {uart: (sending.get(uart), reading.get(uart)) for uart in sorted({*sending, *reading})}


UARTS = {
    "esp32": EspUarts((0x3FF40000, 0x3FF50000, 0x3FF6E000), (14, 17, 198), 0x3FF44530, 40,
                      (2, 17, 16, 0x3FF4904C, 4), crystal=False),
    "esp32s3": EspUarts((0x60000000, 0x60010000, 0x6002E000), (12, 15, 18), 0x60004554, 49,
                        (1, 17, 18, 0x60009048, 2)),
    "esp32c3": EspUarts((0x60000000, 0x60010000), (6, 9), 0x60004554, 22, (0, 21, 20, 0x60009054, 0)),
}
