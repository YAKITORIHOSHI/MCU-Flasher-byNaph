"""This computer's camera as the eye of the camera boards.

It is open only while a running sketch has its camera on. Each picture is cut and scaled to the size that the sketch asks
for, and packed as the sensor would: JPEG in the sketch's quality, RGB565, YUV422 or grey. Nothing is kept or sent anywhere
else. Without a camera, or when somebody chooses it, the boards see a test picture."""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from PySide6.QtCore import QBuffer, QIODevice, QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QImageWriter, QPainter
from shiboken6 import delete

from gui import theme
from sim.camera import GRAYSCALE, JPEG, RGB565, YUV422, Shot

TEST = "test"  # the choice of the test picture
WITHIN = 3.5  # seconds for the first picture of a camera. The sketch gives up after four
STALE = 1.0  # seconds without a new picture after which the camera is stuck
BARS = ("#ffffff", "#ffff00", "#00ffff", "#00ff00", "#ff00ff", "#ff0000", "#0000ff", "#000000")
LIGHTS = {1: (1.0, .96, .9), 2: (1.0, .95, .84), 3: (.84, .95, 1.0), 4: (.72, .88, 1.0)}  # sunny, cloudy, office, home
TINTS = {3: (1.0, .55, .55), 4: (.55, 1.0, .55), 5: (.55, .6, 1.0), 6: (1.0, .86, .66)}  # red, green, blue, sepia


def _table(function) -> bytes:
    return bytes(min(max(round(function(value)), 0), 255) for value in range(256))


def _sum(*planes: bytes) -> bytes:
    """The sums of bytes that never pass 255, all at once: as one long number each."""
    return sum(int.from_bytes(plane, "little") for plane in planes).to_bytes(len(planes[0]), "little")


def fit(image: QImage, width: int, height: int) -> QImage:
    """The middle of a picture in another shape and size."""
    image = image.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    return image.copy((image.width() - width) // 2, (image.height() - height) // 2, width, height)


def color_bars(width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    for number, color in enumerate(BARS):
        painter.fillRect(QRectF(number * width / 8, 0, width / 8 + 1, height), QColor(color))
    painter.end()
    return image


def test_picture(note: str = "") -> QImage:
    """Bars, a ball that goes around and the time, so that a stuck or mirrored picture shows."""
    image, now = color_bars(640, 480), time.time()
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillRect(0, 300, 640, 180, QColor("#30363b"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#ffb000"))
    painter.drawEllipse(QRectF(now % 4 / 4 * 560, 210, 80, 80))
    painter.setPen(QColor("white"))
    font = QFont("sans-serif")
    font.setPixelSize(44)
    painter.setFont(font)
    painter.drawText(QRectF(0, 310, 640, 60), Qt.AlignmentFlag.AlignCenter, time.strftime("Test picture %H:%M:%S", time.localtime(now)))
    font.setPixelSize(26)
    painter.setFont(font)
    painter.drawText(QRectF(20, 372, 600, 100), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, note)
    painter.end()
    return image


def develop(image: QImage, shot: Shot) -> QImage:
    """The picture with the settings of the sensor."""
    if shot.bars:
        image = color_bars(shot.width, shot.height)
    else:
        image = fit(image, shot.width, shot.height).convertToFormat(QImage.Format.Format_RGB32)
    if shot.mirror or shot.flip:
        image = image.flipped(Qt.Orientation.Horizontal if not shot.flip else Qt.Orientation.Vertical if not shot.mirror else
                              Qt.Orientation.Horizontal | Qt.Orientation.Vertical)
    grey = 1.0 if shot.effect in (2, 3, 4, 5, 6) else max(-shot.saturation, 0) * .35
    if grey:
        painter = QPainter(image)
        painter.setOpacity(grey)
        painter.drawImage(0, 0, image.convertToFormat(QImage.Format.Format_Grayscale8))
        painter.end()
    lift, slope = 24 * shot.brightness + 16 * shot.exposure, 1 + .2 * shot.contrast
    tint = [a * b for a, b in zip(LIGHTS.get(shot.light, (1, 1, 1)), TINTS.get(shot.effect, (1, 1, 1)))]
    if lift or slope != 1 or shot.effect == 1 or tint != [1, 1, 1]:
        dots, sign = bytearray(image.constBits()), -1 if shot.effect == 1 else 1
        for at, gain in zip((2, 1, 0), tint):  # Qt keeps them as blue, green, red
            dots[at::4] = dots[at::4].translate(_table(lambda value: 127.5 + sign * ((value - 127.5) * slope + lift) * gain - 127.5 * (1 - gain)))
        image = QImage(dots, image.width(), image.height(), image.bytesPerLine(), QImage.Format.Format_RGB32).copy()
    return image


def jpeg(image: QImage, quality: int, room: int) -> bytes:
    """A JPEG in the sketch's quality, and smaller when it does not fit the memory that the sketch has for it."""
    wanted = max(90 - 4 * quality // 3, 8)  # the sensor counts the other way round, from 0 to 63
    while True:
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        writer = QImageWriter(buffer, b"jpeg")
        writer.setQuality(wanted)
        writer.write(image)
        data = bytes(buffer.data())
        if len(data) <= room or wanted <= 1:
            return data if len(data) <= room else b""
        wanted = max(min(wanted * 3 // 4, wanted * room // len(data)), 1)


def pack(image: QImage, shot: Shot) -> bytes:
    """The bytes as the sensor sends them."""
    if shot.format == JPEG:
        return jpeg(image, shot.quality, shot.room)
    if shot.format == GRAYSCALE:
        image = image.convertToFormat(QImage.Format.Format_Grayscale8)
        dots, line = bytes(image.constBits()), image.bytesPerLine()
        data = dots if line == shot.width else b"".join(dots[at:at + shot.width] for at in range(0, len(dots), line))
    elif shot.format == RGB565:
        image = image.convertToFormat(QImage.Format.Format_RGB16)
        dots = bytes(image.constBits())  # every width is even, so no gaps. The picture must outlive its constBits()
        data = bytearray(len(dots))
        data[0::2], data[1::2] = dots[1::2], dots[0::2]  # the high byte comes first
    elif shot.format == YUV422:
        dots = bytes(image.constBits())
        red, green, blue = (dots[at::4] for at in (2, 1, 0))
        data = bytearray(2 * len(red))
        data[0::2] = _sum(*(plane.translate(_table(lambda value, part=part: int(value * part)))
                            for plane, part in ((red, .299), (green, .587), (blue, .114))))
        for at, parts in ((1, (-.169, -.331, .5)), (3, (.5, -.419, -.081))):
            data[at::4] = _sum(*(plane[::2].translate(_table(lambda value, part=part: int((value if part > 0 else value - 255) * part)))
                                 for plane, part in zip((red, green, blue), parts)))
    else:
        return b""
    return bytes(data) if len(data) <= shot.room else b""


class PcCamera(QObject):
    """One camera for all boards. Everything but ``take`` belongs to the window's thread."""

    changed = Signal()  # another camera, or another state of it

    def __init__(self, parent=None):
        super().__init__(parent)
        self._news = threading.Condition()
        self._frame, self._count, self._came = None, 0, 0.0
        self._seen = {}  # board: the number of the last picture that it got
        self._opened = 0.0  # when the camera was opened, or 0 while it is off
        self._problem = ""
        self._parts = ()  # what Qt needs to stay alive while the camera is on
        self._devices = None
        self._tries = 0  # how often it did not start since it was wanted
        self._again = QTimer(self, singleShot=True, timeout=self._start)
        self._workers = ThreadPoolExecutor(2, thread_name_prefix="pc-camera")
        self.shown = {}  # board: the picture that its sketch got last
        self._choice = os.environ.get("MCU_SIM_CAMERA") or str(theme.saved_settings().value("camera") or "")

    # ── which one ────────────────────────────────────────────────────────────
    def devices(self) -> list:
        """The cameras of this computer, the system's own choice first."""
        if self._devices is None:
            try:
                from PySide6.QtMultimedia import QMediaDevices
            except ImportError as error:  # a Linux without the sound library that Qt's cameras load
                self._problem, self._devices = f"Qt cannot use cameras here ({error}).", ()
                return []
            self._devices = QMediaDevices(self)
            self._devices.videoInputsChanged.connect(self._devices_changed)
        if not self._devices:
            return []
        first = self._devices.defaultVideoInput().id()
        return sorted(self._devices.videoInputs(), key=lambda device: device.id() != first)

    def _devices_changed(self) -> None:
        if self._opened and self._choice != TEST:
            self._close()  # it opens again with what is there now
        self.changed.emit()

    @property
    def choice(self) -> str:
        return self._choice

    def choose(self, choice: str) -> None:
        """Take another camera by its name, TEST for the test picture, or nothing for the system's own."""
        if choice != self._choice:
            self._choice = choice
            theme.saved_settings().setValue("camera", choice)
            self._close()
            self.changed.emit()

    def _device(self):
        devices = self.devices()
        return next((device for device in devices if device.description() == self._choice), devices[0] if devices else None)

    def reading(self) -> str:
        """What a person reads about it."""
        if self._choice == TEST:
            return "Test picture"
        if self._problem:
            return f"{self._problem} The board sees a test picture."
        return ("Opening" if not self._count else "On") if self._opened else "Off"

    # ── on and off ───────────────────────────────────────────────────────────
    def sync(self, boards) -> None:
        """``boards`` are those whose running sketch has its camera on now."""
        for uid in self.shown.keys() - set(boards):
            self.shown.pop(uid, None)
        if boards and not self._opened:
            self._open()
        elif self._opened and not boards:
            self._close()

    def _open(self) -> None:
        self._opened, self._problem, self._tries = time.monotonic(), "", 0
        if self._choice != TEST:
            self._start()

    def _start(self) -> None:
        self._drop()
        if (device := self._device()) is None:
            self._problem = self._problem or "This computer has no camera."
            self.changed.emit()
            return
        from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QVideoSink
        camera, session, sink = QCamera(device, self), QMediaCaptureSession(self), QVideoSink(self)
        # About 720 lines are enough for every size that a sketch can use, and cost much less than a full picture.
        if formats := [one for one in device.videoFormats() if one.maxFrameRate() >= 15]:
            camera.setCameraFormat(min(formats, key=lambda one: (abs(one.resolution().height() - 720), -one.resolution().width(), -one.maxFrameRate())))
        session.setCamera(camera)
        session.setVideoSink(sink)
        sink.videoFrameChanged.connect(self._arrived)
        camera.errorOccurred.connect(lambda error, text: self._fail(text or "The camera does not start."))
        self._parts = camera, session, sink
        camera.start()
        self.changed.emit()

    def _fail(self, text: str) -> None:
        """A camera that does not start, or stops. Another app, or the run before this one, can still hold it for a
        moment, so it gets another chance, and then one every other second."""
        if not self._opened or self._again.isActive():  # Qt tells one failure more than once
            return
        self._tries += 1
        self._again.start(400 if self._tries == 1 else 2000)
        if self._tries == 1 and not self._count:
            return
        self._problem = text.rstrip(". ") + "."
        with self._news:
            self._news.notify_all()
        self.changed.emit()

    def _arrived(self, frame) -> None:
        if not frame.isValid() or not self._opened:
            return
        first = not self._count
        with self._news:
            self._frame, self._came = frame, time.monotonic()
            self._count += 1
            self._news.notify_all()
        if first or self._problem:
            self._problem, self._tries = "", 0
            self.changed.emit()

    def _close(self) -> None:
        was, self._opened, self._problem = self._opened, 0.0, ""
        self._again.stop()
        self._drop()
        with self._news:
            self._frame, self._count = None, 0
            self._seen.clear()
            self._news.notify_all()
        if was:
            self.changed.emit()

    def _drop(self) -> None:
        parts, self._parts = self._parts, ()
        if parts:
            camera, session, sink = parts
            sink.videoFrameChanged.disconnect(self._arrived)
            camera.stop()
            session.setVideoSink(None)
            session.setCamera(None)
            for part in (session, camera, sink):
                delete(part)  # only then the system has the camera back

    def close(self) -> None:
        self._close()
        self._workers.shutdown(wait=False, cancel_futures=True)

    # ── pictures, on any thread ──────────────────────────────────────────────
    def take(self, shot: Shot) -> Future:
        try:
            return self._workers.submit(self._make, shot)
        except RuntimeError:  # the window closes
            return Future()

    def _make(self, shot: Shot) -> bytes:
        image = develop(self._look(shot.uid), shot)
        self.shown[shot.uid] = image
        return pack(image, shot)

    def _look(self, uid: str) -> QImage:
        """A picture that this board has not seen yet."""
        over = time.monotonic() + WITHIN
        with self._news:
            while self._choice != TEST and not self._problem and (left := over - time.monotonic()) > 0:
                if self._frame is not None and self._count != self._seen.get(uid):
                    self._seen[uid], frame = self._count, self._frame
                    break
                if self._frame is not None and time.monotonic() - self._came > STALE:
                    frame = None
                    break
                self._news.wait(min(left, .2))
            else:
                frame = None
        if frame is not None and not (image := frame.toImage().copy()).isNull():  # its dots can belong to the frame, which goes
            return image
        time.sleep(.04)  # as often as a camera
        return test_picture("" if self._choice == TEST else self._problem or "The camera sends no picture.")
