"""
MCU Flasher Project Terminal

The Project Terminal uses the same native architecture as the OpenCode panel:
pywebview/WebView2 renders xterm.js, while pywinpty owns the real Windows
PowerShell and Command Prompt sessions.  It runs in a small child process so
the Qt event loop and WebView2 message loop never compete with one another.
"""

from __future__ import annotations

import argparse
import asyncio
import codecs
import ctypes
import concurrent.futures
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
from collections import deque
from typing import Any
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


if __name__ == "__main__" and sys.platform != "win32":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from src.modules.ubuntu_release import enforce_supported_ubuntu
    if not enforce_supported_ubuntu():
        raise SystemExit(1)

SCRIPT_DIR = Path(__file__).resolve().parent.parent.parent
ENV_SITE_PACKAGES = SCRIPT_DIR / "env" / "Lib" / "site-packages"
XTERM_ASSET_DIR = SCRIPT_DIR / "src" / "assets" / "xterm"
TERMINAL_LINKS_SCRIPT = SCRIPT_DIR / "src" / "editor" / "terminal_links.js"
CLIPBOARD_LIMIT = 4_000_000
if sys.platform == "win32" and ENV_SITE_PACKAGES.exists() and str(ENV_SITE_PACKAGES) not in sys.path:
    sys.path.insert(0, str(ENV_SITE_PACKAGES))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from src.modules.runtime_resources import performance_profile

try:
    from winpty import PtyProcess
except Exception:
    PtyProcess = None

try:
    import websockets
except Exception:
    websockets = None

try:
    import webview
except Exception:
    webview = None


WINDOW_TITLE = f"MCU Flash GUI - Project Terminal [{os.getpid()}]"


def _resolve_terminal_theme() -> dict:
    def make_theme(bg: str, fg: str, cursor: str, selection: str, palette: dict[str, str]) -> dict:
        return {
            "bg": bg,
            "fg": fg,
            "cursor": cursor,
            "selection": selection,
            "xterm": {
                "background": bg,
                "foreground": fg,
                "cursor": cursor,
                "selectionBackground": selection,
                **palette,
            },
        }

    theme = "light"     # Frost White until a theme is chosen.
    for cfg in (SCRIPT_DIR / "src" / "gui_config.json",):
        try:
            if cfg.exists():
                data = json.loads(cfg.read_text(encoding="utf-8"))
                shared = data.get("shared", {})
                if shared.get("theme_follow_system", False):
                    from main.core.config import _detect_system_theme
                    theme = _detect_system_theme()
                    break
                m = shared.get("theme_mode", "light")
                if m:
                    theme = m
                    break
        except Exception:
            pass

    if theme == "light":
        return make_theme(
            "#eef2f5", "#24292f", "#0969da", "#e1e4e8",
            {
                "black": "#57606a", "red": "#cf222e", "green": "#1a7f37",
                "yellow": "#9a6700", "blue": "#0969da", "magenta": "#8250df",
                "cyan": "#0969da", "white": "#1f2328",
                "brightBlack": "#57606a", "brightRed": "#cf222e",
                "brightGreen": "#1a7f37", "brightYellow": "#9a6700",
                "brightBlue": "#0969da", "brightMagenta": "#8250df",
                "brightCyan": "#0969da", "brightWhite": "#1f2328",
            },
        )
    elif theme in ("solarized_dark", "solarized", "solarize", "solarize_dark"):
        return make_theme(
            "#002b36", "#ffffff", "#2aa198", "#073642",
            {
                "black": "#d0e4e8", "red": "#dc322f", "green": "#859900",
                "yellow": "#b58900", "blue": "#268bd2", "magenta": "#d33682",
                "cyan": "#2aa198", "white": "#ffffff",
                "brightBlack": "#d0e4e8", "brightRed": "#dc322f",
                "brightGreen": "#859900", "brightYellow": "#b58900",
                "brightBlue": "#268bd2", "brightMagenta": "#d33682",
                "brightCyan": "#2aa198", "brightWhite": "#ffffff",
            },
        )
    return make_theme(
        "#10151c", "#e0e6ed", "#00d2ff", "#243040",
        {
            "black": "#8fa1b3", "red": "#f05050", "green": "#5ccc6e",
            "yellow": "#e8b83a", "blue": "#61afef", "magenta": "#c678dd",
            "cyan": "#00d2ff", "white": "#ffffff",
            "brightBlack": "#8fa1b3", "brightRed": "#f05050",
            "brightGreen": "#5ccc6e", "brightYellow": "#e8b83a",
            "brightBlue": "#61afef", "brightMagenta": "#c678dd",
            "brightCyan": "#00d2ff", "brightWhite": "#ffffff",
        },
    )


HTML_CONTENT_TEMPLATE = r"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>MCU Flash GUI - Project Terminal</title>
    <style>
        :root {
            --terminal-bg: __THEME_BG__;
            --terminal-fg: __THEME_FG__;
        }
        html, body {
            margin: 0; padding: 0; width: 100%; height: 100%;
            background: var(--terminal-bg); color: var(--terminal-fg);
            font-family: Consolas, "Courier New", monospace; font-size: 14px;
            overflow: hidden; box-sizing: border-box;
        }
        #terminal-root {
            width: 100%; height: 100%; box-sizing: border-box;
            background: var(--terminal-bg); position: relative;
        }
        .terminal-host {
            display: none; width: 100%; height: 100%; box-sizing: border-box;
            background: var(--terminal-bg); position: absolute; top: 0; left: 0;
        }
        .terminal-host.active { display: block; }
        .xterm {
            padding: 2px 4px !important;
            height: 100% !important;
            box-sizing: border-box;
        }
        .xterm-viewport {
            background: var(--terminal-bg) !important;
            overflow-y: auto !important;
            scrollbar-width: none;
        }
        .xterm-screen {
            background: var(--terminal-bg) !important;
        }
        .xterm .xterm-viewport::-webkit-scrollbar {
            display: none; width: 0; height: 0;
        }
    </style>
    <link rel="stylesheet" href="/assets/xterm/xterm.css" />
    <script src="/assets/xterm/xterm.js" onerror="window.xtermErr=true"></script>
    <script src="/assets/xterm/xterm-addon-fit.js" onerror="window.xtermErr=true"></script>
    <script src="/assets/xterm/xterm-addon-webgl.js"></script>
    <script src="/assets/xterm/xterm-addon-unicode11.js"></script>
    <script src="/assets/editor/terminal_links.js"></script>
</head>
<body>
    <div id="terminal-root">
        <div id="empty-state" style="display: flex; flex-direction: column; align-items: center; justify-content: center; height: 100%; color: __THEME_FG__; opacity: 0.5; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; font-size: 13px; text-align: center; padding: 20px; box-sizing: border-box; user-select: none;">
            <div style="font-size: 15px; font-weight: 600; margin-bottom: 6px; color: __THEME_FG__;">No Terminal Session Open</div>
            <div>Use the <b>New terminal session</b> menu above to open PowerShell or Command Prompt.</div>
        </div>
    </div>
    <script>
        const hosts = {};
        const terminals = {};
        const fitAddons = {};
        let activeShell = null;
        let socket = null;
        let fallback = false;
        let currentFontSize = 14;
        let configuredFontSize = 14;
        let currentTheme = __THEME_XTERM__;
        const root = document.getElementById("terminal-root");
        const emptyState = document.getElementById("empty-state");

        function setFontSize(size) {
            currentFontSize = Math.max(6, Math.min(48, size));
            Object.values(terminals).forEach(term => { term.options.fontSize = currentFontSize; });
            scheduleFit();
        }

        function applyTheme(nextTheme) {
            if (!nextTheme || typeof nextTheme !== "object") return;
            currentTheme = Object.assign({}, currentTheme || {}, nextTheme);
            const bg = currentTheme.background || "#10151c";
            const fg = currentTheme.foreground || "#e0e6ed";
            document.documentElement.style.setProperty("--terminal-bg", bg);
            document.documentElement.style.setProperty("--terminal-fg", fg);
            document.body.style.backgroundColor = bg;
            document.body.style.color = fg;
            if (root) {
                root.style.backgroundColor = bg;
                root.querySelectorAll(".terminal-host, .xterm").forEach(node => {
                    node.style.backgroundColor = bg;
                });
            }
            if (emptyState) {
                emptyState.style.color = fg;
                if (emptyState.firstElementChild) emptyState.firstElementChild.style.color = fg;
            }
            if (fallback && root && root.firstElementChild) {
                root.firstElementChild.style.color = fg;
            }
            Object.values(terminals).forEach(term => {
                try {
                    term.options.theme = Object.assign({}, term.options.theme || {}, currentTheme);
                    term.mcuReadable?.();
                    term.refresh(0, term.rows - 1);
                } catch (e) {}
            });
        }
        applyTheme(currentTheme);

        const lastSizes = {};
        const replayDepth = {};
        function writeOutput(id, data, replay = false) {
            const term = terminals[id];
            if (!term || typeof data !== "string") return;
            if (replay) replayDepth[id] = (replayDepth[id] || 0) + 1;
            // Replies from a replay must never become input to a running CLI.
            // write callbacks bound the backend's pending output by what xterm
            // has actually parsed, keeping verbose commands within RAM limits.
            term.write(data, () => {
                if (replay) replayDepth[id]--;
                if (!replay && socket && socket.readyState === WebSocket.OPEN) {
                    socket.send(JSON.stringify({type: "ack", shell: id, chars: data.length}));
                }
            });
        }

        function getOrCreateHost(id) {
            let host = hosts[id] || document.getElementById("term-" + id);
            if (!host) {
                host = document.createElement("div");
                host.id = "term-" + id;
                host.className = "terminal-host";
                root.appendChild(host);
                hosts[id] = host;
            }
            return host;
        }

        function setActiveShell(kind) {
            activeShell = kind || null;
            if (!activeShell || !hosts[activeShell]) {
                Object.keys(hosts).forEach(k => {
                    if (hosts[k]) hosts[k].classList.remove("active");
                });
                if (emptyState) emptyState.style.display = "flex";
                return;
            }
            if (emptyState) emptyState.style.display = "none";
            Object.keys(hosts).forEach(k => {
                if (hosts[k]) hosts[k].classList.toggle("active", k === activeShell);
            });
            const selectedShell = activeShell;
            window.requestAnimationFrame(() => {
                if (selectedShell !== activeShell) return;
                const host = hosts[activeShell];
                if (host && host.offsetWidth > 40 && host.offsetHeight > 40) {
                    if (fitAddons[activeShell]) {
                        try { fitAddons[activeShell].fit(); } catch (e) {}
                    }
                    if (terminals[activeShell]) {
                        try {
                            terminals[activeShell].refresh(0, terminals[activeShell].rows - 1);
                            if (document.hasFocus()) terminals[activeShell].focus();
                        } catch (e) {}
                    }
                    sendResize(activeShell);
                }
            });
        }

        function makeTerminal(kind) {
            if (!kind) return false;
            if (terminals[kind]) return true;
            if (typeof Terminal === "undefined" || typeof FitAddon === "undefined") {
                return false;
            }
            try {
                const host = getOrCreateHost(kind);
                const term = new Terminal({
                    cursorBlink: __CURSOR_BLINK__,
                    cursorStyle: "block",
                    fontSize: currentFontSize,
                    fontFamily: 'Consolas, "Courier New", monospace',
                    scrollback: __SCROLLBACK__,
                    minimumContrastRatio: 4.5,
                    allowProposedApi: true,
                    scrollbar: { showScrollbar: false },
                    // pywinpty runs the bundled ConPTY (conpty.dll): VS Code's settings for it.
                    windowsPty: __WINDOWS_PTY__,
                    reflowCursorLine: true,
                    theme: Object.assign({}, currentTheme)
                });
                const fit = new FitAddon.FitAddon();
                term.loadAddon(fit);
                term.open(host);
                window.mcuTerminalEngine?.(term);
                if (window.mcuEnhanceTerminal) {
                    // Clickable links, Ctrl+C/Ctrl+V/Ctrl+Shift+C/V and Shift+Insert.
                    window.mcuEnhanceTerminal(term, {
                        ctrlVPastes: true,
                        // Ctrl+= / Ctrl+- zoom every shell; Ctrl+0 returns to the app's size.
                        zoom: step => setFontSize(step ? currentFontSize + step : configuredFontSize),
                        openLink: url => {
                            if (socket && socket.readyState === WebSocket.OPEN) {
                                socket.send(JSON.stringify({ type: "open_link", url }));
                            }
                        },
                    });
                }
                terminals[kind] = term;
                fitAddons[kind] = fit;
                term.onData(data => {
                    // xterm emits both keyboard input and capability replies.
                    // Hidden sessions must also answer their own CLI queries.
                    if (data && !replayDepth[kind] && socket && socket.readyState === WebSocket.OPEN) {
                        socket.send(JSON.stringify({ type: "input", shell: kind, data }));
                    }
                });
                return true;
            } catch (e) {
                console.warn("xterm.js failed to initialize for", kind, e);
                return false;
            }
        }

        function removeTerminal(id) {
            delete lastSizes[id];
            if (terminals[id]) {
                try { terminals[id].dispose(); } catch (e) {}
                delete terminals[id];
            }
            if (fitAddons[id]) {
                delete fitAddons[id];
            }
            const host = hosts[id] || document.getElementById("term-" + id);
            if (host) {
                try { host.remove(); } catch (e) {}
                delete hosts[id];
            }
            if (activeShell === id) {
                setActiveShell(null);
            }
        }

        function enableFallback() {
            fallback = true;
            root.innerHTML = "<pre style='margin:12px;color:__THEME_FG__'>Project Terminal could not load xterm.js.</pre>";
        }

        function sendResize(id) {
            const termId = id || activeShell;
            if (!termId) return;
            const term = terminals[termId];
            if (socket && socket.readyState === WebSocket.OPEN && term) {
                if (term.cols >= 10 && term.rows >= 3) {
                    const size = term.cols + "x" + term.rows;
                    if (lastSizes[termId] === size) return;
                    lastSizes[termId] = size;
                    socket.send(JSON.stringify({
                        type: "resize", shell: termId,
                        cols: term.cols, rows: term.rows
                    }));
                }
            }
        }

        function fitAll() {
            if (!activeShell) return;
            const host = hosts[activeShell];
            if (!host || host.offsetWidth <= 50 || host.offsetHeight <= 50) return;
            if (fitAddons[activeShell]) {
                try { fitAddons[activeShell].fit(); } catch (e) {}
            }
            if (terminals[activeShell]) {
                try { terminals[activeShell].refresh(0, terminals[activeShell].rows - 1); } catch (e) {}
            }
            sendResize(activeShell);
        }

        let fitTimer = 0;
        function scheduleFit() {
            // A drag resizes the page every frame. Refitting (and resizing the shell) each time makes
            // full-screen programs repaint per frame, which blinks and lags: fit once the size rests.
            clearTimeout(fitTimer);
            fitTimer = setTimeout(fitAll, 100);
        }
        window.addEventListener("resize", scheduleFit);

        if (window.xtermErr) {
            enableFallback();
        }

        const wsPort = parseInt(window.location.port || "80", 10) + 1;
        const wsUrl = `ws://${window.location.hostname}:${wsPort}/ws`;
        try { socket = new WebSocket(wsUrl); } catch (e) { socket = null; }

        if (socket) {
            socket.onopen = () => {
                fitAll();
                socket.send(JSON.stringify({ type: "client_ready", xterm: !fallback }));
            };
            socket.onmessage = event => {
                let message;
                try { message = JSON.parse(event.data); } catch (e) { message = null; }
                if (!message) {
                    if (activeShell && terminals[activeShell]) terminals[activeShell].write(event.data);
                    return;
                }
                if (message.type === "theme") {
                    applyTheme(message.theme);
                    return;
                }
                if (message.type === "font") {
                    configuredFontSize = message.size;
                    setFontSize(message.size);
                    return;
                }
                if (message.type === "fit") {
                    scheduleFit();
                    return;
                }
                if (message.type === "create") {
                    makeTerminal(message.shell);
                    setActiveShell(message.shell);
                    return;
                }
                if (message.type === "destroy") {
                    removeTerminal(message.shell);
                    return;
                }
                if (message.type === "activate") {
                    if (message.shell) makeTerminal(message.shell);
                    setActiveShell(message.shell);
                    return;
                }
                if (message.type === "reset") {
                    const term = terminals[message.shell];
                    if (term) {
                        try { term.reset(); } catch (e) {}
                    }
                    return;
                }
                if (message.type === "clear") {
                    const term = terminals[message.shell];
                    if (term) term.clear();
                    return;
                }
                if (message.type === "snapshot") {
                    makeTerminal(message.shell);
                    const term = terminals[message.shell];
                    if (term) {
                        term.reset();
                        writeOutput(message.shell, message.data || "", true);
                        try { term.scrollToBottom(); } catch (e) {}
                    }
                    return;
                }
                if (message.type === "output") {
                    makeTerminal(message.shell);
                    const term = terminals[message.shell];
                    if (term) writeOutput(message.shell, message.data || "");
                    return;
                }
                if (message.type === "paste") {
                    const term = terminals[message.shell];
                    if (term && message.data) { term.paste(message.data); term.focus(); }
                    return;
                }
            };
            socket.onclose = () => {
                const term = terminals[activeShell];
                if (term) term.write("\r\n[Project terminal session closed]\r\n");
            };
        }

        // Files dropped on the window arrive as their paths (pywebview's DOM events give them).
        window.mcuDropText = text => {
            const term = terminals[activeShell];
            if (term) { term.paste(text); term.focus(); }
        };

        // Right-click copies a selection, otherwise pastes, as Windows consoles do.
        root.addEventListener("contextmenu", event => {
            const term = terminals[activeShell];
            if (!term) return;
            event.preventDefault();
            if (term.hasSelection()) {
                window.mcuCopyTerminalText?.(term.getSelection());
                term.clearSelection();
            } else if (socket && socket.readyState === WebSocket.OPEN) {
                socket.send(JSON.stringify({ type: "paste_request", shell: activeShell }));
            }
            term.focus();
        }, true);
        document.addEventListener("paste", event => {
            const term = terminals[activeShell];
            if (!term || !event.clipboardData) return;
            const value = event.clipboardData.getData("text");
            if (socket && socket.readyState === WebSocket.OPEN && value) {
                event.preventDefault();
                event.stopImmediatePropagation();
                term.paste(value);
            }
        }, true);

        if (typeof ResizeObserver !== "undefined") {
            new ResizeObserver(scheduleFit).observe(root);
        }
        [50, 150, 350, 700, 1200].forEach(ms => setTimeout(fitAll, ms));
    </script>
</body>
</html>
"""


def get_terminal_html() -> str:
    from main.core.terminal_frames import xterm_windows_pty

    t = _resolve_terminal_theme()
    profile = performance_profile()
    return (
        HTML_CONTENT_TEMPLATE
        .replace("__SCROLLBACK__", str(profile.terminal_scrollback))
        .replace("__CURSOR_BLINK__", "false" if profile.constrained else "true")
        .replace("__THEME_BG__", t["bg"])
        .replace("__THEME_FG__", t["fg"])
        .replace("__THEME_CURSOR__", t["cursor"])
        .replace("__THEME_SELECTION__", t["selection"])
        .replace("__THEME_XTERM__", json.dumps(t["xterm"], separators=(",", ":")))
        .replace("__WINDOWS_PTY__", xterm_windows_pty())
    )


def _native_shell_executable(kind: str) -> str | None:
    if kind == "cmd":
        root = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
        if root:
            path = Path(root) / "System32" / "cmd.exe"
            if path.exists():
                return str(path)
        return os.environ.get("COMSPEC") or "cmd.exe"

    # For pwsh: check for modern PowerShell 7 first
    pwsh_candidates: list[str | None] = [
        shutil.which("pwsh.exe"),
        shutil.which("pwsh"),
    ]
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if prog_files:
        pwsh_candidates.append(str(Path(prog_files) / "PowerShell" / "7" / "pwsh.exe"))
        pwsh_candidates.append(str(Path(prog_files) / "PowerShell" / "7-preview" / "pwsh.exe"))
    if local_app_data:
        pwsh_candidates.append(str(Path(local_app_data) / "Microsoft" / "PowerShell" / "pwsh.exe"))

    for cand in pwsh_candidates:
        if cand and os.path.isfile(cand):
            return str(Path(cand).resolve())

    # Fallback to Windows PowerShell 5.1
    root = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
    if root:
        path = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if path.exists():
            return str(path)
    return "powershell.exe"


def _build_terminal_env(target_dir: str) -> dict[str, str]:
    env = os.environ.copy()

    # Query registry PATH for system-wide and user environments dynamically
    reg_paths: list[str] = []
    try:
        import winreg
        for root_key, subkey in [
            (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
            (winreg.HKEY_CURRENT_USER, r"Environment"),
        ]:
            try:
                with winreg.OpenKey(root_key, subkey) as k:
                    val, _ = winreg.QueryValueEx(k, "Path")
                    if val and isinstance(val, str):
                        reg_paths.extend(val.split(";"))
            except Exception:
                pass
    except Exception:
        pass

    appdata = os.environ.get("APPDATA", "")
    localappdata = os.environ.get("LOCALAPPDATA", "")
    userprofile = os.environ.get("USERPROFILE", "") or str(Path.home())
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    sys_drive = os.environ.get("SystemDrive", "C:")

    discovered_dirs: list[Path | None] = [
        # NPM global packages (opencode, claude-code, etc.)
        Path(appdata) / "npm" if appdata else None,
        Path(localappdata) / "npm" if localappdata else None,

        # Antigravity CLI (agy)
        Path(localappdata) / "agy" / "bin" if localappdata else None,
        Path(userprofile) / ".antigravity" / "bin" if userprofile else None,

        # Claude Code, OpenCode & pipx / user Python CLIs
        Path(userprofile) / ".local" / "bin" if userprofile else None,
        Path(userprofile) / ".opencode" / "bin" if userprofile else None,
        Path(appdata) / "Python" / f"Python{sys.version_info.major}{sys.version_info.minor}" / "Scripts" if appdata else None,

        # Node.js
        Path(prog_files) / "nodejs" if prog_files else None,
        Path(prog_files_x86) / "nodejs" if prog_files_x86 else None,

        # Modern PowerShell 7
        Path(prog_files) / "PowerShell" / "7" if prog_files else None,
        Path(prog_files) / "PowerShell" / "7-preview" if prog_files else None,
        Path(localappdata) / "Microsoft" / "PowerShell" if localappdata else None,

        # Ollama, GitHub CLI
        Path(localappdata) / "Programs" / "Ollama" if localappdata else None,
        Path(prog_files) / "Ollama" if prog_files else None,
        Path(prog_files) / "GitHub CLI" if prog_files else None,
        Path(localappdata) / "Programs" / "GitHub CLI" if localappdata else None,

        # Git
        Path(prog_files) / "Git" / "cmd" if prog_files else None,
        Path(prog_files) / "Git" / "bin" if prog_files else None,
        Path(prog_files_x86) / "Git" / "cmd" if prog_files_x86 else None,
        Path(localappdata) / "Programs" / "Git" / "cmd" if localappdata else None,

        # MCU Flasher local python & toolchains
        SCRIPT_DIR / "src" / "_python" / "Scripts",
        SCRIPT_DIR / "src" / "_python",
        SCRIPT_DIR / "env" / "Scripts",
        SCRIPT_DIR / "src" / ".platformio-mcu-gui" / "penv" / "Scripts",
        Path(f"{sys_drive}/.platformio-mcu-gui/penv/Scripts"),
        Path(f"{sys_drive}/.mcuflasher-app/.platformio-mcu-gui/penv/Scripts"),
        Path(userprofile) / ".platformio" / "penv" / "Scripts" if userprofile else None,
        SCRIPT_DIR / "installers" / "arduino-cli",
        SCRIPT_DIR / "bin",
    ]

    extra_paths: list[str] = []
    # Add valid discovered directories
    for d in discovered_dirs:
        if d and d.is_dir():
            extra_paths.append(str(d.resolve()))

    # Add valid registry paths (expanding any environment variables in registry)
    for p in reg_paths:
        p_clean = os.path.expandvars(p).strip().strip('"')
        if p_clean and Path(p_clean).is_dir():
            extra_paths.append(str(Path(p_clean).resolve()))

    # Add existing PATH entries
    existing_paths = [
        p.strip().strip('"')
        for p in env.get("PATH", "").split(os.pathsep)
        if p.strip()
    ]

    final_paths: list[str] = []
    seen: set[str] = set()
    for p in existing_paths + extra_paths:
        norm = os.path.normcase(os.path.normpath(p))
        if norm and norm not in seen and os.path.isdir(p):
            seen.add(norm)
            final_paths.append(p)

    env["PATH"] = os.pathsep.join(final_paths)
    # The app's private interpreter overrides must not leak into installed
    # coding CLIs or their child Python processes.
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env.pop("MCU_FLASHER_OFFLINE_RUNTIME", None)
    env.pop("MCU_FLASHER_WORKSPACE_RUNTIME", None)
    env.pop("PIP_NO_INDEX", None)

    # Ensure PATHEXT includes all executable extensions
    pathext = env.get("PATHEXT", "")
    required_exts = [".COM", ".EXE", ".BAT", ".CMD", ".VBS", ".VBE", ".JS", ".JSE", ".WSF", ".WSH", ".MSC", ".CPL", ".PS1"]
    current_exts = [e.upper() for e in pathext.split(";") if e]
    for ext in required_exts:
        if ext not in current_exts:
            current_exts.append(ext)
    env["PATHEXT"] = ";".join(current_exts)

    # Point PLATFORMIO_CORE_DIR to project-local core if available
    local_pio_core = SCRIPT_DIR / "src" / ".platformio-mcu-gui"
    if local_pio_core.is_dir():
        env["PLATFORMIO_CORE_DIR"] = str(local_pio_core.resolve())

    # Terminal capabilities & truecolor support for AI CLIs (Ink, React, Chalk, TrueColor)
    from main.core.terminal_frames import terminal_environment
    terminal_environment(env, sketch=target_dir)
    # Let each CLI detect this real TTY. FORCE_COLOR=1 both limits truecolor
    # detection and conflicts with an inherited NO_COLOR preference.
    if "NO_COLOR" in env:
        env.pop("FORCE_COLOR", None)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if "LANG" not in env or not env["LANG"]:
        env["LANG"] = "en_US.UTF-8"

    return env


def _shell_cd_command(kind: str, target: str) -> str:
    if kind == "cmd":
        return f'cd /d "{target}"\r\n'
    escaped = str(target).replace("'", "''")
    return f"Set-Location -LiteralPath '{escaped}'\r\n"


RE_PWSH_PROMPT = re.compile(r"PS [^>\r\n]*>", re.MULTILINE)
RE_CMD_PROMPT = re.compile(r"[A-Za-z]:\\[^>\r\n]*>", re.MULTILINE)


def re_prompt(kind: str, text: str) -> bool:
    if not text:
        return False
    if kind == "pwsh":
        return bool(RE_PWSH_PROMPT.search(text)) or ("> " in text or text.rstrip().endswith(">"))
    return bool(RE_CMD_PROMPT.search(text)) or ("> " in text or text.rstrip().endswith(">"))


def sanitize_terminal_input(data: str) -> str:
    """Validate the message type without altering PTY protocol bytes."""
    return data if isinstance(data, str) else ""


class PtyResizer:
    """Apply the newest PTY size on a worker thread, never on the websocket loop.

    A native resize can wait on the session's backed-up output, and only the loop
    moves that output to the page. A drag sends many sizes; only the newest applies.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._wanted = None
        self._busy = False

    def request(self, pty, rows, cols) -> None:
        with self._lock:
            self._wanted = (pty, rows, cols)
            if self._busy:
                return
            self._busy = True
        threading.Thread(target=self._apply, name="MCU_PtyResize", daemon=True).start()

    def _apply(self) -> None:
        while True:
            with self._lock:
                wanted, self._wanted = self._wanted, None
                if wanted is None:
                    self._busy = False
                    return
            pty, rows, cols = wanted
            try:
                pty.setwinsize(rows, cols)
            except Exception:
                pass


def _find_free_pair(start_port: int = 8765) -> int:
    for port in range(start_port, start_port + 200, 2):
        try:
            with socket.socket() as first, socket.socket() as second:
                first.bind(("127.0.0.1", port))
                second.bind(("127.0.0.1", port + 1))
            return port
        except OSError:
            continue
    raise OSError("No free local terminal ports were available")


def _web_link(url) -> str:
    """Only complete http(s) URLs leave the terminal; nothing else is opened."""
    text = str(url or "").strip()
    if not 8 <= len(text) <= 8192 or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ""
    return text


def _open_web_link(url) -> bool:
    link = _web_link(url)
    if not link:
        return False
    import webbrowser
    threading.Thread(target=webbrowser.open, args=(link,), kwargs={"new": 2},
                     name="MCUTerminalLink", daemon=True).start()
    return True


def _read_windows_clipboard() -> str:
    """Unicode text from the Windows clipboard, or "" when none is available."""
    if sys.platform != "win32":
        return ""
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    for _ in range(10):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)  # Another program briefly holds the clipboard.
    else:
        return ""
    try:
        handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return ""
        try:
            units = min(kernel32.GlobalSize(handle) // 2, CLIPBOARD_LIMIT)
            return ctypes.wstring_at(pointer, units).split("\x00", 1)[0]
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


class ShellSession:
    pty: Any | None
    thread: Any | None

    def __init__(self, server: "ProjectTerminalServer", session_id: str, kind: str, title: str = ""):
        self.server = server
        self.session_id = session_id
        self.kind = kind
        self.title = title or kind
        self.target = ""
        self.pty = None
        self.thread = None
        self.running = False
        self.ready = False
        self.stop_event = threading.Event()
        self.lock = threading.RLock()
        self.generation = 0
        self.history = deque(maxlen=2000)
        self.history_chars = 0
        self.history_limit = performance_profile().terminal_history_chars
        self.dimensions = (30, 120)
        self.resizer = PtyResizer()
        self._prompt_tracker = None
        self._assistant_input_active = False
        self.ai_slot = None

    def drop_prompt_tracker(self) -> None:
        """The shell ended or restarts: its agent works no more."""
        tracker, self._prompt_tracker = self._prompt_tracker, None
        self._assistant_input_active = False
        if tracker is not None:
            tracker.finish()

    def append_history(self, data: str) -> None:
        with self.lock:
            text = str(data or "")[-self.history_limit:]
            if not text:
                return
            if len(self.history) == self.history.maxlen:
                self.history_chars -= len(self.history.popleft())
            self.history.append(text)
            self.history_chars += len(text)
            while self.history_chars > self.history_limit:
                excess = self.history_chars - self.history_limit
                first = self.history.popleft()
                if len(first) > excess:
                    self.history.appendleft(first[excess:])
                    self.history_chars -= excess
                else:
                    self.history_chars -= len(first)

    def history_text(self) -> str:
        with self.lock:
            return "".join(self.history)


class ProjectTerminalServer:
    def __init__(self, port: int, target_dir: str, initial_cwd: str, port_file: str | None = None, *, owner=None):
        self.port = int(port)
        self.target_dir = os.path.abspath(target_dir)
        self.initial_cwd = os.path.abspath(initial_cwd) if initial_cwd else os.getcwd()
        if not os.path.isdir(self.initial_cwd):
            self.initial_cwd = os.path.expanduser("~")
        self.port_file = Path(port_file) if port_file else None
        self.owner = owner
        self.cmd_drive = None
        if owner is not None:
            from main.platforms.windows_terminal import CmdNetworkDrive
            self.cmd_drive = CmdNetworkDrive(owner, self.target_dir)
        self.loop = None
        self.running = True
        self.httpd = None
        self.http_error = None
        self.http_ready = threading.Event()
        self.sessions = {}
        self.active_shell = None
        self.session_counter = 0
        self.clients = set()
        self.clients_lock = threading.RLock()
        self._pending_output = {}
        self._output_events = {}
        self._loop_thread = None
        self._output_limit = 128_000
        # Shells that ended on their own (exit, Ctrl+D); the workspace closes their tabs.
        self._exit_condition = threading.Condition()
        self._exit_sequence = 0
        self._exit_events = deque(maxlen=64)

    def _write_port_file(self, xterm: bool | None = None, ready: bool | None = None) -> None:
        if not self.port_file:
            return
        try:
            self.port_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {"port": self.port, "pid": os.getpid()}
            if xterm is not None:
                payload["xterm"] = bool(xterm)
            if ready is not None:
                payload["ready"] = bool(ready)
            temporary = self.port_file.with_suffix(self.port_file.suffix + ".tmp")
            temporary.write_text(json.dumps(payload), encoding="utf-8")
            temporary.replace(self.port_file)
        except Exception:
            pass

    async def _send(self, websocket, payload: dict) -> None:
        try:
            if payload.get("type") == "output":
                event = self._output_events.get(websocket)
                while event and sum(self._pending_output.get(websocket, {}).values()) >= self._output_limit:
                    event.clear()
                    await event.wait()
                    if websocket not in self.clients:
                        return
                if event:
                    counts = self._pending_output[websocket]
                    sid = payload.get("shell")
                    # JS reports UTF-16 lengths; match it for Unicode output.
                    chars = len(payload.get("data", "").encode("utf-16-le")) // 2
                    counts[sid] = counts.get(sid, 0) + chars
            await websocket.send(json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass

    def broadcast(self, payload: dict, session: ShellSession | None = None) -> None:
        if not self.loop or not self.loop.is_running():
            return
        with self.clients_lock:
            clients = list(self.clients)
        for websocket in clients:
            try:
                future = asyncio.run_coroutine_threadsafe(self._send(websocket, payload), self.loop)
                if payload.get("type") == "output" and threading.get_ident() != self._loop_thread:
                    # One pending send per reader. Slow xterm clients pause the
                    # reader rather than building an unbounded queue of tasks.
                    while self.running and (session is None or session.running):
                        try:
                            future.result(timeout=0.25)
                            break
                        except concurrent.futures.TimeoutError:
                            continue
                    if not future.done():
                        future.cancel()
            except Exception:
                pass

    def _start_session(self, kind: str) -> bool:
        session = self.sessions.get(kind)
        if not session:
            return False
        with session.lock:
            if not self.running:
                return False
            if session.running:
                return True
            session.generation += 1
            generation = session.generation
            session.running = True
            session.ready = False
            session.target = self.target_dir
            session.stop_event.clear()
            session.history.clear()
            session.history_chars = 0
            session.drop_prompt_tracker()
            from src.modules.ai_prompt_context import new_slot
            session.ai_slot = new_slot()
            session.thread = threading.Thread(
                target=self._shell_worker,
                args=(session, generation),
                name=f"MCUProjectTerminal-{kind}",
                daemon=True,
            )
            session.thread.start()
        self.broadcast({"type": "status", "shell": kind, "running": True, "ready": False})
        return True

    def _stop_session(self, kind: str) -> None:
        session = self.sessions.get(kind)
        if not session:
            return
        with session.lock:
            session.generation += 1
            session.running = False
            session.stop_event.set()
            pty = session.pty
            session.pty = None
            session.drop_prompt_tracker()
        if pty:
            try:
                pty.close(force=True)
            except Exception:
                try:
                    pty.close()
                except Exception:
                    pass

    def _record_exit(self, session_id: str) -> None:
        with self._exit_condition:
            self._exit_sequence += 1
            self._exit_events.append((self._exit_sequence, session_id))
            self._exit_condition.notify_all()

    def wait_for_exits(self, after: int, timeout: float = 25.0) -> dict:
        """Long-poll for shells that ended; returns at once when one already has."""
        deadline = time.monotonic() + max(0.0, min(timeout, 60.0))
        with self._exit_condition:
            while self.running and self._exit_sequence <= after:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._exit_condition.wait(remaining)
            exited = [sid for sequence, sid in self._exit_events if sequence > after]
            return {"seq": self._exit_sequence, "exited": exited, "running": self.running}

    def _shell_worker(self, session: ShellSession, generation: int) -> None:
        kind = session.kind
        sid = session.session_id

        def is_current() -> bool:
            with session.lock:
                return (
                    session.generation == generation
                    and session.running
                    and not session.stop_event.is_set()
                )

        executable = _native_shell_executable(kind)
        if not executable or PtyProcess is None:
            message = "\r\n[MCU Flasher] Native PTY support is unavailable.\r\n"
            session.append_history(message)
            self.broadcast({"type": "output", "shell": sid, "data": message})
            with session.lock:
                session.running = False
            self.broadcast({"type": "status", "shell": sid, "running": False, "ready": False})
            return

        argv = [executable, "-NoLogo", "-ExecutionPolicy", "Bypass", "-NoExit"] if kind == "pwsh" else [executable, "/D"]
        pty = None
        directory = None
        ready_candidate = None
        started = False
        try:
            from src.modules.opencode_repair import forget_dead_server
            forget_dead_server()  # An `opencode` typed here would wait for it.
            shell_env = _build_terminal_env(self.target_dir)
            if session.ai_slot:
                from src.modules.ai_prompt_context import SLOT_VARIABLE
                shell_env[SLOT_VARIABLE] = session.ai_slot  # Its agent and their subagents count as one AI.
            cwd = self.target_dir
            if kind == "cmd":
                from main.platforms.windows_terminal import CmdProjectDirectory
                directory = CmdProjectDirectory(
                    self.target_dir, executable, shell_env, owner=self.owner, network_drive=self.cmd_drive)
                argv, cwd, shell_env = directory.argv, directory.cwd, directory.env
            with session.lock:
                dimensions = session.dimensions
            pty = PtyProcess.spawn(argv, cwd=cwd, env=shell_env, dimensions=dimensions)

            with session.lock:
                if not is_current():
                    return
                session.pty = pty
                pty.setwinsize(*session.dimensions)
            started = True
            probe = ""
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            while is_current():
                try:
                    # Everything already waiting, so one repaint reaches the page as one write.
                    data = pty.read(65536)
                except Exception:
                    break
                if data:
                    if not is_current():
                        break
                    if ready_candidate is None:
                        ready_candidate = time.monotonic()
                    text = decoder.decode(data) if isinstance(data, bytes) else str(data)
                    session.append_history(text)
                    tracker = session._prompt_tracker
                    if tracker is not None:
                        tracker.saw_output()
                    if text:
                        # xterm holds a synchronized redraw (mode 2026) until it ends.
                        self.broadcast({"type": "output", "shell": sid, "data": text}, session)
                    probe = (probe + text)[-8000:]
                    if not session.ready and (
                        re_prompt(kind, probe)
                        or (ready_candidate and time.monotonic() - ready_candidate >= 0.75)
                    ):
                        with session.lock:
                            session.ready = True
                        if self.active_shell == sid:
                            self._write_port_file(ready=True)
                        self.broadcast({"type": "status", "shell": sid, "running": True, "ready": True})
        except Exception as exc:
            message = f"\r\n[MCU Flasher] Could not start {kind}: {exc}\r\n"
            session.append_history(message)
            self.broadcast({"type": "output", "shell": sid, "data": message})
        finally:
            current = False
            with session.lock:
                current = session.generation == generation
                owns_pty = not started or session.pty is pty
                if current:
                    session.running = False
                    session.pty = None
            try:
                if pty and owns_pty:
                    pty.close(force=True)
            except Exception:
                pass
            if directory:
                try:
                    directory.close()
                except OSError as exc:
                    self.broadcast({"type": "output", "shell": sid,
                                    "data": f"\r\n[MCU Flasher] {exc}\r\n"})
            if current:
                self.broadcast({"type": "status", "shell": sid, "running": False, "ready": False})
                # Kill/restart advance the generation first, so only a shell that
                # ended by itself after a successful start is reported.
                if started and self.running and sid in self.sessions and not session.stop_event.is_set():
                    self._record_exit(sid)

    def control(self, message: dict) -> dict:
        if not self.running:
            return {"success": False, "error": "The Project Terminal is closing."}
        action = str(message.get("action", "")).lower()
        shell_id = str(message.get("shell", message.get("session_id", self.active_shell)))
        kind = str(message.get("kind", "pwsh")).lower()
        title = str(message.get("title", ""))

        if action == "new":
            self.session_counter += 1
            new_id = shell_id if shell_id and shell_id not in self.sessions else f"{kind}_{self.session_counter}"
            new_title = title or kind
            session = ShellSession(self, new_id, kind, new_title)
            self.sessions[new_id] = session
            self.active_shell = new_id
            self.broadcast({"type": "create", "shell": new_id, "kind": kind})
            self._start_session(new_id)
            self.broadcast({"type": "activate", "shell": new_id})
            return {"success": True, "shell": new_id, "title": new_title}

        if action == "kill":
            if shell_id in self.sessions:
                self._stop_session(shell_id)
                del self.sessions[shell_id]
                self.broadcast({"type": "destroy", "shell": shell_id})
                if self.active_shell == shell_id:
                    if self.sessions:
                        next_id = next(iter(self.sessions.keys()))
                        self.active_shell = next_id
                        self.broadcast({"type": "activate", "shell": next_id})
                    else:
                        self.active_shell = None
                        self.broadcast({"type": "activate", "shell": None})
                return {"success": True, "active": self.active_shell}
            return {"success": False, "error": "Session not found"}

        if action == "clear":
            if shell_id in self.sessions:
                session = self.sessions[shell_id]
                with session.lock:
                    session.history.clear()
                    session.history_chars = 0
                # Never type a shell command into a running coding CLI.
                self.broadcast({"type": "clear", "shell": shell_id})
                return {"success": True}
            return {"success": False, "error": "Session not found"}

        if action == "theme":
            theme = message.get("theme")
            if isinstance(theme, dict):
                self.broadcast({"type": "theme", "theme": theme})
                return {"success": True}
            return {"success": False, "error": "Invalid terminal theme"}

        if action == "fit":
            self.broadcast({"type": "fit"})
            return {"success": True}

        if action == "font":
            try:
                size = max(6, min(48, int(message.get("size", 14))))
            except (ValueError, TypeError):
                return {"success": False, "error": "Invalid terminal font size"}
            self.broadcast({"type": "font", "size": size})
            return {"success": True}

        if action == "select":
            if shell_id in self.sessions:
                self.active_shell = shell_id
                self._start_session(shell_id)
                with self.sessions[shell_id].lock:
                    already_ready = self.sessions[shell_id].ready
                self._write_port_file(ready=already_ready)
                self.broadcast({"type": "activate", "shell": shell_id})
                return {"success": True, "shell": shell_id}
            if not shell_id or shell_id == "None":
                self.active_shell = None
                self.broadcast({"type": "activate", "shell": None})
                return {"success": True, "shell": None}
            return {"success": False, "error": "Unknown shell"}

        if action == "restart":
            if shell_id in self.sessions:
                self.active_shell = shell_id
                self._write_port_file(ready=False)
                self.broadcast({"type": "reset", "shell": shell_id})
                self._stop_session(shell_id)
                self._start_session(shell_id)
                self.broadcast({"type": "activate", "shell": shell_id})
                return {"success": True, "shell": shell_id}
            return {"success": False, "error": "Unknown shell"}

        return {"success": False, "error": "Unknown action"}

    async def websocket_handler(self, websocket):
        with self.clients_lock:
            self.clients.add(websocket)
        self._pending_output[websocket] = {}
        self._output_events[websocket] = asyncio.Event()
        try:
            for sid, session in list(self.sessions.items()):
                await self._send(websocket, {"type": "create", "shell": sid, "kind": session.kind})
            if self.active_shell:
                await self._send(websocket, {"type": "activate", "shell": self.active_shell})
            for sid, session in list(self.sessions.items()):
                history = session.history_text()
                if history:
                    await self._send(websocket, {"type": "snapshot", "shell": sid, "data": history})
            async for raw in websocket:
                try:
                    message = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(message, dict):
                    continue
                message_type = message.get("type")
                if message_type == "ack":
                    try:
                        count = max(0, min(4_000_000, int(message.get("chars", 0))))
                    except (TypeError, ValueError):
                        continue
                    counts = self._pending_output.get(websocket, {})
                    sid = str(message.get("shell", ""))
                    counts[sid] = max(0, counts.get(sid, 0) - count)
                    self._output_events[websocket].set()
                    continue
                if message_type == "client_ready":
                    if message.get("xterm") is False:
                        self._write_port_file(xterm=False)
                    else:
                        already_ready = False
                        if self.active_shell and self.active_shell in self.sessions:
                            with self.sessions[self.active_shell].lock:
                                already_ready = self.sessions[self.active_shell].ready
                        self._write_port_file(xterm=True, ready=already_ready if self.active_shell else True)
                    continue
                if message_type == "input":
                    kind = str(message.get("shell", self.active_shell))
                    session = self.sessions.get(kind)
                    if not session:
                        continue
                    clean_data = sanitize_terminal_input(message.get("data", ""))
                    if not clean_data:
                        continue
                    with session.lock:
                        pty = session.pty if session.running else None
                    if pty:
                        try:
                            from src.modules.ai_prompt_context import PromptInputTracker, assistant_process
                            tracker = getattr(session, "_prompt_tracker", None)
                            if tracker is None:
                                tracker = session._prompt_tracker = PromptInputTracker(
                                    self.target_dir, source="cli", slot=session.ai_slot)
                            active = getattr(session, "_assistant_input_active", False)
                            if "\r" in clean_data or "\n" in clean_data:
                                # The terminal names the agent it runs by its executable;
                                # each run of an agent is a session of its own.
                                tracker.follow(*assistant_process(getattr(pty, "pid", 0)))
                                active = session._assistant_input_active = tracker.agent is not None
                            tracker.feed(clean_data, active=active)
                        except Exception:
                            pass
                        try:
                            pty.write(clean_data)
                        except Exception:
                            pass
                    continue
                if message_type == "open_link":
                    _open_web_link(message.get("url", ""))
                    continue
                if message_type == "paste_request":
                    sid = str(message.get("shell", self.active_shell))
                    if sid in self.sessions:
                        text = await asyncio.get_running_loop().run_in_executor(None, _read_windows_clipboard)
                        if text:
                            await self._send(websocket, {"type": "paste", "shell": sid, "data": text})
                    continue
                if message_type == "resize":
                    try:
                        cols = max(10, min(1000, int(message.get("cols", 120))))
                        rows = max(2, min(500, int(message.get("rows", 30))))
                    except Exception:
                        cols, rows = 120, 30
                    session = self.sessions.get(str(message.get("shell", self.active_shell)))
                    if session:
                        with session.lock:
                            session.dimensions = (rows, cols)
                            pty = session.pty if session.running else None
                        if pty:
                            session.resizer.request(pty, rows, cols)
        except Exception:
            pass
        finally:
            with self.clients_lock:
                self.clients.discard(websocket)
            event = self._output_events.pop(websocket, None)
            if event:
                event.set()
            self._pending_output.pop(websocket, None)

    def run_http_server(self) -> None:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _write_json(self, payload: dict, status: int = 200):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = urlsplit(self.path).path
                if path in ("/", "/index.html"):
                    body = get_terminal_html().encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                assets = {
                    "/assets/xterm/xterm.css": (XTERM_ASSET_DIR / "xterm.css", "text/css; charset=utf-8"),
                    "/assets/xterm/xterm.js": (XTERM_ASSET_DIR / "xterm.js", "application/javascript; charset=utf-8"),
                    "/assets/xterm/xterm-addon-fit.js": (XTERM_ASSET_DIR / "xterm-addon-fit.js", "application/javascript; charset=utf-8"),
                    "/assets/xterm/xterm-addon-webgl.js": (XTERM_ASSET_DIR / "xterm-addon-webgl.js", "application/javascript; charset=utf-8"),
                    "/assets/xterm/xterm-addon-unicode11.js": (XTERM_ASSET_DIR / "xterm-addon-unicode11.js", "application/javascript; charset=utf-8"),
                    "/assets/editor/terminal_links.js": (TERMINAL_LINKS_SCRIPT, "application/javascript; charset=utf-8"),
                }
                asset = assets.get(path)
                if asset and asset[0].is_file():
                    body = asset[0].read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", asset[1])
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path == "/status":
                    self._write_json(owner.status())
                    return
                if path == "/events":
                    from urllib.parse import parse_qs
                    try:
                        after = int((parse_qs(urlsplit(self.path).query).get("after") or ["0"])[0])
                    except ValueError:
                        after = 0
                    self._write_json(owner.wait_for_exits(after))
                    return
                self._write_json({"success": False, "error": "Not found"}, 404)

            def do_POST(self):
                if urlsplit(self.path).path != "/control":
                    self._write_json({"success": False, "error": "Not found"}, 404)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    payload = json.loads(self.rfile.read(length) or b"{}")
                    self._write_json(owner.control(payload))
                except Exception as exc:
                    self._write_json({"success": False, "error": str(exc)}, 400)

            def log_message(self, format: str, *args) -> None:
                return

        try:
            self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
            self.http_ready.set()
            self.httpd.serve_forever(poll_interval=0.2)
        except Exception as exc:
            self.http_error = str(exc)
            self.http_ready.set()

    def status(self) -> dict:
        shells = {}
        for kind, session in self.sessions.items():
            with session.lock:
                shells[kind] = {"running": session.running, "ready": session.ready}
        return {"active": self.active_shell, "shells": shells}

    async def start_async(self) -> None:
        threading.Thread(target=self.run_http_server, name="MCUTerminalHTTP", daemon=True).start()
        self.http_ready.wait(timeout=5.0)
        if self.httpd is None:
            raise RuntimeError(self.http_error or "local terminal HTTP server failed")
        if websockets is None:
            raise RuntimeError("websockets is unavailable")
        self.loop = asyncio.get_running_loop()
        self._loop_thread = threading.get_ident()
        async with websockets.serve(self.websocket_handler, "127.0.0.1", self.port + 1, max_size=2**22,
                                    compression=None, ping_interval=None):  # it never leaves this computer
            self._write_port_file()
            await asyncio.Future()

    def stop(self) -> None:
        self.running = False
        with self._exit_condition:
            self._exit_condition.notify_all()
        sessions = tuple(self.sessions.values())
        for kind in tuple(self.sessions):
            self._stop_session(kind)
        deadline = time.monotonic() + 1.0
        for session in sessions:
            worker = session.thread
            if worker and worker is not threading.current_thread():
                worker.join(max(0.0, deadline - time.monotonic()))
        if self.httpd:
            try:
                self.httpd.shutdown()
            except Exception:
                pass
            try:
                # shutdown() stops serving but leaves the listening socket open.
                self.httpd.server_close()
            except Exception:
                pass



def _hide_console_for_conpty() -> None:
    if sys.platform != "win32":
        return
    try:
        from src.modules.windows_tool_session import prepare_conpty_console
        prepare_conpty_console()
    except (AttributeError, OSError):
        pass


def _apply_window_icon() -> None:
    # The main AI child uses the same icon helper. Keep this best-effort so
    # icon setup can never delay or break terminal startup.
    if sys.platform != "win32":
        return
    def _worker():
        try:
            icon_path = SCRIPT_DIR / "src" / "assets" / "mcu_icon.ico"
            if not icon_path.exists():
                icon_path = SCRIPT_DIR / "src" / "mcu_icon.ico"
            if not icon_path.exists():
                return
            user32 = ctypes.windll.user32
            hwnd = 0
            for _ in range(80):
                hwnd = user32.FindWindowW(None, WINDOW_TITLE)
                if hwnd:
                    break
                time.sleep(0.05)
            if not hwnd:
                return
            icon = user32.LoadImageW(None, str(icon_path), 1, 0, 0, 0x10)
            if icon:
                user32.SendMessageW(hwnd, 0x0080, 0, icon)
                user32.SendMessageW(hwnd, 0x0080, 1, icon)
        except Exception:
            pass

    threading.Thread(target=_worker, name="MCUTerminalIcon", daemon=True).start()


def run_standalone_project_terminal(target_directory: str, initial_cwd: str, port_file: str | None = None) -> None:
    from src.modules.windows_tool_session import stop_on_owner_close, take_tool_directory
    owner = take_tool_directory()
    if owner is None:
        _hide_console_for_conpty()
    target = os.path.abspath(target_directory or os.getcwd())
    port = _find_free_pair()
    server = ProjectTerminalServer(port, target, initial_cwd, port_file, owner=owner)
    stop_on_owner_close(owner, server.stop)

    def run_server():
        try:
            asyncio.run(server.start_async())
        except Exception as exc:
            print(f"Project Terminal could not start: {exc}", file=sys.stderr, flush=True)
            if server.port_file:
                try:
                    server.port_file.write_text(json.dumps({"error": str(exc)}), encoding="utf-8")
                except Exception:
                    pass

    threading.Thread(target=run_server, name="MCUTerminalServer", daemon=True).start()
    try:
        if not server.http_ready.wait(timeout=5.0) or server.httpd is None:
            raise RuntimeError(server.http_error or "The Project Terminal could not start its local server.")
        if webview is None:
            raise RuntimeError("The Project Terminal could not load WebView2 support.")
        for _ in range(100):
            if server.port_file is None or server.port_file.exists():
                break
            time.sleep(0.05)

        _apply_window_icon()
        terminal_theme = _resolve_terminal_theme()
        window = webview.create_window(
            title=WINDOW_TITLE,
            url=f"http://127.0.0.1:{port}",
            width=900,
            height=520,
            min_size=(320, 180),
            hidden=True,
            focus=False,
            background_color=terminal_theme["bg"],
        )
        from main.core.dropped_paths import accept_dropped_files
        window.events.loaded += lambda: accept_dropped_files(window)  # Dropped files are typed in as paths.
        webview.start(gui="edgechromium" if sys.platform == "win32" else None, debug=False)
    finally:
        server.stop()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--launch-terminal", dest="target_directory")
    parser.add_argument("--initial-cwd", default=os.getcwd())
    parser.add_argument("--port-file")
    args = parser.parse_args()
    if args.target_directory:
        run_standalone_project_terminal(args.target_directory, args.initial_cwd, args.port_file)


if __name__ == "__main__":
    main()
