"""Holding view used only until Bootstrap's own Qt window opens.

The release ships Qt, so this exists only while missing or damaged Qt is restored.
It never opens a console. On Windows a small native window (bootstrap_holding_window)
names the current step meanwhile; Bootstrap restores Qt first, then every other
step shows in its window. The installer pipeline stays in bootstrap.py. Workers enqueue
events; only the creating thread handles them, and the window receives them all.
"""
from __future__ import annotations

from collections import deque
import sys
import threading
import time

from src.modules.bootstrap_presentation import BootstrapPresentation, concise_status, parse_package_rows


class ConsoleBootstrapView:
    """Same dispatcher contract as the Qt dialog, without any window or console."""

    MAX_SHOWN_EVENTS = 2500
    MAX_SHOWN_CHARS = 256000
    POLL_SECONDS = .03

    def __init__(self, gui, record_exception, *, dispatcher, stream=None, context=None):
        self.gui, self.record_exception, self.signals = gui, record_exception, dispatcher
        self.thread_id = threading.get_ident()
        self.closed = False
        self._presentation = BootstrapPresentation()
        self._shown = deque()
        self._shown_chars = 0
        self._status = ""
        self._progress = 0
        # pythonw has no console on Windows: a small native window names the step
        # until the Qt window takes over. Other hosts print; tests pass a stream.
        self._stream = stream if stream is not None else (None if sys.platform == "win32" else sys.stdout)
        self._holding = None
        if stream is None and sys.platform == "win32":
            self._holding = self._open_holding_window(context)
        dispatcher.attach(self.dispatch)
        self._write("MCU Flasher setup is preparing its components. Its window opens when they are ready.")

    def _open_holding_window(self, context):
        try:
            from src.modules.bootstrap_holding_window import ROOT, HoldingWindow
            from src.modules.app_identity import claim_process
            claim_process()  # Group it under MCU Flasher's taskbar icon, not Python's.
            if context.lite:  # The setup window that follows wears Lite's paper too.
                from src.modules.lite_launch import lite_dark_mode
                from src.modules.ui_palette import YELLOW, paper_palette
                window = HoldingWindow(paper_palette(lite_dark_mode()), title="MCU Lite", accent=YELLOW,
                                       icon=ROOT / "LITE-MODE/assets/lite.ico")
            else:
                window = HoldingWindow(context.palette, icon=ROOT / "src/assets/mcu_icon.ico")
            return window if window.start() else None
        except Exception as error:  # pylint: disable=broad-except
            self.record_exception(f"Setup holding window could not open: {error}")
            return None

    def _write(self, text):
        if self._stream is None:
            return
        try:
            self._stream.write(text + "\n")
            self._stream.flush()
        except (OSError, ValueError):
            self._stream = None  # Setup continues; the durable log has every line.

    def dispatch(self, name, args):
        if self.closed:
            return
        try:
            if name == "call":
                args[0](*args[1])
            elif name == "close":
                self._on_close()
            elif name != "hide":
                getattr(self, "_on_" + name)(*args)
        except Exception as error:  # pylint: disable=broad-except
            self.record_exception(f"Bootstrap console callback error: {error}")

    def _on_log(self, text, tag):
        self._shown.append((text, tag))
        self._shown_chars += len(text)
        while self._shown and (len(self._shown) > self.MAX_SHOWN_EVENTS or self._shown_chars > self.MAX_SHOWN_CHARS):
            self._shown_chars -= len(self._shown.popleft()[0])
        for event in self._presentation.summaries(text, tag):
            self._write(("" if event.tag in ("section", "subsection") else "  ") + event.text)

    def _on_status(self, text):
        status = concise_status(text)
        if status != self._status:
            self._status = status
            if self._holding is not None:
                self._holding.set_status(status)
            shown = getattr(self, "_percent_shown", True)
            self._write(f"[{self._progress:3d}%] {status}" if shown else f"  {status}")

    def _on_progress_shown(self, shown):
        self._percent_shown = bool(shown)

    def _on_progress(self, value):
        if value >= 0:  # A negative value means running with an unknown total: keep the last one.
            self._progress = max(0, min(100, round(value)))

    def _on_stop_spinner(self, text, _ok):
        self._on_status(text)

    def _on_update_block(self, block_type, table):
        """Live tables appear in the Qt window. The holding window shows their rows as one bar."""
        if self._holding is None:
            return
        rows = parse_package_rows(block_type, table)
        measured = [row.percent for row in rows if row.percent is not None]
        if not measured:
            return
        self._holding.set_progress(sum(measured) / len(measured))
        if len(rows) == 1:
            self._holding.set_status(f"{rows[0].name}: {rows[0].status}")

    def _on_commit_block(self):
        """Nothing to commit: live tables are not printed."""

    def _on_clear_block(self):
        """Nothing to clear: live tables are not printed."""

    def _on_firmware(self, *_board):
        """Board headers appear in the Qt window; status lines name the board here."""

    def snapshot(self):
        """Lines this view already received; queued ones will reach the Qt window once."""
        return list(self._shown)

    def _on_close(self):
        self.signals.close()
        self.retire()

    def retire(self):
        """Close this view while retaining its dispatcher and installer state."""
        self.closed = True
        self._stream = None
        holding, self._holding = self._holding, None
        if holding is not None:
            holding.close()

    def pump(self):
        if not self.closed and threading.get_ident() == self.thread_id:
            self.signals.drain()

    def mainloop(self):
        while not self.closed:
            self.signals.drain()
            if not self.closed:
                time.sleep(self.POLL_SECONDS)


__all__ = ["ConsoleBootstrapView"]
