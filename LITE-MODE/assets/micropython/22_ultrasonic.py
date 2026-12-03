# HC-SR04: measure distance with ultrasound
#
# A 10 us pulse on TRIG sends a ping; ECHO stays high until the echo returns.
# Sound travels about 0.0343 cm per microsecond, there and back.
# Wiring: VCC -> 5V (VIN), GND -> GND, TRIG -> GPIO 5,
#   ECHO -> GPIO 18 through a divider (1 k to ECHO, 2 k to GND): ECHO is 5 V,
#   the board's pins take 3.3 V.

from machine import Pin, time_pulse_us
import time

trig = Pin(5, Pin.OUT, value=0)
echo = Pin(18, Pin.IN)


def distance_cm():
    trig.value(1)
    time.sleep_us(10)
    trig.value(0)
    duration = time_pulse_us(echo, 1, 30_000)  # Wait up to 30 ms, about 5 m
    if duration < 0:
        return None  # No echo: nothing in range
    return duration * 0.0343 / 2


while True:
    cm = distance_cm()
    print("Out of range" if cm is None else f"{cm:.1f} cm")
    time.sleep_ms(200)
