// Wire on an ATtiny: SDA is PB0, SCL is PB2. Lights every second page of an SSD1306.
#include <Wire.h>

const uint8_t start[] PROGMEM = {0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0, 0x40, 0x8D, 0x14, 0x20, 0,
                                 0xA1, 0xC8, 0xDA, 0x12, 0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF};

bool answers(uint8_t address) {
  Wire.beginTransmission(address);
  return Wire.endTransmission() == 0;
}

void setup() {
  pinMode(3, OUTPUT);
  pinMode(4, OUTPUT);
  Wire.begin();
  digitalWrite(3, answers(0x3C));
  digitalWrite(4, answers(0x11));
  for (uint8_t i = 0; i < sizeof start; i++) {
    Wire.beginTransmission(0x3C);
    Wire.write((uint8_t)0);
    Wire.write(pgm_read_byte(start + i));
    Wire.endTransmission();
  }
  for (int block = 0; block < 64; block++) {
    Wire.beginTransmission(0x3C);
    Wire.write((uint8_t)0x40);
    for (uint8_t i = 0; i < 16; i++) Wire.write((uint8_t)(block / 8 % 2 ? 0xFF : 0x00));
    Wire.endTransmission();
  }
}

void loop() {}
