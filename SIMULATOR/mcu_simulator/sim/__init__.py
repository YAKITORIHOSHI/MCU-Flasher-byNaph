"""MCU Simulator engine package.

Framework-free simulation core: AVR CPU emulation, peripherals, pin nets and
part models. Nothing in this package imports Qt, so it can be tested headless
and reused by other front-ends later (ESP32/QEMU engine plugs in beside it).
"""

__version__ = "0.1.0"
