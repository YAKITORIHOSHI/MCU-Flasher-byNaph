"""The shared sidebar and its read-only view of the current sketch."""
from __future__ import annotations

from pathlib import Path
from threading import Thread

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QSizePolicy, QVBoxLayout
from shiboken6 import isValid

from main.core.log_colors import glass_inks
from main.qt.glass import PaneTabs, WorkspaceTabBar
from main.qt.icons import tab_icon
from main.qt.theme import glass_tokens, liquid_button_sheet

from .boards import board_choice
from .source import extract_pages, scan_project
from .viewer import ViewerPane
from .wiring import WiringPane
from .wiring_dialogs import WorkbenchDialog, add_text_body, open_schematic_guide
from .wiring_model import WiringAnalysis, analyze_project_gpio


_TABS = (
    ("AI Assistant", "AI Assistant", "ai"),
    ("HTML Preview", "HTML Preview", "globe"),
    ("Schematic", "Schematic", "memory"),
)
_TAB_INSET = 9
_ICON_CHIP_WIDTH = 38
_NO_BOARD = "No board selected"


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
        pages = tuple((path, page) for path in sources for page in self._pages[path])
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
        from main.core.board_catalog import SUPPORTED_BOARDS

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
        self._pending_tab = None
        self._pending_device = None
        self._tool_notice = None
        self._has_html = False
        self._has_gpio = False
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
        self.wiring = WiringPane(self, SUPPORTED_BOARDS.snapshot)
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
        self.wiring.source_line_selected.connect(self._go_to_pin_reference)
        self._editor.bridge.source_snapshot_changed.connect(self.invalidate_source)
        self.refresh_board()

    def _project_path(self):
        path = getattr(self._backend, "sketch_dir_path", None)
        return Path(path) if path else None

    def project_changed(self, payload):
        root = self._project_path()
        if root != self._project and not payload.get("preserve_buffers"):
            self._pending_tab = None
            self._pending_device = None
            self._reload_preview = False
            self._has_html = self._has_gpio = False
            self.viewer.reset_for_project()
            self.viewer.device_selected.emit(None)
            self.wiring.set_source(root, ())
            self._update_tab_availability()
        self._project = root
        self.refresh_board()
        self.invalidate_source()

    def refresh_board(self, *_):
        name = getattr(self._backend, "current_board", "")
        resolver = getattr(self._backend, "_resolve_board_info", None)
        details = resolver(name) if name and resolver is not None else {}
        self.wiring.set_board(board_choice(name, details) if name else None)
        self._update_tab_availability()

    def refresh_catalog(self, *_):
        self.refresh_board()
        self.wiring.refresh_catalog()

    def invalidate_source(self, *_):
        if self._closed:
            return
        self._revision += 1
        if self._needs_scan():
            if not self.isTabEnabled(self._html_index):
                self.setTabToolTip(self._html_index, "Reading sketch HTML…")
            if self.wiring.has_sketch_board and not self.isTabEnabled(self._wiring_index):
                self.setTabToolTip(self._wiring_index, "Reading sketch GPIO…")
            self._scan_timer.start()

    def _needs_scan(self):
        return self.isVisible() or self._pending_device is not None

    def _reload_html(self):
        self._reload_preview = True
        self.invalidate_source()
        self._start_scan()

    def _start_scan(self):
        if self._closed or not self._needs_scan() or self._scanning:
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
        if revision != self._revision or not self._needs_scan():
            if self._needs_scan() and not self._scan_timer.isActive():
                self._start_scan()
            return
        self._applied = revision
        pages, analysis, notice = result or ((), None, "Could not read the sketch for preview.")
        references = analysis.references if analysis is not None else ()
        issues = analysis.issues if analysis is not None else ()
        self._has_html = bool(pages)
        self._has_gpio = any(ref.configured for ref in references)
        reload_preview, self._reload_preview = self._reload_preview, False
        self.viewer.set_pages(pages, notice, reload_preview=reload_preview)
        self.wiring.set_source(self._project, references, issues)
        pending_tab, self._pending_tab = self._pending_tab, None
        pending_device, self._pending_device = self._pending_device, None
        self._update_tab_availability()
        if self.isVisible() and self.currentWidget() is self.viewer:
            self.viewer.set_active(True)
        if pending_device is not None:
            if self._has_html:
                self.viewer.select_device(pending_device)
                self.setCurrentWidget(self.viewer)
                self.reveal_requested.emit()
            else:
                self._show_no_html()
        elif pending_tab is not None:
            if self.isTabEnabled(pending_tab):
                self.setCurrentIndex(pending_tab)
            else:
                self._unavailable_tab_clicked(pending_tab)

    def _update_tab_availability(self):
        board_selected = self.wiring.has_sketch_board
        available = {
            self._html_index: self._has_html,
            self._wiring_index: board_selected and self._has_gpio,
        }
        if not available.get(self.currentIndex(), True):
            fallback = next((index for index, enabled in available.items() if enabled), 0)
            self.setTabEnabled(fallback, True)
            self.setCurrentIndex(fallback)
        wiring_reason = "No GPIO configured" if board_selected else _NO_BOARD
        for index, empty in ((self._html_index, "No HTML found"), (self._wiring_index, wiring_reason)):
            self.setTabEnabled(index, available[index])
            self.setTabToolTip(index, _TABS[index][0] if available[index] else empty)

    def _unavailable_tab_clicked(self, index):
        self._pending_device = None
        if index == self._wiring_index and not self.wiring.has_sketch_board:
            self._pending_tab = None
            self._open_tool_notice(
                _NO_BOARD,
                "1. In Controls, click the Board field. Choose your board and click Select Board.\n\n"
                "2. Configure a GPIO pin in your sketch with pinMode(), a supported library, or a pin comment.\n\n"
                "3. Open Workbench and select Schematic.",
                "Instructions",
                lambda: open_schematic_guide(self.window()),
                width=420,
            )
            return
        if self._applied != self._revision:
            self._pending_tab = index
            self._start_scan()
            return
        if index == self._html_index:
            self._show_no_html()
            return
        issue = self.wiring.first_issue()
        message = (f"{issue.path.name}, line {issue.line}\n{issue.message}" if issue else
                   "Add a pin comment, call pinMode(), or configure a pin in a supported library.")
        self._open_tool_notice("No GPIO configured", message, "Pin comments",
                               lambda: open_schematic_guide(self, pin_comments=True))

    def _show_no_html(self):
        self._open_tool_notice("No HTML found", "Add HTML to the current sketch to enable this tab.")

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
        if path and path.parent == self._project and path.suffix.lower() in {".ino", ".c", ".cpp", ".h", ".hpp", ".txt"}:
            self._editor.goto_line(str(path), line)

    def show_device(self, address):
        self._pending_tab = None
        self._pending_device = address
        self.invalidate_source()
        self._start_scan()

    def _sync_active_tool(self, *_):
        if self._closed:
            return
        visible = self.isVisible()
        current = self.currentWidget()
        if current is self.wiring and not self.wiring.has_sketch_board:
            self._update_tab_availability()
            return
        self._pending_tab = None
        self._pending_device = None
        self.viewer.set_active(visible and current is self.viewer and self._applied == self._revision)
        self.wiring.set_active(visible and current is self.wiring)
        if visible and current is self._assistant:
            self._assistant.ensure_started()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_tabs()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_active_tool()
        self._fit_tabs()
        self.invalidate_source()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._scan_timer.stop()
        self._pending_tab = None
        self._pending_device = None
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
            QScrollArea#wiring-scroll, QWidget#wiring-details {{ background: transparent; }}
            """ + liquid_button_sheet(mode, selector='QPushButton[viewerMode="true"]', padding="4px 4px")
            + liquid_button_sheet(mode, "accent", selector='QPushButton[viewerMode="true"]:checked', padding="4px 4px")
            + liquid_button_sheet(mode, selector='QPushButton[viewerIcon="true"]', padding="3px")
        )
        self._text_tab_width = None
        self._fit_tabs()
        self.viewer.apply_theme()
        self.wiring.apply_theme()

    def shutdown(self):
        self._closed = True
        self._scan_timer.stop()
        self.viewer.set_active(False)
        self.wiring.close_browser()
