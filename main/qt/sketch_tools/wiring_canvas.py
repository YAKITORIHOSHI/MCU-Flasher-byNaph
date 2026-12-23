"""Native schematic viewport with bounded, full-diagram image export."""
from __future__ import annotations

from math import ceil, sqrt

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QTransform
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from main.qt.icons import ActionButton

from .wiring_theme import drawing_theme


_ZOOM_RATIO = 1.35
_MAX_PNG_PIXELS = 8_000_000
_MAX_PNG_SIDE = 6144


def diagram_png(scene, colors, font):
    bounds = scene.bounds
    width, height = bounds.width(), bounds.height()
    scale = min(2, (_MAX_PNG_SIDE - 1) / width, (_MAX_PNG_SIDE - 1) / height,
                sqrt(_MAX_PNG_PIXELS / ((width + 1) * (height + 1))))
    image = QImage(ceil(width * scale), ceil(height * scale), QImage.Format.Format_RGB32)
    if image.isNull():
        return b""
    image.fill(QColor(colors["paper"]))
    with QPainter(image) as painter:
        painter.setFont(font)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(scale, scale)
        painter.translate(-bounds.topLeft())
        scene.paint(painter, colors, bounds)
    buffer = QBuffer()
    if buffer.open(QIODevice.OpenModeFlag.WriteOnly) and image.save(buffer, "PNG"):
        return bytes(buffer.data())
    return b""


class _Viewport(QWidget):
    trace_changed = Signal(str)
    zoom_changed = Signal(bool, bool)
    resized = Signal()

    def __init__(self, parent, *, wheel_zoom=False):
        super().__init__(parent)
        self.scene = None
        self._wheel_zoom = wheel_zoom
        self.colors = drawing_theme("light")
        self._zoom = 1.0
        self._pan = QPointF()
        self._drag = None
        self._pointer = None
        self._trace = (None, None)
        self._hover = QTimer(self)
        self._hover.setSingleShot(True)
        self._hover.setInterval(16)
        self._hover.timeout.connect(self._update_trace)
        self._wire_card = QLabel(self)
        self._wire_card.setObjectName("schematic-wire-card")
        self._wire_card.setTextFormat(Qt.TextFormat.PlainText)
        self._wire_card.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._wire_card.hide()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Sketch wiring")
        zoom_input = "the wheel" if wheel_zoom else "Control and the wheel"
        self.setAccessibleDescription(f"Use {zoom_input} to zoom. Drag to pan after zooming in.")

    def set_scene(self, scene):
        self.scene = scene
        self.fit()

    def set_colors(self, colors):
        self.colors = colors
        self._wire_card.setStyleSheet(f"""
            QLabel#schematic-wire-card {{
                background: {colors['body']}; color: {colors['ink']};
                border: 1px solid {colors['accent']}; border-radius: 6px;
                font-weight: 600; padding: 3px 7px;
            }}
        """)
        self._wire_card.adjustSize()
        self.update()

    def fit_scale(self, scene=None):
        bounds = (scene or self.scene).bounds
        return max(.001, min(1.8, (self.width() - 10) / bounds.width(), (self.height() - 10) / bounds.height()))

    def view_transform(self):
        scale = self.fit_scale() * self._zoom
        center = QPointF(self.width() / 2, self.height() / 2) + self._pan - self.scene.bounds.center() * scale
        return QTransform(scale, 0, 0, scale, center.x(), center.y())

    def fit(self):
        self._zoom = 1.0
        self._pan = QPointF()
        self._drag = None
        self.unsetCursor()
        self._clear_trace()
        self._zoom_limits()
        self.update()

    def _max_zoom(self):
        return max(5, 2.5 / self.fit_scale())

    def _zoom_limits(self):
        ready = self.scene is not None
        self.zoom_changed.emit(ready and self._zoom > 1 / _ZOOM_RATIO,
                               ready and self._zoom < self._max_zoom())

    def zoom(self, steps, anchor=None):
        if self.scene is None:
            return
        old = self.view_transform()
        self._zoom = min(self._max_zoom(), max(1 / _ZOOM_RATIO, self._zoom * _ZOOM_RATIO ** steps))
        if self._zoom <= 1.0:
            self._pan = QPointF()
        elif anchor is not None:
            point = old.inverted()[0].map(anchor)
            self._pan += anchor - self.view_transform().map(point)
        self._clear_trace()
        self._zoom_limits()
        self.update()

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor(self.colors["paper"]))
            if self.scene is None:
                return
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            transform = self.view_transform()
            painter.setWorldTransform(transform)
            visible = transform.inverted()[0].mapRect(QRectF(self.rect()))
            self.scene.paint(painter, self.colors, visible, *self._trace)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._clear_trace()
        self._zoom_limits()
        self.resized.emit()

    def wheelEvent(self, event):
        if self._wheel_zoom or event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            angle = event.angleDelta().y()
            delta = angle or event.pixelDelta().y()
            if delta:
                steps = delta / (120 if angle else 50) if self._wheel_zoom else (1 if delta > 0 else -1)
                self.zoom(steps, event.position())
            event.accept()
        else:
            event.ignore()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
            self.zoom(-1 if event.key() == Qt.Key.Key_Minus else 1)
        elif event.key() == Qt.Key.Key_0:
            self.fit()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._zoom > 1:
            self._drag = event.position() - self._pan
            self._clear_trace()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self._pan = event.position() - self._drag
            self.update()
        else:
            self._pointer = event.position()
            if not self._hover.isActive():
                self._hover.start()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.unsetCursor()

    def leaveEvent(self, event):
        self._clear_trace()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._clear_trace()
        super().hideEvent(event)

    def _clear_trace(self):
        self._pointer = None
        self._hover.stop()
        self._set_trace((None, None))

    def _update_trace(self):
        if self.scene is not None and self._pointer is not None:
            view = self.view_transform()
            point = view.inverted()[0].map(self._pointer)
            self._set_trace(self.scene.hit(point, min(7, 5 / view.m11())))
            if not self._wire_card.isHidden():
                self._position_wire_card()

    def _position_wire_card(self):
        card = self._wire_card
        x, y = self._pointer.toPoint().toTuple()
        edge = 4
        left = min(x + 12, self.width() - card.width() - edge)
        top = y + 14
        if top + card.height() + edge > self.height():
            top = y - card.height() - 12
        card.move(max(edge, left), max(edge, top))

    def _set_trace(self, trace):
        if self._trace != trace:
            self._trace = trace
            if self.scene is not None:
                self.trace_changed.emit(self.scene.describe(*trace))
            label = self.scene.wire_label(trace[0]) if self.scene is not None else ""
            self._wire_card.setText(label)
            self._wire_card.adjustSize()
            self._wire_card.setVisible(bool(label))
            self.update()


class WiringCanvas(QWidget):
    def __init__(self, parent, *, wheel_zoom=False):
        super().__init__(parent)
        self.viewport = _Viewport(self, wheel_zoom=wheel_zoom)
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setObjectName("viewer-status")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.viewport, 1)
        footer = QHBoxLayout()
        footer.setSpacing(2)
        footer.addWidget(self.status, 1)
        self.less_button = ActionButton("−", self)
        self.more_button = ActionButton("+", self)
        self.fit_button = ActionButton("Fit", self)
        for button, name in ((self.less_button, "Zoom out"), (self.more_button, "Zoom in"),
                             (self.fit_button, "Fit wiring to the pane")):
            button.setProperty("wiringZoom", True)
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setFixedSize(24 if button is not self.fit_button else 30, 25)
            footer.addWidget(button)
        self.less_button.clicked.connect(lambda: self.viewport.zoom(-1))
        self.more_button.clicked.connect(lambda: self.viewport.zoom(1))
        self.fit_button.clicked.connect(self.viewport.fit)
        self.viewport.zoom_changed.connect(self._zoom_buttons)
        self.viewport.trace_changed.connect(self._show_trace)
        layout.addLayout(footer)

    def set_scene(self, scene, mode):
        self.viewport.set_colors(drawing_theme(mode))
        self.viewport.set_scene(scene)
        self.fit_button.setEnabled(scene is not None)
        self._show_trace(scene.status if scene is not None else "")

    def _show_trace(self, text):
        notes = self.viewport.scene.notes if self.viewport.scene is not None else ()
        self.status.setText(text)
        self.status.setToolTip("\n".join((text, *notes)))

    def _zoom_buttons(self, can_zoom_out, can_zoom_in):
        self.less_button.setEnabled(can_zoom_out)
        self.more_button.setEnabled(can_zoom_in)
