"""Lay out native wiring and paint the same vectors on screen and in PNGs."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from math import ceil, hypot, inf

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPen

from .wiring_art import _Art, paint_component, paint_series_resistor


_PITCH = 18
_FIRST_DEVICE_PIN = 45  # Halfway between two board rows, so a part's wire never lies on a board pin's.
_DEVICE_ART = QRectF(0, 0, 72, 44)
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


def _size_device(data, sources):
    """A card is its name over its terminals, with the picture beside them."""
    text = max((len(_terminal_text(data, name, sources)) for name in data["pins"]), default=0)
    width = min(290, max(182, 40 + _DEVICE_ART.width() + 7 * text))
    height = max(88, _FIRST_DEVICE_PIN + (len(data["pins"]) - 1) * _PITCH + 13)
    return width, height


def _place_device(data, x, y, width, height, side):
    # Every terminal faces the board: the signals, then the ground return below them.
    ground = data["groundPin"]
    names = [name for name in data["pins"] if name != ground] + ([ground] if ground in data["pins"] else [])
    edge = 1 if side == "right" else width - 1
    pads = {name: Pad(edge, _FIRST_DEVICE_PIN + row * _PITCH, "left" if side == "right" else "right")
            for row, name in enumerate(names)}
    return Part(data, QRectF(x, y, width, height), pads)


def _terminal_text(data, name, sources):
    """A terminal with the board pin it goes to, so nobody has to follow the wire to read it."""
    source = "GND" if name == data["groundPin"] else sources.get(f"{data['id']}:{name}")
    return name if source in (None, name) else f"{name} · {source}"


def _reach(pad, board, side, ground):
    """How far down a column the wire of a board pin arrives: over the board, beside it or under it."""
    near = pad.x if side == "right" else board.width() - pad.x  # Pins nearest the column take the inner shelves.
    if pad.side == side:
        return pad.y
    if pad.side == "bottom" or (pad.side != "top" and ground):
        return board.height() + board.width() - near
    return near - board.width() if pad.side == "top" else -board.width() - pad.y


def _trunk_order(routes):
    """The nets' trunk columns, nearest the board first. Each net goes where it crosses the fewest
    wires already placed: its entries from the board cross the trunks inside it that span those rows,
    and its branches to the parts cross the trunks outside it that span theirs."""
    def crossings(inner, outer):
        _, ends, low, high = routes[inner]
        entries, _, outer_low, outer_high = routes[outer]
        return sum(low < row < high for row in entries) + sum(outer_low < row < outer_high for row in ends)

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
        art.box(0, 66, 51, 26, "#b7c9ce", 4, "#e1e8e9")
        art.box(0, 96, 40, 19, "#293742", 3)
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


def _paint_device(painter, part, colors, sources):
    data, width, height = part.data, part.rect.width(), part.rect.height()
    art = _Art(painter)
    art.box(0, 0, width, height, colors["body"], 8, colors["edge"])
    _label(painter, QRectF(9, 5, width - 18, 16), data["label"], colors["ink"], size=12, bold=True)
    subtitle = f"{data['groupLabel']} · {data['caption']}"
    _label(painter, QRectF(9, 22, width - 18, 13), subtitle, colors["muted"], size=10)
    mirrored = any(pad.side == "right" for pad in part.pads.values())
    picture = QRectF(_DEVICE_ART)
    picture.moveCenter(QPointF(46 if mirrored else width - 46, (36 + height - 5) / 2))
    paint_component(painter, picture, data["type"], data["style"], data["caption"])
    room = QRectF(picture.right() + 4 if mirrored else 11, 0, width - 15 - picture.width() - 14, 16)
    for name, pad in part.pads.items():
        room.moveTop(pad.y - 8)
        _label(painter, room, _terminal_text(data, name, sources),
               colors["ground"] if name == data["groundPin"] else colors["ink"], bold=True,
               align=Qt.AlignmentFlag.AlignRight if mirrored else Qt.AlignmentFlag.AlignLeft)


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
    def __init__(self, diagram, *, both_sides=False):
        """Parts stand in one column right of the board, or on both sides of it, each near its own pins."""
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
        self.colors = {net: index for index, net in enumerate(connections)}
        labels = self.board.data["pinLabels"]
        self.sources = {target: labels[net.split(":", 1)[1]] for net, targets in connections.items() for target in targets}
        board = self.board.rect
        columns = self._columns(diagram, connections, both_sides)
        side_of = {f"{data['id']}:{name}": side for side, column in columns.items()
                   for data in column for name in data["pins"]}
        placed = {}
        for side, column in columns.items():
            sizes = [_size_device(data, self.sources) for data in column]
            steps = [ceil((height + _CLEARANCE) / _PITCH) * _PITCH for _, height in sizes]
            # Horizontal board exits and bypass shelves are on the pitch. Peripheral
            # terminals are halfway between those rows, including ground returns.
            top = round((board.height() - sum(steps)) / (2 * _PITCH)) * _PITCH
            for data, (width, height), step in zip(column, sizes, steps):
                placed[data["id"]] = _place_device(data, 0, top, width, height, side)
                top += step
        devices = [placed[data["id"]] for data in diagram["parts"][1:]]
        self.parts = (self.board, *devices)
        self.endpoints = {f"{part.data['id']}:{name}": (part, pad)
                          for part in self.parts for name, pad in part.pads.items()}

        shelves = self._shelves(side_of)
        routes = {"right": {}, "left": {}}
        for source, targets in self.nets.items():
            pad = self.board.pads[source.split(":", 1)[1]]
            ends = {side: [target for target in targets if side_of[target] == side] for side in routes}
            for side, column in routes.items():
                entries = [pad.y] if pad.side == side else []
                if source in shelves and (ends[side] or entries):
                    entries.append(shelves[source])
                if entries:
                    rows = [_point(self.endpoints[target][1], self.endpoints[target][0].rect)[1] for target in ends[side]]
                    column[source] = entries, rows, min(entries + rows), max(entries + rows)
        gap = 64 if diagram["series"] else 18
        trunks = {}
        for side, column in routes.items():
            # Every net, ground returns too, runs its trunk in the channel between the board and the parts.
            outward = _PITCH if side == "right" else -_PITCH
            start = (board.right() if side == "right" else board.left()) + outward
            for index, source in enumerate(_trunk_order(column)):
                trunks[side, source] = start + index * outward
            edge = start + len(column) * outward + (gap if side == "right" else -gap)
            for data in columns[side]:
                rect = placed[data["id"]].rect
                rect.moveLeft(edge if side == "right" else edge - rect.width())
        for source, targets in self.nets.items():
            pad = self.board.pads[source.split(":", 1)[1]]
            start, shelf = _point(pad, board), shelves.get(source)
            crossing = [trunks[side, source] for side in routes if (side, source) in trunks]
            if pad.side in routes:
                own = trunks[pad.side, source]
                self._wire(source, None, start, (own, start[1]))
                if shelf is not None:
                    other = next(trunk for trunk in crossing if trunk != own)
                    self._wire(source, None, (own, shelf), (other, shelf))
            else:
                self._wire(source, None, start, (start[0], shelf))
                for trunk in crossing:
                    self._wire(source, None, (start[0], shelf), (trunk, shelf))
                if len(crossing) > 1:
                    self.junctions.append((start[0], shelf, source))
            for side, column in routes.items():
                if source not in column:
                    continue
                entries, rows, low, high = column[source]
                trunk = trunks[side, source]
                self._wire(source, None, (trunk, low), (trunk, high))
                self.junctions.extend((trunk, row, source) for row in dict.fromkeys(entries + rows) if low < row < high)
            for target in targets:
                self.connected.add(target)
                part, terminal = self.endpoints[target]
                pin_x, pin_y = _point(terminal, part.rect)
                trunk, value = trunks[side_of[target], source], diagram["series"].get(target)
                if value is None:
                    self._wire(source, target, (trunk, pin_y), (pin_x, pin_y))
                else:
                    outward = 1 if side_of[target] == "right" else -1
                    center = pin_x - 36 * outward
                    self._wire(source, target, (trunk, pin_y), (center - 18 * outward, pin_y))
                    self._wire(source, target, (center + 18 * outward, pin_y), (pin_x, pin_y))
                    self.resistors.append((center, pin_y, _ohms(value), source, target))
        self.upright, self.bridges, self.across = _trace_paths(self.segments)
        self.pad_nets = {target: net for net, targets in self.nets.items() for target in (net, *targets)}
        ends = [point for wire in self.segments for point in (wire.start, wire.end)]
        left, top, right, bottom = (
            pick([edge, *(point[axis] for point in ends)]) for pick, axis, edge in (
                (min, 0, min(part.rect.left() for part in self.parts)), (min, 1, min(part.rect.top() for part in self.parts)),
                (max, 0, max(part.rect.right() for part in self.parts)), (max, 1, max(part.rect.bottom() for part in self.parts))))
        self.bounds = QRectF(left, top, right - left, bottom - top).adjusted(-12, -12, 12, 12)
        signals, returns = len(diagram["connections"]), sum(map(len, grounds.values()))
        signal_label = "signal" if signals == 1 else "signals"
        ground_label = "ground return" if returns == 1 else "ground returns"
        self.status = f"{signals} {signal_label} · {returns} {ground_label}"
        self.notes = tuple(diagram["warnings"])

    def _columns(self, diagram, connections, both_sides):
        """Each part's column, top to bottom in the order its wires arrive, which keeps them from crossing."""
        board, devices = self.board, diagram["parts"][1:]
        pads = defaultdict(list)
        for source, targets in connections.items():
            for target in targets:
                pads[target.split(":", 1)[0]].append(board.pads[source.split(":", 1)[1]])
        columns = {"right": devices, "left": []}
        if both_sides and board.data["type"] == "uno-board":
            # Its headers run along the top and bottom: the parts on the leftmost pins go left, half of them in all.
            across = sorted(devices, key=lambda data: sum(pad.x for pad in pads[data["id"]]) / len(pads[data["id"]])
                            if pads[data["id"]] else inf)
            columns = {"left": across[:len(across) // 2], "right": across[len(across) // 2:]}
        elif both_sides:
            columns = {"right": [], "left": []}
            for data in devices:
                left = sum(1 if pad.side == "left" else -1 for pad in pads[data["id"]])
                columns["left" if left > 0 else "right"].append(data)

        def arrival(data, side):
            rows = [_reach(pad, board.rect, side, False) for pad in pads[data["id"]]]
            return sum(rows) / len(rows) if rows else inf

        return {side: sorted(column, key=lambda data: arrival(data, side)) for side, column in columns.items()}

    def _shelves(self, side_of):
        """The rows that carry nets over the board (signals) or under it (its lower header, the grounds).
        Wires that leave to different sides share a row."""
        board, wanted = self.board.rect, []
        for source, targets in self.nets.items():
            pad = self.board.pads[source.split(":", 1)[1]]
            sides = {side_of[target] for target in targets}
            if sides <= {pad.side}:
                continue
            x = pad.x + board.left()
            reaches_left = "left" in sides or pad.side == "left"
            reaches_right = "right" in sides or pad.side == "right"
            span = (-inf if reaches_left else x, inf if reaches_right else x)
            under = pad.side == "bottom" or (pad.side != "top" and source in self.grounds)
            inner = pad.y if pad.side in ("left", "right") else min(
                board.right() - x if reaches_right else inf, x - board.left() if reaches_left else inf)
            wanted.append((under, inner, source, span))
        rows, taken = {}, defaultdict(list)
        for under, _, source, (low, high) in sorted(wanted, key=lambda item: item[:2]):
            step = 1
            while any(low < other_high and other_low < high for other_low, other_high in taken[under, step]):
                step += 1
            taken[under, step].append((low, high))
            edge = ceil(board.bottom() / _PITCH) * _PITCH if under else board.top()
            rows[source] = edge + (step if under else -step) * _PITCH
        return rows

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

    def ink(self, net, colors):
        return colors["ground"] if net in self.grounds else colors["wires"][self.colors[net] % len(colors["wires"])]

    def paint(self, painter, colors, visible, active=None, target=None):
        def ink(net):
            return self.ink(net, colors)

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
                _paint_device(painter, part, colors, self.sources)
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
            ink = (self.ink(self.pad_nets[endpoint], colors) if endpoint in self.pad_nets
                   else colors["ground"] if ground else colors["positive"])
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
