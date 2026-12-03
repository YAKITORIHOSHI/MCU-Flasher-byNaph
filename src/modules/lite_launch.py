"""Select the native Lite entry after the shared Bootstrap has succeeded."""
from __future__ import annotations
import json
import os
from pathlib import Path
import platform
import sys


def lite_command(root, arguments, *, system=None, machine=None):
    system = sys.platform if system is None else system
    machine = (machine or platform.machine()).lower()
    if system == "win32" and machine in {"amd64", "x86_64"}:
        name = "WINDOWS.exe"
    elif system.startswith("linux") and machine in {"amd64", "x86_64"}:
        name = "UBUNTU"
    elif system.startswith("linux") and machine in {"aarch64", "arm64"}:
        name = "UBUNTU_ARM64"
    else:
        raise RuntimeError("Lite currently requires native Ubuntu or Windows 10/11 x64")
    executable = Path(root) / "LITE-MODE" / name
    if not executable.is_file():
        raise RuntimeError(f"The Lite executable is missing: {executable}")
    command = [str(executable), "--from-bootstrap"]
    arguments = list(arguments)
    if "--project" in arguments:
        index = arguments.index("--project")
        if index + 1 >= len(arguments):
            raise ValueError("--project requires a sketch folder")
        command += ["--project", str(Path(arguments[index + 1]).absolute())]
    return command


def lite_dark_mode(environ=None, *, system=None):
    """Lite's own Dark mode choice, read from its window.json the way LITE-MODE/src/preferences.rs does."""
    environ = os.environ if environ is None else environ
    system = sys.platform if system is None else system

    def absolute(name):
        value = environ.get(name)
        return Path(value) if value and Path(value).is_absolute() else None

    if "MCU_LITE_STATE" in environ:
        folder = absolute("MCU_LITE_STATE")
    else:
        if system == "win32":
            base = absolute("LOCALAPPDATA") or (absolute("USERPROFILE") and absolute("USERPROFILE") / "AppData/Local")
        else:
            base = absolute("XDG_DATA_HOME") or (absolute("HOME") and absolute("HOME") / ".local/share")
        folder = base and base / "mcu-flasher-lite"
    if not folder:
        return False
    try:
        with open(folder / "window.json", "rb") as file:
            data = file.read(16 * 1024 + 1)
        # Lite ignores a file over 16 KiB, and anything it cannot read means Light.
        return len(data) <= 16 * 1024 and json.loads(data).get("dark") is True
    except (OSError, ValueError, AttributeError):
        return False
