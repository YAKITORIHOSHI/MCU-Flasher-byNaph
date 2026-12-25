// The PING))), the gas sensor, the clock display with Adafruit's LED Backpack and the IR receiver with IRremote.
#include <IRremote.hpp>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_LEDBackpack.h>
Adafruit_7segment clockface;
void setup() {
  Serial.begin(115200);
  // Before IRremote starts: its interrupts make pulseIn() count too little, also on a real Uno.
  pinMode(7, OUTPUT); digitalWrite(7, LOW); delayMicroseconds(2); digitalWrite(7, HIGH); delayMicroseconds(5); digitalWrite(7, LOW);
  pinMode(7, INPUT);
  Serial.print("cm "); Serial.println(pulseIn(7, HIGH, 40000) / 58);
  Serial.print("gas "); Serial.println(analogRead(A0));
  clockface.begin(0x70);
  clockface.print(1234, DEC);
  clockface.drawColon(true);
  clockface.writeDisplay();
  IrReceiver.begin(2, DISABLE_LED_FEEDBACK);
  Serial.println("ready");
}
void loop() {
  if (IrReceiver.decode()) {
    Serial.print(IrReceiver.decodedIRData.flags & IRDATA_FLAGS_IS_REPEAT ? "again " : "key ");
    Serial.println(IrReceiver.decodedIRData.command, HEX);
    IrReceiver.resume();
  }
}
