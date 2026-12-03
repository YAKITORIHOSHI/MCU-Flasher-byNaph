# Capacitive touch: a wire or a coin as a button
#
# The reading changes when a finger comes near. ESP32 readings fall when touched
# and ESP32-S3 readings rise, so this compares each reading with a resting one.
# Touch pins: ESP32 0, 2, 4, 12-15, 27, 32, 33. ESP32-S3: 1-14.

from machine import Pin, TouchPad
import time

TOUCH_PIN = 4

touch = TouchPad(Pin(TOUCH_PIN))
time.sleep_ms(100)
resting = sum(touch.read() for _ in range(10)) // 10  # Measured untouched
print("Resting reading:", resting, "- now touch the pin")

was_touched = False
while True:
    value = touch.read()
    touched = abs(value - resting) > resting * 0.3
    if touched != was_touched:
        print("Touched" if touched else "Released", value)
        was_touched = touched
    time.sleep_ms(50)
