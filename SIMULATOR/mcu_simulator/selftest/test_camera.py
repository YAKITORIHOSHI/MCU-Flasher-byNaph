"""The camera boards: what a sketch asks of the sensor, and the pictures that it gets. Never this computer's own camera.

Run:  python selftest/test_camera.py
      python selftest/test_camera.py --sketch[=esp32-cam]     a compiled sketch takes pictures in every format
      python selftest/test_camera.py --server[=esp32-cam]     Espressif's example CameraWebServer, as it is, in the Web page
"""

import os
import re
import struct
import sys
import time
from concurrent.futures import Future
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCU_SIM_EDITOR", "plain")
os.environ["MCU_SIM_CAMERA"] = "test"  # the room in front of a camera is nobody's business
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sim import camera, host
from sim.camera import GET, GRAYSCALE, JPEG, LENGTH, LOOK, OFF, RGB565, TAKE, YUV422, Camera, Shot
from sim.esp32 import ESP_BOARDS

BOARDS = {key: board for key, board in ESP_BOARDS.items() if board.camera}
BARS = ("ffffff", "ffff00", "00ffff", "00ff00", "ff00ff", "ff0000", "0000ff", "000000")


def example() -> Path | None:
    """Espressif's CameraWebServer in the installed Arduino core."""
    return next(iter((host.ESP_RUNTIME / "data/packages/esp32/hardware/esp32").glob("*/libraries/ESP32/examples/Camera/CameraWebServer")), None)


def check_pins() -> None:
    """The pins are those of Arduino's own camera examples, and none of them is another board's."""
    models = {"esp32-cam": "CAMERA_MODEL_AI_THINKER", "esp32s3-xiao-sense": "CAMERA_MODEL_XIAO_ESP32S3"}
    assert models.keys() == BOARDS.keys()
    if (folder := example()) is None:
        print("The ESP32 compiler is not installed, so its camera examples are not here to compare")
        return
    text = (folder / "camera_pins.h").read_text("utf-8")
    for key, model in models.items():
        there = {name.lower(): int(pin) for name, pin in re.findall(r"#define (\w+?)_GPIO_NUM\s+(-?\d+)", re.split(r"#el|#else", text.split(f"({model})")[1])[0])}
        pins = vars(BOARDS[key].camera)
        assert pins == {name: there[name] for name in pins}, key
    print("Both cameras are on the pins of Arduino's examples")


def check_messages() -> None:
    """link by link: a sensor that is not there, one whose data pins are wrong, a picture in pieces, and an old one."""
    pins, asked = camera.AI_THINKER, []

    def take(shot):
        asked.append((shot, Future()))
        return asked[-1][1]

    look = lambda *lines: struct.pack("16b", LOOK, *lines)
    order = lambda number: struct.pack("<BBBHHIB4b5B", TAKE, number, JPEG, 640, 480, 61440, 12, 1, -2, 0, 2, 0, 3, 1, 0, 0)
    get = lambda number, at: struct.pack("<BBI", GET, number, at)
    sensor = Camera("a", pins, take)
    assert sensor.transfer(order(1), 0) == b"" and not asked, "it is off"
    assert sensor.transfer(look(-1, *pins.control[1:], *pins.data), 0) is None and not sensor.on, "without its power-down pin it sleeps"
    assert Camera("b", None, take).transfer(look(*pins.control, *pins.data), 0) is None, "a board without a camera"
    assert sensor.transfer(look(*pins.control, *pins.data[:-1], 2), 0) == b"" and sensor.on
    sensor.transfer(order(1), 0)
    assert not asked and sensor.transfer(get(1, LENGTH), 4) == b"", "no clock for the dots, no picture"
    sensor.transfer(look(*pins.control, *pins.data), 0)
    sensor.transfer(order(7), 0)
    assert asked[0][0] == Shot("a", JPEG, 640, 480, 61440, 12, 1, -2, 0, 2, 0, 3, 1, 0, 0)
    assert sensor.transfer(get(7, LENGTH), 4) == b"", "it is not ready"
    asked[0][1].set_result(bytes(range(250)) * 8)
    assert sensor.transfer(get(7, LENGTH), 4) == (2000).to_bytes(4, "little")
    assert sensor.transfer(get(7, 0), 1400) + sensor.transfer(get(7, 1400), 600) == bytes(range(250)) * 8
    sensor.transfer(order(8), 0)
    assert sensor.transfer(get(7, 0), 1400) == b"", "nobody gets the one before"
    sensor.transfer(bytes([OFF]), 0)
    assert not sensor.on and sensor.transfer(get(8, LENGTH), 4) == b""
    print("The sensor answers on its own pins only, and a picture goes over in pieces")


def check_pictures() -> None:
    """Every format and setting, on the color bars."""
    from PySide6.QtGui import QGuiApplication, QImage
    app = QGuiApplication.instance() or QGuiApplication([])
    from gui.pc_camera import color_bars, develop, fit, pack
    bars = color_bars(320, 240)

    def spots(image):
        return [image.pixelColor((2 * number + 1) * image.width() // 16, image.height() // 2) for number in range(8)]

    def shot(format=JPEG, width=320, height=240, room=1 << 20, **settings):
        return Shot("a", format, width, height, room, **settings)

    assert [color.name()[1:] for color in spots(develop(bars, shot()))] == list(BARS)
    assert [color.name()[1:] for color in spots(develop(bars, shot(mirror=1)))] == list(BARS)[::-1]
    assert [color.name()[1:] for color in spots(develop(QImage(8, 8, QImage.Format.Format_RGB32), shot(bars=1)))] == list(BARS)
    assert all(color.saturation() == 0 for color in spots(develop(bars, shot(effect=2))))
    assert [color.name()[1:] for color in spots(develop(bars, shot(effect=1)))] == [f"{0xffffff - int(bar, 16):06x}" for bar in BARS]
    grey = QImage(320, 240, QImage.Format.Format_RGB32)
    grey.fill(0xff808080)
    levels = [develop(grey, shot(brightness=step)).pixelColor(9, 9).value() for step in range(-2, 3)]
    assert levels == sorted(set(levels)) and levels[2] == 128, levels
    tall = QImage(1280, 720, QImage.Format.Format_RGB32)
    for width, height in ((96, 96), (160, 120), (176, 144), (400, 296), (1600, 1200)):
        assert fit(tall, width, height).size().toTuple() == (width, height)
        for format, size in ((RGB565, 2), (YUV422, 2), (GRAYSCALE, 1)):
            assert len(pack(develop(tall, shot(format, width, height)), shot(format, width, height, room=1 << 23))) == width * height * size
    data = pack(bars, shot(RGB565))
    dots = [struct.unpack_from(">H", data, 2 * (20 + 40 * number))[0] for number in range(8)]
    assert dots == [0xFFFF, 0xFFE0, 0x07FF, 0x07E0, 0xF81F, 0xF800, 0x001F, 0], [hex(dot) for dot in dots]
    data = pack(bars, shot(YUV422))
    for number, bar in enumerate(BARS):
        y, u, _, v = data[40 + 80 * number:44 + 80 * number]
        red, green, blue = bytes.fromhex(bar)
        wanted = .299 * red + .587 * green + .114 * blue, 128 - .169 * red - .331 * green + .5 * blue, 128 + .5 * red - .419 * green - .081 * blue
        assert max(abs(a - b) for a, b in zip((y, u, v), wanted)) < 4, (bar, (y, u, v), wanted)
    import random
    noise = QImage(random.Random(1).randbytes(640 * 480 * 4), 640, 480, QImage.Format.Format_RGB32).copy()
    sizes = [len(pack(noise, shot(quality=quality))) for quality in (0, 10, 30, 63)]
    assert sizes == sorted(sizes, reverse=True) and sizes[-1] < sizes[0] / 3, sizes
    small = pack(noise, shot(room=61440))
    assert 20000 < len(small) <= 61440 and small[:2] == b"\xff\xd8" and small[-2:] == b"\xff\xd9" and QImage.fromData(small).width() == 640, len(small)
    assert pack(bars, shot(RGB565, room=1000)) == b"", "a picture that does not fit never comes"
    print("JPEG, RGB565, YUV422 and grey in the sizes of the sensor, compressed until they fit, with its settings")


def check_one_camera() -> None:
    """The camera is on only while a sketch uses it. A stand-in for Qt's camera gives the pictures."""
    from types import SimpleNamespace as Row
    from unittest.mock import patch

    from PySide6.QtGui import QGuiApplication, QImage
    from PySide6.QtMultimedia import QVideoFrame
    app = QGuiApplication.instance() or QGuiApplication([])
    from gui import pc_camera, theme

    settings = {}
    with patch.object(theme, "saved_settings", lambda: Row(value=settings.get, setValue=settings.__setitem__)):
        eye = pc_camera.PcCamera()
        assert eye.choice == "test" and eye.reading() == "Test picture"
        eye.sync(["a"])
        assert not eye._parts and eye.take(Shot("a", JPEG, 320, 240, 15360)).result(5)[:2] == b"\xff\xd8", "the test picture opens nothing"
        assert eye.shown["a"].width() == 320
        eye.sync([])
        assert not eye.shown

        opened = []
        with patch.object(eye, "devices", lambda: []):
            eye.choose("")
            assert settings == {"camera": ""}
            eye.sync(["a"])
            assert "has no camera" in eye.reading() and len(eye.take(Shot("a", GRAYSCALE, 96, 96, 9216)).result(5)) == 9216
            eye.sync([])

        def start():
            eye._opened = time.monotonic()
            opened.append(1)

        with patch.object(eye, "_open", start):
            eye.sync(["a", "b"])
            assert opened and eye.reading() == "Opening"
            waits = eye.take(Shot("a", RGB565, 96, 96, 18432))
            time.sleep(.1)
            assert not waits.done(), "it waits for the camera to open"
            red = QImage(640, 480, QImage.Format.Format_RGB32)
            red.fill(0xffff0000)
            eye._arrived(QVideoFrame(red))
            assert waits.result(5)[:2] == b"\xf8\x00" and eye.reading() == "On", (waits.result()[:2], eye.reading(), eye._count)
            again, other = eye.take(Shot("a", RGB565, 96, 96, 18432)), eye.take(Shot("b", RGB565, 96, 96, 18432))
            assert other.result(5)[:2] == b"\xf8\x00" and not again.done(), "a board gets each picture once"
            red.fill(0xff0000ff)
            eye._arrived(QVideoFrame(red))
            assert again.result(5)[:2] == b"\x00\x1f"
            eye.sync([])
            eye.sync(["a"])
            eye._fail("The camera is in use")
            assert eye.reading() == "Opening" and eye._again.isActive(), "it tries once more before it says so"
            eye._again.stop()
            eye._fail("The camera is in use")
            assert len(eye.take(Shot("a", GRAYSCALE, 96, 96, 9216)).result(5)) == 9216 and "in use. The board sees a test picture" in eye.reading()
            eye.sync([])
            assert eye.reading() == "Off" and eye._frame is None, "nothing of the last picture stays"
        eye.close()
    print("The camera is on only while a sketch uses it, and a board without one sees the test picture")


SKETCH = '''#include "esp_camera.h"
#include "img_converters.h"
camera_config_t c;
esp_err_t start(pixformat_t format, framesize_t size, camera_fb_location_t where, int wrong = 0) {
  memset(&c, 0, sizeof c);
  c.pin_d0 = Y2; c.pin_d1 = Y3; c.pin_d2 = Y4; c.pin_d3 = Y5; c.pin_d4 = Y6; c.pin_d5 = Y7; c.pin_d6 = Y8; c.pin_d7 = Y9;
  c.pin_xclk = XCLK; c.pin_pclk = PCLK; c.pin_vsync = VSYNC; c.pin_href = HREF; c.pin_sccb_sda = SIOD + wrong; c.pin_sccb_scl = SIOC;
  c.pin_pwdn = PWDN; c.pin_reset = -1; c.xclk_freq_hz = 20000000; c.pixel_format = format; c.frame_size = size; c.jpeg_quality = 12;
  c.fb_count = 1; c.fb_location = where; c.grab_mode = CAMERA_GRAB_WHEN_EMPTY;
  return esp_camera_init(&c);
}
void shot(const char *name) {
  esp_camera_sensor_get()->set_colorbar(esp_camera_sensor_get(), 1);
  camera_fb_t *fb = esp_camera_fb_get();
  if (!fb) { Serial.printf("%s none\\n", name); return; }
  Serial.printf("%s %ux%u %u", name, fb->width, fb->height, fb->len);
  if (fb->format == PIXFORMAT_JPEG && fb->width <= 640) {
    uint8_t *dots = (uint8_t *)ps_malloc(fb->width * fb->height * 3);
    if (fmt2rgb888(fb->buf, fb->len, fb->format, dots))
      for (int i = 0; i < 8; i++) { uint8_t *d = dots + 3 * (fb->width * (fb->height / 2) + fb->width * (2 * i + 1) / 16); Serial.printf(" %02x%02x%02x", d[2], d[1], d[0]); }
    free(dots);
  }
  Serial.println();
  esp_camera_fb_return(fb);
}
void setup() {
  Serial.begin(115200);
  pinMode(LAMP, OUTPUT); digitalWrite(LAMP, LOW);
  Serial.printf("psram %u\\n", ESP.getPsramSize() >> 20);
  Serial.printf("wrong 0x%x\\n", start(PIXFORMAT_JPEG, FRAMESIZE_QVGA, CAMERA_FB_IN_DRAM, 1));
  Serial.printf("jpeg 0x%x\\n", start(PIXFORMAT_JPEG, FRAMESIZE_UXGA, CAMERA_FB_IN_PSRAM));
  Serial.printf("sensor %02x\\n", esp_camera_sensor_get()->id.PID);
  shot("UXGA");
  esp_camera_sensor_get()->set_framesize(esp_camera_sensor_get(), FRAMESIZE_VGA);
  shot("VGA");
  camera_fb_t *kept = esp_camera_fb_get(); uint32_t from = millis();
  Serial.printf("kept %d, then %d after %lu s\\n", kept != NULL, esp_camera_fb_get() != NULL, (millis() - from) / 1000);
  esp_camera_deinit();
  start(PIXFORMAT_RGB565, FRAMESIZE_QVGA, CAMERA_FB_IN_PSRAM); shot("RGB565"); esp_camera_deinit();
  start(PIXFORMAT_YUV422, FRAMESIZE_CIF, CAMERA_FB_IN_PSRAM); shot("YUV422"); esp_camera_deinit();
  Serial.printf("rgb888 0x%x\\n", start(PIXFORMAT_RGB888, FRAMESIZE_QVGA, CAMERA_FB_IN_PSRAM));
  start(PIXFORMAT_GRAYSCALE, FRAMESIZE_96X96, CAMERA_FB_IN_DRAM); shot("GREY");
  uint32_t t = millis(); int n = 0;
  for (; n < 40; n++) { camera_fb_t *fb = esp_camera_fb_get(); if (fb) esp_camera_fb_return(fb); }
  Serial.printf("rate %lu\\n", 40000 / (millis() - t));
  Serial.println("finished");
}
void loop() { delay(10); }
'''


def run(key):
    from selftest.test_esp32 import esp_window
    app, window = esp_window(key)
    from sim.pinhub import MCU
    program = window._programs[MCU]

    def until(condition, seconds):
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, (program.serial.view.toPlainText()[-1500:], program.sketch.console.toPlainText()[-2500:])
            app.processEvents()
            time.sleep(.004)
    return app, window, program, until


def finish(window) -> None:
    window._saved_schematic = window._circuit_snapshot()
    window.close()


def check_sketch(key) -> None:
    """Espressif's own camera driver takes pictures in the emulator, with the answers of a real board when something is wrong."""
    board = ESP_BOARDS[key]
    app, window, program, until = run(key)
    try:
        names = "".join(f"#define {name.upper()} {pin}\n" for name, pin in vars(board.camera).items()) + f"#define LAMP {board.lamps[0][1]}\n"
        program.sketch.editor.setPlainText(names + SKETCH)
        window._play_btn.click()
        text = lambda: program.serial.view.toPlainText()
        until(lambda: "finished" in text(), 900)
        lines = [line for line in text().splitlines() if re.match(r"(psram|wrong|jpeg|sensor|UXGA|VGA|kept|RGB565|YUV422|rgb888|GREY|rate) ", line)]
        assert lines[:4] == [f"psram {board.psram}", "wrong 0x105", "jpeg 0x0", "sensor 26"], lines
        assert lines[4].startswith("UXGA 1600x1200 ") and re.match(r"VGA 640x480 \d+ ", lines[5]), lines
        seen = [bytes.fromhex(color) for color in lines[5].split()[3:]]
        assert len(seen) == 8 and all(max(abs(a - b) for a, b in zip(color, bytes.fromhex(bar))) < 12 for color, bar in zip(seen, BARS)), lines[5]
        assert re.fullmatch(r"kept 1, then 0 after [345] s", lines[6]), lines[6]
        assert lines[7:11] == ["RGB565 320x240 153600", "YUV422 400x296 236800", "rgb888 0xffffffff", "GREY 96x96 9216"], lines
        assert int(lines[11].split()[1]) >= 10, lines[11]
        until(lambda: window.scene.board.lamps["l"] == 1, 5)
        assert window.pc_camera._opened and window.pc_camera.shown, "the Inspector has the picture"
        if shots := os.environ.get("MCU_SIM_SHOTS"):
            window._open_page(window._inspector_page)
            [app.processEvents() or time.sleep(.01) for _ in range(60)]
            window.grab().save(f"{shots}/camera-{key}.png")
        window._stop_btn.click()
        until(lambda: not window.pc_camera._opened, 5)
        print(f"{board.label}: a sketch takes pictures in every format, {lines[11].split()[1]} in a second, and Stop puts the camera out")
    finally:
        finish(window)


def check_server(key) -> None:
    """Espressif's CameraWebServer, unchanged but for the model and the network: one picture, the stream, and a setting."""
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu")
    from gui import theme  # finds MCU Flasher's modules
    from main.qt.sketch_tools.browser import register_preview_scheme
    register_preview_scheme()
    assert theme.QApplication.instance() is None, "Qt takes the scheme before the application only"
    app, window, program, until = run(key)
    from PySide6.QtCore import QPointF

    from sim import lan
    home = lan.Lan("10.77.8.2", "10.77.8.1", 24, "test")  # instead of the network that this computer is in
    lan.current, lan.is_taken = (lambda: home), (lambda name: False)
    try:
        folder = example()
        files = {path.name: path.read_text("utf-8") for path in folder.iterdir() if path.suffix in (".h", ".cpp")}
        text = (folder / "CameraWebServer.ino").read_text("utf-8").replace("#define CAMERA_MODEL_ESP_EYE ", "//#define CAMERA_MODEL_ESP_EYE ")
        text = text.replace({"esp32-cam": "//#define CAMERA_MODEL_AI_THINKER", "esp32s3-xiao-sense": "//#define CAMERA_MODEL_XIAO_ESP32S3"}[key],
                            {"esp32-cam": "#define CAMERA_MODEL_AI_THINKER", "esp32s3-xiao-sense": "#define CAMERA_MODEL_XIAO_ESP32S3"}[key])
        text = text.replace('ssid = "**********"', 'ssid = "Simulator"').replace('password = "**********"', 'password = "12345678"')
        window._add_part("wifi-router", QPointF(400, 0))
        source = program.sketch.current_sketch()
        program.sketch.set_sketch(type(source)(text, "CameraWebServer.ino", files))
        window._look_for_web_apps()
        window._open_page(window._web_pages)
        window._play_btn.click()
        until(lambda: "Camera Ready!" in program.serial.view.toPlainText(), 900)
        viewer = program.web.viewer
        until(lambda: viewer.live is not None and viewer.view_button.isChecked(), 30)

        def ask(script):
            found = []
            viewer.live.browser_page.runJavaScript(script, found.append)
            until(lambda: found, 20)
            return found[0]

        until(lambda: ask("!!document.getElementById('get-still')"), 30)
        ask("fetch('/status').then(r => r.text()).then(t => window.seen = t, e => window.seen = 'no ' + e); 1")
        until(lambda: ask("window.seen || ''"), 20)
        assert '"framesize":5,"quality":10' in ask("window.seen"), ask("window.seen")
        ask("document.getElementById('get-still').click(); 1")
        until(lambda: ask("document.getElementById('stream').naturalWidth") == 320, 20)
        ask("document.getElementById('toggle-stream').click(); 1")
        until(lambda: ask("document.getElementById('stream').src").endswith(":81/stream") and ask("document.getElementById('stream').naturalWidth") == 320, 20)
        ask("fetch('/control?var=framesize&val=8'); 1")
        until(lambda: ask("document.getElementById('stream').naturalWidth") == 640 or window.pc_camera.shown["mcu"].width() == 640, 20)
        if shots := os.environ.get("MCU_SIM_SHOTS"):
            window.grab().save(f"{shots}/camera-server-{key}.png")
        print(f"{ESP_BOARDS[key].label}: CameraWebServer shows a picture and its stream, and changes the size while it streams")
        window._stop_btn.click()
    finally:
        finish(window)


if __name__ == "__main__":
    wanted = [argument.partition("=") for argument in sys.argv[1:]]
    if wanted:
        for option, _, name in wanted:
            for key in [name] if name else BOARDS:
                {"--sketch": check_sketch, "--server": check_server}[option](key)
    else:
        check_pins()
        check_messages()
        check_pictures()
        check_one_camera()
    sys.stdout.flush()
