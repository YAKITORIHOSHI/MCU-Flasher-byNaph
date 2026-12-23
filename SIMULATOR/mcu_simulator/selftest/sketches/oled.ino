#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
Adafruit_SSD1306 d(128, 64, &Wire, -1);
void setup(){ Serial.begin(115200); bool ok=d.begin(SSD1306_SWITCHCAPVCC,0x3C); Serial.println(ok?"OK":"NO"); d.clearDisplay(); d.fillRect(0,0,8,8,SSD1306_WHITE); d.drawPixel(127,63,SSD1306_WHITE); d.setTextColor(SSD1306_WHITE); d.setCursor(20,20); d.print("Hi"); d.display(); Serial.println("drawn"); }
void loop(){ static bool inv=false; delay(100); d.invertDisplay(inv=!inv); if(!inv) delay(200); }
