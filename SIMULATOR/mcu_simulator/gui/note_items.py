"""Words, pictures and drawings on the map."""

from __future__ import annotations

from functools import lru_cache
from math import ceil
from random import Random

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QImageReader, QPainter, QPainterPath, QPen, QPixmap,
                           QPixmapCache)
from PySide6.QtWidgets import QApplication

from gui import theme
from gui.canvas_items import PART_ITEM_CLASSES, PartItem, _raster_resolution, snap
from sim.parts.notes import Stroke, pixels, strokes

COLORS = {"black": "#1d2126", "white": "#f4f6f8", "grey": "#7d868e", "red": "#d8403a", "orange": "#dd7a1c", "green": "#2f9a58",
          "blue": "#2f7fd1", "purple": "#8c55c9"}
PAPERS = {"yellow": "#ffe48a", "blue": "#bfe0fb", "green": "#c8ebc6", "pink": "#fbcbdc", "grey": "#dde1e5"}
WIDEST = 24  # a line longer than this many times the height of its letters goes on below
LINES = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap


class LabelItem(PartItem):
    """Lies over everything else. Wires pass below it as if it were not there."""

    PLUGS = False

    def __init__(self, part, parent=None):
        super().__init__(part, parent)
        self.setZValue(12)
        self._size = None
        self._measure()

    def _layout_pads(self) -> None:
        self._pads = []

    def _measure(self) -> None:
        if self._size != self.part.SIZE:
            self._take_size(self.part.SIZE)

    def _take_size(self, size) -> None:
        """It grows to the right and down, turned or not."""
        corner = self.mapToScene(QPointF(0, 0))
        self.prepareGeometryChange()
        self._size = size
        self.setTransformOriginPoint(snap(size[0] / 2), snap(size[1] / 2))
        if self.mirrored:  # around its new middle
            self.mirrored = False
            self.set_mirrored(True)
        self.lay_corner(corner)

    def lay_corner(self, corner: QPointF) -> None:
        """Move it so that its corner is there on the map."""
        self.moveBy(*(corner - self.mapToScene(QPointF(0, 0))).toTuple())
        self._hit = None
        self.update()

    def refresh(self) -> None:
        self._measure()
        super().refresh()

    def body_bounds(self) -> QRectF:
        return self.wire_body().adjusted(-8, -8, 8, 8)

    def _paint_chosen(self, painter) -> None:
        painter.setPen(QPen(QColor(theme.accent()), 1.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(self.wire_body().adjusted(-1, -1, 1, 1), 7, 7)


class TextItem(LabelItem):
    LOOKS = "text", "size", "color", "background"
    _measured = None

    def font(self) -> QFont:
        font = QFont(QApplication.font())
        font.setPixelSize(self.part.props["size"])
        font.setWeight(QFont.Weight.Medium)
        return font

    @property
    def edge(self) -> float:
        """The room between the words and the edge of their paper."""
        return round(4 + self.part.props["size"] * .4)

    def words(self) -> str:
        return self.part.props["text"].strip("\n") or "…"  # an empty one can still be found and chosen

    def _measure(self) -> None:
        look = self._look()
        if look == self._measured:
            return
        self._measured = look
        most = WIDEST * self.part.props["size"]
        room = QFontMetricsF(self.font()).boundingRect(QRectF(0, 0, most, 1e5), LINES, self.words())
        self.part.SIZE = round(room.width() + 1 + 2 * self.edge), round(room.height() + 2 * self.edge)
        self._take_size(self.part.SIZE)

    def set_mirrored(self, mirrored: bool) -> None:
        """Words read from left to right."""

    def body(self) -> QPainterPath:
        area = QPainterPath()
        area.addRoundedRect(self.wire_body(), 6, 6)
        return area

    def draw_body(self, painter, rect) -> None:
        props = self.part.props
        paper, color = PAPERS.get(props["background"]), COLORS.get(props["color"])
        if paper:
            painter.setPen(QPen(QColor(paper).darker(118), 1))
            painter.setBrush(QColor(paper))
            painter.drawRoundedRect(self.wire_body().adjusted(.5, .5, -.5, -.5), 6, 6)
        painter.setPen(QColor(color or (COLORS["black"] if paper else theme.map_ink())))
        painter.setFont(self.font())
        painter.drawText(self.wire_body().adjusted(self.edge, self.edge, 2, 2), LINES, self.words())


# ── pictures ─────────────────────────────────────────────────────────────────
MOST_PIXELS, SMALLEST_SIDE = 1600, 200  # along the longer side of a picture that is kept
CLOUD_ROOM = 960_000  # characters for all pictures of a project, because its circuit file can have 1 MiB in the Cloud


def copied_picture() -> QImage | None:
    """The picture on the clipboard: one that was copied somewhere, or the first picture among copied files."""
    copied = QApplication.clipboard().mimeData()
    if copied is None:
        return None
    if copied.hasImage():
        image = QApplication.clipboard().image()
        return None if image.isNull() else image
    for url in copied.urls() if copied.hasUrls() else ():
        reader = QImageReader(url.toLocalFile())
        reader.setAutoTransform(True)
        if url.isLocalFile() and reader.canRead() and not (image := reader.read()).isNull():
            return image
    return None


def picture_text(image: QImage, others=()) -> str:
    """The picture as an `ImagePart` keeps it. ``others`` are the texts of the pictures that are on the map already: a new one
    takes a third of the room that they leave at most, so that the project always fits into the Cloud."""
    room, side = (CLOUD_ROOM - sum(map(len, others))) // 3, MOST_PIXELS
    while True:
        if max(image.width(), image.height()) > side:
            image = image.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        texts = []
        for kind, quality in ("PNG", -1), ("WEBP", 90), ("WEBP", 75):  # sharp to the pixel, or nearly so
            data = QByteArray()
            buffer = QBuffer(data)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if image.save(buffer, kind, quality):
                texts.append(f"{image.width()}x{image.height()} {bytes(data.toBase64()).decode('ascii')}")
                if len(texts[-1]) <= room:
                    return texts[-1]
        side = round(max(image.width(), image.height()) * .7)
        if side < SMALLEST_SIDE:
            return min(texts, key=len)


@lru_cache(maxsize=16)
def _original(picture: str) -> QPixmap:
    found = QPixmap()
    found.loadFromData(QByteArray.fromBase64(picture.partition(" ")[2].encode("ascii", "replace")))
    return found


@lru_cache(maxsize=32)
def _shown(picture: str, wide: int) -> QPixmap:
    """The picture for about this many pixels. A much larger one would flicker as it is made smaller for every frame."""
    found = _original(picture)
    return found if found.width() <= wide else found.scaledToWidth(wide, Qt.TransformationMode.SmoothTransformation)


class ImageItem(LabelItem):
    LOOKS = "width",

    def body(self) -> QPainterPath:
        area = QPainterPath()
        area.addRect(self.wire_body())
        return area

    def grip(self) -> QRectF:
        """The corner that a person drags."""
        (wide, high), side = self.part.SIZE, min(16.0, max(6.0, min(self.part.SIZE) * .16))
        return QRectF(wide - side, high - side, side, side)

    def handle_at(self, local) -> str | None:
        return "grip" if self.isSelected() and self.grip().adjusted(-4, -4, 6, 6).contains(local) else None

    def settings_at(self, handle, local) -> dict:
        wide, high = self.part.SIZE
        info = self.part.prop_defs()["width"]
        width = max(local.x(), local.y() * wide / high)
        return {"width": round(min(info.maximum, max(info.minimum, width)))}

    def hoverMoveEvent(self, event) -> None:
        super().hoverMoveEvent(event)
        if self.handle_at(event.pos()):
            self.setCursor(Qt.CursorShape.SizeBDiagCursor if (self.rotation() % 180 == 90) != self.mirrored else Qt.CursorShape.SizeFDiagCursor)
        else:
            self.unsetCursor()

    def draw_body(self, painter, rect) -> None:
        picture, rect = self.part.props["picture"], self.wire_body()
        image = _shown(picture, 128 * ceil(rect.width() * _raster_resolution(painter) / 128)) if pixels(picture) else QPixmap()
        if image.isNull():
            self._draw_empty(painter, rect)
        else:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(rect, image, QRectF(image.rect()))
        if self.isSelected():
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.setBrush(QColor(theme.accent()))
            painter.drawEllipse(self.grip().adjusted(1, 1, -1, -1))

    @staticmethod
    def _draw_empty(painter, rect) -> None:
        """A frame with mountains and a sun, for a picture that is still to come."""
        wide, high, ink = rect.width(), rect.height(), QColor("#7d868e")
        painter.setPen(QPen(ink, wide / 80))
        painter.setBrush(QColor(125, 134, 142, 40))
        painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), wide / 24, wide / 24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawEllipse(QPointF(wide * .3, high * .34), wide * .055, wide * .055)
        hills = QPainterPath(QPointF(wide * .12, high * .82))
        for x, y in ((.36, .5), (.5, .68), (.66, .4), (.88, .82)):
            hills.lineTo(wide * x, high * y)
        hills.closeSubpath()
        painter.drawPath(hills)


# ── drawings ─────────────────────────────────────────────────────────────────
MARKER_INK, SIDE = 115, 2048  # how much of 255 a marker covers, and the most pixels of one stroke's picture
SAMPLE = ("pencil #7d868e 2 8 52 24 46 44 50 62 44 82 50\npen #2f7fd1 4 10 34 20 14 32 10 38 22 30 36 40 40 54 24 62 10 72 12\n"
          "marker #f2c40f 12 56 30 80 26")


@lru_cache(maxsize=2048)
def _curve(stroke: Stroke) -> QPainterPath:
    """The stroke's middle, as a smooth line through the places where the pointer was."""
    points = [QPointF(*point) for point in stroke.points]
    path = QPainterPath(points[0])
    for one, two in zip(points[1:], points[2:]):
        path.quadTo(one, (one + two) / 2)
    path.lineTo(points[-1] if len(points) > 1 else points[0] + QPointF(.01, 0))  # a click makes a dot
    return path


def _brush(stroke: Stroke, color) -> QPen:
    return QPen(color, stroke.wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


@lru_cache(maxsize=16)
def _layers(ink: str) -> tuple:
    """Every stroke with the ones of the eraser that came over it later."""
    found, layers = strokes(ink), []
    for number, stroke in enumerate(found):
        if stroke.tool != "eraser":
            left, top, right, bottom = stroke.box
            layers.append((stroke, tuple(other for other in found[number + 1:] if other.tool == "eraser" and (
                box := other.box)[0] < right and box[2] > left and box[1] < bottom and box[3] > top)))
    return tuple(layers)


@lru_cache(maxsize=1)
def _grain() -> QPixmap:
    """The paper that shows through a pencil."""
    image, dice = QImage(64, 64, QImage.Format.Format_ARGB32_Premultiplied), Random(7)
    for y in range(64):
        for x in range(64):
            image.setPixelColor(x, y, QColor(0, 0, 0, dice.randint(90, 255)))
    return QPixmap.fromImage(image)


def _stroke_picture(stroke: Stroke, rubbed: tuple, resolution: int) -> tuple[QPixmap, QRectF]:
    """A stroke that the graphics card cannot draw as a line: one that shows what is below it, or that lost a piece."""
    left, top, right, bottom = stroke.box
    place = QRectF(left - 1, top - 1, right - left + 2, bottom - top + 2)
    longest = max(place.width(), place.height())
    scale = min(resolution, max(1.0, 1000 / longest), SIDE / longest)
    key = f"stroke {scale:.4f} {hash((stroke, rubbed))}"
    image = QPixmap()
    if not QPixmapCache.find(key, image):
        image = QPixmap(ceil(place.width() * scale), ceil(place.height() * scale))
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.scale(image.width() / place.width(), image.height() / place.height())
            painter.translate(-place.topLeft())
            painter.strokePath(_curve(stroke), _brush(stroke, QColor(stroke.color)))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            if stroke.tool == "marker":
                painter.fillRect(place, QColor(0, 0, 0, MARKER_INK))
            elif stroke.tool == "pencil":
                painter.fillRect(place, QBrush(_grain()))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            for eraser in rubbed:
                painter.strokePath(_curve(eraser), _brush(eraser, QColor("#000000")))
        QPixmapCache.insert(key, image)
    return image, place


def _gone(stroke: Stroke, rubbed: tuple) -> bool:
    """Whether the eraser left nothing of a stroke that a person could see."""
    image = _stroke_picture(stroke, rubbed, 1)[0].toImage().convertToFormat(QImage.Format.Format_Alpha8)
    return bool(rubbed) and max(max(bytes(image.constScanLine(y))[:image.width()]) for y in range(image.height())) < 40


def without_lost(ink: str) -> str:
    """The drawing without the strokes that the eraser took away whole, and without erasers that touch nothing any more."""
    layers = [(stroke, rubbed) for stroke, rubbed in _layers(ink) if not _gone(stroke, rubbed)]
    kept = {stroke for stroke, _ in layers} | {eraser for _, rubbed in layers for eraser in rubbed}
    return "\n".join(stroke.line() for stroke in strokes(ink) if stroke in kept)


class DrawingItem(LabelItem):
    LOOKS = "ink",
    rubber = ""  # the stroke of the eraser that a person makes right now

    def rub(self, line: str) -> None:
        if line != self.rubber:
            self.rubber = line
            self.update()

    def draw_body(self, painter, rect) -> None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        resolution = _raster_resolution(painter)
        for stroke, rubbed in _layers(f"{self.part.props['ink'] or SAMPLE}\n{self.rubber}"):
            if stroke.tool == "pen" and not rubbed:
                painter.setPen(_brush(stroke, QColor(stroke.color)))
                painter.drawPath(_curve(stroke))
            else:
                image, place = _stroke_picture(stroke, rubbed, resolution)
                painter.drawPixmap(place, image, QRectF(image.rect()))


PART_ITEM_CLASSES |= {"text": TextItem, "image": ImageItem, "drawing": DrawingItem}
