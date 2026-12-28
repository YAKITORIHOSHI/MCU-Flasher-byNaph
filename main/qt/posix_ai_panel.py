"""Dedicated, workspace-owned AI assistant view for Linux desktops."""
from __future__ import annotations

import json
from pathlib import Path
import re
import time

from PySide6.QtCore import Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QWidget, QFrame, QLabel, QVBoxLayout, QHBoxLayout, QStackedLayout, QSizePolicy

from main.core.agent_updates import RestartLimit, UpdateWatch
from main.core.ai_agents import (DEFAULT_AGENT, agent as agent_spec, agent_argv, agent_environment,
                                 codex_daemon_start_failed, find_agent, last_agent, remember_agent)
from main.core.theme import Theme, get_palette, is_light_theme
from main.qt.agent_chooser import AgentChooser
from main.qt.agent_picker import AgentPicker
from main.qt.assistant_loader import (AssistantLoader, no_daemon_badge, style_no_daemon_badge,
                                      restart_controls, set_restart_visible, style_restart_controls,
                                      switch_control)
from main.core.log_colors import glass_inks, glass_terminal_colors
from main.qt.glass import PageBackdrop, page_surface
from main.qt.posix_terminal_panel import PtySession, TerminalInteractionBridge
from main.qt.responsive import show_whole_page
from main.platforms.session_retirement import pending_retirements, start_session_worker
from main.platforms.ubuntu_opencode import find_opencode_cli, opencode_argv, OpenCodeRestartPolicy
from main.platforms.ubuntu_assistant import prepare_context
from src.modules.ai_prompt_context import PromptInputTracker
from src.modules.opencode_npm import prepare_plugin_packages
from src.modules.opencode_repair import DATABASE_ERROR, set_aside_refused_database, set_aside_unusable_databases
from src.modules.runtime_resources import performance_profile

ROOT = Path(__file__).resolve().parents[2]
ASSISTANT_ASSETS = (
    "src/editor/opencode.html", "src/editor/qwebchannel.js", "src/editor/assistant_readiness.js", "src/editor/glass_page.js",
    "src/editor/terminal_links.js", "src/assets/xterm/xterm.js", "src/assets/xterm/xterm.css",
    "src/assets/xterm/xterm-addon-fit.js", "src/assets/xterm/xterm-addon-webgl.js",
    "src/assets/xterm/xterm-addon-unicode11.js",
)
# String sequences come first: a graphics probe's APC payload is control data, not text.
_ANSI_OUTPUT = re.compile(r"\x1b[P_^X].*?(?:\x1b\\|\x07|\Z)|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|\Z)"
                          r"|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]", re.DOTALL)


class OpenCodeSession(TerminalInteractionBridge):
    """Stable browser bridge around fresh native PTYs; never replay input."""
    output = Signal(int, str)
    reset_view = Signal(int)
    status = Signal(str, str)
    workspace_loading = Signal(int)
    startup_painted = Signal()
    interface_ready = Signal(int, str)
    left = Signal()  # the person ended the assistant, with /exit or any other way it offers

    def __init__(self, cwd, executable, parent=None, agent_id=DEFAULT_AGENT):
        super().__init__(parent)
        self.cwd, self.executable = cwd, executable
        self.agent = agent_spec(agent_id)
        self._exit_commands = {"/exit"} if self.agent.id == DEFAULT_AGENT else {"/exit", "/quit"}
        self._child = None
        self._retiring = []
        self._generation = 0
        self._client_ready = False
        self._closed = False
        self._starting = False
        self._start_error = ""
        self._diagnostic_tail = ""
        # A sketch on network storage starts Codex without its shared background server.
        from main.core.file_utils import is_network_storage
        self._network_codex = self.agent.id == "codex" and is_network_storage(cwd)
        self._codex_no_daemon = self._network_codex
        self._interface_seen = False
        self._output_seen = False
        self._dimensions = (24, 80)
        self._policy = OpenCodeRestartPolicy()
        self._update_watch, self._update_restarts = UpdateWatch(executable), RestartLimit()
        self._intentional_exit = False
        self._exit_requested_at = 0.0
        self._line_pasted = False
        self._exit_observer = PromptInputTracker(cwd, source="assistant")
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.setInterval(800)
        self._restart_timer.timeout.connect(self._spawn)

    @Slot(result=bool)
    def start(self):
        self._client_ready = True
        if self._closed or self._child or self._restart_timer.isActive():
            return False
        return self._spawn()

    def _spawn(self):
        if self._closed or not self._client_ready or self._child:
            return False
        self._generation += 1
        generation = self._generation
        self._intentional_exit = False
        self._exit_requested_at = 0.0
        self._line_pasted = False
        self._exit_observer = PromptInputTracker(self.cwd, source="assistant")
        self._diagnostic_tail = ""
        self._output_seen = False
        self._interface_seen = False
        if self.agent.id == DEFAULT_AGENT:
            if set_aside_unusable_databases():  # OpenCode would stop on it at once.
                self.status.emit("loading", "OpenCode could not open its session database; it was set aside and a fresh one starts.")
        argv = (opencode_argv(self.executable, self.cwd) if self.agent.id == DEFAULT_AGENT
                else agent_argv(self.agent.id, self.executable, self.cwd))
        if self.agent.id == "codex" and self._codex_no_daemon:
            argv.append("--no-daemon")
        child = PtySession(self.cwd, argv, self)
        child.extra_environment = agent_environment(self.agent.id)
        if self.agent.keeps_rows:
            child.extra_environment["XTERM_VERSION"] = "MCUFlasher"  # Its "rows stay in place" signal
        child.assistant_active = True
        self._update_watch = UpdateWatch(self.executable)
        child.prompt_source = "assistant"
        child.prompt_agent = self.agent.id
        self._child = child
        child.resize(*self._dimensions)
        child.output.connect(lambda data: self._forward_output(child, generation, data))
        child.ended.connect(lambda message: self._ended(child, generation, message))
        self.reset_view.emit(generation)
        self.status.emit("loading", "Starting a session…")
        self._starting, self._start_error = True, ""
        try:
            started = child.start()
        except Exception as exc:
            started, self._start_error = False, str(exc)
        finally:
            self._starting = False
        if not started:
            self._child = None
            self._retire_child(child)
            self.status.emit("error", self._start_error
                             or f"{self.agent.name} could not start. Check its installation and retry.")
        return started

    def _forward_output(self, child, generation, data):
        if not self._closed and child is self._child and generation == self._generation:
            text = _ANSI_OUTPUT.sub("", data[-8000:])  # Only the tail is kept: every frame passes here.
            self._diagnostic_tail = (self._diagnostic_tail + "".join(c for c in text if c.isprintable() or c in "\r\n"))[-2000:]
            if not self._output_seen:
                self._output_seen = True
                self.workspace_loading.emit(generation)
            self.output.emit(generation, data)

    def _ended(self, child, generation, message):
        if self._closed or child is not self._child or generation != self._generation:
            return
        if self._starting:
            self._start_error = message
            return
        self._child = None
        self._retire_child(child)
        intentional = self._intentional_exit and time.monotonic() - self._exit_requested_at <= 10.0
        self._intentional_exit = False
        codex_startup = self.agent.id == "codex" and not self._interface_seen
        # Codex that never started, or lost its background server, runs again with --no-daemon.
        if (self.agent.id == "codex" and not intentional and not self._codex_no_daemon
                and (codex_startup or codex_daemon_start_failed(self._diagnostic_tail))):
            self._codex_no_daemon = True
            self.status.emit("loading", "Retrying Codex with --no-daemon…")
            self._restart_timer.start()
            return
        if self.agent.id == DEFAULT_AGENT and DATABASE_ERROR in self._diagnostic_tail:
            moved = set_aside_refused_database(attempts=1)  # POSIX renames a file OpenCode still holds.
            if moved:
                self._diagnostic_tail = ""
                self.status.emit("loading", "OpenCode could not open its session database; it was set aside "
                                            f"as {moved[0].name} and a fresh one starts.")
                self._restart_timer.start()
                return
        if not intentional and self._update_watch.updated(self._diagnostic_tail) and self._update_restarts.allow():
            self._diagnostic_tail = ""
            self.status.emit("loading", f"{self.agent.name} was updated. Starting it again…")
            self._restart_timer.start()
            return
        if intentional or child.finished_cleanly and self._interface_seen:
            self.left.emit()
            return
        failed_retry = codex_startup and self._codex_no_daemon
        if not failed_retry and self._policy.allow_restart():
            self.status.emit("loading", f"Starting a fresh {self.agent.name} session…")
            self._restart_timer.start()
        else:
            text = ("Codex could not start, even with --no-daemon." if failed_retry else
                    f"{self.agent.name} stopped repeatedly. Check its configuration and retry.")
            if self._diagnostic_tail.strip():
                text += "\n\n" + self._diagnostic_tail.strip()
            self.status.emit("error", text)

    @Slot(int, str)
    def write(self, generation, data):
        if self._closed or generation != self._generation or not self._child:
            return
        # Observe only the explicit exit command. Capability replies, editing
        # keys, Unicode and bracketed paste still reach OpenCode unchanged.
        observer = self._exit_observer
        for char in data:
            committed = char in "\r\n" and not observer.escape and not observer.paste
            if committed:
                if (not self._line_pasted and not observer.uncertain
                        and observer.line.strip().casefold() in self._exit_commands):
                    self._intentional_exit = True
                    self._exit_requested_at = time.monotonic()
                self._line_pasted = False
            observer.feed(char, active=False)
            if observer.paste:
                self._line_pasted = True
            elif char in "\x03\x15" and not observer.escape:
                self._line_pasted = False
        self._child.write(data)

    @Slot(int, int)
    def resize(self, rows, columns):
        if self.agent.id == "hermes" and 95 <= columns <= 100:
            # shortcut: Hermes prints its 101-column logo from 95 columns, where it wraps; drop once Hermes fixes it.
            columns = 94
        self._dimensions = (max(2, min(rows, 500)), max(10, min(columns, 1000)))
        if self._child:
            self._child.resize(*self._dimensions)

    @Slot(int, int)
    def consumed(self, generation, chars):
        if not self._closed and generation == self._generation and self._child:
            self._child.consumed(chars)

    @Slot(int)
    def report_startup_painted(self, generation):
        if not self._closed and generation == self._generation and self._child:
            self.startup_painted.emit()

    @Slot(int, str)
    def report_interface_ready(self, generation, reason):
        """The page saw OpenCode's interface painted; assistant_readiness.js decides."""
        if not self._closed and generation == self._generation and self._child:
            if (self.agent.id == "codex" and not self._interface_seen
                    and codex_daemon_start_failed(self._diagnostic_tail)):
                return
            self._interface_seen = True
            self.interface_ready.emit(generation, reason)

    def retry(self):
        if not self._closed and not self._child and not self._restart_timer.isActive():
            self._policy.reset()
            self._codex_no_daemon = self._network_codex
            return self._spawn()
        return False

    def close(self):
        self._closed = True
        self._restart_timer.stop()
        self._generation += 1
        if self._child:
            child, self._child = self._child, None
            self._retire_child(child)
        return tuple(pending_retirements(self._retiring))

    def _retire_child(self, child):
        self._retiring = pending_retirements(self._retiring)
        retirement = child.close()
        if retirement is not None:
            self._retiring.append(retirement)
        child.deleteLater()


class PosixAIPanel(QWidget):
    """Single protected assistant interface, separate from project terminals."""
    _discovered = Signal(int, str, str)

    def __init__(self, backend=None, parent=None):
        super().__init__(parent)
        from main.core.config import get_ai_assistant_scale
        self._backend = backend
        self._theme = Theme.active_theme
        self._scale = get_ai_assistant_scale()     # Settings › AI Assistant, in percent
        self._requested = False
        self._closing = False
        self._project_dir = ""
        self._launch_generation = 0
        self._session = self._view = self._channel = None
        self._retiring = []
        self._discovery = None
        self._agent = agent_spec(DEFAULT_AGENT)
        self._state = "idle"
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(60)
        self._fit_timer.timeout.connect(self._fit_view)
        # A light/dark switch restarts OpenCode once the switching has settled.
        self._relight_pending = False
        self._relight_timer = QTimer(self)
        self._relight_timer.setSingleShot(True)
        self._relight_timer.setInterval(400)
        self._relight_timer.timeout.connect(self._relight_if_shown)
        self._discovered.connect(self._discovery_finished, Qt.ConnectionType.QueuedConnection)
        self._build_ui()
        # Window-owned theme propagation remains the only theme subscription.
        from main.qt.signals import signals
        signals.ai_assistant_scale_changed.connect(self.set_assistant_scale)
        self.apply_theme(self._theme)

    @property
    def _is_active(self):
        return self._requested and not self._closing

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._header = QFrame(self)
        self._header.setObjectName("opencode-header")
        self._header.setFixedHeight(38)
        row = QHBoxLayout(self._header)
        row.setContentsMargins(10, 4, 10, 4)
        row.setSpacing(6)
        self._title = QLabel("AI Assistant", self._header)
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self._title, 1)
        self._no_daemon_badge = no_daemon_badge(self._header)
        row.addWidget(self._no_daemon_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self._status_badge = QLabel("Ready", self._header)
        row.addWidget(self._status_badge)
        # Restart sits beside the status, set apart by a divider.
        self._restart_divider, self._btn_restart = restart_controls(self._header, self._restart_session)
        row.addSpacing(4)
        row.addWidget(self._restart_divider, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(4)
        row.addWidget(self._btn_restart, 0, Qt.AlignmentFlag.AlignVCenter)
        self._btn_switch = switch_control(self._header, self._switch_agent)
        row.addWidget(self._btn_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self._header)
        self._body = QWidget(self)
        self._stack = QStackedLayout(self._body)
        self._stack.setContentsMargins(0, 0, 0, 0)
        self._stack.setStackingMode(QStackedLayout.StackingMode.StackAll)
        self._loader = AssistantLoader(self._body)
        self._load_title, self._load_sub = self._loader.title, self._loader.status
        self._retry_button = self._loader.retry_button
        self._loader.show_idle("Open the assistant to start it in this project.")
        self._loader.retry_requested.connect(self._retry)
        self._loader.reveal_requested.connect(self._show_interface)
        self._stack.addWidget(self._loader)
        self._chooser = AgentChooser(self._body)
        self._chooser.setEnabled(False)
        self._picker = AgentPicker(self._chooser, self)
        self._picker.chosen.connect(self.start_agent)
        self._stack.addWidget(self._chooser)
        self._stack.setCurrentWidget(self._loader)
        layout.addWidget(self._body, 1)

    def _cwd(self):
        return str(self._project_dir or getattr(self._backend, "sketch_dir_path", "") or ROOT)

    def ensure_started(self):
        """Revealing the assistant offers the list; only a choice starts anything."""
        if self._requested or self._closing:
            return
        if self._state != "choose":
            self._chooser.select(last_agent())
            self._set_state("choose", "")
        if not self._picker.downloading:
            self._picker.refresh()

    @Slot(str)
    def start_agent(self, agent_id):
        """Start the chosen assistant in the current project."""
        if self._requested or self._closing:
            return
        self._agent = agent_spec(agent_id)
        self._loader.set_agent(self._agent.name)
        remember_agent(self._agent.id)
        self._launch()

    def _switch_agent(self):
        """End this session and offer the list again."""
        if self._closing:
            return
        self._discard_view()
        self._requested = False
        self._state = "idle"
        self.ensure_started()

    def _launch(self):
        if self._requested or self._closing:
            return
        self._requested = True
        self._relight_pending = False  # A new session starts in the current theme.
        self._launch_generation += 1
        generation, project, spec = self._launch_generation, self._cwd(), self._agent
        self._project_dir = project  # Pin pending discovery before the backend can change projects.
        self._set_state("loading", f"Finding {spec.name} for this project…")

        def discover():
            try:
                cwd = str(Path(project).resolve())
                executable = None
                if Path(cwd).is_dir():
                    executable = find_opencode_cli() if spec.id == DEFAULT_AGENT else find_agent(spec.id)
                message = "" if executable else (
                    "OpenCode is unavailable. Close MCU Flasher and open it again; setup installs OpenCode on its own."
                    if spec.id == DEFAULT_AGENT else f"{spec.name} is not here any more. Choose another assistant or download it again.")
                if executable and any(not (ROOT / name).is_file() for name in ASSISTANT_ASSETS):
                    executable = None
                    message = "The assistant view assets are missing. Restore the application's local assistant assets, then retry."
                if executable and not prepare_context(self._backend, cwd,
                        cancelled=lambda: self._closing or generation != self._launch_generation):
                    return
                if executable and spec.id == DEFAULT_AGENT:
                    prepare_plugin_packages(executable)
            except Exception as exc:
                cwd, executable, message = project, None, f"{spec.name} discovery failed: {exc}"
            try:
                self._discovered.emit(generation, executable or "", json.dumps([cwd, message]))
            except RuntimeError:
                pass  # Parent window was destroyed while discovery completed.

        self._discovery = start_session_worker("MCU_AssistantDiscovery", discover, daemon=True)

    @Slot(int, str, str)
    def _discovery_finished(self, generation, executable, details):
        if self._closing or generation != self._launch_generation:
            return
        cwd, message = json.loads(details)
        if not executable:
            self._set_state("error", message)
            return
        self._project_dir = cwd
        view = QWebEngineView(self._body)
        show_whole_page(view)
        view.page().setBackgroundColor(QColor(get_palette(self._theme)["BG_DARKEST"]))
        self._backdrop = PageBackdrop(
            view, lambda values: view.page().runJavaScript(f"window.setGlassBackdrop?.({json.dumps(values)})"))
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        from main.qt.file_drop import PathDrop
        PathDrop(view)  # A dropped file reaches the assistant as its path.
        session = OpenCodeSession(cwd, executable, view, self._agent.id)
        channel = QWebChannel(view.page())
        channel.registerObject("assistantBridge", session)
        view.page().setWebChannel(channel)
        self._view, self._session, self._channel = view, session, channel
        session.status.connect(lambda state, text: self._session_status(session, state, text))
        session.workspace_loading.connect(lambda epoch: self._workspace_loading(session))
        session.startup_painted.connect(lambda: self._show_startup_frame(session))
        session.interface_ready.connect(lambda epoch, reason: self._interface_ready(session))
        session.left.connect(lambda: self._session_left(session))
        view.loadFinished.connect(lambda ok: self._loaded(view, ok))
        if hasattr(view, "renderProcessTerminated"):
            view.renderProcessTerminated.connect(lambda *_: self._renderer_terminated(view))
        self._stack.addWidget(view)
        self._stack.setCurrentWidget(self._loader)
        url = QUrl.fromLocalFile(str(ROOT / "src/editor/opencode.html"))
        if self._agent.inline:
            url.setQuery("inline=1&keeprows=1" if self._agent.keeps_rows else "inline=1")
        view.setUrl(url)

    def _loaded(self, view, ok):
        if self._closing or view is not self._view:
            return
        if ok:
            self._configure_view()
        else:
            if self._session:
                self._session.close()
            self._set_state("error", "The assistant view could not load. Restore the application's local assistant assets and retry.")

    def _session_status(self, session, state, text):
        if session is not self._session or self._closing:
            return
        self._set_state(state, text, phase=1)

    def _workspace_loading(self, session):
        if session is self._session and self._state == "loading" and not self._closing:
            self._loader.show_progress("Loading your workspace…", 2)

    def _show_startup_frame(self, session):
        if session is self._session and self._state == "loading" and self._view and not self._closing:
            self._stack.setCurrentWidget(self._view)
            self._resize_embedded_ai()

    def _interface_ready(self, session):
        if session is self._session and self._state == "loading" and not self._closing:
            self._show_interface()

    def _session_left(self, session):
        if session is self._session:
            self._switch_agent()

    def _show_interface(self):
        """Lift the cover: the interface painted, or the user asked to see the output."""
        if self._closing or not self._view:
            return
        self._set_state("active", f"{self._agent.name} is ready.")
        self._resize_embedded_ai()
        self._focus_view()

    def _renderer_terminated(self, view):
        if view is not self._view or self._closing:
            return
        # A renderer cannot reconstruct a live interactive screen reliably.
        # Keep the protected container; require an explicit fresh-session retry.
        if self._session:
            self._session.close()
        self._set_state("error", f"The {self._agent.name} view stopped. Retry to start a fresh session; submitted commands will not be replayed.")

    def has_input_focus(self):
        from PySide6.QtWidgets import QApplication
        widget = QApplication.focusWidget()
        return bool(widget and self.isVisible() and (widget is self or self.isAncestorOf(widget)))

    def _set_state(self, state, text, phase=0):
        self._state = state
        self._refresh_header(self.width())
        if state == "loading":
            self._loader.show_progress(text, phase)
        elif state == "error":
            self._loader.show_error(f"{self._agent.name} unavailable", text)
        elif state == "active":
            self._loader.finish()
        elif state != "choose":
            self._loader.show_idle(text)
        # Covered pages stay in the stack; only the one on top may take keys.
        self._chooser.setEnabled(state == "choose")
        self._stack.setCurrentWidget(self._chooser if state == "choose" else
                                     self._view if state == "active" and self._view else self._loader)
        self._apply_surfaces()

    def _retry(self):
        if self._closing:
            return
        if self._session and not self._session._closed and self._session.retry():
            return
        self._discard_view()
        self._requested = False
        self._launch()

    def _restart_session(self):
        """Start a fresh session of this assistant in the current project; nothing typed earlier is replayed."""
        if not self._is_active:
            return
        self._discard_view()
        self._requested = False
        self._launch()

    def _hide_panel(self):
        owner = self.window()
        if owner is not self and hasattr(owner, "toggle_ai_panel"):
            owner.toggle_ai_panel(False)
        else:
            self.hide()

    def _fit_view(self):
        if self._view and self.isVisible() and not self._closing:
            self._view.page().runJavaScript("window.fitOpenCode?.()")

    def _focus_view(self):
        if self._state == "active" and self._view and self.isVisible() and not self._closing:
            self._view.setFocus()
            self._view.page().runJavaScript("window.focusOpenCode?.()")

    def showEvent(self, event):
        super().showEvent(event)
        self._resize_embedded_ai()
        QTimer.singleShot(0, self._focus_view)
        if self._relight_pending:
            self._relight_timer.start()

    def _resize_embedded_ai(self):
        if self._view and self.isVisible() and not self._closing:
            self._fit_timer.start()

    def set_responsive_width(self, width):
        self._refresh_header(width)
        self._resize_embedded_ai()

    def _refresh_header(self, width):
        choosing = self._state in ("idle", "choose") and not self._requested
        title = "AI Assistant" if choosing else f"{self._agent.name} AI Assistant"
        status = {"idle": "Ready", "choose": "Ready", "loading": "Loading…", "active": "Active", "error": "Unavailable"}[self._state]
        row = self._header.layout()
        margins = row.contentsMargins()
        no_daemon = (self._state in ("loading", "active") and width >= 440
                     and bool(self._session and self._session._codex_no_daemon))
        self._no_daemon_badge.setVisible(no_daemon)
        reserved = margins.left() + margins.right() + row.spacing()
        if no_daemon:
            reserved += self._no_daemon_badge.sizeHint().width() + row.spacing()
        status_width = self._status_badge.fontMetrics().horizontalAdvance(status)
        if width < max(340, reserved + status_width + self._title.fontMetrics().horizontalAdvance(title) + 2):
            title = "AI" if choosing else f"{self._agent.name} AI"
        if width < reserved + status_width + self._title.fontMetrics().horizontalAdvance(title) + 2:
            status_text = {"loading": "Wait…", "error": "Retry"}.get(self._state, status)
        else:
            status_text = status
        if width < 180:
            title = "AI"
        self._title.setText(title)
        self._status_badge.setText(status_text)
        self._status_badge.setToolTip(status if status_text != status else "")
        set_restart_visible(self._restart_divider, self._btn_restart, self._is_active, width, self._btn_switch)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_responsive_width(event.size().width())

    def _configure_view(self):
        if self._view:
            from main.core.config import ai_assistant_font_size
            self._view.page().runJavaScript(f"window.setGlassSurface?.({json.dumps(page_surface(self._theme))})")
            self._backdrop.forget()
            self._view.page().runJavaScript(
                f"window.configureOpenCode?.({json.dumps(glass_terminal_colors(self._theme))}, "
                f"{ai_assistant_font_size(self._scale)}, {performance_profile().terminal_scrollback})")

    def _apply_surfaces(self):
        self._header.setStyleSheet("QFrame#opencode-header { background: transparent; border: none; }")
        inks = glass_inks(self._theme)
        self._title.setStyleSheet(f"color: {inks['system']}; font-size: 11px; font-weight: 700;")
        ink = inks['success' if self._state == "active" else 'error' if self._state == "error" else 'normal']
        self._status_badge.setStyleSheet(f"color: {ink}; font-size: 10px; font-weight: 600;")
        style_restart_controls(self._restart_divider, self._btn_restart, self._theme, self._btn_switch)
        style_no_daemon_badge(self._no_daemon_badge, self._theme)

    def apply_theme(self, mode):
        # OpenCode picks its light or dark colors as it starts: a switch between the two restarts it,
        # and it continues its session. The restart never runs inside the theme pass: it waits until
        # the whole window has restyled, joins quick successive switches, and waits for the panel
        # to be shown, so a hidden assistant is not torn down behind HTML Preview.
        if self._is_active and self._agent.id == "opencode" and is_light_theme(self._theme) != is_light_theme(mode):
            self._relight_pending = not self._relight_pending
        self._theme = mode
        self._loader.apply_theme(mode)
        self._chooser.apply_theme(mode)
        self._apply_surfaces()
        self._configure_view()
        if self._relight_pending:
            self._relight_timer.start()

    def _relight_if_shown(self):
        if self._relight_pending and self._is_active and self.isVisible() and not self._closing:
            self._restart_session()

    @Slot(int)
    def set_assistant_scale(self, percent):
        self._scale = percent
        self._configure_view()
        self._fit_timer.start()

    def _discard_view(self):
        self._launch_generation += 1
        self._fit_timer.stop()
        self._retiring = pending_retirements(self._retiring)
        if self._discovery is not None:
            self._retiring.append(self._discovery)
            self._discovery = None
        if self._session:
            self._retiring.extend(self._session.close())
        self._session = self._channel = None
        if self._view:
            view, self._view = self._view, None
            self._stack.removeWidget(view)
            view.deleteLater()

    def reset_for_project(self, path):
        if Path(path).absolute() == Path(self._cwd()).absolute():
            return
        restart, _ = self.retire_for_project_change()
        self.resume_project(path, restart)

    def running_session_name(self):
        return self._agent.name if self._is_active and self._state != "error" else ""

    def retiring_sessions(self):
        self._retiring = pending_retirements(self._retiring)
        return tuple(self._retiring)

    def retire_for_project_change(self):
        restart = bool(self.running_session_name() and self.isVisible())
        self._discard_view()
        self._requested = False
        self._set_state("idle", "")
        return restart, self.retiring_sessions()

    def resume_project(self, path, restart):
        self._project_dir = str(path)
        if restart and self.isVisible():
            self._launch()
        elif self.isVisible():
            self.ensure_started()

    def _stop_ai(self):
        self._closing = True
        self._requested = False
        self._picker.close()
        self._discard_view()
        self._refresh_header(self.width())
        return self.retiring_sessions()

    def shutdown(self):
        return self._stop_ai()

    def closeEvent(self, event):
        if self._closing:
            super().closeEvent(event)
        else:
            event.ignore()  # Only the owning workspace ends this container.
