#include <Adafruit_NeoPixel.h>
#include <SPI.h>
#include <Wire.h>
#include <SD.h>
#include <Adafruit_ILI9341.h>
#include <XPT2046_Touchscreen.h>

// A micro:bit with a 2.8" board, whose screen, touch layer and card are on one bus, a NeoPixel ring and an I2C display.
Adafruit_ILI9341 tft(16, 8, 12);  // CS, DC, RESET
XPT2046_Touchscreen ts(2);        // T_CS
Adafruit_NeoPixel ring(12, 0, NEO_GRB + NEO_KHZ800);

void setup() {
  Serial.begin(115200);
  tft.begin();
  tft.setRotation(1);
  Serial.print("id "); Serial.print(tft.readcommand8(0xD3, 2), HEX); Serial.println(tft.readcommand8(0xD3, 3), HEX);
  tft.fillScreen(ILI9341_BLUE);
  tft.fillRect(0, 0, 20, 10, ILI9341_RED);
  ts.begin();
  ts.setRotation(1);
  if (SD.begin(1)) {
    File file = SD.open("note.txt", FILE_WRITE);
    file.print("hello");
    file.close();
    file = SD.open("note.txt");
    Serial.print("card "); Serial.println(file.size());
    file.close();
  } else Serial.println("no card");
  Wire.begin();
  Wire.beginTransmission(0x3C);
  Serial.print("display "); Serial.println(Wire.endTransmission());
  ring.begin();
  for (int i = 0; i < 12; i++) ring.setPixelColor(i, i * 10, 200 - i, 7);
  ring.show();
  Serial.println("ready");
}

void loop() {
  if (ts.touched()) {
    TS_Point p = ts.getPoint();
    int x = map(p.x, 240, 3860, 0, 320), y = map(p.y, 240, 3860, 0, 240);
    tft.fillCircle(x, y, 4, ILI9341_WHITE);
    Serial.print("touch "); Serial.print(x); Serial.print(' '); Serial.println(y);
    delay(200);
  }
}
