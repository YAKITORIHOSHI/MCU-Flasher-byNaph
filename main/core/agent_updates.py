"""Tells an assistant that ended to update itself from one that the person ended.

Every maker's program replaces itself in its own way: Codex leaves its screen, runs its
installer and asks to be started again; Hermes hands over to its updater; others start an
updater that works on after they have exited. To a terminal all of these look like an exit.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import time

_ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
# What the programs themselves print last. A sentence in a conversation must not pass for one, so
# each names an update and its end, or asks for a new start of the program after one.
_SAID = re.compile(
    r"update ran successfully"
    r"|updat(?:e|ing) (?:codex|claude(?: code)?|hermes|antigravity|agy|opencode) via\b"
    r"|successfully updated (?:from|to)\b"
    r"|(?:update|upgrade)(?:d)? (?:is |was )?(?:complete|completed|finished|installed|applied)\b"
    r"|(?:codex|claude(?: code)?|hermes|antigravity|agy) (?:was |has been |is )?(?:updated|upgraded)\b"
    r"|please (?:restart|relaunch|reopen) (?:codex|claude|hermes|antigravity|agy)\b"
    r"|(?:restart|relaunch|run) (?:codex|claude|hermes|antigravity|agy)(?: again)? to (?:use|apply|finish|complete)\b",
    re.I)
_RECENT = 45            # Seconds before the exit in which a replaced program counts as this update
_UPDATER_SECONDS = 900  # The longest an updater that is still changing the program is waited for
_QUIET_SECONDS = 60     # An updater that has changed nothing for this long is not waited for any more
_UNSAID_SECONDS = 2     # How long something left behind may take to show that it is an updater
_LOOP_SECONDS = 90      # Two "updates" closer together than this are a program that cannot start


def said_update(output: str) -> bool:
    """Whether the last lines on the screen are an updater's."""
    lines = [line.strip() for line in _ANSI.sub("\n", output).replace("\r", "\n").split("\n")]
    return bool(_SAID.search(" ".join(" ".join([line for line in lines if line][-14:]).split())))


def fingerprint(executable) -> tuple:
    """The program on disk: its command and what that leads to."""
    found = []
    for path in dict.fromkeys((os.path.abspath(executable), os.path.realpath(executable))):
        try:
            info = os.stat(path)
            found.append((path, info.st_mtime_ns, info.st_size, info.st_ino))
        except OSError:
            found.append((path, 0, 0, 0))
    return tuple(found)


def _written(executable) -> float:
    """When the program was last put there. Installers keep a file's own date, its folder tells."""
    newest = 0.0
    real = Path(os.path.realpath(executable))
    for path in (executable, real, os.path.dirname(os.path.abspath(executable)), real.parent):
        try:
            newest = max(newest, os.stat(path).st_mtime)
        except OSError:
            pass
    return newest


class UpdateWatch:
    """One session's program, to ask once it has exited whether it left to update itself."""

    def __init__(self, executable, *, clock=time.monotonic, wait=time.sleep):
        self._executable, self._clock, self._wait = executable, clock, wait
        self._seen = fingerprint(executable)
        self._changed_at = None

    def look(self) -> None:
        now = fingerprint(self._executable)
        if now != self._seen:
            # A program that updates itself quietly while it is used changed long before the exit.
            self._seen = now
            self._changed_at = self._clock() - max(0.0, time.time() - _written(self._executable))

    def updated(self, output: str) -> bool:
        """At its exit, without waiting: whether the last thing the program did was to update itself."""
        self.look()
        return said_update(output) or (self._changed_at is not None and self._clock() - self._changed_at <= _RECENT)

    def ended(self, output: str, *, leftovers=lambda: 0, running=lambda: True, on_wait=lambda: None) -> bool:
        """Whether the exit was an update, after waiting for an updater that is still at work.

        ``leftovers()`` counts the session's processes that outlived the program; ``running()``
        turns false when the workspace closes.
        """
        self.look()
        ended_at = self._clock()
        said, told = said_update(output), False
        while running():
            now = self._clock()
            changed = self._changed_at is not None and self._changed_at >= ended_at - _RECENT
            updated, waited = said or changed, now - ended_at
            present = os.path.exists(self._executable)
            if not updated:
                if waited >= _UNSAID_SECONDS or not leftovers():
                    return False
            else:
                if not told:
                    told = True
                    on_wait()
                quiet = now - max(ended_at, self._changed_at or ended_at)
                if present and (quiet >= _QUIET_SECONDS or quiet >= 1 and not leftovers()) or waited >= _UPDATER_SECONDS:
                    return True
            self._wait(.25)
            self.look()
        return False


class RestartLimit:
    """Starts an updated program again, but not one that keeps ending straight away."""

    def __init__(self, clock=time.monotonic):
        self._clock, self._last = clock, None

    def allow(self) -> bool:
        now, last = self._clock(), self._last
        self._last = now
        return last is None or now - last >= _LOOP_SECONDS
