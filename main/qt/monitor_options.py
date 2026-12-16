"""Option checkboxes of the Build Console and Serial Monitor, kept at the panel's bottom-left."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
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
        # Even margins, and the rows centred between them (see _fit), so the row sits
        # in the middle of its strip at every interface size and on small screens. The
        # strip stays at 6 px of margin: more cut it off on 800x600 and 200% scaled screens.
        self._rows.setContentsMargins(10, 3, 10, 3)
        self._rows.setSpacing(0)
        self._row_gap = 2
        self._gap = 14
        self._options: list[tuple[QCheckBox, str, str]] = []
        self._trailing: QWidget | None = None
        self._arrangement: tuple = ()

    def add_option(self, checkbox: QCheckBox, full: str, short: str) -> QCheckBox:
        checkbox.setParent(self)
        checkbox.setText(full)
        checkbox.setAccessibleName(full)
        checkbox.installEventFilter(self)
        self._options.append((checkbox, full, short))
        self._arrangement = ()
        self._fit(self.width() or 10_000)
        return checkbox

    def set_trailing(self, widget: QWidget) -> None:
        """A widget at the bottom-right, at the end of the last row of options."""
        widget.setParent(self)
        widget.installEventFilter(self)
        self._trailing = widget
        self.refit()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        # A smaller interface size or another screen changes the font after the first fit:
        # measure again, or the old, taller height leaves the row high in its strip.
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.refit()

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.refit()
        return super().eventFilter(watched, event)

    def refit(self) -> None:
        self._arrangement = ()
        self._fit(self.width() or 10_000)

    def checkboxes(self) -> list[QCheckBox]:
        return [checkbox for checkbox, _full, _short in self._options]

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit(event.size().width())

    def _fit(self, width: int) -> None:
        if not self._options:
            return
        margins = self._rows.contentsMargins()
        gap = self._gap
        trailing = self._trailing.sizeHint() if self._trailing is not None else None
        room = max(1, width - margins.left() - margins.right() - (trailing.width() + gap if trailing else 0))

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
        arrangement = (tuple(tuple(row) for row in rows), trailing.width() if trailing else 0)
        if arrangement != self._arrangement:
            # Each row is its own line, so a wide option on one row never widens the next.
            while self._rows.count():
                item = self._rows.takeAt(0)
                line = item.layout()
                if line is not None:
                    while line.count():
                        line.takeAt(0)
                    line.deleteLater()
            while self._rows.count():
                self._rows.takeAt(0)  # Stretches from the last fit.
            self._rows.addStretch(1)
            for number, row in enumerate(rows):
                if number:
                    # Only between rows: layout spacing would also fall beside both stretches.
                    self._rows.addSpacing(self._row_gap)
                line = QHBoxLayout()
                line.setContentsMargins(0, 0, 0, 0)
                line.setSpacing(gap)
                for index in row:
                    line.addWidget(self._options[index][0], 0, Qt.AlignmentFlag.AlignVCenter)
                line.addStretch(1)  # Everything stays at the left edge.
                if self._trailing is not None and number == len(rows) - 1:
                    line.addWidget(self._trailing, 0, Qt.AlignmentFlag.AlignVCenter)
                self._rows.addLayout(line)
            self._rows.addStretch(1)  # Equal room above and below: the rows sit in the middle.
            self._arrangement = arrangement
        lines = [max(self._options[index][0].sizeHint().height() for index in row) for row in rows]
        if self._trailing is not None and self._trailing.height() != lines[-1]:
            # No taller than its row of options: on a short pane every pixel is the output's.
            self._trailing.setFixedHeight(lines[-1])
        height = margins.top() + margins.bottom() + sum(lines)
        self.setFixedHeight(height + self._row_gap * (len(rows) - 1))
