"""Notes where the window's thread was when the window stopped answering.

A watcher thread checks a heartbeat that the window's event loop sets four times a
second. When the window has been busy for 2 seconds, and again at 10 seconds, the
watcher writes that thread's Python stack to gui-stall-<pid>.log in the local crash
diagnostics folder, so a freeze can be traced to its cause afterwards. It reads
nothing from the user's files and writes at most 20 entries per run.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

_THRESHOLDS = (2.0, 10.0)
_MAX_ENTRIES = 20


def _log_path() -> Path:
    try:
        from src.modules.crash_detector import _CRASH_DIR
        folder = Path(_CRASH_DIR)
    except Exception:
        folder = Path(tempfile.gettempdir()) / "MCU Flasher"
    return folder / f"gui-stall-{os.getpid()}.log"


class StallWatch(QObject):
    def __init__(self, parent: QObject | None = None, path: Path | None = None):
        super().__init__(parent)
        self.path = path or _log_path()
        self._main = threading.main_thread().ident
        self._beat = time.monotonic()
        self._entries = 0
        self._stop = threading.Event()
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._thread = threading.Thread(target=self._watch, name="gui-stall-watch", daemon=True)
        self._thread.start()

    def _tick(self) -> None:
        self._beat = time.monotonic()

    def stop(self) -> None:
        self._stop.set()
        self._timer.stop()

    def _watch(self) -> None:
        noted: tuple[float, int] | None = None
        while not self._stop.wait(0.5):
            beat = self._beat
            late = time.monotonic() - beat
            reached = sum(late >= limit for limit in _THRESHOLDS)
            if not reached:
                noted = None
                continue
            if noted == (beat, reached) or self._entries >= _MAX_ENTRIES:
                continue
            noted = (beat, reached)
            frame = sys._current_frames().get(self._main)
            if frame is None:
                continue
            stack = "".join(traceback.format_stack(frame)[-30:])
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as log:
                    log.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} window busy for {late:.1f}s\n{stack}\n")
                self._entries += 1
            except OSError:
                pass


__all__ = ["StallWatch"]
