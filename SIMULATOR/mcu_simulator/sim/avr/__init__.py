"""AVR core package (ATmega328P first)."""

from pathlib import Path

from ..native import core_path, prefer_fast


def native_core_path() -> Path:
    return core_path(Path(__file__).resolve().parent)


prefer_fast(__name__, __path__)
