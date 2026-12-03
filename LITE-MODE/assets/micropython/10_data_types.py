# Data types on an MCU
#
# MicroPython has Python's types; bytes, bytearray and const() suit hardware work.

from micropython import const
import struct

LED_PIN = const(2)  # const: a whole number fixed at compile time
count = 42  # int: whole numbers
volts = 3.3  # float: decimal numbers
name = "ESP32"  # str: text
ready = True  # bool: True or False
nothing = None  # None: no value yet

readings = [512, 498, 530]  # list: a sequence you can change
pins = (2, 4, 5)  # tuple: a fixed sequence
config = {"led": 2, "baud": 115200}  # dict: values by key
addresses = {0x3C, 0x68}  # set: unique values

data = b"\x01\x02\xff"  # bytes: fixed raw bytes, such as a sensor command
buffer = bytearray(4)  # bytearray: bytes you can change; reuse it instead of allocating
buffer[0] = 0xA5

print(type(count), type(volts), type(name), type(readings), type(config))
print("hex", hex(255), "binary", bin(5), "from text", int("1F", 16), float("2.5"))
print(f"{name} runs at {volts:.1f} V with {len(readings)} readings")
readings.append(505)
config["led"] = LED_PIN
print(readings, config, 0x3C in addresses, pins[0], ready, nothing, data, buffer)

# struct turns numbers into bytes and back, as sensors and protocols send them.
packet = struct.pack("<hf", -12, 23.5)  # Little-endian: a short and a float
print(packet, struct.unpack("<hf", packet))
print(int.from_bytes(b"\x01\x00", "little"), (258).to_bytes(2, "big"))
