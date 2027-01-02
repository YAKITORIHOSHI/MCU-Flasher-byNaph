"""
MCU Flash GUI — Dedicated AI Assistant Controller (pywebview + xterm.js + pywinpty Engine)

Renders the chosen assistant (OpenCode unless --agent names another) inside a native desktop Python window using pywebview (Microsoft Edge WebView2)
and xterm.js connected to a ConPTY (pywinpty) backend. Identical to Monaco Editor architecture.
"""

import os
import re
import sys
import json
import time
import queue
import socket
import asyncio
import ctypes
import threading
import subprocess
from pathlib import Path
import urllib.request
from http.server import HTTPServer, SimpleHTTPRequestHandler

# Add src/modules to sys.path
_modules_dir = Path(__file__).resolve().parent
if str(_modules_dir) not in sys.path:
    sys.path.insert(0, str(_modules_dir))

# Strict enforcement: NEVER run with system/desktop Python
from private_python_guard import enforce_private_python
enforce_private_python(prefer_pythonw=True)

# Suppress OpenCode automatic update checks and prompts inside supervisor PTY session
os.environ["OPENCODE_DISABLE_AUTOUPDATE"] = "1"

# Set AppUserModelID so taskbar groups windows under custom app icon
if sys.platform == "win32":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("naph.mcuflasher.gui.v3")
    except Exception:
        pass


def _configure_windows_dpi_awareness():
    """Enable DPI awareness before any window is created.

    Must mirror the main GUI's awareness level: the main app is
    per-monitor-DPI aware, so a virtualized AI subprocess would disagree
    with it on pixel coordinates after the window is reparented into the
    Tk frame (causing a dead strip at the bottom of the embedded view).
    """
    if sys.platform != "win32":
        return
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


_configure_windows_dpi_awareness()


def _ensure_opencode_config() -> None:
    """Ensure OpenCode user configuration explicitly disables auto-updates.
    Managed OpenCode configuration sets autoupdate to false:
    'autoupdate': False / "autoupdate": false
    Prevents OpenCode from querying npm or prompting inside the embedded terminal.
    """
    try:
        cfg_file = Path.home() / ".config" / "opencode" / "config.json"
        cfg_data = {}
        if cfg_file.is_file():
            # JSONC comments or a file mid-write raise here: never replace the user's settings.
            cfg_data = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
        if isinstance(cfg_data, dict) and cfg_data.get("autoupdate") is not False:
            cfg_data["autoupdate"] = False
            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            cfg_file.write_text(json.dumps(cfg_data, indent=2), encoding="utf-8")
    except Exception:
        pass


_ensure_opencode_config()

def check_internet_connection(timeout: float = 2.0) -> bool:
    """Robust, fast multi-layer check for active internet connection.

    Uses concurrent probing over port 443 (HTTPS) and HTTP captive-portal probes
    (which respect system/user proxies), with Windows WinINet fallback. Never
    relies on TCP port 53, which is routinely blocked by firewalls and ISPs.
    """
    success = threading.Event()

    def _test_tcp(host: str, port: int) -> None:
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
            sock.close()
            success.set()
        except Exception:
            pass

    def _test_http(url: str) -> None:
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status in (200, 204, 301, 302):
                    success.set()
        except Exception:
            pass

    # Port 443 (HTTPS) Anycast IPs: globally routed, fast, no DNS lookup needed
    targets_tcp = [
        ("1.1.1.1", 443),
        ("8.8.8.8", 443),
        ("1.0.0.1", 443),
        ("9.9.9.9", 443),
    ]
    # HTTP/HTTPS captive-portal probes (urllib respects system proxy and VPN configurations)
    urls = [
        "http://www.msftconnecttest.com/connecttest.txt",
        "http://clients3.google.com/generate_204",
        "https://cloudflare.com",
    ]
    # Hostname probes over 443 in case IP literals are filtered
    host_targets = [
        ("cloudflare.com", 443),
        ("github.com", 443),
    ]

    threads = []
    for host, port in targets_tcp:
        t = threading.Thread(target=_test_tcp, args=(host, port), daemon=True)
        t.start()
        threads.append(t)

    for url in urls:
        t = threading.Thread(target=_test_http, args=(url,), daemon=True)
        t.start()
        threads.append(t)

    for host, port in host_targets:
        t = threading.Thread(target=_test_tcp, args=(host, port), daemon=True)
        t.start()
        threads.append(t)

    success.wait(timeout=timeout)
    if success.is_set():
        return True

    # Secondary check: Windows Network Location Awareness via WinINet
    if sys.platform == "win32":
        try:
            import ctypes.wintypes
            flags = ctypes.wintypes.DWORD()
            if ctypes.windll.wininet.InternetGetConnectedState(ctypes.byref(flags), 0):
                return True
        except Exception:
            pass

    return False


# Ensure workspace 'env' site-packages is on sys.path
SCRIPT_DIR = Path(__file__).resolve().parent.parent.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
AI_STARTUP_PATCH_VERSION = "v22-readiness-no-fallback"
ENV_DIR = SCRIPT_DIR / "env"
ENV_SITE_PACKAGES = ENV_DIR / "Lib" / "site-packages"
if sys.platform == "win32" and ENV_SITE_PACKAGES.exists() and str(ENV_SITE_PACKAGES) not in sys.path:
    sys.path.insert(0, str(ENV_SITE_PACKAGES))

try:
    # pyrefly: ignore [missing-import]
    from winpty import PtyProcess
except ImportError:
    PtyProcess = None

try:
    # pyrefly: ignore [missing-import]
    import websockets
except ImportError:
    websockets = None

try:
    # pyrefly: ignore [missing-import]
    import webview
except ImportError:
    webview = None


def find_opencode_cli() -> str | None:
    """Find opencode CLI executable on system PATH, active processes, or standard npm locations."""
    from opencode_npm import find_cli
    return find_cli()


def is_opencode_installed() -> bool:
    """Return True if opencode CLI is installed on this PC."""
    return find_opencode_cli() is not None


# Global references for active OpenCode AI session tracking
active_ai_proc = None


def _resolve_ai_theme(look=None) -> dict:
    """The page's colors: the workspace's look, or the saved theme for a terminal of its own."""
    from main.core.theme import _palette_key, get_theme_mode

    if look is not None:
        colors = look["colors"]
        return {"mode": look["mode"], "bg": look["surface"]["fallback"], "fg": colors["foreground"],
                "cursor": colors["cursor"], "selection": colors["selectionBackground"]}
    theme = _palette_key(get_theme_mode())
    if theme == "light":
        return {
            "mode": theme,
            "bg": "#f8f9fa",
            "fg": "#24292f",
            "cursor": "#0969da",
            "selection": "#d0d7de"
        }
    if theme == "solarized_dark":
        return {
            "mode": theme,
            "bg": "#002b36",
            "fg": "#ffffff",
            "cursor": "#39c5bb",
            "selection": "#073642"
        }
    return {
        "mode": theme,
        "bg": "#0c0d10",
        "fg": "#cccccc",
        "cursor": "#ffffff",
        "selection": "#264f78"
    }


# HTML Page containing xterm.js with native fallback terminal renderer
STARTUP_COVER = """
    <div id="startup-cover">
        <div id="startup-card">
            <span id="startup-mark" aria-hidden="true">__LOADER_MARK__</span>
            <div id="startup-title">Starting __AGENT_NAME__</div>
            <svg id="startup-trace" viewBox="0 0 132 16" role="img" aria-label="Startup progress, step 3 of 3">
                <path d="M6 8h24l4-4h4l4 4h48l4-4h4l4 4h24" fill="none"
                      stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
                <g fill="currentColor" stroke="currentColor">
                    <circle cx="6" cy="8" r="3.5" /><circle cx="66" cy="8" r="3.5" /><circle cx="126" cy="8" r="3.5" />
                </g>
            </svg>
            <div id="startup-status" role="status">Loading your workspace…</div>
            <div id="startup-hint" hidden>__AGENT_NAME__ is taking longer than usual. Its first run in a project can take a minute.</div>
            <button id="startup-reveal" type="button" hidden>Show startup output</button>
        </div>
    </div>
"""


HTML_CONTENT_TEMPLATE = r"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>AI Assistant</title>
    <style>
        html, body {
            margin: 0; padding: 0; width: 100% !important; height: 100% !important;
            background-color: __THEME_BG__ !important; color: __THEME_FG__;
            font-family: 'Consolas', 'Courier New', monospace; font-size: 14px;
            overflow: hidden;
            box-sizing: border-box;
        }
        #terminal-container {
            width: 100% !important; height: 100% !important;
            background-color: __THEME_BG__;
            margin: 0; padding: 0;
            box-sizing: border-box;
        }
        @font-face {
            font-family: Montserrat;
            src: url('/assistant-loader-font.ttf') format('truetype');
            font-weight: 100 900;
            font-display: swap;
        }
        /* A standalone browser has no workspace to cover the terminal. */
        #startup-cover {
            position: fixed; left: 0; top: 0; right: 0; bottom: 0; z-index: 10; box-sizing: border-box;
            display: flex; padding: 16px; text-align: center; overflow: auto;
            background: __LOADER_BASE__;
            background-image: linear-gradient(__LOADER_TINT__, __LOADER_TINT__),
                              url('/glass/__LOADER_MODE__-frosted.png');
            background-size: cover;
            background-position: center;
            color: __LOADER_TEXT__;
            border: 1px solid __LOADER_RIM__; border-radius: 10px;
            box-shadow: 0 0 0 10px __THEME_BG__;
            font-family: 'Montserrat', 'Segoe UI', sans-serif;
        }
        #startup-card {
            box-sizing: border-box; width: min(460px, 100%); margin: auto;
            display: grid; justify-items: center; gap: 8px; overflow-wrap: anywhere;
        }
        #startup-cover[hidden], #startup-reveal[hidden], #startup-hint[hidden] { display: none; }
        #startup-mark, #startup-trace { color: __LOADER_ACCENT__; }
        #startup-mark svg { display: block; width: 36px; height: 36px; }
        #startup-trace { width: min(132px, 100%); height: 16px; }
        #startup-title { font-size: 15px; font-weight: 700; }
        #startup-status, #startup-hint { color: __LOADER_DIM__; font-size: 12px; }
        #startup-hint { font-size: 11px; }
        #startup-reveal {
            padding: 5px 12px; border-radius: 6px; cursor: pointer; font: inherit; font-size: 12px;
            color: inherit; background: __LOADER_TINT__; border: 1px solid __LOADER_RIM__;
        }
        #startup-reveal:focus-visible { outline: 2px solid __LOADER_ACCENT__; }
        @media (max-width: 299px) { #startup-cover { padding-inline: 8px; } }
        @media (max-height: 189px) { #startup-mark { display: none; } }
        @media (max-height: 149px) { #startup-cover { padding-block: 6px; } }
        @media (max-height: 109px) { #startup-trace { display: none; } }
        #fallback-container {
            display: none; width: 100% !important; height: 100% !important; box-sizing: border-box;
            padding: 12px; flex-direction: column; background: __THEME_BG__; color: #00ff66;
        }
        #fallback-output {
            flex: 1; overflow-y: auto; white-space: pre-wrap; word-break: break-all;
            background: __THEME_BG__; color: __THEME_FG__; font-family: inherit; font-size: 13px;
        }
        #fallback-input-row { display: flex; align-items: center; background: #16181f; padding: 6px; border-top: 1px solid #252830; }
        #fallback-prompt { color: #00d2ff; font-weight: bold; margin-right: 8px; }
        #fallback-input {
            flex: 1; background: transparent; border: none; outline: none;
            color: #ffffff; font-family: inherit; font-size: 14px;
        }
        .xterm {
            padding: 2px 4px !important;
            height: 100% !important;
            box-sizing: border-box;
        }
        .xterm-viewport, .xterm-screen {
            background-color: __THEME_BG__ !important;
        }
        #terminal-container .xterm-viewport {
            overflow-y: auto !important;
            scrollbar-width: none;
        }
        #terminal-container .xterm-viewport::-webkit-scrollbar {
            display: none;
            width: 0;
            height: 0;
        }
        /* In a workspace the page paints its own copy of the window's glass, then a smoked well for the text. */
        :root { --scene-width: 100vw; --scene-height: 62.5vw; --scene-x: 0px; --scene-y: 0px; }
        html.glass {
            background: linear-gradient(var(--sheet), var(--sheet)),
                var(--frost) var(--scene-x) var(--scene-y) / var(--scene-width) var(--scene-height) no-repeat,
                var(--fallback) !important;
        }
        .glass body, .glass #terminal-container .xterm-viewport, .glass #terminal-container .xterm-screen {
            background: transparent !important;
        }
        /* At 125% and 150% the page comes out a little wider than its window, and would lose its right and bottom edge. */
        .glass #terminal-container {
            background: var(--reading); border: 1px solid var(--reading-rim); border-radius: 10px;
            width: min(100%, var(--host-width, 100%)) !important; height: min(100%, var(--host-height, 100%)) !important;
        }
        .glass #terminal-container .xterm { padding: 8px !important; }
    </style>
    <link rel="stylesheet" href="/xterm/xterm.css" />
    <script src="/xterm/xterm.js" onerror="window.xtermErr=true"></script>
    <script src="/xterm/xterm-addon-fit.js" onerror="window.xtermErr=true"></script>
    <script src="/xterm/xterm-addon-webgl.js"></script>
    <script src="/xterm/xterm-addon-unicode11.js"></script>
    <script src="/assistant_readiness.js"></script>
    <script src="/terminal_links.js"></script>
</head>
<body>
    __STANDALONE_COVER__
    <div id="terminal-container" aria-label="Interactive AI Assistant terminal"></div>
    <div id="fallback-container">
        <div id="fallback-output">MCU Flash GUI — __AGENT_NAME__ AI Terminal\n---------------------------------------\nConnecting to PTY Session...\n</div>
        <div id="fallback-input-row">
            <span id="fallback-prompt">&gt;</span>
            <input type="text" id="fallback-input" placeholder="Type command here and press Enter..." />
        </div>
    </div>
    <script>
        let term = null;
        let fitAddon = null;
        // Files dropped on the window arrive as their paths (pywebview's DOM events give them).
        window.mcuDropText = text => { if (term) { term.paste(text); term.focus(); } };
        const container = document.getElementById('terminal-container');
        const fallbackContainer = document.getElementById('fallback-container');
        const fallbackOutput = document.getElementById('fallback-output');
        const fallbackInput = document.getElementById('fallback-input');
        let fallbackPointerHeld = false;
        fallbackOutput.addEventListener('pointerdown', () => { fallbackPointerHeld = true; });
        const releaseFallbackPointer = () => { fallbackPointerHeld = false; };
        window.addEventListener('pointerup', releaseFallbackPointer, true);
        window.addEventListener('pointercancel', releaseFallbackPointer, true);
        window.addEventListener('blur', releaseFallbackPointer);

        function appendFallbackOutput(data) {
            const top = fallbackOutput.scrollTop;
            const following = !fallbackPointerHeld &&
                fallbackOutput.scrollHeight - fallbackOutput.clientHeight - top <= 1;
            // New text nodes retain any selection in older output.
            fallbackOutput.appendChild(document.createTextNode(stripAnsi(data)));
            fallbackOutput.scrollTop = following ? fallbackOutput.scrollHeight : top;
        }

        function enableFallback() {
            container.style.display = 'none';
            fallbackContainer.style.display = 'flex';
            if (document.hasFocus()) fallbackInput.focus();
        }

        // The workspace's look: its colors, glass and place in the window. It changes while the assistant runs.
        const startLook = __LOOK__;
        function showLook({colors, surface, backdrop}) {
            const style = document.documentElement.style;
            document.documentElement.classList.add('glass');
            style.setProperty('--frost', `url('${surface.frost}')`);
            for (const [name, value] of [['--fallback', surface.fallback], ['--sheet', surface.sheet],
                                         ['--reading', surface.reading], ['--reading-rim', surface.readingRim]])
                style.setProperty(name, value);
            for (const [name, value] of [['--scene-width', backdrop.width], ['--scene-height', backdrop.height],
                                         ['--scene-x', backdrop.x], ['--scene-y', backdrop.y],
                                         ['--host-width', backdrop.hostWidth], ['--host-height', backdrop.hostHeight]])
                if (Number.isFinite(value)) style.setProperty(name, value + 'px');
            // Moving a divider sends the same colors again. Only new ones redraw the text, and reach the assistant.
            const wanted = JSON.stringify(colors);
            if (!term || showLook.colors === wanted) return;
            showLook.colors = wanted;
            term.options.theme = colors;
            term.mcuReadable?.();
        }

        if (window.xtermErr || typeof Terminal === 'undefined' || typeof FitAddon === 'undefined') {
            enableFallback();
        } else {
            try {
                term = new Terminal({
                    cursorBlink: true,
                    cursorStyle: 'block',
                    fontSize: __FONT_SIZE__,
                    fontFamily: 'Consolas, "Courier New", monospace',
                    scrollback: __SCROLLBACK__,
                    minimumContrastRatio: 4.5,
                    allowProposedApi: true,
                    allowTransparency: Boolean(startLook),
                    scrollbar: { showScrollbar: false },
                    // pywinpty runs the bundled ConPTY (conpty.dll): VS Code's settings for it.
                    windowsPty: __WINDOWS_PTY__,
                    reflowCursorLine: true,
                    theme: {
                        background: '__THEME_BG__',
                        foreground: '__THEME_FG__',
                        cursor: '__THEME_CURSOR__',
                        selectionBackground: '__THEME_SELECTION__'
                    }
                });
                fitAddon = new FitAddon.FitAddon();
                term.loadAddon(fitAddon);
                term.open(container);
                if (startLook) showLook(startLook);
                window.mcuTerminalEngine?.(term);
                window.mcuFollowLook?.(term);
            } catch (e) {
                console.warn('xterm.js failed to initialize, enabling fallback:', e);
                term = null;
                fitAddon = null;
                enableFallback();
            }
        }

        const startupCover = document.getElementById('startup-cover');
        const startupStatus = document.getElementById('startup-status');
        const startupHint = document.getElementById('startup-hint');
        const startupReveal = document.getElementById('startup-reveal');
        const START_SLOW_MS = 15000;
        const inline = '__AGENT_INLINE__' === 'true';
        let startupTimer = null;
        let readiness = null;
        let parsedOutput = false;
        let settledReason = null;
        let generation = 0;
        let frameShown = false;

        function coverStartup(status) {
            frameShown = false;
            if (!startupCover) return;
            startupStatus.textContent = status;
            startupHint.hidden = startupReveal.hidden = true;
            startupCover.hidden = false;
            clearTimeout(startupTimer);
            startupTimer = setTimeout(() => { startupHint.hidden = startupReveal.hidden = false; }, START_SLOW_MS);
        }

        function showTerminal() {
            frameShown = true;
            if (!startupCover) return;
            clearTimeout(startupTimer);
            startupCover.hidden = true;
        }

        if (term && window.AssistantReadiness) {
            readiness = AssistantReadiness.create(term, reason => {
                settledReason = reason;
                term.refresh(0, term.rows - 1);
            }, undefined, {inline});
            if (startupStatus) coverStartup(startupStatus.textContent);
            startupReveal?.addEventListener('click', () => {
                showTerminal();
                term.focus();
            });
            term.onRender(() => {
                if (!parsedOutput || document.hidden) return;
                if (settledReason && AssistantReadiness.paintedCells(term)) {
                    const reason = settledReason;
                    settledReason = null;
                    showTerminal();
                    send({ type: 'interface_ready', reason, generation });
                } else if (!frameShown && AssistantReadiness.hasStartupFrame(term, inline)) {
                    showTerminal();
                    if (!startupCover) send({ type: 'startup_painted', generation });
                }
            });
            document.addEventListener('visibilitychange', () => {
                if (!document.hidden) term.refresh(0, term.rows - 1);
            });
        } else {
            // Without a parsed screen nothing can tell when the interface has painted.
            showTerminal();
        }

        const wsPort = parseInt(window.location.port || "80") + 1;
        const wsUrl = `ws://${window.location.hostname}:${wsPort}/ws`;
        const socket = new WebSocket(wsUrl);
        socket.binaryType = 'arraybuffer';
        let startRequested = false;
        let started = false;
        let expectedViewport = null;
        let viewportWaitElapsed = false;
        let lastSize = '';
        let fitPending = false;

        function send(message) {
            if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
        }

        socket.onopen = () => send({ type: 'page_ready' });

        function fitTerminal() {
            if (!fitAddon || container.offsetWidth < 50 || container.offsetHeight < 50) return false;
            fitAddon.fit();
            return true;
        }

        function setFontSize(size) {
            if (!Number.isInteger(size) || size < 6 || size > 96) return;
            if (term && term.options.fontSize !== size) {
                term.options.fontSize = size;
                scheduleFit();
            } else if (!term) {
                fallbackContainer.style.fontSize = `${size}px`;
            }
        }

        function startTerminal() {
            if (started || socket.readyState !== WebSocket.OPEN) return;
            if (term && (!fitAddon.proposeDimensions() || !fitTerminal())) return;
            const cols = term?.cols || 120;
            const rows = term?.rows || 30;
            lastSize = `${cols}x${rows}`;
            started = true;
            send({ type: 'client_ready', readiness: Boolean(readiness), ack: true, cols, rows });
        }

        function startWhenViewportFits() {
            if (!startRequested || started) return;
            const [width, height] = expectedViewport;
            const scale = window.devicePixelRatio || 1;
            if (!term || !width || !height || viewportWaitElapsed ||
                (Math.abs(innerWidth * scale - width) <= 3 && Math.abs(innerHeight * scale - height) <= 3)) {
                startTerminal();
            }
        }

        function stripAnsi(str) {
            return str.replace(/\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])/g, '');
        }

        socket.onmessage = (event) => {
            if (!startRequested) {
                const command = JSON.parse(event.data);
                if (command.type !== 'start') return;
                expectedViewport = command.viewport;
                startRequested = true;
                setFontSize(command.fontSize);
                // Fit after WebView2 receives the native resize. Hidden panes and
                // mixed-DPI transitions can delay it or report a different scale.
                requestAnimationFrame(startWhenViewportFits);
                setTimeout(() => {
                    viewportWaitElapsed = true;
                    startWhenViewportFits();
                }, 400);
                return;
            }
            if (event.data instanceof ArrayBuffer) {
                const command = JSON.parse(new TextDecoder().decode(event.data));
                if (command.type === 'font') setFontSize(command.size);
                if (command.type === 'look') { showLook(command); scheduleFit(); }
                return;
            }
            if (term) {
                term.write(event.data, () => {
                    parsedOutput = true;
                    readiness?.observe();
                    send({ type: 'ack', chars: event.data.length });
                });
            } else {
                appendFallbackOutput(event.data);
                send({ type: 'ack', chars: event.data.length });
            }
        };

        socket.onclose = () => {
            showTerminal();
            const msg = '\r\n[Terminal session closed]\r\n';
            if (term) term.write(msg);
            else appendFallbackOutput(msg);
        };

        if (term) {
            term.onData(data => { if (started) send({ type: 'input', data }); });
            window.mcuEnhanceTerminal?.(term, {
                ctrlVPastes: true,
                openLink: url => send({ type: 'open_link', url }),
            });
        }

        fallbackInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                const val = fallbackInput.value + '\r\n';
                if (started) send({ type: 'input', data: val });
                fallbackInput.value = '';
            }
        });

        let fitTimer = 0;
        function scheduleFit() {
            if (!term) return;
            if (!started) {
                if (fitPending) return;
                fitPending = true;
                requestAnimationFrame(() => { fitPending = false; startWhenViewportFits(); });
                return;
            }
            // A drag resizes the page every frame. Refitting (and resizing the agent's terminal) each
            // time makes it repaint its whole screen per frame, which blinks and lags: fit once it rests.
            clearTimeout(fitTimer);
            fitTimer = setTimeout(() => {
                if (!fitTerminal()) return;
                const size = `${term.cols}x${term.rows}`;
                if (size === lastSize) return;
                lastSize = size;
                send({ type: 'resize', cols: term.cols, rows: term.rows });
            }, 100);
        }

        window.addEventListener('resize', scheduleFit);
        if (typeof ResizeObserver !== 'undefined') {
            new ResizeObserver(scheduleFit).observe(container);
        }
    </script>
</body>
</html>
"""


def get_ai_html(agent_name: str = "OpenCode", inline: bool = False, *, embedded: bool = False, look=None) -> str:
    from main.core.terminal_frames import xterm_windows_pty
    from main.core.theme import get_palette
    from main.qt.theme import css_color, glass_tokens
    from src.modules.runtime_resources import performance_profile
    from src.modules.svg_icons import svg_source

    theme = _resolve_ai_theme(look)
    mode = theme["mode"]
    palette, glass = get_palette(mode), glass_tokens(mode)
    values = {
        "__STANDALONE_COVER__": "" if embedded else STARTUP_COVER,
        "__AGENT_NAME__": agent_name,
        "__LOOK__": json.dumps(look),
        "__AGENT_INLINE__": "true" if inline else "false",
        "__THEME_BG__": theme["bg"],
        "__THEME_FG__": theme["fg"],
        "__THEME_CURSOR__": theme["cursor"],
        "__THEME_SELECTION__": theme["selection"],
        "__SCROLLBACK__": str(performance_profile().terminal_scrollback),
        "__FONT_SIZE__": str(_assistant_font_size()),
        "__WINDOWS_PTY__": xterm_windows_pty(),
        "__LOADER_MODE__": mode,
        "__LOADER_BASE__": palette["BG_DARKEST"],
        "__LOADER_TEXT__": palette["TEXT"],
        "__LOADER_DIM__": palette["TEXT_DIM"],
        "__LOADER_ACCENT__": palette["CYAN"],
        "__LOADER_TINT__": css_color(glass["reading"]),
        "__LOADER_RIM__": css_color(glass["reading_rim"]),
        "__LOADER_MARK__": svg_source("ai"),
    }
    page = HTML_CONTENT_TEMPLATE
    for token, value in values.items():
        page = page.replace(token, value)
    return page


def _assistant_font_size() -> int:
    """The page's text size: Settings › AI Assistant › Assistant text size, read at start."""
    from main.core.config import ai_assistant_font_size, get_ai_assistant_scale

    return ai_assistant_font_size(get_ai_assistant_scale())


_CODEX_FAILED = "__MCU_FLASHER_CODEX_FAILED__"
# For what only a frozen computer can miss. A first start from a cold disk passes any shorter limit.
_STEP_SECONDS = 60


class TerminalServer:
    def __init__(self, port=8765, target_dir=None, command=None, agent=None, *, owner=None, codex_no_daemon=False):
        self.port = port
        self.target_dir = target_dir or os.getcwd()
        # The chosen assistant (main.core.ai_agents.Agent); None is the built-in OpenCode.
        self.agent = agent
        self.agent_name = agent.name if agent is not None else "OpenCode"
        self.command = command or find_opencode_cli() or "opencode"
        self.owner = owner
        self.look = self._requested_look()
        self.codex_no_daemon = bool(agent and agent.id == "codex" and codex_no_daemon)
        self.directory = None
        self.pty = None
        self.loop = None
        self.httpd = None
        self.http_ready = threading.Event()
        self.ready = threading.Event()
        self.error = ""
        self.is_running = True
        self._browser_connected = False
        self._pty_lock = threading.RLock()
        self._restart_count = 0
        os.environ["OPENCODE_DISABLE_AUTOUPDATE"] = "1"
        self._options = ()  # what this session adds to the agent's own arguments
        self._preparing = None

    def prepare(self):
        """Make OpenCode's own files ready beside the page, which takes its own time to load. The terminal waits for both."""
        self._preparing = threading.Thread(target=self._prepare_opencode, name="MCU_PrepareOpenCode", daemon=True)
        self._preparing.start()

    def _prepare_opencode(self):
        try:
            if "_ensure_opencode_config" in globals():
                _ensure_opencode_config()
            from src.modules.opencode_repair import forget_dead_server, set_aside_unusable_databases
            for moved in set_aside_unusable_databases():  # OpenCode would stop on it at once.
                print(f"[AI] OpenCode's session database could not be opened; it was set aside as {moved}.", flush=True)
            forget_dead_server()
            if self.agent is None or self.agent.id == "opencode":
                from src.modules.opencode_npm import prepare_plugin_packages, private_server
                self._options = private_server(self.command)
                prepare_plugin_packages(self.command)
        except Exception as exc:
            print(f"[AI] OpenCode starts as it is: {exc}", flush=True)

    def _supervised_opencode_command(self):
        """Start the CLI in the CMD supervisor's project directory.

        A normal exit, or any after /exit, ends the terminal, and the workspace offers its
        assistants again, or starts this one again after it updated itself. Stop after three consecutive failures. The Codex-specific watch
        handles its own retry.
        """
        arguments = self.agent.arguments if self.agent is not None else ()
        invocation = " ".join(('"%MCU_ASSISTANT_EXE%"', *arguments, *self._options))
        if self.codex_no_daemon:
            invocation += " --no-daemon"
        invocation += ' & (if exist "%MCU_ASSISTANT_LEFT%" exit 0)'
        if self.owner is not None and self.agent is not None and self.agent.id == "codex":
            after_failure = " & exit /b 1" if self.codex_no_daemon else ""
            session = (f"{invocation} & "
                       f"(if errorlevel 1 (echo {_CODEX_FAILED}{after_failure}) else if errorlevel 0 exit 0) & "
                       "timeout /t 1 /nobreak >nul")
        else:
            session = (
                f'{invocation} & '
                # cmd.exe counts what follows an if on the same line as part of it, so the whole if stands in brackets.
                f'(if errorlevel 1 ( {invocation} & '
                f'if errorlevel 1 ( {invocation} & '
                'if errorlevel 1 (echo [MCU Flasher] The assistant failed to start. & exit 1) ) )) '
                '& (if errorlevel 0 (exit 0) else exit 1)'  # Windows gives a crash a negative number.
            )
        return (
            'cls && '
            # The @ stops cmd.exe echoing this supervisor line before each session.
            # Enter is one carriage return. A line feed after it would stay in the console's input,
            # and the assistant would find it there as the first line of its prompt.
            f'for /L %i in (0,0,1) do @( {session} )\r'
        )

    def _write_view_state(self, phase, reason=""):
        if self.owner is not None:
            # The reader retries missing or partial JSON. Updating the file in
            # place avoids a Windows sharing conflict with a concurrent read.
            (self.owner / "view.json").write_text(
                json.dumps({"phase": phase, "reason": reason}), encoding="utf-8")

    def _requested_font_size(self):
        if self.owner is not None:
            try:
                size = int((self.owner / "font-size").read_text(encoding="ascii"))
                if 6 <= size <= 96:
                    return size
            except (OSError, ValueError):
                pass  # A write in progress is retried on the next poll.
        return None

    def _requested_look(self):
        """The look that the workspace wrote for this terminal (AIPanel._publish_look), or None."""
        if self.owner is not None:
            try:
                look = json.loads((self.owner / "look.json").read_text(encoding="utf-8"))
                if isinstance(look, dict) and {"mode", "colors", "surface", "backdrop"} <= look.keys():
                    return look
            except (OSError, ValueError):
                pass  # The workspace is writing it. The next poll reads it.
        return None

    async def _watch_look(self, websocket):
        sent, written = self.look, None
        while self.is_running:
            try:
                changed = (self.owner / "look.json").stat().st_mtime_ns
            except OSError:
                changed = written
            if changed != written and (wanted := self._requested_look()) is not None:
                if wanted != sent:
                    await websocket.send(json.dumps({"type": "look", **wanted}).encode("utf-8"))
                sent, written = wanted, changed
            await asyncio.sleep(.1)

    async def _watch_font_size(self, websocket, current):
        while self.is_running:
            await asyncio.sleep(.25)
            size = self._requested_font_size()
            if size is not None and size != current:
                # Binary frames carry controls. Text frames remain raw terminal output.
                await websocket.send(json.dumps({"type": "font", "size": size}).encode("ascii"))
                current = size

    async def _start_browser(self, websocket, messages):
        page = json.loads(await asyncio.wait_for(anext(messages), timeout=_STEP_SECONDS))
        font_size = self._requested_font_size()
        if page.get("type") == "page_ready":
            viewport = [0, 0]
            if self.owner is not None:
                self._write_view_state("page")
                embedded = self.owner / "embedded"
                # However long that takes: a pane that is hidden or folded away has no size to give yet.
                # The workspace gives up on a view that it cannot show, and ends this program.
                while True:
                    if not self.is_running:
                        raise RuntimeError("The workspace did not attach the Assistant's terminal view.")
                    try:
                        viewport = json.loads(embedded.read_text(encoding="utf-8"))
                        if (isinstance(viewport, list) and len(viewport) == 2
                                and all(type(size) is int and size > 1 for size in viewport)):
                            break
                    except (OSError, ValueError):
                        pass
                    await asyncio.sleep(.025)
            # Settings can be saved while the native view is attaching.
            font_size = self._requested_font_size()
            start = {"type": "start", "viewport": viewport}
            if font_size is not None:
                start["fontSize"] = font_size
            await websocket.send(json.dumps(start))
            page = json.loads(await anext(messages))  # Once its text fits, which a hidden page can put off.
        elif self.owner is not None:
            raise RuntimeError("The Assistant's terminal page could not prepare its view.")
        if page.get("type") != "client_ready":
            raise RuntimeError("The Assistant's terminal page did not report its size.")
        return page, font_size

    @staticmethod
    def _dimensions(message):
        try:
            return (max(2, min(500, int(message.get("rows", 30)))),
                    max(10, min(1000, int(message.get("cols", 120)))))
        except (TypeError, ValueError, OverflowError):
            return 30, 120

    async def ws_handler(self, websocket):
        target_dir = os.path.abspath(self.target_dir)
        from src.modules.ai_prompt_context import new_slot
        ai_slot = new_slot()
        with self._pty_lock:
            if not self.is_running or self._browser_connected:
                return
            self._browser_connected = True
        messages = aiter(websocket)
        from main.core.ai_agents import codex_daemon_start_failed
        try:
            page, font_size = await self._start_browser(websocket, messages)
        except Exception as exc:
            if self.is_running:
                self.publish_error(f"{self.agent_name} could not connect its terminal view: {exc}")
                self.stop()
            return
        while self._preparing is not None and self._preparing.is_alive():
            await asyncio.sleep(.02)
        with self._pty_lock:
            if not self.is_running:
                return
            try:
                if PtyProcess is None:
                    raise RuntimeError("Windows pseudoconsole support is unavailable. Run Bootstrap repair.")
                from main.core.ai_agents import agent_environment, without_removed
                from main.platforms.windows_terminal import CmdNetworkDrive, CmdProjectDirectory
                if any(char in self.command for char in ('"', '\r', '\n', '\0')):
                    raise ValueError("Invalid Windows assistant executable path.")
                agent_id = self.agent.id if self.agent is not None else "opencode"
                environment = without_removed({**os.environ, **agent_environment(agent_id)})
                npm = Path(environment["APPDATA"]) / "npm" if environment.get("APPDATA") else None
                if npm is not None:
                    environment["PATH"] = str(npm) + os.pathsep + environment.get("PATH", "")
                environment.update(MCU_ASSISTANT_EXE=self.command, OPENCODE_DISABLE_AUTOUPDATE="1")
                if self.owner is not None:
                    environment["MCU_ASSISTANT_LEFT"] = str(self.owner / "left")
                from src.modules.ai_prompt_context import SLOT_VARIABLE
                environment[SLOT_VARIABLE] = ai_slot  # The agent and its subagents count as one AI.
                from main.core.terminal_frames import terminal_environment
                terminal_environment(environment, sketch=target_dir)
                cmd = str(Path(environment.get("SystemRoot", "C:\\Windows")) / "System32" / "cmd.exe")
                network_drive = CmdNetworkDrive(self.owner, target_dir) if self.owner is not None else None
                self.directory = CmdProjectDirectory(
                    target_dir, cmd, environment, owner=self.owner, network_drive=network_drive)
                self.pty = PtyProcess.spawn(self.directory.argv, cwd=self.directory.cwd,
                                            env=self.directory.env, dimensions=self._dimensions(page))
                self.pty.write(self._supervised_opencode_command())
                self._write_view_state("started")
            except Exception as e:
                self.publish_error(f"{self.agent_name} could not start its Windows terminal: {e}")
                self.stop()
                return

        # Thread: PTY -> WebSocket
        ready_marker_written = [False]
        ready_marker_lock = threading.Lock()
        codex_watched = codex_starting = self.owner is not None and agent_id == "codex"
        codex_retry_requested = False
        startup_tail = ""
        spawn_ts = [time.time()]
        last_data_ts = [time.time()]
        output_seen = [False]
        output_bytes = [0]
        output_chunks = [0]
        page_reports_ready = bool(page.get("readiness"))
        # Old standalone clients start without the page handshake and never acknowledge output.
        output_acknowledged = page.get("ack") is True
        output_progress = asyncio.Event()
        pending_output = 0
        generation = 0
        input_line = [""]
        input_escape = [False]
        # PTY chunks cross to the websocket loop through one bounded queue; the
        # pump below is their only sender, so the page always sees one order.
        output_queue = asyncio.Queue(maxsize=64)
        from src.modules.ai_prompt_context import PromptInputTracker, run_identity
        prompt_tracker = PromptInputTracker(target_dir, source="assistant",
                                            agent=self.agent.id if self.agent is not None else "opencode",
                                            slot=ai_slot)

        # PTY writes and session bookkeeping run on their own daemon workers.
        # A ConPTY write waits while the child stops reading input, and psutil
        # process scans plus prompt-file writes (possibly over a network
        # share) must never run on the websocket loop that feeds the page.
        write_queue = queue.SimpleQueue()

        def pty_write_loop():
            while True:
                item = write_queue.get()
                if item is None or not self.is_running:
                    return
                with self._pty_lock:
                    pty = self.pty
                if pty is None:
                    continue
                try:
                    pty.write(item)
                except Exception:
                    return  # A closed PTY takes no more input; the reader reports the loss.

        tracker_queue = queue.SimpleQueue()

        def tracker_worker():
            while True:
                item = tracker_queue.get()
                if item is None:
                    prompt_tracker.finish()
                    return
                kind, value = item
                try:
                    if kind == "input":
                        if "\r" in value or "\n" in value:
                            with self._pty_lock:
                                pty = self.pty
                            prompt_tracker.follow_run(run_identity(getattr(pty, "pid", 0)))
                        prompt_tracker.feed(value)
                except Exception:
                    pass

        exit_commands = {"/exit"} if self.agent is None or self.agent.id == "opencode" else {"/exit", "/quit"}

        def input_requests_exit(raw_data):
            """Detect a complete user-entered /exit line without swallowing it."""
            requested = False
            for char in str(raw_data or ""):
                if input_escape[0]:
                    # Ignore cursor/function-key escape sequences while
                    # reconstructing the current command line.
                    if char.isalpha() or char == "~":
                        input_escape[0] = False
                    continue
                if char == "\x1b":
                    input_escape[0] = True
                    continue
                if char in ("\r", "\n"):
                    if input_line[0].strip().casefold() in exit_commands:
                        requested = True
                    input_line[0] = ""
                    continue
                if char in ("\x08", "\x7f"):
                    input_line[0] = input_line[0][:-1]
                    continue
                if char == "\x03":
                    input_line[0] = ""
                    continue
                if char.isprintable():
                    input_line[0] = (input_line[0] + char)[-512:]
            return requested

        def write_ready_marker(reason="ready"):
            """Publish readiness exactly once for the embedding GUI.

            The marker means the OpenCode TUI itself has settled and should be
            interactive. A connected WebView/WebSocket is intentionally not enough:
            the browser surface can exist several seconds before OpenCode is ready.
            """
            nonlocal codex_starting
            with ready_marker_lock:
                if (ready_marker_written[0] or codex_retry_requested
                        or (codex_starting and codex_daemon_start_failed(startup_tail))):
                    return
                try:
                    if self.owner is not None:
                        self._write_view_state("ready", reason)
                    else:
                        cache_dir = Path(target_dir) / ".mcu_flasher_build_cache"
                        sig = (cache_dir if cache_dir.is_dir() else Path(target_dir)) / ".ai_ready_signal"
                        sig.write_text(json.dumps({"time": time.time(), "reason": reason}), encoding="utf-8")
                        from main.core.file_utils import hide_hidden_attribute
                        hide_hidden_attribute(sig)
                    ready_marker_written[0] = True
                    codex_starting = False
                except OSError:
                    pass

        def codex_launch_failed(data):
            """Watch Codex's failed exits: one that never started, or lost its background server, retries with --no-daemon."""
            nonlocal startup_tail, codex_retry_requested
            with ready_marker_lock:
                if self.codex_no_daemon and not codex_starting:
                    return False
                startup_tail = (startup_tail + data)[-8192:]
                plain = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", startup_tail).replace("\r", "\n")
                diagnostic, marker, _rest = plain.partition(f"\n{_CODEX_FAILED}\n")
                if not marker:
                    return False
                startup_tail = ""
                if self.codex_no_daemon:
                    self.publish_error("Codex could not start, even with --no-daemon.\n\n" + diagnostic.strip()[-2000:])
                    return True
                if codex_starting or codex_daemon_start_failed(diagnostic):
                    self._write_view_state("codex-daemon-failed")
                    codex_retry_requested = True
                    return True
                return False

        async def send_output(data):
            nonlocal pending_output
            while output_acknowledged and pending_output >= 128_000 and self.is_running:
                output_progress.clear()
                # An acknowledgement can land between the check above and this
                # clear; re-check so the terminal is never parked on a lost
                # wakeup with the page waiting for exactly this chunk.
                if pending_output < 128_000 or not self.is_running:
                    break
                await output_progress.wait()
            if self.is_running:
                if output_acknowledged:
                    pending_output += len(data.encode("utf-16-le", errors="surrogatepass")) // 2
                await websocket.send(data)

        async def pump_output():
            """The one sender of PTY chunks: strict order, and the loop stays free."""
            while self.is_running:
                data = await output_queue.get()
                if not self.is_running:
                    return
                try:
                    await send_output(data)
                except Exception:
                    return  # The page or connection is gone; the handler's cleanup stops the session.

        def pty_read_loop():
            edit_kw = ["Applied edit", "Applied patch", "Updating file", "Writing to", "Wrote ", "Created ", "Edited ", "[edit]", "[write]", "[create]", "File saved"]
            tail = [""]  # The last output, to say why the agent stopped.
            from src.modules.opencode_repair import DATABASE_ERROR, set_aside_refused_database
            repaired, repairing = [], [False]  # Once per session: the CMD supervisor starts OpenCode again.

            def set_aside_refused():
                repaired.extend(set_aside_refused_database())
                for moved in repaired:
                    print(f"[AI] {self.agent_name} could not open its session database; it was set aside as "
                          f"{moved}. Its next start begins with a fresh one.", flush=True)

            while self.is_running and self.pty:
                try:
                    pty = self.pty
                    # Everything already waiting, so one repaint reaches the page as one write.
                    data = pty.read(65536)
                    if not data:
                        if not pty.isalive():
                            raise EOFError("The Windows terminal exited.")
                        time.sleep(.025)
                    else:
                        if codex_watched and codex_launch_failed(data):
                            return
                        tail[0] = (tail[0] + data)[-4000:]
                        if DATABASE_ERROR in tail[0] and not repairing[0]:
                            repairing[0] = True
                            threading.Thread(target=set_aside_refused, daemon=True).start()
                        output_seen[0] = True
                        prompt_tracker.saw_output()
                        output_chunks[0] += 1
                        output_bytes[0] += len(data.encode("utf-8", errors="replace"))
                        last_data_ts[0] = time.time()
                        try:
                            if any(kw in data for kw in edit_kw):
                                sig = Path(target_dir) / ".ai_edit_signal"
                                sig.write_text(str(time.time()), encoding="utf-8")
                                if sys.platform == "win32":
                                    try:
                                        import ctypes
                                        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(sig))
                                        if attrs != -1 and not (attrs & 0x02):
                                            ctypes.windll.kernel32.SetFileAttributesW(str(sig), attrs | 0x02)
                                    except Exception:
                                        pass
                        except Exception:
                            pass
                        # xterm holds a synchronized redraw (mode 2026) until it ends.
                        shown = data.replace(_CODEX_FAILED, "")
                        if shown and self.loop and self.loop.is_running():
                            # Hand the chunk to the websocket loop through a bounded
                            # queue, waiting only for queue space. Waiting for the
                            # page itself here would stop reading ConPTY while the
                            # loop may wait on this reader, freezing the terminal.
                            delivery = asyncio.run_coroutine_threadsafe(
                                output_queue.put(shown), self.loop)
                            while self.is_running:
                                try:
                                    delivery.result(timeout=.25)
                                    break
                                except TimeoutError:
                                    continue
                            else:
                                delivery.cancel()
                except Exception as err:
                    if self.is_running:
                        deadline = time.monotonic() + 1  # Its status can come a moment after its last output.
                        while isinstance(err, EOFError) and pty.isalive() and time.monotonic() < deadline:
                            time.sleep(.025)
                        if isinstance(err, EOFError) and ended_to_update(tail[0]):
                            self._write_view_state("updated")  # The workspace starts it again.
                        elif self.owner is not None and isinstance(err, EOFError) and pty.exitstatus == 0:
                            self._write_view_state("left")  # The workspace offers its assistants again.
                        else:
                            from src.modules.opencode_repair import stopped_message
                            self.publish_error(stopped_message(self.agent_name, err, tail[0], repaired))
                        self.stop()
                    return

        from main.core.agent_updates import UpdateWatch
        update_watch = UpdateWatch(self.command)

        def ended_to_update(output):
            """Whether the assistant left to update itself; its updater is waited for, not cut short."""
            if self.owner is None or (self.owner / "left").exists():
                return False
            from src.modules.windows_tool_session import recent_job_processes

            def leftovers():
                try:
                    return recent_job_processes()
                except Exception:
                    return 0
            return update_watch.ended(output, leftovers=leftovers, running=lambda: self.is_running,
                                      on_wait=lambda: self._write_view_state("updating"))

        def ready_monitor():
            """Publish readiness only when the OpenCode TUI has settled.

            WebView2 and the websocket often connect before OpenCode has loaded
            its configuration and rendered the interactive prompt. Require a
            connected client, meaningful PTY output, a minimum startup interval,
            and a quiet period. There is no timeout-based ready state: a cold
            first run remains loading until this actual readiness condition is met.

            A page with assistant_readiness.js reads xterm's parsed screen instead,
            so this byte timing applies only to the fallback renderer.
            """
            while self.is_running and not ready_marker_written[0]:
                if page_reports_ready:
                    return
                now = time.time()
                elapsed = now - spawn_ts[0]
                quiet_for = now - last_data_ts[0]
                meaningful_output = (
                    output_seen[0]
                    and (output_bytes[0] >= 512 or output_chunks[0] >= 3)
                )
                if (
                    meaningful_output
                    and (
                        (elapsed >= 3.0 and quiet_for >= 1.0)
                        or (elapsed >= 6.5)
                    )
                ):
                    write_ready_marker("opencode-ready")
                    return
                time.sleep(0.15)

        if self.pty:
            threading.Thread(target=pty_read_loop, daemon=True).start()
            threading.Thread(target=ready_monitor, daemon=True).start()
            threading.Thread(target=pty_write_loop, daemon=True).start()
            threading.Thread(target=tracker_worker, daemon=True).start()
        output_pump = asyncio.create_task(pump_output())

        # Handle WebSocket -> PTY
        from src.modules.project_terminal import PtyResizer, _open_web_link, sanitize_terminal_input
        resizer = PtyResizer()
        workspace_updates = ((asyncio.create_task(self._watch_font_size(websocket, font_size)),
                              asyncio.create_task(self._watch_look(websocket))) if self.owner is not None else ())
        try:
            if self.owner is not None and not page_reports_ready:
                # The fallback has no painted-frame event. It can show output
                # as soon as its fitted terminal has started.
                with ready_marker_lock:
                    if not ready_marker_written[0] and not codex_retry_requested:
                        self._write_view_state("painted")
            async for message in messages:
                if codex_retry_requested:
                    continue  # The workspace will retire this terminal and its owned process tree.
                try:
                    msg = json.loads(message)
                except (ValueError, TypeError):
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get('type') == 'interface_ready':
                    if msg.get('generation', 0) == generation:
                        write_ready_marker("interface-" + str(msg.get('reason', 'ready'))[:16])
                elif msg.get('type') == 'startup_painted':
                    if self.owner is not None and page_reports_ready and msg.get('generation') == generation:
                        with ready_marker_lock:
                            if not ready_marker_written[0] and not codex_retry_requested:
                                self._write_view_state("painted")
                elif msg.get('type') == 'ack':
                    count = msg.get('chars')
                    if type(count) is int and count > 0:
                        pending_output = max(0, pending_output - count)
                        output_progress.set()
                elif msg.get('type') == 'open_link':
                    _open_web_link(msg.get('url', ''))
                elif self.pty and msg.get('type') == 'input':
                    input_data = sanitize_terminal_input(msg.get('data', ''))
                    if not input_data:
                        continue
                    if write_queue.qsize() >= 64 or tracker_queue.qsize() >= 64:
                        raise RuntimeError("The Windows terminal input queue is full. Restart the Assistant.")
                    # Session bookkeeping (process identity, prompt file) belongs
                    # to its worker; the websocket loop only routes bytes.
                    tracker_queue.put(("input", input_data))
                    if self.owner is not None and input_requests_exit(input_data):
                        # The assistant receives /exit as usual. This tells the CMD
                        # supervisor above that it does not end because of a fault.
                        (self.owner / "left").touch()
                    write_queue.put(input_data)
                elif self.pty and msg.get('type') == 'resize':
                    with self._pty_lock:
                        current_pty = self.pty
                    if current_pty:
                        resizer.request(current_pty, *self._dimensions(msg))
        except Exception as exc:
            if self.is_running and self.owner is not None:
                self.publish_error(f"{self.agent_name}'s terminal connection failed: {exc}")
        finally:
            if self.is_running and self.owner is not None and not self.error and not codex_retry_requested:
                self.publish_error(f"{self.agent_name}'s terminal view disconnected.")
            self.is_running = False
            output_progress.set()
            # The workers drain their queues in order, then retire the session
            # bookkeeping; a blocked reader is released when the loop cancels
            # its pending queue hand-off.
            tracker_queue.put(None)
            write_queue.put(None)
            output_pump.cancel()
            for updates in workspace_updates:
                updates.cancel()
            await asyncio.gather(output_pump, *workspace_updates, return_exceptions=True)
            self.stop()

    def run_http_server(self):
        from main.core.theme import Theme

        page = get_ai_html(self.agent_name, bool(self.agent is not None and self.agent.inline),
                           embedded=self.owner is not None, look=self.look)
        assets = {
            "/xterm/xterm.css": ("src/assets/xterm/xterm.css", "text/css"),
            "/xterm/xterm.js": ("src/assets/xterm/xterm.js", "application/javascript"),
            "/xterm/xterm-addon-fit.js": ("src/assets/xterm/xterm-addon-fit.js", "application/javascript"),
            "/xterm/xterm-addon-webgl.js": ("src/assets/xterm/xterm-addon-webgl.js", "application/javascript"),
            "/xterm/xterm-addon-unicode11.js": ("src/assets/xterm/xterm-addon-unicode11.js", "application/javascript"),
            "/assistant_readiness.js": ("src/editor/assistant_readiness.js", "application/javascript"),
            "/terminal_links.js": ("src/editor/terminal_links.js", "application/javascript"),
            "/assistant-loader-font.ttf": ("src/fonts/Montserrat/Montserrat-VariableFont_wght.ttf", "font/ttf"),
            **{f"/glass/{mode}-frosted.png": (f"src/assets/glass/{mode}-frosted.png", "image/png")
               for mode in Theme.PALETTES},
        }

        class Handler(SimpleHTTPRequestHandler):
            def do_GET(self):
                if self.path == '/' or self.path == '/index.html':
                    self.send_response(200)
                    self.send_header('Content-type', 'text/html')
                    self.end_headers()
                    self.wfile.write(page.encode('utf-8'))
                elif self.path in assets:
                    name, content_type = assets[self.path]
                    try:
                        data = (SCRIPT_DIR / name).read_bytes()
                    except OSError:
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header('Content-type', content_type)
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_error(404)

            def log_message(self, format, *args):
                pass

        try:
            self.httpd = HTTPServer(('127.0.0.1', self.port), Handler)
            self.http_ready.set()
            self.httpd.serve_forever(poll_interval=.1)
        except OSError as exc:
            self.publish_error(f"The Assistant could not start its local page: {exc}")
        finally:
            self.http_ready.set()

    async def start_async(self):
        threading.Thread(target=self.run_http_server, daemon=True).start()
        if not self.http_ready.wait(timeout=_STEP_SECONDS) or self.httpd is None:
            raise RuntimeError(self.error or "The Assistant's local page did not start.")
        self.loop = asyncio.get_running_loop()
        if websockets is None:
            raise RuntimeError("The Assistant's WebSocket runtime is unavailable. Run Bootstrap repair.")
        origin = f'http://127.0.0.1:{self.port}'
        async with websockets.serve(self.ws_handler, '127.0.0.1', self.port + 1, origins=[origin], max_size=2**22,
                                    # It never leaves this computer. A page that is hidden, or a computer that slept,
                                    # can miss the pings of a healthy session, which would end the assistant.
                                    compression=None, ping_interval=None):
            self.ready.set()
            await asyncio.Future()

    def publish_error(self, message):
        self.error = message
        print(message, file=sys.stderr, flush=True)
        if self.owner is not None:
            try:
                (self.owner / "error.txt").write_text(message, encoding="utf-8")
            except OSError:
                pass

    def stop(self):
        self.is_running = False
        with self._pty_lock:
            current_pty = self.pty
            self.pty = None
            directory, self.directory = self.directory, None
        if current_pty:
            try:
                current_pty.close()
            except Exception:
                pass
        if directory:
            try:
                directory.close()
            except OSError as exc:
                print(str(exc), file=sys.stderr, flush=True)  # The owner retries after retiring the job.
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
        if self.owner is not None:
            return
        try:
            (Path(self.target_dir) / ".ai_ready_signal").unlink(missing_ok=True)
            (Path(self.target_dir) / ".mcu_flasher_build_cache" / ".ai_ready_signal").unlink(missing_ok=True)
        except Exception:
            pass


def find_free_pair(start_port=8765):
    for p in range(start_port, start_port + 200, 2):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s1, \
                 socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s2:
                s1.bind(('127.0.0.1', p))
                s2.bind(('127.0.0.1', p + 1))
                return p
        except Exception:
            pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(('127.0.0.1', 0))
            return s.getsockname()[1]
    except Exception:
        return start_port


def apply_window_icon(window_title):
    """Applies src/mcu_icon.ico to the pywebview window using Win32 WM_SETICON and SetClassLongPtrW."""
    if sys.platform != "win32":
        return
    try:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("naph.mcuflasher.gui.v3")
        except Exception:
            pass

        icon_path = SCRIPT_DIR / "src" / "assets" / "mcu_icon.ico"
        if not icon_path.exists():
            icon_path = SCRIPT_DIR / "src" / "mcu_icon.ico"
        if not icon_path.exists():
            icon_path = SCRIPT_DIR.parent / "src" / "assets" / "mcu_icon.ico"
        if not icon_path.exists():
            icon_path = SCRIPT_DIR.parent / "src" / "mcu_icon.ico"
        if not icon_path.exists():
            return

        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x00000010
        GCLP_HICON = -14
        GCLP_HICONSM = -34

        user32 = ctypes.windll.user32
        hIcon = user32.LoadImageW(
            None,
            str(icon_path),
            IMAGE_ICON,
            0, 0,
            LR_LOADFROMFILE
        )
        if not hIcon:
            return

        def _set_icon():
            hwnd = None
            for _ in range(60):
                time.sleep(0.1)
                hwnd = user32.FindWindowW(None, window_title)
                if not hwnd:
                    def _enum_win_cb(h, l):
                        nonlocal hwnd
                        if user32.IsWindowVisible(h):
                            buf = ctypes.create_unicode_buffer(512)
                            user32.GetWindowTextW(h, buf, 512)
                            if buf.value == window_title:
                                hwnd = h
                                return False
                        return True

                    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
                    user32.EnumWindows(WNDENUMPROC(_enum_win_cb), 0)

                if hwnd:
                    break

            if hwnd:
                try:
                    set_class_ptr = getattr(user32, "SetClassLongPtrW", getattr(user32, "SetClassLongA", None))
                    if set_class_ptr:
                        set_class_ptr(hwnd, GCLP_HICON, hIcon)
                        set_class_ptr(hwnd, GCLP_HICONSM, hIcon)
                except Exception:
                    pass

                user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hIcon)
                user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hIcon)

                try:
                    GA_ROOT = 2
                    root_hwnd = user32.GetAncestor(hwnd, GA_ROOT)
                    if root_hwnd and root_hwnd != hwnd:
                        user32.SendMessageW(root_hwnd, WM_SETICON, ICON_SMALL, hIcon)
                        user32.SendMessageW(root_hwnd, WM_SETICON, ICON_BIG, hIcon)
                except Exception:
                    pass

        threading.Thread(target=_set_icon, daemon=True).start()
    except Exception:
        pass


def _load_view_library():
    """.NET and WebView2's library take as long as all other imports together, so they load beside them."""
    try:
        import webview.platforms.winforms  # noqa: F401
    except Exception:
        pass  # webview.start() meets the same fault and reports it.


def _pre_hide_console_for_conpty():
    """Prepare an existing or standalone console before pywebview starts."""
    if sys.platform != "win32":
        return
    try:
        from src.modules.windows_tool_session import prepare_conpty_console
        prepare_conpty_console()
    except (AttributeError, OSError):
        pass


def run_standalone_ai(target_directory=None, agent_id="opencode", *, codex_no_daemon=False):
    """Entry point when executed as an independent AI terminal process."""
    from main.core.ai_agents import agent as agent_spec, find_agent
    from src.modules.windows_tool_session import stop_on_owner_close, take_tool_directory
    if webview is not None and sys.platform == "win32":
        threading.Thread(target=_load_view_library, name="MCU_LoadWebView2", daemon=True).start()
    spec = agent_spec(agent_id)
    owner = take_tool_directory()
    # When spawned by the main GUI via --launch-ai, the GUI handles pre-flight
    # connection checks and user confirmation. Child process must not display
    # an unparented blocking MessageBox or abort embedding.
    is_gui_child = any(arg == "--launch-ai" for arg in sys.argv)
    if not is_gui_child and not check_internet_connection():
        msg = (
            "Could not verify an active internet connection.\n\n"
            f"{spec.name} typically requires an active internet connection to communicate with cloud AI services.\n\n"
            "Would you like to continue launching anyway?"
        )
        if sys.platform == "win32":
            try:
                ret = ctypes.windll.user32.MessageBoxW(
                    0, msg, "Internet Connection Warning", 0x24  # MB_ICONQUESTION | MB_YESNO
                )
                if ret != 6:  # IDYES == 6
                    return
            except Exception:
                pass
        else:
            return

    if owner is None:
        _pre_hide_console_for_conpty()
    target_dir = os.path.abspath(target_directory) if target_directory else os.getcwd()
    # The chosen agent may have been downloaded moments ago: give the sketch its skills
    # where that agent reads them before it starts (Ubuntu does this in prepare_context).
    try:
        from main.core.file_utils import ensure_hidden_read_first_md, retire_opencode_folder
        ensure_hidden_read_first_md(target_dir)
        # Earlier releases wrote a setting OpenCode never reads here, and it filled the folder with packages.
        retire_opencode_folder(Path.home() / ".opencode")
    except Exception:
        pass
    # Remove a stale marker from an earlier process. The new process publishes
    # a fresh marker after WebView/PTY readiness, preventing old timestamps from
    # racing the main GUI's loading overlay.
    if owner is None:
        try:
            (Path(target_dir) / ".ai_ready_signal").unlink(missing_ok=True)
            (Path(target_dir) / ".mcu_flasher_build_cache" / ".ai_ready_signal").unlink(missing_ok=True)
        except OSError:
            pass
    port = find_free_pair(8765)
    command = find_opencode_cli() if spec.id == "opencode" else find_agent(spec.id)
    if not command:
        raise RuntimeError(f"{spec.name} could not be found. Repair or reinstall it and retry.")
    if webview is None and owner is not None:
        raise RuntimeError("The Assistant could not load WebView2 support. Run Bootstrap repair.")
    server = TerminalServer(port=port, target_dir=target_dir, command=command, agent=spec, owner=owner,
                            codex_no_daemon=codex_no_daemon)
    server.prepare()
    stop_on_owner_close(owner, server.stop)

    def run_server_loop():
        try:
            asyncio.run(server.start_async())
        except Exception as exc:
            server.publish_error(str(exc))
            server.ready.set()

    threading.Thread(target=run_server_loop, daemon=True).start()
    if not server.ready.wait(timeout=_STEP_SECONDS) or server.error:
        server.stop()
        raise RuntimeError(server.error or "The Assistant terminal server could not start.")

    url = f"http://127.0.0.1:{port}"
    window_title = f"MCU Flash GUI - OpenCode AI Assistant [{os.getpid()}]"
    print(f"[INFO] Launching {spec.name} AI Terminal at {url}...")

    apply_window_icon(window_title)

    if webview:
        try:
            window = webview.create_window(
                title=window_title,
                url=url,
                width=1040,
                height=680,
                min_size=(1, 1) if owner is not None else (200, 100),
                resizable=True,
                shadow=owner is None,
                # The workspace embeds this view after WebView2 creates it.
                hidden=True,
                focus=False,
                background_color=_resolve_ai_theme(server.look)["bg"],
            )
            from main.core.dropped_paths import accept_dropped_files
            window.events.loaded += lambda: accept_dropped_files(window)
            webview.start(gui="edgechromium" if sys.platform == "win32" else None)
        except Exception as exc:
            server.publish_error(f"The Assistant's local view could not load: {exc}")
            raise
        finally:
            server.stop()
        os._exit(0)
    else:
        import webbrowser
        webbrowser.open(url)


def launch_opencode_elevated_cmd(target_directory=None):
    """
    Launches OpenCode AI Terminal in an independent pywebview process.
    Prevents Win32 message loop deadlocks with Tkinter mainloop.
    """
    global active_ai_proc

    close_active_opencode()

    if not target_directory:
        target_directory = os.getcwd()

    target_directory = os.path.abspath(str(target_directory))
    script_path = str(Path(__file__).resolve())
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

    try:
        from private_python_guard import get_private_python_exe
        py_exe = str(get_private_python_exe(prefer_pythonw=True))
    except Exception:
        py_exe = sys.executable

    try:
        active_ai_proc = subprocess.Popen(
            [py_exe, script_path, "--launch-ai", target_directory],
            cwd=target_directory,
            creationflags=flags
        )
        print(f"[INFO] OpenCode AI process started (PID: {active_ai_proc.pid})")
        return active_ai_proc
    except Exception as e:
        print(f"[ERROR] Failed to launch OpenCode AI process: {e}")
        return None


def close_active_opencode():
    """Terminates the active OpenCode AI pywebview subprocess cleanly."""
    global active_ai_proc
    closed = False

    if active_ai_proc and active_ai_proc.poll() is None:
        try:
            # Do not synchronously wait for a large WebView2/OpenCode process
            # tree while the Tk event loop is switching projects.  taskkill is
            # forceful; it can finish tearing down the descendants in parallel
            # while the replacement process starts in the new project.
            subprocess.Popen(
                ["taskkill", "/F", "/T", "/PID", str(active_ai_proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            closed = True
        except Exception:
            try:
                active_ai_proc.kill()
                closed = True
            except Exception:
                pass

    active_ai_proc = None
    return closed


def is_opencode_running(hProcess=None):
    """Checks if the OpenCode AI terminal process is active."""
    global active_ai_proc
    if active_ai_proc and active_ai_proc.poll() is None:
        return True
    return False


# ==============================================================================
# Dedicated AI Controller Helper Class (Used for Button State & Animation)
# ==============================================================================


if __name__ == "__main__":
    # The workspace launches "--launch-ai <folder> --agent <id>"; a bare run opens the current folder.
    arguments = sys.argv[2:] if sys.argv[1:2] == ["--launch-ai"] else sys.argv[1:]
    chosen = "opencode"
    if "--agent" in arguments:
        position = arguments.index("--agent")
        chosen = arguments[position + 1] if position + 1 < len(arguments) else chosen
        del arguments[position:position + 2]
    codex_no_daemon = "--codex-no-daemon" in arguments
    if codex_no_daemon:
        arguments.remove("--codex-no-daemon")
    run_standalone_ai(arguments[0] if arguments else os.getcwd(), chosen, codex_no_daemon=codex_no_daemon)
