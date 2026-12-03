#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.qt.download_dialog — Download Manager launcher and dialog for MCU Flasher by Naph.

Launches and manages the standalone Arduino Boards & Libraries Manager (arduino_lib_req.py)
as a responsive background process with instant restore from sleep mode.
"""
from __future__ import annotations

import os
import sys
import subprocess
import time
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import QWidget, QMessageBox
from main.platforms.session_retirement import start_session_worker
from main.qt.signals import signals as sig_bus

ROOT = Path(__file__).resolve().parents[2]
_manager_process = None


def _find_python_executable() -> Path:
    """The private interpreter this workspace runs on, whose Qt is known to work."""
    from src.modules.private_python_guard import get_private_python_exe
    if sys.platform == "win32":
        current = Path(sys.executable)
        windowed = current.with_name("pythonw.exe")
        return windowed if windowed.is_file() else current
    return get_private_python_exe(prefer_pythonw=True)


def resources_window_open() -> bool:
    """This checkout's Resources window is on screen; it hides instead of closing."""
    try:
        pid = int((ROOT / "index_json/.dm_visible").read_text(encoding="ascii"))
    except (OSError, ValueError):
        return False
    import psutil
    try:
        # A crashed window leaves its marker; only the live Resources process counts.
        expected = os.path.normcase(str(ROOT / "src/modules/arduino_lib_req.py"))
        return expected in {os.path.normcase(arg) for arg in psutil.Process(pid).cmdline()}
    except psutil.Error:
        return False


def stop_windows_download_manager():
    """Close the shared helper when its last workspace has accepted closing."""
    from main.platforms.windows_download_manager import manager_window
    from src.modules.ubuntu_download_manager import other_workspace_open

    pid = os.getpid()
    if other_workspace_open(ROOT, pid):
        return
    _, active = manager_window(ROOT)
    process = active or _manager_process
    if process is None:
        return
    trigger = ROOT / "index_json/.dm_force_exit"
    trigger.parent.mkdir(parents=True, exist_ok=True)
    trigger.write_text(str(pid), encoding="ascii")

    def wait_for_manager():
        import psutil
        try:
            try:
                process.wait(timeout=3)
            except (subprocess.TimeoutExpired, psutil.TimeoutExpired):
                # Recheck if a new workspace opened while the helper was closing.
                if not other_workspace_open(ROOT, pid):
                    process.terminate()
                    process.wait(timeout=2)
        except (psutil.NoSuchProcess, ProcessLookupError):
            pass

    start_session_worker("MCU_CloseDownloadManager", wait_for_manager)


def stop_starting_posix_download_manager():
    """Handle closing before our own browser can receive the normal quit message."""
    from src.modules.ubuntu_download_manager import other_workspace_open, request

    process = _manager_process
    if process is None or process.poll() is not None:
        return
    pid = os.getpid()

    def quit_after_startup():
        deadline = time.monotonic() + 2.0
        while process.poll() is None:
            if other_workspace_open(ROOT, pid):
                return
            if request(ROOT, "quit"):
                return
            if time.monotonic() >= deadline:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=1)
                return
            time.sleep(.15)

    start_session_worker("MCU_CloseStartingDownloadManager", quit_after_startup)


def launch_download_manager(parent: Optional[QWidget] = None) -> bool:
    """
    Launch or restore the Arduino Boards & Libraries Manager.
    Returns True if launched or restored successfully.
    """
    global _manager_process
    script_path = ROOT / "src" / "modules" / "arduino_lib_req.py"
    if not script_path.exists():
        if parent:
            QMessageBox.critical(
                parent,
                "Download Manager Missing",
                f"Could not find download manager script at:\n{script_path}",
            )
        return False

    if sys.platform != "win32":
        from src.modules.ubuntu_download_manager import request
        if request(ROOT, "wake"):
            sig_bus.notification.emit({
                "message": "Restored Download Manager instantly from memory.",
                "type": "info",
            })
            return True

    index_json_dir = ROOT / "index_json"
    index_json_dir.mkdir(parents=True, exist_ok=True)

    # Purge stale exit trigger
    exit_trigger = index_json_dir / ".dm_force_exit"
    if sys.platform == "win32" and exit_trigger.exists():
        try:
            exit_trigger.unlink()
        except Exception:
            pass

    active_hwnd = None
    if sys.platform == "win32":
        from main.platforms.windows_download_manager import manager_window
        active_hwnd, _ = manager_window(ROOT)

    if active_hwnd:
        # Send wake-up trigger file + Win32 HWND restore for instant unhide
        trigger_file = index_json_dir / ".show_dm_trigger"
        try:
            trigger_file.write_text("show", encoding="utf-8")
        except Exception:
            pass

        try:
            import win32gui
            win32gui.ShowWindow(active_hwnd, 9)  # SW_RESTORE
            win32gui.SetForegroundWindow(active_hwnd)
        except Exception:
            pass

        try:
            sig_bus.notification.emit({
                "message": "Restored Download Manager instantly from memory.",
                "type": "info",
            })
        except Exception:
            pass
        return True

    if _manager_process is not None and _manager_process.poll() is None:
        return True  # This process has already requested startup.

    # Launch new process
    try:
        python_exe = _find_python_executable()
    except Exception as exc:
        if parent:
            QMessageBox.critical(
                parent,
                "Python Runtime Error",
                f"Could not locate private Python runtime:\n\n{exc}",
            )
        return False

    env = os.environ.copy()
    env["MCU_PREF_DIR"] = str(ROOT)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    for k in ["_MEIPASS", "_MEIPASS2", "PYTHONHOME", "PYTHONPATH", "MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_WORKSPACE_RUNTIME", "PIP_NO_INDEX"]:
        env.pop(k, None)

    cmd = [str(python_exe), str(script_path)]

    try:
        creationflags = 0
        if sys.platform == "win32" and python_exe.name.lower() == "python.exe":
            try:
                from src.modules.win_subprocess_hide import CREATE_NO_WINDOW
                creationflags = CREATE_NO_WINDOW
            except Exception:
                creationflags = 0x08000000

        _manager_process = subprocess.Popen(
            cmd,
            env=env,
            cwd=str(ROOT),
            creationflags=creationflags,
        )

        try:
            sig_bus.notification.emit({
                "message": "Launched Download Boards & Libraries Manager.",
                "type": "success",
            })
        except Exception:
            pass
        return True
    except Exception as e:
        if parent:
            QMessageBox.critical(
                parent,
                "Error Launching Download Manager",
                f"Failed to launch download manager:\n\n{e}",
            )
        return False
