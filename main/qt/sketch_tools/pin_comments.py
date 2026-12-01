"""Decode the wiring declarations carried by trailing pin comments."""
from __future__ import annotations

from dataclasses import dataclass
import re


PIN_NAME = re.compile(r"[\w./+-]{1,64}\Z", re.ASCII)
_TAG = re.compile(r"<start-%([^<>]+?)%-end>", re.IGNORECASE)
_TYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,47}\Z")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}\Z")
_OHMS = re.compile(r"(\d{1,8}(?:\.\d{1,3})?)\s*([kKM]?)\Z")
_MODES = {
    "INPUT": "OUT", "INPUT_PULLUP": "OUT", "INPUT_PULLDOWN": "OUT",
    "ANALOG": "OUT", "ANALOG_INPUT": "OUT",
    "OUTPUT": "IN", "OUTPUT_OPEN_DRAIN": "IN", "PWM": "IN",
    "INOUT": "DATA", "BIDIRECTIONAL": "DATA",
}
_GROUP_NAMES = {
    "output": "Output", "sensor": "Sensor", "control": "Control",
    "display": "Display", "driver": "Driver", "bus": "Bus", "module": "Module", "passive": "Passive",
}
_TYPES = {
    "module": "MODULE RFID MFRC522 NFC SD_CARD MICROSD MEMORY RTC DS1307 DS3231 RADIO "
              "NRF24L01 LORA WIFI BLUETOOTH ETHERNET EXPANDER PCF8574 MCP23017",
    "output": "LED RGB_LED IR_LED LED_STRIP NEOPIXEL BUZZER ACTIVE_BUZZER PASSIVE_BUZZER SPEAKER",
    "sensor": "SENSOR DHT DHT11 DHT22 BMP180 BMP280 BME280 AHT20 DS18B20 MPU6050 "
              "LDR PIR HC_SR04 ULTRASONIC THERMISTOR HALL SOIL_MOISTURE SOIL_MOISTURE_SENSOR "
              "MOISTURE_SENSOR WATER_SENSOR WATER_LEVEL_SENSOR RAIN_SENSOR SOUND_SENSOR MICROPHONE PHOTORESISTOR "
              "HX711 GPS IR_RECEIVER GAS_SENSOR TEMPERATURE HUMIDITY",
    "control": "CONTROL BUTTON PUSHBUTTON PUSH_BUTTON SWITCH DIP_SWITCH DIP_SWITCHES TWO_WAY_SWITCH "
               "CENTER_OFF_SWITCH SPDT_CENTER_OFF ROTARY_ENCODER ENCODER POTENTIOMETER JOYSTICK KEYPAD",
    "display": "DISPLAY LCD LCD_I2C I2C_LCD LCD1602 OLED TFT SSD1306 ILI9341 TM1637 7SEGMENT",
    "driver": "DRIVER MOTOR_DRIVER STEPPER_DRIVER SERVO RELAY RELAY_MODULE TRANSISTOR BJT NPN PNP "
              "MOSFET NMOS PMOS A4988 DRV8825 L298N",
    "bus": "BUS I2C SPI UART ONEWIRE CAN RS485",
    "passive": "RESISTOR CAPACITOR CERAMIC_CAPACITOR FILM_CAPACITOR ELECTROLYTIC_CAPACITOR "
               "TANTALUM_CAPACITOR DIODE RECTIFIER_DIODE SIGNAL_DIODE SWITCHING_DIODE SCHOTTKY_DIODE "
               "ZENER_DIODE TVS_DIODE BIDIRECTIONAL_TVS_DIODE AVALANCHE_DIODE VARACTOR_DIODE "
               "TUNNEL_DIODE PIN_DIODE STEP_RECOVERY_DIODE LASER_DIODE PHOTODIODE "
               "BRIDGE_RECTIFIER INDUCTOR FUSE",
}
_TYPE_GROUP = {name: group for group, names in _TYPES.items() for name in names.split()}
_SIGNALS = {"LED": "A", "IR_LED": "A", "BUZZER": "+", "ACTIVE_BUZZER": "+", "PASSIVE_BUZZER": "+",
            "BUTTON": "NO", "PUSHBUTTON": "NO", "PUSH_BUTTON": "NO", "SWITCH": "COM",
            "SERVO": "PWM", "POTENTIOMETER": "WIPER"}
_GROUND_TERMINALS = {"LED": "K", "IR_LED": "K", "BUZZER": "-", "ACTIVE_BUZZER": "-", "PASSIVE_BUZZER": "-",
                     "BUTTON": "COM", "PUSHBUTTON": "COM", "PUSH_BUTTON": "COM", "SWITCH": "NO"}


@dataclass(frozen=True)
class PinComment:
    kind: str
    label: str
    group: str
    mode: str
    instance: str
    terminal: str
    ground: str | None
    resistance: float | None


def group_name(group):
    return _GROUP_NAMES[group]


def component_catalog():
    return tuple((group, group_name(group), tuple(names.split())) for group, names in _TYPES.items())


def pin_modes():
    return tuple(_MODES)


def normalize_type(value):
    return re.sub(r"[-\s]+", "_", value.upper())


def component_group(kind):
    name = normalize_type(kind)
    group = _TYPE_GROUP.get(name)
    if group is not None:
        return group
    if "DIODE" in name or "CAPACITOR" in name:
        return "passive"
    return _TYPE_GROUP.get(name.rsplit("_", 1)[-1], "module")


def _resistance(value):
    match = _OHMS.fullmatch(value)
    if match:
        multiplier = {"": 1, "K": 1000, "M": 1_000_000}[match[2].upper()]
        ohms = float(match[1]) * multiplier
        if 0 < ohms <= 1_000_000_000:
            return ohms
    raise ValueError("Use a positive resistance in ohms, such as RESISTOR#1000 or RESISTOR#4.7k.")


def parse_pin_comment(comment, pin_name):
    tag = _TAG.match(comment.strip())
    if tag is None:
        raise ValueError("End the wiring comment with %-end>.")
    fields = [value.strip() for value in tag[1].split("%")]
    if len(fields) < 2 or not _TYPE.fullmatch(fields[0]):
        raise ValueError("Start the wiring comment with a component type and pin mode.")
    kind, mode = normalize_type(fields[0]), fields[1].upper()
    if mode not in _MODES:
        raise ValueError("Use a pin mode such as INPUT, INPUT_PULLUP, OUTPUT, PWM or INOUT.")
    options = {}
    for field in fields[2:]:
        option, sep, value = field.partition("#")
        option, value = option.upper().strip(), value.strip()
        if not sep or option not in {"ID", "PIN", "GND", "GROUP", "RESISTOR"} or option in options or not value:
            raise ValueError("Use each option once in the form ID#name, PIN#terminal, GND#terminal, GROUP#category or RESISTOR#ohms.")
        options[option] = value
    instance = options.get("ID", pin_name)
    if "ID" in options and not _ID.fullmatch(instance):
        raise ValueError("Use letters, digits, dots, hyphens or underscores for the component ID.")
    group = options.get("GROUP", component_group(kind)).lower()
    if group not in _GROUP_NAMES:
        raise ValueError("Use GROUP#MODULE, SENSOR, CONTROL, OUTPUT, DISPLAY, DRIVER, BUS or PASSIVE.")
    terminal = options.get("PIN", _SIGNALS.get(kind, _MODES[mode]))
    ground = options.get("GND", _GROUND_TERMINALS.get(kind, "GND") if group != "passive" else "NONE")
    ground = None if ground.upper() == "NONE" else ground
    if not PIN_NAME.fullmatch(terminal) or (ground is not None and not PIN_NAME.fullmatch(ground)):
        raise ValueError("Use simple terminal labels such as DATA, D/C, + or GND.")
    if ground is not None and terminal.casefold() == ground.casefold():
        raise ValueError("Choose different labels for the signal and ground terminals.")
    resistance = _resistance(options["RESISTOR"]) if "RESISTOR" in options else None
    return PinComment(kind, kind.replace("_", " "), group, mode, instance, terminal, ground, resistance)
