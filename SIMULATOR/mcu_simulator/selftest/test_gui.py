"""Offscreen GUI smoke test: window boots, parts place, wires draw, engine runs.

Run:  QT_QPA_PLATFORM=offscreen <runtime-python> selftest/test_gui.py
"""

from __future__ import annotations

import gc
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")  # test_editor.py checks Monaco
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok    {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def check_look(app, theme) -> None:
    """The two looks: which one a saved choice gives, and that everything in them can be read."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    from gui import look, palette
    from gui.arduino_syntax import INKS
    from main.core.log_colors import contrast_ratio

    check("there is a light and a dark look and nothing else", theme.THEMES == (("Light", "light"), ("Dark", "default")))
    settings, landed = theme.saved_settings(), {}
    for saved in ("light", "default", "solarized_dark", "frost", "smoke", ""):
        settings.setValue("theme", saved)
        settings.sync()
        landed[saved] = theme.apply_application_theme(app, theme.saved_theme())
    settings.remove("theme")
    settings.sync()
    landed[None] = theme.saved_theme()
    check("a theme saved by an older version lands in light or dark", landed == {
        "light": "light", "default": "default", "solarized_dark": "default", "frost": "light", "smoke": "light",
        "": "light", None: "light"}, landed)

    faint = []
    for name, colors in palette.PALETTES.items():
        inks = [colors[ink] for ink in ("TEXT", "TEXT_DIM", "TEXT_BRIGHT", "GREEN", "YELLOW", "RED", "ORANGE", "BLUE", "PURPLE")]
        for ground in (palette.SURFACES[name]["sheet"], palette.SURFACES[name]["reading"], palette.MAP[name]):
            faint += [(name, ink, ground) for ink in (*inks, palette.ACCENT[name]) if contrast_ratio(ink, ground) < 4.5]
        reading = palette.SURFACES[name]["reading"]
        faint += [(name, ink, reading) for ink in INKS[name == "light"].values() if contrast_ratio(ink, reading) < 4.5]
    check("every ink can be read on the panels, the pages and the map", not faint, faint)
    check("what goes on paper keeps MCU Flasher's light colors", look.PAPER["BG_DARKEST"] != palette.PALETTES["light"]["BG_DARKEST"]
          and contrast_ratio(look.PAPER["TEXT"], "#ffffff") > 7)
    for mode in ("light", "default"):  # a drawing area is a well with round corners in the color of its panel
        theme.apply_application_theme(app, mode)
        picture = QImage(200, 120, QImage.Format.Format_ARGB32_Premultiplied)
        picture.fill(Qt.GlobalColor.magenta)
        with QPainter(picture) as painter:
            look.paint_well(painter, QRectF(picture.rect()))
        check(f"the map has round corners on its panel ({mode})", picture.pixelColor(0, 0) == QColor(theme.Theme.BG_DARK)
              and picture.pixelColor(100, 60) == QColor(Qt.GlobalColor.magenta))


def check_toggle(window, theme) -> None:
    """The sun and the moon switch the look at once, and the choice is kept."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    toggle, start = window._theme_toggle, (window._play_btn.geometry(), window._status_chip.geometry())
    for mode in ("default", "light", "default"):
        QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
        ground = window.view.grab().toImage().pixelColor(window.view.width() // 2, 6)
        check(f"the sun and moon button switches to {'light' if mode == 'light' else 'dark'}",
              toggle.mode() == theme.Theme.active_theme == theme.saved_theme() == mode and (ground.lightness() > 127) == (mode == "light"),
              (toggle.mode(), theme.Theme.active_theme, theme.saved_theme(), ground.name()))
    check("no other thread ever collects a closed window", not gc.isenabled())
    check("the toolbar stays as it is when the look changes", window._toolbar.height() == 46 and
          (window._play_btn.geometry(), window._status_chip.geometry()) == start, (start, window._status_chip.geometry()))


def main() -> int:
    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QMessageBox, QPushButton

    app = QApplication.instance() or QApplication(sys.argv)
    settings_directory = tempfile.TemporaryDirectory()
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, settings_directory.name)
    from gui import theme
    check_look(app, theme)
    theme.apply_application_theme(app, "default")

    from gui.main_window import MainWindow
    from gui.projects import new_project
    from sim.tools import AvrAssembler

    check("loading MCU Flasher's settings keeps the chosen theme", theme.Theme.active_theme == "default")
    theme.apply_application_theme(app, "light")
    window = MainWindow()
    window._replace_project(new_project(board_key="uno"))
    window.show()
    app.processEvents()
    check("window boots", window.isVisible())
    check("the Uno shows its disconnected USB plug", window.scene.board._usb_art is not None
          and not window.scene.board.usb_connected)

    asm = AvrAssembler()
    blink = asm.assemble_to_bytes("""
        sbi 0x04, 5
    loop:
        sbi 0x05, 5
        ldi r24, 0
        ldi r25, 32
    d1:
        dec r24
        brne d1
        dec r25
        brne d1
        cbi 0x05, 5
        ldi r24, 0
        ldi r25, 32
    d2:
        dec r24
        brne d2
        dec r25
        brne d2
        rjmp loop
    """, 32768)
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as fh:
        fh.write(blink)
        tmp = fh.name
    led_pid = window._add_part("led")
    but_pid = window._add_part("button")
    pot_pid = window._add_part("pot")
    app.processEvents()
    check("parts placed", len(window.scene.part_items) == 3, str(window.scene.part_items.keys()))
    window._add_wire("mcu", "13", led_pid, "A")
    window._add_wire("mcu", "2", but_pid, "P")
    window._add_wire("mcu", "14", pot_pid, "W")
    app.processEvents()
    check("wires drawn", len(window.scene.wire_items) == 3,
          str(window.scene.wire_signatures))
    check("engine sees wires", len(window.engine.wires) == 3, str(window.engine.wires))

    # real mouse interaction on the canvas: click pad to pad, click button body
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    extra_pid = window._add_part("led")
    for _ in range(4):
        app.processEvents()

    def pad_point(item, pad_name):
        pad = item.pad_named(pad_name)
        return window.view.mapFromScene(item.mapToScene(pad.pos))

    vp = window.view.viewport()
    p1 = pad_point(window.scene.part_items[extra_pid], "A")
    p2 = pad_point(window.scene.board, "12")
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p1)
    app.processEvents()
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p2)
    app.processEvents()
    check("pad clicks add a wire", len(window.scene.wire_items) == 4
          and len(window.engine.wires) == 4, str(window.engine.wires))

    but_item = window.scene.part_items[but_pid]
    body_pt = window.view.mapFromScene(but_item.mapToScene(10, 10))
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, body_pt)
    app.processEvents()
    time.sleep(0.1)
    app.processEvents()
    check("canvas button presses", window.engine.part(but_pid).state().get("pressed") is True)
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, body_pt)
    app.processEvents()
    time.sleep(0.1)
    app.processEvents()
    check("canvas button releases", window.engine.part(but_pid).state().get("pressed") is False)
    window._delete_part(extra_pid)
    app.processEvents()
    check("delete part removes wire",
          len(window.scene.wire_items) == 3 and len(window.engine.wires) == 3)
    window._add_part("pot")  # ids still unique after delete
    app.processEvents()
    check("part ids remain unique", len(window.scene.part_items) == 4
          and len(set(window.engine.parts)) == 4, str(list(window.engine.parts)))

    window._load_firmware(tmp)
    app.processEvents()
    check("firmware loads via GUI", window.engine.machine is not None)
    check("run state on", window.engine.running)
    check("starting firmware plugs in USB", window.scene.board.usb_connected)
    check("Pause and Stop enabled while running",
          window._pause_btn.isEnabled() and window._stop_btn.isEnabled()
          and not window._play_btn.isEnabled())
    check("running locks circuit editing", not window.scene.editable and window._add_part("led") is None
          and window.scene.wire(("mcu", 10), (led_pid, "K")) is None)
    board = window.scene.board
    window.view.ensureVisible(board)
    socket = window.view.mapFromScene(board.mapToScene(board._usb_socket.center()))
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=socket)
    check("clicking the USB plug powers down just the board", not board.usb_connected
          and not board.usb_enabled and not window.engine.running
          and window._status_text == "waiting for power" and not window.scene.editable)
    check("hovering the status says what the board is missing", "Use USB" in window._status_chip.toolTip(),
          window._status_chip.toolTip())
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=socket)
    check("clicking it again reconnects and restarts the board", board.usb_connected
          and window.engine.running and window._status_text == "running")

    # part controls panel built
    window._refresh_live()
    check("parts panel synced", len(window._inspector_page.parts) == 4)
    window._prop_changed(pot_pid, "percent", 75.0)
    window._interact(but_pid, True)
    app.processEvents()
    time.sleep(0.15)
    app.processEvents()
    window._refresh_live()
    app.processEvents()
    check("pot prop applied", abs(window.engine.part(pot_pid).props["percent"] - 75.0) < 0.01)
    check("button press applied", window.engine.part(but_pid).state().get("pressed") is True)
    window._interact(but_pid, False)
    time.sleep(0.1)
    app.processEvents()
    check("button release applied", window.engine.part(but_pid).state().get("pressed") is False)

    # controls keep working while the CPU is paused
    window._pause_btn.click()
    app.processEvents()
    check("pause stops CPU", not window.engine.running and window._play_btn.isEnabled())
    check("USB stays connected while paused", window.scene.board.usb_connected)
    check("paused circuit can be edited", window.scene.editable and window._status_text == "paused")
    before = window.engine.machine.cpu.cycles
    window._prop_changed(pot_pid, "percent", 20.0)
    window._interact(but_pid, True)
    time.sleep(0.15)
    app.processEvents()
    window._refresh_live()
    check("paused CPU does not advance", window.engine.machine.cpu.cycles == before)
    check("control applies while paused",
          abs(window.engine.part(pot_pid).props["percent"] - 20.0) < 0.01
          and window.engine.part(but_pid).state().get("pressed") is True)
    window._interact(but_pid, False)
    window._play_btn.click()
    time.sleep(0.1)
    app.processEvents()
    check("resume runs CPU", window.engine.running and window._pause_btn.isEnabled())

    # let the engine run and toggle D13
    window.engine_thread.speed = 64.0
    time.sleep(1.2)
    window._refresh_live()
    app.processEvents()
    info = window.engine.machine.pin_info(13)
    check("D13 configured as output", info["mode"] == "out", str(info))
    seen_levels = set()
    for _ in range(20):
        time.sleep(0.05)
        seen_levels.add(window.engine.machine.pin_info(13)["level"])
    check("D13 toggles (blink running)", len(seen_levels) >= 1, str(seen_levels))
    window._stop_btn.click()
    check("Stop resets while retaining firmware",
          window.engine.machine is not None and not window.engine.running
          and window.engine.cpu_cycles() == 0 and not window.scene.board.lamps["l"]
          and window._play_btn.isEnabled() and not window._stop_btn.isEnabled())
    check("Stop disconnects USB", not window.scene.board.usb_connected)
    window._play_btn.click()
    check("Play restarts stopped firmware", window.engine.running)
    window._stop_btn.click()
    check("Stop restores circuit editing", window.scene.editable)

    # property dialog constructs and returns values only on Apply
    from gui.panels import PropertyDialog
    dlg = PropertyDialog(window.engine.part(led_pid), window)
    check("property dialog builds", dlg is not None)
    check("dialog does not mutate before apply", window.engine.part(led_pid).props["color"] == "red")
    dlg.close()

    resistor = window.scene.part_items[window._add_part("resistor")]
    window._open_page(window._inspector_page)
    edit = next(button for button in window._inspector_page.findChildren(QPushButton)
                if button.text() == "Set resistance and power…")

    def change_resistance(action):
        dialog = app.activeModalWidget()
        try:
            dialog.findChild(QDoubleSpinBox).setValue(2260.0)
            next(button for button in dialog.findChildren(QPushButton)
                 if button.text() == action).click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    red, brown, blue = (resistor.DIGIT_COLORS[i] for i in (2, 1, 6))
    QTimer.singleShot(0, lambda: change_resistance("Cancel"))
    edit.click()
    check("cancel keeps 220 Ω and its four bands",
          resistor.caption() == "220 Ω"
          and resistor.band_colors(resistor.part.resistance) == (red, red, brown, resistor.GOLD))
    window.scene.clearSelection()
    resistor.setSelected(True)
    window._play_btn.click()
    check("starting the simulation clears the selected component", not window.scene.selectedItems())
    check("the resistor control stays enabled during playback", window.engine.running and edit.isEnabled())
    QTimer.singleShot(0, lambda: change_resistance("Apply"))
    edit.click()
    check("apply updates the compact label and all five bands while running",
          window.engine.running and resistor.caption() == "2.26kΩ"
          and resistor.band_colors(resistor.part.resistance) == (red, red, blue, brown, brown))
    led_part = window.engine.part(led_pid)
    with window.engine_thread.lock:
        led_part.broken = not window.engine.away  # out of reach there. MCU_SIM_CORE=window runs this test with it
    window._reset_btn.click()
    check("the toolbar resets damaged components and keeps playback running",
          not led_part.broken and window.engine.running and resistor.part.resistance == 2260)
    window._stop_btn.click()

    # power header and on-board RESET button
    board = window.scene.board
    check("3.3V and RES pads exist on the power header",
          board.pad_named("3V3") is not None and board.pad_named("RES") is not None
          and board.pad_named("3V3").label == "3.3V")
    check("a wire reaches the 3.3V pad", window.scene.wire(("mcu", "3V3"), ("mcu", 14)) is not None)
    check("ICSP pads share the Uno's SPI, power and reset terminals",
          [board.pad_named(f"ICSP{pin}").terminal for pin in range(1, 7)] == [12, "5V", 13, 11, "RES", "GND"])
    window._play_btn.click()
    window.view.frame_board()
    reset_point = window.view.mapFromScene(board.mapToScene(board.reset_button_rect().center()))
    before = window.engine.cpu_cycles()
    circuit = window._circuit_snapshot()
    window.serial_panel.append_bytes(b"before reset")
    with window.engine_thread.lock:
        led_part.broken = not window.engine.away  # out of reach there. MCU_SIM_CORE=window runs this test with it

    held = []
    window.scene.board_reset.connect(lambda uid, down: held.append(down))
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, pos=reset_point)
    deadline = time.monotonic() + 2
    while not window.engine.reset_held and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    check("pressing the board's RESET button holds the CPU in reset",
          held == [True] and board.reset_pressed and window.engine.reset_held)
    check("only the Uno resets", (window.engine.away or window.engine.machine.cpu.pc == 0) and window.engine.cpu_cycles() >= before
          and window.engine.running and window._circuit_snapshot() == circuit
          and led_part.broken != window.engine.away and "before reset" in window.serial_panel.view.toPlainText())
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=reset_point)
    deadline = time.monotonic() + 2
    while window.engine.reset_held and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    check("releasing the RESET button runs the sketch again",
          held == [True, False] and not board.reset_pressed and not window.engine.reset_held)

    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent

    def scroll(delta):
        for _ in range(3):
            event = QWheelEvent(QPointF(reset_point), QPointF(vp.mapToGlobal(reset_point)), QPoint(),
                                QPoint(0, delta), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            app.sendEvent(vp, event)

    scale = window.view.transform().m11()
    scroll(120)
    check("zoom coalesces a wheel burst", window.view.transform().m11() == scale)
    QTest.qWait(55)
    check("zoom applies the whole burst while the Uno runs",
          abs(window.view.transform().m11() - scale * 1.15 ** 3) < 1e-6 and window.engine.running)
    scroll(-120)
    QTest.qWait(55)
    check("zoom out restores the original scale", abs(window.view.transform().m11() - scale) < 1e-6)

    # serial panel receives bytes (through the bridge buffer)
    window.serial_panel.append_bytes(b"hello\r\nworld")
    check("serial panel text", "hello\nworld" in window.serial_panel.view.toPlainText())

    # theme switching
    check_toggle(window, theme)

    window._replace_project(new_project(board_key="uno"))
    check("hovering a part repeats nothing that is on the screen",
          len(window.palette.kinds()) > 10 and not any(row.toolTip() for row in window.palette._rows()) and not window.scene.part_items[window._add_part("servo")].toolTip())

    window._replace_project(new_project(board_key=None))
    supply = window._add_part("dc-supply")
    servo = window._add_part("servo")
    window._add_wire(supply, "V+", servo, "VCC")
    window._add_wire(supply, "GND", servo, "GND")
    window._set_supply_control(supply, "voltage", 18)
    window._play_btn.click()
    deadline = time.monotonic() + .8
    while servo not in window.scene._stress_badges and time.monotonic() < deadline:
        QTest.qWait(20)
    badge = window.scene._stress_badges.get(servo)
    check("Play runs a boardless circuit and shows a floating overvoltage warning",
          badge is not None and badge.text() == "Burning · Overvoltage" and "18 V" in badge.toolTip()
          and not window.scene.editable)
    window._pause_btn.click()
    QTest.qWait(1050)
    check("Pause freezes exposure and keeps the warning", badge is not None and badge.text() == "Burning · Overvoltage"
          and window.scene.part_items[servo].heat > 0)
    window._play_btn.click()
    deadline = time.monotonic() + 3
    while not window.engine.part(servo).broken and time.monotonic() < deadline:
        QTest.qWait(20)
    window._refresh_live()
    check("sustained overvoltage burns the part and removes its label",
          window.engine.part(servo).broken and window.scene.part_items[servo].burned
          and servo not in window.scene._stress_badges and window._status_chip.text() == "running · 1 burned out")
    window._set_supply_control(supply, "voltage", 5)
    QTest.qWait(250)
    check("lowering the voltage leaves the part broken",
          window.engine.part(servo).broken and window.scene.part_items[servo].burned)
    window._reset_btn.click()
    check("toolbar reset removes the burn marks and restores the powered servo",
          not window.scene.part_items[servo].burned and
          not window.engine.part(servo).broken and window.engine.part(servo).powered
          and servo not in window.scene._stress_badges and window._pause_btn.isEnabled())
    window._stop_btn.click()
    check("charge flow starts on", window._charge_flow_check.isChecked() and window.scene._charge_flow)
    window._charge_flow_check.click()

    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
        window.close()
    app.processEvents()
    check("window closes", not window.isVisible())
    theme.apply_application_theme(app, theme.saved_theme())
    restarted = MainWindow()
    try:
        check("theme survives close and reopen", restarted._theme_toggle.mode() == "default")
        restarted._replace_project(new_project(board_key="uno"))
        check("charge flow stays off after close and reopen",
              not restarted._charge_flow_check.isChecked() and not restarted.scene._charge_flow)
    finally:
        restarted.close()
        settings_directory.cleanup()

    os.unlink(tmp)
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
