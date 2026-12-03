# Hardware timer: call a function at a fixed rate
#
# The timer calls the function by itself, so the main loop stays free.
# Keep callbacks short. ESP32 and ESP32-S3 have hardware timers 0 to 3.

from machine import Pin, Timer
import time

led = Pin(2, Pin.OUT)
ticks = 0


def tick(timer):
    global ticks
    ticks += 1
    led.toggle()


blinker = Timer(0)
blinker.init(period=250, mode=Timer.PERIODIC, callback=tick)  # Every 250 ms

once = Timer(1)
once.init(period=3000, mode=Timer.ONE_SHOT, callback=lambda timer: print("Three seconds passed"))

try:
    while True:
        print("Timer calls:", ticks)
        time.sleep(1)
finally:
    blinker.deinit()
    once.deinit()
