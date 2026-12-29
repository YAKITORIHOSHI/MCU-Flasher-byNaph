"""Codex and its background server, which a stale record can keep from starting.

Codex shares one background server between its windows and notes its process number in ``daemon.pid``. On Windows
that note outlives the server: after a restart the number can belong to a system service, Codex may not open that
process, and every start ends with "failed to open daemon process: Access is denied. (os error 5)" (openai/codex
#54569 and #66822). ``background_server_usable`` puts such a note aside, as Codex's users do by hand, and says when Codex
has to run without its server.

As a program this is the ``codex`` of the app's own terminals (src/agent-bin/codex-start). It runs the installed Codex
with exactly the words that were typed, and adds ``--no-daemon`` only where Codex could not start without it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

NOTES = ("daemon.pid", "daemon-updater.pid", "app-server.pid", "app-server-updater.pid")
START = Path(__file__).resolve().parents[2] / "src" / "agent-bin" / "codex-start"
# Only a session on the screen uses the background server's window. Every other command runs as it is.
_SESSIONS = {"resume", "fork"}
_OTHERS = {"agents", "exec", "e", "review", "login", "logout", "mcp", "plugin", "app-server", "remote-control", "completion",
           "update", "doctor", "sandbox", "debug", "queue", "archive", "delete", "migrate-rollouts", "migrate-nfs-db",
           "unarchive", "exec-server", "features", "help", "apply", "a", "cloud", "mcp-server"}
_WITHOUT_SESSION = {"-h", "--help", "-V", "--version", "--remote", "--no-daemon", "--cloud"}


def _refused_process(pid: int) -> str:
    """The name of a running program that this user may not open, or nothing."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes, kernel.OpenProcess.restype = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    # PROCESS_TERMINATE, PROCESS_QUERY_LIMITED_INFORMATION and SYNCHRONIZE: what looking after a server takes.
    handle = kernel.OpenProcess(0x1 | 0x1000 | 0x100000, False, pid)
    if handle:
        kernel.CloseHandle(handle)
        return ""
    if ctypes.get_last_error() != 5:  # ERROR_ACCESS_DENIED. Without that process Codex starts a new server by itself.
        return ""
    try:
        import psutil
        return psutil.Process(pid).name() or "?"
    except Exception:
        return "?"


def background_server_usable(environment=None, *, refused=_refused_process, windows=os.name == "nt") -> bool:
    """Put notes about somebody else's process aside. False when Codex must do without its server."""
    if not windows:
        return True  # On Linux a note also names the start of the computer and of the process, and Codex compares them.
    environment = os.environ if environment is None else environment
    home = Path(environment.get("CODEX_HOME") or Path.home() / ".codex")
    usable = True
    for name in NOTES:
        note = home / "app-server-daemon" / name
        try:
            pid = json.loads(note.read_text(encoding="utf-8")).get("pid")
        except (OSError, ValueError, AttributeError):
            continue  # none, or one that Codex itself has to judge
        if type(pid) is not int or pid <= 0:
            continue
        program = refused(pid)
        if not program:
            continue
        if program.casefold().startswith("codex"):
            usable = False  # a real server, of an administrator for example
            continue
        try:
            note.replace(note.with_name(name + ".stale"))
        except OSError:
            usable = False
    return usable


def _is_session(words) -> bool:
    return not any(word in _OTHERS or word.split("=", 1)[0] in _WITHOUT_SESSION for word in words)


def _without_server(words) -> list[str]:
    at = next((index + 1 for index, word in enumerate(words) if word in _SESSIONS), 0)
    return [*words[:at], "--no-daemon", *words[at:]]


def _server_starts(executable) -> bool:
    """Whether Codex's own command can start the server. Asked only after a session ended at once with an error."""
    try:
        answer = subprocess.run([executable, "app-server", "daemon", "start"], stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return answer.returncode == 0 or not re.search(r"\b(daemon|background server|app-server)\b", answer.stdout + answer.stderr)


def run(words, executable) -> int:
    signal.signal(signal.SIGINT, lambda *_: None)  # Ctrl+C is Codex's key. A handler, unlike "ignore", stays out of Codex.
    if not _is_session(words):
        return subprocess.call([executable, *words])
    from main.core.file_utils import is_network_storage
    if not background_server_usable() or is_network_storage(os.getcwd()):
        return subprocess.call([executable, *_without_server(words)])
    started = time.monotonic()
    code = subprocess.call([executable, *words])
    if code and time.monotonic() - started < 20 and not _server_starts(executable):
        print("Starting Codex again without its background server.", file=sys.stderr, flush=True)
        return subprocess.call([executable, *_without_server(words)])
    return code


def find_codex(environment=None) -> str | None:
    """The person's Codex on PATH, never this program."""
    path = (os.environ if environment is None else environment).get("PATH", "")
    folders = [folder for folder in path.split(os.pathsep)
               if folder and os.path.normcase(os.path.normpath(folder)) != os.path.normcase(str(START))]
    return shutil.which("codex", path=os.pathsep.join(folders))


if __name__ == "__main__":
    sys.path.insert(0, str(START.parents[2]))
    codex = find_codex()
    if codex is None:
        sys.exit("codex was not found. Install it from the AI Assistant's list.")
    sys.exit(run(sys.argv[1:], codex))
