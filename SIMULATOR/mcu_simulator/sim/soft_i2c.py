"""I2C that a sketch makes with ordinary pins: Wire on an ATtiny, and the software I2C libraries on any AVR board."""

from __future__ import annotations


class SoftI2C:
    """The I2C devices on two pins of a board. They follow the edges of SDA and SCL and answer on SDA."""

    # shortcut: the devices never stretch the clock, and only the board that owns this can be the master.
    def __init__(self, machine, bus, sda: int, scl: int):
        self.machine, self.bus, self.pins = machine, bus, (sda, scl)
        self._lines = tuple((machine.ports[pin.port], 1 << pin.bit) for pin in (machine.PINS[sda], machine.PINS[scl]))
        self.sda = self.scl = True  # what the board does with the lines: let go, or pull down
        self.answer = True  # the same for the device
        self.bit = None  # how many bits of this byte are through, or None between two transfers
        self.byte, self.reading, self.addressed, self.more = 0, False, False, False
        self.sent = None  # the newest byte, until the engine takes it

    def follow(self) -> bool:
        """The board changed one of its pins. Returns whether a transfer is on its way."""
        sda, scl = (not port.last_ddr & ~port.last_output & bit for port, bit in self._lines)
        was_sda, was_scl, before = self.sda, self.scl, self.answer
        if sda == was_sda and scl == was_scl:
            return self.bit is not None
        self.sda, self.scl = sda, scl
        if scl and was_scl:
            if before:  # SDA moves while SCL is high
                self._stop() if sda else self._start()
        elif scl:
            self._sample(sda)
        elif was_scl:
            self.answer = self._next()
            if self.answer != before:
                self.machine.set_external_input(self.pins[0], self.answer)
        return self.bit is not None

    def _start(self) -> None:
        self.bus.start()
        self.bit, self.byte, self.reading, self.addressed = 0, 0, False, False

    def _stop(self) -> None:
        self.bus.stop()
        self.bit = None

    def _sample(self, sda: bool) -> None:
        """SCL goes up: the receiver takes in SDA."""
        if self.bit is None:
            return
        if self.bit == 8:
            self.more = not sda
        elif not self.reading:
            self.byte = self.byte << 1 | sda
        self.bit += 1

    def _next(self) -> bool:
        """SCL goes down: what the device puts on SDA now."""
        if self.bit is None:
            return True
        if self.bit == 8:
            if self.reading:
                return True  # the board acknowledges this one
            self.sent = self.byte
            taken = self.bus.write_byte(self.byte) if self.addressed else self.bus.write_address(self.byte)
            return not taken
        if self.bit == 9:
            self.bit = self.byte = 0
            if not self.addressed:
                self.addressed, self.more = True, True
                self.reading = self.bus.current is not None and self.bus.current_read
            if self.reading:
                self.byte = self.sent = self.bus.read_byte(True)[0] if self.more else 0xFF
        return not self.reading or bool(self.byte >> 7 - self.bit & 1)
