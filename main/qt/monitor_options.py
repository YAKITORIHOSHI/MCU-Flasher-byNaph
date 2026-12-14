"""Option checkboxes of the Build Console and Serial Monitor, kept at the panel's bottom-left."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget


class MonitorOptionsFooter(QWidget):
    """A row under a monitor's output that starts at the left edge at every window size.

    Full labels are used while they fit on one row, shorter labels next, and on a very
    narrow pane the checkboxes wrap onto a second row. They are never squeezed into
    the header or hidden in a menu.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("monitor-options-footer")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._rows = QVBoxLayout(self)
        self._rows.setContentsMargins(10, 3, 10, 4)
        self._rows.setSpacing(2)
        self._gap = 14
        self._options: list[tuple[QCheckBox, str, str]] = []
        self._arrangement: tuple = ()

    def add_option(self, checkbox: QCheckBox, full: str, short: str) -> QCheckBox:
        checkbox.setParent(self)
        checkbox.setText(full)
        checkbox.setAccessibleName(full)
        self._options.append((checkbox, full, short))
        self._arrangement = ()
        self._fit(self.width() or 10_000)
        return checkbox

    def checkboxes(self) -> list[QCheckBox]:
        return [checkbox for checkbox, _full, _short in self._options]

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit(event.size().width())

    def _fit(self, width: int) -> None:
        if not self._options:
            return
        margins = self._rows.contentsMargins()
        room = max(1, width - margins.left() - margins.right())
        gap = self._gap

        def needed(texts):
            for (checkbox, _full, _short), text in zip(self._options, texts):
                checkbox.setText(text)
            sizes = [checkbox.sizeHint().width() for checkbox, _full, _short in self._options]
            return sizes, sum(sizes) + gap * (len(sizes) - 1)

        texts = [full for _checkbox, full, _short in self._options]
        sizes, total = needed(texts)
        if total > room:
            texts = [short for _checkbox, _full, short in self._options]
            sizes, total = needed(texts)
        rows, row, used = [], [], 0
        for index, size in enumerate(sizes):
            extra = size if not row else size + gap
            if row and used + extra > room:
                rows.append(row)
                row, used, extra = [], 0, size
            row.append(index)
            used += extra
        rows.append(row)
        arrangement = tuple(tuple(row) for row in rows)
        if arrangement != self._arrangement:
            # Each row is its own line, so a wide option on one row never widens the next.
            while self._rows.count():
                item = self._rows.takeAt(0)
                line = item.layout()
                if line is not None:
                    while line.count():
                        line.takeAt(0)
                    line.deleteLater()
            for row in rows:
                line = QHBoxLayout()
                line.setContentsMargins(0, 0, 0, 0)
                line.setSpacing(gap)
                for index in row:
                    line.addWidget(self._options[index][0], 0, Qt.AlignmentFlag.AlignVCenter)
                line.addStretch(1)  # Everything stays at the left edge.
                self._rows.addLayout(line)
            self._arrangement = arrangement
        height = margins.top() + margins.bottom() + sum(
            max(self._options[index][0].sizeHint().height() for index in row) for row in rows)
        self.setFixedHeight(height + self._rows.spacing() * (len(rows) - 1))
