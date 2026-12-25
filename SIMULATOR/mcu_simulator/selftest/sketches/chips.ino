// A 555 on pin 8 and a PCF8574 at 0x25 with a button at P0 and an LED at P1, over the Wire library.
#include <Wire.h>
void setup() {
  Serial.begin(115200);
  Wire.begin();
  pinMode(8, INPUT);
}
void loop() {
  static byte turn = 0;
  Wire.beginTransmission(0x25);
  Wire.write(++turn & 1 ? 0xFD : 0xFF);  // P1 LOW lights the LED, P0 stays an input
  byte error = Wire.endTransmission();
  Wire.requestFrom(0x25, 1);
  byte seen = Wire.read();
  Serial.print(error);
  Serial.print(' ');
  Serial.print(seen, BIN);
  Serial.print(' ');
  Serial.print(pulseIn(8, HIGH, 200000UL));
  Serial.print(' ');
  Serial.println(pulseIn(8, LOW, 200000UL));
  delay(20);
}
