// The watchdog wakes the ATtiny from power-down once a second.
#include <avr/sleep.h>
#include <avr/wdt.h>

volatile byte wakes;

ISR(WDT_vect) {
  wakes++;
  WDTCR |= _BV(WDIE);
}

void setup() {
  pinMode(3, OUTPUT);
  WDTCR = _BV(WDCE) | _BV(WDE);
  WDTCR = _BV(WDIE) | _BV(WDP2) | _BV(WDP1);
  set_sleep_mode(SLEEP_MODE_PWR_DOWN);
}

void loop() {
  digitalWrite(3, wakes & 1);
  sleep_mode();
}
