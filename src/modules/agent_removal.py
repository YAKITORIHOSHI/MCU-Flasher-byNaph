"""Uninstall one coding agent's program for this account; its settings and sign-ins stay.

Only layouts MCU Flasher recognizes are removed: its own downloads (the isolated Hermes
folder, its agents folder) and the files each maker's installer writes for this account.
An install made with npm or Homebrew is removed by that tool; one made any other way is
described and left alone. The agent's own programs that still run, such as Hermes's
background gateway, are named in the question and closed first. Every path is checked again
just before it goes. What this account may not delete is given back to it by one step that
runs as administrator (elevation.py), and only then. Plan and remove on a worker thread.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import time

from main.core import ai_agents
from src.modules import elevation, opencode_npm


class RemovalError(RuntimeError):
    """Why an agent cannot be uninstalled, in words for the person who asked."""


@dataclass(frozen=True)
class RemovalPlan:
    agent_id: str
    name: str
    paths: tuple = ()           # Removed in this order: launchers, then program folders
    kept: tuple = ()            # Its settings and sign-ins, which stay
    tidy: tuple = ()            # Folders removed afterwards only if nothing is left in them
    manual: str = ""            # Instead of paths: how to remove an install made another way
    everything: bool = False    # Its settings and sign-ins are inside ``paths`` and go too
    size: int = 0               # Bytes in ``paths``, as shown before anything is removed
    command: tuple = ()         # Instead of paths: the package manager's own uninstall
    launcher: str = ""          # With ``command``: what has to be gone afterwards
    busy: tuple = ()            # Its programs that run now, as shown; they are closed first


def _windows() -> bool:
    return sys.platform == "win32"


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _inside(path, folder) -> bool:
    """Strictly inside ``folder`` (never the folder itself), compared without resolving links."""
    path, folder = _key(path), _key(folder).rstrip("\\/")
    return path.startswith(folder + os.sep)


def _same(first, second) -> bool:
    return _key(first) == _key(second)


def _local_appdata() -> Path | None:
    value = os.environ.get("LOCALAPPDATA", "").strip()
    return Path(value) if value else None


def _roots() -> list[Path]:
    """Folders an uninstall may remove things inside of; never one of these folders itself."""
    roots = [Path.home(), ai_agents.agents_root()]
    if _windows():
        roots += [Path(value) for value in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("APPDATA", ""))
                  if value.strip()]
    return roots


def _codex_home() -> Path:
    value = os.environ.get("CODEX_HOME", "").strip()
    return Path(value) if value else Path.home() / ".codex"


def _settings(agent_id: str) -> tuple:
    """Where an agent keeps its settings and sign-ins, where that is known; they stay."""
    home = Path.home()
    places = {"claude": (home / ".claude", home / ".claude.json"), "codex": (_codex_home(),)}.get(agent_id, ())
    return tuple(path for path in places if os.path.lexists(path))


def _old_copies(launcher: Path) -> list[Path]:
    """What an agent's self-update leaves beside its program, such as ``agy.1795635612002596960.old``."""
    pattern = re.compile(re.escape(launcher.name) + r"\.\d+\.old")
    try:
        return sorted(path for path in launcher.parent.iterdir() if pattern.fullmatch(path.name))
    except OSError:
        return []


def _maker_layout(spec, launcher: Path):
    """(paths, kept, tidy, everything) the maker's installer wrote for this account, or None."""
    home, windows = Path.home(), _windows()
    target = Path(os.path.realpath(launcher))
    local = _local_appdata()
    if spec.id == "claude":
        # The native installer: versions in ~/.local/share/claude, the command in ~/.local/bin.
        share = home / ".local/share/claude"
        if _same(launcher, home / ".local/bin" / ("claude.exe" if windows else "claude")):
            if launcher.is_symlink() and not _inside(target, share):
                return None
            paths = [launcher, *([share] if share.is_dir() and not share.is_symlink() else [])]
            return paths, _settings("claude"), (), False
        # The older installer kept its own npm folder there; ~/.claude itself is its settings.
        legacy = home / ".claude/local"
        if _inside(launcher, legacy) and legacy.is_dir() and not legacy.is_symlink():
            return [legacy], _settings("claude"), (), False
        return None
    if spec.id == "codex":
        # The standalone installer keeps its releases in <Codex home>/packages/standalone and
        # links the command to the current one.
        packages = next((parent for parent in target.parents
                         if parent.name == "standalone" and parent.parent.name == "packages"), None)
        if packages is not None and not packages.is_symlink():
            paths = [*([launcher] if not _inside(launcher, packages) else []), packages]
            return paths, _settings("codex"), (packages.parent,), False
        if windows and local is not None:
            folder = local / "Programs/OpenAI/Codex"
            if _inside(launcher, folder) and _inside(target, folder):
                return [folder], _settings("codex"), (folder.parent,), False
        return None
    if spec.id == "antigravity":
        if windows:
            folder = local / "agy/bin" if local is not None else None
            if folder is not None and _inside(launcher, folder) and _inside(target, folder):
                return [folder], (), (folder.parent,), False
            return None
        if _same(launcher.parent, home / ".local/bin") and not launcher.is_symlink():
            return [launcher, *_old_copies(launcher)], (), (), False
        return None
    if spec.id == "hermes" and windows and local is not None:
        # Hermes keeps its program, tools, settings and sign-ins together in one home.
        folder = local / "hermes"
        if _inside(launcher, folder) and _inside(target, folder):
            return [folder], (), (), True
    return None


def _package_file(launcher: Path) -> str:
    """The file a command starts, with /. npm links it, but on Windows it writes a script that names it."""
    shim = opencode_npm.shim_target(launcher) if _windows() else None
    return os.path.realpath(shim or launcher).replace("\\", "/")


def _packaged(spec, launcher: Path) -> tuple:
    """The npm or Homebrew command that removes an install made with it, or ()."""
    target = _package_file(launcher)
    found = re.match(r"(.*)/node_modules/((?:@[^/]+/)?[^/]+)/", target)
    if found:
        folder, package = Path(found.group(1)), found.group(2)
        # npm's own layout: <prefix>/node_modules on Windows, <prefix>/lib/node_modules elsewhere.
        if _windows():
            prefix, names = folder, ("npm.cmd",)
        elif folder.name == "lib":
            prefix, names = folder.parent, ("npm",)
        else:
            return ()
        node = ai_agents.node_directory()
        places = [launcher.parent, prefix, *([node] if node is not None else [])]
        npm = next((str(place / name) for place in places for name in names if (place / name).is_file()),
                   shutil.which(names[0]))
        return (npm, "uninstall", "--global", "--prefix", str(prefix), package) if npm else ()
    found = re.search(r"/(Cellar|Caskroom)/([^/]+)/", target)
    if found:
        brew = shutil.which("brew") or next((path for path in (
            "/opt/homebrew/bin/brew", "/usr/local/bin/brew", "/home/linuxbrew/.linuxbrew/bin/brew") if os.access(path, os.X_OK)), None)
        cask = ("--cask",) if found.group(1) == "Caskroom" else ()
        return (brew, "uninstall", *cask, found.group(2)) if brew else ()
    return ()


def _manual(spec, launcher: Path) -> str:
    """How to remove an install MCU Flasher did not make and cannot remove by itself."""
    target = _package_file(launcher)
    found = re.search(r"/node_modules/((?:@[^/]+/)?[^/]+)/", target)
    if found:
        return (f"{spec.name} at {launcher} was installed with npm, which was not found. "
                f"To uninstall it, run: npm uninstall -g {found.group(1)}")
    found = re.search(r"/(Cellar|Caskroom)/([^/]+)/", target)
    if found:
        cask = " --cask" if found.group(1) == "Caskroom" else ""
        return (f"{spec.name} at {launcher} was installed with Homebrew, which was not found. "
                f"To uninstall it, run: brew uninstall{cask} {found.group(2)}")
    return (f"MCU Flasher does not know how {spec.name} was installed at {launcher}, so it leaves it alone. "
            f"Remove it the way it was installed.")


def _check_paths(name: str, paths) -> None:
    """Every path is this account's, inside its own folders, and none is one of those folders."""
    roots = _roots()
    uid = getattr(os, "getuid", lambda: None)()
    for path in paths:
        if not any(_inside(path, root) for root in roots) or any(_same(path, root) for root in roots):
            raise RemovalError(f"{path} is outside the folders MCU Flasher may change, so {name} was left alone.")
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise RemovalError(f"{path} could not be checked: {exc.strerror or exc}") from exc
        if uid is not None and info.st_uid not in (uid, 0):     # What a sudo left there is still this account's agent.
            raise RemovalError(f"{path} belongs to another account, so {name} was left alone.")
        if stat.S_ISDIR(info.st_mode) and os.path.ismount(path):
            raise RemovalError(f"{path} is a separate drive, so {name} was left alone.")


def _size(paths) -> int:
    total = 0
    for path in paths:
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if not stat.S_ISDIR(info.st_mode):
            total += info.st_size
            continue
        for folder, _folders, files in os.walk(path, followlinks=False):
            for name in files:
                try:
                    total += os.lstat(os.path.join(folder, name)).st_size
                except OSError:
                    pass
    return total


def plan(agent_id: str, executable=None) -> RemovalPlan:
    """What uninstalling this agent removes and keeps; raises RemovalError with words otherwise."""
    spec = ai_agents.agent(agent_id)
    if spec.id != agent_id:
        raise RemovalError("MCU Flasher does not know this assistant.")
    if spec.builtin:
        raise RemovalError(f"{spec.name} comes with MCU Flasher, which needs it, so it is not uninstalled here.")
    found = executable or ai_agents.find_agent(spec.id)
    if not found:
        raise RemovalError(f"{spec.name} is not installed for this account.")
    launcher = Path(os.path.abspath(found))
    place = ai_agents.isolation(spec.id)
    if place is not None:
        if not _inside(launcher, place.root):
            raise RemovalError(f"{spec.name} at {launcher} is not MCU Flasher's own copy, so it was left alone.")
        layout = ([place.root], (), (), True)
    elif _inside(launcher, ai_agents.agent_prefix(spec.id)):
        # MCU Flasher downloaded it into its own folder: that folder is the whole program.
        layout = ([ai_agents.agent_prefix(spec.id)], _settings(spec.id), (), False)
    else:
        layout = _maker_layout(spec, launcher)
    if layout is None:
        command = _packaged(spec, launcher)
        if command:
            return RemovalPlan(spec.id, spec.name, kept=_settings(spec.id), command=command, launcher=str(launcher))
        return RemovalPlan(spec.id, spec.name, manual=_manual(spec, launcher))
    paths, kept, tidy, everything = layout
    paths = tuple(dict.fromkeys(Path(path) for path in paths))
    _check_paths(spec.name, paths)
    found = RemovalPlan(spec.id, spec.name, paths, tuple(kept), tuple(tidy), everything=everything, size=_size(paths))
    return replace(found, busy=tuple(running(found)))


def _processes(removal: RemovalPlan) -> list:
    """The processes that run from what would be removed, by their program or their command line."""
    try:
        import psutil
    except ImportError:
        return []
    prefixes = {_key(form) for path in removal.paths for form in (path, os.path.realpath(path))}

    def inside(text) -> bool:
        if not text or not os.path.isabs(text):
            return False
        text = _key(text.removesuffix(" (deleted)"))
        return any(text == prefix or text.startswith(prefix.rstrip("\\/") + os.sep) for prefix in prefixes)

    return [process for process in psutil.process_iter(["pid", "name", "exe", "cmdline"])
            if process.info.get("pid") != os.getpid()
            and (inside(process.info.get("exe")) or any(inside(arg) for arg in (process.info.get("cmdline") or [])[:8]))]


def running(removal: RemovalPlan) -> list[str]:
    """Programs that run from what would be removed, such as "claude (process 4242)"."""
    return [f"{process.info.get('name') or 'a program'} (process {process.info.get('pid')})"
            for process in _processes(removal)]


def _close_programs(removal: RemovalPlan) -> list[int]:
    """End the agent's own programs, which the question named; returns those this account may not end."""
    for _round in range(3):         # One of them may start another again before it ends itself.
        found = _processes(removal)
        if not found:
            return []
        import psutil
        refused = []
        for step in ("terminate", "kill"):
            for process in found:
                try:
                    getattr(process, step)()
                except psutil.NoSuchProcess:
                    pass
                except psutil.AccessDenied:
                    refused.append(process.pid)
            _gone, found = psutil.wait_procs(found, timeout=4)
            if not found:
                break
        if found and all(process.pid in refused for process in found):
            break
    return sorted({process.pid for process in _processes(removal)})


def _long(path) -> str:
    """A path that Windows also accepts past 260 characters, as an agent's deepest files are."""
    path = os.path.abspath(os.fspath(path))
    if sys.platform != "win32" or path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC" + path[1:] if path.startswith("\\\\") else "\\\\?\\" + path


def clear(path) -> list[tuple[str, OSError]]:
    """Remove a file, link or whole folder; go on past what cannot go and return that with its reason."""
    failures: dict[str, OSError] = {}

    def failed(function, item, error):
        """Windows keeps read-only files: clear the flag, once more, then leave it and go on."""
        error = error if isinstance(error, OSError) else error[1]
        if isinstance(error, FileNotFoundError) and not os.path.lexists(item):
            return
        try:
            os.chmod(item, stat.S_IWRITE | stat.S_IREAD | (stat.S_IEXEC if os.path.isdir(item) else 0))
            (os.rmdir if os.path.isdir(item) and not os.path.islink(item) else os.unlink)(item)
        except OSError as again:
            # A folder that is only "not empty" says nothing new beside what is left in it.
            failures.setdefault(os.fspath(item), error if isinstance(again, FileNotFoundError) else again)

    path = _long(path)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return []
    except OSError as exc:
        return [(path, exc)]
    if getattr(os.path, "isjunction", lambda _path: False)(path):
        try:
            os.rmdir(path)              # A junction goes; what it points to stays.
        except OSError as exc:
            return [(path, exc)]
        return []
    if not stat.S_ISDIR(info.st_mode):
        try:
            os.unlink(path)
        except OSError as exc:
            failed(os.unlink, path, exc)
    else:
        if not _windows():
            _open_folders(path)
        # Links inside are removed, never followed.
        shutil.rmtree(path, **({"onexc": failed} if sys.version_info >= (3, 12) else
                               {"onerror": lambda function, item, info: failed(function, item, info[1])}))
    return [(item, error) for item, error in failures.items() if os.path.lexists(item)]


def _open_folders(root) -> None:
    """Caches keep read-only folders, whose files cannot be deleted: open them, inside ``root`` only."""
    def opened(path):
        try:
            info = os.lstat(path)
            if stat.S_ISDIR(info.st_mode) and info.st_mode & stat.S_IRWXU != stat.S_IRWXU:
                os.chmod(path, stat.S_IMODE(info.st_mode) | stat.S_IRWXU)
        except OSError:
            pass
    opened(root)
    for folder, folders, _files in os.walk(root, followlinks=False):
        for name in folders:
            opened(os.path.join(folder, name))      # Before os.walk goes into it


def _needs_rights(error: OSError) -> bool:
    return getattr(error, "winerror", None) == 5 or isinstance(error, PermissionError) and getattr(
        error, "winerror", None) not in (32, 33)


def _shown(path: str) -> str:
    unc = "\\\\?\\UNC\\"
    return "\\\\" + path[len(unc):] if path.startswith(unc) else path.removeprefix("\\\\?\\")


def _reason(left) -> str:
    """The first file that would not go and why, with the program that holds it where Windows knows."""
    not_empty = (145, 39, 66)       # Windows, Linux and the BSDs: a folder with something left in it
    path, error = next(((path, error) for path, error in left
                        if (getattr(error, "winerror", None) or error.errno) not in not_empty), left[0])
    holders = []
    if sys.platform == "win32":
        from src.modules.file_access import blocking_processes
        holders = [f"{item.get('name') or 'a program'} (process {item.get('pid')})" for item in blocking_processes(_shown(path))]
    text = f"{_shown(path)}: {error.strerror or error}"
    return text + (f" It is open in {', '.join(holders[:3])}." if holders else "")


def _forget_path_entries(paths) -> None:
    """Take the removed folders out of this account's PATH on Windows, where installers put them."""
    if sys.platform != "win32":
        return
    import ctypes
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            value, kind = winreg.QueryValueEx(key, "Path")
            entries = value.split(";")
            kept = [entry for entry in entries if not entry.strip() or not any(
                _same(os.path.expandvars(entry.strip()), path) or _inside(os.path.expandvars(entry.strip()), path) for path in paths)]
            if kept == entries:
                return
            winreg.SetValueEx(key, "Path", 0, kind, ";".join(kept))
        # New programs read it only after this notice; nothing waits for a window that hangs.
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 1000, None)
    except OSError:
        pass            # An entry that names nothing does no harm.


def _run_command(removal: RemovalPlan) -> None:
    """The package manager's own uninstall, again as administrator where its folder needs that."""
    import subprocess
    program = removal.command[0]
    environment = {**os.environ, "PATH": os.pathsep.join([os.path.dirname(program), os.environ.get("PATH") or os.defpath])}
    try:
        result = subprocess.run(removal.command, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                                timeout=600, env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        said = (result.stderr or result.stdout or "").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        said = str(exc)
    if not os.path.lexists(removal.launcher):
        return
    if re.search(r"EACCES|EPERM|permission denied|not permitted|access is denied", said, re.I) and "npm" in os.path.basename(program):
        try:
            elevation.run(removal.command, timeout=600)
        except elevation.ElevationError as exc:
            raise RemovalError(f"{removal.name} was not uninstalled. {exc}") from exc
        if not os.path.lexists(removal.launcher):
            return
    last = next((line.strip() for line in reversed(said.splitlines()) if line.strip()), "")
    raise RemovalError(f"{removal.name} was not uninstalled. {last}".strip())


def _forget_installed() -> None:
    try:
        from main.core.file_utils import forget_installed_agents
        forget_installed_agents()       # Its sketch skills are retired when an assistant next starts.
    except Exception:
        pass


def remove(removal: RemovalPlan, *, wait=time.sleep) -> None:
    """Carry out a confirmed plan, after checking its paths and closing what runs from them."""
    if removal.command:
        try:
            _run_command(removal)
        finally:
            _forget_installed()
        return
    if not removal.paths:
        raise RemovalError(removal.manual or f"{removal.name} has nothing MCU Flasher can remove.")
    _check_paths(removal.name, removal.paths)
    refused = _close_programs(removal)
    left, asked, declined = [], False, ""
    for attempt in range(6):
        if asked or not refused:
            left = [failure for path in removal.paths for failure in clear(path)]
            if not left:
                break
        if not asked and (refused or attempt and any(_needs_rights(error) for _path, error in left)):
            # Another account's files or an elevated program: one step gives them to this account.
            asked = True
            try:
                elevation.reclaim([path for path in removal.paths if os.path.lexists(path)], refused)
            except elevation.ElevationError as exc:
                declined = f" {exc}"
            refused = []
        else:
            # An indexer, a virus scan or a program that is just closing lets go in a moment.
            refused = _close_programs(removal)
            wait(.5 * (attempt + 1))
    for folder in removal.tidy:
        try:
            if not any(Path(folder).iterdir()) and not any(_same(folder, root) for root in _roots()):
                os.rmdir(folder)
        except OSError:
            pass
    _forget_installed()
    if left:
        raise RemovalError(f"{removal.name} was not completely uninstalled.{declined} "
                           f"This could not be removed: {_reason(left)}")
    _forget_path_entries(removal.paths)


def describe(removal: RemovalPlan) -> str:
    """The confirmation's details: what goes, how much, and what stays."""
    home = str(Path.home())

    def shown(path) -> str:
        text = str(path)
        return "~" + text[len(home):] if text == home or _inside(text, home) else text

    size = removal.size
    amount = (f"about {size / 1e9:.1f} GB" if size >= 1e9 else f"about {max(1, round(size / 1e6))} MB"
              if size >= 1e6 else "less than 1 MB")
    if removal.command:
        lines = [f"MCU Flasher runs the uninstall of the tool that installed {removal.name}:",
                 "  " + " ".join((os.path.basename(removal.command[0]).removesuffix(".cmd"), *removal.command[1:])), ""]
    else:
        lines = [f"MCU Flasher removes {amount}:", *(f"  {shown(path)}" for path in removal.paths), ""]
    if removal.busy:
        more = f" and {len(removal.busy) - 3} more" if len(removal.busy) > 3 else ""
        lines += [f"{removal.name} is running and is closed first: {', '.join(removal.busy[:3])}{more}.", ""]
    if removal.everything:
        lines.append(f"{removal.name}'s settings, keys and sign-ins are inside it and are removed too.")
    elif removal.kept:
        lines.append(f"Your {removal.name} settings and sign-ins stay in "
                     + " and ".join(shown(path) for path in removal.kept)
                     + ", so a later download picks up where you left off.")
    else:
        lines.append(f"Your {removal.name} settings and sign-ins stay where {removal.name} keeps them.")
    return "\n".join(lines)
