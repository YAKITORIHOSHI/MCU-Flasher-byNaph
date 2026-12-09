#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MCU Flasher by Naph — Modularized Architecture
"""
from __future__ import annotations

# A fresh installation is Frost White (Glass, frosted light) until a theme is chosen.
DEFAULT_THEME = "light"


class Theme:
    PALETTES = {
        "default": {
            "BG_DARKEST": "#101b2a",
            "BG_DARK": "#18283b",
            "BG_MID": "#20344b",
            "BG_LIGHT": "#2a415a",
            "BG_HOVER": "#324e69",
            "BORDER": "#425e79",
            "BORDER_LIT": "#80d9ce",
            "TEXT": "#e3edf6",
            "TEXT_DIM": "#adc0d3",
            "TEXT_BRIGHT": "#f6fbff",
            "CYAN": "#80d9ce",
            "CYAN_DIM": "#326b73",
            "GREEN": "#5ccc6e",
            "GREEN_DIM": "#2d6636",
            "YELLOW": "#e8b83a",
            "YELLOW_DIM": "#7a6020",
            "RED": "#f05050",
            "RED_DIM": "#7a2828",
            "MAGENTA": "#c678dd",
            "PURPLE": "#b388ff",
            "PURPLE_DIM": "#9d7cc4",
            "BLUE": "#61afef",
            "ORANGE": "#d19a66",
            "BTN_COMPILE": "#284a55",
            "BTN_COMPILE_H": "#356372",
            "BTN_UPLOAD": "#256b72",
            "BTN_UPLOAD_H": "#327e87",
            "BTN_FULL": "#273e55",
            "BTN_FULL_H": "#36546f",
            "BTN_MONITOR": "#294c57",
            "BTN_MONITOR_H": "#366674",
            "BTN_STOP": "#693745",
            "BTN_STOP_H": "#864553",
            "BTN_CLEAR": "#273e55",
            "BTN_CLEAR_H": "#36546f",
            "BTN_DIM": "#24384c",
            "BTN_DIM_H": "#324e69",
            "BTN_DANGER": "#7a2828",
            "BTN_DANGER_H": "#a03030",
        },
        "light": {
            "BG_DARKEST": "#f1f7fc",
            "BG_DARK": "#e8f0f7",
            "BG_MID": "#f8fcff",
            "BG_LIGHT": "#dce9f3",
            "BG_HOVER": "#d1e4ee",
            "BORDER": "#a6becf",
            "BORDER_LIT": "#0969da",
            "TEXT": "#24292f",
            "TEXT_DIM": "#57606a",
            "TEXT_BRIGHT": "#1f2328",
            "CYAN": "#0969da",
            "CYAN_DIM": "#0550ae",
            "GREEN": "#1a7f37",
            "GREEN_DIM": "#116329",
            "YELLOW": "#9a6700",
            "YELLOW_DIM": "#7d4e00",
            "RED": "#cf222e",
            "RED_DIM": "#a40e26",
            "MAGENTA": "#8250df",
            "PURPLE": "#6639ba",
            "PURPLE_DIM": "#542c9f",
            "BLUE": "#0969da",
            "ORANGE": "#bc4c00",
            "BTN_COMPILE": "#1f883d",
            "BTN_COMPILE_H": "#1a7f37",
            "BTN_UPLOAD": "#0969da",
            "BTN_UPLOAD_H": "#0858b8",
            "BTN_FULL": "#0969da",
            "BTN_FULL_H": "#0858b8",
            "BTN_MONITOR": "#0e8a7e",
            "BTN_MONITOR_H": "#0b7066",
            "BTN_STOP": "#cf222e",
            "BTN_STOP_H": "#b61c27",
            "BTN_CLEAR": "#eef1f4",
            "BTN_CLEAR_H": "#e1e4e8",
            "BTN_DIM": "#eef1f4",
            "BTN_DIM_H": "#e1e4e8",
            "BTN_DANGER": "#cf222e",
            "BTN_DANGER_H": "#b61c27",
        },
        "solarized_dark": {
            "BG_DARKEST": "#001b22",
            "BG_DARK": "#002b36",
            "BG_MID": "#073642",
            "BG_LIGHT": "#0d4a59",
            "BG_HOVER": "#115d70",
            "BORDER": "#166b80",
            "BORDER_LIT": "#2aa198",
            "TEXT": "#ffffff",
            "TEXT_DIM": "#d0e4e8",
            "TEXT_BRIGHT": "#ffffff",
            "CYAN": "#2aa198",
            "CYAN_DIM": "#208078",
            "GREEN": "#859900",
            "GREEN_DIM": "#586600",
            "YELLOW": "#b58900",
            "YELLOW_DIM": "#7a5d00",
            "RED": "#dc322f",
            "RED_DIM": "#93201e",
            "MAGENTA": "#d33682",
            "PURPLE": "#6c71c4",
            "PURPLE_DIM": "#4d5196",
            "BLUE": "#268bd2",
            "ORANGE": "#cb4b16",
            "BTN_COMPILE": "#586600",
            "BTN_COMPILE_H": "#859900",
            "BTN_UPLOAD": "#6c71c4",
            "BTN_UPLOAD_H": "#8389db",
            "BTN_FULL": "#268bd2",
            "BTN_FULL_H": "#3a9de0",
            "BTN_MONITOR": "#2aa198",
            "BTN_MONITOR_H": "#38b8ae",
            "BTN_STOP": "#dc322f",
            "BTN_STOP_H": "#e84a47",
            "BTN_CLEAR": "#0a4554",
            "BTN_CLEAR_H": "#115d70",
            "BTN_DIM": "#073642",
            "BTN_DIM_H": "#0d4a59",
            "BTN_DANGER": "#93201e",
            "BTN_DANGER_H": "#dc322f",
        }
    }

    # Initial default values
    BG_DARKEST  = "#0a0e14"
    BG_DARK     = "#10151c"
    BG_MID      = "#161d27"
    BG_LIGHT    = "#1c2532"
    BG_HOVER    = "#243040"
    BORDER      = "#2a3545"
    BORDER_LIT  = "#3d5068"

    TEXT        = "#c8d2dc"
    TEXT_DIM    = "#6b7d94"
    TEXT_BRIGHT = "#e8edf3"

    CYAN        = "#39c5bb"
    CYAN_DIM    = "#1f7872"
    GREEN       = "#5ccc6e"
    GREEN_DIM   = "#2d6636"
    YELLOW      = "#e8b83a"
    YELLOW_DIM  = "#7a6020"
    RED         = "#f05050"
    RED_DIM     = "#7a2828"
    MAGENTA     = "#c678dd"
    PURPLE      = "#b388ff"
    PURPLE_DIM  = "#9d7cc4"
    BLUE        = "#61afef"
    ORANGE      = "#d19a66"

    BTN_COMPILE   = "#2d7d46"
    BTN_COMPILE_H = "#38a058"
    BTN_UPLOAD    = "#8244a0"
    BTN_UPLOAD_H  = "#a05cc0"
    BTN_FULL      = "#2077b0"
    BTN_FULL_H    = "#2899dd"
    BTN_MONITOR   = "#1a7a70"
    BTN_MONITOR_H = "#22a090"
    BTN_STOP      = "#a03030"
    BTN_STOP_H    = "#cc4444"
    BTN_CLEAR     = "#3a4555"
    BTN_CLEAR_H   = "#4a5a70"
    BTN_DIM       = "#2a3342"
    BTN_DIM_H     = "#3a4555"
    BTN_DANGER    = "#7a2828"
    BTN_DANGER_H  = "#a03030"

    active_theme = DEFAULT_THEME

    @classmethod
    def apply_theme(cls, mode: str = DEFAULT_THEME) -> str:
        mode_key = (mode or DEFAULT_THEME).lower().strip()
        if mode_key in ("solarized", "solarize", "solarized_dark", "solarize_dark", "solarized-dark"):
            mode_key = "solarized_dark"
        elif mode_key in ("light", "clean"):
            mode_key = "light"
        elif mode_key not in cls.PALETTES:
            mode_key = DEFAULT_THEME
        palette = cls.PALETTES[mode_key]
        for key, val in palette.items():
            setattr(cls, key, val)
        cls.active_theme = mode_key
        return mode_key


Theme.apply_theme(DEFAULT_THEME)


def _palette_key(theme_mode: str) -> str:
    # No theme or an unknown one is the app's default (Frost White), never a guess at dark.
    mode_key = str(theme_mode or DEFAULT_THEME).lower().strip()
    if mode_key in ("solarized", "solarize", "solarized_dark", "solarize_dark", "solarized-dark"):
        return "solarized_dark"
    if mode_key in ("light", "clean"):
        return "light"
    if mode_key == "dark":
        return "default"
    return mode_key if mode_key in Theme.PALETTES else DEFAULT_THEME


def is_light_theme(theme_mode: str) -> bool:
    return _palette_key(theme_mode) == "light"


def get_palette(theme_mode: str = "default") -> dict[str, str]:
    """Return a copy of the requested palette without importing a UI framework."""
    return dict(Theme.PALETTES[_palette_key(theme_mode)])


# The hardest place for text on each glass surface, anywhere the scene can land: the brightest
# point in a dark theme and the darkest in the light one. Inks are chosen against these, and
# direct/verify_glass.py recomputes them from the real images and each theme's glass tint.
_GLASS_WORST = {
    "default": {"sheet": "#455f7a", "reading": "#223245", "well": "#26374b"},
    "light": {"sheet": "#c4d6e5", "reading": "#edf2f7", "well": "#f0f5f8"},
    "solarized_dark": {"sheet": "#2f656b", "reading": "#10343a", "well": "#133940"},
}


def glass_worst(theme_mode: str = "default") -> dict[str, str]:
    return dict(_GLASS_WORST[_palette_key(theme_mode)])


# Each theme's Liquid Glass. "tint" is the body of the glass, "spec" the light caught on its
# top edge, "edge" its rim where no light falls, and "shadow" what it casts. The theme's own
# accent (CYAN) is the light the glass bends back along its lower edge. Smoked blue is cool
# sky glass, Frosted light is white frost held by a steel hairline (a white edge on white
# would vanish), and Solarized is sea glass lit warm from above.
_GLASS_MATERIAL = {
    "default": {"tint": "#bcdcff", "spec": "#ffffff", "edge": "#d6e9ff", "shadow": "#00050c"},
    "light": {"tint": "#ffffff", "spec": "#ffffff", "edge": "#5b7894", "shadow": "#1a3a5c"},
    "solarized_dark": {"tint": "#a6efe4", "spec": "#fdf6e3", "edge": "#c4ece5", "shadow": "#00080b"},
}


def glass_material(theme_mode: str = "default") -> dict[str, str]:
    """The theme's glass: tint, spec, edge, shadow and caustic (its accent)."""
    key = _palette_key(theme_mode)
    return {**_GLASS_MATERIAL[key], "caustic": Theme.PALETTES[key]["CYAN"]}


def get_theme_mode() -> str:
    """Return the active theme mode preference."""
    from main.core.config import get_theme_mode as _gtm
    return _gtm()


def set_theme_mode(mode: str, follow_system: bool = False):
    """Persist theme mode and update Theme attributes."""
    from main.core.config import set_theme_mode as _stm
    return _stm(mode, follow_system=follow_system)


def get_theme_settings() -> tuple:
    """Return (theme_mode: str, follow_system: bool)."""
    from main.core.config import get_theme_settings as _gts
    return _gts()


__all__ = [
    "DEFAULT_THEME",
    "Theme",
    "get_palette",
    "glass_material",
    "get_theme_mode",
    "set_theme_mode",
    "get_theme_settings",
]
