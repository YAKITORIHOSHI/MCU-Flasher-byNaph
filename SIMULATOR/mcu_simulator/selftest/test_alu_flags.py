"""Exhaustive SREG check for the ALU handlers against the ATmega328P datasheet
formulas. Signed branches (BRLT/BRGE) read S = N xor V, so a wrong S breaks
ordinary C code such as the Servo library's channel loop."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sim.avr import core

C, Z, N, V, S, H = 1, 2, 4, 8, 16, 32
D, R = 16, 17


def flags(result: int, *, c=0, h=0, v=0, z=None, keep=0) -> int:
    n = N if result & 0x80 else 0
    zero = (Z if not (result & 0xFF) else 0) if z is None else z
    s = S if bool(n) != bool(v) else 0
    return keep | (C if c else 0) | zero | n | (V if v else 0) | s | (H if h else 0)


def ref_add(a, b, cin):
    r = (a + b + cin) & 0xFF
    h = ((a & b) | (b & ~r) | (~r & a)) & 8
    v = ((a ^ r) & (b ^ r)) & 0x80
    return r, dict(c=a + b + cin > 0xFF, h=h, v=v)


def ref_sub(a, b, cin, old_z=None):
    r = (a - b - cin) & 0xFF
    h = ((~a & b) | (b & r) | (r & ~a)) & 8
    v = ((a ^ b) & (a ^ r)) & 0x80
    z = None if old_z is None else (Z if r == 0 and old_z else 0)
    return r, dict(c=b + cin > a, h=h, v=v, z=z)


def main() -> int:
    cpu = core.AVRCPU(bytearray(0x8000))
    data = cpu.data
    failures = []

    def run(handler, a, b, sreg, two_regs=True):
        data[D] = a
        data[R] = b
        data[95] = sreg
        cpu.pc = 0
        handler(cpu, D, R if two_regs else b)
        return data[D], data[95]

    binary = [
        ("ADD", core._h_add, True, lambda a, b, s: ref_add(a, b, 0), True),
        ("ADC", core._h_adc, True, lambda a, b, s: ref_add(a, b, s & 1), True),
        ("SUB", core._h_sub, True, lambda a, b, s: ref_sub(a, b, 0), True),
        ("SBC", core._h_sbc, True, lambda a, b, s: ref_sub(a, b, s & 1, s & Z), True),
        ("CP", core._h_cp, True, lambda a, b, s: ref_sub(a, b, 0), False),
        ("CPC", core._h_cpc, True, lambda a, b, s: ref_sub(a, b, s & 1, s & Z), False),
        ("SUBI", core._h_subi, False, lambda a, b, s: ref_sub(a, b, 0), True),
        ("SBCI", core._h_sbci, False, lambda a, b, s: ref_sub(a, b, s & 1, s & Z), True),
        ("CPI", core._h_cpi, False, lambda a, b, s: ref_sub(a, b, 0), False),
    ]
    for name, handler, two, ref, writes in binary:
        for sreg_in in (0x00, 0x01, 0x02, 0x03, 0xC3):
            for a in range(256):
                for b in range(256):
                    got_r, got_s = run(handler, a, b, sreg_in, two)
                    r, f = ref(a, b, sreg_in)
                    want = flags(r, keep=sreg_in & 0xC0, **f)
                    if got_s != want or (writes and got_r != r) or (not writes and got_r != a):
                        failures.append(f"{name} {a:#04x},{b:#04x} sreg={sreg_in:#04x}: "
                                        f"got {got_r:#04x}/{got_s:08b} want {r:#04x}/{want:08b}")
                        break

    for sreg_in in (0x00, 0x21, 0xE3):
        keep_h = sreg_in & 0xE0
        keep_hc = sreg_in & 0xE1
        for a in range(256):
            cases = {
                "AND": (core._h_and, True, a & 0x5A, flags(a & 0x5A, keep=keep_hc)),
                "OR": (core._h_or, True, a | 0x5A, flags(a | 0x5A, keep=keep_hc)),
                "EOR": (core._h_eor, True, a ^ 0x5A, flags(a ^ 0x5A, keep=keep_hc)),
                "INC": (core._h_inc, False, (a + 1) & 0xFF, flags((a + 1) & 0xFF, v=a == 0x7F, keep=keep_hc)),
                "DEC": (core._h_dec, False, (a - 1) & 0xFF, flags((a - 1) & 0xFF, v=a == 0x80, keep=keep_hc)),
                "COM": (core._h_com, False, a ^ 0xFF, flags(a ^ 0xFF, c=1, keep=keep_h)),
                "NEG": (core._h_neg, False, (-a) & 0xFF,
                        flags((-a) & 0xFF, c=a != 0, v=a == 0x80, h=((-a) | a) & 8, keep=sreg_in & 0xC0)),
                "ASR": (core._h_asr, False, (a >> 1) | (a & 0x80),
                        flags((a >> 1) | (a & 0x80), c=a & 1, v=bool(a & 0x80) != bool(a & 1), keep=keep_h)),
                "LSR": (core._h_lsr, False, a >> 1, flags(a >> 1, c=a & 1, v=a & 1, keep=keep_h)),
                "ROR": (core._h_ror, False, (a >> 1) | ((sreg_in & 1) << 7),
                        flags((a >> 1) | ((sreg_in & 1) << 7), c=a & 1,
                              v=bool(sreg_in & 1) != bool(a & 1), keep=keep_h)),
            }
            for name, (handler, two, r, want) in cases.items():
                got_r, got_s = run(handler, a, 0x5A, sreg_in, two)
                if (got_r, got_s) != (r, want):
                    failures.append(f"{name} {a:#04x} sreg={sreg_in:#04x}: got {got_r:#04x}/{got_s:08b} "
                                    f"want {r:#04x}/{want:08b}")

    for name, handler, op in (("ADIW", core._h_adiw, 1), ("SBIW", core._h_sbiw, -1)):
        for sreg_in in (0x00, 0x20):
            for value in (0x0000, 0x0001, 0x7FFF, 0x8000, 0x803F, 0xFFFF, 0x1234, 0x00FF):
                for k in (0, 1, 63):
                    data[24], data[25], data[95] = value & 0xFF, value >> 8, sreg_in
                    handler(cpu, 24, k)
                    got_r = data[24] | (data[25] << 8)
                    r = (value + op * k) & 0xFFFF
                    n = bool(r & 0x8000)
                    if op > 0:
                        v, c = bool(~value & r & 0x8000), bool(~r & value & 0x8000)
                    else:
                        v, c = bool(value & ~r & 0x8000), k > value
                    want = (sreg_in & 0xE0) | (C if c else 0) | (0 if r else Z) | (N if n else 0) \
                        | (V if v else 0) | (S if n != v else 0)
                    if (got_r, data[95]) != (r, want):
                        failures.append(f"{name} {value:#06x}{op * k:+d}: got {got_r:#06x}/{data[95]:08b} "
                                        f"want {r:#06x}/{want:08b}")

    # Compiled 16-bit negation uses NEG on both registers, often r24 and r25.
    flash = bytearray(0x8000)
    for reg in range(32):
        flash[2 * reg:2 * reg + 2] = (0x9401 | reg << 4).to_bytes(2, "little")
    decoded = core.AVRCPU(flash)
    for reg in range(32):
        decoded.data[reg] = 5
    decoded.run(32)
    for reg in range(32):
        if decoded.data[reg] != 251:
            failures.append(f"NEG r{reg} decoded as {decoded.data[reg]}, expected 251")

    for line in failures[:20]:
        print("  FAIL ", line)
    print(f"ALU flag check: {len(failures)} mismatches ({'native' if core.__file__.endswith(('.so', '.pyd')) else 'Python'} core)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
