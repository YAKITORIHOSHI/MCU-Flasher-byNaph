"""A Web Bundle's data/ folder as a LittleFS image, written in the same esptool session as the firmware.

The ESP32 fast upload writes bootloader, partitions, boot_app0 and firmware with one esptool call; the
image joins that call at the filesystem partition of the partition table that was just built, so the
selected partition scheme decides where it goes. Owner report, December 16: the board answered
"Web Bundle index.html is missing." because the fast path never wrote data/.
"""
from __future__ import annotations

import os
import struct
import subprocess
import sys
from pathlib import Path

_ENTRY = struct.Struct("<HBBII16sI")
_MAGIC = 0x50AA
_DATA = 0x01
_FILESYSTEMS = {0x82: "SPIFFS", 0x83: "LittleFS"}  # Arduino's LittleFS mounts the spiffs subtype.
# ESP32 Arduino's LittleFS geometry, the same values PlatformIO passes to mklittlefs.
_PAGE, _BLOCK = 256, 4096


class WebBundleError(RuntimeError):
    """The Web Bundle cannot go to the board; the message says why in plain words."""


def filesystem_partition(table: bytes) -> tuple[int, int, str] | None:
    """(offset, size, name) of the partition table's filesystem partition, or None."""
    for start in range(0, len(table) - _ENTRY.size + 1, _ENTRY.size):
        magic, kind, subtype, offset, size, name, _flags = _ENTRY.unpack_from(table, start)
        if magic != _MAGIC:
            break  # 0xEBEB starts the checksum row, 0xFFFF the erased rest.
        if kind == _DATA and subtype in _FILESYSTEMS and size:
            return offset, size, name.split(b"\0", 1)[0].decode("ascii", "replace") or "spiffs"
    return None


def web_files(folder: Path) -> list[Path]:
    return sorted(path for path in Path(folder).rglob("*") if path.is_file())


def find_mklittlefs(core_dir: str | os.PathLike | None) -> Path | None:
    """PlatformIO's tool-mklittlefs, which Bootstrap installs with the ESP32 platform."""
    name = "mklittlefs.exe" if sys.platform == "win32" else "mklittlefs"
    roots = [Path(core_dir) / "packages"] if core_dir else []
    for root in roots:
        if not root.is_dir():
            continue
        for folder in sorted(root.glob("tool-mklittlefs*"), reverse=True):
            tool = folder / name
            if tool.is_file():
                return tool
    return None


def build_image(folder: Path, size: int, image: Path, tool: Path, **popen) -> None:
    """mklittlefs -c data -p 256 -b 4096 -s <partition size> image; WebBundleError on failure."""
    image.parent.mkdir(parents=True, exist_ok=True)
    try:
        image.unlink()
    except FileNotFoundError:
        pass
    command = [str(tool), "-c", str(folder), "-p", str(_PAGE), "-b", str(_BLOCK), "-s", str(size), str(image)]
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", timeout=120, **popen)
    except (OSError, subprocess.SubprocessError) as error:
        raise WebBundleError(f"mklittlefs could not run: {error}") from None
    if result.returncode != 0 or not image.is_file():
        detail = " ".join((result.stdout or "").split())[-240:]
        if "too big" in detail.lower() or "no space" in detail.lower() or "error adding file" in detail.lower():
            raise WebBundleError(f"data/ does not fit in the {size // 1024} KB filesystem partition. "
                                 "Pick a partition scheme with a bigger SPIFFS/LittleFS part, or make data/ smaller.")
        raise WebBundleError(f"mklittlefs exited with code {result.returncode}: {detail or 'no output'}")


def prepare(folder: Path, partitions_bin: Path, core_dir, image: Path, **popen) -> dict:
    """Build data/ for the scheme in partitions.bin: {"offset", "size", "name", "image", "files", "bytes"}."""
    files = web_files(folder)
    if not files:
        raise WebBundleError("data/ has no files to send.")
    try:
        table = Path(partitions_bin).read_bytes()
    except OSError:
        raise WebBundleError("The build has no partition table, so the filesystem address is unknown. "
                             "Compile again.") from None
    found = filesystem_partition(table)
    if found is None:
        raise WebBundleError("The selected partition scheme has no SPIFFS/LittleFS partition, so data/ has "
                             "nowhere to go. Pick a scheme with SPIFFS in Controls, then Upload again.")
    offset, size, name = found
    tool = find_mklittlefs(core_dir)
    if tool is None:
        raise WebBundleError("The LittleFS tool (tool-mklittlefs) is not installed. Run Bootstrap to repair "
                             "the ESP32 tools.")
    build_image(folder, size, image, tool, **popen)
    return {"offset": offset, "size": size, "name": name, "image": str(image), "files": len(files),
            "bytes": sum(path.stat().st_size for path in files)}
