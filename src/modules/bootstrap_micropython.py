"""Optional ESP-IDF setup shared by the existing Bootstrap launch paths.

Every launcher shows this setup in its own Bootstrap view: the Windows Qt window,
the Linux and macOS Bootstrap window, or a terminal when no window can open. The
view gets one section title, one replace-in-place progress line and one result.
The installer's full output goes to Technical details and the SDK's setup.log.
"""
from __future__ import annotations

import sys
import time

from src.modules import micropython_tools


DESCRIPTION = f"Install ESP-IDF {micropython_tools.IDF_VERSION} to use MicroPython sketches."
TITLE = "Installing optional MicroPython firmware tools"
LABEL = f"ESP-IDF {micropython_tools.IDF_VERSION}"
BAR_CELLS = 50


def offer_pending(arguments, *, install_requested=False) -> bool:
    return (install_requested and "--lite" not in arguments and "--new-window" not in arguments
            and not micropython_tools.idf_ready())


def progress_row(status) -> str:
    """The Bootstrap live row, in the same form as package downloads."""
    head = f"  {LABEL}: {status.phase} — {status.item}"
    if status.percent is None:
        return head
    percent = max(0, min(100, int(status.percent)))
    filled = round(BAR_CELLS * percent / 100)
    return f"{head}\n  {'▰' * filled}{'▱' * (BAR_CELLS - filled)}  {percent:3d}%"


def status_text(status) -> str:
    text = f"{LABEL} · {status.phase} {status.item}"
    return text + (f" · {status.percent}%" if status.percent is not None else "…")


def _duration(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60}m {seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"


def complete_offer(choice, *, view, cancelled=None) -> bool:
    """Run the requested setup in ``view``; a failure never stops the application."""
    if choice != "install":
        return False
    view.section(TITLE)
    started = time.monotonic()
    try:
        failed = micropython_tools.install_idf(report=view.detail, cancelled=cancelled, progress=view.progress)
    except (InterruptedError, KeyboardInterrupt):
        view.end_progress()
        view.result("ESP-IDF setup cancelled. Install it later from Settings → MicroPython setup.", "warn")
        return False
    except Exception as error:  # pylint: disable=broad-except
        view.end_progress()
        view.result(f"ESP-IDF setup failed: {error}", "warn")
        view.result("Arduino C++ sketches are unaffected. Retry from Settings → MicroPython setup; "
                    f"the full output is in {micropython_tools.tool_store() / 'setup.log'}.", "warn")
        return False
    view.end_progress()
    view.result(f"MicroPython firmware tools are ready ({LABEL}, {_duration(time.monotonic() - started)}).", "ok")
    if failed:
        view.result(f"The {', '.join(failed)} firmware did not build; Settings → MicroPython Firmware builds it again. "
                    f"The full output is in {micropython_tools.tool_store() / 'setup.log'}.", "warn")
    return True


class TerminalSetupView:
    """A terminal fallback: one rewritten status line instead of the installer's output."""

    def __init__(self, stream=None):
        self._stream = stream if stream is not None else sys.stdout
        try:
            self._tty = bool(self._stream.isatty())
        except (AttributeError, ValueError):
            self._tty = False
        self._live = False
        self._shown = None

    def _write(self, text):
        try:
            self._stream.write(text)
            self._stream.flush()
        except (OSError, ValueError):
            pass

    def section(self, text):
        self.end_progress()
        self._write(f"\n── {text} ──\n")

    def detail(self, _text):
        """setup.log keeps the installer's output; the terminal shows progress."""

    def progress(self, status):
        text = status_text(status)
        if self._tty:
            self._write("\r\x1b[2K" + text[:150])
            self._live = True
        elif (status.phase, status.item) != self._shown:
            self._write(text + "\n")
        self._shown = (status.phase, status.item)

    def end_progress(self):
        if self._live:
            self._write("\n")
            self._live = False

    def result(self, text, _tag="normal"):
        self.end_progress()
        self._write(text + "\n")


class WindowSetupView:
    """The Linux and macOS Bootstrap window, fed through its launcher pipe."""

    def __init__(self, window):
        self._window = window
        self._live = False

    def section(self, text):
        self._window.section(text)
        self._window.status(text)

    def detail(self, text):
        self._window.log(f"    {text}", "detail")

    def progress(self, status):
        self._window.update_block(progress_row(status))
        self._window.status(status_text(status))
        self._window.set_progress(status.overall)
        self._live = True

    def end_progress(self):
        if self._live:
            self._live = False
            self._window.clear_block()

    def result(self, text, tag="normal"):
        self._window.log(f"  {text}", tag)
        if tag == "ok":
            self._window.set_progress(100.0)


__all__ = ["DESCRIPTION", "LABEL", "TITLE", "TerminalSetupView", "WindowSetupView", "complete_offer",
           "offer_pending", "progress_row", "status_text"]
