"""Shared hardware policy; startup checks need only the standard library."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass

MINIMUM_CPU_CORES = 4
MINIMUM_LOGICAL_CORES = MINIMUM_CPU_CORES


def logical_cpu_count() -> int | None:
    try:
        count = os.cpu_count()
        return int(count) if count and count > 0 else None
    except (OSError, TypeError, ValueError):
        return None


def physical_cpu_count() -> int | None:
    try:
        import psutil
        count = psutil.cpu_count(logical=False)
        return int(count) if count and count > 0 else None
    except (ImportError, OSError, TypeError, ValueError, AttributeError):
        return None


def compatibility_problem(cores: int | None, physical_cores: int | None = None) -> str:
    if cores is not None and cores >= MINIMUM_LOGICAL_CORES and (physical_cores is None or physical_cores >= MINIMUM_CPU_CORES):
        return ""
    detected = str(cores) if cores is not None else "Unavailable (CPU count could not be determined)"
    return (
        "MCU Flasher by Naph cannot start on this computer.\n\n"
        f"Detected physical CPU cores: {physical_cores if physical_cores is not None else 'Unavailable; using logical thread count'}\n"
        f"Detected logical CPU cores/threads: {detected}\n"
        "Minimum required: 4 CPU cores (logical threads when physical detection is unavailable)\n\n"
        "Use a computer with at least four CPU cores. "
        "If CPU detection failed, check the operating system's hardware information and restart."
    )


def show_incompatibility_notice(message: str) -> None:
    print(message, file=sys.stderr)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, "MCU Flasher — Incompatible Hardware", 0x10)
        except (AttributeError, OSError):
            pass
    elif os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        # The desktop's own dialog; stderr already carries the same notice.
        import shutil
        import subprocess
        zenity = shutil.which("zenity")
        if zenity:
            try:
                subprocess.run([zenity, "--error", "--title=MCU Flasher — Incompatible Hardware", "--width=620",
                                "--no-markup", "--text=" + message], check=False)
            except OSError:
                pass


def enforce_minimum_cpu_requirement() -> bool:
    message = compatibility_problem(logical_cpu_count(), physical_cpu_count())
    if message:
        show_incompatibility_notice(message)
        return False
    return True


@dataclass(frozen=True)
class PerformanceProfile:
    constrained: bool
    low_memory: bool
    syntax_interval_ms: int
    terminal_interval_ms: int
    terminal_scrollback: int
    terminal_history_chars: int
    # Chromium's low-end mode trades raster threads and caches for memory. A
    # 6-core/12-thread PC with ample RAM keeps the app's conservative budgets
    # above, but does not need its editor rendered like a low-end device.
    low_end_renderer: bool = True


def performance_profile(cores: int | None = None, total_memory_gb: float | None = None,
                        physical_cores: int | None = None) -> PerformanceProfile:
    if cores is None:
        cores = logical_cpu_count()
        physical_cores = physical_cpu_count() if physical_cores is None else physical_cores
    if total_memory_gb is None:
        try:
            import psutil
            total_memory_gb = psutil.virtual_memory().total / (1024 ** 3)
        except (ImportError, OSError, AttributeError):
            pass
    low_memory = total_memory_gb is not None and total_memory_gb < 5.5
    constrained = cores is None or cores <= 6 or (physical_cores is not None and physical_cores <= 6) or low_memory
    return PerformanceProfile(constrained, low_memory, 8000 if constrained else 4000,
                              40 if constrained else 25, 2000 if constrained else 5000,
                              128_000 if constrained else 256_000,
                              cores is None or cores <= 6 or low_memory)


def _network_path(path: str) -> bool:
    if path.startswith(("\\\\", "//")):
        return True
    drive = os.path.splitdrive(path)[0]
    if not drive:
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4  # DRIVE_REMOTE
    except (AttributeError, OSError):
        return False


def runs_from_network_share() -> bool:
    """Whether this Windows interpreter, and so Qt, runs from a UNC path or a mapped network drive."""
    if sys.platform != "win32":
        return False
    return any(_network_path(str(path or "")) for path in (sys.executable, sys.prefix, sys.base_prefix))


def configure_webengine_environment() -> None:
    profile = performance_profile()
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").split()
    # Hidden views may throttle on small PCs. Keep GPU acceleration and its
    # watchdog; disabling either can increase CPU load or hide driver failures.
    occlusion = ["--disable-backgrounding-occluded-windows", "--disable-features=CalculateNativeWinOcclusion"]
    no_throttle = ["--disable-background-timer-throttling", "--disable-renderer-backgrounding", *occlusion]
    if profile.low_end_renderer:
        # On Windows a view Chromium takes for covered drops its frame and shows black
        # until clicked, so small PCs give up only the throttling flags there.
        kept = occlusion if sys.platform == "win32" else []
        flags = [flag for flag in flags if flag not in no_throttle or flag in kept]
        # Low-end mode reports 512 MB of RAM to Chromium, which then rasterizes with
        # the GPU at 4 bits per channel: surfaces leave the theme's colors and the tab
        # row's gradient dithers into stripes. Keep the memory policy, not that depth.
        additions = ["--enable-low-end-device-mode", "--disable-rgba-4444-textures",
                     "--num-raster-threads=1", *kept]
    else:
        additions = no_throttle
    # A touchpad pinch must not scale a page's tabs and buttons (the editor, previews, terminals).
    additions = [*additions, "--disable-pinch"]
    for flag in additions:
        if flag not in flags:
            flags.append(flag)
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(flags)
    use_local_webengine_runtime()


_WEBENGINE_MARK = ".mcu-flasher-complete"


def _pyside_folder() -> str | None:
    import importlib.util
    try:
        spec = importlib.util.find_spec("PySide6")  # Finds the folder without importing Qt.
    except (ImportError, ValueError):
        return None
    locations = list(spec.submodule_search_locations or []) if spec else []
    return locations[0] if locations else None


def local_webengine_runtime(source: str, cache: str) -> str | None:
    """A copy of Qt WebEngine's renderer, its DLLs and its resources under ``cache``.

    Windows cannot start Chromium's sandboxed renderer from a network share (sandbox
    error 18), and a renderer started from a local copy still stops at once if its
    resources stay on the share. Returns the copy's folder, or None if it cannot be made.
    """
    import hashlib
    import json
    import shutil
    try:
        stamps = [(name, os.stat(os.path.join(source, name))) for name in ("QtWebEngineProcess.exe", "Qt6WebEngineCore.dll")]
    except OSError:
        return None
    key = hashlib.sha256(repr([(name, stat.st_size, stat.st_mtime_ns) for name, stat in stamps]).encode()).hexdigest()[:16]
    target = os.path.join(cache, key)
    if os.path.isfile(os.path.join(target, _WEBENGINE_MARK)):
        return target
    partial = f"{target}.partial-{os.getpid()}"
    try:
        shutil.rmtree(partial, ignore_errors=True)
        os.makedirs(partial)
        for entry in os.scandir(source):
            if entry.is_file() and (entry.name.lower().endswith(".dll") or entry.name == "QtWebEngineProcess.exe"):
                shutil.copy2(entry.path, os.path.join(partial, entry.name))
        shutil.copytree(os.path.join(source, "resources"), os.path.join(partial, "resources"))
        locales = os.path.join(source, "translations", "qtwebengine_locales")
        if os.path.isdir(locales):
            shutil.copytree(locales, os.path.join(partial, "translations", "qtwebengine_locales"))
        with open(os.path.join(partial, _WEBENGINE_MARK), "w", encoding="utf-8") as mark:
            json.dump({"source": source}, mark)
        if os.path.isdir(target):
            shutil.rmtree(target, ignore_errors=True)
        os.replace(partial, target)
    except OSError:
        shutil.rmtree(partial, ignore_errors=True)
        return target if os.path.isfile(os.path.join(target, _WEBENGINE_MARK)) else None
    for entry in os.scandir(cache):
        # Copies made for an earlier Qt are no longer used.
        if entry.is_dir() and entry.path != target and ".partial-" not in entry.name:
            shutil.rmtree(entry.path, ignore_errors=True)
    return target


def use_local_webengine_runtime() -> str | None:
    """Point Qt WebEngine at a local copy when this Windows app runs from a network share."""
    if not runs_from_network_share() or os.environ.get("QTWEBENGINEPROCESS_PATH"):
        return None
    source = _pyside_folder()
    base = os.environ.get("LOCALAPPDATA")
    if not source or not base:
        return None
    copy = local_webengine_runtime(source, os.path.join(base, "MCU-Flasher", "webengine"))
    if copy is None:
        return None
    os.environ["QTWEBENGINEPROCESS_PATH"] = os.path.join(copy, "QtWebEngineProcess.exe")
    os.environ["QTWEBENGINE_RESOURCES_PATH"] = os.path.join(copy, "resources")
    locales = os.path.join(copy, "translations", "qtwebengine_locales")
    if os.path.isdir(locales):
        os.environ["QTWEBENGINE_LOCALES_PATH"] = locales
    return copy
