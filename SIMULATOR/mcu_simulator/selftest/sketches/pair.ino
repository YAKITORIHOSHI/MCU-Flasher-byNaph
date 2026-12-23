// Two Unos: the one with D12 to GND sends a 1500 us pulse and text on D3, the other reads both on D2.
#include <SoftwareSerial.h>
SoftwareSerial text(4, 5);  // RX, TX
bool sender;

void setup() {
  pinMode(12, INPUT_PULLUP);
  pinMode(2, INPUT);
  sender = digitalRead(12) == LOW;
  if (sender) pinMode(3, OUTPUT);
  Serial.begin(115200);
  text.begin(9600);
}

void loop() {
  if (sender) {
    digitalWrite(3, HIGH);
    delayMicroseconds(1500);
    digitalWrite(3, LOW);
    text.println("ping");
    Serial.println("sent");
    delay(20);
  } else {
    unsigned long width = pulseIn(2, HIGH, 100000);
    text.setTimeout(30);
    String line = text.readStringUntil('\n');
    line.trim();
    Serial.print(width);
    Serial.print(' ');
    Serial.println(line);
  }
}
