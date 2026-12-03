# I2C: find the devices on the bus
#
# Each I2C device answers at its own address. Common ones: 0x3C OLED display,
# 0x68 MPU6050 or DS3231 clock, 0x76 or 0x77 BME280.
# Wiring: SDA -> GPIO 21, SCL -> GPIO 22, VCC -> 3V3, GND -> GND.
# ESP32-S3: SDA 8 and SCL 9, or any free pins.

from machine import I2C, Pin
import time

i2c = I2C(0, scl=Pin(22), sda=Pin(21), freq=400_000)

while True:
    devices = i2c.scan()
    if devices:
        print("Found:", ", ".join(hex(address) for address in devices))
    else:
        print("No I2C devices. Check the wiring and the 3V3 supply.")
    time.sleep(3)

# Read register 0x75 of the device at 0x68:   i2c.readfrom_mem(0x68, 0x75, 1)[0]
# Write 0 to its register 0x6B:               i2c.writeto_mem(0x68, 0x6B, b"\x00")
