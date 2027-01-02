"""OpenCode repairs that need no download: a session database OpenCode refuses to open, and the note of a server that is gone.

OpenCode keeps its sessions in ``<XDG data>/opencode/opencode*.db`` (``~/.local/share`` on every OS,
including Windows). It stops with "Database is not empty and has no session table" when that
database holds tables it does not know: OpenCode 1.x (npm's opencode-ai) opens only a ``session``
table, 2.x (OpenCode's own installer) also ``session_v2``, so a 2.x database stops 1.x. Moving the
database (with its -wal and -shm) aside lets OpenCode start a fresh one; nothing is deleted.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

DATABASE_ERROR = "Database is not empty and has no session table"


def data_directory(environment=None, *, variable="XDG_DATA_HOME", folder="share") -> Path:
    environment = os.environ if environment is None else environment
    base = environment.get(variable)
    if not base:
        # OpenCode (Bun) takes the home folder from USERPROFILE on Windows and HOME elsewhere.
        home = environment.get("USERPROFILE" if os.name == "nt" else "HOME") or str(Path.home())
        base = str(Path(home) / ".local" / folder)
    return Path(base) / "opencode"


def _opencode_runs(pid: int) -> bool:
    """Whether this process is OpenCode. True where that cannot be told."""
    try:
        import psutil
    except ImportError:
        return True
    try:
        process = psutil.Process(pid)
        return ("opencode" in process.name().casefold()
                or any("opencode" in word.casefold() for word in process.cmdline()[:3]))
    except (psutil.NoSuchProcess, psutil.AccessDenied):  # Its number went to a program of the system.
        return False
    except (psutil.Error, OSError):
        return True


def forget_dead_server(environment=None) -> bool:
    """Remove the note about an OpenCode 2 server that no longer runs. True when there was one.

    OpenCode 2 keeps one server behind all its windows and notes it in ``<XDG state>/opencode/service.json``.
    A server that ended from outside, with the terminal it was started in or with the computer, leaves that note,
    and the next OpenCode waits 5 seconds for it. Without a note it starts a server at once.
    """
    note = data_directory(environment, variable="XDG_STATE_HOME", folder="state") / "service.json"
    try:
        text = note.read_bytes()
        pid = json.loads(text)["pid"]
        if type(pid) is not int or pid <= 0 or _opencode_runs(pid) or note.read_bytes() != text:
            return False
        note.unlink()
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _tables(database: Path) -> set[str] | None:
    try:
        with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True, timeout=2)) as connection:
            return {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
    except (sqlite3.Error, OSError, ValueError):
        return None  # Unreadable or busy: never moved on a guess.


def unusable_databases(folder: Path, *, refused: bool = False) -> list[Path]:
    """Databases OpenCode stops on. ``refused``: OpenCode just said so, whichever version it is.

    No version opens tables without ``session`` or ``session_v2``. Only after OpenCode refused
    does a 2.x database (``session_v2`` alone) count too: then the refusing one was 1.x, which
    reads only opencode.db. A working 2.x OpenCode keeps its database.
    """
    tables = {database: _tables(database) for database in sorted(Path(folder).glob("opencode*.db"))}
    found = [database for database, names in tables.items()
             if names and {name for name in names if not name.startswith("_")}
             and not names & {"session", "session_v2"}]
    main = Path(folder) / "opencode.db"
    if refused and not found and tables.get(main) and "session" not in tables[main]:
        found = [main]
    return found


def set_aside_unusable_databases(environment=None, *, refused: bool = False) -> list[Path]:
    """Move each unusable database to ``<name>.unusable-<time>`` and return where they went."""
    moved = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for database in unusable_databases(data_directory(environment), refused=refused):
        target = database.with_name(f"{database.name}.unusable-{stamp}")
        try:
            os.replace(database, target)
        except OSError:
            continue  # Windows refuses while OpenCode still holds it open.
        for suffix in ("-wal", "-shm"):
            companion = database.with_name(database.name + suffix)
            try:
                os.replace(companion, target.with_name(target.name + suffix))
            except OSError:
                pass
        moved.append(target)
    return moved


def set_aside_refused_database(environment=None, *, attempts: int = 40, pause: float = .1) -> list[Path]:
    """OpenCode just refused its database: move it aside as soon as the exiting OpenCode lets go."""
    for _ in range(attempts):
        moved = set_aside_unusable_databases(environment, refused=True)
        if moved or not unusable_databases(data_directory(environment), refused=True):
            return moved
        time.sleep(pause)
    return []


_TERMINAL_ESCAPES = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")


def stopped_message(agent: str, error: Exception, output: str, repaired=()) -> str:
    """Why the agent's Windows terminal ended: its own last words, not a lost terminal.

    ``repaired``: databases already set aside after OpenCode refused them during this session.
    """
    if not isinstance(error, EOFError):
        return f"{agent} lost its Windows terminal: {error}"
    if DATABASE_ERROR in output and (repaired or set_aside_refused_database(attempts=10)):
        return (f"{agent} could not open its session database, so MCU Flasher set it aside. "
                f"Start {agent} again; it begins with a fresh database.")
    lines = [line.strip() for line in _TERMINAL_ESCAPES.sub("", output).replace("\r", "\n").splitlines()]
    last = next((line for line in reversed(lines) if line), "")
    return f"{agent} stopped." + (f" Its last message: {last[:200]}" if last else "")
