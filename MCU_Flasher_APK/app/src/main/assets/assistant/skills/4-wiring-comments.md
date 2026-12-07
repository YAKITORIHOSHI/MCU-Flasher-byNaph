# Skill: wiring comments

MCU Flasher's desktop **Schematic** tab draws the circuit from wiring comments, so give every pin a part uses one,
and keep it in step with the code. Put the tag in a `//` comment after a `#define` or `const` pin declaration
that stands alone on its line, and use that constant in the code:

```cpp
#define LED_PIN 21        // <start-%LED%OUTPUT%RESISTOR#220%-end>
#define BUTTON_PIN 18     // <start-%BUTTON%INPUT_PULLUP%-end>
#define DHT_PIN 4         // <start-%DHT22%INOUT%PIN#DATA%-end>
const int SERVO_PIN = 19; // <start-%SERVO%PWM%-end>
#define OLED_SDA 16       // <start-%OLED%INOUT%ID#screen%PIN#SDA%-end>
#define OLED_SCL 17       // <start-%OLED%OUTPUT%ID#screen%PIN#SCL%-end>
```

The tag is `<start-%TYPE%MODE%OPTION#value%-end>`:
- TYPE names the part, for example LED, RGB_LED, NEOPIXEL, BUZZER, DHT11, DHT22, BMP280, BME280, DS18B20,
  MPU6050, LDR, PIR, HC_SR04, POTENTIOMETER, BUTTON, SWITCH, ROTARY_ENCODER, JOYSTICK, KEYPAD, LCD_I2C, OLED,
  SSD1306, TFT, TM1637, SERVO, RELAY, L298N, A4988, MOSFET, MFRC522, SD_CARD, DS3231, NRF24L01, LORA. Spaces and
  hyphens become `_`; an unknown type is drawn as a module.
- MODE matches the code: INPUT, INPUT_PULLUP, INPUT_PULLDOWN, ANALOG, OUTPUT, OUTPUT_OPEN_DRAIN, PWM, or INOUT
  for data lines.
- Options, each at most once: `ID#name` joins several pins into one part (give every pin of a module the same
  ID); `PIN#label` names the part's terminal (SDA, SCL, DATA, SS, D/C, IN1...); `GND#label` names its ground
  terminal, or `GND#NONE`; `RESISTOR#ohms` draws a series resistor (220, 1k, 4.7k, 1M).
