"""Named logs for the Serial Monitor.

A sketch wraps each message in its log's tag, ``<LOGS#Setup>Wi-Fi connected<LOGS#Setup>``:
1-24 letters, digits, ``_`` or ``-``; ``<LOGS@9600#Setup>`` also works, its number ignored.
``<LOGS#!Status!>`` names a global log: every log's view shows its messages too.
On a Wi-Fi board's port the monitor's Logs list shows one log at a time; every other view
marks the message ``[Setup] Wi-Fi connected``. The tags never show.
"""
from __future__ import annotations

from pathlib import Path
import re

TAG = re.compile(r"<LOGS(?:@[0-9]{1,7})?#(?:!([A-Za-z0-9_-]{1,24})!|([A-Za-z0-9_-]{1,24}))>")
# A chunk's end that may still become a tag waits for the next chunk.
_PARTIAL = re.compile(r"<(?:L(?:O(?:G(?:S(?:@[0-9]{0,7})?(?:#!?[A-Za-z0-9_-]{0,24}!?)?)?)?)?)?\Z")
SOURCES = {".ino", ".h", ".hpp", ".c", ".cc", ".cpp", ".cxx", ".py"}
LIMIT = 32  # logs one monitor keeps apart


def tag_name(match) -> tuple[str, bool]:
    """A TAG match's log name, and whether it is global (``<LOGS#!Name!>``)."""
    return (match[1], True) if match[1] else (match[2], False)


def source_channels(directory) -> list[str]:
    """The log names a sketch's root sources print, in order of first appearance."""
    names: list[str] = []
    try:
        files = sorted(path for path in Path(directory).iterdir()
                       if path.suffix.lower() in SOURCES and path.is_file())[:64]
    except (OSError, TypeError, ValueError):
        return names
    for path in files:
        try:
            with path.open("rb") as stream:
                text = stream.read(512 * 1024).decode("utf-8", errors="replace")
        except OSError:
            continue
        for match in TAG.finditer(text):
            name = tag_name(match)[0]
            if name not in names and len(names) < LIMIT:
                names.append(name)
    return names


class LogSplitter:
    """Split streamed device text into ``(text, meta, log, label, shared)`` pieces.

    ``log`` names the message a piece belongs to, or is "" outside messages. A message runs
    from ``<LOGS#Name>`` to the same name's tag, another log's tag or the end of its line; the
    tags and the spaces after the opening one never show. A ``label`` piece (empty text)
    opens each message that shows text: the view starts it on a new line and may mark it
    ``[Name]``. A message ends its own line: its closing tag adds the line break, and drops
    the one printed right after it. ``shared`` marks a global log's message, ``<LOGS#!Name!>``,
    which every log's view shows.
    """

    def __init__(self):
        self._meta = None
        self.reset()

    def reset(self) -> None:
        self.log: str | None = None  # the open message's name
        self.shared = False  # the open message is global
        self._shown = False  # the open message has shown text
        self._absorb = False  # drop the line break right after a closing tag
        self._held = ""

    def feed(self, text: str, meta=None) -> list[tuple[str, object, str, bool, bool]]:
        self._meta = meta
        pieces = []
        buffer, self._held = self._held + text, ""
        start = position = 0
        while (index := buffer.find("<", position)) >= 0:
            match = TAG.match(buffer, index)
            if match is None:
                if _PARTIAL.match(buffer, index):
                    buffer, self._held = buffer[:index], buffer[index:]
                    break
                position = index + 1
                continue
            name, shared = tag_name(match)
            self._text(buffer[start:index], meta, pieces)
            if self.log == name:
                self._absorb = self._end(meta, pieces)
            else:
                self._end(meta, pieces)
                self.log, self.shared, self._absorb = name, shared, False
            start = position = match.end()
        self._text(buffer[start:], meta, pieces)
        return pieces

    def flush(self) -> list[tuple[str, object, str, bool, bool]]:
        """The stream ended or restarted: held text is ordinary text, and an open message ends."""
        pieces = []
        held, self._held = self._held, ""
        self._text(held, self._meta, pieces)
        self._end(self._meta, pieces)
        self.reset()
        return pieces

    def _text(self, text, meta, pieces) -> None:
        if self._absorb and text:
            rest = text.lstrip("\r")
            if not rest:
                return  # its line break may come with the next chunk
            self._absorb = False
            text = rest[1:] if rest[0] == "\n" else rest
        if self.log is not None and text:
            line, newline, text = text.partition("\n")
            if not self._shown:
                line = line.lstrip(" \t\r")
                if line:
                    pieces.append(("", meta, self.log, True, self.shared))
                    self._shown = True
            if self._shown:
                pieces.append((line + newline, meta, self.log, False, self.shared))
            elif newline:
                pieces.append((newline, meta, "", False, False))  # an empty message keeps its line break
            if newline:
                self.log, self.shared, self._shown = None, False, False
        if text:
            pieces.append((text, meta, "", False, False))

    def _end(self, meta, pieces) -> bool:
        """Close the open message; True when it showed text, whose line this ends."""
        shown = self.log is not None and self._shown
        if shown:
            pieces.append(("\n", meta, self.log, False, self.shared))
        self.log, self.shared, self._shown = None, False, False
        return shown
