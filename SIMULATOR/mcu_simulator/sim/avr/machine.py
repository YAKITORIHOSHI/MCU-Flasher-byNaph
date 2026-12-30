"""The AVR machines: what every chip shares, and the ATmega328P with the pin map of the Arduino Uno."""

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


class AVRMachine:
    """What every chip here has in common. ``cpu``, ``ports``, ``timers`` and ``units``, whatever else needs a reset,
    come from the chip's own class, with the names below that the engine and the map ask for."""

    freq_hz = 16_000_000  # every chip runs at the engine's own clock
    PINS: dict[int, BoardPin] = {}
    HEADERS: dict[str, str] = {}  # the other pins, with their mode while nothing drives them
    ANALOG_PINS: dict = {}  # ADC channel: pin
    I2C_PINS: dict[str, int] = {}  # with a unit that handles whole bytes
    SPI_PINS: dict[str, int] = {}
    UART_PINS: tuple[int, int] | None = None  # TX and RX
    LIGHT_PIN: int | None = None  # the board's own LED
    SLEEP = 0x53, 0x01, 0x0E  # the register that sets how the chip sleeps: its bits that allow it and that choose the mode
    usart = twi = bus_lookup = None

    def __init__(self):
        self.on_watchdog_reset = None
        self.watchdog.sleep, self.watchdog.wake = self._sleep, self._wake
        for timer in self.timers:
            timer.base_freq = self.freq_hz

    def _sleep(self) -> bool:
        register, allowed, mode = self.SLEEP
        control = self.cpu.data[register]
        if control & allowed and control & mode:  # every mode but idle stops the clock of the timers
            for timer in self.timers:
                timer.pause()
        return bool(control & allowed)

    def _wake(self) -> None:
        for timer in self.timers:
            if not timer.div:
                timer.resume()

    def _write_sense(self, value, old, addr, mask):
        """The registers of the external interrupts: a level that is LOW already must fire as soon as it is armed."""
        self.cpu.data[addr] = (self.cpu.data[addr] & ~mask) | (value & mask)
        self._recheck_low_levels()
        return True

    def _write_flags(self, value, old, addr, mask):
        """Writing a one clears an interrupt flag, and the interrupt that waits with it."""
        cpu = self.cpu
        cpu.data[addr] &= ~(value & mask) & 0xFF
        for irq in tuple(cpu.pending.values()):
            if irq[1] == addr and irq[2] & value & mask:
                cpu.clear_interrupt(irq, clear_flag=False)
        return True

    def _recheck_low_levels(self) -> None:
        """A pin already LOW when low-level sensing is armed must fire INT0/1."""
        cpu = self.cpu
        for port, index, ext in ((port, index, ext) for port in self.ports.values()
                                 for index, ext in enumerate(port.external_ints) if ext is not None):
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
        pin = self.PINS[pin_num]
        port = self.ports[pin.port]
        port.set_pin(pin.bit, level)

    def reset(self, *, preserve_clock: bool = False) -> None:
        cycles = self.cpu.cycles if preserve_clock else 0
        self.cpu.reset()
        self.cpu.cycles = cycles
        for port in self.ports.values():
            port.pin_input = 0
            port.override_mask = 0xFF
            port.override_value = 0
            port.last_output = 0
            port.last_ddr = 0
            port.last_pin = 0
        for unit in (*self.timers, *self.units):
            unit.reset()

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
        pin = self.PINS[pin_num]
        cpu = self.cpu
        ddr = cpu.data[pin.port.DDR] & ~self.ports[pin.port].released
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
        if is_output:
            info["level"] = 1 if self.ports[pin.port].last_output & bit else 0
        else:
            driven = (self.ports[pin.port].pin_input & ~ddr) | (self.ports[pin.port].last_output & ddr)
            info["level"] = 1 if driven & bit else 0
        if is_output and (found := self._timer_on(pin)) is not None:
            info["duty"], info["freq"], compare, inverted, top = found
            if info["duty"] is not None:
                value = round(255 * min(compare, top) / top)
                info["pwm_value"] = 255 - value if inverted else value
        return info

    def _timer_on(self, pin: BoardPin) -> tuple | None:
        """What a timer puts out on a pin: its duty cycle, frequency, compare value, whether it is inverted, and its top."""
        for t in self.timers:
            for output, duty, freq, compare, mode in ((t.pin_a, t.duty_a, t.freq_a, t.ocr_a, t.com_a),
                                                      (t.pin_b, t.duty_b, t.freq_b, t.ocr_b, t.com_b)):
                if output == (pin.port, pin.bit) and (duty is not None or freq is not None):
                    return duty, freq, compare, mode == 3, t.top
        return None


class ATmega328P(AVRMachine):
    """Assembled ATmega328P with Arduino Uno pin mapping."""

    chip_name = "ATmega328P"
    board_name = "Arduino Uno R3"
    FLASH_BYTES = FLASH_BYTES
    PINS = BOARD_PINS
    HEADERS = {UNO_GROUND: "out", UNO_VCC: "in", UNO_3V3: "in", UNO_RESET: "pullup", UNO_VIN: "in"}
    ANALOG_PINS = {channel: 14 + channel for channel in range(6)}
    I2C_PINS, SPI_PINS, UART_PINS, LIGHT_PIN = I2C_PINS, SPI_PINS, (1, 0), 13

    def __init__(self, flash_bytes: bytearray):
        self.cpu = AVRCPU(flash_bytes, sram_top=SRAM_TOP)
        cpu = self.cpu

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
        cpu.write_hooks[p.EICRA] = cpu.write_hooks[p.EIMSK] = self._write_sense
        cpu.write_hooks[p.EIFR] = cpu.write_hooks[p.PCIFR] = self._write_flags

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
                 "ovf": p.VEC["TIMER1_OVF"], "capt": p.VEC["TIMER1_CAPT"]},
            pin_a=(p.PORT_B, 1), pin_b=(p.PORT_B, 2), ports=self.ports)
        self.timer2 = p.AVRTimer(
            cpu, number=2, bits=8, tccra=p.TCCR2A, tccrb=p.TCCR2B, tcnt=p.TCNT2,
            ocra=p.OCR2A, ocrb=p.OCR2B, icr=0, tifr=p.TIFR2, timsk=p.TIMSK2,
            dividers=p.TIMER2_DIV,
            vec={"compa": p.VEC["TIMER2_COMPA"], "compb": p.VEC["TIMER2_COMPB"],
                 "ovf": p.VEC["TIMER2_OVF"]},
            pin_a=(p.PORT_B, 3), pin_b=(p.PORT_D, 3), ports=self.ports)
        self.timers = [self.timer0, self.timer1, self.timer2]

        self.usart = p.AVRUSART(cpu, self.freq_hz)
        self.adc = p.AVRADC(cpu, self.freq_hz)
        self.eeprom = p.AVREEPROM(cpu, self.freq_hz)
        self.spi = p.AVRSPI(cpu, self.freq_hz, self.port_b)
        self.bus_lookup = None  # set by the engine: () -> I2CBus | None
        self.twi = p.AVRTWI(cpu, lambda: self.bus_lookup() if self.bus_lookup else None)
        self.watchdog = p.AVRWatchdog(cpu, self.freq_hz, self._watchdog_reset)
        self.units = [self.usart, self.adc, self.spi, self.twi]
        super().__init__()

    def attach_volts(self, volts, supply) -> None:
        """Where the ADC reads the voltage of a pin, and the board's own 5 V that it compares with."""
        # A divider on the same rail keeps its reading when the rail sags.
        self.adc.read_analog = lambda channel: max(0.0, min(5.0, volts(14 + channel) * 5.0 / max(supply(), .1)))
