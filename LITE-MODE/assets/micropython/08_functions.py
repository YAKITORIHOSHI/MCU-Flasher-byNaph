# Functions for an MCU
#
# A function names a piece of work, so the main loop stays short and readable.

from machine import Pin
import time

led = Pin(2, Pin.OUT)


# Parameters with defaults: blink(led), or blink(led, times=5, delay_ms=100).
def blink(pin, times=3, delay_ms=200):
    for _ in range(times):
        pin.on()
        time.sleep_ms(delay_ms)
        pin.off()
        time.sleep_ms(delay_ms)


# A return value: Arduino's map() in MicroPython.
def scale(value, in_min, in_max, out_min, out_max):
    return (value - in_min) * (out_max - out_min) // (in_max - in_min) + out_min


# Any number of arguments in, several results out as a tuple.
def stats(*readings):
    return min(readings), max(readings), sum(readings) / len(readings)


# A function that makes functions: each counter keeps its own count.
def make_counter():
    count = 0

    def step():
        nonlocal count
        count += 1
        return count

    return step


# A short function kept in a variable.
to_volts = lambda raw: raw * 3.3 / 65535

blink(led)
blink(led, times=2, delay_ms=80)
print("50 of 0-100 on 0-255:", scale(50, 0, 100, 0, 255))
low, high, mean = stats(512, 498, 530, 505)
print("min", low, "max", high, "mean", mean)
loops = make_counter()
loops()
print("Counted:", loops())
print("32768 is", to_volts(32768), "V")
