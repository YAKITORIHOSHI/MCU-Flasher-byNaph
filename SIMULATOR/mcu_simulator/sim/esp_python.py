"""MicroPython on the ESP32 boards: its firmware, and the files of a sketch beside it.

build-micropython.sh compiles the firmware. The board copies the files into its own file system when it starts for the
first time (micropython/inisetup.py), because only the chip's own LittleFS is sure to read what it wrote."""

from __future__ import annotations

import struct

from .esp32 import PARTITION_OFFSET, _app_partitions

HEAD = struct.Struct("<4sII")  # the mark, where the files start in the partition, and how many there are
MARK = b"SIMF"


class TooLarge(ValueError):
    """The files do not fit beside the firmware."""


def add_files(firmware: bytes, files: dict[str, bytes]) -> bytes:
    """The firmware with the files for the board, by their path there."""
    _, offset, size = _app_partitions(firmware[PARTITION_OFFSET:PARTITION_OFFSET + 0xC00])[0]
    used = b"".join(struct.pack("<HI", len(path := name.encode()), len(data)) + path + data for name, data in files.items())
    start = size - HEAD.size - len(used)
    if offset + start < len(firmware):
        room = offset + size - HEAD.size - len(firmware)
        raise TooLarge(f"The files take {len(used) / 1024:.0f} KB, and there is room for {room / 1024:.0f} KB of them.")
    return (firmware + b"\xff" * (offset + start - len(firmware)) + used + HEAD.pack(MARK, start, len(files)))
