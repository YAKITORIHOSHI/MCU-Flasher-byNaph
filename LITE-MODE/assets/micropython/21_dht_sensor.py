# DHT11 or DHT22: temperature and humidity
#
# Wiring: data -> GPIO 4 (with a 10 k pull-up to 3V3 unless the module has one),
# VCC -> 3V3, GND -> GND. Read a DHT22 at most every 2 s and a DHT11 every 1 s.

import dht
from machine import Pin
import time

sensor = dht.DHT22(Pin(4))  # dht.DHT11(Pin(4)) for the blue DHT11

while True:
    try:
        sensor.measure()
        print(f"{sensor.temperature():.1f} C   {sensor.humidity():.1f} %RH")
    except OSError:
        print("No reading: check the wiring and the pull-up resistor.")
    time.sleep(2)
