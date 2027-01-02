"""Save and stage editable simulator circuit documents."""

from __future__ import annotations

import base64
import json
import re
import time
from contextlib import nullcontext
from pathlib import Path

from PySide6.QtCore import QIODevice, QPointF, QSaveFile
from PySide6.QtGui import QColor, QTransform

from gui.circuit_canvas import CircuitScene, MAP_REACH, MAX_BOARDS
from gui.canvas_items import on_pitch
from gui.sketch_project import Sketch
from gui.trigger_keys import FORMER, key_from
from gui.wire_routes import PITCH, route_through, route_via, snap
from sim.parts import create_part
from sim.parts.base import DATA_LIMIT, NOTE_LIMIT, TEXT_LIMIT
from sim.pinhub import JUNCTION, MCU, net_roots

FILE_LIMIT = 64 * 1024 * 1024  # with the pictures that somebody pasted
TRACE_POINT_LIMIT = 16384  # about 3000 wires
# 1 and 2 hold one board and its sketch, 3 holds several of each. 4 sits beside a sketch in its own folder:
# the board marked "folder" runs that sketch, which stays in its own files. 5 is a simulator project: "folder" names
# the sketch folder of each board, under the project's sketches.
BOARDS_VERSION = 3
SKETCH_VERSION = 4
PROJECT_VERSION = 5
MOST_BOARD_MA = 5000
DRAWINGS = 6  # counts how often a part that existed got its pins in other places


def snapshot(scene: CircuitScene, sketches, chips=None) -> dict:
    """Everything a project holds. ``chips`` has the program in the memory of each ATtiny."""
    data = circuit_snapshot(scene)
    if chips:
        data["programs"] = {uid: base64.b64encode(flash or b"").decode("ascii") for uid, flash in chips.items()}
    if isinstance(sketches, Sketch):
        sketches = {scene.board.uid: sketches} if scene.board is not None else {}
    if data["version"] == 2:
        sketch = sketches[MCU]
        data.update(sketch=sketch.text, sketch_name=sketch.name, sketch_files=sketch.files)
    else:
        data["sketches"] = {uid: {"text": sketch.text, "name": sketch.name, "files": sketch.files,
                                  **({"title": sketch.title} if sketch.title else {})}
                            for uid, sketch in sketches.items() if uid in scene.boards}
    return data


def link(data: dict, folder_board: str | None) -> dict:
    """The circuit that goes beside one sketch, which ``folder_board`` runs."""
    data = _boards(data)
    data["sketches"] = {uid: {"folder": True} if uid == folder_board else row for uid, row in data["sketches"].items()}
    return data


def in_folders(data: dict, folders: dict[str, str]) -> dict:
    """The circuit of a simulator project, whose boards run the sketches in ``folders``."""
    data = dict(_boards(data), version=PROJECT_VERSION)
    data["sketches"] = {uid: {"folder": folders[uid]} if uid in folders else row
                        for uid, row in data["sketches"].items()}
    return data


def _boards(data: dict) -> dict:
    data = dict(data, version=SKETCH_VERSION)
    if "boards" not in data:
        sketch = {"text": data.pop("sketch"), "name": data.pop("sketch_name"), "files": data.pop("sketch_files")}
        board = {"id": MCU, "type": data.pop("board"), "position": data.pop("board_position")}
        if not data.pop("board_usb", True):
            board["usb"] = False
        board |= {name: data.pop(f"board_{name}") for name in ("own_ma", "keys") if f"board_{name}" in data}
        data.pop("version")
        data = {"version": SKETCH_VERSION, "boards": [board], **data, "sketches": {MCU: sketch}}
    return data


def drawn(data: dict) -> dict:
    """What a file says about the map alone, whatever its version and its sketches are."""
    return {name: value for name, value in _boards(data).items() if name not in ("version", "drawings", "sketches")}


def circuit_snapshot(scene: CircuitScene) -> dict:
    if scene._route_timer.isActive():
        scene._route_wires()
    if tuple(scene.boards) == (MCU,):
        board = scene.board
        boards = {"version": 2, "board": board.board_key, "board_position": list(board.pos().toTuple())}
        if not board.usb_enabled:
            boards["board_usb"] = False
        if board.own_ma != board.usual_ma:
            boards["board_own_ma"] = board.own_ma
        if board.trigger_keys:
            boards["board_keys"] = dict(board.trigger_keys)
    else:
        boards = {"version": BOARDS_VERSION, "boards": [
            {"id": uid, "type": board.board_key, "position": list(board.pos().toTuple()),
             **({} if board.usb_enabled else {"usb": False}),
             **({} if board.own_ma == board.usual_ma else {"own_ma": board.own_ma}),
             **({"keys": dict(board.trigger_keys)} if board.trigger_keys else {})}
            for uid, board in scene.boards.items()]}
    return {
        **boards,
        "pitch": PITCH, "drawings": DRAWINGS,
        **({"schematic": scene.schematic_layout} if scene.schematic_layout is not None else {}),
        "parts": [{"id": pid, "position": list(item.pos().toTuple()), "rotation": int(item.rotation()),
                   "mirrored": item.mirrored,
                   **({"keys": dict(item.trigger_keys)} if item.trigger_keys else {}),
                   **item.part.serialize()}
                  for pid, item in scene.part_items.items()],
        "junctions": {key: list(point) for (_, key), point in scene._junctions.items()},
        "wires": [{"ends": [list(end) for end in ends], "route": [list(point) for point in scene._routes[uid]],
                   "manual": uid in scene._manual_routes,
                   "color": color.name() if (color := scene.wire_items[uid].color_override) is not None else None}
                  for uid, ends in scene.wire_signatures.items()],
    }


def _as_text(data: dict, rest: bool) -> str:
    """The file's text. A thread beside the window rests now and then, or the window would wait for it with every step."""
    pieces = []
    for number, piece in enumerate(json.JSONEncoder(ensure_ascii=False, indent=2, allow_nan=False).iterencode(data)):
        pieces.append(piece)
        if rest and not number % 500:
            time.sleep(.001)
    return "".join(pieces)


def save(path: Path, data: dict, *, rest=False, around=nullcontext()) -> None:
    """Write a project. The old file goes only once the new one is complete, ``around`` that moment."""
    if sum(len(wire["route"]) for wire in data["wires"]) > TRACE_POINT_LIMIT:
        raise ValueError("The schematic has too many wire bends to save.")
    payload = (_as_text(data, rest) + "\n").encode("utf-8")
    if len(payload) > FILE_LIMIT:
        raise ValueError("The schematic exceeds the 64 MiB file limit.")
    output = _beside(path, payload)
    with around:
        for pause in (.02, .05, .1, .3):  # Windows replaces no file that a virus scanner or OneDrive reads at that moment
            if output.commit():
                return
            time.sleep(pause)
            output = _beside(path, payload)
        if not output.commit():
            raise OSError(output.errorString())


def _beside(path: Path, payload: bytes) -> QSaveFile:
    """The new file, complete, beside the old one."""
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    if output.write(payload) != len(payload):
        output.cancelWriting()
        raise OSError(output.errorString())
    return output


def _point(value) -> tuple[float, float]:
    if (not isinstance(value, list) or len(value) != 2
            or not all(type(x) in (int, float) and -2 * MAP_REACH <= x <= 2 * MAP_REACH for x in value)):
        raise ValueError("Invalid schematic coordinates.")
    return tuple(value)


def _end(value) -> tuple[str, str]:
    if not isinstance(value, list) or len(value) != 2 or not all(isinstance(s, str) for s in value):
        raise ValueError("Invalid wire terminal.")
    return tuple(value)


def _read_parts(scene: CircuitScene, rows, kept) -> None:
    if not isinstance(rows, list):
        raise ValueError("Invalid schematic parts.")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid schematic part.")
        pid, kind, props = row.get("id"), row.get("kind"), row.get("props")
        if (not isinstance(pid, str) or not pid or pid in (MCU, JUNCTION) or pid in scene.boards or pid in scene.part_items
                or not isinstance(kind, str) or not isinstance(props, dict)):
            raise ValueError("Invalid or duplicate component.")
        if kind == "buzzer" and "kind" in props:  # one part with a type until 2026-12-28
            kind = "buzzer-active" if props["kind"] == "active" else kind
            props = {}
        part = create_part(kind, pid)
        if part is None:
            raise ValueError(f"Unknown component: {kind}")
        if kind == "servo":
            props = {key: value for key, value in props.items() if key not in ("min_angle", "max_angle")}
        if kind == "wifi-router" and "same_network" not in props:
            props = {**props, "same_network": False}  # from before it could be: its sketches may name the old addresses
        definitions = part.prop_defs()
        for name, value in props.items():
            prop = definitions.get(name)
            if prop is None or not _valid_property(prop, value):
                raise ValueError(f"Invalid {part.LABEL} property: {name}")
        angle = row.get("rotation", 0)
        if type(angle) is not int or angle not in range(0, 360, 90 if kind.startswith("breadboard") else 45):
            raise ValueError("Invalid component rotation.")
        mirrored = row.get("mirrored", False)
        if type(mirrored) is not bool:
            raise ValueError("Invalid component mirror setting.")
        if (part := kept.get(pid)) is None or part.KIND != kind or part.props != props:
            part = create_part(kind, pid, props)
        scene.add_part(part, QPointF(*_point(row.get("position"))), angle, mirrored)
        _read_keys(scene, scene.part_items[pid], row.get("keys"))


def _read_keys(scene: CircuitScene, item, keys) -> None:
    """The keys of the keyboard that work an item's buttons and switches. One key works one of them, so the first keeps it."""
    if keys is None:
        return
    if not isinstance(keys, dict) or not keys.keys() <= item.controls().keys() or not all(
            isinstance(key, str) and key and (key_from(key) == key or key in FORMER) for key in keys.values()):
        raise ValueError("Invalid key for a button or switch.")
    taken = {key for other in (*scene.boards.values(), *scene.part_items.values()) for key in other.trigger_keys.values()}
    for name, key in keys.items():
        if key not in taken and key not in FORMER:
            taken.add(key)
            item.trigger_keys[name] = key


def _valid_property(prop, value) -> bool:
    if prop.ptype == "choice":
        return value in prop.choices
    if prop.ptype == "bool":
        return type(value) is bool
    if prop.ptype == "note":
        return type(value) is str and len(value) <= NOTE_LIMIT
    if prop.ptype == "data":
        return type(value) is str and len(value) <= DATA_LIMIT
    if prop.ptype in ("str", "folder"):
        return type(value) is str and len(value) <= TEXT_LIMIT
    numeric_types = (int,) if prop.ptype == "int" else (int, float)
    return type(value) in numeric_types and prop.minimum <= value <= prop.maximum


def _reattach(route, start, finish):
    """Keep a hand-placed route square at both ends when a terminal has moved a little, such as in new board artwork."""
    route = list(route)
    for tip, first in ((start, True), (finish, False)):
        end, bend, step = (0, 1, 2) if first else (-1, -2, -3)
        old = route[end]
        if len(route) >= 4 and old != tip:
            x, y = route[bend]
            if y == old[1] != route[step][1]:
                route[bend] = x, tip[1]
            elif x == old[0] != route[step][0]:
                route[bend] = tip[0], y
        route[end] = tip
    return route_through(start, finish, route[1:-1])


def _read_wires(scene: CircuitScene, rows, *, limit: bool, legacy: bool) -> None:
    if not isinstance(rows, list):
        raise ValueError("Invalid schematic wires.")
    routes = {}
    total_points = 0
    for row in rows:
        if not isinstance(row, dict) or not isinstance(ends := row.get("ends"), list) or len(ends) != 2:
            raise ValueError("Invalid schematic wire.")
        a, b = map(_end, ends)
        start, finish = scene._terminal_point(a), scene._terminal_point(b)
        if a == b or start is None or finish is None:
            raise ValueError("A wire points to a missing or invalid terminal.")
        manual, points, color_name = row.get("manual"), row.get("route"), row.get("color")
        if type(manual) is not bool or not isinstance(points, list) or not points:
            raise ValueError("Invalid wire route.")
        total_points += len(points)
        if limit and total_points > TRACE_POINT_LIMIT:
            raise ValueError("The schematic has too many wire bends to open.")
        route = [_point(point) for point in points]
        if legacy and any(ax != bx and ay != by for (ax, ay), (bx, by) in zip(route, route[1:])):
            raise ValueError("Invalid diagonal wire segment.")
        color = None
        if color_name is not None:
            if not isinstance(color_name, str) or not (color := QColor(color_name)).isValid():
                raise ValueError("Invalid wire color.")
        uid = scene._insert_wire(a, b, color=color)
        snapped = [(snap(x), snap(y)) for x, y in route] if legacy else route
        aligned = route[0] == start and route[-1] == finish and snapped == route
        if manual:
            if aligned:
                scene._manual_routes[uid] = route
            elif legacy:
                scene._manual_routes[uid] = route_via(scene._anchor(a), scene._anchor(b), snapped[1:-1])
            else:
                if len(route) >= 4 or (route[0], route[-1]) == (start, finish):
                    scene._manual_routes[uid] = _reattach(route, start, finish)
        if aligned:
            routes[uid] = route
    scene._route_wires(routes, prune_junctions=True)


def read(path: Path) -> dict:
    with path.open("rb") as source:
        payload = source.read(FILE_LIMIT + 1)
    if len(payload) > FILE_LIMIT:
        raise ValueError("The schematic exceeds the 64 MiB file limit.")
    data = json.loads(payload)
    if not isinstance(data, dict) or data.get("version") not in range(1, PROJECT_VERSION + 1):
        raise ValueError("This file is not a supported simulator project.")
    return data


def restore(data: dict) -> tuple[CircuitScene, Sketch | dict[str, Sketch | str | None]]:
    """The circuit and its sketches. A name stands for a sketch folder of the project, None for the sketch beside it."""
    scene = restore_circuit(data, limit=True)
    scene.chip_programs = _chip_programs(data, scene)
    if data["version"] >= BOARDS_VERSION:
        rows = data.get("sketches")
        if not isinstance(rows, dict) or rows.keys() != scene.boards.keys() or not all(
                isinstance(row, dict) for row in rows.values()):
            raise ValueError("The project must contain one sketch per board.")
        linked = [uid for uid, row in rows.items() if row.get("folder") is True]
        if len(linked) > (data["version"] == SKETCH_VERSION):
            raise ValueError("Only one board can run the folder's sketch.")
        named = {uid: row["folder"] for uid, row in rows.items()
                 if data["version"] == PROJECT_VERSION and isinstance(row.get("folder"), str)}
        return scene, {uid: None if uid in linked else named[uid] if uid in named
                       else Sketch(row.get("text"), row.get("name"), row.get("files", {}), row.get("title", ""))
                       for uid, row in rows.items()}
    if not isinstance(data.get("sketch"), str):
        raise ValueError("The project is missing its sketch.")
    sketch = Sketch(data["sketch"], data.get("sketch_name", "Blink.ino"), data.get("sketch_files", {}))
    return scene, sketch


def _chip_programs(data: dict, scene: CircuitScene) -> dict[str, bytes | None]:
    """What each ATtiny has in its memory. None for one from before, which ran its sketch without an upload."""
    try:
        found = {uid: base64.b64decode(text, validate=True) for uid, text in data.get("programs", {}).items()}
        if all(scene.boards[uid].chip and len(flash) <= scene.boards[uid].avr.FLASH_BYTES for uid, flash in found.items()):
            return {uid: found.get(uid) for uid, board in scene.boards.items() if board.chip}
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    raise ValueError("The project holds an invalid program for a chip.")


def load(path: Path) -> tuple[CircuitScene, Sketch | dict[str, Sketch | str | None]]:
    return restore(read(path))


def _tall(layout: dict) -> bool:
    """Whether a saved schematic runs down the page. They did before they were laid out from left to right."""
    spots = [row["position"] for row in layout["symbols"].values()]
    return len(spots) > 2 and max(y for _, y in spots) - min(y for _, y in spots) > max(x for x, _ in spots) - min(x for x, _ in spots)


def _pin(value) -> list:
    if (not isinstance(value, list) or len(value) != 2 or not isinstance(value[0], str)
            or type(value[1]) not in (int, str)):
        raise ValueError("Invalid schematic pin.")
    return value


def _read_layout(data) -> dict | None:
    """Check a saved schematic arrangement. Entries for missing parts are ignored when it is drawn."""
    if data is None:
        return None
    if (not isinstance(data, dict) or not isinstance(symbols := data.get("symbols"), dict)
            or not isinstance(nets := data.get("nets"), list)):
        raise ValueError("Invalid schematic arrangement.")
    layout = {"symbols": {}, "nets": []}
    for uid, row in symbols.items():
        if (not isinstance(row, dict) or type(row.get("mirrored")) is not bool
                or type(row.get("rotation")) is not int or row["rotation"] not in (0, 90, 180, 270)):
            raise ValueError("Invalid schematic component.")
        layout["symbols"][uid] = {"position": list(_point(row.get("position"))), "rotation": row["rotation"],
                                  "mirrored": row["mirrored"]}
    total = 0
    for row in nets:
        if not isinstance(row, dict) or not isinstance(links := row.get("links"), list):
            raise ValueError("Invalid schematic wire.")
        net = {"root": _pin(row.get("root")), "links": []}
        for link in links:
            if (not isinstance(link, dict) or type(link.get("manual")) is not bool
                    or not isinstance(route := link.get("route"), list) or len(route) < 2):
                raise ValueError("Invalid schematic wire.")
            total += len(route)
            points = [list(_point(point)) for point in route]
            if total > TRACE_POINT_LIMIT * 4 or any(ax != bx and ay != by
                                                    for (ax, ay), (bx, by) in zip(points, points[1:])):
                raise ValueError("Invalid schematic wire route.")
            net["links"].append({"pin": _pin(link.get("pin")), "route": points, "manual": link["manual"],
                                 **({"mark": True} if link.get("mark") is True else {})})
        if "ground" in row:
            net["ground"] = list(_point(row["ground"]))
        layout["nets"].append(net)
    return layout


# What parts measured before they were drawn to one scale, where a project has no "pitch".
_OLD_SIZES = {
    "led": (56, 72), "rgbled": (64, 88), "button": (56, 56), "pot": (72, 80), "resistor": (40, 20), "buzzer": (64, 64),
    "breadboard": (204, 190), "breadboard-tiny": (185, 138), "breadboard-small": (323, 215),
    "breadboard-full-connected": (650, 215), "breadboard-full-split": (650, 215),
    "ldr": (110, 58), "servo": (130, 86), "servo-360": (130, 86), "dht22": (96, 120),
    "hcsr04": (96, 120), "oled": (256, 148), "lcd": (300, 110), "dc-supply": (150, 152), "ac-supply": (150, 152),
    "ic-txs0108e": (150, 144),
}


def _make_room(data: dict) -> dict:
    """Spread out a circuit from before parts had one scale. Parts are larger now, and must not cover each other."""
    placed, spans = [], ([], [])
    rows = data.get("parts")
    for row in rows if isinstance(rows, list) else ():
        try:
            part = create_part(row["kind"], "", row["props"])
            part.SIZE
        except (AttributeError, KeyError, TypeError, ValueError):
            return data  # not a circuit: reading it says why
        new, turned = part.SIZE, row.get("rotation", 0) in (90, 270)
        old = _OLD_SIZES.get(part.KIND) or (new[0], 60)
        position = _point(row.get("position"))
        starts = []
        for axis in (0, 1):
            across = 1 - axis if turned else axis
            start = position[axis] + (old[axis] - old[across]) / 2
            starts.append(start)
            spans[axis].append((start, start + old[across], new[across] / old[across]))
        placed.append((row, starts, new, turned))

    def spread(axis, value):
        edges = sorted({edge for start, end, _ in spans[axis] for edge in (start, end) if edge < value} | {value})
        moved = edges[0]
        for low, high in zip(edges, edges[1:]):
            moved += (high - low) * max([1.0, *(ratio for start, end, ratio in spans[axis] if start <= low and high <= end)])
        return moved

    def point(value):
        return [snap(spread(axis, number)) for axis, number in enumerate(_point(value))]

    parts = []
    for row, starts, new, turned in placed:
        corner = [spread(axis, start) for axis, start in enumerate(starts)]
        parts.append({**row, "position": [snap(corner[axis] - (new[axis] - new[1 - axis if turned else axis]) / 2)
                                          for axis in (0, 1)]})
    data = dict(data, parts=parts)
    if isinstance(data.get("boards"), list):
        data["boards"] = [{**row, "position": point(row.get("position"))} if isinstance(row, dict) else row
                          for row in data["boards"]]
    elif data.get("board_position") is not None:
        data["board_position"] = point(data["board_position"])
    if isinstance(data.get("junctions"), dict):
        data["junctions"] = {key: point(value) for key, value in data["junctions"].items()}
    if isinstance(data.get("wires"), list):
        data["wires"] = [{**row, "route": [point(value) for value in row["route"]]}
                         if isinstance(row, dict) and isinstance(row.get("route"), list) else row for row in data["wires"]]
    return data


# Where they were before: the drawings of a project it still holds for, the pins and the middle of the part.
_OLD_PINS = {
    "battery-aa": (4, {}, (45, 150)),
    "oled": (0, {"SDA": (55, 20), "SCL": (70, 20), "VCC": (145, 20), "GND": (160, 20)}, (120, 90)),
    "seven-segment": (2, {**{pin: (10 + 15 * at, 100) for at, pin in enumerate(("E", "D", "COM", "C", "DP"))},
                          **{pin: (10 + 15 * at, 10) for at, pin in enumerate(("G", "F", "COM2", "A", "B"))}}, (40, 55)),
}


def _in_holes(scene: CircuitScene) -> list:
    boards = {uid for uid, _ in scene.breadboards()}
    return [joint for joint in scene._find_joints() if joint[1][0] in boards]


def _lengthen_legs(scene: CircuitScene, uid: str, item, breadboards) -> None:
    """An LED had two short legs of one length. Its cathode stays where it was, and so does what its anode was joined to."""
    middle, center = QPointF(30, 35), item.pos() + QPointF(30, 35)
    turn = item.sceneTransform()
    turn = QTransform(turn.m11(), turn.m12(), turn.m21(), turn.m22(), 0, 0)
    old = {name: center + turn.map(QPointF(*spot) - middle) for name, spot in (("A", (20, 65)), ("K", (35, 65)))}
    if item.rotation() % 90:
        old = dict(zip(old, on_pitch(old.values())))
    holes = {name: scene.hole_under(spot, breadboards) for name, spot in old.items()}
    item.setPos(scene.snap(item.pos() + old["K"] - item.mapToScene(item.pad_named("K").pos)))
    if not any(holes.values()):
        return

    nets = net_roots(((board, a), (board, b)) for board, _ in breadboards
                     for a, b in scene.part_items[board].part.fixed_connections()) if breadboards else {}
    for name, hole in holes.items():
        now = scene.hole_under(item.mapToScene(item.pad_named(name).pos), breadboards)
        if hole is None and now is None or hole is not None and now is not None and nets.get(hole, hole) == nets.get(now, now):
            continue
        break
    else:
        return
    item.moveBy(5, 5)  # its legs do not fit there any more, so it stands beside the breadboard with wires
    for name, hole in holes.items():
        if hole is not None:
            scene._insert_wire((uid, name), hole)


def _replace_old_pins(scene: CircuitScene, drawings: int) -> None:
    """Some parts had their pins elsewhere before they were drawn anew. One that stood in a breadboard comes off it, and
    keeps its connections through wires to the holes that it stood in."""
    breadboards = scene.breadboards()
    if drawings < 4:
        for uid, item in scene.part_items.items():
            if item.part.KIND == "led":
                _lengthen_legs(scene, uid, item, breadboards)
    for uid, item in scene.part_items.items():
        until, pins, middle = _OLD_PINS.get(item.part.KIND, (-1, {}, (0, 0)))
        if drawings > until:
            continue
        middle = QPointF(*middle)
        center = item.pos() + middle
        turn = item.sceneTransform()
        turn = QTransform(turn.m11(), turn.m12(), turn.m21(), turn.m22(), 0, 0)
        holes = {name: scene.hole_under(center + turn.map(QPointF(*spot) - middle), breadboards) for name, spot in pins.items()}
        item.setPos(center - item.transformOriginPoint())
        if any(owner == uid for (owner, _pin), _hole in _in_holes(scene)):
            item.moveBy(5, 5)
        for name, hole in holes.items():
            if hole is not None:
                scene._insert_wire((uid, name), hole)


# The parts whose size follows from a property, with values for each size.
_RESIZED = {
    **dict.fromkeys(("lcd", "lcd-i2c"), [{"cols": cols, "rows": rows} for cols in ("16", "20") for rows in ("2", "4")]),
    **dict.fromkeys(("battery-aa", "battery-aaa"), [{"cells": cells} for cells in range(1, 5)]),
    "battery-cr2032": [{"chemistry": cell} for cell in ("CR2032", "CR2450", "LR44")],
    "relay-board": [{"channels": channels} for channels in range(2, 17)],
    "inductor": [{"inductance": value, "unit": unit, "rating": amps} for value, unit, amps in (
        (1.0, "nH", .5), (1.0, "uH", .5), (1.0, "mH", .5), (1.0, "mH", 2.0), (1.0, "H", .5))],
}


def _stand_as_saved(scene: CircuitScene, wires) -> None:
    """Until drawing 6 a part that took another size went on turning or flipping around the middle of its old one, and the
    file did not say so. Such a part came back beside its place, out of its holes and with other ways for its wires. The
    ends of its wires still tell where it stood, and without a wire the holes do."""
    ends = {}
    for row in wires if isinstance(wires, list) else ():
        try:
            (a, b), route = row["ends"], row["route"]
            for (uid, pin), spot in ((a, route[0]), (b, route[-1])):
                ends.setdefault(uid, {})[pin] = _point(spot)
        except (KeyError, IndexError, TypeError, ValueError):
            return  # reading the wires says what is wrong
    breadboards = scene.breadboards()
    for uid, item in scene.part_items.items():
        if item.part.KIND not in _RESIZED or not item.rotation() and not item.mirrored:
            continue
        pins = lambda: {pad.name: scene._terminal_point((uid, pad.name)) for pad in item.pads()}
        now, known = pins(), ends.get(uid)

        def fit(spots) -> int:
            if known:
                return known.items() <= spots.items()
            return item.fits_holes() and sum(scene.hole_under(QPointF(*spot), breadboards) is not None for spot in spots.values())

        if fit(now):
            continue
        own = item.transformOriginPoint()
        sizes = dict.fromkeys(create_part(item.part.KIND, "", props).SIZE for props in _RESIZED[item.part.KIND])
        middles = [QPointF(snap(wide / 2), snap(high / 2)) for wide, high in sizes]
        before = max((item.pins_around(turned, flipped, pins) for turned, flipped in (
            *((middle, middle) for middle in middles), *((own, middle) for middle in middles))), key=fit)
        if fit(before):
            first = next(iter(now))
            item.moveBy(before[first][0] - now[first][0], before[first][1] - now[first][1])


def restore_circuit(data: dict, *, limit=False, kept=None) -> CircuitScene:
    """The circuit of a file or of the history. ``kept`` are the parts of the one that is on now, which go on in it."""
    legacy = data.get("version", 1) == 1
    old = data.get("pitch") is None
    if old:
        data = _make_room(data)
    elif data["pitch"] != PITCH:
        raise ValueError("This project was saved by a newer MCU Simulator.")
    junctions = data.get("junctions")
    if not isinstance(junctions, dict):
        raise ValueError("The circuit is missing its junctions.")
    rows = data.get("boards") if data.get("version", 1) >= BOARDS_VERSION else [
        {"id": MCU, "type": data.get("board", "uno"), "position": data.get("board_position"),
         "usb": data.get("board_usb", True), "own_ma": data.get("board_own_ma"), "keys": data.get("board_keys")}]
    if not isinstance(rows, list) or len(rows) > MAX_BOARDS:
        raise ValueError("Invalid circuit boards.")
    scene = CircuitScene(board_key=None)
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid circuit board.")
        uid, key = row.get("id"), row.get("type")
        usb_enabled = row.get("usb", True)
        if type(usb_enabled) is not bool:
            raise ValueError("Invalid USB power setting.")
        if (not isinstance(uid, str) or not re.fullmatch(r"mcu(?:-(?:[2-9]|[1-9][0-9]{1,5}))?", uid)
                or not isinstance(key, str)
                or scene.add_board(key, QPointF(*_point(row.get("position"))), uid) is None):
            raise ValueError("Unsupported or duplicate circuit board.")
        scene.boards[uid].usb_enabled = usb_enabled
        if (own_ma := row.get("own_ma")) is not None:
            if type(own_ma) not in (int, float) or not 0 <= own_ma <= MOST_BOARD_MA:
                raise ValueError("Invalid board current.")
            scene.boards[uid].own_ma = own_ma
        _read_keys(scene, scene.boards[uid], row.get("keys"))
    scene.resting = True
    _read_parts(scene, data.get("parts"), kept or {})
    scene.resting = False
    drawings = drawings if type(drawings := data.get("drawings", 0)) is int else 0
    if old:  # parts were never in a breadboard's holes before, so none may slip into them now
        for uid in {pin[0] for pin, _hole in _in_holes(scene)}:
            (scene.part_items.get(uid) or scene.boards[uid]).moveBy(5, 5)
    else:
        _replace_old_pins(scene, drawings)
        if drawings < 6:
            _stand_as_saved(scene, data.get("wires"))
    for key, point in junctions.items():
        if not key.isascii() or not key.isdecimal() or len(key) > 9:
            raise ValueError("Invalid wire junction.")
        x, y = _point(point)
        scene._junctions[(JUNCTION, key)] = (snap(x), snap(y)) if legacy else (x, y)
        scene._junction_counter = max(scene._junction_counter, int(key))
    _read_wires(scene, data.get("wires"), limit=limit, legacy=legacy)
    scene._moved_items.clear()
    layout = _read_layout(data.get("schematic"))
    scene.schematic_layout = None if layout and drawings < 4 and _tall(layout) else layout
    return scene
