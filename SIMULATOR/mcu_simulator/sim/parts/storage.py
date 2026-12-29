"""The SD card on the SPI bus: the card with its commands, and the module that holds one."""

from __future__ import annotations

import os
from binascii import crc_hqx
from pathlib import Path

from ..card_image import KEEP_FREE, KIND, SECTOR, SIZES, CardImage, CardProblem, default_folder, file_name
from ..part_files import PartFiles
from ..spi import SpiDevice
from .base import CATALOG, PoweredPart, PropDef


def crc7(data: bytes) -> int:
    """The checksum of a command, with the stop bit behind it."""
    crc = 0
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = crc << 1 ^ (0x12 if crc & 0x80 else 0)
    return crc & 0xFE | 1


def _block(content: bytes) -> bytes:
    """What a card sends for a block: a pause, the start token, the content and its checksum."""
    return b"\xff\xfe" + content + crc_hqx(content, 0).to_bytes(2, "big")


class SdCard(SpiDevice):
    """A card of the kind SDHC or SDXC in SPI mode, by the simplified specification of the SD Association."""
    READY, IDLE, ILLEGAL, BAD_CRC, OUT_OF_RANGE = 0x00, 0x01, 0x04, 0x08, 0x40
    ACCEPTED, CRC_ERROR, WRITE_ERROR = 0x05, 0x0B, 0x0D
    BUSY = bytes(4)  # it holds the line LOW for a moment after a write

    def __init__(self, part, pins):
        super().__init__(part, pins)
        self.image: CardImage | None = None
        self.problem = ""  # why the module has no card
        self.reads = self.writes = 0  # sectors since the start
        self._forget()

    def _forget(self) -> None:
        self._out, self._at = b"", 0  # what it gives next, and how far that has gone
        self._command, self._data = bytearray(), None  # the parts of a command, and of a block that comes in
        self._idle, self._asked, self._special, self._checks = True, 0, False, False
        self._reading = self._writing = None  # the next sector of a run of blocks
        self._single = False
        self._erase = [0, 0]

    # ── its file ─────────────────────────────────────────────────────────────
    def insert(self) -> None:
        """Open the card as the circuit starts."""
        self.eject()
        props = self.part.props
        try:
            files, usual = self.part.files, self.part.usual_folder()
            folder = files.chosen(props["folder"], KIND, default_folder())
            if folder == usual:
                files.fetch(KIND, file_name(props["card"], int(props["capacity"])), default_folder(), KEEP_FREE)
            self.image, self.problem = CardImage(folder, props["card"], int(props["capacity"]), make=folder == usual), ""
        except CardProblem as problem:
            self.problem = str(problem)
        except OSError as error:
            self.problem = f"Its file cannot be brought into the project: {error.strerror or error}."

    def follow_power(self) -> None:
        """Open its file with the first power, keep it for as long as the circuit runs, and start over whenever power is lost."""
        if not self.part.live:
            self.eject()
        elif self.part.powered and self.image is None and not self.problem:
            self.insert()
            self.restart()
        elif not self.part.powered:
            self._forget()

    def restart(self) -> None:
        self._forget()
        super().restart()

    def eject(self) -> None:
        image, self.image, self.problem = self.image, None, ""
        if image is not None:
            image.close()
        self.reads = self.writes = 0
        self._forget()

    @property
    def awake(self) -> bool:
        return self.image is not None and self.part.powered

    # ── what it gives ────────────────────────────────────────────────────────
    def _fill(self) -> bool:
        """Get the next block of a run ready."""
        if self._reading is None or self.image is None:
            return False
        if self._reading >= self.image.sectors:
            self._out, self._at, self._reading = b"\x08", 0, None  # the error token for a place beyond its end
        else:
            self._out, self._at = _block(self.image.read(self._reading)), 0
            self._reading += 1
            self.reads += 1
        return True

    def peek(self):
        if self._at < len(self._out) or self._fill():
            return self._out[self._at]
        return 0xFF

    def ahead(self, count):
        if self._command or self._writing is not None:
            return b""
        given = self._out[self._at:self._at + count]
        # Behind an answer come only ones, until a command follows. A run of blocks goes on instead.
        return given if self._reading is not None else given.ljust(count, b"\xff")

    def exchange_all(self, data):
        if self._command or self._data is not None or data.count(0xFF) != len(data):
            return super().exchange_all(data)
        given = bytearray()
        while len(given) < len(data):
            self.peek()
            part = self._out[self._at:self._at + len(data) - len(given)]
            if not part:
                return bytes(given).ljust(len(data), b"\xff")
            self._at += len(part)
            given += part
        return bytes(given)

    def picked(self, selected):
        self._command.clear()
        if not selected:
            self._out, self._at, self._reading = b"", 0, None
            if self._data is not None:  # a block that breaks off. Before it begins, some libraries let go for a moment
                self._data = self._writing = None

    # ── what it takes in ─────────────────────────────────────────────────────
    def take(self, value):
        if self._at < len(self._out):
            self._at += 1
        if self._data is not None:
            self._data.append(value)
            if len(self._data) == SECTOR + 2:
                self._store()
        elif self._writing is not None and not self._command and value in (0xFE, 0xFC, 0xFD):
            if value == 0xFD:  # the end of a run
                self._writing = None
                self._answer(b"\xff" + self.BUSY)
            else:
                self._data = bytearray()
        elif self._command or value & 0xC0 == 0x40:
            self._command.append(value)
            if len(self._command) == 6:
                command, self._command = bytes(self._command), bytearray()
                self._run(command)

    def _answer(self, data: bytes) -> None:
        self._out, self._at = data, 0

    def _store(self) -> None:
        content, check = bytes(self._data[:SECTOR]), int.from_bytes(self._data[SECTOR:], "big")
        self._data = None
        if self._checks and crc_hqx(content, 0) != check:
            token = self.CRC_ERROR
        elif self._writing < self.image.sectors and self.image.write(self._writing, content):
            token = self.ACCEPTED
            self.writes += 1
            self._writing += 1
        else:
            token = self.WRITE_ERROR
        if self._single:
            self._writing = None
        self._answer(bytes((token,)) + self.BUSY)

    def _run(self, command: bytes) -> None:
        number, argument = command[0] & 0x3F, int.from_bytes(command[1:5], "big")
        special, self._special = self._special, False
        self._reading = None
        status = self.IDLE if self._idle else self.READY
        if (self._checks or number in (0, 8)) and crc7(command[:5]) != command[5]:
            self._answer(bytes((0xFF, status | self.BAD_CRC)))
            return
        beyond = argument >= self.image.sectors
        more = b""
        if number == 0:
            self._idle, self._asked, self._checks, self._writing = True, 0, False, None
            status = self.IDLE
        elif number == 8:
            more = bytes((0, 0, 1)) + command[4:5]
        elif number == 55:
            self._special = True
        elif number == 58:
            more = (0x40FF8000 | (0 if self._idle else 1 << 31)).to_bytes(4, "big")
        elif number == 59:
            self._checks = bool(argument & 1)
        elif special and number == 41 or number == 1:
            self._asked += 1  # a real one needs some time to start
            self._idle = self._asked < 3
            status = self.IDLE if self._idle else self.READY
        elif self._idle:
            status |= self.ILLEGAL
        elif number == 9:
            size = self.image.sectors // 1024 - 1
            more = self._register(bytes((0x40, 0x0E, 0x00, 0x32, 0x5B, 0x59, 0x00)) + size.to_bytes(3, "big") + bytes((0x7F, 0x80, 0x0A, 0x40, 0x00)))
        elif number == 10:
            more = self._register(b"\x1bNPSIMSD\x10\x00\x00\x00\x01\x01\x8c")
        elif number == 12:
            self._answer(bytes((0xFF, 0xFF, status)) + self.BUSY)
            return
        elif number == 13:
            more = b"\0" + (_block(bytes(64)) if special else b"")
        elif number == 16:
            status |= self.ILLEGAL * (argument != SECTOR)
        elif number in (17, 18):
            if beyond:
                status |= self.OUT_OF_RANGE
            else:
                self._reading = argument
                if number == 17:
                    self._fill()
                    more, self._reading = self._out, None
        elif special and number == 51:
            more = _block(bytes((0x02, 0xB5, 0x80, 0x00, 0, 0, 0, 0)))
        elif special and number in (23, 42):
            pass  # it may clear blocks before a run of writes, and does without
        elif number in (24, 25):
            if beyond:
                status |= self.OUT_OF_RANGE
            else:
                self._writing, self._single = argument, number == 24
        elif number in (32, 33):
            self._erase[number - 32] = argument
        elif number == 38:
            first, last = self._erase
            if first <= last < self.image.sectors:
                self.image.erase(first, last)
                more = self.BUSY
            else:
                status |= self.OUT_OF_RANGE
        else:
            status |= self.ILLEGAL
        self._answer(bytes((0xFF, status)) + more)

    @staticmethod
    def _register(content: bytes) -> bytes:
        return _block(content + bytes((crc7(content),)))


def card_label() -> str:
    """A name for the file of a new card, so that every module has its own."""
    return f"SD card {int.from_bytes(os.urandom(2), 'big'):04X}"


class CardSlot:
    """The properties of a part that holds a card, and what opens and closes its file."""
    capacity = PropDef("choice", 4, "Card size (GB)", choices=list(SIZES))
    folder = PropDef("folder", "", "Drive or folder")
    card = PropDef("str", "", "Card name")
    files = PartFiles()  # the engine gives it those of the window's project

    def usual_folder(self) -> Path:
        """Where the card is while no folder is chosen."""
        return self.files.folder(KIND, default_folder())

    def new_card(self, pins) -> SdCard:
        if not self.props["card"]:
            self.props["card"] = card_label()
        return SdCard(self, pins)

    def card_state(self) -> dict:
        slot = self.slot
        found = {"card": slot.image is not None, "problem": slot.problem, "reads": slot.reads, "writes": slot.writes}
        if slot.image is not None:
            found |= {"file": str(slot.image.path), "bytes": slot.image.length, "full": slot.image.full}
        return found


class SdModulePart(CardSlot, PoweredPart):
    """The usual blue module with a slot, a 3.3 V regulator and level shifters, so it takes 5 V signals."""
    KIND, LABEL = "sd-card", "SD card module"
    SIZE = (175, 195)
    SUPPLY_MIN, SUPPLY_MAX = 3.0, 5.5
    LOAD_AMPS = .015
    FAST_SIGNALS = True
    ESP_BUS = "SPI"
    READINGS = "MISO",

    def __init__(self, pid, props=None):
        super().__init__(pid, props)
        self.slot = self.new_card({name: name for name in ("CS", "SCK", "MOSI", "MISO")})
        self.spi_devices = self.slot,

    def terminals(self):
        return {"GND": {"kind": "power", "label": "GND"}, "VCC": {"kind": "power", "label": "VCC (3.3 or 5 V)"},
                "MISO": {"kind": "digital", "label": "MISO"}, "MOSI": {"kind": "digital", "label": "MOSI"},
                "SCK": {"kind": "digital", "label": "SCK"}, "CS": {"kind": "digital", "label": "CS"}}

    def on_net(self, pin_name, net, cycles):
        if pin_name in ("VCC", "GND"):
            self.slot.follow_power()
        else:
            self.slot.on_net(pin_name, net)

    def on_rewire(self):
        self.slot.follow_power()

    def on_clock_reset(self):
        self.slot.follow_power()
        self.slot.restart()

    def spec(self):
        return f"{self.props['capacity']} GB"

    def state(self):
        return {"powered": self.powered, **self.card_state()}


CATALOG[SdModulePart.KIND] = SdModulePart
