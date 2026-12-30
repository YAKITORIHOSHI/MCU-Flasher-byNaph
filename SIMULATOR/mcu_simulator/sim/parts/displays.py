"""SSD1306 / SH1106 I2C OLED and HD44780 character LCD models."""

from __future__ import annotations

import sys
from array import array
from collections import deque

from ..spi import SpiDevice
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
    LOAD_AMPS = .020
    FAST_SIGNALS = True
    ESP_BUS = "I2C"
    address = PropDef("choice", "0x3C", "I2C address", choices=["0x3C", "0x3D"])
    driver = PropDef("choice", "ssd1306", "Driver", choices=["ssd1306", "sh1106"])
    height = PropDef("choice", "64", "Height", choices=["64", "32"])
    SIZE = (165, 165)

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

    def spec(self):
        return f"128×{self.height_px}, {self.props['address']}"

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
    """HD44780-compatible character LCD, 4-bit or 8-bit parallel.

    VO, RW and the backlight's own pins only count once they have a wire, as older projects do without them.
    """

    KIND = "lcd"
    LABEL = "LCD 16x2"
    LOAD_AMPS = .0015
    LIGHT_AMPS = .020  # its backlight, at full brightness
    HEIGHT = 210
    FAST_SIGNALS = True
    SUPPLY_MIN, SUPPLY_BURNS = 4.5, 7.0
    shadow = 0.0
    cols = PropDef("choice", "16", "Columns", choices=["16", "20"])
    rows = PropDef("choice", "2", "Rows", choices=["2", "4"])

    def __init__(self, pid: str, props=None):
        super().__init__(pid, props)
        self.cols_n = int(self.props.get("cols", "16"))
        self.rows_n = int(self.props.get("rows", "2"))
        self.on_clock_reset()

    @property
    def SIZE(self) -> tuple[int, int]:  # noqa: N802  Every other part has one size for all of its variants.
        return 480 + 25 * (self.cols_n - 16), self.HEIGHT + 75 * (self.rows_n - 2) // 2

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
        return terms | {"VO": {"kind": "analog", "label": "VO (contrast)"}, "RW": {"kind": "digital", "label": "R/W"},
                        "A": {"kind": "power", "label": "LED+ (backlight)"}, "K": {"kind": "power", "label": "LED−"}}

    def _wired(self, pin) -> bool:
        return self.hub is not None and (self.id, pin) in self.hub.wired

    def conductors(self):
        return (("A", "K", 100.0, 3.0),)  # the backlight's white LEDs and the resistor on the module

    def load_amps(self, volts):
        return super().load_amps(volts) + (self.LIGHT_AMPS if volts >= self.SUPPLY_MIN and self._light_from_supply else 0.0)

    @property
    def _light_from_supply(self) -> bool:
        return not self._wired("A") and not self._wired("K")

    @property
    def backlight(self) -> float:
        """How bright the backlight is, from 0 to 1."""
        if self.broken or self.hub is None or self._light_from_supply:
            return float(self.powered)
        branch = next(iter(self.hub.part_branches.get(self.id, ())), None)
        if branch is None or not self.hub.live:
            return 0.0
        return min(1.0, max(0.0, branch.means[1]) / self.LIGHT_AMPS) ** .5  # as the eye sees it

    @property
    def _contrast_volts(self) -> float | None:
        """The voltage at VO, or None in a project that leaves this pin without a wire."""
        return self.hub.volts((self.id, "VO")) if self._wired("VO") else None

    @property
    def contrast(self) -> float:
        """How well the characters show, from 0 to 1. VO near ground gives the most, and near VCC nothing."""
        volts = self._contrast_volts
        return 1.0 if volts is None else max(0.0, min(1.0, (self.supply_voltage - volts - 2.5) / 1.5))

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
        if self._net_level("RW"):
            return  # the sketch reads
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

    def spec(self):
        return f"{self.cols_n}×{self.rows_n}"

    def state(self):
        shown = self.display_on and self.powered
        marked = shown and (self.cursor_on or self.blink_on) and self._cgram_addr is None
        now = self.hub._now() if self.hub is not None else 0
        return {"grid": self.render(), "on": shown, "powered": self.powered,
                "light": round(self.backlight, 2), "contrast": round(self.contrast, 2), "shadow": round(self.shadow, 2),
                "cursor": self.cursor_place() if marked else None, "cursor_on": self.cursor_on,
                "blink": shown and self.blink_on and not (now // 6_553_600) & 1,  # 409.6 ms each way
                "cols": self.cols_n, "rows": self.rows_n, "cgram": bytes(self.cgram)}

    def on_prop(self, name, value):
        if name in ("cols", "rows"):
            self.cols_n = int(self.props.get("cols", "16"))
            self.rows_n = int(self.props.get("rows", "2"))


class I2cLcdPart(Hd44780Part):
    """The same display behind a PCF8574 backpack, which turns the bytes on the I2C bus into its eight pins."""

    KIND = "lcd-i2c"
    LABEL = "LCD 16x2 with I2C"
    ESP_BUS = "I2C"
    HEIGHT = 262
    # The PCF8574 has the first eight addresses and the PCF8574A the others. The three jumpers choose among them.
    address = PropDef("choice", "0x27", "I2C address", choices=[f"0x{base + jumpers:02X}" for base in (0x20, 0x38) for jumpers in range(8)])
    lit_ma = PropDef("float", 32.0, "Current with its backlight (mA)", minimum=0.0, maximum=1000.0, step=1.0)
    contrast_knob = PropDef("float", .9, "Contrast knob, VO (V)", minimum=0.0, maximum=5.0, step=.1)
    LEADS, LIVE = ("cols", "rows"), ("contrast_knob",)

    def follow(self, name, values):
        """1 mA for each character, so 80 mA for 20x4. The backlight takes nearly all of it."""
        return {"lit_ma": float(int(values["cols"]) * int(values["rows"]))}

    def load_amps(self, volts):
        return self.props["lit_ma"] / 1000 if volts >= self.SUPPLY_MIN and self._light_from_supply else PoweredPart.load_amps(self, volts)

    def on_clock_reset(self) -> None:
        super().on_clock_reset()
        self._port = 0xFF  # every pin is HIGH after power-up, so the backlight is on

    @property
    def i2c_address(self) -> int:
        return int(str(self.props.get("address", "0x27")), 16)

    def terminals(self):
        return {"GND": {"kind": "power", "label": "GND"}, "VCC": {"kind": "power", "label": "VCC (5 V)"},
                "SDA": {"kind": "i2c", "label": "SDA"}, "SCL": {"kind": "i2c", "label": "SCL"}}

    def conductors(self):
        return ()

    @property
    def _contrast_volts(self) -> float:
        return self.supply_voltage * self.props["contrast_knob"] / 5  # its trimmer lies between VCC and GND

    @property
    def shadow(self) -> float:
        """How dark the empty dots are too, from 0 to 1, as they get when somebody turns the trimmer to its end."""
        return max(0.0, 1 - self.props["contrast_knob"] / .5) if self.powered else 0.0

    @property
    def _light_from_supply(self) -> bool:
        return bool(self._port & 0x08)

    @property
    def backlight(self) -> float:
        return float(self.powered and self._light_from_supply)

    def on_net(self, pin_name, net, cycles):
        if pin_name in ("VCC", "GND") and not self.powered:
            self._nibble_phase = 0

    # The bits of the port: RS, R/W, E, backlight, and D4 to D7.
    def _net_level(self, pin_name: str) -> int:
        bit = {"RS": 0, "RW": 1}.get(pin_name)
        if bit is None:
            bit = int(pin_name[1:])
            if bit < 4:
                return 0
        return self._port >> bit & 1

    def i2c_start(self, read: bool = False) -> None:
        pass

    def i2c_write(self, byte: int) -> bool:
        if not self.powered:
            return False
        before, self._port = self._port, byte
        if (before ^ byte) & 0x08:
            self.takes_else()
        if before & 0x04 and not byte & 0x04:
            self._latch()
        return True

    def i2c_read(self, ack: bool = True):
        busy = self._port & 0x07 == 0x06  # the display answers that it is ready
        return self._port & (0x0F if busy else 0xFF), True

    def i2c_stop(self) -> None:
        pass


# ── ST7789 ───────────────────────────────────────────────────────────────────

# The bytes that a command waits for before it acts. The others that a library sends have no effect on the picture.
TFT_ARGUMENTS = {0x2A: 4, 0x2B: 4, 0x33: 6, 0x36: 1, 0x37: 2, 0x3A: 1, 0xC6: 1}
# The 16-bit color of each 12-bit one, whose bits repeat to fill the wider fields.
COLORS_12 = array("H", [(r << 1 | r >> 3) << 11 | (g << 2 | g >> 2) << 5 | b << 1 | b >> 3
                        for r in range(16) for g in range(16) for b in range(16)])


class TftPart(SpiDevice, PoweredPart):
    """GMT130-V1.0: a 1.3" IPS glass of 240x240 dots with an ST7789, whose memory is 240x320. It has no CS pin."""

    KIND = "tft-gmt130"
    LABEL = "TFT GMT130-V1.0"
    SIZE = (160, 230)
    SUPPLY_MIN, SUPPLY_WARNS = 2.4, 3.6
    LOAD_AMPS, LIGHT_AMPS = .005, .020
    FAST_SIGNALS = True
    ESP_BUS = "SPI"
    BUS_PINS = {"SCK": "SCK", "MOSI": "SDA", "RES": "RES", "DC": "DC"}
    COLUMNS, LINES, GLASS = 240, 320, 240
    ARGUMENTS = TFT_ARGUMENTS
    LIGHT_PIN, LIGHT_RESTS = "BLK", 1.0  # the backlight, and how bright it is without a wire: this module holds the pin HIGH
    RED_FIRST = 0x00  # what the BGR bit of MADCTL is while the glass shows the colors that the sketch sends

    def __init__(self, pid: str, props=None):
        PoweredPart.__init__(self, pid, props)
        SpiDevice.__init__(self, self, self.BUS_PINS)
        self.spi_devices = self,
        self.ram = array("H", bytes(2 * self.COLUMNS * self.LINES))
        self.version = 0  # counts every change of the picture
        self._drawn = self._sampled = 0  # windows that the sketch filled
        self._pictures = deque()  # when each new picture came on the glass
        self.waiting = bytearray()  # what an Uno sent since a line beside the bus changed
        self.on_clock_reset()

    def on_clock_reset(self) -> None:
        self.waiting.clear()
        self.low_clock = False  # the sketch keeps SCK low between two bytes
        self.ram = array("H", bytes(2 * self.COLUMNS * self.LINES))
        self._restart()
        self.restart()  # the bus, whose levels it reads again

    def _restart(self) -> None:
        self.asleep, self.display_on, self.inverted = True, False, False
        self._command = 0
        self._args = bytearray()
        self._drawing = False
        self._reply = b""  # what it still has to say to a command that asks
        self._pixel_bytes = 3
        self._access = 0  # how addresses run over the glass: MY 0x80, MX 0x40, MV 0x20, and BGR 0x08
        self._x, self._y = (0, 239), (0, 319)
        self._scroll, self._scroll_from = (0, 320, 0), 0
        self._slowness = 15  # FRCTRL2, which stands for 60 pictures a second
        self.version += 1

    def terminals(self):
        return {"GND": {"kind": "power", "label": "GND"}, "VCC": {"kind": "power", "label": "VCC (3.3 V)"},
                "SCK": {"kind": "digital", "label": "SCK"}, "SDA": {"kind": "digital", "label": "SDA (MOSI)"},
                "RES": {"kind": "digital", "label": "RES"}, "DC": {"kind": "digital", "label": "DC"},
                "BLK": {"kind": "digital", "label": "BLK (backlight)"}}

    @property
    def backlight(self) -> float:
        """How bright it is, from 0 to 1."""
        if not self.powered:
            return 0.0
        net = self.hub.nets.get(self.hub.term_net.get((self.id, self.LIGHT_PIN))) if self.hub is not None else None
        if net is None or net.level is None and net.pwm is None:
            return self.LIGHT_RESTS
        return net.pwm[0] if net.pwm is not None else float(net.level)

    def load_amps(self, volts):
        return super().load_amps(volts) + (self.LIGHT_AMPS * self.backlight if volts >= self.SUPPLY_MIN else 0.0)

    def flush(self) -> None:
        """Take in the bytes that came at the present levels."""
        if self.waiting:
            data = bytes(self.waiting)
            self.waiting.clear()
            self.spi_bytes(data, self.levels["SCK"])

    def on_net(self, pin_name, net, cycles):
        if pin_name in ("VCC", "GND"):
            if not self.powered and (self.display_on or self._command):
                self._restart()
            return
        if pin_name == self.LIGHT_PIN:
            self.takes_else()
        SpiDevice.on_net(self, pin_name, net)

    def changed(self, name, level) -> None:
        if name == "RES" and not level:
            self._restart()

    @property
    def awake(self) -> bool:
        return self.powered and bool(self.levels.get("RES", 1))

    # An Uno sends most bytes while nobody reads. They wait and are taken in together, because pixels are many.
    def exchange(self, value):
        if self.levels["DC"] and not self._reply:
            self.waiting.append(value)
            return 0xFF
        self.flush()
        return super().exchange(value)

    def write(self, data, clock_rests_high):
        self.spi_bytes(data, clock_rests_high)

    def peek(self):
        return self._reply[0] if self._reply else 0xFF

    def take(self, value):
        if self._reply and self.levels["DC"]:
            self._reply = self._reply[1:]
        else:
            self.spi_byte(value, self.levels["SCK"])

    def spi_byte(self, value: int, clock_rests_high=True) -> None:
        """One byte from the bus. DC tells whether it is a command."""
        self.spi_bytes(bytes((value,)), clock_rests_high)

    def spi_bytes(self, data: bytes, clock_rests_high=True) -> None:
        """Bytes that came at the same levels. The dots of a picture go into the memory a line at a time."""
        self.low_clock = not clock_rests_high
        levels = self.levels
        if not self.awake:
            return
        if not levels["DC"]:
            for value in data:
                self._run(value)
        elif self._drawing:
            data = bytes(self._args) + data
            whole = len(data) - len(data) % (2 if self._pixel_bytes == 2 else 3)
            self._args = bytearray(data[whole:])
            if whole:
                self._put(self._colors(data[:whole]))
        else:
            for value in data:
                if self._command not in self.ARGUMENTS or len(self._args) >= self.ARGUMENTS[self._command]:
                    break
                self._args.append(value)
                if len(self._args) == self.ARGUMENTS[self._command]:
                    self._apply()

    def _colors(self, data: bytes) -> array:
        """The 16-bit colors in bytes of 16-bit dots, of 18-bit ones, one in three bytes, or of 12-bit ones, two in three."""
        if self._pixel_bytes == 2:
            colors = array("H", data)
            if sys.byteorder == "little":
                colors.byteswap()
            return colors
        dots = zip(data[::3], data[1::3], data[2::3])
        if self._pixel_bytes == 3:
            return array("H", [(red & 0xF8) << 8 | (green & 0xFC) << 3 | blue >> 3 for red, green, blue in dots])
        return array("H", [color for one, two, three in dots
                           for color in (COLORS_12[one << 4 | two >> 4], COLORS_12[(two & 15) << 8 | three])])

    def _run(self, command: int) -> None:
        self._command = command
        self._args = bytearray()
        self._drawing = command in (0x2C, 0x3C)
        self._reply = self.reply(command)
        self.version += 1
        if command == 0x2C:
            self._begin()
        elif command == 0x01:
            self._restart()
        elif command in (0x10, 0x11):
            self.asleep = command == 0x10
        elif command in (0x20, 0x21):
            self.inverted = command == 0x21
        elif command in (0x28, 0x29):
            self.display_on = command == 0x29
        elif command in (0x12, 0x13):  # shortcut: partial mode shows the whole picture, add its area when a sketch needs it
            self._scroll, self._scroll_from = (0, 320, 0), 0

    def reply(self, command: int) -> bytes:
        """What it says after a command, for one that has a wire back to the board."""
        return b""

    def _apply(self) -> None:
        args = self._args
        words = [args[at] << 8 | args[at + 1] for at in range(0, len(args) - 1, 2)]
        if self._command == 0x2A:
            self._x = tuple(words)
        elif self._command == 0x2B:
            self._y = tuple(words)
        elif self._command == 0x33:
            if sum(words) == self.LINES and words[1]:
                self._scroll = tuple(words)
        elif self._command == 0x36:
            self._access = args[0]
        elif self._command == 0x37:
            self._scroll_from = words[0]
        elif self._command == 0x3A:
            self._pixel_bytes = {5: 2, 3: 1}.get(args[0] & 7, 3)
        elif self._command == 0xC6:
            self._slowness = args[0] & 31
        self._args = bytearray()
        if self._command not in (0x2A, 0x2B):
            self._command = 0

    def _begin(self) -> None:
        """Put the pen on the first dot of the window, and work out its way over the memory."""
        wide, high = self.COLUMNS, self.LINES
        turned = self._access & 0x20
        most_x, most_y = (high, wide) if turned else (wide, high)
        (left, right), (top, bottom) = self._x, self._y
        right, bottom = min(right, most_x - 1), min(bottom, most_y - 1)
        self._width, self._height = right - left + 1, bottom - top + 1
        if self._width <= 0 or self._height <= 0:
            self._drawing = False
            return
        across, down = (-1 if self._access & 0x40 else 1), (-wide if self._access & 0x80 else wide)
        first = (wide - 1 if across < 0 else 0) + (wide * (high - 1) if down < 0 else 0)
        self._step_x, self._step_y = (down, across) if turned else (across, down)
        self._line = self._window = first + left * self._step_x + top * self._step_y
        self._at, self._left, self._lines_left = self._line, self._width, self._height

    def _put(self, colors: array) -> None:
        if self._access & 0x08 != self.RED_FIRST:
            colors = array("H", [color >> 11 | color & 0x07E0 | (color & 31) << 11 for color in colors])
        at, count = 0, len(colors)
        while at < count:
            here = colors[at:at + self._left]
            end = self._at + len(here) * self._step_x
            self.ram[self._at:end if end >= 0 else None:self._step_x] = here
            at += len(here)
            self._left -= len(here)
            self._at = end
            if not self._left:
                self._next_line()

    def _next_line(self) -> None:
        self.version += 1
        self._left = self._width
        self._lines_left -= 1
        if self._lines_left:
            self._line += self._step_y
        else:
            self._line, self._lines_left = self._window, self._height
            self._drawn += 1
        self._at = self._line

    def picture(self) -> bytes:
        """What the glass shows, in rows of RGB565 words."""
        wide = self.COLUMNS
        fixed, moving, _ = self._scroll
        if not self._scroll_from or self._scroll_from == fixed:
            return self.ram[:wide * self.GLASS].tobytes()
        rows = (fixed + (line - fixed + self._scroll_from - fixed) % moving if fixed <= line < fixed + moving else line
                for line in range(self.GLASS))
        return b"".join(self.ram[row * wide:(row + 1) * wide].tobytes() for row in rows)

    @property
    def refresh_rate(self) -> int:
        """How often a second the glass shows its memory, by the table for FRCTRL2 in the data sheet of the ST7789."""
        return int(10_000_000 / (336 * (250 + 16 * self._slowness)))

    def sample_picture(self, now: float) -> None:
        """Called as often as the glass refreshes: note whether the sketch drew something since the last time."""
        if self._drawn != self._sampled:
            self._sampled = self._drawn
            self._pictures.append(now)
        while self._pictures and now - self._pictures[0] > 1:
            self._pictures.popleft()

    @property
    def fps(self) -> int:
        return min(len(self._pictures), self.refresh_rate)

    def spec(self):
        return "240×240 ST7789"

    def state(self):
        return {"on": self.powered and self.display_on and not self.asleep, "light": round(self.backlight, 2),
                "inverted": self.inverted, "version": self.version}


CATALOG.update({
    TftPart.KIND: TftPart,
    Ssd1306Part.KIND: Ssd1306Part,
    Hd44780Part.KIND: Hd44780Part,
    I2cLcdPart.KIND: I2cLcdPart,
})
