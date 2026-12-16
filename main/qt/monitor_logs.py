"""The Build Console and Serial Monitor as files the sketch's AI may read.

Each monitor's newest output, as plain text, follows the screen within about a second in the open
sketch's build cache (see `main.core.sketch_guidance`): a Clear empties the file and another sketch
starts both afresh. The cache folder never syncs to Cloud, so serial prints stay on this computer.
"""
from __future__ import annotations

import os
import re
from collections import deque
from concurrent.futures.thread import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Slot

from main.core.constants import PROJECT_BUILD_CACHE_DIR

BUILD_LOG = "build_console.log"
SERIAL_LOG = "serial_monitor.log"
LIMIT = 256 * 1024  # Characters kept per monitor: the newest output, as the screen keeps it.
_ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")


class _Tail:
    def __init__(self):
        self.parts: deque[str] = deque()
        self.size = 0

    def add(self, text: str) -> None:
        self.parts.append(text)
        self.size += len(text)
        while len(self.parts) > 1 and self.size - len(self.parts[0]) >= LIMIT:
            self.size -= len(self.parts.popleft())

    def clear(self) -> None:
        self.parts.clear()
        self.size = 0

    def text(self) -> str:
        return "".join(self.parts)[-LIMIT:]


def _write(path: Path, text: str) -> None:
    try:
        if not path.parent.is_dir():
            return  # MCU Flasher makes the build cache with the sketch; a log never creates it.
        scratch = path.with_name(path.name + ".tmp")
        scratch.write_text(text, encoding="utf-8", errors="replace")
        os.replace(scratch, path)
    except OSError:
        pass  # Optional for the AI: a full disk or a locked share never stops the monitors.


class MonitorLogs(QObject):
    def __init__(self, backend, parent: QObject | None = None):
        super().__init__(parent)
        self._backend = backend
        self._tails = {BUILD_LOG: _Tail(), SERIAL_LOG: _Tail()}
        self._dirty: set[str] = set()
        self._project = self._sketch()
        self._writer = ThreadPoolExecutor(1, thread_name_prefix="MCU_MonitorLogs")
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.flush)

    def connect_signals(self, sig_bus) -> None:
        sig_bus.console_log.connect(self._console)
        sig_bus.console_clear.connect(self._console_cleared)
        sig_bus.serial_log.connect(self._serial)
        sig_bus.serial_clear.connect(self._serial_cleared)
        sig_bus.project_updated.connect(self._project_updated)

    def _sketch(self) -> Path | None:
        project = getattr(self._backend, "sketch_dir_path", None)
        return Path(project) if project else None

    def build_console(self) -> str:
        """The Build Console's text as its log file holds it (main/qt/ai_buttons.py answers with it)."""
        return self._tails[BUILD_LOG].text()

    def _add(self, name: str, payload: dict) -> None:
        text = _ESCAPES.sub("", str(payload.get("text", "")))
        self._tails[name].add(text + ("\n" if payload.get("newline", True) else ""))
        self._touch(name)

    def _touch(self, name: str) -> None:
        self._dirty.add(name)
        if not self._timer.isActive():
            self._timer.start()

    @Slot(dict)
    def _console(self, payload: dict) -> None:
        self._add(BUILD_LOG, payload)

    @Slot(dict)
    def _serial(self, payload: dict) -> None:
        self._add(SERIAL_LOG, payload)

    @Slot()
    def _console_cleared(self) -> None:
        self._tails[BUILD_LOG].clear()
        self._touch(BUILD_LOG)

    @Slot()
    def _serial_cleared(self) -> None:
        self._tails[SERIAL_LOG].clear()
        self._touch(SERIAL_LOG)

    @Slot(dict)
    def _project_updated(self, _payload: dict) -> None:
        project = self._sketch()
        if project != self._project:
            # Output from the previous sketch never lands in this one's logs.
            self.flush()
            self._project = project
            for name, tail in self._tails.items():
                tail.clear()
                self._touch(name)

    @Slot()
    def flush(self) -> None:
        self._timer.stop()
        dirty, self._dirty = self._dirty, set()
        if self._project is None:
            return
        folder = self._project / PROJECT_BUILD_CACHE_DIR
        for name in dirty:
            self._writer.submit(_write, folder / name, self._tails[name].text())
