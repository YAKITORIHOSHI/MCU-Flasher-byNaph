"""Find a place for every symbol of the schematic, so that the drawing always flows from left to right."""

from collections import Counter, defaultdict
from itertools import count
from statistics import median

from PySide6.QtCore import QPointF, QRectF

LANDSCAPE = 1.3  # a drawing is at least this much wider than it is tall
USUAL, SIZE = 1.8, 12  # the shape of the window's drawing area, and how much a small picture counts against long wires
WIDEST = 2.8  # groups go below each other where a single row of them would be wider than this
TITLE = 142  # the room of a symbol's name
HALF, GAP, TRACK = 44, 26, 10  # half a row, the room between two columns, and for each wire that runs up or down there
LEADS, FLAG, SIGN = 26, 52, 18  # what a pin's wire, the name of a supply and a ground sign need beside a symbol
GROUP_GAP = 90
SIDEWAYS = 170  # one column further out is as good as this much higher or lower
BANDS = (0, 300, 380, 460, 560, 680, 820, 1000, 1240, 1500)  # how tall the columns may get


def area(symbol) -> QRectF:
    """A symbol with its name."""
    return symbol.rect.united(symbol.title_rect())


def bounds(symbols) -> QRectF:
    frame = QRectF()
    for symbol in symbols:
        frame = frame.united(area(symbol))
    return frame


class _Group:
    """One board, or one circuit without a board, with everything that belongs to it: supplies to the left, loads to the right."""

    def __init__(self, first, others, layout):
        self.first, self.others, self.layout = first, others, layout

    def place(self, band):
        nets, supply = self.layout.pin_nets, self.layout.supply_nets
        contacts, columns, occupied = defaultdict(list), defaultdict(list), defaultdict(list)
        band = max(band, *(2 * self._half(symbol) for symbol in (self.first, *self.others))) / 2

        def register(symbol, column, center, half):
            symbol.position = QPointF(0, center)
            symbol.rotation = symbol.base_rotation
            symbol.mirror = 1
            columns[column].append(symbol)
            occupied[column].append((center - half, center + half))
            occupied[column].sort()
            for pin in symbol.pins:
                if (net := nets.get(pin.key)) is not None:
                    contacts[net].append((column, symbol, pin))

        def sort(wanted):
            """These stand in the order of the pins that they are wired to. Each took the free place nearest to its own pin."""
            for column in occupied:
                row = sorted(columns[column], key=lambda symbol: symbol.position.y())
                for _ in row:
                    for index, (above, below) in enumerate(zip(row, row[1:])):
                        if wanted.get(id(above), 0) > wanted.get(id(below), 0) and id(above) in wanted and id(below) in wanted:
                            upper, lower = self._half(above), self._half(below)
                            top, bottom = above.position.y() - upper, below.position.y() + lower
                            below.position.setY(top + lower)
                            above.position.setY(bottom - upper)
                            row[index:index + 2] = below, above
                occupied[column] = sorted((symbol.position.y() - half, symbol.position.y() + half)
                                          for symbol in row for half in (self._half(symbol),))

        def ties(symbol):
            """The places beside the pins that this symbol is wired to."""
            found = []
            for pin in symbol.pins:
                net = nets.get(pin.key)
                if net in self.layout.ground_nets or not contacts.get(net):
                    continue
                joined = self.layout.direct.get(pin.key, ())
                column, parent, other = min(contacts[net], key=lambda contact: (contact[2].key not in joined, abs(contact[0])))
                side = 1 if column > 0 or column == 0 and other.direction.x() > 0 else -1
                # Level the two pins, not the two components, so their wire can run straight.
                level = parent.position.y() + other.edge.y() - pin.edge.y() * (pin.direction.x() != 0)
                found.append((net, column + side, level, other.key in joined))
            return found

        register(self.first, 0, 0, self._half(self.first))
        pending = list(self.others)
        while pending:
            tied = [(symbol, ties(symbol)) for symbol in pending]
            # Signals lead first. What only takes power goes to the part that it is wired to, and supplies come before the board.
            ready = [(symbol, signals) for symbol, links in tied if (signals := [link for link in links if link[0] not in supply])]
            ready = ready or [(symbol, wired) for symbol, links in tied if (wired := [link for link in links if link[3]])]
            ready = ready or [entry for entry in tied if entry[1]] or tied[:1]
            wishes = {}
            for symbol, links in sorted(ready, key=lambda entry: median(link[2] for link in entry[1]) if entry[1] else 0):
                if links:
                    column = Counter(link[1] for link in links).most_common(1)[0][0]
                    wanted = median(link[2] for link in links if link[1] == column)
                else:
                    column, wanted = 1, 0
                if self.layout.gives(symbol):
                    column = min(-1, *(link[1] for link in links)) if links else -1
                half = self._half(symbol)
                wishes[id(symbol)] = wanted
                register(symbol, *self._free(occupied, column, wanted, half, band), half)
            sort(wishes)
            placed = {id(symbol) for symbol, _ in ready}
            pending = [symbol for symbol in pending if id(symbol) not in placed]
        self._spread(columns, contacts)
        self._turn(contacts)

    @staticmethod
    def _half(symbol):
        return max(HALF, symbol.body.height() / 2 + 16) + (10 if symbol.kind == "button" else 0)

    @staticmethod
    def _free(occupied, column, wanted, half, band):
        """The closest free place: in this column, or in one further out where this one is full."""
        step, best = 1 if column > 0 else -1, None
        for far in count():
            here = column + step * far
            if best is not None and (far == 60 or SIDEWAYS * far >= best[0]):
                break
            taken = occupied[here]
            gaps = zip([-band, *(bottom for _, bottom in taken)], [*(top for top, _ in taken), band])
            for low, high in gaps:
                if high - low >= 2 * half:
                    center = min(max(wanted, low + half), high - half)
                    if best is None or abs(center - wanted) + SIDEWAYS * far < best[0]:
                        best = abs(center - wanted) + SIDEWAYS * far, here, center
        return best[1:]

    def _reach(self, symbol, side):
        """The room from the middle of a symbol to its side, with its name and the marks on its pins."""
        marks = [FLAG if net not in self.layout.ground_nets else SIGN for pin in symbol.pins
                 if (net := self.layout.pin_nets.get(pin.key)) in self.layout.supply_nets
                 and (symbol is not self.first or pin.direction.x() * side > 0)]
        return max(TITLE / 2, symbol.body.width() / 2 + (LEADS if symbol.pins else 0) + max(marks, default=0))

    def _spread(self, columns, contacts):
        signals = [entries for net, entries in contacts.items() if net not in self.layout.supply_nets]
        for side in (-1, 1):
            x, last = 0.0, max(self._reach(symbol, side) for symbol in columns[0])
            for column in sorted((column for column in columns if column * side > 0), key=abs):
                tracks = sum(any(entry[0] * side >= abs(column) for entry in entries)
                             and any(entry[0] * side < abs(column) for entry in entries) for entries in signals)
                x += side * (max(self._reach(symbol, -side) for symbol in columns[column]) + last + GAP + TRACK * min(tracks, 8))
                last = max(self._reach(symbol, side) for symbol in columns[column])
                for symbol in columns[column]:
                    symbol.position.setX(x)
        # A lone board with a part or two is taller than wide, so those get more room.
        frame = bounds((self.first, *self.others))
        if self.others and frame.width() < LANDSCAPE * frame.height():
            outer = max(1, len({symbol.position.x() for symbol in self.others}))
            more = (LANDSCAPE * frame.height() - frame.width()) / outer
            for side in (-1, 1):
                places = sorted({symbol.position.x() for symbol in self.others if symbol.position.x() * side > 0}, key=abs)
                for symbol in self.others:
                    if (x := symbol.position.x()) in places:
                        symbol.position.setX(x + side * more * (places.index(x) + 1))

    def _turn(self, contacts):
        """Turn each symbol so that its pins look at what they are wired to."""
        areas = {id(symbol): area(symbol) for symbol in (self.first, *self.others)}
        for symbol in self.others:
            if symbol.ic or symbol.kind == "button":
                continue
            neighbors, grounds = [], []
            for pin in symbol.pins:
                if (net := self.layout.pin_nets.get(pin.key)) in self.layout.ground_nets:
                    grounds.append(pin)
                joined = self.layout.direct.get(pin.key, ())
                others = [(parent, other) for _, parent, other in contacts.get(net, ()) if parent is not symbol]
                local = [entry for entry in others if entry[1].key in joined]
                if peers := [parent.terminal(other)[1] for parent, other in local or others]:
                    weight = .15 if net in self.layout.ground_nets else .4 if net in self.layout.supply_nets else 1
                    neighbors.append((pin, peers, weight))
            obstacles = [taken for other, taken in areas.items() if other != id(symbol)]

            def score(way):
                symbol.rotation, symbol.mirror = way
                title = area(symbol)
                cost = 400 * sum(title.intersects(rect) for rect in obstacles) + (25 if symbol.rotation % 180 else 0)
                for pin in grounds:
                    edge, point = symbol.terminal(pin)
                    cost += 60 * (point.y() < edge.y())
                    sign = QRectF(point.x() - SIGN / 2, point.y(), SIGN, 2 * SIGN) if point.x() == edge.x() else QRectF()
                    cost += 60 * any(sign.intersects(rect) for rect in obstacles)
                for pin, peers, weight in neighbors:
                    edge, point = symbol.terminal(pin)
                    inward = edge - point
                    cost += weight * min((point - peer).manhattanLength()
                                         + 32 * (QPointF.dotProduct(inward, peer - point) > 0) for peer in peers)
                return cost

            symbol.rotation, symbol.mirror = min(
                ((0, 1), (0, -1)) if symbol.boxed else tuple((angle, 1) for angle in (0, 180, 90, 270)), key=score)
            areas[id(symbol)] = area(symbol)

    def arrange(self):
        """Take the height of columns with the shortest wires, among those that give a wide drawing."""
        best = None
        for band in BANDS if len(self.others) < 60 else BANDS[2::3]:
            self.place(band)
            frame = bounds((self.first, *self.others))
            ratio = frame.width() / frame.height()
            found = (max(0, LANDSCAPE - ratio) if self.others else 0, self.layout.wiring((self.first, *self.others))
                     + SIZE * max(frame.width() / USUAL, frame.height())), band
            best = min(best or found, found)
            if ratio < LANDSCAPE:
                break  # taller columns only make it taller
        self.place(best[1])


class Layout:
    def __init__(self, boards, devices, pin_nets, supply_nets, ground_nets, direct, givers):
        self.pin_nets, self.supply_nets, self.ground_nets, self.direct = pin_nets, supply_nets, ground_nets, direct
        self.givers = givers
        self.boards, self.devices = boards, devices

    def gives(self, symbol) -> bool:
        return symbol.uid in self.givers

    def wiring(self, symbols) -> float:
        """About how much wire the nets need, with the ones for power counting little."""
        spots, total = defaultdict(list), 0.0
        for symbol in symbols:
            for pin in symbol.pins:
                if (net := self.pin_nets.get(pin.key)) is not None and net not in self.ground_nets:
                    spots[net].append(symbol.terminal(pin)[1])
        for net, points in spots.items():
            xs, ys = [point.x() for point in points], [point.y() for point in points]
            total += (max(xs) - min(xs) + 1.5 * (max(ys) - min(ys))) * (.3 if net in self.supply_nets else 1)
        return total

    def groups(self) -> list[_Group]:
        """Each part goes with the board that it is wired to most closely. What no board reaches is a group of its own."""
        by_net = defaultdict(list)
        for symbol in (*self.boards, *self.devices):
            for pin in symbol.pins:
                if (net := self.pin_nets.get(pin.key)) is not None and net not in self.ground_nets:
                    by_net[net].append(symbol)
        belongs = {id(board): board for board in self.boards}

        def spread(starts):
            for nets in (lambda net: net not in self.supply_nets, lambda net: True):
                queue = list(starts)
                for symbol in queue:  # it grows while it is read
                    for pin in symbol.pins:
                        if (net := self.pin_nets.get(pin.key)) in by_net and nets(net):
                            for other in by_net[net]:
                                if id(other) not in belongs:
                                    belongs[id(other)] = belongs[id(symbol)]
                                    queue.append(other)
                starts = queue

        spread(self.boards)
        firsts = list(self.boards)
        for symbol in sorted(self.devices, key=lambda symbol: -sum(pin.key in self.pin_nets for pin in symbol.pins)):
            if id(symbol) not in belongs:
                belongs[id(symbol)] = symbol
                firsts.append(symbol)
                spread([symbol])
        return [_Group(first, [symbol for symbol in self.devices if belongs[id(symbol)] is first and symbol is not first], self)
                for first in firsts]

    def arrange(self) -> None:
        groups = self.groups()
        frames = []
        for group in groups:
            group.arrange()
            frames.append(bounds((group.first, *group.others)))
        rows = min((self._rows(frames, count) for count in range(1, len(frames) + 1)), key=lambda rows: self._shape(rows, frames),
                   default=[])
        top = 0.0
        for row in rows:
            height, left = max(frames[index].height() for index in row), 0.0
            for index in row:
                frame, group = frames[index], groups[index]
                # Whole steps of the grid keep the pins of two groups able to meet on one line.
                shift = QPointF(round((left - frame.left()) / 7) * 7, round((top + (height - frame.height()) / 2 - frame.top()) / 7) * 7)
                for symbol in (group.first, *group.others):
                    symbol.position += shift
                left += frame.width() + GROUP_GAP
            top += height + GROUP_GAP

    @staticmethod
    def _rows(frames, count) -> list[list[int]]:
        """The groups in reading order, in this many rows of about the same width."""
        share = sum(frame.width() + GROUP_GAP for frame in frames) / count
        rows, filled = [[]], 0.0
        for index, frame in enumerate(frames):
            if rows[-1] and len(rows) < count and filled + frame.width() / 2 > share:
                rows.append([])
                filled = 0.0
            rows[-1].append(index)
            filled += frame.width() + GROUP_GAP
        return rows

    @staticmethod
    def _shape(rows, frames) -> float:
        width = max(sum(frames[index].width() + GROUP_GAP for index in row) for row in rows)
        height = sum(max(frames[index].height() for index in row) + GROUP_GAP for row in rows)
        ratio = width / height
        return 10 * max(0, LANDSCAPE - ratio) + max(0, ratio - WIDEST) + .01 * len(rows)
