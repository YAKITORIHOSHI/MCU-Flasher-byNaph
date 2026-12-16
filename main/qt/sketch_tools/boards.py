"""Catalog identities and documented board headers for the schematic."""
from __future__ import annotations

from dataclasses import dataclass

from main.core.board_labels import board_target


ESP32_DEV_MODULE = ("espressif32", "esp32dev")
ESP32_S3_DEV_MODULE = ("espressif32", "esp32s3")
ESP32_S3_DEVKITC = ("espressif32", "esp32-s3-devkitc-1")
ESP32_DOIT = ("espressif32", "esp32doit-devkit-v1")
ESP32_DEVKITC_V4 = ("espressif32", "esp32-devkitc-v4")
ESP32_C6_DEVKITC = ("espressif32", "esp32-c6-devkitc-1")
ESP32_C3_DEVKITM = ("espressif32", "esp32-c3-devkitm-1")
# One board per chip in both languages: Arduino's "<chip> Dev Module" rows (the esp32 core's own
# generic boards, the Octal WROOM-2 one too) and MicroPython's generic firmware draw the same board.
_GENERIC_TARGETS = {"esp32": ESP32_DEV_MODULE, "esp32s3": ESP32_S3_DEV_MODULE,
                    "esp32c3": ESP32_C3_DEVKITM, "esp32c6": ESP32_C6_DEVKITC}
_ARDUINO_GENERIC = {"esp32": "esp32", "esp32s3": "esp32s3", "esp32s3-octal": "esp32s3",
                    "esp32c3": "esp32c3", "esp32c6": "esp32c6"}


@dataclass(frozen=True)
class HeaderPin:
    label: str
    number: int | None = None


@dataclass(frozen=True)
class Pinout:
    name: str
    center: str
    left_name: str
    right_name: str
    left: tuple[HeaderPin, ...]
    right: tuple[HeaderPin, ...]
    source_url: str
    numbering: str


def _gpio_pins(values, prefix="IO"):
    return tuple(HeaderPin(f"{prefix}{value}", value) if isinstance(value, int)
                 else HeaderPin(*value) if isinstance(value, tuple) else HeaderPin(value) for value in values)


_UNO_DIGITAL = (
    *(HeaderPin(f"D{number}", number) for number in range(14)),
    HeaderPin("GND"), HeaderPin("AREF"), HeaderPin("SDA", 18), HeaderPin("SCL", 19),
)
_UNO_POWER_ANALOG = (
    *(HeaderPin(label) for label in ("IOREF", "RESET", "3V3", "5V", "GND", "GND", "VIN")),
    *(HeaderPin(f"A{index}", index + 14) for index in range(6)),
)
_UNO_RA_ALIASES = {f"D{index}": index for index in range(16)}


def _uno(name, center, pinout_pdf, numbering):
    first = HeaderPin("NC" if numbering == "uno-avr" else "BOOT")
    return Pinout(name, center, "Digital header", "Power / analog", _UNO_DIGITAL, (first, *_UNO_POWER_ANALOG),
                  f"https://docs.arduino.cc/resources/pinouts/{pinout_pdf}-full-pinout.pdf", numbering)


# These are exact target bindings. Closely named board variants remain logical maps.
_PINOUTS = {
    ESP32_DOIT: Pinout(
        "DOIT ESP32 DEVKIT V1", "ESP32", "Left header", "Right header",
        _gpio_pins(("EN", ("VP", 36), ("VN", 39), 34, 35, 32, 33, 25, 26, 27, 14, 12, 13, "GND", "VIN"), "D"),
        _gpio_pins((23, 22, ("TX0", 1), ("RX0", 3), 21, 19, 18, 5, ("TX2", 17), ("RX2", 16),
                    4, 2, 15, "GND", "3V3"), "D"),
        "https://github.com/wokwi/wokwi-elements/blob/v1.9.2/src/esp32-devkit-v1-element.ts", "esp",
    ),
    ESP32_DEVKITC_V4: Pinout(
        "ESP32-DevKitC V4 (WROOM)", "ESP32", "J2", "J3",
        # D0–D3, CMD and CLK go to onboard flash. Show their labels in the
        # header without offering them as general-purpose GPIO connections.
        _gpio_pins(("3V3", "EN", ("VP", 36), ("VN", 39), 34, 35, 32, 33, 25, 26, 27, 14, 12,
                    "GND", 13, "D2", "D3", "CMD", "5V")),
        _gpio_pins(("GND", 23, 22, ("TX", 1), ("RX", 3), 21, "GND", 19, 18, 5, 17, 16, 4, 0,
                    2, 15, "D1", "D0", "CLK")),
        "https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32/esp32-devkitc/user_guide.html#header-block",
        "esp",
    ),
    ESP32_C6_DEVKITC: Pinout(
        "Espressif ESP32-C6-DevKitC-1", "ESP32-C6", "J1", "J3",
        _gpio_pins(("3V3", "RST", 4, 5, 6, 7, 0, 1, 8, 10, 11, 2, 3, "5V", "GND", "NC"), ""),
        _gpio_pins(("GND", ("TX", 16), ("RX", 17), 15, 23, 22, 21, 20, 19, 18, 9, "GND",
                    13, 12, "GND", "NC"), ""),
        "https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32c6/esp32-c6-devkitc-1/user_guide.html#header-block",
        "esp",
    ),
    ESP32_S3_DEVKITC: Pinout(
        "Espressif ESP32-S3-DevKitC-1", "ESP32-S3", "J1", "J3",
        _gpio_pins(("3V3", "3V3", "RST", 4, 5, 6, 7, 15, 16, 17, 18, 8, 3, 46, 9, 10, 11, 12, 13, 14, "5V", "GND")),
        _gpio_pins(("GND", ("TX", 43), ("RX", 44), 1, 2, 42, 41, 40, 39, 38, 37, 36, 35, 0, 45,
                    48, 47, 21, 20, 19, "GND", "GND")),
        "https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32s3/esp32-s3-devkitc-1/user_guide_v1.1.html#header-block",
        "esp",
    ),
    ESP32_C3_DEVKITM: Pinout(
        "Espressif ESP32-C3-DevKitM-1", "ESP32-C3", "J1", "J3",
        _gpio_pins(("GND", "3V3", "3V3", 2, 3, "GND", "RST", "GND", 0, 1, 10, "GND", "5V", "5V", "GND")),
        _gpio_pins(("GND", ("TX", 21), ("RX", 20), "GND", 9, 8, "GND", 7, 6, 5, 4, "GND", 18, 19, "GND")),
        "https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32c3/esp32-c3-devkitm-1/user_guide.html#header-block",
        "esp",
    ),
    ("atmelavr", "uno"): _uno("Arduino Uno R3", "Uno R3", "A000066", "uno-avr"),
    ("renesas-ra", "uno_r4_minima"): _uno("Arduino Uno R4 Minima", "R4 Minima", "ABX00080", "uno-ra"),
    ("renesas-ra", "uno_r4_wifi"): _uno("Arduino Uno R4 WiFi", "R4 WiFi", "ABX00087", "uno-ra"),
}
_FQBN_TARGETS = {
    "arduino:avr:uno": ("atmelavr", "uno"),
    "arduino:renesas_uno:minima": ("renesas-ra", "uno_r4_minima"),
    "arduino:renesas_uno:unor4wifi": ("renesas-ra", "uno_r4_wifi"),
    "esp32:esp32:esp32": ESP32_DEV_MODULE,
    "esp32:esp32:esp32s3": ESP32_S3_DEV_MODULE,
    "espressif:esp32:esp32": ESP32_DEV_MODULE,
    "espressif:esp32:esp32s3": ESP32_S3_DEV_MODULE,
}


@dataclass(frozen=True)
class BoardChoice:
    label: str
    identity: tuple
    target: tuple[str, str] | None
    pin_count: int | None = None
    octal: bool = False

    @property
    def pinout(self):
        if self.pin_count in (32, 36) and self.pin_count in self.pin_counts:
            return None
        if self.target == ESP32_DEV_MODULE and self.pin_count == 38:
            return _PINOUTS[ESP32_DEVKITC_V4]
        if self.target == ESP32_S3_DEV_MODULE and self.pin_count == 44:
            return _PINOUTS[ESP32_S3_DEVKITC]
        return _PINOUTS.get(self.target)

    @property
    def pin_counts(self):
        if self.target == ESP32_DEV_MODULE:
            return (32, 38)
        if self.target in (ESP32_S3_DEV_MODULE, ESP32_S3_DEVKITC):
            return (36, 44)
        return ()

    @property
    def esp_model(self):
        if self.target == ESP32_DEV_MODULE:
            return "ESP32"
        if self.target in (ESP32_S3_DEV_MODULE, ESP32_S3_DEVKITC):
            return "ESP32-S3"
        profile = self.pinout
        return profile.center if profile and profile.numbering == "esp" else None

def board_choice(label, info):
    platform = str(info.get("platform") or "").strip().lower()
    board_id = str(info.get("board") or "").strip().lower()
    fqbn = str(info.get("arduino_fqbn") or info.get("fqbn") or "").strip().lower()
    identity = board_target(label, info)
    if identity[0] == "arduino-cli":
        target = _FQBN_TARGETS.get(":".join(fqbn.split(":")[:3]))
        board_id = fqbn or board_id
    elif identity[0] == "platformio":
        target = platform, board_id
    else:
        target = None
        board_id = str(info.get("arduino_board_id") or "").strip()
    if platform == ESP32_DEV_MODULE[0] and (
        board_id in {"esp32", "esp32dev"} or info.get("arduino_board_id") == "esp32"
    ):
        target = ESP32_DEV_MODULE
    if platform == ESP32_S3_DEV_MODULE[0] and (
        board_id == "esp32s3" or (not board_id and info.get("arduino_board_id") == "esp32s3")
    ):
        target = ESP32_S3_DEV_MODULE
    target = _GENERIC_TARGETS.get(generic_chip(info), target)
    count = 44 if target == ESP32_S3_DEVKITC else None
    return BoardChoice(label, identity, target, count, octal_module(label, info))


def generic_chip(info):
    """The chip of an Espressif generic board, or "": Arduino's "<chip> Dev Module" or MicroPython's
    generic firmware (``mcu`` names its chip, the Octal PSRAM build's too)."""
    if info.get("micropython_board"):
        return str(info.get("mcu") or "").strip().lower()
    fqbn = str(info.get("arduino_fqbn") or "").strip().lower().split(":")
    if len(fqbn) >= 3 and fqbn[:2] in (["esp32", "esp32"], ["espressif", "esp32"]):
        return _ARDUINO_GENERIC.get(fqbn[2], "")
    return _ARDUINO_GENERIC.get(str(info.get("arduino_board_id") or "").strip().lower(), "")


def octal_module(label, info):
    """ESP32-S3 Dev Module Octal (WROOM-2): GPIO47 and GPIO48 run at 1.8 V there."""
    return (str(info.get("arduino_board_id") or "").strip().lower() == "esp32s3-octal"
            or str(info.get("arduino_fqbn") or "").strip().lower().endswith(":esp32s3-octal"))


def reference_header(reference, pinout):
    """Resolve a source operand against the selected board's own numbering."""
    if pinout is None:
        return None
    number = reference.number
    pins = pinout.left + pinout.right
    if pinout.numbering.startswith("uno"):
        if reference.operation.startswith("gpio_") or reference.operation == "Pin":
            return None
        if number is None:
            alias = reference.pin_alias or reference.argument
            if alias == "LED_BUILTIN":
                number = 13
            elif alias.startswith("A") and len(alias) == 2 and alias[1] in "012345":
                number = 14 + int(alias[1])
            elif pinout.numbering == "uno-ra" and alias in _UNO_RA_ALIASES:
                number = _UNO_RA_ALIASES[alias]
            elif alias in {"SDA", "SCL"}:
                return next(pin for pin in pins if pin.label == alias)
        if reference.operation == "analogRead" and number is not None:
            if 0 <= number < 6:
                number += 14
            if number not in range(14, 20):
                return None
    if number is not None:
        matches = [pin for pin in pins if pin.number == number]
        # On Uno, A4 and A5 are canonical labels for the duplicate I²C nets.
        return next((pin for pin in matches if pin.label not in {"SDA", "SCL"}), None)
    return None


def logical_pin_label(reference, board):
    if reference.number is None:
        return reference.argument
    if board and not board.esp_model and not reference.operation.startswith("gpio_"):
        return f"Pin {reference.number}"
    return reference.name
