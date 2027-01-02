"""Own a Windows helper and its descendants for one workspace."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import threading
import traceback

from src.modules.bootstrap_pip_monitor import _WindowsJob


_workspace_storage = None


def _tool_storage():
    global _workspace_storage
    if _workspace_storage is None:
        from src.modules.platform_runtime import app_cache_dir
        base = app_cache_dir() / "terminal-sessions"
        base.mkdir(parents=True, exist_ok=True)
        _workspace_storage = tempfile.TemporaryDirectory(prefix="mcu-tools-", dir=base,
                                                        ignore_cleanup_errors=True)
    return _workspace_storage.name


def spawn_windows_job(command, *, breakaway=False, **options):
    """Contain the child before it can launch a Python relay or any other tool."""
    job = _WindowsJob(breakaway=True) if breakaway else _WindowsJob()
    process = None
    try:
        options["creationflags"] = options.get("creationflags", 0) | 0x4  # CREATE_SUSPENDED
        # The caller chose the console/GUI visibility explicitly.
        popen = getattr(subprocess, "_orig_popen", subprocess.Popen)
        process = popen(command, **options)
        job.assign_and_resume(process)
        return process, job
    except BaseException:
        try:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=3)
        finally:
            job.close()
        raise


def contain_current_process():
    """Keep a shared helper's children in a job until the helper itself exits."""
    job = _WindowsJob()
    try:
        job.kernel.GetCurrentProcess.restype = job.wintypes.HANDLE
        job.assign(job.kernel.GetCurrentProcess())
    except BaseException:
        job.close()
        raise
    # Windows closes the job at process exit, including when its owner is stopped.
    return job


# The view's own processes and Windows' console hosts, which end with the helper.
_VIEW_PROGRAMS = ("msedgewebview2.exe", "conhost.exe", "openconsole.exe")


def recent_job_processes(seconds=120) -> int:
    """How many programs started lately in this helper's job still run, beside its own view."""
    import ctypes
    from ctypes import wintypes
    import time

    import psutil

    class ProcessIdList(ctypes.Structure):
        _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD), ("ids", ctypes.c_size_t * 1024)]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p)
    listing = ProcessIdList()
    # Without a handle Windows answers for the job of the calling process.
    if not kernel.QueryInformationJobObject(None, 3, ctypes.byref(listing), ctypes.sizeof(listing), None):
        return 0
    count, since = 0, time.time() - seconds
    for pid in listing.ids[:min(listing.listed, 1024)]:
        try:
            process = psutil.Process(int(pid))
            count += (pid != os.getpid() and process.create_time() >= since
                      and process.name().lower() not in _VIEW_PROGRAMS)
        except psutil.Error:
            pass
    return count


def owned_tool_window(process, title):
    """Look up a responsive native window belonging to the launched helper."""
    import ctypes
    from ctypes import wintypes
    from pywintypes import error as Win32Error
    import win32gui
    import win32process

    try:
        hwnd = win32gui.FindWindow(None, f"{title} [{process.pid}]")
        if not hwnd:
            return 0
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
    except Win32Error:
        return 0
    if pid != process.pid or ctypes.windll.user32.IsHungAppWindow(wintypes.HWND(hwnd)):
        return 0
    return hwnd


class WindowsToolSession:
    """Graceful EOF request with a job to retire any remaining processes."""

    def __init__(self, *, breakaway=False):
        self._breakaway = breakaway
        self._storage = tempfile.TemporaryDirectory(prefix="mcu-tool-", dir=_tool_storage(),
                                                    ignore_cleanup_errors=True)
        self.directory = Path(self._storage.name)
        self.log = self.directory / "startup.log"
        self.process = self.job = None

    def start(self, command, *, cwd, env=None):
        environment = dict(os.environ if env is None else env)
        environment["MCU_FLASHER_OWNED_TOOL_DIR"] = str(self.directory)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0  # SW_HIDE
        # console Python can receive a hidden console on its first frame;
        # allocating one from the running GUI can briefly show it.
        flags = subprocess.CREATE_NEW_CONSOLE
        with self.log.open("wb") as output:
            self.process, self.job = spawn_windows_job(
                command, cwd=cwd, env=environment, stdin=subprocess.PIPE,
                stdout=output, stderr=subprocess.STDOUT, creationflags=flags,
                startupinfo=startup, **({"breakaway": True} if self._breakaway else {}),
            )
        return self.process

    def diagnostic(self):
        try:
            with self.log.open("rb") as log:
                log.seek(max(0, self.log.stat().st_size - 2400))
                return log.read(2400).decode("utf-8", errors="replace").strip()
        except OSError:
            return ""

    def close(self):
        if self.process is not None:
            try:
                if self.process.stdin is not None:
                    try:
                        self.process.stdin.close()
                    except OSError:
                        pass  # The helper already released its side of the pipe.
                try:
                    self.process.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    pass
                # The wrapper can exit before its console or WebView2 children.
                if self.job.active_count():
                    self.job.stop()
                self.process.wait(timeout=2)
            finally:
                self.job.close()
                self.process = self.job = None
            from src.modules.opencode_repair import forget_dead_server
            forget_dead_server()  # The server of an `opencode` that ran in this session ended with it.

        from main.platforms.windows_terminal import release_owned_cmd_directories
        try:
            release_owned_cmd_directories(self.directory)
        except OSError as exc:
            print(f"[MCU Flasher] CMD drive cleanup failed: {exc}", flush=True)
        else:
            self._storage.cleanup()


def take_tool_directory():
    """Keep the owner's private control path out of shells and installers."""
    directory = os.environ.pop("MCU_FLASHER_OWNED_TOOL_DIR", "")
    return Path(directory) if directory else None


def stop_on_owner_close(directory, stop, *, finish=os._exit):
    """The child receives EOF when the workspace closes its private pipe."""
    if directory is None:
        return

    def watch():
        try:
            while os.read(0, 1):
                pass
        except OSError:
            return
        try:
            stop()
        except Exception:
            traceback.print_exc()
            finish(1)
        else:
            finish(0)

    threading.Thread(target=watch, name="MCU_WindowsOwner", daemon=True).start()


def prepare_conpty_console():
    """Attach a console for standalone entry points that start under pythonw."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.windll.kernel32
    user = ctypes.windll.user32
    kernel.GetConsoleWindow.restype = wintypes.HWND
    user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    window = kernel.GetConsoleWindow()
    if not window and kernel.AllocConsole():
        window = kernel.GetConsoleWindow()
    if window:
        user.ShowWindow(window, 0)
