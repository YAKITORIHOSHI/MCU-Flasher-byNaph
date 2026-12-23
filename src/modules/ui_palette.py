"""Small, toolkit-independent color helpers for native glass surfaces."""


def mix(first: str, second: str, amount: float) -> str:
    a = tuple(int(first[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(second[i:i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(a, b))


def readable_foreground(background: str) -> str:
    """Choose dark or white button text by relative luminance."""
    rgb = [int(background[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
    luminance = sum(v * w for v, w in zip(linear, (.2126, .7152, .0722)))
    return "#ffffff" if luminance < .179 else "#000000"


def frosted_palette(palette: dict[str, str], *, prefix="") -> dict[str, str]:
    """Composite utility reading surfaces from the theme's own glass colors.

    Tk's native text controls need solid fills. Use the frosted material's tint
    there, retaining the darker scene separately; never turn the whole window
    translucent or dim its text along with its surface.
    """
    result = dict(palette)
    key = lambda name: prefix + name
    scene = palette[key("BG_DARKEST")]
    light = readable_foreground(scene) == "#000000"
    reading = mix(palette[key("BG_MID")], palette[key("CYAN")], .075 if light else .12)
    result.update({key("WINDOW_BG"): scene,
                   key("BG_DARKEST"): reading,
                   key("BG_DARK"): mix(reading, scene, .08),
                   key("BG_MID"): mix(reading, palette[key("BG_LIGHT")], .18),
                   key("BG_LIGHT"): mix(reading, "#ffffff", .32 if light else .055)})
    return result


def resource_palette(palette: dict[str, str]) -> dict[str, str]:
    """Use the selector's glass stops, with solid native editing wells.

    Containers and captions paint the same composited material. Preserve the
    theme's four stops instead of flattening them into opaque blue panels.
    """
    result = dict(palette)
    light = readable_foreground(palette["BG_DARKEST"]) == "#000000"
    scene = palette["BG_DARKEST"]
    field = mix(palette["BG_DARK"], scene, .22)
    quiet = palette["BG_MID"]
    hover = mix(quiet, palette["CYAN"], .08)
    primary = mix(palette["BTN_MONITOR"], palette["BG_DARK"], .22 if light else .16)
    primary_hover = mix(primary, palette["CYAN"], .14)
    result.update(WINDOW_BG=scene, FIELD_BG=field, BG_HOVER=hover, RESOURCE_GLASS=True)
    for name in ("BTN_CLEAR", "BTN_DIM", "BTN_FULL"):
        result[name], result[name + "_H"] = quiet, hover
    for name in ("BTN_COMPILE", "BTN_MONITOR", "BTN_UPLOAD"):
        result[name], result[name + "_H"] = primary, primary_hover
    return result


def contrast_ratio(foreground: str, background: str) -> float:
    """Relative-luminance contrast without loading either GUI toolkit."""
    def luminance(color):
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        return sum((v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4) * weight
                   for v, weight in zip(channels, (.2126, .7152, .0722)))
    high, low = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (high + .05) / (low + .05)


def setup_text_palette(palette: dict[str, str], *, glass: bool = False) -> dict[str, str]:
    """Copy setup inks and minimally adjust them for the static reading surfaces.

    Glass body gradients interpolate between these stops; reflections add at
    most 46/255 white in dark themes or 92/255 in light themes. Checking both
    bounds keeps text readable through resizing without sampling or repaint work.
    Backgrounds, borders and the shared workspace palette remain untouched.
    """
    result = dict(palette)
    stops = [palette["T_" + key] for key in ("BG_DARKEST", "BG_DARK", "BG_MID", "BG_LIGHT")]
    backgrounds = [*stops, palette["T_BG_HOVER"]]
    if glass:
        light = readable_foreground(palette["T_BG_DARKEST"]) == "#000000"
        backgrounds.extend(mix(color, "#ffffff", (92 if light else 46) / 255) for color in stops)
    for key in ("T_TEXT", "T_TEXT_DIM", "T_TEXT_BRIGHT", "T_CYAN", "T_GREEN", "T_YELLOW", "T_RED", "T_MAGENTA"):
        color = palette[key]
        def readable(candidate):
            return all(contrast_ratio(candidate, background) >= 4.5 for background in backgrounds)
        if readable(color):
            continue
        candidates = []
        for endpoint in ("#000000", "#ffffff"):
            if not readable(endpoint):
                continue
            low, high = 0.0, 1.0
            for _ in range(24):
                middle = (low + high) / 2
                if readable(mix(color, endpoint, middle)):
                    high = middle
                else:
                    low = middle
            candidates.append((high, mix(color, endpoint, high)))
        if candidates:
            result[key] = min(candidates)[1]
    return result


# Lite's paper: every setup window that Lite opened wears it.
INK, YELLOW, GREEN, CORAL = "#171918", "#f5dc48", "#b3e7ac", "#ffae97"
_LIGHT = dict(paper="#f6f3e8", surface="#fffdf6", ink=INK, muted="#595e58", border=INK, shadow=INK,
              track="#eae7db", handle="#b2afa0", highlight="#fbeda6", disabled="#e5e3d8",
              # Log inks, each at least 4.5:1 on the card, the paper and the selection.
              green="#21642b", red="#992c1e", warn="#714f00", blue="#1f488c", magenta="#6a3d9a")
_DARK = dict(paper="#1c201e", surface="#282e2a", ink="#eff2ea", muted="#b4beb6", border="#6c766e",
             shadow="#080a09", track="#2e3430", handle="#5e6660", highlight="#574b1a", disabled="#323834",
             green=GREEN, red=CORAL, warn=YELLOW, blue="#a1c7ff", magenta="#d9b8ff")


def paper_palette(dark: bool) -> dict[str, str]:
    """The setup window's T_ keys in Lite's light or dark colors."""
    p = _DARK if dark else _LIGHT
    return {
        "T_BG_DARKEST": p["track"], "T_BG_DARK": p["disabled"], "T_BG_MID": p["paper"],
        "T_BG_LIGHT": p["surface"], "T_BG_HOVER": p["highlight"], "T_BORDER": p["border"],
        "T_BORDER_LIT": p["ink"], "T_TEXT": p["ink"], "T_TEXT_DIM": p["muted"], "T_TEXT_BRIGHT": p["ink"],
        "T_GREEN": p["green"], "T_RED": p["red"], "T_YELLOW": p["warn"], "T_CYAN": p["blue"],
        "T_MAGENTA": p["magenta"], "T_SHADOW": p["shadow"], "T_HANDLE": p["handle"],
    }
