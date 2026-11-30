"""The read-only sketch preview and the explicitly opened MCU web session."""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QUrl, Signal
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


class ViewerPane(QWidget):
    device_selected = Signal(object)
    reload_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.active = False
        self.preview = self.live = None
        self._rendered = None
        self._pages: Sequence[tuple[Path, HtmlPage]] = ()
        self._picked_page = None
        self._source_notice = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 8)
        layout.setSpacing(6)
        modes = QHBoxLayout()
        modes.setSpacing(4)
        group = QButtonGroup(self)
        self.preview_button = QPushButton("Preview", self)
        self.live_button = QPushButton("Live", self)
        for button in (self.preview_button, self.live_button):
            button.setCheckable(True)
            button.setProperty("viewerMode", True)
            group.addButton(button)
            modes.addWidget(button)
        self.preview_button.setToolTip("Interact with the sketch's HTML with device requests blocked.")
        self.live_button.setToolTip("Open the device's web page and use its real controls.")
        self.preview_button.setChecked(True)
        self.preview_button.clicked.connect(self.show_preview)
        self.live_button.clicked.connect(self.start_live)
        modes.addStretch(1)
        layout.addLayout(modes)

        self.address = QLineEdit(self)
        self.address.setObjectName("device-address")
        self.address.setPlaceholderText("Device address")
        self.address.setAccessibleName("Device address")
        self.address.setToolTip("Enter the device address, such as 192.168.4.1, then press Enter or choose Live.")
        self.address.setClearButtonEnabled(True)
        self.address.setMaxLength(MAX_URL_LENGTH)
        self.address.textEdited.connect(self.show_preview)
        self.address.returnPressed.connect(self.start_live)
        layout.addWidget(self.address)

        documents = QHBoxLayout()
        documents.setSpacing(4)
        self.page_picker = QComboBox(self)
        self.page_picker.setAccessibleName("Sketch HTML document")
        self.page_picker.setPlaceholderText("Sketch HTML")
        self.page_picker.setMinimumContentsLength(0)
        self.page_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.page_picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.page_picker.activated.connect(self._choose_page)
        install_combo_popup(self.page_picker)
        documents.addWidget(self.page_picker, 1)
        self._reload_button = ActionButton("", self, icon_name="reload")
        self._reload_button.setProperty("viewerIcon", True)
        self._reload_button.setToolTip("Reload")
        self._reload_button.setAccessibleName("Reload")
        self._reload_button.setFixedSize(28, 28)
        self._reload_button.clicked.connect(self.reload_current)
        documents.addWidget(self._reload_button)
        layout.addLayout(documents)

        self.status = QLabel("Device requests blocked", self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setObjectName("viewer-status")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(23)
        layout.addWidget(self.status)

        self.content = QStackedWidget(self)
        self.empty = QLabel("Add HTML to the current sketch to preview it.", self.content)
        self.empty.setTextFormat(Qt.TextFormat.PlainText)
        self.empty.setObjectName("viewer-empty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setMargin(12)
        self.content.addWidget(self.empty)
        layout.addWidget(self.content, 1)

    def set_pages(self, pages, notice="", *, reload_preview=False):
        if pages == self._pages and notice == self._source_notice:
            if reload_preview:
                self._render_preview(force=True)
            return
        self._pages, self._source_notice = pages, notice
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
        self.page_picker.setEnabled(bool(pages) and self.live is None)
        self._render_preview(force=reload_preview)

    def _choose_page(self, index):
        if 0 <= index < len(self._pages):
            path, page = self._pages[index]
            self._picked_page = (path, page.title, page.line)
        self._render_preview()

    def _render_preview(self, *, force=False):
        if not self.active or self.live is not None:
            return
        index = self.page_picker.currentIndex()
        self.page_picker.setEnabled(index >= 0)
        if index < 0:
            self.status.setText("No HTML found")
            self.status.setToolTip(self._source_notice)
            self.empty.setText("Add HTML to the current sketch to preview it.")
            self.content.setCurrentWidget(self.empty)
            return
        path, page = self._pages[index]
        label = f"Line {page.line} · Device requests blocked"
        self.status.setText(label)
        self.status.setToolTip(f"{path.name}\n{self._source_notice}".strip())
        if self.preview is None:
            surface = self.preview = BrowserSurface(self.content)
            surface.browser_page.loadingChanged.connect(lambda info: self._preview_loading(surface, info))
            self.content.addWidget(surface)
        self.content.setCurrentWidget(self.preview)
        if force or self._rendered != page.markup:
            self._rendered = page.markup
            self.preview.render_preview(page.markup)

    def _preview_loading(self, surface, info):
        if (self.preview is surface and self.active and self.live is None
                and info.status() == QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus
                and info.url() == surface.document.url):
            self._rendered = None
            self.empty.setText("Preview could not load. Choose Reload to try again.")
            self.content.setCurrentWidget(self.empty)

    def select_device(self, address: Address):
        self.address.setText(address.url)
        if self.live is not None and address.origin == self.live.gate.origin:
            self.live.load(QUrl(address.url))
        else:
            self.show_preview()

    def show_preview(self, *_):
        self._retire_live()
        self.preview_button.setChecked(True)
        self._render_preview()

    def start_live(self):
        if not self.active or not self._pages or self.live is not None:
            return
        address = parse_address(self.address.text().strip())
        if address is None:
            self.preview_button.setChecked(True)
            self.status.setText("Enter an HTTP or HTTPS device address.")
            self.address.setFocus()
            return

        self._retire_preview()
        self.device_selected.emit(address.origin)
        self.address.setText(address.url)
        self.live_button.setChecked(True)
        self.page_picker.setEnabled(False)
        surface = self.live = BrowserSurface(self.content, origin=address.origin)
        self.content.addWidget(surface)
        self.content.setCurrentWidget(surface)
        surface.browser_page.loadingChanged.connect(lambda info: self._live_loading(surface, info))
        surface.urlChanged.connect(lambda url: self._live_url(surface, url))
        self.status.setText("Connecting to the device…")
        self.status.setToolTip("")
        surface.load(QUrl(address.url))

    def _live_url(self, surface, url):
        if self.live is surface and surface.gate.permits(url, navigation=True, main=True):
            self.address.setText(url.toString(QUrl.ComponentFormattingOption.FullyEncoded))

    def _live_loading(self, surface, info):
        if self.live is not surface or not surface.gate.permits(info.url(), navigation=True, main=True):
            return
        state = QWebEngineLoadingInfo.LoadStatus
        match info.status():
            case state.LoadStartedStatus:
                self.status.setText("Connecting to the device…")
                self.content.setCurrentWidget(surface)
            case state.LoadSucceededStatus:
                self.status.setText("Device controls enabled")
            case state.LoadFailedStatus:
                self.status.setText("Connection failed")
                self.empty.setText("Check the device address and network, then choose Reload.")
                self.content.setCurrentWidget(self.empty)

    def reload_current(self):
        if self.live is not None:
            self.live.load(QUrl(self.address.text()))
        else:
            self.reload_requested.emit()

    def apply_theme(self):
        for surface in (self.preview, self.live):
            if surface is not None:
                surface.apply_theme(Theme.active_theme)

    def set_active(self, active: bool):
        if self.active == active:
            return
        self.active = active
        if active:
            self._render_preview()
        else:
            self._retire_live()
            self._retire_preview()
            self.preview_button.setChecked(True)

    def reset_for_project(self):
        self.address.clear()
        self._picked_page = None
        self._retire_live()
        self._retire_preview()
        self.preview_button.setChecked(True)
        self.set_pages(())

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
