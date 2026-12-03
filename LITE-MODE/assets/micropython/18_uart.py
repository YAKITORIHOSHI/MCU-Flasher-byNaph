# UART: talk to another serial device (GPS, a module, another board)
#
# Wiring: board TX (GPIO 17) -> device RX, board RX (GPIO 16) <- device TX, GND <-> GND.
# No device? Connect GPIO 17 to GPIO 16 and read back what you send.
# ESP32-S3: any free pins, such as tx=17, rx=18.
# UART 0 is the USB connection to Lite; use 1 or 2 for devices.

from machine import UART
import time

uart = UART(2, baudrate=9600, tx=17, rx=16, timeout=100)

count = 0
while True:
    uart.write("ping %d\n" % count)
    count += 1
    time.sleep_ms(100)
    if uart.any():  # Bytes waiting?
        print("Received:", uart.readline())
    time.sleep(1)
