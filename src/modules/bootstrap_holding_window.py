"""Small native Windows window shown while Bootstrap restores the Qt it needs.

Bootstrap runs in pythonw, so before PySide6 is installed (a fresh copy, or an
env folder that had to be recreated) nothing at all was visible for the minutes
the download takes. This window has no dependency beyond the Windows API: it
names the current step and the elapsed time until Bootstrap's Qt window opens.

One thread owns the window and its message loop; other threads only change the
shared text, which that thread copies into the window.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

_INTRO = ("MCU Flasher's setup window is built with Qt, which this PC does not have yet.\n"
          "Setup downloads Qt first (about 260 MB). Every step after it shows in the setup window.")
_BAR_CELLS = 24  # The same bar as every upload and setup row.


def _format_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def holding_text(status: str, elapsed: float, percent: float | None = None) -> str:
    """The window's whole text: what is happening, the current step, its bar and the time so far."""
    lines = [_INTRO, ""]
    if status:
        lines.append(status)
    if percent is not None:
        percent = max(0.0, min(100.0, float(percent)))
        filled = int(percent * _BAR_CELLS / 100)
        lines.append(f"[ {'▰' * filled}{'▱' * (_BAR_CELLS - filled)} ]  {int(percent)}%")
    lines.append(f"Elapsed {_format_elapsed(elapsed)}")
    return "\n".join(lines)


class HoldingWindow:
    """Shows itself on start(); close() removes it. Every failure leaves setup running."""

    WIDTH, HEIGHT = 560, 250
    TICK_SECONDS = .1

    def __init__(self, icon: Path | None = None, title: str = "MCU Flasher by Naph — Setup"):
        self._icon, self._title = icon, title
        self._status = ""
        self._percent: float | None = None
        self._started = time.monotonic()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self.shown = False

    def start(self, timeout: float = 5.0) -> bool:
        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(target=self._run, name="BootstrapHoldingWindow", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self.shown

    def set_status(self, text: str) -> None:
        self._status = str(text or "").strip()

    def set_progress(self, percent: float | None) -> None:
        self._percent = None if percent is None else max(0.0, min(100.0, float(percent)))

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(2.0)

    def _run(self) -> None:
        try:
            self._loop()
        except Exception:  # pylint: disable=broad-except
            pass  # Setup continues without it; the durable log has every line.
        finally:
            self._ready.set()

    def _loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = (
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
        user32.SetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPCWSTR)
        user32.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user32.SendMessageW.restype = ctypes.c_ssize_t
        user32.PeekMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                        wintypes.UINT, wintypes.UINT, wintypes.UINT)
        user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
        user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
        user32.DestroyWindow.argtypes = (wintypes.HWND,)
        user32.DestroyIcon.argtypes = (wintypes.HICON,)
        user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadImageW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                      ctypes.c_int, ctypes.c_int, wintypes.UINT)
        gdi32.CreateFontW.restype = wintypes.HFONT
        gdi32.CreateFontW.argtypes = (ctypes.c_int,) * 5 + (wintypes.DWORD,) * 8 + (wintypes.LPCWSTR,)
        gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)

        WS_CAPTION, WS_VISIBLE, WS_CHILD, WS_MINIMIZEBOX = 0x00C00000, 0x10000000, 0x40000000, 0x00020000
        WS_EX_APPWINDOW, SS_LEFT = 0x00040000, 0x0
        WM_SETFONT, WM_SETICON, PM_REMOVE, IMAGE_ICON, LR_LOADFROMFILE = 0x0030, 0x0080, 0x0001, 1, 0x0010
        SW_SHOWNORMAL = 1

        # The frame needs no window procedure of ours: a top-level STATIC window
        # has a caption and no close button, so only Bootstrap ends it.
        left = max(0, (user32.GetSystemMetrics(0) - self.WIDTH) // 2)
        top = max(0, (user32.GetSystemMetrics(1) - self.HEIGHT) // 3)
        frame = user32.CreateWindowExW(WS_EX_APPWINDOW, "STATIC", self._title, WS_CAPTION | WS_MINIMIZEBOX,
                                       left, top, self.WIDTH, self.HEIGHT, None, None, None, None)
        if not frame:
            return
        body = user32.CreateWindowExW(0, "STATIC", "", WS_CHILD | WS_VISIBLE | SS_LEFT,
                                      20, 16, self.WIDTH - 50, self.HEIGHT - 60, frame, None, None, None)
        font = gdi32.CreateFontW(-15, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        icon = None
        try:
            if body and font:
                user32.SendMessageW(body, WM_SETFONT, font, 1)
            if self._icon is not None and Path(self._icon).is_file():
                icon = user32.LoadImageW(None, str(self._icon), IMAGE_ICON, 0, 0, LR_LOADFROMFILE)
                if icon:
                    user32.SendMessageW(frame, WM_SETICON, 0, icon)
                    user32.SendMessageW(frame, WM_SETICON, 1, icon)
            user32.ShowWindow(frame, SW_SHOWNORMAL)
            self.shown = True
            self._ready.set()
            message = wintypes.MSG()
            shown_text = None
            while not self._stop.is_set():
                while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, PM_REMOVE):
                    user32.TranslateMessage(ctypes.byref(message))
                    user32.DispatchMessageW(ctypes.byref(message))
                text = holding_text(self._status, time.monotonic() - self._started, self._percent)
                if body and text != shown_text:
                    user32.SetWindowTextW(body, text)
                    shown_text = text
                time.sleep(self.TICK_SECONDS)
        finally:
            user32.DestroyWindow(frame)
            if font:
                gdi32.DeleteObject(font)
            if icon:
                user32.DestroyIcon(icon)
            self.shown = False


__all__ = ["HoldingWindow", "holding_text"]
