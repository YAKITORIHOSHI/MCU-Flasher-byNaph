"""Whole screen updates in the app's terminals, as a real terminal shows them.

Programs that redraw the screen (Claude Code, Codex, full-screen tools) wrap each redraw in
synchronized output, DECSET 2026, so the terminal paints it at once. The bundled xterm.js
(VS Code's terminal engine) holds each such frame itself and answers queries for the mode.
"""
from __future__ import annotations

import json
import os
import shutil
import sys

# Set by the terminal or multiplexer the app itself was started from: a program in this
# terminal would otherwise use that one's features (tmux passthrough, kitty images, ...).
_OUTER_TERMINAL = ("TMUX", "TMUX_PANE", "STY", "ZELLIJ", "ZELLIJ_SESSION_NAME", "VTE_VERSION",
                   "WT_SESSION", "WT_PROFILE_ID", "KITTY_WINDOW_ID", "KITTY_PID", "TERM_PROGRAM_VERSION",
                   "TERMINAL_EMULATOR", "KONSOLE_VERSION", "ITERM_SESSION_ID", "LC_TERMINAL",
                   "LC_TERMINAL_VERSION", "WEZTERM_PANE", "ALACRITTY_WINDOW_ID", "ZED_TERM",
                   "INSIDE_EMACS", "VIM_TERMINAL", "NVIM")


def terminal_environment(env: dict, sketch=None) -> dict:
    """A session's environment names this terminal, never the one the app was started from.

    Its AI may press Clean, Compile and Upload with `mcu-flasher` (main/core/ai_buttons.py), for the
    sketch around its working directory or else the one this terminal opened in."""
    for name in _OUTER_TERMINAL:
        env.pop(name, None)
    # The app's private Python stays on PATH for its tools but is never the active environment:
    # uv took it as one, so Hermes's installer ran its package manager there ("No module named 'pm'").
    for name in [key for key in env if key.upper() in ("VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT")]:
        del env[name]
    env.update(TERM="xterm-256color", COLORTERM="truecolor", TERM_PROGRAM="MCUFlasher")
    from main.core.constants import SCRIPT_DIR
    path = next((key for key in env if key.upper() == "PATH"), "PATH")  # Windows also spells it Path.
    tools = SCRIPT_DIR / "src" / "agent-bin"
    # A typed `codex` passes main/core/codex_start.py, where Codex is installed at all.
    starter = str(tools / "codex-start") if shutil.which("codex", path=env.get(path) or "") else None
    env[path] = os.pathsep.join(filter(None, (str(tools), starter, env.get(path))))
    if sketch:
        env["MCU_FLASHER_SKETCH"] = str(sketch)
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
