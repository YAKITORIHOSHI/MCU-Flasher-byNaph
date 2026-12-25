// GMT130-V1.0 (ST7789, no CS pin) on SCK=13 MOSI=11 DC=10 RES=9, with the same steps as the ST7789 libraries.
#include <SPI.h>
void ex(byte v,byte dc){ digitalWrite(10,dc); SPI.transfer(v); }
void cmd(byte v){ ex(v,0);} void dat(byte v){ ex(v,1);} void word16(unsigned v){ dat(v>>8); dat(v); }
void area(int x,int y,int w,int h){ cmd(0x2A); word16(x); word16(x+w-1); cmd(0x2B); word16(y); word16(y+h-1); cmd(0x2C); }
void box(int x,int y,int w,int h,unsigned c){ area(x,y,w,h); for(long i=(long)w*h;i--;) word16(c); }
void setup(){ pinMode(10,OUTPUT); pinMode(9,OUTPUT); SPI.begin(); SPI.beginTransaction(SPISettings(8000000,MSBFIRST,SPI_MODE3));
 digitalWrite(9,LOW); delay(1); digitalWrite(9,HIGH); delay(5); cmd(0x01); delay(5); cmd(0x11); delay(5);
 cmd(0x3A); dat(0x55); cmd(0x36); dat(0); cmd(0x21); cmd(0x29);
 box(10,20,3,2,0xF800); // red, upright
 cmd(0x36); dat(0xC0); box(0,80,1,1,0x07E0); // green, first dot upside down
 cmd(0x36); dat(0x60); box(5,0,2,1,0x001F); // blue, on its side
 cmd(0x36); dat(0x08); box(0,0,1,1,0xF800); // red and blue swapped
 cmd(0x3A); dat(0x66); cmd(0x36); dat(0); area(100,100,1,1); dat(0xFC); dat(0xFC); dat(0); } // yellow, 18 bits
void loop(){}
