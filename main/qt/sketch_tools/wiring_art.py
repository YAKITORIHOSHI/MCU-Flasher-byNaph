"""Small, original vector illustrations for schematic components."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPen, QPolygonF

from .pin_comments import normalize_type


_INK = "#192831"
_STEEL = "#b9c9cd"
_GOLD = "#d2ac66"
_PCB = "#206656"
_BLUE = "#27678c"


class _Art:
    def __init__(self, painter):
        self.painter = painter

    def _paint(self, fill, edge):
        self.painter.setPen(QPen(QColor(edge), 1) if edge else Qt.PenStyle.NoPen)
        self.painter.setBrush(QColor(fill) if fill else Qt.BrushStyle.NoBrush)

    def box(self, x, y, width, height, fill, radius=2, edge=_INK):
        self._paint(fill, edge)
        self.painter.drawRoundedRect(QRectF(x, y, width, height), radius, radius)

    def circle(self, x, y, radius, fill, edge=_INK):
        self._paint(fill, edge)
        self.painter.drawEllipse(QPointF(x, y), radius, radius)

    def line(self, *points, color=_STEEL, width=1):
        self.painter.setPen(QPen(QColor(color), width, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        self.painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))

    def text(self, x, y, width, height, label, size, color):
        font = QFont(self.painter.font())
        font.setPixelSize(size)
        font.setBold(True)
        self.painter.setFont(font)
        self.painter.setPen(QColor(color))
        self.painter.drawText(QRectF(x, y, width, height), Qt.AlignmentFlag.AlignCenter, label)


def _axial(art, color, band):
    art.line((0, 22), (72, 22), width=2)
    art.box(15, 15, 42, 14, color, 7)
    art.box(43, 16, 4, 12, band, 1, None)


def _resistor(art, _kind):
    _axial(art, "#d2ad76", "#735732")
    for x, color in ((23, "#594437"), (29, "#5d432f"), (35, "#816844")):
        art.box(x, 16.2, 2.5, 11.6, color, 1, None)


def paint_series_resistor(painter, x, y):
    painter.save()
    painter.translate(x - 18, y - 11)
    painter.scale(.5, .5)
    _resistor(_Art(painter), "")
    painter.restore()


def _diode(art, kind):
    if "BRIDGE" in kind:
        art.box(13, 10, 46, 24, "#34414b", 3)
        for x, mark in zip((20, 30, 41, 52), ("+", "~", "~", "−")):
            art.line((x, 35), (x, 43), width=2)
            art.text(x - 4, 15, 8, 13, mark, 8, "#edf2f2")
        return
    if kind.startswith("LASER"):
        art.line((30, 29), (30, 43), width=2)
        art.line((42, 29), (42, 43), width=2)
        art.box(21, 19, 30, 12, "#a87847", 3)
        art.circle(36, 20, 8, _GOLD)
        art.circle(36, 20, 3, "#b85051")
        art.line((36, 12), (36, 3), color="#df6964", width=2)
        return
    colors = {
        "ZENER": ("#bb664c", "#802f30"), "SCHOTTKY": ("#594757", "#d3c0c9"),
        "TVS": ("#394768", "#b6ccf0"), "VARACTOR": ("#2f746e", "#a7e2cc"),
        "TUNNEL": ("#5b6599", "#d0daef"), "AVALANCHE": ("#8a5932", "#e5be86"),
        "PIN": ("#63547e", "#dbc3eb"), "STEP_RECOVERY": ("#32648a", "#a6d3ee"),
        "PHOTO": ("#325063", "#a5cae2"), "SIGNAL": ("#ab713e", "#572e27"),
        "SWITCHING": ("#ab713e", "#572e27"),
    }
    body, band = next((value for label, value in colors.items() if label in kind), ("#25313a", "#c1cbd0"))
    _axial(art, body, band)
    if "BIDIRECTIONAL" in kind or "VARACTOR" in kind:
        art.box(37 if "VARACTOR" in kind else 25, 16, 3, 12, band, 1, None)
    if "PHOTO" in kind:
        for x in (24, 35):
            art.line((x - 6, 3), (x + 1, 10), (x - 3, 10), color="#6ca4c3")
            art.line((x + 1, 10), (x + 1, 6), color="#6ca4c3")


def _capacitor(art, kind):
    art.line((28, 23), (28, 42), width=2)
    art.line((44, 23), (44, 42), width=2)
    if "ELECTROLYTIC" in kind:
        art.box(23, 8, 26, 28, "#2b3e59", 4)
        art.box(41, 10, 5, 24, "#c9d9dd", 1, None)
        art.box(23, 6, 26, 8, _STEEL, 4)
        art.line((33, 10), (39, 10), color="#5d7077")
        art.line((36, 7), (36, 13), color="#5d7077")
    elif "FILM" in kind or "TANTALUM" in kind:
        art.box(20, 9, 32, 22, "#b85442" if "FILM" in kind else "#be872e", 4)
        if "TANTALUM" in kind:
            art.text(22, 15, 10, 9, "+", 9, "#f8e8c3")
    else:
        art.circle(36, 19, 14, "#c08043")
        art.line((30, 11), (41, 11), color="#e2a967", width=2)


_LED_COLORS = {"RED": ("#a53d40", "#f58a78"), "GREEN": ("#2f7d4a", "#92e0a4"), "BLUE": ("#2f62b0", "#9cc4ff"),
               "YELLOW": ("#a97c14", "#ffe07a"), "ORANGE": ("#b0591d", "#ffb877"), "WHITE": ("#8f9ba1", "#ffffff")}


def _led(art, kind, name=""):
    color, glow = next((pair for word, pair in _LED_COLORS.items() if word in name.upper()), _LED_COLORS["RED"])
    if "IR" in kind or "RGB" in kind:
        color, glow = "#326c88", "#8cc8e0"
    for x, bottom in ((31, 39), (41, 43)):
        art.line((x, 29), (x, bottom), width=2)
    art.box(24, 6, 24, 28, color, 10)
    art.box(21, 26, 30, 8, color, 3)
    art.circle(36, 15, 5, glow, None)
    if "RGB" in kind:
        for x, color in ((30, "#f27f81"), (36, "#81e1a8"), (42, "#9cc8ff")):
            art.circle(x, 22, 2, color, None)


def _dht(art, kind):
    color = "#3188b6" if kind == "DHT11" else "#e1e9e7"
    for x in range(27, 46, 6):
        art.line((x, 29), (x, 42), width=2)
    art.box(18, 3, 36, 33, color, 4)
    for y in (9, 15, 21, 27):
        for x in (23, 30, 37, 44):
            art.box(x, y, 4, 3, "#254955", 1, None)


def _ultrasonic(art, _kind):
    art.box(3, 7, 66, 30, _BLUE, 3)
    for x in (19, 53):
        art.circle(x, 21, 12, _STEEL)
        art.circle(x, 21, 8, "#52636b")
        art.circle(x, 21, 4, "#738991", None)
    art.line((30, 36), (30, 42), (42, 42), (42, 36), color=_GOLD)


def _sound(art, _kind):
    art.box(5, 8, 62, 28, "#992f3f", 3)
    art.circle(20, 22, 10, _STEEL)
    art.circle(20, 22, 6, "#435660")
    art.box(38, 13, 15, 16, _BLUE)
    art.circle(45.5, 21, 4, _STEEL)
    art.line((43, 19), (48, 23), color=_INK)
    art.box(59, 14, 5, 14, _GOLD, 1)


def _moisture(art, kind):
    water = kind.startswith(("WATER", "RAIN"))
    art.box(6, 9, 60, 26, "#983d44" if water else "#27675c", 2)
    if not water:
        art.box(29, 18, 38, 8, "#15373b", 1, None)
    for y in ((13, 17, 21, 25, 29) if water else (14, 30)):
        art.line((29 if not water else 16, y), (58, y), color=_GOLD, width=2)
    art.box(9, 14, 6, 15, _STEEL, 1)


def _dip(art, _kind):
    art.box(7, 10, 58, 24, "#a5313d", 3)
    for index, x in enumerate((16, 29, 42, 55)):
        art.line((x, 4), (x, 10), color=_STEEL, width=2)
        art.line((x, 34), (x, 40), color=_STEEL, width=2)
        art.box(x - 3, 14, 6, 16, "#682a30", 1, None)
        art.box(x - 3, 15 if index % 2 == 0 else 22, 6, 6, "#f1e2d1", 1, None)


def _button(art, _kind):
    for x in (23, 49):
        for y in (10, 34):
            art.line((x - 8, y), (x + 8, y), width=2.5)
    art.box(23, 6, 26, 32, _STEEL, 3)
    art.circle(36, 22, 10, "#2d414d")
    art.circle(36, 22, 6, "#a2454c")


def _joystick(art, _kind):
    art.box(9, 3, 54, 38, _PCB, 4)
    for x in (14, 58):
        for y in (8, 36):
            art.circle(x, y, 2.5, _GOLD)
    art.circle(36, 22, 16, _INK)
    art.circle(36, 20, 11, "#4c5e68")
    art.circle(36, 19, 7, "#344650")


def _display(art, kind):
    i2c = "I2C" in kind
    art.box(2, 5, 68, 34, _PCB if i2c else _BLUE, 3)
    art.box(9, 10, 54, 24, "#23373e", 3)
    art.box(13, 13, 46, 18, "#c4e994" if i2c else "#a7c8e3", 2)
    for y in (19, 25):
        for x in range(18, 54, 6):
            art.box(x, y, 3, 2, "#2f584f", 0, None)
    if i2c:
        for y in (13, 19, 25, 31):
            art.circle(66, y, 1.6, _GOLD, None)


def _fuse(art, _kind):
    art.line((2, 22), (70, 22), width=2)
    art.box(12, 14, 48, 16, "#bcd9de", 5)
    art.line((21, 22), (29, 22), (35, 19), (42, 23), (51, 22), color="#765e43")
    for x in (11, 52):
        art.box(x, 13, 9, 18, _STEEL, 2)


def _transistor(art, kind):
    for x in (29, 36, 43):
        art.line((x, 29), (x, 43), width=2)
    if "MOS" in kind:
        art.box(22, 3, 28, 14, _STEEL, 3)
        art.circle(36, 8, 3, "#3e515d")
        art.box(22, 15, 28, 19, "#25313b", 2)
    else:
        art.box(22, 7, 28, 27, "#26353f", 10)
        art.box(23, 17, 26, 16, "#364a54", 2, None)
    art.text(23, 19, 26, 14, kind if kind in {"NPN", "PNP"} else "", 8, _STEEL)


def _relay(art, _kind):
    art.box(4, 5, 64, 34, _PCB, 3)
    art.box(9, 10, 35, 24, _BLUE, 2)
    art.line((17, 26), (24, 26), (33, 18), color="#e4edf0")
    art.circle(34, 26, 1.4, "#e4edf0", None)
    art.box(49, 7, 15, 30, "#328462", 2)
    for y in (13, 22, 31):
        art.circle(56, y, 2.7, _STEEL)
        art.line((54.5, y), (57.5, y), color=_INK)


def _rfid(art, _kind):
    art.box(3, 3, 66, 38, _BLUE, 3)
    for inset in range(0, 9, 3):
        art.box(9 + inset, 8 + inset, 34 - inset * 2, 28 - inset * 2, None, 3, _GOLD)
    art.box(49, 15, 12, 14, "#22333f")
    for y in range(9, 38, 5):
        art.circle(65, y, 1.4, _GOLD, None)


def _pot(art, _kind):
    for x in (25, 36, 47):
        art.line((x, 28), (x, 42), width=2)
    art.box(21, 11, 30, 23, "#276d80", 4)
    art.circle(36, 19, 13, "#adbab6")
    art.circle(36, 19, 8, "#d3dddf")
    art.line((30, 23), (42, 15), color="#546872", width=3)


def _switch(art, kind):
    for x in (23, 36, 49):
        art.line((x, 29), (x, 42), width=2)
    art.box(14, 16, 44, 18, "#4b5d66", 4)
    art.box(26, 13, 20, 15, _STEEL, 3)
    if kind != "SWITCH":
        art.line((20, 25), (23, 25), color=_STEEL)
        art.line((49, 25), (52, 25), color=_STEEL)
    art.line((36, 21), (28 if kind == "SWITCH" else 36, 5), color=_STEEL, width=5)
    art.circle(36, 21, 4, "#3b4d55")


def _inductor(art, _kind):
    art.line((2, 23), (70, 23), width=2)
    art.box(13, 15, 46, 16, "#33424e", 5)
    for x in range(17, 54, 5):
        art.line((x, 15), (x + 4, 29), color="#dc9259", width=2.7)


def _module(art, _kind):
    art.box(10, 5, 52, 34, _PCB, 3)
    art.box(25, 12, 22, 20, "#26343d", 3)
    for x in range(28, 45, 4):
        for y in (12, 32):
            art.line((x, y - 3), (x, y + 3), color=_GOLD)
    for x in (16, 56):
        for y in (10, 34):
            art.circle(x, y, 2.4, _GOLD)


def _sensor(art, _kind):
    art.box(8, 6, 56, 32, _BLUE, 3)
    art.circle(34, 22, 11, _STEEL)
    art.circle(34, 22, 6, "#3b5867")
    for y in (14, 22, 30):
        art.circle(59, y, 1.8, _GOLD, None)


def _buzzer(art, _kind):
    art.line((25, 25), (25, 42), width=2)
    art.line((47, 25), (47, 42), width=2)
    art.circle(36, 19, 16, "#374955")
    art.circle(36, 19, 6, "#1d2a31")
    art.circle(36, 19, 2, "#71909d", None)


def _rgb_strip(art, _kind):
    art.box(5, 12, 62, 20, "#d4dbd8", 3)
    for x in (17, 36, 55):
        art.box(x - 5, 17, 10, 10, "#f1f3ea", 1)
        for offset, color in ((-2, "#bc4e50"), (0, "#479465"), (2, "#487caa")):
            art.circle(x + offset, 22, .85, color, None)


def _servo(art, _kind):
    art.box(8, 13, 56, 20, "#2f6fae", 2)
    for x in (11, 61):
        art.circle(x, 23, 2, "#e9eff1")
    art.box(16, 8, 40, 30, "#3b82c8", 3)
    art.circle(44, 23, 9, "#e9eff1")
    art.box(22, 20, 25, 6, "#e9eff1", 3)
    art.circle(44, 23, 2.4, _STEEL)


def _oled(art, _kind):
    art.box(9, 2, 54, 40, "#24507a", 3)
    for x in (27, 33, 39, 45):
        art.circle(x, 6, 1.6, _GOLD, None)
    art.box(12, 10, 48, 26, "#11181d", 2)
    art.line((17, 16), (38, 16), color="#8fd6ff", width=2)
    art.line((17, 22), (50, 22), color="#e9f5fb", width=1.5)
    art.line((17, 30), (24, 26), (31, 31), (39, 25), (48, 29), color="#8fd6ff", width=1.3)


def _seven_segment(art, _kind):
    art.box(6, 9, 60, 26, "#1d262c", 3)
    for x in (12, 25, 40, 53):
        art.line((x, 14), (x + 7, 14), (x + 7, 30), (x, 30), (x, 14), color="#f0564f", width=1.8)
        art.line((x, 22), (x + 7, 22), color="#f0564f", width=1.8)
    for y in (18, 26):
        art.circle(36, y, 1.2, "#f0564f", None)


def _ldr(art, _kind):
    art.line((30, 32), (30, 43), width=2)
    art.line((42, 32), (42, 43), width=2)
    art.circle(36, 19, 15, "#e2c791")
    art.line((26, 13), (46, 13), (46, 17), (26, 17), (26, 21), (46, 21), (46, 25), (28, 25), color="#a2453c", width=1.8)


def _pir(art, _kind):
    art.box(10, 5, 52, 34, _PCB, 3)
    art.circle(36, 22, 16, "#eef1ee")
    for radius in (11, 6):
        art.circle(36, 22, radius, None, "#b7c3c1")
    art.line((20, 22), (52, 22), color="#b7c3c1")
    art.line((36, 6), (36, 38), color="#b7c3c1")


def _gas(art, _kind):
    art.box(10, 5, 52, 34, _BLUE, 3)
    art.circle(36, 22, 15, _STEEL)
    art.circle(36, 22, 11, "#8d9da3")
    for offset in range(-8, 9, 4):
        art.line((36 + offset, 14), (36 + offset, 30), color="#5b6b72")
        art.line((28, 22 + offset), (44, 22 + offset), color="#5b6b72")


def _encoder(art, _kind):
    art.box(12, 3, 48, 38, _PCB, 3)
    art.box(20, 6, 32, 32, _STEEL, 3)
    art.circle(36, 22, 12, "#3a4a53")
    art.line((36, 22), (43, 14), color="#eef4f5", width=2.4)


def _keypad(art, _kind):
    art.box(13, 1, 46, 42, "#27313a", 3)
    for row in range(4):
        for column in range(4):
            art.box(17 + column * 10, 4 + row * 9.5, 8, 7.5, "#b8474a" if column == 3 else "#3f7fb4", 1.5, None)


def _motor_driver(art, _kind):
    art.box(6, 3, 60, 38, "#a3323a", 3)
    art.box(22, 6, 28, 17, "#26323a", 1)
    for x in range(25, 49, 5):
        art.line((x, 7), (x, 22), color="#70818a", width=1.6)
    for x in (8, 54):
        art.box(x, 12, 10, 20, "#3283b8", 1)
        for y in (17, 27):
            art.circle(x + 5, y, 2.6, _STEEL)
    art.box(25, 31, 22, 7, "#3283b8", 1)
    for x in (30, 36, 42):
        art.circle(x, 34.5, 1.8, _STEEL)


_ART = {
    "SERVO": _servo, "WOKWI_SERVO": _servo, "OLED": _oled, "SSD1306": _oled, "CHIP_SSD1306": _oled,
    "TM1637": _seven_segment, "7SEGMENT": _seven_segment, "LDR": _ldr, "PHOTORESISTOR": _ldr, "PIR": _pir,
    "GAS_SENSOR": _gas, "ROTARY_ENCODER": _encoder, "ENCODER": _encoder, "KEYPAD": _keypad,
    "MOTOR_DRIVER": _motor_driver, "L298N": _motor_driver, "DS18B20": _transistor, "IR_RECEIVER": _transistor,
    "LCD": _display, "LCD1602": _display, "WOKWI_LCD1602": _display,
    "RESISTOR": _resistor, "BRIDGE_RECTIFIER": _diode, "LED": _led, "IR_LED": _led, "RGB_LED": _led,
    "LED_STRIP": _rgb_strip, "NEOPIXEL": _rgb_strip, "WOKWI_NEOPIXEL": _rgb_strip,
    "DHT11": _dht, "DHT22": _dht, "DHT": _dht, "CHIP_DHT": _dht,
    "HC_SR04": _ultrasonic, "HCSR04": _ultrasonic, "ULTRASONIC": _ultrasonic,
    "ULTRASONIC_SENSOR": _ultrasonic, "SOUND_SENSOR": _sound, "MICROPHONE": _sound,
    "SOIL_MOISTURE": _moisture, "SOIL_MOISTURE_SENSOR": _moisture, "MOISTURE_SENSOR": _moisture,
    "WATER_SENSOR": _moisture, "WATER_LEVEL_SENSOR": _moisture, "RAIN_SENSOR": _moisture,
    "DIP_SWITCH": _dip, "DIP_SWITCHES": _dip, "BUTTON": _button, "PUSHBUTTON": _button,
    "PUSH_BUTTON": _button, "JOYSTICK": _joystick, "SWITCH": _switch, "TWO_WAY_SWITCH": _switch,
    "2_WAY_SWITCH": _switch, "CENTER_OFF_SWITCH": _switch, "SPDT_CENTER_OFF": _switch,
    "LCD_I2C": _display, "I2C_LCD": _display, "FUSE": _fuse, "TRANSISTOR": _transistor,
    "BJT": _transistor, "NPN": _transistor, "PNP": _transistor, "MOSFET": _transistor,
    "NMOS": _transistor, "PMOS": _transistor, "RELAY": _relay, "RELAY_MODULE": _relay,
    "RFID": _rfid, "RFID_READER": _rfid, "MFRC522": _rfid, "CHIP_MFRC522": _rfid, "NFC": _rfid,
    "POTENTIOMETER": _pot, "INDUCTOR": _inductor,
    "BUZZER": _buzzer, "ACTIVE_BUZZER": _buzzer, "PASSIVE_BUZZER": _buzzer, "SPEAKER": _buzzer,
}
_GROUP_ART = {"control": _switch, "output": _led, "sensor": _sensor, "display": _display}


def component_art(kind, group):
    kind = normalize_type(kind)
    if kind in _ART:
        return _ART[kind]
    if "DIODE" in kind:
        return _diode
    if "CAPACITOR" in kind:
        return _capacitor
    return _GROUP_ART.get(group, _module)


def paint_component(painter, rect, kind, group, name=""):
    """``name`` is the sketch's own name for the part: RED_LED is drawn red, GREEN_LED green."""
    painter.save()
    painter.translate(rect.x(), rect.y())
    painter.scale(rect.width() / 72, rect.height() / 44)
    draw = component_art(kind, group)
    draw(_Art(painter), normalize_type(kind), *((name,) if draw is _led else ()))
    painter.restore()
