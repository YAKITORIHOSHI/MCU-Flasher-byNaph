#!/usr/bin/env python3
"""Download the default Board Browser cores, and restore deleted default boards.

Windows setup calls the two folder functions itself. Builds use the PlatformIO store,
so a failure here only leaves Resources without these boards: report it and go on.
Each start checks ``missing_defaults`` (stat calls only, any Python): a deleted default
board folder, default board tools, or a core that lost ArduinoOTA are prepared again.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def missing_defaults(core) -> list[str]:
    """What this start must restore; reads a few small files and never downloads."""
    from src.modules.bootstrap_board_coverage import board_download_dir
    from src.modules.offline_bootstrap import DEFAULT_TARGETS
    from src.modules.target_packages import STAMPS, missing_libraries
    problems = []
    boards = board_download_dir() / "Boards"
    try:
        found = [[part.casefold() for part in path.relative_to(boards).parts[:-1]]
                 for pattern in ("*/boards.txt", "*/*/boards.txt") for path in boards.glob(pattern)]
    except OSError:
        found = []
    # The same folder names Bootstrap adopts: "avr"/"uno" for Arduino AVR, "esp32" for ESP32.
    for label, names in (("Arduino AVR", ("avr", "uno")), ("ESP32", ("esp32",))):
        if not any(name in part for parts in found for part in parts for name in names):
            problems.append(f"The {label} board folder is missing from Resources.")
    core = Path(core)
    prepared = set()
    for stamp in (core / STAMPS).glob("*.json") if (core / STAMPS).is_dir() else ():
        try:
            data = json.loads(stamp.read_text(encoding="utf-8"))
            platform, board = data["target"][:2]
            if DEFAULT_TARGETS.get(platform) != board:
                continue
            files = [Path(str(item)) for item in data["files"]]
            if all((core / item).is_file() for item in files if not item.is_absolute() and ".." not in item.parts):
                prepared.add(board)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    # Only boards whose platform Bootstrap installed: before the first Bootstrap, or for a
    # platform outside the plan, there is nothing to restore.
    problems += [f"Board tools for {board} are missing." for platform, board in DEFAULT_TARGETS.items()
                 if board not in prepared and (core / "platforms" / platform).is_dir()]
    for package in ("framework-arduinoespressif32", "framework-arduinoespressif8266"):
        if (core / "packages" / package).is_dir():
            problems += [f"{name} is missing from the {package} core."
                         for name in missing_libraries(core / "packages" / package)]
    return problems


def restore_default_targets(core, *, leased=False) -> None:
    """Prepare the default boards' tools again, under the same locks as Bootstrap.

    ``leased``: the caller (Windows Bootstrap) already holds the tool store for this start, as it
    does for offline_bootstrap.py. Asking for it again would wait on that caller forever.
    """
    from contextlib import nullcontext
    from src.modules.target_packages import _environment
    core = Path(os.path.abspath(core))
    _environment(core)
    from src.modules.bootstrap_package_recovery import atomic_package_writes
    from src.modules.bootstrap_platformio import archive_paths, parallel_archive_writes
    from src.modules.offline_bootstrap import _bootstrap_http_timeouts, load_plan, prepare_default_targets
    from src.modules.package_jobs import package_store_lease
    from src.modules.platformio_locks import package_locks
    lease = nullcontext() if leased else package_store_lease(core, "prepare", wait=True)
    with lease, _bootstrap_http_timeouts(), package_locks(), parallel_archive_writes(), archive_paths(), \
            atomic_package_writes(core):
        ready = prepare_default_targets(core, load_plan(), log=lambda text: print(text, flush=True))
    if len(ready) < len(set(load_plan()["platforms"]) & {"atmelavr", "espressif8266", "espressif32"}):
        raise RuntimeError("some default board tools could not be prepared")


def main(argv=()) -> int:
    from src.modules.bootstrap import ensure_arduino_avr_board, ensure_esp32_board_folder
    results = []
    for prepare in (ensure_arduino_avr_board, ensure_esp32_board_folder):
        try:
            results.append(bool(prepare()))
        except Exception as exc:
            print(f"Board folder download failed: {exc}", file=sys.stderr)
            results.append(False)
    if len(argv) >= 2 and argv[0] == "--core":
        try:
            restore_default_targets(argv[1], leased="--leased" in argv[2:])
            results.append(True)
        except Exception as exc:
            print(f"Default board tools were not restored: {exc}", file=sys.stderr)
            results.append(False)
    return 0 if all(results) else 1


def restore_command(python, core, *, leased=False) -> list[str]:
    """``leased``: the caller holds the tool store and the child works under it."""
    return [str(python), "-B", str(Path(__file__).resolve()), "--core", str(core)] + (["--leased"] if leased else [])


def prepare_default_board_folders(python, *, env=None) -> bool:
    """Run the download in the private runtime and report without raising."""
    import subprocess
    try:
        done = subprocess.run([str(python), "-B", str(Path(__file__).resolve())], cwd=ROOT, env=env, check=False)
        ok = done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        print("Warning: Arduino AVR or ESP32 could not be added to Resources. Compile and Upload are not "
              "affected. Rerun Bootstrap with network access to retry.")
    return ok


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
