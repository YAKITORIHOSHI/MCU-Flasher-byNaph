"""The map as the graphics card draws it, against the one that the processor draws. On Linux it opens its own hidden
screen with xvfb-run and draws with Mesa's software OpenGL, so it needs no card and never shows on the desktop."""

import os
import shutil
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

if sys.platform != "win32" and "MCU_SIM_HIDDEN_SCREEN" not in os.environ:
    if not shutil.which("xvfb-run"):
        print("SKIPPED: xvfb-run is not installed, and this test does not open windows on the desktop")
        raise SystemExit(0)
    env = dict(os.environ, MCU_SIM_HIDDEN_SCREEN="1", QT_QPA_PLATFORM="xcb", LIBGL_ALWAYS_SOFTWARE="1", __GLX_VENDOR_LIBRARY_NAME="mesa")
    env.pop("WAYLAND_DISPLAY", None)
    os.execvpe("xvfb-run", ["xvfb-run", "-a", "-s", "-screen 0 1600x1000x24 +extension GLX -nolisten tcp",
                            sys.executable, "-B", *sys.argv], env)

if sys.platform == "win32":
    os.environ["QT_QPA_PLATFORM"] = "windows"
os.environ["MCU_SIM_EDITOR"] = "plain"
os.environ["MCU_SIM_GPU"] = "any"  # software counts as a graphics card here
os.environ["MCU_SIM_CORE"] = "window"  # it holds the running circuit still, to draw the same moment in two ways
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from PySide6.QtCore import QByteArray, QDate, QEventLoop, QPoint, QPointF, QRectF, QSettings, Qt, QTimer
from PySide6 import QtGui
from PySide6.QtGui import QImage, QRhi, QRhiDriverInfo
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox

from gui import map_surface, theme, windows_cards
from gui.about import show_about
from gui.canvas_items import BitTrain, _component_svg, _draw_svg
from gui.main_window import CARD_RESTS, MainWindow
from gui.map_surface import SHADERS, MapSurface
from gui.projects import new_project
from sim.parts import CATALOG
from sim.pinhub import MCU
from test_wiring import close_fixture


def wait(milliseconds) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def until(ready, seconds=8) -> None:
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "it did not happen in time"
        wait(20)


def compare(window, step) -> None:
    """Both ways to draw the same moment. The card smooths edges in a slightly different way."""
    view = window.view
    wait(60)
    until(lambda: view._surface is None or view._surface.settled)
    assert view._surface is not None, (step, window.drawn_by)
    assert not view._surface.odd, (step, "these are drawn as pictures instead of shapes", view._surface.odd)
    card = view._surface.grabFramebuffer().convertToFormat(QImage.Format.Format_RGB888)
    surface, view._surface, view._pictured = view._surface, None, None
    try:
        surface.hide()
        other = view.viewport().grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
    finally:
        view._surface = surface
        surface.show()
    if folder := os.environ.get("KEEP"):
        card.save(f"{folder}/{step}-card.png")
        other.save(f"{folder}/{step}-processor.png")
    assert card.size() == other.size(), (step, card.size(), other.size())
    wrong = 0
    for y in range(card.height()):
        one, two = bytes(card.constScanLine(y)), bytes(other.constScanLine(y))
        if one != two:
            wrong += sum(abs(a - b) > 60 for a, b in zip(one, two))
    share = wrong / (3 * card.width() * card.height())
    print(f"  {step}: {share:.4%} differs")
    assert share < .001, (step, share)


def check_choice() -> None:
    """"I can't check the GPU on windows": a virtual screen in front of the real card does not hide it. And "set the settings on
    max performance": of two real cards, the strongest."""
    kinds = QRhiDriverInfo.DeviceType

    def chosen(*cards, best=OSError("this Windows does not rank them")):
        with patch.dict(os.environ), patch.object(map_surface, "strongest", side_effect=[best]):
            os.environ.pop("QT_D3D_ADAPTER_INDEX", None)
            map_surface._choose_card([SimpleNamespace(info=lambda name=name, kind=kind: SimpleNamespace(deviceName=QByteArray(name), deviceType=kind))
                                      for name, kind in cards])
            return os.environ.get("QT_D3D_ADAPTER_INDEX")

    basic, inner = (b"Microsoft Basic Render Driver", kinds.CpuDevice), (b"Intel(R) UHD Graphics", kinds.IntegratedDevice)
    real, unknown = (b"NVIDIA GeForce RTX 2060 SUPER", kinds.DiscreteDevice), (b"NVIDIA GeForce RTX 2060 SUPER", kinds.UnknownDevice)
    assert chosen(real) is chosen(real, basic) is chosen(basic) is chosen() is None, "Windows' own choice stays when it is the only one"
    assert chosen(basic, real) == chosen(basic, unknown) == "1"
    assert chosen(inner, real, best=1) == "1" and chosen(basic, inner, real, best=2) == "2" and chosen(real, inner, best=0) is None
    assert chosen(inner, real) is None and chosen(basic, inner, real) == "1", "Without an answer, the first real one"
    if sys.platform == "win32":
        cards = QRhi.enumerateAdapters(QRhi.Implementation.D3D11, QtGui.QRhiD3D11InitParams())
        names = [map_surface._described(card.info()) for card in cards]
        try:
            best = windows_cards.strongest()
        except OSError as problem:
            assert all(pretends for _name, pretends in names), (names, problem)
        else:
            assert not names[best][1], (names, best)
            print(f"Windows calls {names[best][0]} the strongest of {[name for name, _pretends in names]}")
    print("The strongest graphics card is chosen, also behind one that only pretends")


def alive(engine) -> None:
    """The circuit of these pictures runs without its thread, so nothing changes between the two ways to draw it."""
    engine.set_live(True)
    engine.set_live = lambda _live: None


def check_every_part(window) -> None:
    """Each kind of part draws itself on the card with shapes, plain, turned, chosen and broken."""
    view, scene = window.view, window.scene
    x = y = high = 0
    for kind in CATALOG:
        item = scene.part_items[window._add_part(kind, QPointF(0, 0))]
        room = item.footprint()
        if x + room.width() > 5200:
            x, y, high = 0, y + high + 40, 0
        item.setPos(x - room.x(), y - room.y() + 700)
        x, high = x + room.width() + 30, max(high, room.height())
    items = list(scene.part_items.values())
    scene.clearSelection()
    view.frame_board()
    compare(window, "every part")
    for number, item in enumerate(items):
        item.setRotation(item.TURN * (1 + number % 3))
        item.set_mirrored(number % 5 == 0)
    compare(window, "every part, turned")
    for number, item in enumerate(items):
        item.setSelected(True)
        item.set_stress(.6 if number % 2 else 0, number % 4 == 0)
    compare(window, "every part, chosen")
    view.resetTransform()
    view.scale(1.3, 1.3)
    for number in range(0, len(items), 12):
        view.centerOn(items[number])
        compare(window, f"near {items[number].part.KIND}")
    scene.clearSelection()
    for uid in list(scene.part_items):
        scene.remove_part(uid)
    until(lambda: not scene.part_items)


def check_live_parts(window) -> None:
    """"As for GPU it can be used on the TFT or OLED display": the glass comes from the memory of the display, and lights and
    motors change nothing but a few numbers."""
    view, scene = window.view, window.scene
    glass = bytes((7 * number ^ number >> 5) % 256 for number in range(2 * 240 * 320))
    states = [("oled", {"on": True, "fb": glass[:1024], "height": 64}), ("oled", {"on": True, "fb": glass[:512], "height": 32, "invert": True}),
              ("tft-gmt130", {"on": True, "light": .6, "version": 9}), ("tft-touch", {"on": True, "light": 1.0, "version": 9}),
              ("lcd", {"on": True, "powered": True, "light": .8, "contrast": .9, "grid": [list(b"Hello world 123 "), list(b"gjpqy {}~ %&@ ")],
                       "cursor": (0, 2), "cursor_on": True}),
              ("led", {"display_brightness": .5}), ("servo", {"angle": 33}), ("dc-motor", {"angle": 77, "rpm": 5000}), ("stepper", {"angle": 50}),
              ("neopixel-ring-12", {"colors": glass[:36]}), ("light-bulb", {"light": .7}), ("buzzer", {"active": True, "frequency": 1200}),
              ("vibration-motor", {"shake": .7}), ("seven-segment", {"segments": (1, .5, 1, 0, .2, 1, 1, 1)}),
              ("keypad-4x4", {"down": ("5", "A"), "held": ("A",)}), ("button-matrix", {"down": ("S6",), "held": ()})]
    items = []
    for number, (kind, state) in enumerate(2 * states):
        item = scene.part_items[window._add_part(kind, QPointF(320 * (number % 8), 500 + 480 * (number // 8)))]
        real = item.part.state()
        item.part.state = lambda real=real, state=state: {**real, **state}
        item.part.picture = lambda item=item: glass[:2 * item.part.COLUMNS * item.part.GLASS]
        if number >= len(states):
            item.setRotation(90)
        item.refresh()
        items.append(item)
    scene.clearSelection()
    view.frame_board()
    compare(window, "in a run")
    for item in items[::3]:
        view.resetTransform()
        view.scale(2.4, 2.4)
        view.centerOn(item)
        compare(window, f"{item.part.KIND} from near")
    assert items[0].GLASS == type(items[0]).GLASS == QRectF(18, 40, 128, 64), "a turned display does not shrink the glass"

    # Of a picture behind a border only the piece inside it shows, as with one pressed key of a keypad.
    item, pressed = items[1], _component_svg("BASIC/pushbutton-pressed.svg")

    def with_a_piece(painter, rect):
        painter.save()
        painter.setClipRect(QRectF(rect.x() + rect.width() / 4, rect.y() + rect.height() / 4, rect.width() / 3, 2 * rect.height()))
        _draw_svg(painter, pressed, rect)
        painter.restore()
    item.draw_body = with_a_piece
    item.update()
    view.centerOn(item)
    compare(window, "a piece of a picture")
    del item.draw_body
    item.update()
    view.frame_board()

    # What moves is a few bytes for the card. Nothing else is painted for it, and moving or zooming the map paints nothing at all.
    surface = view._surface
    wait(60)
    until(lambda: surface.settled)
    painted, real = [], MapSurface._paint
    with patch.object(MapSurface, "_paint", lambda self, item: (painted.append(item), real(self, item))):
        for step in range(5):
            view._pan_by(QPoint(8, -5))
            wait(30)
        assert not painted, "a moved map is painted anew"
        view.zoom(1)
        wait(30)
        assert not painted, "a zoom does not wait for texts"
        with patch.object(view, "grid_tile", wraps=view.grid_tile) as tiles:
            for step in range(8):
                view.zoom(.1 if step % 2 else -.1)
                wait(20)
            during = tiles.call_count
            wait(120)
            until(lambda: surface.settled)
        assert during < 4 and tiles.call_count > during, "the grid is stretched while somebody zooms, and drawn anew after it"
        wait(60)
        until(lambda: surface.settled)
        painted.clear()
        items[5].part.state = lambda real=items[5].part.state(): {**real, "display_brightness": .9}
        items[5].refresh()
        wait(60)
        assert set(painted) == {items[5]}, "one light paints one part"

        # Enter in a field of the card changes a part that stays chosen, and the map shows it at once.
        for kind, change in ("relay-board", {"channels": 8}), ("battery-aa", {"cells": 3}), ("battery-aaa", {"cells": 3}), ("resistor", {"ohms": 47}):
            uid = window._add_part(kind, QPointF(0, 2600))
            item = scene.part_items[uid]
            scene.clearSelection()
            item.setSelected(True)
            view.centerOn(item)
            wait(60)
            until(lambda: surface.settled)
            painted.clear()
            window._set_properties(uid, change)
            wait(60)
            assert item in painted and item.isSelected(), f"{kind} shows {change} only after something else is chosen"
    for uid in list(scene.part_items):
        scene.remove_part(uid)


def check_charges(window) -> None:
    """"The charge flow animation": the card moves the charges. Data wires carry the bits of their bytes, others a value."""
    view, scene, hub = window.view, window.scene, window.engine.hub
    display, led = window._add_part("tft-gmt130", QPointF(520, 60)), window._add_part("led", QPointF(400, -90))
    wires = [((MCU, 13), (display, "SCK")), ((MCU, 11), (display, "SDA")), ((MCU, 10), (display, "DC")), ((MCU, "3V3"), (display, "VCC")),
             ((MCU, "GND1"), (display, "GND")), ((MCU, 6), (led, "A")), ((led, "K"), (MCU, "GND1"))]
    assert all(scene.wire(*ends) for ends in wires)
    scene.clearSelection()
    view.frame_board()
    hub.mcu_update(10, mode="out", level=1)
    hub.mcu_update(6, mode="out", level=0, duty=.4)
    for elapsed in (.3, .7, 1.1, 1.13, 2.6, 7.7):
        hub.live = True
        hub.sent[(MCU, 13)], hub.sent[(MCU, 11)] = "10110010", f"{int(elapsed * 97) % 256:08b}"
        scene.refresh_wires(hub, elapsed)
        assert {type(wire._flow[0]) for wire in scene.wire_items.values() if wire._flow} == {str, BitTrain}
        compare(window, f"charges at {elapsed} s")
    # They go on without a new shape, until the next bit sets off.
    surface = view._surface
    before = bytes(surface._sheets["charges"].data)
    hub.live = True
    scene.refresh_wires(hub, 7.71)
    wait(60)
    assert before and bytes(surface._sheets["charges"].data) == before and surface._come > 0
    for step in (-4, 9):
        view.zoom(step)
        compare(window, f"charges after a zoom by {step}")
    for uid in list(scene.part_items):
        scene.remove_part(uid)
    view.frame_board()


def check_starts(window) -> None:
    """No checkbox: the card draws by itself, also for somebody who had turned it off, but not after it stopped the app twice."""
    settings = theme.saved_settings()
    today = QDate.currentDate()
    for left, uses, stays in (("off", True, "starting"), ("on", True, "starting"), ("starting", True, "starting again"),
                              ("starting again", False, "rests until " + today.addDays(CARD_RESTS).toString(Qt.DateFormat.ISODate)),
                              ("rests until " + today.addDays(1).toString(Qt.DateFormat.ISODate), False, None),
                              ("rests until " + today.toString(Qt.DateFormat.ISODate), True, "starting")):
        settings.setValue("graphics_card", left)
        with patch.object(window.view, "use_graphics_card") as use:
            window._use_graphics_card()
        assert use.called == uses and settings.value("graphics_card") == (stays or left), (left, use.called, settings.value("graphics_card"))
        assert uses or "could not start" in window.drawn_by
    with patch.dict(os.environ, MCU_SIM_GPU=""), patch.object(map_surface, "_described", return_value=("Basic Render Driver", True)):
        window._use_graphics_card()  # a card that only pretends to be one
    assert window.view._surface is None and "no graphics card that helps" in window.drawn_by and settings.value("graphics_card") == "on"
    box = show_about(window, window.drawn_by)
    assert "no graphics card that helps" in box.informativeText()
    box.close()


def main() -> int:
    check_choice()
    assert (SHADERS / "map.vert.qsb").is_file() and (SHADERS / "map.frag.qsb").is_file()
    folder = TemporaryDirectory()
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, folder.name)
    app = QApplication([])
    theme.apply_application_theme(app)
    window = MainWindow()
    window._replace_project(new_project(board_key="uno"))
    window.resize(1300, 850)
    window.show()
    until(lambda: window.view._surface is None or window.view._surface._done)
    view, scene, engine = window.view, window.scene, window.engine
    assert isinstance(view._surface, MapSurface), window.drawn_by
    print("drawn by", view._surface.name)
    assert theme.saved_settings().value("graphics_card") == "on" and "drawn by" in window.drawn_by
    assert not [box for box in window.findChildren(QCheckBox) if "GPU" in box.text()], "\"Remove the GPU checkbox on top\""
    led, resistor = window._add_part("led", QPointF(420, -80)), window._add_part("resistor", QPointF(520, 40))
    assert all(scene.wire(*ends) for ends in (((MCU, 9), (led, "A")), ((led, "K"), (resistor, "1")), ((resistor, "2"), (MCU, "GND1"))))
    view.frame_board()
    window._ui_timer.stop()
    window._frame_timer.stop()
    window.engine_thread.stop()
    compare(window, "circuit")
    scene.part_items[led].moveBy(30, 15)
    compare(window, "moved")
    alive(engine)
    engine.hub.live = True
    engine.hub.mcu_update(9, mode="out", level=1)
    for item in scene.part_items.values():
        item.refresh()
    scene.refresh_wires(engine.hub, .5)
    scene.refresh_wires(engine.hub, .8)
    assert any(wire._flow for wire in scene.wire_items.values())
    compare(window, "charges")
    assert view._surface._sheets["charges"].runs
    scene.refresh_stress({led: ("Burning · Overcurrent", "detail", False)}, {led: .7})
    compare(window, "warning")
    scene.refresh_stress({}, {})
    view.zoom(2)
    view._pan_by(QPoint(31, -17))
    compare(window, "closer")
    window._theme_chosen("default")
    compare(window, "dark")
    for part in (led, resistor):
        scene.remove_part(part)
    check_live_parts(window)
    window._theme_chosen("light")
    check_charges(window)
    check_every_part(window)
    window._theme_chosen("default")

    # A dragged selection shows over the map, and so does everything else that lies there.
    port, before = view.viewport(), window.grab().toImage()
    for _ in range(5):  # on a real screen the real mouse can lie over the window and end the drag
        QTest.mousePress(port, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
        QTest.mouseMove(port, QPoint(120, 60))
        QTest.mouseMove(port, QPoint(200, 90))
        wait(60)
        if view._band.isVisible() and view._band.width() > 150:
            break
        QTest.mouseRelease(port, Qt.MouseButton.LeftButton, pos=QPoint(200, 90))
    assert view._band.isVisible() and view._band.width() > 150, (view._band.isVisible(), view._band.geometry())
    spot = port.mapTo(window, QPoint(120, 50))
    assert window.grab().toImage().pixelColor(spot) != before.pixelColor(spot), "the selection is hidden under the map"
    QTest.mouseRelease(port, Qt.MouseButton.LeftButton, pos=QPoint(200, 90))
    assert not view._band.isVisible()
    window.resize(1180, 790)
    compare(window, "resized")

    # A card that stops working leaves the drawing to the processor, and the next start looks at the card again.
    view._surface._fail("a test")
    until(lambda: view._surface is None)
    assert "a test" in window.drawn_by
    assert theme.saved_settings().value("graphics_card") == "on"
    view.viewport().repaint()
    assert view.picture.pixelColor(5, 200) == view.viewport().grab().toImage().pixelColor(5, 200)
    window._use_graphics_card()
    until(lambda: view._surface is not None and view._surface._done)
    compare(window, "again")
    check_starts(window)
    window._theme_chosen("light")
    close_fixture(window)
    print("The graphics card draws the same map as the processor, and the processor takes over when it fails")
    sys.stdout.flush()
    if sys.platform != "win32":
        os._exit(0)  # Mesa can stumble over its own end


if __name__ == "__main__":
    main()
