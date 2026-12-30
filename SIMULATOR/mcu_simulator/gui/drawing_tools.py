"""The tools that float over the map while a person draws on it: pen, pencil, marker, eraser, their size, the color, undo and redo."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from gui import theme
from gui.build_status import _Sheet
from gui.canvas_items import make_part_item
from gui.note_items import DrawingItem, _layers, without_lost
from gui.wire_colors import saved_colors, swatch
from sim.parts import create_part
from sim.parts.base import DATA_LIMIT
from sim.parts.notes import Stroke, settled

EDGE = 8
# Its name, what it is for, and the size that it starts with. Sizes are in units of the map, like those of the parts.
TOOLS = {"pen": ("Pen", "a clear line", 4), "pencil": ("Pencil", "a grainy line", 2),
         "marker": ("Marker", "a wide line that shows what is below it", 18), "eraser": ("Eraser", "takes away only what is under the pointer", 26)}
MOST = 100  # the largest size
ICONS = {
    "pen": "M4 20l1.2-5L16.4 3.8a1.7 1.7 0 0 1 2.4 0l1.4 1.4a1.7 1.7 0 0 1 0 2.4L9 18.8 4 20Z M14.5 5.7l3.8 3.8",
    "pencil": "M12 22 7.5 15V3.5h9V15L12 22Z M7.5 15h9 M10.5 3.5V15 M13.5 3.5V15 M11 20.2h2",
    "marker": "M9 21v-4.5L7 14V8h10v6l-2 2.5V19l-6 2Z M7 11h10 M9 8V4h6v4",
    "eraser": "M8.5 20 3.8 15.3a1.6 1.6 0 0 1 0-2.3l9.2-9.2a1.6 1.6 0 0 1 2.3 0l4.9 4.9a1.6 1.6 0 0 1 0 2.3L11 20H8.5Z M8.6 8.2l7.2 7.2 M11 20h9",
    "undo": "M8 5 3.5 9.5 8 14 M4 9.5h10a5.5 5.5 0 0 1 0 11h-4", "redo": "M16 5l4.5 4.5L16 14 M20 9.5H10a5.5 5.5 0 0 0 0 11h4",
}


def _icon(name: str) -> QIcon:
    icon = QIcon()
    for state, ink in (QIcon.Mode.Normal, theme.Theme.TEXT_BRIGHT), (QIcon.Mode.Disabled, theme.muted_color()):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{ICONS[name]}" fill="none" stroke="{QColor(ink).name()}" '
               'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>')
        image = QPixmap(40, 40)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            QSvgRenderer(svg.encode()).render(painter)
        image.setDevicePixelRatio(2)
        icon.addPixmap(image, state)
    return icon


class ColorField(QWidget):
    """Every color: from red to red across, and from white over the full color to black down."""
    picked = Signal(QColor)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(236, 92)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName("Color")
        self.color = QColor()

    def show_color(self, color: QColor) -> None:
        self.color = QColor(color)
        self.update()

    def spot(self) -> QPointF:
        hue, full, bright, _ = self.color.getHsvF()
        return QPointF(max(0.0, hue) * self.width(), (full / 2 if bright > .999 else 1 - bright / 2) * self.height())

    def at(self, spot: QPointF) -> QColor:
        across, down = (min(1.0, max(0.0, place / size)) for place, size in ((spot.x(), self.width()), (spot.y(), self.height())))
        return QColor.fromHsvF(min(across, .9999), min(1.0, 2 * down), min(1.0, 2 - 2 * down))

    def mousePressEvent(self, event) -> None:
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.show_color(self.at(event.position()))
            self.picked.emit(self.color)
        event.accept()

    def paintEvent(self, _event) -> None:
        area = QRectF(self.rect())
        across, down = QLinearGradient(area.topLeft(), area.topRight()), QLinearGradient(area.topLeft(), area.bottomLeft())
        for step in range(7):
            across.setColorAt(step / 6, QColor.fromHsvF(step / 6 % 1, 1, 1))
        for place, ink in (0, "#ffffffff"), (.5, "#00ffffff"), (.5001, "#00000000"), (1, "#ff000000"):
            down.setColorAt(place, QColor(ink))
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            for brush in across, down:
                painter.setBrush(brush)
                painter.drawRoundedRect(area, 6, 6)
            painter.setPen(QPen(QColor("#ffffff" if self.color.lightnessF() < .6 else "#1d2126"), 2))
            painter.setBrush(self.color)
            painter.drawEllipse(self.spot(), 6, 6)


class Ring(QWidget):
    """Shows on the map how large the tool is, around the pointer."""

    def __init__(self, view):
        super().__init__(view)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def show_at(self, spot: QPoint, wide: float) -> None:
        side = max(6, round(wide)) + 4
        self.setGeometry(spot.x() - side // 2, spot.y() - side // 2, side, side)
        self.show()

    def paintEvent(self, _event) -> None:
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for color, inset in ("#1d2126", 1), ("#ffffff", 2):  # one of them can be seen on every ground
                painter.setPen(QPen(QColor(color), 1))
                painter.drawEllipse(QRectF(self.rect()).adjusted(inset, inset, -inset, -inset))


class DrawingTools(_Sheet, QWidget):
    """While they show, the left button draws on the map. What a person draws from here on is one drawing, and each stroke is
    a step to undo."""

    def __init__(self, window):
        super().__init__(window.view)
        self.setObjectName("sim-drawing-tools")
        self.setAccessibleName("Drawing tools")
        self._lay_sheet()
        self._window, self._view = window, window.view
        self.tool, self.color, self.uid = "pen", QColor("#e0282e"), None
        self.sizes = {name: size for name, (_, _, size) in TOOLS.items()}
        self._points, self._wet, self._grab = [], None, None  # the stroke being made, its picture, and where a person holds the tools
        self._ring = Ring(window.view)
        page = QVBoxLayout(self)
        page.setContentsMargins(12, 10, 12, 12)
        page.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.buttons, group = {}, QButtonGroup(self)
        for name, (label, about, _) in TOOLS.items():
            self.buttons[name] = button = self._button(label, f"{label}: {about}", lambda name=name: self.take(name))
            button.setCheckable(True)
            group.addButton(button)
            row.addWidget(button)
        row.addSpacing(10)
        self.undo = self._button("Undo", "Undo the last stroke (Ctrl+Z)", lambda: self._step(window._undo_edit))
        self.redo = self._button("Redo", "Redo the stroke (Ctrl+Y)", lambda: self._step(window._redo_edit))
        row.addWidget(self.undo)
        row.addWidget(self.redo)
        row.addStretch(1)
        done = QPushButton("Done", self)
        done.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        done.setToolTip("Stop drawing (Esc)")
        done.clicked.connect(self.end)
        row.addWidget(done)
        page.addLayout(row)
        row = QHBoxLayout()
        self.size_name = QLabel("Size", self)
        self.size = QSlider(Qt.Orientation.Horizontal, self)
        self.size.setRange(1, MOST)
        self.size.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.size.valueChanged.connect(self._resized)
        self.size_number = QLabel(self)
        self.size_number.setMinimumWidth(26)
        self.size_number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for piece in self.size_name, self.size, self.size_number:
            row.addWidget(piece, piece is self.size)
        page.addLayout(row)
        self.field = ColorField(self)
        self.field.picked.connect(self.ink)
        page.addWidget(self.field)
        self._swatches = QGridLayout()
        self._swatches.setSpacing(3)
        page.addLayout(self._swatches)
        window.view.viewport().installEventFilter(self)
        self.hide()

    def _button(self, name, about, action) -> QPushButton:
        button = QPushButton(self)
        button.setAccessibleName(name)
        button.setToolTip(about)
        button.setProperty("wiringZoom", True)
        button.setFixedSize(32, 30)
        button.setIconSize(QSize(20, 20))
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the canvas keeps its keys
        button.clicked.connect(lambda _checked=False: action())
        return button

    # ── what a person chooses ────────────────────────────────────────────────
    def begin(self, uid: str | None = None) -> None:
        """Draw on this drawing, or on a new one."""
        if not self._window.scene.editable:
            return
        self._window.scene.clearSelection()
        self.uid = uid
        if self._view.drawing is None:
            self._view.drawing = self
            self.dress()
            self.adjustSize()
            self.move((self._view.width() - self.width()) // 2, max(EDGE, self._view.height() - self.height() - EDGE))  # the drawing is above it
        self.take(self.tool if self.tool != "eraser" else "pen")
        self._show_steps()
        self.show()
        self.raise_()
        self._view.setFocus()
        self._window._show_empty_map()

    def end(self) -> None:
        self._drop()
        self._view.drawing = None
        self._view.viewport().unsetCursor()
        self._ring.hide()
        self.hide()
        self._window._show_empty_map()

    def dress(self) -> None:
        """Icons and colors for the theme that is on."""
        for name, button in (*self.buttons.items(), ("undo", self.undo), ("redo", self.redo)):
            button.setIcon(_icon(name))
        while (old := self._swatches.takeAt(0)) is not None:
            old.widget().deleteLater()
        for at, (name, value) in enumerate(saved_colors()[:20]):
            button = self._button(name, name, lambda value=value: self.ink(QColor(value)))
            button.setFixedSize(24, 20)
            button.setIconSize(QSize(20, 12))
            button.setIcon(swatch(value))
            self._swatches.addWidget(button, at // 10, at % 10)
        self._refresh_sheet()

    def take(self, tool: str) -> None:
        self.tool = tool
        self.buttons[tool].setChecked(True)
        self.size.setValue(self.sizes[tool])
        self.size_number.setText(str(self.sizes[tool]))
        self.field.show_color(self.color)
        self._view.viewport().setCursor(Qt.CursorShape.CrossCursor)

    def ink(self, color: QColor) -> None:
        """Another color. An eraser has none, so the pen is taken up again."""
        self.color = QColor(color)
        self.take("pen" if self.tool == "eraser" else self.tool)

    def _resized(self, size: int) -> None:
        self.sizes[self.tool] = size
        self.size_number.setText(str(size))

    # ── undo ─────────────────────────────────────────────────────────────────
    def _show_steps(self) -> None:
        """These two go through the strokes alone. Ctrl+Z also takes back what came before."""
        def rest(state) -> dict:
            return {**state, "parts": [row for row in state["parts"] if row["kind"] != "drawing"]}

        history, redo = self._window._history, self._window._redo
        now = rest(history[-1])
        self.undo.setEnabled(len(history) > 1 and rest(history[-2]) == now)
        self.redo.setEnabled(bool(redo) and rest(redo[-1]) == now)

    def _step(self, action) -> None:
        self._drop()
        action()
        self._show_steps()

    def _keep(self) -> None:
        """What was drawn is one step to undo."""
        self._window._record_edit()
        self._show_steps()

    # ── drawing ──────────────────────────────────────────────────────────────
    def _line(self, item=None) -> str:
        """The stroke so far as text, in the coordinates of a drawing or of the map."""
        points = self._points if item is None else [item.mapFromScene(point) for point in self._points]
        return Stroke(self.tool, self.color.name(), float(self.sizes[self.tool]), tuple(point.toTuple() for point in points)).line()

    def _drawings(self) -> list[DrawingItem]:
        return [item for item in self._window.scene.part_items.values() if isinstance(item, DrawingItem)]

    def press(self, spot: QPointF) -> None:
        self._drop()
        self._points = [self._view.mapToScene(spot.toPoint())]
        if self.tool != "eraser":
            self._wet = make_part_item(create_part("drawing", ""))
            self._wet.setZValue(13)
            self._window.scene.addItem(self._wet)
        self._show_stroke()

    def move_to(self, spot: QPointF, pressed: bool) -> None:
        zoom = self._view.transform().m11()
        self._ring.show_at(self._view.viewport().mapTo(self._view, spot.toPoint()), self.sizes[self.tool] * zoom)
        self.raise_()
        if not self._points or not pressed:
            return
        x, y = spot.toTuple()
        point = self._view.viewportTransform().inverted()[0].map(QPointF(x, y))
        if (point - self._points[-1]).manhattanLength() * zoom >= 1.5:
            self._points.append(point)
            self._show_stroke()

    def _show_stroke(self) -> None:
        if self._wet is not None:
            ink, corner = settled(self._line())
            self._wet.part.props["ink"] = ink
            self._wet.refresh()
            self._wet.lay_corner(QPointF(*corner))
        else:
            for item in self._drawings():
                item.rub(self._line(item))
        self._view.redraw()

    def _drop(self) -> None:
        """Forget a stroke that nobody finished."""
        self._points = []
        if self._wet is not None:
            if (scene := self._wet.scene()) is not None:
                scene.removeItem(self._wet)
            self._wet = None
        for item in self._drawings():
            item.rub("")

    def release(self) -> None:
        if not self._points:
            return
        if self.tool == "eraser":
            changes = [(item, self._line(item)) for item in self._drawings()]
            self._drop()
            for item, line in changes:
                self._erase(item, line)
        else:
            item = self._window.scene.part_items.get(self.uid)
            ink = self._line() if item is None else f"{item.part.props['ink']}\n{self._line(item)}"
            self._drop()
            if item is None or len(ink) > DATA_LIMIT:
                ink, corner = settled(ink if item is None else ink.rpartition("\n")[2])
                self.uid = self._window._add_part("drawing", QPointF(*corner) if item is None else item.mapToScene(QPointF(*corner)), props={"ink": ink})
                self._window.scene.clearSelection()
            else:
                self._change(item, ink)
        self._keep()
        self._view.redraw()

    def _change(self, item, ink: str) -> None:
        ink, corner = settled(ink)
        place = item.mapToScene(QPointF(*corner))
        self._window._set_properties(item.part.id, {"ink": ink})
        item.refresh()
        item.lay_corner(place)

    def _erase(self, item, line: str) -> None:
        """Take away what lies under the eraser, and the whole drawing with its last stroke."""
        before = item.part.props["ink"]
        rubbed = f"{before}\n{line}"
        if sum(len(rubbed) for _, rubbed in _layers(rubbed)) == sum(len(rubbed) for _, rubbed in _layers(before)):
            return  # it only touched others
        if ink := without_lost(rubbed):
            self._change(item, ink)
        else:
            self._window._delete_part(item.part.id)

    # ── the tools themselves ─────────────────────────────────────────────────
    def mousePressEvent(self, event) -> None:
        self._grab = event.position().toPoint()
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        """They move out of the way, but never out of the map."""
        if self._grab is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._put(self.pos() + event.position().toPoint() - self._grab)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._grab = None
        event.accept()

    def _put(self, spot: QPoint) -> None:
        self.move(*(min(max(0, place), max(0, room)) for place, room in (
            (spot.x(), self._view.width() - self.width()), (spot.y(), self._view.height() - self.height()))))

    def eventFilter(self, _watched, event) -> bool:
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self._put(self.pos())
        elif event.type() == QEvent.Type.Leave:
            self._ring.hide()
        return False
