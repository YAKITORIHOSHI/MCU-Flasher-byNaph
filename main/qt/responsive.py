"""Screen-aware sizing in Qt logical pixels; Qt handles physical DPI scaling."""
import math

from PySide6.QtCore import QCoreApplication, QObject, QEvent, QRect, Qt, QTimer, Slot
from PySide6.QtGui import QGuiApplication, QCursor
from src.modules.ui_metrics import WorkArea, fit_rect, preferred_size


def native_client_size(widget, native_api):
    """Read native child bounds in the same coordinates as SetWindowPos.

    QWidget sizes are logical pixels; the Win32 parent client rectangle already
    accounts for its current monitor DPI, fractional rounding and native frame.
    Never apply a second DPR conversion to either rectangle.
    """
    left, top, right, bottom = native_api.GetClientRect(int(widget.winId()))
    return max(1, right - left), max(1, bottom - top)


def make_native(widget):
    """Give this widget its own system window, for a foreign window to live in, and only this one.

    Qt otherwise gives one to every widget above it and beside those: the toolbars, splitters and
    editor. Windows puts each on screen at its own moment, so a resize tore the workspace apart.
    """
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)
    widget.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
    widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)


def set_spacing(layout, spacing):
    """Qt lays the whole window out again after setSpacing, even for the spacing it already has."""
    if layout.spacing() != spacing:
        layout.setSpacing(spacing)


class EmbeddedGeometryWatcher(QObject):
    """Resize a native child after Qt has committed its host's geometry."""

    def __init__(self, widget, callback):
        super().__init__(widget)
        self._callback = callback
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(callback)
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show,
                            QEvent.Type.DevicePixelRatioChange,
                            QEvent.Type.ScreenChangeInternal, QEvent.Type.WinIdChange):
            self._timer.start(0)
        return False


# The gutters are as wide and high as the part of the page that show_whole_page keeps hidden.
_HIDDEN_GUTTERS = """(() => {
  const sheet = new CSSStyleSheet();
  const fit = () => {
    const hidden = 100 * (1 - Math.min(1, devicePixelRatio));
    sheet.replaceSync(hidden ? `
      html { overflow: scroll !important; scrollbar-width: auto !important; scrollbar-color: auto !important; }
      html::-webkit-scrollbar { width: calc(${hidden}vw + SCROLLBARpx) !important; height: ${hidden}vh !important;
                                background: transparent !important; }
      html::-webkit-scrollbar-thumb { border: 0 solid transparent !important; border-right-width: ${hidden}vw !important;
                                      background: #8888 padding-box !important; }
      html::-webkit-scrollbar-thumb:horizontal { background: none !important; }` : '');
  };
  fit();
  addEventListener('resize', fit);
  document.adoptedStyleSheets.push(sheet);
})()"""


def show_whole_page(view, scrollbar=0):
    """Paint all of a web page at an Interface size below 100%; call it before the page loads.

    There Chromium lays a page out for the whole view, and Qt paints only the first 87.5% of it (at
    87.5%). So the page's surface grows past its view, which clips it, and the page's own scrollbar
    gutters take up the hidden part. `scrollbar` is the visible width for a page that scrolls itself."""
    from PySide6.QtWebEngineCore import QWebEngineScript
    script = QWebEngineScript()
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    script.setSourceCode(_HIDDEN_GUTTERS.replace("SCROLLBAR", str(scrollbar)))
    view.page().scripts().insert(script)

    def fit():
        surface, ratio = view.focusProxy(), min(1, view.devicePixelRatioF())
        view.layout().setEnabled(ratio == 1)
        size = QRect(0, 0, math.ceil(view.width() / ratio), math.ceil(view.height() / ratio))
        if surface is not None and surface.geometry() != size:
            surface.setGeometry(size)

    EmbeddedGeometryWatcher(view, fit)


def active_screen(widget=None):
    if widget is not None:
        handle = widget.window().windowHandle()
        if handle is not None and handle.screen() is not None:
            return handle.screen()
        if widget.parentWidget() is not None:
            return active_screen(widget.parentWidget())
    return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()


def work_area(widget=None, screen=None):
    screen = screen or active_screen(widget)
    rect = screen.availableGeometry() if screen else QRect(0, 0, 1280, 720)
    return WorkArea(rect.x(), rect.y(), rect.width(), rect.height())


def fit_dialog(widget, preferred=(760, 580), minimum=(360, 260)):
    area = work_area(widget)
    width, height = preferred_size(area, *preferred)
    widget.setMinimumSize(min(minimum[0], width), min(minimum[1], height))
    widget.resize(width, height)
    widget.move(area.x + (area.width - width) // 2, area.y + (area.height - height) // 2)


def clamp_window(widget, screen=None):
    if widget.isMaximized() or widget.isFullScreen():
        return
    area = work_area(widget, screen)
    # Native decorations can become measurable only after the first geometry
    # change. Recheck once, keeping fitting bounded and in Qt logical pixels.
    for _ in range(2):
        client, frame = widget.geometry(), widget.frameGeometry()
        dx, dy = client.x() - frame.x(), client.y() - frame.y()
        fw = max(0, frame.width() - client.width())
        fh = max(0, frame.height() - client.height())
        widget.setMinimumSize(min(widget.minimumWidth(), max(1, area.width - fw)),
                              min(widget.minimumHeight(), max(1, area.height - fh)))
        x, y, width, height = fit_rect(frame.x(), frame.y(), frame.width(), frame.height(), area)
        rect = QRect(x + dx, y + dy, max(1, width - fw), max(1, height - fh))
        if rect == client:
            break
        widget.setGeometry(rect)


class ScreenWatcher(QObject):
    """Coalesce monitor, frame-state and font changes without idle polling."""

    def __init__(self, widget, callback=None):
        super().__init__(widget)
        self.widget, self.callback = widget, callback
        self._screen = self._handle = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._refresh)
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.FontChange,
                            QEvent.Type.DevicePixelRatioChange,
                            QEvent.Type.ScreenChangeInternal,
                            QEvent.Type.WindowStateChange):
            self._schedule()
        return False

    @Slot()
    def _schedule(self, *args):
        self._timer.start()

    @Slot()
    def _refresh(self):
        if not self.widget.isVisible():
            return
        handle = self.widget.windowHandle()
        if handle is not self._handle:
            if self._handle is not None:
                try:
                    self._handle.screenChanged.disconnect(self._schedule)
                except (RuntimeError, TypeError):
                    pass  # A recreated native window can invalidate its old handle.
            self._handle = handle
            if handle:
                handle.screenChanged.connect(self._schedule)
        screen = active_screen(self.widget)
        if screen is not self._screen:
            if self._screen:
                try:
                    for signal in (self._screen.availableGeometryChanged, self._screen.logicalDotsPerInchChanged):
                        signal.disconnect(self._schedule)
                except (RuntimeError, TypeError):
                    pass  # The previous monitor may already have been removed.
            self._screen = screen
            if screen:
                screen.availableGeometryChanged.connect(self._schedule)
                screen.logicalDotsPerInchChanged.connect(self._schedule)
        area = work_area(self.widget, screen)
        # Layouts may impose larger hints; individual forms reflow below.
        self.widget.setMinimumSize(min(self.widget.minimumWidth(), max(1, area.width - 24)),
                                   min(self.widget.minimumHeight(), max(1, area.height - 48)))
        if self.callback:
            self.callback(screen)
        clamp_window(self.widget, screen)
