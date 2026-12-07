"""Export the verified, separate images for Android's single ESP32 profile."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import struct
import tempfile
from zipfile import ZIP_STORED, ZipFile

from main.core.compiled_cache import _read_bounded
from src.modules.file_access import rename_exclusive
from src.modules.platformio_build_env import ANDROID_PLAN

SUFFIX = ".mcu-firmware.zip"
PROFILE = "pio-esp32dev-arduino-cp210x-v1"
TARGET = {"platform": "espressif32", "board": "esp32dev", "framework": "arduino",
          "chip": "esp32", "flash_bytes": 4 * 1024 * 1024}
ROLES = ("bootloader", "partitions", "boot_app0", "application")
OFFSETS = (0x1000, 0x8000, 0xe000, 0x10000)
LIMITS = (0x7000, 0x1000, 0x2000, 0x140000)
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .+_~-]{0,79}\Z")
_SOURCE = re.compile(r"[a-f0-9]{32,64}\Z")
_PARTITION = struct.Struct("<HBBII16sI")
_PARTITIONS = (
    (1, 2, 0x9000, 0x5000, b"nvs"),
    (1, 0, 0xe000, 0x2000, b"otadata"),
    (0, 0x10, 0x10000, 0x140000, b"app0"),
    (0, 0x11, 0x150000, 0x140000, b"app1"),
    (1, 0x82, 0x290000, 0x160000, b"spiffs"),
    (1, 3, 0x3f0000, 0x10000, b"coredump"),
)


def supports_target(info: dict) -> bool:
    return (info.get("backend") != "arduino-cli"
            and all(info.get(key) == TARGET[key] for key in ("platform", "board", "framework")))


def fast_flash_arguments(binaries: dict) -> list[str]:
    """The exact flags and images used by Main's direct esptool path."""
    arguments = ["--flash-mode", "keep", "--flash-freq", "keep", "--flash-size", "detect"]
    if binaries.get("platform") != "espressif32":
        return arguments + ["0x0", str(binaries["firmware"])]
    arguments += [str(binaries["bootloader_addr"]), str(binaries["bootloader"]),
                  "0x8000", str(binaries["partitions"]), "0xe000", str(binaries["boot_app0"])]
    if not binaries.get("recovery_only"):
        arguments += ["0x10000", str(binaries["firmware"])]
    return arguments


def _validated_partitions(image: bytes) -> bool:
    end = len(_PARTITIONS) * _PARTITION.size
    if len(image) < end + _PARTITION.size:
        return False
    for index, expected in enumerate(_PARTITIONS):
        magic, kind, subtype, offset, size, name, flags = _PARTITION.unpack_from(image, index * _PARTITION.size)
        if magic != 0x50aa or flags != 0 or (kind, subtype, offset, size, name.rstrip(b"\0")) != expected:
            return False
    checksum = b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(image[:end]).digest()
    return image[end:end + 32] == checksum and all(value == 0xff for value in image[end + 32:])


def _image_bytes(role: str, raw: bytes, limit: int) -> bytes:
    # esptool pads unencrypted writes with erased bytes to a four-byte boundary.
    data = raw + b"\xff" * (-len(raw) % 4)
    if len(data) > limit:
        raise ValueError(f"{role} extends beyond its partition.")
    if role in {"bootloader", "application"}:
        if len(data) < 24 or data[0] != 0xe9 or data[12:14] != b"\0\0":
            raise ValueError(f"{role} does not have an ESP32 image header.")
        if role == "bootloader" and data[2:4] != b"\x02\x20":
            raise ValueError("The bootloader header differs from DIO, 40 MHz and 4 MiB.")
    if role == "partitions" and not _validated_partitions(data):
        raise ValueError("Android export requires the standard ESP32 Dev Module partition layout.")
    if role == "boot_app0" and len(data) != 0x2000:
        raise ValueError("The ESP32 boot selection image has an unexpected size.")
    return data


def _image_pairs(arguments: list[str]) -> list[tuple[int, Path]]:
    if len(arguments) % 2:
        raise ValueError("The builder supplied an incomplete address and image pair.")
    return sorted((int(offset, 0), Path(path)) for offset, path in zip(arguments[::2], arguments[1::2]))


def _platformio_images(plan: dict) -> list[tuple[int, Path]]:
    if (plan.get("protocol") != "esptool" or plan.get("secure_images") is not False
            or plan.get("command") not in {
                '"$UPLOADER" $UPLOADERFLAGS $ESP32_APP_OFFSET $SOURCE',
                '"$PYTHONEXE" "$UPLOADER" $UPLOADERFLAGS $ESP32_APP_OFFSET $SOURCE',
            }):
        raise ValueError("The PlatformIO uploader is outside the supported Android recipe.")
    flags = plan["flags"]
    # These are the prepared builder's ordered flags. Port, baud and reset
    # values do not belong to the package or control the Android adapter.
    if (len(flags) != 24 or flags[:2] != ["--chip", "esp32"]
            or flags[2:10:2] != ["--port", "--baud", "--before", "--after"]
            or flags[10].replace("_", "-") != "write-flash" or flags[11] != "-z"
            or [value.replace("_", "-").lower() for value in flags[12:18]]
            != ["--flash-mode", "dio", "--flash-freq", "40m", "--flash-size", "4mb"]):
        raise ValueError("PlatformIO's flash mode, frequency, size or upload flags differ from the supported recipe.")
    return _image_pairs(flags[18:] + [plan["app_offset"], plan["app_path"]])


def _direct_images(build: Path, binaries: dict) -> list[tuple[int, Path]]:
    flags = fast_flash_arguments(binaries)
    if flags[:6] != ["--flash-mode", "keep", "--flash-freq", "keep", "--flash-size", "detect"]:
        raise ValueError("The direct esptool flash settings no longer match the Android profile.")
    pairs = _image_pairs(flags[6:])
    if tuple(offset for offset, _ in pairs) != OFFSETS:
        raise ValueError("The direct esptool addresses differ from the Android profile.")
    for index, name in ((0, "bootloader.bin"), (1, "partitions.bin"), (3, "firmware.bin")):
        if pairs[index][1].resolve() != (build / name).resolve():
            raise ValueError("A required image is outside the verified build directory.")
    return pairs


def _stage_images(pairs: list[tuple[int, Path]]) -> tuple[list[dict], list[bytes], list[str]]:
    descriptors, images, source_digests, erase_end = [], [], [], 0
    for (offset, path), role, limit in zip(pairs, ROLES, LIMITS, strict=True):
        raw = _read_bounded(path, limit)
        data = _image_bytes(role, raw, limit)
        end = offset + ((len(data) + 4095) // 4096) * 4096
        if offset % 4096 or offset < erase_end or end > TARGET["flash_bytes"]:
            raise ValueError("Image erase ranges overlap or exceed the supported flash capacity.")
        erase_end = end
        descriptors.append({"role": role, "name": f"images/{role}.bin", "offset": offset,
                            "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        images.append(data)
        source_digests.append(hashlib.sha256(raw).hexdigest())
    return descriptors, images, source_digests


def capture_plan(build: Path, core: Path, token: str, binaries: dict) -> dict:
    """Bind the resolved uploader recipe and external image bytes to a build receipt."""
    plan = json.loads(_read_bounded(build / ANDROID_PLAN, 32768))
    if plan.get("token") != token:
        raise ValueError("The Android flash plan is stale. Compile the sketch again.")
    builder, framework = plan.get("builder", ""), plan.get("framework", "")
    if not _VERSION.fullmatch(builder) or not _VERSION.fullmatch(framework):
        raise ValueError("The prepared builder or Arduino framework version is unavailable.")
    pairs = _platformio_images(plan)
    direct = _direct_images(build, binaries)
    if [(offset, path.resolve()) for offset, path in pairs] != [(offset, path.resolve()) for offset, path in direct]:
        raise ValueError("PlatformIO and direct esptool use different flash images or addresses.")
    package_dir = Path(plan["framework_path"]).resolve()
    owned_packages = (core / "packages").glob("framework-arduinoespressif32*")
    if (not any(package_dir == root.resolve() for root in owned_packages if root.is_dir())
            or pairs[2][1].resolve() != (package_dir / "tools/partitions/boot_app0.bin").resolve()):
        raise ValueError("The boot selection image is outside the prepared Arduino framework.")
    descriptors, _, source_digests = _stage_images(direct)
    return {"profile": PROFILE, "builder": builder, "framework": framework, "images": descriptors,
            "paths": [str(path.resolve()) for _, path in direct], "source_digests": source_digests}


def export_package(destination: Path, label: str, source_revision: str, snapshot: dict, build: Path,
                   binaries: dict, verify_current) -> str:
    """Publish the matched bytes atomically, while preserving any existing destination."""
    if not destination.name.lower().endswith(SUFFIX):
        raise ValueError(f"An Android firmware package must end with {SUFFIX}.")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("An Android firmware package already exists at this location. Choose a new filename.")
    if snapshot.get("profile") != PROFILE or not _SOURCE.fullmatch(source_revision):
        raise ValueError("The build has no current Android flash plan. Compile the sketch again.")
    pairs = _direct_images(build, binaries)
    if [str(path.resolve()) for _, path in pairs] != snapshot.get("paths"):
        raise ValueError("The desktop upload paths changed. Compile the sketch again.")
    descriptors, images, source_digests = _stage_images(pairs)
    if descriptors != snapshot.get("images") or source_digests != snapshot.get("source_digests"):
        raise ValueError("The recorded flash image bytes changed. Compile the sketch again.")
    builder, framework = snapshot["builder"], snapshot["framework"]
    if not _VERSION.fullmatch(builder) or not _VERSION.fullmatch(framework):
        raise ValueError("The Arduino build provenance is invalid. Compile the sketch again.")
    plan = {"strategy": "separate-images", "mode": "dio", "frequency_hz": 40_000_000, "images": descriptors}
    provenance = {"source_revision": source_revision, "builder": builder, "framework": framework}
    identity = {"profile": PROFILE, "plan": plan, "provenance": provenance}
    build_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()
    label = "".join(char for char in label if char.isprintable() and char not in "/\\:")[:80].strip() or "Sketch"
    manifest = {"format_version": 1, "type": "esp-serial", "profile": PROFILE, "target": TARGET,
                "provenance": {**provenance, "build_id": build_id, "label": label},
                "flash_plan": plan, "reset": "manual-en", "verification": "image-md5"}
    stage = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".mcu-android-", suffix=".tmp",
                                         mode="w+b", delete=False) as stream:
            stage = Path(stream.name)
            with ZipFile(stream, "w", compression=ZIP_STORED) as archive:
                archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True) + "\n")
                for descriptor, data in zip(descriptors, images, strict=True):
                    archive.writestr(descriptor["name"], data)
            stream.flush()
            os.fsync(stream.fileno())
        verify_current()
        rename_exclusive(stage, destination)
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)
    return build_id
