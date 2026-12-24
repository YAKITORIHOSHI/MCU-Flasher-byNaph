"""SSD1306 / SH1106 I2C OLED and HD44780 character LCD models."""

from __future__ import annotations

from .base import CATALOG, PoweredPart, PropDef


# ── SSD1306 / SH1106 ─────────────────────────────────────────────────────────

# Argument bytes that follow each command. Every other command stands alone.
OLED_ARGUMENTS = {0x20: 1, 0x21: 2, 0x22: 2, 0x26: 6, 0x27: 6, 0x29: 5, 0x2A: 5, 0x81: 1, 0x8D: 1, 0xA3: 2,
                  0xA8: 1, 0xAD: 1, 0xD3: 1, 0xD5: 1, 0xD9: 1, 0xDA: 1, 0xDB: 1}
SCROLL_FRAMES = (5, 64, 128, 256, 3, 4, 25, 2)  # frames per step for each interval code
FRAMES_PER_SECOND = 107


class Ssd1306Part(PoweredPart):
    """128x64 (or 128x32) monochrome OLED on I2C. An SH1106 holds 132 columns, shows the middle 128 and
    knows page addressing only."""

    KIND = "oled"
    LABEL = "OLED SSD1306"
    FAST_SIGNALS = True
    address = PropDef("choice", "0x3C", "I2C address", choices=["0x3C", "0x3D"])
    driver = PropDef("choice", "ssd1306", "Driver", choices=["ssd1306", "sh1106"])
    height = PropDef("choice", "64", "Height", choices=["64", "32"])
    SIZE = (235, 182)

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.width = 128
        self.height_px = 64 if str(self.props.get("height", "64")) == "64" else 32
        self.on_clock_reset()

    def on_clock_reset(self) -> None:
        """Start blank, as after a power cycle."""
        self.ram = bytearray(132 * 8)
        self.display_on = False
        self.invert = False
        self.all_on = False
        self._mode = 2  # 0 horizontal, 1 vertical, 2 page
        self._page = 0
        self._col = 0
        self._col_start, self._col_end = 0, 127
        self._page_start, self._page_end = 0, 7
        self._start_line = 0
        # Modules mount the glass so that a picture is upright once a library sets both of these.
        self._mirrored, self._flipped = True, True
        self._scroll = None  # (right, first page, last page, seconds per step, rows per step)
        self._scroll_area = 0, 64
        self._scroll_wait = 0.0
        self._scroll_row = 0
        self._scrolling = False
        self._expect_control = True
        self._single = False
        self._data_mode = False
        self._cmd = None
        self._cmd_args = []

    @property
    def pages(self) -> int:
        return self.height_px // 8

    @property
    def _sh1106(self) -> bool:
        return str(self.props.get("driver", "ssd1306")) == "sh1106"

    @property
    def i2c_address(self) -> int:
        return int(str(self.props.get("address", "0x3C")), 16)

    def terminals(self):
        return {"SDA": {"kind": "i2c", "label": "SDA"},
                "SCL": {"kind": "i2c", "label": "SCL"}, **super().terminals()}

    # I2C device interface ------------------------------------------------------
    def i2c_start(self, read: bool = False) -> None:
        self._expect_control = True

    def i2c_write(self, byte: int) -> bool:
        if not self.powered:
            return False
        if self._expect_control:
            self._expect_control = False
            self._data_mode = bool(byte & 0x40)
            self._single = bool(byte & 0x80)  # one byte follows, then another control byte
            return True
        self._expect_control = self._single
        if self._data_mode:
            self._write_data(byte)
        else:
            self._command(byte)
        return True

    def i2c_read(self, ack: bool = True):
        return 0x00 if self.display_on else 0x40, False  # status byte

    def i2c_stop(self) -> None:
        self._expect_control = True

    # command handling ------------------------------------------------------------
    def _command(self, byte: int) -> None:
        if self._cmd is not None:
            self._cmd_args.append(byte)
            if len(self._cmd_args) == OLED_ARGUMENTS[self._cmd]:
                command, self._cmd = self._cmd, None
                self._apply_cmd(command, self._cmd_args)
            return
        c = byte
        if c in OLED_ARGUMENTS:
            self._cmd = c
            self._cmd_args = []
        elif c <= 0x0F:
            self._col = (self._col & 0xF0) | c
        elif c <= 0x1F:
            self._col = (c & 0x0F) << 4 | (self._col & 0x0F)
        elif c in (0x2E, 0x2F):
            self._scrolling = c == 0x2F and self._scroll is not None
            self._scroll_wait = 0.0
            if not self._scrolling:
                self._scroll_row = 0
        elif 0x40 <= c <= 0x7F:
            self._start_line = c & 0x3F
        elif c in (0xA0, 0xA1):
            self._mirrored = c == 0xA0
        elif c in (0xA4, 0xA5):
            self.all_on = c == 0xA5
        elif c in (0xA6, 0xA7):
            self.invert = c == 0xA7
        elif c in (0xAE, 0xAF):
            self.display_on = c == 0xAF
        elif 0xB0 <= c <= 0xB7:
            self._page = c - 0xB0
        elif 0xC0 <= c <= 0xCF:
            self._flipped = c < 0xC8

    def _apply_cmd(self, cmd: int, args: list) -> None:
        if cmd == 0x20 and not self._sh1106:
            self._mode = args[0] & 0x3
        elif cmd == 0x21 and not self._sh1106:
            self._col_start, self._col_end = args[0] & 0x7F, args[1] & 0x7F
            self._col = self._col_start
        elif cmd == 0x22 and not self._sh1106:
            self._page_start, self._page_end = args[0] & 7, args[1] & 7
            self._page = self._page_start
        elif cmd in (0x26, 0x27):
            self._scroll = (cmd == 0x26, args[1] & 7, args[3] & 7, SCROLL_FRAMES[args[2] & 7] / FRAMES_PER_SECOND, 0)
        elif cmd in (0x29, 0x2A):
            self._scroll = (cmd == 0x29, args[1] & 7, args[3] & 7, SCROLL_FRAMES[args[2] & 7] / FRAMES_PER_SECOND,
                            args[4] & 0x3F)
        elif cmd == 0xA3:
            self._scroll_area = args[0] & 0x3F, args[1] & 0x7F
        # Contrast, clock, charge pump and voltage settings do not change the picture.

    def _write_data(self, byte: int) -> None:
        width = 132 if self._sh1106 else 128
        if self._col < width:
            column = self._col if self._sh1106 else self._col + 2
            if self._mirrored:  # remaps the glass, so it counts from the other side
                column = 131 - column
            self.ram[self._page * 132 + column] = byte
        if self._mode == 1:
            if self._page != self._page_end:
                self._page = (self._page + 1) & 7
                return
            self._page = self._page_start
        if self._mode == 2:
            self._col = (self._col + 1) % width
        elif self._col != self._col_end:
            self._col = (self._col + 1) % width
        else:
            self._col = self._col_start
            if self._mode == 0:
                self._page = self._page_start if self._page == self._page_end else (self._page + 1) & 7

    def tick(self, dt: float, cycles: int) -> None:
        if not self._scrolling or not self.powered:
            return
        right, first, last, step, rows = self._scroll
        self._scroll_wait += dt
        while self._scroll_wait >= step:
            self._scroll_wait -= step
            # A mirrored glass turns the memory's right into the picture's left.
            toward_end = right != self._mirrored
            for page in range(first, last + 1):
                row = self.ram[page * 132 + 2:page * 132 + 130]
                self.ram[page * 132 + 2:page * 132 + 130] = (row[-1:] + row[:-1] if toward_end else row[1:] + row[:1])
            if rows and self._scroll_area[1]:
                self._scroll_row = (self._scroll_row + rows) % self._scroll_area[1]

    @property
    def fb(self) -> bytes:
        """The visible picture, one byte per eight rows, as the glass shows it."""
        pages = [self.ram[page * 132 + 2:page * 132 + 130] for page in range(8)]
        if not (self._start_line or self._scroll_row or self._flipped):
            return bytes(b"".join(pages[:self.pages]))
        fixed, moving = self._scroll_area
        columns = [sum(pages[page][x] << 8 * page for page in range(8)) for x in range(128)]
        out = [bytearray(128) for _ in range(self.pages)]
        for y in range(self.height_px):
            line = y
            if fixed <= y < fixed + moving and self._scroll_row:
                line = fixed + (y - fixed + self._scroll_row) % moving
            line = (line + self._start_line) & 63
            shown = self.height_px - 1 - y if self._flipped else y
            page, bit = out[shown // 8], shown % 8
            for x, column in enumerate(columns):
                page[x] |= (column >> line & 1) << bit
        return b"".join(out)

    def state(self):
        shown = self.display_on and self.powered
        return {"fb": self.fb if shown else b"", "width": 128,
                "height": self.height_px, "on": shown, "powered": self.powered,
                "invert": self.invert, "all_on": self.all_on,
                "driver": self.props.get("driver", "ssd1306")}

    def on_prop(self, name, value):
        if name == "height":
            self.height_px = 64 if str(value) == "64" else 32


# ── HD44780 ──────────────────────────────────────────────────────────────────

# The A00 character set from 0x20 to 0x7F: five columns per character, bit 0 at the top. As on the real
# part, 0x5C is a yen sign, and 0x7E and 0x7F are arrows.
_FONT_COLUMNS = bytes.fromhex("""
0000000000 00005F0000 0007000700 147F147F14 242A7F2A12 2313086462 3649552250 0005030000
001C224100 0041221C00 082A1C2A08 08083E0808 0050300000 0808080808 0060600000 2010080402
3E5149453E 00427F4000 4261514946 2141454B31 1814127F10 2745454539 3C4A494930 0171090503
3649494936 064949291E 0036360000 0056360000 0008142241 1414141414 4122140800 0201510906
324979413E 7E1111117E 7F49494936 3E41414122 7F4141221C 7F49494941 7F09090101 3E41415132
7F0808087F 00417F4100 2040413F01 7F08142241 7F40404040 7F0204027F 7F0408107F 3E4141413E
7F09090906 3E4151215E 7F09192946 4649494931 01017F0101 3F4040403F 1F2040201F 7F2018207F
6314081463 0304780403 6151494543 00007F4141 15167C1615 41417F0000 0402010204 4040404040
0001020400 2054545478 7F48444438 3844444420 384444487F 3854545418 087E090102 0C5252523E
7F08040478 00447D4000 2040443D00 007F102844 00417F4000 7C04180478 7C08040478 3844444438
7C14141408 081414187C 7C08040408 4854545420 043F444020 3C4040207C 1C2040201C 3C4030403C
4428102844 0C5050503C 4464544C44 0008364100 00007F0000 0041360800 08082A1C08 081C2A0808
""")
_FONT_EXTRA = {0xDF: bytes((7, 5, 7, 0, 0)), 0xFF: bytes((0xFF,) * 5)}  # degree sign and full block


class Hd44780Part(PoweredPart):
    """HD44780-compatible character LCD, 4-bit or 8-bit parallel."""

    KIND = "lcd"
    LABEL = "LCD 16x2"
    FAST_SIGNALS = True
    SUPPLY_MIN = 4.5
    cols = PropDef("choice", "16", "Columns", choices=["16", "20"])
    rows = PropDef("choice", "2", "Rows", choices=["2", "4"])

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.cols_n = int(self.props.get("cols", "16"))
        self.rows_n = int(self.props.get("rows", "2"))
        self.on_clock_reset()

    @property
    def SIZE(self) -> tuple[int, int]:  # noqa: N802  Every other part has one size for all of its variants.
        return (555 if self.cols_n == 20 else 472), (280 if self.rows_n == 4 else 213)

    def on_clock_reset(self) -> None:
        """Start blank with the display off, as after a power cycle."""
        self.ddram = bytearray(b" " * 0x80)  # 0x00-0x27 and 0x40-0x67, or 0x00-0x4F with one line
        self.cgram = bytearray(64)
        self.display_on = False
        self.cursor_on = False
        self.blink_on = False
        self.cursor = 0  # DDRAM address
        self.mode_4bit = False
        self._two_lines = False
        self._forward = True      # entry mode: the address counts up
        self._autoscroll = False  # entry mode: the picture moves with every character
        self._shift = 0           # how far the picture has moved left
        self._cgram_addr = None   # set while data goes to the custom characters
        self._nibble_phase = 0
        self._last_e = 0
        self._pending_byte = 0

    def terminals(self):
        terms = {"RS": {"kind": "digital", "label": "RS"},
                 "E": {"kind": "digital", "label": "E"}, **super().terminals()}
        for i in range(8):
            terms[f"D{i}"] = {"kind": "digital", "label": f"D{i}"}
        return terms

    def on_net(self, pin_name, net, cycles):
        if pin_name not in ("E", "VCC", "GND"):
            return
        if not self.powered:
            self._last_e = 0
            self._nibble_phase = 0
            return
        if pin_name != "E":
            return
        level = 1 if net.level else 0
        if self._last_e and not level:
            self._latch()
        self._last_e = level

    def _latch(self) -> None:
        if self.hub is None:
            return
        rs = self._net_level("RS")
        data = sum(self._net_level(f"D{bit}") << bit for bit in range(8))
        if self.mode_4bit:
            if self._nibble_phase == 0:
                self._pending_byte = data & 0xF0
                self._nibble_phase = 1
                return
            data = self._pending_byte | data >> 4
            self._nibble_phase = 0
        self._execute(rs, data)

    def _net_level(self, pin_name: str) -> int:
        net = self.hub.nets.get(self.hub.term_net.get((self.id, pin_name)))
        return 1 if net is not None and net.level else 0

    def _execute(self, rs: int, byte: int) -> None:
        if rs:
            self._write_data(byte)
        elif byte & 0x80:
            self.cursor = byte & 0x7F
            self._cgram_addr = None
        elif byte & 0x40:
            self._cgram_addr = byte & 0x3F
        elif byte & 0x20:  # function set: the bus width also counts while the other width is in use
            self.mode_4bit = not byte & 0x10
            self._two_lines = bool(byte & 0x08)
            self._nibble_phase = 0
        elif byte & 0x10:  # cursor or display shift
            right = bool(byte & 0x04)
            if byte & 0x08:
                self._move_picture(right)
            else:
                self._step(right)
        elif byte & 0x08:
            self.display_on, self.cursor_on, self.blink_on = (bool(byte & bit) for bit in (4, 2, 1))
        elif byte & 0x04:
            self._forward, self._autoscroll = bool(byte & 2), bool(byte & 1)
        elif byte:  # 0x01 clears, and both it and 0x02 go home
            if byte == 0x01:
                self.ddram = bytearray(b" " * 0x80)
                self._forward = True
            self.cursor = self._shift = 0
            self._cgram_addr = None

    @property
    def _line_length(self) -> int:
        return 40 if self._two_lines else 80

    def _step(self, forward: bool) -> None:
        """Move the address one place. It runs from the end of one line into the other."""
        line, column = (self.cursor >> 6 & 1, self.cursor & 0x3F) if self._two_lines else (0, self.cursor)
        column += 1 if forward else -1
        if not 0 <= column < self._line_length:
            column %= self._line_length
            line ^= self._two_lines
        self.cursor = line << 6 | column

    def _move_picture(self, right: bool) -> None:
        self._shift = (self._shift + (-1 if right else 1)) % self._line_length

    def _write_data(self, byte: int) -> None:
        if self._cgram_addr is not None:
            self.cgram[self._cgram_addr] = byte
            self._cgram_addr = (self._cgram_addr + (1 if self._forward else -1)) % 64
            return
        self.ddram[self.cursor] = byte
        self._step(self._forward)
        if self._autoscroll:
            self._move_picture(not self._forward)

    def _address(self, row: int, column: int) -> int | None:
        """The memory behind one place on the glass. Rows 3 and 4 carry rows 1 and 2 on."""
        if row & 1 and not self._two_lines:
            return None
        column += (row >> 1) * self.cols_n + self._shift
        return (row & 1) << 6 | column % self._line_length

    def render(self) -> list[list[int]]:
        """Visible grid: rows of character codes."""
        return [[32 if (address := self._address(row, column)) is None else self.ddram[address]
                 for column in range(self.cols_n)] for row in range(self.rows_n)]

    def cursor_place(self) -> tuple[int, int] | None:
        """The row and column the cursor is at, or None while it is off the glass."""
        return next(((row, column) for row in range(self.rows_n) for column in range(self.cols_n)
                     if self._address(row, column) == self.cursor), None)

    def glyph(self, code: int) -> list[list[int]]:
        """5x8 bitmap for a char code (rows of dots)."""
        if code < 16:
            base = (code & 7) * 8
            return [[self.cgram[base + r] >> 4 - c & 1 for c in range(5)] for r in range(8)]
        # shortcut: the Japanese and Greek half of the set shows blank, add its columns when a sketch needs them.
        columns = (_FONT_COLUMNS[(code - 32) * 5:(code - 32) * 5 + 5] if 32 <= code < 128 else
                   _FONT_EXTRA.get(code, bytes(5)))
        return [[column >> r & 1 for column in columns] for r in range(8)]

    def state(self):
        shown = self.display_on and self.powered
        marked = shown and (self.cursor_on or self.blink_on) and self._cgram_addr is None
        now = self.hub._now() if self.hub is not None else 0
        return {"grid": self.render(), "on": shown, "powered": self.powered,
                "cursor": self.cursor_place() if marked else None, "cursor_on": self.cursor_on,
                "blink": shown and self.blink_on and not (now // 6_553_600) & 1,  # 409.6 ms each way
                "cols": self.cols_n, "rows": self.rows_n, "cgram": bytes(self.cgram)}

    def on_prop(self, name, value):
        if name in ("cols", "rows"):
            self.cols_n = int(self.props.get("cols", "16"))
            self.rows_n = int(self.props.get("rows", "2"))


CATALOG.update({
    Ssd1306Part.KIND: Ssd1306Part,
    Hd44780Part.KIND: Hd44780Part,
})
