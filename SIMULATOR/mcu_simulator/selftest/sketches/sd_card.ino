#include <SPI.h>
#include <SD.h>

// Counts its starts in a file, writes a second one of 2 KB, reads both back and lists what is on the card.
void setup() {
  Serial.begin(115200);
  if (!SD.begin(10)) { Serial.println("no card"); return; }
  File log = SD.open("starts.txt", FILE_WRITE);
  log.println("started");
  log.close();
  SD.remove("data.bin");
  File data = SD.open("data.bin", FILE_WRITE);
  for (int i = 0; i < 2048; i++) data.write((uint8_t)(i * 7));
  data.close();
  int wrong = 0, count = 0;
  data = SD.open("data.bin");
  while (data.available()) if (data.read() != (uint8_t)(count++ * 7)) wrong++;
  data.close();
  int lines = 0;
  log = SD.open("starts.txt");
  while (log.available()) if (log.read() == '\n') lines++;
  log.close();
  Serial.print("starts "); Serial.print(lines);
  Serial.print(" bytes "); Serial.print(count);
  Serial.print(" wrong "); Serial.println(wrong);
  File root = SD.open("/");
  while (File entry = root.openNextFile()) {
    Serial.print(entry.name()); Serial.print(' '); Serial.println(entry.size());
    entry.close();
  }
  Serial.println("done");
}

void loop() {}
