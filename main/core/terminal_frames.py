"""Whole screen updates in the app's terminals, as a real terminal shows them.

Programs that redraw the screen (Claude Code, Codex, full-screen tools) wrap each redraw in
synchronized output, DECSET 2026, so the terminal paints it at once. The bundled xterm.js
ignores that mode and paints whatever part has arrived: SyncFrames holds each frame until it ends.
"""
from __future__ import annotations

import os

BEGIN, END = "\x1b[?2026h", "\x1b[?2026l"

# Set by the terminal or multiplexer the app itself was started from: a program in this
# terminal would otherwise use that one's features (tmux passthrough, kitty images, ...).
_OUTER_TERMINAL = ("TMUX", "TMUX_PANE", "STY", "ZELLIJ", "ZELLIJ_SESSION_NAME", "VTE_VERSION",
                   "WT_SESSION", "WT_PROFILE_ID", "KITTY_WINDOW_ID", "KITTY_PID", "TERM_PROGRAM_VERSION",
                   "TERMINAL_EMULATOR", "KONSOLE_VERSION", "ITERM_SESSION_ID", "LC_TERMINAL",
                   "LC_TERMINAL_VERSION", "WEZTERM_PANE", "ALACRITTY_WINDOW_ID", "ZED_TERM",
                   "INSIDE_EMACS", "VIM_TERMINAL", "NVIM")


def terminal_environment(env: dict) -> dict:
    """A session's environment names this terminal, never the one the app was started from."""
    for name in _OUTER_TERMINAL:
        env.pop(name, None)
    env.update(TERM="xterm-256color", COLORTERM="truecolor", TERM_PROGRAM="MCUFlasher")
    if os.name != "nt":
        # Claude Code frames its redraws only for terminals it knows. Not on Windows: there the
        # pseudoconsole between it and the app repaints on its own.
        env["CLAUDE_CODE_FORCE_SYNC_OUTPUT"] = "1"
    return env


def frame_mode_reply(data: str) -> str:
    """xterm.js answers a query for mode 2026 (DECRQM) with "unknown"; the session holds its frames."""
    return data.replace("\x1b[?2026;0$y", "\x1b[?2026;2$y")


class SyncFrames:
    """Passes terminal output on, holding each synchronized frame until it ends."""

    TIMEOUT = 0.15      # Like other terminals: a frame that never ends shows after this anyway.
    LIMIT = 1 << 20

    def __init__(self):
        self._held = ""         # The open frame from its start, or a start cut off by a read.
        self._framed = False
        self.deadline = None    # When what is held shows even unfinished (time.monotonic()).

    def feed(self, text: str, now: float) -> str:
        """What may show now; the rest waits for the end of its frame."""
        data, shown = self._held + text, []
        scanned = max(0, len(self._held) - len(END) + 1) if self._framed else 0
        self._held = ""
        while data:
            if not self._framed:
                start = data.find(BEGIN)
                if start < 0:
                    cut = len(data) - next((size for size in range(len(BEGIN) - 1, 0, -1)
                                            if data.endswith(BEGIN[:size])), 0)
                    shown.append(data[:cut])
                    self._held = data[cut:]
                    break
                shown.append(data[:start])
                data, scanned, self._framed, self.deadline = data[start:], len(BEGIN), True, now + self.TIMEOUT
            end = data.find(END, scanned)
            if end < 0:
                self._held = data
                break
            shown.append(data[:end + len(END)])
            data, self._framed, self.deadline = data[end + len(END):], False, None
        if not self._held:
            self.deadline = None
        elif self.deadline is None:
            self.deadline = now + self.TIMEOUT
        if self._held and (now >= self.deadline or len(self._held) > self.LIMIT):
            shown.append(self.flush())
        return "".join(shown)

    def flush(self) -> str:
        """Everything held, finished or not."""
        held, self._held, self._framed, self.deadline = self._held, "", False, None
        return held
