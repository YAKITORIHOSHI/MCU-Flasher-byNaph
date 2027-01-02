#!/usr/bin/env python3
"""The assistant's terminal stays covered until its real interface has painted.

Uses real offline xterm and both real assistant pages, fed the recorded shape of
OpenCode 1.18's startup through fixture transports, plus the real panel over a real
PTY with a fake local CLI. No OpenCode process, account, network or hardware. The
Windows server and panel logic runs with mocks here: the page is real Chromium,
but this is not native Windows, ConPTY or WebView2 evidence.
"""
from __future__ import annotations

import ast
from contextlib import contextmanager
import asyncio
import json
import os
import queue
from pathlib import Path
import re
import shlex
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QT_PLATFORM_CLAMPS_WINDOWS = not os.environ["QT_QPA_PLATFORM"].startswith("offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QSplitter, QVBoxLayout, QWidget

from main.qt.garbage_collection import install_gui_garbage_collector

APP = QApplication.instance() or QApplication([])
APP.setQuitOnLastWindowClosed(False)
COLLECTOR = install_gui_garbage_collector(APP)
AUDIT = ROOT / "temp/audit/assistant-startup"

# What OpenCode writes before its first frame: capability queries, a kitty graphics
# probe whose APC payload looks like text to a byte filter, then blank frames.
QUERIES = ("\x1b[?2031h\x1b]10;?\x07\x1b]11;?\x07\x1b[>0q\x1b[?25l\x1b[s\x1b[6n\x1bP+q4d73\x1b\\"
           "\x1b[?1016$p\x1b[?2027$p\x1b[?2031$p\x1b[?1004$p\x1b[?2004$p\x1b[?2026$p\x1b[?u"
           "\x1b]99;i=opentui-notifications:p=?;\x1b\\\x1b]1337;Capabilities\x1b\\"
           "\x1b[H\x1b]66;w=1; \x1b\\\x1b[6n\x1b[H\x1b]66;s=2; \x1b\\\x1b[6n\x1b[u")
TAKEOVER = "\x1b[s\x1b[?1049h\x1b[>4;1m\x1b[?2027h\x1b[?2004h\x1b[?1000h\x1b[?1002h\x1b[?1003h\x1b[?1006h\x1b[14t"
PROBE = "\x1b]4;0;?\x07\x1b_Gi=31337,s=1,v=1,a=q,t=d,f=24;AAAA\x1b\\\x1b[c\x1b[>4;0m\x1b[>5u"
BANNER = ("Microsoft Windows [Version 10.0.26100.2605]\r\n(c) Microsoft Corporation. All rights reserved.\r\n\r\n"
          'C:\\Sketches\\demo>for /L %i in (0,0,1) do ( "opencode" "C:\\Sketches\\demo" & timeout /t 1 /nobreak >nul )\r\n')
CODEX_DAEMON_ERROR = (
    "\x1b[31mError:\x1b[0m shared background server could not start\r\n"
    "To work without the background server, rerun the same command with --no-daemon "
    "(including resume or fork and its arguments).\r\n"
)


def blank_frame(rows=24, cols=80):
    painted = "".join(f"\x1b[{row};1H\x1b[38;2;255;255;255m\x1b[49m{' ' * cols}" for row in range(1, rows + 1))
    return f"\x1b[?2026h\x1b[?25l{painted}\x1b[?2026l"


def interface_frame():
    lines = ("█▀▀█ █▀▀█ █▀▀█ █▀▀▄ █▀▀▀ █▀▀█ █▀▀█ █▀▀█", "┃  Ask anything…", "┃  Build · OpenCode Zen", "tab agents  ctrl+p commands")
    return "\x1b[?2026h\x1b]0;OpenCode\x07" + "".join(
        f"\x1b[{index * 2 + 6};10H\x1b[38;2;255;255;255m\x1b[48;2;10;10;10m{line}" for index, line in enumerate(lines)) + "\x1b[?2026l"


def split_every(text, size=4095):
    return [text[index:index + size] for index in range(0, len(text), size)]


TRANSPORT = r"""
window.fixtureInput = []; window.fixtureReady = []; window.fixtureConsumed = 0;
window.fixturePainted = []; window.fixtureSizes = []; window.fixtureStarts = []; window.fixtureCopied = [];
const RealTerminal = window.Terminal;
window.Terminal = class extends RealTerminal {
  constructor(options) { super(options); window.fixtureTerminal = this; }
};
window.qt = {webChannelTransport:{}};
window.QWebChannel = class {
  constructor(_, complete) {
    complete({objects:{assistantBridge:{
      start: () => window.fixtureStarts.push(window.fixtureSizes.at(-1)),
      resize: (...size) => window.fixtureSizes.push(size), write: (...args) => window.fixtureInput.push(args.at(-1)),
      consumed: (...args) => { window.fixtureConsumed += args.at(-1); },
      report_startup_painted: generation => window.fixturePainted.push(generation),
      report_interface_ready: (generation, reason) => window.fixtureReady.push([generation, reason]),
      copyText: text => window.fixtureCopied.push(text),
      openLink: () => {}, setPrimarySelection: () => {}, primarySelection: callback => callback(''),
      reset_view: {connect: callback => { window.fixtureReset = callback; }},
      output: {connect: callback => { window.fixtureOutput = callback; }}
    }}});
  }
};
window.fixtureSent = [];
window.WebSocket = class {
  static OPEN = 1;
  constructor() { this.readyState = 1; window.fixtureSocket = this; }
  send(value) { window.fixtureSent.push(JSON.parse(value)); }
};
"""

FAKE_CLOCK = r"""
window.makeClock = () => {
  const clock = {time: 1000, timers: [],
    now: () => clock.time,
    setTimeout: (callback, delay) => { const timer = {callback, at: clock.time + delay}; clock.timers.push(timer); return timer; },
    clearTimeout: timer => { clock.timers = clock.timers.filter(item => item !== timer); },
    advance: span => {
      const end = clock.time + span;
      for (;;) {
        const due = clock.timers.filter(item => item.at <= end).sort((a, b) => a.at - b.at)[0];
        if (!due) break;
        clock.timers = clock.timers.filter(item => item !== due);
        clock.time = due.at;
        due.callback();
      }
      clock.time = end;
    }};
  return clock;
};
"""


def wait_for(predicate, message, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        APP.processEvents()
        if predicate():
            return
        QTest.qWait(10)
    raise AssertionError(message)


def windows_page(*, inline=False, mode="light", embedded=False, look=None):
    tree = ast.parse((ROOT / "src/modules/dedicated_AI.py").read_text(encoding="utf-8-sig"))
    wanted = [node for node in tree.body if
              (isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
               and target.id in {"HTML_CONTENT_TEMPLATE", "STARTUP_COVER"} for target in node.targets))
              or (isinstance(node, ast.FunctionDef) and node.name in {"get_ai_html", "_resolve_ai_theme"})]
    # Importing the whole Windows helper would enforce its runtime and touch its live config.
    namespace = {"_assistant_font_size": lambda: 14, "json": json}
    exec(compile(ast.Module(body=wanted, type_ignores=[]), "<assistant-page-fixture>", "exec"), namespace)
    with patch("main.core.theme.get_theme_mode", return_value=mode):
        return namespace["get_ai_html"](inline=inline, embedded=embedded, look=look)


class PageFixture(unittest.TestCase):
    def setUp(self):
        self.host = QWidget()
        self.host.resize(800, 480)
        self.view = QWebEngineView(self.host)
        layout = QVBoxLayout(self.host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)
        self.profile = QWebEngineProfile(self.view)
        self.page = QWebEnginePage(self.profile, self.view)
        self.view.setPage(self.page)
        self.host.show()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.host.close()
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.profile.deleteLater()
        self.host.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def js(self, code):
        result = []
        self.page.runJavaScript(code, result.append)
        wait_for(lambda: bool(result), "The fixture renderer did not answer")
        return result[0]

    def state(self, code):
        return json.loads(self.js("JSON.stringify((() => {" + code + "})())"))

    def load_html(self, html, query=""):
        loaded = []
        self.view.loadFinished.connect(loaded.append)
        html = html.replace("<script>", "<script>" + TRANSPORT + FAKE_CLOCK, 1)
        url = QUrl.fromLocalFile(str(ROOT / "src/editor/opencode.html"))
        if query:
            url.setQuery(query)
        self.view.setHtml(html, url)
        wait_for(lambda: bool(loaded), "The offline fixture page did not load")
        self.assertTrue(loaded[0])
        wait_for(lambda: self.js("!!window.fixtureTerminal?.element"), "xterm did not open")

    def parsed(self):
        """Wait until xterm has parsed everything written so far."""
        self.js("window.fixtureFlushed = false; fixtureTerminal.write('', () => { window.fixtureFlushed = true; }); true")
        wait_for(lambda: self.js("window.fixtureFlushed"), "xterm did not parse the fixture output")

    def linger(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            APP.processEvents()
            QTest.qWait(10)


class OpenCodePageChecks(PageFixture):
    def setUp(self):
        super().setUp()
        self.load_html((ROOT / "src/editor/opencode.html").read_text(encoding="utf-8"))
        self.js("fixtureReset(1); true")

    def feed(self, *chunks, generation=1):
        for chunk in chunks:
            self.js(f"fixtureOutput({generation}, {json.dumps(chunk)}); true")
        self.parsed()

    def ready(self):
        return self.state("return fixtureReady;")

    def test_real_startup_shape_stays_covered_until_the_interface_paints(self):
        self.feed(QUERIES, TAKEOVER, PROBE, *split_every(blank_frame()))
        self.assertEqual(self.state("return [AssistantReadiness.hasTakenOver(fixtureTerminal),"
                                    "AssistantReadiness.paintedCells(fixtureTerminal)];"), [True, 0],
                         "The APC payload and blank frames must not become screen cells")
        # The old byte gate opened 0.5 seconds after this output went quiet.
        self.linger(1.2)
        self.assertEqual(self.ready(), [])
        self.feed(*split_every(blank_frame()))
        self.linger(.5)
        self.assertEqual(self.ready(), [], "Painting only the background is not an interface")
        self.assertEqual(self.state("return fixturePainted;"), [])
        self.feed(interface_frame())
        wait_for(lambda: self.state("return fixturePainted;") == [1], "The first interactive paint was not reported")
        wait_for(lambda: self.ready() == [[1, "interface"]], "The painted interface was not reported")
        self.assertGreater(self.js("fixtureConsumed"), 0)

    def test_sequences_split_across_reads_never_look_like_text(self):
        stream = QUERIES + TAKEOVER + PROBE + blank_frame()
        for size in (1, 2, 3, 5, 7, 11):
            self.js("fixtureTerminal.reset(); true")
            self.feed(*split_every(stream, size))
            self.assertEqual(self.js("AssistantReadiness.paintedCells(fixtureTerminal)"), 0, f"Chunk size {size}")
        self.linger(.5)
        self.assertEqual(self.ready(), [])

    def test_stale_generation_cannot_report_and_a_new_session_rearms(self):
        self.feed(TAKEOVER, interface_frame())
        wait_for(lambda: self.ready() == [[1, "interface"]], "The first session was not reported")
        self.js("fixtureReset(2); true")
        self.assertEqual(self.js("AssistantReadiness.paintedCells(fixtureTerminal)"), 0)
        self.feed(TAKEOVER, interface_frame(), generation=1)
        self.linger(.5)
        self.assertEqual(self.ready(), [[1, "interface"]], "Output from an ended session must be ignored")
        self.feed(TAKEOVER, interface_frame(), generation=2)
        wait_for(lambda: self.ready()[-1] == [2, "interface"], "The fresh session was not reported")

    def decide(self, chunks):
        """Run the decision logic on a second terminal against a controlled clock."""
        self.js("""(() => {
          window.scene = {clock: makeClock(), term: new (Object.getPrototypeOf(fixtureTerminal).constructor)({rows: 24, cols: 80}), reasons: [], busy: 0};
          scene.watch = AssistantReadiness.create(scene.term, reason => scene.reasons.push(reason), scene.clock);
          scene.write = data => { scene.busy += 1; scene.term.write(data, () => { scene.busy -= 1; scene.watch.observe(); }); };
          return true;
        })()""")
        for chunk in chunks:
            self.write_scene(chunk)

    def write_scene(self, chunk):
        self.js(f"scene.write({json.dumps(chunk)}); true")
        wait_for(lambda: self.js("scene.busy") == 0, "The scene terminal did not parse its output")

    def advance(self, span):
        self.js(f"scene.clock.advance({span}); true")
        return self.state("return scene.reasons;")

    def test_plain_text_waits_for_long_silence_so_questions_stay_reachable(self):
        self.decide(["Performing one time database migration, may take a few minutes...\r\n"])
        self.assertEqual(self.advance(7000), [], "Startup text must stay behind the cover")
        self.write_scene("still working\r\n")
        self.assertEqual(self.advance(7000), [], "New output restarts the silence")
        self.assertEqual(self.advance(1500), ["text"], "A question waiting for an answer must become reachable")

    def test_text_then_a_full_screen_interface_takes_the_interface_path(self):
        self.decide(["random startup text\r\n"])
        self.assertEqual(self.advance(1000), [])
        self.write_scene(TAKEOVER)
        self.assertEqual(self.advance(1000), [], "The alternate screen starts blank")
        self.write_scene(interface_frame())
        self.assertEqual(self.advance(400), ["interface"])

    def test_animated_interface_does_not_wait_for_silence_forever(self):
        self.decide([TAKEOVER, interface_frame()])
        reasons = []
        for tick in range(14):
            self.write_scene(f"\x1b[1;1Hspinner{tick}")
            reasons = self.advance(200)
            if reasons:
                break
        self.assertEqual(reasons, ["interface"])
        self.assertGreaterEqual(tick, 4, "It must get a moment to settle before being accepted busy")

    def test_a_short_stray_paint_is_not_an_interface(self):
        self.decide([TAKEOVER, "\x1b[1;1H>"])
        self.assertEqual(self.advance(5000), [])

    def test_inline_assistants_are_ready_once_their_prompt_settles(self):
        self.decide([])
        self.js("scene.watch = AssistantReadiness.create(scene.term, reason => scene.reasons.push(reason), scene.clock, {inline: true}); true")
        self.write_scene("> ")
        self.assertEqual(self.advance(5000), [], "A stray prompt character is not an interface")
        self.write_scene("Welcome to the fixture assistant\r\n\r\n> Try a prompt")
        self.assertEqual(self.advance(600), [])
        self.assertEqual(self.advance(200), ["inline"])

    def test_animated_inline_assistant_does_not_wait_for_silence(self):
        self.decide([])
        self.js("scene.watch = AssistantReadiness.create(scene.term, reason => scene.reasons.push(reason), scene.clock, {inline: true}); true")
        reasons = []
        for tick in range(30):
            self.write_scene(f"\rWorking on the fixture {tick}")
            reasons = self.advance(150)
            if reasons:
                break
        self.assertEqual(reasons, ["inline"])
        self.assertGreater(tick, 10)

    def test_conpty_shape_captures_the_mouse_without_an_alternate_screen(self):
        self.decide(["\x1b[?1000h\x1b[?1003h\x1b[?1006h\x1b[2J\x1b[H"])
        self.assertEqual(self.advance(2000), [])
        self.write_scene(interface_frame())
        self.assertEqual(self.state("return [scene.term.buffer.active.type, AssistantReadiness.hasTakenOver(scene.term)];"),
                         ["normal", True])
        self.assertEqual(self.advance(400), ["interface"])

    def test_unicode_paste_and_capability_replies_still_reach_the_session(self):
        self.feed(QUERIES)
        wait_for(lambda: bool(self.state("return fixtureInput;")), "xterm's capability replies must reach the session")
        self.js("fixtureTerminal.paste('Ω😀漢字'); true")
        wait_for(lambda: any("Ω😀漢字" in item for item in self.state("return fixtureInput;")), "Paste must reach the session")

    def test_first_process_start_uses_the_configured_terminal_grid(self):
        self.assertEqual(self.state("return fixtureStarts;"), [])
        self.js("configureOpenCode({foreground:'#e3edf6'}, 19); true")
        grid = self.state("return [fixtureTerminal.rows, fixtureTerminal.cols];")
        self.assertEqual(self.state("return fixtureStarts;"), [grid])
        self.assertEqual(self.js("fixtureTerminal.options.fontSize"), 19)
        self.js("configureOpenCode({foreground:'#e3edf6'}, 15); true")
        self.assertEqual(self.state("return fixtureStarts;"), [grid])

    def test_assistant_uses_terminal_selection_and_scrollable_history(self):
        self.feed("Native terminal history\r\n" * 100)
        self.js("fixtureTerminal.select(0, fixtureTerminal.buffer.active.baseY, 6); terminalCopy(); true")
        self.assertEqual(self.state("return fixtureCopied;"), ["Native"])
        self.js("fixtureTerminal.scrollLines(-5); true")
        self.assertTrue(self.js("fixtureTerminal.buffer.active.viewportY < fixtureTerminal.buffer.active.baseY"))


class KeptRowsPageChecks(PageFixture):
    """Hermes's page keeps rows in place on resize, as xterm does, with its prompt on the bottom rows."""

    def setUp(self):
        super().setUp()
        self.load_html((ROOT / "src/editor/opencode.html").read_text(encoding="utf-8"), "inline=1&keeprows=1")
        self.js("fixtureReset(1); true")

    def test_a_taller_view_brings_rows_down_and_a_narrower_one_rewraps_nothing(self):
        line = "banner " * 10
        # Hermes's shape: banner from the top, then the prompt with the status bar below the cursor.
        frame = "\x1b[2J\x1b[H" + line + "\r\nwelcome\r\n\r\n> prompt\r\nstatus\x1b[A\r"
        self.js(f"fixtureOutput(1, {json.dumps(frame)}); true")
        self.parsed()
        geometry = "const b = fixtureTerminal.buffer.active; return [fixtureTerminal.rows, b.baseY, b.viewportY, b.cursorY];"
        rows, base, _viewport, cursor = self.state(geometry)
        self.assertLess(len(line), self.js("fixtureTerminal.cols"))
        self.host.resize(800, 700)
        wait_for(lambda: self.state(geometry)[0] > rows, "The taller view was not fitted")
        self.linger(.2)
        taller, new_base, viewport, new_cursor = self.state(geometry)
        self.assertEqual(viewport, new_base, "The view must stay on the newest rows")
        self.assertEqual((new_cursor - cursor, base - new_base), (taller - rows,) * 2,
                         "Rows come down from scrollback, so the prompt stays last")
        self.host.resize(300, 700)
        wait_for(lambda: self.js("fixtureTerminal.cols") < len(line), "The narrower view was not fitted")
        self.linger(.2)
        self.assertEqual(self.state(geometry)[1:], [new_base, new_base, new_cursor], "Rows stay in place, never re-wrapped")


class WindowsPageChecks(PageFixture):
    def load_page(self, html=None, *, inline=False, start=True, mode="light"):
        html = html if html is not None else windows_page(inline=inline, mode=mode)
        html = html.replace("/xterm/", "../assets/xterm/").replace("/assistant_readiness.js", "assistant_readiness.js")
        html = html.replace("/terminal_links.js", "terminal_links.js")
        html = html.replace("/glass/", "../assets/glass/")
        html = html.replace("/assistant-loader-font.ttf", "../fonts/Montserrat/Montserrat-VariableFont_wght.ttf")
        self.load_html(html)
        self.js("fixtureSocket.onopen(); true")
        if start:
            self.start_terminal()

    def start_terminal(self, viewport=(0, 0), **settings):
        command = json.dumps({"type": "start", "viewport": viewport, **settings})
        self.js(f"fixtureSocket.onmessage({{data: {json.dumps(command)}}}); true")
        wait_for(lambda: self.sent("client_ready"), "The page did not send its terminal dimensions")

    def feed(self, *chunks):
        for chunk in chunks:
            self.js(f"fixtureSocket.onmessage({{data: {json.dumps(chunk)}}}); true")
        self.parsed()

    def covered(self):
        return self.js("!document.getElementById('startup-cover').hidden")

    def sent(self, kind):
        return [item for item in self.state("return fixtureSent;") if item.get("type") == kind]

    def test_windows_assistant_uses_saved_and_live_font_sizes(self):
        self.load_page(windows_page(embedded=True), start=False)
        self.start_terminal(fontSize=12)
        self.assertEqual(self.js("fixtureTerminal.options.fontSize"), 12)
        starting_cols = self.sent("client_ready")[-1]["cols"]
        self.feed("This output survives a font change.\r\n")
        self.js("""fixtureSocket.onmessage({data: new TextEncoder().encode(
            JSON.stringify({type:'font',size:24})).buffer}); true""")
        wait_for(lambda: self.sent("resize") and self.sent("resize")[-1]["cols"] < starting_cols,
                 "A live font change never sent the new grid to ConPTY")
        self.assertEqual(self.js("fixtureTerminal.options.fontSize"), 24)
        self.assertIn("survives", self.js("fixtureTerminal.buffer.active.getLine(0).translateToString(true)"))
        self.assertEqual(len(self.sent("client_ready")), 1)

    def drawn(self, text):
        """The background that a piece of text is painted on, as the page shows it."""
        return self.js(f"""(() => {{
            const span = [...document.querySelectorAll('.xterm-rows span')].find(item => item.textContent.includes({json.dumps(text)}));
            return span ? getComputedStyle(span).backgroundColor : ''; }})()""")

    def test_blocks_follow_the_look_while_the_assistant_runs(self):
        from main.core.log_colors import glass_terminal_colors
        from main.qt.glass import page_surface
        looks = {mode: {"mode": mode, "colors": glass_terminal_colors(mode), "backdrop": {"hostWidth": 700, "hostHeight": 480},
                        "surface": page_surface(mode)} for mode in ("light", "default")}
        self.load_page(windows_page(embedded=True, look=looks["light"]))
        # As Codex prints them on a light page. It never asks for the colors again.
        self.feed("\x1b[48;2;201;203;203m message \x1b[0m\r\n\x1b[48;2;255;236;233m removed \x1b[0m\r\n"
                  "\x1b[48;2;218;250;226m added \x1b[0m\r\n\x1b[48;5;254m indexed \x1b[0m\r\n"
                  "\x1b[48;2;255;200;0m badge \x1b[0m\r\n\x1b[47m code \x1b[40m qr \x1b[0m\r\n")
        own = {"message": "rgb(201, 203, 203)", "removed": "rgb(255, 236, 233)", "added": "rgb(218, 250, 226)"}
        for text, color in own.items():
            wait_for(lambda: self.drawn(text) == color, f"{text}: {self.drawn(text)} on the page it was made for")

        def switch(mode):
            frame = json.dumps({"type": "look", **looks[mode]})
            self.js(f"fixtureSocket.onmessage({{data: new TextEncoder().encode({json.dumps(frame)}).buffer}}); true")
        switch("default")
        wait_for(lambda: self.drawn("message") not in ("", own["message"]), "The message stayed light on the dark page")
        channels = {text: [int(value) for value in re.findall(r"\d+", self.drawn(text))[:3]] for text in (*own, "indexed")}
        for text, rgb in channels.items():
            self.assertLess(max(rgb), 130, (text, rgb))
        self.assertGreater(channels["removed"][0], channels["removed"][1] + 20, "Removed lines stay red")
        self.assertGreater(channels["added"][1], channels["added"][0] + 20, "Added lines stay green")
        self.assertEqual(self.drawn("badge"), "rgb(255, 200, 0)", "A vivid mark is not a surface")
        self.assertEqual([self.drawn("code"), self.drawn("qr")], ["rgb(229, 229, 229)", "rgb(0, 0, 0)"], "A QR code keeps its colors")
        switch("light")
        for text, color in own.items():
            wait_for(lambda: self.drawn(text) == color, f"{text} did not get its own color back")
        # Dark blocks on the light page, as from an assistant with a dark theme of its own.
        self.feed("\x1b[48;2;55;55;55m dark \x1b[0m")
        wait_for(lambda: min([int(value) for value in re.findall(r"\d+", self.drawn("dark"))[:3]] or [0]) > 150, "A dark block stayed dark")

    def test_a_click_elsewhere_keeps_the_look(self):
        """xterm draws every row again when it loses the keyboard, past the place where the page's look was applied."""
        from main.core.log_colors import glass_terminal_colors
        from main.qt.glass import page_surface
        look = {"mode": "light", "colors": glass_terminal_colors("light"), "backdrop": {"hostWidth": 700, "hostHeight": 480},
                "surface": page_surface("light")}
        self.load_page(windows_page(embedded=True, look=look))
        rows, cols = self.state("return [fixtureTerminal.rows, fixtureTerminal.cols];")
        # A full-screen assistant with a dark theme of its own: its page color gives way to the glass, its panel is a tint.
        self.feed("\x1b[?1049h\x1b[48;2;20;20;20m" + "".join(f"\x1b[{row};1H" + f"row{row}".ljust(cols) for row in range(1, rows + 1))
                  + "\x1b[3;4H\x1b[48;2;55;55;55m panel \x1b[0m\x1b[5;1H")
        shown = lambda: (self.drawn("row2"), self.drawn("panel"))
        wait_for(lambda: shown()[0] == "rgba(0, 0, 0, 0)", "The assistant's page color covered the glass")
        before = shown()
        for step in ("handleBlur()", "handleFocus()", "handleCursorMove()", "handleSelectionChanged([0, 4], [4, 4], false)"):
            self.js(f"fixtureTerminal._core._renderService.{step}; true")
            self.assertEqual(shown(), before, step)

    def test_embedded_page_defers_the_reveal_to_the_workspace_loader(self):
        self.load_page(windows_page(inline=True, embedded=True))
        self.assertFalse(self.js("Boolean(document.getElementById('startup-cover'))"))
        self.feed(BANNER, "\x1b[2J\x1b[H\x1b[?2004h", blank_frame())
        self.assertEqual(self.sent("startup_painted"), [])
        self.feed("\x1b[H\x1b[38;2;170;50;20m▪ Preparing the fixture assistant")
        wait_for(lambda: self.sent("startup_painted"), "The workspace never received the first frame")
        self.assertEqual(self.sent("startup_painted"), [{"type": "startup_painted", "generation": 0}])
        self.assertEqual(self.sent("interface_ready"), [])

    def test_cover_hides_cmd_output_until_the_interface_paints(self):
        self.load_page()
        self.assertTrue(self.covered())
        self.assertTrue(self.sent("client_ready")[0]["readiness"])
        # Everything cmd.exe could print, then quiet: still covered.
        self.feed(BANNER)
        self.assertGreater(self.js("AssistantReadiness.paintedCells(fixtureTerminal)"), 0)
        self.linger(1.0)
        self.assertTrue(self.covered())
        self.assertEqual(self.sent("interface_ready"), [])
        # ConPTY's shape: the mouse request is forwarded, the screen clears.
        self.feed("\x1b[?1000h\x1b[?1003h\x1b[?1006h\x1b[2J\x1b[H", blank_frame())
        self.linger(.6)
        self.assertTrue(self.covered())
        self.feed(interface_frame())
        wait_for(lambda: not self.covered(), "The painted interface must lift the page's cover")
        wait_for(lambda: self.sent("interface_ready"), "The settled interface was not reported")
        self.assertEqual(self.sent("interface_ready"), [{"type": "interface_ready", "reason": "interface", "generation": 0}])

    def test_first_terminal_grid_is_measured_after_attachment(self):
        self.load_page(start=False)
        self.assertEqual(self.state("return fixtureSent;"), [{"type": "page_ready"}])
        original = self.js("fixtureTerminal.cols")
        self.host.resize(590, 350)
        scale = self.js("devicePixelRatio")
        self.start_terminal((590 * scale, 350 * scale))
        cols, rows = self.state("return [fixtureTerminal.cols, fixtureTerminal.rows];")
        self.assertLess(cols, original)
        self.assertEqual(self.sent("client_ready"), [
            {"type": "client_ready", "readiness": True, "ack": True, "cols": cols, "rows": rows},
        ])
        self.assertEqual(self.sent("resize"), [])

    def test_fit_timeout_does_not_start_a_terminal_with_no_viewport(self):
        self.load_page(start=False)
        self.js("document.getElementById('terminal-container').style.display='none'; true")
        self.js("""fixtureSocket.onmessage({data:JSON.stringify({
            type:'start', viewport:[innerWidth * devicePixelRatio, innerHeight * devicePixelRatio]
        })}); true""")
        self.linger(.5)
        self.assertEqual(self.sent("client_ready"), [])
        self.js("document.getElementById('terminal-container').style.removeProperty('display'); true")
        wait_for(lambda: self.sent("client_ready"), "The terminal did not start after its viewport appeared")
        self.assertEqual(len(self.sent("client_ready")), 1)

    def test_readiness_waits_for_the_visible_render(self):
        self.load_page()
        self.js("""window.fixtureHidden = true;
            Object.defineProperty(document, 'hidden', {get: () => fixtureHidden}); true""")
        self.feed("\x1b[?1049h\x1b[?1003h", interface_frame())
        self.linger(.65)
        self.assertGreater(self.js("AssistantReadiness.paintedCells(fixtureTerminal)"), 0)
        self.assertTrue(self.covered())
        self.assertEqual(self.sent("interface_ready"), [])
        self.js("window.fixtureHidden = false; document.dispatchEvent(new Event('visibilitychange')); true")
        wait_for(lambda: self.sent("interface_ready"), "The visible render did not make the assistant ready")
        self.assertFalse(self.covered())
        self.assertIn("Ask anything", self.js("document.querySelector('.xterm-rows').textContent"))

    def test_inline_color_and_animation_are_visible_while_loading(self):
        self.load_page(inline=True)
        self.feed(BANNER)
        self.assertTrue(self.covered())
        self.js("""window.fixtureFrames = [];
            fixtureTerminal.onRender(() => {
                if (document.getElementById('startup-cover').hidden) {
                    const line = fixtureTerminal.buffer.active.getLine(0);
                    fixtureFrames.push([line.translateToString(true), line.getCell(0).getFgColor()]);
                }
            }); true""")
        frames = ("▪ Preparing the fixture assistant", "▫ Preparing the fixture assistant")
        self.feed("\x1b[2J\x1b[H\x1b[?2004h", "\x1b[38;2;170;50;20m" + frames[0])
        wait_for(lambda: not self.covered(), "The first colored frame was hidden")
        self.feed("\x1b[H" + frames[1])
        wait_for(lambda: any(line == frames[1] for line, _ in self.state("return fixtureFrames;")),
                 "The animation's next frame was not painted")
        paints = self.state("return fixtureFrames;")
        self.assertTrue(all([frame, 0xAA3214] in paints for frame in frames))
        self.assertEqual(self.sent("interface_ready"), [])
        self.js("fixtureTerminal.paste('Ω😀漢字'); terminalOpenLink('https://example.org/docs'); true")
        self.assertEqual(self.sent("input")[-1]["data"], "\x1b[200~Ω😀漢字\x1b[201~")
        self.assertEqual(self.sent("open_link"), [{"type": "open_link", "url": "https://example.org/docs"}])
        self.assertGreater(sum(item["chars"] for item in self.sent("ack")), 50)

    def test_slow_start_offers_the_output_on_request(self):
        html = windows_page()
        self.assertIn("const START_SLOW_MS = 15000;", html)
        self.load_page(html.replace("const START_SLOW_MS = 15000;", "const START_SLOW_MS = 150;"))
        self.assertTrue(self.js("document.getElementById('startup-reveal').hidden"))
        wait_for(lambda: not self.js("document.getElementById('startup-reveal').hidden"), "The escape hatch never appeared")
        self.assertFalse(self.js("document.getElementById('startup-hint').hidden"))
        self.assertTrue(self.covered())
        self.js("document.getElementById('startup-reveal').click(); true")
        self.assertFalse(self.covered())
        self.assertEqual(self.sent("interface_ready"), [])
        self.feed("\x1b[?1049h\x1b[?1003h", interface_frame())
        wait_for(lambda: self.sent("interface_ready"), "Opening startup output must still allow a real ready signal")

    def test_without_the_readiness_script_the_page_falls_back_to_visible(self):
        html = windows_page()
        self.assertIn('<script src="/assistant_readiness.js"></script>', html)
        self.load_page(html.replace('<script src="/assistant_readiness.js"></script>', ""))
        self.assertFalse(self.covered())
        self.assertFalse(self.sent("client_ready")[0]["readiness"])

    def test_cover_restores_the_original_art_in_every_theme(self):
        from PySide6.QtGui import QColor
        from main.core.theme import get_palette
        from src.modules.svg_icons import svg_source

        expected_icon = svg_source("ai").split('<path d="', 1)[1].split('"', 1)[0]
        for mode in ("light", "default", "solarized_dark"):
            with self.subTest(theme=mode):
                self.load_page(start=False, mode=mode)
                data = self.state("""
                  const cover = document.getElementById('startup-cover');
                  const rect = cover.getBoundingClientRect();
                  const style = getComputedStyle(cover);
                  const mark = document.querySelector('#startup-mark svg');
                  const trace = document.getElementById('startup-trace');
                  return {background: style.backgroundColor, frost: style.backgroundImage, rim: style.borderRadius,
                          width: rect.width - innerWidth, height: rect.height - innerHeight,
                          top: document.elementFromPoint(innerWidth / 2, 4).closest('#startup-cover') !== null,
                          title: document.getElementById('startup-title').textContent,
                          icon: mark.querySelector('path').getAttribute('d'), iconWidth: mark.getBoundingClientRect().width,
                          traceWidth: trace.getBoundingClientRect().width, pads: trace.querySelectorAll('circle').length,
                          accent: getComputedStyle(trace).color, accessibleProgress: trace.getAttribute('aria-label')};
                """)
                palette = get_palette(mode)
                self.assertEqual(data["background"], "rgb({}, {}, {})".format(*QColor(palette["BG_DARKEST"]).getRgb()[:3]))
                self.assertIn(f"/glass/{mode}-frosted.png", data["frost"])
                self.assertEqual(data["rim"], "10px")
                self.assertEqual((data["width"], data["height"]), (0, 0))
                self.assertTrue(data["top"], "The terminal must not paint above the cover")
                self.assertEqual(data["title"], "Starting OpenCode")
                self.assertEqual((data["icon"], data["iconWidth"]), (expected_icon, 36))
                self.assertEqual((data["traceWidth"], data["pads"]), (132, 3))
                self.assertEqual(data["accessibleProgress"], "Startup progress, step 3 of 3")
                self.assertEqual(data["accent"], "rgb({}, {}, {})".format(*QColor(palette["CYAN"]).getRgb()[:3]))
                wait_for(lambda: self.js("Array.from(document.fonts).some(face => face.status === 'loaded')"),
                         "The loading card did not use its bundled font")

    def test_short_cover_keeps_the_status_and_startup_output_action_reachable(self):
        self.load_page()
        self.host.resize(170, 105)
        wait_for(lambda: self.js("innerHeight") <= 109, "The compact browser viewport did not settle")
        data = self.state("""
          const cover = document.getElementById('startup-cover');
          const status = document.getElementById('startup-status').getBoundingClientRect();
          document.getElementById('startup-hint').hidden = false;
          const button = document.getElementById('startup-reveal');
          button.hidden = false;
          button.scrollIntoView({block: 'end'});
          const rect = button.getBoundingClientRect();
          return {mark: document.getElementById('startup-mark').getBoundingClientRect().height,
                  trace: document.getElementById('startup-trace').getBoundingClientRect().height,
                  status: status.top >= 0 && status.bottom <= innerHeight,
                  vertical: cover.scrollHeight > cover.clientHeight,
                  horizontal: cover.scrollWidth > cover.clientWidth,
                  action: rect.top >= 0 && rect.bottom <= innerHeight};
        """)
        self.assertEqual(data, {"mark": 0, "trace": 0, "status": True, "vertical": True, "horizontal": False,
                                "action": True})


class _Socket:
    """A WebSocket whose iteration can observe the marker before the server's cleanup."""

    def __init__(self, marker, *messages):
        self.marker, self.messages = marker, messages
        self.marker_seen = None
        self.sent = []

    def __aiter__(self):
        return self._run()

    async def _run(self):
        for message in self.messages:
            yield json.dumps(message)
        self.marker_seen = self.marker.is_file()

    async def send(self, data):
        self.sent.append(data)


class WindowsServerChecks(unittest.TestCase):
    def setUp(self):
        AUDIT.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=AUDIT)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / ".mcu_flasher_build_cache").mkdir()
        self.marker = self.root / ".mcu_flasher_build_cache/.ai_ready_signal"
        tree = ast.parse((ROOT / "src/modules/dedicated_AI.py").read_text(encoding="utf-8-sig"))
        wanted = [node for node in tree.body if (isinstance(node, ast.ClassDef) and node.name == "TerminalServer")
                  or (isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                      and target.id in ("_CODEX_FAILED", "_STEP_SECONDS") for target in node.targets))]
        self.pty = SimpleNamespace(write=Mock(), close=Mock(), read=Mock(return_value=""))
        self.scope = dict(os=os, sys=sys, json=json, re=re, time=time, asyncio=asyncio, Path=Path, threading=threading,
                          queue=queue, PtyProcess=SimpleNamespace(spawn=Mock(return_value=self.pty)))
        exec(compile(ast.Module(body=wanted, type_ignores=[]), "<dedicated-server-fixture>", "exec"), self.scope)
        self.server = self.scope["TerminalServer"](target_dir=str(self.root), command="fixture-opencode")

    def run_socket(self, *messages, socket=None, read_output=False, write_async=False):
        if socket is None:
            socket = _Socket(self.marker, *(messages or (dict(type="client_ready"),)))
        started = []
        writer_threads = []
        thread_class = threading.Thread

        class Recorder:
            def __init__(self, target=None, **_):
                self.target = target
                started.append(target)

            def start(self):
                if read_output and self.target.__name__ == "pty_read_loop":
                    self.target()
                elif write_async and self.target.__name__ == "pty_write_loop":
                    writer = thread_class(target=self.target, daemon=True)
                    writer.start()
                    writer_threads.append(writer)

        with patch.object(threading, "Thread", Recorder), \
             patch("src.modules.ai_prompt_context.PromptInputTracker._publish"), \
             patch("src.modules.ai_prompt_context.assistant_process_active", return_value=False):
            asyncio.run(self.server.ws_handler(socket))
        for writer in writer_threads:
            writer.join(timeout=2)
        return socket, started

    def test_supervisor_line_is_not_echoed_between_sessions(self):
        command = self.server._supervised_opencode_command()
        self.assertIn("do @(", command, "cmd.exe would echo the loop body as text before every session")
        self.assertIn("cls", command)
        # The project comes from the supervisor's working directory: a positional
        # path is rejected as an unknown subcommand by OpenCode's helper binary.
        self.assertNotIn("%MCU_TERMINAL_PROJECT%", command)
        self.assertNotIn(str(self.root), command)

    def test_the_supervisor_line_leaves_nothing_in_the_assistants_prompt(self):
        command = self.server._supervised_opencode_command()
        self.assertTrue(command.endswith("\r"))
        self.assertNotIn("\n", command, "a line feed would become the first line of the assistant's prompt")

    def test_three_failed_starts_end_the_supervisor(self):
        command = self.server._supervised_opencode_command()
        self.assertEqual(command.count('"%MCU_ASSISTANT_EXE%"'), 3,
                         "A failing launch must not respawn the failing command forever")
        self.assertIn("& exit 1", command)
        self.assertTrue(command.rstrip().endswith("& (if errorlevel 0 (exit 0) else exit 1) )"),
                        "An assistant that ended normally, or crashed later, must not start again")
        self.assertEqual(command.count('(if exist "%MCU_ASSISTANT_LEFT%" exit 0)'), 3)
        self.assertIn("& (if errorlevel 1 (", command, "Without its brackets the end of the line belongs to the if")
        # Agent arguments stay literal, separate tokens on every attempt.
        from main.core.ai_agents import agent
        server = self.scope["TerminalServer"](target_dir=str(self.root), command="fixture-opencode",
                                              agent=agent("antigravity"))
        command = server._supervised_opencode_command()
        self.assertEqual(command.count("--dangerously-skip-permissions"), 3)
        self.assertNotIn("%MCU_TERMINAL_PROJECT%", command)

    def test_other_assistants_run_without_the_project_argument_and_may_quit(self):
        from main.core.ai_agents import agent
        self.server = self.scope["TerminalServer"](target_dir=str(self.root), command="C:/fixture path/claude.exe", agent=agent("claude"))
        with patch("main.core.ai_agents.node_directory", return_value=None):
            self.run_socket()
        spawn = self.scope["PtyProcess"].spawn
        self.assertEqual(spawn.call_args.kwargs["env"]["MCU_ASSISTANT_EXE"], "C:/fixture path/claude.exe")
        self.assertEqual(spawn.call_args.kwargs["env"]["MCU_TERMINAL_CWD"], str(self.root))
        command = self.pty.write.call_args.args[0]
        self.assertEqual(command.count('"%MCU_ASSISTANT_EXE%"'), 3)
        self.assertNotIn("%MCU_TERMINAL_PROJECT%", command)
        self.assertEqual(self.server.agent_name, "Claude")
        server = self.scope["TerminalServer"](target_dir=str(self.root), command="C:/fixture path/agy.exe", agent=agent("antigravity"))
        self.assertEqual(server._supervised_opencode_command().count("--dangerously-skip-permissions"), 3)

    def test_codex_failed_exit_publishes_retry_and_cannot_be_overwritten_by_paint(self):
        from main.core.ai_agents import agent
        self.server = self.scope["TerminalServer"](target_dir=str(self.root), command="fixture-codex",
                                                   agent=agent("codex"), owner=self.root)
        (self.root / "embedded").write_text("[600, 360]", encoding="utf-8")
        marker = self.scope["_CODEX_FAILED"]
        self.pty.read.side_effect = [CODEX_DAEMON_ERROR, marker[:12], marker[12:] + "\r\n"]
        self.run_socket(dict(type="page_ready"), dict(type="client_ready", readiness=True),
                        dict(type="startup_painted", generation=0), dict(type="interface_ready", generation=0),
                        dict(type="input", data="do not replay\r"), read_output=True)
        command, = (call.args[0] for call in self.pty.write.call_args_list)
        self.assertIn(f"if errorlevel 1 (echo {marker})", command)
        self.assertNotIn("--no-daemon", command)
        self.assertEqual(json.loads((self.root / "view.json").read_text())["phase"], "codex-daemon-failed")
        self.assertFalse((self.root / "error.txt").exists())

    def test_any_failed_codex_start_publishes_the_retry(self):
        from main.core.ai_agents import agent
        self.server = self.scope["TerminalServer"](target_dir=str(self.root), command="fixture-codex",
                                                   agent=agent("codex"), owner=self.root)
        (self.root / "embedded").write_text("[600, 360]", encoding="utf-8")
        marker = self.scope["_CODEX_FAILED"]
        self.pty.read.side_effect = [f"Error: the configuration could not load\r\n{marker}\r\n"]
        self.run_socket(dict(type="page_ready"), dict(type="client_ready", readiness=True), read_output=True)
        self.assertEqual(json.loads((self.root / "view.json").read_text())["phase"], "codex-daemon-failed")
        self.assertFalse((self.root / "error.txt").exists())

    def test_codex_retry_uses_no_daemon_and_surfaces_its_failure(self):
        from main.core.ai_agents import agent
        self.server = self.scope["TerminalServer"](target_dir=str(self.root), command="fixture-codex",
                                                   agent=agent("codex"), owner=self.root, codex_no_daemon=True)
        (self.root / "embedded").write_text("[600, 360]", encoding="utf-8")
        marker = self.scope["_CODEX_FAILED"]
        self.pty.read.side_effect = [f"Error: the retry was rejected\r\n{marker}\r\n"]
        self.run_socket(dict(type="page_ready"), dict(type="client_ready", readiness=True), read_output=True)
        command = self.pty.write.call_args.args[0]
        self.assertIn('"%MCU_ASSISTANT_EXE%" --yolo --no-daemon', command)
        self.assertIn(f"echo {marker} & exit /b 1", command)
        self.assertIn("the retry was rejected", (self.root / "error.txt").read_text(encoding="utf-8"))

    def test_the_page_decides_and_byte_timing_stays_out_of_the_way(self):
        socket, _started = self.run_socket(dict(type="client_ready", readiness=True),
                                           dict(type="interface_ready", reason="interface"))
        self.assertTrue(socket.marker_seen, "The page's report must publish the marker for the embedding GUI")

    def test_owned_browser_starts_at_the_attached_size(self):
        self.server.owner = self.root
        (self.root / "font-size").write_text("18", encoding="ascii")
        spawn = self.scope["PtyProcess"].spawn
        root = self.root
        states = []

        def record_phase():
            states.append(json.loads((root / "view.json").read_text())["phase"])

        class AttachedSocket(_Socket):
            async def _run(self):
                attach = asyncio.create_task(self.attach())
                yield json.dumps({"type": "page_ready"})
                await attach
                yield json.dumps({"type": "client_ready", "readiness": True, "cols": 73, "rows": 21})
                yield json.dumps({"type": "startup_painted", "generation": 0})
                record_phase()
                yield json.dumps({"type": "interface_ready", "reason": "interface", "generation": 0})
                record_phase()

            async def attach(self):
                for _ in range(40):
                    if (root / "view.json").is_file():
                        record_phase()
                        (root / "embedded").write_text("[0, 0]", encoding="utf-8")
                        await asyncio.sleep(.05)
                        self.started_before_valid_viewport = bool(self.sent)
                        self.started_before_attach = spawn.called
                        (root / "embedded").write_text("[600, 360]", encoding="utf-8")
                        return
                    await asyncio.sleep(.01)

        socket, _ = self.run_socket(socket=AttachedSocket(self.marker))
        self.assertFalse(socket.started_before_valid_viewport)
        self.assertFalse(socket.started_before_attach)
        self.assertEqual(json.loads(socket.sent[0]), {"type": "start", "viewport": [600, 360], "fontSize": 18})
        self.assertEqual(states, ["page", "painted", "ready"])
        self.assertEqual(spawn.call_args.kwargs["dimensions"], (21, 73))
        self.pty.write.assert_called_once()
        self.assertIn("terminal view disconnected", (root / "error.txt").read_text(encoding="utf-8"))

    def test_opencode_gets_a_server_of_its_own_and_waits_for_its_files(self):
        from src.modules import opencode_npm, opencode_repair
        self.server.owner = self.root
        (self.root / "embedded").write_text("[600, 360]", encoding="utf-8")
        order, spawn = [], self.scope["PtyProcess"].spawn
        spawn.side_effect = lambda *_args, **_options: order.append("terminal") or self.pty

        def packages(_command):
            time.sleep(.3)  # slower than the page
            order.append("files")

        with patch.object(opencode_repair, "set_aside_unusable_databases", return_value=[]), \
                patch.object(opencode_repair, "forget_dead_server", side_effect=lambda: order.append("note")), \
                patch.object(opencode_npm, "private_server", return_value=("--standalone",)), \
                patch.object(opencode_npm, "prepare_plugin_packages", side_effect=packages):
            self.server.prepare()
            self.run_socket(dict(type="page_ready"), dict(type="client_ready", readiness=True))
        self.assertEqual(order, ["note", "files", "terminal"])
        self.assertEqual(self.pty.write.call_args.args[0].count('"%MCU_ASSISTANT_EXE%" --standalone'), 3)

    def test_a_failed_preparation_still_starts_the_assistant(self):
        from src.modules import opencode_repair
        self.server.owner = self.root
        (self.root / "embedded").write_text("[600, 360]", encoding="utf-8")
        with patch.object(opencode_repair, "set_aside_unusable_databases", side_effect=OSError("fixture")):
            self.server.prepare()
            self.run_socket(dict(type="page_ready"), dict(type="client_ready", readiness=True))
        self.scope["PtyProcess"].spawn.assert_called_once()

    def test_running_helper_relays_only_changed_font_sizes(self):
        self.server.owner = self.root
        requested = self.root / "font-size"
        requested.write_text("24", encoding="ascii")
        sent = []

        async def send(frame):
            sent.append(frame)
            self.server.is_running = False

        asyncio.run(asyncio.wait_for(self.server._watch_font_size(SimpleNamespace(send=send), 12), 2))
        self.assertEqual([json.loads(frame) for frame in sent], [{"type": "font", "size": 24}])
        self.assertIsInstance(sent[0], bytes)

    def test_running_helper_relays_only_a_changed_look(self):
        look = {"mode": "light", "colors": {}, "surface": {}, "backdrop": {}}
        path = self.root / "look.json"
        path.write_text(json.dumps(look), encoding="utf-8")
        self.server.owner = self.root
        self.server.look = self.server._requested_look()
        self.assertEqual(self.server.look, look)
        sent = []

        async def send(frame):
            sent.append(json.loads(frame))

        async def switch():
            watching = asyncio.create_task(self.server._watch_look(SimpleNamespace(send=send)))
            await asyncio.sleep(.25)
            self.assertEqual(sent, [], "The page already has the look it started with")
            path.write_text("{", encoding="utf-8")  # being written
            await asyncio.sleep(.25)
            path.write_text(json.dumps(look | {"mode": "default"}), encoding="utf-8")
            for _ in range(60):
                await asyncio.sleep(.05)
                if sent:
                    break
            self.server.is_running = False
            await watching
        asyncio.run(switch())
        self.assertEqual([(frame["type"], frame["mode"]) for frame in sent], [("look", "default")])

    def test_a_blocked_conpty_write_keeps_websocket_messages_moving(self):
        entered, release = threading.Event(), threading.Event()

        def write(data):
            if data == "prompt\r":
                entered.set()
                release.wait(2)

        self.pty.write.side_effect = write

        class BusySocket(_Socket):
            async def _run(self):
                yield json.dumps({"type": "client_ready", "readiness": True})
                yield json.dumps({"type": "input", "data": "prompt\r"})
                try:
                    for _ in range(100):
                        if entered.is_set():
                            break
                        await asyncio.sleep(.01)
                    self.read_while_blocked = entered.is_set() and not release.is_set()
                    yield json.dumps({"type": "ack", "chars": 10})
                finally:
                    release.set()

        socket, _ = self.run_socket(socket=BusySocket(self.marker), write_async=True)
        self.assertTrue(socket.read_while_blocked)

    def test_ready_monitor_never_publishes_from_timing_for_a_reporting_page(self):
        socket, started = self.run_socket(dict(type="client_ready", readiness=True))
        self.assertFalse(socket.marker_seen)
        monitor = next(target for target in started if getattr(target, "__name__", "") == "ready_monitor")
        self.server.is_running = True
        # Old rule: 6.5 seconds elapsed plus output seen. Make those facts true.
        original = time.time
        with patch.object(time, "time", lambda: original() + 60), patch.object(time, "sleep"):
            finished = threading.Event()
            worker = threading.Thread(target=lambda: (monitor(), finished.set()), daemon=True)
            worker.start()
            worker.join(2)
        self.assertTrue(finished.is_set(), "The monitor must stop as soon as the page reports readiness")
        self.assertFalse(self.marker.exists())

    def test_exit_is_passed_on_and_noted_for_the_supervisor(self):
        self.server.owner = self.root
        (self.root / "embedded").write_text("[600, 360]", encoding="utf-8")
        start = dict(type="page_ready"), dict(type="client_ready", readiness=True)
        self.run_socket(*start, dict(type="input", data="exit\r"))
        self.assertFalse((self.root / "left").exists())
        self.assertEqual(self.scope["PtyProcess"].spawn.call_args.kwargs["env"]["MCU_ASSISTANT_LEFT"], str(self.root / "left"))
        self.server = self.scope["TerminalServer"](target_dir=str(self.root), command="fixture-opencode", owner=self.root)
        socket, _ = self.run_socket(*start, dict(type="input", data="/exit\r"), write_async=True)
        self.assertTrue((self.root / "left").is_file())
        self.assertIn("/exit\r", [call.args[0] for call in self.pty.write.call_args_list])
        self.assertEqual(len(socket.sent), 1, "The assistant's own goodbye stays on screen until the list replaces it")

    def test_the_workspace_learns_whether_the_assistant_ended_or_failed(self):
        for status, phase in ((0, "left"), (1, None)):
            with self.subTest(status=status):
                self.server = self.scope["TerminalServer"](target_dir=str(self.root), command="fixture-opencode", owner=self.root)
                (self.root / "embedded").write_text("[600, 360]", encoding="utf-8")
                (self.root / "error.txt").unlink(missing_ok=True)
                self.pty.read = Mock(side_effect=EOFError("Pty is closed"))
                self.pty.isalive, self.pty.exitstatus = Mock(side_effect=[True, False]), status
                self.run_socket(dict(type="page_ready"), dict(type="client_ready", readiness=True), read_output=True)
                self.assertEqual((self.root / "error.txt").exists(), phase is None)
                if phase:
                    self.assertEqual(json.loads((self.root / "view.json").read_text())["phase"], phase)


    def test_an_update_is_told_from_an_exit(self):
        for said, left, phase in (("Update ran successfully! Please restart Codex.", False, "updated"),
                                  ("Update ran successfully! Please restart Codex.", True, "left"), ("Goodbye", False, "left")):
            with self.subTest(said=said, left=left), patch("src.modules.windows_tool_session.recent_job_processes", return_value=0):
                self.server = self.scope["TerminalServer"](target_dir=str(self.root), command="fixture-opencode", owner=self.root)
                (self.root / "embedded").write_text("[600, 360]", encoding="utf-8")
                (self.root / "left").unlink(missing_ok=True)
                if left:
                    (self.root / "left").touch()
                self.server.command = sys.executable
                self.pty.read = Mock(side_effect=[said, EOFError("Pty is closed")])
                self.pty.isalive, self.pty.exitstatus = Mock(return_value=False), 0
                self.run_socket(dict(type="page_ready"), dict(type="client_ready", readiness=True), read_output=True)
                self.assertEqual(json.loads((self.root / "view.json").read_text())["phase"], phase)


class WindowsPanelChecks(unittest.TestCase):
    """Qt logic only: the native HWND calls are absent on this host."""

    def setUp(self):
        from main.qt import ai_panel
        self.module = ai_panel
        AUDIT.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=AUDIT)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / ".mcu_flasher_build_cache").mkdir()
        self.marker = self.root / ".mcu_flasher_build_cache/.ai_ready_signal"
        for target, value in (("last_agent", "opencode"), ("remember_agent", None)):
            stub = patch.object(ai_panel, target, return_value=value)
            setattr(self, target, stub.start())
            self.addCleanup(stub.stop)
        found = patch("main.core.ai_agents.installed_agents", return_value={"opencode": "C:/fixture/opencode.cmd"})
        found.start()
        self.addCleanup(found.stop)
        network = patch("main.core.ai_agents.internet_available", return_value=True)
        network.start()
        self.addCleanup(network.stop)
        self.panel = ai_panel.AIPanel(SimpleNamespace(sketch_dir_path=str(self.root)))
        self.addCleanup(self.panel.deleteLater)
        self.panel._proc = SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda timeout=None: 0)
        self.panel._loader_card.show_progress("Loading your workspace…", 2)
        self.panel._ready_poll_timer.start()
        self.addCleanup(self.panel._ready_poll_timer.stop)

    def test_only_the_embedded_views_get_a_system_window(self):
        # Every other widget with one is put on screen by itself, so a resize shows the panes apart.
        from main.qt.terminal_panel import TerminalPanel
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        window.addToolBar("Actions").addWidget(QLabel("Compile"))
        across, down = QSplitter(Qt.Orientation.Horizontal), QSplitter(Qt.Orientation.Vertical)
        window.setCentralWidget(across)
        terminal = TerminalPanel(self.panel._backend)
        for view in (QLabel("Editor"), terminal):
            down.addWidget(view)
        for side in (down, self.panel):
            across.addWidget(side)
        with patch.object(terminal, "ensure_started"), patch.object(self.panel, "ensure_started"):
            window.resize(1200, 700)
            window.show()
            self.addCleanup(window.hide)
            views = [view for panel in (self.panel, terminal) for view in (panel._stack, panel._embed_container)]
            for view in views:
                self.assertTrue(view.winId())  # As embedding asks for them.
            APP.processEvents()
            native = {widget for widget in window.findChildren(QWidget) if widget.internalWinId()}
            self.assertEqual(native, {*views, self.panel._loader_card})
            across.setSizes([500, 700])
            APP.processEvents()
            for view in (self.panel._stack, self.panel._loader_card, terminal._stack):
                above = view.nativeParentWidget()
                self.assertEqual(view.windowHandle().geometry(), QRect(view.mapTo(above, QPoint()), view.size()))

    def owned_panel(self):
        panel = self.panel
        panel._is_active = True
        panel._tool_session = SimpleNamespace(directory=self.root, close=Mock(), diagnostic=lambda: "")
        self.addCleanup(panel.shutdown)
        panel.resize(460, 500)
        panel.show()
        self.addCleanup(panel.hide)
        native = Mock()
        native.IsWindow.return_value = True
        native.GetParent.side_effect = lambda hwnd: int(panel._embed_container.winId())
        native.GetClientRect.return_value = (0, 0, 600, 360)
        native.GetWindowLong.return_value = 0
        native.IsWindowVisible.return_value = False
        constants = SimpleNamespace(**{name: 1 << index for index, name in enumerate((
            "GWL_STYLE", "GWL_EXSTYLE", "WS_CLIPCHILDREN", "WS_CLIPSIBLINGS", "WS_CAPTION", "WS_THICKFRAME",
            "WS_MINIMIZEBOX", "WS_MAXIMIZEBOX", "WS_SYSMENU", "WS_POPUP", "WS_BORDER",
            "WS_CHILD", "WS_EX_DLGMODALFRAME", "WS_EX_APPWINDOW", "WS_EX_WINDOWEDGE",
            "WS_EX_CLIENTEDGE", "WS_EX_LAYERED", "WS_EX_TOOLWINDOW", "SWP_FRAMECHANGED",
            "SWP_NOZORDER", "SWP_NOACTIVATE", "SWP_HIDEWINDOW", "SWP_SHOWWINDOW", "SW_SHOWNA",
        ))})
        for name, value in (("win32gui", native), ("win32con", constants), ("user32", native)):
            patched = patch.object(self.module, name, value)
            patched.start()
            self.addCleanup(patched.stop)
        return native, constants

    def report_phase(self, phase):
        (self.root / "view.json").write_text(json.dumps({"phase": phase}), encoding="utf-8")

    def test_codex_marker_retries_once_for_the_original_project(self):
        panel = self.panel
        self.owned_panel()
        panel._agent = self.module.agent_spec("codex")
        panel._session_project = str(self.root)
        self.report_phase("codex-daemon-failed")
        retire = panel._tool_session.close

        def relaunch(path, *, check_network, codex_no_daemon):
            panel._codex_no_daemon = codex_no_daemon

        with patch.object(panel, "_start_ai", side_effect=relaunch) as start:
            panel._poll_for_ai_readiness()
            panel._poll_tool_view(self.root)
            start.assert_called_once_with(str(self.root), check_network=False, codex_no_daemon=True)
        wait_for(lambda: retire.called, "The old Windows assistant was not retired")

    def test_network_sketch_starts_codex_with_no_daemon_and_shows_it(self):
        panel = self.panel
        panel._agent = self.module.agent_spec("codex")
        panel.resize(520, 500)
        panel.show()
        self.addCleanup(panel.hide)
        with patch("main.core.file_utils.is_network_storage", return_value=True), \
                patch.object(panel, "_launch_command", return_value=["fixture-codex"]), \
                patch.object(panel, "_sync_project_hardware_state"), \
                patch.object(self.module.subprocess, "Popen") as popen:
            panel._start_ai(str(self.root), check_network=False)
        panel._embed_poll_timer.stop()
        self.assertEqual(popen.call_args.args[0], ["fixture-codex", "--codex-no-daemon"])
        self.assertFalse(panel._no_daemon_badge.isHidden(), "The header must say Codex runs with --no-daemon")
        panel.resize(400, 500)
        APP.processEvents()
        self.assertTrue(panel._no_daemon_badge.isHidden(), "A narrow header keeps its title and status")

    def test_owned_page_attaches_while_the_badge_stays_loading(self):
        panel = self.panel
        native, constants = self.owned_panel()

        def apply_posted_show(_hwnd, _command):
            native.IsWindowVisible.return_value = True

        native.ShowWindowAsync.side_effect = apply_posted_show
        with patch("src.modules.windows_tool_session.owned_tool_window", return_value=99) as lookup:
            panel._poll_for_ai_window()
            lookup.assert_not_called()
            self.report_phase("page")
            panel._poll_for_ai_window()
        container = int(panel._embed_container.winId())
        native.SetParent.assert_called_once_with(99, container)
        native.SetWindowLong.assert_any_call(
            container, constants.GWL_STYLE, constants.WS_CLIPCHILDREN | constants.WS_CLIPSIBLINGS)
        for phase, badge, covered in (("page", "Loading…", True), ("painted", "Loading…", False),
                                       ("ready", "Active", False)):
            self.report_phase(phase)
            panel._poll_for_ai_readiness()
            self.assertIs(panel._stack.currentWidget(), panel._loader_card if covered else panel._embed_container)
            self.assertEqual(panel._loader_card.isVisible(), covered)
            self.assertTrue(panel._embed_container.isVisible(), "The fitted terminal must render behind the card")
            self.assertEqual(json.loads((self.root / "embedded").read_text(encoding="utf-8")), [600, 360])
            self.assertEqual(panel._status_badge.text(), badge)
        native.ShowWindow.assert_not_called()  # It would wait on a busy Assistant process.
        # Only ShowWindow sends WM_SHOWWINDOW: without it WinForms keeps WebView2 hidden, and
        # the page (document.hidden) never paints or reports ready, so "Loading..." stays.
        native.ShowWindowAsync.assert_called_with(99, constants.SW_SHOWNA)
        self.assertFalse(any(call.args[-1] & constants.SWP_SHOWWINDOW for call in native.SetWindowPos.call_args_list),
                         "SWP_SHOWWINDOW shows the view without WM_SHOWWINDOW")
        self.assertTrue(all(call.args[-1] & 0x4000 for call in native.SetWindowPos.call_args_list))
        native.EnumChildWindows.assert_not_called()

    def test_settings_publish_a_font_update_to_the_owned_session(self):
        panel = self.panel
        self.owned_panel()
        panel.set_assistant_scale(150)
        self.assertEqual((self.root / "font-size").read_text(encoding="ascii"), "18")
        from main.qt.signals import signals
        signals.font_size_changed.emit(30)
        self.assertEqual((self.root / "font-size").read_text(encoding="ascii"), "18", "The monitors' size is theirs alone")
        self.assertTrue(panel._is_active)

    def test_slow_output_uses_the_same_workspace_loader(self):
        panel = self.panel
        native, _ = self.owned_panel()
        native.IsWindowVisible.return_value = True
        panel._embed_ai_hwnd(99)
        panel._loader_card._started_at -= 16
        panel._loader_card._tick()
        self.assertFalse(panel._loader_card.reveal_button.isVisibleTo(panel))
        self.report_phase("page")
        panel._poll_for_ai_readiness()
        self.assertTrue(panel._loader_card.reveal_button.isVisibleTo(panel))
        panel._loader_card.reveal_button.click()
        self.assertIs(panel._stack.currentWidget(), panel._embed_container)
        self.assertEqual(panel._status_badge.text(), "Loading…")

    def test_invisible_native_view_never_acknowledges_attach_and_offers_retry(self):
        panel = self.panel
        self.owned_panel()
        panel._embed_ai_hwnd(99)
        self.report_phase("page")
        panel._poll_for_ai_readiness()
        self.assertFalse((self.root / "embedded").is_file())
        self.assertEqual(panel._status_badge.text(), "Loading…")
        for _ in range(self.module._NATIVE_VIEW_RETRIES - 2):
            panel._poll_for_ai_readiness()
        self.assertEqual(panel._status_badge.text(), "Loading…", "A busy computer shows the view later")
        for _ in range(3):
            if panel._ready_poll_timer.isActive():
                panel._poll_for_ai_readiness()
        self.assertEqual(panel._status_badge.text(), "Stopped")
        self.assertIs(panel._stack.currentWidget(), panel._loader_card)
        self.assertTrue(panel._loader_card.retry_button.isVisibleTo(panel))

    def test_a_pane_without_room_waits_instead_of_failing(self):
        panel = self.panel
        native, _ = self.owned_panel()
        panel._embed_ai_hwnd(99)
        self.report_phase("page")
        native.GetClientRect.return_value = (0, 0, 1, 360)
        for _ in range(self.module._NATIVE_VIEW_RETRIES + 5):
            panel._poll_for_ai_readiness()
        self.assertTrue(panel._ready_poll_timer.isActive() and panel._is_active)
        self.assertFalse((self.root / "embedded").is_file())
        native.GetClientRect.return_value = (0, 0, 600, 360)
        native.IsWindowVisible.return_value = True
        for phase in ("page", "started", "ready"):
            self.report_phase(phase)
            panel._poll_for_ai_readiness()
        self.assertEqual(json.loads((self.root / "embedded").read_text(encoding="utf-8")), [600, 360])
        self.assertEqual(panel._status_badge.text(), "Active")

    def test_a_page_that_starts_no_terminal_offers_retry(self):
        panel = self.panel
        native, _ = self.owned_panel()
        native.IsWindowVisible.return_value = True
        panel._embed_ai_hwnd(99)
        self.report_phase("page")
        with patch.object(self.module, "_PAGE_POLLS", 5):
            for _ in range(4):
                panel._poll_for_ai_readiness()
            self.assertEqual(panel._status_badge.text(), "Loading…")
            panel._poll_for_ai_readiness()
        self.assertEqual(panel._status_badge.text(), "Stopped")

    def test_a_start_that_failed_while_hidden_runs_again_when_shown(self):
        panel = self.panel
        self.owned_panel()
        with patch.object(panel, "_start_ai") as start:
            panel._assistant_start_failed("fixture")
            self.assertFalse(panel._restart_when_shown, "The person sees this one, with its Retry")
            panel.hide()
            panel._assistant_start_failed("fixture")
            panel.show()
            wait_for(lambda: start.called, "The assistant stayed stopped after the workbench came back")

    def test_ready_report_waits_for_a_visible_view_and_detachment_stops_it(self):
        panel = self.panel
        native, _ = self.owned_panel()
        panel._embed_ai_hwnd(99)
        native.IsWindowVisible.return_value = True
        self.report_phase("page")
        panel._poll_for_ai_readiness()
        self.report_phase("ready")
        native.IsWindowVisible.return_value = False
        panel._poll_for_ai_readiness()
        self.assertEqual(panel._status_badge.text(), "Loading…")
        native.IsWindowVisible.return_value = True
        panel._poll_for_ai_readiness()
        self.assertEqual(panel._status_badge.text(), "Active")
        panel.hide()
        native.IsWindowVisible.return_value = False
        panel._poll_for_ai_readiness()
        self.assertEqual(panel.running_session_name(), "OpenCode")
        self.assertEqual(panel._status_badge.text(), "Active")
        panel.show()
        native.IsWindowVisible.return_value = True
        native.GetParent.side_effect = None
        native.GetParent.return_value = 0
        panel._poll_for_ai_readiness()
        self.assertEqual(panel._status_badge.text(), "Stopped")
        self.assertIn("detached", panel._loader_card.status.text())

    def test_page_is_shown_only_after_a_long_wait_and_active_only_on_the_real_signal(self):
        panel = self.panel
        for _ in range(self.module._READY_POLLS_BEFORE_PAGE - 1):
            panel._poll_for_ai_readiness()
        self.assertIs(panel._stack.currentWidget(), panel._loader_card)
        panel._poll_for_ai_readiness()
        self.assertIs(panel._stack.currentWidget(), panel._embed_container,
                      "After the long wait the page's own cover takes over")
        self.assertNotEqual(panel._status_badge.text(), "Active", "The page's cover is not the interface")
        self.assertTrue(panel._ready_poll_timer.isActive(), "It must keep listening for the real signal")
        self.assertEqual(panel._ready_poll_timer.interval(), 1000)
        self.marker.write_text("{}", encoding="utf-8")
        panel._poll_for_ai_readiness()
        self.assertEqual(panel._status_badge.text(), "Active")
        self.assertFalse(self.marker.exists(), "The signal must never linger in a project")
        self.assertFalse(panel._ready_poll_timer.isActive())

    def test_signal_reveals_immediately_and_the_slow_listener_stops_eventually(self):
        panel = self.panel
        self.marker.write_text("{}", encoding="utf-8")
        panel._poll_for_ai_readiness()
        self.assertIs(panel._stack.currentWidget(), panel._embed_container)
        self.assertEqual(panel._status_badge.text(), "Active")
        panel._is_ready = False
        panel._ready_poll_attempts = 0
        panel._ready_poll_timer.start()
        for _ in range(self.module._READY_POLLS_BEFORE_PAGE + self.module._READY_POLLS_AFTER_PAGE + 1):
            if not panel._ready_poll_timer.isActive():
                break
            panel._poll_for_ai_readiness()
        self.assertFalse(panel._ready_poll_timer.isActive(), "Polling must be bounded")

    def test_process_exit_shows_a_retry_and_retry_starts_fresh(self):
        panel = self.panel
        panel._proc = SimpleNamespace(poll=lambda: 1, terminate=lambda: None, wait=lambda timeout=None: 0)
        panel.show()
        panel._poll_for_ai_readiness()
        self.assertIs(panel._stack.currentWidget(), panel._loader_card)
        self.assertEqual(panel._status_badge.text(), "Stopped")
        self.assertTrue(panel._loader_card.retry_button.isVisibleTo(panel))
        self.assertFalse(panel._ready_poll_timer.isActive())
        with patch.object(panel, "_start_ai") as start:
            panel._loader_card.retry_button.click()
        start.assert_called_once()
        panel.hide()

    def test_an_assistant_that_was_left_gives_way_to_the_list(self):
        panel = self.panel
        self.owned_panel()
        panel._proc = SimpleNamespace(poll=lambda: 0)
        (self.root / "error.txt").write_text("the view closed", encoding="utf-8")
        self.report_phase("left")
        with patch.object(panel, "_start_ai") as start:
            panel._poll_for_ai_readiness()
        start.assert_not_called()
        self.assertIs(panel._stack.currentWidget(), panel._chooser)
        self.assertFalse(panel._is_active or panel._ready_poll_timer.isActive())
        self.assertIsNone(panel._tool_session)

    def test_an_updated_assistant_starts_again_by_itself_but_not_forever(self):
        panel = self.panel
        self.owned_panel()
        panel._proc = SimpleNamespace(poll=lambda: None)
        panel._session_project = str(self.root)
        self.report_phase("updating")
        panel._poll_for_ai_readiness()
        self.assertIs(panel._stack.currentWidget(), panel._loader_card)
        self.assertIn("is updating", panel._loader_card.status.text())
        self.report_phase("updated")
        with patch.object(panel, "_start_ai") as start:
            panel._poll_for_ai_readiness()
        start.assert_called_once_with(str(self.root), check_network=False)
        self.owned_panel()
        self.report_phase("updated")
        with patch.object(panel, "_start_ai") as start:
            panel._poll_for_ai_readiness()
        start.assert_not_called()
        self.assertIs(panel._stack.currentWidget(), panel._chooser)

    def test_exit_before_embedding_shows_the_helper_diagnostic(self):
        panel = self.panel
        panel._proc = SimpleNamespace(poll=lambda: 1)
        panel._tool_session = SimpleNamespace(diagnostic=lambda: "Fixture WebView2 startup error", close=Mock())
        panel._is_active = True
        with patch.object(self.module, "win32gui", object()), patch.object(self.module, "win32con", object()):
            panel._poll_for_ai_window()
        self.assertIn("Fixture WebView2 startup error", panel._loader_card.status.text())
        self.assertFalse(panel._embed_poll_timer.isActive())
        self.assertFalse(panel._is_active)

    def test_themes_recolor_the_panel_without_hard_coded_dark_surfaces(self):
        from main.core.log_colors import glass_inks
        from main.core.theme import get_palette
        from main.qt.theme import glass_tokens
        for mode in ("default", "light", "solarized_dark"):
            self.panel.apply_theme(mode)
            palette = get_palette(mode)
            self.assertIn("transparent", self.panel._header.styleSheet())
            # A native child window cannot be translucent, so it keeps the theme's surface.
            self.assertIn(palette["BG_DARKEST"], self.panel._embed_container.styleSheet())
            self.assertIn(glass_tokens(mode)["reading"], self.panel._loader_card.styleSheet())
            self.assertIn(glass_inks(mode)["normal"], self.panel._status_badge.styleSheet())

    def test_a_theme_switch_reaches_the_running_terminal_and_never_restarts_it(self):
        panel = self.panel
        panel._ready_poll_timer.stop()
        panel._tool_session = SimpleNamespace(directory=self.root, close=Mock())
        panel._is_active = True
        with patch.object(panel, "_stop_ai") as stop:
            for mode in ("light", "default", "solarized_dark"):
                panel.apply_theme(mode)
                look = json.loads((self.root / "look.json").read_text(encoding="utf-8"))
                self.assertEqual(look["mode"], mode)
                self.assertTrue(look["surface"]["frost"].startswith("/glass/"))
            QTest.qWait(500)
            stop.assert_not_called()

    def test_a_project_change_behind_a_hidden_panel_starts_the_assistant_again_when_shown(self):
        panel = self.panel
        panel._ready_poll_timer.stop()
        panel.hide()
        panel._is_active, panel._proc = True, SimpleNamespace(pid=1, poll=lambda: None)
        def stopped():
            panel._is_active, panel._proc = False, None
            return ()
        with patch.object(panel, "_stop_ai", side_effect=stopped), patch.object(panel, "_start_ai") as start:
            panel.reset_for_project(str(self.root))
            start.assert_not_called()
            panel.show()
            self.addCleanup(panel.hide)
            wait_for(lambda: start.called, "The assistant was gone after the panel came back")
        panel._restart_when_shown = False

    def test_a_running_assistant_that_shows_itself_late_keeps_its_session(self):
        panel = self.panel
        panel._ready_poll_timer.stop()
        panel._proc, panel._ai_hwnd, panel._view_phase = SimpleNamespace(pid=1, poll=lambda: None), 7, "ready"
        native = SimpleNamespace(IsWindow=lambda _w: True, IsWindowVisible=lambda _w: False,
                                 GetParent=lambda _w: int(panel._embed_container.winId()))
        panel.show()
        self.addCleanup(panel.hide)
        with patch.object(self.module, "win32gui", native), patch.object(panel, "_resize_embedded_ai", return_value=(400, 300)), \
                patch.object(panel, "_read_tool_view", return_value=("ready", "")), \
                patch.object(panel, "_assistant_start_failed") as failed:
            panel._is_ready = True
            for _ in range(self.module._NATIVE_VIEW_RETRIES + 5):
                panel._poll_tool_view(self.root)
            failed.assert_not_called()
            panel._is_ready = False
            for _ in range(self.module._NATIVE_VIEW_RETRIES + 5):
                panel._poll_tool_view(self.root)
            failed.assert_called()
        panel._proc = panel._ai_hwnd = None

    def test_opening_offers_the_list_and_a_choice_names_the_assistant_it_starts(self):
        panel = self.panel
        panel._ready_poll_timer.stop()
        panel._proc = None
        panel.resize(460, 500)
        panel.show()
        self.addCleanup(panel.hide)
        with patch.object(self.module.subprocess, "Popen") as spawn:
            panel.ensure_started()
            wait_for(lambda: panel._chooser._checked_files, "The list never looked for installed assistants")
            spawn.assert_not_called()
            self.assertIs(panel._stack.currentWidget(), panel._chooser)
            self.assertFalse(panel._btn_restart.isVisibleTo(panel) or panel._btn_switch.isVisibleTo(panel))
            panel._chooser.set_installed({"codex": "C:/fixture/codex.exe"})
            panel._chooser.select("codex")
            with patch.object(panel, "_check_internet", return_value=True), \
                 patch.object(panel, "_sync_project_hardware_state"), \
                 patch("src.modules.private_python_guard.get_private_python_exe", return_value="C:/fixture/pythonw.exe"):
                panel._chooser.row("codex").click()     # One click on the agent starts it.
            command = spawn.call_args.args[0]
        panel._embed_poll_timer.stop()
        self.assertEqual(command[0], "C:/fixture/pythonw.exe")
        self.assertEqual(command[2:], ["--launch-ai", str(self.root.resolve()), "--agent", "codex"])
        self.remember_agent.assert_called_once_with("codex")
        self.assertIn("CODEX", panel._title_lbl.text())
        self.assertTrue(panel._btn_switch.isVisibleTo(panel))
        self.assertIn("Codex", panel._loader_card.title.text())
        with patch.object(panel, "_stop_ai", side_effect=lambda: setattr(panel, "_is_active", False)) as stop:
            panel._btn_switch.click()
        stop.assert_called_once()
        self.assertIs(panel._stack.currentWidget(), panel._chooser)

    def test_offline_refusal_returns_to_the_list_without_an_administrator_question(self):
        panel = self.panel
        panel._ready_poll_timer.stop()
        panel.show()
        self.addCleanup(panel.hide)
        buttons = self.module.QMessageBox.StandardButton
        with patch.object(panel, "_check_internet", return_value=False), patch.object(self.module.subprocess, "Popen") as spawn, \
             patch.object(self.module.QMessageBox, "question", return_value=buttons.No) as question:
            panel.start_agent("antigravity")
        spawn.assert_not_called()
        self.assertIn("Antigravity", question.call_args.args[2])
        self.assertIs(panel._stack.currentWidget(), panel._chooser)
        text = (ROOT / "main/qt/ai_panel.py").read_text(encoding="utf-8")
        self.assertNotIn("as Administrator", text, "The assistant has never been started elevated")

    def test_hidden_project_switch_does_not_launch_a_windows_assistant(self):
        panel = self.panel
        panel.hide()
        panel._is_active = True
        with patch.object(panel, "_stop_ai") as stop, patch.object(self.module.subprocess, "Popen") as spawn:
            panel.reset_for_project(str(self.root / "next project"))
        stop.assert_called_once()
        spawn.assert_not_called()
        self.assertTrue(panel.isHidden())

    def test_windows_window_lookup_uses_the_owned_child_pid(self):
        panel = self.panel
        panel._proc = SimpleNamespace(pid=9876, poll=lambda: None)
        native = SimpleNamespace(FindWindow=Mock(return_value=123))
        owner = SimpleNamespace(GetWindowThreadProcessId=Mock(return_value=(1, 4321)))
        with patch.object(self.module, "win32gui", native), patch.object(self.module, "win32con", Mock()), \
             patch.dict(sys.modules, win32gui=native, win32process=owner, pywintypes=SimpleNamespace(error=OSError)), \
             patch.object(panel, "_embed_ai_hwnd") as embed:
            panel._poll_for_ai_window()
        native.FindWindow.assert_called_once_with(None, "MCU Flash GUI - OpenCode AI Assistant [9876]")
        owner.GetWindowThreadProcessId.assert_called_once_with(123)
        embed.assert_not_called()


class LoaderChecks(unittest.TestCase):
    def loader(self, **options):
        from main.qt.assistant_loader import AssistantLoader
        widget = AssistantLoader(**options)
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        return widget

    def pump(self):
        for _ in range(6):
            APP.processEvents()
            time.sleep(.005)

    def test_text_reads_at_least_4_5_to_1_in_every_palette(self):
        from main.core.log_colors import contrast_ratio
        from main.core.theme import get_palette
        for mode in ("default", "light", "solarized_dark"):
            palette = get_palette(mode)
            for ink in ("TEXT", "TEXT_DIM"):
                self.assertGreaterEqual(contrast_ratio(palette[ink], palette["BG_DARKEST"]), 4.5, (mode, ink))

    def test_nothing_animates_and_the_clock_stops_outside_loading(self):
        widget = self.loader()
        widget.resize(400, 300)
        widget.show()
        self.pump()
        self.assertFalse(widget._clock.isActive(), "An idle screen needs no timer")
        widget.show_progress("Loading your workspace…", 2)
        self.assertTrue(widget._clock.isSingleShot(), "Slow-start help needs only one wakeup")
        self.assertTrue(widget._clock.isActive())
        widget.hide()
        self.assertFalse(widget._clock.isActive(), "A hidden cover must not wake the application")
        widget.show()
        self.assertTrue(widget._clock.isActive())
        widget.finish()
        self.assertFalse(widget._clock.isActive())

    def test_status_never_shows_elapsed_time_and_slow_help_still_works(self):
        widget = self.loader()
        widget.resize(400, 360)
        widget.show()
        widget.show_progress("Loading your workspace…", 2)
        self.pump()
        self.assertEqual(widget.status.text(), "Loading your workspace…")
        self.assertFalse(widget.reveal_button.isVisible())
        widget._started_at -= 7
        widget._tick()
        self.assertEqual(widget.status.text(), "Loading your workspace…")
        self.assertFalse(widget.reveal_button.isVisible())
        widget._started_at -= 10
        widget._tick()
        self.pump()
        self.assertTrue(widget.reveal_button.isVisible())
        self.assertTrue(widget._hint.isVisible())
        self.assertEqual(widget.status.text(), "Loading your workspace…")
        self.assertFalse(widget._clock.isActive(), "Visible help needs no repeating timer")
        pressed = []
        widget.reveal_requested.connect(lambda: pressed.append(True))
        widget.reveal_button.click()
        self.assertEqual(pressed, [True])
        widget.show_progress("Starting a fresh OpenCode session…", 1)
        self.assertEqual(widget.status.text(), "Starting a fresh OpenCode session…")
        self.assertTrue(widget._hint.isVisible(), "Slow-start help survives a phase change")
        widget.finish()
        widget.show_progress("Starting a fresh OpenCode session…", 1)
        self.assertEqual(widget.status.text(), "Starting a fresh OpenCode session…", "A new start begins a new clock")
        self.assertFalse(widget._hint.isVisible())

    def test_windows_panel_has_no_reveal_before_there_is_anything_to_show(self):
        widget = self.loader(can_reveal=False)
        widget.resize(400, 360)
        widget.show()
        widget.show_progress("Starting a session…", 1)
        widget._started_at -= 30
        widget._tick()
        self.pump()
        self.assertFalse(widget.reveal_button.isVisible())

    def test_every_size_keeps_the_words_and_long_errors_scroll(self):
        widget = self.loader()
        widget.show()
        available = widget.screen().availableGeometry().size()
        for width, height in ((620, 560), (300, 360), (300, 150), (240, 90), (240, 47), (2560, 1400)):
            # A real desktop keeps a top-level window on its monitor; a CI screen can be small.
            if QT_PLATFORM_CLAMPS_WINDOWS and (width > available.width() or height > available.height()):
                continue
            widget.resize(width, height)
            widget.show_progress("Loading your workspace…", 1)
            self.pump()
            with self.subTest(size=(width, height)):
                self.assertEqual(widget.minimumSizeHint().height(), 0, "The cover must never hold a pane open")
                self.assertEqual(widget.size().toTuple(), (width, height))
                self.assertLessEqual(widget.title.fontMetrics().horizontalAdvance(widget.title.text()), max(widget.title.width(), 200))
                self.assertEqual(widget._mark.isVisibleTo(widget), height >= 190)
                self.assertEqual(widget._trace.isVisibleTo(widget), height >= 110)
                if height >= 90:
                    viewport = widget._scroll.viewport().rect()
                    for label in (widget.title, widget.status):
                        top_left = label.mapTo(widget._scroll.viewport(), label.rect().topLeft())
                        self.assertGreaterEqual(top_left.y(), 0, "Words must not start above the visible area")
                        self.assertLessEqual(top_left.y() + label.height(), max(viewport.height(), widget._scroll.widget().height()))
        widget.resize(300, 200)
        widget.show_error("OpenCode unavailable", "Configuration fixture error with a long diagnostic. " * 40)
        self.pump()
        self.assertGreater(widget._scroll.verticalScrollBar().maximum(), 0, "Long diagnostics must scroll")
        self.assertTrue(widget.retry_button.isVisibleTo(widget))
        self.assertFalse(widget._scroll.horizontalScrollBar().isVisible())

    def test_phase_trace_paints_the_real_step_in_the_theme_ink(self):
        from main.core.theme import get_palette
        from PySide6.QtGui import QColor
        widget = self.loader()
        widget.resize(400, 300)
        widget.show()
        for mode in ("default", "light", "solarized_dark"):
            widget.apply_theme(mode)
            palette = get_palette(mode)
            for phase, lit_pads in ((0, 1), (1, 2), (2, 3)):
                widget.show_progress("Fixture", phase)
                self.pump()
                image = widget._trace.grab().toImage()
                ratio = image.devicePixelRatio()
                pads = [6, 66, 126]
                centers = [image.pixelColor(round(x * ratio), round(8 * ratio)) for x in pads]
                lit = sum(1 for color in centers if color == QColor(palette["CYAN"]))
                self.assertEqual(lit, lit_pads, (mode, phase))
                self.assertEqual(widget._trace.accessibleDescription(), f"Step {phase + 1} of 3")


@unittest.skipIf(sys.platform == "win32", "Windows uses its own embedded assistant process")
class RealPanelOverRealPty(unittest.TestCase):
    """Real PosixAIPanel, real xterm, real PTY; only the CLI is a local fixture."""

    PROGRAM = r'''
import os, sys, time, tty
tty.setraw(0)
def out(text):
    os.write(1, text.encode("utf-8"))
if "--noisy" in sys.argv:
    out("Performing one time database migration, may take a few minutes...\r\n")
    out("sqlite-migration:0\r\n")
    time.sleep(1.2)
if "--animated-inline" in sys.argv:
    out("\x1b[?2004h")
    for frame in range(8):
        out(f"\r\x1b[2K\x1b[38;2;240;150;90mStartup frame {frame}\x1b[0m")
        time.sleep(.14)
    out("\r\x1b[2KReady for a prompt")
    while os.read(0, 4096):
        pass
    sys.exit(0)
if "--daemon-failure" in sys.argv:
    no_daemon = "--no-daemon" in sys.argv
    with open("codex-launches", "a", encoding="utf-8") as log:
        log.write("no-daemon\n" if no_daemon else "normal\n")
    if not no_daemon and "--lose-server" not in sys.argv:
        out("Error: the configuration could not load\r\n" if "--plain-failure" in sys.argv else DAEMON_ERROR)
        sys.exit(1)
    if "--fail-again" in sys.argv:
        out("Error: the retry was rejected\r\n")
        sys.exit(1)
out(QUERIES)
out(TAKEOVER)
out(PROBE)
out(BLANK)
time.sleep(float(os.environ["FIXTURE_BLANK_SECONDS"]))
out(BLANK)
out(INTERFACE)
if "--lose-server" in sys.argv and "--no-daemon" not in sys.argv:
    time.sleep(2.5)
    out("\r\nNot connected to the local background server.\r\n")
    sys.exit(1)
while True:
    if not os.read(0, 4096):
        break
'''

    def setUp(self):
        from main.qt import posix_ai_panel as ai
        self.ai = ai
        AUDIT.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(prefix="pty project ", dir=AUDIT)
        self.addCleanup(directory.cleanup)
        self.project = Path(directory.name)
        constants = "".join(f"{name} = {value!r}\n" for name, value in (
            ("QUERIES", QUERIES), ("TAKEOVER", TAKEOVER), ("PROBE", PROBE),
            ("BLANK", blank_frame()), ("INTERFACE", interface_frame()), ("DAEMON_ERROR", CODEX_DAEMON_ERROR)))
        program = self.project / "fixture.py"
        program.write_text(constants + self.PROGRAM, encoding="utf-8")
        self.executable = self.project / "opencode-fixture"

    @contextmanager
    def open_panel(self, *arguments, agent_id="opencode", blank_seconds=1.6):
        self.executable.write_text("#!/bin/sh\nexec " + shlex.quote(sys.executable) + " -I "
                                   + shlex.quote(str(self.project / "fixture.py")) + " "
                                   + " ".join(arguments) + ' "$@"\n', encoding="utf-8")
        self.executable.chmod(0o700)
        with patch.object(self.ai, "find_opencode_cli", return_value=str(self.executable)), \
             patch.object(self.ai, "find_agent", return_value=str(self.executable)), \
             patch.object(self.ai, "prepare_context", return_value=True), \
             patch.object(self.ai, "remember_agent"), \
             patch("main.core.config.get_ai_assistant_scale", return_value=110), \
             patch("src.modules.ai_prompt_context.PromptInputTracker._publish"), \
             patch("src.modules.ai_prompt_context.assistant_process_active", return_value=False), \
             patch.dict(os.environ, {"FIXTURE_BLANK_SECONDS": str(blank_seconds)}):
            panel = self.ai.PosixAIPanel(SimpleNamespace(sketch_dir_path=str(self.project)))
            panel.resize(760, 520)
            panel.show()
            panel.start_agent(agent_id)
            try:
                yield panel
            finally:
                panel._stop_ai()
                panel.close()
                panel.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                APP.processEvents()

    def run_panel(self, *arguments, blank_seconds=1.6):
        with self.open_panel(*arguments, blank_seconds=blank_seconds) as panel:
            timeline = []
            started = time.monotonic()
            deadline = started + 25
            while panel._state != "active" and time.monotonic() < deadline:
                APP.processEvents()
                if not timeline or timeline[-1][1] != panel._load_sub.text():
                    timeline.append((round(time.monotonic() - started, 2), panel._load_sub.text(),
                                     panel._stack.currentWidget() is panel._loader))
                time.sleep(.005)
            self.assertEqual(panel._state, "active", timeline)
            self.assertIs(panel._stack.currentWidget(), panel._view)
            return timeline, self.terminal_screen(panel), time.monotonic() - started

    def terminal_screen(self, panel):
        result = []
        panel._view.page().runJavaScript("document.querySelector('.xterm-rows').innerText", result.append)
        wait_for(lambda: bool(result), "The renderer did not answer")
        return result[0]

    def test_quiet_blank_startup_stays_covered_until_the_real_frame(self):
        timeline, screen, elapsed = self.run_panel(blank_seconds=1.6)
        self.assertTrue(all(covered for _at, _status, covered in timeline), timeline)
        self.assertEqual([status for _at, status, _covered in timeline if status].count("Loading your workspace…"), 1)
        self.assertIn("Ask anything", screen, "The cover must lift only with the interface on screen")
        self.assertGreater(elapsed, 1.6, "The blank period must not reveal the terminal")

    def test_text_printed_before_the_interface_is_never_shown(self):
        timeline, screen, elapsed = self.run_panel("--noisy", blank_seconds=.8)
        self.assertTrue(all(covered for _at, _status, covered in timeline), timeline)
        self.assertGreater(elapsed, 2.0)
        self.assertIn("Ask anything", screen)
        self.assertNotIn("migration", screen, "The interface's screen replaces the startup text")

    def test_inline_cli_animation_is_visible_before_it_is_marked_active(self):
        with self.open_panel("--animated-inline", agent_id="claude") as panel:
            wait_for(lambda: panel._view and panel._stack.currentWidget() is panel._view,
                     "The live inline terminal never appeared")
            self.assertEqual(panel._state, "loading")
            first = self.terminal_screen(panel)
            self.assertIn("Startup frame", first)
            wait_for(lambda: self.terminal_screen(panel) != first, "The visible terminal stayed on one startup frame")
            self.assertEqual(panel._state, "loading")
            wait_for(lambda: panel._state == "active", "The live assistant never became Active")
            self.assertIn("Ready for a prompt", self.terminal_screen(panel))

    def launches(self):
        return (self.project / "codex-launches").read_text().splitlines()

    def test_codex_daemon_failure_retries_with_a_fresh_pty(self):
        with self.open_panel("--daemon-failure", agent_id="codex", blank_seconds=.05) as panel:
            wait_for(lambda: panel._state == "active", "Codex never started after its daemon failed")
            self.assertIn("Ask anything", self.terminal_screen(panel))
            self.assertEqual(self.launches(), ["normal", "no-daemon"])
            self.assertFalse(panel._no_daemon_badge.isHidden(), "The header must say Codex runs with --no-daemon")
            self.assertEqual(panel._no_daemon_badge.text(), "--no-daemon")
            panel.set_responsive_width(400)
            self.assertTrue(panel._no_daemon_badge.isHidden(), "A narrow header keeps its title and status")

    def test_any_failed_codex_start_retries_with_no_daemon(self):
        with self.open_panel("--daemon-failure", "--plain-failure", agent_id="codex", blank_seconds=.05) as panel:
            wait_for(lambda: panel._state == "active", "Codex never started after a failed start")
            self.assertEqual(self.launches(), ["normal", "no-daemon"])

    def test_codex_that_loses_its_background_server_runs_again_with_no_daemon(self):
        with self.open_panel("--daemon-failure", "--lose-server", agent_id="codex", blank_seconds=.05) as panel:
            wait_for(lambda: panel._state == "active", "Codex never started")
            self.assertEqual(self.launches(), ["normal"])
            self.assertTrue(panel._no_daemon_badge.isHidden())
            wait_for(lambda: self.launches() == ["normal", "no-daemon"], "Codex was not relaunched with --no-daemon")
            wait_for(lambda: panel._state == "active", "Codex never came back with --no-daemon")
            self.assertFalse(panel._no_daemon_badge.isHidden())

    def test_codex_on_network_storage_starts_with_no_daemon(self):
        with patch("main.core.file_utils.is_network_storage", return_value=True), \
                self.open_panel("--daemon-failure", agent_id="codex", blank_seconds=.05) as panel:
            wait_for(lambda: panel._state == "active", "Codex never started on network storage")
            self.assertEqual(self.launches(), ["no-daemon"])
            self.assertFalse(panel._no_daemon_badge.isHidden())

    def test_codex_failed_retry_gives_control_back_to_the_user(self):
        with self.open_panel("--daemon-failure", "--fail-again", agent_id="codex") as panel:
            wait_for(lambda: panel._state == "error", "A failed Codex retry never reported its error")
            self.assertEqual((self.project / "codex-launches").read_text().splitlines(), ["normal", "no-daemon"])
            self.assertFalse(panel._session._restart_timer.isActive())


    def test_a_theme_switch_never_restarts_the_assistant(self):
        with patch("main.core.config.get_ai_assistant_scale", return_value=110):
            panel = self.ai.PosixAIPanel(SimpleNamespace(sketch_dir_path=str(self.project)))
        self.addCleanup(panel.deleteLater)
        panel._requested = True
        panel.show()
        with patch.object(panel, "_restart_session") as restart, patch.object(panel, "_configure_view") as configure:
            for mode in ("light", "solarized_dark", "default"):
                panel.apply_theme(mode)
            self.assertEqual(configure.call_count, 3)
            QTest.qWait(500)
            restart.assert_not_called()

    def test_a_project_change_behind_a_hidden_panel_starts_the_assistant_again_when_shown(self):
        with patch("main.core.config.get_ai_assistant_scale", return_value=110):
            panel = self.ai.PosixAIPanel(SimpleNamespace(sketch_dir_path=str(self.project)))
        self.addCleanup(panel.deleteLater)
        panel._requested, panel._state = True, "active"
        restart, _ending = panel.retire_for_project_change()
        self.assertTrue(restart)
        with patch.object(panel, "_launch") as launch:
            panel.resume_project(str(self.project), restart)
            launch.assert_not_called()
            panel.show()
            wait_for(lambda: launch.called, "The assistant was gone after the panel came back")


class CodexStarterChecks(unittest.TestCase):
    """main/core/codex_start.py: Codex's note about a server that is somebody else's process now."""

    def setUp(self):
        from main.core import codex_start
        self.module = codex_start
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.home = Path(holder.name)
        self.notes = self.home / "app-server-daemon"
        self.notes.mkdir()

    def usable(self, refused):
        return self.module.background_server_usable({"CODEX_HOME": str(self.home)}, refused=refused, windows=True)

    def test_only_a_note_about_a_foreign_process_is_put_aside(self):
        (self.notes / "daemon.pid").write_text('{"pid": 1832, "processStartTime": "x"}', encoding="utf-8")
        (self.notes / "daemon-updater.pid").write_text('{"pid": 77}', encoding="utf-8")
        self.assertTrue(self.usable({1832: "svchost.exe", 77: ""}.get))
        self.assertEqual(sorted(path.name for path in self.notes.iterdir()), ["daemon-updater.pid", "daemon.pid.stale"])
        (self.notes / "daemon.pid").write_text('{"pid": 5}', encoding="utf-8")
        self.assertFalse(self.usable({5: "codex.exe", 77: ""}.get), "A server of another user cannot be used")
        self.assertTrue((self.notes / "daemon.pid").is_file())
        for broken in ("", "[]", '{"pid": "5"}', '{"pid": -1}'):
            (self.notes / "daemon.pid").write_text(broken, encoding="utf-8")
            self.assertTrue(self.usable(lambda pid: "x" if pid != 77 else ""), broken)
            self.assertTrue((self.notes / "daemon.pid").is_file())

    def test_only_sessions_are_tried_again_without_the_server(self):
        calls = []

        def run(words, *, daemon, codes):
            calls.clear()
            left = list(codes)
            with patch.object(self.module.subprocess, "call", side_effect=lambda command: calls.append(command[1:]) or left.pop(0)), \
                    patch.object(self.module, "_server_starts", return_value=daemon), patch.object(self.module.signal, "signal"), \
                    patch.object(self.module, "background_server_usable", return_value=True):
                return self.module.run(words, "codex")
        self.assertEqual(run(["--yolo"], daemon=False, codes=[1, 0]), 0)
        self.assertEqual(calls, [["--yolo"], ["--no-daemon", "--yolo"]])
        run(["resume", "--last"], daemon=False, codes=[1, 0])
        self.assertEqual(calls[1], ["resume", "--no-daemon", "--last"])
        self.assertEqual(run([], daemon=True, codes=[3]), 3)
        for words in (["exec", "fix it"], ["-m", "x", "exec", "fix it"], ["--version"], ["--no-daemon"], ["login"]):
            self.assertEqual(run(words, daemon=False, codes=[2]), 2)
            self.assertEqual(calls, [words])

    def test_the_terminals_codex_is_the_starter_only_where_codex_is_installed(self):
        from main.core.terminal_frames import terminal_environment
        tools = self.home / "tools"
        tools.mkdir()
        program = tools / ("codex.cmd" if sys.platform == "win32" else "codex")
        starter = str(self.module.START)
        self.assertNotIn(starter, terminal_environment({"PATH": str(tools)})["PATH"].split(os.pathsep))
        program.write_text("#!/bin/sh\n", encoding="utf-8")
        program.chmod(0o755)
        environment = terminal_environment({"PATH": str(tools)})
        self.assertEqual(environment["PATH"].split(os.pathsep)[1:], [starter, str(tools)])
        self.assertEqual(self.module.find_codex(environment), str(program))

    def test_the_windows_job_lets_codex_leave_its_server_running(self):
        from main.core.ai_agents import agent
        self.assertTrue(agent("codex").background)


class DiagnosticFilterChecks(unittest.TestCase):
    def test_only_a_shared_server_startup_error_suggests_no_daemon(self):
        from main.core.ai_agents import codex_daemon_start_failed
        self.assertTrue(codex_daemon_start_failed(CODEX_DAEMON_ERROR))
        self.assertTrue(codex_daemon_start_failed("Error: shared app-server on a network filesystem"))
        self.assertFalse(codex_daemon_start_failed("local daemon connection failed; starting embedded app server"))
        self.assertFalse(codex_daemon_start_failed("Export AWS credentials, then run codex --no-daemon"))
        self.assertFalse(codex_daemon_start_failed("Error: --no-daemon cannot be used with --remote."))
        self.assertFalse(codex_daemon_start_failed("Error: connection refused by API endpoint"))
        # Codex's own fallback is not a failure; its lost or refused server is.
        self.assertFalse(codex_daemon_start_failed("Running without the shared background server: "
                                                   "remote control requires embedded mode."))
        for message in ("Cannot use the shared background server: path is not native",
                        "Could not connect to the verified local background server: timed out",
                        "\x1b[31mNot connected to the local background server.\x1b[0m",
                        "Cannot use the background server"):
            self.assertTrue(codex_daemon_start_failed(message), message)

    def test_graphics_probe_payload_is_control_data_not_text(self):
        from main.qt.posix_ai_panel import _ANSI_OUTPUT
        self.assertEqual(_ANSI_OUTPUT.sub("", PROBE), "")
        self.assertEqual(_ANSI_OUTPUT.sub("", "\x1bP+q4d73\x1b\\Error: real text\x1b]0;title\x07 stays"), "Error: real text stays")
        self.assertEqual(_ANSI_OUTPUT.sub("", "\x1b[31mConfiguration\x1b[0m error"), "Configuration error")


if __name__ == "__main__":
    unittest.main(verbosity=2)
