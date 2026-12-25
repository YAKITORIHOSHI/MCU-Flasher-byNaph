// SPI on an ATtiny: PB2 is the clock and PB1 the data out.
#include <SPI.h>

void setup() {
  pinMode(3, OUTPUT);
  SPI.begin();
}

void loop() {
  digitalWrite(3, LOW);
  SPI.transfer(0xA5);
  SPI.transfer(0x3C);
  digitalWrite(3, HIGH);
  delay(5);
}
