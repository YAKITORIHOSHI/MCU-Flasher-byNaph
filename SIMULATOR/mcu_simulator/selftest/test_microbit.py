"""The micro:bit: its processor, the units of its chip and both boards on the map, with sketches that Arduino's nRF5 core compiled.

  arduino-cli compile --fqbn sandeepmistry:nRF5:BBCmicrobit:softdevice=none <sketch>

Run:  python selftest/test_microbit.py [--compile]
"""

import os
import random
import sys
import time
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sim.arm.core import ARMCPU, HARD_FAULT, NEVER
from sim.boards import CHIP_BOARDS
from sim.engine import SimulatorEngine
from sim.parts import create_part
from sim.pinhub import MCU
from sim.power import MICROBITS

SKETCHES = Path(__file__).resolve().parent / "sketches"
G, V3 = (MCU, "GND"), (MCU, "3V3")
MS = 16_000


class Nothing:
    def read(self, _address):
        return 0

    def write(self, _address, _value, _size):
        pass


def random_steps(seed, count):
    """Run single random instructions on random registers and memory, and yield what each one leaves behind."""
    chance = random.Random(seed)
    flash = bytearray(0x40000)
    cpu = ARMCPU(flash)
    cpu.peripherals, registers = Nothing(), memoryview(cpu.registers).cast("I")
    special = [0, 1, 2, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 31, 32, 33, 255, 0x20000100, 0x20001000]
    for _ in range(count):
        kind = chance.choice([number for number in range(32) if number not in (29, 31)])
        code, second = kind << 11 | chance.randrange(2048), 0
        if kind == 30:  # BL, a little way ahead
            code, second = 0xF000, 0xF800 | chance.randrange(2048)
        if kind in (22, 23) and (code >> 8 & 15) not in (0, 2, 4, 5, 10, 12) or kind == 27 and (code >> 8 & 15) >= 14 or (
                kind == 8 and code & 0x400) or kind in (24, 25) and not code & 255 or kind in (22, 23) and not code & 255:
            continue  # other instructions, which the sketches below run
        values = [chance.choice(special) if chance.random() < .5 else chance.getrandbits(32) for _ in range(13)]
        if chance.random() < .8:
            values[code >> 3 & 7] = values[code >> 8 & 7] = 0x20000000 + 4 * chance.randrange(0x800)
            values[code >> 6 & 7] = 4 * chance.randrange(0x400)
        cpu.reset()
        cpu.ram[:] = bytes(cpu.ram[0x1000:]) + chance.randbytes(0x1000)
        registers[13], registers[14], registers[15] = 0x20003000, 0x1234, 0x1000
        for number, value in enumerate(values):
            registers[number] = value
        cpu.n, cpu.z, cpu.c, cpu.v = (chance.getrandbits(1) for _ in range(4))
        cpu.next_event = NEVER
        flash[0x1000:0x1008] = b"".join(half.to_bytes(2, "little") for half in (code, second, 0xBF00, 0xBF00))
        cpu.run(1)
        if cpu.active != HARD_FAULT:  # an odd address
            yield bytes(registers) + bytes(map(int, (cpu.n, cpu.z, cpu.c, cpu.v))) + bytes(cpu.ram)


STEPS = 2716, "ebb602df14742d72"


def check_processor() -> None:
    """Every one of these gave the same with QEMU's Cortex-M0, apart from 74 that reach for addresses without memory."""
    digest = sha256()
    steps = 0
    for state in random_steps(9, 3000):
        digest.update(state)
        steps += 1
    assert (steps, digest.hexdigest()[:16]) == STEPS, (steps, digest.hexdigest()[:16])
    print(f"{steps} random instructions give what a real Cortex-M0 does")


def circuit(key, sketch, parts=(), wires=()):
    engine = SimulatorEngine()
    end = lambda one: one if isinstance(one, tuple) else (MCU, one)
    engine.replace_circuit([create_part(kind, uid, props) for uid, kind, props in parts], [(end(a), end(b)) for a, b in wires],
                           board_keys={MCU: key})
    text = bytearray()
    engine.on("serial_tx", lambda byte, **_: text.append(byte))
    if isinstance(sketch, bytes):  # MicroPython with its files
        with TemporaryDirectory() as folder:
            Path(folder, "image.bin").write_bytes(sketch)
            engine.load_firmware(Path(folder, "image.bin"))
    else:
        engine.load_firmware(SKETCHES / f"{sketch}.hex")
    engine.start()
    return engine, text


def until(engine, text, words, seconds=5) -> str:
    for _ in range(round(seconds * 50)):
        engine.run_slice(20 * MS)
        if words in text:
            return text.decode()
    raise AssertionError((words, bytes(text)[-400:]))


def check_boards() -> None:
    """One sketch with the serial port, interrupts, both buses, the converter, PWM, the display and both buttons."""
    for key in MICROBITS:
        wires = [(0, ("p", "W")), (V3, ("p", "VCC")), (G, ("p", "GND")), (1, ("l", "A")), (G, ("l", "K"))]
        if key == "microbit-breakout":
            wires += [(8, 2), (14, 15)]
        engine, text = circuit(key, "microbit", [("p", "pot", {}), ("l", "led", {})], wires)
        said = until(engine, text, b"pot ")
        assert "start\r\n" in said and "found E 1D\r\n" in said and "who 5A C4\r\n" in said, said
        assert any(f"delay {ms}\r\n" in said for ms in (49, 50)), said
        if key == "microbit-breakout":
            assert "edges 5\r\n" in said and "spi 31 32 33\r\n" in said, said
        assert engine.hub.logic_volts[MCU] == 3.3 and engine.board_power[MCU].source == "USB"

        text.clear()
        last = until(engine, text, b"up1\r\n").splitlines()[0]
        assert last.startswith("pot 51") and last.endswith("A1 B1 up1"), last  # half of 3.3 V
        for name in "AB":
            engine.press_button(MCU, name, True)
            engine.run_slice(120 * MS)
            text.clear()
            assert f"{name}0" in until(engine, text, b"up1\r\n"), text
            engine.press_button(MCU, name, False)
        engine.feed_serial(b"abc")
        text.clear()
        until(engine, text, b"bcd")

        for _ in range(3):
            engine.run_slice(60 * MS)
            lights = engine.board_lights(MCU)
        lit = [(number % 5, number // 5) for number, level in enumerate(lights) if level > .8]
        assert lit == [(0, 0), (4, 2), (2, 4)] and sum(level > .01 for level in lights) == 3, lights
        led = engine.parts["l"]
        for _ in range(20):
            engine.run_slice(5 * MS)
            led.sample_light(engine.cpu_cycles())
        assert .15 < led.state()["display_brightness"] < .35, "analogWrite(64) is a quarter of the light"
    print("Both boards talk, measure, light their display and read their buttons")


def check_bus() -> None:
    """A TFT with its touch layer and card on the SPI pins, an I2C display and a NeoPixel ring, all from Arduino libraries."""
    tft = {"SCK": 13, "T_CLK": 13, "SD_SCK": 13, "MOSI": 15, "T_DIN": 15, "SD_MOSI": 15, "MISO": 14, "T_DO": 14, "SD_MISO": 14,
           "CS": 16, "DC": 8, "RESET": 12, "T_CS": 2, "SD_CS": 1, "LED": V3, "VCC": V3, "GND": G}
    with TemporaryDirectory() as place:
        engine, text = circuit(
            "microbit-breakout", "microbit_bus",
            [("t", "tft-touch", {"folder": place, "card": "test"}), ("r", "neopixel-ring-12", {}), ("o", "oled", {})],
            [(end, ("t", pin)) for pin, end in tft.items()] + [(0, ("r", "DIN")), (V3, ("r", "VCC")), (G, ("r", "GND")),
             (20, ("o", "SDA")), (19, ("o", "SCL")), (V3, ("o", "VCC")), (G, ("o", "GND"))])
        said = until(engine, text, b"ready")
        assert "id 9341" in said and "card 5" in said and "display 0" in said, said
        assert engine.parts["t"].display_on and engine.parts["r"].state()["colors"][:6] == bytes((200, 0, 7, 199, 10, 7))
        engine.parts["t"].set_touch((100, 200))
        assert "touch 199 140" in until(engine, text, b"touch"), text
        engine.set_live(False)
    print("SPI, I2C and NeoPixel parts work with their own libraries")


def check_keypad() -> None:
    """The library Keypad finds every key of a 4x4 keypad."""
    pins = {**dict(zip(("R1", "R2", "R3", "R4"), (0, 1, 2, 8))), **dict(zip(("C1", "C2", "C3", "C4"), (12, 13, 14, 16)))}
    engine, text = circuit("microbit-breakout", "microbit_keypad", [("k", "keypad-4x4", {})], [(end, ("k", pin)) for pin, end in pins.items()])
    until(engine, text, b"ready")
    wanted = "ready\r\n"
    for keys in engine.parts["k"].KEYS:
        for key in keys:
            for down in key, "":
                engine.parts["k"].set_key(down)
                engine.run_slice(100 * MS)
            wanted += f"+{key}\r\n-{key}\r\n"
    assert text.decode() == wanted, text
    print("The library Keypad finds all 16 keys of a keypad")


PYTHON = '''from microbit import *
import music, neopixel, helper
helper.start()
strip = neopixel.NeoPixel(pin8, 8)
for at in range(8):
    strip[at] = (at, 20 * at, 255 - at)
strip.show()
screen = bytearray(129)
screen[0] = 0x40
print("found", [hex(one) for one in i2c.scan()])
for command in b"\\xae\\x20\\x00\\x8d\\x14\\xaf":
    i2c.write(0x3C, bytes((0x80, command)))
for page in range(8):
    i2c.write(0x3C, screen)
pin1.set_analog_period(20)
pin1.write_analog(1023 * 2 // 20)
display.show(Image.HEART)
print("pot", pin2.read_analog(), temperature(), accelerometer.get_z() < 0)
print("ready")
while True:
    if button_a.was_pressed():
        print("A pressed")
        music.pitch(880, 100, pin0)
        display.scroll("A")
'''


def check_python() -> None:
    """A MicroPython sketch with a second file: pins, PWM, NeoPixels, I2C, the display, a button, sound and an error that names its line."""
    from sim import micropython
    parts = [("n", "neopixel-strip-8", {}), ("o", "oled", {}), ("m", "servo", {}), ("p", "pot", {}), ("b", "buzzer", {}), ("s", "dc-supply", {"voltage": 5.0})]
    wires = [(8, ("n", "DIN")), (V3, ("n", "VCC")), (G, ("n", "GND")), (20, ("o", "SDA")), (19, ("o", "SCL")), (V3, ("o", "VCC")), (G, ("o", "GND")),
             (1, ("m", "SIG")), (("s", "V+"), ("m", "VCC")), (("s", "GND"), ("m", "GND")), (("s", "GND"), G), (2, ("p", "W")), (V3, ("p", "VCC")),
             (G, ("p", "GND")), (0, ("b", "S")), (G, ("b", "GND"))]
    image = micropython.build("microbit", {"main.py": PYTHON.encode(), "helper.py": b"def start():\n    print('helper runs')\n"})
    engine, text = circuit("microbit-breakout", image, parts, wires)
    said = until(engine, text, b"ready")
    assert "helper runs" in said and "'0x3c'" in said and "'0x1d'" in said and "pot 51" in said, said
    colors = engine.parts["n"].state()["colors"]
    assert colors[:6] == bytes((0, 0, 255, 20, 1, 254)), colors[:6]  # green comes first
    for _ in range(10):
        engine.run_slice(100 * MS)
    assert engine.parts["o"].display_on and abs(engine.parts["m"].state()["angle"] - 141) < 3, engine.parts["m"].state()
    engine.press_button(MCU, "A", True)
    until(engine, text, b"A pressed")
    engine.press_button(MCU, "A", False)
    heard = []
    for _ in range(4):
        engine.run_slice(20 * MS)
        heard.append(engine.parts["b"].state()["frequency"])
    assert any(abs(one - 880) < 10 for one in heard), heard
    engine.set_live(False)

    image = micropython.build("microbit", {"main.py": b"print('one')\nprint(two)\n"})
    engine, text = circuit("microbit", image, [], [])
    said = until(engine, text, b"not defined")
    assert "line 2" in said and "NameError" in said, said
    print("MicroPython reaches its parts, and an error names its line")


def check_supply() -> None:
    """It also runs from 3 V at its 3V pin, where its pins then reach 3 V. 5 V there breaks it."""
    engine, text = circuit("microbit-breakout", "microbit", [("s", "dc-supply", {"voltage": 3.0})],
                           [(V3, ("s", "V+")), (G, ("s", "GND"))])
    engine.set_usb_power(())
    until(engine, text, b"start")
    assert engine.board_power[MCU].source == "3V3" and engine.hub.logic_volts[MCU] == 3.0, engine.board_power
    engine.parts["s"].set_prop("voltage", 5.0)
    engine.refresh_power()
    for _ in range(80):  # 8 seconds
        engine.run_slice(100 * MS)
    assert MCU in engine.damaged_boards, engine.alerts
    print("It runs from 3 V at its 3V pin and breaks at 5 V")


def check_compile() -> None:
    """The sketch page compiles for it with the compiler that setup installed, and Play runs the result."""
    from PySide6.QtWidgets import QApplication

    from gui import theme
    from gui.main_window import MainWindow
    from gui.projects import new_project
    app = QApplication.instance() or QApplication([])
    theme.apply_application_theme(app, "light")
    window = MainWindow(project=new_project(board_key="microbit"))
    window.show()
    program = window._programs[MCU]
    program.sketch.editor.setPlainText((SKETCHES / "microbit.ino").read_text(encoding="utf-8"))
    try:
        window._play_btn.click()
        deadline = time.monotonic() + 120
        while "pot " not in program.serial.view.toPlainText() or not window.scene.boards[MCU].lamps["led0"]:
            assert time.monotonic() < deadline, program.sketch.console.toPlainText()[-2000:]
            app.processEvents()
            time.sleep(.01)
        window._stop_btn.click()
        assert not any(window.scene.boards[MCU].lamps.values())
        print("The micro:bit's compiler makes a sketch that lights its display on the map")
    finally:
        window._saved_schematic = window._circuit_snapshot()
        window.close()


if __name__ == "__main__":
    assert set(MICROBITS) < set(CHIP_BOARDS)
    for check in (check_processor, check_boards, check_bus, check_keypad, check_python, check_supply, *([check_compile] if "--compile" in sys.argv else [])):
        check()
