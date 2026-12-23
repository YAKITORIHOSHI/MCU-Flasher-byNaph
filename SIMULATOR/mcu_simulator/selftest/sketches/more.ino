// 74HC595 on hardware SPI (latch 10), a common-anode RGB LED on 3/5/6 through resistors, a button from 5V to 2
// with a pull-down, a 20 kHz-safe tone on 7.
#include <SPI.h>
void setup(){ Serial.begin(115200); pinMode(10,OUTPUT); pinMode(2,INPUT); SPI.begin(); SPI.beginTransaction(SPISettings(4000000,MSBFIRST,SPI_MODE0)); analogWrite(3,0); analogWrite(5,128); analogWrite(6,255); pinMode(7,OUTPUT); tone(7,4000); }
void loop(){ digitalWrite(10,LOW); SPI.transfer(0xC3); digitalWrite(10,HIGH); Serial.println(digitalRead(2)); delay(20); }
