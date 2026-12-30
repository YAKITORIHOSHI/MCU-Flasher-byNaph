"""Circuit traces, with jumps at insulated crossings and dots at junctions."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from functools import lru_cache
from heapq import heappop, heappush
from itertools import chain, islice
from math import ceil, floor, hypot, inf
from typing import NamedTuple

from PySide6.QtGui import QPainterPath

SPACING = 12
APART = 6  # two wires of the schematic on one line look like one when their ends are closer than this
GRID = 5
PITCH = 3 * GRID  # 2.54 mm: the distance between two pins of a header, an IC or a breadboard
CROSSING_COST = 8
OVERLAP_COST = 44
BEND_COST = 6
SEARCH_STEPS, WIRE_STEPS = 60000, 12000  # places that a whole layout and one wire may try, to run over no other wire


def snap(value):
    return round(value / GRID) * GRID


def _segments(points):
    return zip(points, points[1:])


def _simplify(points):
    route = []
    for point in points:
        while len(route) >= 2:
            a, b = route[-2:]
            if not (a[0] == b[0] == point[0] or a[1] == b[1] == point[1]):
                break
            route.pop()
        if not route or point != route[-1]:
            route.append(point)
    return route


def _continuation(stub, point):
    if len(stub) < 2:
        return 0
    (ax, ay), (bx, by) = stub[-2:]
    return (bx - ax) * (point[0] - bx) + (by - ay) * (point[1] - by)


def route_via(first, second, waypoints):
    """Keep the user's waypoints and join them with horizontal and vertical runs."""
    route = list(first)
    for x, y in waypoints:
        elbows = ((x, route[-1][1]), (route[-1][0], y))
        route.extend((max(elbows, key=lambda point: _continuation(route, point)), (x, y)))
    x, y = route[-1]
    bx, by = second[-1]

    def score(point):
        directions = (_continuation(route, point), _continuation(second, point))
        return sum(direction < 0 for direction in directions), -sum(direction > 0 for direction in directions)

    elbows = ((bx, y), (x, by))
    if abs(x - bx) < abs(y - by):
        elbows = elbows[::-1]
    elbow = min(elbows, key=score)
    return _simplify([*route, elbow, *reversed(second)])


def route_through(start, finish, waypoints):
    return _simplify([start, *waypoints, finish])


@lru_cache(maxsize=2)
def _bodies_on_lanes(bodies):
    """What stands on each vertical and each horizontal line. Every wire of a drawing looks at the same bodies."""
    xs = {lane for left, _, right, _ in bodies for lane in (floor(left / GRID) * GRID, ceil(right / GRID) * GRID)}
    ys = {lane for _, top, _, bottom in bodies for lane in (floor(top / GRID) * GRID, ceil(bottom / GRID) * GRID)}
    return ({}, {}), xs, ys


def route_wire(first, second, bodies, earlier, *, own=(), pins=(), steps=None, separate_tracks=False):
    """Choose a clear route between the two pad exits while keeping parallel traces apart.

    `own` are the runs of wires that share a pin with this one, which it may touch. `pins` are the contacts of parts,
    which it may not run over. `steps` runs out when the layout has searched enough."""
    ax, ay = first[-1]
    bx, by = second[-1]
    xs = {ax, bx, (ax + bx) / 2, ax - SPACING, ax + SPACING, bx - SPACING, bx + SPACING}
    ys = {ay, by, (ay + by) / 2, ay - SPACING, ay + SPACING, by - SPACING, by + SPACING}
    vertical, horizontal = [], []
    for index, (a, b) in enumerate(chain(earlier, own)):
        foreign = index < len(earlier)
        if a[0] == b[0]:
            vertical.append((a[0], *sorted((a[1], b[1])), foreign))
            xs.update((a[0] - SPACING, a[0] + SPACING))
        elif a[1] == b[1]:
            horizontal.append((a[1], *sorted((a[0], b[0])), foreign))
            ys.update((a[1] - SPACING, a[1] + SPACING))
    ends = {(ax, ay), (bx, by)}
    for x, y in pins:
        if (x, y) not in ends:
            vertical.append((x, y, y, True))
            horizontal.append((y, x, x, True))
    vertical.sort()
    horizontal.sort()
    block_cache, cost_cache = {}, {}
    on_lane, body_x, body_y = _bodies_on_lanes(tuple(bodies))
    crossing_lanes = {}, {}
    # A schematic has room to space its tracks out and to go around instead of across.
    near, crossing_cost = (SPACING - 1, 3 * CROSSING_COST) if separate_tracks else (4, CROSSING_COST)
    apart = APART if separate_tracks else 0

    def segment_block(a, b):
        key = (a, b)
        value = block_cache.get(key)
        if value is None:
            axis = 0 if a[0] == b[0] else 1
            lo, hi = (a[1 - axis], b[1 - axis]) if a[1 - axis] < b[1 - axis] else (b[1 - axis], a[1 - axis])
            if (spans := on_lane[axis].get(a[axis])) is None:
                starts, stops = [], []
                for body in bodies:
                    if body[axis] < a[axis] < body[axis + 2]:
                        starts.append(body[1 - axis])
                        stops.append(body[3 - axis])
                spans = on_lane[axis][a[axis]] = sorted(starts), sorted(stops)
            value = bisect_left(spans[0], hi) - bisect_right(spans[1], lo)
            block_cache[key] = value
        return value

    def segment_cost(a, b):
        # Overlapping another trace hides which pin it belongs to, so it costs far more than a
        # detour of the same length, but a long detour still loses to one short shared run.
        key = (a, b) if a <= b else (b, a)
        value = cost_cache.get(key)
        if value is None:
            crowding = crossings = overlap = 0
            if a[0] == b[0]:
                coordinate = a[0]
                lo, hi = (a[1], b[1]) if a[1] < b[1] else (b[1], a[1])
                rails, across = vertical, horizontal
            else:
                coordinate = a[1]
                lo, hi = (a[0], b[0]) if a[0] < b[0] else (b[0], a[0])
                rails, across = horizontal, vertical
            for track, start, end, foreign in _between(rails, coordinate - near, coordinate + near):
                if not apart and (start == end or start >= hi or end <= lo):
                    continue
                shared = min(end, hi) - max(start, lo) + (apart if foreign and abs(track - coordinate) < 4 else 0)
                if shared > 0:
                    crowding += min(shared, OVERLAP_COST) if foreign else shared
                    if foreign and (abs(track - coordinate) < 4 or not separate_tracks):
                        overlap += shared
            # The exit lanes are shared by many candidates. Look only at traces that reach them.
            exits = (ax, bx) if across is horizontal else (ay, by)
            if coordinate in exits:
                index = crossing_lanes[across is vertical]
                if coordinate not in index:
                    index[coordinate] = [run for run in across if run[1] <= coordinate <= run[2]]
                across = index[coordinate]
            for track, start, end, foreign in _between(across, lo, hi) if separate_tracks else _within(across, lo, hi):
                if start < coordinate < end and lo < track < hi:
                    crossings += 1
                elif foreign and not separate_tracks and start <= coordinate <= end and (
                        (coordinate, track) if a[0] == b[0] else (track, coordinate)) not in ends:
                    overlap += SPACING  # it would look joined to that wire's end or bend
            value = crossing_cost * crossings + crowding, overlap
            cost_cache[key] = value
        return value

    def weighed(a, b):
        cost, overlap = segment_cost(a, b)
        return cost + 20 * overlap, 0  # one sum leads the search to the end much sooner than two ranks

    def outline(points, blocked):
        """A route's score without the other wires, which can only add to it."""
        full = _simplify([*first, *points, *reversed(second)])
        length = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in _segments(full))
        reversals = (len(points) > 1 and
                     (int(_continuation(first, points[1]) < 0) + int(_continuation(second, points[-2]) < 0)))
        if separate_tracks:
            blocked += reversals  # a schematic wire never runs back through its own symbol
        return blocked, length + BEND_COST * (len(full) + 2 * reversals), full

    def score(points, blocked, cost, full, incumbent=None):
        overlap = 0
        for a, b in _segments(full if separate_tracks else points):
            extra, shared = segment_cost(a, b)
            cost += extra
            overlap += shared
            if incumbent is not None and (blocked, overlap, cost) > incumbent:
                break
        return blocked, overlap, cost

    lanes_x = sorted({ax, bx, *map(snap, xs)} | body_x)
    lanes_y = sorted({ay, by, *map(snap, ys)} | body_y)
    # Each candidate starts with its length between the exits, which its cost can undercut only by the two exits.
    candidates = [(abs(x - ax) + abs(x - bx) + abs(by - ay), index, ((ax, ay), (x, ay), (x, by), (bx, by)))
                  for index, x in enumerate(lanes_x)]
    candidates.extend((abs(y - ay) + abs(y - by) + abs(bx - ax), index, ((ax, ay), (ax, y), (bx, y), (bx, by)))
                      for index, y in enumerate(lanes_y, len(lanes_x)))
    exits = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for stub in (first, second) for a, b in _segments(stub))
    best = None
    for length, index, points in sorted(candidates):
        if best and best[:2] == (0, 0) and length - exits > best[2]:
            break  # A clear route is shorter than all that follow.
        a, b, c, d = points
        if a == b or b == c or c == d:
            points = _simplify(points)
        blocked = sum(segment_block(a, b) for a, b in _segments(points))
        if best is not None and blocked > best[0]:
            continue
        blocked, cost, full = outline(points, blocked)
        if best is None or (blocked, 0, cost, index) < best[:4]:
            best = min(best or (inf,), (*score(points, blocked, cost, full, best[:3] if best else None), index, points))
    blocked, overlap, _, _, interior = best
    if blocked or overlap:
        detour = _clear_detour((ax, ay), (bx, by), bodies, segment_block, lanes=(lanes_x, lanes_y),
                               trace_cost=segment_cost if separate_tracks else weighed, steps=steps and islice(steps, WIRE_STEPS))
        if detour is None and blocked:
            detour = _clear_detour((ax, ay), (bx, by), bodies, segment_block)
        if detour:
            count = sum(segment_block(a, b) for a, b in _segments(detour))
            if score(detour, *outline(detour, count)) < best[:3]:
                interior = detour
    return _simplify([*first, *interior, *reversed(second)])


class Settled(NamedTuple):
    """What the routes of a map were worked out from, to tell what an edit changed."""
    ends: dict  # of each wire
    obstacles: set
    pins: set
    routes: dict


class Nearby:
    """What came and went on the map since its wires were laid. A wire that none of it reaches keeps its way."""

    def __init__(self, settled, fixed, signatures, obstacles, pins):
        """``fixed`` are the routes that somebody gives, such as those led by hand, and ``signatures`` the ends of all wires."""
        self._settled, self._came, self._went, self._runs = settled, [], [], []
        if settled is None:
            return
        for before, now in ((settled.obstacles, set(obstacles)), (settled.pins, set(pins))):
            self._came += (box if len(box) == 4 else box * 2 for box in now - before)
            self._went += (box if len(box) == 4 else box * 2 for box in before - now)
        for uid, route in fixed.items():
            self.replaced(settled.routes.get(uid), route, signatures[uid])

    def old_route(self, uid, ends, start, finish):
        """The way of a wire up to now, if both of its pins are where they were."""
        if self._settled is None or (route := self._settled.routes.get(uid)) is None:
            return None
        return route if self._settled.ends.get(uid) == ends and route[0] == start and route[-1] == finish else None

    def replaced(self, before, now, ends) -> None:
        if self._settled is not None and before != now:
            self._runs += ((box, ends) for box in _run_boxes(now))

    def reaches(self, route, ends) -> bool:
        """Whether something came onto a route, or a body went that may have made it longer than it needs to be.

        Another wire only counts where it lies on this one. It may cross it, and wires of one pin may share their way. Nor does
        a wire that went count, or one moved part would lay half of a large circuit anew.
        """
        x, y, right, bottom = _box(route)
        around = x - GRID, y - GRID, right + GRID, bottom + GRID
        came = [box for box in self._came if _touch(box, around)]
        runs = [box for box, others in self._runs if _touch(box, around) and ends[0] not in others and ends[1] not in others]
        if came or runs:
            for own in _run_boxes(route):
                run = own[0] - GRID, own[1] - GRID, own[2] + GRID, own[3] + GRID
                if any(_touch(box, run) for box in came) or any(_touch(box, run) and not _cross(box, own) for box in runs):
                    return True
        way = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in _segments(route))
        if len(route) <= 4 and way <= abs(route[0][0] - route[-1][0]) + abs(route[0][1] - route[-1][1]):
            return False  # it goes straight there
        room = 2 * SPACING
        around = x - room, y - room, right + room, bottom + room
        return any(_touch(box, around) for box in self._went)


def _cross(first, second) -> bool:
    """Whether one of two straight runs is upright and the other level, and each goes on beyond the other."""
    return any(a[0] == a[2] and b[1] == b[3] and b[0] < a[0] < b[2] and a[1] < b[1] < a[3] for a, b in ((first, second), (second, first)))


def _run_boxes(route):
    return [(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])) for a, b in _segments(route)]


def _between(tracks, low, high):
    """The sorted tracks strictly between two coordinates."""
    return tracks[bisect_right(tracks, (low, inf)):bisect_left(tracks, (high,))]


def _within(tracks, low, high):
    """The sorted tracks between two coordinates, and on them."""
    return tracks[bisect_left(tracks, (low,)):bisect_right(tracks, (high, inf))]


def _clear_detour(start, finish, bodies, blocked, *, lanes=((), ()), trace_cost=None, steps=None):
    """Search body edges when every direct or two-bend route is blocked."""
    xs = sorted({start[0], finish[0], *lanes[0], *(lane for left, _, right, _ in bodies
                                      for lane in (floor(left / GRID) * GRID, ceil(right / GRID) * GRID))})
    ys = sorted({start[1], finish[1], *lanes[1], *(lane for _, top, _, bottom in bodies
                                      for lane in (floor(top / GRID) * GRID, ceil(bottom / GRID) * GRID))})
    first = (xs.index(start[0]), ys.index(start[1]), 0)
    last = (xs.index(finish[0]), ys.index(finish[1]))
    queue, costs, previous = [(0, 0, 0, first)], {first: (0, 0)}, {}  # the way furthest along goes first
    while queue:
        overlap, _, cost, state = heappop(queue)
        cost = -cost
        if costs[state] != (overlap, cost):
            continue
        # shortcut: a crowded map gives up here and keeps the overlap, search from both ends if it shows
        if steps is not None and next(steps, None) is None:
            return None
        i, j, heading = state
        if (i, j) == last:
            route = []
            while state is not None:
                i, j, _ = state
                route.append((xs[i], ys[j]))
                state = previous.get(state)
            return route[::-1]
        a = (xs[i], ys[j])
        for x, y, axis in ((i - 1, j, 1), (i + 1, j, 1), (i, j - 1, 2), (i, j + 1, 2)):
            if not (0 <= x < len(xs) and 0 <= y < len(ys)):
                continue
            b = (xs[x], ys[y])
            if blocked(a, b):
                continue
            distance = abs(a[0] - b[0]) + abs(a[1] - b[1])
            extra, shared = trace_cost(a, b) if trace_cost else (0, 0)
            total = (overlap + shared, cost + extra + distance + (BEND_COST if heading and axis != heading else 0))
            neighbor = (x, y, axis)
            if neighbor not in costs or total < costs[neighbor]:
                costs[neighbor] = total
                previous[neighbor] = state
                estimate = abs(b[0] - finish[0]) + abs(b[1] - finish[1])
                heappush(queue, (total[0], total[1] + estimate, -total[1], neighbor))


def project_on_segment(a, b, point):
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    length_squared = dx * dx + dy * dy
    if not length_squared:
        return a
    fraction = ((point[0] - ax) * dx + (point[1] - ay) * dy) / length_squared
    if fraction <= 0:
        return a
    if fraction >= 1:
        return b
    return ax + dx * fraction, ay + dy * fraction


def segment_at(route, point):
    x, y = point
    for index, (a, b) in enumerate(_segments(route)):
        px, py = project_on_segment(a, b, point)
        if abs(x - px) < 1e-6 and abs(y - py) < 1e-6:
            return index
    return None


def split_route(route, point):
    index = segment_at(route, point)
    if index is not None:
        return _simplify([*route[:index + 1], point]), _simplify([point, *route[index + 1:]])
    return None


def join_routes(first, second):
    return _simplify([*first, *second[1:]])


def snap_along(a, b, point):
    """Snap along a straight segment without leaving it."""
    axis = int(abs(b[1] - a[1]) > abs(b[0] - a[0]))
    low, high = sorted((a[axis], b[axis]))
    first, last = ceil(low / GRID) * GRID, floor(high / GRID) * GRID
    if first > last or low == high:
        return point
    coordinate = min(max(snap(point[axis]), first), last)
    fraction = (coordinate - a[axis]) / (b[axis] - a[axis])
    other = a[1 - axis] + (b[1 - axis] - a[1 - axis]) * fraction
    return (other, coordinate) if axis else (coordinate, other)


def slide_along(route, point):
    """The place on a route next to ``point``: on the grid and clear of both ends. None when the route is too short."""
    room, spots = 2 * GRID, []
    for a, b in _segments(route):
        length = hypot(b[0] - a[0], b[1] - a[1])
        if not length:
            continue
        spots.append(snap_along(a, b, project_on_segment(a, b, point)))
        if length >= room:  # the last places before an end
            spots += [snap_along(a, b, tuple(x + (y - x) * room / length for x, y in zip(*ends))) for ends in ((a, b), (b, a))]
    return min((spot for spot in spots if all(hypot(spot[0] - x, spot[1] - y) >= room - 1e-6 for x, y in (route[0], route[-1]))),
               key=lambda spot: hypot(spot[0] - point[0], spot[1] - point[1]), default=None)


def follow_joint(arm, point):
    """Lead a wire from where its joint went, and keep the rest of its way. ``arm`` starts at the joint's old place."""
    (x, y), (next_x, next_y), *rest = arm
    if rest and x == next_x:
        return _simplify([point, (point[0], next_y), *rest])
    if rest and y == next_y:
        return _simplify([point, (next_x, point[1]), *rest])
    if not rest and x == next_x != point[0]:
        half = snap((point[1] + next_y) / 2)
        return _simplify([point, (point[0], half), (x, half), (x, next_y)])
    if not rest and y == next_y != point[1]:
        half = snap((point[0] + next_x) / 2)
        return _simplify([point, (half, point[1]), (half, y), (next_x, y)])
    return _simplify([point, *arm[1:]])


def move_segment(route, index, dx, dy):
    """Shift one run perpendicular to itself, keeping the terminals attached."""
    a, b = route[index:index + 2]
    vertical = a[0] == b[0]
    axis = 0 if vertical else 1
    delta = dx if vertical else dy
    if not delta:
        return route
    target = a[axis] + delta
    grid_line = snap(target)
    neighbors = route[max(0, index - 1):index] + route[index + 2:index + 3]
    matching = (point[axis] for point in neighbors if snap(point[axis]) == grid_line)
    fallback = a[axis] if snap(a[axis]) == grid_line else grid_line
    offset = min(matching, key=lambda coordinate: abs(coordinate - target), default=fallback) - a[axis]
    if not offset:
        return route

    length = abs(b[1] - a[1]) if vertical else abs(b[0] - a[0])
    fraction = min(1 / 3, SPACING / length)
    before = route[:index]
    after = route[index + 2:]
    start, end = a, b
    if not before:
        start = snap_along(a, b, tuple(x + (y - x) * fraction for x, y in zip(a, b)))
        before = [a, start]
    if not after:
        end = snap_along(a, b, tuple(y + (x - y) * fraction for x, y in zip(a, b)))
        after = [end, b]

    def move(point):
        x, y = point
        return (x + offset, y) if vertical else (x, y + offset)

    moved_start, moved_end = move(start), move(end)
    if before:
        before = [*before, (moved_start[0], before[-1][1])]
    if after:
        after = [(moved_end[0], after[0][1]), *after]
    return _simplify([*before, moved_start, moved_end, *after])


def _meetings(routes, wires):
    """Where wires from one pin part from each other, each place with the wire that draws the dot."""
    dots = []
    for x, y in sorted({point for wire in wires for point in routes[wire]}):
        directions = set()
        owners = set()
        for wire in wires:
            for (ax, ay), (bx, by) in _segments(routes[wire]):
                if ax == bx == x and min(ay, by) <= y <= max(ay, by):
                    directions.update((0, (edge > y) - (edge < y)) for edge in (ay, by) if edge != y)
                    owners.add(wire)
                elif ay == by == y and min(ax, bx) <= x <= max(ax, bx):
                    directions.update(((edge > x) - (edge < x), 0) for edge in (ax, bx) if edge != x)
                    owners.add(wire)
        if len(directions) >= 3 and len(owners) >= 2:
            dots.append(((x, y), max(owners)))
    return dots


CORNER = 5  # the radius of a bend


def _draw_corner(path, a, b, c, radius):
    ax, ay = a
    bx, by = b
    cx, cy = c
    if abs((bx - ax) * (cy - by) - (by - ay) * (cx - bx)) < 1e-6:
        return False
    incoming = hypot(ax - bx, ay - by)
    outgoing = hypot(cx - bx, cy - by)
    if radius <= 0:
        return False
    path.lineTo(bx + (ax - bx) * radius / incoming, by + (ay - by) * radius / incoming)
    path.quadTo(bx, by, bx + (cx - bx) * radius / outgoing, by + (cy - by) * radius / outgoing)
    return True


def _draw_short_jog(path, a, b, c, d):
    """Blend the tiny offset between nearly aligned terminals into one bend."""
    if any(x1 != x2 and y1 != y2 for (x1, y1), (x2, y2) in _segments((a, b, c, d))):
        return False
    axis = int(b[1] == c[1])
    shift = abs(b[1 - axis] - c[1 - axis])
    incoming, outgoing = b[axis] - a[axis], d[axis] - c[axis]
    if not 0 < shift <= 3 or incoming * outgoing <= 0:
        return False
    distance = min(10, abs(incoming) / 2, abs(outgoing) / 2)
    offset = distance if incoming > 0 else -distance
    start, finish = list(b), list(c)
    start[axis] -= offset
    finish[axis] += offset
    path.lineTo(*start)
    path.cubicTo(*b, *c, *finish)
    return True


def _crosses_at_bend(route, vertex, dx, dy):
    if not 0 < vertex < len(route) - 1:
        return False
    x, y = route[vertex]
    before, after = (dx * (py - y) - dy * (px - x) for px, py in (route[vertex - 1], route[vertex + 1]))
    return min(before, after) < -1e-6 and max(before, after) > 1e-6


def _runs(route):
    """The straight runs of a wire: which one, where it starts, its way and its length."""
    return [(index, ax, ay, bx - ax, by - ay, hypot(bx - ax, by - ay)) for index, ((ax, ay), (bx, by)) in enumerate(_segments(route))
            if (ax, ay) != (bx, by)]


def _crossings(routes, moved):
    """Where a run of one of the `moved` wires and one of another wire cross: ((wire, run) that hops, how far along, the place)."""
    runs = {}
    bounds = []
    for wire, points in routes.items():
        for index, ax, ay, dx, dy, length in _runs(points):
            key = wire, index
            runs[key] = ax, ay, dx, dy, length
            bounds.append((*sorted((ax, ax + dx)), *sorted((ay, ay + dy)), key))

    # Sweep the axis with the smaller projected spans, then test only overlapping boxes.
    width = sum(right - left for left, right, _, _, _ in bounds)
    height = sum(bottom - top for _, _, top, bottom, _ in bounds)
    if height < width:
        bounds = [(top, bottom, left, right, key) for left, right, top, bottom, key in bounds]
    bounds.sort()
    starts = [entry[0] for entry in bounds]
    for index, (_, end, side_start, side_end, key) in enumerate(bounds):
        ax, ay, dx, dy, length = runs[key]
        wire = key[0]
        for other_index in range(index + 1, bisect_right(starts, end, index + 1)):
            _, _, other_start, other_end, other = bounds[other_index]
            if (other_start > side_end or other_end < side_start or wire == other[0]
                    or wire not in moved and other[0] not in moved):
                continue
            bx, by, ex, ey, other_length = runs[other]
            determinant = dx * ey - dy * ex
            if abs(determinant) <= 1e-9 * length * other_length:
                continue
            qx, qy = bx - ax, by - ay
            t = (qx * ey - qy * ex) / determinant
            u = (qx * dy - qy * dx) / determinant
            if not (0 <= t <= 1 and 0 <= u <= 1):
                continue
            first_room = min(t, 1 - t) * length > 1e-6
            other_room = min(u, 1 - u) * other_length > 1e-6
            # A bend can touch or follow the through run without crossing it.
            if not first_room:
                if not other_room or not _crosses_at_bend(routes[wire], key[1] + (t > .5), ex, ey):
                    continue
            elif not other_room and not _crosses_at_bend(routes[other[0]], other[1] + (u > .5), dx, dy):
                continue
            place = round(ax + t * dx, 3), round(ay + t * dy, 3)
            # Prefer crossing over on the flatter run. At a bend only the through run has room.
            if (first_room, abs(dx) / length, key) >= (other_room, abs(ex) / other_length, other):
                yield key, round(t * length, 8), place, other[0]
            else:
                yield other, round(u * other_length, 8), place, wire


def _humps(route, hops, joints):
    """The hops on each run of a wire, as (how far along, radius). Wires that meet at a joint do not cross there, all others do,
    on one net too."""
    crossed = defaultdict(set)
    for index, along, place in hops:
        if place not in joints:
            crossed[index].add(along)
    humps = {}
    for index, crossed_at in crossed.items():
        centers = sorted(crossed_at)
        (ax, ay), (bx, by) = route[index:index + 2]
        edges = [0, *centers, hypot(bx - ax, by - ay)]
        humps[index] = [(center, min(6, (center - previous) * .44, (following - center) * .44))
                        for previous, center, following in zip(edges, centers, edges[2:])]
    return humps


def _draw_crossings(path, bridges, a, b, jumps):
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    length = hypot(dx, dy)
    ux, uy = dx / length, dy / length
    orientation = -1 if (dx, dy) < (0, 0) else 1

    def point(distance):
        return ax + ux * distance, ay + uy * distance

    for center, radius in jumps:
        start = point(center - radius)
        x, y = point(center)
        control = x + 2 * radius * uy * orientation, y - 2 * radius * ux * orientation
        end = point(center + radius)
        path.lineTo(*start)
        path.quadTo(*control, *end)
        bridges.moveTo(*start)
        bridges.quadTo(*control, *end)


class WirePaths:
    """The drawings of all wires. After a change it works out only those that the change reaches, so that a wire follows the
    pointer in a large circuit as it does in a small one."""

    def __init__(self):
        self.routes, self.paths, self.bridges, self.junctions = {}, {}, {}, {}
        self._joints, self._drawn, self._hops, self._partners, self._dots = frozenset(), frozenset(), {}, {}, {}

    def update(self, routes, signatures, positions) -> set:
        """Take the new routes. Returns the wires whose drawing is another one now."""
        routes = {wire: tuple(points) for wire, points in routes.items()}
        before, self.routes = self.routes, routes
        moved = {wire for wire, points in routes.items() if before.get(wire) != points}
        gone = before.keys() - routes.keys()
        junctions = self._find_junctions(signatures, positions, moved)
        drawn = frozenset(point for points in junctions.values() for point in points)
        joints = frozenset((round(x, 3), round(y, 3)) for x, y in drawn)
        redraw = moved | {wire for wire in routes if junctions.get(wire) != self.junctions.get(wire)}

        touched = moved | gone
        for wire in touched:
            for other in self._partners.pop(wire, ()):
                if other not in touched:
                    self._hops[other] = [hop for hop in self._hops[other] if hop[3] != wire]
                    self._partners[other].discard(wire)
                    redraw.add(other)
            self._hops.pop(wire, None)
        for (wire, index), along, place, other in _crossings(self._near(moved), moved) if moved else ():
            self._hops.setdefault(wire, []).append((index, along, place, other))
            for one, two in ((wire, other), (other, wire)):
                self._partners.setdefault(one, set()).add(two)
                self._hops.setdefault(one, [])
            redraw.update((wire, other))
        if drawn != self._drawn:
            places, crossed = drawn ^ self._drawn, joints ^ self._joints
            redraw.update(wire for wire, points in routes.items() if not places.isdisjoint(points)
                          or any(hop[2] in crossed for hop in self._hops.get(wire, ())))
        self.junctions, self._joints, self._drawn = junctions, joints, drawn

        for wire in gone:
            self.paths.pop(wire, None)
            self.bridges.pop(wire, None)
        for wire in redraw:
            bridges = QPainterPath()
            humps = _humps(routes[wire], [hop[:3] for hop in self._hops.get(wire, ())], joints)
            self.paths[wire] = _drawn(routes[wire], humps, drawn, bridges)
            if humps:
                self.bridges[wire] = bridges
            else:
                self.bridges.pop(wire, None)
        return redraw

    def _near(self, moved) -> dict:
        """The routes that can meet one of the moved wires, and these."""
        if 4 * len(moved) > len(self.routes):
            return self.routes
        boxes = [_box(self.routes[wire]) for wire in moved]
        return {wire: points for wire, points in self.routes.items() if wire in moved or any(
            _touch(_box(points), box) for box in boxes)}

    def _find_junctions(self, signatures, positions, moved) -> dict:
        incident = defaultdict(list)
        for wire, (a, b) in signatures.items():
            incident[a].append(wire)
            incident[b].append(wire)
        known, self._dots = self._dots, {}
        junctions, marked = defaultdict(list), set()
        for endpoint, wires in incident.items():
            if len(wires) < 2:
                continue
            if endpoint in positions:
                if len(wires) >= 3:
                    junctions[wires[-1]].append(positions[endpoint])
                    marked.add(positions[endpoint])
                continue
            group, dots = known.get(endpoint, (None, None))
            if group != wires or not moved.isdisjoint(wires):
                dots = _meetings(self.routes, wires)
            self._dots[endpoint] = wires, dots
            for point, owner in dots:
                if point not in marked:
                    junctions[owner].append(point)
                    marked.add(point)
        return dict(junctions)


def _box(points):
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return min(xs), min(ys), max(xs), max(ys)


def _touch(box, other) -> bool:
    return box[0] <= other[2] and other[0] <= box[2] and box[1] <= other[3] and other[1] <= box[3]


def _drawn(points, humps, joints, bridges) -> QPainterPath:
    """The path of one wire with its bends and hops. The hops alone go into `bridges`, which is drawn on top."""
    path = QPainterPath()
    path.moveTo(*points[0])
    segments = list(_segments(points))
    lengths = [hypot(bx - ax, by - ay) for (ax, ay), (bx, by) in segments]
    skip = False
    for index, (a, b) in enumerate(segments):
        if skip:
            skip = False
            continue
        jumps = humps.get(index, ())
        if jumps:
            _draw_crossings(path, bridges, a, b, jumps)
        if index + 1 == len(segments):
            path.lineTo(*b)
            break
        ahead = humps.get(index + 1, ())
        if (index + 2 < len(segments) and not jumps and not ahead and index + 2 not in humps
                and joints.isdisjoint((b, points[index + 2]))
                and _draw_short_jog(path, a, b, points[index + 2], points[index + 3])):
            skip = True
            continue
        # Every bend is round. It takes the room that the hops beside it leave.
        before = lengths[index] - sum(jumps[-1]) if jumps else lengths[index] / 2
        after = ahead[0][0] - ahead[0][1] if ahead else lengths[index + 1] / 2
        if not _draw_corner(path, a, b, points[index + 2], min(CORNER, before, after)):
            path.lineTo(*b)
    return path


def wire_paths(routes, signatures, positions):
    """Return complete wire paths, junctions and the bridge strokes drawn on top."""
    drawing = WirePaths()
    drawing.update(routes, signatures, positions)
    return drawing.paths, drawing.junctions, drawing.bridges
