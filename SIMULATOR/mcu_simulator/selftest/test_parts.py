"""Part-level selftests: hub wiring, button, pot/ADC, LED PWM, servo,
DHT22, HC-SR04, SSD1306, HD44780 — all headless through the engine."""

from __future__ import annotations

import sys
import threading
import time
from math import isclose
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[3]), str(Path(__file__).resolve().parents[1])]

from sim.avr import peripherals as p
from sim.engine import EngineThread, SimulatorEngine
from sim.esp32 import ESP_BOARDS
from sim.parts import create_part
from sim.pinhub import I2CBus, MCU, board_pin
from sim.tools import AvrAssembler
from sim.transient import Equations
from sim.uart import UARTS, received
from main.core.constants import MONITOR_BAUD_RATES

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


def make_engine(src: str) -> SimulatorEngine:
    asm = AvrAssembler()
    image = asm.assemble_to_bytes(src, 32768)
    eng = SimulatorEngine()
    eng._build_machine(eng.unos[MCU], image)
    return eng


def test_button_led_loopback():
    """button → D2 input with pullup; LED on D13 driven by the sketch."""
    print("button + LED")
    src = """
        sbi 0x04, 5        ; DDRB5 output (D13)
        cbi 0x0A, 2        ; D2 input
        sbi 0x0B, 2        ; pullup on
    loop:
        lds r16, 0x29      ; PIND
        sbrs r16, 2        ; skip if pressed (low)
        rjmp low
        sbi 0x05, 5        ; LED off (high)
        rjmp loop
    low:
        cbi 0x05, 5        ; LED on (low)
        rjmp loop
    """
    eng = make_engine(src)
    led = create_part("led", "led1")
    btn = create_part("button", "btn1")
    eng.add_part(led)
    eng.add_part(btn)
    eng.set_wires([(("btn1", "P"), (MCU, 2)), (("led1", "A"), (MCU, 13)),
                   (("led1", "K"), (MCU, "GND"))])
    eng.run_slice(500)
    check("LED bright when idle (pullup high)", led.brightness > 0.9, f"b={led.brightness}")
    eng.press("btn1", True)
    eng.run_slice(500)
    check("LED dark when button pressed", led.brightness < 0.05, f"b={led.brightness}")


def test_pot_adc():
    print("potentiometer → ADC")
    src = """
        ldi r24, 0xC7
        sts 0x7A, r24
    wait:
        lds r24, 0x7A
        sbrs r24, 4        ; ADIF
        rjmp wait
        lds r25, 0x78
        lds r26, 0x79
        sts 0x300, r25
        sts 0x301, r26
    spin:
        rjmp spin
    """
    # ADMUX left at 0 (ADC0); note the first conversion uses mux 0
    eng = make_engine(src)
    pot = create_part("pot", "pot1", {"percent": 40.0})
    eng.add_part(pot)
    eng.set_wires([(("pot1", "W"), ("mcu", 14))])  # A0
    eng.run_slice(20000)
    value = eng.machine.cpu.data[0x300] | (eng.machine.cpu.data[0x301] << 8)
    # 40% of 5V = 2.0V → ~410
    check("ADC reads pot wiper", 400 <= value <= 425, f"value={value}")


def test_led_pwm():
    print("LED with phase-correct PWM")
    eng = make_engine("wait: rjmp wait")
    led = create_part("led", "led1")
    resistor = create_part("resistor", "r1")
    eng.add_part(led)
    eng.add_part(resistor)
    eng.set_wires([((MCU, 3), (resistor.id, "1")), ((resistor.id, "2"), (led.id, "A")),
                   ((led.id, "K"), (MCU, "GND"))])
    cpu = eng.machine.cpu
    cpu.write_data(p.PORT_D.DDR, 1 << 3)
    cpu.write_data(p.PORT_D.PORT, 1 << 3)
    cpu.write_data(p.TCCR2A, 0x21)  # OC2B non-inverting, phase-correct PWM
    cpu.write_data(p.TCCR2B, 1)
    for duty in (128, 255, 0):
        cpu.write_data(p.OCR2B, duty)
        check(f"PWM {duty} yields the corresponding light intensity", led.brightness == duty / 255,
              f"brightness={led.brightness}")


def test_led_burnout():
    print("led protection + burnout")
    eng = make_engine("sbi 0x04, 5\nsbi 0x05, 5\nloop: rjmp loop\n")
    led = create_part("led", "led1", {"protected": False})
    eng.add_part(led)
    eng.set_wires([(("led1", "A"), (MCU, 13)), (("led1", "K"), (MCU, "GND"))])
    eng.run_slice(16_000_000 * 6)  # 6 virtual seconds
    check("unprotected LED burns out", led.broken, f"b={led.brightness}")
    eng.reset(preserve_circuit=True)
    check("the board reset preserves the damaged LED", led.broken)
    eng.reset()
    eng.run_slice(100)
    check("simulation reset repairs the LED and restores its output", not led.broken and led.brightness == 1)
    eng2 = make_engine("sbi 0x04, 5\nsbi 0x05, 5\nloop: rjmp loop\n")
    led2 = create_part("led", "led1")
    resistor = create_part("resistor", "r1")
    eng2.add_part(led2)
    eng2.add_part(resistor)
    supply = [((MCU, 13), ("r1", "1")), (("r1", "2"), ("led1", "A"))]
    eng2.set_wires([*supply, (("led1", "K"), (MCU, "GND"))])
    eng2.run_slice(16_000_000 * 6)
    check("LED lights through a series resistor and survives", not led2.broken and led2.brightness > 0.9,
          f"b={led2.brightness} broken={led2.broken}")

    resistor.set_prop("ohms", 2200.0)
    check("editing the series resistor dims the LED immediately", led2.brightness == 0.1)
    resistor.set_prop("ohms", -100.0)
    check("invalid resistance preserves the configured value", resistor.resistance == 2200.0)
    for ohms, label in ((1000, "1kΩ"), (1500.25, "1.50025kΩ"), (1_000_000, "1MΩ"), (220, "220 Ω")):
        resistor.set_prop("ohms", ohms)
        check(f"{label} keeps the full resistance", resistor.resistance == ohms and resistor.resistance_label() == label)
    resistor.set_prop("ohms", 2200.0)

    return_resistor = create_part("resistor", "r2", {"ohms": "2k2"})
    eng2.add_part(return_resistor)
    eng2.set_wires([*supply, (("led1", "K"), ("r2", "1")), (("r2", "2"), (MCU, "GND"))])
    check("legacy values load and series resistance adds across the LED",
          return_resistor.resistance == 2200.0 and led2.brightness == 0.05)
    eng2.set_wires(supply)
    check("opening the cathode turns off the LED", led2.brightness == 0)


def test_reset_header():
    print("Uno reset header")
    eng = make_engine("sbi 0x04, 5\nloop: rjmp loop\n")
    eng.set_wires([((MCU, "5V"), (MCU, 14))])
    eng.run_slice(100)
    check("5V rail powers an analog input", eng.hub.analog_volts(0) == 5.0)
    check("LOW output is published on DDR change", eng.hub.mcu[13]["mode"] == "out"
          and eng.hub.mcu[13]["level"] == 0)
    eng.set_wires([((MCU, "RES"), (MCU, "GND"))])
    before = eng.cpu_cycles()
    eng.run_slice(100)
    check("grounded RES holds the CPU at the reset vector while the circuit clock advances",
          eng.machine.cpu.pc == 0 and eng.cpu_cycles() == before + 100 and eng.reset_held)
    eng.set_wires([])
    check("released RES restarts the CPU", eng.run_slice(100) >= 100
          and eng.hub.mcu[13]["mode"] == "out")


def test_3v3_rail():
    print("Uno 3.3V header")
    eng = make_engine("loop: rjmp loop\n")
    eng.set_wires([((MCU, "3V3"), (MCU, 14))])
    eng.run_slice(100)
    check("3.3V rail reads 3.3 V on an analog input", eng.hub.analog_volts(0) == 3.3)
    check("3.3V rail reads HIGH on a digital input", eng.hub.mcu_input_level(14) == 1)
    eng.set_wires([((MCU, "3V3"), (MCU, "5V"))])
    check("tying 3.3V to 5V is flagged as a short",
          eng.hub.nets[eng.hub.term_net[(MCU, "3V3")]].shorted)
    eng.set_wires([((MCU, "3V3"), (MCU, "GND"))])
    check("tying 3.3V to GND is flagged as a short",
          eng.hub.nets[eng.hub.term_net[(MCU, "3V3")]].shorted)
    led = create_part("led", "led3")
    res = create_part("resistor", "r3")
    eng.add_part(led)
    eng.add_part(res)
    eng.set_wires([((MCU, "3V3"), ("r3", "1")), (("r3", "2"), ("led3", "A")),
                   (("led3", "K"), (MCU, "GND"))])
    eng.run_slice(1000)
    check("an LED lights from the 3.3V rail through a resistor", led.brightness > 0)


def test_reset_button():
    print("Uno RESET button")
    eng = make_engine("sbi 0x04, 5\nloop: rjmp loop\n")
    eng.set_wires([((MCU, "5V"), (MCU, 14))])
    eng.run_slice(1000)
    before = eng.cpu_cycles()
    events = []
    eng.add_scheduled("sensor", before + 64, lambda: events.append(eng.cpu_cycles()))
    eng.machine.cpu.add_clock_event(lambda: events.append("Uno timer"), 64)
    eng.hold_reset_button(True)
    eng.run_slice(1000)
    check("holding RESET resets the Uno while the powered circuit keeps its clock and events",
          eng.cpu_cycles() == before + 1000 and eng.machine.cpu.pc == 0 and eng.reset_held
          and events == [before + 64] and bool(eng.machine.cpu.read_data(p.PINC) & 1))
    eng.hold_reset_button(False)
    check("releasing RESET restarts the CPU", eng.run_slice(100) >= 100 and not eng.reset_held)
    button = create_part("button", "rb")
    eng.add_part(button)
    eng.set_wires([(("rb", "P"), (MCU, "RES"))])
    eng.run_slice(100)
    eng.press("rb", True)
    eng.run_slice(1000)
    check("a pushbutton on RES holds the board in reset", eng.machine.cpu.pc == 0 and eng.reset_held)
    eng.press("rb", False)
    check("releasing the RES pushbutton restarts the board", eng.run_slice(100) >= 100)


def test_servo_pulse():
    print("servo pulse measurement")
    eng = make_engine("loop: rjmp loop\n")
    servo = create_part("servo", "sv1", {"min_angle": 25, "max_angle": 140})
    check("servo travel has no property controls", set(servo.prop_defs()) == {"horn"})
    eng.add_part(servo)
    signal = (("sv1", "SIG"), (MCU, 8))
    vcc = (("sv1", "VCC"), (MCU, "5V"))
    ground = (("sv1", "GND"), (MCU, "GND"))
    eng.set_wires([signal, vcc, ground])

    def pulse(microseconds):
        eng.hub.mcu_update(8, mode="out", level=1)
        eng.run_slice(microseconds * 16)
        eng.hub.mcu_update(8, level=0)

    pulse(544)
    eng.run_slice(320_000)
    check("servo slews toward its angle after a command", 0 < servo.angle < 90,
          f"angle={servo.angle}")
    eng.run_slice(4_800_000)
    check("544 microseconds selects 0°", servo.angle == 0)
    pulse(565)
    samples = [servo.angle]
    for _ in range(4):
        eng.run_slice(80_000)
        samples.append(servo.angle)
    check("a small step moves continuously through the pulse period",
          all(0.49 < right - left < 0.53 for left, right in zip(samples, samples[1:])), samples)
    pulse(2400)
    eng.run_slice(9_600_000)
    check("2400 microseconds selects 180°", servo.angle == 180)
    eng.set_wires([signal, vcc])
    pulse(544)
    eng.run_slice(320_000)
    check("incomplete servo power wiring holds the arm", not servo.state()["powered"] and servo.angle == 180)
    eng.set_wires([signal])
    pulse(1472)
    eng.run_slice(4_800_000)
    check("stored signal-only circuits still respond", servo.state()["powered"] and servo.angle == 90)
    pulse(2400)
    eng.run_slice(800_000)
    before_reset = servo.angle
    eng.reset()
    eng.run_slice(4_800_000)
    check("reset keeps the current angle and clears the old pulse command", servo.angle == before_reset == 108)


def test_continuous_servo():
    print("360° servo speed and direction")
    engine = SimulatorEngine()
    servo = create_part("servo-360", "motor")
    engine.add_part(servo)
    engine.set_wires([((MCU, 9), (servo.id, "SIG")), ((MCU, "5V"), (servo.id, "VCC")),
                      ((MCU, "GND"), (servo.id, "GND"))])
    cycles = 0
    engine.hub._now = lambda: cycles

    def advance(us):
        nonlocal cycles
        cycles += us * 16

    def pulse(width):
        engine.hub.mcu_update(9, mode="out", level=1)
        advance(width)
        engine.hub.mcu_update(9, level=0)
        advance(20_000 - width)

    def travel(width):
        previous, total = servo.angle, 0
        for _ in range(80):
            pulse(width)
            angle = servo.angle
            total += (angle - previous + 180) % 360 - 180
            previous = angle
        return total

    check("700 µs moves clockwise through multiple turns", travel(700) > 900 and servo.state()["rpm"] == 100)
    check("2300 µs moves counterclockwise through multiple turns",
          travel(2300) < -900 and servo.state()["rpm"] == -100)
    pulse(1100)
    check("pulse width controls speed", 0 < servo.state()["rpm"] < 100)
    pulse(1475)
    stopped = servo.angle
    advance(80_000)
    check("neutral deadband holds the shaft", servo.state()["rpm"] == 0 and servo.angle == stopped)

    pulse(700)
    advance(130_000)
    stopped = servo.angle
    advance(100_000)
    check("a missing pulse train stops rotation", servo.state()["rpm"] == 0 and servo.angle == stopped)

    engine.hub.mcu_update(9, duty=0.035, freq=50)
    start = servo.angle
    advance(200_000)
    check("50 Hz hardware PWM drives continuously",
          servo.state()["rpm"] > 99 and 119 < (servo.angle - start) % 360 < 121)
    engine.hub.mcu_update("5V", level=0)
    stopped = servo.angle
    advance(200_000)
    check("loss of power stops rotation", servo.state()["rpm"] == 0 and servo.angle == stopped
          and not servo.state()["powered"])
    engine.hub.mcu_update("5V", level=1)
    check("restored power picks up an existing PWM signal", servo.state()["rpm"] > 99)
    engine.hub.mcu_update(9, duty=None, freq=None)
    check("leaving hardware PWM releases the command", servo.state()["rpm"] == 0)


def test_component_supply_rails():
    print("component supply requirements")
    engine = SimulatorEngine()
    parts = {kind: create_part(kind, kind) for kind in ("servo", "servo-360", "hcsr04", "lcd",
                                                       "dht22", "oled", "pot", "ldr")}
    for part in parts.values():
        engine.add_part(part)
    signal = [(("pot", "W"), (MCU, 14)), (("ldr", "S"), (MCU, 15))]
    ground = [((kind, "GND"), (MCU, "GND")) for kind in parts]
    bus = I2CBus()
    bus.attach(0x3C, parts["oled"])
    for pin, voltage, expected in (("5V", 5.0, set(parts)), ("3V3", 3.3, {"dht22", "oled", "pot", "ldr"})):
        supply = [((kind, "VCC"), (MCU, pin)) for kind in parts]
        engine.set_wires(signal + supply + ground)
        check(f"{voltage} V powers its rated modules", {kind for kind, part in parts.items() if part.powered} == expected)
        check(f"analog modules scale to the {voltage} V rail",
              engine.hub.analog_volts(0) == voltage / 2 and 0 < engine.hub.analog_volts(1) < voltage)
        check(f"the OLED acknowledges I²C on {voltage} V", bus.write_address(0x78))
    engine.set_wires(signal + supply)
    check("without ground a sensor and the OLED stop, and a potentiometer passes the whole supply on",
          engine.hub.nets[engine.hub.term_net[("ldr", "S")]].loose and abs(engine.hub.analog_volts(0) - 3.3) < 1e-6
          and not bus.write_address(0x78))
    engine.set_wires(signal + supply + ground + [((MCU, "3V3"), (MCU, "5V"))])
    check("shorted rails cannot power modules", all(not part.powered for part in parts.values()))
    engine.set_wires(signal)
    check("legacy signal-only circuits keep their implicit supply", all(part.powered for part in parts.values()))


def test_hcsr04():
    print("HC-SR04 echo")
    # Trigger D3 with a 20us pulse, poll echo width on D4 with pulseIn-style loop
    src = """
        sbi 0x0A, 3        ; D3 output (TRIG)
        cbi 0x0A, 4        ; D4 input (ECHO)
        cbi 0x0B, 4
        sbi 0x0B, 3        ; trig high
        rcall w20
        cbi 0x0B, 3        ; trig low → part fires echo (needs ≥8 µs pulse)

    wait_hi:
        sbis 0x09, 4       ; wait PIND4 high (PIND io = 0x09)
        rjmp wait_hi
        ldi r22, 0         ; width counter
    count:
        inc r22
        brne no_ovf
        inc r23
    no_ovf:
        sbic 0x09, 4       ; still high?
        rjmp count
        sts 0x300, r22     ; low byte
        sts 0x301, r23
    spin:
        rjmp spin
    w20:
        ldi r24, 100       ; ~200+ cycles ≈ 13 µs
    w1:
        dec r24
        brne w1
        ret
    """
    eng = make_engine(src)
    sonar = create_part("hcsr04", "us1", {"distance": 100.0})
    eng.add_part(sonar)
    eng.set_wires([(("us1", "TRIG"), ("mcu", 3)), (("us1", "ECHO"), ("mcu", 4))])
    eng.run_slice(16_000_000)  # 1 s — echo arrives ~500us after trigger, 5.8ms wide
    width_lo = eng.machine.cpu.data[0x300]
    width_hi = eng.machine.cpu.data[0x301]
    width = width_lo | (width_hi << 8)
    # The counting loop is ~5 cycles/iteration → count ≈ 5.8ms*16M/5 ≈ 18k
    check("echo width measured", 5000 <= width <= 40000, f"count={width}")
    check("one measurement counted", sonar.pings == 1, f"pings={sonar.pings}")


def test_dht22():
    print("DHT22 response")
    # Start: pull D2 low 2ms, release with pullup, read 40 bits from 0x400 buffer
    src = """
        cbi 0x0A, 2        ; D2 input
        sbi 0x0B, 2        ; pullup
        cbi 0x0B, 2        ; drive low (start)
        rcall ms2
        sbi 0x0B, 2        ; release → pullup high → DHT responds
        rcall gap
        ldi r30, 0
        ldi r31, 4         ; Z = 0x0400
        ldi r24, 40        ; bits
        clr r25
    bit_loop:
        sbis 0x09, 2       ; wait line low (50us low of the bit)
        rjmp got_low
        inc r25
        brne bit_loop
        rjmp done
    got_low:
        clr r25
    wait_high:
        sbic 0x09, 2       ; wait line high
        rjmp wait_high
        clr r25
    measure:
        inc r25
        brne no_wrap
        rjmp done
    no_wrap:
        sbis 0x09, 2       ; still high?
        rjmp bit_end
        rjmp measure
    bit_end:
        ; >40 cycles high ≈ 1; store bit (approx by threshold r25>30)
        ldi r26, 30
        cp r25, r26
        brlo zero_bit
        ldi r26, 0x80
        or r30, r26        ; set bit (crude: accumulate into Z low)
    zero_bit:
        lsr r30
        dec r24
        brne bit_loop
    done:
        sts 0x300, r24     ; remaining bits (0 = all received)
    spin:
        rjmp spin
    ms2:
        ldi r24, 0
        ldi r25, 40       ; ~20k cycles ≈ 1.3 ms low start pulse
    m1:
        dec r24
        brne m1
        dec r25
        brne m1
        ret
    gap:
        ldi r24, 60
    g1:
        dec r24
        brne g1
        ret
    """
    eng = make_engine(src)
    dht = create_part("dht22", "dht1", {"temperature": 24.0, "humidity": 55.0})
    eng.add_part(dht)
    eng.set_wires([(("dht1", "DATA"), ("mcu", 2))])
    eng.run_slice(16_000_000 * 2)
    remaining = eng.machine.cpu.data[0x300]
    check("DHT22 delivered 40 bits", remaining == 0, f"bits remaining={remaining}")


def test_oled_i2c():
    print("SSD1306 over I2C")
    # Wire Wire-lib style: start, 0x78 (0x3C<<1), control 0x00, command 0xAF, data 0xFF
    src = """
        ldi r24, 0x04
        sts 0xBC, r24      ; TWCR: TWEN
        ; ── transaction 1: display-on command ──
        ldi r24, 0xA4
        sts 0xBC, r24      ; START (TWINT|TWSTA|TWEN)
        rcall done
        ldi r24, 0x78
        sts 0xBB, r24      ; TWDR = SLA+W
        ldi r24, 0x84
        sts 0xBC, r24      ; clear TWINT → address phase
        rcall done
        ldi r24, 0x00
        sts 0xBB, r24      ; control byte: command stream
        ldi r24, 0x84
        sts 0xBC, r24
        rcall done
        ldi r24, 0xAF
        sts 0xBB, r24      ; display on
        ldi r24, 0x84
        sts 0xBC, r24
        rcall done
        ldi r24, 0x94
        sts 0xBC, r24      ; STOP
        ; ── transaction 2: one data byte ──
        ldi r24, 0xA4
        sts 0xBC, r24      ; START again
        rcall done
        ldi r24, 0x78
        sts 0xBB, r24
        ldi r24, 0x84
        sts 0xBC, r24
        rcall done
        ldi r24, 0x40
        sts 0xBB, r24      ; control byte: data stream
        ldi r24, 0x84
        sts 0xBC, r24
        rcall done
        ldi r24, 0xF0
        sts 0xBB, r24      ; data byte
        ldi r24, 0x84
        sts 0xBC, r24
        rcall done
        ldi r24, 0x94
        sts 0xBC, r24      ; STOP
    spin:
        rjmp spin
    done:
        lds r24, 0xBC      ; wait for TWINT
        sbrs r24, 7
        rjmp done
        ret
    """
    eng = make_engine(src)
    oled = create_part("oled", "oled1")
    eng.add_part(oled)
    eng.set_wires([(("oled1", "SDA"), ("mcu", 18)), (("oled1", "SCL"), ("mcu", 19))])
    eng.run_slice(5000)
    status = eng.machine.twi.status  # read via the peripheral, not raw RAM
    fb = oled.fb
    check("OLED display on", oled.display_on)
    # Without the two direction commands that libraries send, a real module shows its picture turned around.
    check("OLED framebuffer written", fb[1023] == 0x0F and sum(fb) == 0x0F, f"fb[1023]={fb[1023]:#04x}")
    check("TWI status sane", status in (0x08, 0x18, 0x28, 0xF8), f"TWSR={status:#04x}")


def test_lcd_hd44780():
    print("HD44780 4-bit")
    # Arduino-style init: nibble 0x3 ×3, 0x2 (4-bit), then 0x0F (display on)
    src = """
        sbi 0x0A, 0        ; RS = D14? use D8..: RS=PB0(D8), E=PB1(D9), D4=D4..D7=PD4..7
        cbi 0x05, 0
        ; pulse E with D4..D7 = 0x3 (three times), then 0x2, then command 0x2/0x8
    """
    # Manual E pulses via a helper — assemble step by step below
    eng = make_engine("""
        sbi 0x04, 0        ; DDRB0 (D8) = RS out
        sbi 0x04, 1        ; DDRB1 (D9) = E out
        sbi 0x0A, 4        ; DDRD4..7 outputs
        sbi 0x0A, 5
        sbi 0x0A, 6
        sbi 0x0A, 7
        cbi 0x05, 0        ; RS = 0 (command)
        ; nibble 0x3: PD4..7 = 0011
        sbi 0x0B, 4
        sbi 0x0B, 5
        cbi 0x0B, 6
        cbi 0x0B, 7
        rcall pulse
        rcall pulse
        rcall pulse
        ; nibble 0x2 (0b0010): D5 high
        cbi 0x0B, 4
        sbi 0x0B, 5
        cbi 0x0B, 6
        cbi 0x0B, 7
        rcall pulse
        ; high nibble of 0x28 (function set): 0x2
        cbi 0x0B, 4
        sbi 0x0B, 5
        cbi 0x0B, 6
        cbi 0x0B, 7
        rcall pulse
        ; low nibble 0x8
        cbi 0x0B, 4
        cbi 0x0B, 5
        cbi 0x0B, 6
        sbi 0x0B, 7
        rcall pulse
        ; high nibble of 0x0F (display on, cursor, blink)
        cbi 0x0B, 4
        cbi 0x0B, 5
        cbi 0x0B, 6
        cbi 0x0B, 7
        rcall pulse
        ; low nibble 0xF
        sbi 0x0B, 4
        sbi 0x0B, 5
        sbi 0x0B, 6
        sbi 0x0B, 7
        rcall pulse
    spin:
        rjmp spin
    pulse:
        sbi 0x05, 1        ; E high
        nop
        nop
        cbi 0x05, 1        ; E low → latch
        ret
    """)
    lcd = create_part("lcd", "lcd1")
    eng.add_part(lcd)
    wires = [(("lcd1", "RS"), ("mcu", 8)), (("lcd1", "E"), ("mcu", 9))]
    for i in range(4):
        wires.append((("lcd1", f"D{4 + i}"), ("mcu", 4 + i)))
    eng.set_wires(wires)
    eng.run_slice(3000)
    check("LCD 4-bit mode detected", lcd.mode_4bit)
    check("LCD display on", lcd.display_on and lcd.cursor_on and lcd.blink_on,
          f"on={lcd.display_on} cur={lcd.cursor_on} blink={lcd.blink_on}")


def test_serial_serial():
    print("serial loopback through engine")
    got = []
    src = """
        ldi r24, 103
        sts 0xC4, r24
        ldi r24, 0x18
        sts 0xC1, r24
        ldi r24, 0x06
        sts 0xC2, r24
    wait:
        lds r24, 0xC0
        sbrs r24, 5
        rjmp wait
        ldi r24, 72
        sts 0xC6, r24
    spin:
        rjmp spin
    """
    eng = make_engine(src)
    eng.on("serial_tx", lambda byte, **_: got.append(byte))
    eng.feed_serial(b"Z")
    eng.run_slice(200000)
    check("tx byte observed", got and got[0] == 72, f"got={got}")


def test_uart_pins():
    """An ESP32's serial ports are on the pins that the sketch gave them, which the GPIO matrix tells."""
    print("UART pins")
    for key, default, routed, one in (("esp32", (1, 3), 0x80, (27, 26)), ("esp32s3", (43, 44), 0x80, (16, 15)), ("esp32c3", (21, 20), 0x40, (19, 18))):
        chip = UARTS[key]
        nothing = {"matrix": [0x100 if chip.pins > 22 else 0x80] * chip.pins, "pads": [(chip.direct[4] ^ 1) << 12] * 2,
                   **{f"rx{uart}": [0] for uart in range(len(chip.signals))}}
        check(f"{key}: Serial alone is on the board's own pins", chip.ports(default, nothing) == {0: default})
        matrix = list(nothing["matrix"])
        matrix[one[0]] = chip.signals[1]
        chosen = {**nothing, "matrix": matrix, "rx1": [routed | one[1]]}
        check(f"{key}: Serial1 has both of its pins", chip.ports(default, chosen) == {0: default, 1: one}, f"{chip.ports(default, chosen)}")
        listens = {**nothing, "rx1": [routed | one[1]]}
        check(f"{key}: a port may only listen", chip.ports(default, listens) == {0: default, 1: (None, one[1])})
    chip = UARTS["esp32"]
    words = {"matrix": [0x100] * 40, "pads": [4 << 12] * 2, "rx0": [0], "rx1": [0], "rx2": [0]}
    check("a port on its direct pads", chip.ports((1, 3), words) == {0: (1, 3), 2: (17, 16)})


def test_software_serial():
    """A hardware port and a plain Uno pin hear each other bit by bit, and two Unos keep the time between edges."""
    print("SoftwareSerial")
    eng = SimulatorEngine()
    eng.replace_circuit([], [((MCU, ("uno-2", 1)), (MCU, 10)), ((MCU, ("uno-2", 0)), (MCU, 11)), ((MCU, 3), (MCU, ("uno-2", 3)))],
                        board_keys={MCU: "uno", "uno-2": "uno"})
    toggle = "sbi 0x0A, 3\nsbi 0x0B, 3\nagain:\nsbi 0x09, 3\nldi r24, 60\nwait:\ndec r24\nbrne wait\nrjmp again"
    for uid, source in ((MCU, toggle), ("uno-2", "spin:\nrjmp spin")):
        eng._build_machine(eng.unos[uid], AvrAssembler().assemble_to_bytes(source, 32768))
        eng.unos[uid].started = True
    eng.running = True
    width, seen, edges, heard = 16_000_000 / 9600, [], [], []
    eng.on("line_byte", lambda **byte: heard.append(byte))
    machine, other = eng.unos[MCU].machine, eng.unos["uno-2"].machine
    watch = lambda target, pin, log, real: lambda number, level: (
        log.append((target.cpu.cycles, level)) if number == pin else None, real(number, level))[1]
    machine.set_external_input = watch(machine, 10, seen, machine.set_external_input)
    other.set_external_input = watch(other, 3, edges, other.set_external_input)
    eng.run_slice(8192)
    eng.set_serial_lines({("uno-2", 1): MCU}, {("uno-2", 0): (("uno-2", 0), 9600, (10, 11))})
    seen.clear()
    eng.send_line(("uno-2", 1), b"U", 9600)  # every bit of a U differs from the one before
    eng.run_slice(int(width * 12))
    gaps = [round((b - a) / width, 2) for (a, _), (b, _) in zip(seen, seen[1:])]
    check("a hardware port's byte reaches the plain pin with the right bits",
          len(gaps) == 9 and all(abs(gap - 1) < .05 for gap in gaps) and not seen[0][1], f"{gaps} {seen}")
    check("and its wire is free afterwards", not eng.hub.sending)
    gaps = {b - a for (a, _), (b, _) in zip(edges[2:], edges[3:])}  # the processor looks for events every 16 instructions
    check("another Uno's edges keep their time", len(edges) > 20 and max(gaps) - min(gaps) <= 100, f"{len(edges)} {gaps}")

    for level in (0, *(ord("k") >> bit & 1 for bit in range(8)), 1):
        eng.hub.mcu_update(11, mode="out", level=level)
        eng.run_slice(round(width))
    eng.run_slice(round(width * 2))
    check("what a plain pin sends reaches the hardware port", heard == [{"byte": ord("k"), "board_id": "uno-2", "uart": 0}], f"{heard}")


def test_runaway_sketch():
    """An Uno that calls itself without end starts again, as a real one does, and the rest goes on."""
    print("runaway sketch")
    eng, restarts = make_engine("again:\nrcall again"), []
    eng.on("reset", lambda reason, board_id: restarts.append((board_id, reason)))
    eng.unos[MCU].started = eng.running = True
    done = eng.run_slice(160_000)
    check("the engine goes on", done >= 160_000 and eng.running, f"{done}")
    check("the board restarts", restarts and restarts[0][0] == MCU and "memory" in restarts[0][1], f"{restarts[:2]}")


def test_integrated_circuits():
    print("powered IC library")
    eng = SimulatorEngine()
    power = create_part("dc-supply", "supply")
    ground = ("supply", "GND")
    rail = ("supply", "V+")
    for part in (power, create_part("ic-74hc08", "and"), create_part("ic-74hc595", "shift"),
                 create_part("ic-txs0108e", "translator")):
        eng.add_part(part)
    # Before the wires: a clock or latch input that nothing drives picks up random edges.
    for pin in (2, 3, 5, 6, 7, 8):
        eng.hub.mcu_update(pin, mode="out", level=0)
    eng.set_wires([
        (ground, (MCU, "GND")),
        *((rail, (chip, "VCC")) for chip in ("and", "shift")),
        *((ground, (chip, "GND")) for chip in ("and", "shift", "translator")),
        ((MCU, "3V3"), ("translator", "VCC")), (rail, ("translator", "VCCB")),
        ((MCU, "3V3"), ("translator", "10")), (("translator", "1"), (MCU, 7)),
        ((MCU, 2), ("and", "1")), ((MCU, 3), ("and", "2")), (("and", "3"), (MCU, 4)),
        ((MCU, 5), ("shift", "14")), ((MCU, 6), ("shift", "11")), ((MCU, 8), ("shift", "12")),
        (ground, ("shift", "13")), (rail, ("shift", "10")), (("shift", "15"), (MCU, 9)),
    ])
    for first, second in ((0, 0), (1, 0), (0, 1), (1, 1)):
        eng.hub.mcu_update(2, level=first)
        eng.hub.mcu_update(3, level=second)
        check(f"74HC08 AND {first}/{second}", eng.hub.mcu_input_level(4) == first * second)
    eng.hub.mcu_update(5, level=1)
    eng.hub.mcu_update(6, level=1)
    check("74HC595 holds parallel output until latch", eng.hub.mcu_input_level(9) == 0)
    eng.hub.mcu_update(8, level=1)
    check("74HC595 latches a shifted bit", eng.hub.mcu_input_level(9) == 1)
    eng.hub.mcu_update(7, level=1)
    translator_net = eng.hub.nets[eng.hub.term_net[("translator", "20")]]
    check("TXS0108E drives its B side at VCCB", translator_net.level == 1 and translator_net.analog == 5)
    power.set_prop("enabled", False)
    check("DC supply output switch releases the ICs", eng.hub.mcu_input_floating(4)
          and eng.hub.mcu_input_floating(9) and translator_net.floating)


def test_board_power():
    print("USB and external board power")
    eng = make_engine("sbi 0x04, 5\nsbi 0x05, 5\nspin: rjmp spin")
    eng.configure_boards({MCU: "uno", "peer": "esp32s3"})
    eng.set_usb_power(())
    supply = create_part("dc-supply", "supply", {"voltage": 9.0})
    eng.add_part(supply)
    vin = (("supply", "V+"), (MCU, "VIN"))
    gnd = (("supply", "GND"), (MCU, "GND"))
    eng.set_wires([vin])
    check("VIN needs a return to the supply", not eng.start())
    eng.set_wires([vin, gnd, ((MCU, "GND"), (MCU, board_pin("peer", "GND"))),
                   ((MCU, "5V"), (MCU, board_pin("peer", "5V")))])
    check("Uno regulates VIN and powers a second board", eng.start() and
          eng.board_power[MCU].source == "VIN" and eng.board_power["peer"].volts == 5)
    eng.run_slice(20)
    check("powered Uno drives GPIO", eng.hub.mcu[13]["level"] == 1)
    for volts, ready in ((6.99, False), (7, True), (12, True), (12.01, True), (6.5, False)):
        eng.set_slider(supply.id, "voltage", volts)
        eng.run_slice(1)
        check(f"Uno VIN at {volts:g} V", eng.powered(MCU) == eng.powered("peer") == ready)
    check("board loses drive when power drops", not eng.running and eng.hub.mcu[13]["mode"] == "in")
    eng.add_part(create_part("resistor", "load", {"ohms": 10}))
    eng.set_wires([*eng.wires, (("supply", "V+"), ("load", "1")), (("supply", "GND"), ("load", "2"))])
    eng.set_slider(supply.id, "voltage", 9)
    eng.set_slider(supply.id, "current_limit", .5)
    eng.run_slice(1)
    check("VIN uses delivered voltage when the current limit engages",
          0 < supply.output_voltage < 5 and not eng.powered(MCU) and not eng.powered("peer"))
    check("VIN points to the current limit when the setpoint is valid",
          "current limit" in eng.board_power[MCU].issue)
    eng.set_slider(supply.id, "enabled", False)
    eng.run_slice(1)
    eng.set_usb_power((MCU,))
    check("USB powers Uno rails without driving VIN", eng.start() and eng.powered("peer")
          and eng.hub.nets[eng.hub.term_net[(MCU, "VIN")]].source is None)
    eng.set_usb_power(())
    check("derived rails cannot keep either board powered", not eng.powered(MCU) and not eng.powered("peer"))

    for key in ESP_BOARDS:
        eng = SimulatorEngine(usb_power=False)
        eng.replace_circuit([create_part("dc-supply", "supply")], [], board_key=key)
        supply = eng.part("supply")
        for pin, cases in (("5V", ((3.99, False), (4, True), (5.25, True), (5.26, True))),
                           ("3V3", ((2.99, False), (3, True), (3.6, True), (3.61, True)))):
            eng.set_wires([(("supply", "V+"), (MCU, pin)), gnd])
            for volts, ready in cases:
                supply.set_prop("voltage", volts)
                eng.refresh_power()
                check(f"{key} {pin} at {volts:g} V", eng.powered(MCU) == ready)
                alternate = "3V3" if pin == "5V" else "5V"
                assert eng.hub.mcu[alternate]["mode"] == ("out" if ready and pin == "5V" else "in")
        supply.set_prop("voltage", 3.3)
        eng.set_usb_power((MCU,))
        check(f"{key} runs on beside its 3.3 V supply when USB is plugged in, which adds the 5 V", eng.powered(MCU) and
              eng.hub.mcu["5V"]["mode"] == "out" and eng.hub.mcu["3V3"]["mode"] == "in")
        eng.set_usb_power(())
        check(f"{key} stays on when USB is unplugged again", eng.board_power[MCU].source == "3V3" and eng.powered(MCU))
        eng.add_part(create_part("dc-supply", "other", {"voltage": 5}))
        eng.set_wires([*eng.wires, (("other", "V+"), (MCU, "5V")), (("other", "GND"), (MCU, "GND"))])
        check(f"{key} detects two supplies", not eng.powered(MCU) and bool(eng.board_power[MCU].issue))


def test_board_load_meter():
    print("Power draw through the Uno regulator")
    eng = SimulatorEngine(usb_power=False)
    supply = create_part("dc-supply", "supply", {"voltage": 9})
    servo = create_part("servo", "servo")
    motor = create_part("servo-360", "motor")
    vin = [(("supply", "V+"), (MCU, "VIN")), (("supply", "GND"), (MCU, "GND"))]
    eng.replace_circuit([supply, servo, motor], vin)
    no_servos = supply.state()["amps"]
    check("an externally powered Uno draws a small current", eng.powered(MCU) and 0 < no_servos < .1)
    wires = list(vin)
    for pid in ("servo", "motor"):
        wires.extend([((pid, "VCC"), (MCU, "5V")), ((pid, "GND"), (MCU, "GND"))])
    eng.set_wires(wires)
    state = supply.state()
    check("the two servos draw through the Uno's 5 V rail",
          servo.powered and motor.powered and no_servos < state["amps"] < .6)
    supply.set_prop("voltage", 10)
    eng.refresh_power()
    higher = supply.state()
    check("raising the voltage increases the load readings automatically", higher["volts"] == 10
          and higher["amps"] > state["amps"] and higher["watts"] > state["watts"]
          and isclose(higher["watts"], higher["volts"] * higher["amps"]))
    supply.set_prop("current_limit", .04)
    eng.refresh_power()
    check("a current limit can brown out the board and its downstream servos",
          supply.mode == "CC" and isclose(supply.amps, .04) and supply.output_voltage < 7
          and not eng.powered(MCU) and not servo.powered and not motor.powered)
    supply.set_prop("current_limit", 1)
    eng.refresh_power()
    check("releasing the current limit restores the board and servo power",
          eng.powered(MCU) and servo.powered and motor.powered and isclose(supply.amps, higher["amps"]))
    supply.set_prop("power_limit", .4)
    eng.refresh_power()
    check("the power limit reduces the output as the load rises",
          supply.mode == "CP" and isclose(supply.state()["watts"], .4) and eng.powered(MCU))
    supply.set_prop("voltage", 5)
    eng.set_usb_power((MCU,))
    check("USB powers the servo circuit independently of the unselected VIN supply",
          eng.board_power[MCU].source == "USB" and servo.powered and supply.amps == 0)

    eng.set_usb_power(())
    eng.add_part(create_part("resistor", "shared-r"))
    led = create_part("led", "shared-led")
    eng.add_part(led)
    wires[0] = (("supply", "V+"), (MCU, "5V"))
    eng.set_wires([*wires, (("supply", "V+"), ("shared-r", "1")),
                   (("shared-r", "2"), (led.id, "A")), ((led.id, "K"), ("supply", "GND"))])
    check("a shared 5 V supply powers the Uno, both servos, and the LED together",
          eng.board_power[MCU].source == "5V" and servo.powered and motor.powered and led.brightness > 0
          and supply.amps > state["amps"])
    check("the Uno takes 5 V from the supply and generates 3.3 V",
          eng.hub.mcu["5V"]["mode"] == "in" and eng.hub.pin_voltage("5V") == 5
          and eng.hub.pin_voltage("3V3") == 3.3)
    for volts, ready in ((3.99, False), (4, True), (5.25, True), (5.26, True), (5, True)):
        supply.set_prop("voltage", volts)
        eng.refresh_power()
        check(f"Uno direct 5 V input at {volts:g} V", eng.powered(MCU) == ready)
    eng.set_usb_power((MCU,))
    check("the Uno stays on its direct 5 V when USB is plugged in",
          eng.board_power[MCU].source == "5V" and servo.powered and not eng.board_power[MCU].issue)
    eng.set_usb_power(())
    check("and when USB is unplugged again", eng.board_power[MCU].source == "5V" and servo.powered)
    supply.set_prop("enabled", False)
    eng.refresh_power()
    check("turning off the 5 V supply powers down the whole shared circuit",
          not eng.powered(MCU) and not servo.powered and not motor.powered and led.brightness == 0)


def test_dc_supply_meter():
    print("DC supply meters and regulation")
    eng = SimulatorEngine(usb_power=False)
    supply = create_part("dc-supply", "supply", {"voltage": 10})
    left = create_part("resistor", "r1", {"ohms": 10})
    right = create_part("resistor", "r2", {"ohms": 30})
    led = create_part("led", "led")
    eng.replace_circuit([supply, left, right, led], [], board_keys={})
    positive, ground = ("supply", "V+"), ("supply", "GND")

    def meter(mode, volts, amps, tolerance=1e-6):
        state = supply.state()
        return state["mode"] == mode and all(isclose(state[key], value, abs_tol=tolerance) for key, value in
                (("volts", volts), ("amps", amps), ("watts", volts * amps)))

    check("open circuit reads voltage with zero current and power", meter("CV", 10, 0))
    first = (positive, ("r1", "1"))
    eng.set_wires([first, (("r1", "2"), ("r2", "1")), (("r2", "2"), ground)])
    check("series resistors draw one current", meter("CV", 10, .25))
    direct = [first, (("r1", "2"), ground)]
    eng.set_wires([*direct, (positive, ("r2", "1")), (("r2", "2"), ground)])
    check("parallel resistors add their current", meter("CV", 10, 1 + 1 / 3))
    eng.set_wires(direct)
    supply.set_prop("current_limit", .25)
    check("current limit lowers both the meter and driven voltage", meter("CC", 2.5, .25)
          and supply.pin_drive("V+") == (1, 2.5))
    supply.set_prop("current_limit", 20)
    supply.set_prop("power_limit", 4)
    check("power limit sets the expected output operating point", meter("CP", 40 ** .5, .4 ** .5))
    left.set_prop("ohms", 100)
    check("an edited resistance updates the meter immediately", meter("CV", 10, .1))
    eng.set_wires([first, (("r1", "2"), ("led", "A")), (("led", "K"), ground)])
    check("forward LED adds its drop to a series load", meter("CV", 10, (10 - 2.4) / 100, 5e-3))
    supply.set_prop("current_limit", .01)
    check("current limit regulates a nonlinear LED load", meter("CC", 1.967 + 100 * .01, .01, 5e-3))
    eng.set_wires([first, (("r1", "2"), ("led", "K")), (("led", "A"), ground)])
    check("reverse LED branch draws no modeled current", meter("CV", 10, 0))
    supply.set_prop("current_limit", .1)
    eng.set_wires([(positive, ground)])
    check("a direct short reaches the current limit at zero volts", meter("CC", 0, .1))
    supply.set_prop("enabled", False)
    check("switching off releases the output and retains the setting", meter("", 0, 0)
          and supply.pin_drive("V+") == (None, None) and supply.props["voltage"] == 10)


def test_passive_stress():
    print("Electrical stress and passive failures")
    eng = SimulatorEngine(usb_power=False)
    supply = create_part("dc-supply", "psu")
    led = create_part("led", "led")
    resistor = create_part("resistor", "r")
    positive, ground = ("psu", "V+"), ("psu", "GND")
    series = [(positive, ("r", "1")), (("r", "2"), ("led", "A")), (("led", "K"), ground)]
    eng.replace_circuit([supply, led, resistor], series, board_keys={})
    eng.advance_stress(6)
    check("5 V at a 20 A limit draws only the series LED current",
          not eng.stress_alerts and not led.broken and isclose(supply.amps, .01364, rel_tol=.01))
    supply.set_prop("voltage", 7)
    eng.advance_stress(.1)
    check("a near-rated LED shows a warning", eng.stress_alerts["led"][0] == "Overcurrent" and not led.broken)
    check("but no label on the map before it burns", "led" in eng.alerts and not eng.map_alerts)
    supply.set_prop("voltage", 5)
    eng.advance_stress(.1)
    check("lowering the voltage clears the warning", not eng.stress_alerts)

    # 5 V across 25 Ω is 1 W, which burns a usual resistor and leaves a larger one alone.
    burner = SimulatorEngine(usb_power=False)
    small, large = (create_part("resistor", name, {"ohms": 25, "watts": watts}) for name, watts in (("r", .25), ("w", 4.0)))
    burner.replace_circuit([create_part("dc-supply", "psu"), small, large],
                           [end for name in "rw" for end in ((positive, (name, "1")), ((name, "2"), ground))], board_keys={})
    burner.advance_stress(6)
    check("a resistor stands the watts that it is rated for", small.broken and not large.broken and large.spec() == "25 Ω, 4 W")
    check("an unknown rating becomes the usual one", create_part("resistor", "x", {"watts": "much"}).props["watts"] == .25)

    eng.set_wires([(positive, ("led", "A")), (("led", "K"), ground)])
    supply.set_prop("current_limit", .01)
    eng.advance_stress(6)
    check("a low current limit protects a directly connected LED", not led.broken and not eng.stress_alerts)
    supply.set_prop("current_limit", 20)
    eng.advance_stress(.1)
    check("the warning appears before LED burnout", "led" in eng.stress_alerts and not led.broken)
    check("and a burning LED has its label on the map", eng.map_alerts["led"][0] == "Burning · Overcurrent")
    eng.advance_stress(1)
    check("a burned LED opens the circuit", led.broken and supply.amps == 0)
    eng.set_wires(series)
    eng.reset()
    check("simulation reset repairs the LED", not led.broken and not eng.stress_alerts and supply.amps > 0)

    eng.set_wires([(positive, ("r", "1")), (("r", "2"), ground)])
    resistor.set_prop("ohms", 100)
    check("a resistor near its rating keeps conducting", isclose(supply.amps, .05))
    eng.advance_stress(6)
    check("resistor heat uses delivered power", eng.stress_alerts["r"][0] == "Overheating" and not resistor.broken)
    eng.set_wires(series)
    resistor.set_prop("ohms", 1000)
    supply.set_prop("voltage", 30)
    eng.advance_stress(2)
    check("an overheated series resistor opens the LED circuit",
          resistor.broken and not led.broken and led.brightness == 0 and supply.amps == 0)
    supply.set_prop("voltage", 12)
    eng.set_wires([(positive, ("r", "1")), (("r", "2"), ("led", "K")), (("led", "A"), ground)])
    eng.reset()
    eng.advance_stress(.1)
    check("reverse voltage stresses the LED even with a series resistor", eng.stress_alerts["led"][0].endswith("Reverse voltage"))
    eng.advance_stress(2)
    check("sustained reverse bias damages the LED", led.broken and not resistor.broken)


def test_supply_stress():
    print("Board and module overvoltage")
    eng = SimulatorEngine(usb_power=False)
    positive, ground = ("psu", "V+"), ("psu", "GND")
    for key in ("uno", *ESP_BOARDS):
        pin, volts = ("VIN", 9) if key == "uno" else ("3V3", 3.3)
        supply = create_part("dc-supply", "psu", {"voltage": 5})
        eng.replace_circuit([supply], [(positive, (MCU, pin))], board_key=key)
        eng.advance_stress(6)
        check(f"{key} needs a return path for electrical stress", not eng.stress_alerts)
        eng.set_wires([(positive, (MCU, pin)), (ground, (MCU, "GND"))])
        if key == "uno":
            eng.advance_stress(6)
            check("5 V at Uno VIN is undervoltage only", not eng.stress_alerts and not eng.powered(MCU))
            supply.set_prop("voltage", 15)
            eng.refresh_power()
            eng.advance_stress(6)
            check("Uno warns at 15 V VIN", eng.stress_alerts[MCU][0] == "Overvoltage" and not eng.damaged_boards)
            supply.set_prop("voltage", 25)
        eng.refresh_power()
        eng.advance_stress(.1)
        check(f"{key} keeps running with a burning warning before it breaks",
              eng.stress_alerts[MCU][0] == "Burning · Overvoltage" and eng.powered(MCU)
              and "can break the board" in eng.board_power[MCU].describe(key))
        eng.advance_stress(6)
        supply.set_prop("voltage", volts)
        eng.refresh_power()
        check(f"{key} damage latches after correcting the supply", MCU in eng.damaged_boards and not eng.powered(MCU))
        eng.reset()
        check(f"{key} restarts on a valid supply after reset", eng.powered(MCU) and not eng.stress_alerts)

    eng.replace_circuit([], [((MCU, "5V"), (MCU, board_pin("peer", 4))),
                             ((MCU, "GND"), (MCU, board_pin("peer", "GND")))],
                        board_keys={MCU: "uno", "peer": "esp32s3"})
    eng.set_usb_power((MCU, "peer"))
    eng.advance_stress(.1)
    check("shared-ground 5 V drive warns at an ESP32 GPIO",
          "GPIO4" in eng.stress_alerts["peer"][1] and eng.powered("peer"))
    eng.advance_stress(6)
    check("GPIO overvoltage disables only the receiving board", eng.powered(MCU) and not eng.powered("peer"))
    eng.set_usb_power(())

    supply = create_part("dc-supply", "psu", {"voltage": 9})
    servo = create_part("servo-360", "servo")
    gate = create_part("ic-74hc00", "gate")
    parts = servo, gate
    wiring = [(terminal, (part.id, pin)) for part in parts
              for terminal, pin in ((positive, "VCC"), (ground, "GND"))]
    wiring += [(ground, ("gate", pin)) for pin in ("1", "2")]
    eng.replace_circuit([supply, *parts], wiring, board_keys={})
    eng.advance_stress(.1)
    check("powered devices keep working and warn while they burn",
          all(eng.stress_alerts[p.id][0] == "Burning · Overvoltage" for p in parts)
          and servo.powered and gate.pin_drive("3") == (1, 7))
    eng.advance_stress(6)
    supply.set_prop("voltage", 5)
    eng.refresh_power()
    check("damaged modules stay disabled after voltage correction",
          all(p.broken for p in parts) and not servo.powered and gate.pin_drive("3") == (None, None))
    eng.reset()
    check("simulation reset restores module operation",
          not any(p.broken for p in parts) and servo.powered and gate.pin_drive("3") == (1, 5))


def test_damage_isolation():
    print("Damage stays with the part that failed")
    eng = make_engine("sbi 0x04, 5\nsbi 0x05, 5\nspin: rjmp spin")
    eng.set_usb_power(())
    positive, ground = ("psu", "V+"), ("psu", "GND")
    supply = create_part("dc-supply", "psu", {"voltage": 24})
    bench, led = create_part("dc-supply", "bench"), create_part("led", "led")
    resistor, servo = create_part("resistor", "r"), create_part("servo-360", "servo")
    parts = [supply, bench, led, resistor, servo]
    wires = [(positive, (MCU, "VIN")), (ground, (MCU, "GND")), (("bench", "GND"), (MCU, "GND")),
             (("bench", "V+"), ("servo", "VCC")), (("bench", "GND"), ("servo", "GND")),
             (("bench", "V+"), ("r", "1")), (("r", "2"), ("led", "A")), (("led", "K"), ("bench", "GND"))]
    eng.replace_circuit(parts, wires, keep_firmware=True, board_keys={MCU: "uno"})
    check("an overvolted Uno runs its sketch until it burns out", eng.start())
    for _ in range(40):
        eng.run_slice(160_000, track_stress=False)
        eng.advance_stress(.2)
    check("only the overvolted Uno breaks", eng.damaged_boards == {MCU} and not eng.running
          and not any(part.broken for part in parts) and servo.powered and led.brightness > 0)
    before = eng.cpu_cycles()
    eng.run_idle(.5)
    check("the rest of the circuit keeps time after the Uno burns out", eng.cpu_cycles() - before == 8_000_000)
    supply.set_prop("voltage", 9)
    eng.refresh_power()
    eng.advance_stress(20)
    check("a lower voltage leaves the Uno broken", not eng.start() and eng.damaged_boards == {MCU})
    eng.reset()
    check("reset replaces the Uno and its sketch runs again", eng.start())
    eng.run_slice(20)
    check("the repaired Uno drives GPIO", eng.hub.mcu[13]["level"] == 1)

    for kind, volts, survives in (("buzzer-active", 5, True), ("buzzer-active", 40, False), ("buzzer", 5, True)):
        supply = create_part("dc-supply", "psu", {"voltage": volts})
        part = create_part(kind, "part")
        eng.replace_circuit([supply, part], [(positive, ("part", "S")), (ground, ("part", "GND"))], board_keys={})
        eng.advance_stress(6)
        check(f"{kind} at {volts} V", part.broken != survives and part.state()["active"] == (survives and part.TONE > 0))
    supply, button = create_part("dc-supply", "psu"), create_part("button", "part")
    eng.replace_circuit([supply, button], [(positive, ("part", "P"))], board_keys={})
    eng.advance_stress(6)
    check("an open button survives on a supply", not button.broken)
    button.set_pressed(True)
    eng.advance_stress(6)
    check("a button that shorts a supply burns open", button.broken
          and not eng.hub.nets[eng.hub.term_net[positive]].shorted)
    servo = create_part("servo", "servo")
    supply, signal = create_part("dc-supply", "psu"), create_part("dc-supply", "signal", {"voltage": 12})
    eng.replace_circuit([supply, signal, servo],
                        [(positive, ("servo", "VCC")), (ground, ("servo", "GND")), (("signal", "GND"), ground),
                         (("signal", "V+"), ("servo", "SIG"))], board_keys={})
    eng.advance_stress(6)
    check("overvoltage on a signal lead breaks the module", servo.broken)


def test_usb_undervolt():
    print("USB power limit and undervolt")

    def usb_volts(eng, uid=MCU):
        return next(rail.volts for rail in eng.usb_rails if uid in rail.boards)

    def circuit(servos, *, kind="servo", key="uno", boards=None, supply=None, extra=(), wires=()):
        eng = SimulatorEngine()
        led_pin = 13 if key == "uno" else 27
        parts = [create_part(kind, f"s{index}") for index in range(servos)]
        parts += [create_part("led", "led"), create_part("resistor", "r"), *extra]
        links = [((MCU, led_pin), ("r", "1")), (("r", "2"), ("led", "A")), (("led", "K"), (MCU, "GND")), *wires]
        source = (MCU, "5V")
        if supply is not None:
            parts.append(create_part("dc-supply", "psu", supply))
            links.append((("psu", "GND"), (MCU, "GND")))
            source = ("psu", "V+")
        for index in range(servos):
            links += [((f"s{index}", "SIG"), (MCU, 2 + index if key == "uno" else 16 + index)),
                      ((f"s{index}", "VCC"), source), ((f"s{index}", "GND"), (MCU, "GND"))]
        eng.replace_circuit(parts, links, board_keys=boards or {MCU: key})
        eng.hub.mcu_update(led_pin, mode="out", level=1)
        return eng

    def advance(eng, seconds):
        """Move the circuit on without a program, which also covers boards that normally run in QEMU."""
        before = eng.cpu_cycles()
        eng._esp_cycles = before + round(seconds * eng.freq)
        eng._tick_parts(before)

    def swing(eng, servos, us, seconds=.4, first=2):
        """Command every servo at once, and note the extremes on the way."""
        for index in range(servos):
            eng.hub.mcu_update(first + index, mode="out", duty=us / 20_000, freq=50)
        low = {"volts": 5.0, "light": 1.0, "supply": 0.0, "supply_volts": 5.0}
        for _ in range(round(seconds / .002)):
            advance(eng, .002)
            low["volts"] = min(low["volts"], usb_volts(eng))
            low["light"] = min(low["light"], eng.part("led").brightness)
            if (psu := eng.part("psu")) is not None:
                low["supply"] = max(low["supply"], psu.amps)
                low["supply_volts"] = min(low["supply_volts"], psu.output_voltage)
        return low

    eng = circuit(1, key="esp32")
    low = swing(eng, 1, 2400, first=16)
    check("one LED and one servo stay within an ESP32's USB power", low["volts"] == 5 and low["light"] == 1
          and eng.part("s0").angle == 180 and not eng.undervolt and eng.powered(MCU)
          and eng.usb_reading(MCU).endswith("A of 2 A"), low)
    eng = circuit(1)
    low = swing(eng, 1, 2400, .02)
    warned = bool(eng.undervolt)
    low = {**swing(eng, 1, 2400), **low}
    check("one servo starting on an Uno costs a little voltage and raises no warning", 4.5 < low["volts"] < 4.75
          and .85 < low["light"] < .95 and eng.part("s0").angle == 180 and not warned and not eng.undervolt
          and usb_volts(eng) == 5 and eng.usb_reading(MCU).endswith("A of 0.5 A"), low)
    check("the reading counts the board, the LED and the resting servo", .05 < eng.usb_rails[0].demand(5.0) < .08)
    check("a moving servo draws its running current, and more as it starts",
          .1 < eng.part("s0")._run_amps(5) < .11 and .7 < 5 / eng.part("s0").STALL_OHMS < .73)

    eng = circuit(2)
    low = swing(eng, 2, 2400)
    check("two servos starting together on an Uno pull the rail down and dim the LED",
          2.7 < low["volts"] < 3.6 and .2 < low["light"] < .6 and eng.powered(MCU), low)
    check("the circuit recovers once they are up to speed", usb_volts(eng) == 5 and eng.part("led").brightness == 1
          and all(eng.part(f"s{index}").powered for index in range(2)))
    title, detail, broken = eng.alerts[MCU]
    check("the warning names the overload and points to an external supply", "Undervolt" in title and not broken
          and "1.5 A" in detail and "0.5 A, or 1 A for a moment" in detail and "DC power supply" in detail, detail)
    for _ in range(1000):
        advance(eng, .002)
    check("the warning clears by itself and nothing is damaged", not eng.undervolt and not eng.stress_alerts
          and eng.part("s0").angle == 180)

    low = swing(eng := circuit(4, supply={"voltage": 5.0}), 4, 2400)
    check("a separate supply with a shared ground carries the servos", low["volts"] == 5 and low["light"] == 1
          and low["supply"] > 2.5 and eng.part("s3").angle == 180 and not eng.undervolt, low)
    low = swing(eng := circuit(4, supply={"voltage": 5.0, "current_limit": 2.0}), 4, 2400)
    check("a supply that is too small weakens the servos and leaves the board alone",
          low["supply_volts"] < 4 and low["volts"] == 5 and low["light"] == 1 and eng.powered(MCU), low)

    spin = make_engine("sbi 0x04, 5\nsbi 0x05, 5\nspin: rjmp spin")
    source = circuit(3)
    spin.replace_circuit([create_part(part.KIND, part.id, part.props) for part in source.parts.values()],
                         source.wires, keep_firmware=True)
    resets = []
    spin.on("brownout", lambda board_id: resets.append(board_id))
    spin.start()
    spin.run_slice(16_000)
    for index in range(3):
        spin.hub.mcu_update(2 + index, mode="out", duty=.12, freq=50)
    spin.run_slice(64_000)
    check("three servos starting together reset the Uno below 2.7 V", resets == [MCU] and not spin.powered(MCU)
          and not spin.running and spin.hub.mcu[13]["mode"] == "in" and "restarting" in spin.board_power[MCU].issue)
    check("the sagging rail still reaches the parts during the reset", 0 < spin.hub.nets[
        spin.hub.term_net[(MCU, "5V")]].rail_voltage < 2.7)
    for _ in range(100):
        spin.run_idle(.002)
    check("the Uno boots again once the supply holds", spin.powered(MCU) and spin.start())
    spin.run_slice(16_000)
    check("the sketch starts over", spin.hub.mcu[13]["level"] == 1 and "restarted" in spin.undervolt[MCU][1])
    spin.reset()
    check("Reset clears the warning", not spin.alerts and spin.usb_rails[0].volts == 5)

    for servos, ready in ((3, True), (4, False)):
        eng = circuit(servos, key="esp32")
        low = swing(eng, servos, 2400, .01, first=16)
        # The board feeds its pins from 3.3 V, so its LED holds until the regulator runs out of headroom.
        check(f"an ESP32 with {servos} servos {'keeps running' if ready else 'browns out near 3.5 V'}",
              eng.powered(MCU) == ready and (low["light"] == 1) == ready, low)

    across = [(("load", "1"), (MCU, "5V")), (("load", "2"), (MCU, "GND"))]
    eng = circuit(1, kind="servo-360", key="esp32", extra=[create_part("resistor", "load", {"ohms": 2.55})], wires=across)
    swing(eng, 1, 700, first=16)
    eng.part("load").set_prop("ohms", 2.2)  # heavier once the motor runs, since its start would reset the board
    advance(eng, .1)
    volts, motor = usb_volts(eng), eng.part("s0").state()
    check("a steady overload keeps the voltage down", 3.5 < volts < 4.2 and eng.undervolt, volts)
    check("a weak 360° servo turns slower", motor["powered"] and motor["weak"] and 50 < motor["rpm"] < 85, motor)
    eng.part("load").set_prop("ohms", 1000)
    advance(eng, .02)
    check("removing the load restores full power", usb_volts(eng) == 5 and eng.part("s0").state()["rpm"] > 99.9,
          (usb_volts(eng), eng.part("s0").state()))
    eng = circuit(0, extra=[create_part("resistor", "load", {"ohms": 4}), create_part("pot", "pot")], wires=[
        *across, (("pot", "W"), (MCU, 14)), (("pot", "VCC"), (MCU, "5V")), (("pot", "GND"), (MCU, "GND"))])
    swing(eng, 0, 0)
    check("a steady overload on an Uno dims its LED", 3.5 < usb_volts(eng) < 4.2 and .4 < eng.part("led").brightness < .8,
          usb_volts(eng))
    check("the ADC follows its sagging reference", isclose(eng.hub.pin_voltage(14) / eng._uno_volts(MCU), .5, abs_tol=1e-6))

    def until(eng, done):
        seconds = 0.0
        while not done() and seconds < 30:
            advance(eng, .02)
            seconds += .02
        return seconds

    eng = circuit(1, extra=[load := create_part("resistor", "load", {"ohms": 5})], wires=across)
    fuse = eng.usb_rails[0].fuses[MCU]
    heating = until(eng, lambda: fuse.tripped)
    advance(eng, .02)
    check("the Uno's USB fuse cuts a lasting overload after some seconds", 5 < heating < 20 and not eng.powered(MCU)
          and usb_volts(eng) == 0 and "fuse got hot" in eng.undervolt[MCU][1], heating)
    load.set_prop("ohms", 1000)
    cooling = until(eng, lambda: eng.powered(MCU))
    check("the fuse cools and the Uno starts again", 3 < cooling < 10 and usb_volts(eng) == 5
          and not eng.stress_alerts, cooling)
    eng = circuit(1, extra=[create_part("resistor", "load", {"ohms": 13})], wires=across)
    check("the fuse carries .5 A without end", until(eng, lambda: eng.usb_rails[0].fuses[MCU].tripped) >= 30
          and not eng.undervolt, eng.usb_reading(MCU))

    joined = [((MCU, "GND"), (MCU, board_pin("peer", "GND")))]
    pair = {MCU: "uno", "peer": "esp32"}
    eng = circuit(4, boards=pair, wires=joined)
    check("each board has its own USB supply", len(eng.usb_rails) == 2)
    low = swing(eng, 4, 2400, .05)
    check("an overload on one board leaves the other one alone", low["volts"] < 4 and MCU in eng.undervolt
          and "peer" not in eng.undervolt and usb_volts(eng, "peer") == 5)
    eng = circuit(4, boards=pair, wires=[*joined, ((MCU, "5V"), (MCU, board_pin("peer", "5V")))])
    low = swing(eng, 4, 2400, .05)
    check("joined 5 V headers add up their USB supplies", len(eng.usb_rails) == 1 and 4.4 < low["volts"] < 4.75
          and eng.powered(MCU) and eng.powered("peer") and eng.usb_reading(MCU).endswith("A of 2.5 A"), low)
    eng.set_usb_power((MCU,))
    low = swing(eng, 4, 544, .05)
    check("a board fed through another one browns out with it", low["volts"] < 2.7 and not eng.powered(MCU)
          and not eng.powered("peer") and "peer" in eng.browned_out, low)
    eng.set_usb_power(())
    check("unplugging USB leaves no reading or warning", not eng.usb_rails and not eng.undervolt and not eng._sag
          and not eng.browned_out)


def test_solutions_are_kept():
    """A fade and an unchanged pin must not solve the circuit again, and the numbers must stay those of a fresh one."""
    print("kept circuit solutions")

    def fade(duties):
        eng = SimulatorEngine()
        led = create_part("led", "led", {})
        eng.replace_circuit([led, create_part("resistor", "r", {"ohms": 220})],
                            [((MCU, 9), ("r", "1")), (("r", "2"), ("led", "A")), (("led", "K"), (MCU, "GND1"))])
        eng.set_live(True)
        eng.set_usb_power((MCU,))
        eng.usb_rails = ()  # its voltage follows the load, which is not what this looks at
        seen, solves = {}, []
        at_once = Equations.at_once
        with patch.object(Equations, "at_once", lambda *given: solves.append(1) or at_once(*given)):
            for duty in duties:
                eng.hub.mcu_update(9, mode="out", level=1, duty=duty, freq=490)
                seen[duty] = [flow for branch in eng.hub.part_branches["led"] for flow in branch.flows]
        return seen, len(solves), eng

    duties = [step / 64 for step in range(1, 64)]
    seen, solves, eng = fade(duties)
    check("a fade solves its circuit for on and off only", solves <= 4, solves)
    check("every brightness has the currents of a fresh circuit",
          all(seen[duty] == fade([duty])[0][duty] for duty in duties[::9]) and seen[duties[0]] != seen[duties[-1]])
    with patch.object(eng.hub, "recompute") as recompute:
        eng.hub.mcu_update(9, mode="out", level=1, duty=duties[-1], freq=490)
        check("a pin that keeps its state costs nothing", not recompute.called)
        eng.hub.mcu_update(9, mode="out", level=0)
        check("a pin that changes is worked out", recompute.called)


def test_engine_leaves_room_for_the_window():
    """A circuit that is too heavy for real time must not keep Python's lock from the window."""
    print("engine thread behind real time")
    eng = make_engine("sbi 0x04, 5\nloop:\nsbi 0x05, 5\ncbi 0x05, 5\nrjmp loop")
    eng.set_usb_power((MCU,))
    eng.start()
    rests, sleep = [], time.sleep

    def recorded(seconds):
        if seconds > 0 and threading.current_thread().name == "sim-engine":
            rests.append(time.monotonic())
        sleep(seconds)

    worker = EngineThread(eng, speed=64)
    with patch("time.sleep", recorded):
        worker.start()
        sleep(1.5)  # a slow processor needs .4 for the first slice alone
        cycles = eng.cpu_cycles()
        worker.stop()
    gaps = sorted(later - earlier for earlier, later in zip(rests, rests[1:]))
    check("the circuit is really behind", 0 < cycles < 64 * 1.5 * eng.freq)
    check("it still rests again and again", len(gaps) > 15 and gaps[len(gaps) // 2] < 10 * EngineThread.WORK,
          f"{len(gaps)} rests")


def test_diodes():
    """Each kind loses its own voltage forward, and only the Zener and TVS diode conduct backward."""
    print("diodes")
    eng = SimulatorEngine()

    def amps(kind, forward, **props):
        supply = create_part("dc-supply", "psu", {"voltage": 12})
        first, second = ("A", "K") if forward else ("K", "A")
        eng.replace_circuit([supply, create_part("resistor", "r", {"ohms": 1000}), create_part(kind, "d", props)],
                            [(("psu", "V+"), ("r", "1")), (("r", "2"), ("d", first)), (("d", second), ("psu", "GND"))],
                            board_keys={})
        eng.advance_stress(.1)
        return supply.amps

    for kind, volts in (("diode", .67), ("diode-signal", .7), ("diode-schottky", .21), ("diode-zener", .74)):
        now = amps(kind, True)
        check(f"{kind} loses {volts} V forward", isclose(now, (12 - volts) / 1000, rel_tol=.01), f"{now}")
        if kind != "diode-zener":
            check(f"{kind} blocks backward", amps(kind, False) < (5e-5 if kind == "diode-schottky" else 1e-7))
    for kind in ("diode-zener", "diode-tvs"):
        for volts in (5.1, 9.0):  # a little less than at a quarter of a watt, where a Zener diode has the voltage in its name
            now = amps(kind, False, voltage=volts)
            check(f"{kind} holds {volts} V backward", isclose(now, (12 - volts) / 1000, rel_tol=.05), f"{now}")
        check(f"{kind} rests below its voltage", amps(kind, False, voltage=15.0) < 1e-5)
    check("a TVS diode works in both directions", isclose(amps("diode-tvs", True), (12 - 6.8) / 1000, rel_tol=.03))


def test_button_hold():
    """A held button stays down without a finger, and only a push, another right click or Stop lets it up."""
    print("button hold")
    eng = SimulatorEngine()
    button = create_part("button", "b")
    eng.add_part(button)

    def do(act, down):
        act("b", down)
        eng.run_slice(1)

    do(eng.hold, True)
    check("hold keeps it down", button.is_down and button.held)
    do(eng.hold, False)
    check("a second right click lets it up", not button.is_down and not button.held)
    do(eng.hold, True)
    do(eng.press, True)
    do(eng.press, False)
    check("a push takes over a held button", not button.is_down and not button.held)


def test_serial_rates():
    """Every rate of the monitor carries text at the same rate, and garbles it at any other."""
    print("serial rates")
    text = b"Hello, MCU 0123456789\r\n"
    check("the same rate delivers every byte", all(received(text, rate, rate) == text for rate in MONITOR_BAUD_RATES))
    check("a clock divider's small error is harmless", received(text, 117647, 115200) == text)
    wrong = [(a, b) for a in MONITOR_BAUD_RATES for b in MONITOR_BAUD_RATES if a != b and received(text, a, b) == text]
    check("another rate never reads the text", all(abs(a / b - 1) < .03 for a, b in wrong), f"{wrong}")
    check("slower reading joins bytes and faster reading splits them",
          len(received(text, 115200, 9600)) < len(text) < len(received(text, 9600, 115200)))


def main() -> int:
    tests = [
        test_diodes, test_button_hold, test_serial_rates,
        test_button_led_loopback, test_pot_adc, test_led_pwm, test_led_burnout, test_reset_header,
        test_3v3_rail, test_reset_button,
        test_servo_pulse, test_continuous_servo, test_component_supply_rails, test_hcsr04, test_dht22, test_oled_i2c,
        test_lcd_hd44780, test_serial_serial, test_uart_pins, test_software_serial, test_runaway_sketch, test_integrated_circuits, test_board_power,
        test_board_load_meter, test_dc_supply_meter, test_passive_stress, test_supply_stress,
        test_damage_isolation, test_usb_undervolt, test_solutions_are_kept, test_engine_leaves_room_for_the_window,
    ]
    for t in tests:
        try:
            t()
        except Exception as exc:
            global FAIL
            FAIL += 1
            import traceback
            traceback.print_exc()
            print(f"  FAIL  {t.__name__} raised {exc}")
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
