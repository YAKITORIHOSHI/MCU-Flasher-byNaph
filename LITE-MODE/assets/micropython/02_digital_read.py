# Digital Read: light the LED while a button is held
#
# PULL_UP holds the input at 1; pressing the button connects it to GND (0).
# Wiring: the BOOT button of ESP32 and ESP32-S3 DevKit boards is GPIO 0.
#   An external button: GPIO -> button -> GND.

from machine import Pin
import time

BUTTON_PIN = 0
LED_PIN = 2

button = Pin(BUTTON_PIN, Pin.IN, Pin.PULL_UP)
led = Pin(LED_PIN, Pin.OUT)

was_pressed = False
while True:
    pressed = button.value() == 0
    led.value(pressed)  # True and False work as 1 and 0
    if pressed != was_pressed:  # Report changes only
        print("Pressed" if pressed else "Released")
        was_pressed = pressed
    time.sleep_ms(20)  # Reading every 20 ms also skips most contact bounce
