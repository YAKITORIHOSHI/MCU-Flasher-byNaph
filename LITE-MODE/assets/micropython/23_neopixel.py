# NeoPixel (WS2812) RGB LEDs: a moving rainbow
#
# Each LED takes a (red, green, blue) colour of 0-255. Set them, then write().
# A strip: data in -> GPIO 5, 5V -> VIN, GND -> GND.
# ESP32-S3-DevKitC-1's own RGB LED: PIXEL_PIN = 48 (38 on board v1.1), COUNT = 1.

from machine import Pin
import neopixel
import time

PIXEL_PIN = 5
COUNT = 8

pixels = neopixel.NeoPixel(Pin(PIXEL_PIN), COUNT)


def wheel(position):
    """A colour around the rainbow, for 0-255."""
    position %= 256
    if position < 85:
        return (255 - position * 3, position * 3, 0)
    if position < 170:
        position -= 85
        return (0, 255 - position * 3, position * 3)
    position -= 170
    return (position * 3, 0, 255 - position * 3)


def dim(colour, percent):
    return tuple(value * percent // 100 for value in colour)


offset = 0
while True:
    for index in range(COUNT):
        # 20 %: easier on the eyes and on USB power
        pixels[index] = dim(wheel(offset + index * 256 // COUNT), 20)
    pixels.write()
    offset = (offset + 4) % 256
    time.sleep_ms(30)
