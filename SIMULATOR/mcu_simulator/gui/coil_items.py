"""The map's pictures of coils and what they move: the inductor, the transformer, the vibration motor, the bare relays, the stepper motor, the
buzzer, and what usually drives or feeds them: the transistors for it and the USB cable."""

from __future__ import annotations

from math import cos, pi, sin

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen

from gui import component_art
from gui.canvas_items import (PART_ITEM_CLASSES, ModuleItem, Pad, PrintedItem, ResistorItem, _component_svg, _draw_svg,
                              _light_glow, row)
from gui.part_items import LooseItem

ModuleItem.ART |= {
    "vibration-motor": ("MOTORS/vibration-motor.svg", row(25, 120, "M+", "M-")),
    "relay-spdt": ("RELAYS/lu-5-r.svg", {"COIL1": (15, 5), "COM": (45, 5), "NO": (150, 5), "COIL2": (15, 110), "NC": (150, 110)}),
    "relay-dpdt": ("RELAYS/ks2e.svg", {name + end: (x, y) for name, x in (("COIL", 15), ("COM", 60), ("NC", 90), ("NO", 120)) for end, y in (("1", 5), ("2", 80))}),
    "stepper": ("MOTORS/stepper.svg", row(45, 195, "BLUE", "PINK", "YELLOW", "ORANGE", "RED")),
    "uln2003": ("MOTORS/uln2003.svg", {**row(15, 10, "IN1", "IN2", "IN3", "IN4"), **row(105, 10, "GND", "VCC"), **row(45, 160, "A", "B", "C", "D", "COM")}),
    "stepper-set": ("MOTORS/stepper-set.svg", {**row(15, 10, "IN1", "IN2", "IN3", "IN4"), **row(105, 10, "GND", "VCC")}),
    "buzzer": ("BASIC/buzzer.svg", row(40, 120, "GND", "S")),
    "buzzer-active": ("BASIC/buzzer-active.svg", row(40, 120, "GND", "S")),
    "tip120": ("TRANSISTORS/tip120.svg", row(15, 105, "B", "C", "E")),
    "nmos-small": ("TRANSISTORS/2n7000.svg", row(10, 60, "S", "G", "D")),
    "pmos-small": ("TRANSISTORS/bs250.svg", row(10, 60, "D", "G", "S")),
    "usb-cable": ("CABLES/usb-a-bare.svg", {name: (325, y) for name, y in (("V+", 20), ("D-", 35), ("D+", 50), ("GND", 65))}),
}


class InductorItem(PrintedItem):
    """It looks like what someone would buy for its value: the drawing, its size and its pins follow from that."""
    LOOKS = "inductance", "unit", "rating"
    PINS = {"axial": ((0, 10), (60, 10)), "air": ((0, 20), (75, 20)), "drum": ((15, 60), (30, 60)), "ring": ((25, 75), (55, 75)), "iron": ((30, 100), (90, 100))}

    def _layout_pads(self) -> None:
        self._style = self.part.style
        self._pads = [Pad(name, QPointF(*spot), info["label"])
                      for spot, (name, info) in zip(self.PINS[self._style], self.part.terminals().items())]

    def caption(self) -> str:
        return f"{self.part.spec().partition(',')[0]} inductor"

    def art(self) -> str:
        part, props = self.part, self.part.props
        value, rating = part.spec().split(", ")
        *_, most = turns = component_art.INDUCTOR_TURNS.get(part.style, (1,))
        fewest = turns[0]
        step = {"air": part.henries / 1e-6, "ring": part.henries / .1}.get(part.style, 0)
        bands = ResistorItem.band_colors(float(f"{part.henries * 1e6:.1e}")) if part.style == "axial" else ()
        return component_art.inductor(part.style, value.replace(" ", ""), rating, bands, float(props["rating"]),
                                      round(fewest + (most - fewest) * min(1.0, step) ** .25))

    def refresh(self) -> None:
        if self.part.style != self._style:
            self.prepareGeometryChange()
            self._layout_pads()
            self._straight = [pad.pos for pad in self._pads]
            self._bend_legs()
            if self.scene() is not None:
                self.scene().pins_changed(self)
        super().refresh()


class TransformerItem(PrintedItem):
    """Its picture follows its core, and its pins follow its type."""
    PLUGS = False
    LOOKS = "type", "core", "dots", "primary", "secondary", "power"
    PICTURES = {"Air": "air", "Iron": "iron", "Laminated iron": "laminated", "Ferrite": "ferrite"}
    SPOTS = {"P1": (5, 45), "P2": (5, 105), "S1": (170, 45), "CT": (170, 75), "S2": (170, 105)}

    def _layout_pads(self) -> None:
        self._pads = [Pad(name, QPointF(*self.SPOTS[name]), info["label"]) for name, info in self.part.terminals().items()]

    def caption(self) -> str:
        return f"{self.part.spec().partition(',')[0]} transformer"

    def art(self) -> str:
        volts, rating = self.part.spec().split(", ")
        ends = tuple(self.SPOTS[name][1] for name in self.part.terminals() if name[0] in "SC")
        return component_art.transformer(self.PICTURES[self.part.props["core"]], volts.replace(" V to ", ":"), rating, ends,
                                         (45, 105 if self.part.props["dots"] == "Inverted" else 45))

    def refresh(self) -> None:
        if len(self._pads) != len(self.part.terminals()):
            self.prepareGeometryChange()
            self._layout_pads()
            self._straight = [pad.pos for pad in self._pads]
            self._bend_legs()
            if self.scene() is not None:
                self.scene().pins_changed(self)
        super().refresh()


class _Lively(ModuleItem):
    """It moves for as long as it runs, so it is drawn again even when its state stays the same."""
    ANIMATED = True
    beat = 0

    def running(self) -> bool:
        raise NotImplementedError

    def refresh(self):
        super().refresh()
        if self.running():
            self.beat += 1
            self.update()


class VibrationMotorItem(_Lively, LooseItem):
    def running(self):
        return self.part.state()["shake"] > .02

    def draw_body(self, painter, rect):
        state, middle = self.part.state(), QPointF(32.5, 32)
        shake = state["shake"]
        painter.save()
        if shake > .02:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for side in (-1, 1):  # the air beside it trembles
                for ring in range(2):
                    painter.setPen(QPen(QColor(90, 104, 114, round((150 - 60 * ring) * shake)), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    size = 35 + 6 * ring + self.beat % 2 * 1.5
                    painter.drawArc(QRectF(middle.x() - size, middle.y() - size, 2 * size, 2 * size), (0 if side > 0 else 180) * 16 - 28 * 16, 56 * 16)
            painter.translate(1.8 * shake * cos(self.beat * 2.4), 1.8 * shake * sin(self.beat * 3.7))
        super().draw_body(painter, rect)
        painter.translate(middle)
        painter.rotate(state["angle"] if shake < .5 else self.beat * 97)
        painter.setOpacity(1 - .45 * shake)
        _draw_svg(painter, _component_svg("MOTORS/vibration-weight.svg"), QRectF(-32.5, -32, 65, 64))
        painter.restore()


class BareRelayItem(ModuleItem):
    """The symbol on its case moves with its contact, and is lit while the coil holds it."""
    LEVERS = {"relay-spdt": (((122, 60), (140, 74), (140, 46)),), "relay-dpdt": (((108, 31), (130, 37), (130, 25)), ((108, 55), (130, 61), (130, 49)))}

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        on, dark = self.part.state()["on"], self.part.KIND == "relay-dpdt"
        color = QColor("#d3231c" if dark else "#4be08d") if on else QColor("#3a2503" if dark else "#e8ecee")
        painter.setPen(QPen(color, 1.8 if on else 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for pivot, closed, opened in self.LEVERS[self.part.KIND]:
            painter.drawLine(QPointF(*pivot), QPointF(*(opened if on else closed)))


def _paint_axle(painter, middle, angle):
    painter.save()
    painter.translate(middle)
    painter.rotate(angle)
    _draw_svg(painter, _component_svg("MOTORS/stepper-axle.svg"), QRectF(-14, -14, 28, 28))
    painter.restore()


class StepperItem(LooseItem):
    ANIMATED = True

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        _paint_axle(painter, QPointF(75, 39), self.part.state()["angle"])


class StepperDriverItem(LooseItem):
    ANIMATED = True

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        state = self.part.state()
        for number, on in enumerate(state["on"]):
            if on:
                spot = QPointF(30 + 22 * number, 114)
                painter.setPen(QPen(QColor("#8c1712"), .8))
                painter.setBrush(QColor("#ff5a4d"))
                painter.drawEllipse(spot, 6, 6)
                _light_glow(painter, spot, QColor("#ff5a4d"), 15, .8)
        if "angle" in state:
            _paint_axle(painter, QPointF(252, 50), state["angle"])


class BuzzerItem(_Lively):
    """It makes no sound here: it trembles, and waves leave it. They come closer together for a higher tone."""

    def running(self):
        return self.part.state()["active"]

    def draw_body(self, painter, rect):
        state, middle = self.part.state(), QPointF(47.5, 47)
        painter.save()
        if state["active"]:
            gap = 13 - 8 * min(1.0, float(state["frequency"]) / 4000)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for wave in range(4):
                away = (self.beat * 1.6 + wave * gap) % (4 * gap)
                painter.setPen(QPen(QColor(47, 143, 168, round(210 * (1 - away / (4 * gap)))), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                size = 45 + away * .55
                for start in (-38, 142):
                    painter.drawArc(QRectF(middle.x() - size, middle.y() - size, 2 * size, 2 * size), start * 16, 76 * 16)
            painter.translate(1.1 * cos(self.beat * 2.9), 1.1 * sin(self.beat * 2.2))
        super().draw_body(painter, rect)
        painter.restore()


PART_ITEM_CLASSES |= {
    "inductor": InductorItem, "transformer": TransformerItem, "vibration-motor": VibrationMotorItem, "relay-spdt": BareRelayItem, "relay-dpdt": BareRelayItem,
    "stepper": StepperItem, "uln2003": StepperDriverItem, "stepper-set": StepperDriverItem, "buzzer": BuzzerItem, "buzzer-active": BuzzerItem,
    **dict.fromkeys(("tip120", "nmos-small", "pmos-small"), ModuleItem), "usb-cable": LooseItem,
}
