"""MCU Flasher and MCU Simulator working on one sketch folder.

Each app opens the sketch in the other one, or brings the window that has it to the front. The Simulator
notes the text it saves, so MCU Flasher shows it in its tabs instead of asking to review an AI edit.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from main.core.constants import PROJECT_BUILD_CACHE_DIR

ROOT = Path(__file__).resolve().parents[2]
_NOTE = "simulator_saves.json"
_KEPT = 8  # texts remembered for each file: MCU Flasher can look only after several quick saves
# Set by one app for itself; the other one starts with its own.
_PRIVATE = ("PYTHONHOME", "PYTHONPATH", "QT_QUICK_BACKEND", "MCU_SIM_SITE", "MCU_FLASHER_WORKSPACE_RUNTIME",
            "MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_APP_ROOT", "MCU_FLASHER_GUI_LOG", "PIP_NO_INDEX")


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


# ── Opening the sketch in the other app ──────────────────────────────────────

def unsupported() -> str:
    """Why this computer cannot run the Simulator, or ""."""
    machine = platform.machine().lower()
    if sys.platform not in ("win32", "linux") or machine not in ("x86_64", "amd64"):
        return "MCU Simulator runs on 64-bit AMD and Intel computers (AMD64) with Windows or Linux."
    return "" if (ROOT / "SIMULATOR").is_dir() else "This copy of MCU Flasher came without its SIMULATOR folder."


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


def simulator_command(project: Path) -> list[str]:
    folder = ROOT / "SIMULATOR"
    return [str(folder / "WINDOWS.exe"), str(project)] if sys.platform == "win32" else \
        ["/bin/bash", str(folder / "run.sh"), str(project)]


def flasher_command(project: Path) -> list[str]:
    if sys.platform == "win32":
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        return [str(system / "wscript.exe"), "//nologo", str(ROOT / "direct" / "windows" / "run.vbs"),
                "--new-window", "--project", str(project)]
    return ["/bin/bash", str(ROOT / "direct" / "ubuntu" / "run.sh"), "--desktop", "--new-window",
            "--project", str(project)]


def _start(command: list[str]) -> str:
    environment = {key: value for key, value in os.environ.items() if key not in _PRIVATE}
    options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32"
               else {"start_new_session": True})
    try:
        subprocess.Popen(command, cwd=ROOT, env=environment, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
    except OSError as error:
        return str(error)
    return ""


def open_in_simulator(project: Path) -> str:
    """Show the saved sketch in MCU Simulator. Returns why that did not work, or ""."""
    if find_simulator(project, show=True):
        return ""
    return unsupported() or _start(simulator_command(project))


def open_in_flasher(project: Path, board: str = "") -> str:
    """Show the saved sketch in MCU Flasher, which gets ``board`` for a sketch it has no board for yet."""
    from main.core import config

    if owner := config.find_project_window(project):
        if config.focus_project_window(owner["hwnd"], owner["pid"]):
            return ""
        return "The sketch is open in MCU Flasher. Select its window from your desktop."
    if board:
        shared = config._load_raw_config(fresh=True)
        boards = shared.setdefault("shared", {}).setdefault("project_board_map", {})
        if not boards.get(str(project.resolve())):
            boards[str(project.resolve())] = board
            config._save_raw_config(shared)
    return _start(flasher_command(project))
