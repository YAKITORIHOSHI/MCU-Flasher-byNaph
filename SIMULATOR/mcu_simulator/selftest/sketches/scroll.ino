#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
Adafruit_SSD1306 d(128, 32, &Wire, -1);
void setup(){ d.begin(SSD1306_SWITCHCAPVCC,0x3C); d.clearDisplay(); d.fillRect(0,0,4,8,SSD1306_WHITE); d.display(); d.startscrollright(0,0x0F); delay(300); d.stopscroll(); }
void loop(){}
