"""The workspace on the right as a drawer that slides out of the way, and the slim handle that moves it."""

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolButton, QWidget

from gui import theme
from main.qt.motion import motion_enabled

SLIDE_MS = 240


class _Handle(QToolButton):
    """An arrow on a slim sheet. It points to where the workspace goes."""

    WIDTH, HEIGHT = 16, 56

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.closed = False

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        lit = self.underMouse() or self.hasFocus()
        painter.setPen(QPen(QColor(theme.accent() if lit else theme.muted_color()), 1))
        painter.setBrush(theme.map_color())
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 5, 5)
        tip = 3 if self.closed else -3
        center = QRectF(self.rect()).center()
        arrow = QPainterPath(center + QPointF(tip * .7, -7))
        arrow.lineTo(center - QPointF(tip * .7, 0))
        arrow.lineTo(center + QPointF(tip * .7, 7))
        pen = QPen(QColor(theme.accent() if lit else theme.ink()), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(arrow)


class Drawer(QWidget):
    """Holds ``panel`` at the right end of a splitter. The panel keeps its width while the drawer covers it."""

    closing = Signal()  # before anything moves

    def __init__(self, splitter, panel, least: int):
        super().__init__(splitter)
        theme.no_background(self)
        self.setObjectName("sim-drawer")
        self.panel, self._splitter, self._least = panel, splitter, least
        panel.setParent(self)
        self.setMinimumWidth(least)
        self.closed = False
        self._open_width = least
        self._slide = None
        self.handle = _Handle(splitter.parentWidget())
        self.handle.clicked.connect(self.toggle)
        splitter.splitterMoved.connect(lambda *_: self.place_handle())
        self._name_handle()

    def toggle(self) -> None:
        self.set_closed(not self.closed)

    def set_closed(self, closed: bool) -> None:
        if closed == self.closed:
            return
        if closed:
            self.closing.emit()
            if self._slide is None:
                self._open_width = max(self._least, self.width())
        self.closed = self.handle.closed = closed
        self._name_handle()
        if self._slide is not None:
            self._slide.stop()
        self.setMinimumWidth(0)
        self.show()
        slide = self._slide = QVariantAnimation(self)
        slide.setStartValue(self.width())
        slide.setEndValue(0 if closed else self._open_width)
        slide.setDuration(SLIDE_MS if motion_enabled() and self.window().isVisible() else 0)
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        slide.valueChanged.connect(self._reach)
        slide.finished.connect(self._rest)
        slide.start()

    def _reach(self, width) -> None:
        self._splitter.setSizes([max(0, sum(self._splitter.sizes()) - width), width])
        self.place_handle()

    def _rest(self) -> None:
        slide, self._slide = self._slide, None
        slide.deleteLater()
        if self.closed:
            self.hide()
        else:
            self.setMinimumWidth(self._least)
            self._reach(self._open_width)
        self.place_handle()

    def _name_handle(self) -> None:
        text = "Show the workspace" if self.closed else "Hide the workspace"
        self.handle.setToolTip(text)
        self.handle.setAccessibleName(text)

    def place_handle(self) -> None:
        """On the edge between the map and the workspace, halfway down."""
        area = self._splitter.geometry()
        edge = area.right() + 1 if self.isHidden() else area.left() + self.x()
        self.handle.move(edge - self.handle.WIDTH, area.top() + (area.height() - self.handle.HEIGHT) // 2)
        self.handle.raise_()
        self.handle.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Never narrower than it will be: a terminal in there would lay its text out twice.
        kept = self._open_width if self._slide is not None or self.width() < self._least else self._least
        self.panel.setGeometry(0, 0, max(self.width(), kept), self.height())
        self.place_handle()
