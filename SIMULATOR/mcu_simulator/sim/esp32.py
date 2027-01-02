"""ESP32-family targets and private SPI flash images for Espressif QEMU."""

from __future__ import annotations

import json
import os
import shutil
import struct
from dataclasses import dataclass
from pathlib import Path

from . import host
from .camera import AI_THINKER, XIAO_SENSE, CameraPins
from .firmware import FirmwareError

MIB = 1024 * 1024
FLASH_SIZES = (2 * MIB, 4 * MIB, 8 * MIB, 16 * MIB)
PARTITION_OFFSET = 0x8000
PARTITION_MAGIC = b"\xaa\x50"


@dataclass(frozen=True)
class EspBoard:
    machine: str
    label: str
    arch: str
    chip_id: int
    boot_offset: int
    artwork: str = ""
    # Each row is the SVG x, first/last y, and physical header labels in order.
    # A drawing's own `sim-pins` markers take precedence over these positions.
    headers: tuple = ()
    target: str = ""  # Arduino's name for the board and its options, when it is not the chip's own
    psram: int = 0  # MB of memory beside the chip, which a sketch for this board can use
    camera: CameraPins | None = None
    lamps: tuple = ()  # lights that a pin drives: (name, GPIO, the level that lights it)
    names: tuple = ()  # what the board's print calls its pins: (GPIO, name)

    @property
    def gpio_pins(self) -> tuple[int, ...]:
        return tuple(sorted(pin for *_, pins in self.headers for pin in pins if isinstance(pin, int)))

    @property
    def uart_pins(self) -> tuple[int, int]:
        if self.machine == "esp32c3":
            return (21, 20)
        return (43, 44) if self.machine == "esp32s3" else (1, 3)

    @property
    def rgb_pin(self) -> int | None:
        """The GPIO of the RGB LED on the board, Arduino's LED_BUILTIN."""
        return None if self.camera else {"esp32s3": 48, "esp32c3": 8}.get(self.machine)

    @property
    def fqbn(self) -> str:
        """The board as Arduino CLI knows it. With four data lines, the emulator of the ESP32 loses the first byte of
        everything that a sketch reads from flash."""
        return "esp32:esp32:" + (self.target or self.machine + (":FlashMode=dio" if self.machine == "esp32" else ":CDCOnBoot=default"))

    @property
    def contacts_pin(self) -> int:
        """A GPIO that no board has. It reads HIGH where pins of the board can meet, and link.c looks at it."""
        return 16 if self.machine == "esp32c3" else 24


ESP_BOARDS = {
    "esp32": EspBoard("esp32", "ESP32-DevKit-V1", "xtensa", 0, 0x1000,
                      "ESP32-DevKit-V1/esp32_devkit_v1.svg", (
                          (33, 112, 702, (None, 36, 39, 34, 35, 32, 33, 25, 26, 27, 14, 12, 13, "GND", "VIN")),
                          (459, 112, 702, (23, 22, 1, 3, 21, 19, 18, 5, 17, 16, 4, 2, 15, "GND", "3V3")),
                      )),
    "esp32-devkit-v4": EspBoard("esp32", "ESP32-DevKitC V4", "xtensa", 0, 0x1000,
                                "ESP32-DevKit-V4/esp32-devkit-v4.svg", (
                                    (13.12, 83.79, 580.05, ("3V3", None, 36, 39, 34, 35, 32, 33, 25, 26,
                                                   27, 14, 12, "GND", 13, None, None, None, "5V")),
                                    (288.82, 83.79, 580.05, ("GND", 23, 22, 1, 3, 21, "GND", 19, 18, 5,
                                                    17, 16, 4, 0, 2, 15, None, None, None)),
                                )),
    "esp32s3": EspBoard("esp32s3", "ESP32-S3", "xtensa", 9, 0, "ESP32-S3/esp32-s3.svg", (
        (18.99, 107.55, 686.52, ("3V3", "3V3", None, 4, 5, 6, 7, 15, 16, 17, 18, 8, 3, 46, 9, 10, 11, 12, 13, 14, "VIN", "GND")),
        (294.69, 107.55, 686.52, ("GND", 43, 44, 1, 2, 42, 41, 40, 39, 38, 37, 36, 35, 0, 45, 48, 47, 21, 20, 19, "GND", "GND")),
    )),
    "esp32c3": EspBoard("esp32c3", "ESP32-C3", "riscv32", 5, 0, "ESP32-C3/esp32-c3-devkitm-1.svg", (
        (13.79, 62, 447.98, ("GND", "3V3", "3V3", 2, 3, "GND", None, "GND", 0, 1, 10, "GND", "5V", "5V", "GND")),
        (261.92, 62, 447.98, ("GND", 21, 20, "GND", 9, 8, "GND", 7, 6, 5, 4, "GND", 18, 19, "GND")),
    )),
    # On its USB base (ESP32-CAM-MB), because the module alone has no USB. GPIO33 lights the small red LED when it is LOW.
    "esp32-cam": EspBoard("esp32", "ESP32-CAM", "xtensa", 0, 0x1000, "ESP32-CAM/esp32-cam.svg", (
        (35, 75, 215, ("5V", "GND", 12, 13, 15, 14, 2, 4)),
        (215, 75, 215, ("3V3", 16, 0, "GND", "3V3", 3, 1, "GND")),
    ), target="esp32cam:FlashMode=dio", psram=4, camera=AI_THINKER, lamps=(("l", 33, 0), ("flash", 4, 1))),
    "esp32s3-xiao-sense": EspBoard("esp32s3", "XIAO ESP32-S3 Sense", "xtensa", 9, 0, "XIAO/xiao-esp32s3-sense.svg", (
        (48.8, 95, 247.4, (1, 2, 3, 4, 5, 6, 43)),
        (201.2, 95, 247.4, ("5V", "GND", "3V3", 9, 8, 7, 44)),
    ), target="XIAO_ESP32S3:PSRAM=opi", psram=8, camera=XIAO_SENSE, lamps=(("l", 21, 0),),
        names=((1, "D0"), (2, "D1"), (3, "D2"), (4, "D3"), (5, "D4"), (6, "D5"), (43, "D6"), (44, "D7"), (7, "D8"), (8, "D9"), (9, "D10"))),
}
ESP_BOARD_ALIASES = {"esp32-devkit-v1": "esp32", "esp32-devkitc-v4": "esp32-devkit-v4",
                     "esp32-s3": "esp32s3", "esp32cam": "esp32-cam", "xiao-esp32s3-sense": "esp32s3-xiao-sense"}
_EXAMPLE_DIR = Path(__file__).resolve().parents[2] / "examples" / "Esp32Uart"
UART_EXAMPLES = {machine: _EXAMPLE_DIR / f"{machine}-uart-echo.bin" for machine in ("esp32", "esp32s3", "esp32c3")}
EXAMPLE_GPIO = {"esp32": (13, 32), "esp32s3": (47, 42), "esp32c3": (5, 6)}


def qemu_executable(board: EspBoard) -> Path:
    variable = f"MCU_SIM_QEMU_{board.arch.upper()}"
    override = os.environ.get(variable)
    if override:
        path = shutil.which(override)
        if path:
            return Path(path).resolve()
        raise FirmwareError(f"{variable} does not point to an executable: {override}")

    if path := host.private_tool("qemu", "bin", f"qemu-system-{board.arch}"):
        return path.resolve()
    raise FirmwareError(f"{board.label} needs the simulator's ESP32 emulator. {host.SETUP_HINT}")


def _read_file(path: Path, limit: int) -> bytes:
    if not path.is_file():
        raise FirmwareError(f"Flash file is missing or is not a regular file: {path.name}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise FirmwareError(f"Invalid flash file size: {path.name}")
    return data


def _app_partitions(table: bytes) -> list[tuple[int, int, int]]:
    apps = []
    for position in range(0, min(len(table), 0xC00) - 31, 32):
        if table[position:position + 2] != PARTITION_MAGIC:
            break
        kind, subtype, offset, size = struct.unpack_from("<BBII", table, position + 2)
        if kind == 0 and offset >= 0x10000 and size and offset + size <= FLASH_SIZES[-1]:
            apps.append((subtype, offset, size))
    return apps


def _target_id(image: bytes | bytearray, offset: int) -> int | None:
    if len(image) >= offset + 24 and image[offset] == 0xE9:
        return int.from_bytes(image[offset + 12:offset + 14], "little")
    return None


def _mapped_build(path: Path, app: bytes) -> tuple[bytearray, int]:
    try:
        record = json.loads(_read_file(path.parent / "mcu-flash-images.json", 65536))
        images = record["images"]
        if record["schema"] != 1 or not isinstance(images, list) or not 1 <= len(images) <= 16:
            raise ValueError
        segments = []
        remaining = FLASH_SIZES[-1] - len(app)
        for entry in images:
            if not isinstance(entry, list) or len(entry) != 2:
                raise ValueError
            address, filename = entry
            if not isinstance(address, str) or not isinstance(filename, str):
                raise ValueError
            source = path.parent / filename
            offset = int(address, 0)
            if not 0 <= offset < FLASH_SIZES[-1] or source.suffix.lower() != ".bin":
                raise ValueError
            data = _read_file(source, min(remaining, FLASH_SIZES[-1] - offset))
            segments.append((offset, data))
            remaining -= len(data)
    except FirmwareError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise FirmwareError("Invalid MCU Flasher flash map. Compile the sketch again.") from exc

    tables = [(offset, _app_partitions(data)) for offset, data in segments
              if data.startswith(PARTITION_MAGIC)]
    if len(tables) != 1 or not tables[0][1]:
        raise FirmwareError("The MCU Flasher build has no readable application partition table.")
    table_offset, apps = tables[0]
    # A fresh flash boots the factory slot, or the first OTA slot when there is no factory slot.
    _, app_offset, app_size = min(apps)
    if len(app) > app_size:
        raise FirmwareError("The application is larger than its flash partition.")
    segments.append((app_offset, app))
    end = 0
    image = bytearray()
    for offset, data in sorted(segments, key=lambda segment: segment[0]):
        if offset < end:
            raise FirmwareError("MCU Flasher flash images overlap. Compile the sketch again.")
        image.extend(b"\xff" * (offset - end))
        image.extend(data)
        end = offset + len(data)
    return image, table_offset


def prepare_flash(path: Path, board: EspBoard, destination: Path) -> None:
    """Validate a built image and write the emulator's own writable flash copy."""
    if path.suffix.lower() != ".bin":
        raise FirmwareError(f"Select a {board.label} flash .bin file.")
    data = _read_file(path, FLASH_SIZES[-1])
    table_offset = PARTITION_OFFSET
    shifted_table = PARTITION_OFFSET - board.boot_offset
    if data[PARTITION_OFFSET:PARTITION_OFFSET + 2] == PARTITION_MAGIC:
        image = data
    elif board.boot_offset and data[shifted_table:shifted_table + 2] == PARTITION_MAGIC:
        # ESP32 MicroPython releases begin at the second-stage bootloader at 0x1000.
        image = b"\xff" * board.boot_offset + data
    elif path.name == "firmware.bin" and (path.parent / "mcu-flash-images.json").is_file():
        image, table_offset = _mapped_build(path, data)
    else:
        raise FirmwareError("Select a merged flash .bin or the MCU Flasher firmware.bin "
                            "beside its mcu-flash-images.json file.")

    chip = _target_id(image, board.boot_offset)
    if chip != board.chip_id:
        source = next((item.machine.upper() if item.machine == "esp32" else item.label
                       for item in ESP_BOARDS.values() if item.chip_id == chip), None)
        if source:
            raise FirmwareError(f"This flash image is for {source}. Select that board.")
        raise FirmwareError(f"No {board.label} bootloader at the expected flash offset.")
    apps = _app_partitions(image[table_offset:table_offset + 0xC00])
    if not any(_target_id(image, offset) == board.chip_id for _, offset, _ in apps):
        raise FirmwareError(f"The flash image has no {board.label} application partition.")
    declared_size = MIB << (image[board.boot_offset + 3] >> 4)
    required = max(len(image), declared_size, *(offset + size for _, offset, size in apps))
    flash_size = next((size for size in FLASH_SIZES if required <= size), None)
    if flash_size is None:
        raise FirmwareError("ESP32 flash images are limited to 16 MiB by this simulator.")
    with destination.open("xb") as output:
        output.write(image)
        output.write(b"\xff" * (flash_size - len(image)))
