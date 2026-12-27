// The micro:bit of test_microbit.py. Pins: 0 potentiometer, 1 LED with PWM, 2 interrupt from 8, 12 pull-up, 14 and 15 joined.
#include <SPI.h>
#include <Wire.h>

const byte ROWS[] = {26, 27, 28}, COLUMNS[] = {3, 4, 10, 23, 24, 25, 9, 7, 6};
volatile unsigned int edges = 0;
void count() { edges++; }

int device(byte address, byte reg) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  if (Wire.endTransmission(false)) return -1;
  Wire.requestFrom(address, (byte)1);
  return Wire.available() ? Wire.read() : -2;
}

void setup() {
  Serial.begin(115200);
  Serial.println("start");
  pinMode(5, INPUT);
  pinMode(11, INPUT);
  pinMode(12, INPUT_PULLUP);
  pinMode(8, OUTPUT);
  pinMode(2, INPUT);
  attachInterrupt(digitalPinToInterrupt(2), count, RISING);
  for (int i = 0; i < 5; i++) {
    digitalWrite(8, HIGH);
    delayMicroseconds(200);
    digitalWrite(8, LOW);
    delayMicroseconds(200);
  }
  Serial.print("edges ");
  Serial.println(edges);
  Wire.begin();
  Serial.print("found");
  for (byte address = 8; address < 120; address++) {
    Wire.beginTransmission(address);
    if (Wire.endTransmission() == 0) {
      Serial.print(' ');
      Serial.print(address, HEX);
    }
  }
  Serial.println();
  Serial.print("who ");
  Serial.print(device(0x1D, 0x0D), HEX);
  Serial.print(' ');
  Serial.println(device(0x0E, 0x07), HEX);
  unsigned long before = micros();
  delay(50);
  Serial.print("delay ");
  Serial.println((micros() - before) / 1000);
  SPI.begin();
  SPI.beginTransaction(SPISettings(4000000, MSBFIRST, SPI_MODE0));
  Serial.print("spi");
  for (byte value = 0x31; value < 0x34; value++) {
    Serial.print(' ');
    Serial.print(SPI.transfer(value), HEX);
  }
  Serial.println();
  SPI.endTransaction();
  analogWrite(1, 64);
  for (byte pin : ROWS) pinMode(pin, OUTPUT);
  for (byte pin : COLUMNS) pinMode(pin, OUTPUT);
}

unsigned long told = 0;
void loop() {
  for (byte row : ROWS) {  // light the first column of each row, which are three corners of a triangle
    for (byte other : ROWS) digitalWrite(other, LOW);
    for (byte column : COLUMNS) digitalWrite(column, HIGH);
    digitalWrite(COLUMNS[0], LOW);
    digitalWrite(row, HIGH);
    delay(2);
  }
  if (millis() - told >= 100) {
    told = millis();
    Serial.print("pot ");
    Serial.print(analogRead(0));
    Serial.print(" A");
    Serial.print(digitalRead(5));
    Serial.print(" B");
    Serial.print(digitalRead(11));
    Serial.print(" up");
    Serial.println(digitalRead(12));
  }
  while (Serial.available()) Serial.write(Serial.read() + 1);
}
