"""The two looks of the Simulator, light and dark: one neutral grey, near-black keys and very little color.

``gui/look.py`` paints with these colors. Many windows of the Simulator are MCU Flasher's own code, which asks MCU
Flasher's theme for its colors, so ``install`` puts ours in there, in this program alone.
"""

# MCU Flasher's names for a light and a dark theme. Its code decides by these names which one it has.
LIGHT, DARK = "light", "default"

PALETTES = {
    LIGHT: {
        "BG_DARKEST": "#cfd1d1", "BG_DARK": "#c6c8c8", "BG_MID": "#d6d8d8", "BG_LIGHT": "#b9bcbc", "BG_HOVER": "#b0b3b3",
        "BORDER": "#989b9c", "BORDER_LIT": "#303335",
        "TEXT": "#1c1d1f", "TEXT_DIM": "#484b4d", "TEXT_BRIGHT": "#0d0e0f",
        "CYAN": "#232527", "CYAN_DIM": "#3b3e40",
        "GREEN": "#145c28", "GREEN_DIM": "#a9c4ae", "YELLOW": "#664200", "YELLOW_DIM": "#7d5a12",
        "RED": "#981420", "RED_DIM": "#7c1019", "MAGENTA": "#7f2763", "PURPLE": "#4f2d94", "PURPLE_DIM": "#47307a",
        "BLUE": "#0c4a94", "ORANGE": "#803400",
    },
    DARK: {
        "BG_DARKEST": "#1b1c1d", "BG_DARK": "#242526", "BG_MID": "#2d2f30", "BG_LIGHT": "#383a3b", "BG_HOVER": "#424445",
        "BORDER": "#4a4e50", "BORDER_LIT": "#c9cccc",
        "TEXT": "#e6e8e8", "TEXT_DIM": "#a7abad", "TEXT_BRIGHT": "#fafbfb",
        "CYAN": "#e2e5e5", "CYAN_DIM": "#5a5f61",
        "GREEN": "#74d490", "GREEN_DIM": "#2c4a35", "YELLOW": "#e8c160", "YELLOW_DIM": "#7d6a35",
        "RED": "#ff8b84", "RED_DIM": "#7c3531", "MAGENTA": "#ec95c8", "PURPLE": "#bfaef8", "PURPLE_DIM": "#a596dc",
        "BLUE": "#8fbff7", "ORANGE": "#f3a96c",
    },
}
for _colors in PALETTES.values():  # MCU Flasher's buttons have a color each. Here a button is grey, and Stop and Delete are red
    for _name in ("COMPILE", "UPLOAD", "FULL", "MONITOR", "CLEAR", "DIM"):
        _colors["BTN_" + _name], _colors[f"BTN_{_name}_H"] = _colors["BG_MID"], _colors["BG_HOVER"]
    for _name in ("STOP", "DANGER"):
        _colors["BTN_" + _name], _colors[f"BTN_{_name}_H"] = "#9e1f29", "#b52a35"

# What MCU Flasher calls the material of a window: its body, the light on its edges, and its shadow.
MATERIALS = {
    LIGHT: {"tint": "#e9ebeb", "spec": "#ffffff", "edge": "#54585a", "shadow": "#000000"},
    DARK: {"tint": "#aeb3b5", "spec": "#ffffff", "edge": "#c4c8ca", "shadow": "#000000"},
}
# The surfaces that text stands on: a panel, a page to read, and a field. MCU Flasher picks readable inks against them.
SURFACES = {
    LIGHT: {"sheet": "#c6c8c8", "reading": "#d2d4d4", "well": "#bcbebe"},
    DARK: {"sheet": "#2b2d2e", "reading": "#1c1e1f", "well": "#1a1c1d"},
}
MAP = {LIGHT: "#d0d2d2", DARK: "#2a2c2d"}   # the ground of the circuit and the schematic
ACCENT = {LIGHT: "#005c55", DARK: "#6fe3c4"}  # the one color: what is chosen, pointed at or live on the map


def install() -> None:
    """Dress MCU Flasher's theme in these colors. Its files and its own windows keep theirs."""
    from main.core import theme

    names = {LIGHT: LIGHT, DARK: DARK}
    for name in theme.Theme.PALETTES:
        look = names.get(name, DARK)  # Solarized is dark, should any code still ask for it
        theme.Theme.PALETTES[name].update(PALETTES[look])
        theme._GLASS_MATERIAL[name].update(MATERIALS[look])
        theme._GLASS_WORST[name].update(SURFACES[look])
    theme.Theme.apply_theme(theme.Theme.active_theme)
