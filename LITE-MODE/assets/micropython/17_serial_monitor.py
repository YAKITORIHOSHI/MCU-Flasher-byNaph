# Serial monitor: print messages and read typed commands
#
# print() writes to the USB serial port that Lite's Serial monitor shows.
# select.poll() checks for typed input without stopping the program.

import select
import sys
import time
from machine import Pin

led = Pin(2, Pin.OUT)
keyboard = select.poll()
keyboard.register(sys.stdin, select.POLLIN)

print("Type on, off or status, then press Enter.")
loops = 0
while True:
    if keyboard.poll(0):  # Has a line arrived?
        command = sys.stdin.readline().strip().lower()
        if command == "on":
            led.on()
            print("LED on")
        elif command == "off":
            led.off()
            print("LED off")
        elif command == "status":
            print("LED is", "on" if led.value() else "off")
        elif command:
            print("Unknown command:", command)
    loops += 1
    if loops % 1000 == 0:  # About every 10 s
        print("Still running")
    time.sleep_ms(10)
