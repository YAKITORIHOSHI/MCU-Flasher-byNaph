"""The SPI bus: the chips on it, and how they take whole bytes or single bits.

A chip gives a byte while it takes one in, so what it gives never depends on the byte of that moment. That is why
``peek`` and ``take`` are apart. An Uno's SPI port and an ESP32 hand over whole bytes. Any other way, such as a sketch
that moves the pins by itself, arrives as levels on the wires, and the chip puts its answer on its own wire bit by bit.
"""

from __future__ import annotations


class SpiDevice:
    """One chip on the bus. A part can hold several, such as a screen, its touch controller and a card."""

    def __init__(self, part, pins: dict):
        """``pins`` tells the pin of the part for each line: SCK, MOSI, MISO where it answers, CS and whatever else it has."""
        self.part, self.pins = part, pins
        self.answers = "MISO" in pins
        self.levels, self.selected = {}, True
        self._shift, self._leaving = 1, 0xFF
        self._shown = None
        self.told = False  # an ESP32 says with its bytes whether it is selected. What its pins report comes later than that

    # ── what a chip does ─────────────────────────────────────────────────────
    @property
    def awake(self) -> bool:
        """Whether it has power and listens."""
        return self.part.powered

    def peek(self) -> int:
        """The byte that it gives while it takes the next one."""
        return 0xFF

    def take(self, value: int) -> None:
        """A byte arrived."""

    def picked(self, selected: bool) -> None:
        """Its CS line changed."""

    def ahead(self, count: int) -> bytes:
        """What it gives for the next bytes, as far as that is certain while only ones are sent to it."""
        return b""

    # ── whole bytes ──────────────────────────────────────────────────────────
    def exchange(self, value: int) -> int:
        answer = self.peek()
        self.take(value)
        return answer

    def exchange_all(self, data: bytes) -> bytes:
        return bytes(map(self.exchange, data))

    def write(self, data: bytes, clock_rests_high: bool) -> None:
        """Bytes whose answers nobody reads."""
        self.exchange_all(data)

    def flush(self) -> None:
        """Work through what arrived and still waits."""

    # ── levels on its wires ──────────────────────────────────────────────────
    def level_now(self, line: str) -> int:
        """A line that was LOW before the start tells about no change, so it has to be read. Each one has a pull-up."""
        pin, hub = self.pins.get(line), self.part.hub
        net = hub.nets.get(hub.term_net.get((self.part.id, pin))) if hub is not None and pin is not None else None
        return 1 if net is None or net.level is None else net.level

    def restart(self) -> None:
        self.levels = {line: self.level_now(line) for line in self.pins if line != "MISO"}
        self.selected, self.told = not self.levels.get("CS", 0), False
        self._shift, self._leaving, self._shown = 1, self.peek(), None
        self._show()

    def on_net(self, pin: str, net) -> None:
        """A wire of the part changed."""
        for line, name in self.pins.items():
            if name == pin and line != "MISO" and not (line == "CS" and self.told):
                self.line(line, 1 if net.level is None else net.level)

    def line(self, name: str, level: int) -> None:
        """A level on one of its lines."""
        before = self.levels.get(name)
        if level == before:
            return
        if name != "MOSI":
            self.flush()
        self.levels[name] = level
        if name == "SCK":
            if self.selected and before is not None and self.awake:
                self._clock(level)
        elif name != "MOSI":  # never within a byte, so an edge that woke the bus up does not count as a bit
            self._shift = 1
            if name == "CS":
                self.selected = not level
                self.picked(self.selected)
            self.changed(name, level)
            self._leaving = self.peek()
            self._show()

    def changed(self, name: str, level: int) -> None:
        """One of its other lines moved."""

    def _clock(self, level) -> None:
        """Modes 0 and 3 both read a bit as the clock rises, and put out the next one as it falls."""
        if not level:
            self._show()
            return
        self._shift = self._shift << 1 | self.levels.get("MOSI", 1)
        if self._shift & 0x100:
            value, self._shift = self._shift & 0xFF, 1
            self.take(value)
            self._leaving = self.peek()

    def _show(self) -> None:
        if not self.answers or self.part.hub is None:
            return
        shown = self._leaving >> (8 - self._shift.bit_length()) & 1 if self.selected and self.awake else None
        if shown != self._shown:
            self._shown = shown
            self.part.hub.set_part_drive(self.part.id, self.pins["MISO"], shown)


class SpiBus:
    """The chips that share an Uno's SPI port with nothing else on the wires, so that whole bytes can go over it."""

    def __init__(self, devices, shifters, silent=()):
        """``shifters`` are (chip, output), and the answers of the ``silent`` ones have no wire to the board."""
        self.devices, self.shifters, self.silent = devices, shifters, silent

    @property
    def alone(self):
        """A display without anybody else and without a CS line, whose bytes can just pile up."""
        only = self.devices[0]
        return only if len(self.devices) == 1 and not only.answers and hasattr(only, "waiting") else None

    @property
    def closed(self) -> bool:
        """Whether every level shifter on the way lets the signals through."""
        return all(chip.lets_through(output) for chip, output in self.shifters)

    def exchange(self, value: int) -> int | None:
        """Send a byte to whatever is selected. None when nothing answers, so that the board reads what its wire has."""
        answer = None
        for device in self.devices:
            if device.selected and device.awake:
                given = device.exchange(value)
                if device.answers and device not in self.silent:
                    answer = given if answer is None else answer & given
        return answer

    def flush(self) -> None:
        for device in self.devices:
            device.flush()
