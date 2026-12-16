"""View HTML from the sketch or open the running device's web page."""
from __future__ import annotations

from collections.abc import Sequence
from http import HTTPStatus
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineCore import QWebEngineLoadingInfo
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QStackedWidget,
    QVBoxLayout, QWidget,
)

from main.core.theme import Theme
from main.qt.combo_popup import install_combo_popup
from main.qt.icons import ActionButton

from .browser import BrowserSurface
from .serial_links import Address, MAX_URL_LENGTH, parse_address
from .source import HtmlPage


_PREVIEW_EMPTY = "Add HTML to the current sketch to preview it."
_VIEW_EMPTY = "Enter the ESP32’s IP address or a web URL."


class ViewerPane(QWidget):
    reload_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.active = False
        self._preview_ready = False
        self.preview = self.live = None
        self._rendered = None
        self._pages: Sequence[tuple[Path, HtmlPage]] = ()
        self._picked_page = None
        self._source_notice = ""
        self._typed = False  # The address field holds an address someone typed.
        self._view_state = ("Device web page", _VIEW_EMPTY)  # status, then a message or None for the live page

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 8)
        layout.setSpacing(6)
        modes = QHBoxLayout()
        modes.setSpacing(4)
        group = QButtonGroup(self)
        self.preview_button = QPushButton("Preview", self)
        self.view_button = QPushButton("View", self)
        for button in (self.preview_button, self.view_button):
            button.setCheckable(True)
            button.setProperty("viewerMode", True)
            group.addButton(button)
            modes.addWidget(button)
        self.preview_button.setToolTip("Display the HTML from this sketch.")
        self.view_button.setToolTip("Open the running ESP32 web page.")
        self.preview_button.setChecked(True)
        self.preview_button.setEnabled(False)
        self.preview_button.clicked.connect(self.show_preview)
        self.view_button.clicked.connect(self.show_view)
        modes.addStretch(1)
        layout.addLayout(modes)

        self.controls = QStackedWidget(self)
        self.preview_controls = QWidget(self.controls)
        documents = QHBoxLayout(self.preview_controls)
        documents.setContentsMargins(0, 0, 0, 0)
        documents.setSpacing(4)
        self.page_picker = QComboBox(self.preview_controls)
        self.page_picker.setAccessibleName("Sketch HTML document")
        self.page_picker.setPlaceholderText("Sketch HTML")
        self.page_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.page_picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.page_picker.setEnabled(False)
        self.page_picker.activated.connect(self._choose_page)
        install_combo_popup(self.page_picker)
        documents.addWidget(self.page_picker, 1)
        self._reload_button = ActionButton("", self.preview_controls, icon_name="reload")
        self._reload_button.setProperty("viewerIcon", True)
        self._reload_button.setToolTip("Reload sketch HTML")
        self._reload_button.setAccessibleName("Reload sketch HTML")
        self._reload_button.setFixedSize(28, 28)
        self._reload_button.clicked.connect(self.reload_current)
        documents.addWidget(self._reload_button)
        self.controls.addWidget(self.preview_controls)

        self.view_controls = QWidget(self.controls)
        address_row = QHBoxLayout(self.view_controls)
        address_row.setContentsMargins(0, 0, 0, 0)
        address_row.setSpacing(4)
        self.address = QLineEdit(self.view_controls)
        self.address.setObjectName("device-address")
        self.address.setPlaceholderText("ESP32 IP or web URL")
        self.address.setAccessibleName("Device address")
        self.address.setToolTip("Enter an HTTP or HTTPS address, such as 192.168.4.1, then press Enter.")
        self.address.setClearButtonEnabled(True)
        self.address.setMaxLength(MAX_URL_LENGTH)
        self.address.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.address.textEdited.connect(self._address_edited)
        self.address.returnPressed.connect(self.open_address)
        address_row.addWidget(self.address, 1)
        self.open_button = ActionButton("", self.view_controls, icon_name="globe")
        self.open_button.setProperty("viewerIcon", True)
        self.open_button.setToolTip("Open or reload address")
        self.open_button.setAccessibleName("Open or reload address")
        self.open_button.setFixedSize(28, 28)
        self.open_button.clicked.connect(self.open_address)
        address_row.addWidget(self.open_button)
        self.controls.addWidget(self.view_controls)
        layout.addWidget(self.controls)

        self.status = QLabel("Reading sketch HTML…", self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setObjectName("viewer-status")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(23)
        layout.addWidget(self.status)

        self.content = QStackedWidget(self)
        self.empty = QLabel(_PREVIEW_EMPTY, self.content)
        self.empty.setTextFormat(Qt.TextFormat.PlainText)
        self.empty.setObjectName("viewer-empty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setMargin(8)
        self.content.addWidget(self.empty)
        layout.addWidget(self.content, 1)

    @property
    def has_preview(self) -> bool:
        return bool(self._pages)

    def set_pages(self, pages, notice="", *, reload_preview=False):
        if pages == self._pages and notice == self._source_notice:
            if reload_preview:
                self._render_preview(force=True)
            return
        self._pages, self._source_notice = pages, notice
        self.preview_button.setEnabled(self.has_preview)
        self.preview_button.setToolTip("Display the HTML from this sketch." if self.has_preview else
                                       "\n".join(filter(None, (_PREVIEW_EMPTY, notice))))
        selected = 0
        with QSignalBlocker(self.page_picker):
            self.page_picker.clear()
            for index, (path, page) in enumerate(pages):
                title = path.name if page.title == path.name else f"{page.title} · {path.name}"
                self.page_picker.addItem(title)
                self.page_picker.setItemData(index, f"{title} · line {page.line}", Qt.ItemDataRole.ToolTipRole)
                if self._picked_page == (path, page.title, page.line):
                    selected = index
            self.page_picker.setCurrentIndex(selected if pages else -1)
        self._render_preview(force=reload_preview)

    def _choose_page(self, index):
        if 0 <= index < len(self._pages):
            path, page = self._pages[index]
            self._picked_page = (path, page.title, page.line)
        self._render_preview()

    def _show_empty(self, status, text, tooltip=""):
        self.status.setText(status)
        self.status.setToolTip(tooltip)
        self.empty.setText(text)
        self.content.setCurrentWidget(self.empty)

    def _render_preview(self, *, force=False):
        if not self.active or not self.preview_button.isChecked():
            return
        index = self.page_picker.currentIndex()
        self.page_picker.setEnabled(self._preview_ready and index >= 0)
        if not self._preview_ready:
            self._show_empty("Reading sketch HTML…", "")
            return
        if index < 0:
            # Without sketch HTML Preview is grayed out, and View still opens a board's page.
            self._retire_preview()
            self.show_view()
            return
        path, page = self._pages[index]
        self.status.setText(f"Line {page.line} · Sketch preview")
        self.status.setToolTip(f"{path.name}\n{self._source_notice}".strip())
        if self.preview is None:
            surface = self.preview = BrowserSurface(self.content)
            surface.browser_page.loadingChanged.connect(lambda info: self._preview_loading(surface, info))
            surface.renderProcessTerminated.connect(lambda *_: self._preview_failed(surface))
            self.content.addWidget(surface)
        self.content.setCurrentWidget(self.preview)
        if force or self._rendered != page.markup:
            self._rendered = page.markup
            self.preview.render_preview(page.markup)

    def _preview_loading(self, surface, info):
        if (self.preview is surface and info.status() == QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus
                and info.url() == surface.document.url):
            self._preview_failed(surface)

    def _preview_failed(self, surface):
        if self.preview is surface:
            self._retire_preview()
            if self.preview_button.isChecked():
                self._show_empty("Preview could not load", "Choose Reload to try again.")

    def suggest_device(self, host: str):
        """The selected Wi-Fi board's page opens in View in the background; an address someone typed stays."""
        if self._typed and self.address.text().strip():
            return
        address = parse_address(f"http://[{host}]/" if ":" in host else f"http://{host}/")
        if address is None or (self.live is not None and self.live.gate.origin == address.origin
                                and self._view_state[1] is None):
            return  # Already open or opening; a failed page tries again.
        self._typed = False
        self.address.setText(address.url)
        self._open_live(address)

    def offer_device(self, url: str):
        """Fill in a printed board address for View; the page opens when someone asks."""
        if not (self._typed and self.address.text().strip()) and self.live is None:
            self.address.setText(url)

    def select_device(self, address: Address):
        """A device address clicked in Serial Monitor opens in View at once."""
        self._typed = False
        self.address.setText(address.url)
        self.show_view()
        self._open_live(address)

    # Both pages stay loaded while the other mode shows; only a new address or sketch replaces them.
    def show_preview(self):
        self.preview_button.setChecked(True)
        self.controls.setCurrentWidget(self.preview_controls)
        self._render_preview()

    def show_view(self):
        self.view_button.setChecked(True)
        self.controls.setCurrentWidget(self.view_controls)
        self._show_view(*self._view_state)

    def _show_view(self, status, message=None):
        """View's state, shown now or when View is chosen again: a message, or the live page when None."""
        self._view_state = (status, message)
        if not self.view_button.isChecked():
            return
        if message is None and self.live is not None:
            self.status.setText(status)
            self.status.setToolTip("")
            self.content.setCurrentWidget(self.live)
        else:
            self._show_empty(status, message or _VIEW_EMPTY)

    def _address_edited(self, *_):
        self._typed = True
        self._retire_live()
        self._show_view("Device web page", _VIEW_EMPTY)

    def open_address(self):
        if not self.active or not self.view_button.isChecked():
            return
        address = parse_address(self.address.text().strip())
        if address is None:
            self._show_view("Invalid address", "Enter a valid HTTP or HTTPS address.")
            self.address.setFocus()
            return
        self.address.setText(address.url)
        if not address.device_ip:
            self._retire_live()
            opened = QDesktopServices.openUrl(QUrl(address.url))
            self._show_view("Opened in your browser" if opened else "Could not open your browser", _VIEW_EMPTY)
            return
        self._open_live(address)

    def _open_live(self, address: Address):
        if self.live is None or self.live.gate.origin != address.origin:
            self._retire_live()
            surface = self.live = BrowserSurface(self.content, origin=address.origin)
            self.content.addWidget(surface)
            surface.browser_page.loadingChanged.connect(lambda info: self._live_loading(surface, info))
            surface.renderProcessTerminated.connect(lambda *_: self._live_failed(surface, retire=True))
            surface.urlChanged.connect(lambda current: self._live_url(surface, current))
        self._show_view("Connecting to the device…")
        self.live.load(QUrl(address.url))

    def _live_url(self, surface, url):
        if self.live is surface and url.scheme() in {"http", "https"} and surface.gate.permits(url, navigation=True, main=True):
            self.address.setText(url.toString(QUrl.ComponentFormattingOption.FullyEncoded))

    def _live_loading(self, surface, info):
        if self.live is not surface or not surface.gate.permits(info.url(), navigation=True, main=True):
            return
        state = QWebEngineLoadingInfo.LoadStatus
        match info.status():
            case state.LoadStartedStatus:
                self._show_view("Connecting to the device…")
            case state.LoadSucceededStatus:
                self._show_view("Device controls enabled")
            case state.LoadFailedStatus:
                if info.errorDomain() == QWebEngineLoadingInfo.ErrorDomain.HttpStatusCodeDomain:
                    # The board answered with an error page (such as "Web Bundle index.html is
                    # missing."): show its own words, as a browser does, not "cannot connect".
                    self._show_view(device_answer(info.errorCode()))
                else:
                    self._live_failed(surface, reason=info.errorString())

    def _live_failed(self, surface, *, retire=False, reason=""):
        if self.live is surface:
            if retire:
                self._retire_live()
            cause = failure_reason(reason)
            self._show_view("Connection failed" + (f": {cause}" if cause else ""),
                            "Nothing answered at this address. Check the device address and network, "
                            "then open the address again.")

    def reload_current(self):
        if self.view_button.isChecked():
            self.open_address()
        else:
            self.reload_requested.emit()

    def apply_theme(self):
        for surface in (self.preview, self.live):
            if surface is not None:
                surface.apply_theme(Theme.active_theme)

    def set_active(self, active, *, preview_ready=False):
        if self.active == active and self._preview_ready == preview_ready:
            return
        self.active = active
        self._preview_ready = preview_ready
        if active:
            if self.preview_button.isChecked():
                self._render_preview()
        else:
            # A device page stays connected across tab switches; the sketch preview re-renders on return.
            self._retire_preview()

    def shutdown(self):
        self.set_active(False)
        self._retire_live()

    def reset_for_project(self):
        self.address.clear()
        self._typed = False
        self._picked_page = None
        self._preview_ready = False
        self._retire_preview()
        self._retire_live()
        self._view_state = ("Device web page", _VIEW_EMPTY)
        self.set_pages(())
        self.show_preview()

    def _retire_live(self):
        if self.live is not None:
            surface, self.live = self.live, None
            self.content.removeWidget(surface)
            surface.hide()
            surface.retire()

    def _retire_preview(self):
        if self.preview is not None:
            surface, self.preview = self.preview, None
            self.content.removeWidget(surface)
            surface.hide()
            surface.retire()
        self._rendered = None


def device_answer(code: int) -> str:
    """Status line for a device that answered with an HTTP error; its page shows below."""
    try:
        phrase = HTTPStatus(int(code)).phrase
    except ValueError:
        phrase = ""
    return f"The device answered: HTTP {code}" + (f" {phrase}" if phrase else "") + ". Its message is below."


def failure_reason(text: str) -> str:
    """Chromium's net::ERR_CONNECTION_REFUSED becomes "connection refused"."""
    text = str(text or "").strip()
    if text.startswith("net::ERR_"):
        text = text[len("net::ERR_"):].replace("_", " ").lower()
    return text[:120]
