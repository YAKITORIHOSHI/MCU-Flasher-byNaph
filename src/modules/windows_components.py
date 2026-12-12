"""Where Windows components come from, and when Windows may ask for permission.

winget supplies what it packages (Arduino CLI, WebView2, Node.js LTS) and verifies
each download itself; the bundled installers remain for PCs without winget and for
the USB drivers, which winget does not package. Arduino CLI and Node.js can also be
unpacked for the current user alone, checked against their publisher's checksums, so
neither they nor their updates need an administrator.

A permission prompt is asked at most once per component and installer. A declined or
failed one is remembered for this user until setup or repair is run on purpose.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

WINGET_IDS = {
    "arduino_cli": "ArduinoSA.CLI",
    "webview2": "Microsoft.EdgeWebView2Runtime",
    "node": "OpenJS.NodeJS.LTS",
}
# Installed already, or nothing newer to install: the component check decides.
WINGET_ALREADY = frozenset((0x8A150061, 0x8A15002B, 0x8A15010D))
WINGET_PINNED_CERTIFICATE_MISMATCH = 0x8A15005E
ARDUINO_RELEASES = "https://github.com/arduino/arduino-cli/releases/download"
NODE_DIST = "https://nodejs.org/dist"
LEDGER_NAME = "machine_setup.json"
_MAX_PROMPTS = 2


class PromptLedger:
    """What this user was already asked to allow, one small JSON file."""

    def __init__(self, path):
        self.path = Path(path)

    def _read(self) -> dict:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        components = value.get("components") if isinstance(value, dict) and value.get("schema") == 1 else None
        return components if isinstance(components, dict) else {}

    def _write(self, components: dict) -> bool:
        temporary = self.path.with_name(f"{self.path.name}.tmp-{os.getpid()}")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps({"schema": 1, "components": components}, indent=2) + "\n", encoding="utf-8")
            os.replace(temporary, self.path)
            return True
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def settled(self, component: str, installer: str = "") -> str:
        """Why this component must not prompt again, or ""."""
        entry = self._read().get(component)
        if not isinstance(entry, dict) or entry.get("installer", "") != installer:
            return ""                                   # A different installer is a new question.
        outcome = str(entry.get("outcome") or "")
        if outcome in ("declined", "failed"):
            return outcome
        # "asked" without an answer means Setup was closed; ask once more, never forever.
        return "unanswered" if outcome == "asked" and int(entry.get("count") or 0) >= _MAX_PROMPTS else ""

    def record(self, component: str, outcome: str, installer: str = "") -> bool:
        components = self._read()
        if outcome == "done":
            return components.pop(component, None) is None or self._write(components)
        entry = components.get(component)
        same = isinstance(entry, dict) and entry.get("installer", "") == installer
        count = int(entry.get("count") or 0) if same else 0
        components[component] = {"outcome": outcome, "installer": installer, "count": count + (outcome == "asked"),
                                 "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        return self._write(components)

    def forget(self) -> None:
        """An explicit setup or repair asks again."""
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass


def installer_fingerprint(path) -> str:
    """Name an installer by its bytes, so an app update with the same one asks nothing new."""
    try:
        digest = hashlib.sha256()
        with Path(path).open("rb") as stream:
            for block in iter(lambda: stream.read(1 << 20), b""):
                digest.update(block)
        return f"{Path(path).name.casefold()}:{digest.hexdigest()[:24]}"
    except OSError:
        return ""


def winget_path() -> str | None:
    found = shutil.which("winget") or shutil.which("winget.exe")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA", "")
    candidate = Path(local) / "Microsoft" / "WindowsApps" / "winget.exe" if local else None
    try:
        return str(candidate) if candidate is not None and candidate.exists() else None
    except OSError:
        return None


def winget_command(winget: str, component: str, *, override: str = "", scope: str = "", version: str = "") -> list[str]:
    command = [winget, "install", "--exact", "--id", WINGET_IDS[component], "--source", "winget", "--silent",
               "--accept-source-agreements", "--accept-package-agreements", "--disable-interactivity"]
    if component == "node":
        command.append("--no-upgrade")
    if scope:
        command += ["--scope", scope]
    if version:
        command += ["--version", version]
    if override:
        command += ["--override", override]
    return command


def winget_install(component: str, *, timeout: float = 600, winget: str | None = None, run=subprocess.run,
                   override: str = "", scope: str = "", version: str = "", on_output=None) -> tuple[bool, str]:
    """Run winget for one known package; callers still verify the component itself."""
    if component not in WINGET_IDS:
        raise ValueError(f"No winget package is known for {component}")
    winget = winget or winget_path()
    if not winget:
        return False, "winget is not available on this PC"
    try:
        result = run(winget_command(winget, component, override=override, scope=scope, version=version),
                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                     encoding="utf-8", errors="replace", timeout=timeout,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        if on_output is not None and exc.output:
            output = exc.output.decode("utf-8", errors="replace") if isinstance(exc.output, bytes) else exc.output
            on_output(output)
        return False, f"winget did not finish within {int(timeout)} seconds"
    except OSError as exc:
        return False, f"winget could not start: {exc}"
    output = result.stdout or ""
    if on_output is not None and output:
        on_output(output)
    code = result.returncode & 0xFFFFFFFF
    if code == 0 or code in WINGET_ALREADY:
        return True, ""
    if code == WINGET_PINNED_CERTIFICATE_MISMATCH:
        return False, f"winget rejected the server certificate ({code:#010x})"
    message = f"winget exit {code:#010x}"
    if on_output is None:
        lines = [line.strip() for line in output.splitlines() if len(line.strip()) > 3]
        if lines:
            message += f": {lines[-1][:200]}"
    return False, message


def serial_driver_staged(*inf_names: str) -> bool:
    """Check for an exact, published OEM package, including when no device is attached."""
    import ctypes
    from ctypes import wintypes

    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    store = windows / "System32" / "DriverStore" / "FileRepository"
    get_published = ctypes.WinDLL("setupapi").SetupGetInfPublishedNameW
    get_published.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    get_published.restype = wintypes.BOOL
    published = ctypes.create_unicode_buffer(260)  # SetupAPI declares MAX_PATH for this result.
    try:
        for folder in store.iterdir():
            stem, separator, _ = folder.name.casefold().partition(".inf_")
            inf_name = stem + ".inf"
            if separator and inf_name in inf_names:
                inf = folder / inf_name
                if inf.is_file() and get_published(str(inf), published, len(published), None):
                    # Windows 11 answers with the bare published name (oem2.inf), not its path:
                    # published packages live in %SystemRoot%\INF.
                    published_inf = Path(published.value)
                    if not published_inf.is_absolute():
                        published_inf = windows / "INF" / published_inf.name
                    if published_inf.is_file():
                        return True
    except OSError:
        pass
    return False


def _close_installer_windows(job) -> None:
    """Ask visible windows of this installer and its owned children to close."""
    ctypes, wintypes, kernel = job.ctypes, job.wintypes, job.kernel
    user = ctypes.WinDLL("user32")
    window_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = (window_callback, wintypes.LPARAM)
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    user.IsWindowEnabled.argtypes = (wintypes.HWND,)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.IsProcessInJob.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))

    @window_callback
    def visit(window, _reserved):
        if not user.IsWindowVisible(window) or not user.IsWindowEnabled(window):
            return True
        pid = wintypes.DWORD()
        if not user.GetWindowThreadProcessId(window, ctypes.byref(pid)):
            return True
        process = kernel.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if process:
            try:
                owned = wintypes.BOOL()
                if kernel.IsProcessInJob(process, job.handle, ctypes.byref(owned)) and owned.value:
                    current = wintypes.DWORD()
                    if user.GetWindowThreadProcessId(window, ctypes.byref(current)) and current.value == pid.value:
                        user.PostMessageW(window, 0x0010, 0, 0)  # WM_CLOSE
            finally:
                kernel.CloseHandle(process)
        return True

    user.EnumWindows(visit, 0)


def on_network_share(path) -> bool:
    """True for a \\\\server\\share path or a drive letter mapped to one."""
    value = os.fspath(path)
    if value.startswith("\\\\?\\UNC\\") or (value.startswith("\\\\") and not value.startswith(("\\\\?\\", "\\\\.\\"))):
        return True
    if value.startswith("\\\\?\\"):
        value = value[4:]
    if sys.platform != "win32" or len(value) < 2 or value[1] != ":":
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(value[:2] + "\\") == 4  # DRIVE_REMOTE
    except (AttributeError, OSError):
        return False


def local_driver_source(source: Path, *, temp_root: Path | None = None, remote=None) -> Path:
    """A local copy of a bundled driver installer or package when the app runs from a network share.

    Windows stages a driver into its driver store only from a local folder: the WCH
    installer started from \\\\server\\share stops at "Driver Pre-install failure!"."""
    source = Path(source)
    if not (remote or on_network_share)(source):
        return source
    target_root = Path(temp_root or tempfile.gettempdir()) / "MCU-Flasher" / "drivers"
    target = target_root / source.name
    target_root.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(source, target)
    else:
        shutil.copy2(source, target)
    return target


def run_ch34x_installer(installer: Path, driver_ready, *, timeout: float = 600) -> bool:
    """Run the WCH window from the elevated setup worker and wait for Windows to publish the driver."""
    from src.modules.windows_tool_session import spawn_windows_job

    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 1  # SW_SHOWNORMAL
    process, job = spawn_windows_job(
        [str(installer)], cwd=installer.parent, startupinfo=startup,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    deadline = time.monotonic() + timeout
    try:
        while job.active_count():
            if driver_ready():
                # WCH can stay open on its result dialog. Give it a chance to exit normally.
                close_deadline = time.monotonic() + 3
                while job.active_count() and time.monotonic() < close_deadline:
                    _close_installer_windows(job)
                    time.sleep(0.5)
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for Windows to publish the CH34x driver.")
            time.sleep(1)
    finally:
        try:
            if job.active_count():
                job.stop()
            process.wait(timeout=2)
        finally:
            job.close()

    # Windows may publish a driver just after the vendor process exits.
    settle_deadline = min(deadline, time.monotonic() + 3)
    while not driver_ready():
        if time.monotonic() >= settle_deadline:
            return False
        time.sleep(0.5)
    return True


def _fetch_text(url: str, *, limit: int = 4 * 1024 * 1024) -> str:
    import urllib.request
    request = urllib.request.Request(url, headers={"User-Agent": "mcu-flasher-setup/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read(limit).decode("utf-8", errors="replace")


def published_sha256(listing: str, name: str) -> str:
    """The publisher's checksum for one exact file name, or ""."""
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    return ""


def arduino_cli_archive(version: str, machine: str | None = None) -> str:
    machine = (machine or platform.machine()).lower()
    return f"arduino-cli_{version}_Windows_{'ARM64' if machine in ('arm64', 'aarch64') else '64bit'}.zip"


def arduino_cli_user_folder() -> Path:
    from src.modules.platform_runtime import app_data_dir
    return app_data_dir() / "arduino-cli"


def _unpack(archive: Path, staging: Path, wanted=None) -> None:
    """Unpack a verified ZIP whose members stay inside the staging folder."""
    root = staging.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            if wanted is not None and not wanted(member.filename):
                continue
            target = (staging / member.filename).resolve()
            if target != root and root not in target.parents:
                raise ValueError(f"Archive member leaves its folder: {member.filename}")
            bundle.extract(member, staging)


def install_arduino_cli_for_user(version: str, *, folder: Path | None = None, download, fetch=_fetch_text,
                                 machine: str | None = None) -> Path:
    """Publish the official Arduino CLI for this user; needs no administrator.

    ``download(url, path, sha256)`` must verify the checksum it is given.
    """
    folder = Path(folder) if folder is not None else arduino_cli_user_folder()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[\w.]+)?", version):
        raise ValueError(f"Not an Arduino CLI version: {version!r}")
    name = arduino_cli_archive(version, machine)
    digest = published_sha256(fetch(f"{ARDUINO_RELEASES}/v{version}/{version}-checksums.txt"), name)
    if not digest:
        raise ValueError(f"Arduino publishes no checksum for {name}")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".arduino-cli-", dir=folder.parent) as staging:
        archive = Path(staging) / name
        download(f"{ARDUINO_RELEASES}/v{version}/{name}", archive, digest)
        content = Path(staging) / "content"
        content.mkdir()
        _unpack(archive, content, lambda member: member in ("arduino-cli.exe", "LICENSE.txt"))
        executable = content / "arduino-cli.exe"
        with executable.open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise ValueError("The Arduino CLI archive holds no Windows executable")
        folder.mkdir(parents=True, exist_ok=True)
        for item in content.iterdir():
            _publish(item, folder / item.name)
    return folder / "arduino-cli.exe"


def _publish(source: Path, target: Path) -> None:
    """Replace one file; a running executable is renamed aside first, as Windows allows."""
    try:
        os.replace(source, target)
        return
    except OSError:
        if not target.exists():
            raise
    retired = target.with_name(f"{target.name}.old-{os.getpid()}")
    os.replace(target, retired)
    try:
        os.replace(source, target)
    except OSError:
        os.replace(retired, target)
        raise
    try:
        retired.unlink()
    except OSError:
        pass        # Still in use; the next update replaces this file again.


def node_lts_release(fetch=_fetch_text) -> str:
    for entry in json.loads(fetch(f"{NODE_DIST}/index.json", limit=16 * 1024 * 1024)):
        if entry.get("lts") and re.fullmatch(r"v\d+\.\d+\.\d+", str(entry.get("version"))):
            return entry["version"]
    raise ValueError("Node.js publishes no LTS release")


def node_user_folder() -> Path:
    from src.modules.platform_runtime import app_data_dir
    return app_data_dir() / "nodejs"


def install_node_for_user(*, folder: Path | None = None, download, fetch=_fetch_text, version: str = "",
                          machine: str | None = None) -> Path:
    """Publish the official Node.js LTS for this user; needs no administrator."""
    folder = Path(folder) if folder is not None else node_user_folder()
    if folder.exists() and any(folder.iterdir()):
        raise OSError(f"{folder} already holds files; they were left unchanged")
    version = version or node_lts_release(fetch)
    machine = (machine or platform.machine()).lower()
    stem = f"node-{version}-win-{'arm64' if machine in ('arm64', 'aarch64') else 'x64'}"
    digest = published_sha256(fetch(f"{NODE_DIST}/{version}/SHASUMS256.txt"), f"{stem}.zip")
    if not digest:
        raise ValueError(f"Node.js publishes no checksum for {stem}.zip")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".nodejs-", dir=folder.parent) as staging:
        archive = Path(staging) / f"{stem}.zip"
        download(f"{NODE_DIST}/{version}/{stem}.zip", archive, digest)
        content = Path(staging) / "content"
        content.mkdir()
        _unpack(archive, content)
        unpacked = content / stem
        if not (unpacked / "node.exe").is_file() or not (unpacked / "npm.cmd").is_file():
            raise ValueError("The Node.js archive holds no node.exe and npm.cmd")
        if folder.exists():
            folder.rmdir()                              # Empty, as checked above.
        os.replace(unpacked, folder)
    return folder / "node.exe"


if __name__ == "__main__":
    sys.exit("This module is used by Setup.")
