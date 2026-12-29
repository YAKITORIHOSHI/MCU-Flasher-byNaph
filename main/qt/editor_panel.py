#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.qt.editor_panel — Monaco Code Editor panel for MCU Flasher by Naph.

Embeds the offline Monaco editor (src/editor/index.html) inside a
QWebEngineView widget.  Communication between Python and the Monaco JS
layer uses QWebChannel — the same Python-callable API surface as before,
but without any pywebview dependency.

Architecture
─────────────
  Python side:  EditorBridgeAPI  (QObject with @Slot methods)
  JS side:      qtWebChannel object injected via qwebchannel.js
  Transport:    Qt WebEngine's built-in WebChannel transport

The Monaco editor HTML already lives at ``src/editor/index.html`` and
loads ``bundle.js`` offline.  A small patch is injected at load time
(via ``runJavaScript``) to initialise the QWebChannel bridge on the
JS side so editor → Python calls work.
"""
from __future__ import annotations

import json
import math
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from main.web_bridge import MCUWebBackendAPI

# pyrefly: ignore [missing-import]
from PySide6.QtCore import QObject, QUrl, QUrlQuery, Slot, Signal, QTimer, QEvent, Qt
# pyrefly: ignore [missing-import]
from PySide6.QtWebEngineCore import QWebEngineSettings, QWebEngineProfile
# pyrefly: ignore [missing-import]
from PySide6.QtWebEngineWidgets import QWebEngineView
# pyrefly: ignore [missing-import]
from PySide6.QtWebChannel import QWebChannel
# pyrefly: ignore [missing-import]
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QApplication
from shiboken6 import isValid

from main.qt.glass import PageBackdrop, page_backdrop_for
from main.qt.responsive import EmbeddedGeometryWatcher

# ─────────────────────────────────────────────────────────────────────────────
# QWebChannel JS bootstrap
# Injected after the page loads to connect QWebChannel as a fallback. The page
# initializer owns its single initial project load.
# ─────────────────────────────────────────────────────────────────────────────
_WEBCHANNEL_INIT_JS = """
(function() {
    if (typeof window.__initQtWebChannel === 'function') {
        window.__initQtWebChannel();
    }
})();
"""


def editor_page_background(theme_name: str) -> str:
    """Use the workspace reading surface during page startup and repaint."""
    from main.core.theme import Theme
    from main.core.theme import _palette_key
    return Theme.PALETTES[_palette_key(theme_name)]["BG_DARKEST"]


def _editor_workspace(panel):
    """Resolve the original workspace while Monaco belongs to a detached host."""
    owner = panel.window() if panel and callable(getattr(panel, "window", None)) else None
    seen = set()
    while owner is not None and id(owner) not in seen:
        seen.add(id(owner))
        if callable(getattr(owner, "_shortcut_save", None)):
            return owner
        parent = getattr(owner, "parentWidget", None)
        owner = parent() if callable(parent) else None
    return None



def installed_library_roots(project, workspace=None, limit=256):
    """Folders of installed Arduino/PlatformIO libraries, for explicit includes only.

    Navigation consults these after the recorded build context, so `#include <Lib.h>`
    and the library's declarations open before a first compile. Listing folders is
    read-only and bounded; nothing is installed, compiled or guessed from a board.
    """
    bases = [Path(project) / "lib"]
    if workspace:
        libdeps = Path(workspace) / ".pio" / "libdeps"
        try:
            bases.extend(sorted(path for path in libdeps.iterdir() if path.is_dir())[:8])
        except OSError:
            pass
    try:
        from src.modules.package_jobs import package_core_directory
        core = Path(package_core_directory())
        bases += [core / "lib", core / "arduino-cli" / "user" / "libraries"]
    except Exception:
        pass
    try:
        from main.core.board_catalog import _get_download_dir
        bases.append(Path(_get_download_dir()) / "Libs")
    except Exception:
        pass
    roots = []
    for base in bases:
        try:
            libraries = sorted(base.iterdir())[:limit]
        except OSError:
            continue
        for library in libraries:
            try:
                if library.name.startswith(".") or not library.is_dir():
                    continue
                source = library / "src"
                roots.append(str(source if source.is_dir() else library))
            except OSError:
                continue
            if len(roots) >= limit:
                return roots
    return roots

class EditorBridgeAPI(QObject):
    """
    Python-side of the Monaco ↔ Python bridge via QWebChannel.

    Exposes all RPC methods required by index.html and bundle.js with
    proper PySide6 @Slot return type annotations.
    """

    # Signals FROM Python → Monaco
    file_loaded    = Signal(str, str)          # (file_path, content)
    theme_changed  = Signal(str)               # (theme_name)
    request_save   = Signal()
    request_save_all = Signal()
    save_finished = Signal(str, bool)
    ghost_paths_promoted = Signal(str, str, bool)
    cloud_reload_finished = Signal(str, bool)
    cloud_project_files_ready = Signal(str, dict)
    _cloud_manifest_finished = Signal(str, dict)
    editor_storage_ready = Signal(str, str, dict)
    _editor_storage_finished = Signal(str, str, str, dict)
    navigation_ready = Signal(str, str, dict)
    _navigation_finished = Signal(str, str, str, str, dict)
    # Source-tab file actions: the + chip and a tab's context menu. The workspace answers.
    new_file_requested = Signal()
    secret_keys_requested = Signal()
    project_view_ready = Signal()
    file_menu_requested = Signal(str)
    source_snapshot_changed = Signal()

    def __init__(self, backend: "MCUWebBackendAPI", parent: QObject | None = None):
        super().__init__(parent)
        self._backend = backend
        self._buffer_snapshots = {}
        self._recovery_buffers = {}
        self._recovering_buffers = False
        self._renderer_token = ""
        self._save_failure_count = 0
        self._cloud_manifest_running = False
        self._editor_storage_running = False
        self._editor_storage_pending = None
        from src.modules.source_navigation import NavigationResolver
        self._navigator = NavigationResolver()
        self._navigation_running = False
        self._navigation_pending = None
        self._navigation_previews = set()
        self.destroyed.connect(self._navigator.close)
        self._cloud_manifest_finished.connect(self._finish_cloud_manifest, Qt.ConnectionType.QueuedConnection)
        self._editor_storage_finished.connect(self._finish_editor_storage, Qt.ConnectionType.QueuedConnection)
        self._navigation_finished.connect(self._finish_navigation, Qt.ConnectionType.QueuedConnection)

    # ── Called FROM Monaco JS ─────────────────────────────────────────────

    @Slot(bool)
    def finish_reload_request(self, success: bool) -> None:
        if self._backend:
            self._backend.emit("console:progress", {"action": "Completed" if success else "Failed"})
            if success:
                self.source_snapshot_changed.emit()
            else:
                self._backend.emit("console:log", {"text": "Reload failed. The editor buffer was preserved.", "tag": "error", "newline": True})

    @Slot(str, bool)
    def finish_save_request(self, token: str, success: bool) -> None:
        self.save_finished.emit(token, success)

    @Slot(str, str, bool)
    def finish_ghost_path_promotion(self, token: str, renderer: str, success: bool) -> None:
        self.ghost_paths_promoted.emit(token, renderer, success)

    @Slot(bool)
    def request_workspace_save(self, all_files: bool = False) -> None:
        """Keep an explicit editor save distinct from an internal build flush."""
        panel = self.parent()
        if panel and hasattr(panel, "request_workspace_save"):
            panel.request_workspace_save(all_files)

    @Slot(str, bool)
    def finish_cloud_reload(self, token: str, success: bool) -> None:
        self.cloud_reload_finished.emit(token, success)

    @Slot(str, str, bool)
    def finish_project_file_refresh(self, token: str, project: str, success: bool) -> None:
        if (not success and self._backend
                and token == self._renderer_token
                and str(self._backend.sketch_dir_path) == project):
            self._backend.emit("notification", {
                "title": "Editor File Refresh",
                "message": "The project file changed on disk, but its editor tab could not refresh. Save your remaining changes before reopening the project.",
                "type": "warning",
            })

    @Slot(str, str, "QVariant", result=bool)
    def save_project_tab_order(self, token: str, project: str, paths: list) -> bool:
        if (token != self._renderer_token or not self._backend
                or project != str(self._backend.sketch_dir_path)
                or not isinstance(paths, list)):
            return False
        self._backend.save_tab_order(paths)
        return True

    @Slot(result="QVariant")
    def get_project_files(self) -> list:
        """Return all editable files in the project folder."""
        if self._backend:
            return self._backend.get_project_files()
        return []

    @Slot(result="QVariant")
    def duplicate_main_files(self) -> list:
        """Root files that each claim to be the main sketch; the editor shows their tabs bold red."""
        if self._backend and hasattr(self._backend, "duplicate_main_files"):
            return self._backend.duplicate_main_files()
        return []

    @Slot(str, str, str, str, result=bool)
    def request_editor_storage(self, renderer: str, request: str, operation: str, path: str = "") -> bool:
        """Keep cold directory/source IO off Qt, with one active and one pending read."""
        if (not renderer or renderer != self._renderer_token or not self._backend
                or not request or len(request) > 160
                or operation not in ("get_project_files", "read_file", "save_file") or len(path) > 24 * 1024**2):
            return False
        work = (renderer, request, operation, path, self._backend, str(self._backend.sketch_dir_path))
        if self._editor_storage_running:
            if self._editor_storage_pending is not None:
                return False
            self._editor_storage_pending = work
        else:
            self._start_editor_storage(work)
        return True

    def _start_editor_storage(self, work) -> None:
        renderer, request, operation, path, backend, project = work
        if renderer != self._renderer_token or str(backend.sketch_dir_path) != project:
            self.editor_storage_ready.emit(renderer, request,
                                           {"success": False, "error": "The source request is no longer current."})
            return
        self._editor_storage_running = True

        def read():
            result = {"success": False, "error": "The sketch changed while its source was loading."}
            try:
                if str(backend.sketch_dir_path) == project:
                    if operation == "get_project_files":
                        # The ordinary compatibility getter is best-effort and
                        # conflates inaccessible storage with an empty sketch.
                        # Reuse the strict read-only worker enumeration so a
                        # partial/failed cold load cannot authorize a build.
                        manifest = backend.get_cloud_project_files()
                        if (not isinstance(manifest, dict) or manifest.get("success") is not True
                                or not isinstance(manifest.get("files"), list)):
                            raise OSError("The source folder could not be read. Reopen the project to try again.")
                        value = manifest["files"]
                    elif operation == "save_file":
                        payload = json.loads(path)
                        value = backend.save_file(payload["path"], payload["content"])
                    else:
                        value = backend.read_file(path)
                    if str(backend.sketch_dir_path) == project:
                        result = {"success": True, "value": value}
            except Exception as exc:
                result = {"success": False, "error": str(exc)}
            try:
                self._editor_storage_finished.emit(renderer, request, project, result)
            except RuntimeError:
                pass  # An owned read may outlive a closed browser/workspace.

        try:
            threading.Thread(target=read, daemon=True, name="MCU_EditorStorage").start()
        except Exception as exc:
            self._editor_storage_finished.emit(renderer, request, project,
                                               {"success": False, "error": str(exc)})

    @Slot(str, str, str, dict)
    def _finish_editor_storage(self, renderer: str, request: str, project: str, result: dict) -> None:
        self._editor_storage_running = False
        if (renderer != self._renderer_token or not self._backend
                or str(self._backend.sketch_dir_path) != project):
            result = {"success": False, "error": "The editor or sketch changed while its source was loading."}
        pending, self._editor_storage_pending = self._editor_storage_pending, None
        if pending is not None:
            # Starting the reserved replacement before publishing this result
            # keeps the worker bound intact even across a reentrant callback.
            self._start_editor_storage(pending)
        self.editor_storage_ready.emit(renderer, request, result)

    @Slot(str, str, str, result=bool)
    def request_definition(self, renderer: str, request: str, payload: str) -> bool:
        if (renderer != self._renderer_token or not self._backend or not request
                or len(request) > 160 or len(payload) > 24 * 1024**2):
            return False
        work = (renderer, request, payload, str(self._backend.sketch_dir_path),
                str(getattr(self._backend, "current_board", "") or ""))
        if self._navigation_running:
            if self._navigation_pending is not None:
                old = self._navigation_pending
                self.navigation_ready.emit(old[0], old[1], {"success": False, "cancelled": True})
            self._navigation_pending = work
        else:
            self._start_navigation(work)
        return True

    def _start_navigation(self, work):
        renderer, request, payload, project, board = work
        if (renderer != self._renderer_token or not self._backend
                or str(self._backend.sketch_dir_path) != project):
            self.navigation_ready.emit(renderer, request, {"success": False, "cancelled": True})
            return
        self._navigation_running = True
        backend, navigator = self._backend, self._navigator
        allowed_previews = frozenset(self._navigation_previews)

        def resolve():
            try:
                value = json.loads(payload)
                root = Path(project).absolute()
                path = str(Path(value["path"]).absolute())
                if Path(path).parent != root and path not in allowed_previews:
                    raise ValueError("This source is not an open project file or authorized library preview.")
                snapshots = [(str(Path(name).absolute()), text) for name, text in value["snapshots"]
                             if Path(name).absolute().parent == root or str(Path(name).absolute()) in allowed_previews]
                source = dict(snapshots)[path]
                lines = source.splitlines(keepends=True)
                line = max(0, min(len(lines) - 1, int(value["line"]) - 1))
                prefix = lines[line].encode("utf-16-le")[:max(0, int(value["column"]) - 1) * 2]
                offset = sum(map(len, lines[:line])) + len(prefix.decode("utf-16-le", errors="ignore"))
                workspace = None
                if board and callable(getattr(backend, "_board_cache_key", None)):
                    from main.core.compiled_cache import host_namespace
                    from main.core.constants import PROJECT_BUILD_CACHE_DIR
                    cache = backend._remote_workspace_root(root) or root / PROJECT_BUILD_CACHE_DIR
                    workspace = str(cache / "boards" / host_namespace() / backend._board_cache_key(board))
                result = navigator.resolve({"path": path, "offset": offset, "snapshots": snapshots,
                    "project": project, "workspace": workspace,
                    "library_roots": installed_library_roots(root, workspace)})
            except Exception as error:
                result = {"success": False, "error": str(error)[:512]}
            try:
                self._navigation_finished.emit(renderer, request, project, board, result)
            except RuntimeError:
                pass
        try:
            threading.Thread(target=resolve, name="MCU_SourceNavigation", daemon=True).start()
        except RuntimeError as error:
            self._navigation_finished.emit(renderer, request, project, board,
                                           {"success": False, "error": str(error)})

    @Slot(str, str, str, str, dict)
    def _finish_navigation(self, renderer, request, project, board, result):
        self._navigation_running = False
        if (renderer != self._renderer_token or not self._backend
                or str(self._backend.sketch_dir_path) != project
                or str(getattr(self._backend, "current_board", "") or "") != board):
            result = {"success": False, "cancelled": True}
        if result.get("success"):
            self._navigation_previews.update(item["path"] for item in result.get("destinations", [])
                                            if item.get("read_only"))
        pending, self._navigation_pending = self._navigation_pending, None
        if pending is not None:
            self._start_navigation(pending)
        self.navigation_ready.emit(renderer, request, result)

    @Slot(str, result=bool)
    def request_cloud_project_files(self, token: str) -> bool:
        """Scan off the GUI thread, with at most one outstanding directory walk."""
        if not token or self._cloud_manifest_running or not self._backend:
            return False
        self._cloud_manifest_running = True
        backend = self._backend
        project = backend.sketch_dir_path

        def scan():
            manifest = {"success": False, "files": []}
            try:
                result = backend.get_cloud_project_files()
                if isinstance(result, dict) and backend.sketch_dir_path == project:
                    manifest = result
            except Exception:
                pass
            try:
                self._cloud_manifest_finished.emit(token, manifest)
            except RuntimeError:
                pass  # The workspace may have been disposed while storage was busy.

        try:
            threading.Thread(target=scan, daemon=True, name="MCU_CloudManifest").start()
        except Exception:
            self._cloud_manifest_running = False
            return False
        return True

    @Slot(str, dict)
    def _finish_cloud_manifest(self, token: str, manifest: dict) -> None:
        self._cloud_manifest_running = False
        self.cloud_project_files_ready.emit(token, manifest)

    @Slot(str, result="QVariant")
    def read_file(self, file_path: str) -> dict:
        """Read content of a sketch file for Monaco."""
        if self._backend:
            return self._backend.read_file(file_path)
        return {"content": "", "success": False, "error": "No backend"}

    @Slot(str, str, result="QVariant")
    def save_file(self, file_path: str, content: str) -> dict:
        """Monaco reports file save (Ctrl+S)."""
        if self._backend:
            try:
                from main.qt.signals import signals as sig_bus
                sig_bus.console_progress.emit({"action": "Saving"})
                QTimer.singleShot(600, lambda: sig_bus.console_progress.emit({"action": "Completed"}))
            except Exception:
                pass
            res = self._backend.save_file(file_path, content)
            if res.get("success"):
                self._buffer_snapshots.pop(str(Path(file_path).resolve()), None)
            else:
                self._save_failure_count += 1
            return res
        return {"success": False, "error": "No backend"}

    @Slot(result="QVariant")
    def save_all_files(self) -> dict:
        """Save all modified open files."""
        if self._backend:
            try:
                from main.qt.signals import signals as sig_bus
                sig_bus.console_progress.emit({"action": "Saving All"})
                QTimer.singleShot(700, lambda: sig_bus.console_progress.emit({"action": "Completed"}))
            except Exception:
                pass
            res = self._backend.save_all_files()
            if not res.get("success"):
                self._save_failure_count += 1
            return res
        return {"success": True}

    @Slot("QVariant", result="QVariant")
    def save_tab_order(self, paths: list) -> dict:
        """Persist tab order in cache."""
        if self._backend and isinstance(paths, list):
            self._backend.save_tab_order(paths)
        return {"success": True}

    @Slot(result=str)
    def get_theme_mode(self) -> str:
        """Return active theme mode."""
        try:
            from main.core.theme import get_theme_mode
            return get_theme_mode()
        except Exception:
            return "default"

    @Slot(result=int)
    def get_font_size(self) -> int:
        """Return configured font size for Monaco editor."""
        try:
            from main.core.config import get_editor_font_size
            return int(get_editor_font_size())
        except Exception:
            return 13

    @Slot(int, result="QVariant")
    def save_font_size(self, size: int) -> dict:
        """Monaco reports font size change from Ctrl + +/- shortcuts or mouse wheel zoom."""
        try:
            sz = max(6, min(48, int(size)))
            from main.core.config import set_editor_font_size
            if set_editor_font_size(sz) is False:
                from main.qt.preferences import report_preference_failure
                report_preference_failure("Editor font size")
                return {"success": False, "error": "Editor font size could not be saved"}
            self._current_font_size = sz
            from main.qt.signals import signals as sig_bus
            if hasattr(sig_bus, "editor_font_size_changed"):
                sig_bus.editor_font_size_changed.emit(sz)
            return {"success": True, "size": sz}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @Slot(result=str)
    def get_project_dir(self) -> str:
        """Return root project folder path."""
        if self._backend:
            return self._backend.get_project_dir()
        return ""

    @Slot(str, result=bool)
    def open_external_link(self, url: str) -> bool:
        """A link clicked in a Markdown preview opens in the default browser, never inside the editor."""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        link = QUrl(str(url or "").strip())
        if not link.isValid() or link.scheme().lower() not in ("http", "https", "mailto"):
            return False
        return bool(QDesktopServices.openUrl(link))

    @Slot()
    def open_project_search(self) -> None:
        """Route the editor shortcut to its window-owned native Find All."""
        panel = self.parent()
        if panel and hasattr(panel, "show_project_search"):
            panel.show_project_search()

    @Slot(str)
    def set_active_file(self, file_path: str) -> None:
        """Monaco reports the active tab changed."""
        if self._backend and str(Path(file_path).absolute()) not in self._navigation_previews:
            previous = getattr(self._backend, "active_file_path", "")
            self._backend.set_active_file(file_path)
            if previous != file_path:
                self.source_snapshot_changed.emit()

    @Slot(str)
    @Slot(str, bool)
    def mark_modified(self, file_path: str, is_modified: bool = True) -> None:
        """Monaco reports a file became dirty or clean."""
        if self._backend:
            self._backend.mark_modified(file_path, is_modified)
            if not is_modified:
                if self._buffer_snapshots.pop(str(Path(file_path).resolve()), None) is not None:
                    self.source_snapshot_changed.emit()
            if is_modified:
                try:
                    from main.qt.signals import signals as sig_bus
                    if hasattr(sig_bus, "skip_compile_availability_changed"):
                        sig_bus.skip_compile_availability_changed.emit(False)
                except Exception:
                    pass
                p = self.parent()
                if p and hasattr(p, "_schedule_autosave"):
                    p._schedule_autosave()

    @Slot(str, str)
    def snapshot_buffer(self, file_path: str, content: str):
        """Keep dirty editor text in Python memory across renderer recovery."""
        if not self._backend or not self._backend.sketch_dir_path:
            return
        path = Path(file_path).resolve()
        if path.parent != Path(self._backend.sketch_dir_path).resolve():
            return
        if path.suffix.lower() in {".ino", ".cpp", ".c", ".h", ".hpp", ".s", ".py", ".txt", ".md"}:
            key = str(path)
            previous = self._buffer_snapshots.get(key)
            self._buffer_snapshots[key] = content
            if self._recovering_buffers and str(path) in self._recovery_buffers:
                self._recovery_buffers[str(path)] = content
            if previous != content:
                self.source_snapshot_changed.emit()

    def source_snapshots(self) -> dict[str, str]:
        """Pass one immutable view of unsaved text to a read-only workspace tool."""
        return dict(self._buffer_snapshots)

    @Slot(str, str)
    def update_editor_buffer(self, file_path: str, content: str):
        """One WebChannel message per edit keeps dirty state and recovery current."""
        self.mark_modified(file_path, True)
        self.snapshot_buffer(file_path, content)

    @Slot(str, str, bool)
    def mark_renderer_modified(self, token: str, file_path: str, is_modified: bool = True):
        if token and token == self._renderer_token:
            self.mark_modified(file_path, is_modified)

    @Slot(str, str, str)
    def snapshot_renderer_buffer(self, token: str, file_path: str, content: str):
        if token and token == self._renderer_token:
            self.snapshot_buffer(file_path, content)

    @Slot(str, str, str)
    def update_renderer_buffer(self, token: str, file_path: str, content: str):
        if token and token == self._renderer_token:
            self.update_editor_buffer(file_path, content)

    @Slot(result="QVariant")
    def get_recovery_buffers(self):
        if not self._recovering_buffers or not self._backend:
            return {}
        project = Path(self._backend.sketch_dir_path).resolve()
        return {path: content for path, content in self._recovery_buffers.items()
                if Path(path).parent == project}

    def begin_buffer_recovery(self):
        # Freeze before loadProject marks disk models clean or emits content
        # events; those events must not erase the pre-crash dirty snapshots.
        if not self._recovering_buffers:
            self._recovery_buffers = {
                path: content for path, content in self._buffer_snapshots.items()
                if self._backend and self._backend.modified_files.get(path)
            }
        self._recovering_buffers = True
        # The outgoing document must never acknowledge its replacement's
        # recovery, even if one of its asynchronous loads finishes late.
        self._renderer_token = ""

    def begin_renderer_load(self) -> str:
        from uuid import uuid4
        self._renderer_token = uuid4().hex
        self._navigation_previews.clear()
        return self._renderer_token

    @Slot(str, result="QVariant")
    def get_renderer_recovery(self, token: str) -> dict:
        accepted = bool(token and token == self._renderer_token)
        return {"accepted": accepted, "buffers": self.get_recovery_buffers() if accepted else {}}

    @Slot(str, "QVariant", result=bool)
    def complete_renderer_recovery(self, token: str, restored: dict) -> bool:
        if not token or token != self._renderer_token or not isinstance(restored, dict):
            return False
        expected = self.get_recovery_buffers()
        if any(restored.get(path) != content for path, content in expected.items()):
            return False
        # Monaco's content listener may still be attaching on a fresh page.
        # Keep the acknowledged text recoverable through another renderer loss.
        for path, content in expected.items():
            self._buffer_snapshots.setdefault(path, content)
        for path in expected:
            self._backend.mark_modified(path, True)
        self.recovery_complete()
        return True

    @Slot()
    def recovery_complete(self):
        self._recovering_buffers = False
        self._recovery_buffers.clear()

    def retain_current_project_buffers(self) -> None:
        """Release discarded project snapshots after a confirmed project switch."""
        if not self._backend or not self._backend.sketch_dir_path:
            return
        project = Path(self._backend.sketch_dir_path).resolve()
        self._buffer_snapshots = {
            path: content for path, content in self._buffer_snapshots.items()
            if Path(path).parent == project
        }
        self._recovery_buffers = {
            path: content for path, content in self._recovery_buffers.items()
            if Path(path).parent == project
        }
        if not self._recovery_buffers:
            self._recovering_buffers = False

    def remap_project_paths(self, mapping: dict[str, str]) -> None:
        """Retain crash recovery when an unsaved sketch gains its final folder."""
        paths = {str(Path(old).resolve()): str(Path(new).resolve())
                 for old, new in mapping.items()}
        self._buffer_snapshots = {paths.get(path, path): content
                                  for path, content in self._buffer_snapshots.items()}
        self._recovery_buffers = {paths.get(path, path): content
                                  for path, content in self._recovery_buffers.items()}

    @Slot(result="QVariant")
    def request_secret_keys(self) -> dict:
        """The tab bar's SECRET KEY button opens the Secret Keys window."""
        self.secret_keys_requested.emit()
        return {"success": True}

    @Slot(result="QVariant")
    def request_new_file(self) -> dict:
        """The tab bar's + chip: the workspace asks for a name and an extension."""
        self.new_file_requested.emit()
        return {"success": True}

    @Slot()
    def editor_project_loaded(self) -> None:
        """The page finished its project load: the sketch is on screen."""
        self.project_view_ready.emit()

    @Slot(str, result="QVariant")
    def request_file_menu(self, path: str) -> dict:
        """A source tab was right-clicked: the workspace shows Rename and Delete for it."""
        self.file_menu_requested.emit(str(path or ""))
        return {"success": True}

    @Slot(str, result="QVariant")
    def run_action(self, action_name: str) -> dict:
        """Monaco toolbar button dispatches an action."""
        action = str(action_name or "").strip().lower()
        workspace = _editor_workspace(self.parent())
        if workspace is not None:
            if action in {"save", "save_all"}:
                self.request_workspace_save(action == "save_all")
                return {"success": True, "dispatched": True}
            if action != "stop" and (
                    getattr(workspace, "_ghost_save_in_progress", False) is True
                    or getattr(getattr(workspace, "_ghost_sketch", None), "needs_recovery", False) is True):
                return {"success": False, "error": "Finish saving the Ghost Sketch before starting another action."}
        if self._backend:
            return self._backend.run_action(action_name)
        return {"success": False}

    @Slot()
    def on_editor_content_change(self) -> None:
        """Fires on keystroke in Monaco."""
        if self._backend:
            self._backend.on_editor_content_change()
        p = self.parent()
        if p and hasattr(p, "_schedule_autosave"):
            p._schedule_autosave()

    # ── AI Review & Diff Bridge Methods ───────────────────────────────────

    @Slot("QVariant", result="QVariant")
    def consume_ai_edit_snapshot(self, path: Any) -> dict:
        """Fetch active AI review snapshot for Monaco diff decorations and review bar."""
        if self._backend and hasattr(self._backend, "ai_review_manager") and self._backend.ai_review_manager:
            return self._backend.ai_review_manager.consume_ai_edit_snapshot(str(path or ""))
        return {}

    @Slot("QVariant", result=bool)
    def has_pending_ai_edit(self, path: Any) -> bool:
        if self._backend and hasattr(self._backend, "ai_review_manager") and self._backend.ai_review_manager:
            return self._backend.ai_review_manager.has_pending_ai_edit(str(path or ""))
        return False

    @Slot("QVariant", result="QVariant")
    def get_pending_ai_review(self, path: Any) -> dict:
        return self.consume_ai_edit_snapshot(path)

    @Slot(result="QVariant")
    def get_ai_edit_reviews(self) -> list:
        if self._backend and hasattr(self._backend, "ai_review_manager") and self._backend.ai_review_manager:
            return self._backend.ai_review_manager.get_ai_edit_reviews()
        return []

    @Slot("QVariant", result="QVariant")
    @Slot("QVariant", "QVariant", result="QVariant")
    @Slot("QVariant", "QVariant", bool, result="QVariant")
    @Slot("QVariant", "QVariant", bool, "QVariant", result="QVariant")
    def accept_ai_edit(self, path: Any, revision: Any = "", automatic: bool = False, change: Any = None) -> dict:
        """Accept through the same journal for a manual or automatic decision; with ``change``
        (the first line of the change on screen) only that change, and the rest stay in review."""
        if automatic and not self.ai_auto_mode():
            return {"success": False, "error": "Auto Mode is off. You can review this edit manually."}
        p_str = str(path or "")
        rev_str = str(revision or "") if revision is not None else ""
        try:
            change = None if change is None or change == "" or automatic else int(change)
        except (TypeError, ValueError):
            change = None
        if self._backend and hasattr(self._backend, "ai_review_manager") and self._backend.ai_review_manager:
            res = self._backend.ai_review_manager.accept_ai_edit(p_str, rev_str, change)
            if res.get("success") and res.get("partial"):
                return res  # The file is unchanged and the review stays open on its other changes.
            if res.get("success"):
                if hasattr(self._backend, "ai_watcher") and self._backend.ai_watcher:
                    self._backend.ai_watcher.note_user_save(p_str, res.get("appliedContent"))
                try:
                    from main.qt.signals import signals as sig_bus
                    sig_bus.ai_review_resolved.emit(p_str)
                except Exception:
                    pass
                if not automatic and not self.ai_auto_mode():
                    file_name = Path(p_str).name
                    self._backend.emit("notification", {
                        "title": "AI Edit Accepted",
                        "message": f"Applied changes to {file_name}",
                        "type": "success",
                    })
            return res
        return {"success": False, "error": "No backend"}

    @Slot("QVariant", result="QVariant")
    @Slot("QVariant", "QVariant", result="QVariant")
    def reject_ai_edit(self, path: Any, revision: Any = "") -> dict:
        """User clicked Reject / Decline on the AI review bar."""
        p_str = str(path or "")
        rev_str = str(revision or "") if revision is not None else ""
        if self._backend and hasattr(self._backend, "ai_review_manager") and self._backend.ai_review_manager:
            res = self._backend.ai_review_manager.reject_ai_edit(p_str, rev_str)
            if res.get("success"):
                note_text = getattr(self._backend, "note_editor_text", None)
                if callable(note_text) and res.get("beforeExists", True):
                    note_text(p_str, str(res.get("appliedContent", "")))  # Unsaved text kept here starts from it.
                if hasattr(self._backend, "ai_watcher") and self._backend.ai_watcher:
                    self._backend.ai_watcher.note_user_save(p_str, res.get("appliedContent"))
                try:
                    from main.qt.signals import signals as sig_bus
                    sig_bus.ai_review_resolved.emit(p_str)
                except Exception:
                    pass
                if not self.ai_auto_mode():
                    file_name = Path(p_str).name
                    self._backend.emit("notification", {
                        "title": "AI Edit Rejected",
                        "message": f"Restored original {file_name}",
                        "type": "warning",
                    })
            return res
        return {"success": False, "error": "No backend"}

    @Slot(result=bool)
    def ai_auto_mode(self) -> bool:
        """Settings → AI Assistant → Auto Mode: the review bar accepts each edit itself."""
        from main.core.config import get_ai_auto_mode
        return get_ai_auto_mode()

    @Slot("QVariant", result="QVariant")
    def accept_pending_ai_edit(self, path: Any) -> dict:
        return self.accept_ai_edit(path, "")

    @Slot("QVariant", result="QVariant")
    def reject_pending_ai_edit(self, path: Any) -> dict:
        return self.reject_ai_edit(path, "")

    @Slot(result="QVariant")
    def get_ai_history_state(self) -> dict:
        if self._backend and hasattr(self._backend, "ai_review_manager") and self._backend.ai_review_manager:
            return self._backend.ai_review_manager.get_ai_history_state()
        return {"canUndo": False, "canRedo": False}

    @Slot(result="QVariant")
    @Slot("QVariant", result="QVariant")
    def undo_ai_edit_decision(self, force: Any = False) -> dict:
        if self._backend and hasattr(self._backend, "ai_review_manager") and self._backend.ai_review_manager:
            res = self._backend.ai_review_manager.undo_ai_edit_decision(bool(force))
            if res.get("success") and res.get("path") and hasattr(self._backend, "ai_watcher") and self._backend.ai_watcher:
                self._backend.ai_watcher.note_user_save(res["path"], res.get("appliedContent"))
            return res
        return {"success": False, "error": "No backend"}

    @Slot(result="QVariant")
    @Slot("QVariant", result="QVariant")
    def redo_ai_edit_decision(self, force: Any = False) -> dict:
        if self._backend and hasattr(self._backend, "ai_review_manager") and self._backend.ai_review_manager:
            res = self._backend.ai_review_manager.redo_ai_edit_decision(bool(force))
            if res.get("success") and res.get("path") and hasattr(self._backend, "ai_watcher") and self._backend.ai_watcher:
                self._backend.ai_watcher.note_user_save(res["path"], res.get("appliedContent"))
            return res
        return {"success": False, "error": "No backend"}

    @Slot(result="QVariant")
    def undo_ai_decision(self) -> dict:
        return self.undo_ai_edit_decision(False)

    @Slot(result="QVariant")
    def redo_ai_decision(self) -> dict:
        return self.redo_ai_edit_decision(False)

    @Slot(result=bool)
    def unlock_editor(self) -> bool:
        """Force-unlock the Monaco editor (readOnly=false) and clear all AI lock flags."""
        return True  # Handled client-side by window.unlockEditorNow()

    # ── Called FROM Python → Monaco (via signals) ─────────────────────────

    def load_file_in_editor(self, file_path: str, content: str) -> None:
        """Trigger Monaco to open a file buffer."""
        self.file_loaded.emit(file_path, content)

    def set_editor_theme(self, theme: str) -> None:
        self.theme_changed.emit(theme)


class MonacoEditorPanel(QWidget):
    """
    Monaco editor embedded in a QWebEngineView.

    The editor HTML is loaded from ``src/editor/index.html`` using a
    ``file://`` URL (offline, no CDN). Communication uses QWebChannel.
    """

    def __init__(self, backend: "MCUWebBackendAPI", project_root: Path,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self._backend = backend
        self._project_root = project_root
        self._editor_html = project_root / "src" / "editor" / "index.html"
        from src.modules.recovery import RecoveryBudget
        self._renderer_recovery = RecoveryBudget(delays=(0.5, 1.5, 4.0), window=120)
        self._recovery_pending = False

        from main.core.config import get_autosave_settings
        self._autosave_enabled, self._autosave_delay = get_autosave_settings()
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.timeout.connect(self._on_autosave_timeout)
        # Geometry changes from splitters, detach/attach and native window
        # state can arrive in a burst.  One queued Monaco layout avoids
        # repeatedly repainting QWebEngine's canvas (the visible black flash).
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self._flush_layout)

        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._recovery_notice = QWidget(self)
        notice_layout = QHBoxLayout(self._recovery_notice)
        self._recovery_text = QLabel()
        self._recovery_text.setWordWrap(True)
        notice_layout.addWidget(self._recovery_text, 1)
        retry = QPushButton("Reload editor")
        retry.clicked.connect(self._manual_editor_reload)
        notice_layout.addWidget(retry)
        self._recovery_notice.hide()
        layout.addWidget(self._recovery_notice)

        # ── QWebEngineView ──────────────────────────────────────────────────
        self._viewport = QWidget(self)
        self._view = QWebEngineView(self._viewport)
        self._view.setProperty("mcuTextPointer", True)

        # Configure WebEngine settings for local file access + offline Monaco
        settings = self._view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)

        from src.modules.runtime_resources import performance_profile
        self._performance = performance_profile()

        settings.setAttribute(
            QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled,
            not self._performance.low_memory
        )
        settings.setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, False)

        # Utilize lightweight in-memory cache for Monaco offline assets (16 MB saves ~112MB RAM)
        profile = self._view.page().profile()
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        profile.setHttpCacheMaximumSize(16 * 1024 * 1024)

        # Lock WebEngine page zoom factor to 1.0 (prevent Chromium zoom accelerator from corrupting flexbox layout)
        page = self._view.page()
        if hasattr(page, "zoomFactorChanged"):
            page.zoomFactorChanged.connect(self._on_zoom_factor_changed)

        if hasattr(self._view, "renderProcessTerminated"):
            self._view.renderProcessTerminated.connect(self._on_render_process_terminated)

        # Intercept Ctrl + / Ctrl - / Ctrl 0 / Ctrl Wheel before Chromium zoom accelerator
        self._view.installEventFilter(self)
        focus_proxy = self._view.focusProxy()
        if focus_proxy:
            focus_proxy.installEventFilter(self)

        # ── QWebChannel ─────────────────────────────────────────────────────
        self._channel = QWebChannel(self._view.page())
        self._bridge  = EditorBridgeAPI(self._backend, parent=self)
        self._channel.registerObject("editorBridge", self._bridge)
        self._view.page().setWebChannel(self._channel)

        # Hook page load to inject the webchannel init script
        self._view.loadFinished.connect(self._on_load_finished)

        # Ensure page background matches active theme to prevent white flash
        try:
            from main.core.config import get_theme_mode
            # pyrefly: ignore [missing-import]
            from PySide6.QtGui import QColor
            bg_col = editor_page_background(get_theme_mode())
            self._view.page().setBackgroundColor(QColor(bg_col))
            self._view.setStyleSheet(f"background-color: {bg_col};")
        except Exception:
            pass

        layout.addWidget(self._viewport, 1)
        self._resizing = QTimer(self, singleShot=True, interval=200)
        self._resizing.timeout.connect(lambda: self._fit_web_view(settled=True))
        self._view_geometry = EmbeddedGeometryWatcher(self._viewport, self._fit_web_view)
        self._fit_web_view()

        self._backdrop = PageBackdrop(self._viewport, self._send_backdrop)
        self._load_editor()

    def _fit_web_view(self, settled: bool = False) -> None:
        if not isValid(self._view):
            return
        rect = self._viewport.rect()
        ratio = self._viewport.devicePixelRatioF()
        if 0 < ratio < 1:
            # Below 100%, Qt WebEngine uses the device-pixel size as its logical
            # paint bounds. Grow its backing surface inside the clipping parent.
            # PageBackdrop gives Monaco the visible pane's logical dimensions.
            rect.setWidth(math.ceil(rect.width() / ratio))
            rect.setHeight(math.ceil(rect.height() / ratio))
        view = self._view.geometry()
        if rect == view:
            return
        if not settled and self._view.isVisible():
            # Chromium draws a new size some frames late, and a growing pane showed the gap. While a
            # drag lasts the view keeps spare room, clipped by the pane, and fits once the pane rests.
            dragging = self._resizing.isActive() or QApplication.mouseButtons() != Qt.MouseButton.NoButton
            self._resizing.start()
            if dragging:
                room = self.screen().size() / min(1, ratio)
                rect.setWidth(max(view.width(), room.width() if rect.width() > view.width() else 0))
                rect.setHeight(max(view.height(), room.height() if rect.height() > view.height() else 0))
        if rect != view:
            self._view.setGeometry(rect)

    def _send_backdrop(self, backdrop: dict[str, float]) -> None:
        if isValid(self._view):
            self._view.page().runJavaScript(f"window.setGlassBackdrop?.({json.dumps(backdrop)})")

    def _load_editor(self) -> None:
        self._project_files_generation = 0
        if self._editor_html.exists():
            url = QUrl.fromLocalFile(str(self._editor_html.resolve()))
            query = QUrlQuery()
            query.addQueryItem("renderer", self._bridge.begin_renderer_load())
            # Seed the first paint and initial Monaco construction. Waiting for
            # loadFinished repaints the wrong theme/font before the workspace
            # can apply its preferences, especially on slower cold storage.
            from main.core.config import get_theme_mode, get_editor_font_size, get_editor_auto_pairs
            query.addQueryItem("theme", get_theme_mode())
            query.addQueryItem("font", str(get_editor_font_size()))
            query.addQueryItem("autopairs", "1" if get_editor_auto_pairs() else "0")
            query.addQueryItem("constrained", "1" if self._performance.constrained else "0")
            backdrop = page_backdrop_for(self._viewport)
            dimensions = ("width", "height", "x", "y", "radius", "hostWidth", "hostHeight")
            query.addQueryItem("backdrop", ",".join(str(backdrop[name]) for name in dimensions))
            url.setQuery(query)
            self._view.load(url)
        else:
            # Fallback: blank page with error message
            self._view.setHtml(
                "<html><body style='background:#0d1117;color:#e74c3c;font-family:Consolas;padding:20px;'>"
                f"<h2>Monaco editor not found</h2>"
                f"<p>Expected: <code>{self._editor_html}</code></p>"
                "</body></html>"
            )

    @Slot(bool)
    def _on_load_finished(self, ok: bool) -> None:
        if not ok:
            self._recover_editor("The offline editor could not load.")
            return
        self._recovery_notice.hide()
        self._backdrop.forget()  # Whatever it was told while loading went with the old page.
        if not getattr(self, "_startup_timing_written", False):
            self._startup_timing_written = True
            from src.modules import startup_timing
            startup_timing.mark("editor_loaded")
            startup_timing.write()
        focus_proxy = self._view.focusProxy()
        if focus_proxy:
            focus_proxy.installEventFilter(self)

        # Ensure QWebChannel and project loading runs in JS
        self._view.page().runJavaScript(_WEBCHANNEL_INIT_JS)
        self._view.page().runJavaScript(
            f"window.setPerformanceMode?.({json.dumps(self._performance.constrained)})"
        )

        # Apply configured editor font size
        try:
            from main.core.config import get_editor_font_size
            self.set_font_size(get_editor_font_size())
        except Exception:
            pass

        # Apply active theme immediately upon page load
        try:
            from main.core.config import get_theme_mode
            self.set_theme(get_theme_mode())
        except Exception:
            pass

        # If an active file is set in the backend, activate its tab
        if self._backend and self._backend.active_file_path:
            self.open_file(self._backend.active_file_path)

        # Check if there is an active pending review to present in editor
        if self._backend and hasattr(self._backend, "ai_review_manager") and self._backend.ai_review_manager:
            reviews = self._backend.ai_review_manager.get_ai_edit_reviews()
            if reviews:
                QTimer.singleShot(700, lambda: self.trigger_ai_review(reviews[0].get("path", "")))

    @Slot(str)
    def trigger_ai_review(self, file_path: str) -> None:
        """Trigger Monaco to reload the active file with diff highlights and show the review banner."""
        if not file_path:
            return
        path_json = json.dumps(str(file_path))
        js = (
            f"if (typeof window.reloadActiveFileWithDiff === 'function') {{"
            f"  window.reloadActiveFileWithDiff({path_json});"
            f"}}"
        )
        self._view.page().runJavaScript(js)

    def open_file(self, file_path: str) -> None:
        """Activate the file tab in Monaco, or reload project if not present."""
        if not file_path:
            return
        path_json = json.dumps(str(file_path))
        js = (
            "(() => { const activate = () => {"
            " Promise.resolve(window.__mcuInitialProjectLoad).then(() => {"
            f"  if (typeof window.activateProjectFile === 'function' && !window.activateProjectFile({path_json})) {{"
            "   window.safeLoadProject?.().then(() => {"
            f"    window.activateProjectFile?.({path_json});"
            "   });"
            "  }"
            " }); };"
            " if (window.__mcuInitialProjectLoad || window.pywebview?.api) activate();"
            " else window.addEventListener('pywebviewready', activate, {once: true});"
            "})()"
        )
        self._view.page().runJavaScript(js)

    def reload_project(self) -> None:
        """Trigger Monaco to reload project files and tabs."""
        self._project_files_generation = getattr(self, "_project_files_generation", 0) + 1
        js = (
            f"window.invalidateProjectFileOperations?.({self._project_files_generation}, "
            f"{json.dumps(str(getattr(self._backend, 'sketch_dir_path', '') or ''))}, "
            f"{json.dumps(self._bridge._renderer_token)});"
            "if (typeof window.safeLoadProject === 'function') { "
            "  window.safeLoadProject(); "
            "} else if (typeof window.loadProject === 'function') { "
            "  window.loadProject(); "
            "}"
        )
        self._view.page().runJavaScript(js)

    def reload_from_disk(self) -> None:
        """Start the editor page afresh from the saved files: no open buffer, saved or not, survives."""
        self._bridge._buffer_snapshots.clear()
        self._bridge.recovery_complete()
        if self._backend:
            self._backend.modified_files.clear()
        self._load_editor()

    def reload_cloud_snapshot(self, *, callback=None, failure_callback=None) -> None:
        """Apply only an explicitly confirmed pull to all open source buffers."""
        if getattr(self, "_cloud_reload_pending", None):
            if failure_callback:
                failure_callback()
            return
        self._project_files_generation = getattr(self, "_project_files_generation", 0) + 1
        self._view.page().runJavaScript(
            f"window.invalidateProjectFileOperations?.({self._project_files_generation}, "
            f"{json.dumps(str(getattr(self._backend, 'sketch_dir_path', '') or ''))}, "
            f"{json.dumps(self._bridge._renderer_token)});"
        )
        import uuid
        token = uuid.uuid4().hex
        renderer_token = self._bridge._renderer_token
        reload_started = False
        self._cloud_reload_pending = token
        self._bridge._buffer_snapshots.clear()
        self._bridge._recovery_buffers.clear()

        def finished(received, success):
            if received != token or self._cloud_reload_pending != token:
                return
            # A reply from the page replaced during Pull cannot certify the
            # replacement's models or release its editor reload lock.
            success = bool(success and reload_started and renderer_token
                           and renderer_token == self._bridge._renderer_token)
            self._cloud_reload_pending = None
            self._bridge.cloud_reload_finished.disconnect(finished)
            self._bridge.cloud_project_files_ready.disconnect(files_ready)
            if success:
                if self._backend:
                    self._backend.modified_files.clear()
                if callback:
                    callback()
            elif failure_callback:
                failure_callback()

        def files_ready(received, manifest):
            nonlocal reload_started
            if received != token or self._cloud_reload_pending != token:
                return
            if renderer_token != self._bridge._renderer_token or not renderer_token or manifest.get("success") is not True:
                finished(token, False)
                return
            reload_started = True
            self._view.page().runJavaScript(
                "(async () => { let ok = false; try {"
                " if (typeof window.reloadCloudSnapshot === 'function') {"
                f"  ok = (await window.reloadCloudSnapshot({json.dumps(manifest)})) === true; }}"
                " } catch (error) { console.error(error); }"
                f" if (window.editorBridge) window.editorBridge.finish_cloud_reload({json.dumps(token)}, ok);"
                "})()"
            )

        self._bridge.cloud_reload_finished.connect(finished)
        self._bridge.cloud_project_files_ready.connect(files_ready)
        QTimer.singleShot(30000, self, lambda: finished(token, False))
        if not self._bridge.request_cloud_project_files(token):
            finished(token, False)

    def set_theme(self, theme_name: str) -> None:
        """Change the Monaco editor colour theme."""
        try:
            # pyrefly: ignore [missing-import]
            from PySide6.QtGui import QColor
            bg_col = editor_page_background(theme_name)
            self._view.page().setBackgroundColor(QColor(bg_col))
            self._view.setStyleSheet(f"background-color: {bg_col};")
        except Exception:
            pass
        theme_json = json.dumps(str(theme_name))
        js = f"if (typeof window.setEditorTheme === 'function') {{ window.setEditorTheme({theme_json}); }}"
        self._view.page().runJavaScript(js)

    def _on_zoom_factor_changed(self, factor: float) -> None:
        """Lock web page zoom factor to 1.0 so Monaco font size changes don't zoom the outer page."""
        if abs(factor - 1.0) > 0.01:
            self._view.setZoomFactor(1.0)
            self.force_layout()

    def _on_render_process_terminated(self, termination_status: Any, exit_code: int) -> None:
        self._bridge.begin_buffer_recovery()
        self._recover_editor(f"Editor renderer stopped (exit {exit_code}).")

    def _recover_editor(self, reason):
        if self._recovery_pending:
            return
        delay = self._renderer_recovery.next_delay()
        if delay is None:
            message = reason + " Automatic recovery stopped after repeated failures. Reopen the project or restart the app."
        else:
            message = reason + f" Reloading in {delay:g}s; recent unsaved buffer snapshots will be restored."
            self._recovery_pending = True
            QTimer.singleShot(int(delay * 1000), self._recovery_reload)
        self._recovery_text.setText(message)
        self._recovery_notice.show()
        if self._backend:
            self._backend.emit("notification", {"title": "Editor recovery", "message": message, "type": "warning"})

    def _recovery_reload(self):
        self._recovery_pending = False
        self._load_editor()

    def _manual_editor_reload(self):
        if self._recovery_pending:
            return
        from src.modules.recovery import RecoveryBudget
        self._renderer_recovery = RecoveryBudget(window=120)
        self._bridge.begin_buffer_recovery()
        self._recovery_reload()

    def _step_font_size(self, delta: int) -> None:
        """Step editor font size independently from monitor font size."""
        current = getattr(self, "_current_font_size", None)
        if current is None:
            try:
                from main.core.config import get_editor_font_size
                current = int(get_editor_font_size())
            except Exception:
                current = 13
        if delta == 0:
            new_sz = 13
        else:
            new_sz = max(6, min(48, current + delta))
        try:
            from main.core.config import set_editor_font_size
            if set_editor_font_size(new_sz) is False:
                from main.qt.preferences import report_preference_failure
                report_preference_failure("Editor font size")
                return
            self._current_font_size = new_sz
            from main.qt.signals import signals as sig_bus
            if hasattr(sig_bus, "editor_font_size_changed"):
                sig_bus.editor_font_size_changed.emit(new_sz)
        except Exception:
            from main.qt.preferences import report_preference_failure
            report_preference_failure("Editor font size")
            return
        self.set_font_size(new_sz)

    def eventFilter(self, watched: QObject, event: Any) -> bool:
        if event.type() == QEvent.Type.KeyPress:
            modifiers = event.modifiers()
            has_ctrl = bool(modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier))
            if has_ctrl:
                key = event.key()
                text = event.text()
                if key == Qt.Key.Key_F and modifiers & Qt.KeyboardModifier.ShiftModifier:
                    self.show_project_search()
                    return True
                elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal) or text in ("+", "="):
                    self._step_font_size(1)
                    return True
                elif key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore) or text in ("-", "_"):
                    self._step_font_size(-1)
                    return True
                elif key == Qt.Key.Key_0 or text == "0":
                    self._step_font_size(0)
                    return True
        elif event.type() == QEvent.Type.Wheel:
            modifiers = event.modifiers()
            has_ctrl = bool(modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier))
            if has_ctrl:
                # A touchpad pinch arrives as Ctrl+wheel: neither zooms the editor or its page.
                # The font size changes with Ctrl + and Ctrl - only.
                return True
        elif event.type() == QEvent.Type.NativeGesture:
            # Touchpad pinch, rotate and smart-zoom gestures never scale the editor page.
            return True

        return super().eventFilter(watched, event)

    def set_font_size(self, size: int) -> None:
        """Update Monaco editor font size."""
        try:
            sz = max(6, min(48, int(size)))
        except (ValueError, TypeError):
            sz = 13
        self._current_font_size = sz
        js = (
            f"if (typeof window.setEditorFontSize === 'function') {{ "
            f"  window.setEditorFontSize({sz}); "
            f"}} else if (window.editorInstance) {{ "
            f"  window.editorInstance.updateOptions({{ fontSize: {sz} }}); "
            f"  if (typeof window.editorInstance.layout === 'function') window.editorInstance.layout(); "
            f"}}"
        )
        self._view.page().runJavaScript(js)
        QTimer.singleShot(40, self.force_layout)

    def trigger_save(self) -> None:
        self._view.page().runJavaScript(
            "if (typeof window.saveActiveFile === 'function') { window.saveActiveFile(); }"
        )

    def request_workspace_save(self, all_files: bool = False) -> None:
        """Find the original workspace through a detached window's Qt parent."""
        owner = _editor_workspace(self)
        save = getattr(owner, "_shortcut_save_all" if all_files else "_shortcut_save", None)
        if callable(save):
            save()

    def trigger_save_all(
        self,
        callback: Optional[Callable[[], None]] = None,
        failure_callback: Optional[Callable[[], None]] = None,
    ) -> None:
        # runJavaScript returns before an async Promise resolves. A WebChannel
        # acknowledgement is required before Compile/Upload can consume disk files.
        if getattr(self, "_save_pending", None):
            if failure_callback:
                failure_callback()
            return
        import uuid
        token = uuid.uuid4().hex
        failures = self._bridge._save_failure_count
        self._save_pending = token

        def finished(received, success):
            if received != token or self._save_pending != token:
                return
            self._save_pending = None
            self._bridge.save_finished.disconnect(finished)
            success = success and self._bridge._save_failure_count == failures
            if success and callback:
                callback()
            elif not success and self._backend:
                self._backend.emit("console:log", {"text": "Save All failed or timed out. Check the editor before compiling or uploading.", "tag": "error", "newline": True})
            if not success and failure_callback:
                failure_callback()

        self._bridge.save_finished.connect(finished)
        QTimer.singleShot(30000, self, lambda: finished(token, False))
        js = (
            "(async () => {"
            " let ok = false; try {"
            "  if (typeof window.saveAllFilesSafe === 'function') { await window.saveAllFilesSafe(); }"
            "  else if (typeof window.saveAllFiles === 'function') { await window.saveAllFiles(); }"
            "  else { throw new Error('Editor is not ready'); }"
            "  ok = true; } catch (error) { console.error(error); }"
            f" if (window.editorBridge) window.editorBridge.finish_save_request({json.dumps(token)}, ok);"
            "})()"
        )
        self._view.page().runJavaScript(js)

    def trigger_reload(self) -> None:
        """Reload through Monaco's own model and dirty-tab bookkeeping."""
        self._view.page().runJavaScript(
            "(async () => { let ok = false; try {"
            " if (typeof window.reloadActiveFile === 'function') {"
            "   ok = (await window.reloadActiveFile()) === true; }"
            " } catch (error) { console.error(error); }"
            " if (window.editorBridge) window.editorBridge.finish_reload_request(ok);"
            "})()"
        )

    def _schedule_autosave(self) -> None:
        """Debounce auto-save when user edits text in Monaco."""
        if getattr(self._backend, "is_ghost_sketch", False) is True:
            return
        if not getattr(self, "_autosave_enabled", False):
            return
        delay = getattr(self, "_autosave_delay", 1500)
        if hasattr(self, "_autosave_timer"):
            self._autosave_timer.start(delay)

    def _on_autosave_timeout(self) -> None:
        """Trigger background file save on debounce expiration."""
        if getattr(self._backend, "is_ghost_sketch", False) is True:
            return
        if getattr(self, "_autosave_enabled", False):
            if self._backend and hasattr(self._backend, "ai_review_manager") and self._backend.ai_review_manager:
                if self._backend.ai_review_manager.has_any_pending_ai_edits():
                    return
            self.trigger_save_all()

    @Slot(bool, int)
    def _on_autosave_settings_changed(self, enabled: bool, delay_ms: int) -> None:
        """Update auto-save state dynamically without restart."""
        self._autosave_enabled = enabled
        self._autosave_delay = max(200, delay_ms)
        if not enabled and hasattr(self, "_autosave_timer"):
            self._autosave_timer.stop()

    def connect_signals(self, sig_bus, *, connect_theme: bool = True) -> None:
        """Connect to global Qt signal bus."""
        sig_bus.editor_load_file.connect(self.open_file)
        sig_bus.editor_goto_line.connect(self.goto_line)
        sig_bus.editor_set_theme.connect(self.set_theme)
        sig_bus.project_updated.connect(self._on_project_updated)
        sig_bus.project_files_updated.connect(self._on_project_files_updated)
        if hasattr(sig_bus, "editor_font_size_changed"):
            sig_bus.editor_font_size_changed.connect(self.set_font_size)
        if connect_theme and hasattr(sig_bus, "theme_changed"):
            sig_bus.theme_changed.connect(self.set_theme)
        if hasattr(sig_bus, "autosave_settings_changed"):
            sig_bus.autosave_settings_changed.connect(self._on_autosave_settings_changed)
        if hasattr(sig_bus, "editor_auto_pairs_changed"):
            sig_bus.editor_auto_pairs_changed.connect(self.set_auto_pairs)
        if hasattr(sig_bus, "ai_auto_mode_changed"):
            sig_bus.ai_auto_mode_changed.connect(self._on_ai_auto_mode_changed)
        if hasattr(sig_bus, "ai_review_requested"):
            sig_bus.ai_review_requested.connect(self.trigger_ai_review)
        if hasattr(sig_bus, "ai_review_resolved"):
            sig_bus.ai_review_resolved.connect(self._on_ai_review_resolved)
        if hasattr(sig_bus, "ai_review_cancelled"):
            sig_bus.ai_review_cancelled.connect(self._on_ai_review_cancelled)
        if hasattr(sig_bus, "ai_edits_reverted"):
            sig_bus.ai_edits_reverted.connect(self._on_ai_edits_reverted)
        if hasattr(sig_bus, "ai_project_bound"):
            sig_bus.ai_project_bound.connect(self._on_ai_project_bound)

    @Slot(bool)
    def set_auto_pairs(self, enabled: bool) -> None:
        self._view.page().runJavaScript(f"window.setEditorAutoPairs?.({json.dumps(enabled)})")

    @Slot(bool)
    def _on_ai_auto_mode_changed(self, enabled: bool) -> None:
        """Apply visibility immediately and accept any eligible waiting edit."""
        self._view.page().runJavaScript(f"window.applyAiAutoMode?.({json.dumps(enabled)})")

    @Slot(str)
    def _on_ai_review_resolved(self, _path: str) -> None:
        """After accept/reject, guarantee the editor is writable (safety flush)."""
        self._view.page().runJavaScript(
            "if (typeof window.unlockEditorNow === 'function') { window.unlockEditorNow(); }"
        )

    @Slot(str, bool)
    def _on_ai_review_cancelled(self, path: str, exists: bool) -> None:
        """The AI took its edit back before a decision: the bar closes and the tab reads the file again."""
        self._view.page().runJavaScript(f"window.onAiReviewCancelled?.({json.dumps(path)}, {json.dumps(exists)})")

    @Slot()
    def _on_ai_project_bound(self) -> None:
        """The page outlives a sketch: its bar starts over with the reviews and history of the one open now."""
        self._view.page().runJavaScript("window.resetAiReviewForProject?.()")

    @Slot(list)
    def _on_ai_edits_reverted(self, files: list) -> None:
        """Show the reverted text in its own tabs; the file on disk is already written."""
        paths = [str(item["path"]) for item in files if item.get("exists")]
        changed = any(item.get("shapeChanged") for item in files)
        names = ", ".join(str(item.get("fileName", "")) for item in files[:3])
        self._view.page().runJavaScript(
            f"window.reloadRevertedFiles?.({json.dumps(paths)}, {json.dumps(changed)}, {json.dumps(names)})")

    @Slot(dict)
    def _on_project_updated(self, payload: dict) -> None:
        """Handle project folder change or new sketch creation."""
        if payload.get("operation") == "ghost_saved" and payload.get("preserve_buffers"):
            self.promote_ghost_paths(payload)
            return
        self._bridge.retain_current_project_buffers()
        search = getattr(self, "_search_dialog", None)
        if search and self._backend and search.project != Path(self._backend.sketch_dir_path):
            search.close()
            search.deleteLater()
            self._search_dialog = None
        self.reload_project()
        active = payload.get("active_file")
        if active:
            self.open_file(active)

    def promote_ghost_paths(self, payload: dict, callback=None, failure_callback=None) -> None:
        """Acknowledge relocation before a Save-and-close may retire the page."""
        mapping = payload.get("path_mapping")
        if (not self._backend or not isinstance(mapping, dict) or not mapping
                or payload.get("path") != str(self._backend.sketch_dir_path)
                or not all(isinstance(old, str) and isinstance(new, str)
                           for old, new in mapping.items())):
            if failure_callback:
                failure_callback()
            return
        renderer = self._bridge._renderer_token
        fingerprint = (renderer, payload["path"], json.dumps(mapping, sort_keys=True))
        if getattr(self, "_ghost_promotion_receipt", None) == fingerprint:
            if callback:
                callback()
            return
        pending = getattr(self, "_ghost_promotion_pending", None)
        if pending:
            if pending["fingerprint"] == fingerprint:
                pending["callbacks"].append((callback, failure_callback))
            elif failure_callback:
                failure_callback()
            return

        import uuid
        token = uuid.uuid4().hex
        state = {"token": token, "fingerprint": fingerprint,
                 "callbacks": [(callback, failure_callback)]}
        self._ghost_promotion_pending = state
        self._bridge.remap_project_paths(mapping)
        self._project_files_generation = getattr(self, "_project_files_generation", 0) + 1
        generation = self._project_files_generation
        search = getattr(self, "_search_dialog", None)
        if search:
            search.close()
            search.deleteLater()
            self._search_dialog = None
        self._search_active_snapshot = {}

        def finished(received, received_renderer, success):
            if received != token or getattr(self, "_ghost_promotion_pending", None) is not state:
                return
            success = bool(success and renderer and received_renderer == renderer
                           and self._bridge._renderer_token == renderer
                           and str(self._backend.sketch_dir_path) == payload["path"])
            self._ghost_promotion_pending = None
            self._bridge.ghost_paths_promoted.disconnect(finished)
            if success:
                self._bridge.retain_current_project_buffers()
                self._ghost_promotion_receipt = fingerprint
            for succeeded, failed in state["callbacks"]:
                handler = succeeded if success else failed
                if handler:
                    handler()

        self._bridge.ghost_paths_promoted.connect(finished)
        QTimer.singleShot(30000, self, lambda: finished(token, renderer, False))
        change = dict(payload, renderer=renderer, generation=generation)
        self._view.page().runJavaScript(
            f"window.invalidateProjectFileOperations?.({generation}, {json.dumps(payload['path'])}, {json.dumps(renderer)});"
            "Promise.resolve(window.__mcuInitialProjectLoad).then(() => "
            f"window.promoteGhostProject?.({json.dumps(change)})).then(ok => "
            f"window.editorBridge?.finish_ghost_path_promotion({json.dumps(token)}, {json.dumps(renderer)}, ok === true))"
            ".catch(error => { console.error('Ghost Sketch relocation failed:', error); "
            f"window.editorBridge?.finish_ghost_path_promotion({json.dumps(token)}, {json.dumps(renderer)}, false); }});"
        )

    @Slot(dict)
    def _on_project_files_updated(self, payload: dict) -> None:
        """Apply only the affected tab while retaining every other source model."""
        if (not self._backend or payload.get("path") != str(self._backend.sketch_dir_path)):
            return
        removed = payload.get("old_file") if payload.get("operation") == "rename" else (
            payload.get("file") if payload.get("operation") == "delete" else "")
        if removed:
            key = str(Path(removed).resolve())
            self._bridge._buffer_snapshots.pop(key, None)
            self._bridge._recovery_buffers.pop(key, None)
        search = getattr(self, "_search_dialog", None)
        if search and not search._closed:
            search._queue_search()
        change = dict(payload, renderer=self._bridge._renderer_token,
                      generation=getattr(self, "_project_files_generation", 0))
        token_json = json.dumps(self._bridge._renderer_token)
        self._view.page().runJavaScript(
            "Promise.resolve(window.__mcuInitialProjectLoad).then(() => "
            f"window.reconcileProjectFiles?.({json.dumps(change)})).then(ok => "
            f"window.editorBridge?.finish_project_file_refresh({token_json}, {json.dumps(payload['path'])}, ok === true))"
            ".catch(error => { console.error('Editor file refresh failed:', error); "
            f"window.editorBridge?.finish_project_file_refresh({token_json}, {json.dumps(payload['path'])}, false); }});"
        )

    def goto_line(self, file_path: str, line_no: int) -> None:
        """Navigate to file and scroll to line in Monaco editor."""
        self.goto_location(file_path, line_no)

    def goto_location(self, file_path: str, line_no: int, column: int = 1, end_column: int = 1) -> None:
        """Wait for file activation before positioning a search result."""
        line_no, column = max(1, int(line_no)), max(1, int(column))
        end_column = max(column, int(end_column))
        self._navigate_source({"path": str(file_path or ""), "line": line_no,
                               "column": column, "endLine": line_no,
                               "endColumn": end_column, "reveal": "center"})

    def _navigate_source(self, location: dict) -> None:
        host = self.window()
        if host is not None:
            if host.isMinimized():
                host.showNormal()
            reveal_editor = getattr(host, "reveal_editor_for_navigation", None)
            if callable(reveal_editor):
                reveal_editor()
            host.raise_()
            host.activateWindow()
        self._view.setFocus(Qt.FocusReason.OtherFocusReason)
        self._view.page().runJavaScript(f"window.navigateToSource?.({json.dumps(location)})")

    def show_project_search(self) -> None:
        """Search current text without saving files or changing dirty tabs."""
        if not self._backend or not self._backend.sketch_dir_path:
            return
        requested_project = Path(self._backend.sketch_dir_path)
        requested_buffers = dict(self._bridge._buffer_snapshots)

        def show(snapshot):
            if isinstance(snapshot, str):
                try:
                    snapshot = json.loads(snapshot)
                except (ValueError, TypeError):
                    snapshot = {}
            snapshot = snapshot if isinstance(snapshot, dict) else {}
            project = Path(self._backend.sketch_dir_path)
            if project != requested_project:
                return
            search = getattr(self, "_search_dialog", None)
            if search is None or search.project != project or search.parentWidget() is not self.window():
                if search:
                    search.close()
                    search.deleteLater()
                from main.qt.project_search import ProjectSearchDialog
                search = ProjectSearchDialog(project, self._search_buffers, self.goto_location, self.window())
                self._search_dialog = search
            snapshot["buffer_present"] = snapshot.get("path") in requested_buffers
            snapshot["buffer_baseline"] = requested_buffers.get(snapshot.get("path"))
            self._search_active_snapshot = snapshot
            search.open_search(str(snapshot.get("selection", "")))

        self._view.page().runJavaScript(
            "(() => { const editor = window.editorInstance, model = editor?.getModel();"
            " const tab = document.querySelector('#tab-bar .tab.active');"
            " if (!model || !tab?._filePath) return '{}';"
            " const selection = editor.getSelection();"
            " const snapshot = {path: tab._filePath, selection: selection &&"
            " model.getValueLengthInRange(selection) <= 512 ? model.getValueInRange(selection) : ''};"
            " if (model.getValueLength() <= 2 * 1024 * 1024) snapshot.content = model.getValue();"
            " return JSON.stringify(snapshot); })()", show
        )

    def _search_buffers(self) -> dict[str, str]:
        buffers = dict(self._bridge._buffer_snapshots)
        active = getattr(self, "_search_active_snapshot", {})
        # The last keystroke can still be crossing WebChannel at shortcut time.
        # Use the renderer snapshot only if no newer edit/save has arrived.
        path = active.get("path")
        unchanged = ((path in buffers) == active.get("buffer_present", False)
                     and buffers.get(path) == active.get("buffer_baseline"))
        if path and "content" in active and unchanged:
            buffers[active["path"]] = active["content"]
        elif not unchanged:
            self._search_active_snapshot = {}
        return buffers

    def force_layout(self) -> None:
        """Queue one Monaco geometry pass after a Qt resize/show burst."""
        if (not self.isVisible() or not hasattr(self, "_view") or not self._view
                or not self._view.isVisible()):
            return
        self._layout_timer.start(0)

    def _flush_layout(self) -> None:
        """Ask the page to coalesce its Monaco layout without repainting Qt."""
        if (not self.isVisible() or not hasattr(self, "_view") or not self._view
                or not self._view.isVisible()):
            return
        page = self._view.page()
        if not page:
            return
        js = (
            "if (typeof window.forceEditorLayout === 'function') {"
            "  window.forceEditorLayout();"
            "} else if (window.editorInstance && typeof window.editorInstance.layout === 'function') {"
            "  window.editorInstance.layout();"
            "}"
        )
        page.runJavaScript(js)

    def has_input_focus(self) -> bool:
        """Include Chromium's native focus proxy when preserving editor focus."""
        focused = QApplication.focusWidget()
        return bool(focused and (focused is self._view or self._view.isAncestorOf(focused)))

    def restore_input_focus(self) -> None:
        """Restore only an explicitly preserved editing focus, without reloading."""
        if not self.isVisible() or not self._view.isEnabled():
            return
        self._view.setFocus(Qt.FocusReason.OtherFocusReason)
        self._view.page().runJavaScript(
            "if (window.editorInstance?.getModel()) { window.editorInstance.focus(); }"
        )

    def showEvent(self, event) -> None:
        """Schedule a stable Monaco layout when the existing panel is shown."""
        super().showEvent(event)
        self.force_layout()

    @property
    def bridge(self) -> EditorBridgeAPI:
        return self._bridge
