"""The files of a MicroPython sketch in the flash of a micro:bit, as MicroPython 1.1.1 for the board keeps them.

The file system is a row of chunks of 128 bytes: a marker, 126 bytes of data and the number of the next chunk. The first
chunk of a file starts with where its last one ends and with its name. See source/microbit/filesystem.c there.
"""

from __future__ import annotations

import struct

from .core import FLASH_SIZE

PAGE, CHUNK, DATA = 0x400, 128, 126
CALIBRATION = FLASH_SIZE - PAGE  # what the compass learned
END = CALIBRATION - PAGE  # of the files. The page there says that the chunks start on the first one
MOST_CHUNKS = 240
FIRST, NOTES, LAST = 0xFE, 0xFD, 0xFF
LONGEST_NAME = 120


class TooLarge(ValueError):
    """The files do not fit on the board."""


def room(firmware: bytes) -> tuple[int, int]:
    """Where the chunks start behind MicroPython itself, and how many there are."""
    used = len(bytes(firmware[:END]).rstrip(b"\xff"))
    start = max(END - MOST_CHUNKS * CHUNK, used)
    start = -(-start // PAGE) * PAGE
    return start, (END - start) // CHUNK


def add_files(firmware: bytes, files: dict[str, bytes]) -> bytearray:
    """MicroPython with these files beside it. The board runs main.py when it starts."""
    flash = bytearray(firmware)
    start, chunks = room(flash)
    flash[start:] = b"\xff" * (FLASH_SIZE - start)
    flash[END] = NOTES
    # A real board asks to be tilted until its compass has learned the field around it. This one lies still, and knows it.
    struct.pack_into("<I7i", flash, CALIBRATION, 0xC011BA55, 0, 0, 0, 1024, 1024, 1024, 48000)
    number = 1
    for name, data in files.items():
        title = name.encode("utf-8")
        if not title or len(title) > LONGEST_NAME:
            raise TooLarge(f"The micro:bit takes file names of up to {LONGEST_NAME} letters: {name}")
        body = bytes((0, len(title))) + title + data
        pieces = [body[at:at + DATA] for at in range(0, len(body) + 1, DATA)]  # a full last chunk has an empty one behind it
        if number + len(pieces) - 1 > chunks:
            total = sum(map(len, files.values()))
            raise TooLarge(f"The files need {total} bytes, and the micro:bit has room for about {chunks * DATA}.")
        for index, piece in enumerate(pieces):
            marker = FIRST if index == 0 else number - 1
            follows = LAST if index == len(pieces) - 1 else number + 1
            at = start + (number - 1) * CHUNK
            flash[at:at + CHUNK] = bytes((marker,)) + piece.ljust(DATA, b"\xff") + bytes((follows,))
            if index == 0:
                ends = at + 1
            number += 1
        flash[ends] = len(pieces[-1])
    return flash
