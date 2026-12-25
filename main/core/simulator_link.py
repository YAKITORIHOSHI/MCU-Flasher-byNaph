"""MCU Flasher and MCU Simulator working on one sketch folder.

The Simulator notes the text it saves, so MCU Flasher shows it in its tabs instead of asking to
review an AI edit. Each app can find the Simulator window that has a sketch open.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

from main.core.constants import PROJECT_BUILD_CACHE_DIR

ROOT = Path(__file__).resolve().parents[2]
# In a simulator project: how its assistant controls the Simulator, which writes its own instructions there.
ASSISTANT_FOLDER = ".mcu_simulator"
_NOTE = "simulator_saves.json"
_KEPT = 8  # texts remembered for each file: MCU Flasher can look only after several quick saves


# ── What the Simulator saved ─────────────────────────────────────────────────

def _digest(text: str) -> str:
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _notes(project: Path) -> dict:
    try:
        notes = json.loads((project / PROJECT_BUILD_CACHE_DIR / _NOTE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return notes if isinstance(notes, dict) else {}


def note_saves(project: Path, files: dict[str, str | None]) -> None:
    """Called before the Simulator writes ``files`` (name to text) or deletes them (None)."""
    folder = project / PROJECT_BUILD_CACHE_DIR
    if not files or not folder.is_dir():
        return  # MCU Flasher makes this folder when it opens the sketch: nobody is watching without it.
    notes = _notes(project)
    for name, text in files.items():
        saved = "" if text is None else _digest(text)
        before = notes.get(name)
        before = [item for item in before if item != saved] if isinstance(before, list) else []
        notes[name] = [*before, saved][-_KEPT:]
    scratch = folder / f"{_NOTE}.{os.getpid()}.tmp"
    try:
        scratch.write_text(json.dumps(notes), encoding="utf-8")
        os.replace(scratch, folder / _NOTE)
    except OSError:
        scratch.unlink(missing_ok=True)  # MCU Flasher then offers the change for review, as before.


def saved_by_simulator(project: Path, name: str, text: str | None) -> bool:
    """Whether the Simulator wrote exactly this text to the file, or deleted it (None)."""
    wanted = os.path.normcase(name)
    saves = next((saves for key, saves in _notes(project).items() if os.path.normcase(key) == wanted), None)
    return isinstance(saves, list) and ("" if text is None else _digest(text)) in saves


# ── Finding the Simulator's window ──────────────────────────────────────

def _server_name(project: Path) -> str:
    folder = os.path.normcase(str(Path(project).resolve()))
    return "mcu-simulator-" + hashlib.sha256(folder.encode("utf-8", "surrogatepass")).hexdigest()[:24]


def find_simulator(project: Path, show: bool = False) -> bool:
    """Whether a Simulator window has the sketch open; ``show`` also brings it to the front."""
    from PySide6.QtNetwork import QLocalSocket

    if show and sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # Windows lets only the active app hand over the focus.
    socket = QLocalSocket()
    socket.connectToServer(_server_name(project))
    found = socket.waitForConnected(300)
    if found and show:
        socket.write(b"show")
        socket.waitForBytesWritten(300)
    socket.disconnectFromServer()
    return found


def listen_for_flasher(window, project: Path):
    """Let ``find_simulator`` find this Simulator window. The returned server ends with ``close()``."""
    from PySide6.QtNetwork import QLocalServer

    server = QLocalServer(window)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)

    def answer():
        while (connection := server.nextPendingConnection()) is not None:
            def show(connection=connection):
                if bytes(connection.readAll()).startswith(b"show"):
                    if window.isMinimized():
                        window.showNormal()
                    window.raise_()
                    window.activateWindow()
            connection.readyRead.connect(show)
            connection.disconnected.connect(connection.deleteLater)
            show()

    server.newConnection.connect(answer)
    if not server.listen(_server_name(project)) and not find_simulator(project):
        QLocalServer.removeServer(_server_name(project))  # left by a Simulator that was killed
        server.listen(_server_name(project))
    return server
