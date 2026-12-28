#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MCU Flasher by Naph — Modularized Architecture
"""
from __future__ import annotations

import os
import sys
import time
import json
import re
import threading
from functools import wraps
from pathlib import Path


from main.core.constants import is_application_codebase_dir, SCRIPT_DIR
from main.core.theme import DEFAULT_THEME, Theme
from main.core.config_store import ConfigSnapshot, config_lock, merge_changes

LOCAL_GUI_CONFIG = SCRIPT_DIR / "src" / "gui_config.json"
GUI_CONFIG_FILE = LOCAL_GUI_CONFIG

# Resolved at startup in main() before MCUUploadGUI is constructed. It lets
# startup choose a safe runtime editor independently of the saved preference
# when native Monaco dependencies are unavailable or a previous boot failed.
_RESOLVED_EDITOR_MODE = None

# ── Per-instance config key ─────────────────────────────────────────────────
# Each GUI window (process) gets a unique instance ID so two windows launched
# at the same time don't read/write each other's "last_sketch_dir" in the
# shared config file.  The config JSON becomes:
#   { "instances": { "<pid>": { "last_sketch_dir": "..." }, ... },
#     "shared": { ... }   ← reserved for truly-shared settings later }
# Old single-key format is migrated automatically on first load.
import os as _os
_INSTANCE_ID = str(_os.getpid())
del _os

# Hardware and window ownership remain per-instance. These display choices
# also have a last-used shared value so a new PID does not reset the UI.
_INSTANCE_PREFERENCE_DEFAULTS = {
    "timestamp_enabled": False,
    "clear_console_on_action": True,
    "clear_serial_on_action": True,
    "build_autoscroll": True,
    "serial_on_success": True,
    "serial_autoscroll": True,
    "serial_ansi_clear": True,
    "serial_line_wrap": True,
    "serial_collapse_noise": True,
    "skip_compile": True,
}

# Each sketch runs in its own process; shared reset caches retain an OS lock.
_GUI_INSTANCE_MUTEX = None
_RESET_CACHE_MUTEX_NAME = "Local\\MCUFlasherByNaph.ResetCache"


def _try_acquire_reset_cache_lock():
    """Acquire a cross-process reset-cache lock without waiting.

    Hard Reset, Soft Reset, and Clean share app-level recovery folders even
    when ``--new-window`` starts multiple processes.  Serializing those three
    operations prevents one window from deleting a tree another is building
    or flashing.  Windows abandons an owned mutex automatically on process
    exit, so a crash cannot leave a permanent lock.
    """
    if sys.platform != "win32":
        stream = None
        try:
            import fcntl
            from src.modules.platform_runtime import app_cache_dir
            directory = app_cache_dir()
            directory.mkdir(parents=True, exist_ok=True)
            stream = (directory / "reset-cache.lock").open("a+")
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return stream
        except (ImportError, OSError):
            if stream is not None:
                stream.close()
            return None
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = (
            wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR,
        )
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.CreateMutexW(None, False, _RESET_CACHE_MUTEX_NAME)
        if not handle:
            return None
        wait_result = kernel32.WaitForSingleObject(handle, 0)
        if wait_result in (0x00000000, 0x00000080):  # acquired / abandoned
            return int(handle)
        kernel32.CloseHandle(handle)
    except Exception:
        pass
    return None


def _release_reset_cache_lock(handle) -> None:
    """Release a handle returned by ``_try_acquire_reset_cache_lock``."""
    if not handle:
        return
    if sys.platform != "win32":
        try:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
        return
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        native_handle = wintypes.HANDLE(handle)
        kernel32.ReleaseMutex(native_handle)
        kernel32.CloseHandle(native_handle)
    except Exception:
        pass


def _claim_gui_instance() -> bool:
    """Allow multiple GUI instances to run simultaneously.

    Per-project isolation is handled dynamically by find_project_window()
    so users can work on multiple different sketches concurrently without
    artificial whole-app singleton blocking (Arduino IDE pattern).
    """
    return True


def _release_gui_instance() -> bool:
    """No-op release for multi-window support."""
    return True


_CONFIG_MEM_CACHE: dict = {}
_CONFIG_MEM_MTIME: float = 0.0
_CONFIG_MEM_SIGNATURE = None

def _load_raw_config(fresh=False) -> dict:
    global _CONFIG_MEM_CACHE, _CONFIG_MEM_MTIME, _CONFIG_MEM_SIGNATURE
    now = time.time()
    # One copy, in this app's src folder; Bootstrap moves an older per-user copy there.
    try:
        stat = LOCAL_GUI_CONFIG.stat()
        signature = (str(LOCAL_GUI_CONFIG), stat.st_mtime_ns, stat.st_size)
    except OSError:
        signature = (str(LOCAL_GUI_CONFIG), None, None)
    if not fresh and _CONFIG_MEM_SIGNATURE == signature:
        return ConfigSnapshot(_CONFIG_MEM_CACHE)
    data = {}
    try:
        if signature[2]:
            loaded = json.loads(LOCAL_GUI_CONFIG.read_text(encoding="utf-8"))
            data = loaded if isinstance(loaded, dict) else {}
    except Exception:
        pass
    _CONFIG_MEM_CACHE = data
    _CONFIG_MEM_MTIME = now
    _CONFIG_MEM_SIGNATURE = signature
    return ConfigSnapshot(data)


def _save_raw_config(data: dict):
    """Merge a snapshot under an OS lock so concurrent windows retain state."""
    try:
        with config_lock(LOCAL_GUI_CONFIG):
            current = _load_raw_config(fresh=True)
            original = getattr(data, "original", None)
            merged = merge_changes(current, original, data) if original is not None else data
            saved = _write_raw_config(merged)
            if saved and isinstance(data, ConfigSnapshot):
                data.clear()
                data.update(merged)
                data.original = ConfigSnapshot(merged).original
            return saved
    except OSError:
        return False


def _write_raw_config(data: dict):
    """Replace configuration atomically and report persistence failures."""
    import os
    import tempfile
    global _CONFIG_MEM_CACHE, _CONFIG_MEM_MTIME
    payload = json.dumps(data, indent=2)
    target = LOCAL_GUI_CONFIG
    # An equal file is not replaced: repeated settings and window registrations
    # cause no flash writes or HDD seeks.
    try:
        saved = json.loads(target.read_text(encoding="utf-8")) == data
    except (OSError, ValueError):
        saved = False
    temporary = None
    try:
        if not saved:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                             prefix=target.name + ".", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(payload)
            os.replace(temporary, target)
            saved = True
    except Exception:
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    if saved:
        _CONFIG_MEM_CACHE = ConfigSnapshot(data).original
        _CONFIG_MEM_MTIME = time.time()
    return saved


def _config_transaction(function):
    """Serialize list updates which cannot be merged as independent keys."""
    @wraps(function)
    def transaction(*args, **kwargs):
        with config_lock(LOCAL_GUI_CONFIG):
            _load_raw_config(fresh=True)
            return function(*args, **kwargs)
    return transaction


def _own_create_time():
    """This process's start time (seconds since epoch), or None if psutil
    is unavailable. Stashed in an instance's config entry at registration
    so later liveness checks can tell 'still the same process' apart from
    'a different process now sitting on the same recycled PID'."""
    try:
        import psutil as _psutil_check
        return _psutil_check.Process().create_time()
    except Exception:
        return None


_pid_create_times_cache: "dict[str, float] | None" = None
_pid_create_times_timestamp: float = 0.0
_pid_cache_lock = threading.Lock()


def _get_alive_pid_create_times() -> "dict[str, float] | None":
    """Return {pid_str: create_time} for every process currently running,
    or None if psutil isn't available. Cached for 2.0s to avoid expensive
    system-wide process enumeration on rapid successive calls."""
    global _pid_create_times_cache, _pid_create_times_timestamp
    now = time.monotonic()
    with _pid_cache_lock:
        if _pid_create_times_cache is not None and (now - _pid_create_times_timestamp) < 2.0:
            return _pid_create_times_cache
        try:
            import psutil as _psutil_check
            result: dict[str, float] = {
                str(p.pid): float(p.info.get("create_time") or 0.0)
                for p in _psutil_check.process_iter(["create_time"])
            }
            _pid_create_times_cache = result
            _pid_create_times_timestamp = now
            return result
        except Exception:
            return None


def _instance_is_alive(pid: str, inst: dict, alive: "dict[str, float] | None") -> bool:
    """True if `inst` (an entry from the instances config) still belongs to
    a live MCU Flasher process. Requires both a matching PID AND a matching
    create_time, so a dead instance's stale entry can't be revived just
    because its old PID number got handed to a different process."""
    if alive is None:
        return True  # psutil unavailable — assume alive rather than falsely evict
    stored_ct = inst.get("create_time")
    proc_ct = alive.get(pid)
    if pid not in alive:
        # A project window may have started after the cached process inventory.
        # Verify that PID directly before treating its project/port as free.
        try:
            import psutil
            proc_ct = psutil.Process(int(pid)).create_time()
        except (psutil.NoSuchProcess, ValueError):
            return False
        except psutil.AccessDenied:
            return True
    if proc_ct is None:
        return True  # couldn't read the live process's create_time (e.g. permissions) —
                      # can't disprove it, so don't evict on uncertain grounds
    if stored_ct is None:
        # This entry predates create_time tracking, meaning it was written
        # by a build before this fix (or by a process that crashed before
        # a create_time could ever be recorded). There's no way to verify
        # it's really the same process that once owned this PID, so don't
        # give it the benefit of the doubt — treat it as stale.
        return False
    return abs(proc_ct - stored_ct) < 2.0


def get_editor_mode() -> str:
    """Return legacy editor mode data; the native Qt editor is always Monaco."""
    data = _load_raw_config()
    return data.get("shared", {}).get("editor_mode", "default")


def set_editor_mode(mode: str):
    data = _load_raw_config()
    data.setdefault("shared", {})["editor_mode"] = mode
    _save_raw_config(data)

def _detect_system_theme() -> str:
    """Query the native desktop appearance without making startup depend on it."""
    if sys.platform != "win32":
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QGuiApplication
            app = QGuiApplication.instance()
            if app:
                scheme = app.styleHints().colorScheme()
                if scheme != Qt.ColorScheme.Unknown:
                    return "default" if scheme == Qt.ColorScheme.Dark else "light"
        except (ImportError, AttributeError):
            pass
        try:
            import subprocess
            result = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                                    capture_output=True, text=True, timeout=0.5)
            if result.returncode == 0:
                return "default" if "dark" in result.stdout else "light"
        except (OSError, subprocess.TimeoutExpired):
            pass
        return DEFAULT_THEME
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
        return DEFAULT_THEME


def get_theme_settings() -> tuple:
    """Return (theme_mode: str, follow_system: bool)."""
    data = _load_raw_config()
    shared = data.get("shared", {})
    mode = shared.get("theme_mode", DEFAULT_THEME)
    if mode not in Theme.PALETTES:
        mode = DEFAULT_THEME
    follow_system = bool(shared.get("theme_follow_system", False))
    return mode, follow_system


def get_theme_mode() -> str:
    """Return the active theme mode: 'default', 'light', or 'solarized_dark',
    accounting for system default preference if enabled."""
    mode, follow_system = get_theme_settings()
    if follow_system:
        return _detect_system_theme()
    return mode


def set_theme_mode(mode: str, follow_system: bool = False):
    """Persist the theme mode preference and follow_system flag, then update Theme attributes."""
    if mode not in Theme.PALETTES:
        mode = DEFAULT_THEME
    data = _load_raw_config()
    data.setdefault("shared", {})["theme_mode"] = mode
    data["shared"]["theme_follow_system"] = bool(follow_system)
    _save_raw_config(data)
    active_mode = _detect_system_theme() if follow_system else mode
    Theme.apply_theme(active_mode)

Theme.apply_theme(get_theme_mode())


def get_ai_auto_mode() -> bool:
    """Auto Mode: the editor accepts each AI edit itself; off until chosen in Settings."""
    return _load_raw_config().get("shared", {}).get("ai_auto_mode") is True


def get_editor_auto_pairs() -> bool:
    value = _load_raw_config().get("shared", {}).get("editor_auto_pairs", True)
    return value if isinstance(value, bool) else True


def get_autosave_settings() -> tuple:
    """Return (enabled: bool, delay_ms: int) for the Default editor's
    auto-save feature. Defaults to disabled with a 1500ms delay."""
    data = _load_raw_config()
    shared = data.get("shared", {})
    enabled = bool(shared.get("autosave_enabled", False))
    try:
        delay_ms = int(shared.get("autosave_delay_ms", 1500))
    except Exception:
        delay_ms = 1500
    if delay_ms < 200:
        delay_ms = 200
    return enabled, delay_ms


def set_autosave_settings(enabled: bool, delay_ms: int):
    data = _load_raw_config()
    shared = data.setdefault("shared", {})
    shared["autosave_enabled"] = bool(enabled)
    shared["autosave_delay_ms"] = int(delay_ms)
    _save_raw_config(data)


def get_periodic_reload_settings() -> tuple:
    """Return (enabled: bool, interval_s: int) for the periodic editor
    tab reload feature. Always disabled."""
    return False, 5


def set_periodic_reload_settings(enabled: bool, interval_s: int):
    data = _load_raw_config()
    shared = data.setdefault("shared", {})
    shared["periodic_reload_enabled"] = False
    _save_raw_config(data)


def get_monitor_font_size() -> int:
    """Return the Build Console & Serial Monitor display size (12pt by default)."""
    try:
        size = int(_load_raw_config().get("shared", {}).get("monitor_font_size", 12))
    except Exception:
        size = 12
    return max(6, min(48, size))


# The AI Assistant's own text size, in percent of 12 pt; the monitor font size never changes it.
AI_ASSISTANT_SCALES = (75, 90, 100, 110, 125, 150, 175, 200)


def get_ai_assistant_scale() -> int:
    """The AI Assistant's text size in percent; 100 until chosen in Settings."""
    try:
        value = int(_load_raw_config().get("shared", {}).get("ai_assistant_scale", 100))
    except (TypeError, ValueError, AttributeError):
        return 100
    return value if value in AI_ASSISTANT_SCALES else 100


def ai_assistant_font_size(scale: int) -> int:
    return round(12 * scale / 100)


def set_monitor_font_size(size: int) -> bool:
    """Save the Build Console & Serial Monitor display size to persistent config."""
    try:
        sz = max(6, min(48, int(size)))
        data = _load_raw_config()
        shared = data.setdefault("shared", {})
        shared["monitor_font_size"] = sz
        return _save_raw_config(data)
    except Exception:
        return False


def get_editor_font_size() -> int:
    """Return the Monaco Editor font size (13pt by default)."""
    try:
        size = int(_load_raw_config().get("shared", {}).get("editor_font_size", 13))
    except Exception:
        size = 13
    return max(6, min(48, size))


def set_editor_font_size(size: int) -> bool:
    """Save the Monaco Editor font size to persistent config."""
    try:
        sz = max(6, min(48, int(size)))
        data = _load_raw_config()
        shared = data.setdefault("shared", {})
        shared["editor_font_size"] = sz
        return _save_raw_config(data)
    except Exception:
        return False


def get_monaco_boot_pending() -> bool:
    """True if a previous Monaco launch never confirmed it started cleanly
    (i.e. the process crashed before it could clear the sentinel)."""
    data = _load_raw_config()
    return bool(data.get("shared", {}).get("monaco_boot_pending", False))


def set_monaco_boot_pending(pending: bool):
    data = _load_raw_config()
    data.setdefault("shared", {})["monaco_boot_pending"] = bool(pending)
    _save_raw_config(data)


def get_remembered_board_for_port(port_device: str) -> str:
    """Return the board type last successfully used with this physical port
    (e.g. 'COM16' -> 'ESP32 Dev Module'), or '' if nothing is on record.

    Stored in the 'shared' section (not per-instance) since a COM port is a
    physical machine-wide device — the same USB cable plugged into the same
    port should be remembered the same way regardless of which project/GUI
    instance is asking."""
    if not port_device:
        return ""
    data = _load_raw_config()
    return data.get("shared", {}).get("port_board_map", {}).get(port_device.upper(), "")


def remember_port_board(port_device: str, board_name: str):
    """Persist the (port -> board) association so the next time this exact
    physical port is attached — even after closing the app or opening a
    different project — the same board type is auto-selected instantly."""
    if not port_device or not board_name:
        return
    try:
        data = _load_raw_config()
        data.setdefault("shared", {}).setdefault("port_board_map", {})[port_device.upper()] = board_name
        _save_raw_config(data)
    except Exception:
        pass


def get_webrepl_hosts() -> list[str]:
    """Addresses of MicroPython boards that served WebREPL here, newest first."""
    try:
        return [str(host) for host in _load_raw_config().get("shared", {}).get("webrepl_hosts", [])][:8]
    except Exception:
        return []


def remember_webrepl_host(host: str) -> None:
    """Keep a WebREPL board's address, so the port list asks it again after a restart."""
    try:
        data = _load_raw_config()
        shared = data.setdefault("shared", {})
        hosts = shared.get("webrepl_hosts", [])
        if host and host not in hosts:
            shared["webrepl_hosts"] = [host, *hosts][:8]
            _save_raw_config(data)
    except Exception:
        pass


def get_clear_serial_on_upload() -> bool:
    """Return whether Auto-clear Serial Monitor on Upload is enabled (defaults to True)."""
    try:
        data = _load_raw_config()
        return bool(data.get("shared", {}).get("clear_serial_on_upload", True))
    except Exception:
        return True


def set_clear_serial_on_upload(enabled: bool):
    try:
        data = _load_raw_config()
        data.setdefault("shared", {})["clear_serial_on_upload"] = bool(enabled)
        _save_raw_config(data)
    except Exception:
        pass


def get_reset_on_baud_change() -> bool:
    """Return whether to reset the MCU via DTR/RTS when the Serial Monitor baud rate changes."""
    try:
        data = _load_raw_config()
        return bool(data.get("shared", {}).get("reset_on_baud_change", False))
    except Exception:
        return False


def set_reset_on_baud_change(enabled: bool):
    """Persist the preference to reset the MCU via DTR/RTS when baud rate changes."""
    try:
        data = _load_raw_config()
        data.setdefault("shared", {})["reset_on_baud_change"] = bool(enabled)
        _save_raw_config(data)
    except Exception:
        pass


def get_clear_build_console_on_action() -> bool:
    """Return whether Clear Screen on Action for Build Console is enabled (defaults to True)."""
    try:
        data = _load_raw_config()
        return bool(data.get("shared", {}).get("clear_build_console_on_action", True))
    except Exception:
        return True


def set_clear_build_console_on_action(enabled: bool):
    try:
        data = _load_raw_config()
        data.setdefault("shared", {})["clear_build_console_on_action"] = bool(enabled)
        _save_raw_config(data)
    except Exception:
        pass


def get_cloud_autosave() -> bool:
    """Whether a linked cloud sketch's saved changes are pushed in the background (off by default).
    Only with Auto-Save on: it saves the edits that a push sends."""
    try:
        shared = _load_raw_config().get("shared", {})
        return bool(shared.get("cloud_autosave", False) and shared.get("autosave_enabled", False))
    except Exception:
        return False


CLOUD_AUTOSAVE_SECONDS = range(5, 3601)


def get_cloud_autosave_seconds() -> int:
    """Seconds between Cloud Auto-Save pushes: the user's choice from 5 to 3600, 15 by default."""
    try:
        seconds = int(_load_raw_config().get("shared", {}).get("cloud_autosave_seconds", 15))
    except Exception:
        return 15
    return min(CLOUD_AUTOSAVE_SECONDS[-1], max(CLOUD_AUTOSAVE_SECONDS[0], seconds))


def get_disabled_libraries() -> set[str]:
    """Library folders turned off in Resources: builds leave them out."""
    try:
        values = _load_raw_config().get("shared", {}).get("disabled_libraries", [])
        return {os.path.normcase(os.path.normpath(str(value))) for value in values if value} \
            if isinstance(values, list) else set()
    except Exception:
        return set()


def set_library_enabled(path: str, enabled: bool) -> None:
    key = os.path.normcase(os.path.normpath(str(path)))
    try:
        data = _load_raw_config()
        shared = data.setdefault("shared", {})
        values = {os.path.normcase(os.path.normpath(str(value)))
                  for value in shared.get("disabled_libraries", []) or [] if value}
        values.discard(key) if enabled else values.add(key)
        shared["disabled_libraries"] = sorted(values)
        _save_raw_config(data)
    except Exception:
        pass


def get_hide_build_console_warnings() -> bool:
    """Return whether warning-tagged Build Console lines should be hidden."""
    try:
        data = _load_raw_config()
        return bool(data.get("shared", {}).get("hide_build_console_warnings", False))
    except Exception:
        return False


def set_hide_build_console_warnings(enabled: bool):
    try:
        data = _load_raw_config()
        data.setdefault("shared", {})["hide_build_console_warnings"] = bool(enabled)
        _save_raw_config(data)
    except Exception:
        pass


def get_auto_clear_serial_monitor() -> bool:
    """Return whether Auto Clear Serial Monitor is enabled (defaults to False)."""
    try:
        data = _load_raw_config()
        return bool(data.get("shared", {}).get("auto_clear_serial_monitor", False))
    except Exception:
        return False


def set_auto_clear_serial_monitor(enabled: bool):
    try:
        data = _load_raw_config()
        data.setdefault("shared", {})["auto_clear_serial_monitor"] = bool(enabled)
        _save_raw_config(data)
    except Exception:
        pass


def load_gui_config() -> dict:
    """Return this instance's config dict (creates it if absent)."""
    data = _load_raw_config()
    # Migrate old flat/Bootstrap-only data without discarding already-saved
    # shared fonts, themes, checkboxes or unknown compatible preference keys.
    if "instances" not in data:
        old_dir = data.get("last_sketch_dir", "")
        data["instances"] = {}
        data.setdefault("shared", {})
        if old_dir:
            data["instances"][_INSTANCE_ID] = {"last_sketch_dir": old_dir}
            data["shared"].setdefault("last_sketch_dir", old_dir)
        for key in _INSTANCE_PREFERENCE_DEFAULTS:
            if key in data:
                data["shared"].setdefault(key, data[key])
        _save_raw_config(data)
    
    # Initialize the current PID's config block using fallback from shared or other active configs
    existing = data.get("instances", {}).get(_INSTANCE_ID)
    created = _own_create_time()
    if existing and created is not None and existing.get("create_time") is not None:
        if abs(created - existing["create_time"]) >= 2:
            del data["instances"][_INSTANCE_ID]
    if _INSTANCE_ID not in data.get("instances", {}):
        if "instances" not in data:
            data["instances"] = {}
        fallback_dir = ""
        if "shared" in data and "last_sketch_dir" in data["shared"]:
            fallback_dir = data["shared"]["last_sketch_dir"]
        else:
            for inst in data.get("instances", {}).values():
                if inst.get("last_sketch_dir"):
                    fallback_dir = inst["last_sketch_dir"]
                    break
        if fallback_dir and is_application_codebase_dir(fallback_dir):
            fallback_dir = ""

        # Board always starts empty / unconfigured on launch (per user requirement)
        new_inst = {"last_sketch_dir": fallback_dir, "selected_board": ""}
        shared = data.setdefault("shared", {})
        for key, default in _INSTANCE_PREFERENCE_DEFAULTS.items():
            if key not in shared:
                # Upgrade older releases whose checkboxes only lived under
                # an exited PID. Do not inherit its board, port or ownership.
                inherited = next((inst[key] for inst in reversed(tuple(data["instances"].values()))
                                  if isinstance(inst, dict) and key in inst), default)
                shared[key] = bool(inherited)
            new_inst[key] = bool(shared[key])
        data["instances"][_INSTANCE_ID] = new_inst
        _save_raw_config(data)

    # Backfill create_time if this entry doesn't have one yet (covers both
    # the freshly-created case above and instances migrated from the old
    # flat format, which predate create_time tracking).
    inst = data["instances"].get(_INSTANCE_ID)
    if inst is not None and "create_time" not in inst:
        inst["create_time"] = _own_create_time()
        _save_raw_config(data)

    res = data["instances"].get(_INSTANCE_ID, {})
    for key, default in _INSTANCE_PREFERENCE_DEFAULTS.items():
        res.setdefault(key, bool(data.get("shared", {}).get(key, default)))
    if res.get("last_sketch_dir") and is_application_codebase_dir(res.get("last_sketch_dir")):
        res["last_sketch_dir"] = ""
    return ConfigSnapshot(res)


def save_gui_config(config: dict, shared_updates: dict | None = None):
    """Persist instance values and optional shared preferences in one transaction."""
    if "last_sketch_dir" in config and is_application_codebase_dir(config["last_sketch_dir"]):
        config["last_sketch_dir"] = ""

    data = _load_raw_config()
    if "instances" not in data:
        data["instances"] = {}
        data.setdefault("shared", {})
    original = getattr(config, "original", None)
    data["instances"][_INSTANCE_ID] = (merge_changes(data["instances"].get(_INSTANCE_ID, {}), original, config)
                                       if original is not None else config)
    
    # Also update the shared config so new instances can inherit it
    if "shared" not in data:
        data["shared"] = {}
    for key in _INSTANCE_PREFERENCE_DEFAULTS:
        if key in config and (original is None or key not in original or config[key] != original[key]):
            data["shared"][key] = bool(config[key])
    if "last_sketch_dir" in config and config["last_sketch_dir"]:
        data["shared"]["last_sketch_dir"] = config["last_sketch_dir"]
    if "selected_board" in config and config["selected_board"]:
        data["shared"]["selected_board"] = config["selected_board"]
        if config.get("last_sketch_dir"):
            data["shared"].setdefault("project_board_map", {})[config["last_sketch_dir"]] = config["selected_board"]
    if shared_updates:
        data["shared"].update(shared_updates)
        
    # Prune stale instance entries only when the table accumulates entries (> 5),
    # preventing expensive system-wide psutil process enumeration on every config save.
    if len(data.get("instances", {})) > 5:
        alive = _get_alive_pid_create_times()
        if alive is not None:
            data["instances"] = {
                k: v for k, v in data["instances"].items()
                if k == _INSTANCE_ID or _instance_is_alive(k, v, alive)
            }
    return _save_raw_config(data)


def get_project_remembered_board(project_dir: str) -> str:
    """Return the remembered board for a specific sketch project directory, if any."""
    if not project_dir:
        return ""
    try:
        from main.core.cloud_folders import before
        data = _load_raw_config()
        p_str = str(Path(project_dir).resolve())
        boards = data.get("shared", {}).get("project_board_map", {})
        return boards.get(p_str, "") or boards.get(before(p_str), "") or data.get("shared", {}).get("selected_board", "")
    except Exception:
        return ""


def set_project_remembered_board(project_dir: str, board_name: str) -> None:
    """Persist the board association for a specific sketch project directory."""
    if not project_dir or not board_name:
        return
    try:
        data = _load_raw_config()
        shared = data.setdefault("shared", {})
        shared["selected_board"] = board_name
        p_str = str(Path(project_dir).resolve())
        shared.setdefault("project_board_map", {})[p_str] = board_name
        _save_raw_config(data)
    except Exception:
        pass


def load_recent_projects() -> list[str]:
    """Load and return the list of recently opened project paths (up to 10),
    automatically filtering out folders that no longer exist on disk or belong to the application codebase."""
    data = _load_raw_config()
    recent = data.get("shared", {}).get("recent_projects", [])
    valid_recent = []
    changed = False
    from main.core.cloud_folders import current
    for p in recent:
        try:
            place = current(p)  # a cloud sketch may have moved to Cloud/SKETCH since
            changed = changed or place != p
            p = place
            if Path(p).is_dir() and not is_application_codebase_dir(p):
                valid_recent.append(p)
            else:
                changed = True
        except Exception:
            changed = True
    if changed:
        if "shared" not in data:
            data["shared"] = {}
        data["shared"]["recent_projects"] = valid_recent
        _save_raw_config(data)
    return valid_recent


@_config_transaction
def add_recent_project(path: str):
    """Add a project folder path to the recent list (max 10 folders),
    bumping it to the top of the list if it already exists."""
    if not path or is_application_codebase_dir(path):
        return
    data = _load_raw_config()
    if "shared" not in data:
        data["shared"] = {}
    recent = data["shared"].get("recent_projects", [])
    try:
        path = str(Path(path).resolve())
    except Exception:
        path = str(path)
    if is_application_codebase_dir(path):
        return
    if path in recent:
        recent.remove(path)
    recent.insert(0, path)
    recent = recent[:10]
    data["shared"]["recent_projects"] = recent
    _save_raw_config(data)


@_config_transaction
def replace_recent_project(old: str, new: str) -> None:
    """A renamed sketch keeps its place in the recent list under its new path."""
    data = _load_raw_config()
    recent = data.setdefault("shared", {}).get("recent_projects", [])
    if isinstance(recent, list) and old in recent:
        data["shared"]["recent_projects"] = [new if path == old else path for path in recent if path != new]
        _save_raw_config(data)


def load_recent_boards() -> list[str]:
    """Load and return the list of recently selected boards (up to 5)."""
    data = _load_raw_config()
    recent = data.get("shared", {}).get("recent_boards", [])
    if not isinstance(recent, list):
        return []
    return [str(b).strip() for b in recent if b and isinstance(b, str)][:5]


@_config_transaction
def add_recent_board(board_name: str) -> list[str]:
    """Add a board name to the recent list (max 5 boards),
    bumping it to the top of the list if it already exists."""
    if not board_name or not isinstance(board_name, str):
        return load_recent_boards()
    name = board_name.strip()
    if not name:
        return load_recent_boards()
    data = _load_raw_config()
    if "shared" not in data:
        data["shared"] = {}
    recent = data["shared"].get("recent_boards", [])
    if not isinstance(recent, list):
        recent = []
    if name in recent:
        recent.remove(name)
    recent.insert(0, name)
    recent = recent[:5]
    data["shared"]["recent_boards"] = recent
    _save_raw_config(data)
    return recent


def _port_device(port) -> str:
    match = re.match(r"(COM\d+|/dev/\S+)", str(port))
    return (match.group(1) if match else str(port).split()[0]).upper()


def _peer_instance_registries() -> "tuple[tuple[Path, ...], ...]":
    """Instance registries of the other MCU Flasher product on this computer.

    Each product keeps writing only its own registry. Serial port claims also
    read the other product's live instances, so the main app and Lite can never
    select one port at the same time. Each entry lists candidate files in the
    order that product's own loader trusts them. Lite replaces this hook with
    the main app's files."""
    from src.modules.platform_runtime import app_home
    return ((app_home() / "lite" / "settings.json",),)


def _peer_instances():
    """Yield (pid, instance) records read from the other product's registry."""
    for candidates in _peer_instance_registries():
        for path in candidates:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            instances = data.get("instances") if isinstance(data, dict) else None
            if isinstance(instances, dict):
                yield from ((str(pid), inst) for pid, inst in instances.items() if isinstance(inst, dict))
                break


# How port owners are named in messages. Lite swaps these two names.
_OWN_PRODUCT_WINDOW = "another project window"
_PEER_PRODUCT_WINDOW = "MCU Lite"


def _port_claims():
    """(pid, device, from_peer) for every port selected by another live window of
    either product. Only the few PIDs that hold a port are checked, each directly,
    so this is cheap enough to run when a port list opens."""
    own = _load_raw_config().get("instances", {})
    claims = [(pid, inst, False) for pid, inst in own.items()]
    claims += [(pid, inst, True) for pid, inst in _peer_instances()]
    claims = [(pid, inst, peer) for pid, inst, peer in claims
              if pid != _INSTANCE_ID and isinstance(inst, dict) and inst.get("selected_port")]
    if not claims:
        return []
    try:
        import psutil  # noqa: F401 - an empty inventory makes each PID be checked directly
        alive = {}
    except ImportError:
        alive = None
    return [(pid, _port_device(inst["selected_port"]), peer) for pid, inst, peer in claims
            if _instance_is_alive(pid, inst, alive)]


def port_owner_window(port: str | None) -> str | None:
    """Name the other window holding `port` (e.g. "MCU Lite (PID 42)"), or None."""
    if not port or str(port).startswith("─"):
        return None
    target = _port_device(port)
    for pid, device, peer in _port_claims():
        if device == target:
            return f"{_PEER_PRODUCT_WINDOW if peer else _OWN_PRODUCT_WINDOW} (PID {pid})"
    return None


def port_occupied_owner(port: str | None) -> str | None:
    """Return the owning PID (as string) if `port` is occupied by another live
    instance of either MCU Flasher product, else None."""
    if not port or str(port).startswith("─"):
        return None
    target = _port_device(port)
    return next((pid for pid, device, _peer in _port_claims() if device == target), None)


def get_occupied_ports() -> set[str]:
    """Retrieve set of COM port devices currently selected by other active instances."""
    return {device for _pid, device, _peer in _port_claims()}


def annotate_port_owners(ports: list) -> list:
    """Copy a port list, marking ports another window of either product holds.

    A window keeps its claim while its device is briefly absent, so the first
    window to select a port keeps it until it chooses another port or closes."""
    occupied = get_occupied_ports()
    return [dict(port, occupied=_port_device(port.get("device", "")) in occupied)
            if port.get("device") else dict(port) for port in ports]


def _try_peer_registry_locks():
    """Take every peer registry's settings lock without waiting, or none."""
    import contextlib
    import os
    stack = contextlib.ExitStack()
    try:
        for candidates in _peer_instance_registries():
            registry = candidates[0]
            if not registry.parent.is_dir():
                continue  # That product never ran here; never create its folders.
            stream = stack.enter_context(registry.with_name(registry.name + ".lock").open("a+b"))
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                def release(stream=stream):
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                def release(stream=stream):
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            stack.callback(release)
        return stack
    except OSError:
        stack.close()
        return None


def claim_serial_port(port: str) -> bool:
    """Reserve a selection before connecting; two windows cannot claim one port.

    The other product's settings lock is only ever tried while this one is
    held, then both are released and retried, so the two apps cannot deadlock
    by taking their locks in opposite orders."""
    import random
    deadline = time.monotonic() + 3
    try:
        while True:
            with config_lock(LOCAL_GUI_CONFIG):
                peers = _try_peer_registry_locks() if port else None
                if peers is not None or not port:
                    try:
                        _load_raw_config(fresh=True)
                        if port and port_occupied_owner(port):
                            return False
                        cfg = load_gui_config()
                        cfg["selected_port"] = port or ""
                        return save_gui_config(cfg)
                    finally:
                        if peers is not None:
                            peers.close()
            if time.monotonic() >= deadline:
                return False
            time.sleep(random.uniform(.01, .05))
    except OSError:
        return False


def get_occupied_folders() -> dict[str, str]:
    """Retrieve project folders currently active in other live instances.

    Returns {resolved_folder_path: owner_pid}, mirroring get_occupied_ports()
    so the same "another window already has this" pattern covers both the
    COM port and the sketch-folder resource.
    """
    data = _load_raw_config()
    occupied: dict[str, str] = {}

    alive = _get_alive_pid_create_times()

    instances = data.get("instances", {})
    for pid, inst in instances.items():
        if pid == _INSTANCE_ID:
            continue
        if not _instance_is_alive(pid, inst, alive):
            continue
        folder = inst.get("active_sketch_dir")
        if folder:
            try:
                resolved = str(Path(folder).resolve())
            except Exception:
                resolved = folder
            occupied[resolved] = pid
    return occupied


def folder_lock_owner(path) -> str | None:
    """Return the owning PID (as a string) if `path` is locked by another
    live instance, else None. Accepts a str or Path; resolves before
    comparing so trailing slashes / '.' segments / case-on-Windows don't
    cause false negatives."""
    info = find_project_window(path, exclude_self=True)
    return str(info["pid"]) if info else None


def find_project_window(path, exclude_self: bool = False) -> dict | None:
    """Return {'pid': int, 'hwnd': int, 'folder': str} if `path` is currently
    active in a live instance, else None.

    Resolves canonical path and matches case-insensitively on Windows.
    Automatically filters out stale/dead processes. If exclude_self is True,
    skips the current process instance.
    """
    if not path:
        return None
    try:
        cand = Path(path).resolve()
        resolved = str(cand.parent if cand.is_file() else cand)
    except Exception:
        resolved = str(path)

    data = _load_raw_config(fresh=True)
    alive = _get_alive_pid_create_times()
    resolved_l = resolved.lower() if sys.platform == "win32" else resolved

    for pid, inst in data.get("instances", {}).items():
        if exclude_self and pid == _INSTANCE_ID:
            continue
        if not _instance_is_alive(pid, inst, alive):
            continue
        folder = inst.get("active_sketch_dir")
        if folder:
            try:
                f_cand = Path(folder).resolve()
                f_res = str(f_cand.parent if f_cand.is_file() else f_cand)
            except Exception:
                f_res = str(folder)
            f_cmp = f_res.lower() if sys.platform == "win32" else f_res
            if f_cmp == resolved_l:
                return {
                    "pid": int(pid) if pid.isdigit() else pid,
                    "hwnd": int(inst.get("hwnd", 0) or 0),
                    "folder": f_res,
                }
    return None


def focus_project_window(hwnd: int = 0, pid: int = 0) -> bool:
    """Restore and bring the specified window to the foreground with active focus.

    If hwnd is 0 or invalid, attempts to resolve the top-level visible window
    belonging to pid. Uses Win32 AttachThreadInput, HWND_TOPMOST Z-stack elevation,
    and AllowSetForegroundWindow to guarantee the window is brought in front of all
    other desktop windows and gains keyboard input focus.
    """
    if sys.platform != "win32":
        if sys.platform != "win32" and pid:
            try:
                from PySide6.QtNetwork import QLocalSocket
                socket = QLocalSocket()
                socket.connectToServer(f"mcu-flasher-project-{pid}")
                connected = socket.waitForConnected(250)
                socket.disconnectFromServer()
                return connected
            except (ImportError, RuntimeError):
                pass
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        target_hwnd = hwnd if (hwnd and user32.IsWindow(hwnd)) else 0

        # If no valid hwnd, search for top-level visible window by pid
        if not target_hwnd and pid:
            found_hwnds: list[int] = []

            def _enum_cb(h, lparam):
                if user32.IsWindowVisible(h):
                    proc_id = ctypes.c_ulong()
                    user32.GetWindowThreadProcessId(h, ctypes.byref(proc_id))
                    if proc_id.value == pid:
                        length = user32.GetWindowTextLengthW(h)
                        if length > 0:
                            found_hwnds.append(h)
                return True

            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            cb = WNDENUMPROC(_enum_cb)
            user32.EnumWindows(cb, 0)
            if found_hwnds:
                target_hwnd = found_hwnds[0]

        if not target_hwnd or not user32.IsWindow(target_hwnd):
            return False

        # Allow foreground activation
        try:
            user32.AllowSetForegroundWindow(-1)
            user32.LockSetForegroundWindow(2)  # LSFW_UNLOCK = 2
        except Exception:
            pass

        SW_RESTORE = 9
        SW_SHOWNORMAL = 1
        if user32.IsIconic(target_hwnd):
            user32.ShowWindow(target_hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(target_hwnd, SW_SHOWNORMAL)

        # AttachThreadInput trick to guarantee foreground lock transfer from current foreground thread
        cur_thread = kernel32.GetCurrentThreadId()
        fg_hwnd = user32.GetForegroundWindow()
        fg_thread = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        tgt_thread = user32.GetWindowThreadProcessId(target_hwnd, None)

        attached_fg = False
        attached_tgt = False
        if fg_thread and fg_thread != cur_thread:
            try:
                attached_fg = bool(user32.AttachThreadInput(cur_thread, fg_thread, True))
            except Exception:
                attached_fg = False

        if tgt_thread and tgt_thread != cur_thread:
            try:
                attached_tgt = bool(user32.AttachThreadInput(cur_thread, tgt_thread, True))
            except Exception:
                attached_tgt = False

        try:
            # Force DWM Z-order elevation above all desktop windows:
            # 1. Elevate to TOPMOST
            # 2. Re-assert NOTOPMOST so it doesn't get stuck permanently on top
            HWND_TOPMOST = -1
            HWND_NOTOPMOST = -2
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_SHOWWINDOW = 0x0040

            user32.SetWindowPos(target_hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            user32.SetWindowPos(target_hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)

            user32.BringWindowToTop(target_hwnd)
            user32.SetForegroundWindow(target_hwnd)
            user32.SetActiveWindow(target_hwnd)
            user32.SetFocus(target_hwnd)

            if hasattr(user32, "SwitchToThisWindow"):
                try:
                    user32.SwitchToThisWindow(target_hwnd, True)
                except Exception:
                    pass
        finally:
            if attached_fg:
                try:
                    user32.AttachThreadInput(cur_thread, fg_thread, False)
                except Exception:
                    pass
            if attached_tgt:
                try:
                    user32.AttachThreadInput(cur_thread, tgt_thread, False)
                except Exception:
                    pass

        return True
    except Exception:
        return False


def set_active_sketch_dir(folder_path: str, hwnd: int = 0, *, prepare=None):
    """Claim a project atomically; never let two windows edit the same sketch."""
    if folder_path:
        try:
            cand = Path(folder_path).resolve()
            folder_path = str(cand.parent if cand.is_file() else cand)
        except Exception:
            folder_path = str(folder_path)
    try:
        with config_lock(LOCAL_GUI_CONFIG):
            if folder_path and find_project_window(folder_path, exclude_self=True):
                return False
            if prepare is not None:
                prepare()
            cfg = load_gui_config()
            cfg["active_sketch_dir"] = folder_path or ""
            if hwnd:
                cfg["hwnd"] = int(hwnd)
            return save_gui_config(cfg)
    except OSError:
        return False


def get_open_projects() -> list[dict]:
    """List live project windows, including this one, for the project picker."""
    data = _load_raw_config(fresh=True)
    alive = _get_alive_pid_create_times()
    projects = []
    for pid, inst in data.get("instances", {}).items():
        folder = inst.get("active_sketch_dir")
        if folder and pid.isdigit() and _instance_is_alive(pid, inst, alive):
            projects.append({"pid": int(pid), "hwnd": int(inst.get("hwnd", 0) or 0),
                             "folder": folder, "current": pid == _INSTANCE_ID})
    return sorted(projects, key=lambda item: (not item["current"], item["folder"].lower()))


def set_instance_hwnd(hwnd: int):
    """Store the Win32 window handle for this instance."""
    if not hwnd:
        return
    cfg = load_gui_config()
    cfg["hwnd"] = int(hwnd)
    save_gui_config(cfg)


def clear_active_sketch_dir():
    """Clear the active sketch directory for this instance upon project switch/close."""
    cfg = load_gui_config()
    cfg["active_sketch_dir"] = ""
    save_gui_config(cfg)


def clean_instance_config(pid_to_remove: str = None):
    """Remove this instance's record from the instances table upon exit."""
    target_pid = str(pid_to_remove or _INSTANCE_ID)
    data = _load_raw_config()
    if "instances" in data and target_pid in data["instances"]:
        del data["instances"][target_pid]
        _save_raw_config(data)


__all__ = [
    "GUI_CONFIG_FILE",
    "LOCAL_GUI_CONFIG",
    "_GUI_INSTANCE_MUTEX",
    "_INSTANCE_ID",
    "_RESET_CACHE_MUTEX_NAME",
    "_RESOLVED_EDITOR_MODE",
    "_claim_gui_instance",
    "_detect_system_theme",
    "_get_alive_pid_create_times",
    "_instance_is_alive",
    "_load_raw_config",
    "_own_create_time",
    "_release_gui_instance",
    "_release_reset_cache_lock",
    "_save_raw_config",
    "_try_acquire_reset_cache_lock",
    "add_recent_board",
    "add_recent_project",
    "clean_instance_config",
    "claim_serial_port",
    "clear_active_sketch_dir",
    "find_project_window",
    "focus_project_window",
    "folder_lock_owner",
    "get_auto_clear_serial_monitor",
    "get_autosave_settings",
    "get_editor_auto_pairs",
    "set_library_enabled",
    "get_disabled_libraries",
    "get_cloud_autosave",
    "get_cloud_autosave_seconds",
    "get_clear_build_console_on_action",
    "get_clear_serial_on_upload",
    "get_hide_build_console_warnings",
    "get_editor_font_size",
    "get_editor_mode",
    "get_monaco_boot_pending",
    "get_monitor_font_size",
    "ai_assistant_font_size",
    "get_occupied_folders",
    "get_occupied_ports",
    "get_open_projects",
    "get_periodic_reload_settings",
    "get_project_remembered_board",
    "get_remembered_board_for_port",
    "get_reset_on_baud_change",
    "get_theme_mode",
    "get_theme_settings",
    "load_gui_config",
    "load_recent_boards",
    "load_recent_projects",
    "replace_recent_project",
    "port_occupied_owner",
    "port_owner_window",
    "annotate_port_owners",
    "remember_port_board",
    "save_gui_config",
    "set_active_sketch_dir",
    "set_auto_clear_serial_monitor",
    "set_autosave_settings",
    "set_clear_build_console_on_action",
    "set_clear_serial_on_upload",
    "set_hide_build_console_warnings",
    "set_editor_font_size",
    "set_editor_mode",
    "set_instance_hwnd",
    "set_monitor_font_size",
    "set_monaco_boot_pending",
    "set_periodic_reload_settings",
    "set_project_remembered_board",
    "set_reset_on_baud_change",
    "set_theme_mode"
]
