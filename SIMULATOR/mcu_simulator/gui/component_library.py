"""The component picker shares the artwork used by the circuit canvas."""

from functools import lru_cache

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QStyledItemDelegate,
                               QVBoxLayout, QWidget)

from gui import look, theme
from gui.canvas_items import BoardItem, make_part_item
from sim.esp32 import ESP_BOARDS
from sim.parts import create_part
from sim.parts.analog import ANALOG_MODELS, REGULATORS
from sim.parts.basic import BREADBOARD_VARIANTS, BreadboardPart
from sim.parts.batteries import BATTERIES
from sim.parts.capacitors import CAPACITORS
from sim.parts.diodes import DIODES
from sim.parts.meter import MultimeterPart
from sim.parts.instruments import INSTRUMENTS
from sim.parts.integrated import MODELS
from sim.parts.motors import MOTORS, RELAYS
from sim.parts.segments import SEGMENT_DISPLAYS
from sim.parts.transistors import TRANSISTORS, Lm317Part
from sim.parts.wireless import WIRELESS
from sim.power import ATTINYS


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
    "Boards": ("board:uno", *(f"board:{key}" for key in ESP_BOARDS), *(f"board:{key}" for key in reversed(ATTINYS))),
    "Basic": ("led", "rgbled", "resistor", "button", "slide-switch", "pot", "buzzer", "header-8"),
    "Capacitors": tuple(capacitor.KIND for capacitor in CAPACITORS),
    "Diodes": tuple(diode.KIND for diode in DIODES),
    "Transistors": tuple(part.KIND for part in TRANSISTORS),
    **_chips(),
    "Sensors": ("photoresistor", "ldr", "dht11", "dht22", "hcsr04", "ping", "pir", "gas", "flex", "force", "ir-receiver", "ir-remote"),
    "Displays": ("oled", "lcd", "lcd-i2c", "tft-gmt130", *(part.KIND for part in SEGMENT_DISPLAYS)),
    "Motors and relays": ("servo", "servo-360", *(part.KIND for part in (*MOTORS, *RELAYS))),
    "Wireless": tuple(part.KIND for part in WIRELESS),
    "Power": ("dc-supply", "ac-supply", *(part.KIND for part in (*BATTERIES, *REGULATORS, Lm317Part))),
    "Instruments": (MultimeterPart.KIND, *(part.KIND for part in INSTRUMENTS)),
    "Breadboards": (*(cls.KIND for cls in BREADBOARD_VARIANTS), BreadboardPart.KIND),
}


# The filter lists the categories under these headings.
FILTERS = {
    "Components": ("Basic", "Capacitors", "Diodes", "Transistors", *_chips(), "Sensors", "Displays", "Motors and relays", "Wireless"),
    "Boards and power": ("Boards", "Breadboards", "Power", "Instruments"),
}
ALL = "All components"
HEADING_HEIGHT = 30


class _Rows(QStyledItemDelegate):
    """Draws a category's heading across the whole list: its name, then an etched line."""

    def paint(self, painter, option, index):
        if index.data(Qt.ItemDataRole.UserRole) is not None:
            return super().paint(painter, option, index)
        painter.save()
        font = option.font
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        painter.setPen(QColor(theme.muted_color()))
        box, name = option.rect.adjusted(4, 4, -6, 0), index.data()
        painter.drawText(box, Qt.AlignmentFlag.AlignVCenter, name)
        start = box.left() + QFontMetricsF(font).horizontalAdvance(name) + 10
        look.paint_groove(painter, start, box.right(), box.center().y() + .5)
        painter.restore()


def _entry(kind):
    if kind.startswith("board:"):
        board = BoardItem(board_key=kind.removeprefix("board:"))
        return board, board.name
    part = create_part(kind, "")
    return make_part_item(part), part.LABEL


CARD_WIDTH = 132  # narrowest card, before the row takes one more column
PICTURE_HEIGHT = 65


@lru_cache(maxsize=96)
def _artwork(kind, mode):
    item, name = _entry(kind)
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
    return name, image


@lru_cache(maxsize=256)
def _thumbnail(kind, mode, width, height=PICTURE_HEIGHT):
    """The component's whole picture on a panel of this size."""
    name, art = _artwork(kind, mode)
    room = QSize(2 * width, 2 * height)
    shown = art.size().scaled(room.boundedTo(art.size()), Qt.AspectRatioMode.KeepAspectRatio)

    def picture(opacity):
        image = QPixmap(room)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.tile_color())
            painter.drawRoundedRect(image.rect(), 18, 18)
            painter.setOpacity(opacity)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap((room.width() - shown.width()) // 2, (room.height() - shown.height()) // 2,
                               shown.width(), shown.height(), art)
        image.setDevicePixelRatio(2)
        return image

    normal = picture(1)
    icon = QIcon(normal)
    # Qt tints or greys the picture of a selected or unavailable card unless it is given one to show.
    icon.addPixmap(normal, QIcon.Mode.Selected)
    icon.addPixmap(picture(.3), QIcon.Mode.Disabled)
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
        self._card_width = self._room = CARD_WIDTH
        self.cards.installEventFilter(self)
        self.cards.itemClicked.connect(self._pick)
        self.cards.itemActivated.connect(self._pick)
        self.cards.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.cards, 1)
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
        if watched is self.cards and event.type() == QEvent.Type.Resize:
            self._fit_cards()
        return super().eventFilter(watched, event)

    def kinds(self) -> list[str]:
        """The parts on the page, in order."""
        return [kind for row in self._rows() if (kind := row.data(Qt.ItemDataRole.UserRole)) is not None]

    def _rows(self):
        return [self.cards.item(index) for index in range(self.cards.count())]

    def _fit_cards(self):
        """Fill the row edge to edge, with as many columns as the panel has room for."""
        room = self.cards.contentsRect().width() - self.cards.verticalScrollBar().sizeHint().width() - 1
        width = max(CARD_WIDTH, room // max(1, room // CARD_WIDTH))
        if (width, room) == (self._card_width, self._room):
            return
        self._card_width, self._room = width, room
        self._size_rows()

    def _size_rows(self):
        self.cards.setIconSize(QSize(self._card_width - 14, PICTURE_HEIGHT))
        for row in self._rows():
            if (kind := row.data(Qt.ItemDataRole.UserRole)) is None:
                row.setSizeHint(QSize(max(CARD_WIDTH, self._room), HEADING_HEIGHT))
            else:
                row.setIcon(_thumbnail(kind, theme.Theme.active_theme, self._card_width - 14)[1])
                row.setSizeHint(QSize(self._card_width, 108))

    def refresh(self, *_):
        self.cards.clear()
        fields = self.search.text().casefold().split()
        chosen = self.filter.currentData()
        for category, kinds in CATEGORIES.items():
            if chosen not in (None, category):
                continue
            names = {kind: _artwork(kind, theme.Theme.active_theme)[0] for kind in kinds}
            found = [kind for kind, name in names.items()
                     if all(field in f"{name} {category}".casefold() for field in fields)]
            if found:
                QListWidgetItem(category, self.cards).setFlags(Qt.ItemFlag.NoItemFlags)
            for kind in found:
                QListWidgetItem(names[kind], self.cards).setData(Qt.ItemDataRole.UserRole, kind)
        self._size_rows()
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
            return "Stop the simulation to add components."
        return "This circuit already has the most boards it can hold."

    def _pick(self, row):
        kind = row.data(Qt.ItemDataRole.UserRole)
        if kind is not None and self._can_place(kind):
            self.picked.emit(kind)
