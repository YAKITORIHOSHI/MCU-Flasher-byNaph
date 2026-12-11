"""One taskbar or panel icon for every window of this application.

Desktops group windows by an identity each process declares. Resources and the
sample viewer run in their own processes, so each must declare the same identity as
the workspace; otherwise they appear as a second, generic icon. Uses no GUI toolkit.
"""
from __future__ import annotations

import sys

APPLICATION_NAME = "MCU Flasher by Naph"   # X11 WM_CLASS; StartupWMClass in the menu entry.
DESKTOP_FILE = "mcu-flasher"               # Wayland app ID; the menu entry's file name.
APP_USER_MODEL_ID = "naph.mcuflasher.gui.v3"  # Windows; the same as main/qt/taskbar.py.


def claim_process() -> None:
    """Call before the first window exists."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except (AttributeError, OSError):
            pass


def claim_application(app) -> None:
    """Name a helper's QApplication (PySide6 or PyQt5) like the workspace."""
    app.setApplicationName(APPLICATION_NAME)
    if sys.platform.startswith("linux"):
        app.setDesktopFileName(DESKTOP_FILE)
