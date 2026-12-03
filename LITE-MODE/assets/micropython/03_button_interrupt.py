# Interrupt: react to a button without checking it in a loop
#
# The handler runs the moment the pin falls. Keep it short; micropython.schedule()
# then runs the real work as normal code.
# Wiring: the BOOT button on GPIO 0, or GPIO -> button -> GND.

from machine import Pin
import micropython
import time

micropython.alloc_emergency_exception_buf(100)  # Readable errors from handlers

button = Pin(0, Pin.IN, Pin.PULL_UP)
led = Pin(2, Pin.OUT)
presses = 0
last_press = 0


def on_press(pin):
    global presses
    presses += 1
    led.toggle()
    print("Button presses:", presses)


def handler(pin):
    global last_press
    now = time.ticks_ms()
    if time.ticks_diff(now, last_press) > 200:  # Ignore contact bounce
        last_press = now
        micropython.schedule(on_press, pin)


button.irq(trigger=Pin.IRQ_FALLING, handler=handler)

while True:
    time.sleep(1)  # The main program is free for other work
