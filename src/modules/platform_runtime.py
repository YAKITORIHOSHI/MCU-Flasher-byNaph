"""Host capabilities shared by launchers and the GUI (no Qt imports)."""
from __future__ import annotations

import errno
import json
import os
import platform
import shutil
import stat
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

APP_ROOT = Path(__file__).resolve().parents[2]


def host_info() -> dict[str, str | bool]:
    system = platform.system()
    release = {}
    if system == "Linux":
        try:
            release = platform.freedesktop_os_release()
        except (OSError, AttributeError):
            pass
    distro = release.get("ID", "")
    return {
        "system": system,
        "name": release.get("PRETTY_NAME", system),
        "distribution": distro,
        "ubuntu": distro == "ubuntu",
        "ubuntu_like": distro == "ubuntu" or "ubuntu" in release.get("ID_LIKE", "").split(),
        "windows": system == "Windows",
        "linux": system == "Linux",
        "architecture": platform.machine(),
    }


def native_env_name() -> str:
    """This host's private environment folder; each OS keeps its own."""
    return ".venv-linux"


def native_tools_name() -> str:
    """This host's app-owned CLI tool folder; receipts name the exact OS and CPU."""
    return ".ubuntu-tools"


def repair_command() -> str:
    """The entry that repairs this host's runtime, for messages that name it."""
    if sys.platform.startswith("linux"):
        return "bash direct/ubuntu/run.sh --repair"
    return "direct/windows/run.vbs --repair"


def _native_xdg_base(name: str, fallback: Path) -> Path:
    """Ignore relative and copied Windows values when selecting native stores."""
    value = os.environ.get(name) or ""
    if value and PurePosixPath(value).is_absolute() and not PureWindowsPath(value).drive:
        return Path(value)
    return fallback


def app_home(root: Path | str | None = None, *, system: str | None = None) -> Path:
    """Everything this copy writes for its user stays in its own src folder: deleting the folder removes it all.

    Each operating system keeps its own folder: Windows and Ubuntu can run one copy from a network share.
    """
    system = sys.platform if system is None else system
    name = "windows" if system == "win32" else "linux"
    return Path(root or APP_ROOT) / "src" / ".user-data" / name


def app_cache_dir() -> Path:
    return app_home() / "cache"


def app_data_dir() -> Path:
    """This account's app-owned data: helpers it downloaded, never sketches or settings."""
    return app_home() / "data"


def app_state_dir() -> Path:
    """Locks, crash records and update staging; MCU_FLASHER_STATE_DIR moves them for tests."""
    override = os.environ.get("MCU_FLASHER_STATE_DIR", "").strip()
    return Path(os.path.expandvars(os.path.expanduser(override))) if override else app_home() / "state"


def default_download_dir() -> Path:
    """Boards, libraries and Cloud sketches: the user's own folder, outside the app, unless they choose another."""
    return Path.home() / "Documents" / "_MCUFlasherByNaph_src"


def native_platformio_dir(root: Path | str | None = None) -> Path:
    """Separate native toolchains from portable Windows executables (src/.platformio-mcu-gui).

    shortcut: a copy whose path holds a space fails PlatformIO's ESP-IDF framework builds; give
    PlatformIO a space-free link if a copy has to live in such a folder.
    """
    return app_home(root) / "platformio" / platform.machine()


def _is_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(os.path, "isjunction", lambda _path: False)(path))


def _discard(path: Path) -> None:
    def writable(function, name, _error):
        os.chmod(name, stat.S_IWRITE)  # Windows refuses to delete read-only files.
        function(name)

    if path.is_dir() and not _is_link(path):
        if os.name == "nt":
            shutil.rmtree(path, onexc=writable)
        else:
            shutil.rmtree(path)
    else:
        path.unlink()


def _move(old: Path, new: Path) -> None:
    new.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(old, new)  # The same drive: instant, and nothing is half moved.
        return
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, "winerror", None) != 17:
            raise  # In use: the next start retries it.
    # Another drive or a network share: copy beside the target, publish it, then delete the old copy.
    staging = new.with_name(f".{new.name}.moving")
    if staging.exists() or staging.is_symlink():
        _discard(staging)  # Left by an interrupted start.
    if old.is_dir():
        shutil.copytree(old, staging, symlinks=True)
    else:
        shutil.copy2(old, staging)
    os.rename(staging, new)
    _discard(old)


def _adopt(old: Path, new: Path) -> None:
    """Move an earlier version's folder or file into this copy; what the copy already holds wins.

    Links stay where they are: the Windows short-path namespaces hold only links into the app.
    """
    if _is_link(old) or not old.exists():
        return
    if not old.is_dir():
        if new.is_file():
            old.unlink()
        elif not new.exists():
            _move(old, new)
        return
    if new.exists() and not new.is_dir():
        return
    for child in list(old.iterdir()):
        target = new / child.name
        if _is_link(child):
            continue
        try:
            if child.is_dir() and target.is_dir():
                _adopt(child, target)
            elif not target.exists():
                _move(child, target)
            elif child.is_file() and target.is_file():
                child.unlink()
        except OSError:
            pass  # In use or unreadable: the next start retries it.
    try:
        old.rmdir()
    except OSError:
        pass  # Links, or something that could not move yet.


def _make_private(folder: Path) -> None:
    """Secrets live here (the owner password hash, cloud sign-ins): other accounts may read the app folder, not this."""
    if os.name != "nt":
        os.chmod(folder, 0o700)
        return
    import ctypes
    import subprocess
    if (folder / ".private").exists() or ctypes.windll.kernel32.GetDriveTypeW(folder.anchor) == 4:
        return  # Done, or a network share, whose own permissions apply.
    account = "\\".join(filter(None, (os.environ.get("USERDOMAIN"), os.environ.get("USERNAME"))))
    # This account, SYSTEM and Administrators only; the folder's owner needs no elevation for this.
    done = subprocess.run(["icacls", str(folder), "/inheritance:r", "/grant:r", f"{account}:(OI)(CI)F",
                           "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"],
                          capture_output=True, timeout=300, creationflags=subprocess.CREATE_NO_WINDOW)
    if done.returncode == 0:
        (folder / ".private").touch()


def _rewrite_paths(settings: Path, moved: list) -> None:
    """Recent and open projects inside a moved folder keep pointing at it."""
    try:
        data = json.loads(settings.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return

    def fixed(value):
        if isinstance(value, dict):
            return {key: fixed(item) for key, item in value.items()}
        if isinstance(value, list):
            return [fixed(item) for item in value]
        if isinstance(value, str) and value and Path(value).is_absolute():
            for old, new in moved:
                if Path(value).is_relative_to(old):
                    return str(new / Path(value).relative_to(old))
        return value

    if (updated := fixed(data)) != data:
        staged = settings.with_name(settings.name + ".moving")
        staged.write_text(json.dumps(updated, indent=2), encoding="utf-8")
        os.replace(staged, settings)


def reclaim_outside_data(report=None) -> None:
    """Move what earlier versions kept outside the app (per-user folders, home) into src; downloads go to Documents."""
    import subprocess
    folder = app_home()
    folder.mkdir(parents=True, exist_ok=True)
    try:
        _make_private(folder)
    except (OSError, subprocess.SubprocessError):
        pass
    # One start moves at a time: a second one would delete the first one's staged copy.
    with open(folder / ".moving.lock", "a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return  # Another start is moving them now.
        try:
            _reclaim(report)
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def _reclaim(report) -> None:
    home = Path.home()
    cache, data, state = app_cache_dir(), app_data_dir(), app_home() / "state"
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        moves = [
            (local / ".mcuflasher-app", cache),
            (local / "MCUFlasherByNaph" / "agents", data / "agents"),
            (local / "MCUFlasherByNaph", state),
            (local / "MCUFlasher" / ".owner_portal", data / "owner-portal"),
            (local / "MCUFlasher" / "cloud", data / "cloud"),
            (local / "mcu-flasher-lite", app_home() / "lite"),
        ]
        empty = [local / "MCUFlasher"]
    else:
        share = _native_xdg_base("XDG_DATA_HOME", home / ".local" / "share")
        moves = [
            (_native_xdg_base("XDG_CACHE_HOME", home / ".cache") / "mcu-flasher", cache),
            (share / "mcu-flasher" / "platformio", app_home() / "platformio"),
            (share / "mcu-flasher" / "cloud", data / "cloud"),
            (share / "mcu-flasher" / "agents", data / "agents"),
            (_native_xdg_base("XDG_STATE_HOME", home / ".local" / "state") / "mcu-flasher", state),
            (share / "mcu-flasher-lite", app_home() / "lite"),
            (home / ".mcu_flasher" / ".owner_portal", data / "owner-portal"),
            (home / ".mcu_flasher_owner", data / "owner-portal"),
            # An earlier crash recorder used the Windows folder names on every system.
            (home / "AppData" / "Local" / "MCUFlasherByNaph", state),
            (home / "AppData" / "Local" / ".mcuflasher-app", cache),
        ]
        # The per-user Ubuntu installation (mcu-flasher/application) keeps its own folder.
        empty = [share / "mcu-flasher", home / ".mcu_flasher", home / "AppData" / "Local", home / "AppData"]
    moved = []
    # Boards, Libs and Cloud sketches belong in Documents: return the folder an earlier version moved into src,
    # whole (a part left behind would never be retried), unless Documents already holds one; nothing is merged.
    documents, inside = default_download_dir(), APP_ROOT / "src" / ".user-data" / "downloads"
    try:
        (inside / ".private").unlink(missing_ok=True)  # That version's Windows privacy marker.
        if not _is_link(inside) and inside.is_dir() and any(inside.iterdir()):
            if documents.is_dir() and not _is_link(documents) and not any(documents.iterdir()):
                documents.rmdir()  # An empty default the app created gives way.
            if not documents.exists():
                if report is not None:
                    report(f"Moving {inside} to {documents}…")
                _move(inside, documents)
                moved.append((inside, documents))
    except OSError:
        pass  # In use: the next start retries it.
    for old, new in moves:
        try:
            # The Windows short-path namespace always holds its links: only real content is news.
            if _is_link(old) or not (old.is_file() or old.is_dir() and any(
                    not _is_link(child) for child in old.iterdir())):
                continue
            if report is not None:
                report(f"Moving {old} to {new}…")
            moved.append((old, new))
            _adopt(old, new)
        except OSError:
            pass
    config = home / ".mcu_gui_config.json"
    try:
        if config.is_file() and not _is_link(config):
            if isinstance(json.loads(config.read_text(encoding="utf-8")), dict):
                # The per-user copy was the authoritative one.
                shutil.copyfile(config, APP_ROOT / "src" / "gui_config.json")
            config.unlink()
        (home / ".mcu_gui_config.json.lock").unlink(missing_ok=True)
    except (OSError, ValueError):
        pass
    for settings in (APP_ROOT / "src" / "gui_config.json", app_home() / "lite" / "settings.json"):
        if moved:
            _rewrite_paths(settings, moved)
    for folder in empty:
        try:
            folder.rmdir()
        except OSError:
            pass
    if sys.platform == "win32":
        try:
            from src.modules.micropython_tools import reclaim_relocated_store
            reclaim_relocated_store()
        except (ImportError, OSError):
            pass


def recommended_folders() -> list[Path]:
    """Where this system keeps applications: Program Files, or on Linux the folder its setup installs."""
    if sys.platform == "win32":
        names = ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")
        return [Path(os.environ[name]) for name in names if os.environ.get(name)] or [Path(r"C:\Program Files")]
    # Not /opt: the app never runs as root, so it could not write its own folder there.
    return [_native_xdg_base("XDG_DATA_HOME", Path.home() / ".local/share") / "mcu-flasher" / "application"]


def in_recommended_folder(root: Path | str | None = None) -> bool:
    folder = Path(os.path.normcase(os.path.abspath(root or APP_ROOT)))
    return any(folder.is_relative_to(os.path.normcase(os.path.abspath(base))) for base in recommended_folders())


def _writable() -> bool:
    probe = APP_ROOT / "src" / f".write-check-{os.getpid()}"
    try:
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def grant_folder_access() -> bool:
    """A copy in Program Files keeps everything it saves inside its folder: let this account write there, once.

    False when the folder stays read-only: the copy cannot keep its settings or downloads.
    """
    if sys.platform != "win32" or not in_recommended_folder() or _writable():
        return True
    import subprocess
    account = "\\".join(filter(None, (os.environ.get("USERDOMAIN"), os.environ.get("USERNAME"))))
    arguments = ", ".join("'\"" + value.replace("'", "''") + "\"'"
                          for value in (str(APP_ROOT), "/grant", f"{account}:(OI)(CI)M"))
    # One permission prompt: Modify for this account, inherited by everything in the folder.
    try:
        subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                        f"Start-Process icacls.exe -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList {arguments}"],
                       capture_output=True, timeout=600, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        pass  # Declined or unavailable.
    return _writable()


def _serial_port_group(port: str) -> tuple[str, bool] | None:
    """(group that owns a Linux serial port this account cannot open, whether the account is already
    listed in it). None when the port opens, is missing, or is not a Linux device node."""
    if not (sys.platform.startswith("linux") and port and port.startswith("/dev/") and Path(port).exists()):
        return None
    if os.access(port, os.R_OK | os.W_OK):
        return None
    try:
        import grp
        import pwd
        gid = os.stat(port).st_gid
        group = grp.getgrgid(gid)
        account = pwd.getpwuid(os.getuid())
    except (KeyError, OSError, ImportError):
        return ("dialout", False)
    return group.gr_name, account.pw_name in group.gr_mem or account.pw_gid == gid


def serial_access_group(port: str) -> str | None:
    """The group this account still has to join so it can open the port, or None."""
    state = _serial_port_group(port)
    if not state or state[1] or state[0] == "root":
        return None
    return state[0]


def serial_access_command(group: str) -> list[str] | None:
    """The desktop-authenticated command that adds this account to the group, or None."""
    if not sys.platform.startswith("linux") or not group or os.geteuid() == 0:
        return None
    pkexec, usermod = Path("/usr/bin/pkexec"), Path("/usr/sbin/usermod")
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    if not (os.access(pkexec, os.X_OK) and os.access(usermod, os.X_OK)):
        return None
    import pwd
    return [str(pkexec), str(usermod), "-aG", group, pwd.getpwuid(os.getuid()).pw_name]


_SERIAL_GROUPS = ("dialout", "uucp")  # Debian, Ubuntu, Mint and Fedora use dialout; Arch uses uucp.
_REGAINED = "MCU_FLASHER_SERIAL_GROUP"


def serial_group_to_regain() -> str | None:
    """A serial-port group this account is listed in that this process does not hold: the account
    joined it after the desktop session started, so every app opened from that session lacks it."""
    if not sys.platform.startswith("linux") or os.geteuid() == 0 or os.environ.get(_REGAINED):
        return None
    try:
        import grp
        import pwd
        account = pwd.getpwuid(os.getuid()).pw_name
        held = set(os.getgroups()) | {os.getgid(), os.getegid()}
        for name in _SERIAL_GROUPS:
            try:
                entry = grp.getgrnam(name)
            except KeyError:
                continue
            if account in entry.gr_mem and entry.gr_gid not in held:
                return name
    except (ImportError, KeyError, OSError):
        pass
    return None


def regain_serial_group() -> None:
    """Reopen MCU Flasher inside the serial-port group its account already joined, so a board's port
    opens without signing out and back in. `sg` asks a listed member for no password; if it would
    ask, or does not give the group, MCU Flasher simply carries on without it."""
    import shlex
    import subprocess
    group = serial_group_to_regain()
    sg = shutil.which("sg") if group else None
    if not sg:
        return
    try:
        gid = __import__("grp").getgrnam(group).gr_gid
        probe = subprocess.run([sg, group, "-c", "id -G"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=5)
    except (OSError, KeyError, subprocess.SubprocessError):
        return
    if probe.returncode != 0 or str(gid) not in probe.stdout.split():
        return
    os.environ[_REGAINED] = group  # Never asked again in this process or what it starts.
    argv = list(getattr(sys, "orig_argv", None) or [sys.executable, *sys.argv])
    argv[0] = sys.executable
    try:
        os.execv(sg, [sg, group, "-c", "exec " + shlex.join(argv)])
    except OSError:
        os.environ.pop(_REGAINED, None)


def keep_files_private_to_group() -> None:
    """Inside `sg`, new files belong to the serial group: keep them unwritable by its members."""
    if sys.platform.startswith("linux") and os.environ.get(_REGAINED):
        os.umask(os.umask(0o022) | 0o022)


def serial_access_hint(port: str) -> str:
    state = _serial_port_group(port)
    if state:
        group, listed = state
        if listed:
            return (f"Access denied to {port}. Your account is in the {group} group now, but MCU Flasher "
                    "started before it joined. Close MCU Flasher and open it again, then try again.")
        return (
            f"Access denied to {port}. Your account is not in the {group} group that owns it. "
            f"Run `sudo usermod -aG {group} $USER`, "
            "then close MCU Flasher and open it again."
        )
    return "Check that the device is connected and no other application is using its serial port."
