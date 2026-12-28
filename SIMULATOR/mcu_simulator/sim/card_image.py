"""The file on the computer that stands for an SD card. It holds the card's sectors from the first one on, as far as
something was written, so it starts small and grows as the card is used. Any program that opens raw card images reads it."""

from __future__ import annotations

import os
import re
import shutil
import struct
import sys
import tempfile
from functools import cache
from pathlib import Path

SECTOR = 512
GIGABYTE = 1_000_000_000  # as the makers of cards count
SIZES = 4, 8, 16, 32, 64, 128
FIRST = 2048  # where the only partition starts
RESERVED = 32  # sectors before the first FAT
KEEP_FREE = 300_000_000  # bytes: a drive this full takes nothing more
CHECK_EVERY = 1 << 20  # bytes that the file may grow before the free space is looked at again
_LOCK_AT = 1 << 50  # a byte far beyond any card


class CardProblem(Exception):
    """Why a card cannot be used, in words for the person."""


KIND = "sd_card"  # the folder in a project's .components
# The reserve for projects without a folder. Git and the app's updates leave the cards in it alone.
STORAGE = Path(__file__).resolve().parents[3] / "src" / "assets" / "simulator_models" / "COMPONENTS" / "SD-CARD-MODULE" / "storage"


@cache
def default_folder() -> Path:
    """Where the cards of an unsaved project are, and where every card was before projects held their own. An app in a
    folder that this account cannot write to uses the Documents folder."""
    try:
        STORAGE.mkdir(exist_ok=True)
        with tempfile.TemporaryFile(dir=STORAGE):
            return STORAGE
    except OSError:
        documents = Path.home() / "Documents"
        return (documents if documents.is_dir() else Path.home()) / "MCU Simulator SD cards"


def file_name(name: str, gigabytes: int) -> str:
    """The name of a card's file. Each size has a file of its own, so changing the size back brings the files back."""
    kept = re.sub(r"[^\w .-]", "", name).strip(" .")[:40] or "SD card"
    return f"{kept} {gigabytes} GB.img"


def layout(gigabytes: int) -> dict:
    """The sectors of a FAT32 card, with the cluster sizes that cards of these sizes come with."""
    total = gigabytes * GIGABYTE // SECTOR // 1024 * 1024  # a card counts its size in steps of 512 KB
    inside, cluster = total - FIRST, 64 if gigabytes <= 32 else 128
    fat = (inside - RESERVED + 0) // cluster * 4 // SECTOR + 1
    clusters = (inside - RESERVED - 2 * fat) // cluster
    return {"total": total, "inside": inside, "cluster": cluster, "fat": fat, "clusters": clusters,
            "data": FIRST + RESERVED + 2 * fat}


def _fresh(gigabytes: int, serial: int) -> dict[int, bytes]:
    """The sectors of an empty card that are not all zeros."""
    size = layout(gigabytes)
    partition = struct.pack("<B3sB3sII", 0, b"\xfe\xff\xff", 0x0C, b"\xfe\xff\xff", FIRST, size["inside"])
    table = bytes(446) + partition + bytes(48) + b"\x55\xaa"
    boot = (b"\xeb\x58\x90MSDOS5.0" + struct.pack("<HBHBHHBHHHII", SECTOR, size["cluster"], RESERVED, 2, 0, 0, 0xF8, 0, 63, 255, FIRST, size["inside"])
            + struct.pack("<IHHIHH12xBBBI", size["fat"], 0, 0, 2, 1, 6, 0x80, 0, 0x29, serial) + b"SIMULATOR  FAT32   ")
    boot += bytes(510 - len(boot)) + b"\x55\xaa"
    free = b"RRaA" + bytes(480) + struct.pack("<4sII12xI", b"rrAa", size["clusters"] - 1, 2, 0xAA550000)
    fat = struct.pack("<III", 0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF) + bytes(SECTOR - 12)
    label = b"SIMULATOR  \x08" + bytes(SECTOR - 12)
    start = FIRST + RESERVED
    return {0: table, FIRST: boot, FIRST + 1: free, FIRST + 6: boot, FIRST + 7: free, start: fat, start + size["fat"]: fat, size["data"]: label}


def _lock(file) -> None:
    """Take the file for this card alone. Another one, or another window, gets an OSError."""
    if sys.platform == "win32":
        import msvcrt
        file.seek(_LOCK_AT)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


class CardImage:
    """An open card. Reading beyond what was written gives zeros."""

    def __init__(self, folder: Path, name: str, gigabytes: int, *, make=False):
        self.sectors = layout(gigabytes)["total"]
        self.path = folder / file_name(name, gigabytes)
        self.full = False  # the drive has no room left for what the sketch wrote
        if not (make or folder.is_dir()):
            raise CardProblem(f"The folder {folder} is not there. Choose another one.")
        self._checked = 0  # the length up to which the drive had room
        try:
            folder.mkdir(parents=True, exist_ok=True)
            new = not self.path.exists()
            if new and shutil.disk_usage(folder).free < KEEP_FREE:
                raise CardProblem(f"The drive of {folder} is full. Make room or choose another one.")
            self._file = open(self.path, "x+b" if new else "r+b", buffering=0)
        except OSError as error:
            raise CardProblem(f"Its file cannot be used: {error.strerror or error}. Choose another folder.") from None
        try:
            _lock(self._file)
        except OSError:
            self._file.close()
            raise CardProblem("Another card module or window uses this card. Give it another name.") from None
        self.length = os.fstat(self._file.fileno()).st_size
        if not self.length:
            for number, content in _fresh(gigabytes, int.from_bytes(os.urandom(4), "little")).items():
                self.write(number, content)

    def read(self, number: int, count: int = 1) -> bytes:
        at, size = number * SECTOR, count * SECTOR
        if at >= self.length:
            return bytes(size)
        self._file.seek(at)
        return self._file.read(size).ljust(size, b"\0")

    def _has_room(self, end: int) -> bool:
        if end <= self._checked:
            return True
        try:
            grows = max(0, end - self.length)
            if shutil.disk_usage(self.path.parent).free < grows + KEEP_FREE:
                return False
        except OSError:
            return False
        self._checked = end + CHECK_EVERY
        return True

    def write(self, number: int, content: bytes) -> bool:
        """Whether the sectors are in the file now."""
        at = number * SECTOR
        end = at + len(content)
        if end > self.length:
            if not content.strip(b"\0"):
                return True  # it reads as zeros already
            if not self._has_room(end):
                self.full = True
                return False
        try:
            self._file.seek(at)
            self._file.write(content)
        except OSError:
            self.full = True
            return False
        self.length = max(self.length, end)
        return True

    def erase(self, first: int, last: int) -> bool:
        """Clear sectors. What was written goes, and the file does not grow."""
        end = min((last + 1) * SECTOR, self.length)
        for at in range(first * SECTOR, end, 1 << 20):
            size = min(1 << 20, end - at)
            self._file.seek(at)
            self._file.write(bytes(size))
        return True

    def close(self) -> None:
        self._file.close()

