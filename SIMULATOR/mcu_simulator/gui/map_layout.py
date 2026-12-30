"""How neat the map is: which wires cross or run over a part, and a better place for each part."""

from collections import defaultdict
from itertools import combinations
from math import cos, radians, sin

from PySide6.QtCore import QPointF

from gui.canvas_items import BoardItem, BreadboardItem, DialItem, LcdItem, MultimeterItem
from gui.wire_routes import snap
from sim.pinhub import JUNCTION

STEP = 45  # between two places that are tried, three holes
REACH = 720  # how far around the circuit a part may go
STUB = 30  # a wire leaves its pin this far straight on
# What each fault costs, in the length of a wire that would be as bad.
CROSSING, OVER_PART, BACKWARDS, TURNED = 260, 220, 160, 60
VARIANTS = (3, 45), (3, 75), (1.5, 45), (1.5, 75), (6, 60)  # how much more a signal counts than power, and the room between two parts
TRIED = 70  # places whose crossings are counted, the best ones by the length of their wires
UPRIGHT = LcdItem, DialItem, MultimeterItem  # a turned display cannot be read
SCREENS = "oled", "tft-gmt130", "seven-segment-clock", "ir-remote", "keypad-4x3", "keypad-4x4", "button-matrix"


def _cross(first, second) -> bool:
    """Whether two straight lines cross, and not only touch at their ends."""
    (ax, ay), (bx, by) = first
    (cx, cy), (dx, dy) = second
    if max(ax, bx) <= min(cx, dx) or max(cx, dx) <= min(ax, bx) or max(ay, by) <= min(cy, dy) or max(cy, dy) <= min(ay, by):
        return False

    def side(px, py, qx, qy, rx, ry):
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    return (side(ax, ay, bx, by, cx, cy) * side(ax, ay, bx, by, dx, dy) < -1e-6
            and side(cx, cy, dx, dy, ax, ay) * side(cx, cy, dx, dy, bx, by) < -1e-6)


def _through(line, box) -> bool:
    """Whether a straight line runs through a box, and not only along its edge."""
    (ax, ay), (bx, by) = line
    left, top, right, bottom = box
    low, high = 0.0, 1.0
    for start, way, least, most in ((ax, bx - ax, left, right), (ay, by - ay, top, bottom)):
        if abs(way) < 1e-9:
            if not least + 1 < start < most - 1:
                return False
            continue
        first, last = sorted(((least + 1 - start) / way, (most - 1 - start) / way))
        low, high = max(low, first), min(high, last)
    return low < high


def _box(item):
    body = item.wire_body() | item.usb_hit_rect() if isinstance(item, BoardItem) else item.wire_body()
    return item.mapRectToScene(body).getCoords()


def _items(scene):
    return {**scene.boards, **scene.part_items}


class Tangle:
    """The faults of the map as its wires run now."""

    def __init__(self, scene):
        items = _items(scene)
        boxes = {uid: item.mapRectToScene(item.wire_body()).getCoords() for uid, item in items.items()
                 if not isinstance(item, BreadboardItem)}
        lines = {uid: list(zip(route, route[1:])) for uid, route in scene._routes.items()}
        self.crossings = {}  # {(wire, wire): how often}
        for (a, first), (b, second) in combinations(lines.items(), 2):
            if set(scene.wire_signatures[a]) & set(scene.wire_signatures[b]):
                continue  # they start at one pin
            if count := sum(_cross(one, other) for one in first for other in second):
                self.crossings[a, b] = count
        self.over = []  # (wire, part) where a wire runs over a part that it does not go to
        for uid, own in lines.items():
            ends = {end[0] for end in scene.wire_signatures[uid]}
            self.over += [(uid, part) for part, box in boxes.items() if part not in ends and any(_through(line, box) for line in own)]
        self.close = [(a, b) for (a, one), (b, other) in combinations(boxes.items(), 2)
                      if one[0] < other[2] - 1 and other[0] < one[2] - 1 and one[1] < other[3] - 1 and other[1] < one[3] - 1]
        self.length = sum(abs(ax - bx) + abs(ay - by) for own in lines.values() for (ax, ay), (bx, by) in own)

    @property
    def cost(self) -> float:
        return CROSSING * sum(self.crossings.values()) + OVER_PART * len(self.over) + 2000 * len(self.close) + self.length

    def summary(self) -> str:
        return (f"{sum(self.crossings.values())} crossings, {len(self.over)} wires over parts, "
                f"{len(self.close)} parts on top of each other, {self.length:g} of wire")


class Arranger:
    """Finds a place for each loose part beside what its wires lead to. Boards, breadboards and what stands in them stay."""

    def __init__(self, scene, uids=()):
        self.scene, self.items = scene, _items(scene)
        plugged = {pin[0] for joint in scene._joints for pin in joint}  # in a breadboard, or touching another part
        wired = {end[0] for ends in scene.wire_signatures.values() for end in ends}
        self.loose = [uid for uid, item in scene.part_items.items()
                      if uid in wired and uid not in plugged and not isinstance(item, BreadboardItem) and (not uids or uid in uids)]
        if not uids and len(self.loose) == len(wired - {JUNCTION}):  # without a board the busiest part stays
            count = {uid: sum(uid in (a[0], b[0]) for a, b in scene.wire_signatures.values()) for uid in self.loose}
            self.loose.remove(max(self.loose, key=count.get))

    def untie(self) -> None:
        """Lead each wire from pin to pin. The joints of a map that changes would hold the wires where they were."""
        scene = self.scene
        joined = defaultdict(set)
        for uid, ends in scene.wire_signatures.items():
            for end in ends:
                if end[0] == JUNCTION:
                    joined[end].add(uid)
        while joined:
            joint, wires = joined.popitem()
            group = set(wires)
            while more := {other for end in joined if joined[end] & group for other in joined[end]} - group:
                group |= more
            for end in [end for end in joined if joined[end] & group]:
                del joined[end]
            pins = {}
            for uid in sorted(group):
                for end in scene.wire_signatures[uid]:
                    if end[0] != JUNCTION:
                        pins.setdefault(end, scene.wire_items[uid].color_override)
            for uid in group:
                scene._remove_wire(uid)
            root = min(pins, key=lambda end: (end[0] not in scene.boards, not getattr(self.items[end[0]], "part", None)
                                              or not self.items[end[0]].part.GIVES))
            for end, color in pins.items():
                if end != root and (uid := scene.wire(root, end)) is not None:
                    scene.wire_items[uid].color_override = color
        for uid, ends in scene.wire_signatures.items():
            if any(end[0] in self.loose for end in ends):
                scene._manual_routes.pop(uid, None)

    def _start(self, end):
        """A pin's place, and the way in which its wire leaves the part."""
        anchor = self.scene._anchor(end)
        (x, y), (away_x, away_y) = anchor[0], anchor[-1]
        dx, dy = away_x - x, away_y - y
        if not (dx or dy):  # a pin at the edge of its part, or a breadboard's hole
            item = self.items[end[0]]
            if isinstance(item, BreadboardItem):
                return x, y, 0, 0
            left, top, right, bottom = _box(item)
            _, dx, dy = min((abs(x - left), -1, 0), (abs(right - x), 1, 0), (abs(y - top), 0, -1), (abs(bottom - y), 0, 1))
        far = max(abs(dx), abs(dy))
        return x, y, round(dx / far), round(dy / far)

    def run(self):
        """Try some ways to place the parts, and keep the one whose wires cross least. A generator, so that the window stays alive."""
        scene, best = self.scene, None
        self.untie()
        ends = [pair for pair in scene.wire_signatures.values()]
        places = {uid: (self.items[uid].pos(), self.items[uid].rotation()) for uid in self.loose}
        start = {end: self._start(end) for pair in ends for end in pair}
        self.wires = [pair for pair in ends if pair[0][0] != pair[1][0]]
        rails = {end for end in start if self._is_supply(end)}
        for signal, self.room in VARIANTS:
            self.weights = {pair: 1 if rails & set(pair) else signal for pair in self.wires}
            self.pins, self.boxes = dict(start), {uid: _box(item) for uid, item in self.items.items()}
            self.turns = dict.fromkeys(self.loose, 0)
            waiting = set(self.loose)
            while waiting:  # first what hangs on something that stands already, the part with the most wires first
                uid = max(waiting, key=lambda uid: (sum(self._other(pair, uid) not in {None, *waiting} for pair in self.wires),
                                                    sum(self._other(pair, uid) is not None for pair in self.wires), uid))
                self._place(uid, waiting - {uid})
                waiting.discard(uid)
            yield
            for uid in self.loose * 2:
                self._place(uid, set())
            yield
            self._apply()
            cost = Tangle(scene).cost
            if best is None or cost < best[0]:
                best = cost, self.turns, self.boxes
            for uid, (place, turn) in places.items():
                self.items[uid].setRotation(turn)
                self.items[uid].setPos(place)
            yield
        if best is not None:
            _, self.turns, self.boxes = best
            self._apply()

    def _is_supply(self, end) -> bool:
        item = self.items[end[0]]
        kind = item.pad_named(end[1])
        if isinstance(item, BoardItem):
            return kind.name.rstrip("123") in ("GND", "5V", "3V", "VIN")
        return item.part.GIVES or item.part.terminals().get(end[1], {}).get("kind") == "power"

    def _apply(self) -> None:
        """Put the parts where they were planned, and lead the wires there."""
        for uid, turn in self.turns.items():
            item = self.items[uid]
            if turn:
                item.setRotation((item.rotation() + turn) % 360)
            left, top, *_ = self.boxes[uid]
            now = _box(item)
            item.setPos(self.scene.snap(item.pos() + QPointF(left - now[0], top - now[1])))
        self.scene._route_wires(fresh=True)

    @staticmethod
    def _other(pair, uid):
        """The part at the other end of a wire of this part."""
        first, second = pair[0][0], pair[1][0]
        return second if first == uid else first if second == uid else None

    def _line(self, a, b):
        (ax, ay, adx, ady), (bx, by, bdx, bdy) = a, b
        return (ax + STUB * adx, ay + STUB * ady), (bx + STUB * bdx, by + STUB * bdy)

    def _place(self, uid, absent) -> None:
        own = [pair if pair[0][0] == uid else pair[::-1] for pair in self.wires if self._other(pair, uid) not in (None, *absent)]
        if not own:
            return
        others = [(pair, self._line(self.pins[pair[0]], self.pins[pair[1]])) for pair in self.wires
                  if uid not in (pair[0][0], pair[1][0]) and not absent & {pair[0][0], pair[1][0]}]
        around = {other: box for other, box in self.boxes.items() if other != uid and other not in absent}
        left, top, right, bottom = self.boxes[uid]
        middle = (left + right) / 2, (top + bottom) / 2
        targets = [self.pins[far] for _, far in own]
        reach = min(REACH, 300 + max(right - left, bottom - top))
        area = (min(x for x, *_ in targets) - reach, min(y for _, y, *_ in targets) - reach,
                max(x for x, *_ in targets) + reach, max(y for _, y, *_ in targets) + reach)
        item, choices, room = self.items[uid], [], self.room
        weights = [self.weights.get(pair) or self.weights[pair[::-1]] for pair in own]
        upright = isinstance(item, UPRIGHT) or item.part.KIND in SCREENS
        for turn in (0,) if upright else (0, 90, 180, 270):
            c, s = round(cos(radians(turn))), round(sin(radians(turn)))

            def turned(x, y, c=c, s=s):
                return c * (x - middle[0]) - s * (y - middle[1]), s * (x - middle[0]) + c * (y - middle[1])

            pins = [(*turned(*self.pins[near][:2]), c * self.pins[near][2] - s * self.pins[near][3],
                     s * self.pins[near][2] + c * self.pins[near][3]) for near, _ in own]
            half = ((right - left) / 2, (bottom - top) / 2) if turn % 180 == 0 else ((bottom - top) / 2, (right - left) / 2)
            whole = (item.rotation() + turn) % 360
            base = TURNED * (whole != 0) + TURNED * (whole == 180)
            for x in range(snap(area[0]), snap(area[2]), STEP):
                for y in range(snap(area[1]), snap(area[3]), STEP):
                    box = x - half[0], y - half[1], x + half[0], y + half[1]
                    if any(box[0] < other[2] + room and other[0] < box[2] + room and box[1] < other[3] + room and other[1] < box[3] + room
                           for other in around.values()):
                        continue
                    cost = base
                    for (px, py, dx, dy), (qx, qy, ex, ey), weight in zip(pins, targets, weights):
                        way_x, way_y = qx - x - px, qy - y - py
                        cost += weight * (abs(way_x) + abs(way_y)) + BACKWARDS * (way_x * dx + way_y * dy < 0) + BACKWARDS * (way_x * ex + way_y * ey > 0)
                    choices.append((cost, turn, x, y, box, pins))
        choices.sort(key=lambda choice: choice[:4])
        best = None
        for cost, turn, x, y, box, pins in choices[:TRIED]:
            lines = [self._line((x + px, y + py, dx, dy), target) for (px, py, dx, dy), target in zip(pins, targets)]
            for index, (line, (near, far)) in enumerate(zip(lines, own)):
                cost += CROSSING * sum(_cross(line, other) for pair, other in others if far not in pair)
                cost += CROSSING * sum(_cross(line, other) for other, pair in zip(lines[:index], own) if far != pair[1] and near != pair[0])
                cost += OVER_PART * sum(_through(line, other) for name, other in around.items()
                                        if name != far[0] and not isinstance(self.items[name], BreadboardItem))
            cost += OVER_PART * sum(_through(line, box) for _, line in others)
            if best is None or cost < best[0]:
                best = cost, turn, x, y, box, pins
        if best is None:
            return
        _, turn, x, y, box, pins = best
        self.turns[uid] = (self.turns[uid] + turn) % 360
        self.boxes[uid] = box
        for (near, _), (px, py, dx, dy) in zip(own, pins):
            self.pins[near] = x + px, y + py, dx, dy
        c, s = round(cos(radians(turn))), round(sin(radians(turn)))
        known = {near for near, _ in own}
        for end, (px, py, dx, dy) in self.pins.items():  # its other pins, whose far ends have no place yet
            if end[0] == uid and end not in known:
                self.pins[end] = (x + c * (px - middle[0]) - s * (py - middle[1]), y + s * (px - middle[0]) + c * (py - middle[1]),
                                  c * dx - s * dy, s * dx + c * dy)


def advice(scene) -> list[str]:
    """What to change by hand, each fault in one line."""
    found, items = Tangle(scene), _items(scene)

    def wire(uid):
        return f"{uid} ({' to '.join('a joint' if end[0] == JUNCTION else '.'.join(end) for end in scene.wire_signatures[uid])})"

    lines = [f"{wire(a)} crosses {wire(b)}{f' {count} times' if count > 1 else ''}"
             for (a, b), count in sorted(found.crossings.items(), key=lambda entry: -entry[1])]
    lines += [f"{wire(uid)} runs over {part}" for uid, part in found.over]
    lines += [f"{a} and {b} lie on top of each other" for a, b in found.close]
    busy = defaultdict(int)
    for (a, b), count in found.crossings.items():
        for uid in {end[0] for name in (a, b) for end in scene.wire_signatures[name]} & scene.part_items.keys():
            busy[uid] += count
    worst = [uid for uid, _ in sorted(busy.items(), key=lambda entry: -entry[1]) if not isinstance(items[uid], BreadboardItem)][:3]
    if worst:
        lines.append(f"Most crossings belong to {', '.join(worst)}: another side of the board, a turn or a swap with a neighbor helps.")
    return lines
