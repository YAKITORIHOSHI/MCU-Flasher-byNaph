"""Test utilities: a small AVR assembler for building test firmware.

Supports the instruction subset the simulator selftests need (data movement,
arithmetic, branches, calls, bit tests, IO). Two-pass, label aware. Not meant
for production sketches — the simulator loads real .hex/.elf builds.
"""

from __future__ import annotations

import re

_LABEL_RE = re.compile(r"^([A-Za-z_]\w*)\s*:\s*(.*)$")


class AsmError(Exception):
    pass


def _num(tok: str) -> int:
    tok = tok.strip()
    neg = tok.startswith("-")
    if neg:
        tok = tok[1:]
    if tok.lower().startswith("0x"):
        v = int(tok, 16)
    elif tok.lower().startswith("0b"):
        v = int(tok, 2)
    else:
        v = int(tok, 0)
    return -v if neg else v


def _reg(tok: str) -> int:
    tok = tok.strip().lower()
    if tok.startswith("r"):
        return int(tok[1:])
    return _num(tok)


class AvrAssembler:
    """Two-pass assembler producing a list of 16-bit words."""

    def __init__(self) -> None:
        self.labels: dict[str, int] = {}
        self.equates: dict[str, int] = {}

    def assemble(self, source: str) -> list[int]:
        lines: list[tuple[int, str, list[str], list[str]]] = []
        for lineno, raw in enumerate(source.splitlines(), start=1):
            line = raw.split(";")[0].strip()
            labels: list[str] = []
            while True:
                m = _LABEL_RE.match(line)
                if not m:
                    break
                labels.append(m.group(1))
                line = m.group(2).strip()
            if not line:
                if labels:
                    # label on its own line — keep it for binding at this spot
                    lines.append((lineno, "", [], labels))
                continue
            parts = line.split(None, 1)
            mnem = parts[0].lower()
            ops = [o.strip() for o in parts[1].split(",")] if len(parts) > 1 else []
            lines.append((lineno, mnem, ops, labels))

        self.labels = {}
        self.words: list[int] = []
        self._byte_high = False
        self._pass(lines, resolve=False)
        self.words = []
        self._byte_high = False
        self._pass(lines, resolve=True)
        return self.words

    def assemble_to_bytes(self, source: str, flash_size: int) -> bytearray:
        image = bytearray(flash_size)
        for i, w in enumerate(self.assemble(source)):
            image[2 * i] = w & 0xFF
            image[2 * i + 1] = (w >> 8) & 0xFF
        return image

    # ── internals ────────────────────────────────────────────────────────────
    def _eval(self, tok: str, resolve: bool, here: int | None = None) -> int:
        tok = tok.strip()
        if tok == "." and here is not None:
            return here
        if tok in self.equates:
            return self.equates[tok]
        try:
            return _num(tok)
        except ValueError:
            pass
        if resolve:
            if tok in self.labels:
                return self.labels[tok]
            raise AsmError(f"undefined symbol {tok!r}")
        return 0

    def _rel(self, tok: str, resolve: bool, here: int) -> int:
        if not resolve:
            return 0
        offset = self._eval(tok, True, here) - (here + 1)
        if not -2048 <= offset <= 2047:
            raise AsmError("relative branch out of range")
        return offset & 0xFFF

    def _pass(self, lines, resolve: bool) -> None:
        pending: list[str] = []
        for lineno, mnem, ops, labels in lines:
            pending.extend(labels)
            try:
                if mnem == "":
                    if not resolve:
                        addr = len(self.words)
                        for name in pending:
                            if name in self.labels:
                                raise AsmError(f"duplicate label {name}")
                            self.labels[name] = addr
                    pending.clear()
                    continue
                if mnem.startswith("."):
                    self._directive(mnem, ops, resolve, pending)
                    pending = []
                    continue
                if not resolve:
                    addr = len(self.words)
                    for name in pending:
                        if name in self.labels:
                            raise AsmError(f"duplicate label {name}")
                        self.labels[name] = addr
                pending.clear()
                self._instruction(mnem, ops, resolve)
            except (AsmError, ValueError, KeyError, IndexError) as exc:
                raise AsmError(f"line {lineno}: {mnem} {ops}: {exc}") from exc
        for lineno, _, _, labels in []:
            pass

    def _directive(self, mnem: str, ops: list[str], resolve: bool, pending: list[str]) -> None:
        if not resolve:
            addr = len(self.words)
            for name in pending:
                if name in self.labels:
                    raise AsmError(f"duplicate label {name}")
                self.labels[name] = addr
            pending.clear()
        if mnem == ".org":
            target = self._eval(ops[0], resolve)
            if resolve or target:
                while len(self.words) < target:
                    self.words.append(0)
        elif mnem in (".db", ".byte"):
            for tok in ops:
                v = self._eval(tok, resolve) & 0xFF
                if self._byte_high:
                    self.words[-1] |= v << 8
                    self._byte_high = False
                else:
                    self.words.append(v)
                    self._byte_high = True
        elif mnem in (".dw", ".word"):
            for tok in ops:
                self.words.append(self._eval(tok, resolve) & 0xFFFF)
        elif mnem == ".equ":
            self.equates[ops[0]] = self._eval(ops[1], resolve)
        else:
            raise AsmError(f"unknown directive {mnem}")

    _byte_high = False

    # operand helpers ---------------------------------------------------------
    @staticmethod
    def _pair(o: list[str]) -> tuple[int, int]:
        return _reg(o[0]), _reg(o[1])

    @staticmethod
    def _regpair(d: int, r: int, base: int) -> int:
        # Two-register 'rrdd dddd rrrr' layout: Rd = bits 4-8, Rr = bits 0-3 + bit 9.
        return base | ((d & 0x10) << 4) | ((r & 0x10) << 5) | ((d & 0xF) << 4) | (r & 0xF)

    def _instruction(self, m: str, o: list[str], resolve: bool) -> None:
        here = len(self.words)
        w: int | None = None

        if m == "nop":
            w = 0x0000
        elif m == "movw":
            d, r = self._pair(o)
            w = 0x0100 | ((d // 2) << 4) | (r // 2)
        elif m == "rjmp":
            w = 0xC000 | self._rel(o[0], resolve, here)
        elif m == "rcall":
            w = 0xD000 | self._rel(o[0], resolve, here)
        elif m in ("jmp", "call"):
            k = self._eval(o[0], resolve)
            self.words.append((0x940C if m == "jmp" else 0x940E) | ((k & 0x1F0000) >> 13) | ((k & 0x10000) >> 16))
            self.words.append(k & 0xFFFF)
            return
        elif m == "ijmp":
            w = 0x9409
        elif m == "icall":
            w = 0x9509
        elif m == "ret":
            w = 0x9508
        elif m == "reti":
            w = 0x9518
        elif m == "sei":
            w = 0x9478
        elif m == "cli":
            w = 0x94F8
        elif m == "sleep":
            w = 0x9588
        elif m == "wdr":
            w = 0x95A8
        elif m == "ldi":
            d, k = _reg(o[0]), self._eval(o[1], resolve)
            w = 0xE000 | ((k & 0xF0) << 4) | ((d - 16) << 4) | (k & 0xF)
        elif m in ("andi", "sbr"):
            d, k = _reg(o[0]), self._eval(o[1], resolve)
            w = 0x7000 | ((k & 0xF0) << 4) | ((d - 16) << 4) | (k & 0xF)
        elif m == "ori":
            d, k = _reg(o[0]), self._eval(o[1], resolve)
            w = 0x6000 | ((k & 0xF0) << 4) | ((d - 16) << 4) | (k & 0xF)
        elif m == "cpi":
            d, k = _reg(o[0]), self._eval(o[1], resolve)
            w = 0x3000 | ((k & 0xF0) << 4) | ((d - 16) << 4) | (k & 0xF)
        elif m == "subi":
            d, k = _reg(o[0]), self._eval(o[1], resolve)
            w = 0x5000 | ((k & 0xF0) << 4) | ((d - 16) << 4) | (k & 0xF)
        elif m == "sbci":
            d, k = _reg(o[0]), self._eval(o[1], resolve)
            w = 0x4000 | ((k & 0xF0) << 4) | ((d - 16) << 4) | (k & 0xF)
        elif m in ("add", "lsl"):
            d, r = self._pair(o if len(o) > 1 else [o[0], o[0]])
            w = self._regpair(d, r, 0x0C00)
        elif m in ("adc", "rol"):
            d, r = self._pair(o if len(o) > 1 else [o[0], o[0]])
            w = self._regpair(d, r, 0x1C00)
        elif m == "sub":
            w = self._regpair(*self._pair(o), 0x1800)
        elif m == "sbc":
            w = self._regpair(*self._pair(o), 0x0800)
        elif m == "cp":
            w = self._regpair(*self._pair(o), 0x1400)
        elif m == "cpc":
            w = self._regpair(*self._pair(o), 0x0400)
        elif m == "cpse":
            w = self._regpair(*self._pair(o), 0x1000)
        elif m in ("and", "eor", "or", "mov", "mul"):
            base = {"and": 0x2000, "eor": 0x2400, "or": 0x2800, "mov": 0x2C00, "mul": 0x9C00}[m]
            args = o if len(o) > 1 else [o[0], o[0]]
            w = self._regpair(*self._pair(args), base)
        elif m in ("inc", "dec", "com", "neg", "swap", "asr", "lsr", "ror"):
            base = {"inc": 0x9403, "dec": 0x940A, "com": 0x9400, "neg": 0x9401,
                    "swap": 0x9402, "asr": 0x9405, "lsr": 0x9406, "ror": 0x9407}[m]
            w = base | (_reg(o[0]) << 4)
        elif m == "tst":
            d = _reg(o[0])
            w = self._regpair(d, d, 0x2000)
        elif m == "clr":
            d = _reg(o[0])
            w = self._regpair(d, d, 0x2400)
        elif m == "ser":
            d = _reg(o[0])
            w = 0xE000 | (0xF << 4) | ((d - 16) << 4) | 0xF
        elif m == "push":
            w = 0x920F | (_reg(o[0]) << 4)
        elif m == "pop":
            w = 0x900F | (_reg(o[0]) << 4)
        elif m == "in":
            d, a = _reg(o[0]), _num(o[1])
            w = 0xB000 | ((a & 0x30) << 5) | ((d & 0x10) << 4) | ((d & 0xF) << 4) | (a & 0xF)
        elif m == "out":
            a, r = _num(o[0]), _reg(o[1])
            w = 0xB800 | ((a & 0x30) << 5) | ((r & 0x10) << 4) | ((r & 0xF) << 4) | (a & 0xF)
        elif m in ("sbi", "cbi", "sbic", "sbis"):
            a, b = _num(o[0]), _num(o[1])
            base = {"sbi": 0x9A00, "cbi": 0x9800, "sbic": 0x9900, "sbis": 0x9B00}[m]
            w = base | ((a & 0x1F) << 3) | b
        elif m in ("sbrc", "sbrs"):
            d, b = _reg(o[0]), _num(o[1])
            w = (0xFC00 if m == "sbrc" else 0xFE00) | (d << 4) | b
        elif m in ("breq", "brne", "brlt", "brge", "brlo", "brsh", "brmi", "brpl",
                   "brvs", "brvc", "brcs", "brcc", "brts", "brtc", "brie", "brid"):
            bit = {"breq": 1, "brne": 1, "brlt": 4, "brge": 4, "brlo": 0, "brsh": 0,
                   "brmi": 2, "brpl": 2, "brvs": 3, "brvc": 3, "brcs": 0, "brcc": 0,
                   "brts": 6, "brtc": 6, "brie": 7, "brid": 7}[m]
            taken = m in ("breq", "brlt", "brlo", "brmi", "brvs", "brcs", "brts", "brie")
            k = self._rel(o[0], resolve, here)
            w = (0xF000 if taken else 0xF400) | ((k & 0x3F) << 3) | ((k & 0x40) << 3) | bit
        elif m in ("adiw", "sbiw"):
            d, k = _reg(o[0]), self._eval(o[1], resolve)
            base = 0x9600 if m == "adiw" else 0x9700
            w = base | ((k & 0x30) << 2) | (((d - 24) // 2) << 4) | (k & 0xF)
        elif m in ("lds", "sts"):
            # gas syntax: lds Rd, ADDR  /  sts ADDR, Rr
            if m == "lds":
                d, k = _reg(o[0]), self._eval(o[1], resolve)
            else:
                k, d = self._eval(o[0], resolve), _reg(o[1])
            self.words.append((0x9000 if m == "lds" else 0x9200) | (d << 4))
            self.words.append(k & 0xFFFF)
            return
        elif m == "ld":
            d, mode = _reg(o[0]), o[1].strip().lower()
            q = {"x": 0xC, "x+": 0xD, "-x": 0xE, "y": 0x8, "y+": 0x9, "-y": 0xA,
                 "z": 0x0, "z+": 0x1, "-z": 0x2}[mode]
            w = (0x8000 if q in (0x0, 0x8) else 0x9000) | (d << 4) | q
        elif m == "st":
            mode, r = o[0].strip().lower(), _reg(o[1])
            q = {"x": 0xC, "x+": 0xD, "-x": 0xE, "y": 0x8, "y+": 0x9, "-y": 0xA,
                 "z": 0x0, "z+": 0x1, "-z": 0x2}[mode]
            w = (0x8200 if q in (0x0, 0x8) else 0x9200) | ((r & 0x10) << 4) | ((r & 0xF) << 4) | q
        elif m == "lpm":
            if not o:
                w = 0x95C8
            else:
                d = _reg(o[0])
                inc = 5 if len(o) > 1 and o[1].strip().lower() == "z+" else 4
                w = 0x9000 | (d << 4) | inc
        else:
            raise AsmError(f"unsupported mnemonic {m!r}")
        if w is None:
            raise AsmError("internal encode failure")
        self.words.append(w)
