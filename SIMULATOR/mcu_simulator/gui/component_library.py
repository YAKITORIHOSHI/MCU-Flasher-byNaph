"""The component picker shares the artwork used by the circuit canvas."""

from functools import lru_cache

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QFontMetricsF, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QVBoxLayout, QWidget)

from gui import look, theme
from gui.canvas_items import BoardItem, make_part_item
from gui.panels import EmptyNote
from sim.esp32 import ESP_BOARDS
from sim.parts import CATALOG, create_part
from sim.parts.analog import ANALOG_MODELS, REGULATORS
from sim.parts.basic import BREADBOARD_VARIANTS, BreadboardPart
from sim.parts.batteries import BATTERIES, UsbCablePart
from sim.parts.capacitors import CAPACITORS
from sim.parts.coils import BARE_RELAYS, STEPPERS, VibrationMotorPart
from sim.parts.diodes import DIODES
from sim.parts.keypads import KEYPADS
from sim.parts.meter import MultimeterPart
from sim.parts.instruments import INSTRUMENTS
from sim.parts.integrated import MODELS
from sim.parts.motors import MOTORS, RELAYS
from sim.parts.neopixels import NEOPIXELS
from sim.parts.probes import GAS_SERIES
from sim.parts.segments import SEGMENT_DISPLAYS
from sim.parts.switches import DIP_SWITCHES
from sim.parts.transistors import TRANSISTORS, Lm317Part
from sim.parts.wireless import WIRELESS
from sim.power import ATTINYS, MICROBITS


def _chips() -> dict:
    """The integrated circuits, by what someone looks for."""
    groups = {"Logic gates": [], "Digital ICs": [], "Timer ICs": [], "Analog and driver ICs": []}
    for model in (*MODELS, *ANALOG_MODELS):
        gate = model.operation in ("and", "nand", "or", "nor", "xor", "xnor") and not model.asset.startswith("LEVEL")
        groups["Logic gates" if gate else "Timer ICs" if model.operation == "timer" else
               "Analog and driver ICs" if model.operation in ("amplifier", "comparator", "optocoupler", "bridge") else
               "Digital ICs"].append(model.kind)
    return {name: tuple(kinds) for name, kinds in groups.items()}


CATEGORIES = {
    "Boards": ("board:uno", *(f"board:{key}" for key in (*ESP_BOARDS, *MICROBITS, *reversed(ATTINYS)))),
    "Basic": ("led", "rgbled", "resistor", "button", "slide-switch", "pot", *(part.KIND for part in KEYPADS), *(part.KIND for part in DIP_SWITCHES), "inductor", "transformer", "buzzer", "buzzer-active", "header-8"),
    "Capacitors": tuple(capacitor.KIND for capacitor in CAPACITORS),
    "Diodes": tuple(diode.KIND for diode in DIODES),
    "Transistors": tuple(part.KIND for part in TRANSISTORS),
    **_chips(),
    "Lights": ("light-bulb", *(part.KIND for part in NEOPIXELS)),
    "Sensors": ("photoresistor", "ldr", "phototransistor", "photodiode", "dht11", "dht22", "tmp36", "soil", "hcsr04", "ping", "ir-distance", "vl53l1x", "pir",
                "tilt", "flex", "force", "ir-receiver", "ir-remote"),
    "Gas sensors": ("gas", *(part.KIND for part in GAS_SERIES), "gas-mq214"),
    "Displays": ("oled", "lcd", "lcd-i2c", "tft-gmt130", "tft-touch", *(part.KIND for part in SEGMENT_DISPLAYS)),
    "Motors and relays": ("servo", "servo-360", *(part.KIND for part in (*MOTORS, VibrationMotorPart, *STEPPERS, *RELAYS, *BARE_RELAYS))),
    "Storage": ("sd-card",),
    "Wireless": tuple(part.KIND for part in WIRELESS),
    "Power": ("dc-supply", "ac-supply", *(part.KIND for part in (*BATTERIES, UsbCablePart, *REGULATORS, Lm317Part))),
    "Instruments": (MultimeterPart.KIND, *(part.KIND for part in INSTRUMENTS)),
    "Label": ("text", "image", "drawing"),
    "Breadboards": (*(cls.KIND for cls in BREADBOARD_VARIANTS), BreadboardPart.KIND),
}


# The filter lists the categories under these headings.
FILTERS = {
    "Components": ("Basic", "Capacitors", "Diodes", "Transistors", *_chips(), "Lights", "Sensors", "Gas sensors", "Displays", "Motors and relays", "Storage", "Wireless", "Label"),
    "Boards and power": ("Boards", "Breadboards", "Power", "Instruments"),
}
ALL = "All components"
HEADING_HEIGHT = 30
COLUMNS = 3
CARD_HEIGHT = 108
PICTURE_HEIGHT = 65


class _Rows(QStyledItemDelegate):
    """Draws the page: a heading across the whole list, and the cards of a category in rows of three.

    A card is laid out as it is painted and its picture is made only once, so a panel that somebody drags wider costs
    no new pictures.
    """

    def sizeHint(self, option, index):
        room = self.parent().viewport().width() - 1
        if index.data(Qt.ItemDataRole.UserRole) is None:
            return QSize(room, HEADING_HEIGHT)
        return QSize(room // COLUMNS, CARD_HEIGHT)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if (kind := index.data(Qt.ItemDataRole.UserRole)) is None:
            self._paint_heading(painter, option, index.data())
        else:
            self._paint_card(painter, option, index, kind)
        painter.restore()

    @staticmethod
    def _paint_heading(painter, option, name):
        font = option.font
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        painter.setPen(QColor(theme.muted_color()))
        box = option.rect.adjusted(4, 4, -6, 0)
        painter.drawText(box, Qt.AlignmentFlag.AlignVCenter, name)
        start = box.left() + QFontMetricsF(font).horizontalAdvance(name) + 10
        look.paint_groove(painter, start, box.right(), box.center().y() + .5)

    def _paint_card(self, painter, option, index, kind):
        card = QStyleOptionViewItem(option)
        self.initStyleOption(card, index)
        name, card.text = card.text, ""
        card.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, card, painter, card.widget)
        state = card.state
        usable = bool(state & QStyle.StateFlag.State_Enabled)
        tile = QRectF(option.rect.adjusted(9, 9, -9, 0))
        tile.setHeight(PICTURE_HEIGHT)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.tile_color())
        painter.drawRoundedRect(tile, 9, 9)
        painter.setOpacity(1 if usable else .3)
        art = _artwork(kind, theme.Theme.active_theme)[1]
        shown = art.size().scaled(QSize(int(tile.width()) - 6, PICTURE_HEIGHT), Qt.AspectRatioMode.KeepAspectRatio)
        picture = QRectF(0, 0, shown.width(), shown.height())
        picture.moveCenter(tile.center())
        painter.drawPixmap(picture, art, QRectF(art.rect()))
        chosen = usable and state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_Selected)
        painter.setPen(QColor(theme.Theme.TEXT_BRIGHT if chosen else theme.Theme.TEXT))
        box = option.rect.adjusted(7, 9 + PICTURE_HEIGHT, -7, -5)
        painter.setFont(option.font)
        name = QFontMetrics(option.font).elidedText(name, Qt.TextElideMode.ElideRight, int(1.8 * box.width()))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, name)


@lru_cache(maxsize=None)
def _name(kind) -> str:
    if kind.startswith("board:"):
        return BoardItem(board_key=kind.removeprefix("board:")).name
    return CATALOG[kind].LABEL


@lru_cache(maxsize=None)
def _artwork(kind, mode):
    item = BoardItem(board_key=kind.removeprefix("board:")) if kind.startswith("board:") else make_part_item(create_part(kind, ""))
    art = item.wire_body() | item.usb_hit_rect() if isinstance(item, BoardItem) else item.wire_body()
    image = QPixmap(252, 2 * PICTURE_HEIGHT)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(224 / art.width(), 108 / art.height())
        painter.translate(image.width() / 2, image.height() / 2)
        painter.scale(scale, scale)
        painter.translate(-art.center())
        if isinstance(item, BoardItem):
            item.paint(painter, None)
        else:
            item.draw_body(painter, art)
    return _name(kind), image


@lru_cache(maxsize=256)
def _thumbnail(kind, mode, width, height=PICTURE_HEIGHT):
    """The component's whole picture on a tile of this size, for the table of components."""
    name, art = _artwork(kind, mode)
    room = QSize(2 * width, 2 * height)
    shown = art.size().scaled(room.boundedTo(art.size()), Qt.AspectRatioMode.KeepAspectRatio)
    image = QPixmap(room)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.tile_color())
        painter.drawRoundedRect(image.rect(), 18, 18)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap((room.width() - shown.width()) // 2, (room.height() - shown.height()) // 2,
                           shown.width(), shown.height(), art)
    image.setDevicePixelRatio(2)
    icon = QIcon(image)
    # Qt tints the picture of a selected row unless it is given one to show.
    icon.addPixmap(image, QIcon.Mode.Selected)
    return name, icon


class ComponentLibrary(QWidget):
    picked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        self._can_place = lambda kind: True
        self._editable = lambda: self._can_place("resistor")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(7)
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Find a board or component…")
        self.search.setAccessibleName("Search components")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        layout.addWidget(self.search)

        self.filter = QComboBox(self)
        self.filter.setObjectName("sim-component-filter")
        self.filter.setAccessibleName("Category of components")
        self.filter.addItem(ALL)
        for heading, names in FILTERS.items():
            self.filter.addItem(heading)
            row = self.filter.model().item(self.filter.count() - 1)
            row.setEnabled(False)
            font = row.font()
            font.setBold(True)
            row.setFont(font)
            for name in names:
                self.filter.addItem(f"   {name}", name)
        self.filter.setMaxVisibleItems(self.filter.count())
        self.filter.currentIndexChanged.connect(self.refresh)
        layout.addWidget(self.filter)

        self.cards = QListWidget(self)
        self.cards.setObjectName("sim-library")
        self.cards.setAccessibleName("Component library")
        self.cards.setViewMode(QListView.ViewMode.IconMode)
        self.cards.setMovement(QListView.Movement.Static)
        self.cards.setResizeMode(QListView.ResizeMode.Adjust)
        self.cards.setWrapping(True)
        self.cards.setWordWrap(True)
        self.cards.setItemDelegate(_Rows(self.cards))
        self.cards.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)  # or the cards jump when it comes
        self.cards.setMouseTracking(True)
        self.cards.viewport().installEventFilter(self)
        self.cards.itemClicked.connect(self._pick)
        self.cards.itemActivated.connect(self._pick)
        self.cards.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.cards, 1)
        self.nothing = EmptyNote(self.cards, "Nothing matches. Try another word, or another category.")
        self.hint = QLabel(self)
        self.hint.setProperty("simRole", "muted")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.refresh()

    def show_category(self, category: str | None) -> None:
        """Show one category, or everything for None."""
        self.search.clear()
        self.filter.setCurrentIndex(0 if category is None else self.filter.findData(category))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and event.size().width() != event.oldSize().width():
            self.cards.scheduleDelayedItemsLayout()
        return super().eventFilter(watched, event)

    def kinds(self) -> list[str]:
        """The parts on the page, in order."""
        return [kind for row in self._rows() if (kind := row.data(Qt.ItemDataRole.UserRole)) is not None]

    def _rows(self):
        return [self.cards.item(index) for index in range(self.cards.count())]

    def refresh(self, *_):
        self.cards.clear()
        fields = self.search.text().casefold().split()
        chosen = self.filter.currentData()
        for category, kinds in CATEGORIES.items():
            if chosen not in (None, category):
                continue
            names = {kind: _name(kind) for kind in kinds}
            found = [kind for kind, name in names.items()
                     if all(field in f"{name} {category} {' '.join(getattr(CATALOG.get(kind), 'TYPES', ()))}".casefold() for field in fields)]
            if found:
                QListWidgetItem(category, self.cards).setFlags(Qt.ItemFlag.NoItemFlags)
            for kind in found:
                QListWidgetItem(names[kind], self.cards).setData(Qt.ItemDataRole.UserRole, kind)
        self.nothing.setVisible(not self.cards.count())
        self.update_availability(self._can_place)

    def update_availability(self, can_place):
        self._can_place = can_place
        for row in self._rows():
            if (kind := row.data(Qt.ItemDataRole.UserRole)) is None:
                continue
            flag, flags = Qt.ItemFlag.ItemIsEnabled, row.flags()
            available = can_place(kind)
            row.setFlags((flags | flag) if available else (flags & ~flag))
            row.setToolTip("" if available else self._unavailable(kind))

    def _unavailable(self, kind):
        if not self._editable():
            return "Pause or stop the simulation to add components."
        return "This circuit already has the most boards it can hold."

    def _pick(self, row):
        kind = row.data(Qt.ItemDataRole.UserRole)
        if kind is not None and self._can_place(kind):
            self.picked.emit(kind)
