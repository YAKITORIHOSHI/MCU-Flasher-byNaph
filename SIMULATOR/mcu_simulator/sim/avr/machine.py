"""ATmega328P machine: CPU + peripherals + Arduino Uno board pin map."""

from __future__ import annotations

from .core import AVRCPU
from . import peripherals as p

FLASH_BYTES = 32768
SRAM_TOP = 0x8FF


class BoardPin:
    __slots__ = ("num", "name", "port", "bit", "alts")

    def __init__(self, num: int, name: str, port: p.PortConfig, bit: int, alts: str = ""):
        self.num = num
        self.name = name
        self.port = port
        self.bit = bit
        self.alts = alts

    @property
    def label(self) -> str:
        if self.num in PWM_PINS:
            return f"~{self.num}"
        return str(self.num) if self.num < 14 else self.name


# Arduino Uno R3 pin map
BOARD_PINS: dict[int, BoardPin] = {}


def _bp(num: int, name: str, port: p.PortConfig, bit: int, alts: str = "") -> BoardPin:
    pin = BoardPin(num, name, port, bit, alts)
    BOARD_PINS[num] = pin
    return pin


for _i in range(8):
    _bp(_i, f"D{_i}", p.PORT_D, _i)
for _i in range(6):
    _bp(8 + _i, f"D{8 + _i}", p.PORT_B, _i)
for _i in range(6):
    _bp(14 + _i, f"A{_i}", p.PORT_C, _i)

BOARD_PINS[13].alts = "SCK/LED"
BOARD_PINS[11].alts = "MOSI/OC2A"
BOARD_PINS[12].alts = "MISO"
BOARD_PINS[10].alts = "SS/OC1B"
BOARD_PINS[9].alts = "OC1A"
BOARD_PINS[6].alts = "OC0A"
BOARD_PINS[5].alts = "OC0B"
BOARD_PINS[3].alts = "INT1/OC2B"
BOARD_PINS[2].alts = "INT0"
BOARD_PINS[0].alts = "RX"
BOARD_PINS[1].alts = "TX"

PWM_PINS = {3, 5, 6, 9, 10, 11}
I2C_PINS = {"SDA": 18, "SCL": 19}  # A4/A5
for _name, _number in I2C_PINS.items():
    BOARD_PINS[_number].alts = _name
UNO_GROUND = "GND"
UNO_RESET = "RES"
UNO_VCC = "5V"
UNO_3V3 = "3V3"  # regulated 3.3 V rail on the power header
UNO_VIN = "VIN"
SPI_PINS = {"SS": 10, "MOSI": 11, "MISO": 12, "SCK": 13}


class ATmega328P:
    """Assembled ATmega328P with Arduino Uno pin mapping."""

    chip_name = "ATmega328P"
    board_name = "Arduino Uno R3"
    freq_hz = 16_000_000

    def __init__(self, flash_bytes: bytearray):
        self.cpu = AVRCPU(flash_bytes, sram_top=SRAM_TOP)
        cpu = self.cpu
        cpu.base_freq = self.freq_hz

        def int0_irq():
            return (p.VEC["INT0"], p.EIFR, 0x01, p.EIMSK, 0x01, False)

        self.port_b = p.AVRIOPort(cpu, p.PORT_B, [None] * 8)
        self.port_c = p.AVRIOPort(cpu, p.PORT_C, [None] * 8)
        int0 = {"address": p.VEC["INT0"], "flag_reg": p.EIFR, "flag_mask": 0x01,
                "en_reg": p.EIMSK, "en_mask": 0x01, "isc_reg": p.EICRA, "isc_offset": 0,
                "irq": int0_irq()}
        int1 = {"address": p.VEC["INT1"], "flag_reg": p.EIFR, "flag_mask": 0x02,
                "en_reg": p.EIMSK, "en_mask": 0x02, "isc_reg": p.EICRA, "isc_offset": 2,
                "irq": (p.VEC["INT1"], p.EIFR, 0x02, p.EIMSK, 0x02, False)}
        extd = [None, None, int0, int1, None, None, None, None]
        self.port_d = p.AVRIOPort(cpu, p.PORT_D, extd)
        self.ports = {p.PORT_B: self.port_b, p.PORT_C: self.port_c, p.PORT_D: self.port_d}

        # Config writes to EICRA/EIMSK must re-check low-level sources.
        cpu.write_hooks[p.EICRA] = self._write_eicra
        cpu.write_hooks[p.EIMSK] = self._write_eimsk

        self.timer0 = p.AVRTimer(
            cpu, number=0, bits=8, tccra=p.TCCR0A, tccrb=p.TCCR0B, tcnt=p.TCNT0,
            ocra=p.OCR0A, ocrb=p.OCR0B, icr=0, tifr=p.TIFR0, timsk=p.TIMSK0,
            dividers=p.TIMER0_DIV,
            vec={"compa": p.VEC["TIMER0_COMPA"], "compb": p.VEC["TIMER0_COMPB"],
                 "ovf": p.VEC["TIMER0_OVF"]},
            pin_a=(p.PORT_D, 6), pin_b=(p.PORT_D, 5), ports=self.ports)
        self.timer1 = p.AVRTimer(
            cpu, number=1, bits=16, tccra=p.TCCR1A, tccrb=p.TCCR1B, tcnt=p.TCNT1L,
            ocra=p.OCR1AL, ocrb=p.OCR1BL, icr=p.ICR1L, tifr=p.TIFR1, timsk=p.TIMSK1,
            dividers=p.TIMER0_DIV,
            vec={"compa": p.VEC["TIMER1_COMPA"], "compb": p.VEC["TIMER1_COMPB"],
                 "ovf": p.VEC["TIMER1_OVF"]},
            pin_a=(p.PORT_B, 1), pin_b=(p.PORT_B, 2), ports=self.ports)
        self.timer2 = p.AVRTimer(
            cpu, number=2, bits=8, tccra=p.TCCR2A, tccrb=p.TCCR2B, tcnt=p.TCNT2,
            ocra=p.OCR2A, ocrb=p.OCR2B, icr=0, tifr=p.TIFR2, timsk=p.TIMSK2,
            dividers=p.TIMER2_DIV,
            vec={"compa": p.VEC["TIMER2_COMPA"], "compb": p.VEC["TIMER2_COMPB"],
                 "ovf": p.VEC["TIMER2_OVF"]},
            pin_a=(p.PORT_B, 3), pin_b=(p.PORT_D, 3), ports=self.ports)
        self.timers = [self.timer0, self.timer1, self.timer2]
        for t in self.timers:
            t.base_freq = self.freq_hz

        self.usart = p.AVRUSART(cpu, self.freq_hz)
        self.adc = p.AVRADC(cpu, self.freq_hz)
        self.eeprom = p.AVREEPROM(cpu, self.freq_hz)
        self.spi = p.AVRSPI(cpu, self.freq_hz, self.port_b)
        self.bus_lookup = None  # set by the engine: () -> I2CBus | None
        self.twi = p.AVRTWI(cpu, lambda: self.bus_lookup() if self.bus_lookup else None)
        self.watchdog = p.AVRWatchdog(cpu, self.freq_hz, self._watchdog_reset)
        self.on_watchdog_reset = None

    def _write_eicra(self, value, old, addr, mask):
        self.cpu.data[p.EICRA] = (self.cpu.data[p.EICRA] & ~mask) | (value & mask)
        self._recheck_low_levels()
        return True

    def _write_eimsk(self, value, old, addr, mask):
        self.cpu.data[p.EIMSK] = value & mask
        self._recheck_low_levels()
        return True

    def _recheck_low_levels(self) -> None:
        """A pin already LOW when low-level sensing is armed must fire INT0/1."""
        cpu = self.cpu
        for port, index in ((self.port_d, 2), (self.port_d, 3)):
            ext = port.external_ints[index]
            if ext is None:
                continue
            if not (cpu.data[ext["en_reg"]] & ext["en_mask"]):
                continue
            isc = (cpu.data[ext["isc_reg"]] >> ext["isc_offset"]) & 0x3
            if isc != 0:  # only low-level mode needs level re-check
                continue
            ddr = cpu.data[port.cfg.DDR]
            pin_level = (port.pin_input & ~ddr) | (port.last_output & ddr)
            if not (pin_level & (1 << index)):
                cpu.queue_interrupt(ext["irq"])

    def _watchdog_reset(self, reason: str) -> None:
        if self.on_watchdog_reset is not None:
            self.on_watchdog_reset(reason)

    # ── board pin helpers ────────────────────────────────────────────────────
    def set_external_input(self, pin_num: int, level: bool) -> None:
        pin = BOARD_PINS[pin_num]
        port = self.ports[pin.port]
        port.set_pin(pin.bit, level)

    def reset(self, *, preserve_clock: bool = False) -> None:
        cycles = self.cpu.cycles if preserve_clock else 0
        self.cpu.reset()
        self.cpu.cycles = cycles
        self.port_b.pin_input = 0
        self.port_c.pin_input = 0
        self.port_d.pin_input = 0
        for port in self.ports.values():
            port.override_mask = 0xFF
            port.override_value = 0
            port.last_output = 0
            port.last_ddr = 0
            port.last_pin = 0
        for t in self.timers:
            t.reset()
        self.usart.reset()
        self.adc.reset()
        self.eeprom.reset()
        self.spi.reset()
        self.twi.reset()
        self.watchdog.reset()

    def run_cycles(self, cycles: int) -> None:
        """Headless convenience: run the CPU and tick peripherals in chunks."""
        remaining = cycles
        while remaining > 0:
            chunk = min(4096, remaining)
            before = self.cpu.cycles
            self.cpu.run(chunk)
            delta = self.cpu.cycles - before
            remaining -= delta
            for t in self.timers:
                t.sync()

    def pin_info(self, pin_num: int) -> dict:
        """Live state for the GUI inspector."""
        pin = BOARD_PINS[pin_num]
        cpu = self.cpu
        ddr = cpu.data[pin.port.DDR]
        port_val = cpu.data[pin.port.PORT]
        bit = 1 << pin.bit
        is_output = bool(ddr & bit)
        info = {
            "num": pin_num,
            "name": pin.name,
            "mode": "out" if is_output else ("pullup" if port_val & bit else "in"),
            "level": 0,
            "duty": None,
            "freq": None,
            "pwm_value": None,
        }
        timer = self._timer_for_pin(pin_num)
        if is_output:
            info["level"] = 1 if self.ports[pin.port].last_output & bit else 0
        else:
            driven = (self.ports[pin.port].pin_input & ~ddr) | (self.ports[pin.port].last_output & ddr)
            info["level"] = 1 if driven & bit else 0
        if timer is not None and is_output:
            channel_a = (pin.port, pin.bit) == timer.pin_a
            duty = timer.duty_a if channel_a else timer.duty_b
            info["duty"] = duty
            info["freq"] = timer.freq_a if channel_a else timer.freq_b
            if duty is not None:
                compare = timer.ocr_a if channel_a else timer.ocr_b
                inverted = (timer.com_a if channel_a else timer.com_b) == 3
                value = round(255 * min(compare, timer.top) / timer.top)
                info["pwm_value"] = 255 - value if inverted else value
        return info

    def _timer_for_pin(self, pin_num: int):
        pin = BOARD_PINS[pin_num]
        for t in self.timers:
            if t.pin_a and (pin.port, pin.bit) == t.pin_a:
                return t
            if t.pin_b and (pin.port, pin.bit) == t.pin_b:
                return t
        return None
