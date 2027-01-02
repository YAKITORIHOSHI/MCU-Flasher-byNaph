"""Tell a working npm OpenCode on Windows from a damaged one by its files.

opencode-ai ships ``bin/opencode.exe`` as a 479-byte placeholder script that
its postinstall replaces with the real executable from the platform package
(``opencode-windows-x64``, about 200 MB). An install stopped before that, or
one half-removed while OpenCode was running, leaves npm's ``opencode`` shims
launching the placeholder ("opencode-ai's postinstall script was not run") or
nothing at all. Nothing here runs OpenCode to decide: a slow or locked
``--version`` is not damage.

``prepare_plugin_packages`` runs on every OS before the assistant starts OpenCode.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Iterable, NamedTuple, Optional, Sequence

# @opencode/cli installs an ``opencode`` shim of its own; it is the wrong package here.
PACKAGES = ("@opencode/cli", "opencode-ai")
INSTALL_SPEC = "opencode-ai@latest"
SHIM_NAMES = ("opencode.cmd", "opencode.ps1", "opencode")
SHIM_PATTERN = "opencode*"
# cmd-shim writes "%dp0%\node_modules\...", its sh and ps1 shims "$basedir/node_modules/...".
_SHIM_TARGET = re.compile(r'(?:%dp0%|\$basedir)[\\/]+(node_modules[\\/][^"\r\n]+?)"')


class Damage(NamedTuple):
    prefix: Path  # the npm global directory holding the shims
    path: Path  # the shim or package found without its executable


def is_valid_pe_binary(path: Path | str) -> bool:
    """Return True for a real Windows executable: at least 1 KB, starting with ``MZ``."""
    try:
        candidate = Path(path)
        if not candidate.is_file() or candidate.stat().st_size < 1024:
            return False
        with candidate.open("rb") as stream:
            return stream.read(2) == b"MZ"
    except OSError:
        return False


def shim_target(shim: Path | str) -> Optional[Path]:
    """Return the package file an npm shim launches, or None for any other file."""
    shim = Path(shim)
    try:
        with shim.open("r", encoding="utf-8", errors="replace") as stream:
            text = stream.read(8192)
    except OSError:
        return None
    match = _SHIM_TARGET.search(text)
    if not match:
        return None
    return shim.parent.joinpath(*re.split(r"[\\/]+", match.group(1)))


def target_usable(target: Path, heal: Optional[Callable[[Path], bool]] = None) -> bool:
    """True when ``target`` is a real executable, after ``heal`` reruns a skipped postinstall."""
    if target.suffix.lower() != ".exe":
        return target.is_file()
    if is_valid_pe_binary(target):
        return True
    return bool(heal is not None and heal(target.parent) and is_valid_pe_binary(target))


def shim_usable(shim: Path | str, heal: Optional[Callable[[Path], bool]] = None) -> bool:
    """False only for an npm shim whose package executable is missing or a placeholder."""
    target = shim_target(shim)
    return target is None or target_usable(target, heal)


def running_executable() -> Optional[str]:
    """Return a running OpenCode CLI, excluding subprocesses such as opencode-pty."""
    try:
        import psutil
        for proc in psutil.process_iter(["name", "exe"]):
            try:
                name = (proc.info.get("name") or "").lower()
                exe = proc.info.get("exe") or ""
                if name in ("opencode.exe", "opencode") and exe:
                    path = Path(exe).resolve()
                    if path.name.lower() in ("opencode.exe", "opencode") and path.is_file():
                        return str(path)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
    except Exception:
        pass
    return None


def _launchable(path: Path, heal: Optional[Callable[[Path], bool]]) -> bool:
    try:
        if path.suffix.lower() == ".exe":
            return target_usable(path, heal)
        return path.is_file() and path.stat().st_size > 0 and shim_usable(path, heal)
    except OSError:
        return False


def find_cli(*, heal: Optional[Callable[[Path], bool]] = None,
             running: Optional[Callable[[], Optional[str]]] = None) -> Optional[str]:
    """Find the OpenCode command the user's shell would start, then known installations.

    Only Bootstrap passes ``heal``, which reruns a skipped postinstall; without it nothing changes.
    """
    # Match CMD's normal executable resolution before looking at process inventory.
    if sys.platform == "win32":
        found = shutil.which("opencode")
        if found and _launchable(Path(found), heal):
            return found
    for name in ("opencode.cmd", "opencode.exe", "opencode"):
        found = shutil.which(name)
        if found and _launchable(Path(found), heal):
            return found
    found = (running or running_executable)()
    if found:
        path = Path(found)
        if path.name.lower() in ("opencode.exe", *SHIM_NAMES) and _launchable(path, heal):
            return found
    if sys.platform != "win32":
        return None
    candidates = []
    for variable in ("APPDATA", "LOCALAPPDATA", "USERPROFILE"):
        base = os.environ.get(variable, "")
        if not base:
            continue
        base = Path(base)
        if variable == "APPDATA":
            candidates += [base / "npm" / "opencode.cmd",
                           base / "npm" / "node_modules" / "opencode-ai" / "bin" / "opencode.exe",
                           base / "npm" / "opencode.exe", base / "npm" / "opencode"]
        elif variable == "LOCALAPPDATA":
            # winget's link folder: Repair installs SST.opencode there, before a new PATH reaches the app.
            candidates += [base / "Microsoft" / "WinGet" / "Links" / "opencode.exe",
                           base / "Programs" / "opencode" / "opencode.exe", base / "opencode" / "opencode.exe",
                           base / "npm" / "opencode.cmd",
                           base / "npm" / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"]
        else:
            candidates += [base / ".opencode" / "bin" / "opencode.exe",
                           base / "AppData" / "Roaming" / "npm" / "opencode.cmd",
                           base / "AppData" / "Roaming" / "npm" / "node_modules" / "opencode-ai" / "bin" / "opencode.exe",
                           base / "AppData" / "Roaming" / "npm" / "opencode.exe"]
    candidates += [Path(r"C:\Program Files\nodejs\opencode.cmd"),
                   Path(r"C:\Program Files\nodejs\node_modules\opencode-ai\bin\opencode.exe")]
    for candidate in candidates:
        if candidate.is_file() and _launchable(candidate, heal):
            return str(candidate)
    return None


def find_damaged(directories: Iterable[Path],
                 heal: Optional[Callable[[Path], bool]] = None) -> Optional[Damage]:
    """Return the first npm OpenCode shim or package left without its real executable."""
    for directory in directories:
        directory = Path(directory)
        for name in SHIM_NAMES:
            shim = directory / name
            if shim.is_file() and not shim_usable(shim, heal):
                return Damage(directory, shim)
        for package in PACKAGES:
            package_dir = directory.joinpath("node_modules", *package.split("/"))
            if package_dir.is_dir() and not target_usable(package_dir / "bin" / "opencode.exe", heal):
                return Damage(directory, package_dir)
    return None


def remove_shims(directories: Iterable[Path]) -> list[Path]:
    """Delete leftover ``opencode*`` files in npm global directories; folders stay."""
    removed: list[Path] = []
    seen: set[str] = set()
    for directory in directories:
        key = os.path.normcase(os.path.normpath(str(directory)))
        if key in seen:
            continue
        seen.add(key)
        try:
            entries = sorted(Path(directory).glob(SHIM_PATTERN))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_file() or entry.is_symlink():
                    entry.unlink()
                    removed.append(entry)
            except OSError:
                pass
    return removed


def npm_environment() -> dict[str, str]:
    """The current environment without an ``ignore-scripts`` override: the postinstall must run."""
    return {key: value for key, value in os.environ.items()
            if key.lower() != "npm_config_ignore_scripts"}


def _end_process_tree(process: subprocess.Popen) -> None:
    """End npm and every child it started; killing npm.cmd alone leaves node writing."""
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=30,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        except Exception:
            pass
    try:
        process.kill()
    except Exception:
        pass


def run_npm(command: Sequence[str], timeout: float) -> subprocess.CompletedProcess:
    """Run one npm command; the result's ``timed_out`` says whether it was stopped."""
    process = subprocess.Popen(
        list(command),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=npm_environment(),
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    timed_out = False
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _end_process_tree(process)
        try:
            output, _ = process.communicate(timeout=10)
        except Exception:
            output = ""
        output = (output or "") + f"\n(stopped after {int(timeout)} s)"
    result = subprocess.CompletedProcess(list(command), 1 if timed_out else process.returncode, output or "")
    result.timed_out = timed_out
    return result


def _answer(executable: Path | str, word: str) -> str:
    """What OpenCode prints for one word, or nothing."""
    try:
        return subprocess.run(
            [str(executable), word], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def major_version(executable: Path | str) -> int:
    """OpenCode's first version number, or 0: from its npm package, or else from the program, which takes a second."""
    text = ""
    try:
        package = json.loads(((shim_target(executable) or Path(executable)).resolve().parent.parent
                              / "package.json").read_text(encoding="utf-8"))
        if package["name"] in PACKAGES:
            text = str(package["version"])
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        pass
    found = re.search(r"(\d+)\.\d+\.\d+", text or _answer(executable, "--version"))
    return int(found.group(1)) if found else 0


def private_server(executable: Path | str) -> tuple[str, ...]:
    """What keeps OpenCode 2 to a server of its own. OpenCode 1 has no other, and no word for it.

    OpenCode 2 leaves one server running behind all its windows. Everything that the app's assistant started
    ends with it, that server too, and each next start then waited 5 seconds for a server that was gone.
    """
    if major_version(executable) == 1:
        return ()
    return ("--standalone",) if "--standalone" in _answer(executable, "--help") else ()


_PLUGIN = "@opencode-ai/plugin"


def prepare_plugin_packages(executable: Path | str) -> bool:
    """Give OpenCode 1.x the plugin packages it would otherwise install while the user waits.

    OpenCode installs them into its settings folder when they are missing, on the thread that
    answers Enter: typing worked, but 1.19.6 took 70 s to accept a new account's API key. npm
    takes seconds with every file named (opencode_plugin_lock.json). OpenCode only checks that
    the package is there, not its version. True when this call installed them.
    """
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"
    staging = config / ".mcu-flasher-packages"
    try:
        if (config / "node_modules").is_dir() and (config / "package-lock.json").is_file():
            locked = json.loads((config / "package-lock.json").read_text(encoding="utf-8"))
            if _PLUGIN in locked["packages"][""]["dependencies"]:
                return False
        if (config / "package.json").exists():
            wanted = json.loads((config / "package.json").read_text(encoding="utf-8"))
            if set(wanted) != {"dependencies"} or set(wanted["dependencies"]) != {_PLUGIN}:
                return False  # The user's own packages: OpenCode's to install.
        if major_version(executable) != 1:
            return False  # OpenCode 2 installs none.
        from main.core.ai_agents import node_directory
        from src.modules.agent_setup import _npm_command, system_npm
        if not (system_npm() or node_directory()):
            return False
        npm, _path = _npm_command(on_line=lambda _line: None, cancelled=lambda: False)
        lock = Path(__file__).with_name("opencode_plugin_lock.json").read_text(encoding="utf-8")
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        (staging / "package-lock.json").write_text(lock, encoding="utf-8")
        (staging / "package.json").write_text(
            json.dumps({"dependencies": json.loads(lock)["packages"][""]["dependencies"]}, indent=2), encoding="utf-8")
        if run_npm([*npm, "ci", "--prefix", str(staging), "--ignore-scripts", "--no-audit", "--no-fund",
                    "--no-update-notifier", "--loglevel=error"], timeout=45).returncode:  # The assistant waits for it.
            return False
        shutil.rmtree(config / "node_modules", ignore_errors=True)  # An install that was cut short.
        for name in ("node_modules", "package.json", "package-lock.json"):  # The lock says the rest is complete.
            os.replace(staging / name, config / name)
        return True
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return False  # OpenCode then installs them itself, as before.
    finally:
        shutil.rmtree(staging, ignore_errors=True)
