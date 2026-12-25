"""The drawings of resistors, diodes and capacitors. They carry what a real one has printed on it, and its size.

Each function gives the text of an SVG with ten units to a unit of the map. `gui/canvas_items.py` turns it into a picture
and keeps that.
"""

from functools import lru_cache
from math import floor, log10
from pathlib import Path

ART = Path(__file__).resolve().parents[3] / "src" / "assets" / "simulator_models" / "COMPONENTS" / "CAPACITORS"
FONT = 'font-family="Montserrat, Arial, sans-serif" font-weight="600" text-anchor="middle"'

# Light from above on a round body, laid over its colours and bands.
SHADE = ('<linearGradient id="shade" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".12"/>'
         '<stop offset=".2" stop-color="#fff" stop-opacity=".5"/><stop offset=".45" stop-color="#fff" stop-opacity="0"/>'
         '<stop offset=".62" stop-color="#000" stop-opacity=".04"/><stop offset="1" stop-color="#000" stop-opacity=".5"/></linearGradient>')
LEAD = ('<linearGradient id="lead" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#8b949b"/>'
        '<stop offset=".35" stop-color="#f1f4f6"/><stop offset="1" stop-color="#6d767d"/></linearGradient>')

# Up to this many watts: the length and thickness of the body. More than that is a block of ceramic.
RESISTORS = ((.125, 240, 84), (.25, 310, 112), (.5, 350, 132), (1, 390, 150), (2, 420, 166), (3, 440, 180), (4.9, 460, 194))
CARBON, METAL_FILM, METAL_OXIDE = ("#e6cda3", "#8a6b3f"), ("#6fb1d6", "#24546f"), ("#7d9298", "#3c4a4f")


def _axial(body: str, defs: str = "") -> str:
    """A part that lies between its two leads."""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 200"><defs>{LEAD}{SHADE}{defs}</defs>'
            f'<rect x="0" y="88" width="600" height="24" rx="10" fill="url(#lead)"/>{body}</svg>')


@lru_cache(maxsize=128)
def resistor(watts: float, bands: tuple[str, ...], ohms: str) -> str:
    size = next((size for size in RESISTORS if watts <= size[0]), None)
    if size is None:
        lines = f"{watts:g}W", ohms.replace(" ", "")
        text = "".join(f'<text x="300" y="{y}" font-size="{min(76, round(640 / len(line)))}" {FONT} fill="#2a2e31">{line}</text>'
                       for y, line in zip((82, 158), lines))
        return _axial('<rect x="50" y="3" width="500" height="194" rx="14" fill="#cfcabd" stroke="#8d887b" stroke-width="5"/>'
                      '<rect x="62" y="10" width="476" height="164" rx="10" fill="#f4f1e8"/>'
                      '<rect x="72" y="16" width="456" height="10" rx="5" fill="#fff"/>' + text)
    _, length, thick = size
    color, edge = METAL_OXIDE if watts >= 1 else METAL_FILM if len(bands) > 4 else CARBON
    left, top, waist = 300 - length / 2, 100 - thick / 2, thick * (.05 if watts >= 1 else .11)
    x = lambda share: round(left + share * length, 1)
    low = top + thick
    # A cap at each end and a narrower middle.
    shape = (f"M{x(0)} 100C{x(0)} {top + .12 * thick} {x(.03)} {top} {x(.08)} {top}H{x(.19)}C{x(.24)} {top} {x(.24)} {top + waist} {x(.3)} {top + waist}"
             f"H{x(.7)}C{x(.76)} {top + waist} {x(.76)} {top} {x(.81)} {top}H{x(.92)}C{x(.97)} {top} {x(1)} {top + .12 * thick} {x(1)} 100"
             f"C{x(1)} {low - .12 * thick} {x(.97)} {low} {x(.92)} {low}H{x(.81)}C{x(.76)} {low} {x(.76)} {low - waist} {x(.7)} {low - waist}"
             f"H{x(.3)}C{x(.24)} {low - waist} {x(.24)} {low} {x(.19)} {low}H{x(.08)}C{x(.03)} {low} {x(0)} {low - .12 * thick} {x(0)} 100Z")
    spots = (.09, .33, .52, .82) if len(bands) == 4 else (.09, .3, .435, .57, .82)
    wide = .09 if len(bands) == 4 else .08
    painted = ""
    for spot, band in zip(spots, bands):
        inset = 0 if spot in (.09, .82) else waist
        painted += f'<rect x="{x(spot)}" y="{top + inset}" width="{wide * length:.1f}" height="{thick - 2 * inset}" fill="{band}" stroke="#000" stroke-width="3" stroke-opacity=".3"/>'
    return _axial(f'<path d="{shape}" fill="{color}"/>{painted}<path d="{shape}" fill="url(#shade)" stroke="{edge}" stroke-width="5"/>')


def _volts_code(volts: float) -> str:
    """5.1 V as diodes have it printed: 5V1."""
    whole, _, rest = f"{volts:g}".partition(".")
    return f"{whole}V{rest}"


@lru_cache(maxsize=64)
def diode(kind: str, volts: float | None = None) -> str:
    if kind in ("diode-signal", "diode-zener"):  # glass, through which the metal at both ends shows
        zener = kind == "diode-zener"
        length, thick = (250, 124) if zener else (200, 96)
        glass, dark = ("#e8553b", "#7c1d10") if zener else ("#f0913f", "#8a3d0c")
        left, top = 300 - length / 2, 100 - thick / 2
        body = (f'<rect x="{left}" y="{top}" width="{length}" height="{thick}" rx="{thick * .42:.0f}" fill="{glass}" opacity=".92"/>'
                f'<rect x="{left + 8}" y="{top + .3 * thick:.0f}" width="{.36 * length:.0f}" height="{.4 * thick:.0f}" rx="8" fill="{dark}" opacity=".55"/>'
                f'<rect x="{left + .58 * length:.0f}" y="{top + .3 * thick:.0f}" width="{.42 * length - 8:.0f}" height="{.4 * thick:.0f}" rx="8" fill="{dark}" opacity=".55"/>'
                f'<rect x="{left + .7 * length:.0f}" y="{top + 1}" width="{.13 * length:.0f}" height="{thick - 2}" fill="#15171a"/>'
                f'<rect x="{left}" y="{top}" width="{length}" height="{thick}" rx="{thick * .42:.0f}" fill="url(#shade)" stroke="{dark}" stroke-width="5"/>'
                f'<rect x="{left + .14 * length:.0f}" y="{top + .12 * thick:.0f}" width="{.5 * length:.0f}" height="{.12 * thick:.0f}" rx="6" fill="#fff" opacity=".6"/>')
        if zener:
            body += f'<text x="{left + .38 * length:.0f}" y="119" font-size="50" {FONT} fill="#fff">{_volts_code(volts)}</text>'
        return _axial(body)
    # Black plastic. The band marks the cathode, and a TVS diode that works both ways has none.
    both = kind == "diode-tvs"
    length, thick = (360, 188) if both else (310, 146)
    left, top = 300 - length / 2, 100 - thick / 2
    defs = ('<linearGradient id="case" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#3a3e43"/><stop offset=".16" stop-color="#7b8188"/>'
            '<stop offset=".34" stop-color="#3b3f44"/><stop offset=".7" stop-color="#1e2023"/><stop offset="1" stop-color="#0b0c0d"/></linearGradient>'
            '<linearGradient id="band" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#b9c1c8"/><stop offset=".18" stop-color="#fff"/>'
            '<stop offset=".5" stop-color="#d5dbe0"/><stop offset="1" stop-color="#6b737a"/></linearGradient>')
    body = f'<rect x="{left}" y="{top}" width="{length}" height="{thick}" rx="22" fill="url(#case)" stroke="#060708" stroke-width="5"/>'
    if both:
        lines, middle = (("P6KE", 92), (f"{_volts_code(volts)}CA", 148)), 300
    else:
        body += f'<rect x="{left + .8 * length:.0f}" y="{top + 2}" width="{.1 * length:.0f}" height="{thick - 4}" fill="url(#band)"/>'
        lines, middle = (({"diode-schottky": "1N5819"}.get(kind, "1N4007"), 122),), left + .41 * length
    return _axial(body + "".join(f'<text x="{middle:.0f}" y="{y}" font-size="54" {FONT} fill="#dfe4e8">{line}</text>'
                                 for line, y in lines), defs)


def capacitor_code(farads: float) -> str:
    """Two digits and the number of zeros, in picofarads: 104 is 100 nF."""
    pico = farads * 1e12
    if pico < 9.95:
        return f"{pico:.2g}".replace(".", "R")
    zeros = floor(log10(pico)) - 1
    digits = round(pico / 10 ** zeros)
    return f"10{zeros + 1}" if digits == 100 else f"{digits}{zeros}"


@lru_cache(maxsize=16)
def _capacitor_art(name: str) -> str:
    return (ART / f"{name}.svg").read_text(encoding="utf-8")


@lru_cache(maxsize=128)
def capacitor(name: str, value: str, volts: str, room: int) -> str:
    """``room`` is how many characters of the value fit in full size."""
    return (_capacitor_art(name).replace("{value}", value).replace("{volts}", volts)
            .replace("{scale}", f"{min(1.0, room / len(value)):.2f}"))
