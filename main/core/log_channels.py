"""Named log channels for the Serial Monitor.

A sketch starts a line with ``<LOGS#Name>`` (1-24 letters, digits, ``_`` or ``-``). On a
Wi-Fi board's port the monitor's Logs list shows one channel at a time; in every other
view the tag reads ``[Name] ``. ``<LOGS@9600#Name>`` also works: the number is ignored.
"""
from __future__ import annotations

from pathlib import Path
import re

TAG = re.compile(r"[ \t]*<LOGS(?:@[0-9]{1,7})?#([A-Za-z0-9_-]{1,24})> ?")
_NAME = re.compile(r"<LOGS(?:@[0-9]{1,7})?#([A-Za-z0-9_-]{1,24})>")
# A line start that may still become a tag; anything else is decided at once.
_OPEN = re.compile(r"[ \t]*(?:<(?:L(?:O(?:G(?:S(?:@[0-9]{0,7})?(?:#[A-Za-z0-9_-]{0,24})?)?)?)?)?)?\Z")
_HEAD = 48  # longer than any tag with its indent
SOURCES = {".ino", ".h", ".hpp", ".c", ".cc", ".cpp", ".cxx", ".py"}
LIMIT = 32  # channels one monitor keeps apart


def source_channels(directory) -> list[str]:
    """The channel names a sketch's root sources print, in order of first appearance."""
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
        for name in _NAME.findall(text):
            if name not in names and len(names) < LIMIT:
                names.append(name)
    return names


class LineChannels:
    """Split streamed text into ``(text, meta, channel, label)`` pieces, line by line.

    ``channel`` is the line's name, or "" for an untagged line. A tagged line starts with a
    ``label`` piece (empty text) and then its text without the tag. Only an undecided line
    start, never longer than a tag, waits for the next chunk.
    """

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.channel: str | None = None  # None: at a line start
        self._held: list[tuple[str, object]] = []

    def feed(self, text: str, meta=None) -> list[tuple[str, object, str, bool]]:
        pieces = []
        for part in re.split(r"(?<=\n)", text):
            if not part:
                continue
            if self.channel is None:
                self._held.append((part, meta))
                head = "".join(held for held, _ in self._held)
                match = TAG.match(head)
                if not match and "\n" not in head and len(head) < _HEAD and _OPEN.match(head):
                    continue
                self.channel = match[1] if match else ""
                pieces += self._release(match.end() if match else 0)
            else:
                pieces.append((part, meta, self.channel, False))
            if part.endswith("\n"):
                self.channel = None
        return pieces

    def flush(self) -> list[tuple[str, object, str, bool]]:
        """The stream ended or restarted: an undecided line start is ordinary text."""
        if self.channel is not None or not self._held:
            return []
        self.channel = ""
        return self._release(0)

    def _release(self, cut: int):
        held, self._held = self._held, []
        pieces = [("", held[0][1], self.channel, True)] if self.channel else []
        for text, meta in held:
            if cut >= len(text):
                cut -= len(text)
                continue
            pieces.append((text[cut:], meta, self.channel, False))
            cut = 0
        return pieces
