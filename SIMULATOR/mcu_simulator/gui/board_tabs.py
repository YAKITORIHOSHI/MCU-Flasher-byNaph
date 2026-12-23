"""A row of tabs with full names and sideways scrolling: the boards, and the files of a sketch."""

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QTabBar


class _Tabs(QTabBar):
    def __init__(self, row):
        super().__init__()
        self._row = row

    def wheelEvent(self, event):
        self._row.wheelEvent(event)  # scroll the row instead of switching tabs


class BoardTabs(QScrollArea):
    MARGIN = 8

    def __init__(self, parent=None, *, name="sim-board-tabs", label="Board sketch and serial monitor"):
        super().__init__(parent)
        self.setObjectName("sim-board-scroll")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setViewportMargins(self.MARGIN, 0, self.MARGIN, 0)
        self.bar = _Tabs(self)
        self.bar.setObjectName(name)
        self.bar.setAccessibleName(label)
        self.bar.setExpanding(False)
        self.bar.setDrawBase(False)
        self.bar.setElideMode(Qt.TextElideMode.ElideNone)
        self.bar.setUsesScrollButtons(False)
        self.setWidget(self.bar)
        self.viewport().setAutoFillBackground(False)
        self.bar.setAutoFillBackground(False)
        self.bar.currentChanged.connect(self.reveal)
        self.horizontalScrollBar().rangeChanged.connect(lambda *_: self.updateGeometry())

    def fit(self) -> None:
        """Resize the row after its tabs or the theme change."""
        self.bar.resize(self.bar.sizeHint())
        self.updateGeometry()
        self.reveal(self.bar.currentIndex())

    def reveal(self, index: int) -> None:
        if index >= 0:
            tab = self.bar.tabRect(index)
            self.ensureVisible(tab.left(), 0, 24, 0)
            self.ensureVisible(tab.right(), 0, 24, 0)

    def sizeHint(self) -> QSize:
        scroll = self.horizontalScrollBar()
        overflow = scroll.sizeHint().height() if scroll.maximum() > scroll.minimum() else 0
        return QSize(200, self.bar.sizeHint().height() + overflow)

    def minimumSizeHint(self) -> QSize:
        return QSize(80, self.sizeHint().height())

    def wheelEvent(self, event):
        pixels, angle = event.pixelDelta(), event.angleDelta()
        delta = (pixels.x() or pixels.y()) or (angle.x() or angle.y()) / 2
        scroll = self.horizontalScrollBar()
        scroll.setValue(scroll.value() - round(delta))
        event.accept()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange and hasattr(self, "bar"):
            self.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reveal(self.bar.currentIndex())
