"""Every language of every board: how a sketch tells its own, how a new board asks for it, and with --compile BOARD...
(or all of them) that a sketch in each one is written, built and run in the window, with its serial port and its pins."""

import os
import sys
import time
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from gui import board_sketches, theme
from gui.chip_programming import put_isp_sketch, steps
from gui.languages import ARDUINO, C, MICROBIT_CPP, MICROBIT_PYTHON, MICROPYTHON, language_of, languages
from gui.main_window import MainWindow
from gui.projects import SaveProject, new_project, open_project
from gui.sketch_project import Sketch, SketchFolder, belongs
from gui.uno_sketch import new_sketch
from sim import micropython
from sim.avr.machine import UNO_RESET
from sim.boards import CHIP_BOARDS
from sim.esp32 import ESP_BOARDS
from sim.firmware import FirmwareError
from sim.isp import WIRES
from sim.pinhub import MCU

NATIVE = '''#include "MicroBit.h"
MicroBit uBit;
int main() {
    uBit.init();
    uBit.serial.send("native starts\\r\\n");
    uBit.display.print('A');
    int on = 0;
    while (true) {
        uBit.io.P0.setDigitalValue(on = !on);
        uBit.sleep(150);
        uBit.serial.send(uBit.buttonA.isPressed() ? "pressed\\r\\n" : "waits\\r\\n");
    }
}
'''
PLAIN_C = '''#include <avr/io.h>
#include <util/delay.h>
#include "src/h/blink.h"
int main(void) {
    UBRR0 = 103;
    UCSR0B = 1 << TXEN0;
    DDRB |= 1 << PB4;
    while (1) {
        PORTB ^= 1 << PB4;
        for (const char *at = TEXT; *at; at++) { while (!(UCSR0A & 1 << UDRE0)) {} UDR0 = *at; }
        _delay_ms(150);
    }
}
'''
TINY_C = '''#include <avr/io.h>
#include <util/delay.h>
int main(void) {
    DDRB = 1 << PB4;
    while (1) { PORTB ^= 1 << PB4; _delay_ms(150); }
}
'''
ESP_PYTHON = '''from machine import Pin
import time, helper
led = Pin(%s, Pin.OUT)
print("starts", helper.WORD, open("data/note.txt").read())
while True:
    led.value(not led.value())
    time.sleep_ms(200)
'''
MICROBIT_BLINK = '''from microbit import *
import helper
print("starts", helper.WORD)
display.show(Image.HEART)
while True:
    pin0.write_digital(1)
    sleep(200)
    pin0.write_digital(0)
    sleep(200)
'''
SKETCH = '''void setup() { Serial.begin(115200); pinMode(%s, OUTPUT); }
void loop() { digitalWrite(%s, !digitalRead(%s)); Serial.println("arduino runs"); delay(200); }
'''


def check_rules(_app, root) -> None:
    """The main file decides, and MicroBit.h tells the micro:bit's own C++. Each board says what it takes."""
    assert languages("uno") == languages("attiny85") == (ARDUINO, C)
    assert all(languages(key) == (ARDUINO, MICROPYTHON) for key in ESP_BOARDS)
    assert languages("microbit") == languages("microbit-breakout") == (ARDUINO, MICROBIT_CPP, MICROBIT_PYTHON)
    for key in (*CHIP_BOARDS, *ESP_BOARDS):
        for language in languages(key):
            sketch = new_sketch(language, "First")
            assert language_of(sketch, key) is language and sketch.label == "First", (key, language.label)
    quoted = Sketch('// #include "MicroBit.h"\nvoid setup() {}\nvoid loop() {}\n', "Quoted.ino")
    assert language_of(quoted, "microbit") is ARDUINO and language_of(Sketch(NATIVE, "N.ino"), "uno") is ARDUINO
    assert belongs("helper.py", True) and belongs("data/index.html", True) and not belongs("helper.py")
    assert not any(belongs(name, True) for name in ("helper.h", "src/cpp/a.cpp", "lib/helper.py"))

    for sketch in (Sketch("import helper\n", "main.py", {"helper.py": "x = 1\n"}, "Lamp"), Sketch(PLAIN_C, "Lamp.c")):
        folder = SketchFolder.create(root, "Lamp", sketch)
        again = SketchFolder.open(folder.root)
        assert again.sketch().all().keys() == {folder.entry, *sketch.files} and again.sketch().label == folder.root.name
        folder.rename_folder(sketch.name.partition(".")[0] + "Two")
        assert SketchFolder.open(folder.root / folder.entry).sketch().label == folder.root.name
    for chip in ("microbit", "esp32", "esp32s3", "esp32c3"):
        files = {"main.py": b"print(1)\n", "helper.py": b"x = 1\n"}
        image = micropython.build(chip, files)
        assert all(data in image for data in files.values()), chip
        try:
            micropython.build(chip, {"main.py": b"#" * 900_000})
        except FirmwareError as problem:
            assert "room" in str(problem)
        else:
            raise AssertionError(f"{chip} took a sketch that does not fit")


def start(app, key):
    theme.apply_application_theme(app, "light")
    window = MainWindow(project=new_project(board_key=key))
    window.show()
    return window


def close(window) -> None:
    window._saved_schematic = window._circuit_snapshot()
    with patch.object(MainWindow, "_unsaved", return_value=False):
        window.close()


def pick(name, language):
    """Answers the New sketch window with a name and a language."""
    def answer(ask) -> int:
        ask.name.setText(name)
        ask.choices[language].click()
        assert ask.language() is language
        return 1
    return patch.object(board_sketches.NewSketch, "exec", answer)


def check_start(app, root) -> None:
    """A new board asks for the language of its sketch once. After that the sketch's files tell it, and a new sketch asks again."""
    window = start(app, "microbit")
    panel, files = window.sketch_panel, window.sketch_panel.files
    shows = lambda: (panel.unstarted, panel.language_label.text())
    try:
        assert shows() == (True, "") and list(panel.start_page.buttons) == [ARDUINO, MICROBIT_CPP, MICROBIT_PYTHON]
        with patch.object(SaveProject, "ask", return_value=(str(root), "Both")):
            assert window._choose_save_project()
        name = files.folder.root.name
        assert shows() == (True, "")
        panel.start_page.buttons[MICROBIT_PYTHON].click()
        assert shows() == (False, "MicroPython") and (files.folder.root.name, files.folder.entry) == (name, "main.py")
        assert sorted(path.name for path in files.folder.root.iterdir()) == ["main.py"] and panel.sketch_button.text() == name
        assert files.add_project_file("helper.py") == {"success": True, "path": "helper.py"}
        assert not files.add_project_file("helper.cpp")["success"]
        files.show_file("main.py")
        files.editor.setPlainText("import helper\n")
        panel.sketch_button.menu().aboutToShow.emit()
        with pick("Own", MICROBIT_CPP):
            next(row for row in panel.sketch_button.menu().actions() if row.text() == "New sketch…").trigger()
        assert files.sketch().name == "Own.ino" and shows() == (False, "micro:bit C++")
        files.editor.setPlainText("void setup() {}\nvoid loop() {}\n")
        assert shows() == (False, "Arduino C++")
        files.editor.setPlainText(NATIVE)
        assert shows() == (False, "micro:bit C++") and window._save_project()
        assert window._folder.names() == sorted((name, "Own"), key=str.casefold)

        # What is written, taken from outside or run is a sketch, and nobody is asked any more.
        for board, does in (("uno", lambda page: page.files.editor.setPlainText("void setup() {}\nvoid loop() {}\n")),
                            ("esp32", lambda page: page.files.update_files(Sketch("print(1)\n", page.files.sketch().name))),
                            ("uno", lambda page: page.compile_sketch())):
            page = window._programs[window._add_part("board:" + board, QPointF(900, 300))].sketch
            assert page.unstarted and list(page.start_page.buttons) == list(languages(board))
            does(page)
            assert not page.unstarted and page.language_label.text() == "Arduino C++", board
            page.cancel()
        # Undo brings a board back with its question.
        uno = window._add_part("board:uno", QPointF(900, 700))
        window._history_timer.stop()
        window._record_edit()
        window._delete_part(uno)
        window._record_edit()
        assert uno not in window._programs
        window._undo_edit()
        page = window._programs[uno].sketch
        assert page.unstarted
        page.start_page.buttons[C].click()
        assert not page.unstarted and page.files.sketch().name.endswith(".c") and page.language_label.text() == "Arduino C"
        assert window._save_project()
        window._folder.add(Sketch(TINY_C, "Chip.c"))
        panel.sketch_button.menu().aboutToShow.emit()
        rows = {row.text(): row.isEnabled() for row in panel.sketch_button.menu().actions()}
        assert rows[name] and not rows["Chip   (Arduino C)"], rows
        outside = SketchFolder.create(root, "Outside", Sketch(TINY_C, "Outside.c"))
        problem = board_sketches.add_copy(window, MCU, outside.root)
        assert "takes Arduino C++, micro:bit C++ and MicroPython" in problem, problem
        path = window._folder.root
    finally:
        close(window)
    again = open_project(path)
    assert again.sketches[MCU].sketch.name == "Own.ino"


def until(app, program, predicate, seconds=120):
    end = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < end, (program.sketch.console.toPlainText()[-1500:], program.serial.view.toPlainText()[-1500:])
        app.processEvents()
        time.sleep(.01)


def check_builds(app, key) -> None:
    """Write, build and run one sketch after the other on one board, in each language that it takes."""
    window = start(app, key)
    scene, program = window.scene, window._programs[MCU]
    pin = {"uno": "12", "esp32s3": "5", "esp32c3": "5", "microbit": "0", "microbit-breakout": "0"}.get(key, "13")
    ground = next(name for name in ("GND2", "GND") if any(pad.name == name for pad in scene.board.pads()))
    led, resistor = window._add_part("led"), window._add_part("resistor")
    for ends in (((MCU, pin), (resistor, "1")), ((resistor, "2"), (led, "A")), ((led, "K"), (MCU, ground))):
        assert scene.wire(*ends), ends
    lit = lambda: window.engine.part(led).state()["brightness"] > 0
    text = lambda: program.serial.view.toPlainText()
    chosen = {ARDUINO: ({"": SKETCH % ((pin,) * 3)}, "arduino runs"),
              C: ({"": PLAIN_C, "src/h/blink.h": '#pragma once\n#define TEXT "plain C runs\\r\\n"\n'}, "plain C runs"),
              MICROBIT_CPP: ({"": NATIVE}, "native starts"),
              MICROPYTHON: ({"": ESP_PYTHON % pin, "helper.py": 'WORD = "works"\n', "data/note.txt": "from data"}, "starts works from data"),
              MICROBIT_PYTHON: ({"": MICROBIT_BLINK, "helper.py": 'WORD = "works"\n'}, "starts works")}
    try:
        for language in languages(key):
            files, words = chosen[language]
            sketch = new_sketch(language, "Test")
            program.sketch.set_sketch(Sketch(files[""], sketch.name, {name: body for name, body in files.items() if name and not name.endswith(".txt")},
                                             sketch.title))
            with TemporaryDirectory() as folder:
                if "data/note.txt" in files:  # a file that the editor does not show comes from the sketch's folder
                    program.sketch.files.folder = SketchFolder.create(Path(folder), "Test", program.sketch.current_sketch())
                    (Path(folder) / "Test/data").mkdir()
                    (Path(folder) / "Test/data/note.txt").write_text(files["data/note.txt"])
                began = time.monotonic()
                window._play_btn.click()
                until(app, program, lambda: words in text())
                until(app, program, lit, 10)
                until(app, program, lambda: not lit(), 10)
                program.sketch.files.folder = None
            if language in (MICROPYTHON, MICROBIT_PYTHON):
                program.serial.send_requested.emit(b"\x03")
                until(app, program, lambda: text().rstrip().endswith(">>>"), 20)
                program.serial.send_requested.emit(b"print(6*7)\r")
                until(app, program, lambda: "\n42\n" in text(), 10)
            if language is MICROBIT_CPP:
                until(app, program, lambda: "waits" in text(), 10)
            print(f"{key}: {language.label} runs, {time.monotonic() - began:.1f} s with its build", flush=True)
            window._stop_btn.click()
            until(app, program, window._play_btn.isEnabled, 20)
    finally:
        close(window)


def check_chip(app) -> None:
    """Plain C for an ATtiny, written over an Uno as on a bench."""
    window = start(app, "uno")
    chip = window._add_part("board:attiny85", QPointF(700, 0))
    led, resistor = window._add_part("led"), window._add_part("resistor")
    wires = [((MCU, str(pin)), (chip, UNO_RESET if leg is None else str(leg))) for _, pin, _, leg in WIRES]
    wires += [((MCU, "5V"), (chip, "5V")), ((MCU, "GND"), (chip, "GND")), ((chip, "4"), (resistor, "1")), ((resistor, "2"), (led, "A")),
              ((led, "K"), (chip, "GND"))]
    for ends in wires:
        assert window.scene.wire(*ends), ends
    program, lit = window._programs[chip], lambda: window.engine.part(led).state()["brightness"] > 0
    try:
        put_isp_sketch(window, chip)
        until(app, window._programs[MCU], lambda: all(done for done, _ in steps(window, chip)) and not window._compiling)
        for language, text in ((C, TINY_C), (ARDUINO, "void setup() { pinMode(4, OUTPUT); }\nvoid loop() { digitalWrite(4, !digitalRead(4)); delay(150); }\n")):
            began = time.monotonic()
            program.sketch.set_sketch(Sketch(text, new_sketch(language, "Chip").name))
            window._request_run([chip], upload=True)
            until(app, program, lambda: program.compiled in ("programmed", "refused") and not window._compiling)
            assert program.compiled == "programmed", program.sketch.console.toPlainText()
            for state in (True, False, True):
                until(app, program, lambda: lit() == state, 10)
            print(f"attiny85: {language.label} runs, {time.monotonic() - began:.1f} s with its build and its upload over the Uno", flush=True)
    finally:
        close(window)


def check_radio(app) -> None:
    """Two micro:bits: one in MicroPython sends, the other in C++ answers with its own runtime. Then both in MicroPython."""
    window = start(app, "microbit")
    other = window._add_part("board:microbit", QPointF(700, 0))
    first, second = window._programs[MCU], window._programs[other]
    texts = lambda: (first.serial.view.toPlainText(), second.serial.view.toPlainText())
    sender = """import radio
from microbit import *
radio.on()
radio.config(group=7)
while True:
    radio.send("ping")
    sleep(200)
    got = radio.receive()
    if got:
        print("heard", got)
"""
    answers = """import radio
radio.on()
radio.config(group=7)
while True:
    if radio.receive() == "ping":
        radio.send("pong")
"""
    native = """#include "MicroBit.h"
MicroBit uBit;
void on_data(MicroBitEvent) {
    uBit.serial.printf("%d bytes\\r\\n", uBit.radio.datagram.recv().length());
    uBit.radio.datagram.send("native pong");
}
int main() {
    uBit.init();
    uBit.messageBus.listen(MICROBIT_ID_RADIO, MICROBIT_RADIO_EVT_DATAGRAM, on_data);
    uBit.radio.enable();
    uBit.radio.setGroup(7);
    release_fiber();
}
"""
    try:
        for name, code, heard in (("main.py", answers, lambda: "heard pong" in texts()[0]), ("Native.ino", native, lambda: " bytes" in texts()[1])):
            first.sketch.set_sketch(Sketch(sender, "main.py", title="Sender"))
            second.sketch.set_sketch(Sketch(code, name, title="Other"))
            window._play_btn.click()
            until(app, second, heard, 60)
            window._stop_btn.click()
            until(app, second, window._play_btn.isEnabled, 20)
        print("microbit: two boards hear each other by radio, in MicroPython and in micro:bit C++")
    finally:
        close(window)


if __name__ == "__main__":
    application = QApplication.instance() or QApplication([])
    if "--compile" in sys.argv:
        for board in sys.argv[sys.argv.index("--compile") + 1:] or ("uno", "attiny85", "microbit", "radio", *ESP_BOARDS):
            {"attiny85": check_chip, "radio": check_radio}.get(board, partial(check_builds, key=board))(application)
    else:
        for check in (check_rules, check_start):
            with TemporaryDirectory() as place:
                check(application, Path(place))
            print(f"{check.__name__.removeprefix('check_')} passed")
