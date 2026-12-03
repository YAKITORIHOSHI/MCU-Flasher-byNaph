# Digital Write: blink an LED
#
# value(1) drives the pin to 3.3 V and value(0) to 0 V.
# Wiring: ESP32 DevKit boards have a blue LED on GPIO 2. For your own LED:
#   GPIO -> 220 ohm resistor -> LED long leg; LED short leg -> GND.
# ESP32-S3-DevKitC-1 has no plain LED: wire one to a free pin, such as 4.

from machine import Pin
import time

LED_PIN = 2

led = Pin(LED_PIN, Pin.OUT)

while True:
    led.value(1)  # On
    time.sleep_ms(500)
    led.value(0)  # Off
    time.sleep_ms(500)
    # led.on(), led.off() and led.toggle() do the same.
