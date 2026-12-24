"""Serial lines: what a receiver reads at another baud rate, and which pins an ESP32's UARTs are on."""

from __future__ import annotations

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


@dataclass(frozen=True)
class EspUarts:
    """Where a chip keeps its UART settings. The signals are the numbers of TX in the GPIO matrix."""
    bases: tuple[int, ...]
    signals: tuple[int, ...]
    matrix: int
    pins: int
    direct: tuple[int, int, int, int, int]  # UART, TX, RX, the pad settings of both, and their function
    crystal: bool = True  # the UARTs run on the 40 MHz crystal, behind one more divider

    def queries(self) -> dict[str, str]:
        """Commands for QEMU's monitor that read the pins."""
        _, tx, rx, base, _ = self.direct
        return {"matrix": f"xp /{self.pins}wx {self.matrix:#x}", "pads": f"xp /2wx {base:#x}"}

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

    def ports(self, default: tuple[int, int], matrix: list[int], pads: list[int]) -> dict:
        """{UART: (TX, RX)}. RX is None where only the wiring can tell, since QEMU does not keep that setting."""
        found = {0: default}
        for pin, setting in enumerate(matrix):
            if (signal := setting & 0x1FF) in self.signals:
                uart = self.signals.index(signal)
                if (uart, pin) != (0, default[0]):
                    found[uart] = pin, None
        uart, tx, rx, _, function = self.direct
        sends, reads = (word >> 12 & 7 == function for word in (pads if tx < rx else pads[::-1]))
        if sends or reads:
            found[uart] = tx if sends else found.get(uart, (None,))[0], rx if reads else None
        return found


UARTS = {
    "esp32": EspUarts((0x3FF40000, 0x3FF50000, 0x3FF6E000), (14, 17, 198), 0x3FF44530, 40,
                      (2, 17, 16, 0x3FF4904C, 4), crystal=False),
    "esp32s3": EspUarts((0x60000000, 0x60010000, 0x6002E000), (12, 15, 18), 0x60004554, 49,
                        (1, 17, 18, 0x60009048, 2)),
    "esp32c3": EspUarts((0x60000000, 0x60010000), (6, 9), 0x60004554, 22, (0, 21, 20, 0x60009054, 0)),
}
