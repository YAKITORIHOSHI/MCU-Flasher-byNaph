"""One step run with administrator rights, asked for by the operating system's own prompt.

The app itself stays an ordinary program. When a step the person asked for needs more, only
that step runs elevated: Windows shows its permission prompt (UAC), Linux its own password
dialog (polkit). Nothing this account could have changed is ever started that way: a program
has to be the system's own, or lie where only an administrator can write.
"""
from __future__ import annotations

import base64
import os
from pathlib import Path
import re
import subprocess
import sys

_PKEXEC = Path("/usr/bin/pkexec")


class ElevationError(RuntimeError):
    """The step did not run as administrator, in words for the person who asked."""


class ElevationDeclined(ElevationError):
    """The person said no to the system's prompt, or closed it."""


def _system32(*parts) -> str:
    return "\\".join(((os.environ.get("SystemRoot") or r"C:\Windows").rstrip("\\"), "System32", *parts))


def available() -> bool:
    """Whether the system can ask for administrator rights here."""
    if sys.platform == "win32":
        return True
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        return False
    return bool((os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) and os.access(_PKEXEC, os.X_OK))


def trusted(program) -> bool:
    """Whether only an administrator can change this program, so it may run as one."""
    program = os.path.realpath(os.fspath(program))
    if sys.platform == "win32":
        folders = (_system32(), os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", ""),
                   os.path.join(os.environ.get("ProgramData", ""), "chocolatey") if os.environ.get("ProgramData") else "")
        path = os.path.normcase(program)
        return any(folder and path.startswith(os.path.normcase(folder).rstrip("\\") + "\\") for folder in folders)
    try:
        return all(os.stat(path).st_uid == 0 and not os.access(path, os.W_OK)
                   for path in (program, *map(str, Path(program).parents)))
    except OSError:
        return False


def run(command, *, timeout: float = 300) -> int:
    """Run one system program as administrator and return its exit code."""
    command = [os.fspath(part) for part in command]
    if not available():
        raise ElevationError("This computer offers no way to ask for administrator rights here.")
    if not os.path.isabs(command[0]) or not trusted(command[0]):
        raise ElevationError(f"{command[0]} can be changed without administrator rights, so it is not run with them.")
    if sys.platform == "win32":
        return _run_windows(command, timeout)
    try:
        result = subprocess.run([str(_PKEXEC), *command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ElevationError(f"This step could not run as administrator: {exc}") from exc
    if result.returncode in (126, 127):     # pkexec: dismissed, or not authorized
        raise ElevationDeclined("The administrator password was not given.")
    return result.returncode


def _run_windows(command, timeout) -> int:
    import ctypes
    from ctypes import wintypes as w

    class ExecuteInfo(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("mask", ctypes.c_ulong), ("window", w.HWND), ("verb", w.LPCWSTR),
                    ("file", w.LPCWSTR), ("parameters", w.LPCWSTR), ("directory", w.LPCWSTR), ("show", ctypes.c_int),
                    ("instance", w.HINSTANCE), ("ids", ctypes.c_void_p), ("kind", w.LPCWSTR), ("key", w.HKEY),
                    ("hotkey", w.DWORD), ("icon", w.HANDLE), ("process", w.HANDLE)]

    shell, kernel = ctypes.WinDLL("shell32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    shell.ShellExecuteExW.argtypes, shell.ShellExecuteExW.restype = (ctypes.POINTER(ExecuteInfo),), w.BOOL
    kernel.WaitForSingleObject.argtypes, kernel.WaitForSingleObject.restype = (w.HANDLE, w.DWORD), w.DWORD
    kernel.GetExitCodeProcess.argtypes = (w.HANDLE, ctypes.POINTER(w.DWORD))
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    # 0x40: hand back the process. 0x400: no error window of Windows' own. Show 0: hidden.
    info = ExecuteInfo(mask=0x40 | 0x400, verb="runas", file=command[0],
                       parameters=subprocess.list2cmdline(command[1:]), directory=_system32(), show=0)
    info.size = ctypes.sizeof(info)
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.get_last_error()
        if error == 1223:   # ERROR_CANCELLED
            raise ElevationDeclined("Windows' permission prompt was declined.")
        raise ElevationError(f"Windows could not run this step as administrator (error {error}).")
    if not info.process:
        raise ElevationError("Windows did not say whether this step ran as administrator.")
    try:
        if kernel.WaitForSingleObject(info.process, int(timeout * 1000)):
            raise ElevationError(f"The administrator step did not finish within {int(timeout)} seconds.")
        code = w.DWORD()
        kernel.GetExitCodeProcess(info.process, ctypes.byref(code))
        return code.value
    finally:
        kernel.CloseHandle(info.process)


def _account_sid() -> str:
    """This account's identifier: the prompt may be answered with another account's password."""
    result = subprocess.run([_system32("whoami.exe"), "/user", "/fo", "csv", "/nh"], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, errors="replace", timeout=20,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    found = re.search(r"S-1-[0-9-]+", result.stdout or "")
    if not found:
        raise ElevationError("Windows did not name this account.")
    return found[0]


def windows_reclaim_script(paths, processes, sid: str) -> str:
    """PowerShell that ends the named processes and gives ``paths`` to the account ``sid``."""
    quoted = ", ".join("'" + str(path).replace("'", "''") + "'" for path in paths)
    numbers = ", ".join(str(int(pid)) for pid in processes)
    return "\n".join([
        "$ErrorActionPreference = 'SilentlyContinue'",
        f"foreach ($id in @({numbers})) {{ Stop-Process -Id $id -Force }}",
        f"foreach ($path in @({quoted})) {{",
        "  $where = if (Test-Path -LiteralPath $path -PathType Container) { @('/R', '/SKIPSL', '/D', 'Y') } else { @() }",
        "  & \"$env:SystemRoot\\System32\\takeown.exe\" /F $path /A @where | Out-Null",
        f"  & \"$env:SystemRoot\\System32\\icacls.exe\" $path /grant '*{sid}:(OI)(CI)F' /T /C /L /Q | Out-Null",
        f"  & \"$env:SystemRoot\\System32\\icacls.exe\" $path /setowner '*{sid}' /T /C /L /Q | Out-Null",
        "}",
        "exit 0"])


def reclaim(paths, processes=()) -> None:
    """Give what is under ``paths`` back to this account and end ``processes`` it could not end itself.

    Nothing is deleted with these rights. The caller does that afterwards as this account, so a
    link inside a folder can never lead an administrator's delete somewhere else.
    """
    paths = [os.path.abspath(os.fspath(path)) for path in paths]
    if sys.platform == "win32":
        script = windows_reclaim_script(paths, processes, _account_sid())
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        run([_system32("WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-EncodedCommand", encoded], timeout=600)
        return
    if processes:
        run(["/usr/bin/kill", "-KILL", *(str(int(pid)) for pid in processes)])
    if paths and run(["/usr/bin/chown", "-R", "-h", "-P", f"{os.getuid()}:{os.getgid()}", "--", *paths], timeout=600):
        raise ElevationError("Its files could not be given back to this account.")
