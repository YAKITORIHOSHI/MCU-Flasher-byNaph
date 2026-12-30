#!/usr/bin/env python3
"""MCU Simulator — entry point.

WINDOWS.exe, or run.sh on Linux, starts it after setup (bootstrap.py):
  SIMULATOR/run.sh [--board BOARD] [firmware]
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_ROOT = HERE.parents[1]  # the MCU Flasher folder that holds SIMULATOR

if _site := os.environ.get("MCU_SIM_SITE"):
    sys.path.insert(0, _site)  # Setup's own copy of Qt, when MCU Flasher has none to share.
# This folder last, always: "main" is MCU Flasher's package, not this file. Its Python can start with ROOT on the path.
sys.path[:0] = [str(_ROOT / "main"), str(_ROOT / "src" / "modules"), str(_ROOT), str(HERE)]

if os.name == "nt" and str(HERE).startswith("\\\\"):
    # Windows can keep an old file list of a network folder long after an update from the other computer,
    # and then a new module is missing. A change from this side renews the list.
    for _folder in (HERE, HERE / "gui", HERE / "sim", *(HERE / "sim" / name for name in ("avr", "arm", "parts"))):
        try:
            _probe = _folder / f".refresh-{os.getpid()}"
            _probe.touch()
            _probe.unlink()
        except OSError:
            pass

# Software OpenGL is friendlier to the frosted scene inside VMs and remotes.
os.environ.setdefault("QT_QUICK_BACKEND", "software")


def _filter_harmless_warnings() -> None:
    from PySide6.QtCore import QtMsgType, qFormatLogMessage, qInstallMessageHandler

    # Qt can report redundant text-input requests while the compositor moves focus.
    redundant = re.compile(
        r"virtual void QtWaylandClient::QWaylandTextInputv3::(?:"
        r"disableSurface\(wl_surface\*\) Trying to disable 0x[0-9a-f]+ but 0x[0-9a-f]+ is focused|"
        r"enableSurface\(wl_surface\*\) Trying to enable (0x[0-9a-f]+) but "
        r"(?:\1 is already enabled|0x[0-9a-f]+ has focus))"
    )
    previous = None

    # The window is drawn in software, so Chromium has no graphics card to describe to the code editor.
    no_gpu = "GPUInfo not initialized on GpuInfoUpdate"

    def handle(level, context, message):
        if level == QtMsgType.QtWarningMsg and (
                message == no_gpu
                or context.category == "qt.qpa.wayland.textinput" and redundant.fullmatch(message)):
            return
        if previous is not None:
            previous(level, context, message)
        elif formatted := qFormatLogMessage(level, context, message):
            print(formatted, file=sys.stderr, flush=True)

    previous = qInstallMessageHandler(handle)


def _keep_crash_log() -> None:
    """Leave what stopped the program in a file: under Windows it has no console, and vanishes without a word."""
    import faulthandler
    import time
    import traceback
    from sim.host import PRIVATE_RUNTIME

    path = PRIVATE_RUNTIME / "crash.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 200_000:
            path.replace(path.with_name("crash.previous.log"))
        log = path.open("a", encoding="utf-8", buffering=1)
    except OSError:
        return
    log.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} process {os.getpid()}\n")
    # Windows also reports faults here that a driver handles itself. Walking the other threads then is not safe.
    faulthandler.enable(log, all_threads=os.name != "nt")
    before = sys.excepthook

    def note(kind, error, trace):
        log.write(time.strftime("%H:%M:%S ") + "".join(traceback.format_exception(kind, error, trace)))
        before(kind, error, trace)

    sys.excepthook = note


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    from sim.boards import CHIP_BOARDS
    from sim.esp32 import ESP_BOARD_ALIASES, ESP_BOARDS

    parser = argparse.ArgumentParser(description="Build sketches and simulate a circuit in MCU Simulator.")
    parser.add_argument("--board", choices=(*CHIP_BOARDS, *ESP_BOARDS, *ESP_BOARD_ALIASES), default="uno",
                        help="board to place at launch (default: uno)")
    parser.add_argument("file", nargs="?",
                        help="sketch folder, .ino, .c, main.py or .mcusim to open, or built firmware or an ESP32 flash image")
    options = parser.parse_args(argv[1:])
    path = Path(options.file).resolve() if options.file else None
    sketch = path is not None and (path.is_dir() or path.suffix.lower() in (".ino", ".pde", ".c", ".py", ".mcusim"))
    firmware = None if sketch else options.file
    board = ESP_BOARD_ALIASES.get(options.board, options.board)

    # The code editor needs the renderer settings MCU Flasher uses, before Qt starts. On Windows they also
    # copy the renderer off a network folder, where Chromium cannot start.
    from runtime_resources import configure_webengine_environment
    configure_webengine_environment()

    from PySide6.QtWidgets import QApplication
    from gui import theme

    app = QApplication.instance()
    if app is None:
        _keep_crash_log()
        app = theme.application(argv[:1])
        _filter_harmless_warnings()
    app.setStyle("Fusion")
    theme.apply_application_theme(app, theme.saved_theme())

    from main.core.cloud_folders import organize_downloads
    if path is None:
        organize_downloads()  # sketches and simulator projects have folders of their own in the Cloud folder

    project = None
    if sketch:
        from PySide6.QtWidgets import QMessageBox
        from gui.projects import open_project
        from main.core.simulator_link import find_simulator
        if find_simulator(path if path.is_dir() else path.parent, show=True):
            return 0  # this sketch is open here already
        try:
            project = open_project(path)
        except (OSError, ValueError, RecursionError) as error:
            QMessageBox.warning(None, "Open Project", str(error))
    recovered = None
    if project is None and not firmware and board == "uno":
        from gui.autosave import recover
        if (recovered := recover()) is not None:
            project = recovered[0]
    if project is None and not firmware and board == "uno":
        from gui.projects import ProjectPicker
        picker = ProjectPicker()
        if not picker.exec():
            return 0
        project = picker.project

    from gui.main_window import MainWindow
    from main.qt.responsive import ScreenWatcher

    window = MainWindow(initial_firmware=firmware, initial_board=board, project=project)
    if recovered is not None:
        window.autosave.adopt(*recovered[1:])
    window._screen_watcher = ScreenWatcher(window)
    window.show()
    window.raise_()
    window.activateWindow()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
