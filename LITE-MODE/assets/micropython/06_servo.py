# Servo: set a hobby servo's angle with a 50 Hz pulse
#
# The pulse width sets the angle: about 0.5 ms is 0 degrees and 2.5 ms is 180.
# Wiring: brown or black -> GND, red -> 5V (VIN), orange or yellow (signal) -> GPIO 13.
# Power bigger servos from their own 5 V supply and join its GND to the board's GND.

from machine import Pin, PWM
import time

SERVO_PIN = 13
MIN_US, MAX_US = 500, 2500  # Your servo's datasheet may give other limits

servo = PWM(Pin(SERVO_PIN), freq=50)


def set_angle(degrees):
    degrees = max(0, min(180, degrees))
    pulse_us = MIN_US + (MAX_US - MIN_US) * degrees // 180
    servo.duty_ns(pulse_us * 1000)


try:
    while True:
        for angle in (0, 90, 180, 90):
            set_angle(angle)
            print("Angle:", angle)
            time.sleep(1)
finally:
    servo.deinit()
