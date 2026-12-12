"""The native launcher's side of Ubuntu's Bootstrap window (system Python, no Qt).

A desktop launch has no terminal. Whenever the private runtime's Qt is usable,
setup, repair and source updates appear in the same Bootstrap window as on Windows
(``direct/ubuntu/bootstrap_window.py``). The launcher keeps doing the work and sends
the window one JSON event per line. A reply pipe carries the ESP-IDF choice.

The window outlives the launcher's restart after an update: ``hand_over`` leaves
its pipe open across ``exec`` and names it in ``MCU_FLASHER_BOOTSTRAP_WINDOW``, and
the restarted launcher ``adopt``s it. One window therefore covers the download, a
repair the new source needs and opening the workspace. A first run, before the
private runtime has Qt, installs only the window's Qt first (``launch.open_first_run_window``),
so it gets this window too; a terminal is only the fallback when that fails.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import time

from src.modules.platform_runtime import native_env_name

ENVIRONMENT_KEY = "MCU_FLASHER_BOOTSTRAP_WINDOW"
# Set only for a window Lite asked for. An environment flag, not an argument: an
# older installed window script ignores it instead of refusing to start.
LITE_ENVIRONMENT_KEY = "MCU_FLASHER_BOOTSTRAP_LITE"
REPLY_ENVIRONMENT_KEY = "MCU_FLASHER_BOOTSTRAP_REPLY"
REPLIES = {"shown": b"s", "install": b"i", "later": b"l", "cancel": b"c",
           "arduino": b"a", "micropython": b"m", "both": b"b"}
# A window gone within this time never appeared (no display, a broken Qt): that is
# not a person closing it, so an update carries on.
STARTUP_FAILURE_SECONDS = 3.0
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
# setup.py uses ASCII rules when its output encoding cannot print box drawing.
_STAGE = re.compile(r"^(?:──|--) \[(\d+)/(\d+)\] (.+?) (?:──|--)$")


def _has_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def qt_runtime_present(root: Path) -> bool:
    """Whether the private runtime holds PySide6, without importing it here."""
    runtime = root / native_env_name()
    python = runtime / "bin/python"
    if not python.is_file() or not os.access(python, os.X_OK):
        return False
    return any((runtime / "lib").glob("python3*/site-packages/PySide6/QtWidgets.*so"))


class BootstrapWindow:
    def __init__(self, stream, pid: int, *, process: subprocess.Popen | None = None,
                 reply=None, adopted: bool = False):
        self._stream = stream
        self._reply = reply
        self._pid = pid
        self._process = process
        self._started = time.monotonic() - (STARTUP_FAILURE_SECONDS if adopted else 0.0)
        self._finished = False
        self._exited = False
        self._closed_stream = False
        self._idf_cancelled = False

    @classmethod
    def open(cls, root: Path, *, env: dict[str, str], subtitle: str, lite: bool = False):
        """Start the window for a desktop launch, or return None to use another view.

        A window opened for Lite wears Lite's paper look; it works the same either way."""
        if not _has_display() or not qt_runtime_present(root):
            return None
        script = root / "direct/ubuntu/bootstrap_window.py"
        if not script.is_file():
            return None
        try:
            folder = root / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            # Only the window's own diagnostics: setup output has its own run log.
            errors = open(folder / "ubuntu-bootstrap-window.log", "wb")
        except OSError:
            errors = subprocess.DEVNULL
        environment = dict(env)
        environment.pop(ENVIRONMENT_KEY, None)
        environment.pop(REPLY_ENVIRONMENT_KEY, None)
        environment.pop(LITE_ENVIRONMENT_KEY, None)
        if lite:
            environment[LITE_ENVIRONMENT_KEY] = "1"
        try:
            process = subprocess.Popen(
                [str(root / native_env_name() / "bin/python"), "-B", str(script), "--subtitle", subtitle],
                cwd=root, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=errors, text=True, encoding="utf-8", errors="replace", start_new_session=True,
            )
        except OSError:
            return None
        finally:
            if errors is not subprocess.DEVNULL:
                errors.close()
        return cls(process.stdin, process.pid, process=process, reply=process.stdout)

    @classmethod
    def adopt(cls, env: dict[str, str] | None = None):
        """Take over the window a launcher handed over before restarting, if any."""
        value = os.environ.pop(ENVIRONMENT_KEY, None)
        reply_value = os.environ.pop(REPLY_ENVIRONMENT_KEY, None)
        if env is not None:
            env.pop(ENVIRONMENT_KEY, None)
            env.pop(REPLY_ENVIRONMENT_KEY, None)
        match = re.fullmatch(r"(\d{1,6}):(\d{1,9})", value or "")
        if match is None:
            return None
        descriptor, pid = int(match.group(1)), int(match.group(2))
        if descriptor <= 2:
            return None
        try:
            os.fstat(descriptor)
            os.set_inheritable(descriptor, False)
            stream = os.fdopen(descriptor, "w", encoding="utf-8", errors="replace")
        except OSError:
            return None
        reply = None
        if re.fullmatch(r"\d{1,6}", reply_value or ""):
            reply_descriptor = int(reply_value)
            if reply_descriptor > 2 and reply_descriptor != descriptor:
                try:
                    os.set_inheritable(reply_descriptor, False)
                    reply = os.fdopen(reply_descriptor, "rb", buffering=0)
                except OSError:
                    pass
        window = cls(stream, pid, reply=reply, adopted=True)
        if window.alive():
            return window
        window.finish()
        return None

    def hand_over(self, env: dict[str, str]) -> bool:
        """Keep this window open across exec; the restarted launcher adopts it."""
        if self._finished or not self.alive():
            return False
        try:
            self._stream.flush()
            descriptor = self._stream.fileno()
            os.set_inheritable(descriptor, True)
        except (OSError, ValueError):
            return False
        env[ENVIRONMENT_KEY] = f"{descriptor}:{self._pid}"
        if self._reply is not None:
            try:
                reply_descriptor = self._reply.fileno()
                os.set_inheritable(reply_descriptor, True)
                env[REPLY_ENVIRONMENT_KEY] = str(reply_descriptor)
            except (OSError, ValueError):
                pass
        return True

    def take_back(self, env: dict[str, str]) -> None:
        """An exec that failed leaves the window with this launcher."""
        env.pop(ENVIRONMENT_KEY, None)
        env.pop(REPLY_ENVIRONMENT_KEY, None)
        for stream in (self._stream, self._reply):
            if stream is not None:
                try:
                    os.set_inheritable(stream.fileno(), False)
                except (OSError, ValueError):
                    pass

    def alive(self) -> bool:
        if self._exited:
            return False
        if self._process is not None:
            if self._process.poll() is None:
                return True
        else:
            try:
                pid, _status = os.waitpid(self._pid, os.WNOHANG)
                if pid == 0:
                    return True
            except ChildProcessError:
                try:
                    os.kill(self._pid, 0)
                    return True
                except OSError:
                    pass
        self._exited = True
        return False

    def _send(self, event: str, *args) -> bool:
        if self._finished or self._closed_stream or not self.alive():
            return False
        try:
            self._stream.write(json.dumps({"event": event, "args": list(args)}, ensure_ascii=False) + "\n")
            self._stream.flush()
        except (OSError, ValueError):
            # The window is only a view; setup never depends on it.
            self._closed_stream = True
            return False
        return True

    def _read_reply(self, timeout):
        if self._reply is None:
            return ""
        try:
            descriptor = self._reply.fileno()
            if not select.select([descriptor], [], [], timeout)[0]:
                return None
            reply = os.read(descriptor, 1)
        except (OSError, ValueError):
            return ""
        return next((action for action, code in REPLIES.items() if reply == code), "")

    def ask_micropython(self, description, *, install_requested=False, firmware=False):
        if self._reply is None:
            # A source update may have retained a view from an older launcher.
            self.log("Optional ESP-IDF setup is available in Settings.")
            return None
        args = (description, "firmware") if firmware else (description, True) if install_requested else (description,)
        if self._send("micropython_offer", *args) and self._read_reply(15) == "shown":
            while self.alive():
                choice = self._read_reply(.2)
                if choice in ("install", "later"):
                    return choice
                if choice == "":
                    break
        return None

    def ask_purpose(self):
        """The first start's question (Arduino C++, MicroPython or both); None without an answer.

        An older window, adopted after an update, ignores the event and is not waited on."""
        if self._reply is None:
            return None
        if self._send("purpose_offer") and self._read_reply(15) == "shown":
            while self.alive():
                choice = self._read_reply(.2)
                if choice in ("arduino", "micropython", "both"):
                    return choice
                if choice == "":
                    break
        return None

    def micropython_cancelled(self):
        if not self._idf_cancelled:
            self._idf_cancelled = not self.alive() or self._read_reply(0) in ("cancel", "")
        return self._idf_cancelled

    def end_micropython_offer(self):
        self._send("micropython_offer_done")

    def log(self, text: str, tag: str = "normal") -> None:
        self._send("log", str(text)[:8192], tag)

    def section(self, text: str) -> None:
        self._send("log", str(text)[:8192], "section")

    def status(self, text: str) -> None:
        self._send("status", str(text)[:8192])

    def set_progress(self, percent: float) -> None:
        self._send("progress", max(0.0, min(100.0, float(percent))))

    def update_block(self, text: str) -> None:
        """Replace the window's live progress row, as package downloads do."""
        self._send("update_block", "pio", str(text)[:65536])

    def clear_block(self) -> None:
        self._send("clear_block")

    def firmware(self, index: int, count: int, name: str, board_id: str, detail: str) -> None:
        """Start one MicroPython board's header; the window then shows only that board's output."""
        self._send("firmware", int(index), int(count), str(name)[:200], str(board_id)[:200], str(detail)[:400])

    def subtitle(self, text: str) -> None:
        self._send("subtitle", str(text))

    def cancellable(self, value: bool) -> None:
        self._send("cancellable", bool(value))

    # The app_update report/progress interface, shared with the zenity window.
    def message(self, text: str) -> None:
        self.log(text)
        self.status(text)

    def update(self, progress) -> None:
        self.status(progress.describe())
        if progress.percent is not None:
            self.set_progress(progress.percent)

    def cancelled(self) -> bool:
        return (not self._finished and not self.alive()
                and time.monotonic() - self._started >= STARTUP_FAILURE_SECONDS)

    def finish(self, ok: bool = True, text: str = "") -> None:
        """Success closes the window by itself; a failure stays on screen until closed."""
        if self._finished:
            return
        self._send("finish", bool(ok), str(text))
        self._finished = True
        for stream in (self._stream, self._reply):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
        self._closed_stream = True


def classify(line: str) -> str:
    lowered = line.casefold()
    if "bootstrap failed" in lowered or lowered.startswith(("error:", "error ")):
        return "fail"
    if lowered.startswith(("warning:", "warning ")):
        return "warn"
    if "runtime ready" in lowered or "available in all apps" in lowered:
        return "ok"
    return "normal"


def run_logged(command: list[str], *, cwd: Path, env: dict[str, str], window: BootstrapWindow,
               log_path: Path | None = None) -> int:
    """Run a setup child with its output in the window, a run log and this stdout.

    stdin is not a terminal, so administrator prompts use the desktop's own
    authentication dialog (pkexec) instead of a password typed into a terminal.
    """
    log = None
    if log_path is not None:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log = log_path.open("ab")
            window.log(f"Detailed run log: {log_path}", "dim")
        except OSError:
            log = None
    try:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError:
        if log is not None:
            log.close()
        raise
    pending = b""
    try:
        while True:
            chunk = process.stdout.read1(65536) if hasattr(process.stdout, "read1") else process.stdout.read(65536)
            if not chunk:
                break
            if log is not None:
                log.write(chunk)
                log.flush()
            try:
                sys.stdout.buffer.write(chunk)
                sys.stdout.flush()
            except (AttributeError, OSError, ValueError):
                pass
            pending += chunk
            *lines, pending = re.split(rb"\r\n|\r|\n", pending)
            for raw in lines:
                _show_line(window, raw)
        if pending:
            _show_line(window, pending)
        return process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
        if log is not None:
            log.close()


def _show_line(window: BootstrapWindow, raw: bytes) -> None:
    line = _ANSI.sub("", raw.decode("utf-8", errors="replace")).rstrip()
    if not line.strip():
        return
    stage = _STAGE.match(line.strip())
    if stage:
        index, count, name = int(stage.group(1)), max(1, int(stage.group(2))), stage.group(3)
        window.section(name)
        window.status(f"{name}…")
        window.set_progress(100.0 * (index - 1) / count)
        return
    window.log(line, classify(line))
