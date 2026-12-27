"""Windows without a title bar or buttons: round corners, moved by any empty part of them."""
import ctypes
import math

from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen, QRegion

RADIUS = 22
GRIP = 8  # A press this close to an edge resizes a window that may change its size.

_LEFT, _TOP, _RIGHT, _BOTTOM = Qt.Edge.LeftEdge, Qt.Edge.TopEdge, Qt.Edge.RightEdge, Qt.Edge.BottomEdge
CURSORS = {
    _LEFT: Qt.CursorShape.SizeHorCursor, _RIGHT: Qt.CursorShape.SizeHorCursor,
    _TOP: Qt.CursorShape.SizeVerCursor, _BOTTOM: Qt.CursorShape.SizeVerCursor,
    _LEFT | _TOP: Qt.CursorShape.SizeFDiagCursor, _RIGHT | _BOTTOM: Qt.CursorShape.SizeFDiagCursor,
    _RIGHT | _TOP: Qt.CursorShape.SizeBDiagCursor, _LEFT | _BOTTOM: Qt.CursorShape.SizeBDiagCursor,
}


def remove_frame(window, *, resizable: bool = False) -> None:
    """Call this before the window first shows."""
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    window.setAttribute(Qt.WidgetAttribute.WA_Hover, resizable)
    window.installEventFilter(_Frame(window, resizable))


def round_corners(window, radius: int = RADIUS) -> None:
    """The last thing a window's own paintEvent does: cut its corners and draw its rim."""
    painter = QPainter(window)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if window.mask().isEmpty():
        corners = QPainterPath()
        # One pixel past the edges: at 112.5% or 150% the last pixel column is only half the window's.
        corners.addRect(QRectF(window.rect()).adjusted(-1, -1, 1, 1))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
        painter.fillPath(corners.subtracted(_sheet(window, radius=radius)), Qt.GlobalColor.black)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    painter.setPen(QPen(QColor(128, 140, 150, 110), 1))
    painter.drawPath(_sheet(window, .5, radius))
    painter.end()


def move_window(window, event) -> None:
    """A press that no control took drags the window, as its title bar did."""
    if event.button() == Qt.MouseButton.LeftButton and window.windowHandle() is not None:
        window.windowHandle().startSystemMove()


def cut_corners(window, radius: int = RADIUS) -> None:
    """Without a compositor transparent corners stay black, so the window itself gets the round shape."""
    if _fills_screen(window):
        window.clearMask()
    else:
        window.setMask(QRegion(_sheet(window, radius=radius).toFillPolygon().toPolygon()))


def edges_at(window, point, radius: int = RADIUS) -> Qt.Edge:
    """The edges that a press here moves. Along a round corner that is both of them."""
    edges = Qt.Edge(0)
    if _fills_screen(window):
        return edges
    x, y, right, bottom = point.x(), point.y(), window.width() - point.x(), window.height() - point.y()
    across, down = radius - min(x, right), radius - min(y, bottom)
    reach = GRIP
    if across > 0 and down > 0:
        reach = radius if radius - math.hypot(across, down) < GRIP else 0
    for edge, distance in ((_LEFT, x), (_TOP, y), (_RIGHT, right), (_BOTTOM, bottom)):
        if distance < reach:
            edges |= edge
    return edges


def blends_windows() -> bool:
    """Whether transparent corners show what is behind them. Only an X11 desktop without a compositor cannot."""
    if QGuiApplication.platformName() != "xcb":
        return True
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        for name, result, arguments in (
                ("XOpenDisplay", ctypes.c_void_p, [ctypes.c_char_p]),
                ("XDefaultScreen", ctypes.c_int, [ctypes.c_void_p]),
                ("XInternAtom", ctypes.c_ulong, [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]),
                ("XGetSelectionOwner", ctypes.c_ulong, [ctypes.c_void_p, ctypes.c_ulong]),
                ("XCloseDisplay", ctypes.c_int, [ctypes.c_void_p])):
            function = getattr(x11, name)
            function.restype, function.argtypes = result, arguments
        display = x11.XOpenDisplay(None)
        if not display:
            return True
        try:
            compositor = x11.XInternAtom(display, b"_NET_WM_CM_S%d" % x11.XDefaultScreen(display), False)
            return bool(x11.XGetSelectionOwner(display, compositor))
        finally:
            x11.XCloseDisplay(display)
    except (AttributeError, OSError):
        return True


def _fills_screen(window) -> bool:
    return window.isMaximized() or window.isFullScreen()


def _sheet(window, inset: float = 0, radius: int = RADIUS) -> QPainterPath:
    radius = 0 if _fills_screen(window) else radius - inset
    path = QPainterPath()
    path.addRoundedRect(QRectF(window.rect()).adjusted(inset, inset, -inset, -inset), radius, radius)
    return path


class _Frame(QObject):
    """What a frame did for its window: clean corners on every desktop, and edges that change its size."""

    def __init__(self, window, resizable):
        super().__init__(window)
        self._resizable, self._cuts = resizable, False

    def eventFilter(self, window, event):
        kind = event.type()
        if kind == QEvent.Type.Show and not event.spontaneous():
            self._cuts = not blends_windows()
        if self._cuts and kind in (QEvent.Type.Show, QEvent.Type.Resize):
            cut_corners(window)
        if not self._resizable:
            return False
        if kind == QEvent.Type.HoverMove:
            shape = CURSORS.get(edges_at(window, event.position()))
            if shape is not None:
                window.setCursor(shape)
            elif window.testAttribute(Qt.WidgetAttribute.WA_SetCursor):
                window.unsetCursor()
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            edges = edges_at(window, event.position())
            return bool(edges) and window.windowHandle().startSystemResize(edges)
        return False
