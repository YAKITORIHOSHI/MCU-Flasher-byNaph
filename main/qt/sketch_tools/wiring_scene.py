"""Lay out native wiring and paint the same vectors on screen and in PNGs."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from math import ceil, hypot

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPen

from .wiring_art import _Art, paint_component, paint_series_resistor


_PITCH = 18
_FIRST_DEVICE_PIN = 99
_CLEARANCE = 16
_BOARD_PAD_INSET = 9
_ESP_LOGICAL_LABEL_WIDTH = 55
_PCB_INK = "#f3f8fa"
_PCB_FILL = "#253d47"
_PCB_EDGE = "#65818b"
_PAD_RING = "#bfae80"


@dataclass(frozen=True)
class Pad:
    x: float
    y: float
    side: str


@dataclass(frozen=True)
class Part:
    data: dict
    rect: QRectF
    pads: dict[str, Pad]


@dataclass(frozen=True)
class Segment:
    start: tuple[float, float]
    end: tuple[float, float]
    net: str
    target: str | None


def _side_pad(width, side, row):
    x = _BOARD_PAD_INSET if side == "left" else width - _BOARD_PAD_INSET
    return Pad(x, (row + 2) * _PITCH, side)


def _board(data):
    pins = data["pins"]
    sides = data["pinSides"]
    if data["type"] == "uno-board":
        width, height = 368, 180
        top_count = sum(sides[name] == "top" for name in pins)
        pads = {}
        for index, name in enumerate(pins):
            top = index < top_count
            row = index if top else index - top_count
            group_gap = 8 if row >= (10 if top else 8) else 0
            pads[name] = Pad(26 + row * _PITCH + group_gap, 10 if top else height - 10, sides[name])
    else:
        rows = defaultdict(int)
        logical_esp = data["type"] == "esp32-board" and data["logical"]
        width = 216 if logical_esp else 190
        pads = {}
        for name in pins:
            side = sides[name]
            pads[name] = _side_pad(width, side, rows[side])
            rows[side] += 1
        count = data.get("headerCount") or 0
        height = max(288 if logical_esp else 180, (max(*rows.values(), count // 2, 1) + 3) * _PITCH)
    return Part(data, QRectF(0, 0, width, height), pads)


def _size_device(data):
    width = min(272, max(182, 100 + 6 * max(map(len, data["pins"]), default=0)))
    rows = max(1, len(data["pins"]))
    height = _FIRST_DEVICE_PIN + (rows - 1) * _PITCH + 12
    return width, height


def _place_device(data, x, y, width, height):
    # Every terminal faces the board: the signals, then the ground return below them.
    ground = data["groundPin"]
    names = [name for name in data["pins"] if name != ground] + ([ground] if ground in data["pins"] else [])
    pads = {name: Pad(1, _FIRST_DEVICE_PIN + row * _PITCH, "left") for row, name in enumerate(names)}
    return Part(data, QRectF(x, y, width, height), pads)


def _trunk_order(routes):
    """The nets' trunk columns, nearest the board first. Each net goes where it crosses the fewest
    wires already placed: its entry from the board crosses the trunks left of it that span that row,
    and its branches to the parts cross the trunks right of it that span theirs."""
    def crossings(left, right):
        _, ends, low, high = routes[left]
        lead, _, right_low, right_high = routes[right]
        return (low < lead[-1][1] < high) + sum(right_low < row < right_high for _, row in ends.values())

    order = []
    for net in routes:
        costs = [sum(crossings(other, net) for other in order[:at]) + sum(crossings(net, other) for other in order[at:])
                 for at in range(len(order) + 1)]
        best = min(costs)
        order.insert(max(at for at, cost in enumerate(costs) if cost == best), net)  # Ties keep the net order.
    return order


def _point(pad, rect):
    return pad.x + rect.left(), pad.y + rect.top()


def _label(painter, rect, text, ink, *, size=11, bold=False, align=Qt.AlignmentFlag.AlignLeft):
    font = QFont(painter.font())
    font.setPixelSize(size)
    font.setBold(bold)
    font.setItalic(False)
    painter.setFont(font)
    text = QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, max(0, rect.width()))
    painter.setPen(QColor(ink))
    painter.drawText(rect, align | Qt.AlignmentFlag.AlignVCenter, text)


def _esp_pcb(painter, part):
    data = part.data
    width, height = part.rect.width(), part.rect.height()
    center = width / 2
    art = _Art(painter)
    art.box(0, 0, width, height, _PCB_FILL, 8, _PCB_EDGE)
    if data["logical"]:
        art.text(0, 1, width, 13, "Logical GPIO", 10, _PCB_INK)
    art.box(center - 26, 15, 52, 73, "#182831", 3, "#536873")
    art.line((center - 18, 35), (center - 18, 23), (center - 10, 23), (center - 10, 32),
             (center - 2, 32), (center - 2, 23), (center + 6, 23), (center + 6, 32),
             (center + 14, 32), (center + 14, 23), (center + 19, 23), color="#b39a68")
    art.box(center - 23, 42, 46, 42, "#becdd1", 3, "#e2e8e9")
    art.text(center - 23, 42, 46, 42, data["moduleLabel"], 9, "#243741")
    for x in (center - 26, center + 26):
        for y in range(45, 83, 7):
            art.line((x - 2, y), (x + 2, y), color=_PAD_RING, width=2)
    art.box(center - 9, height - 78, 18, 13, "#171f27", 2, "#889ba0")
    for x, title in ((center - 23, "RST"), (center + 23, "BOOT")):
        art.box(x - 5, height - 44, 10, 8, "#a5bac0", 2)
        art.circle(x, height - 40, 2.7, "#263944")
        art.text(x - 16, height - 57, 32, 12, title, 8, _PCB_INK)
    dual_usb = data["moduleLabel"] in {"ESP32-S3", "ESP32-C6"}
    for x in (center - 14, center + 14) if dual_usb else (center,):
        art.box(x - 10, height - 15, 20, 14, "#b6c6ca", 3)
        art.box(x - 7, height - 7, 14, 4, "#233943", 1)
    if data.get("rgbLed"):
        lit = bool(data.get("rgbLedLit"))
        if lit:
            # The sketch drives the board's own NeoPixel: it glows, labeled with its GPIO.
            art.circle(center, height - 32.5, 11, "#66ffe9a6", None)
        art.box(center - 8, height - 37, 16, 9, "#fff8e1" if lit else "#e4eae4", 2)
        for offset, ink in ((-4, "#bf4b52"), (0, "#468253"), (4, "#4176b0")):
            art.circle(center + offset, height - 32.5, 2 if lit else 1.5, ink, None)
        art.text(center - 22, height - 28, 44, 9, f"RGB {data.get('rgbLedPin', '')}".strip() if lit else "RGB", 8,
                 _PCB_INK)
    if data["logical"] and data["headerCount"]:
        occupied = set(part.pads.values())
        for side in ("left", "right"):
            for row in range(data["headerCount"] // 2):
                pad = _side_pad(width, side, row)
                if pad not in occupied:
                    art.circle(pad.x, pad.y, 3.2, "#2b424b", "#798b91")


def _paint_board(painter, part, colors):
    data, rect = part.data, part.rect
    width, height = rect.width(), rect.height()
    art = _Art(painter)
    is_esp = data["type"] == "esp32-board"
    is_uno = data["type"] == "uno-board"
    if is_esp:
        _esp_pcb(painter, part)
    elif is_uno:
        art.box(0, 0, width, height, "#215b72", 9, "#75a2ad")
        art.box(0, 61, 51, 52, "#b7c9ce", 5, "#e1e8e9")
        art.box(9, 122, 47, 24, "#293742", 3)
        art.box(190, 65, 120, 35, "#253138", 4, "#7f9ba1")
        for x in range(194, 310, 9):
            for y in (64, 101):
                art.line((x, y - 3), (x, y + 3), color=_PAD_RING, width=2)
        _label(painter, QRectF(62, 67, 118, 30), "Uno R3", _PCB_INK, size=19, bold=True)
    else:
        art.box(0, 0, width, height, colors["body"], 8, colors["edge"])
        _label(painter, QRectF(6, 5, width - 12, 20), "Logical GPIO", colors["ink"], bold=True)
        art.box(15, 46, 37, 38, colors["shade"], 4, colors["edge"])
        for y in range(50, 82, 5):
            art.line((10, y), (15, y), color=colors["accent"])
            art.line((52, y), (57, y), color=colors["accent"])
    for name, pad in part.pads.items():
        label = data["pinLabels"][name]
        if is_uno:
            painter.save()
            painter.translate(pad.x, 19 if pad.side == "top" else height - 19)
            painter.rotate(90 if pad.side == "top" else -90)
            _label(painter, QRectF(0, -8, 44, 16), label, _PCB_INK, size=10, bold=True)
            painter.restore()
        elif is_esp:
            left = pad.side == "left"
            logical = data["logical"]
            label_width = _ESP_LOGICAL_LABEL_WIDTH if logical else 40
            x = 19 if left else width - 19 - label_width
            _label(painter, QRectF(x, pad.y - 8, label_width, 16),
                   label, _PCB_INK, size=12 if logical else 13, bold=True,
                   align=Qt.AlignmentFlag.AlignLeft if left else Qt.AlignmentFlag.AlignRight)
        else:
            left = pad.side == "left"
            label_width = 115
            x = 19 if left else width - label_width - 18
            _label(painter, QRectF(x, pad.y - 8, label_width, 16), label, colors["ink"], size=13, bold=True,
                   align=Qt.AlignmentFlag.AlignLeft if left else Qt.AlignmentFlag.AlignRight)


def _paint_device(painter, part, colors):
    data, width, height = part.data, part.rect.width(), part.rect.height()
    art = _Art(painter)
    art.box(0, 0, width, height, colors["body"], 8, colors["edge"])
    _label(painter, QRectF(9, 5, width - 18, 16), data["label"], colors["ink"], size=12, bold=True)
    subtitle = f"{data['groupLabel']} · {data['caption']}"
    _label(painter, QRectF(9, 22, width - 18, 13), subtitle, colors["muted"], size=10)
    paint_component(painter, QRectF((width - 72) / 2, 39, 72, 44), data["type"], data["style"])
    for name, pad in part.pads.items():
        ground = name == data["groundPin"]
        text = f"{name} · GND" if ground and name != "GND" else name
        _label(painter, QRectF(9, pad.y - 8, width - 18, 16), text, colors["ground"] if ground else colors["ink"],
               bold=True)


def _ohms(value):
    if value >= 1_000_000:
        return f"{value / 1_000_000:.12g} MΩ"
    if value >= 1_000:
        return f"{value / 1_000:.12g} kΩ"
    return f"{value:.12g} Ω"


def _path_line(path, start, end):
    path.moveTo(*start)
    path.lineTo(*end)


def _trace_paths(segments):
    """Cut horizontal traces over vertical traces and draw a bridge at each crossing."""
    vertical = sorted((segment for segment in segments if segment.start[0] == segment.end[0]),
                      key=lambda segment: segment.start[0])
    xs = [wire.start[0] for wire in vertical]
    upright, across = defaultdict(QPainterPath), defaultdict(QPainterPath)
    halos = QPainterPath()
    for wire in vertical:
        _path_line(upright[wire.net], wire.start, wire.end)
    for wire in segments:
        left, right = sorted((wire.start[0], wire.end[0]))
        if left == right:
            continue
        y = wire.start[1]
        crossings = sorted({other.start[0] for other in vertical[bisect_right(xs, left):bisect_left(xs, right)]
                            if other.net != wire.net and min(other.start[1], other.end[1]) < y
                            < max(other.start[1], other.end[1])})
        path = across[wire.net]
        path.moveTo(left, y)
        edges = [left, *crossings, right]
        for previous, x, following in zip(edges, crossings, edges[2:]):
            radius = min(4, (x - previous) * .44, (following - x) * .44)
            path.lineTo(x - radius, y)
            path.quadTo(x, y - 2 * radius, x + radius, y)
            halos.moveTo(x - radius, y)
            halos.quadTo(x, y - 2 * radius, x + radius, y)
        path.lineTo(right, y)
    return upright, halos, across


class WiringScene:
    def __init__(self, diagram):
        self.board = _board(diagram["parts"][0])
        connections = defaultdict(list)
        for source, target in diagram["connections"]:
            connections[source].append(target)
        grounds = {group["source"]: group["sinks"] for group in diagram["grounds"]}
        self.grounds = frozenset(grounds)
        self.segments = []
        self.junctions = []
        self.resistors = []
        self.connected = set(connections) | set(grounds)
        self.nets = {**connections, **grounds}
        board = self.board.rect
        # Every net, ground returns too, runs its trunk in the channel between the board and the parts.
        track_start = board.right() + _PITCH
        device_left = track_start + len(self.nets) * _PITCH + (64 if diagram["series"] else 18)
        definitions = diagram["parts"][1:]
        sizes = [_size_device(data) for data in definitions]
        heights = [ceil((height + _CLEARANCE) / _PITCH) * _PITCH for _, height in sizes]
        # Horizontal board exits and bypass shelves are on the pitch. Peripheral
        # terminals are halfway between those rows, including ground returns.
        top = round((board.height() - sum(heights)) / (2 * _PITCH)) * _PITCH
        devices = []
        for data, (width, height), step in zip(definitions, sizes, heights):
            devices.append(_place_device(data, device_left, top, width, height))
            top += step
        self.parts = (self.board, *devices)
        self.endpoints = {f"{part.data['id']}:{name}": (part, pad)
                          for part in self.parts for name, pad in part.pads.items()}
        right = max(part.rect.right() for part in self.parts)
        bottom = max(part.rect.bottom() for part in self.parts)
        upper_shelf = board.top()
        lower_shelf = ceil(board.bottom() / _PITCH) * _PITCH
        left_exit = board.left()
        routes = {}
        for source, targets in self.nets.items():
            part, pad = self.endpoints[source]
            lead = [_point(pad, part.rect)]
            if pad.side == "left":
                left_exit -= _PITCH
                lead.append((left_exit, lead[0][1]))
            # Signals from the far header or the top pass over the board; grounds there and the bottom, under it.
            if pad.side == "top" or (pad.side == "left" and source not in grounds):
                upper_shelf -= _PITCH
                lead.append((lead[-1][0], upper_shelf))
            elif pad.side in ("bottom", "left"):
                lower_shelf += _PITCH
                lead.append((lead[-1][0], lower_shelf))
            ends = {}
            for target in targets:
                device, terminal = self.endpoints[target]
                ends[target] = _point(terminal, device.rect)
            ys = [lead[-1][1], *(end[1] for end in ends.values())]
            routes[source] = (lead, ends, min(ys), max(ys))
        for column, source in enumerate(_trunk_order(routes)):
            lead, ends, low, high = routes[source]
            trunk, y = track_start + column * _PITCH, lead[-1][1]
            self._wire(source, None, *lead, (trunk, y))
            ys = [y, *(end[1] for end in ends.values())]
            self._wire(source, None, (trunk, low), (trunk, high))
            self.junctions.extend((trunk, row, source) for row in dict.fromkeys(ys) if low < row < high)
            for target, (pin_x, pin_y) in ends.items():
                self.connected.add(target)
                value = diagram["series"].get(target)
                if value is None:
                    self._wire(source, target, (trunk, pin_y), (pin_x, pin_y))
                else:
                    center = pin_x - 36
                    self._wire(source, target, (trunk, pin_y), (center - 18, pin_y))
                    self._wire(source, target, (center + 18, pin_y), (pin_x, pin_y))
                    self.resistors.append((center, pin_y, _ohms(value), source, target))
        self.upright, self.bridges, self.across = _trace_paths(self.segments)
        self.pad_nets = {target: net for net, targets in self.nets.items() for target in (net, *targets)}
        left = min(board.left(), left_exit)
        top = min(upper_shelf, *(part.rect.top() for part in self.parts))
        right = max(right, max((max(wire.start[0], wire.end[0]) for wire in self.segments), default=right))
        bottom = max(bottom, max((max(wire.start[1], wire.end[1]) for wire in self.segments), default=bottom))
        self.bounds = QRectF(left, top, right - left, bottom - top).adjusted(-12, -12, 12, 12)
        signals, returns = len(diagram["connections"]), sum(map(len, grounds.values()))
        signal_label = "signal" if signals == 1 else "signals"
        ground_label = "ground return" if returns == 1 else "ground returns"
        self.status = f"{signals} {signal_label} · {returns} {ground_label}"
        self.notes = tuple(diagram["warnings"])

    def _wire(self, net, target, *points):
        self.segments.extend(Segment(start, end, net, target) for start, end in zip(points, points[1:]) if start != end)

    def _endpoint_name(self, endpoint, *, gpio=False):
        part, _ = self.endpoints[endpoint]
        name = endpoint.split(":", 1)[1]
        data = part.data
        if gpio and name in data.get("pinNumbers", {}):
            return f"GPIO {data['pinNumbers'][name]}"
        label = data.get("pinTitles", {}).get(name) or data.get("pinLabels", {}).get(name, name)
        return label if part is self.board else f"{data['label']} · {label}"

    def describe(self, net, target):
        if net is None:
            return self.status
        name = self._endpoint_name(net, gpio=True)
        if target is not None and target != net:
            return f"{name} → {self._endpoint_name(target)}"
        return name

    def wire_label(self, net):
        if net not in self.nets:
            return ""
        return "GND" if net in self.grounds else self._endpoint_name(net, gpio=True)

    def hit(self, point, tolerance):
        x, y = point.x(), point.y()
        for endpoint, (part, pad) in self.endpoints.items():
            px, py = _point(pad, part.rect)
            if abs(px - x) <= tolerance and abs(py - y) <= tolerance:
                return self.pad_nets.get(endpoint, endpoint), endpoint
        best, distance = (None, None), tolerance
        for wire in self.segments:
            xa, xb = sorted((wire.start[0], wire.end[0]))
            ya, yb = sorted((wire.start[1], wire.end[1]))
            dx, dy = max(xa - x, 0, x - xb), max(ya - y, 0, y - yb)
            if dx < distance and dy < distance:
                nearest = hypot(dx, dy)
                if nearest < distance:
                    best, distance = (wire.net, wire.target), nearest
        for cx, cy, _, net, target in self.resistors:
            if abs(x - cx) <= 18 and abs(y - cy) < distance:
                return net, target
        return best

    def paint(self, painter, colors, visible, active=None, target=None):
        def ink(net):
            return colors["ground"] if net in self.grounds else colors["positive"]

        def opacity(net):
            return 1 if active is None or active == net else .23

        for paths in (self.upright, self.across):
            if paths is self.across:
                painter.setOpacity(1)
                painter.setPen(QPen(QColor(colors["paper"]), 4.8))
                painter.drawPath(self.bridges)
            for net, path in paths.items():
                painter.setOpacity(opacity(net))
                painter.setPen(QPen(QColor(ink(net)), 2.6 if active == net else 1.65))
                painter.drawPath(path)
        for x, y, net in self.junctions:
            painter.setOpacity(opacity(net))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(ink(net)))
            painter.drawEllipse(QPointF(x, y), 2.8, 2.8)
        for x, y, label, net, _ in self.resistors:
            painter.setOpacity(opacity(net))
            paint_series_resistor(painter, x, y)
            _label(painter, QRectF(x - 32, y - 17, 64, 12), label, colors["ink"], size=10, bold=True,
                   align=Qt.AlignmentFlag.AlignHCenter)
        painter.setOpacity(1)
        for part in self.parts:
            if not visible.intersects(part.rect):
                continue
            painter.save()
            painter.translate(part.rect.topLeft())
            if part is self.board:
                _paint_board(painter, part, colors)
            else:
                _paint_device(painter, part, colors)
            self._paint_pads(painter, part, colors, active, target)
            painter.restore()

    def _paint_pads(self, painter, part, colors, active, target):
        data = part.data
        art = _Art(painter)
        width, height = part.rect.width(), part.rect.height()
        pcb = part is self.board and data["type"] != "chip-board"
        focus = {active, target} if target else {active, *self.nets.get(active, ())}
        for name, pad in part.pads.items():
            endpoint = f"{data['id']}:{name}"
            ground = name in data.get("groundPins", ()) or name == data.get("groundPin")
            used = endpoint in self.connected or name in data.get("usedPins", ())
            ink = colors["ground"] if ground else colors["positive"]
            x, y = pad.x, pad.y
            if endpoint in self.connected:
                edge = {"left": (0, y), "right": (width, y), "top": (x, 0), "bottom": (x, height)}[pad.side]
                painter.setPen(QPen(QColor(ink), 1.8))
                painter.drawLine(QLineF(x, y, *edge))
            fill = ink if used else "#21313a" if pcb else colors["paper"]
            ring = _PAD_RING if pcb else ink if used else colors["edge"]
            if endpoint in focus:
                art.circle(x, y, 6, colors["paper"], colors["amber"])
            art.circle(x, y, 3.9 if pcb else 3.4, fill, ring)
