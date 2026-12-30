"""Arrange the schematic by hand: drag, turn and rewire without removing anything."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QTransform

from gui import look, theme
from main.qt.sketch_tools.wiring_canvas import WiringCanvas, _Viewport, _ZOOM_RATIO

HINT = "Drag parts and wires to move them. Drag a pin's wire to another pin to rewire it. R rotates, M mirrors."


class SchematicViewport(_Viewport):
    arranged = Signal()                 # the arrangement changed and should be saved
    rewired = Signal(object, object)    # a net's end moves from one pin to another
    selection_changed = Signal(bool)
    message = Signal(str)

    SCALE = (0.1, 8.0)  # the smallest and largest scale; Fit goes below it for a diagram that needs more room

    def __init__(self, parent, *, wheel_zoom=False):
        super().__init__(parent, wheel_zoom=wheel_zoom)
        self.can_rewire = True
        self.selected = None        # ("symbol", uid) or ("wire", net)
        self._frame = QRectF()      # the area Fit shows, held still while things are dragged
        self._gesture = None
        self._start = QPointF()
        self._grip = QPointF()
        self._before = None
        self._moved = False
        self._right_panned = False
        self._target = None
        self.setAccessibleDescription(HINT + " Scroll to zoom. Drag an empty area to pan.")

    # ── view ─────────────────────────────────────────────────────────────────
    def set_scene(self, scene):
        """Show a new diagram. A hand-arranged one keeps the view and selection where they are."""
        keep = scene is not None and scene.arranged and self.scene is not None and not self._frame.isEmpty()
        self._drop_gesture()
        self.scene = scene
        if self.selected is not None and (scene is None or not self._exists(self.selected)):
            self.select(None)
        if keep:
            self._clear_trace()
            self.update()
        else:
            self.fit()

    def _exists(self, item):
        kind, key = item
        return self.scene.symbol(key) is not None if kind == "symbol" else key in self.scene.trees

    def fit(self):
        self._frame = QRectF(self.scene.bounds) if self.scene is not None else QRectF()
        super().fit()

    def fit_scale(self, scene=None):
        frame = self._frame
        return max(.001, min(1.8, (self.width() - 10) / frame.width(), (self.height() - 10) / frame.height()))

    def view_transform(self):
        scale = self.fit_scale() * self._zoom
        center = QPointF(self.width() / 2, self.height() / 2) + self._pan - self._frame.center() * scale
        return QTransform(scale, 0, 0, scale, center.x(), center.y())

    def zoom(self, steps, anchor=None):
        """Zoom toward the pointer, or around the middle, from wherever the view is."""
        if self.scene is None:
            return
        anchor = anchor if anchor is not None else QPointF(self.width() / 2, self.height() / 2)
        spot = self._point(anchor)
        smallest, largest = self._limits()
        self._zoom = min(largest, max(smallest, self._zoom * _ZOOM_RATIO ** steps))
        self._pan += anchor - self.view_transform().map(spot)
        self._clear_trace()
        self._zoom_limits()
        self.update()

    def _limits(self):
        fit = self.fit_scale()
        smallest, largest = self.SCALE
        return min(1, self._zoom, smallest / fit), max(1, self._zoom, largest / fit)

    def _zoom_limits(self):
        ready = self.scene is not None
        smallest, largest = self._limits() if ready else (1, 1)
        self.zoom_changed.emit(ready and self._zoom > smallest, ready and self._zoom < largest)

    def _point(self, position):
        return self.view_transform().inverted()[0].map(position)

    def _reach(self, pixels=6):
        return min(9, pixels / self.view_transform().m11())

    # ── actions ──────────────────────────────────────────────────────────────
    def select(self, item):
        if item != self.selected:
            self.selected = item
            self.selection_changed.emit(item is not None and item[0] == "symbol")
            self.update()

    def turn(self, *, rotation=0, mirror=False):
        if self.scene is None or self.selected is None or self.selected[0] != "symbol":
            self.message.emit("Select a component to rotate or mirror it.")
            return
        self._drop_gesture()
        self.scene.turn(self.selected[1], rotation=rotation, mirror=mirror)
        self._committed()

    def reroute(self, net):
        self._drop_gesture()
        self.scene.reroute(net)
        self._committed()

    def _committed(self):
        self._clear_trace()
        self.update()
        self.arranged.emit()

    def _drop_gesture(self):
        """Forget a drag in progress and put everything back where it was."""
        if self._gesture is not None and self._before is not None:
            self.scene.restore(self._before)
        self._gesture = self._before = self._target = None
        self._moved = False
        self._drag = None
        self.unsetCursor()
        self.update()

    # ── input ────────────────────────────────────────────────────────────────
    def mousePressEvent(self, event):
        self.setFocus()
        if self.scene is None or self._gesture is not None:
            return
        if event.button() == Qt.MouseButton.MiddleButton or (
                event.button() == Qt.MouseButton.RightButton
                and self.scene.grab(self._point(event.position()), self._reach()) is None):
            self._right_panned = event.button() == Qt.MouseButton.RightButton
            self._pan_from(event.position())
            return
        self._right_panned = False
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._clear_trace()
        self._start = event.position()
        point = self._point(event.position())
        grabbed = self.scene.grab(point, self._reach())
        if grabbed is None:
            self.select(None)
            self._pan_from(event.position())
            return
        kind, key = grabbed
        if kind == "pin":
            self.select(("wire", self.scene.pin_nets[key]))
            if not self.can_rewire:
                self.message.emit("Pause or stop the simulation to rewire.")
                return
        elif kind == "symbol":
            self.select(grabbed)
            self._grip = self.scene.symbol(key).position - point
        else:
            self.select(("wire", key[0]))
        self._gesture = grabbed
        self._before = self.scene.state()

    def _pan_from(self, position):
        self._drag = position - self._pan
        self._clear_trace()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self._pan = event.position() - self._drag
            self.update()
            return
        if self._gesture is None:
            super().mouseMoveEvent(event)
            self._show_cursor(event.position())
            return
        if not self._moved and (event.position() - self._start).manhattanLength() < 4:
            return
        self._moved = True
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self._pointer = event.position()
        self._preview(self._point(event.position()))
        self.update()

    def _preview(self, point):
        kind, key = self._gesture
        if kind == "pin":
            target = self.scene.pin_near(point, self._reach(12))
            self._target = target if target != key else None
            self._grip = point
            return
        self.scene.restore(self._before, finish=False)
        if kind == "symbol":
            self.scene.aligned(key, point + self._grip)
            self.scene.settle((key,), live=True)
        else:
            net, link, row = key
            self.scene.drag_wire(net, link, row, (point - self._point(self._start)).toTuple())

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self._show_cursor(event.position())
            return
        if self._gesture is None or event.button() != Qt.MouseButton.LeftButton:
            return
        (kind, key), moved, target, before = self._gesture, self._moved, self._target, self._before
        self._gesture = self._before = self._target = None
        self._moved = False
        self.unsetCursor()
        self.update()
        if not moved:
            return
        if kind == "pin":
            if target is not None:
                self.rewired.emit(key, target)
            return
        if kind == "symbol":  # the whole way in one step, so the wires are compared with how they were before the drag
            spot = QPointF(self.scene.symbol(key).position)
            self.scene.restore(before, finish=False)
            self.scene.symbol(key).position = spot
            self.scene.settle((key,), clear=True)
        else:
            self.scene.make_way(key[0])
        self._committed()

    def _show_cursor(self, position):
        grabbed = self.scene.grab(self._point(position), self._reach()) if self.scene is not None else None
        if grabbed is None:
            self.unsetCursor()
        elif grabbed[0] == "symbol":
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        elif grabbed[0] == "pin":
            self.setCursor(Qt.CursorShape.PointingHandCursor if self.can_rewire else Qt.CursorShape.ArrowCursor)
        else:
            net, link, row = grabbed[1]
            a, b = self.scene.trees[net].links[link].points[row:row + 2]
            self.setCursor(Qt.CursorShape.SizeHorCursor if a[0] == b[0] else Qt.CursorShape.SizeVerCursor)

    def keyPressEvent(self, event):
        shift = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        plain = not event.modifiers() & ~Qt.KeyboardModifier.ShiftModifier
        if event.key() == Qt.Key.Key_Escape and self._gesture is not None:
            self._drop_gesture()
        elif event.key() == Qt.Key.Key_R and plain:
            self.turn(rotation=-90 if shift else 90)
        elif event.key() == Qt.Key.Key_M and plain:
            self.turn(mirror=True)
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        if self.scene is None or self._gesture is not None or self._right_panned:
            return
        from main.qt.combo_popup import GlassMenu
        grabbed = self.scene.grab(self._point(QPointF(event.pos())), self._reach())
        if grabbed is None:
            return
        kind, key = grabbed
        menu = GlassMenu(self)
        if kind == "symbol":
            self.select(grabbed)
            actions = {menu.addAction("Rotate clockwise (R)"): lambda: self.turn(rotation=90),
                       menu.addAction("Rotate counterclockwise (Shift+R)"): lambda: self.turn(rotation=-90),
                       menu.addAction("Mirror horizontally (M)"): lambda: self.turn(mirror=True)}
        else:
            net = self.scene.pin_nets[key] if kind == "pin" else key[0]
            self.select(("wire", net))
            actions = {menu.addAction("Route automatically"): lambda: self.reroute(net)}
        chosen = menu.exec(event.globalPos())
        menu.deleteLater()
        if chosen in actions:
            actions[chosen]()
        event.accept()

    def leaveEvent(self, event):
        if self._gesture is None:
            super().leaveEvent(event)

    def hideEvent(self, event):
        self._drop_gesture()
        super().hideEvent(event)

    # ── painting ─────────────────────────────────────────────────────────────
    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(event.rect(), theme.map_color())
        super().paintEvent(event)
        with QPainter(self) as painter:
            look.paint_well(painter, QRectF(self.rect()))
        if self.scene is None:
            return
        accent = QColor(theme.accent())
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setWorldTransform(self.view_transform())
            if self.selected is not None and self._exists(self.selected):
                kind, key = self.selected
                if kind == "symbol":
                    symbol = self.scene.symbol(key)
                    painter.setPen(QPen(accent, 1.2, Qt.PenStyle.DashLine))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(symbol.rect.adjusted(-6, -6, 6, 6), 5, 5)
                else:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(accent)
                    for a, b in self.scene.trees[key].segments():
                        painter.drawRect(QRectF((a[0] + b[0]) / 2 - 2, (a[1] + b[1]) / 2 - 2, 4, 4))
            if self._moved and self._gesture is not None and self._gesture[0] == "pin":
                x, y = self.scene.pins[self._gesture[1]][0]
                target = self._target
                end = QPointF(*self.scene.pins[target][0]) if target is not None else self._grip
                painter.setPen(QPen(accent, 1.8, Qt.PenStyle.DashLine))
                painter.drawLine(QPointF(x, y), end)
                painter.setBrush(accent if target is not None else Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(accent, 1.6))
                painter.drawEllipse(end, 5, 5)


class SchematicCanvas(WiringCanvas):
    """The shared wiring pane with a viewport that can edit the arrangement."""

    def __init__(self, parent, *, wheel_zoom=True):
        super().__init__(parent, wheel_zoom=wheel_zoom)
        shared, self.viewport = self.viewport, SchematicViewport(self, wheel_zoom=wheel_zoom)
        self.fit_button.clicked.disconnect()
        self.layout().replaceWidget(shared, self.viewport)
        shared.hide()
        shared.setParent(None)
        shared.deleteLater()
        self.fit_button.clicked.connect(self.viewport.fit)
        self.viewport.zoom_changed.connect(self._zoom_buttons)
        self.viewport.trace_changed.connect(self._show_trace)
        self.viewport.message.connect(self._show_trace)
