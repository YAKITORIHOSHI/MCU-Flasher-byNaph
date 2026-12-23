const uint8_t fadePin = 6;
int brightness = 0;
int step = 5;

void setup() {
    pinMode(fadePin, OUTPUT);
    pinMode(LED_BUILTIN, OUTPUT);
}

void loop() {
    analogWrite(fadePin, brightness);

    // The Uno's built-in LED is on D13 and needs software PWM.
    const unsigned int period = 1020;
    const unsigned int onTime = brightness * 4;
    for (int pulse = 0; pulse < 20; ++pulse) {
        if (onTime) {
            digitalWrite(LED_BUILTIN, HIGH);
            delayMicroseconds(onTime);
        }
        if (onTime < period) {
            digitalWrite(LED_BUILTIN, LOW);
            delayMicroseconds(period - onTime);
        }
    }

    brightness += step;
    if (brightness == 0 || brightness == 255) {
        step = -step;
    }
}
