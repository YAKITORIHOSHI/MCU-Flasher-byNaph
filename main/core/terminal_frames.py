"""Whole screen updates in the app's terminals, as a real terminal shows them.

Programs that redraw the screen (Claude Code, Codex, full-screen tools) wrap each redraw in
synchronized output, DECSET 2026, so the terminal paints it at once. The bundled xterm.js
(VS Code's terminal engine) holds each such frame itself and answers queries for the mode.
"""
from __future__ import annotations

import json
import os
import sys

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



def xterm_windows_pty() -> str:
    """xterm's windowsPty option (JSON) for a page over ConPTY, filled in as VS Code does."""
    if sys.platform != "win32":
        return "{}"
    return json.dumps({"backend": "conpty", "buildNumber": sys.getwindowsversion().build})
