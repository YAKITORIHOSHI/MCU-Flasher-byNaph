"""Optional ESP-IDF setup shared by the existing Bootstrap launch paths.

Every launcher shows this setup in its own Bootstrap view: the Windows Qt window,
the Linux Bootstrap window, or a terminal when no window can open. The
view gets one section title, one replace-in-place progress line and one result.
The installer's full output goes to Technical details and the SDK's setup.log.
While firmware is prepared, ``firmware`` starts each board's header (a window
then shows only that board's output) and reports how the board finished.
Once ESP-IDF is installed, each start builds the boards whose firmware is missing
or older than the MicroPython source, so an upload never waits for it.
"""
from __future__ import annotations

import sys
import time

from src.modules import micropython_tools


DESCRIPTION = f"Install ESP-IDF {micropython_tools.IDF_VERSION} to use MicroPython sketches."
TITLE = "Installing optional MicroPython firmware tools"
FIRMWARE_TITLE = "Preparing MicroPython firmware for every board"
LABEL = f"ESP-IDF {micropython_tools.IDF_VERSION}"
BAR_CELLS = 50


def offer_pending(arguments, *, install_requested=False) -> bool:
    """Whether this start installs ESP-IDF: when asked, and always in Offline Mode, which prepares
    MicroPython (every board's firmware and the sketch tools) along with the Arduino boards."""
    # Lite installs ESP-IDF only when asked (its first start chose MicroPython, or Resources).
    if "--new-window" in arguments or ("--lite" in arguments and not install_requested):
        return False
    from src.modules.offline_mode import offline_enabled
    offline = offline_enabled()
    return ((install_requested or offline)
            and not (micropython_tools.idf_ready() and (not offline or micropython_tools.tool_wheels_ready())))


def firmware_pending(arguments) -> list:
    """The boards whose firmware this start builds: ESP-IDF is installed, theirs is not current."""
    return [] if "--new-window" in arguments else micropython_tools.firmware_pending()


def firmware_description(boards) -> str:
    return (f"Build MicroPython {micropython_tools.MICROPYTHON_VERSION} firmware for "
            f"{', '.join(board.name for board in boards)}.")


def progress_row(status) -> str:
    """The Bootstrap live row, in the same form as package downloads."""
    if status.boards:
        return "\n".join(f"  {board}  {state}" for board, state in status.boards)
    head = f"  {LABEL}: {status.phase} — {status.item}"
    if status.percent is None:
        return head
    percent = max(0, min(100, int(status.percent)))
    filled = round(BAR_CELLS * percent / 100)
    return f"{head}\n  {'▰' * filled}{'▱' * (BAR_CELLS - filled)}  {percent:3d}%"


def status_text(status) -> str:
    if status.boards:
        return f"Building MicroPython firmware · {status.percent}%"
    text = f"{LABEL} · {status.phase} {status.item}"
    return text + (f" · {status.percent}%" if status.percent is not None else "…")


def firmware_detail(board) -> str:
    """The board header's second line: where its firmware comes from."""
    source = ("official firmware from micropython.org" if board.chip == "esp8266"
              else f"building with ESP-IDF {micropython_tools.IDF_VERSION}")
    return f"MicroPython {micropython_tools.MICROPYTHON_VERSION} · {source}"


def firmware_line_tone(line: str) -> str:
    """error, warning, dim (ninja's [n/m] steps, whose paths may say "error") or info."""
    if line.startswith("FAILED"):
        return "error"
    if line.startswith("["):
        return "dim"
    folded = line.casefold()
    return "error" if "error" in folded else "warning" if "warning" in folded else "info"


def firmware_result(board, ok) -> tuple[str, str]:
    return (f"{board.name} · {board.id} firmware ready", "ok") if ok else (
        f"{board.name} · {board.id} firmware did not build", "warn")


def _duration(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60}m {seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"


def complete_offer(choice, *, view, cancelled=None) -> bool:
    """Run the requested setup in ``view``; a failure never stops the application."""
    if choice != "install":
        return False
    if micropython_tools.idf_ready():
        return _complete_firmware(view, cancelled)
    view.section(TITLE)
    started = time.monotonic()
    try:
        failed = micropython_tools.install_idf(report=view.detail, cancelled=cancelled, progress=view.progress,
                                               firmware=view.firmware)
    except (InterruptedError, KeyboardInterrupt):
        view.end_progress()
        view.result("ESP-IDF setup cancelled. Install it later from Settings → MicroPython setup.", "warn")
        return False
    except Exception as error:  # pylint: disable=broad-except
        view.end_progress()
        view.result(f"ESP-IDF setup failed: {error}", "warn")
        view.result("Standard Arduino sketches are unaffected. Retry from Settings → MicroPython setup; "
                    f"the full output is in {micropython_tools.tool_store() / 'setup.log'}.", "warn")
        return False
    view.end_progress()
    view.result(f"MicroPython firmware tools are ready ({LABEL}, {_duration(time.monotonic() - started)}).", "ok")
    if failed:
        view.result(f"The {', '.join(failed)} firmware did not build; Settings → MicroPython Firmware builds it again. "
                    f"The full output is in {micropython_tools.tool_store() / 'setup.log'}.", "warn")
    return True


def _complete_firmware(view, cancelled) -> bool:
    """Build the boards ``firmware_pending`` lists in ``view``; the application opens either way."""
    view.section(FIRMWARE_TITLE)
    started = time.monotonic()
    log = micropython_tools.tool_store() / "setup.log"
    try:
        failed = micropython_tools.prepare_firmware(report=view.detail, cancelled=cancelled,
                                                    progress=view.progress, firmware=view.firmware)
    except (InterruptedError, KeyboardInterrupt):
        view.end_progress()
        view.result("Firmware build stopped. The next start continues it, and an upload builds its own board.", "warn")
        return False
    except Exception as error:  # pylint: disable=broad-except
        view.end_progress()
        view.result(f"MicroPython firmware was not prepared: {error}", "warn")
        view.result(f"An upload builds its own board's firmware; the full output is in {log}.", "warn")
        return False
    view.end_progress()
    if failed:
        view.result(f"The {', '.join(failed)} firmware did not build; Settings → MicroPython Firmware builds it again. "
                    f"The full output is in {log}.", "warn")
    else:
        view.result(f"MicroPython firmware is ready ({_duration(time.monotonic() - started)}).", "ok")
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

    def firmware(self, board, index, count, ok):
        if ok is None:
            self.end_progress()
            self._write(f"\n▌ {board.name}  [{board.id}]  {index + 1} of {count} · {firmware_detail(board)}\n")
        else:
            self.result(firmware_result(board, ok)[0])


class WindowSetupView:
    """The Linux Bootstrap window, fed through its launcher pipe."""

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

    def firmware(self, board, index, count, ok):
        if ok is None:
            self._window.firmware(index, count, board.name, board.id, firmware_detail(board))
        else:
            text, tag = firmware_result(board, ok)
            self._window.log(f"  {text}", tag)


__all__ = ["DESCRIPTION", "FIRMWARE_TITLE", "LABEL", "TITLE", "TerminalSetupView", "WindowSetupView", "complete_offer",
           "firmware_description", "firmware_detail", "firmware_line_tone", "firmware_pending", "firmware_result",
           "offer_pending", "progress_row", "status_text"]
