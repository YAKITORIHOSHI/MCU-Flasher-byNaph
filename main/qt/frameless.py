"""Setup windows without a title bar or buttons: round corners, moved by any empty part of them."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen

RADIUS = 22


def remove_frame(window) -> None:
    """Call this before the window first shows."""
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


def round_corners(window) -> None:
    """The last thing a window's own paintEvent does: cut its corners and draw its rim."""
    area = QRectF(window.rect())
    corners, sheet, rim = QPainterPath(), QPainterPath(), QPainterPath()
    corners.addRect(area)
    sheet.addRoundedRect(area, RADIUS, RADIUS)
    rim.addRoundedRect(area.adjusted(.5, .5, -.5, -.5), RADIUS - .5, RADIUS - .5)
    painter = QPainter(window)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
    painter.fillPath(corners.subtracted(sheet), Qt.GlobalColor.black)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    painter.setPen(QPen(QColor(128, 140, 150, 110), 1))
    painter.drawPath(rim)
    painter.end()


def move_window(window, event) -> None:
    """A press that no control took drags the window, as its title bar did."""
    if event.button() == Qt.MouseButton.LeftButton and window.windowHandle() is not None:
        window.windowHandle().startSystemMove()
