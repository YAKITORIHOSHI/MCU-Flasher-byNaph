"""How a bare ATtiny gets its program from an Arduino Uno, as on a real bench: the Uno runs Arduino's ArduinoISP sketch, and
the program goes over the wires at D10 to D13 while the chip is held in reset.

`ChipLoader` is the chip's side: four-byte instructions on its SPI pins (datasheet of the ATtiny85, section 20.5).
`Upload` is the computer's side, which avrdude has in real life: it speaks STK500 version 1 to the sketch over USB.
"""

from __future__ import annotations

SIGNATURES = {"attiny25": b"\x1e\x91\x08", "attiny45": b"\x1e\x92\x06", "attiny85": b"\x1e\x93\x0b"}
PAGE_BYTES = {"attiny25": 32, "attiny45": 64, "attiny85": 64}
MOSI, MISO, SCK = 0, 1, 2  # of a chip that is programmed. For a sketch with the SPI library it is the other way round
WIRES = (("D10", 10, "RESET", None), ("D11", 11, "PB0", MOSI), ("D12", 12, "PB1", MISO), ("D13", 13, "PB2", SCK))
BAUD = 19200
FUSES = {0x5000: 0xF1, 0x5808: 0xDF, 0x5008: 0xFF, 0x5800: 0xFF}  # low, high, extended, lock


class ChipLoader:
    """An ATtiny that is held in reset. ``drive`` sets its MISO pin.

    shortcut: the EEPROM and the fuses cannot be written, and the fuses are already set to 16 MHz as every sketch here is
    built for. A new real chip runs at 1 MHz until Burn Bootloader has set them.
    """

    def __init__(self, key: str, flash: bytes, drive):
        self.signature = SIGNATURES[key]
        self.flash, self.page = bytearray(flash), bytearray(b"\xff" * PAGE_BYTES[key])
        self.drive = drive
        self.changed = False
        self.start_over()

    def start_over(self) -> None:
        """RESET went up or down: the chip waits for the instruction that enables programming."""
        self.enabled = False
        self._bits = self._count = self._reply = 0

    def clock(self, level: int, mosi: int) -> None:
        """An edge of SCK: a bit comes in as it rises, and the next one goes out as it falls."""
        if not level:
            if self.enabled:
                self.drive(self._reply >> 7 - self._count % 8 & 1)
            return
        self._bits, self._count = self._bits << 1 | mosi, self._count + 1
        if self._count % 8:
            return
        self._reply = self._bits & 0xFF  # every byte comes back with the next one, unless there is something to read
        if self._count == 16 and self._bits == 0xAC53:
            self.enabled = True
        elif self._count == 24 and self.enabled:
            self._reply = self._read(self._bits >> 16, self._bits & 0xFFFF)
        elif self._count == 32:
            if self.enabled:
                self._write(self._bits >> 24, self._bits >> 8 & 0xFFFF, self._bits & 0xFF)
            self._bits = self._count = 0

    def _read(self, command: int, address: int) -> int:
        if command in (0x20, 0x28):
            return self.flash[(address * 2 + (command == 0x28)) % len(self.flash)]
        if command == 0x30:
            return self.signature[address & 3] if address & 3 < 3 else 0xFF
        if command in (0x50, 0x58):
            return FUSES.get(command << 8 | address >> 8, 0xFF)
        return 0 if command == 0xF0 else address & 0xFF  # F0 asks whether the chip is busy

    def _write(self, command: int, address: int, value: int) -> None:
        if command == 0xAC and address >> 8 & 0xE0 == 0x80:
            self.flash[:] = b"\xff" * len(self.flash)
            self.changed = True
        elif command in (0x40, 0x48):
            self.page[(address * 2 + (command == 0x48)) % len(self.page)] = value
        elif command == 0x4C:
            start = address * 2 % len(self.flash) // len(self.page) * len(self.page)
            for index, new in enumerate(self.page):
                self.flash[start + index] &= new  # only an erase sets a bit again
            self.page[:] = b"\xff" * len(self.page)
            self.changed = True


class Upload:
    """One upload through an Uno. ``send`` takes bytes for its serial port, ``tell`` a line for the person."""

    def __init__(self, key: str, chip: str, image: bytes, send, tell):
        self.signature, self.chip, self.send, self.tell = SIGNATURES[key], chip, send, tell
        self.done, self.failed = False, ""
        self.lost = False  # it ended in the middle of the talk
        self._problem = ""  # what went wrong at the chip. The programmer still has to let it go
        self._answer = bytearray()
        self._steps = self._talk(key, bytes(image).rstrip(b"\xff"))
        self._wanted = 0
        self.asked = self._tries = 0  # how many commands went out, for whoever watches the time
        self._next(None)

    def _next(self, answer) -> None:
        self._answer.clear()
        try:
            command, self._wanted = self._steps.send(answer)
        except StopIteration:
            self.done, self.failed = not self._problem, self._problem
            return
        self.asked += 1
        self.send(command + b" ")

    def feed(self, data: bytes) -> None:
        for byte in data:
            if self.done or self.failed:
                return
            self._answer.append(byte)
            if self._answer[0] != 0x14:
                self._answer.clear()  # not in step yet, or another sketch that prints something
            elif len(self._answer) == self._wanted + 2:
                if byte == 0x10:
                    self._next(bytes(self._answer[1:-1]))
                else:
                    self.fail("The programmer lost its place. Try again.")

    def fail(self, reason: str) -> None:
        self.failed, self.lost = self.failed or reason, True

    def silent(self) -> None:
        """No answer came for too long. The first command goes out again, because the sketch may still be starting."""
        if self.asked < 2 and self._tries < 3:
            self._tries += 1
            self.send(b"0 ")
            return
        self.fail("The programmer is not responding. Is the ArduinoISP sketch on the Uno?" if self.asked < 2
                  else "The programmer stopped answering.")

    def _talk(self, key, image):
        """Each step is a command and how many bytes its answer has."""
        page = PAGE_BYTES[key]
        image += b"\xff" * (-len(image) % page)
        yield b"0", 0
        yield bytes((0x42, 0x14, 0, 0, 1, 1, 1, 1, 3, 0xFF, 0xFF, 0, 4, 0, page, 2, 0, 0, 0, 0x20, 0)), 0
        yield b"P", 0
        found = yield b"u", 3
        if found != self.signature:
            self._problem = f"The signature is {found.hex()}, but {self.chip} has {self.signature.hex()}. " + (
                "Nothing answers on the wires: check RESET, PB0, PB1, PB2, VCC and GND."
                if found[0] != 0x1E else "Check the wires and which chip it is.")  # the maker's byte, the same on every AVR
            yield b"Q", 0
            return
        self.tell(f"Found the {self.chip}, signature {found.hex()}")
        yield b"V\xac\x80\0\0", 1
        self.tell(f"Writing {len(image)} bytes")
        blocks = range(0, len(image), page)
        for start in blocks:
            yield b"U" + (start // 2).to_bytes(2, "little"), 0
            yield bytes((0x64, 0, page, 0x46)) + image[start:start + page], 0
        self.tell(f"Verifying {len(image)} bytes")
        for start in blocks:
            yield b"U" + (start // 2).to_bytes(2, "little"), 0
            if (yield bytes((0x74, 0, page, 0x46)), page) != image[start:start + page]:
                self._problem = f"The chip holds something else at byte {start} than was sent."
                break
        yield b"Q", 0
