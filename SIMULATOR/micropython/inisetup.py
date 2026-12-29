# The first start of an emulated board. MCU Simulator puts the files of the sketch into the unused end of the program's own
# partition (see sim/esp_python.py), and here they go from there into the board's file system.
import struct
import vfs
from os import mkdir
from esp32 import Partition
from flashbdev import bdev


def setup():
    vfs.VfsLfs2.mkfs(bdev)
    fs = vfs.VfsLfs2(bdev)
    vfs.mount(fs, "/")
    store = Partition.find(Partition.TYPE_APP)[0]
    at = store.info()[3] - 12

    def take(length):
        nonlocal at
        part = bytearray(length)
        store.readblocks(at // 4096, part, at % 4096)
        at += length
        return part

    magic, start, count = struct.unpack("<4sII", take(12))
    at = start
    for _ in range(count if magic == b"SIMF" else 0):
        name, size = struct.unpack("<HI", take(6))
        name = take(name).decode()
        for end in (place for place, letter in enumerate(name) if letter == "/"):
            try:
                mkdir(name[:end])
            except OSError:
                pass  # it is there already
        with open(name, "wb") as file:
            while size:
                part = take(min(size, 4096))
                file.write(part)
                size -= len(part)
    return fs
