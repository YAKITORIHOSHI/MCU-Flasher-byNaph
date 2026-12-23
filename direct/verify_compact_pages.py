#!/usr/bin/env python3
"""At an Interface size below 100% every web pane paints its whole page (Mint's preview once stopped at 87.5%)."""
import json
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["QT_SCALE_FACTOR"] = ".875"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
from PySide6.QtCore import QCoreApplication, QEvent, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from main.qt.responsive import show_whole_page
from main.qt.sketch_tools.browser import BrowserSurface, register_preview_scheme

# A red mark in the bottom right corner of the page, on blue.
PAGE = """<!doctype html><style>html,body{margin:0;background:#00f}section{height:%dpx}
i{position:fixed;right:0;bottom:0;width:40px;height:40px;background:#f00}</style><section></section><i></i>"""


class CompactPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        register_preview_scheme()
        cls.app = QApplication.instance() or QApplication([])

    def show(self, view):
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(view)
        host.resize(400, 300)
        host.show()

        def dispose():
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        self.addCleanup(dispose)
        return host

    def mark(self, host):
        """Right and bottom end of the red mark, in the picture's own pixels."""
        image = host.grab().toImage()
        red = [(x, y) for x in range(image.width()) for y in range(image.height())
               if image.pixelColor(x, y).name() == "#ff0000"]
        return tuple(max(axis) + 1 for axis in zip(*red)) if red else None, (image.width(), image.height())

    def assert_whole(self, host, scrollbar=0):
        for size in ((400, 300), (520, 360), (330, 240)):
            host.resize(*size)
            for _ in range(80):
                QTest.qWait(50)
                mark, picture = self.mark(host)
                if mark and abs(mark[0] - picture[0] + scrollbar * .875) <= 2 and abs(mark[1] - picture[1]) <= 2:
                    break
            else:
                self.fail(f"At {size} the page's corner is at {mark} of {picture}")

    def test_the_preview_reaches_every_edge(self):
        surface = BrowserSurface(None)
        host = self.show(surface)
        self.addCleanup(surface.retire)
        surface.render_preview(PAGE % 0)
        self.assert_whole(host)

    def test_a_page_that_scrolls_shows_its_scrollbar_and_its_end(self):
        view = QWebEngineView()
        show_whole_page(view, scrollbar=10)
        host = self.show(view)
        view.setHtml(PAGE % 1000)
        self.assert_whole(host, scrollbar=10)
        end = []
        view.page().runJavaScript("scrollTo(0, 9999); Math.round(scrollY + document.documentElement.clientHeight)", end.append)
        for _ in range(60):
            QTest.qWait(50)
            if end:
                break
        self.assertAlmostEqual(end[0], 1000, delta=1)

    def test_a_terminal_page_fills_its_pane(self):
        view = QWebEngineView()
        show_whole_page(view)
        host = self.show(view)
        view.setUrl(QUrl.fromLocalFile(str(ROOT / "src/editor/terminal.html")))
        size = []
        for _ in range(60):
            QTest.qWait(100)
            view.page().runJavaScript("(() => { const e = document.getElementById('terminal'); return e ? JSON.stringify([e.clientWidth, e.clientHeight]) : ''; })()", size.append)
            if size and size[-1] and json.loads(size[-1])[0] in range(399, 402) and json.loads(size[-1])[1] in range(299, 303):
                return
        self.fail(f"The terminal measures {size[-1:]} in a pane of {host.size().toTuple()}")


if __name__ == "__main__":
    unittest.main()
