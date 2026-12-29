// Two ways to read a grid of keys, as people write them. The one on pins 9 to 2 uses the library Keypad 3.1.1, which leaves
// a column loose between two looks. The one on A0 to A3 and 10 to 13 drives every column all the time.
#include <Keypad.h>

#ifdef NRF51
byte rowPins[4] = {0, 1, 2, 8}, colPins[4] = {12, 13, 14, 16};
#else
byte rowPins[4] = {9, 8, 7, 6}, colPins[4] = {5, 4, 3, 2};
const byte ROWS[4] = {A0, A1, A2, A3}, COLS[4] = {10, 11, 12, 13};
unsigned before = 0;
#endif
char keys[4][4] = {{'1', '2', '3', 'A'}, {'4', '5', '6', 'B'}, {'7', '8', '9', 'C'}, {'*', '0', '#', 'D'}};
Keypad keypad(makeKeymap(keys), rowPins, colPins, 4, 4);

void setup() {
  Serial.begin(9600);
#ifndef NRF51
  for (byte row : ROWS) pinMode(row, INPUT_PULLUP);
  for (byte col : COLS) {
    pinMode(col, OUTPUT);
    digitalWrite(col, HIGH);
  }
#endif
  Serial.println("ready");
}

void loop() {
  if (keypad.getKeys())
    for (byte i = 0; i < LIST_MAX; i++)
      if (keypad.key[i].stateChanged && (keypad.key[i].kstate == PRESSED || keypad.key[i].kstate == RELEASED)) {
        Serial.print(keypad.key[i].kstate == PRESSED ? '+' : '-');
        Serial.println(keypad.key[i].kchar);
      }
#ifndef NRF51
  unsigned now = 0;
  for (byte col = 0; col < 4; col++) {
    digitalWrite(COLS[col], LOW);
    for (byte row = 0; row < 4; row++)
      if (digitalRead(ROWS[row]) == LOW) now |= 1u << (4 * row + col);
    digitalWrite(COLS[col], HIGH);
  }
  if (now != before) {
    Serial.print("S");
    for (byte key = 0; key < 16; key++)
      if (now >> key & 1) {
        Serial.print(' ');
        Serial.print(key + 1);
      }
    Serial.println();
  }
  before = now;
#endif
  delay(5);
}
