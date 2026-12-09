"""Bounded passive prompt observation and identity-checked POSIX PTY teardown."""
from collections import deque
import threading
import time


class PromptObserver:
    """Observe input on a worker without delaying or changing native PTY bytes."""
    def __init__(self, project, *, active=None, source="cli", agent=None, slot=None):
        from src.modules.ai_prompt_context import PromptInputTracker
        self._tracker = PromptInputTracker(project, source=source, agent=agent, slot=slot)
        self._output_noted = 0.0
        self._active = active
        self._known_active = False
        self._condition = threading.Condition()
        self._pending = deque()
        self._bytes = 0
        self._closed = False
        self._worker = None
        self._reset = False

    def feed(self, data, pid):
        with self._condition:
            if self._closed:
                return
            size = len(data.encode("utf-8"))
            if self._bytes + size > 1024 * 1024:
                self._pending.clear()
                self._bytes = 0
                self._reset = True  # Drop observation only, never terminal input.
                return
            self._pending.append((data, pid, size))
            self._bytes += size
            self._start_worker()
            self._condition.notify()

    def _start_worker(self):
        if self._worker is None:
            worker = threading.Thread(target=self._run, name="MCU_PtyPromptContext", daemon=True)
            worker.start()
            self._worker = worker

    def saw_output(self):
        """The terminal printed; its agent's working file is refreshed on the worker, not here."""
        now = time.monotonic()
        if now - self._output_noted < 2:
            return
        self._output_noted = now
        with self._condition:
            if not self._closed:
                self._pending.append((None, 0, 0))
                self._start_worker()
                self._condition.notify()

    def _run(self):
        from src.modules.ai_prompt_context import assistant_process
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._closed or self._pending)
                if self._closed:
                    self._tracker.finish()
                    return
                data, pid, size = self._pending.popleft()
                self._bytes -= size
                if self._reset:
                    self._tracker.reset()
                    self._reset = False
            if data is None:
                self._tracker.saw_output()
                continue
            try:
                active = self._active
                if active is None:
                    if "\r" in data or "\n" in data:
                        # A terminal names the agent it runs by its executable; each
                        # run of an agent is a session of its own.
                        self._tracker.follow(*assistant_process(pid))
                        self._known_active = self._tracker.agent is not None
                    active = self._known_active
                if not self._closed:
                    self._tracker.feed(data, active=active)
            except Exception:
                pass  # Context failure must never consume or replay a command.

    def close(self):
        with self._condition:
            self._closed = True
            self._pending.clear()
            self._bytes = 0
            self._condition.notify_all()
            return self._worker


def close_pty_tree(process):
    """Close an owned PTY and its checked descendants, outside the GUI thread."""
    import psutil

    children = []
    try:
        # A live owned PTY handle has not reaped its original child yet, so
        # that child's PID cannot be reused while identities are captured.
        if process.isalive():
            try:
                children = psutil.Process(process.pid).children(recursive=True)
            except psutil.NoSuchProcess:
                pass
    finally:
        try:
            process.close(force=True)
        except (OSError, EOFError):
            if process.isalive():
                raise
    # Verify tools captured before HUP, including ones reparented as their
    # immediate parent exited on macOS.
    for child in reversed(children):
        try:
            if child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                child.kill()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(children, timeout=.4)
    for child in alive:
        try:
            if child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                raise TimeoutError("A terminal tool is still running.")
        except psutil.NoSuchProcess:
            pass
    if process.isalive():
        raise TimeoutError("The terminal supervisor is still running.")
