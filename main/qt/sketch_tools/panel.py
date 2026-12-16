"""The shared sidebar and its read-only view of the current sketch."""
from __future__ import annotations

from pathlib import Path
from threading import Thread

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QSizePolicy, QVBoxLayout
from shiboken6 import isValid

from main.core.log_colors import glass_inks
from main.core.sketch_project import PROJECT_SOURCES
from main.qt.glass import PaneTabs, WorkspaceTabBar
from main.qt.icons import tab_icon
from main.qt.theme import glass_tokens, liquid_button_sheet

from .boards import board_choice
from .source import bundle_page, extract_pages, scan_project
from .viewer import ViewerPane
from .wiring import WiringPane
from .wiring_dialogs import WorkbenchDialog, add_text_body, open_schematic_guide, wiring_comment_instruction
from .wiring_model import WiringAnalysis, analyze_project_gpio


_TABS = (
    ("AI Assistant", "AI Assistant", "ai"),
    ("HTML Preview", "HTML Preview", "globe"),
    ("Schematic", "Schematic", "memory"),
)
_TAB_INSET = 9
_ICON_CHIP_WIDTH = 38
_NO_BOARD = "No board selected"
_NO_WIRING_COMMENT = "No wiring comment found"
_READING_WIRING = "Reading wiring comments…"


class _SketchReader:
    """Reuse analysis for the last bounded source snapshot on the scan worker."""

    def __init__(self):
        self._sources = {}
        self._pages = {}
        self._cpp = {}
        self._analysis = WiringAnalysis((), ())

    def read(self, root, buffers, preferred):
        sources, notice = scan_project(root, buffers, preferred) if root is not None else ({}, "")
        if sources != self._sources:
            pages = {path: self._pages[path] if self._sources.get(path) == text else extract_pages(text, path.name)
                     for path, text in sources.items()}
            self._analysis = analyze_project_gpio(sources, cpp_cache=self._cpp)
            self._pages, self._sources = pages, sources
        # A Web Bundle page takes its stylesheets and scripts as they are now, so a style.css edit shows too.
        pages = tuple((path, bundle_page(page, path, sources) if path.suffix.lower() == ".html" else page)
                      for path in sources for page in self._pages[path])
        return pages, self._analysis, notice


class _SideTabBar(WorkspaceTabBar):
    disabled_tab_clicked = Signal(int)

    def mousePressEvent(self, event):
        index = self.tabAt(event.position().toPoint())
        if index >= 0 and not self.isTabEnabled(index) and event.button() == Qt.MouseButton.LeftButton:
            self.disabled_tab_clicked.emit(index)
            event.accept()
            return
        super().mousePressEvent(event)


class WorkspaceTools(PaneTabs):
    reveal_requested = Signal()
    _scan_finished = Signal(int, object)

    def __init__(self, assistant, backend, editor, parent):
        super().__init__(parent)

        self.setObjectName("workspace-tabs")
        self.setProperty("sidePanel", True)
        self.setDocumentMode(True)
        self.setUsesScrollButtons(False)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumWidth(120)
        self._bar = _SideTabBar(self)
        self.setTabBar(self._bar)
        self._bar.setAccessibleName("Workbench")
        self._bar.setIconSize(QSize(18, 18))
        self._bar.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._text_tab_width = None
        self._assistant = assistant
        self._backend = backend
        self._editor = editor
        self._project = self._project_path()
        self._wifi_board = False  # A Wi-Fi (OTA) port is selected: View opens without sketch HTML.
        self._printed_device = ""  # Serial Monitor printed a board's LAN address: View can open it too.
        self._pending_tab = None
        self._tool_notice = None
        self._closed = False
        self._revision = 0
        self._applied = -1
        self._scanning = False
        self._source_reader = _SketchReader()
        self._reload_preview = False
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.setInterval(300)
        self._scan_timer.timeout.connect(self._start_scan)
        self._scan_finished.connect(self._finish_scan, Qt.ConnectionType.QueuedConnection)

        self.viewer = ViewerPane(self)
        self.wiring = WiringPane(self)
        self.addTab(assistant, _TABS[0][0])
        self._html_index = self.addTab(self.viewer, _TABS[1][0])
        self._wiring_index = self.addTab(self.wiring, _TABS[2][0])
        for index, (title, _, _) in enumerate(_TABS):
            self._bar.setAccessibleTabName(index, title)
            self.setTabToolTip(index, title)
        self._update_tab_availability()
        self.currentChanged.connect(self._sync_active_tool)
        self._bar.disabled_tab_clicked.connect(self._unavailable_tab_clicked)
        self.viewer.reload_requested.connect(self._reload_html)
        self.wiring.help_button.clicked.connect(self._open_schematic_guide)
        self.wiring.source_line_selected.connect(self._go_to_pin_reference)
        self._editor.bridge.source_snapshot_changed.connect(self.invalidate_source)
        self.refresh_board()
        self.port_changed({"port": getattr(backend, "current_port", "")})

    def _project_path(self):
        path = getattr(self._backend, "sketch_dir_path", None)
        return Path(path) if path else None

    def project_changed(self, payload):
        root = self._project_path()
        if root != self._project and not payload.get("preserve_buffers"):
            self._pending_tab = None
            self._printed_device = ""
            self._reload_preview = False
            self.viewer.reset_for_project()
            self.wiring.set_source(root, ())
            self.port_changed({"port": getattr(self._backend, "current_port", "")})
        self._project = root
        self.refresh_board()
        self.invalidate_source()

    def port_changed(self, payload=None):
        """A Wi-Fi (OTA) board's page opens in View in the background, even without sketch HTML."""
        from main.core.ota import is_network_port
        port = str((payload or {}).get("port") or "")
        self._wifi_board = is_network_port(port)
        if self._wifi_board:
            self.viewer.suggest_device(port)
        self._update_tab_availability()

    def device_seen(self, url):
        """An address printed in Serial Monitor enables HTML Preview, with View's address filled in."""
        if self._project is None or url == self._printed_device:
            return
        self._printed_device = url
        self.viewer.offer_device(url)
        self._update_tab_availability()

    def refresh_board(self, *_):
        name = getattr(self._backend, "current_board", "")
        resolver = getattr(self._backend, "_resolve_board_info", None)
        details = resolver(name) if name and resolver is not None else {}
        self.wiring.set_board(board_choice(name, details) if name else None)
        self._update_tab_availability()

    def invalidate_source(self, *_):
        if self._closed:
            return
        self._revision += 1
        if self.isVisible():
            self._update_tab_availability()
            if self._project is not None and not self.isTabEnabled(self._html_index):
                self.setTabToolTip(self._html_index, "Reading sketch HTML…")
            self._scan_timer.start()

    def _reload_html(self):
        self._reload_preview = True
        self.invalidate_source()
        self._start_scan()

    def _start_scan(self):
        if self._closed or not self.isVisible() or self._scanning:
            return
        self._scan_timer.stop()
        self._scanning = True
        revision, root = self._revision, self._project
        buffers = self._editor.bridge.source_snapshots()
        preferred = getattr(self._backend, "active_file_path", "")

        def read():
            try:
                result = self._source_reader.read(root, buffers, preferred)
            except (OSError, ValueError, RecursionError):
                result = None
            try:
                if isValid(self):
                    self._scan_finished.emit(revision, result)
            except RuntimeError:
                pass  # The workspace closed during disk I/O.

        Thread(target=read, name="Sketch tools sources", daemon=True).start()

    def _finish_scan(self, revision, result):
        self._scanning = False
        if self._closed:
            return
        if revision != self._revision or not self.isVisible():
            if self.isVisible() and not self._scan_timer.isActive():
                self._start_scan()
            return
        self._applied = revision
        pages, analysis, notice = result or ((), None, "Could not read the sketch for preview.")
        references = analysis.references if analysis is not None else ()
        issues = analysis.issues if analysis is not None else ()
        reload_preview, self._reload_preview = self._reload_preview, False
        self.viewer.set_pages(pages, notice, reload_preview=reload_preview)
        self.wiring.set_source(self._project, references, issues)
        pending_tab, self._pending_tab = self._pending_tab, None
        self._update_tab_availability()
        if self.isVisible() and self.currentWidget() is self.viewer:
            self.viewer.set_active(True, preview_ready=True)
        if pending_tab is not None:
            if self.isTabEnabled(pending_tab):
                self.setCurrentIndex(pending_tab)
            else:
                self._unavailable_tab_clicked(pending_tab)

    def _viewing_device(self) -> bool:
        return (self._project is not None and self.currentWidget() is self.viewer
                and self.viewer.view_button.isChecked())

    def _update_tab_availability(self):
        board_selected = self.wiring.has_sketch_board
        checking_wiring = self._applied != self._revision
        showing_wiring = self.currentWidget() is self.wiring and self.isTabEnabled(self._wiring_index)
        wiring_available = self.wiring.can_open and (not checking_wiring or showing_wiring)
        viewing_device = self._viewing_device()
        available = {
            self._html_index: self._project is not None and (self.viewer.has_preview or self._wifi_board
                                                             or bool(self._printed_device)),
            self._wiring_index: wiring_available,
        }
        if not available.get(self.currentIndex(), True) and not viewing_device:
            fallback = next((index for index, enabled in available.items() if enabled), 0)
            self.setTabEnabled(fallback, True)
            self.setCurrentIndex(fallback)
        html_available = available[self._html_index]
        if self.isTabEnabled(self._html_index) != html_available:
            # Disable tab navigation independently of the View page, which
            # also has an explicit entry point through Serial Monitor links.
            if viewing_device and not html_available:
                with QSignalBlocker(self._bar):
                    self._bar.setTabEnabled(self._html_index, False)
                    self._bar.setCurrentIndex(self._html_index)
            else:
                self._bar.setTabEnabled(self._html_index, html_available)
        html_reason = ("No sketch open" if self._project is None else
                       "No HTML found in this sketch. Select a Wi-Fi (OTA) port, or print the board's "
                       "IP address in Serial Monitor, to view its page.")
        self.setTabToolTip(self._html_index, _TABS[self._html_index][0] if html_available else html_reason)
        wiring_reason = _NO_BOARD
        if board_selected:
            wiring_reason = _READING_WIRING if checking_wiring else _NO_WIRING_COMMENT
            if not checking_wiring and self.wiring.first_issue():
                wiring_reason = "Check the wiring comment"
        self.setTabEnabled(self._wiring_index, wiring_available)
        self.setTabToolTip(self._wiring_index, _TABS[self._wiring_index][0] if wiring_available else wiring_reason)

    def _unavailable_tab_clicked(self, index):
        if index != self._wiring_index:
            return
        if not self.wiring.has_sketch_board:
            self._pending_tab = None
            self._open_tool_notice(
                _NO_BOARD,
                "In Controls, click the Board field, choose your board, and click Select Board.",
                "Instructions",
                self._open_schematic_guide,
                width=420,
            )
            return
        if self._applied != self._revision:
            self._pending_tab = index
            self._start_scan()
            return
        issue = self.wiring.first_issue()
        title = "Check the wiring comment" if issue else _NO_WIRING_COMMENT
        message = (f"{issue.path.name}, line {issue.line}\n{issue.message}" if issue else
                   wiring_comment_instruction(micropython=getattr(self._backend, "is_micropython", False) is True))
        self._open_tool_notice(title, message, "Pin comments",
                               lambda: self._open_schematic_guide(pin_comments=True))

    def _open_schematic_guide(self, *, pin_comments=False):
        open_schematic_guide(self.window(), pin_comments=pin_comments,
                             micropython=getattr(self._backend, "is_micropython", False) is True)

    def _open_tool_notice(self, title, message, action_label="", action=None, *, width=350):
        if self._tool_notice is not None:
            return
        dialog = self._tool_notice = WorkbenchDialog(self.window(), QSize(width, 130), fit_text=True)
        dialog.setWindowTitle(title)
        layout = QVBoxLayout(dialog)
        body = add_text_body(layout)
        notice = QLabel(message, body.parentWidget())
        notice.setTextFormat(Qt.TextFormat.PlainText)
        notice.setWordWrap(True)
        body.addWidget(notice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok, dialog)
        buttons.accepted.connect(dialog.accept)
        if action is not None:
            extra = buttons.addButton(action_label, QDialogButtonBox.ButtonRole.ActionRole)

            def schedule_action():
                if isValid(self) and not self._closed:
                    QTimer.singleShot(0, self, action)

            def open_action():
                dialog.destroyed.connect(schedule_action)
                dialog.accept()

            extra.clicked.connect(open_action)
        layout.addWidget(buttons)
        dialog.finished.connect(self._forget_tool_notice)
        dialog.open()

    def _forget_tool_notice(self):
        self._tool_notice = None

    def _go_to_pin_reference(self, path, line):
        if path and path.parent == self._project and path.suffix.lower() in PROJECT_SOURCES:
            self._editor.goto_line(str(path), line)

    def show_device(self, address):
        if self._project is None:
            return False
        self._printed_device = address.url  # The tab stays reachable while its page is open.
        self.viewer.select_device(address)
        self.setCurrentWidget(self.viewer)
        self.reveal_requested.emit()
        return True

    def _sync_active_tool(self, *_):
        if self._closed:
            return
        visible = self.isVisible()
        current = self.currentWidget()
        if not self.isTabEnabled(self.currentIndex()) and not self._viewing_device():
            self._update_tab_availability()
            return
        self._pending_tab = None
        show_viewer = visible and current is self.viewer
        self.viewer.set_active(show_viewer, preview_ready=show_viewer and self._applied == self._revision)
        self.wiring.set_active(visible and current is self.wiring)
        if current is not self.wiring and self._applied != self._revision and self.isTabEnabled(self._wiring_index):
            self._update_tab_availability()
        if visible and current is self._assistant:
            self._assistant.ensure_started()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_tabs()

    def showEvent(self, event):
        super().showEvent(event)
        self.invalidate_source()
        self._sync_active_tool()
        self._fit_tabs()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._scan_timer.stop()
        self._pending_tab = None
        self.viewer.set_active(False)
        self.wiring.set_active(False)

    def _fit_tabs(self):
        bar = self._bar
        available = self.width() - 2 * _TAB_INSET
        base = len(_TABS) * _ICON_CHIP_WIDTH
        if self._text_tab_width is None:
            bar.set_compact_labels(None)
            self._set_tab_mode(compact=False, dense=False)
            bar.ensurePolished()
            self._text_tab_width = sum(bar.tabSizeHint(index).width() for index in range(self.count()))
        compact = available < self._text_tab_width
        dense = available < base
        self._set_tab_mode(compact, dense)
        short = [label for _, label, _ in _TABS]
        reveal = compact and not dense and base + max(map(bar.label_extent, short)) <= available
        bar.set_compact_labels(short if reveal else None)

    def _set_tab_mode(self, compact, dense):
        bar = self._bar
        if (bool(bar.property("iconOnly")), bool(bar.property("denseIcons"))) != (compact, dense):
            bar.setProperty("iconOnly", compact)
            bar.setProperty("denseIcons", dense)
            bar.setIconSize(QSize(16, 16) if dense else QSize(18, 18))
            bar.style().unpolish(bar)
            bar.style().polish(bar)
        for index, (title, _, _) in enumerate(_TABS):
            text = "" if compact else title
            if self.tabText(index) != text:
                self.setTabText(index, text)

    def apply_theme(self, mode):
        for index, (_, _, glyph) in enumerate(_TABS):
            self.setTabIcon(index, tab_icon(glyph, 18))
        glass = glass_tokens(mode)
        warning = glass_inks(mode)["warning"]
        self.setStyleSheet(f"""
            QTabWidget#workspace-tabs[sidePanel="true"]::tab-bar {{ left: {_TAB_INSET}px; }}
            QTabWidget#workspace-tabs[sidePanel="true"]::pane {{ padding: 0 4px 4px 4px; }}
            QTabWidget#workspace-tabs[sidePanel="true"] QTabBar::tab:disabled {{
                color: {glass['disabled_ink']}; background: {glass['button_disabled']};
            }}
            QLabel#viewer-status {{ background: {glass['reading_alt']}; border-radius: 6px; padding: 2px 5px; }}
            QLabel#viewer-empty {{ background: {glass['reading']}; border-radius: 6px; }}
            QLabel#wiring-beta {{
                background: {glass['accent_bottom']}; border: 1px solid {glass['rim']};
                padding: 2px 6px; border-radius: 8px; font-size: 11px; font-weight: 600;
            }}
            QPushButton#wiring-warning-button:enabled {{ color: {warning}; }}
            QComboBox#schematic-pin-count {{ padding-left: 6px; padding-right: 3px; }}
            QScrollArea#wiring-scroll, QWidget#wiring-details {{ background: transparent; }}
            """ + liquid_button_sheet(mode, selector='QPushButton[viewerMode="true"]', padding="4px 4px")
            + liquid_button_sheet(mode, "accent", selector='QPushButton[viewerMode="true"]:checked', padding="4px 4px")
            + liquid_button_sheet(mode, selector='QPushButton[viewerIcon="true"]', padding="3px")
            + liquid_button_sheet(mode, selector='QPushButton[wiringAction="true"]', padding="4px 4px")
            + liquid_button_sheet(mode, selector='QPushButton[wiringZoom="true"]', padding="2px")
        )
        self._text_tab_width = None
        self._fit_tabs()
        self.viewer.apply_theme()
        self.wiring.apply_theme()

    def shutdown(self):
        self._closed = True
        self._scan_timer.stop()
        self.viewer.shutdown()
        self.wiring.shutdown()
