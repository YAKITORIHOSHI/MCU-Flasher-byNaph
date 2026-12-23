"""Save and stage editable simulator circuit documents."""

from __future__ import annotations

import json
import re
from pathlib import Path

from PySide6.QtCore import QIODevice, QPointF, QSaveFile
from PySide6.QtGui import QColor

from gui.circuit_canvas import CircuitScene, MAP_REACH, MAX_BOARDS
from gui.sketch_project import Sketch
from gui.wire_routes import route_through, route_via, snap
from sim.parts import create_part
from sim.pinhub import JUNCTION, MCU

FILE_LIMIT = 2 * 1024 * 1024
TRACE_POINT_LIMIT = 2048
# 1 and 2 hold one board and its sketch, 3 holds several of each. 4 sits beside a sketch in its own folder:
# the board marked "folder" runs that sketch, which stays in its own files.
BOARDS_VERSION = 3
PROJECT_VERSION = 4


def snapshot(scene: CircuitScene, sketches) -> dict:
    data = circuit_snapshot(scene)
    if isinstance(sketches, Sketch):
        sketches = {scene.board.uid: sketches} if scene.board is not None else {}
    if data["version"] == 2:
        sketch = sketches[MCU]
        data.update(sketch=sketch.text, sketch_name=sketch.name, sketch_files=sketch.files)
    else:
        data["sketches"] = {uid: {"text": sketch.text, "name": sketch.name, "files": sketch.files}
                            for uid, sketch in sketches.items() if uid in scene.boards}
    return data


def link(data: dict, folder_board: str | None) -> dict:
    """The same project for a sketch folder: ``folder_board`` runs the folder's sketch instead of a copy of it."""
    data = dict(data, version=PROJECT_VERSION)
    if "boards" not in data:
        sketch = {"text": data.pop("sketch"), "name": data.pop("sketch_name"), "files": data.pop("sketch_files")}
        board = {"id": MCU, "type": data.pop("board"), "position": data.pop("board_position")}
        if not data.pop("board_usb", True):
            board["usb"] = False
        data = {"version": PROJECT_VERSION, "boards": [board], **data, "sketches": {MCU: sketch}}
    data["sketches"] = {uid: {"folder": True} if uid == folder_board else row for uid, row in data["sketches"].items()}
    return data


def circuit_snapshot(scene: CircuitScene) -> dict:
    if scene._route_timer.isActive():
        scene._route_wires()
    if tuple(scene.boards) == (MCU,):
        board = scene.board
        boards = {"version": 2, "board": board.board_key, "board_position": list(board.pos().toTuple())}
        if not board.usb_enabled:
            boards["board_usb"] = False
    else:
        boards = {"version": BOARDS_VERSION, "boards": [
            {"id": uid, "type": board.board_key, "position": list(board.pos().toTuple()),
             **({} if board.usb_enabled else {"usb": False})}
            for uid, board in scene.boards.items()]}
    return {
        **boards,
        **({"schematic": scene.schematic_layout} if scene.schematic_layout is not None else {}),
        "parts": [{"id": pid, "position": list(item.pos().toTuple()), "rotation": int(item.rotation()),
                   "mirrored": item.mirrored,
                   "label_offset": list(item.caption_offset.toTuple()),
                   **item.part.serialize()}
                  for pid, item in scene.part_items.items()],
        "junctions": {key: list(point) for (_, key), point in scene._junctions.items()},
        "wires": [{"ends": [list(end) for end in ends], "route": [list(point) for point in scene._routes[uid]],
                   "manual": uid in scene._manual_routes,
                   "color": color.name() if (color := scene.wire_items[uid].color_override) is not None else None}
                  for uid, ends in scene.wire_signatures.items()],
    }


def save(path: Path, data: dict) -> None:
    if sum(len(wire["route"]) for wire in data["wires"]) > TRACE_POINT_LIMIT:
        raise ValueError("The schematic has too many wire bends to save.")
    payload = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if len(payload) > FILE_LIMIT:
        raise ValueError("The schematic exceeds the 2 MiB file limit.")
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    if output.write(payload) != len(payload):
        output.cancelWriting()
        raise OSError(output.errorString())
    if not output.commit():
        raise OSError(output.errorString())


def _point(value) -> tuple[float, float]:
    if (not isinstance(value, list) or len(value) != 2
            or not all(type(x) in (int, float) and -2 * MAP_REACH <= x <= 2 * MAP_REACH for x in value)):
        raise ValueError("Invalid schematic coordinates.")
    return tuple(value)


def _end(value) -> tuple[str, str]:
    if not isinstance(value, list) or len(value) != 2 or not all(isinstance(s, str) for s in value):
        raise ValueError("Invalid wire terminal.")
    return tuple(value)


def _read_parts(scene: CircuitScene, rows) -> None:
    if not isinstance(rows, list):
        raise ValueError("Invalid schematic parts.")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid schematic part.")
        pid, kind, props = row.get("id"), row.get("kind"), row.get("props")
        if (not isinstance(pid, str) or not pid or pid in (MCU, JUNCTION) or pid in scene.boards or pid in scene.part_items
                or not isinstance(kind, str) or not isinstance(props, dict)):
            raise ValueError("Invalid or duplicate component.")
        part = create_part(kind, pid)
        if part is None:
            raise ValueError(f"Unknown component: {kind}")
        if kind == "servo":
            props = {key: value for key, value in props.items() if key not in ("min_angle", "max_angle")}
        definitions = part.prop_defs()
        for name, value in props.items():
            prop = definitions.get(name)
            if prop is None or not _valid_property(prop, value):
                raise ValueError(f"Invalid {part.LABEL} property: {name}")
        angle = row.get("rotation", 0)
        if type(angle) is not int or angle not in (0, 90, 180, 270):
            raise ValueError("Invalid component rotation.")
        mirrored = row.get("mirrored", False)
        if type(mirrored) is not bool:
            raise ValueError("Invalid component mirror setting.")
        scene.add_part(create_part(kind, pid, props), QPointF(*_point(row.get("position"))), angle, mirrored)
        scene.part_items[pid].set_caption_offset(QPointF(*_point(row.get("label_offset", [0, 0]))))


def _valid_property(prop, value) -> bool:
    if prop.ptype == "choice":
        return value in prop.choices
    if prop.ptype == "bool":
        return type(value) is bool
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
        raise ValueError("The schematic exceeds the 2 MiB file limit.")
    data = json.loads(payload)
    if not isinstance(data, dict) or data.get("version") not in range(1, PROJECT_VERSION + 1):
        raise ValueError("This file is not a supported simulator project.")
    return data


def restore(data: dict) -> tuple[CircuitScene, Sketch | dict[str, Sketch | None]]:
    """The circuit and its sketches. None stands for the sketch in the project's own folder."""
    scene = restore_circuit(data, limit=True)
    if data["version"] >= BOARDS_VERSION:
        rows = data.get("sketches")
        if not isinstance(rows, dict) or rows.keys() != scene.boards.keys() or not all(
                isinstance(row, dict) for row in rows.values()):
            raise ValueError("The project must contain one sketch per board.")
        linked = [uid for uid, row in rows.items() if row.get("folder") is True]
        if len(linked) > (data["version"] == PROJECT_VERSION):
            raise ValueError("Only one board can run the folder's sketch.")
        return scene, {uid: None if uid in linked else Sketch(row.get("text"), row.get("name"), row.get("files", {}))
                       for uid, row in rows.items()}
    if not isinstance(data.get("sketch"), str):
        raise ValueError("The project is missing its sketch.")
    sketch = Sketch(data["sketch"], data.get("sketch_name", "Blink.ino"), data.get("sketch_files", {}))
    return scene, sketch


def load(path: Path) -> tuple[CircuitScene, Sketch | dict[str, Sketch | None]]:
    return restore(read(path))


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
            net["links"].append({"pin": _pin(link.get("pin")), "route": points, "manual": link["manual"]})
        if "ground" in row:
            net["ground"] = list(_point(row["ground"]))
        layout["nets"].append(net)
    return layout


def restore_circuit(data: dict, *, limit=False) -> CircuitScene:
    legacy = data.get("version", 1) == 1
    junctions = data.get("junctions")
    if not isinstance(junctions, dict):
        raise ValueError("The circuit is missing its junctions.")
    rows = data.get("boards") if data.get("version", 1) >= BOARDS_VERSION else [
        {"id": MCU, "type": data.get("board", "uno"), "position": data.get("board_position"),
         "usb": data.get("board_usb", True)}]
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
    _read_parts(scene, data.get("parts"))
    for key, point in junctions.items():
        if not key.isascii() or not key.isdecimal() or len(key) > 9:
            raise ValueError("Invalid wire junction.")
        x, y = _point(point)
        scene._junctions[(JUNCTION, key)] = (snap(x), snap(y)) if legacy else (x, y)
        scene._junction_counter = max(scene._junction_counter, int(key))
    _read_wires(scene, data.get("wires"), limit=limit, legacy=legacy)
    scene._moved_items.clear()
    scene.schematic_layout = _read_layout(data.get("schematic"))
    return scene
