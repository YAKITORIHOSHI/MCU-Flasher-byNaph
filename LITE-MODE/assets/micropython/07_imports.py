# Types of imports
#
# Built-in modules come with the firmware. Your own modules are other .py files
# in this sketch folder, beside main.py; Lite uploads them together.

# 1. A whole module: write its name before what you use from it.
import time

time.sleep_ms(10)

# 2. Chosen names from a module: use them directly.
from machine import Pin, ADC  # Pin(...) and ADC(...) now work without "machine."

# 3. A module under a shorter name.
import machine as mcu

print("CPU:", mcu.freq() // 1_000_000, "MHz")

# 4. const(): a number fixed when the file compiles; faster and uses no RAM.
from micropython import const

LED_PIN = const(2)
led = Pin(LED_PIN, Pin.OUT)

# 5. A module that may be missing: older firmware named some with a "u" (ujson).
try:
    import json
except ImportError:
    import ujson as json

print(json.dumps({"led": LED_PIN}))

# 6. Your own module. Create helpers.py beside main.py containing:
#        def greet(name):
#            return "Hello, " + name
try:
    from helpers import greet

    print(greet("MicroPython"))
except ImportError:
    print("Add helpers.py to this sketch to try your own module.")


# 7. Import inside a function: the module loads only when it first runs.
def free_memory():
    import gc

    gc.collect()
    return gc.mem_free()


print("Free memory:", free_memory(), "bytes")

# 8. What a module and the firmware offer.
import sys

print(sys.implementation.name, sys.platform)  # micropython esp32
print([name for name in dir(mcu) if not name.startswith("_")])
help("modules")  # Every built-in module
