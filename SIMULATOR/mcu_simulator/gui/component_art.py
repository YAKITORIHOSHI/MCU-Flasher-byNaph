"""The drawings of resistors, diodes, capacitors, inductors and transformers. They carry what a real one has printed on it, and its size.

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


# Three shades of the label, three of the tip, the writing, and the plus on the tip.
CELL_COLORS = {"alkaline": ("#9a5122", "#ec9f5c", "#8a4519", "#14171a", "#3f464c", "#0f1214", "#2a1407", "#f0a765"),
               "zinc-carbon": ("#8a1c1a", "#dc4a42", "#7f1816", "#23282c", "#59626a", "#1b1f22", "#fff3f0", "#ffffff"),
               "NiMH": ("#1b6538", "#41b06d", "#185a32", "#aab4b9", "#f6f8f9", "#9ba6ab", "#f1fff6", "#1b6538"),
               "lithium": ("#27569c", "#6ea5ea", "#234d8c", "#9aa4aa", "#eef1f3", "#8b959b", "#f3f8ff", "#1f4a86"),
               "NiCd": ("#96690f", "#eabb42", "#865c0b", "", "", "", "#2e2103", ""),
               "Li-ion": ("#513899", "#9d84ea", "#48318b", "", "", "", "#f6f2ff", ""),
               "LiFePO4": ("#126a70", "#43c0c4", "#0f5d62", "", "", "", "#effdfd", "")}
# Three shades of the metal and the writing on it.
COIN_COLORS = {"LIR2032": ("#f8f5ff", "#ddd6f2", "#a79fc4", "#513899"), "LR44": ("#fffaf0", "#eadcc4", "#b8a585", "#7a4015"),
               "SR44": ("#ffffff", "#eceff1", "#b9c0c5", "#3f474e")}
LITHIUM_COIN = "#fdfefe", "#dfe4e7", "#a7afb5", "#27569c"


def _left(charged: int, full: str, plain: str) -> dict:
    """What a battery prints on its last line: ``full`` when it is new, and else the percent that is left, in the color of a warning."""
    return {"left": full if charged >= 100 else f"{charged} %",
            "tell": "#ff6b5e" if charged <= 5 else "#ffb84d" if charged <= 20 else plain}


@lru_cache(maxsize=32)
def battery_case(size: str, cells: int, on: bool, parallel: bool = False, chemistry: str = "alkaline", volts: float = 1.5, charged: int = 100) -> str:
    """In series the cells lie the other way around by turns, as the springs in a real one do. In parallel all point the same way,
    and a strip of metal joins them at each end."""
    each, half, foot = {"AA": (90, "41 135", 303), "AAA": (70, "31 120", 273)}[size]  # a cell's room, its middle, and the strip below it
    wide = 10 + each * cells
    turn = "" if parallel else f' transform="rotate(180 {half})"'
    turned = "".join(f'<g transform="translate({9 + each * at} 36)"><use href="#cell"{turn if at % 2 else ""}/></g>' for at in range(cells))
    turned += "".join(f'<rect x="30" y="{y}" width="{wide - 60}" height="5" rx="1.5" fill="#d9dee1" stroke="#7b858c" stroke-width=".6"/>' for y in (36, foot)) if parallel else ""
    paint = dict(zip(("a", "b", "c", "d", "e", "f", "ink", "plus"), CELL_COLORS[chemistry]))
    left = _left(charged, "", "#c3cbd0")
    return _filled(f"BATTERIES/{size.lower()}", **paint, volts=f"{volts:g}", type=chemistry.upper() if chemistry.islower() else chemistry,
                   left=left["left"] and f" · {left['left']}", tell=left["tell"], wide=wide, case=f"{wide - 1.6:g}", bay=wide - 10, shine=wide - 5, middle=wide // 2, cells=turned, count=cells,
                   knob=1.5 if on else -18.5, key="#58c777" if on else "#9aa4aa", onink="#ffffff" if on else "#7e888e", offink="#7e888e" if on else "#ffffff")


@lru_cache(maxsize=32)
def nine_volt(chemistry: str, volts: float, amp_hours: float, charged: int = 100) -> str:
    a, b, c, *_, ink, _ = CELL_COLORS[chemistry]
    kind = chemistry.upper() if chemistry.islower() else chemistry
    return _filled("BATTERIES/9v", a=a, b=b, c=c, ink=ink, volts=f"{volts:g}", large=42 if volts == 9 else 30, type=kind,
                   small=min(12.5, round(125 / len(kind), 1)), **_left(charged, f"{amp_hours * 1000:g} mAh", "#a9b3b9"))


@lru_cache(maxsize=32)
def coin_cell(name: str, size: tuple[int, int], volts: float, amp_hours: float, charged: int = 100) -> str:
    """The cell and its holder in the same scale as the other coin cells. Its legs are always 30 apart."""
    (wide, high), (a, b, c, ink) = size, COIN_COLORS.get(name, LITHIUM_COIN)
    middle, foot, radius = wide // 2, high - 16, (high - 36) / 2
    left = _left(charged, f"{amp_hours * 1000:g} mAh", ink)
    if 5 < charged <= 20:
        left["tell"] = "#b45f06"  # the yellow of a warning cannot be read on metal
    return _filled("BATTERIES/coin", wide=wide, high=high, middle=middle, center=f"{radius + 10:g}", radius=f"{radius:g}", scale=f"{radius / 47:.3f}",
                   rim=f"{radius + 15:g}", half=middle - 6, tall=f"{radius + 11:g}", right=wide - 6, inner=wide - 12, foot=foot, low=foot - 6, leg=high - 22,
                   plus=middle - 16.8, minus=middle + 13.2, clip=middle // 5, edge=middle // 5 + 4, sign=middle // 2 + 4, sign4=middle // 2,
                   a=a, b=b, c=c, ink=ink, type=name, large=24 if len(name) == 4 else 19 if len(name) == 6 else 17,
                   volts=f"{volts:g}", small=10.5, **left)


INDUCTOR_TURNS = {"air": (3, 5, 7, 9), "ring": (10, 14, 18, 22)}  # a coil has a picture for each number of turns


@lru_cache(maxsize=128)
def inductor(style: str, value: str, rating: str, bands: tuple[str, ...], amps: float, turns: int) -> str:
    """How it is made follows from its value, and the thickness of its wire from the current it is made for."""
    if style == "axial":
        return _filled("INDUCTORS/axial", **{f"band{at}": band for at, band in enumerate(bands, 1)})
    name = style
    room, most, space = {"drum": ((31, 28), (9, 6.5), 0), "ring": ((24, 22), (7.5, 6.5), 44), "iron": ((48, 46), (12, 8.5), 0)}.get(style, ((1, 1), (1, 1), 31))
    if style in INDUCTOR_TURNS:
        turns = min(INDUCTOR_TURNS[style], key=lambda number: abs(number - turns))
        name = f"{style}-{turns}-turns"
    wide = min(5.0, max(1.4, 2.2 * amps ** .35), space / turns)
    sizes = [f"{min(top, wide_enough / (.62 * len(text))):.1f}" for text, wide_enough, top in zip((value, rating), room, most)]
    return _filled(f"INDUCTORS/{name}", value=value, rating=rating, valuesize=sizes[0], ratingsize=sizes[1],
                   wide=f"{wide:.2f}", edge=f"{wide + 1:.2f}", shine=f"{wide * .3:.2f}")


@lru_cache(maxsize=64)
def transformer(core: str, value: str, rating: str, ends: tuple[int, ...], dots: tuple[int, ...]) -> str:
    """``ends`` are the heights of its secondary's leads, and ``dots`` those of the marks at the start of both windings."""
    sizes = [f"{min(most, 58 / (.62 * len(text))):.1f}" for text, most in ((value, 11), (rating, 9))]
    return _filled(f"TRANSFORMERS/{core}", value=value, rating=rating, valuesize=sizes[0], ratingsize=sizes[1],
                   ends="".join(f'<rect x="148" y="{y - 1.4:g}" width="24" height="2.8" rx="1.2"/>' for y in ends),
                   dots="".join(f'<circle cx="{x}" cy="{y}" r="3.4" fill="#fff" stroke="#22282c" stroke-width=".8"/>' for x, y in zip((34, 141), dots)))
