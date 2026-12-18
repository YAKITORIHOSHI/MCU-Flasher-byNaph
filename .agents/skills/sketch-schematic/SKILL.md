---
name: sketch-schematic
description: "Add wiring comments to pin declarations so MCU Flasher's Schematic tab draws the circuit; use whenever a sketch adds or changes LEDs, buttons, sensors, displays, motors or other wiring."
---

# Schematic from wiring comments

MCU Flasher's **Schematic** tab draws this sketch's circuit for the board selected in **Controls**. It lists every
GPIO the code uses (`pinMode`, `digitalWrite`, `analogRead`, `ledcAttach`, `attachInterrupt`, `gpio_*` calls and
pins given to objects such as `Servo`, `DHT`, `Adafruit_NeoPixel`, `OneWire` or `Wire.begin`). Parts and their
terminals come only from **wiring comments**: when you write or change hardware code, give every pin a part uses
a wiring comment, and keep it in step with the code.

## Wiring comment format

These skills are shared by multiple projects. Read the current sketch's root `AGENTS.md` and
`project_language` in `.mcu_flasher_build_cache/project_state.json` when available. Use the matching Standard Arduino or MicroPython section below.
If the language is unclear, use the opened root entry point or ask. The language is independent of the board.

### Standard Arduino

Put the tag in a `//` comment after a `#define` or `const` pin declaration:

```cpp
#define LED_PIN 21        // <start-%LED%OUTPUT%RESISTOR#220%-end>
#define BUTTON_PIN 18     // <start-%BUTTON%INPUT_PULLUP%-end>
#define DHT_PIN 4         // <start-%DHT22%INOUT%PIN#DATA%-end>
const int SERVO_PIN = 19; // <start-%SERVO%PWM%-end>
#define OLED_SDA 16       // <start-%OLED%INOUT%ID#screen%PIN#SDA%-end>
#define OLED_SCL 17       // <start-%OLED%OUTPUT%ID#screen%PIN#SCL%-end>
```

### MicroPython

Put the tag in a `#` comment after a pin assignment:

```python
LED_PIN = 21     # <start-%LED%OUTPUT%RESISTOR#220%-end>
BUTTON_PIN = 18  # <start-%BUTTON%INPUT_PULLUP%-end>
OLED_SDA = 16    # <start-%OLED%INOUT%ID#screen%PIN#SDA%-end>
OLED_SCL = 17    # <start-%OLED%OUTPUT%ID#screen%PIN#SCL%-end>
```

The tag is `<start-%TYPE%MODE%OPTION#value%-end>`, with any number of options:

- `TYPE` names the part (see the list below). Spaces and hyphens become `_`. An unknown type is drawn as a module.
- `MODE` matches the code: `INPUT`, `INPUT_PULLUP`, `INPUT_PULLDOWN`, `ANALOG` (or `ANALOG_INPUT`), `OUTPUT`,
  `OUTPUT_OPEN_DRAIN`, `PWM`, or `INOUT` (or `BIDIRECTIONAL`) for data lines.
- Each option at most once:
  - `ID#name` joins several pins into one part (default: the pin's name). Give every pin of one module the same ID.
  - `PIN#label` names the part's terminal on this wire, such as `SDA`, `SCL`, `DATA`, `SS`, `D/C` or `IN1`.
    Defaults: LED `A`, buzzer `+`, button `NO`, switch `COM`, servo `PWM`, potentiometer `WIPER`, else from the mode.
  - `GND#label` names its ground terminal, or `GND#NONE` when it has none. Defaults: LED `K`, buzzer `-`,
    button `COM`, otherwise `GND`. Passive parts have none.
  - `GROUP#name` overrides the type's group: `MODULE`, `SENSOR`, `CONTROL`, `OUTPUT`, `DISPLAY`, `DRIVER`, `BUS`
    or `PASSIVE`.
  - `RESISTOR#ohms` draws a series resistor: `220`, `1k`, `4.7k` or `1M`.
- The declaration stands alone on its line, and its value is a GPIO number or a pin name such as `A0`. Use that
  constant in the code, so the drawing and the code agree.

## Part types

- Output: `LED`, `RGB_LED`, `IR_LED`, `LED_STRIP`, `NEOPIXEL`, `BUZZER`, `ACTIVE_BUZZER`, `PASSIVE_BUZZER`, `SPEAKER`
- Sensor: `DHT11`, `DHT22`, `BMP280`, `BME280`, `AHT20`, `DS18B20`, `MPU6050`, `LDR`, `PIR`, `HC_SR04`,
  `THERMISTOR`, `HALL`, `SOIL_MOISTURE`, `WATER_LEVEL_SENSOR`, `RAIN_SENSOR`, `SOUND_SENSOR`, `MICROPHONE`, `HX711`,
  `GPS`, `IR_RECEIVER`, `GAS_SENSOR`, `SENSOR`
- Control: `BUTTON`, `SWITCH`, `DIP_SWITCH`, `TWO_WAY_SWITCH`, `ROTARY_ENCODER`, `POTENTIOMETER`, `JOYSTICK`, `KEYPAD`
- Display: `LCD`, `LCD_I2C`, `LCD1602`, `OLED`, `SSD1306`, `TFT`, `ILI9341`, `TM1637`, `7SEGMENT`
- Driver: `SERVO`, `RELAY`, `RELAY_MODULE`, `MOTOR_DRIVER`, `L298N`, `STEPPER_DRIVER`, `A4988`, `DRV8825`,
  `TRANSISTOR`, `NPN`, `PNP`, `MOSFET`
- Module: `MFRC522`, `NFC`, `SD_CARD`, `RTC`, `DS3231`, `NRF24L01`, `LORA`, `PCF8574`, `MCP23017`, `MODULE`
- Bus: `I2C`, `SPI`, `UART`, `ONEWIRE`, `CAN`, `RS485`
- Passive: `RESISTOR`, `CAPACITOR`, `DIODE`, `ZENER_DIODE`, `SCHOTTKY_DIODE`, `PHOTODIODE`, `INDUCTOR`, `FUSE`

## Check the drawing and the circuit

- The Schematic lists a malformed comment with its file, line and fix, for example "End the wiring comment with
  %-end>". Fix those before answering.
- Documented headers exist for Arduino Uno R3, Uno R4 Minima, Uno R4 WiFi, DOIT ESP32 DEVKIT V1,
  ESP32-DevKitC V4, ESP32-S3-DevKitC-1, ESP32-C3-DevKitM-1 and ESP32-C6-DevKitC-1. Other boards are drawn as
  logical GPIO pads, so tell the user to check physical positions on the board's pinout. **Ground sockets**
  chooses the board GND each part uses, and **Save diagram** writes a PNG to `Pictures/MCU Flasher Snapshots`.
- Wiring comments carry signal and ground only. In your reply, state each part's supply (3V3 or 5V). Flag LEDs
  without a series resistor, 5 V signals into 3.3 V GPIO (use a level shifter or divider), and motors, servos or
  relays powered from a GPIO or the board's regulator (use a driver and a separate supply with a common ground).
  Also flag missing I2C pull-ups and any pin `mcu-sketch-target` rules out.

---
*Generated automatically by MCU Flash GUI for MCU Flasher sketch assistants.*
