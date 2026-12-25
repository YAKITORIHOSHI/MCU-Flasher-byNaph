"""The assistant's terminal on Windows: MCU Flasher's helper program, in the light or dark look of the simulator's window.

``gui/windows_assistant.py`` starts this instead of ``src/modules/dedicated_AI.py``. The helper runs outside the window and
would take MCU Flasher's saved theme, so the window writes its own look into the helper's private folder, also while it runs.
Only the look is different. Everything else is MCU Flasher's program as it is."""

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LOOK = "look.json"

HEAD = """<style>
        :root { --scene-width: 100vw; --scene-height: 62.5vw; --scene-x: 0px; --scene-y: 0px; }
        html { background: linear-gradient(var(--sheet), var(--sheet)),
               var(--frost) var(--scene-x) var(--scene-y) / var(--scene-width) var(--scene-height) no-repeat,
               var(--fallback) !important; }
        body, #terminal-container .xterm-viewport, #terminal-container .xterm-screen { background: transparent !important; }
        /* At 125% and 150% the page comes out a little wider than its window, and would lose its right and bottom edge. */
        #terminal-container { background: var(--reading); border: 1px solid var(--reading-rim); border-radius: 10px;
               width: min(100%, var(--host-width, 100%)) !important; height: min(100%, var(--host-height, 100%)) !important; }
        #terminal-container .xterm { padding: 8px !important; }
    </style>
    <script>
        function showLook({colors, surface, backdrop}) {
            const style = document.documentElement.style;
            style.setProperty('--frost', `url('${surface.frost}')`);
            for (const [name, value] of [['--fallback', surface.fallback], ['--sheet', surface.sheet],
                                         ['--reading', surface.reading], ['--reading-rim', surface.readingRim]])
                style.setProperty(name, value);
            for (const [name, value] of [['--scene-width', backdrop.width], ['--scene-height', backdrop.height],
                                         ['--scene-x', backdrop.x], ['--scene-y', backdrop.y],
                                         ['--host-width', backdrop.hostWidth], ['--host-height', backdrop.hostHeight]])
                if (Number.isFinite(value)) style.setProperty(name, value + 'px');
            if (!term) return;
            term.options.theme = colors;
            term.mcuReadable?.();  // MCU Flasher's own step after a theme: contrast, and how the text is drawn
        }
    </script>
</head>"""
# What the page of MCU Flasher's helper has, and what stands there instead. selftest/test_assistant.py holds these.
CHANGES = (("</head>", HEAD),
           ("allowProposedApi: true,", "allowProposedApi: true, allowTransparency: true,"),
           ("window.mcuTerminalEngine?.(term);", "showLook(__LOOK__);\n                window.mcuTerminalEngine?.(term);"),
           ("if (command.type === 'font') setFontSize(command.size);",
            "if (command.type === 'font') setFontSize(command.size);\n                if (command.type === 'look') { showLook(command); scheduleFit(); }"))


def read_look(folder: Path) -> dict | None:
    try:
        return json.loads((folder / LOOK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # the window is writing it, and the next look comes soon


def glass_page(html: str, look: dict) -> str:
    if any(html.count(old) != 1 for old, _new in CHANGES):
        return html  # another MCU Flasher: its plain terminal in the right colors still works
    for old, new in CHANGES:
        html = html.replace(old, new.replace("__LOOK__", json.dumps(look)))
    return html


def install(helper, folder: Path) -> None:
    """Give MCU Flasher's helper module the window's look."""
    look = read_look(folder)
    if look is None:
        return
    colors, page = look["colors"], helper.get_ai_html

    class Server(helper.TerminalServer):
        async def _watch_font_size(self, websocket, current):
            await asyncio.gather(super()._watch_font_size(websocket, current), self._watch_look(websocket))

        async def _watch_look(self, websocket):
            sent, written = look, None
            while self.is_running:
                try:
                    changed = (folder / LOOK).stat().st_mtime_ns
                except OSError:
                    changed = written
                if changed != written and (wanted := read_look(folder)) is not None:  # a file is read only when it is new
                    if wanted != sent:
                        await websocket.send(json.dumps({"type": "look", **wanted}).encode("utf-8"))
                    sent, written = wanted, changed
                await asyncio.sleep(.1)

    helper._resolve_ai_theme = lambda: {"mode": look["mode"], "bg": look["surface"]["fallback"], "fg": colors["foreground"],
                                        "cursor": colors["cursor"], "selection": colors["selectionBackground"]}
    helper.get_ai_html = lambda *args, **options: glass_page(page(*args, **options), look)
    helper.TerminalServer = Server


if __name__ == "__main__":  # --launch-ai FOLDER --agent NAME [--codex-no-daemon], as MCU Flasher's panel writes it
    here = Path(__file__).resolve().parent  # its names are the simulator's, so MCU Flasher's modules must not find them
    sys.path[:] = [str(ROOT), *(entry for entry in sys.path if Path(entry) != here)]
    owned = os.environ.get("MCU_FLASHER_OWNED_TOOL_DIR")
    from src.modules import dedicated_AI

    if owned:
        install(dedicated_AI, Path(owned))
    dedicated_AI.run_standalone_ai(sys.argv[2], sys.argv[4], codex_no_daemon="--codex-no-daemon" in sys.argv[5:])
