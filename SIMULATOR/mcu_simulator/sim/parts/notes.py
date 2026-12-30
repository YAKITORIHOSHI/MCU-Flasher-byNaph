"""Words, pictures and drawings on the map, for whoever reads the circuit. No current ever reaches them."""

from __future__ import annotations

import re
from functools import lru_cache
from math import ceil, floor
from typing import NamedTuple

from .base import CATALOG, Part, PropDef

GRID = 15  # a drawing starts on a line of the map's grid, so that it stays where it was drawn


class TextPart(Part):
    KIND = "text"
    LABEL = "Text"
    ONLY_WORDS = True
    SIZE = (60, 30)  # until the map has measured the words
    LIVE = "text", "size", "color", "background"
    text = PropDef("note", "Text", "Text")
    size = PropDef("int", 18, "Size", minimum=8, maximum=96, step=1)
    color = PropDef("choice", "automatic", "Color",
                    choices=["automatic", "black", "white", "grey", "red", "orange", "green", "blue", "purple"])
    background = PropDef("choice", "none", "Background", choices=["none", "yellow", "blue", "green", "pink", "grey"])

    def prop_defs(self):
        """The words first, and then how they look."""
        found = super().prop_defs()
        return {name: found[name] for name in self.LIVE}

    def state(self):
        return dict(self.props)


class ImagePart(Part):
    """A picture that a person copied somewhere and pasted on the map. Its height follows from its width."""
    KIND = "image"
    LABEL = "Image"
    ONLY_WORDS = True
    LIVE = "width",
    picture = PropDef("data", "", "Picture")  # "640x480 " and then the file in base64
    width = PropDef("int", 240, "Width", minimum=20, maximum=4000, step=10)

    @property
    def SIZE(self):
        wide, high = pixels(self.props["picture"]) or (8, 5)
        return self.props["width"], max(1, round(self.props["width"] * high / wide))

    def state(self):
        return dict(self.props)


def pixels(picture: str) -> tuple[int, int] | None:
    """The size that a picture's text starts with, or None without one."""
    found = re.match(r"([1-9]\d{0,4})x([1-9]\d{0,4}) ", picture)
    return (int(found[1]), int(found[2])) if found else None


class Stroke(NamedTuple):
    tool: str  # pen, pencil, marker or eraser
    color: str
    wide: float
    points: tuple

    @property
    def box(self) -> tuple:
        """Left, top, right and bottom of what it covers."""
        half, (across, down) = self.wide / 2, zip(*self.points)
        return min(across) - half, min(down) - half, max(across) + half, max(down) + half

    def line(self, right=0, down=0) -> str:
        """The stroke as one line of a drawing's text, moved by this much."""
        return f"{self.tool} {self.color} {self.wide:g}" + "".join(f" {round(x + right, 1):g} {round(y + down, 1):g}" for x, y in self.points)


NUMBER = r"-?\d{1,6}(?:\.\d+)?"
STROKE = re.compile(rf"(pen|pencil|marker|eraser) (#[0-9a-f]{{6}}) (\d{{1,3}}(?:\.\d+)?)((?: {NUMBER} {NUMBER})+)")


@lru_cache(maxsize=4096)
def _stroke(line: str) -> Stroke | None:
    if (found := STROKE.fullmatch(line)) is None or not float(found[3]):
        return None
    numbers = iter(map(float, found[4].split()))
    return Stroke(found[1], found[2], float(found[3]), tuple(zip(numbers, numbers)))


def strokes(ink: str) -> list[Stroke]:
    """What a drawing consists of, from the first stroke to the last. An eraser takes away what was there before it."""
    return [stroke for line in ink.split("\n") if (stroke := _stroke(line)) is not None]


def settled(ink: str) -> tuple[str, tuple[int, int]]:
    """The drawing with its corner at the origin, and where that corner was."""
    found = strokes(ink)
    boxes = [stroke.box for stroke in found if stroke.tool != "eraser"]
    if not boxes:
        return "", (0, 0)
    left, top = (GRID * floor(min(box[side] for box in boxes) / GRID) for side in (0, 1))
    return "\n".join(stroke.line(-left, -top) for stroke in found), (left, top)


@lru_cache(maxsize=256)
def _extent(ink: str) -> tuple[int, int]:
    boxes = [stroke.box for stroke in strokes(ink) if stroke.tool != "eraser"]
    return (max(1, ceil(max(box[2] for box in boxes))), max(1, ceil(max(box[3] for box in boxes)))) if boxes else (90, 60)


class DrawingPart(Part):
    """What a person drew on the map with the pen, the pencil, the marker and the eraser of `gui/drawing_tools.py`."""
    KIND = "drawing"
    LABEL = "Drawing"
    ONLY_WORDS = True
    ink = PropDef("data", "", "Strokes")

    @property
    def SIZE(self):
        return _extent(self.props["ink"])

    def state(self):
        return dict(self.props)


CATALOG.update((part.KIND, part) for part in (TextPart, ImagePart, DrawingPart))
