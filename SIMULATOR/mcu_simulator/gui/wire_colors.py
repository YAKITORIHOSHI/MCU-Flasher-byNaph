"""The colors a wire can be given: ten to begin with, and a list that each person can change."""

import json

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QColorDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout)

from gui import theme
from main.qt.glass import GlassDialog

# The ten colors of a jumper ribbon and of the resistor code.
DEFAULTS = (("Black", "#1b1b1b"), ("Red", "#e0282e"), ("Orange", "#f07c1c"), ("Yellow", "#f2c40f"), ("Green", "#2e9e4f"),
            ("Blue", "#2470d8"), ("Purple", "#8a4fc4"), ("Brown", "#8a5a35"), ("Grey", "#8d989f"), ("White", "#f7f9fa"))
SETTING = "wire_colors"
MOST = 40


def saved_colors() -> list[tuple[str, str]]:
    """The person's list, or the ten defaults while it was never changed or cannot be read."""
    try:
        colors = [(str(name)[:40], QColor(value).name()) for name, value in json.loads(theme.saved_settings().value(SETTING))
                  if QColor(value).isValid()]
    except (TypeError, ValueError):
        return list(DEFAULTS)
    return colors[:MOST] or list(DEFAULTS)


def save_colors(colors) -> None:
    settings = theme.saved_settings()
    if tuple(colors) == DEFAULTS:
        settings.remove(SETTING)
    else:
        settings.setValue(SETTING, json.dumps(list(colors)))


def swatch(color, chosen=False) -> QIcon:
    """A rounded piece of the color. The chosen one has a ring in the accent color."""
    image = QPixmap(64, 36)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(theme.accent() if chosen else theme.muted_color()), 5 if chosen else 2))
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(image.rect()).adjusted(3, 3, -3, -3), 11, 11)
    image.setDevicePixelRatio(2)
    return QIcon(image)


def add_menu(menu, current: QColor | None):
    """Add the list to a wire's menu. The dictionary holds the color of each entry: None is the automatic one."""
    colors = menu.addMenu("Wire color")
    entries = {}
    shown = current.name() if current is not None else None
    for name, value in saved_colors():
        entry = colors.addAction(swatch(value, value == shown), name)
        entries[entry] = QColor(value)
    colors.addSeparator()
    entries[automatic := colors.addAction("Automatic color")] = None
    automatic.setEnabled(current is not None)
    return entries, colors.addAction("Edit colors…")


class WireColorsDialog(GlassDialog):
    """Adds, renames, recolors and deletes the colors of the list."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Wire colors")
        self.setModal(True)
        page = QVBoxLayout(self)
        page.setContentsMargins(20, 18, 20, 18)
        page.setSpacing(10)
        title = QLabel("Wire colors", self)
        title.setProperty("role", "title")
        page.addWidget(title)
        self.rows = QListWidget(self)
        self.rows.setAccessibleName("Wire colors")
        self.rows.setIconSize(QSize(32, 18))
        self.rows.setMinimumSize(360, 300)
        self.rows.currentItemChanged.connect(self._show_row)
        page.addWidget(self.rows, 1)
        edit = QHBoxLayout()
        self.name = QLineEdit(self)
        self.name.setMaxLength(40)
        self.name.setPlaceholderText("Name of the color")
        self.name.setAccessibleName("Name of the selected color")
        self.name.textEdited.connect(self._rename)
        self.name.editingFinished.connect(self._save)
        edit.addWidget(self.name, 1)
        self.recolor = self._button("Change color…", self._pick)
        edit.addWidget(self.recolor)
        page.addLayout(edit)
        actions = QHBoxLayout()
        self.add = self._button("Add color…", self._add)
        self.delete = self._button("Delete", self._delete)
        actions.addWidget(self.add)
        actions.addWidget(self.delete)
        actions.addWidget(self._button("Restore the ten defaults", lambda: self._fill(DEFAULTS)))
        actions.addStretch(1)
        done = self._button("Done", self.accept)
        done.setProperty("role", "primary")
        actions.addWidget(done)
        page.addLayout(actions)
        self._fill(saved_colors())

    def _button(self, text, action) -> QPushButton:
        button = QPushButton(text, self)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: action())
        return button

    def colors(self) -> list[tuple[str, str]]:
        rows = (self.rows.item(index) for index in range(self.rows.count()))
        return [(row.text().strip() or row.data(Qt.ItemDataRole.UserRole), row.data(Qt.ItemDataRole.UserRole)) for row in rows]

    def _save(self) -> None:
        save_colors(self.colors())
        self.add.setEnabled(self.rows.count() < MOST)
        self.delete.setEnabled(self.rows.count() > 1)

    def _fill(self, colors) -> None:
        self.rows.clear()
        for name, value in colors:
            self._append(name, value)
        self.rows.setCurrentRow(0)
        self._save()

    def _append(self, name, value) -> QListWidgetItem:
        row = QListWidgetItem(swatch(value), name, self.rows)
        row.setData(Qt.ItemDataRole.UserRole, value)
        return row

    def _show_row(self, row, _previous=None) -> None:
        self.name.setText(row.text() if row is not None else "")

    def _rename(self, text) -> None:
        self.rows.currentItem().setText(text)

    def _ask(self, color, title) -> QColor:
        return QColorDialog.getColor(QColor(color), self, title, QColorDialog.ColorDialogOption.DontUseNativeDialog)

    def _pick(self) -> None:
        row = self.rows.currentItem()
        color = self._ask(row.data(Qt.ItemDataRole.UserRole), f"Color of {row.text()}")
        if color.isValid():
            row.setData(Qt.ItemDataRole.UserRole, color.name())
            row.setIcon(swatch(color))
            self._save()

    def _add(self) -> None:
        color = self._ask(theme.accent(), "New wire color")
        if color.isValid():
            self.rows.setCurrentItem(self._append("New color", color.name()))
            self._save()
            self.name.setFocus()
            self.name.selectAll()

    def _delete(self) -> None:
        self.rows.takeItem(self.rows.currentRow())
        self._save()
