// Writes and reads the EEPROM, in bytes and in a longer value, and reads A0 in 10 bits and in 8
#include <EEPROM.h>

void setup() {
  Serial.begin(115200);
  EEPROM.write(3, 42);
  EEPROM.write(4, 7);
  EEPROM.put(100, 123456789L);
  long stored = 0;
  EEPROM.get(100, stored);
  Serial.print(EEPROM.read(3));
  Serial.print(' ');
  Serial.print(EEPROM.read(4));
  Serial.print(' ');
  Serial.print(EEPROM.read(5));
  Serial.print(' ');
  Serial.print(stored);
  Serial.print(' ');
  Serial.print(analogRead(A0));
  ADMUX |= _BV(ADLAR);
  ADCSRA |= _BV(ADSC);
  while (ADCSRA & _BV(ADSC)) {}
  Serial.print(' ');
  Serial.println(ADCH);
}

void loop() {}
