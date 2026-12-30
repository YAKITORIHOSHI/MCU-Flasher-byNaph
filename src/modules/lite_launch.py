"""Select the native Lite entry after the shared Bootstrap has succeeded."""
from __future__ import annotations
import json
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import sys
import time

OPENGL_HELP = ("MCU Lite could not open its window: it needs OpenGL 2.0, and the graphics driver of this computer does not offer it.\n\n"
               "Install the newest graphics driver from the maker of your computer or graphics card, then start MCU Lite again. "
               "MCU Flasher works without it.")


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


def follow_start(process, log, start, root, sites, record):
    """Watch Lite until its window is there. Without OpenGL in the graphics driver it starts once more and draws with the processor.

    Returns the process, its log, the code that it ended with or None, and what to tell the person about it.
    """
    code = wait_for_window(process)
    if not code or not needs_opengl(log):
        return process, log, code, None
    if place_software_opengl(root, sites):
        record("WARN", "The graphics driver offers no OpenGL 2.0, so MCU Lite draws with the processor.")
        process, log = start()
        code = wait_for_window(process)
    return process, log, code, OPENGL_HELP if code and needs_opengl(log) else None


def _software_opengl(root) -> Path:
    """Where Windows looks for OpenGL before its own folder, for each window of Lite."""
    return Path(root) / "LITE-MODE" / "opengl32.dll"


def needs_opengl(log) -> bool:
    """Whether Lite ended because the graphics driver offers no OpenGL that it can use."""
    try:
        return bool(re.search(r"^Error: (OpenGL|Glutin|NoGlutinConfigs)\(", Path(log).read_text(encoding="utf-8", errors="replace"), re.M))
    except (OSError, TypeError):
        return False


def place_software_opengl(root, sites) -> bool:
    """Let Lite draw with the processor: Qt brings an OpenGL for that. False if it is there already or cannot be placed."""
    target = _software_opengl(root)
    source = next((path for site in sites if (path := Path(site) / "PySide6" / "opengl32sw.dll").is_file()), None)
    if source is None or target.exists():
        return False
    part = target.with_suffix(".part")
    try:
        shutil.copyfile(source, part)
        os.replace(part, target)
        return True
    except OSError:
        part.unlink(missing_ok=True)
        return False


def drop_software_opengl(root) -> None:
    """Go back to the graphics driver once there is one, because it is much faster."""
    target = _software_opengl(root)
    if target.exists() and driver_opengl() >= (2, 0):
        try:
            target.unlink()
        except OSError:
            pass  # another window of Lite still draws with it


def driver_opengl() -> tuple[int, int]:
    """The version of OpenGL that the graphics driver of Windows offers. Without a driver Windows itself has 1.1."""
    import ctypes
    from ctypes import wintypes as w
    window = dc = context = None
    try:
        user, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        gl = ctypes.WinDLL(str(Path(os.environ["SystemRoot"]) / "System32" / "opengl32.dll"))
        user.CreateWindowExW.restype, user.CreateWindowExW.argtypes = w.HWND, (
            w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *(ctypes.c_int,) * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
        user.GetDC.restype, user.GetDC.argtypes = w.HDC, (w.HWND,)
        user.ReleaseDC.argtypes, user.DestroyWindow.argtypes = (w.HWND, w.HDC), (w.HWND,)
        gdi.ChoosePixelFormat.argtypes = w.HDC, ctypes.c_char_p
        gdi.SetPixelFormat.argtypes = w.HDC, ctypes.c_int, ctypes.c_char_p
        gl.wglCreateContext.restype, gl.wglCreateContext.argtypes = w.HANDLE, (w.HDC,)
        gl.wglMakeCurrent.argtypes, gl.wglDeleteContext.argtypes = (w.HDC, w.HANDLE), (w.HANDLE,)
        gl.glGetString.restype, gl.glGetString.argtypes = ctypes.c_char_p, (ctypes.c_uint,)
        window = user.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 1, 1, None, None, None, None)
        dc = user.GetDC(window)
        # PIXELFORMATDESCRIPTOR: draws to a window, for OpenGL, with two buffers and 32 bits of color
        form = struct.pack("<HHIBB30x", 40, 1, 0x4 | 0x20 | 0x1, 0, 32)
        gdi.SetPixelFormat(dc, gdi.ChoosePixelFormat(dc, form), form)
        context = gl.wglCreateContext(dc)
        gl.wglMakeCurrent(dc, context)
        version = re.match(rb"(\d+)\.(\d+)", gl.glGetString(0x1F02) or b"")  # GL_VERSION
        return (int(version[1]), int(version[2])) if version else (0, 0)
    except (OSError, KeyError, AttributeError):
        return 0, 0
    finally:
        if context:
            gl.wglMakeCurrent(None, None)
            gl.wglDeleteContext(context)
        if window:
            user.ReleaseDC(window, dc)
            user.DestroyWindow(window)


def wait_for_window(process, seconds=15.0):
    """The code that Lite ended with before it showed a window, or None once the window is there."""
    end = time.monotonic() + seconds
    while (code := process.poll()) is None and time.monotonic() < end and not _shows_window(process.pid):
        time.sleep(.1)
    return code


def _shows_window(pid) -> bool:
    import ctypes
    from ctypes import wintypes as w
    user, found = ctypes.WinDLL("user32"), []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def look(window, _):
        owner = w.DWORD()
        user.GetWindowThreadProcessId(w.HWND(window), ctypes.byref(owner))
        # Lite has a window without a title for its messages, which Windows calls visible before anything is drawn.
        if owner.value == pid and user.IsWindowVisible(w.HWND(window)) and user.GetWindowTextLengthW(w.HWND(window)):
            found.append(window)
        return not found

    user.EnumWindows(look, 0)
    return bool(found)


def lite_dark_mode(environ=None, *, system=None, root=None):
    """Lite's own Dark mode choice, read from its window.json the way LITE-MODE/src/preferences.rs does."""
    environ = os.environ if environ is None else environ
    system = sys.platform if system is None else system

    def absolute(name):
        value = environ.get(name)
        return Path(value) if value and Path(value).is_absolute() else None

    if "MCU_LITE_STATE" in environ:
        folder = absolute("MCU_LITE_STATE")
    else:
        from src.modules.platform_runtime import app_home
        folder = app_home(root, system=system) / "lite"
    if not folder:
        return False
    try:
        with open(folder / "window.json", "rb") as file:
            data = file.read(16 * 1024 + 1)
        # Lite ignores a file over 16 KiB, and anything it cannot read means Light.
        return len(data) <= 16 * 1024 and json.loads(data).get("dark") is True
    except (OSError, ValueError, AttributeError):
        return False
