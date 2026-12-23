#include <Servo.h>
Servo a,b; void setup(){ Serial.begin(115200); a.attach(9); b.attach(10); a.write(150); b.write(30); Serial.println("ready"); } void loop(){}
