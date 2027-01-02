"""Offscreen checks for crossing geometry and explicit electrical junctions."""

import base64
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from itertools import combinations, product
from math import cos, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")  # test_editor.py checks Monaco
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QRect, QEvent, QMimeData, QObject, QPoint, QPointF, QRectF, QSettings, QSizeF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QContextMenuEvent, QIcon, QImage, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPixmap, QTransform, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QGraphicsSceneContextMenuEvent, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
    QSlider, QStyleOptionGraphicsItem,
)
from shiboken6 import isValid

from gui import parts_table, schematic, schematic_view, theme
from gui.assistant import Channel
from gui.assistant_commands import Commands
from gui.canvas_items import (BOARD_ART, BitTrain, BoardItem, ICItem, POWER_WIRE_COLOR, WireItem, _flow_badge, _resolution, make_part_item, on_pitch,
                              supply_reading)
from gui.circuit_canvas import CircuitScene, TracePoint
from gui.component_library import CATEGORIES
from gui.keypad_items import key_areas
from gui.main_window import MainWindow
from gui.map_layout import Arranger, Tangle, advice
from gui.projects import SaveProject, new_project
from gui.note_items import DrawingItem, picture_text
from gui.panels import IDLE, FolderField, PropertyDialog, property_editor
from gui.readouts import READOUTS
from gui.schematic_view import _symbol_svg
from gui.trigger_keys import KeyField, key_from
from gui.wire_routes import GRID, PITCH, move_segment, route_wire, segment_at, snap, wire_paths
from main.core import config
from main.core.constants import MONITOR_BAUD_RATES
from main.qt.combo_popup import GlassMenu
from sim.avr.machine import BOARD_PINS
from sim.engine import SimulatorEngine
from sim.esp32 import ESP_BOARDS
from sim.part_files import PartFiles
from sim.parts import CATALOG, create_part
from sim.parts.notes import pixels, strokes
from sim.pinhub import JUNCTION, MCU, PinHub, board_pin
from sim.power import ATTINYS, MICROBITS
from sim.tools import AvrAssembler


def save_as(window, parent, name) -> Path:
    """Save a project that has no folder yet, without its question. Returns the folder."""
    with patch.object(SaveProject, "ask", return_value=(str(parent), name)):
        assert window._choose_save_project()
    return window._folder.root


def ghost_window():
    window = MainWindow()
    window._replace_project(new_project(board_key="uno"))
    window.show()
    assert QTest.qWaitForWindowExposed(window)
    window.activateWindow()
    QApplication.processEvents()
    window.view.resetTransform()  # it opens with the board filling the view, and the checks count in map units
    window.view.centerOn(window.view.drawn_rect().center())
    return window


def close_fixture(window):
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
        window.close()


def wire_menu_action(view, point, name):
    viewport = view.viewport()
    local = view.mapFromScene(point)
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, local, viewport.mapToGlobal(local))

    def choose(menu, _position):
        action = next(action for action in menu.actions() if action.text() == name)
        assert action.isEnabled()
        return action

    with patch.object(GlassMenu, "exec", choose):
        QApplication.sendEvent(viewport, event)


def check_crossing() -> None:
    routes = {"across": [(20, 40), (100, 40)], "upright": [(50, 5), (50, 95)]}
    signatures = {"across": ((MCU, "13"), ("led", "A")),
                  "upright": ((MCU, "14"), ("pot", "W"))}
    paths, dots, bridges = wire_paths(routes, signatures, {})
    assert not dots
    assert set(bridges) == {"across"} and bridges["across"].pointAtPercent(.5) == QPointF(50, 34)
    across = WireItem("across", "")
    upright = WireItem("upright", "")
    across.set_trace(paths["across"], (), bridges["across"])
    upright.set_trace(paths["upright"], ())
    assert across.contains(QPointF(50, 34))
    assert upright.contains(QPointF(50, 34))
    assert upright.contains(QPointF(50, 55))
    across.color_override = QColor("#d92626")
    upright.color_override = QColor("black")
    upright.setZValue(4.5)
    scene = CircuitScene()
    scene.board.hide()
    scene._routes = routes
    scene.wire_items = {"across": across, "upright": upright}
    scene.addItem(across)
    scene.addItem(upright)
    scene._bridge_layer.show_bridges((across, upright))
    assert scene._trace_at(QPointF(50, 34)).uid == "across"
    assert scene._trace_at(QPointF(50, 40)).uid == "upright"

    def render():
        image = QImage(200, 200, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            scene.render(painter, QRectF(0, 0, 200, 200), QRectF(25, 20, 50, 50))
        return image

    image = render()
    assert image.pixelColor(100, 56) == QColor("#d92626")
    assert image.pixelColor(100, 80) == QColor("black")
    assert image.pixelColor(108, 100).alpha() == 0  # No stroke outside the solid black run.
    across.color_override = QColor("black")
    upright.hide()
    image = render()
    assert image.pixelColor(100, 56) == QColor("black") and image.pixelColor(100, 48).alpha() == 0
    upright.show()
    across.color_override = QColor("#d92626")
    across.set_flow(("+", 1), (24 + bridges["across"].length() / 2 - across.MARKER_MARGIN) / 45)
    assert render().pixelColor(100, 70) == QColor("#e8f1fa")
    across.set_flow(None, 0)
    upright.set_flow(("−", 1), (35 - upright.MARKER_MARGIN) / 45)
    assert render().pixelColor(100, 94) == QColor("#e8f1fa")
    reversed_routes = {uid: points[::-1] for uid, points in routes.items()}
    reversed_paths, _, _ = wire_paths(reversed_routes, signatures, {})
    for uid, path in reversed_paths.items():
        assert path.pointAtPercent(0) == QPointF(*routes[uid][-1])
        assert path.pointAtPercent(1) == QPointF(*routes[uid][0])
    upright.set_trace(reversed_paths["upright"], ())
    assert upright.contains(QPointF(50, 34))

    diagonal_crossings = (
        ([(20, 40), (100, 40)], [(30, 5), (75, 95)], (47.5, 40)),
        ([(20, 20), (90, 90)], [(35, 95), (90, 40)], (65, 65)),
    )
    for first, second, crossing in diagonal_crossings:
        angled = {"across": first, "upright": second}
        paths, dots, bridges = wire_paths(angled, signatures, {})
        assert not dots
        assert len(bridges) == 1
        bridge = next(iter(bridges.values()))
        midpoint = (bridge.pointAtPercent(0) + bridge.currentPosition()) / 2
        assert (midpoint - QPointF(*crossing)).manhattanLength() < 1e-6
        under = next(uid for uid in paths if uid not in bridges)
        item = WireItem(under, "")
        item.set_trace(paths[under], ())
        assert item.contains(QPointF(*crossing))
        assert all(sum(path.elementAt(i).isMoveTo() for i in range(path.elementCount())) == 1
                   for path in paths.values())
        flipped, _, _ = wire_paths({uid: points[::-1] for uid, points in angled.items()}, signatures, {})
        for uid, path in flipped.items():
            assert path.pointAtPercent(0) == QPointF(*angled[uid][-1])
            assert path.pointAtPercent(1) == QPointF(*angled[uid][0])

    joint = (JUNCTION, "1")
    connected = {"west": [(0, 0), (40, 40)], "east": [(40, 40), (80, 80)], "branch": [(40, 0), (40, 40)]}
    paths, dots, crossings = wire_paths(connected, {uid: ((uid, "A"), joint) for uid in connected}, {joint: (40, 40)})
    assert not crossings
    assert sum(points.count((40, 40)) for points in dots.values()) == 1
    assert all(path.elementCount() == 2 for path in paths.values())
    jog = [(20, 40), (60, 40), (60, 41), (120, 41)]
    paths, dots, _ = wire_paths({"across": jog}, {"across": signatures["across"]}, {})
    path = paths["across"]
    assert not dots and sum(path.elementAt(i).isCurveTo() for i in range(path.elementCount())) == 1
    assert path.currentPosition() == QPointF(*jog[-1])


def check_flat_crossings() -> None:
    routes = {"across": [(20, 40), (100, 40)], "upright": [(50, 10), (50, 90)]}
    signatures = {"across": ((MCU, "9"), ("led", "A")), "upright": ((MCU, "10"), ("other", "A"))}
    assert wire_paths(routes, signatures, {})[2]

    connected = {**routes, "link": [(20, 40), (20, 10), (50, 10)]}
    linked_pins = {**signatures, "link": (signatures["across"][0], signatures["upright"][0])}
    paths, dots, bridges = wire_paths(connected, linked_pins, {})
    assert set(bridges) == {"across"} and not dots, "Wires of one net that only cross look joined"
    joined = {("led", "A"): (50, 40)}
    assert not wire_paths({"across": [(20, 40), (50, 40)], "on": [(50, 40), (100, 40)], "upright": [(50, 10), (50, 40)],
                           "down": [(50, 40), (50, 90)]},
                          {uid: ((uid, "1"), ("led", "A")) for uid in ("across", "on", "upright", "down")}, joined)[2]

    for route in ([(10, 40), (50, 40), (50, 10)], [(30, 20), (50, 40), (70, 20)], [(50, 10), (50, 40)]):
        for points in (route, route[::-1]):
            assert not wire_paths({**routes, "upright": points}, signatures, {})[2]
    bend = [(32, 10), (50, 40), (76, 70)]
    for points in (bend, bend[::-1]):
        assert set(wire_paths({**routes, "upright": points}, signatures, {})[2]) == {"across"}

    for first, second in (((MCU, "GND1"), (MCU, "GND2")), (("board", "A1"), ("board", "B1"))):
        scene = CircuitScene()
        scene.add_part(create_part("resistor", "first"), QPointF(720, 340))
        scene.add_part(create_part("resistor", "second"), QPointF(760, 380))
        if first[0] == "board":
            scene.add_part(create_part("breadboard", "board"), QPointF(80, 420))
        scene.wire(first, ("first", "1"), waypoints=[(520, 310), (710, 310)], free=True)
        scene.wire(second, ("second", "1"), waypoints=[(610, 260), (610, 360)], free=True)
        assert wire_paths(scene._routes, scene.wire_signatures, scene._junctions)[2]
        assert len(scene.wire_items) == 2 and any(wire._bridges is not None for wire in scene.wire_items.values())


def check_round_bends() -> None:
    """Every bend of a wire is round, also beside a hop, at a joint and next to another bend."""
    def corners(path):
        steps = [(path.elementAt(at).x, path.elementAt(at).y, path.elementAt(at).type) for at in range(path.elementCount())]
        sharp = []
        for (ax, ay, _), (bx, by, kind), (cx, cy, after) in zip(steps, steps[1:], steps[2:]):
            line = QPainterPath.ElementType.LineToElement
            if kind == after == line and abs((bx - ax) * (cy - by) - (by - ay) * (cx - bx)) > 1e-6:
                sharp.append((bx, by))
        return sharp

    signatures = {"bent": ((MCU, "9"), ("led", "A")), "upright": ((MCU, "10"), ("other", "A")), "level": ((MCU, "11"), ("far", "A"))}
    for near in (8, 14, 40):
        routes = {"bent": [(0, 0), (100, 0), (100, 100), (200, 100)], "upright": [(100 - near, -50), (100 - near, 50)],
                  "level": [(50, near), (150, near)]}
        for joints in ({}, {("junction", "1"): (100, 0)}):
            paths, _, bridges = wire_paths(routes, signatures, joints)
            assert bridges and not corners(paths["bent"]), (near, joints, corners(paths["bent"]))
            assert paths["bent"].currentPosition() == QPointF(200, 100)
    short = wire_paths({"bent": [(0, 0), (50, 0), (50, 6), (100, 6), (100, 60)]}, signatures, {})[0]["bent"]
    assert not corners(short), corners(short)
    # A chosen wire is highlighted from one end to the other, and no other wire is.
    scene = CircuitScene()
    scene.add_part(create_part("led", "led"), QPointF(700, 200))
    first, second = scene.wire((MCU, 9), ("led", "A")), scene.wire((MCU, "GND1"), ("led", "K"))

    def around(uid):
        path, found = scene.wire_items[uid]._path, []
        with QPainter(image := QImage(2800, 2000, QImage.Format.Format_ARGB32_Premultiplied)) as painter:
            image.fill(Qt.GlobalColor.transparent)
            painter.scale(2, 2)
            scene.wire_items[uid].paint(painter, None)
        for share in (.05, .3, .5, .8, .95):
            point, angle = path.pointAtPercent(share), radians(path.angleAtPercent(share))
            found.append(image.pixelColor(((point + QPointF(2 * sin(angle), 2 * cos(angle))) * 2).toPoint()).alpha() > 40)
        return found

    assert not any(around(first) + around(second))
    scene.wire_items[first].setSelected(True)
    assert all(around(first)) and not any(around(second)), (around(first), around(second))


def check_no_wire_on_another() -> None:
    """Wires share a track only on the way out of a pin they share, and none runs over a pin that is not its own."""
    def spans(route):
        return [(a, b, 0 if a[0] == b[0] else 1) for a, b in zip(route, route[1:])]

    scene = CircuitScene()
    esp = scene.add_board("esp32s3", QPointF(900, 0))
    esp = esp if isinstance(esp, str) else next(uid for uid in scene.boards if uid != MCU)
    for index, (kind, x, y, turn) in enumerate((("resistor", 660, 40, 0), ("resistor", 660, 260, 0), ("dc-supply", 560, 560, 0))):
        scene.add_part(create_part(kind, f"p{index}"), QPointF(x, y), turn)
    for index in range(8):
        scene.add_part(create_part("led", f"led{index}"), QPointF(1200 + 70 * index, 60))
        scene.add_part(create_part("resistor", f"r{index}"), QPointF(1180 + 70 * index, 220), 90)
    wires = [((MCU, "11"), (esp, "16")), ((MCU, "10"), (esp, "17")), (("p0", "2"), (esp, "16")), (("p1", "2"), (esp, "17")),
             (("p0", "1"), (esp, "3V3")), (("p1", "1"), ("p0", "1")), (("p2", "V+"), (MCU, "VIN")), (("p2", "GND"), (MCU, "GND1"))]
    for index in range(8):
        wires += [((MCU, str(2 + index)), (f"led{index}", "A")), ((f"led{index}", "K"), (f"r{index}", "1")),
                  ((f"r{index}", "2"), (MCU, "GND1"))]
    for ends in wires:
        scene.wire(*ends)
    pins = {scene._terminal_point((uid, pad.name)) for uid, item in scene.part_items.items() for pad in item.pads()}
    for uid, route in scene._routes.items():
        for a, b, axis in spans(route):
            lo, hi = sorted((a[1 - axis], b[1 - axis]))
            for other, second in scene._routes.items():
                if other != uid and set(scene.wire_signatures[uid]).isdisjoint(scene.wire_signatures[other]):
                    for c, d, along in spans(second):
                        start, end = sorted((c[1 - axis], d[1 - axis]))
                        assert along != axis or abs(c[axis] - a[axis]) >= 4 or min(hi, end) <= max(lo, start), (uid, other)
            for pin in pins - {route[0], route[-1]}:
                assert pin[axis] != a[axis] or not lo <= pin[1 - axis] <= hi, (uid, "runs over a pin", pin)


def check_power_wire_alignment() -> None:
    scene = CircuitScene()
    scene.add_part(create_part("led", "led"))
    scene.part_items["led"].setPos(550, 140)
    ground = scene.wire(("led", "A"), (MCU, "GND1"))
    supply = scene.wire((MCU, "5V"), ("led", "K"))
    scene.update_power_flows()

    for uid, flow in ((ground, ("−", -1)), (supply, ("+", 1))):  # both leave the board
        points = scene._routes[uid]
        assert len(points) == 4, points
        start, first_turn, second_turn, end = points
        assert start[0] == first_turn[0] and second_turn[0] == end[0]
        assert first_turn[1] == second_turn[1]
        path = scene.wire_items[uid]._path
        assert path.pointAtPercent(0) == QPointF(*start)
        assert path.pointAtPercent(1) == QPointF(*end)
        assert path.pointAtPercent(0.01).y() > start[1]
        assert path.pointAtPercent(0.99).y() > end[1]
        assert scene._power_flows[uid] == flow

    start, first_turn, second_turn, end = scene._routes[ground]
    near_pin = (start[0], start[1] + 20)
    jog = first_turn[0] + 4
    stepped = [start, near_pin, (jog, near_pin[1]), (jog, first_turn[1]), second_turn, end]
    assert move_segment(stepped, 2, -4, 0) == [start, first_turn, second_turn, end]


def check_charge_sign_layer() -> None:
    scene = CircuitScene()
    scene.add_part(create_part("resistor", "load"), QPointF(540, 400))
    uid = scene.wire((MCU, "GND"), ("load", "1"))
    wire = scene.wire_items[uid]
    marker = wire._path.pointAtPercent(wire._path.percentAtLength(wire.MARKER_MARGIN))
    assert scene.items(marker)[0] is wire, "A wire shows from its pin on, over the board"

    def render():
        image = QImage(100, 100, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            scene.render(painter, QRectF(0, 0, 100, 100), QRectF(marker.x() - 5, marker.y() - 5, 10, 10))
        return image

    badge = QColor("#e8f1fa")
    assert render().pixelColor(50, 85) != badge
    for sign in ("−", "+", "128", "0", "255"):
        wire.set_flow((sign, 1), 0)
        assert render().pixelColor(50, 85) == badge, sign
    draws = []
    draw_text = QPainter.drawText

    def capture_text(painter, *args):
        if isinstance(args[-1], str):
            draws.append(args[-1])
        return draw_text(painter, *args)

    wire.set_flow(("128", 1), 0)
    _flow_badge.cache_clear()
    with patch.object(QPainter, "drawText", new=capture_text):
        initial = render()
    assert "128" in draws and not any("~" in text for text in draws), "The square wave beside the value is drawn, not written"
    wire.set_flow(("128", 1), 0.2)
    assert render() != initial
    wire.set_flow(("−", 1), 0)
    assert render().pixelColor(50, 50) == QColor("#233849")
    assert scene.items(marker)[0] is wire, "A wire shows from its pin on, over the board"


def check_short_routes() -> None:
    scene = CircuitScene()
    scene.add_part(create_part("resistor", "left"), QPointF(520, 150))
    scene.add_part(create_part("resistor", "right"), QPointF(690, 150))
    start, finish = ("left", "2"), ("right", "1")
    uid = scene.wire(start, finish)
    assert scene._routes[uid] == [scene._terminal_point(start), scene._terminal_point(finish)]
    with patch("gui.circuit_canvas.route_wire", wraps=route_wire) as routed:
        scene.part_items["left"].moveBy(0, 20)
        with patch.object(QApplication, "mouseButtons", return_value=Qt.MouseButton.LeftButton):
            scene._route_scheduled()
        assert scene._partial_routes and not routed.called
        assert scene._routes[uid][0] == scene._terminal_point(start)
        with patch.object(QApplication, "mouseButtons", return_value=Qt.MouseButton.NoButton):
            scene._route_scheduled()
        assert not scene._partial_routes and routed.call_count == 1

    # Wires of one pin share their way and others cross it, so none of them minds when one part moves.
    scene = CircuitScene()
    scene.add_part(create_part("resistor", "hub"), QPointF(520, 400))
    for row in range(8):
        scene.add_part(create_part("resistor", f"leaf{row}"), QPointF(900, 100 + 90 * row))
        scene.wire(("hub", "2"), (f"leaf{row}", "1"))
    for name, x, y in (("above", 760, -20), ("below", 830, 860)):
        scene.add_part(create_part("resistor", name), QPointF(x, y))
    scene.wire(("above", "1"), ("below", "1"))
    before, own = dict(scene._routes), next(uid for uid, ends in scene.wire_signatures.items() if ("leaf0", "1") in ends)
    with patch("gui.circuit_canvas.route_wire", wraps=route_wire) as routed:
        scene.part_items["leaf0"].moveBy(30, -30)
        scene._route_wires()
    assert routed.call_count == 1 and [uid for uid, route in before.items() if scene._routes[uid] != route] == [own], routed.call_count

    bodies = [(10, -5, 90, 5), (-10, -18, 5, -2), (-10, 2, 5, 18)]
    route = route_wire(((0, 0),), ((100, 0),), bodies, [])
    assert len(route) >= 5 and route[0] == (0, 0) and route[-1] == (100, 0), route
    for (ax, ay), (bx, by) in zip(route, route[1:]):
        assert ax == bx or ay == by
        for left, top, right, bottom in bodies:
            assert not (ax == bx and left < ax < right and min(ay, by) < bottom and max(ay, by) > top)
            assert not (ay == by and top < ay < bottom and min(ax, bx) < right and max(ax, bx) > left)


def check_terminal_alignment() -> None:
    scene = CircuitScene()
    scene.board.moveBy(3, 8)
    for pad in scene.board.pads():
        assert all(value % GRID == 0 for value in scene.board.mapToScene(pad.pos).toTuple())
    for kind in CATALOG:
        scene.add_part(create_part(kind, kind), QPointF(623, 97))
        item = scene.part_items[kind]
        item.moveBy(7, 6)
        for angle, mirrored in product(range(0, 360, item.TURN), (False, True)):
            item.setRotation(angle)
            item.set_mirrored(mirrored)
            ends = [scene._terminal_point((kind, pad.name)) for pad in item.pads()]
            assert len(set(ends)) == len(ends), (kind, angle, "two pins in one place")
            for pad, end in zip(item.pads(), ends):
                assert all(value % GRID == 0 for value in end), (kind, angle, pad.name, end)
                assert item.pad_at(item.mapFromScene(QPointF(*end))) is pad, (kind, pad.name)
                assert item.boundingRect().contains(pad.pos), (kind, angle, pad.name, "is drawn outside its room")

    scene = CircuitScene()
    scene.add_part(create_part("dc-supply", "supply"), QPointF(570, 90), 90, True)
    scene.board.usb_enabled = False
    for jack, pin in (("V+", "VIN"), ("GND", "GND1")):
        terminal = "supply", jack
        uid = scene.wire(terminal, (MCU, pin))
        assert scene._routes[uid][0] == scene._terminal_point(terminal)
        assert scene.pad_hit(QPointF(*scene._routes[uid][0]))[1].name == jack
    data = schematic.circuit_snapshot(scene)
    restored = schematic.restore_circuit(data)
    assert not restored.board.usb_enabled
    assert schematic.circuit_snapshot(restored) == data


def check_connections(app) -> None:
    window = ghost_window()
    scene = window.scene
    nets = window.engine.hub.term_net

    def click(point):
        QTest.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, window.view.mapFromScene(point))
        app.processEvents()

    def click_pad(part, name):
        item = scene.part_items[part]
        click(item.mapToScene(item.pad_named(name).pos))

    def branch_from(point):
        wire_menu_action(window.view, point, "Branch from here")
        assert scene._wire_start is not None

    def trace_midpoint(uid):
        route = scene._routes[uid]
        candidates = []
        for a, b in zip(route, route[1:]):
            point = QPointF((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            hit = scene._target_at(point)
            if (isinstance(hit, TracePoint) and hit.uid == uid and
                    window.view.viewport().rect().contains(window.view.mapFromScene(point))):
                candidates.append((abs(a[0] - b[0]) + abs(a[1] - b[1]), point))
        assert candidates, f"No visible trace for {uid}: {route}"
        return max(candidates, key=lambda candidate: candidate[0])[1]

    try:
        board = scene.board
        assert [board.pad_named(pin).label for pin in range(14)] == [
            "0", "1", "2", "~3", "4", "~5", "~6", "7", "8", "~9", "~10", "~11", "12", "13",
        ]
        assert board.pad_named("SDA").terminal == board.pad_named(18).terminal
        assert board.pad_named("SCL").terminal == board.pad_named(19).terminal
        assert all(board.pad_named(pin).terminal == "GND" for pin in ("GND", "GND1", "GND2"))
        assert all(board.pad_named(pin).terminal == pin for pin in ("RES", "VIN"))
        led = window._add_part("led")
        branch = window._add_part("led")
        pot = window._add_part("pot")
        for part, pos in ((led, (540, 120)), (branch, (540, 280)), (pot, (680, 290))):
            scene.part_items[part].setPos(*pos)
        first = scene.wire((MCU, "13"), (led, "A"))
        click(scene.board.pad_scene_pos(14))
        click_pad(pot, "W")
        second = next(reversed(scene.wire_signatures))
        assert nets[(MCU, 14)] == nets[(pot, "W")] != nets[(MCU, 13)]

        before = scene.engine_wires()
        midpoint = trace_midpoint(first)
        click(midpoint)
        assert scene.selectedItems() == [scene.wire_items[first]]
        assert scene._wire_start is None and scene._temp_wire is None
        QTest.mouseMove(window.view.viewport(), window.view.mapFromScene(midpoint + QPointF(15, 20)))
        app.processEvents()
        assert scene._wire_start is None and scene._temp_wire is None
        assert scene.engine_wires() == before
        click(board.pad_scene_pos(13) - QPointF(0, 7))
        assert scene.selectedItems() == [scene.wire_items[first]]
        assert scene._wire_start is None and scene._temp_wire is None

        branch_from(midpoint)
        QTest.keyClick(window.view, Qt.Key.Key_Escape)
        assert scene.engine_wires() == before and scene._wire_start is None and not scene._junctions

        click_pad(branch, "A")
        click(midpoint)
        assert len(scene._junctions) == 1 and first not in scene.wire_items
        assert nets[(MCU, 13)] == nets[(led, "A")] == nets[(branch, "A")]
        junction, position = next(iter(scene._junctions.items()))
        assert junction[0] == JUNCTION
        assert sum(position in wire._junctions for wire in scene.wire_items.values()) == 1
        click(QPointF(*position))
        assert scene._wire_start is None and scene._temp_wire is None

        first_half = next(uid for uid, ends in scene.wire_signatures.items() if (MCU, "13") in ends)
        branch_from(trace_midpoint(second))
        click(trace_midpoint(first_half))
        assert len(scene._junctions) == 3 and nets[(MCU, 13)] == nets[(MCU, 14)]
        click(trace_midpoint(next(reversed(scene.wire_signatures))))
        QTest.keyClick(window.view, Qt.Key.Key_Delete)
        app.processEvents()
        assert nets[(MCU, 13)] != nets[(MCU, 14)]
        assert nets[(MCU, 13)] == nets[(branch, "A")]

        scene.part_items[led].setPos(580, 160)
        scene._route_wires()
        assert scene._junctions[junction] == position and nets[(MCU, 13)] == nets[(led, "A")]

        ground = scene.wire((MCU, "GND1"), (led, "K"))
        override = QColor("#3293de")
        wire = scene.wire_items[ground]
        assert wire.trace_color() == QColor("black")
        with window.engine_thread.lock:
            scene.refresh_wires(window.engine.hub, 0.1)
            assert not scene._power_flows, "No charge moves until Play"
            window.engine.set_live(True)
            scene.refresh_wires(window.engine.hub, 0.1)
        assert scene._power_flows[ground] == ("−", 1)
        wire.color_override = override
        branch_from(trace_midpoint(ground))
        click_pad(branch, "K")
        assert ground not in scene.wire_items
        assert nets[(MCU, "GND")] == nets[(led, "K")] == nets[(branch, "K")]
        ground_wires = [wire for wire in scene.wire_items.values() if wire.style.get("ground")]
        assert sum(wire.color_override == override for wire in ground_wires) == 2
        assert sum(wire.trace_color() == override for wire in ground_wires) == 2
        assert sum(wire.trace_color() == QColor("black") for wire in ground_wires) == 1
        supply = scene.wire((MCU, "5V"), (MCU, 16))
        assert supply not in scene._power_flows
        with window.engine_thread.lock:
            window.engine.set_live(True)
            window.engine.set_usb_power((MCU,))
            scene.refresh_wires(window.engine.hub, 0.2)
        assert scene._power_flows[supply] == ("+", 1)
        assert scene.wire_items[supply]._flow == ("+", 9.0, 1)
    finally:
        close_fixture(window)


def check_joints(app) -> None:
    """A double-click on a wire starts another one there, and a drag slides the joint along the wire that it is on."""
    window = ghost_window()
    scene, view = window.scene, window.view
    nets = window.engine.hub.term_net

    def at(point):
        return view.mapFromScene(QPointF(*point))

    def double_click(point):
        for send in (QTest.mouseClick, QTest.mouseDClick, QTest.mouseRelease):  # as a real one, and QTest would hold the button down for the next check
            send(view.viewport(), Qt.MouseButton.LeftButton, pos=at(point))
        app.processEvents()

    def drag(start, *places, drop=True):
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=at(start))
        for place in places:
            QTest.mouseMove(view.viewport(), at(place), 10)
        if drop:
            QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=at(places[-1]))
        app.processEvents()

    def pin(part, name):
        return scene._terminal_point((part, name))

    def whole():
        """Every wire ends where its joint and its pins are."""
        for uid, ends in scene.wire_signatures.items():
            route = scene._routes[uid]
            assert (route[0], route[-1]) == tuple(map(scene._terminal_point, ends)), (uid, ends, route)

    try:
        first, second, third = (window._add_part("resistor", QPointF(*place)) for place in ((560, 100), (860, 100), (700, 260)))
        line = scene.wire((first, "2"), (second, "1"))
        (left, y), (right, _) = pin(first, "2"), pin(second, "1")
        assert scene._routes[line] == [(left, y), (right, y)]
        view.frame_board()
        app.processEvents()
        where, before = (left + 60, y), scene.engine_wires()

        double_click(where)
        assert scene._wire_start == TracePoint(line, where) and scene._temp_wire is not None and scene.engine_wires() == before
        QTest.keyClick(view, Qt.Key.Key_Escape)
        assert scene._wire_start is None and not scene._junctions and line in scene.wire_items, "Escape leaves a joint behind"
        double_click(where)
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=at(pin(third, "1")))
        app.processEvents()
        (joint, point), = scene._junctions.items()
        assert point == where and nets[first, "2"] == nets[second, "1"] == nets[third, "1"]
        whole()

        # The wire stays the line it was, however far off the pointer is, and the branch follows.
        wired = scene.engine_wires()
        drag(where, (left + 90, y - 30), (left + 121, y - 40))
        assert scene._junctions[joint] == (left + 120, y), scene._junctions
        ways = [scene._routes[uid] for uid, ends in scene.wire_signatures.items() if {*ends} & {(first, "2"), (second, "1")}]
        assert sorted(point for way in ways for point in way) == [(left, y), (left + 120, y), (left + 120, y), (right, y)], ways
        assert scene.engine_wires() == wired and nets[first, "2"] == nets[third, "1"]
        whole()
        for beyond, stop in (((left - 200, y), left), ((right + 300, y), right)):
            drag(scene._junctions[joint], (left + 100, y), beyond)
            assert 0 < abs(scene._junctions[joint][0] - stop) <= PITCH, "a joint stops before the pin"
            whole()
        drag(scene._junctions[joint], (left + 100, y), (left + 80, y))
        QTest.qWait(300)
        window._undo_edit()
        assert window.scene._junctions[joint] != (left + 80, y), "undo takes a slide back"
        window._redo_edit()
        scene, view = window.scene, window.view
        saved = window._circuit_snapshot()
        kept = scene._junctions[joint]
        drag(kept, (left + 100, y), (left + 140, y), drop=False)
        assert scene._junctions[joint] != kept
        QTest.keyClick(view, Qt.Key.Key_Escape)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=at((left + 140, y)))
        assert window._circuit_snapshot() == saved, "Escape puts the joint back"

        # A second branch from the same joint, by dragging away from a double-click.
        fourth = window._add_part("resistor", QPointF(700, -60))
        app.processEvents()
        double_click(kept)
        assert scene._wire_start == joint
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=at(pin(fourth, "1")))
        app.processEvents()
        assert len(scene._junctions) == 1 and nets[fourth, "1"] == nets[third, "1"]
        drag(kept, (left + 100, y), (left + 130, y))
        assert scene._junctions[joint] == (left + 130, y)
        whole()

        # Around a corner that somebody placed.
        far = window._add_part("resistor", QPointF(860, 400))
        bent = scene.wire((second, "2"), (far, "2"), waypoints=((1000, y), (1000, 410)))
        route = scene._routes[bent]
        view.frame_board()
        app.processEvents()
        double_click((1000, y + 60))
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=at(pin(third, "2")))
        app.processEvents()
        corner = next(end for end in scene._junctions if end != joint)
        drag(scene._junctions[corner], (1000, y + 40), (960, y))
        x, height = scene._junctions[corner]
        assert height == y and x < 1000, scene._junctions
        assert segment_at(route, (x, height)) is not None
        whole()
        scene.set_editable(False)
        kept = dict(scene._junctions)
        drag(kept[corner], (980, y), (970, y))
        double_click((left + 20, y))
        assert scene._junctions == kept and scene._wire_start is None
    finally:
        close_fixture(window)


def check_board_controls(app) -> None:
    """Every board's USB plug and reset button take a click, also a quick second one and also on a breadboard."""
    window = ghost_window()
    try:
        for key in ("uno", *ESP_BOARDS):
            project = new_project(board_key=key)
            window._replace_project(project)
            scene, view, board = window.scene, window.view, window.scene.board
            scene.add_part(create_part("breadboard", "bench"), board.sceneBoundingRect().topLeft())
            view.frame_board()
            view.ensureVisible(board)
            app.processEvents()
            button = board.mapRectToScene(board.reset_button_rect())
            assert not button.intersects(board.mapRectToScene(board._usb_socket)), key
            assert all(not button.contains(board.mapToScene(pad.pos)) for pad in board.pads()), key
            # It lies on the drawn button: light metal around a cap, which the board itself is not.
            image = QImage((board.boundingRect().size() * 4).toSize(), QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.white)
            with QPainter(image) as painter:
                painter.scale(4, 4)
                painter.translate(-board.boundingRect().topLeft())
                board.paint(painter, None)
            shown, body = lambda x, y: image.pixelColor(((QPointF(x, y) - board.boundingRect().topLeft()) * 4).toPoint()), board.reset_button_rect()
            corners = [shown(x, y) for x in (body.left() + 2.5, body.right() - 2.5) for y in (body.top() + 2.5, body.bottom() - 2.5)]
            assert all(color.lightness() > 110 and color.hslSaturation() < 60 for color in corners), (key, [color.name() for color in corners])

            spots = {name: view.mapFromScene(rect.center()) for name, rect in (
                ("reset", button), ("usb", board.mapRectToScene(board._usb_socket)))}
            seen = []
            scene.board_reset.connect(lambda uid, down: seen.append((uid, down)))
            QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=spots["reset"])
            assert board.reset_pressed and seen == [(MCU, True)], (key, seen)
            assert (MCU in window.engine.esp_held) == (key != "uno")
            QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=spots["reset"])
            assert not board.reset_pressed and seen == [(MCU, True), (MCU, False)] and not window.engine.esp_held
            plugged = board.usb_enabled
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=spots["usb"])
            assert board.usb_enabled != plugged, key
            with patch.object(window, "_select_board") as opened:  # the second of two quick clicks arrives as a double-click
                QTest.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=spots["usb"])
            assert board.usb_enabled == plugged and not opened.called, key

        window._replace_project(new_project(board_key="microbit"))
        scene, view, board, seen = window.scene, window.view, window.scene.board, []
        scene.board_button.connect(lambda uid, name, down: seen.append((name, down)))
        view.frame_board()
        app.processEvents()
        spot = view.mapFromScene(board.mapRectToScene(board.buttons["B"]).center())
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=spot)
        assert not seen, "While stopped, a click there takes hold of the board"
        scene.set_editable(False)
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=spot)
        assert seen == [("B", True)] and board.held_buttons == {"B"}, seen
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=spot)
        assert seen == [("B", True), ("B", False)] and not board.held_buttons, seen
        for held in ({"B"}, set()):
            app.sendEvent(view.viewport(), QContextMenuEvent(QContextMenuEvent.Reason.Mouse, spot, view.viewport().mapToGlobal(spot)))
            assert board.held_buttons == held, "A right-click keeps it down, and the next one lets it go"
        scene.set_editable(True)
    finally:
        close_fixture(window)


def check_rounded_junction(app) -> None:
    window = ghost_window()
    scene, view = window.scene, window.view
    try:
        left, down, up = [window._add_part("resistor") for _ in range(3)]
        for part, position, angle in ((left, (530, 150), 0), (down, (690, 200), 90), (up, (690, 60), 90)):
            item = scene.part_items[part]
            item.setPos(*position)
            item.setRotation(angle)
        view.centerOn(615, 180)
        start, finish, branch = (left, "2"), (down, "1"), (up, "2")
        elbow = (720, 160)
        curve = QPointF(718.75, 161.25)
        uid = scene.wire(start, finish, waypoints=[elbow])
        original = scene._routes[uid]

        def has_curve(wire):
            path = wire._path
            return any(path.elementAt(i).isCurveTo() for i in range(path.elementCount()))

        def click(point):
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(point))
            app.processEvents()

        assert has_curve(scene.wire_items[uid])
        assert scene._target_at(curve) == TracePoint(uid, elbow)
        click(curve)
        assert scene._wire_start is None
        click(QPointF(*scene._terminal_point(branch)))
        click(curve)
        (joint,) = scene._junctions
        assert scene._junctions[joint] == elbow
        assert sum(len(wire._junctions) for wire in scene.wire_items.values()) == 1
        assert not any(has_curve(wire) for wire in scene.wire_items.values())
        net = window.engine.hub.term_net
        assert net[start] == net[finish] == net[branch]

        click_point = QPointF(720, 120)
        nearby = window._add_part("resistor", QPointF(660, 95))
        assert isinstance(scene._target_at(click_point), TracePoint)
        click(click_point)
        QTest.keyClick(view, Qt.Key.Key_Delete)
        app.processEvents()
        assert not scene._junctions and len(scene.wire_items) == 1
        assert net[start] == net[finish] != net[branch]
        (restored,) = scene.wire_items.values()
        assert scene._manual_routes[restored.uid] == original
        assert has_curve(restored)
        wire_menu_action(view, curve, "Branch from here")
        assert scene._wire_start == TracePoint(restored.uid, elbow)
    finally:
        close_fixture(window)


def check_rail_colors() -> None:
    window = ghost_window()
    scene = window.scene
    try:
        breadboard = window._add_part("breadboard")
        servo = window._add_part("servo")
        for rail, hole, color in (("5V", "T+", POWER_WIRE_COLOR), ("3V3", "B+", POWER_WIRE_COLOR),
                                  ("VIN", "B-", POWER_WIRE_COLOR), ("GND1", "T-", "black")):
            resistor = window._add_part("resistor")
            first = scene.wire((MCU, rail), (breadboard, f"{hole}1"))
            second = scene.wire((breadboard, f"{hole}10"), (resistor, "1"))
            assert all(scene.wire_items[uid].trace_color() == QColor(color) for uid in (first, second))
        for terminal, color in (("VCC", POWER_WIRE_COLOR), ("GND", "black")):
            resistor = window._add_part("resistor")
            uid = scene.wire((servo, terminal), (resistor, "1"))
            assert scene.wire_items[uid].trace_color() == QColor(color)
        signal = scene.wire((MCU, "13"), (servo, "SIG"))
        wire = scene.wire_items[signal]
        color = wire.trace_color()
        for level, duty in ((0, None), (1, None), (1, .5)):
            window.engine.hub.mcu_update(13, mode="out", level=level, duty=duty, freq=500)
            scene.refresh_wires(window.engine.hub)
            assert wire.trace_color() == color
        wire.color_override = QColor("#a275bd")
        scene.refresh_wires(window.engine.hub, .1)
        assert wire.trace_color() == QColor("#a275bd")
    finally:
        close_fixture(window)


def check_manual_routing(app) -> None:
    window = ghost_window()
    view, scene = window.view, window.scene

    def drag(button, start, end):
        QTest.mousePress(view.viewport(), button, pos=start)
        QTest.mouseMove(view.viewport(), end, 20)
        QTest.mouseRelease(view.viewport(), button, pos=end)
        app.processEvents()

    def click(point):
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(point))
        app.processEvents()

    try:
        pointer = QPoint(370, 300)
        original = view.mapToScene(pointer)
        pan = QPoint(84, 56)
        drag(Qt.MouseButton.MiddleButton, pointer, pointer + pan)
        assert (view.mapToScene(pointer) - original + QPointF(pan)).manhattanLength() < 4
        drag(Qt.MouseButton.MiddleButton, pointer, pointer - pan)

        led = window._add_part("led")
        item = scene.part_items[led]
        item.setPos(600, 250)
        waypoint = QPointF(490, 210)
        click(scene.board.pad_scene_pos(13))
        click(waypoint)
        assert scene._waypoints and not scene.wire_items
        QTest.keyClick(view, Qt.Key.Key_Escape)
        assert scene._wire_start is None and not scene._waypoints and not scene.wire_items

        click(scene.board.pad_scene_pos(13))
        click(waypoint)
        click(QPointF(535, 242))
        waypoints = tuple(scene._waypoints)
        assert len(waypoints) == 2
        click(item.mapToScene(item.pad_named("A").pos))
        uid, route = next(iter(scene._routes.items()))
        assert all(segment_at(route, point) is not None for point in waypoints)
        assert uid in scene._manual_routes and scene.wire_items[uid].isSelected()
        assert any(ax != bx and ay != by for (ax, ay), (bx, by) in zip(route, route[1:]))
        ends = scene.wire_signatures[uid]
        bend = view.mapFromScene(QPointF(*waypoints[0]))
        drag(Qt.MouseButton.LeftButton, bend, bend + QPoint(20, -35))
        after = scene._routes[uid]
        assert after[1] == (waypoints[0][0] + 20, waypoints[0][1] - 35)
        point = view.mapFromScene((QPointF(*after[1]) + QPointF(*after[2])) / 2)
        drag(Qt.MouseButton.LeftButton, point, point + QPoint(35, 10))
        edited = scene._routes[uid]
        assert len(edited) == len(after) + 1 and edited[0] == route[0] and edited[-1] == route[-1], (after, edited)
        assert scene._wire_start is None and scene._temp_wire is None
        assert scene.wire_signatures[uid] == ends
        assert window.engine.hub.term_net[(MCU, 13)] == window.engine.hub.term_net[(led, "A")]

        resistor = window._add_part("resistor", QPointF(640, 320))
        diagonal = (QPointF(*edited[1]) + QPointF(*edited[2])) / 2
        trace = scene._trace_at(diagonal)
        assert trace is not None and segment_at(edited, trace.point) is not None
        scene._connect((resistor, "1"), scene._snap_trace(trace), free=True)
        assert len(scene._junctions) == 1
        saved = schematic.circuit_snapshot(scene)
        assert schematic.circuit_snapshot(schematic.restore_circuit(saved)) == saved
    finally:
        close_fixture(window)


def check_terminal_hover(app) -> None:
    """The box around a pin shows wherever a press would wire that pin, also while a wire is drawn."""
    scene = CircuitScene(board_key=None)
    turns = [(angle, mirrored) for angle in (0, 90, 180, 270) for mirrored in (False, True)]
    for kind in CATALOG:
        for angle, mirrored in turns:
            scene.add_part(create_part(kind, "p"), QPointF(400, 300), angle, mirrored)
            item = scene.part_items["p"]
            for pad in item.pads()[::1 + len(item.pads()) // 30]:  # a breadboard has hundreds of the same hole
                for offset in (QPointF(), QPointF(2, 0), QPointF(0, -2)):  # pins are 5 apart or more
                    scene.show_pin(item.mapToScene(pad.pos) + offset)
                    assert scene._hover_pin == (item, pad), (kind, angle, mirrored, pad.name)
            scene.remove_part("p")
            assert scene._hover_pin is None
    for key in ("uno", *ESP_BOARDS):
        scene = CircuitScene(board_key=key)
        for pad in scene.board.pads():
            scene.show_pin(scene.board.mapToScene(pad.pos))
            assert scene._hover_pin == (scene.board, pad), (key, pad.name)

    window = ghost_window()
    view, scene = window.view, window.scene
    try:
        def point_at(item, pad, offset=QPointF()):
            view.centerOn(item.mapToScene(pad.pos))
            point = view.mapFromScene(item.mapToScene(pad.pos + offset))
            QTest.mouseMove(view.viewport(), point + QPoint(60, 60))
            QTest.mouseMove(view.viewport(), point)
            return point

        def box(item, pad):
            """The pixels that the box and the pin's name change on the screen."""
            view.viewport().repaint()
            shown = view.viewport().grab().toImage()
            scene.show_pin(None)
            plain = view.viewport().grab().toImage()
            scene.show_pin(item.mapToScene(pad.pos))
            center = view.mapFromScene(item.mapToScene(pad.pos))
            return sum(shown.pixel(center.x() + x, center.y() + y) != plain.pixel(center.x() + x, center.y() + y)
                       for x in range(-18, 19) for y in range(-18, 19))

        servo, led, breadboard = (scene.part_items[window._add_part(kind)]
                                  for kind in ("servo", "led", "breadboard-tiny"))
        for item, name, offset in ((servo, "SIG", QPointF(14, 0)), (led, "A", QPointF(0, -10))):
            point_at(item, item.pad_named(name), offset)
            assert scene._hover_pin == (item, item.pad_named(name))
            QTest.mouseMove(view.viewport(), QPoint(5, 5))
            assert scene._hover_pin is None
        breadboard.setPos(QPointF(900, 500))
        hole = breadboard.pads()[20]
        led.setPos(led.pos() + breadboard.mapToScene(hole.pos) - led.mapToScene(led.wire_body().bottomLeft() - QPointF(12, -12)))
        for scale in (.4, 1, 3):
            view.resetTransform()
            view.scale(scale, scale)
            for item, pad in ((servo, servo.pad_named("SIG")), (scene.board, scene.board.pad_named(13)),
                              (breadboard, hole)):
                point = point_at(item, pad)
                assert scene._hover_pin == (item, pad), (scale, pad.name)
                assert box(item, pad) > 20, (scale, pad.name)
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point_at(scene.board, scene.board.pad_named(13)))
            point = point_at(breadboard, hole)
            assert scene._wire_start == (MCU, "13") and scene._hover_pin == (breadboard, hole)
            assert box(breadboard, hole) > 20, scale
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            assert list(scene.wire_signatures.values()) == [((MCU, "13"), (breadboard.part.id, hole.name))]
            scene._delete_wires(list(scene.wire_items))
        app.sendEvent(view.viewport(), QEvent(QEvent.Type.Leave))
        assert scene._hover_pin is None
    finally:
        close_fixture(window)


def check_bare_map(app) -> None:
    """The map shows parts and wires only: no names and no readings. A chosen part gets an outline."""
    window = ghost_window()
    scene, view, texts = window.scene, window.view, []

    class TextPainter(QPainter):
        def drawText(self, *args):
            texts.append(args[-1])
            return super().drawText(*args)

    try:
        for number, kind in enumerate(CATALOG):
            scene.add_part(create_part(kind, kind), QPointF(400 + 400 * (number % 8), 700 + 300 * (number // 8)))
        window._play_btn.click()
        settle(window)
        image = QImage(400, 400, QImage.Format.Format_ARGB32)
        for item in (*scene.boards.values(), *scene.part_items.values()):
            name = item.name if isinstance(item, BoardItem) else item.part.LABEL
            image.fill(Qt.GlobalColor.transparent)
            painter = TextPainter(image)
            item.paint(painter, QStyleOptionGraphicsItem())
            painter.end()
            assert name not in texts or not isinstance(item, BoardItem) and item.part.ONLY_WORDS, name
        window._stop_btn.click()
        servo = scene.part_items["servo"]
        scene.clearSelection()
        view.centerOn(servo)
        app.processEvents()
        place = view.mapFromScene(servo.mapRectToScene(servo.wire_body().adjusted(-4, -4, 4, 4))).boundingRect().translated(view.viewport().pos())
        plain = view.grab(place).toImage()
        servo.setSelected(True)
        app.processEvents()
        chosen = view.grab(place).toImage()
        accent = QColor(theme.accent())

        def close(color):  # its edges are smooth
            return max(abs(color.red() - accent.red()), abs(color.green() - accent.green()), abs(color.blue() - accent.blue())) < 60
        lines = [sum(close(picture.pixelColor(x, y)) for x in range(picture.width()) for y in range(picture.height()))
                 for picture in (plain, chosen)]
        assert lines[1] > lines[0] + 60, lines
    finally:
        close_fixture(window)


def check_whole_wires() -> None:
    """Whatever is done to a circuit, a drawn wire is one line from pin to pin, and nothing else looks like one."""
    def picture(scene):
        image = QImage(500, 400, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        with QPainter(image) as painter:
            scene.render(painter, QRectF(image.rect()), QRectF(60, 20, 500, 400))
        return image

    scene = CircuitScene()
    scene.add_part(create_part("led", "led1"), QPointF(700, 300))
    before = picture(scene)
    for free in (True, False):
        uid = scene.wire((MCU, "13"), ("led1", "A"), free=free)
        scene.refresh_wires(PinHub({}))
        assert picture(scene) != before
        scene.wire_items[uid].hide()
        assert picture(scene) == before, "A board drew a piece of the wire by itself"
        scene._delete_wires([uid])

    kinds = ("led", "resistor", "button", "rgbled", "breadboard-tiny", "ic-74hc08", "servo")
    for seed in range(12):
        chance = random.Random(seed)
        scene = CircuitScene(board_key=chance.choice(("uno", "esp32")))
        for step in range(45):
            ends = [(MCU, pad.name) for pad in scene.board.pads()]
            ends += [(pid, pad.name) for pid, item in scene.part_items.items() for pad in item.pads()]
            action = chance.choice(("add", "wire", "wire", "wire", "branch", "branch", "move", "turn", "bend",
                                    "drop", "cut", "reopen"))
            part = chance.choice(list(scene.part_items)) if scene.part_items else None
            wire = chance.choice(list(scene.wire_items)) if scene.wire_items else None
            point = QPointF(chance.randrange(0, 1400, 10), chance.randrange(0, 900, 10))
            if action == "add" and len(scene.part_items) < 9:
                kind = chance.choice(kinds)
                turns = (0, 90, 180, 270) if kind.startswith("breadboard") else range(0, 360, 45)
                scene.add_part(create_part(kind, f"p{step}"), point, chance.choice(turns), chance.random() < .5)
            elif action == "wire":
                scene.wire(*chance.sample(ends, 2), free=chance.random() < .5,
                           waypoints=[point.toTuple()] if chance.random() < .3 else ())
            elif action == "branch" and wire:
                route = scene._routes[wire]
                (ax, ay), (bx, by) = chance.choice(list(zip(route, route[1:])))
                trace = scene._snap_trace(TracePoint(wire, ((ax + bx) / 2, (ay + by) / 2)))
                scene._connect(chance.choice(ends), trace, free=chance.random() < .5)
            elif action == "move" and part:
                scene.part_items[part].setPos(point)
            elif action == "move":
                scene.board.setPos(point)
            elif action == "turn" and part:
                scene._rotate_part(scene.part_items[part], scene.part_items[part].TURN)
                scene.part_items[part].set_mirrored(chance.random() < .5)
            elif action == "bend" and wire:
                route = scene._routes[wire]
                moved = move_segment(route, chance.randrange(len(route) - 1), chance.choice((-30, 20)),
                                     chance.choice((-20, 40)))
                scene._manual_routes[wire] = moved
                scene._route_wires({**scene._routes, wire: moved})
            elif action == "drop" and part:
                scene.remove_part(part)
            elif action == "cut" and wire:
                scene._delete_wires([wire])
            elif action == "reopen":
                scene._route_wires()
                scene = schematic.restore_circuit(schematic.circuit_snapshot(scene))
            if scene._route_timer.isActive():
                scene._route_scheduled()
            where = seed, step, action
            assert set(scene.wire_items) == set(scene.wire_signatures) == set(scene._routes), where
            joints = [end for ends in scene.wire_signatures.values() for end in ends if end[0] == JUNCTION]
            assert set(joints) == set(scene._junctions), where
            assert all(joints.count(joint) > 2 for joint in scene._junctions), (where, "a wire ends in nothing")
            for uid, ends in scene.wire_signatures.items():
                path, route = scene.wire_items[uid]._path, scene._routes[uid]
                assert (route[0], route[-1]) == tuple(map(scene._terminal_point, ends)), where
                assert path.pointAtPercent(0) == QPointF(*route[0]), where
                assert path.currentPosition() == QPointF(*route[-1]), where
                assert not any(path.elementAt(index).isMoveTo() for index in range(1, path.elementCount())), where


def check_every_part_is_kept() -> None:
    """Each kind of part comes back from a file as it was, and a value that is out of its limits does not."""
    scene = CircuitScene()
    for row, kind in enumerate(CATALOG):
        part = create_part(kind, f"part{row}")
        for name, prop in part.prop_defs().items():
            part.set_prop(name, {"choice": (prop.choices or [None])[-1], "bool": not prop.default, "str": "Text é", "note": "Text é\nand more", "folder": "Text é",
                                 "data": "8x4 iVBORw0KGgo=" if kind == "image" else "pen #112233 4 20 20 60 50"}.get(
                prop.ptype, prop.maximum))
        scene.add_part(part, QPointF(0, 400 * row))
    state = schematic.circuit_snapshot(scene)
    assert schematic.circuit_snapshot(schematic.restore_circuit(state)) == state
    names = json.dumps(state)
    assert "Text" in names and len(state["parts"]) == len(CATALOG)
    for old, new in (('"Text \\u00e9"', "5"), ('"Text \\u00e9"', json.dumps("x" * 300)), ('"channel": 13', '"channel": 14')):
        assert old in names, old
        try:
            schematic.restore_circuit(json.loads(names.replace(old, new)))
        except ValueError:
            continue
        raise AssertionError(new)


def check_schematic_file(app) -> None:
    window = ghost_window()
    try:
        scene = window.scene
        scene.board.setPos(100, 90)
        servo = window._add_part("servo")
        resistor = window._add_part("resistor")
        scene.part_items[servo].setPos(680, 280)
        scene.part_items[resistor].part.set_prop("ohms", 470)
        trace = scene.wire((MCU, "9"), (servo, "SIG"), waypoints=[(490, 30), (650, 30)])
        scene.wire_items[trace].color_override = QColor("#8844cc")
        scene._connect((resistor, "1"), scene._snap_trace(TracePoint(trace, (600, 30))))
        assert scene._junctions and scene._manual_routes
        editor = window.sketch_panel.editor
        editor.insertPlainText("// Saved sketch\n")
        with TemporaryDirectory() as folder:
            project = Path(folder) / "Saved"
            path, source = project / "Saved.mcusim", project / "sketches" / "Arduino-UNO-R3" / "Arduino-UNO-R3.ino"
            with patch.object(SaveProject, "ask", return_value=(folder, "Saved")) as asked:
                QTest.keyClick(editor, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
                app.processEvents()
                assert asked.call_count == 1 and window._folder.circuit == path
                assert source.read_text(encoding="utf-8") == editor.toPlainText() and window.sketch_panel.editor is editor

                editor.appendPlainText("// Updated in place")
                window._save_schematic_action.trigger()
                assert asked.call_count == 1, "Save asks for a place once"
            assert source.read_text(encoding="utf-8") == editor.toPlainText() and not window._unsaved()
            linked = json.loads(path.read_text(encoding="utf-8"))
            assert linked["version"] == 5 and linked["sketches"] == {MCU: {"folder": "Arduino-UNO-R3"}}
            expected = window._circuit_snapshot()
            legacy = schematic.snapshot(scene, window.sketch_panel.current_sketch())
            separate = schematic.snapshot(scene, window.sketch_panel.current_sketch())
            row = next(part for part in legacy["parts"] if part["id"] == servo)
            row["props"].update(min_angle=25, max_angle=150)
            old_path = Path(folder) / "OldServo.mcusim"
            old_path.write_text(json.dumps(legacy), encoding="utf-8")
            restored, sketch = schematic.load(old_path)
            assert schematic.snapshot(restored, sketch) == separate

            editor.setPlainText("changed")
            window._delete_part(servo)
            damaged = Path(folder) / "Damaged.mcusim"
            damaged.write_text(path.read_text(encoding="utf-8").replace('"SIG"', '"missing"'), encoding="utf-8")
            with patch.object(QMessageBox, "warning") as warning:
                window._open_project(damaged)
                assert warning.called and window.scene is scene and editor.toPlainText() == "changed"

            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
                window._open_project(path)
                assert window.scene is scene
            window._project_btn.click()
            picker = window._project_picker
            picker._open_path_edit.setText(str(source))
            with patch.object(picker, "_choose_project_window", return_value=False):  # This window
                picker._open_existing()
            QTest.qWait(30)
            assert window.scene is scene and editor.toPlainText() == "changed", "Reopening the open sketch keeps edits"
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
                window._open_project(path)
                QTest.qWait(30)
            assert window._circuit_snapshot() == expected
            assert window.engine.hub.term_net[(MCU, 9)] == window.engine.hub.term_net[(resistor, "1")]
            editor = window.sketch_panel.editor
            editor.appendPlainText("// Updated after reopening")
            window.activateWindow()
            editor.setFocus()
            app.processEvents()
            QTest.keyClick(editor, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
            app.processEvents()
            assert source.read_text(encoding="utf-8") == editor.toPlainText()
    finally:
        close_fixture(window)


def check_schematic_view(app) -> None:
    window = ghost_window()
    try:
        scene = window.scene
        servo = window._add_part("servo", QPointF(560, 90))
        led = window._add_part("led", QPointF(560, 250))
        resistor = window._add_part("resistor", QPointF(660, 220))
        breadboard = window._add_part("breadboard", QPointF(690, 340))
        scene.wire((MCU, "ICSP4"), (breadboard, "A1"))
        scene.wire((breadboard, "B1"), (servo, "SIG"))
        scene.wire((MCU, "ICSP2"), (servo, "VCC"))
        scene.wire((MCU, "ICSP6"), (servo, "GND"))
        scene.wire((MCU, "GND1"), (led, "K"))
        scene.wire((resistor, "2"), (led, "A"))
        window._canvas_tabs.setCurrentWidget(window._schematic_tab)
        app.processEvents()
        diagram = window._schematic_canvas.viewport.scene
        assert len(diagram.symbols) == 4 and len(diagram.nets) == 4
        assert {symbol.kind for symbol in diagram.symbols} >= {"servo", "resistor"}
        assert (resistor, "1") not in diagram.pin_nets
        assert diagram.pin_nets[(resistor, "2")] == diagram.pin_nets[(led, "A")]
        assert diagram.pin_nets[(MCU, "ICSP4")] == diagram.pin_nets[(servo, "SIG")]
        assert diagram.pin_nets[(MCU, "ICSP2")] == diagram.pin_nets[(servo, "VCC")]
        assert (MCU, 11) not in diagram.pin_nets and (MCU, "5V") not in diagram.pin_nets
        assert diagram.pin_nets[(MCU, "ICSP6")] == diagram.pin_nets[(servo, "GND")] == diagram.pin_nets[(led, "K")]
        assert diagram.pin_nets[(MCU, "GND")] == diagram.pin_nets[(MCU, "ICSP6")]
        board = diagram.symbols[0].rect
        left = {key for (owner, key), ((x, _), _) in diagram.pins.items() if owner == MCU and x < board.left()}
        right = {key for (owner, key), ((x, _), _) in diagram.pins.items() if owner == MCU and x > board.right()}
        assert left == {"VIN", "5V", "3V3", "RES", "GND", *(f"ICSP{number}" for number in range(1, 7))}
        assert right == {*range(20)}
        assert diagram.pins[(MCU, "RES")][1] == "RESET"
        assert diagram.grounds or diagram.marks
        viewport = window._schematic_canvas.viewport
        with patch("gui.schematic_view._symbol_svg", wraps=_symbol_svg) as renderers:
            image = viewport.grab().toImage()
        center = (viewport.view_transform().map(board.center()) * image.devicePixelRatio()).toPoint()
        fill = image.pixelColor(center)
        assert fill == QColor(viewport.colors["shade"]), fill.name()
        assert {"Resistor-IEEE-Standard", "Diode-COM-LED", "Ground-COM-General"} <= {
            call.args[0] for call in renderers.call_args_list
        }
        assert all(_symbol_svg(*call.args) is not None for call in renderers.call_args_list)
        window._canvas_tabs.setCurrentWidget(window.view)
        scene.wire((MCU, "ICSP3"), (resistor, "1"))
        shift = window._add_part("ic-74hc595")
        assert scene.wire((MCU, "10"), (shift, "11"))
        assert scene.wire((MCU, "ICSP4"), (shift, "14"))
        assert scene.wire((MCU, "11"), (shift, "14"))
        window._canvas_tabs.setCurrentWidget(window._schematic_tab)
        viewport = window._schematic_canvas.viewport
        diagram = viewport.scene
        assert len(diagram.nets) == 6
        symbol = next(symbol for symbol in diagram.symbols if symbol.kind == "ic-74hc595")
        assert symbol.rect.height() < 140 and symbol.rect.width() < 140
        x_left, y_top = diagram.pins[(shift, "1")][0]
        x_right, y_vcc = diagram.pins[(shift, "VCC")][0]
        assert x_left < symbol.rect.left() < symbol.rect.right() < x_right and y_top == y_vcc
        assert diagram.pins[(shift, "GND")][0][1] == diagram.pins[(shift, "9")][0][1] > y_top
        assert diagram.pin_nets[(resistor, "1")] == diagram.pin_nets[(MCU, "ICSP3")]
        board = diagram.symbols[0].rect
        assert diagram.pins[(led, "A")][0][0] < diagram.pins[(resistor, "2")][0][0] < board.left(), "Its ICSP pins are on the left"
        assert diagram.pin_nets[(MCU, 11)] == diagram.pin_nets[(MCU, "ICSP4")]
        for a, b in combinations(diagram.segments, 2):
            if a.net == b.net:
                continue
            for axis in (0, 1):
                if a.start[axis] == a.end[axis] == b.start[axis] == b.end[axis]:
                    lo, hi = sorted((a.start[1 - axis], a.end[1 - axis]))
                    other_lo, other_hi = sorted((b.start[1 - axis], b.end[1 - axis]))
                    assert min(hi, other_hi) <= max(lo, other_lo) + 1e-6, (a, b)

        anchor = QPointF(120, 155)
        scale = viewport.view_transform()
        schematic_point = scale.inverted()[0].map(anchor)
        wheel = QWheelEvent(anchor, QPointF(viewport.mapToGlobal(anchor.toPoint())), QPoint(), QPoint(0, 120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        app.sendEvent(viewport, wheel)
        assert wheel.isAccepted() and viewport.view_transform().m11() > scale.m11()
        assert (viewport.view_transform().map(schematic_point) - anchor).manhattanLength() < 1e-6
    finally:
        close_fixture(window)


def check_supply_controls(app) -> None:
    window = ghost_window()
    try:
        scene, view = window.scene, window.view
        pid = window._add_part("dc-supply", QPointF(570, 110))
        item = scene.part_items[pid]
        part = item.part
        other = scene.part_items[window._add_part("ac-supply", QPointF(570, 500))]
        for _, _, _, _, row in other.KNOBS:
            control = other.control_at(other._panel_point(other.KNOB_X, row))
            for steps, change in ((1, .1), (3, .1), (-1, -.1)):  # a fast wheel moves one step, too
                before = other.part.props[control]
                assert scene.scroll_supply_dial(other.mapToScene(other._panel_point(other.KNOB_X, row)), steps)
                assert other.part.props[control] == round(before + change, 3), (control, before, other.part.props[control])
        scene.remove_part(other.part.id)
        window._set_usb_enabled(MCU, False)
        supply_wire = scene.wire((pid, "V+"), (MCU, "VIN"))
        assert supply_wire
        assert scene.wire((pid, "GND"), (MCU, "GND1"))
        app.processEvents()
        view.ensureVisible(item)
        viewport = view.viewport()
        button = Qt.MouseButton.LeftButton
        mod = Qt.KeyboardModifier.NoModifier

        def point(x, y):
            return view.mapFromScene(item.mapToScene(item._panel_point(x, y)))

        def rim(row, angle):
            return point(486 + 42 * cos(radians(angle)), row + 42 * sin(radians(angle)))

        def scroll(row, delta):
            dial = point(486, row)
            wheel = QWheelEvent(QPointF(dial), QPointF(viewport.mapToGlobal(dial)), QPoint(), QPoint(0, delta),
                                Qt.MouseButton.NoButton, mod, Qt.ScrollPhase.NoScrollPhase, False)
            app.sendEvent(viewport, wheel)
            assert wheel.isAccepted()

        class ReadoutPainter(QPainter):
            def drawText(self, rect, flags, text):
                self.readouts.append(text)
                super().drawText(rect, flags, text)

        def readouts():
            image = QImage(150, 152, QImage.Format.Format_RGB32)
            with ReadoutPainter(image) as painter:
                painter.readouts = []
                item.draw_body(painter, item.wire_body())
                return painter.readouts

        with TemporaryDirectory() as folder:
            image = Path(folder) / "Loop.bin"
            image.write_bytes(b"\xff\xcf")
            assert window._load_firmware(str(image)) and not window.engine.running
            assert window._status_text == "waiting for power"
            status = window.scene.board.power_note
            assert "VIN reads 5 V and needs 7–12 V." in status and "move the lead to 5V" in status
            assert not any("Supply settings" in btn.text() for btn in window.sketch_panel.findChildren(QPushButton))

            focused = []

            def set_vin_voltage():
                dialog = app.activeModalWidget()
                assert isinstance(dialog, PropertyDialog)
                editor = dialog._editors["voltage"][1]
                focused.append(dialog.focusWidget() in (editor, editor.lineEdit()))
                editor.setValue(9.0)
                dialog._apply()

            QTimer.singleShot(65, set_vin_voltage)
            QTest.mouseDClick(viewport, button, mod, point(486, 116))
            QTest.qWait(85)
            assert focused == [True]
            assert window.engine.running and not scene.board.usb_connected
            assert window.scene.board.power_note == "VIN · 9 V"

            wire = scene.wire_items[supply_wire]
            route = scene._routes[supply_wire][:]
            color = wire.trace_color()
            assert wire._flow[0] == "+"
            window._charge_flow_check.click()
            QTest.qWait(45)
            assert wire._flow is None and scene._power_flows == {}
            assert window.engine.running and wire.trace_color() == color and scene._routes[supply_wire] == route
            window._pause_btn.click()
            window._charge_flow_check.click()
            assert not window.engine.running and wire._flow[0] == "+"
            window._play_btn.click()
            assert window.engine.running

            position = item.pos()
            switch = point(120, 580)
            QTest.mouseClick(viewport, button, mod, switch)
            assert not part.props["enabled"] and not window.engine.powered(MCU)
            app.processEvents()
            assert "DC supply wired to VIN is off" in window.scene.board.power_note
            QTest.mouseClick(viewport, button, mod, switch)
            QTest.qWait(50)
            assert part.props["enabled"] and window.engine.running

            dial = point(486, 116)
            QTest.mousePress(viewport, button, mod, dial)
            assert item.adjusting == "voltage"
            QTest.mouseMove(viewport, dial - QPoint(0, 10), 15)
            QTest.mouseRelease(viewport, button, mod, dial - QPoint(0, 10))
            assert scene._supply_drag is None and item.adjusting == "voltage" and part.props["voltage"] == 10.0
            assert item.pos() == position and window.engine.running

            scale = view.transform().m11()
            for row, key in ((116, "voltage"), (274, "current_limit"), (432, "power_limit")):
                before = part.props[key]
                # One notch, a fast wheel and a high-resolution wheel all move exactly one step.
                for deltas, change in (((-120,), -.1), ((-360,), -.2), ((-30, -30, -30, -30), -.3), ((120,), -.2)):
                    for delta in deltas:
                        scroll(row, delta)
                    assert part.props[key] == round(before + change, 3), (key, part.props[key])
                assert item.adjusting == key
                assert view.transform().m11() == scale

            window._set_supply_control(pid, "current_limit", 5)
            click = rim(274, 150)
            QTest.mousePress(viewport, button, mod, click)
            last = part.props["current_limit"]
            for angle in (175, 200, 215):
                QTest.mouseMove(viewport, rim(274, angle), 15)
                assert part.props["current_limit"] > last
                last = part.props["current_limit"]
            QTest.mouseMove(viewport, rim(274, 190), 15)
            QTest.mouseRelease(viewport, button, mod, rim(274, 190))
            assert 5 < part.props["current_limit"] < last
            before = part.props["current_limit"]
            for _ in range(4):
                scroll(274, -30)
            assert abs(part.props["current_limit"] - (before - .1)) < 1e-6

            window._set_supply_control(pid, "power_limit", 295)
            QTest.mousePress(viewport, button, mod, rim(432, 195))
            QTest.mouseMove(viewport, rim(432, 240), 15)
            assert part.props["power_limit"] == 300
            QTest.mouseMove(viewport, rim(432, 230), 15)
            QTest.mouseRelease(viewport, button, mod, rim(432, 230))
            assert part.props["power_limit"] < 300 and item.adjusting == "power_limit"

            actual = part.state()["amps"]
            scroll(274, 120)
            readings = readouts()
            assert item.adjusting == "current_limit"
            assert readings[2] == supply_reading(actual, "A")
            assert readings[3] == f"Limit {supply_reading(part.props['current_limit'], 'A')}"
            QTest.qWait(1350)
            assert item.adjusting is None and window.engine.running and readouts() == readings

            edited = []

            def exact_limit():
                dialog = app.activeModalWidget()
                if not isinstance(dialog, PropertyDialog):
                    edited.append(False)
                    if dialog is not None:
                        dialog.close()
                    return
                editor = dialog._editors["current_limit"][1]
                edited.append(dialog.focusWidget() in (editor, editor.lineEdit()))
                editor.setValue(.123)
                dialog._apply()

            QTimer.singleShot(65, exact_limit)
            QTest.mouseDClick(viewport, button, mod, point(486, 274))
            assert edited == [True] and part.props["current_limit"] == .123 and window.engine.running
            assert item.adjusting == "current_limit"

            window._set_supply_control(pid, "current_limit", 20)
            window._set_supply_control(pid, "voltage", 50)
            QTest.qWait(250)
            assert window.engine.running and scene._stress_badges[MCU].text() == "Burning · Overvoltage"
            assert "can break the board" in window.scene.board.power_note
            for _ in range(25):
                if scene.board.burned:
                    break
                QTest.qWait(100)
            assert scene.board.burned and MCU not in scene._stress_badges
            assert not window.engine.running and window._status_chip.text() == "running · 1 burned out"
            cycles = window.engine.cpu_cycles()
            QTest.qWait(100)
            assert window.engine.cpu_cycles() > cycles and window._frame_timer.isActive()
            window._set_supply_control(pid, "voltage", 9)
            QTest.qWait(70)
            assert not window.engine.running and scene.board.burned and window._reset_btn.isEnabled()
            window._reset_btn.click()
            assert window.engine.running and not scene.board.burned
            QTest.qWait(80)
            assert window._status_chip.text() == "running"
            window._set_supply_control(pid, "current_limit", .123)

            window._stop_btn.click()
            item.setRotation(90)
            item.set_mirrored(True)
            view.ensureVisible(item)
            QTest.mousePress(viewport, button, mod, rim(274, 175))
            QTest.mouseMove(viewport, rim(274, 220), 15)
            QTest.mouseRelease(viewport, button, mod, rim(274, 220))
            assert part.props["current_limit"] > .123 and item.adjusting == "current_limit"

            saved = schematic.circuit_snapshot(scene)
            restored = schematic.restore_circuit(saved)
            restored_item = restored.part_items[pid]
            assert restored_item.part.props == part.props and restored_item.rotation() == 90 and restored_item.mirrored
            saved["parts"][0]["props"].pop("current_limit")
            saved["parts"][0]["props"].pop("power_limit")
            legacy = schematic.restore_circuit(saved).part_items[pid].part.props
            assert legacy["current_limit"] == 20 and legacy["power_limit"] == 300
    finally:
        close_fixture(window)


def check_project_choices(app) -> None:
    window = MainWindow()
    window.show()
    try:
        assert not window._project_open and not window.sketch_panel.isEnabled()
        window._project_btn.click()
        app.processEvents()
        picker = window._project_picker
        buttons = {button.text(): button for button in picker.findChildren(QPushButton)}
        assert {"Ghost Sketch", "Open project", "Create project"} <= buttons.keys()
        QTest.mouseClick(buttons["Ghost Sketch"], Qt.MouseButton.LeftButton)
        app.processEvents()
        assert window._project_open and "Ghost Sketch" in window.windowTitle()
        assert window._folder is None and not window.scene.boards, "A new project starts empty"
        window._add_part("board:uno")
        assert window.sketch_panel.isEnabled()
        window.sketch_panel.editor.appendPlainText("// keep this")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            assert not window.close() and window.isVisible()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "Created" / "Created.mcusim"
            source = path.parent / "sketches" / "Arduino-UNO-R3" / "Arduino-UNO-R3.ino"
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
                window._project_btn.click()
                picker = window._project_picker
                picker._new_name_edit.setText("Created")
                picker._new_parent_edit.setText(folder)
                with patch.object(picker, "_choose_project_window", return_value=False):  # This window
                    picker._create_project()
                QTest.qWait(30)
            assert path.is_file() and window._folder.circuit == path
            window._add_part("board:uno")
            window.sketch_panel.editor.appendPlainText("// save before reopen")
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Save):
                window._open_project(path)
            assert "// save before reopen" in window.sketch_panel.editor.toPlainText()
            window.sketch_panel.editor.appendPlainText("// save on close")
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Save):
                assert window.close()
            assert "// save on close" in source.read_text(encoding="utf-8")
    finally:
        close_fixture(window)


def check_board_and_rotation(app) -> None:
    window = ghost_window()
    scene, view = window.scene, window.view
    try:
        bid = window._add_part("breadboard")
        board = scene.part_items[bid]
        board.setPos(520, 120)
        start = view.mapFromScene(scene.board.pad_scene_pos("5V"))
        end = view.mapFromScene(board.mapToScene(board.pad_named("T+1").pos))
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(view.viewport(), end, 20)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
        app.processEvents()
        (wire,) = scene.wire_signatures
        assert scene.wire_signatures[wire][1] == (bid, "T+1")
        net = window.engine.hub.term_net
        assert net[(MCU, "5V")] == net[(bid, "T+15")] != net[(bid, "T-1")]
        assert net[(bid, "A2")] == net[(bid, "E2")] != net[(bid, "F2")]
        assert net[(bid, "A1")] != net[(bid, "A2")]
        old_endpoint = scene._routes[wire][-1]
        board.setSelected(True)
        QTest.keyClick(view, Qt.Key.Key_R)
        QTest.qWait(35)
        assert board.rotation() == 90 and scene._routes[wire][-1] != old_endpoint
        assert scene._routes[wire][-1] == scene._terminal_point((bid, "T+1"))
        pivot = board.mapToScene(board.transformOriginPoint())
        rotated = QPointF(*scene._routes[wire][-1])
        QTest.keyClick(view, Qt.Key.Key_M)
        QTest.qWait(35)
        mirrored = QPointF(*scene._routes[wire][-1])
        assert board.mirrored and mirrored == QPointF(2 * pivot.x() - rotated.x(), rotated.y())
        assert scene._routes[wire][-1] == scene._terminal_point((bid, "T+1"))
        with TemporaryDirectory() as folder:
            path = save_as(window, folder, "Breadboard")
            window._open_project(path)
            assert window.scene.part_items[bid].rotation() == 90 and window.scene.part_items[bid].mirrored
            net = window.engine.hub.term_net
            assert net[(MCU, "5V")] == net[(bid, "T+15")]
            window._delete_part(bid)
            assert (bid, "T+15") not in net and not window.scene.wire_items
    finally:
        close_fixture(window)


def check_breadboard_variants() -> None:
    window = ghost_window()
    scene = window.scene
    try:
        window._open_page(window.palette)
        window.palette.show_category("Breadboards")
        cases = [("breadboard-tiny", 170), ("breadboard-small", 400),
                 ("breadboard-full-connected", 830), ("breadboard-full-split", 830)]
        for index, (kind, count) in enumerate(cases):
            click_component_card(window, kind)
            assert scene._placement.part.KIND == kind
            scene.cancel_placement()
            pid = window._add_part(kind, QPointF(520, 25 + 230 * index))
            item = scene.part_items[pid]
            assert len(item.pads()) == count and item.pad_at(item.pad_named("A1").pos).name == "A1"
            net = window.engine.hub.term_net
            assert net[pid, "A1"] == net[pid, "E1"] != net[pid, "F1"] == net[pid, "J1"]
            if kind != "breadboard-tiny":
                scene.wire((MCU, "5V"), (pid, "T+1"))
                scene.wire((MCU, "3V3"), (pid, "B+1"))
                net = window.engine.hub.term_net
                assert net[pid, "T+25"] == net[MCU, "5V"] != net[pid, "B+25"] == net[MCU, "3V3"]
            if count == 830:
                assert (net[pid, "T+25"] != net[pid, "T+26"]) == kind.endswith("-split")
                neighbors = list(item.part.connected_holes("T+26"))
                assert ("T+25" not in neighbors) == kind.endswith("-split")
        saved = schematic.circuit_snapshot(scene)
        assert schematic.circuit_snapshot(schematic.restore_circuit(saved)) == saved
    finally:
        close_fixture(window)


def check_board_artwork() -> None:
    """Every terminal sits on the hole its label names, in all board drawings."""
    aliases = {"VP": 36, "VN": 39}
    skipped = {"EN", "RST", "CMD", "CLK", "D0", "D1", "D2", "D3"}
    for key, board in ESP_BOARDS.items():
        item = BoardItem(board_key=key)
        assert item._art is not None, key
        root = ElementTree.parse(BOARD_ART / board.artwork).getroot()
        columns = [[pin for pin in pins] for *_, pins in board.headers]
        pads = item.pads()
        assert all(pad.pos.x() % GRID == 0 and pad.pos.y() % GRID == 0 for pad in pads), key
        tx, rx = board.uart_pins
        view = item._art.viewBoxF()
        scale = item._art_rect.width() / view.width(), item._art_rect.height() / view.height()
        points = {(round(pad.pos.x(), 3), round(pad.pos.y(), 3)): pad for pad in pads}
        markers = root.find(".//*[@id='sim-pins']")
        if markers is not None:
            names = [pin for column in columns for pin in column]
            assert len(markers) == len(names), key
            for marker, pin in zip(markers, names):
                x = item._art_rect.x() + (float(marker.get("cx")) - view.x()) * scale[0]
                y = item._art_rect.y() + (float(marker.get("cy")) - view.y()) * scale[1]
                near = [pad for (px, py), pad in points.items() if abs(px - x) < .5 and abs(py - y) < .5]
                label = marker.get("data-pin")
                if pin is None:
                    assert not near, (key, label)
                    continue
                expected = {"TX": tx, "RX": rx, "5Vin": "VIN", **aliases}.get(label, label)
                assert len(near) == 1 and str(expected) == str(pin), (key, label, pin)
        else:
            holes = {(round(float(hole.get("cx"))), round(float(hole.get("cy")), 1)) for hole in root.iter()
                     if hole.tag.endswith("circle")}
            for x, first, last, pins in board.headers:
                for row in range(len(pins)):
                    y = first + (last - first) * row / (len(pins) - 1)
                    assert any(abs(hx - x) < 1 and abs(hy - y) < 1 for hx, hy in holes), (key, row)


def check_chip_artwork() -> None:
    """The legs of a bare chip are drawn on the wiring grid, in the order of its data sheet, over a breadboard's middle."""
    for key in ATTINYS:
        item = BoardItem(board_key=key)
        view = item._art.viewBoxF()
        scale = item._art_rect.width() / view.width(), item._art_rect.height() / view.height()
        markers = ElementTree.parse(BOARD_ART / f"ATtiny_25-45-85/{key}.svg").getroot().find(".//*[@id='sim-pins']")
        drawn = {marker.get("data-pin"): (item._art_rect.x() + float(marker.get("cx")) * scale[0],
                                          item._art_rect.y() + float(marker.get("cy")) * scale[1]) for marker in markers}
        names = {"5V": "VCC", "RES": "RST", "GND": "GND"}
        order = sorted(item.pads(), key=lambda pad: int(pad.label.split(" · ")[0]))
        assert [pad.name for pad in order] == ["RES", "3", "4", "GND", "0", "1", "2", "5V"]
        for pad in order:
            x, y = drawn.pop(names.get(pad.name) or f"PB{pad.name}")
            assert abs(x - pad.pos.x()) < .5 and abs(y - pad.pos.y()) < .5, (key, pad.name, x, y, pad.pos)
            assert pad.pos.x() % PITCH == 0 and pad.pos.y() % GRID == 0, (key, pad.name)
        assert not drawn and order[0].pos.y() - order[-1].pos.y() == 3 * PITCH, key
        item.usb_enabled = True
        assert not item.usb_enabled and item.usb_hit_rect().isEmpty() and item.reset_button_rect().isEmpty(), "It has neither"


def check_microbit_art() -> None:
    """The pads, header pins, lights and buttons of both micro:bits sit on their drawings, and its plug comes from above."""
    for key, artwork in zip(MICROBITS, ("micro-bit", "micro-bit-breakout")):
        board = BoardItem(board_key=key)
        drawing, unit = ElementTree.parse(BOARD_ART / "micro-bit" / f"{artwork}.svg").getroot(), BoardItem.MICROBIT_UNIT
        shift = float((drawing.find(".//*[@id='board']").get("transform") or "(0 ").split("(")[1].split()[0])
        on_map = lambda rect, side=shift: QRectF((float(rect.get("x")) + side) * unit, float(rect.get("y")) * unit,
                                                 float(rect.get("width")) * unit, float(rect.get("height")) * unit)
        drawn = [(float(dot.get("cx")) * unit, float(dot.get("cy")) * unit) for dot in drawing.find(".//*[@id='sim-pins']")]
        assert [pad.pos.toTuple() for pad in board.pads()] == drawn and all(x % GRID == 0 == y % GRID for x, y in drawn), key
        lights = [on_map(light[1]) for light in drawing.find(".//*[@id='lights']")]
        assert [f"led{number}" for number in range(25)] == list(board.lamps) and all(
            (board._lenses[f"led{number}"].center() - light.center()).manhattanLength() < .1 for number, light in enumerate(lights)), key
        for name, button in board.buttons.items():
            body = on_map(drawing.find(f".//*[@id='button-{name.lower()}']")[3])
            assert (button.center() - body.center()).manhattanLength() < .1 and board.button_at(body.center()) == name
            assert not any(button.contains(pad.pos) for pad in board.pads())
        assert board._usb_rect.bottom() < board._usb_socket.top() < 0 and board.usb_enabled and board.reset_button_rect().isEmpty()
        assert board.fits_holes() == (key == "microbit-breakout")
        assert len({pad.label for pad in board.pads()}) == len(board.pads()) - (key == "microbit-breakout"), "Only GND is there twice"


def click_component_card(window, kind):
    cards = window.palette.cards
    item = next(cards.item(index) for index in range(cards.count())
                if cards.item(index).data(Qt.ItemDataRole.UserRole) == kind)
    cards.scrollToItem(item)
    QApplication.processEvents()
    QTest.mouseClick(cards.viewport(), Qt.MouseButton.LeftButton, pos=cards.visualItemRect(item).center())


def check_placement(app) -> None:
    window = ghost_window()
    view, scene = window.view, window.scene
    try:
        window._open_page(window.palette)
        window.palette.show_category("Motors and relays")
        view.centerOn(610, 220)
        point = view.mapFromScene(QPointF(660, 215))
        baseline = schematic.circuit_snapshot(scene)
        click_component_card(window, "servo")
        QTest.mouseMove(view.viewport(), point, 20)
        assert scene._placement is not None and scene._placement.isVisible()
        assert schematic.circuit_snapshot(scene) == baseline and not window.engine.parts
        QTest.keyClick(view, Qt.Key.Key_Escape)
        assert scene._placement is None and not window.engine.parts

        click_component_card(window, "servo")
        QTest.keyClick(view, Qt.Key.Key_R)
        QTest.keyClick(view, Qt.Key.Key_M)
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        app.processEvents()
        (item,) = scene.part_items.values()
        assert scene._placement is None and item.part is window.engine.part(item.part.id)
        assert scene.selectedItems() == [item]
        assert item.rotation() == 45 and item.mirrored
        assert item.mapToScene(item.transformOriginPoint()) == scene.snap(view.mapToScene(point))
        QTest.keyClick(view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert schematic.circuit_snapshot(window.scene) == baseline and not window.engine.parts
        QTest.keyClick(view, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        (replayed,) = window.scene.part_items.values()
        assert replayed.rotation() == 45 and replayed.mirrored
        click_component_card(window, "servo")
        window._update_circuit_editing(editable=False)
        assert window.scene._placement is None and not window.scene.editable
    finally:
        close_fixture(window)


def check_library_resizing(window) -> None:
    """Three cards in every row however wide the panel is, and no new pictures while somebody drags its edge."""
    from gui import component_library

    window.palette.show_category(None)
    split, page = window._drawer.parentWidget(), window.palette.cards
    wide = sum(split.sizes())
    window.grab()
    drawn = component_library._artwork.cache_info().misses
    for room in (460, 700, 530):
        split.setSizes([wide - room, room])
        QApplication.processEvents()
        window.grab()
        rows = {}
        for card in window.palette._rows():
            box = page.visualItemRect(card)
            rows.setdefault(box.y(), []).append(box)
        assert max(map(len, rows.values())) == 3 and all(row[-1].right() <= page.viewport().width() for row in rows.values()), room
        assert any(len(row) == 3 and row[-1].right() > page.viewport().width() - 5 for row in rows.values()), "They fill the row"
    assert component_library._artwork.cache_info().misses == drawn, "A new width needs no new pictures"
    window.palette.show_category("Logic gates")


def check_component_library(app) -> None:
    from gui.component_library import CATEGORIES, FILTERS
    from sim.parts.analog import ANALOG_MODELS
    from sim.parts.integrated import MODELS

    window = ghost_window()
    try:
        window._open_page(window.palette)
        chips = ["Logic gates", "Digital ICs", "Timer ICs", "Analog and driver ICs"]
        assert sorted(kind for name in chips for kind in CATEGORIES[name]) == sorted(model.kind for model in (*MODELS, *ANALOG_MODELS))
        assert CATEGORIES["Timer ICs"] == ("ic-ne555", "ic-ne556") and {"lm7805", "ld1117v33"} < set(CATEGORIES["Power"])
        window.palette.show_category("Logic gates")
        heading, *cards = window.palette._rows()
        assert heading.text() == "Logic gates" and not heading.flags() and len(cards) == len(CATEGORIES["Logic gates"]) > 12
        page = window.palette.cards
        app.processEvents()
        boxes = [page.visualItemRect(card) for card in cards]
        assert len({box.size().toTuple() for box in boxes}) == 1 and len({box.x() for box in boxes}) == 3, boxes
        assert [box.y() for box in boxes] == sorted(box.y() for box in boxes), boxes
        check_library_resizing(window)
        listed = [kind for names in CATEGORIES.values() for kind in names]
        assert sorted(name for names in FILTERS.values() for name in names) == sorted(CATEGORIES)
        window.palette.show_category(None)
        assert window.palette.kinds() == listed and {kind for kind in listed if ":" not in kind} == set(CATALOG)
        window.palette.search.setText("595")
        assert window.palette.kinds() == ["ic-74hc595"] and "74HC595" in window.palette._rows()[1].text()
        click_component_card(window, "ic-74hc595")
        assert window.scene._placement.part.KIND == "ic-74hc595"
        window.scene.cancel_placement()
        window.palette.search.clear()
        window.palette.show_category("Boards")
        click_component_card(window, "board:esp32-devkit-v4")
        assert window.scene._placement.board_key == "esp32-devkit-v4"
        target = window.view.mapFromScene(QPointF(590, 260))
        QTest.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=target)
        app.processEvents()
        ids = tuple(window.scene.boards)
        assert len(ids) == 2 and len(window._programs) == 2
        second = ids[-1]
        assert window._active_board == second and window._sketch_pages.isVisible()
        window.sketch_panel.editor.setPlainText("// independent sketch\nvoid setup() {}\nvoid loop() {}")
        window._delete_part(second)
        app.processEvents()
        window._undo_edit()
        assert tuple(window.scene.boards) == ids
        assert window._programs[second].sketch.editor.toPlainText().startswith("// independent sketch")
    finally:
        close_fixture(window)


def check_circuit_history(app) -> None:
    window = ghost_window()
    view = window.view
    ctrl = Qt.KeyboardModifier.ControlModifier

    def shortcut(key):
        QTest.keyClick(view, key, ctrl)
        app.processEvents()

    try:
        first = window._add_part("resistor")
        second = window._add_part("led")
        window.scene.part_items[first].setPos(530, 160)
        window.scene.part_items[first].part.set_prop("ohms", 470)
        window.scene.part_items[second].setPos(680, 210)
        window.scene.part_items[second].setRotation(90)
        window.scene.part_items[second].set_mirrored(True)
        view.centerOn(560, 240)
        view.setFocus()
        app.processEvents()
        before = schematic.circuit_snapshot(window.scene)

        def select(pid):
            item = window.scene.part_items[pid]
            point = view.mapFromScene(item.mapToScene(item.wire_body().center()))
            assert view.viewport().rect().contains(point)
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, ctrl, point)

        select(first)
        select(second)
        assert {item.part.id for item in window.scene.selectedItems()} == {first, second}
        assert window.scene._wire_start is None
        shortcut(Qt.Key.Key_C)
        select(first)
        assert [item.part.id for item in window.scene.selectedItems()] == [second]
        shortcut(Qt.Key.Key_V)
        copies = {item.part.KIND: item for item in window.scene.selectedItems()}
        assert len(window.scene.part_items) == 4 and set(copies) == {"led", "resistor"}
        assert copies["led"].rotation() == 90 and copies["led"].mirrored
        assert copies["resistor"].part.resistance == 470
        assert copies["led"].pos() - copies["resistor"].pos() == QPointF(150, 50)
        after = schematic.circuit_snapshot(window.scene)
        shortcut(Qt.Key.Key_Z)
        assert schematic.circuit_snapshot(window.scene) == before
        shortcut(Qt.Key.Key_Y)
        assert schematic.circuit_snapshot(window.scene) == after
        wire = window.scene.wire((first, "2"), (second, "A"))
        assert wire and window.engine.wires
        shortcut(Qt.Key.Key_Z)
        assert not window.scene.wire_items and not window.engine.wires
        shortcut(Qt.Key.Key_Y)
        assert window.scene.wire_items and window.engine.wires
        window._update_circuit_editing(editable=False)
        locked = schematic.circuit_snapshot(window.scene)
        shortcut(Qt.Key.Key_Z)
        shortcut(Qt.Key.Key_V)
        assert schematic.circuit_snapshot(window.scene) == locked
        window._update_circuit_editing(editable=True)
        shortcut(Qt.Key.Key_Z)
        assert not window.scene.wire_items
    finally:
        close_fixture(window)


def check_rightward_wiring(app) -> None:
    window = ghost_window()
    view, scene = window.view, window.scene
    try:
        a, b = window._add_part("resistor"), window._add_part("resistor")
        scene.part_items[a].setPos(520, 150)
        scene.part_items[b].setPos(700, 150)
        view.centerOn(570, 200)
        point_a = QPointF(*scene._terminal_point((a, "2")))
        point_b = QPointF(*scene._terminal_point((b, "1")))
        middle = (point_a + point_b) / 2
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(point_a))
        QTest.mouseMove(view.viewport(), view.mapFromScene(middle + QPointF(0, 3)), 20)
        preview = scene._temp_wire.path()
        assert preview.elementCount() == 2 and preview.currentPosition().y() == point_a.y()
        assert scene._wire_guides == (None, point_a.y())
        QTest.mouseMove(view.viewport(), view.mapFromScene(middle + QPointF(0, 18)), 20)
        assert scene._wire_guides == (None, None)
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(point_b))
        assert scene._wire_guides == (None, None)
        uid, straight = next(iter(scene._routes.items()))
        assert straight == [point_a.toTuple(), point_b.toTuple()]
        start = view.mapFromScene(middle)
        end = start + QPoint(0, -30)
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(view.viewport(), end, 20)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
        app.processEvents()
        assert uid in scene._manual_routes and scene._routes[uid] != straight
        wire_menu_action(view, view.mapToScene(end), "Straighten wire")
        assert scene._routes[uid] == straight and scene._wire_start is None
    finally:
        close_fixture(window)


def check_added_joint(app) -> None:
    """Right click on a wire, Add joint: a V of two slanted lines becomes a U with two corners."""
    window = ghost_window()
    view, scene = window.view, window.scene
    try:
        a, b = window._add_part("resistor"), window._add_part("resistor")
        scene.part_items[a].setPos(500, 150)
        scene.part_items[b].setPos(700, 150)
        view.centerOn(600, 220)
        (left, y), (right, _) = first, last = scene._terminal_point((a, "2")), scene._terminal_point((b, "1"))
        assert right - left >= 60 and y == last[1]
        middle, low = (left + right) // 2 // 10 * 10, y + 90
        uid = scene.wire((a, "2"), (b, "1"), waypoints=[(middle, low)], free=True)
        assert scene._routes[uid] == [first, (middle, low), last], scene._routes[uid]

        def spot(x, y):
            return view.mapFromScene(QPointF(x, y))

        def add(on, *to):
            wire_menu_action(view, QPointF(*on), "Add joint")
            assert scene.wire_items[uid].isSelected()
            for place in to:
                QTest.mouseMove(view.viewport(), spot(*place), 20)

        steps = len(window._history)
        add(((left + middle) / 2, (y + low) / 2), (left + 20, low - 20), (left + 3, low - 2))
        assert scene._routes[uid] == [first, (left, low), (middle, low), last], "It follows the pointer and lines up"
        assert uid not in scene._manual_routes or (left, low) not in scene._manual_routes[uid]
        QTest.keyClick(view, Qt.Key.Key_Escape)
        assert scene._routes[uid] == [first, (middle, low), last] and scene._trace_gesture is None, "Escape takes it back"
        add(((left + middle) / 2, (y + low) / 2), (left + 3, low - 2))
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=spot(left + 3, low - 2))
        QTest.mouseMove(view.viewport(), spot(left + 40, low + 60), 20)
        assert scene._routes[uid] == [first, (left, low), (middle, low), last] and scene._trace_gesture is None, "A click leaves it there"
        add(((right + middle) / 2, (y + low) / 2), (right - 3, low + 2))
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=spot(right - 3, low + 2))
        QTest.mouseMove(view.viewport(), spot(right + 2, low - 2), 20)  # it can also be pulled into place
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=spot(right + 2, low - 2))
        shape = [first, (left, low), (right, low), last]
        assert scene._routes[uid] == scene._manual_routes[uid] == shape, "The V is a U"
        settle(window, .1)
        assert len(window._history) > steps
        window._undo_edit()
        assert next(iter(window.scene._routes.values())) != shape
        window._redo_edit()
        assert next(iter(window.scene._routes.values())) == shape
    finally:
        close_fixture(window)


def check_run_keys(app) -> None:
    """F5 to F9 do what the buttons above the map do."""
    window = ghost_window()
    try:
        window._add_part("battery-9v")
        flow = window._charge_flow_check.isChecked()

        def press(key):
            QTest.keyClick(window, key)
            app.processEvents()
            return window._bench_state

        assert press(Qt.Key.Key_F6) == press(Qt.Key.Key_F7) == window._bench_state != "running", "They need a run"
        with patch.object(window, "_programs", {}):
            window._update_controls()
            assert press(Qt.Key.Key_F5) == "running" and press(Qt.Key.Key_F6) == "paused" and press(Qt.Key.Key_F6) == "paused"
            assert press(Qt.Key.Key_F5) == "running" and press(Qt.Key.Key_F5) == "paused" and press(Qt.Key.Key_F5) == "running"
            with patch.object(window.engine, "reset", wraps=window.engine.reset) as reset:
                press(Qt.Key.Key_F8)
                assert reset.called
            assert press(Qt.Key.Key_F7) not in ("running", "paused")
        press(Qt.Key.Key_F9)
        assert window._charge_flow_check.isChecked() is not flow
        press(Qt.Key.Key_F9)
        assert window._charge_flow_check.isChecked() is flow
    finally:
        close_fixture(window)


def check_rotated_led_wiring() -> None:
    window = ghost_window()
    view, scene = window.view, window.scene
    try:
        led, resistor = window._add_part("led"), window._add_part("resistor")
        scene.part_items[led].setPos(620, 150)
        scene.part_items[resistor].setPos(610, 280)
        scene.part_items[resistor].setRotation(90)
        view.centerOn(570, 220)
        start, finish = (led, "A"), (resistor, "1")
        expected = [(640, 230), (640, 260)]
        first, last = (QPointF(*scene._terminal_point(end)) for end in (start, finish))
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(first))
        QTest.mouseMove(view.viewport(), view.mapFromScene((first + last) / 2), 20)
        preview = scene._temp_wire.path()
        assert preview.elementCount() == 2 and preview.currentPosition().x() == first.x()
        assert scene._wire_guides == (first.x(), None)
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(last))
        assert scene._wire_guides == (None, None)
        assert list(scene._routes.values()) == [expected]

        grid = QImage(160, 160, QImage.Format.Format_ARGB32_Premultiplied)
        grid.fill(Qt.GlobalColor.transparent)
        painter = QPainter(grid)
        painter.scale(8, 8)
        view.drawBackground(painter, QRectF(0, 0, 20, 20))
        painter.end()
        dot = grid.pixelColor(40, 80)
        assert grid.pixelColor(37, 80) == dot == grid.pixelColor(43, 80)
        ground = theme.map_color().lightness()
        assert grid.pixelColor(20, 20) == theme.map_color(), "The map is solid"
        assert 0 < ground - dot.lightness() < ground - grid.pixelColor(80, 80).lightness()

        legacy = schematic.circuit_snapshot(scene)
        legacy["version"] = 1
        branch = (JUNCTION, "1")
        legacy["junctions"] = {"1": [640.83, 245.5]}
        legacy["wires"] = [
            {"ends": [list(start), list(branch)], "route": [[640.83, 231.6], [640.83, 245.5]],
             "manual": False, "color": None},
            {"ends": [list(branch), list(finish)],
             "route": [[640.83, 245.5], [650.5, 245.5], [650.5, 260], [644, 260]],
             "manual": True, "color": "#8844cc"},
        ]
        restored = schematic.restore_circuit(legacy)
        assert not restored._junctions
        (manual,) = restored._manual_routes
        route = [expected[0], (640, 245), (650, 245), (650, 260), expected[1]]
        assert restored._manual_routes[manual] in (route, route[::-1])
        assert restored.wire_items[manual].color_override == QColor("#8844cc")
    finally:
        close_fixture(window)


def check_schematic_landscape(app) -> None:
    """The schematic is wider than tall whatever the circuit, supplies are left of the board, and Auto arrange brings that back."""
    from random import Random

    from gui.schematic_layout import area
    from gui.schematic_view import CircuitSchematic
    kinds = ("resistor", "led", "button", "servo", "oled", "relay-board", "dc-motor", "diode", "capacitor-ceramic", "ic-74hc595",
             "stepper-set", "lm7805", "hcsr04", "npn", "dc-supply")
    pick = Random(27)
    for count, boards in ((1, 1), (2, 1), (6, 1), (12, 2), (31, 1), (40, 3)):
        scene = CircuitScene(board_key="uno")
        scene._route_wires = lambda *_args, **_kwargs: None  # its map is not looked at
        for _ in range(boards - 1):
            scene.add_board("uno", QPointF(900, 0))
        pins = [(uid, pin) for uid in scene.boards for pin in (*range(20), "5V", "GND1")]
        for index in range(count):
            part = create_part(pick.choice(kinds), f"part{index}")
            scene.add_part(part, QPointF(40 + 300 * (index % 7), 500 + 300 * (index // 7)))
            for pin in part.terminals():
                other = pick.choice(pins)
                rail = {"GND": "GND1", "VCC": "5V", "K": "GND1"}.get(pin)
                scene.wire((part.id, pin), ("mcu", rail) if rail else other)
                pins.append((part.id, pin))
        diagram = CircuitSchematic(scene, scene.nets())
        assert diagram.bounds.width() > 1.2 * diagram.bounds.height(), (count, diagram.bounds)
        areas = [area(symbol) for symbol in diagram.symbols]
        assert not any(a.intersects(b) for a, b in combinations(areas, 2)), count
        assert count > 6 or not [problem for problem in diagram.problems() if "runs over" in problem], (count, diagram.problems())
        for net, tree in diagram.trees.items():
            assert {tree.root, *(link.pin for link in tree.links)} == set(diagram.nets[net])

    window = ghost_window()
    try:
        scene = window.scene
        supply, regulator, motor = (window._add_part(kind, QPointF(600, 150 * index)) for index, kind in enumerate(("dc-supply", "lm7805", "dc-motor")))
        for a, b in (((supply, "V+"), (regulator, "VCC")), ((supply, "GND"), (regulator, "GND")), ((regulator, "V+"), (MCU, "5V")),
                     ((regulator, "GND"), (MCU, "GND1")), ((motor, "M+"), (MCU, "9")), ((motor, "M-"), (MCU, "GND1"))):
            assert scene.wire(a, b)
        window._canvas_tabs.setCurrentWidget(window._schematic_tab)
        app.processEvents()
        drawing = window._schematic_canvas.viewport.scene
        places = [drawing.symbol(uid).position.x() for uid in (supply, regulator, MCU, motor)]
        assert places == sorted(places), places
        # An arrangement of one column goes back to a wide one, and keeps its marks in the project.
        for index, uid in enumerate((supply, regulator, motor)):
            drawing.symbol(uid).position = QPointF(0, 500 * (index + 1))
            drawing.settle((uid,), clear=True)
        assert drawing.bounds.height() > drawing.bounds.width()
        window._schematic_arranged(drawing)
        window._auto_arrange_btn.click()
        app.processEvents()
        drawing = window._schematic_canvas.viewport.scene
        assert drawing.bounds.width() > drawing.bounds.height() and drawing.marks
        layout = drawing.layout()
        again = CircuitSchematic(scene, scene.nets(), layout)
        assert again.layout() == layout and len(again.marks) == len(drawing.marks)
        saved = window._circuit_snapshot() | {"schematic": layout}
        assert schematic.restore_circuit(saved).schematic_layout == layout
    finally:
        close_fixture(window)


def check_schematic_editing(app) -> None:
    from gui import schematic
    from gui.schematic_routes import near, on_tree

    window = ghost_window()
    try:
        servo = window._add_part("servo", QPointF(560, 120))
        for pad, pin in (("SIG", 9), ("VCC", "5V"), ("GND", "GND1")):
            assert window.scene.wire((MCU, pin), (servo, pad))
        window._canvas_tabs.setCurrentWidget(window._schematic_tab)
        app.processEvents()
        viewport = window._schematic_canvas.viewport
        button, mod = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier

        def drag(start, finish):
            start, finish = (viewport.view_transform().map(QPointF(*point)).toPoint() for point in (start, finish))
            QTest.mousePress(viewport, button, mod, start)
            for step in range(1, 5):
                QTest.mouseMove(viewport, start + (finish - start) * step / 4)
                app.processEvents()
            QTest.mouseRelease(viewport, button, mod, finish)
            app.processEvents()

        def check_wires():
            drawing = viewport.scene
            for net, tree in drawing.trees.items():
                assert {tree.root, *(link.pin for link in tree.links)} == set(drawing.nets[net])
                for index, link in enumerate(tree.links):
                    assert near(link.points[0], drawing.pins[link.pin][0])
                    if not link.mark:
                        assert near(link.points[-1], drawing.pins[tree.root][0]) if tree.ends_at_root(index) else on_tree(
                            tree.segments(index), link.points[-1])
                    assert all(a[0] == b[0] or a[1] == b[1] for a, b in zip(link.points, link.points[1:]))

        check_wires()
        wires = len(window.scene.wire_signatures)
        x, y = viewport.scene.symbol(servo).position.toTuple()
        drag((x, y), (x + 100, y + 60))
        symbol = viewport.scene.symbol(servo)
        assert symbol.position.toTuple() != (x, y)
        check_wires()
        rotation = symbol.rotation
        QTest.keyClick(viewport, Qt.Key.Key_R)
        app.processEvents()
        assert viewport.scene.symbol(servo).rotation != rotation
        check_wires()
        snapshot = window._circuit_snapshot()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "Arranged.mcusim"
            schematic.save(path, snapshot)
            assert schematic.snapshot(*schematic.load(path)) == snapshot, "The arrangement must be saved with the project"

        drag(viewport.scene.pins[(MCU, 9)][0], viewport.scene.pins[(MCU, 6)][0])
        nets = viewport.scene.pin_nets
        assert (MCU, 9) not in nets and nets[(MCU, 6)] == nets[(servo, "SIG")]
        assert len(window.scene.wire_signatures) == wires, "Rewiring must not add or delete a wire"
        check_wires()
        QTest.keyClick(viewport, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        app.processEvents()
        assert viewport.scene.pin_nets[(MCU, 9)] == viewport.scene.pin_nets[(servo, "SIG")]
        check_wires()
    finally:
        close_fixture(window)


def check_schematic_drawn_when_needed(app) -> None:
    """A large schematic takes seconds, so it is drawn again only when something in it changed."""
    window = ghost_window()
    scene, tabs, viewport = window.scene, window._canvas_tabs, window._schematic_canvas.viewport
    try:
        led, resistor = window._add_part("led"), window._add_part("resistor")
        scene.wire((resistor, "2"), (led, "A"))
        window._record_edit()

        def shown():
            tabs.setCurrentWidget(window.view)
            tabs.setCurrentWidget(window._schematic_tab)
            return viewport.scene

        first = shown()
        assert shown() is first
        scene.part_items[led].moveBy(60, 45)
        window._record_edit()
        assert shown() is first, "Where a part lies on the map is not in the schematic"
        seen = {id(first): first}
        for change in (lambda: scene.wire((MCU, "13"), (resistor, "1")), lambda: scene.part_items[resistor].part.set_prop("ohms", 330),
                       lambda: scene.remove_part(led), window._undo_edit):
            change()
            window._record_edit()
            now = shown()
            assert id(now) not in seen, (len(seen), "The schematic shows the circuit from before")
            seen[id(now)] = now
        with patch.object(theme.Theme, "active_theme", "another"):
            assert id(shown()) not in seen, "The schematic keeps the colors from before"
    finally:
        close_fixture(window)


def check_schematic_stays_neat(app) -> None:
    """A hop lies over every line it crosses, a part that moves keeps its wires in shape, and no wire is left on another."""
    from gui.schematic_routes import crossings, overlaps
    from gui.schematic_view import CircuitSchematic
    scene = CircuitScene(board_key="uno")
    scene._route_wires = lambda *_args, **_kwargs: None
    for index in range(6):
        for kind, uid in (("resistor", f"r{index}"), ("led", f"d{index}")):
            scene.add_part(create_part(kind, uid), QPointF(400 * index, 600 if kind == "led" else 900))
        for a, b in (((MCU, index + 2), (f"r{index}", "1")), ((f"r{index}", "2"), (f"d{index}", "A")), ((f"d{index}", "K"), (MCU, "GND1"))):
            assert scene.wire(a, b)
    diagram = CircuitSchematic(scene, scene.nets())
    column = sorted((symbol for symbol in diagram.symbols if symbol.uid[0] == "r"), key=lambda symbol: (symbol.position.x(), symbol.position.y()))
    for left, right in zip(column, column[1:]):
        assert left.position.x() != right.position.x() or left.uid < right.uid, "They stand in the order of their pins"

    def shapes():
        return {(net, index): link.points for net, tree in diagram.trees.items() for index, link in enumerate(tree.links)}

    pick = random.Random(4)
    jumped = steps = 0
    for _ in range(12):
        uid = pick.choice([symbol.uid for symbol in diagram.symbols if symbol.uid != MCU])
        start, state, last = diagram.symbol(uid).position, diagram.state(), None
        way = pick.randint(-4, 4), pick.randint(-4, 4)
        for step in range(8):  # as the pointer drags it
            diagram.restore(state, finish=False)
            diagram.aligned(uid, start + QPointF(way[0] * step, way[1] * step))
            diagram.settle((uid,), live=True)
            now = {key: len(points) for key, points in shapes().items()}
            jumped += last is not None and now != last
            steps += last is not None
            last = now
        before, near = shapes(), diagram._touching((uid,))
        diagram.settle((uid,), clear=True)
        after = shapes()
        for net in {net for net, _ in before} - near:
            others = [run for other in near for run in diagram.trees[other].segments()]
            assert all(before[key] == after[key] for key in before if key[0] == net) or any(
                crossings(before[key], others) or overlaps(before[key], others) or key not in after for key in before if key[0] == net), "Only a wire in the way moves"
        assert not [text for text in diagram.problems() if "lie on each other" in text], (uid, diagram.problems())
    assert jumped <= steps / 8, f"The wires took another shape in {jumped} of {steps} small steps"

    # A wire laid by hand goes with its part and stays as it was laid, until its part brings it onto another wire.
    net = diagram.pin_nets[("r5", "1")]
    link = diagram.trees[net].links[0]
    row = next(row for row, (a, b) in enumerate(zip(link.points, link.points[1:])) if a[0] == b[0])
    diagram.drag_wire(net, 0, row, (-14, 0))
    diagram.make_way(net)
    line = next(a[0] for a, b in diagram.trees[net].segments() if a[0] == b[0])
    part = diagram.symbol("r5")
    part.position += QPointF(0, 7)
    diagram.settle(("r5",), clear=True)
    assert diagram.trees[net].manual and line in {a[0] for a, b in diagram.trees[net].segments() if a[0] == b[0]}, "Its line stays"
    aim = next(symbol for symbol in diagram.symbols if symbol.uid == "r0")
    part.position = aim.position + QPointF(0, 3)
    diagram.settle(("r5",), clear=True)
    assert not diagram.trees[net].manual, "On another wire it is laid anew"

    # The line of a pin gets its hop too: it was drawn after the wires once, and hid it.
    grounded = next(symbol for symbol in diagram.symbols if symbol.uid == "d0")
    pin = next(pin for pin in grounded.pins if pin.key in diagram.pin_nets)
    grounded.rotation = 90
    diagram._measure()
    (x, top), (_, bottom) = sorted(diagram._stubs[pin.key], key=lambda spot: spot[1])
    other = next(net for net in diagram.trees if net != diagram.pin_nets[pin.key] and net != diagram._ground)
    level = (top + bottom) / 2
    diagram.trees[other].links[0].points = [(x - 60, level), (x + 60, level)]
    diagram._finish()
    path = diagram.across[other]
    spots = [path.elementAt(index) for index in range(path.elementCount())]
    assert any(abs(spot.x - x) < 5 and spot.y < level - 1 for spot in spots), "No hop over the line of a pin"


def check_open_map(app) -> None:
    """The circuit and the schematic are open maps: no scrollbars, no edge, and Fit brings everything back."""
    window = ghost_window()
    left, middle, right = Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton
    arrow, hand = Qt.CursorShape.ArrowCursor, Qt.CursorShape.ClosedHandCursor
    plain = Qt.KeyboardModifier.NoModifier

    def drag(widget, start, by, button=left, modifiers=plain):
        QTest.mousePress(widget, button, modifiers, start)
        for step in range(1, 6):  # QTest.mouseMove holds no button, and the map asks which one is down
            spot = QPointF(start + by * step / 5)
            app.sendEvent(widget, QMouseEvent(QEvent.Type.MouseMove, spot, QPointF(widget.mapToGlobal(spot)),
                                              Qt.MouseButton.NoButton, button, modifiers))
        shape = widget.cursor().shape()
        QTest.mouseRelease(widget, button, modifiers, start + by)
        app.processEvents()
        return shape

    def scroll(widget, spot, notches):
        app.sendEvent(widget, QWheelEvent(QPointF(spot), QPointF(widget.mapToGlobal(spot)), QPoint(),
                                          QPoint(0, 120 * notches), Qt.MouseButton.NoButton, plain,
                                          Qt.ScrollPhase.NoScrollPhase, False))
        QTest.qWait(40)

    def close(a, b, limit=3):
        return (a - b).manhattanLength() <= limit

    try:
        view, scene = window.view, window.scene
        canvas = view.viewport()
        servo = scene.part_items[window._add_part("servo", QPointF(620, 60))]
        led = scene.part_items[window._add_part("led", QPointF(800, 60))]
        assert scene.wire((MCU, 9), (servo.part.id, "SIG"))
        view.frame_board()

        def shows_everything():
            """The whole circuit is in view, and it fills the view from edge to edge one way."""
            drawn = view.mapFromScene(view.drawn_rect()).boundingRect()
            fills = max(drawn.width() / canvas.width(), drawn.height() / canvas.height())
            return canvas.rect().contains(drawn) and (fills > .9 or view.transform().m11() == view.FIT_LIMIT)

        def body(item):
            return view.mapFromScene(item.mapToScene(item.wire_body().center()))

        empty = QPoint(12, 12)
        assert shows_everything() and view.itemAt(empty) is None

        servo.setSelected(True)
        spot, page = view.mapToScene(empty), window._board_pages.currentWidget()
        assert canvas.cursor().shape() == arrow
        for button, by in ((right, QPoint(230, 140)), (middle, QPoint(-230, -140))):
            assert drag(canvas, empty, by, button) == hand and canvas.cursor().shape() == arrow, "A hand only while moving"
        assert close(view.mapToScene(empty), spot), "The map must follow the pointer"
        drag(canvas, empty, QPoint(230, 140), right)
        assert close(view.mapToScene(empty + QPoint(230, 140)), spot), "The map must follow the pointer"
        assert servo.isSelected() and window._board_pages.currentWidget() is page, "Looking around changes nothing"
        QTest.mouseClick(canvas, left, plain, empty)
        assert not scene.selectedItems(), "A click on empty space deselects"

        for _ in range(60):  # far past the old edge, up and to the left
            drag(canvas, empty, QPoint(500, 300), right)
        assert view.mapToScene(empty).x() < -15_000 and view.mapToScene(empty).y() < -10_000
        assert not view.horizontalScrollBar().isVisible() and not view.verticalScrollBar().isVisible()
        far = scene.part_items[window._add_part("resistor", scene.snap(view.mapToScene(QPoint(200, 150))))]
        assert scene.wire((far.part.id, "1"), (led.part.id, "A"))
        assert schematic.circuit_snapshot(schematic.restore_circuit(schematic.circuit_snapshot(scene))) \
            == schematic.circuit_snapshot(scene), "A part this far out must survive saving"
        next(button for button in view.controls.findChildren(QPushButton) if button.text() == "Fit").click()
        assert shows_everything() and view.transform().m11() < view.ZOOM[0]
        window._delete_part(far.part.id)
        scene.clearSelection()
        plain_picture, place = view.whole_picture(), view.mapToScene(empty)
        servo.setSelected(True)
        QApplication.clipboard().clear()
        next(button for button in view.controls.findChildren(QPushButton) if button.text() == "Capture").click()
        copied, drawn = QApplication.clipboard().image(), view.drawn_rect()
        assert copied == plain_picture, "Capture leaves out what is chosen"
        assert servo.isSelected() and view.mapToScene(empty) == place, "It changes neither the choice nor the view"
        assert abs(copied.width() / copied.height() - (drawn.width() + 2 * view.FIT_MARGIN) / (drawn.height() + 2 * view.FIT_MARGIN)) < .02
        assert max(copied.width(), copied.height()) >= 1200 and copied.pixelColor(2, 2) == theme.map_color(), copied.size()
        QTest.keyClick(view, Qt.Key.Key_0)
        assert shows_everything() and view.transform().m11() > .4

        for notches in (3, -4, 60, -120):
            pointer = QPoint(90, 70)
            spot, scale = view.mapToScene(pointer), view.transform().m11()
            scroll(canvas, pointer, notches)
            assert (view.transform().m11() > scale) == (notches > 0)
            assert close(view.mapToScene(pointer), spot, 3 / view.transform().m11()), "Zoom goes toward the pointer"
            assert view.ZOOM[0] - .001 <= view.transform().m11() <= view.ZOOM[1] + .001
        view.frame_board()

        spot, place = view.mapToScene(empty), led.pos()
        drag(canvas, body(led), QPoint(-10, -45))
        assert led.pos() != place and view.mapToScene(empty) == spot, "A drag on a part moves the part"
        scene.clearSelection()
        assert drag(canvas, empty, QPoint(canvas.width() - 24, canvas.height() - 24)) == arrow
        assert view.mapToScene(empty) == spot and led.isSelected() and servo.isSelected(), "A drag from empty space selects"
        drag(canvas, body(led), QPoint(40, 30), right)
        assert view.mapToScene(empty) == spot, "The right button moves the map from empty space only"
        drag(canvas, body(led), QPoint(40, 30), middle)
        assert close(view.mapToScene(empty + QPoint(40, 30)), spot), "The middle button moves it from anywhere"
        drag(canvas, body(led), QPoint(-40, -30), middle)
        window._update_circuit_editing(editable=False)
        drag(canvas, body(led), QPoint(60, 40))
        drag(canvas, empty, QPoint(60, 40))
        assert view.mapToScene(empty) == spot
        drag(canvas, empty, QPoint(60, 40), right)
        assert close(view.mapToScene(empty + QPoint(60, 40)), spot), "The map also moves while the simulation runs"
        window._update_circuit_editing(editable=True)
        drag(canvas, empty, QPoint(900, 500), middle)
        with TemporaryDirectory() as folder:
            path = save_as(window, folder, "Map")
            window._open_project(path)
            assert shows_everything(), "A project opens with its whole circuit in view"

        window._canvas_tabs.setCurrentWidget(window._schematic_tab)
        app.processEvents()
        drawing = window._schematic_canvas.viewport
        fitted, corner = drawing.view_transform(), QPoint(6, 6)
        assert drawing.scene.grab(drawing._point(QPointF(corner)), drawing._reach()) is None
        spot = drawing._point(QPointF(corner))
        for button in (left, middle, right):
            assert drag(drawing, corner, QPoint(200, 120), button) == hand and drawing.cursor().shape() == arrow
            assert close(drawing._point(QPointF(corner + QPoint(200, 120))), spot)
            drag(drawing, corner, QPoint(-200, -120), button)
        drag(drawing, corner, QPoint(200, 120))
        for notches in (-3, 5):
            pointer = QPoint(150, 90)
            spot, scale = drawing._point(QPointF(pointer)), drawing.view_transform().m11()
            scroll(drawing, pointer, notches)
            assert (drawing.view_transform().m11() > scale) == (notches > 0)
            assert close(drawing._point(QPointF(pointer)), spot), "The schematic zooms toward the pointer too"
        window._schematic_canvas.fit_button.click()
        assert drawing.view_transform() == fitted
    finally:
        close_fixture(window)


def check_title_bar(app) -> None:
    """The window and its dialogs carry the app's own title bar, not the system's."""
    window = ghost_window()
    try:
        bar = window.title_bar
        assert bar.isVisible() and list(bar.buttons) == ["minimize", "maximize", "close"]
        assert bar.mapTo(window, QPoint()).y() == 0 and bar.width() == window.width()
        assert not bar._icon_room and window._brand_icon.isVisible() and not window.windowIcon().isNull(), "One logo, in the toolbar"
        bar.buttons["maximize"].click()
        app.processEvents()
        assert window.isMaximized()
        bar.buttons["maximize"].click()
        app.processEvents()
        assert not window.isMaximized()
        dialog = PropertyDialog(create_part("led", "fixture"), window)
        dialog.show()
        assert dialog.title_bar.isVisible() and list(dialog.title_bar.buttons) == ["close"]
        dialog.close()
    finally:
        close_fixture(window)


def check_empty_places(app) -> None:
    """A page, a list or a map with nothing in it says so, and tells what puts something there."""
    from gui.projects import new_project

    window = ghost_window()
    try:
        window._replace_project(new_project())
        notes = window._no_circuit, window._no_drawing, window._no_values
        app.processEvents()
        assert all(note.isVisibleTo(note.parentWidget()) and "Nothing is here yet" in note.text() for note in notes)
        assert window._no_circuit.geometry().center() == window.view.rect().center()
        window.resize(window.width() + 60, window.height())
        app.processEvents()
        assert window._no_circuit.geometry().center() == window.view.rect().center(), "It stays in the middle"
        for kind, leave in ("led", window.scene.cancel_placement), ("drawing", window._drawing.end):
            window._pick_part(kind)
            assert not window._no_circuit.isVisibleTo(window.view), f"The words do not lie on the {kind} that is on its way"
            leave()
            assert window._no_circuit.isVisibleTo(window.view)
        window._add_part("text", QPointF(100, 100))
        assert not window._no_circuit.isVisibleTo(window.view) and window._no_values.isVisibleTo(window._inspector_page), "Words have no values"
        window._add_part("led", QPointF(300, 100))
        assert not any(note.isVisibleTo(note.parentWidget()) for note in notes)
        window.palette.search.setText("no such part")
        assert window.palette.nothing.isVisibleTo(window.palette.cards)
        window.palette.search.clear()
        assert not window.palette.nothing.isVisibleTo(window.palette.cards)
    finally:
        close_fixture(window)


def check_panel_tabs(app) -> None:
    """The right side: MCU with a tab per board, the Inspector, the library of components and the AI."""
    window = ghost_window()
    try:
        scene, viewport = window.scene, window.view.viewport()
        tabs, pages = window.tabs, window._board_pages
        assert [tabs.tabText(index) for index in range(tabs.count())] == ["MCU", "Inspector", "Components", "AI"]
        assert tabs.widget(1) is window._inspector_page and tabs.widget(2) is window.palette
        assert [pages.tabText(index) for index in range(pages.count()) if pages.isTabVisible(index)] == [
            "Sketch", "Build", "Serial", "Pins"]  # an ATtiny has a Program page instead
        assert window._sketch_pages.isVisible() and window._board_row.isVisible() and window._board_tabs.count() == 1
        inspector = window._inspector_page
        card = window._build_card
        for index, area in ((1, window._schematic_canvas.viewport), (2, window._parts_table.table), (0, window.view)):
            window._canvas_tabs.setCurrentIndex(index)
            app.processEvents()
            place = QRect(area.mapToGlobal(QPoint()), area.size())
            assert card.isVisible() and place.contains(QRect(card.mapToGlobal(QPoint()), card.size())), "It covers a line below"

        def click(item, local):
            window.view.ensureVisible(item)
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton,
                             pos=window.view.mapFromScene(item.mapToScene(local)))
            app.processEvents()

        def body(item):
            return item.wire_body().center()

        def drag(item, by):
            start = window.view.mapFromScene(item.mapToScene(body(item)))
            QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
            for step in range(1, 5):
                QTest.mouseMove(viewport, start + by * step / 4, 5)
            QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=start + by)
            app.processEvents()

        def groups():
            """The headings of the Inspector on show and the parts under each."""
            return {heading: [part.id for part in parts] for heading, parts in window._inspector_page.groups}

        def outlined():
            return [uid for uid, card in window._inspector_page.cards.items() if card.property("inspected")]

        def on_show(uid):
            card = window._inspector_page.cards[uid]
            return card.isVisible() and not card.visibleRegion().isEmpty()

        servo, led, resistor, button, loose = (scene.part_items[window._add_part(kind, QPointF(*spot))] for kind, *spot in (
            ("servo", 620, 40), ("led", 760, 330), ("resistor", 760, 60), ("button", 620, 200), ("ldr", 900, 200)))
        ids = [item.part.id for item in (servo, led, resistor, button)]
        for first, second in (((MCU, 9), (servo.part.id, "SIG")), ((MCU, 6), (resistor.part.id, "1")),
                              ((resistor.part.id, "2"), (led.part.id, "A")), ((MCU, 2), (button.part.id, "P"))):
            assert scene.wire(first, second), (first, second)
        assert window._sketch_pages.isVisible(), "Placing and wiring parts must not switch tabs"
        assert groups() == {"Wired to this board": ids, "Not wired to a board": [loose.part.id]}, groups()

        drag(servo, QPoint(40, 20))
        assert window._sketch_pages.isVisible(), "Dragging a part must not switch tabs"
        spot = button.pos()
        drag(button, QPoint(20, 40))
        deadline = time.monotonic() + 2
        while button.part.state()["pressed"] and time.monotonic() < deadline:
            time.sleep(.005)  # the engine's thread lets the button go
        assert button.pos() != spot and not button.part.state()["pressed"] and window._sketch_pages.isVisible(), (
            button.pos(), spot, button.part.state(), servo.sceneBoundingRect(), button.sceneBoundingRect())
        card = window._part_card
        click(led, body(led))
        assert window._sketch_pages.isVisible() and not inspector.isVisible(), "A click on a part leaves the pages alone"
        assert card.isVisible() and card.part is led.part and outlined() == [led.part.id]
        assert window.view.hasFocus(), "The canvas must keep its shortcuts"
        corner = window.view.viewport().rect().topRight()
        assert (corner - card.geometry().topRight()).manhattanLength() < 40, card.geometry()
        color = card.findChild(QComboBox)
        color.setCurrentText("green")
        color.activated.emit(color.currentIndex())
        assert led.part.props["color"] == "green"
        for item in (servo, led):
            item.setSelected(True)
        assert not card.isVisible(), "Several parts have no card"
        scene.clearSelection()
        click(resistor, body(resistor))
        ohms = card.findChild(QDoubleSpinBox)
        assert card.isVisible() and ohms.value() == resistor.part.props["ohms"]
        ohms.setValue(470)
        assert resistor.part.props["ohms"] == 470
        window._update_circuit_editing(editable=False)
        click(led, body(led))
        assert card.isVisible() and card.part is led.part, "The card also shows a part of a running circuit"
        card.refresh(editable=False)
        assert not card.findChild(QComboBox).isEnabled(), "A run locks the values of a part"
        window._update_circuit_editing(editable=True)
        click(resistor, body(resistor))
        card.close_button.click()
        assert not card.isVisible() and resistor.isSelected()
        scene.clearSelection()
        window._open_page(inspector)
        click(led, body(led))
        assert inspector.isVisible() and outlined() == [led.part.id] and on_show(led.part.id)
        window._open_page(inspector)
        click(loose, body(loose))
        assert inspector.isVisible() and outlined() == [loose.part.id] and on_show(loose.part.id)

        second = window._add_part("board:esp32-devkit-v4", QPointF(1050, 330))
        assert window._active_board == second and groups() == {"Not wired to a board": [loose.part.id]}
        assert scene.wire((second, 19), (button.part.id, "P")) and scene.wire((second, 18), (loose.part.id, "S"))
        assert groups() == {"Wired to this board": [button.part.id, loose.part.id]}, groups()
        assert scene.wire((second, "GND"), (MCU, "GND1"))
        window._open_page(inspector)
        click(button, body(button))
        assert window._active_board == second and inspector.isVisible(), "A shared part stays with the open board"
        click(led, body(led))
        assert window._active_board == MCU and inspector.isVisible() and outlined() == [led.part.id]
        assert groups() == {"Wired to this board": ids}

        edit = next(widget for widget in window._inspector_page.cards[resistor.part.id].findChildren(QPushButton)
                    if widget.text() == "Set resistance and power…")

        def set_resistance():
            dialog = app.activeModalWidget()
            dialog.findChild(QDoubleSpinBox).setValue(330)
            next(widget for widget in dialog.findChildren(QPushButton) if widget.text() == "Apply").click()

        QTimer.singleShot(0, set_resistance)
        edit.click()
        assert window.engine.part(resistor.part.id).props["ohms"] == 330

        window._open_page(window._serial_pages)
        board = scene.boards[second]
        click(board, QPointF(board.width() / 2, board.height() / 2))
        assert window._active_board == second and window._serial_pages.isVisible(), "A board opens its own tab"
        click(scene.board, QPointF(180, 150))
        assert window._active_board == MCU and window._serial_pages.isVisible()
        window._open_page(inspector)
        values = {name: label.text() for name, label in window._board_panel.values.items()}
        assert values["Status"] == "Stopped" and "ESP32" in values["Wired to"], values
        click(board, QPointF(board.width() / 2, board.height() / 2))
        assert window._active_board == second and inspector.isVisible(), "The open Inspector follows a clicked board"
        click(scene.board, QPointF(180, 150))

        window._open_page(window._serial_pages)
        window._update_circuit_editing(editable=False)
        click(button, body(button))
        assert window._serial_pages.isVisible(), "Pressing a button must not hide the serial monitor"
        click(servo, body(servo))
        assert window._serial_pages.isVisible() and card.part is servo.part and outlined() == [servo.part.id]
        window._open_page(window._serial_pages)
        click(scene.board, QPointF(180, 150))
        assert window._serial_pages.isVisible()
        window._update_circuit_editing(editable=True)

        window._delete_part(servo.part.id)
        assert servo.part.id not in window._inspector_page.cards
        for uid in tuple(scene.boards):
            window._delete_part(uid)
        app.processEvents()
        assert window._no_board.isVisible() and not pages.isVisible() and not window._board_row.isVisible()
        window._open_page(inspector)
        click(led, body(led))
        assert on_show(led.part.id) and not window._board_panel.isVisible()
        assert outlined() == [led.part.id] and groups() == {"Components": [*ids[1:], loose.part.id]}
        window._open_page(window._mcu_page)
        window._no_board.button.click()
        assert window.palette.isVisible() and all(kind.startswith("board:") for kind in window.palette.kinds())
    finally:
        close_fixture(window)


FADE = """
 sbi 0x04, 1
 sbi 0x04, 2
 sbi 0x04, 3
 ldi r16, 0x83
 sts 0xB0, r16
 ldi r16, 0x04
 sts 0xB1, r16
 ldi r20, 0
 ldi r21, 11
loop:
 sts 0xB3, r20
 sbi 0x05, 1
 sbi 0x05, 2
 ldi r24, 0
 ldi r25, 11
a1:
 dec r24
 brne a1
 dec r25
 brne a1
 cbi 0x05, 2
 mov r25, r20
 lsr r25
 lsr r25
 lsr r25
 inc r25
a2:
 dec r24
 brne a2
 dec r25
 brne a2
 cbi 0x05, 1
 ldi r25, 250
a3:
 dec r24
 brne a3
 dec r25
 brne a3
 ldi r25, 110
a4:
 dec r24
 brne a4
 dec r25
 brne a4
 inc r20
 inc r20
 inc r20
 rjmp loop
"""


def swing_program(mask) -> str:
    """Servos on the masked D pins jump between their two ends together, and D13 stays on."""
    delay = """
 ldi r25, {count}
{name}:
 dec r24
 brne {name}
 dec r25
 brne {name}"""
    ends = []
    for end, width in enumerate((12, 48)):
        rest = "".join(delay.format(name=f"w{end}{part}", count=count) for part, count in enumerate((250, 120)))
        ends.append(f"""
 ldi r20, 22
f{end}:
 out 0x0B, r16{delay.format(name=f"p{end}", count=width)}
 out 0x0B, r17{rest}
 dec r20
 brne f{end}""")
    return f"""
 ldi r16, {mask}
 ldi r17, 0
 out 0x0A, r16
 sbi 0x04, 5
 sbi 0x05, 5
 ldi r24, 0
loop:{"".join(ends)}
 rjmp loop
"""


def check_undervolt(app) -> None:
    """An overloaded USB plug dims the LED, warns on the board, and restarts it when the voltage falls too far."""
    window = ghost_window()
    try:
        scene, engine = window.scene, window.engine
        led, resistor = window._add_part("led", QPointF(900, 500)), window._add_part("resistor", QPointF(800, 500))
        servos = [window._add_part("servo", QPointF(700 + 140 * (index % 3), 200 + 110 * (index // 3)))
                  for index in range(4)]
        wires = [((MCU, "13"), (resistor, "1")), ((resistor, "2"), (led, "A")), ((led, "K"), (MCU, "GND1"))]
        for index, servo in enumerate(servos):
            wires += [((MCU, str(2 + index)), (servo, "SIG")), ((servo, "VCC"), (MCU, "5V")),
                      ((servo, "GND"), (MCU, "GND1"))]
        for first, second in wires:
            assert scene.wire(first, second), (first, second)
        window._open_page(window._inspector_page)
        power = window._board_panel.values["Power"]
        with TemporaryDirectory() as folder:
            for count, resets in ((1, False), (2, False), (4, True)):
                image = Path(folder) / f"Swing{count}.bin"
                mask = ((1 << count) - 1) << 2
                image.write_bytes(AvrAssembler().assemble_to_bytes(swing_program(mask), 32768))
                assert window._load_firmware(str(image)) and (resets or engine.running), "Four servos may restart it at once"
                for _ in range(200):
                    if engine.part(led).state()["display_brightness"] == 1:
                        break
                    QTest.qWait(10)
                seen, lights, texts, shapes, stopped = set(), set(), set(), set(), 0
                deadline = time.monotonic() + (1.2 if count == 1 else 4)
                while time.monotonic() < deadline:
                    QTest.qWait(8)
                    lights.add(round(engine.part(led).state()["display_brightness"], 1))
                    seen.add(window._status_chip.text())
                    texts.add(len(power.text()))
                    stopped += not engine.powered(MCU)
                    if MCU in scene._stress_badges:
                        shapes.add((window._status_chip.width(), window.right.width(), power.width()))
                if count == 1:
                    assert lights <= {.9, 1.0} and seen == {"running"} and not shapes, (lights, seen)
                    assert power.text().startswith(("USB · 5.0 V · 0.", "USB · 4.9 V · 0.")) and power.text().endswith(
                        "A of 0.5 A"), power.text()
                    continue
                badge = scene._stress_badges.get(MCU)
                assert badge is not None and badge.text() == "Undervolt · use an external supply", (count, seen)
                assert "DC power supply" in badge.toolTip() and not badge.burning
                assert "running · undervolt" in seen and "waiting for power" not in seen, seen
                assert min(lights) < .7 and max(lights) >= .9, lights
                assert len(shapes) == 1, shapes
                assert bool(stopped) == resets and ("restarted" in badge.toolTip()) == resets, (count, stopped)
                assert not engine.stress_alerts and not any(engine.part(servo).broken for servo in servos)
            window._stop_btn.click()
            QTest.qWait(90)
            assert not scene._stress_badges and window._status_chip.text() == "stopped" and not engine.browned_out
            short = scene.wire((MCU, "5V"), (MCU, "GND2"))
            for shorted in (True, False):
                window._load_firmware(str(image.with_name("Swing1.bin")))
                QTest.qWait(300)
                badge = scene._stress_badges.get(MCU)
                assert engine.running == engine.powered(MCU) == (engine.part(led).brightness > .8) == (not shorted)
                assert (badge is not None and badge.text() == "Short circuit · 5V to GND") == shorted
                window._stop_btn.click()
                scene.remove_wire(short)
    finally:
        close_fixture(window)
    print("Overloaded USB power dims LEDs, warns on the board, and restarts it, and everything recovers")
    print("5 V wired straight to GND keeps the board off until that wire is gone")


def check_sensor_controls(app) -> None:
    """The field and the sliders of the sensors show while a part is chosen or keeps its control, and move in a run too."""
    from gui.printout import _photo
    window = ghost_window()
    try:
        scene, view = window.scene, window.view
        viewport, left = view.viewport(), Qt.MouseButton.LeftButton
        sonar, pir, light, flex = (scene.part_items[window._add_part(kind, QPointF(x, y))] for kind, x, y in (
            ("hcsr04", 700, 700), ("pir", 1500, 700), ("photoresistor", 1000, 1100), ("flex", 1300, 1100)))
        scene.clearSelection()
        items = sonar, pir, light, flex
        assert not any(item.control_shown for item in items), "Nothing shows beside a part that is not chosen"
        bare = sonar.boundingRect()

        def drag(item, to):
            """Take hold of an item's control, and let go where ``to``, a point in the item, is."""
            view.centerOn(item)
            start, end = (view.mapFromScene(item.mapToScene(spot)) for spot in (item.grip(), to))
            where = item.pos()
            QTest.mousePress(viewport, left, pos=start)
            QTest.mouseMove(viewport, (start + end) / 2, 5)
            QTest.mouseMove(viewport, end, 5)
            QTest.mouseRelease(viewport, left, pos=end)
            assert item.pos() == where and scene._held is None, "The control moves, and not the part"

        def choose(item):
            scene.clearSelection()
            item.setSelected(True)

        for running in (False, True):
            if running:
                window._update_circuit_editing(editable=False)
            for item in items[:2]:
                choose(item)
                assert item.control_shown and not any(other.control_shown for other in items if other is not item)
                assert item.boundingRect().top() < -300, "The field lies in front of the sensor"
                far = item.part.FIELD[1]
                drag(item, item._spot(far / 2, 10))
                assert item.part.seen and abs(item.part.props["distance"] - far / 2) < 3 and abs(item.part.props["angle"] - 10) < 1
                drag(item, item._spot(far / 2, item.part.FIELD[2] + 12))
                assert not item.part.seen, "Beside the field nothing sees the target"
                drag(item, item._spot(far + 40, 0))
                assert not item.part.seen and item.part.props["distance"] > far
            for item, name, most in ((light, "lux", 100), (flex, "bend", 90)):
                choose(item)
                for share in (.25, .75):
                    drag(item, item._frame().map(QPointF((share - .5) * item.LONG, 0)))
                    assert abs(item.part.props[name] - share * most) < 3, (name, share, item.part.props[name])
        window._update_circuit_editing(editable=True)
        scene.clearSelection()
        assert sonar.boundingRect() == bare
        light.setRotation(90)
        choose(light)
        assert light.mapToScene(light.grip()).y() < light.mapRectToScene(light.wire_body()).top(), "The slider stays above the part"
        light.setRotation(0)

        choose(sonar)
        QTest.qWait(60)
        box = window._part_card.findChild(QCheckBox)
        assert box.text() == "Show control" and not box.isChecked()
        box.click()
        QTest.qWait(120)
        scene.clearSelection()
        assert sonar.control_shown and sonar.part.props["show_control"], "Its control stays when something else is chosen"
        spot = view.mapFromScene(sonar.mapToScene(sonar._spot(100, 20)))
        QTest.mouseClick(viewport, left, pos=spot)
        assert not sonar.isSelected(), "The field is no part of the sensor's body"
        area = view.drawn_rect()
        printed = _photo(scene, area)
        sonar.part.set_prop("show_control", False)
        sonar.refresh()
        assert not sonar.control_shown and view.drawn_rect() == area and _photo(scene, area) == printed, "A control is not printed"
        window._part_card.show_part(None)
    finally:
        close_fixture(window)


def check_own_current(app) -> None:
    """The Inspector changes what a board takes for itself, the project keeps it, and a supply shows it with its peak."""
    window = ghost_window()
    try:
        scene, board = window.scene, window.scene.board
        window._set_usb_enabled(MCU, False)
        supply = window._add_part("dc-supply", QPointF(570, 110))
        window._set_supply_control(supply, "voltage", 5)
        for pin, end in (("V+", "5V"), ("GND", "GND1")):
            assert scene.wire((supply, pin), (MCU, end))
        assert "board_own_ma" not in schematic.circuit_snapshot(scene), "A usual board says nothing about it"
        assert window._load_firmware(str(Path(__file__).parent / "sketches" / "io.hex"))
        window._play()
        part, field = window.engine.parts[supply], window._board_panel.own
        window._refresh_board_panel()
        assert field.value() == board.usual_ma == 50 and abs(part.amps - .05) < .01, (field.value(), part.amps)
        before = part.amps
        field.setValue(250)
        assert abs(part.amps - before - .2) < 1e-3 and part.peak >= part.amps, (before, part.amps)
        kept = schematic.circuit_snapshot(scene)
        assert kept["board_own_ma"] == 250 and schematic.restore_circuit(kept).board.own_ma == 250
        assert schematic.restore_circuit(schematic.in_folders(window._circuit_snapshot(), {MCU: "Uno"})).board.own_ma == 250, "A saved project"
        for wrong in (-1, "much", True, 10 ** 9):
            try:
                schematic.restore_circuit(kept | {"board_own_ma": wrong})
            except ValueError:
                continue
            raise AssertionError(f"A project with {wrong!r} mA opened")
        window._set_supply_control(supply, "current_limit", .1)
        shown = lambda: "Over the 0.1 A limit" in window.engine.alerts[supply][0] and supply in scene._stress_badges
        for _turn in range(100):
            window._refresh_live()  # a busy engine sends it away, and the next turn of the timer asks again
            if shown():
                break
            time.sleep(.02)
        assert shown(), window.engine.alerts
    finally:
        close_fixture(window)


def check_draining_battery(app) -> None:
    """A battery runs down in a run, keeps what is left after Stop, says when it is low, and looks like its type."""
    from gui.projects import new_project

    window = ghost_window()
    try:
        window._replace_project(new_project())
        scene = window.scene
        battery = window._add_part("battery-aa", QPointF(0, 0), 0, False, {"charged": 24, "drain": "an hour in a second"})
        load = window._add_part("resistor", QPointF(0, -140), 0, False, {"ohms": 10, "watts": 50})
        assert scene.wire((battery, "V+"), (load, "1")) and scene.wire((load, "2"), (battery, "GND"))
        item = scene.part_items[battery]
        full, looks = item.part.props["charged"], set()
        assert item.menu_settings()["New, fully charged"] == ("charged", 100)
        for chemistry in item.part.prop_defs()["chemistry"].choices:
            window._set_properties(battery, {"chemistry": chemistry})
            looks.add(item.art())
        assert len(looks) == 4, "Each type has its own colors"
        for kind in "battery-9v", "battery-cr2032":
            uid = window._add_part(kind, QPointF(400, 0))
            other = scene.part_items[uid]
            pin, looks = other.mapToScene(other._pads[0].pos), set()
            for chemistry in other.part.prop_defs()["chemistry"].choices:
                window._set_properties(uid, {"chemistry": chemistry})
                looks.add(other.art())
                assert other.mapToScene(other._pads[0].pos) == pin, f"{chemistry} moves its wires"
                assert "{" not in other.art(), chemistry
            assert len(looks) == 7, kind
            window.palette.search.setText(chemistry)
            assert kind in window.palette.kinds(), f"A search for {chemistry} finds it"
            window.palette.search.clear()
            window._delete_part(uid)
        window._set_properties(battery, {"chemistry": "alkaline"})

        def shown(uid):
            """The percent, the length and the state of the charge on a card in the Inspector."""
            window._refresh_live()
            card = window._inspector_page.cards[uid]
            return [(label.text(), bar.value(), bar.property("charge")) for bar in card.findChildren(QProgressBar)
                    for label in card.findChildren(QLabel) if label.text().endswith("%")]
        window.tabs.setCurrentWidget(window._inspector_page)
        app.processEvents()
        assert shown(battery) == [("24.0 %", 240, "")] and not shown(load), (shown(battery), shown(load))
        bar = window._inspector_page.cards[battery].findChild(QProgressBar)
        picture, row = bar.grab().toImage(), bar.height() // 2
        wide = picture.width() / bar.width()
        line = [picture.pixelColor(x, round(row * wide)).lightness() for x in range(picture.width())]
        drawn = sum(abs(light - line[round(4 * wide)]) < 20 for light in line) / len(line)
        assert abs(drawn - .24) < .03, f"The bar shows {drawn:.0%}, not in steps"
        window._play()
        until = time.monotonic() + 15
        while time.monotonic() < until and battery not in scene._stress_badges:
            app.processEvents()
            time.sleep(.01)
        assert battery in scene._stress_badges and "Low battery" in window.engine.alerts[battery][0], window.engine.alerts
        window._stop_btn.click()
        app.processEvents()
        left = scene.part_items[battery].part.props["charged"]
        assert left <= 20 < full, left
        (text, length, state), = shown(battery)
        assert left - 1 <= float(text.split()[0]) <= left and abs(length - 10 * float(text.split()[0])) <= 1 and state == "low", (text, length, state, left)
        window._set_properties(battery, {"charged": 5})
        assert shown(battery) == [("5.0 %", 50, "empty")], shown(battery)
        window._set_properties(battery, {"charged": left})
        assert schematic.circuit_snapshot(scene)["parts"][0]["props"]["charged"] == left, "A project keeps it"
        assert f"{left} %" in scene.part_items[battery].art()
        window._play()
        app.processEvents()
        window._set_properties(battery, {"charged": 100})  # new batteries, also in a run
        assert window.engine.parts[battery].props["charged"] > 90
        window._stop_btn.click()
    finally:
        close_fixture(window)


def check_pause(app) -> None:
    """Pause only stops the time. Parts, wires and boards can come, go and change then, and the rest stays as it is until Play goes on."""
    from gui.projects import new_project

    window = ghost_window()
    try:
        window._replace_project(new_project())
        scene, engine = window.scene, window.engine

        def add(kind, x, y, **props):
            uid = window._add_part(kind, QPointF(x, y), 0, False, props)
            assert uid, kind
            return uid

        def wire(*pairs):
            for a, b in pairs:
                assert window.scene.wire(a, b), (a, b, [pad.name for end in (a, b) if end[0] != MCU for pad in window.scene.part_items[end[0]].pads()])

        assert window._add_part("board:uno", QPointF(0, 0)) == MCU
        battery, load = add("battery-aa", 0, -400, charged=60, drain="an hour in a second"), add("resistor", 0, -520, ohms=10, watts=50)
        slow, store = add("resistor", 300, -520, ohms=100_000), add("capacitor-electrolytic", 300, -400)
        motor, led, ohms = add("dc-motor", 600, -400), add("led", 800, -400), add("resistor", 800, -520, ohms=330)
        fives, ground = (MCU, "5V"), (MCU, "GND1")
        wire(((battery, "V+"), (load, "1")), ((load, "2"), (battery, "GND")), (fives, (slow, "1")), ((slow, "2"), (store, "+")), ((store, "-"), ground),
             (fives, (motor, "M+")), ((motor, "M-"), ground), ((MCU, "13"), (ohms, "1")), ((ohms, "2"), (led, "A")), ((led, "K"), ground))
        assert window._load_firmware(str(Path(__file__).parent / "sketches" / "io.hex"))

        def wait(done, why):
            until = time.monotonic() + 15
            while not done():
                assert time.monotonic() < until, why
                app.processEvents()
                window._refresh_live()
                time.sleep(.005)

        def now(uid):
            part = engine.parts[uid]
            return {"props": dict(part.props), **part.state()}

        def same(one, other):  # a battery works out its volts again after every small step of its charge
            return all(abs(value - other[name]) <= .001 + .01 * abs(value) if isinstance(value, float) else value == other[name]
                       for name, value in one.items())

        wait(lambda: engine.parts[battery].props["charged"] < 58 and engine.parts[store].volts > .3 and engine.parts[motor].rpm > 100, "It runs")
        assert not scene.editable
        window._pause_btn.click()
        app.processEvents()
        window._refresh_live()
        assert scene.editable and window._status_text == "paused" and window._play_btn.isEnabled() and window._stop_btn.isEnabled()
        cycles, kept = engine.cpu_cycles(), {uid: now(uid) for uid in (battery, load, slow, store, motor, led, ohms)}
        process = engine._link.pid if engine.away else None

        def still(what, *gone):
            app.processEvents()
            window._refresh_live()
            assert engine.live and engine.cpu_cycles() == cycles and not engine.running and window._status_text == "paused", what
            assert window.scene.editable and (engine._link.pid if engine.away else None) == process, what
            assert engine.parts.keys() == window.scene.part_items.keys() and engine.board_keys == window._board_keys(), what
            assert all(item.part is engine.parts[uid] for uid, item in window.scene.part_items.items()), what
            for uid in kept.keys() - set(gone):
                assert same(kept[uid], now(uid)), (what, uid, kept[uid], now(uid))

        def after(what, *gone):
            """An edit, then Undo and Redo of it."""
            window._record_edit()
            still(what, *gone)
            window._undo_edit()
            still(("undo", what))
            window._redo_edit()
            still(("redo", what), *gone)

        still("Pause")
        light, more = add("led", 1000, -400), add("resistor", 1000, -520, ohms=1000)
        after("two more parts")
        wire((fives, (more, "1")), ((more, "2"), (light, "A")), ((light, "K"), ground))
        after("their wires")
        assert engine.measure().part(light).amps > .002 and engine.parts[light].state()["display_brightness"] > 0, "A new LED lights up in Pause"
        window._set_properties(more, {"ohms": 500})
        after("another property")
        assert engine.measure().part(light).amps > .004
        board = add("relay-board", 1200, -400)
        window._set_properties(board, {"channels": 2})
        after("another number of pins")
        assert {pad.name for pad in window.scene.part_items[board].pads()} == set(engine.parts[board].terminals())
        window._delete_part(board)
        after("a part less")
        row = next(uid for uid, ends in window.scene.wire_signatures.items() if (motor, "M+") in ends)
        window.scene._remove_wire(row)
        window.scene.changed.emit()
        after("a wire less", motor)
        assert engine.measure().part(motor).amps == 0
        window._undo_edit()
        still("the wire is back")
        window._delete_part(motor)
        after("the motor is gone", motor)
        kept.pop(motor)
        other = window._add_part("board:uno", QPointF(0, 500))
        after("a second board")
        assert not window._programs[other].active and engine.unos.keys() == {MCU, other}
        window._delete_part(other)
        after("it is gone again")
        window.scene.part_items[store].moveBy(10, 10)
        window.scene.changed.emit()
        after("a part that only moves")

        charge, left = engine.parts[store].volts, engine.parts[battery].props["charged"]
        window._play_btn.click()
        wait(lambda: engine.cpu_cycles() > cycles + 1_000_000, "Play goes on")
        assert engine.parts[store].volts >= charge and engine.parts[battery].props["charged"] <= left and not window.scene.editable
        window._stop_btn.click()
        app.processEvents()
        assert not engine.live and window.scene.editable and engine.parts[battery].props["charged"] <= left
        left = engine.parts[battery].props["charged"]
        window._delete_part(more)
        window._record_edit()
        window._undo_edit()
        assert engine.parts[battery].props["charged"] == left, "Undo does not charge a battery"

        # A circuit without a board pauses in the same way, also when its first board comes, or its last one goes.
        window._delete_part(MCU)
        window._play_btn.click()
        wait(lambda: engine.parts[battery].props["charged"] < left, "It drains without a board")
        window._pause_btn.click()
        app.processEvents()
        window._refresh_live()
        cycles, kept = engine.cpu_cycles(), {battery: now(battery), load: now(load)}
        process = engine._link.pid if engine.away else None
        board = window._add_part("board:uno", QPointF(0, 500))
        after("its first board")
        window._delete_part(board)
        after("its last board")
        window._play_btn.click()
        left = engine.parts[battery].props["charged"]
        wait(lambda: engine.parts[battery].props["charged"] < left, "It drains on")
        window._stop_btn.click()
        assert not engine.live
    finally:
        close_fixture(window)


def check_burning_label(app) -> None:
    """An LED just over its rating has no label on the map, and one over its damage limit has one. Other warnings stay."""
    window = ghost_window()
    try:
        window._replace_project(new_project())  # a supply alone runs it
        scene, engine = window.scene, window.engine
        supply, led, resistor = (window._add_part(kind, QPointF(570 + 150 * index, 110))
                                 for index, kind in enumerate(("dc-supply", "led", "resistor")))
        window._set_supply_control(supply, "voltage", 7)
        for start, end in (((supply, "V+"), (resistor, "1")), ((resistor, "2"), (led, "A")), ((led, "K"), (supply, "GND"))):
            assert scene.wire(start, end)
        window._play()

        def waits(seen) -> None:
            until = time.monotonic() + 10
            while not seen():
                assert time.monotonic() < until, (engine.alerts, scene._stress_badges)
                window._refresh_live()
                time.sleep(.01)

        waits(lambda: led in engine.alerts)
        for _turn in range(10):  # it stays that way, and Diagnostics still says so
            window._refresh_live()
            assert engine.alerts[led][0] == "Overcurrent" and not scene._stress_badges, (engine.alerts, scene._stress_badges)
            time.sleep(.02)
        assert not scene.part_items[led].heat and [one.owner for one in window.diagnostics._live] == [led], window.diagnostics._live
        window._set_supply_control(supply, "voltage", 9)
        waits(lambda: led in scene._stress_badges)
        assert scene._stress_badges[led].text() == "Burning · Overcurrent" and not scene.part_items[led].burned
        window._set_supply_control(supply, "voltage", 7)
        waits(lambda: led not in scene._stress_badges)
        assert not engine.part(led).broken and engine.alerts[led][0] == "Overcurrent", "It cools down without its label"
        window._set_supply_control(supply, "current_limit", .01)
        waits(lambda: supply in scene._stress_badges)
        assert "limit" in scene._stress_badges[supply].text(), "The label of a supply over its limits stays"
    finally:
        close_fixture(window)


def check_trimmers(app) -> None:
    """The small trimmers of a module turn with a drag and a scroll, also in a run, and show what they set."""
    window = ghost_window()
    try:
        scene, view = window.scene, window.view
        viewport, left = view.viewport(), Qt.MouseButton.LeftButton
        items = [scene.part_items[window._add_part(kind, QPointF(x, y))]
                 for kind, x, y in (("lcd-i2c", 700, 100), ("gas", 1200, 100), ("gas-mq7", 1200, 300), ("pir", 1500, 100))]
        view.scale(1.5, 1.5)
        for running in (False, True):
            if running:
                window._update_circuit_editing(editable=False)
            for item in items:
                view.centerOn(item)
                for name, (middle, reach) in item.dials().items():
                    field, before, where = item._field(name), item.part.props[name], item.pos()
                    spot = item.mapToScene(middle)
                    assert scene.scroll_supply_dial(spot, 1)
                    assert item.part.props[name] == round(before + .1, 3), (name, before, item.part.props[name])
                    for way, end in ((-10, field.minimum), (10, field.maximum)):  # a turn to both ends
                        rim = [view.mapFromScene(item.mapToScene(middle + QPointF(cos(radians(way * step)), sin(radians(way * step))) * .8 * reach))
                               for step in range(30)]
                        QTest.mousePress(viewport, left, pos=rim[0])
                        for spot_now in rim[1:]:
                            QTest.mouseMove(viewport, spot_now, 1)
                        QTest.mouseRelease(viewport, left, pos=rim[-1])
                        assert item.pos() == where and abs(item.part.props[name] - end) < .02 * field.maximum, (name, end, item.part.props[name])
                    assert format(item.part.props[name], "g") in item.setting_text(name)
                    window._set_supply_control(item.part.id, name, before)
        window._update_circuit_editing(editable=True)

        # At its end the trimmer of the display darkens the dots that are off too.
        display, pictures = items[0], []
        for shadow in (0.0, 1.0):
            image = QImage(display.boundingRect().size().toSize(), QImage.Format.Format_RGB32)
            with patch.object(display.part, "state", return_value=display.part.state() | dict(powered=True, light=1.0, contrast=1.0, shadow=shadow)), \
                    QPainter(image) as painter:
                painter.translate(-display.boundingRect().topLeft())
                display.paint(painter, None)
            pictures.append(image)
        assert pictures[0] != pictures[1]
    finally:
        close_fixture(window)


def check_map_layout(app) -> None:
    """A crowded map gets neater by itself: fewer crossings, short wires, nothing on top of each other, and the same nets."""
    window = ghost_window()
    try:
        scene = window.scene
        kinds = (("hcsr04", 0, 650), ("dht22", 900, -200), ("servo", -500, 0), ("oled", 600, 600), ("led", 900, 300), ("resistor", -500, 300),
                 ("pot", -300, -300), ("dc-supply", 900, 900))
        sonar, dht, servo, oled, led, resistor, pot, supply = (window._add_part(kind, QPointF(x, y)) for kind, x, y in kinds)
        power = [((sonar, "VCC"), "5V"), ((sonar, "GND"), "GND1"), ((dht, "VCC"), "5V"), ((dht, "GND"), "GND1"), ((oled, "VCC"), "3V3"),
                 ((oled, "GND"), "GND1"), ((led, "K"), "GND2"), ((pot, "VCC"), "5V"), ((pot, "GND"), "GND1"), ((supply, "GND"), "GND2")]
        signals = [((sonar, "TRIG"), "12"), ((sonar, "ECHO"), "11"), ((dht, "DATA"), "7"), ((servo, "SIG"), "9"), ((oled, "SDA"), "18"),
                   ((oled, "SCL"), "19"), ((resistor, "1"), "4"), ((pot, "W"), "14")]
        for end, pin in power + signals:
            assert scene.wire(end, (MCU, pin)), (end, pin)
        for a, b in (((resistor, "2"), (led, "A")), ((supply, "V+"), (servo, "VCC")), ((supply, "GND"), (servo, "GND"))):
            assert scene.wire(a, b)
        buzzer = window._add_part("buzzer", QPointF(-600, 900))
        scene._route_wires()
        uid = next(uid for uid, ends in scene.wire_signatures.items() if (dht, "GND") in ends)
        (ax, ay), (bx, by) = max(zip(scene._routes[uid], scene._routes[uid][1:]), key=lambda run: abs(run[0][0] - run[1][0]) + abs(run[0][1] - run[1][1]))
        assert scene._connect((buzzer, "GND"), TracePoint(uid, ((ax + bx) / 2, (ay + by) / 2))) and scene._junctions
        scene._route_wires()

        def nets():
            found = {}
            for end, root in scene.nets().items():
                if end[0] != JUNCTION:
                    found.setdefault(root, set()).add(end)
            return {frozenset(ends) for ends in found.values() if len(ends) > 1}

        joined, before, board = nets(), Tangle(scene), scene.board.pos()
        text = "\n".join(advice(scene))
        assert sum(before.crossings.values()) > 30 and " crosses " in text and "Most crossings belong to" in text, before.summary()
        for _ in Arranger(scene).run():
            pass
        after = Tangle(scene)
        assert sum(after.crossings.values()) < .7 * sum(before.crossings.values()) and after.length < .7 * before.length, (
            before.summary(), after.summary())
        assert not after.close and nets() == joined and scene.board.pos() == board
        assert scene.part_items[oled].rotation() == scene.part_items[supply].rotation() == 0, "A turned display cannot be read"
        place = scene.part_items[dht].pos()
        scene.part_items[pot].setPos(1500, 1500)
        for _ in Arranger(scene, (pot,)).run():
            pass
        assert scene.part_items[dht].pos() == place and scene.part_items[pot].x() < 1400, "Only the named part moves"
    finally:
        close_fixture(window)


def check_new_instruments(app) -> None:
    """The potentiometer, generator, oscilloscope, switch, remote and relay board work with the pointer on the map."""
    window = ghost_window()
    try:
        scene, view = window.scene, window.view
        viewport, left = view.viewport(), Qt.MouseButton.LeftButton
        pot, generator, scope, switch, remote, relays = (scene.part_items[window._add_part(kind, QPointF(x, y))] for kind, x, y in (
            ("pot", 700, 100), ("function-generator", 900, 100), ("oscilloscope", 1300, 100), ("slide-switch", 700, 300),
            ("ir-remote", 700, 400), ("relay-board", 1000, 500)))
        scene.clearSelection()

        def point(item, spot):
            view.centerOn(item)
            return view.mapFromScene(item.mapToScene(spot))

        middle, reach = pot.dials()["percent"]
        QTest.mousePress(viewport, left, pos=point(pot, middle + QPointF(0, -reach * .8)))
        QTest.mouseMove(viewport, point(pot, middle + QPointF(reach * .8, 0)), 5)
        QTest.mouseRelease(viewport, left, pos=point(pot, middle + QPointF(reach * .8, 0)))
        assert abs(pot.part.props["percent"] - (50 + 90 / 2.7)) < 3, pot.part.props["percent"]
        before = pot.part.props["percent"]
        assert scene.scroll_supply_dial(pot.mapToScene(middle), 1) and pot.part.props["percent"] == round(before + .1, 3)
        QTest.mouseClick(viewport, left, pos=point(pot, middle))
        assert pot.isSelected(), "A click on a knob that turns nothing chooses the part"

        dials = generator.dials()
        for hertz, after in ((1000, 1100), (5, 5.1), (250_000, 250_100), (1_000_000, 1_000_000)):
            generator.part.set_prop("frequency", hertz)
            assert scene.scroll_supply_dial(generator.mapToScene(dials["frequency"][0]), 1)
            assert generator.part.props["frequency"] == after, (hertz, generator.part.props["frequency"])
        assert generator.dial_value("frequency", 0) == 1 and generator.dial_value("frequency", .5) == 1000
        assert generator.dial_value("frequency", 1) == 1_000_000 and generator.dial_value("offset", 0) == -5
        QTest.mouseClick(viewport, left, pos=point(generator, generator.WAVES["sine"].center()))
        assert generator.part.props["waveform"] == "sine"
        window._update_circuit_editing(editable=False)
        QTest.mouseClick(viewport, left, pos=point(generator, generator.SWITCH.center()))
        assert not generator.part.props["enabled"], "Its switch works in a run, too"
        assert scene.scroll_supply_dial(scope.mapToScene(scope.dials()["time"][0]), 1) and scope.part.props["time"] == "2 ms"
        QTest.mouseClick(viewport, left, pos=point(switch, QPointF(40, 15)))
        assert switch.part.props["position"] == "right"
        window._update_circuit_editing(editable=True)

        key = remote.keys()["5"].center()
        QTest.mousePress(viewport, left, pos=point(remote, key))
        assert scene._held is None and not remote.part.key, "Before Play a press on a key only takes the remote"
        QTest.mouseRelease(viewport, left, pos=point(remote, key))
        window._update_circuit_editing(editable=False)
        window.engine.hub.live = True
        QTest.mousePress(viewport, left, pos=point(remote, key))
        assert remote.part.key == "5"
        QTest.mouseRelease(viewport, left, pos=point(remote, key))
        assert not remote.part.key
        window.engine.hub.live = False
        window._update_circuit_editing(editable=True)

        window._set_properties(relays.part.id, {"channels": 16})
        assert len(relays.pads()) == 2 + 16 * 4 and relays.wire_body().width() == relays.part.SIZE[0] > 600
        kept, lost = (scene.wire((relays.part.id, pin), (MCU, "GND1")) for pin in ("IN2", "IN16"))
        assert kept and lost
        window._set_properties(relays.part.id, {"channels": 4})
        app.processEvents()
        assert kept in scene.wire_items and lost not in scene.wire_items and len(relays.pads()) == 2 + 4 * 4
        assert (relays.part.id, "IN16") not in window.engine.hub.term_net and (relays.part.id, "IN2") in window.engine.hub.term_net
        window._set_properties(relays.part.id, {"channels": 9})
        spots = {(pad.pos.x(), pad.pos.y()) for pad in relays.pads()}
        assert len(spots) == 2 + 9 * 4 and all(x % 5 == y % 5 == 0 for x, y in spots), "Each contact has its own place on the grid"
        assert {y for x, y in spots if x > 5} == {5, 295}, "The ninth relay begins a second row"
        window._set_properties(relays.part.id, {"channels": 10})
        assert len(relays.pads()) == 2 + 10 * 4, "The board keeps its size and still gets the contacts of the tenth"
    finally:
        close_fixture(window)


def check_power_and_pins(app) -> None:
    """Nothing has power before Play or after Stop, and the Pins page holds still while values change."""
    window = ghost_window()
    try:
        scene = window.scene
        window._set_usb_enabled(MCU, False)
        ids = {kind: window._add_part(kind, QPointF(620 + 90 * index, 300)) for index, kind in enumerate(
            ("dc-supply", "resistor", "led", "servo", "servo-360", "oled", "lcd", "hcsr04", "buzzer-active", "pot"))}
        extra, limiter = window._add_part("led", QPointF(900, 700)), window._add_part("resistor", QPointF(900, 600))
        supply, servo = window.engine.part(ids["dc-supply"]), window.engine.part(ids["servo"])
        window._set_supply_control(supply.id, "voltage", 7)
        window.engine.part(limiter).set_prop("ohms", 1000)
        wires = [((supply.id, "V+"), (MCU, "VIN")), ((supply.id, "GND"), (MCU, "GND1")),
                 ((MCU, "11"), (ids["resistor"], "1")), ((ids["resistor"], "2"), (ids["led"], "A")),
                 ((ids["led"], "K"), (MCU, "GND1")), ((MCU, "9"), (servo.id, "SIG")),
                 ((MCU, "10"), (ids["servo-360"], "SIG")), ((ids["buzzer-active"], "S"), (MCU, "5V")),
                 ((ids["buzzer-active"], "GND"), (MCU, "GND1")), ((supply.id, "V+"), (limiter, "1")),
                 ((limiter, "2"), (extra, "A")), ((extra, "K"), (supply.id, "GND")), ((ids["pot"], "W"), (MCU, "14"))]
        for kind in ("servo", "servo-360", "oled", "lcd", "hcsr04", "pot"):
            wires += [((ids[kind], "VCC"), (MCU, "5V")), ((ids[kind], "GND"), (MCU, "GND1"))]
        for first, second in wires:
            assert scene.wire(first, second), (first, second)
        parts = window.engine.parts

        class ScreenPainter(QPainter):
            def drawText(self, *args):
                self.texts.append(args[-1])
                super().drawText(*args)

        def screens():
            """What the supply's displays read."""
            item = scene.part_items[supply.id]
            image = QImage(150, 152, QImage.Format.Format_RGB32)
            with ScreenPainter(image) as painter:
                painter.texts = []
                item.draw_body(painter, item.wire_body())
                return painter.texts

        def assert_dark():
            QTest.qWait(90)
            assert not window.engine.live and not window.engine.powered(MCU)
            assert supply.state()["volts"] == supply.state()["amps"] == 0
            assert not any(parts[uid].state()["display_brightness"] for uid in (ids["led"], extra))
            assert not any(parts[ids[kind]].powered for kind in ("servo", "servo-360", "oled", "lcd", "hcsr04", "pot"))
            assert not parts[ids["buzzer-active"]].state()["active"]
            assert not parts[ids["oled"]].state()["on"] and not parts[ids["lcd"]].state()["on"]
            assert not scene._power_flows and not scene._stress_badges
            assert scene.board is None or scene.board.lamps["l"] == 0
            assert all(net.level is None and net.rail_voltage is None for net in window.engine.hub.nets.values())
            assert screens()[:2] == [f"{supply.props['voltage']:.1f} V", "Target"], "While stopped its screens tell what it is set to"

        assert_dark()
        assert window.scene.board.power_note == "VIN · 7 V on Play"
        window._set_supply_control(supply.id, "voltage", 8)
        assert_dark()
        assert supply.props["voltage"] == 8
        window._open_page(window._inspector_page)
        QTest.qWait(90)
        texts = [label.text() for label in window._inspector_page.findChildren(QLabel)]
        assert any(text.startswith("Set to 8.0 V") for text in texts) and texts.count(IDLE) >= 6, texts

        page = window.pins_panel
        window._open_page(page)
        QTest.qWait(90)
        assert page.used == (9, 10, 11, 14) and page.connections[11] == ("LED via 220 Ω",)
        assert page.connections[9] == ("Servo motor",) and not page.readings and "Play" in page.hint
        assert "OC2A" in page.pin_details(11) and len(page.used) + len(page.unused) == len(BOARD_PINS)

        with TemporaryDirectory() as folder:
            image = Path(folder) / "Fade.bin"
            image.write_bytes(AvrAssembler().assemble_to_bytes(FADE, 32768))
            assert window._load_firmware(str(image)) and window.engine.running
            shapes, places, values = set(), set(), {9: set(), 11: set()}
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and min(map(len, values.values())) < 12:
                QTest.qWait(30)
                shapes.add((page.used, page.list.height(), page.width(), window.right.width(),
                            window._status_chip.width()))
                places.add(tuple((pin, rect.getRect()) for pin, rect in page.list._places.items()))
                for pin, seen in values.items():
                    if pin in page.readings:
                        seen.add(page.readings[pin].value)
            assert min(map(len, values.values())) >= 12, values
            assert len(shapes) == 1 and len(places - {()}) == 1, (shapes, places)
            assert page.readings[9].doing.startswith("Servo pulses") and page.readings[9].value.endswith("°")
            assert page.readings[11].doing.startswith("PWM output") and page.readings[14].value.endswith(" V")
            assert supply.state()["volts"] == 8 and parts[extra].state()["display_brightness"]
            assert "8.0 V" in screens()
            assert scene._power_flows and parts[ids["buzzer-active"]].state()["active"]
            window._pause_btn.click()
            QTest.qWait(90)
            assert window.engine.live and supply.state()["volts"] == 8, "Pause keeps the picture"
            assert parts[extra].state()["display_brightness"]
            window._stop_btn.click()
            assert_dark()
            window._load_firmware(str(image))
            QTest.qWait(200)
            assert window.engine.running and parts[extra].state()["display_brightness"]
            window._stop_btn.click()
            assert_dark()

        # A circuit without a board follows Play and Stop too.
        window._delete_part(MCU)
        assert_dark()
        window._play_btn.click()
        QTest.qWait(90)
        assert parts[extra].state()["display_brightness"] and supply.state()["volts"] == 8
        window._stop_btn.click()
        assert_dark()
    finally:
        close_fixture(window)


def check_board_tabs_and_cards(app) -> None:
    window = ghost_window()
    try:
        for index, key in enumerate(("esp32", "esp32-devkit-v4", "esp32s3", "esp32c3")):
            assert window._add_part(f"board:{key}", QPointF(600 + 500 * index, 0))
        app.processEvents()
        row, bar = window._board_row, window._board_tabs
        assert row.isVisible() and bar.count() == 5
        assert all(bar.tabRect(index).width() > bar.fontMetrics().horizontalAdvance(bar.tabText(index))
                   for index in range(bar.count())), "Board names must not be cut off"
        scroll = row.horizontalScrollBar()
        bar.setCurrentIndex(0)
        row.resize(260, row.height())
        app.processEvents()
        assert scroll.maximum() > 0
        scroll.setValue(0)
        center = QPointF(bar.tabRect(0).center())
        app.sendEvent(bar, QWheelEvent(center, QPointF(bar.mapToGlobal(center.toPoint())), QPoint(), QPoint(0, -120),
                                       Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                       Qt.ScrollPhase.NoScrollPhase, False))
        assert scroll.value() > 0 and bar.currentIndex() == 0, "The wheel must scroll the tabs and keep the board"

        window._open_page(window.palette)
        window.palette.show_category(None)
        cards = window.palette.cards
        for width in (320, 430, 560):
            cards.setFixedWidth(width)
            app.processEvents()
            heading, first, second, *_ = window.palette._rows()
            card, columns = first.sizeHint().width(), width // first.sizeHint().width()
            assert 0 <= width - columns * card < 60, "Cards must fill the panel"
            places = [cards.visualItemRect(row) for row in (heading, first, second)]
            assert places[0].bottom() < places[1].top() == places[2].top() and places[1].right() < places[2].left()
    finally:
        close_fixture(window)


def settle(window, seconds=.4) -> None:
    """Let the engine run and the window follow it."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(.005)


def check_body_only(app) -> None:
    """A press takes a part by its drawing and not by the empty corners around it, and no box marks a chosen part."""
    window = ghost_window()
    scene, view = window.scene, window.view
    try:
        for kind, corner in (("led", QPointF(3, 3)), ("button", QPointF(2, 2)), ("servo", QPointF(3, 3))):
            uid = window._add_part(kind, QPointF(560, 120))
            item = scene.part_items[uid]
            view.centerOn(item)
            app.processEvents()
            empty, body = item.mapToScene(corner), item.mapToScene(item.body().boundingRect().center())
            assert scene.item_at_part(empty) is not item, f"{kind}: the empty corner takes the part"
            assert scene.item_at_part(body) is item, f"{kind}: its body does not take the part"
            scene.clearSelection()
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(empty))
            assert not item.isSelected(), kind
            before, at = item.pos(), view.mapFromScene(body)
            QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=at)
            for step in range(1, 5):
                QTest.mouseMove(view.viewport(), at + QPoint(15 * step, 10 * step))
            QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=at + QPoint(60, 40))
            assert item.isSelected() and item.pos() != before, f"{kind} does not follow the pointer"

            image = QImage(item.boundingRect().size().toSize(), QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.translate(-item.boundingRect().topLeft())
            item.paint(painter, QStyleOptionGraphicsItem())
            painter.end()
            spot = (corner - item.boundingRect().topLeft()).toPoint()
            assert image.pixelColor(spot).alpha() == 0, f"{kind}: a box shows around the chosen part"
            scene.clearSelection()
            window._delete_part(uid)
    finally:
        close_fixture(window)


def check_views(app) -> None:
    """The three views share one row with Print, the table counts the parts, and the workspace slides away."""
    from gui.parts_table import parts_rows
    from gui.printout import free_name

    window = ghost_window()
    try:
        tabs = window._canvas_tabs
        assert [tabs.tabText(index) for index in range(tabs.count())] == ["Circuit", "Schematic", "Components", "Diagnostics"]
        for kind, prop in (("resistor", 330), ("resistor", 330), ("resistor", 220), ("led", None), ("breadboard-small", None)):
            uid = window._add_part(kind)
            if prop:
                window.engine.part(uid).set_prop("ohms", prop)
        tabs.setCurrentIndex(2)
        app.processEvents()
        rows = [(row.names, row.component, row.value, row.quantity) for row in parts_rows(window.scene)]
        assert rows == [(("U1",), "Arduino Uno R3", "", 1), (("R1", "R2"), "Resistor", "330 Ω, 0.25 W", 2),
                        (("R3",), "Resistor", "220 Ω, 0.25 W", 1), (("D1",), "LED", "red, 5 mm", 1),
                        ((), rows[-1][1], "", 1)], rows
        table = window._parts_table.table
        assert table.rowCount() == 5 and table.item(1, 1).text() == "R1, R2" and table.item(1, 2).text() == "2"

        with TemporaryDirectory() as folder, patch("gui.main_window.exports_folder", return_value=Path(folder) / "Exports"):
            def save():
                dialog = app.activeModalWidget()
                assert all(box.isChecked() for box in dialog.boxes.values()) and not dialog.open_button.isEnabled()
                for box in dialog.boxes.values():
                    box.setChecked(False)
                assert not dialog.save_button.isEnabled(), "Nothing chosen, nothing to save"
                for box in dialog.boxes.values():
                    box.setChecked(True)
                assert dialog.use_default.isChecked() and dialog.place.text() == str(Path(folder) / "Exports"), dialog.place.text()
                if other:
                    with patch("gui.printout.QFileDialog.getExistingDirectory", return_value=""):
                        dialog.use_other.click()
                    assert not dialog.save_button.isEnabled(), "Another folder needs one"
                    with patch("gui.printout.QFileDialog.getExistingDirectory", return_value=other):
                        dialog.browse.click()
                    assert dialog.place.text() == other
                dialog.save_button.click()
                assert dialog.open_button.isEnabled(), dialog.note.text()
                dialog.reject()

            for other in ("", "", str(Path(folder) / "Mine")):
                QTimer.singleShot(0, save)
                window._print_btn.click()
            assert (Path(folder) / "Mine" / "MyCircuit.pdf").is_file(), "The chosen folder gets the PDF"
            files = sorted((Path(folder) / "Exports").iterdir())
            assert {path.name for path in files} == {"MyCircuit.pdf", "MyCircuit (1).pdf"} and all(path.read_bytes().startswith(b"%PDF-") for path in files), files
            assert files[0].read_bytes().count(b"/Type /Page\n") == 3
            pages = [tuple(map(float, size)) for size in re.findall(rb"/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]", files[0].read_bytes())]
            assert len(pages) == 3 and pages[2][0] < pages[2][1], f"The table is laid out for an upright page: {pages}"
            if (reader := shutil.which("pdftotext")) is not None:
                text = subprocess.run((reader, "-f", "3", str(files[0]), "-"), capture_output=True, timeout=30).stdout.decode()
                assert all(word in text for word in ("Quantity", "Value", "220 Ω, 0.25 W", "Page 3 of 3")), text
            assert not free_name(files[0].parent, files[0].stem).exists()

        tabs.setCurrentIndex(0)
        drawer = window._drawer
        width, wide = drawer.width(), window.view.width()
        drawer.handle.click()
        QTest.qWait(400)
        assert drawer.width() == 0 and drawer.handle.isVisible() and window.view.width() > wide + width - 40
        assert window.rect().contains(drawer.handle.geometry())
        drawer.handle.click()
        QTest.qWait(400)
        assert drawer.width() == width and window.right.isVisible()
    finally:
        close_fixture(window)


def check_wire_colors(app) -> None:
    from gui import wire_colors

    window = ghost_window()
    try:
        assert len(wire_colors.saved_colors()) == 10
        resistor = window._add_part("resistor", QPointF(700, 200))
        uid = window.scene.wire((MCU, "13"), (resistor, "1"))
        wire = window.scene.wire_items[uid]
        spot = QPointF(*window.scene._routes[uid][1])

        entries = {}

        def exec_menu(menu, _pos):
            colors = next(action.menu() for action in menu.actions() if action.text() == "Wire color")
            entries.update({action.text(): action for action in colors.actions()})
            return entries[wanted]

        with patch("main.qt.combo_popup.GlassMenu.exec", exec_menu):
            for wanted, color in (("Purple", "#8a4fc4"), ("Automatic color", None)):
                event = QGraphicsSceneContextMenuEvent(QEvent.Type.GraphicsSceneContextMenu)
                event.setScenePos(spot)
                window.scene.contextMenuEvent(event)
                assert wire.color_override == (QColor(color) if color else None), wanted
        assert list(entries)[:10] == [name for name, _ in wire_colors.DEFAULTS] and "Edit colors…" in entries

        # A wire is only its own color, also black on the dark map and white on the light one: no outline.
        image = QImage(60, 20, QImage.Format.Format_RGB32)
        for color in ("#000000", "#ffffff", "#e02020"):
            for ground in ("#2a2b2d", "#ffffff"):
                image.fill(QColor(ground))
                line = QPainterPath(QPointF(0, 10))
                line.lineTo(60, 10)
                with QPainter(image) as painter:
                    wire._paint_trace(painter, line, QColor(color))
                low, high = sorted((QColor(color).lightnessF(), QColor(ground).lightnessF()))
                assert all(low - .01 <= QColor(image.pixel(30, y)).lightnessF() <= high + .01 for y in range(20)), (color, ground)

        dialog = wire_colors.WireColorsDialog(window)
        with patch.object(dialog, "_ask", return_value=QColor("#123456")):
            dialog._add()
        dialog._rename("Night")
        dialog.name.editingFinished.emit()
        assert wire_colors.saved_colors()[-1] == ("Night", "#123456") and len(wire_colors.saved_colors()) == 11
        dialog.rows.setCurrentRow(0)
        dialog._delete()
        assert "Black" not in dict(wire_colors.saved_colors())
        theme.saved_settings().setValue(wire_colors.SETTING, "broken")
        assert len(wire_colors.saved_colors()) == 10, "A list that cannot be read becomes the ten defaults"
        dialog._fill(wire_colors.DEFAULTS)
        assert not theme.saved_settings().contains(wire_colors.SETTING)
    finally:
        close_fixture(window)


def check_whole_pictures() -> None:
    """No component's picture is cut off, on its card or in the Components table."""
    from gui.component_library import CATEGORIES, _thumbnail

    for kind in (kind for kinds in CATEGORIES.values() for kind in kinds):
        for size in ((80, 44), (118, 65)):
            image = _thumbnail(kind, "dark", *size)[1].pixmap(*size).toImage()
            wide, high = image.width() - 1, image.height() - 1
            assert (wide + 1, high + 1) in (size, (2 * size[0], 2 * size[1]))
            edge = {image.pixelColor(x, y).name() for y in range(high // 4, high * 3 // 4) for x in (1, wide - 1)}
            edge |= {image.pixelColor(x, y).name() for x in range(wide // 4, wide * 3 // 4) for y in (1, high - 1)}
            assert len(edge) == 1, f"{kind} touches the edge of its cell at {size}"


def check_breadboard_pitch() -> None:
    """Every pin that can stand in a breadboard is a whole number of holes from its neighbors."""
    scene = CircuitScene()
    for index, kind in enumerate(CATALOG):
        scene.add_part(create_part(kind, kind), QPointF(1500 * index, 0))
    names = {scene.add_board(key, QPointF(1500 * index, 2000)): key for index, key in enumerate(ESP_BOARDS)}
    for uid, item in (*scene.part_items.items(), *((uid, scene.boards[uid]) for uid in names)):
        name = names.get(uid, uid)
        pads = [pad.pos for pad in item.pads()]
        if not item.PLUGS and not name.startswith("breadboard"):
            continue
        for pos in pads:
            steps = [(pos.x() - pads[0].x()) / PITCH, (pos.y() - pads[0].y()) / PITCH]
            assert all(abs(step - round(step)) < .01 for step in steps), f"{name}: a pin is {steps} holes away"
    for item in scene.part_items.values():
        if isinstance(item, ICItem) or item.part.KIND in ("dht11", "hcsr04"):
            check_legs(item)


def check_legs(item) -> None:
    """Every drawn leg ends in the middle of its hole, and nothing is drawn between two legs."""
    image = QImage((item.wire_body().size() * 4).toSize(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.scale(4, 4)
        item.draw_body(painter, item.wire_body())
    for pad in item.pads():
        here = [image.pixelColor((pad.pos * 4).toPoint() + QPoint(across, 0)).alpha() for across in (-5, 0, 5, -30, 30)]
        assert min(here[:3]) > 200 and max(here[3:]) < 30, f"{item.part.KIND} pin {pad.name}: {here}"


def ic_circuit(window):
    """The owner's circuit: a 74HC32 in a breadboard, and a button with a pull-down resistor on its first input."""
    add = window._add_part
    names = {"board": add("breadboard-tiny", QPointF(600, 300)), "psu": add("dc-supply", QPointF(100, 60)),
             "button": add("button", QPointF(700, 60)), "pull": add("resistor", QPointF(950, 80))}
    names["ic"], board = add("ic-74hc32", QPointF(300, 400)), names["board"]
    ic = window.scene.part_items[names["ic"]]
    window.view.fitInView(window.scene.itemsBoundingRect(), Qt.AspectRatioMode.KeepAspectRatio)
    QApplication.processEvents()
    take = ic.mapToScene(ic.body().boundingRect().center())
    start, end = (window.view.mapFromScene(point) for point in (take, take + QPointF(332, -28)))
    QTest.mousePress(window.view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    for step in range(1, 11):
        QTest.mouseMove(window.view.viewport(), start + (end - start) * step / 10)
    QTest.mouseRelease(window.view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    wires = {"vcc": (("psu", "V+"), ("board", "J3")), "gnd": (("psu", "GND"), ("board", "A9")),
             "feed": (("psu", "V+"), ("button", "P")), "signal": (("button", "C2"), ("board", "A3")),
             "to pull": (("button", "C"), ("pull", "1")), "down": (("pull", "2"), ("psu", "GND"))}
    for name, ends in wires.items():
        assert window.scene.wire(*((names[part], pin) for part, pin in ends)), name
    ids = {name: next(uid for uid, signature in window.scene.wire_signatures.items()
                      if set(signature) == {(names[part], pin) for part, pin in ends}) for name, ends in wires.items()}
    return names, ids, board


def check_plugged_parts(app) -> None:
    """A part dropped on a breadboard stands in its holes, moves with it, and is wired through it in the schematic."""
    window = ghost_window()
    scene = window.scene
    try:
        names, _, board = ic_circuit(window)
        ic = names["ic"]
        joints = {pin[1]: hole[1] for pin, hole in scene._joints if pin[0] == ic}
        assert len(joints) == 14 and joints["1"] == "E3" and joints["GND"] == "E9" and joints["VCC"] == "F3", joints
        nets = window.engine.hub.term_net
        assert nets[ic, "1"] == nets[names["button"], "C"] and nets[ic, "VCC"] == nets[names["psu"], "V+"]
        window._canvas_tabs.setCurrentIndex(1)
        app.processEvents()
        drawn = scene.nets()
        assert drawn[ic, "GND"] == drawn[names["psu"], "GND"] != drawn[ic, "VCC"] == drawn[names["psu"], "V+"]
        assert len(window._schematic_canvas.viewport.scene.nets) == 3, "The schematic must draw 5 V, GND and the signal"
        window._canvas_tabs.setCurrentIndex(0)

        spot = scene.part_items[ic].pos() - scene.part_items[board].pos()
        item = scene.part_items[board]
        window.view.centerOn(item)
        app.processEvents()
        at = window.view.mapFromScene(item.mapToScene(QPointF(270, 200)))
        QTest.mousePress(window.view.viewport(), Qt.MouseButton.LeftButton, pos=at)
        for step in range(1, 5):
            QTest.mouseMove(window.view.viewport(), at + QPoint(15 * step, 10 * step))
        QTest.mouseRelease(window.view.viewport(), Qt.MouseButton.LeftButton, pos=at + QPoint(60, 40))
        app.processEvents()
        assert scene.part_items[board].pos() != QPointF(600, 300), "The breadboard did not move"
        assert scene.part_items[ic].pos() - scene.part_items[board].pos() == spot, "The IC stayed behind"
        assert {pin[1]: hole[1] for pin, hole in scene._joints if pin[0] == ic} == joints

        data = schematic.circuit_snapshot(scene)
        again = schematic.restore_circuit(data)
        assert set(again._joints) == set(scene._joints)
    finally:
        close_fixture(window)


def check_led_legs(app) -> None:
    """The anode has the longer leg, and an LED of an older project keeps what it was joined to."""
    led = make_part_item(create_part("led", "led"))
    anode, cathode = led.pad_named("A").pos, led.pad_named("K").pos
    assert anode.y() - cathode.y() == PITCH == cathode.x() - anode.x()

    for angle, mirrored, hole in product((0, 45, 90, 180, 270), (False, True), ("C6", "E6", "G4", "J7")):
        scene = CircuitScene(board_key=None)
        scene.add_part(create_part("breadboard-small", "bb"), QPointF(0, 0))
        board = scene.part_items["bb"]
        led.setRotation(angle)
        led.set_mirrored(mirrored)
        turn = led.sceneTransform()
        turn = QTransform(turn.m11(), turn.m12(), turn.m21(), turn.m22(), 0, 0)
        old = {name: turn.map(QPointF(*spot) - QPointF(30, 35)) for name, spot in (("A", (20, 65)), ("K", (35, 65)))}
        if angle % 90:
            old = dict(zip(old, on_pitch(old.values())))
        place = board.mapToScene(board.pad_named(hole).pos) - old["K"] - QPointF(30, 35)
        held = {name: scene.hole_under(place + QPointF(30, 35) + spot, scene.breadboards()) for name, spot in old.items()}
        data = schematic.circuit_snapshot(scene)
        data["parts"].append({"id": "led", "kind": "led", "props": {}, "rotation": angle, "mirrored": mirrored, "position": list(place.toTuple())})
        data["drawings"] = 3
        again = schematic.restore_circuit(data)
        nets = again.nets()
        for name, end in held.items():
            if end is not None:
                assert nets.get(("led", name)) == nets.get(end) != None, (angle, mirrored, hole, name)  # noqa: E711
        both = [end for end in held.values() if end]
        strips = {nets[end] for end in both}
        assert len(strips) == len(both) or nets[("led", "A")] == nets[("led", "K")], "Its legs were joined by the move"


def check_touching_pins(app) -> None:
    """Two parts whose pins lie on each other are joined without a wire, and a part that is dropped close by goes there."""
    window = ghost_window()
    try:
        scene, view, hub = window.scene, window.view, window.engine.hub
        led, resistor = window._add_part("led", QPointF(900, 200)), window._add_part("resistor", QPointF(1000, 400))
        window.show()
        view.frame_board()
        app.processEvents()

        def place(uid, pin):
            item = scene.part_items[uid]
            return item.mapToScene(item.pad_named(pin).pos)

        def drag(uid, shift):
            item = scene.part_items[uid]
            start = item.mapToScene(item.wire_body().center())
            points = [view.mapFromScene(start + shift * step / 6) for step in range(7)]
            QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, points[0])
            for point in points[1:]:
                move = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(view.viewport().mapToGlobal(point)),
                                   Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                app.sendEvent(view.viewport(), move)
            QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, points[-1])
            QTest.qWait(60)

        assert not scene._joints
        drag(resistor, place(led, "K") - place(resistor, "1") + QPointF(4, 3))
        assert place(resistor, "1") == place(led, "K") and set(scene._joints) == {((resistor, "1"), (led, "K"))}, (scene._joints, place(resistor, "1"), place(led, "K"))
        assert not scene.wire_items and hub.term_net[(led, "K")] == hub.term_net[(resistor, "1")], "Touching pins must conduct"
        assert scene.nets()[(led, "K")] == scene.nets()[(resistor, "1")] and scene.wired_to(led) == [resistor]
        assert place(led, "A") != place(resistor, "2") and scene.plugged((led, "K")) and not scene.in_holes()
        window._canvas_tabs.setCurrentWidget(window._schematic_tab)
        app.processEvents()
        assert len(window._schematic_canvas.viewport.scene.nets) == 1, "The schematic must show it too"
        window._canvas_tabs.setCurrentWidget(window.view)
        again = schematic.restore_circuit(window._circuit_snapshot())
        assert again._joints == scene._joints
        drag(resistor, QPointF(60, 45))
        assert not scene._joints and hub.term_net.get((led, "K")) is None or (
            hub.term_net[(led, "K")] != hub.term_net[(resistor, "1")]), "Taken apart they are not joined"

        # A part can stand right on a board's pins.
        board = scene.board
        item = scene.part_items[led]
        for pin, other in (("13", "GND1"), ("5V", None)):
            spot = board.mapToScene(board.pad_named(pin).pos)
            item.setPos(scene.snap(item.pos() + spot - place(led, "A")))
            scene._route_wires()
            assert ((led, "A"), (MCU, pin)) in scene._joints
            assert hub.term_net[(led, "A")] == hub.term_net[(MCU, board.pad_named(pin).terminal)]
    finally:
        close_fixture(window)


def check_pin_tags(app) -> None:
    """The name of a pin has a background of its own, lies in view and does not cover the pin, on every part and at every size."""
    from gui import canvas_items

    def contrast(a, b):
        light = [.2126 * c.redF() ** 2.2 + .7152 * c.greenF() ** 2.2 + .0722 * c.blueF() ** 2.2 + .05 for c in (a, b)]
        return max(light) / min(light)

    scene = CircuitScene(board_key=None)
    for mode in ("light", "dark"):
        theme.apply_application_theme(app, mode)
        assert contrast(QColor(theme.Theme.BG_DARKEST), QColor(theme.Theme.TEXT_BRIGHT)) > 7, mode
        for kind in ("neopixel-strip-4", "led", "servo", "resistor", "breadboard-tiny", "tft-gmt130", "ic-74hc595"):
            for angle, zoom in product((0, 90), (.4, 1, 5)):
                item = canvas_items.make_part_item(create_part(kind, "part"))
                scene.addItem(item)
                item.setRotation(angle)
                pad = item.pads()[0]
                spot = item.mapToScene(pad.pos)
                view = QRectF(0, 0, 800 / zoom, 600 / zoom)
                view.moveCenter(spot)
                image = QImage(800, 600, QImage.Format.Format_ARGB32_Premultiplied)
                image.fill(QColor("#ffffff"))  # the worst ground there is for white text
                boxes = []
                rounded = QPainter.drawRoundedRect
                with patch.object(QPainter, "drawRoundedRect", lambda painter, box, *rest: (
                        boxes.append(painter.worldTransform().mapRect(box)), rounded(painter, box, *rest))[1]), QPainter(image) as painter:
                    painter.scale(zoom, zoom)
                    painter.translate(-view.topLeft())
                    canvas_items.paint_pin_label(painter, item, pad, view)
                box, = boxes
                assert QRectF(0, 0, 800, 600).contains(box) and 15 < box.height() < 50, (kind, zoom, box)
                assert not box.contains(QPointF(400, 300)), (kind, angle, zoom)
                assert image.pixelColor(int(box.left() + 4), int(box.center().y())) == QColor(theme.Theme.BG_DARKEST)
                scene.removeItem(item)
    theme.apply_application_theme(app)


def check_hops_under_parts() -> None:
    """Wires pass under a part, and so do their hops and their charges."""
    scene = CircuitScene(board_key=None)
    scene.add_part(create_part("tft-gmt130", "tft"), QPointF(0, 0))
    for index, spot in enumerate(((-200, 100), (300, 100), (40, -200), (40, 400))):
        scene.add_part(create_part("resistor", f"r{index}"), QPointF(*spot))
    middle = scene.part_items["tft"].wire_body().center()
    x, y = (round(value / GRID) * GRID for value in middle.toTuple())
    scene.wire(("r0", "2"), ("r1", "1"), waypoints=[(-100, y), (250, y)])
    scene.wire(("r2", "1"), ("r3", "1"), waypoints=[(x, -150), (x, 350)])

    def picture():
        image = QImage(60, 60, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            scene.render(painter, QRectF(0, 0, 60, 60), QRectF(x - 15, y - 15, 30, 30))
        return image

    crossed = picture()
    assert any(wire.has_bridges for wire in scene.wire_items.values())
    for wire in scene.wire_items.values():
        for elapsed in range(4):
            wire.set_flow(("+", 1), elapsed / 6)
            assert picture() == crossed, "A charge shows on top of a display"
    for uid in list(scene.wire_items):
        scene.remove_wire(uid)
    assert picture() == crossed, "A hop shows on top of a display"


def check_part_card(app) -> None:
    """Everything on the card of a chosen part fits in its width, on a wide and on a narrow map."""
    window = ghost_window()
    try:
        window.show()
        card, view = window._part_card, window.view
        for width in (1500, 900):
            window.resize(width, 800)
            app.processEvents()
            for kind in CATALOG:
                if kind.startswith("breadboard"):
                    continue
                part = create_part(kind, "part")
                if kind in ("sd-card", "tft-touch"):
                    part.set_prop("folder", "C:/Users/somebody/Documents/_MCUFlasherByNaph_src/Cloud/OS/.components/sd_card")
                card.show_part(None)
                card.show_part(part)
                first = card.height()  # an assistant can keep the window from its next look at the card for long
                for _ in range(3):
                    app.processEvents()
                assert abs(card.height() - card._room().height()) <= 2 and first >= card.height() - 20, (  # a text may still wrap
                    kind, first, card.height(), card._room(), "The rows did not fit")
                holder = card.panel._holder
                assert holder.minimumSizeHint().width() <= card.width() <= view.viewport().width(), (
                    kind, holder.minimumSizeHint().width(), card.width())
                assert holder.width() <= card.panel.scroll.viewport().width(), kind
        with TemporaryDirectory() as folder:  # an empty field names the project's own place for the card
            part = create_part("sd-card", "part")
            part.files = PartFiles(lambda: Path(folder))
            card.show_part(None)
            card.show_part(part)
            app.processEvents()
            card.refresh(True)
            field = card.panel.findChild(FolderField)
            assert field.placeholderText().endswith("sd_card") and field.toolTip() == str(part.usual_folder()), (field.placeholderText(), field.toolTip())
        card.show_part(None)
    finally:
        close_fixture(window)


def check_slanted_parts(app) -> None:
    """R turns a part by 45°. Its pins stay on the wiring grid, its leads reach a breadboard's holes, and it is saved so."""
    window = ghost_window()
    scene, view = window.scene, window.view
    try:
        board = window._add_part("breadboard", QPointF(600, 300))
        led = window._add_part("led", QPointF(700, 60))
        chip = window._add_part("ic-ne555", QPointF(860, 60))
        supply = window._add_part("dc-supply", QPointF(100, 100))
        wire = scene.wire((supply, "V+"), (led, "A"))
        view.setFocus()

        def press(uid, *keys):
            scene.clearSelection()
            scene.part_items[uid].setSelected(True)
            for modifier in keys:
                QTest.keyClick(view, Qt.Key.Key_R, modifier)
            QTest.qWait(35)
            return scene.part_items[uid].rotation()

        plain, shift = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier
        assert press(led, plain) == 45 and press(led, shift, shift) == 315 and press(led, plain, plain) == 45
        assert press(chip, plain) == 45 and press(board, plain) == 90 and press(board, shift) == 0
        route = scene._routes[wire]
        assert route[-1] == scene._terminal_point((led, "A")), "The wire lost the slanted pin"
        assert all(a[0] == b[0] or a[1] == b[1] for a, b in zip(route, route[1:])), route

        item = scene.part_items[led]
        hole = scene.part_items[board].mapToScene(scene.part_items[board].pad_named("C5").pos)
        near = item.pos() + hole + QPointF(4, -3) - QPointF(*scene._terminal_point((led, "A")))
        item.setPos(scene._onto_holes(item, near))
        scene._route_wires()
        places = {pin[1]: to[1] for pin, to in scene._joints}
        assert places["A"] == "C5" and places["K"][1:] in ("4", "6"), places
        item = scene.part_items[chip]
        item.setPos(scene.part_items[board].pos() + QPointF(150, 60))
        scene._route_wires()
        assert not [pin for pin, _ in scene._joints if pin[0] == chip], "An IC stands slanted in a breadboard"

        data = schematic.circuit_snapshot(scene)
        again = schematic.restore_circuit(data)
        assert schematic.circuit_snapshot(again) == data and set(again._joints) == set(scene._joints)
        for wrong in ({**data, "parts": [{**row, "rotation": 30} for row in data["parts"]]},
                      {**data, "parts": [{**row, "rotation": 45} for row in data["parts"] if row["id"] == board]}):
            try:
                schematic.restore_circuit({**wrong, "wires": []})
            except ValueError:
                continue
            raise AssertionError("A project with a turn that no part has was opened")
    finally:
        close_fixture(window)


def check_button_flow(app) -> None:
    """Pressing a button turns the charge on its signal wires, and never the color of any wire."""
    window = ghost_window()
    window._replace_project(new_project())  # without a board there is nothing to compile
    scene = window.scene
    try:
        names, wires, _ = ic_circuit(window)
        button = scene.part_items[names["button"]]
        window.view.fitInView(scene.itemsBoundingRect(), Qt.AspectRatioMode.KeepAspectRatio)

        def look():
            settle(window)
            return ({name: (scene._power_flows.get(uid) or " ")[0] for name, uid in wires.items()},
                    {name: scene.wire_items[uid].trace_color().name() for name, uid in wires.items()})

        def right_click():
            at = window.view.mapFromScene(button.mapToScene(button.body().boundingRect().center()))
            event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at, window.view.viewport().mapToGlobal(at))
            QApplication.sendEvent(window.view.viewport(), event)

        _, colors = look()
        window._play()
        for press, release in ((lambda: window.engine.press(names["button"], True),
                                lambda: window.engine.press(names["button"], False)), (right_click, right_click)):
            flows, now = look()
            assert flows["signal"] == flows["to pull"] == flows["down"] == "−" and now == colors, (flows, now)
            press()
            flows, now = look()
            assert flows["signal"] == flows["to pull"] == "+" and flows["down"] == "−" and now == colors, (flows, now)
            release()
        flows, _ = look()
        assert flows["signal"] == "−" and not button.part.is_down
        right_click()
        settle(window)
        assert button.part.held and button.part.is_down
        window._stop_simulation()
        settle(window)
        assert not button.part.held and not button.part.is_down, "Stop leaves the button held"
    finally:
        close_fixture(window)


def check_board_inputs() -> None:
    """Every pin of every board: a button's wire shows what holds the pin, the chip's own pull too, and the sketch reads the same."""
    for key in ("uno", *ESP_BOARDS):
        scene, engine = CircuitScene(board_key=key), SimulatorEngine()
        engine.configure_boards({MCU: key})
        pins = ESP_BOARDS[key].gpio_pins if key != "uno" else range(2, 20)  # the USB chip holds D0 and D1 of an Uno
        ground = next(pad.name for pad in scene.board.pads() if pad.name.startswith("GND"))
        for number, pin in enumerate(pins):
            button = create_part("button", f"b{pin}")
            engine.add_part(button)
            scene.add_part(button, QPointF(900 + 150 * (number % 6), 150 * (number // 6)))
        named = {pin: next(pad.name for pad in scene.board.pads() if str(pad.name) == str(pin)) for pin in pins}
        ids = {pin: scene.wire((MCU, named[pin]), (f"b{pin}", "P"), free=True) for pin in pins}
        assert all(ids.values()) and all(scene.wire((f"b{pin}", "C"), (MCU, ground), free=True) for pin in pins), (key, ids)
        scene.update_power_flows()
        engine.set_wires(scene.engine_wires())
        engine.set_live(True)
        engine.set_usb_power((MCU,))
        clock, looks, every = 0, 0, sum(1 << pin for pin in pins)
        for mode, sign in (("in", None), ("pullup", "+"), ("pulldown", "−"), ("in", None)):
            if key == "uno" and mode == "pulldown":
                continue  # its chip has none
            for pressed in (False, True):
                for pin in pins:
                    engine.part(f"b{pin}").set_pressed(pressed)
                    if key == "uno":
                        engine.hub.mcu_update(pin, mode=mode, pull=mode == "pullup")
                if key != "uno":
                    clock += 5_000_000
                    engine.apply_esp_gpio(clock, 0, 0, every * (mode == "pullup"), every * (mode == "pulldown"), {})
                    high, low, _ = engine.esp_inputs()
                scene.refresh_wires(engine.hub, float(looks := looks + 1))
                for pin in pins:
                    net = engine.hub.nets[engine.hub.term_net[MCU, pin]]
                    flow, held = scene._power_flows.get(ids[pin]), "−" if pressed else sign
                    assert (flow[0] if flow else None) == held and (net.loose is None) == (held is not None), (key, pin, mode, pressed, flow)
                    if held is not None:
                        assert engine.hub.input_level(net) == (held == "+"), (key, pin, mode, pressed)
                        assert key == "uno" or (high >> pin & 1, low >> pin & 1) == ((1, 0) if held == "+" else (0, 1)), (key, pin, mode, pressed)


def check_flow_direction() -> None:
    """Power, ground and what a board writes go out to the parts, and what it reads comes in from them."""
    scene, engine = CircuitScene(), SimulatorEngine()
    kinds = ("dc-supply", "servo", "dht22", "hcsr04", "oled", "pot", "button", "resistor", "ic-74hc32")
    for number, kind in enumerate(kinds):
        part = create_part(kind, kind)
        engine.add_part(part)
        scene.add_part(part, QPointF(700 + 300 * (number % 3), 300 * (number // 3)))
    out = {"supply ground": (("dc-supply", "GND"), (MCU, "GND1")), "supply": (("dc-supply", "V+"), (MCU, "5V")),
           "ground": ((MCU, "GND2"), ("servo", "GND")), "power": ((MCU, "5V"), ("servo", "VCC")),
           "servo": ((MCU, 9), ("servo", "SIG")), "trigger": ((MCU, 7), ("hcsr04", "TRIG")),
           "display": ((MCU, 18), ("oled", "SDA")), "gate input": ((MCU, 13), ("ic-74hc32", "1")),
           "pull-up": ((MCU, "5V"), ("resistor", "1")), "pull-up to pin": (("resistor", "2"), (MCU, 2)),
           "button ground": ((MCU, "GND2"), ("button", "C"))}
    into = {"data": (("dht22", "DATA"), (MCU, 2)), "echo": (("hcsr04", "ECHO"), (MCU, 6)),
            "wiper": (("pot", "W"), (MCU, 14)), "button": (("button", "P"), (MCU, 4)),
            "gate output": (("ic-74hc32", "3"), (MCU, 5))}
    rails = {f"{kind} {pin}": ((MCU, "5V" if pin == "VCC" else "GND2"), (kind, pin))
             for kind in ("dht22", "hcsr04", "oled", "pot", "ic-74hc32") for pin in ("VCC", "GND")}
    wires = {**out, **into, **rails}
    # Half of them are drawn from the far end: the direction belongs to the circuit, not to the drawing.
    ids = {name: scene.wire(*(ends[::-1] if number % 2 else ends)) for number, (name, ends) in enumerate(wires.items())}
    assert all(ids.values()), ids
    scene.update_power_flows()
    engine.set_wires(scene.engine_wires())
    engine.set_live(True)
    engine.set_usb_power((MCU,))
    hub, elapsed = engine.hub, iter(range(1, 99))
    for pin in (7, 9, 13):
        hub.mcu_update(pin, mode="out", level=1)
    for pin in (4, 18):
        hub.mcu_update(pin, mode="pullup", pull=True)

    def flows() -> dict:
        scene.refresh_wires(hub, float(next(elapsed)))
        return {name: scene._power_flows.get(uid) for name, uid in ids.items()}

    def check(signs, seen) -> None:
        for number, name in enumerate(wires):
            sign = signs.get(name, "−" if "ground" in name or "GND" in name else "+")
            assert seen[name] == (sign, -1 if number % 2 else 1), (name, seen[name])

    engine.part("hcsr04").pings += 1  # a measurement lasts a few milliseconds
    check({}, flows())
    hub.mcu_update(7, level=0)
    seen = flows()
    assert seen["echo"] is seen["trigger"] is None, "Nothing moves between two measurements"
    engine.part("button").press(True)
    assert flows()["button"][0] == "−", "A pressed button brings the ground in"
    assert flows()["button"][1] == (-1 if list(wires).index("button") % 2 else 1)


def check_data_charges() -> None:
    """The charges on SCK and SDA are bits that the sketch sent, also behind a level shifter, and each keeps its sign."""
    scene, engine = CircuitScene(), SimulatorEngine()
    for number, kind in enumerate(("ic-74hc4050", "tft-gmt130")):
        part = create_part(kind, kind)
        engine.add_part(part)
        scene.add_part(part, QPointF(700 + 500 * number, 0))
    shifter, display = "ic-74hc4050", "tft-gmt130"
    ends = {"clock": ((MCU, 13), (shifter, "3")), "data": ((MCU, 11), (shifter, "5")),
            "clock out": ((shifter, "2"), (display, "SCK")), "data out": ((display, "SDA"), (shifter, "4")),
            "command": ((MCU, 10), (display, "DC")), "reset": ((MCU, 9), (display, "RES")),
            "power": ((MCU, "3V3"), (shifter, "VCC")), "ground": ((MCU, "GND1"), (shifter, "GND")),
            "display power": ((MCU, "3V3"), (display, "VCC")), "display ground": ((MCU, "GND2"), (display, "GND"))}
    ids = {name: scene.wire(*pair) for name, pair in ends.items()}
    assert all(ids.values()), ids
    engine.set_wires(scene.engine_wires())
    engine.load_firmware(Path(__file__).with_name("sketches") / "tft.hex")
    engine.start()
    scene.update_power_flows()
    for frame in range(1, 7):
        engine.run_slice(16_000_000 // 60)
        scene.refresh_wires(engine.hub, frame / 60)
    labels = {name: (scene._power_flows.get(uid) or " ")[0] for name, uid in ids.items()}
    assert labels["clock"] is labels["clock out"] and labels["data"] is labels["data out"], labels
    assert isinstance(labels["data"], BitTrain) and labels["clock"].bits == "10", labels
    assert labels["power"] == "+" and labels["ground"] == "−" and not isinstance(labels["command"], BitTrain), labels

    class Painter:
        def drawPixmap(self, point, badge):
            seen.append((point.toTuple(), "+" if badge is plus else "−"))

    # One byte over and over, on a wire that is drawn from the pin and on one that is drawn towards it.
    plus = _flow_badge("+", _resolution(1))
    everywhere = QRectF(-9999, -9999, 19999, 19999)
    for name in ("data", "data out"):
        wire, train = scene.wire_items[ids[name]], BitTrain("10110010", 0)
        direction = scene._power_flows[ids[name]][1]
        assert direction == (-1 if name == "data out" else 1), (name, direction)
        for frame in range(400):  # over six seconds, so that charges travel the whole wire
            seconds = 60 + frame / 60
            train.advance(int(seconds * 1.5))
            wire._hidden = []  # a piece under a part has none, see check_hops_under_parts
            wire.set_flow((train, direction), seconds)
            seen = []
            wire.paint_flow(Painter(), everywhere)
            signs = "".join(sign for _, sign in (seen if direction > 0 else seen[::-1]))[::-1]  # the first one sent comes first
            assert signs in "+−++−−+−" * 20, (name, frame, signs)
            assert len(signs) >= 4, (name, signs)
    # Nothing is sent any more: the wires show their levels again.
    scene.refresh_wires(engine.hub, 3.0)
    assert not any(isinstance((scene._power_flows.get(uid) or " ")[0], BitTrain) for uid in ids.values())


def check_alternating_charges() -> None:
    """The two sides of an AC supply trade + and − with the wave, and a bridge makes a fixed + and − of them."""
    def rectifier(*, bridge, board=False):
        scene, engine = CircuitScene(board_key="esp32s3" if board else None), SimulatorEngine(usb_power=False)
        if board:
            engine.configure_boards({MCU: "esp32s3"})
        kinds = {"ac": "ac-supply", "load": "resistor", "store": "capacitor-electrolytic", "a": "diode",
                 **({"b": "diode", "c": "diode", "d": "diode"} if bridge else {})}
        for number, (uid, kind) in enumerate(kinds.items()):
            part = create_part(kind, uid)
            engine.add_part(part)
            scene.add_part(part, QPointF(300 * (number % 3), 300 * (number // 3)))
        line, neutral = ("ac", "V~"), ("ac", "GND")
        ends = {"line": (line, ("a", "A")), "plus": (("a", "K"), ("store", "+")), "out": (("a", "K"), ("load", "1"))}
        if bridge:
            ends |= {"neutral": (neutral, ("b", "A")), "join": (("b", "K"), ("a", "K")), "back": (line, ("c", "K")),
                     "fourth": (neutral, ("d", "K")), "return": (("c", "A"), ("load", "2")), "base": (("d", "A"), ("load", "2")),
                     "minus": (("store", "-"), ("load", "2"))}
            if board:  # the bridge's minus is a board's ground now, which the AC supply does not share
                ends |= {"feed": (("load", "1"), (MCU, "VIN")), "ground": (("load", "2"), (MCU, "GND"))}
        else:
            ends |= {"return": (neutral, ("load", "2")), "minus": (neutral, ("store", "-"))}
        ids = {name: scene.wire(*pair) for name, pair in ends.items()}
        assert all(ids.values()), ids
        scene.update_power_flows()
        engine.set_wires(scene.engine_wires())
        engine.set_live(True)
        for _ in range(200):
            engine.run_idle(.002)
            engine.advance_stress(.002)
        seen = {}
        for frame in range(60):  # two seconds at 30 pictures each
            scene.refresh_wires(engine.hub, frame / 30)
            for name, uid in ids.items():
                seen.setdefault(name, []).append((scene._power_flows.get(uid) or " ")[0])
        return seen

    seen = rectifier(bridge=True)
    assert set(seen["line"]) == set(seen["neutral"]) == {"+", "−"}
    assert all(one != other for one, other in zip(seen["line"], seen["neutral"])), "The two sides are never alike"
    turns = sum(one != other for one, other in zip(seen["line"], seen["line"][1:]))
    assert 3 <= turns <= 8, f"{turns} changes in two seconds: slow enough to see"
    assert set(seen["plus"]) == set(seen["out"]) == {"+"}, (seen["plus"], seen["out"])
    assert set(seen["return"]) == set(seen["minus"]) == {"−"}
    seen = rectifier(bridge=True, board=True)
    assert set(seen["line"]) == set(seen["neutral"]) == {"+", "−"}
    assert all(set(seen[name]) == {"+"} for name in ("plus", "join", "out", "feed")), seen
    assert all(set(seen[name]) == {"−"} for name in ("return", "minus", "ground")), seen
    seen = rectifier(bridge=False)
    assert set(seen["line"]) == {"+", " "}, "One diode only lets half of the wave through"
    assert set(seen["out"]) == {"+"} and set(seen["return"]) == {"−"}, (seen["out"], seen["return"])


def check_transformer_charges() -> None:
    """A mains adapter: the charges of the secondary go to and fro, and behind the bridge there is a fixed + and −."""
    scene, engine = CircuitScene(board_key=None), SimulatorEngine(usb_power=False)
    kinds = {"ac": "ac-supply", "t": "transformer", "a": "diode", "b": "diode", "c": "diode", "d": "diode",
             "store": "capacitor-electrolytic", "load": "resistor"}
    for number, (uid, kind) in enumerate(kinds.items()):
        part = create_part(kind, uid, {"voltage": 230.0} if kind == "ac-supply" else {"ohms": 100.0} if kind == "resistor" else None)
        engine.add_part(part)
        scene.add_part(part, QPointF(300 * (number % 3), 300 * (number // 3)))
    ends = {"line": (("ac", "V~"), ("t", "P1")), "neutral": (("ac", "GND"), ("t", "P2")),
            "top": (("t", "S1"), ("a", "A")), "bottom": (("t", "S2"), ("b", "A")), "join": (("b", "K"), ("a", "K")),
            "back": (("t", "S1"), ("c", "K")), "fourth": (("t", "S2"), ("d", "K")), "plus": (("a", "K"), ("store", "+")),
            "out": (("a", "K"), ("load", "1")), "return": (("c", "A"), ("load", "2")), "base": (("d", "A"), ("load", "2")),
            "minus": (("store", "-"), ("load", "2"))}
    ids = {name: scene.wire(*pair) for name, pair in ends.items()}
    assert all(ids.values()), ids
    scene.update_power_flows()
    engine.set_wires(scene.engine_wires())
    engine.set_live(True)
    for _ in range(300):
        engine.run_idle(.002)
        engine.advance_stress(.002)
    seen = {}
    for frame in range(60):
        scene.refresh_wires(engine.hub, frame / 30)
        for name, uid in ids.items():
            seen.setdefault(name, []).append((scene._power_flows.get(uid) or " ")[0])
    assert {"+", "−"} <= set(seen["line"]) and {"+", "−"} <= set(seen["neutral"]), seen
    assert {"+", "−"} <= set(seen["top"]) and {"+", "−"} <= set(seen["bottom"]), seen
    assert not any(one == other != " " for one, other in zip(seen["top"], seen["bottom"])), seen
    assert all(set(seen[name]) == {"+"} for name in ("plus", "join", "out")), seen
    assert all(set(seen[name]) == {"−"} for name in ("return", "minus", "base")), seen


def check_transformer_symbols() -> None:
    """The winding for the lower voltage has fewer turns, the dots follow their setting, and a single winding has none to invert."""
    pictures = {}
    for name, props in (("down", {"type": "Step-down"}), ("up", {"type": "Step-up", "dots": "Inverted"}), ("two", {"type": "Isolation 1:1"}),
                        ("tapped", {"type": "Center tap"}), ("tap right", {"type": "Autotransformer", "dots": "Inverted"})):
        part = create_part("transformer", "t")
        for key, value in props.items():
            part.set_prop(key, value)
        symbol = schematic_view._device_symbol(part, "T1")
        assert symbol.winds == (name, "Laminated iron", name == "up"), (symbol.winds, part.props)
        image = QImage(120, 120, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        with QPainter(image) as painter:
            painter.translate(60, 60)
            painter.scale(2, 2)
            schematic_view._paint_transformer(painter, QColor("black"), symbol.winds)
        pictures[name] = [sum(image.pixelColor(x, y).lightness() < 128 for y in range(120) for x in side) for side in (range(38, 52), range(68, 82))]
    (down, up, two) = (pictures[name] for name in ("down", "up", "two"))
    assert down[1] < down[0] and up[0] < up[1] and two[0] == two[1], pictures
    info = create_part("transformer", "t").prop_defs()["inductance"]
    assert property_editor(info, 0.0).text() == info.lowest, "A field says what its lowest value means"


def check_printed_parts() -> None:
    """Resistors, diodes and capacitors carry the marks of the real ones, and a new value draws them again."""
    from gui.component_art import capacitor_code
    assert [capacitor_code(farads) for farads in (100e-9, 22e-12, 4.7e-12, 10e-12, 1e-6)] == ["104", "220", "4R7", "100", "105"]
    scene = CircuitScene(board_key=None)
    for kind, changes in (("resistor", ({"watts": 4.0}, {"watts": 10.0}, {"ohms": 4700})), ("diode-zener", ({"voltage": 12},)),
                          ("capacitor-ceramic", ({"capacitance": 220},)), ("capacitor-electrolytic", ({"rating": 50.0},))):
        scene.add_part(create_part(kind, "p"), QPointF(0, 0))
        item = scene.part_items["p"]
        seen = [item.art()]
        for change in changes:
            for name, value in change.items():
                item.part.set_prop(name, value)
            seen.append(item.art())
        assert len(set(seen)) == len(seen), f"{kind} looks the same with another value"
        for text in seen:
            ElementTree.fromstring(text)
        scene.remove_part("p")
    print("Resistors, diodes and capacitors show their own value and size")


def check_buzzers() -> None:
    """The active and the passive one are two parts with a picture each. A project from before keeps the type it had."""
    scene = CircuitScene()
    looks = set()
    for kind, tone in (("buzzer", 0), ("buzzer-active", 2300)):
        part = create_part(kind, kind)
        scene.add_part(part, QPointF(len(looks) * 200, 0))
        item = scene.part_items[kind]
        looks.add((part.LABEL, item.ART[kind][0]))
        assert part.TONE == tone and not part.prop_defs() and {pad.name for pad in item.pads()} == {"S", "GND"}
        assert schematic_view.references(scene)[kind].startswith("BZ")
    assert len(looks) == 2 and {label for label, _ in looks} == {"Passive buzzer", "Active buzzer"}
    old = schematic.circuit_snapshot(scene)
    for row, was in zip(old["parts"], ("passive", "active")):
        row["kind"], row["props"] = "buzzer", {"kind": was}
    loaded = schematic.restore_circuit(old)
    assert [item.part.KIND for item in loaded.part_items.values()] == ["buzzer", "buzzer-active"]


def check_keypads(app) -> None:
    """The keys of a keypad work with the mouse in a run, a right click keeps one down, and a pressed one looks like it, as the pushbutton does."""
    def lightness(item, area) -> float:
        picture = QImage(160, 160, QImage.Format.Format_RGB32)
        picture.fill(QColor("white"))
        painter = QPainter(picture)
        painter.scale(160 / area.width(), 160 / area.height())
        painter.translate(-area.topLeft())
        item.draw_body(painter, item.wire_body())
        painter.end()
        spots = [picture.pixelColor(x, y) for x in range(45, 116, 5) for y in range(45, 116, 5)]
        return sum(spot.red() + spot.green() + spot.blue() for spot in spots) / len(spots)

    window = ghost_window()
    window._replace_project(new_project())  # without a board there is nothing to compile
    scene, viewport, left = window.scene, window.view.viewport(), Qt.MouseButton.LeftButton
    try:
        for place, (kind, count, pins) in enumerate((("keypad-4x4", 16, "R1 R2 R3 R4 C1 C2 C3 C4"), ("keypad-4x3", 12, "R1 R2 R3 R4 C1 C2 C3"),
                                                     ("button-matrix", 16, "C4 C3 C2 C1 R1 R2 R3 R4"))):
            uid = window._add_part(kind, QPointF(320 * place, 0))
            item, areas = scene.part_items[uid], key_areas(CATALOG[kind])
            assert len(areas) == count and [pad.name for pad in sorted(item.pads(), key=lambda pad: (pad.pos.x(), pad.pos.y()))] == pins.split()
            assert all(item.wire_body().contains(area) for area in areas.values()) and item.handle_at(areas[next(iter(areas))].center()) is None
            assert schematic_view.references(scene)[uid].startswith("SW")
        pad = scene.part_items[next(iter(scene.part_items))]
        psu, load = window._add_part("dc-supply", QPointF(0, 500)), window._add_part("resistor", QPointF(400, 500))
        out = scene.wire((pad.part.id, "C2"), (load, "1"))
        assert out and scene.wire((psu, "V+"), (pad.part.id, "R1")) and scene.wire((load, "2"), (psu, "GND"))
        window.view.fitInView(scene.itemsBoundingRect(), Qt.AspectRatioMode.KeepAspectRatio)
        saved = window._circuit_snapshot()
        areas = key_areas(type(pad.part))
        at = lambda key: window.view.mapFromScene(pad.mapToScene(areas[key].center()))

        def right_click(key):
            QApplication.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at(key), viewport.mapToGlobal(at(key))))
            settle(window)

        QTest.mouseClick(viewport, left, pos=at("2"))
        assert not pad.part.down and pad.isSelected(), "Before Play a press only takes the keypad"
        window._play()
        settle(window)
        up = {key: lightness(pad, area) for key, area in areas.items()}
        for key, sign in ("2", "+"), ("5", "−"):  # only the 2 joins the supply to the resistor
            QTest.mousePress(viewport, left, pos=at(key))
            settle(window)
            assert pad.part.down == (key,) and scene._power_flows[out][0] == sign, (key, pad.part.state(), scene._power_flows)
            assert f"{key} joins " in READOUTS[pad.part.KIND](pad.part)
            QTest.mouseRelease(viewport, left, pos=at(key))
            settle(window)
            assert not pad.part.down, key
        for key in "2A":
            right_click(key)
        assert pad.part.down == ("2", "A") and scene._power_flows[out][0] == "+"
        down = {key: lightness(pad, area) for key, area in areas.items()}
        assert all(down[key] < .7 * up[key] if key in "2A" else down[key] == up[key] for key in areas), (up, down)
        right_click("A")
        QTest.mouseClick(viewport, left, pos=at("2"))
        settle(window)
        assert not pad.part.down, "Another right click, or a press, lets a held key up"
        right_click("7")
        window._stop_simulation()
        settle(window)
        assert not pad.part.down and window._circuit_snapshot() == saved, "Stop leaves a key down"
        button = make_part_item(create_part("button", "b"))
        cap = QRectF(button.wire_body().center() - QPointF(10, 10), QSizeF(20, 20))
        before = lightness(button, cap)
        button.part.is_down = True
        assert lightness(button, cap) < .7 * before, "A pressed button looks like one that is up"
    finally:
        close_fixture(window)


def keyboard(window):
    """Keys as the system hands them to a window: press(key, ...) and release(key), with the scan code that a real keyboard has."""
    def send(kind, key, held=Qt.KeyboardModifier.NoModifier, repeat=False, code=None):
        text = chr(key).lower() if 0x20 <= key < 0x7f else ""
        QApplication.sendEvent(window.windowHandle(), QKeyEvent(kind, key, held, code or int(key), 0, 0, text, repeat))
        QApplication.processEvents()
    return (lambda key, *more, **also: send(QEvent.Type.KeyPress, key, *more, **also),
            lambda key, *more, **also: send(QEvent.Type.KeyRelease, key, *more, **also))


def shown_fields(window) -> dict:
    """The key fields on the card of the chosen part."""
    return {field.accessibleName(): field for field in window._part_card.findChildren(KeyField)}


def check_choosing_keys(app) -> None:
    """The card of a button takes the next key that is pressed. A key in use asks before it moves, and the project keeps it."""
    window = ghost_window()
    press, release = keyboard(window)
    try:
        scene = window.scene
        one, two = (window._add_part("button", QPointF(x, 700)) for x in (0, 150))
        keypad, supply = window._add_part("keypad-4x3", QPointF(400, 700)), window._add_part("dc-supply", QPointF(700, 700))
        dip, remote = window._add_part("dip-spst-6", QPointF(900, 700)), window._add_part("ir-remote", QPointF(1100, 700))
        window._add_part("led", QPointF(1300, 700))
        # Everything on the map that a click presses or flips has a key, and nothing else.
        for kind, count in {"button": 1, "slide-switch": 1, "dip-dpst": 1, "dip-spst-4": 4, "dip-spst-6": 6, "keypad-4x3": 12, "keypad-4x4": 16,
                            "button-matrix": 16, "ir-remote": 21, "dc-supply": 1, "ac-supply": 1, "function-generator": 1}.items():
            assert len(make_part_item(create_part(kind, "x")).controls()) == count, kind
        for kind in ("led", "pot", "tilt", "multimeter", "breadboard", "lcd-i2c", "servo"):
            assert not make_part_item(create_part(kind, "x")).controls(), kind
        assert {key: tuple(BoardItem(board_key=key).controls()) for key in ("uno", "microbit", "attiny85", *ESP_BOARDS)} == {
            "uno": ("RESET",), "microbit": ("A", "B"), "attiny85": (), **dict.fromkeys(ESP_BOARDS, ("RESET",))}

        def pick(uid, key, field="Trigger key", up=True):
            scene = window.scene
            scene.clearSelection()
            scene.part_items[uid].setSelected(True)
            app.processEvents()
            window._refresh_live()
            asked = shown_fields(window)[field]
            asked.click()
            assert asked.waits and asked.hasFocus()
            press(key)
            if up:
                release(key)
            settle(window, .1)
            return asked

        assert pick(one, Qt.Key.Key_Q).text() == "Q" and scene.part_items[one].trigger_keys == {"pressed": "Q"}
        assert window.view.hasFocus(), "The map takes the keys at once"
        assert "Q" in scene.part_items[one].with_key("pressed") and not scene.part_items[two].with_key("pressed")
        turned = scene.part_items[two].rotation()
        pick(two, Qt.Key.Key_R, up=False)
        press(Qt.Key.Key_R, repeat=True)
        release(Qt.Key.Key_R)
        assert scene.part_items[two].rotation() == turned, "The key that somebody chooses also turned the part"
        press(Qt.Key.Key_R)
        release(Qt.Key.Key_R)
        assert scene.part_items[two].rotation() == (turned + 45) % 360, "R no longer turns a part"

        questions = []

        def answer(name):
            def answered(box):
                questions.append((box.text(), box.informativeText()))
                next(button for button in box.buttons() if button.text() == name).click()
            return patch.object(QMessageBox, "exec", answered)

        with answer("Cancel"):
            assert pick(two, Qt.Key.Key_Q).text() == "R"
        assert len(questions) == 1 and one in questions[0][0] and two in questions[0][1], questions
        assert scene.part_items[one].trigger_keys == {"pressed": "Q"} and scene.part_items[two].trigger_keys == {"pressed": "R"}
        with answer("Move the key"):
            assert pick(two, Qt.Key.Key_Q).text() == "Q"
        assert not scene.part_items[one].trigger_keys and scene.part_items[two].trigger_keys == {"pressed": "Q"}
        window._undo_edit()
        scene = window.scene
        assert scene.part_items[one].trigger_keys == {"pressed": "Q"} and scene.part_items[two].trigger_keys == {"pressed": "R"}, "Undo"
        window._redo_edit()
        scene = window.scene
        assert not scene.part_items[one].trigger_keys and scene.part_items[two].trigger_keys == {"pressed": "Q"}, "Redo"
        with answer(""):  # the same key again, and a free one, ask nothing
            pick(two, Qt.Key.Key_Q)
            pick(one, Qt.Key.Key_Space)
        assert scene.part_items[one].trigger_keys == {"pressed": "Space"}
        pick(one, Qt.Key.Key_Escape)
        assert scene.part_items[one].trigger_keys == {"pressed": "Space"}, "Escape leaves the key"
        with patch.object(window, "_toggle_run") as run:
            asked = pick(one, Qt.Key.Key_F5)
            assert asked.waits and not run.called and scene.part_items[one].trigger_keys == {"pressed": "Space"}, "F5 is the app's own"
        pick(one, Qt.Key.Key_Backspace)
        assert not scene.part_items[one].trigger_keys and one in scene.part_items, "Backspace takes the key, not the part"

        pick(keypad, Qt.Key.Key_5, "Key for key 5")
        pick(dip, Qt.Key.Key_Left, "Key for switch 6")
        pick(remote, Qt.Key.Key_Plus, "Key for key VOL+")
        pick(supply, Qt.Key.Key_F2, "Output key")
        window._refresh_board_panel()
        window._board_panel.findChild(KeyField).chosen.emit("0")
        assert scene.board.trigger_keys == {"RESET": "0"}
        window._copy_parts()
        window._paste_parts()
        assert sum(bool(item.trigger_keys) for item in scene.part_items.values()) == 5, "A copy has no key of its own"

        settle(window, .1)
        with TemporaryDirectory() as folder:
            root = save_as(window, folder, "Keys")
            assert not window._unsaved()
            data = json.loads(next(root.glob("*.mcusim")).read_text(encoding="utf-8"))
            rows = {row["id"]: row.get("keys") for row in (*data["parts"], *data["boards"])}
            assert {uid: keys for uid, keys in rows.items() if keys} == {two: {"pressed": "Q"}, keypad: {"5": "5"}, dip: {"s6": "Left"},
                                                                         remote: {"VOL+": "+"}, supply: {"enabled": "F2"}, MCU: {"RESET": "0"}}, rows
            window.trigger_keys.give(two, "pressed", "")
            assert window._unsaved()
            opened = schematic.restore_circuit(data)
            assert opened.part_items[dip].trigger_keys == {"s6": "Left"} and opened.board.trigger_keys == {"RESET": "0"}
            part = next(row for row in data["parts"] if row["id"] == one)
            part["keys"] = {"pressed": "5"}
            assert "5" not in schematic.restore_circuit(data).part_items[keypad].trigger_keys.values(), "Two parts have one key"
            for wrong in ({"pressed": "q"}, {"pressed": ""}, {"pressed": 5}, {"other": "Q"}, ["Q"], {"pressed": "F5"}, {"pressed": "Ctrl"}):
                part["keys"] = wrong
                try:
                    schematic.restore_circuit(data)
                except ValueError:
                    continue
                raise AssertionError(f"A project with the keys {wrong!r} opened")
        assert [key_from(name) for name in ("q", "space", "Ä", "ß", " ", "\n", "F5", "f6", "f4", "#")] == ["Q", "Space", "Ä", "", "", "", "", "", "F4", "#"]
        part["keys"] = {"pressed": "F6"}  # from before F6 paused the circuit
        assert not schematic.restore_circuit(data).part_items[one].trigger_keys, "The project opens, and the button has no key"
    finally:
        close_fixture(window)


def check_trigger_keys(app) -> None:
    """While the circuit runs, a key holds its button as long as it is down, flips its switch once, and leaves a person who types alone."""
    window = ghost_window()
    press, release = keyboard(window)
    try:
        scene, keys = window.scene, window.trigger_keys
        window._set_usb_enabled(MCU, True)
        button, other = window._add_part("button", QPointF(0, 700)), window._add_part("button", QPointF(100, 700))
        slide, dip = window._add_part("slide-switch", QPointF(200, 700)), window._add_part("dip-spst-4", QPointF(320, 700))
        keypad, remote = window._add_part("keypad-4x4", QPointF(450, 700)), window._add_part("ir-remote", QPointF(700, 700))
        supply = window._add_part("dc-supply", QPointF(900, 700))
        for uid, name, key in ((button, "pressed", "Q"), (other, "pressed", "!"), (slide, "position", "W"), (dip, "s2", "E"), (keypad, "5", "5"), (keypad, "D", "D"),
                               (remote, "PLAY", "Space"), (remote, "0", "0"), (supply, "enabled", "F2"), (MCU, "RESET", "Up")):
            keys.give(uid, name, key)
        part = {uid: item.part for uid, item in scene.part_items.items()}
        turned = scene.part_items[button].rotation()
        window.view.setFocus()
        for key in (Qt.Key.Key_Q, Qt.Key.Key_W):
            press(key)
            release(key)
        settle(window, .1)
        assert not part[button].is_down and part[slide].props["position"] == "left", "Keys work only in a run"
        saved = window._circuit_snapshot()

        window._play_btn.setFocus()
        with patch.object(window, "_request_run"):
            window._play_btn.click()
        assert window.view.hasFocus(), "After Play the keys belong to the map"
        assert window._load_firmware(str(Path(__file__).parent / "sketches" / "io.hex")) and window._circuit_on
        scale = window.view.transform().m11()

        def look():
            settle(window, .1)
            return part[button].is_down, part[other].is_down, part[keypad].down, part[remote].key

        idle = False, False, (), ""
        assert look() == idle
        press(Qt.Key.Key_Q)
        assert look() == (True, False, (), "") and scene.part_items[button]._last_state["pressed"], "It looks pressed, too"
        for _ in range(3):
            press(Qt.Key.Key_Q, repeat=True)
            release(Qt.Key.Key_Q, repeat=True)
        assert look()[0], "A key that repeats lets go"
        press(Qt.Key.Key_5)
        press(Qt.Key.Key_D)
        assert look() == (True, False, ("5", "D"), ""), "Several keys at once"
        release(Qt.Key.Key_5)
        release(Qt.Key.Key_Q)
        assert look() == (False, False, ("D",), "")
        release(Qt.Key.Key_D)
        press(Qt.Key.Key_Q, Qt.KeyboardModifier.ShiftModifier)
        assert look()[0], "Q is Q with Shift"
        release(Qt.Key.Key_Q)
        press(Qt.Key.Key_Exclam, Qt.KeyboardModifier.ShiftModifier, code=10)
        assert look() == (False, True, (), "")
        release(Qt.Key.Key_1, code=10)  # Shift came up first, so the same key has another name now
        assert look() == idle
        press(Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier)
        release(Qt.Key.Key_Q)
        assert look() == idle, "Ctrl+Q is no Q"

        for expected in ("right", "left"):
            press(Qt.Key.Key_W)
            press(Qt.Key.Key_W, repeat=True)
            release(Qt.Key.Key_W)
            settle(window, .1)
            assert part[slide].props["position"] == expected, "One press moves a switch once"
        press(Qt.Key.Key_E)
        release(Qt.Key.Key_E)
        press(Qt.Key.Key_F2)
        release(Qt.Key.Key_F2)
        settle(window, .1)
        assert part[dip].state()["on"] == (False, True, False, False) and not part[supply].props["enabled"]

        press(Qt.Key.Key_Space)
        assert look()[3] == "PLAY" and window._pause_btn.isEnabled()
        press(Qt.Key.Key_0)
        release(Qt.Key.Key_Space)
        assert look()[3] == "0" and window.view.transform().m11() == scale, "A key of a button does not zoom the map as well"
        release(Qt.Key.Key_0)
        assert look() == idle

        press(Qt.Key.Key_Q)
        assert look()[0]
        window._pause_btn.click()
        release(Qt.Key.Key_Q)
        assert look() == idle and scene.editable, "A key that is down at Pause still comes up"
        press(Qt.Key.Key_Q)
        assert look() == idle, "In Pause the circuit is edited, as when it is stopped"
        release(Qt.Key.Key_Q)
        window._play_btn.click()
        settle(window, .1)
        assert not scene.editable
        press(Qt.Key.Key_Up)
        settle(window, .1)
        assert scene.board.reset_pressed and window.engine.reset_held
        release(Qt.Key.Key_Up)
        settle(window, .1)
        assert not scene.board.reset_pressed and not window.engine.reset_held

        # A click on the map holds the button as well, and a right click keeps it down until the key takes it over.
        window.engine.hold(button, True)
        assert look()[0]
        press(Qt.Key.Key_Q)
        release(Qt.Key.Key_Q)
        assert look() == idle

        # Whoever types keeps the keys: the code, the line to the board, a number, the search in the library, the assistant, the schematic.
        window._open_page(window._sketch_pages)
        editor = window.sketch_panel.editor
        fields = [window._serial_pages.currentWidget().findChild(QLineEdit), window._board_panel.own, window.palette.findChild(QLineEdit), editor]
        for field in fields:
            assert field is not None
            with patch.object(QApplication, "focusWidget", return_value=field):
                press(Qt.Key.Key_Q)
                assert look() == idle, f"A key pressed a button while somebody typed in {type(field).__name__}"
                release(Qt.Key.Key_Q)
        for page in (window.assistant, window._schematic_tab):
            inside = next(child for child in page.children() if child.isWidgetType())
            with patch.object(QApplication, "focusWidget", return_value=inside):
                press(Qt.Key.Key_Q)
                assert look() == idle, page
                release(Qt.Key.Key_Q)
        output = window._serial_pages.currentWidget().view
        with patch.object(QApplication, "focusWidget", return_value=output):  # nobody can type there
            press(Qt.Key.Key_Q)
            assert look()[0]
            release(Qt.Key.Key_Q)

        press(Qt.Key.Key_Q)
        press(Qt.Key.Key_5)
        assert look()[0]
        app.sendEvent(window.windowHandle(), QEvent(QEvent.Type.FocusOut))  # another window comes to the front with the keys down
        assert look() == idle, "A button stays down when its window loses the keyboard"
        release(Qt.Key.Key_Q)

        press(Qt.Key.Key_Q)
        press(Qt.Key.Key_Up)
        assert look()[0]
        window._stop_simulation()
        assert look() == idle and not scene.board.reset_pressed, "Stop leaves a button down"
        scene.part_items[button].setSelected(True)
        release(Qt.Key.Key_Q)
        release(Qt.Key.Key_Up)
        assert scene.part_items[button].rotation() == turned
        window._set_supply_control(supply, "enabled", True)
        window._set_supply_control(dip, "s2", False)
        assert window._circuit_snapshot() == saved, "Only the switches that somebody flipped have changed"
    finally:
        close_fixture(window)


def check_pasted_image(app) -> None:
    """A picture that somebody copied can be pasted on the map, and its corner makes it larger or smaller."""
    window = ghost_window()
    view = window.view

    def images():
        return [item for item in window.scene.part_items.values() if item.part.KIND == "image"]

    try:
        assert "image" in CATEGORIES["Label"] and "text" in CATEGORIES["Label"] and "text" not in CATEGORIES["Basic"]
        window._add_part("led", QPointF(900, 900))
        window._copy_parts()
        assert window._clipboard
        picture = QImage(800, 400, QImage.Format.Format_RGB32)
        picture.fill(QColor("#3366cc"))
        QApplication.clipboard().setImage(picture)
        assert not window._clipboard, "What was copied last is pasted"
        window._paste_parts()
        (image,), uid = images(), images()[0].part.id
        assert image.part.SIZE == (360, 180) and image.part.props["picture"].startswith("800x400 ") and not image.pads()
        view.centerOn(image)
        app.processEvents()

        def spot(x, y):
            return view.mapFromScene(image.mapToScene(QPointF(x, y)))

        app.processEvents()
        shown = view.grab().toImage()
        ratio = shown.devicePixelRatio()
        color = shown.pixelColor(round(spot(180, 90).x() * ratio), round(spot(180, 90).y() * ratio))
        assert max(abs(one - two) for one, two in zip(color.getRgb()[:3], (0x33, 0x66, 0xCC))) < 6, color.name()
        corner = image.mapToScene(QPointF(0, 0))
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=spot(355, 175))
        QTest.mouseMove(view.viewport(), spot(300, 150), 20)
        QTest.mouseMove(view.viewport(), spot(240, 120), 20)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=spot(240, 120))
        width, height = image.part.SIZE
        assert abs(width - 240) <= 3 and height == round(width / 2) and image.mapToScene(QPointF(0, 0)) == corner, (width, height)
        settle(window, .1)
        image.setRotation(90)
        corner = image.mapToScene(QPointF(0, 0))
        window._set_properties(uid, {"width": 300})
        assert image.part.SIZE == (300, 150) and (image.mapToScene(QPointF(0, 0)) - corner).manhattanLength() < .01, "Turned, too"

        window._place_part("image", QPointF(-300, -300), 0, False)
        assert len(images()) == 2 and all(item.part.props["picture"] for item in images()), "The library's Image takes the copied one"
        QApplication.clipboard().clear()
        window._place_part("image", QPointF(-300, 300), 0, False)
        empty = images()[-1]
        assert not empty.part.props["picture"] and empty.isSelected()
        window._paste_parts()
        assert len(images()) == 3, "Nothing was copied"
        with TemporaryDirectory() as folder:
            path = Path(folder, "picture.png")
            picture.save(str(path))
            files = QMimeData()
            files.setUrls([QUrl.fromLocalFile(str(path))])
            QApplication.clipboard().setMimeData(files)
            window._paste_parts()
        assert len(images()) == 3 and empty.part.props["picture"].startswith("800x400 "), "A copied file fills the empty one"

        noise = QImage(bytes(random.Random(1).randbytes(1800 * 1200 * 4)), 1800, 1200, QImage.Format.Format_RGB32)
        texts = []
        for _ in range(8):
            texts.append(picture_text(noise, texts))
            assert max(pixels(texts[-1])) <= 1600 and not QPixmap.fromImage(QImage.fromData(base64.b64decode(texts[-1].partition(" ")[2]))).isNull()
        assert sum(map(len, texts)) < 960_000, "A project with many pictures still fits into the Cloud, which takes 1 MiB per file"
        window._delete_part(uid)
        QApplication.clipboard().setImage(noise)
        for _ in range(3):
            window._paste_parts()
        assert sum(len(item.part.props["picture"]) for item in images()) < 960_000, "What is on the map already counts"
        saved = schematic.circuit_snapshot(window.scene)
        again = schematic.restore_circuit(json.loads(json.dumps(saved)))
        assert [item.part.props for item in again.part_items.values()] == [item.part.props for item in window.scene.part_items.values()]
        assert all(len(line) < 400 for line in Commands(window, Path()).do_circuit().splitlines()), "The assistant does not read the picture's bytes"
    finally:
        QApplication.clipboard().clear()
        close_fixture(window)


def check_drawing(app) -> None:
    """Pen, pencil, marker and eraser of the tools that float over the map."""
    window = ghost_window()
    view, tools = window.view, window._drawing

    def drawings():
        return [item for item in window.scene.part_items.values() if item.part.KIND == "drawing"]

    def stroke(*places):
        spots = [view.mapFromScene(QPointF(*place)) for place in places]
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=spots[0])
        for spot in spots[1:]:
            QApplication.sendEvent(view.viewport(), QMouseEvent(
                QEvent.Type.MouseMove, QPointF(spot), QPointF(view.viewport().mapToGlobal(spot)), Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=spots[-1])

    def ink():
        return [(line.tool, line.color, line.wide) for item in drawings() for line in strokes(item.part.props["ink"])]

    def color_at(x, y):
        app.processEvents()
        image, spot = view.grab().toImage(), view.mapFromScene(QPointF(x + 3, y - 3))  # beside the dots of the grid
        return image.pixelColor(spot * image.devicePixelRatio())

    try:
        view.centerOn(0, -900)
        window._pick_part("drawing")
        assert tools.isVisible() and view.drawing is tools and not drawings(), "Nothing is on the map before the first stroke"
        assert tools.geometry().bottom() == view.height() - 9 and abs(tools.geometry().center().x() - view.rect().center().x()) <= 1, "At the bottom"
        tools.move(0, 0)
        tools.end()
        window._pick_part("drawing")
        assert tools.geometry().bottom() == view.height() - 9, "It always starts there, wherever a person left it"
        assert not tools.undo.isEnabled() and not tools.redo.isEnabled()
        paper = color_at(30, -900)
        tools.ink(QColor("#1166dd"))
        tools.size.setValue(12)
        stroke((-100, -900), (0, -900), (100, -900))
        assert ink() == [("pen", "#1166dd", 12)] and len(drawings()) == 1
        assert color_at(30, -900).name() == "#1166dd"
        place = drawings()[0].mapToScene(QPointF(0, 0))
        assert place.x() == -120 and place.y() == -915, place
        for name, size in ("pencil", 3), ("marker", 20):
            tools.buttons[name].click()
            tools.size.setValue(size)
            stroke((-160, -800 if name == "pencil" else -740), (100, -800 if name == "pencil" else -740))
        assert [name for name, _, _ in ink()] == ["pen", "pencil", "marker"] and len(drawings()) == 1, "It is one drawing"
        assert tools.sizes["pen"] == 12, "Each tool keeps its size"
        assert color_at(30, -900).name() == "#1166dd", "The first stroke stays where it was"

        tools.buttons["eraser"].click()
        tools.size.setValue(30)
        stroke((30, -930), (30, -870))
        assert color_at(30, -900) == paper and color_at(-40, -900).name() == color_at(75, -900).name() == "#1166dd", "Only what was under it is gone"
        assert [name for name, _, _ in ink()] == ["pen", "pencil", "marker", "eraser"]
        tools.undo.click()
        assert len(ink()) == 3 and color_at(30, -900).name() == "#1166dd" and tools.redo.isEnabled()
        tools.redo.click()
        assert len(ink()) == 4 and color_at(30, -900) == paper and view.drawing is tools, "Undo and Redo keep the tools open"
        assert tools.tool == "eraser"
        tools.ink(QColor("#cc2222"))
        assert tools.tool == "pen", "Another color takes up the pen again"

        tools.size.setValue(12)
        before = len(ink())
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(-50, -1000)))
        QTest.keyClick(view, Qt.Key.Key_Escape)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(-50, -1000)))
        assert len(ink()) == before and not tools.isVisible() and view.drawing is None and not [
            item for item in window.scene.items() if isinstance(item, DrawingItem) and item not in drawings()], "Escape leaves nothing behind"

        uid = drawings()[0].part.id
        window._edit_properties(uid)
        assert tools.isVisible() and tools.uid == uid, "An older drawing can be drawn on again"
        saved = schematic.circuit_snapshot(window.scene)
        again = schematic.restore_circuit(json.loads(json.dumps(saved)))
        assert again.part_items[uid].part.props == drawings()[0].part.props
        tools.take("eraser")
        tools.size.setValue(100)
        for y in (-900, -800, -740):
            stroke((-200, y), (0, y), (200, y))
        assert not drawings(), "With the last stroke the drawing goes"
        tools.undo.click()
        assert drawings()
        tools.field.picked.emit(QColor("#00aa55"))
        assert tools.color.name() == "#00aa55"
        for spot, expected in ((0, 0), "#ffffff"), ((0, 46), "#ff0000"), ((0, 92), "#000000"):
            tools.field.resize(236, 92)
            assert tools.field.at(QPointF(*spot)).name() == expected, (spot, tools.field.at(QPointF(*spot)).name())
        with patch.object(window, "_programs", {}):
            window._bench_state = "running"
            window._update_controls()
            assert not tools.isVisible() and view.drawing is None, "A run locks the circuit"
            window._pick_part("drawing")
            assert not tools.isVisible()
        assert not strokes("pen #00aa55 4 1") and not strokes("brush #00aa55 4 1 1") and not strokes("pen red 4 1 1")
    finally:
        close_fixture(window)


def check_text(app) -> None:
    """Words on the map: typed right after they are placed, saved and undone like a part, and no part of the circuit."""
    window = ghost_window()
    try:
        scene, view, card = window.scene, window.view, window._part_card
        window.show()
        window.activateWindow()
        a, b = window._add_part("led", QPointF(-500, 700)), window._add_part("resistor", QPointF(-100, 700))
        wire = scene.wire((a, "K"), (b, "1"))
        scene._route_wires()
        route = scene._routes[wire]
        spot = QPointF(*route[len(route) // 2])
        window._place_part("text", spot, 0, False)
        app.processEvents()
        uid = next(uid for uid, item in scene.part_items.items() if item.part.KIND == "text")
        item, field = scene.part_items[uid], card._editors["text"][1]
        assert list(card._editors) == ["text", "size", "color", "background"]
        assert app.focusWidget() is field and field.textCursor().selectedText() == "Text", "Typing replaces the first word"
        scene._route_wires()
        assert scene._routes[wire] == route, "A wire does not go around words"
        small = item.part.SIZE
        QTest.keyClicks(field, "Red: motor")
        QTest.keyClick(field, Qt.Key.Key_Return)
        QTest.keyClicks(field, "rm R")  # the keys that turn and mirror a part on the map
        QTest.keyClick(field, Qt.Key.Key_Backspace)
        QTest.qWait(450)  # a pause makes it one step to undo
        assert item.part.props["text"] == "Red: motor\nrm "
        assert uid in scene.part_items and item.rotation() == 0 and not item.mirrored
        assert item.part.SIZE[0] > small[0] and item.part.SIZE[1] > small[1], "It grows with its words"
        corner = item.mapToScene(QPointF(0, 0))
        window._set_properties(uid, {"size": 40, "background": "yellow", "color": "red"})
        window._refresh_live()
        assert item.part.props["size"] == 40 and (item.mapToScene(QPointF(0, 0)) - corner).manhattanLength() < 1
        scene._rotate_part(item, 90)
        corner = item.mapToScene(QPointF(0, 0))
        window._history_timer.start(0)
        QTest.qWait(60)
        window._set_properties(uid, {"text": "A much longer line"})
        item.refresh()
        assert (item.mapToScene(QPointF(0, 0)) - corner).manhattanLength() < 1, "Turned words stay in their place too"
        scene._mirror_part(item)
        assert not item.mirrored
        assert uid not in window._part_boards and uid not in schematic_view.references(scene)
        assert all(row.kind != "text" for row in parts_table.parts_rows(scene))
        diagram = schematic_view.CircuitSchematic(scene, scene.nets())
        assert uid not in {symbol.uid for symbol in diagram.symbols}
        loaded, _ = schematic.restore(json.loads(json.dumps(window._circuit_snapshot())))
        assert loaded.part_items[uid].part.props == item.part.props and loaded.part_items[uid].rotation() == 90
        assert not window._can_edit_properties(item.part, ("nothing",)) or scene.editable
        window._undo_edit()
        scene = window.scene
        assert scene.part_items[uid].part.props["text"] == "Red: motor\nrm "
        window.view.frame_board()
        card.show_part(None)
        card.show_part(window.engine.parts[uid])
        field = card._editors["text"][1]
        for width in "x" * 1200, "word " * 200:
            field.setText(width)
            assert len(field.text()) <= 1000
        field.setText("Right before leaving")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            assert not window.close()
        assert window.engine.parts[uid].props["text"] == "Right before leaving"
        field.setText("Left at once")
        card.show_part(None)
        assert window.engine.parts[uid].props["text"] == "Left at once", "The last words are kept without a pause"
    finally:
        close_fixture(window)


def check_added_parts(app) -> None:
    """The parts of the second list have a drawing for each pin, a card, and what a person moves on them works on the map."""
    from gui.component_library import CATEGORIES
    from gui.light_items import pixel_color
    from gui.panels import property_editor
    from gui.readouts import READOUTS
    from sim.card_image import default_folder
    window = ghost_window()
    try:
        scene, view = window.scene, window.view
        viewport, left = view.viewport(), Qt.MouseButton.LeftButton

        def point(item, spot):
            view.centerOn(item)
            return view.mapFromScene(item.mapToScene(spot))

        # An inductor becomes another part with its value, and keeps its wires.
        coil = scene.part_items[window._add_part("inductor", QPointF(700, 100))]
        kept = scene.wire((coil.part.id, "1"), (MCU, "GND1"))
        looks = []
        for unit, amount, rating, style in ("nH", 200, 1, "air"), ("uH", 100, 1, "axial"), ("mH", 4.7, .5, "drum"), ("mH", 1, 5, "ring"), ("H", 2, 1, "iron"):
            window._set_properties(coil.part.id, {"unit": unit, "inductance": amount, "rating": rating})
            app.processEvents()
            coil.refresh()
            assert coil.part.style == style and kept in scene.wire_items
            assert all(pad.pos.x() % 5 == pad.pos.y() % 5 == 0 and coil.body_bounds().contains(pad.pos) for pad in coil.pads())
            ElementTree.fromstring(coil.art())
            looks.append((coil.part.SIZE, coil.art()))
        assert len({size for size, _ in looks}) == 5, "Each style has its own size"
        window._set_properties(coil.part.id, {"rating": 8})
        assert coil.art() != looks[-1][1], "More current needs a thicker wire"

        # A click on a lever of a DIP switch moves that one, also in a run.
        switch, tilt, eye = (scene.part_items[window._add_part(kind, QPointF(x, 500))] for kind, x in (("dip-spst-4", 700), ("tilt", 900), ("vl53l1x", 1200)))
        window._update_circuit_editing(editable=False)
        for name, area in switch._levers():
            QTest.mouseClick(viewport, left, pos=point(switch, area.center()))
            assert switch.part.props[name], name
        QTest.mouseClick(viewport, left, pos=point(switch, switch._levers()[1][1].center()))
        assert switch.part.state()["on"] == (True, False, True, True)
        window._update_circuit_editing(editable=True)
        for item, prop, value in (tilt, "tilt", 60.0), (eye, "distance", 250.0):
            item.part.set_prop("show_control", True)
            item.refresh()
            before = item.grip()
            item.part.set_prop(prop, value)
            assert item.control_shown and item.grip() != before and item.handle_at(item.grip()) == "grip"
            assert abs(item.settings_at("grip", item.grip())[prop] - value) < 1

        # The touch display feels a press on its glass, for as long as the pointer is down, and only while it has power.
        tft = scene.part_items[window._add_part("tft-touch", QPointF(1500, 900))]
        for pin, plus in ("VCC", "3V3"), ("GND", "GND1"):
            assert scene.wire((tft.part.id, pin), (MCU, plus))
        spot = tft.GLASS.topLeft() + QPointF(tft.GLASS.width() / 4, tft.GLASS.height() / 2)
        assert tft.handle_at(spot) is None, "Before Play a press only takes the display"
        with TemporaryDirectory() as place:
            window._set_properties(tft.part.id, {"folder": place, "card": "map"})
            window._update_circuit_editing(editable=False)
            window.engine.set_usb_power({MCU})
            window.engine.set_live(True)
            assert tft.part.powered and Path(place, "map 4 GB.img").is_file()
            QTest.mousePress(viewport, left, pos=point(tft, spot))
            assert tft.part.touched and abs(tft.part.touched[0] - 60) < 3 and abs(tft.part.touched[1] - 160) < 3, tft.part.touched
            QTest.mouseRelease(viewport, left, pos=point(tft, spot))
            assert tft.part.touched is None
            window.engine.set_live(False)
            window._update_circuit_editing(editable=True)
        field = property_editor(tft.part.prop_defs()["folder"], "", tft.part)
        assert field.placeholderText() == str(default_folder()) and field.actions(), "It names the usual folder and has a button to choose another"

        # Every one of them can be placed, has a card with words, and is drawn again while it moves.
        added = [kind for kind in dict.fromkeys(kind for kinds in CATEGORIES.values() for kind in kinds) if kind in READOUTS or kind.startswith(("gas-", "neopixel"))]
        assert len(added) > 30
        for kind in added:
            part = create_part(kind, "x")
            item = make_part_item(part)
            assert all(pad.pos.x() % 5 == pad.pos.y() % 5 == 0 for pad in item.pads()), kind
            assert {pad.name for pad in item.pads()} == set(part.terminals()), kind
            assert kind not in READOUTS or READOUTS[kind](part), kind
        assert pixel_color(0, 0, 0)[1] == 0 and pixel_color(255, 0, 0)[0].red() == 255 and pixel_color(255, 0, 0)[0].green() < 60
        assert pixel_color(10, 10, 10)[1] < pixel_color(200, 200, 200)[1]
        for kind in "neopixel-ring-12", "stepper", "uln2003", "light-bulb", "buzzer", "buzzer-active", "vibration-motor":
            uid = window._add_part(kind, QPointF(2000, 500))
            assert uid in scene._animated_parts, kind
        print("The added parts have their drawings, cards and controls")
    finally:
        close_fixture(window)


def check_phone_screen() -> None:
    """The phone's screen has room for the name of each board that another one is connected to, and counts what is left over."""
    from types import SimpleNamespace

    from gui import canvas_items
    from sim.esp_link import Status
    drawn = []

    class Metrics(canvas_items.QFontMetricsF):
        def elidedText(self, text, *rest):
            drawn.append((text, super().elidedText(text, *rest)))
            return drawn[-1][1]

    def screen(names, status) -> list:
        item = canvas_items.make_part_item(create_part("ble-phone", "p"))
        item.part.on_attached(SimpleNamespace(air=SimpleNamespace(boards=names, status=status, phones={})))
        image = QImage(180, 340, QImage.Format.Format_RGB32)
        drawn.clear()
        with QPainter(image) as painter, patch.object(canvas_items, "QFontMetricsF", Metrics):
            item.draw_body(painter, QRectF(0, 0, 180, 340))
        assert all(text == shown for text, shown in drawn), drawn
        return [text for text, _ in drawn[2:]]
    pair = {"a": "ESP32-S3", "b": "ESP32-DevKitC V4"}
    linked = {"a": Status(bluetooth=True, peers=("b",)), "b": Status(bluetooth=True, peers=("a",))}
    said = screen(pair, linked)
    assert " ".join(said) == "ESP32-S3 Connected to ESP32-DevKitC V4 ESP32-DevKitC V4 Connected to ESP32-S3", said
    assert screen(pair, {"a": Status(bluetooth=True, searching=True)}) == ["ESP32-S3", "Searching for a device", "ESP32-DevKitC V4", "Bluetooth is off"]
    many = {str(at): f"U{at} · ESP32-DevKitC V4" for at in range(1, 9)}
    said = screen(many, {uid: Status(bluetooth=True, peers=(str(9 - int(uid)),)) for uid in many})
    assert said[-1] == "and 5 more in Inspector" and said[:3] == ["U1 · ESP32-DevKitC V4", "Connected to", "U8 · ESP32-DevKitC V4"], said
    assert len(screen(many, {})) == 11 and drawn[-1][0] == "and 3 more in Inspector"


def check_multimeter(app) -> None:
    """A click or the wheel turns the meter's switch, also while the circuit runs, and it shows the reading."""
    window = ghost_window()
    try:
        scene, view, engine = window.scene, window.view, window.engine
        ids = {kind: window._add_part(kind) for kind in ("dc-supply", "resistor", "multimeter")}
        for number, kind in enumerate(ids):
            scene.part_items[ids[kind]].setPos(QPointF(200 + 260 * number, 500))
        meter, item = engine.part(ids["multimeter"]), scene.part_items[ids["multimeter"]]
        for first, second in (((ids["dc-supply"], "V+"), (ids["resistor"], "1")), ((ids["resistor"], "2"), (ids["dc-supply"], "GND")),
                              ((ids["multimeter"], "V"), (ids["resistor"], "1")), ((ids["multimeter"], "COM"), (ids["resistor"], "2"))):
            assert scene.wire(first, second)
        app.processEvents()
        window._delete_part(MCU)
        window._play()
        deadline = time.monotonic() + 3
        while meter.display() != ("5.00", "V DC") and time.monotonic() < deadline:
            QTest.qWait(20)
        assert meter.display() == ("5.00", "V DC"), meter.display()
        window._open_page(window._inspector_page)
        window._refresh_live()
        labels = [label.text() for label in window._inspector_page.cards[ids["resistor"]].findChildren(QLabel)]
        assert {"5.00 V", "22.7 mA", "114 mW"} <= set(labels), labels
        # Clicking an empty place lets go of the chosen part, also while the circuit runs.
        chosen = scene.part_items[ids["resistor"]]
        view.centerOn(chosen)
        center = chosen.mapToScene(chosen.wire_body().center())
        for spot, kept in ((center, True), (center + QPointF(0, 90), False)):
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(spot))
            assert not scene.editable and chosen.isSelected() == window._part_card.isVisible() == kept, (spot, kept)
        view.centerOn(item)
        for mode, angle in item.ANGLES.items():
            spot = (item.DIAL + 110 * QPointF(cos(radians(angle)), sin(radians(angle)))) / 4
            assert item.mode_at(spot) == mode
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(item.mapToScene(spot)))
            assert meter.props["mode"] == mode, mode
        assert scene.scroll_supply_dial(item.mapToScene(item.DIAL / 4), -1) and meter.props["mode"] == "A"
        assert scene.scroll_supply_dial(item.mapToScene(item.DIAL / 4), -.5) and meter.props["mode"] == "A", "Half a notch waits"
        assert not scene.scroll_supply_dial(item.mapToScene(QPointF(50, 30)), -1), "Beside the dial the wheel zooms"
    finally:
        close_fixture(window)


def check_drawing_and_engine_take_turns(app) -> None:
    """The engine rests while the map draws, a circuit that lags gets most of the time, and names keep their place."""
    window = ghost_window()
    try:
        view, scene, thread = window.view, window.scene, window.engine_thread
        assert view.engine_lock is thread.lock
        assert sys.getswitchinterval() < .001, "Python lets the window wait 5 ms for each turn of the engine"
        free = []

        def try_lock():
            taken = thread.lock.acquire(blocking=False)
            free.append(taken)
            if taken:
                thread.lock.release()

        def draw_foreground(painter, rect, real=scene.drawForeground):
            worker = threading.Thread(target=try_lock)
            worker.start()
            worker.join()
            real(painter, rect)

        with patch.object(scene, "drawForeground", draw_foreground):
            scene.update()
            app.processEvents()
        assert free and not any(free), "The engine may run while a frame is drawn"
        assert view.frame_seconds > 0

        thread.stop()
        with patch.object(window, "_refresh_canvas") as refresh:
            for behind, since, frames in ((0, 0, 1), (.04, .4, 0), (.04, .6, 1)):  # a frame takes 0.1 s here
                refresh.reset_mock()
                thread._pace.behind, view.frame_seconds, window._last_frame = behind, .1, time.monotonic() - since
                window._refresh_frame()
                assert refresh.call_count == frames, (behind, since)
    finally:
        close_fixture(window)


def check_dragged_map(app) -> None:
    """"The charge and simulator slows down when I drag the simulator map": a drag moves the kept picture and draws only its new edge."""
    window = ghost_window()
    try:
        view, scene = window.view, window.scene
        for number in range(6):
            window._add_part("led", QPointF(420 + 90 * number, -80))
        view.frame_board()
        app.processEvents()
        view.draw_picture()
        whole, drawn, real = view.viewport().rect(), [], view.render
        with patch.object(view, "render", lambda painter, target, source: (drawn.append(source), real(painter, target, source))):
            for step in (QPoint(-25, 9), QPoint(40, -30), QPoint(0, 17), QPoint(-60, 0)):
                drawn.clear()
                view._drag_by(step)
                view.draw_picture()
                moved = view.picture.copy()
                area = sum(piece.width() * piece.height() for piece in drawn)
                assert drawn and area < .3 * whole.width() * whole.height(), (step, drawn)
                view._pictured = None
                view.draw_picture()
                line = moved.bytesPerLine()
                before, after = bytes(moved.constBits()), bytes(view.picture.constBits())
                other = sum(max(abs(a - b) for a, b in zip(before[y:y + line], after[y:y + line])) > 60
                            for y in range(0, len(before), line) if before[y:y + line] != after[y:y + line])
                assert not other, (step, other, "rows differ from a map that was drawn whole")

        # While the engine is in the middle of a long step the window shows what it has, instead of standing still.
        held, free = threading.Event(), threading.Event()

        def busy():
            with window.engine_thread.lock:
                held.set()
                free.wait(5)

        worker = threading.Thread(target=busy)
        worker.start()
        held.wait(5)
        started = time.monotonic()
        view.viewport().repaint()
        took = time.monotonic() - started
        free.set()
        worker.join()
        assert took < .5, f"The map waited {took:.2f} s for the engine"
    finally:
        close_fixture(window)


def check_moving_in_a_large_circuit(app) -> None:
    """"When I try to move a wire or something, it lags so much but I can drag the simulator map just fine": a move works out
    only what moves, however many parts the assistant placed, and the drawing is the same as one from the start."""
    window = ghost_window()
    scene, view = window.scene, window.view
    try:
        columns, rows = 12, 10
        scene.resting = True
        for number in range(columns * rows):
            part = create_part("resistor", f"res{number:03d}")
            with window.engine_thread.lock:
                window.engine.add_part(part)
            scene.add_part(part, QPointF(600 + 120 * (number % columns), 90 * (number // columns)))
        for number in range(columns * rows - 1):
            scene._insert_wire((f"res{number:03d}", "2"), (f"res{number + 1:03d}", "1"))
        for number in range(0, columns * (rows - 1), 2):
            scene._insert_wire((f"res{number:03d}", "1"), (f"res{number + columns:03d}", "1"))
        scene.resting = False
        scene._route_wires()
        scene.changed.emit()
        view.fitInView(scene.part_items["res040"].sceneBoundingRect().adjusted(-300, -200, 300, 200), Qt.AspectRatioMode.KeepAspectRatio)
        QTest.qWait(300)

        def as_from_the_start():
            paths, dots, bridges = wire_paths(scene._routes, scene.wire_signatures, scene._junctions)
            assert all(item._path == paths[uid] and item._bridges == bridges.get(uid) and item._junctions == tuple(dots.get(uid, ()))
                       for uid, item in scene.wire_items.items()), "The wires are drawn in another way than from the start"

        drawn, whole = [], []
        trace, joints, lay = WireItem.set_trace, scene._find_joints, scene._lay_wires
        times = []

        def timed(*args):
            began = time.perf_counter()
            lay(*args)
            times.append(time.perf_counter() - began)

        def drag(spot, steps):
            area = view.viewport()
            at = lambda place: view.mapFromScene(place)
            QTest.mousePress(area, Qt.MouseButton.LeftButton, pos=at(spot))
            with patch.object(QApplication, "mouseButtons", staticmethod(lambda: Qt.MouseButton.LeftButton)):
                for step in range(1, 13):
                    place = QPointF(area.mapToGlobal(at(spot + steps * step)))
                    QApplication.sendEvent(area, QMouseEvent(QEvent.Type.MouseMove, QPointF(at(spot + steps * step)), place, Qt.MouseButton.NoButton,
                                                             Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
                    QTest.qWait(20)
            as_from_the_start()
            moving = len(drawn), len(whole), sorted(times)
            QTest.mouseRelease(area, Qt.MouseButton.LeftButton, pos=at(spot + steps * 12))
            QTest.qWait(60)
            as_from_the_start()
            return moving

        with patch.object(WireItem, "set_trace", lambda self, *args: (drawn.append(self.uid), trace(self, *args))), patch.object(
                scene, "_find_joints", lambda: (whole.append(1), joints())[1]), patch.object(scene, "_lay_wires", timed):
            routes = dict(scene._routes)
            runs = [(uid, QPointF(a[0], (a[1] + b[1]) / 2)) for uid, route in routes.items() for a, b in zip(route, route[1:])
                    if a[0] == b[0] and abs(a[1] - b[1]) > 30]
            uid, spot = next((uid, spot) for uid, spot in runs if view.viewport().rect().contains(view.mapFromScene(spot))
                             and scene.item_at_part(spot) is None and (under := scene._trace_at(spot)) is not None and under.uid == uid)
            scene.wire_items[uid].setSelected(True)
            count, searched, took = drag(spot, QPointF(3, 0))
            assert scene._routes[uid] != routes[uid] and all(scene._routes[other] == route for other, route in routes.items() if other != uid)
            assert took and not searched and count < 12 * 20, (count, searched, "A moved wire drew the others again")
            assert took[len(took) // 2] < .012, f"A move of a wire took {1000 * took[len(took) // 2]:.0f} ms"

            for seen in (drawn, whole, times):
                seen.clear()
            scene.clearSelection()
            routes = dict(scene._routes)
            part = scene.part_items["res040"]
            before = part.pos()
            count, searched, took = drag(part.mapToScene(part.body().boundingRect().center()), QPointF(2, 3))
            assert part.pos() != before and took and not searched, (part.pos(), before, len(took), searched, "The part did not move")
            assert took[len(took) // 2] < .012, f"A move of a part took {1000 * took[len(took) // 2]:.0f} ms"
            other = [uid for uid, route in scene._routes.items() if route != routes[uid]]
            assert len(other) < len(routes) / 4, (len(other), "Letting go led the wires on the rest of the map another way")
            assert {uid for uid, ends in scene.wire_signatures.items() if "res040" in (ends[0][0], ends[1][0])} <= set(other)

        # A part on the way of a wire is still avoided, and once it goes the wire is as short as it was.
        window._replace_project(new_project())
        scene = window.scene
        for name, x in (("left", 0), ("right", 600)):
            window.engine.add_part(end := create_part("resistor", name))
            scene.add_part(end, QPointF(x, 0))
        window.engine.add_part(block := create_part("ic-ne555", "block"))
        scene.add_part(block, QPointF(260, 300))
        wire = scene.wire(("left", "2"), ("right", "1"))
        straight = scene._routes[wire]
        item = scene.part_items["block"]
        item.setPos(QPointF(260, -30))
        scene._route_wires()
        body = item.mapRectToScene(item.routing_body())
        around = scene._routes[wire]
        assert len(straight) == 2 < len(around) and not any(
            body.adjusted(1, 1, -1, -1).intersects(QRectF(QPointF(*a), QPointF(*b)).normalized().adjusted(-.1, -.1, .1, .1))
            for a, b in zip(around, around[1:])), around
        item.setPos(QPointF(260, 300))
        scene._route_wires()
        assert scene._routes[wire] == straight, "The wire kept its way around a part that is gone"
    finally:
        close_fixture(window)


def check_cards_that_stay(app) -> None:
    """An assistant adds one part after another. The Inspector keeps the cards that it has, and they still show the readings."""
    window = ghost_window()
    try:
        first = window._add_part("led")
        cards = window._inspector_page.cards
        card = cards[first]
        second = window._add_part("pot")
        window._add_part("dc-supply")
        cards = window._inspector_page.cards
        assert cards[first] is card and second in cards, "The card was made again"
        window._open_page(window._inspector_page)
        window._set_properties(second, {"percent": 40.0})
        window._refresh_live()
        assert cards[second].findChild(QSlider).value() == 40 and any("40%" in label.text() for label in cards[second].findChildren(QLabel))
        window.scene.wire((first, "A"), (MCU, "13"))
        assert window._inspector_page.cards[first] is card and card.isVisible(), "It only moved under its board"
        window._delete_part(first)
        QTest.qWait(50)
        assert first not in window._inspector_page.cards and not (isValid(card) and card.isVisible())
    finally:
        close_fixture(window)


def check_hand_before_assistant(app) -> None:
    """A person drags a wire while an assistant deletes a part. The command comes right after the drag, which it would have ended."""
    window = ghost_window()
    scene, view = window.scene, window.view
    try:
        left, right, other = (window._add_part("resistor", QPointF(x, y)) for x, y in ((600, 100), (800, 220), (600, 320)))
        wire = scene.wire((left, "2"), (right, "1"))
        view.fitInView(scene.wire_items[wire].sceneBoundingRect().adjusted(-120, -120, 120, 120), Qt.AspectRatioMode.KeepAspectRatio)
        with TemporaryDirectory() as folder:
            channel = Channel(window, Path(folder))
            try:
                route = scene._routes[wire]
                a, b = next((a, b) for a, b in zip(route, route[1:]) if a[0] == b[0] and abs(a[1] - b[1]) > 30)
                spot, area = view.mapFromScene(QPointF(a[0], (a[1] + b[1]) / 2)), view.viewport()
                QTest.mousePress(area, Qt.MouseButton.LeftButton, pos=spot)
                with patch.object(QApplication, "mouseButtons", staticmethod(lambda: Qt.MouseButton.LeftButton)):
                    channel._accept("one.json", ["delete", other])
                    for step in range(1, 7):
                        place = spot + QPoint(10 * step, 0)
                        QApplication.sendEvent(area, QMouseEvent(QEvent.Type.MouseMove, QPointF(place), QPointF(area.mapToGlobal(place)),
                                                                 Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
                        QTest.qWait(30)
                    assert other in scene.part_items and scene._trace_gesture is not None, "The command ended the drag"
                QTest.mouseRelease(area, Qt.MouseButton.LeftButton, pos=place)
                QTest.qWait(200)
                assert other not in scene.part_items and scene._routes[wire] != route and wire in scene._manual_routes
                # A button that never comes up, as after a window of the system took the mouse, does not hold the assistant for ever.
                with patch.object(QApplication, "mouseButtons", staticmethod(lambda: Qt.MouseButton.LeftButton)), patch(
                        "gui.assistant.HAND_FIRST", .1):
                    channel._accept("two.json", ["delete", right])
                    QTest.qWait(300)
                    assert right not in scene.part_items
            finally:
                channel.close()
    finally:
        close_fixture(window)


def check_circuit_lost(app) -> None:
    """The process of a running circuit ends by itself: the window says so and stays as it was, and Play works again."""
    with patch.dict(os.environ, MCU_SIM_CORE="process"):
        window = ghost_window()
    try:
        led, before = window._add_part("led", QPointF(420, -80)), []
        for _ in range(2):
            assert window._load_firmware(str(Path(__file__).parent / "sketches" / "io.hex")) and window.engine.away
            before.append(window._circuit_snapshot())
            window.engine._link._process.kill()
            told = time.monotonic() + 5
            while not ((notice := getattr(window, "_lost_notice", None)) and notice.isVisible()):
                assert time.monotonic() < told, "nobody is told"
                app.processEvents()
                time.sleep(.01)
            assert not window.engine.live and "unchanged" in window._lost_notice.text() and not window._circuit_on
            window._lost_notice.close()
        assert before[0] == before[1] == window._circuit_snapshot() and led in window.scene.part_items
    finally:
        close_fixture(window)
    assert window.engine._link is None


def check_seen_at_once(app) -> None:
    """Without a graphics card, too, a wire shows as soon as it is there, also far from the middle of the map."""
    window = ghost_window()
    view, seen = window.view, []

    class Watch(QObject):
        def eventFilter(self, _watched, event):
            if event.type() == QEvent.Type.Paint:
                seen.append(event.region())
            return False

    try:
        scene = window.scene
        below = scene.sceneRect().bottom() + 200
        one, two = (window._add_part("resistor", QPointF(x, below)) for x in (300, 600))
        view.centerOn(500, below)
        QTest.qWait(150)
        watch = Watch()
        view.viewport().installEventFilter(watch)
        scene.wire((one, "2"), (two, "1"), waypoints=[(500, round(below) + 150)], free=True)
        scene.edited.emit()
        QTest.qWait(150)
        corner = view.mapFromScene(QPointF(500, round(below) + 150))
        assert view.viewport().rect().contains(corner) and any(region.contains(corner) for region in seen), (corner, seen)
    finally:
        close_fixture(window)


def check_kept_picture(app) -> None:
    """The view keeps a picture of the map without its charges. After every edit it is the one that a fresh start draws."""
    with patch.dict(os.environ, MCU_SIM_CORE="window"):  # it sets a pin of the running circuit by itself
        window = ghost_window()
    try:
        view, scene, engine = window.view, window.scene, window.engine
        drawn = []

        def same(step):
            app.processEvents()
            view.viewport().repaint()
            kept, kept_areas = view.picture.copy(), view.draw_picture()
            assert not kept_areas, (step, kept_areas)
            view._pictured = None
            view.draw_picture()
            line = kept.bytesPerLine()
            before, after = bytes(kept.constBits()), bytes(view.picture.constBits())
            for y in range(0, len(before), line):
                if (one := before[y:y + line]) != (other := after[y:y + line]):
                    # Smoothed drawings round a little differently at the edge of a piece, which nobody can see.
                    worst = max(abs(a - b) for a, b in zip(one, other))
                    assert worst < 24, (step, y // line, worst)

        same("the first look")
        led, resistor, chip, supply = (window._add_part(kind, QPointF(x, y)) for kind, x, y in (
            ("led", 420, -80), ("resistor", 520, 40), ("ic-74hc08", 460, 140), ("dc-supply", 560, 260)))
        view.frame_board()
        same("parts")
        wires = [scene.wire(*ends) for ends in (((MCU, 9), (led, "A")), ((led, "K"), (resistor, "1")), ((resistor, "2"), (MCU, "GND1")))]
        assert all(wires)
        same("wires")
        real = view.render
        with patch.object(view, "render", lambda painter, target, source: (drawn.append(source), real(painter, target, source))):
            scene.part_items[led].moveBy(30, 15)
            same("a moved part")
        whole = view.viewport().rect()
        assert drawn[-1] == whole and all(area.width() * area.height() < .5 * whole.width() * whole.height() for area in drawn[:-1]), drawn
        scene.part_items[chip].setSelected(True)
        same("a selection")
        scene.rotate_selected() if hasattr(scene, "rotate_selected") else scene.part_items[chip].setRotation(90)
        same("a turned part")
        spot = view.mapFromScene(scene.part_items[resistor].mapToScene(scene.part_items[resistor].pads()[0].pos))
        QTest.mouseMove(view.viewport(), spot)
        same("a pin under the pointer")
        QTest.mouseMove(view.viewport(), QPoint(3, 3))
        same("a pointer that left")
        engine.set_live(True)
        engine.hub.mcu_update(9, mode="out", level=1)
        for item in scene.part_items.values():
            item.refresh()
        scene.refresh_wires(engine.hub, .5)
        same("a lit LED")
        scene.refresh_stress({led: ("Burning · Overcurrent", "detail", False), resistor: ("Burned", "detail", True)}, {led: .7})
        same("warnings")
        scene.refresh_stress({led: ("Warm", "detail", False)}, {led: .2})
        same("another warning")
        scene.refresh_stress({}, {})
        same("no more warnings")
        view.zoom(2)
        same("a closer look")
        view._pan_by(QPoint(37, -21))
        same("another place")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            scene.delete_selected() if hasattr(scene, "delete_selected") else None
        same("a deleted part")
        window._theme_chosen("default")
        same("the dark look")
        window._theme_chosen("light")
        window.resize(window.width() - 90, window.height() - 60)
        same("a smaller window")

        # The charges are not in it, and they alone never draw it again.
        scene.refresh_wires(engine.hub, .7)
        with patch.object(view, "render") as render:
            app.processEvents()
            shown = view.viewport().grab().toImage()
            assert not render.called
        flowing = next(wire for wire in scene.wire_items.values() if wire._flow is not None)
        assert flowing._flow[0] in "+−" and shown.convertToFormat(view.picture.format()) != view.picture
    finally:
        window._theme_chosen("light")
        close_fixture(window)


def check_serial_lines(app) -> None:
    """The Serial page has the rates of MCU Flasher, follows the sketch, and says what is wrong with a wired line."""
    window = ghost_window()
    try:
        scene = window.scene
        first = next(iter(scene.boards))
        second = window._add_part("board:uno", QPointF(0, 700))
        serials = {uid: window._programs[uid].serial for uid in (first, second)}
        rates = [serials[first].baud.itemData(row) for row in range(serials[first].baud.count())]
        assert rates == list(MONITOR_BAUD_RATES)

        window.bridge.take_serial()
        for uid in (first, second):
            window.bridge._push_serial(ord("A"), uid)
        assert window._load_firmware(str(Path(__file__).parent / "sketches" / "shift.hex"), uid=second, active=False)
        assert window.bridge.take_serial() == {first: b"A"}, "A new program on one Uno loses what another one just sent"

        def note(uid):
            window._update_uart_links()
            return serials[uid]._note.text()

        window._uno_baud(first, 9600)
        window._uno_baud(second, 115200)
        assert serials[second].rate == 115200, "The monitor must follow Serial.begin()"
        scene.wire((first, "1"), (second, "0"))
        scene.wire((first, "0"), (second, "1"))
        assert "9600" in note(second) and "115200" in note(second), note(second)
        window._uno_baud(second, 9600)
        assert not note(first) and not note(second), "USB joins the grounds of both boards"
        scene.boards[second].usb_enabled = False
        assert "GND" in note(first) and "GND" in note(second)
        scene.boards[second].usb_enabled = True
        window._update_uart_links()
        assert window._uart_links == {(first, 0): [(second, 0)], (second, 0): [(first, 0)]}

        serials[first].baud.setCurrentIndex(rates.index(300))
        serials[first].baud.activated.emit(rates.index(300))
        assert "9600" in note(first), "Another rate than the sketch's needs its note"
        window._uno_baud(first, 9600)
        assert serials[first].rate == 300, "The person's own choice stays"
        with patch.object(window.engine, "runs", return_value=False):
            window._receive_serial(first, b"Hello from the Uno", 0, 9600)
            window._receive_serial(second, b"Hello from the Uno", 0, 9600)
        assert "Hello" in serials[second].view.toPlainText()
        assert "Hello" not in serials[first].view.toPlainText()

        def rewire(*ends):
            for wid in tuple(scene.wire_items):
                scene.remove_wire(wid)
            for a, b in ends:
                assert scene.wire(a, b)
            window._update_uart_links()

        rewire(((first, "1"), (first, "0")))
        assert window._uart_links == {(first, 0): [(first, 0)]}, "A board hears itself when its TX is wired to its RX"
        rewire(((first, "1"), (second, "10")), ((first, "0"), (second, "11")))
        assert not window._uart_links and window._soft_lines == {(first, 0): board_pin(first, 1)}
        assert set(window.engine._readers) == {board_pin(first, 0)}, "SoftwareSerial reaches a hardware port both ways"

        esp = window._add_part("board:esp32-devkit-v4", QPointF(700, 0))
        window._programs[esp].esp.uarts = {0: (1, 3), 1: (27, 26), 2: (25, 4)}  # Serial1 and Serial2 on their usual pins
        rewire(((first, "1"), (esp, "26")), ((esp, "27"), (esp, "4")), ((esp, "25"), (first, "0")))
        assert window._uart_links == {(first, 0): [(esp, 1)], (esp, 1): [(esp, 2)], (esp, 2): [(first, 0)]}
    finally:
        close_fixture(window)


def check_resized_parts() -> None:
    """A part that took another size stands where a new one of that size would, so a project opens as it was left."""
    sizes = {"lcd": {"cols": "20", "rows": "4"}, "lcd-i2c": {"cols": "20", "rows": "4"}, "inductor": {"inductance": 1.0, "unit": "H"},
             "battery-aa": {"cells": 4}, "battery-aaa": {"cells": 3}, "battery-cr2032": {"chemistry": "CR2450"}, "relay-board": {"channels": 9}}
    pins = lambda scene: {pad.name: scene._terminal_point(("p", pad.name)) for pad in scene.part_items["p"].pads()}
    for (kind, props), angle, mirrored in product(sizes.items(), range(0, 360, 45), (False, True)):
        scene = CircuitScene()
        part = create_part(kind, "p")
        scene.add_part(part, QPointF(900, 300), angle, mirrored)
        first, *_ = scene.part_items["p"].pads()
        scene.wire((MCU, "GND"), ("p", first.name))
        start = pins(scene)[first.name]
        for name, value in props.items():
            part.set_prop(name, value)
        scene.refresh_parts()
        assert max(abs(a - b) for a, b in zip(start, pins(scene)[first.name])) <= (5 if angle % 90 else 0), (kind, angle, mirrored)
        state = json.loads(json.dumps(schematic.circuit_snapshot(scene)))
        again = schematic.restore_circuit(state)
        assert pins(again) == pins(scene) and schematic.circuit_snapshot(again) == schematic.circuit_snapshot(scene), (kind, angle, mirrored)

    # A relay board that is turned and gets fewer channels loses the wires of the others, and nothing else.
    scene = CircuitScene()
    part = create_part("relay-board", "p", {"channels": 8})
    scene.add_part(part, QPointF(900, 300), 90)
    for pin, end in (("2", "IN1"), ("3", "IN8"), ("4", "COM8")):
        scene.wire((MCU, pin), ("p", end))
    part.set_prop("channels", 2)
    scene.refresh_parts()
    assert list(scene.wire_signatures.values()) == [((MCU, "2"), ("p", "IN1"))]

    # Until drawing 6 such a part was written down with a place that moved it when the project was opened again. These are
    # from that version: where the part was, where one of its pins stood, and how it is connected.
    wire = lambda pin, route: {"ends": [[MCU, "2"], ["p", pin]], "route": [[435, 75], [435, 50], *route], "manual": False, "color": None}
    large = {"cols": "20", "rows": "4"}
    for kind, angle, mirrored, props, pin, spot, wires in (
            ("lcd", 90, False, large, "GND", (1230, 205), [wire("RS", [[1245, 50], [1245, 250], [1230, 250]])]),
            ("lcd", 0, True, large, "GND", (1340, 315), [wire("RS", [[1295, 50], [1295, 315]])]),
            ("inductor", 180, False, {"inductance": 1.0, "unit": "pH", "rating": 5.0}, "2", (885, 300), [wire("1", [[960, 50], [960, 300]])]),
            ("battery-aa", 0, True, {"cells": 2}, "GND", (965, 305), [wire("V+", [[935, 50], [935, 305]])])):
        data = schematic.circuit_snapshot(CircuitScene())
        place = [945, 300] if kind == "battery-aa" else [900, 300]
        data.update(drawings=5, wires=wires, parts=[{"id": "p", "kind": kind, "props": props, "position": place, "rotation": angle, "mirrored": mirrored}])
        scene = schematic.restore_circuit(data)
        assert scene._terminal_point(("p", pin)) == spot, (kind, angle, mirrored, scene._terminal_point(("p", pin)))
        assert schematic.circuit_snapshot(scene)["wires"][0]["route"] == wires[0]["route"], "The wire keeps its way"
        same = schematic.restore_circuit(schematic.circuit_snapshot(scene))
        assert same._terminal_point(("p", pin)) == spot, "From then on the place is right"
    # Without a wire of its own, the holes tell it.
    bare = CircuitScene(board_key=None)
    bare.add_part(create_part("breadboard-small", "bb"), QPointF(0, 0))
    bare.add_part(create_part("lcd-i2c", "p"), QPointF(400, 400), 270)
    item, hole = bare.part_items["p"], bare.part_items["bb"].pad_named("C10").pos
    for name, value in large.items():
        item.part.set_prop(name, value)
    bare.refresh_parts()
    item.setPos(item.pos() + hole - item.mapToScene(item.pad_named("GND").pos))
    assert len(stood := bare._find_joints()) == 4
    data = schematic.circuit_snapshot(bare)
    now, old = QPointF(290, snap(item.part.SIZE[1] / 2)), QPointF(240, snap(create_part("lcd-i2c", "").SIZE[1] / 2))
    turned = lambda point: point - QTransform().rotate(270).map(point)
    data["parts"][1]["position"] = list((item.pos() + turned(now) - turned(old)).toTuple())
    data["drawings"] = 5
    assert sorted(schematic.restore_circuit(data)._find_joints()) == sorted(stood)
    assert not schematic.restore_circuit({**data, "drawings": 6})._find_joints(), "Without that it stands beside them"


def check_older_sizes() -> None:
    """A project from before parts had one scale opens with room between them, every wire, and nothing plugged in."""
    row = lambda kind, uid, x, y, **props: {"id": uid, "kind": kind, "position": [x, y], "rotation": 0, "props": props}
    data = {"version": 4, "junctions": {}, "schematic": None, "captions": {"led": [15, 30]},
            "boards": [{"id": MCU, "type": "uno", "position": [0, 0], "usb": True}],
            "parts": [row("breadboard-tiny", "bb", 500, 0), row("ic-74hc32", "ic", 520, 40), row("led", "led", 500, 150),
                      row("led", "led2", 560, 150), row("dc-supply", "psu", 620, 150), row("oled", "oled", 780, 150)],
            "wires": [{"ends": [["led", "A"], ["mcu", "13"]], "route": [[520, 215], [520, 260], [200, 260]],
                       "manual": False, "color": None}]}
    scene = schematic.restore_circuit(data)
    assert len(scene.wire_items) == 1 and not scene._joints
    bodies = [scene.part_items[uid].mapRectToScene(scene.part_items[uid].wire_body()).adjusted(1, 1, -1, -1)
              for uid in ("led", "led2", "psu", "oled")]
    assert not any(a.intersects(b) for index, a in enumerate(bodies) for b in bodies[index + 1:])
    saved = schematic.circuit_snapshot(scene)
    assert saved["pitch"] == PITCH
    # A part from before it was drawn anew keeps what the breadboard joined it to, whichever way it was turned.
    for (kind, (until, pins, middle)), (angle, mirrored) in product(schematic._OLD_PINS.items(), ((0, False), (90, False), (180, True))):
        if not pins:
            continue  # the bare AA battery fitted into no hole
        bare = CircuitScene(board_key=None)
        bare.add_part(create_part("breadboard-small", "bb"), QPointF(0, 0))
        hole, anchor = bare.part_items["bb"].pad_named("D8").pos, next(iter(pins))
        turn = QTransform().rotate(angle).scale(-1 if mirrored else 1, 1)
        spots = {name: turn.map(QPointF(*spot) - QPointF(*middle)) for name, spot in pins.items()}
        saved_part = {"id": "o", "kind": kind, "props": {}, "rotation": angle, "mirrored": mirrored,
                      "position": list((hole - spots[anchor] - QPointF(*middle)).toTuple())}
        data = schematic.circuit_snapshot(bare)
        data["parts"].append(saved_part)
        data["drawings"] = until
        if not until:
            del data["drawings"]
        restored = schematic.restore_circuit(data)
        joined = {pin: end for (_, pin), end in restored.wire_signatures.values()}
        under = {name: restored.hole_under(hole + spot - spots[anchor], restored.breadboards()) for name, spot in spots.items()}
        assert joined == {name: end for name, end in under.items() if end} and joined[anchor] == ("bb", "D8"), (kind, angle, joined, under)
        assert kind != "oled" or angle == 90 or len(joined) == 4
        assert not any(owner == "o" for (owner, _pin), _hole in restored._find_joints())
        again = schematic.restore_circuit(schematic.circuit_snapshot(restored))
        assert len(again.wire_signatures) == len(joined) and again.part_items["o"].pos() == restored.part_items["o"].pos()
    again = schematic.restore_circuit(saved)
    assert [item.pos() for item in again.part_items.values()] == [item.pos() for item in scene.part_items.values()]
    try:
        schematic.restore_circuit({**saved, "pitch": PITCH + 1})
    except ValueError:
        pass
    else:
        raise AssertionError("A project with another scale must be refused")


CHECKS = (
    check_phone_screen,
    check_crossing,
    check_flat_crossings,
    check_round_bends,
    check_no_wire_on_another,
    check_power_wire_alignment,
    check_charge_sign_layer,
    check_short_routes,
    check_terminal_alignment,
    check_supply_controls,
    check_sensor_controls,
    check_new_instruments,
    check_added_parts, check_buzzers, check_keypads, check_choosing_keys, check_trigger_keys, check_text, check_pasted_image, check_drawing,
    check_trimmers,
    check_map_layout,
    check_own_current, check_burning_label,
    check_rightward_wiring, check_added_joint, check_run_keys,
    check_rotated_led_wiring,
    check_connections,
    check_joints,
    check_board_controls,
    check_rounded_junction,
    check_rail_colors,
    check_manual_routing,
    check_terminal_hover,
    check_bare_map,
    check_whole_wires,
    check_every_part_is_kept, check_resized_parts, check_schematic_file,
    check_schematic_view, check_schematic_landscape,
    check_schematic_editing,
    check_title_bar, check_empty_places, check_schematic_drawn_when_needed, check_schematic_stays_neat, check_draining_battery, check_pause,
    check_panel_tabs,
    check_open_map,
    check_power_and_pins,
    check_undervolt,
    check_board_tabs_and_cards,
    check_project_choices,
    check_board_artwork, check_chip_artwork, check_microbit_art,
    check_board_and_rotation,
    check_breadboard_variants,
    check_placement,
    check_component_library,
    check_circuit_history,
    check_body_only,
    check_views,
    check_wire_colors,
    check_whole_pictures,
    check_breadboard_pitch,
    check_plugged_parts, check_touching_pins, check_led_legs, check_pin_tags, check_hops_under_parts, check_part_card,
    check_slanted_parts,
    check_button_flow,
    check_flow_direction,
    check_data_charges,
    check_board_inputs,
    check_alternating_charges, check_transformer_charges, check_transformer_symbols,
    check_multimeter,
    check_printed_parts,
    check_drawing_and_engine_take_turns,
    check_circuit_lost,
    check_seen_at_once, check_kept_picture,
    check_dragged_map, check_moving_in_a_large_circuit, check_cards_that_stay,
    check_hand_before_assistant,
    check_serial_lines,
    check_older_sizes,
)

if __name__ == "__main__":
    settings = TemporaryDirectory()
    config.LOCAL_GUI_CONFIG = config.GUI_CONFIG_FILE = Path(settings.name) / "gui_config.json"  # not the owner's recents
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, settings.name)
    app = QApplication([])
    theme.apply_application_theme(app)
    names = {check.__name__.removeprefix("check_") for check in CHECKS}
    made = {name.removeprefix("check_") for name, check in list(globals().items())  # one with another argument is a helper
            if name.startswith("check_") and check.__code__.co_varnames[:check.__code__.co_argcount] in ((), ("app",))}
    if missed := (made | set(sys.argv[1:])) - names:
        sys.exit(f"Not in CHECKS: {', '.join(sorted(missed))}")
    for check in CHECKS:  # test_wiring.py open_map runs that check alone
        if not sys.argv[1:] or check.__name__.removeprefix("check_") in sys.argv[1:]:
            check(*(app,) * check.__code__.co_argcount)
    print("Wiring, straight routes, project choices, circuit history and clipboard passed")
