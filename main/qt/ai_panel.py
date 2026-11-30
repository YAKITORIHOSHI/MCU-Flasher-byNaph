#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.qt.ai_panel — AI Assistant Panel for MCU Flasher by Naph.

  • Opening it offers the list of assistants; only a choice starts one. The
    embedded page covers shell startup until the assistant itself paints.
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
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFrame, QMessageBox, QStackedWidget, QSizePolicy,
)

try:
    import win32gui
    import win32con
except ImportError:
    win32gui = None
    win32con = None

from main.core.ai_agents import DEFAULT_AGENT, agent as agent_spec, last_agent, remember_agent
from main.core.log_colors import glass_inks
from main.core.theme import Theme, get_palette
from main.platforms.session_retirement import pending_retirements, start_session_worker
from main.qt.agent_chooser import AgentChooser
from main.qt.agent_picker import AgentPicker
from main.qt.assistant_loader import (AssistantLoader, restart_controls, set_restart_visible, style_restart_controls,
                                      switch_control)
from main.qt.theme import glass_tokens

_this_file = Path(__file__).resolve()
_project_root = _this_file.parent.parent.parent
# After this long Qt shows the embedded page, whose own cover stays up until OpenCode paints.
_READY_POLLS_BEFORE_PAGE = 120
_READY_POLLS_AFTER_PAGE = 300


from main.qt.icons import IconLabel as QLabel

from main.qt.icons import ActionButton as QPushButton

class _AIEmbedContainer(QWidget):
    """Native window embedding container with automatic geometry synchronization."""

    def __init__(self, panel: "AIPanel", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._panel = panel
        self.setProperty("mcuForeignInput", True)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setMinimumWidth(80)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        from main.qt.responsive import EmbeddedGeometryWatcher
        self._geometry_watcher = EmbeddedGeometryWatcher(self, panel._resize_embedded_ai)


class AIPanel(QWidget):
    """
    Side panel for the AI Assistant.
    Hosts the native pywebview + xterm + ConPTY window inside Qt via Win32 embedding.
    """

    def __init__(self, backend=None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._backend = backend
        self._tool_session = None
        self._retiring = []
        self._proc: Optional[subprocess.Popen] = None
        self._is_active = False
        self._is_embedded = False
        self._is_ready = False
        self._view_phase = None
        self._ai_hwnd: Optional[int] = None
        self._agent = agent_spec(DEFAULT_AGENT)
        self._badge = ("info", "Ready", "TEXT_DIM")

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
        self._stack = QStackedWidget(self)

        # 1. Loading View (Active while launching, attaching, or realigning)
        # The page owns "Show startup output": before it appears there is nothing to show.
        self._loader_card = AssistantLoader(can_reveal=False)
        self._load_title, self._load_sub = self._loader_card.title, self._loader_card.status
        self._loader_card.show_idle("Open the assistant to start it in this project.")
        self._loader_card.retry_requested.connect(self._retry)
        self._stack.addWidget(self._loader_card)

        # 2. Native Embedding Container View
        self._embed_container = _AIEmbedContainer(self)
        self._stack.addWidget(self._embed_container)

        # 3. The list of assistants, shown whenever none is running
        self._chooser = AgentChooser(self)
        self._picker = AgentPicker(self._chooser, self)
        self._picker.chosen.connect(self.start_agent)
        self._stack.addWidget(self._chooser)

        self._stack.setCurrentWidget(self._loader_card)
        main_layout.addWidget(self._stack, stretch=1)

    def apply_theme(self, mode: str) -> None:
        self._theme = mode
        palette = get_palette(mode)
        self._header.setStyleSheet("QFrame#opencode-header { background: transparent; border: none; }")
        self._title_lbl.setStyleSheet(f"color: {glass_inks(mode)['system']}; font-size: 11px; font-weight: 700;")
        self._embed_container.setStyleSheet(f"background: {palette['BG_DARKEST']};")
        self._loader_card.apply_theme(mode)
        self._chooser.apply_theme(mode)
        style_restart_controls(self._restart_divider, self._btn_restart, mode, self._btn_switch)
        self._set_badge(*self._badge)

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

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._resize_embedded_ai(show=False)

    def set_responsive_width(self, width: int) -> None:
        self._status_badge.setVisible(width >= 180)
        self._update_restart()
        if hasattr(self, "_title_lbl") and self._title_lbl:
            name = self._agent.name.upper() if self._is_active else ""
            self._title_lbl.set_icon("ai")
            if width >= 400:
                self._title_lbl.setText(f"{name} AI ASSISTANT".strip())
            elif width >= 290:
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
            try:
                from src.modules.downloader import check_internet_connection as dl_check
                return dl_check()
            except Exception:
                pass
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
        if self._stack.currentWidget() is not self._chooser:
            self._chooser.select(last_agent())
            self._stack.setCurrentWidget(self._chooser)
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

    def _start_ai(self, project_dir=None, *, check_network=True) -> None:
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

        self._sync_project_hardware_state(target_dir)

        # Remove any stale ready signal from previous session
        if sys.platform != "win32":
            self._remove_legacy_ready_signal(target_dir)

        # Update UI to loading state
        self._is_ready = False
        self._view_phase = None
        self._ready_poll_timer.stop()
        self._ready_poll_attempts = 0
        self._ready_poll_timer.setInterval(100)
        self._stack.setCurrentWidget(self._loader_card)
        self._set_badge("time", "Starting…", "TEXT_DIM")
        self._loader_card.show_progress("Preparing the terminal…", 0)

        try:
            cmd = self._launch_command(target_dir)
            if sys.platform == "win32":
                from src.modules.windows_tool_session import WindowsToolSession
                self._tool_session = WindowsToolSession()
                self._proc = self._tool_session.start(cmd, cwd=str(_project_root))
            else:
                self._proc = subprocess.Popen(cmd, cwd=str(_project_root))
            self._is_active = True
            self.set_responsive_width(self.width())
            self._update_restart()
            self._poll_attempts = 0
            self._loader_card.show_progress("Starting a session…", 1)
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
        from src.modules.windows_tool_session import owned_tool_window
        hwnd = owned_tool_window(self._proc, "MCU Flash GUI - OpenCode AI Assistant")
        if not hwnd:
            if self._poll_attempts > 240:  # ~15 seconds timeout
                self._assistant_start_failed("The assistant's window did not appear in time.")
            return

        self._embed_poll_timer.stop()
        # Embed the window into the container in the background, but keep it hidden
        self._embed_ai_hwnd(hwnd)
        if not self._is_embedded:
            self._assistant_start_failed("Windows could not attach the assistant's view to this workspace.")
            return

        # The page will take over the loading display once its terminal is initialized.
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
        self._stack.setCurrentWidget(self._loader_card)
        self._set_badge("stop", "Stopped", "RED")
        self._loader_card.show_error(f"{self._agent.name} stopped", message)

    def _embed_ai_hwnd(self, hwnd: int) -> None:
        """Reparent the native pywebview window into the Qt container."""
        if win32gui is None or win32con is None:
            return

        try:
            container_hwnd = int(self._embed_container.winId())

            # Strip caption/borders to embed as child control
            style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
            style &= ~(win32con.WS_CAPTION | win32con.WS_THICKFRAME |
                       win32con.WS_MINIMIZEBOX | win32con.WS_MAXIMIZEBOX |
                       win32con.WS_SYSMENU | win32con.WS_POPUP | win32con.WS_BORDER)
            style |= win32con.WS_CHILD
            win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)

            ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            ex_style &= ~(win32con.WS_EX_DLGMODALFRAME | win32con.WS_EX_APPWINDOW |
                          win32con.WS_EX_WINDOWEDGE | win32con.WS_EX_CLIENTEDGE)
            ex_style |= win32con.WS_EX_TOOLWINDOW
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex_style)

            win32gui.SetParent(hwnd, container_hwnd)
            self._ai_hwnd = hwnd
            self._is_embedded = True

            if not self._is_ready:
                # Keep the window hidden until its own loading cover is initialized.
                win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
                self._resize_embedded_ai(show=False)
                self._stack.setCurrentWidget(self._loader_card)
            else:
                self._stack.setCurrentWidget(self._embed_container)
                self._resize_embedded_ai(show=True)
                self._loader_card.finish()
                self._set_badge("connected", "Active", "GREEN")
        except Exception as e:
            print(f"[MCU Flasher] Error embedding AI window: {e}")

    def _poll_for_ai_readiness(self) -> None:
        """Show an initialized page early and keep the badge tied to CLI readiness."""
        self._ready_poll_attempts += 1

        # If the background process died, stop and show error
        if self._proc and self._proc.poll() is not None:
            self._assistant_start_failed("The assistant process ended unexpectedly.")
            return

        if self._tool_session:
            self._poll_tool_view(self._tool_session.directory)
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

    def _poll_tool_view(self, directory: Path) -> None:
        error = directory / "error.txt"
        try:
            if error.is_file():
                self._assistant_start_failed(error.read_text(encoding="utf-8"))
                return
            state = json.loads((directory / "view.json").read_text(encoding="utf-8"))
            phase = state.get("phase") if isinstance(state, dict) else None
        except (OSError, ValueError):
            phase = None

        if phase in ("page", "loading", "ready") and phase != self._view_phase:
            size = None
            if not self._is_ready:
                size = self._reveal_embedded_view()
            elif phase == "page":
                size = self._resize_embedded_ai(show=True)
            if phase == "page":
                try:
                    # The renderer can receive this before WebView2 applies the native resize.
                    (directory / "embedded").write_text(json.dumps(size or (0, 0)), encoding="utf-8")
                except OSError as exc:
                    self._assistant_start_failed(f"The terminal view could not start: {exc}")
                    return
            self._view_phase = phase
            if phase == "ready":
                self._set_badge("connected", "Active", "GREEN")
                self._ready_poll_timer.setInterval(1000)
            else:
                self._set_badge("time", "Loading…", "TEXT_DIM")
                self._ready_poll_timer.setInterval(100)
        elif not self._is_ready and self._ready_poll_attempts >= _READY_POLLS_BEFORE_PAGE:
            # Let the page show its connection failure or its slow-start help.
            self._reveal_embedded_view()

    def _reveal_embedded_view(self) -> Optional[tuple[int, int]]:
        self._is_ready = True
        self._loader_card.finish()
        self._stack.setCurrentWidget(self._embed_container)
        size = self._resize_embedded_ai(show=True)

        # Deferred resize passes for smooth layout sync
        QTimer.singleShot(60, lambda: self._resize_embedded_ai(show=True))
        QTimer.singleShot(200, lambda: self._resize_embedded_ai(show=True))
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

            should_show = self.isVisible() and self._is_ready and show is not False
            flags = win32con.SWP_FRAMECHANGED | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
            if should_show:
                flags |= win32con.SWP_SHOWWINDOW
            else:
                flags |= win32con.SWP_HIDEWINDOW

            hwnd = int(self._ai_hwnd)
            win32gui.SetWindowPos(hwnd, 0, 0, 0, w, h, flags)

            def _enum_child(c_hwnd, _):
                try:
                    win32gui.SetWindowPos(c_hwnd, 0, 0, 0, w, h, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
                except Exception:
                    pass
                return True

            try:
                win32gui.EnumChildWindows(hwnd, _enum_child, None)
            except Exception:
                pass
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
        restart = bool(self.running_session_name() and self.isVisible())
        return restart, self._stop_ai()

    def resume_project(self, path, restart):
        if restart and self.isVisible():
            self._start_ai(path, check_network=False)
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
