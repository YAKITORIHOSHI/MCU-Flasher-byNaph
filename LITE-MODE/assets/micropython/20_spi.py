# SPI: exchange bytes with a fast device (display, SD card, sensor)
#
# The board sends a byte on MOSI while it receives one on MISO, timed by SCK.
# CS (chip select) goes low to talk to one device.
# Wiring (ESP32): SCK 18, MOSI 23, MISO 19, CS 5.
#   ESP32-S3: SCK 12, MOSI 11, MISO 13, CS 10.
# No device? Connect MOSI to MISO and read back what you send.

from machine import SPI, Pin
import time

spi = SPI(1, baudrate=1_000_000, polarity=0, phase=0, sck=Pin(18), mosi=Pin(23), miso=Pin(19))
cs = Pin(5, Pin.OUT, value=1)  # High: no device selected

send = bytearray(b"\x9f\x00\x00\x00")  # 0x9F asks many flash chips for their ID
receive = bytearray(len(send))

while True:
    cs.value(0)
    try:
        spi.write_readinto(send, receive)
    finally:
        cs.value(1)
    print("Sent", send, "received", receive)
    time.sleep(2)
