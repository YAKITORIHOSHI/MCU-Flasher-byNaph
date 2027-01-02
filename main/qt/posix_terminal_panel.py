"""Native Linux PTY terminal rendered by the existing offline xterm assets."""
from __future__ import annotations

import codecs
import json
import os
import shutil
import sys
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QSocketNotifier, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QClipboard, QColor, QDesktopServices
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QPushButton, QLabel, QStackedWidget

from main.core.log_colors import glass_terminal_colors
from main.core.terminal_frames import terminal_environment
from main.core.theme import get_palette
from main.qt.glass import PageBackdrop, page_surface
from main.qt.icons import ClosableTerminalTabs, terminal_tab_rules
from main.qt.responsive import show_whole_page
from main.platforms.ubuntu_pty import PromptObserver, close_pty_tree
from main.platforms.session_retirement import pending_retirements, start_session_worker
from src.modules.runtime_resources import performance_profile

ROOT = Path(__file__).resolve().parents[2]


_CLIPBOARD_LIMIT = 4 * 1024 * 1024
# Like kitty's input delay: the rest of a redraw follows within milliseconds, and one write paints it whole.
_GATHER_MS = 3


def _web_link(url) -> str:
    """Only complete http(s) URLs leave the terminal; nothing else is opened."""
    url = str(url or "").strip()
    if not 8 <= len(url) <= 8192 or any(ord(ch) < 32 for ch in url):
        return ""
    parsed = QUrl(url, QUrl.ParsingMode.StrictMode)
    if not parsed.isValid() or parsed.scheme().lower() not in ("http", "https") or not parsed.host():
        return ""
    return parsed.toString()


class TerminalInteractionBridge(QObject):
    """Clipboard and desktop links for the POSIX xterm views."""

    @Slot(str)
    def openLink(self, url):
        link = _web_link(url)
        if link:
            QDesktopServices.openUrl(QUrl(link))

    @staticmethod
    def _clipboard():
        from PySide6.QtWidgets import QApplication
        return QApplication.clipboard()

    @Slot(str)
    def copyText(self, text):
        if text and len(text) <= _CLIPBOARD_LIMIT:
            self._clipboard().setText(text)

    @Slot(str)
    def setPrimarySelection(self, text):
        clipboard = self._clipboard()
        if text and len(text) <= _CLIPBOARD_LIMIT and clipboard.supportsSelection():
            clipboard.setText(text, QClipboard.Mode.Selection)

    @Slot(result=str)
    def primarySelection(self):
        clipboard = self._clipboard()
        mode = QClipboard.Mode.Selection if clipboard.supportsSelection() else QClipboard.Mode.Clipboard
        text = clipboard.text(mode)
        return text if len(text) <= _CLIPBOARD_LIMIT else ""


class PtySession(TerminalInteractionBridge):
    output = Signal(str)
    ended = Signal(str)
    # The shell (or its program) ended after a successful start.
    exited = Signal()
    zoomed = Signal(int)

    def __init__(self, cwd, argv, parent=None):
        super().__init__(parent)
        self.cwd, self.argv = cwd, argv
        self.process = None
        self.finished_cleanly = False
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._performance = performance_profile()
        self._pending_chars = 0
        self._input_chunks = deque()
        self._input_offset = 0
        self._input_bytes = 0
        self._input_overflow_notified = False
        self._dimensions = (24, 80)
        self.timer = QTimer(self)
        self.timer.setInterval(self._performance.terminal_interval_ms)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._drain)
        self._read_notifier = None
        self._write_notifier = None
        self._notifier_fd = None
        self._notifier_connections = []
        self._fallback_polling = False
        self._draining = False
        self._closed = False
        self._retirement = None
        self._prompt_observer = None
        self.assistant_active = None
        self.prompt_source = "cli"
        self.prompt_agent = None        # The assistant pane names its agent; a terminal finds it.
        self.extra_environment = {}
        from src.modules.ai_prompt_context import new_slot
        self.ai_slot = new_slot()       # Its agent and that agent's subagents count as one AI.

    @Slot(result=bool)
    def start(self):
        if self.process or self._closed:
            return False
        try:
            # Native descriptor modules are needed only for an explicit PTY
            # start; keep mocked Qt lifecycle checks importable on either host.
            from main.platforms.ubuntu_pty_process import NativePtyProcess
            env = os.environ.copy()
            env.pop("PYTHONHOME", None)
            env.pop("PYTHONPATH", None)
            env.pop("MCU_FLASHER_OFFLINE_RUNTIME", None)
            env.pop("MCU_FLASHER_WORKSPACE_RUNTIME", None)
            env.pop("PIP_NO_INDEX", None)
            if "NO_COLOR" in env:
                env.pop("FORCE_COLOR", None)
            terminal_environment(env, sketch=self.cwd)
            from src.modules.ai_prompt_context import SLOT_VARIABLE
            env[SLOT_VARIABLE] = self.ai_slot
            for key, value in self.extra_environment.items():
                if value is None:
                    env.pop(key, None)      # The session must not inherit this one.
                else:
                    env[key] = value
            # The private supervisor adopts detached tool descendants when a
            # shell or assistant exits, so they cannot outlive this session.
            supervisor = ROOT / "main/platforms/ubuntu_pty_supervisor.py"
            if not supervisor.is_file():
                raise OSError("The Ubuntu terminal supervisor is missing")
            from src.modules.opencode_repair import forget_dead_server
            forget_dead_server()  # An `opencode` typed here would wait for it.
            command = [sys.executable, "-I", "-B", str(supervisor), "--", *self.argv]
            self.process = NativePtyProcess.spawn(command, cwd=self.cwd, env=env, dimensions=self._dimensions)
            # A full PTY input buffer must never block Qt during a large paste.
            # Partial writes are retained until Qt reports writable readiness.
            os.set_blocking(self.process.fd, False)
            self._install_notifiers()
            return True
        except (ImportError, OSError) as exc:
            # A failure after spawn still owns a live handle/descriptor.
            self.close()
            self.ended.emit(f"Terminal could not start: {exc}. Run the Ubuntu setup command to repair dependencies.")
            return False

    def _install_notifiers(self):
        try:
            self._notifier_fd = self.process.fd
            self._read_notifier = QSocketNotifier(self._notifier_fd, QSocketNotifier.Type.Read, self)
            self._read_notifier.setEnabled(False)
            self._write_notifier = QSocketNotifier(self._notifier_fd, QSocketNotifier.Type.Write, self)
            self._write_notifier.setEnabled(False)
            self._notifier_connections.append(self._read_notifier.activated.connect(self._read_ready))
            self._notifier_connections.append(self._write_notifier.activated.connect(self._write_ready))
            self._sync_notifiers()
        except (OSError, RuntimeError, TypeError) as exc:
            self._remove_notifiers()
            self._fallback_polling = True
            self.timer.setSingleShot(False)
            self._send_output(f"\r\nTerminal readiness is unavailable; using polling fallback: {exc}\r\n")
            if not self._closed:
                self.timer.start()

    def _remove_notifiers(self):
        self._notifier_fd = None
        self._pause_notifiers()
        for connection in self._notifier_connections:
            QObject.disconnect(connection)
        self._notifier_connections.clear()
        for name in ("_read_notifier", "_write_notifier"):
            notifier = getattr(self, name)
            setattr(self, name, None)
            if notifier is not None:
                notifier.deleteLater()

    def _pause_notifiers(self):
        for notifier in (self._read_notifier, self._write_notifier):
            if notifier is not None:
                notifier.setEnabled(False)

    def _sync_notifiers(self):
        if self._closed or self.process is None or self._fallback_polling:
            return
        ready = not self._draining and not self.timer.isActive()
        if self._read_notifier is not None:
            self._read_notifier.setEnabled(ready and self._pending_chars < 128_000)
        if self._write_notifier is not None:
            self._write_notifier.setEnabled(ready and bool(self._input_chunks))

    def _schedule_frame(self, milliseconds=None):
        if self._read_notifier is not None and not self._closed:
            self._pause_notifiers()
            self.timer.start(self._performance.terminal_interval_ms if milliseconds is None else milliseconds)

    def _read_ready(self, *_):
        if (self.process is not None and not self._closed and not self._draining
                and not self.timer.isActive() and self.process.fd == self._notifier_fd
                and self._read_notifier is not None and self._read_notifier.isEnabled()):
            self._schedule_frame(_GATHER_MS)

    def _write_ready(self, *_):
        if (self.process is not None and not self._closed and not self._draining
                and not self.timer.isActive() and self.process.fd == self._notifier_fd
                and self._write_notifier is not None and self._write_notifier.isEnabled()):
            self._drain()

    @Slot(str)
    def write(self, data):
        if self.process and not self._closed:
            encoded = data.encode("utf-8")
            if self._input_bytes + len(encoded) > 4 * 1024 * 1024:
                if not self._input_overflow_notified:
                    self._input_overflow_notified = True
                    self._send_output("\r\nTerminal input is busy; this input was not sent. Wait for the command to read its input before pasting again.\r\n")
                return
            if not encoded:
                return
            self._input_chunks.append(encoded)
            self._input_bytes += len(encoded)
            try:
                if self._prompt_observer is None:
                    self._prompt_observer = PromptObserver(self.cwd, active=self.assistant_active,
                                                           source=self.prompt_source, agent=self.prompt_agent,
                                                           slot=self.ai_slot)
                self._prompt_observer.feed(data, self.process.pid)
            except Exception:
                pass
            self._flush_input()

    def _flush_input(self):
        if not self.process or self._closed:
            return False
        wrote = False
        self._pause_notifiers()
        try:
            for _ in range(4 if self._performance.constrained else 8):
                if not self._input_chunks:
                    break
                chunk = self._input_chunks[0]
                written = os.write(self.process.fd, chunk[self._input_offset:self._input_offset + 4096])
                if written <= 0:
                    break
                wrote = True
                self._input_bytes -= written
                self._input_offset += written
                if self._input_offset == len(chunk):
                    self._input_chunks.popleft()
                    self._input_offset = 0
        except (BlockingIOError, InterruptedError):
            # Keep the exact remaining bytes until writable readiness returns.
            pass
        except OSError as exc:
            self._finish(str(exc))
        if self._input_bytes < 2 * 1024 * 1024:
            self._input_overflow_notified = False
        if not self._draining:
            if wrote and self._input_chunks:
                self._schedule_frame()
            self._sync_notifiers()
        return wrote

    @Slot(int, int)
    def resize(self, rows, columns):
        dimensions = (max(2, min(rows, 500)), max(10, min(columns, 1000)))
        if self._dimensions == dimensions:
            return
        self._dimensions = dimensions
        if self.process and not self._closed:
            try:
                self.process.setwinsize(*dimensions)
            except OSError:
                self._finish("Terminal session ended.")

    @Slot(int)
    def zoom(self, step):
        self.zoomed.emit(step)

    @Slot(int)
    def consumed(self, chars):
        self._pending_chars = max(0, self._pending_chars - max(0, chars))
        self._sync_notifiers()

    def _send_output(self, text):
        if text:
            self._pending_chars += len(text.encode("utf-16-le")) // 2
            self._sync_notifiers()
            self.output.emit(text)

    def _drain(self):
        if not self.process or self._closed:
            return
        self._draining = True
        self._pause_notifiers()
        full = False
        chunks = []
        try:
            self._flush_input()
            if not self.process or self._closed or self._pending_chars >= 128_000:
                return
            # Bound work per pass so verbose commands cannot starve the GUI.
            for _ in range(4 if self._performance.constrained else 8):
                raw = self.process.read(4096)
                if raw is None:
                    break
                if not raw:
                    raise EOFError
                text = self._decoder.decode(raw)
                if text:
                    chunks.append(text)
            else:
                full = True
            if chunks and self._prompt_observer is not None:
                self._prompt_observer.saw_output()
        except (BlockingIOError, InterruptedError):
            # Nonblocking descriptors can become empty after notification.
            pass
        except (OSError, EOFError):
            chunks.append(self._decoder.decode(b"", final=True))
            self._send_output("".join(chunks))
            self._finish("Session ended. Open a new session to continue.")
            return
        finally:
            self._draining = False
            if not self._closed:
                # Only a full pass (more output waiting) or unsent input cools down; anything else
                # returns to readiness at once, with no recurring idle wakeups. A paused renderer
                # needs only its consumption acknowledgement, not a timer.
                if (full or self._input_chunks) and (self._pending_chars < 128_000 or self._input_chunks):
                    self._schedule_frame()
                self._sync_notifiers()
        # xterm holds a synchronized redraw (mode 2026) until it ends.
        self._send_output("".join(chunks))
        if self._pending_chars >= 128_000 and not self._input_chunks and not self._fallback_polling:
            self.timer.stop()
            self._sync_notifiers()

    def _finish(self, message):
        self.finished_cleanly = bool(self.assistant_active and self.process and self.process.finished_cleanly())
        self.close()
        self.ended.emit(message)
        self.exited.emit()

    def close(self):
        if self._closed:
            return self._retirement
        self._closed = True
        self.timer.stop()
        self._remove_notifiers()
        self._input_chunks.clear()
        self._input_bytes = self._input_offset = 0
        observer = self._prompt_observer.close() if self._prompt_observer else None
        if self.process:
            process, self.process = self.process, None

            def close_tree():
                close_pty_tree(process)
                from src.modules.opencode_repair import forget_dead_server
                forget_dead_server()  # The server of an `opencode` that was typed here ended with this terminal.
                if observer is not None and observer.is_alive():
                    observer.join(timeout=2.0)
                    if observer.is_alive():
                        raise TimeoutError("Terminal activity is still being saved.")

            # Python waits for this bounded cleanup on exit; a daemon could
            # disappear before killing an assistant's still-running tools.
            self._retirement = start_session_worker("MCU_ClosePtyTree", close_tree)
        return self._retirement


class PosixTerminalPanel(QWidget):
    @property
    def _is_active(self):
        return bool(self._sessions)

    def __init__(self, backend=None, parent=None):
        super().__init__(parent)
        self._backend = backend
        self._theme = "default"
        from main.core.config import get_monitor_font_size
        self._font_size = get_monitor_font_size()
        self._sessions = {}
        self._retiring = []
        self._project_dir = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self._label = QLabel("Project terminal", self)
        self._label.setWordWrap(True)
        header.addWidget(self._label, 1)
        self._session_actions = []
        for label, handler in (("New Bash", self.add_session), ("Clear", self._clear), ("End session", self._end_current)):
            button = QPushButton(label, self)
            button.clicked.connect(handler)
            header.addWidget(button)
            if label != "New Bash":
                self._session_actions.append(button)
                button.setEnabled(False)
        layout.addLayout(header)
        self._stack = QStackedWidget(self)
        self._empty = QLabel("No terminal sessions\nChoose New Bash to start a shell in this project.", self._stack)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)
        # Only the text shows: no box behind it, and room around it at any size.
        self._empty.setObjectName("terminal-empty")
        self._empty.setStyleSheet(
            "QLabel#terminal-empty { background: transparent; border: none; font-size: 14px; padding: 18px 24px; }")
        self._stack.addWidget(self._empty)
        self._tabs = QTabWidget(self._stack)
        session_tabs = ClosableTerminalTabs(self._tabs)
        session_tabs.setObjectName("terminal-session-tabs")
        session_tabs.setDrawBase(False)
        session_tabs.setExpanding(False)
        session_tabs.setStyleSheet(terminal_tab_rules(self._theme))
        self._tabs.setTabBar(session_tabs)
        self._tabs.setTabsClosable(True)
        self._tabs.tabCloseRequested.connect(self._close_tab)
        self._tabs.currentChanged.connect(self._update_session_state)
        self._stack.addWidget(self._tabs)
        layout.addWidget(self._stack, 1)

    def _update_session_state(self, index=None):
        has_session = bool(self._sessions)
        self._stack.setCurrentWidget(self._tabs if has_session else self._empty)
        for button in self._session_actions:
            button.setEnabled(has_session)

    def _cwd(self):
        project = self._project_dir or str(getattr(self._backend, "sketch_dir_path", "") or ROOT)
        return str(Path(project).resolve())

    def add_session(self, checked=False, *, argv=None, label="Bash"):
        shell = shutil.which("bash") or shutil.which("sh")
        if argv is None:
            if not shell:
                self._label.setText("Install Bash to open a terminal.")
                return
            argv = [shell, "-i"]
        view = QWebEngineView(self)
        show_whole_page(view)
        view.page().setBackgroundColor(QColor(get_palette(self._theme)["BG_DARKEST"]))
        from main.qt.file_drop import PathDrop
        PathDrop(view)  # A dropped file is typed in as its path.
        view._glass_backdrop = PageBackdrop(
            view, lambda values: view.page().runJavaScript(f"window.setGlassBackdrop?.({json.dumps(values)})"))
        channel = QWebChannel(view.page())
        session = PtySession(self._cwd(), argv, view)
        channel.registerObject("terminalBridge", session)
        view.page().setWebChannel(channel)
        session.output.connect(lambda data: view.page().runJavaScript(f"window.writeOutput?.({json.dumps(data)})"))
        session.ended.connect(lambda data: view.page().runJavaScript(f"window.sessionEnded?.({json.dumps(data)})"))
        # `exit`, Ctrl+D or a finished program closes its own tab.
        session.exited.connect(lambda: QTimer.singleShot(0, self, lambda: self._session_exited(view)))
        session.zoomed.connect(self._zoom)
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        view.customContextMenuRequested.connect(lambda pos: self._terminal_menu(view, pos))
        view.loadFinished.connect(lambda ok: self._loaded(view, ok))
        if hasattr(view, "renderProcessTerminated"):
            view.renderProcessTerminated.connect(lambda *_: self._renderer_terminated(view))
        self._sessions[view] = (session, channel)
        self._label.setText("Project terminal")
        self._tabs.setCurrentIndex(self._tabs.addTab(view, label))
        self._update_session_state()
        view.setUrl(QUrl.fromLocalFile(str(ROOT / "src" / "editor" / "terminal.html")))

    def _loaded(self, view, ok):
        entry = self._sessions.get(view)
        if entry is None:
            return
        if ok:
            self._configure(view)
        else:
            entry[0].close()
            self._label.setText("Terminal assets failed to load.")

    def _renderer_terminated(self, view):
        entry = self._sessions.get(view)
        if entry is None:
            return
        # Once xterm is gone there is no reliable interactive state to recover.
        # Stop only this PTY, retain its tab, and never replay commands.
        entry[0].close()
        self._label.setText("Terminal view stopped. Start a new session.")

    def _configure(self, view):
        theme = glass_terminal_colors(self._theme)
        scrollback = performance_profile().terminal_scrollback
        view.page().runJavaScript(f"window.setGlassSurface?.({json.dumps(page_surface(self._theme))})")
        view.page().runJavaScript(f"window.configureTerminal?.({json.dumps(theme)}, {self._font_size}, {scrollback})")
        backdrop = getattr(view, "_glass_backdrop", None)
        if backdrop is not None:
            backdrop.forget()

    def _session_exited(self, view):
        if view not in self._sessions:
            return
        index = self._tabs.indexOf(view)
        if index >= 0:
            self._close_tab(index)

    def _terminal_menu(self, view, pos):
        """Copy, paste, select all, clear and links, read from xterm's own state."""
        if view not in self._sessions:
            return
        global_pos = view.mapToGlobal(pos)

        def show(state):
            if view not in self._sessions:
                return
            try:
                state = json.loads(state) if isinstance(state, str) else (state or {})
            except ValueError:
                state = {}
            from main.qt.combo_popup import GlassMenu
            from PySide6.QtWidgets import QApplication
            menu = GlassMenu(view)
            menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            page = view.page()
            link = _web_link(state.get("link", ""))
            if link:
                menu.addAction("Open Link", lambda: QDesktopServices.openUrl(QUrl(link)))
                menu.addAction("Copy Link Address", lambda: QApplication.clipboard().setText(link))
                menu.addSeparator()
            copy = menu.addAction("Copy", lambda: page.runJavaScript("window.terminalCopy?.()"))
            copy.setEnabled(bool(state.get("selection")))
            paste_text = QApplication.clipboard().text()
            paste = menu.addAction("Paste", lambda: page.runJavaScript(
                f"window.terminalPasteText?.({json.dumps(paste_text)})"))
            paste.setEnabled(bool(paste_text) and len(paste_text) <= _CLIPBOARD_LIMIT)
            menu.addAction("Select All", lambda: page.runJavaScript("window.terminalSelectAll?.()"))
            menu.addSeparator()
            menu.addAction("Clear", lambda: page.runJavaScript("window.clearTerminal?.()"))
            menu.popup(global_pos)

        view.page().runJavaScript("JSON.stringify(window.terminalContextState ? window.terminalContextState() : {})", 0, show)

    def _clear(self):
        view = self._tabs.currentWidget()
        if view:
            view.page().runJavaScript("window.clearTerminal?.()")

    def _end_current(self):
        if self._tabs.currentIndex() >= 0:
            self._close_tab(self._tabs.currentIndex())

    def _close_tab(self, index):
        view = self._tabs.widget(index)
        if view is None:
            return
        if view in self._sessions:
            self._retiring = pending_retirements(self._retiring)
            retirement = self._sessions.pop(view)[0].close()
            if retirement is not None:
                self._retiring.append(retirement)
        self._tabs.removeTab(index)
        self._update_session_state()
        view.deleteLater()

    def _on_tab_revealed(self):
        self._resize_embedded_terminal()

    def _on_tab_hidden(self):
        pass

    def _resize_embedded_terminal(self):
        view = self._tabs.currentWidget()
        if view:
            view.page().runJavaScript("window.scheduleFit?.()")

    def set_responsive_width(self, width):
        self._resize_embedded_terminal()

    def has_input_focus(self):
        from PySide6.QtWidgets import QApplication
        widget = QApplication.focusWidget()
        return bool(widget and self.isVisible() and (widget is self or self.isAncestorOf(widget)))

    def set_font_size(self, size):
        self._font_size = max(6, min(48, int(size)))
        for view in self._sessions:
            self._configure(view)

    def _zoom(self, step):
        # Ctrl+= / Ctrl+- in any session zooms them all; Ctrl+0 returns to the app's size.
        from main.core.config import get_monitor_font_size
        self.set_font_size(self._font_size + step if step else get_monitor_font_size())

    def apply_theme(self, mode):
        self._theme = mode
        self._tabs.tabBar().setStyleSheet(terminal_tab_rules(mode))
        for view in self._sessions:
            self._configure(view)

    def connect_signals(self, bus, *, connect_theme=True):
        if connect_theme:
            bus.theme_changed.connect(self.apply_theme)
        if hasattr(bus, "font_size_changed"):
            bus.font_size_changed.connect(self.set_font_size)

    def reset_for_project(self, path):
        retiring = self._stop_shell()
        self._project_dir = path
        if self.isVisible():
            self._on_tab_revealed()
        return retiring

    def running_session_names(self):
        return [self._tabs.tabText(index) for index in range(self._tabs.count())
                if not self._sessions[self._tabs.widget(index)][0]._closed]

    def retiring_sessions(self):
        self._retiring = pending_retirements(self._retiring)
        return tuple(self._retiring)

    def _stop_shell(self):
        while self._tabs.count():
            self._close_tab(0)
        return self.retiring_sessions()

    def closeEvent(self, event):
        self._stop_shell()
        super().closeEvent(event)


def __getattr__(name):
    # Keep the older import available without a circular eager dependency.
    if name == "PosixAIPanel":
        from main.qt.posix_ai_panel import PosixAIPanel
        return PosixAIPanel
    raise AttributeError(name)
