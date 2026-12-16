#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.qt.console_panel — Build Console panel for MCU Flasher by Naph.

Displays the original build journal, including dividers and each compiler file.
Semantic colors, autoscroll, full retained-log copy and clear are built in.
"""
from __future__ import annotations

import re
import time
from itertools import islice

# pyrefly: ignore [missing-import]
from PySide6.QtCore import QTimer, Slot, Qt
# pyrefly: ignore [missing-import]
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor, QFont, QTextBlockUserData
# pyrefly: ignore [missing-import]
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPlainTextEdit,
    QPushButton, QCheckBox, QLabel, QFrame, QSizePolicy,
)
from main.qt.icons import ActionButton as QPushButton
from PySide6 import QtWidgets
from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon, QPainter, QPixmap
from main.qt.log_follow import LogFollow, preserve_log_view


class ConsolePanelHeader(QWidget):
    """Header bar for the Build Console tab."""

    def __init__(self, console: "ConsolePanel", parent: QWidget | None = None, backend=None):
        super().__init__(parent)
        self._console = console
        self._backend = backend
        self.setObjectName("console-header")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(36)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(8)
        self._header_layout = layout

        # Title
        title = QLabel("Build output", self)
        title.setProperty("role", "dim")
        self._title_lbl = title
        layout.addWidget(title)
        layout.addStretch()

        from main.core.config import load_gui_config
        cfg = load_gui_config()
        init_ts = bool(cfg.get("timestamp_enabled", False))
        self._console.set_timestamp_enabled(init_ts)

        # Auto-clear on action checkbox
        init_clear = bool(cfg.get("clear_console_on_action", True))
        self.cb_auto_clear = QCheckBox("Clear on Action", self)
        self.cb_auto_clear.setChecked(init_clear)
        self.cb_auto_clear.setToolTip("Clear build console before each compile/upload/clean/reset action")
        self.cb_auto_clear.stateChanged.connect(self._on_auto_clear_changed)
        if self._backend is not None:
            self._backend.clear_console_on_action = init_clear

        # Auto-clear serial on action checkbox
        init_clear_serial = bool(cfg.get("clear_serial_on_action", False))
        self.cb_auto_clear_serial = QCheckBox("Clear Serial on Action", self)
        self.cb_auto_clear_serial.setChecked(init_clear_serial)
        self.cb_auto_clear_serial.setToolTip("Clear serial monitor before each compile/upload/reset action")
        self.cb_auto_clear_serial.stateChanged.connect(self._on_auto_clear_serial_changed)
        if self._backend is not None:
            self._backend.clear_serial_on_action = init_clear_serial

        self.cb_serial_on_success = QCheckBox("Serial on Success", self)
        self.cb_serial_on_success.setChecked(bool(cfg.get("serial_on_success", True)))
        self.cb_serial_on_success.setToolTip("Switch to the Serial Monitor after a successful upload, flash or reset. "
                                             "A failed build or upload stays on the Build Console.")
        self.cb_serial_on_success.stateChanged.connect(self._on_serial_on_success_changed)

        # Autoscroll
        self.cb_autoscroll = QCheckBox("Auto-scroll", self)
        self.cb_autoscroll.setChecked(bool(cfg.get("build_autoscroll", True)))
        self._console.set_autoscroll(self.cb_autoscroll.isChecked())
        self.cb_autoscroll.setToolTip("Auto-scroll console output to bottom")
        self.cb_autoscroll.stateChanged.connect(self._on_autoscroll_changed)

        # Copy button
        btn_copy = QPushButton("Copy", self)
        btn_copy.setObjectName("btn-copy-console")
        btn_copy.setFixedHeight(26)
        btn_copy.setToolTip("Copy all retained build messages, including hidden warnings")
        btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_copy.clicked.connect(self._copy_console)
        self._btn_copy = btn_copy
        layout.addWidget(btn_copy)

        # Clear button
        btn_clear = QPushButton("Clear", self)
        btn_clear.setObjectName("btn-clear-console")
        btn_clear.setFixedHeight(26)
        btn_clear.setToolTip("Clear build console output buffer")
        btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear.clicked.connect(console.clear)
        self._btn_clear = btn_clear
        layout.addWidget(btn_clear)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.set_responsive_width(event.size().width())

    def set_responsive_width(self, width: int) -> None:
        """Adapt the title and buttons; the option checkboxes live in the footer."""
        self._current_responsive_width = width
        self._title_lbl.setVisible(width >= 280)
        self._is_ultra_compact = width < 850
        self._title_lbl.setText("Build" if self._is_ultra_compact else "Build output")
        self._btn_copy.set_icon("copy")
        self._btn_copy.setText("" if self._is_ultra_compact else "Copy")
        self._btn_clear.set_icon("clear")
        self._btn_clear.setText("" if self._is_ultra_compact else "Clear")
        if hasattr(self, "_header_layout"):
            spacing, margin = (8, 10) if width >= 1100 else (5, 6) if width >= 850 else (4, 4)
            self._header_layout.setSpacing(spacing)
            self._header_layout.setContentsMargins(margin, 4, margin, 4)

    def _on_timestamp_changed(self, state: int) -> None:
        is_checked = bool(state)
        from main.qt.preferences import save_display_preference
        if not save_display_preference("timestamp_enabled", is_checked, "Timestamps"):
            self.sync_timestamp(self._console._timestamp_enabled)
            return
        self._console.set_timestamp_enabled(is_checked)
        if self._backend is not None:
            self._backend.timestamp_enabled = is_checked
        from main.qt.signals import signals
        if hasattr(signals, "timestamp_toggled"):
            signals.timestamp_toggled.emit(is_checked)

    def sync_timestamp(self, checked: bool) -> None:
        if hasattr(self, "cb_timestamp") and self.cb_timestamp.isChecked() != checked:
            self.cb_timestamp.blockSignals(True)
            self.cb_timestamp.setChecked(checked)
            self.cb_timestamp.blockSignals(False)
        self._console.set_timestamp_enabled(checked)

    def _on_auto_clear_changed(self, state: int) -> None:
        is_checked = self.cb_auto_clear.isChecked()
        from main.qt.preferences import save_display_preference, restore_checkbox
        if not save_display_preference("clear_console_on_action", is_checked, "Clear build console on action"):
            restore_checkbox(self.cb_auto_clear, not is_checked)
            return
        if self._backend is not None:
            self._backend.clear_console_on_action = is_checked
        from main.qt.signals import signals
        if hasattr(signals, "clear_on_action_changed"):
            signals.clear_on_action_changed.emit(is_checked)

    def _on_auto_clear_serial_changed(self, state: int) -> None:
        is_checked = self.cb_auto_clear_serial.isChecked()
        from main.qt.preferences import save_display_preference, restore_checkbox
        if not save_display_preference("clear_serial_on_action", is_checked, "Clear serial monitor on action"):
            restore_checkbox(self.cb_auto_clear_serial, not is_checked)
            return
        if self._backend is not None:
            self._backend.clear_serial_on_action = is_checked
        from main.qt.signals import signals
        if hasattr(signals, "clear_serial_on_action_changed"):
            signals.clear_serial_on_action_changed.emit(is_checked)

    def _on_serial_on_success_changed(self, state: int) -> None:
        is_checked = self.cb_serial_on_success.isChecked()
        from main.qt.preferences import save_display_preference, restore_checkbox
        if not save_display_preference("serial_on_success", is_checked, "Serial on Success"):
            restore_checkbox(self.cb_serial_on_success, not is_checked)

    def _on_autoscroll_changed(self, state: int) -> None:
        enabled = bool(state)
        from main.qt.preferences import save_display_preference, restore_checkbox
        if not save_display_preference("build_autoscroll", enabled, "Build auto-scroll"):
            restore_checkbox(self.cb_autoscroll, self._console._autoscroll)
            return
        self._console.set_autoscroll(enabled)

    def sync_clear_on_action(self, checked: bool) -> None:
        if self.cb_auto_clear.isChecked() != checked:
            self.cb_auto_clear.blockSignals(True)
            self.cb_auto_clear.setChecked(checked)
            self.cb_auto_clear.blockSignals(False)

    def sync_clear_serial_on_action(self, checked: bool) -> None:
        if self.cb_auto_clear_serial.isChecked() != checked:
            self.cb_auto_clear_serial.blockSignals(True)
            self.cb_auto_clear_serial.setChecked(checked)
            self.cb_auto_clear_serial.blockSignals(False)

    def _copy_console(self) -> None:
        include_ts = self._console._timestamp_enabled if hasattr(self._console, "_timestamp_enabled") else False
        text = self._console.get_content_for_clipboard(include_timestamp=include_ts)
        # pyrefly: ignore [missing-import]
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(text)
        self._btn_copy.set_icon("check")
        self._btn_copy.setText("" if getattr(self, "_is_ultra_compact", False) else "Copied!")
        def _restore_btn_copy():
            self._btn_copy.set_icon("copy")
            self._btn_copy.setText("" if getattr(self, "_is_ultra_compact", False) else "Copy")
        QTimer.singleShot(1500, _restore_btn_copy)


def _insert_with_bar_styling(cursor: QTextCursor, text: str, default_fmt: QTextCharFormat) -> None:
    if "▰" not in text and "▱" not in text:
        cursor.insertText(text, default_fmt)
        return
    bar_fmt = QTextCharFormat(default_fmt)
    bar_fmt.setFontFamilies(["Segoe UI Symbol", "Segoe UI Variable Static Display", "Consolas", "monospace"])
    bar_fmt.setFontWeight(QFont.Weight.Bold)
    for part in re.split(r"([▰▱]+)", text):
        if not part:
            continue
        if part[0] in ("▰", "▱"):
            cursor.insertText(part, bar_fmt)
        else:
            cursor.insertText(part, default_fmt)


class ConsolePanel(QPlainTextEdit):
    """Original build output with bounded delivery and efficient live updates."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.setMinimumHeight(24)
        self.setUndoRedoEnabled(False)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setObjectName("build-console")
        from src.modules.runtime_resources import performance_profile
        from main.qt.log_buffer import LogBuffer, DiagnosticLogBuffer
        from main.core.console_text import ConsoleTextCleaner
        from main.core.config import get_monitor_font_size, load_gui_config, get_hide_build_console_warnings, get_theme_mode
        profile = performance_profile()
        self._history_limit = 512_000 if profile.constrained else 2_000_000
        self.setMaximumBlockCount(profile.terminal_scrollback)
        self._entries = LogBuffer(self._history_limit, profile.terminal_scrollback, lambda entry: entry["text"])
        self._queue = DiagnosticLogBuffer(256_000 if profile.constrained else 1_000_000, 2000, lambda item: item[0])
        self._cleaner = ConsoleTextCleaner()
        self._entry_number = 0
        self._formats = {}
        self._patterns = {}
        self._progress_blocks = {}
        self._keyed_progress = {}
        self._autoscroll = True
        self._follow = LogFollow(self, hold_to_pause=True)
        from main.qt.svg_gutter import SvgLogGutter
        self._svg_gutter = SvgLogGutter(self, self._gutter_icon)
        self._timestamp_enabled = bool(load_gui_config().get("timestamp_enabled", False))
        self._hide_warnings = bool(get_hide_build_console_warnings())
        self.set_font_size(get_monitor_font_size())
        self.apply_theme(get_theme_mode())
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(profile.terminal_interval_ms)
        self._flush_timer.timeout.connect(self._flush_queue)

    def set_hide_warnings(self, enabled: bool) -> None:
        if self._hide_warnings != bool(enabled):
            self._hide_warnings = bool(enabled)
            self._rebuild_document()

    def set_font_size(self, size: int) -> None:
        try:
            size = int(size)
        except (ValueError, TypeError):
            size = 11
        font = QFont("Consolas", size)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setFixedPitch(True)
        self.setFont(font)
        # The workspace's universal px rule otherwise overrides saved content
        # fonts when Qt polishes the widget. Points are logical Qt units.
        self.setStyleSheet(f"QPlainTextEdit#build-console {{ font-family: Consolas; font-size: {size}pt; }}")
        self.document().setDefaultFont(font)
        self._formats.clear()
        if hasattr(self, "_tag_colors"):
            self._rebuild_document()

    def apply_theme(self, theme_name: str) -> None:
        from main.qt.theme import get_palette
        from main.qt.log_colors import themed_log_colors
        pal = get_palette(theme_name)
        self._tag_colors = themed_log_colors(theme_name)
        self._theme_name = theme_name
        self._formats.clear()
        palette = self.palette()
        palette.setColor(palette.ColorRole.Text, QColor(pal.get("TEXT", "#e0e6ed")))
        self.setPalette(palette)
        self._rebuild_document()

    def set_autoscroll(self, enabled: bool) -> None:
        self._autoscroll = enabled
        self._follow.set_enabled(enabled)

    def set_timestamp_enabled(self, enabled: bool) -> None:
        if self._timestamp_enabled != bool(enabled):
            self._timestamp_enabled = bool(enabled)
            self._rebuild_document()

    def get_content_for_clipboard(self, include_timestamp: bool | None = None) -> str:
        """Copy retained events regardless of the warning display filter."""
        while self._queue:
            self._flush_queue()
        if include_timestamp is None:
            include_timestamp = self._timestamp_enabled
        parts = []
        if self._entries.dropped:
            parts.append(f"[Retained history: {self._entries.dropped} older entries expired]\n")
        for entry in self._entries:
            if entry["newline"] and parts:
                parts.append("\n")
            if include_timestamp and entry["ts"]:
                parts.append(entry["ts"] + " ")
            parts.append(entry["text"])
        return "".join(parts)

    def copy(self) -> None:
        cursor = self.textCursor()
        if cursor.hasSelection():
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(cursor.selectedText().replace("\u2029", "\n"))

    def _gutter_icon(self, block):
        from src.modules.svg_icons import action_name, status_name
        text = block.text().strip()
        if not text or re.fullmatch(r"[=─━═┄┈\- ]+", text):
            return "", self._tag_colors["normal"]
        data = block.userData()
        tag = getattr(data, "tag", "")
        name = (action_name(text) if tag in ("header", "purple_header") else "") or status_name(tag)
        return name, self._tag_colors.get(tag, self._tag_colors["normal"])

    def _format(self, tag):
        tag = tag if tag in self._tag_colors else "normal"
        if tag not in self._formats:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(self._tag_colors.get(tag, self._tag_colors["normal"])))
            if tag in ("bold", "header", "severe_alert", "success_bold_lg", "magenta_bold_lg", "purple_header",
                       "littlefs_header"):
                fmt.setFontWeight(QFont.Weight.Bold)
            self._formats[tag] = fmt
        return self._formats[tag]

    def _render_entry(self, cursor, entry, replace=False):
        if self._hide_warnings and entry["tag"] == "warning" and not entry.get("progress_key"):
            return
        progress_key = entry.get("progress_key")
        if progress_key:
            oldest = next(iter(self._entries), None)
            if oldest is None or entry["id"] < oldest["id"]:
                return  # This render batch's keyed row already expired.
            state = self._keyed_progress.get(progress_key)
            block = state["block"] if replace and state and state["entry"]["id"] == entry["id"] else None
        else:
            block = self._progress_blocks.get(entry["id"]) if replace else None
        if replace and block is None and not progress_key:
            # The small cache may expire before the bounded lookup horizon.
            # Match a verified progress identity, never diagnostic/source text.
            candidate = self.document().lastBlock()
            for _ in range(250):
                if not candidate.isValid():
                    break
                data = candidate.userData()
                if data is not None and data.entry_id == entry["id"]:
                    block = candidate
                    break
                candidate = candidate.previous()
        if block is not None and block.isValid() and block.userData() is not None and block.userData().entry_id == entry["id"]:
            cursor = QTextCursor(block)
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        else:
            cursor.movePosition(QTextCursor.MoveOperation.End)
            if entry["newline"] and self.document().characterCount() > 1:
                cursor.insertText("\n", QTextCharFormat())
        event_block = cursor.block()
        if self._timestamp_enabled and entry["ts"]:
            cursor.insertText(entry["ts"] + " ", self._format("timestamp"))
        runs = entry.get("sgr")
        if runs:
            self._insert_styled(cursor, entry["text"], entry["tag"], runs)
        else:
            _insert_with_bar_styling(cursor, entry["text"], self._format(entry["tag"]))
        if entry["newline"] or event_block.userData() is None:
            event_block.setUserData(_ProgressBlockData(entry["id"], entry["tag"]))
        if entry.get("replace_pattern") or entry.get("progress_key"):
            if "\n" not in entry["text"] and entry["newline"]:
                data = _ProgressBlockData(entry["id"], entry["tag"])
                cursor.block().setUserData(data)
                self._progress_blocks[entry["id"]] = cursor.block()
                if len(self._progress_blocks) > 128:
                    self._progress_blocks.pop(next(iter(self._progress_blocks)))
                self._remember_keyed_progress(entry, cursor.block())
            else:
                self._remember_keyed_progress(entry)

    def _styled_format(self, tag, style):
        key = (tag, style)
        fmt = self._formats.get(key)
        if fmt is None:
            from main.qt.ansi_format import styled_format
            fmt = styled_format(self._format(tag), style, self._theme_name)
            # Truecolor output can name thousands of styles; keep the cache bounded.
            if len(self._formats) >= 512:
                self._formats.clear()
            self._formats[key] = fmt
        return fmt

    def _insert_styled(self, cursor, text, tag, runs):
        """Insert one entry with its SGR spans; unstyled gaps keep the entry's semantic color."""
        position = 0
        for start, length, style in runs:
            if start > position:
                _insert_with_bar_styling(cursor, text[position:start], self._format(tag))
            if length > 0:
                _insert_with_bar_styling(cursor, text[start:start + length], self._styled_format(tag, style))
            position = max(position, start + length)
        if position < len(text):
            _insert_with_bar_styling(cursor, text[position:], self._format(tag))

    def _remember_keyed_progress(self, entry, block=None):
        key = entry.get("progress_key")
        if not key:
            return
        state = self._keyed_progress.pop(key, None)
        if state is None or state["entry"]["id"] != entry["id"]:
            state = {"entry": entry, "block": None}
        if block is not None:
            state["block"] = block
        self._keyed_progress[key] = state
        if len(self._keyed_progress) > 128:
            self._keyed_progress.pop(next(iter(self._keyed_progress)))

    @preserve_log_view(rebuild=True)
    def _rebuild_document(self) -> None:
        self._progress_blocks.clear()
        self._keyed_progress.clear()
        self._formats.clear()
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.removeSelectedText()
        for entry in self._entries:
            self._render_entry(cursor, entry)
        cursor.endEditBlock()
        from main.qt.log_buffer import trim_document
        trim_document(self, self._history_limit)
        # Qt may defer its scrollbar range after replacing the whole document.
        # Refresh it synchronously before LogFollow restores the reading anchor.
        layout = self.document().documentLayout()
        layout.documentSizeChanged.emit(layout.documentSize())

    def _store_entry(self, history, record):
        """Update one bounded progress record without recounting history."""
        from main.qt.log_buffer import DIAGNOSTIC_TAGS
        match = None
        pattern = record.get("replace_pattern")
        progress_key = record.get("progress_key")
        if progress_key and record["newline"] and "\n" not in record["text"]:
            # Only a producer-owned identity can finish an activity row across
            # intervening output. FIFO ids reject expired cached references in
            # constant time; completed diagnostics remain immutable.
            state = self._keyed_progress.get(progress_key)
            oldest = next(iter(history), None)
            candidate = state["entry"] if state else None
            if candidate is not None and oldest is not None and candidate["id"] >= oldest["id"]:
                if candidate["tag"] not in DIAGNOSTIC_TAGS and candidate["newline"] and "\n" not in candidate["text"]:
                    match = candidate
        elif pattern and record["newline"] and record["tag"] not in DIAGNOSTIC_TAGS and "\n" not in record["text"]:
            if pattern not in self._patterns:
                try:
                    self._patterns[pattern] = re.compile(pattern, re.IGNORECASE)
                except (re.error, TypeError):
                    self._patterns[pattern] = None
                if len(self._patterns) > 128:
                    self._patterns.pop(next(iter(self._patterns)))
            compiled = self._patterns[pattern]
            if compiled is not None:
                for candidate in islice(reversed(history), 250):
                    if candidate["tag"] in DIAGNOSTIC_TAGS or not candidate["newline"] or not candidate.get("replace_pattern") or candidate.get("progress_key"):
                        break
                    if candidate.get("replace_pattern") == pattern and "\n" not in candidate["text"] and compiled.search(candidate["text"]):
                        match = candidate
                        break
        if match is not None:
            old_length = len(match["text"])
            entry_id = match["id"]
            match.update(record, id=entry_id)
            history.adjust_size(match, old_length)
            self._remember_keyed_progress(match)
            return match, True
        self._entry_number += 1
        # The single journal owns this fresh record; avoid a second allocation
        # for every compiler file in a long build.
        record["id"] = self._entry_number
        history.append(record)
        self._remember_keyed_progress(record)
        return record, False

    @Slot(dict)
    def append_log(self, payload: dict) -> None:
        from main.qt.log_buffer import app_text, display_text
        original = app_text(display_text(payload.get("text", "")))
        text, runs = self._cleaner.clean_styled(original)
        if original and not text:
            return
        ts = payload.get("timestamp") or payload.get("ts") or time.strftime("[%H:%M:%S]")
        stamp = re.match(r"^(\[\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\])\s?([\s\S]*)$", text)
        if stamp:
            ts, text = stamp.groups()
            if runs:
                # The prefix left the text; styled spans keep their place in what remains.
                cut = stamp.start(2)
                runs = tuple((max(0, start - cut), min(start + length, len(text) + cut) - max(start, cut), style)
                             for start, length, style in runs if start + length > cut)
        pattern = payload.get("replace_pattern")
        progress_key = payload.get("progress_key")
        if not isinstance(progress_key, str) or not 0 < len(progress_key) <= 160:
            progress_key = None
        self._queue.append((text, payload.get("tag", "normal"), payload.get("newline", True), pattern if isinstance(pattern, str) else None, ts, progress_key, runs))
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    @preserve_log_view()
    def _flush_queue(self) -> None:
        from main.qt.log_buffer import coalesce_progress, trim_document
        items = coalesce_progress(self._queue.drain())
        notice = self._queue.take_notice()
        if notice:
            items.insert(0, (notice + "\n", "system", True, None, "", None))
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        pending_render = []
        for item in items:
            text, tag, newline, pattern, ts, progress_key = item[:6]
            record = dict(text=text, tag=tag, newline=newline, replace_pattern=pattern, ts=ts, progress_key=progress_key,
                          sgr=item[6] if len(item) > 6 else ())
            rendered = self._store_entry(self._entries, record)
            # Only declared live progress is mutable. Compilation file events
            # have no replacement pattern and are always rendered individually.
            if pending_render and pending_render[-1][0]["id"] == rendered[0]["id"]:
                pending_render[-1] = rendered
            else:
                pending_render.append(rendered)
        for rendered in pending_render:
            self._render_entry(cursor, *rendered)
        cursor.endEditBlock()
        trim_document(self, self._history_limit)
        if not self._queue:
            self._flush_timer.stop()

    @Slot(dict)
    def update_progress(self, payload: dict) -> None:
        pass  # Main window owns the operation status/progress indicator.

    @Slot()
    def clear(self) -> None:
        self._entries.clear()
        self._queue.clear()
        self._cleaner.reset()
        self._progress_blocks.clear()
        self._keyed_progress.clear()
        self._patterns.clear()
        self._entry_number = 0
        self._flush_timer.stop()
        self._follow.clear_document(super().clear)
        self._follow.reset()


class _ProgressBlockData(QTextBlockUserData):
    def __init__(self, entry_id, tag=""):
        super().__init__()
        self.entry_id = entry_id
        self.tag = tag


class ActionStatusButton(QtWidgets.QPushButton):  # Its icon is a status dot, never an action icon.
    """Bottom-right of the Build Console: whether Compile and Upload can run now, and why not.
    Click it, or hover, for the reasons; the toolbar sends a new status whenever its buttons change."""

    _TONES = {"ok": "GREEN", "warn": "ORANGE", "busy": "BLUE"}

    def __init__(self, parent: QWidget | None = None):
        super().__init__("Ready", parent)
        self.setObjectName("btn-action-status")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(10, 10))
        self._status = {"summary": "Ready", "tone": "ok", "lines": []}
        self.clicked.connect(self._show_details)

    def show_status(self, status: dict) -> None:
        from main.core.theme import get_palette
        from main.qt.glass import _theme_name
        self._status = status
        self.setText(status["summary"])
        details = "\n".join(status["lines"])
        self.setToolTip(details)
        self.setAccessibleName(f"Status: {status['summary']}")
        self.setAccessibleDescription(details)
        dot = QPixmap(20, 20)
        dot.setDevicePixelRatio(2)
        dot.fill(Qt.GlobalColor.transparent)
        painter = QPainter(dot)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(get_palette(_theme_name()).get(self._TONES.get(status["tone"], "BLUE"), "#4a9eff")))
        painter.drawEllipse(1, 1, 8, 8)
        painter.end()
        self.setIcon(QIcon(dot))

    def apply_theme(self, _theme_name: str = "") -> None:
        self.show_status(self._status)

    def _show_details(self) -> None:
        if self.toolTip():
            QtWidgets.QToolTip.showText(self.mapToGlobal(self.rect().topLeft()), self.toolTip(), self)


class ConsolePanelContainer(QWidget):
    """Container combining header + ConsolePanel into one tab widget."""

    def __init__(self, backend=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.console = ConsolePanel()
        self.header  = ConsolePanelHeader(self.console, parent=self, backend=backend)
        # Every option sits at the bottom-left, under the output, at every width.
        from main.qt.monitor_options import MonitorOptionsFooter
        self.footer = MonitorOptionsFooter(self)
        self.footer.add_option(self.header.cb_autoscroll, "Auto-scroll", "Auto-scroll")
        self.footer.add_option(self.header.cb_auto_clear, "Clear Build Console on Action", "Clear Build")
        self.footer.add_option(self.header.cb_auto_clear_serial, "Clear Serial Monitor on Action", "Clear Serial")
        self.footer.add_option(self.header.cb_serial_on_success, "Serial Monitor on Success", "Serial on Success")
        self.status_button = ActionStatusButton()
        self.footer.set_trailing(self.status_button)

        # Separator
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setObjectName("separator")

        layout.addWidget(self.header)
        layout.addWidget(sep)
        layout.addWidget(self.console)
        layout.addWidget(self.footer)

    def connect_signals(self, sig_bus, *, connect_theme: bool = True) -> None:
        """Connect to the MCUSignals bus."""
        sig_bus.console_log.connect(self.console.append_log)
        sig_bus.console_progress.connect(self.console.update_progress)
        sig_bus.console_clear.connect(self.console.clear)
        if hasattr(sig_bus, "clear_on_action_changed"):
            sig_bus.clear_on_action_changed.connect(self.header.sync_clear_on_action)
        if hasattr(sig_bus, "clear_serial_on_action_changed"):
            sig_bus.clear_serial_on_action_changed.connect(self.header.sync_clear_serial_on_action)
        if hasattr(sig_bus, "timestamp_toggled"):
            sig_bus.timestamp_toggled.connect(self.header.sync_timestamp)
        if hasattr(sig_bus, "font_size_changed"):
            sig_bus.font_size_changed.connect(self.console.set_font_size)
        if connect_theme and hasattr(sig_bus, "theme_changed"):
            sig_bus.theme_changed.connect(self.apply_theme)
        if hasattr(sig_bus, "hide_warnings_changed"):
            sig_bus.hide_warnings_changed.connect(self.console.set_hide_warnings)

    def apply_theme(self, theme_name: str) -> None:
        self.console.apply_theme(theme_name)
        self.status_button.apply_theme(theme_name)

    def show_action_status(self, status: dict) -> None:
        changed = status["summary"] != self.status_button.text()
        self.status_button.show_status(status)
        if changed:  # Another width: the options make room for it.
            self.footer.refit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.set_responsive_width(event.size().width())

    def set_responsive_width(self, width: int) -> None:
        if hasattr(self, "header") and self.header:
            self.header.set_responsive_width(width)
