# Skill: Serial Monitor output

- Start serial output with an explicit `Serial.begin(rate)`. The app's Serial Monitor offers 300, 600, 750,
  1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 74880, 115200, 230400, 250000, 460800, 500000, 921600,
  1000000, 1500000 and 2000000; 115200 suits most sketches.
- An ESP8266 sends a startup message at 74880 baud at every reset, whatever rate the sketch uses. The monitor shows
  `[ESP8266 startup message skipped: ...]` in its place: no fault, and no reason to change the sketch's rate.
- **Send** in the monitor types one line to the board, ending in CRLF unless the user picks another ending: read it
  with `Serial.readStringUntil('\n')` and `trim()` it. The monitor shows ANSI colors; use them sparingly.
- On AVR boards wrap fixed text in `F("...")` to save RAM. Keep `loop()` responsive: print without long
  blocking delays.
