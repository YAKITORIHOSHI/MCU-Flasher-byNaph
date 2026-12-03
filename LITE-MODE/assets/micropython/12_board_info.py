# Board information: chip, memory, storage and the last reset

import binascii
import gc
import machine
import os
import sys

print("MicroPython", sys.implementation.version, "on", sys.platform)
print("Firmware:", os.uname().version)
print("Board:", os.uname().machine)
print("CPU:", machine.freq() // 1_000_000, "MHz")

gc.collect()
print("RAM free:", gc.mem_free(), "of", gc.mem_free() + gc.mem_alloc(), "bytes")
print("Unique ID:", binascii.hexlify(machine.unique_id()).decode())

fs = os.statvfs("/")
print("Files:", fs[0] * fs[2] // 1024, "KiB,", fs[0] * fs[3] // 1024, "KiB free")

causes = {
    machine.PWRON_RESET: "power on",
    machine.HARD_RESET: "reset button",
    machine.WDT_RESET: "watchdog",
    machine.DEEPSLEEP_RESET: "deep sleep wake",
    machine.SOFT_RESET: "soft reset",
}
print("Last reset:", causes.get(machine.reset_cause(), machine.reset_cause()))
