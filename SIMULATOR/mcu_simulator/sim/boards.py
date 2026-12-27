"""Every board whose processor runs inside the simulator, by its key in a project."""

from .arm.nrf51 import MicroBit, MicroBitAlone
from .avr.attiny import AVR_BOARDS

CHIP_BOARDS = {**AVR_BOARDS, "microbit": MicroBitAlone, "microbit-breakout": MicroBit}
