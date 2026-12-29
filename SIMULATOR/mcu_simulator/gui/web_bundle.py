"""Put a sketch's Web Bundle into the flash of an ESP32, as an upload with MCU Flasher does: its data folder as LittleFS."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from main.core.file_utils import WEB_FOLDER
from main.core.web_bundle_image import WebBundleError, build_image, filesystem_partition
from sim import host

TABLE, TABLE_SIZE = 0x8000, 0xC00  # where Arduino's boards keep the partition table


def _tool() -> Path | None:
    data = host.esp_arduino_data()
    found = sorted(data.glob(f"packages/esp32/tools/mklittlefs/*/mklittlefs{host.EXE}"), reverse=True) if data else ()
    return next(iter(found), None)


def web_files(texts: dict[str, str], folder: Path | None) -> dict[str, bytes]:
    """The sketch's data folder for a board with MicroPython, by the paths there: the open files and those on disk."""
    found = {}
    if folder is not None and (folder / WEB_FOLDER).is_dir():
        for path in sorted((folder / WEB_FOLDER).rglob("*")):
            name = path.relative_to(folder)
            if path.is_file() and not any(part.startswith(".") for part in name.parts):
                found[name.as_posix()] = path.read_bytes()
    found.update({name: text.encode("utf-8") for name, text in texts.items() if name.startswith(WEB_FOLDER + "/")})
    return found


def add_web_bundle(firmware: Path, texts: dict[str, str], folder: Path | None) -> str:
    """Write the pages into a merged firmware file, and say in words how that went, or nothing without any pages.

    ``texts`` are the files of the sketch as they are in the editor. Pictures and the like come from its ``folder``."""
    pages = {name: text for name, text in texts.items() if name.startswith(WEB_FOLDER + "/")}
    on_disk = folder / WEB_FOLDER if folder is not None else None
    has_more = on_disk is not None and on_disk.is_dir() and any(path.is_file() for path in on_disk.rglob("*"))
    if not pages and not has_more:
        return ""
    with firmware.open("rb") as image:
        image.seek(TABLE)
        found = filesystem_partition(image.read(TABLE_SIZE))
    if found is None:
        return "\nThe Web Bundle is not on the board: this partition scheme has no room for files.\n"
    if (tool := _tool()) is None:
        return "\nThe Web Bundle is not on the board: the ESP32 compiler came without mklittlefs.\n"
    offset, size, _name = found
    with tempfile.TemporaryDirectory(prefix="mcu-sim-web-", ignore_cleanup_errors=True) as place:
        data, made = Path(place) / WEB_FOLDER, Path(place) / "littlefs.bin"
        if has_more:
            shutil.copytree(on_disk, data, ignore=lambda _folder, names: [name for name in names if name.startswith(".")])
        for name, text in pages.items():
            path = Path(place) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        try:
            build_image(data, size, made, tool, **({"creationflags": subprocess.CREATE_NO_WINDOW} if host.WINDOWS else {}))
        except WebBundleError as problem:
            return f"\nThe Web Bundle is not on the board. {problem}\n"
        with firmware.open("r+b") as image:
            length = image.seek(0, 2)
            image.write(b"\xff" * max(0, offset - length))
            image.seek(offset)
            image.write(made.read_bytes())
    return "\nThe Web Bundle is in the board's LittleFS, as after an upload with MCU Flasher.\n"
