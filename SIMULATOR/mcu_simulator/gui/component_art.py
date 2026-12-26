"""The drawings of resistors, diodes and capacitors. They carry what a real one has printed on it, and its size.

Each picture is a file of the parts folder with places such as {volts} to fill in. A function here gives its finished text,
and `gui/canvas_items.py` turns that into a picture and keeps it.
"""

from functools import lru_cache
from math import floor, log10
from pathlib import Path

ART = Path(__file__).resolve().parents[3] / "src" / "assets" / "simulator_models" / "COMPONENTS"
RESISTOR_SIZES = .125, .25, .5, 1, 2, 3, 4  # watts. More than that is a block of ceramic
DIODES = {"diode": "1n4007", "diode-signal": "1n4148", "diode-schottky": "1n5819", "diode-zener": "zener", "diode-tvs": "tvs"}


@lru_cache(maxsize=64)
def _template(name: str) -> str:
    return (ART / f"{name}.svg").read_text(encoding="utf-8")


def _filled(name: str, **places) -> str:
    text = _template(name)
    for place, value in places.items():
        text = text.replace(f"{{{place}}}", str(value))
    return text


@lru_cache(maxsize=128)
def resistor(watts: float, bands: tuple[str, ...], ohms: str) -> str:
    size = next((size for size in RESISTOR_SIZES if watts <= size), None)
    if size is not None:
        return _filled(f"RESISTORS/{size:g}W-{len(bands)}-bands", **{f"band{at}": band for at, band in enumerate(bands, 1)})
    room = lambda text: min(76, round(640 / len(text)))
    power, value = f"{watts:g}W", ohms.replace(" ", "")
    return _filled("RESISTORS/ceramic-block", watts=power, ohms=value, wattssize=room(power), ohmssize=room(value))


def _volts_code(volts: float) -> str:
    """5.1 V as diodes have it printed: 5V1."""
    whole, _, rest = f"{volts:g}".partition(".")
    return f"{whole}V{rest}"


@lru_cache(maxsize=64)
def diode(kind: str, volts: float | None = None) -> str:
    return _filled(f"DIODES/{DIODES[kind]}", volts="" if volts is None else _volts_code(volts))


def capacitor_code(farads: float) -> str:
    """Two digits and the number of zeros, in picofarads: 104 is 100 nF."""
    pico = farads * 1e12
    if pico < 9.95:
        return f"{pico:.2g}".replace(".", "R")
    zeros = floor(log10(pico)) - 1
    digits = round(pico / 10 ** zeros)
    return f"10{zeros + 1}" if digits == 100 else f"{digits}{zeros}"


@lru_cache(maxsize=128)
def capacitor(name: str, value: str, volts: str, room: int) -> str:
    """``room`` is how many characters of the value fit in full size."""
    return _filled(f"CAPACITORS/{name}", value=value, volts=volts, scale=f"{min(1.0, room / len(value)):.2f}")
