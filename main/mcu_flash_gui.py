#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.mcu_flash_gui — PySide6 GUI Entry Point for MCU Flasher.
Boots the native Qt desktop application powered by Python and PySide6.
"""
from __future__ import annotations

import sys
import os
import ctypes
import traceback
from pathlib import Path
from typing import Optional, Any

# ── Path hierarchy ────────────────────────────────────────────────────────────
_this_file = Path(__file__).resolve()
_project_root = _this_file.parent.parent if _this_file.parent.name == "main" else _this_file.parent
_modules_path = _project_root / "src" / "modules"
_main_path    = _project_root / "main"

_env_site     = _project_root / "env" / "Lib" / "site-packages"

for _p in (_project_root, _modules_path, _main_path):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

if sys.platform == "win32" and _env_site.is_dir() and str(_env_site) not in sys.path:
    sys.path.insert(0, str(_env_site))

from src.modules.startup_timing import mark as _startup_mark
from src.modules.ubuntu_release import enforce_supported_ubuntu
if not enforce_supported_ubuntu():
    raise SystemExit(1)

from src.modules.runtime_resources import (
    enforce_minimum_cpu_requirement,
    configure_webengine_environment,
)

if not enforce_minimum_cpu_requirement():
    raise SystemExit(1)
configure_webengine_environment()

# Strict enforcement: NEVER run under desktop/system Python
from src.modules.private_python_guard import enforce_private_python
enforce_private_python()

if sys.platform.startswith("linux"):
    from direct.ubuntu.preflight import check_qt_python_compatibility
    try:
        check_qt_python_compatibility()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc

from src.modules.offline_runtime import activate
from src.modules.offline_mode import offline_enabled
activate(offline_enabled())

# Hide background subprocess consoles on Windows
if sys.platform == "win32":
    try:
        from win_subprocess_hide import install as _install_subprocess_hide, install_venv_site_hook as _install_site_hook
        _install_subprocess_hide()
        _install_site_hook(_project_root)
    except Exception:
        pass

SCRIPT_DIR = _project_root

from main.core.constants import is_application_codebase_dir
from main.core.config import (
    find_project_window, focus_project_window,
    set_instance_hwnd, set_active_sketch_dir,
    clean_instance_config,
)

# ── Crash Detection & Session Tracking ────────────────────────────────────────
try:
    from src.modules.crash_detector import (
        mark_session_started,
        mark_session_clean_exit,
        record_crash_event,
        install_crash_tracking,
    )
except ImportError:
    try:
        from crash_detector import (
            mark_session_started,
            mark_session_clean_exit,
            record_crash_event,
            install_crash_tracking,
        )
    except ImportError:
        def mark_session_started(pid: int | None = None) -> None: pass
        def mark_session_clean_exit(pid: int | None = None) -> None: pass
        def record_crash_event(*args: Any, **kwargs: Any) -> None: pass
        def install_crash_tracking(*args: Any, **kwargs: Any) -> None: pass

install_crash_tracking(SCRIPT_DIR)
from main.web_bridge import MCUWebBackendAPI

# ── PySide6 GUI Components ───────────────────────────────────────────────────
try:
    # pyrefly: ignore [missing-import]
    from PySide6.QtCore import QTimer
    # pyrefly: ignore [missing-import]
    from PySide6.QtGui import QIcon, QFont
    # pyrefly: ignore [missing-import]
    from PySide6.QtWidgets import QApplication, QDialog
    from main.qt.signals import signals as _global_signals
    from main.qt.main_window import MCUMainWindow
    from main.qt.project_dialog import ProjectDialog
    from main.qt.theme import register_fonts, build_stylesheet, install_no_focus_lines
    # WebEngine too: a missing piece of it must reach the repair offer, not the crash dialog.
    from main.qt.sketch_tools.browser import register_preview_scheme
    _PYSIDE6_AVAILABLE = True
except ImportError:
    QTimer = None  # type: ignore
    QIcon = None  # type: ignore
    QApplication = None  # type: ignore
    QDialog = None  # type: ignore
    _global_signals = None  # type: ignore
    MCUMainWindow = None  # type: ignore
    ProjectDialog = None  # type: ignore
    register_fonts = None  # type: ignore
    build_stylesheet = None  # type: ignore
    install_no_focus_lines = None  # type: ignore
    _PYSIDE6_AVAILABLE = False


_enforce_minimum_cpu_requirement = enforce_minimum_cpu_requirement
_startup_mark("modules_imported")


def _configure_windows_environment() -> None:
    """Set high-DPI scaling, Per-Monitor V2 DPI awareness, and Windows taskbar application grouping."""
    if sys.platform != "win32":
        return
    try:
        # Qt 6 handles DPI scaling natively; set env vars before QApplication is created.
        os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
        os.environ.setdefault("QT_SCALE_FACTOR_ROUNDING_POLICY", "PassThrough")
    except Exception:
        pass
    try:
        # Declare Windows Per-Monitor V2 DPI awareness to prevent virtualization and ensure
        # synchronized pixel scaling across mixed-DPI monitors and child Win32 HWNDs.
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if not ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            try:
                # PROCESS_PER_MONITOR_DPI_AWARE = 2
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("naph.mcuflasher.gui.v3")
    except Exception:
        pass
    try:
        # Update checks, board downloads and AI tools reach GitHub, whose root a
        # fresh Windows only fetches when a Windows program asks for it.
        from src.modules.https_trust import ensure_https_trust
        ensure_https_trust()
    except Exception:
        pass


def main() -> int:
    """Main application entry point."""
    if not _enforce_minimum_cpu_requirement():
        return 1

    _configure_windows_environment()

    # ── Multi-instance support (Arduino IDE pattern) ──────────────────────────
    # Multiple windows are allowed to run concurrently. Per-project isolation
    # ensures an active sketch can only be open in one window at a time.

    cycle_collector = None
    try:
        mark_session_started(os.getpid())

        # Global exception hook to catch uncaught background and UI exceptions
        _orig_excepthook = sys.excepthook
        def _crash_excepthook(exc_type, exc_val, exc_tb):
            try:
                tb_str = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
                record_crash_event(
                    crash_type="unhandled_python_exception",
                    details=tb_str,
                    exc_type=getattr(exc_type, "__name__", "Exception"),
                    pid=os.getpid(),
                )
            except Exception:
                pass
            _orig_excepthook(exc_type, exc_val, exc_tb)
        sys.excepthook = _crash_excepthook

        # ── PySide6 availability check ────────────────────────────────────────
        if not _PYSIDE6_AVAILABLE or QApplication is None:
            record_crash_event("missing_dependency", "PySide6 is not installed", exc_type="ImportError", pid=os.getpid())
            if sys.platform == "win32":
                # Repair belongs to the Bootstrap window; offer it instead of a dead end.
                prompt = ("MCU Flasher's Qt runtime (PySide6) is missing or damaged.\n\n"
                          "Choose OK to repair it now in the Bootstrap window.")
                try:
                    if ctypes.windll.user32.MessageBoxW(0, prompt, "MCU Flasher — Repair needed", 0x31) == 1:
                        import subprocess
                        subprocess.Popen(["wscript.exe", str(_project_root / "direct" / "runThisOnWindows.vbs"), "--repair"],
                                         cwd=str(_project_root))
                except Exception as exc:
                    print(f"MCU Flasher could not start Bootstrap repair: {exc}", file=sys.stderr)
                return 1
            msg = (
                "MCU Flasher error: PySide6 is not installed.\n\n"
                + "Run python3 direct/ubuntu/setup.py to repair dependencies."
            )
            print(msg, file=sys.stderr)
            return 1

        from src.modules.offline_mode import startup_ready
        from src.modules.offline_runtime import bootstrap_instruction
        from main.core.toolchain import _get_safe_platformio_core_dir
        if not startup_ready(_get_safe_platformio_core_dir(_project_root)):
            print(bootstrap_instruction("Bootstrap preparation is incomplete for the selected mode"), file=sys.stderr)
            return 1
        _startup_mark("packages_checked")

        # ── Qt Application ────────────────────────────────────────────────────
        from main.qt.interface_size import prepare_interface_size, settle_interface_size
        interface_factor = prepare_interface_size()
        register_preview_scheme()
        app = QApplication.instance() or QApplication(sys.argv)
        from main.qt.window_frame import frame_message_boxes
        frame_message_boxes()
        settle_interface_size(app, interface_factor)
        _startup_mark("qapplication")
        from main.qt.garbage_collection import install_gui_garbage_collector
        cycle_collector = install_gui_garbage_collector(app)
        app.setApplicationName("MCU Flasher by Naph")
        app.setOrganizationName("Naph")
        app.setApplicationVersion("3.0")
        if sys.platform.startswith("linux"):
            # Match the registered launcher for Wayland/dock app association.
            app.setDesktopFileName("mcu-flasher")
        if sys.platform == "win32":
            try:
                ctypes.windll.user32.AllowSetForegroundWindow(-1)
            except Exception:
                pass

        # ── Fonts & Global Stylesheet ─────────────────────────────────────────
        from main.core.config import get_theme_mode
        from main.core.theme import Theme
        active_theme = get_theme_mode()
        Theme.apply_theme(active_theme)
        register_fonts()
        install_no_focus_lines(app)
        if QFont:
            app_font = QFont("Montserrat", 10)
            app_font.setStyleHint(QFont.StyleHint.SansSerif)
            app.setFont(app_font)
        app.setStyleSheet(build_stylesheet(active_theme))
        app.setProperty("mcuAppliedTheme", active_theme)

        # ── Application icon ──────────────────────────────────────────────────
        icon_path = SCRIPT_DIR / "src" / "assets" / "mcu_icon.ico"
        if icon_path.exists():
            app.setWindowIcon(QIcon(str(icon_path)))

        # ── Create backend ────────────────────────────────────────────────────
        api = MCUWebBackendAPI()

        # ── Handle project command-line argument or startup selector ──────────
        from main.core.cloud_folders import current, organize_downloads
        proj_arg: Optional[str] = None
        if "--project" in sys.argv:
            try:
                idx = sys.argv.index("--project")
                if idx + 1 < len(sys.argv):
                    candidate = Path(current(sys.argv[idx + 1])).resolve()
                    if not is_application_codebase_dir(candidate):
                        proj_arg = str(candidate)
            except Exception:
                pass
        if not proj_arg:
            for arg in sys.argv[1:]:
                if not arg.startswith("-"):
                    candidate = Path(current(arg)).resolve()
                    if candidate.exists() and not is_application_codebase_dir(candidate):
                        proj_arg = str(candidate)
                        break

        requested_project = proj_arg
        project_error = ""
        esp_idf_required = False
        if proj_arg:
            try:
                candidate = Path(proj_arg).resolve()
                if is_application_codebase_dir(candidate):
                    proj_arg = None
                else:
                    target_dir = candidate.parent if candidate.is_file() else candidate
                    # Arduino IDE behavior: if project is already active in another window, focus it and exit
                    owner = find_project_window(target_dir)
                    if owner and owner.get("pid") != os.getpid():
                        focus_project_window(owner.get("hwnd", 0), owner.get("pid", 0))
                        mark_session_clean_exit(os.getpid())
                        return 0

                    if candidate.is_file():
                        if not is_application_codebase_dir(candidate.parent):
                            opened = api.open_project(str(candidate.parent), active_file=str(candidate))
                            if not opened.get("success"):
                                if opened.get("already_open"):
                                    mark_session_clean_exit(os.getpid())
                                    return 0
                                project_error = opened.get("error", "")
                                esp_idf_required = opened.get("esp_idf_required", False)
                                proj_arg = None
                        else:
                            proj_arg = None
                    elif candidate.is_dir():
                        opened = api.open_project(str(candidate))
                        if not opened.get("success"):
                            if opened.get("already_open"):
                                mark_session_clean_exit(os.getpid())
                                return 0
                            project_error = opened.get("error", "")
                            esp_idf_required = opened.get("esp_idf_required", False)
                            proj_arg = None
                    else:
                        proj_arg = None
            except Exception:
                proj_arg = None
        if not proj_arg:
            organize_downloads()  # sketches and simulator projects have folders of their own in the Cloud folder
            # Show Project Selector dialog before showing the main window
            dlg = ProjectDialog(backend=api)
            if project_error:
                dlg.show_open_problem(project_error, requested_project or "")
            dlg.show()
            if esp_idf_required:
                QTimer.singleShot(0, dlg, dlg.offer_esp_idf_setup)
            dlg.raise_()
            dlg.activateWindow()
            if sys.platform == "win32":
                try:
                    hwnd = int(dlg.winId())
                    if hwnd:
                        set_instance_hwnd(hwnd)
                        focus_project_window(hwnd)
                except Exception:
                    pass

            def _assert_dlg_foreground():
                if not dlg.isHidden():
                    dlg.raise_()
                    dlg.activateWindow()
                    if sys.platform == "win32":
                        try:
                            hwnd = int(dlg.winId())
                            if hwnd:
                                focus_project_window(hwnd)
                        except Exception:
                            pass

            if QTimer is not None:
                QTimer.singleShot(0, dlg, _assert_dlg_foreground)
                QTimer.singleShot(50, dlg, _assert_dlg_foreground)
                QTimer.singleShot(150, dlg, _assert_dlg_foreground)
                QTimer.singleShot(350, dlg, _assert_dlg_foreground)

            try:
                selected = dlg.exec() == QDialog.DialogCode.Accepted and api.sketch_dir_path
            finally:
                dlg.deleteLater()
            if not selected:
                # User cancelled project selection -> clean exit
                mark_session_clean_exit(os.getpid())
                return 0

        # ── Main window ───────────────────────────────────────────────────────
        _startup_mark("project_selected")
        window = MCUMainWindow(backend=api)
        _startup_mark("window_built")
        window.show()
        _startup_mark("window_shown")
        try:
            from main.qt.stall_watch import StallWatch
            window._stall_watch = StallWatch(window)  # Notes where a busy window was stuck.
        except Exception:
            pass
        if sys.platform != "win32":
            from main.qt.project_activation import install_activation_server
            window._activation_server = install_activation_server(window)
        window.raise_()
        window.activateWindow()
        if sys.platform == "win32":
            try:
                hwnd = int(window.winId())
                if hwnd:
                    set_instance_hwnd(hwnd)
                    api._hwnd = hwnd
                    if api.sketch_dir_path:
                        set_active_sketch_dir(str(api.sketch_dir_path), hwnd=hwnd)
                    focus_project_window(hwnd)
            except Exception:
                pass

        def _assert_main_foreground():
            if window.isVisible():
                window.raise_()
                window.activateWindow()
                if sys.platform == "win32":
                    try:
                        hwnd = int(window.winId())
                        if hwnd:
                            focus_project_window(hwnd)
                    except Exception:
                        pass

        if QTimer is not None:
            QTimer.singleShot(0, _assert_main_foreground)
            QTimer.singleShot(50, _assert_main_foreground)
            QTimer.singleShot(150, _assert_main_foreground)
            QTimer.singleShot(350, _assert_main_foreground)

        # ── Event loop ────────────────────────────────────────────────────────
        ret = app.exec()
        if ret == 0:
            mark_session_clean_exit(os.getpid())
        return ret

    except Exception as e:
        err_msg = traceback.format_exc()
        try:
            record_crash_event(
                crash_type="startup_exception",
                details=err_msg,
                exc_type=type(e).__name__,
                pid=os.getpid(),
            )
        except Exception:
            pass

        crash_log = SCRIPT_DIR / "logs" / "gui_crash.log"
        try:
            crash_log.parent.mkdir(parents=True, exist_ok=True)
            crash_log.write_text(err_msg, encoding="utf-8")
        except Exception:
            pass

        if sys.platform == "win32":
            try:
                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"MCU Flasher crashed before it could start.\n\n{err_msg[:800]}\n\nLog: {crash_log}",
                    "MCU Flasher — Crash",
                    0x10,
                )
            except Exception:
                pass
        print(err_msg, file=sys.stderr)
        return 1
    finally:
        if cycle_collector is not None:
            cycle_collector.stop()
        clean_instance_config()


if __name__ == "__main__":
    sys.exit(main())
