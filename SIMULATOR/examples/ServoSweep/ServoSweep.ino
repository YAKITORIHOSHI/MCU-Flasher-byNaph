#include <Servo.h>

Servo motor;

void setup() {
    motor.attach(9);
    motor.write(0);
    delay(400);
}

void loop() {
    for (int angle = 0; angle <= 180; angle += 2) {
        motor.write(angle);
        delay(20);
    }
    for (int angle = 178; angle > 0; angle -= 2) {
        motor.write(angle);
        delay(20);
    }
}
