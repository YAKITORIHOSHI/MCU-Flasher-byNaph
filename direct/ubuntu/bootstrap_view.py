"""The native launcher's side of Ubuntu's Bootstrap window (system Python, no Qt).

A desktop launch has no terminal. Every start from an icon opens the same Bootstrap
window as on Windows: it lists the checks and shows setup, repair and source updates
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

import codecs
import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import time

from src.modules.platform_runtime import native_env_name
from src.modules.bootstrap_output import PackageOutput, board_tools_percent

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
        """The first start's question (Standard Arduino, MicroPython or both); None without an answer.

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
        # Unbuffered: a Python child writing to a pipe otherwise holds its output back
        # in 8 KB blocks, and the window shows setup minutes after it happened.
        env = {**env, "PYTHONUNBUFFERED": "1"}
        process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError:
        if log is not None:
            log.close()
        raise
    output = SetupOutput(window)
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    succeeded = False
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
            # Character by character, so PlatformIO's newline-free "Downloading 40%"
            # moves the progress row as it happens instead of when the line ends.
            output.feed(decoder.decode(chunk))
        output.feed(decoder.decode(b"", final=True))
        code = process.wait()
        succeeded = code == 0
        return code
    finally:
        output.finish(succeeded=succeeded)
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
        if log is not None:
            log.close()


def _show_stage(window: BootstrapWindow, line: str) -> bool:
    stage = _STAGE.match(line.strip())
    if not stage:
        return False
    index, count, name = int(stage.group(1)), max(1, int(stage.group(2))), stage.group(3)
    window.section(name)
    window.status(f"{name}…")
    window.set_progress(100.0 * (index - 1) / count)
    return True


def _show_line(window: BootstrapWindow, raw: bytes) -> None:
    line = _ANSI.sub("", raw.decode("utf-8", errors="replace")).rstrip()
    if not line.strip() or _show_stage(window, line):
        return
    window.log(line, classify(line))


# pip and apt write a line per package; the window shows one live row instead, like
# Windows Bootstrap. The run log keeps every line.
_PIP_SATISFIED = re.compile(r"Requirement already satisfied:\s*([^\s<>=!~;\[(]+)")
_PIP_COLLECTING = re.compile(r"Collecting\s+([^\s<>=!~;\[(]+)")
_PIP_WHEEL = re.compile(r"(?:Downloading|Using cached)\s+(\S+?)(?:\.metadata)?\s+\(([^)]+)\)$")
_PIP_BAR = re.compile(r"^[━╸╺─\-\s]*\s([\d.]+)/([\d.]+)\s*([kMG]?B)\b")
_PIP_SUCCESS = re.compile(r"Successfully installed\s+(.+)")
_PIP_QUIET = re.compile(r"(?:Ignoring .+: markers |Installing build dependencies|Getting requirements to build|"
                        r"Preparing metadata|Building wheels? for|Created wheel for|Stored in directory|"
                        r"Attempting uninstall|Found existing installation|Uninstalling |Successfully uninstalled)")
_APT_UNPACK = re.compile(r"Unpacking\s+(\S+)\s+\(")
_APT_STEP = re.compile(r"(?:Selecting previously unselected package|Preparing to unpack|Setting up|"
                       r"Processing triggers for|Get:\d+|Hit:\d+|Ign:\d+|Reading package lists|"
                       r"Building dependency tree|Reading state information|\(?Reading database|"
                       r"\d+ upgraded, \d+ newly installed|Need to get |After this operation|"
                       r"debconf: |dpkg-preconfigure: |Installing \S+ @ .*\.\.\.$|"
                       r"Bootstrap timing: .* started$)")
# apt lists package names on the lines after these headings.
_APT_LIST = re.compile(r"(?:The following (?:additional |NEW )?packages will be (?:installed|upgraded):|"
                       r"(?:Suggested|Recommended) packages:)")
_PACKAGE_MANAGER = re.compile(r"(?:(?:Tool|Platform|Library) Manager:|Downloading\b|Unpacking\b|\d+(?:\.\d+)?%$|"
                              r"Successfully (?:installed|built)\b|Warning\b|Warning!|Error\b|"
                              r"Offline bootstrap failed:|Traceback\b|Preparing builder |Still preparing builder |"
                              r"Preparing Zephyr Git modules|Builder ready:|Package files: |Preloaded package archives: |Board tools: )",
                              re.I)


class SetupOutput(PackageOutput):
    """Linux setup output shown as Windows Bootstrap shows it.

    Stage headings move the overall bar; PlatformIO, pip and apt downloads share one
    live progress row; packages pip already has are counted, not listed."""

    def __init__(self, window: BootstrapWindow):
        super().__init__(self._emit)
        self.window = window
        self.satisfied = 0
        self._apt_list = False
        self._stage = None

    def _emit(self, kind: str, text: str) -> None:
        if kind == "progress":
            update = getattr(self.window, "update_block", None)
            if update is not None:
                update(text)
            self.window.status(text.splitlines()[0].strip())
            share = board_tools_percent(text)
            if share is not None and self._stage:
                self.window.set_progress(100.0 * (int(self._stage[1]) - 1 + share / 100) / max(1, int(self._stage[2])))
        elif kind == "clear":
            clear = getattr(self.window, "clear_block", None)
            if clear is not None:
                clear()
        elif kind == "status":
            self.window.status(text)
        else:
            self.window.log(text, {"dim": "dim", "ok": "ok", "warn": "warn", "fail": "fail"}.get(kind, "normal"))

    def _report_satisfied(self) -> None:
        if self.satisfied:
            count, self.satisfied = self.satisfied, 0
            self.window.log(f"{count} Python package{'s' if count != 1 else ''} already installed", "ok")

    def _record(self, text: str) -> None:
        if match := _PIP_SATISFIED.match(text):
            self.satisfied += 1
            self.window.status(f"Checking Python packages… {match[1]}")
            return
        if stage := _STAGE.match(text):
            self._stage = stage
            self._report_satisfied()
            self._finish_phase()
            self._apt_list = False
            _show_stage(self.window, text)
            return
        if _APT_LIST.match(text):
            self._apt_list = True
            self.window.status(text[:200])
            return
        if _PIP_QUIET.match(text) or _APT_STEP.match(text):
            self._apt_list = False
            self.window.status(text[:200])
            return
        if self._apt_list and re.fullmatch(r"[\w.+:|~ -]+", text):
            self.window.status(f"System packages: {text[:180]}")
            return
        self._apt_list = False
        if match := _PIP_COLLECTING.match(text):
            self._finish_phase()
            self.item = match[1]
            self._progress("Resolving", None)
            return
        if match := _PIP_WHEEL.match(text):
            if text.rstrip(")").split("(")[0].strip().endswith(".metadata"):
                self.window.status(f"Reading {match[1]}")
                return
            self._finish_phase()
            self.item = f"{match[1]} ({match[2]})"
            self._progress("Downloading", None)
            return
        if (match := _PIP_BAR.match(text)) and self.phase:
            done, total = float(match[1]), float(match[2])
            self._progress(self.phase, int(100 * done / total) if total else None)
            return
        if text.startswith("Installing collected packages:"):
            self._finish_phase()
            self.item = "Python packages"
            self._progress("Installing", None)
            return
        if match := _PIP_SUCCESS.match(text):
            self._report_satisfied()
            self._finish_phase()
            count = len(match[1].split())
            self.window.log(f"Installed {count} Python package{'s' if count != 1 else ''}", "ok")
            self.item = "PlatformIO package"
            return
        if match := _APT_UNPACK.match(text):
            self._finish_phase()
            self.item = "system packages"
            self._progress("Installing", None)
            self.window.status(f"Installing {match[1]}")
            return
        if text.startswith("Bootstrap timing:"):
            self.window.log(text, "dim")
            return
        if _PACKAGE_MANAGER.match(text):
            super()._record(text)
            return
        self.window.log(text, classify(text))

    def finish(self, *, succeeded: bool = False) -> None:
        super().finish(succeeded=succeeded)
        self._report_satisfied()
