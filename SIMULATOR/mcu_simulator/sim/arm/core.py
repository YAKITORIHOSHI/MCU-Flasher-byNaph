"""The processor of the micro:bit: an ARM Cortex-M0 with flash, RAM, its interrupt controller and SysTick.

One instruction set, one switch: ``run`` decodes each 16-bit Thumb instruction where it stands, so code in RAM works too.
Cycle counts are those of the Cortex-M0 with the fast multiplier, as in Nordic's nRF51. Everything outside flash and RAM
goes to ``peripherals``, except the running counter of an RTC, which ``delay`` and ``millis`` read all the time.

``build_avr.py`` turns this file into C. A Python without that build runs it as it is, far slower than the chip.
"""

import heapq

FLASH_SIZE, RAM_START, RAM_SIZE = 0x40000, 0x20000000, 0x4000
RESET, NMI, HARD_FAULT, SVCALL, PENDSV, SYSTICK, IRQ0 = 1, 2, 3, 11, 14, 15, 16
NEVER = 1 << 62


class Lockup(ValueError):
    """A fault inside the fault handler, from which only a reset helps."""


class ARMCPU:
    def __init__(self, flash):
        self.flash = flash  # bytearray of FLASH_SIZE
        self.ram = bytearray(RAM_SIZE)
        self.registers = bytearray(17 * 4)
        self.r = memoryview(self.registers).cast("I")
        self.f = memoryview(self.flash).cast("H")
        self.m = memoryview(self.ram)
        self.peripherals = None  # has read(address) and write(address, value, size)
        self._events = []
        self._number = 0
        self.cycles = 0
        self.reset()

    def reset(self) -> None:
        self.registers[:] = bytes(17 * 4)
        self.other_sp = 0  # the stack pointer that is not in use
        self.n = self.z = self.c = self.v = 0
        self.masked = self.threads_psp = 0
        self.active = 0  # the number of the running exception, 0 for the sketch itself
        self.nested = []
        self.pending = self.lines = 0  # one bit for each exception number. A line that stays on asks again
        self.priority = [0] * 48
        self.sleeping = self.woken = False
        self.halted = ""
        self.level = 4  # the priority of what runs now. Lower numbers win
        self._events = []
        self.next_event = NEVER
        self.attention = 0  # an interrupt may be due
        self.restart = False  # the program asked for a reset
        self.enabled = 1 << NMI | 1 << HARD_FAULT | 1 << SVCALL | 1 << PENDSV | 1 << SYSTICK
        self.counter_at = 0  # the address of a running RTC's counter, 0 for none
        self.counter_from = self.counter_base = 0
        self.counter_div = 1
        self.r[13] = int.from_bytes(self.flash[0:4], "little") & 0xFFFFFFFC
        self.r[14] = 0xFFFFFFFF
        self.r[15] = int.from_bytes(self.flash[4:8], "little") & 0xFFFFFFFE

    # ── events and interrupts ────────────────────────────────────────────────
    def add_clock_event(self, callback, cycles: int) -> None:
        self._number += 1
        heapq.heappush(self._events, (self.cycles + max(1, cycles), self._number, callback))
        self.next_event = self._events[0][0]

    def clear_clock_event(self, callback) -> bool:
        kept = [event for event in self._events if event[2] != callback]  # a bound method is a new object each time
        found = len(kept) != len(self._events)
        if found:
            heapq.heapify(kept)
            self._events = kept
            self.next_event = kept[0][0] if kept else NEVER
        return found

    def _fire(self) -> None:
        while self._events and self._events[0][0] <= self.cycles:
            callback = heapq.heappop(self._events)[2]
            self.next_event = self._events[0][0] if self._events else NEVER
            callback()

    def line(self, number: int, on) -> None:
        """What a peripheral puts on its interrupt line."""
        if not on:
            self.lines &= ~(1 << number)
        elif not self.lines >> number & 1:
            self.lines |= 1 << number
            if self.active != number:
                self.pending |= 1 << number
                self.attention = 1

    def pend(self, number: int, on: bool = True) -> None:
        """Ask for an exception, or take the request back."""
        if on:
            self.pending |= 1 << number
            self.attention = 1
        else:
            self.pending &= ~(1 << number)

    def _next(self) -> int:
        """The exception that runs now, or 0. The lowest priority number wins, then the lowest exception."""
        waiting = self.pending & self.enabled
        best, level = 0, self.level if not self.masked else min(self.level, 0)
        while waiting:
            lowest = waiting & -waiting
            waiting ^= lowest
            number = lowest.bit_length() - 1
            own = -1 if number <= HARD_FAULT else self.priority[number]
            if own < level:
                best, level = number, own
        return best

    def _enter(self, number: int) -> None:
        r = self.r
        if self.sleeping:
            self.sleeping = False
        self.pending &= ~(1 << number)
        flags = self.n << 31 | self.z << 30 | self.c << 29 | self.v << 28 | self.active
        sp = r[13]
        aligned = sp & 4
        sp = (sp - 32 - aligned) & 0xFFFFFFFC
        for index, value in enumerate((r[0], r[1], r[2], r[3], r[12], r[14], r[15], flags | aligned << 7)):
            self.store(sp + 4 * index, value, 4)
        r[13] = sp
        r[14] = 0xFFFFFFF1 if self.active else 0xFFFFFFFD if self.threads_psp else 0xFFFFFFF9
        if self.threads_psp and not self.active:
            r[13], self.other_sp = self.other_sp, r[13]
        self.nested.append((self.active, self.level))
        self.active = number
        self.level = -1 if number <= HARD_FAULT else self.priority[number]
        r[15] = self.load(4 * number, 4) & 0xFFFFFFFE
        self.cycles += 16

    def _leave(self, value: int) -> None:
        """Return from an exception, as a jump to one of the magic addresses does."""
        r = self.r
        self.pending |= self.lines & 1 << self.active
        self.active, self.level = self.nested.pop() if self.nested else (0, 4)
        if value & 15 == 13:
            r[13], self.other_sp = self.other_sp, r[13]
            self.threads_psp = 1
        sp = r[13]
        r[0], r[1], r[2], r[3], r[12], r[14], pc, flags = [self.load(sp + 4 * index, 4) for index in range(8)]
        r[15] = pc & 0xFFFFFFFE
        r[13] = sp + 32 + (flags >> 7 & 4)
        self.n, self.z, self.c, self.v = flags >> 31 & 1, flags >> 30 & 1, flags >> 29 & 1, flags >> 28 & 1
        self.cycles += 12
        self.attention = 1

    def fault(self, reason: str) -> None:
        if self.level < 0:
            self.halted = reason
            raise Lockup(reason)
        self.reason = reason
        self._enter(HARD_FAULT)

    # ── memory ───────────────────────────────────────────────────────────────
    def load(self, address: int, size: int) -> int:
        """Little-endian bytes from anywhere. ``run`` reads flash and RAM itself."""
        if 0x20000000 <= address < 0x20004000:
            address -= 0x20000000
            value = self.m[address]
            if size > 1:
                value |= self.m[address + 1] << 8
            if size > 2:
                upper = self.m[address + 2] | self.m[address + 3] << 8
                value |= upper << 16
            return value
        if address < 0x40000:
            value = self.f[address >> 1] >> 8 * (address & 1)
            if size == 4:
                upper = self.f[(address >> 1) + 1]
                value |= upper << 16
            return value & 0xFF if size == 1 else value
        if address == self.counter_at:
            return self.counter()
        value = self.peripherals.read(address)
        value >>= 8 * (address & 3)
        return value if size == 4 else value & 0xFFFF if size == 2 else value & 0xFF

    def store(self, address: int, value: int, size: int) -> None:
        if 0x20000000 <= address < 0x20004000:
            address -= 0x20000000
            self.m[address] = value & 0xFF
            if size > 1:
                self.m[address + 1] = value >> 8 & 0xFF
            if size > 2:
                self.m[address + 2] = value >> 16 & 0xFF
                self.m[address + 3] = value >> 24 & 0xFF
        else:
            self.peripherals.write(address, value, size)

    def counter(self) -> int:
        return self.counter_base + (self.cycles - self.counter_from) * 32768 // (16000000 * self.counter_div) & 0xFFFFFF

    # ── execution ────────────────────────────────────────────────────────────
    def run(self, budget: int) -> int:
        """Execute up to ``budget`` cycles, and return how many."""
        r, flash, ram = self.r, self.f, self.m
        # C knows these as numbers of 64 bits. Written out below, they would be Python's own.
        WORD, HALF, EVEN, TURN, MAGIC = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFC, 0x100000000, 0xFFFFFFF0
        TOP, ODD = 0xFF000000, 0xFF00FF00
        end = self.cycles + budget
        while self.cycles < end:
            if self.cycles >= self.next_event:
                self._fire()
            if self.attention:
                if self.restart:
                    self.peripherals.restart()
                    continue
                number = self._next()
                if number:
                    self._enter(number)
                else:
                    self.attention = 0
                    if self.pending & self.enabled:
                        self.sleeping = False  # masked, yet it ends a WFI
            if self.sleeping:
                self.cycles = min(end, max(self.next_event, self.cycles + 1))
                continue
            limit = min(end, self.next_event)
            pc, cycles, n, z, c, v = r[15], self.cycles, self.n, self.z, self.c, self.v
            while cycles < limit:
                if pc < 0x40000:
                    op = flash[pc >> 1]
                elif 0x20000000 <= pc < 0x20004000:
                    op = ram[pc - 0x20000000] | ram[pc - 0x20000000 + 1] << 8
                else:
                    r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
                    self.fault(f"The program jumped to 0x{pc:08X}, where no code is.")
                    break
                pc += 2
                cycles += 1
                kind = op >> 11
                d, s = op & 7, op >> 3 & 7
                back = 0  # 1: write value to register d and set n and z. 2: only the flags. 3: a jump to value
                size = 0  # of an access to memory at address
                if kind == 0:  # LSL
                    value, count = r[s], op >> 6 & 31
                    if count:
                        c = value >> 32 - count & 1
                        value = value << count & WORD
                    back = 1
                elif kind == 1 or kind == 2:  # LSR, ASR
                    value, count = r[s], op >> 6 & 31
                    if not count:
                        count = 32
                    c = value >> count - 1 & 1
                    if kind == 2 and value >> 31:
                        value -= TURN
                    value = value >> count & WORD
                    back = 1
                elif kind == 3:  # ADD and SUB with a register or a small number
                    value, count = r[s], op >> 6 & 7
                    if not op & 0x400:
                        count = r[count]
                    if op & 0x200:
                        count = count ^ WORD
                        total = value + count + 1
                    else:
                        total = value + count
                    c = total >> 32 & 1
                    v = ((value ^ total) & (count ^ total) & WORD) >> 31
                    value = total & WORD
                    back = 1
                elif kind == 4:  # MOV
                    d, value = op >> 8 & 7, op & 255
                    back = 1
                elif kind == 5 or kind == 6 or kind == 7:  # CMP, ADD, SUB with a byte
                    d, count = op >> 8 & 7, op & 255
                    value = r[d]
                    if kind == 6:
                        total = value + count
                    else:
                        count = count ^ WORD
                        total = value + count + 1
                    c = total >> 32 & 1
                    v = ((value ^ total) & (count ^ total) & WORD) >> 31
                    value = total & WORD
                    back = 2 if kind == 5 else 1
                elif kind == 8:
                    count = op >> 6 & 15
                    if op & 0x400:  # with the high registers
                        count = op >> 8 & 3
                        s = op >> 3 & 15
                        d = op & 7 | op >> 4 & 8
                        value = r[s] if s != 15 else pc + 2
                        if count == 0:  # ADD
                            value = (value + (r[d] if d != 15 else pc + 2)) & WORD
                            if d == 15:
                                back = 3
                            else:
                                r[d] = value if d != 13 else value & EVEN
                        elif count == 1:  # CMP
                            count = value ^ WORD
                            value = r[d] if d != 15 else pc + 2
                            total = value + count + 1
                            c = total >> 32 & 1
                            v = ((value ^ total) & (count ^ total) & WORD) >> 31
                            value = total & WORD
                            back = 2
                        elif count == 2:  # MOV
                            if d == 15:
                                back = 3
                            else:
                                r[d] = value if d != 13 else value & EVEN
                        else:  # BX, BLX
                            if op & 0x80:
                                r[14] = pc | 1
                            back = 3
                            if not value & 1:
                                r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
                                self.fault("The program jumped to an address that is not Thumb code.")
                                break
                    else:
                        value, total = r[d], r[s]
                        back = 1
                        if count == 0:  # AND
                            value = value & total
                        elif count == 1:  # EOR
                            value = value ^ total
                        elif count == 2 or count == 3 or count == 4 or count == 7:  # shifts by a register
                            total = total & 255
                            if total:
                                if count == 7:  # ROR
                                    total = total & 31
                                    if total:
                                        value = (value >> total | value << 32 - total) & WORD
                                    c = value >> 31
                                elif total > 32 and count != 4:
                                    value = c = 0
                                elif count == 2:  # LSL
                                    c = value >> 32 - total & 1
                                    value = value << total & WORD
                                else:
                                    if total > 32:
                                        total = 32
                                    c = value >> total - 1 & 1
                                    if count == 4 and value >> 31:  # ASR
                                        value -= TURN
                                    value = value >> total & WORD
                        elif count == 5 or count == 6 or count == 9 or count == 10 or count == 11:  # ADC, SBC, RSB, CMP, CMN
                            carry = c
                            if count == 6 or count == 10:
                                total = total ^ WORD
                                if count == 10:
                                    carry = 1
                            elif count == 9:
                                value, total, carry = 0, total ^ WORD, 1
                            elif count == 11:
                                carry = 0
                            full = value + total + carry
                            c = full >> 32 & 1
                            v = ((value ^ full) & (total ^ full) & WORD) >> 31
                            value = full & WORD
                            if count >= 10:
                                back = 2
                        elif count == 8:  # TST
                            value = value & total
                            back = 2
                        elif count == 12:  # ORR
                            value = value | total
                        elif count == 13:  # MUL
                            value = ((value >> 16) * total & 0xFFFF) * 65536 + (value & 0xFFFF) * total & WORD
                        elif count == 14:  # BIC
                            value = value & (total ^ WORD)
                        else:  # MVN
                            value = total ^ WORD
                elif kind == 9:  # LDR from beside the code
                    d = op >> 8 & 7
                    address, size, loads, signed = (pc + 2 & EVEN) + 4 * (op & 255), 4, 1, 0
                elif kind == 10 or kind == 11:  # with a register as the offset
                    address = r[s] + r[op >> 6 & 7] & WORD
                    count = op >> 9 & 7
                    loads, signed = count >= 3, count == 3 or count == 7
                    size = 4 if count == 0 or count == 4 else 2 if count == 1 or count == 5 or count == 7 else 1
                elif kind == 12 or kind == 13:
                    address, size, loads, signed = r[s] + 4 * (op >> 6 & 31) & WORD, 4, kind & 1, 0
                elif kind == 14 or kind == 15:
                    address, size, loads, signed = r[s] + (op >> 6 & 31) & WORD, 1, kind & 1, 0
                elif kind == 16 or kind == 17:
                    address, size, loads, signed = r[s] + 2 * (op >> 6 & 31) & WORD, 2, kind & 1, 0
                elif kind == 18 or kind == 19:
                    d = op >> 8 & 7
                    address, size, loads, signed = r[13] + 4 * (op & 255) & WORD, 4, kind & 1, 0
                elif kind == 20:  # ADR
                    r[op >> 8 & 7] = (pc + 2 & EVEN) + 4 * (op & 255)
                elif kind == 21:
                    r[op >> 8 & 7] = r[13] + 4 * (op & 255) & WORD
                elif kind == 22 or kind == 23:
                    count = op >> 8 & 15
                    if count == 0:  # ADD and SUB on the stack pointer
                        value = 4 * (op & 127)
                        r[13] = (r[13] - value if op & 128 else r[13] + value) & WORD
                    elif count == 2:  # SXTH, SXTB, UXTH, UXTB
                        value, count = r[s], op >> 6 & 3
                        if count == 0:
                            value = (value & 0xFFFF ^ 0x8000) - 0x8000 & WORD
                        elif count == 1:
                            value = (value & 0xFF ^ 0x80) - 0x80 & WORD
                        elif count == 2:
                            value = value & 0xFFFF
                        else:
                            value = value & 0xFF
                        r[d] = value
                    elif count == 10:  # REV, REV16, REVSH
                        value, count = r[s], op >> 6 & 3
                        if count == 0:
                            value = value >> 24 | value >> 8 & 0xFF00 | value << 8 & 0xFF0000 | value << 24 & TOP
                        else:
                            value = value >> 8 & 0x00FF00FF | value << 8 & ODD
                            if count == 3:
                                value = (value & 0xFFFF ^ 0x8000) - 0x8000 & WORD
                        r[d] = value
                    else:  # PUSH, POP, CPS, hints and BKPT, which are longer
                        r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
                        self._stack(op)
                        break
                elif kind == 24 or kind == 25:  # STM, LDM
                    r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
                    self._several(op)
                    break
                elif kind == 26 or kind == 27:
                    count = op >> 8 & 15
                    if count >= 14:  # SVC, or an undefined instruction
                        r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
                        if count == 15:
                            self.pend(SVCALL)
                        else:
                            self.fault("The program ran into an instruction that the chip does not have.")
                        break
                    if count == 0:
                        value = z
                    elif count == 1:
                        value = not z
                    elif count == 2:
                        value = c
                    elif count == 3:
                        value = not c
                    elif count == 4:
                        value = n
                    elif count == 5:
                        value = not n
                    elif count == 6:
                        value = v
                    elif count == 7:
                        value = not v
                    elif count == 8:
                        value = c and not z
                    elif count == 9:
                        value = not c or z
                    elif count == 10:
                        value = n == v
                    elif count == 11:
                        value = n != v
                    elif count == 12:
                        value = not z and n == v
                    else:
                        value = z or n != v
                    if value:
                        pc = pc + 2 + 2 * ((op & 255 ^ 128) - 128)
                        cycles += 2
                elif kind == 28:  # B
                    pc = pc + 2 + 2 * ((op & 0x7FF ^ 0x400) - 0x400)
                    cycles += 2
                elif kind == 30:  # BL, MSR, MRS and the barriers: 32 bits
                    if pc < 0x40000:
                        total = flash[pc >> 1]
                    else:
                        total = ram[(pc - 0x20000000) & 0x3FFF] | ram[(pc - 0x20000000 + 1) & 0x3FFF] << 8
                    pc += 2
                    cycles += 3
                    if total & 0xD000 == 0xD000:
                        count = op >> 10 & 1
                        value = (count << 24 | (total >> 13 & 1 ^ count ^ 1) << 23 | (total >> 11 & 1 ^ count ^ 1) << 22
                                 | (op & 0x3FF) << 12 | (total & 0x7FF) << 1)
                        if count:
                            value -= 0x2000000
                        r[14] = pc | 1
                        pc = pc + value & WORD
                    else:
                        r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
                        self._special(op, total)
                        break
                else:
                    r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
                    self.fault("The program ran into an instruction that the chip does not have.")
                    break

                if size:
                    cycles += 1
                    if address & size - 1:
                        r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
                        self.fault(f"The program used the odd address 0x{address:08X}.")
                        break
                    if 0x20000000 <= address < 0x20004000:
                        address -= 0x20000000
                        if loads:
                            value = ram[address]
                            if size > 1:
                                value |= ram[address + 1] << 8
                                if size == 4:
                                    value |= ram[address + 2] << 16 | ram[address + 3] << 24
                        else:
                            value = r[d]
                            ram[address] = value & 255
                            if size > 1:
                                ram[address + 1] = value >> 8 & 255
                                if size == 4:
                                    ram[address + 2] = value >> 16 & 255
                                    ram[address + 3] = value >> 24
                    elif loads and address < 0x40000:
                        value = flash[address >> 1]
                        if size == 4:
                            value |= flash[(address >> 1) + 1] << 16
                        elif size == 1:
                            value = value >> 8 * (address & 1) & 255
                    else:
                        r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
                        if loads:
                            value = self.load(address, size)
                        else:
                            self.store(address, r[d], size)
                        limit = min(end, self.next_event)
                        if self.attention:
                            limit = 0
                    if loads:
                        if signed:
                            value = (value ^ 0x80) - 0x80 if size == 1 else (value ^ 0x8000) - 0x8000
                            value = value & WORD
                        r[d] = value
                elif back == 3:
                    cycles += 2
                    if value >= MAGIC and self.active:
                        r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
                        self._leave(value)
                        break
                    pc = value & HALF
                elif back:
                    z = value == 0
                    n = value >> 31
                    if back == 1:
                        r[d] = value
            else:
                r[15], self.cycles, self.n, self.z, self.c, self.v = pc, cycles, n, z, c, v
        return self.cycles - end + budget

    def _stack(self, op: int) -> None:
        """PUSH, POP, CPSIE, CPSID, NOP, WFI, WFE, SEV and BKPT."""
        r, count, listed = self.r, op >> 8 & 15, op & 255
        if count == 4 or count == 5:
            if op & 0x100:
                listed |= 1 << 14
            sp = r[13]
            for register in range(15):
                sp -= 4 * (listed >> register & 1)
            r[13] = sp
            for register in range(15):
                if listed >> register & 1:
                    self.store(sp, r[register], 4)
                    sp += 4
                    self.cycles += 1
        elif count == 12 or count == 13:
            sp = r[13]
            for register in range(8):
                if listed >> register & 1:
                    r[register] = self.load(sp, 4)
                    sp += 4
                    self.cycles += 1
            if op & 0x100:
                value = self.load(sp, 4)
                r[13] = sp + 4
                self.cycles += 3
                if value >= 0xFFFFFFF0 and self.active:
                    self._leave(value)
                else:
                    r[15] = value & 0xFFFFFFFE
            else:
                r[13] = sp
        elif count == 6:  # CPS
            self.masked = op >> 4 & 1
            self.attention = 1
        elif count == 15:
            if listed == 0x30 or listed == 0x20:  # WFI, WFE
                if listed == 0x20 and self.woken:
                    self.woken = False
                else:
                    self.sleeping = not self.pending & self.enabled
            elif listed == 0x40:
                self.woken = True
        else:
            self.fault("The program ran into a breakpoint or an instruction that the chip does not have.")

    def _several(self, op: int) -> None:
        r, base, listed = self.r, op >> 8 & 7, op & 255
        address, loads = r[base], op >> 11 & 1
        if address & 3:
            self.fault(f"The program used the odd address 0x{address:08X}.")
            return
        for register in range(8):
            if listed >> register & 1:
                if loads:
                    r[register] = self.load(address, 4)
                else:
                    self.store(address, r[register], 4)
                address += 4
                self.cycles += 1
        if not loads or not listed >> base & 1:
            r[base] = address & 0xFFFFFFFF

    def _special(self, op: int, second: int) -> None:
        """MRS, MSR and the barriers, which change nothing here."""
        r, which = self.r, second & 255
        if op & 0xFFE0 == 0xF3E0:  # MRS
            if which < 8:
                value = self.active if which & 1 or which >= 5 else 0
                if not which & 4:
                    value |= self.n << 31 | self.z << 30 | self.c << 29 | self.v << 28
            elif which == 8 or which == 9:
                value = r[13] if (which == 9) == (self.threads_psp and not self.active) else self.other_sp
            else:
                value = self.masked if which == 16 else 2 * self.threads_psp if which == 20 else 0
            r[second >> 8 & 15] = value
        elif op & 0xFFE0 == 0xF380:  # MSR
            value = r[op & 15]
            if which < 4:
                self.n, self.z, self.c, self.v = value >> 31, value >> 30 & 1, value >> 29 & 1, value >> 28 & 1
            elif which == 8 or which == 9:
                if (which == 9) == bool(self.threads_psp and not self.active):
                    r[13] = value & 0xFFFFFFFC
                else:
                    self.other_sp = value & 0xFFFFFFFC
            elif which == 16:
                self.masked = value & 1
                self.attention = 1
            elif which == 20 and not self.active and bool(value & 2) != bool(self.threads_psp):
                self.threads_psp = value >> 1 & 1
                r[13], self.other_sp = self.other_sp, r[13]
