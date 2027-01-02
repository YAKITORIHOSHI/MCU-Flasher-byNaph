#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.qt.ai_panel — AI Assistant Panel for MCU Flasher by Naph.

  • Opening it offers the list of assistants; only a choice starts one. The
    workspace's loading card covers shell startup until the assistant paints.
  • Persistent background process: once started, toggling only hides or shows the panel
  • Automatic project realignment: session only resets when the active sketch project changes
  • Real interactive xterm.js + ConPTY terminal hosting via Win32 HWND embedding (SetParent)
  • Always attached inside the side panel of the main application window
"""
from __future__ import annotations

import json
import sys
import subprocess
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QFrame, QMessageBox, QStackedLayout, QStackedWidget, QSizePolicy,
)

try:
    import win32gui
    import win32con
except ImportError:
    win32gui = None
    win32con = None
if sys.platform == "win32":
    import ctypes
    user32 = ctypes.windll.user32
else:
    user32 = None

from main.core.agent_updates import RestartLimit
from main.core.ai_agents import DEFAULT_AGENT, agent as agent_spec, last_agent, remember_agent
from main.core.codex_start import background_server_usable
from main.core.log_colors import glass_inks, glass_terminal_colors
from main.core.theme import Theme, get_palette
from main.platforms.session_retirement import pending_retirements, start_session_worker
from main.qt.agent_chooser import AgentChooser
from main.qt.agent_picker import AgentPicker
from main.qt.glass import PageBackdrop, page_backdrop_for, page_surface
from main.qt.assistant_loader import (AssistantLoader, no_daemon_badge, style_no_daemon_badge,
                                      restart_controls, set_restart_visible, style_restart_controls,
                                      switch_control)

_this_file = Path(__file__).resolve()
_project_root = _this_file.parent.parent.parent
# The standalone compatibility path can fall back to the page's own cover.
_READY_POLLS_BEFORE_PAGE = 120
# 60 s at the 60 ms poll. A cold first start (Python from a network share, WebView2
# creating its profile) can pass 15 s; a process that exits still fails at once.
_WINDOW_POLLS = 1000
_READY_POLLS_AFTER_PAGE = 300
# 30 s at the 100 ms poll: the assistant's program shows its window itself, and is busy on a first start.
_NATIVE_VIEW_RETRIES = 300
# Two minutes of a page in view that starts no terminal. OpenCode 1's first start fetches its plugin package then.
_PAGE_POLLS = 1200


from main.qt.icons import IconLabel as QLabel


class _AIEmbedContainer(QWidget):
    """Native window embedding container with automatic geometry synchronization."""

    def __init__(self, panel: "AIPanel", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._panel = panel
        self.setProperty("mcuForeignInput", True)
        from main.qt.responsive import EmbeddedGeometryWatcher, make_native
        make_native(self)
        self.setMinimumWidth(80)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._geometry_watcher = EmbeddedGeometryWatcher(self, panel._resize_embedded_ai)


class AIPanel(QWidget):
    """
    Side panel for the AI Assistant.
    Hosts the native pywebview + xterm + ConPTY window inside Qt via Win32 embedding.
    """

    def __init__(self, backend=None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        from main.core.config import get_ai_assistant_scale
        from main.qt.signals import signals

        self._backend = backend
        self._tool_session = None
        self._retiring = []
        self._proc: Optional[subprocess.Popen] = None
        self._is_active = False
        self._is_embedded = False
        self._is_ready = False
        self._view_phase = None
        self._view_failures = 0
        self._page_polls = 0
        self._ai_hwnd: Optional[int] = None
        self._agent = agent_spec(DEFAULT_AGENT)
        self._codex_no_daemon = False
        self._session_project = None
        self._restart_when_shown = False  # its project changed, or its start failed, while the panel was hidden
        self._update_restarts = RestartLimit()
        self._badge = ("info", "Ready", "TEXT_DIM")
        self._font_scale = get_ai_assistant_scale()
        signals.ai_assistant_scale_changed.connect(self.set_assistant_scale)

        self._embed_poll_timer = QTimer(self)
        self._embed_poll_timer.setInterval(60)
        self._embed_poll_timer.timeout.connect(self._poll_for_ai_window)
        self._poll_attempts = 0

        self._ready_poll_timer = QTimer(self)
        self._ready_poll_timer.setInterval(100)
        self._ready_poll_timer.timeout.connect(self._poll_for_ai_readiness)
        self._ready_poll_attempts = 0

        self._build_ui()
        self.apply_theme(Theme.active_theme)

    def _build_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ── Header Bar ────────────────────────────────────────────────────────
        header = QFrame(self)
        header.setObjectName("opencode-header")
        header.setFixedHeight(38)
        self._header = header
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 4, 12, 4)
        hl.setSpacing(8)

        lbl = QLabel("AI ASSISTANT", icon_name="ai")
        self._title_lbl = lbl
        hl.addWidget(lbl)
        self._no_daemon_badge = no_daemon_badge(header)
        hl.addWidget(self._no_daemon_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self._status_badge = QLabel("Ready", icon_name="info")
        hl.addWidget(self._status_badge)
        # Restart sits beside the status, set apart by a divider.
        self._restart_divider, self._btn_restart = restart_controls(header, self._restart_session)
        hl.addSpacing(4)
        hl.addWidget(self._restart_divider, 0, Qt.AlignmentFlag.AlignVCenter)
        hl.addSpacing(4)
        hl.addWidget(self._btn_restart, 0, Qt.AlignmentFlag.AlignVCenter)
        self._btn_switch = switch_control(header, self._switch_agent)
        hl.addWidget(self._btn_switch, 0, Qt.AlignmentFlag.AlignVCenter)

        hl.addStretch()

        main_layout.addWidget(header)

        # ── Stacked View (Loading View & Embedded Terminal Container) ────────
        from main.qt.responsive import make_native
        self._stack = QStackedWidget(self)
        make_native(self._stack)
        self._stack.layout().setStackingMode(QStackedLayout.StackingMode.StackAll)

        # 1. Loading View (Active while launching, attaching, or realigning)
        # The loader is a native sibling of the WebView host, so it can cover
        # the fitted browser while xterm initializes and renders behind it.
        self._loader_card = AssistantLoader(self._stack, can_reveal=False)
        make_native(self._loader_card)
        self._load_title, self._load_sub = self._loader_card.title, self._loader_card.status
        self._loader_card.show_idle("Open the assistant to start it in this project.")
        self._loader_card.retry_requested.connect(self._retry)
        self._loader_card.reveal_requested.connect(self._reveal_embedded_view)
        self._stack.addWidget(self._loader_card)

        # 2. Native Embedding Container View
        self._embed_container = _AIEmbedContainer(self)
        self._stack.addWidget(self._embed_container)
        self._backdrop = PageBackdrop(self._embed_container, lambda _numbers: self._publish_look())

        # 3. The list of assistants, shown whenever none is running
        self._chooser = AgentChooser(self)
        self._picker = AgentPicker(self._chooser, self)
        self._picker.chosen.connect(self.start_agent)
        self._stack.addWidget(self._chooser)

        self._show_page(self._loader_card)
        main_layout.addWidget(self._stack, stretch=1)

    def _show_page(self, page: QWidget) -> None:
        self._loader_card.setVisible(page is self._loader_card)
        self._chooser.setVisible(page is self._chooser)
        self._embed_container.setVisible(page is self._embed_container or (
            page is self._loader_card and self._is_embedded and self._tool_session is not None
        ))
        self._stack.setCurrentWidget(page)
        page.raise_()

    def apply_theme(self, mode: str) -> None:
        self._theme = mode
        palette = get_palette(mode)
        self._header.setStyleSheet("QFrame#opencode-header { background: transparent; border: none; }")
        self._title_lbl.setStyleSheet(f"color: {glass_inks(mode)['system']}; font-size: 11px; font-weight: 700;")
        self._embed_container.setStyleSheet(f"background: {palette['BG_DARKEST']};")
        self._loader_card.apply_theme(mode)
        self._chooser.apply_theme(mode)
        style_restart_controls(self._restart_divider, self._btn_restart, mode, self._btn_switch)
        style_no_daemon_badge(self._no_daemon_badge, mode)
        self._set_badge(*self._badge)
        self._publish_look()

    def _set_badge(self, icon_name: str, text: str, ink: str) -> None:
        """Show the header status in a palette ink that follows theme changes."""
        self._badge = (icon_name, text, ink)
        self._status_badge.set_icon(icon_name)
        self._status_badge.setText(text)
        semantic = {"GREEN": "success", "RED": "error", "YELLOW": "warning", "CYAN": "system"}.get(ink, "normal")
        self._status_badge.setStyleSheet(
            f"color: {glass_inks(self._theme)[semantic]}; font-size: 11px; font-weight: 600;")
        self._update_restart()

    def _update_restart(self) -> None:
        if hasattr(self, "_btn_restart"):
            set_restart_visible(self._restart_divider, self._btn_restart, bool(self._is_active), self.width(),
                                self._btn_switch)
            self._no_daemon_badge.setVisible(bool(self._is_active and self._codex_no_daemon) and self.width() >= 440)

    def _restart_session(self) -> None:
        """Start a fresh session in the current project; nothing typed earlier is replayed."""
        if not self._is_active or self.isHidden():
            return
        self.reset_for_project(self._get_sketch_dir())

    def _switch_agent(self) -> None:
        """End this session and offer the list again."""
        self._stop_ai()
        self.ensure_started()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.set_responsive_width(event.size().width())
        self._resize_embedded_ai()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._resize_embedded_ai()
        if self._restart_when_shown:
            QTimer.singleShot(0, self, self.ensure_started)

    def release_input(self) -> None:
        """Take the keyboard back from the assistant's window. Call it before the panel is hidden:
        Windows otherwise moves the focus by itself, in the middle of Qt hiding the widgets."""
        if self._ai_hwnd and self._proc is not None and self.isVisible():
            from main.qt.native_input import handoff_owned_input
            handoff_owned_input(int(self.window().winId()), [(self._ai_hwnd, self._proc.pid)])

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._resize_embedded_ai(show=False)

    def set_responsive_width(self, width: int) -> None:
        self._status_badge.setVisible(width >= 180)
        self._update_restart()
        if hasattr(self, "_title_lbl") and self._title_lbl:
            name = self._agent.name.upper() if self._is_active else ""
            self._title_lbl.set_icon("ai")
            room = width - (0 if self._no_daemon_badge.isHidden() else self._no_daemon_badge.sizeHint().width() + 8)
            if room >= 400:
                self._title_lbl.setText(f"{name} AI ASSISTANT".strip())
            elif room >= 290:
                self._title_lbl.setText(f"{self._agent.name} AI" if name else "AI Assistant")
            else:
                self._title_lbl.setText("AI")

    def _retry(self) -> None:
        """Start a fresh session after a failure; nothing typed earlier is replayed."""
        self._stop_ai()
        self._start_ai()

    def _on_close_clicked(self) -> None:
        """Handle the panel button to hide the AI Assistant side panel."""
        mw = self.window()
        if mw and hasattr(mw, "toggle_ai_panel"):
            mw.toggle_ai_panel(False)

    # ── Helpers ──────────────────────────────────────────────────────────────
    def _get_sketch_dir(self) -> str:
        if self._backend and hasattr(self._backend, "sketch_dir_path") and self._backend.sketch_dir_path:
            p = Path(self._backend.sketch_dir_path)
            if p.exists():
                return str(p)
        return str(_project_root)

    def _check_internet(self) -> bool:
        """Verify active network socket connectivity."""
        try:
            from src.modules.dedicated_AI import check_internet_connection
            return check_internet_connection()
        except Exception:
            import socket
            for host, port in [("1.1.1.1", 443), ("8.8.8.8", 443), ("1.0.0.1", 443)]:
                try:
                    s = socket.create_connection((host, port), timeout=1.5)
                    s.close()
                    return True
                except Exception:
                    continue
            return False

    def _sync_project_hardware_state(self, custom_dir: Optional[str] = None) -> None:
        """Sync active target hardware state to .mcu_flasher_build_cache/project_state.json and purge root files."""
        try:
            target_path = custom_dir if custom_dir else self._get_sketch_dir()
            sketch_dir = Path(target_path)
            if not sketch_dir.is_dir():
                return
            # Remove any misplaced hardware state files from root or index_json
            try:
                (sketch_dir / ".mcu_flasher_project_hardware.json").unlink(missing_ok=True)
                (sketch_dir / "index_json" / ".mcu_flasher_project_hardware.json").unlink(missing_ok=True)
                (_project_root / "index_json" / ".mcu_flasher_project_hardware.json").unlink(missing_ok=True)
            except Exception:
                pass
            if self._backend and hasattr(self._backend, "_sync_project_hardware_state"):
                self._backend._sync_project_hardware_state(target_path)
        except Exception:
            pass

    # ── Startup & Embedding ──────────────────────────────────────────────────
    def ensure_started(self) -> None:
        """Opening the panel offers the list of assistants; only a choice starts one."""
        if self._is_active:
            return
        if self._restart_when_shown and self.isVisible():
            self._start_ai(check_network=False)
            return
        if self._stack.currentWidget() is not self._chooser:
            self._chooser.select(last_agent())
            self._show_page(self._chooser)
            self._set_badge("info", "Ready", "TEXT_DIM")
        self.set_responsive_width(self.width())
        if not self._picker.downloading:
            self._picker.refresh()

    def start_agent(self, agent_id: str) -> None:
        """Start the chosen assistant in the current project."""
        if self._is_active:
            return
        self._agent = agent_spec(agent_id)
        self._loader_card.set_agent(self._agent.name)
        remember_agent(self._agent.id)
        self._start_ai()

    def _launch_command(self, target_dir: str) -> list[str]:
        from src.modules.private_python_guard import get_private_python_exe
        return [str(get_private_python_exe()), str(_project_root / "src/modules/dedicated_AI.py"),
                "--launch-ai", target_dir, "--agent", self._agent.id]

    def set_assistant_scale(self, scale: int) -> None:
        self._font_scale = scale
        self._publish_font_size()

    def _publish_font_size(self) -> None:
        if self._tool_session is None:
            return
        from main.core.config import ai_assistant_font_size
        try:
            (self._tool_session.directory / "font-size").write_text(
                str(ai_assistant_font_size(self._font_scale)), encoding="ascii")
        except OSError:
            pass  # The helper can still use the saved preference at startup.

    def _publish_look(self) -> None:
        """Give the assistant's terminal this window's look. It is a program of its own, so the look goes
        through a file, now and at every change of the theme, the size or the place in the window."""
        if self._tool_session is None:
            return
        surface = page_surface(self._theme)
        look = {"mode": self._theme, "colors": glass_terminal_colors(self._theme),
                "surface": surface | {"frost": surface["frost"].replace("../assets/", "/")},  # as the helper serves it
                "backdrop": page_backdrop_for(self._embed_container)}
        try:
            (self._tool_session.directory / "look.json").write_text(json.dumps(look), encoding="utf-8")
        except OSError:
            pass  # The terminal is reading it, or closed. The next change writes it again.

    def _start_ai(self, project_dir=None, *, check_network=True, codex_no_daemon=False) -> None:
        if check_network and not self._check_internet():
            reply = QMessageBox.question(
                self,
                "Internet Connection Warning",
                "Could not verify an active internet connection.\n\n"
                f"{self._agent.name} typically requires internet access to communicate with cloud AI services.\n\n"
                "Would you like to try launching anyway (for local models, custom proxies, or offline use)?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                self.ensure_started()       # Back to the list; another choice may work offline.
                return

        script_path = _project_root / "src" / "modules" / "dedicated_AI.py"
        if not script_path.exists():
            QMessageBox.critical(self, "AI Assistant Error", f"Missing AI script at {script_path}")
            self._on_close_clicked()
            return

        target_dir = str(Path(project_dir or self._get_sketch_dir()).resolve())
        self._session_project = target_dir
        self._restart_when_shown = False
        # A sketch on network storage starts Codex without its shared background server.
        from main.core.file_utils import is_network_storage
        self._codex_no_daemon = self._agent.id == "codex" and (
            codex_no_daemon or is_network_storage(target_dir) or not background_server_usable())

        self._sync_project_hardware_state(target_dir)

        # Remove any stale ready signal from previous session
        if sys.platform != "win32":
            self._remove_legacy_ready_signal(target_dir)

        # Update UI to loading state
        self._is_ready = False
        self._view_phase = None
        self._view_failures = 0
        self._page_polls = 0
        self._ready_poll_timer.stop()
        self._ready_poll_attempts = 0
        self._ready_poll_timer.setInterval(100)
        self._show_page(self._loader_card)
        self._loader_card.set_reveal_available(False)
        self._set_badge("time", "Starting…", "TEXT_DIM")
        self._loader_card.show_progress("Preparing the terminal…", 0)

        try:
            cmd = self._launch_command(target_dir)
            if self._codex_no_daemon:
                cmd.append("--codex-no-daemon")
            if sys.platform == "win32":
                from src.modules.windows_tool_session import WindowsToolSession
                # Hermes's gateway and Codex's background server stay for their next start, as after a terminal
                # closes. Codex refuses to start its server where Windows would end it with the panel.
                self._tool_session = WindowsToolSession(breakaway=self._agent.background)
                self._publish_font_size()
                self._publish_look()
                self._proc = self._tool_session.start(cmd, cwd=str(_project_root))
            else:
                self._proc = subprocess.Popen(cmd, cwd=str(_project_root))
            self._is_active = True
            self.set_responsive_width(self.width())
            self._update_restart()
            self._poll_attempts = 0
            message = "Retrying Codex with --no-daemon…" if codex_no_daemon else "Starting a session…"
            self._loader_card.show_progress(message, 1)
            self._embed_poll_timer.start()
        except Exception as e:
            self._assistant_start_failed(f"The assistant process could not start: {e}")

    def _poll_for_ai_window(self) -> None:
        """Poll for the hidden pywebview OS window and embed into self._embed_container."""
        self._poll_attempts += 1
        if win32gui is None or win32con is None:
            self._assistant_start_failed("Windows window embedding is unavailable. Run Bootstrap repair.")
            return

        if not self._proc or self._proc.poll() is not None:
            self._assistant_start_failed("The assistant process exited before opening its window.")
            return
        if self._tool_session:
            phase, error = self._read_tool_view(self._tool_session.directory)
            if error:
                self._assistant_start_failed(error)
                return
            # pywebview briefly shows the form with zero opacity and then hides
            # it during startup. Let that finish before changing its Win32 styles.
            if phase != "page":
                if self._poll_attempts > _WINDOW_POLLS:
                    self._assistant_start_failed("The assistant's terminal page did not load in time.")
                return

        from src.modules.windows_tool_session import owned_tool_window
        hwnd = owned_tool_window(self._proc, "MCU Flash GUI - OpenCode AI Assistant")
        if not hwnd:
            if self._poll_attempts > _WINDOW_POLLS:
                self._assistant_start_failed("The assistant's window did not appear in time.")
            return

        self._embed_poll_timer.stop()
        self._embed_ai_hwnd(hwnd)
        if not self._is_embedded:
            self._assistant_start_failed("Windows could not attach the assistant's view to this workspace.")
            return

        self._loader_card.show_progress("Loading your workspace…", 2)
        self._ready_poll_attempts = 0
        self._ready_poll_timer.setInterval(100)
        self._ready_poll_timer.start()

    def _assistant_start_failed(self, message):
        if self._tool_session:
            diagnostic = self._tool_session.diagnostic()
            if diagnostic and diagnostic not in message:
                message += "\n\n" + diagnostic
        self._stop_ai()
        self._restart_when_shown = not self.isVisible()  # Nobody saw it fail: coming back tries once more.
        self._show_page(self._loader_card)
        self._set_badge("stop", "Stopped", "RED")
        self._loader_card.show_error(f"{self._agent.name} stopped", message)

    def _embed_ai_hwnd(self, hwnd: int) -> None:
        """Reparent the native pywebview window into the Qt container."""
        if win32gui is None or win32con is None:
            return

        try:
            container_hwnd = int(self._embed_container.winId())
            # Clip the browser against the native loader above it and exclude
            # both from their parent's backing-store paints.
            for parent_hwnd, clip_style in (
                (container_hwnd, win32con.WS_CLIPCHILDREN | win32con.WS_CLIPSIBLINGS),
                (int(self._stack.winId()), win32con.WS_CLIPCHILDREN),
            ):
                parent_style = win32gui.GetWindowLong(parent_hwnd, win32con.GWL_STYLE)
                win32gui.SetWindowLong(parent_hwnd, win32con.GWL_STYLE, parent_style | clip_style)

            # Strip caption/borders to embed as child control
            style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
            style &= ~(win32con.WS_CAPTION | win32con.WS_THICKFRAME |
                       win32con.WS_MINIMIZEBOX | win32con.WS_MAXIMIZEBOX |
                       win32con.WS_SYSMENU | win32con.WS_POPUP | win32con.WS_BORDER)
            style |= win32con.WS_CHILD
            win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)

            ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            ex_style &= ~(win32con.WS_EX_DLGMODALFRAME | win32con.WS_EX_APPWINDOW |
                          win32con.WS_EX_WINDOWEDGE | win32con.WS_EX_CLIENTEDGE | win32con.WS_EX_LAYERED)
            ex_style |= win32con.WS_EX_TOOLWINDOW
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex_style)

            win32gui.SetParent(hwnd, container_hwnd)
            if win32gui.GetParent(hwnd) != container_hwnd:
                return
            self._ai_hwnd = hwnd
            self._is_embedded = True
            self._native_size = None
            self._show_page(self._loader_card)
        except Exception as e:
            print(f"[MCU Flasher] Error embedding AI window: {e}")

    def _poll_for_ai_readiness(self) -> None:
        """Reveal rendered output early and keep the badge tied to CLI readiness."""
        self._ready_poll_attempts += 1

        if self._tool_session:
            self._poll_tool_view(self._tool_session.directory)
            return

        # If the background process died, stop and show error
        if self._proc and self._proc.poll() is not None:
            self._assistant_start_failed("The assistant process ended unexpectedly.")
            return

        target_dir = Path(self._get_sketch_dir()).resolve()
        markers = (target_dir / ".mcu_flasher_build_cache" / ".ai_ready_signal",
                   target_dir / ".ai_ready_signal")

        if any(marker.is_file() for marker in markers):
            # Immediately unlink the ready signal so it never lingers or appears in Explorer
            try:
                for marker in markers:
                    marker.unlink(missing_ok=True)
            except Exception:
                pass
            self._ready_poll_timer.stop()
            self._set_badge("connected", "Active", "GREEN")
            self._reveal_embedded_view()
        elif not self._is_ready and self._ready_poll_attempts >= _READY_POLLS_BEFORE_PAGE:
            # A slow start: the page's own cover keeps its startup output out of
            # sight and offers it on request. Keep listening for the signal.
            self._reveal_embedded_view()
            self._ready_poll_attempts = 0
            self._ready_poll_timer.setInterval(1000)
        elif self._is_ready and self._ready_poll_attempts >= _READY_POLLS_AFTER_PAGE:
            self._ready_poll_timer.stop()

    @staticmethod
    def _read_tool_view(directory: Path) -> tuple[Optional[str], str]:
        try:
            error = (directory / "error.txt").read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            error = ""
        try:
            state = json.loads((directory / "view.json").read_text(encoding="utf-8"))
            phase = state.get("phase") if isinstance(state, dict) else None
        except (OSError, ValueError):
            phase = None
        return phase, error

    def _poll_tool_view(self, directory: Path) -> None:
        phase, error = self._read_tool_view(directory)
        if phase == "updating" and self._view_phase != phase:
            self._view_phase = phase
            self._set_badge("time", "Updating…", "TEXT_DIM")
            self._show_page(self._loader_card)
            self._loader_card.show_progress(f"{self._agent.name} is updating. It starts again by itself.", 2)
        if phase == "updated" and self._update_restarts.allow():
            project = self._session_project
            self._stop_ai()
            self._start_ai(project, check_network=False)
            return
        if phase in ("left", "updated"):
            self._switch_agent()
            return
        if phase == "updating":
            if error or self._proc is None or self._proc.poll() is not None:
                self._assistant_start_failed(error or "The assistant process ended while it was updating.")
            return
        if error:
            self._assistant_start_failed(error)
            return
        if phase == "codex-daemon-failed" and self._agent.id == "codex" and not self._codex_no_daemon:
            project = self._session_project
            self._stop_ai()
            self._start_ai(project, check_network=False, codex_no_daemon=True)
            return
        if self._proc and self._proc.poll() is not None:
            self._assistant_start_failed("The assistant process ended unexpectedly.")
            return
        hwnd = self._ai_hwnd
        try:
            attached = (hwnd and win32gui.IsWindow(hwnd)
                        and win32gui.GetParent(hwnd) == int(self._embed_container.winId()))
        except Exception:
            attached = False
        if not attached:
            self._assistant_start_failed("The assistant's terminal view was detached from this workspace.")
            return

        attach = phase == "page" and self._view_phase is None
        visible = self.isVisible() and not self.window().isMinimized()
        if attach or (self._view_phase is not None and visible and not win32gui.IsWindowVisible(hwnd)):
            size = self._resize_embedded_ai()
            if size and min(size) <= 1:
                return  # A pane that is folded away, or between two sizes, has no room yet. That is no failure.
            if not size or (visible and not win32gui.IsWindowVisible(hwnd)):
                self._view_failures += 1
                # Only a start that never appears has failed. A running assistant that is busy as the
                # panel comes back shows itself late, and ending its session would lose the work.
                if self._view_failures >= _NATIVE_VIEW_RETRIES and not self._is_ready:
                    self._assistant_start_failed("Windows could not show the assistant's terminal in this pane.")
                elif self._view_failures == 1:
                    self._set_badge("time", "Loading…", "TEXT_DIM")
                    self._ready_poll_timer.setInterval(100)
                return
        if attach:
            try:
                # Only acknowledge a successful native fit. WebView2 may apply
                # the new bounds a little later on its own thread.
                (directory / "embedded").write_text(json.dumps(size), encoding="utf-8")
            except OSError as exc:
                self._assistant_start_failed(f"The terminal view could not start: {exc}")
                return
            self._loader_card.set_reveal_available(True)

        if phase == "page" and visible:
            self._page_polls += 1
            if self._page_polls >= _PAGE_POLLS:
                self._assistant_start_failed("The assistant's terminal did not start in time.")
                return
        recovered = self._view_failures > 0
        self._view_failures = 0
        if phase in ("page", "started", "painted", "ready") and (phase != self._view_phase or recovered):
            if phase in ("painted", "ready") and not self._is_ready:
                self._reveal_embedded_view()
            self._view_phase = phase
            if phase == "ready":
                self._set_badge("connected", "Active", "GREEN")
                self._ready_poll_timer.setInterval(1000)
            else:
                self._set_badge("time", "Loading…", "TEXT_DIM")
                self._ready_poll_timer.setInterval(100)

    def _reveal_embedded_view(self) -> Optional[tuple[int, int]]:
        self._is_ready = True
        self._loader_card.finish()
        self._show_page(self._embed_container)
        size = self._resize_embedded_ai(show=True)

        # Deferred resize passes for smooth layout sync
        QTimer.singleShot(60, self, self._resize_embedded_ai)
        QTimer.singleShot(200, self, self._resize_embedded_ai)
        return size

    def _resize_embedded_ai(self, show: Optional[bool] = None) -> Optional[tuple[int, int]]:
        """Resize the embedded Win32 window to match the Qt container."""
        if not self._ai_hwnd or not self._is_embedded or win32gui is None or win32con is None:
            return
        try:
            if not win32gui.IsWindow(int(self._ai_hwnd)):
                self._ai_hwnd = None
                return
            from main.qt.responsive import native_client_size
            w, h = native_client_size(self._embed_container, win32gui)

            should_show = self._embed_container.isVisible() and show is not False
            hwnd = int(self._ai_hwnd)
            applied = getattr(self, "_native_size", None)
            visible = bool(win32gui.IsWindowVisible(hwnd))
            if applied == (w, h) and visible == should_show:
                return w, h  # One drag repeats this call many times; leave the Assistant's process alone.
            # Posted, never waited on: a busy Assistant process must not stall the workspace.
            flags = win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE | 0x4000  # SWP_ASYNCWINDOWPOS
            if applied is None:
                flags |= win32con.SWP_FRAMECHANGED  # Once after embedding, for the new window styles.
            if should_show and not visible:
                # Only ShowWindow sends WM_SHOWWINDOW, which tells WinForms the form is visible.
                # Without it WebView2 keeps the page hidden: it never paints or reports ready.
                user32.ShowWindowAsync(hwnd, win32con.SW_SHOWNA)
            elif visible and not should_show:
                flags |= win32con.SWP_HIDEWINDOW

            # WinForms lays out its docked WebView2 control after the form is
            # resized. Chromium owns the sizes of its descendant windows.
            win32gui.SetWindowPos(hwnd, 0, 0, 0, w, h, flags)
            self._native_size = (w, h)
            return w, h
        except Exception:
            return None

    # ── Project Realignment ──────────────────────────────────────────────────
    def reset_for_project(self, new_project_dir: str) -> None:
        if self._is_active:
            restart, _ = self.retire_for_project_change()
            self.resume_project(new_project_dir, restart)

    def running_session_name(self):
        return self._agent.name if self._is_active and self._proc and self._proc.poll() is None else ""

    def retiring_sessions(self):
        self._retiring = pending_retirements(self._retiring)
        return tuple(self._retiring)

    def retire_for_project_change(self):
        restart = bool(self.running_session_name()) or self._restart_when_shown
        return restart, self._stop_ai()

    def resume_project(self, path, restart):
        if restart and self.isVisible():
            self._start_ai(path, check_network=False)
        elif restart:
            self._restart_when_shown = True
        elif self.isVisible():
            self.ensure_started()

    # ── Stop & Cleanup (Only on application exit) ────────────────────────────
    def _stop_ai(self):
        """Detach the view and retire its owned engine off the Qt thread."""
        self._embed_poll_timer.stop()
        self._ready_poll_timer.stop()
        self._is_ready = False
        self._view_phase = None
        if self._tool_session is not None:
            self._retiring.append(start_session_worker("MCU_CloseWindowsAssistant", self._tool_session.close))
            self._tool_session = None
        elif self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=1.0)
        self._proc = None
        if sys.platform != "win32":
            self._remove_legacy_ready_signal(self._get_sketch_dir())

        self._ai_hwnd = None
        self._is_embedded = False
        self._is_active = False
        self._update_restart()
        return self.retiring_sessions()

    @staticmethod
    def _remove_legacy_ready_signal(target_dir):
        target = Path(target_dir)
        for parent in (target, target / ".mcu_flasher_build_cache"):
            try:
                (parent / ".ai_ready_signal").unlink(missing_ok=True)
            except OSError:
                pass

    def shutdown(self):
        self._picker.close()
        return self._stop_ai()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)
