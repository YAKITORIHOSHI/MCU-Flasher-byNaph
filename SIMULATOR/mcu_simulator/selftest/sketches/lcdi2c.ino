// HD44780 behind a PCF8574 at 0x27 (P0=RS P1=RW P2=E P3=backlight P4..P7=D4..D7), with the same steps as the LiquidCrystal_I2C library.
#include <Wire.h>
byte light=8;
void ex(byte v){ Wire.beginTransmission(0x27); Wire.write(v|light); Wire.endTransmission(); }
void nib(byte v){ ex(v); ex(v|4); delayMicroseconds(1); ex(v); delayMicroseconds(50); }
void snd(byte v,byte rs){ nib((v&0xF0)|rs); nib((v<<4)|rs); }
void cmd(byte v){ snd(v,0);} void wr(byte v){ snd(v,1);} void str(const char*s){ while(*s) wr(*s++);}
void at(byte c,byte r){ static const byte o[]={0,0x40,20,0x40+20}; cmd(0x80|(c+o[r])); }
void setup(){ Wire.begin(); delay(50); ex(0); delay(10); nib(0x30); delayMicroseconds(4500); nib(0x30); delayMicroseconds(4500); nib(0x30); delayMicroseconds(150); nib(0x20);
 cmd(0x28); cmd(0x0C); cmd(0x01); delay(2); cmd(0x06);
 cmd(0x40|(1<<3)); static const byte g[]={0,10,31,31,14,4,0,0}; for(byte i=0;i<8;i++) wr(g[i]);
 at(0,0); str("Hello, World!"); at(0,1); str("Row two 1234567"); wr(1); at(0,2); str("Third row"); at(17,3); str("end"); }
void loop(){}
