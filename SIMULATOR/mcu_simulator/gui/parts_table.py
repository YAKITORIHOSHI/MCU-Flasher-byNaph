"""The Components tab beside the circuit and the schematic: what the circuit is made of, counted."""

from collections import defaultdict
from dataclasses import dataclass

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QLabel, QStyledItemDelegate, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from gui import theme
from gui.canvas_items import BoardItem
from gui.component_library import _thumbnail
from gui.schematic_view import references

COLUMNS = ("", "Name", "Quantity", "Component", "Value")


@dataclass(frozen=True)
class Row:
    """Parts of one kind and value. ``kind`` is their key in the component library."""
    kind: str
    names: tuple[str, ...]
    component: str
    value: str
    quantity: int


def parts_rows(scene) -> list[Row]:
    """The boards first, then every other component in the order it was placed."""
    names, groups = references(scene), defaultdict(list)
    for uid, item in (*scene.boards.items(), *scene.part_items.items()):
        if not isinstance(item, BoardItem) and item.part.ONLY_WORDS:
            continue
        if isinstance(item, BoardItem):
            key = f"board:{item.board_key}", item.name, ""
        else:
            key = item.part.KIND, item.part.LABEL, item.part.spec()
        groups[key].append(names.get(uid, ""))
    return [Row(kind, tuple(filter(None, uids)), component, value, len(uids))
            for (kind, component, value), uids in groups.items()]


def totals(rows) -> str:
    count = sum(row.quantity for row in rows)
    return f"{count} component{'' if count == 1 else 's'} of {len(rows)} kind{'' if len(rows) == 1 else 's'}"


class _Count(QStyledItemDelegate):
    """Shows how many there are in a round badge."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.text = ""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        text, height = index.data(), 24
        badge = QRectF(option.rect.left() + 10, 0, max(height, QFontMetricsF(option.font).horizontalAdvance(text) + 14), height)
        badge.moveTop(option.rect.center().y() + .5 - height / 2)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.tile_color())
        painter.drawRoundedRect(badge, height / 2, height / 2)
        painter.setPen(QColor(theme.ink()))
        painter.setFont(option.font)
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()


class PartsTable(QWidget):
    PICTURE = QSize(80, 44)

    def __init__(self, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        page = QVBoxLayout(self)
        page.setContentsMargins(8, 8, 8, 8)
        page.setSpacing(6)
        self.summary = QLabel(self)
        self.summary.setProperty("simRole", "muted")
        page.addWidget(self.summary)
        self.table = table = QTableWidget(0, len(COLUMNS), self)
        table.setObjectName("sim-parts-table")
        table.setAccessibleName("Components of this circuit")
        table.setHorizontalHeaderLabels(COLUMNS)
        table.verticalHeader().hide()
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        table.setIconSize(self.PICTURE)
        table.verticalHeader().setDefaultSectionSize(self.PICTURE.height() + 10)
        header = table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setHighlightSections(False)
        for column in range(len(COLUMNS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch if column in (1, 3, 4)
                                        else QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, self.PICTURE.width() + 16)
        table.setColumnWidth(2, 86)
        table.setItemDelegateForColumn(2, _Count(table))
        page.addWidget(table, 1)

    def show_circuit(self, scene) -> None:
        rows = parts_rows(scene)
        self.summary.setText(totals(rows) if rows else "This circuit has no components yet.")
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            picture = QTableWidgetItem()
            picture.setIcon(_thumbnail(row.kind, theme.Theme.active_theme, *self.PICTURE.toTuple())[1])
            self.table.setItem(index, 0, picture)
            for column, text in enumerate((", ".join(row.names) or "—", str(row.quantity), row.component,
                                           row.value or "—"), 1):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(index, column, item)
