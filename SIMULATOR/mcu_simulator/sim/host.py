"""Which native tools this computer can run.

The simulator supports Windows 10/11 and Linux (Ubuntu, Mint, Fedora) on AMD64.
A SIMULATOR folder can be shared between them (the Windows VM reaches the
Linux copy over SMB), so tools kept in ``.runtime`` are checked before use:
a Linux binary there must never be picked on Windows, or the other way round.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

WINDOWS = os.name == "nt"
EXE = ".exe" if WINDOWS else ""
# What desktops group the simulator's windows by: Windows' taskbar, and the menu entry's file name on Linux.
APP_ID, DESKTOP_FILE = "naph.mcusimulator.gui", "mcu-simulator"
SETUP_HINT = "Close MCU Simulator and start it again: its setup installs what is missing."
# Private tools for this OS and CPU live in .runtime/<TAG>/ beside older, untagged folders.
TAG = ("windows" if WINDOWS else "linux") + "-amd64"
RUNTIME = Path(__file__).resolve().parents[2] / ".runtime"
# Windows cannot reliably load executables and DLLs from a Linux-hosted share.
PRIVATE_RUNTIME = (Path(os.environ["LOCALAPPDATA"]) / "Naph" / "MCU Simulator" / TAG
                   if WINDOWS else RUNTIME / TAG)
# The ESP32 compiler nests its headers deeply and cannot open paths over 260 characters on Windows, so its folder is short.
ESP_RUNTIME = Path(os.environ["LOCALAPPDATA"]) / "Naph" / "esp32" if WINDOWS else PRIVATE_RUNTIME / "arduino-cli"
# Finished sketch builds stay here between runs. Deleting the folder only costs one slower build.
BUILD_CACHE = (PRIVATE_RUNTIME / "build-cache" if WINDOWS else
               Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "Naph" / "MCU Simulator")
_TOOL_ROOTS = tuple(dict.fromkeys((PRIVATE_RUNTIME, RUNTIME / TAG, RUNTIME)))

_PE_AMD64, _PE_I386 = 0x8664, 0x014C
_ELF_X86_64 = 62


# The Python package that Espressif's compiler loads on Linux, where its flash tool is a script.
PYSERIAL = PRIVATE_RUNTIME / "pyserial"


def runs_here(path: str | Path | None) -> bool:
    """True when ``path`` is a program built for this OS on AMD64, checked without running it."""
    if not path:
        return False
    try:
        path = Path(path)
        if not path.is_file():
            return False
        with path.open("rb") as stream:
            head = stream.read(64)
            if WINDOWS:
                if len(head) < 64 or head[:2] != b"MZ":
                    return False
                stream.seek(int.from_bytes(head[60:64], "little"))
                pe = stream.read(6)
                return (len(pe) == 6 and pe[:4] == b"PE\0\0"
                        and int.from_bytes(pe[4:6], "little") in (_PE_AMD64, _PE_I386))
        return (len(head) >= 20 and head[:6] == b"\x7fELF\x02\x01"
                and int.from_bytes(head[18:20], "little") == _ELF_X86_64 and os.access(path, os.X_OK))
    except (OSError, ValueError):
        return False


def build_cache() -> Path | None:
    """The folder for finished builds. MCU_SIM_BUILD_CACHE moves it, and an empty value turns it off."""
    folder = os.environ.get("MCU_SIM_BUILD_CACHE")
    return BUILD_CACHE if folder is None else Path(folder) if folder else None


def private_tool(*parts: str) -> Path | None:
    """Find a prepared native executable in the local or shared runtime."""
    *folders, name = parts
    for base in _TOOL_ROOTS:
        candidate = base.joinpath(*folders, name + EXE)
        if runs_here(candidate):
            return candidate
    return None


def arduino_cli() -> str | None:
    """The simulator's own Arduino CLI where setup had to get one, otherwise the one MCU Flasher installed."""
    if private := private_tool("arduino-cli", "arduino-cli"):
        return str(private)
    found = []
    try:
        if WINDOWS:
            from main.platforms.windows import find_arduino_cli_executable
            found.append(find_arduino_cli_executable())
        else:
            from main.platforms.ubuntu_arduino import find_arduino_cli, managed_arduino_cli
            data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
            found += [find_arduino_cli(), managed_arduino_cli(data / "mcu-flasher/application")]
    except Exception:  # The app's finder is optional; a plain install still works.
        pass
    return next((str(path) for path in (*found, shutil.which("arduino-cli")) if runs_here(path)), None)


def private_folder(*parts: str, probe: tuple[str, ...]) -> Path | None:
    """A private data folder whose ``probe`` program (glob parts, no extension) runs here."""
    for base in _TOOL_ROOTS:
        folder = base.joinpath(*parts)
        *pattern, name = probe
        for candidate in sorted(folder.glob("/".join((*pattern, name + EXE)))):
            if runs_here(candidate):
                return folder
    return None


def avr_data() -> Path | None:
    return private_folder("arduino-cli", "data", probe=("packages/arduino/tools/avr-gcc/*/bin", "avr-gcc"))


def attiny_core() -> Path | None:
    """ATTinyCore, which setup puts next to the Uno's compiler. The two share avr-gcc."""
    data = avr_data()
    return next((path.parent for path in sorted(data.glob("packages/ATTinyCore/hardware/avr/*/platform.txt"), reverse=True)),
                None) if data else None


def microbit_core() -> Path | None:
    """The micro:bit's board core, which setup puts next to the Uno's compiler. It counts once its own compiler is there."""
    data = avr_data() if arm_gcc() else None
    return next((path.parent for path in sorted(data.glob("packages/sandeepmistry/hardware/nRF5/*/platform.txt"), reverse=True)),
                None) if data else None


def microbit_runtime() -> Path | None:
    """The micro:bit's own runtime with MicroBit.h, for sketches that do without Arduino's core."""
    data = avr_data() if arm_gcc() else None
    return next((path.parent for path in sorted(data.glob("packages/dal/hardware/dal/*/platform.txt"), reverse=True)),
                None) if data else None


def arm_gcc() -> Path | None:
    return private_tool("arm-gcc", "bin", "arm-none-eabi-g++")


def esp_arduino_data() -> Path | None:
    default = Path(os.environ["LOCALAPPDATA"]) / "Arduino15" if WINDOWS else Path.home() / ".arduino15"
    for folder in dict.fromkeys((ESP_RUNTIME / "data", *(base / "arduino-cli" / "data" for base in _TOOL_ROOTS), default)):
        tools = folder / "packages" / "esp32" / "tools"
        if not any((folder / "packages" / "esp32" / "hardware" / "esp32").glob("*/platform.txt")):
            continue
        if any(runs_here(path) for pattern in ("*/*/bin", "*/*/*/bin")
               for path in tools.glob(f"{pattern}/xtensa-esp*-g++{EXE}")):
            return folder
    return None


def note_crash(text: str) -> None:
    """Keep what stopped a program of ours in the log that `main.py` starts. Without it, print it."""
    try:
        with (PRIVATE_RUNTIME / "crash.log").open("a", encoding="utf-8") as log:
            log.write(text.rstrip() + "\n")
    except OSError:
        print(text, flush=True)


_windows_job = None


def leash(pid: int) -> None:
    """On Windows: end a program of ours with this app, also when the app crashes or is ended from outside."""
    global _windows_job
    if not WINDOWS:
        return
    try:
        if _windows_job is None:
            from src.modules.bootstrap_pip_monitor import _WindowsJob
            _windows_job = _WindowsJob()
        kernel, types = _windows_job.kernel, _windows_job.wintypes
        kernel.OpenProcess.argtypes, kernel.OpenProcess.restype = (types.DWORD, types.BOOL, types.DWORD), types.HANDLE
        if handle := kernel.OpenProcess(0x0101, False, pid):  # to put it into a job, and to end it
            _windows_job.assign(handle)
            kernel.CloseHandle(handle)
    except (ImportError, OSError) as error:
        print(f"A program could stay behind if this app is ended: {error}", flush=True)
