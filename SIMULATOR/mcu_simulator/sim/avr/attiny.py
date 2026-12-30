"""The ATtiny25, 45 and 85: the ATmega328P's processor core with their own registers, Timer 1, USI and comparator.

They run on their internal 16 MHz PLL clock, so all boards share the engine's clock. The register addresses, bits and
one-word interrupt vectors follow the ATtiny25/45/85 datasheet. The names follow ATTinyCore, which compiles the sketches:
its pin numbers are the bits of port B.
"""

from __future__ import annotations

from . import peripherals as p
from .core import AVRCPU
from .machine import ATmega328P, AVRMachine, BoardPin, UNO_GROUND, UNO_RESET, UNO_VCC

ADCL, ADCH, ADCSRB, ADCSRA, ADMUX, ACSR = 0x24, 0x25, 0x23, 0x26, 0x27, 0x28
USICR, USISR, USIDR, USIBR = 0x2D, 0x2E, 0x2F, 0x30
PCMSK, PINB, DDRB, PORTB = 0x35, 0x36, 0x37, 0x38
PLLCSR, OCR1B, GTCCR, OCR1C, OCR1A, TCNT1, TCCR1 = 0x47, 0x4B, 0x4C, 0x4D, 0x4E, 0x4F, 0x50
OCR0B, OCR0A, TCCR0A, TCNT0, TCCR0B = 0x48, 0x49, 0x4A, 0x52, 0x53
MCUCR, TIFR, TIMSK, GIFR, GIMSK = 0x55, 0x58, 0x59, 0x5A, 0x5B
INT0, PCINT0, TIMER1_COMPA, TIMER1_OVF, TIMER0_OVF, EE_RDY, ANA_COMP, ADC, TIMER1_COMPB, TIMER0_COMPA, TIMER0_COMPB, \
    WDT, USI_START, USI_OVF = range(1, 15)

PORT_B = p.PortConfig("B", PINB, DDRB, PORTB, (PCMSK, (PCINT0, GIFR, 0x20, GIMSK, 0x20, False)))
SDA, DO, SCL = 1 << 0, 1 << 1, 1 << 2  # bits of port B. SDA is also DI, and SCL the SPI clock
AIN0, AIN1 = 0, 1
BANDGAP = 1.1
# Both timers share TIFR and TIMSK. Each works on a pair of registers of its own, in memory that these chips lack.
TIMER0_BITS, TIMER1_BITS = ((0x02, 0x01), (0x10, 0x02), (0x08, 0x04)), ((0x04, 0x01), (0x40, 0x02), (0x20, 0x04))
OWN_FLAGS = ((0x8F0, 0x8F1, TIMER0_BITS), (0x8F2, 0x8F3, TIMER1_BITS))


class TinyPort(p.AVRIOPort):
    """Port B, whose pins the USI drives and the comparator watches."""

    usi = comparator = None
    _seen = 0  # the pins at the last look, since one change can bring on the next one

    def _effective(self) -> int:
        value, usi = super()._effective(), self.usi
        self.released = 0
        if usi is None or not usi.mode:
            return value
        if usi.mode == 1:  # three wires: the USI has the data output to itself
            return value & ~DO | DO * usi.latch if self.cpu.data[DDRB] & DO else value
        low = ~value & (SDA | SCL) | SDA * (not usi.latch)  # two wires: outputs only pull a line down
        self.released = (SDA | SCL) & ~low
        return value & ~low

    def _refresh(self) -> None:
        super()._refresh()
        now = self.last_pin
        changed, self._seen = now ^ self._seen, now
        if changed & SCL:
            self.usi.clock(bool(now & SCL))
        elif changed & SDA and now & SCL:
            self.usi.start_or_stop(bool(now & SDA))
        if changed & (1 << AIN0 | 1 << AIN1) and self.cpu.data[ACSR] & 0x08:
            self.comparator.compare()


class USI:
    """The shift register behind Wire and SPI. The sketch makes every clock edge itself."""

    # shortcut: no clock from Timer 0 and no clock stretching as an I2C slave, add them for a sketch that needs them.
    lowest_first = SHARES = False

    def __init__(self, cpu, port: TinyPort):
        self.cpu, self.port = cpu, port
        self.mode, self.latch = 0, 1
        self.strobed = False  # the counter follows the sketch's strobes and not the edges on the clock pin
        self.moving = False  # it changes the pins now, on the way through a byte
        self.sink = None  # set by the engine: collects whole bytes for a display that is alone on DO and USCK
        self.sent = None  # the newest byte of three-wire mode, until the engine takes it
        self._byte, self._shifts = 0, 8
        self._overflow = (USI_OVF, USISR, 0x40, USICR, 0x40, True)
        self._start = (USI_START, USISR, 0x80, USICR, 0x80, True)
        hooks = cpu.write_hooks
        hooks[USICR], hooks[USISR], hooks[USIDR] = self._write_control, self._write_status, self._write_data

    def _write_control(self, value, old, addr, mask):
        data, port = self.cpu.data, self.port
        value = data[USICR] & ~mask | value & mask
        edges = value & 0x08
        self.strobed = bool(edges and value & 2)
        data[USICR] = value & (0xFE if edges else 0xFC)
        if (mode := value >> 4 & 3) != self.mode:
            self.mode = mode
            self._show()
        for irq in (self._overflow, self._start):
            self.cpu.update_interrupt_enable(irq, value)
        self.moving = True
        if value & 1:
            data[PORTB] ^= SCL
            port._refresh()
        if value & 2 and not edges:
            self._shift()
        if value & 2 and (value & 1 or not edges):
            self._count()
        self.moving = False
        return True

    def _write_status(self, value, old, addr, mask):
        data = self.cpu.data
        for irq in (self._overflow, self._start):
            if value & mask & irq[2]:
                self.cpu.clear_interrupt(irq)
        data[USISR] = data[USISR] & ~(value & mask & 0x20) & 0xF0 | (data[USISR] & ~mask | value & mask) & 15
        return True

    def _write_data(self, value, old, addr, mask):
        self.cpu.data[USIDR] = self._byte = value
        self._shifts = 0
        self.moving = True
        self._show()
        self.moving = False
        return True

    def _show(self) -> None:
        """Bring the highest bit to the pin, unless the latch holds the last one until the clock comes back."""
        control = self.cpu.data[USICR]
        if not control & 0x08 or bool(self.port.last_pin & SCL) == bool(control & 0x04):
            self.latch = self.cpu.data[USIDR] >> 7
        self.port._refresh()

    def _shift(self) -> None:
        data = self.cpu.data
        data[USIDR] = data[USIDR] << 1 & 0xFF | self.port._read_pin(PINB) & SDA
        self._shifts += 1
        if self._shifts == 8 and self.mode == 1:
            self.sent = self._byte
            if self.sink is not None:
                self.sink.append(self._byte)
        self._show()

    def _count(self) -> None:
        data = self.cpu.data
        count = data[USISR] + 1 & 15
        data[USISR] = data[USISR] & 0xF0 | count
        if not count:
            data[USIBR] = data[USIDR]
            self.cpu.set_interrupt_flag(self._overflow)

    def clock(self, rising: bool) -> None:
        """An edge on the clock pin, from the sketch or from outside."""
        control = self.cpu.data[USICR]
        if not self.mode or not control & 0x08:
            return
        if rising != bool(control & 0x04):
            self._shift()
        else:
            self._show()
        if not self.strobed:
            self._count()

    def start_or_stop(self, rising: bool) -> None:
        if self.mode < 2:
            return
        if rising:
            self.cpu.data[USISR] |= 0x20
        else:
            self.cpu.set_interrupt_flag(self._start)

    def reset(self) -> None:
        self.mode, self.latch, self.sent, self.strobed = 0, 1, None, False


class Comparator:
    """Compares AIN0, or the bandgap, with AIN1 or an ADC pin. ATTinyCore's Serial receives with it."""

    # shortcut: a slowly changing voltage counts when the sketch reads ACSR, not at the moment it crosses the other one.
    def __init__(self, cpu, adc: TinyADC):
        self.cpu, self.adc = cpu, adc
        self._irq = (ANA_COMP, ACSR, 0x10, ACSR, 0x08, False)
        cpu.write_hooks[ACSR] = self._write
        cpu.read_hooks[ACSR] = self._read

    def _write(self, value, old, addr, mask):
        data = self.cpu.data
        if value & mask & 0x10:
            self.cpu.clear_interrupt(self._irq)
        data[ACSR] = data[ACSR] & 0x30 | (data[ACSR] & ~mask | value & mask) & 0xCF
        self.compare(quiet=True)
        self.cpu.update_interrupt_enable(self._irq, data[ACSR])
        return True

    def _read(self, addr) -> int:
        self.compare()
        return self.cpu.data[ACSR]

    def compare(self, *, quiet=False) -> None:
        data = self.cpu.data
        control = data[ACSR]
        if control & 0x80 or self.adc.pin_volts is None:
            return
        muxed = data[ADCSRB] & 0x40 and not data[ADCSRA] & p.ADCSRA_ADEN
        negative = self.adc.PINS[data[ADMUX] & 3] if muxed else AIN1
        high = (BANDGAP if control & 0x40 else self.adc.pin_volts(AIN0)) > self.adc.pin_volts(negative)
        if high == bool(control & 0x20):
            return
        data[ACSR] = control & ~0x20 | 0x20 * high
        if not quiet and control & 3 in (0, 3 if high else 2):
            self.cpu.set_interrupt_flag(self._irq)


class TinyADC(p.AVRADC):
    """The ADC with the pins, references and differential channels of the ATtiny."""

    ADCL, ADCH, ADCSRA, ADCSRB, ADMUX, VECTOR = ADCL, ADCH, ADCSRA, ADCSRB, ADMUX, ADC
    PINS = (UNO_RESET, 2, 4, 3)
    PAIRS = {4: (2, 2), 6: (2, 3), 8: (0, 0), 10: (0, 1)}  # an odd number is the same pair times 20

    def __init__(self, cpu, freq_hz: int):
        super().__init__(cpu, freq_hz)
        self.pin_volts, self.supply = None, None  # callbacks for the voltage at a pin and at VCC

    def _convert(self, mux: int) -> int:
        if self.pin_volts is None:
            return 0
        control = self.cpu.data[ADMUX]
        volts = lambda channel: self.pin_volts(self.PINS[channel])
        reference = (self.supply(), self.pin_volts(AIN0), BANDGAP, 2.56)[
            3 if control & 0x90 == 0x90 else control >> 6 & 3]
        channel, gain = mux & 15, 1
        if channel < 4:
            measured = volts(channel)
        elif channel < 12:
            positive, negative = self.PAIRS[channel & 14]
            measured, gain = volts(positive) - volts(negative), 20 if channel & 1 else 1
        elif channel == 15:
            return 300  # the temperature sensor at 25 °C
        else:
            measured = BANDGAP if channel == 12 else 0.0
        return max(0, min(1023, int(measured * gain / max(reference, .1) * 1024)))


class TinyEEPROM(p.AVREEPROM):
    EECR, EEDR, EEARL, EEARH, VECTOR = 0x3C, 0x3D, 0x3E, 0x3F, EE_RDY


class TinyWatchdog(p.AVRWatchdog):
    CONTROL, VECTOR = 0x41, WDT


class Timer1(p.AVRTimer):
    """The 8-bit Timer 1. OCR1C is its top, each channel has its own PWM switch, and it can run on the 64 MHz PLL."""

    # shortcut: OC1A and OC1B only. The inverted outputs on PB0 and PB3, with their dead time, stay ordinary pins.
    def _config_changed(self) -> None:
        data = self.cpu.data
        control, other = data[TCCR1], data[GTCCR]
        data[GTCCR] = other & 0xF0  # a strobe clears itself
        self.ocr_a, self.ocr_b, top = data[OCR1A], data[OCR1B], data[OCR1C]
        self._modes = bool(control & 0x40), bool(other & 0x40)
        self.pwm = any(self._modes)
        clears = self.pwm or control & 0x80
        # "fast" counts to the top and starts over, which is what both of these modes do.
        self.mode, self.top = ("fast", top) if clears else ("normal", self.max)
        self.com_a, self.com_b = control >> 4 & 3, other >> 4 & 3
        divider = 1 << (control & 15) - 1 if control & 15 else 0
        if data[PLLCSR] & 0x04:
            # shortcut: above 16 MHz it still counts once in a processor cycle, which only its own interrupts notice.
            divider = divider and max(1, divider // (2 if data[PLLCSR] & 0x80 else 4))
        self.div = divider
        self._settle(self.pwm)
        self._update_outputs()
        self._schedule_interrupt()

    def _channel(self, com, ocr, *, pwm) -> tuple:
        if not self.div or not com:
            return None, None
        if pwm:
            duty = min(1.0, ocr / self.top) if self.top else 0.0
            return 1.0 - duty if com == 3 else duty, self.base_freq / (self.div * (self.top + 1))
        if com == 1 and ocr <= self.top:  # the pin changes at every match
            return None, self.base_freq / (2 * self.div * (self.top + 1))
        return None, None

    def _update_outputs(self) -> None:
        for channel, com, ocr, pwm in (("a", self.com_a, self.ocr_a, self._modes[0]),
                                       ("b", self.com_b, self.ocr_b, self._modes[1])):
            duty, freq = self._channel(com, ocr, pwm=pwm)
            setattr(self, f"duty_{channel}", duty)
            setattr(self, f"freq_{channel}", freq)
            self._drive(channel, duty is not None or freq is not None)


class ChipPin(BoardPin):
    """A pin that carries the chip's own name. A sketch calls PB3 pin 3."""

    __slots__ = ()

    @property
    def label(self) -> str:
        return f"~{self.name}" if "OC" in self.alts else self.name


class ATtiny(AVRMachine):
    """An ATtiny25, 45 or 85 on its own, without a board around it."""


    PINS = {bit: ChipPin(bit, f"PB{bit}", PORT_B, bit, alts) for bit, alts in enumerate((
        "SDA / MISO / OC0A / Serial TX", "MOSI / OC0B / OC1A / Serial RX", "SCL / SCK / INT0 / A1", "A3", "OC1B / A2"))}
    HEADERS = {UNO_GROUND: "out", UNO_VCC: "in", UNO_RESET: "pullup"}
    ANALOG_PINS = dict(enumerate(TinyADC.PINS))
    SPI_PINS = {"MISO": 0, "MOSI": 1, "SCK": 2}
    SLEEP = MCUCR, 0x20, 0x18
    EEPROM_BYTES = 512

    def __init__(self, flash_bytes: bytearray):
        cpu = self.cpu = AVRCPU(flash_bytes, sram_top=self.SRAM_TOP)
        int0 = {"flag_reg": GIFR, "flag_mask": 0x40, "en_reg": GIMSK, "en_mask": 0x40, "isc_reg": MCUCR,
                "isc_offset": 0, "irq": (INT0, GIFR, 0x40, GIMSK, 0x40, False)}
        port = self.port_b = TinyPort(cpu, PORT_B, [None, None, int0, *[None] * 5])
        self.ports = {PORT_B: port}
        cpu.write_hooks[MCUCR] = cpu.write_hooks[GIMSK] = self._write_sense
        cpu.write_hooks[GIFR] = self._write_flags
        shared = dict(bits=8, dividers=p.TIMER0_DIV, ports=self.ports)
        self.timer0 = p.AVRTimer(
            cpu, number=0, tccra=TCCR0A, tccrb=TCCR0B, tcnt=TCNT0, ocra=OCR0A, ocrb=OCR0B, icr=0,
            tifr=OWN_FLAGS[0][0], timsk=OWN_FLAGS[0][1], pin_a=(PORT_B, 0), pin_b=(PORT_B, 1),
            vec={"compa": TIMER0_COMPA, "compb": TIMER0_COMPB, "ovf": TIMER0_OVF}, **shared)
        self.timer1 = Timer1(
            cpu, number=1, tccra=TCCR1, tccrb=GTCCR, tcnt=TCNT1, ocra=OCR1A, ocrb=OCR1B, icr=OCR1C,
            tifr=OWN_FLAGS[1][0], timsk=OWN_FLAGS[1][1], pin_a=(PORT_B, 1), pin_b=(PORT_B, 4),
            vec={"compa": TIMER1_COMPA, "compb": TIMER1_COMPB, "ovf": TIMER1_OVF}, **shared)
        self.timers = [self.timer0, self.timer1]
        cpu.read_hooks[TIFR], cpu.write_hooks[TIFR] = self._read_tifr, self._write_tifr
        cpu.write_hooks[TIMSK] = self._write_timsk
        cpu.write_hooks[PLLCSR] = self._write_pllcsr
        self.adc = TinyADC(cpu, self.freq_hz)
        self.eeprom = type("EEPROM", (TinyEEPROM,), {"BYTES": self.EEPROM_BYTES})(cpu, self.freq_hz)
        port.usi = self.spi = USI(cpu, port)
        port.comparator = Comparator(cpu, self.adc)
        self.watchdog = TinyWatchdog(cpu, self.freq_hz, self._watchdog_reset)
        self.units = [self.adc, self.spi]
        super().__init__()
        self.reset()

    def reset(self, *, preserve_clock: bool = False) -> None:
        super().reset(preserve_clock=preserve_clock)
        self.port_b.released = self.port_b._seen = 0
        self.cpu.data[OCR1C] = 0xFF
        self.timer1._config_changed()

    def attach_volts(self, volts, supply) -> None:
        self.adc.pin_volts, self.adc.supply = volts, supply

    def _read_tifr(self, addr) -> int:
        read, value = self.cpu.read_hooks, 0
        for flags, _, bits in OWN_FLAGS:
            own = read[flags](flags)
            value |= sum(shared for shared, bit in bits if own & bit)
        return value

    def _write_tifr(self, value, old, addr, mask):
        for flags, _, bits in OWN_FLAGS:
            if own := sum(bit for shared, bit in bits if value & mask & shared):
                self.cpu.write_hooks[flags](own, 0, flags, 0xFF)
        return True

    def _write_timsk(self, value, old, addr, mask):
        data = self.cpu.data
        data[TIMSK] = data[TIMSK] & ~mask | value & mask
        for _, enable, bits in OWN_FLAGS:
            own = sum(bit for shared, bit in bits if data[TIMSK] & shared)
            if own != data[enable]:
                self.cpu.write_hooks[enable](own, data[enable], enable, 0xFF)
        return True

    def _write_pllcsr(self, value, old, addr, mask):
        self.timer1.sync()
        self.cpu.data[PLLCSR] = value & 0x86 | bool(value & 2)  # a running PLL is locked at once
        self.timer1._config_changed()
        return True


class ATtiny85(ATtiny):
    chip_name = board_name = "ATtiny85"
    FLASH_BYTES, SRAM_TOP = 8192, 0x25F


class ATtiny45(ATtiny):
    chip_name = board_name = "ATtiny45"
    FLASH_BYTES, SRAM_TOP, EEPROM_BYTES = 4096, 0x15F, 256


class ATtiny25(ATtiny):
    chip_name = board_name = "ATtiny25"
    FLASH_BYTES, SRAM_TOP, EEPROM_BYTES = 2048, 0xDF, 128


# Every board whose processor is built in, by its key in a project.
AVR_BOARDS = {"uno": ATmega328P, "attiny85": ATtiny85, "attiny45": ATtiny45, "attiny25": ATtiny25}
