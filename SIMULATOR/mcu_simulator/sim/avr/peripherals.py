"""ATmega328P peripherals: GPIO ports, Timer0/1/2, USART0, ADC, EEPROM, SPI, TWI.

The ones that an ATtiny has too name their registers in the class, so `attiny.py` only names its own.

Register semantics follow the ATmega328P datasheet; interrupt flag/enable
plumbing follows the reference emulator's proven model (set flag → queue when
enabled → clear on acknowledge). Timers are batch-stepped with event jumping
instead of per-cycle callbacks, which keeps heavy PWM affordable in Python.
"""

from __future__ import annotations

from collections import deque

# ── data-space register addresses (ATmega328P) ───────────────────────────────
PINB, DDRB, PORTB = 0x23, 0x24, 0x25
PINC, DDRC, PORTC = 0x26, 0x27, 0x28
PIND, DDRD, PORTD = 0x29, 0x2A, 0x2B
TIFR0, TIFR1, TIFR2 = 0x35, 0x36, 0x37
PCIFR, EIFR, EIMSK = 0x3B, 0x3C, 0x3D
EECR, EEDR, EEARL, EEARH = 0x3F, 0x40, 0x41, 0x42
GTCCR = 0x4B
TCCR0A, TCCR0B, TCNT0, OCR0A, OCR0B = 0x44, 0x45, 0x46, 0x47, 0x48
TCCR1A, TCCR1B, TCCR1C = 0x80, 0x81, 0x82
TCNT1L, TCNT1H, ICR1L, ICR1H = 0x84, 0x85, 0x86, 0x87
OCR1AL, OCR1AH, OCR1BL, OCR1BH = 0x88, 0x89, 0x8A, 0x8B
TIMSK0, TIMSK1, TIMSK2 = 0x6E, 0x6F, 0x70
ADCL, ADCH, ADCSRA, ADCSRB, ADMUX = 0x78, 0x79, 0x7A, 0x7B, 0x7C
DIDR0, DIDR1 = 0x7E, 0x7F
TCCR2A, TCCR2B, TCNT2, OCR2A, OCR2B = 0xB0, 0xB1, 0xB2, 0xB3, 0xB4
ASSR = 0xB6
TWBR, TWSR, TWAR, TWDR, TWCR, TWAMR = 0xB8, 0xB9, 0xBA, 0xBB, 0xBC, 0xBD
UCSR0A, UCSR0B, UCSR0C = 0xC0, 0xC1, 0xC2
UBRR0L, UBRR0H, UDR0 = 0xC4, 0xC5, 0xC6
SPCR, SPSR, SPDR = 0x4C, 0x4D, 0x4E
ACSR = 0x50
SMCR = 0x53
MCUSR, MCUCR = 0x54, 0x55
SPMCSR = 0x57
EICRA = 0x69
PCICR = 0x68
PCMSK0, PCMSK1, PCMSK2 = 0x6B, 0x6C, 0x6D
WDTCSR = 0x60
CLKPR = 0x61
PRR = 0x64
SPL, SPH, SREG = 0x5D, 0x5E, 0x5F

# ── interrupt vector word addresses (avr-gcc 2-word slots) ───────────────────
VEC = {
    "RESET": 0,
    "INT0": 2,
    "INT1": 4,
    "PCINT0": 6,
    "PCINT1": 8,
    "PCINT2": 10,
    "WDT": 12,
    "TIMER2_COMPA": 14,
    "TIMER2_COMPB": 16,
    "TIMER2_OVF": 18,
    "TIMER1_CAPT": 20,
    "TIMER1_COMPA": 22,
    "TIMER1_COMPB": 24,
    "TIMER1_OVF": 26,
    "TIMER0_COMPA": 28,
    "TIMER0_COMPB": 30,
    "TIMER0_OVF": 32,
    "SPI_STC": 34,
    "USART_RX": 36,
    "USART_UDRE": 38,
    "USART_TX": 40,
    "ADC": 42,
    "EE_READY": 44,
    "ANALOG_COMP": 46,
    "TWI": 48,
    "SPM_READY": 50,
}


class PortConfig:
    __slots__ = ("PIN", "DDR", "PORT", "name", "pcint")

    def __init__(self, name: str, pin: int, ddr: int, port: int, pcint: tuple[int, tuple]):
        self.name = name
        self.PIN = pin
        self.DDR = ddr
        self.PORT = port
        self.pcint = pcint  # the mask register and the interrupt of its pin changes


PORT_B = PortConfig("B", PINB, DDRB, PORTB, (PCMSK0, (VEC["PCINT0"], PCIFR, 1, PCICR, 1, False)))
PORT_C = PortConfig("C", PINC, DDRC, PORTC, (PCMSK1, (VEC["PCINT1"], PCIFR, 2, PCICR, 2, False)))
PORT_D = PortConfig("D", PIND, DDRD, PORTD, (PCMSK2, (VEC["PCINT2"], PCIFR, 4, PCICR, 4, False)))


class AVRIOPort:
    """One 8-bit GPIO port with external-interrupt + PCINT support.

    listers receive (value, old_value) whenever the effective OUTPUT state
    changes; `pin_input` (set via set_pin) reflects what the external circuit
    drives into the pin, reported on PIN-register reads for input pins.
    """

    # interrupt sense modes (EICRA)
    LOW_LEVEL, CHANGE, FALLING, RISING = 0, 1, 2, 3

    def __init__(self, cpu, cfg: PortConfig, ext_ints: list[dict | None]):
        self.cpu = cpu
        self.cfg = cfg
        self.listeners: list = []
        self.pin_input = 0  # external input value per bit
        self.override_mask = 0xFF
        self.override_value = 0
        self.last_output = 0
        self.last_ddr = 0
        self.last_pin = 0
        self.released = 0  # open-drain outputs that nothing pulls down now
        self.external_ints: list[dict | None] = ext_ints
        # each ext int dict: {address, flag_reg, flag_mask, en_reg, en_mask, isc_offset}
        hooks = cpu.write_hooks
        cpu.read_hooks[cfg.PIN] = self._read_pin
        hooks[cfg.DDR] = self._write_ddr
        hooks[cfg.PORT] = self._write_port
        hooks[cfg.PIN] = self._write_pin_toggle

    # register hooks ----------------------------------------------------------
    def _write_ddr(self, value, old, addr, mask):
        cpu = self.cpu
        cpu.data[self.cfg.DDR] = (cpu.data[self.cfg.DDR] & ~mask) | (value & mask)
        self._refresh()
        return True

    def _write_port(self, value, old, addr, mask):
        cpu = self.cpu
        cpu.data[self.cfg.PORT] = (cpu.data[self.cfg.PORT] & ~mask) | (value & mask)
        self._refresh()
        return True

    def _write_pin_toggle(self, value, old, addr, mask):
        # Writing 1s to PIN toggles the corresponding PORT bits.
        cpu = self.cpu
        cpu.data[self.cfg.PORT] ^= value & mask
        self._refresh()
        return True

    def _read_pin(self, addr):
        ddr = self.cpu.data[self.cfg.DDR] & ~self.released
        return ((self.last_output & ddr) | (self.pin_input & ~ddr)) & 0xFF

    # external API ------------------------------------------------------------
    def set_pin(self, index: int, value: bool) -> None:
        """External circuit drives this pin (input mode value)."""
        bit = 1 << index
        new = (self.pin_input | bit) if value else (self.pin_input & ~bit)
        if new != self.pin_input:
            self.pin_input = new
            self._refresh()

    def set_input_byte(self, value: int) -> None:
        if value != self.pin_input:
            self.pin_input = value & 0xFF
            self._refresh()

    def timer_override(self, pin: int, mode: int) -> None:
        """Timer compare unit takes over the pin: 0 none, 1 enable(port val),
        2 set, 3 clear, 4 toggle."""
        bit = 1 << pin
        if mode == 0:
            self.override_mask |= bit
            self.override_value &= ~bit & 0xFF
        else:
            self.override_mask &= ~bit & 0xFF
            if mode == 1:
                self.override_value = (self.override_value & ~bit) | (self.cpu.data[self.cfg.PORT] & bit)
            elif mode == 2:
                self.override_value |= bit
            elif mode == 3:
                self.override_value &= ~bit & 0xFF
            elif mode == 4:
                self.override_value ^= bit
        self._refresh()

    def output_state(self, index: int) -> tuple[int, int]:
        """Returns (ddr_bit, effective_output_level_before_pull) for a pin."""
        bit = 1 << index
        ddr = self.cpu.data[self.cfg.DDR]
        return (1 if ddr & bit else 0, 1 if self.last_output & bit else 0)

    # internals ---------------------------------------------------------------
    def _effective(self) -> int:
        value = self.cpu.data[self.cfg.PORT]
        ddr = self.cpu.data[self.cfg.DDR]
        driven = (((value & self.override_mask) | self.override_value) & ddr) | (value & ~ddr)
        return driven & 0xFF

    def _refresh(self) -> None:
        value = self._effective()
        ddr = self.cpu.data[self.cfg.DDR] & ~self.released
        # Output-state listeners only fire on a driver change, but the PIN
        # register and edge interrupts must also react to external input
        # changes on input pins (that's how buttons reach INT/PCINT).
        if value != self.last_output or ddr != self.last_ddr:
            old = self.last_output
            self.last_output = value
            self.last_ddr = ddr
            for listener in self.listeners:
                listener(value, old)
        ddr = self.last_ddr  # a listener's answer may have moved the port on
        new_pin = ((self.pin_input & ~ddr) | (self.last_output & ddr)) & 0xFF
        if new_pin != self.last_pin:
            diffs = new_pin ^ self.last_pin
            for index in range(8):
                if diffs & (1 << index):
                    self._fire_pin_interrupts(index, bool(new_pin & (1 << index)))
            self.last_pin = new_pin
        self.cpu.data[self.cfg.PIN] = new_pin

    def _fire_pin_interrupts(self, index: int, rising: bool) -> None:
        cpu = self.cpu
        ext = self.external_ints[index]
        if ext is not None:
            en_reg, en_mask = ext["en_reg"], ext["en_mask"]
            if cpu.data[en_reg] & en_mask:
                isc = (cpu.data[ext["isc_reg"]] >> ext["isc_offset"]) & 0x3
                fire = False
                constant = False
                if isc == self.LOW_LEVEL:
                    fire = not rising
                    constant = True
                elif isc == self.CHANGE:
                    fire = True
                elif isc == self.FALLING:
                    fire = not rising
                elif isc == self.RISING:
                    fire = rising
                if fire:
                    cpu.queue_interrupt(ext["irq"])
                    if not constant:
                        cpu.data[ext["flag_reg"]] |= ext["flag_mask"]
                    else:
                        # Low-level: flag stays cleared in hardware (level based);
                        # queue while the level persists.
                        cpu.data[ext["flag_reg"]] &= ~ext["flag_mask"] & 0xFF
                elif constant:
                    cpu.clear_interrupt(ext["irq"], clear_flag=False)
        pcmsk, irq = self.cfg.pcint
        if cpu.data[pcmsk] & (1 << index):
            cpu.set_interrupt_flag(irq)


# ── timers ───────────────────────────────────────────────────────────────────

TIMER0_DIV = {0: 0, 1: 1, 2: 8, 3: 64, 4: 256, 5: 1024, 6: 0, 7: 0}
TIMER2_DIV = {0: 0, 1: 1, 2: 8, 3: 32, 4: 64, 5: 128, 6: 256, 7: 1024}

# WGM tables: (mode, top, pwm). A word as the top names the register that holds it.
WGM8 = [
    ("normal", 0xFF, False), ("phase", 0xFF, True), ("ctc", "ocra", False),
    ("fast", 0xFF, True), ("rsvd", 0xFF, False), ("phase", "ocra", True),
    ("rsvd", 0xFF, False), ("fast", "ocra", True),
]
WGM16 = [
    ("normal", 0xFFFF, False), ("phase", 0x00FF, True), ("phase", 0x01FF, True),
    ("phase", 0x03FF, True), ("ctc", "ocra", False), ("fast", 0x00FF, True),
    ("fast", 0x01FF, True), ("fast", 0x03FF, True), ("phasefreq", "icr", True),
    ("phasefreq", "ocra", True), ("phase", "icr", True), ("phase", "ocra", True),
    ("ctc", "icr", False), ("rsvd", 0xFFFF, False), ("fast", "icr", True),
    ("fast", "ocra", True),
]


class AVRTimer:
    """One ATmega328P timer/counter with compare interrupts, overflow
    interrupts and PWM output modelling.

    Between two stops the counter only counts, so the timer jumps from one to the next: a match, the top, the bottom.
    What happens at a stop shows when the counter leaves it, one tick later, as in the datasheet's timing diagrams.
    """

    FLAGS = {"compa": 0x02, "compb": 0x04, "ovf": 0x01, "capt": 0x20}  # in TIFRn, and the same bits in TIMSKn

    def __init__(self, cpu, *, number: int, bits: int, tccra: int, tccrb: int,
                 tcnt: int, ocra: int, ocrb: int, icr: int, tifr: int, timsk: int,
                 dividers: dict, vec: dict, pin_a: tuple | None, pin_b: tuple | None,
                 ports: dict):
        self.cpu = cpu
        self.number = number
        self.bits = bits
        self.regs = dict(tccra=tccra, tccrb=tccrb, tcnt=tcnt, ocra=ocra,
                         ocrb=ocrb, icr=icr, tifr=tifr, timsk=timsk)
        self._timsk = timsk
        self.dividers = dividers
        self.pin_a = pin_a  # (port_cfg, bit) for OCnA
        self.pin_b = pin_b
        self.ports = ports  # port_cfg -> AVRIOPort
        self.max = (1 << bits) - 1
        self.tcnt = 0
        self.counting_up = True
        self.match = 0, 0  # the compare values that count now. In the PWM modes a new OCRnx waits for its place in the period
        self.limit = self.max  # the top that counts now
        self.waits = False  # a new OCRnx does so
        self.left = 1  # ticks to the end of the next stop
        self._written = False  # the program set the counter, so the next tick matches nothing
        self.phase = 0  # cycles into the current prescaler period
        self._last_cycle = cpu.cycles
        self._latched_tcnt_high = 0
        self._interrupt_clock = self._on_interrupt_clock
        # Timer 0's overflow only keeps millis(), which reads it in time anyway, so it needs no event of its own.
        self._timed = 0x06 if number == 0 else 0x27
        self._irqs = [(vec[key], tifr, flag, timsk, flag, False) for key, flag in self.FLAGS.items() if vec.get(key)]
        self.div = 0
        self.mode = "normal"
        self.dual = False  # it counts up and down again
        self.top = self.max  # as the registers say, like the two below. The outputs go by these
        self.top_src = "fixed"
        self.ocr_a = 0
        self.ocr_b = 0
        self.com_a = 0
        self.com_b = 0
        self.pwm = False
        # reported PWM state per channel for parts: duty (0..1) or None, and its frequency
        self.duty_a: float | None = None
        self.duty_b: float | None = None
        self.freq_a: float | None = None  # also of a pin that only toggles
        self.freq_b: float | None = None
        self._driving = set()  # the channels that hold their pin, which another timer or the SPI can use too
        hooks = cpu.write_hooks
        for key in ("tccra", "tccrb", "tcnt", "ocra", "ocrb", "icr", "timsk"):
            hooks[self.regs[key]] = self._make_write_hook(key, 0)
            if key == "tcnt" and self.bits == 16:
                hooks[self.regs[key] + 1] = self._make_write_hook(key, 1)
        hooks[tifr] = self._write_tifr
        cpu.read_hooks[tifr] = self._read_tifr
        cpu.read_hooks[self.regs["tcnt"]] = self._read_tcnt_low
        if self.bits == 16:
            cpu.read_hooks[self.regs["tcnt"] + 1] = self._read_tcnt_high

    # ── register hooks ───────────────────────────────────────────────────────
    def _make_write_hook(self, key, byte_index: int):
        def hook(value, old, addr, mask):
            self.sync()
            data = self.cpu.data
            data[addr] = (data[addr] & ~mask) | (value & mask)
            if key == "timsk":
                for irq in self._irqs:
                    self.cpu.update_interrupt_enable(irq, data[addr])
                self._schedule_interrupt()
            elif key != "tcnt":
                self._config_changed()
            elif byte_index == 0:  # the high byte waits for the low one
                self.tcnt = self._value("tcnt")
                self.counting_up = self.counting_up or not self.tcnt
                self._written = True
                self._schedule_interrupt()
            return True
        return hook

    def _value(self, key: str) -> int:
        data, reg = self.cpu.data, self.regs[key]
        return data[reg] | data[reg + 1] << 8 if self.bits == 16 else data[reg]

    def _read_tcnt_low(self, addr) -> int:
        # Within one tick nothing changed.
        if self.cpu.cycles - self._last_cycle + self.phase >= self.div:
            self.sync()
        counter = self.tcnt
        self._latched_tcnt_high = counter >> 8
        self._share()
        return counter & 0xFF

    def _share(self) -> None:
        """Let the core read timer 0 on its own until the next stop."""
        cpu = self.cpu
        if self.number == 0 and self.mode == "fast" and self.div and not cpu.data[self._timsk] & 0x06:
            now = self._last_cycle - self.phase
            cpu.timer_start, cpu.timer_end = now - self.tcnt * self.div, now + self.left * self.div
            cpu.timer_div, cpu.timer_count, cpu.timer_flags = self.div, self.regs["tcnt"], self.regs["tifr"]

    def _read_tcnt_high(self, addr) -> int:
        return self._latched_tcnt_high

    def _read_tifr(self, addr) -> int:
        if self.cpu.cycles - self._last_cycle + self.phase >= self.div:
            self.sync()
        return self.cpu.data[addr]

    def _write_tifr(self, value, old, addr, mask):
        # Writing 1s clears the corresponding flags (and queued interrupts).
        self.sync()
        cpu = self.cpu
        cpu.data[self.regs["tifr"]] &= ~value & mask & 0xFF
        for irq in self._irqs:
            cpu.clear_interrupt_by_flag(irq, value)
        self._schedule_interrupt()
        return True

    # ── configuration ────────────────────────────────────────────────────────
    def _config_changed(self) -> None:
        cpu = self.cpu
        data = cpu.data
        tccra = data[self.regs["tccra"]]
        tccrb = data[self.regs["tccrb"]]
        # WGMn2, and on timer 1 WGM13 too, are bits 3 and 4 of TCCRnB.
        wgm = (tccrb >> 1) & (0x0C if self.bits == 16 else 0x04) | (tccra & 0x3)
        self.mode, top, self.pwm = (WGM16 if self.bits == 16 else WGM8)[wgm]
        self.top_src = top if isinstance(top, str) else "fixed"
        self.top = self._value(top) if isinstance(top, str) else top
        self.ocr_a, self.ocr_b = self._value("ocra"), self._value("ocrb")
        self.com_a = (tccra >> 6) & 0x3
        self.com_b = (tccra >> 4) & 0x3
        # COM=1 (toggle) is reserved for channel B in PWM modes and for channel
        # A unless the mode marks toggle use.
        if self.pwm and self.com_b == 1:
            self.com_b = 0
        if self.pwm and self.com_a == 1 and not (self.bits == 16 and wgm in (9, 11, 14, 15)) and not (self.bits == 8 and wgm in (5, 7)):
            # toggle only valid in the OCToggle modes; treat as normal non-pwm
            self.com_a = 0
        self.div = self.dividers.get(tccrb & 0x7, 0)
        self._settle(self.pwm)
        self._update_outputs()
        self._schedule_interrupt()

    def _settle(self, buffered: bool) -> None:
        """Let the counter go by the registers. ``buffered``: new compare values wait for their place in the period."""
        self.dual = self.mode in ("phase", "phasefreq")
        self.counting_up = self.counting_up or not self.dual
        self.phase = self.phase % self.div if self.div else 0
        self.waits = buffered and self.match != (self.ocr_a, self.ocr_b)
        if not self.waits:
            self.match = self.ocr_a, self.ocr_b
        self.limit = self.match[0] if self.top_src == "ocra" else self.top

    def _schedule_interrupt(self) -> None:
        """Stop the CPU batch at the next stop while an interrupt is on, so that tone() and Servo keep their timing."""
        self.cpu.clear_clock_event(self._interrupt_clock)
        if self.number == 0:
            self.cpu.timer_end = 0  # its registers changed
        self._plan()
        if self.div and self.cpu.data[self._timsk] & self._timed:
            self.cpu.add_clock_event(self._interrupt_clock, self.left * self.div - self.phase)

    def _on_interrupt_clock(self) -> None:
        self.sync()
        self._schedule_interrupt()

    # ── PWM/output modelling ─────────────────────────────────────────────────
    def _update_outputs(self) -> None:
        """Recompute per-channel duty/frequency and drive pin overrides."""
        top = self.top
        period = 2 * top if self.dual else top + 1
        for ch, com, ocr in (("a", self.com_a, self.ocr_a), ("b", self.com_b, self.ocr_b)):
            duty = None
            freq = None
            if self.div and com == 1:  # the pin changes at every match, which is once in a period
                if ocr <= top and period:
                    freq = self.base_freq / (2 * self.div * period)
            elif self.div and self.pwm and com and top > 0:
                duty = min(1.0, ocr / top if self.dual else (ocr + 1) / (top + 1))
                freq = self.base_freq / (self.div * period)
                if com == 3:  # inverting
                    duty = 1.0 - duty
            if ch == "a":
                self.duty_a, self.freq_a = duty, freq
            else:
                self.duty_b, self.freq_b = duty, freq
            self._drive(ch, duty is not None or freq is not None)

    def _drive(self, ch: str, on: bool) -> None:
        """Take a channel's pin, or give it back to the port."""
        pin = self.pin_a if ch == "a" else self.pin_b
        port = pin and self.ports.get(pin[0])
        if port is None:
            return
        if on:
            self._driving.add(ch)
            port.timer_override(pin[1], 1)
        elif ch in self._driving:
            self._driving.discard(ch)
            port.timer_override(pin[1], 0)
        if self.on_output is not None:
            self.on_output(self, ch)

    # set by the machine: callback(timer, channel) for PWM/frequency events
    on_output = None
    base_freq = 16_000_000

    # ── batch stepping ───────────────────────────────────────────────────────
    def sync(self) -> None:
        now = self.cpu.cycles
        phase = self.phase + now - self._last_cycle
        self._last_cycle = now
        div = self.div
        if not div:
            self.phase = 0
        elif phase < div:
            self.phase = phase
        else:
            ticks, self.phase = divmod(phase, div)
            if ticks < self.left:
                self.left -= ticks
                self.tcnt += ticks if self.counting_up else -ticks
            else:
                self._advance(ticks)

    def _advance(self, ticks: int) -> None:
        while ticks >= self.left:
            period = max(1, 2 * self.limit if self.dual else self.limit + 1)
            if ticks >= 2 * period and self.tcnt <= self.limit and not self.waits and not self._written:
                ticks = ticks % period + period  # one whole period sets every flag that more of them would
            ticks -= self.left
            self.tcnt += self.left - 1 if self.counting_up else 1 - self.left
            self._leave_stop()
            self._plan()
        self.left -= ticks
        self.tcnt += ticks if self.counting_up else -ticks

    def _plan(self) -> None:
        """Find the next stop. A match whose flag is set already and that starts no interrupt is none."""
        at, data = self.tcnt, self.cpu.data
        flags = data[self.regs["tifr"]] & ~data[self._timsk]
        if self._written or self.dual and not at:
            self.left = 1
        elif self.counting_up:
            stop = self.limit if at <= self.limit else self.max  # above its top it runs on to the end
            for flag, match in zip((0x02, 0x04), self.match):
                if at <= match < stop and not flags & flag:
                    stop = match
            self.left = stop - at + 1
        else:
            stop = 1
            for flag, match in zip((0x02, 0x04), self.match):
                if stop < match <= at and not flags & flag:
                    stop = match
            self.left = at - stop + 1

    def _leave_stop(self) -> None:
        """Take the counter one tick on from a stop, and set the flags of what was there."""
        at, mode, flags, load = self.tcnt, self.mode, 0, False
        # A write to TCNTn makes the next match miss, and with it a top that a register holds. A sketch often writes 0
        # while a new top still waits: there it starts at once.
        at_top = self.counting_up and at == self.limit and not (self._written and at and self.top_src != "fixed")
        if not self._written:
            flags = 0x02 * (at == self.match[0]) | 0x04 * (at == self.match[1])
        self._written = False
        if self.dual and not at:  # the bottom
            flags |= 0x01
            load = mode == "phasefreq"
        if at_top and self.top_src == "icr":
            flags |= 0x20
        if at_top and self.dual:
            load = load or mode == "phase"
            self.tcnt = max(0, at - 1)
            self.counting_up = self.tcnt == 0
        elif at_top or at >= self.max and self.counting_up:
            self.tcnt = 0
            load = mode == "fast"
            if at == self.max and mode != "fast" and not self.dual or at_top and mode == "fast":
                flags |= 0x01
        elif self.counting_up:
            self.tcnt = at + 1
        else:
            self.tcnt = at - 1
            self.counting_up = self.tcnt == 0
        if load and self.waits:
            self._settle(False)
        for irq in self._irqs:
            if flags & irq[2]:
                self.cpu.set_interrupt_flag(irq)

    def pause(self) -> None:
        """The chip stops the timer's clock in its deeper kinds of sleep."""
        self.sync()
        self.div = 0
        self._schedule_interrupt()

    def resume(self) -> None:
        self.sync()
        self._config_changed()

    def reset(self) -> None:
        self.tcnt = 0
        self.phase = 0
        self.match, self._written = (0, 0), False
        self._last_cycle = self.cpu.cycles
        self._latched_tcnt_high = 0
        self.counting_up = True
        self.cpu.data[self.regs["tifr"]] = 0
        self._config_changed()


# ── USART0 ───────────────────────────────────────────────────────────────────

UCSRA_RXC, UCSRA_TXC, UCSRA_UDRE, UCSRA_U2X = 0x80, 0x40, 0x20, 0x02
UCSRB_RXCIE, UCSRB_TXCIE, UCSRB_UDRIE, UCSRB_RXEN, UCSRB_TXEN, UCSRB_UCSZ2 = 0x80, 0x40, 0x20, 0x10, 0x08, 0x04
UCSRC_UCSZ1, UCSRC_UCSZ0, UCSRC_USBS, UCSRC_UPM1 = 0x04, 0x02, 0x08, 0x20


class AVRUSART:
    """USART0 with interrupt-driven TX/RX, baud tracking and byte timing."""

    def __init__(self, cpu, freq_hz: int):
        self.cpu = cpu
        self.freq = freq_hz
        self.on_byte_tx = None      # callback(int byte)
        self.on_config = None       # callback(baud:int)
        self.rx_queue: deque[int] = deque(maxlen=4096)
        self.rx_busy = False
        self.rx_byte = 0
        data = cpu.data
        data[UCSR0A] = UCSRA_UDRE
        data[UCSR0C] = UCSRC_UCSZ1 | UCSRC_UCSZ0
        self.RXC = (VEC["USART_RX"], UCSR0A, UCSRA_RXC, UCSR0B, UCSRB_RXCIE, False)
        self.UDRE = (VEC["USART_UDRE"], UCSR0A, UCSRA_UDRE, UCSR0B, UCSRB_UDRIE, False)
        self.TXC = (VEC["USART_TX"], UCSR0A, UCSRA_TXC, UCSR0B, UCSRB_TXCIE, False)
        hooks = cpu.write_hooks
        cpu.read_hooks[UDR0] = self._read_udr
        hooks[UCSR0A] = self._write_ucsr_a
        hooks[UCSR0B] = self._write_ucsr_b
        hooks[UCSR0C] = self._write_ucsr_c
        hooks[UBRR0L] = self._write_ubrr
        hooks[UBRR0H] = self._write_ubrr
        hooks[UDR0] = self._write_udr

    # hooks -------------------------------------------------------------------
    def _read_udr(self, addr):
        result = self.rx_byte
        self.rx_byte = 0
        self.cpu.clear_interrupt(self.RXC)
        return result

    def _write_ucsr_a(self, value, old, addr, mask):
        self.cpu.data[UCSR0A] = value & (UCSRA_U2X)  # read-only status bits
        self.cpu.clear_interrupt_by_flag(self.TXC, value)
        if (value & UCSRA_U2X) != (old & UCSRA_U2X):
            if self.on_config:
                self.on_config(self.baud)
        return True

    def _write_ucsr_b(self, value, old, addr, mask):
        cpu = self.cpu
        cpu.data[UCSR0B] = value
        cpu.update_interrupt_enable(self.RXC, value)
        cpu.update_interrupt_enable(self.UDRE, value)
        cpu.update_interrupt_enable(self.TXC, value)
        if (value & UCSRB_TXEN) and not (old & UCSRB_TXEN):
            cpu.set_interrupt_flag(self.UDRE)
        if self.on_config and ((value & UCSRB_RXEN) != (old & UCSRB_RXEN) or (value & UCSRB_TXEN) != (old & UCSRB_TXEN)):
            self.on_config(self.baud)
        return True

    def _write_ucsr_c(self, value, old, addr, mask):
        self.cpu.data[UCSR0C] = value
        if self.on_config:
            self.on_config(self.baud)
        return True

    def _write_ubrr(self, value, old, addr, mask):
        data = self.cpu.data
        if addr == UBRR0L:
            data[UBRR0L] = value
        else:
            data[UBRR0H] = value & 0x0F
        if self.on_config:
            self.on_config(self.baud)
        return True

    def _write_udr(self, value, old, addr, mask):
        cpu = self.cpu
        cpu.clear_interrupt(self.TXC)
        cpu.clear_interrupt(self.UDRE)
        if self.on_byte_tx is not None:
            self.on_byte_tx(value)
        cpu.add_clock_event(self._tx_done, self.cycles_per_char)
        return True

    def _tx_done(self):
        cpu = self.cpu
        cpu.set_interrupt_flag(self.UDRE)
        cpu.set_interrupt_flag(self.TXC)

    # external ----------------------------------------------------------------
    def feed(self, byte: int) -> None:
        """Host sends a byte to the emulated UART."""
        if not (self.cpu.data[UCSR0B] & UCSRB_RXEN) or len(self.rx_queue) == self.rx_queue.maxlen:
            return
        self.rx_queue.append(byte)
        if not self.rx_busy:
            self.rx_busy = True
            self.cpu.add_clock_event(self._rx_deliver, self.cycles_per_char)

    def _rx_deliver(self):
        if not self.rx_queue:
            self.rx_busy = False
            return
        if not (self.cpu.data[UCSR0B] & UCSRB_RXEN):
            self.rx_queue.clear()
            self.rx_busy = False
            return
        value = self.rx_queue.popleft()
        if not (self.cpu.data[UCSR0A] & UCSRA_RXC):
            self.rx_byte = value
            self.cpu.set_interrupt_flag(self.RXC)
        self.rx_busy = bool(self.rx_queue)
        if self.rx_busy:
            self.cpu.add_clock_event(self._rx_deliver, self.cycles_per_char)

    # properties ----------------------------------------------------------------
    @property
    def ubrr(self) -> int:
        data = self.cpu.data
        return (data[UBRR0H] << 8) | data[UBRR0L]

    @property
    def multiplier(self) -> int:
        return 8 if self.cpu.data[UCSR0A] & UCSRA_U2X else 16

    @property
    def baud(self) -> int:
        if self.ubrr == 0:
            return 0
        return self.freq // (self.multiplier * (self.ubrr + 1))

    @property
    def cycles_per_char(self) -> int:
        bits = self.bits_per_char + 1 + (2 if self.cpu.data[UCSR0C] & UCSRC_USBS else 1)
        return max(1, (self.ubrr + 1) * self.multiplier * bits)

    @property
    def bits_per_char(self) -> int:
        ucsz = ((self.cpu.data[UCSR0C] >> 1) & 0x3) | (self.cpu.data[UCSR0B] & UCSRB_UCSZ2)
        return (5, 6, 7, 8, 9, 9, 9, 9)[ucsz] if ucsz < 8 else 9

    def reset(self) -> None:
        data = self.cpu.data
        data[UCSR0A] = UCSRA_UDRE
        data[UCSR0B] = 0
        data[UCSR0C] = UCSRC_UCSZ1 | UCSRC_UCSZ0
        self.rx_queue.clear()
        self.rx_busy = False
        self.rx_byte = 0


# ── ADC ──────────────────────────────────────────────────────────────────────

ADCSRA_ADPS = 0x07
ADCSRA_ADSC = 0x40
ADCSRA_ADIF = 0x10
ADCSRA_ADIE = 0x08
ADCSRA_ADEN = 0x80
ADMUX_REF = 0xC0
ADMUX_ADLAR = 0x20
ADMUX_MUX = 0x1F


class AVRADC:
    """10-bit ADC with mux, references and completion interrupt."""

    ADCL, ADCH, ADCSRA, ADCSRB, ADMUX, VECTOR = ADCL, ADCH, ADCSRA, ADCSRB, ADMUX, VEC["ADC"]

    def __init__(self, cpu, freq_hz: int):
        self.cpu = cpu
        self.freq = freq_hz
        self.on_complete = None
        self.read_analog = None  # callback(channel:int) -> volts (0..5)
        self._irq = (self.VECTOR, self.ADCSRA, ADCSRA_ADIF, self.ADCSRA, ADCSRA_ADIE, False)
        hooks = cpu.write_hooks
        hooks[self.ADCSRA] = self._write_adcsra
        hooks[self.ADCSRB] = self._write_simple
        hooks[self.ADMUX] = self._write_simple

    def _write_simple(self, value, old, addr, mask):
        self.cpu.data[addr] = (self.cpu.data[addr] & ~mask) | (value & mask)
        return True

    def _write_adcsra(self, value, old, addr, mask):
        cpu = self.cpu
        data = cpu.data
        data[self.ADCSRA] = (data[self.ADCSRA] & ~mask) | (value & mask)
        cpu.clear_interrupt_by_flag(self._irq, value)
        if value & ADCSRA_ADSC and data[self.ADCSRA] & ADCSRA_ADEN:
            cpu.add_clock_event(self._complete, self.conversion_cycles())
        return True

    def conversion_cycles(self) -> int:
        data = self.cpu.data
        adps = data[self.ADCSRA] & ADCSRA_ADPS
        div = (2, 2, 4, 8, 16, 32, 64, 128)[adps]
        adc_clock = max(1, self.freq // div)
        return max(1, (13 * self.freq) // adc_clock)

    def _complete(self):
        cpu = self.cpu
        data = cpu.data
        data[self.ADCSRA] &= ~ADCSRA_ADSC & 0xFF
        data[self.ADCSRA] |= ADCSRA_ADIF
        mux = data[self.ADMUX] & ADMUX_MUX
        value = self._convert(mux)
        if data[self.ADMUX] & ADMUX_ADLAR:
            data[self.ADCL] = (value << 6) & 0xFF
            data[self.ADCH] = value >> 2
        else:
            data[self.ADCL] = value & 0xFF
            data[self.ADCH] = (value >> 8) & 0x03
        if self.on_complete:
            self.on_complete(value)
        if data[self.ADCSRA] & ADCSRA_ADIE:
            cpu.set_interrupt_flag(self._irq)

    def _convert(self, mux: int) -> int:
        # REFS1:0 — 00: AREF pin (emulated at 5 V), 01: AVcc, 10/11: 1.1 V bandgap
        ref = (self.cpu.data[self.ADMUX] & ADMUX_REF) >> 6
        vref = (5.0, 5.0, 1.1, 1.1)[ref]
        if mux <= 7:
            volts = 0.0
            if self.read_analog is not None:
                volts = self.read_analog(mux)
            counts = int(round((volts / vref) * 1023))
        elif mux == 0x08:  # temperature sensor ≈ 25 °C
            counts = 314
        elif mux == 0x0E:  # 1.1V bandgap
            counts = int(round((1.1 / vref) * 1023))
        elif mux == 0x0F:  # GND
            counts = 0
        else:
            counts = 0
        return max(0, min(1023, counts))

    def reset(self) -> None:
        self.cpu.data[self.ADCSRA] = 0
        self.cpu.data[self.ADMUX] = 0


# ── EEPROM ───────────────────────────────────────────────────────────────────

EECR_EERE, EECR_EEPE, EECR_EEMPE, EECR_EERIE = 0x01, 0x02, 0x04, 0x08


class AVREEPROM:
    """EEPROM with the EEMPE→EEPE write sequence and ready interrupt."""

    EECR, EEDR, EEARL, EEARH, VECTOR, BYTES = EECR, EEDR, EEARL, EEARH, VEC["EE_READY"], 1024

    def __init__(self, cpu, freq_hz: int):
        self.cpu = cpu
        self.freq = freq_hz
        self.mem = bytearray(b"\xff" * self.BYTES)  # an empty one is all ones
        hooks = cpu.write_hooks
        hooks[self.EECR] = self._write_eecr
        hooks[self.EEDR] = self._write_simple
        hooks[self.EEARL] = self._write_simple
        hooks[self.EEARH] = self._write_simple

    def _write_simple(self, value, old, addr, mask):
        self.cpu.data[addr] = value & mask
        return True

    def _write_eecr(self, value, old, addr, mask):
        cpu = self.cpu
        data = cpu.data
        value = data[self.EECR] & ~mask | value & mask
        armed, writing = data[self.EECR] & EECR_EEMPE, data[self.EECR] & EECR_EEPE
        address = (data[self.EEARL] | data[self.EEARH] << 8) % len(self.mem)
        if value & EECR_EERE and not writing:
            data[self.EEDR] = self.mem[address]
        if value & EECR_EEPE and armed and not writing:
            self.mem[address] = data[self.EEDR]
            writing = EECR_EEPE
            value &= ~EECR_EEMPE
            cpu.add_clock_event(self._write_done, (34 * self.freq) // 10000)
        data[self.EECR] = value & ~(EECR_EERE | EECR_EEPE) | writing  # only the chip itself ends a write
        return True

    def _write_done(self):
        cpu = self.cpu
        cpu.data[self.EECR] &= ~EECR_EEPE & 0xFF
        if cpu.data[self.EECR] & EECR_EERIE:
            cpu.queue_interrupt((self.VECTOR, self.EECR, 0, self.EECR, EECR_EERIE, False))


# ── SPI (master) ─────────────────────────────────────────────────────────────

SPCR_SPE, SPCR_SPIE, SPCR_MSTR = 0x40, 0x80, 0x10
SPCR_DORD, SPCR_CPOL, SPCR_CPHA = 0x20, 0x08, 0x04
SPSR_SPIF, SPSR_SPI2X = 0x80, 0x01
SPI_MOSI, SPI_MISO, SPI_SCK = 3, 4, 5  # bits of port B
_PORT_RELEASE, _PORT_HIGH, _PORT_LOW = 0, 2, 3  # AVRIOPort.timer_override modes


class AVRSPI:
    """Master-mode SPI on the MOSI, MISO and SCK pins, with a configurable clock."""

    SHARES = True  # whole bytes also reach several chips on one bus, and chips that answer

    def __init__(self, cpu, freq_hz: int, port: AVRIOPort):
        self.cpu = cpu
        self.freq = freq_hz
        self.port = port
        self._irq = (VEC["SPI_STC"], SPSR, SPSR_SPIF, SPCR, SPCR_SPIE, False)
        self._done = self._finish
        self._ends = self._answer = 0  # when the byte on its way is through, and what came back
        self.moving = False  # its own pin changes always reach the circuit
        self.sink = None  # set by the engine: collects whole bytes for a display that is alone on MOSI and SCK
        self.exchange = None  # set by the engine: sends a byte to the chips that share the bus, and gives their answer
        self.sent = None  # the newest byte, until the engine takes it
        hooks = cpu.write_hooks
        hooks[SPDR] = self._write_spdr
        hooks[SPCR] = self._write_spcr
        hooks[SPSR] = self._write_spsr

    def _set(self, pin, level) -> None:
        self.port.timer_override(pin, _PORT_HIGH if level else _PORT_LOW)

    def _write_spcr(self, value, old, addr, mask):
        self.cpu.data[SPCR] = value
        if value & SPCR_SPE and value & SPCR_MSTR:
            self._set(SPI_SCK, value & SPCR_CPOL)
            if not old & SPCR_SPE:
                self._set(SPI_MOSI, 1)
        elif old & SPCR_SPE:
            self.port.timer_override(SPI_SCK, _PORT_RELEASE)
            self.port.timer_override(SPI_MOSI, _PORT_RELEASE)
        self.cpu.update_interrupt_enable(self._irq, value)
        return True

    def _write_spsr(self, value, old, addr, mask):
        self.cpu.data[SPSR] = self.cpu.data[SPSR] & SPSR_SPIF | value & SPSR_SPI2X
        return True

    def _write_spdr(self, value, old, addr, mask):
        cpu = self.cpu
        if not (cpu.data[SPCR] & SPCR_SPE):
            return True
        if self._ends:
            if cpu.cycles < self._ends:
                return True  # the last byte is still on its way, and the chip drops this one
            cpu.clear_clock_event(self._done)  # due already: the processor looks at its events every 16 instructions
            self._finish()
        cpu.clear_interrupt(self._irq)
        self.sent = value
        cycles = self.byte_cycles()
        self._ends = cpu.cycles + cycles
        if self.sink is not None:
            self.sink.append(value)
            self._answer = 0xFF if self.port.pin_input >> SPI_MISO & 1 else 0
        elif self.exchange is not None and not self.lowest_first:
            answer = self.exchange(value)
            self._answer = answer if answer is not None else 0xFF if self.port.pin_input >> SPI_MISO & 1 else 0
        else:
            self._answer = self._shift(value)
        cpu.add_clock_event(self._done, cycles)
        return True

    @property
    def lowest_first(self) -> bool:
        return bool(self.cpu.data[SPCR] & SPCR_DORD)

    def _shift(self, value) -> int:
        # shortcut: the eight clock edges come at once as the byte starts, spread them out for parts that time them.
        control = self.cpu.data[SPCR]
        idle, late = control & SPCR_CPOL, control & SPCR_CPHA
        response = 0
        for step in range(8):
            shift = step if control & SPCR_DORD else 7 - step
            if late:
                self._set(SPI_SCK, not idle)
            self._set(SPI_MOSI, value >> shift & 1)
            response |= (self.port.pin_input >> SPI_MISO & 1) << shift
            if not late:
                self._set(SPI_SCK, not idle)
            self._set(SPI_SCK, idle)
        return response

    def _finish(self) -> None:
        self._ends = 0
        self.cpu.data[SPDR] = self._answer
        self.cpu.set_interrupt_flag(self._irq)

    def byte_cycles(self) -> int:
        data = self.cpu.data
        spr = data[SPCR] & 0x03
        div = (4, 16, 64, 128)[spr]
        if data[SPSR] & SPSR_SPI2X:
            div //= 2
        return max(1, (8 * div))

    def reset(self) -> None:
        self._ends = 0
        self.cpu.data[SPCR] = 0
        self.cpu.data[SPSR] = 0


# ── TWI (I2C master) ─────────────────────────────────────────────────────────

TWCR_TWINT, TWCR_TWEA, TWCR_TWSTA, TWCR_TWSTO, TWCR_TWEN, TWCR_TWIE = 0x80, 0x40, 0x20, 0x10, 0x04, 0x01


class AVRTWI:
    """Two-wire interface as the bus master. Each step takes its time on the wire, then sets TWINT and raises
    the interrupt that Arduino's Wire library runs on."""

    def __init__(self, cpu, bus_lookup):
        self.cpu = cpu
        # bus_lookup: callback() -> I2CBus | None (resolved from the wiring)
        self.bus_lookup = bus_lookup
        self.status = 0xF8
        self._started = False
        self._step = None  # what the bus is busy with
        self._byte = 0
        self.sent = None  # the newest byte on the wire, until the engine takes it
        self._irq = (VEC["TWI"], TWCR, TWCR_TWINT, TWCR, TWCR_TWIE, True)
        self._done = self._finish
        hooks = cpu.write_hooks
        cpu.read_hooks[TWSR] = self._read_twsr
        hooks[TWCR] = self._write_twcr
        hooks[TWAR] = self._write_simple
        hooks[TWAMR] = self._write_simple
        hooks[TWBR] = self._write_simple

    def _write_simple(self, value, old, addr, mask):
        self.cpu.data[addr] = value & mask
        return True

    def _read_twsr(self, addr):
        return (self.status & 0xF8) | (self.cpu.data[TWSR] & 0x03)

    @property
    def _bus(self):
        return self.bus_lookup() if self.bus_lookup else None

    def _bit_cycles(self) -> int:
        data = self.cpu.data
        return 16 + 2 * data[TWBR] * 4 ** (data[TWSR] & 0x03)

    def _write_twcr(self, value, old, addr, mask):
        cpu = self.cpu
        data = cpu.data
        kept = data[TWCR] & TWCR_TWINT
        data[TWCR] = value & (TWCR_TWEA | TWCR_TWSTA | TWCR_TWSTO | TWCR_TWEN | TWCR_TWIE) | kept
        if value & TWCR_TWINT:
            cpu.clear_interrupt(self._irq)
        if not value & TWCR_TWEN:
            self._stop()
            cpu.clear_clock_event(self._done)
            self._step = None
        elif value & TWCR_TWINT and self._step is None:
            if value & TWCR_TWSTO:
                self._stop()
                data[TWCR] &= ~TWCR_TWSTO & 0xFF
            if value & TWCR_TWSTA:
                self._begin("start", 1)
            elif not value & TWCR_TWSTO and self._started:
                self._byte = self.sent = data[TWDR]
                self._begin("byte", 9)
        cpu.update_interrupt_enable(self._irq, data[TWCR])
        return True

    def _begin(self, step, bits) -> None:
        self._step = step
        self.cpu.add_clock_event(self._done, bits * self._bit_cycles())

    def _stop(self) -> None:
        if self._started and (bus := self._bus) is not None:
            bus.stop()
        self._started = False
        self.status = 0xF8

    def _finish(self) -> None:
        step, self._step = self._step, None
        data, bus = self.cpu.data, self._bus
        if step == "start":
            if bus is not None:
                (bus.restart if self._started else bus.start)()
            self.status = 0x10 if self._started else 0x08
            self._started = True
        elif self.status in (0x08, 0x10):  # after a START comes the address. An empty bus answers with a NACK.
            ack = bus is not None and bus.write_address(self._byte)
            self.status = (0x40 if ack else 0x48) if self._byte & 1 else (0x18 if ack else 0x20)
        elif self.status in (0x40, 0x50):  # master receiver
            wanted = bool(data[TWCR] & TWCR_TWEA)
            data[TWDR] = self.sent = bus.read_byte(ack=wanted)[0] if bus is not None else 0xFF
            self.status = 0x50 if wanted else 0x58
        else:  # master transmitter
            self.status = 0x28 if bus is not None and bus.write_byte(self._byte) else 0x30
        self.cpu.set_interrupt_flag(self._irq)

    def reset(self) -> None:
        self._stop()
        self._step = None


# ── watchdog ─────────────────────────────────────────────────────────────────

WDT_WDIF, WDT_WDIE, WDT_WDE = 0x80, 0x40, 0x08


class AVRWatchdog:
    """Restarts the chip, or raises its interrupt to wake it up, when the sketch leaves it alone for too long."""

    CONTROL, VECTOR = WDTCSR, VEC["WDT"]

    def __init__(self, cpu, freq_hz: int, on_reset):
        self.cpu = cpu
        self.freq = freq_hz
        self.on_reset = on_reset
        self.timeout_cycles = 0
        self._due = self._expire
        self._irq = (self.VECTOR, self.CONTROL, WDT_WDIF, self.CONTROL, WDT_WDIE, False)
        cpu.write_hooks[self.CONTROL] = self._write_control
        cpu.watchdog = self

    def _write_control(self, value, old, addr, mask):
        cpu = self.cpu
        if value & WDT_WDIF:
            cpu.clear_interrupt(self._irq)
        cpu.data[addr] = cpu.data[addr] & WDT_WDIF | value & 0x6F  # the bit that allows a change clears itself
        prescaler = min(value & 7 | value >> 2 & 8, 9)
        self.timeout_cycles = (self.freq * 2048 << prescaler) // 128_000
        self.kick()
        return True

    def kick(self) -> None:
        self.cpu.clear_clock_event(self._due)
        if self.cpu.data[self.CONTROL] & (WDT_WDE | WDT_WDIE):
            self.cpu.add_clock_event(self._due, self.timeout_cycles)

    def _expire(self):
        data = self.cpu.data
        if not data[self.CONTROL] & WDT_WDIE:
            self.on_reset("watchdog")
            return
        self.cpu.set_interrupt_flag(self._irq)
        if data[self.CONTROL] & WDT_WDE:
            data[self.CONTROL] &= ~WDT_WDIE & 0xFF  # the next time restarts the chip
        self.kick()
