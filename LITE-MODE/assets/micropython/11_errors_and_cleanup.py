# Errors and cleanup
#
# Hardware fails in ordinary ways: a sensor is unplugged, a bus is busy.
# Catch the error you expect, keep running, and always leave the pins safe.
# Wiring (optional): an I2C sensor at 0x48 on SDA 21 / SCL 22 (ESP32-S3: SDA 8 / SCL 9).

from machine import I2C, Pin, PWM
import time

SENSOR_ADDRESS = 0x48  # A TMP102 or ADS1115, for example

i2c = I2C(0, scl=Pin(22), sda=Pin(21), freq=100_000)
led = PWM(Pin(2), freq=1000, duty_u16=0)


def read_sensor():
    """Two bytes from the sensor, or None when it does not answer."""
    try:
        return i2c.readfrom(SENSOR_ADDRESS, 2)
    except OSError as error:  # Nothing answered at that address
        print("Sensor not answering:", error)
        return None


def check_level(percent):
    if not 0 <= percent <= 100:
        raise ValueError("level must be 0-100, not " + str(percent))
    return percent


try:
    while True:
        data = read_sensor()
        if data is not None:
            print("Sensor bytes:", data)
        try:
            led.duty_u16(check_level(150) * 655)
        except ValueError as error:
            print("Rejected:", error)
        time.sleep(2)
except KeyboardInterrupt:
    print("Stopped")  # Stop in Lite, or Ctrl+C in a REPL
finally:
    led.deinit()  # Runs however the loop ends
    print("Pins released")
