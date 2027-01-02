"""The camera of an ESP32 board: what its sketch asks of the sensor, and how a picture goes to it.

esp32_link/camera.c is the other end, and its messages have the same numbers and order here. ``gui/pc_camera.py`` takes
the pictures, on threads of its own, so the boards' network goes on while one is made."""

from __future__ import annotations

import struct
from dataclasses import dataclass

ADDRESS = 0x400  # one that no I2C part can have
LOOK, TAKE, GET, OFF = range(4)
LENGTH = 0xFFFFFFFF
RGB565, YUV422, _YUV420, GRAYSCALE, JPEG = range(5)  # pixformat_t of esp32-camera


@dataclass(frozen=True)
class CameraPins:
    """Which GPIO each line of the sensor is on, in the names of the camera examples. -1 for a line that is not there."""
    pwdn: int
    xclk: int
    siod: int
    sioc: int
    y9: int
    y8: int
    y7: int
    y6: int
    y5: int
    y4: int
    y3: int
    y2: int
    vsync: int
    href: int
    pclk: int

    @property
    def control(self) -> tuple:
        return self.pwdn, self.xclk, self.siod, self.sioc

    @property
    def data(self) -> tuple:
        return (self.y9, self.y8, self.y7, self.y6, self.y5, self.y4, self.y3, self.y2, self.vsync, self.href, self.pclk)


AI_THINKER = CameraPins(32, 0, 26, 27, 35, 34, 39, 36, 21, 19, 18, 5, 25, 23, 22)
XIAO_SENSE = CameraPins(-1, 10, 40, 39, 48, 11, 12, 14, 16, 18, 17, 15, 38, 47, 13)


@dataclass(frozen=True)
class Shot:
    """One picture as a sketch wants it. The settings are the sensor's own numbers."""
    uid: str
    format: int
    width: int
    height: int
    room: int  # the most bytes that it may have
    quality: int = 12  # 0 is the best, 63 the smallest
    brightness: int = 0
    contrast: int = 0
    saturation: int = 0
    exposure: int = 0
    effect: int = 0
    light: int = 0
    mirror: int = 0
    flip: int = 0
    bars: int = 0


class Camera:
    """The sensor on one board. ``take`` gets a Shot and answers with a Future of its bytes."""

    def __init__(self, uid: str, pins: CameraPins | None, take):
        self.uid, self.pins, self._take = uid, pins, take
        self.on = self._sees = False
        self._number, self._picture = None, None

    def off(self) -> None:
        self.on, self._number, self._picture = False, None, None

    def transfer(self, data: bytes, wanted: int) -> bytes | None:
        """One message of the sketch. None means that no sensor answers."""
        if self.pins is None or not data:
            return None
        kind = data[0]
        if kind == LOOK:
            lines = struct.unpack("15b", data[1:16])
            self.on, self._sees = lines[:4] == self.pins.control, lines[4:] == self.pins.data
            return b"" if self.on else None
        if kind == OFF:
            self.off()
        elif kind == TAKE and self.on:
            number, shape, width, height, room, quality, *rest = struct.unpack("<BBHHIB4b5B", data[1:21])
            self._number = number
            # With a wrong data pin, the sensor answers but no picture ever comes.
            self._picture = self._take(Shot(self.uid, shape, width, height, room, quality, *rest)) if self._sees else None
        elif kind == GET and self._picture is not None and data[1] == self._number and self._picture.done():
            picture, at = self._picture.result(), int.from_bytes(data[2:6], "little")
            return len(picture).to_bytes(4, "little") if at == LENGTH else picture[at:at + wanted]
        return b""
