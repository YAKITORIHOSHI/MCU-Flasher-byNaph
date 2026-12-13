"""CMD project directories and cleanup of this session's temporary UNC drive."""
from __future__ import annotations

import ctypes
import hashlib
import json
import ntpath
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time

from main.core.config_store import config_lock

_STARTUP = '''@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
pushd "%MCU_TERMINAL_CWD%"
if errorlevel 1 (
  echo [MCU Flasher] Could not open the project folder. This terminal has stopped.
  exit /b 1
)
> "%MCU_TERMINAL_DRIVE_RECORD%" echo %CD:~0,2%
"%MCU_TERMINAL_SHELL%" /D /E:ON /V:OFF
set "MCU_TERMINAL_EXIT=%ERRORLEVEL%"
popd
exit /b %MCU_TERMINAL_EXIT%
'''


def _remote(drive):
    buffer = ctypes.create_unicode_buffer(32768)
    size = ctypes.c_ulong(len(buffer))
    query = ctypes.windll.mpr.WNetGetConnectionW
    query.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong))
    query.restype = ctypes.c_ulong
    status = query(drive, buffer, ctypes.byref(size))
    if status == 2250:  # ERROR_NOT_CONNECTED
        return None
    if status:
        raise OSError(status, "Could not inspect the terminal's network drive")
    return buffer.value


def _release_drive(record, share, before):
    if not share or not record.is_file():
        return
    drive = record.read_text(encoding="ascii").strip().upper()
    if len(drive) != 2 or drive[0] not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" or drive[1] != ":" or drive in before:
        return
    for attempt in range(4):
        remote = _remote(drive)
        if not remote or ntpath.normcase(remote.rstrip("\\")) != ntpath.normcase(share.rstrip("\\")):
            return
        cancel = ctypes.windll.mpr.WNetCancelConnection2W
        cancel.argtypes = (ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_int)
        cancel.restype = ctypes.c_ulong
        status = cancel(drive, 0, False)
        if status in (0, 2250):
            return
        if status not in (2401, 2404) or attempt == 3:  # Open files or device in use.
            raise OSError(status, f"The terminal's temporary drive {drive} could not be released")
        time.sleep(.10)


def release_owned_cmd_directories(owner):
    """Run after the helper's job is empty, even if its CMD workers were killed."""
    lease = owner / "network-share.txt"
    if lease.is_file():
        CmdNetworkDrive(owner, lease.read_text(encoding="utf-8")).release_owner()
    for directory in owner.glob("mcu-cmd-*"):
        receipt = directory / "owner.json"
        if not receipt.is_file():
            continue
        data = json.loads(receipt.read_text(encoding="utf-8"))
        local = Path(data["local"]) if data.get("local") else None
        _release_drive((local or directory) / "drive.txt", data["share"], data["before"])
        if local is not None and local.name.startswith("mcu-cmd-"):
            shutil.rmtree(local, ignore_errors=True)
        shutil.rmtree(directory)


def _local_directory(path):
    r"""Return ``path`` in a form CMD accepts as its working directory, or None.

    An app opened from a mapped network drive (a NAS or Raspberry Pi share as ``N:``)
    sees its own folders as ``\\server\share``. The drive letter reaches the same
    folder, and CMD can start there; a share without a letter cannot be used.
    """
    text = str(path)
    if text.lower().startswith("\\\\?\\unc\\"):
        text = "\\\\" + text[8:]
    if not text.startswith("\\\\"):
        return Path(text)
    try:
        from main.platforms.windows import _mapped_drive_form
        text = _mapped_drive_form(text)
    except Exception:
        return None
    return None if text.startswith("\\\\") else Path(text)


def _local_scratch():
    """This Windows account's local temporary folder for the small CMD startup script.

    MCU Flasher points TEMP at its own folder, which is a network path when the app
    is kept on a NAS or a Raspberry Pi share. LOCALAPPDATA stays on this PC.
    """
    candidates = [os.environ.get("LOCALAPPDATA"), str(Path.home() / "AppData" / "Local"),
                  os.environ.get("SystemRoot") and str(Path(os.environ["SystemRoot"]) / "Temp")]
    for base in candidates:
        if not base or base.startswith("\\\\"):
            continue
        folder = Path(base) / "Temp" / "MCU Flasher" if not base.lower().endswith("\\temp") else Path(base)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        return folder
    raise OSError("CMD needs a folder on this PC to start, and none could be created")


def _temporary_drive(share):
    """Ask the network provider for one nonpersistent letter, without changing defaults."""
    class NetResource(ctypes.Structure):
        _fields_ = [("scope", ctypes.c_ulong), ("type", ctypes.c_ulong),
                    ("display_type", ctypes.c_ulong), ("usage", ctypes.c_ulong),
                    ("local", ctypes.c_wchar_p), ("remote", ctypes.c_wchar_p),
                    ("comment", ctypes.c_wchar_p), ("provider", ctypes.c_wchar_p)]

    connect = ctypes.windll.mpr.WNetAddConnection2W
    connect.argtypes = (ctypes.POINTER(NetResource), ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong)
    connect.restype = ctypes.c_ulong
    occupied = ctypes.windll.kernel32.GetLogicalDrives()
    if not occupied:
        raise OSError("Windows could not list the available drives")
    for index in range(25, 2, -1):
        if occupied & (1 << index):
            continue
        drive = chr(ord("A") + index) + ":"
        try:
            if _remote(drive):
                continue
        except OSError:
            continue  # A remembered or uncertain mapping belongs to the user.
        network_resource = NetResource(type=1, local=drive, remote=share)
        status = connect(ctypes.byref(network_resource), None, None, 4)  # CONNECT_TEMPORARY
        if status == 0:
            return drive
        if status not in (85, 1202):  # Assigned or remembered by a competing process.
            raise OSError(status, "Windows could not map the sketch's network share")
    raise OSError("No free drive letter for the sketch's network share")


class CmdNetworkDrive:
    """Lease a single nonpersistent UNC drive across the workspace's helpers."""
    def __init__(self, owner, target):
        target = str(target)
        if target.lower().startswith("\\\\?\\unc\\"):
            target = "\\\\" + target[8:]
        share, self.relative = ntpath.splitdrive(target)
        self.share = share if share.startswith("\\\\") else ""
        key = hashlib.sha256(ntpath.normcase(self.share).encode("utf-8")).hexdigest()[:24]
        self.root = owner.parent / "cmd-drives" / key
        self.record = self.root / "drive.txt"
        self.lease = self.root / f"session-{owner.name}"
        self.owner_record = owner / "network-share.txt"
        self._lock = threading.Lock()
        self._drive = ""
        self._users = 0

    def acquire(self):
        with self._lock:
            if not self._drive:
                with config_lock(self.record):
                    self.owner_record.write_text(self.share, encoding="utf-8")
                    self.lease.touch()
                    try:
                        self._drive = self._open_drive()
                    except BaseException:
                        self.lease.unlink(missing_ok=True)
                        raise
            self._users += 1
            return self._drive + (self.relative or "\\")

    def _open_drive(self):
        if self.record.is_file():
            drive = self.record.read_text(encoding="ascii").strip()
            remote = _remote(drive)
            if remote and ntpath.normcase(remote.rstrip("\\")) == ntpath.normcase(self.share):
                return drive
            self.record.unlink()
        drive = _temporary_drive(self.share)
        try:
            self.record.write_text(drive, encoding="ascii")
        except OSError:
            ctypes.windll.mpr.WNetCancelConnection2W(drive, 0, False)
            raise
        return drive

    def release(self):
        with self._lock:
            self._users -= 1
            if self._users == 0:
                self._drive = ""
                self.release_owner()

    def release_owner(self):
        if not self.share:
            return
        with config_lock(self.record):
            self.lease.unlink(missing_ok=True)
            if not any(self.root.glob("session-*")):
                _release_drive(self.record, self.share, ())
                self.record.unlink(missing_ok=True)
            self.owner_record.unlink(missing_ok=True)


class CmdProjectDirectory:
    """A local startup script; the project path is expanded once as environment data.

    The supervising CMD performs popd on normal exit. Forced PTY close uses the
    recorded drive only if it was absent before spawn and still maps this share.
    Never cancel an existing drive or force-disconnect another process's files.
    """
    def __init__(self, target, executable, env, *, owner=None, network_drive=None):
        if any(char in target for char in ('"', '\r', '\n', '\0')):
            raise ValueError("Project path contains an invalid CMD directory character")
        self._network_drive = network_drive if network_drive is not None and network_drive.share else None
        self.share = ntpath.splitdrive(target)[0] if self._network_drive is None and target.startswith("\\\\") else ""
        self.before = set()
        if self.share:
            for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                drive = letter + ":"
                try:
                    if _remote(drive) is not None:
                        self.before.add(drive)
                except OSError:
                    self.before.add(drive)  # Uncertain ownership is never ours.
        # CMD cannot start in a network share folder. When MCU Flasher itself runs from
        # a NAS, Raspberry Pi or other share, use its drive letter or this PC's own temp.
        parent = _local_directory(owner if owner is not None else tempfile.gettempdir())
        self.receipt = None
        if parent is None:
            parent = _local_scratch()
            if owner is not None:
                self.receipt = Path(tempfile.mkdtemp(prefix="mcu-cmd-", dir=owner))
        self.storage = tempfile.TemporaryDirectory(prefix="mcu-cmd-", dir=parent) if owner is None else None
        try:
            self.root = Path(self.storage.name if self.storage else tempfile.mkdtemp(prefix="mcu-cmd-", dir=parent))
        except BaseException:
            if self.receipt is not None:
                shutil.rmtree(self.receipt, ignore_errors=True)
            raise
        self.record = self.root / "drive.txt"
        script = self.root / "project.cmd"
        try:
            script.write_bytes(_STARTUP.replace("\n", "\r\n").encode("ascii"))
            if owner is not None and (self.share or self.receipt is not None):
                data = {"share": self.share, "before": sorted(self.before)}
                if self.receipt is not None:
                    data["local"] = str(self.root)
                ((self.receipt or self.root) / "owner.json").write_text(json.dumps(data), encoding="utf-8")
            shell_target = self._network_drive.acquire() if self._network_drive else target
        except BaseException:
            self._remove_storage()
            raise
        self.env = dict(env, MCU_TERMINAL_CWD=shell_target, MCU_TERMINAL_SHELL=executable,
                        MCU_TERMINAL_PROJECT=target,
                        MCU_TERMINAL_DRIVE_RECORD=str(self.record))
        self.argv = [executable, "/D", "/E:ON", "/V:OFF", "/C", str(script)]
        self.cwd = str(self.root)
    def _remove_storage(self):
        if self.storage:
            self.storage.cleanup()
        elif self.root.exists():
            shutil.rmtree(self.root)
        if self.receipt is not None and self.receipt.exists():
            shutil.rmtree(self.receipt)

    def close(self):
        if self._network_drive:
            drive, self._network_drive = self._network_drive, None
            drive.release()
        _release_drive(self.record, self.share, self.before)
        self._remove_storage()
