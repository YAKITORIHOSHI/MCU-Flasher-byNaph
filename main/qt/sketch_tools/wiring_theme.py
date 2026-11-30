"""Translate MCU Flasher inks into native and web drawing colors."""
from main.core.log_colors import themed_log_colors
from main.core.theme import get_palette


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
    }
