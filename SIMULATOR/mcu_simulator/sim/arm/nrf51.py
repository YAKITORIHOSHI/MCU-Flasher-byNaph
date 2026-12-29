"""The micro:bit: Nordic's nRF51822 with the peripherals that sketches use, and what is on the board around it.

Register addresses, bits and timings follow the nRF51 Series Reference Manual 3.0.1. Pin numbers are those of the board's
edge connector, which Arduino's core for the micro:bit uses as well.
"""

from __future__ import annotations

import os
from random import randrange

from ..avr.machine import UNO_3V3, UNO_GROUND, BoardPin
from .core import ARMCPU, FLASH_SIZE, IRQ0, PENDSV, RAM_SIZE, RAM_START, SVCALL, SYSTICK

PORT = "P0"
FREQUENCY = 16_000_000
# The edge connector: its number, the chip's pin, and what else hangs on it.
EDGE = {0: (3, "A0"), 1: (2, "A1"), 2: (1, "A2"), 3: (4, "A3 · LED column 1"), 4: (5, "A4 · LED column 2"), 5: (17, "Button A"),
        6: (12, "LED column 9"), 7: (11, "LED column 8"), 8: (18, ""), 9: (10, "LED column 7"), 10: (6, "A5 · LED column 3"),
        11: (26, "Button B"), 12: (20, ""), 13: (23, "SCK"), 14: (22, "MISO"), 15: (21, "MOSI"), 16: (16, "SS"),
        19: (0, "SCL"), 20: (30, "SDA")}
BUTTONS = {"A": 17, "B": 26}
ROWS, COLUMNS = (13, 14, 15), tuple(range(4, 13))
# Which light a column and a row reach: x and y, for the three rows of each column.
LIGHTS = (((0, 0), (4, 2), (2, 4)), ((2, 0), (0, 2), (4, 4)), ((4, 0), (2, 2), (0, 4)), ((4, 3), (1, 0), (0, 1)),
          ((3, 3), (3, 0), (1, 1)), ((2, 3), (3, 4), (2, 1)), ((1, 3), (1, 4), (3, 1)), ((0, 3), None, (4, 1)), ((1, 2), None, (3, 2)))
SCAN_CYCLES = FREQUENCY // 20  # enough for a few rounds of a sketch that lights one row after the other
USB_TX, USB_RX = 24, 25
ANALOG = {0: 26, 1: 27, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 7: 6}  # ADC input: chip pin
BAUD_RATES = 1200, 2400, 4800, 9600, 14400, 19200, 28800, 38400, 57600, 76800, 115200, 230400, 250000, 460800, 921600, 1000000


class Unit:
    """A peripheral: tasks that a sketch or another unit starts, events that it raises, and registers that only hold a value."""
    TASKS: dict[int, str] = {}
    EVENTS: tuple[int, ...] = ()

    def __init__(self, machine, address, irq):
        self.machine, self.cpu, self.address, self.irq = machine, machine.cpu, address, IRQ0 + irq
        self.planned = set()  # what it has asked the clock for
        self.reset()

    def reset(self) -> None:
        self.registers = {0xFFC: 1}
        self.events = dict.fromkeys(self.EVENTS, 0)
        self.wanted = 0  # the events that interrupt

    def __getitem__(self, offset) -> int:
        return self.registers.get(offset, 0)

    def raise_event(self, offset) -> None:
        self.events[offset] = 1
        if self.wanted >> (offset - 0x100) // 4 & 1:
            self.cpu.line(self.irq, True)
        self.machine.publish(self.address + offset)

    def _follow(self) -> None:
        self.cpu.line(self.irq, any(on and self.wanted >> (offset - 0x100) // 4 & 1 for offset, on in self.events.items()))

    def read(self, offset) -> int:
        if offset in self.events:
            return self.events[offset]
        if offset in (0x300, 0x304, 0x308):
            return self.wanted
        return self.registers.get(offset, 0)

    def write(self, offset, value) -> None:
        if offset in self.TASKS:
            if value & 1:
                getattr(self, self.TASKS[offset])()
        elif offset in self.events:
            self.events[offset] = value & 1
            self._follow()
        elif offset in (0x300, 0x304, 0x308):
            self.wanted = value if offset == 0x300 else self.wanted | value if offset == 0x304 else self.wanted & ~value
            self._follow()
        elif offset == 0xFFC and not value & 1:  # without power it forgets everything
            self.write(0x500, 0)
            for callback in self.planned:
                self.cpu.clear_clock_event(callback)
            self.reset()
            self.registers[offset] = 0
            self._follow()
        else:
            self.registers[offset] = value
            self.changed(offset, value)

    def changed(self, offset, value) -> None:
        """A register has a new value."""

    def later(self, callback, cycles) -> None:
        self.planned.add(callback)
        self.cpu.clear_clock_event(callback)
        self.cpu.add_clock_event(callback, max(1, round(cycles)))


class Clock(Unit):
    """The clocks and the power supply. Every clock runs as soon as it is asked for."""
    TASKS = {0x000: "_fast", 0x004: "_fast_off", 0x008: "_slow", 0x00C: "_slow_off", 0x010: "_calibrate", 0x078: "_nothing", 0x07C: "_nothing"}
    EVENTS = 0x100, 0x104, 0x10C, 0x110

    def reset(self):
        super().reset()
        self.registers |= {0x524: 3, 0x554: 3, 0x550: 0xFF}

    def _nothing(self):
        pass

    def _fast(self):
        self.registers |= {0x408: 1, 0x40C: 1 << 16 | 1}
        self.raise_event(0x100)

    def _fast_off(self):
        self.registers |= {0x408: 0, 0x40C: 0}

    def _slow(self):
        self.registers |= {0x414: 1, 0x418: 1 << 16 | self[0x518] & 3}
        self.raise_event(0x104)

    def _slow_off(self):
        self.registers |= {0x414: 0, 0x418: 0}

    def _calibrate(self):
        self.raise_event(0x10C)


class Gpio:
    """The 31 pins. It has the names that the engine knows from a port of the Uno's chip."""
    OUT, IN, DIR, CONFIG = 0x504, 0x510, 0x514, 0x700
    released = 0

    def __init__(self, machine):
        self.machine = machine
        self.listeners = []
        self.pressed = 0  # held LOW by the buttons of the board
        self.shown = (0.0,) * 25  # what lights() found last
        self.reset()

    def reset(self) -> None:
        self.out = self.dir = self.last_ddr = self.last_output = 0
        self.config = [2] * 32
        self.inputs = 0xFFFFFFFF
        self.override_mask = self.override = 0  # pins that a unit drives, and how
        self.scan = {}  # LED drive: how many cycles it stood
        self.scan_key, self.scan_from = 0, self.machine.cpu.cycles

    @property
    def level(self) -> int:
        """What the pins carry, seen from the chip."""
        return self.last_output & self.last_ddr | self.inputs & ~self.pressed & ~self.last_ddr

    def read(self, offset) -> int:
        if offset == self.IN:
            return self.level & 0x7FFFFFFF
        if offset in (self.OUT, 0x508, 0x50C):
            return self.out
        if offset in (self.DIR, 0x518, 0x51C):
            return self.dir
        return self.config[(offset - self.CONFIG) // 4] if 0x700 <= offset < 0x780 else 0

    def write(self, offset, value) -> None:
        look = 0
        if offset == 0x508:
            self.out |= value
        elif offset == 0x50C:
            self.out &= ~value
        elif offset == self.OUT:
            self.out = value
        elif offset == self.DIR:
            self.dir = value
        elif offset == 0x518:
            self.dir |= value
        elif offset == 0x51C:
            self.dir &= ~value
        elif 0x700 <= offset < 0x780:
            pin = (offset - self.CONFIG) // 4
            if (self.config[pin] ^ value) & 0xC and not value & 1:
                look = 1 << pin  # another pull resistor
            self.config[pin] = value
            self.dir = self.dir & ~(1 << pin) | (value & 1) << pin
        self.refresh(look)

    def refresh(self, look=0) -> None:
        """Bring what the registers and units want to the pins. A pin that a unit drives is an output."""
        ddr = self.dir | self.override_mask
        output = self.out & ~self.override_mask | self.override & self.override_mask
        old, turned = self.last_output, ddr ^ self.last_ddr | look
        if output == old and not turned:
            return
        before = self.level
        self.last_output, self.last_ddr = output, ddr
        self._note_scan()
        if look or turned:
            old ^= (turned | look) & ~(output ^ old)  # the engine looks at a pin that has changed
        for listener in self.listeners:
            listener(output, old)
        self.machine.gpiote.moved(before ^ self.level)

    def drive(self, pin, level) -> None:
        """A unit takes a pin over, or gives it back with None."""
        bit = 1 << pin
        if level is None:
            self.override_mask &= ~bit
        else:
            self.override_mask |= bit
            self.override = self.override | bit if level else self.override & ~bit
        self.refresh()

    def set_pin(self, pin, level) -> None:
        before = self.level
        self.inputs = self.inputs | 1 << pin if level else self.inputs & ~(1 << pin)
        if changed := before ^ self.level:
            self.machine.gpiote.moved(changed)

    # ── the LED matrix ───────────────────────────────────────────────────────
    def _note_scan(self) -> None:
        """Remember how long the rows and columns stood as they did. A sketch lights one row after the other."""
        rows = self.last_output & self.last_ddr & 0xE000
        key = rows | (~self.last_output & self.last_ddr & 0x1FF0) if rows else 0
        if key != self.scan_key:
            now = self.machine.cpu.cycles
            self.scan[self.scan_key] = self.scan.get(self.scan_key, 0) + now - self.scan_from
            self.scan_key, self.scan_from = key, now

    def lights(self) -> tuple:
        """How brightly each of the 25 lights was lit since the last look, row by row. A sketch that lights the rows in turn
        gives each a third of the time, which counts as full brightness."""
        now = self.machine.cpu.cycles
        if sum(self.scan.values()) + now - self.scan_from < SCAN_CYCLES:
            return self.shown
        seen, self.scan = self.scan, {}
        seen[self.scan_key] = seen.get(self.scan_key, 0) + now - self.scan_from
        self.scan_from = now
        whole = sum(seen.values())
        found = [0.0] * 25
        for key, cycles in seen.items():
            if key:
                for column, points in enumerate(LIGHTS):
                    if key >> COLUMNS[column] & 1:
                        for row, point in enumerate(points):
                            if point is not None and key >> ROWS[row] & 1:
                                found[point[1] * 5 + point[0]] += 3 * cycles / whole
        self.shown = tuple(min(1.0, level) for level in found)
        return self.shown


class Gpiote(Unit):
    TASKS = {4 * channel: f"_task{channel}" for channel in range(4)}
    EVENTS = 0x100, 0x104, 0x108, 0x10C, 0x17C

    def write(self, offset, value):
        if offset < 0x10:
            if value & 1:
                self._act(offset // 4)
        else:
            super().write(offset, value)

    def raise_event(self, offset):
        if offset == 0x17C:  # its bit is the highest one
            self.events[offset] = 1
            if self.wanted >> 31:
                self.cpu.line(self.irq, True)
            self.machine.publish(self.address + offset)
        else:
            super().raise_event(offset)

    def _follow(self):
        self.cpu.line(self.irq, any(on and self.wanted >> (31 if offset == 0x17C else (offset - 0x100) // 4) & 1
                                    for offset, on in self.events.items()))

    def _act(self, channel) -> None:
        config, gpio = self[0x510 + 4 * channel], self.machine.gpio
        if config & 3 == 3:
            pin, polarity = config >> 8 & 31, config >> 16 & 3
            gpio.drive(pin, {1: 1, 2: 0}.get(polarity, 1 - (gpio.override >> pin & 1)))

    def changed(self, offset, value):
        if 0x510 <= offset < 0x520:
            taken = {self[at] >> 8 & 31 for at in range(0x510, 0x520, 4) if self[at] & 3 == 3}
            gpio, pin = self.machine.gpio, value >> 8 & 31
            for other in range(32):
                if gpio.override_mask >> other & 1 and other not in taken and other not in self.machine.unit_pins:
                    gpio.drive(other, None)
            if value & 3 == 3:
                gpio.last_ddr |= 1 << pin
                gpio.drive(pin, value >> 20 & 1)

    def moved(self, pins) -> None:
        """These pins have another level now."""
        if not pins:
            return
        level, gpio = self.machine.gpio.level, self.machine.gpio
        for channel in range(4):
            config = self[0x510 + 4 * channel]
            if config & 3 == 1 and pins >> (config >> 8 & 31) & 1:
                polarity = config >> 16 & 3
                if polarity == 3 or polarity == (1 if level >> (config >> 8 & 31) & 1 else 2):
                    self.raise_event(0x100 + 4 * channel)
        for pin in range(31):
            if pins >> pin & 1 and (sense := gpio.config[pin] >> 16 & 3) and (sense == 2) == bool(level >> pin & 1):
                self.raise_event(0x17C)
                break


class Timer(Unit):
    """A TIMER, or an RTC with its own clock."""
    TASKS = {0x00: "_start", 0x04: "_stop", 0x08: "_count", 0x0C: "_clear", 0x10: "_shutdown",
             **{0x40 + 4 * index: f"_capture{index}" for index in range(4)}}
    EVENTS = 0x140, 0x144, 0x148, 0x14C

    def reset(self):
        super().reset()
        self.running, self.count, self.since = False, 0, 0

    @property
    def mask(self) -> int:
        return (0xFFFF, 0xFF, 0xFFFFFF, 0xFFFFFFFF)[self[0x508] & 3]

    @property
    def divider(self) -> int:
        return 1 << min(9, self[0x510] & 15)

    def now(self) -> int:
        if not self.running or self[0x504] & 1:
            return self.count
        return (self.count + (self.cpu.cycles - self.since) // self.divider) & self.mask

    def _settle(self) -> None:
        if self.running and not self[0x504] & 1:
            passed = (self.cpu.cycles - self.since) // self.divider
            self.count = (self.count + passed) & self.mask
            self.since += passed * self.divider

    def _start(self):
        if not self.running:
            self.running, self.since = True, self.cpu.cycles
            self._plan()

    def _stop(self):
        self._settle()
        self.running = False
        self.cpu.clear_clock_event(self._reach)

    def _shutdown(self):
        self._stop()
        self.count = 0

    def _clear(self):
        self.count, self.since = 0, self.cpu.cycles
        self._plan()

    def _count(self):
        if self[0x504] & 1 and self.running:
            self.count = (self.count + 1) & self.mask
            self._compare(self.count)

    def _capture(self, index):
        self.registers[0x540 + 4 * index] = self.now()

    _capture0, _capture1, _capture2, _capture3 = (lambda self, index=index: self._capture(index) for index in range(4))

    def changed(self, offset, value):
        if offset in (0x504, 0x508, 0x510) or 0x540 <= offset < 0x550:
            self._settle()
            self._plan()

    def _plan(self) -> None:
        """Wake at the next compare value that somebody looks at."""
        self.cpu.clear_clock_event(self._reach)
        if not self.running or self[0x504] & 1:
            return
        now, period = self.now(), self.mask + 1
        waits = [((self[0x540 + 4 * index] & self.mask) - now) % period or period for index in range(4)]
        self._goal = (now + min(waits)) & self.mask
        due = self.since + ((now - self.count) % period + min(waits)) * self.divider
        self.cpu.add_clock_event(self._reach, max(1, due - self.cpu.cycles))

    def _reach(self) -> None:
        self._settle()
        self._compare(self._goal)
        if self.running:
            self._plan()

    def _compare(self, value) -> None:
        shorts = self[0x200]
        for index in range(4):
            if self[0x540 + 4 * index] & self.mask == value:
                if shorts >> index & 1:
                    self.count = 0
                self.raise_event(0x140 + 4 * index)
                if shorts >> 8 + index & 1:
                    self._stop()


class Rtc(Unit):
    TASKS = {0x0: "_start", 0x4: "_stop", 0x8: "_clear", 0xC: "_near_overflow"}
    EVENTS = 0x100, 0x104, 0x140, 0x144, 0x148, 0x14C
    WIDTH = 1 << 24

    def reset(self):
        super().reset()
        self.running, self.count, self.since, self.routed = False, 0, 0, 0

    @property
    def divider(self) -> int:
        return (self[0x508] & 0xFFF) + 1

    def now(self) -> int:
        if not self.running:
            return self.count
        return (self.count + (self.cpu.cycles - self.since) * 32768 // (FREQUENCY * self.divider)) % self.WIDTH

    def _fast(self) -> None:
        """Let the processor read the running counter itself."""
        if self.running:
            self.cpu.counter_at, self.cpu.counter_from = self.address + 0x504, self.since
            self.cpu.counter_base, self.cpu.counter_div = self.count, self.divider
        elif self.cpu.counter_at == self.address + 0x504:
            self.cpu.counter_at = 0

    def _start(self):
        if not self.running:
            self.running, self.since = True, self.cpu.cycles
            self._fast()
            self._plan()

    def _stop(self):
        self.count = self.now()
        self.running = False
        self._fast()
        self.cpu.clear_clock_event(self._reach)

    def _set(self, count):
        self.count, self.since = count, self.cpu.cycles
        self._fast()
        self._plan()

    def _clear(self):
        self._set(0)

    def _near_overflow(self):
        self._set(self.WIDTH - 16)

    def read(self, offset):
        if offset == 0x504:
            return self.now()
        return self.routed if offset in (0x340, 0x344, 0x348) else super().read(offset)

    def write(self, offset, value):
        super().write(offset, value)
        if offset in (0x304, 0x308, 0x300):
            self._plan()

    def changed(self, offset, value):
        if offset in (0x340, 0x344, 0x348):
            self.routed = value if offset == 0x340 else self.routed | value if offset == 0x344 else self.routed & ~value
        if offset == 0x508 or offset >= 0x340:
            self._plan()

    def _plan(self) -> None:
        self.cpu.clear_clock_event(self._reach)
        if not self.running:
            return
        now, wanted = self.now(), self.wanted | self.routed
        waits = [self.WIDTH - now]
        if wanted & 1:
            waits.append(1)
        waits += [((self[0x540 + 4 * index] & self.WIDTH - 1) - now) % self.WIDTH or self.WIDTH for index in range(4) if wanted >> 16 + index & 1]
        ticks = (now - self.count) % self.WIDTH + min(waits)
        due = self.since + -(-ticks * FREQUENCY * self.divider // 32768)
        self.cpu.add_clock_event(self._reach, max(1, due - self.cpu.cycles))

    def _reach(self) -> None:
        now, wanted = self.now(), self.wanted | self.routed
        if wanted & 1:
            self.raise_event(0x100)
        if now == 0:
            self.raise_event(0x104)
        for index in range(4):
            if wanted >> 16 + index & 1 and self[0x540 + 4 * index] & self.WIDTH - 1 == now:
                self.raise_event(0x140 + 4 * index)
        self._plan()


class Uart(Unit):
    """UART0, which the board's USB chip passes on to the computer."""
    TASKS = {0x00: "_receive", 0x04: "_receive_off", 0x08: "_send", 0x0C: "_send_off", 0x1C: "_send_off"}
    EVENTS = 0x100, 0x104, 0x108, 0x11C, 0x124, 0x144

    def __init__(self, machine, address, irq):
        self.on_byte_tx = self.on_config = None
        super().__init__(machine, address, irq)

    def reset(self):
        super().reset()
        self.registers |= {0x508: 0xFFFFFFFF, 0x50C: 0xFFFFFFFF, 0x510: 0xFFFFFFFF, 0x514: 0xFFFFFFFF, 0x524: 0x04000000}
        self.sending = self.receiving = False
        self.waiting, self.box = [], []  # bytes from the computer, and those that the chip holds
        self.busy = False

    @property
    def baud(self) -> int:
        exact = self[0x524] * FREQUENCY / 2 ** 32
        return min(BAUD_RATES, key=lambda rate: abs(rate - exact))

    @property
    def byte_cycles(self) -> int:
        return round(10 * FREQUENCY / self.baud)

    def _send(self):
        self.sending = True

    def _send_off(self):
        self.sending = False

    def _receive(self):
        self.receiving = True
        self._pass_on()

    def _receive_off(self):
        self.receiving = False
        self.raise_event(0x144)

    def read(self, offset):
        if offset == 0x518:
            value = self.box.pop(0) if self.box else 0
            if self.box:
                self.raise_event(0x108)
            return value
        return super().read(offset)

    def changed(self, offset, value):
        if offset == 0x524 and self.on_config is not None:
            self.on_config(self.baud)
        elif offset == 0x51C and self.sending:
            if self.on_byte_tx is not None and self[0x50C] == USB_TX:
                # shortcut: only the pins to the USB chip carry the serial port, add the edge pins for a sketch that moves it there.
                self.on_byte_tx(value & 0xFF)
            self.later(self._sent, self.byte_cycles)

    def _sent(self):
        self.raise_event(0x11C)

    def feed(self, byte: int) -> None:
        self.waiting.append(byte & 0xFF)
        self._pass_on()

    def _pass_on(self) -> None:
        if self.waiting and self.receiving and not self.busy:
            self.busy = True
            self.later(self._arrived, self.byte_cycles)

    def _arrived(self):
        self.busy = False
        if self.waiting and self.receiving:
            byte = self.waiting.pop(0)
            if len(self.box) < 6:
                self.box.append(byte)
                if len(self.box) == 1:
                    self.raise_event(0x108)
            else:
                self.registers[0x480] = self[0x480] | 1
                self.raise_event(0x124)
        self._pass_on()


class Serial(Unit):
    """One of the two units that are either an I2C master or an SPI master."""
    TASKS = {0x00: "_read", 0x08: "_write", 0x14: "_end", 0x1C: "_suspend", 0x20: "_resume"}
    EVENTS = 0x104, 0x108, 0x11C, 0x124, 0x138, 0x148
    SHARES = True

    def __init__(self, machine, address, irq):
        self.sink = self.exchange = None  # as on the Uno: whole bytes for the parts on the bus
        self.moving = False
        super().__init__(machine, address, irq)

    def reset(self):
        super().reset()
        self.registers |= dict.fromkeys((0x508, 0x50C, 0x510), 0xFFFFFFFF)
        self.registers[0x524] = 0x04000000
        self.started, self.held, self.step, self.byte = "", False, "", 0
        self.queue, self.answers = [], []
        self.sent = None

    @property
    def mode(self) -> int:
        return self[0x500] & 7  # 5 for I2C, 1 for SPI

    # ── I2C ──────────────────────────────────────────────────────────────────
    def _bits(self, count) -> float:
        rate = {0x01980000: 100_000, 0x04000000: 250_000}.get(self[0x524], 400_000)
        return count * FREQUENCY / rate

    def _begin(self, kind) -> None:
        if self.mode != 5:
            return
        again, self.started = bool(self.started), kind
        self.held = False
        bus = self.machine.bus()
        (bus.restart if again else bus.start)()
        self.acknowledged = bus.write_address((self[0x588] & 0x7F) << 1 | (kind == "read"))
        self.fresh = True
        if kind == "read" or not self.acknowledged:
            self._go("address", 10 + 9 * (self.acknowledged and kind == "read"))

    def _go(self, step, bits) -> None:
        self.step = step
        self.later(self._done, self._bits(bits))

    def _read(self):
        self._begin("read")

    def _write(self):
        self._begin("write")

    def _suspend(self):
        self.held = True
        self.raise_event(0x148)

    def _resume(self):
        if self.held:
            self.held = False
            if self.started == "read" and self.acknowledged:
                self._go("byte", 9)

    def _end(self):
        if self.mode == 5:
            self.cpu.clear_clock_event(self._done)
            unheard = self.step == "address" and not self.acknowledged  # a STOP waits for the address to be through
            if self.started:
                self.machine.bus().stop()
            self.started = self.step = ""
            self.later(self._refused if unheard else self._stopped, self._bits(11 if unheard else 1))

    def _refused(self):
        self._fail(2)
        self._stopped()

    def _stopped(self):
        self.raise_event(0x104)

    def _fail(self, reason):
        self.registers[0x4C4] = self[0x4C4] | reason
        self.raise_event(0x124)

    def _done(self):
        step, self.step = self.step, ""
        if not self.acknowledged:
            self._fail(2)
        elif self.started == "read":
            last = bool(self[0x200] & 2)  # the sketch asked for a STOP after this byte
            self.registers[0x518] = self.sent = self.machine.bus().read_byte(ack=not last)[0]
            shorts = self[0x200]
            self.raise_event(0x138)
            if shorts & 1:
                self._suspend()
            elif shorts & 2:
                self._end()
            self.raise_event(0x108)
        elif step == "byte":
            if self.machine.bus().write_byte(self.byte):
                self.raise_event(0x138)
                self.raise_event(0x11C)
            else:
                self._fail(4)

    # ── registers of both ────────────────────────────────────────────────────
    def read(self, offset):
        if offset == 0x518 and self.mode == 1:
            value = self.answers.pop(0) if self.answers else 0
            if self.answers:
                self.raise_event(0x108)
            return value
        return super().read(offset)

    def write(self, offset, value):
        if offset == 0x4C4:
            self.registers[offset] = self[offset] & ~value
        else:
            super().write(offset, value)

    def changed(self, offset, value):
        machine = self.machine
        if offset == 0x51C and self.mode == 5 and self.started == "write":
            self.byte = self.sent = value & 0xFF
            if self.acknowledged:
                self._go("byte", 18 if self.fresh else 9)
                self.fresh = False
        elif offset == 0x51C and self.mode == 1:
            self.queue.append(value & 0xFF)
            if len(self.queue) == 1:
                self._shift()
        elif offset in (0x500, 0x508, 0x50C, 0x554):
            own = machine.unit_pins
            for pin in [pin for pin, unit in own.items() if unit is self]:
                del own[pin]
                machine.gpio.drive(pin, None)
            if self.mode == 1:
                for at, level in (0x508, self[0x554] >> 2 & 1), (0x50C, 1):
                    if self[at] < 32:
                        own[self[at]] = self
                        machine.gpio.drive(self[at], level)

    # ── SPI ──────────────────────────────────────────────────────────────────
    @property
    def lowest_first(self) -> bool:
        return bool(self[0x554] & 1)

    def _shift(self) -> None:
        """Send the first byte that waits. Its answer is there when the byte is through."""
        value = self.sent = self.queue[0]
        gpio, miso = self.machine.gpio, self[0x510]
        idle = 0xFF if miso < 32 and gpio.level >> miso & 1 else 0
        if self.sink is not None:
            self.sink.append(value)
            self.answer = idle
        elif self.exchange is not None and not self.lowest_first:
            answer = self.exchange(value)
            self.answer = idle if answer is None else answer
        else:
            self.answer = self._by_bits(value)
        rate = {0x02000000: 125_000, 0x04000000: 250_000, 0x08000000: 500_000, 0x10000000: 1_000_000, 0x20000000: 2_000_000,
                0x40000000: 4_000_000}.get(self[0x524], 8_000_000)
        self.later(self._through, 8 * FREQUENCY / rate)

    def _by_bits(self, value) -> int:
        gpio, clock, data, miso = self.machine.gpio, self[0x508], self[0x50C], self[0x510]
        config, response = self[0x554], 0
        idle, late = config >> 2 & 1, config >> 1 & 1
        for step in range(8):
            shift = step if config & 1 else 7 - step
            if late and clock < 32:
                gpio.drive(clock, not idle)
            if data < 32:
                gpio.drive(data, value >> shift & 1)
            if miso < 32:
                response |= (gpio.level >> miso & 1) << shift
            if not late and clock < 32:
                gpio.drive(clock, not idle)
            if clock < 32:
                gpio.drive(clock, idle)
        return response

    def _through(self):
        self.queue.pop(0)
        self.answers.append(self.answer)
        if len(self.answers) == 1:
            self.raise_event(0x108)
        if self.queue:
            self._shift()


class Adc(Unit):
    TASKS = {0x0: "_start", 0x4: "_stop"}
    EVENTS = 0x100,

    def __init__(self, machine, address, irq):
        self.volts, self.supply = lambda pin: 0.0, lambda: 3.3
        super().__init__(machine, address, irq)

    def _start(self):
        if self[0x500] & 1:
            self.registers[0x400] = 1
            self.later(self._finish, FREQUENCY * (20e-6, 36e-6, 68e-6, 68e-6)[self[0x504] & 3])

    def _stop(self):
        self.registers[0x400] = 0
        self.cpu.clear_clock_event(self._finish)

    def _finish(self):
        config, supply = self[0x504], self.supply()
        source, reference, inputs = config >> 2 & 7, config >> 5 & 3, config >> 8 & 0xFF
        if source >= 5:
            volts = supply * (2 / 3 if source == 5 else 1 / 3)
        else:
            channel = next((index for index in range(8) if inputs >> index & 1), None)
            volts = (self.volts(ANALOG[channel]) if channel is not None else 0.0) * (1, 2 / 3, 1 / 3, 1, 1)[source]
        # shortcut: no outside reference, add it for a part that drives AREF.
        full = (1.2, 1.2, supply / 2, supply / 3)[reference]
        top = (256, 512, 1024, 1024)[config & 3]
        self.registers[0x508] = max(0, min(top - 1, int(volts / max(full, .01) * top)))
        self.registers[0x400] = 0
        self.raise_event(0x100)


class Temperature(Unit):
    TASKS = {0x0: "_start", 0x4: "_stop"}
    EVENTS = 0x100,

    def _start(self):
        self.later(self._finish, FREQUENCY * 36e-6)

    def _stop(self):
        self.cpu.clear_clock_event(self._finish)

    def _finish(self):
        self.registers[0x508] = round(self.machine.celsius * 4) & 0xFFFFFFFF
        self.raise_event(0x100)


class Random(Unit):
    TASKS = {0x0: "_start", 0x4: "_stop"}
    EVENTS = 0x100,

    def _start(self):
        self.later(self._finish, FREQUENCY * 170e-6)

    def _stop(self):
        self.cpu.clear_clock_event(self._finish)

    def _finish(self):
        self.registers[0x508] = randrange(256)
        if not self[0x200] & 1:
            self._start()
        self.raise_event(0x100)


class Radio(Unit):
    """The 2.4 GHz radio with Nordic's own packets, which reaches the other micro:bits on the map. Not its Bluetooth."""
    TASKS = {0x00: "_to_send", 0x04: "_to_hear", 0x08: "_start", 0x0C: "_stop", 0x10: "_off", 0x14: "_measure", 0x18: "_nothing"}
    EVENTS = 0x100, 0x104, 0x108, 0x10C, 0x110, 0x114, 0x118, 0x11C, 0x128
    RISE = FREQUENCY * 140e-6
    OFF, RX_RISE, RX_READY, RX, TX_RISE, TX_READY, TX = 0, 1, 2, 3, 9, 10, 11

    def __init__(self, machine, address, irq):
        self.on_send = None  # takes (channel and speed, address, packet)
        super().__init__(machine, address, irq)

    def reset(self):
        super().reset()
        self.registers |= {0x508: 2, 0x548: 55, 0xFFC: 1}

    def read(self, offset):
        return self.state if offset == 0x550 else super().read(offset)

    @property
    def state(self) -> int:
        return self[0x550]

    def _go(self, state, callback=None, cycles=0) -> None:
        self.registers[0x550] = state
        for planned in (self._risen, self._sent):
            self.cpu.clear_clock_event(planned)
        if callback is not None:
            self.later(callback, cycles)

    def _short(self, bit, task) -> None:
        if self[0x200] >> bit & 1:
            task()

    def _nothing(self):
        pass

    def _to_send(self):
        self._go(self.TX_RISE, self._risen, self.RISE)

    def _to_hear(self):
        self._go(self.RX_RISE, self._risen, self.RISE)

    def _risen(self):
        self._go(self.state + 1)
        self.raise_event(0x100)
        self._short(0, self._start)

    def _start(self):
        if self.state == self.RX_READY:
            self._go(self.RX)
        elif self.state == self.TX_READY:
            self.packet = self._take()
            self._go(self.TX, self._sent, (10 + len(self.packet)) * 8 * FREQUENCY / (2_000_000, 1_000_000, 250_000, 1_000_000)[self[0x510] & 3])

    def _stop(self):
        if self.state in (self.RX, self.TX):
            self._go(self.state - 1)

    def _off(self):
        self._go(self.OFF)
        self.raise_event(0x110)
        self._short(2, self._to_send)
        self._short(3, self._to_hear)

    def _measure(self):
        self.raise_event(0x11C)

    @property
    def _head(self) -> int:
        """How many bytes of a packet come before its data: S0, the length and S1, each where it is in use."""
        layout = self[0x514]
        return (layout >> 8 & 1) + bool(layout & 15) + bool(layout >> 16 & 15)

    def _length(self, packet) -> int:
        """The bytes of data: the length that the packet names, up to the most that this radio takes, and the fixed ones."""
        layout, limits = self[0x514], self[0x518]
        named = packet[layout >> 8 & 1] & (1 << (layout & 15)) - 1 if layout & 15 else 0
        return min(named + (limits >> 8 & 0xFF), limits & 0xFF)

    def _memory(self) -> int:
        return (self[0x504] - RAM_START) & 0xFFFFFFFF

    def _take(self) -> bytes:
        ram, at = self.cpu.ram, self._memory()
        if at >= RAM_SIZE:
            return b"\0" * (self._head or 1)
        packet = bytes(ram[at:at + 260]).ljust(260, b"\0")
        return packet[:self._head + self._length(packet)]

    def _address(self, logical) -> tuple:
        base = self[0x520 if logical else 0x51C]
        return base, self[0x524 + 4 * (logical // 4)] >> 8 * (logical % 4) & 0xFF

    def _passed(self, state) -> None:
        for event in 0x104, 0x108, 0x10C:
            self.raise_event(event)
        self._short(4, self._measure)
        self._go(state)
        self._short(5, self._start)
        self._short(1, self._off)

    def _sent(self):
        packet = self.packet
        self._passed(self.TX_READY)
        if self.on_send is not None:
            self.on_send((self[0x508] & 0x7F, self[0x510] & 3), self._address(self[0x52C] & 7), packet)

    def hear(self, tuned, address, packet) -> None:
        """A packet of another board. A radio that listens to something else, or not at all, misses it."""
        logical = next((index for index in range(8) if self[0x530] >> index & 1 and self._address(index) == address), None)
        at = self._memory()
        if self.state != self.RX or tuned != (self[0x508] & 0x7F, self[0x510] & 3) or logical is None or at >= RAM_SIZE:
            return
        packet = packet[:self._head + self._length(packet.ljust(3, b"\0"))]
        self.cpu.ram[at:at + len(packet)] = packet[:RAM_SIZE - at]
        self.registers |= {0x400: 1, 0x408: logical}
        self._passed(self.RX_READY)


class Watchdog(Unit):
    TASKS = {0x0: "_start"}
    EVENTS = 0x100,

    def reset(self):
        super().reset()
        self.registers |= {0x504: 0xFFFFFFFF, 0x508: 1}

    def _start(self):
        self.registers[0x400] = 1
        self._wait()

    def _wait(self):
        self.later(self._bite, (self[0x504] + 1) * FREQUENCY / 32768)

    def changed(self, offset, value):
        if offset >= 0x600 and value == 0x6E524635 and self[0x400]:
            self._wait()

    def _bite(self):
        self.raise_event(0x100)
        self.machine.bite("The sketch did not reset its watchdog in time.")


class Flash(Unit):
    """NVMC, which lets a sketch write to its own flash."""

    def read(self, offset):
        return 1 if offset == 0x400 else super().read(offset)

    def changed(self, offset, value):
        if self[0x504] == 2 and offset in (0x508, 0x50C):
            start, size = (value & ~0x3FF, 0x400) if offset == 0x508 else (0, FLASH_SIZE)
            self.cpu.flash[start:start + size] = b"\xff" * size


class Wires(Unit):
    """PPI: an event of one unit starts a task of another without the processor."""

    def reset(self):
        super().reset()
        self.on = 0
        self.routes = {}  # event address: the tasks that it starts

    def read(self, offset):
        return self.on if offset in (0x500, 0x504, 0x508) else super().read(offset)

    def write(self, offset, value):
        if offset < 0x20:  # a group of channels on, or off
            self.on = self.on & ~self[0x800 + 4 * (offset // 8)] if offset & 4 else self.on | self[0x800 + 4 * (offset // 8)]
        elif offset in (0x500, 0x504, 0x508):
            self.on = value if offset == 0x500 else self.on | value if offset == 0x504 else self.on & ~value
        else:
            self.registers[offset] = value
        self.routes = {}
        for channel in range(16):
            if self.on >> channel & 1:
                self.routes.setdefault(self[0x510 + 8 * channel], []).append(self[0x514 + 8 * channel])


class Motion:
    """One of the board's own two sensors. It lies flat on a table and points north, and measures as often as it is told."""
    READY, ACTIVE = 0, 1  # the pin that says there is something new, and its level then
    DATA, RATES = range(1, 7), (1,)  # its registers with the last measurement, and the seconds between two
    CONTROL = 0

    def __init__(self, machine, registers):
        self.machine, self.registers, self.at, self.first = machine, dict(registers), 0, True

    @property
    def on(self) -> int:
        return self.registers.get(self.CONTROL, 0) & 1

    def begin(self, reading) -> None:
        self.first = not reading

    def write(self, byte) -> None:
        if self.first:
            self.at, self.first = byte & 0x7F, False
            return
        self.registers[self.at] = byte
        if self.at == self.CONTROL:
            self._plan()
        self.at += 1

    def read(self) -> int:
        self.at += 1
        if self.at - 1 == self.DATA[-1]:
            self._tell(False)
        return self._value(self.at - 1)

    def _value(self, register) -> int:
        return self.registers.get(register, 0)

    def _tell(self, ready) -> None:
        self.machine.gpio.set_pin(self.READY, ready == bool(self.ACTIVE))

    def _plan(self) -> None:
        cpu = self.machine.cpu
        cpu.clear_clock_event(self._measured)
        self._tell(False)
        if self.on:
            cpu.add_clock_event(self._measured, round(self.RATES[self.registers[self.CONTROL] >> 3 & 7] * FREQUENCY))

    def _measured(self) -> None:
        self._plan()
        self._tell(True)


class Accelerometer(Motion):
    """MMA8653FC: 1 g downwards."""
    READY, ACTIVE, CONTROL = 28, 0, 0x2A
    RATES = 1 / 800, 1 / 400, 1 / 200, 1 / 100, 1 / 50, 1 / 12.5, 1 / 6.25, 1 / 1.56

    def __init__(self, machine):
        super().__init__(machine, {0x00: 0xFF, 0x05: 0xC0, 0x0D: 0x5A})

    def _value(self, register):
        value = super()._value(register)
        return value >> (self.registers.get(0x0E, 0) & 3) if register == 0x05 and value < 0x80 else (
            (value - 256 >> (self.registers.get(0x0E, 0) & 3)) & 0xFF if register == 0x05 else value)


class Compass(Motion):
    """MAG3110: about 48 µT to the north and down."""
    READY, ACTIVE, CONTROL = 29, 1, 0x10
    RATES = 1 / 80, 1 / 40, 1 / 20, 1 / 10, 1 / 5, 1 / 2.5, 1 / 1.25, 1 / .63

    def __init__(self, machine):
        super().__init__(machine, {0x00: 0xFF, 0x03: 0xFF, 0x04: 0x38, 0x05: 1, 0x06: 90, 0x07: 0xC4})

    def _value(self, register):
        return 2 * self.on if register == 0x08 else super()._value(register)  # it measures, or stands by


class Bus:
    """The I2C bus of the board: its own two chips, and the parts that are wired to its pins."""

    def __init__(self, outside, own):
        self.outside, self.own = outside, own
        self.chosen = None

    def start(self):
        self.chosen = None
        if self.outside is not None:
            self.outside.start()

    def restart(self):
        self.chosen = None
        if self.outside is not None:
            self.outside.restart()

    def stop(self):
        if self.outside is not None:
            self.outside.stop()
        self.chosen = None

    def write_address(self, byte) -> bool:
        self.chosen = self.own.get(byte >> 1)
        if self.chosen is not None:
            self.chosen.begin(byte & 1)
            return True
        return self.outside is not None and bool(self.outside.write_address(byte))

    def write_byte(self, byte) -> bool:
        if self.chosen is not None:
            self.chosen.write(byte)
            return True
        return self.outside is not None and bool(self.outside.write_byte(byte))

    def read_byte(self, ack=True):
        if self.chosen is not None:
            return self.chosen.read(), True
        return self.outside.read_byte(ack=ack) if self.outside is not None else (0xFF, False)


class MicroBit:
    """The board as the engine sees it, with the names of ``sim/avr/machine.py::AVRMachine``."""

    chip_name = "nRF51822"
    board_name = "micro:bit with breakout"
    freq_hz = FREQUENCY
    FLASH_BYTES = FLASH_SIZE
    PINS = {number: BoardPin(number, str(number), PORT, bit, alts) for number, (bit, alts) in EDGE.items()}
    HEADERS = {UNO_GROUND: "out", UNO_3V3: "in"}
    ANALOG_PINS = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 10}
    I2C_PINS, SPI_PINS = {"SDA": 20, "SCL": 19}, {"SS": 16, "MOSI": 15, "MISO": 14, "SCK": 13}
    UART_PINS = LIGHT_PIN = None
    EDGE = EDGE
    PULLED = frozenset((5, 11, 19, 20))  # the resistors at the buttons and on the I2C lines
    ON_BOARD = {number: alts.split(" · ")[-1] for number, (_, alts) in EDGE.items() if "column" in alts or "Button" in alts}
    NUMBERS = {bit: number for number, (bit, _) in EDGE.items()}

    def __init__(self, flash_bytes: bytearray):
        self.cpu = ARMCPU(flash_bytes)
        self.cpu.peripherals = self
        self.celsius = 25.0
        self.on_watchdog_reset = None
        self.bus_lookup = None
        self.timers = []  # none that the engine has to move along
        self.serial_number = os.urandom(16)
        self.unit_pins = {}  # pins that an SPI unit drives
        self.gpio = Gpio(self)
        self.ports = {PORT: self.gpio}
        self.clock, self.usart = Clock(self, 0x40000000, 0), Uart(self, 0x40002000, 2)
        self.serials = Serial(self, 0x40003000, 3), Serial(self, 0x40004000, 4)
        self.gpiote, self.adc = Gpiote(self, 0x40006000, 6), Adc(self, 0x40007000, 7)
        self.wires, self.radio = Wires(self, 0x4001F000, 31), Radio(self, 0x40001000, 1)
        units = (self.clock, self.usart, self.radio, *self.serials, self.gpiote, self.adc, self.wires,
                 *(Timer(self, 0x40008000 + 0x1000 * index, 8 + index) for index in range(3)),
                 Rtc(self, 0x4000B000, 11), Rtc(self, 0x40011000, 17), Temperature(self, 0x4000C000, 12), Random(self, 0x4000D000, 13),
                 Watchdog(self, 0x40010000, 16), Flash(self, 0x4001E000, 30))
        self.units = {unit.address: unit for unit in units}
        self.system = {}  # the registers of the processor itself
        self.sensors = {0x1D: Accelerometer(self), 0x0E: Compass(self)}  # by their address on the board's I2C lines
        self._own_bus = self._last_lookup = None

    # ── what the engine asks for ─────────────────────────────────────────────
    @property
    def spi(self) -> Serial:
        """The unit that is an SPI master now. A sketch uses one of them."""
        return next((unit for unit in self.serials if unit.mode == 1), self.serials[0])

    @property
    def twi(self) -> Serial | None:
        return next((unit for unit in self.serials if unit.mode == 5), None)

    def bus(self) -> Bus:
        outside = self.bus_lookup() if self.bus_lookup is not None else None
        if self._own_bus is None or outside is not self._own_bus.outside:
            self._own_bus = Bus(outside, self.sensors)
        return self._own_bus

    def attach_volts(self, volts, supply) -> None:
        self.adc.volts = lambda bit: volts(self.NUMBERS[bit]) if self.NUMBERS.get(bit) in self.PINS else 0.0
        self.adc.supply = lambda: max(1.8, supply())

    def set_external_input(self, pin_num: int, level: bool) -> None:
        self.gpio.set_pin(EDGE[pin_num][0], level)

    def press(self, name: str, down: bool) -> None:
        """A button of the board, which joins its pin with GND."""
        gpio, bit = self.gpio, 1 << BUTTONS[name]
        before = gpio.level
        gpio.pressed = gpio.pressed | bit if down else gpio.pressed & ~bit
        self.gpiote.moved(before ^ gpio.level)
        for listener in gpio.listeners:
            gpio.last_ddr ^= bit  # the engine looks at a pin whose direction changes
            listener(gpio.last_output, gpio.last_output ^ bit)
            gpio.last_ddr ^= bit

    def pin_info(self, pin_num: int) -> dict:
        gpio, bit = self.gpio, EDGE[pin_num][0]
        output = gpio.last_ddr >> bit & 1
        pressed = not output and gpio.pressed >> bit & 1
        pull = gpio.config[bit] >> 2 & 3
        return {"num": pin_num, "name": self.PINS[pin_num].name, "duty": None, "freq": None, "pwm_value": None,
                "mode": "out" if output or pressed else "pullup" if pull == 3 or pin_num in self.PULLED else "pulldown" if pull == 1 else "in",
                "level": (gpio.last_output if output else gpio.level) >> bit & 1, "pressed": bool(pressed)}

    def lights(self) -> tuple:
        return self.gpio.lights()

    def reset(self, *, preserve_clock: bool = False) -> None:
        cycles = self.cpu.cycles if preserve_clock else 0
        self.cpu.reset()
        self.cpu.cycles = cycles
        self.unit_pins.clear()
        self.system = {}
        self.gpio.reset()
        for unit in self.units.values():
            unit.reset()

    def restart(self) -> None:
        """The program asked for a reset. What the parts have planned on this clock goes on."""
        self.cpu.restart = False
        kept = [event for event in self.cpu._events if type(event[2]).__name__ == "_PartClockEvent"]
        inputs, listeners = self.gpio.inputs, self.gpio.listeners
        self.reset(preserve_clock=True)
        self.gpio.inputs = inputs
        for when, _, callback in kept:
            self.cpu.add_clock_event(callback, when - self.cpu.cycles)
        for listener in listeners:
            listener(0, 0x7FFFFFFF)

    def bite(self, reason) -> None:
        if self.on_watchdog_reset is not None:
            self.on_watchdog_reset(reason)

    def run_cycles(self, cycles: int) -> None:
        self.cpu.run(cycles)

    # ── the address space ────────────────────────────────────────────────────
    def publish(self, event: int) -> None:
        for task in self.wires.routes.get(event, ()):
            self.write(task, 1, 4)

    def read(self, address: int) -> int:
        address &= ~3
        if address >> 12 == 0x50000:
            return self.gpio.read(address & 0xFFF)
        if address >> 28 == 4:
            unit = self.units.get(address & ~0xFFF)
            return (unit.read(address & 0xFFF) if unit is not None else 0) & 0xFFFFFFFF
        if address >> 28 == 1:
            return self._factory(address)
        if address >> 20 == 0xE00:
            return self._read_system(address & 0xFFF)
        return 0

    def write(self, address: int, value: int, size: int) -> None:
        if address >> 12 == 0x50000:
            self.gpio.write(address & 0xFFC, value)
        elif address >> 28 == 4:
            unit = self.units.get(address & ~0xFFF)
            if unit is not None:
                unit.write(address & 0xFFC, value)
        elif address < FLASH_SIZE:
            if self.units[0x4001E000][0x504] == 1:  # writing only clears bits
                for index in range(size):
                    self.cpu.flash[address + index] &= value >> 8 * index & 0xFF
        elif address >> 20 == 0xE00:
            self._write_system(address & 0xFFF, value)

    def _factory(self, address) -> int:
        """FICR and UICR: what Nordic and the maker of the board wrote."""
        words = {0x10000010: 1024, 0x10000014: 256, 0x1000002C: 2, 0x10000030: 2, 0x10000034: 2, 0x10000038: 8192, 0x1000005C: 0x0072,
                 0x100000A0: 1}
        if 0x10000060 <= address < 0x10000068 or 0x100000A4 <= address < 0x100000AC:
            start = address & 15
            return int.from_bytes(self.serial_number[start:start + 4].ljust(4, b"\1"), "little")
        return words.get(address, 0xFFFFFFFF)

    def _systick(self) -> int:
        control, top = self.system.get(0x010, 0), self.system.get(0x014, 0) + 1
        return top - 1 - (self.cpu.cycles - self.tick_from) % top if control & 1 else 0

    def _tick(self) -> None:
        self.system[0x010] = self.system.get(0x010, 0) | 1 << 16
        if self.system[0x010] & 2:
            self.cpu.pend(SYSTICK)
        self.cpu.add_clock_event(self._tick, self.system.get(0x014, 0) + 1)

    def _read_system(self, offset) -> int:
        cpu = self.cpu
        if offset == 0x018:
            return self._systick()
        if offset == 0x010:
            value = self.system.get(0x010, 0)
            self.system[0x010] = value & ~(1 << 16)
            return value | 4
        if offset in (0x100, 0x180):
            return cpu.enabled >> IRQ0 & 0xFFFFFFFF
        if offset in (0x200, 0x280):
            return cpu.pending >> IRQ0 & 0xFFFFFFFF
        if 0x400 <= offset < 0x420:
            return sum(cpu.priority[IRQ0 + offset - 0x400 + index] << 6 + 8 * index for index in range(4))
        if offset == 0xD00:
            return 0x410CC200
        if offset == 0xD04:
            return cpu.active | cpu._next() << 12 | (cpu.pending >> PENDSV & 1) << 28 | (cpu.pending >> SYSTICK & 1) << 26
        if offset == 0xD1C:
            return cpu.priority[SVCALL] << 30
        if offset == 0xD20:
            return cpu.priority[PENDSV] << 22 | cpu.priority[SYSTICK] << 30
        return self.system.get(offset, 0)

    def _write_system(self, offset, value) -> None:
        cpu = self.cpu
        if offset == 0x010 or offset == 0x018:
            if offset == 0x010:
                self.system[0x010] = value & 7
            self.tick_from = cpu.cycles
            cpu.clear_clock_event(self._tick)
            if self.system.get(0x010, 0) & 1 and self.system.get(0x014, 0):
                cpu.add_clock_event(self._tick, self.system[0x014] + 1)
        elif offset == 0x014:
            self.system[0x014] = value & 0xFFFFFF
        elif offset == 0x100:
            cpu.enabled |= value << IRQ0
            cpu.attention = 1
        elif offset == 0x180:
            cpu.enabled &= ~(value << IRQ0)
        elif offset == 0x200:
            cpu.pending |= value << IRQ0
            cpu.attention = 1
        elif offset == 0x280:
            cpu.pending = cpu.pending & ~(value << IRQ0) | cpu.lines & value << IRQ0
        elif 0x400 <= offset < 0x420:
            for index in range(4):
                cpu.priority[IRQ0 + offset - 0x400 + index] = value >> 6 + 8 * index & 3
            cpu.attention = 1
        elif offset == 0xD04:
            for number, on, off in (PENDSV, 28, 27), (SYSTICK, 26, 25):
                if value >> on & 1:
                    cpu.pend(number)
                elif value >> off & 1:
                    cpu.pend(number, False)
        elif offset == 0xD0C:
            if value >> 16 == 0x05FA and value & 4:
                cpu.restart = True
                cpu.attention = 1
        elif offset == 0xD1C:
            cpu.priority[SVCALL] = value >> 30
        elif offset == 0xD20:
            cpu.priority[PENDSV], cpu.priority[SYSTICK] = value >> 22 & 3, value >> 30
        else:
            self.system[offset] = value


class MicroBitAlone(MicroBit):
    """The board without a breakout: wires only fit on its large pads."""

    board_name = "micro:bit"
    PINS = {number: MicroBit.PINS[number] for number in (0, 1, 2)}
