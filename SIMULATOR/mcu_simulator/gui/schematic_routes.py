"""Editable wire trees for the schematic: each pin joins its net with one orthogonal route."""

from dataclasses import dataclass, field

from gui.wire_routes import APART, BEND_COST, CROSSING_COST, OVERLAP_COST, SPACING, _simplify, project_on_segment, route_wire, snap

LEAD = 10  # straight run kept beyond a pin before its first bend
NEAR = 1e-6
CHOICES = 8  # nearest joining points compared for each automatic route


@dataclass
class Link:
    """The route from one pin's tip to the point where it joins the rest of its net, or to a mark that names the net."""
    pin: tuple
    points: list
    manual: bool = False
    mark: bool = False


@dataclass
class Tree:
    """A net's root pin and the links that join the other pins to it, in drawing order.

    Each mark starts a piece of the net that no wire joins to the others. The root's own mark comes first."""
    root: tuple
    links: list = field(default_factory=list)
    ground: tuple | None = None

    def copy(self):
        return Tree(self.root, [Link(link.pin, list(link.points), link.manual, link.mark) for link in self.links], self.ground)

    @property
    def manual(self):
        return any(link.manual for link in self.links)

    @property
    def marked(self):
        return any(link.mark for link in self.links)

    def ends_at_root(self, index):
        return not index and not self.links[0].mark

    def segments(self, stop=None):
        return [pair for link in self.links[:stop] for pair in zip(link.points, link.points[1:])]


def near(a, b):
    return abs(a[0] - b[0]) < NEAR and abs(a[1] - b[1]) < NEAR


def on_segment(a, b, point):
    return near(project_on_segment(a, b, point), point)


def on_tree(segments, point):
    return any(on_segment(a, b, point) for a, b in segments)


def blocked(a, b, bodies):
    left, right = sorted((a[0], b[0]))
    top, bottom = sorted((a[1], b[1]))
    left, top, right, bottom = left - NEAR, top - NEAR, right + NEAR, bottom + NEAR
    return any(x1 + .5 < right and left < x2 - .5 and y1 + .5 < bottom and top < y2 - .5
               for x1, y1, x2, y2 in bodies)


def _meeting(a, b, c, d):
    """The first point after `a` where the run a-b touches segment c-d."""
    axis = 0 if a[1] == b[1] else 1
    other = 1 - axis
    level = a[other]
    low, high = sorted((c[other], d[other]))
    if not low - NEAR <= level <= high + NEAR:
        return None
    ahead = 1 if b[axis] >= a[axis] else -1
    if abs(c[other] - d[other]) < NEAR:  # the two runs share a line
        spots = [spot for spot in (c[axis], d[axis]) if (spot - a[axis]) * ahead > NEAR]
        if (c[axis] - a[axis]) * (d[axis] - a[axis]) <= 0:
            return a
        if not spots:
            return None
        coordinate = min(spots, key=lambda spot: abs(spot - a[axis]))
    else:
        coordinate = c[axis]
        if (coordinate - a[axis]) * ahead < -NEAR:
            return None
    return (coordinate, level) if axis == 0 else (level, coordinate)


def trim(points, segments):
    """End a route at its first contact with the net, so runs of one net never lie on top of each other."""
    for index, (a, b) in enumerate(zip(points, points[1:])):
        length = abs(b[0] - a[0]) + abs(b[1] - a[1])
        meetings = [spot for c, d in segments if (spot := _meeting(a, b, c, d)) is not None
                    and abs(spot[0] - a[0]) + abs(spot[1] - a[1]) <= length + NEAR]
        if meetings:
            spot = min(meetings, key=lambda point: abs(point[0] - a[0]) + abs(point[1] - a[1]))
            if index or not near(spot, a):
                return _simplify([*points[:index + 1], spot])
    return points


def attach(points, segments):
    """Reconnect the last run of a route to a net that has moved, or return None if it cannot reach."""
    if on_tree(segments, points[-1]):
        return trim(points, segments)
    a, b = points[-2:]
    meetings = [spot for c, d in segments if (spot := _meeting(a, b, c, d)) is not None]
    if not meetings:
        return None
    spot = min(meetings, key=lambda point: abs(point[0] - b[0]) + abs(point[1] - b[1]))
    return trim(_simplify([*points[:-1], spot]), segments)


def follow(points, anchor):
    """Let the first run of a route follow its pin, keeping the later bends in place."""
    tip, exit = anchor
    a, b = points[:2]
    if near(a, tip):
        return points
    lead = exit[0] - tip[0], exit[1] - tip[1]
    axis = 0 if abs(lead[0]) > abs(lead[1]) else 1
    direction = 1 if lead[axis] > 0 else -1
    ahead = (b[axis] - tip[axis]) * direction
    if len(points) < 3 or abs(a[1 - axis] - b[1 - axis]) > NEAR or ahead < LEAD - NEAR:
        return None
    corner = (b[0], tip[1]) if axis == 0 else (tip[0], b[1])
    return _simplify([tip, corner, *points[2:]])


def cost(points, others):
    """Length, bends and crossings of a finished route."""
    total = BEND_COST * len(points)
    for a, b in zip(points, points[1:]):
        total += abs(a[0] - b[0]) + abs(a[1] - b[1])
        vertical = a[0] == b[0]
        lo, hi = sorted((a[1], b[1]) if vertical else (a[0], b[0]))
        level = a[0] if vertical else a[1]
        for c, d in others:
            if (c[0] == d[0]) != vertical:
                along, start, end = (c[1], *sorted((c[0], d[0]))) if vertical else (c[0], *sorted((c[1], d[1])))
                total += 3 * CROSSING_COST * (lo < along < hi and start < level < end)
            else:
                track, start, end = (c[0], *sorted((c[1], d[1]))) if vertical else (c[1], *sorted((c[0], d[0])))
                if abs(track - level) < SPACING - 1:
                    total += 2 * max(0, min(OVERLAP_COST, min(hi, end) - max(lo, start)))
    return total


def crossings(points, others):
    """How many wires of other nets a route runs across."""
    count = 0
    for a, b in zip(points, points[1:]):
        for c, d in others:
            if (a[0] == b[0]) != (c[0] == d[0]):
                (x, low, high), (y, left, right) = (((a[0], *sorted((a[1], b[1]))), (c[1], *sorted((c[0], d[0])))) if a[0] == b[0]
                                                    else ((c[0], *sorted((c[1], d[1]))), (a[1], *sorted((a[0], b[0])))))
                count += low < y < high and left < x < right
    return count


def length(points):
    return sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in zip(points, points[1:]))


def join(anchor, tree, bodies, others, choices=CHOICES, search=None):
    """The best automatic route from a pin to a point on its net."""
    exit = anchor[-1]
    spots = {}
    for a, b in tree:
        length = abs(b[0] - a[0]) + abs(b[1] - a[1])
        steps = min(12, int(length // SPACING))
        taps = [(a[0] + (b[0] - a[0]) * step / (steps + 1), a[1] + (b[1] - a[1]) * step / (steps + 1))
                for step in range(1, steps + 1)]
        for spot in (project_on_segment(a, b, exit), *taps, a, b):
            spots[spot] = abs(spot[0] - exit[0]) + abs(spot[1] - exit[1])
    # Test obstacles in score order. Spots beyond the first usable choices cannot be tried.
    nearest = []
    for spot in sorted(spots, key=spots.get):
        if not blocked(spot, spot, bodies):
            nearest.append(spot)
            if len(nearest) == choices:
                break
    routes = [trim(route_wire(anchor, (spot,), bodies, others, separate_tracks=True, steps=search), tree)
              for spot in nearest or (tree[0][0],)]
    xs, ys = zip(*(point for route in routes for point in route))
    left, right = min(xs) - SPACING, max(xs) + SPACING
    top, bottom = min(ys) - SPACING, max(ys) + SPACING
    others = [(a, b) for a, b in others if not (
        a[0] < left and b[0] < left or a[0] > right and b[0] > right
        or a[1] < top and b[1] < top or a[1] > bottom and b[1] > bottom)]
    return min(routes, key=lambda route: (_turns_back(route, anchor) + sum(
        blocked(a, b, bodies) for a, b in zip(route[1:], route[2:])), cost(route, others)))


def _turns_back(route, anchor):
    """Whether a route leaves its pin backwards, through its own component."""
    (tx, ty), (ex, ey) = anchor
    x, y = route[1]
    return (x - tx) * (ex - tx) + (y - ty) * (ey - ty) < 0


def overlaps(points, others):
    """Whether a route runs on top of another net's wire, or right on in its line, where the two could not be told apart."""
    for a, b in zip(points, points[1:]):
        axis = 0 if a[0] == b[0] else 1
        lo, hi = sorted((a[1 - axis], b[1 - axis]))
        for c, d in others:
            if c[axis] == d[axis] and abs(c[axis] - a[axis]) < 4:
                start, end = sorted((c[1 - axis], d[1 - axis]))
                if min(hi, end) - max(lo, start) > 1 - APART:
                    return True
    return False


def shift(points, index, delta, tree, anchor, root):
    """Move one straight run sideways. Both ends stay connected and nothing is removed.

    `anchor` is the pin's (tip, exit). `root` is the root pin's anchor when this link ends there."""
    a, b = points[index:index + 2]
    vertical = abs(a[0] - b[0]) < NEAR
    axis = 0 if vertical else 1
    target = a[axis] + delta[axis]
    neighbors = [point[axis] for point in points[max(0, index - 1):index] + points[index + 2:index + 3]]
    line = min((level for level in neighbors if abs(level - target) <= 3), key=lambda level: abs(level - target),
               default=snap(target))

    def clamp(line, pin):
        tip, exit = pin
        lead = exit[axis] - tip[axis]
        limit = tip[axis] + (LEAD if lead > 0 else -LEAD)
        return (max if lead > 0 else min)(line, limit) if lead else line

    if index == 1:
        line = clamp(line, anchor)
    if root is not None and index == len(points) - 3:
        line = clamp(line, root)

    def moved(point):
        return (line, point[1]) if vertical else (point[0], line)

    before, after = points[:index], points[index + 2:]
    start, end = a, b
    if not before:
        start = _step(a, b, anchor)
        before = [a, start]
    if not after:
        if root is not None:
            end = _step(b, a, root)
            after = [end, b]
        elif not on_tree(tree, moved(b)):
            after = [b]
    if near(start, end):
        return points
    return _simplify([*before, moved(start), moved(end), *after])


def _step(tip, other, anchor):
    """Where a dragged run leaves the straight lead of the pin it starts at."""
    length = abs(other[0] - tip[0]) + abs(other[1] - tip[1])
    reach = min(LEAD, length / 3) / length
    return tip[0] + (other[0] - tip[0]) * reach, tip[1] + (other[1] - tip[1]) * reach


def dots(segments):
    """Points where three or more runs of one net meet."""
    ends = {point for pair in segments for point in pair}
    found = []
    for x, y in sorted(ends):
        directions = set()
        for (ax, ay), (bx, by) in segments:
            if abs(ax - bx) < NEAR and abs(ax - x) < NEAR and min(ay, by) - NEAR <= y <= max(ay, by) + NEAR:
                directions.update((0, 1 if edge > y else -1) for edge in (ay, by) if abs(edge - y) > NEAR)
            elif abs(ay - by) < NEAR and abs(ay - y) < NEAR and min(ax, bx) - NEAR <= x <= max(ax, bx) + NEAR:
                directions.update((1 if edge > x else -1, 0) for edge in (ax, bx) if abs(edge - x) > NEAR)
        if len(directions) >= 3:
            found.append((x, y))
    return found


__all__ = ["CHOICES", "LEAD", "Link", "Tree", "attach", "blocked", "cost", "crossings", "dots", "follow", "join", "length", "near",
           "on_segment", "on_tree", "overlaps", "shift", "trim"]
