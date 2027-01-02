"""The lamps on the boards: red power, TX and RX that flicker unevenly while data moves, and the Uno's L.

Run:  python selftest/test_lamps.py
"""

import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from gui import theme
from gui.canvas_items import AMBER, BLUE, BOARD_LAMPS, GREEN, RED, WHITE, BoardItem
from gui.main_window import MainWindow
from gui.projects import new_project
from sim.light import DataLight
from sim.pinhub import MCU
from sim.power import ATTINYS, MICROBITS, BoardPower
from sim.tools import AvrAssembler

ECHO = """
    ldi r24, 0x18
    sts 0xC1, r24      ; receive and send
    ldi r24, 8
    sts 0xC4, r24      ; 115200 baud
loop:
    lds r24, 0xC0
    andi r24, 0x80
    breq loop
    lds r25, 0xC6
    sts 0xC6, r25
    rjmp loop
"""


def check_flicker() -> None:
    lamp, now, spells = DataLight(), 100.0, []
    assert lamp.level_at(now) == 0
    lit, since = 0.0, now
    while now < 110:
        lamp.note(now)  # data keeps coming
        if (level := lamp.level_at(now)) != lit:
            spells.append(round(now - since, 3))
            lit, since = level, now
        now += .005
    assert len(spells) > 80 and len(set(spells)) > 8 and max(spells[1:]) < .13, spells
    assert lamp.level_at(now + .2) == 0, "the lamp stays lit after the data"
    lamp.note(now + 1)
    assert lamp.level_at(now + 1) == 1, "a single byte does not show"
    lamp.note(now + 2)
    assert lamp.level_at(now + 2.6) == 1, "a slow window misses the blink"
    assert lamp.level_at(now + 2.7) == 0
    lamp.note(now + 3, 1.0)
    levels = [lamp.level_at(now + 3 + step / 100) for step in range(120)]
    assert set(levels[:100]) == {0, 1} and not any(levels[101:]), "an upload blinks for as long as it takes"
    print("A data lamp flickers at uneven intervals and goes dark after the data")


def check_drawings() -> None:
    """Every lamp lights in its colour on the drawn lens, and none looks lit without power."""
    assert {key: {name: lamp[-1] for name, lamp in lamps.items()} for key, lamps in BOARD_LAMPS.items()} == {
        "uno": {"on": RED, "l": RED, "tx": RED, "rx": RED},
        "esp32": {"on": RED, "data": BLUE}, "esp32-devkit-v4": {"on": RED, "data": BLUE},
        "esp32s3": {"on": RED, "tx": GREEN, "rx": BLUE, "rgb": None}, "esp32c3": {"on": RED, "rgb": None},
        "esp32-cam": {"on": GREEN, "l": RED, "flash": WHITE}, "esp32s3-xiao-sense": {"on": GREEN, "l": AMBER},
        **{key: {f"led{number}": RED for number in range(25)} for key in MICROBITS},
        **dict.fromkeys(ATTINYS, {})}  # a bare chip has none
    for key, lamps in BOARD_LAMPS.items():
        board = BoardItem(board_key=key)

        def render(level):
            board.set_lamps(**dict.fromkeys(lamps, level) | {"rgb": level * 0x00ff00})
            image = QImage((board.boundingRect().size() * 3).toSize(), QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.white)
            painter = QPainter(image)
            painter.scale(3, 3)
            painter.translate(-board.boundingRect().topLeft())
            board.paint(painter, None)
            painter.end()
            return image

        off, on, inset = render(0), render(1), QPointF(1, 1)
        for name, lens in board._lenses.items():
            unlit = [off.pixelColor(((point - board.boundingRect().topLeft()) * 3).toPoint()) for point in (
                lens.center(), lens.topLeft() + inset, lens.bottomRight() - inset)]
            lit = on.pixelColor(((lens.center() - board.boundingRect().topLeft()) * 3).toPoint())
            assert abs(lit.hsvHue() - QColor(lamps[name][-1] or "#ff0000").hsvHue()) < 12 and lit.value() > 200, (key, name, lit.name())
            if name == "rgb":  # Its round window shows the chips inside.
                continue
            # The drawn lens has one plain colour that the circuit board around it does not have.
            assert all(abs(color.lightness() - unlit[0].lightness()) < 6 for color in unlit), (key, name)
            beside = QPointF(lens.right() + .7 * lens.width(), lens.center().y())
            around = off.pixelColor(((beside - board.boundingRect().topLeft()) * 3).toPoint())
            assert abs(around.value() - unlit[0].value()) + abs(around.hsvHue() - unlit[0].hsvHue()) > 40, (key, name)
    print("Each board's lamps sit on its drawn LEDs, in their colours")


def check_running_board(app) -> None:
    window = MainWindow()
    window._replace_project(new_project(board_key="uno"))
    window.show()
    board, program = window.scene.board, window._programs[MCU]

    def seen(name, seconds=.6):
        levels, end = set(), time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            levels.add(board.lamps[name] > 0)
            time.sleep(.004)
        return levels

    try:
        assert not any(board.lamps.values()), "a lamp is lit before Play"
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "echo.bin"
            image.write_bytes(AvrAssembler().assemble_to_bytes(ECHO, 32768))
            window._load_firmware(str(image))
        assert seen("on", .2) >= {True} and board.lamps["on"] == 1
        assert seen("tx", .2) == seen("rx", .1) == {False}, "TX or RX is lit without data"
        window._send_serial(MCU, b"hello")
        assert True in seen("rx", .1), "RX stays dark while the board receives"
        window._send_serial(MCU, b"hello")
        assert True in seen("tx", .3), "TX stays dark while the board sends"
        assert "hello" in program.serial.view.toPlainText()
        seen("tx", .3)
        assert seen("tx", .2) == seen("rx", .1) == {False}, "TX or RX stays lit after the data"
        window._pause_btn.click()
        seen("on", .2)
        assert board.lamps["on"] == 1, "the power lamp goes out on Pause"
        window._play_btn.click()
        window._set_usb_enabled(MCU, False)
        seen("on", .2)
        assert board.lamps["on"] == 0, "the power lamp stays lit without USB"
        window._set_usb_enabled(MCU, True)
        seen("on", .2)
        assert board.lamps["on"] == 1
        window._stop_btn.click()
        seen("on", .2)
        assert not any(board.lamps.values()), "a lamp stays lit after Stop"
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()
    print("A running Uno lights its power lamp, and TX and RX follow the serial data")


def check_board_links(app) -> None:
    """A link between two boards lights the lamps on every UART, and a board with two lights shares the second."""
    for key, sends, reads in (("esp32s3", {"tx"}, {"rx"}), ("esp32", {"data"}, {"data"}),
                              ("esp32-devkit-v4", {"data"}, {"data"}), ("esp32c3", {"rgb"}, {"rgb"})):
        window = MainWindow()
        window._replace_project(new_project(board_key=key))
        uid, board = next(iter(window.scene.boards.items()))
        program = window._programs[uid]
        window.engine.board_power[uid] = BoardPower("USB", 5.0)

        def lit():
            window._refresh_canvas(0)
            return {name for name, level in board.lamps.items() if level} - {"on"}

        try:
            for uart in (0, 1):
                for expected, move in ((sends, lambda: window._receive_serial(uid, b"hi", uart)),
                                       (reads, lambda: window._send_serial(uid, b"hi", uart))):
                    program.tx_light, program.rx_light = DataLight(), DataLight()
                    assert lit() == set(), (key, uart, "a lamp is lit without data")
                    with patch.object(window.engine, "powered", return_value=True):
                        move()
                    assert lit() == expected, (key, uart, lit())
            program.esp.rgb = {board.esp.rgb_pin: 0}  # the sketch has lit its RGB LED and turned it off
            assert "rgb" not in lit(), "data shows on an RGB LED that the sketch uses"
        finally:
            window._saved_schematic = window._circuit_snapshot()
            window.close()
    print("Serial1 and Serial2 light TX and RX too, or the one data light of a board with two")


def main() -> None:
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as folder:
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, folder)
        theme.apply_application_theme(app, "light")
        check_flicker()
        check_drawings()
        check_running_board(app)
        check_board_links(app)


if __name__ == "__main__":
    main()
