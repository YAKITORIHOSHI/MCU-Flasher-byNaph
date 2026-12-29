"""The circuit map drawn by the graphics card.

The card draws everything on the map: the dots of the grid, boards, parts, wires, lights, the glass of the displays and the
charges. What a part looks like comes from its own `paint`, which writes shapes down on a `CardPainter` and does so again only
when the part changes. Moving or zooming the map and the flow of the charges change a few numbers for the card and no shape.
It works through Direct3D on Windows and OpenGL on Linux, which the Monaco editor in the same window uses too. Wherever
that fails, or a program only pretends to be a graphics card, `CircuitView` draws the same map with the processor.
"""

from __future__ import annotations

import os
import struct
import sys
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6 import QtGui
from PySide6.QtGui import (QImage, QMatrix4x4, QPainter, QRhi, QRhiBuffer, QRhiDepthStencilClearValue, QRhiDriverInfo,
                           QRhiGraphicsPipeline, QRhiSampler, QRhiShaderResourceBinding, QRhiShaderStage, QRhiTexture,
                           QRhiTextureSubresourceUploadDescription, QRhiTextureUploadDescription, QRhiTextureUploadEntry,
                           QRhiVertexInputAttribute, QRhiVertexInputBinding, QRhiVertexInputLayout, QRhiViewport, QShader)
from PySide6.QtWidgets import QRhiWidget, QStyleOptionGraphicsItem

from gui import look, theme
from gui.card_painter import BYTES, GRID, ON_SCREEN, Atlas, AtlasFull, CardPainter, Drawn, fineness
from gui.windows_cards import strongest

SHADERS = Path(__file__).resolve().parent / "shaders"
# Programs that do a graphics card's work on the processor, which is slower than drawing the map there directly.
PRETENDERS = ("llvmpipe", "softpipe", "swrast", "software", "gdi generic", "basic render", "swiftshader")
PATIENCE = .006  # seconds of a frame for texts and pictures that need another size after a zoom
ZOOM_ENDS = .08  # seconds without another step
LONGEST_FLOW = 30_000  # how far charges go before their places are counted anew, so that the card's numbers stay exact
_Use = QRhiShaderResourceBinding.StageFlag


def _described(about) -> tuple[str, bool]:
    """The name of a graphics card, and whether it only pretends to be one."""
    name = bytes(about.deviceName.data()).decode("utf-8", "replace").strip()
    return name, (about.deviceType == QRhiDriverInfo.DeviceType.CpuDevice
                  or any(pretender in name.casefold() for pretender in PRETENDERS))


def _name_of(card) -> str:
    """The graphics card's name, or an error when it only pretends to be one."""
    name, pretends = _described(card.driverInfo())
    name = name or card.backendName()
    if pretends and os.environ.get("MCU_SIM_GPU") != "any":
        raise RuntimeError(f"This computer has no graphics card that helps here ({name}).")
    return name


def _choose_card(cards) -> None:
    """Use the strongest of several graphics cards. Windows' first one can be the slow one that a laptop's screen hangs on, or a
    virtual screen or remote access, which only pretends. Qt reads the choice wherever it opens a card."""
    usable = [number for number, card in enumerate(cards) if not _described(card.info())[1]]
    if not usable or "QT_D3D_ADAPTER_INDEX" in os.environ:
        return
    best = usable[0]
    if len(usable) > 1:
        try:
            best = strongest()
        except (OSError, AttributeError, ValueError):
            pass  # an older Windows does not rank them, so its first real one stays
    if best and best in usable:
        os.environ["QT_D3D_ADAPTER_INDEX"] = str(best)


def find_card() -> str:
    """Name the graphics card before the window has to do with it, or say why there is none.

    A window that was once drawn through a pretender stays slow after that, so this comes before the first `MapSurface`.
    """
    if sys.platform == "win32":
        kind, setup = QRhi.Implementation.D3D11, QtGui.QRhiD3D11InitParams()
        try:
            _choose_card(QRhi.enumerateAdapters(kind, setup))
        except (AttributeError, TypeError, RuntimeError):
            pass  # then Windows' own choice has to do
        card = QRhi.create(kind, setup)
    else:
        setup = QtGui.QRhiGles2InitParams()
        surface = QtGui.QRhiGles2InitParams.newFallbackSurface()  # it has to outlive the card
        setup.fallbackSurface = surface
        card = QRhi.create(QRhi.Implementation.OpenGLES2, setup)
    if card is None:
        raise RuntimeError("Qt found no graphics card.")
    return _name_of(card)


class Sheet:
    """The drawings of one level of the map, one after the other in a buffer of the card."""

    def __init__(self):
        self._shown, self._starts, self.runs, self.data = [], [], [], bytearray()
        self._news = None  # what changed since the card has the buffer: pairs of a place and the data for it, or all with None
        self.buffer = None

    def show(self, drawings: list) -> None:
        before, self._shown = self._shown, drawings
        if len(before) == len(drawings):
            changed = [number for number, (old, new) in enumerate(zip(before, drawings)) if old is not new]
            if all(before[number].runs == drawings[number].runs for number in changed):
                for number in changed:
                    data, start = drawings[number].data, self._starts[number]
                    if data != before[number].data:
                        self.data[start:start + len(data)] = data
                        if self._news is not None:
                            self._news.append((start, data))
                return
        self.data, self._starts, self.runs, self._news = bytearray(), [], [], None
        for drawing in drawings:
            self._starts.append(len(self.data))
            self.data += drawing.data
            for page, count in drawing.runs:
                if self.runs and (page < 0 or self.runs[-1][0] in (page, -1)):
                    self.runs[-1][0] = max(page, self.runs[-1][0])
                    self.runs[-1][1] += count
                else:
                    self.runs.append([page, count])

    def send(self, card, updates) -> None:
        if self.data and (self.buffer is None or self.buffer.size() < len(self.data)):
            if self.buffer is not None:
                self.buffer.destroy()
            self.buffer = _made(card.newBuffer(QRhiBuffer.Type.Static, QRhiBuffer.UsageFlag.VertexBuffer, max(4096, 3 * len(self.data) // 2)))
            self._news = None
        for start, data in [(0, bytes(self.data))] if self._news is None else self._news:
            if data:
                updates.uploadStaticBuffer(self.buffer, start, data)
        self._news = []


def _made(resource):
    if not resource.create():
        raise RuntimeError("The graphics card refused to draw the map.")
    return resource


class MapSurface(QRhiWidget):
    works = Signal(str)  # the name of the graphics card, once it has drawn the first frame
    fails = Signal(str)  # why it cannot be used
    LEVELS = "grid", "items", "marks", "contacts", "front", "charges", "warnings", "well"  # from below

    def __init__(self, view):
        super().__init__(view)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._view = view
        self._card = None  # what the resources below belong to
        self._done = False  # it works, or it failed
        self._option = QStyleOptionGraphicsItem()
        self._option.exposedRect = QRectF(-1e6, -1e6, 2e6, 2e6)
        self.painter = CardPainter(Atlas(), 1.0)
        self._scene = None  # what the drawings belong to: the scene and the theme
        self._look, self._looked = None, 0.0  # the last zoom, and since when
        self.has_picture = False  # a frame can show again what it has
        self.settled = False  # no text waits to be drawn for a new zoom
        self.odd = set()  # what had to be drawn as one picture, which selftests look at
        self.renderFailed.connect(lambda: self._fail("Qt found no graphics card for this window."))

    # ── what there is to draw ────────────────────────────────────────────────
    def _forget_drawings(self) -> None:
        """Paint everything anew: for another theme, scene or card, or when the card has no room left for pictures."""
        view = self._view
        self.painter.forget()
        self._scene = view.scene(), theme.Theme.active_theme
        for item in view.scene().in_order():
            item.forget_drawing()
        self._drawn, self._ends, self._flows = {}, {}, {}  # of each item, and of the ends and the charges of each wire
        self._begun = None  # where the charges were when their places were counted
        self._marks = self._order = self._well = self._grid = None
        for sheet in self._sheets.values():
            sheet.show([])
        for texture, _bindings in self._pages:
            texture.destroy()
        self._pages = []
        self.has_picture = False

    def _take(self, kept: dict, key) -> Drawn:
        """The drawing that the painter has now. The atlas keeps the pictures in it, and may give up the ones of the last."""
        drawn, before = self.painter.take(), kept.get(key)
        self.painter.atlas.hold(drawn.sprites)
        if before is not None:
            self.painter.atlas.let_go(before.sprites)
        kept[key] = drawn
        return drawn

    def _paint(self, item) -> None:
        """Let an item write down its shapes."""
        self.painter.begin(item)
        try:
            item.paint(self.painter, self._option, None)
        except AtlasFull:
            raise
        except Exception as error:  # noqa: BLE001 - it needs a real QPainter, and the rest of the map does not
            self.odd.add(f"{type(item).__name__}: {error!r}")
            self.painter.begin()
            self.painter.whole(item, item.boundingRect(), self._option, object())

    def _items(self, scene, visible) -> tuple[list, list]:
        """The drawings of all parts, boards and wires that can be seen, and of the ends of the wires. Only what changed is
        painted. While somebody zooms, the card stretches the texts that it has, and they become sharp afterwards."""
        painter, items, ends, now = self.painter, [], [], time.perf_counter()
        fine, look = fineness(painter.view[0]), painter.look_from
        if look != self._look:
            self._look, self._looked = look, now
        until = now + PATIENCE if now - self._looked >= ZOOM_ENDS else now
        self.settled = True
        for item in scene.in_order():
            drawn = item.drawn
            if drawn is None or drawn.fine != fine or drawn.view != look and drawn.view is not None:
                if not item.isVisible() or not item.sceneBoundingRect().intersects(visible):
                    continue
                if drawn is None or time.perf_counter() < until:
                    self._paint(item)
                    drawn = item.drawn = self._take(self._drawn, item)
                    if (route := scene.wire_route(item)) is not None:
                        painter.begin()
                        item.paint_contacts(painter, route, scene.editable and item.isSelected())
                        self._take(self._ends, item)
                else:
                    self.settled = False
            items.append(drawn)
            if item in self._ends:
                ends.append(self._ends[item])
        return items, ends

    def _collect(self, view, scene) -> None:
        """Bring every level up to date."""
        painter, sheets = self.painter, self._sheets
        ratio, to_view = view.viewport().devicePixelRatioF(), view.viewportTransform()
        painter.ratio = ratio
        painter.look(to_view.m11() * ratio, to_view.dx() * ratio, to_view.dy() * ratio)
        visible = view.mapToScene(view.viewport().rect()).boundingRect()

        def fresh(level, paint, *args) -> None:
            painter.begin()
            try:
                paint(painter, *args)
            except AtlasFull:
                raise
            except Exception as error:  # noqa: BLE001 - as above
                self.odd.add(f"{level}: {error!r}")
                painter.begin()
                painter.level(level, lambda painter: paint(painter, *args), (view.viewport().size() * ratio))
            sheets[level].show([self._take(self._drawn, level)])

        if (order := scene.in_order()) is not self._order:
            self._order = order
            for gone in self._drawn.keys() - set(order) - set(self.LEVELS):
                painter.atlas.let_go(self._drawn.pop(gone).sprites)
                for kept in (self._ends, self._flows):
                    if gone in kept:
                        painter.atlas.let_go(kept.pop(gone).sprites)
        items, ends = self._items(scene, visible)
        sheets["items"].show(items)
        fresh("grid", self._paint_grid, view, visible)
        sheets["contacts"].show(ends)
        if (marks := (scene.marks(), painter.view)) != self._marks:
            self._marks = marks
            fresh("marks", scene.paint_marks, visible)
        fresh("warnings", self._paint_warnings, scene)
        fresh("front", scene.paint_front, visible)
        come = scene.charges_come()
        if self._begun is None or not 0 <= come - self._begun < LONGEST_FLOW:
            self._begun = come
        sheets["charges"].show([wire.flow_on_card(painter, self._begun, lambda wire: self._take(self._flows, wire)) for wire in scene.flowing_wires()])
        self._come = come - self._begun

    def _paint_grid(self, painter, view, visible) -> None:
        # Every zoom has a tile of its own. While somebody zooms, the card stretches the last one, as it does with the texts.
        size, length = view.grid_size()
        light = theme.glass_is_light()
        stretched = self._grid is not None and self._grid[1:] == (length, light) and time.perf_counter() - self._looked < ZOOM_ENDS
        if not stretched:
            self._grid = view.grid_tile()[0], length, light
        elif self._grid[0].width() != size:
            self.settled = False
        tile = self._grid[0]
        x, y, width, height = visible.getRect()
        sprite = painter.kept(tile)
        painter.shape(GRID, (1.0, 0.0, 0.0, 1.0), (x + width / 2, y + height / 2, width / 2 + 1, height / 2 + 1), piece=sprite.piece,
                      first=length, sprite=sprite)

    def _paint_warnings(self, painter, scene) -> None:
        """They lie over the charges, which must not cover their text."""
        for badge in scene.warnings():
            painter.whole(badge, badge.boundingRect(), self._option, ("warning", badge.text(), badge.burning))

    # ── the graphics card ────────────────────────────────────────────────────
    def _fail(self, why: str) -> None:
        if not self._done or self._card is not None:
            self._done, self._card = True, None
            self.fails.emit(why)

    def initialize(self, commands) -> None:
        if self._card is self.rhi() or self._done and self._card is None:
            return
        try:
            self._prepare()
        except Exception as error:  # noqa: BLE001 - whatever a driver answers, the map must still be drawn
            self._fail(str(error))

    def _prepare(self) -> None:
        card = self.rhi()
        self.name = _name_of(card)
        usage = QRhiBuffer.UsageFlag
        self._corners = _made(card.newBuffer(QRhiBuffer.Type.Immutable, usage.VertexBuffer, 32))
        self._screen = _made(card.newBuffer(QRhiBuffer.Type.Dynamic, usage.UniformBuffer, 80))
        smooth, edge = QRhiSampler.Filter.Linear, QRhiSampler.AddressMode.ClampToEdge
        self._sampler = _made(card.newSampler(smooth, smooth, QRhiSampler.Filter.None_, edge, edge))
        self._sheets, self._pages, self._scene = {level: Sheet() for level in self.LEVELS}, [], None
        self._blank = self._page(card, QSize(1, 1))  # for shapes that show no picture
        self._well = None
        pipeline = card.newGraphicsPipeline()
        blend = QRhiGraphicsPipeline.TargetBlend()
        blend.enable = True
        blend.srcColor = blend.srcAlpha = QRhiGraphicsPipeline.BlendFactor.One
        blend.dstColor = blend.dstAlpha = QRhiGraphicsPipeline.BlendFactor.OneMinusSrcAlpha
        pipeline.setTargetBlends([blend])
        pipeline.setTopology(QRhiGraphicsPipeline.Topology.TriangleStrip)
        pipeline.setShaderStages([QRhiShaderStage(kind, QShader.fromSerialized((SHADERS / name).read_bytes()))
                                  for kind, name in ((QRhiShaderStage.Type.Vertex, "map.vert.qsb"),
                                                     (QRhiShaderStage.Type.Fragment, "map.frag.qsb"))])
        layout, numbers = QRhiVertexInputLayout(), QRhiVertexInputAttribute.Format
        layout.setBindings([QRhiVertexInputBinding(8),
                            QRhiVertexInputBinding(BYTES, QRhiVertexInputBinding.Classification.PerInstance)])
        layout.setAttributes([QRhiVertexInputAttribute(0, 0, numbers.Float2, 0),
                              *(QRhiVertexInputAttribute(1, 1 + four, numbers.Float4, 16 * four) for four in range(BYTES // 16))])
        pipeline.setVertexInputLayout(layout)
        pipeline.setShaderResourceBindings(self._blank[1])
        pipeline.setRenderPassDescriptor(self.renderTarget().renderPassDescriptor())
        self._pipeline = _made(pipeline)
        self._fresh = True
        self._card = card

    def _page(self, card, size: QSize) -> tuple:
        """A texture, and what lets the shaders read it."""
        texture = _made(card.newTexture(QRhiTexture.Format.RGBA8, size))
        bindings = card.newShaderResourceBindings()
        bindings.setBindings([QRhiShaderResourceBinding.uniformBuffer(0, _Use.VertexStage | _Use.FragmentStage, self._screen),
                              QRhiShaderResourceBinding.sampledTexture(1, _Use.FragmentStage, texture, self._sampler)])
        return texture, _made(bindings)

    def releaseResources(self) -> None:
        self._card = None

    def render(self, commands) -> None:
        if self._card is None:
            return
        began = time.perf_counter()
        try:
            self._draw(commands)
        except Exception as error:  # noqa: BLE001 - the map must still be drawn
            self._fail(str(error) or type(error).__name__)
            return
        self._view.frame_seconds = time.perf_counter() - began
        if not self.settled:
            QTimer.singleShot(0 if time.perf_counter() - self._looked >= ZOOM_ENDS else int(1000 * ZOOM_ENDS), self, self.update)
        if not self._done:
            self._done = True
            self.works.emit(self.name)

    def _draw(self, commands) -> None:
        view, card, target = self._view, self._card, self.renderTarget()
        size, scene = target.pixelSize(), view.scene()
        with view.engine_rests() as rests:
            if rests or not self.has_picture:
                if self._scene != (scene, theme.Theme.active_theme):
                    self._forget_drawings()
                try:
                    self._collect(view, scene)
                except AtlasFull:
                    self._forget_drawings()
                    self._collect(view, scene)
                self.has_picture = True
        updates = card.nextResourceUpdateBatch()
        if self._fresh:
            updates.uploadStaticBuffer(self._corners, struct.pack("8f", 0, 0, 1, 0, 0, 1, 1, 1))
            self._fresh = False
        self._send_pictures(card, updates)
        self._send_well(card, updates, size)
        for sheet in self._sheets.values():
            sheet.send(card, updates)
        ratio, to_view = view.viewport().devicePixelRatioF(), view.viewportTransform()
        pixels = QMatrix4x4(card.clipSpaceCorrMatrix())
        pixels.ortho(0, size.width(), size.height(), 0, -1, 1)
        updates.updateDynamicBuffer(self._screen, 0, struct.pack("20f", *pixels.data(), to_view.m11() * ratio, to_view.dx() * ratio,
                                                                 to_view.dy() * ratio, self._come))
        commands.beginPass(target, theme.map_color(), QRhiDepthStencilClearValue(1.0, 0), updates)
        commands.setGraphicsPipeline(self._pipeline)
        commands.setViewport(QRhiViewport(0, 0, size.width(), size.height()))
        for level, sheet in self._sheets.items():
            first = 0
            for page, count in sheet.runs:
                commands.setShaderResources((self._well_page if level == "well" else self._pages[page] if page >= 0 else self._blank)[1])
                commands.setVertexInput(0, [(self._corners, 0), (sheet.buffer, first * BYTES)])
                commands.draw(4, count)
                first += count
        commands.endPass()

    def _send_pictures(self, card, updates) -> None:
        """Bring what the atlas has new to its textures. The images stay until the card has taken them."""
        self._on_the_way = []
        for number, page in enumerate(self.painter.atlas.pages):
            if number == len(self._pages):
                self._pages.append(self._page(card, QSize(page.side, page.side)))
            entries = []
            for sprite, image, _owner in page.news:
                piece = QRhiTextureSubresourceUploadDescription(image)
                piece.setDestinationTopLeft(QPoint(sprite.x, sprite.y))
                entries.append(QRhiTextureUploadEntry(0, 0, piece))
            if entries:
                description = QRhiTextureUploadDescription()
                description.setEntries(entries)
                updates.uploadTexture(self._pages[number][0], description)
                self._on_the_way.append(page.news)
                page.news = []

    def _send_well(self, card, updates, size) -> None:
        """The round corners and the rim of the map, over everything else."""
        ratio = self._view.viewport().devicePixelRatioF()
        if (well := (size, ratio, theme.Theme.active_theme)) == self._well:
            return
        self._well = well
        image = QImage(size, QImage.Format.Format_RGBA8888_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            look.paint_well(painter, QRectF(0, 0, size.width() / ratio, size.height() / ratio))
        self._well_page = self._page(card, size)
        updates.uploadTexture(self._well_page[0], image)
        wide, high = size.width() / 2, size.height() / 2
        self.painter.begin()
        self.painter.shape(ON_SCREEN, (1.0, 0.0, 0.0, 1.0), (wide, high, wide, high), piece=(0.0, 0.0, 2 * wide, 2 * high))
        self._sheets["well"].show([self.painter.take()])
