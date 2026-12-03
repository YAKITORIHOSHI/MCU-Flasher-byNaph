# Analog Write: fade an LED with PWM
#
# PWM switches the pin on and off a thousand times a second; the share of time
# it is on (the duty cycle) sets the brightness. duty_u16: 0 is off, 65535 is full.
# Wiring: as in Digital Write. Any output pin can do PWM.

from machine import Pin, PWM
import time

LED_PIN = 2

pwm = PWM(Pin(LED_PIN), freq=1000, duty_u16=0)

try:
    while True:
        for duty in range(0, 65536, 1024):  # Brighter
            pwm.duty_u16(duty)
            time.sleep_ms(10)
        for duty in range(65535, -1, -1024):  # Dimmer
            pwm.duty_u16(duty)
            time.sleep_ms(10)
finally:
    pwm.deinit()  # Release the pin when the program stops
