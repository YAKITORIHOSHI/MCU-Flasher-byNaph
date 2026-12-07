# Skill: Serial Monitor output

- Start serial output with an explicit `Serial.begin(rate)`. The app's Serial Monitor offers 300, 600, 750,
  1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 74880, 115200, 230400, 250000, 460800, 500000, 921600,
  1000000, 1500000 and 2000000; 115200 suits most sketches.
- The phone's monitor only reads: a sketch cannot get typed input from it here. It shows plain text, so leave
  out ANSI color codes unless the user asks for them (the desktop app's monitor shows them).
- On AVR boards wrap fixed text in `F("...")` to save RAM. Keep `loop()` responsive: print without long
  blocking delays.
