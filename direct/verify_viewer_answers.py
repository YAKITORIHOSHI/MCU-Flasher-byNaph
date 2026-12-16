#!/usr/bin/env python3
"""HTML View shows what a device answers (an HTTP error page) and says "Connection failed"
only when nothing answers. Loopback fixtures only; no hardware, settings or user data."""
from __future__ import annotations

from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import socket
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.dont_write_bytecode = True

from PySide6.QtCore import QCoreApplication, QEvent, Qt  # noqa: E402

QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402
from main.qt.sketch_tools.browser import register_preview_scheme  # noqa: E402

register_preview_scheme()  # Before the application exists, as mcu_flash_gui does.
APP = QApplication.instance() or QApplication(["Viewer answers"])

from main.qt.sketch_tools import viewer as viewer_module  # noqa: E402
from main.qt.sketch_tools.serial_links import parse_address  # noqa: E402

MISSING = "Web Bundle index.html is missing."


def until(predicate, message, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        APP.processEvents()
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(message)


def page_text(view):
    box = []
    view.page().runJavaScript("document.body ? document.body.innerText : ''", 0, box.append)
    until(lambda: box, "The page did not answer")
    return box[0]


class ViewerAnswerChecks(unittest.TestCase):
    def setUp(self):
        self.host = QWidget()
        self.host.resize(700, 500)
        self.viewer = viewer_module.ViewerPane(self.host)
        self.viewer.resize(700, 500)
        self.viewer.active = True
        self.viewer.view_button.setChecked(True)
        self.viewer.show_view()
        self.host.show()
        self.addCleanup(self.dispose)

    def dispose(self):
        # Web pages must be gone before their profiles, or Qt WebEngine warns at exit.
        self.viewer._retire_live()
        for _ in range(3):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            APP.processEvents()
        self.host.deleteLater()
        for _ in range(3):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            APP.processEvents()

    def open(self, address):
        self.viewer.address.setText(address)
        with patch.object(viewer_module, "parse_address",
                          return_value=replace(parse_address(address), device_ip=True)):
            self.viewer.open_address()

    def test_device_error_page_is_shown_with_its_status(self):
        class Device(BaseHTTPRequestHandler):
            def do_GET(self):
                body = MISSING.encode()
                self.send_response(404)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Device)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=3)))
        self.open(f"http://127.0.0.1:{server.server_port}/")
        until(lambda: self.viewer.status.text().startswith("The device answered"),
              f"Status stayed {self.viewer.status.text()!r}")
        self.assertIn("HTTP 404 Not Found", self.viewer.status.text())
        self.assertIs(self.viewer.content.currentWidget(), self.viewer.live, "The board's message is hidden")
        until(lambda: MISSING in page_text(self.viewer.live), "The board's own words were not shown")

    def test_nothing_answering_still_says_connection_failed(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.open(f"http://127.0.0.1:{port}/")
        until(lambda: self.viewer.status.text().startswith("Connection failed"),
              f"Status stayed {self.viewer.status.text()!r}")
        self.assertNotIn("net::", self.viewer.status.text())

    def test_status_words(self):
        self.assertEqual(viewer_module.device_answer(500),
                         "The device answered: HTTP 500 Internal Server Error. Its message is below.")
        self.assertEqual(viewer_module.failure_reason("net::ERR_CONNECTION_REFUSED"), "connection refused")


if __name__ == "__main__":
    unittest.main()
