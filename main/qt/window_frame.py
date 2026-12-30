"""The app's own title bar, in place of the system's, for its windows and dialogs.

A window that people arrange (the workspace, the detached editor, Resources, the Simulator)
keeps everything the system does with a title bar: dragging, snapping, double-clicking and,
on Windows 11, the layouts over the maximize button, the shadow and round corners. A dialog is
a round sheet like the project selectors (frameless.py) with a slim bar on top.
"""
from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QDialog, QHBoxLayout, QInputDialog, QLineEdit, QMessageBox,
                               QSizePolicy, QWidget)

from main.core.theme import Theme, get_palette
from main.qt import frameless
from main.qt.frameless import GRIP, blends_windows, remove_frame, round_corners

WINDOW_BAR = 36
DIALOG_BAR = 34
WINDOW_RADIUS = 12
_CLOSE = "#c42b1c"      # Windows' own red for a close button under the pointer
_NAMES = {"minimize": "Minimize", "maximize": "Maximize", "restore": "Restore", "close": "Close"}


class CaptionButton(QAbstractButton):
    """Minimize, maximize or close, drawn as thin strokes that stay sharp at every scale."""

    def __init__(self, kind: str, bar: "TitleBar"):
        super().__init__(bar)
        self.kind, self._bar = kind, bar
        self.native_hover = False       # Windows reports the maximize button's pointer itself
        self.setObjectName(f"window-{kind}")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.name()

    def sizeHint(self) -> QSize:
        return QSize(44, self._bar.height())

    def name(self) -> None:
        kind = "restore" if self.kind == "maximize" and self.window().isMaximized() else self.kind
        self.setAccessibleName(_NAMES[kind])
        self.setToolTip("" if sys.platform == "win32" and self.kind == "maximize" else _NAMES[kind])
        self.update()

    def paintEvent(self, _event) -> None:
        ink, chip = self._bar.colors()
        hover = self.isEnabled() and (self.underMouse() or self.native_hover)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if hover:
            color = QColor(_CLOSE) if self.kind == "close" else QColor(chip)
            if self.isDown():
                color = color.darker(118)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(4, 5, -4, -5), 7, 7)
            if self.kind == "close":
                ink = QColor("#ffffff")
        ink = QColor(ink)
        if not self.isEnabled():
            ink.setAlphaF(.35)
        painter.setPen(QPen(ink, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        middle, reach = QRectF(self.rect()).center(), 4.75
        x, y = round(middle.x()) + .5, round(middle.y()) + .5
        if self.kind == "minimize":
            painter.drawLine(QPointF(x - reach, y), QPointF(x + reach, y))
        elif self.kind == "close":
            painter.drawLine(QPointF(x - reach, y - reach), QPointF(x + reach, y + reach))
            painter.drawLine(QPointF(x - reach, y + reach), QPointF(x + reach, y - reach))
        elif self.window().isMaximized():
            painter.drawRoundedRect(QRectF(x - reach, y - reach + 2.5, 7, 7), 1.5, 1.5)
            painter.drawPolyline([QPointF(x - reach + 2.5, y - reach), QPointF(x + reach, y - reach),
                                  QPointF(x + reach, y + reach - 2.5)])
        else:
            painter.drawRoundedRect(QRectF(x - reach, y - reach, 2 * reach, 2 * reach), 1.8, 1.8)
        painter.end()


class TitleBar(QWidget):
    """Icon, title, whatever the window puts beside them, and its buttons. The rest of it moves the window.

    ``icon=False`` is for a window whose toolbar has the app's logo right below the bar."""

    def __init__(self, window, *, buttons=("minimize", "maximize", "close"), height=WINDOW_BAR, colors=None, icon=True):
        super().__init__(window)
        self.setObjectName("window-title-bar")
        self.setFixedHeight(height)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._colors = colors
        self._pressed = None
        row = self.row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 5, 0)
        row.setSpacing(0)
        self._icon_room = 26 if icon and (not window.windowIcon().isNull() or height == WINDOW_BAR) else 0
        row.addSpacing(self._icon_room)
        self._slot = QHBoxLayout()
        self._slot.setContentsMargins(0, 0, 0, 0)
        self._slot.setSpacing(4)
        row.addLayout(self._slot)
        row.addStretch(1)
        self.buttons = {kind: CaptionButton(kind, self) for kind in buttons}
        for button in self.buttons.values():
            row.addWidget(button)
        actions = {"minimize": window.showMinimized, "maximize": lambda: toggle_maximized(window), "close": window.close}
        for kind, button in self.buttons.items():
            button.clicked.connect(lambda _checked=False, run=actions[kind]: run())
        window.windowTitleChanged.connect(lambda _title: self.update())
        window.windowIconChanged.connect(lambda _icon: self.update())
        window.installEventFilter(self)

    def add(self, widget) -> None:
        """Put one of the window's own controls beside the icon."""
        self._slot.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)

    def colors(self) -> tuple:
        """(ink, the chip under a hovered button)."""
        if self._colors is not None:
            return self._colors()
        from main.qt.glass import _qcolor
        from main.qt.theme import glass_tokens
        return get_palette(Theme.active_theme)["TEXT"], _qcolor(glass_tokens(Theme.active_theme)["glass_highlight"])

    def eventFilter(self, _window, event):
        if event.type() in (QEvent.Type.WindowStateChange, QEvent.Type.ActivationChange):
            for button in self.buttons.values():
                button.name()
            self.update()
        return False

    def control_at(self, point) -> QWidget | None:
        """The button or control under a point of the bar; None where the bar moves the window."""
        child = self.childAt(point)
        return child if child is not None and child is not self else None

    def paintEvent(self, _event) -> None:
        window = self.window()
        painter = QPainter(self)
        if self._icon_room and not window.windowIcon().isNull():
            size = 18
            painter.drawPixmap(12, (self.height() - size) // 2,
                               window.windowIcon().pixmap(QSize(size, size), self.devicePixelRatioF()))
        ink = QColor(self.colors()[0])
        if not window.isActiveWindow():
            ink.setAlphaF(.55)
        font = self.font()
        font.setPixelSize(12)
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(ink)
        left = self._slot.geometry().right() + 10 if self._slot.count() else 12 + self._icon_room
        right = min((button.x() for button in self.buttons.values()), default=self.width()) - 10
        title = window.windowTitle()
        metrics = painter.fontMetrics()
        wide = metrics.horizontalAdvance(title)
        # In the middle of the window where it fits there, or else beside what stands on the left.
        start = max(left, min((self.width() - wide) // 2, right - wide)) if self.height() == WINDOW_BAR else left
        if right - start > 24:
            painter.drawText(QRectF(start, 0, right - start, self.height()), Qt.AlignmentFlag.AlignVCenter,
                             metrics.elidedText(title, Qt.TextElideMode.ElideRight, int(right - start)))
        painter.end()

    def mousePressEvent(self, event) -> None:
        # The system takes the pointer over for a move, so a double-click has to stay possible first.
        self._pressed = event.position() if event.button() == Qt.MouseButton.LeftButton else None
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._pressed is not None and (event.position() - self._pressed).manhattanLength() >= 4:
            self._pressed = None
            handle = self.window().windowHandle()
            if handle is not None:
                handle.startSystemMove()

    def mouseReleaseEvent(self, _event) -> None:
        self._pressed = None

    def mouseDoubleClickEvent(self, event) -> None:
        self._pressed = None
        if event.button() == Qt.MouseButton.LeftButton and "maximize" in self.buttons:
            toggle_maximized(self.window())
            event.accept()


def toggle_maximized(window) -> None:
    window.showNormal() if window.isMaximized() else window.showMaximized()


# ── Windows that people arrange ─────────────────────────────────────────────


class FramedWindow:
    """Put before QMainWindow in a class's bases: ``frame_window`` needs its native messages on Windows."""

    _native_frame = None
    _drawn_frame = None

    if sys.platform == "win32":
        def nativeEvent(self, kind, message):
            if self._native_frame is not None:
                result = self._native_frame.message(int(message))
                if result is not None:
                    return True, result
            return False, 0

        # Qt enlarges a frameless window by hand and loses its maximized state; Windows itself knows better.
        def showMaximized(self):
            self.setWindowState(Qt.WindowState.WindowMaximized)

        def showMinimized(self):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMinimized)

        def showNormal(self):
            self.setWindowState(Qt.WindowState.WindowNoState)

        def setWindowState(self, state):
            if (self._native_frame is None or self.isFullScreen()
                    or Qt.WindowState(state) & Qt.WindowState.WindowFullScreen):
                super().setWindowState(state)
                return
            if not self.isVisible():
                self.show()
            self._native_frame.show_as(Qt.WindowState(state))

    def finish_frame(self) -> None:
        """The last thing the window's own paintEvent does."""
        if self._drawn_frame is not None:
            self._drawn_frame.paint()


def frame_window(window, bar: TitleBar) -> TitleBar:
    """Give a FramedWindow this bar and take the system's away. Call it before the window first shows."""
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    window.title_bar = bar
    if sys.platform == "win32":
        if QGuiApplication.platformName() == "windows":     # a check without a screen has no window that Windows knows
            window._native_frame = _WindowsFrame(window, bar)
    else:
        window._drawn_frame = _DrawnFrame(window)
    return bar


class _DrawnFrame(QObject):
    """Linux: round corners, a rim, and edges that change the size, whatever widget lies under them."""

    def __init__(self, window):
        super().__init__(window)
        self._window, self._handle, self._shape = window, None, None
        window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        window.installEventFilter(self)

    def paint(self) -> None:
        round_corners(self._window, WINDOW_RADIUS)

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self._window:
            if kind in (QEvent.Type.Show, QEvent.Type.WinIdChange):
                handle = self._window.windowHandle()
                if handle is not None and handle is not self._handle:
                    self._handle = handle
                    handle.installEventFilter(self)
            if kind in (QEvent.Type.Show, QEvent.Type.Resize, QEvent.Type.WindowStateChange) and not blends_windows():
                frameless.cut_corners(self._window, WINDOW_RADIUS)
            if kind in (QEvent.Type.Hide, QEvent.Type.Leave, QEvent.Type.WindowDeactivate):
                self._show_shape(None)
            return False
        if kind == QEvent.Type.MouseMove and event.buttons() == Qt.MouseButton.NoButton:
            edges = frameless.edges_at(self._window, event.position(), WINDOW_RADIUS)
            self._show_shape(frameless.CURSORS.get(edges))
            return bool(edges)
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick) and event.button() == Qt.MouseButton.LeftButton:
            edges = frameless.edges_at(self._window, event.position(), WINDOW_RADIUS)
            if edges:
                self._show_shape(None)
                self._handle.startSystemResize(edges)
                return True
        elif kind == QEvent.Type.Leave:
            self._show_shape(None)
        return False

    def _show_shape(self, shape) -> None:
        """One override cursor at most, so that the widgets below keep their own."""
        if shape == self._shape:
            return
        if self._shape is not None:
            QGuiApplication.restoreOverrideCursor()
        if shape is not None:
            QGuiApplication.setOverrideCursor(shape)
        self._shape = shape


_WM_NCCALCSIZE, _WM_NCHITTEST = 0x83, 0x84
_WM_NCMOUSEMOVE, _WM_NCLBUTTONDOWN, _WM_NCLBUTTONUP, _WM_NCLBUTTONDBLCLK, _WM_NCMOUSELEAVE = 0xA0, 0xA1, 0xA2, 0xA3, 0x2A2
_HTCAPTION, _HTMAXBUTTON = 2, 9
_HT_EDGES = {(-1, -1): 13, (0, -1): 12, (1, -1): 14, (-1, 0): 10, (1, 0): 11, (-1, 1): 16, (0, 1): 15, (1, 1): 17}


class _Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_long) for name in ("left", "top", "right", "bottom")]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("monitor", _Rect), ("work", _Rect), ("flags", ctypes.c_ulong)]


class _Message(ctypes.Structure):
    _fields_ = [("window", ctypes.c_void_p), ("message", ctypes.c_uint), ("wparam", ctypes.c_size_t),
                ("lparam", ctypes.c_ssize_t), ("time", ctypes.c_ulong), ("x", ctypes.c_long), ("y", ctypes.c_long)]


class _WindowsFrame(QObject):
    """A window with the system's frame styles, whose client area covers the frame.

    Windows then still snaps, animates, shadows and rounds it, and asks where its caption,
    edges and maximize button are (WM_NCHITTEST).
    """

    def __init__(self, window, bar):
        super().__init__(window)
        self._window, self._bar, self._styled = window, bar, 0
        window.installEventFilter(self)

    def eventFilter(self, _window, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.WinIdChange) and self._window.windowHandle() is not None:
            self._style(int(self._window.winId()))
        return False

    def _style(self, hwnd: int) -> None:
        user, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
        user.GetWindowLongPtrW.argtypes, user.GetWindowLongPtrW.restype = (ctypes.c_void_p, ctypes.c_int), ctypes.c_ssize_t
        user.SetWindowLongPtrW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t)
        # WS_CAPTION, WS_SYSMENU, WS_THICKFRAME, WS_MINIMIZEBOX and WS_MAXIMIZEBOX
        wanted = 0x00C00000 | 0x00080000 | 0x00040000 | 0x00020000 | 0x00010000
        style = user.GetWindowLongPtrW(hwnd, -16)
        if hwnd == self._styled and style & wanted == wanted:
            return
        self._styled = hwnd
        user.SetWindowLongPtrW(hwnd, -16, (style | wanted) & ~0x80000000)      # not WS_POPUP
        margins = (ctypes.c_int * 4)(0, 0, 0, 1)        # One line of frame is enough for the shadow.
        dwm.DwmExtendFrameIntoClientArea(ctypes.c_void_p(hwnd), ctypes.byref(margins))
        corners = ctypes.c_int(2)                       # DWMWCP_ROUND; Windows 10 does not know it.
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(corners), 4)
        user.SetWindowPos.argtypes = (ctypes.c_void_p, ctypes.c_void_p, *(ctypes.c_int,) * 4, ctypes.c_uint)
        user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)     # same place and size, SWP_FRAMECHANGED

    def show_as(self, state) -> None:
        """Minimize, maximize or restore as the system's own buttons would."""
        minimized = bool(state & Qt.WindowState.WindowMinimized)
        maximized = bool(state & Qt.WindowState.WindowMaximized)
        # SW_MINIMIZE, SW_SHOWMAXIMIZED, SW_SHOWNORMAL
        ctypes.windll.user32.ShowWindow(ctypes.c_void_p(int(self._window.winId())), 6 if minimized else 3 if maximized else 1)

    def message(self, address: int):
        """The answer to one native message, or None for Qt's own."""
        message = _Message.from_address(address)
        kind = message.message
        if kind == _WM_NCCALCSIZE:
            return self._client_area(message)
        if kind == _WM_NCHITTEST:
            return self._hit(message)
        if kind in (_WM_NCMOUSEMOVE, _WM_NCMOUSELEAVE):
            self._hover(kind == _WM_NCMOUSEMOVE and message.wparam == _HTMAXBUTTON)
        elif kind in (_WM_NCLBUTTONDOWN, _WM_NCLBUTTONDBLCLK, _WM_NCLBUTTONUP) and message.wparam == _HTMAXBUTTON:
            button = self._bar.buttons.get("maximize")
            if button is not None:
                down = kind != _WM_NCLBUTTONUP
                pressed = button.isDown()
                button.setDown(down)
                if pressed and not down:
                    button.click()
                return 0
        return None

    def _client_area(self, message):
        """All of the window, and while maximized all of the screen's work area but nothing past it."""
        user = ctypes.windll.user32
        hwnd = ctypes.c_void_p(message.window)
        rect = _Rect.from_address(message.lparam)       # Also the first of NCCALCSIZE_PARAMS
        if user.IsZoomed(hwnd):
            user.MonitorFromWindow.restype = ctypes.c_void_p
            info = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
            if user.GetMonitorInfoW(ctypes.c_void_p(user.MonitorFromWindow(hwnd, 2)), ctypes.byref(info)):
                rect.left, rect.top = max(rect.left, info.work.left), max(rect.top, info.work.top)
                rect.right, rect.bottom = min(rect.right, info.work.right), min(rect.bottom, info.work.bottom)
                if rect.bottom == info.monitor.bottom:
                    rect.bottom -= 1        # Room for the pointer to call up a taskbar that hides itself.
        return 0

    def _hit(self, message):
        user = ctypes.windll.user32
        x, y = ctypes.c_short(message.lparam & 0xFFFF).value, ctypes.c_short(message.lparam >> 16 & 0xFFFF).value
        rect = _Rect()
        user.GetWindowRect(ctypes.c_void_p(message.window), ctypes.byref(rect))
        ratio = self._window.devicePixelRatioF()
        if not user.IsZoomed(ctypes.c_void_p(message.window)) and not self._window.isFullScreen():
            grip = round(GRIP * ratio)
            across = -1 if x < rect.left + grip else 1 if x >= rect.right - grip else 0
            down = -1 if y < rect.top + max(4, grip // 2) else 1 if y >= rect.bottom - grip else 0
            if across or down:
                return _HT_EDGES[across, down]
        point = QPoint(x, y)
        corner = _Rect()
        user.ClientToScreen(ctypes.c_void_p(message.window), ctypes.byref(corner))
        point = QPoint(int((x - corner.left) / ratio), int((y - corner.top) / ratio))
        bar = self._bar
        if not bar.isVisible() or bar.window() is not self._window:
            return None
        point = bar.mapFrom(self._window, point)
        if not bar.rect().contains(point):
            return None
        control = bar.control_at(point)
        if control is None:
            return _HTCAPTION
        return _HTMAXBUTTON if control is bar.buttons.get("maximize") and control.isEnabled() else None

    def _hover(self, over: bool) -> None:
        button = self._bar.buttons.get("maximize")
        if button is not None and button.native_hover != over:
            button.native_hover = over
            if not over:
                button.setDown(False)
            button.update()


# ── Dialogs ─────────────────────────────────────────────────────────────────


class _MessageSheet(QObject):
    """Paints a message box, which has no paintEvent of ours, as a round sheet in the app's color."""

    def eventFilter(self, box, event):
        if event.type() == QEvent.Type.Show and box.layout().menuBar() is None:
            box.layout().setMenuBar(box.title_bar)      # Qt lays a message box out anew with each style.
        if event.type() != QEvent.Type.Paint:
            return False
        painter = QPainter(box)
        painter.fillRect(box.rect(), QColor(get_palette(Theme.active_theme)["BG_DARK"]))
        painter.end()
        round_corners(box)
        return True


def frame_dialog(dialog, *, colors=None, fixed=False) -> TitleBar | None:
    """Give a dialog the app's own bar before it first shows. One without a frame already stays as it is."""
    layout = dialog.layout()
    if (getattr(dialog, "title_bar", None) is not None or layout is None or layout.menuBar() is not None
            or dialog.windowFlags() & Qt.WindowType.FramelessWindowHint or not dialog.isWindow()):
        return None
    fixed = fixed or dialog.minimumSize() == dialog.maximumSize()
    can_maximize = bool(dialog.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint) and not fixed
    can_minimize = bool(dialog.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint)
    kinds = [kind for kind, wanted in (("minimize", can_minimize), ("maximize", can_maximize), ("close", True)) if wanted]
    size, least, most = dialog.size(), dialog.minimumSize(), dialog.maximumSize()
    remove_frame(dialog, resizable=not fixed)
    bar = dialog.title_bar = TitleBar(dialog, buttons=kinds, height=DIALOG_BAR, colors=colors)
    # The bar takes the place of the system's, which was not part of the dialog's size.
    dialog.layout().setMenuBar(bar)     # A message box made a new layout with the flags.
    from main.qt.responsive import work_area
    room = work_area(dialog).height
    if most.height() < 16777215:
        dialog.setMaximumHeight(most.height() + DIALOG_BAR)
    if least.height():
        dialog.setMinimumHeight(min(least.height() + DIALOG_BAR, room))
    if dialog.testAttribute(Qt.WidgetAttribute.WA_Resized):
        place = dialog.pos()
        dialog.resize(size.width(), min(size.height() + DIALOG_BAR, room))
        if dialog.testAttribute(Qt.WidgetAttribute.WA_Moved):
            dialog.move(place.x(), max(work_area(dialog).y, place.y() - DIALOG_BAR // 2))
    return bar


class FramedDialog:
    """Put before QDialog in a class's bases: its bar comes when it is first shown."""

    def setVisible(self, visible):
        if visible:
            frame_dialog(self, colors=getattr(self, "title_colors", None))
        super().setVisible(visible)

    def finish_frame(self) -> None:
        """The last thing the dialog's own paintEvent does."""
        if getattr(self, "title_bar", None) is not None:
            round_corners(self)


class SheetDialog(FramedDialog, QDialog):
    """A plain dialog in the app's color, under the app's own bar."""

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(get_palette(Theme.active_theme)["BG_DARK"]))
        painter.end()
        self.finish_frame()


def _framed_box(box):
    box.sizeHint()      # An input box makes its layout only when it is first asked for its size.
    if frame_dialog(box, fixed=True) is not None:
        box.installEventFilter(_MessageSheet(box))
    return box


def frame_message_boxes() -> None:
    """Qt's own message and input boxes get the app's bar too. Call it once, before the first window."""
    if getattr(QMessageBox, "_app_frame", False):
        return
    QMessageBox._app_frame = True
    run, show, input_run = QMessageBox.exec, QMessageBox.open, QInputDialog.exec
    QMessageBox.exec = lambda self: run(_framed_box(self))
    QMessageBox.open = lambda self, *slots: show(_framed_box(self), *slots)
    QInputDialog.exec = lambda self: input_run(_framed_box(self))

    def ask(icon, usual=QMessageBox.StandardButton.Ok):
        def shown(parent, title, text, buttons=usual,
                  defaultButton=QMessageBox.StandardButton.NoButton):
            box = QMessageBox(icon, title, text, buttons, parent)
            if defaultButton != QMessageBox.StandardButton.NoButton:
                box.setDefaultButton(defaultButton)
            answer = QMessageBox.StandardButton(box.exec())
            box.deleteLater()
            return answer
        return staticmethod(shown)
    kinds = QMessageBox.Icon
    QMessageBox.information = ask(kinds.Information)
    QMessageBox.question = ask(kinds.Question, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    QMessageBox.warning, QMessageBox.critical = ask(kinds.Warning), ask(kinds.Critical)

    def text_input(parent, title, label, echo=QLineEdit.EchoMode.Normal, text="", *_more):
        box = QInputDialog(parent)
        box.setWindowTitle(title)
        box.setLabelText(label)
        box.setTextEchoMode(echo)
        box.setTextValue(text)
        accepted = box.exec() == QDialog.DialogCode.Accepted
        value = box.textValue() if accepted else ""
        box.deleteLater()
        return value, accepted
    QInputDialog.getText = staticmethod(text_input)
