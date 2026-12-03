# Deep sleep: save battery between measurements
#
# Deep sleep switches almost everything off; waking runs the program from the top.
# The board does not answer on USB while asleep: to upload again, hold the BOOT
# button during the 10 s awake window (or press Stop in Lite then).

import machine
from machine import Pin
import time

button = Pin(0, Pin.IN, Pin.PULL_UP)  # BOOT button

if machine.reset_cause() == machine.DEEPSLEEP_RESET:
    print("Woke from deep sleep")
else:
    print("Started after power-on or reset")

print("Measuring...")  # Read sensors or send data here

print("Awake for 10 s. Hold BOOT to stay awake for an upload.")
stay_awake = False
deadline = time.ticks_add(time.ticks_ms(), 10_000)
while time.ticks_diff(deadline, time.ticks_ms()) > 0:
    if button.value() == 0:
        stay_awake = True
        break
    time.sleep_ms(50)

if stay_awake:
    print("Staying awake. Upload your next program now.")
else:
    print("Sleeping for 20 s")
    machine.deepsleep(20_000)
