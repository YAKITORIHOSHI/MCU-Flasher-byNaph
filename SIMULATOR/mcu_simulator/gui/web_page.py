"""The Web page of a board: MCU Flasher's HTML Preview. Preview shows the HTML in the sketch, and View the page that the
running board serves, at the board's own address. A board has it only while its sketch is a web app."""

from __future__ import annotations

import re
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtNetwork import QNetworkProxy
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from gui import theme
from gui.sketch_project import is_web_bundle_file
from gui.wireless import page_address
from main.qt.sketch_tools.serial_links import parse_address
from main.qt.sketch_tools.source import bundle_page, cpp_code, extract_pages

try:
    from main.qt.sketch_tools.viewer import ViewerPane
except ImportError:  # a runtime without Qt WebEngine
    ViewerPane = None

SERVERS = re.compile(r"\b(?:AsyncWebServer|WebServer(?:Secure)?|PsychicHttpServer|HTTPSServer|HTTPServer)\b|\bhttpd_start\s*\(")
DECLARED = re.compile(r"\b\w*Server(?:Secure)?\s+(\w+\s*[({][^;]*);")
PORT = re.compile(r"\b\w+\s*[({]\s*(\d{1,5})\b")
RAW_SERVER = re.compile(r"\b(?:WiFi|Network)Server\b")
# A server in MicroPython: a socket that listens, asyncio's own, or one of the usual libraries.
PYTHON_SERVER = re.compile(r"\.listen\s*\(|\bstart_server\s*\(|^\s*(?:from|import)\s+(?:microdot|picoweb|tinyweb|MicroWebSrv2?)\b", re.M)
PYTHON_PORT = re.compile(r"(?:\bbind\s*\(\s*\(|\bgetaddrinfo\s*\(|\bstart_server\s*\([^,]+,)\s*[^,()]*,\s*(\d{1,5})\b|\bport\s*=\s*(\d{1,5})\b")
_PYTHON_COMMENT = re.compile(r"^\s*#.*$", re.M)


@lru_cache(maxsize=64)
def _code(text: str) -> str:
    try:
        return cpp_code(text)
    except (ValueError, RecursionError):
        return ""


@lru_cache(maxsize=64)
def _pages_of(name: str, text: str) -> tuple:
    try:
        return tuple(extract_pages(text, name))
    except (ValueError, RecursionError):
        return ()


def html_pages(sketch) -> tuple:
    """Every page in a sketch: its Web Bundle first, with styles and scripts in place, then the HTML in its code."""
    files = sketch.all()
    web = {Path(name): text for name, text in files.items() if is_web_bundle_file(name)}
    found = [(path, bundle_page(page, path, web)) for path, text in web.items() if path.suffix.lower() in (".html", ".htm")
             for page in _pages_of(path.name if path.suffix.lower() == ".html" else path.stem + ".html", text)]
    found.sort(key=lambda row: (row[0].name != "index.html", row[0].name))
    return (*found, *((Path(name), page) for name, text in files.items() if not is_web_bundle_file(name) for page in _pages_of(name, text)))


def _python(sketch) -> list[str]:
    return [_PYTHON_COMMENT.sub("", text) for name, text in sketch.all().items() if name.endswith(".py")]


def server_ports(sketch) -> tuple[int, ...]:
    """The ports that a sketch names for its servers."""
    if sketch.is_python:
        found = (int(port) for text in _python(sketch) for ports in PYTHON_PORT.findall(text) for port in ports if port)
    else:
        found = (int(port) for name, text in sketch.all().items() if not is_web_bundle_file(name)
                 for line in DECLARED.findall(_code(text)) for port in PORT.findall(line))
    return tuple(dict.fromkeys(port for port in found if 0 < port < 65536))


def is_web_app(sketch) -> bool:
    """Whether somebody works on a page that the board shows: it has a web server, or HTML of its own."""
    if sketch.is_python:
        return any(map(PYTHON_SERVER.search, _python(sketch))) and bool(html_pages(sketch) or server_ports(sketch))
    code = [_code(text) for name, text in sketch.all().items() if not is_web_bundle_file(name)]
    pages = html_pages(sketch)
    return any(map(SERVERS.search, code)) or any(is_web_bundle_file(path.as_posix()) for path, _ in pages) or (
        bool(pages) and any(map(RAW_SERVER.search, code)))


if ViewerPane is not None:
    class _Viewer(ViewerPane):
        """MCU Flasher's pane, whose View goes to a simulated board through its proxy."""

        def __init__(self, parent, air, uid):
            super().__init__(parent)
            self._air, self._uid = air, uid
            self._run = None  # the address and port of the page that this run of the board serves
            self.address.setPlaceholderText("Address of the board")
            self.address.setToolTip("The address of this board, such as 192.168.1.140, then press Enter.")
            self.view_button.setToolTip("Open the page of the running board.")

        def follow(self, status) -> None:
            """Open the board's page when its server starts, and say so when it is gone."""
            run = (status.address, status.page) if status is not None and status.page else None
            if run == self._run:
                return
            self._run = run
            if run is None:
                self._retire_live()
                self._show_view("The board shows no page now", "Press Play. The page opens when the sketch has started its web server.")
            elif self.active:
                self.open_page()

        def open_page(self) -> None:
            address = parse_address(page_address(self._air.status[self._uid]))
            if address is not None:
                self._typed = False
                self.address.setText(address.url)
                self.show_view()
                self._open_live(address)

        def _open_live(self, address) -> None:
            proxy = QNetworkProxy(QNetworkProxy.ProxyType.Socks5Proxy, "127.0.0.1", self._air.proxy(self._uid))
            QNetworkProxy.setApplicationProxy(proxy)  # only pages of boards go out from this program's browser
            super()._open_live(address)
            gate = self.live.gate
            allowed = type(gate).permits.__get__(gate)

            def permits(url: QUrl, *, navigation: bool, main: bool) -> bool:
                """The page may use the other ports of its board too, as for a WebSocket."""
                if gate.origin and url.host() == gate.origin[1] and not main and not url.userInfo():
                    scheme = {"ws": "http", "wss": "https"}.get(url.scheme(), url.scheme())
                    url = QUrl(url)
                    url.setScheme(gate.origin[0] if scheme in ("http", "https") else scheme)
                    url.setPort(gate.origin[2])
                return allowed(url, navigation=navigation, main=main)

            gate.permits = permits

        def set_active(self, active, *, preview_ready=False) -> None:
            super().set_active(active, preview_ready=preview_ready)
            if active and self._run is not None and self.live is None and self._view_state[1] is not None:
                self.open_page()


class WebPage(QWidget):
    """One board's Web page. The browser starts when it is first looked at."""

    def __init__(self, air, uid, parent=None):
        super().__init__(parent)
        self._sketch = None
        theme.no_background(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.viewer = None
        if ViewerPane is not None:
            self.viewer = _Viewer(self, air, uid)
            layout.addWidget(self.viewer)
            self.viewer.reload_requested.connect(lambda: self.set_sketch(self._sketch, reload=True))
        else:
            note = QLabel("This setup has no browser of its own. Open the page from the router’s card in Inspector.")
            note.setWordWrap(True)
            layout.addWidget(note)
            layout.addStretch(1)
        self.apply_theme()

    def set_sketch(self, sketch, *, reload=False) -> None:
        self._sketch = sketch
        if self.viewer is not None and sketch is not None:
            self.viewer.set_pages(html_pages(sketch), reload_preview=reload)

    def refresh(self, shown: bool, status) -> None:
        """Called all the time while the board is chosen: whether the page is in view, and what the board's radio does."""
        if self.viewer is not None:
            self.viewer.set_active(shown, preview_ready=shown)
            self.viewer.follow(status)

    def apply_theme(self) -> None:
        if self.viewer is None:
            return
        from main.qt.theme import glass_tokens, liquid_button_sheet
        mode = theme.Theme.active_theme
        glass = glass_tokens(mode)
        buttons = 'QPushButton[viewerMode="true"]'
        self.setStyleSheet(
            f"QLabel#viewer-status {{ background: {glass['reading_alt']}; border-radius: 6px; padding: 2px 5px; }}"
            f"QLabel#viewer-empty {{ background: {glass['reading']}; border-radius: 6px; }}"
            + liquid_button_sheet(mode, selector=buttons, padding="4px 12px")
            + liquid_button_sheet(mode, "accent", selector=buttons + ":checked", padding="4px 12px")
            + liquid_button_sheet(mode, selector='QPushButton[viewerIcon="true"]', padding="3px"))
        self.viewer.apply_theme()

    def retire(self) -> None:
        if self.viewer is not None:
            self.viewer.shutdown()
