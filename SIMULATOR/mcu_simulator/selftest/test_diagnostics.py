"""Diagnostics: what will not run and what would burn, found before Play, with buttons that fix it."""

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sim.diagnostics import ERROR, WARNING, Plan, diagnose
from sim.pinhub import MCU


def pin(name):
    return MCU, name


def found(parts, wires, *, board="uno", usb=True):
    """{code: the first finding with it} of a circuit with one board."""
    parts = [(kind, uid, props[0] if props else {}) for kind, uid, *props in parts]
    findings = diagnose(Plan({MCU: board}, frozenset({MCU} if usb else ()), {}, parts, wires, {MCU: "U1", **{uid: uid.upper() for _, uid, _ in parts}}))
    assert [finding.severity for finding in findings] == sorted(finding.severity for finding in findings), "errors come first"
    assert all(finding.severity == (ERROR if finding.code.startswith("E_") else WARNING) and finding.text and finding.fix for finding in findings)
    result = {}
    for finding in findings:
        result.setdefault(finding.code, finding)
    return result


LED = [("led", "d1"), ("resistor", "r1")]


def check_good_circuits() -> None:
    """A circuit that works has no findings, also one that needs its sketch, a supply or some time first."""
    assert not found([], []) and not found(LED, [(pin(13), ("r1", "1")), (("r1", "2"), ("d1", "A")), (("d1", "K"), pin("GND"))])
    # Lit by a LOW pin, between two pins, and through a button that is open now
    assert not found(LED, [(pin("5V"), ("r1", "1")), (("r1", "2"), ("d1", "A")), (("d1", "K"), pin(9))])
    assert not found(LED, [(pin(8), ("r1", "1")), (("r1", "2"), ("d1", "A")), (("d1", "K"), pin(9))])
    assert not found([*LED, ("button", "b1")], [(pin("5V"), ("b1", "P")), (("b1", "C"), ("r1", "1")), (("r1", "2"), ("d1", "A")),
                                               (("d1", "K"), pin("GND"))])
    # No notice for loose inputs or a button without a resistor: the owner does not want one.
    assert not found([("button", "b1")], [(pin(2), ("b1", "P")), (("b1", "C"), pin("GND"))])
    # Every key of a keypad joins two pins of the board, and a sketch may use a part of them.
    lines = {name: number for number, name in enumerate(("R1", "R2", "R3", "R4", "C1", "C2", "C3", "C4"), 2)}
    assert not found([("keypad-4x4", "k1")], [(pin(number), ("k1", name)) for name, number in lines.items()])
    assert not found([("button-matrix", "k1")], [(pin(2), ("k1", "R2")), (pin(3), ("k1", "C1"))])
    # A servo on a supply of its own, with one ground
    assert not found([("servo", "s1"), ("dc-supply", "ps", {"voltage": 5.0})],
                     [(pin(9), ("s1", "SIG")), (("ps", "V+"), ("s1", "VCC")), (("ps", "GND"), ("s1", "GND")), (("ps", "GND"), pin("GND"))])
    # A motor behind a transistor, which only a HIGH switches on
    assert not found([("nmos", "q1"), ("dc-motor", "m1"), ("dc-supply", "ps", {"voltage": 6.0}), ("diode", "d1")],
                     [(pin(9), ("q1", "G")), (("q1", "S"), pin("GND")), (("ps", "GND"), pin("GND")), (("ps", "V+"), ("m1", "M+")),
                      (("m1", "M-"), ("q1", "D")), (("q1", "D"), ("d1", "A")), (("d1", "K"), ("ps", "V+"))])
    # A board behind a rectifier, whose capacitor has to charge first
    bridge = [("diode-schottky", f"d{number}") for number in range(4)]
    assert not found([("ac-supply", "v1", {"voltage": 9.0}), *bridge, ("capacitor-electrolytic", "c1", {"microfarads": 1000.0, "rating": 25.0})],
                     [(("v1", "V~"), ("d0", "A")), (("v1", "V~"), ("d1", "K")), (("v1", "GND"), ("d2", "A")), (("v1", "GND"), ("d3", "K")),
                      (("d0", "K"), pin("VIN")), (("d2", "K"), pin("VIN")), (("d1", "A"), pin("GND")), (("d3", "A"), pin("GND")),
                      (("c1", "+"), pin("VIN")), (("c1", "-"), pin("GND"))], usb=False)
    print("Working circuits have no findings")


def check_shorts() -> None:
    """"error if the line for component will cause short circuit": the wire is named, also when only a contact closes it."""
    short = found([], [(pin("5V"), pin("GND"))])["E_SHORT_CIRCUIT"]
    assert set(short.remove) == {pin("5V"), pin("GND")} and "5V of U1" in short.text
    short = found([("breadboard-small", "b")], [(pin("5V"), ("b", "A1")), (("b", "B1"), pin("GND"))])
    assert "2 wires" in short["E_SHORT_CIRCUIT"].fix, short
    supply = found([("dc-supply", "ps")], [(("ps", "V+"), ("ps", "GND"))])["E_SHORT_CIRCUIT"]
    assert supply.owner == "ps" and supply.remove
    pressed = found([("button", "b1")], [(pin("5V"), ("b1", "P")), (("b1", "C"), pin("GND"))])
    assert pressed.keys() == {"E_SHORT_WHEN_CLOSED"} and pressed["E_SHORT_WHEN_CLOSED"].text.startswith("Pressing B1")
    pressed = found([("keypad-4x3", "k1")], [(pin("5V"), ("k1", "R2")), (("k1", "C3"), pin("GND"))])
    assert pressed.keys() == {"E_SHORT_WHEN_CLOSED"} and pressed["E_SHORT_WHEN_CLOSED"].text.startswith("Pressing 6 on K1")
    assert "E_SUPPLIES_JOINED" in found([], [(pin("5V"), pin("3V3"))])
    assert "E_SUPPLIES_JOINED" in found([("battery-9v", "bt")], [(("bt", "V+"), pin("5V")), (("bt", "GND"), pin("GND"))])
    assert "W_PIN_ON_RAIL" in found([], [(pin(7), pin("GND"))])
    print("Shorts are errors, and name the wire that has to go")


def check_burning() -> None:
    bare = found([("led", "d1")], [(pin(13), ("d1", "A")), (("d1", "K"), pin("GND"))])["E_OVERCURRENT"]
    assert bare.owner == "d1" and "when D13 is HIGH" in bare.text and "220 Ω" in bare.fix
    motor = found([("dc-motor", "m1")], [(pin(9), ("m1", "M+")), (("m1", "M-"), pin("GND"))])["E_OVERCURRENT"]
    assert motor.owner == MCU and "transistor" in motor.fix
    much = found([("servo", "s1"), ("battery-9v", "bt")], [(pin(9), ("s1", "SIG")), (("bt", "V+"), ("s1", "VCC")), (("bt", "GND"), ("s1", "GND")),
                                                          (("bt", "GND"), pin("GND"))])
    assert "E_OVERVOLTAGE" in much
    # A changeover contact leaves one side before it comes to the other, so it may choose between plus and minus.
    for kind, pins in (("slide-switch", ("1", "C", "2")), ("relay-spdt", ("NC", "COM", "NO"))):
        chooses = [(pin("GND"), ("k1", pins[0])), (("k1", pins[1]), ("r1", "1")), (("r1", "2"), pin("GND")), (pin("5V"), ("k1", pins[2]))]
        assert "E_SHORT_WHEN_CLOSED" not in found([(kind, "k1"), ("resistor", "r1")], chooses), kind
        bare = chooses[1:2] + [(("k1", pins[1]), pin("GND")), chooses[3]]
        assert found([(kind, "k1"), ("resistor", "r1")], bare)["E_SHORT_WHEN_CLOSED"].owner == "k1", kind
    print("What would burn is an error, also when only the sketch switches it on")


def check_idle() -> None:
    """"it shows warning if the component will not run"."""
    no_ground = found([("servo", "s1")], [(pin(9), ("s1", "SIG")), (pin("5V"), ("s1", "VCC"))])["W_NO_POWER"]
    assert no_ground.wires == ((("s1", "GND"), pin("GND")),) and "GND" in no_ground.text
    alone = found([("servo", "s1")], [])["W_UNCONNECTED"]
    assert alone.drop and alone.owner == "s1"
    rows = found([("keypad-4x4", "k1")], [(pin(2), ("k1", "R1")), (pin(3), ("k1", "R2"))])["W_UNCONNECTED_PIN"]
    assert "C1" in rows.text and rows.owner == "k1", "A key needs a column too"
    half = found(LED, [(pin(13), ("r1", "1")), (("r1", "2"), ("d1", "A"))])["W_UNCONNECTED_PIN"]
    assert half.owner == "d1" and half.wires == ((("d1", "K"), pin("GND")),)
    backward = found(LED, [(pin("5V"), ("r1", "1")), (("r1", "2"), ("d1", "K")), (("d1", "A"), pin("GND"))])
    assert backward.keys() == {"W_REVERSED"}, backward
    assert found(LED, [(pin(13), ("r1", "1")), (("r1", "2"), ("d1", "A")), (("r1", "2"), ("d1", "K"))]).keys() == {"W_SAME_NET"}
    low = found([("relay", "k1")], [(pin(23), ("k1", "IN")), (pin("3V3"), ("k1", "VCC")), (pin("GND"), ("k1", "GND"))], board="esp32")["W_LOW_VOLTAGE"]
    assert "3.3 V" in low.text and "VIN" in low.fix
    apart = found([("servo", "s1"), ("dc-supply", "ps", {"voltage": 5.0})],
                  [(pin(9), ("s1", "SIG")), (("ps", "V+"), ("s1", "VCC")), (("ps", "GND"), ("s1", "GND"))])["W_NO_COMMON_GROUND"]
    assert apart.wires == ((("s1", "GND"), pin("GND")),)
    assert found([], [], board="attiny85", usb=False).keys() == found([], [], usb=False).keys() == {"W_NO_POWER"}
    print("A part that will not run is a warning with the reason, and the wire that it lacks")


def check_window() -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from gui import theme
    from gui.assistant_commands import Commands
    from gui.main_window import MainWindow
    from gui.projects import new_project

    settings = tempfile.TemporaryDirectory()
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, settings.name)
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    theme.apply_application_theme(app)
    window = MainWindow()
    window.resize(1366, 768)
    window._replace_project(new_project(board_key="uno"))
    window.show()
    page, scene = window.diagnostics, window.scene

    def codes():
        """The findings after the page has followed the last change by itself."""
        QTest.qWait(30)
        deadline = time.monotonic() + 60  # on Windows qWait hardly lets the check's thread in while the computer is busy
        while page.checker.waiting:
            assert time.monotonic() < deadline, "the check does not end"
            QTest.qWait(10)
        QTest.qWait(20)
        return [finding.code for finding in page.findings]

    def click(label):
        next(row.buttons[label] for row in page.rows if label in row.buttons).click()

    commands = Commands(window, Path(settings.name))
    run = lambda *words: commands.run(list(words))
    try:
        uno = next(iter(scene.boards))
        assert codes() == [] and window._problems.isHidden()
        window._canvas_tabs.setCurrentWidget(page)
        servo, spare = (run("add", kind, x, "300").split()[0] for kind, x in (("servo", "900"), ("resistor", "1300")))
        run("wire", f"{uno}.9", f"{servo}.SIG")
        run("wire", f"{uno}.5V", f"{servo}.VCC")
        run("wire", f"{uno}.3V3", f"{uno}.GND1")
        assert codes() == ["E_SHORT_CIRCUIT", "W_NO_POWER", "W_UNCONNECTED"], codes()
        assert window._problems.text() == "3" and page.chips[ERROR].text() == "Errors 1" and page.chips[WARNING].text() == "Warnings 2"
        text = run("diagnostics")
        assert "sim delete" in text and f"sim wire {servo}.GND {uno}.GND" in text, text

        # On a small screen with large letters every view stays in reach, with its whole name.
        size, bar = window.size(), window._canvas_tabs.tabBar()
        wide = window._print_btn.text(), bar.tabRect(0).width()
        window.setMinimumSize(1, 1)
        window.resize(1000, 480)
        QTest.qWait(50)
        assert sum(bar.tabSizeHint(index).width() for index in range(4)) <= bar.width() and window._print_btn.text() == ""
        window.resize(size)
        QTest.qWait(50)
        assert (window._print_btn.text(), bar.tabRect(0).width()) == wide

        # The filter, the chips and the headings
        page.search.setText("short")
        assert len(page.rows) == 1 and page.total.text() == "1 shown"
        page.search.setText("")
        page.chips[WARNING].setChecked(False)
        assert len(page.rows) == 1
        page.chips[WARNING].setChecked(True)
        page.group.setChecked(False)
        assert len(page.rows) == 3
        page.group.setChecked(True)

        click("Delete the wire")
        assert codes() == ["W_NO_POWER", "W_UNCONNECTED"]
        wires = len(scene.wire_items)
        click("Wire it")
        assert codes() == ["W_UNCONNECTED"] and len(scene.wire_items) == wires + 1
        page.show_owner(page.findings[0])
        assert window._canvas_tabs.currentWidget() is window.view and scene.part_items[spare].isSelected()
        window._canvas_tabs.setCurrentWidget(page)
        QTest.qWait(20)
        next(button for label, button in page.rows[0].buttons.items() if label.startswith("Delete")).click()
        assert codes() == [] and spare not in scene.part_items and window._problems.isHidden()
        window._undo_edit()
        assert codes() == ["W_UNCONNECTED"], "Undo brings the part and its warning back"

        # The window keeps answering while a large check runs, and a newer circuit ends it.
        for _ in range(5):
            page.checker.changed()
            page.checker._timer.setInterval(0)
            QTest.qWait(5)
        assert codes() == ["W_UNCONNECTED"]
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()
        window.deleteLater()
        app.processEvents()
        settings.cleanup()
    print("The tab counts, filters and fixes what is wrong, and the assistant reads the same list")


if __name__ == "__main__":
    check_good_circuits()
    check_shorts()
    check_burning()
    check_idle()
    check_window()
