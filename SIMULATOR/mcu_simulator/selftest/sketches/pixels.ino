#include <Adafruit_NeoPixel.h>
Adafruit_NeoPixel ring(12, 6, NEO_GRB + NEO_KHZ800);
Adafruit_NeoPixel strip(9, 5, NEO_GRB + NEO_KHZ800);
void setup(){ ring.begin(); strip.begin(); for(int i=0;i<9;i++) strip.setPixelColor(i, i*10, 200-i, i==8?77:3); strip.show();}
int n; void loop(){ ring.clear(); ring.setPixelColor(n%12, 255, 100, 7); ring.show(); n++; delay(20);}
