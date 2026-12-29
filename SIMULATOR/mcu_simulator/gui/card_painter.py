"""Turns the drawings of the parts into shapes that the graphics card draws.

A part or a wire paints itself on a `CardPainter` with the same calls as on a QPainter. The painter writes down what there is
to draw: ellipses, rectangles, lines, lights and pictures, each with its place on the map. The card works out their pixels
itself, for every frame and at every zoom, and the memory of a display goes there as the sketch wrote it. Only a text or an
odd outline still needs the processor, once: it becomes a picture in the `Atlas`, which the card keeps.
"""

from __future__ import annotations

import math
from array import array
from collections import OrderedDict, defaultdict
from types import SimpleNamespace

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QTransform)

# The kinds of shapes in `gui/shaders/map.frag`.
PICTURE, BOX, ELLIPSE, LIGHT, GRID, DOTS, RGB565, BITS, CHARGES, ARC, ON_SCREEN = range(11)
NUMBERS = 24  # for one shape: its axes, its box, its piece of the texture, two colors, and its kind with three numbers
BYTES = 4 * NUMBERS
NOTHING = 0.0, 0.0, 0.0, 0.0
WHITE = 1.0, 1.0, 1.0, 1.0
FINEST = 1 / 64  # pixels: how exactly a text keeps its place between two pixels of the screen
LARGEST = 1024  # pixels: a larger outline is drawn from lines instead of kept as a picture
Style, Cap = Qt.PenStyle, Qt.PenCapStyle


class Unsupported(Exception):
    """The card has no shape for this. The whole part is then drawn as one picture."""


class AtlasFull(Exception):
    pass


class Sprite:
    """The place of a picture in the atlas."""
    __slots__ = "key", "page", "x", "y", "width", "height", "slot", "users"

    def __init__(self, key, page, x, y, width, height, slot):
        self.key, self.page, self.x, self.y, self.width, self.height, self.slot, self.users = key, page, x, y, width, height, slot, 0

    @property
    def piece(self) -> tuple:
        return self.x, self.y, self.width, self.height


class Page:
    """One texture of the atlas. Its pictures lie on shelves."""

    def __init__(self, side: int):
        self.side, self.shelves, self.below = side, {}, 0
        self.news = []  # pictures on their way to the card: what, and where

    def room(self, width: int, height: int):
        shelf = self.shelves.get(height)
        if shelf is None or shelf[1] + width > self.side:
            if self.below + height > self.side:
                return None
            shelf = self.shelves[height] = [self.below, 0]
            self.below += height
        y, x = shelf
        shelf[1] += width
        return x, y


def _step(size: int) -> int:
    """Sizes in steps, so that another picture fits where an old one was."""
    step = 8 if size <= 64 else 32 if size <= 512 else 64
    return -(-size // step) * step


class Atlas:
    """The pictures that the card keeps, on a few large textures. The ones that nobody shows stay until their place is needed."""
    SIDE, LARGE = 2048, 4096
    MOST = 64 * 1024 * 1024  # pixels of all textures together, at four bytes each
    ENOUGH = MOST // 4  # from here on, old pictures have to go before there is another texture

    def __init__(self):
        self.clear()

    def clear(self) -> None:
        self.pages, self._sprites, self._idle = [], {}, defaultdict(OrderedDict)

    def get(self, key) -> Sprite | None:
        return self._sprites.get(key)

    def add(self, key, width: int, height: int, *news) -> Sprite:
        """A place for a picture of this size, and the picture itself unless `write` brings it."""
        slot = _step(width), _step(height)
        sprite = self._sprites[key] = Sprite(key, *self._spot(slot), width, height, slot)
        self._idle[slot][key] = sprite
        if news:
            self.write(sprite, *news)
        return sprite

    def _spot(self, slot) -> tuple:
        for number, page in enumerate(self.pages):
            if (spot := page.room(*slot)) is not None:
                return number, *spot
        if idle := self._idle[slot]:
            _, old = idle.popitem(last=False)
            del self._sprites[old.key]
            return old.page, old.x, old.y
        side, all_pages = self.SIDE if max(slot) <= self.SIDE // 2 else self.LARGE, sum(page.side ** 2 for page in self.pages)
        unused = sum(wide * high * len(idle) for (wide, high), idle in self._idle.items())
        if max(slot) > side or all_pages + side ** 2 > self.MOST or all_pages >= self.ENOUGH and unused > all_pages / 4:
            raise AtlasFull
        self.pages.append(Page(side))
        return len(self.pages) - 1, *self.pages[-1].room(*slot)

    def write(self, sprite: Sprite, image: QImage, owner=None) -> None:
        """Send this picture to its place with the next frame. `owner` holds its memory, when it has none of its own."""
        self.pages[sprite.page].news.append((sprite, image, owner))

    def hold(self, sprites) -> None:
        for sprite in sprites:
            if not sprite.users:
                self._idle[sprite.slot].pop(sprite.key, None)
            sprite.users += 1

    def let_go(self, sprites) -> None:
        for sprite in sprites:
            sprite.users -= 1
            if not sprite.users and self._sprites.get(sprite.key) is sprite:
                self._idle[sprite.slot][sprite.key] = sprite


class Drawn:
    """What a part, a board or a wire keeps of its last drawing for the graphics card."""
    __slots__ = "data", "runs", "sprites", "fine", "view"

    def __init__(self, data: bytes, runs, sprites, fine, view):
        self.data, self.runs, self.sprites = data, runs, sprites
        self.fine = fine  # how finely its pictures and bends were drawn
        self.view = view  # the zoom and the place between two pixels that its texts were drawn for, or None without a text


def _color(color) -> tuple:
    red, green, blue, alpha = QColor(color).getRgbF()
    return red * alpha, green * alpha, blue * alpha, alpha


def _faded(color, opacity) -> tuple:
    return color if opacity == 1 else tuple(value * opacity for value in color)


class CardPainter:
    """Has the calls of a QPainter that `gui/canvas_items.py` and its neighbors use. `take` gives what they have drawn."""

    def __init__(self, atlas: Atlas, ratio: float):
        self.atlas, self.ratio = atlas, ratio
        self._saved, self._arts = [], {}
        self.look(1.0, 0.0, 0.0)
        self._start()

    def forget(self) -> None:
        self.atlas.clear()
        self._arts.clear()

    def look(self, zoom: float, left: float, top: float) -> None:
        """Pixels of the screen for one unit of the map, and where its origin is."""
        self.view = zoom, left, top
        self.look_from = round(zoom, 6), round(left % 1 / FINEST) % round(1 / FINEST), round(top % 1 / FINEST) % round(1 / FINEST)

    # ── one drawing ──────────────────────────────────────────────────────────
    def _start(self) -> None:
        self._numbers, self._runs, self._sprites, self._texts = array("f"), [], [], False
        self._saved.clear()
        self._place = 1.0, 0.0, 0.0, 1.0, 0.0, 0.0
        self._opacity, self._smooth, self._clip = 1.0, False, None
        self._qpen, self._ink = None, NOTHING
        self._pen = None
        self._qbrush = None  # a brush that is more than one color
        self._font = QFont()

    def begin(self, item=None) -> None:
        """Start the drawing of an item, in its own coordinates, or of something on the map itself."""
        self._start()
        if item is not None:
            self.setTransform(item.sceneTransform())
            self._opacity = item.effectiveOpacity()

    def take(self) -> Drawn:
        return Drawn(self._numbers.tobytes(), tuple(map(tuple, self._runs)), self._sprites, fineness(self.view[0]), self.look_from if self._texts else None)

    def shape(self, kind, axes, box, piece=NOTHING, ink=WHITE, line=NOTHING, first=0.0, second=0.0, third=0.0, sprite=None) -> None:
        if self._clip is not None and kind > BOX:
            raise Unsupported("a shape behind a border")
        self._numbers.extend((*axes, *box, *piece, *ink, *line, kind, first, second, third))
        page = -1
        if sprite is not None:
            self._sprites.append(sprite)
            page = sprite.page
        runs = self._runs
        if runs and (page < 0 or runs[-1][0] in (page, -1)):
            runs[-1][1] += 1
            if page >= 0:
                runs[-1][0] = page
        else:
            runs.append([page, 1])

    # ── its state ────────────────────────────────────────────────────────────
    def save(self) -> None:
        self._saved.append((self._place, self._opacity, self._smooth, self._clip, self._qpen, self._pen, self._ink, self._qbrush, self._font))

    def restore(self) -> None:
        (self._place, self._opacity, self._smooth, self._clip, self._qpen, self._pen, self._ink, self._qbrush,
         self._font) = self._saved.pop()

    def translate(self, *by) -> None:
        x, y = by if len(by) == 2 else (by[0].x(), by[0].y())
        a, b, c, d, e, f = self._place
        self._place = a, b, c, d, e + a * x + c * y, f + b * x + d * y

    def scale(self, x, y) -> None:
        a, b, c, d, e, f = self._place
        self._place = a * x, b * x, c * y, d * y, e, f

    def rotate(self, degrees) -> None:
        sine, cosine = math.sin(math.radians(degrees)), math.cos(math.radians(degrees))
        a, b, c, d, e, f = self._place
        self._place = a * cosine + c * sine, b * cosine + d * sine, c * cosine - a * sine, d * cosine - b * sine, e, f

    def setTransform(self, transform, combine=False) -> None:
        if combine:
            transform = transform * self.transform()
        self._place = transform.m11(), transform.m12(), transform.m21(), transform.m22(), transform.dx(), transform.dy()

    def resetTransform(self) -> None:
        self._place = 1.0, 0.0, 0.0, 1.0, 0.0, 0.0

    def transform(self) -> QTransform:
        return QTransform(*self._place)

    def deviceTransform(self) -> QTransform:
        scale, x, y = self.view
        return self.transform() * QTransform(scale, 0, 0, scale, x, y)

    def worldTransform(self) -> QTransform:
        return self.deviceTransform() * QTransform.fromScale(1 / self.ratio, 1 / self.ratio)

    def device(self):
        return SimpleNamespace(devicePixelRatioF=lambda: self.ratio)

    def setOpacity(self, opacity) -> None:
        self._opacity = opacity

    def opacity(self) -> float:
        return self._opacity

    def setRenderHint(self, hint, on=True) -> None:
        if hint == QPainter.RenderHint.SmoothPixmapTransform:
            self._smooth = on

    def setRenderHints(self, hints, on=True) -> None:
        if hints & QPainter.RenderHint.SmoothPixmapTransform:
            self._smooth = on

    def setFont(self, font) -> None:
        self._font = QFont(font)

    def font(self) -> QFont:
        return QFont(self._font)

    def setPen(self, pen) -> None:
        self._qpen = pen if isinstance(pen, QPen) else QPen(pen)
        self._pen = None

    def setBrush(self, brush) -> None:
        self._qbrush = None
        if isinstance(brush, QColor):
            self._ink = _color(brush)
        elif isinstance(brush, Qt.BrushStyle) and brush == Qt.BrushStyle.NoBrush:
            self._ink = NOTHING
        else:
            brush = QBrush(brush)
            if brush.style() == Qt.BrushStyle.SolidPattern:
                self._ink = _color(brush.color())
            elif brush.style() == Qt.BrushStyle.NoBrush:
                self._ink = NOTHING
            else:
                self._qbrush = brush

    def setClipRect(self, rect, _operation=None) -> None:
        self._clip = self._place, rect

    def _stroke(self) -> tuple:
        """The pen: its color, its width, and how its ends look. A pen without a style draws nothing."""
        if self._pen is None:
            pen = self._qpen
            if pen is None or pen.style() == Style.NoPen:
                self._pen = NOTHING, 0.0, Cap.FlatCap, False
            else:
                width = pen.widthF()
                if pen.isCosmetic() or not width:
                    width = max(1.0, width) * self.ratio / self._unit() / self.view[0]
                self._pen = _color(pen.color()), width, pen.capStyle(), pen.style() != Style.SolidLine or pen.brush().style() != Qt.BrushStyle.SolidPattern
        return self._pen

    def _unit(self) -> float:
        a, b, _, _, _, _ = self._place
        return math.hypot(a, b)

    def _box(self, x, y, width, height) -> tuple:
        """The axes and the box of a rectangle in the present coordinates."""
        a, b, c, d, e, f = self._place
        x, y = x + width / 2, y + height / 2
        return (a, b, c, d), (e + a * x + c * y, f + b * x + d * y, width / 2, height / 2)

    # ── shapes ───────────────────────────────────────────────────────────────
    def _filled(self, kind, x, y, width, height, radius=0.0) -> None:
        line, wide, _, odd = self._stroke()
        if self._qbrush is not None or odd or self._clip is not None:
            rect = QRectF(x, y, width, height)
            return self._outline(rect.adjusted(-wide, -wide, wide, wide), (kind, x, y, width, height, radius), lambda painter: (
                painter.drawEllipse(rect) if kind == ELLIPSE else painter.drawRoundedRect(rect, radius, radius)))
        self.shape(kind, *self._box(x, y, width, height), ink=_faded(self._ink, self._opacity), line=_faded(line, self._opacity),
                   first=radius, second=wide if line[3] else 0.0)

    def drawEllipse(self, *place) -> None:
        if len(place) == 1:
            self._filled(ELLIPSE, *place[0].getRect())
        else:
            center, across, down = place
            self._filled(ELLIPSE, center.x() - across, center.y() - down, 2 * across, 2 * down)

    def drawRoundedRect(self, rect, radius, _radius=None) -> None:
        x, y, width, height = rect.getRect()
        self._filled(BOX, x, y, width, height, min(radius, width / 2, height / 2))

    def drawRect(self, rect) -> None:
        self._filled(BOX, *rect.getRect())

    def drawRects(self, rects) -> None:
        for rect in rects:
            self.drawRect(rect)

    def fillRect(self, rect, brush) -> None:
        pen, self._pen, ink, brush_before = self._pen, (NOTHING, 0.0, Cap.FlatCap, False), self._ink, self._qbrush
        self.setBrush(brush)
        self._filled(BOX, *rect.getRect())
        self._pen, self._ink, self._qbrush = pen, ink, brush_before

    def light(self, center, color, radius, strong, half, middle=.5) -> None:
        """A light that has these strengths in its middle, part of the way out, and nothing left at its rim."""
        red, green, blue, _ = QColor(color).getRgbF()
        self.shape(LIGHT, *self._box(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius),
                   ink=(red, green, blue, strong * self._opacity), line=(half * self._opacity, 0.0, 0.0, 0.0), first=middle)

    def drawLine(self, one, other=None) -> None:
        if other is None:
            one, other = one.p1(), one.p2()
        self._lines(((one.x(), one.y()), (other.x(), other.y())))

    def _lines(self, points) -> None:
        color, width, cap, odd = self._stroke()
        if not color[3]:
            return
        if odd:
            if self._qpen.brush().style() != Qt.BrushStyle.SolidPattern:
                raise Unsupported("a line in several colors")
            pattern = [length * width for length in self._qpen.dashPattern()]
            self._pen = color, width, cap, False
            for dash in _dashes(points, pattern):
                self._lines(dash)
            self._pen = color, width, cap, True
            return
        a, b, c, d, e, f = self._place
        color = _faded(color, self._opacity)
        flat, radius = cap == Cap.FlatCap, width / 2 if cap == Cap.RoundCap or len(points) > 2 else 0.0
        clip = self._clip and self._clip[1].getCoords()
        if clip and self._clip[0] != self._place:
            raise Unsupported("a turned border")
        for (x, y), (next_x, next_y) in zip(points, points[1:]):
            if clip and (kept := _clipped(x, y, next_x, next_y, clip)) is None:
                continue
            elif clip:
                x, y, next_x, next_y = kept
            along, down = next_x - x, next_y - y
            length = math.hypot(along, down)
            along, down = (along / length, down / length) if length else (1.0, 0.0)
            x, y = (x + next_x) / 2, (y + next_y) / 2
            self.shape(BOX, (a * along + c * down, b * along + d * down, c * along - a * down, d * along - b * down),
                       (e + a * x + c * y, f + b * x + d * y, length / 2 + (0.0 if flat and len(points) == 2 else width / 2), width / 2),
                       ink=color, first=radius)

    def drawPolyline(self, points) -> None:
        self._lines([(point.x(), point.y()) for point in points])

    def drawPolygon(self, shape) -> None:
        path = QPainterPath()
        path.addPolygon(QPolygonF(shape))
        path.closeSubpath()
        self.drawPath(path)

    def fillPath(self, path, brush) -> None:
        self.save()
        self.setPen(Style.NoPen)
        self.setBrush(brush)
        self.drawPath(path)
        self.restore()

    def drawPath(self, path) -> None:
        line, width, _, odd = self._stroke()
        area = path.controlPointRect()
        pixels = max(area.width(), area.height()) * self._unit() * self.view[0]
        solid = not odd and line[3] * self._opacity > .85
        if self._ink == NOTHING and self._qbrush is None and (solid or pixels > LARGEST):
            # One smooth line. Where two of its pieces meet, a faint one would show the joint.
            for points in _outlines(path, fineness(self._unit() * self.view[0])):
                self._lines(points)
        elif pixels <= LARGEST:
            points = tuple((point.x, point.y, point.type.value) for point in map(path.elementAt, range(path.elementCount())))
            self._outline(area.adjusted(-width, -width, width, width), (points, path.fillRule().value), lambda painter: painter.drawPath(path))
        else:
            raise Unsupported("a large outline")

    def drawArc(self, rect, start, span) -> None:
        """A piece of a circle. Its angles are in sixteenths of a degree, against the clock."""
        color, width, _, odd = self._stroke()
        x, y, wide, high = rect.getRect()
        if odd or abs(wide - high) > 1e-6:
            raise Unsupported("an odd arc")
        if color[3]:
            middle, reach = math.radians((start + span / 2) / 16), wide / 2 + width / 2
            a, b, c, d, e, f = self._place
            along, down = math.cos(middle), -math.sin(middle)
            x, y = x + wide / 2, y + high / 2
            self.shape(ARC, (a * along + c * down, b * along + d * down, c * along - a * down, d * along - b * down),
                       (e + a * x + c * y, f + b * x + d * y, reach, reach), ink=_faded(color, self._opacity),
                       first=wide / 2, second=width, third=math.radians(abs(span) / 32))

    # ── pictures ─────────────────────────────────────────────────────────────
    def drawPixmap(self, place, pixmap, source=None) -> None:
        sprite = self.kept(pixmap)
        if isinstance(place, QRectF):
            x, y, width, height = place.getRect()
        else:
            size = pixmap.deviceIndependentSize()
            x, y, width, height = place.x(), place.y(), size.width(), size.height()
        piece = sprite.piece
        if source is not None and source != QRectF(pixmap.rect()):
            share = sprite.width / pixmap.width()
            left, top, wide, high = source.getRect()
            piece = sprite.x + left * share, sprite.y + top * share, wide * share, high * share
        self._picture(sprite, piece, x, y, width, height)

    def _picture(self, sprite, piece, x, y, width, height) -> None:
        """A picture as large as asked for. Of one behind a border, only the piece inside it is drawn."""
        if self._clip is not None:
            place, border = self._clip
            if place != self._place:
                raise Unsupported("a turned border")
            shown = QRectF(x, y, width, height).intersected(QRectF(border))
            if shown.isEmpty():
                return
            across, down = piece[2] / width, piece[3] / height
            piece = piece[0] + (shown.x() - x) * across, piece[1] + (shown.y() - y) * down, shown.width() * across, shown.height() * down
            x, y, width, height = shown.getRect()
        self.shape(PICTURE, *self._box(x, y, width, height), piece=piece, ink=(self._opacity,) * 4, sprite=sprite)

    def art(self, renderer, rect, draw) -> None:
        """The picture of a part. `draw` makes it from the file, once for each fineness that a zoom asks for."""
        x, y, width, height = rect.getRect()
        fine = min(4, fineness(round(self._unit() * self.view[0], 6)))
        key = renderer, math.ceil(width * fine), math.ceil(height * fine)
        sprite = self._arts.get(key)
        if sprite is None or self.atlas.get(sprite.key) is not sprite:
            sprite = self._arts[key] = self.kept(draw(*key))
        self._picture(sprite, sprite.piece, x, y, width, height)

    def kept(self, pixmap: QPixmap) -> Sprite:
        """The place of a picture that somebody has drawn already."""
        key = pixmap.cacheKey()
        if (sprite := self.atlas.get(key)) is None:
            image = pixmap.toImage()
            image.setDevicePixelRatio(1)
            if max(image.width(), image.height()) > Atlas.LARGE:
                image = image.scaled(Atlas.LARGE, Atlas.LARGE, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            sprite = self.atlas.add(key, image.width(), image.height(), image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied))
        return sprite

    def drawImage(self, *_place) -> None:
        raise Unsupported("an image that is new every time")

    def display(self, key, rect, data: bytes, columns: int, rows: int, *, inverted=False, mirrored=False, on=None, off=None) -> None:
        """The glass of a display, straight from its memory: RGB565, or with the colors `on` and `off` a bit for every pixel."""
        kind = RGB565 if on is None else BITS
        width, height, line = (columns // 2, rows, 2 * columns) if on is None else (columns // 4, rows // 8, columns)
        key = "display", key, width, height
        sprite = self.atlas.get(key) or self.atlas.add(key, width, height)
        self.atlas.write(sprite, QImage(data, width, height, line, QImage.Format.Format_RGBA8888_Premultiplied), data)
        ink = (*(QColor(on).getRgbF()[:3] if on is not None else (1.0, 1.0, 1.0)), self._opacity)
        line = (*(QColor(off).getRgbF()[:3] if off is not None else (0.0, 0.0, 0.0)), 1.0)
        self.shape(kind, *self._box(*rect.getRect()), piece=(sprite.x, sprite.y, columns, rows), ink=ink, line=line,
                   first=float(inverted), second=float(mirrored), sprite=sprite)

    def dots(self, x, y, rows, pitch: float, dot: float) -> None:
        """One character of a display: eight rows of five dots, in the color of the brush."""
        halves = [sum(1 << 5 * row + column for row, dots in enumerate(rows[first:first + 4]) for column, lit in enumerate(dots) if lit)
                  for first in (0, 4)]
        self.shape(DOTS, *self._box(x, y, 5 * pitch, 8 * pitch), piece=(*halves, 0.0, 0.0), ink=_faded(self._ink, self._opacity),
                   first=pitch, second=dot)

    def drawText(self, *text) -> None:
        metrics = QFontMetricsF(self._font)
        if isinstance(text[0], QPointF):
            place, words = text
            area, about = metrics.boundingRect(words).translated(place), place.toTuple()
        else:
            rect, flags, words = QRectF(text[0]), *text[1:]
            flags = getattr(flags, "value", flags)
            area, about, text = metrics.boundingRect(rect, flags, words), (*rect.getRect(), flags), (rect, flags, words)
        if words.strip():
            room = metrics.height() / 4  # for letters that lean out
            font, color = self._font, self._stroke()[0]
            # A sign that brings its own colors must not get another one.
            colored = any(letter > "\u2100" for letter in words)

            def paint(painter):
                painter.setFont(font)
                painter.setPen(_plain(color) if colored else QColor("white"))
                painter.drawText(*text)
            self._as_picture(area.adjusted(-room, -room, room, room), (words, about, font.key(), colored and color), paint, None if colored else color)

    def _outline(self, area: QRectF, key: tuple, draw) -> None:
        """An outline that has no kind of its own on the card. In a single color it is kept in white, for every color."""
        pen, brush, ink = self._qpen, self._qbrush, self._ink
        line, _, _, odd = self._stroke()
        filled, lined = brush is not None or ink != NOTHING, line != NOTHING
        color = ink if filled else line
        plain = brush is None and not odd and (not filled or not lined or ink == line)
        look = (pen.widthF(), pen.capStyle().value, pen.joinStyle().value, pen.style().value) if lined else ()

        def paint(painter):
            if lined:
                own = QPen(pen)
                if plain:
                    own.setColor(QColor("white"))
                painter.setPen(own)
            else:
                painter.setPen(Style.NoPen)
            painter.setBrush(Qt.BrushStyle.NoBrush if not filled else QColor("white") if plain else brush if brush is not None else _plain(ink))
            draw(painter)
        self._as_picture(area, (key, look, filled, None if plain else (line, ink, _brush_key(brush))), paint, color if plain else None)

    def _as_picture(self, area: QRectF, key: tuple, paint, color) -> None:
        """Draw something once, for this zoom, and keep it. It gets this color on the card, or has its own with None."""
        if self._clip is not None:
            raise Unsupported("a picture behind a border")
        a, b, c, d, e, f = self._place
        zoom, left, top = self.view
        a, b, c, d, e, f = a * zoom, b * zoom, c * zoom, d * zoom, e * zoom + left, f * zoom + top
        # The same drawing at the same place between two pixels looks the same everywhere on the screen.
        rest_x, rest_y = (round((value - math.floor(value)) / FINEST) * FINEST for value in (e, f))
        to_screen = QTransform(a, b, c, d, rest_x, rest_y)
        shown = to_screen.mapRect(area).toAlignedRect().adjusted(-1, -1, 1, 1)
        key = key, *(round(value, 4) for value in (a, b, c, d)), rest_x, rest_y
        if (sprite := self.atlas.get(key)) is None:
            sprite = self.atlas.add(key, shown.width(), shown.height(), _painted(shown, to_screen, paint))
        self._show(sprite, shown.x() + round(e - rest_x), shown.y() + round(f - rest_y),
                   (self._opacity,) * 4 if color is None else _faded(color, self._opacity))

    def _show(self, sprite, x: int, y: int, ink) -> None:
        """A picture that was drawn for this zoom, pixel for pixel."""
        self._texts = True
        zoom, left, top = self.view
        wide, high = sprite.width / zoom / 2, sprite.height / zoom / 2
        self.shape(PICTURE, (1.0, 0.0, 0.0, 1.0), ((x - left) / zoom + wide, (y - top) / zoom + high, wide, high), piece=sprite.piece,
                   ink=ink, sprite=sprite)

    def whole(self, item, area: QRectF, option, look) -> None:
        """An item that only a QPainter can draw, as one picture for this zoom. `look` tells two of its pictures apart."""
        zoom, left, top = (value / self.ratio for value in self.view)
        place = item.deviceTransform(QTransform(zoom, 0, 0, zoom, left, top)) * QTransform.fromScale(self.ratio, self.ratio)
        x, y = math.floor(place.dx()), math.floor(place.dy())
        place *= QTransform.fromTranslate(-x, -y)
        shown = place.mapRect(area).toAlignedRect().adjusted(-1, -1, 1, 1)
        if max(shown.width(), shown.height()) > Atlas.LARGE:
            return

        def paint(painter):
            painter.setOpacity(item.effectiveOpacity())
            item.paint(painter, option, None)
        key = look, *(round(value, 3) for value in (place.m11(), place.m12(), place.m21(), place.m22(), place.dx(), place.dy()))
        if (sprite := self.atlas.get(key)) is None:
            sprite = self.atlas.add(key, shown.width(), shown.height(), _painted(shown, place, paint))
        self._show(sprite, shown.x() + x, shown.y() + y, WHITE)


    def level(self, name, paint, size) -> None:
        """The same for something that is not an item, over the whole screen."""
        zoom, left, top = self.view
        key = "level", name, size.width(), size.height()
        image = _painted(QRect(QPoint(), size), QTransform(zoom, 0, 0, zoom, left, top), paint)
        if (sprite := self.atlas.get(key)) is None:
            sprite = self.atlas.add(key, size.width(), size.height())
        self.atlas.write(sprite, image)
        self._show(sprite, 0, 0, WHITE)


def _painted(area, to_screen: QTransform, paint) -> QImage:
    image = QImage(area.size(), QImage.Format.Format_RGBA8888_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        painter.setTransform(to_screen * QTransform.fromTranslate(-area.x(), -area.y()))
        paint(painter)
    return image


def _plain(color) -> QColor:
    """A premultiplied color as Qt knows it."""
    red, green, blue, alpha = color
    return QColor.fromRgbF(*(min(1.0, value / alpha) for value in (red, green, blue)), alpha) if alpha else QColor(0, 0, 0, 0)


def _brush_key(brush):
    if brush is None:
        return None
    gradient = brush.gradient()
    if gradient is None:
        raise Unsupported("a pattern")
    ends = ((gradient.start().toTuple(), gradient.finalStop().toTuple()) if hasattr(gradient, "finalStop") else
            (gradient.center().toTuple(), gradient.radius()))
    return ends, tuple((round(stop, 4), color.rgba()) for stop, color in gradient.stops())


def fineness(scale: float) -> int:
    return 1 if scale <= 1 else 2 if scale <= 2 else 4 if scale <= 4 else 8


def _outlines(path, fineness: int) -> list:
    """The lines of a path. Its bends become short pieces that look round at this zoom."""
    outlines = path.toSubpathPolygons(QTransform.fromScale(fineness, fineness))
    return [[(point.x() / fineness, point.y() / fineness) for point in outline] for outline in outlines]


def _dashes(points, pattern) -> list:
    """The pieces of a broken line that show."""
    dashes, turn, left = [], 0, pattern[0]
    for (x, y), (next_x, next_y) in zip(points, points[1:]):
        length, gone = math.hypot(next_x - x, next_y - y), 0.0
        while gone < length:
            until = min(length, gone + left)
            if not turn % 2:
                dashes.append([(x + (next_x - x) * share / length, y + (next_y - y) * share / length) for share in (gone, until)])
            left -= until - gone
            gone = until
            if left <= 1e-9:
                turn += 1
                left = max(pattern[turn % len(pattern)], 1e-3)
    return dashes


def _clipped(x, y, next_x, next_y, area):
    """What of a line lies inside an area, or None."""
    left, top, right, bottom = area
    first, last = 0.0, 1.0
    along, down = next_x - x, next_y - y
    for step, room in ((-along, x - left), (along, right - x), (-down, y - top), (down, bottom - y)):
        if not step:
            if room < 0:
                return None
        elif step < 0:
            first = max(first, room / step)
        else:
            last = min(last, room / step)
    if first > last:
        return None
    return x + first * along, y + first * down, x + last * along, y + last * down
