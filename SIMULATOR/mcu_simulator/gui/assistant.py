"""The AI tab: MCU Flasher's own assistant, working in the open project.

The assistant edits the sketches' files as it does in MCU Flasher. For everything else it runs ``sim`` (assistant/sim.py),
which leaves a request in the project's hidden folder. This window does it (gui/assistant_commands.py) and writes the answer."""

import json
import os
import shlex
import shutil
import site
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QLabel, QStackedLayout, QVBoxLayout, QWidget

from gui import theme
from gui.assistant_commands import Commands, Refused
from main.core.file_utils import (_is_mcu_generated_instruction_file, _redirected_skill_path, _write_sketch_skills,
                                  hide_generated_directory, write_generated_text)
from main.core.simulator_link import ASSISTANT_FOLDER, ROOT
from sim.host import WINDOWS

HAND_FIRST = 15  # seconds that a command waits for a person who moves something
SOURCE = Path(__file__).resolve().parents[1] / "assistant"
SIM = f"{ASSISTANT_FOLDER}/sim.cmd" if WINDOWS else f"sh {ASSISTANT_FOLDER}/sim"  # how the assistant's shell runs it


def unavailable() -> str:
    """Why MCU Flasher's assistant cannot run here, or nothing. On Windows this also finds its packages."""
    if not WINDOWS:
        return ""
    if not (ROOT / "src" / "_python" / "pythonw.exe").is_file():
        return "The assistants come with MCU Flasher. Open MCU Flasher once on this computer, then come back here."
    try:
        import win32gui  # noqa: F401
    except ImportError:
        for folder in (ROOT / "env", ROOT / "src" / "_python"):
            site.addsitedir(str(folder / "Lib" / "site-packages"))
        try:
            import win32gui  # noqa: F401
        except ImportError as exc:
            return f"MCU Flasher's assistant is not complete here ({exc}). Open MCU Flasher, which repairs it."
    return ""


def prepare(root: Path) -> Path:
    """Put the ``sim`` program and the assistant's instructions in a project."""
    folder = root / ASSISTANT_FOLDER
    if _redirected_skill_path(folder):
        raise OSError(f"{folder} is a link to another place.")
    for name in ("inbox", "outbox", "screenshots"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    hide_generated_directory(folder)
    for left in (*(folder / "inbox").iterdir(), *(folder / "outbox").iterdir()):
        left.unlink(missing_ok=True)  # from an assistant that ran before
    shutil.copyfile(SOURCE / "sim.py", folder / "sim.py")
    python = Path(sys.executable)
    if WINDOWS:
        python = python.with_name("python.exe")  # pythonw.exe prints nothing
        line = '@"{}" -I "%~dp0sim.py" %*\r\n'.format(str(python).replace("%", "%%"))
        (folder / "sim.cmd").write_bytes(line.encode("oem", "replace"))
    else:
        (folder / "sim").write_text(f'#!/bin/sh\nexec {shlex.quote(str(python))} -I "$(dirname "$0")/sim.py" "$@"\n', "utf-8")
    texts = {path.parent.name: path.read_text(encoding="utf-8").replace("{sim}", SIM)
             for path in sorted((SOURCE / "skills").glob("*/SKILL.md"))}
    for place in (".agents", ".claude"):
        _write_sketch_skills(root / place / "skills", texts)
        if not _redirected_skill_path(root / place):
            hide_generated_directory(root / place)
    notes = root / "AGENTS.md"
    if not notes.exists() or _is_mcu_generated_instruction_file(notes):
        write_generated_text(notes, (SOURCE / "AGENTS.md").read_text(encoding="utf-8").replace("{sim}", SIM))
    return folder


class Channel(QObject):
    """Takes the requests from a project's folder and answers them, one step at a time beside the window's own work."""

    _asked = Signal(str, list)

    def __init__(self, window, root: Path):
        super().__init__(window)
        self.root, self._folder = root, prepare(root)
        self._window = window
        self._commands = Commands(window, self._folder)
        self._jobs = []  # [name, words, steps, when it came]
        self.busy = False
        self.answered = 0.0  # when the last command was done
        self._held = None  # since when a person holds something with the mouse
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._work)
        self._asked.connect(self._accept)
        self._closed = threading.Event()
        self._listener = threading.Thread(target=self._listen, name="sim-assistant", daemon=True)
        self._listener.start()

    def _listen(self) -> None:
        """Off the window's thread, because a network folder can take long to answer."""
        inbox = self._folder / "inbox"
        while not self._closed.wait(.1):
            try:
                names = sorted(name for name in os.listdir(inbox) if name.endswith(".json"))
            except OSError:
                continue
            for name in names:
                try:
                    text = (inbox / name).read_bytes()[:200_000]
                    (inbox / name).unlink()
                    words = json.loads(text)
                except (OSError, ValueError):
                    continue
                if not isinstance(words, list) or not all(isinstance(word, str) for word in words):
                    words = []
                try:
                    self._asked.emit(name, words)
                except RuntimeError:
                    return  # the window closed meanwhile

    def _accept(self, name, words) -> None:
        if not self._closed.is_set():
            self._jobs.append([name, words, None, time.monotonic()])
            self._timer.start()
            self._work()

    def _work(self) -> None:
        if self.busy:
            return  # a command opened a question in the window, which the person answers first
        if self._hand_moves():
            return
        self.busy = True
        try:
            for job in tuple(self._jobs):
                if job in self._jobs:
                    self._advance(job)
        finally:
            self.busy = False
        if not self._jobs:
            self._held = None
            self._timer.stop()

    def _hand_moves(self) -> bool:
        """Whether a person moves a part, a wire or the map now. A command in between would make that jerk, or end it."""
        if QApplication.mouseButtons() == Qt.MouseButton.NoButton:
            self._held = None
            return False
        if self._held is None:
            self._held = time.monotonic()
        return time.monotonic() - self._held < HAND_FIRST

    def _advance(self, job) -> None:
        name, words, steps, came = job
        try:
            if steps is None:
                if QApplication.activeModalWidget() is not None:
                    if time.monotonic() - came > 20:
                        raise Refused("A window with a question is open in MCU Simulator. Ask the person to answer it.")
                    return
                # The files and the window agree before anything reads or runs the code.
                self._window._check_folder()
                self._window._save_sketches(tuple(self._window._programs))
                result = self._commands.run(words)
                if not hasattr(result, "send"):
                    self._answer(job, True, result)
                    return
                job[2] = steps = result
            next(steps)
        except StopIteration as end:
            self._answer(job, True, end.value)
        except Refused as why:
            self._answer(job, False, str(why))
        except Exception as exc:  # noqa: BLE001  An assistant's mistake must not stop the window.
            self._answer(job, False, f"MCU Simulator could not do that ({type(exc).__name__}: {exc}).")

    def _answer(self, job, ok, text) -> None:
        if job in self._jobs:
            self._jobs.remove(job)
        self.answered = time.monotonic()
        path = self._folder / "outbox" / job[0]
        try:
            path.with_suffix(".tmp").write_text(json.dumps({"ok": ok, "text": text}), encoding="utf-8")
            path.with_suffix(".tmp").replace(path)
        except OSError:
            pass  # the folder is gone, and the one who asked with it

    def close(self) -> None:
        self._closed.set()
        self._listener.join(2)
        self._timer.stop()
        for job in tuple(self._jobs):
            if job[2] is not None:
                job[2].close()
            self._answer(job, False, "MCU Simulator closed this project.")


class AssistantPage(QWidget):
    """MCU Flasher's assistant panel, or what is needed before it can start."""

    def __init__(self, window):
        super().__init__()
        theme.no_background(self)
        self._window, self._panel, self._channel, self._restart = window, None, None, False
        self._pages = QStackedLayout(self)
        note = QWidget(self)
        theme.no_background(note)
        layout = QVBoxLayout(note)
        layout.setSpacing(12)
        layout.addStretch(2)
        self._message = QLabel(note)
        self._message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._message.setWordWrap(True)
        self._message.setProperty("simRole", "muted")
        layout.addWidget(self._message)
        layout.addStretch(3)
        self._pages.addWidget(note)

    @property
    def sketch_dir_path(self) -> str:
        """Where MCU Flasher's panel starts the assistant."""
        folder = self._window._folder
        return str(folder.root) if folder is not None else ""

    @property
    def working(self) -> bool:
        """Whether a command of the assistant is running."""
        return self._channel is not None and bool(self._channel._jobs)

    @property
    def busy_lately(self) -> bool:
        """The same, or whether one just ended, so that the next is probably on its way."""
        return self.working or self._channel is not None and time.monotonic() - self._channel.answered < 2

    def _say(self, text) -> None:
        self._message.setText(text)
        self._pages.setCurrentIndex(0)

    def follow(self) -> None:
        """Work in the project that is open now."""
        folder = self._window._folder
        if self._channel is not None and (folder is None or self._channel.root != folder.root):
            self.leave()
        if not self.isVisible():
            return
        if not self._window._project_open:
            self._say("No project open")
            return
        if problem := unavailable():
            self._say(problem)
            return
        try:
            if folder is None:
                if not self._window._keep_in_ghost_folder():  # it comes back here with the folder
                    self._window._drop_ghost_folder()
                    self._say("The assistant could not be prepared.")
                return
            if self._channel is None:
                self._channel = Channel(self._window, folder.root)
            if self._panel is None:
                self._panel = self._make_panel()
        except OSError as exc:
            self._say(f"The assistant could not be prepared. {exc}")
            return
        self._pages.setCurrentWidget(self._panel)
        restart, self._restart = self._restart, False
        self._panel.resume_project(str(folder.root), restart)

    def _make_panel(self):
        if WINDOWS:
            from main.qt.ai_panel import AIPanel
        else:
            from main.qt.posix_ai_panel import PosixAIPanel as AIPanel
        panel = AIPanel(self, self)
        self._pages.addWidget(panel)
        return panel

    def leave(self, *, wait=False) -> None:
        """End the assistant's session in the project. ``follow`` starts it again."""
        if self._panel is not None:
            restart, ending = self._panel.retire_for_project_change()
            self._restart = self._restart or restart
            if wait:
                from main.platforms.session_retirement import wait_for_sessions
                try:
                    wait_for_sessions(ending)
                except Exception:  # noqa: BLE001  The rename then says that the folder is in use.
                    pass
        if self._channel is not None:
            self._channel.close()
            self._channel.deleteLater()
            self._channel = None

    def apply_theme(self, mode) -> None:
        if self._panel is not None:
            self._panel.apply_theme(mode)

    def release_input(self) -> None:
        """The workspace is about to be hidden. The assistant works on without the keyboard."""
        if hasattr(self._panel, "release_input"):
            self._panel.release_input()

    def shut_down(self) -> None:
        if self._channel is not None:
            self._channel.close()
            self._channel = None
        if self._panel is not None:
            self._panel.shutdown()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self, self.follow)

    def event(self, event) -> bool:
        # Ctrl+R, Ctrl+O and the like belong to the assistant while it has the keyboard.
        if event.type() == QEvent.Type.ShortcutOverride and self._panel is not None and self._panel.isVisible():
            event.accept()
            return True
        return super().event(event)
