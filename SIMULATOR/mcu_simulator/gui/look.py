"""How the Simulator draws itself: raised keys, pressed-in wells and etched lines in one calm grey, light or dark.

``gui/palette.py`` has the colors. This module paints the windows and writes the stylesheet. MCU Flasher's own code
draws many windows here (projects, Resources, Secret Keys, the assistant), so ``install`` hands it our painters and
tokens in place of its glass, in this program alone.
"""

import math
from functools import lru_cache, partial
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QPushButton

from gui import palette
from gui.palette import DARK, LIGHT

HERE = Path(__file__).resolve().parent
FONTS = HERE.parent / "fonts"
FONT = "Figtree"
# Figtree has no Ω and no ✓. Montserrat, MCU Flasher's font, comes next and has the first one.
FAMILIES = f'"{FONT}", "Montserrat", "Segoe UI", "Ubuntu", sans-serif'
WELL_RADIUS = 14  # of the map, the schematic and the table inside their panel
CARD_RADIUS = 14
EMPTY_PICTURE = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

# MCU Flasher's light look, kept for what goes on paper. ``install`` fills these before it changes any color.
PAPER: dict = {}
PAPER_DRAWING: dict = {}


def mode(name: str | None = None) -> str:
    """Light or dark, for the look that is on or for one of MCU Flasher's names."""
    from main.core.theme import Theme
    return LIGHT if (name or Theme.active_theme) == LIGHT else DARK


def light(name: str | None = None) -> bool:
    return mode(name) == LIGHT


def _rgba(color: str, alpha: int) -> str:
    red, green, blue = (int(color[at:at + 2], 16) for at in (1, 3, 5))
    return f"rgba({red}, {green}, {blue}, {alpha})"


def _down(top: str, bottom: str) -> str:
    return f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {top}, stop:1 {bottom})"


@lru_cache(maxsize=4)
def _tokens(name: str) -> dict:
    """The fills and lines of every control, under MCU Flasher's names for them."""
    pal, shade, shine = palette.PALETTES[name], "#161616", "#ffffff"
    ink, red = pal["CYAN"], pal["RED"]
    if name == LIGHT:
        return dict(
            glass=_rgba(shine, 46), glass_highlight=_rgba(shine, 84), rim=_rgba(shade, 54), sheet_spec=_rgba(shine, 190),
            hover=_rgba(shade, 16), selected=_rgba(shine, 120), selection=_rgba(shade, 40),
            reading=_rgba(palette.SURFACES[name]["reading"], 255), reading_alt=_rgba(shade, 9), reading_rim=_rgba(shade, 46),
            well=_rgba(palette.SURFACES[name]["well"], 255), chip="#e6e9e8", chip_ink=pal["TEXT_BRIGHT"],
            handle=_rgba(shade, 92), disabled_ink="#606467",
            button=_down("#dfe1e1", "#cfd1d1"), button_hover=_down("#eceeee", "#dcdede"), button_pressed="#b3b6b6",
            button_rim=_rgba(shade, 66), button_spec=_rgba(shine, 235), button_floor=_rgba(shade, 104),
            button_inner=_rgba(shine, 150), button_disabled=_rgba(shine, 30),
            button_disabled_liquid=_down(_rgba(shine, 40), _rgba(shine, 18)),
            button_disabled_rim=_rgba(shade, 34), button_disabled_spec=_rgba(shade, 34),
            accent_top="#f0f2f2", accent_bottom="#dcdede", accent_hover_top="#fafbfb", accent_hover_bottom="#e8eaea",
            accent_inner=_rgba(shine, 235), accent_spec=ink, danger_spec=_rgba(red, 200),
            # Ours: the near-black keys, the pressed-in edges and the pale pill of what is chosen.
            key=_down("#3a3d3f", "#242628"), key_hover=_down("#4a4e50", "#323537"), key_pressed="#1a1c1d",
            key_ink="#f7f8f8", key_rim="#17191a", key_spec=_rgba(shine, 60),
            pill=_down("#ebeeed", "#d9dddc"), pill_rim=_rgba(shade, 44), pill_spec=_rgba(shine, 255),
            pill_floor=_rgba(shade, 86), sunk=_rgba(shade, 24), well_top=_rgba(shade, 92), well_floor=_rgba(shine, 170),
            groove=_rgba(shade, 58), ridge=_rgba(shine, 150), dots=_rgba(shade, 150), tip="#25272a", tip_rim="#0f1011",
            tip_ink="#f4f5f5")
    return dict(
        glass=_rgba(shine, 9), glass_highlight=_rgba(shine, 20), rim=_rgba(shine, 34), sheet_spec=_rgba(shine, 44),
        hover=_rgba(shine, 16), selected=_rgba(shine, 34), selection=_rgba(shine, 44),
        reading=_rgba(palette.SURFACES[name]["reading"], 255), reading_alt=_rgba(shine, 7), reading_rim=_rgba(shine, 26),
        well=_rgba(palette.SURFACES[name]["well"], 255), chip="#4b4f51", chip_ink=pal["TEXT_BRIGHT"],
        handle=_rgba(shine, 78), disabled_ink="#8a8f91",
        button=_down("#3d4143", "#323637"), button_hover=_down("#4a4f51", "#3d4143"), button_pressed="#1f2122",
        button_rim=_rgba("#000000", 130), button_spec=_rgba(shine, 46), button_floor=_rgba("#000000", 190),
        button_inner=_rgba(shine, 40), button_disabled=_rgba(shine, 9),
        button_disabled_liquid=_down(_rgba(shine, 12), _rgba(shine, 6)),
        button_disabled_rim=_rgba(shine, 18), button_disabled_spec=_rgba(shine, 18),
        accent_top="#5d6264", accent_bottom="#4a4e50", accent_hover_top="#6b7173", accent_hover_bottom="#585d5f",
        accent_inner=_rgba(shine, 60), accent_spec=_rgba(shine, 150), danger_spec=_rgba(red, 200),
        key=_down("#f1f3f3", "#cfd3d3"), key_hover=_down("#ffffff", "#dfe3e3"), key_pressed="#b4b9b9",
        key_ink="#111314", key_rim=_rgba("#000000", 170), key_spec=_rgba(shine, 255),
        pill=_down("#4e5355", "#3e4244"), pill_rim=_rgba("#000000", 120), pill_spec=_rgba(shine, 62),
        pill_floor=_rgba("#000000", 170), sunk=_rgba("#000000", 80), well_top=_rgba("#000000", 190),
        well_floor=_rgba(shine, 30), groove=_rgba("#000000", 150), ridge=_rgba(shine, 24), dots=_rgba(shine, 120),
        tip="#0f1011", tip_rim=_rgba(shine, 60), tip_ink="#f4f5f5")


def tokens(name: str | None = None) -> dict[str, str]:
    return dict(_tokens(mode(name)))


# ── painting ─────────────────────────────────────────────────────────────────
def _color(value: str) -> QColor:
    if value.startswith("rgba("):
        return QColor(*(int(part) for part in value[5:-1].split(",")))
    return QColor(value)


def _layer(size, ratio: float, name: str, frosted: bool = False) -> QPixmap:
    """What is behind the panels of a window, or, ``frosted``, the flat color of a panel itself."""
    from main.qt import glass

    pixmap = QPixmap(max(1, math.ceil(size.width() * ratio)), max(1, math.ceil(size.height() * ratio)))
    if frosted:
        pixmap.fill(QColor(palette.PALETTES[mode(name)]["BG_DARK"]))
    else:
        ground = QLinearGradient(0, 0, pixmap.width(), pixmap.height())
        for at, color in ((0, "#b6b8b8"), (.45, "#a9abab"), (1, "#979999")) if light(name) else (
                (0, "#191b1c"), (.45, "#131415"), (1, "#0d0e0f")):
            ground.setColorAt(at, QColor(color))
        with QPainter(pixmap) as painter:
            painter.fillRect(pixmap.rect(), ground)
            painter.drawTiledPixmap(pixmap.rect(), glass._grain())  # or the soft shade would show steps
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def _veil(name: str) -> QColor:
    """Menus, cards and dialogs lie on the panels, so they are a little lighter than one."""
    return QColor(255, 255, 255, 52 if light(name) else 10)


@lru_cache(maxsize=16)
def _sheet(width: int, height: int, radius: float, ratio: float, name: str) -> QImage:
    """The edge of a panel: a fine dark line, with light caught inside it along the top and the left."""
    from main.qt.glass import _pane_path

    image = QImage(math.ceil(width * ratio), math.ceil(height * ratio), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    bright = light(name)
    path = _pane_path(width, height, radius, ratio)
    bounds = path.boundingRect()
    radius = min(radius, bounds.width() / 2, bounds.height() / 2)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        line = 1 / ratio
        caught = QLinearGradient(bounds.topLeft(), bounds.topLeft() + QPointF(min(width, 420), min(height, 420)))
        for at, alpha in ((0, 235), (.5, 150), (1, 90)) if bright else ((0, 58), (.5, 26), (1, 14)):
            caught.setColorAt(at, QColor(255, 255, 255, alpha))
        for pen, inset in ((QPen(caught, 1), line), (QPen(QColor(16, 18, 20, 62) if bright else QColor(0, 0, 0, 190), 1), 0)):
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawRoundedRect(bounds.adjusted(inset, inset, -inset, -inset), max(0, radius - inset), max(0, radius - inset))
    return image


@lru_cache(maxsize=16)
def _shadow(width: int, height: int, radius: float, ratio: float, name: str) -> QImage:
    """The soft shadow around a panel, falling down and to the right."""
    from main.qt.glass import PANE_SHADOW as margin, _pane_path

    image = QImage(math.ceil((width + 2 * margin) * ratio), math.ceil((height + 2 * margin) * ratio),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    outside = QPainterPath()
    outside.addRect(QRectF(0, 0, width + 2 * margin, height + 2 * margin))
    strength = 15 if light(name) else 34
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipPath(outside.subtracted(_pane_path(width, height, radius, ratio, margin)))
        painter.setPen(Qt.PenStyle.NoPen)
        for spread in range(margin, 0, -1):
            painter.setBrush(QColor(0, 0, 0, round(strength * (1 - spread / (margin + 1)) ** 1.6)))
            painter.drawRoundedRect(QRectF(margin + 1.5 - spread, margin + 3 - spread, width - 1 + 2 * spread,
                                           height - 1 + 2 * spread), radius + spread, radius + spread)
    return image


@lru_cache(maxsize=4)
def _corners(radius: float) -> tuple:
    """What a round corner cuts off, for each corner: its place as a part of the area, and its shape."""
    side, shapes = radius + .5, []
    for x in (0, 1):
        for y in (0, 1):
            corner, disc = QPainterPath(), QPainterPath()
            corner.addRect(QRectF(-x * side, -y * side, side, side))
            disc.addEllipse(QPointF((1 - 2 * x) * side, (1 - 2 * y) * side), radius, radius)
            shapes.append((x, y, corner.subtracted(disc)))
    return tuple(shapes)


def paint_well(painter: QPainter, area: QRectF, radius: float = WELL_RADIUS) -> None:
    """Round off a drawing area as a well that is pressed into its panel. Goes last, over what the area shows."""
    edge = area.adjusted(.5, .5, -.5, -.5)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    panel = QColor(palette.PALETTES[mode()]["BG_DARK"])
    for x, y, corner in _corners(radius):  # four small shapes, because this runs for every frame of the map
        painter.fillPath(corner.translated(area.left() + x * area.width(), area.top() + y * area.height()), panel)
    values = _tokens(mode())
    rim = QLinearGradient(area.topLeft(), area.bottomLeft())
    reach = min(.5, 24 / max(1.0, area.height()))
    top, floor = _color(values["well_top"]), _color(values["well_floor"])
    rim.setColorAt(0, top)
    rim.setColorAt(reach, _color(values["rim"]))
    rim.setColorAt(1 - reach, _color(values["rim"]))
    rim.setColorAt(1, floor)
    painter.setPen(QPen(rim, 1))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(edge, radius, radius)
    painter.restore()


def paint_groove(painter: QPainter, left: float, right: float, y: float) -> None:
    """A line etched into the panel: a dark stroke with light on its lower side."""
    values = _tokens(mode())
    for offset, color in ((0, values["groove"]), (1, values["ridge"])):
        painter.setPen(QPen(_color(color), 1))
        painter.drawLine(QPointF(left, y + offset), QPointF(right, y + offset))


def pane_radius(window_height: int) -> int:
    """Large round corners, smaller only where a short window needs every pixel."""
    return 7 if window_height < 350 else 10 if window_height < 500 else 16 if window_height < 800 else 20


def page_surface(name: str) -> dict[str, str]:
    """What the assistant's terminal page paints under its text: our panel and page, without a picture behind them."""
    from main.qt.theme import css_color
    values = _tokens(mode(name))
    return {"frost": EMPTY_PICTURE, "fallback": palette.PALETTES[mode(name)]["BG_DARK"],
            "sheet": "rgba(0, 0, 0, 0)", "reading": css_color(values["reading"]),
            "readingRim": css_color(values["reading_rim"])}


# ── stylesheet ───────────────────────────────────────────────────────────────
def tooltip_sheet(name: str = LIGHT) -> str:
    values = _tokens(mode(name))
    return (f"QToolTip, QLabel {{ color: {values['tip_ink']}; font-family: {FAMILIES}; font-size: 12px; padding: 6px 10px;"
            f" background: {values['tip']}; border: 1px solid {values['tip_rim']}; border-radius: 9px; }}")


def button_sheet(name: str = LIGHT, role: str = "glass", *, radius: int = 11, selector: str = "QPushButton",
                 font_size: int = 12, padding: str = "4px 16px") -> str:
    """One button of ours, for the places where MCU Flasher styles a button by itself."""
    values, pal = _tokens(mode(name)), palette.PALETTES[mode(name)]
    size = f"border-radius: {radius}px; padding: {padding}; font-size: {font_size}px; font-weight: 600;"
    if role == "accent":
        ink, fills = values["key_ink"], (values["key"], values["key_hover"], values["key_pressed"])
        edge = f"border: 1px solid {values['key_rim']}; border-top-color: {values['key_spec']};"
    else:
        ink = pal["RED" if role == "danger" else "TEXT_BRIGHT"]
        fills = values["button"], values["button_hover"], values["button_pressed"]
        edge = (f"border: 1px solid {values['button_rim']}; border-top-color: {values['button_spec']};"
                f" border-bottom-color: {values['button_floor']};")
    return f"""
{selector}:enabled {{ background: {fills[0]}; color: {ink}; {edge} {size} }}
{selector}:enabled:hover {{ background: {fills[1]}; color: {ink}; {edge} }}
{selector}:enabled:pressed {{ background: {fills[2]}; color: {ink}; border: 1px solid {values['well_top']}; }}
{selector}:disabled {{ background: {values['button_disabled_liquid']}; color: {values['disabled_ink']};
    border: 1px solid {values['button_disabled_rim']}; {size} }}
"""


def two_inks(name: str, ink: str, faint: str, size: int = 20) -> QIcon:
    """A picture on a button, with the ink it has while the button is off."""
    from main.qt.icons import icon

    picture = QIcon(icon(name, ink, size=size))
    for ratio in (1, 2):
        picture.addPixmap(icon(name, faint, size=size).pixmap(QSize(size, size), ratio), QIcon.Mode.Disabled)
    return picture


def ink_keys(window) -> None:
    """MCU Flasher draws the picture on its main buttons for a pale button. Ours are dark keys, so it gets their ink."""
    values = tokens()
    for button in window.findChildren(QPushButton):
        name = getattr(button, "_icon_name", "")
        if name and (button.property("cloudPrimary") or button.property("projectAction") == "primary"):
            button.setIcon(two_inks(name, values["key_ink"], values["disabled_ink"]))


def picker_sheet() -> str:
    """What the project window needs after its own stylesheet, which has MCU Flasher's shapes."""
    t, bright = tokens(), palette.PALETTES[mode()]["TEXT_BRIGHT"]
    main = 'QPushButton[projectAction="primary"]:enabled'
    return f"""
QTabBar::tab:selected {{ background: {t['pill']}; color: {bright}; border: 1px solid {t['pill_rim']};
    border-top-color: {t['pill_spec']}; border-bottom-color: {t['pill_floor']}; }}
{main} {{ background: {t['key']}; color: {t['key_ink']}; border: 1px solid {t['key_rim']}; border-top-color: {t['key_spec']}; }}
{main}:hover {{ background: {t['key_hover']}; border: 1px solid {t['key_rim']}; border-top-color: {t['key_spec']}; }}
{main}:pressed {{ background: {t['key_pressed']}; }}
{main}:focus {{ border: 2px solid {palette.ACCENT[mode()]}; padding: 6px 11px; }}
"""


def _marks(name: str) -> dict[str, str]:
    shade = "light" if light(name) else "dark"
    return {path.stem.removesuffix(f"-{shade}"): path.as_posix() for path in (HERE / "marks").glob(f"*-{shade}.svg")}


def stylesheet(name: str | None = None) -> str:
    """Our rules, after MCU Flasher's own stylesheet, which knows every kind of control but has the look of its app."""
    pal, t, mark = palette.PALETTES[mode(name)], _tokens(mode(name)), _marks(name)
    text, bright, dim, ink = pal["TEXT"], pal["TEXT_BRIGHT"], pal["TEXT_DIM"], pal["CYAN"]
    raised = (f"border: 1px solid {t['button_rim']}; border-top-color: {t['button_spec']};"
              f" border-bottom-color: {t['button_floor']};")
    pill = (f"background: {t['pill']}; color: {bright}; border: 1px solid {t['pill_rim']};"
            f" border-top-color: {t['pill_spec']}; border-bottom-color: {t['pill_floor']};")
    web, web_on = ("#0a6cb4", "#ffffff") if light(name) else ("#62c4ff", "#06151f")
    web_sheet, web_rim = ("rgba(10, 108, 180, 30)", "rgba(10, 108, 180, 90)") if light(name) else ("rgba(98, 196, 255, 34)", "rgba(98, 196, 255, 100)")
    sunken = (f"background: {t['well']}; border: 1px solid {t['rim']}; border-top-color: {t['well_top']};"
              f" border-bottom-color: {t['well_floor']};")
    off = (f"background: {t['button_disabled_liquid']}; color: {t['disabled_ink']};"
           f" border: 1px solid {t['button_disabled_rim']}; border-radius: 11px;")
    return f"""
* {{ font-family: {FAMILIES}; }}
QMainWindow, QDialog {{ background: {pal['BG_DARK']}; }}

/* ── Buttons: a raised key, a dark one for the main action, and a dotted outline for a quiet one ── */
QPushButton, QDialog QPushButton {{ font-weight: 500; border-radius: 11px; }}
QPushButton:enabled, QDialog QPushButton:enabled {{ background: {t['button']}; color: {bright}; {raised} border-radius: 11px;
    font-weight: 500; }}
QPushButton:enabled:hover, QDialog QPushButton:enabled:hover {{ background: {t['button_hover']}; color: {bright}; {raised} }}
QPushButton:enabled:pressed, QDialog QPushButton:enabled:pressed {{ background: {t['button_pressed']}; color: {bright};
    border: 1px solid {t['rim']}; border-top-color: {t['well_top']}; border-bottom-color: {t['well_floor']}; }}
QPushButton:disabled, QDialog QPushButton:disabled {{ {off} font-weight: 500; }}
QPushButton:checked, QDialog QPushButton:checked {{ {pill} }}
QPushButton:checked:hover, QDialog QPushButton:checked:hover {{ background: {t['button_hover']}; color: {bright};
    border: 1px solid {t['pill_rim']}; }}
QPushButton[role="primary"]:enabled, QDialog QPushButton[role="primary"]:enabled,
QDialogButtonBox QPushButton:first-child:enabled, QMessageBox QPushButton:default:enabled, QPushButton[look="key"]:enabled {{
    background: {t['key']}; color: {t['key_ink']}; border: 1px solid {t['key_rim']}; border-top-color: {t['key_spec']};
    border-radius: 11px; }}
QPushButton[role="primary"]:enabled:hover, QDialog QPushButton[role="primary"]:enabled:hover,
QDialogButtonBox QPushButton:first-child:enabled:hover, QMessageBox QPushButton:default:enabled:hover,
QPushButton[look="key"]:enabled:hover {{
    background: {t['key_hover']}; color: {t['key_ink']}; border: 1px solid {t['key_rim']}; border-top-color: {t['key_spec']}; }}
QPushButton[role="primary"]:enabled:pressed, QDialog QPushButton[role="primary"]:enabled:pressed,
QDialogButtonBox QPushButton:first-child:enabled:pressed, QMessageBox QPushButton:default:enabled:pressed,
QPushButton[look="key"]:enabled:pressed {{
    background: {t['key_pressed']}; color: {t['key_ink']}; border: 1px solid {t['key_rim']}; }}
QPushButton[role="primary"]:disabled, QDialog QPushButton[role="primary"]:disabled,
QDialogButtonBox QPushButton:first-child:disabled, QPushButton[look="key"]:disabled {{ {off} }}
QPushButton[look="quiet"]:enabled, QPushButton#btn-clear-console:enabled {{ background: transparent; color: {text};
    border: 1px dotted {t['dots']}; border-radius: 10px; }}
QPushButton[look="quiet"]:enabled:hover, QPushButton#btn-clear-console:enabled:hover {{ background: {t['glass_highlight']};
    color: {bright}; border: 1px dotted {ink}; }}
QPushButton[look="quiet"]:enabled:pressed, QPushButton#btn-clear-console:enabled:pressed {{ background: {t['sunk']}; }}
QPushButton[look="quiet"]:disabled {{ background: transparent; border: 1px dotted {t['button_disabled_rim']}; }}

/* ── Fields are wells, pressed into the panel ── */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ {sunken} color: {bright}; border-radius: 10px; padding: 4px 9px;
    min-height: 20px; selection-background-color: {t['selection']}; selection-color: {bright}; }}
QLineEdit {{ font-family: {FAMILIES}; }}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ background: {t['reading']}; }}
QLineEdit:focus, QComboBox:focus, QComboBox:editable:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    background: {t['reading']}; border: 1px solid {ink}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ background: {t['button_disabled']};
    color: {t['disabled_ink']}; border: 1px solid {t['button_disabled_rim']}; }}
QComboBox::down-arrow {{ image: url("{mark['chevron']}"); width: 11px; height: 11px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; border: none; }}
QPlainTextEdit[look="field"] {{ {sunken} color: {bright}; border-radius: 10px; padding: 2px 5px; font-family: {FAMILIES};
    selection-background-color: {t['selection']}; selection-color: {bright}; }}
QPlainTextEdit[look="field"]:focus {{ background: {t['reading']}; border: 1px solid {ink}; }}
QPlainTextEdit[look="field"]:disabled {{ background: {t['button_disabled']}; color: {t['disabled_ink']}; border: 1px solid {t['button_disabled_rim']}; }}
QPlainTextEdit, QTextEdit, QTextBrowser, QPlainTextEdit#build-console, QPlainTextEdit#serial-console {{
    background: {t['reading']}; color: {text}; border: 1px solid {t['reading_rim']}; border-top-color: {t['well_top']};
    border-bottom-color: {t['well_floor']}; border-radius: 12px; selection-background-color: {t['selection']};
    selection-color: {bright}; }}
QListWidget, QListView, QTreeWidget, QTreeView, QTableWidget, QTableView {{ background: {t['reading']};
    alternate-background-color: {t['reading_alt']}; border: 1px solid {t['reading_rim']}; border-radius: 12px; }}
QListWidget::item:selected, QTreeWidget::item:selected, QTreeView::item:selected, QTableWidget::item:selected {{
    background: {t['selection']}; color: {bright}; }}
QHeaderView::section {{ background: transparent; color: {dim}; border: none; border-bottom: 1px solid {t['groove']};
    font-weight: 500; }}
QCheckBox::indicator, QAbstractItemView::indicator {{ width: 15px; height: 15px; {sunken} border-radius: 5px; }}
QCheckBox::indicator:hover, QAbstractItemView::indicator:hover {{ background: {t['reading']}; border-color: {ink}; }}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {{ background: {t['key']};
    border: 1px solid {t['key_rim']}; image: url("{mark['check']}"); }}
QCheckBox::indicator:checked:hover, QAbstractItemView::indicator:checked:hover {{ background: {t['key_hover']};
    border: 1px solid {t['key_rim']}; image: url("{mark['check']}"); }}
QSlider::groove:horizontal {{ {sunken} height: 6px; border-radius: 4px; }}
QSlider::sub-page:horizontal {{ background: {ink}; border-radius: 4px; }}
QSlider::handle:horizontal {{ background: {t['pill']}; {raised} width: 18px; height: 18px; margin: -7px 0; border-radius: 10px; }}
QSlider::handle:horizontal:hover {{ background: {t['button_hover']}; }}
QSlider::sub-page:horizontal:disabled {{ background: {t['groove']}; }}
QProgressBar {{ {sunken} border-radius: 5px; }}
QProgressBar::chunk {{ background: {ink}; border-radius: 4px; margin: 0; }}
QScrollBar:vertical {{ width: 12px; }}
QScrollBar:horizontal {{ height: 12px; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: {t['handle']}; border-radius: 3px; margin: 3px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover, QScrollBar::handle:vertical:pressed,
QScrollBar::handle:horizontal:pressed {{ background: {ink}; }}

/* ── Cards, headings and etched lines ── */
QGroupBox, QDialog QGroupBox {{ background: {t['glass']}; border: 1px solid {t['groove']}; border-bottom-color: {t['ridge']};
    border-radius: {CARD_RADIUS}px; font-weight: 500; font-size: 12px; padding-top: 3px; }}
QGroupBox, QDialog QGroupBox, QGroupBox::title {{ color: {dim}; }}
QGroupBox::title {{ left: 6px; }}
QGroupBox[inspected="true"] {{ border: 1px solid {ink}; }}
QLabel[role="title"] {{ color: {bright}; font-weight: 600; font-size: 16px; }}
QLabel[simRole="muted"] {{ color: {dim}; background: transparent; }}
QLabel[simRole="section"] {{ color: {dim}; font-size: 12px; font-weight: 500; background: transparent; }}
QFrame#separator {{ background: {t['ridge']}; border: none; border-top: 1px solid {t['groove']}; min-height: 1px; max-height: 1px; }}
QFrame#separator-vertical {{ background: {t['ridge']}; border: none; border-left: 1px solid {t['groove']};
    min-width: 1px; max-width: 1px; margin: 7px 6px; }}
QMessageBox {{ messagebox-question-icon: url("{mark['question']}"); messagebox-information-icon: url("{mark['information']}");
    messagebox-warning-icon: url("{mark['warning']}"); messagebox-critical-icon: url("{mark['critical']}"); }}

/* ── The bar on top: a dark dock on the left (gui/top_bar.py paints it), and quiet controls beside it. Its padding and
   spacing are those of MCU Flasher's QToolBar rule, which counts until the first change of look. ── */
QToolBar#sim-toolbar {{ background: transparent; border: none; padding: 8px; spacing: 4px; }}
QToolBar#sim-toolbar QPushButton[docked="true"] {{ background: transparent; color: #f1f3f3; border: 1px solid transparent;
    border-radius: 9px; padding: 4px 11px; font-weight: 500; }}
QToolBar#sim-toolbar QPushButton[docked="true"]:enabled:hover {{ background: #3b3e40; border: 1px solid transparent; }}
QToolBar#sim-toolbar QPushButton[docked="true"]:enabled:pressed {{ background: #141516; }}
QToolBar#sim-toolbar QPushButton[docked="true"]:disabled {{ background: transparent; color: #85898b;
    border: 1px solid transparent; }}
QToolBar#sim-toolbar QPushButton[docked="true"][run="true"]:enabled {{ background: {_down('#54585a', '#3d4042')};
    border: 1px solid #101112; border-top-color: rgba(255, 255, 255, 70); }}
QToolBar#sim-toolbar QPushButton[docked="true"][run="true"]:enabled:hover {{ background: {_down('#686d6f', '#4d5153')}; }}
QToolBar#sim-toolbar QFrame#separator-vertical {{ background: rgba(255, 255, 255, 46); border: none;
    min-width: 1px; max-width: 1px; margin: 9px 4px; }}
QLabel#sim-status {{ {sunken} color: {text}; border-radius: 10px; padding: 4px 12px; font-weight: 500; }}

/* ── Tabs. What is chosen is a pale pill, or a pressed-in shape on the pages of a board, and never has a line under it ── */
QTabWidget#workspace-tabs QTabBar::tab {{ background: transparent; color: {dim}; border: 1px solid transparent;
    border-radius: 12px; padding: 5px 13px; margin: 6px 3px 4px 0; font-size: 13px; font-weight: 500; }}
QTabWidget#workspace-tabs[compactPane="true"] QTabBar::tab {{ margin: 6px 3px 4px 0; padding: 5px 13px; }}
QTabWidget#workspace-tabs QTabBar::tab:hover:!selected {{ background: {t['glass_highlight']}; color: {bright};
    border: 1px solid transparent; }}
QTabWidget#workspace-tabs QTabBar::tab:selected {{ {pill} }}
QTabWidget#workspace-tabs[compactPane="true"]::tab-bar {{ left: 8px; }}
QTabWidget#workspace-tabs[views="true"]::tab-bar {{ left: 8px; top: 6px; }}
QTabWidget#workspace-tabs[views="true"]::right-corner {{ top: 0; }}
QTabWidget#workspace-tabs[views="true"]::pane {{ top: 6px; padding: 5px 7px 13px 7px; }}
QTabWidget#workspace-tabs[views="true"] QTabBar#sim-view-tabs {{ {sunken} border-radius: 13px; }}
QTabWidget#workspace-tabs[views="true"] QTabBar#sim-view-tabs::tab {{ background: transparent; border: 1px solid transparent;
    border-radius: 11px; padding: 3px 14px; margin: 2px; color: {dim}; }}
QTabWidget#workspace-tabs[views="true"] QTabBar#sim-view-tabs::tab:hover:!selected {{ color: {bright}; }}
QTabWidget#workspace-tabs[views="true"] QTabBar#sim-view-tabs::tab:selected {{ {pill} }}
QTabWidget#workspace-tabs QPushButton#sim-print {{ margin: 0 10px 0 0; padding: 4px 13px; min-height: 0; }}
QTabWidget#workspace-tabs[narrow="1"] QPushButton#sim-print, QTabWidget#workspace-tabs[narrow="2"] QPushButton#sim-print {{ padding: 4px 6px; }}
QTabWidget#workspace-tabs[views="true"][narrow="2"] QTabBar#sim-view-tabs::tab {{ padding: 3px 7px; }}
QTabWidget#sim-board-pages {{ background: transparent; }}
QTabWidget#sim-board-pages::tab-bar {{ left: 10px; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar::tab {{ background: transparent; color: {dim};
    border: 1px solid transparent; border-radius: 9px; padding: 4px 11px; margin: 3px 3px 5px 0; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar::tab:hover:!selected {{ color: {bright};
    background: {t['hover']}; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar::tab:selected {{ background: {t['sunk']}; color: {bright};
    border: 1px solid {t['sunk']}; border-top-color: {t['groove']}; border-bottom-color: {t['ridge']}; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages[web="true"] > QTabBar::tab:last {{ color: {web}; background: {web_sheet};
    border: 1px solid {web_rim}; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages[web="true"] > QTabBar::tab:last:selected {{ color: {web_on}; background: {web};
    border: 1px solid {web}; }}
QTabBar#sim-board-tabs, QTabBar#sim-file-tabs {{ background: transparent; }}
QScrollArea#sim-board-scroll {{ background: transparent; border: none; }}
QScrollArea#sim-board-scroll QScrollBar:horizontal {{ height: 10px; }}
QTabWidget#workspace-tabs QTabBar#sim-board-tabs::tab {{ background: transparent; color: {text}; border: 1px dotted {t['dots']};
    border-radius: 11px; padding: 6px 14px; margin: 2px 8px 2px 0; }}
QTabWidget#workspace-tabs QTabBar#sim-board-tabs::tab:hover:!selected {{ background: {t['glass_highlight']}; color: {bright};
    border: 1px dotted {ink}; }}
QTabWidget#workspace-tabs QTabBar#sim-board-tabs::tab:selected {{ {pill} }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar#sim-file-tabs::tab {{ background: transparent; color: {text};
    border: 1px solid transparent; border-radius: 10px; padding: 4px 11px; margin: 2px 5px 2px 0; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar#sim-file-tabs::tab:hover:!selected {{
    background: {t['glass_highlight']}; border: 1px solid transparent; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar#sim-file-tabs::tab:selected {{ {pill} }}

/* ── The map, its cards, the library and the table ── */
QGraphicsView#sim-canvas {{ background: transparent; border: none; }}
QWidget#sim-schematic QPushButton[wiringZoom="true"], QGraphicsView#sim-canvas QPushButton[wiringZoom="true"] {{ padding: 2px; }}
QPushButton#sim-project-place {{ background: transparent; color: {text}; border: none; border-radius: 7px; padding: 3px 8px; font-weight: 500; }}
QPushButton#sim-project-place:hover {{ background: {t['glass_highlight']}; }}
QWidget#sim-drawing-tools QPushButton:checked {{ border: 2px solid {palette.ACCENT[mode()]}; }}
QWidget#sim-part-card QGroupBox {{ background: transparent; border: none; }}
QToolButton#sim-build-close {{ background: transparent; border: none; border-radius: 6px; padding: 0; }}
QToolButton#sim-build-close:hover {{ background: {t['sunk']}; }}
QListWidget#sim-library {{ background: transparent; border: 0; }}
QListWidget#sim-library::item {{ background: {t['glass_highlight']}; border: 1px solid {t['rim']};
    border-top-color: {t['sheet_spec']}; border-radius: 13px; margin: 3px; padding: 5px; color: {text}; }}
QListWidget#sim-library::item:hover, QListWidget#sim-library::item:selected {{ background: {t['pill']}; color: {bright};
    border: 1px solid {t['pill_rim']}; border-top-color: {t['pill_spec']}; border-bottom-color: {t['pill_floor']}; }}
QListWidget#sim-library::item:disabled {{ background: transparent; color: {t['disabled_ink']}; border: 1px solid {t['rim']}; }}
QTableWidget#sim-parts-table {{ border-radius: {WELL_RADIUS}px; }}
QTableWidget#sim-parts-table::item {{ padding: 4px 10px; border: none; border-bottom: 1px solid {t['reading_alt']}; }}
QTableWidget#sim-parts-table QHeaderView::section {{ padding: 8px 10px; font-weight: 500; }}
"""


# ── over MCU Flasher's look ──────────────────────────────────────────────────
def install() -> None:
    """Take the place of MCU Flasher's glass in this program. Runs once, before any of its windows is imported."""
    from main.core.theme import get_palette
    from main.qt import glass, theme as sheets
    from main.qt.sketch_tools.wiring_theme import drawing_theme

    if PAPER:
        return
    PAPER.update(get_palette(LIGHT))
    PAPER_DRAWING.update(drawing_theme(LIGHT), uno=("#d9eaff", "#305b9a"))  # an Uno is blue on paper
    palette.install()
    glass._render_layer, glass._sheet_for, glass._shadow_for, glass._veil_color = _layer, _sheet, _shadow, _veil
    glass._shade_window_edges = lambda *_: None
    glass.pane_radius, glass.page_surface = pane_radius, page_surface
    sheets.glass_tokens, sheets.tooltip_sheet, sheets.liquid_button_sheet = tokens, tooltip_sheet, button_sheet
    from main.qt import combo_popup  # after the lines above, whose names it takes over
    combo_popup.frosted_pixmap = partial(combo_popup.frosted_pixmap, radius=CARD_RADIUS)


def register_fonts() -> None:
    from PySide6.QtGui import QFontDatabase

    for path in sorted(FONTS.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(path))
