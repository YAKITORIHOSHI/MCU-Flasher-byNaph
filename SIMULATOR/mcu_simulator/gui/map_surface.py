"""The circuit map drawn by the graphics card.

`CircuitView` keeps the map without its moving charges as one picture. Here that picture is a texture on the card, and only
the parts of it that change are sent there again. The card puts it on the screen for every frame, with the charges on top.
It works through Direct3D on Windows and OpenGL on Linux, which the Monaco editor in the same window uses too. Wherever
that fails, or a program only pretends to be a graphics card, `CircuitView` draws the same map with the processor.
"""

from __future__ import annotations

import os
import struct
import sys
import time
from array import array
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6 import QtGui
from PySide6.QtGui import (QImage, QMatrix4x4, QPainter, QRhi, QRhiBuffer, QRhiDepthStencilClearValue, QRhiDriverInfo,
                           QRhiGraphicsPipeline, QRhiSampler, QRhiShaderResourceBinding, QRhiShaderStage, QRhiTexture,
                           QRhiTextureSubresourceUploadDescription, QRhiTextureUploadDescription, QRhiTextureUploadEntry,
                           QRhiVertexInputAttribute, QRhiVertexInputBinding, QRhiVertexInputLayout, QRhiViewport, QShader)
from PySide6.QtWidgets import QRhiWidget

from gui import look, theme

SHADERS = Path(__file__).resolve().parent / "shaders"
# Programs that do a graphics card's work on the processor, which is slower than drawing the map there directly.
PRETENDERS = ("llvmpipe", "softpipe", "swrast", "software", "gdi generic", "basic render", "swiftshader")
MOST_KINDS = 300  # of charges that keep their place: both signs and every PWM value
QUAD = 32  # bytes: the place and the piece of a rectangle, four numbers each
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
    """Let Windows use the best of several graphics cards. Its first one can be a virtual screen or remote access, which only
    pretends, and then the real one behind it was never asked. Qt reads the choice wherever it opens a card."""
    kinds = QRhiDriverInfo.DeviceType
    better = {kinds.DiscreteDevice: 0, kinds.IntegratedDevice: 1, kinds.ExternalDevice: 1}
    usable = [(better.get(card.info().deviceType, 2), number) for number, card in enumerate(cards) if not _described(card.info())[1]]
    # Windows' own first choice stays when it is a real card: it is the one that the screen hangs on.
    if usable and usable[0][1] and "QT_D3D_ADAPTER_INDEX" not in os.environ:
        os.environ["QT_D3D_ADAPTER_INDEX"] = str(min(usable)[1])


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


class MapSurface(QRhiWidget):
    works = Signal(str)  # the name of the graphics card, once it has drawn the first frame
    fails = Signal(str)  # why it cannot be used

    def __init__(self, view):
        super().__init__(view)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._view = view
        self._card = None  # what the resources below belong to
        self._done = False  # it works, or it failed
        self._quads = array("f")
        self._kinds = []  # the pictures of the charges: a sign or the value of a PWM output
        self._badges = {}  # each of them: its place in the texture of the charges
        self._moved = False  # whether these places are others than before
        self._atlas = QImage()
        self._sizes = {}
        self.renderFailed.connect(lambda: self._fail("Qt found no graphics card for this window."))

    # ── the charges ──────────────────────────────────────────────────────────
    def drawPixmap(self, point, badge) -> None:
        """Take a charge from `WireItem.paint_flow`, which paints them one by one without a graphics card."""
        scale, left, top = self._map
        size = badge.deviceIndependentSize()
        x, y, width, height = point.x() * scale + left, point.y() * scale + top, size.width() * scale, size.height() * scale
        if any(label.contains(x + width / 2, y + height / 2) for label in self._labels):
            return  # a charge must not cover the text of a warning
        self._quads.extend((x, y, width, height, *(self._badges.get(badge.cacheKey()) or self._add_badge(badge))))

    def _add_badge(self, badge) -> tuple:
        """Give a new kind of charge its place. The texture is as wide as the widest of them."""
        image = badge.toImage().convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
        image.setDevicePixelRatio(1)
        self._kinds = rows = [*self._kinds, (badge.cacheKey(), image)][-MOST_KINDS:]
        self._atlas = QImage(max(one.width() for _, one in rows) + 2, sum(one.height() + 2 for _, one in rows),
                             QImage.Format.Format_RGBA8888_Premultiplied)
        self._atlas.fill(Qt.GlobalColor.transparent)
        width, height, y, self._badges = self._atlas.width(), self._atlas.height(), 1, {}
        with QPainter(self._atlas) as painter:
            for key, one in rows:
                painter.drawImage(1, y, one)
                self._badges[key] = 1 / width, y / height, one.width() / width, one.height() / height
                y += one.height() + 2
        self._moved = True
        return self._badges[badge.cacheKey()]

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
        dynamic, usage = QRhiBuffer.Type.Dynamic, QRhiBuffer.UsageFlag
        self._corners = self._made(card.newBuffer(QRhiBuffer.Type.Immutable, usage.VertexBuffer, 32))
        self._screen = self._made(card.newBuffer(dynamic, usage.UniformBuffer, 64))
        self._places = self._made(card.newBuffer(dynamic, usage.VertexBuffer, 512 * QUAD))
        sharp, smooth, edge = QRhiSampler.Filter.Nearest, QRhiSampler.Filter.Linear, QRhiSampler.AddressMode.ClampToEdge
        self._samplers = {kind: self._made(card.newSampler(kind, kind, QRhiSampler.Filter.None_, edge, edge))
                          for kind in (sharp, smooth)}
        self._textures = {name: self._made(card.newTexture(QRhiTexture.Format.RGBA8, QSize(1, 1)))
                          for name in ("picture", "charges", "well")}
        self._bindings = {name: self._made(self._bound(card, name)) for name in self._textures}
        self._sizes, self._fresh = {}, True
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
                            QRhiVertexInputBinding(QUAD, QRhiVertexInputBinding.Classification.PerInstance)])
        layout.setAttributes([QRhiVertexInputAttribute(0, 0, numbers.Float2, 0), QRhiVertexInputAttribute(1, 1, numbers.Float4, 0),
                              QRhiVertexInputAttribute(1, 2, numbers.Float4, 16)])
        pipeline.setVertexInputLayout(layout)
        pipeline.setShaderResourceBindings(self._bindings["picture"])
        pipeline.setRenderPassDescriptor(self.renderTarget().renderPassDescriptor())
        self._pipeline = self._made(pipeline)
        self._card = card

    @staticmethod
    def _made(resource):
        if not resource.create():
            raise RuntimeError("The graphics card refused to draw the map.")
        return resource

    def _bound(self, card, name):
        bindings = card.newShaderResourceBindings()
        sampler = self._samplers[QRhiSampler.Filter.Linear if name == "charges" else QRhiSampler.Filter.Nearest]
        bindings.setBindings([QRhiShaderResourceBinding.uniformBuffer(0, _Use.VertexStage, self._screen),
                              QRhiShaderResourceBinding.sampledTexture(1, _Use.FragmentStage, self._textures[name], sampler)])
        return bindings

    def releaseResources(self) -> None:
        self._card = None

    def _send(self, updates, name: str, image: QImage, areas=None) -> None:
        """Bring a texture up to date with an image, or only with these pieces of it."""
        texture = self._textures[name]
        if self._sizes.get(name) != image.size():
            texture.setPixelSize(image.size())
            self._made(texture)
            self._bindings[name].destroy()
            self._made(self._bindings[name])
            self._sizes[name], areas = image.size(), None
        if areas is None:
            updates.uploadTexture(texture, image)
            return
        entries = []
        for area in areas:
            piece = QRhiTextureSubresourceUploadDescription(image)
            piece.setSourceTopLeft(area.topLeft())
            piece.setSourceSize(area.size())
            piece.setDestinationTopLeft(area.topLeft())
            entries.append(QRhiTextureUploadEntry(0, 0, piece))
        if entries:
            description = QRhiTextureUploadDescription()
            description.setEntries(entries)
            updates.uploadTexture(texture, description)

    def render(self, commands) -> None:
        if self._card is None:
            return
        began = time.perf_counter()
        try:
            self._draw(commands)
        except Exception as error:  # noqa: BLE001 - the map must still be drawn
            self._fail(str(error))
            return
        self._view.frame_seconds = time.perf_counter() - began
        if not self._done:
            self._done = True
            self.works.emit(self.name)

    def _draw(self, commands) -> None:
        view, card, target = self._view, self._card, self.renderTarget()
        size = target.pixelSize()
        updates = card.nextResourceUpdateBatch()
        with view.engine_rests() as rests:
            areas = view.draw_picture() if rests else []
            if rests:
                self._collect(view, size)
        picture = view.picture
        ratio = picture.devicePixelRatio()
        pieces = [QRect(QPoint(int(area.x() * ratio), int(area.y() * ratio)),
                        QPoint(int(area.right() * ratio + ratio), int(area.bottom() * ratio + ratio))) & picture.rect() for area in areas]
        self._send(updates, "picture", picture, None if self._fresh else pieces)
        well = size, ratio, theme.Theme.active_theme
        if self._fresh or well != self._well:
            self._well = well
            image = QImage(size, QImage.Format.Format_RGBA8888_Premultiplied)
            image.setDevicePixelRatio(ratio)
            image.fill(Qt.GlobalColor.transparent)
            with QPainter(image) as painter:
                look.paint_well(painter, QRectF(0, 0, size.width() / ratio, size.height() / ratio))
            self._send(updates, "well", image)
        if (self._moved or self._fresh) and not self._atlas.isNull():
            self._send(updates, "charges", self._atlas)
        if self._fresh:
            updates.uploadStaticBuffer(self._corners, struct.pack("8f", 0, 0, 1, 0, 0, 1, 1, 1))
        self._fresh = False
        pixels = QMatrix4x4(card.clipSpaceCorrMatrix())
        pixels.ortho(0, size.width(), size.height(), 0, -1, 1)
        updates.updateDynamicBuffer(self._screen, 0, struct.pack("16f", *pixels.data()))
        data = self._quads.tobytes()
        if len(data) > self._places.size():
            self._places.setSize(2 * len(data))
            self._made(self._places)
        updates.updateDynamicBuffer(self._places, 0, data)
        commands.beginPass(target, theme.map_color(), QRhiDepthStencilClearValue(1.0, 0), updates)
        commands.setGraphicsPipeline(self._pipeline)
        commands.setViewport(QRhiViewport(0, 0, size.width(), size.height()))
        # The picture, the charges on it, and the round corners of the map over both.
        for name, first, count in (("picture", 0, 1), ("charges", 2, len(data) // QUAD - 2), ("well", 1, 1)):
            if count:
                commands.setShaderResources(self._bindings[name])
                commands.setVertexInput(0, [(self._corners, 0), (self._places, first * QUAD)])
                commands.draw(4, count)
        commands.endPass()

    def _collect(self, view, size) -> None:
        """The rectangles of this frame: the picture, the round corners, and then every charge."""
        ratio = view.picture.devicePixelRatio()
        to_view = view.viewportTransform()
        self._map = to_view.m11() * ratio, to_view.dx() * ratio, to_view.dy() * ratio
        self._labels = [QRectF(area.topLeft() * ratio, area.size() * ratio) for area in view.scene().warning_labels(to_view)]
        whole = 0, 0, size.width(), size.height(), 0, 0, 1, 1
        visible = view.mapToScene(view.viewport().rect()).boundingRect()
        for attempt in range(3):  # a new kind of charge moves the others in their texture, so they are placed once more
            self._moved, self._quads = False, array("f", (*whole, *whole))
            view.scene().place_charges(self, visible, self._map[0])
            if not self._moved:
                break
        self._moved = attempt > 0
