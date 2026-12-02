#!/usr/bin/env python3
"""
bootstrap.py — MCU Upload GUI Dependency Bootstrap
==================================================
Ensures pip, pyserial, psutil, pywin32 (Windows), pywebview, pywinpty,
websockets, esptool, certifi, PlatformIO Core, and the WebView2 runtime are
installed and verified before launching the main GUI. Online version checks
are kept out of this short-lived launcher process so a slow network cannot
leave child interpreters behind.

Called by MCU-Flash-GUI.vbs. The private runtime ships Qt, so the setup window
opens immediately. If those packages are missing or damaged, a plain-text view
reports progress until they are repaired, then the same setup moves to Qt.
Verified warm launches use a local health snapshot. First runs, changed
installations, explicit repair and recorded crashes run dependency verification.
"""

import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import tempfile
import time
import importlib.util
import importlib.machinery
from pathlib import Path
from typing import Optional, Sequence, Any

def _configure_windows_dpi_awareness() -> None:
    """Keep the setup window sharp and correctly sized on mixed-DPI displays."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)  # Per-monitor v2
        except Exception:
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor
            except Exception:
                ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


_configure_windows_dpi_awareness()

def _suppress_windows_error_dialogs() -> None:
    """Suppress Windows modal error dialogs (such as 'Unsupported 16-Bit Application')."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        # SEM_FAILCRITICALERRORS (1) | SEM_NOGPFAULTERRORBOX (2) | SEM_NOOPENFILEERRORBOX (0x8000)
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    except Exception:
        pass

_suppress_windows_error_dialogs()

# Configure stdout/stderr to use UTF-8 encoding on Windows to prevent UnicodeEncodeError
if sys.platform == "win32":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            getattr(sys.stdout, "reconfigure")(encoding="utf-8")
        if hasattr(sys.stderr, "reconfigure"):
            getattr(sys.stderr, "reconfigure")(encoding="utf-8")
    except Exception:
        pass

if getattr(sys, 'frozen', False):
    SCRIPT_DIR = Path(sys.executable).resolve().parent
else:
    SCRIPT_DIR = Path(__file__).resolve().parent.parent.parent

# Add src/modules to sys.path
_modules_dir = SCRIPT_DIR / "src" / "modules"
if str(_modules_dir) not in sys.path:
    sys.path.insert(0, str(_modules_dir))

# Strict enforcement: NEVER run under desktop/system Python
from private_python_guard import enforce_private_python
enforce_private_python()

def purge_python_cache(root_dir: Path | str = SCRIPT_DIR) -> None:
    """Purge all __pycache__ directories and *.pyc/*.pyo files recursively."""
    try:
        root_path = Path(root_dir).resolve()
        skip_dirs = {
            ".git", ".pio", ".mcu_flasher_build_cache",
            "node_modules", ".vscode",
        }
        for current_root, dirs, files in os.walk(root_path):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            if Path(current_root).name == "__pycache__":
                try:
                    shutil.rmtree(current_root, ignore_errors=True)
                except Exception:
                    pass
                continue
            for f in files:
                if f.lower().endswith((".pyc", ".pyo")):
                    try:
                        (Path(current_root) / f).unlink(missing_ok=True)
                    except Exception:
                        pass
    except Exception:
        pass

BOOTSTRAP_CONFIG_FILE = (
    SCRIPT_DIR / "src" / "dbs" / "bootstrap_config.json"
    if (SCRIPT_DIR / "src" / "dbs" / "bootstrap_config.json").exists() or not (SCRIPT_DIR / "bootstrap_config.json").exists()
    else SCRIPT_DIR / "bootstrap_config.json"
)
_ORIGINAL_PYTHON_EXECUTABLE = str(Path(sys.executable).resolve())
_BOOTSTRAP_LOG_LOCK = threading.Lock()
_BOOTSTRAP_LOG_FILE = (
    SCRIPT_DIR
    / "logs"
    / f"bootstrap-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.log"
)
_BOOTSTRAP_STARTUP_NOTE = ""
_gui: Any = None


def get_bootstrap_log_file() -> Path:
    """Return the complete log for this specific bootstrap run."""
    return _BOOTSTRAP_LOG_FILE


def _find_installer_file(filename: str) -> Path:
    """Find a bundled installer file in SCRIPT_DIR/installers or parent project root installers."""
    candidates = [
        SCRIPT_DIR / "installers" / filename,
        SCRIPT_DIR.parent / "installers" / filename,
        SCRIPT_DIR.parent.parent / "installers" / filename,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return SCRIPT_DIR / "installers" / filename


def _find_installer_dir(dirname: str) -> Path:
    """Find a bundled installer directory in SCRIPT_DIR/installers or parent project root installers."""
    candidates = [
        SCRIPT_DIR / "installers" / dirname,
        SCRIPT_DIR.parent / "installers" / dirname,
        SCRIPT_DIR.parent.parent / "installers" / dirname,
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return SCRIPT_DIR / "installers" / dirname


def _record_bootstrap_log(level: str, message: str) -> None:
    """Append one timestamped event to the durable per-run bootstrap log."""
    try:
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        lines = str(message).replace("\r\n", "\n").replace("\r", "\n").split("\n")
        with _BOOTSTRAP_LOG_LOCK:
            _BOOTSTRAP_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with _BOOTSTRAP_LOG_FILE.open("a", encoding="utf-8") as log_file:
                for line in lines:
                    log_file.write(f"{timestamp} [{level}] {line}\n")
    except Exception:
        # Logging must never prevent setup from continuing on a read-only or
        # partially copied project folder.
        pass


def _record_bootstrap_exception(context: str) -> None:
    """Record the active exception, including its traceback, without hiding it."""
    import traceback

    _record_bootstrap_log("ERROR", f"{context}\n{traceback.format_exc().rstrip()}")


def _recover_stale_update_processes() -> int:
    """Remove only orphaned update probes from older app versions.

    Older bootstraps launched one ``python -m pip show`` process per package
    from daemon threads. When the bootstrap window closed, those children
    could outlive their parent. Recovery is deliberately narrow: it requires
    a Python executable, this application's directory, and the exact pip
    ``show`` operation. Unrelated Python programs and active build processes
    are never targeted.
    """
    if sys.platform != "win32":
        return 0

    try:
        import psutil
    except Exception:
        return 0

    project_marker = str(SCRIPT_DIR).replace("/", "\\").lower()
    cleaned = 0
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if proc.pid == os.getpid():
                continue
            name = (proc.info.get("name") or "").lower()
            if name not in {"python.exe", "pythonw.exe", "py.exe", "pyw.exe"}:
                continue
            cmdline = proc.info.get("cmdline") or []
            command = " ".join(str(part) for part in cmdline).replace("/", "\\").lower()
            if project_marker not in command:
                continue
            if "-m" not in command or "pip" not in command or "show" not in command:
                continue
            proc.kill()
            cleaned += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
            continue
        except Exception:
            continue
    return cleaned

def load_bootstrap_config() -> dict:
    if BOOTSTRAP_CONFIG_FILE.is_file():
        try:
            return json.loads(BOOTSTRAP_CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}

def save_bootstrap_config(cfg: dict) -> bool:
    """Keep the previous setup preferences intact if replacement fails."""
    import tempfile
    temporary = None
    try:
        BOOTSTRAP_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=BOOTSTRAP_CONFIG_FILE.parent,
                                         prefix=BOOTSTRAP_CONFIG_FILE.name + ".", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(cfg, indent=2))
        os.replace(temporary, BOOTSTRAP_CONFIG_FILE)
        return True
    except Exception:
        return False
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _update_check_skip_reason(gui=None) -> str | None:
    """Return the active update-skip reason, or None when checks are enabled.

    Updates always install by themselves. Only an explicit environment setting,
    for offline deployments, skips them; a ``skip_updates`` value an older
    version saved is ignored, since nothing could turn it off again.
    """
    env_value = os.environ.get("MCU_FLASH_GUI_SKIP_UPDATES", "").strip()
    if env_value.lower() in ("1", "true", "yes"):
        return "MCU_FLASH_GUI_SKIP_UPDATES is enabled"
    return None


def _clear_editor_config_after_new_environment() -> bool:
    """Clear stale editor state only when a brand-new app environment exists.

    A copied or freshly rebuilt app can leave ``src/gui_config.json`` pointing
    at an editor that no longer matches the available runtime, which makes
    switching editors appear to do nothing.

    The fallback file is shared by app copies, so do not delete it wholesale.
    Preserve its editor-specific keys as well: they are the user's explicit
    preference and the main GUI can fall back at runtime if the native Monaco
    dependencies are unavailable.
    """
    local_config = SCRIPT_DIR / "src" / "gui_config.json"
    removed_local = False

    try:
        if local_config.is_file():
            local_config.unlink()
            removed_local = True
    except Exception:
        # A read-only/package-managed copy should not prevent the environment
        # from completing its setup.
        pass

    return removed_local

def ensure_platformio_penv_with_hook(script_dir: Path | None = None) -> bool:
    """
    Install the subprocess-hide hook into PlatformIO's private venv (penv)
    so that compiler subprocesses spawned by SCons don't flash console windows.
    Returns True if the hook was installed, False if penv doesn't exist yet.
    """
    if sys.platform != "win32":
        return False

    root = script_dir or SCRIPT_DIR
    pio_core_dir = os.environ.get("PLATFORMIO_CORE_DIR", "")
    if not pio_core_dir:
        return False

    penv_site = Path(pio_core_dir) / "penv" / "Lib" / "site-packages"
    if not penv_site.is_dir():
        return False  # penv not created yet — called again after first compile

    try:
        # Re-use the existing hook installer but targeting the penv site-packages
        hook_py  = penv_site / "mcu_flash_gui_subprocess_hook.py"
        hook_pth = penv_site / "mcu_flash_gui_subprocess_hook.pth"
        hook_py.write_text(
            f'"""Auto-installed hook: hide subprocess console windows on Windows."""\n'
            f'import sys\nfrom pathlib import Path\n\n'
            f'_root = Path({str(root)!r})\n'
            f'if str(_root) not in sys.path:\n    sys.path.insert(0, str(_root))\n\n'
            f'if sys.platform == "win32":\n'
            f'    try:\n'
            f'        from win_subprocess_hide import install\n'
            f'        install()\n'
            f'    except Exception:\n        pass\n',
            encoding="utf-8",
        )
        hook_pth.write_text("import mcu_flash_gui_subprocess_hook\n", encoding="utf-8")
        return True
    except Exception:
        return False

def safe_unlink(path: str | Path, max_retries: int = 5, backoff_ms: int = 50) -> bool:
    """Safely unlink/delete a file with retry backoff for OneDrive/Defender locks."""
    p = Path(path)
    if not p.exists():
        return True
    for attempt in range(max_retries):
        try:
            if sys.platform == "win32":
                try:
                    os.chmod(p, 0o666)
                except Exception:
                    pass
            p.unlink()
            return True
        except (PermissionError, OSError):
            if attempt < max_retries - 1:
                time.sleep((backoff_ms * (2 ** attempt)) / 1000.0)
            else:
                return False
    return False

def safe_rmtree(path: str | Path, max_retries: int = 5, backoff_ms: int = 50) -> bool:
    """Safely delete a directory tree handling Windows file locks and read-only attributes."""
    p = Path(path)
    if not p.exists():
        return True

    def _on_error(func, path_str, exc_info):
        try:
            os.chmod(path_str, 0o777)
            func(path_str)
        except Exception:
            pass

    for attempt in range(max_retries):
        try:
            shutil.rmtree(p, onerror=_on_error)
            if not p.exists():
                return True
        except (PermissionError, OSError):
            pass
        if attempt < max_retries - 1:
            time.sleep((backoff_ms * (2 ** attempt)) / 1000.0)
    return not p.exists()

def safe_replace_file(src: str | Path, dst: str | Path, max_retries: int = 5, backoff_ms: int = 50) -> bool:
    """Safely replace dst with src with retries for OneDrive / MS Defender locks."""
    src_p = Path(src)
    dst_p = Path(dst)
    for attempt in range(max_retries):
        try:
            if dst_p.exists() and sys.platform == "win32":
                try:
                    os.chmod(dst_p, 0o666)
                except Exception:
                    pass
            os.replace(src_p, dst_p)
            return True
        except (PermissionError, OSError):
            if attempt < max_retries - 1:
                time.sleep((backoff_ms * (2 ** attempt)) / 1000.0)
            else:
                try:
                    shutil.copy2(src_p, dst_p)
                    safe_unlink(src_p)
                    return True
                except Exception:
                    return False
    return False

def hide_hidden_attribute(path) -> None:
    """Hide one generated path without changing its children or system bit."""
    try:
        p = Path(path)
        if not p.exists() or sys.platform != "win32":
            return
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
        if attrs != -1:
            # Clear READONLY before generated files are rewritten, then add
            # HIDDEN only.  In particular, do not recursively touch a tree.
            ctypes.windll.kernel32.SetFileAttributesW(
                str(p), (attrs & ~0x01) | 0x02
            )
    except Exception:
        pass


def unhide_hidden_attribute(path) -> None:
    """Make one repaired path visible without changing its children."""
    try:
        p = Path(path)
        if not p.exists() or sys.platform != "win32":
            return
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
        if attrs != -1:
            ctypes.windll.kernel32.SetFileAttributesW(str(p), attrs & ~0x06)
    except Exception:
        pass


def _ensure_codebase_visible(script_dir: Path = SCRIPT_DIR) -> None:
    """Repair legacy attribute damage on the app root without walking it."""
    if sys.platform != "win32":
        return
    try:
        root = Path(script_dir).resolve(strict=False)
        # SCRIPT_DIR is the project root for both source and frozen launches.
        for path in (root, root / "src", root / "src" / "modules"):
            unhide_hidden_attribute(path)
    except Exception:
        pass


def _hide_junction(path: Path) -> None:
    """Hide the junction entry itself; /L prevents following its target."""
    if sys.platform != "win32":
        return
    try:
        subprocess.run(
            ["attrib", "/L", "+h", str(path)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception:
        pass

def _is_windows_reparse_point(path: Path) -> bool:
    """Return True when *path* is a Windows junction or symbolic-link reparse point."""
    if sys.platform != "win32":
        return False
    try:
        if hasattr(path, "is_junction") and path.is_junction():
            return True
        if path.is_symlink():
            return True
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        return attrs != -1 and bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except Exception:
        return False


def _ensure_junction(link_path: Path, real_dir: Path) -> str | None:
    """Create or repair an app-owned directory alias for ``real_dir``.

    Existing junctions/symlinks are safe to repoint because deleting the
    reparse-point entry does not delete the target directory. A normal,
    non-empty directory is never removed, so unrelated user data is protected.
    """
    try:
        real_dir = Path(real_dir)
        real_dir.mkdir(parents=True, exist_ok=True)
        real_dir_resolved = real_dir.resolve()
    except Exception:
        return None

    try:
        # ``Path.exists`` is False for some broken reparse points, so include
        # the explicit reparse/symlink probes in the existence test.
        link_present = (
            link_path.exists()
            or link_path.is_symlink()
            or _is_windows_reparse_point(link_path)
        )
        if link_present:
            try:
                if link_path.resolve() == real_dir_resolved:
                    return str(link_path)
            except Exception:
                pass

            if sys.platform == "win32" and _is_windows_reparse_point(link_path):
                # rmdir removes only the junction/symlink entry, never its target.
                try:
                    subprocess.run(
                        ["cmd", "/c", "rmdir", str(link_path)],
                        check=True,
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                except Exception:
                    return None
            elif link_path.is_symlink():
                try:
                    link_path.unlink()
                except Exception:
                    return None
            elif link_path.is_dir():
                try:
                    is_empty = not any(link_path.iterdir())
                except Exception:
                    is_empty = False
                if not is_empty:
                    return None
                try:
                    os.rmdir(link_path)
                except Exception:
                    return None
            else:
                return None

        try:
            link_path.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        if sys.platform == "win32":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(real_dir_resolved)],
                check=True,
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            link_path.symlink_to(real_dir_resolved, target_is_directory=True)

        try:
            if link_path.resolve() != real_dir_resolved:
                return None
        except Exception:
            return None
        return str(link_path)
    except Exception:
        return None


_MCUFLASHER_APP_DIRNAME = ".mcuflasher-app"
_PLATFORMIO_ALIAS_NAME = ".platformio-mcu-gui"
_MODULES_ALIAS_NAME = ".mcuflasher-libs"


def _prepare_mcuflasher_app_root(app_root: Path) -> Path | None:
    """Create the app-owned namespace as a NORMAL hidden, writable directory.

    The parent itself must never be a symlink/junction.  If an unrelated file,
    directory reparse point, or other object already occupies the requested
    location, leave it untouched and let the caller try its fallback location.
    """
    try:
        app_root = Path(app_root)
        if (
            app_root.exists()
            or app_root.is_symlink()
            or _is_windows_reparse_point(app_root)
        ):
            if _is_windows_reparse_point(app_root) or app_root.is_symlink():
                return None
            if not app_root.is_dir():
                return None
        else:
            app_root.mkdir(parents=True, exist_ok=True)

        if _is_windows_reparse_point(app_root) or not app_root.is_dir():
            return None

        # Keep the namespace ordinary and writable.  Hidden is the only Windows
        # attribute intentionally applied to the parent directory.
        try:
            os.chmod(app_root, 0o777)
        except Exception:
            pass
        hide_hidden_attribute(app_root)
        return app_root
    except Exception:
        return None


def _mcuflasher_app_root(real_dir: Path) -> Path | None:
    r"""Return the writable ``.mcuflasher-app`` namespace for this app.

    Prefer ``<drive>:\.mcuflasher-app`` so PlatformIO/compiler paths remain
    short.  If the drive root cannot be used without touching unrelated data,
    fall back to ``%LOCALAPPDATA%\.mcuflasher-app``.  Both are normal folders;
    only their children are junctions.
    """
    if sys.platform != "win32":
        return None

    real_dir = Path(real_dir)
    drive = real_dir.drive or Path(SCRIPT_DIR).drive or "C:"
    candidates = [Path(drive + "\\.mcuflasher-app")]

    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_appdata:
        local_appdata = str(Path.home() / "AppData" / "Local")
    candidates.append(Path(local_appdata) / _MCUFLASHER_APP_DIRNAME)

    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.normcase(str(candidate))
        if key in seen:
            continue
        seen.add(key)
        prepared = _prepare_mcuflasher_app_root(candidate)
        if prepared is not None:
            return prepared
    return None


def _remove_legacy_app_junction(path: Path) -> bool:
    """Remove one exact legacy MCU Flasher junction ENTRY, never its target.

    Normal files/directories are deliberately ignored.  The target is not
    inspected, adopted, migrated, or otherwise treated as related state.
    """
    if sys.platform != "win32":
        return False
    path = Path(path)
    try:
        if not _is_windows_reparse_point(path):
            return False
        # Legacy aliases were hidden in older builds.  /L changes only the
        # junction entry attributes, not the target directory.
        subprocess.run(
            ["attrib", "/L", "-h", "-s", str(path)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        subprocess.run(
            ["cmd", "/c", "rmdir", str(path)],
            check=True,
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return not _is_windows_reparse_point(path)
    except Exception:
        return False


def _cleanup_legacy_app_aliases(script_dir: Path) -> None:
    r"""Remove the old top-level alias entries after the new namespace is live.

    These exact app-owned legacy names are cleaned up only when they are
    reparse points.  A real directory at any of these locations is never
    removed.  Removing a junction with ``rmdir`` deletes the link entry only.
    """
    if sys.platform != "win32":
        return
    try:
        drive = Path(script_dir).drive or Path(SCRIPT_DIR).drive or "C:"
        legacy = [
            Path(drive + "\\.mcuflasher-libs"),
            Path(drive + "\\.platformio-mcu-gui"),
        ]
        local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
        if not local_appdata:
            local_appdata = str(Path.home() / "AppData" / "Local")
        legacy.append(Path(local_appdata) / ".platformio-mcu-gui")
        for old_alias in legacy:
            _remove_legacy_app_junction(old_alias)
    except Exception:
        pass


def _short_platformio_core_alias(real_dir: Path) -> str:
    r"""Return the app-namespace alias for one physical PlatformIO store.

    Preferred layout::

        <drive>:\.mcuflasher-app\                 (normal hidden folder)
            .platformio-mcu-gui -> <project>\src\.platformio-mcu-gui
            .mcuflasher-libs    -> <project>\src\modules

    Nesting adds only a small path prefix while retaining ample headroom below
    Windows' CreateProcess command-line limit.  If the drive-root namespace is
    unavailable, the same two-child layout is used under LOCALAPPDATA.
    """
    real_dir = Path(real_dir)
    if sys.platform != "win32":
        return str(real_dir)

    app_root = _mcuflasher_app_root(real_dir)
    if app_root is not None:
        alias = _ensure_junction(app_root / _PLATFORMIO_ALIAS_NAME, real_dir)
        if alias:
            return alias

    # Last-resort safety: preserve functionality rather than creating or
    # deleting unrelated filesystem objects when no namespace is writable.
    return str(real_dir)


def _get_safe_platformio_core_dir(script_dir: Path) -> str:
    """Return the PlatformIO core path used by Bootstrap and the GUI.

    The physical package store remains project-local at
    ``<PROJECT_FOLDER>/src/.platformio-mcu-gui``. On Windows, PlatformIO is
    pointed at a short junction to that same store so ESP32 GCC does not exceed
    the CreateProcess command-line limit. A stale app-owned junction is repaired
    automatically.
    """
    target_dir = script_dir / "src" / ".platformio-mcu-gui"
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        # Match the workspace's ownership rule. An inherited global core or
        # another installation's store must never be adopted or mutated by
        # setup. Only a spelling/alias of this exact store is applicable.
        return _short_platformio_core_alias(target_dir)
    except Exception:
        pass

    fallback = script_dir / "src" / "_board-frameworks" / ".platformio"
    try:
        fallback.mkdir(parents=True, exist_ok=True)
        return _short_platformio_core_alias(fallback)
    except Exception:
        return str(fallback)


def _neutralize_conflicting_global_platformio_config() -> None:
    """Stop PlatformIO's own global config from silently overriding PLATFORMIO_CORE_DIR.

    PlatformIO reads ``<home>/.platformio/platformio.ini`` (its per-user core
    config -- NOT any project's local platformio.ini) on every invocation. If
    that file already has a ``[platformio] core_dir = ...`` line -- typically
    left over from an install that happened before this app started managing
    its own store -- some PlatformIO versions honor that file over the
    PLATFORMIO_CORE_DIR environment variable, so packages silently resolve
    from the old location no matter what we set above.

    ``Path.home()`` resolves per-user on every machine (no username is ever
    hardcoded here), so this is safe to run unconditionally for any account.
    We only ever comment out a conflicting core_dir line -- we never delete
    the old store itself, so nothing another tool relies on there is lost.
    """
    try:
        global_ini = Path.home() / ".platformio" / "platformio.ini"
        if not global_ini.is_file():
            return

        text = global_ini.read_text(encoding="utf-8", errors="replace")
        our_core_dir = os.environ.get("PLATFORMIO_CORE_DIR", "").strip()
        if not our_core_dir:
            return

        import re as _re
        changed = False
        out_lines = []
        for line in text.splitlines():
            m = _re.match(r"^(\s*)core_dir(\s*=\s*)(.+?)\s*$", line, _re.IGNORECASE)
            if m:
                existing_value = m.group(3).strip().strip('"').strip("'")
                try:
                    existing_resolved = str(Path(os.path.expandvars(os.path.expanduser(existing_value))).resolve())
                except Exception:
                    existing_resolved = existing_value
                try:
                    ours_resolved = str(Path(our_core_dir).resolve())
                except Exception:
                    ours_resolved = our_core_dir
                if existing_resolved != ours_resolved:
                    out_lines.append(f"{m.group(1)}; (disabled by Bootstrap — pointed elsewhere) core_dir{m.group(2)}{m.group(3)}")
                    changed = True
                    continue
            out_lines.append(line)

        if changed:
            global_ini.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    except Exception:
        pass


def _ensure_modules_junction(script_dir: Path) -> str | None:
    r"""Create the modules junction INSIDE the shared MCU Flasher namespace.

    The target is always this running project's own ``src/modules`` directory.
    The namespace parent is a normal hidden/writable directory; this child is a
    junction.  No external target is searched for or adopted.
    """
    if sys.platform != "win32":
        return None
    try:
        libs_dir = (Path(script_dir) / "src" / "modules").resolve()
        app_root = _mcuflasher_app_root(libs_dir)
        if app_root is None:
            return None
        return _ensure_junction(app_root / _MODULES_ALIAS_NAME, libs_dir)
    except Exception:
        return None


def _configure_platformio_environment(script_dir: Path) -> str:
    """Ensure all PlatformIO store directories (packages, cache, temp, libraries) live on the project's drive."""
    _ensure_codebase_visible(script_dir)
    core_dir = _get_safe_platformio_core_dir(script_dir)
    from main.platforms.windows import _bind_platformio_resources
    _bind_platformio_resources(core_dir)

    # Build both aliases under one app-owned namespace.  Only after both
    # junctions exist do we remove the old top-level junction entries.
    modules_alias = _ensure_modules_junction(script_dir)
    try:
        core_path = Path(core_dir)
        using_new_namespace = (
            core_path.name == _PLATFORMIO_ALIAS_NAME
            and core_path.parent.name == _MCUFLASHER_APP_DIRNAME
        )
    except Exception:
        using_new_namespace = False
    if using_new_namespace and modules_alias:
        _cleanup_legacy_app_aliases(script_dir)

    try:
        c_path = Path(core_dir)
        tmp_dir = c_path / ".tmp"
        cache_dir = c_path / ".cache"
        lib_dir = c_path / "lib"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        cache_dir.mkdir(parents=True, exist_ok=True)
        lib_dir.mkdir(parents=True, exist_ok=True)

        os.environ["PLATFORMIO_CACHE_DIR"] = str(cache_dir)
        os.environ["PLATFORMIO_BUILD_CACHE_DIR"] = str(cache_dir / "build")
        os.environ["PLATFORMIO_GLOBALLIB_DIR"] = str(lib_dir)
        os.environ["PLATFORMIO_DISABLE_UPGRADE_CHECK"] = "true"
        os.environ["PLATFORMIO_DISABLE_PROMPTS"] = "1"
        os.environ["PLATFORMIO_NO_ANSI"] = "true"
        os.environ["PLATFORMIO_DISABLE_COLOR"] = "true"
        os.environ["PLATFORMIO_NO_TELEMETRY"] = "1"
        os.environ["PLATFORMIO_SETTING_ENABLE_TELEMETRY"] = "false"
        os.environ["PLATFORMIO_DISABLE_TELEMETRY"] = "1"
        os.environ["TMP"] = str(tmp_dir)
        os.environ["TEMP"] = str(tmp_dir)
        os.environ["TMPDIR"] = str(tmp_dir)
        # A junction expands back to the long install folder inside setuptools.
        # Pip's sdist extraction cannot safely use an extended-path TEMP either
        # because archive member names retain forward slashes. Give Python
        # installers a separate, ordinary short folder in the app namespace.
        namespace = _mcuflasher_app_root(c_path) if sys.platform == "win32" else None
        if namespace is not None:
            import hashlib
            identity = hashlib.sha256(str(script_dir.resolve()).casefold().encode("utf-8")).hexdigest()[:8]
            pip_temp = namespace / ".pip-temp" / identity
            pip_temp.mkdir(parents=True, exist_ok=True)
            os.environ["MCU_FLASHER_PIP_TEMP_DIR"] = str(pip_temp)
    except Exception:
        pass
    return core_dir


# ── Pre-built PlatformIO core directory (cloud seed) ────────
# Instead of waiting for PlatformIO to download/unpack/install all board
# toolchains from scratch on first run (easily 10–30+ minutes), a pre-built
# snapshot of .platformio-mcu-gui is hosted as a release asset. When the
# configured store is incomplete, bootstrap imports only missing snapshot
# packages and preserves existing versions. GitHub Releases
# provides a CDN-backed, resumable asset download. This is intentionally the
# only snapshot source; normal PlatformIO installs resolve missing items that
# are not supplied by the snapshot. Failed artifacts remain available for
# repair, while a successful full bootstrap removes the temporary archive.
_PLATFORMIO_PREBUILT_ZIP_NAME = "platformio-mcu-gui-prebuilt.zip"
_PLATFORMIO_PREBUILT_GITHUB_URL = (
    "https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/download/"
    "v1.0.0-assets/platformio-mcu-gui.zip"
)
# Metadata for the GitHub Release asset. The local destination keeps the
# historical name above so existing resumable artifacts can be reused.
_PLATFORMIO_PREBUILT_EXPECTED_SIZE = 1785358455
_PLATFORMIO_PREBUILT_EXPECTED_SHA256 = (
    "b284708a25c46143827b94ec423d7fe4242729d5c39e4c3324556b9b7af8b7c2"
)
# The asset's first 942,585,255 bytes hold unused .cache and .tmp entries. Every
# package member and the ZIP directory sit after them, in this verified tail.
_PLATFORMIO_PREBUILT_TAIL_NAME = "platformio-mcu-gui-prebuilt.packages"
_PLATFORMIO_PREBUILT_TAIL_OFFSET = 942585255
_PLATFORMIO_PREBUILT_TAIL_SIZE = _PLATFORMIO_PREBUILT_EXPECTED_SIZE - _PLATFORMIO_PREBUILT_TAIL_OFFSET
_PLATFORMIO_PREBUILT_TAIL_SHA256 = (
    "f51e65b1a123176ec3f4534ec276e501295a9dfed4530d0b0d3b23648eb354b0"
)


def _download_release_packages(root: Path) -> Path | None:
    """Fetch only the release's package tail; None selects the full archive path."""
    destination = root / "src" / _PLATFORMIO_PREBUILT_TAIL_NAME
    if destination.is_file():
        verified, _reason = _download_matches_expectations(
            destination, _PLATFORMIO_PREBUILT_TAIL_SIZE, _PLATFORMIO_PREBUILT_TAIL_SHA256)
        if verified:
            return destination
        safe_unlink(destination)
    partial = destination.with_name(destination.name + ".part")
    try:
        status(f"Downloading release toolchains ({_PLATFORMIO_PREBUILT_TAIL_SIZE / 1048576:.0f} MiB of "
               f"{_PLATFORMIO_PREBUILT_EXPECTED_SIZE / 1048576:.0f} MiB; unused data is skipped)...")
        _parallel_range_download(_PLATFORMIO_PREBUILT_GITHUB_URL, partial,
                                 expected_size=_PLATFORMIO_PREBUILT_TAIL_SIZE,
                                 display_name="release toolchains", timeout=120,
                                 base_offset=_PLATFORMIO_PREBUILT_TAIL_OFFSET,
                                 total_size=_PLATFORMIO_PREBUILT_EXPECTED_SIZE)
        verified, reason = _download_matches_expectations(
            partial, _PLATFORMIO_PREBUILT_TAIL_SIZE, _PLATFORMIO_PREBUILT_TAIL_SHA256)
        if not verified:
            safe_unlink(partial)
            raise OSError(reason)
        if not safe_replace_file(partial, destination):
            raise OSError(f"Could not replace '{partial}' with '{destination}'")
        safe_rmtree(partial.with_name(partial.name + ".parts"))
        return destination
    except Exception as exc:
        # Completed ranges stay on disk, so a later run resumes rather than restarts.
        _record_bootstrap_log("WARN", f"Selective release download unavailable: {exc}")
        status(f"Selective download unavailable ({exc}); using the complete release archive...")
        return None
    finally:
        if _gui:
            _gui.clear_platformio_progress_block()


def _cleanup_release_packages(script_dir=None) -> None:
    """Remove the temporary selective download after a complete bootstrap."""
    tail = Path(script_dir or SCRIPT_DIR) / "src" / _PLATFORMIO_PREBUILT_TAIL_NAME
    for leftover in (tail, tail.with_name(tail.name + ".part")):
        if leftover.exists():
            safe_unlink(leftover)
    checkpoints = tail.with_name(tail.name + ".part.parts")
    if checkpoints.exists():
        safe_rmtree(checkpoints)


def _cleanup_platformio_prebuilt_archive(script_dir=None) -> bool:
    """Remove the temporary seed ZIP only after the complete bootstrap succeeds."""
    archive = Path(script_dir or SCRIPT_DIR) / "src" / _PLATFORMIO_PREBUILT_ZIP_NAME
    if not archive.exists():
        return True
    try:
        removed = safe_unlink(archive)
    except Exception as exc:
        removed = False
        reason = str(exc)
    else:
        reason = "the file is still locked or could not be removed"
    if removed:
        _record_bootstrap_log("OK", "Temporary prebuilt PlatformIO archive removed after successful bootstrap.")
        return True
    _record_bootstrap_log("WARN", f"Bootstrap succeeded, but the temporary PlatformIO archive was retained at {archive}: {reason}.")
    return False


def _platformio_core_is_populated(script_dir: Path) -> bool:
    """Verify configured local package readiness without installers/network."""
    from src.modules.bootstrap_seed import missing_packages
    from src.modules.offline_bootstrap import requested_plan
    try:
        plan, _ = requested_plan()
        missing = missing_packages(Path(script_dir) / "src" / ".platformio-mcu-gui", plan)
        return not any(missing.values())
    except Exception:
        return False


def _ensure_platformio_core_prebuilt(gui: "BootstrapGUI | None" = None, *,
                                    script_dir=None, plan=None, seed_url=None,
                                    attempts=3) -> bool:
    """Prefer the verified release for missing groups; preserve existing data.

    Complete configured stores bypass the release download. Missing packages
    absent from the release are resolved by normal PlatformIO setup afterwards.
    Proven damaged packages are preserved outside the active stores before
    lookup; normal setup then resolves missing packages from verified sources.
    Optional arguments support retained, hardware-free seed fixtures.
    """
    from src.modules.bootstrap_seed import missing_packages, import_missing, reject_unresolved_collisions
    from src.modules.offline_bootstrap import requested_plan
    from src.modules.bootstrap_timing import timed_stage
    if sys.platform != "win32":
        raise RuntimeError("The prebuilt seed contains Windows packages; Ubuntu uses native package setup.")
    root = Path(script_dir or SCRIPT_DIR)
    if plan is None:
        plan, _ = requested_plan()
    core = root / "src" / ".platformio-mcu-gui"
    from src.modules.bootstrap_package_recovery import recover_packages
    with timed_stage(status, "release seed local package check"):
        recover_packages(core, log=status)
        missing = missing_packages(core, plan)
    if not any(missing.values()):
        ok("Configured PlatformIO packages are verified locally; release seed download skipped.")
        return True
    for kind, specs in missing.items():
        if specs:
            status(f"Release-first check: {len(specs)} missing {kind}: "
                   + ", ".join(spec.humanize() for spec in specs))
    zip_dest = root / "src" / _PLATFORMIO_PREBUILT_ZIP_NAME
    cached_archive = zip_dest.is_file()
    release_tail = None
    if not cached_archive:
        if seed_url is None and not _is_network_reachable(timeout=2.0):
            reject_unresolved_collisions(core, missing)
            warn("Release seed unavailable while offline; cached/partial files were retained. Missing-package setup must still succeed.")
            return False
        if gui:
            gui.set_status("Downloading pre-built PlatformIO toolchains...")
        if seed_url is None:
            with timed_stage(status, "selective release download and checksum"):
                release_tail = _download_release_packages(root)
    if release_tail is None and not cached_archive:
        status(f"Downloading release seed first ({_PLATFORMIO_PREBUILT_EXPECTED_SIZE / 1048576:.1f} MiB)...")
        try:
            with timed_stage(status, "release seed download and checksum"):
                _download_file(seed_url or _PLATFORMIO_PREBUILT_GITHUB_URL, zip_dest,
                               timeout=120, attempts=attempts,
                               expected_size=_PLATFORMIO_PREBUILT_EXPECTED_SIZE,
                               expected_sha256=_PLATFORMIO_PREBUILT_EXPECTED_SHA256,
                               preserve_failed=True)
        except Exception as exc:
            _record_bootstrap_exception("Release seed download failed; artifacts retained")
            warn(f"Release seed download failed: {exc}. Archive/partial checkpoints were retained; normal setup will resolve missing packages.")
            reject_unresolved_collisions(core, missing)
            return False
    if release_tail is None:
        # Verify immediately before import. Cached archives need one complete hash
        # here, rather than an additional identical 1.79 GB scan before this gate.
        # Newly downloaded archives still revalidate after the downloader finishes.
        with timed_stage(status, "release seed verification before import"):
            verified, reason = _download_matches_expectations(
                zip_dest, _PLATFORMIO_PREBUILT_EXPECTED_SIZE, _PLATFORMIO_PREBUILT_EXPECTED_SHA256)
        if not verified:
            raise RuntimeError(f"Release seed verification failed; archive retained at {zip_dest}: {reason}")
        if cached_archive:
            status(f"Using verified cached release seed ({zip_dest.stat().st_size / 1048576:.1f} MiB): {zip_dest}")
        release_source = lambda: zip_dest  # noqa: E731
    else:
        from src.modules.bootstrap_seed import open_release_tail
        release_source = lambda: open_release_tail(  # noqa: E731
            release_tail, _PLATFORMIO_PREBUILT_TAIL_OFFSET, _PLATFORMIO_PREBUILT_EXPECTED_SIZE)
    status("Importing only missing package groups from the verified release...")
    last_update = 0.0

    def progress(copied, member):
        nonlocal last_update
        now = time.monotonic()
        if gui and now - last_update >= 0.15:
            last_update = now
            gui.set_status(f"Importing release seed... {copied / 1048576:.1f} MiB")
            gui.update_platformio_progress_block(
                f"  Importing missing release packages...\n  {copied / 1048576:.1f} MiB copied • {member}")

    try:
        with timed_stage(status, "release seed extraction and publication"):
            result = import_missing(release_source(), core, missing,
                                    staging_parent=root / "temp" / "audit" / "asset-seed",
                                    log=status, progress=progress)
        if missing["platforms"] and result["imported"]:
            # Newly imported platform definitions reveal their exact selected
            # board/framework variants. Offer those missing packages the same
            # verified seed before any online manager fallback.
            with timed_stage(status, "release seed toolchain discovery and import"):
                discovered = missing_packages(core, plan)
                second = import_missing(release_source(), core, discovered,
                                        staging_parent=root / "temp" / "audit" / "asset-seed",
                                        log=status, progress=progress)
            result["imported"].extend(second["imported"])
    finally:
        if gui:
            gui.clear_platformio_progress_block()
    remaining = missing_packages(core, plan)
    reject_unresolved_collisions(core, remaining)
    remaining_count = sum(len(specs) for specs in remaining.values())
    ok(f"Release seed checked: {len(result['imported'])} groups imported; {remaining_count} missing items remain for normal package setup. The temporary archive will be removed after bootstrap succeeds.")
    return True


# One store only: Bootstrap and every GUI subprocess must resolve the same core_dir.
# PlatformIO configuration is intentionally deferred.  Importing bootstrap is
# part of the normal launch decision, so creating junctions/directories and
# editing the user's global PlatformIO config here would put filesystem work
# back on the fast path.  The setup worker configures it before any install or
# build preparation; a normal launch receives the already-validated core path
# from the installation health snapshot instead.
os.environ["PYTHONUNBUFFERED"] = "1"

if sys.platform == "win32":
    sys.path.insert(0, str(SCRIPT_DIR))
    try:
        from win_subprocess_hide import install as _install_subprocess_hide
        from win_subprocess_hide import install_venv_site_hook as _install_venv_site_hook

        _install_subprocess_hide()
        _install_venv_site_hook(SCRIPT_DIR)
    except Exception:
        pass

GUI_SCRIPT = SCRIPT_DIR / "mcu_flash_gui.py"

# ── ANSI codes kept for any direct print() fallbacks ────────
CYAN = "\033[96m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
DIM = "\033[90m"
BOLD = "\033[1m"
RESET = "\033[0m"

def _detect_system_theme() -> str:
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        )
        val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        winreg.CloseKey(key)
        return "light" if val == 1 else "default"
    except Exception:
        return "default"


# ── Theme colours matching MCU Flash GUI exactly ─────────────
def _resolve_bootstrap_theme() -> tuple[dict, str]:
    try:
        from main.core.config import get_theme_mode
        from main.core.theme import Theme
        mode = get_theme_mode()
        pal = Theme.PALETTES.get(mode, Theme.PALETTES.get("default", {}))
        result = {
            "T_BG_DARKEST": pal.get("BG_DARKEST", "#0a0e14"),
            "T_BG_DARK": pal.get("BG_DARK", "#10151c"),
            "T_BG_MID": pal.get("BG_MID", "#161d27"),
            "T_BG_LIGHT": pal.get("BG_LIGHT", "#1c2532"),
            "T_BG_HOVER": pal.get("BG_HOVER", "#243040"),
            "T_BORDER": pal.get("BORDER", "#2a3545"),
            "T_BORDER_LIT": pal.get("BORDER_LIT", pal.get("CYAN", "#00d2ff")),
            "T_TEXT": pal.get("TEXT", "#c8d2dc"),
            "T_TEXT_DIM": pal.get("TEXT_DIM", "#6b7d94"),
            "T_TEXT_BRIGHT": pal.get("TEXT_BRIGHT", "#e8edf3"),
            "T_CYAN": pal.get("CYAN", "#00d2ff"),
            "T_GREEN": pal.get("GREEN", "#5ccc6e"),
            "T_YELLOW": pal.get("YELLOW", "#e8b83a"),
            "T_RED": pal.get("RED", "#f05050"),
            "T_MAGENTA": pal.get("MAGENTA", "#c678dd"),
        }
        return result, mode
    except Exception:
        pass

    palettes = {
        "default": {
            "T_BG_DARKEST": "#0a0e14",
            "T_BG_DARK": "#10151c",
            "T_BG_MID": "#161d27",
            "T_BG_LIGHT": "#1c2532",
            "T_BG_HOVER": "#243040",
            "T_BORDER": "#2a3545",
            "T_BORDER_LIT": "#00d2ff",
            "T_TEXT": "#c8d2dc",
            "T_TEXT_DIM": "#6b7d94",
            "T_TEXT_BRIGHT": "#e8edf3",
            "T_CYAN": "#00d2ff",
            "T_GREEN": "#5ccc6e",
            "T_YELLOW": "#e8b83a",
            "T_RED": "#f05050",
            "T_MAGENTA": "#c678dd",
        },
        "light": {
            "T_BG_DARKEST": "#f6f8fa",
            "T_BG_DARK": "#eef2f5",
            "T_BG_MID": "#ffffff",
            "T_BG_LIGHT": "#f0f3f6",
            "T_BG_HOVER": "#e1e4e8",
            "T_BORDER": "#d0d7de",
            "T_BORDER_LIT": "#0969da",
            "T_TEXT": "#24292f",
            "T_TEXT_DIM": "#57606a",
            "T_TEXT_BRIGHT": "#1f2328",
            "T_CYAN": "#0969da",
            "T_GREEN": "#1a7f37",
            "T_YELLOW": "#9a6700",
            "T_RED": "#cf222e",
            "T_MAGENTA": "#8250df",
        },
        "solarized_dark": {
            "T_BG_DARKEST": "#001b22",
            "T_BG_DARK": "#002b36",
            "T_BG_MID": "#073642",
            "T_BG_LIGHT": "#0d4a59",
            "T_BG_HOVER": "#115d70",
            "T_BORDER": "#166b80",
            "T_BORDER_LIT": "#2aa198",
            "T_TEXT": "#ffffff",
            "T_TEXT_DIM": "#93a1a1",
            "T_TEXT_BRIGHT": "#fdf6e3",
            "T_CYAN": "#2aa198",
            "T_GREEN": "#859900",
            "T_YELLOW": "#b58900",
            "T_RED": "#dc322f",
            "T_MAGENTA": "#d33682",
        }
    }
    mode = "light"      # Frost White until a theme is chosen.
    for cfg in (SCRIPT_DIR / "src" / "gui_config.json", SCRIPT_DIR / "src" / "dbs" / "gui_config.json", Path.home() / ".mcu_gui_config.json"):
        try:
            if cfg.exists():
                data = json.loads(cfg.read_text(encoding="utf-8"))
                shared = data.get("shared", {})
                if shared.get("theme_follow_system", False):
                    mode = _detect_system_theme()
                    break
                m = shared.get("theme_mode") or data.get("theme_mode", "light")
                if m in ("solarized", "solarize", "solarized_dark", "solarize_dark", "solarized-dark"):
                    m = "solarized_dark"
                elif m in ("light", "clean"):
                    m = "light"
                if m in palettes:
                    mode = m
                    break
        except Exception:
            pass
    return palettes.get(mode, palettes["default"]), mode

_T_PALETTE, _BOOTSTRAP_THEME_MODE = _resolve_bootstrap_theme()
T_BG_DARKEST  = _T_PALETTE["T_BG_DARKEST"]
T_BG_DARK     = _T_PALETTE["T_BG_DARK"]
T_BG_MID      = _T_PALETTE["T_BG_MID"]
T_BG_LIGHT    = _T_PALETTE["T_BG_LIGHT"]
T_BG_HOVER    = _T_PALETTE["T_BG_HOVER"]
T_BORDER      = _T_PALETTE["T_BORDER"]
T_TEXT        = _T_PALETTE["T_TEXT"]
T_TEXT_DIM    = _T_PALETTE["T_TEXT_DIM"]
T_TEXT_BRIGHT = _T_PALETTE["T_TEXT_BRIGHT"]
T_CYAN        = _T_PALETTE["T_CYAN"]
T_GREEN       = _T_PALETTE["T_GREEN"]
T_YELLOW      = _T_PALETTE["T_YELLOW"]
T_RED         = _T_PALETTE["T_RED"]
T_MAGENTA     = _T_PALETTE["T_MAGENTA"]

# ── Shared GUI state (set up by BootstrapGUI) ────────────────
_gui: Any = None   # set when the window is live

# How long (in seconds) to wait after the final "All dependencies ready!" line
# (or any other finish/launch/launch-failed path) before the bootstrap window
# actually closes. Gives the user a beat to read the success message and see
# the spinner land on before the window disappears. 0 = close immediately.
BOOTSTRAP_CLOSE_DELAY_S: float = 2.5

# ─────────────────────────────────────────────────────────────
# BootstrapGUI — Native PySide6 (Qt for Python) Setup Window
# Matches MCU Flash Precision Design System
# ─────────────────────────────────────────────────────────────

def _prepare_bootstrap_qt_path():
    """Prefer the target environment and refuse a foreign loaded Qt DLL graph."""
    if globals().get("_BOOTSTRAP_QT_PARTIAL_NATIVE", False):
        raise ImportError("A failed Qt import already loaded native modules in this process; setup keeps its native view and the verified environment is used on the next launch")
    target_site = SCRIPT_DIR / "env" / "Lib" / "site-packages"
    if not (target_site / "PySide6").is_dir():
        return
    target_site = target_site.resolve()

    def target_package_loaded(name):
        origin = getattr(sys.modules.get(name), "__file__", None)
        return bool(origin and Path(origin).is_absolute()
                    and Path(origin).resolve().is_relative_to(target_site))

    embedded_support_owned = all(target_package_loaded(name)
                                 for name in ("PySide6", "shiboken6"))
    for name, module in tuple(sys.modules.items()):
        if name == "PySide6" or name.startswith("PySide6.") or name == "shiboken6" or name.startswith("shiboken6."):
            origin = getattr(module, "__file__", None)
            if origin:
                origin_path = Path(origin)
                loader_type = type(getattr(module, "__loader__", None))
                # Qt's native provider embeds these Python support files in a
                # ZIP. Their relative __file__ labels are not filesystem paths.
                # Trust them only alongside both verified target packages;
                # all physical package/extension origins remain checked below.
                if (embedded_support_owned
                        and (name.startswith("PySide6.support.") or name == "shiboken6._feature")
                        and not origin_path.is_absolute()
                        and str(origin).replace("\\", "/").startswith("shibokensupport/")
                        and origin_path.suffix == ".py" and ".." not in origin_path.parts
                        and getattr(getattr(module, "__spec__", None), "origin", None) is None
                        and loader_type.__module__ == "signature_bootstrap"
                        and loader_type.__name__ == "EmbeddableZipImporter"):
                    continue
            if origin and (not origin_path.is_absolute()
                           or not origin_path.resolve().is_relative_to(target_site)):
                raise ImportError(f"Qt is already loaded from another environment ({origin}); its native modules will not be unloaded during setup")
    sys.path[:] = [value for value in sys.path if not value or Path(value).resolve() != target_site]
    sys.path.insert(0, str(target_site))
    importlib.invalidate_caches()


def _bootstrap_holds_target_qt() -> bool:
    """True when this Windows process runs on env's Qt, whose loaded files pip cannot replace."""
    if sys.platform != "win32":
        return False
    site = os.path.normcase(str((SCRIPT_DIR / "env" / "Lib" / "site-packages").resolve())) + os.sep
    return any(name.partition(".")[0] in ("PySide6", "shiboken6")
               and os.path.normcase(str(getattr(module, "__file__", None) or "")).startswith(site)
               for name, module in tuple(sys.modules.items()))


def _load_bootstrap_qt():
    _prepare_bootstrap_qt_path()
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        # A missing platform plugin aborts QApplication, and Bootstrap with it; try it in a child.
        import PySide6
        probe = ("import sys; sys.path.insert(0, sys.argv[1]); import PySide6.QtSvg; "
                 "from PySide6.QtWidgets import QApplication; QApplication([])")
        try:
            started = subprocess.run(
                [sys.executable, "-I", "-B", "-c", probe, str(Path(PySide6.__file__).resolve().parents[1])],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0).returncode == 0
        except (OSError, subprocess.SubprocessError):
            started = False
        if not started:
            raise ImportError("Qt is installed but could not start; setup restores it")
    from src.modules.bootstrap_qt import BootstrapDialog
    return QApplication, BootstrapDialog


def _bootstrap_qt_context():
    from types import SimpleNamespace
    return SimpleNamespace(root=SCRIPT_DIR, palette=_T_PALETTE,
                           resolve_theme=_resolve_bootstrap_theme,
                           load_config=load_bootstrap_config,
                           save_config=save_bootstrap_config,
                           record_exception=_record_bootstrap_exception)


_BOOTSTRAP_QT_IMPORT_ERROR = ""
_BOOTSTRAP_QT_PARTIAL_NATIVE = False
try:
    if "--resume-setup-window" in sys.argv:
        # Restarted to restore Qt: load none of it, so pip can replace its files.
        raise ImportError("Qt is being restored")
    _prepare_bootstrap_qt_path()
    from PySide6.QtWidgets import QApplication
    HAS_PYSIDE6_BOOTSTRAP = True
except Exception as _qt_import_error:  # A damaged Qt can raise anything; setup restores it.
    HAS_PYSIDE6_BOOTSTRAP = False
    _BOOTSTRAP_QT_IMPORT_ERROR = str(_qt_import_error)
    _BOOTSTRAP_QT_PARTIAL_NATIVE = any(
        (name.startswith("PySide6.") or name == "shiboken6" or name.startswith("shiboken6."))
        and str(getattr(module, "__file__", "")).lower().endswith((".pyd", ".so"))
        for name, module in tuple(sys.modules.items())
    )


class _BootstrapRootProxy:
    """Thread-safe compatibility proxy for legacy gui.root calls."""
    def __init__(self, gui: "BootstrapGUI"):
        self._gui = gui

    def after(self, delay_ms: int, func, *args):
        if getattr(self._gui, "_signals", None):
            if delay_ms <= 0:
                self._gui._signals.sig_call.emit(func, args)
            else:
                def _delayed():
                    time.sleep(float(delay_ms) / 1000.0)
                    if getattr(self._gui, "_signals", None):
                        self._gui._signals.sig_call.emit(func, args)
                threading.Thread(target=_delayed, daemon=True).start()
        else:
            if delay_ms <= 0:
                threading.Thread(target=func, args=args, daemon=True).start()
            else:
                t = threading.Timer(float(delay_ms) / 1000.0, func, args=args)
                t.daemon = True
                t.start()

    def withdraw(self):
        self._gui.hide()


class BootstrapGUI:
    """
    Displays bootstrap progress in a native PySide6 (Qt for Python) window.
    Until a missing or damaged Qt is restored, events wait in a windowless view.
    All methods are safe to call from worker threads.
    """
    TOTAL_STEPS = 9

    def __init__(self, *, text_fallback: bool = True):
        self._start_time = time.time()
        self._status_text = "Initialising…"
        self._overall_progress = 0.0
        self._step_index = 0
        self._current_step_pct = 0.0
        self._busy_generation = 0
        self._closed = False
        self._spinning = True
        self._log_history: list[dict] = []
        self._log_history_chars = 0
        self._console_step_failed = False
        self._theme_mode = _BOOTSTRAP_THEME_MODE


        from src.modules.bootstrap_dispatch import BootstrapDispatcher
        self._signals = BootstrapDispatcher()
        self.root = _BootstrapRootProxy(self)
        self._app: Optional[Any] = None
        self._window: Optional[Any] = None
        self._native_window: Optional[Any] = None
        self._done_event = threading.Event()
        self._offline_setup_done = threading.Event()
        self._offline_setup_done.set()

        self._qt_promotion_request = None
        if HAS_PYSIDE6_BOOTSTRAP:
            try:
                self._open_qt_view()
            except Exception as error:
                _record_bootstrap_exception(f"Bootstrap Qt view could not open: {error}")
        if self._app is None and not text_fallback:
            # Optional work (ESP-IDF) needs the window; the caller falls back
            # to the full pipeline, which restores Qt first.
            raise RuntimeError("The Bootstrap window could not open: " + (
                globals().get("_BOOTSTRAP_QT_IMPORT_ERROR", "") or "Qt is unavailable"))
        if self._app is None:
            from src.modules.bootstrap_console import ConsoleBootstrapView
            self._native_window = ConsoleBootstrapView(self, _record_bootstrap_exception, dispatcher=self._signals)
            self._window = self._native_window
            detail = globals().get("_BOOTSTRAP_QT_IMPORT_ERROR", "")
            if detail:
                _record_bootstrap_log("QT_FALLBACK", detail)

    def _open_qt_view(self, history=None):
        global HAS_PYSIDE6_BOOTSTRAP, _BOOTSTRAP_QT_IMPORT_ERROR
        QApplication, BootstrapDialog = _load_bootstrap_qt()
        app = QApplication.instance() or QApplication(sys.argv if sys.argv else [""])
        window = None
        try:
            from PySide6.QtGui import QFont
            from main.qt.theme import install_no_focus_lines, register_fonts
            register_fonts()
            install_no_focus_lines(app)
            app_font = QFont("Montserrat", 10)
            app_font.setStyleHint(QFont.StyleHint.SansSerif)
            app.setFont(app_font)
            window = BootstrapDialog(self, _bootstrap_qt_context())
            if history:
                window.restore_history(history)
            window.show()
            app.processEvents()
            window.bind_dispatcher()
        except Exception:
            if window is not None:
                window._allow_close = True
                window.close()
                window.deleteLater()
                app.processEvents()
            raise
        self._app, self._window = app, window
        HAS_PYSIDE6_BOOTSTRAP = True
        _BOOTSTRAP_QT_IMPORT_ERROR = ""

    def request_qt_promotion(self, timeout=10.0):
        """Keep this setup worker; ask its creating thread to replace only the view."""
        if self._app is not None:
            return True
        if self._closed or self._native_window is None:
            return False
        request = {"event": threading.Event(), "ok": False}
        self._qt_promotion_request = request
        self._signals.sig_call.emit(self._promote_to_qt, (request,))
        if threading.get_ident() == self._signals.thread_id:
            # The event is acknowledged only after the Qt event loop starts;
            # the creating thread must return to mainloop_until_done first.
            return request["ok"]
        request["event"].wait(max(0.0, min(120.0, float(timeout))))
        return request["ok"]

    def _promote_to_qt(self, request):
        global _BOOTSTRAP_QT_IMPORT_ERROR
        if self._closed or self._app is not None or self._native_window is None:
            request["ok"] = self._app is not None
            request["event"].set()
            return
        native = self._native_window
        try:
            self._open_qt_view(native.snapshot())
            from PySide6.QtCore import QTimer
            try:
                native.retire()
            except Exception as error:
                # The Qt view is already shown and owns the queue. A cleanup
                # error must not roll back to a partly retired view.
                _record_bootstrap_exception(f"Setup console retirement error: {error}")
                native.closed = True
            self._native_window = None
            _record_bootstrap_log("UI_SWITCH", "Python dependencies verified; original Qt setup window opened. Setup worker, elapsed time and log retained.")
            def active():
                request["ok"] = not self._closed
                request["event"].set()
            QTimer.singleShot(0, active)
        except Exception as error:
            self._app = None
            self._window = native
            self._signals.attach(native.dispatch)
            _BOOTSTRAP_QT_IMPORT_ERROR = str(error)
            _record_bootstrap_exception(f"Qt setup window could not open: {error}")
            self.log_warn("Could not open the setup window. See the setup log for details.")
            request["event"].set()

    def _append(self, text: str, tag: str = "normal"):
        _record_bootstrap_log(tag.upper(), text)
        shown = text if len(text) <= 8192 else text[:8192] + " … [display shortened; full output retained in the setup log]"
        item = {"text": shown, "tag": tag}
        self._log_history.append(item)
        self._log_history_chars += len(shown)
        while self._log_history and (len(self._log_history) > 2500 or self._log_history_chars > 256000):
            self._log_history_chars -= len(self._log_history.pop(0)["text"])
        if self._signals:
            self._signals.sig_log.emit(shown, tag)
        else:
            if tag == "section":
                self._console_step_failed = False
            elif tag == "fail":
                self._console_step_failed = True
            color_capable = (getattr(sys.stdout, "isatty", lambda: False)()
                             and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb")
            print(f"{RED}{text}{RESET}" if color_capable and self._console_step_failed else text)

    def set_status(self, text: str):
        self._status_text = text
        if self._signals:
            self._signals.sig_status.emit(text)

    def log_banner(self):
        self._append("=" * 56, "section")
        self._append("  MCU Flasher by Naph — Setup & Verification", "section")
        self._append("=" * 56, "section")
        self._append("")

    def log_section(self, title: str):
        self._step_index += 1
        self._append(f"\n── {title} ──", "section")
        self.set_status(title)
        self.set_progress_percent(0)

    def log_subsection(self, title: str):
        self._append(f"\n── {title} ──", "subsection")
        self.set_status(title)

    def log_pip_line(self, line: str):
        self._append(f"    {line}", "dim")

    def log_status(self, msg: str):
        self._append(f"  {msg}", "normal")

    def log_ok(self, msg: str):
        self._append(f"  {msg}", "ok")

    def log_warn(self, msg: str):
        self._append(f"  {msg}", "warn")

    def log_fail(self, msg: str):
        self._append(f"  {msg}", "fail")

    def log_update_notice(self, pkg: str, current: str, latest: str):
        self._append(f"  ↑  {pkg}: {current} → {latest}", "update")

    def log_up_to_date(self, pkg: str, version: str):
        self._append(f"  {pkg} {version} is up to date", "dim")

    def log_dim(self, msg: str):
        self._append(f"  – {msg}", "dim")

    def update_pip_table_block(self, table_text: str):
        if self._signals:
            self._signals.sig_update_block.emit("pip", table_text)
        elif table_text.strip():
            self._append(table_text, "dim")

    def commit_pip_table_block(self):
        if self._signals:
            self._signals.sig_commit_block.emit()

    def update_platformio_progress_block(self, table_text: str):
        if self._signals:
            self._signals.sig_update_block.emit("pio", table_text)
        elif table_text.strip():
            self._append(table_text, "dim")

    def clear_platformio_progress_block(self):
        if self._signals:
            self._signals.sig_clear_block.emit()

    def stop_spinner(self, done_text: str = "Done", ok: bool = True):
        self._spinning = False
        if self._signals:
            self._signals.sig_stop_spinner.emit(done_text, ok)
        if ok:
            self.set_step_progress(self.TOTAL_STEPS, self.TOTAL_STEPS)

    def _total_steps_safe(self) -> int:
        return getattr(self, "TOTAL_STEPS", 9)

    def _overall_progress_from_step_pct(self, step_pct: float) -> float:
        total = max(1, self._total_steps_safe())
        step_index = max(1, min(self._step_index, total))
        step_fraction = max(0.0, min(100.0, float(step_pct))) / 100.0
        return max(0.0, min(100.0, ((step_index - 1) + step_fraction) * 100.0 / total))

    def set_step_progress(self, current: int, total: int):
        self._busy_generation += 1
        resolved_total = max(1, self._total_steps_safe())
        value = max(0.0, min(100.0, float(current) * 100.0 / resolved_total))
        self._overall_progress = value
        if self._signals:
            self._signals.sig_progress.emit(value)

    def set_progress_percent(self, pct: int | float):
        step_pct = max(0.0, min(100.0, float(pct)))
        self._current_step_pct = step_pct
        value = self._overall_progress_from_step_pct(step_pct)
        self._overall_progress = value
        if self._signals:
            self._signals.sig_progress.emit(value)

    def start_busy(self, start_pct: int | float | None = None, cap_pct: int | float = 92):
        self._busy_generation += 1
        generation = self._busy_generation
        current = float(self._current_step_pct)
        if start_pct is not None:
            current = max(current, float(start_pct))
        current = max(0.0, min(99.0, current))
        cap = max(current + 0.5, min(99.0, float(cap_pct)))
        self._current_step_pct = current

        def _tick():
            if self._closed or generation != self._busy_generation:
                return
            value = float(self._current_step_pct)
            if value < cap:
                delta = max(0.20, min(1.20, (cap - value) * 0.08))
                value = min(cap, value + delta)
                self._current_step_pct = value
                overall = self._overall_progress_from_step_pct(value)
                self._overall_progress = overall
                if self._signals:
                    self._signals.sig_progress.emit(overall)
                t = threading.Timer(0.12, _tick)
                t.daemon = True
                t.start()

        _tick()

    def stop_busy(self, restore_step: bool = True):
        self._busy_generation += 1

    def show_error(self, title: str, msg: str):
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(0, msg, title, 0x10)
            except Exception:
                pass

    def pump(self):
        if self._app:
            self._app.processEvents()
        elif self._native_window:
            self._native_window.pump()

    def offer_micropython(self, *, install_requested=False) -> bool:
        """Run requested ESP-IDF setup in this Qt setup window; True once it is ready.

        The text view exists only until a missing or damaged Qt is repaired, so
        ESP-IDF setup never runs there: it asks for the window first and, without
        one, leaves MicroPython unavailable while Arduino C++ continues.
        """
        from src.modules.bootstrap_micropython import DESCRIPTION, complete_offer, offer_pending

        if self._closed or not offer_pending(sys.argv, install_requested=install_requested):
            return False
        if self._app is None and not self.request_qt_promotion():
            self.root.after(0, self.log_warn,
                            "ESP-IDF setup needs the Bootstrap window, which could not open. "
                            "Run Bootstrap repair, then install ESP-IDF from Settings → MicroPython setup.")
            return False
        window = self._window
        selected = threading.Event()
        cancelled = threading.Event()
        choice = None

        def reply(action):
            nonlocal choice
            if action == "cancel":
                cancelled.set()
            elif not selected.is_set():
                choice = action
                selected.set()

        def show():
            # One more stage for the overall bar; earlier posted stages ran first.
            self.TOTAL_STEPS = max(self._total_steps_safe(), self._step_index + 1)
            window.show_micropython_offer(DESCRIPTION, reply)
            if install_requested:
                window._install_micropython()

        self.root.after(0, show)
        while not selected.wait(.1):
            if self._closed:
                return False
        try:
            if not self._closed:
                return complete_offer(choice, view=_BootstrapSetupView(self),
                                      cancelled=lambda: self._closed or cancelled.is_set())
        finally:
            self.root.after(0, window.end_micropython_offer)
        return False

    def mainloop_until_done(self):
        # The text view ends during a successful promotion. The same creating
        # thread then owns Qt's event loop while the setup worker continues.
        if self._native_window is not None and self._app is None:
            try:
                self._native_window.mainloop()
            except Exception as exc:
                _record_bootstrap_exception(f"Bootstrap console loop error: {exc}")
        if self._app is not None and self._window is not None and not self._closed:
            try:
                self._app.exec()
            except Exception as exc:
                _record_bootstrap_exception(f"Bootstrap Qt mainloop error: {exc}")
        elif self._native_window is None and self._app is None:
            self._done_event.wait()

    def hide(self):
        if self._signals:
            self._signals.sig_hide.emit()

    def close_after_delay(self, delay_s: float | None = None):
        if delay_s is None:
            delay_s = BOOTSTRAP_CLOSE_DELAY_S
        delay_s = max(0.0, float(delay_s))
        t = threading.Timer(delay_s, self.close)
        t.daemon = True
        t.start()

    def close(self):
        if not self._closed:
            self._closed = True
            self._spinning = False
            self._done_event.set()
            if self._signals:
                self._signals.sig_close.emit()



class _BootstrapSetupView:
    """bootstrap_micropython's view contract on this setup window, posted to its thread."""

    def __init__(self, gui: BootstrapGUI):
        self._gui = gui
        self._live = False

    def _post(self, func, *args):
        self._gui.root.after(0, func, *args)

    def section(self, text):
        self._post(self._gui.log_section, text)

    def detail(self, text):
        # Technical details and the durable log only; the live row summarizes it.
        self._post(self._gui._append, f"    {text}", "detail")

    def progress(self, status):
        from src.modules.bootstrap_micropython import progress_row, status_text
        self._live = True
        self._post(self._gui.update_platformio_progress_block, progress_row(status))
        self._post(self._gui.set_status, status_text(status))
        self._post(self._gui.set_progress_percent, status.overall)

    def end_progress(self):
        if self._live:
            self._live = False
            self._post(self._gui.clear_platformio_progress_block)

    def result(self, text, tag="normal"):
        self._post(self._gui._append, f"  {text}", tag)
        if tag == "ok":
            self._post(self._gui.set_progress_percent, 100)


# ─────────────────────────────────────────────────────────────
# Console helpers — proxy to GUI when live, else plain print
# ─────────────────────────────────────────────────────────────
def banner():
    if _gui:
        _gui.log_banner()
    else:
        _record_bootstrap_log("SECTION", "MCU Flasher by Naph - Bootstrap")
        os.system("")
        print(f"\n{CYAN}{BOLD}{'=' * 56}")
        print("   MCU Flasher by Naph — Bootstrap")
        print(f"{'=' * 56}{RESET}\n")

def status(msg: str, color: str = CYAN):
    if _gui:
        _gui.log_status(msg)
    else:
        _record_bootstrap_log("STATUS", msg)
        print(f"  {color}{RESET} {msg}")

def ok(msg: str):
    if _gui:
        _gui.log_ok(msg)
    else:
        _record_bootstrap_log("OK", msg)
        print(f"  {GREEN}{RESET} {msg}")

def warn(msg: str):
    if _gui:
        _gui.log_warn(msg)
    else:
        _record_bootstrap_log("WARN", msg)
        print(f"  {YELLOW}{RESET} {msg}")

def fail(msg: str):
    if _gui:
        _gui.log_fail(msg)
    else:
        _record_bootstrap_log("FAIL", msg)
        print(f"  {RED}{RESET} {msg}")

def section(title: str):
    if _gui:
        _gui.log_subsection(title)
    else:
        _record_bootstrap_log("SECTION", title)
        print(f"\n  {CYAN}{BOLD}── {title} ──{RESET}")

def update_notice(pkg: str, current: str, latest: str):
    if _gui:
        _gui.log_update_notice(pkg, current, latest)
    else:
        _record_bootstrap_log("UPDATE", f"{pkg}: {current} -> {latest}")
        print(f"  {YELLOW}↑{RESET}  {BOLD}{pkg}{RESET}: {DIM}{current}{RESET} → {GREEN}{latest}{RESET}")

def up_to_date(pkg: str, version: str):
    if _gui:
        _gui.log_up_to_date(pkg, version)
    else:
        _record_bootstrap_log("OK", f"{pkg} {version} is up to date")
        print(f"  {GREEN}{RESET} {pkg} {DIM}{version}{RESET} is up to date")


def dim(msg: str):
    """Log an informational line in either GUI or console mode."""
    if _gui:
        _gui.log_dim(msg)
    else:
        _record_bootstrap_log("INFO", msg)
        print(f"  {DIM}-{RESET} {msg}")


# ═══════════════════════════════════════════════════════════════
# UPDATE CHECKER
# ═══════════════════════════════════════════════════════════════

def _fetch_url(url: str, timeout: int = 8) -> str | None:
    """Fetch a URL, return body text or None on any error."""
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "mcu-flash-gui-bootstrap/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", errors="replace")
    except Exception:
        return None


def _is_network_reachable(timeout: float = 2.0) -> bool:
    """Best-effort check: can we open a TCP socket to pypi.org:443 within `timeout`?

    Used to short-circuit a fan-out of online update probes when the network is
    clearly unavailable.  A single lightweight probe beats letting 8-9 probes
    each wait out their own 8-20s socket timeout."""
    try:
        import socket
        with socket.create_connection(("pypi.org", 443), timeout=timeout):
            return True
    except Exception:
        return False


def _pip_installed_version(pkg_import: str, pkg_name: str) -> str | None:
    """Read fresh metadata from the exact environment pip will update."""
    from src.modules.bootstrap_updates import installed_version
    return installed_version(_get_target_python(), pkg_name)


def _pip_latest_version(pkg_name: str) -> str | None:
    """Query PyPI JSON API for the latest stable release of a package."""
    body = _fetch_url(f"https://pypi.org/pypi/{pkg_name}/json")
    if not body:
        return None
    try:
        data = json.loads(body)
        return data["info"]["version"]
    except Exception:
        return None


def _pip_upgrade(pkg_name: str) -> bool:
    """Upgrade a pip package with the same finite large-Qt budget as setup."""
    from src.modules.bootstrap_pip_monitor import install_timeout
    normalized = re.sub(r"[-_.]+", "-", pkg_name).lower()
    if normalized in {"pyside6", "pyqt5", "qscintilla"}:
        return _run_pip_install(["--upgrade", pkg_name], timeout=install_timeout({
            "pyside6" if normalized == "pyside6" else "pyqt5_qscintilla"}))
    return _run_pip_install(["--upgrade", pkg_name])



def _version_tuple(v: str):
    """Compare release, prerelease and postrelease versions consistently."""
    try:
        from packaging.version import Version
    except ImportError:
        # pip is already a required setup dependency and bundles this parser.
        from pip._vendor.packaging.version import Version
    return Version(v)


def check_pip_package_update(pkg_name: str, pkg_import: str | None = None) -> dict:
    """
    Check one pip package for updates.
    Returns: {"name": str, "installed": str|None, "latest": str|None,
               "update_available": bool, "error": str|None}
    """
    installed = _pip_installed_version(pkg_import or pkg_name, pkg_name)
    if installed is None:
        return {"name": pkg_name, "installed": None, "latest": None,
                "update_available": False, "error": "not installed"}

    latest = _pip_latest_version(pkg_name)
    if latest is None:
        return {"name": pkg_name, "installed": installed, "latest": None,
                "update_available": False, "error": "could not reach PyPI"}

    update_available = _version_tuple(latest) > _version_tuple(installed)
    return {"name": pkg_name, "installed": installed, "latest": latest,
            "update_available": update_available, "error": None}


def _arduino_cli_version_of(cli: str | None) -> str | None:
    """Return the version reported by one arduino-cli executable, e.g. '1.1.1'."""
    if not cli:
        return None
    try:
        result = subprocess.run(
            [cli, "version"],
            capture_output=True, text=True, timeout=8,
            encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        # Output looks like: "arduino-cli  Version: 1.1.1 Commit: ..."
        import re
        m = re.search(r"Version:\s*([\d.]+)", result.stdout)
        if m:
            return m.group(1)
    except Exception:
        pass
    return None


def _arduino_cli_installed_version() -> str | None:
    """Return the version of the arduino-cli the application uses."""
    return _arduino_cli_version_of(find_arduino_cli())


def _user_arduino_cli() -> str | None:
    """The copy Setup unpacked for this account, which may be newer than Program Files."""
    if sys.platform != "win32":
        return None
    from src.modules.windows_components import arduino_cli_user_folder
    folder = arduino_cli_user_folder()
    path = folder / "arduino-cli.exe" if folder is not None else None
    return str(path) if path is not None and path.is_file() else None


def _verified_arduino_cli_upgrade(required: str) -> tuple[str | None, str | None]:
    """Find an installed arduino-cli at least ``required`` and remember its path.

    The MSI installs under Program Files (or the per-user Programs folder), while
    the remembered path can still name an older copy elsewhere; the update check
    reads the remembered one, so it must point at the upgraded executable.
    """
    candidates = []
    for candidate in (_user_arduino_cli(), _search_arduino_cli_install_dirs(), shutil.which("arduino-cli"), find_arduino_cli()):
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    best_path, best_version = None, None
    for candidate in candidates:
        version = _arduino_cli_version_of(candidate)
        if not version:
            continue
        try:
            if best_version is None or _version_tuple(version) > _version_tuple(best_version):
                best_path, best_version = candidate, version
        except Exception:
            continue
    try:
        if best_path and _version_tuple(best_version) >= _version_tuple(required):
            _cache_arduino_cli_path(best_path)
            return best_path, best_version
    except Exception:
        pass
    return None, best_version


def _arduino_cli_latest_version() -> str | None:
    """
    Query the latest version of arduino-cli.
    """
    # ── Strategy 1: GitHub releases redirect URL (extremely reliable & non-rate-limited) ──
    try:
        import urllib.request
        req = urllib.request.Request(
            "https://github.com/arduino/arduino-cli/releases/latest",
            headers={"User-Agent": "mcu-flash-gui-bootstrap/1.0"}
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            final_url = r.geturl()
            # final_url looks like: https://github.com/arduino/arduino-cli/releases/tag/v1.5.1
            tag = final_url.split("/")[-1]
            if tag and tag.startswith("v"):
                return tag.lstrip("v")
    except Exception:
        pass

    # `arduino-cli upgrade` is not a version query: it upgrades every installed
    # core and library, so it must never run as part of an update check.

    # ── Strategy 2: GitHub releases API (fallback) ──
    body = _fetch_url("https://api.github.com/repos/arduino/arduino-cli/releases/latest")
    if body:
        try:
            data = json.loads(body)
            tag = data.get("tag_name", "")          # e.g. "v1.1.1"
            if tag:
                return tag.lstrip("v")
        except Exception:
            pass

    return None


def check_arduino_cli_update() -> dict:
    """Check arduino-cli for updates, tolerating unreachable GitHub."""
    installed = _arduino_cli_installed_version()
    if installed is None:
        return {"name": "arduino-cli", "installed": None, "latest": None,
                "update_available": False, "error": "not installed"}

    latest = _arduino_cli_latest_version()
    if latest is None:
        # Network is simply unreachable — not an error worth printing,
        # just skip silently so the bootstrap doesn't scare users.
        return {"name": "arduino-cli", "installed": installed, "latest": None,
                "update_available": False, "error": "network unavailable — skipping"}

    update_available = _version_tuple(latest) > _version_tuple(installed)
    if update_available:
        # An earlier run may already have installed the release elsewhere while
        # the remembered path still named an older copy: adopt it, don't re-offer.
        upgraded_path, found = _verified_arduino_cli_upgrade(latest)
        if upgraded_path:
            installed, update_available = found, False
    return {"name": "arduino-cli", "installed": installed, "latest": latest,
            "update_available": update_available, "error": None}


def _pio_installed_version() -> str | None:
    """Return the installed platformio version string, e.g. '6.1.16'."""
    return _pip_installed_version("platformio", "platformio")


def _pio_upgrade() -> bool:
    """Update the same target environment used by version detection."""
    return _pip_upgrade("platformio")


def check_pio_update() -> dict:
    """Check PlatformIO for updates."""
    installed = _pio_installed_version()
    if installed is None:
        return {"name": "platformio", "installed": None, "latest": None,
                "update_available": False, "error": "not installed"}

    latest = _pip_latest_version("platformio")
    if latest is None:
        return {"name": "platformio", "installed": installed, "latest": None,
                "update_available": False, "error": "could not reach PyPI"}

    update_available = _version_tuple(latest) > _version_tuple(installed)
    return {"name": "platformio", "installed": installed, "latest": latest,
            "update_available": update_available, "error": None}


def check_python_update() -> dict:
    """The private Python runtime in src/_python is strictly isolated and managed locally.
    External system Python updates from winget or the web are denied.
    """
    import sys
    current_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    return {
        "name": "python",
        "installed": current_ver,
        "latest": current_ver,
        "update_available": False,
        "error": None,
    }


def _install_python_update(package_id: str) -> bool:
    """External/system Python installations are strictly denied.
    MCU Flasher exclusively uses the private runtime at src/_python.
    """
    return False


_UPDATE_CHECK_PACKAGES = [
    "python", "pip", "pyserial", "psutil", "pywebview",
    "pywinpty", "websockets", "esptool", "platformio", "arduino-cli",
]


def _render_update_summary_block(results: dict[str, dict], *, state_fallback: str | None = None):
    """
    Render an always-shown summary block listing every managed package and
    its state (up-to-date / update-available / errored / not-installed).

    *results* maps package-key → result dict (the same shape produced by the
    *check_* functions).  When *state_fallback* is set, every package whose
    key is missing from *results* is logged with that fallback state — used so
    the skip / offline early-return paths still print a full per-package list
    instead of a single line.

    Returns the list of result dicts for which an update is available, so the
    caller can proceed to the install prompt / upgrade logic.
    """
    order = list(_UPDATE_CHECK_PACKAGES)
    if sys.platform == "win32":
        order.append("pywin32")

    updates_found: list[dict] = []

    summary_header = "Update check results:"
    if _gui:
        _gui.log_dim(summary_header)
    else:
        _record_bootstrap_log("INFO", summary_header)
        print(f"  {DIM}-{RESET} {summary_header}")

    for key in order:
        r = results.get(key)

        if r is None:
            if state_fallback:
                dim(f"{key}: {state_fallback}")
            else:
                dim(f"{key}: not checked (no result)")
            continue

        if r.get("error") == "not installed":
            dim(f"{key} is not installed; skipping its update check.")
            continue
        if r.get("error"):
            if "network unavailable" in (r["error"] or "").lower() or \
               "skipping" in (r["error"] or "").lower():
                dim(f"{key}: {r['error']}")
            else:
                warn(f"{key}: {r['error']}")
            continue
        if r.get("update_available"):
            update_notice(key, r["installed"], r["latest"])
            updates_found.append(r)
        else:
            up_to_date(key, r["installed"])

    return updates_found


def run_update_checks():
    """
    Check all managed utilities for updates, using a small bounded worker pool.

    Startup enters a distinct update stage. The work uses at most three
    network threads and reads the target environment's fresh metadata in
    process, without importing its packages or spawning a process for every
    version check.

    Updates it finds are installed straight away, without asking: they are
    verified versions of components the app already uses, and the app offers
    no way to turn them off. Only MCU_FLASH_GUI_SKIP_UPDATES, for offline
    deployments, skips them; it is rechecked before each install.
    """
    if _gui:
        _gui.root.after(0, _gui.log_section, "Checking for updates")
    else:
        section("Checking for updates")

    skip_reason = _update_check_skip_reason()
    if skip_reason:
        warn(f"Online update checks skipped: {skip_reason}.")
        _render_update_summary_block(
            {},
            state_fallback=f"check skipped ({skip_reason})",
        )
        return "skipped"

    status("Update checks enabled. Querying PyPI, GitHub, and winget...", DIM)
    update_target = _get_target_python()
    try:
        # Pip still uses its short Windows spelling to avoid MAX_PATH; show
        # the actual environment location to the user, including junctions.
        update_target_display = update_target.resolve()
    except (OSError, RuntimeError):
        update_target_display = update_target
    dim(f"Update target: {update_target_display}")

    # Fast offline check: if we can't even reach pypi.org:443 in 2 seconds,
    # every probe below will just sit in its socket timeout (8-20s each).
    # Bail with a single log line so the bootstrap window proceeds.
    if not _is_network_reachable(timeout=2.0):
        dim("Offline detected; online update checks were not run.")
        _render_update_summary_block(
            {},
            state_fallback="not checked (offline)",
        )
        return "offline"

    from concurrent.futures import wait, FIRST_COMPLETED
    from concurrent.futures.thread import ThreadPoolExecutor

    results: dict[str, dict] = {}

    checks = [
        ("python",     lambda: check_python_update()),
        ("pip",        lambda: check_pip_package_update("pip")),
        ("pyserial",   lambda: check_pip_package_update("pyserial")),
        ("psutil",     lambda: check_pip_package_update("psutil")),
        ("pywebview",  lambda: check_pip_package_update("pywebview", "webview")),
        ("pywinpty",   lambda: check_pip_package_update("pywinpty", "winpty")),
        ("websockets", lambda: check_pip_package_update("websockets")),
        ("esptool",    lambda: check_pip_package_update("esptool")),
        ("platformio", lambda: check_pio_update()),
        ("arduino-cli",lambda: check_arduino_cli_update()),
    ]
    # OpenCode is not checked: Bootstrap installs it once when it is missing
    # and never updates or reinstalls it (see ensure_opencode_cli). Neither is
    # PySide6: this window runs on it, and Windows cannot replace loaded Qt
    # DLLs, so an upgrade here left it half-installed. Repair reinstalls it.
    if sys.platform == "win32":
        checks.append(("pywin32", lambda: check_pip_package_update("pywin32")))

    # Keep this deliberately small for older/low-memory machines. Package
    # versions are read in-process, so the pool only covers network requests.
    executor = ThreadPoolExecutor(
        max_workers=min(3, len(checks)),
        thread_name_prefix="MCUUpdateCheck",
    )
    try:
        futures = {executor.submit(fn): key for key, fn in checks}
        pending = set(futures)
        while pending:
            skip_reason = _update_check_skip_reason()
            if skip_reason:
                warn(f"Online update checks skipped: {skip_reason}.")
                return "skipped"
            done, pending = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
            for future in done:
                key = futures[future]
                try:
                    results[key] = future.result()
                except Exception as exc:
                    results[key] = {
                        "name": key, "installed": None, "latest": None,
                        "update_available": False, "error": f"check failed: {exc}",
                    }
    finally:
        # Running read-only requests retain their finite timeouts; queued probes
        # are cancelled. Skip never waits for the whole network batch to drain.
        executor.shutdown(wait=False, cancel_futures=True)

    # ── Display results (always shows per-package summary block) ──
    updates_found = _render_update_summary_block(results)

    skip_reason = _update_check_skip_reason()
    if skip_reason:
        warn(f"Optional updates skipped: {skip_reason}.")
        return "skipped"

    if not updates_found:
        unverified = [key for key, result in results.items() if result.get("error")]
        if unverified:
            warn("Update checks incomplete for " + ", ".join(sorted(unverified))
                 + "; see the diagnostics above.")
            return "incomplete"
        ok("All utilities are up to date.")
        return "up_to_date"

    # ── Prompt / auto-update ─────────────────────────────────
    pip_updates    = [r for r in updates_found if r["name"] not in ("arduino-cli", "python")]
    cli_updates    = [r for r in updates_found if r["name"] == "arduino-cli"]
    python_updates = [r for r in updates_found if r["name"] == "python"]

    # Updates install without a question. Only the environment's opt-out skips
    # them, and it is read again before each install below.
    skip_reason = _update_check_skip_reason()
    if skip_reason:
        warn(f"Optional updates skipped: {skip_reason}.")
        return "skipped"
    status(f"Installing {len(updates_found)} update{'' if len(updates_found) == 1 else 's'}…")
    for r in pip_updates:
        skip_reason = _update_check_skip_reason()
        if skip_reason:
            warn(f"Remaining optional updates skipped: {skip_reason}.")
            return "skipped"
        status(f"Upgrading {r['name']} {r['installed']} → {r['latest']}...")
        if _pip_upgrade(r["name"]):
            try:
                actual = _pip_installed_version(r["name"], r["name"])
                verified = actual is not None and _version_tuple(actual) >= _version_tuple(r["latest"])
            except Exception as exc:
                actual, verified = None, False
                warn(f"Could not verify {r['name']} after update: {exc}")
            if verified:
                ok(f"{r['name']} upgraded and verified at {actual}")
            else:
                warn(f"{r['name']} update was not verified in {_get_target_python()} (found {actual or 'no version'}); continuing")
        else:
            warn(f"Failed to upgrade {r['name']} — continuing")

    if python_updates:
        if _update_check_skip_reason():
            return "skipped"
        r = python_updates[0]
        if _install_python_update(r.get("package_id", "")):
            # Purge old env virtual environment folder so the new Python version builds a fresh env
            (SCRIPT_DIR / ".force_rebuild").touch()
            try:
                shutil.rmtree(SCRIPT_DIR / "env", ignore_errors=True)
            except Exception:
                pass

            ok(f"Python updated ({r['installed']} → {r['latest']}). Purged old environment.")
            
            # Release single-instance lock slot before restarting
            _release_bootstrap_slot()
            # No dialog to dismiss: Bootstrap restarts by itself and shows its own window.
            status("Restarting Bootstrap with the updated Python…")
            
            # Relaunch runThisOnWindows.vbs and exit current process
            vbs_launcher = SCRIPT_DIR / "direct" / "runThisOnWindows.vbs"
            if not vbs_launcher.exists():
                vbs_launcher = SCRIPT_DIR / "runThisOnWindows.vbs"
            if vbs_launcher.exists():
                try:
                    subprocess.Popen(["wscript.exe", str(vbs_launcher)], cwd=str(SCRIPT_DIR))
                except Exception:
                    pass
            os._exit(0)
        else:
            warn("Python was not updated; the existing environment will be kept.")

    if cli_updates:
        if _update_check_skip_reason():
            return "skipped"
        r = cli_updates[0]
        # `arduino-cli upgrade` upgrades installed cores and libraries, never
        # the CLI itself: it reported success while the version stayed put,
        # so the same update was offered on every launch. Install the exact
        # release, then believe only the version the executable reports.
        # The MSI needs an administrator, so an update through it asked on every
        # start until it was allowed. The release ZIP updates this account's copy.
        if sys.platform != "win32":
            warn("arduino-cli updates are prepared by this system's own setup; no update was applied here.")
        elif not _install_arduino_cli_for_user(r["latest"]):
            warn(
                f"Could not update arduino-cli to {r['latest']}; {r['installed']} stays in use. Download manually:\n"
                f"    {CYAN}https://arduino.github.io/arduino-cli/latest/installation/{RESET}"
            )
        else:
            upgraded_path, found = _verified_arduino_cli_upgrade(r["latest"])
            if upgraded_path:
                ok(f"arduino-cli upgraded and verified at {found} ({upgraded_path})")
            else:
                warn(f"arduino-cli {r['latest']} was installed, but the executable found reports "
                     f"{found or 'no version'}; the update will be offered again.")

    return "updates_available"


# ═══════════════════════════════════════════════════════════════
# ENSURE FUNCTIONS (install if missing)
# ═══════════════════════════════════════════════════════════════

# ── 1. Ensure pip ────────────────────────────────────────────
def ensure_pip() -> bool:
    """Make sure pip works in the selected target environment."""
    target_py = _get_target_python()
    from src.modules.windows_tool_paths import pip_environment

    child_env = pip_environment()
    child_flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

    def _pip_probe():
        return subprocess.run(
            [str(target_py), "-m", "pip", "--version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            env=child_env,
            creationflags=child_flags,
        )

    def _short_output(result) -> str:
        output = str(getattr(result, "stdout", "") or "").strip()
        if not output:
            return ""
        output = "\n".join(output.splitlines()[-8:])
        return output[-1600:]

    def _pip_is_healthy() -> bool:
        try:
            return _pip_probe().returncode == 0
        except Exception:
            return False

    if _pip_is_healthy():
        ok("pip already installed in target environment")
        return True

    section("Installing pip")
    status("pip is missing or incomplete in the target environment, bootstrapping...")

    def _remove_incomplete_target_pip() -> None:
        """Remove only pip's interrupted-install files from the target venv."""
        try:
            target_root = _get_target_venv_dir()
            if sys.platform == "win32":
                expected_python = target_root / "Scripts" / "python.exe"
                site_packages = target_root / "Lib" / "site-packages"
                scripts = target_root / "Scripts"
            else:
                expected_python = target_root / "bin" / "python"
                try:
                    site_packages = next((target_root / "lib").glob("python*/site-packages"))
                except StopIteration:
                    site_packages = target_root / "lib" / "site-packages"
                scripts = target_root / "bin"
            if not expected_python.is_file() or not expected_python.samefile(target_py):
                return

            if site_packages.is_dir():
                for entry in site_packages.iterdir():
                    name = entry.name.lower()
                    is_pip_metadata = (
                        (name.startswith("pip-") and name.endswith((".dist-info", ".egg-info")))
                        or (name.startswith("~ip-") and name.endswith(".dist-info"))
                    )
                    if name == "pip" or is_pip_metadata:
                        if entry.is_symlink():
                            entry.unlink(missing_ok=True)
                        elif entry.is_dir():
                            shutil.rmtree(entry, ignore_errors=True)
                        else:
                            entry.unlink(missing_ok=True)

            # Clear only pip's own launchers; ensurepip/get-pip will recreate
            # them after the package is installed successfully.
            if scripts.is_dir():
                for entry in scripts.iterdir():
                    name = entry.name.lower()
                    is_pip_launcher = (
                        name in {"pip", "pip.exe", "pip-script.py", "pip-script.pyw",
                                 "pip3", "pip3.exe", "pip3-script.py", "pip3-script.pyw"}
                        or re.fullmatch(r"pip3\.\d+(?:-script\.pyw?|\.exe)?", name)
                    )
                    if is_pip_launcher:
                        if entry.is_file() or entry.is_symlink():
                            entry.unlink(missing_ok=True)
        except Exception as exc:
            warn(f"Could not fully clear incomplete pip files from env: {exc}")

    # A failed pip install can leave a namespace-package directory and a
    # '~ip-*.dist-info' staging folder. Python may import that directory even
    # though pip cannot run; clear those known pip-only fragments, then use
    # ensurepip's bundled wheel before reaching for the network.
    _remove_incomplete_target_pip()

    ensurepip_result = None
    if _gui:
        _gui.start_busy()
    try:
        ensurepip_result = subprocess.run(
            [str(target_py), "-m", "ensurepip", "--upgrade", "--default-pip"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            env=child_env,
            creationflags=child_flags,
        )
        if ensurepip_result.returncode == 0 and _pip_is_healthy():
            ok("pip installed and verified via ensurepip")
            return True
        detail = _short_output(ensurepip_result)
        if ensurepip_result.returncode == 0:
            detail = (detail + "\n" if detail else "") + "ensurepip exited successfully but pip still failed its target-interpreter check."
        status("Bundled ensurepip did not produce a working pip; trying the official fallback.")
        if detail:
            warn(f"ensurepip diagnostic: {detail}")
    except Exception as exc:
        warn(f"ensurepip could not run in the target environment: {exc}")
    finally:
        if _gui:
            _gui.stop_busy(restore_step=True)

    # ensurepip itself may have left files behind before failing. Give the
    # network fallback a clean target just as we did for the bundled attempt.
    _remove_incomplete_target_pip()

    # Some embeddable runtimes omit a usable ensurepip wheel. Download get-pip
    # to the short Python installer temp folder, rather than leaving a stale
    # script in env/Scripts or using PlatformIO's long core temp path.
    pip_temp = child_env.get("TEMP") or child_env.get("TMP") or tempfile.gettempdir()
    try:
        temp_root = Path(tempfile.mkdtemp(prefix="mcuf-get-pip-", dir=pip_temp))
    except Exception:
        temp_root = Path(tempfile.mkdtemp(prefix="mcuf-get-pip-"))
    get_pip = temp_root / "get-pip.py"
    if _gui:
        _gui.start_busy()
    try:
        status("Downloading the official pip bootstrap fallback...")
        _download_file("https://bootstrap.pypa.io/get-pip.py", get_pip)
        result = subprocess.run(
            [str(target_py), str(get_pip)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            env=child_env,
            creationflags=child_flags,
        )
        if result.returncode == 0 and _pip_is_healthy():
            ok("pip installed and verified via get-pip.py")
            return True
        detail = _short_output(result)
        if result.returncode == 0:
            detail = (detail + "\n" if detail else "") + "get-pip.py exited successfully but pip still failed its target-interpreter check."
        fail("get-pip.py failed in the target environment." + (f"\n{detail}" if detail else ""))
        return False
    except Exception as exc:
        detail = _short_output(ensurepip_result) if ensurepip_result is not None else ""
        message = f"get-pip.py could not install pip: {exc}"
        if detail:
            message += f"\nensurepip diagnostic:\n{detail}"
        fail(message)
        return False
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
        if _gui:
            _gui.stop_busy(restore_step=True)


# ── 2. Ensure pyserial ───────────────────────────────────────
def upgrade_pip() -> bool:
    """Update pip after it has been bootstrapped successfully."""
    section("Updating pip")
    status("Installing the latest compatible pip...")
    if _run_pip_install(["--upgrade", "pip"]):
        ok("pip is up to date")
        return True
    warn("Could not update pip; continuing with the installed version.")
    return False


def ensure_pyserial() -> bool:
    try:
        import serial  # noqa: F401
        import serial.tools.list_ports  # noqa: F401
        ok("pyserial already installed")
        return True
    except ImportError:
        pass

    status("pyserial not found, installing via pip...")

    section("Installing pyserial")
    try:
        if not _run_pip_install(["pyserial"]):
            raise RuntimeError("pip exited with a non-zero status")
        ok("pyserial installed successfully")
        return True
    except Exception as e:
        fail(f"Failed to install pyserial: {e}")
        return False


# ── 2b. Ensure psutil ────────────────────────────────────────
def ensure_psutil() -> bool:
    try:
        import psutil  # noqa: F401
        ok("psutil already installed")
        return True
    except ImportError:
        pass

    status("psutil not found, installing via pip...")

    section("Installing psutil")
    try:
        if not _run_pip_install(["psutil"]):
            raise RuntimeError("pip exited with a non-zero status")
        ok("psutil installed successfully")
        return True
    except Exception as e:
        fail(f"Failed to install psutil: {e}")
        return False


# ── 2c. Ensure pywin32 (Windows only) ─────────────────────────
def ensure_pywin32() -> bool:
    """pywin32 (win32gui/win32con) is used on Windows to embed the code
    editor's native window directly inside the main GUI window instead of
    it opening as a separate floating window. It is required for the supported
    Windows embedded-editor experience."""
    if sys.platform != "win32":
        return True

    if _check_import_pywin32():
        _ensure_pywin32_system32_dlls()
        ok("pywin32 already installed")
        return True

    status("pywin32 not found, installing via pip...")

    section("Installing pywin32")
    try:
        if not _run_pip_install(["pywin32"]):
            raise RuntimeError("pip exited with a non-zero status")
        _ensure_pywin32_system32_dlls()
        ok("pywin32 installed successfully")
        return True
    except Exception as e:
        fail(f"Failed to install pywin32: {e}")
        return False


# ── 2c. Ensure esptool ───────────────────────────────────────
def ensure_esptool() -> bool:
    try:
        # pyrefly: ignore [missing-import]
        import esptool  # noqa: F401 — availability probe
        ok("esptool already installed")
        return True
    except ImportError:
        pass

    status("esptool not found, installing via pip...")

    section("Installing esptool")
    try:
        if not _run_pip_install(["esptool"]):
            raise RuntimeError("pip exited with a non-zero status")
        ok("esptool installed successfully")
        return True
    except Exception as e:
        fail(f"Failed to install esptool: {e}")
        return False


# ── 2d. Ensure pywebview ───────────────────────────────────────
def ensure_pywebview() -> bool:
    try:
        # pyrefly: ignore [missing-import]
        import webview  # noqa: F401
        ok("pywebview already installed")
        return True
    except ImportError:
        pass

    status("pywebview not found, installing via pip...")

    section("Installing pywebview")
    try:
        if not _run_pip_install(["pywebview"]):
            raise RuntimeError("pip exited with a non-zero status")
        ok("pywebview installed successfully")
        return True
    except Exception as e:
        fail(f"Failed to install pywebview: {e}")
        return False


# ── 2e. Ensure PyQt5 + QScintilla ─────────────────────────────
# ── Multithreaded Parallel Pip Package Manager ────────────────
def _get_target_venv_dir() -> Path:
    """Return the resolved directory of the target virtual environment."""
    if "VIRTUAL_ENV" in os.environ and os.environ["VIRTUAL_ENV"]:
        candidate = Path(os.environ["VIRTUAL_ENV"]).resolve()
        if candidate.is_dir():
            return candidate
    candidate_env = (SCRIPT_DIR / "env").resolve()
    if candidate_env.is_dir():
        return candidate_env
    if sys.executable:
        exe_p = Path(sys.executable).resolve()
        if (exe_p.parent.parent / "pyvenv.cfg").is_file():
            return exe_p.parent.parent
    return (SCRIPT_DIR / "env").resolve()


def _get_target_python() -> Path:
    """Return the exact Python executable for the target environment."""
    vroot = _get_target_venv_dir()
    py = vroot / "Scripts" / "python.exe" if sys.platform == "win32" else vroot / "bin" / "python"
    if py.is_file():
        from src.modules.windows_tool_paths import python_install_path
        spelling = python_install_path(py)
        if sys.platform == "win32" and (str(spelling).startswith("\\\\?\\") or len(str(spelling.parent.parent)) > 110):
            # Volumes can disable 8.3 names. A unique app-owned env junction
            # keeps pip's normal path syntax and Qt wheel destination short.
            namespace = _mcuflasher_app_root(vroot)
            if namespace is not None:
                import hashlib
                identity = hashlib.sha256(str(vroot.resolve()).casefold().encode("utf-8")).hexdigest()[:12]
                alias = _ensure_junction(namespace / (".python-env-" + identity), vroot)
                candidate = Path(alias) / "Scripts/python.exe" if alias else None
                if candidate is not None and candidate.is_file() and candidate.samefile(py):
                    return candidate
        return spelling
    from src.modules.windows_tool_paths import python_install_path
    return python_install_path(Path(sys.executable).resolve())


def _ensure_pywin32_system32_dlls(target_venv: Optional[Path] = None) -> None:
    """Ensure pywintypes*.dll and pythoncom*.dll are staged in Scripts and win32, and pywin32.pth exists."""
    if sys.platform != "win32":
        return
    try:
        vroot = target_venv or _get_target_venv_dir()
        sp = vroot / "Lib" / "site-packages"
        scripts_dir = vroot / "Scripts"
        if not sp.is_dir() or not scripts_dir.is_dir():
            return

        sys32_dir = sp / "pywin32_system32"
        if sys32_dir.is_dir():
            for dll in sys32_dir.glob("*.dll"):
                dest = scripts_dir / dll.name
                if not dest.exists():
                    try:
                        shutil.copy2(dll, dest)
                    except OSError:
                        pass
                w32_dest = sp / "win32" / dll.name
                if (sp / "win32").is_dir() and not w32_dest.exists():
                    try:
                        shutil.copy2(dll, w32_dest)
                    except OSError:
                        pass

        pth_file = sp / "pywin32.pth"
        if not pth_file.exists() and (sp / "win32").is_dir():
            try:
                pth_content = "# .pth file for the PyWin32 extensions\nwin32\nwin32\\lib\npythonwin\nimport pywin32_bootstrap\n"
                pth_file.write_text(pth_content, encoding="utf-8")
            except Exception:
                pass
    except Exception:
        pass


def _preseed_venv_site_packages(venv_dir: Path) -> int:
    """Leave distribution installation to the target interpreter's normal pip.

    Copying individual missing trees can mix old metadata with newer payloads
    and carry console scripts bound to the base interpreter. The base runtime
    can itself contain conflicting versions, so no unverified files are seeded
    into either fresh or existing environments. Dependency checks below install
    missing distributions through pip without merging host metadata or scripts.
    """
    return 0


def _get_target_site_packages_dirs() -> list[str]:
    """Return the search paths strictly for the target environment.
    Never returns the host Python's site-packages when targeting a virtual environment."""
    vroot = _get_target_venv_dir()
    if vroot:
        sp = vroot / "Lib" / "site-packages" if sys.platform == "win32" else vroot / "lib" / "site-packages"
        if sp.is_dir():
            dirs = [str(sp)]
            for sub in ("win32", "win32/lib"):
                sub_p = sp / sub
                if sub_p.is_dir():
                    dirs.append(str(sub_p))
            return dirs
        return []
    return []

def _check_spec(import_name: str) -> bool:
    """Fast check if import_name is present strictly in the target environment."""
    target_dirs = _get_target_site_packages_dirs()
    if not target_dirs:
        return False
    try:
        parts = import_name.split(".")
        cur_paths = target_dirs
        for part in parts:
            sp = importlib.machinery.PathFinder.find_spec(part, cur_paths)
            if sp is None:
                return False
            if sp.submodule_search_locations:
                cur_paths = list(sp.submodule_search_locations)
            else:
                cur_paths = None
        return True
    except Exception:
        return False

def _check_import_pyserial() -> bool:
    return _check_spec("serial") and _check_spec("serial.tools.list_ports")

def _check_import_psutil() -> bool:
    return _check_spec("psutil")

def _check_import_pywin32() -> bool:
    """Verify pywin32 strictly in the target environment so pywin32.pth is processed."""
    if sys.platform != "win32":
        return True
    if not (_check_spec("win32gui") and _check_spec("win32con")):
        return False
    target_py = _get_target_python()
    try:
        result = subprocess.run(
            [str(target_py), "-c", "import win32gui, win32con"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return result.returncode == 0
    except Exception:
        return False

def _check_import_esptool() -> bool:
    return _check_spec("esptool")

def _check_import_pywebview() -> bool:
    """Verify pywebview can actually import in the target environment."""
    if not _check_spec("webview"):
        return False
    target_py = _get_target_python()
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        result = subprocess.run(
            [str(target_py), "-c", "import webview; assert webview is not None"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            creationflags=creationflags,
        )
        return result.returncode == 0
    except Exception:
        return False

def _check_import_pywinpty() -> bool:
    if sys.platform != "win32":
        return True
    return _check_spec("winpty")

def _check_import_websockets() -> bool:
    return _check_spec("websockets")

def _check_import_pyqt5_qscintilla() -> bool:
    return _check_spec("PyQt5.QtWidgets") and _check_spec("PyQt5.Qsci")


def _check_import_libclang() -> bool:
    if not _check_spec("clang.cindex"):
        return False
    try:
        result = subprocess.run([str(_get_target_python()), "-I", "-c",
            "from clang.cindex import Index; Index.create()"], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False

def _check_import_certifi() -> bool:
    return _check_spec("certifi")

def _check_import_pyside6() -> bool:
    """Verify PySide6 + PySide6-WebEngine import and start in the target environment.

    ``find_spec`` can report a package as installed even when one of its
    startup dependencies is broken.  Verify in a fresh subprocess: a missing
    DLL fails the import, and a missing platform plugin aborts QApplication,
    which would otherwise crash every launch instead of being reinstalled.
    QtWebEngineProcess.exe starts only with the editor, so its file is checked.
    """
    if not (_check_spec("PySide6.QtWidgets") and _check_spec("PySide6.QtWebEngineWidgets")):
        return False
    target_py = _get_target_python()
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        result = subprocess.run(
            [
                str(target_py), "-c",
                "import os, PySide6, PySide6.QtSvg, PySide6.QtNetwork, PySide6.QtWebChannel, "
                "PySide6.QtWebEngineCore, PySide6.QtWebEngineWidgets; from PySide6.QtWidgets import QApplication; "
                "QApplication([]); raise SystemExit(not os.path.isfile("
                "os.path.join(os.path.dirname(PySide6.__file__), 'QtWebEngineProcess.exe')))",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            creationflags=creationflags,
        )
        return result.returncode == 0
    except Exception:
        return False

def _check_import_platformio() -> bool:
    return find_pio() is not None

def _check_import_requests() -> bool:
    return _check_spec("requests")

def _check_import_filetype() -> bool:
    return _check_spec("filetype")


def _check_import_mbed_python() -> bool:
    """Verify the pinned Mbed providers and their real APIs in the target Python."""
    if not all(_check_spec(name) for name in ("setuptools", "future", "past")):
        return False
    try:
        result = subprocess.run(
            [str(_get_target_python()), "-B", "-c",
             "from src.modules.mbed_compat import prepare_dependencies; prepare_dependencies()"],
            cwd=SCRIPT_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return result.returncode == 0
    except Exception:
        return False


from src.modules.mbed_compat import REQUIREMENTS as _MBED_PYTHON_REQUIREMENTS

PIP_PACKAGES_SPEC = [
    {
        "id": "libclang",
        "name": "LLVM source navigation",
        "check": _check_import_libclang,
        "pip_args": ["libclang==18.1.1"],
        "critical": True,
    },
    {
        "id": "mbed_python",
        "name": "Mbed Python compatibility",
        "check": _check_import_mbed_python,
        "pip_args": list(_MBED_PYTHON_REQUIREMENTS),
        "critical": True,
    },
    {
        "id": "pyserial",
        "name": "pyserial",
        "check": _check_import_pyserial,
        "pip_args": ["pyserial"],
        "critical": True,
    },
    {
        "id": "psutil",
        "name": "psutil",
        "check": _check_import_psutil,
        "pip_args": ["psutil"],
        "critical": True,
    },
    {
        "id": "pywin32",
        "name": "pywin32",
        "check": _check_import_pywin32,
        "pip_args": ["pywin32"],
        "critical": True,
    },
    {
        "id": "esptool",
        "name": "esptool",
        "check": _check_import_esptool,
        "pip_args": ["esptool"],
        "critical": True,
    },
    {
        "id": "pywebview",
        "name": "pywebview",
        "check": _check_import_pywebview,
        "pip_args": ["pywebview"],
        "critical": True,
    },
    {
        "id": "pywinpty",
        "name": "pywinpty",
        "check": _check_import_pywinpty,
        "pip_args": ["pywinpty"],
        "critical": True,
    },
    {
        "id": "websockets",
        "name": "websockets",
        "check": _check_import_websockets,
        "pip_args": ["websockets"],
        "critical": True,
    },
    {
        "id": "certifi",
        "name": "certifi",
        "check": _check_import_certifi,
        "pip_args": ["certifi"],
        "critical": True,
    },
    {
        "id": "requests",
        "name": "requests",
        "check": _check_import_requests,
        "pip_args": ["requests"],
        "critical": True,
    },
    {
        "id": "filetype",
        "name": "filetype",
        "check": _check_import_filetype,
        "pip_args": ["filetype"],
        "critical": True,
    },
    {
        "id": "pyqt5_qscintilla",
        "name": "PyQt5 / QScintilla",
        "check": _check_import_pyqt5_qscintilla,
        "pip_args": ["PyQt5", "QScintilla"],
        "critical": True,
    },
    {
        "id": "pyside6",
        "name": "PySide6",
        "check": _check_import_pyside6,
        # PySide6 bundles PySide6_Essentials, PySide6_Addons (including
        # QtWebEngineWidgets and QtWebEngineCore), and shiboken6.
        "pip_args": ["PySide6"],
        "critical": True,
    },
    {
        "id": "platformio",
        "name": "PlatformIO Core",
        "check": _check_import_platformio,
        "pip_args": ["platformio"],
        "critical": True,
    },
]


def _merge_bootstrap_wheels(worker_dir: Path, wheelhouse: Path) -> None:
    """Transfer finished downloads inside this run's owned temporary root.

    A same-volume rename preserves the wheel and its native metadata without
    reading/writing its payload again. Keep copy2 for filesystems or Windows
    sharing rules that reject rename, and retain the existing collision and
    best-effort merge policy. Merges are serialized after each worker exits.
    """
    for artifact in worker_dir.iterdir():
        if not artifact.is_file():
            continue
        target = wheelhouse / artifact.name
        if target.exists():
            continue
        try:
            # copy2 previously materialized any linked input. Keep that
            # behavior instead of publishing a link into a worker folder.
            if artifact.is_symlink():
                shutil.copy2(artifact, target)
                continue
            try:
                os.rename(artifact, target)
            except OSError:
                shutil.copy2(artifact, target)
        except OSError:
            pass


def ensure_pip_packages_parallel(
    gui: Optional[BootstrapGUI] = None,
    *,
    package_ids: set[str] | None = None,
    include_optional: bool = False,
) -> bool:
    """Install missing Python dependencies with safe adaptive parallelism.

    The bootstrap never runs multiple ``pip install`` processes against the
    same environment.  That can race on site-packages, .dist-info metadata,
    console scripts, and shared transitive dependencies.

    Instead it uses this portable strategy:

      1. check installed top-level packages in parallel;
      2. download missing packages in parallel into isolated worker folders;
      3. merge the downloaded artifacts into one temporary wheelhouse;
      4. run ONE pip install transaction against the environment;
      5. verify every package in a fresh/appropriate interpreter context;
      6. repair only packages that still fail, one at a time without cache.

    The normal GUI launcher rejects systems below four logical CPU
    cores/threads before bootstrap begins. This helper keeps a conservative
    fallback policy for standalone setup or repair calls:
        1-2 logical CPUs -> 1 download worker
        3-5 logical CPUs -> 2 download workers
        6+ logical CPUs  -> 3 download workers (hard cap)

    The GUI keeps the original per-dependency 50-cell progress bars.  Raw pip
    resolver output is hidden unless an operation fails.

    ``package_ids`` is reserved for feature-triggered installs (for example,
    the QScintilla viewer check).  The normal call installs every critical spec.
    ``include_optional`` is kept for backward compatibility but is a no-op since
    all specs are now marked ``critical``.
    """
    import concurrent.futures
    import concurrent.futures.thread
    import tempfile
    import threading

    if package_ids is not None:
        requested_ids = {str(value).strip().lower() for value in package_ids}
        active_specs = [
            spec for spec in PIP_PACKAGES_SPEC
            if str(spec.get("id", "")).lower() in requested_ids
            and not (spec["id"] == "pywin32" and sys.platform != "win32")
        ]
    else:
        active_specs = [
            spec for spec in PIP_PACKAGES_SPEC
            if (include_optional or spec.get("critical", True))
            and not (spec["id"] == "pywin32" and sys.platform != "win32")
        ]

    if not active_specs:
        return True

    table_lock = threading.RLock()
    pkg_states = {
        spec["id"]: {
            "name": spec["name"],
            "status": "Checking...",
            "pct": 0,
            "done": False,
            "ok": False,
        }
        for spec in active_specs
    }

    def _render_table():
        if not gui or getattr(gui, "_closed", False):
            return
        bar_cells = 50
        divider = "  " + "─" * 104
        rows = [divider]
        for spec in active_specs:
            state = pkg_states[spec["id"]]
            pct = max(0, min(100, int(round(state["pct"]))))
            filled = int(pct / 100 * bar_cells)
            bar = "▰" * filled + "▱" * (bar_cells - filled)
            rows.append(f"  {state['name']:<40}  {state['status']}")
            rows.append(f"  {bar}  {pct:3d}%")
            rows.append(divider)
        gui.update_pip_table_block("\n".join(rows))

    def _set_state(spec_id, *, status_text=None, pct=None, done=None, ok_value=None):
        changed = False
        with table_lock:
            state = pkg_states[spec_id]
            if status_text is not None and status_text != state["status"]:
                state["status"] = status_text
                changed = True
            if pct is not None:
                new_pct = max(0, min(100, int(round(pct))))
                # Never move a visible package bar backward.
                new_pct = max(new_pct, int(state["pct"]))
                if new_pct != state["pct"]:
                    state["pct"] = new_pct
                    changed = True
            if done is not None and bool(done) != state["done"]:
                state["done"] = bool(done)
                changed = True
            if ok_value is not None and bool(ok_value) != state["ok"]:
                state["ok"] = bool(ok_value)
                changed = True
            if changed:
                _render_table()

    def _set_all(specs, status_text, pct):
        with table_lock:
            changed = False
            for spec in specs:
                state = pkg_states[spec["id"]]
                if state["done"]:
                    continue
                if status_text != state["status"]:
                    state["status"] = status_text
                    changed = True
                new_pct = max(int(state["pct"]), int(pct))
                if new_pct != state["pct"]:
                    state["pct"] = new_pct
                    changed = True
            if changed:
                _render_table()

    def _check(spec):
        try:
            return bool(spec["check"]())
        except Exception:
            return False

    def _update_bottom_from_rows():
        if not gui or not active_specs:
            return
        with table_lock:
            # This is progress within the current top-level setup step.
            avg = sum(float(pkg_states[s["id"]]["pct"]) for s in active_specs) / len(active_specs)
        gui.set_progress_percent(max(0.0, min(100.0, avg)))

    if gui:
        gui.set_status("Checking Python package dependencies...")
        gui.set_progress_percent(2)

    _ensure_pywin32_system32_dlls()
    importlib.invalidate_caches()

    # Checks are read-only, so running these concurrently is safe.
    with concurrent.futures.thread.ThreadPoolExecutor(max_workers=min(3, max(1, len(active_specs)))) as executor:
        installed_flags = list(executor.map(_check, active_specs))

    with table_lock:
        for spec, installed in zip(active_specs, installed_flags):
            if installed:
                pkg_states[spec["id"]]["status"] = "Installed"
                pkg_states[spec["id"]]["pct"] = 100
                pkg_states[spec["id"]]["done"] = True
                pkg_states[spec["id"]]["ok"] = True
            else:
                pkg_states[spec["id"]]["status"] = "Waiting..."
                pkg_states[spec["id"]]["pct"] = 0
                pkg_states[spec["id"]]["done"] = False
                pkg_states[spec["id"]]["ok"] = False
                status(f"{spec['name']}: not installed, will download and install.")

    missing_specs = [spec for spec, installed in zip(active_specs, installed_flags) if not installed]

    if (gui is not None and "--resume-setup-window" not in sys.argv
            and any(spec["id"] == "pyside6" for spec in missing_specs) and _bootstrap_holds_target_qt()):
        # Windows keeps loaded Qt files locked, so pip cannot repair them; a fresh Bootstrap loads none.
        _record_bootstrap_log("SETUP", "PySide6 needs repair while this window runs on it; restarting Bootstrap.")
        gui.restart_for_window = True
        gui.close()
        return False

    if not missing_specs:
        # All packages already present — skip the progress table entirely
        # since there is nothing to download or install.
        if gui:
            gui.set_progress_percent(100)
        ok("All pip package dependencies are verified!")
        return True

    # Render the progress table only when there are packages to install,
    # so it shows meaningful download/install activity rather than a wall
    # of instant 100 % bars for already-installed packages.
    _render_table()

    # Fast offline termination: cannot download missing pip packages without internet
    if not _is_network_reachable(timeout=2.0):
        missing_names = ", ".join(s["name"] for s in missing_specs)
        for s in missing_specs:
            _set_state(s["id"], status_text="Offline (missing)", pct=0, done=True, ok_value=False)
        if gui:
            gui.commit_pip_table_block()
            gui.log_fail(f"Internet connection is required to download missing Python dependencies: {missing_names}")
        warn(f"Cannot download missing Python dependencies ({missing_names}) while offline.")
        return False

    cpu_count = max(1, int(os.cpu_count() or 1))
    if cpu_count <= 2:
        download_workers = 1
    elif cpu_count < 6:
        download_workers = 2
    else:
        download_workers = 3
    download_workers = max(1, min(download_workers, len(missing_specs)))

    status(
        f"Preparing {len(missing_specs)} Python dependencies "
        f"with {download_workers} parallel download worker"
        f"{'s' if download_workers != 1 else ''}..."
    )

    failure_details = {}
    download_failures = set()

    # One temporary root per bootstrap run.  Each package gets its own folder,
    # so concurrent pip processes never write the same artifact path.
    temp_root = Path(tempfile.mkdtemp(prefix="mcu_bootstrap_pip_"))
    wheelhouse = temp_root / "wheelhouse"
    wheelhouse.mkdir(parents=True, exist_ok=True)

    from src.modules import bootstrap_pip_monitor
    pip_abort = threading.Event()
    preserve_temporary = False
    # Retry genuine absolute-deadline failures, never quiet pip output.
    _DOWNLOAD_MAX_RETRIES = 2

    def _download_one(spec):
        sid = spec["id"]
        worker_dir = temp_root / f"download_{sid}"
        worker_dir.mkdir(parents=True, exist_ok=True)

        max_attempts = _DOWNLOAD_MAX_RETRIES + 1

        target_py = _get_target_python()
        cmd = [
            str(target_py),
            "-m",
            "pip",
            "download",
            *spec["pip_args"],
            "--dest",
            str(worker_dir),
            "--disable-pip-version-check",
            "--prefer-binary",
            "--only-binary",
            ":all:",
            "--retries",
            "3",
            "--timeout",
            "30",
            "--progress-bar",
            "off",
            "--no-input",
            # Reuse pip's content-addressed HTTP/wheel cache.  The previous
            # no-cache-dir policy forced a full redownload whenever a venv was
            # recreated, even when the same wheels were already present on the
            # machine.  Each worker still writes to its own destination; the
            # shared cache is read/write-safe because pip commits entries
            # atomically.
        ]

        from src.modules import bootstrap_pip_monitor
        timeout_limit = bootstrap_pip_monitor.download_timeout(
            sid, critical=spec.get("critical", True))

        last_detail = ""

        for attempt in range(max_attempts):
            if attempt > 0:
                # Show retry status in the per-package row.
                _set_state(
                    sid,
                    status_text=f"Retrying ({attempt + 1}/{max_attempts})...",
                    pct=5,
                )
                _update_bottom_from_rows()
                # Clean the worker dir so a partial download does not confuse
                # the next attempt.
                try:
                    for f in worker_dir.iterdir():
                        if f.is_file():
                            f.unlink(missing_ok=True)
                except Exception:
                    pass
                # Brief pause before retry to let transient issues settle.
                time.sleep(2)
            else:
                _set_state(sid, status_text="Downloading...", pct=5)
                _update_bottom_from_rows()
                status(f"Downloading {spec['name']} ({', '.join(spec['pip_args'])})...")

            phase_events = 0

            def _download_line(line):
                nonlocal phase_events
                low = line.strip().lower()
                # These are resolver phases, not fabricated byte progress.
                if low.startswith("collecting "):
                    phase_events += 1
                    _set_state(sid, status_text="Resolving...", pct=min(28, 10 + phase_events * 2))
                    status(f"{spec['name']}: {line.strip()}")
                elif ".metadata" in low and (low.startswith("downloading ") or low.startswith("using cached ")):
                    phase_events += 1
                    _set_state(sid, status_text="Reading metadata...", pct=min(38, 24 + phase_events * 2))
                    status(f"{spec['name']}: {line.strip()}")
                elif low.startswith("downloading ") or low.startswith("using cached "):
                    phase_events += 1
                    _set_state(sid, status_text="Downloading...", pct=min(68, 34 + phase_events * 3))
                    status(f"{spec['name']}: {line.strip()}")
                elif low.startswith("saved "):
                    _set_state(sid, status_text="Saving packages...", pct=70)
                    status(f"{spec['name']}: {line.strip()}")
                elif low.startswith("successfully downloaded"):
                    _set_state(sid, status_text="Downloaded", pct=75)
                _update_bottom_from_rows()

            from src.modules.windows_tool_paths import pip_environment
            try:
                result = bootstrap_pip_monitor.run(
                    cmd, env=pip_environment(), timeout=timeout_limit,
                    cancelled=lambda: pip_abort.is_set() or bool(gui and getattr(gui, "_closed", False)),
                    on_line=_download_line,
                    log_path=SCRIPT_DIR / "logs" / "bootstrap_pip.log",
                    label=f"pip download {sid}, attempt {attempt + 1}/{max_attempts}",
                    on_cleanup_failure=lambda detail: _record_bootstrap_log(
                        "FAIL", f"Python download {sid}: cleanup incomplete; setup is waiting for owned writers to stop: {detail}"),
                )
            except bootstrap_pip_monitor.PipCleanupError:
                pip_abort.set()
                raise
            _record_bootstrap_log("OK" if result.ok else "WARN",
                                  f"Python download {sid}: {result.summary}")
            if result.ok:
                _set_state(sid, status_text="Downloaded", pct=75)
                _update_bottom_from_rows()
                ok(f"Downloaded {spec['name']} successfully.")
                return sid, True, worker_dir, ""

            last_detail = f"{result.summary}\n{result.output}".strip()
            if result.reason.startswith("cancelled"):
                return sid, False, worker_dir, last_detail
            if (result.reason.startswith("absolute deadline") or result.reason == "could not start") and attempt < max_attempts - 1:
                continue
            return sid, False, worker_dir, last_detail

        # Should not reach here, but safety net.
        return sid, False, worker_dir, last_detail

    try:
        # Downloads/resolution are isolated from the environment, so this is the
        # safe place to use parallel pip processes.
        completed_downloads = 0
        with concurrent.futures.thread.ThreadPoolExecutor(
            max_workers=download_workers,
            thread_name_prefix="BootstrapPipDownload",
        ) as executor:
            future_map = {executor.submit(_download_one, spec): spec for spec in missing_specs}
            for future in concurrent.futures.as_completed(future_map):
                spec = future_map[future]
                sid = spec["id"]
                try:
                    result_sid, downloaded_ok, worker_dir, detail = future.result()
                except bootstrap_pip_monitor.PipCleanupError:
                    pip_abort.set()
                    raise
                except Exception as exc:
                    result_sid, downloaded_ok, worker_dir, detail = sid, False, temp_root / f"download_{sid}", str(exc)

                if downloaded_ok:
                    # Merge complete artifacts only after that worker exits.
                    _merge_bootstrap_wheels(worker_dir, wheelhouse)
                    completed_downloads += 1
                    _set_state(
                        result_sid,
                        status_text="Downloaded; waiting for remaining downloads",
                        pct=75,
                    )
                    if gui:
                        gui.set_status(
                            f"Downloaded {completed_downloads}/{len(missing_specs)} packages; "
                            "waiting for the remaining downloads..."
                        )
                else:
                    completed_downloads += 1
                    download_failures.add(result_sid)
                    failure_details[result_sid] = detail
                    # Do not abort.  The single install pass below may still
                    # satisfy this package from normal pip cache/index, so this
                    # is just a status note — not an error.  Use a neutral glyph
                    # so users don't think the install has failed while the
                    # unified pip transaction is still about to install it.
                    timed_out = "timeout" in str(detail).lower()
                    _set_state(
                        result_sid,
                        status_text=(
                            "Download timed out; retrying unified install"
                            if timed_out else "Unified install"
                        ),
                        pct=65,
                    )
                _update_bottom_from_rows()

        if gui and getattr(gui, "_closed", False):
            return False

        # Build one top-level install argument list.  Deduplicate while preserving
        # specification order.
        install_args = []
        seen = set()
        for spec in missing_specs:
            for arg in spec["pip_args"]:
                key = str(arg).lower()
                if key not in seen:
                    seen.add(key)
                    install_args.append(arg)

        _set_all(missing_specs, "Installing...", 80)
        _update_bottom_from_rows()
        pkg_names_str = ", ".join(s["name"] for s in missing_specs)
        status(f"Installing {len(missing_specs)} Python dependencies via pip ({pkg_names_str})...")
        if gui:
            gui.set_status(f"Installing Python dependencies ({pkg_names_str})...")

        def _install_line_callback(line: str):
            low = line.strip().lower()
            if low.startswith("installing collected packages:"):
                _set_all(missing_specs, "Installing...", 86)
                status(line.strip())
            elif low.startswith("successfully installed"):
                _set_all(missing_specs, "Verifying...", 95)
                ok(line.strip())
            elif any(low.startswith(p) for p in ("running setup.py", "building wheel", "created wheel", "installing")):
                status(f"  {line.strip()}")
            elif low.startswith("collecting ") or low.startswith("downloading "):
                status(f"  {line.strip()}")
            _update_bottom_from_rows()

        # Use the prepared wheelhouse as a fast local source, but keep the
        # normal package index available on the FIRST install.  The previous
        # offline-first design frequently had to run a second full resolver
        # transaction when a source/build dependency was not present locally.
        # This keeps the parallel prefetch benefit without paying for a normal
        # retry on successful fresh-machine installs.
        first_install_args = [
            "--no-warn-script-location",
            "--find-links",
            str(wheelhouse),
            *install_args,
        ]
        # When every download worker completed successfully, the wheelhouse
        # is a complete, deterministic install source.  Do not let pip query
        # the package index again for metadata or a newer candidate: that can
        # turn a local install back into a network-bound transaction.  If one
        # worker failed, keep the index available for the recovery path.
        if not download_failures:
            first_install_args.insert(0, "--no-index")

        from src.modules import bootstrap_pip_monitor
        missing_ids = {spec["id"] for spec in missing_specs}
        install_timeout = bootstrap_pip_monitor.install_timeout(
            missing_ids, recovery=bool(download_failures or any(
                not spec.get("critical", True) for spec in missing_specs)))
        install_ok = _run_pip_install(
            first_install_args,
            timeout=install_timeout,
            use_cache=True,
            only_binary=False,
            progress_start=80,
            progress_end=95,
            line_callback=_install_line_callback,
        )

        if gui and getattr(gui, "_closed", False):
            return False

        # Recovery is reserved for a real pip failure (for example a damaged
        # or permission-locked shared cache).  Retry once without cache rather
        # than doing an expected offline->online second pass every first run.
        if not install_ok:
            _set_all(missing_specs, "Retrying without cache...", 90)
            if gui:
                gui.set_status("Retrying Python dependency installation without pip cache...")
            # A complete wheelhouse is deliberately installed offline on the
            # first pass.  If that local transaction fails, recovery must be
            # allowed to consult the package index again; otherwise the retry
            # would repeat the same offline failure while only changing pip's
            # cache policy.
            retry_install_args = [
                arg for arg in first_install_args if str(arg).lower() != "--no-index"
            ]
            install_ok = _run_pip_install(
                retry_install_args,
                timeout=bootstrap_pip_monitor.install_timeout(missing_ids, recovery=True),
                use_cache=False,
                only_binary=False,
                progress_start=90,
                progress_end=96,
                line_callback=_install_line_callback,
            )

        if gui and getattr(gui, "_closed", False):
            return False

        # Verify all missing packages after the single transaction.
        # PathFinder retains negative directory results from the initial check.
        # Coarse timestamps can otherwise hide newly installed modules until a
        # restart, causing an unnecessary reinstall (or a false setup failure).
        importlib.invalidate_caches()
        _ensure_pywin32_system32_dlls()
        remaining = []
        for spec in missing_specs:
            sid = spec["id"]
            verified = _check(spec)
            if verified:
                _set_state(sid, status_text="Installed", pct=100, done=True, ok_value=True)
                ok(f"{spec['name']} installed and verified.")
            else:
                remaining.append(spec)
                _set_state(sid, status_text="Repairing...", pct=95, done=False, ok_value=False)
                warn(f"{spec['name']} verification failed; will repair individually.")
        _update_bottom_from_rows()

        # Targeted repair is intentionally serial.  It is used only when the
        # combined transaction succeeded incompletely or a package-specific
        # post-install/import issue remains (notably pywin32 on Windows).
        for spec in remaining:
            if gui and getattr(gui, "_closed", False):
                return False
            sid = spec["id"]
            status(f"Repairing {spec['name']} via pip...")
            if gui:
                gui.set_status(f"Repairing {spec['name']}...")

            repair_ok = _run_pip_install(
                [
                    "--no-warn-script-location",
                    "--force-reinstall",
                    "--find-links",
                    str(wheelhouse),
                    *spec["pip_args"],
                ],
                timeout=max(720 if sid == "platformio" else 480,
                            bootstrap_pip_monitor.install_timeout({sid})),
                use_cache=False,
                only_binary=False,
                progress_start=95,
                progress_end=98,
                line_callback=lambda line, _sid=sid: _set_state(
                    _sid,
                    status_text="Repairing...",
                    pct=97 if line.strip().lower().startswith("installing collected packages:") else 95,
                ),
            )

            if gui and getattr(gui, "_closed", False):
                return False
            importlib.invalidate_caches()
            _ensure_pywin32_system32_dlls()
            verified = repair_ok and _check(spec)
            if verified:
                _set_state(sid, status_text="Installed", pct=100, done=True, ok_value=True)
                ok(f"{spec['name']} repaired and verified.")
            else:
                if _LAST_PIP_ERROR:
                    failure_details[sid] = _LAST_PIP_ERROR
                _set_state(sid, status_text="Install Failed", pct=100, done=True, ok_value=False)
                fail(f"Failed to verify {spec['name']} after repair.")
            _update_bottom_from_rows()

        # Final fresh checks catch transitive changes made during a repair.
        importlib.invalidate_caches()
        _ensure_pywin32_system32_dlls()
        final_failed = []
        for spec in active_specs:
            verified = _check(spec)
            if verified:
                _set_state(spec["id"], status_text="Installed", pct=100, done=True, ok_value=True)
            else:
                _set_state(spec["id"], status_text="Install Failed", pct=100, done=True, ok_value=False)
                final_failed.append(spec)

        if gui:
            gui.set_progress_percent(100)

        if final_failed:
            names = ", ".join(spec["name"] for spec in final_failed)
            if gui:
                gui.commit_pip_table_block()
                gui.log_fail(f"Required Python dependencies failed: {names}")
                detail = next(
                    (failure_details.get(spec["id"]) for spec in final_failed if failure_details.get(spec["id"])),
                    "",
                )
                if detail:
                    gui.log_dim(f"pip: {detail.splitlines()[-1]}")
            return False

        _sync_private_python_site_packages()
        if gui:
            gui.commit_pip_table_block()
            gui.log_ok("All required pip package dependencies installed & verified!")
        return True

    except bootstrap_pip_monitor.PipCleanupError:
        preserve_temporary = True
        _record_bootstrap_log("FAIL", f"Python setup stopped after an owned-child cleanup failure; temporary files retained at {temp_root}.")
        raise
    finally:
        if not preserve_temporary:
            try:
                shutil.rmtree(temp_root, ignore_errors=True)
            except Exception:
                pass


def _sync_private_python_site_packages() -> None:
    """Compatibility hook: application dependencies remain in the target env.

    Bootstrap already imports Qt from env when the base runtime has none, and
    application children run with that env. Installing Qt into the base again
    duplicates its large payload and bypasses target-environment verification.
    Existing base packages are preserved; no host package is removed or copied.
    """
    return None


# Feature-triggered package groups — these are all critical packages; this
# mapping just provides a convenient name→spec lookup for callers that want
# to verify/reinstall a specific feature subset without running the full
# bootstrap again (e.g. the QScintilla viewer check in arduino_lib_req).
_FEATURE_PACKAGE_IDS: dict[str, set[str]] = {
    "qscintilla_viewer": {"pyqt5_qscintilla"},
}


def ensure_optional_pip_feature(
    feature: str,
    gui: Optional[BootstrapGUI] = None,
) -> bool:
    """Verify and, if needed, install all packages for a named feature group.

    All feature dependencies are treated as critical and are normally already
    installed by bootstrap. Offline workspace callers receive False and must
    request a separate bootstrap repair instead of installing at runtime.
    """
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") or os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME"):
        return False
    package_ids = _FEATURE_PACKAGE_IDS.get(str(feature).strip().lower())
    if not package_ids:
        return False
    return ensure_pip_packages_parallel(gui, package_ids=package_ids)


# WebView2 runtime detection.
_WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_WEBVIEW2_BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"


def check_webview2_runtime() -> bool:
    """Detect the Evergreen WebView2 Runtime using Microsoft's documented
    registry check: look up the 'pv' (product version) value under the
    WebView2 Runtime's EdgeUpdate client registration. Checked in the
    per-machine (WOW6432Node, for 64-bit Windows), per-machine (32-bit
    Windows), and per-user locations, since the runtime can be registered
    in any of the three depending on how it was installed."""
    if sys.platform != "win32":
        return True

    import winreg
    candidates = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\%s" % _WEBVIEW2_CLIENT_GUID),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\%s" % _WEBVIEW2_CLIENT_GUID),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients\%s" % _WEBVIEW2_CLIENT_GUID),
    ]
    for hive, subkey in candidates:
        try:
            key = winreg.OpenKey(hive, subkey)
            try:
                pv, _ = winreg.QueryValueEx(key, "pv")
                if pv and pv != "0.0.0.0":
                    return True
            finally:
                winreg.CloseKey(key)
        except (FileNotFoundError, OSError):
            continue
    return False


def _wait_for_webview2_runtime(timeout: int = 45) -> bool:
    """Wait for the installer to publish its registry registration."""
    if sys.platform != "win32":
        return True
    deadline = time.time() + max(1, int(timeout))
    while time.time() < deadline:
        if check_webview2_runtime():
            return True
        time.sleep(1.0)
    return check_webview2_runtime()


def _prepare_webview2_installer() -> Path | None:
    """Find or download the official Evergreen WebView2 bootstrapper."""
    installer = _find_installer_file("MicrosoftEdgeWebview2Setup.exe")
    if _is_valid_exe(installer):
        return installer

    # A copied/incomplete app folder may not include the bundled installer.
    # Download Microsoft's official Evergreen bootstrapper into the app's
    # installer cache so the same repair is available on the next launch.
    cache_path = SCRIPT_DIR / "installers" / "MicrosoftEdgeWebview2Setup.exe"
    try:
        section("Downloading Microsoft Edge WebView2 Runtime installer")
        _download_file(
            _WEBVIEW2_BOOTSTRAPPER_URL,
            cache_path,
            timeout=60,
            attempts=3,
        )
        if _is_valid_exe(cache_path):
            ok("WebView2 Runtime installer downloaded and verified")
            return cache_path
    except Exception as exc:
        warn(f"Could not download the WebView2 Runtime installer: {exc}")

    # Read-only app folders should not prevent a repair. Keep a temporary
    # verified copy for this run if the app cache cannot be written.
    try:
        temp_path = Path(tempfile.gettempdir()) / "MCU-Flasher" / "MicrosoftEdgeWebview2Setup.exe"
        _download_file(
            _WEBVIEW2_BOOTSTRAPPER_URL,
            temp_path,
            timeout=60,
            attempts=3,
        )
        if _is_valid_exe(temp_path):
            ok("WebView2 Runtime installer downloaded to the temporary repair cache")
            return temp_path
    except Exception as exc:
        warn(f"Temporary WebView2 installer download failed: {exc}")
    return None


def ensure_webview2_runtime() -> bool:
    """Install and verify the Microsoft Edge WebView2 Runtime.

    The Windows terminal and AI Assistant use this runtime. Bootstrap waits
    for the documented registry registration before reporting success.
    """
    if sys.platform != "win32":
        return True

    if check_webview2_runtime():
        ok("Microsoft Edge WebView2 Runtime is already installed")
        return True

    section("Installing Microsoft Edge WebView2 Runtime")
    from src.modules import windows_components
    scope = "machine" if _is_process_elevated() else "user"
    installed, detail = windows_components.winget_install("webview2", timeout=300, scope=scope)
    if installed and _wait_for_webview2_runtime(timeout=45):
        ok("Microsoft Edge WebView2 Runtime installed with winget")
        return True
    status(f"winget did not provide WebView2 ({detail or 'it is not registered yet'}); using its installer...")
    installer = _prepare_webview2_installer()

    if installer is None or not _is_valid_exe(installer):
        warn("WebView2 Runtime installer is missing or invalid after the download/verification attempt.")
        return False

    status("Launching WebView2 Runtime installer (silent)...")
    try:
        # /silent suppresses all UI; /install performs the actual install
        # (as opposed to the bootstrapper's default update-check behavior).
        result = subprocess.run(
            [str(installer), "/silent", "/install"],
            capture_output=True, text=True, timeout=180,
        )
        # Do not trust the process exit code by itself. The runtime may still
        # be registering, or the bootstrapper may return an informational
        # non-zero code. Only the post-install registry check certifies it.
        if _wait_for_webview2_runtime(timeout=45):
            ok("Microsoft Edge WebView2 Runtime installed and verified successfully")
            return True
        else:
            detail = (result.stdout + result.stderr).strip().splitlines()
            tail = detail[-1] if detail else "no installer detail was returned"
            warn(
                f"WebView2 Runtime was not detected after installation "
                f"(installer exit code {result.returncode}; {tail})."
            )
            return False
    except Exception as e:
        warn(f"Failed to run WebView2 Runtime installer: {e}")
        return False


# ── 3. Ensure PlatformIO ─────────────────────────────────────
def find_pio() -> list[str] | None:
    """
    Check if PlatformIO is available. Always uses  python -m platformio
    rather than the pio.exe / platformio.exe wrapper scripts — those are
    MSVC-compiled launchers that throw 0xc0000142 when the C++ runtime
    they were built against is missing on the target machine.
    """
    _cf = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    _pio_launcher = SCRIPT_DIR / "_pio_launcher.py"

    def _pio_cmd_for(py: Path) -> list[str]:
        if sys.platform == "win32" and _pio_launcher.exists():
            return [str(py), str(_pio_launcher)]
        return [str(py), "-m", "platformio"]

    def _py_has_platformio(py: Path) -> bool:
        try:
            if py.resolve() == Path(sys.executable).resolve():
                import importlib.util
                if importlib.util.find_spec("platformio") is not None:
                    return True
        except Exception:
            pass
        try:
            res = subprocess.run(
                [str(py), "-m", "platformio", "--version"],
                capture_output=True, timeout=15, creationflags=_cf,
            )
            return res.returncode == 0
        except Exception:
            return False

    # ── 1. Current interpreter (fastest) ──────────────────────────────────
    if _py_has_platformio(Path(sys.executable)):
        return _pio_cmd_for(Path(sys.executable))

    # ── 2. python.exe siblings in the venv Scripts / bin dir ──────────────
    python_dir = Path(sys.executable).parent
    for name in ["python.exe", "python3.exe", "python", "python3"]:
        for d in [python_dir, python_dir.parent / "Scripts", python_dir.parent / "bin"]:
            py_cand = d / name
            if py_cand.exists() and py_cand.resolve() != Path(sys.executable).resolve():
                if _py_has_platformio(py_cand):
                    return _pio_cmd_for(py_cand)

    # ── 3. PlatformIO's own embedded venv (PLATFORMIO_CORE_DIR/penv) ──────
    pio_core_dir = os.environ.get("PLATFORMIO_CORE_DIR")
    if pio_core_dir:
        pio_core_path = Path(pio_core_dir)
        for scripts_dir in [pio_core_path / "penv" / "Scripts", pio_core_path / "penv" / "bin"]:
            for name in ["python.exe", "python3.exe", "python", "python3"]:
                py_cand = scripts_dir / name
                if py_cand.exists():
                    if _py_has_platformio(py_cand):
                        return _pio_cmd_for(py_cand)

    return None


def ensure_platformio_scons(
    pio: list[str] | None = None,
    pio_core_dir: str | Path | None = None,
    *,
    gui: "BootstrapGUI | None" = None,
) -> bool:
    """Resolve/install genuine SCons metadata without pruning existing packages."""
    from src.modules.bootstrap_seed import prepare_scons
    from src.modules.bootstrap_package_recovery import atomic_package_writes, recover_packages
    core = Path(pio_core_dir or os.environ.get("PLATFORMIO_CORE_DIR")
                or _get_safe_platformio_core_dir(SCRIPT_DIR))
    os.environ["PLATFORMIO_CORE_DIR"] = str(core)
    try:
        if gui:
            gui.set_status("Checking PlatformIO SCons build engine...")
        recover_packages(core, log=status)
        with atomic_package_writes(core):
            prepare_scons(core, log=status)
        return True
    except Exception as exc:
        warn(f"Could not prepare PlatformIO SCons package: {exc}")
        return False


def ensure_platformio(gui: Optional["BootstrapGUI"] = None) -> bool:
    safe_core = str(_get_safe_platformio_core_dir(SCRIPT_DIR))
    os.environ["PLATFORMIO_CORE_DIR"] = safe_core
    pio = find_pio()
    if pio:
        ok("PlatformIO Core is already installed")
        return ensure_platformio_scons(pio, safe_core, gui=gui)

    status("PlatformIO not found, installing via pip...")
    status("This may take a few minutes on first run...")

    if _run_pip_install(["platformio"], timeout=300):
        ok("PlatformIO Core installed successfully")
        return ensure_platformio_scons(find_pio(), safe_core, gui=gui)
    else:
        fail("Failed to install PlatformIO Core")
        return False



# ── 3b. Pre-install board toolchains ─────────────────────────
def _get_board_download_dir() -> Path:
    """Read the same download directory arduino_lib_req.py / mcu_flash_gui.py
    use, so bootstrap can see which board cores the user has downloaded via
    the Board Downloader. Mirrors mcu_flash_gui.py's _get_download_dir()."""
    default_dir = Path(os.path.expanduser("~")) / "Documents" / "_MCUFlasherByNaph_src"
    settings_file = SCRIPT_DIR / "index_json" / "arduino_browser_settings.json"
    if not settings_file.exists():
        settings_file = SCRIPT_DIR / "src" / "dbs" / "arduino_browser_settings.json"
    if not settings_file.exists():
        settings_file = SCRIPT_DIR / "arduino_browser_settings.json"
    settings = {}
    if settings_file.exists():
        try:
            settings = json.loads(settings_file.read_text(encoding="utf-8"))
        except Exception:
            settings = {}

    if isinstance(settings, dict):
        download_dir = str(settings.get("download_dir", "") or "")
        if download_dir:
            current_dir = Path(os.path.expandvars(os.path.expanduser(download_dir)))
            if current_dir.is_dir():
                return current_dir

        # This file travels with copied projects, so its old absolute user
        # path is expected to become stale. Rewrite only this app-owned
        # setting to the current user's portable default.
        settings["download_dir"] = str(default_dir)
        temporary: Optional[Path] = None
        try:
            temporary = settings_file.with_name(
                settings_file.name + f".tmp-{os.getpid()}"
            )
            temporary.write_text(json.dumps(settings, indent=2), encoding="utf-8")
            os.replace(temporary, settings_file)
        except Exception:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except Exception:
                    pass
    return default_dir


def _normalize_board_identity(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _board_name_tokens(value: object) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(value or "").lower())) - {
        "board", "module", "device", "development", "dev", "kit", "version",
        "rev", "revision", "the", "with", "for", "series",
    }


def _load_downloaded_board_records() -> list[dict]:
    """Parse downloaded Arduino board cores without assuming PlatformIO IDs."""
    boards_path = _get_board_download_dir() / "Boards"
    records: list[dict] = []
    if not boards_path.is_dir():
        return records
    for boards_file in sorted(boards_path.glob("**/boards.txt"), key=lambda x: str(x).lower()):
        props_by_id: dict[str, dict[str, str]] = {}
        try:
            lines = boards_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            left, value = line.split("=", 1)
            if "." not in left:
                continue
            board_id, key = left.split(".", 1)
            if key.startswith("menu.") or ".menu." in key:
                continue
            props_by_id.setdefault(board_id.strip(), {})[key.strip()] = value.strip()
        for board_id, props in props_by_id.items():
            name = str(props.get("name") or "").strip()
            if not name:
                continue
            hwids: set[tuple[int, int]] = set()
            pieces: dict[str, dict[str, int]] = {}
            for key, value in props.items():
                match = re.match(r"^(?:upload_port\.)?(vid|pid)\.(\d+)$", key, re.IGNORECASE)
                if not match:
                    continue
                field, index = match.groups()
                try:
                    pieces.setdefault(index, {})[field.lower()] = int(str(value), 0)
                except ValueError:
                    pass
            for pair in pieces.values():
                if "vid" in pair and "pid" in pair:
                    hwids.add((pair["vid"], pair["pid"]))
            records.append({
                "arduino_id": board_id,
                "name": name,
                "mcu": str(props.get("build.mcu") or "").lower().strip(),
                "variant": str(props.get("build.variant") or "").strip(),
                "build_board": str(props.get("build.board") or "").strip(),
                "hwids": hwids,
                "source_file": str(boards_file),
                "source_core": boards_file.parent.name,
            })
    return records


def _load_installed_pio_board_catalog(pio_core_dir: str, platform: str = "") -> list[dict]:
    """Read canonical board JSON manifests from this exact PlatformIO core store."""
    root = Path(pio_core_dir)
    catalog: list[dict] = []
    platforms_root = root / "platforms"
    if not platforms_root.is_dir():
        return catalog
    try:
        platform_dirs = list(platforms_root.iterdir())
    except OSError:
        return catalog
    for platform_dir in platform_dirs:
        if not platform_dir.is_dir():
            continue
        platform_id = platform_dir.name.split("@", 1)[0]
        if platform and platform_id.lower() != platform.lower():
            continue
        board_dir = platform_dir / "boards"
        if not board_dir.is_dir():
            continue
        for manifest_path in board_dir.glob("*.json"):
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            build_raw = data.get("build")
            build: dict[str, Any] = build_raw if isinstance(build_raw, dict) else {}
            frameworks = data.get("frameworks") or []
            if isinstance(frameworks, str):
                frameworks = [frameworks]
            hwids: set[tuple[int, int]] = set()
            for pair in build.get("hwids") or []:
                if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    try:
                        hwids.add((int(str(pair[0]), 0), int(str(pair[1]), 0)))
                    except ValueError:
                        pass
            extra_flags = build.get("extra_flags") or []
            if isinstance(extra_flags, str):
                extra_flags = [extra_flags]
            defines = {
                _normalize_board_identity(m.group(1))
                for flag in extra_flags
                for m in [re.search(r"-D\s*(ARDUINO_[A-Za-z0-9_]+)", str(flag), re.IGNORECASE)]
                if m
            }
            catalog.append({
                "id": manifest_path.stem,
                "name": str(data.get("name") or manifest_path.stem),
                "vendor": str(data.get("vendor") or ""),
                "platform": platform_id,
                "frameworks": {str(x).lower() for x in frameworks},
                "mcu": str(build.get("mcu") or "").lower().strip(),
                "variant": str(build.get("variant") or "").strip(),
                "hwids": hwids,
                "arduino_defines": defines,
            })
    return catalog


def _query_pio_board_catalog(pio: list[str], env: dict, installed_only: bool = False) -> list[dict]:
    """Ask PlatformIO for its board catalog. Used to infer platform IDs dynamically."""
    cmd = list(pio) + ["boards"]
    if installed_only:
        cmd.append("--installed")
    cmd.append("--json-output")
    try:
        result = subprocess.run(
            cmd, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if result.returncode != 0 or not result.stdout.strip():
            return []
        raw = json.loads(result.stdout)
    except Exception:
        return []
    if isinstance(raw, dict):
        for key in ("boards", "items", "results"):
            if isinstance(raw.get(key), list):
                raw = raw[key]
                break
    if not isinstance(raw, list):
        return []
    catalog: list[dict] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        board_id = row.get("id") or row.get("board") or row.get("board_id")
        platform = row.get("platform") or row.get("platform_name") or row.get("platform_id")
        if isinstance(platform, dict):
            platform = platform.get("name") or platform.get("id")
        if not board_id or not platform:
            continue
        catalog.append({
            "id": str(board_id),
            "name": str(row.get("name") or board_id),
            "vendor": str(row.get("vendor") or ""),
            "platform": str(platform),
            "frameworks": {"arduino"},
            "mcu": str(row.get("mcu") or row.get("build_mcu") or "").lower().strip(),
            "variant": str(row.get("variant") or "").strip(),
            "hwids": set(),
            "arduino_defines": set(),
        })
    return catalog


def _score_downloaded_board_match(record: dict, candidate: dict) -> tuple[float, list[str]]:
    frameworks = candidate.get("frameworks") or set()
    if frameworks and "arduino" not in frameworks:
        return -1.0, []
    rec_mcu = _normalize_board_identity(record.get("mcu"))
    pio_mcu = _normalize_board_identity(candidate.get("mcu"))
    if rec_mcu and pio_mcu and rec_mcu != pio_mcu:
        return -1.0, []
    score = 0.0
    reasons: list[str] = []
    rid = _normalize_board_identity(record.get("arduino_id"))
    rname = _normalize_board_identity(record.get("name"))
    rvariant = _normalize_board_identity(record.get("variant"))
    rbuild = _normalize_board_identity(record.get("build_board"))
    cid = _normalize_board_identity(candidate.get("id"))
    cname = _normalize_board_identity(candidate.get("name"))
    cvariant = _normalize_board_identity(candidate.get("variant"))
    if rec_mcu and pio_mcu:
        score += 45; reasons.append("mcu")
    if rid and cid and rid == cid:
        score += 170; reasons.append("id")
    if rvariant and cvariant and rvariant == cvariant:
        score += 190; reasons.append("variant")
    if rname and cname and rname == cname:
        score += 165; reasons.append("name")
    if record.get("hwids") and candidate.get("hwids") and record["hwids"] & candidate["hwids"]:
        score += 185; reasons.append("usb")
    if rbuild and rbuild in (candidate.get("arduino_defines") or set()):
        score += 135; reasons.append("arduino-define")
    elif rid and rid in (candidate.get("arduino_defines") or set()):
        score += 120; reasons.append("arduino-define")
    import difflib
    rw = _board_name_tokens(f"{record.get('name','')} {record.get('arduino_id','')}")
    cw = _board_name_tokens(f"{candidate.get('name','')} {candidate.get('id','')} {candidate.get('vendor','')}")
    if rw and cw:
        score += (len(rw & cw) / max(1, len(rw | cw))) * 70.0
    score += difflib.SequenceMatcher(
        None, str(record.get("name") or "").lower(), str(candidate.get("name") or "").lower(),
        autojunk=False,
    ).ratio() * 45.0
    return score, reasons


def _resolve_downloaded_board(record: dict, catalog: list[dict]) -> dict | None:
    ranked = []
    for candidate in catalog:
        score, reasons = _score_downloaded_board_match(record, candidate)
        if score >= 0:
            ranked.append((score, candidate, reasons))
    if not ranked:
        return None
    ranked.sort(key=lambda x: (-x[0], str(x[1].get("platform", "")), str(x[1].get("id", ""))))
    score, best, reasons = ranked[0]
    second = ranked[1][0] if len(ranked) > 1 else -999.0
    strong = any(r in reasons for r in ("id", "variant", "name", "usb", "arduino-define"))
    if score < (120.0 if strong else 105.0) or (not strong and score - second < 18.0):
        return None
    return {**best, "match_score": round(score, 2), "match_reasons": reasons}


def _fallback_platform_from_mcu(mcu: str) -> str:
    """Last-resort architecture fallback when PlatformIO catalog discovery is unavailable."""
    value = _normalize_board_identity(mcu)
    if value.startswith("esp32"):
        return "espressif32"
    if value.startswith("esp8266"):
        return "espressif8266"
    if value.startswith("atmega") or value.startswith("attiny"):
        return "atmelavr"
    if value.startswith("stm32"):
        return "ststm32"
    if value.startswith("rp2040") or value.startswith("rp2350"):
        return "raspberrypi"
    if value.startswith("samd") or value.startswith("sam"):
        return "atmelsam"
    if value.startswith("nrf"):
        return "nordicnrf52"
    return ""


def _scan_downloaded_platforms(pio: list[str] | None = None) -> set[str]:
    """Infer PlatformIO platforms from downloaded boards, primarily via PIO's own catalog."""
    records = _load_downloaded_board_records()
    if not records:
        return set()
    pio = pio or find_pio()
    env = os.environ.copy()
    env["PLATFORMIO_CORE_DIR"] = os.environ.get("PLATFORMIO_CORE_DIR") or _get_safe_platformio_core_dir(SCRIPT_DIR)
    catalog = _query_pio_board_catalog(pio, env, installed_only=False) if pio else []
    platforms: set[str] = set()
    source_counts: dict[str, dict[str, int]] = {}
    if catalog:
        for record in records:
            match = _resolve_downloaded_board(record, catalog)
            if match and match.get("platform"):
                bucket = source_counts.setdefault(record["source_file"], {})
                platform = str(match["platform"])
                bucket[platform] = bucket.get(platform, 0) + 1
        for counts in source_counts.values():
            if counts:
                platforms.add(max(counts.items(), key=lambda item: (item[1], item[0]))[0])
    if not platforms:
        for record in records:
            fallback = _fallback_platform_from_mcu(str(record.get("mcu") or ""))
            if fallback:
                platforms.add(fallback)
    return platforms


# Friendly label + rough one-time download size shown while installing.
_PLATFORM_INFO = {
    "espressif32":   ("ESP32 / ESP32-S3", "~180 MB"),
    "espressif8266": ("ESP8266",          "~60 MB"),
    "atmelavr":      ("Arduino UNO / AVR", "~30 MB"),
    "ststm32":       ("STM32",             "~120 MB"),
    "raspberrypi":   ("RP2040 / Pico",     "~80 MB"),
    "atmelsam":      ("Arduino SAMD/SAM",  "~90 MB"),
    "nordicnrf52":   ("nRF52 / nRF51",     "~70 MB"),
    "atmelmegaavr":  ("megaAVR",           "~30 MB"),
    "teensy":        ("Teensy",            "~100 MB"),
    "ch32v":         ("CH32V RISC-V",      "~50 MB"),
}

# Readiness is derived from successful environment builds and their actual package metadata.
_FULL_FAMILY_MARKER_SCHEMA = 5
_FULL_FAMILY_MARKER_DIR = ".mcu-family-complete"
_BOARD_TOOLCHAIN_MARKER_DIR = ".mcu-board-ready"
_BOARD_TOOLCHAIN_MARKER_SCHEMA = 2
_BOARD_TOOLCHAIN_PREPARE_LOCK = threading.RLock()
_PLATFORMIO_SETUP_ATTEMPTS = 3
_PLATFORMIO_SETUP_TIMEOUT_S = 300


def _platform_manifest_path(pio_core_dir: str, platform: str) -> Path | None:
    """Return the installed platform.json for this exact PlatformIO core_dir."""
    platforms_root = Path(pio_core_dir) / "platforms"
    if not platforms_root.is_dir():
        return None
    try:
        candidates = sorted(
            (
                p for p in platforms_root.iterdir()
                if p.is_dir()
                and (p.name.lower() == platform.lower() or p.name.lower().startswith(platform.lower() + "@"))
                and (p / "platform.json").is_file()
            ),
            key=lambda p: p.name.lower(),
        )
        return (candidates[-1] / "platform.json") if candidates else None
    except Exception:
        return None


def _installed_platform_version(pio_core_dir: str, platform: str) -> str:
    manifest = _platform_manifest_path(pio_core_dir, platform)
    if not manifest:
        return ""
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return str(data.get("version", "")).strip()
    except Exception:
        return ""


def _full_family_marker_path(pio_core_dir: str, platform: str) -> Path:
    return Path(pio_core_dir) / _FULL_FAMILY_MARKER_DIR / f"{platform}.json"


def _board_toolchain_marker_path(
    pio_core_dir: str, platform: str, board_id: str, framework: str = "arduino"
) -> Path:
    """Return the private readiness marker for one proven board environment."""
    identity = "\0".join((str(platform), str(board_id), str(framework)))
    key = hashlib.sha256(identity.encode("utf-8", errors="replace")).hexdigest()
    return Path(pio_core_dir) / _BOARD_TOOLCHAIN_MARKER_DIR / f"{key}.json"


def _installed_package_dir_names(pio_core_dir: str) -> list[str]:
    """Return stable package-folder names currently present in this core store."""
    packages_root = Path(pio_core_dir) / "packages"
    if not packages_root.is_dir():
        return []
    try:
        return sorted(p.name for p in packages_root.iterdir() if p.is_dir())
    except Exception:
        return []


def _declared_platform_package_names(pio_core_dir: str, platform: str) -> list[str]:
    """Read package names dynamically from the installed platform manifest."""
    manifest = _platform_manifest_path(pio_core_dir, platform)
    if not manifest:
        return []
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        packages = data.get("packages") or {}
        if isinstance(packages, dict):
            return sorted(str(name) for name in packages.keys() if str(name).strip())
    except Exception:
        pass
    return []


def _package_name_present(name: str, installed_names: set[str]) -> bool:
    wanted = str(name).lower().strip()
    if not wanted:
        return True
    for installed in installed_names:
        low = installed.lower()
        if low == wanted or low.startswith(wanted + "@"):
            return True
    return False


def _package_names_from_metadata(value, pio_core_dir: str) -> set[str]:
    """Extract package-directory names referenced by PlatformIO project metadata.

    ``pio project metadata --json-output`` reports compiler/toolchain locations and
    include paths for one environment.  Any path under this app's shared
    ``<core>/packages/<name>`` directory is therefore a package proven necessary
    by that successful representative build.
    """
    packages_root = (Path(pio_core_dir) / "packages")
    root_norm = str(packages_root).replace("\\", "/").rstrip("/") + "/"
    root_low = root_norm.lower()
    found: set[str] = set()

    def walk(node):
        if isinstance(node, dict):
            for child in node.values():
                walk(child)
        elif isinstance(node, (list, tuple, set)):
            for child in node:
                walk(child)
        elif isinstance(node, str):
            normalized = node.replace("\\", "/")
            low = normalized.lower()
            start = 0
            while True:
                idx = low.find(root_low, start)
                if idx < 0:
                    break
                tail = normalized[idx + len(root_norm):]
                package_name = tail.split("/", 1)[0].strip()
                if package_name:
                    found.add(package_name)
                start = idx + len(root_norm)

    walk(value)
    installed = set(_installed_package_dir_names(pio_core_dir))
    return {name for name in found if _package_name_present(name, installed)}


def _collect_env_package_requirements(
    pio: list[str], dummy_dir: Path, env_name: str, env: dict, pio_core_dir: str
) -> set[str]:
    """Return shared tool/framework packages actually required by one dummy env.

    Primary source is PlatformIO's environment-specific project metadata.  A
    text ``pio pkg list -e`` fallback is retained for older 6.x builds where a
    metadata field may omit one auxiliary package.  Only names that really exist
    in the configured shared package store are retained.
    """
    required: set[str] = set()
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        result = subprocess.run(
            list(pio) + ["project", "metadata", "-e", env_name, "--json-output"],
            cwd=str(dummy_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            creationflags=flags,
        )
        if result.returncode == 0 and result.stdout.strip():
            required.update(_package_names_from_metadata(json.loads(result.stdout), pio_core_dir))
    except Exception:
        pass

    # Environment-scoped package listing includes the development platform's
    # framework/toolchain dependencies.  Parse only package names that also
    # exist as directories in this app's shared packages store.
    try:
        result = subprocess.run(
            list(pio) + ["pkg", "list", "-e", env_name],
            cwd=str(dummy_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            creationflags=flags,
        )
        installed_names = _installed_package_dir_names(pio_core_dir)
        installed_low = {name.lower(): name for name in installed_names}
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                # Typical tree row: ``├── toolchain-xtensa-esp32s3 @ 8.4...``
                match = re.search(
                    r"(?:[A-Za-z0-9_.-]+/)?([A-Za-z0-9_.-]+)\s+@\s*[^\s]+",
                    line,
                )
                if not match:
                    continue
                wanted = match.group(1).lower()
                for low_name, actual_name in installed_low.items():
                    if low_name == wanted or low_name.startswith(wanted + "@"): 
                        required.add(actual_name)
                        break
    except Exception:
        pass

    return required


def _discover_first_use_coverage(
    pio_core_dir: str, platform: str
) -> tuple[list[str], list[str], int, int, list[str]]:
    """Resolve downloaded boards and choose one real board per toolchain/MCU family.

    Hundreds of board models can share the same framework and compiler. Compiling
    all 400+ ESP32 entries would waste many minutes without installing anything
    extra.  Instead, resolve every downloaded board to its canonical PlatformIO
    manifest, then tiny-build one board for each distinct MCU/toolchain family.
    """
    catalog = _load_installed_pio_board_catalog(pio_core_dir, platform)
    if not catalog:
        return [], [], 0, 0, []
    arduino_catalog = [
        row for row in catalog
        if "arduino" in (row.get("frameworks") or set())
    ]
    records = _load_downloaded_board_records()
    resolved: list[tuple[dict, dict]] = []
    source_hits: dict[str, int] = {}
    for record in records:
        match = _resolve_downloaded_board(record, arduino_catalog)
        if match:
            resolved.append((record, match))
            source_hits[record["source_file"]] = source_hits.get(record["source_file"], 0) + 1

    relevant_sources = set(source_hits)
    relevant_records = [r for r in records if r["source_file"] in relevant_sources]
    unresolved_names = []
    resolved_keys = {(r["source_file"], r["arduino_id"]) for r, _ in resolved}
    for record in relevant_records:
        if (record["source_file"], record["arduino_id"]) not in resolved_keys:
            unresolved_names.append(str(record.get("name") or record.get("arduino_id")))

    groups: dict[str, tuple[float, str]] = {}
    for _record, match in resolved:
        mcu = _normalize_board_identity(match.get("mcu") or match.get("id")) or "generic"
        board_id = str(match.get("id") or "")
        score = float(match.get("match_score") or 0.0)
        previous = groups.get(mcu)
        # Prefer the strongest downloaded-board match, then shorter canonical ID.
        if previous is None or score > previous[0] or (score == previous[0] and len(board_id) < len(previous[1])):
            groups[mcu] = (score, board_id)

    if not groups:
        # No downloaded board matched (for example a custom/new core). Still
        # dynamically cover each Arduino MCU family exposed by the installed PIO platform.
        if platform.lower() in ("atmelavr", "atmelmegaavr"):
            # Collapse AVR platform fallback to canonical Arduino AVR boards
            canonical_avr = ["uno", "megaatmega2560", "leonardo", "nanoatmega328", "uno_wifi_rev2", "nona4809"]
            catalog_by_id = {str(row.get("id")): row for row in arduino_catalog if row.get("id")}
            for canon_id in canonical_avr:
                row = catalog_by_id.get(canon_id)
                if row:
                    mcu = _normalize_board_identity(row.get("mcu") or canon_id) or "generic"
                    previous = groups.get(mcu)
                    if previous is None or len(canon_id) < len(previous[1]):
                        groups[mcu] = (0.0, canon_id)
            if not groups:
                for row in arduino_catalog:
                    mcu = _normalize_board_identity(row.get("mcu") or row.get("id")) or "generic"
                    board_id = str(row.get("id") or "")
                    if not board_id:
                        continue
                    previous = groups.get(mcu)
                    if previous is None or len(board_id) < len(previous[1]):
                        groups[mcu] = (0.0, board_id)
        else:
            for row in arduino_catalog:
                mcu = _normalize_board_identity(row.get("mcu") or row.get("id")) or "generic"
                board_id = str(row.get("id") or "")
                if not board_id:
                    continue
                previous = groups.get(mcu)
                if previous is None or len(board_id) < len(previous[1]):
                    groups[mcu] = (0.0, board_id)

    coverage_keys = sorted(groups.keys())
    boards = [groups[key][1] for key in coverage_keys]
    return boards, coverage_keys, len(resolved), len(relevant_records), unresolved_names


def _discover_first_use_boards(pio_core_dir: str, platform: str) -> list[str]:
    return _discover_first_use_coverage(pio_core_dir, platform)[0]


def _current_platform_coverage_keys(pio_core_dir: str, platform: str) -> list[str]:
    return _discover_first_use_coverage(pio_core_dir, platform)[1]


def _full_family_marker_valid(pio_core_dir: str, platform: str) -> bool:
    """Validate a successful, environment-specific first-use prewarm marker."""
    marker = _full_family_marker_path(pio_core_dir, platform)
    if not marker.is_file():
        return False
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if int(data.get("schema", 0)) != _FULL_FAMILY_MARKER_SCHEMA:
            return False
        if str(data.get("platform", "")).lower() != platform.lower():
            return False

        current_version = _installed_platform_version(pio_core_dir, platform)
        if not current_version or current_version != str(data.get("platform_version", "")).strip():
            return False

        prewarm_boards = [str(x) for x in (data.get("prewarm_boards") or []) if str(x).strip()]
        if not prewarm_boards:
            return False
        stored_coverage = sorted(str(x) for x in (data.get("coverage_keys") or []) if str(x).strip())
        current_coverage = _current_platform_coverage_keys(pio_core_dir, platform)
        if current_coverage and stored_coverage != sorted(current_coverage):
            return False

        installed = set(_installed_package_dir_names(pio_core_dir))
        if not installed:
            return False

        required = [str(x) for x in (data.get("required_packages") or []) if str(x).strip()]
        if required:
            return all(_package_name_present(name, installed) for name in required)

        # Conservative fallback only if metadata extraction produced nothing.
        snapshot = [str(x) for x in (data.get("package_dirs") or []) if str(x).strip()]
        return bool(snapshot and set(snapshot).issubset(installed))
    except Exception:
        return False


def _write_full_family_marker(
    pio_core_dir: str, platform: str, prewarm_boards: list[str],
    required_packages: set[str] | list[str],
    board_requirements: dict[str, list[str]] | None = None,
    coverage_keys: list[str] | None = None,
) -> None:
    """Record exact package folders proven usable by explicit first-use builds."""
    marker = _full_family_marker_path(pio_core_dir, platform)
    marker.parent.mkdir(parents=True, exist_ok=True)

    package_dirs = _installed_package_dir_names(pio_core_dir)
    if not package_dirs:
        raise RuntimeError("PlatformIO package store is empty after first-use prewarm")

    installed = set(package_dirs)
    required = sorted({
        str(name) for name in required_packages
        if str(name).strip() and _package_name_present(str(name), installed)
    }, key=str.lower)

    payload = {
        "schema": _FULL_FAMILY_MARKER_SCHEMA,
        "platform": platform,
        "platform_version": _installed_platform_version(pio_core_dir, platform),
        "install_mode": "dynamic-catalog-one-dummy-build-per-toolchain-family",
        "coverage_keys": sorted(coverage_keys or []),
        "prewarm_boards": list(prewarm_boards),
        "required_packages": required,
        "board_requirements": board_requirements or {},
    }
    if not required:
        payload["package_dirs"] = package_dirs
    marker.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _is_tool_package_dir_present(packages_root: Path, tool_name: str) -> bool:
    """Check if tool_name or tool_name@* directory exists with package.json or .piopm."""
    if not packages_root.is_dir():
        return False
    wanted = tool_name.lower().strip()
    try:
        for entry in packages_root.iterdir():
            if not entry.is_dir():
                continue
            name_low = entry.name.lower()
            if name_low == wanted or name_low.startswith(wanted + "@"):
                if (entry / "package.json").is_file() or (entry / ".piopm").is_file():
                    return True
    except Exception:
        pass
    return False


def _platform_already_installed(pio_core_dir: str, platform: str) -> bool:
    """Verify a PlatformIO platform inside THIS app's configured core directory.

    Standalone Board Browser folders under Documents/Boards are intentionally not
    treated as PlatformIO installations.  Likewise, another global ~/.platformio
    cache must not make bootstrap skip packages that the main app cannot see when
    PLATFORMIO_CORE_DIR points somewhere else.
    """
    if not pio_core_dir:
        pio_core_dir = os.environ.get("PLATFORMIO_CORE_DIR") or str(SCRIPT_DIR / "env" / ".platformio")

    target_core = Path(pio_core_dir)
    platforms_root = target_core / "platforms"
    packages_root = target_core / "packages"

    platform_found = False
    if platforms_root.is_dir():
        try:
            for p_dir in platforms_root.iterdir():
                name = p_dir.name.lower()
                if (
                    p_dir.is_dir()
                    and (name == platform.lower() or name.startswith(f"{platform.lower()}@"))
                    and (p_dir / "platform.json").exists()
                ):
                    platform_found = True
                    break
        except Exception:
            pass

    if not platform_found:
        return False

    if not packages_root.is_dir() or not _installed_package_dir_names(pio_core_dir):
        return False

    # SCons is mandatory for PlatformIO compiles across all platforms
    scons_manifest = target_core / "packages" / "tool-scons" / "package.json"
    scons_piopm = target_core / "packages" / "tool-scons" / ".piopm"
    if not scons_manifest.is_file() or not scons_piopm.is_file():
        return False

    # Upload tools (e.g. tool-avrdude for AVR) must be present so uploads never pause to download tools
    if platform in ("atmelavr", "atmelmegaavr"):
        if not _is_tool_package_dir_present(target_core / "packages", "tool-avrdude"):
            return False

    # Readiness is certified by a successful tiny first-use PlatformIO build
    # and a version-bound package snapshot marker. Optional platform.json
    # packages are deliberately not treated as mandatory.
    return _full_family_marker_valid(pio_core_dir, platform)


def board_toolchain_ready(
    pio_core_dir: str, platform: str, board_id: str, framework: str = "arduino"
) -> bool:
    """Check board/framework package readiness (Arduino includes a build probe).

    The full-family bootstrap marker is accepted first. Bootstrap-specific
    preparation additionally records a board-specific marker so a newly added
    board/platform can be prepared without pretending that one board build
    covered every variant in the platform.
    """
    if not platform or not board_id:
        return False
    scons_manifest = Path(pio_core_dir) / "packages" / "tool-scons" / "package.json"
    scons_piopm = Path(pio_core_dir) / "packages" / "tool-scons" / ".piopm"
    if not scons_manifest.is_file() or not scons_piopm.is_file():
        return False
    if platform in ("atmelavr", "atmelmegaavr"):
        if not _is_tool_package_dir_present(Path(pio_core_dir) / "packages", "tool-avrdude"):
            return False
    marker = _board_toolchain_marker_path(pio_core_dir, platform, board_id, framework)
    if marker.is_file():
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            if int(data.get("schema", 0)) != _BOARD_TOOLCHAIN_MARKER_SCHEMA:
                return False
            if str(data.get("platform", "")).lower() != str(platform).lower():
                return False
            if str(data.get("board", "")) != str(board_id):
                return False
            if str(data.get("framework", "arduino")).lower() != str(framework).lower():
                return False
            current_version = _installed_platform_version(pio_core_dir, platform)
            if not current_version or current_version != str(data.get("platform_version", "")):
                return False
            installed = set(_installed_package_dir_names(pio_core_dir))
            snapshot = {str(x) for x in (data.get("package_dirs") or []) if str(x).strip()}
            return bool(snapshot and snapshot.issubset(installed))
        except Exception:
            return False

    # If the full platform family has been certified and installed by bootstrap,
    # all toolchain packages for this platform are ready.
    try:
        if framework.lower() == "arduino" and _platform_already_installed(pio_core_dir, platform):
            return True
    except Exception:
        pass
    return False


def _write_board_toolchain_marker(
    pio_core_dir: str, platform: str, board_id: str, framework: str = "arduino"
) -> None:
    """Persist the successful result of one board-specific prewarm build."""
    marker = _board_toolchain_marker_path(pio_core_dir, platform, board_id, framework)
    marker.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": _BOARD_TOOLCHAIN_MARKER_SCHEMA,
        "platform": str(platform),
        "platform_version": _installed_platform_version(pio_core_dir, platform),
        "board": str(board_id),
        "framework": str(framework or "arduino"),
        "install_mode": "main-app-board-specific-dummy-build",
        "package_dirs": _installed_package_dir_names(pio_core_dir),
    }
    temporary = marker.with_name(marker.name + f".tmp-{os.getpid()}-{threading.get_ident()}")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.replace(temporary, marker)
    finally:
        temporary.unlink(missing_ok=True)


# Cache for PlatformIO CLI query results (avoid repeated subprocess calls)
_PIO_PLATFORM_LIST_CACHE: dict[str, bool] = {}


def _platform_installed_via_pio_cli(pio_core_dir: str, platform: str) -> bool:
    """Fallback: ask PlatformIO directly if platform is installed.
    Results are cached to avoid repeated subprocess calls."""
    cache_key = f"{pio_core_dir}:{platform}"
    if cache_key in _PIO_PLATFORM_LIST_CACHE:
        return _PIO_PLATFORM_LIST_CACHE[cache_key]
    
    pio = find_pio()
    if not pio:
        _PIO_PLATFORM_LIST_CACHE[cache_key] = False
        return False
    
    try:
        # Set the core dir so pio looks in the right place
        env = os.environ.copy()
        env["PLATFORMIO_CORE_DIR"] = pio_core_dir
        cmd = list(pio) + ["platform", "list", "--json-output"]
        result = subprocess.run(
            cmd,
            capture_output=True, text=True, timeout=15,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if result.returncode == 0:
            import json
            data = json.loads(result.stdout)
            # data is a list of platform dicts with 'name' field
            installed = any(p.get("name") == platform for p in data if isinstance(p, dict))
            _PIO_PLATFORM_LIST_CACHE[cache_key] = installed
            return installed
    except Exception:
        pass
    
    _PIO_PLATFORM_LIST_CACHE[cache_key] = False
    return False


def _platformio_manager_item(raw_line: str) -> tuple[str, str]:
    """Return (kind, item) for a PlatformIO Tool/Platform Manager line."""
    stripped = str(raw_line or "").strip()
    low = stripped.lower()
    if "tool manager:" in low:
        kind = "Toolchain/Tool"
        body = re.sub(r"^Tool Manager:\s*", "", stripped, flags=re.IGNORECASE)
    elif "platform manager:" in low:
        kind = "Platform/Framework"
        body = re.sub(r"^Platform Manager:\s*", "", stripped, flags=re.IGNORECASE)
    else:
        return "Package", stripped

    body = re.sub(
        r"^(?:Installing|Downloading|Unpacking|Removing)\s+",
        "", body, flags=re.IGNORECASE,
    ).strip()
    body = re.split(r"\s+has been installed!?$", body, flags=re.IGNORECASE)[0].strip()
    return kind, body or "PlatformIO package"


def _platformio_output_segments(raw_line: str) -> list[str]:
    """Split one PlatformIO stdout read into the visual updates it contained.

    PlatformIO progress bars commonly redraw with ``\\r`` rather than emitting a
    fresh newline for every percentage.  Treating the entire read as one line can
    leave the first visible percentage (10%, 40%, etc.) in the log even though the
    same output chunk later reached 100%.  Strip ANSI control codes and preserve
    each carriage-return update separately so the GUI mirrors PlatformIO's real
    current state.
    """
    text = str(raw_line or "")
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    return [part.strip() for part in re.split(r"[\r\n]+", text) if part.strip()]


def _platformio_live_bar(label: str, phase: str, item: str, pct: int | None) -> str:
    """Render one replace-in-place package progress row using the bootstrap style."""
    safe_item = item or "PlatformIO package"
    if pct is None:
        return f"  {label}: {phase} — {safe_item}"
    pct = max(0, min(100, int(pct)))
    width = 50
    filled = int(round(width * pct / 100.0))
    bar = "▰" * filled + "▱" * (width - filled)
    return f"  {label}: {phase} — {safe_item}\n  {bar}  {pct:3d}%"


def _stream_platformio_setup(
    cmd: list[str],
    env: dict,
    *,
    cwd: Path | None = None,
    label: str = "PlatformIO",
    stage: str = "Preparing packages",
    progress_start: float = 0.0,
    progress_end: float = 100.0,
    timeout: int = 1200,
    on_download_start=None,
    on_line=None,
    on_status=None,
    on_progress=None,
    cancel_requested=None,
    on_process=None,
) -> bool:
    """Run one PlatformIO command with phase-accurate logging and a real timeout.

    PlatformIO occasionally spends a long time inside Package Manager before it
    emits another newline. Reading ``stdout.readline()`` in the setup thread made
    the old timeout ineffective because the reader itself could block forever.
    A background reader + queue keeps the setup UI responsive and lets the
    absolute command timeout work even while PlatformIO is silent.
    """
    current_item = ""
    current_kind = "Package"
    active_phase: str | None = None
    active_phase_item = ""
    active_phase_kind = "Package"
    active_pct: int | None = None
    announced_installs: set[str] = set()
    announced_done: set[str] = set()
    tail: list[str] = []
    coarse_progress = float(progress_start)

    def _set_coarse_progress(target: float):
        nonlocal coarse_progress
        target = max(float(progress_start), min(float(progress_end), float(target)))
        if target <= coarse_progress:
            return
        coarse_progress = target
        if _gui:
            _gui.set_progress_percent(coarse_progress)
        if callable(on_progress):
            try:
                on_progress(coarse_progress)
            except Exception:
                pass

    def _start_phase(phase: str, item: str, kind: str, pct: int | None):
        nonlocal active_phase, active_phase_item, active_phase_kind, active_pct
        if active_phase and (phase != active_phase or item != active_phase_item):
            _finish_phase(inferred=True)
        active_phase = phase
        active_phase_item = item or current_item or "PlatformIO package"
        active_phase_kind = kind or current_kind
        active_pct = None if pct is None else max(0, min(100, int(pct)))
        status(f"{label}: {phase} {active_phase_kind} - {active_phase_item}")
        if callable(on_status):
            try:
                on_status(
                    f"{label}: {phase} {active_phase_item}"
                    + (f"... {active_pct}%" if active_pct is not None else "...")
                )
            except Exception:
                pass
        if _gui:
            _gui.set_status(
                f"{label}: {phase} {active_phase_item}"
                + (f"... {active_pct}%" if active_pct is not None else "...")
            )
            _gui.update_platformio_progress_block(
                _platformio_live_bar(label, phase, active_phase_item, active_pct)
            )

    def _update_phase(pct: int | None):
        nonlocal active_pct
        if active_phase is None:
            return
        if pct is not None:
            active_pct = max(0, min(100, int(pct)))
        if callable(on_status):
            try:
                on_status(
                    f"{label}: {active_phase} {active_phase_item}"
                    + (f"... {active_pct}%" if active_pct is not None else "...")
                )
            except Exception:
                pass
        if _gui:
            _gui.set_status(
                f"{label}: {active_phase} {active_phase_item}"
                + (f"... {active_pct}%" if active_pct is not None else "...")
            )
            _gui.update_platformio_progress_block(
                _platformio_live_bar(label, active_phase, active_phase_item, active_pct)
            )

    def _finish_phase(*, inferred: bool = False):
        nonlocal active_phase, active_phase_item, active_phase_kind, active_pct
        if active_phase is None:
            return
        final_pct = 100 if inferred or active_pct == 100 else active_pct
        if final_pct == 100:
            past = "Downloaded" if active_phase == "Downloading" else "Unpacked"
            if _gui:
                _gui.update_platformio_progress_block(
                    _platformio_live_bar(label, active_phase, active_phase_item, 100)
                )
                _gui.clear_platformio_progress_block()
                _gui.set_status(f"{label}: {past} {active_phase_item} - 100%")
        elif _gui:
            _gui.clear_platformio_progress_block()
        active_phase = None
        active_phase_item = ""
        active_phase_kind = "Package"
        active_pct = None

    def _record_line(stripped: str):
        nonlocal current_item, current_kind
        tail.append(stripped)
        if len(tail) > 120:
            del tail[:30]
        if callable(on_line):
            try:
                on_line(stripped)
            except Exception:
                pass
        low = stripped.lower()

        if "tool manager:" in low or "platform manager:" in low:
            kind, item = _platformio_manager_item(stripped)
            if "installing" in low:
                if active_phase and item != active_phase_item:
                    _finish_phase(inferred=True)
                current_item, current_kind = item, kind
                key = f"{kind}:{item}"
                if key not in announced_installs:
                    announced_installs.add(key)
                    if _gui:
                        _gui.set_status(f"{label}: Checking {item}...")
                span = max(0.0, float(progress_end) - float(progress_start))
                _set_coarse_progress(
                    min(progress_end - 1, coarse_progress + max(0.5, span * 0.015))
                )
            elif "has been installed" in low or ("installed" in low and "installing" not in low):
                current_item, current_kind = item, kind
                if active_phase:
                    _finish_phase(inferred=True)
                key = f"{kind}:{item}"
                if key not in announced_done:
                    announced_done.add(key)
                    ok(f"{label}: Installed {kind} - {item}")
                    if _gui:
                        _gui.set_status(f"{label}: Installed {item}")
                span = max(0.0, float(progress_end) - float(progress_start))
                _set_coarse_progress(
                    min(progress_end - 0.5, coarse_progress + max(1.0, span * 0.03))
                )
            return

        if "downloading" in low or "unpacking" in low:
            if callable(on_download_start):
                try:
                    on_download_start()
                except Exception:
                    pass
            phase = "Downloading" if "downloading" in low else "Unpacking"
            item = current_item or "PlatformIO package"
            kind = current_kind
            pcts = re.findall(r"(\d+(?:\.\d+)?)%", stripped)
            pct = int(float(pcts[-1])) if pcts else None
            if active_phase != phase or active_phase_item != item:
                _start_phase(phase, item, kind, pct)
            else:
                _update_phase(pct)
            if pct is not None and pct >= 100:
                _finish_phase(inferred=False)

    def _write_failure_log(note: str = ""):
        try:
            log_dir = SCRIPT_DIR / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            body = "COMMAND: " + " ".join(map(str, cmd)) + "\n"
            if note:
                body += note.rstrip() + "\n"
            body += "\n" + "\n".join(tail) + "\n"
            (log_dir / "bootstrap_platformio.log").write_text(
                body, encoding="utf-8", errors="replace"
            )
        except Exception:
            pass

    def _notify_process(value):
        if callable(on_process):
            try:
                on_process(value)
            except Exception:
                pass

    def _terminate_tree(proc):
        if not proc or proc.poll() is not None:
            return
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                proc.kill()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    if _gui:
        _gui.set_progress_percent(progress_start)
        _gui.set_status(f"{label}: {stage}")
    if callable(on_progress):
        try:
            on_progress(progress_start)
        except Exception:
            pass
    if callable(on_status):
        try:
            on_status(f"{label}: {stage}")
        except Exception:
            pass

    proc = None
    try:
        if env is None:
            env = dict(os.environ)
        else:
            env = dict(env)
        env.setdefault("PLATFORMIO_NO_ANSI", "true")
        env.setdefault("PLATFORMIO_DISABLE_COLOR", "true")
        env.setdefault("PLATFORMIO_DISABLE_PROMPTS", "1")

        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=(subprocess.CREATE_NO_WINDOW | 0x00004000) if sys.platform == "win32" else 0,
        )
        _notify_process(proc)

        line_queue: queue.Queue = queue.Queue()
        reader_done = [False]
        started_at = time.monotonic()
        last_output_at = [started_at]
        last_heartbeat_at = started_at

        def _reader():
            try:
                if proc.stdout:
                    buffer: list[str] = []
                    while True:
                        ch = proc.stdout.read(1)
                        if not ch:
                            if buffer:
                                line_queue.put("".join(buffer))
                            break
                        last_output_at[0] = time.monotonic()
                        if ch in ("\r", "\n"):
                            if buffer:
                                line_queue.put("".join(buffer))
                                buffer.clear()
                        else:
                            buffer.append(ch)
                            if len(buffer) >= 512:
                                line_queue.put("".join(buffer))
                                buffer.clear()
            except Exception:
                pass
            finally:
                reader_done[0] = True
                line_queue.put(None)

        threading.Thread(
            target=_reader,
            daemon=True,
            name=f"Bootstrap-PIO-{label}",
        ).start()

        exit_detected_at: float | None = None

        while True:
            now = time.monotonic()
            if callable(cancel_requested):
                try:
                    if cancel_requested():
                        _terminate_tree(proc)
                        _write_failure_log("CANCELLED by caller")
                        if _gui:
                            _gui.clear_platformio_progress_block()
                        if callable(on_status):
                            try:
                                on_status(f"{label}: cancelled")
                            except Exception:
                                pass
                        _notify_process(None)
                        return False
                except Exception:
                    pass
            if now - started_at > max(1, int(timeout)):
                _terminate_tree(proc)
                raise subprocess.TimeoutExpired(cmd, timeout)

            if proc.poll() is not None:
                if exit_detected_at is None:
                    exit_detected_at = now

            try:
                raw = line_queue.get(timeout=0.2)
            except queue.Empty:
                if proc.poll() is not None:
                    if reader_done[0] or (exit_detected_at is not None and now - exit_detected_at >= 3.0):
                        break
                    continue

                # 600s (10 min) silence threshold to accommodate slow HDDs, eMMC, and background antivirus scans on low-end hardware
                if now - last_output_at[0] >= 600.0 and proc.poll() is None:
                    _terminate_tree(proc)
                    raise RuntimeError(
                        f"PlatformIO produced no output for {int(now - last_output_at[0])}s while processing "
                        f"{current_item or stage}"
                    )
                # A silent Package Manager check is not necessarily frozen. Keep
                # the UI explicit while still enforcing the absolute timeout.
                if (
                    current_item and active_phase is None
                    and now - last_output_at[0] >= 3.0
                    and now - last_heartbeat_at >= 1.0
                ):
                    last_heartbeat_at = now
                    msg = (
                        f"{label}: checking {current_item}... "
                        f"{int(now - last_output_at[0])}s since last PlatformIO output"
                    )
                    if _gui:
                        _gui.set_status(msg)
                    if callable(on_status):
                        try:
                            on_status(msg)
                        except Exception:
                            pass
                if reader_done[0] and proc.poll() is not None:
                    break
                continue

            if raw is None:
                if reader_done[0] or proc.poll() is not None:
                    break
                continue

            last_output_at[0] = time.monotonic()
            last_heartbeat_at = last_output_at[0]
            for stripped in _platformio_output_segments(raw):
                _record_line(stripped)

            if proc.poll() is not None:
                if exit_detected_at is None:
                    exit_detected_at = time.monotonic()
                if reader_done[0] and line_queue.empty():
                    break
                if time.monotonic() - exit_detected_at >= 3.0 and line_queue.empty():
                    break

        try:
            if proc.stdout and not proc.stdout.closed:
                proc.stdout.close()
        except Exception:
            pass

        rc = proc.wait(timeout=15)
        _notify_process(None)
        if active_phase:
            _finish_phase(inferred=(rc == 0))

        if rc == 0:
            if _gui:
                _gui.clear_platformio_progress_block()
            _set_coarse_progress(progress_end)
            return True

        if _gui:
            _gui.clear_platformio_progress_block()
        _write_failure_log(f"EXIT CODE: {rc}")
        warn(f"{label}: {stage} failed (exit {rc}); details saved to logs/bootstrap_platformio.log")
        return False
    except subprocess.TimeoutExpired:
        _terminate_tree(proc)
        _notify_process(None)
        if _gui:
            _gui.clear_platformio_progress_block()
        _write_failure_log(f"TIMEOUT: {timeout}s")
        warn(
            f"{label}: {stage} timed out after {timeout}s; "
            "details saved to logs/bootstrap_platformio.log"
        )
        return False
    except Exception as exc:
        _terminate_tree(proc)
        _notify_process(None)
        if _gui:
            _gui.clear_platformio_progress_block()
        _write_failure_log(f"EXCEPTION: {exc}")
        warn(f"{label}: {stage} failed: {exc}")
        return False


def _prewarm_pio_platform(
    pio: list[str], platform: str, env: dict, label: str | None = None,
    on_download_start=None,
) -> tuple[bool, list[str], set[str], dict[str, list[str]], list[str]]:
    """Run one tiny real Compile per dynamically discovered toolchain family."""
    display = label or _PLATFORM_INFO.get(platform, (platform, ""))[0]
    pio_core_dir = env.get("PLATFORMIO_CORE_DIR") or os.environ.get("PLATFORMIO_CORE_DIR", "")
    dummy_dir = SCRIPT_DIR / f".pio_bootstrap_first_use_{platform}"
    required_packages: set[str] = set()
    board_requirements: dict[str, list[str]] = {}

    try:
        if dummy_dir.exists():
            shutil.rmtree(str(dummy_dir), ignore_errors=True)
        dummy_dir.mkdir(parents=True, exist_ok=True)
        hide_hidden_attribute(dummy_dir)

        boards, coverage_keys, resolved_count, relevant_total, unresolved = _discover_first_use_coverage(
            pio_core_dir, platform
        )
        if not boards:
            warn(f"{display}: no Arduino-compatible PlatformIO board manifests were found for first-use preparation.")
            return False, [], set(), {}, []

        env_rows: list[tuple[str, str]] = []
        ini_parts: list[str] = []
        for idx, board_id in enumerate(boards, 1):
            safe_env = re.sub(r"[^A-Za-z0-9_]+", "_", board_id).strip("_") or f"board_{idx}"
            env_name = f"prewarm_{safe_env}"
            env_rows.append((env_name, board_id))
            ini_parts.append(
                f"[env:{env_name}]\nplatform = {platform}\nboard = {board_id}\nframework = arduino\n"
            )
        (dummy_dir / "platformio.ini").write_text("\n".join(ini_parts), encoding="utf-8")
        src_dir = dummy_dir / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "main.cpp").write_text(
            "#include <Arduino.h>\nvoid setup(){}\nvoid loop(){}\n", encoding="utf-8"
        )

        status(
            f"{display}: Validating toolchain coverage across {len(coverage_keys)} MCU families "
            f"({', '.join(coverage_keys)})..."
        )

        total = max(1, len(env_rows))
        overall_start, overall_end = 35.0, 96.0
        total_span = overall_end - overall_start
        failures: list[str] = []
        for index, (env_name, board_id) in enumerate(env_rows, 1):
            board_start = overall_start + total_span * ((index - 1) / total)
            board_end = overall_start + total_span * (index / total)
            if _gui:
                _gui.set_status(f"{display}: Validating {board_id} ({index}/{total})...")
            build_ok = _stream_platformio_setup(
                list(pio) + ["run", "-e", env_name],
                env,
                cwd=dummy_dir,
                label=display,
                stage=f"First-use compile validation for {board_id}",
                progress_start=board_start,
                progress_end=board_end,
                timeout=120,
                on_download_start=on_download_start,
            )
            if not build_ok:
                failures.append(board_id)
                warn(f"{display}: {board_id} prewarm failed; continuing with remaining families.")
                continue

            env_required = _collect_env_package_requirements(
                pio, dummy_dir, env_name, env, pio_core_dir
            )
            required_packages.update(env_required)
            board_requirements[board_id] = sorted(env_required, key=str.lower)

        if failures:
            warn(f"{display}: first-use preparation incomplete for: {', '.join(failures)}")
            return False, boards, required_packages, board_requirements, coverage_keys

        ok(f"{display}: Verified toolchain coverage across all {len(env_rows)} MCU families.")

        if unresolved:
            examples = ", ".join(unresolved[:5])
            suffix = "..." if len(unresolved) > 5 else ""
            warn(
                f"{display}: {len(unresolved)} downloaded board definition(s) ({examples}{suffix}) "
                "are pending catalog updates and will become usable automatically when published."
            )

        return True, boards, required_packages, board_requirements, coverage_keys
    finally:
        try:
            if dummy_dir.exists():
                shutil.rmtree(str(dummy_dir), ignore_errors=True)
        except Exception:
            pass


def _check_and_extract_pio_zip_bundle(pio_core_dir: Path) -> bool:
    """Check if a pre-built platformio_esp32_bundle.zip or pio_bundle.zip exists in candidate paths.
    If found, extracts directly into pio_core_dir in ~5s with a live progress bar."""
    candidates = [
        SCRIPT_DIR / "platformio_esp32_bundle.zip",
        SCRIPT_DIR / "pio_bundle.zip",
        SCRIPT_DIR / "src" / "platformio_esp32_bundle.zip",
        _get_board_download_dir() / "platformio_esp32_bundle.zip",
    ]

    zip_file = None
    for c in candidates:
        if c.is_file():
            zip_file = c
            break

    if not zip_file:
        return False

    try:
        import zipfile
        status(f"Found pre-packaged ZIP bundle: {zip_file.name}")
        status("Extracting pre-built PlatformIO core & toolchains into env/.platformio...")
        pio_core_dir.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(zip_file, 'r') as z:
            members = z.infolist()
            total = len(members)
            for idx, member in enumerate(members, 1):
                z.extract(member, pio_core_dir)
                if idx % 100 == 0 or idx == total:
                    pct = int(idx * 100 / total)
                    if _gui:
                        _gui.set_progress_percent(pct)
                    status(f"  Extracting toolchain packages… {pct}%")

        ok("Pre-packaged PlatformIO core & toolchains extracted successfully!")
        return True
    except Exception as e:
        warn(f"Failed to extract ZIP bundle {zip_file.name}: {e}")
        return False



def _log_platformio_first_install_warning(label: str, size_hint: str) -> None:
    """Show the interruption warning only when this platform is actually missing."""
    msg = f"{label}: Downloading core framework & toolchains ({size_hint}). Please do NOT interrupt setup."
    if _gui:
        _gui.log_warn(msg)
    else:
        warn(msg)


_PLATFORM_UPLOAD_PACKAGES: dict[str, list[tuple[str, str]]] = {
    "atmelavr": [("tool-avrdude", "platformio/tool-avrdude@~1.60300.0")],
    "atmelmegaavr": [("tool-avrdude", "platformio/tool-avrdude@~1.60300.0")],
    "espressif32": [("tool-esptoolpy", "platformio/tool-esptoolpy@~2.41100.0")],
    "espressif8266": [("tool-esptoolpy", "platformio/tool-esptoolpy@~1.30000.0")],
}


def _get_platform_upload_specs(pio_core_dir: str, platform: str) -> list[tuple[str, str]]:
    """Return list of (pkg_name, install_spec) for upload tools required by platform."""
    specs: list[tuple[str, str]] = []
    seen: set[str] = set()
    manifest = _platform_manifest_path(pio_core_dir, platform)
    if manifest and manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            packages = data.get("packages", {})
            if isinstance(packages, dict):
                for pkg_name, pkg_meta in packages.items():
                    if isinstance(pkg_meta, dict) and pkg_meta.get("type") == "uploader":
                        # For AVR platforms, tool-avrdude is the primary serial uploader; skip alternate uploaders like micronucleus
                        if platform in ("atmelavr", "atmelmegaavr") and pkg_name != "tool-avrdude":
                            continue
                        if pkg_meta.get("optional") and pkg_name not in ("tool-avrdude", "tool-esptoolpy"):
                            continue
                        owner = str(pkg_meta.get("owner") or "platformio").strip()
                        ver = str(pkg_meta.get("version") or "").strip()
                        spec = f"{owner}/{pkg_name}@{ver}" if ver else f"{owner}/{pkg_name}"
                        specs.append((pkg_name, spec))
                        seen.add(pkg_name)
        except Exception:
            pass

    for pkg_name, default_spec in _PLATFORM_UPLOAD_PACKAGES.get(platform, []):
        if pkg_name not in seen:
            specs.append((pkg_name, default_spec))
            seen.add(pkg_name)
    return specs


def _ensure_platform_upload_tools(
    pio: list[str],
    pio_core_dir: str,
    platform: str,
    env: dict,
    label: str | None = None,
    stage: str | None = None,
    on_download_start=None,
    on_line=None,
    on_status=None,
    on_progress=None,
    cancel_requested=None,
    on_process=None,
) -> bool:
    """Ensure upload tools required by the platform (e.g. tool-avrdude for atmelavr)
    are installed in PLATFORMIO_CORE_DIR so uploads never download tools on-the-fly."""
    display = label or _PLATFORM_INFO.get(platform, (platform, ""))[0]
    specs = _get_platform_upload_specs(pio_core_dir, platform)
    if not specs:
        return True

    packages_root = Path(pio_core_dir) / "packages"
    all_ok = True
    for pkg_name, spec in specs:
        if _is_tool_package_dir_present(packages_root, pkg_name):
            continue

        if callable(on_status):
            try:
                on_status(f"{display}: Installing upload tool ({pkg_name})...")
            except Exception:
                pass

        cmd = list(pio) + ["pkg", "install", "-g", "-t", spec]
        ok = _stream_platformio_setup(
            cmd,
            env,
            label=display,
            stage=stage or f"Installing upload tool {pkg_name}",
            progress_start=85,
            progress_end=100,
            timeout=600,
            on_download_start=on_download_start,
            on_line=on_line,
            on_status=on_status,
            on_progress=on_progress,
            cancel_requested=cancel_requested,
            on_process=on_process,
        )
        if not ok:
            all_ok = False
            warn(f"{display}: Failed to pre-install upload tool {spec}.")
    return all_ok


def _apply_bootstrap_compiler_budget(env: dict, pio_core_dir) -> int:
    """Worker-only resource decision; preserve lower inherited job limits."""
    try:
        from main.core.build_resources import get_optimal_compiler_jobs
        jobs = get_optimal_compiler_jobs(storage_paths=(SCRIPT_DIR, pio_core_dir), storage_wait=True)
    except Exception:
        jobs = max(1, min((os.cpu_count() or 4) - 2, 2))
    for name in ("PLATFORMIO_BUILD_JOBS", "PLATFORMIO_RUN_JOBS"):
        value = str(env.get(name, ""))
        if value.isdigit() and int(value) > 0:
            jobs = min(jobs, int(value))
    flags = str(env.get("SCONSFLAGS", ""))
    job_pattern = r"(?:^|\s)(?:-j\s*|--jobs(?:=|\s+))(\d+)(?=\s|$)"
    for value in re.findall(job_pattern, flags):
        if int(value) > 0:
            jobs = min(jobs, int(value))
    flags = re.sub(job_pattern, " ", flags).strip()
    env["PLATFORMIO_BUILD_JOBS"] = str(jobs)
    env["PLATFORMIO_RUN_JOBS"] = str(jobs)
    env["SCONSFLAGS"] = f"{flags} -j{jobs}".strip()
    return jobs


def ensure_board_toolchains() -> bool:
    """Prepare PlatformIO packages exactly the way the main app's first Compile does.

    Bootstrap installs the development platform, then runs a tiny temporary
    no-upload project. For ESP32 it dynamically chooses one Arduino board for
    each distinct MCU family exposed by the installed platform. The resulting
    frameworks/toolchains stay in the single shared PLATFORMIO_CORE_DIR, while
    the temporary build workspace is deleted.

    This is intentionally different from requiring every package listed in
    platform.json: many of those entries are optional alternate frameworks,
    legacy cores, or debug tools and are not required by normal Arduino builds.
    """
    pio = find_pio()
    if not pio:
        warn("PlatformIO not found - skipping board toolchain pre-install.")
        return False

    platforms = _scan_downloaded_platforms(pio)
    if not platforms:
        # Bootstrap itself prepares the default Arduino AVR + ESP32 Board Browser
        # cores before this step, so retain them only as a last-resort fallback
        # if PlatformIO's global board catalog could not be queried.
        platforms = {"espressif32", "atmelavr"}
    pio_core_dir = os.environ.get("PLATFORMIO_CORE_DIR") or _get_safe_platformio_core_dir(SCRIPT_DIR)
    os.environ["PLATFORMIO_CORE_DIR"] = pio_core_dir
    status(f"Shared PlatformIO package store: {pio_core_dir}")
    ensure_platformio_scons(pio, pio_core_dir, gui=_gui)

    platforms_to_prepare: list[tuple[str, str, str]] = []
    already_ready_labels: list[str] = []
    for platform in sorted(platforms):
        label, size_hint = _PLATFORM_INFO.get(platform, (platform, "a one-time"))
        if _platform_already_installed(pio_core_dir, platform):
            already_ready_labels.append(label)
        else:
            platforms_to_prepare.append((platform, label, size_hint))

    if already_ready_labels:
        ok("First-use board environments already prepared (" + ", ".join(already_ready_labels) + ")")

    if not platforms_to_prepare:
        return True

    if not _is_network_reachable(timeout=2.0):
        missing_labels = ", ".join(lbl for _, lbl, _ in platforms_to_prepare)
        warn(f"Required board toolchains ({missing_labels}) are not yet installed and cannot be prepared while offline.")
        return False

    _check_and_extract_pio_zip_bundle(Path(pio_core_dir))

    all_ok = True
    for platform, label, size_hint in platforms_to_prepare:
        if _platform_already_installed(pio_core_dir, platform):
            ok(f"{label}: first-use environment already prepared.")
            continue

        section(f"Preparing {label} Framework & Toolchain")
        status(f"Verifying package readiness for {label}...")

        env = os.environ.copy()
        env["PLATFORMIO_CORE_DIR"] = pio_core_dir
        env["PLATFORMIO_NO_TELEMETRY"] = "1"
        env["PLATFORMIO_SETTING_ENABLE_TELEMETRY"] = "false"
        env["PLATFORMIO_DISABLE_TELEMETRY"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["PLATFORMIO_UNBUFFERED"] = "1"

        _apply_bootstrap_compiler_budget(env, pio_core_dir)
        env["PLATFORMIO_DISABLE_UPGRADE_CHECK"] = "true"
        env.setdefault("PLATFORMIO_DISABLE_PROMPTS", "1")
        env.setdefault("PLATFORMIO_NO_ANSI", "true")
        env.setdefault("PLATFORMIO_DISABLE_COLOR", "true")

        warning_shown = [False]
        def _warn_once():
            if warning_shown[0]:
                return
            warning_shown[0] = True
            _log_platformio_first_install_warning(label, size_hint)

        # Ensure the development platform itself exists first. This command is
        # idempotent and normally returns almost immediately when already present.
        platform_ok = _stream_platformio_setup(
            list(pio) + ["platform", "install", platform],
            env,
            label=label,
            stage=f"Checking PlatformIO platform {platform}",
            progress_start=5,
            progress_end=32,
            timeout=300,
            on_download_start=_warn_once,
        )
        if not platform_ok:
            warn(f"{label}: PlatformIO platform preparation did not complete.")
            all_ok = False
            continue

        prewarm_ok, prewarm_boards, required_packages, board_requirements, coverage_keys = _prewarm_pio_platform(
            pio, platform, env, label=label, on_download_start=_warn_once
        )
        if not prewarm_ok:
            warn(
                f"{label}: first-use dummy compile did not complete. "
                "Details are saved to logs/bootstrap_platformio.log."
            )
            all_ok = False
            continue

        # Ensure upload tools (e.g. tool-avrdude for atmelavr) are pre-installed
        _ensure_platform_upload_tools(
            pio, pio_core_dir, platform, env, label=label,
            on_download_start=_warn_once,
        )

        _PIO_PLATFORM_LIST_CACHE.clear()
        try:
            _write_full_family_marker(
                pio_core_dir, platform, prewarm_boards,
                required_packages, board_requirements, coverage_keys,
            )
        except Exception as exc:
            warn(f"{label}: packages built successfully, but readiness marker could not be saved ({exc}).")
            all_ok = False
            continue

        if _platform_already_installed(pio_core_dir, platform):
            if _gui:
                _gui.set_progress_percent(100)
            ok(f"{label}: first-use framework/toolchain preparation is complete.")
        else:
            warn(f"{label}: first-use build succeeded but readiness verification did not persist.")
            all_ok = False

    return all_ok


def prepare_platformio_board_toolchain(
    platform: str,
    board_id: str,
    framework: str = "arduino",
    label: str | None = None,
    *,
    on_line=None,
    on_status=None,
    on_progress=None,
    on_download_start=None,
    cancel_requested=None,
    on_process=None,
) -> bool:
    """Install and prove one board environment during bootstrap only.

    This deliberately shares the bootstrap PlatformIO command runner and the
    app-owned ``PLATFORMIO_CORE_DIR``.  The platform install is idempotent;
    Arduino gets a temporary compile probe. Other frameworks resolve their
    declared packages without inventing Arduino entry points; the user's real
    project compile validates their startup/linker requirements.
    """
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") or os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME"):
        raise RuntimeError("Board package installation is bootstrap-only; the workspace cannot prepare packages")
    platform = str(platform or "").strip()
    board_id = str(board_id or "").strip()
    framework = str(framework or "arduino").strip() or "arduino"
    display = str(label or board_id or platform).strip() or platform
    if not platform or not board_id:
        if callable(on_status):
            try:
                on_status("Board toolchain preparation cannot start: board metadata is incomplete.")
            except Exception:
                pass
        return False

    with _BOARD_TOOLCHAIN_PREPARE_LOCK:
        pio = find_pio()
        if not pio:
            if callable(on_status):
                try:
                    on_status("PlatformIO Core not found; installing it first...")
                except Exception:
                    pass
            if not ensure_platformio():
                return False
            pio = find_pio()
        if not pio:
            return False

        pio_core_dir = os.environ.get("PLATFORMIO_CORE_DIR") or str(
            _get_safe_platformio_core_dir(SCRIPT_DIR)
        )
        os.environ["PLATFORMIO_CORE_DIR"] = pio_core_dir
        ensure_platformio_scons(pio, pio_core_dir)
        if board_toolchain_ready(pio_core_dir, platform, board_id, framework):
            if callable(on_status):
                try:
                    on_status(f"{display}: board framework/toolchain is already ready.")
                except Exception:
                    pass
            if callable(on_progress):
                try:
                    on_progress(100)
                except Exception:
                    pass
            return True
        env = os.environ.copy()
        env["PLATFORMIO_CORE_DIR"] = pio_core_dir
        env["PLATFORMIO_NO_TELEMETRY"] = "1"
        env["PLATFORMIO_SETTING_ENABLE_TELEMETRY"] = "false"
        env["PLATFORMIO_DISABLE_TELEMETRY"] = "1"
        env["PYTHONWARNINGS"] = "ignore"
        env["PYTHONUNBUFFERED"] = "1"
        env["PLATFORMIO_UNBUFFERED"] = "1"

        _apply_bootstrap_compiler_budget(env, pio_core_dir)
        env["PLATFORMIO_DISABLE_UPGRADE_CHECK"] = "true"
        env.setdefault("PLATFORMIO_DISABLE_PROMPTS", "1")
        env.setdefault("PLATFORMIO_NO_ANSI", "true")
        env.setdefault("PLATFORMIO_DISABLE_COLOR", "true")

        if callable(on_status):
            try:
                on_status(f"Preparing {display} Framework & Toolchain...")
            except Exception:
                pass

        try:
            _check_and_extract_pio_zip_bundle(Path(pio_core_dir))
        except Exception:
            # A bundled archive is optional. PlatformIO can still download the
            # missing package from its registry, so do not block the normal path.
            pass

        warning_sent = [False]

        def _announce_download():
            if not warning_sent[0]:
                warning_sent[0] = True
                _log_platformio_first_install_warning(
                    display,
                    _PLATFORM_INFO.get(platform, (platform, "a one-time"))[1],
                )
            if callable(on_download_start):
                try:
                    on_download_start()
                except Exception:
                    pass

        platform_ok = False
        for attempt in range(1, _PLATFORMIO_SETUP_ATTEMPTS + 1):
            if attempt > 1 and callable(on_status):
                try:
                    on_status(
                        f"{display}: retrying platform preparation "
                        f"({attempt}/{_PLATFORMIO_SETUP_ATTEMPTS})..."
                    )
                except Exception:
                    pass
            platform_ok = _stream_platformio_setup(
                list(pio) + ["platform", "install", platform],
                env,
                label=display,
                stage=f"Checking PlatformIO platform {platform}",
                progress_start=0,
                progress_end=30,
                timeout=_PLATFORMIO_SETUP_TIMEOUT_S,
                on_download_start=_announce_download,
                on_line=on_line,
                on_status=on_status,
                on_progress=on_progress,
                cancel_requested=cancel_requested,
                on_process=on_process,
            )
            if platform_ok:
                break
        if not platform_ok:
            return False

        temporary_root = Path(tempfile.mkdtemp(prefix="mcu_flasher_toolchain_"))
        try:
            safe_board = re.sub(r"[^A-Za-z0-9_]+", "_", board_id).strip("_") or "board"
            env_name = f"prepare_{safe_board[:48]}"
            (temporary_root / "platformio.ini").write_text(
                f"[env:{env_name}]\n"
                f"platform = {platform}\n"
                f"board = {board_id}\n"
                f"framework = {framework}\n",
                encoding="utf-8",
            )
            source_dir = temporary_root / "src"
            source_dir.mkdir(parents=True, exist_ok=True)
            arduino_probe = "arduino" in {part.strip().lower() for part in framework.split(",")}
            if arduino_probe:
                (source_dir / "main.cpp").write_text(
                    "#include <Arduino.h>\nvoid setup(){}\nvoid loop(){}\n",
                    encoding="utf-8",
                )
            prepare_command = ["run", "-e", env_name] if arduino_probe else ["pkg", "install", "-e", env_name]
            prepare_stage = "First-use compile validation" if arduino_probe else "Framework/toolchain package resolution"

            if callable(on_status):
                try:
                    on_status(f"{display}: validating framework and toolchain for {board_id}...")
                except Exception:
                    pass
            build_ok = False
            for attempt in range(1, _PLATFORMIO_SETUP_ATTEMPTS + 1):
                if attempt > 1 and callable(on_status):
                    try:
                        on_status(
                            f"{display}: retrying framework/toolchain validation "
                            f"({attempt}/{_PLATFORMIO_SETUP_ATTEMPTS})..."
                        )
                    except Exception:
                        pass
                build_ok = _stream_platformio_setup(
                    list(pio) + prepare_command,
                    env,
                    cwd=temporary_root,
                    label=display,
                    stage=f"{prepare_stage} for {board_id}",
                    progress_start=30,
                    progress_end=100,
                    timeout=_PLATFORMIO_SETUP_TIMEOUT_S,
                    on_download_start=_announce_download,
                    on_line=on_line,
                    on_status=on_status,
                    on_progress=on_progress,
                    cancel_requested=cancel_requested,
                    on_process=on_process,
                )
                if build_ok:
                    break
            if not build_ok:
                return False

            # Ensure upload tools (e.g. tool-avrdude for atmelavr) are ready
            _ensure_platform_upload_tools(
                pio, pio_core_dir, platform, env, label=display,
                on_download_start=_announce_download,
                on_line=on_line,
                on_status=on_status,
                on_progress=on_progress,
                cancel_requested=cancel_requested,
                on_process=on_process,
            )

            try:
                _write_board_toolchain_marker(pio_core_dir, platform, board_id, framework)
            except Exception as exc:
                if callable(on_status):
                    try:
                        on_status(
                            f"{display}: packages are installed, but readiness could not be cached ({exc})."
                        )
                    except Exception:
                        pass
            return True
        finally:
            shutil.rmtree(str(temporary_root), ignore_errors=True)


ESP32_BOARD_INDEX_URL = "https://espressif.github.io/arduino-esp32/package_esp32_index.json"
ESP32_BOARD_INDEX_MIRROR_URL = "https://jihulab.com/esp-mirror/espressif/arduino-esp32/-/raw/gh-pages/package_esp32_index_cn.json"
ARDUINO_BOARD_INDEX_URL = "https://downloads.arduino.cc/packages/package_index.json"
_BOARD_SOURCE_RECEIPT = ".mcu-board-source.json"


def _bootstrap_board_destination(directory, name):
    """Choose a fresh owned extraction folder while retaining existing content."""
    import uuid
    directory = Path(directory)
    candidate = directory / str(name)
    candidate.resolve().relative_to(directory.resolve())
    if candidate.exists():
        warn(f"Existing board folder was retained: {candidate.name}. Preparing a separate verified copy.")
        candidate = directory / f"{name}-bootstrap-{uuid.uuid4().hex[:12]}"
        candidate.resolve().relative_to(directory.resolve())
    if candidate.exists():
        raise RuntimeError("Fresh bootstrap board destination is already occupied")
    return candidate


def _write_bootstrap_board_source_receipt(folder, *, package, architecture, version,
                                         index_url, archive_sha256, authority="official-index"):
    """Bind exact official package metadata to the verified extracted bytes."""
    from main.core.file_utils import write_generated_text
    from src.modules.bootstrap_arduino_sources import source_receipt_metadata
    folder = Path(folder)
    files = {}
    for boards_file in sorted(folder.rglob("boards.txt")):
        platform_file = boards_file.with_name("platform.txt")
        if not platform_file.is_file():
            continue
        for path in (boards_file, platform_file):
            path.resolve().relative_to(folder.resolve())
            files[str(path.relative_to(folder))] = _file_sha256(path)
    if not files:
        raise RuntimeError("The extracted core has no complete boards.txt/platform.txt source pair")
    receipt = {"schema": 1, "authority": authority, "package": package,
               "architecture": architecture, "version": version, "index_url": index_url,
               "name": "ESP32 Arduino" if package == "esp32" else "Arduino AVR Boards",
               "source_files": files, "archive_sha256": archive_sha256}
    if not source_receipt_metadata(receipt):
        raise RuntimeError("Official Arduino source metadata could not be validated")
    write_generated_text(folder / _BOARD_SOURCE_RECEIPT, json.dumps(receipt, indent=2))
    return receipt


def _verified_bootstrap_board_receipt(boards_file, source_root, package, architecture):
    """Accept an earlier app receipt only while its exact source bytes match."""
    from src.modules.bootstrap_arduino_sources import source_receipt_metadata
    boards_file, source_root = Path(boards_file), Path(source_root)
    directory = boards_file.parent
    boards_file.resolve().relative_to(source_root.resolve())
    while True:
        receipt_file = directory / _BOARD_SOURCE_RECEIPT
        if receipt_file.is_file():
            try:
                if receipt_file.stat().st_size > 1024 * 1024:
                    return False
                receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
                metadata = source_receipt_metadata(receipt)
                if metadata.get("package") != package or metadata.get("architecture") != architecture:
                    return False
                files = receipt["source_files"]
                if (str(boards_file.relative_to(directory)) not in files
                        or str(boards_file.with_name("platform.txt").relative_to(directory)) not in files):
                    return False
                for relative, expected in files.items():
                    candidate = directory / relative
                    candidate.resolve().relative_to(directory.resolve())
                    if _file_sha256(candidate) != expected:
                        return False
                return True
            except (OSError, ValueError, KeyError, TypeError):
                return False
        if directory == source_root or directory.parent == directory:
            break
        directory = directory.parent
    return False


def _existing_bootstrap_board_source(source_root, *, package, architecture, index_url):
    """Prefer every verified source before attempting legacy-folder adoption."""
    source_root = Path(source_root)
    if not source_root.is_dir():
        return None
    from src.modules.bootstrap_recovery import RECOVERY, STAGING_PREFIX
    files = sorted((path for path in source_root.glob("**/boards.txt")
                    if not any(part.startswith(STAGING_PREFIX) or part == RECOVERY
                               for part in path.relative_to(source_root).parts)),
                   key=lambda path: str(path).casefold())
    # Receipt identity, rather than a folder label, authorizes existing cores.
    # A damaged/custom folder must not hide a verified source later in the tree.
    for path in files:
        if _verified_bootstrap_board_receipt(path, source_root, package, architecture):
            ok(f"{package}:{architecture} board source is verified ({path.parent.name}).")
            return True
    legacy = []
    for path in files:
        names = [part.casefold() for part in path.relative_to(source_root).parts[:-1]]
        if ((package == "esp32" and any("esp32" in name for name in names))
                or (package == "arduino" and any("avr" in name or "uno" in name for name in names))):
            legacy.append(path)
    if not legacy:
        return None
    for path in legacy:
        try:
            if _adopt_existing_bootstrap_board_source(path, package=package,
                    architecture=architecture, index_url=index_url):
                ok(f"{package}:{architecture} board source is verified ({path.parent.name}).")
                return True
        except Exception as exc:
            warn(f"Existing {package}:{architecture} source verification failed; its files were retained: {exc}")
    # Unverifiable folders (an unpacking that was stopped, or edited files) are kept as they
    # are, and Bootstrap heals by preparing a fresh verified copy beside them.
    warn(f"Existing {package}:{architecture} board sources could not be certified; their files were retained "
         "and a fresh verified copy will be prepared.")
    return None


_ARDUINO_AVR_RELEASE = {
    "version": "1.8.6", "version_base": "1.8.6",
    "url": "https://downloads.arduino.cc/cores/staging/avr-1.8.6.tar.bz2",
    "archive": "avr-1.8.6.tar.bz2",
    "sha256": "ff1d17274b5a952f172074bd36c3924336baefded0232e10982f8999c2f7c3b6",
    "size": 7127080,
}


def _arduino_avr_release_from_index(data, version):
    """Locate AVR's exact published archive instead of guessing a folder version."""
    for package in data.get("packages", []) if isinstance(data, dict) else []:
        if not isinstance(package, dict) or package.get("name") != "arduino":
            continue
        for entry in package.get("platforms", []):
            if not isinstance(entry, dict) or entry.get("architecture") != "avr" or entry.get("version") != version:
                continue
            release = {"version": version, "version_base": version, "url": entry.get("url"),
                       "archive": entry.get("archiveFileName"), "sha256": _normalize_sha256(entry.get("checksum"))}
            try:
                release["size"] = int(entry.get("size") or 0)
            except (TypeError, ValueError):
                return None
            return release if release["url"] and release["archive"] and release["sha256"] else None
    return None


def _load_arduino_avr_board_release(version):
    if version == _ARDUINO_AVR_RELEASE["version"]:
        # Published releases never change, and the archive is still verified
        # against this checksum. An exact pin avoids fetching the entire index.
        return dict(_ARDUINO_AVR_RELEASE)
    body = _fetch_url(ARDUINO_BOARD_INDEX_URL, timeout=30)
    if not body:
        return None
    try:
        return _arduino_avr_release_from_index(json.loads(body), version)
    except (ValueError, TypeError):
        return None


def _archive_source_pairs(archive):
    """Read official source pairs for adoption without extracting or changing them."""
    import tarfile
    import zipfile
    pairs = {}
    def retain(name, body):
        normalized = str(name).replace("\\", "/")
        parts = normalized.split("/")
        if ".." in parts or normalized.startswith("/"):
            raise ValueError("Unsafe source member in board archive")
        filename = parts[-1]
        if filename in ("boards.txt", "platform.txt"):
            if len(body) > 16 * 1024 * 1024:
                raise ValueError("Arduino source file exceeds adoption bounds")
            pairs.setdefault("/".join(parts[:-1]), {})[filename] = hashlib.sha256(body).hexdigest()
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as bundle:
            for entry in bundle.infolist():
                if entry.filename.replace("\\", "/").split("/")[-1] in ("boards.txt", "platform.txt"):
                    if entry.file_size > 16 * 1024 * 1024:
                        raise ValueError("Arduino source file exceeds adoption bounds")
                    retain(entry.filename, bundle.read(entry))
    else:
        with tarfile.open(archive, "r:*") as bundle:
            for entry in bundle:
                if entry.isfile() and entry.name.replace("\\", "/").split("/")[-1] in ("boards.txt", "platform.txt"):
                    if entry.size > 16 * 1024 * 1024:
                        raise ValueError("Arduino source file exceeds adoption bounds")
                    stream = bundle.extractfile(entry)
                    if stream is not None:
                        with stream:
                            retain(entry.name, stream.read(16 * 1024 * 1024 + 1))
    return list(pairs.values())


def _archive_tree_present(archive, boards_file) -> bool:
    """Whether every file of the archive's core beside this boards.txt is there at full size.

    An earlier Bootstrap stopped while unpacking leaves boards.txt and platform.txt but not
    the rest; such a folder must not be certified as the official core.
    """
    import tarfile
    import zipfile
    boards_file = Path(boards_file)
    wanted = _file_sha256(boards_file)
    folder = boards_file.parent

    def members():
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as bundle:
                for entry in bundle.infolist():
                    if not entry.is_dir():
                        yield entry.filename.replace("\\", "/"), entry.file_size, (lambda e=entry, b=bundle: b.read(e))
        else:
            with tarfile.open(archive, "r:*") as bundle:
                for entry in bundle:
                    if entry.isfile():
                        yield (entry.name.replace("\\", "/"), entry.size,
                               (lambda e=entry, b=bundle: b.extractfile(e).read()))

    entries = list((name, size) for name, size, _read in members())
    prefixes = []
    for name, size, read in members():
        if name.split("/")[-1] == "boards.txt" and hashlib.sha256(read()).hexdigest() == wanted:
            prefixes.append(name[:-len("boards.txt")])
    for prefix in prefixes:
        complete = True
        for name, size in entries:
            if not name.startswith(prefix):
                continue
            relative = name[len(prefix):]
            if not relative or ".." in relative.split("/"):
                continue
            candidate = folder / relative
            if not candidate.is_file() or candidate.stat().st_size != size:
                complete = False
                break
        if complete:
            return True
    return False


def _adopt_existing_bootstrap_board_source(boards_file, *, package, architecture, index_url):
    """Verify a legacy folder against its exact official archive, retaining files."""
    boards_file = Path(boards_file)
    platform_file = boards_file.with_name("platform.txt")
    if not platform_file.is_file():
        return False
    version = ""
    for line in platform_file.read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.fullmatch(r"\s*version\s*=\s*([A-Za-z0-9_.+-]+)\s*", line)
        if match:
            version = match.group(1)
            break
    if not version:
        return False
    if package == "esp32":
        data = _load_esp32_index(ESP32_BOARD_INDEX_URL, "package_esp32_index.json", timeout=30)
        release = _esp32_release_from_index(data, target_version=version)
    else:
        release = _load_arduino_avr_board_release(version)
    if not release or not release.get("sha256"):
        return False
    scratch = SCRIPT_DIR / "temp/bootstrap-board-sources"
    scratch.resolve().relative_to(SCRIPT_DIR.resolve())
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="verify-", dir=scratch) as temporary:
        Path(temporary).resolve().relative_to(scratch.resolve())
        archive = Path(temporary) / Path(release["archive"]).name
        _download_file(release["url"], archive, timeout=300, attempts=4,
                       expected_size=release.get("size", 0), expected_sha256=release["sha256"])
        expected = {"boards.txt": _file_sha256(boards_file), "platform.txt": _file_sha256(platform_file)}
        if expected not in _archive_source_pairs(archive):
            warn("Existing Arduino core bytes do not match its exact official package; the folder was retained.")
            return False
        if not _archive_tree_present(archive, boards_file):
            warn(f"{boards_file.parent.name} is missing files of its official package (unpacking was "
                 "interrupted); it was retained and a complete copy will be prepared.")
            return False
        _write_bootstrap_board_source_receipt(boards_file.parent, package=package,
            architecture=architecture, version=release["version_base"], index_url=index_url,
            archive_sha256=_file_sha256(archive))
    return True


def _archive_folder_name(archive_name: str) -> str:
    lower = archive_name.lower()
    for ext in (".tar.bz2", ".tar.gz", ".tar.xz", ".zip", ".tgz", ".tbz2", ".txz"):
        if lower.endswith(ext):
            return archive_name[:-len(ext)]
    return Path(archive_name).stem


def _normalize_sha256(value: object) -> str:
    """Return a lowercase 64-hex SHA-256 from Boards Manager metadata."""
    match = re.search(r"([0-9a-fA-F]{64})", str(value or ""))
    return match.group(1).lower() if match else ""


def _esp32_release_from_index(data: object, target_version: str | None = None) -> dict | None:
    """Select one stable ESP32 platform entry and retain integrity metadata."""
    if not isinstance(data, dict):
        return None

    target_base = re.sub(r"-cn$", "", str(target_version or "").strip(), flags=re.IGNORECASE)
    candidates: list[dict] = []
    for package in data.get("packages", []):
        if not isinstance(package, dict) or str(package.get("name", "")).lower() != "esp32":
            continue
        for platform in package.get("platforms", []):
            if not isinstance(platform, dict):
                continue
            if str(platform.get("architecture", "")).lower() != "esp32":
                continue

            version = str(platform.get("version", "")).strip()
            version_base = re.sub(r"-cn$", "", version, flags=re.IGNORECASE)
            url = str(platform.get("url", "")).strip()
            archive = str(platform.get("archiveFileName", "")).strip() or url.rsplit("/", 1)[-1]
            if not version or not url or not archive:
                continue
            if re.search(r"(?:alpha|beta|rc|dev)", version, re.IGNORECASE):
                continue
            if target_base and version_base.lower() != target_base.lower():
                continue

            try:
                expected_size = int(platform.get("size", 0) or 0)
            except (TypeError, ValueError):
                expected_size = 0
            candidates.append({
                "version": version,
                "version_base": version_base,
                "url": url,
                "archive": archive,
                "size": max(0, expected_size),
                "sha256": _normalize_sha256(platform.get("checksum", "")),
            })

    if not candidates:
        return None
    candidates.sort(key=lambda item: _version_tuple(item["version_base"]), reverse=True)
    return candidates[0]


def _load_esp32_index(url: str, cache_name: str, timeout: int = 25) -> dict | None:
    """Fetch one official ESP32 index with a validated local JSON fallback."""
    cache_dir = SCRIPT_DIR / "index_json"
    cache_file = cache_dir / cache_name
    data = None

    body = _fetch_url(url, timeout=timeout)
    if body:
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                data = parsed
                cache_dir.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(body, encoding="utf-8")
        except Exception:
            data = None

    if data is None and cache_file.is_file():
        try:
            parsed = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                data = parsed
        except Exception:
            safe_unlink(cache_file)

    return data if isinstance(data, dict) else None


def _load_latest_esp32_board_release() -> dict | None:
    """Resolve the latest stable Arduino-ESP32 board-core archive.

    The canonical source is Espressif's stable Boards Manager index.  Size and
    SHA-256 metadata are retained so an interrupted/resumed download is never
    accepted merely because the HTTP connection happened to finish.
    """
    data = _load_esp32_index(
        ESP32_BOARD_INDEX_URL,
        "package_esp32_index.json",
        timeout=25,
    )
    return _esp32_release_from_index(data)


def _load_esp32_mirror_release(version: str) -> dict | None:
    """Resolve the matching release from Espressif's documented JihuLab mirror."""
    data = _load_esp32_index(
        ESP32_BOARD_INDEX_MIRROR_URL,
        "package_esp32_index_cn.json",
        timeout=30,
    )
    return _esp32_release_from_index(data, target_version=version)

def _extract_board_archive_folder_only(archive_path: Path, folder_path: Path) -> bool:
    """Extract one board archive into a folder and remove the archive afterward.

    It is unpacked under a staging name and renamed only when complete, so a Bootstrap
    stopped part-way never leaves a half core where a finished one belongs; the next start
    removes the staging folder (bootstrap_recovery.clean_staging) and unpacks again.
    """
    import tarfile
    import zipfile
    from src.modules.bootstrap_recovery import STAGING_PREFIX

    final_path = Path(folder_path)
    folder_path = final_path.with_name(STAGING_PREFIX + final_path.name)
    try:
        if final_path.exists():
            safe_rmtree(final_path)
        if folder_path.exists():
            safe_rmtree(folder_path)
        folder_path.mkdir(parents=True, exist_ok=True)

        if archive_path.name.lower().endswith(".zip"):
            with zipfile.ZipFile(archive_path, "r") as zf:
                members = zf.infolist()
                total = max(1, len(members))
                for idx, member in enumerate(members, 1):
                    zf.extract(member, folder_path)
                    if _gui and (idx == total or idx % max(1, total // 100) == 0):
                        _gui.set_progress_percent(int(idx * 100 / total))
        else:
            mode = "r:*"
            with tarfile.open(archive_path, mode) as tf:
                members = tf.getmembers()
                total = max(1, len(members))
                for idx, member in enumerate(members, 1):
                    tf.extract(member, folder_path)
                    if _gui and (idx == total or idx % max(1, total // 100) == 0):
                        _gui.set_progress_percent(int(idx * 100 / total))

        # Board archives commonly contain one top-level directory.  Flatten it
        # so Boards/<archive-name>/boards.txt matches the Board Browser's
        # "Folder Only" layout.
        try:
            while True:
                entries = list(folder_path.iterdir())
                subdirs = [p for p in entries if p.is_dir()]
                files = [p for p in entries if p.is_file()]
                if len(subdirs) != 1 or files:
                    break
                nested = subdirs[0]
                for item in list(nested.iterdir()):
                    shutil.move(str(item), str(folder_path / item.name))
                nested.rmdir()
        except Exception:
            pass

        if not any(folder_path.rglob("boards.txt")):
            safe_rmtree(folder_path)
            return False
        os.replace(folder_path, final_path)
        try:
            archive_path.unlink(missing_ok=True)
        except OSError:
            pass
        return True
    except Exception as exc:
        warn(f"Failed to extract {archive_path.name}: {exc}")
        safe_rmtree(folder_path)
        return False


def ensure_esp32_board_folder() -> bool:
    """Download the latest stable Arduino-ESP32 board core as a folder.

    Large GitHub release assets are downloaded resumably and verified against
    Espressif's Boards Manager size/SHA-256 metadata.  If the primary release
    asset remains unreachable, try Espressif's documented JihuLab mirror and,
    finally, the official GitHub source tag archive.  PlatformIO remains a
    separate package store; this is the app's portable Board Browser folder.
    """
    dest_dir = _get_board_download_dir() / "Boards"
    try:
        existing = _existing_bootstrap_board_source(dest_dir, package="esp32",
            architecture="esp32", index_url=ESP32_BOARD_INDEX_URL)
        if existing is not None:
            return existing
    except Exception as exc:
        warn(f"Existing ESP32 source verification failed; its files were retained: {exc}")
        return False

    if not _is_network_reachable(timeout=2.0):
        warn("ESP32 board core is not yet downloaded and cannot be prepared while offline.")
        return False

    section("Preparing ESP32 Boards (Folder)")
    status("Resolving latest stable ESP32 board core from Espressif...")
    release = _load_latest_esp32_board_release()
    if not release:
        # A regional mirror can also supply the stable index itself.  This is
        # especially useful where GitHub Pages is slow or blocked.
        mirror_data = _load_esp32_index(
            ESP32_BOARD_INDEX_MIRROR_URL,
            "package_esp32_index_cn.json",
            timeout=30,
        )
        release = _esp32_release_from_index(mirror_data)
        if release:
            release["source"] = "Espressif JihuLab mirror"
        else:
            warn("Could not resolve the ESP32 board-core archive from either official index. PlatformIO ESP32 support can still be prepared separately.")
            return False

    release.setdefault("source", "Espressif stable index")
    dest_dir.mkdir(parents=True, exist_ok=True)
    archive_path = dest_dir / release["archive"]
    folder_path = _bootstrap_board_destination(dest_dir, _archive_folder_name(release["archive"]))
    partial_path = archive_path.with_name(archive_path.name + ".part")

    primary_error = None
    source_authority = "official-index"
    try:
        status(f"Downloading ESP32 Boards {release['version']} (Folder Only)...")
        _download_file(
            release["url"],
            archive_path,
            timeout=300,
            attempts=5,
            expected_size=release.get("size", 0),
            expected_sha256=release.get("sha256", ""),
        )
    except Exception as exc:
        primary_error = exc

        # Do not append bytes from a different mirror/archive to the primary
        # partial file. Each source starts with a clean partial artifact.
        safe_unlink(partial_path)
        safe_unlink(archive_path)

        mirror = _load_esp32_mirror_release(release["version_base"])
        if mirror and mirror.get("url") and mirror.get("url") != release.get("url"):
            try:
                status(f"Primary ESP32 download was interrupted; trying Espressif mirror for {release['version_base']}...")
                _download_file(
                    mirror["url"],
                    archive_path,
                    timeout=300,
                    attempts=4,
                    expected_size=mirror.get("size", 0),
                    expected_sha256=mirror.get("sha256", ""),
                )
                primary_error = None
            except Exception as mirror_exc:
                primary_error = RuntimeError(f"primary source: {exc}; mirror: {mirror_exc}")
                safe_unlink(partial_path)
                safe_unlink(archive_path)

        # Last source-only fallback. This is still Espressif's official GitHub
        # repository, but unlike the Boards Manager release asset it travels via
        # GitHub's tag/codeload path and therefore avoids the release-assets CDN.
        if primary_error is not None:
            source_version = release["version_base"]
            source_url = f"https://github.com/espressif/arduino-esp32/archive/refs/tags/{source_version}.zip"
            try:
                status(f"Trying official ESP32 source archive for {source_version}...")
                _download_file(
                    source_url,
                    archive_path,
                    timeout=300,
                    attempts=4,
                )
                primary_error = None
                source_authority = "official-source-tag"
            except Exception as source_exc:
                primary_error = RuntimeError(f"{primary_error}; source archive: {source_exc}")

    if primary_error is not None:
        warn(f"Failed to download ESP32 Boards folder from all official sources: {primary_error}")
        return False

    try:
        archive_sha256 = _file_sha256(archive_path)
        status(f"Unpacking ESP32 Boards {release['version_base']} into {folder_path.name}...")
        if _gui:
            _gui.set_progress_percent(0)
        if not _extract_board_archive_folder_only(archive_path, folder_path):
            warn("ESP32 board-core archive was downloaded, but boards.txt could not be verified after extraction.")
            safe_rmtree(folder_path)
            return False
        _write_bootstrap_board_source_receipt(folder_path, package="esp32", architecture="esp32",
            version=release["version_base"], index_url=ESP32_BOARD_INDEX_URL,
            archive_sha256=archive_sha256, authority=source_authority)
        ok(f"ESP32 Boards {release['version_base']} downloaded as folder: Boards/{folder_path.name}")
        return True
    except Exception as exc:
        warn(f"Failed to prepare ESP32 Boards folder: {exc}")
        return False

def ensure_arduino_avr_board() -> bool:
    """Pre-download and extract Arduino AVR Boards framework if not present."""
    dest_dir = _get_board_download_dir() / "Boards"
    try:
        existing = _existing_bootstrap_board_source(dest_dir, package="arduino",
            architecture="avr", index_url=ARDUINO_BOARD_INDEX_URL)
        if existing is not None:
            return existing
    except Exception as exc:
        warn(f"Existing AVR source verification failed; its files were retained: {exc}")
        return False

    if not _is_network_reachable(timeout=2.0):
        warn("Arduino AVR boards framework is not yet downloaded and cannot be prepared while offline.")
        return False

    section("Preparing Arduino AVR Boards")
    status("Preparing Arduino AVR Boards core (v1.8.6) to enable AVR compilation...")

    release = _load_arduino_avr_board_release("1.8.6")
    if not release:
        warn("Could not verify the exact Arduino AVR archive from its official package index.")
        return False
    candidate_urls = [release["url"]]

    dest_dir.mkdir(parents=True, exist_ok=True)
    download_success = False
    filepath = None
    last_err = None

    for url in candidate_urls:
        archive_name = url.rsplit("/", 1)[-1]
        candidate_path = dest_dir / archive_name
        try:
            _download_file(url, candidate_path, expected_size=release.get("size", 0),
                           expected_sha256=release["sha256"])
            download_success = True
            filepath = candidate_path
            break
        except Exception as e:
            last_err = e

    if not download_success or not filepath:
        warn(f"Failed to setup/extract Arduino AVR Boards: {last_err}")
        return False

    try:
        archive_sha256 = _file_sha256(filepath)
        status("Extracting Arduino AVR Boards...")
        folder_path = _bootstrap_board_destination(dest_dir, "avr-1.8.6")
        if not _extract_board_archive_folder_only(filepath, folder_path):
            warn("Arduino AVR Boards archive was downloaded, but boards.txt could not be verified after extraction.")
            return False

        _write_bootstrap_board_source_receipt(folder_path, package="arduino", architecture="avr",
            version=release["version_base"], index_url=ARDUINO_BOARD_INDEX_URL,
            archive_sha256=archive_sha256)

        try:
            filepath.unlink()
        except OSError:
            pass

        ok("Arduino AVR Boards framework configured and extracted successfully.")
        return True
    except Exception as e:
        warn(f"Failed to setup/extract Arduino AVR Boards: {e}")
        return False


# ── Download helper ───────────────────────────────────────────
def _file_sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().lower()


def _download_matches_expectations(
    path: Path,
    expected_size: int = 0,
    expected_sha256: str = "",
) -> tuple[bool, str]:
    """Validate a completed/partial artifact against official metadata."""
    if not path.is_file():
        return False, "file does not exist"

    size = path.stat().st_size
    if size <= 0:
        return False, "file is empty"
    if expected_size and size != expected_size:
        return False, f"size mismatch ({size} of {expected_size} bytes)"

    expected_hash = _normalize_sha256(expected_sha256)
    if expected_hash:
        actual_hash = _file_sha256(path)
        if actual_hash != expected_hash:
            return False, f"SHA-256 mismatch ({actual_hash[:12]}... != {expected_hash[:12]}...)"
    return True, "verified"


def _curl_resume_download(
    url: str,
    partial: Path,
    *,
    timeout: int,
    expected_size: int = 0,
) -> None:
    """Use Windows/system curl as a second HTTP stack when urllib keeps dropping."""
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        raise RuntimeError("curl is not available")

    def _run(resume: bool) -> subprocess.CompletedProcess:
        cmd = [
            curl,
            "--location",
            "--fail",
            "--silent",
            "--show-error",
            "--retry", "4",
            "--retry-delay", "2",
            "--retry-all-errors",
            "--connect-timeout", "20",
            "--speed-time", "45",
            "--speed-limit", "1024",
            "--output", str(partial),
        ]
        if resume and partial.exists() and partial.stat().st_size > 0:
            cmd.extend(["--continue-at", "-"])
        cmd.append(url)
        return subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(180, timeout * 2),
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )

    if _gui:
        _gui.start_busy()

    had_partial = partial.exists() and partial.stat().st_size > 0
    result = _run(resume=had_partial)
    if result.returncode != 0 and had_partial:
        # Some CDNs reject Range even though a normal full transfer works.
        safe_unlink(partial)
        result = _run(resume=False)

    if result.returncode != 0:
        detail = (result.stderr or result.stdout or f"curl exit {result.returncode}").strip()
        raise RuntimeError(detail[-500:])

    if expected_size and partial.stat().st_size != expected_size:
        raise OSError(f"curl returned {partial.stat().st_size} of {expected_size} bytes")


class _RangeDownloadUnsupported(RuntimeError):
    """Raised when the GitHub/CDN endpoint does not honor byte ranges."""


# Maximum seconds of silence (no data received) before a download read loop
# gives up and lets the retry/curl fallback take over.  Matches the 45-second
# --speed-time used by the curl fallback for consistency.
_DOWNLOAD_STALL_TIMEOUT_SECONDS = 45


def _parallel_range_download(
    url: str,
    partial: Path,
    *,
    expected_size: int,
    display_name: str,
    timeout: int,
    base_offset: int = 0,
    total_size: int | None = None,
) -> None:
    """Download a large artifact using a few resumable HTTP range requests.

    Each range has its own checkpoint, so a dropped connection only costs the
    affected segment. The final ``.part`` file is assembled without a second
    full-size copy and is still validated by ``_download_file`` before
    promotion to the target.
    """
    import urllib.request
    from concurrent.futures import as_completed
    from concurrent.futures.thread import ThreadPoolExecutor

    if expected_size <= 0:
        raise ValueError("parallel download requires an expected size")

    parts_dir = partial.with_name(partial.name + ".parts")
    parts_dir.mkdir(parents=True, exist_ok=True)
    assemble_path = partial.with_name(partial.name + ".assemble")
    # Clean up an abandoned temporary from an older interrupted implementation.
    safe_unlink(assemble_path)

    prefix_size = partial.stat().st_size if partial.is_file() else 0
    if prefix_size > expected_size:
        safe_unlink(partial)
        prefix_size = 0

    chunk_size = 64 * 1024 * 1024
    chunk_count = (expected_size + chunk_size - 1) // chunk_size
    cpu_count = os.cpu_count() or 1
    worker_count = 1 if cpu_count <= 1 else (2 if cpu_count <= 3 else (4 if cpu_count <= 5 else 6))
    worker_count = min(worker_count, chunk_count)
    remote_total = total_size if total_size is not None else expected_size

    chunk_specs: list[tuple[int, int, Path, int]] = []
    for index in range(chunk_count):
        chunk_start = index * chunk_size
        chunk_end = min(expected_size, chunk_start + chunk_size) - 1
        chunk_path = parts_dir / f"{index:05d}.part"

        # A pre-existing single-stream prefix owns these bytes.  Discard an
        # overlapping checkpoint because its original byte offset is unknown.
        if chunk_end < prefix_size:
            safe_unlink(chunk_path)
            continue
        effective_start = max(chunk_start, prefix_size)
        if chunk_start < prefix_size:
            safe_unlink(chunk_path)

        expected_chunk_size = chunk_end - effective_start + 1
        current_size = chunk_path.stat().st_size if chunk_path.is_file() else 0
        if current_size > expected_chunk_size:
            safe_unlink(chunk_path)
            current_size = 0
        chunk_specs.append((index, effective_start, chunk_path, expected_chunk_size))

    bytes_by_chunk = [0] * chunk_count
    for index, _start, chunk_path, expected_chunk_size in chunk_specs:
        current_size = chunk_path.stat().st_size if chunk_path.is_file() else 0
        bytes_by_chunk[index] = min(current_size, expected_chunk_size)

    initial_prefix_size = prefix_size
    progress_lock = threading.RLock()
    started_at = time.time()
    last_ui_update = 0.0
    initial_received = initial_prefix_size + sum(bytes_by_chunk)

    abort_event = threading.Event()
    active_sockets_lock = threading.Lock()
    active_sockets = set()

    def abort_all() -> None:
        """Signal abort and actively close worker sockets to unblock threads."""
        abort_event.set()
        with active_sockets_lock:
            for s in list(active_sockets):
                try:
                    s.close()
                except Exception:
                    pass
            active_sockets.clear()

    def report_progress(force: bool = False) -> None:
        nonlocal last_ui_update
        if abort_event.is_set() or not _gui:
            return
        now = time.time()
        if not force and now - last_ui_update < 0.12:
            return
        with progress_lock:
            if abort_event.is_set():
                return
            now = time.time()
            if not force and now - last_ui_update < 0.12:
                return
            received = initial_prefix_size + sum(bytes_by_chunk)
            last_ui_update = now
            elapsed = max(0.001, now - started_at)
            speed_bps = max(0, received - initial_received) / elapsed
            speed_str = (
                f"{speed_bps / (1024 * 1024):.2f} MB/s"
                if speed_bps >= 1024 * 1024
                else f"{speed_bps / 1024:.1f} KB/s"
            )
            pct = min(99.0, (received / expected_size) * 100.0)
            filled = int(pct / 100.0 * 50)
            bar = "▰" * filled + "▱" * (50 - filled)
            rec_mb = received / (1024 * 1024)
            total_mb = expected_size / (1024 * 1024)
            remaining_bytes = max(0, expected_size - received)
            eta_sec = int(remaining_bytes / speed_bps) if speed_bps > 1024 else 0
            eta_str = f" • ETA {eta_sec // 60}m {eta_sec % 60:02d}s" if eta_sec > 0 else ""
            progress_block = (
                f"  Downloading {display_name} (parallel)...\n"
                f"  {bar}  {pct:5.1f}% ({rec_mb:.2f} MB / {total_mb:.2f} MB) • {speed_str}{eta_str}"
            )
            _gui.set_progress_percent(pct)
            _gui.set_status(
                f"Downloading {display_name}... {rec_mb:.1f}/{total_mb:.1f} MB ({pct:.1f}%) • {speed_str}{eta_str}"
            )
            _gui.update_platformio_progress_block(progress_block)

    def download_chunk(spec: tuple[int, int, Path, int]) -> None:
        index, start, chunk_path, expected_chunk_size = spec
        max_chunk_retries = 3
        for attempt in range(1, max_chunk_retries + 1):
            if abort_event.is_set():
                return
            existing_size = chunk_path.stat().st_size if chunk_path.is_file() else 0
            if existing_size >= expected_chunk_size:
                with progress_lock:
                    bytes_by_chunk[index] = expected_chunk_size
                report_progress()
                return

            request_start = start + existing_size
            headers = {
                "User-Agent": "MCU-Flasher-by-Naph/1.0 (Windows; ESP32 bootstrap)",
                "Accept": "*/*",
                "Accept-Encoding": "identity",
                "Connection": "close",
                "Range": f"bytes={base_offset + request_start}-{base_offset + start + expected_chunk_size - 1}",
            }
            request = urllib.request.Request(url, headers=headers)
            sock = None
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    status_code = int(getattr(response, "status", response.getcode()) or 200)
                    content_range = str(response.headers.get("Content-Range", "") or "")
                    match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", content_range, re.IGNORECASE)
                    if status_code != 206 or not match or int(match.group(1)) != base_offset + request_start:
                        raise _RangeDownloadUnsupported(
                            f"range request was not honored for bytes {request_start}-{start + expected_chunk_size - 1}"
                        )
                    if match.group(3) != "*" and int(match.group(3)) != remote_total:
                        raise _RangeDownloadUnsupported("range response reported an unexpected total size")

                    # Enforce per-read socket timeout and register for abort cleanup
                    try:
                        raw_fp = getattr(response, "fp", None)
                        raw_io = getattr(raw_fp, "raw", None)
                        sock = getattr(raw_io, "_sock", None)
                        if sock is not None:
                            sock.settimeout(_DOWNLOAD_STALL_TIMEOUT_SECONDS)
                            try:
                                import socket as _socket
                                sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_RCVBUF, 1024 * 1024)
                                sock.setsockopt(_socket.IPPROTO_TCP, _socket.TCP_NODELAY, 1)
                            except Exception:
                                pass
                            with active_sockets_lock:
                                if abort_event.is_set():
                                    try:
                                        sock.close()
                                    except Exception:
                                        pass
                                    return
                                active_sockets.add(sock)
                    except Exception:
                        pass

                    with open(chunk_path, "ab" if existing_size else "wb", buffering=512 * 1024) as output:
                        received = existing_size
                        last_reported = received
                        while received < expected_chunk_size:
                            if abort_event.is_set():
                                return
                            chunk_to_read = min(256 * 1024, expected_chunk_size - received)
                            try:
                                block = response.read(chunk_to_read)
                            except (TimeoutError, OSError) as read_exc:
                                if abort_event.is_set():
                                    return
                                raise OSError(
                                    f"download stalled for chunk {index} "
                                    f"({_DOWNLOAD_STALL_TIMEOUT_SECONDS}s with no data "
                                    f"at {received} of {expected_chunk_size} bytes)"
                                ) from read_exc
                            if not block:
                                break
                            output.write(block)
                            received += len(block)
                            if received - last_reported >= 512 * 1024 or received >= expected_chunk_size:
                                last_reported = received
                                with progress_lock:
                                    bytes_by_chunk[index] = min(received, expected_chunk_size)
                                report_progress()
                        output.flush()

                final_size = chunk_path.stat().st_size if chunk_path.is_file() else 0
                if final_size >= expected_chunk_size:
                    with progress_lock:
                        bytes_by_chunk[index] = expected_chunk_size
                    report_progress()
                    return
                if abort_event.is_set():
                    return
                raise OSError(f"incomplete range {index} ({final_size} of {expected_chunk_size} bytes)")

            except _RangeDownloadUnsupported:
                raise
            except Exception as exc:
                if abort_event.is_set():
                    return
                # Check for non-retryable HTTP errors (403/404)
                if getattr(exc, "code", None) in (403, 404, 410, 416):
                    raise _RangeDownloadUnsupported(f"HTTP {getattr(exc, 'code')} on range request") from exc
                if attempt < max_chunk_retries:
                    abort_event.wait(min(attempt * 1.5, 4.0))
                    continue
                raise
            finally:
                if sock is not None:
                    with active_sockets_lock:
                        active_sockets.discard(sock)

    def _consolidate_completed_prefix() -> None:
        """Append contiguous completed chunks from prefix_size into partial.

        Saves disk space and ensures single-stream fallback or subsequent runs
        resume from the latest contiguous byte without losing progress.
        """
        nonlocal prefix_size
        if not parts_dir.is_dir():
            return
        with open(partial, "ab") as output:
            for spec in chunk_specs:
                idx, start_byte, c_path, exp_size = spec
                if start_byte < prefix_size:
                    continue
                if not c_path.is_file():
                    break
                if c_path.stat().st_size != exp_size:
                    break
                with open(c_path, "rb") as c_in:
                    shutil.copyfileobj(c_in, output, length=1024 * 1024)
                output.flush()
                prefix_size += exp_size
                safe_unlink(c_path)

    if _gui:
        _gui.start_busy()
    report_progress(force=True)

    executor = ThreadPoolExecutor(max_workers=max(1, worker_count), thread_name_prefix="mcu-download")
    try:
        futures = [executor.submit(download_chunk, spec) for spec in chunk_specs]
        for future in as_completed(futures):
            future.result()
    except Exception:
        abort_all()
        try:
            executor.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            executor.shutdown(wait=False)
        _consolidate_completed_prefix()
        raise
    else:
        executor.shutdown(wait=True)

    total_downloaded = initial_prefix_size + sum(bytes_by_chunk)
    if total_downloaded != expected_size:
        raise OSError("parallel download did not produce all expected bytes")

    # Consolidate all remaining completed ranges into partial, freeing chunk space incrementally
    _consolidate_completed_prefix()

    if partial.stat().st_size != expected_size:
        raise OSError(f"assembled download is {partial.stat().st_size} of {expected_size} bytes")
    safe_rmtree(parts_dir)


def _download_file(
    url: str,
    dest: Path,
    timeout: int = 45,
    attempts: int = 3,
    expected_size: int | str | None = None,
    expected_sha256: str | None = None,
    preserve_failed: bool = False,
):
    """Download atomically, resumably, and (when metadata exists) cryptographically verify it.

    Interrupted transfers keep ``.part`` and resume with HTTP Range instead of
    restarting a large ESP32 archive from byte zero.  If urllib repeatedly
    encounters a remote disconnect, curl is tried as an independent HTTP/TLS
    implementation against the same official GitHub source.
    """
    import urllib.error
    import urllib.request

    try:
        expected_size_i = max(0, int(expected_size or 0))
    except (TypeError, ValueError):
        expected_size_i = 0
    expected_hash = _normalize_sha256(expected_sha256 or "")

    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".part")
    last_error = None

    class RetainedDownloadError(OSError):
        pass

    # Reuse an already completed file only when it passes the same validation
    # that a new network transfer would receive.
    if dest.is_file():
        verified, reason = _download_matches_expectations(dest, expected_size_i, expected_hash)
        if verified:
            ok(f"Using verified {dest.name}")
            if _gui:
                _gui.set_progress_percent(100)
            return
        if preserve_failed:
            raise RetainedDownloadError(f"Existing archive retained at {dest}: {reason}")
        safe_unlink(dest)

    if partial.is_file() and expected_size_i and partial.stat().st_size > expected_size_i:
        if preserve_failed:
            raise RetainedDownloadError(f"Oversized partial download retained at {partial}")
        safe_unlink(partial)

    if _gui:
        _gui.set_progress_percent(0)

    # GitHub release assets support byte ranges.  Use a small number of
    # segments so low-end machines get better throughput without creating a
    # large CPU, memory, or connection burden.  The normal resumable stream
    # below remains available when a CDN/proxy does not honor ranges.
    parallel_parts = partial.with_name(partial.name + ".parts")
    if expected_size_i >= 256 * 1024 * 1024 and "github.com" in url.lower():
        try:
            status(f"Downloading {dest.name} from GitHub using parallel ranges...")
            _parallel_range_download(
                url,
                partial,
                expected_size=expected_size_i,
                display_name=dest.name,
                timeout=timeout,
            )
            verified, reason = _download_matches_expectations(
                partial,
                expected_size_i,
                expected_hash,
            )
            if not verified:
                if preserve_failed:
                    raise RetainedDownloadError(f"Downloaded archive retained at {partial}: {reason}")
                safe_unlink(partial)
                raise OSError(reason)
            if not safe_replace_file(partial, dest):
                raise OSError(f"Could not replace '{partial}' with '{dest}'")
            safe_rmtree(parallel_parts)
            if _gui:
                _gui.clear_platformio_progress_block()
                _gui.set_progress_percent(100)
            ok(f"Saved and verified {dest.name}")
            return
        except RetainedDownloadError:
            raise
        except _RangeDownloadUnsupported as exc:
            # Keep the same GitHub URL and use the existing resumable stream.
            # This is a protocol compatibility path, not a source fallback.
            if not preserve_failed:
                safe_rmtree(parallel_parts)
            last_error = exc
            status(f"GitHub range download unavailable; continuing {dest.name} with a resumable stream...")
        except Exception as exc:
            # Preserve completed range checkpoints so a later invocation can
            # resume them.  The single-stream retry loop remains the safety net.
            last_error = exc
            warn(f"Parallel download interrupted ({exc}); continuing {dest.name} with resumable stream...")
            _record_bootstrap_log("WARN", f"Parallel download of {dest.name} interrupted: {exc}")
            if _gui:
                _gui.clear_platformio_progress_block()

    try:
        for attempt in range(1, max(1, attempts) + 1):
            resume_from = partial.stat().st_size if partial.is_file() else 0
            try:
                if attempt == 1:
                    if resume_from:
                        status(f"Resuming {dest.name} from {resume_from / 1048576:.1f} MB...")
                    else:
                        status(f"Downloading {dest.name}...")
                else:
                    status(f"Retrying {dest.name} ({attempt}/{attempts}) — keeping partial download...")

                headers = {
                    "User-Agent": "MCU-Flasher-by-Naph/1.0 (Windows; ESP32 bootstrap)",
                    "Accept": "*/*",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                }
                if resume_from > 0:
                    headers["Range"] = f"bytes={resume_from}-"

                request = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    status_code = int(getattr(response, "status", response.getcode()) or 200)
                    content_range = str(response.headers.get("Content-Range", "") or "")

                    # A correct resume must be HTTP 206 and start exactly at the
                    # local partial length. If a CDN ignores Range (HTTP 200),
                    # safely restart this response from byte zero instead.
                    write_mode = "ab" if resume_from > 0 and status_code == 206 else "wb"
                    if preserve_failed and resume_from > 0 and write_mode == "wb":
                        raise RetainedDownloadError(f"Server ignored resume; existing partial retained at {partial}")
                    base_received = resume_from if write_mode == "ab" else 0
                    if write_mode == "ab":
                        match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", content_range, re.IGNORECASE)
                        if match and int(match.group(1)) != resume_from:
                            raise OSError(
                                f"server resumed at byte {match.group(1)} instead of {resume_from}"
                            )

                    response_length = int(response.headers.get("Content-Length", "0") or 0)
                    response_total = 0
                    range_match = re.search(r"/(\d+)$", content_range)
                    if range_match:
                        response_total = int(range_match.group(1))
                    elif response_length:
                        response_total = base_received + response_length
                    total = expected_size_i or response_total

                    # Enforce per-read socket timeout so a mid-stream
                    # CDN stall cannot block this thread forever.
                    try:
                        _raw_sock = response.fp.raw._sock if hasattr(response.fp, 'raw') else None
                        if _raw_sock is not None:
                            _raw_sock.settimeout(_DOWNLOAD_STALL_TIMEOUT_SECONDS)
                            try:
                                import socket as _socket
                                _raw_sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_RCVBUF, 1024 * 1024)
                                _raw_sock.setsockopt(_socket.IPPROTO_TCP, _socket.TCP_NODELAY, 1)
                            except Exception:
                                pass
                    except Exception:
                        pass

                    with open(partial, write_mode, buffering=512 * 1024) as output:
                        received = base_received
                        start_time = time.time()
                        last_update_time = 0.0
                        while True:
                            try:
                                block = response.read(256 * 1024)
                            except (TimeoutError, OSError) as read_exc:
                                raise OSError(
                                    f"download stalled "
                                    f"({_DOWNLOAD_STALL_TIMEOUT_SECONDS}s with no data "
                                    f"at {received} of {total or '?'} bytes)"
                                ) from read_exc
                            if not block:
                                break
                            output.write(block)
                            received += len(block)

                            now = time.time()
                            if _gui and (now - last_update_time >= 0.15 or (total and received >= total)):
                                last_update_time = now
                                elapsed = now - start_time
                                speed_bps = (received - base_received) / elapsed if elapsed > 0 else 0
                                if speed_bps >= 1024 * 1024:
                                    speed_str = f"{speed_bps / (1024 * 1024):.2f} MB/s"
                                else:
                                    speed_str = f"{speed_bps / 1024:.1f} KB/s"

                                if total > 0:
                                    pct = min(99.0, (received / total) * 100.0)
                                    filled = int(pct / 100.0 * 50)
                                    bar = "▰" * filled + "▱" * (50 - filled)
                                    rec_mb = received / (1024 * 1024)
                                    tot_mb = total / (1024 * 1024)
                                    remaining_bytes = max(0, total - received)
                                    eta_sec = int(remaining_bytes / speed_bps) if speed_bps > 1024 else 0
                                    eta_str = f" • ETA {eta_sec // 60}m {eta_sec % 60:02d}s" if eta_sec > 0 else ""
                                    progress_block = (
                                        f"  Downloading {dest.name}...\n"
                                        f"  {bar}  {pct:5.1f}% ({rec_mb:.2f} MB / {tot_mb:.2f} MB) • {speed_str}{eta_str}"
                                    )
                                    _gui.set_progress_percent(pct)
                                    _gui.set_status(f"Downloading {dest.name}... {rec_mb:.1f}/{tot_mb:.1f} MB ({pct:.1f}%) • {speed_str}{eta_str}")
                                else:
                                    rec_mb = received / (1024 * 1024)
                                    progress_block = (
                                        f"  Downloading {dest.name}...\n"
                                        f"  {rec_mb:.2f} MB downloaded • {speed_str}"
                                    )
                                    _gui.start_busy()
                                    _gui.set_status(f"Downloading {dest.name}... {rec_mb:.1f} MB • {speed_str}")

                                _gui.update_platformio_progress_block(progress_block)
                        output.flush()

                    if _gui:
                        _gui.clear_platformio_progress_block()

                # If the server advertised a complete size, treat an early EOF
                # as an interrupted request and retain the partial for Range retry.
                current_size = partial.stat().st_size if partial.is_file() else 0
                final_total = expected_size_i or response_total
                if final_total and current_size != final_total:
                    raise OSError(f"incomplete download ({current_size} of {final_total} bytes)")
                if current_size <= 0:
                    raise OSError("download produced an empty file")

                verified, reason = _download_matches_expectations(
                    partial,
                    expected_size_i,
                    expected_hash,
                )
                if not verified:
                    # A hash mismatch is not resumable: the accumulated bytes
                    # are wrong, so discard them and retry cleanly.
                    if "SHA-256 mismatch" in reason:
                        if preserve_failed:
                            raise RetainedDownloadError(f"Invalid partial retained at {partial}: {reason}")
                        safe_unlink(partial)
                    raise OSError(reason)

                if not safe_replace_file(partial, dest):
                    raise OSError(f"Could not replace '{partial}' with '{dest}'")
                if not preserve_failed:
                    safe_rmtree(parallel_parts)
                if _gui:
                    _gui.clear_platformio_progress_block()
                    _gui.set_progress_percent(100)
                ok(f"Saved and verified {dest.name}" if (expected_size_i or expected_hash) else f"Saved to {dest.name}")
                return

            except urllib.error.HTTPError as exc:
                last_error = exc
                exc.close()
                # HTTP 416 can mean the partial already reached the expected
                # length. Verify before throwing away potentially complete data.
                if exc.code == 416 and partial.is_file():
                    verified, _ = _download_matches_expectations(partial, expected_size_i, expected_hash)
                    if verified:
                        if not safe_replace_file(partial, dest):
                            raise OSError(f"Could not replace '{partial}' with '{dest}'")
                        if not preserve_failed:
                            safe_rmtree(parallel_parts)
                        if _gui:
                            _gui.clear_platformio_progress_block()
                            _gui.set_progress_percent(100)
                        ok(f"Saved and verified {dest.name}")
                        return
                    if preserve_failed:
                        raise RetainedDownloadError(f"Unusable resume data retained at {partial}")
                    safe_unlink(partial)
            except RetainedDownloadError:
                raise
            except Exception as exc:
                last_error = exc

            if attempt < attempts:
                # 1, 3, 7, 12... seconds: long enough for a throttled/CDN route
                # to recover without making the bootstrap spin aggressively.
                delay = min(12, (2 ** attempt) - 1)
                time.sleep(delay)

        if preserve_failed:
            raise RuntimeError(f"Download failed after resumable retries; partial/checkpoint files retained: {partial}: {last_error}")

        # urllib is the most portable path, but Windows ships curl on supported
        # releases. A second HTTP/TLS implementation handles machines where
        # urllib repeatedly sees RemoteDisconnected on GitHub release assets.
        try:
            status(f"Python download was interrupted repeatedly; trying system curl for {dest.name}...")
            _curl_resume_download(
                url,
                partial,
                timeout=timeout,
                expected_size=expected_size_i,
            )
            verified, reason = _download_matches_expectations(partial, expected_size_i, expected_hash)
            if not verified:
                safe_unlink(partial)
                raise OSError(reason)
            if not safe_replace_file(partial, dest):
                raise OSError(f"Could not replace '{partial}' with '{dest}'")
            safe_rmtree(parallel_parts)
            if _gui:
                _gui.clear_platformio_progress_block()
                _gui.set_progress_percent(100)
            ok(f"Saved and verified {dest.name}" if (expected_size_i or expected_hash) else f"Saved to {dest.name}")
            return
        except Exception as curl_exc:
            last_error = RuntimeError(f"urllib: {last_error}; curl: {curl_exc}")

    finally:
        if _gui:
            _gui.clear_platformio_progress_block()
            _gui.stop_busy(restore_step=True)

    # Keep a valid-looking partial so a later app launch can continue it. Only
    # corrupt hash data and cross-source switches explicitly delete .part.
    raise RuntimeError(f"download failed after resumable retries: {last_error}")


# ── pip install helper (quiet output + drives the progress bar) ─────
_LAST_PIP_ERROR = ""


def _run_pip_install(
    args: list,
    quiet_ok_msg: str | None = None,
    timeout: int = 180,
    use_cache: bool = True,
    only_binary: bool = False,
    progress_start: int | float | None = None,
    progress_end: int | float | None = None,
    line_callback=None,
) -> bool:
    """Run one quiet pip transaction and optionally report live output phases.

    pip's raw text is never appended to the normal GUI log.  ``line_callback``
    receives each pip output line so the dependency table can update its old
    30-cell progress bars without exposing resolver noise to the user.
    """
    global _LAST_PIP_ERROR
    from src.modules.bootstrap_pip_monitor import PipCleanupError

    if _gui:
        if progress_start is not None:
            _gui.set_progress_percent(progress_start)
        busy_cap = progress_end if progress_end is not None else 92
        _gui.start_busy(progress_start, busy_cap)

    target_py = _get_target_python()
    cmd = [
        str(target_py),
        "-m",
        "pip",
        "install",
        *args,
        "--disable-pip-version-check",
        "--prefer-binary",
        "--upgrade-strategy",
        "only-if-needed",
        "--retries",
        "3",
        "--timeout",
        "30",
        "--progress-bar",
        "off",
        "--no-input",
    ]
    if not use_cache:
        cmd.append("--no-cache-dir")
    if only_binary:
        cmd.extend(["--only-binary", ":all:"])

    try:
        from src.modules import bootstrap_pip_monitor
        from src.modules.windows_tool_paths import pip_environment

        def _install_line(line):
            if line_callback is not None:
                line_callback(line)
                return
            low = line.strip().lower()
            if low.startswith("installing collected packages:") or low.startswith("successfully installed"):
                status(line.strip())
            elif any(low.startswith(prefix) for prefix in
                     ("collecting ", "downloading ", "using cached ", "running setup.py", "building wheel")):
                status(f"  {line.strip()}")

        result = bootstrap_pip_monitor.run(
            cmd, env=pip_environment(), timeout=timeout,
            cancelled=lambda: bool(_gui and getattr(_gui, "_closed", False)),
            on_line=_install_line,
            log_path=SCRIPT_DIR / "logs" / "bootstrap_pip.log",
            label="pip install",
            on_cleanup_failure=lambda detail: _record_bootstrap_log(
                "FAIL", f"Python install: cleanup incomplete; setup is waiting for owned writers to stop: {detail}"),
        )
        _record_bootstrap_log("OK" if result.ok else "WARN", f"Python install: {result.summary}")
        if result.ok:
            _LAST_PIP_ERROR = ""
            if _gui and progress_end is not None:
                _gui.set_progress_percent(progress_end)
            if quiet_ok_msg:
                ok(quiet_ok_msg)
            return True

        if result.reason != "completed":
            _LAST_PIP_ERROR = f"pip {result.summary}"
        else:
            lines = [line.strip() for line in result.output.splitlines() if line.strip()]
            error_lines = [line for line in lines if line.lower().startswith("error:")]
            detail = error_lines[-1] if error_lines else (lines[-1] if lines else "")
            _LAST_PIP_ERROR = f"{detail + '; ' if detail else ''}{result.summary}"
        return False
    except PipCleanupError as exc:
        _LAST_PIP_ERROR = str(exc)
        raise
    except Exception as exc:
        _LAST_PIP_ERROR = f"pip could not start: {exc}"
        _record_bootstrap_log("WARN", "Python install could not start; no package transaction completed.")
        return False
    finally:
        if _gui:
            _gui.stop_busy(restore_step=False)


# Arduino CLI cache shared with the main GUI.
ARDUINO_CLI_CACHE_FILE = (
    SCRIPT_DIR / "src" / "dbs" / "arduino_cli_path.txt"
    if (SCRIPT_DIR / "src" / "dbs" / "arduino_cli_path.txt").exists() or not (SCRIPT_DIR / "arduino_cli_path.txt").exists()
    else SCRIPT_DIR / "arduino_cli_path.txt"
)


def _cache_arduino_cli_path(path: str) -> None:
    """Persist a known-good arduino-cli path so mcu_flash_gui.py finds it instantly."""
    try:
        ARDUINO_CLI_CACHE_FILE.write_text(path, encoding="utf-8")
    except Exception:
        pass


def _search_arduino_cli_install_dirs() -> str | None:
    """
    Look in every directory arduino-cli's Windows MSI is known to install
    into. The MSI's default target has varied across releases (plain
    Program Files vs. a per-user LOCALAPPDATA\\Programs folder), so a
    single hardcoded path isn't reliable — check them all.
    """
    if sys.platform != "win32":
        return None

    candidates = [
        r"C:\Program Files\Arduino CLI\arduino-cli.exe",
        r"C:\Program Files (x86)\Arduino CLI\arduino-cli.exe",
    ]

    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        candidates += [
            str(Path(local_app) / "Programs" / "Arduino CLI" / "arduino-cli.exe"),
            str(Path(local_app) / "Arduino CLI" / "arduino-cli.exe"),
            str(Path(local_app) / "Programs" / "arduino-cli" / "arduino-cli.exe"),
        ]

    for p in candidates:
        if Path(p).exists():
            return p

    # Last resort: ask Windows Installer directly where it put the product.
    # The MSI registers an install location under the uninstall registry
    # key even when the app isn't on PATH or in a "standard" folder.
    try:
        import winreg
        uninstall_roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        for hive, subkey in uninstall_roots:
            try:
                key = winreg.OpenKey(hive, subkey)
            except OSError:
                continue
            for i in range(winreg.QueryInfoKey(key)[0]):
                try:
                    sub_name = winreg.EnumKey(key, i)
                    sub = winreg.OpenKey(key, sub_name)
                    name = winreg.QueryValueEx(sub, "DisplayName")[0]
                    if "arduino cli" not in name.lower():
                        continue
                    install_loc = winreg.QueryValueEx(sub, "InstallLocation")[0]
                    exe = Path(install_loc) / "arduino-cli.exe"
                    if exe.exists():
                        return str(exe)
                except OSError:
                    continue
    except Exception:
        pass

    return None


def find_arduino_cli() -> str | None:
    """Check if Arduino-CLI is already available."""
    # Fastest path: a location either bootstrap or the GUI already confirmed.
    if ARDUINO_CLI_CACHE_FILE.exists():
        try:
            cached = ARDUINO_CLI_CACHE_FILE.read_text(encoding="utf-8").strip()
            if cached and Path(cached).exists():
                return cached
        except Exception:
            pass
        # This cache stores an absolute path and is commonly stale after a
        # project copy. Remove only this known app-owned marker so discovery
        # can continue without carrying the old account/machine path forward.
        safe_unlink(ARDUINO_CLI_CACHE_FILE)

    cli = shutil.which("arduino-cli")
    if cli:
        return cli

    cli = _search_arduino_cli_install_dirs()
    if cli:
        return cli
    return None


def _arduino_cli_msi_url(version: str | None = None) -> str:
    """
    Return the direct GitHub download URL for the Windows arduino-cli MSI.

    If *version* is None the /latest/ redirect is used, which always
    resolves to the newest release without needing to know the tag up-front.
    Architecture is detected at runtime: arm64 gets the ARM64 build,
    everything else gets the 64-bit x86 build (the vast majority of PCs).
    """
    import platform
    import urllib.request
    machine = platform.machine().lower()
    if machine == "arm64":
        arch_label = "Windows_ARM64"
    else:
        arch_label = "Windows_64bit"

    if not version:
        try:
            req = urllib.request.Request(
                "https://api.github.com/repos/arduino/arduino-cli/releases/latest",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                version = data.get("tag_name", "").lstrip("v")
        except Exception:
            pass

    if version:
        v = version.lstrip("v")
        return (
            f"https://github.com/arduino/arduino-cli/releases/download/"
            f"v{v}/arduino-cli_{v}_{arch_label}.msi"
        )
    else:
        return (
            f"https://github.com/arduino/arduino-cli/releases/download/"
            f"v1.5.1/arduino-cli_1.5.1_{arch_label}.msi"
        )


def _refresh_bundled_msi(version: str | None = None) -> bool:
    """
    Download the latest (or a specific) arduino-cli MSI into
    SCRIPT_DIR/installers/arduino-cli.msi, replacing whatever is there.

    Returns True on success, False on any network/IO error.
    This keeps the bundled installer in sync so the next fresh-machine
    install gets the current version without a separate manual download.
    """
    msi_dir  = SCRIPT_DIR / "installers"
    msi_path = msi_dir / "arduino-cli.msi"
    url      = _arduino_cli_msi_url(version)

    try:
        msi_dir.mkdir(parents=True, exist_ok=True)
        status(f"Refreshing bundled MSI from GitHub{' v' + version if version else ' (latest)'}...")
        status(f"  {DIM}{url}{RESET}")
        _download_file(url, msi_path)
        if not _is_valid_msi(msi_path):
            raise RuntimeError("downloaded file is not a valid MSI package")
        ok(f"Bundled MSI updated → {msi_path.name}")
        return True
    except Exception as e:
        warn(f"Could not refresh bundled MSI: {e}")
        return False


def _is_valid_msi(path: Path) -> bool:
    """Reject empty, partial, or non-MSI downloads before invoking msiexec."""
    try:
        # MSI files are OLE compound documents and begin with this signature.
        if not path.is_file() or path.stat().st_size <= 1024 * 1024:
            return False
        with path.open("rb") as installer_file:
            return installer_file.read(8) == bytes.fromhex("D0CF11E0A1B11AE1")
    except OSError:
        return False


def _is_valid_exe(path: Path) -> bool:
    """Reject a truncated or substituted Windows executable before running it."""
    try:
        if not path.is_file() or path.stat().st_size < 64 * 1024:
            return False
        with path.open("rb") as installer_file:
            return installer_file.read(2) == b"MZ"
    except OSError:
        return False


_MSIEXEC_ERROR_CODES = {
    -2: "The Administrator permission (UAC) prompt was declined.",
    -1: "Could not launch or elevate msiexec.",
    5: "Access denied — the install needs to run elevated (as Administrator).",
    1601: "Windows Installer service could not be accessed.",
    1602: "User cancelled the installation.",
    1603: "Fatal error during installation (often: already installed, or a locked file).",
    1618: "Another installation is already in progress. Wait for it to finish and retry.",
    1619: "The installation package could not be opened — the .msi file may be missing or corrupt.",
    1620: "The installation package could not be opened — invalid or damaged .msi.",
    1622: "Windows Installer could not open its diagnostic log file.",
    1633: "This installation package is not supported on this platform (check 32-bit vs 64-bit / ARM64).",
    3010: "Install succeeded but a reboot is required to finish.",
}


_LAST_ARDUINO_CLI_ERROR = ""


def _prompt_ledger():
    """What this user was already asked to allow; explicit setup starts it afresh."""
    from src.modules.windows_components import LEDGER_NAME, PromptLedger
    return PromptLedger(_user_startup_state_dir() / LEDGER_NAME)


def _component_installer(component: str) -> str:
    """The installer a permission question would be about."""
    from src.modules.windows_components import installer_fingerprint
    if component == "cp210x":
        return installer_fingerprint(_cp210x_installer())
    if component == "ch34x":
        installer = _ch34x_installer()
        return installer_fingerprint(installer) if installer is not None else ""
    return ""       # One question for Arduino CLI and Node.js, whatever their version.


def get_last_arduino_cli_error() -> str:
    """Return the reason the most recent ensure_arduino_cli() call failed, if any."""
    return _LAST_ARDUINO_CLI_ERROR


def _new_msi_log_path() -> Path | None:
    """Return a unique, writable MSI log path without sharing another run's log.

    A fixed ``%TEMP%\\arduino_cli_msi_install.log`` can be locked, read-only,
    or owned by a different elevated launch. Windows Installer then aborts
    before it even evaluates the MSI with exit code 1622.
    """
    import tempfile
    import uuid

    try:
        log_dir = Path(tempfile.gettempdir()) / "mcu_flasher_msi_logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        probe = log_dir / f".write-probe-{os.getpid()}-{uuid.uuid4().hex}"
        probe.write_text("ok", encoding="ascii")
        probe.unlink(missing_ok=True)
        return log_dir / f"arduino-cli-{os.getpid()}-{uuid.uuid4().hex}.log"
    except Exception:
        return None


def _run_msiexec(args: list[str], component: str = "") -> tuple[int, str]:
    """
    Run msiexec with a verbose log file and return (exit_code, log_tail).

    On Windows this launches msiexec via ShellExecuteEx with the "runas"
    verb, which triggers the real UAC consent prompt. This matters because
    bootstrap/the GUI run hidden via pythonw.exe — a plain subprocess.run()
    call has no interactive desktop for Windows to silently elevate against,
    so an install that needs admin rights fails with Access Denied (return 5)
    and a rollback instead of ever prompting the user.
    """
    log_path = _new_msi_log_path()
    full_args = list(args)
    if log_path:
        full_args.extend(["/L*V", str(log_path)])

    def _launch(msi_args: list[str]) -> int:
        if sys.platform == "win32":
            return _shell_execute_elevated_wait("msiexec", msi_args, component=component)
        result = subprocess.run(
            ["msiexec", *msi_args],
            capture_output=True,
            text=True,
        )
        return result.returncode

    try:
        code = _launch(full_args)
    except PermissionError as e:
        if str(e).startswith("UAC_"):
            return -2, "The Administrator permission prompt (UAC) was declined."
        return -1, str(e)
    except Exception as e:
        return -1, f"Could not launch msiexec: {e}"

    log_warning = ""
    if code == 1622 and log_path:
        # Logging is diagnostic-only. Do not let a blocked/invalid Temp log
        # make the Arduino CLI installer unusable; retry the same MSI once
        # without /L*V using the already-approved process token.
        log_warning = "Windows Installer could not open its log; retried once without diagnostic logging."
        try:
            code = _launch(list(args))
        except PermissionError as e:
            if str(e).startswith("UAC_"):
                return -2, "The Administrator permission prompt (UAC) was declined."
            return -1, str(e)
        except Exception as e:
            return -1, f"Could not retry msiexec without logging: {e}"

    log_tail = ""
    try:
        if log_path and log_path.exists():
            text = log_path.read_text(encoding="utf-16", errors="replace")
            # Pull out the lines that actually explain the failure rather than
            # dumping the whole (often huge) verbose log.
            interesting = [
                ln.strip() for ln in text.splitlines()
                if ("error" in ln.lower() or "return value 3" in ln.lower())
                and ln.strip()
            ]
            log_tail = "\n".join(interesting[-8:])
    except Exception:
        pass

    if log_warning:
        log_tail = "\n".join(part for part in (log_warning, log_tail) if part)

    return code, log_tail


def _is_process_elevated() -> bool:
    """Return True when the current Windows process already has an elevated token."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _shell_execute_elevated_wait(exe: str, args: list[str], timeout: float = 300.0,
                                 component: str = "") -> int:
    """
    Launch exe with args via ShellExecuteEx(verb='runas') so Windows shows
    the UAC consent prompt, then block until it exits and return its exit
    code.

    Raises PermissionError (message prefixed "UAC_DECLINED:") if the user
    clicked "No" on the elevation prompt, or OSError for any other failure
    to even launch the elevated process. A named component asks only while its
    question is open (``UAC_SETTLED:``), so no start repeats a declined prompt.
    """
    import ctypes
    from ctypes import wintypes

    # A first-run privileged helper may already be elevated.  In that case
    # launch the child directly so Windows does not show a second UAC prompt.
    if sys.platform == "win32" and _is_process_elevated():
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                [exe, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            try:
                return proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except Exception:
                    pass
                return 1
        except Exception as exc:
            raise OSError(f"Could not launch elevated child {exe}: {exc}") from exc

    ledger = _prompt_ledger() if component else None
    installer = _component_installer(component) if component else ""
    if ledger is not None:
        settled = ledger.settled(component, installer)
        if settled:
            raise PermissionError(f"UAC_SETTLED: permission for {component} was already asked ({settled}); "
                                  "run Setup with --repair to be asked again.")
        ledger.record(component, "asked", installer)

    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SW_HIDE = 0

    class SHELLEXECUTEINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", ctypes.c_ulong),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hKeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    params = subprocess.list2cmdline(args)
    sei = SHELLEXECUTEINFO()
    sei.cbSize = ctypes.sizeof(SHELLEXECUTEINFO)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS
    sei.hwnd = None
    sei.lpVerb = "runas"
    sei.lpFile = exe
    sei.lpParameters = params
    sei.lpDirectory = None
    sei.nShow = SW_HIDE
    sei.hInstApp = None

    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.windll.kernel32.GetLastError()
        ERROR_CANCELLED = 1223
        if err == ERROR_CANCELLED:
            if ledger is not None:
                ledger.record(component, "declined", installer)
            raise PermissionError(
                "UAC_DECLINED: the elevation (Administrator) prompt was declined."
            )
        if ledger is not None:
            ledger.record(component, "failed", installer)
        raise OSError(f"ShellExecuteEx failed to launch {exe} (Win32 error {err}).")

    WAIT_TIMEOUT = 0x00000102
    result = ctypes.windll.kernel32.WaitForSingleObject(sei.hProcess, int(timeout * 1000))
    if result == WAIT_TIMEOUT:
        ctypes.windll.kernel32.TerminateProcess(sei.hProcess, 1)
        ctypes.windll.kernel32.CloseHandle(sei.hProcess)
        if ledger is not None:
            ledger.record(component, "failed", installer)
        return 1

    exit_code = wintypes.DWORD()
    ctypes.windll.kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(exit_code))
    ctypes.windll.kernel32.CloseHandle(sei.hProcess)
    if ledger is not None:
        # An installer that answered is not run again by itself: the component
        # check decides whether it worked, and repair is the way to repeat it.
        ledger.record(component, "failed" if exit_code.value else "done", installer)
    return exit_code.value


def _run_arduino_cli_msi(msi_path: Path) -> bool:
    """
    Run msiexec silently on the given MSI. Returns True on success.

    If the install fails with 1603 (the generic "fatal error" code — most
    often meaning Windows Installer already has this product registered
    even though the actual files are missing or damaged), automatically
    retry as a repair install before giving up. That single retry resolves
    the large majority of real-world 1603s without any user action.
    """
    global _LAST_ARDUINO_CLI_ERROR
    if _is_process_elevated():
        status("Running Arduino-CLI installer with existing Administrator permission...")
    else:
        status("Running Arduino-CLI installer (requesting Administrator permission if needed)...")

    code, detail = _run_msiexec(["/i", str(msi_path), "/quiet", "/norestart"], "arduino_cli")

    if code == 0:
        return True
    if code == 3010:
        warn("arduino-cli installed, but Windows wants a reboot to finish cleanly.")
        return True
    if code == -2:
        _LAST_ARDUINO_CLI_ERROR = (
            "The install needs Administrator permission. A Windows prompt should have "
            "appeared asking to allow this — please click 'Yes' when it shows up, then "
            "try again."
        )
        fail(_LAST_ARDUINO_CLI_ERROR)
        return False

    if code == 1603:
        warn("Install failed (1603) — product may already be registered with missing "
             "files. Retrying as a repair install...")
        # /fa = reinstall all files regardless of checksum/version, fixing the
        # "registered but files gone" case without needing a manual uninstall first.
        repair_code, repair_detail = _run_msiexec(["/fa", str(msi_path), "/quiet", "/norestart"], "arduino_cli")
        if repair_code in (0, 3010):
            ok("Repair install succeeded.")
            return True
        detail = repair_detail or detail
        code = repair_code if repair_code not in (0,) else code

    reason = _MSIEXEC_ERROR_CODES.get(code, "Unknown msiexec error.")
    _LAST_ARDUINO_CLI_ERROR = f"msiexec exit code {code}: {reason}"
    if detail:
        _LAST_ARDUINO_CLI_ERROR += f"\n{detail[:800]}"
    if code == 1603:
        _LAST_ARDUINO_CLI_ERROR += (
            "\n\nA repair install was attempted and also failed. Windows Installer "
            "likely still has an old arduino-cli registration pointing at files that "
            "no longer exist. Fix: open 'Add or Remove Programs', search for "
            "'Arduino CLI', remove it if listed, then retry. If it's not listed there, "
            "check Task Manager / antivirus isn't holding arduino-cli.exe locked, "
            "close it, and retry."
        )
    fail(f"msiexec failed (exit code {code}): {reason}")
    if detail:
        fail(f"  msiexec log: {detail[:800]}")
    return False


def _install_arduino_cli_for_user(version: str = "") -> bool:
    """Unpack the official CLI for this account, without any permission prompt."""
    if sys.platform != "win32":
        return False
    from src.modules import windows_components
    try:
        version = version or _arduino_cli_latest_version() or ""
        if not version:
            warn("The current Arduino CLI version could not be read.")
            return False
        status(f"Installing Arduino CLI {version} for this account...")
        path = windows_components.install_arduino_cli_for_user(
            version, download=lambda url, target, digest: _download_file(url, target, expected_sha256=digest))
    except Exception as exc:
        warn(f"Arduino CLI could not be installed for this account: {exc}")
        return False
    if not _arduino_cli_version_of(str(path)):
        warn(f"The Arduino CLI at {path} did not start.")
        return False
    _cache_arduino_cli_path(str(path))
    return True


def _install_arduino_cli_with_winget() -> bool:
    """Let winget install the CLI while this process already has permission."""
    from src.modules import windows_components
    status("Installing Arduino CLI with winget...")
    installed, detail = windows_components.winget_install("arduino_cli")
    if not installed:
        warn(f"winget did not install Arduino CLI ({detail}).")
    return installed and find_arduino_cli() is not None


def _working_arduino_cli() -> str | None:
    """The first Arduino-CLI that answers ``version``: an interrupted download only looks installed."""
    for cli in (find_arduino_cli(), _user_arduino_cli(), _search_arduino_cli_install_dirs()):
        if _arduino_cli_version_of(cli):
            return cli
    return None


def ensure_arduino_cli() -> bool:
    """
    Prepare only the Arduino CLI executable; exact selected cores use the worker.

    Priority:
      1. Already on PATH / known install dirs → nothing to do.
      2. winget, when Setup already has Administrator permission.
      3. The official ZIP for this account only, checked against Arduino's checksums.
      4. The MSI in installers/ (downloaded when absent), which needs permission.
    """
    global _LAST_ARDUINO_CLI_ERROR
    _LAST_ARDUINO_CLI_ERROR = ""

    cli = _working_arduino_cli()
    if cli:
        ok("Arduino-CLI is already installed")
        _cache_arduino_cli_path(cli)
        return True

    section("Installing Arduino-CLI")
    if broken := find_arduino_cli():
        warn(f"Arduino-CLI at {broken} does not run; installing a working copy.")
    if (_is_process_elevated() and _install_arduino_cli_with_winget()) or _install_arduino_cli_for_user():
        cli = _working_arduino_cli()
        if cli:
            ok(f"Arduino-CLI installed successfully: {cli}")
            _cache_arduino_cli_path(cli)
            return True

    msi_path = SCRIPT_DIR / "installers" / "arduino-cli.msi"

    if not _is_valid_msi(msi_path):
        warn("Bundled MSI is missing or invalid — preparing latest from GitHub...")
        if not _refresh_bundled_msi():          # download into installers/
            _LAST_ARDUINO_CLI_ERROR = (
                "Could not prepare arduino-cli installer. "
                "Check your internet connection or place arduino-cli.msi "
                f"in {SCRIPT_DIR / 'installers'}."
            )
            fail(_LAST_ARDUINO_CLI_ERROR)
            return False

    if not _run_arduino_cli_msi(msi_path):
        # _LAST_ARDUINO_CLI_ERROR already set by _run_arduino_cli_msi with the real reason
        return False

    cli = _working_arduino_cli()
    if cli:
        ok(f"Arduino-CLI installed successfully: {cli}")
        _cache_arduino_cli_path(cli)
        return True
    else:
        _LAST_ARDUINO_CLI_ERROR = (
            "msiexec reported success, but arduino-cli.exe still couldn't be located "
            "afterward. It may have installed to a non-standard folder — try 'Manually "
            "locate' and browse to it, or check %LOCALAPPDATA%\\Programs and "
            "C:\\Program Files for an 'Arduino CLI' folder."
        )
        fail("Arduino-CLI installation finished but executable could not be found.")
        return False


# ── 5. CP210x Driver ─────────────────────────────────────────
_CP210X_SENTINEL = SCRIPT_DIR / "logs" / ".cp210x_installed"


def _get_machine_id() -> str:
    """Return a stable identifier for the current machine so sentinel files
    written on one device are not mistakenly accepted on another when the
    project folder is copied/deployed across machines."""
    import platform
    return platform.node()


def _cp210x_sentinel_valid() -> bool:
    """Return True only if the sentinel file exists AND was written on this
    same machine (checked via hostname stored inside the file)."""
    try:
        if not _CP210X_SENTINEL.exists():
            return False
        content = _CP210X_SENTINEL.read_text(encoding="utf-8", errors="replace")
        # The sentinel's first line is "machine:<hostname>"
        for line in content.splitlines():
            if line.startswith("machine:"):
                return line.split(":", 1)[1].strip() == _get_machine_id()
        # Legacy sentinel without a machine line — treat as invalid so the
        # check runs properly on this device.
        return False
    except Exception:
        return False


def _cp210x_driver_in_store() -> bool:
    """Check if a CP210x driver package is staged in the Windows Driver Store.
    DPInst-based installers stage the .inf into the store; the actual .sys
    is only extracted into System32\\drivers when a matching device is
    plugged in and the OS loads the driver. So this check covers the
    'installed but no device connected yet' case."""
    try:
        import winreg
        # Walk HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Setup\PnpLockdownFiles
        # and the OEM*.inf files in %SystemRoot%\INF for 'silabser'
        windir = os.environ.get("SystemRoot", "C:\\Windows")
        inf_dir = Path(windir) / "INF"
        if inf_dir.is_dir():
            for inf in inf_dir.glob("oem*.inf"):
                try:
                    text = inf.read_text(encoding="utf-8", errors="replace")
                    if "silabser" in text.lower():
                        return True
                except Exception:
                    continue
    except Exception:
        pass
    return False


def check_cp210x_driver() -> bool:
    """Check if the Silicon Labs CP210x VCP driver is installed, staged, or
    was previously installed successfully by this bootstrap."""
    if sys.platform != "win32":
        return True

    # Fast path: a previous bootstrap run on *this machine* confirmed the install
    if _cp210x_sentinel_valid():
        return True

    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\silabser")

        # Check if the service is marked for deletion
        try:
            delete_flag, _ = winreg.QueryValueEx(key, "DeleteFlag")
            if delete_flag == 1:
                winreg.CloseKey(key)
                return False
        except FileNotFoundError:
            pass

        try:
            driver_delete, _ = winreg.QueryValueEx(key, "DriverDelete")
            if driver_delete == 1:
                winreg.CloseKey(key)
                return False
        except FileNotFoundError:
            pass

        # Check if the driver binary file actually exists on disk
        sys_file_exists = False
        try:
            image_path, _ = winreg.QueryValueEx(key, "ImagePath")
            winreg.CloseKey(key)

            if image_path:
                resolved_path = image_path
                if resolved_path.lower().startswith(r"\systemroot"):
                    windir = os.environ.get("SystemRoot", "C:\\Windows")
                    resolved_path = resolved_path.replace(r"\SystemRoot", windir).replace(r"\systemroot", windir)
                elif resolved_path.lower().startswith("system32"):
                    windir = os.environ.get("SystemRoot", "C:\\Windows")
                    resolved_path = os.path.join(windir, resolved_path)

                resolved_path = os.path.expandvars(resolved_path)
                sys_file_exists = os.path.exists(resolved_path)
        except Exception:
            windir = os.environ.get("SystemRoot", "C:\\Windows")
            default_sys_file = os.path.join(windir, "System32", "drivers", "silabser.sys")
            sys_file_exists = os.path.exists(default_sys_file)

        if sys_file_exists:
            return True

        # Registry key exists but .sys is missing — this is normal when the
        # driver package was staged by DPInst but no CP210x device has been
        # connected yet (Windows only copies the .sys on first device plug).
        # Check the Driver Store for a staged .inf package.
        if _cp210x_driver_in_store():
            return True

        return False
    except FileNotFoundError:
        # Windows creates the service key with the first connected device, so a
        # staged or Windows Update driver can be present without one.
        return _cp210x_driver_in_store()


def _cp210x_installer() -> Path:
    import platform
    is_64bit = platform.machine().endswith("64") or sys.maxsize > 2**32
    return _find_installer_dir("CP210x") / ("CP210xVCPInstaller_x64.exe" if is_64bit else "CP210xVCPInstaller_x86.exe")


def ensure_cp210x() -> bool:
    """Make sure Silicon Labs CP210x VCP driver is installed."""
    if check_cp210x_driver():
        ok("CP210x driver is already installed")
        return True

    section("Installing CP210x Driver")
    installer = _cp210x_installer()

    if not _is_valid_exe(installer):
        fail(f"CP210x driver installer is missing or invalid: {installer}")
        return False

    status("Launching CP210x driver installer...")
    try:
        exit_code = None
        if sys.platform == "win32":
            # Run DPInst elevated and silently. Suppress dialogs using /q /se
            exit_code = _shell_execute_elevated_wait(str(installer), ["/q", "/se"], component="cp210x")
            # DPInst uses a bitfield return code:
            # - Bit 31 (0x80000000) is set on failure
            # - Other bits indicate successfully installed packages (e.g. exit code 1 or 2),
            #   copied packages (e.g. exit code 256), or reboot required (3010).
            is_success = False
            if exit_code in (0, 3010):
                is_success = True
            elif exit_code is not None and (exit_code & 0x80000000) == 0:
                is_success = True

            if not is_success:
                fail(f"CP210x installer exited with code {exit_code}.")
                return False
        else:
            proc = subprocess.run([str(installer)], check=True)
            exit_code = proc.returncode

        # Write sentinel so future bootstrap runs skip the installer.
        # DPInst stages the driver package into the Driver Store; the actual
        # .sys is only copied into System32\drivers when a CP210x device is
        # first plugged in, so check_cp210x_driver() may still return False
        # even after a fully successful install.
        try:
            _CP210X_SENTINEL.parent.mkdir(parents=True, exist_ok=True)
            _CP210X_SENTINEL.write_text(
                f"machine:{_get_machine_id()}\n"
                f"CP210x driver installer completed successfully (exit code {exit_code}).\n",
                encoding="utf-8",
            )
        except Exception:
            pass

        if check_cp210x_driver():
            ok("CP210x driver installed successfully")
            return True
        else:
            # Sentinel was written — next run will skip. Inform the user.
            ok("CP210x driver package staged successfully")
            status("The driver will activate automatically when a CP210x device is connected.")
            return True
    except Exception as e:
        fail(f"Failed to run CP210x driver installer: {e}")
        return False


# ── 6. CH34x (WCH) Driver ─────────────────────────────────────
_CH34X_SENTINEL = SCRIPT_DIR / "logs" / ".ch34x_installed"


def _ch34x_sentinel_valid() -> bool:
    """Return True only if the sentinel file exists AND was written on this
    same machine (checked via hostname stored inside the file)."""
    try:
        if not _CH34X_SENTINEL.exists():
            return False
        content = _CH34X_SENTINEL.read_text(encoding="utf-8", errors="replace")
        for line in content.splitlines():
            if line.startswith("machine:"):
                return line.split(":", 1)[1].strip() == _get_machine_id()
        return False
    except Exception:
        return False


def _ch34x_driver_in_store() -> bool:
    """Check if a CH34x driver package is staged in the Windows Driver Store.
    The WCH installer stages the .inf into the store; the actual .sys
    is only extracted into System32\\drivers when a matching device is
    plugged in and the OS loads the driver."""
    try:
        windir = os.environ.get("SystemRoot", "C:\\Windows")
        inf_dir = Path(windir) / "INF"
        if inf_dir.is_dir():
            for inf in inf_dir.glob("oem*.inf"):
                try:
                    text = inf.read_text(encoding="utf-8", errors="replace").lower()
                    if "ch341ser" in text or "wch" in text:
                        return True
                except Exception:
                    continue
    except Exception:
        pass
    return False


def check_ch34x_driver() -> bool:
    """Check if the WCH CH34x USB-serial driver is installed, staged, or
    was previously installed successfully by this bootstrap."""
    if sys.platform != "win32":
        return True

    # Fast path: a previous bootstrap run on *this machine* confirmed the install
    if _ch34x_sentinel_valid():
        return True

    try:
        import winreg
        # The WCH driver registers as CH341SER in the services registry
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\CH341SER")

        # Check if the service is marked for deletion
        try:
            delete_flag, _ = winreg.QueryValueEx(key, "DeleteFlag")
            if delete_flag == 1:
                winreg.CloseKey(key)
                return False
        except FileNotFoundError:
            pass

        try:
            driver_delete, _ = winreg.QueryValueEx(key, "DriverDelete")
            if driver_delete == 1:
                winreg.CloseKey(key)
                return False
        except FileNotFoundError:
            pass

        # Check if the driver binary file actually exists on disk
        sys_file_exists = False
        try:
            image_path, _ = winreg.QueryValueEx(key, "ImagePath")
            winreg.CloseKey(key)

            if image_path:
                resolved_path = image_path
                if resolved_path.lower().startswith(r"\systemroot"):
                    windir = os.environ.get("SystemRoot", "C:\\Windows")
                    resolved_path = resolved_path.replace(r"\SystemRoot", windir).replace(r"\systemroot", windir)
                elif resolved_path.lower().startswith("system32"):
                    windir = os.environ.get("SystemRoot", "C:\\Windows")
                    resolved_path = os.path.join(windir, resolved_path)

                resolved_path = os.path.expandvars(resolved_path)
                sys_file_exists = os.path.exists(resolved_path)
        except Exception:
            windir = os.environ.get("SystemRoot", "C:\\Windows")
            default_sys_file = os.path.join(windir, "System32", "drivers", "ch341ser.sys")
            sys_file_exists = os.path.exists(default_sys_file)

        if sys_file_exists:
            return True

        # Registry key exists but .sys is missing — check Driver Store
        if _ch34x_driver_in_store():
            return True

        return False
    except FileNotFoundError:
        pass

    # Some WCH driver versions register under a different service name
    try:
        import winreg
        for alt_svc in ("CH341S64", "CH343SER", "CH341SER_A64", "CH343SER_A64", "WCHseries"):
            try:
                key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{alt_svc}")
                winreg.CloseKey(key)
                return True
            except FileNotFoundError:
                continue
    except Exception:
        pass

    # Final fallback: check driver store even without a service key
    if _ch34x_driver_in_store():
        return True

    return False


def _ch34x_installer() -> Path | None:
    """The bundled CH34x installer, whatever its spelling, or None."""
    driver_dir = _find_installer_dir("CH34x")
    if not driver_dir.is_dir():
        return None
    for path in (driver_dir / "CH341SER.EXE", driver_dir / "ch341ser.exe", *sorted(driver_dir.glob("*.exe"))):
        if _is_valid_exe(path):
            return path
    return None


def _ch34x_installer_available() -> bool:
    """Return True if a valid CH34x installer EXE is bundled with this deployment."""
    return _ch34x_installer() is not None


def ensure_ch34x() -> bool:
    """Make sure WCH CH34x USB-serial driver is installed.

    Gracefully skips when the ``installers/CH34x/`` directory is absent from
    this deployment (e.g. redistributed copy without the bundled installer).
    """
    if check_ch34x_driver():
        ok("CH34x driver is already installed")
        return True

    # If the installer directory itself doesn't exist, we can't do anything —
    # skip silently so bootstrap doesn't error on redistributed copies.
    driver_dir = _find_installer_dir("CH34x")
    if not driver_dir.is_dir():
        status(
            "CH34x installer directory not found in this deployment — skipping."
            " (Place CH341SER.EXE in installers/CH34x/ to enable auto-install.)"
        )
        return True  # non-fatal: driver may already be installed system-wide

    section("Installing CH34x (WCH) Driver")

    # The official WCH installer is a single EXE that covers all CH34x chips
    installer = _ch34x_installer()

    if installer is None:
        warn(f"CH34x driver installer is missing or invalid in: {driver_dir}")
        status("Download CH341SER.EXE from http://www.wch-ic.com/downloads/CH341SER_EXE.html")
        status(f"and place it in: {driver_dir}")
        return False

    status("Launching CH34x driver installer (silent)...")
    try:
        exit_code = None
        if sys.platform == "win32":
            # WCH installer supports /s for silent mode
            exit_code = _shell_execute_elevated_wait(str(installer), ["/s"], component="ch34x")
            # WCH installer typically returns 0 on success
            if exit_code not in (0, 3010, None):
                fail(f"CH34x installer exited with code {exit_code}.")
                return False
        else:
            proc = subprocess.run([str(installer)], check=True)
            exit_code = proc.returncode

        # Write sentinel so future bootstrap runs skip the installer.
        try:
            _CH34X_SENTINEL.parent.mkdir(parents=True, exist_ok=True)
            _CH34X_SENTINEL.write_text(
                f"machine:{_get_machine_id()}\n"
                f"CH34x driver installer completed successfully (exit code {exit_code}).\n",
                encoding="utf-8",
            )
        except Exception:
            pass

        if check_ch34x_driver():
            ok("CH34x driver installed successfully")
            return True
        else:
            ok("CH34x driver package staged successfully")
            status("The driver will activate automatically when a CH34x device is connected.")
            return True
    except Exception as e:
        fail(f"Failed to run CH34x driver installer: {e}")
        return False


def _ch34x_driver_status_message(
    driver_available: bool,
    bootstrap_is_elevated: bool,
    direct_result: bool,
    privileged_setup_ok: bool,
) -> tuple[bool, str]:
    """Describe the CH34x result so the bootstrap step always has output."""
    if driver_available:
        return True, "CH34x USB serial driver is installed or staged in the Windows Driver Store."
    if bootstrap_is_elevated:
        detail = (
            "The bundled CH34x installer was run but Windows did not stage the driver."
            if not direct_result
            else "The bundled CH34x package was staged; Windows will activate it when a matching device is connected."
        )
    elif not privileged_setup_ok:
        detail = "Administrator setup did not complete, so the bundled CH34x installer could not be run."
    else:
        detail = "The bundled CH34x installer completed but Windows has not reported the driver yet."
    return False, f"CH34x driver is not yet available. {detail}"


def _ensure_bundled_windows_installers(
    *, machine_only_arduino: bool = False
) -> dict[str, bool]:
    """Install every Windows prerequisite intentionally bundled with the app.

    This explicit allowlist covers the Windows components the application
    actually depends on: WebView2, Arduino CLI, Silicon Labs CP210x, and
    WCH CH34x USB serial drivers.
    """
    if sys.platform != "win32":
        return {}

    results: dict[str, bool] = {}
    installers = (
        ("webview2", "Microsoft Edge WebView2 Runtime", ensure_webview2_runtime),
        (
            "arduino_cli",
            "Arduino-CLI",
            _install_arduino_cli_machine_only if machine_only_arduino else ensure_arduino_cli,
        ),
        ("cp210x", "CP210x USB serial driver", ensure_cp210x),
        ("ch34x", "CH34x USB serial driver", ensure_ch34x),
    )
    for key, label, install in installers:
        try:
            results[key] = bool(install())
        except Exception as exc:
            results[key] = False
            warn(f"Bundled {label} installer could not run: {exc}")
    return results


def _cp210x_driver_status_message(
    driver_available: bool,
    bootstrap_is_elevated: bool,
    direct_result: bool,
    privileged_setup_ok: bool,
) -> tuple[bool, str]:
    """Describe the CP210x result so the bootstrap step always has output."""
    if driver_available:
        return True, "CP210x USB serial driver is installed or staged in the Windows Driver Store."
    if bootstrap_is_elevated:
        detail = (
            "The bundled CP210x installer was run but Windows did not stage the driver."
            if not direct_result
            else "The bundled CP210x package was staged; Windows will activate it when a matching device is connected."
        )
    elif not privileged_setup_ok:
        detail = "Administrator setup did not complete, so the bundled CP210x installer could not be run."
    else:
        detail = "The bundled CP210x installer completed but Windows has not reported the driver yet."
    return False, f"CP210x driver is not yet available. {detail}"


def find_running_opencode_exe() -> Optional[str]:
    """Return the executable path of any currently running OpenCode process."""
    try:
        import psutil
        for proc in psutil.process_iter(['name', 'exe', 'cmdline']):
            try:
                name = (proc.info.get('name') or "").lower()
                exe = proc.info.get('exe') or ""
                if name in ("opencode.exe", "opencode") and exe:
                    p = Path(exe)
                    if p.is_file():
                        return str(p.resolve())
                cmdline = proc.info.get('cmdline') or []
                for arg in cmdline:
                    arg_l = str(arg).lower()
                    if "opencode" in arg_l and (arg_l.endswith(".exe") or arg_l.endswith(".cmd")):
                        p = Path(arg)
                        if p.is_file():
                            return str(p.resolve())
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
    except Exception:
        pass
    return None


def _opencode_image_running() -> bool:
    """Find a running opencode.exe with a native process snapshot, without psutil.

    Bootstrap can run before psutil is importable, and psutil can be denied a
    process's details; either made OpenCode open in a terminal look absent.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class ProcessEntry(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        kernel.Process32FirstW.restype = wintypes.BOOL
        kernel.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        kernel.Process32NextW.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        snapshot = kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
        if snapshot in (None, ctypes.c_void_p(-1).value):
            return False
        try:
            entry = ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            found = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
            while found:
                if entry.szExeFile.casefold() == "opencode.exe":
                    return True
                found = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel.CloseHandle(snapshot)
    except Exception:
        pass
    return False


def is_any_opencode_process_running() -> bool:
    """Check whether an OpenCode AI Assistant process is currently active."""
    try:
        import psutil
        for proc in psutil.process_iter(['name', 'exe', 'cmdline']):
            try:
                name = (proc.info.get('name') or "").lower()
                if name in ("opencode.exe", "opencode"):
                    return True
                exe = (proc.info.get('exe') or "").lower()
                if "opencode" in exe and exe.endswith(".exe"):
                    return True
                cmdline = proc.info.get('cmdline') or []
                for arg in cmdline:
                    arg_l = str(arg).lower()
                    if "opencode" in arg_l and (arg_l.endswith("opencode.exe") or arg_l.endswith("opencode.cmd")):
                        return True
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
    except Exception:
        pass
    return _opencode_image_running()


def _is_valid_pe_binary(path: Path | str) -> bool:
    """Return True if path is a genuine Windows PE executable (starts with b'MZ' and >= 1KB)."""
    try:
        p = Path(path)
        if not p.is_file() or p.stat().st_size < 1024:
            return False
        with p.open("rb") as f:
            return f.read(2) == b"MZ"
    except Exception:
        return False


# Postinstall reruns that failed this run; each can spend a minute downloading.
_FAILED_OPENCODE_HEALS: set[str] = set()


def _heal_opencode_postinstall(candidate_dir: Path) -> bool:
    """Run node postinstall.mjs if opencode-ai binary is a bash placeholder script."""
    key = os.path.normcase(os.path.normpath(str(candidate_dir)))
    if key in _FAILED_OPENCODE_HEALS:
        return False
    healed = False
    try:
        postinstall = candidate_dir / "postinstall.mjs"
        if not postinstall.is_file():
            postinstall = candidate_dir.parent / "postinstall.mjs"
        if not postinstall.is_file():
            return False
        node_exe = shutil.which("node") or shutil.which("node.exe")
        if not node_exe:
            return False
        res = subprocess.run(
            [node_exe, str(postinstall)],
            cwd=str(postinstall.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=60,
            creationflags=_hidden_subprocess_flags(),
        )
        healed = res.returncode == 0
        return healed
    except Exception:
        return False
    finally:
        if not healed:
            _FAILED_OPENCODE_HEALS.add(key)


def _opencode_shim_usable(shim: Path | str) -> bool:
    """An npm ``opencode`` shim counts only while the executable it launches is real."""
    try:
        from opencode_npm import shim_usable
    except Exception:
        return True
    return shim_usable(shim, heal=_heal_opencode_postinstall)


def check_opencode_cli() -> Optional[str]:
    """Check if opencode CLI executable is installed on system or npm path."""
    running_exe = find_running_opencode_exe()
    if running_exe:
        if not running_exe.lower().endswith(".exe") or _is_valid_pe_binary(running_exe):
            return running_exe

    for exe_name in ("opencode.cmd", "opencode.exe", "opencode"):
        found = shutil.which(exe_name)
        if found:
            if found.lower().endswith(".exe"):
                if _is_valid_pe_binary(found):
                    return found
            elif Path(found).is_file() and _opencode_shim_usable(found):
                return found

    if sys.platform == "win32":
        candidates = []
        for env_var in ("APPDATA", "LOCALAPPDATA", "USERPROFILE"):
            base = os.environ.get(env_var, "")
            if not base:
                continue
            p_base = Path(base)
            if env_var == "APPDATA":
                candidates.extend([
                    p_base / "npm" / "opencode.cmd",
                    p_base / "npm" / "node_modules" / "opencode-ai" / "bin" / "opencode.exe",
                    p_base / "npm" / "opencode.exe",
                    p_base / "npm" / "opencode",
                ])
            elif env_var == "LOCALAPPDATA":
                candidates.extend([
                    p_base / "Programs" / "opencode" / "opencode.exe",
                    p_base / "opencode" / "opencode.exe",
                    p_base / "npm" / "opencode.cmd",
                    p_base / "npm" / "node_modules" / "opencode-ai" / "bin" / "opencode.exe",
                ])
            elif env_var == "USERPROFILE":
                candidates.extend([
                    p_base / ".opencode" / "bin" / "opencode.exe",
                    p_base / "AppData" / "Roaming" / "npm" / "opencode.cmd",
                    p_base / "AppData" / "Roaming" / "npm" / "node_modules" / "opencode-ai" / "bin" / "opencode.exe",
                    p_base / "AppData" / "Roaming" / "npm" / "opencode.exe",
                ])

        candidates.extend([
            Path(r"C:\Program Files\nodejs\opencode.cmd"),
            Path(r"C:\Program Files\nodejs\node_modules\opencode-ai\bin\opencode.exe"),
        ])

        for candidate in candidates:
            if not candidate.is_file():
                continue
            if candidate.suffix.lower() == ".exe":
                if _is_valid_pe_binary(candidate):
                    return str(candidate)
                # If it's a bash placeholder script, try auto-healing via postinstall.mjs
                if _heal_opencode_postinstall(candidate.parent):
                    if _is_valid_pe_binary(candidate):
                        return str(candidate)
            elif candidate.stat().st_size > 0 and _opencode_shim_usable(candidate):
                return str(candidate)

    return None


def _hidden_subprocess_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _summarize_process_output(result: subprocess.CompletedProcess, limit: int = 800) -> str:
    text = "\n".join(
        part.strip()
        for part in (getattr(result, "stdout", "") or "", getattr(result, "stderr", "") or "")
        if part and part.strip()
    )
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > limit:
        text = text[-limit:].lstrip()
    return text


def _prepend_existing_paths(paths: Sequence[Path | str]) -> None:
    current_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    known = {os.path.normcase(os.path.normpath(p)) for p in current_parts}
    for path in reversed(paths):
        if not path:
            continue
        p = Path(path)
        if not p.exists():
            continue
        path_str = str(p)
        key = os.path.normcase(os.path.normpath(path_str))
        if key not in known:
            current_parts.insert(0, path_str)
            known.add(key)
    os.environ["PATH"] = os.pathsep.join(current_parts)


def _windows_node_dirs() -> list[Path]:
    if sys.platform != "win32":
        return []
    dirs = [
        Path(r"C:\Program Files\nodejs"),
        Path(r"C:\Program Files (x86)\nodejs"),
    ]
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        dirs.append(Path(appdata) / "npm")
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        dirs.append(Path(local_app) / "npm")
        dirs.append(Path(local_app) / "Programs" / "nodejs")
    user_prof = os.environ.get("USERPROFILE", "")
    if user_prof:
        dirs.append(Path(user_prof) / "AppData" / "Roaming" / "npm")
    return dirs


def _refresh_node_npm_path() -> None:
    """Make a just-installed Node/npm visible to the current bootstrap process."""
    _prepend_existing_paths(_windows_node_dirs())


def _tool_runs(candidate: str | Path, args: list[str], timeout: int = 15) -> bool:
    try:
        result = subprocess.run(
            [str(candidate), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_hidden_subprocess_flags(),
            timeout=timeout,
        )
        return result.returncode == 0
    except Exception:
        return False


def _find_executable_candidate(names: list[str], directories: list[Path]) -> Optional[str]:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for directory in directories:
        for name in names:
            candidate = directory / name
            if candidate.exists():
                return str(candidate)
    return None


def _find_usable_node_cmd() -> Optional[str]:
    _refresh_node_npm_path()
    candidate = _find_executable_candidate(["node.exe", "node"], _windows_node_dirs())
    if candidate and _tool_runs(candidate, ["--version"]):
        return candidate
    return None


def _find_usable_npm_cmd() -> Optional[str]:
    _refresh_node_npm_path()
    if not _find_usable_node_cmd():
        return None

    npm_candidates: list[str] = []
    if sys.platform == "win32":
        for directory in _windows_node_dirs():
            npm_candidates.append(str(directory / "npm.cmd"))
    for name in ("npm.cmd", "npm"):
        found = shutil.which(name)
        if found:
            npm_candidates.append(found)

    seen: set[str] = set()
    for candidate in npm_candidates:
        key = os.path.normcase(os.path.normpath(candidate))
        if key in seen:
            continue
        seen.add(key)
        if Path(candidate).exists() and _tool_runs(candidate, ["--version"]):
            return candidate
    return None


def _find_winget_cmd() -> Optional[str]:
    winget_bin = shutil.which("winget") or shutil.which("winget.exe")
    if winget_bin:
        return winget_bin
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            w_candidate = Path(local_app) / "Microsoft" / "WindowsApps" / "winget.exe"
            if w_candidate.exists():
                return str(w_candidate)
    return None


def _install_nodejs_lts_with_winget() -> bool:
    winget_bin = _find_winget_cmd()
    if not winget_bin:
        warn("winget is unavailable; falling back to direct installer.")
        return False

    try:
        cmd = [
            winget_bin, "install", "-e", "--id", "OpenJS.NodeJS.LTS",
            "--accept-source-agreements", "--accept-package-agreements",
            "--silent", "--disable-interactivity", "--no-upgrade",
        ]
        status("Running: winget install -e --id OpenJS.NodeJS.LTS...")
        # Use Popen with explicit timeout kill guard instead of subprocess.run
        # to prevent winget from hanging indefinitely on MSIX registration.
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_hidden_subprocess_flags(),
        )
        try:
            stdout, stderr = proc.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            warn("winget Node.js install timed out after 90s; terminating...")
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:
                pass
            _refresh_node_npm_path()
            return _find_usable_npm_cmd() is not None

        _refresh_node_npm_path()
        # Check if npm is usable *before* inspecting the return code.
        # winget returns 0x8A150061 (PACKAGE_ALREADY_INSTALLED) when
        # Node.js is already present — that's a non-zero code but means
        # Node *is* installed.  Checking npm first avoids a false
        # negative that would waste time falling through to the MSI.
        if _find_usable_npm_cmd():
            if proc.returncode == 0:
                ok("Node.js LTS installed successfully via winget.")
            else:
                ok("Node.js LTS is already present (winget confirmed).")
            return True
        output = "\n".join(part.strip() for part in (stdout or "", stderr or "") if part and part.strip())
        if output:
            warn(f"winget Node.js install exited with code {proc.returncode}: {output[:400]}")
        else:
            warn(f"winget Node.js install exited with code {proc.returncode}.")
    except Exception as e:
        warn(f"winget execution failed or timed out: {e}")
    return _find_usable_npm_cmd() is not None


def _resolve_node_lts_msi_url() -> str:
    """Pick the correct Node.js LTS MSI URL for this machine's architecture.

    Queries the official Node.js release index to find the current LTS
    version.  Falls back to a hardcoded version if the query fails.
    Selects x64 or arm64 based on ``platform.machine()``.
    """
    import platform as _platform
    import urllib.request

    # ── Architecture mapping (x64-only project, arm64 for native perf) ──
    machine = _platform.machine().lower()
    if machine in ("aarch64", "arm64"):
        arch = "arm64"
    else:
        arch = "x64"

    # ── Dynamic version discovery ───────────────────────────────────
    fallback_version = "v22.16.0"
    version = fallback_version
    try:
        req = urllib.request.Request(
            "https://nodejs.org/dist/index.json",
            headers={"User-Agent": "MCU-Flash-GUI-Bootstrap/1.0"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            entries = json.loads(resp.read().decode("utf-8"))
        for entry in entries:
            if entry.get("lts"):
                version = entry["version"]   # e.g. "v22.16.0"
                break
    except Exception:
        pass  # network down / timeout — use fallback

    return f"https://nodejs.org/dist/{version}/node-{version}-{arch}.msi"


def _install_nodejs_lts_direct() -> bool:
    """Fallback installer: download official Node.js LTS MSI and install silently."""
    if sys.platform != "win32":
        return False

    import tempfile
    import urllib.request

    msi_url = _resolve_node_lts_msi_url()
    status(f"Downloading Node.js LTS installer ({msi_url.rsplit('/', 1)[-1]})...")
    temp_dir = Path(tempfile.gettempdir()) / "mcu_flash_node_install"
    temp_dir.mkdir(parents=True, exist_ok=True)
    msi_path = temp_dir / "node_lts.msi"

    try:
        req = urllib.request.Request(
            msi_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        response = urllib.request.urlopen(req, timeout=60)
        try:
            total = int(response.headers.get("Content-Length", 0) or 0)
            if total:
                status(f"Downloading Node.js LTS ({total / 1048576:.1f} MB)...")
            downloaded = 0
            chunk_size = 256 * 1024  # 256 KB
            with open(msi_path, "wb") as out_file:
                while True:
                    chunk = response.read(chunk_size)
                    if not chunk:
                        break
                    out_file.write(chunk)
                    downloaded += len(chunk)
                    if total and _gui:
                        pct = min(int(downloaded * 100 / total), 100)
                        _gui.root.after(0, lambda p=pct: _gui.set_status(
                            f"Downloading Node.js LTS... {p}%"
                        ) if hasattr(_gui, 'set_status') else None)
        finally:
            response.close()

        if not msi_path.exists() or msi_path.stat().st_size < 1000000:
            warn("Downloaded Node.js installer appears incomplete.")
            return False

        # Use ShellExecuteEx/runas for msiexec so Windows shows the UAC
        # consent dialog.  A plain subprocess.run() with CREATE_NO_WINDOW
        # cannot trigger UAC — the install silently fails with Access
        # Denied (exit 5) or hangs indefinitely on standard-user PCs.
        status("Installing Node.js LTS via msiexec (may request Administrator)...")
        msi_args = ["/i", str(msi_path), "/qn", "/norestart"]
        try:
            exit_code = _shell_execute_elevated_wait("msiexec", msi_args, timeout=180, component="node")
        except PermissionError:
            warn("Administrator permission was declined for Node.js MSI install.")
            return _find_usable_npm_cmd() is not None
        except Exception as msi_exc:
            warn(f"Could not launch Node.js MSI installer: {msi_exc}")
            return _find_usable_npm_cmd() is not None

        _refresh_node_npm_path()
        if exit_code == 0 and _find_usable_npm_cmd():
            ok("Node.js LTS installed successfully via MSI.")
            return True
        else:
            warn(f"msiexec exited with code {exit_code}.")
    except Exception as exc:
        warn(f"Direct Node.js MSI installation failed: {exc}")
    finally:
        try:
            if msi_path.exists():
                msi_path.unlink()
        except Exception:
            pass

    return _find_usable_npm_cmd() is not None


def _install_nodejs_for_user() -> bool:
    """Unpack the official Node.js LTS for this account, without any permission prompt."""
    if sys.platform != "win32":
        return False
    from src.modules import windows_components
    try:
        status("Installing Node.js LTS for this account...")
        windows_components.install_node_for_user(
            download=lambda url, target, digest: _download_file(url, target, expected_sha256=digest))
    except Exception as exc:
        warn(f"Node.js could not be installed for this account: {exc}")
        return False
    _refresh_node_npm_path()
    if _find_usable_npm_cmd():
        ok("Node.js LTS installed for this account.")
        return True
    return False


def _install_nodejs_lts() -> bool:
    """winget while Setup has permission, this account's own copy otherwise, then the MSI."""
    if _is_process_elevated() and _install_nodejs_lts_with_winget():
        return True
    if not _is_process_elevated() and _install_nodejs_for_user():
        return True
    status("Trying direct Node.js installer fallback...")
    return _install_nodejs_lts_direct()


def _existing_opencode_installation() -> str | None:
    """Name an OpenCode that is already here, without running it.

    A failed or slow ``--version`` is not evidence of absence: with OpenCode
    open in a terminal, Bootstrap took it for missing, uninstalled it and
    downloaded it again while the running executable was locked, leaving a
    half-removed npm package behind.
    """
    running = find_running_opencode_exe()
    if running:
        return running
    if is_any_opencode_process_running():
        return "running in another window"
    return check_opencode_cli()


def _damaged_opencode_installation():
    """Name an npm OpenCode left without its real executable, or None.

    Only files decide. A running OpenCode is never called damaged: its locked
    executable is what made an uninstall half-remove the package before.
    """
    if sys.platform != "win32" or is_any_opencode_process_running():
        return None
    try:
        from opencode_npm import find_damaged
    except Exception:
        return None
    return find_damaged(_windows_node_dirs(), heal=_heal_opencode_postinstall)


# opencode-ai downloads two Windows platform packages of about 200 MB each.
_OPENCODE_INSTALL_TIMEOUT = 1200


def _opencode_install_command(npm_cmd: str, package: str, *options: str) -> list[str]:
    return [
        npm_cmd, "install", "-g", *options,
        "--no-audit", "--no-fund", "--no-update-notifier", "--loglevel=error",
        "--fetch-retries=2", "--fetch-retry-mintimeout=2000", "--fetch-retry-maxtimeout=10000",
        # The postinstall swaps the placeholder bin/opencode.exe for the real one,
        # so a user's ignore-scripts setting must not skip it.
        "--ignore-scripts=false", "--allow-scripts=opencode-ai",
        package,
    ]


def _opencode_version(cli_path: str) -> str:
    """Return a fresh install's ``opencode --version``, or "" when it does not answer."""
    target = cli_path
    if not cli_path.lower().endswith(".exe"):
        try:
            from opencode_npm import shim_target
            target = str(shim_target(cli_path) or cli_path)
        except Exception:
            pass
    try:
        result = subprocess.run(
            [target, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=sys.platform == "win32" and not target.lower().endswith(".exe"),
            creationflags=_hidden_subprocess_flags(),
            timeout=60,
        )
    except Exception:
        return ""
    lines = (result.stdout or "").strip().splitlines()
    return lines[-1].strip() if result.returncode == 0 and lines else ""


def _repair_damaged_opencode(npm_cmd: str, damage, save_failure) -> bool:
    """Reinstall an npm OpenCode that was left without its executable.

    These are the manual repair steps: uninstall the wrong ``@opencode/cli``
    and ``opencode-ai``, delete leftover ``opencode*`` shims, verify the npm
    cache, install ``opencode-ai@latest`` with its postinstall, and confirm
    ``opencode --version``. Callers have checked that OpenCode is not running.
    """
    import opencode_npm

    warn(f"OpenCode AI Assistant is damaged ({damage.path}); repairing it.")
    for package in opencode_npm.PACKAGES:
        status(f"Removing npm package {package}...")
        command = [npm_cmd, "uninstall", "-g", package]
        result = opencode_npm.run_npm(command, timeout=600)
        if result.returncode != 0:
            save_failure(f"npm uninstall {package}", command, result.stdout)
        if result.timed_out:
            fail(f"Removing {package} did not finish; OpenCode AI Assistant was not repaired.")
            return False
        if result.returncode != 0:
            warn(f"npm could not remove {package} (exit {result.returncode}); continuing.")

    appdata = os.environ.get("APPDATA", "")
    shim_dirs = ([Path(appdata) / "npm"] if appdata else []) + [damage.prefix]
    removed = opencode_npm.remove_shims(shim_dirs)
    if removed:
        status(f"Removed {len(removed)} leftover OpenCode shim(s).")

    status("Verifying the npm cache...")
    command = [npm_cmd, "cache", "verify"]
    result = opencode_npm.run_npm(command, timeout=900)
    if result.timed_out:
        save_failure("npm cache verify", command, result.stdout)
        fail("npm cache verify did not finish; OpenCode AI Assistant was not repaired.")
        return False
    if result.returncode != 0:
        save_failure("npm cache verify", command, result.stdout)
        warn(f"npm cache verify reported a problem (exit {result.returncode}); continuing.")

    status(f"Installing {opencode_npm.INSTALL_SPEC} (this may take a few minutes)...")
    command = _opencode_install_command(npm_cmd, opencode_npm.INSTALL_SPEC)
    result = opencode_npm.run_npm(command, timeout=_OPENCODE_INSTALL_TIMEOUT)
    _FAILED_OPENCODE_HEALS.clear()
    _refresh_node_npm_path()
    cli_path = check_opencode_cli()
    if result.returncode != 0 or not cli_path:
        save_failure("npm install (repair)", command, result.stdout)
        detail = _summarize_process_output(result)
        fail(f"OpenCode repair failed: {detail}" if detail
             else f"OpenCode repair failed (npm exit {result.returncode}).")
        return False

    version = _opencode_version(cli_path)
    if version:
        ok(f"OpenCode AI Assistant repaired: opencode --version {version} ({cli_path})")
    else:
        ok(f"OpenCode AI Assistant repaired ({cli_path}); its first --version was slow.")
    return True


def ensure_opencode_cli() -> bool:
    """Install OpenCode only when none is installed, or repair one left without its files.

    A working or running OpenCode is never updated or reinstalled.
    """

    def _cli_works(path: str | None) -> bool:
        if not path:
            return False
        if is_any_opencode_process_running():
            return True
        p = Path(path)
        if not p.exists() and not shutil.which(path):
            return False
        try:
            test_target = path
            is_script = str(path).lower().endswith((".cmd", ".bat"))
            if is_script and sys.platform == "win32":
                sibling_exe = Path(path).parent / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"
                if sibling_exe.is_file():
                    if _is_valid_pe_binary(sibling_exe):
                        test_target = str(sibling_exe)
                        is_script = False
                    elif _heal_opencode_postinstall(sibling_exe.parent) and _is_valid_pe_binary(sibling_exe):
                        test_target = str(sibling_exe)
                        is_script = False
            result = subprocess.run(
                [test_target, "--version"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=is_script if sys.platform == "win32" else False,
                creationflags=_hidden_subprocess_flags(),
                timeout=15,
            )
            return result.returncode == 0
        except Exception:
            return False

    existing = _existing_opencode_installation()
    if existing:
        ok(f"OpenCode AI Assistant is installed ({existing}); Bootstrap keeps it as it is.")
        return True

    damage = _damaged_opencode_installation()
    section("Repairing OpenCode AI Assistant" if damage else "Installing OpenCode AI Assistant")
    npm_cmd = _find_usable_npm_cmd()

    if not npm_cmd:
        status("Node.js / npm not usable. Installing Node.js LTS...")
        if _gui:
            _gui.start_busy()
        try:
            _install_nodejs_lts()
        finally:
            if _gui:
                _gui.stop_busy(restore_step=True)
        npm_cmd = _find_usable_npm_cmd()

    if not npm_cmd:
        fail("Node.js / npm could not be installed or found on PATH.")
        return False

    def _save_npm_failure(label: str, command: list[str], output: str) -> None:
        try:
            log_dir = SCRIPT_DIR / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            with (log_dir / "bootstrap_opencode.log").open("a", encoding="utf-8") as stream:
                stream.write(f"\n=== {label} ===\n")
                stream.write("command: " + subprocess.list2cmdline(command) + "\n")
                stream.write(output or "")
                if output and not output.endswith("\n"):
                    stream.write("\n")
        except Exception:
            pass

    if _gui:
        _gui.start_busy()

    try:
        import opencode_npm

        # Installing Node.js can take minutes; look once more before writing.
        existing = _existing_opencode_installation()
        if existing:
            ok(f"OpenCode AI Assistant is installed ({existing}); Bootstrap keeps it as it is.")
            return True
        if damage is not None:
            return _repair_damaged_opencode(npm_cmd, damage, _save_npm_failure)

        # npm used to be stopped after 90 s, mid-download of the platform
        # package or mid-postinstall, which left shims launching a placeholder.
        install_cmd = _opencode_install_command(npm_cmd, "opencode-ai")
        status("Installing OpenCode AI Assistant (this may take a few minutes)...")
        install_res = opencode_npm.run_npm(install_cmd, timeout=_OPENCODE_INSTALL_TIMEOUT)
        _FAILED_OPENCODE_HEALS.clear()

        _refresh_node_npm_path()
        cli_path = check_opencode_cli()

        if install_res.returncode == 0 and _cli_works(cli_path):
            ok(f"OpenCode AI Assistant installed successfully ({cli_path})")
            return True

        # When npm install succeeds (returncode==0) but the --version
        # probe timed out, treat as soft success — the binary exists but
        # its first-run initialization is slow. Don't waste time retrying.
        if install_res.returncode == 0 and cli_path:
            ok(f"OpenCode AI Assistant installed ({cli_path}); first-run probe was slow.")
            _save_npm_failure("npm install (soft success)", install_cmd, install_res.stdout)
            return True

        # Only retry with a user-level prefix when the global install
        # returned a non-zero exit code (usually EACCES / EPERM on a
        # non-admin account).  When returncode==0 but _cli_works failed,
        # the binary exists but its --version probe timed out (e.g. a
        # Go binary phoning home on first run).  Retrying with --prefix
        # won't help that case.  A stopped install is not retried either:
        # a second npm over its leftovers is how packages were half-written.
        if install_res.returncode != 0 and not install_res.timed_out:
            appdata = os.environ.get("APPDATA", "")
            if appdata and sys.platform == "win32":
                user_npm_dir = Path(appdata) / "npm"
                user_npm_dir.mkdir(parents=True, exist_ok=True)
                status("Retrying OpenCode installation with user prefix...")
                user_install_cmd = _opencode_install_command(
                    npm_cmd, "opencode-ai", f"--prefix={user_npm_dir}")
                user_install_res = opencode_npm.run_npm(user_install_cmd, timeout=_OPENCODE_INSTALL_TIMEOUT)
                _FAILED_OPENCODE_HEALS.clear()
                _refresh_node_npm_path()
                cli_path = check_opencode_cli()
                if user_install_res.returncode == 0 and _cli_works(cli_path):
                    ok(f"OpenCode AI Assistant installed successfully ({cli_path})")
                    return True
                # Soft success for user-prefix install too
                if user_install_res.returncode == 0 and cli_path:
                    ok(f"OpenCode AI Assistant installed ({cli_path}); first-run probe was slow.")
                    return True
                # Use the retry result and command for failure logging
                install_res = user_install_res
                install_cmd = user_install_cmd

        output = install_res.stdout or ""
        _save_npm_failure("npm install", install_cmd, output)
        detail = _summarize_process_output(install_res)
        if detail:
            fail(f"OpenCode installation failed: {detail}")
        else:
            fail(f"OpenCode installation failed (npm exit {install_res.returncode}).")
        return False

    except Exception as exc:
        fail(f"OpenCode installation failed: {exc}")
        return False
    finally:
        if _gui:
            _gui.stop_busy(restore_step=True)

def _heal_private_python_runtime() -> bool:
    """Auto-heal the private Python runtime at src/_python/.

    If the runtime is missing or broken, reinstall it silently to the same
    location from the Python installer under ``installers/.handsoff/``, or from
    winget when none is bundled, then re-apply the Windows Hidden attribute so
    the folder stays invisible to Windows Search and Explorer.

    Returns True if the runtime is healthy (either already fine or
    successfully healed), False if healing was needed but failed.
    """
    if sys.platform != "win32":
        return True

    private_python_dir = SCRIPT_DIR / "src" / "_python"
    private_python_exe = private_python_dir / "python.exe"
    try:
        # Setup runs from this very runtime; a probe that is slow on a busy or
        # scanned disk must not be taken for a broken one and reinstalled.
        if private_python_dir.resolve() in Path(_ORIGINAL_PYTHON_EXECUTABLE).parents:
            return True
    except OSError:
        pass

    # ── Quick health check ─────────────────────────────────────────
    def _is_runtime_healthy() -> bool:
        if not private_python_exe.exists():
            return False
        try:
            res = subprocess.run(
                [str(private_python_exe), "-c", "import sys, encodings; print(sys.version)"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=10,
            )
            return res.returncode == 0
        except Exception:
            return False

    if _is_runtime_healthy():
        return True

    # ── Locate the bundled Python installer ─────────────────────────
    handsoff_dir = None
    for candidate_dir in [
        SCRIPT_DIR / "installers" / ".handsoff",
        SCRIPT_DIR.parent / "installers" / ".handsoff",
        SCRIPT_DIR.parent.parent / "installers" / ".handsoff",
    ]:
        if candidate_dir.is_dir():
            handsoff_dir = candidate_dir
            break

    # Auto-detect any python-*-amd64.exe in the .handsoff directory; winget
    # downloads and verifies the same Python when none is bundled.
    from src.modules import windows_components
    installer_candidates = sorted(
        handsoff_dir.glob("python-*-amd64.exe"),
        key=lambda p: p.name,
        reverse=True,
    ) if handsoff_dir else []
    installer_path = installer_candidates[0] if installer_candidates else None
    if installer_path is None and not windows_components.winget_path():
        warn("Private Python runtime is broken; there is no bundled installer and no winget.")
        return False
    source_name = installer_path.name if installer_path else "winget"
    status(f"Auto-healing private Python runtime from {source_name}...")

    # ── Clean up old broken installation ─────────────────────────────
    if private_python_dir.exists():
        try:
            # Remove hidden attribute before deletion
            subprocess.run(
                ["attrib", "-h", str(private_python_dir)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=5,
            )
        except Exception:
            pass
        try:
            shutil.rmtree(private_python_dir, ignore_errors=True)
        except Exception:
            pass

    # ── Run the Python installer silently ────────────────────────────
    log_path = SCRIPT_DIR / "logs" / "python_heal_install.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    install_args = [
        "/quiet",
        f"TargetDir={private_python_dir}",
        "InstallAllUsers=0",
        "PrependPath=0",
        "Include_test=0",
        "Include_doc=0",
        "Include_launcher=0",
        "/log", str(log_path),
    ]

    try:
        # InstallAllUsers=0 writes only this folder and account: no permission prompt.
        status("Installing private Python runtime for this account...")
        if installer_path is None:
            installed, detail = windows_components.install_private_python(private_python_dir, log=log_path)
            exit_code = 0 if installed else 1
        else:
            detail = ""
            exit_code = subprocess.run(
                [str(installer_path), *install_args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW, timeout=300,
            ).returncode
    except Exception as exc:
        fail(f"Could not launch Python installer: {exc}")
        return False

    if exit_code != 0:
        fail(f"Python installer exited with code {exit_code}. {detail or f'Check log: {log_path}'}")
        return False

    # ── Post-install: apply hidden attribute ────────────────────────
    if private_python_dir.exists():
        try:
            subprocess.run(
                ["attrib", "+h", str(private_python_dir)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=5,
            )
        except Exception:
            pass

    # ── Verify the repair ───────────────────────────────────────────
    if _is_runtime_healthy():
        ok(f"Private Python runtime healed successfully from {source_name}.")
        return True
    else:
        fail("Python installer completed but the runtime still fails health check.")
        return False


def ensure_python_system_environment() -> bool:
    """
    Make the private runtime available to child processes for this launch.

    The app no longer writes its movable ``env`` directory into HKLM/HKCU
    PATH. Such entries become stale as soon as the folder is copied to another
    PC and should never affect unrelated Python installations.
    """
    current_python = Path(sys.executable).resolve()
    py_dir = current_python.parent
    scripts_dir = py_dir / "Scripts"

    venv_dir = SCRIPT_DIR / "env"
    venv_scripts = venv_dir / "Scripts" if sys.platform == "win32" else venv_dir / "bin"

    dirs_to_add = [str(py_dir)]
    if scripts_dir.is_dir():
        dirs_to_add.append(str(scripts_dir))
    if venv_scripts.is_dir():
        dirs_to_add.append(str(venv_scripts.resolve()))

    current_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    known = {os.path.normcase(os.path.normpath(p)) for p in current_parts}
    for directory in reversed(dirs_to_add):
        key = os.path.normcase(os.path.normpath(directory))
        if key not in known:
            current_parts.insert(0, directory)
            known.add(key)
    os.environ["PATH"] = os.pathsep.join(current_parts)
    ok("Private Python runtime configured for this launch.")
    return True

    if sys.platform != "win32":
        ok("Python environment configuration checked.")
        return True

    status("Configuring Python System Environment Variables (Global / All Users)...")

    hklm_key_path = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
    hklm_updated = False

    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, hklm_key_path, 0, winreg.KEY_READ | winreg.KEY_WRITE)
        try:
            current_path, path_type = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current_path, path_type = "", winreg.REG_EXPAND_SZ

        existing_parts = [p.strip() for p in current_path.split(";") if p.strip()]
        existing_parts_lower = [p.lower() for p in existing_parts]

        added_any = False
        new_parts = list(existing_parts)

        for d in dirs_to_add:
            if d.lower() not in existing_parts_lower:
                new_parts.append(d)
                existing_parts_lower.append(d.lower())
                added_any = True

        if added_any:
            new_path = ";".join(new_parts)
            winreg.SetValueEx(key, "Path", 0, path_type, new_path)
            ok("Python directory permanently added to System Path (HKLM - Global / All Users)")
        else:
            ok("Python directory is already present in System Path (HKLM - Global / All Users)")

        # Set PYTHON_HOME system variable in HKLM for global tools
        try:
            winreg.SetValueEx(key, "PYTHON_HOME", 0, winreg.REG_SZ, str(py_dir))
        except Exception:
            pass

        winreg.CloseKey(key)
        hklm_updated = True
    except PermissionError:
        warn("Direct HKLM registry access requires Administrator privileges; updating User environment (HKCU).")
    except Exception as reg_err:
        warn(f"Error checking HKLM registry: {reg_err}")

    # Fallback to HKCU if HKLM modification could not be performed
    if not hklm_updated:
        try:
            import winreg
            hkcu_key_path = r"Environment"
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, hkcu_key_path, 0, winreg.KEY_READ | winreg.KEY_WRITE)
            try:
                current_path, path_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                current_path, path_type = "", winreg.REG_EXPAND_SZ

            existing_parts = [p.strip() for p in current_path.split(";") if p.strip()]
            existing_parts_lower = [p.lower() for p in existing_parts]

            added_any = False
            new_parts = list(existing_parts)

            for d in dirs_to_add:
                if d.lower() not in existing_parts_lower:
                    new_parts.append(d)
                    existing_parts_lower.append(d.lower())
                    added_any = True

            if added_any:
                new_path = ";".join(new_parts)
                winreg.SetValueEx(key, "Path", 0, path_type, new_path)
                ok("Python directory added to User Path (HKCU - Current User Fallback)")
            else:
                ok("Python directory is already present in User Path (HKCU)")

            winreg.CloseKey(key)
        except Exception as hkcu_err:
            warn(f"Could not update User environment variable: {hkcu_err}")

    # Broadcast WM_SETTINGCHANGE so system and active windows pick up environment updates immediately
    try:
        import ctypes
        HWND_BROADCAST = 0xFFFF
        WM_SETTINGCHANGE = 0x001A
        SMTO_ABORTIFHUNG = 0x0002
        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
            SMTO_ABORTIFHUNG, 5000, ctypes.byref(result)
        )
    except Exception:
        pass

    return True





# ═══════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════
def _relaunch_visible_if_hidden():
    """
    No-op: the VBS now launches bootstrap via pythonw.exe and the GUI
    provides its own visible window — no console re-launch is needed.
    Kept for compatibility in case it is called elsewhere.
    """
    pass


def _is_env_healthy() -> bool:
    """
    Fast-path check: returns True only when the venv exists, the current
    interpreter IS the venv interpreter, and all required packages import
    cleanly.  If True, bootstrap can skip all setup work and launch the GUI
    immediately without showing the bootstrap window at all.
    """
    venv_dir = SCRIPT_DIR / "env"
    try:
        current_exe = Path(sys.executable).resolve()
        if venv_dir.resolve() not in current_exe.parents:
            return False
    except Exception:
        return False

    try:
        import serial  # noqa: F401
        import serial.tools.list_ports  # noqa: F401
        # pyrefly: ignore [missing-import]
        import platformio  # noqa: F401
        # pyrefly: ignore [missing-import]
        import esptool  # noqa: F401
        # pyrefly: ignore [missing-import]
        import webview  # noqa: F401
        # pyrefly: ignore [missing-import]
        import psutil  # noqa: F401
        # pyrefly: ignore [missing-import]
        import certifi  # noqa: F401
        # pyrefly: ignore [missing-import]
        import websockets  # noqa: F401
        # pyrefly: ignore [missing-import]
    except ImportError:
        return False

    return _check_import_libclang()


# ─────────────────────────────────────────────────────────────
# Fast normal-launch health snapshot
# ─────────────────────────────────────────────────────────────
# The bootstrap process remains the repair/setup entry point, but a valid
# installation must not pay the full setup transaction on every launch.  This
# small manifest is deliberately local and conservative: a missing file,
# changed app/runtime fingerprint, or unreadable snapshot falls back to the
# existing setup UI.  No network, installer, or optional-package import is
# performed while deciding the normal path.
STARTUP_HEALTH_SCHEMA = 4


def _user_startup_state_dir() -> Path:
    """Return a writable, per-user state location for the launch manifest.

    Deployed builds may live below ``Program Files`` or on a read-only network
    share.  Startup health is user state, not application content, so never
    assume that ``SCRIPT_DIR`` is writable and never share one user's snapshot
    with another user on the same machine.
    """
    override = os.environ.get("MCU_FLASHER_STATE_DIR", "").strip()
    if override:
        return Path(os.path.expandvars(os.path.expanduser(override)))

    base = (
        os.environ.get("LOCALAPPDATA", "").strip()
        or os.environ.get("APPDATA", "").strip()
        or str(Path.home() / "AppData" / "Local")
    )
    return Path(base) / "MCUFlasherByNaph"


STARTUP_HEALTH_FILE = _user_startup_state_dir() / "startup_health.json"
_STARTUP_REQUIRED_PACKAGE_DIRS = ("serial", "psutil", "shiboken6", "PySide6", "platformio", "websockets", "clang",
                                  "setuptools", "future", "past")
from src.modules.mbed_compat import REQUIRED_FILES as _MBED_STARTUP_FILES
_STARTUP_REQUIRED_PACKAGE_FILES = (*_MBED_STARTUP_FILES, "clang/cindex.py",
    "clang/native/" + ("libclang.dll" if sys.platform == "win32" else
                       "libclang.dylib" if sys.platform == "darwin" else "libclang.so"))


def _startup_app_fingerprint() -> str:
    """Return a cheap fingerprint for files that define the launch contract."""
    gui_target = SCRIPT_DIR / "mcu_flash_gui.py"
    tracked = (
        gui_target,
        SCRIPT_DIR / "main" / "mcu_flash_gui.py",
        SCRIPT_DIR / "main" / "web_bridge.py",
        SCRIPT_DIR / "main" / "core" / "serial_stream.py",
        SCRIPT_DIR / "main" / "qt" / "serial_panel.py",
        SCRIPT_DIR / "main" / "qt" / "signals.py",
        SCRIPT_DIR / "src" / "modules" / "bootstrap.py",
        SCRIPT_DIR / "src" / "modules" / "bootstrap_console.py",
        SCRIPT_DIR / "src" / "modules" / "bootstrap_qt.py",
        SCRIPT_DIR / "src" / "modules" / "bootstrap_presentation.py",
        SCRIPT_DIR / "src" / "modules" / "bootstrap_dispatch.py",
        SCRIPT_DIR / "main" / "qt" / "setup_components.py",
        SCRIPT_DIR / "main" / "qt" / "icons.py",
        SCRIPT_DIR / "src" / "modules" / "launcher.py",
        SCRIPT_DIR / "src" / "modules" / "offline_bootstrap.py",
        SCRIPT_DIR / "src" / "modules" / "bootstrap_board_coverage.py",
        SCRIPT_DIR / "src" / "modules" / "bootstrap_arduino_sources.py",
        SCRIPT_DIR / "src" / "modules" / "package_jobs.py",
        SCRIPT_DIR / "src" / "modules" / "board_preparation.py",
        SCRIPT_DIR / "src" / "modules" / "board_index_targets.py",
        SCRIPT_DIR / "src" / "modules" / "arduino_cli_support.py",
        SCRIPT_DIR / "src" / "modules" / "arduino_board_selection.py",
        SCRIPT_DIR / "src" / "modules" / "platformio_locks.py",
        SCRIPT_DIR / "src" / "modules" / "offline_runtime.py",
        SCRIPT_DIR / "src" / "modules" / "offline_mode.py",
        SCRIPT_DIR / "src" / "modules" / "offline_platformio.py",
        SCRIPT_DIR / "src" / "modules" / "bootstrap_platformio.py",
        SCRIPT_DIR / "src" / "modules" / "bootstrap_seed.py",
        SCRIPT_DIR / "src" / "modules" / "bootstrap_updates.py",
        SCRIPT_DIR / "src" / "modules" / "windows_tool_paths.py",
        SCRIPT_DIR / "src" / "modules" / "mbed_compat.py",
        SCRIPT_DIR / "src" / "modules" / "zephyr_compat.py",
        SCRIPT_DIR / "src" / "modules" / "zephyr_board_aliases.cmake",
        SCRIPT_DIR / "main" / "core" / "board_catalog.py",
        SCRIPT_DIR / "main" / "core" / "package_activity.py",
        SCRIPT_DIR / "main" / "core" / "arduino_backend.py",
        SCRIPT_DIR / "main" / "core" / "arduino_inputs.py",
        SCRIPT_DIR / "main" / "core" / "compiled_cache.py",
        SCRIPT_DIR / "main" / "qt" / "compat_panel.py",
        SCRIPT_DIR / "main" / "qt" / "package_progress.py",
        SCRIPT_DIR / "main" / "qt" / "package_coverage.py",
        SCRIPT_DIR / "main" / "core" / "target_profile.py",
        SCRIPT_DIR / "direct" / "offline-packages.json",
        SCRIPT_DIR / "src" / "modules" / "crash_detector.py",
    )
    rows = []
    for path in tracked:
        try:
            stat = path.stat()
            rows.append((str(path.relative_to(SCRIPT_DIR)), stat.st_size, stat.st_mtime_ns))
        except OSError:
            rows.append((str(path.relative_to(SCRIPT_DIR)), None, None))
    return json.dumps(rows, separators=(",", ":"), sort_keys=True)


def _startup_compatibility_fingerprint() -> str:
    """Detect changed compatibility providers without importing them on warm launch."""
    site = _startup_site_packages_dir()
    rows = []
    for name in _STARTUP_REQUIRED_PACKAGE_FILES:
        try:
            stat = (site / name).stat() if site is not None else None
            rows.append((name, stat.st_size, stat.st_mtime_ns) if stat else (name, None, None))
        except OSError:
            rows.append((name, None, None))
    return json.dumps(rows, separators=(",", ":"))


def _startup_installation_identity() -> str:
    """Return a case-insensitive identity for this deployed app instance."""
    try:
        return str(SCRIPT_DIR.resolve()).casefold()
    except OSError:
        return str(SCRIPT_DIR).casefold()


def _startup_python_identity() -> str:
    """Name the interpreter this launch started in, whatever Setup points children at.

    Setup switches ``sys.executable`` to env/Scripts/python.exe, while the next launch
    starts in src/_python again. Recording the switched path made every snapshot stale,
    so every Windows start ran the whole Bootstrap and repeated its prompts.
    """
    path = Path(_ORIGINAL_PYTHON_EXECUTABLE)
    if path.name.lower() == "pythonw.exe":
        path = path.with_name("python.exe")
    return str(path).casefold()


def _startup_site_packages_dir() -> Path | None:
    """Resolve the current runtime or venv site-packages directory without importing it."""
    current = Path(sys.executable).resolve()

    # Match _spawn_main_gui's preferred runtime. A healthy private Python may
    # launch the installed venv; validating the unused site's packages would
    # incorrectly force setup on every launch after a move or repair.
    venv_dir = SCRIPT_DIR / "env"
    venv_site = venv_dir / "Lib" / "site-packages"
    if sys.platform == "win32" and venv_site.is_dir() and any(
        (venv_dir / "Scripts" / name).is_file() for name in ("pythonw.exe", "python.exe")
    ):
        return venv_site
    
    # 1. Check current runtime directory (e.g. src/_python/Lib/site-packages)
    runtime_site = current.parent / "Lib" / "site-packages"
    if runtime_site.is_dir():
        return runtime_site

    # 2. Check candidate site-packages directories (env or private runtime)
    venv_dir = SCRIPT_DIR / "env"
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    candidates = (
        venv_dir / "Lib" / "site-packages",
        venv_dir / "lib" / version / "site-packages",
        venv_dir / "lib" / "site-packages",
        SCRIPT_DIR / "src" / "_python" / "Lib" / "site-packages",
    )
    for site in candidates:
        if site.is_dir():
            return site
    return None


def _startup_required_paths() -> list[Path]:
    """Return files needed for the prepared workspace and its offline builders."""
    from src.modules.sketch_tool_assets import ASSET_FILES

    site = _startup_site_packages_dir()
    paths = [Path(sys.executable), GUI_SCRIPT]
    paths.extend(SCRIPT_DIR / path for path in ASSET_FILES)
    paths.extend(SCRIPT_DIR / name for name in (
        "src/modules/mbed_compat.py", "src/modules/zephyr_compat.py", "src/modules/zephyr_board_aliases.cmake",
    ))
    paths.extend(SCRIPT_DIR / name for name in (
        "src/editor/index.html", "src/editor/bundle.js", "src/editor/qwebchannel.js",
        "src/editor/project_files.js",
        "src/editor/editor_pairing.js", "src/editor/editor_saves.js", "src/editor/source_navigation.js",
        "src/modules/source_navigation.py", "src/modules/sample_symbols.py",
        "src/editor/terminal.html", "src/assets/xterm/xterm.js", "src/assets/xterm/xterm.css",
    ))
    if site is not None:
        paths.extend(site / name for name in _STARTUP_REQUIRED_PACKAGE_DIRS)
        paths.extend(site / name for name in _STARTUP_REQUIRED_PACKAGE_FILES)
        if sys.platform == "win32":
            paths.extend(site / "PySide6" / name for name in (
                "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "QtSvg.pyd", "QtNetwork.pyd", "QtWebChannel.pyd",
                "QtWebEngineCore.pyd", "QtWebEngineWidgets.pyd", "QtWebEngineProcess.exe",
                "plugins/platforms/qwindows.dll",
            ))
            paths.append(site / "winpty")
    if sys.platform == "win32":
        # Arduino-CLI lives outside the app. find_arduino_cli() drops a stale cache file, so
        # a missing CLI leaves that file absent and sends this launch through setup.
        cli = find_arduino_cli()
        paths.append(Path(cli) if cli else ARDUINO_CLI_CACHE_FILE)
    return paths


def _read_startup_health_snapshot() -> dict | None:
    """Return a valid cached health snapshot, or ``None`` for repair mode."""
    try:
        if _startup_site_packages_dir() is None:
            return None
        data = json.loads(STARTUP_HEALTH_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        if int(data.get("schema", 0)) != STARTUP_HEALTH_SCHEMA:
            return None
        if data.get("installation_root") != _startup_installation_identity():
            return None
        if data.get("python_executable") != _startup_python_identity():
            return None
        if data.get("app_fingerprint") != _startup_app_fingerprint():
            return None
        if data.get("compatibility_fingerprint") != _startup_compatibility_fingerprint():
            return None
        current_python_version = ".".join(str(x) for x in sys.version_info[:3])
        if data.get("python_version") != current_python_version:
            return None
        if not bool(data.get("critical_ready")):
            return None
        if not all(path.exists() for path in _startup_required_paths()):
            return None
        core_dir = str(data.get("platformio_core_dir") or "").strip()
        if core_dir and not Path(core_dir).exists():
            return None
        from src.modules.offline_mode import offline_enabled, startup_ready
        if data.get("offline_enabled", False) != offline_enabled():
            return None
        if not core_dir or not startup_ready(core_dir):
            return None
        return data
    except (OSError, ValueError, TypeError):
        return None


def _write_startup_health_snapshot() -> bool:
    """Persist the successful setup result atomically for future warm launches."""
    temporary: Path | None = None
    try:
        from src.modules.offline_mode import offline_enabled
        if _startup_site_packages_dir() is None:
            return False
        STARTUP_HEALTH_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": STARTUP_HEALTH_SCHEMA,
            "installation_root": _startup_installation_identity(),
            "python_executable": _startup_python_identity(),
            "app_fingerprint": _startup_app_fingerprint(),
            "compatibility_fingerprint": _startup_compatibility_fingerprint(),
            "python_version": ".".join(str(x) for x in sys.version_info[:3]),
            "python_executable_name": Path(sys.executable).name,
            "critical_ready": all(path.exists() for path in _startup_required_paths()),
            "platformio_core_dir": os.environ.get("PLATFORMIO_CORE_DIR", ""),
            "offline_enabled": offline_enabled(),
            "verified_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if not payload["critical_ready"]:
            return False
        temporary = STARTUP_HEALTH_FILE.with_name(
            f"{STARTUP_HEALTH_FILE.name}.tmp-{os.getpid()}"
        )
        temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, STARTUP_HEALTH_FILE)
        return True
    except OSError:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except Exception:
                pass
        return False


def _explicit_setup_requested() -> bool:
    """Return true when the caller intentionally requested repair/setup."""
    requested = {"--repair", "--setup", "--force-setup", "--force-repair", "--reinstall", "--plan", "--board-source"}
    if any(str(arg).lower() in requested for arg in sys.argv[1:]):
        return True
    return (SCRIPT_DIR / ".force_rebuild").exists()


def _available_application_update():
    """Check the canonical GitHub source branch before a normal launch.

    This is independent from component/package update checks below.  The
    request has a short finite timeout so an offline launch remains responsive;
    an available revision is staged only after this function returns it.
    """
    if {"--resume-application-update", "--resume-setup-window"} & set(sys.argv):
        return None
    try:
        from src.modules import app_update
        config = load_bootstrap_config()
        if not app_update.automatic_updates_enabled(config):
            _record_bootstrap_log("UPDATE", "Automatic application updates are disabled by policy.")
            return None
        outcome = []
        # The request timeout does not cover name resolution, which can block for
        # many seconds on poor Wi-Fi while no window is visible yet.
        checker = threading.Thread(
            target=lambda: outcome.append(app_update.check_for_update(
                SCRIPT_DIR, config=config, timeout=app_update.STARTUP_CHECK_TIMEOUT_SECONDS)),
            name="MCUApplicationUpdateCheck", daemon=True)
        checker.start()
        checker.join(app_update.STARTUP_CHECK_BUDGET_SECONDS)
        if not outcome:
            _record_bootstrap_log("UPDATE", "Application update check exceeded its startup budget; continuing.")
            return None
        checked = outcome[0]
        if checked.status == "available":
            _record_bootstrap_log(
                "UPDATE",
                f"GitHub source update available: {checked.candidate.branch}@{checked.candidate.commit[:12]}",
            )
            return checked.candidate
        if checked.status == "current" and checked.candidate is not None:
            _record_bootstrap_log(
                "UPDATE",
                f"GitHub source is current at {checked.candidate.branch}@{checked.candidate.commit[:12]}.",
            )
        if checked.status == "unidentified":
            _record_bootstrap_log("UPDATE", f"Application update check left this copy alone: {checked.detail}")
        if checked.status == "unavailable":
            _record_bootstrap_log("UPDATE", f"Application update check unavailable: {checked.detail}")
        elif checked.status == "skipped":
            _record_bootstrap_log("UPDATE", f"Application update check skipped: {checked.detail}")
    except Exception as exc:
        _record_bootstrap_log("UPDATE", f"Application update check failed safely: {exc}")
    return None


def _install_application_update(candidate) -> bool:
    """Show a bounded Bootstrap stage while verified GitHub source is staged."""
    global _gui
    import threading
    from src.modules import app_update

    gui = BootstrapGUI()
    _gui = gui
    outcome: dict[str, object] = {"installed": False}
    completed = threading.Event()

    def post(callback):
        try:
            gui.root.after(0, callback)
        except Exception:
            # The durable log still records the outcome if a setup view cannot
            # remain open. The worker never needs to call a widget directly.
            _record_bootstrap_log("UPDATE", "Bootstrap update view is no longer available.")

    # This window has one stage, so its bar is the source update itself.
    gui.TOTAL_STEPS = 1
    gui._step_index = 1
    showing = {"block": False}

    def show_progress(update):
        # A live row with a bar, the phase, the transfer rate and the elapsed time:
        # a clone can take minutes on a slow link and must never look frozen.
        row = f"  {app_update.progress_bar(update.percent, 28)}  {update.describe()}"
        showing["block"] = True
        gui.update_platformio_progress_block(row)
        gui.set_status(f"Application update · {update.describe()}")
        if update.percent is not None:
            gui.set_progress_percent(update.percent)

    def progress(update):
        post(lambda update=update: show_progress(update))

    def settle_progress():
        if showing["block"]:
            showing["block"] = False
            gui.clear_platformio_progress_block()

    def report(message: str):
        post(settle_progress)
        post(lambda message=message: gui.log_status(message))

    def worker():
        post(lambda: gui.log_banner())
        post(lambda: gui.log_section("Installing application update"))
        post(lambda: gui.log_status("Checking the GitHub source revision before changing this installation…"))
        try:
            try:
                installed = app_update.apply_source_update(
                    SCRIPT_DIR, candidate, report=report, progress=progress,
                    cancelled=lambda: gui._closed or bool(_update_check_skip_reason(gui)))
                outcome["installed"] = True
                outcome["result"] = installed
                _record_bootstrap_log(
                    "UPDATE",
                    f"Installed GitHub source {installed.candidate.branch}@{installed.candidate.commit[:12]} "
                    f"with {installed.strategy}; changed {installed.changed_files} application files and "
                    f"preserved {installed.preserved_files} protected source paths.",
                )
                post(lambda: gui.log_ok("Verified GitHub source update installed."))
                post(lambda: gui.stop_spinner("Restarting…", ok=True))
                post(lambda: gui.close_after_delay(0.25))
            except Exception as exc:
                outcome["error"] = str(exc)
                post(settle_progress)
                _record_bootstrap_log("UPDATE", f"Application update failed safely: {exc}")
                post(lambda exc=exc: gui.log_warn(f"Application update was not installed: {exc}"))
                post(lambda: gui.stop_spinner("Continuing with the installed application", ok=True))
                post(lambda: gui.close_after_delay(1.25))
        finally:
            completed.set()

    thread = threading.Thread(target=worker, name="MCUApplicationUpdate", daemon=True)
    thread.start()
    gui.mainloop_until_done()
    # Do not let an unexpected view close race the GUI launch against an
    # update worker that is still replacing application files.
    if not completed.is_set():
        _record_bootstrap_log("UPDATE", "Waiting for the owned source update worker to finish safely.")
        completed.wait()
    _gui = None
    return bool(outcome.get("installed"))


def _restart_after_application_update(flag: str = "--resume-application-update",
                                      reason: str = "after a verified application update") -> None:
    """Hand over to a fresh Bootstrap: newly written source, or Qt this one could not load.

    Windows' exec family joins arguments without quoting them, so a folder with a
    space in its name would start Python on a truncated path after this process
    had already gone. A child process quotes correctly and leaves this one able
    to continue if the new Bootstrap fails immediately.
    """
    retained = [str(arg) for arg in sys.argv[1:]
                if arg not in ("--resume-application-update", "--resume-setup-window")]
    try:
        # A source update can alter dependencies outside the inexpensive
        # warm-launch fingerprint, so the restarted Bootstrap must recheck.
        STARTUP_HEALTH_FILE.unlink(missing_ok=True)
    except OSError as exc:
        _record_bootstrap_log("UPDATE", f"Could not clear warm-launch health after source update: {exc}")
    # Setup may have switched sys.executable to the env's console python.exe.
    command = [_ORIGINAL_PYTHON_EXECUTABLE, "-B", str(SCRIPT_DIR / "src" / "modules" / "bootstrap.py"),
               flag, *retained]
    _record_bootstrap_log("UPDATE", f"Restarting Bootstrap {reason}.")
    # This process still holds the launcher lock; the child adopts it from us.
    try:
        restarted = subprocess.Popen(command)
    except OSError as exc:
        # The verified files remain installed. Fall through to the normal
        # launcher instead of abandoning a working application because the
        # current interpreter could not start the new Bootstrap.
        _record_bootstrap_log("UPDATE", f"Could not restart Bootstrap after the source update: {exc}")
        return
    try:
        exit_code = restarted.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        sys.exit(0)
    if exit_code == 0:
        sys.exit(0)
    # Continuing here: take the lock back if the child adopted it.
    if not _write_bootstrap_slot_owner(restarted.pid, os.getpid()):
        # The child's normal atexit cleanup removes its own lock. Windows venvs
        # also insert a redirector, so Popen.pid need not be the Python owner.
        # Exclusive creation restores a released slot without taking another's.
        _bootstrap_try_create_lock_exclusive()
    _record_bootstrap_log("UPDATE", f"Restarted Bootstrap exited early ({exit_code}); continuing from this process.")


def _spawn_main_gui() -> "tuple[subprocess.Popen | None, Path | None]":
    """
    Launch MCU Flasher.exe (if exists) or mcu_flash_gui.py as a detached process.
    Returns a tuple: (Popen object or None, Log Path or None)
    """
    import subprocess as sp

    if "--lite" in sys.argv:
        from src.modules.lite_launch import lite_command
        command = lite_command(SCRIPT_DIR, sys.argv[1:])
        folder = SCRIPT_DIR / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder,
                                         prefix="lite_startup-", suffix=".log", delete=False) as log:
            options = {}
            if sys.platform == "win32":
                startup = sp.STARTUPINFO()
                startup.dwFlags |= sp.STARTF_USESHOWWINDOW
                startup.wShowWindow = 4  # SW_SHOWNOACTIVATE, never inherited SW_HIDE
                options = {"startupinfo": startup, "creationflags": sp.CREATE_NO_WINDOW}
            process = sp.Popen(command, cwd=str(SCRIPT_DIR), stdin=sp.DEVNULL,
                               stdout=log, stderr=log, **options)
            return process, Path(log.name)

    # Skip running the wrapper EXE to prevent relaunch loop; always run Python GUI script


    if not GUI_SCRIPT.exists():
        return None, None

    # Preserve a project passed through an editor-mode restart. Bootstrap is
    # now part of that restart path, so the user should return to the same
    # project instead of being sent back to the project picker.
    gui_args = ["--from-bootstrap"]
    if "--project" in sys.argv:
        try:
            project_index = sys.argv.index("--project")
            if project_index + 1 < len(sys.argv):
                project_candidate = Path(sys.argv[project_index + 1]).resolve(strict=False)
                if project_candidate.exists():
                    gui_args.extend(["--project", str(project_candidate)])
        except Exception:
            pass

    # Also forward any positional file or folder argument
    for index, arg in enumerate(sys.argv[1:], start=1):
        if sys.argv[index - 1] == "--plan":
            continue
        if not arg.startswith("-"):
            try:
                candidate = Path(arg).resolve(strict=False)
                if candidate.exists() and str(candidate) not in gui_args:
                    gui_args.append(str(candidate))
                    break
            except Exception:
                pass

    if "--new-window" in sys.argv:
        gui_args.append("--new-window")

    logs_dir = SCRIPT_DIR / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    gui_log = logs_dir / "gui_crash.log"
    log_fh = None

    if sys.platform == "win32":
        # Check venv python first (env/Scripts/pythonw.exe), then fallback to private runtime (src/_python/)
        venv_pythonw    = SCRIPT_DIR / "env" / "Scripts" / "pythonw.exe"
        venv_python     = SCRIPT_DIR / "env" / "Scripts" / "python.exe"
        private_pythonw = SCRIPT_DIR / "src" / "_python" / "pythonw.exe"
        private_python  = SCRIPT_DIR / "src" / "_python" / "python.exe"

        if venv_pythonw.is_file():
            python_exe = venv_pythonw
        elif venv_python.is_file():
            python_exe = venv_python
        elif private_pythonw.is_file():
            python_exe = private_pythonw
        elif private_python.is_file():
            python_exe = private_python
        else:
            from private_python_guard import get_private_python_exe
            python_exe = get_private_python_exe(prefer_pythonw=True)

        # A writable file is not necessarily unlocked on Windows. Exclusive
        # allocation avoids truncating another window's diagnostics.
        try:
            log_fh = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=logs_dir,
                                                 prefix="gui_startup-", suffix=".log", delete=False)
            gui_log = Path(log_fh.name)
        except OSError:
            pass

        if log_fh is None:
            try:
                log_fh = open(os.devnull, "w", encoding="utf-8")
            except Exception:
                log_fh = open(os.devnull, "w")
        
        # Override inherited hidden window state to ensure the spawned GUI displays normally
        startupinfo = sp.STARTUPINFO()
        startupinfo.dwFlags |= sp.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 1  # SW_SHOWNORMAL
        
        launch_env = os.environ.copy()
        launch_env["MCU_FLASHER_GUI_LOG"] = str(gui_log)
        launch_env["PLATFORMIO_CORE_DIR"] = os.environ.get(
            "PLATFORMIO_CORE_DIR", _get_safe_platformio_core_dir(SCRIPT_DIR)
        )
        # Ensure env/ site-packages and scripts are explicitly on the child environment
        venv_dir = SCRIPT_DIR / "env"
        venv_site = venv_dir / "Lib" / "site-packages"
        venv_scripts = venv_dir / "Scripts"
        if venv_site.is_dir():
            cur_pypath = launch_env.get("PYTHONPATH", "")
            launch_env["PYTHONPATH"] = (str(venv_site) + os.pathsep + cur_pypath).strip(os.pathsep)
        if venv_scripts.is_dir():
            cur_path = launch_env.get("PATH", "")
            launch_env["PATH"] = str(venv_scripts) + os.pathsep + cur_path
            launch_env["VIRTUAL_ENV"] = str(venv_dir)

        # The GUI applies the detected CPU/RAM policy before loading WebEngine.
        # Preserve the caller's flags; hidden views may throttle on small PCs.

        try:
            popen_func = getattr(sp, "_orig_popen", sp.Popen)
            proc = popen_func(
                [str(python_exe), str(GUI_SCRIPT), *gui_args],
                cwd=str(SCRIPT_DIR),
                env=launch_env,
                stdin=sp.DEVNULL,   # never inherit a dead/closed handle from pythonw
                stderr=log_fh,
                stdout=log_fh,
                startupinfo=startupinfo,
                # Console Python is the fallback when pythonw is missing.
                creationflags=sp.CREATE_NO_WINDOW,
            )
            if sys.platform == "win32":
                try:
                    import ctypes
                    ctypes.windll.user32.AllowSetForegroundWindow(proc.pid)
                    ctypes.windll.user32.AllowSetForegroundWindow(-1)
                except Exception:
                    pass
        finally:
            log_fh.close()
    else:
        launch_env = os.environ.copy()
        launch_env["PLATFORMIO_CORE_DIR"] = os.environ.get(
            "PLATFORMIO_CORE_DIR", _get_safe_platformio_core_dir(SCRIPT_DIR)
        )
        proc = sp.Popen(
            [str(python_exe), str(GUI_SCRIPT), *gui_args],
            cwd=str(SCRIPT_DIR),
            env=launch_env,
        )

    return proc, gui_log


def _startup_webview2_ready() -> bool:
    """Check the live Windows runtime before skipping dependency repair."""
    if "--lite" in sys.argv or check_webview2_runtime():
        return True
    _record_bootstrap_log("RECOVERY", "Microsoft Edge WebView2 Runtime is missing. Dependency repair is required.")
    return False


def _try_fast_normal_launch() -> bool:
    """Launch a verified installation locally; fall back to repair on failure."""
    if _explicit_setup_requested() or _read_startup_health_snapshot() is None:
        return False
    try:
        from crash_detector import detect_previous_crash
        if detect_previous_crash().get("crashed") or not _startup_webview2_ready():
            return False
        from src.modules.bootstrap_micropython import offer_pending
        install_requested = "--install-esp-idf" in sys.argv
        if offer_pending(sys.argv, install_requested=install_requested):
            if not HAS_PYSIDE6_BOOTSTRAP:
                # Never a console for optional setup: the full pipeline repairs
                # the window's Qt first, then installs ESP-IDF in that window.
                _record_bootstrap_log("RECOVERY", "ESP-IDF setup needs the Bootstrap window; repairing its Qt runtime first.")
                return False
            gui = BootstrapGUI(text_fallback=False)
            gui.TOTAL_STEPS = 1
            gui.set_status("Preparing ESP-IDF setup…")

            def offer():
                ready = False
                try:
                    ready = gui.offer_micropython(install_requested=install_requested)
                finally:
                    text = ("ESP-IDF is ready. Opening MCU Flasher…" if ready else
                            "Opening MCU Flasher; MicroPython stays unavailable until ESP-IDF is installed.")
                    gui.root.after(0, gui.stop_spinner, text, ready)
                    # A failure stays readable for a moment; the workspace opens either way.
                    gui.root.after(0, gui.close_after_delay, BOOTSTRAP_CLOSE_DELAY_S if ready else 6.0)

            threading.Thread(target=offer, name="MCUBootstrapMicroPython", daemon=True).start()
            gui.mainloop_until_done()
            if install_requested:
                sys.argv.remove("--install-esp-idf")
        proc, _log = _spawn_main_gui()
        if proc is None:
            return False
        try:
            exit_code = proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            return True
        if exit_code == 0:
            return True  # A user may close the picker immediately.
        STARTUP_HEALTH_FILE.unlink(missing_ok=True)
        _record_bootstrap_log("RECOVERY", f"Warm launch exited with code {exit_code}; running dependency repair.")
    except Exception as exc:
        _record_bootstrap_log("WARN", f"Warm launch unavailable: {exc}")
    return False


def _regenerate_venv_console_scripts(venv_dir: Path, venv_python: Path) -> bool:
    """Force pip to rewrite this venv's console-script launcher stubs (.exe files
    like pio.exe, esptool.exe, platformio.exe) so they point at the venv's
    CURRENT interpreter path.

    Those .exe files are thin, pip-generated wrappers with the absolute path
    to python.exe baked into the compiled binary at install time -- not a
    text file, so pyvenv.cfg/activate-script repair (see
    _repair_venv_in_place) never touches them. When the whole project folder
    is copied or moved to a different drive/username (e.g. handed off to a
    different user, or a copy left over on another drive), those stubs still
    point at the OLD location and fail with:
        "Fatal error in launcher: Unable to create process ..."
    even though `venv_python -c "import sys"` succeeds and the interpreter
    itself is perfectly fine. Re-running pip install --force-reinstall
    --no-deps on the packages that ship console scripts regenerates every
    stub against the venv's actual current path -- no re-download of
    dependencies, just a fast local rewrite of the entry-point wrappers.

    This is username/drive-agnostic: venv_dir and venv_python are always
    passed in as whatever this project's *current* location resolves to
    (SCRIPT_DIR / "env"), never a hardcoded path.
    """
    if not venv_python.exists():
        return False

    # Packages known to install their own .exe console-script wrappers that
    # this project actually invokes directly (pio.exe / platformio.exe /
    # esptool.exe). Extend this list if a future dependency adds one.
    console_script_packages = ["platformio", "esptool"]

    try:
        subprocess.run(
            [str(venv_python), "-m", "pip", "install",
             "--force-reinstall", "--no-deps", "--no-warn-script-location",
             *console_script_packages],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return True
    except Exception:
        return False


def _venv_console_scripts_are_stale(venv_dir: Path) -> bool:
    """Best-effort check: does pio.exe's own on-disk location differ from
    where this venv currently lives? A moved/copied venv's .exe stubs still
    have their ORIGINAL creation path baked in, but we can't read that
    without executing them (which is exactly what fails) -- so instead we
    just try running pio.exe directly and see whether Windows can even
    launch it. A clean, fast, side-effect-free probe."""
    scripts_dir = venv_dir / "Scripts" if sys.platform == "win32" else venv_dir / "bin"
    pio_exe = scripts_dir / ("pio.exe" if sys.platform == "win32" else "pio")
    if not pio_exe.exists():
        return False  # nothing to regenerate yet -- first-ever install path handles this
    try:
        res = subprocess.run(
            [str(pio_exe), "--version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return res.returncode != 0
    except Exception:
        return True  # launch itself failed (e.g. the "Unable to create process" case) -> stale


def _repair_venv_in_place(venv_dir: Path, host_python: Path) -> bool:
    """Repair pyvenv.cfg and activation scripts in-place when venv is moved to a new device or path."""
    try:
        cfg_path = venv_dir / "pyvenv.cfg"
        if not cfg_path.is_file():
            return False

        host_py_resolved = host_python.resolve()
        host_dir = str(host_py_resolved.parent)
        host_exe = str(host_py_resolved)
        abs_venv_dir = str(venv_dir.resolve())

        # 1. Update pyvenv.cfg
        lines = cfg_path.read_text(encoding="utf-8", errors="replace").splitlines()
        new_lines = []
        for line in lines:
            stripped = line.strip()
            if stripped.lower().startswith("home =") or stripped.lower().startswith("home="):
                new_lines.append(f"home = {host_dir}")
            elif stripped.lower().startswith("executable =") or stripped.lower().startswith("executable="):
                new_lines.append(f"executable = {host_exe}")
            elif stripped.lower().startswith("base-prefix =") or stripped.lower().startswith("base-prefix="):
                new_lines.append(f"base-prefix = {host_dir}")
            elif stripped.lower().startswith("base-exec-prefix =") or stripped.lower().startswith("base-exec-prefix="):
                new_lines.append(f"base-exec-prefix = {host_dir}")
            elif stripped.lower().startswith("base-executable =") or stripped.lower().startswith("base-executable="):
                new_lines.append(f"base-executable = {host_exe}")
            else:
                new_lines.append(line)
        cfg_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

        # 2. Update activation scripts
        if sys.platform == "win32":
            act_bat = venv_dir / "Scripts" / "activate.bat"
            if act_bat.is_file():
                bat_lines = act_bat.read_text(encoding="utf-8", errors="replace").splitlines()
                new_bat_lines = []
                for b_line in bat_lines:
                    s_b = b_line.strip().lower()
                    if s_b.startswith('set "virtual_env=') or s_b.startswith('set virtual_env='):
                        new_bat_lines.append(f'set "VIRTUAL_ENV={abs_venv_dir}"')
                    else:
                        new_bat_lines.append(b_line)
                act_bat.write_text("\n".join(new_bat_lines) + "\n", encoding="utf-8")

            act_ps1 = venv_dir / "Scripts" / "Activate.ps1"
            if act_ps1.is_file():
                ps1_lines = act_ps1.read_text(encoding="utf-8", errors="replace").splitlines()
                new_ps1_lines = []
                for p_line in ps1_lines:
                    if "$env:VIRTUAL_ENV" in p_line:
                        new_ps1_lines.append(f'$env:VIRTUAL_ENV="{abs_venv_dir}"')
                    else:
                        new_ps1_lines.append(p_line)
                act_ps1.write_text("\n".join(new_ps1_lines) + "\n", encoding="utf-8")
        else:
            act_sh = venv_dir / "bin" / "activate"
            if act_sh.is_file():
                sh_lines = act_sh.read_text(encoding="utf-8", errors="replace").splitlines()
                new_sh_lines = []
                for s_line in sh_lines:
                    if s_line.strip().startswith('VIRTUAL_ENV='):
                        new_sh_lines.append(f'VIRTUAL_ENV="{abs_venv_dir}"')
                    else:
                        new_sh_lines.append(s_line)
                act_sh.write_text("\n".join(new_sh_lines) + "\n", encoding="utf-8")
        return True
    except Exception:
        return False


def _install_arduino_cli_machine_only() -> bool:
    """Install Arduino-CLI itself without prewarming per-user board cores.

    The elevated helper runs this once: winget first, the bundled MSI otherwise.
    """
    if sys.platform != "win32":
        return True
    if find_arduino_cli() or _install_arduino_cli_with_winget():
        return True

    msi_path = SCRIPT_DIR / "installers" / "arduino-cli.msi"
    if not _is_valid_msi(msi_path):
        if not _refresh_bundled_msi():
            return False
    if not _run_arduino_cli_msi(msi_path):
        return False
    return find_arduino_cli() is not None


def _run_privileged_first_run_tasks() -> bool:
    """Run machine-level first-run installers under one elevated process.

    This compatibility entry point remains for older launchers.  The current
    VBS/Python launch chain elevates before bootstrap starts, so normal setup
    already runs under the same token and does not need this helper.
    """
    global _gui
    if sys.platform != "win32":
        return True
    if not _is_process_elevated():
        return False

    # The helper is commonly launched with pythonw.exe, where stdout/stderr may
    # not exist.  Route bootstrap logging/progress calls to a no-op sink instead
    # of allowing print() fallbacks to crash the hidden elevated process.
    class _SilentPrivilegedGUI:
        _closed = False
        def __getattr__(self, _name):
            return lambda *args, **kwargs: None

    _gui = _SilentPrivilegedGUI()
    critical_ok = True

    # Install the complete Windows set once while this helper owns the elevated
    # token: winget where it packages the component, the bundled installer otherwise.
    installer_results = _ensure_bundled_windows_installers(
        machine_only_arduino=True
    )
    critical_ok = bool(installer_results.get("arduino_cli", False))

    # Best effort: if Node/npm is absent, let the already-elevated helper
    # install Node LTS now (winget first, then direct MSI fallback).  OpenCode
    # itself is still installed later by the NORMAL user process so npm -g
    # targets that user's APPDATA.
    try:
        if not _find_usable_npm_cmd():
            _install_nodejs_lts()
    except Exception:
        pass

    return critical_ok


def _missing_machine_components() -> list[str]:
    """Components worth one Administrator approval because no account-only copy serves.

    Arduino CLI, WebView2 and Node.js install for this account without permission,
    so only the USB drivers decide whether Windows is asked at all.
    """
    missing = []
    if not check_cp210x_driver() and _is_valid_exe(_cp210x_installer()):
        missing.append("cp210x")
    # Skip CH34x when its installer is not bundled with this deployment.
    if not check_ch34x_driver() and _ch34x_installer_available():
        missing.append("ch34x")
    return missing


def _request_first_run_privileged_setup(gui: Optional[BootstrapGUI] = None) -> bool:
    """Request at most one UAC consent prompt for first-run system installers.

    The normal launcher requests elevation before bootstrap starts.  This
    function remains defensive for direct bootstrap invocation and avoids
    spawning a second elevated helper when the current process already owns
    the Administrator token.
    """
    if sys.platform != "win32":
        return True
    if _is_process_elevated():
        # The VBS launcher or an administrator shortcut already supplied a
        # full token. Spawning this helper again only duplicates installer
        # work and can make concurrent MSI logging fail.
        status("Setup is already running as Administrator; no extra elevation helper is needed.")
        return True

    ledger = _prompt_ledger()
    if _explicit_setup_requested():
        ledger.forget()
    missing = _missing_machine_components()
    if not missing:
        return True
    asking = [name for name in missing if not ledger.settled(name, _component_installer(name))]
    if not asking:
        status("System components without permission stay as they are: " + ", ".join(missing)
               + ". Run Setup with --repair to be asked again.")
        return True
    for name in missing:
        ledger.record(name, "asked", _component_installer(name))

    if gui:
        gui.set_status("Requesting Administrator permission once for first-run system components...")
        gui.start_busy(start_pct=5, cap_pct=92)
    status("First run: requesting Administrator permission once for system components...")

    try:
        # Execute this same bootstrap module in a special helper mode.  Use the
        # original host interpreter captured before sys.executable was pointed at
        # the new venv.
        helper_python = _ORIGINAL_PYTHON_EXECUTABLE
        helper_script = str(Path(__file__).resolve())
        exit_code = _shell_execute_elevated_wait(
            helper_python,
            [helper_script, "--privileged-first-run"],
            timeout=1200,
        )
        still_missing = _missing_machine_components()
        for name in missing:
            ledger.record(name, "failed" if name in still_missing else "done", _component_installer(name))
        if exit_code == 0 and not still_missing:
            ok("First-run system components prepared with one Administrator approval.")
            return True
        warn(f"System components still missing after setup: {', '.join(still_missing) or 'none'} "
             f"(helper exit {exit_code}). They are not asked for again until Setup runs with --repair.")
        return False
    except PermissionError:
        for name in missing:
            ledger.record(name, "declined", _component_installer(name))
        warn("Administrator permission was declined. It is not asked for again until Setup runs with --repair.")
        return False
    except Exception as exc:
        for name in missing:
            ledger.record(name, "failed", _component_installer(name))
        warn(f"Could not complete one-time elevated setup: {exc}")
        return False
    finally:
        if gui:
            gui.stop_busy(restore_step=True)


def _prepare_bundled_windows_installers(
    gui: Optional[BootstrapGUI] = None,
) -> tuple[bool, bool, dict[str, bool]]:
    """Prepare the Windows installer bundle without nesting elevation.

    Returns ``(already_elevated, privileged_setup_ok, direct_results)``.
    When a VBS/admin shortcut already supplied elevation, the bundle runs in
    this bootstrap process. Otherwise the one-shot elevated helper owns it.
    """
    if sys.platform != "win32":
        return False, True, {}

    already_elevated = _is_process_elevated()
    privileged_setup_ok = _request_first_run_privileged_setup(gui)
    direct_results = (
        _ensure_bundled_windows_installers() if already_elevated else {}
    )
    return already_elevated, privileged_setup_ok, direct_results


def _activate_bootstrap_venv(venv_dir: Path, venv_python: Path) -> bool:
    """Point this bootstrap process at an existing venv without reopening its UI."""
    if not venv_python.exists():
        return False

    # A copied/malformed venv can point pyvenv.cfg back to its own
    # env\Scripts\python.exe. Python then recursively launches itself before
    # any application code gets a chance to repair it. Repair from the host
    # interpreter first, while this process is still healthy.
    try:
        current_exe = Path(_ORIGINAL_PYTHON_EXECUTABLE).resolve()
        if venv_dir.resolve() not in current_exe.parents:
            _repair_venv_in_place(venv_dir, current_exe)
    except Exception:
        pass

    functional = False
    try:
        res = subprocess.run(
            [str(venv_python), "-c", "import sys"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if res.returncode == 0:
            functional = True
    except Exception:
        pass

    if not functional:
        # Attempt in-place repair using host Python
        _repair_venv_in_place(venv_dir, Path(sys.executable))
        try:
            res = subprocess.run(
                [str(venv_python), "-c", "import sys"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            if res.returncode == 0:
                functional = True
        except Exception:
            pass

    if not functional:
        return False

    # The `import sys` probe above only proves the raw interpreter works --
    # it says nothing about pio.exe/esptool.exe, whose launch path is baked
    # in separately at install time (see _regenerate_venv_console_scripts).
    # A venv copied here from a different drive/username can pass that probe
    # while pio.exe is still completely dead, so check it explicitly.
    if _venv_console_scripts_are_stale(venv_dir):
        _regenerate_venv_console_scripts(venv_dir, venv_python)

    try:
        if sys.platform == "win32":
            site_packages = venv_dir / "Lib" / "site-packages"
            scripts_dir = venv_dir / "Scripts"
        else:
            try:
                site_packages = next((venv_dir / "lib").glob("python*/site-packages"))
            except StopIteration:
                site_packages = venv_dir / "lib" / "site-packages"
            scripts_dir = venv_dir / "bin"
        if site_packages.is_dir():
            site_path = str(site_packages)
            # Remove any host site-packages so bootstrap doesn't accidentally resolve host packages
            sys.path = [p for p in sys.path if "site-packages" not in p.lower() or p.lower() == site_path.lower()]
            if site_path not in sys.path:
                sys.path.insert(0, site_path)
        os.environ["VIRTUAL_ENV"] = str(venv_dir)
        os.environ["PATH"] = str(scripts_dir) + os.pathsep + os.environ.get("PATH", "")
        # All bootstrap subprocesses use this value, so pip and the final
        # GUI launch now target env without starting a second bootstrap GUI.
        sys.executable = str(venv_python)
        return True
    except Exception:
        return False



def _stop_offline_setup_process(process, descendants=()):
    """Reap the original preparation child and identity-checked descendants."""
    job = getattr(process, "_mcu_setup_job", None)
    if job is not None:
        job.stop()
        process.wait(timeout=3)
        return

    import psutil
    captured = getattr(process, "_mcu_setup_descendants", {})
    for child in descendants:
        try:
            captured[(child.pid, child.create_time())] = child
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass
    if process.poll() is None:
        try:
            for child in psutil.Process(process.pid).children(recursive=True):
                captured[(child.pid, child.create_time())] = child
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass
    descendants = tuple(captured.values())
    process._mcu_setup_descendants = captured
    for child in reversed(descendants):
        try:
            child.kill()  # psutil checks creation identity before signalling.
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass
    if process.poll() is None:
        if sys.platform != "win32":
            import signal
            try:
                # Native children start in their own session. An unreaped
                # live Popen still owns this PID; never signal an exited one.
                if os.getpgid(process.pid) == process.pid:
                    os.killpg(process.pid, signal.SIGTERM)
                else:
                    process.terminate()
            except (ProcessLookupError, OSError):
                pass
        else:
            process.terminate()  # The captured Windows process handle.
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=3)
    if descendants:
        _, remaining = psutil.wait_procs(descendants, timeout=1)
        for child in remaining:
            try:
                if child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                    raise TimeoutError("An owned board-preparation child has not stopped")
            except psutil.NoSuchProcess:
                pass


def _stream_offline_setup_output(gui, process, *, completion_timeout=10, drain_timeout=2):
    """Monitor one owned child without treating quiet local work as a stall."""
    from collections import deque
    from queue import Empty, Full, Queue
    import psutil
    from src.modules.bootstrap_output import PackageOutput, output_chunks
    signals = getattr(gui, "_signals", None)
    if threading.get_ident() == getattr(signals, "thread_id", None):
        raise RuntimeError("Offline setup output must be read on the setup worker, not the GUI thread")
    pending = deque()
    condition = threading.Condition()
    protected = {"fail", "warn", "clear"}
    scheduled = False

    def closed():
        return getattr(gui, "_closed", False) or getattr(signals, "_closed", False)

    def flush():
        nonlocal scheduled
        with condition:
            batch = tuple(pending)
            pending.clear()
            scheduled = False
            condition.notify_all()
        for kind, text in batch:
            if closed():
                return
            if kind == "progress":
                gui.update_platformio_progress_block(text)
                gui.set_status(text.splitlines()[0].strip())
            elif kind == "clear":
                gui.clear_platformio_progress_block()
            elif kind == "status":
                gui.set_status(text)
            else:
                getattr(gui, "log_" + kind)(text)

    def enqueue(kind, text):
        nonlocal scheduled
        with condition:
            if closed():
                return
            if kind == "progress" and pending and pending[-1][0] == "progress":
                pending[-1] = (kind, text)
            else:
                while len(pending) >= 64:
                    for index, (old_kind, _) in enumerate(pending):
                        if old_kind not in protected:
                            del pending[index]
                            break
                    else:
                        if kind not in protected or closed():
                            return
                        # Only the setup worker waits. The GUI flush releases
                        # this lock before rendering and never waits on output.
                        condition.wait(0.05)
                        continue
                    break
                pending.append((kind, text))
            schedule = not scheduled
            scheduled = True
        if schedule:
            gui.root.after(0, flush)

    if completion_timeout <= 0 or drain_timeout <= 0:
        raise ValueError("Preparation completion bounds must be positive")
    chunks = Queue(maxsize=32)
    stopped = threading.Event()
    done = getattr(gui, "_offline_setup_done", None)
    if done is None:
        done = gui._offline_setup_done = threading.Event()
    done.clear()
    descendants = {}
    stream_done = False
    eof_time = None
    exit_time = None
    exit_started = None
    next_capture = 0.0
    complete = False
    reader = None
    reader_started = False
    output = PackageOutput(enqueue)

    def deliver(kind, text=""):
        while not stopped.is_set():
            try:
                chunks.put((kind, text), timeout=.1)
                return
            except Full:
                continue

    def read_output():
        try:
            for chunk in output_chunks(process.stdout):
                if stopped.is_set():
                    return
                for offset in range(0, len(chunk), 4096):
                    deliver("data", chunk[offset:offset + 4096])
        except (OSError, ValueError) as error:
            deliver("error", str(error))
        finally:
            deliver("end")

    try:
        reader = threading.Thread(target=read_output, name="BootstrapBoardPackOutput", daemon=True)
        reader.start()
        reader_started = True
        while True:
            if closed():
                raise InterruptedError("Board preparation stopped because Setup was closed")
            now = time.monotonic()
            code = process.poll()
            if code is None and now >= next_capture:
                next_capture = now + .25
                try:
                    for identity, child in tuple(descendants.items()):
                        if not child.is_running() or child.status() == psutil.STATUS_ZOMBIE:
                            descendants.pop(identity, None)
                    for child in psutil.Process(process.pid).children(recursive=True):
                        descendants[(child.pid, child.create_time())] = child
                    if len(descendants) > 512:
                        raise RuntimeError("Board preparation exceeded the supported child-process bound")
                except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                    pass
            if code is not None and exit_time is None:
                exit_time = now
                exit_started = now
            if exit_started is not None and now - exit_started >= drain_timeout:
                # A surviving owned writer cannot extend teardown merely by
                # printing. Separately allow completed output to drain below.
                for child in descendants.values():
                    try:
                        if child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                            raise RuntimeError("Board preparation exited before its owned children finished")
                    except psutil.NoSuchProcess:
                        pass
            if stream_done and code is not None:
                for child in descendants.values():
                    try:
                        if child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                            raise RuntimeError("Board preparation exited before its owned children finished")
                    except psutil.NoSuchProcess:
                        pass
                job = getattr(process, "_mcu_setup_job", None)
                if job is not None and job.active_count():
                    raise RuntimeError("Board preparation exited while an owned Windows worker was still running.")
                output.finish()
                complete = True
                return process.wait(timeout=completion_timeout)
            if stream_done and now - eof_time >= completion_timeout:
                raise TimeoutError("Board preparation closed its output but did not finish; its child was stopped")
            if exit_time is not None and not stream_done and now - exit_time >= drain_timeout:
                raise RuntimeError("Board preparation exited while a child still held its output; remaining children were stopped")
            try:
                kind, chunk = chunks.get(timeout=.1)
            except Empty:
                continue
            if kind == "data":
                # Draining a completed child's queued output is legitimate
                # progress, even when parsing is slow on a constrained host.
                if exit_time is not None:
                    exit_time = time.monotonic()
                _record_bootstrap_log("OFFLINE", chunk.rstrip())
                output.feed(chunk)
            elif kind == "error":
                raise OSError(f"Board preparation output failed: {chunk}")
            elif kind == "end":
                stream_done = True
                eof_time = time.monotonic()
    finally:
        stopped.set()
        try:
            if not complete:
                reported = False
                job = getattr(process, "_mcu_setup_job", None)
                job_deadline = time.monotonic() + 7.0
                while True:
                    try:
                        _stop_offline_setup_process(process, descendants.values())
                        break
                    except (OSError, subprocess.TimeoutExpired, psutil.Error) as error:
                        # Never release the package-store lease or let the
                        # bootstrap host exit while a writer still runs.
                        if not reported:
                            _record_bootstrap_log("WARN", f"Waiting for owned board-preparation children to stop: {error}")
                            reported = True
                        if job is not None and time.monotonic() >= job_deadline:
                            # Close the kill-on-close handle in finally and
                            # keep readiness uncertified for the next run.
                            raise RuntimeError("Board preparation did not stop within its shutdown budget.") from error
                        time.sleep(.25)
        finally:
            try:
                if reader_started:
                    reader.join(timeout=1)
                if not reader_started or not reader.is_alive():
                    try:
                        process.stdout.close()
                    except (OSError, ValueError):
                        pass
            finally:
                try:
                    job = getattr(process, "_mcu_setup_job", None)
                    if job is not None:
                        job.close()
                finally:
                    done.set()


def _bootstrap_tool_store_lease(gui, core):
    """Serialize host repair with downloaded board preparation and live builds.

    Call on the setup worker only; the context ends before workspace launch.
    Keep the caller's short core path for manager processes while the lease
    canonicalizes only its identity.
    """
    from src.modules.package_jobs import package_store_lease
    signals = getattr(gui, "_signals", None)
    if threading.get_ident() == getattr(signals, "thread_id", None):
        raise RuntimeError("Tool-store preparation must wait on the setup worker, not the GUI thread")
    def queued():
        gui.root.after(0, lambda: gui.log_status(
            "Waiting for active builds or board preparation before repairing toolchains…"))
    return package_store_lease(core, mode="prepare", wait=True, on_wait=queued,
                               root=getattr(gui, "_package_event_root", None))


def _heal_board_preparation(gui, core, boards_dir, *, force=False) -> list[str]:
    """Return board preparation to its last safe point when it was stopped part-way."""
    from src.modules import bootstrap_recovery
    try:
        actions = bootstrap_recovery.heal(core, boards_dir, force=force)
    except Exception:
        _record_bootstrap_exception("Healing an interrupted board preparation failed")
        return []
    if actions and not force:
        gui.root.after(0, lambda: gui.log_warn(
            "The last board preparation was stopped before it finished. "
            "Returning to the last safe point and continuing where it left off."))
    for action in actions:
        _record_bootstrap_log("INFO", f"Board preparation recovery: {action}")
        gui.root.after(0, lambda action=action: gui.log_dim(f"  • {action}"))
    return actions


def _run_setup_in_thread(gui: BootstrapGUI):
    """
    Runs all dependency checks on a background thread so the setup window
    stays responsive (spinner keeps animating, window stays draggable).

    When complete, posts a callback to the main thread to close the
    bootstrap window and launch the main GUI.
    """
    try:
        def _log_worker_start():
            gui.log_banner()
            gui.log_dim(f"Detailed run log: {get_bootstrap_log_file()}")
            gui.log_status("Bootstrap worker started; every setup result is being recorded.")
            if _BOOTSTRAP_STARTUP_NOTE:
                gui.log_dim(_BOOTSTRAP_STARTUP_NOTE)

        gui.root.after(0, _log_worker_start)

        # PlatformIO setup is a repair/install concern, not an import-time
        # concern.  Keep directory/junction/configuration work on this worker
        # so a normal launch can skip it entirely.
        from src.modules.package_jobs import package_core_directory
        with _bootstrap_tool_store_lease(gui, package_core_directory()):
            _configure_platformio_environment(SCRIPT_DIR)
            _neutralize_conflicting_global_platformio_config()

        if sys.platform == "win32":
            try:
                from win_subprocess_hide import install_venv_site_hook
                install_venv_site_hook(SCRIPT_DIR)
            except Exception:
                pass

        # ── Auto-heal Private Python Runtime & Environment ─────────────
        if sys.platform == "win32":
            gui.root.after(0, lambda: gui.log_section("Checking Python Runtime Environment"))
            heal_result = _heal_private_python_runtime()
            current_py_resolved = Path(sys.executable).resolve()
            in_private_src = (SCRIPT_DIR / "src" / "_python").resolve() in current_py_resolved.parents or current_py_resolved == (SCRIPT_DIR / "src" / "_python" / "python.exe").resolve()
            if not heal_result and not in_private_src:
                fatal = ("Fatal Error: System Python installed on host PC is strictly denied. "
                         "MCU Flasher requires the private runtime at src/_python/.")
                gui.root.after(0, lambda: gui.log_fail(fatal))
                if gui._app is None:  # No window shows that line, and nothing would end this process.
                    gui.show_error("MCU Flasher by Naph — Setup Error", f"{fatal}\n\nLog: {get_bootstrap_log_file()}")
                    gui.close()
                return False
            if not ensure_python_system_environment():
                gui.root.after(0, lambda: gui.log_warn("Could not permanently update System environment variables."))

        # ── Venv setup ────────────────────────────────────────────────
        venv_dir = SCRIPT_DIR / "env"
        if sys.platform == "win32":
            venv_python = venv_dir / "Scripts" / "python.exe"
        else:
            venv_python = venv_dir / "bin" / "python"

        current_python = Path(sys.executable).resolve()
        is_in_venv = False
        venv_created_this_run = False
        try:
            is_in_venv = venv_dir.resolve() in current_python.parents
        except Exception:
            pass

        # When bootstrap was started by a system Python but env already
        # exists, keep this window and switch its child commands to env.
        if not is_in_venv and venv_python.exists():
            gui.root.after(0, lambda: gui.log_section("Python Environment"))
            if _activate_bootstrap_venv(venv_dir, venv_python):
                gui.root.after(0, lambda: gui.log_ok("Existing env folder found; using it."))
                is_in_venv = True
                try:
                    _preseed_venv_site_packages(venv_dir)
                except Exception:
                    pass
            else:
                gui.root.after(0, lambda: gui.log_warn(
                    "Existing env could not be activated; it will be recreated."
                ))

        if not is_in_venv:
            is_portable = ((SCRIPT_DIR / "src" / "_python").resolve() in current_python.parents or (SCRIPT_DIR / "_python").resolve() in current_python.parents)

            gui.root.after(0, lambda: gui.log_section("Setting up Python Environment"))

            # Remove any leftover corrupted env folder so venv.create()
            # doesn't hang on a half-baked directory (most common cause of
            # "stuck at Creating virtual environment" reports).
            if venv_dir.exists():
                gui.root.after(0, lambda: gui.log_status("Removing stale env folder…"))
                try:
                    shutil.rmtree(venv_dir, ignore_errors=True)
                except Exception:
                    pass

            venv_created = False
            try:
                import venv as _venv
                gui.root.after(0, lambda: gui.log_status("Creating virtual environment in 'env'…"))

                # Create skeleton first with with_pip=False (fast ~100ms, avoids ensurepip hangs on Windows/Python 3.14)
                _venv.create(str(venv_dir), with_pip=False, clear=True,
                             symlinks=sys.platform != "win32")

                # Pre-seed all packages from base Python site-packages into target venv (~0.1s)
                try:
                    _preseed_venv_site_packages(venv_dir)
                except Exception:
                    pass

                gui.root.after(0, lambda: gui.log_ok("Virtual environment created."))
                venv_created = True
            except Exception as venv_error:
                gui.root.after(0, lambda venv_error=venv_error: gui.log_warn(
                    f"Built-in venv setup failed ({venv_error}); trying the Python command fallback."
                ))
                # Clean up partial/broken env before the subprocess attempt
                try:
                    shutil.rmtree(venv_dir, ignore_errors=True)
                except Exception:
                    pass
                if is_portable:
                    gui.root.after(0, lambda: gui.log_status("Embeddable Python — installing directly…"))
                else:
                    try:
                        gui.root.after(0, lambda: gui.log_status("Creating venv via subprocess…"))
                        subprocess.run(
                            [sys.executable, "-m", "venv", "--without-pip", str(venv_dir)],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL,
                            timeout=30,
                            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                            check=True,
                        )
                        gui.root.after(0, lambda: gui.log_ok("Virtual environment created (subprocess fallback)."))
                        venv_created = True
                        try:
                            _preseed_venv_site_packages(venv_dir)
                        except Exception:
                            pass
                    except Exception:
                        gui.root.after(0, lambda: gui.log_fail("Could not create virtual environment."))
                        if not is_portable:
                            gui.root.after(0, lambda: gui.log_warn(
                                "Installing into global Python (recommend Python with venv support)."))
                        else:
                            gui.root.after(0, lambda: gui.log_ok("Proceeding with portable Python."))

            if venv_created:
                if _clear_editor_config_after_new_environment():
                    gui.root.after(0, lambda: gui.log_ok(
                        "Fresh env detected; removed stale app-local editor metadata; saved editor preference preserved."
                    ))

                if sys.platform == "win32":
                    try:
                        from win_subprocess_hide import install_venv_site_hook
                        install_venv_site_hook(SCRIPT_DIR)
                    except Exception:
                        pass

                if not venv_python.exists():
                    def _no_venv():
                        gui.log_fail(f"venv Python not found at {venv_python}")
                        gui.stop_spinner("Setup failed", ok=False)
                        gui.show_error("MCU Upload GUI — Error",
                                       f"Virtual environment Python not found:\n{venv_python}")
                        gui.close_after_delay()
                    gui.root.after(0, _no_venv)
                    return

                if _activate_bootstrap_venv(venv_dir, venv_python):
                    gui.root.after(0, lambda: gui.log_ok(
                        "env folder created; continuing setup in this window."
                    ))
                else:
                    def _venv_activate_fail():
                        gui.log_fail(f"Could not activate env at {venv_python}")
                        gui.stop_spinner("Setup failed", ok=False)
                        gui.show_error("MCU Upload GUI — Error",
                                       f"Virtual environment could not be activated:\n{venv_python}")
                        gui.close_after_delay()
                    gui.root.after(0, _venv_activate_fail)
                    return

        # The setup window needs Qt. Restore only Qt while no window can show, so
        # installers, packages and every repair below appear in Bootstrap's window.
        if gui._app is None:
            restored = "--resume-setup-window" in sys.argv
            if not restored and any(name.partition(".")[0] in ("PySide6", "shiboken6") for name in sys.modules):
                # Windows cannot replace Qt files this process loaded; restore Qt in a fresh Bootstrap.
                gui.restart_for_window = True
                gui.close()
                return
            if not ensure_pip() or not ensure_pip_packages_parallel(gui, package_ids={"pyside6"}):
                _record_bootstrap_log("ERROR", "PySide6 for the setup window could not be installed.")
                gui.show_error("MCU Flasher by Naph — Setup Error",
                               "MCU Flasher could not install PySide6, which its setup window needs.\n\n"
                               "Check the internet connection, then start MCU Flasher again.\n\n"
                               f"Log: {get_bootstrap_log_file()}")
                gui.close()
                return
            if not gui.request_qt_promotion(timeout=90):  # Above the window probe's 60 s.
                if restored:
                    detail = globals().get("_BOOTSTRAP_QT_IMPORT_ERROR", "") or "Qt could not start"
                    gui.show_error("MCU Flasher by Naph — Setup Error",
                                   f"MCU Flasher's setup window could not open: {detail}\n\n"
                                   f"Log: {get_bootstrap_log_file()}")
                else:
                    gui.restart_for_window = True
                gui.close()
                return

        # On Windows, batch machine-level installs (WebView2, Arduino CLI,
        # CP210x, Node LTS) into one elevated helper. If the VBS launcher was
        # already run as Administrator, install the bundled Windows set right
        # here with the existing token instead of spawning a second helper.
        (
            bootstrap_is_elevated,
            privileged_setup_ok,
            bundled_installer_results,
        ) = _prepare_bundled_windows_installers(gui)

        def _fail_and_exit(component: str, detail: str = ""):
            def _on_gui():
                gui.log_fail(f"Installation/Setup failed for {component}.")
                if detail:
                    gui.log_fail(f"  {detail}")
                gui.log_fail("Setup aborted. Application cannot proceed.")
                gui.stop_spinner("Setup failed", ok=False)
                err_msg = f"Failed to download/install {component}.\n\n"
                if detail:
                    err_msg += f"Details: {detail}\n\n"
                err_msg += "Setup cannot proceed. Please resolve the error and try again."
                gui.show_error("MCU Flasher by Naph — Setup Error", err_msg)
                gui.close_after_delay()
            gui.root.after(0, _on_gui)

        # ── pip & Python Dependencies (Multithreaded Parallel Install) ─────
        gui.root.after(0, lambda: gui.log_section("Checking pip & Python Dependencies"))
        if not ensure_pip():
            _fail_and_exit("pip", "pip could not be installed.")
            return

        if not ensure_pip_packages_parallel(gui):
            if getattr(gui, "restart_for_window", False):
                return  # A fresh Bootstrap repairs the Qt this one runs on.
            _fail_and_exit("Python Dependencies", "One or more required pip packages failed to install.")
            return
        gui.root.after(0, lambda: gui.log_ok(
            "All core and application dependencies verified."
        ))
        # A repaired runtime reports through plain text during pip. Once Qt is
        # verified, switch its view before the larger board-tool preparation.
        gui.request_qt_promotion()
        # Keep the application environment separate from the bootstrap host.
        # Copying only absent venv files back to the base combines new metadata
        # with older package code and can leave several versions advertised.

        # ── Windows terminal and AI Assistant runtime ─────────────────
        gui.root.after(0, lambda: gui.log_section("Checking Microsoft Edge WebView2 Runtime"))
        if not _check_import_pywebview():
            gui.root.after(0, lambda: gui.log_warn(
                "pywebview failed its fresh-interpreter verification."
            ))
            _fail_and_exit(
                "pywebview",
                "The Windows terminal and AI Assistant dependency could not be imported after installation. "
                "Bootstrap will not launch the GUI with an incomplete dependency set.",
            )
            return
        elif sys.platform == "win32" and not ensure_webview2_runtime():
            gui.root.after(0, lambda: gui.log_warn(
                "WebView2 Runtime installation did not pass post-install verification."
            ))
            _fail_and_exit(
                "Microsoft Edge WebView2 Runtime",
                "The Windows terminal and AI Assistant require this runtime. "
                "It was not detected after the repair attempt. "
                "Bootstrap will retry after the installation problem is resolved.",
            )
            return

        # ── PlatformIO + Board Toolchains (combined step) ───────────────
        gui.root.after(0, lambda: gui.log_section("Checking PlatformIO & Board Toolchains"))

        offline_core = Path(os.environ.get("PLATFORMIO_CORE_DIR") or _get_safe_platformio_core_dir(SCRIPT_DIR))
        from src.modules.platformio_locks import package_locks
        from src.modules import bootstrap_recovery
        boards_dir = _get_board_download_dir() / "Boards"
        # A preparation ended from Task Manager leaves its board-pack child running with the
        # tool store held; stop it first, or the lease below would wait on it forever.
        try:
            for name in bootstrap_recovery.stop_leftovers(offline_core):
                gui.root.after(0, lambda name=name: gui.log_warn(
                    f"Stopped {name} left running by an interrupted Bootstrap."))
        except Exception:
            _record_bootstrap_exception("Stopping an interrupted preparation failed")
        with _bootstrap_tool_store_lease(gui, offline_core), package_locks():
            _heal_board_preparation(gui, offline_core, boards_dir)
            bootstrap_recovery.begin(offline_core)
            # Original source declarations may need Arduino's own compiler.
            gui.root.after(0, lambda: gui.log_section("Checking Arduino-CLI"))
            if not ensure_arduino_cli():
                _fail_and_exit("Arduino-CLI", "Failed to install Arduino-CLI.")
                return
            # Offer configured missing packages the verified release before normal
            # package setup; complete stores skip it. Invalid existing data stops
            # this step rather than allowing a fallback to replace those files.
            try:
                seeded = _ensure_platformio_core_prebuilt(gui)
            except Exception as exc:
                _record_bootstrap_exception("PlatformIO release seed preparation failed")
                _fail_and_exit("PlatformIO release seed", str(exc))
                return
            if not seeded:
                gui.root.after(0, lambda: gui.log_warn(
                    "Pre-built toolchains archive not used; continuing with direct PlatformIO toolchain setup."
                ))

            # Check PlatformIO
            if not ensure_platformio(gui):
                _fail_and_exit("PlatformIO Core", "Failed to install PlatformIO Core.")
                return

            # Prepare portable board-core folders used by the Board Browser.
            if not ensure_arduino_avr_board():
                _fail_and_exit(
                    "Arduino AVR Board Core",
                    "The required Arduino AVR board folder could not be prepared.",
                )
                return

            if not ensure_esp32_board_folder():
                _fail_and_exit(
                    "ESP32 Board Core",
                    "The required ESP32 board folder could not be prepared.",
                )
                return

            # All downloads belong to bootstrap. Prepare every declared package
            # variant in the configured board packs before launching the workspace.
            from src.modules.offline_bootstrap import clean_bootstrap_environment, ready, requested_plan
            from src.modules.bootstrap_board_coverage import requested_board_sources
            offline_plan, offline_plan_path = requested_plan()
            offline_board_sources = requested_board_sources()
            offline_packages_ready = ready(offline_core, offline_plan if offline_plan_path else None)
            # Package mode controls offline preparation records, not whether its default
            # boards can build. SCons alone cannot resolve ESP32 Dev Module.
            # Both first-run and --repair must prepare the configured packs.
            if offline_board_sources or _explicit_setup_requested() or not offline_packages_ready:
                try:
                    opt_jobs = _apply_bootstrap_compiler_budget(os.environ.copy(), offline_core)
                except Exception:
                    opt_jobs = 1
                command = [sys.executable, "-B", str(SCRIPT_DIR / "src/modules/offline_bootstrap.py"),
                           "--core", str(offline_core), "--jobs", str(opt_jobs)]
                if offline_plan_path:
                    command += ["--plan", str(offline_plan_path)]
                for source in offline_board_sources:
                    command += ["--board-source", str(source)]
                if offline_packages_ready:
                    command += ["--coverage-only"]
                gui.root.after(0, lambda: gui.log_section("Preparing configured board/library packs"))
                # One automatic retry: a failed or stalled attempt is returned to the last safe
                # point (its half-installed packages removed, finished ones kept, downloads
                # resumable) and run again before Bootstrap reports a failure.
                for attempt in (1, 2):
                    bootstrap_env = clean_bootstrap_environment()
                    bootstrap_env["PYTHONUNBUFFERED"] = "1"
                    gui._offline_setup_done.clear()
                    if getattr(gui, "_closed", False):
                        gui._offline_setup_done.set()
                        return
                    child_options = {"env": bootstrap_env, "stdout": subprocess.PIPE,
                                     "stderr": subprocess.STDOUT, "text": True,
                                     "encoding": "utf-8", "errors": "replace"}
                    if sys.platform == "win32":
                        child_options["creationflags"] = subprocess.CREATE_NO_WINDOW
                    else:
                        child_options["start_new_session"] = True
                    try:
                        if sys.platform == "win32" and os.name == "nt":
                            from src.modules.windows_tool_session import spawn_windows_job
                            process, job = spawn_windows_job(command, **child_options)
                            process._mcu_setup_job = job
                        else:
                            process = subprocess.Popen(command, **child_options)
                    except Exception:
                        gui._offline_setup_done.set()
                        raise
                    bootstrap_recovery.add_child(offline_core, process.pid, "offline_bootstrap.py")
                    child_code = _stream_offline_setup_output(gui, process)
                    if getattr(gui, "_closed", False):
                        return
                    if not child_code and ready(offline_core, offline_plan if offline_plan_path else None):
                        break
                    if attempt == 1:
                        gui.root.after(0, lambda: gui.log_warn(
                            "Board preparation did not finish. Returning to the last safe point and trying again…"))
                        _heal_board_preparation(gui, offline_core, boards_dir, force=True)
                        command = [part for part in command if part != "--coverage-only"]
                        continue
                    _fail_and_exit("Board/library packs", "Bootstrap preparation is incomplete. The workspace will not download missing dependencies.")
                    return
            if getattr(gui, "_closed", False):
                return
            from src.modules.offline_mode import finish_bootstrap
            finish_bootstrap(offline_core)
            bootstrap_recovery.finish(offline_core)

        # ── CP210x Driver ─────────────────────────────────────────────
        gui.root.after(0, lambda: gui.log_section("Checking CP210x Driver"))
        if sys.platform == "win32":
            cp_ok, cp_message = _cp210x_driver_status_message(
                check_cp210x_driver(),
                bootstrap_is_elevated,
                bundled_installer_results.get("cp210x", False),
                privileged_setup_ok,
            )
            gui.root.after(
                0,
                lambda: gui.log_ok(cp_message) if cp_ok else gui.log_warn(cp_message),
            )
            if not cp_ok:
                # Only boards with this USB chip need it, and Windows Update offers
                # it when one is connected: never a reason to keep the app closed.
                gui.root.after(0, lambda: gui.log_dim(
                    "Boards with a CP210x USB chip appear once Windows has its driver. "
                    "Run Setup with --repair to install the bundled one."))

        gui.root.after(0, lambda: gui.log_section("Checking OpenCode AI Assistant"))
        if sys.platform == "win32":
            # An installed OpenCode, running or not, is kept as it is: Bootstrap
            # neither updates nor reinstalls it, and needs no network for it.
            opencode_found = _existing_opencode_installation()
            if opencode_found:
                gui.root.after(0, lambda: gui.log_ok(
                    f"OpenCode AI Assistant is installed ({opencode_found}); Bootstrap keeps it as it is."))
            elif not _is_network_reachable(timeout=2.0):
                opencode_damage = _damaged_opencode_installation()
                if opencode_damage is None:
                    _fail_and_exit(
                        "OpenCode AI Assistant",
                        "Internet connection is required to download and install OpenCode AI Assistant. Setup cannot proceed.",
                    )
                    return
                # A damaged install launched the app before it was detected;
                # offline, keep launching and repair on the next online start.
                gui.root.after(0, lambda: gui.log_warn(
                    f"OpenCode AI Assistant is damaged ({opencode_damage.path}); "
                    "Bootstrap repairs it on the next start with an internet connection."))
            elif not ensure_opencode_cli():
                _fail_and_exit(
                    "OpenCode AI Assistant",
                    "The required OpenCode AI Assistant is missing or could not be installed automatically.",
                )
                return


        # ── Update checks ─────────────────────────────────────────────
        # An enabled update check uses a bounded pool of network requests,
        # not one Python subprocess per package. The skip policy and any
        # override are logged inside run_update_checks().
        run_update_checks()

        # ── Start menu entry (Windows) ───────────────────────────────
        if sys.platform == "win32":
            # Start and Windows Search then find the app by name wherever its folder is;
            # each run writes it again, so a moved folder is followed. Never a reason to stop.
            for lite in (False, True):  # The app, then MCU Flasher Lite.
                try:
                    from src.modules.start_menu import ensure_entry
                    entry_ok, entry_message = ensure_entry(SCRIPT_DIR, lite=lite)
                except Exception as exc:
                    entry_ok, entry_message = False, f"The Start menu entry could not be written: {exc}"
                gui.root.after(0, lambda entry_ok=entry_ok, entry_message=entry_message:
                               gui.log_ok(entry_message) if entry_ok else gui.log_warn(entry_message))

        # ── Summary & launch ─────────────────────────────────────────
        # Finish package-file work while Bootstrap still owns the visible handoff.
        # On a share this can take longer than starting and closing the workspace.
        if GUI_SCRIPT.exists() and not getattr(gui, "_closed", False):
            _cleanup_release_packages(SCRIPT_DIR)
            if not _cleanup_platformio_prebuilt_archive(SCRIPT_DIR):
                gui.root.after(0, lambda: gui.log_warn(
                    "The temporary prebuilt ZIP is still present because Windows could not remove it."))

        gui.offer_micropython(install_requested="--install-esp-idf" in sys.argv)

        def _finish():
            if getattr(gui, "_closed", False):
                return
            gui.log_ok("All dependencies ready!")

            # The next launch can now use the local fast path.  A failed write
            # is non-fatal; the existing bootstrap flow remains the fallback.
            if _write_startup_health_snapshot():
                gui.log_ok("Warm-launch health snapshot saved.")

            # Clear crash state now that bootstrap has verified / healed the environment
            try:
                from crash_detector import clear_crash_state
                clear_crash_state(SCRIPT_DIR)
            except Exception:
                pass

            exe_path = SCRIPT_DIR / "MCU Flasher.exe"
            if not exe_path.exists() and not GUI_SCRIPT.exists():
                gui.log_fail(f"Application target not found in {SCRIPT_DIR}")
                gui.stop_spinner("GUI target missing", ok=False)
                gui.show_error("MCU Flasher by Naph — Error",
                               f"Target application not found in:\n{SCRIPT_DIR}")
                gui.close_after_delay()
                return

            gui.log_status("Launching MCU Flasher by Naph…")
            gui.stop_spinner("Launching…", ok=True)

        gui.root.after(0, _finish)

        # ── Launch Main GUI & Dispose Bootstrap ──────────────────────
        # Allow the user to read the final summary status before withdrawing
        # the window.
        bootstrap_hidden = threading.Event()

        def _hide_bootstrap():
            try:
                gui.root.withdraw()
            finally:
                bootstrap_hidden.set()

        gui.root.after(
            int(BOOTSTRAP_CLOSE_DELAY_S * 1000),
            _hide_bootstrap,
        )
        bootstrap_hidden.wait(timeout=BOOTSTRAP_CLOSE_DELAY_S + 5.0)

        # A closed Setup must not publish readiness or start a workspace later.
        if getattr(gui, "_closed", False):
            return
        # Spawn the detached main GUI process
        proc, gui_log = _spawn_main_gui()

        if proc is None:
            _record_bootstrap_log("ERROR", "Could not start the MCU Flasher process.")
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"Target application not found in:\n{SCRIPT_DIR}",
                    "MCU Flasher by Naph — Error",
                    0x10,
                )
            except Exception:
                pass
            gui.root.after(0, gui.close)
            return

        # Fast probe (0.5s) to detect an immediate startup crash before disposing
        time.sleep(0.5)
        exit_code = proc.poll()
        if exit_code is not None and exit_code != 0:
            # Main GUI crashed immediately
            _record_bootstrap_log(
                "ERROR",
                f"Main GUI crashed immediately (exit code {exit_code}).",
            )
            crash_text = ""
            try:
                crash_text = gui_log.read_text(encoding="utf-8", errors="replace").strip() if gui_log else ""
            except Exception:
                pass

            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"The GUI crashed immediately (code {exit_code}).\n\n"
                    + (crash_text[:600] if crash_text else "(no output captured)")
                    + f"\n\nLog: {gui_log}",
                    "MCU Flasher by Naph — Crash",
                    0x10,
                )
            except Exception:
                pass
            gui.root.after(0, gui.close)
            return

        # The workspace now owns the app lifetime.
        _record_bootstrap_log(
            "FINISH",
            "Main GUI started successfully after mandatory Bootstrap verification.",
        )
        try:
            if gui_log and gui_log.exists() and gui_log.stat().st_size == 0:
                gui_log.unlink()
        except Exception:
            pass

        # Close the setup window, quit its event loop and end the bootstrap process
        gui.root.after(0, gui.close)

    except InterruptedError as exc:
        _record_bootstrap_log("CANCELLED", str(exc))
        return
    except Exception as exc:
        _record_bootstrap_exception("Unhandled exception in bootstrap setup worker")

        def _err(exc=exc):
            gui.log_fail(f"Unexpected error: {exc}")
            gui.log_fail(f"Detailed run log: {get_bootstrap_log_file()}")
            gui.stop_spinner("Error", ok=False)
            gui.show_error(
                "MCU Flasher by Naph — Error",
                f"Unexpected error:\n{exc}\n\nDetailed log:\n{get_bootstrap_log_file()}",
            )
            gui.close_after_delay()
        gui.root.after(0, _err)


# ─────────────────────────────────────────────────────────────
# SELF-GUARD: same launcher/bootstrap-phase lock launcher.py uses
# ─────────────────────────────────────────────────────────────
# launcher.py already guards the normal .vbs -> launcher.py -> bootstrap.py
# flow with a PID lock file. These mirror that exact mechanism (same lock
# file, same stale-owner reclaim logic) so bootstrap.py is *also*
# self-guarding when it's launched some other way (double-clicked directly,
# run from a dev shortcut, etc.) instead of only ever being safe when
# invoked through launcher.py. Sharing the one lock file means either entry
# point blocks the other.
_BOOTSTRAP_LOCK_FILE = STARTUP_HEALTH_FILE.parent / "launcher.lock"


def _bootstrap_process_is_alive(pid: int) -> bool:
    """True if a process with this PID currently exists, hasn't exited, AND is a Python/launcher process."""
    if sys.platform != "win32":
        return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    try:
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            if exit_code.value != STILL_ACTIVE:
                return False

            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            if ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                exe_name = Path(buf.value).name.lower()
                return any(k in exe_name for k in ("python", "mcu", "flasher", "launcher"))
            return False
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return False


def _bootstrap_try_create_lock_exclusive() -> bool:
    """Atomically create the lock file only if it doesn't already exist."""
    try:
        fd = os.open(str(_BOOTSTRAP_LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(fd, str(os.getpid()).encode("utf-8"))
        finally:
            os.close(fd)
        return True
    except FileExistsError:
        return False
    except Exception:
        # Don't block a launch merely because the lock file couldn't be
        # created (e.g. read-only filesystem, permissions oddity).
        return True


def _claim_bootstrap_slot() -> bool:
    """Claim the launcher/bootstrap-phase lock. Returns False only when
    another launcher/bootstrap process is genuinely still alive and
    holding it."""
    try:
        _BOOTSTRAP_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        return True

    if _bootstrap_try_create_lock_exclusive():
        return True

    # Lock file already exists — find out whether its owner is actually
    # still running, or whether this is a stale leftover from a crash/kill.
    try:
        existing_pid = int(_BOOTSTRAP_LOCK_FILE.read_text(encoding="utf-8").strip())
    except Exception:
        existing_pid = None

    if existing_pid and existing_pid != os.getpid() and _bootstrap_process_is_alive(existing_pid):
        return False  # a real launcher/bootstrap is genuinely in progress

    # Stale lock — reclaim it.
    try:
        _BOOTSTRAP_LOCK_FILE.unlink(missing_ok=True)
    except Exception:
        pass
    return _bootstrap_try_create_lock_exclusive()


def _release_bootstrap_slot():
    """Best-effort cleanup so the lock file doesn't linger after a clean
    exit. Safe to skip on crash — the next launch's liveness check
    reclaims it automatically."""
    try:
        if _BOOTSTRAP_LOCK_FILE.exists():
            existing_pid = int(_BOOTSTRAP_LOCK_FILE.read_text(encoding="utf-8").strip())
            if existing_pid == os.getpid():
                _BOOTSTRAP_LOCK_FILE.unlink()
    except Exception:
        pass


def _write_bootstrap_slot_owner(expected_pid: int, new_pid: int) -> bool:
    """Move the launcher lock from one known owner to another, never from a stranger."""
    try:
        if int(_BOOTSTRAP_LOCK_FILE.read_text(encoding="utf-8").strip()) != expected_pid:
            return False
        _BOOTSTRAP_LOCK_FILE.write_text(str(new_pid), encoding="utf-8")
        return True
    except Exception:
        return False


def _bootstrap_python_parent_pid(pid: int) -> int | None:
    """Find a Windows Python relay's real parent without runtime dependencies."""
    try:
        import ctypes
        from ctypes import wintypes

        class ProcessEntry(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        kernel.Process32FirstW.restype = wintypes.BOOL
        kernel.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        kernel.Process32NextW.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        snapshot = kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
        if snapshot in (None, ctypes.c_void_p(-1).value):
            return None
        try:
            entry = ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            found = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
            while found:
                if entry.th32ProcessID == pid:
                    if entry.szExeFile.casefold() in ("python.exe", "pythonw.exe"):
                        return int(entry.th32ParentProcessID) or None
                    return None
                found = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel.CloseHandle(snapshot)
    except Exception:
        pass
    return None


def _adopt_bootstrap_slot_handoff() -> bool:
    """Take the launcher lock from the Bootstrap that restarted us (update or Qt restore).

    The updating process still holds the lock while it starts this one, so an
    ordinary claim reported "already starting up" and left nothing running.
    Adopt only a resumed update whose actual parent owns the lock, allowing one
    verified Windows Python redirector between them. This needs nothing from
    the parent, so copies whose old Bootstrap performs the update hand over too.
    """
    if not {"--resume-application-update", "--resume-setup-window"} & set(sys.argv):
        return False
    parent_pid = os.getppid()
    if _write_bootstrap_slot_owner(parent_pid, os.getpid()):
        return True
    if sys.platform == "win32":
        # A Windows venv's python.exe/pythonw.exe starts the base interpreter
        # as a child and waits. Its parent, rather than that relay, owns the lock.
        owner_pid = _bootstrap_python_parent_pid(parent_pid)
        if owner_pid:
            return _write_bootstrap_slot_owner(owner_pid, os.getpid())
    return False


def _notify_bootstrap_already_running():
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            0,
            "MCU Flasher by Naph is already starting up in another window.\n\n"
            "Please wait for it to finish loading before launching it again.",
            "MCU Flasher by Naph",
            0x40,  # MB_ICONINFORMATION
        )
    except Exception:
        pass


def _is_main_gui_running() -> bool:
    """Check live sessions/processes from this particular installation."""
    try:
        from src.modules.crash_detector import running_sessions
        for session in running_sessions(SCRIPT_DIR):
            if (session.get("installation_root") == _startup_installation_identity()
                    and int(session.get("pid", 0)) != os.getpid()):
                return True
    except Exception:
        pass

    # Compatibility with already-running older builds. A filename/title alone
    # could identify another portable copy whose dependencies differ from ours.
    try:
        import psutil
        cur_pid = os.getpid()
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            if proc.info["pid"] == cur_pid:
                continue
            name = (proc.info.get("name") or "").lower()
            if "python" not in name:
                continue
            cmdline = proc.info.get("cmdline") or []
            for arg in cmdline:
                candidate = Path(str(arg))
                if candidate.name.lower() != "mcu_flash_gui.py":
                    continue
                if not candidate.is_absolute():
                    candidate = Path(proc.cwd()) / candidate
                candidate = candidate.resolve(strict=False)
                if candidate in (GUI_SCRIPT.resolve(strict=False),
                                 (SCRIPT_DIR / "main/mcu_flash_gui.py").resolve(strict=False)):
                    return True
    except Exception:
        pass

    return False


def _try_running_instance_launch() -> bool:
    """Open another workspace directly after checking mode/repair readiness."""
    if "--install-esp-idf" in sys.argv or _explicit_setup_requested() or not _is_main_gui_running():
        return False
    try:
        from src.modules.offline_mode import startup_ready
        from src.modules.crash_detector import detect_previous_crash
        core_dir = os.environ.get("PLATFORMIO_CORE_DIR") or _get_safe_platformio_core_dir(SCRIPT_DIR)
        if (not startup_ready(core_dir) or not all(path.exists() for path in _startup_required_paths())
                or detect_previous_crash(SCRIPT_DIR).get("crashed") or not _startup_webview2_ready()):
            return False
        proc, _log = _spawn_main_gui()
        if proc is None:
            return False
        try:
            exit_code = proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            return True
        if exit_code == 0:
            return True
        STARTUP_HEALTH_FILE.unlink(missing_ok=True)
        _record_bootstrap_log("RECOVERY", f"Additional workspace exited early ({exit_code}); verification required.")
        return False
    except Exception as exc:
        _record_bootstrap_log("RECOVERY", f"Additional workspace could not start: {exc}")
        return False


def _verify_storage_drive_type():
    """Ensure MCU Flasher is running from an internal fixed drive (SSD/HDD), not a USB flash drive or removable media."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        drive_root = SCRIPT_DIR.anchor  # e.g., "D:\\" or "C:\\"
        DRIVE_REMOVABLE = 2
        drive_type = ctypes.windll.kernel32.GetDriveTypeW(str(drive_root))
        if drive_type == DRIVE_REMOVABLE:
            msg = (
                f"MCU Flasher by Naph cannot be run directly from a USB flash drive or removable disk ({drive_root}).\n\n"
                f"Current Path: {SCRIPT_DIR}\n\n"
                "High-speed disk access (SSD/HDD) is required for toolchain compilation and workspace storage.\n\n"
                "Please copy the entire MCU Flasher folder to an internal SSD or HDD drive (e.g. C:\\ or D:\\ drive) "
                "and launch it from there."
            )
            try:
                ctypes.windll.user32.MessageBoxW(
                    0,
                    msg,
                    "MCU Flasher by Naph — Storage Location Notice",
                    0x10,  # MB_ICONERROR
                )
            except Exception:
                pass
            sys.exit(1)
    except Exception:
        pass


def main():
    global _gui
    if sys.platform != "win32":
        raise SystemExit("MCU Flasher setup requires Windows 10 or newer.")
    _record_bootstrap_log(
        "START",
        "Bootstrap started "
        f"(pid={os.getpid()}, python={sys.executable}, project={SCRIPT_DIR}, args={sys.argv[1:]})",
    )
    _verify_storage_drive_type()

    # Check if a specific sketch project was passed on the command line.
    # If that sketch is already open in an existing window, focus that window and exit.
    target_project_candidate = None
    if "--project" in sys.argv:
        try:
            p_idx = sys.argv.index("--project")
            if p_idx + 1 < len(sys.argv):
                cand = Path(sys.argv[p_idx + 1]).resolve(strict=False)
                if cand.exists():
                    target_project_candidate = cand
        except Exception:
            pass
    if target_project_candidate is None:
        for index, arg in enumerate(sys.argv[1:], start=1):
            if sys.argv[index - 1] == "--plan":
                continue
            if not arg.startswith("-"):
                try:
                    cand = Path(arg).resolve(strict=False)
                    if cand.exists():
                        target_project_candidate = cand
                        break
                except Exception:
                    pass

    if target_project_candidate:
        try:
            from main.core.config import find_project_window, focus_project_window
            owner = find_project_window(target_project_candidate)
            if owner:
                _record_bootstrap_log(
                    "PROJECT_COLLISION",
                    f"Project '{target_project_candidate}' is already open in PID {owner.get('pid')}; focusing window.",
                )
                focus_project_window(owner.get("hwnd", 0), owner.get("pid", 0))
                try:
                    import ctypes
                    p_name = target_project_candidate.name
                    ctypes.windll.user32.MessageBoxW(
                        0,
                        f"The sketch project '{p_name}' is already open in another window.\n\n"
                        "Switched focus to the active window.",
                        "MCU Flasher by Naph",
                        0x40,
                    )
                except Exception:
                    pass
                return
        except Exception as exc:
            _record_bootstrap_log("WARN", f"Error checking project collision: {exc}")

    # If another main GUI is already active and healthy, spawn a new window directly
    # without running the setup/repair pipeline again.
    if _try_running_instance_launch():
        _record_bootstrap_log("FINISH", "Existing main GUI detected; spawning new window directly.")
        return

    # A normal standalone launch checks the canonical GitHub source branch
    # before the fast path. A successful refresh replaces only application
    # source files, then execs this updated Bootstrap exactly once. A failed
    # or offline check stays non-fatal and falls through to the installed app.
    candidate = _available_application_update()
    if candidate is not None and _install_application_update(candidate):
        _restart_after_application_update()

    # Fast path: on subsequent launches where the previous run was healthy,
    # jump straight into the main GUI / Project Selector without showing Bootstrap.
    # If the app crashed, or on the very first run, or if repair was requested,
    # Bootstrap runs its verification and recovery pipeline.
    if not _explicit_setup_requested():
        if _try_fast_normal_launch():
            _record_bootstrap_log("FINISH", "Main GUI opened via fast-path; bootstrap GUI bypassed.")
            return

    # Bootstrap setup and verification is running (first run, after crash, or repair requested).
    _record_bootstrap_log("START", "Executing Bootstrap verification pipeline.")

    # Clean up the narrow class of orphaned update probes produced by older
    # releases before checking the normal GUI instance. This is best-effort
    # and never touches unrelated Python processes.
    recovered_updates = _recover_stale_update_processes()
    if recovered_updates:
        _record_bootstrap_log(
            "RECOVERY",
            f"Stopped {recovered_updates} stale update probe process(es) from an older release.",
        )

    # ── Launch Bootstrap GUI Window ─────────────────────────────────
    # Cold/invalid/crashed installations run verification before launching the GUI.
    import threading

    gui = BootstrapGUI()
    _gui = gui

    # Run setup on a background thread while the progress window stays responsive.
    t = threading.Thread(target=_run_setup_in_thread, args=(gui,), daemon=True)
    t.start()

    gui.mainloop_until_done()
    if getattr(gui, "restart_for_window", False):
        _restart_after_application_update("--resume-setup-window", "to open its window with the restored Qt")
        gui.show_error("MCU Flasher by Naph — Setup Error",
                       f"MCU Flasher's setup window could not open.\n\nLog: {get_bootstrap_log_file()}")
    # The GUI never waits on child teardown. Keep the bootstrap host alive
    # after its event loop exits until a cancelled board-pack child is reaped.
    preparation_done = getattr(gui, "_offline_setup_done", None)
    if preparation_done is not None and not preparation_done.wait(timeout=12):
        _record_bootstrap_log("WARN", "Board preparation exceeded its shutdown budget. Windows will close its owned job on exit.")
    _gui = None
    import gc
    gc.collect()
    sys.exit(0)


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("MCU Flasher setup requires Windows 10 or newer.")
    # Special one-shot elevated helper used by a fresh normal-user bootstrap.
    # It deliberately bypasses the normal launcher/bootstrap lock and GUI.
    if "--privileged-first-run" in sys.argv:
        _record_bootstrap_log("START", "Elevated first-run installer helper started.")
        helper_ok = _run_privileged_first_run_tasks()
        _record_bootstrap_log(
            "FINISH",
            "Elevated first-run installer helper completed successfully."
            if helper_ok
            else "Elevated first-run installer helper failed.",
        )
        raise SystemExit(0 if helper_ok else 1)

    # Self-guard against a second concurrent bootstrap when this script is
    # invoked directly rather than through launcher.py (e.g. a dev shortcut,
    # or manual testing). Shares launcher.py's own lock file, so whichever
    # of the two entry points got there first blocks the other one.
    if "--new-window" not in sys.argv:
        if not _adopt_bootstrap_slot_handoff() and not _claim_bootstrap_slot():
            _notify_bootstrap_already_running()
            sys.exit(0)
        import atexit
        atexit.register(_release_bootstrap_slot)

    # The VBS launcher deliberately hides its console.  Keep a startup
    # failure visible and diagnosable instead of letting pythonw.exe exit
    # silently before the BootstrapGUI can be created.
    import traceback

    crash_log = SCRIPT_DIR / "logs" / "bootstrap_crash.log"
    try:
        main()
    except Exception:
        error_text = traceback.format_exc()
        _record_bootstrap_log("ERROR", f"Bootstrap failed before setup could finish.\n{error_text.rstrip()}")
        try:
            crash_log.parent.mkdir(parents=True, exist_ok=True)
            crash_log.write_text(error_text, encoding="utf-8")
        except Exception:
            pass

        message = (
            "MCU Flasher setup could not start.\n\n"
            f"{error_text[:1200]}\n\n"
            f"Full log: {crash_log}"
        )
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    0, message, "MCU Flasher by Naph - Setup Error", 0x10
                )
            except Exception:
                pass
        raise SystemExit(1)
