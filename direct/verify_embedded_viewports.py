#!/usr/bin/env python3
"""Real offline Monaco/xterm geometry and theme checks, without sessions or writes.

Run in a fresh process for each QT_SCALE_FACTOR. Page profiles are memory-only;
the fixture supplies transports and models without opening a project or PTY.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from main.core.log_colors import glass_terminal_colors, themed_terminal_colors
from main.qt.glass import page_surface
from main.qt.garbage_collection import install_gui_garbage_collector

APP = QApplication.instance() or QApplication([])
APP.setQuitOnLastWindowClosed(False)
COLLECTOR = install_gui_garbage_collector(APP)
RENDER_DIR = None
MEASUREMENTS = []

TRANSPORT = r"""
window.fixtureInput = [];
window.fixtureResizes = [];
window.fixtureStarts = 0;
window.fixtureConsumed = 0;
const RealTerminal = window.Terminal;
window.Terminal = class extends RealTerminal {
  constructor(options) { super(options); window.fixtureTerminal = this; }
};
window.qt = {webChannelTransport:{}};
window.QWebChannel = class {
  constructor(_, complete) {
    const bridge = {
      start: done => { window.fixtureStarts++; if (done) done(); },
      resize: (rows, cols) => window.fixtureResizes.push([rows, cols]),
      consumed: (...args) => { window.fixtureConsumed += args.at(-1); },
      write: (...args) => window.fixtureInput.push(args.at(-1)),
      report_interface_ready: () => {},
      reset_view: {connect: callback => { window.fixtureReset = callback; }},
      output: {connect: callback => { window.fixtureOutput = callback; }}
    };
    complete({objects:{terminalBridge:bridge, assistantBridge:bridge}});
  }
};
window.WebSocket = class {
  static OPEN = 1;
  constructor() { this.readyState=1; window.fixtureSocket=this; }
  send(value) {
    const message=JSON.parse(value);
    if (message.type==='input') window.fixtureInput.push(message.data);
    if (message.type==='resize') window.fixtureResizes.push([message.rows,message.cols]);
    if (message.type==='ack') window.fixtureConsumed+=message.chars;
  }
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


class EmbeddedViewportChecks(unittest.TestCase):
    def setUp(self):
        self.host = QWidget()
        self.host.resize(960, 540)
        self.view = QWebEngineView(self.host)
        # A desktop WM may maximize a large fixture at high DPR. Keep the child
        # viewport bounded so compact requests still exercise compact rendering.
        self.view.setMaximumSize(960, 540)
        layout = QVBoxLayout(self.host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)
        self.profile = QWebEngineProfile(self.view)
        self.assertTrue(self.profile.isOffTheRecord())
        self.page = QWebEnginePage(self.profile, self.view)
        self.view.setPage(self.page)
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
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

    def load(self, name):
        loaded = []
        self.view.loadFinished.connect(loaded.append)
        path = ROOT / "src/editor" / (name if name != "windows-terminal" else "terminal.html")
        if name == "index.html":
            self.view.setUrl(QUrl.fromLocalFile(str(path)))
        else:
            if name == "windows-terminal":
                tree = ast.parse((ROOT / "src/modules/project_terminal.py").read_text(encoding="utf-8-sig"))
                html = next(ast.literal_eval(node.value) for node in tree.body
                            if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                            and target.id == "HTML_CONTENT_TEMPLATE" for target in node.targets))
                replacements = {"__SCROLLBACK__":"2000", "__CURSOR_BLINK__":"false",
                    "__THEME_BG__":"#101b2a", "__THEME_FG__":"#e3edf6",
                    "__THEME_CURSOR__":"#80d9ce", "__THEME_SELECTION__":"#29475a",
                    "__THEME_XTERM__":json.dumps(themed_terminal_colors("default")),
                    "__WINDOWS_PTY__":'{"backend":"conpty","buildNumber":26100}'}
                for key, value in replacements.items():
                    html = html.replace(key,value)
                html = html.replace("/assets/xterm/", "../assets/xterm/")
            else:
                html = path.read_text(encoding="utf-8")
            html = html.replace("<script>", "<script>" + TRANSPORT, 1)
            self.view.setHtml(html, QUrl.fromLocalFile(str(path)))
        wait_for(lambda: bool(loaded), "The offline fixture page did not load")
        self.assertTrue(loaded[0])
        self.view.loadFinished.disconnect(loaded.append)
        if name == "windows-terminal":
            self.js("fixtureSocket.onmessage({data:JSON.stringify({type:'create',shell:'fixture'})}); true")

    def fit_host(self, width, height):
        self.view.setMaximumSize(width, height)
        self.host.resize(width, height)
        # Measure Chromium's viewport before publishing the visible pane size.
        wait_for(lambda: abs(self.js("document.documentElement.clientWidth") - self.view.width()) <= 1
                 and abs(self.js("document.documentElement.clientHeight") - self.view.height()) <= 1
                 and self.view.width() <= width and self.view.height() <= height,
                 "CSS viewport must equal Qt logical view size without a second DPI conversion")
        if width <= 420:
            self.assertAlmostEqual(self.view.width(), width, delta=1,
                                   msg="The desktop must exercise the requested compact width")

    def capture(self, name):
        if RENDER_DIR is not None:
            QTest.qWait(50)
            self.assertTrue(self.view.grab().save(str(RENDER_DIR / name)))

    def terminal_checks(self, name, host_id, configure, fit):
        self.load(name)
        wait_for(lambda: self.js("!!window.fixtureTerminal?.element"), "xterm did not open")
        # Real desktop input may arrive while the renderer's own startup code
        # focuses its terminal. It cannot become fixture input or affect output.
        self.js("fixtureTerminal.options.disableStdin=true; true")
        self.js("window.originalTerminal=fixtureTerminal; window.outputReady=false;"
                "fixtureTerminal.write(Array.from({length:150},(_,i)=>`Fixture Unicode λ ${i}\\r\\n`).join(''),"
                "()=>{window.outputReady=true}); true")
        wait_for(lambda: self.js("window.outputReady"), "The fixture output did not parse")
        self.js("fixtureTerminal.select(0,3,12); true")
        baseline = self.state("return {starts:fixtureStarts, first:fixtureTerminal.buffer.active.getLine(0).translateToString(true), selection:fixtureTerminal.getSelection()};")
        self.assertTrue(baseline["selection"])
        for mode in ("default", "light", "solarized_dark", "default"):
            native = name == "windows-terminal"
            theme = themed_terminal_colors(mode) if native else glass_terminal_colors(mode)
            for width, height, hidden in ((960, 540, False), (420, 260, False), (760, 420, True)):
                with self.subTest(page=name, mode=mode, size=(width, height), hidden=hidden):
                    rows = self.js("fixtureTerminal.select(0,3,12); fixtureTerminal.rows")
                    if hidden:
                        self.host.hide()
                    self.host.resize(width, height)
                    if name == "windows-terminal":
                        self.js(f"applyTheme({json.dumps(theme)}); true")
                    else:
                        self.js(f"setGlassSurface({json.dumps(page_surface(mode))}); true")
                        self.js(f"{configure}({json.dumps(theme)},14,2000); true")
                    if hidden:
                        self.host.show()
                    self.fit_host(width, height)
                    self.js(f"{fit}(); true")
                    QTest.qWait(80)
                    data = self.state("""
                      const term=fixtureTerminal, host=document.getElementById(%s),
                        screen=term.element.querySelector('.xterm-screen'),
                        viewport=term.element.querySelector('.xterm-viewport');
                      const rect=node=>{const r=node.getBoundingClientRect();
                        return {x:r.x,y:r.y,width:r.width,height:r.height,right:r.right,bottom:r.bottom};};
                      return {dpr:devicePixelRatio,viewport:{width:innerWidth,height:innerHeight},
                        host:rect(host),screen:rect(screen), rows:term.rows,cols:term.cols,
                        scrollbar:viewport.offsetWidth-viewport.clientWidth,
                        backgrounds:[document.documentElement,document.body,host].map(n=>getComputedStyle(n).backgroundColor),
                        wellBackground:getComputedStyle(host).backgroundColor,
                        viewportBackground:getComputedStyle(viewport).backgroundColor,
                        expected:(()=>{const n=document.createElement('i');n.style.color=%s;
                          document.body.append(n);const color=getComputedStyle(n).color;n.remove();return color;})(),
                        same:term===originalTerminal,starts:fixtureStarts,input:fixtureInput.length,
                        selection:term.getSelection(),
                        first:term.buffer.active.getLine(0).translateToString(true)};
                    """ % (json.dumps(host_id), json.dumps(theme["background"])))
                    MEASUREMENTS.append({"page": name, "mode": mode, **data})
                    self.assertTrue(data["same"], "Layout/theme changes must retain the terminal instance")
                    self.assertEqual(data["starts"], baseline["starts"], "Display changes must not restart a session")
                    self.assertEqual(data["input"], 0, "Display changes must not type or replay commands")
                    self.assertEqual(data["first"], baseline["first"], "Retained output history must survive display changes")
                    # As in VS Code, xterm drops a selection when the row count changes (xterm.js #5300).
                    self.assertEqual(data["selection"], baseline["selection"] if data["rows"] == rows else "",
                                     "The selected output must survive display changes that keep the rows")
                    self.assertAlmostEqual(data["dpr"], self.view.devicePixelRatioF(), delta=.01)
                    if native:
                        # A native child window has nothing behind it to show.
                        for background in data["backgrounds"]:
                            self.assertEqual(background, data["expected"], "All terminal surfaces must follow the active theme")
                    else:
                        surface = page_surface(mode)
                        self.assertEqual(data["wellBackground"].rpartition(",")[0], surface["reading"].rpartition(",")[0],
                                         "The well follows the active theme")
                        self.assertTrue(data["viewportBackground"].endswith(", 0)"), "xterm must not cover the glass")
                    host, screen = data["host"], data["screen"]
                    self.assertAlmostEqual(host["width"], data["viewport"]["width"], delta=1)
                    self.assertAlmostEqual(host["height"], data["viewport"]["height"], delta=1)
                    self.assertLessEqual(host["right"] - screen["right"], screen["width"] / data["cols"] + 16 + data["scrollbar"])
                    self.assertLessEqual(host["bottom"] - screen["bottom"], screen["height"] / data["rows"] + 16)
                    self.assertLessEqual(screen["right"], host["right"] + 1)
                    self.assertLessEqual(screen["bottom"], host["bottom"] + 1)
                    if width == 420:
                        self.capture(f"{Path(name).stem}-{mode}.png")
                    self.js("fixtureTerminal.select(0,3,12); true")
                    other = "light" if mode != "light" else "default"
                    other_theme = themed_terminal_colors(other) if native else glass_terminal_colors(other)
                    self.js(f"applyTheme({json.dumps(other_theme)}); true" if native
                            else f"{configure}({json.dumps(other_theme)},14,2000); true")
                    self.js(f"{fit}(); true")
                    self.assertEqual(self.js("fixtureTerminal.getSelection()"), baseline["selection"],
                                     "A theme change at the same size keeps the selection")

    def test_project_terminal_retains_geometry_history_and_theme(self):
        self.terminal_checks("terminal.html", "terminal", "configureTerminal", "fitTerminal")

    def test_opencode_retains_geometry_history_and_theme(self):
        self.terminal_checks("opencode.html", "assistant", "configureOpenCode", "fitOpenCode")

    def test_windows_terminal_page_retains_geometry_history_and_theme(self):
        self.terminal_checks("windows-terminal", "terminal-root", "applyTheme", "fitAll")

    def test_switching_the_active_source_tab_moves_no_tab(self):
        self.load("index.html")
        wait_for(lambda: self.js("!!window.editorInstance && !!window.monaco"), "Monaco did not initialize")
        data = self.state("""
          const bar = document.getElementById('tab-bar');
          const tabs = ['weather_station.ino', 'sensors.cpp', 'sensors.h'].map(name => {
            const tab = document.createElement('div');
            tab.className = 'tab';
            tab.innerHTML = `<span>${name}</span>`;
            bar.append(tab);
            return tab;
          });
          const rects = () => tabs.map(tab => {
            const rect = tab.getBoundingClientRect();
            const label = tab.firstChild.getBoundingClientRect();
            return [rect.x, rect.y, rect.width, rect.height, label.x, label.y];
          });
          const before = rects();
          const seen = tabs.map(active => {
            tabs.forEach(tab => tab.classList.toggle('active', tab === active));
            return rects();
          });
          return {before, seen};
        """)
        for rects in data["seen"]:
            self.assertEqual(rects, data["before"], "Selecting a source tab must not move any tab or label")

    def test_editor_sheet_fits_its_host_at_fractional_scales(self):
        """Chromium rounds a fractional-scale surface up, so a 100% sheet overhung its widget."""
        from main.qt.glass import page_backdrop_for
        self.load("index.html")
        wait_for(lambda: self.js("!!window.editorInstance && !!window.monaco"), "Monaco did not initialize")
        for width, height in ((421, 251), (517, 303), (639, 389), (700, 420)):
            # Windows can finish the width before the height. Wait for both
            # native/Chromium axes before capturing the sheet's host viewport.
            self.fit_host(width, height)
            self.js(f"window.setGlassBackdrop({json.dumps(page_backdrop_for(self.view))}); true")
            QTest.qWait(30)
            sheet = self.state("""const box = document.getElementById('app-container').getBoundingClientRect();
                                  return {width: box.width, height: box.height, left: box.left, top: box.top};""")
            self.assertEqual((sheet["left"], sheet["top"]), (0, 0))
            self.assertAlmostEqual(sheet["width"], self.view.width(), delta=0.01,
                                   msg=f"sheet {sheet} overhangs its {self.view.size().toTuple()} host")
            self.assertAlmostEqual(sheet["height"], self.view.height(), delta=0.01,
                                   msg=f"sheet {sheet} overhangs its {self.view.size().toTuple()} host")

    def test_monaco_fills_native_viewport_and_preserves_model_undo(self):
        self.load("index.html")
        wait_for(lambda: self.js("!!window.editorInstance && !!window.monaco"), "Monaco did not initialize")
        self.js(r"""(() => {
          const editor=editorInstance;
          window.fixtureModel=monaco.editor.createModel('// untouched\nvoid setup() {}', 'cpp');
          editor.setModel(fixtureModel);
          editor.updateOptions({readOnly:false,minimap:{enabled:false},cursorBlinking:'solid'});
          editor.executeEdits('fixture',[{range:new monaco.Range(1,1,1,1),text:'// unsaved λ\n'}]);
          editor.pushUndoStop();
          editor.setSelection(new monaco.Range(2,4,2,11));
          window.fixtureContent=fixtureModel.getValue();
          window.fixtureVersion=fixtureModel.getAlternativeVersionId();
          const tab=document.createElement('div');tab.className='tab active';
          tab.innerHTML='Fixture.cpp <span class="dirty-dot"></span>';
          document.getElementById('tab-bar').append(tab);window.fixtureTab=tab;
          return true;
        })()""")
        for mode, width, height, hidden in (("default",960,540,False), ("light",420,260,False),
                                           ("solarized_dark",760,420,True), ("default",960,540,False)):
            with self.subTest(mode=mode, size=(width,height), hidden=hidden):
                if hidden:
                    self.host.hide()
                self.host.resize(width,height)
                self.js(f"setEditorTheme({json.dumps(mode)}); forceEditorLayout(); true")
                if hidden:
                    self.host.show()
                self.fit_host(width,height)
                self.js("forceEditorLayout(); true")
                wait_for(lambda: self.js("Math.abs(editorInstance.getLayoutInfo().width - "
                                         "document.getElementById('monaco-anchor').clientWidth) <= 1"),
                         "Monaco did not follow its viewport")
                data = self.state("""
                  const host=document.getElementById('editor-container'),
                    r=host.getBoundingClientRect(),layout=editorInstance.getLayoutInfo(),
                    anchor=document.getElementById('monaco-anchor').getBoundingClientRect();
                  return {dpr:devicePixelRatio,viewport:{width:innerWidth,height:innerHeight},
                    host:{x:r.x,y:r.y,width:r.width,height:r.height,right:r.right,bottom:r.bottom},
                    anchor:{width:anchor.width,height:anchor.height},
                    layout:{width:layout.width,height:layout.height},
                    same:editorInstance.getModel()===fixtureModel,content:fixtureModel.getValue(),
                    version:fixtureModel.getAlternativeVersionId(),tab:fixtureTab.isConnected,
                    selection:fixtureModel.getValueInRange(editorInstance.getSelection()),
                    dirty:!!fixtureTab.querySelector('.dirty-dot'),
                    background:getComputedStyle(host).backgroundColor,
                    editorBackground:getComputedStyle(editorInstance.getDomNode()).backgroundColor};
                """)
                self.assertTrue(data["same"])
                self.assertAlmostEqual(data["dpr"], self.view.devicePixelRatioF(), delta=.01)
                self.assertEqual(data["content"], self.js("fixtureContent"))
                self.assertEqual(data["version"], self.js("fixtureVersion"))
                self.assertTrue(data["tab"] and data["dirty"])
                self.assertEqual(data["selection"], "untouch")
                # The well sits on the page's sheet, with the code a little way inside the well.
                self.assertLess(data["host"]["right"], data["viewport"]["width"])
                self.assertLessEqual(data["viewport"]["width"] - data["host"]["right"], 8)
                self.assertLess(data["host"]["bottom"], data["viewport"]["height"])
                self.assertLessEqual(data["viewport"]["height"] - data["host"]["bottom"], 8)
                self.assertAlmostEqual(data["layout"]["width"], data["anchor"]["width"], delta=1)
                self.assertAlmostEqual(data["layout"]["height"], data["anchor"]["height"], delta=1)
                for axis in ("width", "height"):
                    self.assertGreaterEqual(data["host"][axis] - data["anchor"][axis], 2)
                    self.assertLessEqual(data["host"][axis] - data["anchor"][axis], 15)
                self.assertEqual(data["editorBackground"], "rgba(0, 0, 0, 0)", "Monaco must not cover the glass")
                self.assertNotEqual(data["background"], data["editorBackground"], "The well holds the smoke")
                MEASUREMENTS.append({"page":"index.html", "mode":mode, **data})
                if width == 420:
                    self.capture(f"editor-{mode}.png")
        self.js("fixtureModel.undo(); true")
        self.assertEqual(self.js("fixtureModel.getValue()"), "// untouched\nvoid setup() {}")
        self.js("fixtureModel.redo(); true")
        self.assertEqual(self.js("fixtureModel.getValue()"), self.js("fixtureContent"))


class WorkspaceEditorViewportChecks(unittest.TestCase):
    def test_editor_paints_and_accepts_input_to_both_edges(self):
        from direct.verify_runtime import PreviewBackend
        from main.core import config
        from main.qt.editor_panel import MonacoEditorPanel

        host = QWidget()

        def dispose():
            host.close()
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        self.addCleanup(dispose)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(13, 9, 13, 9)
        with (
            patch.object(config, "_load_raw_config", return_value={"shared": {}, "instances": {}}),
            patch.object(config, "get_autosave_settings", return_value=(False, 1500)),
            patch("src.modules.startup_timing.write"),
        ):
            panel = MonacoEditorPanel(PreviewBackend(), ROOT, host)
            layout.addWidget(panel)
            host.resize(840, 540)
            host.show()
            pane = panel._viewport
            view = panel._view
            page = view.page()
            self.assertTrue(page.profile().isOffTheRecord())

            def js(script):
                results = []
                page.runJavaScript(script, results.append)
                wait_for(lambda: results, "The workspace editor did not reply")
                return results[0]

            wait_for(lambda: js("window.__mcuProjectLoadReady === true"), "The workspace model did not load")
            js(r"""(() => {
                const editor = editorInstance;
                window.viewportModel = editor.getModel();
                window.originalText = viewportModel.getValue();
                editor.executeEdits('fixture', [{
                    range: new monaco.Range(1, 1, 1, 1), text: '// unsaved\n'
                }]);
                editor.pushUndoStop();
                window.editedText = viewportModel.getValue();
                const marker = document.createElement('div');
                marker.style.cssText = 'position:absolute;right:8px;bottom:8px;width:12px;height:12px;'
                    + 'background:#8040ff;z-index:1000';
                marker.addEventListener('mousedown', event => {
                    window.viewportPointer = [event.clientX, event.clientY];
                });
                document.getElementById('app-container').append(marker);
            })()""")
            self.assertTrue(js("editedText !== originalText"))

            for width, height in ((840, 540), (421, 262), (759, 421)):
                with self.subTest(width=width, height=height, dpr=view.devicePixelRatioF()):
                    host.resize(width, height)
                    wait_for(lambda: js(
                        f"document.getElementById('app-container').clientWidth === {pane.width()} && "
                        f"document.getElementById('app-container').clientHeight === {pane.height()} && "
                        "editorInstance.getLayoutInfo().width === document.getElementById('monaco-anchor').clientWidth && "
                        "editorInstance.getLayoutInfo().height === document.getElementById('monaco-anchor').clientHeight"
                    ), "The HTML and Monaco must fit the pane's logical size")

                    point = QPoint(pane.width() - 14, pane.height() - 14)

                    def painted():
                        image = pane.grab().toImage()
                        ratio = image.devicePixelRatio()
                        return image.pixelColor(round(point.x() * ratio), round(point.y() * ratio)).name() == "#8040ff"

                    # DOM rectangles can pass even when Qt leaves a strip unpainted.
                    wait_for(painted, "The renderer left the bottom-right corner unpainted")
                    js("window.viewportPointer = null")
                    QTest.mouseClick(host.windowHandle(), Qt.MouseButton.LeftButton, pos=pane.mapTo(host, point))
                    wait_for(lambda: js(f"window.viewportPointer?.[0] === {point.x()} && "
                                        f"window.viewportPointer?.[1] === {point.y()}"),
                             "Pointer coordinates drifted from the painted editor")
                    self.assertTrue(js("editorInstance.getModel() === viewportModel && viewportModel.getValue() === editedText"))
                    self.assertEqual(view.zoomFactor(), 1)

            # The menu fits in the renderer's extra area at Compact scale but
            # must turn back into the visible pane to remain usable.
            js("editorInstance.getContribution('editor.contrib.contextmenu').showContextMenu("
               f"{{x:{pane.width() - 200}, y:{pane.height() - 140}}}); true")

            def menu_bounds():
                return json.loads(js("""JSON.stringify((() => {
                    const selector = '.monaco-menu-container';
                    const editor = editorInstance.getDomNode();
                    const menu = document.querySelector(selector)
                        || Array.from(editor.querySelectorAll('.shadow-root-host'))
                            .map(host => host.shadowRoot?.querySelector(selector)).find(Boolean);
                    const rect = menu?.getBoundingClientRect();
                    return rect?.width && rect.height ? [rect.left, rect.top, rect.right, rect.bottom] : null;
                })())"""))

            wait_for(menu_bounds, "The Monaco context menu did not open")
            left, top, right, bottom = menu_bounds()
            self.assertGreaterEqual(left, 0)
            self.assertGreaterEqual(top, 0)
            self.assertLessEqual(right, pane.width())
            self.assertLessEqual(bottom, pane.height())
            self.assertTrue(js("viewportModel.undo(); viewportModel.getValue() === originalText"))



class EditorZoomInput(unittest.TestCase):
    """Only Ctrl + and Ctrl - change the editor font; pinch and Ctrl+wheel do nothing."""

    def filter(self, event):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from main.qt.editor_panel import MonacoEditorPanel
        panel = SimpleNamespace(_step_font_size=Mock(), show_project_search=Mock())
        return MonacoEditorPanel.eventFilter(panel, None, event), panel._step_font_size

    def test_touchpad_pinch_and_ctrl_wheel_are_swallowed_without_zooming(self):
        from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from types import SimpleNamespace
        pinch = SimpleNamespace(type=lambda: QEvent.Type.NativeGesture)
        handled, step = self.filter(pinch)
        self.assertTrue(handled)
        step.assert_not_called()
        wheel = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.ControlModifier, Qt.ScrollPhase.NoScrollPhase, False)
        handled, step = self.filter(wheel)
        self.assertTrue(handled)
        step.assert_not_called()

    def test_ctrl_plus_and_minus_still_change_the_font(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        for key, text, delta in ((Qt.Key.Key_Plus, "+", 1), (Qt.Key.Key_Minus, "-", -1)):
            event = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.ControlModifier, text)
            handled, step = self.filter(event)
            self.assertTrue(handled)
            step.assert_called_once_with(delta)

    def test_editor_page_wheel_handler_never_zooms(self):
        page = (ROOT / "src/editor/index.html").read_text(encoding="utf-8")
        start = page.index("function handleWheelZoom(e)")
        body = page[start:page.index("}", page.index("stopImmediatePropagation", start))]
        self.assertNotIn("zoomMonaco", body)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--render-dir", type=Path)
    parser.add_argument("--report", type=Path)
    args, rest = parser.parse_known_args()
    for output in (args.render_dir, args.report):
        if output is not None and ROOT / "temp" not in output.resolve().parents:
            parser.error("Fixture outputs must remain below this checkout's temp directory")
    if args.render_dir:
        RENDER_DIR = args.render_dir.resolve()
        RENDER_DIR.mkdir(parents=True, exist_ok=True)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(EmbeddedViewportChecks)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(WorkspaceEditorViewportChecks))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(EditorZoomInput))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps({"scale":os.environ.get("QT_SCALE_FACTOR","1"),
            "platform":os.environ["QT_QPA_PLATFORM"],"successful":result.wasSuccessful(),
            "measurements":MEASUREMENTS}, indent=2) + "\n", encoding="utf-8")
    sys.exit(not result.wasSuccessful())
