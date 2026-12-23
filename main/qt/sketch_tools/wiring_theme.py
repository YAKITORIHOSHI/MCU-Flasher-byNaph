"""Translate MCU Flasher inks into native and web drawing colors."""
from main.core.log_colors import themed_log_colors
from main.core.theme import get_palette, is_light_theme


# One color per signal wire, in turn, on dark and on light paper. Purple stays the ground's alone.
_WIRES = (("#5ccc6e", "#61afef", "#ff8a54", "#4fd1c5", "#f05b9c", "#e8b83a"),
          ("#1a7f37", "#0969da", "#bc4c00", "#0a7582", "#bf3989", "#855a00"))


def drawing_theme(mode):
    palette = get_palette(mode)
    inks = themed_log_colors(mode, background=palette["BG_MID"])
    return {
        "mode": mode,
        "scheme": "light" if mode == "light" else "dark",
        "paper": palette["BG_DARKEST"],
        "surface": palette["BG_DARK"],
        "body": palette["BG_MID"],
        "shade": palette["BG_LIGHT"],
        "edge": palette["BORDER"],
        "ink": palette["TEXT"],
        "muted": palette["TEXT_DIM"],
        "accent": inks["system"],
        "positive": inks["success"],
        "ground": inks["purple"],
        "amber": inks["warning"],
        "terminal": inks["info"],
        "wires": _WIRES[is_light_theme(mode)],
    }
