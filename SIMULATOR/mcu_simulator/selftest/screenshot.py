"""Renders the real window offscreen with a demo scene and saves PNGs."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")  # test_editor.py checks Monaco
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPointF, QSettings
from PySide6.QtWidgets import QApplication

from sim.tools import AvrAssembler


def blink_firmware() -> bytes:
    asm = AvrAssembler()
    return asm.assemble_to_bytes("""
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


def main() -> int:
    from PySide6.QtWidgets import QApplication as QA
    from PySide6.QtWidgets import QMessageBox
    from unittest.mock import patch
    settings = tempfile.TemporaryDirectory()
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, settings.name)  # not the person's theme
    app = QA.instance() or QA(sys.argv)
    from gui import theme
    theme.apply_application_theme(app, "light")

    from gui.main_window import MainWindow
    from gui.projects import new_project

    window = MainWindow()
    window._replace_project(new_project(board_key="uno"))
    window.show()
    app.processEvents()

    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as fh:
        fh.write(blink_firmware())
        tmp = fh.name

    ids = {}
    for kind in ("led", "resistor", "button", "pot", "oled", "servo"):
        ids[kind] = window._add_part(kind)
    app.processEvents()

    window._add_wire("mcu", "13", ids["resistor"], "1")
    window._add_wire(ids["resistor"], "2", ids["led"], "A")
    window._add_wire(ids["led"], "K", "mcu", "GND2")
    window._add_wire(ids["button"], "P", "mcu", "2")
    window._add_wire(ids["button"], "C", "mcu", "GND")
    window._add_wire(ids["pot"], "W", "mcu", "14")
    window._add_wire(ids["oled"], "SDA", "mcu", "SDA")
    window._add_wire(ids["oled"], "SCL", "mcu", "SCL")
    window._add_wire(ids["servo"], "SIG", "mcu", "9")
    for part in ("pot", "oled", "servo"):
        window._add_wire(ids[part], "VCC", "mcu", "5V")
        window._add_wire(ids[part], "GND", "mcu", "GND1")

    layout = {
        ids["led"]: QPointF(640, 40), ids["resistor"]: QPointF(520, 100), ids["button"]: QPointF(540, 220),
        ids["pot"]: QPointF(540, 380), ids["oled"]: QPointF(540, 520),
        ids["servo"]: QPointF(720, 220),
    }
    for pid, pos in layout.items():
        window.scene.part_items[pid].setPos(pos)
    window._load_firmware(tmp)
    app.processEvents()

    import time
    time.sleep(1.2)
    app.processEvents()
    window._refresh_live()
    app.processEvents()
    # Show the Inspector for the screenshot so controls are visible.
    window._open_page(window._inspector_page)
    app.processEvents()
    window.view.frame_board()
    app.processEvents()

    out_dir = Path(__file__).resolve().parent
    for mode, name in (("light", "window_light.png"), ("default", "window_dark.png")):
        if mode != "light":
            for i in range(window._theme_combo.count()):
                if window._theme_combo.itemData(i) == mode:
                    with patch.object(theme, "remember_theme"):
                        window._theme_combo.setCurrentIndex(i)
            for _ in range(4):
                app.processEvents()
        pix = window.grab()
        pix.save(str(out_dir / name))
        print("saved", name, pix.width(), "x", pix.height())

    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
        window.close()
    app.processEvents()
    os.unlink(tmp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
