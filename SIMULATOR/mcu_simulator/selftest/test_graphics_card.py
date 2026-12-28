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
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from PySide6.QtCore import QByteArray, QEventLoop, QPoint, QPointF, QSettings, Qt, QTimer
from PySide6.QtGui import QImage, QRhiDriverInfo
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from gui import map_surface, theme
from gui.main_window import MainWindow
from gui.map_surface import SHADERS, MapSurface
from gui.projects import new_project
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
    """Both ways to draw the same moment. A charge between two pixels is smoothed in a slightly different way."""
    view = window.view
    wait(60)
    card = view._surface.grabFramebuffer().convertToFormat(QImage.Format.Format_RGB888)
    surface, view._surface = view._surface, None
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
    """"I can't check the GPU on windows": a virtual screen in front of the real card does not hide it."""
    kinds = QRhiDriverInfo.DeviceType

    def chosen(*cards):
        with patch.dict(os.environ):
            os.environ.pop("QT_D3D_ADAPTER_INDEX", None)
            map_surface._choose_card([SimpleNamespace(info=lambda name=name, kind=kind: SimpleNamespace(deviceName=QByteArray(name), deviceType=kind))
                                      for name, kind in cards])
            return os.environ.get("QT_D3D_ADAPTER_INDEX")

    basic, inner = (b"Microsoft Basic Render Driver", kinds.CpuDevice), (b"Intel(R) UHD Graphics", kinds.IntegratedDevice)
    real, unknown = (b"NVIDIA GeForce RTX 2060 SUPER", kinds.DiscreteDevice), (b"NVIDIA GeForce RTX 2060 SUPER", kinds.UnknownDevice)
    assert chosen(real) is chosen(inner, real) is chosen(basic) is chosen() is None, "Windows' own choice stays when it is a real card"
    assert chosen(basic, real) == chosen(basic, unknown) == "1" and chosen(basic, inner, real) == "2"
    print("The real graphics card is chosen behind one that only pretends")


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
    assert isinstance(view._surface, MapSurface), window._card_check.toolTip()
    print("drawn by", view._surface.name)
    assert theme.saved_settings().value("graphics_card") == "on" and "drawn by" in window._card_check.toolTip()
    led, resistor = window._add_part("led", QPointF(420, -80)), window._add_part("resistor", QPointF(520, 40))
    assert all(scene.wire(*ends) for ends in (((MCU, 9), (led, "A")), ((led, "K"), (resistor, "1")), ((resistor, "2"), (MCU, "GND1"))))
    view.frame_board()
    window._ui_timer.stop()
    window._frame_timer.stop()
    compare(window, "circuit")
    scene.part_items[led].moveBy(30, 15)
    compare(window, "moved")
    engine.set_live(True)
    engine.hub.mcu_update(9, mode="out", level=1)
    for item in scene.part_items.values():
        item.refresh()
    scene.refresh_wires(engine.hub, .5)
    scene.refresh_wires(engine.hub, .8)
    assert any(wire._flow for wire in scene.wire_items.values())
    compare(window, "charges")
    assert len(view._surface._quads) > 3 * 8  # the picture, the corners and charges
    scene.refresh_stress({led: ("Burning · Overcurrent", "detail", False)}, {led: .7})
    compare(window, "warning")
    scene.refresh_stress({}, {})
    view.zoom(2)
    view._pan_by(QPoint(31, -17))
    compare(window, "closer")
    window._theme_chosen("default")
    compare(window, "dark")

    # A dragged selection shows over the map, and so does everything else that lies there.
    port, before = view.viewport(), window.grab().toImage()
    QTest.mousePress(port, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
    QTest.mouseMove(port, QPoint(120, 60))
    QTest.mouseMove(port, QPoint(200, 90))
    wait(60)
    assert view._band.isVisible() and view._band.width() > 150
    spot = port.mapTo(window, QPoint(120, 50))
    assert window.grab().toImage().pixelColor(spot) != before.pixelColor(spot), "the selection is hidden under the map"
    QTest.mouseRelease(port, Qt.MouseButton.LeftButton, pos=QPoint(200, 90))
    assert not view._band.isVisible()
    window.resize(1180, 790)
    compare(window, "resized")

    # A card that stops working leaves the drawing to the processor, and the next start looks at the card again.
    view._surface._fail("a test")
    until(lambda: view._surface is None)
    assert not window._card_check.isChecked() and "a test" in window._card_check.toolTip()
    assert theme.saved_settings().value("graphics_card") == "on"
    view.viewport().repaint()
    assert view.picture.pixelColor(5, 200) == view.viewport().grab().toImage().pixelColor(5, 200)
    window._card_check.setChecked(True)
    until(lambda: view._surface is not None and view._surface._done)
    compare(window, "again")
    window._card_check.setChecked(False)
    assert view._surface is None and theme.saved_settings().value("graphics_card") == "off"
    window._theme_chosen("light")
    close_fixture(window)
    print("The graphics card draws the same map as the processor, and the processor takes over when it fails")
    sys.stdout.flush()
    os._exit(0)  # Mesa can stumble over its own end


if __name__ == "__main__":
    main()
