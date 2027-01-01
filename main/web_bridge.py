#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MCU Flasher by Naph — Web Architecture Bridge (Python Backend)
Provides the unified, thread-safe backend engine and JS-RPC bridge for the HTML/Web UI.
"""
from __future__ import annotations

import sys
import os
import time
import json
import re
import shutil
import threading
import subprocess
import hashlib
import textwrap
import queue
from contextlib import nullcontext
from datetime import datetime
from uuid import uuid4
from pathlib import Path
from typing import Any, Optional

# Add project root and modules to sys.path
_this_file = Path(__file__).resolve()
_project_root = _this_file.parent.parent if _this_file.parent.name == "main" else _this_file.parent
_modules_path = _project_root / "src" / "modules"
_main_path = _project_root / "main"

for _p in (_project_root, _modules_path, _main_path):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from src.modules.package_jobs import PackageStoreBusy, guarded_package_operation, package_store_lease, package_core_directory
from src.modules.platformio_build_env import (
    ANDROID_PLAN_TOKEN, RUN_OPTIONS as PLATFORMIO_RUN_OPTIONS, build_environment,
    clear_object_cache, prune_object_cache,
)
from main.core.project_scaffold import create_project_scaffold
from main.core.ota import is_network_port
from main.core.ghost_sketch import (
    create_ghost_project_path, discard_ghost_project_path, ghost_project_language,
    is_ghost_project, promote_ghost_project, sketch_name_problem,
)
from main.core.sketch_project import (
    ARDUINO, ARDUINO_SOURCES, MICROPYTHON, MICROPYTHON_SOURCES, inspect_sketch_root,
)
from src.modules.micropython_tools import ensure_project_venv


def _system_documents_directory() -> Path:
    """Return the OS Documents root used by the project picker."""
    try:
        from PySide6.QtCore import QStandardPaths
        location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        if location:
            return Path(location).expanduser().resolve()
    except Exception:
        pass
    try:
        return (Path.home() / "Documents").resolve()
    except (OSError, RuntimeError):
        return Path.home() / "Documents"


def _paths_refer_to_same_location(first: Path, second: Path) -> bool:
    """Compare project paths without requiring a working network share."""
    try:
        return first.resolve() == second.resolve()
    except (OSError, RuntimeError):
        return os.path.normcase(os.path.abspath(str(first))) == os.path.normcase(os.path.abspath(str(second)))


def _iter_process_output(process, stop_requested, stop_process, on_silence,
                         *, poll_interval: float = 0.2,
                         notice_after: float = 15.0,
                         notice_every: float = 20.0, on_poll=None):
    """Yield child output without blocking cancellation or quiet-build reporting.

    A reader thread drains the pipe into a bounded queue. The operation worker
    polls that queue, so a quiet build scan or bootloader handoff cannot trap
    the operation worker inside ``readline()`` and delay Stop or status updates.
    """
    stdout = getattr(process, "stdout", None)
    if stdout is None:
        return

    records: queue.Queue = queue.Queue(maxsize=256)
    finished = threading.Event()
    abandoned = threading.Event()
    sentinel = object()

    def _publish(record):
        while not abandoned.is_set():
            try:
                records.put(record, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    def _read_pipe():
        try:
            for output_line in iter(lambda: stdout.readline(8192), ""):
                # A consumer failure can occur while the programmer is writing.
                # Continue draining this pipe after abandonment so it can exit.
                _publish(("line", output_line))
        except Exception as exc:
            _publish(("error", exc))
        finally:
            _publish(("eof", sentinel))
            finished.set()

    killed_for_stop = False

    def _poll_operation():
        nonlocal killed_for_stop
        if on_poll is not None:
            on_poll()
        if stop_requested() and not killed_for_stop:
            killed_for_stop = True
            try:
                stop_process()
            except Exception:
                pass

    reader = threading.Thread(target=_read_pipe, name="MCU_BuildOutputReader", daemon=True)
    try:
        reader.start()
    except Exception:
        from main.core.process_drain import finish_with_output_drain
        finish_with_output_drain(process, on_poll=_poll_operation)
        raise
    last_output = time.monotonic()
    next_notice = last_output + max(0.1, float(notice_after))
    try:
        while True:
            _poll_operation()

            try:
                kind, value = records.get(timeout=max(0.02, float(poll_interval)))
            except queue.Empty:
                now = time.monotonic()
                if finished.is_set() and records.empty():
                    break
                if now >= next_notice:
                    try:
                        on_silence(max(1, int(now - last_output)))
                    except Exception:
                        pass
                    next_notice = now + max(1.0, float(notice_every))
                continue

            if kind == "eof" and value is sentinel:
                break
            if kind == "error":
                raise value
            last_output = time.monotonic()
            # The notice reports silence, so each line restarts its wait.
            next_notice = last_output + max(0.1, float(notice_after))
            yield value
    finally:
        # Early consumer exit must not strand a reader on a full queue.
        abandoned.set()
        reader.join(timeout=0.25)
        if not reader.is_alive() and process.poll() is None:
            from main.core.process_drain import finish_with_output_drain
            finish_with_output_drain(process, on_poll=_poll_operation)


def _classify_platformio_upload_line(raw_line: str) -> tuple[str, str | None]:
    """Keep upload diagnostics/results while suppressing PlatformIO scan chatter."""
    line_clean = raw_line.rstrip("\r\n")
    low = line_clean.lower()
    outcome = re.search(r"=+\s*\[(SUCCESS|FAILED)\]\s*Took\s*([\d.]+)\s*seconds", line_clean, re.IGNORECASE)
    if outcome:
        return "outcome", outcome.group(1).upper()

    has_diagnostic = bool(re.search(
        r"\b(?:fatal\s+error|error|warning|failed|failure|exception)\b", low
    ))
    stripped = line_clean.strip()
    scan_line = stripped.lower()
    if not has_diagnostic and (
            scan_line.startswith((
                "platform:", "hardware:", "packages:", "configuration:", "sdk:", "embedded:",
                "compiling ", "archiving ", "linking ", "building ", "retrieving ",
                "checking size", "retrieved ", "converting ", "ldf:", "ldf modes:",
                "scanning dependencies", "dependency graph", "|--", "|   ",
                "processing ",
            ))
            or re.match(r"^found\s+\d+\s+compatible\s+(?:libraries|library)\b", scan_line)
        or "from cache" in low
        or re.match(r"^\s+-\s+\S+\s+@\s+", line_clean)
        or any(phrase in low for phrase in (
            "verbose mode can be enabled", "building in release mode",
            "advanced memory usage", "platformio home",
        ))
        or stripped.startswith(("---", "==="))
    ):
        return "suppress", None

    if not has_diagnostic and (
        any(phrase in low for phrase in (
            "looking for ", "check our library registry", "* cli  >", "* web  >",
            "if you like platformio", "star it on github", "follow us on linkedin",
            "try platformio ide", "please wait while upgrading", "successfully upgraded",
        ))
        or stripped.startswith("*****")
        or stripped == "*"
    ):
        return "suppress", None

    return "show", None


def _platformio_upload_write_started(raw_line: str) -> bool:
    """Conservatively recognize programmer output that means flash writes began."""
    low = raw_line.lower()
    return bool(re.search(
        r"\b(?:erasing|erase(?:\s+flash)?|writing\s+(?:at|to|flash|memory)|"
        r"programming\s+(?:flash|memory)|flashing|downloading\s+element\s+to\s+address)\b"
        r"|\bwriting\s*\||\bwill\s+be\s+erased\b",
        low,
    ))

import serial
import serial.tools.list_ports
import psutil

from main.core.constants import (
    is_application_codebase_dir, MAX_BAUD_RATE, VALID_BAUD_RATES, DEFAULT_UPLOAD_SPEED, esp_upload_speed,
    SCRIPT_DIR, board_reset_capabilities, default_monitor_baud,
)
from main.core.config import (
    load_gui_config, save_gui_config, load_recent_projects, add_recent_project, replace_recent_project,
    load_recent_boards, add_recent_board, get_theme_mode,
    _try_acquire_reset_cache_lock, _release_reset_cache_lock, port_occupied_owner,
    claim_serial_port, port_owner_window, annotate_port_owners, get_occupied_ports, remember_port_board,
    get_remembered_board_for_port,
    _load_raw_config, _save_raw_config,
    find_project_window, focus_project_window, set_active_sketch_dir,
    get_project_remembered_board, set_project_remembered_board,
    get_reset_on_baud_change,
)
from main.core.file_utils import (
    get_sketch_files_fast, ensure_file_writable, get_project_build_cache_root,
    ensure_hidden_read_first_md, hide_generated_directory, write_generated_text,
    hide_internal_project_metadata,
    get_project_root_source_files, robust_rmtree,
    is_unc_or_network_path, _unc_share_root, classify_platformio_failure,
    retry_transient_file_operation, write_source_text, project_source_path, is_network_storage,
    _is_mcu_generated_instruction_file, is_app_instruction_note,
)

# The sketch tabs show only these file types (".s" is .S, compared in lower case); MicroPython adds .py.
TAB_EXTENSIONS = frozenset({".ino", ".h", ".cpp", ".c", ".s", ".html", ".css", ".hpp", ".js", ".txt", ".md"})
MICROPYTHON_TAB_EXTENSIONS = TAB_EXTENSIONS | {".py"}


def is_sketch_tab_file(path: Path) -> bool:
    """Whether a sketch file gets an editor tab. AGENTS.md is always hidden, and a Markdown file shows only
    when the user wrote it: the app's generated instruction files never take a tab."""
    suffix = path.suffix.lower()
    if suffix not in MICROPYTHON_TAB_EXTENSIONS:
        return False
    return not is_app_instruction_note(path)


from main.core.toolchain import (
    find_pio_executable, _refresh_platformio_core_environment,
    get_optimal_compiler_jobs, _max_cpu_jobs,
    board_toolchain_ready, prepare_platformio_board_toolchain,
    ensure_scons_ready,
    _get_safe_platformio_core_dir,
)
from main.platforms import get_platform_backend
_HOST_RUNTIME = get_platform_backend()
from main.core.board_catalog import (
    SUPPORTED_BOARDS, _enrich_chip_features, _parse_esptool_write_progress,
    _parse_esptool_image_start, _parse_esptool_compressed, _parse_esptool_wrote,
    _strip_terminal_escapes,
)
from main.core.board_compat import (
    is_s3_board, normalized_board_flash_mode,
    normalized_board_memory_options, normalized_board_memory_type,
    _analyze_gpio_compatibility, _board_family, _format_compat_label,
    detect_board_compatibility,
)

try:
    from main.qt.signals import signals as _qt_signals_bus
except ImportError:
    _qt_signals_bus = None

if sys.platform == "win32":
    try:
        from win_subprocess_hide import install as _install_subprocess_hide, install_venv_site_hook as _install_site_hook
        _install_subprocess_hide()
        _install_site_hook(_project_root)
    except Exception:
        pass


class _SketchRAMCache:
    """High-performance process-wide in-memory cache for sketch sources, AST parsing, and baud rate detection.
    Prevents redundant disk I/O across frequent compile/upload cycles and Monaco editor RPCs.
    """
    def __init__(self):
        self._lock = threading.Lock()
        from src.modules.runtime_resources import performance_profile
        self._content_limit = 4_000_000 if performance_profile().constrained else 8_000_000
        self._content_chars = 0
        # path_str -> (st_size, st_mtime_ns, content_str)
        self._content_cache: dict[str, tuple[int, int, str]] = {}
        # path_str -> (st_size, st_mtime_ns, list_of_includes)
        self._includes_cache: dict[str, tuple[int, int, list[str]]] = {}
        # dir_str -> (hash_str, baud_rate_or_None)
        self._baud_cache: dict[str, tuple[str, Optional[str]]] = {}

    def get_content(self, path: Path, *, refresh: bool = False) -> Optional[str]:
        try:
            # Cache aliases separately; do not traverse junctions a second time
            # for every RPC after read_file has already validated the path.
            resolved = os.path.normcase(os.path.abspath(path))
            st = path.stat()
            with self._lock:
                if not refresh and resolved in self._content_cache:
                    size, mtime, content = self._content_cache[resolved]
                    if size == st.st_size and mtime == st.st_mtime_ns:
                        return content
            # Exact line endings, as saves write them and AI Review compares them: a CRLF file read
            # as LF made every AI edit of it look like a conflict with unsaved editor changes.
            with open(path, "r", encoding="utf-8", errors="replace", newline="") as stream:
                content = stream.read()
            with self._lock:
                self._cache_content(resolved, st.st_size, st.st_mtime_ns, content)
            return content
        except Exception:
            return None

    def set_content(self, path: Path, content: str) -> None:
        try:
            resolved = os.path.normcase(os.path.abspath(path))
            st = path.stat()
            with self._lock:
                self._cache_content(resolved, st.st_size, st.st_mtime_ns, content)
                self._includes_cache.pop(resolved, None)
        except Exception:
            pass

    def _cache_content(self, key, size, mtime, content):
        previous = self._content_cache.pop(key, None)
        if previous:
            self._content_chars -= len(previous[2])
        if len(content) > self._content_limit:
            return
        self._content_cache[key] = (size, mtime, content)
        self._content_chars += len(content)
        while self._content_chars > self._content_limit or len(self._content_cache) > 128:
            oldest = self._content_cache.pop(next(iter(self._content_cache)))
            self._content_chars -= len(oldest[2])

    def get_includes(self, path: Path, *, refresh: bool = False) -> list[str]:
        try:
            resolved = os.path.normcase(os.path.abspath(path))
            st = path.stat()
            with self._lock:
                if not refresh and resolved in self._includes_cache:
                    size, mtime, incs = self._includes_cache[resolved]
                    if size == st.st_size and mtime == st.st_mtime_ns:
                        return incs
            content = self.get_content(path, refresh=refresh) or ""
            detected: list[str] = []
            for m in re.finditer(r'#include\s*[<"]([^>"]+)[>"]', content):
                hdr = m.group(1).strip()
                if not hdr.endswith((".ino", ".c", ".cpp")):
                    detected.append(hdr)
            with self._lock:
                self._includes_cache[resolved] = (st.st_size, st.st_mtime_ns, detected)
                while len(self._includes_cache) > 128:
                    self._includes_cache.pop(next(iter(self._includes_cache)))
            return detected
        except Exception:
            return []

    def get_baud_rate(self, dir_path: Path, current_hash: str) -> tuple[bool, Optional[str]]:
        key = os.path.normcase(os.path.abspath(dir_path))
        with self._lock:
            if key in self._baud_cache:
                cached_hash, baud = self._baud_cache[key]
                if cached_hash == current_hash:
                    return True, baud
        return False, None

    def set_baud_rate(self, dir_path: Path, current_hash: str, baud: Optional[str]) -> None:
        key = os.path.normcase(os.path.abspath(dir_path))
        with self._lock:
            self._baud_cache[key] = (current_hash, baud)
            while len(self._baud_cache) > 64:
                self._baud_cache.pop(next(iter(self._baud_cache)))

    def invalidate(self, path: Optional[Path] = None) -> None:
        with self._lock:
            if path:
                resolved = os.path.normcase(os.path.abspath(path))
                previous = self._content_cache.pop(resolved, None)
                if previous:
                    self._content_chars -= len(previous[2])
                self._includes_cache.pop(resolved, None)
            else:
                self._content_cache.clear()
                self._content_chars = 0
                self._includes_cache.clear()
                self._baud_cache.clear()


_sketch_ram_cache = _SketchRAMCache()


def _editor_text_key(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def _text_digest(text: str) -> bytes:
    return hashlib.sha256(text.encode("utf-8", "replace")).digest()


def _note_editor_text(api, path: str | Path, text: str) -> None:
    """Remember which text on the disk the editor's buffer of ``path`` comes from."""
    vars(api).setdefault("_editor_texts", {})[_editor_text_key(path)] = _text_digest(text)


def _holds_unseen_edit(api, target: Path, previous: bytes) -> bool:
    """Whether the disk holds an AI edit that the editor's buffer of ``target`` does not come from.

    Files the app writes itself, or a change the watcher already knows, never block a save."""
    loaded = getattr(api, "_editor_texts", {}).get(_editor_text_key(target))
    text = previous.decode("utf-8", errors="replace")
    if loaded is None or loaded == _text_digest(text):
        return False
    manager, watcher = getattr(api, "ai_review_manager", None), getattr(api, "ai_watcher", None)
    return bool((manager and manager.has_pending_ai_edit(str(target)))
                or (watcher and not watcher.knows_text(target, text)))


def _rename_entry(source: Path, target: Path) -> None:
    """Rename ``source`` to ``target``, which must not exist except as ``source`` in other letter case."""
    from src.modules.file_access import rename_exclusive

    if target.exists() and source.name.casefold() == target.name.casefold() and source.samefile(target):
        intermediate = source.with_name(f".mcu-sketch-rename-{uuid4().hex}")
        rename_exclusive(source, intermediate)
        try:
            rename_exclusive(intermediate, target)
        except OSError:
            try:
                rename_exclusive(intermediate, source)
            except OSError as error:
                raise OSError(f"{source.name} is still at {intermediate}.") from error
            raise
    else:
        rename_exclusive(source, target)


class MCUWebBackendAPI:
    """
    Python backend controller exposed to JavaScript (pywebview) AND to the
    native PySide6 Qt UI via the Qt signal bus.

    The ``emit()`` method now dispatches to BOTH channels:
    - Qt signals  (``main.qt.signals.signals``) — always, for the Qt UI panels
    - pywebview evaluate_js — only when ``self._window`` is set (Monaco editor
      iframe still communicates via pywebview/QWebChannel)

    All existing call sites (``self.emit("event:name", payload)``) are
    unchanged — the routing is transparent to the callers.
    """

    # Selecting a port connects the Serial Monitor. Lite connects only on request.
    monitor_follows_port = True

    @property
    def is_busy(self) -> bool:
        return bool(getattr(self, "_hardware_busy", False)
                    or getattr(self, "_cloud_project_operation", False)
                    or getattr(self, "_ghost_project_operation", False))

    @is_busy.setter
    def is_busy(self, value: bool) -> None:
        self._hardware_busy = bool(value)

    @property
    def is_ghost_sketch(self) -> bool:
        """A flushed temporary project still needs an explicit permanent Save."""
        path = getattr(self, "sketch_dir_path", None)
        return bool(path and path == getattr(self, "_ghost_project_path", None))

    @property
    def is_micropython(self) -> bool:
        return getattr(self, "project_language", ARDUINO) == MICROPYTHON

    @property
    def project_source_extensions(self):
        return MICROPYTHON_SOURCES if self.is_micropython else ARDUINO_SOURCES

    @property
    def cloud_sketch_service(self):
        # Construction performs no network or keyring operations. The cloud
        # panel calls every storage/service operation from its worker.
        with self._lock:
            if getattr(self, "_cloud_sketch_service", None) is None:
                from main.core.cloud_sketch_service import CloudSketchService
                self._cloud_sketch_service = CloudSketchService()
            return self._cloud_sketch_service

    def refresh_cloud_project_link(self) -> None:
        """Read a small cloud link off the UI thread and discard old projects."""
        path = self.sketch_dir_path
        with self._lock:
            self._cloud_link_pending = path
            if getattr(self, "_cloud_link_worker_running", False):
                return
            self._cloud_link_worker_running = True

        def read_links():
            while True:
                with self._lock:
                    target = self._cloud_link_pending
                    self._cloud_link_pending = None
                try:
                    from main.core.cloud_sketch_service import read_project_link
                    link = read_project_link(target) if target else None
                except (OSError, ValueError, ImportError):
                    link = None
                with self._lock:
                    current = self.sketch_dir_path == target
                    if current:
                        self._cloud_project_link = link
                    again = self._cloud_link_pending is not None
                    if not again:
                        self._cloud_link_worker_running = False
                if current:
                    self.emit("project:cloud", {"path": str(target or ""), "link": link})
                if not again:
                    return

        try:
            threading.Thread(target=read_links, name="MCU_CloudLink", daemon=True).start()
        except Exception:
            with self._lock:
                self._cloud_link_worker_running = False
                self._cloud_link_pending = None
            self.emit("notification", {"title": "Cloud status", "type": "warning",
                      "message": "Cloud project status could not be loaded. Reopen the project to retry."})

    def __init__(self, window: Optional[Any] = None):
        self._window = window
        self._lock = threading.Lock()

        # Qt signal bus reference (bound on main thread)
        self._qt_signals: Optional[Any] = _qt_signals_bus

        # Bind a sketch only after explicit project selection or --project.
        # Remembered folders remain available through the Recent projects page.
        config = load_gui_config()
        self.sketch_dir_path: Optional[Path] = None
        self._ghost_project_path: Optional[Path] = None
        self.project_language = ARDUINO

        self.active_file_path: Optional[str] = None
        self.modified_files: dict[str, bool] = {}
        self._editor_texts: dict[str, bytes] = {}  # path -> digest of the disk text its editor buffer comes from
        self._cloud_project_link = None
        self._cloud_sketch_service = None
        self._cloud_project_operation = False

        # Hardware & Toolchain state — board and port always start empty on launch (stable reference)
        self.current_board = ""
        self._language_boards = {}  # This window's last board for each sketch language.
        frameworks_config = config.get("board_frameworks")
        self._board_frameworks = dict(frameworks_config) if isinstance(frameworks_config, dict) else {}
        self.current_port = ""
        # Only a listed ESP speed; an older release's 512000 returns to the default.
        self.upload_speed = esp_upload_speed(config.get("upload_speed", DEFAULT_UPLOAD_SPEED))
        self.skip_compile = False
        self.timestamp_enabled: bool = bool(config.get("timestamp_enabled", False))
        self.clear_console_on_action: bool = bool(config.get("clear_console_on_action", True))
        self.clear_serial_on_action: bool = bool(config.get("clear_serial_on_action", True))
        # Summarize runs of unreadable bytes instead of printing every one as \\xNN.
        self.serial_collapse_noise: bool = bool(config.get("serial_collapse_noise", True))
        self.reset_on_baud_change: bool = bool(get_reset_on_baud_change())
        try:
            raw_baud = int(config.get("baud_rate", 115200))
            self.current_baud = min(raw_baud, MAX_BAUD_RATE)
        except Exception:
            self.current_baud = 115200
        self.is_busy = False
        self.active_operation: Optional[str] = None
        self._current_op_phase: Optional[str] = None
        self._active_board_name: Optional[str] = None
        self._active_board_info: dict[str, Any] = {}
        self._active_upload_speed: Optional[str] = None
        self._active_skip_compile: bool = False
        self._active_clear_serial_on_upload: bool = False
        self._active_monitor_baud: Optional[str] = None
        self._active_port_label: Optional[str] = None
        self._active_reset_kind: Optional[str] = None
        self._mcu_detached_during_compile: Optional[bool] = None
        self._op_session_id: int = 0
        self._stop_requested: bool = False
        self._active_process: Optional[subprocess.Popen] = None
        self._operation_worker: Optional[threading.Thread] = None
        self._last_source_hash: str = ""
        self._last_compiled_board: str = ""

        # Serial monitor worker
        self._serial_conn: Optional[serial.Serial] = None
        self._serial_thread: Optional[threading.Thread] = None
        self.serial_running = False
        self.serial_paused = False
        self._serial_lock = threading.Lock()
        from main.core.serial_send import SerialSendQueue
        self._serial_send_queue = SerialSendQueue(self)
        # Debounce token: incremented each time a reconnect is requested.
        # Only the call whose token matches the latest wins; stale callers abort early.
        self._serial_reconnect_token: int = 0
        self._serial_generation = 0
        # UART draining never waits for notification history on slow storage.
        # One persistent worker retains one active and one latest pending notice.
        self._serial_notice_condition = threading.Condition()
        self._serial_notice_pending = None
        self._serial_notice_active = False
        self._serial_notice_thread = None
        self._serial_notice_stopped = False
        from src.modules.recovery import RecoveryBudget
        self._serial_recovery_budget = RecoveryBudget()
        # Track the last (port, baud) for which a "connected" banner was printed.
        # Prevents duplicate banners when multiple rapid reconnects land on the same pair.
        self._last_serial_connection_key: Optional[tuple] = None

        # Telemetry worker (started via start_services() once UI is ready)
        # Use threading.Event so stop requests wake the sleeping loop immediately.
        self._stop_telemetry = threading.Event()
        self._telemetry_thread: Optional[threading.Thread] = None

        # Real-time COM port monitoring worker
        self._stop_port_monitor = threading.Event()
        self._port_monitor_thread: Optional[threading.Thread] = None
        self._last_known_ports: list[dict[str, str]] = []
        # Wi-Fi (OTA) boards found over mDNS: IP -> port entry, kept briefly after the last answer.
        self._network_ports: dict[str, dict] = {}
        self._network_scan = threading.Event()
        # LAN addresses a MicroPython sketch printed: the network look asks each for WebREPL.
        self._webrepl_hosts: set[str] = set()
        self._services_started = False
        self._services_lock = threading.Lock()
        self._catalog_lock = threading.Lock()
        self._catalog_refresh_running = False
        self._catalog_refresh_generation = 0
        self._catalog_refreshed_once = False
        self._skip_compile_check_lock = threading.Lock()
        self._skip_compile_check_gen = 0
        self._skip_compile_check_running = False

        # Restore project compile state & remembered board for active sketch
        self._last_synced_hardware_payload: Optional[tuple] = None
        self._project_files_revision = 0
        self._hardware_state_lock = threading.Lock()
        self._hardware_state_pending = None
        self._hardware_state_running = False
        self._hardware_state_active_payload = None
        self._restore_project_compile_state()

        # AI Review Engine & Filesystem Watcher
        from main.core.ai_review import AIReviewManager, AIEditWatcher
        self.ai_review_manager = AIReviewManager(self.sketch_dir_path)
        self.ai_review_manager.history_changed_callback = self._on_ai_changes_updated
        self.ai_review_manager.project_bound_callback = self._on_ai_project_bound
        self.ai_watcher = AIEditWatcher(self.sketch_dir_path, self.ai_review_manager)
        self.ai_watcher.ai_edit_detected.connect(self._on_ai_edit_detected)
        self.ai_watcher.ai_edit_cancelled.connect(self._on_ai_edit_cancelled)
        self.ai_watcher.has_unsaved_changes = self._file_has_unsaved_changes
        self.ai_watcher.simulator_saved.connect(self._on_simulator_saved)

    def _on_ai_changes_updated(self) -> None:
        bus = self._get_qt_signals()
        if bus is not None and hasattr(bus, "ai_changes_updated"):
            bus.ai_changes_updated.emit()

    def _on_ai_project_bound(self) -> None:
        """Another sketch took this window: its editor bar drops the earlier sketch's review and history."""
        bus = self._get_qt_signals()
        if bus is not None and hasattr(bus, "ai_project_bound"):
            bus.ai_project_bound.emit()

    def _on_ai_edit_cancelled(self, path: str, exists: bool) -> None:
        """The AI put the file back as it was: its review ends, and the open tab shows the file again."""
        _sketch_ram_cache.invalidate(Path(path))
        bus = self._get_qt_signals()
        if bus is not None and hasattr(bus, "ai_review_cancelled"):
            bus.ai_review_cancelled.emit(path, exists)

    def _on_ai_edit_detected(
        self,
        path: str,
        before: str,
        after: str,
        before_exists: bool,
        after_exists: bool,
    ) -> None:
        """Handle AI edit or external change detected by AIEditWatcher."""
        _sketch_ram_cache.invalidate(Path(path))
        file_name = Path(path).name
        # Emit Qt signal to editor to reload active file with diff
        sig_bus = self._get_qt_signals()
        if sig_bus and hasattr(sig_bus, "ai_review_requested"):
            sig_bus.ai_review_requested.emit(path)
        from main.core.config import get_ai_auto_mode
        if get_ai_auto_mode():
            return  # The edit is still recorded and its model still refreshes.
        # Also post system notification
        self.emit("notification", {
            "title": "AI Edit Detected",
            "message": f"AI edit detected: {file_name}. Review changes in editor.",
            "type": "info",
        })

    def _on_simulator_saved(self, path: str, after: str, before_exists: bool, after_exists: bool) -> None:
        """Show what the user saved in MCU Simulator in this window's tabs, without a review."""
        operation = "delete" if not after_exists else "change" if before_exists else "add"
        self._project_files_changed(operation, Path(path), content=after if after_exists else None)

    def revert_ai_edits(self, plan: dict) -> dict:
        """Apply one previewed revert without proposing it as a new AI edit. Use a worker."""
        manager, watcher = self.ai_review_manager, self.ai_watcher
        if self.is_busy:
            return {"success": False, "error": "Wait for the current operation to finish, then revert."}
        paths = [Path(item["path"]) for item in plan.get("files", ()) if item.get("changed")]
        dirty = {os.path.normcase(os.path.abspath(path)) for path, modified in self.modified_files.items() if modified}
        unsaved = [path.name for path in paths if os.path.normcase(os.path.abspath(path)) in dirty]
        if unsaved:
            return {"success": False, "error": f"Save {', '.join(unsaved)} first: it has unsaved changes."}
        try:
            with watcher.user_file_operation(*paths):
                result = manager.apply_ai_revert(plan)
        except (OSError, ValueError) as exc:
            return {"success": False, "error": str(exc)}
        if result.get("success"):
            for path in paths:
                _sketch_ram_cache.invalidate(path)
            bus = self._get_qt_signals()
            if bus is not None and hasattr(bus, "ai_edits_reverted"):
                bus.ai_edits_reverted.emit([{key: item[key] for key in ("path", "fileName", "exists", "shapeChanged")}
                                            for item in result["files"]])
            names = ", ".join(item["fileName"] for item in result["files"][:3])
            extra = len(result["files"]) - 3
            self.emit("notification", {"title": "AI edit reverted", "type": "success",
                                       "message": f"Restored {names}{f' and {extra} more' if extra > 0 else ''}. Undo AI takes it back."})
        return result

    def _block_if_pending_ai_edits(self, action_name: str) -> bool:
        """Check if unreviewed AI edits exist. If so, pause action and prompt review."""
        if not hasattr(self, "ai_review_manager") or not self.ai_review_manager:
            return False
        if not self.ai_review_manager.has_any_pending_ai_edits():
            return False
        reviews = self.ai_review_manager.get_ai_edit_reviews()
        count = len(reviews)
        noun = "edit" if count == 1 else "edits"
        self.emit("notification", {
            "title": "AI Review Required",
            "message": f"{action_name} paused: please review {count} pending AI {noun} first.",
            "type": "warning",
        })
        sig_bus = self._get_qt_signals()
        if reviews and sig_bus and hasattr(sig_bus, "ai_review_requested"):
            sig_bus.ai_review_requested.emit(reviews[0].get("path", ""))
        return True

    def start_services(self) -> None:
        """Start background telemetry and hardware monitoring after the UI is ready."""
        with self._services_lock:
            if self._services_started:
                return
            self._services_started = True
        try:
            if self._telemetry_thread is None or not self._telemetry_thread.is_alive():
                self._stop_telemetry.clear()
                self._telemetry_thread = threading.Thread(
                    target=self._telemetry_loop, name="MCU_Telemetry", daemon=True
                )
                self._telemetry_thread.start()
            if self._port_monitor_thread is None or not self._port_monitor_thread.is_alive():
                self._stop_port_monitor.clear()
                self._port_monitor_thread = threading.Thread(
                    target=self._port_monitor_loop, name="MCU_PortMonitor", daemon=True
                )
                self._port_monitor_thread.start()
                threading.Thread(target=self._network_monitor_loop, name="MCU_NetworkPorts", daemon=True).start()
                from main.core.cloud_autosave import CloudAutoSave
                self._cloud_autosave = CloudAutoSave(self, self._stop_port_monitor)
            # Port enumeration belongs to the monitor worker. Catalog discovery
            # waits for first paint/editor startup to settle on slower CPUs.
            def discover():
                if not self._stop_port_monitor.wait(2.0):
                    self.refresh_board_catalog()
            threading.Thread(target=discover, name="MCU_DeferredCatalog", daemon=True).start()
            from main.core.package_activity import PackageActivityMonitor
            self._package_monitor = PackageActivityMonitor(self, self._stop_port_monitor,
                                                          getattr(self, "_package_event_root", None))
            self._package_monitor_thread = threading.Thread(target=self._package_monitor.run,
                                                           name="MCU_PackageActivity", daemon=True)
            self._package_monitor_thread.start()
        except Exception as exc:
            with self._services_lock:
                self._services_started = False
            self.emit("notification", {"title": "Background services", "type": "warning",
                                       "message": f"Background services could not start: {exc}"})

    def refresh_board_catalog(self, *, include_registry=False, invalidate_parsed=False):
        """Discover installed board manifests off the GUI thread."""
        with self._catalog_lock:
            if self.is_busy or self._catalog_refresh_running or self._stop_port_monitor.is_set():
                return False
            self._catalog_refresh_running = True
            self._catalog_refresh_generation += 1
            refresh_id = self._catalog_refresh_generation

        def worker():
            try:
                from main.core.board_catalog import (
                    load_dynamic_boards,
                    load_downloaded_board_usb_ids, DOWNLOADED_BOARD_USB_IDS,
                )
                seed = dict(SUPPORTED_BOARDS)
                registry = None
                warning = ""
                if include_registry:
                    warning = "Refreshed local board packs. Add or update packs in Boards & Libraries Manager."
                def publish_batch(batch):
                    if (self._stop_port_monitor.is_set()
                            or refresh_id != self._catalog_refresh_generation):
                        return False
                    if batch:
                        self.emit("boards:updated", {
                            "batch": batch, "partial": True, "refresh_id": refresh_id,
                        })
                    return True

                # Startup has already read the persisted snapshot. Discover real
                # manifests incrementally rather than returning that cache again.
                catalog = load_dynamic_boards(seed, prefer_cache=False,
                                              registry_catalog=registry, on_batch=publish_batch,
                                              invalidate_parsed=bool(invalidate_parsed))
                usb_ids = load_downloaded_board_usb_ids(catalog)
                if not self._stop_port_monitor.is_set():
                    DOWNLOADED_BOARD_USB_IDS.clear()
                    DOWNLOADED_BOARD_USB_IDS.update(usb_ids)
                    self._catalog_refreshed_once = True
                    self.emit("boards:updated", {"boards": catalog, "warning": warning,
                                                  "refresh_id": refresh_id})
            except Exception as exc:
                if not self._stop_port_monitor.is_set():
                    self.emit("boards:updated", {"error": str(exc), "refresh_id": refresh_id})
            finally:
                with self._catalog_lock:
                    self._catalog_refresh_running = False

        def coordinated_worker():
            try:
                with package_store_lease(package_core_directory(), wait=True,
                                         cancel=self._stop_port_monitor,
                                         root=getattr(self, "_package_event_root", None)):
                    worker()
            except InterruptedError:
                pass
            except Exception as exc:
                self.emit("boards:updated", {"error": str(exc), "refresh_id": refresh_id})
            finally:
                with self._catalog_lock:
                    self._catalog_refresh_running = False

        try:
            threading.Thread(target=coordinated_worker, name="MCU_BoardCatalog", daemon=True).start()
            return True
        except Exception as exc:
            with self._catalog_lock:
                self._catalog_refresh_running = False
            self.emit("boards:updated", {"error": str(exc), "refresh_id": refresh_id})
            return False

    def stop_services(self) -> None:
        """Signal all persistent background workers to stop and wait for them to exit.

        Safe to call from any thread.  Blocks for at most ~4 s total.
        """
        self._stop_telemetry.set()
        self._stop_port_monitor.set()
        self._stop_serial_notifications()
        sender = getattr(self, "_serial_send_queue", None)
        if sender is not None:
            sender.stop()
        try:
            self._stop_serial_monitor()
        except Exception:
            pass
        for t, name in (
            (self._telemetry_thread, "MCU_Telemetry"),
            (self._port_monitor_thread, "MCU_PortMonitor"),
        ):
            if t is not None and t.is_alive():
                t.join(timeout=2.0)
        if hasattr(self, "ai_watcher") and self.ai_watcher:
            try:
                self.ai_watcher.shutdown()
            except Exception:
                pass
        if hasattr(self, "ai_review_manager") and self.ai_review_manager:
            try:
                self.ai_review_manager.shutdown()
            except Exception:
                pass
        try:
            from src.dbs.dbs_create import flush_notifications
            flush_notifications(timeout=2.0)
        except Exception:
            pass

    def _get_qt_signals(self) -> Optional[Any]:
        """Return the Qt signal bus."""
        if self._qt_signals is not None:
            return self._qt_signals
        return _qt_signals_bus

    def set_window(self, window: Any):
        """Bind the pywebview window instance for JS event dispatching."""
        self._window = window

    def _notification_history_path(self) -> Optional[str]:
        """The open sketch's own history (what the Notifications tab reads), else the global store.

        emit() runs on the GUI thread too, so the answer is cached per sketch.
        """
        sketch = getattr(self, "sketch_dir_path", None)
        if not sketch:
            return None
        cached = getattr(self, "_notification_history_cache", None)
        if cached and cached[0] == str(sketch):
            return cached[1]
        try:
            from main.core.constants import PROJECT_BUILD_CACHE_DIR
            target = (None if is_application_codebase_dir(sketch)
                      else str(Path(sketch) / PROJECT_BUILD_CACHE_DIR / "dbs_notif.json"))
        except Exception:
            target = None
        self._notification_history_cache = (str(sketch), target)
        return target

    def emit(self, event_name: str, data: Any):
        """Dispatch a real-time event to the Qt UI and/or the JS frontend.

        Routing table
        ─────────────
        Qt signal bus  — always attempted; silently skipped if PySide6 not yet
                         installed (bootstrap first-run protection).
        pywebview JS   — only when ``self._window`` is set (Monaco editor
                         iframe uses this channel for editor events).
        """
        if (event_name == "operation:phase" and isinstance(data, dict) and data.get("phase") == "flash"
                and data.get("op") == "upload"):
            self._clear_serial_for_upload()
        if event_name in ("console:log", "notification") and isinstance(data, dict):
            # A library is named by its name and version in every line a person reads, never its folder.
            from src.modules.library_names import hide_library_paths
            for field in (("text",) if event_name == "console:log" else ("message", "history_message")):
                value = data.get(field)
                if isinstance(value, str) and ("://" in value or "Path:" in value):
                    data = dict(data)
                    data[field] = hide_library_paths(value)
        if event_name == "notification" and isinstance(data, dict):
            data = dict(data)
            data["category"] = data.get("category") or "system"
            data["type"] = data.get("type") or "info"
            data["title"] = data.get("title") or "Notification"
            data["message"] = data.get("message") or ""
            if not data.get("id"):
                data["id"] = "notif_" + uuid4().hex
        # ── 1. Qt signal dispatch ──────────────────────────────────────────
        bus = self._get_qt_signals()
        if event_name in ("serial:log", "serial:status") and isinstance(data, dict):
            generation = data.get("generation")
            if generation is not None:
                if generation != getattr(self, "_serial_generation", generation):
                    return
                if (bus is not None and hasattr(bus, "set_serial_generation")
                        and not bus.set_serial_generation(generation)):
                    return
        if bus is not None:
            try:
                # Apply timestamp metadata for console logs
                payload = data
                if event_name == "serial:log" and isinstance(data, dict):
                    payload = dict(data)
                    payload.setdefault("stream", False)
                if event_name == "console:log" and isinstance(data, dict):
                    payload = dict(data)
                    if "timestamp" not in payload:
                        payload["timestamp"] = time.strftime("[%H:%M:%S]")
                    orig_text = str(payload.get("text", ""))
                    m = re.match(r"^(\[\d+:\d+:\d+\])\s*(.*)$", orig_text)
                    if m:
                        payload["timestamp"] = m.group(1)
                        payload["text"] = m.group(2)

                _EVENT_TO_SIGNAL = {
                    "console:log":      bus.console_log,
                    "console:progress": bus.console_progress,
                    "console:clear":    None,            # special: emit() with no data
                    "serial:log":       bus.serial_log,
                    "serial:status":    bus.serial_status,
                    "port:reset":       getattr(bus, "port_reset", None),
                    "serial:clear":     None,
                    "operation:phase":  bus.operation_phase,
                    "ports:updated":    bus.ports_updated,
                    "port:selected":    bus.port_selected,
                    "board:selected":   bus.board_selected,
                    "boards:updated":   bus.board_catalog_updated,
                    "project:updated":  bus.project_updated,
                    "project:files":    bus.project_files_updated,
                    "project:cloud": bus.cloud_project_updated,
                    "project:cloud_autosave": getattr(bus, "cloud_autosave_activity", None),
                    "notification":     bus.notification,
                    "package:progress": getattr(bus, "package_progress", None),
                    "telemetry":        bus.telemetry,
                    "timestamp:toggled": getattr(bus, "timestamp_toggled", None),
                    "skip_compile:availability": getattr(bus, "skip_compile_availability_changed", None),
                    "window:closable": getattr(bus, "window_closable", None),
                    "compat_devices:updated": getattr(bus, "compat_devices_updated", None),
                    "compat_confirm:requested": getattr(bus, "compat_confirm_requested", None),
                    "ota_password:requested": getattr(bus, "ota_password_requested", None),
                    "serial_access:needed": getattr(bus, "serial_access_needed", None),
                }
                sig = _EVENT_TO_SIGNAL.get(event_name)
                if sig is not None:
                    if event_name in ("console:log", "serial:log") and hasattr(bus, "queue_log"):
                        bus.queue_log("console" if event_name == "console:log" else "serial", payload)
                    elif event_name == "window:closable":
                        closable_val = data.get("closable", True) if isinstance(data, dict) else bool(data)
                        sig.emit(closable_val)
                    else:
                        sig.emit(payload)
                elif event_name == "console:clear":
                    bus.clear_log_queue("console")
                    bus.console_clear.emit()
                elif event_name == "serial:clear":
                    bus.clear_log_queue("serial")
                    bus.serial_clear.emit()
            except Exception:
                pass

        # Persistent notification storage: queued to one background writer, so
        # a GUI-thread notification never reads or rewrites history on disk.
        if event_name == "notification" and isinstance(data, dict):
            def saved(ok, bus=bus):
                if ok:
                    self._notification_storage_failed = False
                    return
                if getattr(self, "_notification_storage_failed", False):
                    return
                self._notification_storage_failed = True
                if bus is not None:
                    # Dispatch directly so a storage warning cannot try to
                    # persist itself and recursively generate more warnings.
                    try:
                        bus.notification.emit({
                            "category": "system", "type": "warning",
                            "id": "notif_" + uuid4().hex,
                            "title": "Activity history not saved",
                            "message": "Notifications remain visible, but could not be saved to activity history. Check that the project folder is writable.",
                        })
                    except Exception:
                        pass
            try:
                from src.dbs import dbs_create
                dbs_create.queue_notification(
                    category=data.get("category", "system"),
                    level=data.get("type", "info"),
                    title=data.get("title", "Notification"),
                    message=data.get("history_message", data["message"]),
                    details=data.get("details", {}),
                    notification_id=data["id"],
                    db_path=self._notification_history_path(),
                    on_saved=saved,
                )
            except Exception:
                saved(False)

        # ── 2. pywebview JS dispatch (Monaco editor iframe) ────────────────
        if not self._window:
            return
        try:
            payload_json = json.dumps(data, ensure_ascii=False)
            js_code = f"if (window.__onMcuEvent) {{ window.__onMcuEvent({json.dumps(event_name)}, {payload_json}); }}"
            self._window.evaluate_js(js_code)
        except Exception:
            pass


    def _telemetry_loop(self):
        """Periodically emit CPU & RAM telemetry to the status bar.

        Uses ``_stop_telemetry`` (threading.Event) so the loop wakes
        immediately on shutdown rather than blocking for the full interval.
        """
        while not self._stop_telemetry.is_set():
            try:
                cpu = psutil.cpu_percent(interval=None)  # non-blocking snapshot
                mem = psutil.virtual_memory()
                free_gb = round(mem.available / (1024 ** 3), 1)
                self.emit("telemetry", {
                    "cpu_percent": cpu,
                    "ram_free_gb": free_gb,
                })
            except Exception:
                pass  # telemetry is cosmetic — never crash the worker
            # Wait interruptibly: wakes immediately when stop is requested
            self._stop_telemetry.wait(timeout=2.0)

    def _port_monitor_loop(self):
        """Watch serial ports for USB hotplug on one background thread.

        This thread alone compares the device inventory with the last one, clears a
        port that went away and reselects it when its board returns. Nothing else
        may rescan: a second scanner consumes the change this thread has to see.

        A cheap signature (device nodes, or Windows' serial map) is read every
        0.5 s (1.5 s during an operation); the full USB metadata scan runs when it
        changes, when one is requested, and every 5 s.
        """
        from main.core import port_inventory
        try:
            self._init_hardware()
            self._stop_port_monitor.wait(timeout=1.5)
        except Exception:
            pass  # The next monitor iteration retries a transient scan failure.
        last_signature, last_scan = None, 0.0
        while not self._stop_port_monitor.is_set():
            try:
                signature = port_inventory.signature()
                requested = bool(getattr(self, "_port_scan_requested", False))
                self._port_scan_requested = False
                if (signature is None or signature != last_signature or requested
                        or time.monotonic() - last_scan >= 5.0):
                    ports = self._scan_ports()
                    last_scan = time.monotonic()
                else:
                    ports = list(self._last_known_ports)
                current_devs = {p["device"] for p in ports}
                last_devs = {p["device"] for p in self._last_known_ports}

                if current_devs != last_devs:
                    # Brief re-check to filter transient WMI / driver-settle glitches
                    self._stop_port_monitor.wait(timeout=0.3)
                    if self._stop_port_monitor.is_set():
                        break
                    ports = self._scan_ports()
                    signature = port_inventory.signature()
                    current_devs = {p["device"] for p in ports}

                    added_devs = current_devs - last_devs
                    removed_devs = last_devs - current_devs
                    previous = {p["device"]: p for p in self._last_known_ports}
                    self._last_known_ports = list(ports)

                    if added_devs:
                        for dev in sorted(added_devs):
                            p_info = next((p for p in ports if p["device"] == dev), None)
                            if p_info and p_info.get("network"):
                                continue  # Wi-Fi boards come and go with their sketch, not a cable.
                            desc = f" ({p_info['description']})" if p_info and p_info.get("description") else ""
                            self.emit("notification", {
                                "title": "Hardware Connected",
                                "message": f"USB device connected: {dev}{desc}",
                                "category": "usb",
                                "type": "success",
                            })
                    if removed_devs:
                        for dev in sorted(removed_devs):
                            if not (previous.get(dev) or {}).get("network"):
                                self.emit("notification", {
                                    "title": "Hardware Disconnected",
                                    "message": f"USB device disconnected: {dev}",
                                    "category": "usb",
                                    "type": "warning",
                                })
                            if self.current_port == dev and not self._serial_handoff_pending(dev):
                                self._returning_identity = port_inventory.usb_identity(previous.get(dev))
                                self._clear_disconnected_port(dev)
                    self._restore_if_returned(ports, added_devs)
                    # Publish after clearing disconnected selections, so the
                    # GUI cannot race cleanup with a stale combo selection.
                    self.emit("ports:updated", self._annotated_ports(ports))
                else:
                    if (last_signature is not None and signature is not None and self.current_port in current_devs
                            and port_inventory.node_identity(signature, self.current_port)
                            != port_inventory.node_identity(last_signature, self.current_port)):
                        self._port_replugged(self.current_port)
                    self._restore_if_returned(ports, ())
                    # Another window selecting or releasing a port changes which
                    # entries are in use without changing the device inventory.
                    if requested or get_occupied_ports() != getattr(self, "_port_owners", set()):
                        self.emit("ports:updated", self._annotated_ports(ports))
                last_signature = signature
                # A declared USB reset can defer clearing the selection. Once
                # its guard finishes/expires, clear it even without another
                # inventory change; stale selections must not enable Upload.
                selected = self.current_port
                if selected and selected not in current_devs and not self._serial_handoff_pending(selected):
                    self._clear_disconnected_port(selected)
            except Exception:
                pass  # never crash the monitor; back-off handled by wait below

            # Adaptive poll interval: back off during active build/flash operations
            poll_interval = 1.5 if getattr(self, "is_busy", False) else 0.5
            self._stop_port_monitor.wait(timeout=poll_interval)

    def request_port_scan(self) -> None:
        """Ask the port monitor for a fresh scan; safe and instant on the GUI thread."""
        self._port_scan_requested = True
        self._network_scan.set()

    def _network_monitor_loop(self) -> None:
        """Look for Wi-Fi (OTA) boards every few seconds; the port monitor lists them with the serial ports.

        A board leaves the list once two looks in a row miss it, unless this window is
        still using it (see ``_merge_network_ports``).
        """
        from main.core.ota import is_network_port
        from main.core.ota_network import discover
        passes = 0
        while not self._stop_port_monitor.is_set():
            # Linux's avahi fallback runs on request (port list opened) and every fifth pass, not every few seconds.
            thorough = self._network_scan.is_set() or passes % 5 == 0
            self._network_scan.clear()
            passes += 1
            # This window's Wi-Fi board, selected or waited for, is also asked at its own address.
            watched = [port for port in dict.fromkeys((self.current_port, getattr(self, "_returning_port", "")))
                       if is_network_port(port)]
            try:
                found = discover(thorough=thorough, hosts=watched)
            except Exception:
                found = []
            try:
                found = found + self._webrepl_boards(lan=thorough)
            except Exception:
                pass
            try:
                self._merge_network_ports(found, thorough)
            except Exception:
                pass  # A malformed reply costs this pass, never the monitor thread.
            # While that board is away, look every 2 s: it is picked up as soon as it is back.
            away = any(port not in self._network_ports for port in watched)
            deadline = time.monotonic() + (2.0 if away else 6.0)
            while (not self._stop_port_monitor.is_set() and not self._network_scan.is_set()
                   and time.monotonic() < deadline):
                self._network_scan.wait(0.5)

    def _webrepl_boards(self, *, lan: bool = False) -> list[dict]:
        """MicroPython boards serving WebREPL at an address this sketch printed or one used before,
        and, with ``lan``, any on this computer's network (see ``webrepl.find_on_lan``)."""
        if not self.is_micropython:
            return []
        from concurrent.futures.thread import ThreadPoolExecutor
        from main.core import webrepl
        from main.core.config import get_webrepl_hosts, remember_webrepl_host
        hosts = list(dict.fromkeys([*sorted(self._webrepl_hosts), *get_webrepl_hosts()]))[:12]
        answered = []
        if hosts:
            with ThreadPoolExecutor(max_workers=min(8, len(hosts))) as pool:
                answered = [host for host, served in zip(hosts, pool.map(webrepl.answers, hosts)) if served]
        if lan and time.monotonic() - getattr(self, "_lan_swept_at", float("-inf")) >= 60.0:
            # A board whose sketch printed nothing here (uploaded from MCU Lite, the other app, or over
            # USB elsewhere) is found on the network, without its USB cable. The sweep asks every
            # neighbour, so it runs at most once a minute; boards it found are asked on every pass.
            self._lan_swept_at = time.monotonic()
            answered += [host for host in webrepl.find_on_lan() if host not in answered]
        for host in answered:
            remember_webrepl_host(host)
        return [{"device": host, "board": "", "hostname": "", "webrepl": True, "gone": False} for host in answered]

    def _note_board_addresses(self, text: str) -> None:
        """A LAN address in a MicroPython sketch's output may serve WebREPL: the next network look asks it."""
        if not self.is_micropython or "." not in text:
            return
        from ipaddress import ip_address
        for found in re.findall(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", text):
            try:
                address = ip_address(found)
            except ValueError:
                continue
            if address.is_private and not (address.is_loopback or address.is_unspecified or address.is_link_local) \
                    and found not in self._webrepl_hosts and len(self._webrepl_hosts) < 16:
                self._webrepl_hosts.add(found)
                self._network_scan.set()

    def _open_wifi_monitor(self, host: str):
        """Serial Monitor's link to a Wi-Fi board: WebREPL for a MicroPython sketch, else its sketch's port 5000."""
        from main.core.monitor_connection import WifiMonitorLink
        if not self.is_micropython:
            return WifiMonitorLink(host, baudrate=self.current_baud)
        from main.core.webrepl import WebReplError, WebReplLink, app_password, saved_password, sketch_password
        password = saved_password(host) or sketch_password(self.sketch_dir_path) or app_password()
        if not password:
            raise WebReplError("Upload over Wi-Fi once to give MCU Flasher the board's WebREPL password; "
                               "Serial Monitor then connects with it.")
        return WebReplLink(host, password, timeout=0.04)

    def _wifi_board_announced(self, address: str, within: float = 30.0) -> bool:
        """The Wi-Fi board at this address answered the last network discovery pass, recently."""
        entry = (getattr(self, "_network_ports", None) or {}).get(address)
        try:
            return bool(entry) and not entry.get("missed", 0) and time.monotonic() - float(entry["seen"]) <= within
        except (KeyError, TypeError, ValueError):
            return False

    def _merge_network_ports(self, found: list[dict], thorough: bool) -> None:
        """Apply one discovery pass: a board leaves once two looks in a row miss it, unless this
        window still uses it (an operation, a handoff or a connected Serial Monitor)."""
        from main.core.ota import port_entry
        current = self._network_ports
        # On Linux a firewall can drop direct answers: a pass without avahi that heard nothing proves no absence.
        conclusive = bool(found) or thorough or not sys.platform.startswith("linux")
        link = getattr(self, "_serial_conn", None)
        fresh = {}
        for address, entry in current.items():
            missed = entry.get("missed", 0) + conclusive
            active = address == self.current_port and bool(
                getattr(self, "is_busy", False) or self._serial_handoff_pending(address)
                or (self.serial_running and link is not None and link.is_open and link.port == address))
            if missed < 2 or active:
                fresh[address] = {**entry, "missed": missed}
        now = time.monotonic()
        for board in found:
            fresh[board["device"]] = port_entry(board, now)
        self._network_ports = fresh
        if [{**entry, "seen": 0, "missed": 0} for entry in fresh.values()] != [
                {**entry, "seen": 0, "missed": 0} for entry in current.values()]:
            self._port_scan_requested = True

    def _restore_if_returned(self, ports, added) -> None:
        """Reselect this window's port once its board is back and nothing is running."""
        from main.core import port_inventory
        returning = getattr(self, "_returning_port", "")
        if not returning or self.current_port or getattr(self, "is_busy", False):
            return
        if not any(p["device"] == returning for p in ports):
            # The same board can come back under another name.
            returning = port_inventory.same_device(getattr(self, "_returning_identity", None), ports, set(added))
        if returning:
            self._restore_returned_port(returning)

    def _port_replugged(self, port: str) -> None:
        """The selected board was replugged between two polls: its open handle is dead."""
        self._begin_port_settling()
        if (getattr(self, "is_busy", False) or self._serial_handoff_pending(port)
                or not (self.serial_running or self.monitor_follows_port)):
            return
        self._serial_reconnect_token += 1
        token = self._serial_reconnect_token

        def reopen():
            if token == self._serial_reconnect_token and self.current_port == port:
                self._stop_serial_monitor()
                self._start_serial_monitor()

        threading.Thread(target=reopen, name="MCU_SwitchPort", daemon=True).start()

    def _begin_port_settling(self) -> None:
        """A board just appeared: give its driver and permissions time to be ready."""
        self._port_settle_until = time.monotonic() + 8.0
        budget = getattr(self, "_serial_recovery_budget", None)
        if budget is not None:
            budget.reset()

    def _clear_disconnected_port(self, port: str) -> None:
        if self.current_port != port:
            return
        self._stop_serial_monitor()
        self.current_port = ""
        # Keep this window's claim while the device is absent: a USB drop or
        # re-enumeration must not hand the port to another MCU Flasher or Lite
        # window. Only choosing another port or closing the window releases it.
        self._returning_port = port
        self.emit("port:selected", {"port": ""})
        self.emit("serial:status", {"connected": False, "port": "", "baud": self.current_baud})
        self._sync_project_hardware_state()

    def _init_hardware(self):
        """Detect initial COM ports and emit the list.

        Per stable reference (hardware_port_mixin.py:415), neither board
        nor port are auto-selected on launch — user must choose manually.
        """
        ports = self._scan_ports()
        if self._stop_port_monitor.is_set():
            return
        self._last_known_ports = list(ports)
        sig = self._get_qt_signals()
        if sig:
            sig.ports_updated.emit(self._annotated_ports(ports))

    # ──────────────────────────────────────────────────────────
    # JS-RPC: INITIAL STATE & CONFIG
    # ──────────────────────────────────────────────────────────
    def get_initial_state(self) -> dict[str, Any]:
        """Return the complete snapshot of application state on load."""
        files = self.get_project_files()
        active_f = self.active_file_path or (files[0]["path"] if files else "")
        self.active_file_path = active_f

        board_names = sorted(list(SUPPORTED_BOARDS.keys()))
        ports = list(self._last_known_ports)
        recents = load_recent_projects()
        config = load_gui_config()

        return {
            "project": {
                "path": str(self.sketch_dir_path) if self.sketch_dir_path else "",
                "name": self.sketch_dir_path.name if self.sketch_dir_path else "",
                "files": files,
                "active_file": active_f,
            },
            "hardware": {
                "boards": board_names,
                "selected_board": self.current_board,
                "ports": ports,
                "selected_port": self.current_port,
                "baud_rate": self.current_baud,
                "baud_rates": sorted(list(VALID_BAUD_RATES)),
            },
            "settings": {
                "compiler_jobs": int(config.get("compiler_jobs", _max_cpu_jobs) or 4),
                "clear_console": config.get("clear_console", True),
                "autosave_delay_ms": config.get("autosave_delay_ms", 1000),
                "theme_mode": get_theme_mode(),
            },
            "recent_projects": recents,
            "recent_boards": load_recent_boards(),
        }

    # ──────────────────────────────────────────────────────────
    # JS-RPC: PROJECT MANAGEMENT & FILES
    # ──────────────────────────────────────────────────────────
    def _is_main_file(self, path: Path) -> bool:
        if path.parent != self.sketch_dir_path:
            return False
        if self.is_micropython:
            return path.name == "main.py"
        if path.stem != path.parent.name:
            return False
        if path.suffix.lower() == ".ino":
            return True
        # Arduino C: the root <folder>.c that defines main(); PLC: the root <folder>.S that exports main.
        from main.core.sketch_project import defines_asm_main, defines_c_main, read_entry
        if path.suffix == ".c":
            check = defines_c_main
        elif path.suffix == ".S":
            check = defines_asm_main
        else:
            return False
        try:
            return check(read_entry(path))
        except (OSError, ValueError):
            return False

    def duplicate_main_files(self) -> list[str]:
        """Names of the root files that each claim to be the main sketch, when there is more than one."""
        if self.is_micropython or not self.sketch_dir_path or not Path(self.sketch_dir_path).is_dir():
            return []
        from main.core.sketch_project import main_sketch_files
        try:
            names = main_sketch_files(Path(self.sketch_dir_path))
        except OSError:
            return []
        return names if len(names) > 1 else []

    def _block_if_duplicate_main(self, action_name: str) -> bool:
        """Compile and Upload never guess which of two main sketches to build."""
        names = self.duplicate_main_files()
        if not names:
            return False
        from main.core.sketch_project import duplicate_main_message
        message = duplicate_main_message(names)
        self.emit("console:log", {"text": f"{action_name} stopped: {message}", "tag": "error", "newline": True})
        self.emit("notification", {"title": "Two main sketches", "message": message, "type": "warning"})
        return True

    def _block_if_main_needs_avr(self, action_name: str) -> bool:
        """A .c main (Arduino C) or a .S main (PLC) replaces Arduino's own main(), which only AVR boards allow."""
        if not self.current_board or not self.sketch_dir_path:
            return False
        from main.core.sketch_project import main_kind, main_sketch_files
        mains = main_sketch_files(Path(self.sketch_dir_path))
        kind = main_kind(mains[0]) if len(mains) == 1 else "ino"
        if kind == "ino":
            return False
        platform = str(self._resolve_board_info().get("platform") or "").lower()
        if "avr" in platform:
            return False
        sketch = "PLC sketches (a .S main)" if kind == "plc" else "Arduino C sketches (a .c main)"
        message = f"{sketch} run on AVR boards (Uno, Nano, Mega). Select one in Controls."
        self.emit("console:log", {"text": f"{action_name} stopped: {message}", "tag": "error", "newline": True})
        self.emit("notification", {"title": f"{action_name} needs an AVR board", "message": message, "type": "warning"})
        return True

    def get_project_files(self) -> list[dict[str, Any]]:
        """Return all editable files in the current sketch folder."""
        if not self.sketch_dir_path or not self.sketch_dir_path.is_dir() or is_application_codebase_dir(self.sketch_dir_path):
            return []
        try:
            from main.core.file_utils import WEB_EXTENSIONS
            paths = (get_project_root_source_files(self.sketch_dir_path, {*MICROPYTHON_SOURCES, *WEB_EXTENSIONS})
                     if self.is_micropython else
                     get_sketch_files_fast(self.sketch_dir_path, {*ARDUINO_SOURCES, *WEB_EXTENSIONS}))
            paths = [p for p in paths if is_sketch_tab_file(p)]
            paths.sort(key=lambda p: (not self._is_main_file(p), p.suffix.lower() != ".ino", p.name.lower()))
            conflict = set(self.duplicate_main_files())
            res = []
            for p in paths:
                res.append({
                    "name": p.name,
                    "path": str(p),
                    "extension": p.suffix.lower(),
                    "is_main": self._is_main_file(p),
                    "is_modified": self.modified_files.get(str(p), False),
                    # Shown bold red until the user deletes all but one main sketch.
                    "main_conflict": p.parent == self.sketch_dir_path and p.name in conflict,
                })
            return res
        except Exception:
            return []

    def get_cloud_project_files(self) -> dict[str, Any]:
        """Certify a complete Cloud reload source set; call from a worker."""
        try:
            if not self.sketch_dir_path or not self.sketch_dir_path.is_dir() or is_application_codebase_dir(self.sketch_dir_path):
                return {"success": False, "files": []}
            from main.core.file_utils import WEB_EXTENSIONS
            # The editor's tabs come from this list, so it carries a Web
            # Bundle's data/ files too, like get_project_files does.
            paths = get_sketch_files_fast(self.sketch_dir_path,
                supported_extensions={*self.project_source_extensions, *WEB_EXTENSIONS}, strict=True)
            paths = [p for p in paths if is_sketch_tab_file(p)]
            paths.sort(key=lambda p: (not self._is_main_file(p), p.suffix.lower() != ".ino", p.name.lower()))
            return {"success": True, "files": [{"name": p.name, "path": str(p)} for p in paths]}
        except Exception:
            # A failed scan must not certify an empty or partially readable sketch.
            return {"success": False, "files": []}

    def read_file(self, file_path: str) -> dict[str, Any]:
        """Read text content of a sketch file for Monaco editor."""
        try:
            p = Path(file_path).resolve()
            content = _sketch_ram_cache.get_content(p)
            if content is not None:
                _note_editor_text(self, p, content)
                return {"content": content, "success": True}
            with open(p, "r", encoding="utf-8", errors="replace", newline="") as f:
                content = f.read()
            _sketch_ram_cache.set_content(p, content)
            _note_editor_text(self, p, content)
            return {"content": content, "success": True}
        except Exception as e:
            return {"content": f"/* Error reading file: {e} */", "error": str(e), "success": False}

    def note_editor_text(self, file_path: str | Path, text: str) -> None:
        """The editor's buffer of this file now starts from ``text``, which is what the disk holds."""
        _note_editor_text(self, file_path, text)

    def save_file(self, file_path: str, content: str) -> dict[str, Any]:
        """Save text content safely to a sketch file."""
        if getattr(self, "_ghost_project_operation", False):
            return {"success": False, "error": "Wait for Ghost Sketch to finish saving."}
        if getattr(self, "_cloud_project_operation", False):
            return {"success": False, "error": "Wait for cloud synchronization to finish before saving."}
        try:
            p = project_source_path(file_path, self.sketch_dir_path)
            if p is None:
                return {"success": False, "error": "Library previews are read-only. Save project source files only."}
            encoded = content.encode("utf-8")
            try:
                previous = retry_transient_file_operation(p.read_bytes, attempts=6, delay=0.08)
            except FileNotFoundError:
                previous = None
            if previous is not None and previous != encoded and _holds_unseen_edit(self, p, previous):
                return {"success": False, "conflict": True, "error": (
                    f"Not saved: {p.name} holds an AI edit that is not in this text. In the AI Review bar, Accept takes "
                    "the AI edit and Reject keeps your text. Then save again.")}
            if previous != encoded:
                ensure_file_writable(p)
                write_source_text(p, content, expected=previous)
            _sketch_ram_cache.set_content(p, content)
            _note_editor_text(self, p, content)
            # The editor marks buffers dirty by its own path spelling, which a
            # network share may resolve differently; clear every spelling.
            for key in {str(file_path), str(p)}:
                self.modified_files[key] = False
            self.update_skip_compile_availability()
            if hasattr(self, "ai_watcher") and self.ai_watcher:
                self.ai_watcher.note_user_save(p, content)
            return {"success": True}
        except Exception as e:
            from src.modules.file_access import file_access_message
            return {"success": False, "error": file_access_message(file_path, e)}

    def save_all_files(self) -> dict[str, Any]:
        """Signal Monaco editor to commit all open buffers."""
        if getattr(self, "_cloud_project_operation", False):
            return {"success": False, "error": "Wait for cloud synchronization to finish before saving."}
        return {"success": True}

    def invalidate_cloud_source_buffers(self) -> None:
        """Forget in-memory source copies after a confirmed cloud Pull."""
        _sketch_ram_cache.invalidate()
        self.modified_files.clear()
        manager = getattr(self, "ai_review_manager", None)
        if manager:
            manager.forget_decisions()

    def mark_modified(self, file_path: str, is_modified: bool = True):
        """Track dirty state of files."""
        self.modified_files[str(file_path)] = bool(is_modified)
        if is_modified:
            try:
                _sketch_ram_cache.invalidate(Path(file_path))
            except Exception:
                pass
            self.skip_compile = False
            self.emit("skip_compile:availability", False)

    def set_active_file(self, file_path: str):
        """Set the active file path."""
        self.active_file_path = str(file_path)

    def get_project_dir(self) -> str:
        """Return the current project root path."""
        return str(self.sketch_dir_path) if self.sketch_dir_path else ""

    def save_tab_order(self, paths: list[str]):
        """Persist tab order."""
        try:
            cache_dir = get_project_build_cache_root(self.sketch_dir_path)
            order_file = cache_dir / ".mcu_flash_tab_order.json"
            write_generated_text(order_file, json.dumps(paths))
        except Exception:
            pass

    def is_compile_or_upload_active(self) -> bool:
        """Return True if compiling or uploading/flashing is actively in progress."""
        if not getattr(self, "is_busy", False):
            return False
        phase = str(getattr(self, "_current_op_phase", "") or "").lower()
        op = str(getattr(self, "active_operation", "") or "").lower()
        if phase in ("idle", "") and not op:
            return False
        return (
            phase in (
                "compile", "compiling", "resolving", "installing",
                "upload", "uploading", "flash", "flashing",
                "connecting", "writing", "erasing", "verifying", "toolchain"
            )
            or op in ("compile", "upload", "flash")
        )

    def is_upload_phase_active(self) -> bool:
        """Return True if an actual firmware compile or upload/flash phase is actively in progress."""
        return self.is_compile_or_upload_active()

    def set_upload_speed(self, speed: str | int) -> None:
        """Set the ESP upload speed: one of ESP_UPLOAD_SPEEDS, or nothing changes.

        It is the sketch's Flavour Upload Speed too, kept with the sketch for this board."""
        if self.is_upload_phase_active():
            return
        self.upload_speed = esp_upload_speed(speed, self.upload_speed)
        try:
            from main.core.board_flavour import remember_upload_speed
            if getattr(self, "current_board", "") and not self.is_micropython:
                remember_upload_speed(self._flavour_project_dir(), self._resolve_board_info(self.current_board),
                                      self.upload_speed)
        except Exception:
            pass  # The speed still applies to this window; only its memory with the sketch failed.

    # ── Flavour: the selected board's Arduino IDE options, kept with each sketch ──
    def _flavour_project_dir(self):
        """The sketch folder whose build cache keeps its Flavour (Lite answers with the original)."""
        return getattr(self, "sketch_dir_path", None)

    def _flavour_core(self) -> Path:
        return Path(_get_safe_platformio_core_dir(SCRIPT_DIR))

    def _flavour_settings(self, info: dict | None = None, compatibility: dict | None = None) -> dict:
        """The sketch's Flavour for a build or an upload; defaults change nothing."""
        from main.core.board_flavour import FlavourError, build_settings
        info = info if info is not None else self._resolve_board_info(self.current_board)
        project = self._flavour_project_dir()
        if not project or not info or self.is_micropython:
            return {"options": {}, "erase_all": False, "notes": [], "fqbn_options": ""}
        try:
            return build_settings(project, info, self._flavour_core(), compatibility)
        except (OSError, FlavourError) as error:
            raise ValueError(f"The sketch's Flavour settings could not be applied: {error}") from None

    @staticmethod
    def _write_flavour_header(cache_root, macros: dict) -> str:
        """Write the Flavour's forced header beside platformio.ini; the flag that includes it, or "".

        Its name carries its content hash, so a changed value changes the command line
        and never reuses an object compiled with the old one."""
        from main.core.board_flavour import header_text
        root = Path(cache_root)
        text = header_text(macros) if macros else ""
        name = f"mcu_flavour_{hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]}.h" if text else ""
        for old in root.glob("mcu_flavour_*.h"):
            if old.name != name:
                old.unlink(missing_ok=True)
        if not text:
            return ""
        path = root / name
        if not path.is_file() or path.read_text(encoding="utf-8", errors="replace") != text:
            write_generated_text(path, text)
        return f"-include {name}"

    def _apply_flavour_upload_speed(self) -> None:
        """An ESP board uploads at the speed this sketch keeps for it, else the default."""
        try:
            board = getattr(self, "current_board", "")
            if not board or self.is_micropython or self.is_upload_phase_active():
                return
            from main.core.board_flavour import _is_esp_serial, stored_upload_speed
            info = self._resolve_board_info(board)
            if info and _is_esp_serial(info):
                self.upload_speed = stored_upload_speed(self._flavour_project_dir(), info)
        except Exception:
            pass

    def flavour_state(self) -> dict:
        """The Flavour menu for the open sketch and the selected board."""
        from main.core.board_flavour import UPLOAD_SPEED_MENU, describe
        if self.is_micropython:
            return {"available": False, "reason": "MicroPython sketches have no board options.", "menus": [],
                    "board": getattr(self, "current_board", "")}
        board = getattr(self, "current_board", "") or ""
        info = self._resolve_board_info(board) if board else {}
        state = describe(self._flavour_project_dir(), info, self._flavour_core(), board_name=board)
        for menu in state.get("menus", []):
            if menu["id"] == UPLOAD_SPEED_MENU:
                menu["selected"] = str(esp_upload_speed(getattr(self, "upload_speed", ""), DEFAULT_UPLOAD_SPEED))
        state["changed"] = sum(menu["selected"] != menu["default"] for menu in state.get("menus", []))
        state["locked"] = bool(self.is_compile_or_upload_active())
        return state

    def _flavour_changed(self) -> None:
        """A changed option makes the saved build stale, here and in Lite."""
        try:
            from main.core.compiled_cache import invalidate_receipt
            invalidate_receipt(self._board_workspace_dir())
        except Exception:
            pass
        self.update_skip_compile_availability()

    def set_flavour(self, menu_id: str, option_id: str) -> dict:
        """Keep one of the board's options for this sketch."""
        from main.core.board_flavour import UPLOAD_SPEED_MENU, choose
        if self.is_compile_or_upload_active():
            raise ValueError("Board options cannot change while compiling or uploading.")
        board = getattr(self, "current_board", "") or ""
        info = self._resolve_board_info(board) if board else {}
        if menu_id == UPLOAD_SPEED_MENU:
            self.set_upload_speed(option_id)
        else:
            choose(self._flavour_project_dir(), info, self._flavour_core(), menu_id, option_id, board_name=board)
            self._flavour_changed()
        return self.flavour_state()

    def restore_flavour(self) -> dict:
        """Put every option of this board back to its default for this sketch."""
        from main.core.board_flavour import restore_defaults
        if self.is_compile_or_upload_active():
            raise ValueError("Board options cannot change while compiling or uploading.")
        board = getattr(self, "current_board", "") or ""
        info = self._resolve_board_info(board) if board else {}
        restore_defaults(self._flavour_project_dir(), info, self._flavour_core(), board_name=board)
        self.upload_speed = str(DEFAULT_UPLOAD_SPEED)
        self._flavour_changed()
        return self.flavour_state()

    def set_skip_compile(self, skip: bool) -> None:
        """Set whether upload should reuse cached build without compiling."""
        self.skip_compile = bool(skip)

    def set_timestamp_enabled(self, enabled: bool) -> bool:
        """Toggle console log timestamping."""
        previous = bool(getattr(self, "timestamp_enabled", False))
        cfg = load_gui_config()
        cfg["timestamp_enabled"] = bool(enabled)
        if not save_gui_config(cfg):
            self.emit("notification", {"title": "Settings not saved",
                      "message": "The Timestamps preference could not be saved. The previous setting was kept.",
                      "type": "warning"})
            self.emit("timestamp:toggled", previous)
            return False
        self.timestamp_enabled = bool(enabled)
        self.emit("timestamp:toggled", self.timestamp_enabled)
        return True

    # ── Remote / UNC Network Path Support ─────────────────────────────────
    def _remote_workspace_root(self, project_dir: Optional[Path] = None) -> Optional[Path]:
        """Use owned local working storage for configured sync roots and networks.

        Sources and old caches remain in place. Local build objects avoid sync/SMB
        locks; source saves still report actual access errors and retain buffers.
        Ordinary local projects keep their hidden project build workspace.
        """
        target = Path(project_dir or self.sketch_dir_path)
        from src.modules.file_access import is_sync_managed_path
        if is_sync_managed_path(target):
            from src.modules.platform_runtime import app_cache_dir
            identity = hashlib.sha256(str(target).casefold().encode("utf-8")).hexdigest()[:24]
            return app_cache_dir() / "sync_workspaces" / identity
        # Network shares on every OS build in fast local storage: Windows UNC and
        # mapped drives, and Linux SMB/NFS/GVfs mounts (writing thousands of
        # objects to a share made every compile slow).
        if not is_network_storage(target):
            return None
        proj_hash = hashlib.sha1(str(target).lower().encode("utf-8")).hexdigest()[:12]
        proj_name = re.sub(r'[^A-Za-z0-9_.-]', '_', target.name) or "project"
        core_store = os.environ.get("PLATFORMIO_CORE_DIR")
        base = Path(core_store).resolve() if core_store else SCRIPT_DIR.resolve()
        return base / "remote_workspaces" / f"{proj_name}_{proj_hash}"

    def _project_cache_root(self, project_dir: Optional[Path] = None) -> Path:
        """The sketch's own hidden build cache folder, without creating it."""
        return get_project_build_cache_root(project_dir or self.sketch_dir_path, create=False)

    def _claim_workspace(self, action: str):
        """One Compile or Upload of a sketch at a time, across MCU Flasher and Lite windows."""
        from main.core.compiled_cache import claim_operation
        try:
            return claim_operation(self._effective_cache_root(self.sketch_dir_path))
        except BlockingIOError:
            message = (f"{action} did not start: this sketch is compiling or uploading in another "
                       "MCU Flasher or Lite window. Try again when it finishes.")
        except OSError as error:
            message = f"{action} did not start: the sketch's build folder could not be locked ({error})."
        self.emit("console:log", {"text": message, "tag": "warning", "newline": True})
        self.emit("notification", {"title": f"{action} waits", "message": message, "type": "warning"})
        return None

    def _effective_cache_root(self, project_dir: Optional[Path] = None) -> Path:
        """Return the effective build cache root for this sketch.
        Uses fast local storage for remote/UNC network projects, and the project's
        hidden .mcu_flasher_build_cache directory for local sketches.
        """
        target = Path(project_dir or self.sketch_dir_path)
        remote_root = self._remote_workspace_root(target)
        if remote_root is not None:
            remote_root.mkdir(parents=True, exist_ok=True)
            try:
                hide_generated_directory(remote_root.parent)
                hide_generated_directory(remote_root)
            except Exception:
                pass
            return remote_root
        return get_project_build_cache_root(target)

    def _find_cached_firmware_binary(self, board_name: str | None = None) -> Optional[Path]:
        """Find firmware only inside the selected native target's workspace."""
        if not self.sketch_dir_path or not (board_name or self.current_board):
            return None
        try:
            if self._needs_recompile(board_name)[0]:
                return None
            build = self._board_build_dir(board_name)
            for name in ("firmware.bin", "firmware.hex", "firmware.uf2", "firmware.elf"):
                candidate = build / name
                if candidate.is_file() and not candidate.is_symlink() and candidate.stat().st_size > 0:
                    return candidate
        except OSError:
            pass
        return None

    def _restore_project_compile_state(self) -> bool:
        """Restore a remembered target; its own receipt remains authoritative."""
        if not self.sketch_dir_path or not self.sketch_dir_path.is_dir():
            return False
        try:
            remembered = get_project_remembered_board(str(self.sketch_dir_path))
            target = self.current_board or remembered
            if not target:
                cache_file = self._effective_cache_root(self.sketch_dir_path) / ".mcu_gui_cache.json"
                if cache_file.is_file() and cache_file.stat().st_size <= 1024 * 1024:
                    data = json.loads(cache_file.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        target = str(data.get("last_board") or "")
            return self._load_compile_cache(target) if target else False
        except (OSError, ValueError, TypeError):
            return False

    def _save_compile_cache(self, board_name: str | None = None, source_hash: str | None = None,
                            build_metadata: dict | None = None, build_inputs: dict | None = None) -> bool:
        """Certify successful output in this native board's private workspace."""
        from main.core import compiled_cache
        target = board_name or self.current_board
        if not self.sketch_dir_path or not target:
            return False
        try:
            source_hash = source_hash or self._hash_sources(target)
            board_key = self._board_cache_key(target)
            compiled_cache.write_receipt(self._board_workspace_dir(target), board_key=board_key,
                                         board_name=target, source_hash=source_hash, metadata=build_metadata,
                                         build_inputs=build_inputs)
            self._last_source_hash, self._last_compiled_board = source_hash, target
            metadata = getattr(self, "_build_metadata_by_board", {})
            if not isinstance(metadata, dict):
                metadata = {}
            metadata[board_key] = dict(build_metadata or {})
            self._build_metadata_by_board = metadata
            # The project index remembers targets, while receipts certify reuse.
            cache_file = self._effective_cache_root(self.sketch_dir_path) / ".mcu_gui_cache.json"
            data = {}
            if cache_file.is_file() and cache_file.stat().st_size <= 1024 * 1024:
                try:
                    data = json.loads(cache_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
            if not isinstance(data, dict):
                data = {}
            boards = data.get("boards", {})
            boards = dict(boards) if isinstance(boards, dict) else {}
            key = f"{compiled_cache.host_namespace()}/{board_key}"
            boards[key] = {"board": target, "source_hash": source_hash, "timestamp": time.time()}
            # Bound remembered metadata; never evict any board's actual build folder.
            while len(boards) > 512:
                del boards[next(iter(boards))]
            data = {"schema": 2, "last_board": target, "last_source_hash": source_hash, "boards": boards}
            write_generated_text(cache_file, json.dumps(data, indent=2, sort_keys=True) + "\n")
            set_project_remembered_board(str(self.sketch_dir_path), target)
            return True
        except Exception as exc:
            try:
                compiled_cache.invalidate_receipt(self._board_workspace_dir(target))
            except (OSError, ValueError):
                pass
            self.emit("console:log", {"text": f"Saved-build verification could not be recorded: {exc}",
                                      "tag": "warning", "newline": True})
            return False

    def _load_compile_cache(self, board_name: str | None = None) -> bool:
        """Restore metadata for this exact native target, without flat-cache fallback."""
        from main.core import compiled_cache
        self._last_source_hash, self._last_compiled_board = "", ""
        target = board_name or self.current_board
        if not self.sketch_dir_path or not target:
            return False
        try:
            board_key = self._board_cache_key(target)
            receipt = compiled_cache.read_receipt(self._board_workspace_dir(target))
            if not receipt or receipt.get("board_key") != board_key or receipt.get("host") != compiled_cache.host_namespace():
                return False
            self._last_source_hash = str(receipt.get("source_hash") or "")
            self._last_compiled_board = target
            metadata = getattr(self, "_build_metadata_by_board", {})
            if not isinstance(metadata, dict):
                metadata = {}
            metadata[board_key] = dict(receipt.get("metadata") or {})
            self._build_metadata_by_board = metadata
            return bool(self._last_source_hash)
        except (OSError, ValueError, TypeError):
            return False

    def _needs_recompile(self, board_name: str | None = None) -> tuple[bool, str]:
        """Reuse only a certified build for the current source bytes and target."""
        target = board_name or self.current_board
        if not target:
            return True, "no board selected"
        if not self.sketch_dir_path:
            return True, "no sketch folder loaded"
        try:
            if self._resolve_board_info(target).get("backend") == "arduino-cli":
                from main.core.arduino_backend import cached_build_status
                return cached_build_status(self, target)
            if any(getattr(self, "modified_files", {}).values()):
                return True, "unsaved modifications in editor"
            from main.core import compiled_cache
            valid, reason = compiled_cache.validate_receipt(self._board_workspace_dir(target),
                board_key=self._board_cache_key(target), source_hash=self._hash_sources(target))
            return not valid, reason
        except Exception as exc:
            return True, f"cache check error: {exc}"

    def check_can_skip_compile(self, board_name: str | None = None) -> bool:
        """Check whether a precompiled firmware binary exists and source code has not changed."""
        if self.is_micropython:
            return False
        needs_recomp, _ = self._needs_recompile(board_name)
        return not needs_recomp

    def update_skip_compile_availability(self) -> None:
        """Evaluate whether skip compile is possible and notify the UI.

        A single worker coalesces requests through a generation counter.
        Older results cannot overwrite the latest source/target state, and
        rapid editor changes cannot create unbounded fingerprint threads.
        """
        with self._skip_compile_check_lock:
            self._skip_compile_check_gen += 1
            if self._skip_compile_check_running:
                return
            self._skip_compile_check_running = True

        def _bg() -> None:
            while not self._stop_port_monitor.is_set():
                with self._skip_compile_check_lock:
                    my_gen = self._skip_compile_check_gen
                try:
                    available = self.check_can_skip_compile()
                except Exception:
                    available = False
                with self._skip_compile_check_lock:
                    if my_gen != self._skip_compile_check_gen:
                        continue  # Coalesce edits into one latest pending check.
                    self._skip_compile_check_running = False
                self.emit("skip_compile:availability", available)
                return
            with self._skip_compile_check_lock:
                self._skip_compile_check_running = False

        try:
            threading.Thread(target=_bg, name="MCU_SkipCompileCheck", daemon=True).start()
        except Exception as exc:
            with self._skip_compile_check_lock:
                self._skip_compile_check_running = False
            self.emit("skip_compile:availability", False)
            self.emit("notification", {"title": "Cached-build check", "type": "warning",
                                       "message": f"Cached-build check could not start: {exc}"})

    def check_can_skip_compile_for_upload(self, board_name: str | None = None) -> bool:
        """Check this board's saved build on the upload worker before reuse.

        The user's Skip Compile choice remains authoritative. A checked option
        still requires unchanged source/target/configuration and firmware bytes.
        """
        target_board = board_name or self.current_board
        if not target_board or not self.sketch_dir_path:
            return False

        try:
            if self._needs_recompile(target_board)[0]:
                return False
            if self._resolve_board_info(target_board).get("backend") == "arduino-cli":
                return True

            # For ESP platforms, also verify the fast-upload binaries exist
            binfo = self._resolve_board_info(target_board)
            platform = str(binfo.get("platform", "")).lower()
            if platform in ("espressif32", "espressif8266"):
                fast_bins = self._locate_soft_reset_fast_binaries(
                    self.sketch_dir_path, target_board, platform,
                    build_dir=self._board_build_dir(target_board), skip_mtime_check=True,
                )
                if fast_bins is None:
                    return False

            return True
        except Exception:
            return False

    def _clean_temporary_compile_artifacts(self, cache_root: Path) -> None:
        """Remove partial binaries, lock files, and temp files left behind by an interrupted compile.
        Ensures the project remains 100% recompilable and rebuildable.
        """
        try:
            from main.core.compiled_cache import invalidate_receipt
            invalidate_receipt(cache_root)
            env_dir = cache_root / ".pio" / "build" / "mcu_env"
            if env_dir.is_dir():
                for fname in ("firmware.bin", "firmware.hex", "firmware.uf2", "firmware.elf", "firmware.map"):
                    p = env_dir / fname
                    if p.is_file():
                        try:
                            ensure_file_writable(p)
                            p.unlink(missing_ok=True)
                        except Exception:
                            pass
                for pattern in ("*.tmp", "*.lock", "*~"):
                    for tmp_f in env_dir.glob(pattern):
                        try:
                            ensure_file_writable(tmp_f)
                            tmp_f.unlink(missing_ok=True)
                        except Exception:
                            pass
            self._last_source_hash = ""
            self.update_skip_compile_availability()
        except Exception:
            pass

    def _clean_board_cache(self, board_name: str | None = None) -> bool:
        """Wipe the board build directory and SCons signature state to recover from cache corruption."""
        try:
            cache_root = self._board_workspace_dir(board_name)
            from main.core.compiled_cache import invalidate_receipt
            invalidate_receipt(cache_root)
            build_dir = cache_root / ".pio" / "build"
            if build_dir.exists() and not robust_rmtree(build_dir):
                return False
            for sconsign in cache_root.glob(".sconsign*"):
                try:
                    ensure_file_writable(sconsign)
                    sconsign.unlink(missing_ok=True)
                except Exception:
                    pass
            for sconsign in (cache_root / ".pio").glob(".sconsign*"):
                try:
                    ensure_file_writable(sconsign)
                    sconsign.unlink(missing_ok=True)
                except Exception:
                    pass
            self._clean_temporary_compile_artifacts(cache_root)
            self._last_source_hash = ""
            self.update_skip_compile_availability()
            return True
        except Exception:
            return False

    def _kill_active_process_tree(self, process=None) -> None:
        """Forcefully terminate the active compiler process and all child processes recursively.
        Prevents compiler or linker child processes from lingering and holding file locks on Windows.
        """
        proc = process if process is not None else getattr(self, "_active_process", None)
        if not proc or proc.poll() is not None:
            return
        try:
            pid = proc.pid
            if sys.platform == "win32":
                import psutil
                # Snapshot descendants while the parent's Popen handle is live.
                # psutil rechecks each child's identity; Popen.kill targets the
                # original Windows process handle rather than a recycled PID.
                parent = psutil.Process(pid)
                children = parent.children(recursive=True) if proc.poll() is None else []
                for child in reversed(children):
                    try:
                        child.kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                if proc.poll() is None:
                    proc.kill()
            else:
                import signal
                if os.getpgid(pid) == pid:
                    os.killpg(pid, signal.SIGKILL)
                else:
                    proc.kill()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    @staticmethod
    def _parse_size_value(value) -> int | None:
        text = str(value or "").strip().lower()
        if not text:
            return None
        multipliers = {"k": 1024, "kb": 1024, "m": 1024 ** 2, "mb": 1024 ** 2}
        match = re.fullmatch(r"(0x[0-9a-f]+|\d+(?:\.\d+)?)\s*(kb|mb|k|m)?", text)
        if not match:
            return None
        number = match.group(1)
        base = int(number, 16) if number.startswith("0x") else float(number)
        return int(base * multipliers.get(match.group(2) or "", 1))

    def _platformio_ini_path(self, project_dir: Path | None = None, board_name: str | None = None) -> Path:
        """Return the generated configuration for this native target's workspace."""
        return self._board_workspace_dir(board_name, project_dir) / "platformio.ini"

    def _pio_env_name(self, board_name: str | None = None) -> str:
        """Stable PlatformIO [env:...] name / .pio/build subfolder for a given board."""
        name = board_name or getattr(self, "current_board", "") or ""
        if not name:
            return "mcu_env"
        digest = self._board_cache_key(name).rsplit("_", 1)[-1]
        return f"mcu_{digest}"

    def _board_workspace_dir(self, board_name: str | None = None, project_dir: Path | None = None) -> Path:
        """Keep source staging, config, objects and images per native exact target."""
        from main.core.compiled_cache import host_namespace
        project = project_dir or self.sketch_dir_path
        if not project:
            raise RuntimeError("No sketch loaded")
        target = board_name or self.current_board
        if not target:
            raise RuntimeError("No board selected")
        return self._effective_cache_root(project) / "boards" / host_namespace() / self._board_cache_key(target)

    def _board_build_dir(self, board_name: str | None = None) -> Path:
        """Canonical PlatformIO output for this board, framework and native host."""
        return self._board_workspace_dir(board_name) / ".pio" / "build" / "mcu_env"

    def _has_prior_build(self, board_name: str | None = None) -> bool:
        """Require output in this exact target's folder; never search shared output."""
        try:
            return self._find_cached_firmware_binary(board_name) is not None
        except (OSError, RuntimeError):
            return False

    def _project_option(self, name: str) -> str | None:
        """Read one scalar option from the generated PlatformIO environment."""
        try:
            ini_path = self._platformio_ini_path()
            if not ini_path.is_file():
                return None
            content = ini_path.read_text(encoding="utf-8", errors="replace")
            match = re.search(
                rf"^\s*{re.escape(name)}\s*=\s*([^;#\r\n]+)",
                content, re.IGNORECASE | re.MULTILINE,
            )
            return match.group(1).strip() if match else None
        except Exception:
            return None

    def _resolve_platform_upload_metadata(self) -> dict:
        """Resolve PlatformIO's exact board/debug/upload options locally."""
        board_info = self._resolve_board_info()
        platform_name = str(board_info.get("platform", "") or "")
        board_id = str(board_info.get("board", "") or "")
        configured_debug = self._project_option("debug_tool")
        cache_key = (platform_name, board_id, configured_debug or "")
        cache = getattr(self, "_platform_upload_metadata_cache", {})
        if cache_key in cache:
            return dict(cache[cache_key])

        result = {
            "debug": None,
            "available": ["esptool"],
            "current": "esptool",
            "max_ram": None,
            "max_flash": None,
            "partitions": None,
        }
        try:
            core_dir = Path(os.environ.get("PLATFORMIO_CORE_DIR", ""))
            platform_dir = core_dir / "platforms" / platform_name
            if platform_dir.is_dir():
                from platformio.platform.factory import PlatformFactory  # type: ignore
                platform = PlatformFactory.new(str(platform_dir))
                board: Any = platform.board_config(board_id)
                debug_tools = board.get("debug.tools", {}) or {}
                if debug_tools:
                    current_debug = board.get_debug_tool_name(configured_debug)
                    onboard = sorted(
                        key for key, value in debug_tools.items()
                        if (value or {}).get("onboard")
                    )
                    external = sorted(
                        key for key, value in debug_tools.items()
                        if not (value or {}).get("onboard")
                    )
                    parts = [f"DEBUG: Current ({current_debug})"]
                    if onboard:
                        parts.append(f"On-board ({', '.join(onboard)})")
                    if external:
                        parts.append(f"External ({', '.join(external)})")
                    result["debug"] = " ".join(parts)

                protocols = set(board.get("upload.protocols", []) or [])
                protocols.add("esptool")
                result["available"] = sorted(protocols)
                result["max_ram"] = int(board.get("upload.maximum_ram_size", 0) or 0) or None
                result["max_flash"] = int(board.get("upload.maximum_size", 0) or 0) or None
                result["partitions"] = board.get("build.partitions")
        except Exception:
            pass

        if not hasattr(self, "_platform_upload_metadata_cache"):
            self._platform_upload_metadata_cache = {}
        self._platform_upload_metadata_cache[cache_key] = dict(result)
        return result

    def _cached_build_metadata(self, fast_bins: dict) -> dict:
        """Show metadata only from the selected target's verified build receipt."""
        from main.core import compiled_cache
        target = self.current_board
        try:
            if Path(fast_bins.get("firmware", "")).parent != self._board_build_dir(target):
                return {}
            # This operation's final byte check captured display-only metadata
            # before starting esptool. Do not stall its connected output with
            # another complete library/image scan just to paint these rows.
            captured = fast_bins.get("display_metadata")
            if isinstance(captured, dict):
                return dict(captured)
            workspace = self._board_workspace_dir(target)
            valid, _ = compiled_cache.validate_receipt(workspace, board_key=self._board_cache_key(target),
                                                      source_hash=self._hash_sources(target))
            if not valid:
                return {}
            receipt = compiled_cache.read_receipt(workspace)
            return dict(receipt.get("metadata") or {}) if receipt else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _partition_upload_capacity(self, fast_bins: dict,
                                   default_size: int | None,
                                   default_scheme: str | None = None) -> int | None:
        """Resolve the selected app partition size without starting SCons."""
        scheme = self._project_option("board_build.partitions") or default_scheme
        if not scheme:
            return default_size
        scheme_path = Path(scheme)
        names = [scheme_path.name]
        if not scheme_path.suffix:
            names.append(scheme_path.name + ".csv")
        candidates: list[Path] = []
        if scheme_path.is_absolute():
            candidates.append(scheme_path)
        else:
            if self.sketch_dir_path:
                candidates.extend(self.sketch_dir_path / name for name in names)
            boot_app0 = fast_bins.get("boot_app0")
            if boot_app0:
                candidates.extend(Path(boot_app0).parent / name for name in names)
            try:
                packages_dir = Path(os.environ.get("PLATFORMIO_CORE_DIR", "")) / "packages"
                for framework in packages_dir.glob("framework-arduinoespressif32*"):
                    candidates.extend(framework / "tools" / "partitions" / name for name in names)
                    candidates.extend(framework / "partitions" / name for name in names)
            except Exception:
                pass

        csv_path = next((path for path in candidates if path.is_file()), None)
        if csv_path is None:
            return default_size
        try:
            for raw in csv_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                fields = [field.strip() for field in line.split(",")]
                if len(fields) < 5:
                    continue
                p_type, subtype = fields[1].lower(), fields[2].lower()
                if p_type in ("0", "app") and subtype in ("factory", "ota_0"):
                    return self._parse_size_value(fields[4]) or default_size
        except Exception:
            pass
        return default_size

    @staticmethod
    def _format_platformio_memory_row(label: str, used: int, maximum: int) -> str:
        ratio = float(used) / float(maximum) if maximum else 0.0
        blocks = max(0, min(10, int(round(10 * ratio))))
        bar = ("=" * blocks).ljust(10)
        prefix = "RAM:  " if label.lower() == "ram" else "Flash:"
        return (
            f"{prefix} [{bar}] {ratio: 6.1%} "
            f"(used {int(used)} bytes from {int(maximum)} bytes)"
        )

    def _derive_build_usage_from_elf(self, fast_bins: dict, platform_meta: dict) -> dict:
        """Fallback for pre-upgrade caches: reproduce PIO's ESP size regexes."""
        fw_path = fast_bins.get("firmware", "")
        if not fw_path:
            return {}
        elf_path = Path(fw_path).with_suffix(".elf")
        if not elf_path.is_file():
            return {}
        try:
            from elftools.elf.elffile import ELFFile  # type: ignore
            with elf_path.open("rb") as handle:
                elf = ELFFile(handle)
                sections = {
                    section.name: int(section.data_size)
                    for section in elf.iter_sections()
                }
        except Exception:
            return {}

        platform_name = fast_bins.get("platform")
        if platform_name == "espressif32":
            flash_names = (
                ".iram0.text", ".iram0.vectors", ".dram0.data",
                ".flash.text", ".flash.rodata",
            )
            ram_names = (".dram0.data", ".dram0.bss", ".noinit")
        elif platform_name == "espressif8266":
            flash_names = (".text", ".data", ".rodata", ".irom0.text")
            ram_names = (".data", ".rodata", ".bss", ".noinit")
        else:
            return {}

        flash_used = sum(sections.get(name, 0) for name in flash_names)
        ram_used = sum(sections.get(name, 0) for name in ram_names)
        max_ram = platform_meta.get("max_ram")
        max_flash = self._partition_upload_capacity(
            fast_bins,
            platform_meta.get("max_flash"),
            platform_meta.get("partitions"),
        )
        result = {}
        if ram_used and max_ram:
            result["ram"] = self._format_platformio_memory_row("RAM", ram_used, max_ram)
        if flash_used and max_flash:
            result["flash"] = self._format_platformio_memory_row("Flash", flash_used, max_flash)
        return result

    def _fast_upload_metadata_lines(self, fast_bins: dict) -> list[tuple[str, str]]:
        """Return the compact PlatformIO metadata block for direct upload."""
        cached = self._cached_build_metadata(fast_bins)
        platform_meta = self._resolve_platform_upload_metadata()
        derived = {}
        if not cached.get("ram") or not cached.get("flash"):
            derived = self._derive_build_usage_from_elf(fast_bins, platform_meta)

        rows: list[tuple[str, str]] = []
        # Keep metadata clean by displaying only actual memory usage (RAM & Flash)
        # without verbose debugger probe / JTAG method listings.

        ram_line = cached.get("ram") or derived.get("ram")
        if ram_line:
            rows.append((f"  {ram_line}", "info"))

        flash_line = cached.get("flash") or derived.get("flash")
        if flash_line:
            rows.append((f"  {flash_line}", "info"))

        if not ram_line and not flash_line:
            fw_size = fast_bins.get("firmware_size")
            if fw_size:
                rows.append((f"  Firmware binary size: {int(fw_size):,} bytes", "info"))

        rows.append(("", "normal"))
        return rows

    def _probe_board_details(self, port: str, info: dict, upload_log=None) -> bool:
        """Actual Board for every non-ESP family: its bootloader, USB bridge and specs.

        Classic AVR bootloaders are asked for the chip's signature before avrdude runs; when
        one does not answer, avrdude's own signature line fills the table (``UploadLog``).
        Never raises and never stops the upload.
        """
        try:
            from main.core.chip_probe import board_report
            title, fields, warning = board_report(port, info)
        except Exception as error:
            self.emit("console:log", {"text": f"  Chip details unavailable: {error}", "tag": "dim", "newline": True})
            return False
        if title is None:
            if upload_log is not None:
                upload_log.chip_extra = list(fields)
            return False
        if not fields:
            return False
        self._print_info_box(title, fields)
        if warning:
            self.emit("console:log", {"text": f"  {warning}", "tag": "warning", "newline": True})
        if upload_log is not None:
            upload_log._chip_shown = True
        return True

    def _probe_chip_info(self, port: str) -> bool:
        """Connect to the chip via esptool and print hardware info to the build console."""
        esp = None
        try:
            # pyrefly: ignore [missing-import]
            import esptool

            if not hasattr(esptool, "get_default_connected_device"):
                self.emit("console:log", {
                    "text": "  esptool version too old for chip probe (need ≥ 4.x).",
                    "tag": "warning",
                    "newline": True,
                })
                return False

            try:
                if sys.platform != "win32":
                    from main.platforms.ubuntu_esptool import connect_chip
                    esp = connect_chip(
                        esptool, serial_list=[port], port=port,
                        connect_attempts=3, initial_baud=115200,
                    )
                else:
                    esp = esptool.get_default_connected_device(
                        serial_list=[port],
                        port=port,
                        connect_attempts=3,
                        initial_baud=115200,
                    )
            except Exception:
                time.sleep(0.5)
                if sys.platform != "win32":
                    from main.platforms.ubuntu_esptool import connect_chip
                    esp = connect_chip(
                        esptool, serial_list=[port], port=port,
                        connect_attempts=3, initial_baud=115200,
                    )
                else:
                    esp = esptool.get_default_connected_device(
                        serial_list=[port],
                        port=port,
                        connect_attempts=3,
                        initial_baud=115200,
                    )

            if esp is None:
                return False

            esp_device: Any = esp
            try:
                esp_device = esp_device.run_stub()
            except Exception:
                pass

            chip_model = getattr(esp_device, "CHIP_NAME", "Unknown")

            try:
                features = ", ".join(esp_device.get_chip_features())
            except Exception:
                features = "N/A"

            try:
                mac_bytes = esp_device.read_mac()
                mac = ":".join(f"{b:02X}" for b in mac_bytes)
            except Exception:
                mac = "N/A"

            try:
                crystal = esp_device.get_crystal_freq()
                crystal_str = f"{crystal} MHz"
            except Exception:
                crystal_str = "N/A"

            try:
                flash_str = "N/A"
                try:
                    # pyrefly: ignore [missing-import]
                    from esptool.cmds import detect_flash_size, attach_flash
                    attach_flash(esp_device)
                    detected = detect_flash_size(esp_device)
                    if detected:
                        flash_str = detected
                except Exception:
                    pass

                if flash_str == "N/A":
                    try:
                        # pyrefly: ignore [missing-import]
                        from esptool.cmds import DETECTED_FLASH_SIZES
                        raw = esp_device.flash_id()
                        if isinstance(raw, int):
                            size_id = (raw >> 16) & 0xFF
                            flash_str = DETECTED_FLASH_SIZES.get(size_id, "N/A")
                    except Exception:
                        pass
            except Exception:
                flash_str = "N/A"

            # Exactly what this chip reports: package and revision, PSRAM, USB mode.
            try:
                description = str(esp_device.get_chip_description() or chip_model)
            except Exception:
                description = chip_model
            psram = re.search(r"(?:Embedded\s+)?PSRAM\s+(\d+\s*MB(?:\s*\([^)]*\))?)", features, re.IGNORECASE)
            usb_mode = ""
            try:
                usb_mode = str(esp_device.get_usb_mode() or "")
            except Exception:
                pass
            fields = [("Chip", description), ("Features", features)]
            if psram:
                fields.append(("PSRAM", psram.group(1)))
            fields += [("Flash Size", f"{flash_str} (detected)" if flash_str != "N/A" else "Not reported"),
                       ("Crystal", crystal_str), ("MAC Address", mac)]
            if usb_mode:
                fields.append(("USB Mode", usb_mode))
            try:
                from main.core.chip_probe import usb_fields
                fields += usb_fields(port)
            except Exception:
                pass
            self._print_chip_info_box(chip_model, fields)
            return True
        except Exception as e:
            self.emit("console:log", {
                "text": f"  Chip probe failed: {e}",
                "tag": "warning",
                "newline": True,
            })
            self.emit("console:log", {
                "text": "  (Continuing with upload anyway...)",
                "tag": "dim",
                "newline": True,
            })
            return False
        finally:
            if esp is not None:
                try:
                    esp._port.close()
                except Exception:
                    pass
            time.sleep(0.3)

    def _compat_cache_file(self) -> Path | None:
        """Path of the per-project compatible-devices cache JSON."""
        if not self.sketch_dir_path:
            return None
        return get_project_build_cache_root(self.sketch_dir_path) / ".mcu_gui_compat_cache.json"

    def _save_compat_cache(self, boards, reasons, src_hash) -> None:
        try:
            path = self._compat_cache_file()
            if path is None:
                return
            payload = {
                "hash": src_hash,
                "boards": sorted(boards),
                "reasons": list(reasons),
                "updated_at": datetime.now().strftime("%H:%M:%S"),
            }
            write_generated_text(path, json.dumps(payload, indent=2))
        except Exception:
            pass

    def _load_compat_cache(self) -> None:
        """Reload the compatible-devices list cached at the last successful compile."""
        cached = None
        path = None
        try:
            path = self._compat_cache_file()
            if path and path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                cached = {
                    "boards": set(data.get("boards", [])),
                    "reasons": list(data.get("reasons", [])),
                    "hash": str(data.get("hash", "")),
                    "updated_at": str(data.get("updated_at", "")),
                }
        except Exception:
            cached = None
            try:
                if path:
                    path.unlink(missing_ok=True)
            except Exception:
                pass
        self._compat_cache = cached

        if not cached:
            self._compat_full_state = None
            initial_lines = [
                ("", "normal"),
                ("  Compatible devices are detected when this project is compiled.", "dim"),
                ("  Click 'Compile' (or 'Upload') to generate the list.", "dim"),
            ]
            self.emit("compat_devices:updated", {
                "lines": initial_lines,
                "content": initial_lines,
                "data": {"state": "empty"},
                "status": "Compile to see compatible devices",
            })
            return

        try:
            current_hash = self._hash_sources()
        except Exception:
            current_hash = ""
        # Names saved before a board's copies became one row.
        cached["boards"] = {name for name in map(SUPPORTED_BOARDS.canonical, cached["boards"]) if name}
        stale = cached.get("hash", "") != current_hash
        status = ("Compile again to update this list" if stale
                  else self._compat_status(len(cached["boards"]), cached.get("updated_at", "")))
        state = {
            "boards": cached["boards"],
            "reasons": cached["reasons"],
            "stale": stale,
            "updated_at": cached.get("updated_at", ""),
            "status": status,
        }
        self._compat_full_state = state
        self._render_compat_from_state(state)

    def _build_compat_content(self, boards, reasons, stale: bool = False,
                              filter_text: str | None = None,
                              updated_at: str | None = None) -> list[tuple[str, str]]:
        total = len(SUPPORTED_BOARDS)
        sketch_name = self.sketch_dir_path.name if self.sketch_dir_path else "—"

        if filter_text:
            needle = filter_text.strip().lower()
            filtered = {b for b in boards if needle in b.lower()}
        else:
            needle = None
            filtered = boards

        family_order = ["ESP32-S3", "ESP32-C6", "ESP32-C3", "ESP32-S2",
                        "ESP32-C2", "ESP32", "ESP32 (other)",
                        "ESP8266", "ESP8266 (other)", "Arduino AVR", "Uno"]
        groups: dict[str, list[str]] = {}
        for b in filtered:
            groups.setdefault(
                _board_family(b, SUPPORTED_BOARDS.get(b, {}).get("platform")), []
            ).append(b)
        for names in groups.values():
            names.sort(key=str.lower)

        lines: list[tuple[str, str]] = []

        def _add(text: str, tag: str = "normal") -> None:
            lines.append((text, tag))

        _add("  " + "─" * 46, "dim")
        _add(f"  COMPATIBLE DEVICES — {sketch_name}", "system")
        if stale:
            cache_state = getattr(self, "_compat_cache", None) or {}
            last = updated_at or cache_state.get("updated_at") or "-"
            _add(f"  Sources changed since the last compile — recompile to refresh. (last: {last})", "warning")
        if needle:
            filter_str = (filter_text or "").strip()
            if filtered:
                _add(f"  {len(filtered)} of {len(boards)} boards match '{filter_str}'.", "dim")
            else:
                _add(f"  No boards match '{filter_str}'.", "error")
        else:
            _add(f"  {len(boards)} of {total} supported boards pass the static check.",
                 "success" if boards else "error")
        if not reasons and len(boards) == total:
            _add("  No platform-specific APIs detected — likely portable across all boards.", "dim")
        _add("  " + "─" * 46, "dim")
        _add("")

        if not filtered:
            _add("  No compatible boards found.", "error")
        else:
            for fam in family_order:
                if fam not in groups:
                    continue
                names = groups.pop(fam)
                _add(f"  {fam}  ({len(names)})", "success")
                for name in names:
                    _add(f"      • {name}", "normal")
                _add("")
            for fam, names in groups.items():
                _add(f"  {fam}  ({len(names)})", "success")
                for name in names:
                    _add(f"      • {name}", "normal")
                _add("")

        if reasons:
            _add("  Excluded / cautioned because:", "warning")
            for r in reasons:
                _add(f"      - {r}", "warning")
            _add("")

        _add("  Static estimate from headers, API calls, GPIO range, flash size and", "dim")
        _add("    PSRAM metadata — not a guarantee. The selected board must still", "dim")
        _add("    expose the used pins on its physical variant.", "dim")
        return lines

    def _render_compat_from_state(self, state: dict, filter_text: str | None = None) -> None:
        lines = self._build_compat_content(
            state["boards"], state["reasons"],
            stale=state.get("stale", False),
            filter_text=filter_text,
            updated_at=state.get("updated_at"),
        )
        status = state.get("status", "")
        self.emit("compat_devices:updated", {
            "lines": lines,
            "content": lines,
            "data": self._compat_data(state),
            "status": status,
        })

    @staticmethod
    def _compat_status(count: int, updated_at: str) -> str:
        return f"{count} of {len(SUPPORTED_BOARDS)} boards" + (f"   {updated_at}" if updated_at else "")

    def _compat_data(self, state: dict) -> dict:
        """The analysis as records, for the Compatible Devices cards."""
        boards = []
        for name in sorted(state["boards"], key=str.lower):
            info = SUPPORTED_BOARDS.get(name, {})
            family = _board_family(name, info.get("platform"))
            mcu = str(info.get("mcu") or "")
            boards.append({"name": name, "family": family, "mcu": mcu,
                           "search": " ".join((name, family, mcu, str(info.get("board") or ""),
                                               str(info.get("pio_name") or ""))).lower()})
        return {"state": "ready", "sketch": self.sketch_dir_path.name if self.sketch_dir_path else "",
                "total": len(SUPPORTED_BOARDS), "stale": bool(state.get("stale")), "boards": boards,
                "updated_at": state.get("updated_at") or "", "reasons": list(state["reasons"]),
                "selected": getattr(self, "current_board", "")}

    def _get_compat_analysis(self) -> tuple[set, list]:
        try:
            current_hash = self._hash_sources()
        except Exception:
            current_hash = ""
        cached = getattr(self, "_compat_cache", None)
        if cached and not cached.get("error") and cached.get("hash") == current_hash:
            return cached["boards"], cached["reasons"]
        try:
            self._refresh_compatible_devices()
        except Exception:
            pass
        return set(), []

    def _refresh_compatible_devices(self, force: bool = False):
        self._compat_analysis_gen = getattr(self, "_compat_analysis_gen", 0) + 1
        gen = self._compat_analysis_gen
        self.emit("compat_devices:updated", {
            "lines": [
                ("", "normal"),
                ("  Analyzing sketch compatibility in background...", "dim"),
            ],
            "content": [
                ("", "normal"),
                ("  Analyzing sketch compatibility in background...", "dim"),
            ],
            "data": {"state": "analyzing"},
            "status": "Checking compatible devices…",
        })
        threading.Thread(
            target=self._compat_worker_thread,
            args=(gen,),
            daemon=True,
            name=f"MCU_CompatWorker_{gen}",
        ).start()

    def _compat_worker_thread(self, gen: int):
        try:
            if not self.sketch_dir_path:
                return
            boards, reasons = detect_board_compatibility(self.sketch_dir_path)
            res = {
                "gen": gen,
                "boards": boards,
                "reasons": reasons,
                "hash": self._hash_sources(),
            }
        except Exception as exc:
            res = {"gen": gen, "error": str(exc)}
        self._render_compatible_devices(res)

    def _render_compatible_devices(self, result: dict) -> None:
        gen = result.get("gen")
        if gen is not None and gen != getattr(self, "_compat_analysis_gen", 0):
            return

        if result.get("error"):
            self._compat_full_state = None
            err_lines = [
                ("  Compatibility analysis failed:", "error"),
                (f"  {result['error']}", "error"),
            ]
            self.emit("compat_devices:updated", {
                "lines": err_lines,
                "content": err_lines,
                "data": {"state": "error", "message": str(result["error"])},
                "status": "Compatibility check failed",
            })
            return

        boards: set[str] = result["boards"]
        reasons: list[str] = result["reasons"]
        now = datetime.now().strftime("%H:%M:%S")
        self._compat_cache = {
            "boards": boards,
            "reasons": reasons,
            "hash": result.get("hash", ""),
            "updated_at": now,
        }
        status = self._compat_status(len(boards), now)
        self._compat_full_state = {
            "boards": boards,
            "reasons": reasons,
            "stale": False,
            "updated_at": now,
            "status": status,
        }
        self._render_compat_from_state(self._compat_full_state)
        self._save_compat_cache(boards, reasons, result.get("hash", ""))

    def filter_compatible_devices(self, filter_text: str):
        state = getattr(self, "_compat_full_state", None)
        if not state:
            return
        self._render_compat_from_state(state, filter_text=filter_text)

    def _project_files_changed(self, operation: str, target: Path, old_file: Path | None = None,
                               *, content: str | None = None, activate: bool = False) -> None:
        """Refresh source consumers without treating a root edit as a project switch."""
        for changed in (target, old_file):
            if changed is not None:
                _sketch_ram_cache.invalidate(changed)
        if old_file is not None:
            texts = getattr(self, "_editor_texts", {})
            loaded = texts.pop(_editor_text_key(old_file), None)
            if loaded is not None:
                texts[_editor_text_key(target)] = loaded
        if content is not None:
            _note_editor_text(self, target, content)  # The open tab takes this text without reading the file.
        self._project_files_revision = getattr(self, "_project_files_revision", 0) + 1
        self.update_skip_compile_availability()
        payload = {
            "path": str(self.sketch_dir_path), "operation": operation,
            "file": str(target), "old_file": str(old_file) if old_file else "",
            "revision": self._project_files_revision,
        }
        if content is not None:
            payload["content"] = content
        if activate:
            payload["activate"] = True  # The user asked for this file: open its tab.
        self.emit("project:files", payload)
        # Reuse the serialized metadata writer. A source revision makes this
        # update distinct even while the board/port selection stays the same.
        self._sync_project_hardware_state()

    def _file_has_unsaved_changes(self, target: Path) -> bool:
        wanted = os.path.normcase(os.path.abspath(target))
        return any(dirty and os.path.normcase(os.path.abspath(path)) == wanted
                   for path, dirty in list(getattr(self, "modified_files", {}).items()))

    def add_project_file(self, filename: str, *, activate: bool = False) -> dict[str, Any]:
        """Create a new source/header file in the sketch folder; ``activate`` opens its tab."""
        if self.is_busy or getattr(self, "active_operation", None) is not None:
            return {"success": False, "error": "Modifying project files is not allowed while an action is in progress."}
        if not self.sketch_dir_path or not self.sketch_dir_path.is_dir() or is_application_codebase_dir(self.sketch_dir_path):
            return {"success": False, "error": "Cannot modify files in the MCU Flasher application folder."}
        clean_name = filename.strip()
        if not clean_name or Path(clean_name).name != clean_name or "/" in clean_name or "\\" in clean_name:
            return {"success": False, "error": "Filename cannot be empty."}
        target = self._new_file_home(clean_name)
        if target.exists() or (self.sketch_dir_path / clean_name).exists():
            return {"success": False, "error": f"File '{clean_name}' already exists."}
        ext = target.suffix.lower()
        if ext not in self.project_source_extensions:
            return {"success": False, "error": f"Use one of these extensions: {', '.join(sorted(self.project_source_extensions))}."}

        content = ""
        if ext in (".h", ".hpp"):
            content = "#pragma once\n"
        elif ext == ".md":
            content = f"# {target.stem}\n"
        elif self._is_main_file(target) and ext == ".ino":
            from main.core.project_scaffold import INO_MAIN_TEMPLATE
            content = INO_MAIN_TEMPLATE

        try:
            watcher = getattr(self, "ai_watcher", None)
            target.parent.mkdir(parents=True, exist_ok=True)
            with watcher.user_file_operation(target) if watcher else nullcontext():
                with target.open("x", encoding="utf-8") as stream:
                    stream.write(content)
            self._project_files_changed("add", target, content=content, activate=activate)
            return {"success": True, "path": str(target)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _project_file(self, name: str) -> Path:
        """A source by its tab name: in the sketch folder, its src, src/h or src/cpp, or its data/."""
        from main.core.file_utils import (C_SOURCE_EXTENSIONS, SOURCE_FOLDERS, WEB_EXTENSIONS, WEB_FOLDER,
                                          organized_destination)
        root = self.sketch_dir_path / name
        code = SOURCE_FOLDERS if Path(name).suffix.lower() in C_SOURCE_EXTENSIONS else ()
        for candidate in (root, organized_destination(self.sketch_dir_path, name),
                          *(self.sketch_dir_path / folder / name for folder in code), self.sketch_dir_path / WEB_FOLDER / name):
            if candidate.is_file() and (candidate.parent.name != WEB_FOLDER or candidate.suffix.lower() in WEB_EXTENSIONS):
                return candidate
        return root

    def _new_file_home(self, name: str) -> Path:
        """C++ sketches keep new headers in src/h and new sources in src/cpp."""
        if self.is_micropython:
            return self.sketch_dir_path / name
        from main.core.file_utils import organized_destination
        return organized_destination(self.sketch_dir_path, name)

    def has_web_bundle(self) -> bool:
        """True when the open sketch already has its Web Bundle (data/index.html)."""
        from main.core.file_utils import WEB_FOLDER
        root = self.sketch_dir_path
        try:
            return bool(root) and (Path(root) / WEB_FOLDER / "index.html").is_file()
        except OSError:
            return False

    def add_web_bundle(self) -> dict[str, Any]:
        """The + chip's Web Bundle: data/index.html, style.css and app.js for the board's LittleFS."""
        if self.is_busy or getattr(self, "active_operation", None) is not None:
            return {"success": False, "error": "Modifying project files is not allowed while an action is in progress."}
        if not self.sketch_dir_path or not self.sketch_dir_path.is_dir() or is_application_codebase_dir(self.sketch_dir_path):
            return {"success": False, "error": "Open a sketch first."}
        from main.core.file_utils import WEB_FOLDER
        from main.core.sketch_layout import WEB_BUNDLE_FILES, web_bundle
        watcher = getattr(self, "ai_watcher", None)
        targets = [path for path in (self.sketch_dir_path / WEB_FOLDER / name for name in WEB_BUNDLE_FILES)
                   if not path.exists()]
        try:
            # The AI edit watcher reads data/: files the app writes itself are no AI edit. Existing ones stay as they are.
            with watcher.user_file_operation(*targets) if watcher else nullcontext():
                created = web_bundle(self.sketch_dir_path)
        except (OSError, ValueError) as error:
            return {"success": False, "error": str(error)}
        for path in created:
            self._project_files_changed("add", path, content=path.read_text(encoding="utf-8"), activate=path.name == "index.html")
        names = [path.name for path in created]
        return {"success": True, "created": names,
                "message": "Created data/" + ", data/".join(names) + "." if names
                else "data/ already has " + ", ".join(WEB_BUNDLE_FILES[:-1]) + " and " + WEB_BUNDLE_FILES[-1] + "."}

    def rename_project_file(self, old_name: str, new_name: str) -> dict[str, Any]:
        """Rename a file in the sketch folder."""
        if self.is_busy or getattr(self, "active_operation", None) is not None:
            return {"success": False, "error": "Modifying project files is not allowed while an action is in progress."}
        if not self.sketch_dir_path or not self.sketch_dir_path.is_dir() or is_application_codebase_dir(self.sketch_dir_path):
            return {"success": False, "error": "Cannot modify files in the MCU Flasher application folder."}
        old_file = self._project_file(old_name.strip())
        new_file = self._new_file_home(new_name.strip())
        if any(not name.strip() or Path(name.strip()).name != name.strip() or "/" in name or "\\" in name
               for name in (old_name, new_name)) or old_file.is_symlink() or new_file.is_symlink():
            return {"success": False, "error": "Use a source filename in the project root."}
        if new_file.suffix.lower() not in self.project_source_extensions:
            return {"success": False, "error": "Choose a supported sketch file extension."}
        if self._is_main_file(old_file):
            return {"success": False, "error": "Keep the main sketch’s filename so the project can reopen."}
        if not old_file.is_file():
            return {"success": False, "error": f"File '{old_name}' not found."}
        if new_file.exists():
            return {"success": False, "error": f"File '{new_name}' already exists."}
        if self._file_has_unsaved_changes(old_file):
            return {"success": False, "error": f"Save or discard unsaved changes in '{old_file.name}' before renaming it."}
        try:
            watcher = getattr(self, "ai_watcher", None)
            new_file.parent.mkdir(parents=True, exist_ok=True)
            with watcher.user_file_operation(old_file, new_file) if watcher else nullcontext():
                old_file.rename(new_file)
            if getattr(self, "active_file_path", "") == str(old_file):
                self.active_file_path = str(new_file)
            getattr(self, "modified_files", {}).pop(str(old_file), None)
            self._project_files_changed("rename", new_file, old_file)
            return {"success": True, "path": str(new_file)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_project_file(self, filename: str) -> dict[str, Any]:
        """Move a file from the sketch folder into its hidden ``bak`` folder; nothing is erased."""
        if self.is_busy or getattr(self, "active_operation", None) is not None:
            return {"success": False, "error": "Modifying project files is not allowed while an action is in progress."}
        if not self.sketch_dir_path or not self.sketch_dir_path.is_dir() or is_application_codebase_dir(self.sketch_dir_path):
            return {"success": False, "error": "Cannot modify files in the MCU Flasher application folder."}
        target = self._project_file(filename.strip())
        if not filename.strip() or Path(filename.strip()).name != filename.strip() or "/" in filename or "\\" in filename or target.is_symlink():
            return {"success": False, "error": "Use a source filename in the project root."}
        if not target.is_file():
            return {"success": False, "error": f"File '{filename}' not found."}
        if self._file_has_unsaved_changes(target):
            return {"success": False, "error": f"Save or discard unsaved changes in '{target.name}' before deleting it."}
        if self._is_main_file(target) and target.name not in self.duplicate_main_files():
            return {"success": False, "error": "The project needs its main sketch file."}
        all_sources = [path for path in get_sketch_files_fast(self.sketch_dir_path, self.project_source_extensions)
                       if not is_app_instruction_note(path)]
        if len(all_sources) <= 1:
            return {"success": False, "error": "Cannot delete the only source file in the project."}
        try:
            from main.core.project_bak import move_to_bak
            watcher = getattr(self, "ai_watcher", None)
            with watcher.user_file_operation(target) if watcher else nullcontext():
                kept = move_to_bak(self.sketch_dir_path, target)
            getattr(self, "modified_files", {}).pop(str(target), None)
            if getattr(self, "active_file_path", "") == str(target):
                self.active_file_path = ""
            self._project_files_changed("delete", target)
            return {"success": True, "bak": str(kept)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def run_action(self, action: str) -> dict[str, Any]:
        """Dispatch named action from editor or detached controls."""
        act = (action or "").strip().lower()
        if act == "compile":
            self.compile_sketch()
        elif act == "upload":
            self.upload_sketch()
        elif act == "stop":
            self.stop_operation()
        elif act == "clean":
            self.clean_cache()
        elif act == "soft_reset":
            self.soft_reset()
        elif act == "hard_reset":
            self.hard_reset()
        elif act == "save_all":
            self.save_all_files()
        elif act == "reload":
            # Reload the currently active editor file from disk
            sig = self._get_qt_signals()
            if sig:
                sig.file_reload_requested.emit()
        return {"success": True, "action": act}

    def on_editor_content_change(self):
        """Callback invoked by the Monaco Editor iframe on buffer content changes."""
        self.skip_compile = False
        self.emit("skip_compile:availability", False)

    def validate_existing_project_folder(self, folder_path: str) -> dict[str, Any]:
        """Check a folder or preview an explicitly selected standalone Python file."""
        from main.core.python_project_import import inspect_python_import, is_shared_folder
        from src.modules.micropython_tools import project_environment_record

        request = Path(folder_path).expanduser().absolute()
        python_source = request if request.suffix.lower() == ".py" and request.is_file() else None
        try:
            folder = request.resolve()
        except (OSError, RuntimeError):
            folder = request
        if folder.is_file():
            folder = folder.parent
        documents = _paths_refer_to_same_location(folder, _system_documents_directory())
        if documents and python_source is None:
            return {
                "success": False,
                "error": "Select a sketch folder inside Documents, not the Documents folder itself.",
            }

        def preview_import(path):
            try:
                plan = inspect_python_import(path)
            except (OSError, ValueError) as error:
                return {"success": False, "error": str(error)}
            return {"success": False, "python_import": plan, "error":
                    "Open this file from the project selector to give it its own sketch folder."}

        if python_source and (documents or is_shared_folder(folder)):
            return preview_import(python_source)
        ghost_language = ghost_project_language(folder)
        if ghost_language == ARDUINO:
            return {"success": True, "folder": str(folder), "source": "", "language": ARDUINO}
        result = inspect_sketch_root(folder)
        if ghost_language == MICROPYTHON and result.get("language") != MICROPYTHON:
            return {"success": False, "error": "This MicroPython sketch needs a root main.py file."}
        if result.get("language") == MICROPYTHON:
            if not python_source and is_shared_folder(folder):
                return {"success": False, "error": "Select the Python file or a dedicated sketch folder."}
            if result["success"] or ghost_language or project_environment_record(folder):
                return result
        if python_source:
            return preview_import(python_source)
        if not result.get("language") and folder.is_dir() and not is_shared_folder(folder):
            named_script = folder / f"{folder.name}.py"
            if named_script.is_file():
                candidate = preview_import(named_script)
                plan = candidate.get("python_import")
                if plan and plan.micropython:
                    return candidate
        return result

    def import_standalone_python(self, plan) -> Path:
        """Move the file only after the selector has confirmed its import plan."""
        from main.core import config
        from main.core.config_store import config_lock
        from main.core.python_project_import import import_python_file

        if self.is_busy or getattr(self, "active_operation", None) is not None:
            raise RuntimeError("Wait for the active operation before importing a Python file.")
        with config_lock(config.LOCAL_GUI_CONFIG):
            if find_project_window(plan.source.parent) or find_project_window(plan.folder):
                raise ValueError("Close the matching project window before moving its Python file.")
            return import_python_file(plan)

    def rename_arduino_sketch_folder(self, folder_path: str, name: str) -> Path:
        """Apply the selector's confirmed rename to the currently verified main sketch."""
        from main.core import config
        from main.core.config_store import config_lock

        if self.is_busy or getattr(self, "active_operation", None) is not None:
            raise RuntimeError("Wait for the current action before renaming the sketch folder.")
        folder = Path(folder_path).resolve(strict=True)
        problem = sketch_name_problem(name)
        if problem:
            raise ValueError(problem)
        validation = self.validate_existing_project_folder(str(folder))
        if validation.get("rename_to") != name:
            raise ValueError("The main sketch changed. Select the folder again.")
        destination = folder.with_name(name)
        with config_lock(config.LOCAL_GUI_CONFIG):
            if find_project_window(folder) or find_project_window(destination):
                raise ValueError("Close the matching sketch window before renaming its folder.")
            _rename_entry(folder, destination)
        return destination

    def rename_sketch_project(self, folder_path: str, name: str) -> dict[str, Any]:
        """Rename a sketch where it lies: its folder and, for Standard Arduino, its main ``.ino`` (the file
        with ``setup()`` and ``loop()``); a MicroPython sketch keeps ``main.py``. Recent projects follow
        it. This window's own project reopens under the new name; the caller ended its sessions and saved
        it first. A sketch open in another window is refused."""
        from main.core import config
        from main.core.config_store import config_lock
        from main.core.simulator_link import find_simulator

        if (self.is_busy or getattr(self, "active_operation", None) is not None
                or getattr(self, "_current_op_phase", None) is not None):
            return {"success": False, "error": "Wait for the current action to finish before renaming the sketch."}
        problem = sketch_name_problem(name)
        if problem:
            return {"success": False, "error": problem}
        try:
            folder = Path(folder_path).resolve(strict=True)
        except OSError:
            return {"success": False, "error": f"The sketch folder no longer exists: {folder_path}"}
        validation = self.validate_existing_project_folder(str(folder))
        if not validation.get("success") or Path(validation.get("folder", "")) != folder:
            return {"success": False, "error": validation.get("error") or "Select the sketch folder itself."}
        current = bool(self.sketch_dir_path) and Path(self.sketch_dir_path).resolve() == folder
        if current and (getattr(self, "is_ghost_sketch", False) is True or any(self.modified_files.values())):
            return {"success": False, "error": "Save the sketch before renaming it."}
        if name == folder.name:
            return {"success": True, "path": str(folder), "renamed": False}
        if validation.get("duplicate_main"):
            return {"success": False, "error": validation.get("warning") or "Keep one main sketch before renaming."}
        destination = folder.with_name(name)
        source = Path(validation["source"])
        main_suffix = {".c": ".c", ".s": ".S"}.get(source.suffix.lower(), ".ino")
        main = folder / f"{name}{main_suffix}" if validation.get("language") != MICROPYTHON else None
        try:  # The open file, kept open under the new folder (a file in a subfolder too).
            relative = str(Path(self.active_file_path).resolve().relative_to(folder)) if current and self.active_file_path else ""
        except (OSError, ValueError):
            relative = ""
        with config_lock(config.LOCAL_GUI_CONFIG):
            if find_project_window(folder, exclude_self=current) or find_project_window(destination):
                return {"success": False, "error": "Close the sketch's other MCU Flasher window before renaming it."}
            if find_simulator(folder):
                return {"success": False, "error": "Close the sketch in MCU Simulator before renaming it."}
            taken = [path for path in (destination, main) if path is not None and path.exists()
                     and not (path.name.casefold() == (folder if path == destination else source).name.casefold())]
            if taken:
                return {"success": False, "error": f"{taken[0].name} already exists. Choose another sketch name."}
            if current and getattr(self, "ai_watcher", None):
                self.ai_watcher.bind_project(None)  # Windows refuses to rename a watched folder.
            renamed = []
            try:
                if main is not None and source.name != main.name:
                    _rename_entry(source, main)
                    renamed.append((main, source))
                    # The MCU Simulator's circuit carries the main sketch's name.
                    circuit, named = source.with_suffix(".mcusim"), main.with_suffix(".mcusim")
                    if circuit.is_file() and (not named.exists() or named.name.casefold() == circuit.name.casefold()):
                        _rename_entry(circuit, named)
                        renamed.append((named, circuit))
                _rename_entry(folder, destination)
            except OSError as error:
                for now, before in reversed(renamed):
                    try:
                        _rename_entry(now, before)
                    except OSError:
                        pass
                if current and getattr(self, "ai_watcher", None):
                    self.ai_watcher.bind_project(folder)
                return {"success": False, "error": f"The sketch could not be renamed: {error}"}
            replace_recent_project(str(folder), str(destination))
        if relative == source.name and main is not None:
            relative = main.name
        result = {"success": True, "renamed": True, "path": str(destination), "old_path": str(folder),
                  "language": validation.get("language", ARDUINO)}
        if current:
            # The refresh: this window reopens the sketch under its new name.
            opened = self.open_project(str(destination), active_file=str(destination / relative) if relative else None)
            if not opened.get("success"):
                result["warning"] = opened.get("error") or "Reopen the renamed sketch from Recent."
        return result

    def open_project(self, folder_path: str, active_file: Optional[str] = None) -> dict[str, Any]:
        """Open and switch to an existing sketch directory or code file."""
        if (self.is_busy or getattr(self, "active_operation", None) is not None
                or getattr(self, "_current_op_phase", None) is not None):
            self.emit("notification", {
                "title": "Action in Progress",
                "message": "Changing project is not allowed while an action is in progress.",
                "type": "warning",
            })
            return {
                "success": False,
                "error": "Changing project is not allowed while an action is in progress.",
            }

        target = Path(folder_path).resolve()
        if target.is_file():
            active_file = str(target)
            p = target.parent
        elif target.is_dir():
            p = target
        else:
            return {"success": False, "error": f"Path does not exist: {folder_path}"}

        selected = Path(active_file) if active_file else None
        validation_path = selected if selected and selected.suffix.lower() == ".py" and selected.parent == p else p
        validation = self.validate_existing_project_folder(str(validation_path))
        # As in the project selector: an invalid sketch reports its own problem;
        # only a valid MicroPython sketch or import waits for ESP-IDF.
        if ((validation.get("success") and validation.get("language") == MICROPYTHON)
                or getattr(validation.get("python_import"), "micropython", False)):
            from src.modules.micropython_tools import idf_ready
            if not idf_ready():
                return {"success": False, "esp_idf_required": True,
                        "error": "Install ESP-IDF before opening this MicroPython sketch."}
        if not validation.get("success"):
            return validation
        p = Path(validation["folder"])

        # Check if project is already active in another window
        owner = find_project_window(p)
        if owner and owner.get("pid") != os.getpid():
            focus_project_window(owner.get("hwnd", 0), owner.get("pid", 0))
            self.emit("notification", {
                "title": "Project Already Open",
                "message": f"The sketch '{p.name}' is already open in another window. Switched focus to it.",
                "type": "warning",
            })
            return {
                "success": False,
                "error": f"The project '{p.name}' is already open in another window.",
                "already_open": True,
                "owner_pid": owner.get("pid"),
            }

        # Claim before any project mutation. A simultaneous opener must lose
        # this claim without touching the project's files.
        language = validation.get("language", ARDUINO)

        def prepare_python():
            try:
                ensure_project_venv(p)
            except OSError as error:
                raise RuntimeError(f"Could not create the project’s .venv. {error}") from error

        claim_options = {"prepare": prepare_python} if language == MICROPYTHON else {}
        try:
            claimed = set_active_sketch_dir(str(p), hwnd=getattr(self, "_hwnd", 0), **claim_options)
        except (RuntimeError, ValueError) as error:
            return {"success": False, "error": str(error)}
        if not claimed:
            owner = find_project_window(p, exclude_self=True)
            if owner:
                focus_project_window(owner.get("hwnd", 0), owner.get("pid", 0))
            return {"success": False, "already_open": bool(owner),
                    "error": "Project is already open in another window." if owner else
                             "Could not register the project. Check that your settings folder is writable."}

        previous_sketch = getattr(self, "sketch_dir_path", None)
        switching = bool(previous_sketch) and Path(previous_sketch) != p
        self.sketch_dir_path = p
        self.project_language = language
        if switching:
            self._release_hardware_for_new_sketch()
        else:
            self._match_board_to_language()
        self._apply_flavour_upload_speed()
        self._cloud_project_link = None
        self.refresh_cloud_project_link()
        ghost = is_ghost_project(p)
        self._ghost_project_path = p if ghost else None
        if not ghost:
            add_recent_project(str(p))

        # Enforce file hiding and cleanup immediately upon opening sketch
        try:
            hide_internal_project_metadata(p)
        except Exception:
            pass
        if language != MICROPYTHON and not ghost:
            # Standard Arduino sketches keep headers in src/h and src/hpp, sources in src/cpp and src/c,
            # assembly in src/S; quoted includes follow them.
            try:
                from main.core.sketch_layout import organize
                moved = organize(p)
            except OSError as error:
                moved = []
                self.emit("notification", {"title": "Sketch files not organized", "type": "warning",
                                           "message": f"Could not organize .h, .hpp, .cpp, .c and .S files into src/: {error}"})
            if moved:
                # Housekeeping, not build output: the Build Console keeps only what an action printed.
                self.emit("notification", {"title": "Sketch files organized", "type": "info",
                                           "message": "Organized " + ", ".join(old.name for old, _new in moved)
                                           + " into their src/ folders; includes were updated."})

        # Update config
        if not ghost:
            cfg = load_gui_config()
            cfg["last_sketch_dir"] = str(p)
            save_gui_config(cfg)

        files = self.get_project_files()
        if active_file and any(f["path"] == active_file for f in files):
            self.active_file_path = active_file
        else:
            self.active_file_path = files[0]["path"] if files else ""
        self.modified_files.clear()
        self._editor_texts = {}

        payload = {
            "path": str(p),
            "name": p.name,
            "files": files,
            "active_file": self.active_file_path,
            "language": language,
        }
        if ghost:
            payload["is_ghost"] = True
        conflict = self.duplicate_main_files()
        if conflict:
            from main.core.sketch_project import duplicate_main_message
            payload["main_conflict"] = conflict
            self.emit("notification", {"title": "Two main sketches", "type": "warning",
                                       "message": duplicate_main_message(conflict)})
        self.emit("project:updated", payload)

        # Auto-detect sketch baud rate from Serial.begin(...) in background
        def _bg_detect_baud():
            try:
                detected_baud = self._detect_sketch_baud_rate()
                if detected_baud:
                    self.set_baud_rate(int(detected_baud), allow_reset=False)
            except Exception:
                pass
        if not self.is_micropython:
            threading.Thread(target=_bg_detect_baud, name="MCU_DetectBaud", daemon=True).start()

        self.emit("notification", {
            "title": "Project Opened",
            "message": f"Loaded sketch: {p.name}",
            "type": "info",
        })
        if not self.is_micropython:
            self._restore_project_compile_state()
        self.update_skip_compile_availability()
        self._load_compat_cache()
        self._sync_project_hardware_state(p)

        # Bind AI review manager and watcher to the new sketch project
        if hasattr(self, "ai_review_manager") and self.ai_review_manager:
            self.ai_review_manager.bind_project(p)
            take_dismissed = getattr(self.ai_review_manager, "take_dismissed_reviews", None)
            dismissed = take_dismissed() if callable(take_dismissed) else []
            if isinstance(dismissed, list) and dismissed:
                names = ", ".join(item.get("fileName", "") for item in dismissed[:4])
                if len(dismissed) > 4:
                    names += f" and {len(dismissed) - 4} more"
                self.emit("notification", {
                    "title": "Earlier AI review closed",
                    "message": (f"{names} changed while this project was not open in MCU Flasher. "
                                "The file was kept as it is and that change is not reviewed."),
                    "type": "info",
                })
        if hasattr(self, "ai_watcher") and self.ai_watcher:
            self.ai_watcher.bind_project(p)
            reviews = self.ai_review_manager.get_ai_edit_reviews()
            if reviews:
                sig_bus = self._get_qt_signals()
                if sig_bus and hasattr(sig_bus, "ai_review_requested"):
                    sig_bus.ai_review_requested.emit(reviews[0].get("path", ""))

        return {"success": True, "project": payload}

    def open_project_window(self, folder_path: str) -> dict[str, Any]:
        """Explicitly open another sketch without changing this window's state."""
        if (self.is_busy or getattr(self, "active_operation", None) is not None
                or getattr(self, "_current_op_phase", None) is not None):
            message = "Opening or changing projects is not allowed while an action is in progress."
            self.emit("notification", {
                "title": "Action in Progress", "message": message, "type": "warning",
            })
            return {"success": False, "error": message}
        target = Path(folder_path).resolve()
        folder = target.parent if target.is_file() else target
        validation_path = target if target.is_file() and target.suffix.lower() == ".py" else folder
        validation = self.validate_existing_project_folder(str(validation_path))
        if not validation.get("success"):
            return validation
        folder = Path(validation["folder"])
        owner = find_project_window(folder)
        if owner:
            focused = focus_project_window(owner.get("hwnd", 0), owner.get("pid", 0))
            return {"success": focused, "already_open": True,
                    "owner_pid": owner.get("pid", 0), "owner_hwnd": owner.get("hwnd", 0),
                    "error": "The project is already open. Select its window from your desktop."}
        try:
            from src.modules.private_python_guard import is_running_private_python
            if not is_running_private_python():
                return {"success": False, "error": "Open projects using the application's private runtime."}
            interpreter = Path(sys.executable)
            if sys.platform == "win32" and (interpreter.parent / "pythonw.exe").is_file():
                interpreter = interpreter.parent / "pythonw.exe"
            args = [str(interpreter), "-B", str(SCRIPT_DIR / "mcu_flash_gui.py"),
                    "--new-window", "--project", str(target)]
            options = {"cwd": str(SCRIPT_DIR), "stdin": subprocess.DEVNULL,
                       "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if sys.platform == "win32":
                options["creationflags"] = subprocess.CREATE_NO_WINDOW
            else:
                options["start_new_session"] = True
            child = subprocess.Popen(args, **options)
            # Retain handles for nonblocking early-exit reporting, never replay.
            pending = getattr(self, "_project_window_processes", [])
            self._project_window_processes = [p for p in pending if p.poll() is None] + [child]
            from PySide6.QtCore import QTimer
            QTimer.singleShot(2000, self._check_project_window_startup)
            return {"success": True, "pid": child.pid, "opened_new_window": True}
        except (OSError, ValueError) as exc:
            return {"success": False, "error": f"Could not open project window: {exc}"}

    def _check_project_window_startup(self) -> None:
        pending = []
        for child in getattr(self, "_project_window_processes", []):
            code = child.poll()
            if code is None:
                pending.append(child)
            elif code != 0:
                self.emit("notification", {"title": "Project window failed to open",
                          "message": f"The new window exited with code {code}. Check logs/gui_crash.log.",
                          "type": "error"})
        self._project_window_processes = pending

    def open_project_picker(self) -> str:
        """Open native folder browser dialog."""
        if (self.is_busy or getattr(self, "active_operation", None) is not None
                or getattr(self, "_current_op_phase", None) is not None):
            return ""
        if sys.platform != "win32":
            from PySide6.QtWidgets import QFileDialog, QWidget
            parent = self._window if isinstance(self._window, QWidget) else None
            selected = QFileDialog.getExistingDirectory(parent, "Open sketch project", str(self.sketch_dir_path))
            if selected and Path(selected).is_dir() and not is_application_codebase_dir(selected):
                return selected
            return ""
        if self._window and hasattr(self._window, "create_file_dialog"):
            try:
                import webview
                res = self._window.create_file_dialog(
                    webview.FOLDER_DIALOG, directory=str(self.sketch_dir_path)
                )
                if res and len(res) > 0:
                    return str(res[0])
            except Exception:
                pass

        # Fallback to PowerShell FolderBrowserDialog
        try:
            cmd = [
                "powershell", "-NoProfile", "-Command",
                "[System.Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms') | Out-Null; "
                "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
                f"$f.SelectedPath = '{str(self.sketch_dir_path)}'; "
                "$f.ShowNewFolderButton = $true; "
                "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $f.SelectedPath }"
            ]
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=30,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            )
            out = result.stdout.strip()
            if out and Path(out).is_dir() and not is_application_codebase_dir(out):
                return out
        except Exception:
            pass
        return ""

    def open_file_picker(self) -> str:
        """Open native file browser dialog for .ino, .cpp, .c, .h files."""
        if sys.platform != "win32":
            from PySide6.QtWidgets import QFileDialog, QWidget
            parent = self._window if isinstance(self._window, QWidget) else None
            selected, _ = QFileDialog.getOpenFileName(
                parent, "Open sketch source", str(self.sketch_dir_path),
                "Arduino, C/C++ & Assembly Files (*.ino *.cpp *.c *.h *.hpp *.S *.s *.md);;All files (*)",
            )
            if selected and Path(selected).is_file() and not is_application_codebase_dir(Path(selected).parent):
                return selected
            return ""
        if self._window and hasattr(self._window, "create_file_dialog"):
            try:
                import webview
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG,
                    directory=str(self.sketch_dir_path),
                    file_types=('Arduino, C/C++ & Assembly Files (*.ino;*.cpp;*.c;*.h;*.hpp;*.S;*.md)', 'All files (*.*)')
                )
                if res and len(res) > 0:
                    selected = str(res[0])
                    if not is_application_codebase_dir(Path(selected).parent):
                        return selected
            except Exception:
                pass

        # Fallback to PowerShell OpenFileDialog
        try:
            cmd = [
                "powershell", "-NoProfile", "-Command",
                "[System.Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms') | Out-Null; "
                "$f = New-Object System.Windows.Forms.OpenFileDialog; "
                f"$f.InitialDirectory = '{str(self.sketch_dir_path)}'; "
                "$f.Filter = 'Arduino, C/C++ & Assembly (*.ino;*.cpp;*.c;*.h;*.hpp;*.S;*.md)|*.ino;*.cpp;*.c;*.h;*.hpp;*.S;*.md|All files (*.*)|*.*'; "
                "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $f.FileName }"
            ]
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=30,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            )
            out = result.stdout.strip()
            if out and Path(out).is_file() and not is_application_codebase_dir(Path(out).parent):
                return out
        except Exception:
            pass
        return ""

    def get_default_project_parent(self) -> str:
        """Return the default parent directory for new projects."""
        try:
            if self.sketch_dir_path and not self.is_ghost_sketch and self.sketch_dir_path.is_dir() and not is_application_codebase_dir(self.sketch_dir_path) and not is_application_codebase_dir(self.sketch_dir_path.parent):
                return str(self.sketch_dir_path.parent)
            docs = Path.home() / "Documents" / "Arduino"
            if docs.is_dir():
                return str(docs)
            return str(Path.home() / "Documents")
        except Exception:
            return str(Path.home())

    def create_ghost_project(self, open_in_new_window: bool = False, *, language: str = ARDUINO,
                             main_extension: str = ".ino") -> dict[str, Any]:
        """Open a fresh local sketch that does not yet have a permanent location."""
        if (self.is_busy or getattr(self, "active_operation", None) is not None
                or getattr(self, "_current_op_phase", None) is not None):
            return {"success": False, "error": "Wait for the current action before opening Ghost Sketch."}
        if language == MICROPYTHON:
            from src.modules.micropython_tools import idf_ready
            if not idf_ready():
                return {"success": False, "error": "Install ESP-IDF before creating a MicroPython Ghost Sketch."}
        path = None
        try:
            path = (create_ghost_project_path(language, main_extension=main_extension) if main_extension != ".ino"
                    else create_ghost_project_path(language))
            result = (self.open_project_window(str(path)) if open_in_new_window
                      else self.open_project(str(path)))
            if not result.get("success"):
                discard_ghost_project_path(path)
            result.setdefault("path", str(path))
            return result
        except Exception as exc:
            if path is not None and self.sketch_dir_path != path:
                try:
                    discard_ghost_project_path(path)
                except (OSError, ValueError):
                    pass
            return {"success": False, "error": str(exc)}

    def save_ghost_project(self, destination: str, sketch_name: str | None = None) -> dict[str, Any]:
        """Publish acknowledged editor bytes and remap the active project in place.

        With ``sketch_name``, ``destination`` is the folder to save in and the sketch
        gets its own folder there, named like the Arduino IDE does: ``MySketch``, or
        ``MySketch (1)``, ``(2)``… when taken, with the main .ino renamed to match.
        Without it, ``destination`` is an explicit absent or empty project folder.
        The caller flushes every editor model first and blocks editing through
        the returned model-remap acknowledgement. This method never reloads
        editor buffers or changes selected hardware and serial/terminal state.
        """
        if (self.is_busy or getattr(self, "active_operation", None) is not None
                or getattr(self, "_current_op_phase", None) is not None
                or self._operation_worker_alive()):
            return {"success": False, "error": "Wait for the current action before saving Ghost Sketch."}
        if not self.is_ghost_sketch:
            return {"success": False, "error": "The current project is not a Ghost Sketch."}
        if not str(destination).strip():
            return {"success": False, "cancelled": True}
        if any(getattr(self, "modified_files", {}).values()):
            return {"success": False, "error": "Save all editor buffers before choosing a permanent Ghost Sketch location."}
        self._ghost_project_operation = True
        old = self.sketch_dir_path
        try:
            renames: dict[str, str] = {}
            if sketch_name is not None:
                from main.core.ghost_sketch import plan_ghost_save
                parent = Path(destination).expanduser().resolve()
                if is_application_codebase_dir(parent):
                    return {"success": False, "error": "Choose a folder outside the MCU Flasher application."}
                planned, renames = plan_ghost_save(old, parent, sketch_name)
                destination = str(planned)
            target = Path(destination).expanduser().resolve()
            if is_application_codebase_dir(target):
                return {"success": False, "error": "Choose a folder outside the MCU Flasher application."}
            if find_project_window(target):
                return {"success": False, "error": "The selected project is already open in another window."}
            target = promote_ghost_project(old, destination, renames=renames)
            if self.is_micropython:
                try:
                    ensure_project_venv(target)
                except (OSError, RuntimeError, ValueError) as error:
                    return {"success": False, "saved_path": str(target),
                            "error": f"The sources were saved to {target}. Creating its .venv failed. {error}"}
            # Every tab moves to the saved copy, src/ and data/ files too, so
            # nothing is left editing the Ghost once it is deleted.
            from main.core.ghost_sketch import ghost_source_files
            mapping = {str(old / name): str(target / renames.get(name, name))
                       for name in ghost_source_files(old)
                       if (target / renames.get(name, name)).is_file()}
            if not mapping:
                return {"success": False, "saved_path": str(target), "error":
                        "The saved source list could not be read. Ghost Sketch remains open."}
            if not set_active_sketch_dir(str(target), hwnd=getattr(self, "_hwnd", 0)):
                return {"success": False, "saved_path": str(target), "error":
                        f"Sources were copied to {target}, but the project could not be registered. Ghost Sketch remains open."}
            self.sketch_dir_path = target
            self._ghost_project_path = None
            self._cloud_project_link = None
            self.active_file_path = mapping.get(self.active_file_path, "")
            self.modified_files = {mapping[path]: dirty for path, dirty in self.modified_files.items() if path in mapping}
            loaded = getattr(self, "_editor_texts", {})
            moved = {_editor_text_key(before): _editor_text_key(after) for before, after in mapping.items()}
            self._editor_texts = {after: loaded[before] for before, after in moved.items() if before in loaded}
            _sketch_ram_cache.invalidate()
            files = self.get_project_files()
            if not self.active_file_path:
                self.active_file_path = files[0]["path"] if files else ""
            self.skip_compile = False
            self._last_source_hash = self._last_compiled_board = ""
            self._project_files_revision = getattr(self, "_project_files_revision", 0) + 1
            payload = {"path": str(target), "name": target.name, "files": files,
                       "active_file": self.active_file_path, "is_ghost": False,
                       "language": self.project_language,
                       "operation": "ghost_saved", "preserve_buffers": True,
                       "old_path": str(old), "path_mapping": mapping}
            result = {"success": True, "project": payload, "old_path": str(old), "path_mapping": mapping}
            # Publication and project ownership have committed. Auxiliary
            # failures must still return the mapping so editor models can move
            # to the saved paths, preserving their undo/selection identity.
            warnings = []
            for name in ("ai_review_manager", "ai_watcher"):
                owner = getattr(self, name, None)
                if owner:
                    try:
                        owner.bind_project(target)
                    except Exception:
                        warnings.append("AI file watching could not attach; reopen the saved project to retry.")
            try:
                self.emit("project:updated", payload)
            except Exception:
                warnings.append("The workspace location display could not refresh.")
            try:
                add_recent_project(str(target))
                cfg = load_gui_config()
                cfg["last_sketch_dir"] = str(target)
                if not save_gui_config(cfg):
                    raise OSError("Project preferences could not be saved.")
            except Exception:
                warnings.append("The remembered project location could not be updated.")
            try:
                self.update_skip_compile_availability()
                self._sync_project_hardware_state(target)
            except Exception:
                warnings.append("Project status could not refresh; reopen the saved project to retry.")
            if warnings:
                result["warning"] = "The sketch was saved. " + " ".join(dict.fromkeys(warnings))
            return result
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        finally:
            self._ghost_project_operation = False

    def release_saved_ghost(self, project_path: str) -> dict[str, Any]:
        """Delete the Ghost once the editor has moved to its saved copy."""
        if (self.is_busy or getattr(self, "active_operation", None) is not None
                or getattr(self, "_current_op_phase", None) is not None):
            return {"success": False, "error": "Ghost Sketch is still in use by the current action."}
        try:
            if not str(project_path).strip():
                return {"success": False, "error": "No original Ghost Sketch was supplied."}
            original = Path(project_path).absolute()
            if original == self.sketch_dir_path or not is_ghost_project(original):
                return {"success": False, "error": "Only an inactive owned Ghost Sketch can be released."}
            # The owner wants the Ghost gone once it is saved (Dec 16), AI edit
            # history included: the saved copy is the project from now on.
            # A queued write to the old folder could recreate its cache during
            # deletion. Let the writers finish off Qt before releasing it.
            state_writer = getattr(self, "_hardware_state_thread", None)
            if state_writer and state_writer.is_alive():
                state_writer.join(timeout=2.0)
                with self._hardware_state_lock:
                    active = self._hardware_state_active_payload
                    pending = self._hardware_state_pending
                if (active and active[1] == str(original)) or (pending and pending[0] == original):
                    return {"success": False, "error": f"Temporary sketch retained at {original} while its connection state is being saved."}
            from src.dbs.dbs_create import flush_notifications
            if not flush_notifications():
                return {"success": False, "error": f"Temporary sketch retained at {original} while notification history is being saved."}
            if find_project_window(original, exclude_self=True):
                return {"success": False, "error": f"Temporary sketch retained at {original} because another window is using it."}
            return self.discard_ghost_project(str(original))
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def discard_ghost_project(self, project_path: str = "") -> dict[str, Any]:
        """Release a Ghost after accepted close/switch or acknowledged promotion."""
        if (self.is_busy or getattr(self, "active_operation", None) is not None
                or getattr(self, "_current_op_phase", None) is not None):
            return {"success": False, "error": "Ghost Sketch is still in use by the current action."}
        try:
            target = Path(project_path) if project_path else self.sketch_dir_path
            if not target:
                return {"success": False, "error": "No Ghost Sketch is available to discard."}
            # An AI edit's review is written in the background, into the folder that goes away.
            from main.core.ai_review import flush_review_journals
            if not flush_review_journals():
                return {"success": False, "error": f"Temporary sketch retained at {target} while its AI review is being saved."}
            discard_ghost_project_path(target)
            if self.sketch_dir_path == target:
                self.sketch_dir_path = None
                self._ghost_project_path = None
                self.active_file_path = ""
                self.modified_files.clear()
            return {"success": True}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def create_project(
        self,
        parent_dir: str,
        name: str,
        include_h: bool = False,
        include_cpp: bool = False,
        template_type: str = "standard",
        open_in_new_window: bool = False,
        *,
        language: str = ARDUINO,
        main_extension: str = ".ino",
    ) -> dict[str, Any]:
        """Create a new sketch folder with full scaffold (matching old ProjectSelectorDialog)."""
        if (self.is_busy or getattr(self, "active_operation", None) is not None
                or getattr(self, "_current_op_phase", None) is not None):
            self.emit("notification", {
                "title": "Action in Progress",
                "message": "Creating or changing project is not allowed while an action is in progress.",
                "type": "warning",
            })
            return {
                "success": False,
                "error": "Creating or changing project is not allowed while an action is in progress.",
            }

        if language == MICROPYTHON:
            from src.modules.micropython_tools import idf_ready
            if not idf_ready():
                return {"success": False, "esp_idf_required": True,
                        "error": "Install ESP-IDF before creating a MicroPython sketch."}

        try:
            target_dir = create_project_scaffold(
                parent_dir, name, include_h=include_h, include_cpp=include_cpp,
                template_type=template_type, language=language, main_extension=main_extension,
            )
            ensure_hidden_read_first_md(target_dir)
            return (self.open_project_window(str(target_dir)) if open_in_new_window
                    else self.open_project(str(target_dir)))
        except FileExistsError:
            return {"success": False, "error": "That project folder already exists. Open it as an existing project."}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_recent_projects(self) -> list[str]:
        """Return the current list of valid recent project paths."""
        return load_recent_projects()

    def clear_recent_projects(self) -> list[str]:
        """Clear all stored recent projects history."""
        data = _load_raw_config()
        if "shared" not in data:
            data["shared"] = {}
        data["shared"]["recent_projects"] = []
        _save_raw_config(data)
        return []

    def open_in_explorer(self):
        """Open the active sketch directory in the native file manager."""
        if sys.platform != "win32" and self.sketch_dir_path.exists():
            try:
                subprocess.Popen(["xdg-open", str(self.sketch_dir_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as exc:
                self.emit("notification", {"title": "Could not open folder", "message": str(exc), "type": "error"})
            return
        if sys.platform == "win32" and self.sketch_dir_path.exists():
            try:
                os.startfile(str(self.sketch_dir_path))
            except Exception:
                pass

    # ──────────────────────────────────────────────────────────
    # JS-RPC: HARDWARE & COM PORTS
    # ──────────────────────────────────────────────────────────
    def _scan_ports(self) -> list[dict[str, str]]:
        """Scan active serial COM ports on the system using pyserial and Windows registry fallback."""
        ports: list[dict[str, str]] = []
        seen: set[str] = set()

        # 1. Primary discovery via pyserial SetupAPI enumeration
        try:
            for p in serial.tools.list_ports.comports():
                if sys.platform != "win32":
                    from main.platforms.ubuntu_ports import port_entry
                    entry = port_entry(p)
                    if entry is not None:
                        ports.append(entry)
                    continue
                dev = str(p.device or "").strip()
                if not dev:
                    continue
                seen.add(dev.upper())
                ports.append({
                    "device": dev,
                    "description": p.description or "",
                    "hwid": p.hwid or "",
                })
        except Exception:
            pass

        # 2. Windows registry fallback: HKLM\HARDWARE\DEVICEMAP\SERIALCOMM
        # Catches CH340, CP210x, and virtual ports if SetupAPI misses them
        if sys.platform == "win32":
            try:
                import winreg
                key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
                i = 0
                while True:
                    try:
                        val_name, val_data, _ = winreg.EnumValue(key, i)
                        dev = str(val_data).strip()
                        if dev and dev.upper() not in seen:
                            seen.add(dev.upper())
                            name_low = val_name.lower()
                            if "cp210" in name_low or "silab" in name_low:
                                desc = "Silicon Labs CP210x USB to UART Bridge"
                            elif "ch34" in name_low or "wch" in name_low:
                                desc = "USB-SERIAL CH340"
                            elif "usb" in name_low:
                                desc = "USB Serial Device"
                            else:
                                desc = "Communications Port"
                            ports.append({
                                "device": dev,
                                "description": f"{desc} ({dev})",
                                "hwid": val_name,
                            })
                        i += 1
                    except WindowsError:
                        break
                winreg.CloseKey(key)
            except Exception:
                pass

        # 3. Sort ports naturally (COM1, COM2, COM4, COM10...)
        def _sort_key(item: dict[str, str]) -> int:
            dev = item.get("device", "")
            nums = re.findall(r"\d+", dev)
            return int(nums[0]) if nums else 9999

        ports.sort(key=_sort_key)
        try:
            from main.core.ota import ordered_network_ports
            return ports + ordered_network_ports(self._network_ports)
        except Exception:
            return ports  # A bad Wi-Fi entry must never hide the serial ports.

    def _annotated_ports(self, ports):
        """Mark ports another MCU Flasher or Lite window holds. Every published
        list carries the marks, and the controls reuse the last one when the
        dropdown opens, so a held port is never offered as selectable."""
        self._port_owners = get_occupied_ports()
        self._published_ports = annotate_port_owners(ports)
        return list(self._published_ports)

    def _restore_returned_port(self, port: str) -> None:
        """Reselect this window's port when its device returns after a drop."""
        self._returning_port = ""
        self._begin_port_settling()
        self.select_port(port)

    def _extract_port_device(self, text: str) -> str:
        """Extract COM device (e.g. 'COM4') from port label or raw string."""
        if not text:
            return ""
        match = re.match(r"(COM\d+|/dev/\S+)", str(text).strip())
        return match.group(1) if match else str(text).strip().split()[0]

    def _sync_project_hardware_state(self, target_dir: Optional[str | Path] = None) -> Optional[tuple]:
        """Write current target board, port, and serial settings to
        <sketch_dir>/.mcu_flasher_build_cache/project_state.json so AI assistants (OpenCode & Antigravity)
        can instantly know the active MCU architecture, pinouts, and COM connection in real-time.
        """
        sketch_dir = Path(target_dir) if target_dir else getattr(self, "sketch_dir_path", None)
        if not sketch_dir:
            return

        try:
            port_label = getattr(self, "current_port", "") or ""
            port_device = self._extract_port_device(port_label) or ""

            # Filter generic motherboard Communications Port (COM1) so it is not mistaken for an attached MCU
            if port_device.upper() == "COM1":
                lbl = (port_label or "").lower()
                mcu_kws = ["cp210", "ch34", "ch91", "ftdi", "esp32", "silicon labs", "wch", "jtag", "usb bridge", "arduino", "mcu"]
                if "communications port" in lbl or not any(kw in lbl for kw in mcu_kws):
                    port_device = ""
                    port_label = ""

            board_name = (getattr(self, "current_board", "") or "").strip()
            mcu_connected = bool(port_device)
            board_selected = bool(board_name)

            port_number = None
            network = is_network_port(port_device)
            if mcu_connected and port_device and not network:
                match = re.search(r"\d+", port_device)
                if match:
                    port_number = int(match.group(0))

            if network:
                status_summary = (f"{board_name or 'No board'} selected; uploads go over Wi-Fi (ArduinoOTA) to {port_device}. "
                                  "Keep ArduinoOTA and the Wi-Fi settings in the sketch, or the board needs USB again.")
            elif board_selected and mcu_connected:
                status_summary = f"Ready: {board_name} on {port_device}."
            elif board_selected and not mcu_connected:
                status_summary = f"{board_name} selected in GUI (No microcontroller connected on COM port)."
            elif not board_selected and mcu_connected:
                status_summary = f"Microcontroller connected on {port_device}, but no board selected in GUI."
            else:
                status_summary = "No board selected in GUI and no microcontroller connected."

            board_info = (self._resolve_board_info(board_name) or {}) if board_selected else {}

            baud_val = getattr(self, "current_baud", 115200)
            source_revision = getattr(self, "_project_files_revision", 0)
            project_language = MICROPYTHON if self.is_micropython else ARDUINO
            framework = (board_info.get("framework", "arduino") or None) if board_selected else None
            from main.core.target_profile import serial_upload_speed
            upload_speed = serial_upload_speed(board_info, str(getattr(self, "upload_speed", None) or DEFAULT_UPLOAD_SPEED))
            if project_language == MICROPYTHON:
                from main.core.constants import MICROPYTHON_REPL_BAUD
                from main.core.micropython_backend import serial_chip

                framework = MICROPYTHON if board_selected else None
                upload_speed = MICROPYTHON_REPL_BAUD if serial_chip(board_info) else None
            hardware = {
                "board_selected": board_selected,
                "mcu_connected": mcu_connected,
                "board_name": board_name or None,
                "platform": board_info.get("platform") or None,
                "framework": framework,
                "fqbn": board_info.get("fqbn") or board_info.get("board") or None,
                "build_mcu": board_info.get("build_mcu") or board_info.get("mcu") or None,
                "port": port_device or None,
                "port_name": port_device or None,
                "port_number": port_number,
                "port_label": port_label if mcu_connected else None,
                "transport": "wifi_ota" if network else ("serial" if mcu_connected else None),
                "baud_rate": int(baud_val) if str(baud_val).isdigit() else 115200,
                "upload_speed": int(upload_speed) if upload_speed else None,
                "flash_mb": board_info.get("flash_mb"),
                "has_psram": board_info.get("has_psram", False),
            }
            state_payload = (
                sketch_dir.name, str(sketch_dir), status_summary,
                tuple(sorted((key, str(value)) for key, value in hardware.items())),
                project_language, source_revision,
            )
            state_data = {
                "project_name": sketch_dir.name,
                "project_path": str(sketch_dir),
                "project_language": project_language,
                "source_revision": source_revision,
                "status_summary": status_summary,
                "hardware": hardware,
                "last_updated": datetime.now().isoformat(timespec="seconds"),
            }

            payload_text = json.dumps(state_data, indent=2, ensure_ascii=False)
            self._queue_hardware_state_write(sketch_dir, state_payload, payload_text)
            t = getattr(self, "_hardware_state_thread", None)
            if t and t.is_alive():
                t.join(timeout=1.0)
            if sys.platform != "win32":
                return state_payload  # Native assistant waits for this exact durable revision.
        except Exception as exc:
            self.emit("notification", {"title": "Project state not saved", "type": "warning",
                                       "message": f"Project connection state could not be saved: {exc}"})

    def _queue_hardware_state_write(self, project, state_payload, payload_text) -> None:
        """Serialize metadata writes, retaining only the latest pending state.

        A slow USB drive must not turn rapid target/baud clicks into overlapping
        writers that finish out of order. Deduplicate only confirmed writes;
        a failed write stays eligible for the next explicit state update.
        """
        with self._hardware_state_lock:
            pending = self._hardware_state_pending
            if (pending is not None and pending[1] == state_payload
                    or pending is None and self._hardware_state_active_payload == state_payload):
                return
            if (not self._hardware_state_running
                    and self._last_synced_hardware_payload == state_payload):
                return
            self._hardware_state_pending = (Path(project), state_payload, payload_text)
            if self._hardware_state_running:
                return
            self._hardware_state_running = True

        def worker():
            while True:
                with self._hardware_state_lock:
                    item = self._hardware_state_pending
                    self._hardware_state_pending = None
                    if item is None:
                        self._hardware_state_running = False
                        self._hardware_state_active_payload = None
                        return
                    self._hardware_state_active_payload = item[1]
                target, payload, text = item
                try:
                    if not target.is_dir():
                        raise OSError("The sketch folder is no longer available.")
                    cache_dir = get_project_build_cache_root(target)
                    write_generated_text(cache_dir / "project_state.json", text)
                    # Cosmetic reconciliation is independent from durability:
                    # its failure must not cause the saved state to be replayed.
                    with self._hardware_state_lock:
                        self._last_synced_hardware_payload = payload
                    ensure_hidden_read_first_md(target)
                    hide_internal_project_metadata(target)
                except Exception as exc:
                    self.emit("notification", {"title": "Project state not saved", "type": "warning",
                                               "message": f"Project connection state could not be saved: {exc}"})

        try:
            t = threading.Thread(target=worker, name="MCU_SyncHardwareState", daemon=True)
            self._hardware_state_thread = t
            t.start()
        except Exception as exc:
            with self._hardware_state_lock:
                self._hardware_state_running = False
                self._hardware_state_active_payload = None
                self._hardware_state_pending = None
            self.emit("notification", {"title": "Project state not saved", "type": "warning",
                                       "message": f"Project connection state writer could not start: {exc}"})

    def _offer_serial_access(self, port: str) -> bool:
        """Linux: ask once per session to add the account to the group that owns the port."""
        from src.modules.platform_runtime import serial_access_group
        group = serial_access_group(port) if port and not is_network_port(port) else None
        if not group or getattr(self, "_serial_access_offered", False):
            return False
        self._serial_access_offered = True
        self.emit("serial_access:needed", {"port": port, "group": group})
        return True

    def select_port(self, port: str):
        """Select COM port and update serial monitor."""
        if self.is_compile_or_upload_active():
            self.emit("notification", {
                "title": "Port locked",
                "message": "Serial port cannot be changed while compiling or uploading firmware.",
                "type": "warning",
            })
            return False
        if not claim_serial_port(port):
            owner = port_owner_window(port)
            self.emit("notification", {"title": "Serial port unavailable",
                      "message": f"{port} is selected in {owner}. Release it there first." if owner
                                 else "Could not save the serial port selection. Check your settings folder.",
                      "type": "warning"})
            return False
        self._returning_port = ""
        self.current_port = port
        self.emit("port:selected", {"port": port})
        self._offer_serial_access(port)
        if is_network_port(port) and not self.current_board and not self.is_micropython:
            if remembered := get_remembered_board_for_port(port):
                self.select_board(remembered)  # The board last used at this address; any other can be chosen.
        self._sync_project_hardware_state()

        if not self.is_busy:
            self._serial_reconnect_token += 1
            token = self._serial_reconnect_token

            def _switch_port_worker():
                if port:
                    # Debounce: coalesce rapid port/baud changes within 200ms
                    time.sleep(0.2)
                if self._serial_reconnect_token != token:
                    return
                if not port:
                    self._stop_serial_monitor()
                    self.emit("serial:log", {
                        "stream": False,
                        "text": "--- Serial Monitor disconnected ---",
                        "tag": "info",
                        "newline": True,
                    })
                else:
                    self._start_serial_monitor()

            threading.Thread(
                target=_switch_port_worker, name="MCU_SwitchPort", daemon=True
            ).start()
        return True

    def select_board(self, board_name: str):
        """Select microcontroller board model for the active session."""
        if self.is_compile_or_upload_active():
            self.emit("notification", {
                "title": "Board locked",
                "message": "Board selection cannot be changed while compiling or uploading firmware.",
                "type": "warning",
            })
            return False
        micropython = self.is_micropython
        if not micropython:
            board_name = SUPPORTED_BOARDS.canonical(board_name) or board_name
        elif board_name and not self._resolve_board_info(board_name):
            return False  # MicroPython sketches use only the MicroPython boards.
        self.current_board = board_name
        self._apply_flavour_upload_speed()
        if board_name and not micropython and is_network_port(getattr(self, "current_port", "")):
            remember_port_board(self.current_port, board_name)  # Its port row names this board; the IP stays.
            self.request_port_scan()
        boards = getattr(self, "_language_boards", {})
        boards[self.project_language] = board_name
        self._language_boards = boards
        self.emit("board:selected", {"board_name": board_name})
        if not micropython:
            # Shared and recent boards are PlatformIO's: other sketches and Lite restore them.
            cfg = load_gui_config()
            cfg["selected_board"] = board_name
            save_gui_config(cfg)
            if self.sketch_dir_path and board_name:
                try:
                    set_project_remembered_board(str(self.sketch_dir_path), board_name)
                except Exception:
                    pass
            if board_name:
                try:
                    add_recent_board(board_name)
                except Exception:
                    pass
        self._load_compile_cache(board_name)
        self.update_skip_compile_availability()
        self._sync_project_hardware_state()

    def _release_hardware_for_new_sketch(self) -> None:
        """Another sketch starts with no board and no port, as if both were unselected.

        The serial link closes without a message and without touching DTR or RTS, so
        the board keeps running its sketch. Nothing is restored from the last sketch."""
        self._serial_reconnect_token = getattr(self, "_serial_reconnect_token", 0) + 1  # Drop a pending reconnect.
        self._returning_port = ""
        if getattr(self, "current_port", "") or getattr(self, "serial_running", False):
            self._stop_serial_monitor()
        if getattr(self, "current_port", ""):
            claim_serial_port("")
            self.current_port = ""
            self.emit("port:selected", {"port": ""})
        self._language_boards = {}
        if getattr(self, "current_board", ""):
            self.select_board("")
        else:
            self._sync_project_hardware_state()

    def _match_board_to_language(self) -> None:
        """Keep a board the sketch's language can use; else this window's last one for it, else the same chip's."""
        board = self.current_board
        if board and self._resolve_board_info(board):
            return
        choice = getattr(self, "_language_boards", {}).get(self.project_language, "")
        if not self.is_micropython and not self._resolve_board_info(choice) and self.sketch_dir_path:
            choice = get_project_remembered_board(str(self.sketch_dir_path))  # This sketch's, else the app's last.
        if self.is_micropython and not self._resolve_board_info(choice):
            from src.modules.micropython_tools import BOARDS
            chip = str((SUPPORTED_BOARDS.get(board) or {}).get("mcu") or "").lower().replace("-", "")
            choice = next((entry.name for entry in BOARDS if entry.chip == chip), "")
        choice = choice if self._resolve_board_info(choice) else ""
        if choice != board:
            self.select_board(choice)

    def get_recent_boards(self) -> list[str]:
        """Return recently selected MCU boards (max 5)."""
        return load_recent_boards()

    def set_board_framework(self, board_name, framework):
        if self.is_upload_phase_active():
            return False
        info = SUPPORTED_BOARDS.get(board_name, {})
        allowed = info.get("frameworks") or [info.get("framework", "")]
        if framework not in allowed or not framework:
            return False
        self._board_frameworks[board_name] = framework
        config = load_gui_config()
        config["board_frameworks"] = dict(self._board_frameworks)
        save_gui_config(config)
        return True

    def search_boards(self, query: str) -> list[dict[str, str]]:
        """Search boards by query string across name, platform, and MCU."""
        q = (query or "").strip().lower()
        results = []
        for name, info in SUPPORTED_BOARDS.items():
            plat = str(info.get("platform", "") or "").lower()
            mcu = str(info.get("mcu", "") or "").lower()
            if not q or q in name.lower() or q in plat or q in mcu:
                results.append({
                    "name": name,
                    "platform": str(info.get("platform", "") or "Microcontroller"),
                    "mcu": str(info.get("mcu", "") or ""),
                })
                if len(results) >= 80:
                    break
        return results

    def set_reset_on_baud_change(self, enabled: bool) -> None:
        """Update whether MCU resets via DTR/RTS when baud rate changes."""
        self.reset_on_baud_change = bool(enabled)

    def set_baud_rate(self, baud: int, *, allow_reset: bool = True):
        """Change serial communication baud rate, capped at the Arduino IDE's highest rate."""
        new_baud = min(int(baud), MAX_BAUD_RATE)
        old_baud = getattr(self, "current_baud", 115200)
        baud_changed = (old_baud != new_baud)
        self.current_baud = new_baud
        cfg = load_gui_config()
        cfg["baud_rate"] = self.current_baud
        save_gui_config(cfg)
        self._sync_project_hardware_state()
        if is_network_port(self.current_port):
            return  # A Wi-Fi monitor has no baud rate or reset lines; the rate waits for the USB port.

        # If the baud rate did not change and the connection is active, avoid reconnect spam
        if not baud_changed and self.serial_running and self._serial_conn and getattr(self._serial_conn, "is_open", False):
            return

        if not self.is_busy:
            should_reset = allow_reset and baud_changed and getattr(self, "reset_on_baud_change", False)
            requested_port = self.current_port
            requested_board = self.current_board
            requested_project = getattr(self, "sketch_dir_path", None)
            self._serial_reconnect_token += 1
            token = self._serial_reconnect_token

            def target_unchanged():
                return (self._serial_reconnect_token == token and self.current_port == requested_port
                        and self.current_board == requested_board
                        and getattr(self, "sketch_dir_path", None) == requested_project)

            def _switch_baud_worker():
                time.sleep(0.2)
                if not target_unchanged():
                    return
                reconfigured = False
                with self._serial_lock:
                    if not target_unchanged() or self.is_busy:
                        return
                    conn = self._serial_conn
                    if self.serial_running and conn and conn.is_open and conn.port == requested_port:
                        try:
                            # Driver I/O stays off Qt, without a close/open edge.
                            conn.baudrate = new_baud
                            reconfigured = True
                            self.emit("serial:status", {
                                "generation": self._serial_generation, "connected": True,
                                "state": "connected", "port": requested_port, "baud": new_baud,
                            })
                        except Exception:
                            pass  # The normal reader/reconnect path reports open errors.
                if not reconfigured:
                    self._start_serial_monitor()
                if should_reset and target_unchanged():
                    self.pulse_dtr_reset()

            threading.Thread(
                target=_switch_baud_worker, name="MCU_SwitchBaud", daemon=True
            ).start()

    # ──────────────────────────────────────────────────────────
    # JS-RPC: SERIAL MONITOR & SEND
    # ──────────────────────────────────────────────────────────
    def _start_serial_monitor(self, _expected_generation=None, *, operation_handoff=False):
        """Open the COM port and stream data in a background thread.

        ``operation_handoff`` lets an upload worker attach the monitor before
        it restarts the board it just wrote, so the boot output is captured.
        A Wi-Fi (OTA) port connects to the sketch's TCP command server instead.
        """
        from main.core.monitor_connection import COMMAND_PORT, retire_connection, track_reader
        from main.core.serial_stream import SerialTextDecoder

        with self._serial_lock:
            if _expected_generation is not None and _expected_generation != self._serial_generation:
                return
            # Repeated selection/recovery requests must not close a healthy
            # connection. A reopen is observable by USB drivers even when the
            # application asks for inactive DTR/RTS.
            existing = self._serial_conn
            if (getattr(self, "serial_running", False) and existing and existing.is_open
                    and existing.port == self.current_port and existing.baudrate == self.current_baud):
                return
            sender = getattr(self, "_serial_send_queue", None)
            if sender is not None:
                sender.discard()
            finish_previous = getattr(self, "_serial_log_finalize", None)
            if finish_previous:
                finish_previous()
                self._serial_log_finalize = None
                self._serial_log_flush = None
            self._serial_generation += 1
            generation = self._serial_generation
            self.serial_running = False
            previous, self._serial_conn = self._serial_conn, None
        # Outside the state lock: the old reader leaves the driver before its port
        # closes, and the port closes before this one opens.
        retire_connection(previous)

        # Also outside it: a Wi-Fi board that is away takes seconds to time out, and
        # Send, Stop and closing the window never wait for that.
        wifi = self.current_port if is_network_port(self.current_port) else ""
        link = failure = None
        if wifi:
            if _expected_generation is None:
                # A fresh start (choosing the port, Connect, the restart after a Wi-Fi upload) says again why
                # the board shows nothing; its retries keep saying each new reason once.
                self._last_serial_connection_key = None
            self.emit("serial:status", {
                "generation": generation, "connected": False, "port": wifi, "baud": self.current_baud,
                "state": "connecting" if _expected_generation is None else "reconnecting",
            })
            with self._wifi_monitor_condition():
                self._wifi_monitor_opening = getattr(self, "_wifi_monitor_opening", 0) + 1
            try:
                link = self._open_wifi_monitor(wifi)
            except OSError as exc:
                failure = exc
            except BaseException:
                self._wifi_monitor_open_done()
                raise

        with self._serial_lock:
            if generation != self._serial_generation or (wifi and self.current_port != wifi):
                retire_connection(link)
                if wifi:
                    self._wifi_monitor_open_done()
                return  # A newer start or stop took over while the old port closed.
            if wifi:
                # Under the lock: a stop from here on finds this link in _serial_conn.
                self._wifi_monitor_open_done()
            if not self.current_port or (self.is_busy and self.active_operation != "compile"
                                         and not operation_handoff):
                retire_connection(link)
                status = {
                    "generation": generation,
                    "connected": False,
                    "state": "reconnecting" if wifi else "disconnected",
                    "port": self.current_port or "",
                    "baud": self.current_baud,
                }
                if isinstance(failure, ConnectionRefusedError):
                    status["online"] = True
                elif wifi and failure is not None and self._wifi_board_announced(wifi):
                    status["online"], status["issue"] = True, "no_answer"
                self.emit("serial:status", status)
                if wifi:
                    # An operation began while this link was connecting: try again after it, as the retries
                    # do. Reported disconnected, the retries ended here and the monitor never came back.
                    self._schedule_serial_recovery(generation, wifi, failure)
                return

            # A baud change is intentionally asynchronous so typing in the UI
            # never blocks.  Freeze this connection's complete identity before
            # opening the port: a later request must not make an older open
            # look like it is already using the new baud rate.
            port, baud = self.current_port, self.current_baud
            # Never open a port another MCU Flasher or Lite window holds, however
            # this connection was requested.
            owner = port_owner_window(port)
            if owner:
                retire_connection(link)
                self.emit("serial:status", {
                    "generation": generation, "connected": False, "state": "disconnected",
                    "port": port, "baud": baud,
                })
                self.emit("serial:log", {"stream": False, "newline": True, "tag": "warning",
                                         "text": f"--- {port} is selected in {owner}; not connecting ---"})
                return

            try:
                from main.core.monitor_connection import open_passive_serial
                if failure is not None:
                    raise failure
                self._serial_conn = link or open_passive_serial(serial.Serial, port, baud)
                # Discard bytes captured while a previous baud session was
                # closing.  Starting the reader from a clean boundary prevents
                # stale garbled bytes from being presented as current output.
                # Some platform-specific serial implementations omit this
                # optional operation, which must not make a healthy port fail.
                try:
                    reset_input = getattr(self._serial_conn, "reset_input_buffer", None)
                    if callable(reset_input):
                        reset_input()
                except Exception:
                    pass
                self.serial_running = True
                self.emit("serial:status", {
                    "generation": generation,
                    "connected": True,
                    "state": "connected",
                    "port": port,
                    "baud": baud,
                })
                # Only log the "connected" banner when the (port, baud) pair actually changes.
                # This deduplications the banner when multiple rapid reconnects land on the
                # same pair (e.g. board-default baud + sketch-detected baud both == 115200).
                connection_key = (port, baud)
                if connection_key != getattr(self, "_last_serial_connection_key", None):
                    self._last_serial_connection_key = connection_key
                    self.emit("serial:log", {
                        "generation": generation,
                        "stream": False,
                        "text": (f"--- Serial Monitor connected to {port}:{getattr(link, 'webrepl_port', COMMAND_PORT)}"
                                 f" over Wi-Fi ---" if wifi else f"--- Serial Monitor connected to {port} @ {baud} baud ---"),
                        "tag": "info",
                        "newline": True,
                    })
            except Exception as e:
                self.serial_running = False
                # No reader was started for this connection yet.
                failed, self._serial_conn = self._serial_conn, None
                retire_connection(failed)
                status = {
                    "generation": generation,
                    "connected": False,
                    "state": "reconnecting" if wifi else "disconnected",  # Wi-Fi retries while selected.
                    "port": port,
                    "baud": baud,
                }
                if wifi and isinstance(e, ConnectionRefusedError):
                    # The board answered, so it is up: its sketch serves no monitor on that port (Upload uses
                    # another), which "Reconnecting" misread as a board that had not come back.
                    status["online"] = True
                elif wifi and self._wifi_board_announced(port):
                    # No answer on the monitor's port, but the board announced itself on the network just now:
                    # it is up and Upload reaches it; only its monitor port is not answering.
                    status["online"], status["issue"] = True, "no_answer"
                self.emit("serial:status", status)
                if wifi:  # Its recovery reports the reason once, not at every attempt.
                    self._schedule_serial_recovery(generation, port, e)
                    return
                self.emit("serial:log", {
                    "generation": generation,
                    "stream": False,
                    "text": f"--- Could not open {port}: {e} ---",
                    "tag": "error",
                    "newline": True,
                })
                self._schedule_serial_recovery(generation, port, e)
                return

            conn = self._serial_conn

        decoder = SerialTextDecoder(collapse=getattr(self, "serial_collapse_noise", True),
                                    startup=0.0 if wifi else self._startup_noise(baud))
        pieces = []
        piece_chars = 0
        next_flush = time.monotonic() + 0.03
        finalized = False
        warned_invalid = False
        # While a reset waveform runs, received bytes wait (in memory, bounded
        # by time and size) so its notices precede the board's boot output
        # instead of landing in the middle of one of its lines.
        hold_until = 0.0
        held_limit = 262144
        log_lock = threading.RLock()
        reader_start = threading.Event()

        def warning_for_invalid():
            # Caller owns log_lock; claiming a notice is bounded memory work.
            # Its dispatch/persistence happens after both serial locks release.
            nonlocal warned_invalid
            if decoder.invalid_bytes and not warned_invalid and generation == self._serial_generation:
                warned_invalid = True
                return {
                    "category": "serial", "type": "warning",
                    "title": "Serial data contains non-UTF-8 bytes",
                    "message": (
                        f"Bytes received from {port} at {baud} baud cannot all be decoded as UTF-8. "
                        "They are shown as \\xNN so copying retains them. Check the running firmware's "
                        "baud rate or whether it sends binary data."
                    ),
                }
            return None

        def holding():
            return hold_until > time.monotonic() and piece_chars < held_limit

        def publish(*, stream_end=False, clear=False, force=False):
            nonlocal piece_chars, next_flush
            with log_lock:
                if not (force or stream_end or clear) and holding():
                    return
                if (pieces or stream_end) and generation == self._serial_generation:
                    self.emit("serial:log", {
                        "text": "".join(pieces), "newline": False,
                        "stream": True, "generation": generation,
                        "stream_end": stream_end,
                    })
                pieces.clear()
                piece_chars = 0
                next_flush = time.monotonic() + 0.03
                if clear and generation == self._serial_generation:
                    # No reader publication can overtake this clear. The
                    # codec retains incomplete UTF-8 for subsequent reads.
                    self.emit("serial:clear", None)

        def retain(text):
            nonlocal piece_chars
            while text:
                limit = held_limit if holding() else 8192
                room = max(1, limit - piece_chars)
                part, text = text[:room], text[room:]
                pieces.append(part)
                piece_chars += len(part)
                if piece_chars >= limit:
                    publish(force=True)

        def emit_notice(text, tag):
            self.emit("serial:log", {
                "generation": generation, "stream": False,
                "text": text, "tag": tag, "newline": True,
            })

        def hold(text="", tag="info", seconds=2.0):
            """Publish what came before, show one notice, then hold new bytes."""
            nonlocal hold_until
            with log_lock:
                if not finalized:
                    retain(decoder.expect_startup())  # Held for the board's restart.
                publish(force=True)
                if text:
                    emit_notice(text, tag)
                if generation == self._serial_generation and not finalized:
                    hold_until = time.monotonic() + max(0.0, float(seconds))
                    return True
                return False

        def release(*notices):
            """End a hold: its notices first, then everything received during it."""
            nonlocal hold_until
            with log_lock:
                hold_until = 0.0
                for text, tag in notices:
                    if text:
                        emit_notice(text, tag)
                publish(force=True)

        def finish():
            # State transitions take state -> log locks; readers and Copy/Clear
            # take only log_lock and never wait for port open/close or storage.
            nonlocal finalized
            with log_lock:
                if not finalized:
                    finalized = True
                    retain(decoder.feed(b"", final=True))
                    publish(stream_end=True)
                    return warning_for_invalid()
            return None

        def notify_warning(notice):
            # Notifications may persist on slow storage. Neither state nor
            # decoder/log locks may be held across this optional diagnostic.
            if notice and generation == self._serial_generation:
                self._queue_serial_notification(generation, notice)

        def _reader():
            # Thread.start() happens while state is protected so stop/upload
            # cannot replace the connection mid-install. Do not read or queue
            # diagnostics until that short setup lock has been released.
            reader_start.wait()
            error = None
            try:
                while generation == self._serial_generation and conn and conn.is_open:
                    try:
                        # Escaped byte text can be four times the raw size. Bound
                        # every event before the signal bus's display-text limit.
                        raw = conn.read(min(conn.in_waiting or 1, 2048))
                        notice = None
                        with log_lock:
                            if generation != self._serial_generation or finalized:
                                return
                            if raw:
                                decoder.collapse = getattr(self, "serial_collapse_noise", True)
                                decoder.startup = 0.0 if wifi else self._startup_noise(baud)
                                text = decoder.feed(raw)
                                retain(text)
                                self._note_board_addresses(text)
                            else:
                                retain(decoder.idle())
                            notice = warning_for_invalid()
                            if not raw or piece_chars >= 8192 or time.monotonic() >= next_flush:
                                # Prompts and newline-free output are delivered
                                # promptly; per-byte bursts share a bounded event.
                                publish()
                        notify_warning(notice)
                    except Exception as exc:
                        error = exc
                        break
            finally:
                # Never touches the driver again: whoever retires it may close now.
                reader_left.set()
            with self._serial_lock:
                if generation != self._serial_generation:
                    return  # An old reader never changes a newer connection.
                notice = finish()
                if getattr(self, "_serial_log_finalize", None) is finish:
                    self._serial_log_finalize = None
                    self._serial_log_flush = None
                self.serial_running = False
                if self._serial_conn is conn:
                    self._serial_conn = None
            retire_connection(conn)
            with self._serial_lock:
                if generation == self._serial_generation:
                    self.emit("serial:status", {
                        "generation": generation, "connected": False,
                        "state": "reconnecting" if wifi and error else "disconnected", "port": port, "baud": baud,
                    })
                    if error:
                        self._schedule_serial_recovery(generation, port, error)
            notify_warning(notice)

        with self._serial_lock:
            if generation != self._serial_generation:
                return
            # Hold/release travel with this connection's publisher, so a reset
            # notice can only be ordered against the stream it belongs to.
            publish.hold, publish.release = hold, release
            self._serial_log_finalize = finish
            self._serial_log_flush = publish
            self._serial_log_lock = log_lock
            reader_left = track_reader(conn)
            try:
                self._serial_thread = threading.Thread(
                    target=_reader, name="MCU_SerialReader", daemon=True
                )
                self._serial_thread.start()
            except Exception as exc:
                reader_left.set()
                finish()
                self._serial_log_finalize = self._serial_thread = None
                self._serial_log_flush = None
                self.serial_running = False
                if self._serial_conn is conn:
                    self._serial_conn = None
                retire_connection(conn)
                self.emit("serial:status", {
                    "generation": generation, "connected": False,
                    "state": "disconnected", "port": port, "baud": baud,
                })
                self.emit("serial:log", {
                    "generation": generation, "stream": False,
                    "text": f"--- Could not start Serial Monitor: {exc} ---",
                    "tag": "error", "newline": True,
                })
        reader_start.set()

    def _startup_noise(self, baud) -> float:
        """What an ESP8266's startup message looks like at this rate (serial_stream.startup_noise); 0 for other boards."""
        from main.core.serial_stream import startup_noise
        board = getattr(self, "current_board", "") or ""
        known = getattr(self, "_startup_platform", None)
        if known is None or known[0] != board:  # The reader asks at every read: one look-up for each board.
            known = self._startup_platform = (board, str(self._resolve_board_info(board).get("platform") or ""))
        return startup_noise(known[1], baud)

    def _queue_serial_notification(self, generation, notice):
        """Hand off optional UART diagnostics to one bounded storage worker."""
        condition = self._serial_notice_condition

        def worker():
            while True:
                with condition:
                    condition.wait_for(lambda: self._serial_notice_stopped
                                       or self._serial_notice_pending is not None)
                    if self._serial_notice_stopped:
                        self._serial_notice_pending = None
                        self._serial_notice_thread = None
                        condition.notify_all()
                        return
                    item_generation, item = self._serial_notice_pending
                    self._serial_notice_pending = None
                    self._serial_notice_active = True
                try:
                    if item_generation == self._serial_generation:
                        self.emit("notification", item)
                except Exception:
                    # Failure to persist an optional notice cannot stop UART
                    # reads or replay a device command. Escaped data remains.
                    pass
                finally:
                    with condition:
                        self._serial_notice_active = False
                        condition.notify_all()

        with condition:
            if self._serial_notice_stopped or generation != self._serial_generation:
                return False
            self._serial_notice_pending = (generation, dict(notice))
            if self._serial_notice_thread is None:
                try:
                    thread = threading.Thread(target=worker, name="MCU_SerialNotice", daemon=True)
                    self._serial_notice_thread = thread
                    thread.start()
                except Exception:
                    self._serial_notice_pending = None
                    self._serial_notice_thread = None
                    return False
            condition.notify()
        return True

    def _stop_serial_notifications(self):
        """Wake the notice worker without waiting for an active storage write."""
        condition = getattr(self, "_serial_notice_condition", None)
        if condition is not None:
            with condition:
                self._serial_notice_stopped = True
                self._serial_notice_pending = None
                condition.notify_all()

    def _schedule_serial_recovery(self, generation, port, error):
        """Retry opening the selected port only; never reset or replay writes."""
        from src.modules.platform_runtime import serial_access_hint
        hint = serial_access_hint(port)
        denied = ("Access denied" in hint or "permission" in str(error).lower()
                  or "access is denied" in str(error).lower())
        wifi = is_network_port(port)
        if wifi:
            # Retried for as long as it stays selected: the board returns after its own restart.
            from main.core.monitor_connection import COMMAND_PORT, WIFI_RETRY_SECONDS
            delay = WIFI_RETRY_SECONDS
        elif time.monotonic() < getattr(self, "_port_settle_until", 0.0):
            # Just plugged in: udev still sets permissions, or the driver is starting.
            delay = 0.6
        elif denied:
            delay = None
        else:
            delay = self._serial_recovery_budget.next_delay()
        if delay is None:
            self.emit("serial:log", {"text": f"Serial recovery stopped. {hint}", "tag": "warning", "newline": True,
                                     "generation": generation, "stream": False})
            if denied:
                self._offer_serial_access(port)
            return
        if wifi:
            if isinstance(error, ConnectionRefusedError):
                # It answered, so the board is up and a Wi-Fi upload still reaches it: only the monitor is missing.
                needs = ("WebREPL does not answer on port 8266. The sketch needs webrepl.start(password=...) once it is "
                         "on Wi-Fi" if self.is_micropython else
                         f"its sketch serves no Serial Monitor on port {COMMAND_PORT} (Wi-Fi uploads use another port). "
                         f"The sketch needs a command server there, such as WiFiServer server({COMMAND_PORT})")
                note = (f"--- {port} is online, but {needs}; its USB port shows its output meanwhile. "
                        f"Checking again every {delay:g} s. ---")
            elif isinstance(error, TimeoutError) and self._wifi_board_announced(port):
                needs = (f"port {8266 if self.is_micropython else COMMAND_PORT} does not answer. A busy sketch, "
                         "Wi-Fi power save or a firewall can cause this")
                note = (f"--- {port} is on the network and Wi-Fi uploads reach it, but {needs}. "
                        f"Checking again every {delay:g} s. ---")
            elif isinstance(error, TimeoutError) and getattr(self, "_last_serial_connection_key", None) != (port, "timeout"):
                # The first timeout stays quiet (the mark keeps reading yellow): a board restarting or waking
                # from Wi-Fi power save often misses one connection, and the next try says what is wrong.
                self._last_serial_connection_key = (port, "timeout")
                note = None
            elif error is not None:  # None: it only waits for an operation, which is no failure.
                note = (f"--- {port}:{8266 if self.is_micropython else COMMAND_PORT}: "
                        f"{getattr(error, 'strerror', None) or error}. Retrying every {delay:g} s while this port "
                        "is selected. ---")
            else:
                note = None
            # Each new reason once, not at every attempt; a connection in between shows it again.
            if note and (port, note) != getattr(self, "_last_serial_connection_key", None):
                self._last_serial_connection_key = (port, note)
                self.emit("serial:log", {"text": note, "tag": "warning", "newline": True,
                                         "generation": generation, "stream": False})
        else:
            self.emit("serial:log", {"text": f"Serial connection interrupted: {error}. Retrying in {delay:g}s.", "tag": "warning", "newline": True,
                                     "generation": generation, "stream": False})

        def reconnect():
            if self._stop_port_monitor.is_set() or self.current_port != port:
                return
            if self.is_busy and self.active_operation != "compile":
                if wifi and generation == self._serial_generation:
                    arm()  # Its status still says reconnecting: try again after this operation.
                return
            self._start_serial_monitor(_expected_generation=generation)

        def arm():
            timer = threading.Timer(delay, reconnect)
            timer.daemon = True
            timer.start()

        arm()

    def flush_serial_output(self):
        """Publish already decoded bytes for a bounded Copy snapshot."""
        flush = getattr(self, "_serial_log_flush", None)
        if flush:
            flush()
        return True

    def clear_serial_output(self):
        """Clear displayed serial history without closing or resetting the port."""
        flush = getattr(self, "_serial_log_flush", None)
        if flush:
            flush(clear=True)
        else:
            self.emit("serial:clear", None)
        return True

    def _clear_serial_for_upload(self) -> None:
        """Clear Serial Monitor on Action, for an upload: clear when the write begins, not only when the
        action starts. The old firmware keeps printing while the sketch compiles, and those lines stayed
        above the new firmware's boot output. A monitor still open is cleared once more as it closes for
        the write, so nothing it read meanwhile remains."""
        try:
            enabled = getattr(self, "clear_serial_on_action", None)
            if enabled is None:
                enabled = load_gui_config().get("clear_serial_on_action", True)
        except Exception:
            enabled = False
        if not enabled:
            return
        self._serial_clear_on_close = getattr(self, "_serial_thread", None) is not None
        self.clear_serial_output()

    def _wifi_monitor_condition(self) -> threading.Condition:
        """Guards the count of Wi-Fi monitor links still connecting outside _serial_lock."""
        return self.__dict__.setdefault("_wifi_monitor_opened", threading.Condition())

    def _wifi_monitor_open_done(self):
        opened = self._wifi_monitor_condition()
        with opened:
            self._wifi_monitor_opening = max(0, getattr(self, "_wifi_monitor_opening", 0) - 1)
            opened.notify_all()

    def _settle_wifi_monitor(self, timeout: float = 8.0) -> bool:
        """After _stop_serial_monitor: wait until no Serial Monitor link to a Wi-Fi board is still
        connecting. That connect runs outside the lock, so a stop cannot close it; it finishes, sees the
        stop and closes, but meanwhile holds the board's one WebREPL session or its sketch's command
        port, and an OTA or WebREPL upload started then failed on its first try."""
        deadline = time.monotonic() + timeout
        opened = self._wifi_monitor_condition()
        with opened:
            while getattr(self, "_wifi_monitor_opening", 0):
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                opened.wait(left)
        return True

    def _stop_serial_monitor(self):
        """Stop and close the serial monitor before upload/flash."""
        from main.core.monitor_connection import retire_connection
        old_thread = None
        with self._serial_lock:
            sender = getattr(self, "_serial_send_queue", None)
            if sender is not None:
                sender.discard()
            finish_previous = getattr(self, "_serial_log_finalize", None)
            if finish_previous:
                finish_previous()
                self._serial_log_finalize = None
                self._serial_log_flush = None
            self._serial_generation += 1
            self.serial_running = False
            conn, self._serial_conn = self._serial_conn, None
            old_thread = getattr(self, "_serial_thread", None)
            self._serial_thread = None
            self.emit("serial:status", {
                "generation": self._serial_generation,
                "connected": False,
                "state": "disconnected",
                "port": self.current_port,
                "baud": self.current_baud,
            })
        # Passive open already established the idle line state and disabled POSIX
        # hang-up. Disconnect changes no control line.
        retire_connection(conn)
        if old_thread and old_thread.is_alive() and old_thread != threading.current_thread():
            try:
                old_thread.join(timeout=0.5)
            except Exception:
                pass
        if getattr(self, "_serial_clear_on_close", False):
            self._serial_clear_on_close = False  # An upload's write began just before (see _clear_serial_for_upload).
            self.clear_serial_output()

    def pulse_dtr_reset(self) -> None:
        """Issue a brief, silent reset pulse on the live serial connection.

        This reboots the MCU immediately after an upload completes, so the
        sketch starts running and boot logs appear in the Serial Monitor without
        Safe to call at any time: silently no-ops if the serial port is not
        open or if a destructive operation (upload / flash / reset) is active.
        """
        now = time.monotonic()
        previous_pulse_time = getattr(self, "_last_dtr_pulse_time", 0.0)
        if now - previous_pulse_time < 0.6:
            return
        self._last_dtr_pulse_time = now
        requested_board = self.current_board
        requested_port = self.current_port
        requested_generation = self._serial_generation

        def target_unchanged():
            return (self.current_board == requested_board
                    and self.current_port == requested_port
                    and self._serial_generation == requested_generation)

        def _pulse():
            # Don't interfere with an ongoing operation.
            if not target_unchanged() or (self.is_busy and self.active_operation != "compile"):
                return

            # Wait up to 2.0s for the serial monitor to finish connecting if it was just restarted
            conn = None
            for _ in range(20):
                if not target_unchanged() or (self.is_busy and self.active_operation != "compile"):
                    return
                with self._serial_lock:
                    if self._serial_conn and self._serial_conn.is_open:
                        conn = self._serial_conn
                        break
                time.sleep(0.1)

            if conn is None:
                return

            try:
                if not target_unchanged() or self._serial_conn is not conn:
                    return
                binfo = self._resolve_board_info(requested_board)
                family = self._serial_reset_family(binfo.get("platform", ""))
                if not family:
                    return  # No reset sequence is declared for this target.

                # Resolve outside the lock, then revalidate after that work.
                # Keep the brief waveform under the same lock used to stop/
                # replace the monitor, so upload cannot acquire this port until
                # an already-started pulse has released both control lines.
                with self._serial_lock:
                    if (not target_unchanged() or self._serial_conn is not conn
                            or not conn.is_open
                            or (self.is_busy and self.active_operation != "compile")):
                        return
                    self.emit("port:reset", {"port": str(getattr(conn, "port", "") or "")})  # The status mark blinks red.
                    self._run_reset_waveform(conn, family)
            except Exception:
                pass  # Port may have been closed or disconnected mid-pulse; ignore silently.

        try:
            threading.Thread(target=_pulse, name="MCU_SilentDTR", daemon=True).start()
        except Exception as exc:
            if self._last_dtr_pulse_time == now:
                self._last_dtr_pulse_time = previous_pulse_time
            self.emit("serial:log", {"text": f"Reset pulse could not start: {exc}",
                                     "tag": "warning", "newline": True})

    def serial_send(self, text: str, line_ending: str = "both") -> bool:
        """Accept one bounded, captured serial send without blocking the GUI."""
        from main.core.serial_send import SerialSendQueue
        sender = getattr(self, "_serial_send_queue", None)
        if sender is None:
            sender = SerialSendQueue(self)
            self._serial_send_queue = sender
        return sender.submit(text, line_ending)

    # ──────────────────────────────────────────────────────────
    # JS-RPC: COMPILATION PIPELINE (PlatformIO)
    # ──────────────────────────────────────────────────────────
    def _operation_worker_alive(self) -> bool:
        """Keep a finished phase's worker from overlapping the next action."""
        worker = getattr(self, "_operation_worker", None)
        return bool(worker is not None and worker.is_alive())

    def _begin_operation_session(self) -> None:
        """Reserve one cancellation identity before dispatching an operation."""
        self._op_session_id = getattr(self, "_op_session_id", 0) + 1
        self._stop_requested = False
        self._upload_connection_pending = False
        self._operation_connection_loss = ""
        self._operation_serial_guard = None
        self._serial_clear_on_close = False

    def _serial_handoff_pending(self, port: str) -> bool:
        """Cheap GUI/monitor check; never enumerate hardware or read manifests."""
        guard = getattr(self, "_operation_serial_guard", None)
        return bool(guard is not None and guard.defer_selection_clear(port))

    def _check_write_connection(self, port: str, info: dict) -> None:
        from main.core.connection_loss import check_write_connection
        check_write_connection(self, port, info)

    def _iter_hardware_output(self, process, port: str, info: dict,
                              *, expected_handoff=False):
        """Read one owned hardware child with confirmed serial-loss handling."""
        from main.core.connection_loss import SerialConnectionGuard
        guard = SerialConnectionGuard(self, process, port, info,
                                      expected_handoff=expected_handoff)
        try:
            yield from _iter_process_output(
                process, lambda: False, lambda: None,
                lambda seconds: self.emit("console:log", {
                    "text": f"The programmer has not emitted output for {seconds}s; waiting for the current step.",
                    "tag": "dim", "newline": True,
                    "replace_pattern": r"The programmer has not emitted output for \d+s",
                }), on_poll=guard.poll,
            )
            guard.wait()
        finally:
            # A read failure is not proof a writer has stopped. Continue its
            # transport checks until it exits or a genuine loss reaps it.
            try:
                if process.poll() is None:
                    guard.finish()
            finally:
                guard.close()

    def compile_sketch(self):
        """Run sketch compilation on a background thread."""
        if self.is_micropython:
            from main.core.micropython_backend import start
            return start(self, "compile")
        if self.is_busy or self.active_operation or self._operation_worker_alive():
            return

        if self._block_if_pending_ai_edits("Compile"):
            return
        if self._block_if_duplicate_main("Compile") or self._block_if_main_needs_avr("Compile"):
            return

        cfg = load_gui_config()
        if getattr(self, "clear_console_on_action", cfg.get("clear_console_on_action", True)):
            self.emit("console:clear", None)
        if getattr(self, "clear_serial_on_action", cfg.get("clear_serial_on_action", True)):
            self.clear_serial_output()

        if not self.current_board:
            self.emit("console:log", {"text": "Compile error: No board selected. Please select a board first.", "tag": "error", "newline": True})
            self.emit("notification", {"title": "Compile Failed", "message": "No board selected.", "type": "warning"})
            return
        self.is_busy = True
        self._begin_operation_session()
        self.active_operation = "compile"
        self._current_op_phase = "resolving"
        self.emit("operation:phase", {"phase": "compile", "is_busy": True, "can_stop": False, "op": "compile"})
        self.emit("window:closable", {"closable": True})

        try:
            self._operation_worker = threading.Thread(
                target=self._compile_requested_entry, name="MCU_Compile", daemon=True
            )
            self._operation_worker.start()
        except Exception as exc:
            self._operation_worker = None
            self.emit("console:log", {"text": f"Compile worker could not start: {exc}",
                                      "tag": "error", "newline": True})
            self._release_requested_operation()

    def _release_requested_operation(self, **outcome):
        """outcome: the finished operation's "op" and "success"; without them it did not succeed."""
        self.is_busy = False
        self.active_operation = self._current_op_phase = None
        self.emit("operation:phase", {"phase": "idle", "is_busy": False, **outcome})
        self.emit("window:closable", {"closable": True})

    def android_export_available(self) -> bool:
        from main.core.android_export import supports_target
        return bool(self.current_board and self.sketch_dir_path and not self.is_micropython
                    and supports_target(self._resolve_board_info()))

    def export_for_android(self, destination: Path) -> None:
        """Reserve the same background operation slot used by Compile and Upload."""
        if self.is_busy or self.active_operation or self._operation_worker_alive():
            return
        if not self.android_export_available():
            return
        self.is_busy = True
        self._begin_operation_session()
        self.active_operation = "android_export"
        self._current_op_phase = "exporting"
        self.emit("operation:phase", {"phase": "exporting", "is_busy": True, "can_stop": False,
                                      "op": "android_export"})
        try:
            self._operation_worker = threading.Thread(
                target=self._export_android_worker, name="MCU_AndroidExport", daemon=True,
                args=(destination, self.sketch_dir_path, self.current_board),
            )
            self._operation_worker.start()
        except RuntimeError as exc:
            self._operation_worker = None
            self.emit("notification", {"title": "Android export failed", "message": str(exc), "type": "error"})
            self._release_requested_operation()

    @guarded_package_operation
    def _export_android_worker(self, destination: Path, project: Path, board: str) -> bool:
        from main.core import android_export, compiled_cache

        try:
            if self.sketch_dir_path != project or self.current_board != board or not self.android_export_available():
                raise ValueError("The sketch or target changed. Select the compiled board and try again.")
            key = self._board_cache_key(board)
            source_hash = self._hash_sources(board)
            workspace = self._board_workspace_dir(board, project)
            build = self._board_build_dir(board)
            receipt = compiled_cache.read_receipt(workspace)

            def verify_current():
                if (self.sketch_dir_path != project or self.current_board != board
                        or self._board_cache_key(board) != key or self._hash_sources(board) != source_hash
                        or any(self.modified_files.values()) or compiled_cache.read_receipt(workspace) != receipt):
                    raise ValueError("The sketch, target or build changed during export. Compile again.")
                valid, reason = compiled_cache.validate_receipt(workspace, board_key=key, source_hash=source_hash)
                if not valid:
                    raise ValueError(f"{reason}. Compile the sketch again before exporting.")

            verify_current()
            metadata = receipt["metadata"] if receipt and isinstance(receipt.get("metadata"), dict) else {}
            snapshot = metadata.get("android_export")
            if not isinstance(snapshot, dict):
                detail = metadata.get("android_export_error") or "This build has no certified Android flash plan."
                raise ValueError(f"{detail} Compile again with the supported ESP32 Dev Module profile.")
            binaries = self._locate_soft_reset_fast_binaries(project, board, "espressif32", build_dir=build,
                                                            skip_mtime_check=True)
            if not binaries:
                raise ValueError("The desktop upload images are incomplete. Compile again before exporting.")
            label = "Ghost Sketch" if self.is_ghost_sketch else project.name
            android_export.export_package(destination, label, source_hash, snapshot, build, binaries, verify_current)
            self.emit("console:log", {"text": f"Android firmware package exported to {destination}",
                                      "tag": "success", "newline": True})
            self.emit("notification", {"title": "Android firmware exported", "message": str(destination), "type": "success"})
            return True
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            self.emit("console:log", {"text": f"Android export failed: {exc}", "tag": "error", "newline": True})
            self.emit("notification", {"title": "Android export failed", "message": str(exc), "type": "error"})
            return False
        finally:
            self._release_requested_operation()

    def _compile_requested_entry(self):
        """Hold the sketch's build folder for the whole Compile."""
        claim = self._claim_workspace("Compile")
        if claim is None:
            self._release_requested_operation()
            return False
        try:
            return self._compile_requested_entry_claimed()
        finally:
            claim.close()

    def _compile_requested_entry_claimed(self):
        """Prepare a board's tools on its first compile, then build under the package lease."""
        try:
            if not self._prepare_target_tools("Compile"):
                self._release_requested_operation()
                return False
        except Exception as exc:
            self.emit("console:log", {"text": f"Board tool preparation failed: {exc}", "tag": "error", "newline": True})
            self.emit("notification", {"title": "Build failed", "message": str(exc), "type": "error"})
            self._release_requested_operation()
            return False
        self._prepare_library_dependencies()
        return self._compile_requested_worker()

    def _upload_requested_entry(self, cfg):
        """Hold the sketch's build folder for the whole Upload, its compile included."""
        claim = self._claim_workspace("Upload")
        if claim is None:
            self._release_requested_operation()
            return
        try:
            self._upload_requested_entry_claimed(cfg)
        finally:
            claim.close()

    def _upload_requested_entry_claimed(self, cfg):
        try:
            if not self._prepare_target_tools("Upload"):
                self._release_requested_operation()
                return
        except Exception as exc:
            self.emit("console:log", {"text": f"Board tool preparation failed: {exc}", "tag": "error", "newline": True})
            self.emit("notification", {"title": "Upload failed", "message": str(exc), "type": "error"})
            self._release_requested_operation()
            return
        self._prepare_library_dependencies()
        self._upload_requested_worker(cfg)

    def _prepare_library_dependencies(self) -> None:
        """Download what the sketch's libraries need when no library folder holds it.

        A library declares its own dependencies; one downloaded from Resources arrives
        without them, and the build would stop at PlatformIO's registry. Best effort: the
        build itself names a library that is still missing.
        """
        try:
            if getattr(self, "is_micropython", False) is True or not self.sketch_dir_path:
                return
            info = dict(self._resolve_board_info(self.current_board) or {})
            platform_name = str(info.get("platform", "")).strip()
            if info.get("backend") == "arduino-cli" or not platform_name:
                return
            from main.core.board_catalog import _get_download_dir
            from main.core.board_compat import bundled_libraries, plan_libraries
            from main.core.config import get_disabled_libraries
            from src.modules.library_dependencies import closure
            from src.modules.offline_mode import offline_enabled
            core = Path(_get_safe_platformio_core_dir(SCRIPT_DIR))
            collections = self._library_search_directories(core)
            bundled = bundled_libraries(platform_name, core)
            disabled = get_disabled_libraries()
            plan = plan_libraries(self._scan_includes_for_libs(), collections, bundled, disabled)
            _found, missing = closure(plan["deps"], collections, bundled, disabled, platform_name)
        except Exception as exc:
            self.emit("console:log", {"text": f"  Library dependency check skipped: {exc}", "tag": "dim", "newline": True})
            return
        if not missing:
            return
        names = sorted({name for name, _needed_by in missing})
        for name, needed_by in missing:
            self.emit("console:log", {"text": f"  {needed_by} needs the {name} library, which is not installed.",
                                      "tag": "warning", "newline": True})
        if offline_enabled():
            self.emit("console:log", {"text": "  Offline Mode is on, so it is not downloaded. Install it in Resources > Libraries.",
                                      "tag": "warning", "newline": True})
            return
        command = [sys.executable, "-B", str(SCRIPT_DIR / "src/modules/library_dependencies.py"),
                   "--dest", str(Path(_get_download_dir()) / "Libs"), "--platform", platform_name]
        if bundled is not None:
            command += ["--builtin", str(bundled)]
        for collection in collections:
            command += ["--collection", str(collection)]
        env = dict(os.environ)
        for key in ("MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_WORKSPACE_RUNTIME", "PIP_NO_INDEX",
                    "PYTHONHOME", "PYTHONPATH"):
            env.pop(key, None)
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        self.emit("console:log", {"text": f"  Downloading {', '.join(names)} into Libs (once, for every sketch)…",
                                  "tag": "header", "newline": True})
        try:
            process = subprocess.Popen([*command, *names], cwd=str(SCRIPT_DIR), env=env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                       encoding="utf-8", errors="replace",
                                       **_HOST_RUNTIME.process_options(session=True))
        except OSError as exc:
            self.emit("console:log", {"text": f"  Library download could not start: {exc}", "tag": "error", "newline": True})
            return
        self._active_process = process
        try:
            for raw in iter(process.stdout.readline, ""):
                line = raw.rstrip()
                if line:
                    self.emit("console:log", {"text": f"  {line}", "tag": "error" if line.startswith("Error") else "info",
                                              "newline": True})
            process.wait()
        finally:
            self._active_process = None

    def _prepare_target_tools(self, action: str) -> bool:
        """Add the selected board's compiler, framework and uploader the first time it is used.

        Bootstrap prepares the default boards and every ESP32 board; the others' tools come from the
        packs it kept or a download. This runs before the build takes its package-store lease, because
        preparation needs the writer lease. Offline Mode keeps Bootstrap's complete preparation.
        """
        if not self._resolve_requested_target(action, hand_over=True):
            return False
        if self._stop_requested:
            self.emit("console:log", {"text": f"{action} cancelled before the build started.", "tag": "warning", "newline": True})
            return False
        info = dict(self._resolve_board_info(self.current_board) or {})
        platform_name = str(info.get("platform", "")).strip()
        board_id = str(info.get("board", "")).strip()
        framework = str(info.get("framework", "arduino")).strip() or "arduino"
        if info.get("backend") == "arduino-cli" or not platform_name or not board_id:
            return True  # The build's own checks report an unresolved target.
        from src.modules.offline_mode import offline_enabled
        if offline_enabled():
            return True
        from main.core.target_profile import upload_configuration
        from main.core.platformio_board_compat import board_compatibility_options
        from src.modules.target_packages import configuration_text, target_ready
        core = Path(_get_safe_platformio_core_dir(SCRIPT_DIR))
        upload = upload_configuration(info, getattr(self, "upload_speed", "") or str(DEFAULT_UPLOAD_SPEED))
        protocol = str(info.get("upload_protocol") or "").strip()
        if target_ready(core, platform_name, board_id, framework, protocol):
            return True
        compatibility = "".join(f"{key} = {value}\n" for key, value in board_compatibility_options(info, core).items())
        scratch = core / ".tmp"
        scratch.mkdir(parents=True, exist_ok=True)
        config = scratch / f"target-{os.getpid()}-{threading.get_ident()}.ini"
        config.write_text(configuration_text(platform_name, board_id, framework, upload + compatibility),
                          encoding="utf-8")
        command = [sys.executable, "-B", str(SCRIPT_DIR / "src/modules/target_packages.py"),
                   "--core", str(core), "--config", str(config), "--protocol", protocol]
        events = getattr(self, "_package_event_root", None)
        if events is not None:
            command += ["--events-root", str(events)]
        env = dict(os.environ)
        for key in ("MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_WORKSPACE_RUNTIME", "PIP_NO_INDEX",
                    "PYTHONHOME", "PYTHONPATH"):
            env.pop(key, None)
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        self._current_op_phase = "preparing"
        self.emit("operation:phase", {"phase": "compile", "is_busy": True, "can_stop": True,
                                      "op": "upload" if action == "Upload" else "compile"})
        self.emit("console:log", {"text": "", "newline": True})
        self.emit("console:log", {"text": f"  Preparing tools for {self.current_board} (first use of this board)…",
                                  "tag": "header", "newline": True})
        self.emit("console:log", {"text": "  Only this board's compiler, framework and uploader are added, once.",
                                  "tag": "dim", "newline": True})
        started = time.monotonic()
        try:
            process = subprocess.Popen(command, cwd=str(SCRIPT_DIR), env=env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                       encoding="utf-8", errors="replace",
                                       **_HOST_RUNTIME.process_options(session=True))
            self._active_process = process
            for raw in iter(process.stdout.readline, ""):
                line = raw.rstrip()
                if line:
                    failed = "failed" in line.lower() or line.lower().startswith("error")
                    self.emit("console:log", {"text": f"  {line}", "tag": "error" if failed else "info", "newline": True})
            process.wait()
        finally:
            self._active_process = None
            try:
                config.unlink()
            except OSError:
                pass
        if self._stop_requested:
            self.emit("console:log", {"text": "Board tool preparation stopped. Downloaded packages are kept for next time.",
                                      "tag": "warning", "newline": True})
            return False
        if process.returncode:
            message = f"The tools for {self.current_board} could not be prepared. Check the network connection and try again."
            self.emit("console:log", {"text": message, "tag": "error", "newline": True})
            self.emit("notification", {"title": f"{action} failed", "message": message, "type": "error"})
            return False
        self.emit("console:log", {"text": f"  Board tools ready in {time.monotonic() - started:.0f} s.",
                                  "tag": "success", "newline": True})
        self._current_op_phase = "resolving"
        return True

    def _resolve_requested_target(self, action: str, *, hand_over: bool = False) -> bool:
        """Repair an unresolved cached selection off the GUI thread before rejecting it.

        First-use tool preparation resolves before the guarded worker does. It hands
        its repair over (``hand_over``) so the worker's own call skips only that one
        repair; both calls still check the target.
        """
        from main.core.board_catalog import (
            _load_platformio_board_catalog, resolve_board_definition,
            _save_board_catalog_cache,
        )
        name = self.current_board
        info = self._resolve_board_info(name)
        token = (getattr(self, "_op_session_id", 0), name)
        repaired = getattr(self, "_target_repaired_for", None) == token
        self._target_repaired_for = token if hand_over else None
        if info and not repaired:
            needs_resolution = info.get("pio_resolved") is False or not info.get("board")
            if needs_resolution:
                self.emit("console:log", {"text": f"  Resolving board definition for {name}…", "tag": "info", "newline": True})
            resolved = resolve_board_definition(name, info, _load_platformio_board_catalog())
            fallback = resolved.get("backend") == "arduino-cli"
            if (not fallback and resolved.get("pio_resolution_status") != "ambiguous"
                    and (resolved.get("pio_resolved") is False or not resolved.get("board"))):
                from src.modules.offline_runtime import bootstrap_instruction
                definition_kind = "Native" if sys.platform != "win32" else "Offline"
                self.emit("console:log", {"text": bootstrap_instruction(f"{definition_kind} board definition unavailable: {name}"),
                                          "tag": "error", "newline": True})
            if resolved != info:
                SUPPORTED_BOARDS.set_definition(name, resolved)
                _revision, catalog = SUPPORTED_BOARDS.snapshot()
                _save_board_catalog_cache(catalog)
                self.emit("boards:updated", {"boards": catalog})
                if fallback or (resolved.get("pio_resolved") and resolved.get("board")):
                    target = str(resolved.get("arduino_fqbn")) if fallback else f"{resolved['platform']}:{resolved['board']}"
                    self.emit("console:log", {"text": f"  Target: {target} ({self._resolve_board_info(name).get('framework', '')})",
                                              "tag": "success", "newline": True})
        return self._check_target(action, sketch=True)

    @guarded_package_operation
    def _compile_requested_worker(self):
        try:
            if not self._resolve_requested_target("Compile"):
                self._release_requested_operation()
                return False
            if self._stop_requested:
                self.emit("console:log", {"text": "Compilation cancelled before the build started.", "tag": "warning", "newline": True})
                self._release_requested_operation()
                return False
            if self._resolve_board_info().get("backend") == "arduino-cli":
                from main.core.arduino_backend import run_arduino_operation
                return run_arduino_operation(self)
            return self._compile_worker(False)
        except Exception as exc:
            self.emit("console:log", {"text": f"Build preparation failed: {exc}", "tag": "error", "newline": True})
            self.emit("notification", {"title": "Build failed", "message": str(exc), "type": "error"})
            self._release_requested_operation()
            return False

    @staticmethod
    def _convert_sketch_inos_to_cpp(primary_ino: Path, ino_files: list[Path]) -> str:
        """Convert Arduino .ino sketch files into a unified .cpp unit with Arduino.h and prototypes."""
        main_name = primary_ino.name
        c = None
        try:
            # pyrefly: ignore [missing-import]
            from platformio.builder.tools.pioino import InoToCPPConverter

            class _DummyEnv:
                pass

            c = InoToCPPConverter(_DummyEnv())
            c._main_ino = main_name
        except Exception:
            c = None

        SETUP_LOOP_RE = re.compile(r"\bvoid\s+(?:setup|loop)\s*\(", re.MULTILINE | re.IGNORECASE)
        main_lines = []
        other_lines = []
        for f in ino_files:
            try:
                content = f.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            f_label = f.name.replace("\\", "/")
            cur_block = [f'#line 1 "{f_label}"', content]
            if f == primary_ino or SETUP_LOOP_RE.search(content):
                main_lines = cur_block + main_lines
            else:
                other_lines.extend(cur_block)

        merged_body = "\n".join(["#include <Arduino.h>"] + main_lines + other_lines)
        if c is not None:
            try:
                return c.append_prototypes(merged_body)
            except Exception:
                pass
        return merged_body

    @staticmethod
    def _platformio_build_environment(jobs) -> tuple[Path, dict]:
        """Every PlatformIO action shares one environment; see platformio_build_env."""
        core_dir, _ = _refresh_platformio_core_environment(SCRIPT_DIR)
        core_dir = Path(core_dir)
        return core_dir, build_environment(os.environ, core_dir, jobs)

    def _compile_reset_project(self, project_dir: Path, board_name: str, board_info: dict,
                               pio_cmd: list, jobs: int, launch_env: dict) -> tuple[bool, str]:
        """Build and certify a reset firmware without touching any serial port."""
        process = subprocess.Popen(
            [*pio_cmd, "run", *PLATFORMIO_RUN_OPTIONS, "-e", "mcu_flash", "-j", str(jobs)],
            cwd=str(project_dir), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", env=launch_env,
            **_HOST_RUNTIME.process_options(priority=True, session=True),
        )
        self._active_process = process
        output_tail: list[str] = []
        if process.stdout:
            for raw in iter(process.stdout.readline, ""):
                line = raw.rstrip()
                if line and any(token in line.lower() for token in ("error", "fatal", "failed")):
                    output_tail = (output_tail + [line])[-8:]
                    self.emit("console:log", {"text": f"  {line}", "tag": "error", "newline": True})
        process.wait()
        self._active_process = None
        if process.returncode != 0:
            return False, (output_tail[-1] if output_tail else f"PlatformIO exited with code {process.returncode}")
        return self._write_reset_manifest(project_dir, board_name, board_info)

    def _compile_worker(self, is_upload: bool = False, is_clean_retry: bool = False) -> bool:
        """Keep preparation failures observable and release the operation safely."""
        try:
            return self._compile_worker_impl(is_upload, is_clean_retry)
        except Exception as exc:
            self.emit("console:log", {"text": f"Build preparation failed: {exc}", "tag": "error", "newline": True})
            self.emit("notification", {"title": "Build failed", "message": str(exc), "type": "error"})
            process = getattr(self, "_active_process", None)
            if process is not None and process.poll() is None:
                self._kill_active_process_tree()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    try:
                        process.kill()
                        process.wait(timeout=2)
                    except Exception:
                        pass
                except Exception:
                    pass
            self._active_process = None
            self.is_busy = False
            self.active_operation = self._current_op_phase = None
            self.emit("operation:phase", {"phase": "idle", "is_busy": False})
            self.emit("window:closable", {"closable": True})
            return False
        finally:
            process = getattr(self, "_active_process", None)
            if process is None or process.poll() is not None:
                self._framework_download_active = False

    def _compile_worker_impl(self, is_upload: bool = False, is_clean_retry: bool = False) -> bool:
        """Core compile worker executing PlatformIO."""
        if getattr(self, "_stop_requested", False):
            self._release_requested_operation()
            return False
        if not is_clean_retry:
            self.is_busy = True
            self.active_operation = "upload" if is_upload else "compile"
            self._current_op_phase = "compiling"
            self.emit("operation:phase", {"phase": "compile", "is_busy": True, "can_stop": True, "op": self.active_operation})
            self.emit("window:closable", {"closable": True})

        start_time = time.time()
        build_board = self.current_board
        build_key = self._board_cache_key(build_board)
        build_source_hash = self._hash_sources(build_board)
        self._resolve_board_info(build_board)  # primes RAM cache
        compiler_name = "PlatformIO"
        core_dir, _ = _refresh_platformio_core_environment(SCRIPT_DIR)

        self.emit("console:log", {"text": "", "newline": True})
        self.emit("console:log", {"text": "=" * 50, "tag": "header", "newline": True})
        self.emit("console:log", {"text": f"   COMPILING ({compiler_name})", "tag": "header", "newline": True})
        self.emit("console:log", {"text": "=" * 50, "tag": "header", "newline": True})
        self.emit("console:log", {"text": f"  Sketch : {self.sketch_dir_path}", "tag": "dim", "newline": True})
        self.emit("console:log", {"text": f"  Tool   : {compiler_name}", "tag": "dim", "newline": True})
        self.emit("console:log", {"text": f"  Store  : {core_dir}", "tag": "dim", "newline": True})
        if self.current_board:
            # One Target Board table per operation, on every OS; an Upload adds its port and speed.
            from main.core.upload_log import show_target_board, target_board_fields
            from main.core.target_profile import requires_upload_port, serial_upload_speed
            target_info = dict(self._resolve_board_info(build_board) or {})
            show_target_board(self, target_board_fields(
                target_info, self.current_board, upload=is_upload,
                port=(self.current_port or "") if is_upload and requires_upload_port(target_info) else "",
                upload_speed=serial_upload_speed(target_info, getattr(self, "upload_speed", "")) if is_upload else ""))
        else:
            self.emit("console:log", {"text": "", "newline": True})

        if is_upload:
            self.emit("console:log", {
                "text": "  Sources changed or no prior build — compiling firmware before upload.",
                "tag": "info",
                "newline": True
            })

        is_remote = is_unc_or_network_path(self.sketch_dir_path)
        sketch_dir = self.sketch_dir_path
        if is_remote:
            _share = _unc_share_root(self.sketch_dir_path) or str(self.sketch_dir_path)
            self.emit("console:log", {"text": f"  Source  : Network share ({_share})", "tag": "info", "newline": True})

        cache_root = self._board_workspace_dir(build_board)
        if is_remote or is_network_storage(self.sketch_dir_path):
            self.emit("console:log", {"text": f"  Workspace: Local fast storage ({cache_root.name})", "tag": "info", "newline": True})

        # Check the actual env build directory — not just the .pio root — so the
        # "Incremental build" message is only shown when compiled objects really exist.
        _env_build_dir = cache_root / ".pio" / "build" / "mcu_env"
        is_fresh_board = not _env_build_dir.is_dir() or not any(
            (_env_build_dir / fname).is_file()
            for fname in ("firmware.bin", "firmware.hex", "firmware.uf2", "firmware.elf")
        )
        if is_fresh_board:
            self.emit("console:log", {
                "text": "  First build for this board — creating its isolated workspace.",
                "tag": "info",
                "newline": True
            })
        else:
            self.emit("console:log", {
                "text": "  Incremental build enabled; successful objects are preserved.",
                "tag": "info",
                "newline": True
            })

        self.emit("console:progress", {"action": "Compiling"})

        # Ensure PlatformIO environment & INI
        try:
            pio_cmd = find_pio_executable()
            if not pio_cmd:
                self.emit("console:log", {"text": "PlatformIO executable not found.", "tag": "error", "newline": True})
                self.is_busy = False
                self.active_operation = self._current_op_phase = None
                self.emit("operation:phase", {"phase": "idle", "is_busy": False})
                return False

            binfo = self._resolve_board_info(self.current_board)
            platform_name = str(binfo.get("platform", "")).strip()
            board_id = str(binfo.get("board", "")).strip()
            framework = str(binfo.get("framework", "arduino")).strip() or "arduino"
            if not board_toolchain_ready(core_dir, platform_name, board_id, framework):
                from src.modules.offline_runtime import bootstrap_instruction
                raise RuntimeError(bootstrap_instruction(f"Board pack unavailable: {platform_name}:{board_id} ({framework})"))

            # A started rebuild cannot reuse its earlier success certificate.
            # Keep incremental objects and every other board's workspace.
            from main.core.compiled_cache import (file_digest, input_signature, invalidate_receipt,
                                                  library_bytes_changed, read_input_signature,
                                                  write_input_signature)
            invalidate_receipt(cache_root)

            # Pre-create build directories to avoid SCons dbm/dblite FileNotFoundError
            (cache_root / ".pio" / "build" / "mcu_env").mkdir(parents=True, exist_ok=True)
            (cache_root / ".pio" / "libdeps" / "mcu_env").mkdir(parents=True, exist_ok=True)

            self._generate_platformio_ini(cache_root)

            entry_ok, entry_details = self._validate_entry_points() if "arduino" in framework.lower().split(",") else (True, "")
            if entry_details:
                self.emit("console:log", {
                    "text": f"  {'' if entry_ok else ''} Arduino entry points — {entry_details}",
                    "tag": "success" if entry_ok else "warning",
                    "newline": True
                })

            # Sync sketch sources into cache_root / "src" matching LATEST-WORKING-MCU- FLASHER
            src_dir = cache_root / "src"
            src_dir.mkdir(parents=True, exist_ok=True)
            hide_generated_directory(src_dir)

            # Keyed by the path inside the sketch: src/h/LED.h is staged as src/src/h/LED.h, where the
            # converted sketch's #include "src/h/LED.h" finds it and PlatformIO compiles src/cpp.
            sketch_files = {
                path.relative_to(sketch_dir).as_posix(): path
                for path in get_project_root_source_files(
                    sketch_dir, (".ino", ".cpp", ".c", ".h", ".hpp", ".s")
                )
            }
            if not sketch_files and not sketch_dir.is_dir():
                raise OSError(f"Could not read sketch directory '{sketch_dir}'")

            ino_files = {name: path for name, path in sketch_files.items() if path.suffix.lower() == ".ino"}
            non_ino_files = {name: path for name, path in sketch_files.items() if path.suffix.lower() != ".ino"}

            for name, src_path in non_ino_files.items():
                dst_path = src_dir / name
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                self._stage_root_source_file(src_path, dst_path)

            target_ino_cpp_names: set[str] = set()
            if ino_files:
                sketch_dir_name = sketch_dir.name
                primary_ino = None
                for p in ino_files.values():
                    if p.stem == sketch_dir_name:
                        primary_ino = p
                        break
                if not primary_ino:
                    SETUP_LOOP_RE = re.compile(r'\bvoid\s+(?:setup|loop)\s*\(', re.MULTILINE | re.IGNORECASE)
                    for p in ino_files.values():
                        try:
                            if SETUP_LOOP_RE.search(p.read_text(encoding="utf-8", errors="replace")):
                                primary_ino = p
                                break
                        except Exception:
                            pass
                if not primary_ino:
                    primary_ino = sorted(ino_files.values(), key=lambda p: p.name)[0]

                target_ino_cpp_name = f"{primary_ino.name}.cpp"
                target_ino_cpp_names.add(target_ino_cpp_name)
                dst_ino_cpp = src_dir / target_ino_cpp_name

                converted_code = self._convert_sketch_inos_to_cpp(primary_ino, sorted(ino_files.values(), key=lambda p: p.name))
                self._stage_generated_source_text(dst_ino_cpp, converted_code)

                # Remove any raw .ino files from src_dir so PlatformIO doesn't delete the .cpp file at exit
                for existing_ino in list(src_dir.glob("*.ino")):
                    try:
                        ensure_file_writable(existing_ino)
                        existing_ino.unlink(missing_ok=True)
                    except OSError:
                        pass

            allowed_names = set(non_ino_files.keys()) | target_ino_cpp_names

            # Remove stale entries that no longer have a source file
            from main.core.file_utils import SOURCE_FOLDERS
            for folder in SOURCE_FOLDERS:
                staged_folder = src_dir / folder
                for dst_path in list(staged_folder.iterdir()) if staged_folder.is_dir() else ():
                    if f"{folder}/{dst_path.name}" not in allowed_names:
                        try:
                            ensure_file_writable(dst_path)
                            dst_path.unlink()
                        except OSError:
                            pass
            for dst_path in list(src_dir.iterdir()):
                if dst_path.is_dir():
                    continue
                if dst_path.name not in allowed_names:
                    try:
                        ensure_file_writable(dst_path)
                        dst_path.unlink()
                    except OSError:
                        pass

            if self._hash_sources(build_board) != build_source_hash:
                raise RuntimeError("Sketch source bytes changed while preparing the build. Compile again.")
            staged_hashes = {path.name: file_digest(path)
                             for path in src_dir.iterdir() if path.is_file()}
            build_inputs = input_signature(cache_root)
            previous_inputs = read_input_signature(cache_root)
            if library_bytes_changed(previous_inputs, build_inputs):
                # External library edits can retain coarse timestamps. Retire
                # only this target's objects instead of trusting SCons times.
                # A configuration or dependency-list change needs no retirement:
                # SCons already rebuilds exactly what those flags affect.
                if not self._clean_board_cache(build_board):
                    raise RuntimeError("The selected board's changed build inputs could not be cleared")
                (cache_root / ".pio" / "build" / "mcu_env").mkdir(parents=True, exist_ok=True)
            if previous_inputs != build_inputs:
                write_input_signature(cache_root, build_inputs)

            # Dynamically determine optimal compiler workers using real-time available RAM
            jobs = self._get_jobs()

            logical_processors = max(1, os.cpu_count() or jobs)
            reserved_processors = max(1, logical_processors - jobs) if logical_processors > jobs else 1
            reserved_word = "Processor" if reserved_processors == 1 else "Processors"
            text_part = f"Running Parallel Compilation on {jobs} Logical Processors"
            inner_w = max(73, len(text_part) + 4)

            top = " ╔" + "═" * inner_w + "╗"
            mid = "   " + text_part.center(inner_w)
            bot = " ╚" + "═" * inner_w + "╝"

            self.emit("console:log", {"text": "", "newline": True})
            self.emit("console:log", {"text": top, "tag": "header", "newline": True})
            self.emit("console:log", {"text": mid, "tag": "header", "newline": True})
            self.emit("console:log", {"text": bot, "tag": "header", "newline": True})
            self.emit("console:log", {
                "text": f"   >>> System Reserved — {reserved_processors} Logical {reserved_word} <<<",
                "tag": "dim",
                "newline": True
            })
            self.emit("console:log", {"text": "", "newline": True})
            self.emit("console:log", {"text": "  Selected-board workspace is isolated from every other board.", "tag": "info", "newline": True})
            self.emit("console:log", {"text": "    PlatformIO will compile only missing or changed units.", "tag": "dim", "newline": True})
            self.emit("console:log", {"text": "", "newline": True})
            self.emit("console:log", {"text": "  Starting PlatformIO build process...", "tag": "purple", "newline": True})

            cmd = pio_cmd + ["run", *PLATFORMIO_RUN_OPTIONS, "-j", str(jobs)]

            core_dir, launch_env = self._platformio_build_environment(jobs)
            from main.core import android_export
            android_token = None
            launch_env.pop(ANDROID_PLAN_TOKEN, None)
            if android_export.supports_target(self._resolve_board_info(build_board)):
                android_token = launch_env[ANDROID_PLAN_TOKEN] = uuid4().hex
            # Pre-verify SCons build engine so PlatformIO doesn't
            # re-download it mid-compile (avoids scary console noise).
            if not ensure_scons_ready(core_dir):
                from src.modules.offline_runtime import bootstrap_instruction
                raise RuntimeError(bootstrap_instruction("PlatformIO tool-scons is missing"))

            compiler_cwd = cache_root
            if sys.platform == "win32":
                compiler_cwd = _HOST_RUNTIME.compiler_working_directory(cache_root)
                if compiler_cwd != cache_root:
                    self.emit("console:log", {"text": "  Using a short Windows compiler path for this board's workspace.",
                                              "tag": "info", "newline": True})

            self._active_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                cwd=str(compiler_cwd),
                env=launch_env,
                **_HOST_RUNTIME.process_options(priority=True, session=True),
            )

            output_lines: list[str] = []
            _ubuntu_build_info = None
            if sys.platform != "win32":
                from main.platforms.ubuntu_logs import UbuntuBuildInfo
                _ubuntu_build_info = UbuntuBuildInfo(self, binfo, self.current_board or "")
            _dependency_graph_active = [False]
            _libraries: list[tuple[str, str]] = []
            _libraries_shown = [False]
            _compiled_files = [0]
            # A full build of a target built before knows its file count from last time,
            # so it shows "Compiling 28/61 files" with a loading bar. A first-ever or
            # incremental build cannot know its total and lists every step instead.
            _files_record = None
            _expected_files = [0]
            try:
                _files_record = self._board_workspace_dir(build_board) / ".mcu-build-files.json"
                _build_dir_now = self._board_build_dir(build_board)
                if not (_build_dir_now.is_dir() and any(_build_dir_now.rglob("*.o"))):
                    _expected_files[0] = max(0, int(json.loads(_files_record.read_text(encoding="utf-8"))["files"]))
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, NameError):
                _expected_files[0] = 0  # Unknown total: every step gets its own line.
            _files_key = f"{getattr(self, '_op_session_id', 0)}:compile-files"

            def _files_bar(step: str, *, final: bool = False) -> None:
                done = _compiled_files[0]
                total = max(_expected_files[0], done, 1)
                pct = 100.0 if final else min(99.9, done * 100.0 / total)
                filled = int(pct * 24 / 100)
                bar = "▰" * filled + "▱" * (24 - filled)
                label = f"Compiled {done}/{max(total, done)} files" if final else f"Compiling {done}/{total} files"
                detail = f" · {step}" if step and not final else ""
                self.emit("console:log", {"text": f"  {label} [ {bar} ] {pct:5.1f}%{detail}",
                                          "tag": "success" if final else "info", "newline": True,
                                          "progress_key": _files_key})

            def _show_libraries() -> None:
                """The Library table: every library this build links, with its version."""
                if _libraries_shown[0]:
                    return
                _libraries_shown[0] = True
                self._print_info_box("Libraries", _libraries or [("Libraries", "None (core only)")])
            _in_error_block = [False]
            _error_block_type = ["error"]
            _last_progress_text: list[str | None] = [None]
            _framework_logged_installs: set[str] = set()
            _framework_logged_done: set[str] = set()
            _framework_banner_shown = [False]
            _current_framework_item = [""]
            _first_divider_printed = [False]
            _second_divider_printed = [False]
            _deps_content_printed = [False]
            _tool_dl_start: list[float | None] = [None]
            _tool_dl_total: list[float] = [0.0]
            _build_start: list[float | None] = [None]
            # Match complete PlatformIO records, never words in diagnostic or
            # source excerpts (for example, a function named "building").
            _scons_cache_hit = re.compile(r"^Retrieved\s+\S.*\s+from cache\s*$", re.IGNORECASE)
            _cache_hits = [0]
            _build_progress_pattern = re.compile(
                r"^(?P<action>Compiling|Archiving|Indexing|Linking|Building|Generating partitions|Checking size|"
                r"Retrieving maximum program size)\s+(?P<target>.+)$",
                re.IGNORECASE,
            )
            _build_artifact_suffixes = {
                "compiling": (".o", ".obj"),
                "archiving": (".a", ".lib"),
                "indexing": (".a", ".lib"),
                "linking": (".elf", ".axf", ".out", ".exe"),
                "building": (".bin", ".hex", ".uf2", ".elf"),
                "generating partitions": (".bin",),
                "checking size": (".elf", ".axf", ".out", ".exe"),
                "retrieving maximum program size": (".elf", ".axf", ".out", ".exe"),
            }
            _build_metadata_pattern = re.compile(
                r"(?:Configuration:\s+https?://docs\.platformio\.org/(?:page/)?boards/\S+|"
                r"Platform:\s+.+\([^)]+\)\s*>\s*\S.+|"
                r"Hardware:\s+.*\d+(?:[.,]\d+)?MHz(?:\s*[, ].*)?|Packages?:\s*|"
                r"Debug:\s+Current\s+\([^)]+\)(?:\s+.*)?|"
                r"(?:RAM|Flash):\s*\[[=\s]*\]\s*[\d.]+%\s+"
                r"\(used\s+\d+\s+bytes\s+from\s+\d+\s+bytes\))",
                re.IGNORECASE,
            )
            _build_summary_pattern = re.compile(
                r"^=+\s*\[(?:SUCCESS|FAILED)\]\s+Took\b.*=+\s*$",
                re.IGNORECASE,
            )
            _build_promotion_pattern = re.compile(
                # PlatformIO 6.1.17+ lists its promotions as "- star it on GitHub > ...".
                r"^[\s\-*•]*(?:Looking for\s+.*\blibrar(?:y|ies)\b|Check our library registry|"
                r"(?:CLI|WEB)\s*>|If you like PlatformIO|Star it on GitHub|"
                r"Follow us on LinkedIn|Try PlatformIO IDE|Please wait while upgrading|"
                r"Successfully upgraded)(?=\W|$)",
                re.IGNORECASE,
            )
            # Keep the familiar phase/file log concise. These are complete,
            # routine PlatformIO records, never substring matches in source,
            # diagnostic context or custom builder output.
            _build_routine_pattern = re.compile(
                r"(?:Verbose mode can be enabled via `-v, --verbose` option|"
                r"[ \t]*-[ \t]+(?:framework|toolchain|tool|platform)-[\w.+-]+[ \t]+@[ \t]+"
                r"\S+(?:[ \t]+\([^()\r\n]+\))?[ \t]*|"
                r"LDF: Library Dependency Finder -> https://bit\.ly/configure-pio-ldf|"
                r"LDF Modes: Finder ~ [\w+]+, Compatibility ~ [\w+]+|"
                r"Found \d+ compatible libraries|Scanning dependencies\.{3}|No dependencies|"
                r'Advanced Memory Usage is available via "PlatformIO Home > Project Inspect"|'
                r"esptool(?:\.py)? v\d+(?:\.\d+)+(?:-[\w.-]+)?|"
                r"Creating (?:esp32[\w-]*|esp8266) image\.{3}|"
                r"Successfully created (?:esp32[\w-]*|esp8266) image\.?)",
                re.IGNORECASE,
            )

            def _match_build_progress(raw_line: str) -> tuple[str, str] | None:
                match = _build_progress_pattern.match(raw_line)
                if match is None:
                    return None
                action = match.group("action").lower()
                target = match.group("target")
                if action == "building":
                    target = re.sub(r'\s+with\s+action:?.*$', '', target, flags=re.IGNORECASE)
                quoted = target.startswith('"') and target.endswith('"')
                target = (target[1:-1] if quoted else target).replace("\\", "/")
                filename = target.rsplit("/", 1)[-1]
                if not any(filename.lower().endswith(suffix) and len(filename) > len(suffix)
                           for suffix in _build_artifact_suffixes[action]):
                    return None
                # Relative artifact names have no spaces unless quoted. Native
                # absolute paths and .pio/build paths may contain user folders
                # with spaces. A sentence ending in "target .o" is not a path.
                if not (quoted or re.match(r'^(?:[a-z]:/|/|(?:\./)?\.pio/build/)', target, re.IGNORECASE)
                        or not re.search(r'\s', target)):
                    return None
                return action, target

            def _ensure_post_deps_divider() -> None:
                if _deps_content_printed[0] and not _second_divider_printed[0]:
                    _second_divider_printed[0] = True
                    self.emit("console:log", {"text": "  ──────────────────────────────────────────────────", "tag": "purple_dim", "newline": True})

            def _diagnostic_location(raw_path: str) -> str:
                value = str(raw_path).strip().strip('"').replace("\\", "/")
                lowered = value.lower()
                for marker in ("/src/", "/lib/", "/include/"):
                    if lowered.startswith(marker.lstrip("/")):
                        return value
                    marker_pos = lowered.rfind(marker)
                    if marker_pos >= 0:
                        return value[marker_pos + 1:]
                return value.rsplit("/", 1)[-1] or value

            def _format_gcc_diagnostic(raw_line: str):
                diagnostic = re.match(
                    r"^(?P<file>.+?):(?P<line>\d+)(?::(?P<column>\d+))?:\s*"
                    r"(?P<kind>fatal error|error|warning|note)\s*:\s*(?P<message>.*)$",
                    raw_line,
                    re.IGNORECASE,
                )
                if diagnostic:
                    kind = diagnostic.group("kind").lower()
                    label = {
                        "fatal error": "Fatal error",
                        "error": "Error",
                        "warning": "Warning",
                        "note": "Note",
                    }.get(kind, kind.title())
                    tag = "warning" if kind == "warning" else "info" if kind == "note" else "error"
                    location = _diagnostic_location(diagnostic.group("file"))
                    location += f":{diagnostic.group('line')}"
                    if diagnostic.group("column"):
                        location += f":{diagnostic.group('column')}"
                    self.emit("console:log", {
                        "text": f"  {label} at {location}",
                        "tag": tag,
                        "newline": True
                    })
                    message = diagnostic.group("message").strip()
                    if message:
                        self.emit("console:log", {"text": f"      {message}", "tag": tag, "newline": True})
                    return kind, False

                context = re.match(
                    r"^(?P<file>.+?):\s+(?P<context>"
                    r"(?:In function|In member function|In constructor|In destructor|At global scope|"
                    r"In file included from).*)$",
                    raw_line,
                    re.IGNORECASE,
                )
                if context:
                    self.emit("console:log", {
                        "text": f"    {_diagnostic_location(context.group('file'))}: {context.group('context').strip()}",
                        "tag": "dim",
                        "newline": True
                    })
                    return "info", True
                return None

            def _report_build_silence(seconds: int) -> None:
                # Pipe polling still keeps Stop responsive during a quiet scan.
                pass

            for line in _iter_process_output(
                self._active_process,
                lambda: bool(self._stop_requested),
                self._kill_active_process_tree,
                _report_build_silence,
            ):
                line_clean = line.rstrip("\r\n")
                if not line_clean:
                    continue
                output_lines.append(line_clean)
                low = line_clean.lower()

                # SCons sometimes prints this unexpanded recipe rather than a
                # command. Hide only the exact routine; preserve failed recipes.
                if (line_clean.strip().startswith('"$PYTHONEXE" "$OBJCOPY" --chip ')
                        and " elf2image " in line_clean and "-o $TARGET $SOURCES" in line_clean
                        and not _in_error_block[0]
                        and not re.search(r"\b(error|failed|warning|exception)\b", low)):
                    continue

                # PlatformIO's dependency tree is repetitive in the GUI log;
                # hide only its heading and contiguous tree rows. The next
                # non-tree line (including diagnostics and build status) still
                # follows the normal routing path.
                if _dependency_graph_active[0]:
                    if line_clean.lstrip().startswith("|"):
                        graph = re.match(r"^((?:\|\s{3})*)\|--\s+(.+?)\s+@\s+([^\s(]+)", line_clean.strip())
                        if graph and len(_libraries) < 64:
                            nested = "  ↳ " if graph.group(1) else ""
                            _libraries.append((nested + graph.group(2).strip()[:48], graph.group(3)[:32]))
                        continue
                    _dependency_graph_active[0] = False
                    _show_libraries()
                if line_clean.strip().casefold() == "dependency graph":
                    _dependency_graph_active[0] = True
                    continue
                if line_clean.strip().casefold() == "no dependencies":
                    _show_libraries()

                # PlatformIO downloads native packages itself on Linux. Keep
                # those installations protected just like Windows bootstrap.
                if re.match(r"^(platform|tool|library) manager:\s+installing", low):
                    self._framework_download_active = True
                    self._current_op_phase = "installing"
                    self.emit("operation:phase", {"phase": "installing", "is_busy": True, "can_stop": False, "op": self.active_operation})
                    self.emit("window:closable", {"closable": False})
                elif getattr(self, "_framework_download_active", False) and re.match(r"^(compiling|building|linking|archiving|checking size)\b", low):
                    self._framework_download_active = False
                    self._current_op_phase = "compiling"
                    self.emit("operation:phase", {"phase": "compile", "is_busy": True, "can_stop": True, "op": self.active_operation})
                    self.emit("window:closable", {"closable": True})

                LINKER_ERROR_HINTS = (
                    "undefined reference to",
                    "multiple definition of",
                    "cannot find -l",
                    "undefined symbol",
                    "duplicate symbol",
                    "ld returned",
                    "collect2",
                    "overflowed by",
                    "will not fit in region",
                    "relocation truncated",
                    "section `",
                    "region `",
                )
                is_source_excerpt = bool(re.match(r'^\s*(?:\d+\s*\||\|)', line_clean))
                is_linker_error = not is_source_excerpt and (
                    any(hint in low for hint in LINKER_ERROR_HINTS)
                    or bool(re.search(r'(?:^|[\\/])(?:[\w.+-]*-)?ld(?:\.exe)?:', low))
                )
                is_gcc_diagnostic = not is_source_excerpt and bool(re.search(r':\d+(?::\d+)?:\s*(fatal\s+error|error|warning|note)\s*:', low))
                is_generic_error = "error:" in low and "werror" not in low
                is_generic_warning = "warning:" in low
                is_scons_wrapper = bool(re.search(r'^\*\*\*\s+\[', line_clean))
                if _scons_cache_hit.match(line_clean):
                    _cache_hits[0] += 1
                    continue
                build_progress = _match_build_progress(line_clean)
                is_scons_progress = build_progress is not None
                is_build_mode = bool(re.fullmatch(r'Building in (?:release|debug) mode(?:\.{3})?', line_clean, re.IGNORECASE))
                is_build_metadata = bool(_build_metadata_pattern.fullmatch(line_clean))
                is_build_summary = bool(_build_summary_pattern.match(line_clean))
                is_build_decoration = bool(re.fullmatch(r'[-=*]{3,}\s*', line_clean)) or line_clean == "*"
                if not is_scons_progress:
                    _last_progress_text[0] = None

                is_context_header = (
                    "in function" in low or
                    "in member function" in low or
                    "in constructor" in low or
                    "in destructor" in low or
                    "at global scope" in low or
                    "in file included from" in low or
                    low.startswith("from ") or
                    low.startswith("in file included")
                )

                if is_scons_progress or is_build_mode or is_build_summary or re.match(r'^(?:tool|platform|library) manager:.*has been installed!?$', low):
                    _in_error_block[0] = False

                if is_scons_progress or is_build_mode:
                    if _tool_dl_start[0] is not None:
                        _tool_dl_total[0] += time.time() - _tool_dl_start[0]
                        _tool_dl_start[0] = None
                    if _build_start[0] is None:
                        _build_start[0] = time.time()

                if is_gcc_diagnostic or is_context_header:
                    _in_error_block[0] = True
                    if "warning" in low and "error" not in low:
                        _error_block_type[0] = "warning"
                    elif "note" in low:
                        _error_block_type[0] = "info"
                    elif is_context_header and not is_gcc_diagnostic:
                        _error_block_type[0] = "info"
                    else:
                        _error_block_type[0] = "error"

                if _ubuntu_build_info is not None:
                    if (is_linker_error or is_gcc_diagnostic or is_context_header or _in_error_block[0]
                            or is_generic_error or is_generic_warning):
                        _ubuntu_build_info.flush()
                    elif _ubuntu_build_info.consume(line_clean):
                        continue

                pct_match = re.search(r'\[\s*(\d+)%\s*\]', line_clean)
                if pct_match:
                    self.emit("console:progress", {"action": "Compiling"})

                # Suppress only known banners outside diagnostic context. A
                # source string or custom builder status remains useful output.
                if not (is_linker_error or is_gcc_diagnostic or is_context_header or _in_error_block[0]
                        or is_generic_error or is_generic_warning) and (
                    _build_promotion_pattern.match(line_clean) or is_build_decoration
                    or _build_routine_pattern.fullmatch(line_clean)
                ):
                    continue
                merged = re.fullmatch(r"Merged (\d+) ELF sections?\.?", line_clean.strip(), re.IGNORECASE)
                if merged and not (is_linker_error or is_gcc_diagnostic or is_context_header or _in_error_block[0]
                                   or is_generic_error or is_generic_warning):
                    # A firmware image step in its own color: orange, apart from archive/index.
                    count = int(merged.group(1))
                    _ensure_post_deps_divider()
                    self.emit("console:log", {"text": f"  Merged    {count} ELF section{'s' if count != 1 else ''}",
                                              "tag": "orange", "newline": True})
                    continue

                # Route line display
                if is_linker_error:
                    _ensure_post_deps_divider()
                    self.emit("console:log", {"text": f"  {line_clean}", "tag": "error", "newline": True})
                    _in_error_block[0] = False
                elif is_gcc_diagnostic or is_context_header:
                    _ensure_post_deps_divider()
                    if _format_gcc_diagnostic(line_clean) is None:
                        prefix = "    " if is_context_header else "      "
                        self.emit("console:log", {"text": f"{prefix}{line_clean}", "tag": _error_block_type[0], "newline": True})
                elif is_scons_wrapper:
                    _ensure_post_deps_divider()
                    self.emit("console:log", {"text": f"  {line_clean}", "tag": "error", "newline": True})
                    _in_error_block[0] = False
                elif _in_error_block[0]:
                    prefix = "    " if is_context_header else "      "
                    self.emit("console:log", {"text": f"{prefix}{line_clean}", "tag": _error_block_type[0], "newline": True})
                    if "compilation terminated" in low:
                        _in_error_block[0] = False
                elif (is_build_metadata or is_build_summary) and not (is_generic_error or is_generic_warning):
                    pass  # Standard metadata/outcome is summarized after exit.
                elif is_build_mode:
                    _ensure_post_deps_divider()
                    self.emit("console:log", {
                        "text": f"  {line_clean}" + ("" if line_clean.endswith("...") else "..."),
                        "tag": "info", "newline": True,
                    })
                elif is_generic_error:
                    _ensure_post_deps_divider()
                    self.emit("console:log", {"text": f"  {line_clean}", "tag": "error", "newline": True})
                elif is_generic_warning:
                    _ensure_post_deps_divider()
                    self.emit("console:log", {"text": f"  {line_clean}", "tag": "warning", "newline": True})
                elif re.match(r'^Processing\s+\S+\s*\(', line_clean, re.IGNORECASE):
                    self.emit("console:log", {"text": f"    {line_clean}", "tag": "purple", "newline": True})
                    if not _first_divider_printed[0]:
                        _first_divider_printed[0] = True
                        self.emit("console:log", {"text": "  ──────────────────────────────────────────────────", "tag": "purple_dim", "newline": True})
                elif re.match(r'^(?:tool|platform)[\s-]manager:', low):
                    item = re.sub(r'^(?:tool|platform)[\s-]manager:\s*', '', line_clean, flags=re.IGNORECASE).strip()
                    item = re.sub(r'^(?:installing|downloading|unpacking)\s+', '', item, flags=re.IGNORECASE).strip()
                    item = re.split(r'\s+has been installed!?$', item, flags=re.IGNORECASE)[0].strip()
                    if "tool-scons" in low and (
                        re.match(r'^(?:tool|platform)[\s-]manager:\s*(?:installing|downloading|unpacking)\b', low)
                        or re.search(r'\bhas been installed!?$', low)
                    ):
                        continue  # Routine internal engine checks; failures still remain visible.
                    manager_kind = "Toolchain/Tool" if ("tool" in low) else "Platform/Framework"
                    _current_framework_item[0] = item
                    if "installing" in low:
                        if item not in _framework_logged_installs:
                            _framework_logged_installs.add(item)
                            self.emit("console:log", {"text": f"  Checking {manager_kind}: {item}", "tag": "info", "newline": True})
                            _deps_content_printed[0] = True
                    elif "installed" in low:
                        if item not in _framework_logged_done:
                            _framework_logged_done.add(item)
                            item_label = item if len(item) <= 44 else item[:41] + "..."
                            full_bar = "▰" * 30
                            self.emit("console:log", {
                                "text": f"  Unpacking   [{item_label}]  {full_bar}  100%",
                                "tag": "success",
                                "replace_pattern": rf"(?:Downloading|Unpacking)\s+\[{re.escape(item_label)}\]",
                                "newline": True
                            })
                            self.emit("console:log", {"text": f"  Installed {manager_kind}: {item}", "tag": "success", "newline": True})
                            _deps_content_printed[0] = True
                    else:
                        self.emit("console:log", {"text": line_clean, "tag": "dim", "newline": True})
                elif low.startswith("library manager:"):
                    if not _first_divider_printed[0]:
                        _first_divider_printed[0] = True
                        self.emit("console:log", {"text": "  ──────────────────────────────────────────────────", "tag": "purple_dim", "newline": True})
                    formatted_lib_line = line_clean
                    formatted_lib_line = re.sub(r'\bInstalling\b', 'Linking', formatted_lib_line)
                    formatted_lib_line = re.sub(r'\binstalling\b', 'linking', formatted_lib_line)
                    formatted_lib_line = re.sub(r'\bhas been installed\b', 'has been linked', formatted_lib_line, flags=re.IGNORECASE)
                    formatted_lib_line = re.sub(r'\bInstalled\b', 'Linked', formatted_lib_line)
                    self.emit("console:log", {"text": f"    {formatted_lib_line}", "tag": "info", "newline": True})
                    _deps_content_printed[0] = True
                elif re.match(r'^(?:downloading|unpacking)\b', low):
                    if _tool_dl_start[0] is None:
                        _tool_dl_start[0] = time.time()
                    if not _framework_banner_shown[0]:
                        _framework_banner_shown[0] = True
                        self.emit("console:log", {"text": "", "newline": True})
                        self.emit("console:log", {"text": "  ────────────────────────────────────────────────────────────────────────────", "tag": "warning", "newline": True})
                        self.emit("console:log", {"text": "  Preparing required core framework & toolchain packages...", "tag": "warning", "newline": True})
                        self.emit("console:log", {"text": "    A required shared PlatformIO package is actually being downloaded/unpacked.", "tag": "info", "newline": True})
                        self.emit("console:log", {"text": "    Keep the application open until package preparation finishes.", "tag": "info", "newline": True})
                        self.emit("console:log", {"text": "  ────────────────────────────────────────────────────────────────────────────", "tag": "warning", "newline": True})
                        self.emit("console:log", {"text": "", "newline": True})

                    pcts = re.findall(r'(\d+)%', line_clean)
                    if pcts:
                        pct = int(pcts[-1])
                        filled = int(pct / 100 * 30)
                        bar = "▰" * filled + "▱" * (30 - filled)
                        act_name = "Downloading" if "downloading" in low else "Unpacking"
                        item = _current_framework_item[0] or "core framework package"
                        item_label = item if len(item) <= 44 else item[:41] + "..."
                        icon = "" if pct >= 100 else "  "
                        progress_text = f"  {icon}{act_name:<11} [{item_label}]  {bar}  {pct:3d}%"
                        self.emit("console:log", {
                            "text": progress_text,
                            "tag": "success" if pct >= 100 else "info",
                            "replace_pattern": rf"(?:Downloading|Unpacking)\s+\[{re.escape(item_label)}\]",
                            "newline": True
                        })
                    else:
                        self.emit("console:log", {"text": line_clean, "tag": "dim", "newline": True})
                elif is_scons_progress:
                    progress_action, progress_target = build_progress
                    # Every build step on its own line, with the path a person recognizes:
                    # PlatformIO's .pio/build/<env>/ prefix and the object suffix are dropped.
                    shown = re.sub(r"^(?:.*/)?\.pio/build/[^/]+/", "", progress_target)
                    shown = re.sub(r"\.(?:o|obj)$", "", shown, flags=re.IGNORECASE) or progress_target
                    _prog_text, _prog_tag = None, "info"
                    if progress_action == "compiling":
                        _prog_text = f"  Compiling {shown}"
                        _compiled_files[0] += 1
                    elif progress_action == "archiving":
                        _prog_text, _prog_tag = f"  Archiving {shown}", "purple"
                    elif progress_action == "indexing":
                        _prog_text, _prog_tag = f"  Indexing  {shown}", "system"
                    elif progress_action == "linking":
                        _prog_text = f"  Linking   {shown}"
                    elif progress_action in ("checking size", "retrieving maximum program size"):
                        _prog_text = "  Checking firmware size"
                    elif progress_action in ("building", "generating partitions"):
                        target_name = shown.rsplit("/", 1)[-1]
                        if "bootloader" in target_name.lower():
                            _prog_text = f"  Building bootloader image ({target_name})"
                        elif progress_action == "generating partitions" or "partition" in target_name.lower():
                            _prog_text = f"  Building partition table ({target_name})"
                        elif "firmware" in target_name.lower() or target_name.endswith((".bin", ".hex")):
                            _prog_text = f"  Building firmware image ({target_name})"
                        else:
                            _prog_text = f"  Building {target_name}"

                    if _expected_files[0] and progress_action in ("compiling", "archiving", "indexing"):
                        # Known total: one loading line; the current step rides along.
                        _ensure_post_deps_divider()
                        _last_progress_text[0] = _prog_text
                        _files_bar(shown)
                    elif _prog_text and (progress_action == "compiling" or _prog_text != _last_progress_text[0]):
                        _ensure_post_deps_divider()
                        _last_progress_text[0] = _prog_text
                        self.emit("console:log", {"text": _prog_text, "tag": _prog_tag, "newline": True})
                    elif not _prog_text:
                        self.emit("console:log", {"text": line_clean, "tag": "dim", "newline": True})
                else:
                    # Frameworks and custom builders can emit useful diagnostics
                    # outside GCC's syntax. Do not silently lose unknown stdout.
                    self.emit("console:log", {"text": line_clean, "tag": "dim", "newline": True})

            if _ubuntu_build_info is not None:
                _ubuntu_build_info.flush()
            if _compiled_files[0] and _expected_files[0]:
                _files_bar("", final=True)
            elif _compiled_files[0]:
                self.emit("console:log", {"text": f"  Compiled {_compiled_files[0]} source files", "tag": "success",
                                          "newline": True})
            if _cache_hits[0]:
                self.emit("console:log", {"text": f"  Reused {_cache_hits[0]} compiled files from the build cache.", "tag": "dim", "newline": True})
            self._active_process.stdout.close()
            rc = self._active_process.wait()
            if rc == 0 and _files_record is not None:
                # Remember this target's file count: its next full build shows N/total.
                try:
                    objects = sum(1 for _ in self._board_build_dir(build_board).rglob("*.o"))
                    if objects:
                        _files_record.write_text(json.dumps({"files": objects}), encoding="utf-8")
                except OSError:
                    pass

            duration = round(time.time() - start_time, 2)
            was_stopped = getattr(self, "_stop_requested", False) or (sys.platform != "win32" and rc < 0)

            if was_stopped:
                self._clean_temporary_compile_artifacts(cache_root)
                self.emit("console:log", {"text": "", "newline": True})
                self.emit("console:log", {"text": "  ■ Compilation stopped safely by user.", "tag": "warning", "newline": True})
                self.emit("console:log", {"text": "  Temporary build artifacts cleared. Project is ready to be rebuilt.", "tag": "info", "newline": True})
                self.is_busy = False
                self.active_operation = None
                self._current_op_phase = None
                self.emit("operation:phase", {"phase": "idle", "is_busy": False})
                self.emit("window:closable", {"closable": True})
                return False
            elif rc == 0:
                if _tool_dl_start[0] is not None:
                    _tool_dl_total[0] += time.time() - _tool_dl_start[0]
                    _tool_dl_start[0] = None

                if (self.current_board != build_board or self._board_cache_key(build_board) != build_key
                        or self._hash_sources(build_board) != build_source_hash
                        or set(staged_hashes) != {path.name for path in src_dir.iterdir() if path.is_file()}
                        or any(file_digest(src_dir / name) != digest
                               for name, digest in staged_hashes.items())):
                    raise RuntimeError("The sketch or target changed during compilation. Compile again before uploading.")
                self._last_source_hash = build_source_hash
                self._last_compiled_board = build_board

                captured_meta: dict[str, Any] = {}
                for raw in output_lines:
                    line = _strip_terminal_escapes(raw)
                    low = line.lower()
                    if low.startswith("debug:") and "debug" not in captured_meta:
                        captured_meta["debug"] = line
                    elif low.startswith("ram:") and "ram" not in captured_meta:
                        captured_meta["ram"] = line
                    elif low.startswith("flash:") and "flash" not in captured_meta:
                        captured_meta["flash"] = line
                if captured_meta:
                    captured_meta["env_name"] = "mcu_env"
                    captured_meta["source_hash"] = self._last_source_hash
                    try:
                        board_build_dir = self._board_build_dir(build_board)
                        firmware = board_build_dir / "firmware.bin"
                        if not firmware.exists():
                            firmware = next((board_build_dir / filename for filename in ("firmware.hex", "firmware.uf2", "firmware.elf")
                                             if (board_build_dir / filename).is_file()), firmware)
                        if firmware.exists():
                            stat = firmware.stat()
                            captured_meta["firmware_size"] = stat.st_size
                            captured_meta["firmware_mtime_ns"] = stat.st_mtime_ns
                    except OSError:
                        pass

                if android_token:
                    try:
                        build = self._board_build_dir(build_board)
                        binaries = self._locate_soft_reset_fast_binaries(
                            self.sketch_dir_path, build_board, "espressif32", build_dir=build, skip_mtime_check=True,
                        )
                        if not binaries:
                            raise ValueError("The desktop upload images are incomplete.")
                        captured_meta["android_export"] = android_export.capture_plan(build, core_dir, android_token, binaries)
                    except (OSError, ValueError, KeyError, TypeError) as exc:
                        # Android may reject an otherwise valid desktop build.
                        captured_meta["android_export_error"] = str(exc) if isinstance(exc, ValueError) else (
                            "The prepared builder did not record a complete Android flash plan.")
                if not self._save_compile_cache(build_board, build_source_hash, build_metadata=captured_meta or None,
                                                build_inputs=build_inputs):
                    raise RuntimeError("The compiled build could not be verified and saved for this board.")
                self.update_skip_compile_availability()
                threading.Thread(target=prune_object_cache, args=(core_dir,), name="MCU_ObjectCachePrune",
                                 daemon=True).start()
                if not is_upload:
                    self.emit("console:progress", {"action": "Completed"})

                for line in output_lines:
                    low = line.lower()
                    if any(kw in low for kw in ("ram:", "flash:")):
                        self.emit("console:log", {"text": f"  {line.strip()}", "tag": "success", "newline": True})

                # Artifact confirmation banner
                try:
                    target_env_dir = self._board_build_dir(build_board)
                    fw_file = target_env_dir / "firmware.bin"
                    if not fw_file.exists():
                        fw_file = next((target_env_dir / filename for filename in ("firmware.hex", "firmware.uf2", "firmware.elf")
                                        if (target_env_dir / filename).is_file()), fw_file)
                    bl_file = target_env_dir / "bootloader.bin"
                    pt_file = target_env_dir / "partitions.bin"
                    if fw_file.exists():
                        fw_kb = round(fw_file.stat().st_size / 1024, 1)
                        binfo = self._resolve_board_info(self.current_board)
                        chip_label = str(binfo.get("board", "")).upper() or self.current_board
                        self.emit("console:log", {"text": f"  Successfully created {chip_label} image ({fw_file.name})", "tag": "success", "newline": True})
                        self.emit("console:log", {"text": f"  Binary artifact: {fw_file.name} ({fw_kb} KB) ready for upload", "tag": "success", "newline": True})
                    if bl_file.exists() and pt_file.exists():
                        self.emit("console:log", {"text": "  Bootloader & partitions verified OK", "tag": "dim", "newline": True})
                except Exception:
                    pass

                total_sec = round(time.time() - start_time, 1)
                tool_dl_sec = round(_tool_dl_total[0], 1)
                if _build_start[0] is not None:
                    build_sec = max(0.0, round(time.time() - _build_start[0], 1))
                    build_sec = min(build_sec, total_sec)
                else:
                    build_sec = max(0.0, round(total_sec - tool_dl_sec, 1))

                self.emit("console:log", {"text": "", "newline": True})
                if tool_dl_sec >= 1.5:
                    breakdown_fields = [
                        ("Framework & Tool Download", f"{tool_dl_sec}s"),
                        ("Code Build & Compilation",  f"{build_sec}s"),
                        ("Total Elapsed Time",        f"{total_sec}s"),
                    ]
                    self._print_info_box("Compilation Time Breakdown", breakdown_fields)
                    self.emit("console:log", {
                        "text": f"  Compilation successful! (Build: {build_sec}s | Tools Download: {tool_dl_sec}s | Total: {total_sec}s)",
                        "tag": "success",
                        "newline": True
                    })
                else:
                    breakdown_fields = [
                        ("Code Build & Compilation",  f"{build_sec}s"),
                        ("Total Elapsed Time",        f"{total_sec}s"),
                    ]
                    self._print_info_box("Compilation Time Breakdown", breakdown_fields)
                    self.emit("console:log", {
                        "text": f"  Compilation successful! ({total_sec}s)",
                        "tag": "success",
                        "newline": True
                    })

                self._refresh_compatible_devices(force=True)
                self.emit("console:log", {
                    "text": "  Compatible devices analysis updated → see the 'Compatible Devices' tab.",
                    "tag": "dim",
                    "newline": True
                })

                # ── Check for Selected Board Hardware Compatibility ─────────────
                selected_board_name = str(self.current_board or "")
                try:
                    gpio_analysis = _analyze_gpio_compatibility(self.sketch_dir_path)
                    if selected_board_name in gpio_analysis.get("excluded", set()):
                        bad_hits = gpio_analysis.get("pin_hits", {}).get(selected_board_name, [])
                        bad_pins = sorted({pin for pin, _ in bad_hits})
                        if bad_pins:
                            pins_formatted = ", ".join(f"GPIO {p}" for p in bad_pins)
                            is_s3_selected = "s3" in selected_board_name.lower()
                            max_gpio = 48 if is_s3_selected else 39

                            self.emit("console:log", {"text": "", "newline": True})
                            self.emit("console:log", {"text": "  ", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  ════════════════════════════════════════════════════════════════════════════", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  CRITICAL HARDWARE INCOMPATIBILITY DETECTED ON SELECTED BOARD!", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  ════════════════════════════════════════════════════════════════════════════", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": f"  SELECTED BOARD : {selected_board_name.upper()}", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": f"  INVALID GPIO(S): {pins_formatted.upper()} IS OUT OF HARDWARE RANGE (MAX VALID: GPIO {max_gpio})!", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  ", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  THE COMPILER SUCCEEDED BUT THIS CODE WILL NOT WORK AT RUNTIME ON THIS BOARD!", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": f"  {selected_board_name.upper()} DOES NOT HAVE {pins_formatted.upper()} CONNECTED OR ACCESSIBLE ON THIS CHIP/BOARD VARIANT!", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  ", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  BOARD PINOUT VARIANT CONSIDERATIONS (30-PIN / 38-PIN / 44-PIN BOARDS):", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  - ESP32 DEV MODULE (30-PIN & 38-PIN BOARDS): HARDWARE GPIO RANGE IS 0-39 (MAX GPIO 39).", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  - ESP32-S3 DEV MODULE (38-PIN & 44-PIN BOARDS): HARDWARE GPIO RANGE IS 0-48 (MAX GPIO 48).", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "    NOTE: ON 38-PIN ESP32-S3 VARIANTS, HIGHER PINS (GPIO 45-48) & PSRAM PINS (GPIO 26-32)", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "    MAY NOT BE BROKEN OUT TO PHYSICAL HEADERS OR MAY BE USED BY ONBOARD NEOPIXEL/FLASH.", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  ", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  RECOMMENDED ACTION:", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  - CHANGE THE PIN IN YOUR CODE TO AN ACCESSIBLE GPIO (E.G., GPIO 2, 4, 16, 17), OR", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  - SWITCH SELECTED BOARD TO ESP32-S3 DEV MODULE IF YOUR PHYSICAL BOARD USES AN S3 CHIP!", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  ════════════════════════════════════════════════════════════════════════════", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "  ", "tag": "severe_alert", "newline": True})
                            self.emit("console:log", {"text": "", "newline": True})
                except Exception:
                    pass

                self.emit("notification", {"title": "Build Succeeded", "message": f"Compilation finished in {total_sec}s", "type": "success"})
                if not is_upload:
                    self.is_busy = False
                    self.active_operation = None
                    self._current_op_phase = None
                    self.emit("operation:phase", {"phase": "idle", "is_busy": False, "op": "compile", "success": True})
                    self.emit("window:closable", {"closable": True})
                return True
            else:
                failure_kind = classify_platformio_failure(output_lines)
                if failure_kind == "lock":
                    if not is_clean_retry:
                        self.emit("console:log", {"text": "A file is temporarily in use. Retrying once with the existing build objects preserved.", "tag": "warning", "newline": True})
                        time.sleep(0.3)
                        return self._compile_worker(is_upload=is_upload, is_clean_retry=True)
                    self.emit("console:log", {"text": "The build file remains unavailable. Release the file in the backup, preview or indexing application and try again. Existing build objects were preserved.", "tag": "warning", "newline": True})
                else:
                    self._clean_temporary_compile_artifacts(cache_root)
                if failure_kind == "cache" and not is_clean_retry:
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": "  Selected-board build cache inconsistency detected.", "tag": "warning", "newline": True})
                    self.emit("console:log", {"text": "  Automatically repairing workspace cache and retrying build...", "tag": "info", "newline": True})
                    self._clean_board_cache(self.current_board)
                    return self._compile_worker(is_upload=is_upload, is_clean_retry=True)
                elif failure_kind == "cache":
                    self.emit("console:log", {"text": "  Selected-board cache repair was already attempted once; preserving diagnostics and stopping.", "tag": "warning", "newline": True})

                self.emit("console:log", {"text": "", "newline": True})
                self.emit("console:log", {"text": f"  Compilation FAILED after {duration}s:", "tag": "error", "newline": True})

                parsed_errors = []
                err_pattern = re.compile(
                    r'^(?:([a-zA-Z]:[\\/][^:]+)|([^:]+)):(\d+):(\d+):\s+(fatal\s+error|error|warning|note):\s+(.+)$',
                    re.IGNORECASE
                )
                for l in output_lines:
                    m = err_pattern.match(l.strip())
                    if m:
                        file_path = m.group(1) or m.group(2)
                        line_num = m.group(3)
                        col_num = m.group(4)
                        error_type = m.group(5)
                        error_msg = m.group(6)
                        parsed_errors.append({
                            "file": _diagnostic_location(file_path),
                            "line": line_num,
                            "col": col_num,
                            "type": error_type,
                            "msg": error_msg.strip()
                        })

                # ── Check if this is a board-mismatch rather than a real code bug ──
                selected_board = str(self.current_board or "")
                try:
                    compat_boards, compat_reasons = detect_board_compatibility(self.sketch_dir_path)
                    is_board_mismatch = bool(compat_boards) and selected_board not in compat_boards
                except Exception:
                    is_board_mismatch = False
                    compat_boards = set()

                # ── Check for Arduino UNO Global F() Macro Diagnostic Hint ────────
                from main.core.file_utils import detect_global_f_macro_error
                f_macro_error = detect_global_f_macro_error(output_lines)
                if f_macro_error:
                    loc_suffix = ""
                    if f_macro_error.get("file"):
                        loc_suffix = f" in {f_macro_error['file']}"
                        if f_macro_error.get("line"):
                            loc_suffix += f":{f_macro_error['line']}"

                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": "  ────────────────────────────────────────────────────────────────────────────", "tag": "warning", "newline": True})
                    self.emit("console:log", {"text": "  ARDUINO COMPILER DIAGNOSTIC HINT: Global F() Macro Error", "tag": "warning", "newline": True})
                    self.emit("console:log", {"text": "  ────────────────────────────────────────────────────────────────────────────", "tag": "warning", "newline": True})
                    self.emit("console:log", {"text": f"  Scope Violation Detected{loc_suffix}:", "tag": "error", "newline": True})
                    self.emit("console:log", {"text": "    statement-expressions are not allowed outside functions nor in template-argument lists", "tag": "dim", "newline": True})
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": "  Root Cause:", "tag": "info", "newline": True})
                    self.emit("console:log", {"text": "    The F() macro was used outside a function body (at global/file scope).", "tag": "normal", "newline": True})
                    self.emit("console:log", {"text": "    On AVR (Arduino Uno, Nano, Mega), F() expands via PSTR() into a GCC", "tag": "normal", "newline": True})
                    self.emit("console:log", {"text": "    statement-expression ({ ... }). GNU C++ forbids statement-expressions", "tag": "normal", "newline": True})
                    self.emit("console:log", {"text": "    outside functions or in template arguments.", "tag": "normal", "newline": True})
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": "  Note on WString.h:", "tag": "info", "newline": True})
                    self.emit("console:log", {"text": "    The core header WString.h is NOT broken or corrupt! It is reported only", "tag": "normal", "newline": True})
                    self.emit("console:log", {"text": "    because F() is defined there. The issue is where F() is called in your sketch.", "tag": "normal", "newline": True})
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": "  Actionable Solutions:", "tag": "success", "newline": True})
                    self.emit("console:log", {"text": "    Option 1: Define global flash strings using PROGMEM directly:", "tag": "normal", "newline": True})
                    self.emit("console:log", {"text": '      const char myMessage[] PROGMEM = "Your string";', "tag": "info", "newline": True})
                    self.emit("console:log", {"text": "      // Then print using: Serial.print((__FlashStringHelper*)myMessage);", "tag": "dim", "newline": True})
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": "    Option 2: Move the F() macro call inside setup() or a function body:", "tag": "normal", "newline": True})
                    self.emit("console:log", {"text": "      void setup() {", "tag": "info", "newline": True})
                    self.emit("console:log", {"text": '          Serial.println(F("Your string")); // F() is valid inside functions', "tag": "info", "newline": True})
                    self.emit("console:log", {"text": "      }", "tag": "info", "newline": True})
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": "  For full technical analysis, see NOTE.txt in the project root.", "tag": "dim", "newline": True})
                    self.emit("console:log", {"text": "  ────────────────────────────────────────────────────────────────────────────", "tag": "warning", "newline": True})
                    self.emit("console:log", {"text": "", "newline": True})

                # ── A standard header this board's core leaves out (SoftwareSerial.h on ESP32) ──
                try:
                    from main.core.board_compat import missing_core_header_notices
                    header_notices = missing_core_header_notices(
                        output_lines, self._resolve_board_info(selected_board).get("platform", ""),
                        _get_safe_platformio_core_dir(SCRIPT_DIR))
                except Exception:
                    header_notices = []
                for header, shipped, advice in header_notices:
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": f"  {header} is not available out of the box for {selected_board}.",
                                              "tag": "warning", "newline": True})
                    if shipped:
                        cores = "cores" if " and " in shipped else "core"
                        self.emit("console:log", {"text": f"     It comes with the {shipped} {cores}, not with this board's.",
                                                  "tag": "info", "newline": True})
                    self.emit("console:log", {"text": f"     {advice}", "tag": "info", "newline": True})

                if is_board_mismatch:
                    # ── Board mismatch: show a single, clear message ──
                    _platforms = {
                        SUPPORTED_BOARDS.get(b, {}).get("platform", "")
                        for b in compat_boards
                    }
                    _plat_labels = {
                        "espressif32": "ESP32-family",
                        "espressif8266": "ESP8266-family",
                        "atmelavr": "Arduino AVR (Uno, Nano, Mega …)",
                    }
                    family_names = sorted(
                        str(_plat_labels.get(p, p) or p) for p in _platforms if p
                    )
                    compat_summary = ", ".join(family_names) if family_names else "other boards"
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": "  This sketch is NOT compatible with the selected board.", "tag": "warning", "newline": True})
                    self.emit("console:log", {"text": f"     Selected board : {selected_board}", "tag": "warning", "newline": True})
                    self.emit("console:log", {"text": f"     Compatible with: {compat_summary}", "tag": "info", "newline": True})
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": "  Please select a compatible board and try again.", "tag": "info", "newline": True})
                elif parsed_errors:
                    seen_issues = set()
                    errors_by_file: dict[str, list[dict]] = {}
                    for err in parsed_errors:
                        key = (err["file"], err["line"], err["col"], err["type"].lower(), err["msg"])
                        if key not in seen_issues:
                            seen_issues.add(key)
                            errors_by_file.setdefault(err["file"], []).append(err)

                    has_real_errors = any(
                        "error" in e["type"].lower() and "warning" not in e["type"].lower()
                        for e in parsed_errors
                    )
                    header_tag = "error" if has_real_errors else "warning"
                    self.emit("console:log", {"text": " ISSUES LISTED BY FILE:", "tag": header_tag, "newline": True})
                    self.emit("console:log", {"text": "─" * 50, "tag": header_tag, "newline": True})

                    for fname, errs in errors_by_file.items():
                        self.emit("console:log", {"text": f"  {fname}", "tag": "warning", "newline": True})
                        for e in errs:
                            severity = e["type"].lower().strip()
                            tag = "info" if "note" in severity else ("warning" if "warning" in severity else "error")
                            bullet = "•"
                            self.emit("console:log", {
                                "text": f"     {bullet} Line {e['line']} (Col {e['col']}): {severity} — {e['msg']}",
                                "tag": tag,
                                "newline": True
                            })
                    self.emit("console:log", {"text": "─" * 50, "tag": header_tag, "newline": True})

                notif_msg = f"Global F() macro error outside functions (exit code {rc}). See Console Hint." if f_macro_error else f"Compilation failed with exit code {rc}"
                if header_notices and not f_macro_error:
                    notif_msg = f"{header_notices[0][0]} is not available out of the box for this board. See the Build Console."
                self.emit("notification", {
                    "title": "Build Failed",
                    "message": notif_msg,
                    "type": "error",
                    "details": {"hint": "global_f_macro", "file": f_macro_error.get("file"), "line": f_macro_error.get("line")} if f_macro_error else {}
                })
                self.is_busy = False
                self.active_operation = None
                self._current_op_phase = None
                self.emit("operation:phase", {"phase": "idle", "is_busy": False})
                self.emit("window:closable", {"closable": True})
                return False

        except Exception as e:
            self.emit("console:log", {"text": f"Fatal compile error: {e}", "tag": "error", "newline": True})
            self.is_busy = False
            self.active_operation = None
            self._current_op_phase = None
            self.emit("operation:phase", {"phase": "idle", "is_busy": False})
            self.emit("window:closable", {"closable": True})
            return False

    def _resolve_board_info(self, board_name: str | None = None) -> dict[str, Any]:
        """Resolve current catalog data without guessing or retaining stale IDs."""
        if not board_name:
            board_name = getattr(self, "current_board", "") or ""
        if not board_name:
            return {}
        if self.is_micropython:
            from main.core.micropython_backend import board_info
            return board_info(board_name)
        info = SUPPORTED_BOARDS.get(board_name)
        if info is None:
            # A name saved before this board's copies were merged or renamed.
            board_name = SUPPORTED_BOARDS.canonical(str(board_name))
            info = SUPPORTED_BOARDS.get(board_name) if board_name else None
        if info is None:
            return {}
        info = dict(info)
        framework = getattr(self, "_board_frameworks", {}).get(board_name)
        if framework and framework in info.get("frameworks", []):
            info["framework"] = framework
        return info

    def adopt_catalog_labels(self) -> bool:
        """Follow a renamed row after a catalog refresh; True when the selection moved."""
        frameworks = getattr(self, "_board_frameworks", {})
        for name in [name for name in frameworks if name not in SUPPORTED_BOARDS]:
            current = SUPPORTED_BOARDS.canonical(name)
            if current:
                frameworks.setdefault(current, frameworks[name])
        selected = getattr(self, "current_board", "")
        if not selected or selected in SUPPORTED_BOARDS or self.is_micropython:
            return False
        current = SUPPORTED_BOARDS.canonical(selected)
        if not current or getattr(self, "is_busy", False):
            return False
        self.current_board = current
        self.emit("board:selected", {"board_name": current})
        return True

    def _check_target(self, action: str, *, sketch: bool = False, usb: bool = False,
                      log_event: str = "console:log") -> bool:
        from main.core.target_profile import target_problem
        no_board = not getattr(self, "current_board", "")
        if no_board:
            problem = "Select a board in Controls first."
        elif usb and is_network_port(port := getattr(self, "current_port", "")):
            problem = f"{port} is a Wi-Fi (OTA) port. Select the board's USB port to reset it."
        else:
            has_ino = bool(sketch and self.sketch_dir_path and next(self.sketch_dir_path.glob("*.ino"), None))
            problem = target_problem(self._resolve_board_info(), arduino_sketch=has_ino)
        if not problem:
            return True
        self.emit(log_event, {"text": f"{action} unavailable: {problem}",
                              "tag": "warning" if no_board else "error", "newline": True})
        self.emit("notification", {"title": f"{action} unavailable", "message": problem, "type": "warning"})
        return False

    def _hash_sources(self, board_name: str | None = None, *, source_files: dict[str, Path] | None = None) -> str:
        """Calculate MD5 digest of all sketch sources for build cache hit detection."""
        hasher = hashlib.md5()
        hasher.update(sys.platform.encode("utf-8"))
        # Firmware built with another framework/target (its manifest bytes included) is never reused.
        _name, info = self._build_identity(board_name)
        hasher.update(json.dumps(self._target_identity(info), sort_keys=True, default=str).encode("utf-8"))
        try:
            files = ({path.name: path for path in get_sketch_files_fast(self.sketch_dir_path)}
                     if source_files is None else source_files)
            for name, f in sorted(files.items()):
                hasher.update(name.encode("utf-8"))
                # This is a build/upload safety boundary, not an editor preview.
                # FAT/exFAT timestamps can be coarse or deliberately preserved;
                # same-sized replacements must never reuse older firmware.
                with f.open("rb") as source:
                    for chunk in iter(lambda: source.read(131072), b""):
                        hasher.update(chunk)
        except OSError as exc:
            raise RuntimeError(f"Cannot verify source content: {exc}") from exc
        # Firmware built with other Secret Keys values is never reused; no keys, no change.
        from main.core.secret_keys import SecretKeyError, build_values, digest
        try:
            used = digest(build_values(self.sketch_dir_path, files.values()))
        except SecretKeyError:
            used = "unreadable"  # The build itself reports why.
        if used:
            hasher.update(b"secret-keys:" + used.encode("ascii"))
        return hasher.hexdigest()

    def _web_bundle_dir(self, platform: str | None = None):
        """The sketch's data/ folder when an ESP board can take it as a LittleFS image, else None."""
        if platform is None:
            platform = str(self._resolve_board_info(self.current_board).get("platform") or "")
        folder = self.sketch_dir_path / "data" if self.sketch_dir_path else None
        return folder if folder and folder.is_dir() and platform in ("espressif32", "espressif8266") else None

    # ── data/ as LittleFS (web pages or any other files): its own section, box, progress row and color ──
    WEB_BUNDLE_TRIES = 3

    def _littlefs_log(self, text: str, tag: str = "littlefs", **details) -> None:
        """LittleFS rows keep their own color, apart from the firmware's."""
        self.emit("console:log", {"text": text, "tag": tag, "newline": True, **details})

    def _littlefs_row(self, key: str, text: str) -> None:
        """A LittleFS status row that the next status of the same kind replaces in place."""
        self._littlefs_log(text, progress_key=f"{getattr(self, '_op_session_id', 0)}:littlefs-{key}")

    def _littlefs_section(self) -> None:
        self.emit("console:log", {"text": "", "newline": True})
        for text in ("=" * 50, "   LITTLEFS (data/)", "=" * 50):
            self._littlefs_log(text, "littlefs_header")

    def _littlefs_bar(self, state: dict, percent: float, note: str = "") -> None:
        total = state.get("total")
        written = int(total * min(100.0, percent) / 100) if total else None
        self._append_upload_progress("LittleFS", 1, 1, percent, written, total, note=note, key="littlefs-flash")

    def _littlefs_progress(self, line: str, state: dict) -> None:
        """One esptool / uploadfs line as the console's own rows; the raw line stays hidden
        (kept in state["raw"] for a failure)."""
        clean = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", line).strip()
        if not clean:
            return
        state.setdefault("raw", []).append(clean)
        low = clean.lower()
        if low.startswith("connecting"):
            if not state.get("connecting"):
                state["connecting"] = True
                self._littlefs_row("connect", "  ◇ Connecting to the board…")
        elif low.startswith(("connected to", "chip is ", "chip type")):
            if not state.get("connected"):
                state["connected"] = True
                self._littlefs_row("connect", "  Connected to the bootloader")
        elif match := re.match(r"Compressed (\d+) bytes to \d+", clean):
            state["total"] = int(match.group(1))
            self._littlefs_bar(state, 0.0)
        elif match := re.match(r"Writing at 0x[0-9a-fA-F]+\D*?(\d+(?:\.\d+)?)\s*%", clean):
            self._littlefs_bar(state, float(match.group(1)))
        elif match := re.match(r"Wrote (\d+) bytes", clean):
            state["total"] = state.get("total") or int(match.group(1))
            self._littlefs_bar(state, 100.0)
        elif low.startswith("hash of data verified"):
            state["verified"] = True
            self._littlefs_bar(state, 100.0, "verified")

    def _littlefs_failure(self, state: dict, *, last: bool) -> None:
        """A failed write shows what the tool said: its error lines, and everything on the last try."""
        raw = state.get("raw") or []
        errors = [line for line in raw if re.search(r"error|fatal|failed|could not|no such|permission|timed? ?out", line, re.I)]
        for line in errors or raw[-3:]:
            self.emit("console:log", {"text": "    " + line, "tag": "error", "newline": True})
        if last and len(raw) > len(errors or raw[-3:]):
            self.emit("console:log", {"text": "  What the tool said:", "tag": "dim", "newline": True})
            for line in raw[-40:]:
                self.emit("console:log", {"text": "    " + line, "tag": "dim", "newline": True})

    def _web_bundle_retry_line(self, attempt: int, wait: int) -> None:
        self.emit("console:log", {
            "text": (f"  The board didn't answer the LittleFS write (try {attempt} of {self.WEB_BUNDLE_TRIES}). "
                     f"Trying again in {wait} s…"),
            "tag": "warning", "newline": True})

    def _web_bundle_not_uploaded(self, detail: str = "") -> None:
        self.emit("console:log", {
            "text": (f"  The firmware is on the board, but data/ did not reach its LittleFS{detail}. "
                     "Unplug and replug the board, then press Upload again."),
            "tag": "error", "newline": True})
        self.emit("notification", {"title": "LittleFS not written",
                                   "message": "The firmware uploaded; data/ did not reach LittleFS. See the console.",
                                   "type": "warning"})

    def _upload_web_bundle(self, pio_cmd, port, launch_env, cwd, creation_flags, startupinfo) -> bool:
        """ESP8266: write the sketch's data/ folder to the board's LittleFS with PlatformIO uploadfs."""
        self._littlefs_section()
        self._littlefs_log("  ◇ Building and writing the LittleFS image from data/ (PlatformIO uploadfs)…")
        command = pio_cmd + ["run", *PLATFORMIO_RUN_OPTIONS, "-e", "mcu_env", "-t", "uploadfs", "--upload-port", port]
        attempt = 0
        for attempt in range(1, self.WEB_BUNDLE_TRIES + 1):
            if attempt > 1:
                self._web_bundle_retry_line(attempt - 1, 2 * (attempt - 1))
                time.sleep(2 * (attempt - 1))
            self._wait_for_port(port)
            state, started = {}, time.monotonic()
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                       encoding="utf-8", errors="replace", creationflags=creation_flags,
                                       startupinfo=startupinfo, cwd=str(cwd), env=launch_env)
            self._active_process = process
            for line in process.stdout:
                self._littlefs_progress(line, state)
                if self._stop_requested and process.poll() is None:
                    process.terminate()
            if process.wait() == 0:
                self._print_info_box("LittleFS Upload", [
                    ("Result", "Written and verified" if state.get("verified") else "Written"),
                    ("Write Time", f"{round(time.monotonic() - started, 2)}s")], tag="littlefs_header")
                self._littlefs_log(f"  {self._data_summary(self._web_bundle_dir('espressif8266'))} written to LittleFS.")
                return True
            last = self._stop_requested or attempt == self.WEB_BUNDLE_TRIES
            self._littlefs_failure(state, last=last)
            if self._stop_requested:
                break
        self._web_bundle_not_uploaded(f" after {attempt} tries" if attempt > 1 else "")
        return False

    def _web_bundle_image(self, platform: str, build_dir) -> dict | None:
        """data/ as a LittleFS image for the partition scheme just built (ESP32), or None: no Web
        Bundle, or it can't go (an error line and a notification say why; the firmware still uploads)."""
        folder = self._web_bundle_dir(platform)
        if folder is None or platform != "espressif32":
            return None
        from main.core.web_bundle_image import WebBundleError, prepare
        self._littlefs_section()
        self._littlefs_row("build", "  ◇ Building the LittleFS image from data/…")
        try:
            core_dir, _ = _refresh_platformio_core_environment(SCRIPT_DIR)
            build_dir = Path(build_dir)
            bundle = prepare(folder, build_dir / "partitions.bin", core_dir, build_dir / "web_bundle_littlefs.bin",
                             **_HOST_RUNTIME.process_options())
        except Exception as error:  # A broken tool must never stop the firmware upload.
            message = str(error) if isinstance(error, WebBundleError) else f"The LittleFS image could not be built ({error})."
            self.emit("console:log", {"text": f"  LittleFS not written: {message}", "tag": "error", "newline": True})
            self.emit("notification", {"title": "LittleFS not written", "message": message, "type": "warning"})
            return None
        self._littlefs_row("build", "  LittleFS image built from data/")
        self._print_info_box("LittleFS Image", [
            ("Files", f"{bundle['files']} from data/ ({max(1, round(bundle['bytes'] / 1024))} KB)"),
            ("Partition", f"{bundle['name']} ({bundle['size'] // 1024} KB)"),
            ("LittleFS at", f"0x{bundle['offset']:X}")], tag="littlefs_header")
        return bundle

    def _attach_web_bundle(self, fast_bins: dict, binfo: dict) -> None:
        """Put data/ in the fast esptool write (ESP32), so firmware and web files go in one session."""
        fast_bins.pop("web_bundle", None)
        if fast_bins.get("recovery_only") or not fast_bins.get("firmware"):
            return
        platform = str(fast_bins.get("platform") or binfo.get("platform") or "").lower()
        bundle = self._web_bundle_image(platform, Path(fast_bins["firmware"]).parent)
        if bundle:
            fast_bins["web_bundle"] = bundle
            self._littlefs_log("  data/ goes in the same write as the firmware (Flashing … LittleFS).")

    def _web_bundle_written(self, bundle: dict, seconds: float | None = None, verified: bool = True) -> None:
        # ESP8266 images come from PlatformIO's buildfs, which knows no address: its linker script has it.
        at = f" at 0x{bundle['offset']:X}" if bundle.get("offset") is not None else ""
        fields = [("Result", "Written and verified" if verified else "Written"),
                  ("Written", f"{int(bundle.get('size') or 0):,} bytes{at}")]
        if seconds is not None:
            fields.append(("Write Time", f"{round(seconds, 2)}s"))
        self._print_info_box("LittleFS Upload", fields, tag="littlefs_header")
        self._littlefs_log(f"  {self._data_summary(bundle)} written to LittleFS{at}.")

    def _littlefs_ota_image(self, platform: str, board_name: str) -> dict | None:
        """data/ as a LittleFS image for a Wi-Fi (ArduinoOTA) upload, or None: no data/, or it could not
        be built (the console says why; the firmware still goes). ESP32 builds it for the partition
        table just compiled; ESP8266's filesystem region is in its linker script, so PlatformIO builds it."""
        platform = str(platform or "").lower()
        folder = self._web_bundle_dir(platform)
        if folder is None:
            return None
        build_dir = self._board_build_dir(board_name)
        if platform == "espressif32":
            return self._web_bundle_image(platform, build_dir)
        self._littlefs_section()
        self._littlefs_row("build", "  ◇ Building the LittleFS image from data/ (PlatformIO buildfs)…")
        image = build_dir / "littlefs.bin"
        try:
            pio_cmd = find_pio_executable()
            if not pio_cmd:
                raise RuntimeError("PlatformIO is not available. Run Bootstrap to repair it.")
            cache_root = self._board_workspace_dir(board_name)
            if not (cache_root / "platformio.ini").is_file():
                self._generate_platformio_ini(cache_root)
            _, launch_env = self._platformio_build_environment(self._get_jobs())
            cwd = _HOST_RUNTIME.compiler_working_directory(cache_root) if sys.platform == "win32" else cache_root
            image.unlink(missing_ok=True)
            result = subprocess.run(list(pio_cmd) + ["run", *PLATFORMIO_RUN_OPTIONS, "-e", "mcu_env", "-t", "buildfs"],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace", cwd=str(cwd), env=launch_env, timeout=300,
                                    **_HOST_RUNTIME.process_options())
            if result.returncode != 0 or not image.is_file():
                detail = " ".join((result.stdout or "").split())[-240:]
                raise RuntimeError(f"PlatformIO buildfs exited with code {result.returncode}: {detail or 'no output'}")
        except Exception as error:  # A broken tool must never stop the firmware upload.
            self.emit("console:log", {"text": f"  LittleFS not written: {error}", "tag": "error", "newline": True})
            self.emit("notification", {"title": "LittleFS not written", "message": str(error), "type": "warning"})
            return None
        self._littlefs_row("build", "  LittleFS image built from data/")
        from main.core.web_bundle_image import web_files
        return {"image": str(image), "size": image.stat().st_size, "files": len(web_files(folder)), "offset": None}

    @staticmethod
    def _data_summary(source) -> str:
        """'data/ (3 files)': a bundle's count, or a data/ folder's; never says what the files are for."""
        if isinstance(source, dict):
            count = source.get("files")
        else:
            from main.core.web_bundle_image import web_files
            count = len(web_files(source)) if source else None
        return f"data/ ({count} file{'' if count == 1 else 's'})" if count else "data/"

    def _send_web_bundle(self, port, binfo: dict, platform: str, build_dir, *, reset_after: bool, uploadfs) -> None:
        """After the firmware and before the board restart: write the sketch's data/ (ESP32 image,
        ESP8266 uploadfs). The restart attaches the Serial Monitor, which would hold the port."""
        platform = str(platform or binfo.get("platform") or "").lower()
        if not port or not self._web_bundle_dir(platform):
            return
        if platform == "espressif32":
            bundle = self._web_bundle_image(platform, build_dir)
            if bundle:
                self._write_web_bundle_image(port, binfo, bundle, reset_after=reset_after)
        else:
            uploadfs()

    @staticmethod
    def _wait_for_port(port: str, seconds: float = 8) -> None:
        """A native USB port comes back under the same name after a reset (Linux shows it as a path)."""
        if sys.platform == "win32":
            return
        deadline = time.monotonic() + seconds
        while not Path(port).exists() and time.monotonic() < deadline:
            time.sleep(0.25)

    def _run_web_bundle_esptool(self, command: list, environment: dict, state: dict):
        """One esptool session, shown as LittleFS rows. Returns the exit code (or the error text)."""
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                       encoding="utf-8", errors="replace", env=environment,
                                       **_HOST_RUNTIME.process_options())
        except OSError as error:
            state.setdefault("raw", []).append(str(error))
            return str(error)
        self._active_process = process
        for line in process.stdout:
            self._littlefs_progress(line, state)
            if getattr(self, "_stop_requested", False) is True and process.poll() is None:
                process.terminate()
        return process.wait()

    def _write_web_bundle_image(self, port: str, binfo: dict, bundle: dict, *, reset_after: bool = True) -> bool:
        """After a PlatformIO firmware upload: write the image with its own esptool session.

        A native USB port may still be coming back from the firmware write, so a connect that
        fails is tried again by itself before the upload reports it. Rewriting the image is safe:
        it replaces the whole filesystem partition and never touches the firmware."""
        chip, _ = self._esptool_target(self.current_board, binfo)
        speed = str(getattr(self, "_active_upload_speed", "") or "460800")
        native_usb = self._is_native_usb_port(port)
        command = list(self._get_esptool_cmd()) + (["--chip", chip] if chip else []) + [
            "--port", port, "--baud", speed, "--before", "usb-reset" if native_usb else "default-reset",
            # The app's own restart follows unless the programmer already restarted the board.
            "--after", "hard-reset" if reset_after else "no-reset",
            "write-flash", "-z", f"0x{bundle['offset']:X}", str(bundle["image"])]
        environment = os.environ.copy()
        environment["PYTHONUNBUFFERED"] = "1"
        environment["ESPTOOL_CONNECT_ATTEMPTS"] = "10"
        resume_monitor = False
        if (getattr(self, "serial_running", False) is True and getattr(self, "_serial_conn", None) is not None
                and self.current_port == port):
            self._stop_serial_monitor()  # esptool and the Serial Monitor can't share the port.
            resume_monitor = True
        code, attempt = None, 0
        try:
            for attempt in range(1, self.WEB_BUNDLE_TRIES + 1):
                if attempt > 1:
                    wait = 2 * (attempt - 1)
                    self._web_bundle_retry_line(attempt - 1, wait)
                    time.sleep(wait)
                if getattr(self, "_stop_requested", False) is True:
                    break
                self._wait_for_port(port)
                self._littlefs_row("connect", "  ◇ Connecting to the board…")
                state, started = {"connecting": True, "total": int(bundle.get("size") or 0) or None}, time.monotonic()
                code = self._run_web_bundle_esptool(command, environment, state)
                if code == 0:
                    self._web_bundle_written(bundle, seconds=time.monotonic() - started,
                                             verified=bool(state.get("verified")))
                    return True
                stopped = getattr(self, "_stop_requested", False) is True
                self._littlefs_failure(state, last=stopped or attempt == self.WEB_BUNDLE_TRIES)
                if stopped:
                    break
        finally:
            if resume_monitor:
                try:
                    self._start_serial_monitor()
                except Exception:
                    pass
        self._web_bundle_not_uploaded((f" after {attempt} tries" if attempt > 1 else "") + f" ({code})")
        return False

    def _secret_key_values(self) -> dict:
        """The Secret Keys this sketch's root sources name (SecretKeyError when one is unreadable)."""
        from main.core.secret_keys import build_values
        skipped = []
        sources = [path for path in get_sketch_files_fast(self.sketch_dir_path) if not is_app_instruction_note(path)]
        values = build_values(self.sketch_dir_path, sources, skipped)
        # The sketch's own variable wins over a Secret Key of the same name: say so once per change, names only.
        notice = (str(self.sketch_dir_path), tuple(skipped))
        if skipped and notice != getattr(self, "_secret_skip_notice", None):
            names = ", ".join(skipped)
            self.emit("notification", {
                "title": "Sketch values used instead of Secret Keys",
                "message": (f"The sketch declares {names} itself, so its own "
                            f"{'value is' if len(skipped) == 1 else 'values are'} built in and the Secret "
                            f"{'Key is' if len(skipped) == 1 else 'Keys are'} left out."),
                "type": "info",
            })
        self._secret_skip_notice = notice
        return values

    @staticmethod
    def _stage_generated_source_text(destination: Path, content: str) -> bool:
        """Write changed Arduino/reset inputs without hiding coarse-clock edits."""
        previous_mtime_ns = None
        try:
            previous_mtime_ns = destination.stat().st_mtime_ns
            if destination.read_bytes() == content.encode("utf-8"):
                return False
        except FileNotFoundError:
            pass
        write_generated_text(destination, content)
        written = destination.stat()
        if previous_mtime_ns is not None and written.st_mtime_ns == previous_mtime_ns:
            os.utime(destination, ns=(written.st_atime_ns, previous_mtime_ns + 2_000_000_000))
            if destination.stat().st_mtime_ns == previous_mtime_ns:
                raise OSError("The build drive could not mark the generated source change.")
        return True

    @staticmethod
    def _stage_root_source_file(source: Path, destination: Path) -> bool:
        """Keep unchanged objects without treating coarse timestamps as proof.

        Compare bounded sequential chunks, avoiding both rewrite wear and a
        whole-file pair in RAM. A genuinely changed staging file retains its
        new write time, so even timestamp-based compiler deciders see it.
        """
        same = False
        previous_mtime_ns = None
        try:
            previous = destination.stat()
            previous_mtime_ns = previous.st_mtime_ns
            if source.stat().st_size == previous.st_size:
                with source.open("rb") as incoming, destination.open("rb") as staged:
                    same = True
                    while True:
                        chunk = incoming.read(131072)
                        if chunk != staged.read(131072):
                            same = False
                            break
                        if not chunk:
                            break
        except OSError:
            pass
        if same:
            return False
        ensure_file_writable(destination)
        shutil.copyfile(source, destination)
        if previous_mtime_ns is not None:
            written = destination.stat()
            if written.st_mtime_ns == previous_mtime_ns:
                # FAT's two-second clock can give a changed same-size file its
                # former write time. Advance only the changed staged copy, not
                # user sources or unchanged objects; fail rather than compile
                # stale bytes if the device cannot represent a new timestamp.
                os.utime(destination, ns=(written.st_atime_ns, previous_mtime_ns + 2_000_000_000))
                if destination.stat().st_mtime_ns == previous_mtime_ns:
                    raise OSError("The build drive could not mark the staged source change.")
        return True

    def _detect_sketch_baud_rate(self) -> Optional[str]:
        """Return the Serial Monitor rate from the sketch's Serial.begin(...), or None.

        The monitor shows ``Serial``; Serial1/Serial2 usually drive other devices
        (GPS, modems) at their own rates, so ``Serial.begin`` wins over them.
        Integer suffixes (115200UL) and named constants in any root source count.
        """
        if not self.sketch_dir_path or not self.sketch_dir_path.is_dir():
            return None
        valid_baud_rates = {b for b in VALID_BAUD_RATES if b <= MAX_BAUD_RATE}
        try:
            curr_hash = self._hash_sources()
            hit, cached_baud = _sketch_ram_cache.get_baud_rate(self.sketch_dir_path, curr_hash)
            if hit:
                return cached_baud

            sources = []
            for file_path in get_sketch_files_fast(self.sketch_dir_path):
                content = _sketch_ram_cache.get_content(file_path, refresh=True)
                if content is not None:
                    sources.append(re.sub(r"//[^\n]*|/\*.*?\*/", "", content, flags=re.DOTALL))

            literal = r"([0-9]+)[uUlL]*"
            macros: dict[str, int] = {}
            for content_clean in sources:
                for name, value in re.findall(rf"#define\s+([A-Za-z_][A-Za-z0-9_]*)\s+\(?\s*{literal}\s*\)?\s*$",
                                              content_clean, flags=re.MULTILINE):
                    macros[name] = int(value)
                for name, value in re.findall(
                        rf"\b(?:static\s+)?(?:constexpr\s+|const\s+)?(?:unsigned\s+)?"
                        rf"(?:long\s+long|long|int|uint32_t|int32_t|uint64_t|size_t|auto)\s+"
                        rf"([A-Za-z_][A-Za-z0-9_]*)\s*(?:=|\{{)\s*{literal}\s*\}}?\s*;", content_clean):
                    macros[name] = int(value)

            found: dict[int, int] = {}
            for content_clean in sources:
                for match in re.finditer(r"\b(Serial[0-9A-Za-z_]*|USBSerial)\s*\.\s*begin\s*\(\s*([A-Za-z0-9_]+)",
                                         content_clean):
                    name, raw_val = match.group(1), match.group(2)
                    number = re.fullmatch(literal, raw_val)
                    candidate = int(number.group(1)) if number else macros.get(raw_val)
                    if candidate in valid_baud_rates:
                        priority = 0 if name in ("Serial", "SerialUSB", "USBSerial") else 1
                        found.setdefault(priority, candidate)
            result = str(found[min(found)]) if found else None
            _sketch_ram_cache.set_baud_rate(self.sketch_dir_path, curr_hash, result)
            return result
        except Exception:
            pass
        return None

    def apply_board_monitor_baud(self, default_baud: int) -> None:
        """Board changes set the monitor to the sketch's rate, else the board default.

        Fingerprinting the sketch stays off Qt; the board default alone used to
        overwrite the detected Serial.begin() rate, depending on thread timing.
        """
        try:
            default_baud = int(default_baud)
        except (TypeError, ValueError):
            return
        token = getattr(self, "_monitor_default_token", 0) + 1
        self._monitor_default_token = token
        board, project = self.current_board, getattr(self, "sketch_dir_path", None)

        def _apply():
            try:
                detected = self._detect_sketch_baud_rate()
            except Exception:
                detected = None
            if (token != getattr(self, "_monitor_default_token", 0) or self.current_board != board
                    or getattr(self, "sketch_dir_path", None) != project):
                return
            self.set_baud_rate(int(detected) if detected else default_baud, allow_reset=False)

        threading.Thread(target=_apply, name="MCU_MonitorBaud", daemon=True).start()

    def _scan_includes_for_libs(self) -> list[str]:
        """Scan sketch files for external #include directives to populate lib_deps."""
        if not self.sketch_dir_path or not self.sketch_dir_path.is_dir():
            return []
        detected_headers: set[str] = set()
        try:
            files = get_sketch_files_fast(self.sketch_dir_path)
            for f in files:
                for hdr in _sketch_ram_cache.get_includes(f, refresh=True):
                    detected_headers.add(hdr)
        except Exception:
            pass
        core_headers = {
            "Arduino.h", "stdint.h", "stdlib.h", "stdio.h", "string.h", "math.h",
            "avr/io.h", "avr/pgmspace.h", "avr/interrupt.h", "WiFi.h", "SPI.h", "Wire.h",
            "EEPROM.h", "FS.h", "SPIFFS.h", "SD.h", "Update.h", "esp_system.h"
        }
        return sorted([h for h in detected_headers if h not in core_headers])

    def _print_info_box(self, title: str, fields: list[tuple[str, str]], tag: str = "purple_header") -> None:
        """Render a boxed information panel into the build console using double-line border."""
        if not fields:
            return
        label_width = max(len(label) for label, _ in fields)
        label_col_width = label_width + 3  # "label" + " : "

        available_cols = 75
        max_inner_width = max(available_cols - 4, label_col_width + 10, len(title))
        value_max_width = max(max_inner_width - label_col_width, 10)

        rows = []
        for label, value in fields:
            chunks = textwrap.wrap(str(value), value_max_width) or [""]
            for i, chunk in enumerate(chunks):
                label_field = f"{label:<{label_width}} : " if i == 0 else " " * label_col_width
                rows.append((label_field, chunk))

        inner_width = max(len(title), max(len(lf) + len(v) for lf, v in rows))

        top       = "╔" + "═" * (inner_width + 2) + "╗"
        title_row = "║ " + title.center(inner_width) + " ║"
        sep       = "╠" + "═" * (inner_width + 2) + "╣"
        bottom    = "╚" + "═" * (inner_width + 2) + "╝"

        self.emit("console:log", {"text": "", "newline": True})
        self.emit("console:log", {"text": top, "tag": tag, "newline": True})
        self.emit("console:log", {"text": title_row, "tag": tag, "newline": True})
        self.emit("console:log", {"text": sep, "tag": tag, "newline": True})
        for label_field, value_chunk in rows:
            value_field = value_chunk.ljust(inner_width - len(label_field))
            line_str = f"║ {label_field}{value_field} ║"
            self.emit("console:log", {"text": line_str, "tag": tag, "newline": True})
        self.emit("console:log", {"text": bottom, "tag": tag, "newline": True})
        self.emit("console:log", {"text": "", "newline": True})

    def _print_chip_info_box(self, chip_model: str, fields: list[tuple[str, str]]) -> None:
        """Render what the connected chip reported: the Actual Board table on every OS."""
        self._print_info_box("Actual Board", fields)

    def _upload_status_key(self, kind: str) -> str:
        """Keep mutable connection rows scoped to the current operation."""
        return f"{getattr(self, '_op_session_id', 0)}:upload-{kind}"

    def _append_upload_boot_hint(self, text: str, tag: str = "info") -> None:
        self.emit("console:log", {
            "text": text, "tag": tag, "newline": True,
            "progress_key": self._upload_status_key("boot-hint"),
        })

    @staticmethod
    def _esptool_chip_mismatch(output: str) -> tuple[str, str] | None:
        match = re.search(
            r"\bchip is\s+(ESP[0-9A-Z-]+)\s*,?\s+not\s+(ESP[0-9A-Z-]+)\b",
            output, re.IGNORECASE,
        )
        return (match.group(1).upper(), match.group(2).upper()) if match else None

    def _finish_upload_connection_status(self, *, stopped: bool = False,
                                          reason: str = "", hint: str = "") -> None:
        """Retire polling and its BOOT instruction on every terminal exit."""
        if not getattr(self, "_upload_connection_pending", False) and reason != "Board mismatch":
            return
        self._append_connecting_progress(
            0, 0, failed=not stopped, stopped=stopped, failure_reason=reason,
        )
        self._append_upload_boot_hint(hint or (
            "  Upload stopped — you may release the BOOT button."
            if stopped else "  Upload ended — you may release the BOOT button."
        ))

    def _append_connecting_progress(self, current: int, total: int, bar_width: int = 30,
                                    connected: bool = False, failed: bool = False,
                                    stopped: bool = False, failure_reason: str = ""):
        current = max(0, min(total, current))
        if total > 0:
            multiplier = max(1, round(bar_width / total))
            width = total * multiplier
        else:
            width = bar_width
            multiplier = 1
        filled = current * multiplier
        bar = "▰" * filled + "▱" * max(0, width - filled)

        if stopped:
            text = "  ■ Connection stopped"
            tag = "info"
        elif failed:
            text = f"  {failure_reason or 'Connection failed'}"
            tag = "error"
        elif connected:
            text = "  Connected"
            tag = "success"
        else:
            text = f"  Connecting [ {bar} ] | {current}/{total}"
            tag = "magenta"

        self._upload_connection_pending = not (connected or failed or stopped)
        self.emit("console:log", {
            "text": text,
            "tag": tag,
            "progress_key": self._upload_status_key("connection"),
            "newline": True
        })

    @staticmethod
    def _fast_upload_retry_allowed(*, return_code: int | None,
                                   attempt_connected: bool,
                                   write_started: bool,
                                   all_images_verified: bool,
                                   retry_used: bool,
                                   operation: str | None,
                                   stop_requested: bool) -> bool:
        """Only retry a connected esptool attempt before erase/write begins."""
        return bool(
            return_code not in (None, 0)
            and attempt_connected
            and not write_started
            and not all_images_verified
            and operation != "reset"
            and not retry_used
            and not stop_requested
        )

    def _append_upload_progress(self, label: str, stage: int, stage_total: int,
                                percent: float, written: int | None = None,
                                total: int | None = None,
                                force_new: bool = False, note: str = "", key: str = "") -> None:
        """Render responsive, in-place firmware flashing progress (LittleFS rows in their own color)."""
        bar_width = 30
        pct = max(0.0, min(100.0, float(percent)))
        filled = int(pct / 100.0 * bar_width)
        bar = "▰" * filled + "▱" * max(0, bar_width - filled)
        icon = "" if pct >= 100.0 else ""
        stage_str = f"[{stage}/{stage_total}] " if stage_total > 1 else ""
        size_label = ""
        if written is not None and total is not None:
            if total > 1024:
                size_label = f" | {written // 1024}KB/{total // 1024}KB"
            else:
                size_label = f" | {written}/{total}B"

        note_label = f" | {note}" if note else ""
        progress_text = f"  {icon} Flashing {stage_str}{label} [ {bar} ] | {pct:5.1f}%{size_label}{note_label}"
        # One row per image, in flash order; only that image's updates replace it.
        self.emit("console:log", {
            "text": progress_text,
            "tag": "littlefs" if label == "LittleFS" else "success" if pct >= 100.0 else "info",
            "progress_key": f"{getattr(self, '_op_session_id', 0)}:{key or f'upload-flash-{stage}'}",
            "newline": True,
        })
        self.emit("console:progress", {"action": "Uploading"})

    def _new_upload_progress_state(self, fast_bins: dict | None = None) -> dict:
        """Create image-tracking state shared by both ESP upload paths."""
        board_info = dict(self._resolve_board_info(self.current_board or ""))
        platform = (fast_bins or {}).get("platform") or str(board_info.get("platform", "")).lower()
        definitions = (
            [("firmware", "Firmware")]
            if platform == "espressif8266"
            else [
                ("bootloader", "Bootloader"),
                ("partitions", "Partitions"),
                ("boot_app0", "Boot App"),
                ("firmware", "Firmware"),
            ]
        )
        if (fast_bins or {}).get("web_bundle"):
            definitions = [*definitions, ("web_bundle", "LittleFS")]
        stages = []
        for key, label in definitions:
            if key == "firmware" and (fast_bins or {}).get("recovery_only"):
                continue
            path_value = (fast_bins or {}).get(key)
            if key == "web_bundle":
                path_value = path_value["image"]
            path_obj = Path(path_value) if path_value else None
            stages.append({
                "key": key,
                "label": label,
                "path": path_obj,
                "basename": path_obj.name.lower() if path_obj else "",
            })
        return {
            "stages": stages,
            "active_index": 0,
            "started": False,
            "last_percent": None,
            "compressed_total": None,
            # The first progress row of each region carries its start address.
            "expect_region_start": True,
            "web_bundle_offset": ((fast_bins or {}).get("web_bundle") or {}).get("offset"),
        }

    @staticmethod
    def _select_upload_stage_for_source(state: dict, source: str) -> None:
        """Select an image once from its path or filename."""
        source_name = Path(str(source).replace("\\", "/")).name.lower()
        aliases = {
            "bootloader.bin": "bootloader",
            "partitions.bin": "partitions",
            "boot_app0.bin": "boot_app0",
            "firmware.bin": "firmware",
        }
        wanted_key = aliases.get(source_name)
        for idx, stage in enumerate(state.get("stages") or []):
            if (stage.get("basename") and stage["basename"] == source_name
                    or wanted_key and stage.get("key") == wanted_key):
                if state.get("active_index") != idx:
                    state["active_index"] = idx
                    state["last_percent"] = None
                    state["compressed_total"] = None
                    state["started"] = False
                return

    @staticmethod
    def _select_upload_stage_for_address(state: dict, address: str | int) -> None:
        """Map a flash memory address to an upload stage key using ESP flash memory layout."""
        try:
            int_addr = int(str(address), 16) if isinstance(address, str) else int(address)
        except Exception:
            return

        stages = state.get("stages") or []
        if len(stages) <= 1:
            return

        if int_addr < 0x8000:
            wanted_key = "bootloader"
        elif int_addr < 0x9000:
            wanted_key = "partitions"
        elif int_addr < 0x10000:
            wanted_key = "boot_app0"
        elif state.get("web_bundle_offset") is not None and int_addr >= state["web_bundle_offset"]:
            wanted_key = "web_bundle"
        else:
            wanted_key = "firmware"

        for idx, stage in enumerate(state.get("stages") or []):
            if stage.get("key") == wanted_key:
                if state.get("active_index") != idx:
                    state["active_index"] = idx
                    state["last_percent"] = None
                    state["compressed_total"] = None
                    state["started"] = False
                return

    def _consume_esptool_upload_progress(self, state: dict, line: str,
                                         before_progress=None,
                                         phase_callback=None) -> bool:
        """Consume/suppress one raw esptool image or progress line.
        Returns True when the caller should not display the raw line.
        """
        image_start = _parse_esptool_image_start(line)
        if image_start:
            self._select_upload_stage_for_source(state, image_start["source"])
            if image_start.get("address"):
                self._select_upload_stage_for_address(state, image_start["address"])
            state["stage_locked"] = True
            if callable(phase_callback):
                phase_callback("Writing")
            return True

        compressed = _parse_esptool_compressed(line)
        if compressed:
            state["compressed_total"] = compressed["compressed"]
            state["expect_region_start"] = True
            if callable(phase_callback):
                phase_callback("Writing")
            return True

        progress = _parse_esptool_write_progress(line)
        if progress:
            # esptool reports a running write pointer (address + bytes written).
            # Its first row for a region is that region's start address, which
            # selects the stage; later rows can reach the next region's
            # boundary (0xe000 + 0x2000 = 0x10000) and must never move it.
            region_start = state.pop("expect_region_start", False)
            if not state.get("stage_locked") and progress.get("address"):
                if region_start or progress.get("version") != 5:
                    self._select_upload_stage_for_address(state, progress["address"])
            if callable(before_progress):
                before_progress()
            if callable(phase_callback):
                phase_callback("Writing")
            stages = state.get("stages") or [{"label": "Firmware"}]
            idx = max(0, min(int(state.get("active_index", 0)), len(stages) - 1))
            stage = stages[idx]
            row = {"label": stage.get("label") or "Firmware", "stage": idx + 1,
                   "stage_total": len(stages), "percent": progress["percent"],
                   "written": progress.get("written"), "total": progress.get("total")}
            self._append_upload_progress(**row, force_new=not bool(state.get("started")))
            state["last_row"] = row
            state["started"] = True
            state["last_percent"] = progress["percent"]
            return True

        wrote = _parse_esptool_wrote(line)
        if wrote:
            if wrote.get("address"):
                self._select_upload_stage_for_address(state, wrote["address"])
            state["stage_locked"] = False
            state["expect_region_start"] = True
            if callable(before_progress):
                before_progress()
            if callable(phase_callback):
                phase_callback("Writing")
            stages = state.get("stages") or []
            if stages:
                idx = max(0, min(int(state.get("active_index", 0)), len(stages) - 1))
                stage = stages[idx]
                file_bytes = wrote.get("compressed") or wrote.get("raw")
                row = {"label": stage.get("label") or "Firmware", "stage": idx + 1,
                       "stage_total": len(stages), "percent": 100.0,
                       "written": file_bytes, "total": file_bytes}
                self._append_upload_progress(**row, force_new=not bool(state.get("started")))
                state["last_row"] = row
                state["started"] = True
            return True

        # Verification is the image's own row status, not a line of its own.
        note = {"verifying written data...": "verifying", "hash of data verified.": "verified"}.get(
            _strip_terminal_escapes(line).lower())
        if note:
            if callable(phase_callback):
                phase_callback("Verifying")
            if state.get("last_row"):
                self._append_upload_progress(**state["last_row"], note=note)
            return True

        return False

    def _is_port_present(self, port: str | None = None) -> bool:
        """Check if the given COM port is currently enumerated by the operating system."""
        target = str(port or getattr(self, "current_port", "") or "").strip()
        if is_network_port(target):
            return target in self._network_ports
        target = target.upper()
        if not target:
            return False
        match = re.match(r"(COM\d+|/dev/\S+)", target)
        dev_target = match.group(1) if match else target
        try:
            for candidate in serial.tools.list_ports.comports():
                c_dev = str(candidate.device or "").strip().upper()
                if c_dev == target or c_dev == dev_target:
                    return True
            return False
        except Exception:
            return True

    def _is_native_usb_port(self, port: str | None = None) -> bool:
        """Detect if the specified or current port uses a native USB-CDC / OTG connection.
        Genuine Espressif native USB controllers use VID 0x303A. External USB-to-UART bridge
        chips (CH34x, CP210x, FTDI) use standard DTR/RTS auto-reset circuits and must NEVER
        be configured with 'usb-reset'.
        """
        target_str = str(port or getattr(self, "current_port", "") or "").strip().upper()
        if not target_str:
            return False
        match = re.match(r"(COM\d+|/dev/\S+)", target_str)
        target_dev = match.group(1) if match else target_str

        try:
            for p in serial.tools.list_ports.comports():
                dev_str = str(p.device or "").strip().upper()
                if dev_str == target_dev or dev_str == target_str:
                    # 1. Espressif native USB silicon always uses VID 0x303A (12346 decimal)
                    # (e.g. ESP32-S3 USB Serial/JTAG PID 0x1001, USB OTG PID 0x1002, ESP32-S2 PID 0x0002)
                    vid = getattr(p, "vid", None)
                    desc = (str(getattr(p, "description", "") or "") + " " + str(getattr(p, "hwid", "") or "")).lower()
                    if vid == 0x303A or "vid_303a" in desc or "vid:303a" in desc or "vid:pid=303a" in desc:
                        return True

                    # 2. Known external USB-to-UART bridge manufacturers:
                    # 0x1A86: WCH (CH340, CH341, CH342, CH343, CH9102)
                    # 0x10C4: Silicon Labs (CP2101..CP2108)
                    # 0x0403: FTDI
                    # 0x067B: Prolific (PL2303)
                    # 0x2341, 0x2A03: Arduino / Atmel
                    if vid in (0x1A86, 0x10C4, 0x0403, 0x067B, 0x2341, 0x2A03):
                        return False

                    uart_keywords = ("ch340", "ch341", "ch342", "ch343", "ch910", "cp210", "silicon labs", "ftdi", "wch", "prolific", "pl2303", "uart")
                    if any(k in desc for k in uart_keywords):
                        return False

                    native_keywords = ("esp32-s3", "esp32s3", "esp32-s2", "jtag", "usb bridge", "otg", "native", "cdc", "usb debug")
                    if any(k in desc for k in native_keywords):
                        return True
                    return False
        except Exception:
            pass

        return False

    def _wait_for_port_reconnect(self, port: str, timeout: float = 10.0) -> bool:
        """Wait up to timeout seconds for a disconnected COM port to reappear."""
        self.emit("console:log", {"text": "", "newline": True})
        self.emit("console:log", {"text": "  MCU disconnected — COM port is no longer available.", "tag": "warning", "newline": True})
        self.emit("console:log", {"text": f"  Waiting {int(timeout)} seconds for MCU reconnection… Press ■ STOP to cancel.", "tag": "info", "newline": True})
        poll_interval = 0.5
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if getattr(self, "_stop_requested", False):
                break
            time.sleep(poll_interval)
            if self._is_port_present(port):
                self.emit("console:log", {"text": f"  MCU reconnected on {port} — resuming upload.", "tag": "success", "newline": True})
                return True
        return False


    def _record_fast_upload_diagnostic(self, port: str, command: list[str] | None = None,
                                       return_code: int | None = None, output_lines: list[str] | None = None,
                                       error: str = "") -> None:
        """Persist fast-path diagnostic logs."""
        try:
            log_dir = SCRIPT_DIR / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / "fast_upload_fallback.log"
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(f"[{timestamp}] port={port} return_code={return_code}\n")
                if command:
                    handle.write("command=" + subprocess.list2cmdline([str(x) for x in command]) + "\n")
                if error:
                    handle.write(f"error={error}\n")
                for line in output_lines or []:
                    handle.write(str(line).rstrip() + "\n")
                handle.write("\n")
        except Exception:
            pass

    def _append_fast_upload_metadata(self, fast_bins: dict) -> None:
        """Emit compact upload metadata banner for direct fast upload."""
        try:
            lines = self._fast_upload_metadata_lines(fast_bins)
            for text, tag in lines:
                self.emit("console:log", {"text": text, "tag": tag or "dim", "newline": True})
        except Exception:
            self.emit("console:log", {"text": "  Configuring upload protocol...", "tag": "dim", "newline": True})
            self.emit("console:log", {"text": "  AVAILABLE: esptool", "tag": "dim", "newline": True})
            self.emit("console:log", {"text": "  CURRENT: upload_protocol = esptool", "tag": "dim", "newline": True})

    def _locate_soft_reset_fast_binaries(self, project_dir: Path, board_name: str,
                                         p_platform: str, env_name: str = "mcu_env",
                                         upload_speed: str = "460800",
                                         build_dir: Path | None = None,
                                         skip_mtime_check: bool = False) -> dict | None:
        """Check whether a previously compiled build is still usable for direct esptool flash,
        skipping 'pio run' dependency scans entirely. Returns None if any required binary
        is missing or if sketch source files have been modified since compilation.
        """
        if build_dir is not None:
            build_dir = Path(build_dir)
        elif project_dir == getattr(self, "sketch_dir_path", None):
            cached_fw = self._find_cached_firmware_binary(board_name)
            if cached_fw and cached_fw.is_file():
                build_dir = cached_fw.parent
            else:
                return None
        else:
            build_dir = Path(project_dir) / ".pio" / "build" / env_name

        firmware_bin = build_dir / "firmware.bin"
        if not firmware_bin.exists() or firmware_bin.stat().st_size < 1024:
            return None

        # Check sketch source modification times against binary timestamp.
        # Skipped when we know a fresh compile just completed (skip_mtime_check=True),
        # or when source hash matches the cached compiled hash.
        if not skip_mtime_check:
            cached_hash = getattr(self, "_last_source_hash", "")
            curr_hash = ""
            if cached_hash:
                try:
                    curr_hash = self._hash_sources(board_name)
                except Exception:
                    curr_hash = ""
            if not (cached_hash and curr_hash == cached_hash):
                try:
                    bin_mtime = firmware_bin.stat().st_mtime
                    source_candidates = (
                        list(project_dir.glob("src/**/*")) +
                        list(project_dir.glob("*.cpp")) +
                        list(project_dir.glob("*.ino")) +
                        list(project_dir.glob("*.h")) +
                        list(project_dir.glob("*.hpp"))
                    )
                    for sc in source_candidates:
                        if sc.is_file() and sc.stat().st_mtime > bin_mtime:
                            return None  # source was modified after compilation -> recompile needed
                except Exception:
                    pass

        if p_platform == "espressif8266":
            # ESP8266 Arduino core produces a single merged image flashed at 0x0
            return {
                "platform": p_platform,
                "firmware": firmware_bin,
                "bootloader": None,
                "partitions": None,
                "boot_app0": None,
                "bootloader_addr": "0x0",
                "upload_speed": upload_speed,
            }

        if p_platform != "espressif32":
            return None

        bootloader_bin = build_dir / "bootloader.bin"
        partitions_bin = build_dir / "partitions.bin"
        if not (bootloader_bin.exists() and partitions_bin.exists()):
            if project_dir == getattr(self, "sketch_dir_path", None):
                return None
            alt_root = Path(project_dir) / ".pio" / "build" / env_name
            if not bootloader_bin.exists() and (alt_root / "bootloader.bin").exists():
                bootloader_bin = alt_root / "bootloader.bin"
            if not partitions_bin.exists() and (alt_root / "partitions.bin").exists():
                partitions_bin = alt_root / "partitions.bin"
            if not (bootloader_bin.exists() and partitions_bin.exists()):
                return None

        boot_app0_bin = self._locate_esp32_boot_app0()
        if boot_app0_bin is None:
            return None

        _chip_name, bootloader_addr = self._esptool_target(
            board_name, self._resolve_board_info(board_name)
        )

        return {
            "platform": p_platform,
            "firmware": firmware_bin,
            "bootloader": bootloader_bin,
            "partitions": partitions_bin,
            "boot_app0": boot_app0_bin,
            "bootloader_addr": bootloader_addr,
            "upload_speed": upload_speed,
        }

    def _soft_reset_esptool_write(self, fast_bins: dict, port: str,
                                  phase_callback=None,
                                  start_attempt: int = 1) -> tuple[bool, str, int]:
        """Write compiled binaries directly to flash with esptool, skipping PlatformIO scan overhead.
        Each retry executes a fresh esptool process with --connect-attempts 1, providing a real
        DTR/RTS reset pulse for physical BOOT button boards. Returns (ok, err_msg, attempts_used).
        """
        esptool_cmd_base = self._get_esptool_cmd()
        recovery_only = bool(fast_bins.get("recovery_only"))
        board_name = fast_bins.get("board_name") or self.current_board or ""
        board_info = dict(fast_bins.get("board_info") or self._resolve_board_info(board_name) or {})
        self._check_write_connection(port, board_info)
        chip_name, _bootloader_address = self._esptool_target(
            board_name, board_info
        )

        write_cmd = list(esptool_cmd_base)
        if chip_name:
            write_cmd += ["--chip", chip_name]
        write_cmd += [
            "--port", port,
            "--baud", str(fast_bins.get("upload_speed") or "460800"),
            "--before", str(fast_bins.get("before") or "default-reset"),
            "--after", "no-reset",
            "--connect-attempts", "1",
            "write-flash",
        ]
        from main.core.android_export import fast_flash_arguments
        write_cmd += fast_flash_arguments(fast_bins)
        bundle = fast_bins.get("web_bundle")
        if bundle and not recovery_only:
            write_cmd += [f"0x{bundle['offset']:X}", str(bundle["image"])]
        launch_env = os.environ.copy()
        reset_mode = str(fast_bins.get("before") or "default-reset")
        if self._is_native_usb_port(port):
            reset_mode = "usb-reset"
        config_path = self._write_esptool_connect_config(
            self._effective_cache_root(self.sketch_dir_path), 1, reset_mode
        )
        if config_path:
            launch_env["ESPTOOL_CFGFILE"] = config_path
        # Keep the outer budget authoritative; inherited options must not turn
        # each of its ten pre-write attempts into another ten attempts.
        launch_env["ESPTOOL_CONNECT_ATTEMPTS"] = "1"
        launch_env["PYTHONUNBUFFERED"] = "1"

        _WATCHDOG_SECS = 90
        _MAX_CONNECT_RETRIES = 10
        _connect_retry_count = max(0, start_attempt - 1)
        _CONNECT_FAIL_SIGNATURES = (
            "wrong boot mode", "failed to connect",
            "no serial data received", "timed out waiting for packet",
            "device not found", "permissionerror", "access is denied",
            "port is busy", "could not open port", "permission denied",
            "connection timed out", "timed out after", "not responding",
            "no more data to read from the serial port",
            "a device attached to the system is not functioning",
            "write timeout", "serial exception", "serialexception",
            "cannot configure port", "clearcommerror", "setcommstate",
            "getcommstate", "serial timeout",
        )

        chip_info: dict[str, str] = {}
        chip_info_shown = False
        fast_metadata_shown = False
        connected_bar_flipped = False
        upload_started = time.perf_counter()
        self._last_fast_upload_failure_kind = ""
        self._last_fast_upload_write_started = False
        connection_poll_count = [max(1, min(_MAX_CONNECT_RETRIES, start_attempt))]
        flash_retry_used = False

        def _fail_fast_attempt(error: str, attempts: int) -> tuple[bool, str, int]:
            mismatch = self._esptool_chip_mismatch(error)
            self._finish_upload_connection_status(
                stopped=bool(getattr(self, "_stop_requested", False)),
                reason="Board mismatch" if mismatch else "",
                hint=(
                    f"  Detected {mismatch[0]}; selected target is {mismatch[1]}. "
                    "Select the matching board in Controls, then upload again."
                    if mismatch else ""
                ),
            )
            return False, error, attempts

        def _set_fast_phase(name: str):
            if callable(phase_callback):
                try:
                    phase_callback(name)
                except Exception:
                    pass

        def _show_fast_chip_info(force: bool = False):
            nonlocal chip_info_shown
            if chip_info_shown:
                return
            model = chip_info.get("Chip Model")
            if not model and not force:
                return
            model = model or board_name
            fields = dict(chip_info)
            if fields.get("Features"):
                try:
                    fields["Features"] = _enrich_chip_features(model, fields["Features"])
                except Exception:
                    pass
            if "Flash Size" not in fields:
                try:
                    configured_flash, _ = normalized_board_memory_options(board_info)
                    if configured_flash:
                        fields["Flash Size"] = f"{configured_flash} (configured, not auto-detected)"
                except Exception:
                    pass
            self._print_chip_info_box(model, list(fields.items()))
            chip_info_shown = True

        def _show_fast_context(force: bool = False):
            nonlocal fast_metadata_shown
            if fast_metadata_shown:
                return
            _show_fast_chip_info(force=force)
            if chip_info_shown:
                self._append_fast_upload_metadata(fast_bins)
                fast_metadata_shown = True

        def _flip_fast_connected_bar():
            nonlocal connected_bar_flipped
            if connected_bar_flipped:
                return
            connected_bar_flipped = True
            # Hard Reset's recovery write follows its erase, which already reached the chip: it only
            # reports a connection when esptool had to look for the bootloader again.
            if recovery_only and not getattr(self, "_upload_connection_pending", False):
                return
            self._append_connecting_progress(
                connection_poll_count[0], _MAX_CONNECT_RETRIES, connected=True
            )
            self._append_upload_boot_hint(
                ("  Bootloader synced — you may release the BOOT button now."
                 if connection_poll_count[0] > 1 else "  Bootloader synced."),
                "success",
            )

        def _before_fast_progress():
            _flip_fast_connected_bar()
            _show_fast_context(force=True)

        def _terminate_attempt(proc):
            if not proc or proc.poll() is not None:
                return
            try:
                if sys.platform == "win32":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                else:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        def _handle_fast_line(raw_line: str):
            nonlocal attempt_connected, verified_images, write_started
            stripped = raw_line.rstrip()
            if not stripped:
                return
            output_lines.append(stripped)
            if len(output_lines) > 256:
                del output_lines[0]
            low = stripped.lower()

            match = re.search(r"chip (?:is|type)\s*:?\s+(.+)$", stripped, re.IGNORECASE)
            if match:
                chip_info["Chip Model"] = match.group(1).strip()
            match = re.search(r"features\s*:\s*(.+)$", stripped, re.IGNORECASE)
            if match:
                chip_info["Features"] = match.group(1).strip()
            match = re.search(r"crystal (?:is|frequency)\s*:?\s+(.+)$", stripped, re.IGNORECASE)
            if match:
                chip_info["Crystal"] = match.group(1).strip()
            match = re.search(r"^\s*mac\s*:\s*(.+)$", stripped, re.IGNORECASE)
            if match:
                chip_info["MAC Address"] = match.group(1).strip()
            match = re.search(r"(?:auto-detected\s+)?flash size\s*:\s*(.+)$", stripped, re.IGNORECASE)
            if match:
                chip_info["Flash Size"] = match.group(1).strip()

            if low.lstrip().startswith("connecting") or (not recovery_only and "connecting" in low):
                _set_fast_phase("Connecting")
                self._append_connecting_progress(
                    connection_poll_count[0], _MAX_CONNECT_RETRIES
                )
            if "connected to" in low or "uploading stub" in low or "stub flasher running" in low:
                attempt_connected = True
                _set_fast_phase("Connecting")
                _flip_fast_connected_bar()
            if "will be erased" in low or "erasing" in low:
                attempt_connected = True
                write_started = True
                _set_fast_phase("Erasing")

            wrote_event = _parse_esptool_wrote(stripped)
            if wrote_event:
                if wrote_event.get("address"):
                    self._select_upload_stage_for_address(upload_progress_state, wrote_event["address"])
                stages = upload_progress_state.get("stages") or []
                idx = max(0, min(
                    int(upload_progress_state.get("active_index", 0)),
                    max(0, len(stages) - 1),
                ))
                if stages:
                    completed_images.add(str(stages[idx].get("key") or idx))
                attempt_connected = True
                write_started = True

            if "hash of data verified" in low:
                verified_images += 1
                attempt_connected = True

            if self._consume_esptool_upload_progress(
                    upload_progress_state, stripped,
                    before_progress=_before_fast_progress,
                    phase_callback=_set_fast_phase):
                if upload_progress_state.get("stage_locked") or upload_progress_state.get("started"):
                    write_started = True
                return
            if "verifying written data" in low or "hash of data verified" in low:
                _set_fast_phase("Verifying")
            if "hard resetting" in low:
                _set_fast_phase("Resetting")

        if not recovery_only:
            self._append_connecting_progress(start_attempt, _MAX_CONNECT_RETRIES)

        flash_retry_used = False  # True after the first post-connect retry at the chosen baud
        while True:
            if getattr(self, "_stop_requested", False):
                return _fail_fast_attempt("Upload stopped by user", _connect_retry_count)
            output_lines = []
            upload_progress_state = self._new_upload_progress_state(fast_bins)
            attempt_connected = False
            write_started = False
            completed_images: set[str] = set()
            verified_images = 0
            expected_image_count = len(upload_progress_state.get("stages") or [])
            timed_out = False
            verification_complete_seen = False
            proc = None
            reader_thread = None
            connection_guard = None
            discard_output = threading.Event()

            try:
                if _connect_retry_count == max(0, start_attempt - 1):
                    time.sleep(0.75)

                if getattr(self, "_stop_requested", False):
                    return _fail_fast_attempt("Upload stopped by user", _connect_retry_count)
                attempt_cmd = list(write_cmd)

                proc = subprocess.Popen(
                    attempt_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1, encoding="utf-8", errors="replace",
                    env=launch_env, **_HOST_RUNTIME.process_options(priority=True, session=True),
                )
                self._active_process = proc
                from main.core.connection_loss import SerialConnectionGuard
                connection_guard = SerialConnectionGuard(
                    self, proc, port, board_info, expected_handoff=(reset_mode == "usb-reset"))
                _start = time.monotonic()
                output_queue: queue.Queue = queue.Queue(maxsize=128)

                def _publish_fast_output(record, attempt_queue=output_queue,
                                         attempt_discard=discard_output):
                    while not attempt_discard.is_set():
                        try:
                            attempt_queue.put(record, timeout=0.1)
                            return
                        except queue.Full:
                            continue

                def _read_fast_output(attempt_process=proc, publish=_publish_fast_output):
                    try:
                        if attempt_process.stdout is not None:
                            for raw_line in iter(lambda: attempt_process.stdout.readline(8192), ""):
                                # After verification/consumer failure, continue
                                # draining this same child so it can exit; never
                                # feed a later attempt or block on a full queue.
                                publish(raw_line)
                    except Exception as exc:
                        # A broken pipe reader cannot certify that flash was
                        # untouched. Propagate it to the terminal unknown-write
                        # path rather than treating it as ordinary EOF/retry.
                        publish(exc)
                    finally:
                        publish(None)

                reader_thread = threading.Thread(
                    target=_read_fast_output, name="MCU_FastUpload_Reader", daemon=True
                )
                reader_thread.start()
                reader_done = False
                _last_output_time = time.monotonic()
                # Silence watchdog: if esptool is connected but goes quiet mid-write,
                # kill it after this many seconds.  Separate from _WATCHDOG_SECS which
                # only covers the pre-connection phase.
                _SILENCE_WATCHDOG_SECS = 30
                while not reader_done:
                    connection_guard.poll()
                    try:
                        line = output_queue.get(timeout=0.10)
                    except queue.Empty:
                        now = time.monotonic()
                        elapsed = now - _start
                        silent_for = now - _last_output_time
                        # Pre-connection watchdog: no bootloader response within _WATCHDOG_SECS
                        if (elapsed > _WATCHDOG_SECS
                                and not attempt_connected
                                and not completed_images):
                            timed_out = True
                            self.emit("console:log", {
                                "text": f"  Bootloader connection timed out after {_WATCHDOG_SECS}s — retrying.",
                                "tag": "warning",
                                "newline": True,
                            })
                            _terminate_attempt(proc)
                            break
                        # Post-connection silence watchdog: esptool stopped emitting mid-write
                        if (attempt_connected
                                and silent_for > _SILENCE_WATCHDOG_SECS
                                and not completed_images):
                            self.emit("console:log", {
                                "text": f"  Uploader silent for {_SILENCE_WATCHDOG_SECS}s during write — aborting attempt.",
                                "tag": "warning",
                                "newline": True,
                            })
                            timed_out = True
                            _terminate_attempt(proc)
                            break
                        continue

                    _last_output_time = time.monotonic()
                    if line is None:
                        reader_done = True
                        continue
                    if isinstance(line, BaseException):
                        raise line

                    _handle_fast_line(line)
                    if (
                        expected_image_count > 0
                        and len(completed_images) >= expected_image_count
                        and verified_images >= expected_image_count
                    ):
                        verification_complete_seen = True
                        break


                verified_before_wait = (
                    verification_complete_seen
                    or (
                        expected_image_count > 0
                        and len(completed_images) >= expected_image_count
                        and verified_images >= expected_image_count
                    )
                )
                try:
                    proc.wait(timeout=1.5 if verified_before_wait else (3 if timed_out else 10))
                except subprocess.TimeoutExpired:
                    if verified_before_wait:
                        self.emit("console:log", {
                            "text": "  Flash verified; finalizing the uploader process.",
                            "tag": "dim",
                            "newline": True,
                        })
                    else:
                        self.emit("console:log", {
                            "text": "  Process did not exit cleanly — force killing.",
                            "tag": "warning",
                            "newline": True,
                        })
                    _terminate_attempt(proc)
                    try:
                        proc.wait(timeout=3)
                    except Exception:
                        pass

                rc = proc.returncode
                joined = " ".join(l.rstrip().lower() for l in output_lines)
                chip_mismatch = self._esptool_chip_mismatch(joined)
                all_images_written = (
                    expected_image_count > 0
                    and len(completed_images) >= expected_image_count
                )
                all_images_verified = (
                    all_images_written
                    and verified_images >= expected_image_count
                )

                cli_syntax_error = any(
                    err_token in joined for err_token in (
                        "unrecognized arguments", "invalid choice",
                        "usage: esptool", "no such option",
                    )
                )

                is_conn_failure = (
                    rc != 0
                    and not attempt_connected
                    and not write_started
                    and not upload_progress_state.get("started")
                    and not upload_progress_state.get("stage_locked")
                    and not completed_images
                    and not cli_syntax_error
                    and not chip_mismatch
                    and any(signature in joined for signature in _CONNECT_FAIL_SIGNATURES)
                )

                if is_conn_failure:
                    if (_connect_retry_count < _MAX_CONNECT_RETRIES - 1
                            and not getattr(self, "_stop_requested", False)):
                        _connect_retry_count += 1
                        connection_poll_count[0] = _connect_retry_count + 1
                        if not recovery_only:
                            self._append_connecting_progress(
                                connection_poll_count[0], _MAX_CONNECT_RETRIES
                            )
                        port_reenumerating = any(
                            token in joined for token in (
                                "no more data to read from the serial port",
                                "a device attached to the system is not functioning",
                                "could not open port", "port is busy",
                                "cannot configure port", "write timeout",
                                "permissionerror", "serial exception",
                            )
                        )
                        if port_reenumerating and not self._is_port_present(port):
                            if not self._wait_for_port_reconnect(port):
                                error_message = (
                                    f"MCU disconnected during upload ({port} is no longer available)"
                                )
                                self._last_fast_upload_failure_kind = "connection"
                                self._record_fast_upload_diagnostic(
                                    port, attempt_cmd, return_code=rc,
                                    output_lines=output_lines, error=error_message,
                                )
                                return _fail_fast_attempt(error_message, _connect_retry_count + 1)
                        time.sleep(0.75 if port_reenumerating else 0.4)
                        continue
                    connection_poll_count[0] = _MAX_CONNECT_RETRIES

                # Retry a post-connect failure only while esptool has not begun
                # erasing or writing flash. Never replay a hardware write.
                writing_started = (
                    write_started
                    or bool(completed_images)
                    or bool(upload_progress_state.get("started"))
                    or bool(upload_progress_state.get("stage_locked"))
                )
                post_connect_transport_failure = (
                    rc != 0
                    and attempt_connected
                    and not all_images_verified
                )
                self._last_fast_upload_write_started = writing_started
                if (post_connect_transport_failure and not chip_mismatch and self._fast_upload_retry_allowed(
                        return_code=rc,
                        attempt_connected=attempt_connected,
                        write_started=writing_started,
                        all_images_verified=all_images_verified,
                        retry_used=flash_retry_used,
                        operation=getattr(self, "active_operation", None),
                        stop_requested=bool(getattr(self, "_stop_requested", False)),
                )):
                    if not self._is_port_present(port):
                        if not self._wait_for_port_reconnect(port):
                            error_message = (
                                f"MCU disconnected during upload ({port} is no longer available)"
                            )
                            self._last_fast_upload_failure_kind = "flash" if writing_started else "connection"
                            self._record_fast_upload_diagnostic(
                                port, attempt_cmd, return_code=rc,
                                output_lines=output_lines, error=error_message,
                            )
                            return _fail_fast_attempt(error_message, _connect_retry_count + 1)

                    chosen_speed = str(fast_bins.get("upload_speed") or "460800")
                    flash_retry_used = True

                    # If a stage was actively writing when it dropped, mark it as stalled.
                    if writing_started:
                        _stages_list = upload_progress_state.get("stages") or []
                        _n = len(_stages_list)
                        _active_idx = int(upload_progress_state.get("active_index", 0))
                        if 0 <= _active_idx < _n:
                            _rlabel = _stages_list[_active_idx].get("label") or "Firmware"
                            _stage_str = f"[{_active_idx + 1}/{_n}] " if _n > 1 else ""
                            _pct = float(upload_progress_state.get("last_percent") or 0.0)
                            _bar_w = 30
                            _fld = int(_pct / 100.0 * _bar_w)
                            _sbar = "▰" * _fld + "▱" * max(0, _bar_w - _fld)
                            self.emit("console:log", {
                                "text": f"  Flashing {_stage_str}{_rlabel} [ {_sbar} ] | {_pct:5.1f}% (stalled)",
                                "tag": "warning",
                                "replace_pattern": rf"Flashing\s+{re.escape(_stage_str + _rlabel)}\s*\[",
                                "newline": True,
                            })
                        self.emit("console:log", {
                            "text": f"  Serial data stalled at {chosen_speed} baud.",
                            "tag": "warning",
                            "newline": True,
                        })
                    else:
                        self.emit("console:log", {
                            "text": f"  Upload failed at {chosen_speed} baud — device did not respond.",
                            "tag": "warning",
                            "newline": True,
                        })

                    self.emit("console:log", {
                        "text": f"  Retrying at {chosen_speed} baud (your selected upload speed)…",
                        "tag": "info",
                        "newline": True,
                    })
                    self._append_upload_boot_hint(
                        "  Hold the 'BOOT' button now if your board requires manual download mode.",
                    )

                    # Give the bootloader a moment, then retry with a fresh connection budget.
                    _connect_retry_count = 0
                    connection_poll_count[0] = 1
                    connected_bar_flipped = False
                    self._append_connecting_progress(1, _MAX_CONNECT_RETRIES)
                    time.sleep(1.0)
                    continue

                ok = (rc == 0)
                if ok or all_images_verified:
                    self._last_fast_upload_write_started = bool(
                        writing_started or all_images_verified
                    )
                    _flip_fast_connected_bar()
                    _show_fast_context(force=True)
                    _set_fast_phase("Done")
                    self.emit("console:log", {"text": "", "newline": True})
                    if rc != 0:
                        self.emit("console:log", {
                            "text": "  Esptool returned an error after every image was written and hash-verified. Treating upload as successful.",
                            "tag": "warning",
                            "newline": True,
                        })
                        self._record_fast_upload_diagnostic(
                            port, attempt_cmd, return_code=rc,
                            output_lines=output_lines, error="post-flash exit after all images verified",
                        )
                    self.emit("console:log", {
                        "text": "  Flash write and verification completed. Reset will continue through the Serial Monitor.",
                        "tag": "success",
                        "newline": True,
                    })
                    elapsed = max(0.0, time.perf_counter() - upload_started)
                    self.emit("console:log", {
                        "text": f"  {'=' * 25} [SUCCESS] Took {elapsed:.2f} seconds {'=' * 25}",
                        "tag": "success",
                        "newline": True,
                    })
                    self._last_fast_upload_failure_kind = ""
                    return True, "", _connect_retry_count + 1

                if attempt_connected and writing_started and not all_images_verified:
                    self.emit("console:log", {
                        "text": "  Flash erase/write had begun before communication failed. Automatic retry was stopped to avoid replaying flash commands.",
                        "tag": "warning",
                        "newline": True,
                    })
                    self.emit("console:log", {
                        "text": "  The firmware may be incomplete. Keep the board powered, reconnect it if needed, and retry Upload once the serial link is stable.",
                        "tag": "info",
                        "newline": True,
                    })

                detail = ""
                # First pass: find explicit ERROR: / fatal error / Exception lines
                for line in output_lines:
                    s = line.strip()
                    low = s.lower()
                    if low.startswith("error:") or "fatal error" in low or "exception" in low:
                        clean = re.sub(r"^(?:ERROR:\s*)?(?:A fatal error occurred:\s*)?", "", s, flags=re.IGNORECASE).strip()
                        if clean and not clean.lower().startswith("note:"):
                            detail = clean
                            break
                if not detail:
                    # Second pass: reverse search skipping non-informative URLs/headers
                    for line in reversed(output_lines):
                        s = line.strip()
                        low = s.lower()
                        if not s:
                            continue
                        if (low.startswith("hint:")
                                or low.startswith("note:")
                                or "troubleshooting" in low
                                or low.startswith("for troubleshooting steps")
                                or low.startswith("connecting")
                                or low.startswith("serial port")
                                or low.startswith("esptool v")
                                or low.startswith("chip is")
                                or low.startswith("features:")
                                or low.startswith("crystal is")
                                or low.startswith("mac:")
                                or low.startswith("http://")
                                or low.startswith("https://")):
                            continue
                        detail = s
                        break
                if not detail:
                    detail = "esptool exited with a non-zero status"
                detail = detail[:300]
                if timed_out:
                    error_message = f"esptool connection timed out after {_WATCHDOG_SECS}s"
                else:
                    error_message = f"esptool exit code {rc}: {detail}"

                if chip_mismatch:
                    self._last_fast_upload_failure_kind = "target"
                elif is_conn_failure:
                    self._last_fast_upload_failure_kind = "connection"
                elif writing_started or completed_images:
                    self._last_fast_upload_failure_kind = "flash"
                elif attempt_connected and not cli_syntax_error:
                    self._last_fast_upload_failure_kind = "connection"
                else:
                    self._last_fast_upload_failure_kind = "tool"

                self._record_fast_upload_diagnostic(
                    port, attempt_cmd, return_code=rc,
                    output_lines=output_lines, error=error_message,
                )
                return _fail_fast_attempt(error_message, _connect_retry_count + 1)
            except Exception as e:
                # Missing reader telemetry is not evidence of untouched flash:
                # the launched child can already be erasing/writing while we
                # drain it in finally. Treat that state as potentially written.
                launched = proc is not None
                self._last_fast_upload_write_started = bool(write_started or launched)
                self._last_fast_upload_failure_kind = "flash" if launched else "tool"
                error_message = str(e)
                if launched:
                    error_message += "; uploader status was interrupted after launch, so firmware may have changed"
                self._record_fast_upload_diagnostic(
                    port, attempt_cmd, error=error_message,
                )
                return _fail_fast_attempt(error_message, _connect_retry_count + 1)
            finally:
                discard_output.set()
                if proc is not None:
                    # A consumer/worker exception is not proof that a launched
                    # write is safe to kill. Drain and await it before unlocking.
                    if proc.poll() is None:
                        if reader_thread is None or not reader_thread.is_alive():
                            from main.core.process_drain import finish_with_output_drain
                            finish_with_output_drain(proc, connection_guard)
                        elif connection_guard is not None:
                            connection_guard.finish()
                        else:
                            proc.wait()
                    if reader_thread is not None and reader_thread.is_alive():
                        reader_thread.join(timeout=0.5)
                    if proc.stdout is not None:
                        proc.stdout.close()
                    if getattr(self, "_active_process", None) is proc:
                        self._active_process = None
                if connection_guard is not None:
                    connection_guard.close()

    def _validate_entry_points(self) -> tuple[bool, str]:
        """Locate setup()/loop() definitions across root .ino files."""
        if not self.sketch_dir_path:
            return False, ""

        from main.core.sketch_project import asm_main_files, c_main_files
        root_files = sorted(path for path in self.sketch_dir_path.iterdir() if path.suffix.lower() in (".c", ".s"))
        c_mains = c_main_files(self.sketch_dir_path, root_files) + asm_main_files(self.sketch_dir_path, root_files)
        if c_mains:
            # Arduino C and PLC: main replaces setup() and loop().
            return len(c_mains) == 1, "main in " + ", ".join(path.name for path in c_mains)
        ino_files = sorted(list(self.sketch_dir_path.glob("*.ino")))
        if not ino_files:
            return True, ""

        SETUP_RE = re.compile(r'\bvoid\s+setup\s*\(\s*(?:void)?\s*\)\s*\{', re.MULTILINE)
        LOOP_RE = re.compile(r'\bvoid\s+loop\s*\(\s*(?:void)?\s*\)\s*\{', re.MULTILINE)

        setup_owners: list[str] = []
        loop_owners: list[str] = []
        for f in ino_files:
            try:
                content = f.read_text(encoding="utf-8", errors="replace")
                setup_owners.extend([f.name] * len(SETUP_RE.findall(content)))
                loop_owners.extend([f.name] * len(LOOP_RE.findall(content)))
            except Exception:
                pass

        def describe(function: str, owners: list[str]) -> str:
            if not owners:
                return f"{function}() missing"
            counts: dict[str, int] = {}
            for owner in owners:
                counts[owner] = counts.get(owner, 0) + 1
            locations = ", ".join(
                f"{owner} ({count} definitions)" if count > 1 else owner
                for owner, count in counts.items()
            )
            return f"{function}() in {locations}"

        details = f"{describe('setup', setup_owners)}; {describe('loop', loop_owners)}"
        return len(setup_owners) == 1 and len(loop_owners) == 1, details

    def _library_search_directories(self, platformio_core: Path) -> list[Path]:
        """Collections used by both the dependency scan and generated build input."""
        from main.core.board_catalog import _get_download_dir
        return list(dict.fromkeys(path for path in (
            platformio_core / "lib", Path(_get_download_dir()) / "Libs",
            Path.home() / "Documents/Arduino/libraries", _project_root / "Libs",
        ) if path.is_dir()))

    def _report_library_plan(self, plan: dict, bundled, core: str) -> None:
        """Build Console notes for duplicate libraries and libraries turned off in Resources."""
        def log(text, tag="info"):
            self.emit("console:log", {"text": text, "tag": tag, "newline": True})

        for header, used, others in plan["duplicates"]:
            log(f"  Duplicate library: {header} is in {len(others) + 1} folders.", "warning")
            own = bundled is not None and Path(used).parent == Path(bundled)
            log(f"     Using:   {used}" + (f" (built into the {core} core)" if own else ""))
            for other in others:
                log(f"     Skipped: {other}")
            log("     Turn off or delete the copy you do not want in Resources > Installed.", "dim")
        for header in plan["off"]:
            log(f"  {header}: its library is turned off in Resources > Installed, so the build leaves it out.",
                "warning")

    def _generate_platformio_ini(self, cache_root: Path):
        """Generate platformio.ini dynamically for the active board in cache."""
        binfo = self._resolve_board_info(self.current_board)
        from main.core.target_profile import target_problem
        problem = target_problem(binfo)
        if problem:
            raise ValueError(problem)
        platform = binfo["platform"]
        board = binfo["board"]
        framework = binfo["framework"]
        from main.core.target_profile import upload_configuration
        upload_options = upload_configuration(binfo, getattr(self, "upload_speed", "") or str(DEFAULT_UPLOAD_SPEED))

        platformio_core = Path(_get_safe_platformio_core_dir(SCRIPT_DIR))
        from main.core.platformio_board_compat import board_compatibility_options
        compatibility = board_compatibility_options(binfo, platformio_core)
        # Flavour: the sketch's own choices among the board's Arduino IDE options.
        flavour = self._flavour_settings(binfo, compatibility)
        for note in flavour["notes"]:
            self.emit("console:log", {"text": f"  {note}", "tag": "info", "newline": True})
        compatibility = {**compatibility, **flavour["options"]}
        forced = self._write_flavour_header(cache_root, flavour["header"])
        if forced:
            compatibility["build_flags"] = f"{compatibility.get('build_flags', '')} {forced}".strip()
        compatibility_options = "".join(f"{key} = {value}\n" for key, value in compatibility.items())
        extra_dirs = [path.as_posix() for path in self._library_search_directories(platformio_core)]
        lib_extra = f"lib_extra_dirs = {', '.join(extra_dirs)}\n" if extra_dirs else ""

        # One folder serves each included library: the core's own copy first, then the
        # collections in search order; copies turned off in Resources never build.
        from main.core.board_compat import _CORE_PACKAGES, bundled_libraries, plan_libraries
        from main.core.config import get_disabled_libraries
        bundled = bundled_libraries(platform, platformio_core)
        collections = self._library_search_directories(platformio_core)
        disabled = get_disabled_libraries()
        plan = plan_libraries(self._scan_includes_for_libs(), collections, bundled, disabled)
        # What those libraries need (Adafruit SSD1306: Adafruit BusIO) is pinned too, so
        # PlatformIO links the local copy instead of asking its registry.
        from src.modules.library_dependencies import closure
        needed, _missing = closure(plan["deps"], collections, bundled, disabled, platform)
        plan["deps"] = sorted(set(plan["deps"]) | set(needed))
        self._report_library_plan(plan, bundled, _CORE_PACKAGES.get(platform, ("", "board"))[1])
        detected_symlinks = sorted(f"symlink://{folder.as_posix()}" for folder in plan["deps"])
        lib_deps_str = ""
        if detected_symlinks:
            lib_deps_str = "lib_deps =\n" + "\n".join(f"    {s}" for s in detected_symlinks) + "\n"
        if plan["ignore"]:
            lib_deps_str += "lib_ignore =\n" + "".join(f"    {name}\n" for name in plan["ignore"])

        # Secret Keys reach the compiler through a forced include beside platformio.ini, never the sketch.
        from main.core.secret_keys import HEADER, SecretKeyError, write_header
        try:
            secret_mark = write_header(cache_root, self._secret_key_values())
        except SecretKeyError as error:
            raise ValueError(str(error)) from None
        # build_src_flags: a changed key rebuilds the sketch only, never the framework or libraries.
        secret_flags = f"build_src_flags =\n    -include {HEADER}\n    {secret_mark}\n" if secret_mark else ""

        safe_monitor_baud = min(self.current_baud, MAX_BAUD_RATE)
        web_data = self._web_bundle_dir(platform)
        web_lines = ("board_build.filesystem = littlefs\n" if web_data else "")
        ini_content = (
            "; PlatformIO Project Configuration File\n"
            "; Generated automatically by MCU Flasher by Naph\n\n"
            "[platformio]\n"
            "default_envs = mcu_env\n"
            + (f"data_dir = {web_data.as_posix()}\n" if web_data else "")
            + "\n"
            "[env:mcu_env]\n"
            f"platform = {platform}\n"
            f"board = {board}\n"
            f"framework = {framework}\n"
            f"monitor_speed = {safe_monitor_baud}\n"
            f"{upload_options}"
            f"{compatibility_options}"
            f"{lib_extra}"
            f"{lib_deps_str}"
            f"{secret_flags}"
            f"{web_lines}"
        )
        ini_file = cache_root / "platformio.ini"
        old_content = ""
        if ini_file.is_file():
            try:
                old_content = ini_file.read_text(encoding="utf-8", errors="replace")
            except Exception:
                old_content = ""

        # Normalize line endings and whitespace to compare content accurately.
        # Ignore upload_speed and monitor_speed line differences so that changing
        # baud rates or upload speeds in the UI toolbar does NOT touch platformio.ini's
        # mtime and does NOT invalidate PlatformIO/SCons compiled C++ objects.
        def _norm_ini(text: str) -> str:
            lines = []
            for line in text.replace("\r\n", "\n").strip().splitlines():
                stripped = line.strip()
                if stripped.startswith("upload_speed") or stripped.startswith("monitor_speed"):
                    continue
                # Lite and the main window search different library folders for the same sketch.
                # Every library the build uses is pinned in lib_deps, so a different search list
                # alone must not rewrite the file: PlatformIO cleans the build when it changes.
                if stripped.startswith("lib_extra_dirs"):
                    continue
                lines.append(line.rstrip())
            return "\n".join(lines)

        # If platformio.ini already exists and has identical contents, DO NOT rewrite it!
        # Touching platformio.ini updates its modification timestamp (mtime), which causes
        # PlatformIO/SCons to invalidate all pre-compiled library and framework objects
        # (.o and .a files) and forces a full re-compilation of all 40+ dependency files.
        if old_content and _norm_ini(old_content) == _norm_ini(ini_content):
            return

        old_symlinks = set(re.findall(r"symlink://[^\r\n]+", old_content))
        new_symlinks = set(detected_symlinks)
        added_symlinks = new_symlinks - old_symlinks
        from src.modules.library_names import library_label
        if added_symlinks:
            self.emit("console:log", {
                "text": f"  Adding dependencies: {', '.join(sorted(library_label(link) for link in added_symlinks))}",
                "tag": "warning",
                "newline": True
            })
            self.emit("console:log", {
                "text": "  Rebuilding lib_deps in platformio.ini...",
                "tag": "info",
                "newline": True
            })
        elif not old_content and detected_symlinks:
            self.emit("console:log", {
                "text": f"  Adding dependencies: {', '.join(library_label(link) for link in detected_symlinks)}",
                "tag": "warning",
                "newline": True
            })

        write_generated_text(ini_file, ini_content)

        if ("upload_protocol = esptool" in ini_content and "upload_protocol = esptool" not in old_content) or (
            old_content and f"platform = {platform}" not in old_content
        ):
            self.emit("console:log", {
                "text": "  Serial upload protocol updated; PlatformIO will reconcile the selected board incrementally.",
                "tag": "info",
                "newline": True
            })
        self.emit("console:log", {
            "text": "  Updated platformio.ini successfully.",
            "tag": "success",
            "newline": True
        })

    # ──────────────────────────────────────────────────────────
    # JS-RPC: UPLOAD PIPELINE
    # ──────────────────────────────────────────────────────────
    def upload_sketch(self):
        """Compile and upload firmware to the target microcontroller."""
        if self.is_micropython:
            from main.core.micropython_backend import start
            return start(self, "upload")
        if self.is_busy or self.active_operation or self._operation_worker_alive():
            return

        if self._block_if_pending_ai_edits("Upload"):
            return
        if self._block_if_duplicate_main("Upload") or self._block_if_main_needs_avr("Upload"):
            return

        cfg = load_gui_config()
        if getattr(self, "clear_console_on_action", cfg.get("clear_console_on_action", True)):
            self.emit("console:clear", None)
        if getattr(self, "clear_serial_on_action", cfg.get("clear_serial_on_action", True)):
            self.clear_serial_output()

        if not self.current_board:
            self.emit("console:log", {"text": "Upload error: No board selected. Please select a board first.", "tag": "error", "newline": True})
            self.emit("notification", {"title": "Upload Failed", "message": "No board selected.", "type": "warning"})
            return
        from main.core.target_profile import upload_target_ready
        if not upload_target_ready(self._resolve_board_info(), self.current_port):
            self.emit("console:log", {"text": "Upload error: No COM port selected. Please select a port first.", "tag": "error", "newline": True})
            self.emit("notification", {"title": "Upload Failed", "message": "No port selected.", "type": "warning"})
            return

        self.is_busy = True
        self._begin_operation_session()
        self.active_operation = "upload"
        self._current_op_phase = "resolving"
        self.emit("operation:phase", {"phase": "compile", "is_busy": True, "can_stop": False, "op": "upload"})
        self.emit("window:closable", {"closable": True})
        try:
            self._operation_worker = threading.Thread(target=self._upload_requested_entry, args=(cfg,), name="MCU_Upload", daemon=True)
            self._operation_worker.start()
        except Exception as exc:
            self._operation_worker = None
            self.emit("console:log", {"text": f"Upload worker could not start: {exc}",
                                      "tag": "error", "newline": True})
            self._release_requested_operation()

    @guarded_package_operation
    def _upload_requested_worker(self, cfg):
        try:
            if not self._resolve_requested_target("Upload"):
                self._release_requested_operation()
                return
            self._start_resolved_upload(cfg)
        except Exception as exc:
            self.emit("console:log", {"text": f"Upload preparation failed: {exc}", "tag": "error", "newline": True})
            self.emit("notification", {"title": "Upload failed", "message": str(exc), "type": "error"})
            self._release_requested_operation()

    def _start_resolved_upload(self, cfg):
        """Snapshot the verified target and check cached sources on the worker."""
        if self._stop_requested:
            self.emit("console:log", {"text": "Upload cancelled before the build or write started.", "tag": "warning", "newline": True})
            self._release_requested_operation()
            return
        from main.core.target_profile import requires_upload_port
        if not self.current_port and requires_upload_port(self._resolve_board_info()):
            self.emit("console:log", {"text": "Upload cancelled: the selected port disconnected during board resolution.",
                                      "tag": "error", "newline": True})
            self._release_requested_operation()
            return

        selected_board = self.current_board
        selected_board_info = dict(self._resolve_board_info(selected_board) or {})
        self._active_board_name = selected_board
        self._active_board_info = selected_board_info
        from main.core.target_profile import serial_upload_speed
        self._active_upload_speed = serial_upload_speed(
            selected_board_info, str(getattr(self, "upload_speed", None) or cfg.get("upload_speed", DEFAULT_UPLOAD_SPEED)))
        self._active_skip_compile = bool(getattr(self, "skip_compile", False))
        self._active_clear_serial_on_upload = bool(getattr(self, "clear_serial_on_action", cfg.get("clear_serial_on_action", True)))
        self._active_monitor_baud = str(getattr(self, "current_baud", None) or cfg.get("baud_rate", 115200))
        self._active_port_label = str(self.current_port or "")
        self._active_reset_kind = None
        self._mcu_detached_during_compile = None

        if is_network_port(self._active_port_label):
            from main.core.ota_upload import wifi_upload_problem
            if problem := wifi_upload_problem(selected_board_info):
                self.emit("console:log", {"text": f"Upload unavailable: {problem}", "tag": "error", "newline": True})
                self.emit("notification", {"title": "Upload unavailable", "message": problem, "type": "warning"})
                self._release_requested_operation()
                return
        elif selected_board_info.get("backend") == "arduino-cli":
            from main.core.arduino_backend import run_arduino_operation
            return run_arduino_operation(self, upload=True)

        # Fingerprint sources on the worker, after board resolution.
        can_skip = (self._active_skip_compile
                    and self.check_can_skip_compile_for_upload(selected_board))

        self.is_busy = True
        if can_skip:
            self.active_operation = "flash"
            self._current_op_phase = "flashing"
            self.emit("operation:phase", {"phase": "flash", "is_busy": True, "can_stop": False, "op": "upload"})
            self.emit("window:closable", {"closable": False})
        else:
            self.active_operation = "upload"
            self._current_op_phase = "compiling"
            self.emit("operation:phase", {"phase": "compile", "is_busy": True, "can_stop": True, "op": "upload"})
            self.emit("window:closable", {"closable": True})

        if is_network_port(self._active_port_label):
            from main.core.ota_upload import run as wifi_upload
            return wifi_upload(self, can_skip)
        native = _HOST_RUNTIME.use_native_upload(selected_board_info)
        worker = self._native_upload_worker if native else self._upload_worker
        worker(can_skip)

    def _native_upload_worker(self, can_skip=False):
        """Delegate native programmer protocols to PIO, with one write attempt."""
        from main.core.target_profile import requires_upload_port
        monitor_port = str(self._active_port_label or "")
        monitor_paused = False
        write_started = False
        upload_log = None
        upload_started = None
        upload_log_finished = False
        connection_guard = None
        board_name = getattr(self, "current_board", "")
        uploader_restarted = False
        firmware_written = success = False
        self._restart_failed = False
        try:
            owner = port_owner_window(monitor_port) if monitor_port else None
            if owner:
                raise RuntimeError(f"Port {monitor_port} is selected in {owner}.")
            if not can_skip and not self._compile_worker(is_upload=True):
                return
            if self._stop_requested:
                return
            # First compile can install the platform and reveal its native
            # transport. Re-read metadata before passing any serial argument.
            info = self._resolve_board_info() or getattr(self, "_active_board_info", {})
            if self.current_board != board_name:
                raise RuntimeError("The selected board changed during compilation.")
            port = monitor_port if requires_upload_port(info) else ""
            if info and requires_upload_port(info) and (not port or self.current_port != port):
                raise RuntimeError("The selected serial upload port disconnected or changed during compilation.")
            self._check_write_connection(port, info)
            command = list(find_pio_executable() or [])
            if not command:
                raise RuntimeError("PlatformIO is unavailable. Repair the application runtime.")
            cache_root = self._board_workspace_dir()
            self._generate_platformio_ini(cache_root)
            needs_build, reason = self._needs_recompile()
            if needs_build:
                raise RuntimeError(f"Saved build is unavailable for upload: {reason}. Compile again.")
            if monitor_port:
                self._stop_serial_monitor()
                monitor_paused = True
            self.is_busy = True
            self.active_operation = "upload"
            self._current_op_phase = "connecting"
            self.emit("operation:phase", {"phase": "upload", "is_busy": True, "can_stop": True, "op": "upload"})
            self.emit("window:closable", {"closable": False})
            jobs = self._get_jobs()
            # The successful build was byte-verified immediately above. Ask
            # PlatformIO only to upload it, avoiding a second build/LDF pass.
            command += ["run", *PLATFORMIO_RUN_OPTIONS, "-e", "mcu_env", "-t", "nobuild", "-t", "upload", "-j", str(jobs)]
            if port:
                command += ["--upload-port", port]
            _, env = self._platformio_build_environment(jobs)
            monitor_restart = self._monitor_restarts_upload(port, info)
            if monitor_restart:
                env["MCU_FLASHER_ESPTOOL_AFTER"] = "no-reset"
            if self._flavour_settings(info)["erase_all"]:
                env["MCU_FLASHER_ESPTOOL_ERASE_ALL"] = "1"
                self.emit("console:log", {"text": "  Flavour: erasing all flash before the sketch is written.",
                                          "tag": "warning", "newline": True})
            from main.core.upload_log import UploadLog
            upload_log = UploadLog(
                self, info, getattr(self, "current_board", "") or "", port,
                str(getattr(self, "upload_speed", None) or info.get("upload_speed") or ""),
            )
            upload_log.start()
            if str(info.get("platform") or "").lower() not in ("espressif32", "espressif8266"):
                self._probe_board_details(port, info, upload_log)
            upload_started = time.monotonic()
            compiler_cwd = cache_root
            if sys.platform == "win32":
                compiler_cwd = _HOST_RUNTIME.compiler_working_directory(cache_root)
            self._active_process = subprocess.Popen(
                command, cwd=str(compiler_cwd), env=env, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                **_HOST_RUNTIME.process_options(priority=True, session=True),
            )
            from main.core.connection_loss import SerialConnectionGuard
            connection_guard = SerialConnectionGuard(self, self._active_process, port, info)

            def _report_upload_silence(seconds: int) -> None:
                self.emit("console:log", {
                    "text": f"  PlatformIO upload has not emitted output for {seconds} seconds; waiting for the current build or upload step.",
                    "tag": "dim",
                    "replace_pattern": r"PlatformIO upload has not emitted output for \d+ seconds",
                    "newline": True,
                })

            def _stop_upload_if_safe() -> None:
                if (self._current_op_phase not in ("flashing", "writing", "resetting", "erasing")
                        and self.active_operation not in ("flash", "reset")):
                    self._kill_active_process_tree()

            for line in _iter_process_output(
                self._active_process,
                lambda: bool(self._stop_requested),
                _stop_upload_if_safe,
                _report_upload_silence,
                on_poll=connection_guard.poll,
            ):
                line_clean = line.rstrip("\r\n")
                if not line_clean:
                    continue
                if "hard resetting" in line_clean.lower():
                    uploader_restarted = True
                if not write_started and _platformio_upload_write_started(line_clean):
                    write_started = True
                    self._current_op_phase = "flashing"
                    self.emit("operation:phase", {
                        "phase": "flash", "is_busy": True,
                        "can_stop": False, "op": "upload",
                    })
                # Presentation follows the write gate; formatting never drives
                # cancellation, retries, programmer commands or board reset.
                if upload_log is not None and upload_log.consume(line_clean):
                    continue
                action, verdict = _classify_platformio_upload_line(line_clean)
                if action == "outcome":
                    tag = "success" if verdict == "SUCCESS" else "error"
                    self.emit("console:log", {
                        "text": f"  {line_clean.strip()}", "tag": tag, "newline": True,
                    })
                    continue
                if action == "suppress":
                    continue

                low = line_clean.lower()
                tag = "error" if re.search(
                    r"\b(?:fatal\s+error|error|failed|failure|exception|timed?\s*out|"
                    r"permission\s+denied|no\s+device|cannot\s+open|can't\s+open)\b", low
                ) else "warning" if "warning" in low else "info"
                self.emit("console:log", {"text": line_clean, "tag": tag, "newline": True})
            if self._active_process.stdout:
                self._active_process.stdout.close()
            code = connection_guard.wait()
            if self._stop_requested and not write_started:
                if upload_log is not None:
                    upload_log.finish(False, time.monotonic() - upload_started, stopped=True)
                    upload_log_finished = True
                self.emit("console:log", {
                    "text": "Upload cancelled before flash erase/write began.",
                    "tag": "warning", "newline": True,
                })
                self.emit("notification", {
                    "title": "Upload cancelled",
                    "message": "The programmer was stopped before flash erase/write began.",
                    "type": "warning",
                })
                self.emit("console:progress", {"action": "Cancelled"})
                return
            if code:
                if write_started:
                    self.emit("console:log", {
                        "text": "  Flash erase/write began before communication failed. The firmware may be incomplete; MCU Flasher did not replay the upload or reset the board.",
                        "tag": "warning", "newline": True,
                    })
                    self.emit("console:log", {
                        "text": "  Keep the board powered, stabilize the serial link, then retry Upload once. Lower Upload Speed if the connection remains unreliable.",
                        "tag": "info", "newline": True,
                    })
                raise RuntimeError(f"PlatformIO upload exited with code {code}. Review the console for the programmer or device requirement.")
            firmware_written = True
            # data/ before the restart: the restart attaches the Serial Monitor, which would hold the port.
            self._send_web_bundle(
                port, info, str(info.get("platform") or ""), cache_root / ".pio" / "build" / "mcu_env",
                reset_after=uploader_restarted,
                uploadfs=lambda: self._upload_web_bundle(list(find_pio_executable() or []), port, env, compiler_cwd, 0, None))
            restart = ("Hard reset by esptool (RTS)" if uploader_restarted
                       else self._require_board_restart(port, board_name, info, sketch_firmware=True))
            success = True
            if upload_log is not None:
                upload_log.finish(True, time.monotonic() - upload_started, restart=restart)
                upload_log_finished = True
            self.emit("notification", {"title": "Upload completed", "message": "PlatformIO reported a successful upload.", "type": "success"})
            self.emit("console:progress", {"action": "Completed", "percent": 100})
        except Exception as exc:
            if upload_log is not None and not upload_log_finished:
                upload_log.finish(False, time.monotonic() - upload_started if upload_started is not None else 0.0)
            self.emit("console:log", {"text": f"Upload failed: {exc}", "tag": "error", "newline": True})
            if not getattr(self, "_operation_connection_loss", ""):
                self.emit("notification", {"title": "Upload failed", "message": str(exc), "type": "error"})
        finally:
            process = self._active_process
            if process is not None and process.poll() is None:
                # A read/log failure must not unlock the window during a write.
                connection_guard.finish() if connection_guard is not None else process.wait()
            if connection_guard is not None:
                connection_guard.close()
            self._active_process = None
            self.is_busy = False
            self.active_operation = None
            self._current_op_phase = None
            self.emit("operation:phase", {"phase": "idle", "is_busy": False, "op": "upload",
                                         "success": success, "firmware_written": firmware_written})
            self.emit("window:closable", {"closable": True})
            if monitor_paused and self.current_port == monitor_port and not getattr(self, "_operation_connection_loss", ""):
                self._start_serial_monitor()

    def _get_jobs(self) -> int:
        configured_jobs = load_gui_config().get("compiler_jobs")
        storage_paths = [SCRIPT_DIR, getattr(self, "sketch_dir_path", SCRIPT_DIR)]
        for key in ("PLATFORMIO_CORE_DIR", "PLATFORMIO_PACKAGES_DIR"):
            if os.environ.get(key):
                storage_paths.append(Path(os.environ[key]))
        # Called by build workers; a bounded warm probe includes portable app
        # and source drives even if the process started on a fast system disk.
        safe_jobs = get_optimal_compiler_jobs(storage_paths=storage_paths, storage_wait=True)
        if configured_jobs is not None and str(configured_jobs).isdigit() and int(configured_jobs) > 0:
            return min(int(configured_jobs), safe_jobs)
        return safe_jobs

    def _build_identity(self, board_name: str | None = None) -> tuple[str, dict]:
        """The board row whose build this is: its name and resolved definition."""
        name = board_name or self.current_board or "unknown_board"
        return name, self._resolve_board_info(name)

    @staticmethod
    def _target_identity(binfo: dict, *, with_manifest: bool = True) -> dict:
        """What a build of this target depends on, the same for every row that names it.

        PlatformIO builds from the exact definition's manifest (its bytes, not the
        row's name or catalog details), and the sketch's Flavour reaches the build
        through platformio.ini. The main window and Lite name rows differently, so
        a row's display name never selects a workspace or invalidates a build."""
        manifest = str(binfo.get("pio_manifest") or "")
        digest = ""
        if with_manifest and manifest and binfo.get("backend") != "arduino-cli":
            try:
                digest = hashlib.sha256(Path(manifest).read_bytes()).hexdigest()
            except OSError:
                digest = "unreadable"
        return {
            "platform": str(binfo.get("platform", "")),
            "board": str(binfo.get("board", "")),
            "framework": str(binfo.get("framework", "")),
            # What the definition says about the chip and its memory: a changed board, never a renamed row.
            "definition": {key: binfo.get(key) for key in (
                "mcu", "flash_mb", "has_psram", "memory_type", "flash_mode")},
            "backend": str(binfo.get("backend") or ""),
            "arduino_fqbn": str(binfo.get("arduino_fqbn") or "") if binfo.get("backend") == "arduino-cli" else "",
            "arduino_cli": binfo.get("arduino_cli") if binfo.get("backend") == "arduino-cli" else None,
            "manifest_sha256": digest,
        }

    def _board_cache_key(self, board_name: str | None = None) -> str:
        name, binfo = self._build_identity(board_name)
        # Catalog rows also carry match scores, source folders and manifest
        # spellings that change on any refresh. Those must not select another
        # workspace: that rebuilt every sketch and reset firmware from nothing.
        # A platform update keeps the folder; the receipt's source hash still sees the new manifest.
        identity = self._target_identity(binfo, with_manifest=False)
        identity.pop("manifest_sha256", None)
        if (not identity["platform"] and not identity["board"] and not identity["arduino_fqbn"]) or \
                identity["backend"] == "arduino-cli":
            # No definition yet, or an Arduino CLI alias: selectable aliases keep their own folders
            # even when their FQBN and toolchain are identical, so the row tells them apart.
            identity["display_name"] = name
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8", errors="replace")
        digest = hashlib.sha256(encoded).hexdigest()[:10]
        readable = "_".join(
            part for part in (
                str(binfo.get("platform", "")),
                str(binfo.get("board", "")),
            ) if part
        ) or str(name or "unknown_board")
        safe_prefix = re.sub(r"[^A-Za-z0-9_.-]+", "_", readable).strip("_.")[:32] or "board"
        key = f"{safe_prefix}_{digest}"
        return key

    def _esptool_target(self, board_name: str | None = None,
                        board_info: dict | None = None) -> tuple[str | None, str]:
        """Resolve esptool chip name and bootloader offset from canonical ids."""
        name = board_name or self.current_board or ""
        info = dict(board_info or self._resolve_board_info(name))
        platform = str(info.get("platform", "")).lower()
        identity = " ".join((
            str(info.get("mcu", "")),
            str(info.get("board", "")),
            str(name or ""),
        )).lower().replace("-", "").replace("_", "")
        variants = (
            ("esp32p4", "esp32p4", "0x0"),
            ("esp32c6", "esp32c6", "0x0"),
            ("esp32c5", "esp32c5", "0x0"),
            ("esp32c3", "esp32c3", "0x0"),
            ("esp32c2", "esp32c2", "0x0"),
            ("esp32h2", "esp32h2", "0x0"),
            ("esp32s3", "esp32s3", "0x0"),
            ("esp32s2", "esp32s2", "0x1000"),
        )
        for marker, chip, address in variants:
            if marker in identity:
                return chip, address
        if platform == "espressif8266" or "esp8266" in identity:
            return "esp8266", "0x0"
        if platform == "espressif32" or "esp32" in identity:
            return "esp32", "0x1000"
        return None, "0x0"

    def _get_esptool_cmd(self) -> list[str]:
        """Dynamically resolve the most reliable esptool command across Windows environments."""
        if sys.platform != "win32":
            from main.platforms.ubuntu_esptool import esptool_command
            return esptool_command()
        try:
            from importlib import util as importlib_util
            if importlib_util.find_spec("esptool") is not None:
                return [sys.executable, "-m", "esptool"]
        except Exception:
            pass

        if sys.platform == "win32":
            local_exe = SCRIPT_DIR / "env" / "Scripts" / "esptool.exe"
            if local_exe.exists():
                return [str(local_exe)]
            pio_exe = Path.home() / ".platformio" / "penv" / "Scripts" / "esptool.exe"
            if pio_exe.exists():
                return [str(pio_exe)]

        w = shutil.which("esptool")
        if w:
            return [w]

        pio_home = Path.home() / ".platformio"
        for candidate in (pio_home / "packages").glob("tool-esptoolpy*"):
            for s_name in ("esptool.py", "esptool.exe"):
                sp = candidate / s_name
                if sp.exists():
                    return [str(sp)] if sp.suffix == ".exe" else [sys.executable, str(sp)]

        return [sys.executable, "-m", "esptool"]

    def _locate_esp32_boot_app0(self) -> Path | None:
        """Find boot_app0.bin inside PlatformIO's installed Arduino-ESP32 framework package.

        Searches, in order:
          1. core_dir/packages/framework-arduinoespressif32*/
          2. core_dir/.cache/tmp/pkg-installing-*/  (package staging area — framework
             may not be finalised into packages/ yet on a fresh install)
          3. ~/.platformio/packages/framework-arduinoespressif32*/
        """
        core_dir, _ = _refresh_platformio_core_environment(SCRIPT_DIR)

        def _search_framework_dir(framework_dir: Path) -> Path | None:
            """Return boot_app0.bin from a known framework root, or None."""
            for candidate in (
                framework_dir / "tools" / "partitions" / "boot_app0.bin",
                framework_dir / "partitions" / "boot_app0.bin",
            ):
                if candidate.exists():
                    return candidate
            hits = [p for p in framework_dir.rglob("boot_app0.bin") if "variants" not in p.parts]
            return sorted(hits)[0] if hits else None

        # 1. Stable install location: core_dir/packages/
        pio_packages = core_dir / "packages"
        if not pio_packages.exists():
            local_pio = SCRIPT_DIR / "env" / ".platformio"
            pio_packages = (local_pio / "packages") if local_pio.exists() else Path.home() / ".platformio" / "packages"

        try:
            for candidate in sorted(pio_packages.glob("framework-arduinoespressif32*"), reverse=True):
                if candidate.is_dir():
                    result = _search_framework_dir(candidate)
                    if result:
                        return result
        except Exception:
            pass

        # 2. Staging area: .cache/tmp/pkg-installing-*/ — framework may still be
        #    here on a fresh install before PlatformIO finalises the extraction.
        try:
            cache_tmp = core_dir / ".cache" / "tmp"
            if cache_tmp.is_dir():
                for staging in sorted(cache_tmp.glob("pkg-installing-*"), reverse=True):
                    if staging.is_dir():
                        result = _search_framework_dir(staging)
                        if result:
                            return result
        except Exception:
            pass

        # 3. Fallback: user-level ~/.platformio
        try:
            user_pkgs = Path.home() / ".platformio" / "packages"
            for candidate in sorted(user_pkgs.glob("framework-arduinoespressif32*"), reverse=True):
                if candidate.is_dir():
                    result = _search_framework_dir(candidate)
                    if result:
                        return result
        except Exception:
            pass

        return None

    def _soft_reset_project_dir(self, board_name: str | None = None, board_info: dict | None = None) -> Path:
        name = board_name or self.current_board
        binfo = dict(board_info or self._resolve_board_info(name))
        capabilities = board_reset_capabilities(
            binfo.get("platform", ""),
            binfo.get("board", ""),
            name,
            binfo.get("framework", ""),
        )
        family = str(capabilities.get("family") or binfo.get("platform") or "").lower()
        family_map = {
            "atmelavr": "soft_reset_project_uno",
            "avr": "soft_reset_project_uno",
            "espressif8266": "soft_reset_project_esp8266",
            "ststm32": "soft_reset_project_stm32",
            "stm32": "soft_reset_project_stm32",
            "raspberrypi": "soft_reset_project_rp2040",
            "rp2040": "soft_reset_project_rp2040",
            "atmelsam": "soft_reset_project_samd",
            "samd": "soft_reset_project_samd",
            "teensy": "soft_reset_project_teensy",
            "nordicnrf52": "soft_reset_project_nrf52",
            "nrf52": "soft_reset_project_nrf52",
            "renesas-ra": "soft_reset_project_renesas",
            "renesas": "soft_reset_project_renesas",
            "espressif32": "soft_reset_project",
            "esp32": "soft_reset_project",
        }
        base = family_map.get(family, "soft_reset_project")
        board_key = self._board_cache_key(name)
        from main.core.compiled_cache import host_namespace
        # Reset firmware belongs to the application and exact native target,
        # never to the current sketch. Do not adopt an unqualified legacy host.
        return SCRIPT_DIR / "soft_reset" / base / "boards" / host_namespace() / board_key

    def _prepare_reset_project(self, board_name: str, board_info: dict) -> tuple[Path, bool]:
        """Keep the shared reset template stable so incremental objects survive."""
        project_dir = self._soft_reset_project_dir(board_name, board_info)
        project_dir.mkdir(parents=True, exist_ok=True)
        hide_generated_directory(project_dir.parent.parent)
        hide_generated_directory(project_dir.parent)
        hide_generated_directory(project_dir)
        ini_content, cpp_content, _ = self._reset_project_contents(board_name, board_info)
        changed = False
        for filename, content in (("platformio.ini", ini_content), ("main.cpp", cpp_content)):
            changed = self._stage_generated_source_text(project_dir / filename, content) or changed
        if changed:
            from main.core.compiled_cache import invalidate_receipt
            invalidate_receipt(project_dir)
        return project_dir, changed

    def _reset_project_contents(self, board_name: str, board_info: dict) -> tuple[str, str, str]:
        info = dict(board_info or self._resolve_board_info(board_name))
        platform = str(info.get("platform", "atmelavr"))
        board_id = str(info.get("board", "uno"))
        framework = str(info.get("framework", "arduino"))
        reset_capabilities = board_reset_capabilities(
            platform, board_id, board_name, framework
        )
        reset_family = str(reset_capabilities.get("family") or platform).lower()
        is_esp32 = reset_family in ("espressif32", "esp32")
        is_esp8266 = (
            reset_family in ("espressif8266", "esp8266")
            or "esp8266" in board_name.lower()
            or "nodemcu" in board_name.lower()
            or "node" in board_name.lower()
        )
        is_s3 = is_s3_board(board_id)
        is_native = bool(
            (is_s3 or "s2" in board_id.lower() or "c3" in board_id.lower() or "c6" in board_id.lower() or "h2" in board_id.lower())
            and self._is_native_usb_port(getattr(self, "current_port", None))
        )
        flash_size, has_psram = normalized_board_memory_options(info)
        memory_type = normalized_board_memory_type(info)
        flash_mode = normalized_board_flash_mode(info)
        if is_esp8266:
            monitor_speed = "115200"
        else:
            monitor_speed = default_monitor_baud(platform, board_id, board_name)
        from main.core.target_profile import upload_configuration

        env_lines = [
            f"platform = {platform}",
            f"board = {board_id}",
            f"framework = {framework}",
            f"monitor_speed = {monitor_speed}",
        ]
        reset_upload_info = dict(info)
        if is_esp32 or is_esp8266:
            reset_upload_info["upload_protocol"] = "esptool"
        env_lines.extend(upload_configuration(reset_upload_info, "115200" if is_esp8266 else "460800").strip().splitlines())
        if flash_mode:
            env_lines.append(f"board_build.flash_mode = {flash_mode}")
        if flash_size:
            env_lines.extend((
                f"board_build.flash_size = {flash_size}",
                f"board_upload.flash_size = {flash_size}",
            ))
        if memory_type:
            env_lines.append(f"board_build.arduino.memory_type = {memory_type}")

        build_flags: list[str] = []
        if has_psram:
            build_flags.append("-D BOARD_HAS_PSRAM")
        if is_native:
            build_flags.extend((
                "-DARDUINO_USB_MODE=1",
                "-DARDUINO_USB_CDC_ON_BOOT=1",
            ))
        if build_flags:
            env_lines.append(
                "build_flags =\n" + "\n".join(f"    {flag}" for flag in build_flags)
            )

        ini_content = (
            "; PlatformIO Project Configuration File for MCU Flasher Reset\n"
            "[platformio]\n"
            "src_dir = .\n"
            "default_envs = mcu_flash\n\n"
            "[env:mcu_flash]\n"
            + "\n".join(env_lines)
            + "\n"
        )
        cpp_content = (
            "#include <Arduino.h>\n"
            "void setup() {\n"
            f"  Serial.begin({monitor_speed});\n"
            "  unsigned long _start = millis();\n"
            "  while (!Serial && (millis() - _start < 1500)) {\n"
            "    delay(10);\n"
            "  }\n"
            "  Serial.println(\">>> ----- <<<\");\n"
            "}\n"
            "void loop() {\n"
            "  delay(1000);\n"
            "}\n"
        )
        return ini_content, cpp_content, monitor_speed

    @staticmethod
    def _reset_template_digest(ini_content: str, cpp_content: str) -> str:
        payload = ini_content.encode("utf-8") + b"\0" + cpp_content.encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def _write_reset_manifest(self, project_dir: Path, board_name: str, board_info: dict) -> tuple[bool, str]:
        """Certify a compiled reset once, independently of upload success."""
        from main.core import compiled_cache
        ini_content, cpp_content, _ = self._reset_project_contents(board_name, board_info)
        try:
            project_dir = Path(project_dir)
            for filename, content in (("platformio.ini", ini_content), ("main.cpp", cpp_content)):
                if (project_dir / filename).read_bytes() != content.encode("utf-8"):
                    raise ValueError("The reset project changed during compilation")
            compiled_cache.write_receipt(project_dir, board_key=self._board_cache_key(board_name),
                board_name=board_name, source_hash=self._reset_template_digest(ini_content, cpp_content),
                environment="mcu_flash", metadata={
                    "partition_scheme": "board-specific reset project partition table",
                    "source_label": "MCU Flasher exact-board reset build",
                })
            return True, ""
        except Exception as exc:
            try:
                compiled_cache.invalidate_receipt(project_dir)
            except (OSError, ValueError):
                pass
            return False, f"Could not write reset manifest: {exc}"

    def _reset_build_status(self, project_dir: Path, board_name: str,
                            board_info: dict) -> tuple[bool, str]:
        """Read the shared receipt and verify current template and image bytes."""
        from main.core import compiled_cache
        try:
            ini_content, cpp_content, _ = self._reset_project_contents(board_name, board_info)
            for filename, content in (("platformio.ini", ini_content), ("main.cpp", cpp_content)):
                if (Path(project_dir) / filename).read_bytes() != content.encode("utf-8"):
                    return False, "The reset project configuration changed and must be rebuilt."
            return compiled_cache.validate_receipt(project_dir, board_key=self._board_cache_key(board_name),
                source_hash=self._reset_template_digest(ini_content, cpp_content), environment="mcu_flash")
        except (OSError, ValueError) as exc:
            return False, str(exc)

    def _locate_hard_reset_recovery_images(self, board_name=None, board_info=None) -> tuple[dict | None, str]:
        name = board_name or self.current_board
        binfo = dict(board_info or self._resolve_board_info(name))
        selected_platform = str(binfo.get("platform", "")).strip().lower()
        selected_board_id = str(binfo.get("board", "")).strip().lower()
        if selected_platform != "espressif32":
            return None, "Dedicated recovery images are only used for ESP32-family boards."
        if not selected_board_id:
            return None, "The selected board has no PlatformIO board identifier."

        project_dir = self._soft_reset_project_dir(name, binfo)
        build_dir = project_dir / ".pio" / "build" / "mcu_flash"
        valid, reason = self._reset_build_status(project_dir, name, binfo)
        if not valid:
            return None, reason

        bootloader = build_dir / "bootloader.bin"
        partitions = build_dir / "partitions.bin"
        firmware = build_dir / "firmware.bin"
        missing = [p.name for p in (bootloader, partitions) if not p.is_file()]
        if missing:
            return None, f"Dedicated reset recovery cache is incomplete: missing {', '.join(missing)}."

        return {
            "project_dir": project_dir,
            "build_dir": build_dir,
            "bootloader": bootloader,
            "partitions": partitions,
            "firmware": firmware if firmware.is_file() else None,
            "board_id": selected_board_id,
            "platform": selected_platform,
            "partition_scheme": "board-specific reset project partition table",
            "source_label": "MCU Flasher exact-board reset build",
        }, ""

    def _build_hard_reset_recovery_images(self, board_name: str, board_info: dict) -> tuple[dict | None, str]:
        """Build the exact board's reset bundle on first Hard Reset use."""
        try:
            project_dir, _ = self._prepare_reset_project(board_name, board_info)
            from main.core.compiled_cache import invalidate_receipt
            invalidate_receipt(project_dir)
        except Exception as exc:
            return None, f"Could not prepare reset project files: {exc}"

        pio_path = find_pio_executable()
        if not pio_path:
            return None, "PlatformIO is unavailable."
        jobs = self._get_jobs()
        cmd = pio_path + ["run", *PLATFORMIO_RUN_OPTIONS, "-e", "mcu_flash", "-j", str(jobs)]
        self.emit("console:log", {
            "text": f"  First Hard/Soft Reset for {board_name} — preparing exact-board recovery binaries…",
            "tag": "info",
            "newline": True,
        })
        output_lines: list[str] = []
        try:
            _, launch_env = self._platformio_build_environment(jobs)

            proc = subprocess.Popen(
                cmd,
                cwd=str(project_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                creationflags=(
                    (subprocess.CREATE_NO_WINDOW | 0x00004000) if sys.platform == "win32" else 0
                ),
                env=launch_env,
            )
            self._active_process = proc
            if proc.stdout:
                for raw in iter(proc.stdout.readline, ""):
                    line = raw.rstrip()
                    if not line:
                        continue
                    output_lines.append(line)
                    low = line.lower()
                    # Suppress internal PlatformIO banners that confuse users
                    if any(kw in low for kw in (
                        "building in release mode", "took ", "====", "processing mcu_flash",
                        "if you like platformio", "star it on github", "follow us on linkedin",
                        "try platformio ide", "looking for ", "check our library registry",
                        "verbose mode can be enabled"
                    )):
                        continue
                    if any(token in low for token in ("error", "fatal", "failed")):
                        self.emit("console:log", {"text": f"  {line}", "tag": "error", "newline": True})
            proc.wait()
            self._active_process = None
            if proc.returncode != 0:
                tail = next(
                    (l for l in reversed(output_lines) if "error" in l.lower()),
                    f"PlatformIO exited with code {proc.returncode}"
                )
                return None, f"Reset cache build failed: {tail}"
        except Exception as exc:
            self._active_process = None
            return None, f"Reset cache build could not start: {exc}"

        manifest_ok, manifest_error = self._write_reset_manifest(project_dir, board_name, board_info)
        if not manifest_ok:
            return None, manifest_error

        images, error = self._locate_hard_reset_recovery_images(board_name, board_info)
        if images:
            self.emit("console:log", {"text": "  Exact-board recovery binaries ready and saved.", "tag": "success", "newline": True})
        return images, error

    def _emit_boot_connection_progress(self, step: int = 0, *, connected: bool = False, failed: bool = False, cancelled: bool = False):
        width = 30
        step = max(0, int(step or 0))
        if connected:
            bar = "▰" * width
            text = f"  Boot connection [ {bar} ] | Connected — release BOOT"
            tag = "success"
        elif failed or cancelled:
            bar = "▱" * width
            suffix = "Cancelled" if cancelled else "FAILED — hold BOOT and try again"
            text = f"  Boot connection [ {bar} ] | {suffix}"
            tag = "warning" if cancelled else "error"
        else:
            block = 6
            travel = max(1, width - block)
            cycle = max(1, travel * 2)
            pos = step % cycle
            if pos > travel:
                pos = cycle - pos
            bar = "▱" * pos + "▰" * block + "▱" * (width - pos - block)
            dots = "." * ((step % 4) + 1)
            text = f"  Boot connection [ {bar} ] | Hold BOOT{dots}"
            # A live row, not a diagnostic: both consoles keep warning rows as they are,
            # so a warning tag left this row behind when the Connected row arrived.
            tag = "orange"
        self.emit("console:log", {
            "text": text,
            "tag": tag,
            "replace_pattern": r"(?:boot connection|connected)\s*\[.*\]\s*\|",
            "newline": True,
        })

    def _monitor_restarts_upload(self, port: str, info: dict) -> bool:
        """ESP uploads through an external USB-UART bridge restart via the monitor.

        esptool then leaves the chip in its bootloader and the worker pulses EN
        on the Serial Monitor's own connection, capturing the boot output.
        Espressif native USB keeps esptool's transport-specific reset.
        """
        platform = str((info or {}).get("platform", "")).lower()
        if not port or platform not in ("espressif32", "espressif8266"):
            return False
        protocol = str((info or {}).get("upload_protocol") or "esptool").lower()
        if protocol != "esptool":
            return False
        try:
            return not self._is_native_usb_port(port)
        except Exception:
            return False

    @staticmethod
    def _serial_reset_family(platform: str) -> str:
        """Name the declared serial reset waveform for a PlatformIO platform."""
        platform = str(platform or "").lower()
        if "avr" in platform:
            return "avr"
        if platform in ("ststm32", "raspberrypi", "ch32v", "samd"):
            return "arm"
        if platform in ("espressif32", "esp32", "espressif8266", "esp8266"):
            return "esp"
        return ""

    @staticmethod
    def _run_reset_waveform(conn, family: str) -> None:
        """Issue one declared reset waveform; both lines always return idle."""
        from main.core.monitor_connection import idle_after_reset
        with idle_after_reset(conn):
            if family == "avr":
                # Arduino auto-reset: the DTR edge pulses RESET through a capacitor.
                conn.rts = False
                conn.dtr = False
                time.sleep(0.05)
                conn.dtr = True
                time.sleep(0.10)
                conn.dtr = False
                time.sleep(0.05)
            elif family == "arm":
                conn.dtr = False
                conn.rts = False
                time.sleep(0.05)
                conn.dtr = True
                time.sleep(0.05)
                conn.dtr = False
                time.sleep(0.05)
            elif family == "esp":
                # Two-transistor auto-reset: RTS=1/DTR=0 holds EN low and
                # RTS=0 releases it with IO0 high, so the chip boots from flash.
                from main.core.monitor_connection import set_rts
                conn.dtr = False
                set_rts(conn, True)
                time.sleep(0.15)
                set_rts(conn, False)
                conn.dtr = False
                time.sleep(0.05)
            else:
                raise RuntimeError("No serial reset waveform is declared for this target")

    def _reset_on_live_monitor(self, port: str, family: str, *, before: str, after: str,
                               target_unchanged=None) -> bool | None:
        """Pulse through the open Serial Monitor connection with ordered notices.

        The reader holds bytes received during the waveform, so ``after`` is
        shown before the board's boot output rather than inside one of its
        lines. Returns None when no monitor connection on ``port`` is open.
        """
        with self._serial_lock:
            conn = self._serial_conn
            if not (conn and getattr(conn, "is_open", False) and conn.port == port):
                return None
            if target_unchanged is not None and not target_unchanged():
                return False
            publisher = getattr(self, "_serial_log_flush", None)
            hold = getattr(publisher, "hold", None)
            release = getattr(publisher, "release", None)
            if callable(hold):
                hold(before, "info")
            else:
                self.emit("serial:log", {"text": before, "tag": "info", "newline": True})
            try:
                self.emit("port:reset", {"port": str(getattr(conn, "port", "") or "")})  # The status mark blinks red.
                self._run_reset_waveform(conn, family)
            except Exception as exc:
                failure = (f"--- Could not complete Reset(DTR/RTS): {exc} ---", "error")
                if callable(release):
                    release(failure)
                else:
                    self.emit("serial:log", {"text": failure[0], "tag": "error", "newline": True})
                return False
            if callable(release):
                release((after, "success"))
            else:
                self.emit("serial:log", {"text": after, "tag": "success", "newline": True})
            return True

    def _apply_sketch_monitor_baud(self) -> None:
        """Match the monitor to the uploaded sketch's Serial.begin() before it boots.

        Automatic project baud detection never resets anything; the monitor is
        stopped here, so only the remembered rate changes.
        """
        try:
            detected = self._detect_sketch_baud_rate()
        except Exception:
            detected = None
        if not detected:
            return
        baud = min(int(detected), MAX_BAUD_RATE)
        if baud == getattr(self, "current_baud", None):
            return
        self.current_baud = baud
        try:
            cfg = load_gui_config()
            cfg["baud_rate"] = baud
            save_gui_config(cfg)
            self._sync_project_hardware_state()
        except Exception:
            pass  # The live monitor still uses the sketch's rate this session.
        self.emit("serial:log", {
            "text": f"--- Serial Monitor set to {baud} baud to match this sketch's Serial.begin() ---",
            "tag": "info", "newline": True, "stream": False,
        })

    def _require_board_restart(self, port, board_name, board_info, *, sketch_firmware: bool = False) -> str:
        """Finish the write with the board's restart, before reporting success.

        The Serial Monitor is attached first and the declared waveform runs on
        its own connection, so the boot log and setup() output are captured
        from the first byte. Only an uploaded sketch selects the monitor rate
        from its Serial.begin(); reset firmware prints at the board default.
        Returns a short description for the summary.
        """
        if not port:
            return "Run by the programmer"  # Nonserial programmers own their run command.
        if (self.current_board != board_name or self.current_port != port
                or getattr(self, "_stop_requested", False)
                or getattr(self, "_operation_connection_loss", "")):
            self._restart_failed = True
            raise RuntimeError("Firmware written; restart skipped because the operation target changed or disconnected.")
        platform = str(board_info.get("platform", "")).lower()
        if platform not in {"atmelavr", "avr", "espressif32", "esp32", "espressif8266", "esp8266"}:
            # Native programmers and USB bootloaders own their run command.
            # A generic DTR/1200-baud touch could put them back in a bootloader.
            return "Run by the programmer"
        family = self._serial_reset_family(platform)
        self.emit("console:log", {
            "text": "  Restarting the board (DTR/RTS)…", "tag": "info", "newline": True,
            "progress_key": self._upload_status_key("restart"),
        })
        if sketch_firmware:
            self._apply_sketch_monitor_baud()
        owner_pid = port_occupied_owner(port)
        attached = None
        if not owner_pid:
            try:
                self._start_serial_monitor(operation_handoff=True)
            except Exception:
                pass
            attached = self._reset_on_live_monitor(
                port, family,
                before=(f"--- Restarting {board_name or 'the board'} on {port} after "
                        f"{'upload' if sketch_firmware else 'reset'} (DTR/RTS)... ---"),
                after="--- Board restarted; showing the new firmware's output ---",
                target_unchanged=lambda: (self.current_board == board_name and self.current_port == port
                                          and not getattr(self, "_operation_connection_loss", "")),
            )
        if attached is None:
            # The monitor could not attach; restart through one short passive open.
            restarted = self._trigger_actual_board_reset(port, board_name, board_info)
            description = "DTR/RTS pulse"
        else:
            restarted = attached
            description = f"DTR/RTS pulse; Serial Monitor attached at {self.current_baud} baud"
        if not restarted:
            self._restart_failed = True
            self.emit("console:log", {
                "text": "  Board restart failed", "tag": "error", "newline": True,
                "progress_key": self._upload_status_key("restart"),
            })
            raise RuntimeError("Firmware written, but Reset(DTR/RTS) failed. Use the board's Reset button; no flash was replayed.")
        self.emit("console:log", {
            "text": "  Board restarted (DTR/RTS)", "tag": "success", "newline": True,
            "progress_key": self._upload_status_key("restart"),
        })
        return description

    def _trigger_actual_board_reset(self, port: str, board_name: str | None = None, board_info: dict | None = None) -> bool:
        """Open the port passively and perform the architecture-correct reset pulse."""
        if not port:
            return True
        owner_pid = port_occupied_owner(port)
        if owner_pid:
            self.emit("console:log", {"text": f"  Reset(DTR/RTS) blocked: Port '{port}' is in use by another window (PID {owner_pid}).", "tag": "warning", "newline": True})
            return False
        b_name = board_name or self.current_board or ""
        b_info = board_info or self._resolve_board_info(b_name)
        family = self._serial_reset_family(b_info.get("platform", ""))
        try:
            from main.core.monitor_connection import open_passive_serial
            # Open idle, then issue exactly the requested reset waveform. Never
            # use a 1200-baud bootloader touch to run freshly written firmware.
            with open_passive_serial(serial.Serial, port, 115200, timeout=0.1) as conn:
                self.emit("port:reset", {"port": str(getattr(conn, "port", "") or "")})  # The status mark blinks red.
                self._run_reset_waveform(conn, family)
            return True
        except Exception as e:
            self.emit("console:log", {"text": f"  Could not complete Reset(DTR/RTS): {e}", "tag": "warning", "newline": True})
            return False


    def _write_esptool_connect_config(self, cache_root: Path, connect_attempts: int = 10,
                                      reset_mode: str = "default-reset") -> str | None:
        """Write the esptool connect config shared by every esptool subprocess.

        Share the application's existing longer UART reset/boot settle timing
        with optimized and PlatformIO children. Keep DTR/RTS's transition adjacent:
        two-transistor auto-reset circuits release EN when both controls are
        asserted, so inserting a delay between D1 and R0 can boot run mode.
        This is not a substitute for manual BOOT on boards without working reset
        wiring. Native USB and POSIX keep esptool's own reset strategies.
        """
        try:
            cache_root.mkdir(parents=True, exist_ok=True)
            esptool_cfg = cache_root / "esptool.cfg"
            # A custom sequence overrides even esptool's USB reset strategy.
            # Only Windows external UART bridges need this timing adaptation;
            # native USB and POSIX retain esptool's transport-specific reset.
            custom_reset = ("custom_reset_sequence = D0|R1|W0.15|D1|R0|W0.5|D0\n"
                            if sys.platform == "win32" and reset_mode == "default-reset" else "")
            esptool_cfg.write_text(
                "[esptool]\n"
                f"connect_attempts = {int(connect_attempts)}\n"
                "reset_delay = 0.5\n"
                + custom_reset,
                encoding="utf-8",
            )
            return str(esptool_cfg)
        except Exception:
            return None

    def _upload_worker(self, can_skip: bool = False):
        """Upload worker executing compile + flash with full hardware safety gates.

        Produces the LATEST-WORKING rich upload console output:
        ─ Upload header banner with borders
        ─ Port / upload speed info line
        ─ Bootloader polling progress bar with in-place updates
        ─ Chip info capture from esptool output → boxed panel
        ─ Firmware flash progress bar with in-place replacement
        ─ Phase-ordered display (Connecting → Erasing → Writing → Verifying → Resetting → Done)
        ─ Detailed success / failure banners with timing info
        """
        if not self.current_port:
            self.emit("console:log", {"text": "Upload error: No COM port selected.", "tag": "error", "newline": True})
            self.is_busy = False
            self.active_operation = self._current_op_phase = None
            self.emit("operation:phase", {"phase": "idle", "is_busy": False})
            self.emit("window:closable", {"closable": True})
            return

        port = self.current_port
        owner_pid = port_occupied_owner(port)
        if owner_pid:
            self.emit("console:log", {
                "text": f"  Upload blocked: Port '{port}' is in use by another window (PID {owner_pid}).",
                "tag": "warning",
                "newline": True,
            })
            self.is_busy = False
            self.active_operation = self._current_op_phase = None
            self.emit("operation:phase", {"phase": "idle", "is_busy": False})
            self.emit("window:closable", {"closable": True})
            return

        # 1. Compile sketch or reuse compile cache if sources and board are unchanged
        if not getattr(self, "_last_source_hash", "") or self.current_board != getattr(self, "_last_compiled_board", ""):
            self._load_compile_cache(self.current_board)

        # Detach watchdog during compile phase
        mcu_detached_during_compile = [False]
        detach_stop = threading.Event()

        def _detach_watchdog():
            while not detach_stop.wait(0.6):
                if not self._is_port_present(port):
                    mcu_detached_during_compile[0] = True
                    self.emit("console:log", {
                        "text": f"  MCU disconnected from {port} while compiling!\n    Compilation continues to populate cache, but upload will be skipped.",
                        "tag": "warning",
                        "newline": True,
                    })
                    break

        # ── Smart compile check: auto-skip when binary is cached and sources unchanged ──
        need_compile = True
        skip_comp = bool(getattr(self, "_active_skip_compile", getattr(self, "skip_compile", False)))
        skip_reason_msg: str | None = None  # message to show after console clear
        if skip_comp and can_skip:
            # The request worker already verified this operation's candidate.
            # Recheck all bytes at the final write boundary below, after any
            # compatibility prompt; do not rescan the library store here too.
            need_compile = False
            skip_reason_msg = "  Sources unchanged — skipping recompile (using cached firmware)"

        if not need_compile:
            cfg = load_gui_config()
            if getattr(self, "clear_console_on_action", cfg.get("clear_console_on_action", True)):
                self.emit("console:clear", None)
            if getattr(self, "clear_serial_on_action", cfg.get("clear_serial_on_action", True)):
                self.clear_serial_output()
            if skip_reason_msg:
                self.emit("console:log", {
                    "text": skip_reason_msg,
                    "tag": "success",
                    "newline": True,
                })
        else:
            t_watch = threading.Thread(target=_detach_watchdog, daemon=True)
            t_watch.start()
            try:
                compiled = self._compile_worker(is_upload=True)
            finally:
                detach_stop.set()
                t_watch.join(timeout=1)

            if not compiled or self._stop_requested:
                self.is_busy = False
                self.active_operation = None
                self._current_op_phase = None
                self.emit("operation:phase", {"phase": "idle", "is_busy": False})
                self.emit("window:closable", {"closable": True})
                return

        # Check if MCU detached during compile
        if (mcu_detached_during_compile[0] or self.current_port != port
                or self.current_board != getattr(self, "_active_board_name", self.current_board)
                or not self._is_port_present(port)):
            self.emit("console:log", {
                "text": f"  Upload skipped: the target or port changed, or MCU on {port} disconnected.\n  Select the intended board and stable port, then click Upload again.",
                "tag": "warning",
                "newline": True,
            })
            self.is_busy = False
            self.active_operation = None
            self._current_op_phase = None
            self.emit("operation:phase", {"phase": "idle", "is_busy": False})
            self.emit("window:closable", {"closable": True})
            return

        # ── Sketch-vs-board compatibility guard (run before entering non-stoppable flash phase) ──
        selected_board = str(self.current_board or "")
        compat_boards, compat_reasons = self._get_compat_analysis()

        from main.core.board_compat import is_compat_warning, plain_compat_reason
        has_warnings = False
        warnings_list: list[str] = []
        if compat_boards and selected_board not in compat_boards:
            has_warnings = True
            compat_label = _format_compat_label(compat_boards)
            warnings_list.append(f"Selected board \"{selected_board}\" is not officially supported by this sketch.")
            warnings_list.append(f"This sketch is only compatible with: {compat_label}")

        current_hash = self._hash_sources()
        approved_hash = getattr(self, "_compat_warnings_approved_hash", "")
        if compat_reasons and approved_hash != current_hash:
            relevant_reasons = []
            for r in compat_reasons:
                if selected_board in compat_boards:
                    if is_compat_warning(r):
                        board_prefix = selected_board.split()[0].lower()
                        if board_prefix in r.lower() or selected_board.lower() in r.lower():
                            relevant_reasons.append(r)
                else:
                    relevant_reasons.append(r)
            if relevant_reasons:
                has_warnings = True
                for r in relevant_reasons:
                    warnings_list.append(r)

        if has_warnings:
            self.emit("console:log", {"text": "  Waiting for compatibility confirmation...", "tag": "warning", "newline": True})
            severe_reasons = [r for r in warnings_list if not is_compat_warning(r)]
            soft_reasons = [r for r in warnings_list if is_compat_warning(r)]

            self.emit("console:log", {"text": "", "newline": True})
            if severe_reasons:
                self.emit("console:log", {"text": "  ", "tag": "severe_alert", "newline": True})
                self.emit("console:log", {"text": "  ════════════════════════════════════════════════════════════════════════════", "tag": "severe_alert", "newline": True})
                self.emit("console:log", {"text": "  COMPATIBILITY ISSUE DETECTED — CONTINUING MAY DAMAGE YOUR BOARD OR FIRMWARE! ", "tag": "severe_alert", "newline": True})
                self.emit("console:log", {"text": "  ════════════════════════════════════════════════════════════════════════════", "tag": "severe_alert", "newline": True})
                for reason in severe_reasons:
                    self.emit("console:log", {"text": f"  {reason}", "tag": "severe_alert", "newline": True})
                self.emit("console:log", {"text": "  ════════════════════════════════════════════════════════════════════════════", "tag": "severe_alert", "newline": True})
                self.emit("console:log", {"text": "  ", "tag": "severe_alert", "newline": True})
            else:
                self.emit("console:log", {"text": "  Compatibility warning(s) detected:", "tag": "warning", "newline": True})
            for reason in soft_reasons:
                clean = re.sub(
                    r"\s+on \d+ boards \(e\.g\., .*\)", "",
                    plain_compat_reason(reason),
                )
                self.emit("console:log", {"text": f"  • {clean}", "tag": "warning", "newline": True})
            self.emit("console:log", {"text": "", "newline": True})

            proceed: list[bool | None] = [None]
            proceed_ev = threading.Event()
            def _on_confirm(answer: bool):
                proceed[0] = answer
                proceed_ev.set()

            reasons_text = "\n".join(f"- {r}" for r in warnings_list)
            if severe_reasons:
                msg = (
                    f"Warning: This project has compatibility warnings/exclusions:\n\n"
                    f"{reasons_text}\n\n"
                    "It may be dangerous to proceed and could affect MCU operation.\n"
                    "Do you still want to proceed with the upload?"
                )
            else:
                msg = (
                    f"The sketch uses pins/features that may not behave as expected on "
                    f"the selected board(s):\n\n{reasons_text}\n\n"
                    "It will usually still work, but could cause instability.\n"
                    "Do you still want to proceed with the upload?"
                )

            self.emit("compat_confirm:requested", {
                "title": "Compatibility Warning — MCU Flasher",
                "message": msg,
                "callback": _on_confirm,
            })
            proceed_ev.wait(timeout=60.0)

            if not proceed[0]:
                self.emit("console:log", {"text": "", "newline": True})
                self.emit("console:log", {"text": "  Upload cancelled by user.", "tag": "info", "newline": True})
                self.is_busy = False
                self.active_operation = None
                self._current_op_phase = None
                self.emit("operation:phase", {"phase": "idle", "is_busy": False})
                self.emit("window:closable", {"closable": True})
                return

            if compat_reasons:
                self._compat_warnings_approved_hash = current_hash

        # ── Upload / Flash phase (strictly non-cancellable) ──────────
        self.active_operation = "flash"
        self._current_op_phase = "flashing"
        self.emit("operation:phase", {"phase": "flash", "is_busy": True, "can_stop": False, "op": "upload"})
        self.emit("window:closable", {"closable": False})
        self.emit("console:progress", {"action": "Uploading"})
        was_monitoring = getattr(self, "_serial_thread", None) is not None
        self._stop_serial_monitor()
        time.sleep(0.4)

        upload_start = time.time()
        self._restart_failed = False
        uploader_restarted = False
        binfo = self._resolve_board_info(self.current_board)
        board_name = self.current_board or ""
        platform_str = str(binfo.get("platform", "")).lower()
        is_avr = platform_str == "atmelavr"
        is_esp = platform_str in ("espressif32", "espressif8266")
        from main.core.target_profile import serial_upload_speed
        from main.core.upload_log import UploadLog
        requested_speed = str(getattr(self, "upload_speed", None)
                              or load_gui_config().get("upload_speed", DEFAULT_UPLOAD_SPEED))
        upload_speed = serial_upload_speed(binfo, requested_speed)
        upload_log = UploadLog(self, binfo, board_name, port, requested_speed)
        upload_log.start()

        _MAX_CONNECT_RETRIES = 10
        rc: int | None = None
        connection_guard = None
        try:
            needs_build, reason = self._needs_recompile(board_name)
            if needs_build:
                raise RuntimeError(f"Saved build is unavailable for upload: {reason}. Compile again.")
            self._check_write_connection(port, binfo)
            # ── Fast direct ESP upload check ──────────────────────────────
            fast_bins = None
            # shortcut: ESP8266's data/ address is in its linker script, which only PlatformIO reads, so its
            # upload and uploadfs write the Web Bundle; build that image here to make ESP8266 one write too.
            if is_esp and not (platform_str == "espressif8266" and self._web_bundle_dir(platform_str)):
                fast_bins = self._locate_soft_reset_fast_binaries(
                    self.sketch_dir_path,
                    board_name,
                    str(binfo.get("platform", "")).lower(),
                    env_name="mcu_env",
                    upload_speed=upload_speed,
                    build_dir=self._board_build_dir(board_name), skip_mtime_check=True,
                )
                if fast_bins is not None:
                    from main.core.compiled_cache import read_receipt
                    receipt = read_receipt(self._board_workspace_dir(board_name))
                    fast_bins["display_metadata"] = dict((receipt or {}).get("metadata") or {})

            if fast_bins is not None:
                if (is_s3_board(str(binfo.get("board", ""))) or "s3" in board_name.lower()) and self._is_native_usb_port(port):
                    fast_bins["before"] = "usb-reset"
                self.emit("console:log", {"text": "  Fast upload: polling the bootloader now…", "tag": "info", "newline": True})
                self.emit("console:log", {"text": f"  Esptool baud: {upload_speed} (selected upload speed)", "tag": "dim", "newline": True})
                self.emit("console:log", {"text": "", "newline": True})
                self._append_connecting_progress(1, _MAX_CONNECT_RETRIES)
                self._append_upload_boot_hint(
                    "  Hold BOOT now — the uploader will keep polling the bootloader.",
                )

                self._attach_web_bundle(fast_bins, binfo)
                fast_ok, fast_error, fast_attempts = self._soft_reset_esptool_write(fast_bins, port)
                upload_duration = round(time.time() - upload_start, 2)
                if fast_ok:
                    rc = 0  # The bytes were written even if the restart fails.
                    if fast_bins.get("web_bundle"):
                        self._web_bundle_written(fast_bins["web_bundle"])
                    time.sleep(0.5)
                    restart = self._require_board_restart(port, board_name, binfo, sketch_firmware=True)
                    upload_log.finish(True, upload_duration, restart=restart)
                    self.emit("console:progress", {"action": "Completed"})
                    self.emit("notification", {"title": "Upload Succeeded", "message": f"Successfully flashed to {port} ({upload_duration}s)", "type": "success"})
                    return
                elif self._stop_requested:
                    self._finish_upload_connection_status(stopped=True)
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {"text": "  ■ Upload stopped by user.", "tag": "warning", "newline": True})
                    rc = -1
                    return
                else:
                    self._finish_upload_connection_status()
                    failure_kind = getattr(self, "_last_fast_upload_failure_kind", "")
                    if failure_kind == "connection":
                        self.emit("console:log", {
                            "text": f"  Failed to connect to {board_name} on {port} after {fast_attempts}/{_MAX_CONNECT_RETRIES} attempts.",
                            "tag": "error",
                            "newline": True,
                        })
                        self.emit("console:log", {
                            "text": "  Safe state: Existing firmware on your MCU was NOT erased or modified.",
                            "tag": "success",
                            "newline": True,
                        })
                        if any(token in str(fast_error).lower() for token in ("not functioning", "write timeout", "cannot configure port", "permissionerror")):
                            self.emit("console:log", {
                                "text": "  USB driver stalled (Windows error 31): Please unplug your board's USB cable, plug it back in, and retry.",
                                "tag": "warning",
                                "newline": True,
                            })
                        platform_str = str(binfo.get("platform", "")).lower()
                        if platform_str == "espressif8266":
                            self.emit("console:log", {"text": "  ESP8266: hold BOOT/GPIO0 LOW, press RESET/EN, then release BOOT after Connected.", "tag": "info", "newline": True})
                        else:
                            self.emit("console:log", {
                                "text": "  ESP32 / ESP32-S3 boards: hold BOOT, press RESET, release BOOT.",
                                "tag": "info",
                                "newline": True,
                            })
                        self.emit("console:log", {"text": "  Or: unplug & replug the USB cable, then try again.", "tag": "info", "newline": True})
                    elif failure_kind == "flash" and getattr(self, "_last_fast_upload_write_started", False):
                        self.emit("console:log", {"text": "", "newline": True})
                        self.emit("console:log", {
                            "text": "  Flashing stopped after erase/write began. MCU Flasher did not restart the flash automatically.",
                            "tag": "warning",
                            "newline": True,
                        })
                        self.emit("console:log", {
                            "text": "  Reconnect the board, select a stable port, lower Upload Speed (try 115200), then click Upload once. Clean is not required.",
                            "tag": "info",
                            "newline": True,
                        })
                    else:
                        self.emit("console:log", {"text": "", "newline": True})
                        self.emit("console:log", {"text": f"  Fast upload failed: {fast_error}", "tag": "error", "newline": True})
                        if failure_kind != "target" and str(upload_speed).isdigit() and int(upload_speed) > 460800:
                            self.emit("console:log", {
                                "text": f"  High upload speed ({upload_speed} baud) may exceed hardware limits for this USB bridge or cable. Try selecting 460800 or 115200 baud in the toolbar.",
                                "tag": "warning",
                                "newline": True,
                            })
                    self.emit("console:log", {"text": f"  Upload FAILED after {upload_duration}s", "tag": "error", "newline": True})
                    self.emit("console:log", {
                        "text": "  Compiled output and board caches were preserved; upload failures do not require Clean.",
                        "tag": "info",
                        "newline": True,
                    })
                    self.emit("notification", {"title": "Upload Failed", "message": f"Upload failed ({fast_error})", "type": "error"})
                    rc = 1
                    return

            _connect_retry = [1]
            probed_ok = False
            if is_esp:
                try:
                    probed_ok = bool(self._probe_chip_info(port))
                except Exception:
                    probed_ok = False
                self.emit("console:log", {"text": "  PlatformIO upload: polling the bootloader now…", "tag": "info", "newline": True})
                self.emit("console:log", {"text": f"  Esptool baud: {upload_speed} (selected upload speed)", "tag": "dim", "newline": True})
                self.emit("console:log", {"text": "", "newline": True})
                self._append_connecting_progress(_connect_retry[0], _MAX_CONNECT_RETRIES)
                self._append_upload_boot_hint(
                    "  Hold BOOT now — the uploader will keep polling the bootloader.",
                )
            else:
                probed_ok = self._probe_board_details(port, binfo, upload_log)
            pio_cmd = find_pio_executable()
            if not pio_cmd:
                self.emit("console:log", {"text": "PlatformIO not available for upload.", "tag": "error", "newline": True})
                return
            cache_root = self._board_workspace_dir()
            # Ensure platformio.ini and build directories exist before invoking PlatformIO!
            if not (cache_root / "platformio.ini").is_file():
                self._generate_platformio_ini(cache_root)
            (cache_root / ".pio" / "build" / "mcu_env").mkdir(parents=True, exist_ok=True)
            (cache_root / ".pio" / "libdeps" / "mcu_env").mkdir(parents=True, exist_ok=True)

            jobs = self._get_jobs()
            cmd = pio_cmd + ["run", *PLATFORMIO_RUN_OPTIONS, "-e", "mcu_env", "-t", "nobuild", "-t", "upload",
                             "-j", str(jobs), "--upload-port", port]

            creation_flags = (
                (subprocess.CREATE_NO_WINDOW | 0x00004000) if sys.platform == "win32" else 0
            )
            startupinfo = None
            if sys.platform == "win32":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
                startupinfo.wShowWindow = 0

            core_dir, launch_env = self._platformio_build_environment(jobs)
            (core_dir / ".tmp").mkdir(parents=True, exist_ok=True)

            # Synchronize esptool connect behavior via cache_root and env vars (ESP only)
            if is_esp:
                reset_mode = "usb-reset" if self._is_native_usb_port(port) else "default-reset"
                esptool_cfg_path = self._write_esptool_connect_config(cache_root, _MAX_CONNECT_RETRIES, reset_mode)
                if esptool_cfg_path:
                    launch_env["ESPTOOL_CFGFILE"] = esptool_cfg_path
                launch_env["ESPTOOL_CONNECT_ATTEMPTS"] = str(_MAX_CONNECT_RETRIES)
                if self._monitor_restarts_upload(port, binfo):
                    launch_env["MCU_FLASHER_ESPTOOL_AFTER"] = "no-reset"
                if self._flavour_settings(binfo)["erase_all"]:
                    launch_env["MCU_FLASHER_ESPTOOL_ERASE_ALL"] = "1"

            if is_avr and not (Path(core_dir) / "packages/tool-avrdude/package.json").is_file():
                from src.modules.offline_runtime import bootstrap_instruction
                raise RuntimeError(bootstrap_instruction("AVR upload tool tool-avrdude is missing"))

            compiler_cwd = cache_root
            if sys.platform == "win32":
                compiler_cwd = _HOST_RUNTIME.compiler_working_directory(cache_root)
            self._active_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                creationflags=creation_flags,
                startupinfo=startupinfo,
                cwd=str(compiler_cwd),
                env=launch_env,
            )
            from main.core.connection_loss import SerialConnectionGuard
            connection_guard = SerialConnectionGuard(self, self._active_process, port, binfo)

            # ── Chip-info capture from esptool output ───────────────
            _chip_info: dict[str, str] = {}
            _chip_info_shown = [probed_ok]
            _connected_bar_flipped = [False]
            _connect_failed_flipped = [False]
            _flash_image_count = [0]
            _hash_verified_count = [0]
            _current_phase = ["Preparing"]
            _connection_started = [False]
            _chip_stopped_responding = [False]
            _target_mismatch = [None]
            _pending_pre_box: list[tuple[str, str]] = []

            def _buffered_append(text: str, tag: str = "dim"):
                """Buffer pre-connection metadata so it only prints after connection succeeds."""
                if not is_esp or _chip_info_shown[0] or _connected_bar_flipped[0]:
                    self.emit("console:log", {"text": text, "tag": tag, "newline": True})
                else:
                    if not any(t == text for t, _ in _pending_pre_box):
                        _pending_pre_box.append((text, tag))

            def _maybe_show_chip_info_box(force: bool = False):
                """Render the boxed chip-info panel once all fields are in."""
                if _chip_info_shown[0]:
                    return
                model = _chip_info.get("Chip Model") or (board_name if force else None)
                if model or force:
                    display_model = model or board_name
                    if _chip_info.get("Features"):
                        try:
                            _chip_info["Features"] = _enrich_chip_features(
                                display_model, _chip_info["Features"]
                            )
                        except Exception:
                            pass
                    # Only what the chip reported: a catalog flash size is not this board's.
                    _chip_info_shown[0] = True
                    fields = list(_chip_info.items())
                    self._print_chip_info_box(display_model, fields)
                    _pending_pre_box.clear()

            def _flip_to_connected_bar():
                """Re-render the last progress line as a green 'Connected' bar."""
                if is_esp and not _connected_bar_flipped[0]:
                    _connected_bar_flipped[0] = True
                    _current_phase[0] = "Connected"
                    self._append_connecting_progress(
                        _connect_retry[0], _MAX_CONNECT_RETRIES, connected=True
                    )
                    self._append_upload_boot_hint(
                        ("  Bootloader synced — you may release the BOOT button now."
                         if _connect_retry[0] > 1 else "  Bootloader synced."),
                        "success",
                    )

            def _flip_to_failed_bar():
                """Retire live connection rows once, keeping the actual failure reason."""
                if is_esp and not _connect_failed_flipped[0] and (
                        not _connected_bar_flipped[0] or _target_mismatch[0]):
                    _connect_failed_flipped[0] = True
                    mismatch = _target_mismatch[0]
                    self._finish_upload_connection_status(
                        reason="Board mismatch" if mismatch else "",
                        hint=(
                            f"  Detected {mismatch[0]}; selected target is {mismatch[1]}. "
                            "Select the matching board in Controls, then upload again."
                            if mismatch else ""
                        ),
                    )

            _fallback_upload_state = self._new_upload_progress_state()

            def _stop_cancellable_upload() -> None:
                if (
                    self._current_op_phase not in ("flashing", "writing", "resetting", "erasing")
                    and self.active_operation not in ("flash", "reset")
                ):
                    self._kill_active_process_tree()

            def _report_upload_silence(seconds: int) -> None:
                self.emit("console:log", {
                    "text": f"  PlatformIO upload has not emitted output for {seconds} seconds; waiting for the device or programmer.",
                    "tag": "dim",
                    "replace_pattern": r"PlatformIO upload has not emitted output for \d+ seconds",
                    "newline": True,
                })

            for line in _iter_process_output(
                self._active_process,
                lambda: bool(self._stop_requested),
                _stop_cancellable_upload,
                _report_upload_silence,
                on_poll=connection_guard.poll,
            ):
                line_clean = line.rstrip("\r\n")
                if not line_clean:
                    continue
                low = line_clean.lower()
                _stripped = line_clean.strip()
                if is_esp and (mismatch := self._esptool_chip_mismatch(line_clean)):
                    _target_mismatch[0] = mismatch
                    _flip_to_failed_bar()
                    self.emit("console:log", {"text": f"  {_stripped}", "tag": "error", "newline": True})
                    continue
                upload_line_action, verdict = _classify_platformio_upload_line(line_clean)
                if upload_line_action == "outcome":
                    if verdict == "SUCCESS":
                        continue  # The Upload Summary reports the result and its time.
                    self.emit("console:log", {"text": f"  {line_clean.strip()}", "tag": "error", "newline": True})
                    continue
                if upload_line_action == "suppress":
                    continue

                if not is_esp:
                    if upload_log.consume(line_clean):
                        continue
                    # Recognized programmer records are formatted above. Keep
                    # every diagnostic and unfamiliar line, including AVR output.
                    tag = "error" if re.search(
                        r"\b(error|failed|failure|exception|timed?\s*out|cannot|can't)\b", low
                    ) else "warning" if "warning" in low else "dim"
                    self.emit("console:log", {"text": f"  {line_clean}", "tag": tag, "newline": True})
                    continue

                # ── Chip-info capture from esptool ──────────────────
                if is_esp:
                    m = re.search(r'chip (?:is|type)\s*:?\s+(.+)$', line_clean, re.IGNORECASE)
                    if m:
                        _chip_info["Chip Model"] = m.group(1).strip()
                    m = re.search(r'features\s*:\s*(.+)$', line_clean, re.IGNORECASE)
                    if m:
                        _chip_info["Features"] = m.group(1).strip()
                    m = re.search(r'crystal (?:is|frequency)\s*:?\s+(.+)$', line_clean, re.IGNORECASE)
                    if m:
                        _chip_info["Crystal"] = m.group(1).strip()
                    m = re.search(r'^\s*mac\s*:\s*(.+)$', line_clean, re.IGNORECASE)
                    if m:
                        _chip_info["MAC Address"] = m.group(1).strip()
                    m = re.search(r'(?:auto-detected\s+)?flash size\s*:\s*(.+)$', line_clean, re.IGNORECASE)
                    if m:
                        _chip_info["Flash Size"] = m.group(1).strip()

                # ── Multi-partition upload progress parsing ─────────
                if is_esp and self._consume_esptool_upload_progress(
                    _fallback_upload_state, line_clean,
                    before_progress=_flip_to_connected_bar,
                    phase_callback=lambda ph: _current_phase.__setitem__(0, ph)
                ):
                    continue

                # ── Parse esptool write progress (standalone fallback) ─
                parsed = _parse_esptool_write_progress(line_clean)
                if parsed:
                    pct = float(parsed.get("percent", 0.0))
                    written = parsed.get("written", "")
                    total = parsed.get("total", "")

                    # Advance to Writing phase
                    if _current_phase[0] in ("Connecting", "Connected", "Erasing"):
                        _current_phase[0] = "Writing"
                        _flip_to_connected_bar()
                        _maybe_show_chip_info_box()

                    addr_str = str(parsed.get("address", "")).lower()
                    try:
                        int_addr = int(addr_str, 16)
                    except Exception:
                        int_addr = -1

                    if int_addr < 0x8000:
                        part_label = "Bootloader"
                    elif int_addr < 0x9000:
                        part_label = "Partitions"
                    elif int_addr < 0x10000:
                        part_label = "Boot App"
                    else:
                        part_label = "Firmware"

                    # Build in-place progress bar
                    bar_width = 30
                    filled = int(pct / 100.0 * bar_width)
                    bar = "▰" * filled + "▱" * max(0, bar_width - filled)
                    icon = "" if pct >= 100.0 else ""
                    size_label = f" | {written}/{total}" if written and total else ""
                    progress_text = f"  {icon} Flashing {part_label} [ {bar} ] | {pct:5.1f}%{size_label}"
                    self.emit("console:log", {
                        "text": progress_text,
                        "tag": "success" if pct >= 100.0 else "info",
                        "replace_pattern": rf"(?:Flashing)\s+{re.escape(part_label)}\s*\[",
                        "newline": True
                    })
                    self.emit("console:progress", {"action": "Uploading"})
                    continue

                # ── Track mid-write communication failures ───────────
                if "the chip stopped responding" in low or "stopiteration" in low:
                    _chip_stopped_responding[0] = True

                # ── Upload protocol noise (suppress but capture phase) ──
                _NOISE = (
                    "auto-detected:", "uploading stub", "running stub", "stub running",
                    "stub flasher running", "connected to", "staying in bootloader",
                    "changing baud", "compressed", "leaving...",
                    "warning: espcomm", "esptool.py v", "esptool v", "serial port",
                    "v2.", "v3.", "v4.", "v5.", "loaded custom configuration",
                )
                if any(n in low for n in _NOISE):
                    # Detect start of connection when esptool opens the port
                    if not is_avr and not _connection_started[0]:
                        if "serial port" in low or "esptool" in low:
                            _connection_started[0] = True
                            _current_phase[0] = "Connecting"
                    # Advance phase only on genuine stub sync
                    if any(t in low for t in ("stub running", "running stub", "uploading stub", "stub flasher running", "connected to")):
                        _flip_to_connected_bar()
                        _maybe_show_chip_info_box()
                    elif "erasing" in low or "erase" in low:
                        if _current_phase[0] in ("Connecting", "Connected"):
                            _current_phase[0] = "Erasing"
                            _flip_to_connected_bar()
                            _maybe_show_chip_info_box()
                    elif "leaving" in low or "hard reset" in low:
                        _current_phase[0] = "Resetting"
                    continue

                # ── Suppress chip-info lines already captured ───────
                if not is_avr and any(kw in low for kw in ("chip is", "chip type:", "features:", "crystal is", "crystal frequency:", "mac:")):
                    continue

                # ── Connection lines ────────────────────────────────
                if "connecting" in low and not is_avr:
                    _connection_started[0] = True
                    _current_phase[0] = "Connecting"
                    continue

                # ── Erasing ─────────────────────────────────────────
                if "erasing" in low:
                    if _current_phase[0] in ("Connecting", "Connected"):
                        _flip_to_connected_bar()
                        _maybe_show_chip_info_box()
                    _current_phase[0] = "Erasing"
                    self.emit("console:log", {"text": f"  {line_clean.strip()}", "tag": "info", "newline": True})
                    continue

                # ── Writing / Wrote ─────────────────────────────────
                if "writing at" in low:
                    _current_phase[0] = "Writing"
                    continue  # Handled by _parse_esptool_write_progress above
                if "wrote" in low:
                    _current_phase[0] = "Writing"
                    self.emit("console:log", {"text": f"  {line_clean.strip()}", "tag": "success", "newline": True})
                    continue

                # ── Verifying ───────────────────────────────────────
                if "hash of data verified" in low:
                    _current_phase[0] = "Verifying"
                    continue
                if "verifying" in low:
                    _current_phase[0] = "Verifying"
                    self.emit("console:log", {"text": f"  {line_clean.strip()}", "tag": "success", "newline": True})
                    continue

                # ── Hard resetting ──────────────────────────────────
                if "hard resetting" in low:
                    uploader_restarted = True
                    _current_phase[0] = "Resetting"
                    self.emit("console:log", {"text": f"  {line_clean.strip()}", "tag": "success", "newline": True})
                    continue

                # ── Creating image ──────────────────────────────────
                if "creating" in low and "image" in low and "created" not in low:
                    chip_match = re.search(r'creating (\w+) image', low)
                    chip_name = chip_match.group(1).upper() if chip_match else "MCU"
                    self.emit("console:log", {"text": f"  Creating {chip_name} image...", "tag": "info", "newline": True})
                    continue

                # ── Successfully created image ──────────────────────
                if "successfully created" in low and "image" in low:
                    chip_match = re.search(r'successfully created (\w+) image', low)
                    chip_name = chip_match.group(1).upper() if chip_match else "MCU"
                    _flash_image_count[0] += 1
                    label = "Bootloader" if _flash_image_count[0] == 1 else "Application"
                    self.emit("console:log", {"text": f"  Successfully created {chip_name} image ({label})", "tag": "success", "newline": True})
                    continue

                # ── Suppress RAM/Flash during upload (already logged during compile) ─
                if "ram:" in low or "flash:" in low:
                    continue

                # ── Suppress upload protocol config boilerplate ──────
                if re.match(r"\s*(configuring upload protocol|available:|current:|debug:)", low):
                    continue

                # ── Suppress esptool flash setup / erase boilerplate ─
                if any(kw in low for kw in (
                    "using manually specified:", "uploading .pio", "looking for upload port",
                    "configuring flash size", "flash will be erased from", "changed.",
                    "sha digest in image updated"
                )):
                    continue

                # ── Suppress raw Python traceback frames from esptool exceptions ────
                if (
                    "traceback (most recent call last)" in low
                    or ('file "' in low and "esptool" in low)
                    or "stopiteration" in low
                    or _stripped.startswith("~~~")
                    or _stripped.startswith("^^^")
                    or _stripped.startswith("...<")
                ):
                    continue

                # ── Error / failure lines ───────────────────────────
                if "error" in low or "failed" in low:
                    _flip_to_failed_bar()
                    self.emit("console:log", {"text": f"  {line_clean.strip()}", "tag": "error", "newline": True})
                    continue

                # ── Warning lines ───────────────────────────────────
                if "warning" in low:
                    self.emit("console:log", {"text": f"  {line_clean.strip()}", "tag": "warning", "newline": True})
                    continue

                # ── Fallthrough: print generic info ─────────────────
                self.emit("console:log", {"text": f"  {line_clean}", "tag": "dim", "newline": True})

            self._active_process.stdout.close()
            rc = connection_guard.wait()
            upload_duration = round(time.time() - upload_start, 2)

            if rc == 0:
                if is_esp:  # data/ before the restart, which attaches the Serial Monitor to the port.
                    self._send_web_bundle(
                        port, binfo, platform_str, cache_root / ".pio" / "build" / "mcu_env",
                        reset_after=uploader_restarted,
                        uploadfs=lambda: self._upload_web_bundle(pio_cmd, port, launch_env, compiler_cwd,
                                                                 creation_flags, startupinfo))
                restart = ("Hard reset by esptool (RTS)" if uploader_restarted
                           else self._require_board_restart(port, board_name, binfo, sketch_firmware=True))
                _flip_to_connected_bar()
                # Show chip-info box if not shown yet (e.g. AVR boards or unprobed chips)
                if is_esp and not _chip_info_shown[0]:
                    _maybe_show_chip_info_box(force=True)
                upload_log.finish(True, upload_duration, restart=restart)

                self.emit("console:progress", {"action": "Completed"})
                self.emit("notification", {"title": "Upload Succeeded", "message": f"Successfully flashed to {port} ({upload_duration}s)", "type": "success"})

            elif self._stop_requested:
                _pending_pre_box.clear()
                self._finish_upload_connection_status(stopped=True)
                self.emit("console:log", {"text": "", "newline": True})
                self.emit("console:log", {"text": "  ■ Upload stopped by user.", "tag": "warning", "newline": True})
            else:
                _pending_pre_box.clear()

                # Check if it was a connection failure
                if _target_mismatch[0]:
                    _flip_to_failed_bar()
                elif is_esp and not _connected_bar_flipped[0]:
                    _flip_to_failed_bar()
                    self.emit("console:log", {
                        "text": "  Safe state: Existing firmware on your MCU was NOT erased or modified.",
                        "tag": "success",
                        "newline": True,
                    })
                    platform_str = str(binfo.get("platform", "")).lower()
                    if platform_str == "espressif8266":
                        self.emit("console:log", {"text": "  ESP8266: hold BOOT/GPIO0 LOW, press RESET/EN, then release BOOT after Connected.", "tag": "info", "newline": True})
                    else:
                        self.emit("console:log", {
                            "text": "  Manual Bootloader Mode (ESP32 Dev Module):",
                            "tag": "warning",
                            "newline": True,
                        })
                        self.emit("console:log", {
                            "text": "     1. Press and HOLD the physical 'BOOT' button on your ESP32 board.",
                            "tag": "info",
                            "newline": True,
                        })
                        self.emit("console:log", {
                            "text": "     2. Click 'Upload' in MCU Flasher while holding 'BOOT'.",
                            "tag": "info",
                            "newline": True,
                        })
                        self.emit("console:log", {
                            "text": "     3. Release 'BOOT' as soon as 'Bootloader synced' appears in console.",
                            "tag": "info",
                            "newline": True,
                        })
                    self.emit("console:log", {"text": "  Or: unplug & replug the USB cable, then try again.", "tag": "info", "newline": True})
                elif is_avr:
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {
                        "text": "  Arduino UNO does not have a BOOT button. Press the physical RESET button on the board once if the bootloader did not respond, then retry.",
                        "tag": "info",
                        "newline": True,
                    })
                elif _chip_stopped_responding[0]:
                    self.emit("console:log", {"text": "", "newline": True})
                    self.emit("console:log", {
                        "text": "  The MCU stopped responding mid-flash (UART communication loss or power droop):",
                        "tag": "warning",
                        "newline": True,
                    })
                    self.emit("console:log", {
                        "text": f"    1. Lower Upload Speed: Switch from {upload_speed} to '115200' in the top toolbar.",
                        "tag": "info",
                        "newline": True,
                    })
                    self.emit("console:log", {
                        "text": "    2. Use Direct USB Port: Connect directly to PC motherboard USB (avoid hubs/front ports).",
                        "tag": "info",
                        "newline": True,
                    })
                    self.emit("console:log", {
                        "text": "    3. Reconnect Board: Unplug and reconnect the USB cable, then retry upload.",
                        "tag": "info",
                        "newline": True,
                    })

                self.emit("console:log", {"text": f"  Upload FAILED after {upload_duration}s (exit code {rc})", "tag": "error", "newline": True})
                self.emit("console:log", {
                    "text": "  Compiled output and board caches were preserved; upload failures do not require Clean.",
                    "tag": "info",
                    "newline": True
                })
                self.emit("notification", {"title": "Upload Failed", "message": f"Upload failed with exit code {rc}", "type": "error"})

        except Exception as e:
            self._finish_upload_connection_status(stopped=bool(self._stop_requested))
            self.emit("console:log", {"text": f"Upload error: {e}", "tag": "error", "newline": True})
            self.emit("notification", {"title": "Restart Failed" if self._restart_failed else "Upload Failed",
                      "message": str(e), "type": "error"})
        finally:
            process = getattr(self, "_active_process", None)
            if process is not None and process.poll() is None:
                connection_guard.finish() if connection_guard is not None else process.wait()
            if connection_guard is not None:
                connection_guard.close()
            self._active_process = None
            if rc != 0:
                self._finish_upload_connection_status(stopped=bool(self._stop_requested))
            try:
                if cache_root and (cache_root / "esptool.cfg").exists():
                    (cache_root / "esptool.cfg").unlink(missing_ok=True)
            except Exception:
                pass
            self.is_busy = False
            self.active_operation = None
            self._current_op_phase = None
            is_success = rc == 0 and not self._restart_failed
            self.emit("operation:phase", {
                "phase": "idle",
                "is_busy": False,
                "op": "upload",
                "success": is_success,
                "firmware_written": rc == 0,
            })
            self.emit("window:closable", {"closable": True})
            if (rc == 0 or was_monitoring) and not getattr(self, "_operation_connection_loss", ""):
                if not getattr(self, "serial_running", False):
                    time.sleep(0.5)
                self._start_serial_monitor()

    # ──────────────────────────────────────────────────────────
    # JS-RPC: RESETS & CACHE ACTIONS
    # ──────────────────────────────────────────────────────────
    def reset_mcu(self):
        """Perform a hardware reboot of the connected microcontroller via DTR/RTS without dropping the serial monitor."""
        if self.is_busy and self.active_operation != "compile":
            self.emit("serial:log", {"text": "--- Cannot reset MCU: Operation currently in progress. ---", "tag": "warning", "newline": True})
            return
        if not self._check_target("Reset", usb=True, log_event="serial:log"):
            return
        if str(self._resolve_board_info().get("platform", "")).lower() not in {
            "atmelavr", "espressif32", "espressif8266", "ststm32", "raspberrypi", "ch32v", "samd",
        }:
            self.emit("serial:log", {"text": "No serial reset sequence is defined for this board. Use its physical reset button or programmer.", "tag": "warning", "newline": True})
            return

        cfg = load_gui_config()
        if getattr(self, "clear_serial_on_action", cfg.get("clear_serial_on_action", True)):
            self.clear_serial_output()

        if not self.current_port:
            self.emit("serial:log", {"text": "--- Cannot reset MCU: No COM port selected. ---", "tag": "error", "newline": True})
            return

        requested_board, requested_port = self.current_board, self.current_port
        requested_project = getattr(self, "sketch_dir_path", None)

        def target_unchanged():
            return (self.current_board == requested_board and self.current_port == requested_port
                    and getattr(self, "sketch_dir_path", None) == requested_project
                    and not (self.is_busy and self.active_operation != "compile"))

        def _worker():
            try:
                if not target_unchanged():
                    return
                self.emit("console:progress", {"action": "Resetting MCU"})
                binfo = self._resolve_board_info(requested_board)
                family = self._serial_reset_family(binfo.get("platform", ""))
                before = f"--- Triggering pin reset (DTR/RTS) on {requested_port}... ---"
                after = "--- Pin reset (DTR/RTS) completed successfully ---"
                result = self._reset_on_live_monitor(requested_port, family, before=before, after=after,
                                                     target_unchanged=target_unchanged)
                if result is None and target_unchanged():
                    # Attach the monitor first, so the boot output it causes is shown.
                    self._start_serial_monitor()
                    result = self._reset_on_live_monitor(requested_port, family, before=before, after=after,
                                                         target_unchanged=target_unchanged)
                if result is None and target_unchanged():
                    # The monitor cannot hold this port: one short passive open.
                    # Never a 1200-baud touch, which starts USB bootloaders instead.
                    self.emit("serial:log", {"text": before, "tag": "info", "newline": True})
                    try:
                        from main.core.monitor_connection import open_passive_serial
                        with self._serial_lock:
                            if not target_unchanged():
                                return
                            with open_passive_serial(serial.Serial, requested_port,
                                                     self.current_baud or 115200, timeout=0.1) as conn:
                                self.emit("port:reset", {"port": str(getattr(conn, "port", "") or "")})  # The status mark blinks red.
                                self._run_reset_waveform(conn, family)
                        self.emit("serial:log", {"text": after, "tag": "success", "newline": True})
                    except Exception as e:
                        self.emit("serial:log", {
                            "text": f"--- Could not complete Reset(DTR/RTS): {e} ---",
                            "tag": "error",
                            "newline": True,
                        })
                    finally:
                        if target_unchanged():
                            self._start_serial_monitor()
            finally:
                self.emit("console:progress", {"action": "Completed"})

        threading.Thread(target=_worker, name="MCU_ResetPulse", daemon=True).start()

    def build_micropython_firmware(self, *, flash=False, erase=False):
        if self.is_micropython:
            from main.core.micropython_backend import start
            start(self, "flash" if flash else "firmware", erase=erase)

    def _start_reset_worker(self, kind, worker):
        """Reserve the operation before dispatch, including early failure cleanup."""
        if self.is_busy or self.active_operation or self._operation_worker_alive():
            return False
        self.is_busy = True
        self.active_operation = "reset"
        self._active_reset_kind = kind
        self._current_op_phase = "resetting"
        self._begin_operation_session()
        reset_session = self._op_session_id
        self.emit("operation:phase", {"phase": "reset", "is_busy": True, "can_stop": False, "op": kind + "_reset"})
        self.emit("window:closable", {"closable": False})

        def run():
            try:
                with package_store_lease(package_core_directory(),
                                         root=getattr(self, "_package_event_root", None)):
                    worker()
            except Exception as exc:
                self.emit("console:log", {"text": f"Reset failed: {exc}", "tag": "error", "newline": True})
            finally:
                if self.active_operation == "reset" and self._op_session_id == reset_session:
                    self._active_reset_kind = None
                    self._active_process = None
                    self.is_busy = False
                    self.active_operation = None
                    self._current_op_phase = None
                    self.emit("operation:phase", {"phase": "idle", "is_busy": False, "op": kind + "_reset", "success": False})
                    self.emit("window:closable", {"closable": True})
                    self.emit("console:progress", {"action": "Failed"})

        try:
            self._operation_worker = threading.Thread(target=run, name="MCU_" + kind.title() + "Reset", daemon=True)
            self._operation_worker.start()
        except Exception as exc:
            self._operation_worker = None
            self.is_busy = False
            self.active_operation = None
            self._active_reset_kind = None
            self._current_op_phase = None
            self.emit("operation:phase", {"phase": "idle", "is_busy": False, "op": kind + "_reset", "success": False})
            self.emit("window:closable", {"closable": True})
            self.emit("console:log", {"text": f"Cannot start reset: {exc}", "tag": "error", "newline": True})
            return False
        return True

    def hard_reset(self, erase_flash: bool = False):
        """Perform a board-specific hard reset."""
        if self.is_busy or self.active_operation:
            self.emit("console:log", {"text": "Busy — wait for the current operation before resetting.", "tag": "warning", "newline": True})
            return
        if not self._check_target("Hard reset", usb=True):
            return
        if self.is_micropython:
            if not self.current_port:
                self.emit("console:log", {"text": "Select the board's USB port to hard reset it.",
                                          "tag": "warning", "newline": True})
                return
            return self.build_micropython_firmware(flash=True, erase=True)

        cfg = load_gui_config()
        if getattr(self, "clear_console_on_action", cfg.get("clear_console_on_action", True)):
            self.emit("console:clear", None)
        if getattr(self, "clear_serial_on_action", cfg.get("clear_serial_on_action", True)):
            self.clear_serial_output()

        if not self.current_board:
            self.emit("console:log", {"text": "Hard Reset error: No board selected.", "tag": "error", "newline": True})
            return
        if not self.current_port:
            self.emit("console:log", {"text": "Hard Reset error: No COM port selected.", "tag": "error", "newline": True})
            return

        port, board_name = self.current_port, self.current_board
        binfo = dict(self._resolve_board_info(board_name))
        caps = board_reset_capabilities(binfo.get("platform"), binfo.get("board"), board_name, binfo.get("framework"))
        if not caps["hard_reset_ui"]:
            self.emit("console:log", {"text": "Hard Reset is unavailable for this target.", "tag": "error", "newline": True})
            return False

        def _worker():
            plat = str(binfo.get("platform", "")).lower()

            if sys.platform != "win32":
                from main.platforms.ubuntu_esptool import subcommand

            owner_pid = port_occupied_owner(port)
            if owner_pid:
                self.emit("console:log", {
                    "text": f"  Hard reset blocked: Port '{port}' is in use by another window (PID {owner_pid}).",
                    "tag": "warning",
                    "newline": True,
                })
                return

            reset_cache_lock = _try_acquire_reset_cache_lock()
            if reset_cache_lock is None:
                self.emit("console:log", {
                    "text": "  Hard Reset blocked: another window is using the shared reset cache.",
                    "tag": "warning",
                    "newline": True,
                })
                return

            self.emit("console:progress", {"action": "Resetting"})
            was_monitoring = getattr(self, "_serial_thread", None) is not None
            hard_reset_success = False

            try:
                self._stop_serial_monitor()
                time.sleep(0.5)
                reset_caps = board_reset_capabilities(
                    plat, binfo.get("board", ""), board_name, binfo.get("framework", "")
                )
                reset_strategy = reset_caps.get("hard_strategy")

                self.emit("console:log", {"text": "", "newline": True})
                self.emit("console:log", {"text": "=" * 50, "tag": "header", "newline": True})
                header_title = (
                    "  ERASING ESP8266 FLASH (Hard Reset)"
                    if reset_strategy == "esp8266_erase"
                    else "  BURNING BOOTLOADER / FULL RECOVERY (Hard Reset)"
                )
                self.emit("console:log", {"text": header_title, "tag": "header", "newline": True})
                self.emit("console:log", {"text": "=" * 50, "tag": "header", "newline": True})
                self.emit("console:log", {"text": f"  Port  : {port}", "tag": "info", "newline": True})
                self.emit("console:log", {"text": f"  Board : {board_name}", "tag": "dim", "newline": True})
                self.emit("console:log", {"text": "", "newline": True})

                if reset_strategy == "avr_bootloader":
                    self._check_write_connection(port, binfo)
                    pio_path = find_pio_executable()
                    if not pio_path:
                        pio_path = find_pio_executable()
                    if not pio_path:
                        self.emit("console:log", {"text": "  PlatformIO is unavailable.", "tag": "error", "newline": True})
                        return
                    cache_root, _ = self._prepare_reset_project(board_name, binfo)
                    jobs = self._get_jobs()
                    cmd = pio_path + [
                        "run", *PLATFORMIO_RUN_OPTIONS, "-e", "mcu_flash", "-t", "bootloader",
                        "-j", str(jobs),
                        "--upload-port", port,
                    ]
                    self.emit("console:progress", {"action": "Burning bootloader"})
                    _, launch_env = self._platformio_build_environment(jobs)

                    proc = subprocess.Popen(
                        cmd,
                        cwd=str(cache_root),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        bufsize=1,
                        encoding="utf-8",
                        errors="replace",
                        env=launch_env,
                        **_HOST_RUNTIME.process_options(priority=True, session=True),
                    )
                    self._active_process = proc
                    if proc.stdout:
                        for line in self._iter_hardware_output(proc, port, binfo):
                            stripped = line.rstrip()
                            if stripped:
                                tag = "error" if "error" in stripped.lower() or "failed" in stripped.lower() else "normal"
                                self.emit("console:log", {"text": f"  {stripped}", "tag": tag, "newline": True})
                    proc.wait()
                    self._active_process = None
                    if proc.returncode != 0:
                        self.emit("console:log", {"text": f"  Bootloader burn failed with code {proc.returncode}.", "tag": "error", "newline": True})
                        return
                    time.sleep(0.25)
                    self._require_board_restart(port, board_name, binfo)
                    self.emit("console:log", {"text": "  Bootloader burn completed successfully.", "tag": "success", "newline": True})
                    self.emit("notification", {"title": "Hard Reset Complete", "message": "Bootloader burned successfully.", "type": "success"})
                    hard_reset_success = True
                    return

                elif reset_strategy == "esp8266_erase":
                    self._check_write_connection(port, binfo)
                    self.emit("console:progress", {"action": "Erasing flash"})
                    erase_cmd = self._get_esptool_cmd() + [
                        "--chip", "esp8266",
                        "--port", port,
                        "--baud", "115200",
                        "--before", "default-reset",
                        "--after", "no-reset",
                        "--connect-attempts", "30",
                        subcommand("erase_flash") if sys.platform != "win32" else "erase_flash",
                    ]
                    launch_env = os.environ.copy()
                    erase_cfg_path = self._write_esptool_connect_config(
                        get_project_build_cache_root(self.sketch_dir_path), 30
                    )
                    if erase_cfg_path:
                        launch_env["ESPTOOL_CFGFILE"] = erase_cfg_path
                    proc = subprocess.Popen(
                        erase_cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        bufsize=1,
                        encoding="utf-8",
                        errors="replace",
                        env=launch_env,
                        **_HOST_RUNTIME.process_options(priority=True, session=True),
                    )
                    self._active_process = proc
                    connected = False
                    connection_step = None
                    if proc.stdout:
                        for raw in self._iter_hardware_output(proc, port, binfo):
                            line = raw.strip()
                            if not line:
                                continue
                            low = line.lower()
                            if low.startswith("connecting"):
                                connection_step = max(connection_step or 0, line.count("."))
                                self._emit_boot_connection_progress(connection_step)
                                continue
                            if "connected to " in low or "chip is" in low:
                                if not connected:
                                    connected = True
                                    if connection_step is not None:
                                        self._emit_boot_connection_progress(connection_step, connected=True)
                            if "erasing flash" in low:
                                self.emit("console:log", {"text": "  Erasing entire ESP8266 flash memory...", "tag": "warning", "newline": True})
                            elif "erased successfully" in low:
                                self.emit("console:log", {"text": "  Flash memory erased successfully.", "tag": "success", "newline": True})
                            elif any(k in low for k in ("error", "failed", "fatal")):
                                self.emit("console:log", {"text": f"  {line}", "tag": "error", "newline": True})
                    proc.wait()
                    self._active_process = None
                    if proc.returncode != 0:
                        if connection_step is not None and not connected:
                            self._emit_boot_connection_progress(connection_step, failed=True)
                        self.emit("console:log", {"text": f"  ESP8266 flash erase failed (exit code {proc.returncode}).", "tag": "error", "newline": True})
                        return
                    self.emit("console:log", {"text": "  ESP8266 full flash erase completed successfully.", "tag": "success", "newline": True})
                    time.sleep(0.75)
                    self._require_board_restart(port, board_name, binfo)
                    self.emit("notification", {"title": "Hard Reset Complete", "message": "ESP8266 flash erased successfully.", "type": "success"})
                    hard_reset_success = True
                    return

                elif reset_strategy == "esp32_recovery":
                    images, error = self._locate_hard_reset_recovery_images(board_name, binfo)
                    if images is None:
                        images, error = self._build_hard_reset_recovery_images(board_name, binfo)
                    if images is None:
                        raise RuntimeError(error or "Recovery preparation failed; flash was not erased.")
                    boot_app0 = self._locate_esp32_boot_app0()
                    if boot_app0 is None or not Path(boot_app0).is_file():
                        raise RuntimeError("boot_app0.bin is unavailable; flash was not erased.")
                    chip, boot_address = self._esptool_target(board_name, binfo)
                    if not chip or boot_address is None:
                        raise RuntimeError("Cannot determine exact chip/bootloader address; flash was not erased.")
                    recovery_bins = dict(images, platform="espressif32", boot_app0=boot_app0,
                                         bootloader_addr=boot_address, recovery_only=True,
                                         board_name=board_name, board_info=binfo,
                                         upload_speed=getattr(self, "upload_speed", "460800"))
                    is_native = bool(self._is_native_usb_port(port))
                    before_reset = "usb-reset" if is_native else "default-reset"
                    if is_native:
                        self.emit("console:log", {"text": "  Native USB detected — using usb-reset strategy.", "tag": "dim", "newline": True})
                    target_mcu, _ = self._esptool_target(board_name, binfo)
                    target_mcu = target_mcu or "esp32"
                    baud_rate = getattr(self, "upload_speed", "460800") or "460800"
                    self._check_write_connection(port, binfo)
                    erase_cmd = self._get_esptool_cmd() + [
                        "--chip", target_mcu,
                        "--port", port,
                        "--baud", str(baud_rate),
                        "--before", before_reset,
                        "--after", "no-reset",
                        "--connect-attempts", "30",
                        subcommand("erase_flash") if sys.platform != "win32" else "erase_flash",
                    ]

                    launch_env = os.environ.copy()
                    erase_cfg_path = self._write_esptool_connect_config(
                        get_project_build_cache_root(self.sketch_dir_path), 30
                    )
                    if erase_cfg_path:
                        launch_env["ESPTOOL_CFGFILE"] = erase_cfg_path
                    proc = subprocess.Popen(
                        erase_cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        bufsize=1,
                        encoding="utf-8",
                        errors="replace",
                        env=launch_env,
                        **_HOST_RUNTIME.process_options(priority=True, session=True),
                    )
                    self._active_process = proc

                    connected = False
                    connection_step = None
                    erase_started = False
                    erase_completed = False

                    def _handle_line(line: str):
                        nonlocal connected, erase_started, erase_completed, connection_step
                        line = line.strip()
                        if not line:
                            return
                        low = line.lower()
                        if low.startswith("connecting"):
                            if connection_step is None:
                                self.emit("console:progress", {"action": "Connecting to ESP32"})
                            connection_step = max(connection_step or 0, line.count("."))
                            self._emit_boot_connection_progress(connection_step)
                            return
                        if "connected to " in low or "uploading stub" in low or "stub flasher running" in low:
                            if not connected:
                                connected = True
                                if connection_step is not None:
                                    self._emit_boot_connection_progress(connection_step, connected=True)
                        if "erasing flash" in low or "chip erase" in low:
                            erase_started = True
                            self.emit("console:progress", {"action": "Erasing flash"})
                            self.emit("console:log", {"text": "  Erasing entire flash memory (this may take a while)...", "tag": "warning", "newline": True})
                        elif "erased successfully" in low:
                            erase_completed = True
                            self.emit("console:log", {"text": "  Flash memory erased successfully.", "tag": "success", "newline": True})
                        elif "hard resetting" in low or "hard reset" in low:
                            self.emit("console:log", {"text": "  Hard resetting via RTS pin...", "tag": "info", "newline": True})
                        elif any(k in low for k in ("error", "failed", "fatal")):
                            self.emit("console:log", {"text": f"  {line}", "tag": "error", "newline": True})
                        else:
                            self.emit("console:log", {"text": f"  {line}", "tag": "info", "newline": True})

                    if proc.stdout:
                        for raw_line in self._iter_hardware_output(proc, port, binfo, expected_handoff=is_native):
                            if self._stop_requested:
                                try:
                                    proc.kill()
                                except Exception:
                                    pass
                                break
                            _handle_line(raw_line)

                    proc.wait()
                    self._active_process = None
                    if proc.returncode != 0:
                        if connection_step is not None and not connected:
                            self._emit_boot_connection_progress(connection_step, failed=True)
                        self.emit("console:log", {"text": f"  Hard Reset failed with code {proc.returncode}.", "tag": "error", "newline": True})
                        return

                    self.emit("console:log", {"text": "  ESP32 flash erased completely.", "tag": "success", "newline": True})
                    self.emit("console:progress", {"action": "Writing recovery bootloader"})
                    recovery_bins["before"] = before_reset
                    restored, error, _attempts = self._soft_reset_esptool_write(recovery_bins, port)
                    if not restored:
                        raise RuntimeError(f"Flash erased, but bootloader recovery failed: {error}")
                    self._require_board_restart(port, board_name, binfo)
                    self.emit("console:log", {"text": "  Recovery bootloader and partition metadata restored. Use Upload to install your sketch.", "tag": "success", "newline": True})
                    self.emit("notification", {"title": "Hard Reset Complete", "message": "ESP32 erased and recovery bootloader restored. Ready for a fresh upload.", "type": "success"})
                    hard_reset_success = True
                else:
                    # No hard reset strategy for this board — do NOT silently
                    # fall back to a plain pin toggle and claim "Hard Reset Complete".
                    # That cheats the user. Fail loudly so they know nothing was wiped.
                    self.emit("console:log", {
                        "text": (
                            f"  Hard Reset is not supported for board '{board_name}' "
                            f"(platform: '{plat}'). No flash was erased or modified."
                        ),
                        "tag": "error",
                        "newline": True,
                    })
                    self.emit("console:log", {
                        "text": "  Hard Reset requires an ESP32/ESP8266 or AVR board. For other boards, use Upload to push a new sketch.",
                        "tag": "info",
                        "newline": True,
                    })
                    self.emit("notification", {
                        "title": "Hard Reset Not Supported",
                        "message": f"Board '{board_name}' does not support Hard Reset (flash erase). No changes were made.",
                        "type": "warning",
                    })
                    # hard_reset_success stays False — no cheat

            except Exception as e:
                self.emit("console:log", {"text": f"Hard Reset error: {e}", "tag": "error", "newline": True})
            finally:
                _release_reset_cache_lock(reset_cache_lock)
                self._active_process = None
                self._active_reset_kind = None
                self.is_busy = False
                self.active_operation = None
                self._current_op_phase = None
                self.emit("operation:phase", {
                    "phase": "idle",
                    "is_busy": False,
                    "op": "hard_reset",
                    "success": hard_reset_success,
                })
                self.emit("window:closable", {"closable": True})
                self.emit("console:progress", {"action": "Completed" if hard_reset_success else "Failed"})
                if (hard_reset_success or was_monitoring) and not getattr(self, "_operation_connection_loss", ""):
                    time.sleep(0.5)
                    if not self.is_busy and self.current_board == board_name and self.current_port == port:
                        self._start_serial_monitor()

        return self._start_reset_worker("hard", _worker)

    def soft_reset(self):
        """Perform a soft reset by compiling and uploading the clean board-specific recovery sketch."""
        if self.is_micropython:
            return {"success": False, "error": "Use Reset in the Serial Monitor to restart the board."}
        if self.is_busy or self.active_operation:
            self.emit("console:log", {"text": "Busy — wait for the current operation before resetting.", "tag": "warning", "newline": True})
            return
        if not self._check_target("Soft reset", usb=True):
            return

        cfg = load_gui_config()
        if getattr(self, "clear_console_on_action", cfg.get("clear_console_on_action", True)):
            self.emit("console:clear", None)
        if getattr(self, "clear_serial_on_action", cfg.get("clear_serial_on_action", True)):
            self.clear_serial_output()

        if not self.current_board:
            self.emit("console:log", {"text": "Soft Reset error: No board selected.", "tag": "error", "newline": True})
            return
        binfo = dict(self._resolve_board_info(self.current_board))
        from main.core.target_profile import requires_upload_port
        needs_port = requires_upload_port(binfo)
        if needs_port and not self.current_port:
            self.emit("console:log", {"text": "Soft Reset error: No COM port selected.", "tag": "error", "newline": True})
            return

        port = self.current_port or ""
        board_name = self.current_board
        caps = board_reset_capabilities(binfo.get("platform"), binfo.get("board"), board_name, binfo.get("framework"))
        if not caps["soft_reset"]:
            self.emit("console:log", {"text": "Soft Reset requires a supported Arduino target.", "tag": "error", "newline": True})
            return False

        def _worker():

            p_platform = binfo.get("platform", "")
            is_avr = (p_platform == "atmelavr")
            is_esp = p_platform in ("espressif32", "espressif8266")

            owner_pid = port_occupied_owner(port) if port else None
            if owner_pid:
                self.emit("console:log", {
                    "text": f"  Soft reset blocked: Port '{port}' is in use by another window (PID {owner_pid}).",
                    "tag": "warning",
                    "newline": True,
                })
                return

            reset_cache_lock = _try_acquire_reset_cache_lock()
            if reset_cache_lock is None:
                self.emit("console:log", {
                    "text": "  Soft Reset blocked: another window is using the shared reset cache.",
                    "tag": "warning",
                    "newline": True,
                })
                return

            self.emit("console:progress", {"action": "Soft resetting"})
            self.emit("console:log", {"text": "", "newline": True})
            self.emit("console:log", {"text": "=" * 50, "tag": "header", "newline": True})
            self.emit("console:log", {
                "text": f"  SOFT RESET ({board_name})",
                "tag": "header",
                "newline": True
            })
            self.emit("console:log", {"text": "=" * 50, "tag": "header", "newline": True})
            port_label = port if port else "(Native Programmer Interface)"
            self.emit("console:log", {"text": f"  Port  : {port_label}", "tag": "info", "newline": True})
            self.emit("console:log", {"text": f"  Board : {board_name}", "tag": "dim", "newline": True})
            if is_esp:
                self.emit("console:log", {"text": "  Tip: On Desktop PCs, some ESP modules may need BOOT held during connection.", "tag": "dim", "newline": True})
            elif is_avr:
                self.emit("console:log", {"text": "  AVR reset/upload behavior follows the selected board and bootloader.", "tag": "dim", "newline": True})
            elif not needs_port:
                self.emit("console:log", {"text": "  Native programmer target (e.g. ST-Link / Picotool / J-Link).", "tag": "dim", "newline": True})
            self.emit("console:log", {"text": "", "newline": True})

            was_monitoring = getattr(self, "_serial_thread", None) is not None
            ok = False
            err_msg = ""

            try:
                self._stop_serial_monitor()
                time.sleep(0.4)
                project_dir, _ = self._prepare_reset_project(board_name, binfo)
                reset_cached, _ = self._reset_build_status(project_dir, board_name, binfo)
                if not reset_cached:
                    from main.core.compiled_cache import invalidate_receipt
                    invalidate_receipt(project_dir)
                    self.emit("console:log", {"text": "  Preparing this board's dedicated recovery build; other sketch builds are preserved.", "tag": "info", "newline": True})
                else:
                    self.emit("console:log", {"text": "  Verified dedicated recovery build — no recompilation needed.", "tag": "success", "newline": True})

                pio_cmd = find_pio_executable()
                if not pio_cmd:
                    pio_cmd = find_pio_executable()
                if not pio_cmd:
                    self.emit("console:log", {"text": "PlatformIO core not available for Soft Reset.", "tag": "error", "newline": True})
                    return

                jobs = self._get_jobs()
                _, launch_env = self._platformio_build_environment(jobs)

                ok = False
                err_msg = ""

                # Shared reset receipts bind the actual template and image
                # bytes, independently of any current sketch or timestamps.
                fast_bins = None
                if reset_cached and is_esp:
                    fast_bins = self._locate_soft_reset_fast_binaries(
                        project_dir, board_name, p_platform, env_name="mcu_flash",
                        build_dir=project_dir / ".pio" / "build" / "mcu_flash", skip_mtime_check=True,
                    )

                if fast_bins is not None:
                    self.emit("console:log", {"text": "  Cached build found — flashing directly with esptool (skipping PlatformIO).", "tag": "success", "newline": True})
                    self.emit("console:progress", {"action": "Flashing recovery sketch"})
                    fast_bins.update(board_name=board_name, board_info=binfo, before="usb-reset" if self._is_native_usb_port(port) else "default-reset")
                    ok, err_msg, _attempts = self._soft_reset_esptool_write(fast_bins, port)
                elif is_esp:
                    # ESP board without valid fast_bins: compile first so COM port is never touched during compilation!
                    self.emit("console:log", {"text": f"  Compiling clean recovery sketch for {board_name}...", "tag": "info", "newline": True})
                    self.emit("console:progress", {"action": "Compiling recovery sketch"})
                    compile_cmd = pio_cmd + [
                        "run", *PLATFORMIO_RUN_OPTIONS, "-e", "mcu_flash",
                        "-j", str(jobs),
                    ]
                    proc = subprocess.Popen(
                        compile_cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        cwd=str(project_dir),
                        env=launch_env,
                        creationflags=(subprocess.CREATE_NO_WINDOW | 0x00004000) if sys.platform == "win32" else 0
                    )
                    self._active_process = proc
                    _current_tool_item = [""]
                    _logged_installs = set()
                    _logged_done = set()
                    if proc.stdout:
                        for line in iter(proc.stdout.readline, ""):
                            l = line.rstrip("\r\n")
                            if not l:
                                continue
                            low = l.lower()
                            _stripped = l.strip()

                            # Swallow promotional banners & PlatformIO upgrade ads
                            if any(kw in low for kw in (
                                "if you like platformio", "star it on github", "follow us on linkedin",
                                "try platformio ide", "please wait while upgrading", "successfully upgraded",
                                "looking for ", "check our library registry", "* cli  >", "* web  >"
                            )) or _stripped.startswith("*****") or _stripped == "*" or _stripped.startswith("https://") or _stripped.startswith("http://"):
                                continue

                            # Suppress build environment headers, dividers, and PlatformIO metadata
                            _sl = _stripped.lower()
                            if (
                                _stripped.startswith("--------------------------------------------------------------------------------")
                                or _stripped.startswith("==================================================")
                                or _sl.startswith("processing mcu_flash")
                                or _sl.startswith("platform:") or _sl.startswith("hardware:")
                                or _sl.startswith("packages:") or _sl.startswith("configuration:")
                                or _sl.startswith("sdk:") or _sl.startswith("embedded:")
                                or _sl.startswith("ram:") or _sl.startswith("flash:")
                                or _sl.startswith("debug:") or _sl.startswith("method:")
                                or _sl.startswith("ldf modes:")
                                or _sl.startswith("no dependencies")
                                or _sl.startswith("advanced memory usage")
                                or _sl.startswith("- ") and any(kw in _sl for kw in ("@", "framework-", "tool-", "toolchain-"))
                                or "building in release mode" in _sl
                                or "verbose mode can be enabled" in _sl
                                or "method = " in _sl
                            ):
                                continue

                            # Tool / Platform Manager
                            if "tool manager:" in low or "platform manager:" in low or "tool-manager:" in low or "platform-manager:" in low:
                                manager_kind = "Toolchain/Tool" if ("tool" in low) else "Platform/Framework"
                                item = re.sub(r'^(?:tool|platform)[\s-]manager:\s*', '', l, flags=re.IGNORECASE).strip()
                                item = re.sub(r'^(?:installing|downloading|unpacking)\s+', '', item, flags=re.IGNORECASE).strip()
                                item = re.split(r'\s+has been installed!?$', item, flags=re.IGNORECASE)[0].strip()
                                _current_tool_item[0] = item
                                item_label = item if len(item) <= 44 else item[:41] + "..."
                                if "installing" in low:
                                    if item not in _logged_installs:
                                        _logged_installs.add(item)
                                        self.emit("console:log", {"text": f"  Checking {manager_kind}: {item}", "tag": "info", "newline": True})
                                elif "installed" in low:
                                    if item not in _logged_done:
                                        _logged_done.add(item)
                                        full_bar = "▰" * 30
                                        self.emit("console:log", {
                                            "text": f"  Unpacking   [{item_label}]  {full_bar}  100%",
                                            "tag": "success",
                                            "replace_pattern": rf"(?:Downloading|Unpacking)\s+\[{re.escape(item_label)}\]",
                                            "newline": True
                                        })
                                        self.emit("console:log", {"text": f"  Installed {manager_kind}: {item}", "tag": "success", "newline": True})
                                continue

                            # Downloading / Unpacking progress
                            if "downloading" in low or "unpacking" in low:
                                pcts = re.findall(r'(\d+)%', l)
                                if pcts:
                                    pct = int(pcts[-1])
                                    filled = int(pct / 100.0 * 30)
                                    bar = "▰" * filled + "▱" * (30 - filled)
                                    act_name = "Downloading" if "downloading" in low else "Unpacking"
                                    item = _current_tool_item[0] or "tool-package"
                                    item_label = item if len(item) <= 44 else item[:41] + "..."
                                    icon = "" if pct >= 100 else "  "
                                    progress_text = f"  {icon}{act_name:<11} [{item_label}]  {bar}  {pct:3d}%"
                                    self.emit("console:log", {
                                        "text": progress_text,
                                        "tag": "success" if pct >= 100 else "info",
                                        "replace_pattern": rf"(?:Downloading|Unpacking)\s+\[{re.escape(item_label)}\]",
                                        "newline": True
                                    })
                                continue

                            # SCons build boilerplate
                            if any(low.startswith(prefix) for prefix in (
                                "compiling ", "archiving ", "linking ", "building ", "retrieving ",
                                "checking size", "retrieved ", "converting "
                            )) or "from cache" in low or low.startswith("ldf:") or low.startswith("found ") or low.startswith("scanning dependencies"):
                                continue

                            tag = "error" if "error" in low or "failed" in low else ("success" if "success" in low else "info")
                            self.emit("console:log", {"text": f"  {l}", "tag": tag, "newline": True})

                    proc.wait()
                    self._active_process = None

                    if proc.returncode == 0:
                        self.emit("console:log", {"text": "  Recovery sketch compiled successfully.", "tag": "success", "newline": True})
                        manifest_ok, manifest_error = self._write_reset_manifest(project_dir, board_name, binfo)
                        if not manifest_ok:
                            raise RuntimeError(manifest_error)
                        _env_build_dir = project_dir / ".pio" / "build" / "mcu_flash"
                        fast_bins = self._locate_soft_reset_fast_binaries(
                            project_dir, board_name, p_platform, env_name="mcu_flash",
                            build_dir=_env_build_dir, skip_mtime_check=True,
                        )
                        if fast_bins:
                            self.emit("console:progress", {"action": "Flashing recovery sketch"})
                            fast_bins.update(board_name=board_name, board_info=binfo, before="usb-reset" if self._is_native_usb_port(port) else "default-reset")
                            ok, err_msg, _attempts = self._soft_reset_esptool_write(fast_bins, port)
                        else:
                            ok = False
                            err_msg = "Could not locate compiled binaries for soft reset flash."
                            self.emit("console:log", {"text": f"  {err_msg}", "tag": "error", "newline": True})
                    else:
                        ok = False
                        err_msg = f"Compilation failed with exit code {proc.returncode}"
                        self.emit("console:log", {"text": f"  {err_msg}", "tag": "error", "newline": True})

                else:
                    # Non-ESP (e.g. AVR/Arduino UNO): run PlatformIO upload
                    is_avr_target = (p_platform == "atmelavr" or "avr" in str(p_platform).lower())
                    # Arduino UNO/AVR has only a physical RESET button (no BOOT mode) — never loop 10 retries
                    _MAX_CONNECT_RETRIES = 1
                    _connect_retry_count = 0
                    _CONNECT_FAIL_SIGNATURES = (
                        "wrong boot mode", "failed to connect",
                        "no serial data received", "timed out waiting for packet",
                        "device not found", "permissionerror", "access is denied",
                        "port is busy", "could not open port", "permission denied",
                        "connection timed out", "timed out after", "not responding",
                        "no more data to read from the serial port",
                        "a device attached to the system is not functioning",
                        "write timeout", "serial exception", "cannot configure port",
                        "clearcommerror", "setcommstate", "getcommstate",
                    )
                    target_label = port if port else "native programmer"
                    # Certify the recovery build on its own. A failed upload or
                    # an unplugged board must not cost the next reset a rebuild.
                    if not reset_cached:
                        self.emit("console:log", {"text": f"  Compiling clean recovery sketch for {board_name}...", "tag": "info", "newline": True})
                        self.emit("console:progress", {"action": "Compiling recovery sketch"})
                        built, build_error = self._compile_reset_project(project_dir, board_name, binfo, pio_cmd, jobs, launch_env)
                        if not built:
                            raise RuntimeError(build_error)
                        reset_cached = True
                    self.emit("console:log", {"text": f"  Executing soft reset upload on {target_label}...", "tag": "info", "newline": True})

                    while True:
                        self._check_write_connection(port, binfo)
                        cmd = pio_cmd + [
                            "run", *PLATFORMIO_RUN_OPTIONS, "-e", "mcu_flash",
                            "-j", str(jobs),
                            "-t", "nobuild", "-t", "upload",
                        ]
                        if port and needs_port:
                            cmd.extend(["--upload-port", port])
                        proc = subprocess.Popen(
                            cmd,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            cwd=str(project_dir),
                            env=launch_env,
                            **_HOST_RUNTIME.process_options(priority=True, session=True)
                        )
                        self._active_process = proc
                        output_lines = []
                        if proc.stdout:
                            for line in self._iter_hardware_output(proc, port if needs_port else "", binfo):
                                l = line.rstrip("\r\n")
                                if not l:
                                    continue
                                output_lines.append(l)
                                low = l.lower()
                                _stripped = l.strip()

                                if any(kw in low for kw in (
                                    "if you like platformio", "star it on github", "follow us on linkedin",
                                    "try platformio ide", "please wait while upgrading", "successfully upgraded",
                                    "looking for ", "check our library registry", "* cli  >", "* web  >"
                                )) or _stripped.startswith("*****") or _stripped == "*" or _stripped.startswith("https://") or _stripped.startswith("http://"):
                                    continue

                                if (
                                    _stripped.startswith("--------------------------------------------------------------------------------")
                                    or _stripped.startswith("==================================================")
                                    or low.startswith("processing mcu_flash")
                                    or low.startswith("platform:") or low.startswith("hardware:")
                                    or low.startswith("packages:") or low.startswith("configuration:")
                                    or low.startswith("sdk:") or low.startswith("embedded:")
                                    or low.startswith("ram:") or low.startswith("flash:")
                                    or "building in release mode" in low
                                    or "verbose mode can be enabled" in low
                                    or "method = " in low
                                ):
                                    continue

                                tag = "error" if "error" in low or "failed" in low else ("success" if "success" in low else "info")
                                self.emit("console:log", {"text": f"  {l}", "tag": tag, "newline": True})

                        proc.wait()
                        self._active_process = None
                        rc = proc.returncode

                        joined = " ".join(line.rstrip().lower() for line in output_lines)
                        is_conn_failure = (rc != 0 and any(sig in joined for sig in _CONNECT_FAIL_SIGNATURES))

                        if not is_avr_target and is_conn_failure and _connect_retry_count < _MAX_CONNECT_RETRIES - 1 and not getattr(self, "_stop_requested", False):
                            if port and not self._is_port_present(port):
                                if not self._wait_for_port_reconnect(port):
                                    err_msg = f"MCU disconnected during soft reset ({port} is no longer available)"
                                    ok = False
                                    break
                            _connect_retry_count += 1
                            if any(x in joined for x in ("permissionerror", "access is denied", "port is busy", "could not open port", "permission denied")):
                                time.sleep(1.0)
                            self._append_connecting_progress(_connect_retry_count + 1, _MAX_CONNECT_RETRIES)
                            continue

                        ok = (rc == 0)
                        if not ok:
                            err_msg = f"Upload failed with exit code {rc}"
                            if is_avr_target:
                                self.emit("console:log", {
                                    "text": "  Arduino UNO does not have a BOOT button. Press the physical RESET button on the board once if the bootloader did not respond, then retry.",
                                    "tag": "info",
                                    "newline": True,
                                    })
                        break

                if ok:
                    time.sleep(0.5)
                    if port:
                        self._require_board_restart(port, board_name, binfo)
                    self.emit("console:log", {"text": "Soft Reset successful! Board restored to clean recovery state.", "tag": "success", "newline": True})
                    self.emit("notification", {"title": "Soft Reset Complete", "message": "Recovery sketch flashed successfully.", "type": "success"})
                else:
                    self.emit("console:log", {"text": f"Soft Reset failed: {err_msg or 'Upload error'}", "tag": "error", "newline": True})
                    self.emit("notification", {"title": "Soft Reset Failed", "message": err_msg or "Soft Reset failed", "type": "error"})

            except Exception as e:
                ok = False
                self.emit("console:log", {"text": f"Soft Reset exception: {e}", "tag": "error", "newline": True})
            finally:
                _release_reset_cache_lock(reset_cache_lock)
                self._active_process = None
                self._active_reset_kind = None
                self.is_busy = False
                self.active_operation = None
                self._current_op_phase = None
                self.emit("operation:phase", {
                    "phase": "idle",
                    "is_busy": False,
                    "op": "soft_reset",
                    "success": ok,
                })
                self.emit("window:closable", {"closable": True})
                self.emit("console:progress", {"action": "Completed" if ok else "Failed"})
                if (ok or was_monitoring) and not getattr(self, "_operation_connection_loss", ""):
                    time.sleep(0.5)
                    if not self.is_busy and self.current_board == board_name and port and self.current_port == port:
                        self._start_serial_monitor()

        return self._start_reset_worker("soft", _worker)


    def clean_cache(self):
        """Clean the Arduino build cache, or refresh a MicroPython sketch's .venv and caches."""
        if self.is_busy or self.active_operation or self._operation_worker_alive():
            self.emit("console:log", {"text": "Wait for the previous operation and its worker to finish before Clean.", "tag": "warning", "newline": True})
            return

        sketch = self.sketch_dir_path
        micropython = self.is_micropython
        self.is_busy = True
        self._begin_operation_session()
        self.active_operation = "clean"
        self._current_op_phase = "cleaning"
        self.emit("operation:phase", {"phase": "clean", "is_busy": True, "can_stop": False, "op": "clean"})
        self.emit("window:closable", {"closable": True})
        action = "Refreshing sketch…" if micropython else "Cleaning build cache"
        self.emit("console:progress", {"action": action})

        cfg = load_gui_config()
        if getattr(self, "clear_console_on_action", cfg.get("clear_console_on_action", True)):
            self.emit("console:clear", None)

        self.emit("console:log", {"text": action if micropython else "Cleaning build cache...", "tag": "header", "newline": True})

        def _invalidate_compile_state():
            self._last_source_hash = ""
            self._last_compiled_board = ""
            self.skip_compile = False
            self.emit("skip_compile:availability", False)
            _sketch_ram_cache.invalidate()

        def _clean_micropython(sketch_name):
            from src.modules.micropython_tools import clean_project, refresh_project_venv

            def report(text, tag="info"):
                self.emit("console:log", {"text": text, "tag": tag, "newline": True})

            removed, failures = clean_project(sketch)
            count = len(removed)
            summary = f"Removed {count} cache folder" + ("" if count == 1 else "s")
            report(f"{summary}.")
            report("Rebuilding .venv…")
            self.emit("console:progress", {"action": "Rebuilding .venv…"})
            warning = ""
            try:
                refresh_project_venv(sketch, report=report, cancelled=lambda: self._stop_requested)
            except Exception as error:
                warning = f"Could not refresh .venv. {error}"
                report(warning, "warning")
            _invalidate_compile_state()
            if failures:
                raise RuntimeError("Some cache folders could not be removed: " + "; ".join(failures)
                                   + (f". {warning}" if warning else ""))
            report("Clean complete, but .venv was not refreshed." if warning else "Clean complete.",
                   "warning" if warning else "success")
            self.emit("notification", {
                "title": "Clean Complete",
                "message": f"{summary} from '{sketch_name}'." + (f" {warning}" if warning else ""),
                "type": "warning" if warning else "success",
                "category": "system",
                "details": {"sketch": str(sketch), "removed_count": count, "removed_items": removed},
            })

        def _worker():
            sketch_name = sketch.name if sketch else "Project"
            clean_success = False
            try:
                if micropython:
                    _clean_micropython(sketch_name)
                    clean_success = True
                    return
                cache_root = self._project_cache_root(sketch)
                targets = [
                    (cache_root / "boards", "exact-board build workspaces"),
                    (cache_root / ".pio", "legacy build workspace"),
                    (cache_root / "src", "staged build sources"),
                    (cache_root / "platformio.ini", "generated build configuration"),
                    (cache_root / "build_artifacts", "compiled artifacts"),
                    (cache_root / ".mcu_gui_cache.json", "compile metadata"),
                    (cache_root / "compile_cache.json", "compile cache"),
                    (cache_root / ".mcu_flash_syntax_errors.json", "syntax metadata"),
                ]
                # These application-owned reset allocations are shared across
                # projects. A project Clean must not make every board rebuild
                # its recovery firmware on the next reset.
                remote_root = self._remote_workspace_root(sketch)
                if remote_root is not None:
                    targets.append((remote_root, "remote project local build workspace"))
                removed = []
                failures = []
                for target, label in targets:
                    if target.exists():
                        try:
                            # A redirected cache must never delete material outside its owner.
                            owner = remote_root.parent if remote_root is not None and target == remote_root else cache_root
                            if not target.resolve().is_relative_to(owner.resolve()) or target.is_symlink() or getattr(target, "is_junction", lambda: False)():
                                raise RuntimeError("Refusing redirected cache path")
                            if target.is_dir():
                                robust_rmtree(target)
                            else:
                                target.unlink(missing_ok=True)
                            removed.append(label)
                        except Exception as exc:
                            failures.append(f"{label}: {exc}")

                # Otherwise the next build restores every object it just lost. The cache
                # is shared and named by hash, so it cannot be cleared per sketch. Other
                # sketches keep their own build folders; a running build keeps its cache.
                try:
                    with package_store_lease(package_core_directory(), "prepare",
                                             root=getattr(self, "_package_event_root", None)):
                        core_dir, _ = _refresh_platformio_core_environment(SCRIPT_DIR)
                        cleared, stuck = clear_object_cache(core_dir)
                    if cleared:
                        removed.append("shared compiled-file cache")
                    if stuck:
                        failures.append(f"shared compiled-file cache: {stuck} files are in use")
                except PackageStoreBusy:
                    self.emit("console:log", {
                        "text": "  Another build is running, so the shared compiled-file cache was kept. Clean again when it finishes.",
                        "tag": "warning", "newline": True,
                    })

                _invalidate_compile_state()

                if failures:
                    raise RuntimeError("Some cache items could not be removed: " + "; ".join(failures))
                clean_success = True

                if removed:
                    clean_msg = f"Clean completed successfully: removed {len(removed)} cached items."
                    self.emit("console:log", {"text": f"{clean_msg}", "tag": "success", "newline": True})
                    self.emit("notification", {
                        "title": "Clean Complete",
                        "message": f"Build cache cleaned for '{sketch_name}': removed {len(removed)} cached items.",
                        "type": "success",
                        "category": "system",
                        "details": {"sketch": str(sketch), "removed_count": len(removed), "removed_items": removed},
                    })
                else:
                    clean_msg = "Project is already clean. Ready to rebuild from scratch."
                    self.emit("console:log", {"text": f"{clean_msg}", "tag": "success", "newline": True})
                    self.emit("notification", {
                        "title": "Clean Complete",
                        "message": f"Build cache for '{sketch_name}' is already clean. Ready to rebuild from scratch.",
                        "type": "info",
                        "category": "system",
                        "details": {"sketch": str(sketch), "removed_count": 0},
                    })
                self.emit("console:log", {"text": "  Ready. Compile or Upload to rebuild from scratch.", "tag": "dim", "newline": True})
            except Exception as e:
                err_msg = f"Clean error: {e}"
                self.emit("console:log", {"text": f"{err_msg}", "tag": "error", "newline": True})
                self.emit("notification", {
                    "title": "Clean Failed",
                    "message": f"Clean error for '{sketch_name}': {e}",
                    "type": "error",
                    "category": "system",
                    "details": {"sketch": str(sketch), "error": str(e)},
                })
            finally:
                self.is_busy = False
                self.active_operation = None
                self._current_op_phase = None
                self.emit("operation:phase", {"phase": "idle", "is_busy": False, "op": "clean", "success": clean_success})
                self.emit("window:closable", {"closable": True})
                self.emit("console:progress", {"action": "Completed" if clean_success else "Failed"})

        try:
            self._operation_worker = threading.Thread(target=_worker, name="MCU_CleanCache", daemon=True)
            self._operation_worker.start()
        except Exception as exc:
            self._operation_worker = None
            self.is_busy = False
            self.active_operation = None
            self._current_op_phase = None
            self.emit("operation:phase", {"phase": "idle", "is_busy": False, "op": "clean", "success": False})
            self.emit("console:progress", {"action": "Failed"})
            self.emit("console:log", {"text": f"Cannot start Clean: {exc}", "tag": "error", "newline": True})

    def stop_operation(self):
        """Cancel the currently running compilation or building phase safely."""
        if self.is_micropython and getattr(self, "active_operation", None) in ("compile", "upload"):
            with self._lock:
                if self._current_op_phase != "compiling" or self._stop_requested:
                    return
                self._stop_requested = True
            self.emit("console:log", {"text": "Stopping the MicroPython build…", "tag": "warning", "newline": True})
            return
        if getattr(self, "_framework_download_active", False):
            self.emit("console:log", {"text": "Wait for the native package installation to finish before stopping.", "tag": "warning", "newline": True})
            return
        if getattr(self, "active_operation", None) == "clean":
            return
        if getattr(self, "active_operation", None) in ("flash", "reset", "hard_reset", "soft_reset") or getattr(self, "_current_op_phase", None) in ("flashing", "writing", "resetting", "erasing"):
            self.emit("console:log", {
                "text": "  Stop rejected: Firmware upload / flash write is currently in progress.\n    Interrupting flash writes can permanently brick or corrupt your MCU.",
                "tag": "warning",
                "newline": True,
            })
            return

        if not self.is_busy:
            return
        if self._stop_requested:
            return  # Repeated clicks must not spawn redundant kill/failsafe workers.

        self._stop_requested = True
        session_id = getattr(self, "_op_session_id", 0)
        operation = self.active_operation
        process = getattr(self, "_active_process", None)
        worker = getattr(self, "_operation_worker", None)
        self.emit("console:log", {"text": "Stopping the active operation...", "tag": "warning", "newline": True})

        def _kill_bg():
            if (getattr(self, "_op_session_id", 0) != session_id
                    or self.active_operation != operation
                    or getattr(self, "_operation_worker", None) is not worker):
                return
            if (getattr(self, "_current_op_phase", None) in ("flashing", "writing", "resetting", "erasing")
                    or getattr(self, "_framework_download_active", False)):
                return
            if process is not None and getattr(self, "_active_process", None) is process:
                self._kill_active_process_tree(process)
            time.sleep(4)
            if (self.is_busy and getattr(self, "_op_session_id", 0) == session_id
                    and self.active_operation == operation
                    and getattr(self, "_operation_worker", None) is worker):
                active_process = getattr(self, "_active_process", None)
                if ((active_process is not None and active_process.poll() is None)
                        or (worker is not None and worker.is_alive())
                        or getattr(self, "_framework_download_active", False)):
                    self.emit("console:log", {"text": "The operation is still stopping; its worker and process must exit before another action can begin.", "tag": "warning", "newline": True})
                    return
                try:
                    cache_root = self._effective_cache_root(self.sketch_dir_path)
                    self._clean_temporary_compile_artifacts(cache_root)
                except Exception:
                    pass
                self.is_busy = False
                self.active_operation = None
                self._current_op_phase = None
                self.emit("operation:phase", {"phase": "idle", "is_busy": False})
                self.emit("window:closable", {"closable": True})
                self.emit("console:log", {"text": "  Busy state cleared by failsafe timer.", "tag": "warning", "newline": True})

        try:
            threading.Thread(target=_kill_bg, name="MCU_StopWorker", daemon=True).start()
        except Exception as exc:
            self._stop_requested = False
            self.emit("console:log", {"text": f"Stop could not start: {exc}. Try Stop again.", "tag": "error", "newline": True})

    # ──────────────────────────────────────────────────────────
    # JS-RPC: SETTINGS
    # ──────────────────────────────────────────────────────────
    def get_settings(self) -> dict[str, Any]:
        return load_gui_config()

    def save_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        cfg = load_gui_config()
        cfg.update(settings)
        shared_updates = None
        if "theme_mode" in settings:
            from main.core.theme import Theme
            mode = settings["theme_mode"]
            if mode not in Theme.PALETTES:
                from main.core.theme import DEFAULT_THEME
                mode = DEFAULT_THEME
            shared_updates = {"theme_mode": mode, "theme_follow_system": False}
        if save_gui_config(cfg, shared_updates=shared_updates) is False:
            error = "The configuration files could not be written. Check that your settings folder is writable and try again."
            self.emit("notification", {"title": "Settings not saved", "message": error, "type": "error"})
            return {"success": False, "error": error}
        if shared_updates is not None:
            Theme.apply_theme(shared_updates["theme_mode"])
        return {"success": True}

    def get_theme_mode(self) -> str:
        return get_theme_mode()

