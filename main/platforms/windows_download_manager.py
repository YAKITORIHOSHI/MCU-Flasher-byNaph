"""Windows downloader ownership across project workspaces in one checkout."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path


def claim_manager(root):
    """Hold a checkout-scoped Windows object for the lifetime of the manager."""
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(Path(root).resolve())))).hexdigest()[:24]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    mutex = kernel.CreateMutexW(None, False, f"Local\\MCUFlasherDownloader-{key}")
    error = ctypes.get_last_error()
    if not mutex:
        raise ctypes.WinError(error)
    if error == 183:  # ERROR_ALREADY_EXISTS
        kernel.CloseHandle(mutex)
        return False
    # The operating system releases the handle when this helper exits.
    return True


def manager_window(root):
    """Verify the saved HWND against the downloader executable and checkout."""
    import psutil

    try:
        import win32gui
        import win32process
        hwnd = int((Path(root) / "index_json/.dm_hwnd").read_text(encoding="utf-8"))
        if not win32gui.IsWindow(hwnd):
            return None, None
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        process = psutil.Process(pid)
        expected = os.path.normcase(str(Path(root) / "src/modules/arduino_lib_req.py"))
        if expected in {os.path.normcase(arg) for arg in process.cmdline()}:
            return hwnd, process
    except (OSError, ValueError, ImportError, psutil.Error):
        pass
    return None, None
