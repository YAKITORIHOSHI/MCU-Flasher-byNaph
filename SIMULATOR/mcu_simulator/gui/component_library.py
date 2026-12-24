"""The component picker shares the artwork used by the circuit canvas."""

from functools import lru_cache

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QGridLayout, QLabel, QLineEdit, QListView,
                               QListWidget, QListWidgetItem, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from gui import theme
from gui.canvas_items import BoardItem, make_part_item
from sim.esp32 import ESP_BOARDS
from sim.parts import create_part
from sim.parts.basic import BREADBOARD_VARIANTS, BreadboardPart
from sim.parts.diodes import DIODES
from sim.parts.integrated import MODELS, SUPPLIES


CATEGORIES = {
    "Boards": ("board:uno", *(f"board:{key}" for key in ESP_BOARDS)),
    "Basic": ("led", "rgbled", "resistor", "button", "pot", "buzzer"),
    "Diodes": tuple(diode.KIND for diode in DIODES),
    "IC": tuple(model.kind for model in MODELS),
    "Sensors": ("ldr", "dht22", "hcsr04"),
    "Displays": ("oled", "lcd"),
    "Motors": ("servo", "servo-360"),
    "Power": tuple(supply.KIND for supply in SUPPLIES),
    "Breadboards": (*(cls.KIND for cls in BREADBOARD_VARIANTS), BreadboardPart.KIND),
}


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
    art = item.wire_body()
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
def _thumbnail(kind, mode, width):
    """The component's picture on a panel as wide as its card."""
    name, art = _artwork(kind, mode)

    def picture(opacity):
        image = QPixmap(2 * width, art.height())
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.pane_bg()))
            painter.drawRoundedRect(image.rect(), 14, 14)
            painter.setOpacity(opacity)
            painter.drawPixmap((image.width() - art.width()) // 2, 0, art)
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
        self._category = "All"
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

        filters = QGridLayout()
        filters.setSpacing(4)
        self.categories = QButtonGroup(self)
        for index, name in enumerate(("All", *CATEGORIES)):
            button = QToolButton(self)
            button.setText(name)
            button.setCheckable(True)
            button.setChecked(name == self._category)
            button.setObjectName("sim-component-filter")
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda _checked, category=name: self._filter(category))
            self.categories.addButton(button)
            filters.addWidget(button, index // 3, index % 3)
        layout.addLayout(filters)

        self.cards = QListWidget(self)
        self.cards.setObjectName("sim-library")
        self.cards.setAccessibleName("Component library")
        self.cards.setViewMode(QListView.ViewMode.IconMode)
        self.cards.setMovement(QListView.Movement.Static)
        self.cards.setResizeMode(QListView.ResizeMode.Adjust)
        self.cards.setWrapping(True)
        self.cards.setWordWrap(True)
        self.cards.setUniformItemSizes(True)
        self._card_width = CARD_WIDTH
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

    def _filter(self, category):
        self._category = category
        for button in self.categories.buttons():
            button.setChecked(button.text() == category)
        self.refresh()

    def eventFilter(self, watched, event):
        if watched is self.cards and event.type() == QEvent.Type.Resize:
            self._fit_cards()
        return super().eventFilter(watched, event)

    def _fit_cards(self):
        """Fill the row edge to edge, with as many columns as the panel has room for."""
        room = self.cards.contentsRect().width() - self.cards.verticalScrollBar().sizeHint().width() - 1
        width = max(CARD_WIDTH, room // max(1, room // CARD_WIDTH))
        if width == self._card_width and self.cards.gridSize().width() == width:
            return
        self._card_width = width
        self.cards.setIconSize(QSize(width - 14, PICTURE_HEIGHT))
        self.cards.setGridSize(QSize(width, 108))
        for index in range(self.cards.count()):
            row = self.cards.item(index)
            row.setIcon(_thumbnail(row.data(Qt.ItemDataRole.UserRole), theme.Theme.active_theme, width - 14)[1])
            row.setSizeHint(QSize(width - 4, 104))

    def refresh(self):
        self.cards.clear()
        fields = self.search.text().casefold().split()
        for category, kinds in CATEGORIES.items():
            if self._category not in ("All", category):
                continue
            for kind in kinds:
                name, icon = _thumbnail(kind, theme.Theme.active_theme, self._card_width - 14)
                if not all(field in f"{name} {category}".casefold() for field in fields):
                    continue
                row = QListWidgetItem(icon, name, self.cards)
                row.setSizeHint(QSize(self._card_width - 4, 104))
                row.setData(Qt.ItemDataRole.UserRole, kind)
        self.update_availability(self._can_place)

    def update_availability(self, can_place):
        self._can_place = can_place
        for index in range(self.cards.count()):
            row = self.cards.item(index)
            flag = Qt.ItemFlag.ItemIsEnabled
            flags = row.flags()
            kind = row.data(Qt.ItemDataRole.UserRole)
            available = can_place(kind)
            row.setFlags((flags | flag) if available else (flags & ~flag))
            row.setToolTip("" if available else self._unavailable(kind))

    def _unavailable(self, kind):
        if not self._editable():
            return "Stop the simulation to add components."
        return "This circuit already has the most boards it can hold."

    def _pick(self, row):
        kind = row.data(Qt.ItemDataRole.UserRole)
        if self._can_place(kind):
            self.picked.emit(kind)
