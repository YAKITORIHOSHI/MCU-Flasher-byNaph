// ATtiny25/45/85 at 16 MHz (PLL): timers, analog in and out, EEPROM, an interrupt and the core's own Serial.
// Serial sends on PB0 and listens on PB1.
#include <EEPROM.h>

volatile byte presses;

void pressed() { presses++; }

void setup() {
  EEPROM.put(0, analogRead(A2));
  pinMode(3, OUTPUT);
  pinMode(2, INPUT_PULLUP);
  attachInterrupt(0, pressed, FALLING);
  analogWrite(4, 64);
  Serial.begin(9600);
  Serial.print("Hi");
}

void loop() {
  digitalWrite(3, millis() / 100 % 4 == 1);
  EEPROM.update(2, presses);
  if (Serial.available()) Serial.write(Serial.read() + 1);
}
