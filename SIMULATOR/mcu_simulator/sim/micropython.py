"""What a board gets for a MicroPython sketch: the firmware that the Simulator ships for it, with the sketch's files."""

from __future__ import annotations

import zipfile
from pathlib import Path

from . import esp_python
from .arm import python_files
from .arm.core import FLASH_SIZE
from .firmware import FirmwareError, load_ihex

PREBUILT = Path(__file__).resolve().parents[2] / "prebuilt"
VERSIONS = {"microbit": "1.1.1"}  # the last release for the first micro:bit. The ESP32 boards have MCU Flasher's own
ESP_VERSION = "1.29.0"


def _firmware(archive: str, name: str) -> bytes:
    try:
        with zipfile.ZipFile(PREBUILT / archive) as files:
            return files.read(name)
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise FirmwareError(f"MicroPython is missing from the Simulator's folder ({archive}). Get the Simulator again.") from exc


def build(chip: str, files: dict[str, bytes]) -> bytes:
    """The flash of a ``chip`` (microbit, esp32, esp32s3 or esp32c3) that runs the files. main.py starts by itself."""
    try:
        if chip == "microbit":
            firmware = load_ihex(_firmware("microbit.zip", "micropython/microbit.hex").decode("ascii"), FLASH_SIZE)
            return bytes(python_files.add_files(firmware, files))
        return esp_python.add_files(_firmware("micropython.zip", f"{chip}.bin"), files)
    except (python_files.TooLarge, esp_python.TooLarge) as exc:
        raise FirmwareError(str(exc)) from exc
