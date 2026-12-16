#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
src.modules.private_python_guard — Strict Private Python Runtime Enforcer.

Guarantees that MCU Flasher by Naph uses its host's private Python runtime:
    Windows: <project_root>/src/_python/python.exe (or pythonw.exe), with env/
    Ubuntu:  <project_root>/.venv-linux/bin/python, prepared through Bash

NO FALLBACKS TO SYSTEM / DESKTOP PYTHON ARE ALLOWED AT ALL COSTS.
If invoked by any other Python interpreter (system Python, Microsoft Store stub,
PATH python, etc.):
- Automatically re-launches under the host's private interpreter with the exact
  same command-line arguments and an isolated environment.
- A missing or damaged runtime stops workspace entry points with a bootstrap
  repair instruction. Only bootstrap launchers can restore it, from the committed
  embeddable runtime in src/python-runtime (run.vbs does the same before Python starts).
- If bootstrap healing fails, halts immediately with a clear error message. It will NEVER
  fall back to running on the desktop/system Python.
"""
from __future__ import annotations

import os
import sys
import ctypes
import subprocess
from pathlib import Path


def find_project_root() -> Path:
    """Resolve the project root directory dynamically."""
    current = Path(__file__).resolve()
    for parent in [current.parent, current.parent.parent, current.parent.parent.parent]:
        if (parent / "src" / "modules").is_dir() or (parent / "main").is_dir():
            return parent
    return current.parent.parent.parent


_PROJECT_ROOT = find_project_root()
PRIVATE_PYTHON_DIR = _PROJECT_ROOT / "src" / "_python"
# Python's embeddable package as committed; src/_python is a working copy of it.
RUNTIME_SOURCE = _PROJECT_ROOT / "src" / "python-runtime"


ENV_PYTHON_DIR = _PROJECT_ROOT / "env"
LINUX_ENV_DIR = _PROJECT_ROOT / ".venv-linux"


def _native_env_dir() -> Path:
    return LINUX_ENV_DIR


def is_running_private_python() -> bool:
    """Accept only this host's runtime inside this application copy."""
    try:
        if sys.platform != "win32":
            # Native venv executables normally point to the system interpreter.
            # sys.prefix identifies the environment; resolving executable does not.
            prefix = Path(sys.prefix).resolve()
            return sys.prefix != sys.base_prefix and prefix == _native_env_dir().resolve()
        current_exe = Path(sys.executable).resolve()
        private_dir = PRIVATE_PYTHON_DIR.resolve()
        if private_dir in current_exe.parents or current_exe == (private_dir / "python.exe") or current_exe == (private_dir / "pythonw.exe"):
            return True
        env_dir = ENV_PYTHON_DIR.resolve()
        if env_dir in current_exe.parents or current_exe == (env_dir / "Scripts" / "python.exe") or current_exe == (env_dir / "Scripts" / "pythonw.exe"):
            return True
        return False
    except Exception:
        return False


def restore_private_runtime(target_dir: Path) -> bool:
    """Copy src/python-runtime into ``target_dir``, keeping the packages a damaged copy held.

    The previous copy moves aside to ``<name>.previous-<pid>``, which Bootstrap deletes later.
    """
    import shutil

    if sys.platform != "win32" or not (RUNTIME_SOURCE / "python.exe").is_file():
        return False
    previous = target_dir.with_name(f"{target_dir.name}.previous-{os.getpid()}")
    try:
        if target_dir.exists():
            target_dir.rename(previous)  # Refused while another window runs from it.
    except OSError:
        return False
    try:
        shutil.copytree(RUNTIME_SOURCE, target_dir)
        verified = subprocess.run(
            [str(target_dir / "python.exe"), "-I", "-B", "-c", "import sys, encodings"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=30,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        verified = False
    if not verified:
        shutil.rmtree(target_dir, ignore_errors=True)
        if previous.exists():
            previous.rename(target_dir)
        return False
    # Packages built for the same Python version keep working: move them, never download them again.
    library = next((item.name for item in RUNTIME_SOURCE.glob("python3?*.dll") if item.name.lower() != "python3.dll"), "")
    if library and (previous / library).is_file():
        for kept in ("Lib/site-packages", "Scripts"):
            if (previous / kept).is_dir():
                shutil.rmtree(target_dir / kept, ignore_errors=True)
                (previous / kept).rename(target_dir / kept)
    return True


def restore_missing_runtime_files(target_dir: Path, source_dir: Path = RUNTIME_SOURCE) -> list[str]:
    """Copy back files of src/python-runtime that ``target_dir`` lost; nothing present is replaced.

    A copy missing Lib\\html\\entities.pyc still passes the start probe, then pip fails with
    "No module named 'html.entities'". One listing per folder keeps this quick on a network share.
    """
    import shutil

    restored = []
    if not (target_dir / "python.exe").is_file():
        return restored  # Not a runtime copy: run.vbs or restore_private_runtime makes a whole one.
    for folder, _directories, files in os.walk(source_dir):
        relative = Path(folder).relative_to(source_dir)
        destination = target_dir / relative
        try:
            present = set(os.listdir(destination))
        except FileNotFoundError:
            present = set()
        except OSError:
            continue
        for name in sorted(set(files) - present):
            try:
                destination.mkdir(parents=True, exist_ok=True)
                shutil.copy2(Path(folder) / name, destination / name)
            except OSError:
                continue
            restored.append((relative / name).as_posix())
    return restored


def get_private_python_exe(prefer_pythonw: bool = False, *, allow_repair: bool = False) -> Path:
    """
    Get this host's private interpreter; never borrow the other host's runtime.
    STRICT: NEVER returns any system or external Python.
    """
    if sys.platform != "win32":
        for env_dir in (_native_env_dir(),):
            candidate = env_dir / "bin" / "python"
            if candidate.is_file():
                try:
                    result = subprocess.run(
                        [str(candidate), "-I", "-B", "-c", "import sys, encodings; assert sys.prefix != sys.base_prefix"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                    )
                    if result.returncode == 0:
                        return candidate
                except (OSError, subprocess.TimeoutExpired):
                    continue
        try:
            from src.modules.ubuntu_release import linux_label
            label = linux_label()  # Mint and Fedora name themselves.
        except ImportError:  # Imported by its bare name (Bootstrap) without the app folder on sys.path.
            label = "Linux"
        raise RuntimeError(f"The {label} runtime is missing or damaged. Close MCU Flasher and open it again; "
                           "setup repairs it on its own.")
    pyw = PRIVATE_PYTHON_DIR / "pythonw.exe"
    py  = PRIVATE_PYTHON_DIR / "python.exe"

    target = pyw if prefer_pythonw and pyw.is_file() else py

    # Check if target exists and is working
    healthy = False
    if target.is_file():
        try:
            cf = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            res = subprocess.run(
                [str(target), "-I", "-B", "-c", "import sys, encodings; sys.exit(0)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=cf,
                timeout=5,
            )
            healthy = (res.returncode == 0)
        except Exception:
            healthy = False

    if not healthy:
        if not allow_repair:
            raise RuntimeError("Windows private Python is missing or damaged. Start MCU Flasher from its launcher, "
                               "which restores src/_python from src/python-runtime.")
        if restore_private_runtime(PRIVATE_PYTHON_DIR):
            target = pyw if prefer_pythonw and pyw.is_file() else py
            if target.is_file():
                healthy = True

    if not healthy:
        err_msg = (
            "MCU Flasher Fatal Error:\n\n"
            "The required private Python runtime is missing or damaged at:\n"
            f"{PRIVATE_PYTHON_DIR}\n\n"
            "MCU Flasher is strictly configured to use its own isolated runtime.\n"
            "Running with the system Python on your desktop/operating system is STRICTLY FORBIDDEN.\n\n"
            "Please ensure the src/_python folder is intact or reinstall MCU Flasher."
        )
        if sys.platform == "win32":
            try:
                ctypes.windll.user32.MessageBoxW(
                    0, err_msg, "MCU Flasher — Strict Runtime Policy", 0x10  # MB_ICONERROR
                )
            except Exception:
                pass
        print(err_msg, file=sys.stderr)
        sys.exit(1)

    return target


def sanitize_environment() -> dict[str, str]:
    """Return an os.environ copy stripped of system Python contamination."""
    env = os.environ.copy()
    # Strip variables that could cause system python or user site-packages to interfere
    for var in [
        "PYTHONHOME",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
    ]:
        env.pop(var, None)

    # Prepend private python and Scripts to PATH
    if sys.platform != "win32":
        runtime_bin = get_private_python_exe().parent
        env["PATH"] = str(runtime_bin) + os.pathsep + env.get("PATH", "")
        env["PYTHONNOUSERSITE"] = "1"
        return env
    scripts_dir = PRIVATE_PYTHON_DIR / "Scripts"
    path_val = env.get("PATH", "")
    paths = [str(PRIVATE_PYTHON_DIR), str(scripts_dir)]
    env["PATH"] = os.pathsep.join(paths) + os.pathsep + path_val
    return env


def enforce_private_python(prefer_pythonw: bool = False, *, allow_repair: bool = False) -> None:
    """
    Call at the very beginning of application entry points.
    If the current process was started with any interpreter other than
    src/_python, this IMMEDIATELY replaces/relaunches with the private Python
    and terminates the current process.
    """
    if __package__:
        from .ubuntu_release import enforce_supported_ubuntu
    else:
        from ubuntu_release import enforce_supported_ubuntu
    if not enforce_supported_ubuntu():
        raise SystemExit(1)
    if is_running_private_python():
        # Already running under private Python — ensure env is clean
        for var in ["PYTHONHOME", "PYTHONPATH"]:
            os.environ.pop(var, None)
        return

    # Not running under private Python — reject external/system Python and switch to private runtime
    runtime_dir = _native_env_dir() if sys.platform != "win32" else PRIVATE_PYTHON_DIR
    print(
        f"[MCU Flasher] External system Python rejected ({sys.executable}). "
        f"Exclusively using private Python runtime at {runtime_dir}.",
        file=sys.stderr,
    )
    try:
        private_exe = get_private_python_exe(prefer_pythonw=prefer_pythonw, allow_repair=allow_repair)
    except RuntimeError as exc:
        print(f"[MCU Flasher] {exc}", file=sys.stderr)
        sys.exit(1)
    clean_env = sanitize_environment()

    cmd = [str(private_exe)] + sys.argv

    creationflags = 0
    if sys.platform == "win32" and prefer_pythonw:
        creationflags = 0x08000000  # CREATE_NO_WINDOW

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(_PROJECT_ROOT),
            env=clean_env,
            creationflags=creationflags,
        )
        # Exit immediately so desktop Python terminates
        sys.exit(proc.wait())
    except Exception as exc:
        err = f"Failed to hand off execution to private Python runtime:\n\n{exc}"
        if sys.platform == "win32":
            try:
                ctypes.windll.user32.MessageBoxW(
                    0, err, "MCU Flasher — Launch Error", 0x10
                )
            except Exception:
                pass
        print(err, file=sys.stderr)
        sys.exit(1)
