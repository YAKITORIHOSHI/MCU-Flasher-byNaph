"""AVR CPU core with pre-decoded threaded dispatch.

Instruction semantics mirror the AVR instruction set as implemented by the
reference emulator (avr8js), including exact SREG flag formulas, cycle counts
and PC semantics (PC counts words; return addresses are word addresses).

The flash image is decoded once into `(handler, a, b)` tuples; the run loop
then executes one Python call per emulated instruction. Self-modifying code is
impossible on AVR flash (SPM writes are unsupported), so pre-decoding is safe.
`build_avr.py` compiles this file and turns that call into a switch over `ops`.
"""

from __future__ import annotations

import heapq
from struct import pack


class EngineError(RuntimeError):
    pass


# SREG bits
SREG_C = 1
SREG_Z = 2
SREG_N = 4
SREG_V = 8
SREG_S = 16
SREG_H = 32
SREG_T = 64
SREG_I = 128


def _two_word(opcode: int) -> bool:
    return (
        (opcode & 0xFE0F) == 0x9000  # LDS
        or (opcode & 0xFE0F) == 0x9200  # STS
        or (opcode & 0xFE0E) == 0x940E  # CALL
        or (opcode & 0xFE0E) == 0x940C  # JMP
    )


# ── instruction handlers ─────────────────────────────────────────────────────
# Each handler: fn(cpu, a, b). Handlers own PC advancement and cycle adds.


def _h_adc(cp, d, r):
    data = cp.data
    sreg = data[95]
    rr = data[r]
    dd = data[d]
    R = (dd + rr + (sreg & 1)) & 0xFF
    data[d] = R
    data[95] = (
        (sreg & 0xC0)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
        | (8 if (R ^ rr) & (dd ^ R) & 0x80 else 0)
        | (1 if dd + rr + (sreg & 1) > 0xFF else 0)
        | (32 if 8 & ((dd & rr) | (rr & ~R) | (~R & dd)) else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_add(cp, d, r):
    data = cp.data
    rr = data[r]
    dd = data[d]
    R = (dd + rr) & 0xFF
    data[d] = R
    data[95] = (
        (data[95] & 0xC0)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
        | (8 if (R ^ rr) & (R ^ dd) & 0x80 else 0)
        | (1 if dd + rr > 0xFF else 0)
        | (32 if 8 & ((dd & rr) | (rr & ~R) | (~R & dd)) else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_adiw(cp, d, k):
    data = cp.data
    addr = d
    value = data[addr] | (data[addr + 1] << 8)
    R = (value + k) & 0xFFFF
    data[addr] = R & 0xFF
    data[addr + 1] = R >> 8
    data[95] = (
        (data[95] & 0xE0)
        | (0 if R else 2)
        | (4 if R & 0x8000 else 0)
        | (8 if (~value & R) & 0x8000 else 0)
        | (1 if (~R & value) & 0x8000 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_and(cp, d, r):
    data = cp.data
    R = data[d] & data[r]
    data[d] = R
    data[95] = (
        (data[95] & 0xE1)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_andi(cp, d, k):
    data = cp.data
    R = data[d] & k
    data[d] = R
    data[95] = (
        (data[95] & 0xE1)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_asr(cp, d, _b):
    data = cp.data
    value = data[d]
    R = (value >> 1) | (value & 0x80)
    data[d] = R
    data[95] = (
        (data[95] & 0xE0)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
        | (value & 1)
        | (8 if ((R >> 7) ^ value) & 1 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_bclr(cp, s, _b):
    cp.data[95] &= ~(1 << s) & 0xFF
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_bset(cp, s, _b):
    cp.data[95] |= 1 << s
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1
    if s == 7:
        cp.irq_from = cp.cycles


def _h_bld(cp, d, b):
    data = cp.data
    t = (data[95] >> 6) & 1
    data[d] = (data[d] & ~(1 << b) & 0xFF) | (t << b)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_bst(cp, d, b):
    data = cp.data
    data[95] = (data[95] & 0xBF) | (0x40 if (data[d] >> b) & 1 else 0)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_brbc(cp, k, s):
    cp.cycles += 1
    if not cp.data[95] & (1 << s):
        cp.pc = (cp.pc + k + 1) & cp.pc_mask
        cp.cycles += 1
    else:
        cp.pc = (cp.pc + 1) & cp.pc_mask


def _h_brbs(cp, k, s):
    cp.cycles += 1
    if cp.data[95] & (1 << s):
        cp.pc = (cp.pc + k + 1) & cp.pc_mask
        cp.cycles += 1
    else:
        cp.pc = (cp.pc + 1) & cp.pc_mask


def _h_call(cp, k, _b):
    ret = (cp.pc + 2) & 0xFFFF
    data = cp.data
    sp = data[93] | (data[94] << 8)
    data[sp] = ret & 0xFF
    data[sp - 1] = (ret >> 8) & 0xFF
    data[94] = (sp - 2) >> 8
    data[93] = (sp - 2) & 0xFF
    cp.pc = k & cp.pc_mask
    cp.cycles += 4


def _h_jmp(cp, k, _b):
    cp.pc = k & cp.pc_mask
    cp.cycles += 3


def _h_cbi(cp, a, b):
    addr = a + 32
    mask = 1 << b
    cp.write_data(addr, cp.read_data(addr) & ~mask & 0xFF, mask)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_sbi(cp, a, b):
    addr = a + 32
    mask = 1 << b
    cp.write_data(addr, cp.read_data(addr) | mask, mask)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_com(cp, d, _b):
    data = cp.data
    R = 0xFF ^ data[d]
    data[d] = R
    data[95] = (
        (data[95] & 0xE1)
        | 1
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_cp(cp, d, r):
    data = cp.data
    v1 = data[d]
    v2 = data[r]
    R = (v1 - v2) & 0x1FF
    data[95] = (
        (data[95] & 0xC0)
        | (0 if R & 0xFF else 2)
        | (4 if R & 0x80 else 0)
        | (8 if (v1 ^ v2) & (v1 ^ R) & 0x80 else 0)
        | (1 if v2 > v1 else 0)
        | (32 if 8 & ((~v1 & v2) | (v2 & R) | (R & ~v1)) else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_cpc(cp, d, r):
    data = cp.data
    sreg = data[95]
    a1 = data[d]
    a2 = data[r]
    res = (a1 - a2 - (sreg & 1)) & 0x1FF
    data[95] = (
        (sreg & 0xC0)
        | (2 if (not (res & 0xFF)) and (sreg >> 1) & 1 else 0)
        | (1 if a2 + (sreg & 1) > a1 else 0)
        | (4 if res & 0x80 else 0)
        | (8 if (a1 ^ a2) & (a1 ^ res) & 0x80 else 0)
        | (32 if 8 & ((~a1 & a2) | (a2 & res) | (res & ~a1)) else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_cpi(cp, d, k):
    data = cp.data
    a1 = data[d]
    res = (a1 - k) & 0x1FF
    data[95] = (
        (data[95] & 0xC0)
        | (0 if res & 0xFF else 2)
        | (4 if res & 0x80 else 0)
        | (8 if (a1 ^ k) & (a1 ^ res) & 0x80 else 0)
        | (1 if k > a1 else 0)
        | (32 if 8 & ((~a1 & k) | (k & res) | (res & ~a1)) else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_cpse(cp, packed, skip):
    data = cp.data
    dd = packed & 0x1F
    r = (packed >> 5) & 0x1F
    if data[dd] == data[r]:
        cp.pc = (cp.pc + skip) & cp.pc_mask
        cp.cycles += skip
    else:
        cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_dec(cp, d, _b):
    data = cp.data
    value = data[d]
    R = (value - 1) & 0xFF
    data[d] = R
    data[95] = (
        (data[95] & 0xE1)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
        | (8 if value == 0x80 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_inc(cp, d, _b):
    data = cp.data
    dd = data[d]
    R = (dd + 1) & 0xFF
    data[d] = R
    data[95] = (
        (data[95] & 0xE1)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
        | (8 if dd == 0x7F else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_eor(cp, d, r):
    data = cp.data
    R = data[d] ^ data[r]
    data[d] = R
    data[95] = (
        (data[95] & 0xE1)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_or(cp, d, r):
    data = cp.data
    R = data[d] | data[r]
    data[d] = R
    data[95] = (
        (data[95] & 0xE1)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_ori(cp, d, k):
    data = cp.data
    R = data[d] | k
    data[d] = R
    data[95] = (
        (data[95] & 0xE1)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_sub(cp, d, r):
    data = cp.data
    v1 = data[d]
    v2 = data[r]
    R = (v1 - v2) & 0xFF
    data[d] = R
    data[95] = (
        (data[95] & 0xC0)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
        | (8 if (v1 ^ v2) & (v1 ^ R) & 0x80 else 0)
        | (1 if v2 > v1 else 0)
        | (32 if 8 & ((~v1 & v2) | (v2 & R) | (R & ~v1)) else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_subi(cp, d, k):
    data = cp.data
    v1 = data[d]
    R = (v1 - k) & 0xFF
    data[d] = R
    data[95] = (
        (data[95] & 0xC0)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
        | (8 if (v1 ^ k) & (v1 ^ R) & 0x80 else 0)
        | (1 if k > v1 else 0)
        | (32 if 8 & ((~v1 & k) | (k & R) | (R & ~v1)) else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_sbc(cp, d, r):
    data = cp.data
    sreg = data[95]
    v1 = data[d]
    v2 = data[r]
    R = (v1 - v2 - (sreg & 1)) & 0x1FF
    data[d] = R & 0xFF
    data[95] = (
        (sreg & 0xC0)
        | (2 if (not (R & 0xFF)) and (sreg >> 1) & 1 else 0)
        | (1 if v2 + (sreg & 1) > v1 else 0)
        | (4 if R & 0x80 else 0)
        | (8 if (v1 ^ v2) & (v1 ^ R) & 0x80 else 0)
        | (32 if 8 & ((~v1 & v2) | (v2 & R) | (R & ~v1)) else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_sbci(cp, d, k):
    data = cp.data
    sreg = data[95]
    v1 = data[d]
    R = (v1 - k - (sreg & 1)) & 0x1FF
    data[d] = R & 0xFF
    data[95] = (
        (sreg & 0xC0)
        | (2 if (not (R & 0xFF)) and (sreg >> 1) & 1 else 0)
        | (1 if k + (sreg & 1) > v1 else 0)
        | (4 if R & 0x80 else 0)
        | (8 if (v1 ^ k) & (v1 ^ R) & 0x80 else 0)
        | (32 if 8 & ((~v1 & k) | (k & R) | (R & ~v1)) else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_in(cp, d, a):
    cp.data[d] = cp.read_data(a + 32)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_out(cp, r, a):
    cp.write_data(a + 32, cp.data[r])
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_ldi(cp, d, k):
    cp.data[d] = k
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_nop(cp, _a, _b):
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_lds(cp, d, k):
    cp.data[d] = cp.read_data(k)
    cp.pc = (cp.pc + 2) & cp.pc_mask
    cp.cycles += 2


def _h_sts(cp, d, k):
    cp.write_data(k, cp.data[d])
    cp.pc = (cp.pc + 2) & cp.pc_mask
    cp.cycles += 2


def _h_ld(cp, d, m):
    # The six displacement bits leave bit 6 free to select Y instead of Z.
    if m >= 0x40:
        cp.data[d] = cp.read_data((cp.data[28] | (cp.data[29] << 8)) + m - 0x40)
    else:
        cp.data[d] = cp.read_data((cp.data[30] | (cp.data[31] << 8)) + m)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_st(cp, r, m):
    if m >= 0x40:
        cp.write_data((cp.data[28] | (cp.data[29] << 8)) + m - 0x40, cp.data[r])
    else:
        cp.write_data((cp.data[30] | (cp.data[31] << 8)) + m, cp.data[r])
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_ldx(cp, d, m):
    x = cp.data[26] | (cp.data[27] << 8)
    if m == 1:  # X+
        cp.data[d] = cp.read_data(x)
        x += 1
        cp.data[26] = x & 0xFF
        cp.data[27] = (x >> 8) & 0xFF
    elif m == 2:  # -X
        x -= 1
        cp.data[26] = x & 0xFF
        cp.data[27] = (x >> 8) & 0xFF
        cp.data[d] = cp.read_data(x & 0xFFFF)
    else:
        cp.data[d] = cp.read_data(x)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_stx(cp, r, m):
    x = cp.data[26] | (cp.data[27] << 8)
    if m == 1:
        cp.write_data(x, cp.data[r])
        x += 1
        cp.data[26] = x & 0xFF
        cp.data[27] = (x >> 8) & 0xFF
    elif m == 2:
        x -= 1
        cp.data[26] = x & 0xFF
        cp.data[27] = (x >> 8) & 0xFF
        cp.write_data(x & 0xFFFF, cp.data[r])
    else:
        cp.write_data(x, cp.data[r])
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_ldy(cp, d, m):
    y = cp.data[28] | (cp.data[29] << 8)
    if m == 1:  # Y+
        cp.data[d] = cp.read_data(y)
        y += 1
        cp.data[28] = y & 0xFF
        cp.data[29] = (y >> 8) & 0xFF
    elif m == 2:  # -Y
        y -= 1
        cp.data[28] = y & 0xFF
        cp.data[29] = (y >> 8) & 0xFF
        cp.data[d] = cp.read_data(y & 0xFFFF)
    else:
        cp.data[d] = cp.read_data(y)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_sty(cp, r, m):
    y = cp.data[28] | (cp.data[29] << 8)
    if m == 1:
        cp.write_data(y, cp.data[r])
        y += 1
        cp.data[28] = y & 0xFF
        cp.data[29] = (y >> 8) & 0xFF
    elif m == 2:
        y -= 1
        cp.data[28] = y & 0xFF
        cp.data[29] = (y >> 8) & 0xFF
        cp.write_data(y & 0xFFFF, cp.data[r])
    else:
        cp.write_data(y, cp.data[r])
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_ldz(cp, d, m):
    z = cp.data[30] | (cp.data[31] << 8)
    if m == 1:  # Z+
        cp.data[d] = cp.read_data(z)
        z += 1
        cp.data[30] = z & 0xFF
        cp.data[31] = (z >> 8) & 0xFF
    elif m == 2:  # -Z
        z -= 1
        cp.data[30] = z & 0xFF
        cp.data[31] = (z >> 8) & 0xFF
        cp.data[d] = cp.read_data(z & 0xFFFF)
    else:
        cp.data[d] = cp.read_data(z)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_stz(cp, r, m):
    z = cp.data[30] | (cp.data[31] << 8)
    if m == 1:
        cp.write_data(z, cp.data[r])
        z += 1
        cp.data[30] = z & 0xFF
        cp.data[31] = (z >> 8) & 0xFF
    elif m == 2:
        z -= 1
        cp.data[30] = z & 0xFF
        cp.data[31] = (z >> 8) & 0xFF
        cp.write_data(z & 0xFFFF, cp.data[r])
    else:
        cp.write_data(z, cp.data[r])
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_lpm(cp, d, inc):
    z = cp.data[30] | (cp.data[31] << 8)
    cp.data[d] = cp.flash_bytes[z] if z < len(cp.flash_bytes) else 0
    if inc:
        z += 1
        cp.data[30] = z & 0xFF
        cp.data[31] = (z >> 8) & 0xFF
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 3


def _h_mov(cp, d, r):
    cp.data[d] = cp.data[r]
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_movw(cp, d, r):
    data = cp.data
    d2 = d * 2
    r2 = r * 2
    data[d2] = data[r2]
    data[d2 + 1] = data[r2 + 1]
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_mul(cp, d, r):
    data = cp.data
    R = data[d] * data[r]
    data[0] = R & 0xFF
    data[1] = (R >> 8) & 0xFF
    data[95] = (data[95] & 0xFC) | (0 if R & 0xFFFF else 2) | (1 if R & 0x8000 else 0)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_muls(cp, d, r):
    data = cp.data
    v1 = data[d + 16] - 256 if data[d + 16] & 0x80 else data[d + 16]
    v2 = data[r + 16] - 256 if data[r + 16] & 0x80 else data[r + 16]
    R = v1 * v2
    data[0] = R & 0xFF
    data[1] = (R >> 8) & 0xFF
    data[95] = (data[95] & 0xFC) | (0 if R & 0xFFFF else 2) | (1 if R & 0x8000 else 0)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_mulsu(cp, d, r):
    data = cp.data
    v1 = data[d + 16] - 256 if data[d + 16] & 0x80 else data[d + 16]
    R = v1 * data[r + 16]
    data[0] = R & 0xFF
    data[1] = (R >> 8) & 0xFF
    data[95] = (data[95] & 0xFC) | (0 if R & 0xFFFF else 2) | (1 if R & 0x8000 else 0)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_fmul(cp, d, r):
    data = cp.data
    R = (data[d + 16] * data[r + 16]) << 1
    data[0] = R & 0xFF
    data[1] = (R >> 8) & 0xFF
    data[95] = (data[95] & 0xFC) | (0 if R & 0xFFFF else 2) | (1 if (data[d + 16] * data[r + 16]) & 0x8000 else 0)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_neg(cp, d, _b):
    data = cp.data
    value = data[d]
    R = (0 - value) & 0xFF
    data[d] = R
    data[95] = (
        (data[95] & 0xC0)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
        | (8 if R == 0x80 else 0)
        | (1 if R else 0)
        | (32 if 8 & (R | value) else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_pop(cp, d, _b):
    data = cp.data
    sp = (data[93] | (data[94] << 8)) + 1
    data[94] = sp >> 8
    data[93] = sp & 0xFF
    data[d] = data[sp]
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_push(cp, d, _b):
    data = cp.data
    sp = data[93] | (data[94] << 8)
    data[sp] = data[d]
    sp -= 1
    data[94] = sp >> 8
    data[93] = sp & 0xFF
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_rcall(cp, k, _b):
    ret = (cp.pc + 1) & 0xFFFF
    data = cp.data
    sp = data[93] | (data[94] << 8)
    data[sp] = ret & 0xFF
    data[sp - 1] = (ret >> 8) & 0xFF
    data[94] = (sp - 2) >> 8
    data[93] = (sp - 2) & 0xFF
    cp.pc = (cp.pc + k + 1) & cp.pc_mask
    cp.cycles += 3


def _h_ret(cp, _a, _b):
    data = cp.data
    sp = (data[93] | (data[94] << 8)) + 2
    data[94] = sp >> 8
    data[93] = sp & 0xFF
    cp.pc = ((data[sp - 1] << 8) + data[sp]) & cp.pc_mask
    cp.cycles += 4


def _h_reti(cp, _a, _b):
    data = cp.data
    sp = (data[93] | (data[94] << 8)) + 2
    data[94] = sp >> 8
    data[93] = sp & 0xFF
    cp.pc = ((data[sp - 1] << 8) + data[sp]) & cp.pc_mask
    data[95] |= 0x80
    cp.cycles += 4
    cp.irq_from = cp.cycles


def _h_rjmp(cp, k, _b):
    cp.pc = (cp.pc + k + 1) & cp.pc_mask
    cp.cycles += 2


def _h_ijmp(cp, _a, _b):
    cp.pc = (cp.data[30] | (cp.data[31] << 8)) & cp.pc_mask
    cp.cycles += 2


def _h_icall(cp, _a, _b):
    data = cp.data
    ret = (cp.pc + 1) & 0xFFFF
    sp = data[93] | (data[94] << 8)
    data[sp] = ret & 0xFF
    data[sp - 1] = (ret >> 8) & 0xFF
    data[94] = (sp - 2) >> 8
    data[93] = (sp - 2) & 0xFF
    cp.pc = (data[30] | (data[31] << 8)) & cp.pc_mask
    cp.cycles += 3


def _h_lsr(cp, d, _b):
    data = cp.data
    value = data[d]
    R = value >> 1
    data[d] = R
    data[95] = (
        (data[95] & 0xE0)
        | (0 if R else 2)
        | (value & 1)
        | (8 if value & 1 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_ror(cp, d, _b):
    data = cp.data
    sreg = data[95]
    dd = data[d]
    R = (dd >> 1) | ((sreg & 1) << 7)
    data[d] = R
    data[95] = (
        (sreg & 0xE0)
        | (0 if R else 2)
        | (4 if R & 0x80 else 0)
        | (1 if dd & 1 else 0)
        | (8 if ((R >> 7) ^ dd) & 1 else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_sbiw(cp, d, k):
    data = cp.data
    a = data[d] | (data[d + 1] << 8)
    R = (a - k) & 0xFFFF
    data[d] = R & 0xFF
    data[d + 1] = R >> 8
    data[95] = (
        (data[95] & 0xE0)  # SBIW leaves H unchanged
        | (0 if R else 2)
        | (4 if R & 0x8000 else 0)
        | (8 if (a & ~R) & 0x8000 else 0)
        | (1 if k > a else 0)
    )
    sreg = data[95]
    if ((sreg >> 2) ^ (sreg >> 3)) & 1:  # S = N xor V
        data[95] = sreg | 16
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_sbic(cp, a, packed):
    # packed = (skip << 3) | bit
    cp.cycles += 1
    if cp.read_data(a + 32) & (1 << (packed & 7)):
        cp.pc = (cp.pc + 1) & cp.pc_mask
    else:
        skip = packed >> 3
        cp.pc = (cp.pc + skip) & cp.pc_mask
        cp.cycles += skip - 1


def _h_sbis(cp, a, packed):
    cp.cycles += 1
    if cp.read_data(a + 32) & (1 << (packed & 7)):
        skip = packed >> 3
        cp.pc = (cp.pc + skip) & cp.pc_mask
        cp.cycles += skip - 1
    else:
        cp.pc = (cp.pc + 1) & cp.pc_mask


def _h_sbrc(cp, packed, bit):
    # SBRC: skip the next instruction if the bit is CLEARED
    cp.cycles += 1
    if cp.data[packed & 0x1F] & (1 << bit):
        cp.pc = (cp.pc + 1) & cp.pc_mask
    else:
        skip = packed >> 5
        cp.pc = (cp.pc + skip) & cp.pc_mask
        cp.cycles += skip - 1


def _h_sbrs(cp, packed, bit):
    cp.cycles += 1
    if cp.data[packed & 0x1F] & (1 << bit):
        skip = packed >> 5
        cp.pc = (cp.pc + skip) & cp.pc_mask
        cp.cycles += skip - 1
    else:
        cp.pc = (cp.pc + 1) & cp.pc_mask


def _h_swap(cp, d, _b):
    data = cp.data
    i = data[d]
    data[d] = ((i & 0xF) << 4) | (i >> 4)
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_sleep(cp, _a, _b):
    # The processor stays on this instruction until an interrupt takes it on.
    if not cp.sleeping:
        cp.sleeping = cp.watchdog is None or cp.watchdog.sleep()
    if not cp.sleeping:
        cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_wdr(cp, _a, _b):
    if cp.watchdog is not None:
        cp.watchdog.kick()
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_break(cp, _a, _b):
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


def _h_xch(cp, d, _b):
    data = cp.data
    z = data[30] | (data[31] << 8)
    data[d], data[z] = data[z], data[d]
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_lac(cp, d, _b):
    data = cp.data
    z = data[30] | (data[31] << 8)
    value = cp.read_data(z)
    cp.write_data(z, value & (~data[d] & 0xFF))
    data[d] = value
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_las(cp, d, _b):
    data = cp.data
    z = data[30] | (data[31] << 8)
    value = cp.read_data(z)
    cp.write_data(z, value | data[d])
    data[d] = value
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_lat(cp, d, _b):
    data = cp.data
    z = data[30] | (data[31] << 8)
    value = cp.read_data(z)
    cp.write_data(z, value ^ data[d])
    data[d] = value
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 2


def _h_undefined(cp, _a, _b):
    # Unimplemented/reserved opcodes behave as NOP (matches the reference).
    cp.pc = (cp.pc + 1) & cp.pc_mask
    cp.cycles += 1


# ── the CPU ──────────────────────────────────────────────────────────────────


class AVRCPU:
    """ATmega328P-compatible CPU. `flash_bytes` is a 32 KiB (or smaller, padded)
    little-endian image."""

    def __init__(self, flash_bytes: bytearray, sram_top: int = 0x8FF):
        words = (len(flash_bytes) + 1) // 2
        if words & (words - 1):
            raise EngineError("flash word count must be a power of two")
        self.flash_bytes = flash_bytes
        self.pc_mask = words - 1
        self.data = bytearray(0x900)  # 0x0000..0x08FF
        self.flash_size_words = words
        self.pc = 0
        self.cycles = 0
        self.sleeping = False
        self.watchdog = None  # attached by the machine
        self.read_hooks: dict[int, object] = {}
        self.write_hooks: dict[int, object] = {}
        self.pending: dict[int, tuple] = {}  # vector word addr -> (irq, constant)
        self._next_irq_addr = -1
        # delay() and micros() read timer 0 hundreds of thousands of times a second. Between these two cycles its
        # counter only counts up from zero, once in timer_div cycles, so the registers at these two addresses need
        # no hook. AVRTimer._share sets this.
        self.timer_start = self.timer_end = 0
        self.irq_from = -1  # an interrupt waits until the chip has come further than this
        self.timer_div = self.timer_count = self.timer_flags = 0
        self.code: list[tuple] = []
        self.ops = b""  # the same program for the compiled loop: handler number, a and b for each word
        self.running = False
        self.sram_top = sram_top
        self._events: list[tuple] = []
        self._event_seq = _seq_counter()
        self._predecode()
        self.reset()

    # ── data-space access (hook-aware) ───────────────────────────────────────
    def read_data(self, addr: int) -> int:
        if addr >= len(self.data):
            addr &= 0xFFFF
            if addr >= len(self.data):
                return 0  # beyond internal SRAM: reads as 0
        if 32 <= addr < 256:  # only the I/O registers have hooks
            if self.cycles < self.timer_end:
                if addr == self.timer_count:
                    return (self.cycles - self.timer_start) // self.timer_div
                if addr == self.timer_flags:
                    return self.data[addr]
            hook = self.read_hooks.get(addr)
            if hook is not None:
                return hook(addr)
        return self.data[addr]

    def write_data(self, addr: int, value: int, mask: int = 0xFF) -> None:
        if addr >= len(self.data):
            addr &= 0xFFFF
            if addr >= len(self.data):
                return  # beyond internal SRAM: write ignored
        if addr < 256:
            hook = self.write_hooks.get(addr)
            if hook is not None and hook(value & 0xFF, self.data[addr], addr, mask):
                return
            if addr == 95 and value & 128:
                self.irq_from = self.cycles + 1  # the end of the OUT that writes it
        data = self.data
        data[addr] = (data[addr] & ~mask & 0xFF) | (value & mask)

    # ── interrupts ───────────────────────────────────────────────────────────
    # irq tuple: (address, flag_register, flag_mask, enable_register, enable_mask,
    #             constant)
    def set_interrupt_flag(self, irq: tuple) -> None:
        _, flag_reg, flag_mask, enable_reg, enable_mask, constant = irq
        data = self.data
        data[flag_reg] |= flag_mask
        if data[enable_reg] & enable_mask:
            self.queue_interrupt(irq)

    def queue_interrupt(self, irq: tuple) -> None:
        addr = irq[0]
        self.pending[addr] = irq
        if self._next_irq_addr == -1 or addr < self._next_irq_addr:
            self._next_irq_addr = addr

    def clear_interrupt(self, irq: tuple, clear_flag: bool = True) -> None:
        addr, flag_reg, flag_mask = irq[0], irq[1], irq[2]
        if clear_flag:
            self.data[flag_reg] &= ~flag_mask & 0xFF
        if addr in self.pending:
            del self.pending[addr]
            if self._next_irq_addr == addr:
                self._next_irq_addr = min(self.pending) if self.pending else -1

    def clear_interrupt_by_flag(self, irq: tuple, value: int) -> None:
        if value & irq[2]:
            self.data[irq[1]] &= ~irq[2] & 0xFF
            self.clear_interrupt(irq, clear_flag=False)

    def update_interrupt_enable(self, irq: tuple, register_value: int) -> None:
        enable_mask, flag_reg, flag_mask = irq[4], irq[1], irq[2]
        if register_value & enable_mask:
            if self.data[flag_reg] & flag_mask:
                self.queue_interrupt(irq)
        else:
            self.clear_interrupt(irq, clear_flag=False)

    def _take_interrupt(self, addr: int) -> None:
        irq = self.pending.pop(addr)
        if self.sleeping:
            self.sleeping = False
            self.pc = (self.pc + 1) & self.pc_mask
            if self.watchdog is not None:
                self.watchdog.wake()
        data = self.data
        sp = data[93] | (data[94] << 8)
        pc = self.pc & 0xFFFF
        data[sp] = pc & 0xFF
        data[sp - 1] = (pc >> 8) & 0xFF
        data[94] = (sp - 2) >> 8
        data[93] = (sp - 2) & 0xFF
        data[95] &= 0x7F  # clear I
        self.cycles += 2
        self.pc = addr & self.pc_mask
        # refresh the pending-interrupt index (addr was just consumed)
        self._next_irq_addr = min(self.pending) if self.pending else -1
        if not irq[5]:  # not constant → clear the source flag
            data[irq[1]] &= ~irq[2] & 0xFF

    # ── clock events (peripheral/part timers) ────────────────────────────────
    def add_clock_event(self, callback, cycles: int) -> None:
        heapq.heappush(self._events, (self.cycles + max(1, cycles), next(self._event_seq), callback))

    def clear_clock_event(self, callback) -> bool:
        events = self._events
        found = False
        kept = [e for e in events if not (e[2] is callback and (found := True))]
        if found:
            # Mutate in place: run-loop callbacks hold a reference to the heap.
            events[:] = kept
            heapq.heapify(events)
        return found

    # ── reset ────────────────────────────────────────────────────────────────
    def reset(self) -> None:
        self.data[:] = bytes(len(self.data))
        self.data[95] = 0
        sp = self.sram_top
        self.data[93] = sp & 0xFF
        self.data[94] = sp >> 8
        self.pc = 0
        self.cycles = self.timer_end = 0
        self.irq_from = -1
        self.pending.clear()
        self._next_irq_addr = -1
        self._events = []
        self._event_seq = _seq_counter()
        self.sleeping = False

    # ── pre-decode ───────────────────────────────────────────────────────────
    def _predecode(self) -> None:
        fb = self.flash_bytes
        n = len(fb) // 2
        code: list[tuple | None] = [None] * n
        i = 0
        get = int.from_bytes
        while i < n:
            opcode = fb[2 * i] | (fb[2 * i + 1] << 8)
            entry, size = _decode(opcode, fb, i, n)
            code[i] = entry
            if size == 2:
                code[i + 1] = None
            i += size
        self.code = code
        numbers = {name: number for number, name in enumerate(sorted(n for n in globals() if n.startswith("_h_")))}
        numbers = [value for entry in code
                   for value in ((numbers[entry[0].__name__], entry[1], entry[2]) if entry else (-1, 0, 0))]
        self.ops = pack(f"{len(numbers)}i", *numbers)

    # ── execution ────────────────────────────────────────────────────────────
    def run(self, cycle_budget: int) -> int:
        """Execute up to `cycle_budget` cycles. Returns cycles executed.

        Interrupts are serviced and clock events fired at 16-instruction
        granularity (bounded latency, plenty for Arduino-class sketches).
        """
        end = self.cycles + cycle_budget
        code = self.code
        events = self._events
        check = 16
        while self.cycles < end:
            if check == 0:
                check = 16
                # clock events due?
                while events:
                    due = events[0][0]
                    if due > self.cycles:
                        break
                    _, _, cb = heapq.heappop(events)
                    cb()
                # pending interrupt?
                if self._next_irq_addr != -1 and self.data[95] & 0x80:
                    if self.cycles > self.irq_from:
                        self._take_interrupt(self._next_irq_addr)
                        continue
                    check = 1  # one more instruction runs after the one that allows interrupts, as on the chip
                if self.sleeping:
                    # Idle: no instruction progress; advance virtual cycles so
                    # scheduled wakeups (USART rx, timer ticks) still arrive.
                    nxt = events[0][0] if events else end
                    if nxt > end:
                        nxt = end
                    self.cycles = nxt
                    continue
            check -= 1
            # build_avr.py: from here to the end of the loop becomes the switch.
            entry = code[self.pc]
            if entry is None:
                self.pc = (self.pc + 1) & self.pc_mask
                self.cycles += 1
                continue
            entry[0](self, entry[1], entry[2])
        return cycle_budget


class _seq_counter:
    def __init__(self) -> None:
        self.n = 0

    def __next__(self) -> int:
        self.n += 1
        return self.n


def _decode(opcode: int, fb: bytes, index: int, word_count: int) -> tuple[tuple, int]:
    """Decode one opcode into ((handler, a, b), word_size)."""
    next_word = (fb[2 * index + 2] | (fb[2 * index + 3] << 8)) if index + 1 < word_count else 0

    # Ordered roughly by expected dynamic frequency in Arduino code.
    if opcode & 0xF000 == 0xE000:  # LDI
        return (_h_ldi, ((opcode & 0xF0) >> 4) + 16, (opcode & 0xF) | ((opcode & 0xF00) >> 4)), 1
    if opcode & 0xF000 == 0xC000:  # RJMP (12-bit signed offset)
        k = opcode & 0xFFF
        return (_h_rjmp, k - 0x1000 if k & 0x800 else k, 0), 1
    if opcode & 0xFC00 == 0x0C00:  # ADD (incl. LSL)
        return _pair(opcode, _h_add), 1
    if opcode & 0xFC00 == 0x1C00:  # ADC (incl. ROL)
        return _pair(opcode, _h_adc), 1
    if opcode & 0xFC00 == 0x1800:  # SUB
        return _pair(opcode, _h_sub), 1
    if opcode & 0xFC00 == 0x0800:  # SBC
        return _pair(opcode, _h_sbc), 1
    if opcode & 0xFC00 == 0x1400:  # CP
        return _pair(opcode, _h_cp), 1
    if opcode & 0xFC00 == 0x0400:  # CPC
        return _pair(opcode, _h_cpc), 1
    if opcode & 0xFC00 == 0x1000:  # CPSE
        d = (opcode & 0x1F0) >> 4
        r = (opcode & 0xF) | ((opcode & 0x200) >> 5)
        skip = 3 if _two_word(next_word) else 2
        return (_h_cpse, d | (r << 5), skip), 1
    if opcode & 0xFC00 == 0x2000:  # AND (incl. TST)
        return _pair(opcode, _h_and), 1
    if opcode & 0xFC00 == 0x2400:  # EOR (incl. CLR)
        return _pair(opcode, _h_eor), 1
    if opcode & 0xFC00 == 0x2800:  # OR
        return _pair(opcode, _h_or), 1
    if opcode & 0xFC00 == 0x2C00:  # MOV
        return _pair(opcode, _h_mov), 1
    if opcode & 0xFC00 == 0x9C00:  # MUL
        return _pair(opcode, _h_mul), 1
    if opcode & 0xF000 == 0x7000:  # ANDI
        return (_h_andi, ((opcode & 0xF0) >> 4) + 16, (opcode & 0xF) | ((opcode & 0xF00) >> 4)), 1
    if opcode & 0xF000 == 0x6000:  # ORI/SBR
        return (_h_ori, ((opcode & 0xF0) >> 4) + 16, (opcode & 0xF) | ((opcode & 0xF00) >> 4)), 1
    if opcode & 0xF000 == 0x3000:  # CPI
        return (_h_cpi, ((opcode & 0xF0) >> 4) + 16, (opcode & 0xF) | ((opcode & 0xF00) >> 4)), 1
    if opcode & 0xF000 == 0x5000:  # SUBI
        return (_h_subi, ((opcode & 0xF0) >> 4) + 16, (opcode & 0xF) | ((opcode & 0xF00) >> 4)), 1
    if opcode & 0xF000 == 0x4000:  # SBCI
        return (_h_sbci, ((opcode & 0xF0) >> 4) + 16, (opcode & 0xF) | ((opcode & 0xF00) >> 4)), 1
    if opcode & 0xF000 == 0xD000:  # RCALL (12-bit signed offset)
        k = opcode & 0xFFF
        return (_h_rcall, k - 0x1000 if k & 0x800 else k, 0), 1
    if opcode & 0xF800 == 0xF000:  # BRBS (0xF000) / BRBC (0xF400)
        k = (opcode & 0x1F8) >> 3
        if opcode & 0x200:
            k -= 0x40
        if opcode & 0x400:  # BRBC
            return (_h_brbc, k, opcode & 7), 1
        return (_h_brbs, k, opcode & 7), 1
    if opcode & 0xFE08 == 0xFC00:  # SBRC
        d = (opcode & 0x1F0) >> 4
        b = opcode & 7
        skip = 3 if _two_word(next_word) else 2
        return (_h_sbrc, d | (skip << 5), b), 1
    if opcode & 0xFE08 == 0xFE00:  # SBRS
        d = (opcode & 0x1F0) >> 4
        b = opcode & 7
        skip = 3 if _two_word(next_word) else 2
        return (_h_sbrs, d | (skip << 5), b), 1
    if opcode & 0xFF00 == 0x9900:  # SBIC
        a = (opcode & 0xF8) >> 3
        skip = 3 if _two_word(next_word) else 2
        return (_h_sbic, a, (skip << 3) | (opcode & 7)), 1
    if opcode & 0xFF00 == 0x9B00:  # SBIS
        a = (opcode & 0xF8) >> 3
        skip = 3 if _two_word(next_word) else 2
        return (_h_sbis, a, (skip << 3) | (opcode & 7)), 1
    if opcode & 0xFE0F == 0x9000:  # LDS
        return (_h_lds, (opcode & 0x1F0) >> 4, next_word), 2
    if opcode & 0xFE0F == 0x9200:  # STS
        return (_h_sts, (opcode & 0x1F0) >> 4, next_word), 2
    if opcode & 0xFE0E == 0x940C:  # JMP
        k = next_word | ((opcode & 1) << 16) | ((opcode & 0x1F0) << 13)
        return (_h_jmp, k, 0), 2
    if opcode & 0xFE0E == 0x940E:  # CALL
        k = next_word | ((opcode & 1) << 16) | ((opcode & 0x1F0) << 13)
        return (_h_call, k, 0), 2
    # LD/ST families — order matters: q-form (LDD/STD) checked before plain.
    if opcode & 0xD208 == 0x8008 and ((opcode & 7) | ((opcode & 0xC00) >> 7) | ((opcode & 0x2000) >> 8)):
        # LDD Y+q
        q = (opcode & 7) | ((opcode & 0xC00) >> 7) | ((opcode & 0x2000) >> 8)
        return (_h_ld, (opcode & 0x1F0) >> 4, 0x40 + q), 1
    if opcode & 0xD208 == 0x8000 and ((opcode & 7) | ((opcode & 0xC00) >> 7) | ((opcode & 0x2000) >> 8)):
        # LDD Z+q
        q = (opcode & 7) | ((opcode & 0xC00) >> 7) | ((opcode & 0x2000) >> 8)
        return (_h_ld, (opcode & 0x1F0) >> 4, q), 1
    if opcode & 0xD208 == 0x8208 and ((opcode & 7) | ((opcode & 0xC00) >> 7) | ((opcode & 0x2000) >> 8)):
        # STD Y+q
        q = (opcode & 7) | ((opcode & 0xC00) >> 7) | ((opcode & 0x2000) >> 8)
        return (_h_st, ((opcode & 0x1F0) >> 4), 0x40 + q), 1
    if opcode & 0xD208 == 0x8200 and ((opcode & 7) | ((opcode & 0xC00) >> 7) | ((opcode & 0x2000) >> 8)):
        # STD Z+q
        q = (opcode & 7) | ((opcode & 0xC00) >> 7) | ((opcode & 0x2000) >> 8)
        return (_h_st, ((opcode & 0x1F0) >> 4), q), 1
    if opcode & 0xFE0F == 0x900C:  # LD X
        return (_h_ldx, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x900D:  # LD X+
        return (_h_ldx, (opcode & 0x1F0) >> 4, 1), 1
    if opcode & 0xFE0F == 0x900E:  # LD -X
        return (_h_ldx, (opcode & 0x1F0) >> 4, 2), 1
    if opcode & 0xFE0F == 0x8008:  # LD Y
        return (_h_ldy, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9009:  # LD Y+
        return (_h_ldy, (opcode & 0x1F0) >> 4, 1), 1
    if opcode & 0xFE0F == 0x900A:  # LD -Y
        return (_h_ldy, (opcode & 0x1F0) >> 4, 2), 1
    if opcode & 0xFE0F == 0x8000:  # LD Z
        return (_h_ldz, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9001:  # LD Z+
        return (_h_ldz, (opcode & 0x1F0) >> 4, 1), 1
    if opcode & 0xFE0F == 0x9002:  # LD -Z
        return (_h_ldz, (opcode & 0x1F0) >> 4, 2), 1
    if opcode & 0xFE0F == 0x920C:  # ST X
        return (_h_stx, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x920D:  # ST X+
        return (_h_stx, (opcode & 0x1F0) >> 4, 1), 1
    if opcode & 0xFE0F == 0x920E:  # ST -X
        return (_h_stx, (opcode & 0x1F0) >> 4, 2), 1
    if opcode & 0xFE0F == 0x8208:  # ST Y
        return (_h_sty, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9209:  # ST Y+
        return (_h_sty, (opcode & 0x1F0) >> 4, 1), 1
    if opcode & 0xFE0F == 0x920A:  # ST -Y
        return (_h_sty, (opcode & 0x1F0) >> 4, 2), 1
    if opcode & 0xFE0F == 0x8200:  # ST Z
        return (_h_stz, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9201:  # ST Z+
        return (_h_stz, (opcode & 0x1F0) >> 4, 1), 1
    if opcode & 0xFE0F == 0x9202:  # ST -Z
        return (_h_stz, (opcode & 0x1F0) >> 4, 2), 1
    if opcode & 0xF800 == 0xB000:  # IN
        return (_h_in, (opcode & 0x1F0) >> 4, (opcode & 0xF) | ((opcode & 0x600) >> 5)), 1
    if opcode & 0xF800 == 0xB800:  # OUT
        return (_h_out, (opcode & 0x1F0) >> 4, (opcode & 0xF) | ((opcode & 0x600) >> 5)), 1
    if opcode & 0xFF00 == 0x9800:  # CBI
        return (_h_cbi, (opcode & 0xF8) >> 3, opcode & 7), 1
    if opcode & 0xFF00 == 0x9A00:  # SBI
        return (_h_sbi, (opcode & 0xF8) >> 3, opcode & 7), 1
    if opcode & 0xFF00 == 0x9600:  # ADIW
        return (_h_adiw, 24 + 2 * ((opcode & 0x30) >> 4), (opcode & 0xF) | ((opcode & 0xC0) >> 2)), 1
    if opcode & 0xFF00 == 0x9700:  # SBIW
        return (_h_sbiw, 24 + 2 * ((opcode & 0x30) >> 4), (opcode & 0xF) | ((opcode & 0xC0) >> 2)), 1
    if opcode == 0x9508:  # RET
        return (_h_ret, 0, 0), 1
    if opcode == 0x9518:  # RETI
        return (_h_reti, 0, 0), 1
    if opcode == 0x9509:  # ICALL
        return (_h_icall, 0, 0), 1
    if opcode == 0x9409:  # IJMP
        return (_h_ijmp, 0, 0), 1
    if opcode == 0x95C8:  # LPM (r0)
        return (_h_lpm, 0, 0), 1
    if opcode & 0xFE0F == 0x9004:  # LPM Rd, Z
        return (_h_lpm, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9005:  # LPM Rd, Z+
        return (_h_lpm, (opcode & 0x1F0) >> 4, 1), 1
    if opcode == 0x0000:  # NOP
        return (_h_nop, 0, 0), 1
    if opcode == 0x95A8:  # WDR
        return (_h_wdr, 0, 0), 1
    if opcode == 0x9588:  # SLEEP
        return (_h_sleep, 0, 0), 1
    if opcode == 0x9598:  # BREAK
        return (_h_break, 0, 0), 1
    if opcode == 0x0100 or opcode & 0xFF00 == 0x0100:  # MOVW
        return (_h_movw, (opcode & 0xF0) >> 4, opcode & 0xF), 1
    if opcode & 0xFF00 == 0x0200:  # MULS
        return (_h_muls, (opcode & 0xF0) >> 4, opcode & 0xF), 1
    if opcode & 0xFF88 == 0x0300:  # MULSU
        return (_h_mulsu, (opcode & 0x70) >> 4, opcode & 7), 1
    if opcode & 0xFF88 == 0x0308:  # FMUL
        return (_h_fmul, (opcode & 0x70) >> 4, opcode & 7), 1
    if opcode & 0xFE0F == 0x9400:  # COM
        return (_h_com, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9401:  # NEG
        return (_h_neg, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9402:  # SWAP
        return (_h_swap, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9403:  # INC
        return (_h_inc, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9405:  # ASR
        return (_h_asr, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9406:  # LSR
        return (_h_lsr, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9407:  # ROR
        return (_h_ror, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x940A:  # DEC
        return (_h_dec, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFF8F == 0x9488:  # BCLR
        return (_h_bclr, (opcode & 0x70) >> 4, 0), 1
    if opcode & 0xFF8F == 0x9408:  # BSET
        return (_h_bset, (opcode & 0x70) >> 4, 0), 1
    if opcode & 0xFE08 == 0xF800:  # BLD
        return (_h_bld, (opcode & 0x1F0) >> 4, opcode & 7), 1
    if opcode & 0xFE08 == 0xFA00:  # BST
        return (_h_bst, (opcode & 0x1F0) >> 4, opcode & 7), 1
    if opcode & 0xFE0F == 0x920F:  # PUSH
        return (_h_push, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x900F:  # POP
        return (_h_pop, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9204:  # XCH
        return (_h_xch, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9206:  # LAC
        return (_h_lac, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9205:  # LAS
        return (_h_las, (opcode & 0x1F0) >> 4, 0), 1
    if opcode & 0xFE0F == 0x9207:  # LAT
        return (_h_lat, (opcode & 0x1F0) >> 4, 0), 1
    # everything else (ELPM/EICALL/EIJMP/SPM/DES/undefined) behaves as NOP
    return (_h_undefined, 0, 0), 1


def _pair(opcode: int, handler) -> tuple:
    d = (opcode & 0x1F0) >> 4
    r = (opcode & 0xF) | ((opcode & 0x200) >> 5)
    return (handler, d, r)
