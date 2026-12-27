"""Repair OpenCode from the AI Assistant list: back up, stop, uninstall every channel, wipe, reinstall.

These are the owner's own Windows and Linux repair steps. The configuration and auth.json are
copied to ~/opencode-backup-<date> first; sessions and the rest of OpenCode's data are wiped.
A step that needs an administrator (a system package, /usr/local/bin) asks for those rights through
the system's own prompt (elevation.py); declined, it is returned as a note. The app-owned Linux copy that Bootstrap
certifies is left alone; Bootstrap checks it on its own.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path


class RepairError(Exception):
    """Why the repair stopped, in words for the person who asked."""


@dataclass
class RepairResult:
    backup: Path
    removed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)      # Steps left to the person (they need admin rights)
    executable: str = ""


WINDOWS_INSTALL = ["winget", "install", "-e", "--id", "SST.opencode", "--disable-interactivity"]
LINUX_INSTALL = "curl -fsSL https://opencode.ai/install | bash"
_RC_FILES = (".bashrc", ".zshrc", ".profile", ".zprofile")


def _default_run(command, on_line, cancelled, timeout=1800) -> tuple[int, list[str]]:
    from src.modules import agent_setup
    try:
        return agent_setup.run_streamed(command, env=dict(os.environ), cwd=Path.home(), on_line=on_line,
                                        cancelled=cancelled, timeout=timeout)
    except agent_setup.AgentSetupError as exc:
        return 1, [str(exc)]


def _xdg(home: Path, environ, name: str, default: str) -> Path:
    value = environ.get(name, "")
    return Path(value) if value else home / default


def wiped_folders(home: Path, environ=None, windows: bool | None = None) -> list[Path]:
    """Every folder of OpenCode's settings, sign-ins, sessions and caches that the repair removes."""
    environ = os.environ if environ is None else environ
    windows = sys.platform == "win32" if windows is None else windows
    if windows:
        appdata = environ.get("APPDATA", "")
        found = [home / ".config" / "opencode", home / ".local" / "share" / "opencode",
                 home / ".local" / "state" / "opencode", home / ".cache" / "opencode"]
        return found + ([Path(appdata) / "ai.opencode.desktop"] if appdata else [])
    config = _xdg(home, environ, "XDG_CONFIG_HOME", ".config")
    data = _xdg(home, environ, "XDG_DATA_HOME", ".local/share")
    state = _xdg(home, environ, "XDG_STATE_HOME", ".local/state")
    cache = _xdg(home, environ, "XDG_CACHE_HOME", ".cache")
    return [config / "opencode", data / "opencode", state / "opencode", cache / "opencode",
            data / "ai.opencode.desktop", config / "ai.opencode.desktop", cache / "ai.opencode.desktop"]


def _remove(path: Path, removed: list[str], on_line) -> None:
    if not (path.exists() or path.is_symlink()):
        return
    from src.modules.agent_removal import clear
    left = clear(path)
    if left:
        raise left[0][1]
    removed.append(str(path))
    on_line(f"Removed {path}")


def backup(home: Path, environ=None, windows: bool | None = None, now=None) -> Path:
    """Copy the configuration folder and auth.json to ~/opencode-backup-<date>."""
    environ = os.environ if environ is None else environ
    windows = sys.platform == "win32" if windows is None else windows
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime(now))
    target = home / f"opencode-backup-{stamp}"
    suffix = 1
    while target.exists():
        suffix += 1
        target = home / f"opencode-backup-{stamp}-{suffix}"
    target.mkdir(parents=True)
    if windows:
        config, data = home / ".config", home / ".local" / "share"
    else:
        config = _xdg(home, environ, "XDG_CONFIG_HOME", ".config")
        data = _xdg(home, environ, "XDG_DATA_HOME", ".local/share")
    if (config / "opencode").is_dir():
        shutil.copytree(config / "opencode", target / "config", symlinks=True)
    if (data / "opencode" / "auth.json").is_file():
        shutil.copy2(data / "opencode" / "auth.json", target / "auth.json")
    return target


def strip_path_lines(text: str) -> str:
    """The lines OpenCode's installer added to a shell start file, removed."""
    kept = [line for line in text.splitlines(keepends=True)
            if line.rstrip("\r\n") != "# opencode" and ".opencode/bin" not in line]
    return "".join(kept)


def _elevated(command, on_line, message, timeout=900) -> bool:
    """One step again with administrator rights; False when it still failed or the person said no."""
    from src.modules import elevation
    on_line(message)
    try:
        return elevation.run(command, timeout=timeout) == 0
    except elevation.ElevationError:
        return False


def _stop(windows: bool, run, on_line, cancelled) -> None:
    on_line("Closing OpenCode…")
    if windows:
        run(["taskkill", "/F", "/T", "/IM", "opencode.exe"], on_line, cancelled, 60)
        run(["taskkill", "/F", "/T", "/IM", "opencode-desktop.exe"], on_line, cancelled, 60)
    else:
        run(["pkill", "-x", "opencode"], on_line, cancelled, 60)
        run(["pkill", "-x", "opencode-desktop"], on_line, cancelled, 60)
    time.sleep(1)


def _npm_uninstall(which, run, on_line, cancelled, notes) -> None:
    npm = which("npm")
    if not npm:
        return
    for package in ("opencode-ai", "@opencode/cli"):
        code, _lines = run([npm, "ls", "-g", package], lambda _line: None, cancelled, 120)
        if code != 0:
            continue
        on_line(f"Removing npm package {package}…")
        code, lines = run([npm, "uninstall", "-g", package], on_line, cancelled, 600)
        if code != 0 and not _elevated([npm, "uninstall", "-g", package], on_line,
                                       f"Removing npm package {package} as administrator…"):
            notes.append(f"npm could not remove {package}; run: sudo npm uninstall -g {package}")


def _windows(home, environ, which, run, on_line, cancelled, result) -> None:
    winget = which("winget")
    if winget:
        for package in ("SST.opencode", "SST.OpenCodeDesktop"):
            on_line(f"Uninstalling {package} with winget…")
            run([winget, "uninstall", "-e", "--id", package, "--disable-interactivity"], on_line, cancelled, 900)
    _npm_uninstall(which, run, on_line, cancelled, result.notes)
    scoop, choco = which("scoop"), which("choco")
    if scoop:
        run([scoop, "uninstall", "opencode"], on_line, cancelled, 600)
    if choco:
        code, _lines = run([choco, "uninstall", "opencode", "-y"], on_line, cancelled, 600)
        if code not in (0, 1605) and not _elevated([choco, "uninstall", "opencode", "-y"], on_line,     # 1605: not installed
                                                   "Uninstalling opencode with Chocolatey as administrator…"):
            result.notes.append("Chocolatey could not remove opencode; run as administrator: choco uninstall opencode -y")
    for folder in wiped_folders(home, environ, windows=True):
        _remove(folder, result.removed, on_line)
    if not winget:
        raise RepairError("OpenCode was removed, but winget is not on this computer, so it could not be "
                          "installed again. Install App Installer from the Microsoft Store, then run "
                          "Repair again, or close MCU Flasher and open it again so setup installs it.")
    on_line("Installing OpenCode with winget (SST.opencode)…")
    code, lines = run([winget, *WINDOWS_INSTALL[1:]], on_line, cancelled, 1800)
    if code != 0:
        tail = next((line for line in reversed(lines) if line.strip()), "")
        raise RepairError(f"OpenCode was removed, but winget could not install it again (exit {code}). {tail}".strip())


def _linux(home, environ, which, run, on_line, cancelled, result) -> None:
    _npm_uninstall(which, run, on_line, cancelled, result.notes)
    brew = which("brew")
    if brew:
        code, lines = run([brew, "list", "--formula"], lambda _line: None, cancelled, 120)
        if code == 0 and any(line.strip() == "opencode" for line in lines):
            on_line("Uninstalling opencode with Homebrew…")
            run([brew, "uninstall", "opencode"], on_line, cancelled, 600)
    if which("dpkg-query"):
        code, lines = run(["dpkg-query", "-W", "-f=${Package}\\n"], lambda _line: None, cancelled, 120)
        packages = [line.strip() for line in lines if re.match(r"(?i)^opencode", line.strip())]
        if packages and not _elevated(["/usr/bin/apt-get", "purge", "-y", *packages], on_line,
                                      "Removing the OpenCode desktop package as administrator…"):
            result.notes.append(f"Remove the OpenCode desktop package: sudo apt-get purge -y {' '.join(packages)}")
    elif which("rpm"):
        code, lines = run(["rpm", "-qa", "--qf", "%{NAME}\\n"], lambda _line: None, cancelled, 120)
        packages = [line.strip() for line in lines if re.match(r"(?i)^opencode", line.strip())]
        if packages and not _elevated(["/usr/bin/dnf", "remove", "-y", *packages], on_line,
                                      "Removing the OpenCode desktop package as administrator…"):
            result.notes.append(f"Remove the OpenCode desktop package: sudo dnf remove -y {' '.join(packages)}")
    try:
        images = [path for depth in ("*", "*/*", "*/*/*") for path in home.glob(depth)
                  if path.is_file() and re.search(r"(?i)opencode.*\.appimage$", path.name)]
    except OSError:
        images = []
    for image in images[:5]:
        result.notes.append(f"An OpenCode AppImage is at {image}; delete it by hand if you no longer use it.")
    for target in (home / ".opencode", home / "bin" / "opencode", home / ".local" / "bin" / "opencode"):
        _remove(target, result.removed, on_line)
    system = Path("/usr/local/bin/opencode")
    if system.exists() or system.is_symlink():
        try:
            _remove(system, result.removed, on_line)
        except OSError:
            if _elevated(["/usr/bin/rm", "-f", str(system)], on_line, "Removing the old system copy as administrator…"):
                result.removed.append(str(system))
            else:
                result.notes.append("Remove the old system copy: sudo rm -f /usr/local/bin/opencode")
    for name in _RC_FILES:
        rc = home / name
        if not rc.is_file():
            continue
        text = rc.read_text(encoding="utf-8", errors="surrogateescape")
        cleaned = strip_path_lines(text)
        if cleaned != text:
            shutil.copy2(rc, rc.with_name(rc.name + ".bak"))
            rc.write_text(cleaned, encoding="utf-8", errors="surrogateescape")
            on_line(f"Removed OpenCode's PATH lines from ~/{name} (old copy: ~/{name}.bak)")
    for folder in wiped_folders(home, environ, windows=False):
        _remove(folder, result.removed, on_line)
    if not which("curl"):
        raise RepairError("OpenCode was removed, but curl is not installed, so it could not be installed "
                          "again. Install curl (sudo apt-get install -y curl, or sudo dnf install -y curl), "
                          "then run Repair again.")
    on_line("Installing OpenCode from opencode.ai…")
    code, lines = run(["bash", "-c", LINUX_INSTALL], on_line, cancelled, 1800)
    if code != 0:
        tail = next((line for line in reversed(lines) if line.strip()), "")
        raise RepairError(f"OpenCode was removed, but its installer failed (exit {code}). {tail}".strip())


def repair(*, on_line=lambda _line: None, cancelled=lambda: False, home: Path | None = None, environ=None,
           windows: bool | None = None, which=shutil.which, run=_default_run) -> RepairResult:
    """Run the whole repair; raises RepairError with words when a step stops it."""
    home = Path.home() if home is None else home
    environ = os.environ if environ is None else environ
    windows = sys.platform == "win32" if windows is None else windows
    on_line("Backing up OpenCode's settings and sign-ins…")
    try:
        saved = backup(home, environ, windows)
    except OSError as exc:
        raise RepairError(f"Nothing was changed: OpenCode's settings could not be backed up ({exc}).") from exc
    result = RepairResult(backup=saved)
    on_line(f"Backup: {saved}")
    _stop(windows, run, on_line, cancelled)
    try:
        (_windows if windows else _linux)(home, environ, which, run, on_line, cancelled, result)
    except OSError as exc:
        raise RepairError(f"The repair stopped: {exc}. The backup is in {saved}.") from exc
    except RepairError as exc:
        raise RepairError(f"{exc} The backup is in {saved}.") from exc
    result.executable = installed_executable(home, environ, windows, which) or ""
    return result


def installed_executable(home: Path, environ=None, windows: bool | None = None, which=shutil.which) -> str | None:
    """Where the reinstalled OpenCode is, without waiting for a new PATH."""
    environ = os.environ if environ is None else environ
    windows = sys.platform == "win32" if windows is None else windows
    if windows:
        local = environ.get("LOCALAPPDATA", "")
        candidates = [Path(local) / "Microsoft" / "WinGet" / "Links" / "opencode.exe"] if local else []
    else:
        candidates = [home / ".opencode" / "bin" / "opencode"]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return which("opencode")


def describe(home: Path | None = None, windows: bool | None = None) -> str:
    """What the repair does, for the question before it starts."""
    windows = sys.platform == "win32" if windows is None else windows
    home = Path.home() if home is None else home
    source = "winget (SST.opencode)" if windows else "opencode.ai's installer"
    return ("OpenCode is closed, removed from every place it was installed (winget, npm, Scoop and "
            "Chocolatey on Windows; npm, Homebrew and its installer on Linux), and installed again from "
            f"{source}.\n\nIts settings and auth.json are copied to {home / 'opencode-backup-…'} first. "
            "Its sessions, sign-ins and caches are then removed, so you sign in to OpenCode again afterwards.")
