#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.qt.serial_panel — Serial Monitor panel for MCU Flasher by Naph.

Replaces the Tkinter serial console (tk.Text + input Entry).
Features:
  - Read-only QPlainTextEdit for serial output with color tags
  - QLineEdit send bar with line-ending selector
  - Baud rate selector
  - Clear, Copy, Pause, Reset MCU buttons
  - Auto-scroll checkbox
  - Connection status indicator
"""
from __future__ import annotations

import re
from datetime import datetime
from itertools import chain
from collections import deque

from PySide6.QtCore import QSignalBlocker, QSize, QTimer, Slot, Signal, Qt
from PySide6.QtGui import QColor, QFont, QKeySequence, QTextCharFormat, QTextCursor, QTextOption, QKeyEvent
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QPlainTextEdit,
    QPushButton, QCheckBox, QLabel, QLineEdit, QComboBox, QFrame,
    QApplication, QSizePolicy, QToolButton, QDialog, QDialogButtonBox,
)
from main.qt.icons import ActionButton as QPushButton, IconLabel
from main.qt.glass import GlassDialog
from main.core.log_colors import glass_inks
from main.core.theme import DEFAULT_THEME, Theme
from main.qt.log_follow import LogFollow, preserve_log_view

# Support callable Theme.active_theme() and "dark" theme mode compatibility for test suites
class _ThemeStr(str):
    def __call__(self):
        return str(self)

if not callable(getattr(Theme, "active_theme", None)):
    Theme.active_theme = _ThemeStr(getattr(Theme, "active_theme", None) or DEFAULT_THEME)
    _orig_apply_theme = Theme.apply_theme

    @classmethod
    def _compat_apply_theme(cls, mode: str = DEFAULT_THEME) -> str:
        mode_str = str(mode or DEFAULT_THEME).lower().strip()
        palette_key = "default" if mode_str == "dark" else mode_str
        res = _orig_apply_theme(palette_key)
        final_mode = "dark" if mode_str == "dark" else res
        cls.active_theme = _ThemeStr(final_mode)
        return final_mode

    Theme.apply_theme = _compat_apply_theme

from main.core.constants import MONITOR_BAUD_RATES
from main.core.log_channels import LIMIT as LOG_CHANNEL_LIMIT, LogSplitter

_BAUD_RATES = [str(rate) for rate in MONITOR_BAUD_RATES]
_LINE_ENDINGS = [("None", "none"), ("\\n", "nl"), ("\\r", "cr"), ("\\r\\n", "both")]

_SERIAL_CONTROLS_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]")
_SERIAL_TIMESTAMP_RE = re.compile(r"^\[[0-9]{1,2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?\] ")
_LONG_LINE_MARKER = "[Long line display truncated] "


def _visible_serial_controls(text: str) -> str:
    """Keep clipboard-hostile controls visible without discarding device data."""
    def escape(match):
        value = ord(match.group())
        return f"\\x{value:02x}" if value < 256 else f"\\u{value:04x}"
    return _SERIAL_CONTROLS_RE.sub(escape, text.replace("\r\n", "\n"))


_CLIPBOARD_ANSI_RE = re.compile(
    r"\x1b\[[0-9;?: ]*[@-~]"              # Standard CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)" # OSC sequences
    r"|\x1b[PX^_][^\x1b]*\x1b\\"          # DCS, PM, APC, SOS
    r"|\x1b[()#%][0-9a-zA-Z]"             # Charset and line mode escapes
    r"|\x1b[=><cMNEH78FNO]"               # 2-character escape sequences
    r"|\x1b"                              # Lone raw ESC
    r"|(?i:\\x1b\[[0-9;?: ]*[@-~])"       # Literal escaped CSI
    r"|(?i:\\x1b\[)"                      # Literal escaped ESC[
    r"|(?i:\\x1b)"                        # Literal escaped ESC
)
_LITERAL_CR_RE = re.compile(r"\\x0d", re.IGNORECASE)


def sanitize_serial_clipboard_text(text: str) -> str:
    """Strip ANSI control sequences, raw carriage returns, and escape artifacts for clean clipboard text."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "")
    text = _LITERAL_CR_RE.sub("", text)
    text = _CLIPBOARD_ANSI_RE.sub("", text)
    return text


from main.qt.icons import IconLabel as QLabel
from main.core.ansi_sgr import PLAIN, apply_sgr
from main.qt.combo_popup import GlassMenu


def _styled_tag(tag, style):
    """A plain run keeps its semantic tag; a styled run carries (tag, SgrStyle)."""
    return tag if style is None or style.plain else (tag, style)


class _SerialAnsiParser:
    """Bounded incremental terminal controls for an append-only serial log.

    A random/incomplete escape must not swallow unlimited subsequent output.
    Cursor-home (H, f) and erase-display (J) sequences clear the view buffer while
    preserving active SGR color styling across clears.
    SGR (``ESC [ … m``) sets the style of the text after it: colors (16, 256 and
    truecolor, foreground and background), bold, dim, italic, underline, inverse
    and strikethrough. Other CSI sequences are still consumed without display.
    """
    def __init__(self):
        self._sequence_id = 0
        self.style = PLAIN
        self.reset()

    def reset(self, *, style=False):
        self._state = "text"
        self._pending = ""
        if style:
            self.style = PLAIN

    def finish(self):
        text = _visible_serial_controls(self._pending)
        self.reset()
        return text

    def feed(self, text):
        """Events of (visible text, erase-screen, style) in received order."""
        if self._state == "text" and "\x1b" not in text:
            return [(_visible_serial_controls(text), False, self.style)]
        events, pieces = [], []

        def emit(clear=False):
            if pieces:
                events.append((_visible_serial_controls("".join(pieces)), False, self.style))
                pieces.clear()
            if clear:
                events.append(("", True, self.style))

        for char in text:
            if self._state == "text":
                if char == "\x1b":
                    self._sequence_id += 1
                    self._pending = char
                    self._state = "escape"
                else:
                    pieces.append(char)
                continue
            self._pending += char
            if len(self._pending) > 256:
                pieces.append(self.finish())
                continue
            if self._state == "escape":
                self._state = {"[": "csi", "]": "string", "P": "string",
                               "^": "string", "_": "string"}.get(char, "text")
                if self._state == "text":
                    pieces.append(self.finish())
            elif self._state == "csi":
                if "@" <= char <= "~":
                    parameters = self._pending[2:-1]
                    clear = (
                        (char == "J" and parameters in ("", "0", "2", "3"))
                        or (char in ("H", "f") and all(part in ("", "0", "1") for part in parameters.split(";")))
                    )
                    self.reset()
                    if clear:
                        emit(True)
                    elif char == "m":
                        emit()  # Text before the change keeps the style it arrived in.
                        self.style = apply_sgr(self.style, parameters)
                elif not (" " <= char <= "?"):
                    pieces.append(self.finish())
            elif self._state == "string":
                if char == "\x07":
                    self.reset()
                elif char == "\x1b":
                    self._state = "string_end"
            elif self._state == "string_end":
                if char == "\\":
                    self.reset()
                else:
                    self._state = "string"
        emit()
        return events


class SerialOutputView(QPlainTextEdit):
    """Read-only high-performance serial monitor output view.

    Coalesces output with bounded pending/history buffers, small render batches
    and long-line limits. Sustained display overload produces a visible notice.
    """
    copy_started = Signal()
    line_wrap_changed = Signal(bool)
    collapse_noise_changed = Signal(bool)
    channel_seen = Signal(str)  # a <LOGS#Name> log's first message

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("serial-console")
        self.setReadOnly(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.setUndoRedoEnabled(False)
        from src.modules.runtime_resources import performance_profile
        from main.qt.log_buffer import LogBuffer
        profile = performance_profile()
        self._history_limit = 512_000 if profile.constrained else 2_000_000
        self.setMaximumBlockCount(profile.terminal_scrollback)
        from main.core.config import get_monitor_font_size
        init_font_size = get_monitor_font_size()
        self.set_font_size(init_font_size)
        from main.core.config import get_theme_mode
        self.apply_theme(get_theme_mode())
        self._autoscroll = True
        self._follow = LogFollow(self, hold_to_pause=True)

        self._paused = False
        self._paused_dirty = False
        self._ansi_clear_enabled = True
        self._ansi_parser = _SerialAnsiParser()
        self._render_line_start = True
        self._history_line_start = True
        self._stream_generation = None
        self._ansi_pending_tag = "normal"
        self._ansi_pending_stamp = ""
        from main.core.config import load_gui_config
        cfg = load_gui_config()
        self._line_wrap_enabled = bool(cfg.get("serial_line_wrap", True))
        self._collapse_noise = bool(cfg.get("serial_collapse_noise", True))
        self._apply_line_wrap()
        self._timestamp_enabled = bool(cfg.get("timestamp_enabled", False))
        self._entries = LogBuffer(self._history_limit, profile.terminal_scrollback, lambda item: item[0])
        self._scrollback = profile.terminal_scrollback
        self._channels = LogSplitter()
        self._channel = None  # the named channel shown, or None for every line
        self._channel_entries = {}
        # Global (<LOGS#!Name!>) messages as other logs show them, for a log first seen later.
        self._shared_entries = LogBuffer(self._history_limit, profile.terminal_scrollback, lambda item: item[0])
        self._queue = LogBuffer(256_000 if profile.constrained else 1_000_000, 2000, lambda item: item[0])
        self._last_autoscroll = 0.0

        # Batch drain timer (drains queue at ~30ms / ~33 FPS)
        self._flush_timer = QTimer(self)
        from src.modules.runtime_resources import performance_profile
        self._flush_timer.setInterval(40 if performance_profile().constrained else 30)
        self._flush_timer.timeout.connect(self._flush_queue)
        # Demand-driven: timer starts when logs arrive and stops when queue is drained

    def resizeEvent(self, event) -> None:
        if hasattr(self, "_follow"):
            with self._follow.update(resize=True):
                super().resizeEvent(event)
        else:
            super().resizeEvent(event)

    def set_font_size(self, size: int) -> None:
        """Update font size ensuring strict monospace metrics across the widget and QTextDocument."""
        try:
            sz = max(6, min(48, int(size)))
        except (ValueError, TypeError):
            sz = 12
        self._font_size = sz
        font = QFont("Consolas", sz)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setFixedPitch(True)
        self.setFont(font)
        self.document().setDefaultFont(font)
        if hasattr(self, "_theme_name"):
            self.apply_theme(self._theme_name)

    def apply_theme(self, theme_name: str) -> None:
        """Apply active theme palette to serial output view base colors."""
        from main.qt.theme import get_palette, glass_tokens
        from main.qt.log_colors import themed_log_colors
        pal = get_palette(theme_name)
        glass = glass_tokens(theme_name)
        fg = pal.get("TEXT", "#e0e6ed")
        self._tag_colors = themed_log_colors(theme_name)
        self._serial_formats = {}
        self._theme_name = theme_name
        bright = pal.get("TEXT_BRIGHT", fg)
        self.setStyleSheet(
            "QPlainTextEdit#serial-console { "
            f"background: {glass['reading']}; color: {fg}; "
            f"selection-background-color: {glass['selection']}; selection-color: {bright}; "
            f"font-family: Consolas; font-size: {self._font_size}pt; "
            f"border: 1px solid {glass['reading_rim']}; border-radius: 10px; }}"
        )
        palette = self.palette()
        palette.setColor(palette.ColorRole.Text, QColor(fg))
        self.setPalette(palette)
        if hasattr(self, "_entries"):
            self._rebuild_document()

    def set_autoscroll(self, enabled: bool) -> None:
        self._autoscroll = enabled
        self._follow.set_enabled(enabled)

    def _apply_line_wrap(self) -> None:
        option = self.document().defaultTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere
                           if self._line_wrap_enabled else QTextOption.WrapMode.NoWrap)
        self.document().setDefaultTextOption(option)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth
                             if self._line_wrap_enabled else QPlainTextEdit.LineWrapMode.NoWrap)
        status = "Long serial lines wrap to fit." if self._line_wrap_enabled else "Serial line wrapping is off."
        self.setToolTip(f"{status} Right-click for Wrap lines and Copy options.")
        self.setAccessibleDescription("Read-only serial output. Wrap lines changes display only and preserves copied line breaks.")

    @preserve_log_view(rebuild=True)
    def set_line_wrap_enabled(self, enabled: bool) -> None:
        """Reflow the visible document without changing retained device lines."""
        enabled = bool(enabled)
        if self._line_wrap_enabled == enabled:
            return
        self._line_wrap_enabled = enabled
        self._apply_line_wrap()
        self.line_wrap_changed.emit(enabled)

    def request_line_wrap(self, enabled: bool) -> bool:
        """Apply an explicit display choice only after it is safely saved."""
        enabled = bool(enabled)
        if enabled == self._line_wrap_enabled:
            return True
        from main.qt.preferences import save_display_preference
        if not save_display_preference("serial_line_wrap", enabled, "Serial line wrapping"):
            return False
        self.set_line_wrap_enabled(enabled)
        return True

    def request_collapse_noise(self, enabled: bool) -> bool:
        """Choose between summarized and raw unreadable bytes; saved like line wrap."""
        enabled = bool(enabled)
        if enabled == self._collapse_noise:
            return True
        from main.qt.preferences import save_display_preference
        if not save_display_preference("serial_collapse_noise", enabled, "Unreadable serial data"):
            return False
        self._collapse_noise = enabled
        self.collapse_noise_changed.emit(enabled)
        return True

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        if not self._paused and self._paused_dirty:
            self._rebuild_document()
            self._paused_dirty = False

    def set_ansi_clear_enabled(self, enabled: bool) -> None:
        self._ansi_clear_enabled = enabled

    def set_timestamp_enabled(self, enabled: bool) -> None:
        if self._timestamp_enabled == enabled:
            return
        self._timestamp_enabled = enabled
        self._rebuild_document()

    def get_content_for_clipboard(self, include_timestamp: bool | None = None, *, clean: bool = False) -> str:
        """Copy retained serial data, including output awaiting a display batch.

        Qt shortens very long visual lines to protect responsiveness. Copy uses
        the bounded journal, so it still includes retained data on those lines.
        Device-authored timestamp-like text is never removed.
        """
        if include_timestamp is None:
            include_timestamp = self._timestamp_enabled
        while self._queue:
            self._flush_queue()
        # An unfinished escape is still received data. Snapshot it visibly for
        # Copy without resetting the active parser or corrupting its next chunk.
        pending = _visible_serial_controls(self._ansi_parser._pending)
        tail = [(pending, self._ansi_pending_tag, False, self._ansi_pending_stamp)] if pending else []
        chunks, _ = self._formatted_chunks(chain(self._view_entries(), tail), bool(include_timestamp))
        raw = "".join(text for text, _tag in chunks)
        return sanitize_serial_clipboard_text(raw) if clean else raw

    def copy(self) -> None:
        """Copy selected visible text sanitized of ANSI codes and CR artifacts."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return
        selected_text = cursor.selectedText().replace("\u2029", "\n")
        clean_text = sanitize_serial_clipboard_text(selected_text)
        self.copy_started.emit()
        QApplication.clipboard().setText(clean_text)

    def keyPressEvent(self, event) -> None:
        # QPlainTextEdit.copy is a non-virtual C++ slot. Native shortcuts must
        # enter our handler to cancel an older pending header-copy retry.
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy()
            event.accept()
            return
        super().keyPressEvent(event)

    def _show_context_menu(self, position) -> None:
        menu = GlassMenu(self)
        copy_action = menu.addAction(self.tr("&Copy"))
        copy_action.setObjectName("serial-copy-selection")
        copy_action.setShortcut(QKeySequence(QKeySequence.StandardKey.Copy))
        copy_action.setEnabled(self.textCursor().hasSelection())
        copy_action.triggered.connect(self.copy)
        menu.addSeparator()
        select_all = menu.addAction(self.tr("Select &All"))
        select_all.setObjectName("serial-select-all")
        select_all.setShortcut(QKeySequence(QKeySequence.StandardKey.SelectAll))
        select_all.setEnabled(not self.document().isEmpty())
        select_all.triggered.connect(self.selectAll)
        menu.addSeparator()
        wrap_action = menu.addAction(self.tr("Wrap lines"))
        wrap_action.setObjectName("serial-wrap-lines")
        wrap_action.setCheckable(True)
        wrap_action.setChecked(self._line_wrap_enabled)
        wrap_action.setToolTip("Fit long lines to the panel width; copied output keeps its original line breaks")

        def toggle_wrap(enabled):
            self.request_line_wrap(enabled)
            previous = wrap_action.blockSignals(True)
            wrap_action.setChecked(self._line_wrap_enabled)
            wrap_action.blockSignals(previous)

        wrap_action.toggled.connect(toggle_wrap)
        noise_action = menu.addAction(self.tr("Summarize unreadable data"))
        noise_action.setObjectName("serial-collapse-noise")
        noise_action.setCheckable(True)
        noise_action.setChecked(self._collapse_noise)
        noise_action.setToolTip("Show a byte count for noise instead of every \\xNN; turn off to see raw bytes")

        def toggle_noise(enabled):
            self.request_collapse_noise(enabled)
            previous = noise_action.blockSignals(True)
            noise_action.setChecked(self._collapse_noise)
            noise_action.blockSignals(previous)

        noise_action.toggled.connect(toggle_noise)
        try:
            menu.exec(self.viewport().mapToGlobal(position))
        finally:
            menu.deleteLater()

    @staticmethod
    def _formatted_chunks(entries, timestamps, line_start=True):
        """Format only application prefixes, once per logical device line."""
        groups = []

        def add(text, tag):
            if not text:
                return
            if groups and groups[-1][1] == tag:
                groups[-1][0].append(text)
            else:
                groups.append(([text], tag))

        for text, tag, newline, stamp in entries:
            payload = text + ("\n" if newline else "")
            parts = payload.split("\n")
            for index, part in enumerate(parts):
                if part:
                    if timestamps and line_start:
                        add(f"[{stamp}] ", "timestamp")
                    add(part, tag or "normal")
                    line_start = False
                if index < len(parts) - 1:
                    add("\n", tag or "normal")
                    line_start = True
        return [("".join(parts), tag) for parts, tag in groups], line_start

    def _text_format(self, tag):
        fmt = self._serial_formats.get(tag)
        if fmt is not None:
            return fmt
        base_tag, style = tag if isinstance(tag, tuple) else (tag, None)
        key = base_tag if base_tag in self._tag_colors else "normal"
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(self._tag_colors[key]))
        if style is not None:
            from main.qt.ansi_format import styled_format
            # Device output chooses its colors on purpose: paint the real 16-color palette.
            fmt = styled_format(fmt, style, self._theme_name, device=True)
        # Truecolor gradients can name thousands of styles; keep the cache bounded.
        if len(self._serial_formats) >= 512:
            self._serial_formats.clear()
        self._serial_formats[tag] = fmt
        return fmt

    @staticmethod
    def _utf16_tail(text, units):
        encoded = text.encode("utf-16-le")
        start = max(0, len(encoded) - units * 2)
        if start and 0xdc00 <= int.from_bytes(encoded[start:start + 2], "little") <= 0xdfff:
            start += 2
        return encoded[start:].decode("utf-16-le")

    def _insert_chunks(self, cursor, chunks):
        """Bound every paragraph before Qt shapes it, including closed lines.

        Only the visual prefix is removed. The bounded received journal remains
        intact for Copy. Once shortened, keep a stable tail through appends and
        rebuilds instead of repeatedly growing and reshaping the same line.
        """
        for text, tag in chunks:
            fmt = self._text_format(tag)
            # Most records are short; keep their normal insertion as one call.
            current = cursor.block()
            if current.length() + len(text) * 2 <= 16384 and _LONG_LINE_MARKER not in current.text():
                cursor.insertText(text, fmt)
                continue
            parts = text.split("\n")
            for index, part in enumerate(parts):
                if part:
                    block = cursor.block()
                    old = block.text()
                    prefix_match = _SERIAL_TIMESTAMP_RE.match(old) if self._timestamp_enabled else None
                    prefix = prefix_match.group() if prefix_match else ""
                    shortened = old[len(prefix):].startswith(_LONG_LINE_MARKER)
                    part_units = len(part.encode("utf-16-le")) // 2
                    old_units = block.length() - 1
                    limit = len(prefix) + len(_LONG_LINE_MARKER) + 8191 if shortened else 16383
                    if old_units + part_units > limit:
                        # Leave room for the incoming tail before inserting it;
                        # never create a giant QTextBlock and trim it afterward.
                        keep_old = max(0, 8191 - part_units)
                        cut = max(len(prefix), old_units - keep_old)
                        encoded = old.encode("utf-16-le")
                        if cut < old_units and 0xdc00 <= int.from_bytes(encoded[cut * 2:cut * 2 + 2], "little") <= 0xdfff:
                            cut += 1
                        cursor.setPosition(block.position() + len(prefix))
                        cursor.setPosition(block.position() + cut, QTextCursor.MoveMode.KeepAnchor)
                        cursor.removeSelectedText()
                        cursor.insertText(_LONG_LINE_MARKER, self._text_format("warning"))
                        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                        part = self._utf16_tail(part, 8191)
                    cursor.insertText(part, fmt)
                if index < len(parts) - 1:
                    cursor.insertText("\n", fmt)

    @staticmethod
    def _visual_entries(entries, timestamps=False):
        """Bound paragraphs before Qt shapes them; retain the journal intact.

        Match ordinary display trimming: the latest 8191 UTF-16 units plus its
        marker (QTextBlock's 8192-unit tail also counts the block terminator).
        A deque and small per-event encodes avoid shaping or encoding the full
        multi-megabyte line. Trimming never splits a Unicode surrogate pair.
        """
        line, size, total, truncated = deque(), 0, 0, False
        first_stamp = ""
        prefix_units = 0

        def flush():
            if truncated:
                yield ("[Long line display truncated] ", "warning", False, first_stamp)
            for text, tag, newline, stamp, _units in line:
                yield text, tag, newline, stamp

        for text, tag, newline, stamp in entries:
            parts = (text + ("\n" if newline else "")).split("\n")
            for index, part in enumerate(parts):
                if part:
                    if not line:
                        first_stamp = stamp
                        prefix_units = len(f"[{stamp}] ") if timestamps else 0
                    units = len(part.encode("utf-16-le")) // 2
                    line.append((part, tag, False, stamp, units))
                    size += units
                    total += units
                    truncated = truncated or total + prefix_units > 16383
                    limit = 8191 if truncated else 16383 - prefix_units
                    excess = size - limit
                    while excess > 0:
                        old, old_tag, _, old_stamp, old_units = line.popleft()
                        cut = min(excess, old_units)
                        remaining = ""
                        if cut < old_units:
                            encoded = old.encode("utf-16-le")
                            offset = cut * 2
                            next_unit = int.from_bytes(encoded[offset:offset + 2], "little")
                            if 0xdc00 <= next_unit <= 0xdfff:
                                cut += 1
                            remaining = encoded[cut * 2:].decode("utf-16-le")
                        size -= cut
                        excess -= cut
                        truncated = True
                        if remaining:
                            line.appendleft((remaining, old_tag, False, old_stamp, old_units - cut))
                if index < len(parts) - 1:
                    yield from flush()
                    yield ("\n", tag, False, stamp)
                    line.clear()
                    size, total, truncated = 0, 0, False
        yield from flush()

    @preserve_log_view(rebuild=True)
    def _rebuild_document(self) -> None:
        if self._paused:
            self._paused_dirty = True
            return
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.removeSelectedText()

        chunks, self._render_line_start = self._formatted_chunks(
            self._visual_entries(self._view_entries(), self._timestamp_enabled), self._timestamp_enabled)
        self._insert_chunks(cursor, chunks)

        cursor.endEditBlock()
        from main.qt.log_buffer import trim_document
        trim_document(self, self._history_limit)

    @Slot(dict)
    def append_log(self, payload: dict) -> None:
        tag: str  = payload.get("tag", "normal")
        lines = payload.get("lines")
        from main.qt.log_buffer import display_text
        stamp = str(payload.get("timestamp", "")).strip("[]")
        if len(stamp) > 32 or not re.fullmatch(r"[0-9]{1,2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?", stamp):
            stamp = datetime.now().strftime("%H:%M:%S")
        stream = bool(payload.get("stream", True))
        generation = payload.get("generation")
        stream_end = bool(payload.get("stream_end", False))
        from main.qt.log_buffer import app_text
        # Board output (stream) is shown as the board sent it, emoji included; only the
        # app's own status lines lose theirs.
        own = (lambda value: display_text(value)) if stream else (lambda value: app_text(display_text(value)))
        if isinstance(lines, list):
            for line in lines:
                self._queue.append((own(line), tag, True, stamp, stream, generation, stream_end))
        else:
            self._queue.append((own(payload.get("text", "")), tag,
                                bool(payload.get("newline", True)), stamp, stream, generation, stream_end))
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    @preserve_log_view()
    def _flush_queue(self) -> None:
        if not self._queue:
            if self._flush_timer.isActive():
                self._flush_timer.stop()
            return

        items = self._queue.drain(max_items=128, max_chars=32768)
        notice = self._queue.take_notice()
        if notice:
            # A missing chunk can split a terminal control; do not allow its
            # remainder to swallow the subsequent retained output.
            self._ansi_parser.reset()
            items.insert(0, ("\n" + notice, "warning", True,
                             datetime.now().strftime("%H:%M:%S"), False, None, False))

        if not items:
            return

        additions = []
        cleared = False
        for text, tag, newline, stamp, stream, generation, stream_end in items:
            events = []
            sequence = self._ansi_parser._sequence_id

            def finish_pending():
                pending = self._ansi_parser.finish()
                if pending:
                    events.append((pending, False, self._ansi_pending_tag, self._ansi_pending_stamp, True))

            if generation is not None and generation != self._stream_generation:
                finish_pending()
                self._stream_generation = generation
                self._ansi_parser.style = PLAIN  # A new connection starts unstyled.
                self._release_channels(additions)
            if not stream:
                finish_pending()
                line_open = not self._history_line_start or bool(events)
                prefix = "\n" if line_open and (text or newline) and not text.startswith("\n") else ""
                events.append((prefix + _visible_serial_controls(text) + ("\n" if newline else ""), False, tag, stamp, False))
            else:
                events.extend((content, erased, _styled_tag(tag, style), stamp, True) for content, erased, style in
                              self._ansi_parser.feed(text + ("\n" if newline else "")))
            if self._ansi_parser._pending and self._ansi_parser._sequence_id != sequence:
                self._ansi_pending_tag = tag
                self._ansi_pending_stamp = stamp
            if stream_end:
                finish_pending()
            for clean_text, erase_screen, event_tag, event_stamp, device in events:
                if erase_screen and self._ansi_clear_enabled:
                    additions.clear()
                    self._entries.clear()
                    for journal in (*self._channel_entries.values(), self._shared_entries):
                        journal.clear()
                    self._render_line_start = True
                    self._history_line_start = True
                    cleared = True
                if clean_text:
                    # Device messages go to their <LOGS#Name> log; the app's own lines to every view.
                    pieces = (self._channels.feed(clean_text, (event_tag, event_stamp)) if device
                              else [(clean_text, (event_tag, event_stamp), None, False, False)])
                    for piece in pieces:
                        self._journal(piece, additions)
            if stream_end:
                self._release_channels(additions)

        if self._paused:
            self._paused_dirty = self._paused_dirty or bool(additions) or cleared
            if not self._queue:
                self._flush_timer.stop()
            return

        if cleared:
            self._follow.clear_document(super().clear)
            self._follow.reset()
        chunks, self._render_line_start = self._formatted_chunks(
            additions, self._timestamp_enabled, self._render_line_start)

        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.beginEditBlock()
        try:
            self._insert_chunks(cursor, chunks)
        finally:
            cursor.endEditBlock()
        from main.qt.log_buffer import trim_document
        trim_document(self, self._history_limit)
        if not self._queue and self._flush_timer.isActive():
            self._flush_timer.stop()

    def _view_entries(self):
        return self._entries if self._channel is None else self._channel_entries.get(self._channel, ())

    def channel_names(self) -> list[str]:
        return list(self._channel_entries)

    def set_channel(self, name: str | None) -> None:
        """Show one named log channel, or every line (None)."""
        if name != self._channel:
            if name is not None:
                self._channel_journal(name)  # keeps global messages and the app's lines from now on
            self._channel = name
            self._rebuild_document()

    def _channel_journal(self, name: str):
        """A log's own history, started with the global messages before it; None past the limit."""
        journal = self._channel_entries.get(name)
        if journal is None and len(self._channel_entries) < LOG_CHANNEL_LIMIT:
            from main.qt.log_buffer import LogBuffer
            journal = self._channel_entries[name] = LogBuffer(self._history_limit, self._scrollback,
                                                              lambda item: item[0])
            for entry in self._shared_entries:
                journal.append(entry)
            self.channel_seen.emit(name)
        return journal

    def _release_channels(self, additions) -> None:
        for piece in self._channels.flush():
            self._journal(piece, additions)
        self._channels.reset()

    def _journal(self, piece, additions) -> None:
        """Everything goes to All; a message also to its log; a global message (shared) and the app's
        lines (channel None) to every view."""
        text, (tag, stamp), channel, label, shared = piece
        if label:
            # All marks each message with its log's name, on a line of its own; every other log's
            # view marks a global message too.
            entries = ([] if self._history_line_start else [("\n", tag, False, stamp)]) + [
                (f"[{channel}] ", "dim", False, stamp)]
            for entry in entries:
                self._entries.append(entry)
            if self._channel is None:
                additions.extend(entries)
            self._history_line_start = False
            if shared:
                self._channel_journal(channel)
                mark = entries[-1]
                self._shared_entries.append(mark)
                for name, journal in self._channel_entries.items():
                    if name != channel:
                        journal.append(mark)
                if self._channel not in (None, channel):
                    additions.append(mark)
            return
        entry = (text, tag, False, stamp)
        self._entries.append(entry)
        self._history_line_start = text.endswith("\n")
        if channel is None or shared:
            if shared:
                self._channel_journal(channel)
                self._shared_entries.append(entry)
            journals = self._channel_entries.values()
        elif channel:
            journal = self._channel_journal(channel)
            journals = (journal,) if journal is not None else ()
        else:
            journals = ()
        for journal in journals:
            journal.append(entry)
        if self._channel is None or channel is None or shared or channel == self._channel:
            additions.append(entry)

    @Slot()
    def clear(self) -> None:
        self._entries.clear()
        for journal in (*self._channel_entries.values(), self._shared_entries):
            journal.clear()
        self._channels.reset()
        self._queue.clear()
        self._ansi_parser.reset(style=True)
        self._render_line_start = True
        self._history_line_start = True
        self._stream_generation = None
        self._paused_dirty = False
        if self._flush_timer.isActive():
            self._flush_timer.stop()
        self._follow.clear_document(super().clear)
        self._follow.reset()


class ClickableLabel(IconLabel):
    """A label that works as a button while clickable: a left click, or Enter or Space when focused."""
    clicked = Signal()

    def __init__(self, text="", parent=None, *, icon_name=""):
        super().__init__(text, parent, icon_name=icon_name)
        self._clickable = False

    def set_clickable(self, clickable: bool) -> None:
        self._clickable = bool(clickable)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._clickable else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._clickable:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and self._clickable:
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class ClickableStatusLabel(ClickableLabel):
    """Connection status label that responds to mouse click and keyboard trigger when connected."""

    def __init__(self, text="", parent=None, *, icon_name=""):
        super().__init__(text, parent, icon_name=icon_name)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_connected(self, connected: bool) -> None:
        self.set_clickable(connected)
        self.setToolTip("Connected" if connected else "Disconnected")


_LOGS_EXAMPLES = {
    False: 'Serial.println("<LOGS#Setup>Wi-Fi up<LOGS#Setup>");\n'
           'Serial.printf("<LOGS#Sensors>%.1f C<LOGS#Sensors>\\n", t);\n'
           'Serial.println("<LOGS#!Status!>Battery low<LOGS#!Status!>");',
    True: 'print("<LOGS#Setup>Wi-Fi up<LOGS#Setup>")\n'
          'print("<LOGS#Sensors>%.1f C<LOGS#Sensors>" % t)\n'
          'print("<LOGS#!Status!>Battery low<LOGS#!Status!>")',
}


def open_logs_guide(parent, *, micropython=False):
    """The Logs caption's card: how a sketch sends each message to a named log."""
    from main.core.theme import get_palette
    from main.qt.sketch_tools.wiring_dialogs import WorkbenchDialog, add_text_body
    from main.qt.theme import glass_tokens
    dialog = WorkbenchDialog(parent, QSize(500, 260), fit_text=True)
    dialog.setObjectName("serial-logs-guide")
    dialog.setWindowTitle("How to use logs")
    palette, glass = get_palette(Theme.active_theme), glass_tokens(Theme.active_theme)
    dialog.setStyleSheet(
        f"QLabel#serial-logs-example {{ font-family: monospace; background: {palette['BG_MID']}; "
        f"border: 1px solid {glass['rim']}; border-radius: 8px; padding: 8px 10px; }}")
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(18, 16, 18, 14)
    layout.setSpacing(10)
    body = add_text_body(layout)
    for text in ("Put each message between two copies of its log's tag:", None,
                 "The Logs list beside the baud rate shows all logs or one log at a time, over USB and "
                 "Wi-Fi alike. All logs shows each message after its name: [Setup] Wi-Fi up.",
                 "A name between ! marks, as in <LOGS#!Status!>, makes a global log: every log shows "
                 "its messages, after its name.",
                 "A name has 1 to 24 letters, digits, _ or -. The list offers the names in the sketch "
                 "and any new one the board prints. A message ends at its closing tag or the end of its line."):
        label = QLabel(_LOGS_EXAMPLES[micropython] if text is None else text, body.parentWidget())
        label.setTextFormat(Qt.TextFormat.PlainText)
        if text is None:
            label.setObjectName("serial-logs-example")
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        else:
            label.setWordWrap(True)
        body.addWidget(label)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, dialog)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.open()
    return dialog


class SerialDisconnectDialog(GlassDialog):
    """Glassmorphism confirmation modal to cleanly disconnect from the active board."""

    DEFAULT_PROMPT = "Do you want to disconnect to the current board?"
    # Prompt variant supported: "Do you want to disconnect from the current board?"

    def __init__(self, parent: QWidget | None = None, prompt_text: str = DEFAULT_PROMPT):
        super().__init__(parent)
        self.setObjectName("serial-disconnect-dialog")
        self.setWindowTitle("Disconnect Serial")
        self.setModal(True)
        self.setMinimumSize(360, 140)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)

        self._prompt_label = QLabel(prompt_text, self)
        self._prompt_label.setWordWrap(True)
        self._prompt_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._prompt_label)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        btn_row.addStretch(1)

        self.btn_yes = QPushButton("YES", self)
        self.btn_yes.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_yes.setAccessibleName("Confirm disconnect")
        self.btn_yes.clicked.connect(self._on_yes)
        btn_row.addWidget(self.btn_yes)

        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setAccessibleName("Cancel disconnect")
        self.btn_cancel.setDefault(True)
        self.btn_cancel.setFocus()
        self.btn_cancel.clicked.connect(self._on_cancel)
        btn_row.addWidget(self.btn_cancel)

        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        self._apply_dialog_theme()

        try:
            from main.qt.signals import signals
            signals.theme_changed.connect(self._apply_dialog_theme)
        except Exception:
            pass

    def _apply_dialog_theme(self, theme_name: str | None = None) -> None:
        active = theme_name or (Theme.active_theme() if callable(Theme.active_theme) else Theme.active_theme)
        inks = glass_inks(active)
        red_color = inks.get("error", "#e74c3c")
        text_color = inks.get("normal", "#e3edf6")
        self._prompt_label.setStyleSheet(f"color: {text_color}; font-size: 13px; font-weight: 500; background: transparent;")
        self.btn_yes.setStyleSheet(f"color: {red_color}; font-weight: bold; border-color: rgba(231, 76, 60, 0.4);")
        self.btn_cancel.setStyleSheet(f"color: {text_color};")

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._on_cancel()
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_yes(self) -> None:
        self.btn_yes.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.accept()

    def _on_cancel(self) -> None:
        self.btn_yes.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.reject()


class SerialPanel(QWidget):
    """
    Full serial monitor panel: header controls + output view + send bar.
    Mirrors the Tkinter serial_monitor_frame structure exactly.
    """

    def __init__(self, backend, parent: QWidget | None = None):
        super().__init__(parent)
        self._backend = backend
        self._paused = False
        self._network = False  # A Wi-Fi port has no baud rate; every port lists the sketch's logs.
        self._logs_connected = False
        self._setup_ui()
        self._refresh_log_channels()
        from main.core.config import get_theme_mode
        self.apply_theme(get_theme_mode())

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Header ───────────────────────────────────────────────────────────
        header = QWidget()
        self._header = header
        header.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        header.setObjectName("serial-header")
        header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        h = QGridLayout(header)
        h.setContentsMargins(10, 4, 10, 4)
        h.setSpacing(8)
        self._header_layout = h

        title = QLabel("Serial monitor")
        self._title_lbl = title
        title.setStyleSheet("color: #00d2ff; font-weight: bold; font-size: 12px;")
        h.addWidget(title, 0, 0)

        # Reset MCU button
        self.btn_reset = QPushButton("Reset", icon_name="reload")
        self.btn_reset.setFixedHeight(26)
        self.btn_reset.setToolTip("Hardware reboot microcontroller via DTR/RTS reset pulse")
        self.btn_reset.clicked.connect(self._on_reset)
        h.addWidget(self.btn_reset, 0, 1)

        # Pause button
        self.btn_pause = QPushButton("Pause", icon_name="pause")
        self.btn_pause.setFixedHeight(26)
        self.btn_pause.setCheckable(True)
        self.btn_pause.setToolTip("Pause / resume serial stream display")
        self.btn_pause.clicked.connect(self._on_pause_toggle)
        h.addWidget(self.btn_pause, 0, 2)

        h.setColumnStretch(3, 1)

        from main.core.config import load_gui_config
        cfg = load_gui_config()

        # Autoscroll
        self.cb_autoscroll = QCheckBox("Auto-scroll")
        self.cb_autoscroll.setChecked(bool(cfg.get("serial_autoscroll", True)))
        self.cb_autoscroll.setToolTip("Auto-scroll output to newest received line")
        self.cb_autoscroll.stateChanged.connect(self._on_autoscroll_changed)

        # Clear on Action checkbox
        init_clear_serial = bool(cfg.get("clear_serial_on_action", False))
        self.cb_auto_clear = QCheckBox("Clear on Action")
        self.cb_auto_clear.setChecked(init_clear_serial)
        self.cb_auto_clear.setToolTip("Clear serial monitor before each compile/upload/reset action")
        self.cb_auto_clear.stateChanged.connect(self._on_auto_clear_changed)

        # ANSI clear-screen checkbox
        self.cb_ansi_clear = QCheckBox("Clear-screen")
        self.cb_ansi_clear.setChecked(bool(cfg.get("serial_ansi_clear", True)))
        self.cb_ansi_clear.setToolTip("Honour ANSI terminal clear-screen sequences from MCU output")
        self.cb_ansi_clear.stateChanged.connect(self._on_ansi_clear_changed)

        # The free space between the buttons and the connection status (options sit in the footer).
        self._header_gap = QWidget()
        self._header_gap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._header_gap.setMinimumWidth(0)

        # Separator
        div = QFrame()
        self._div_sep = div
        div.setFrameShape(QFrame.Shape.VLine)
        div.setObjectName("separator-vertical")
        h.addWidget(div, 0, 6)

        # Connection status label
        initial_connected = False
        if self._backend and getattr(self._backend, "serial_running", False):
            initial_connected = True

        self.lbl_status = ClickableStatusLabel("Connected" if initial_connected else "Disconnected", icon_name="connected" if initial_connected else "disconnected")
        self.lbl_status.clicked.connect(self._on_status_clicked)
        self.lbl_status.set_connected(initial_connected)
        self._disconnect_dialog = None
        self._connection_text = self.lbl_status.text()
        self._connection_color_tag = "success" if initial_connected else "error"
        h.addWidget(self.lbl_status, 0, 7)
        # The link state shows beside the Serial port caption (ControlsBar); this label only keeps it.
        self.lbl_status.hide()

        div2 = QFrame()
        self._div2_sep = div2
        div2.setFrameShape(QFrame.Shape.VLine)
        div2.setObjectName("separator-vertical")
        h.addWidget(div2, 0, 8)

        # Baud rate container (label + combo)
        self.baud_container = QWidget()
        self.baud_container.setObjectName("serial-baud-container")
        # Scoped, so the baud list's popup keeps its own theme fill.
        self.baud_container.setStyleSheet("QWidget#serial-baud-container { background: transparent; }")
        b_layout = QHBoxLayout(self.baud_container)
        b_layout.setContentsMargins(0, 0, 0, 0)
        b_layout.setSpacing(6)

        self._lbl_baud = QLabel("Baud rate")
        self._lbl_baud.setStyleSheet("font-size: 11px; font-weight: 600; background: transparent;")
        # The container can stretch; the caption stays beside its field.
        self._lbl_baud.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        b_layout.addWidget(self._lbl_baud)

        from main.qt.toolbar import MarqueeComboBox
        self.baud_combo = MarqueeComboBox()
        self.baud_combo.addItems(_BAUD_RATES)
        initial_baud = str(getattr(self._backend, "current_baud", 115200) or 115200)
        if self.baud_combo.findText(initial_baud) < 0:
            self.baud_combo.addItem(initial_baud)
        self.baud_combo.setCurrentText(initial_baud)
        self.baud_combo.setFixedWidth(self._get_adaptive_baud_width())
        self.baud_combo.setToolTip("Serial monitor baud rate")
        self.baud_combo.currentTextChanged.connect(self._on_baud_changed)
        b_layout.addWidget(self.baud_combo)

        # Every port, USB or Wi-Fi, lists the sketch's <LOGS#Name> logs; the caption opens the logs guide.
        self._lbl_logs = ClickableLabel("Logs")
        self._lbl_logs.setStyleSheet("font-size: 11px; font-weight: 600; background: transparent;")
        self._lbl_logs.clicked.connect(self._open_logs_guide)
        self._lbl_logs.set_clickable(True)
        self._lbl_logs.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._lbl_logs.setToolTip("How to use logs")
        self._lbl_logs.setAccessibleDescription("Opens how to use logs")
        font = self._lbl_logs.font()
        font.setUnderline(True)
        self._lbl_logs.setFont(font)
        self._lbl_logs.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        b_layout.addWidget(self._lbl_logs)
        self._logs_guide = None
        # A long log name slides through the field, its tooltip names it, and the list shows it whole.
        self.logs_combo = MarqueeComboBox()
        self.logs_combo.addItem("All logs")
        self.logs_combo.setToolTip("Show all logs, or one: the messages the sketch puts between <LOGS#Name> tags")
        self.logs_combo.setFixedWidth(self._get_adaptive_baud_width(combo=self.logs_combo))
        self.logs_combo.currentIndexChanged.connect(self._on_log_channel_changed)
        b_layout.addWidget(self.logs_combo)

        self._baud_container = self.baud_container
        h.addWidget(self.baud_container, 0, 9)

        # Copy button
        self.btn_copy = QPushButton("Copy", icon_name="copy")
        self.btn_copy.setFixedHeight(26)
        self.btn_copy.setToolTip("Copy serial monitor output to clipboard")
        self.btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy.clicked.connect(self._copy_output)
        h.addWidget(self.btn_copy, 0, 10)

        # Clear button
        self.btn_clear = QPushButton("Clear", icon_name="clear")
        self.btn_clear.setFixedHeight(26)
        self.btn_clear.setToolTip("Clear serial monitor output buffer")
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.clicked.connect(self._output_clear)
        h.addWidget(self.btn_clear, 0, 11)

        self._header_stacked = None
        self._header_mode = None
        self._header_row_layouts = (QHBoxLayout(), QHBoxLayout())
        self._display_options = QToolButton(header)
        self._display_options.setObjectName("serial-display-options")
        self._display_options.setText("Options")
        self._display_options.setAccessibleName("Serial display options")
        self._display_options.setToolTip("Serial display options, including Wrap lines; also available by right-clicking output")
        self._display_options.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = GlassMenu(self._display_options)
        self._baud_menu = menu.addMenu("Baud rate")
        self._baud_menu.aboutToShow.connect(self._populate_baud_menu)
        self._baud_menu.menuAction().setVisible(False)
        self._logs_menu = menu.addMenu("Logs")
        self._logs_menu.aboutToShow.connect(self._populate_logs_menu)
        self._logs_menu.menuAction().setVisible(False)
        self._display_option_actions = []
        self._wrap_action = menu.addAction("Wrap lines")
        self._wrap_action.setObjectName("serial-wrap-lines")
        self._wrap_action.setCheckable(True)
        self._wrap_action.setChecked(bool(cfg.get("serial_line_wrap", True)))
        self._wrap_action.setToolTip("Fit long lines to the panel width; copied output keeps its original line breaks")
        self._wrap_action.toggled.connect(self._on_line_wrap_changed)
        self._noise_action = menu.addAction("Summarize unreadable data")
        self._noise_action.setObjectName("serial-collapse-noise")
        self._noise_action.setCheckable(True)
        self._noise_action.setChecked(bool(cfg.get("serial_collapse_noise", True)))
        self._noise_action.setToolTip("Show a byte count for noise instead of every \\xNN; turn off to see raw bytes")
        self._noise_action.toggled.connect(self._on_collapse_noise_changed)
        menu.aboutToShow.connect(self._sync_display_options)
        menu.addSeparator()
        menu.addAction("Copy output", self._copy_output)
        menu.addAction("Clear output", self._output_clear)
        self._display_options.setMenu(menu)
        self._display_options.hide()
        # ── Separator ────────────────────────────────────────────────────────
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setObjectName("separator")

        # ── Output View ───────────────────────────────────────────────────────
        from main.qt.sketch_tools.serial_view import LinkedSerialView
        self._output = LinkedSerialView(self)
        self._output.copy_started.connect(self._cancel_copy_output)
        self._output.channel_seen.connect(self._add_log_channel)
        self._output.line_wrap_changed.connect(self._sync_display_options)
        self._output.collapse_noise_changed.connect(self._apply_collapse_noise)
        self._output.set_autoscroll(self.cb_autoscroll.isChecked())
        self._output.set_ansi_clear_enabled(self.cb_ansi_clear.isChecked())
        output_policy = self._output.sizePolicy()
        output_policy.setVerticalPolicy(QSizePolicy.Policy.Ignored)
        self._output.setSizePolicy(output_policy)
        self._output.setMinimumHeight(24)

        # ── Send Bar ─────────────────────────────────────────────────────────
        send_bar = QWidget()
        send_bar.setFixedHeight(40)
        send_bar.setObjectName("serial-send-bar")
        sb = QHBoxLayout(send_bar)
        sb.setContentsMargins(10, 4, 10, 4)
        sb.setSpacing(8)

        self._send_layout = sb
        self._send_bar = send_bar
        self._send_label = QLabel("Send >")
        sb.addWidget(self._send_label)

        self.input_field = QLineEdit()
        self.input_field.setPlaceholderText("Type command and press Enter…")
        self.input_field.returnPressed.connect(self._send_serial)
        self.input_field.setEnabled(initial_connected)
        self.input_field.setMinimumWidth(0)
        self.input_field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        sb.addWidget(self.input_field, stretch=1)

        # Line ending selector
        self.line_ending_combo = QComboBox()
        for label, _ in _LINE_ENDINGS:
            self.line_ending_combo.addItem(label)
        self.line_ending_combo.setCurrentIndex(3)  # \r\n default
        self.line_ending_combo.setFixedWidth(70)
        sb.addWidget(self.line_ending_combo)

        self.btn_send = QPushButton("Send")
        self.btn_send.setObjectName("btn-serial-send")
        self.btn_send.setFixedHeight(30)
        self.btn_send.clicked.connect(self._send_serial)
        self.btn_send.setEnabled(initial_connected)
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor if initial_connected else Qt.CursorShape.ArrowCursor)
        sb.addWidget(self.btn_send)

        # Initial gating for header buttons
        self.btn_reset.setEnabled(initial_connected)
        self.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor if initial_connected else Qt.CursorShape.ArrowCursor)
        self.btn_pause.setEnabled(initial_connected)
        self.btn_pause.setCursor(Qt.CursorShape.PointingHandCursor if initial_connected else Qt.CursorShape.ArrowCursor)

        # Assemble layout (top-to-bottom)
        root.addWidget(header)
        root.addWidget(sep)
        root.addWidget(self._output, stretch=1)
        root.addWidget(send_bar)
        # Every option sits at the bottom-left, under the send line, at every width.
        from main.qt.monitor_options import MonitorOptionsFooter
        self._options_footer = MonitorOptionsFooter(self)
        self._options_footer.add_option(self.cb_autoscroll, "Auto-scroll", "Auto-scroll")
        self._options_footer.add_option(self.cb_auto_clear, "Clear Serial Monitor on Action", "Clear on Action")
        self._options_footer.add_option(self.cb_ansi_clear, "Clear-screen from the MCU (ANSI)", "Clear-screen")
        root.addWidget(self._options_footer)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.set_responsive_width(event.size().width())

    def _get_adaptive_baud_width(self, width: int | None = None, combo=None) -> int:
        """Reserve text and arrow space without multiplying Qt's logical metrics (the baud or the Logs list)."""
        combo = combo or self.baud_combo
        try:
            fm = combo.fontMetrics()
            texts = _BAUD_RATES if combo is self.baud_combo else [combo.itemText(i) for i in range(combo.count())]
            text_w = min(max(fm.horizontalAdvance(b) for b in texts), fm.horizontalAdvance("0" * 12))
        except Exception:
            text_w = 48

        # A very narrow pane keeps exactly what its padding and arrow need around the longest rate.
        return text_w + 40 if width is not None and width < 420 else max(86, text_w + 44)

    def update_adaptive_sizing(self) -> None:
        """Refresh adaptive sizing when screen resolution or DPI scaling changes."""
        w = getattr(self, "_current_responsive_width", self.width())
        self.set_responsive_width(w)

    def set_responsive_width(self, width: int) -> None:
        """Dynamically adapt header controls, checkboxes, and labels based on width."""
        self._current_responsive_width = width
        baud_w = self._get_adaptive_baud_width(width)
        if width >= 1100:
            self._is_ultra_compact = False
            self._title_lbl.setText("Serial monitor")
            self.btn_reset.set_icon("reload")
            self.btn_reset.setText("Reset")
            self.btn_pause.set_icon("resume" if self._paused else "pause")
            self.btn_pause.setText("Resume" if self._paused else "Pause")
            captions = ("Baud rate", "Logs")
            self.baud_combo.setFixedWidth(baud_w)
            self.btn_copy.set_icon("copy")
            self.btn_copy.setText("Copy")
            self.btn_clear.set_icon("clear")
            self.btn_clear.setText("Clear")
            if hasattr(self, "_header_layout"):
                self._header_layout.setSpacing(8)
                self._header_layout.setContentsMargins(10, 4, 10, 4)
        elif width >= 850:
            self._is_ultra_compact = False
            self._title_lbl.setText("Serial")
            self.btn_reset.set_icon("reload")
            self.btn_reset.setText("Reset")
            self.btn_pause.set_icon("resume" if self._paused else "pause")
            self.btn_pause.setText("Resume" if self._paused else "Pause")
            captions = ("BAUD", "LOGS")
            self.baud_combo.setFixedWidth(baud_w)
            self.btn_copy.set_icon("copy")
            self.btn_copy.setText("Copy")
            self.btn_clear.set_icon("clear")
            self.btn_clear.setText("Clear")
            if hasattr(self, "_header_layout"):
                self._header_layout.setSpacing(5)
                self._header_layout.setContentsMargins(6, 4, 6, 4)
        else:
            self._is_ultra_compact = True
            self._title_lbl.setText("Serial")
            self.btn_reset.set_icon("reload")
            self.btn_reset.setText("")
            self.btn_pause.set_icon("resume" if self._paused else "pause")
            self.btn_pause.setText("")
            captions = None  # The narrowest header hides both captions.
            self.baud_combo.setFixedWidth(baud_w)
            self.btn_copy.set_icon("copy")
            self.btn_copy.setText("")
            self.btn_clear.set_icon("clear")
            self.btn_clear.setText("")
            if hasattr(self, "_header_layout"):
                self._header_layout.setSpacing(4)
                self._header_layout.setContentsMargins(4, 4, 4, 4)

        if captions:
            self._lbl_baud.setText(captions[0])
            self._lbl_logs.setText(captions[1])
        self._lbl_baud.setVisible(captions is not None and not self._network)
        self._lbl_logs.setVisible(captions is not None)
        self.baud_combo.setVisible(not self._network)  # A Wi-Fi link has no baud rate.
        self.logs_combo.setFixedWidth(self._get_adaptive_baud_width(width, self.logs_combo))
        self._reflow_header(width)
        compact_send = width < 420
        self._send_label.setVisible(not compact_send)
        self._send_layout.setContentsMargins(4 if compact_send else 10, 4, 4 if compact_send else 10, 4)
        self._send_layout.setSpacing(4 if compact_send else 8)
        short_panel = self.height() < 140
        self.btn_send.setFixedHeight(26 if short_panel else 30)
        self._send_bar.setFixedHeight(32 if short_panel else 40)
        self._send_layout.setContentsMargins(4 if compact_send else 10, 2 if short_panel else 4, 4 if compact_send else 10, 2 if short_panel else 4)

    def _sync_display_options(self) -> None:
        previous = self._wrap_action.blockSignals(True)
        self._wrap_action.setChecked(self._output._line_wrap_enabled)
        self._wrap_action.blockSignals(previous)
        previous = self._noise_action.blockSignals(True)
        self._noise_action.setChecked(self._output._collapse_noise)
        self._noise_action.blockSignals(previous)
        for action, checkbox in self._display_option_actions:
            action.blockSignals(True)
            action.setChecked(checkbox.isChecked())
            action.blockSignals(False)

    def _populate_baud_menu(self):
        self._fill_list_menu(self._baud_menu, self.baud_combo)

    def _populate_logs_menu(self):
        self._fill_list_menu(self._logs_menu, self.logs_combo)
        self._logs_menu.addSeparator()  # The narrowest header hides the Logs caption.
        self._logs_menu.addAction("How to use logs", self._open_logs_guide)

    @staticmethod
    def _fill_list_menu(menu, combo):
        menu.clear()
        for index in range(combo.count()):
            action = menu.addAction(combo.itemText(index))
            action.setCheckable(True)
            action.setChecked(index == combo.currentIndex())
            action.triggered.connect(lambda _checked=False, index=index: combo.setCurrentIndex(index))

    def _reflow_header(self, width: int) -> None:
        h = self._header_layout
        first = (self._title_lbl, self.btn_reset, self.btn_pause, self.btn_copy, self.btn_clear)
        second = (self.baud_container,)
        regular = (self._title_lbl, self.btn_reset, self.btn_pause, self._header_gap, self._div_sep,
                   self.baud_container, self.btn_copy, self.btn_clear)
        self.lbl_status.setText(self._connection_text)
        required = sum(w.minimumSizeHint().width() for w in regular) + 60
        row_required = max(sum(widget.minimumSizeHint().width() for widget in row) + h.spacing() * (len(row) - 1) for row in (first, second))
        mode = "single" if width >= required else "stacked" if width >= row_required + 16 else "micro"
        if self.height() < 140:
            mode = "short"
            h.setContentsMargins(4, 2, 4, 2)
            h.setSpacing(3)
        compact_options = mode in ("micro", "short")
        # The row that holds the Baud rate and Logs lists in the narrow modes; when both lists cannot fit
        # there, they move into the Options menu instead of being squeezed out of sight.
        row = ((self.btn_reset, self.btn_pause, self.baud_container, self._display_options)
               if mode == "short" else (self.baud_container, self._display_options) if mode == "micro" else ())
        row_width = (sum(widget.minimumSizeHint().width() for widget in row) + (len(row) - 1) * h.spacing()
                     + h.contentsMargins().left() + h.contentsMargins().right())
        menu_baud = bool(row) and width < row_width
        self.baud_container.setVisible(not menu_baud)
        self._baud_menu.menuAction().setVisible(menu_baud and not self._network)
        self._logs_menu.menuAction().setVisible(menu_baud)
        self.lbl_status.setText("" if compact_options else self._connection_text)
        self.lbl_status.setToolTip(self._connection_text)
        self.lbl_status.setAccessibleName(self._connection_text)
        if mode != self._header_mode:
            for widget in (*regular, self._display_options):
                h.removeWidget(widget)
                for row in self._header_row_layouts:
                    row.removeWidget(widget)
            for row in self._header_row_layouts:
                while row.count():
                    row.takeAt(0)  # The stacked row's stretch is rebuilt with it.
                h.removeItem(row)
            for col in range(len(regular)):
                h.setColumnStretch(col, 0)
            self._div_sep.setVisible(mode == "single")
            self._div2_sep.setVisible(False)
            self._header_gap.setVisible(mode == "single")
            self._display_options.setVisible(compact_options)
            self._title_lbl.setVisible(mode != "short")
            self.btn_copy.setVisible(mode != "short")
            self.btn_clear.setVisible(mode != "short")
            if mode == "short":
                for col, widget in enumerate((self.btn_reset, self.btn_pause, self.baud_container, self._display_options)):
                    h.addWidget(widget, 0, col)
                h.setColumnStretch(2, 1)
            elif mode != "single":
                top, bottom = self._header_row_layouts
                for row in (top, bottom):
                    row.setContentsMargins(0, 0, 0, 0)
                    row.setSpacing(h.spacing())
                for widget in first:
                    if widget is self.btn_copy:
                        top.addStretch(1)
                    top.addWidget(widget)
                for widget in ((self.baud_container, self._display_options) if mode == "micro" else second):
                    bottom.addWidget(widget, 1 if widget is self.baud_container else 0)
                h.addLayout(top, 0, 0, 1, len(regular))
                h.addLayout(bottom, 1, 0, 1, len(regular))
            else:
                for col, widget in enumerate(regular):
                    h.addWidget(widget, 0, col)
                h.setColumnStretch(3, 1)
            self._header_mode = mode
            self._header_stacked = mode not in ("single", "short")
        self._header.setFixedHeight(max(30 if mode == "short" else 36, h.sizeHint().height()))

    # ── Slots ─────────────────────────────────────────────────────────────────

    def _on_reset(self) -> None:
        if self._backend:
            self.btn_reset.setEnabled(False)
            self.btn_reset.setCursor(Qt.CursorShape.ArrowCursor)
            def _restore_reset():
                if "Connected" in self._connection_text:
                    self.btn_reset.setEnabled(True)
                    self.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
            QTimer.singleShot(1200, _restore_reset)
            self._backend.reset_mcu()

    def _on_pause_toggle(self, checked: bool) -> None:
        self._paused = checked
        self._output.set_paused(checked)
        if getattr(self, "_is_ultra_compact", False):
            self.btn_pause.set_icon("resume" if checked else "pause")
            self.btn_pause.setText("")
        else:
            self.btn_pause.set_icon("resume" if checked else "pause")
            self.btn_pause.setText("Resume" if checked else "Pause")

    def _on_log_channel_changed(self, index: int) -> None:
        self._output.set_channel(self.logs_combo.itemText(index) if index > 0 else None)

    def _on_baud_changed(self, baud_str: str) -> None:
        try:
            baud = int(baud_str)
            if self._backend:
                self._backend.set_baud_rate(baud)
        except (ValueError, Exception):
            pass

    def _copy_output(self) -> None:
        flush_serial = getattr(self._backend, "flush_serial_output", None)
        if callable(flush_serial):
            flush_serial()
        sig_bus = getattr(self, "_sig_bus", None)
        if sig_bus is not None and hasattr(sig_bus, "flush_pending_logs"):
            sig_bus.flush_pending_logs("serial")
        include_ts = self._output._timestamp_enabled if hasattr(self._output, "_timestamp_enabled") else False
        text = self._output.get_content_for_clipboard(include_timestamp=include_ts)
        clean_text = sanitize_serial_clipboard_text(text)
        self._ensure_copy_timers()
        self._cancel_copy_output()
        self._copy_snapshot = clean_text
        self._copy_attempts = 0
        self._copy_active = True
        self.btn_copy.set_icon("copy")
        self.btn_copy.setText("" if getattr(self, "_is_ultra_compact", False) else "Copying…")
        self.btn_copy.setToolTip("Copying retained serial output to the clipboard")
        self._attempt_copy_output(self._copy_generation)

    def _ensure_copy_timers(self) -> None:
        if hasattr(self, "_copy_retry_timer"):
            return
        self._copy_generation = 0
        self._copy_active = False
        self._copy_snapshot = ""
        self._copy_retry_timer = QTimer(self)
        self._copy_retry_timer.setSingleShot(True)
        self._copy_retry_timer.setInterval(30)
        self._copy_retry_timer.timeout.connect(self._retry_copy_output)
        self._copy_feedback_timer = QTimer(self)
        self._copy_feedback_timer.setSingleShot(True)
        self._copy_feedback_timer.setInterval(1500)
        self._copy_feedback_timer.timeout.connect(self._restore_copy_button)

    def _restore_copy_button(self) -> None:
        self.btn_copy.set_icon("copy")
        self.btn_copy.setText("" if getattr(self, "_is_ultra_compact", False) else "Copy")
        self.btn_copy.setToolTip("Copy serial monitor output to clipboard")

    def _cancel_copy_output(self) -> None:
        """A newer header or selection copy owns the clipboard from now on."""
        if not hasattr(self, "_copy_retry_timer"):
            return
        self._copy_generation += 1
        self._copy_active = False
        self._copy_snapshot = ""
        self._copy_retry_timer.stop()
        self._copy_feedback_timer.stop()
        self._restore_copy_button()

    def _retry_copy_output(self) -> None:
        self._attempt_copy_output(self._copy_retry_generation)

    def _attempt_copy_output(self, generation: int) -> None:
        if not self._copy_active or generation != self._copy_generation:
            return
        self._copy_attempts += 1
        try:
            clipboard = QApplication.clipboard()
            clipboard.setText(self._copy_snapshot)
            accepted = clipboard.text() == self._copy_snapshot
        except RuntimeError:
            accepted = False
        if accepted:
            self._copy_active = False
            self._copy_snapshot = ""
            self._copy_retry_timer.stop()
            self.btn_copy.set_icon("check")
            self.btn_copy.setText("" if getattr(self, "_is_ultra_compact", False) else "Copied!")
            self.btn_copy.setToolTip("Retained serial output copied to clipboard")
            self._copy_feedback_timer.start()
        elif self._copy_attempts < 3:
            self._copy_retry_generation = generation
            self._copy_retry_timer.start()
        else:
            self._copy_active = False
            self._copy_snapshot = ""
            self._copy_retry_timer.stop()
            self.btn_copy.set_icon("warning")
            self.btn_copy.setText("" if getattr(self, "_is_ultra_compact", False) else "Copy failed")
            self.btn_copy.setToolTip("The system clipboard did not accept the text. Try Copy again.")

    def _output_clear(self) -> None:
        clear_serial = getattr(self._backend, "clear_serial_output", None)
        if callable(clear_serial) and clear_serial() is True:
            return
        sig_bus = getattr(self, "_sig_bus", None)
        if sig_bus is not None and hasattr(sig_bus, "clear_log_queue"):
            sig_bus.clear_log_queue("serial")
        self._output.clear()

    def _on_timestamp_changed(self, state: int) -> None:
        is_checked = bool(state)
        from main.qt.preferences import save_display_preference
        if not save_display_preference("timestamp_enabled", is_checked, "Timestamps"):
            self.sync_timestamp(self._output._timestamp_enabled)
            return
        self._output.set_timestamp_enabled(is_checked)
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
        self._output.set_timestamp_enabled(checked)

    def _send_serial(self) -> None:
        text = self.input_field.text()
        if not text or not self._backend:
            return
        idx = self.line_ending_combo.currentIndex()
        ending_key = _LINE_ENDINGS[idx][1] if idx < len(_LINE_ENDINGS) else "both"
        if self._backend.serial_send(text, ending_key):
            self.input_field.clear()

    def _on_auto_clear_changed(self, state: int) -> None:
        is_checked = self.cb_auto_clear.isChecked()
        from main.qt.preferences import save_display_preference, restore_checkbox
        if not save_display_preference("clear_serial_on_action", is_checked, "Clear serial monitor on action"):
            restore_checkbox(self.cb_auto_clear, not is_checked)
            return
        if self._backend is not None:
            self._backend.clear_serial_on_action = is_checked
        from main.qt.signals import signals
        if hasattr(signals, "clear_serial_on_action_changed"):
            signals.clear_serial_on_action_changed.emit(is_checked)

    def _on_autoscroll_changed(self, state: int) -> None:
        enabled = bool(state)
        from main.qt.preferences import save_display_preference, restore_checkbox
        if not save_display_preference("serial_autoscroll", enabled, "Serial auto-scroll"):
            restore_checkbox(self.cb_autoscroll, self._output._autoscroll)
            return
        self._output.set_autoscroll(enabled)

    def _on_line_wrap_changed(self, enabled: bool) -> None:
        self._output.request_line_wrap(enabled)
        self._sync_display_options()

    def _on_collapse_noise_changed(self, enabled: bool) -> None:
        self._output.request_collapse_noise(enabled)
        self._sync_display_options()

    def _apply_collapse_noise(self, enabled: bool) -> None:
        """The reader picks this up on its next bytes, without reopening the port."""
        if self._backend is not None:
            self._backend.serial_collapse_noise = bool(enabled)
        self._sync_display_options()

    def _on_ansi_clear_changed(self, state: int) -> None:
        enabled = bool(state)
        from main.qt.preferences import save_display_preference, restore_checkbox
        if not save_display_preference("serial_ansi_clear", enabled, "Serial clear-screen"):
            restore_checkbox(self.cb_ansi_clear, self._output._ansi_clear_enabled)
            return
        self._output.set_ansi_clear_enabled(enabled)

    def sync_clear_serial_on_action(self, checked: bool) -> None:
        if self.cb_auto_clear.isChecked() != checked:
            self.cb_auto_clear.blockSignals(True)
            self.cb_auto_clear.setChecked(checked)
            self.cb_auto_clear.blockSignals(False)

    @Slot(dict)
    def update_status(self, payload: dict) -> None:
        """Handle serial:status signal."""
        generation = payload.get("generation")
        if generation is not None:
            previous = getattr(self, "_status_generation", None)
            if previous is not None and generation < previous:
                return
            self._status_generation = generation
        connected: bool = payload.get("connected", False)
        state: str = payload.get("state", "connected" if connected else "disconnected")
        is_conn = bool(connected or state == "connected")
        if is_conn:
            self.lbl_status.set_icon("connected")
            self.lbl_status.setText("Connected")
            self._connection_color_tag = "success"
            self.lbl_status.set_connected(True)
        elif payload.get("online"):
            # The Wi-Fi board answered: it is up, but its sketch serves no Serial Monitor (the output says why).
            self.lbl_status.set_icon("time")
            self.lbl_status.setText("No monitor server")
            self._connection_color_tag = "warning"
            self.lbl_status.set_connected(False)
        elif state in ("connecting", "reconnecting"):
            self.lbl_status.set_icon("time")
            self.lbl_status.setText(state.capitalize() + "...")
            self._connection_color_tag = "warning"
            self.lbl_status.set_connected(False)
        else:
            self.lbl_status.set_icon("disconnected")
            self.lbl_status.setText("Disconnected")
            self._connection_color_tag = "error"
            self.lbl_status.set_connected(False)
        self._apply_connection_color()
        self._connection_text = self.lbl_status.text()
        self._reflow_header(getattr(self, "_current_responsive_width", self.width()))

        # A Wi-Fi (OTA) board's monitor is a TCP link: it has no baud rate and no DTR/RTS reset.
        from main.core.ota import is_network_port
        network = is_network_port(payload.get("port"))
        self._set_network_mode(network, connected=is_conn)

        # Status comes from the connection that actually opened.  Reflect it
        # without re-emitting a baud-change request, so the displayed value
        # cannot drift from the active serial session during a reconnect.
        confirmed_baud = str(payload.get("baud", "") or "")
        if not network and confirmed_baud and self.baud_combo.currentText() != confirmed_baud:
            if self.baud_combo.findText(confirmed_baud) < 0:
                self.baud_combo.addItem(confirmed_baud)
            self.baud_combo.blockSignals(True)
            self.baud_combo.setCurrentText(confirmed_baud)
            self.baud_combo.blockSignals(False)
            self.baud_combo.refresh_current_text()

        self.btn_reset.setEnabled(is_conn and not network)
        self.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor if is_conn and not network else Qt.CursorShape.ArrowCursor)

        self.btn_pause.setEnabled(is_conn)
        self.btn_pause.setCursor(Qt.CursorShape.PointingHandCursor if is_conn else Qt.CursorShape.ArrowCursor)
        if not is_conn and self._paused:
            self._paused = False
            self.btn_pause.setChecked(False)
            self.btn_pause.set_icon("pause")
            self.btn_pause.setText("Pause")
            self._output.set_paused(False)

        if hasattr(self, "btn_send") and self.btn_send:
            self.btn_send.setEnabled(is_conn)
            self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor if is_conn else Qt.CursorShape.ArrowCursor)

        if hasattr(self, "input_field") and self.input_field:
            self.input_field.setEnabled(is_conn)

    def _set_network_mode(self, network: bool, *, connected: bool = False) -> None:
        """A Wi-Fi monitor is a TCP link without a baud rate; every port keeps its Logs list."""
        if connected and not self._logs_connected:
            self._refresh_log_channels()  # The board may run newly uploaded code.
        self._logs_connected = connected
        if network != self._network:
            self._network = network
            self.set_responsive_width(getattr(self, "_current_responsive_width", self.width()))

    def _refresh_log_channels(self) -> None:
        from main.core.log_channels import source_channels
        try:
            project = self._backend.get_project_dir() if self._backend else ""
        except Exception:
            project = ""
        names = source_channels(project) if project else []
        names += [name for name in self._output.channel_names() if name not in names]
        shown = self.logs_combo.currentText() if self.logs_combo.currentIndex() > 0 else ""
        with QSignalBlocker(self.logs_combo):
            self.logs_combo.clear()
            self.logs_combo.addItem("All logs")
            self.logs_combo.addItems(names)
            self.logs_combo.setCurrentIndex(max(0, self.logs_combo.findText(shown)) if shown else 0)
        self.logs_combo.refresh_current_text()
        self._output.set_channel(self.logs_combo.currentText() if self.logs_combo.currentIndex() > 0 else None)
        self._refit_logs()

    def _add_log_channel(self, name: str) -> None:
        if self.logs_combo.findText(name) < 0:
            with QSignalBlocker(self.logs_combo):
                self.logs_combo.addItem(name)
            self._refit_logs()

    def _refit_logs(self) -> None:
        if hasattr(self, "_current_responsive_width"):  # Before its first layout the header has no width to fit.
            self.set_responsive_width(self._current_responsive_width)

    def connect_signals(self, sig_bus, *, connect_theme: bool = True) -> None:
        """Connect to the MCUSignals bus."""
        self._sig_bus = sig_bus
        sig_bus.serial_log.connect(self._output.append_log)
        sig_bus.serial_status.connect(self.update_status)
        sig_bus.serial_clear.connect(self._output.clear)
        if hasattr(sig_bus, "clear_serial_on_action_changed"):
            sig_bus.clear_serial_on_action_changed.connect(self.sync_clear_serial_on_action)
        if hasattr(sig_bus, "timestamp_toggled"):
            sig_bus.timestamp_toggled.connect(self.sync_timestamp)
        if hasattr(sig_bus, "font_size_changed"):
            sig_bus.font_size_changed.connect(self._output.set_font_size)
        if connect_theme and hasattr(sig_bus, "theme_changed"):
            sig_bus.theme_changed.connect(self.apply_theme)
        if self._backend and hasattr(self._backend, "timestamp_enabled"):
            self._output.set_timestamp_enabled(bool(self._backend.timestamp_enabled))

    def apply_theme(self, theme_name: str) -> None:
        """Update serial monitor child widgets to match active theme."""
        self._output.apply_theme(theme_name)
        self._theme_name = theme_name
        from main.core.log_colors import glass_inks
        if hasattr(self, "_title_lbl") and self._title_lbl:
            self._title_lbl.setStyleSheet(f"color: {glass_inks(theme_name)['system']}; font-weight: bold; font-size: 12px;")
        self._apply_connection_color()

    def _apply_connection_color(self) -> None:
        from main.core.log_colors import glass_inks
        colors = glass_inks(getattr(self, "_theme_name", None) or Theme.active_theme)
        color = colors.get(getattr(self, "_connection_color_tag", "error"), colors["normal"])
        self.lbl_status.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600;")

    def _open_logs_guide(self) -> None:
        if self._logs_guide is not None:
            self._logs_guide.raise_()
            self._logs_guide.activateWindow()
            return
        self._logs_guide = open_logs_guide(self.window(),
                                           micropython=getattr(self._backend, "is_micropython", False) is True)
        self._logs_guide.finished.connect(lambda *_: setattr(self, "_logs_guide", None))

    def _on_status_clicked(self) -> None:
        """Open glassmorphism disconnect confirmation modal if actively connected."""
        if not self.lbl_status._clickable:
            return
        if getattr(self, "_disconnect_dialog", None) is not None:
            self._disconnect_dialog.raise_()
            self._disconnect_dialog.activateWindow()
            return
        dlg = SerialDisconnectDialog(self)
        self._disconnect_dialog = dlg
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.confirm_disconnect()
        finally:
            self._disconnect_dialog = None

    def confirm_disconnect(self) -> None:
        """Cleanly disconnect active serial port, release COM port and update UI."""
        if self._backend:
            self._backend.select_port("")
        else:
            self.update_status({"connected": False, "state": "disconnected"})

    def _disconnect_board(self) -> None:
        """Alias for confirm_disconnect for contract parity."""
        self.confirm_disconnect()

