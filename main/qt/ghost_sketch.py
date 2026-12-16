"""Explicit permanent-save UI for temporary Ghost Sketch projects."""
from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (QApplication, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from main.core.ghost_sketch import DEFAULT_SKETCH_NAME, ghost_sketch_title, sketch_name_problem
from main.platforms.session_retirement import wait_for_sessions
from main.qt.glass import GlassDialog
from main.qt.session_confirmation import confirm_session_end


class GhostSaveDialog(GlassDialog):
    """Name the sketch and choose where it goes; the sketch's own folder is created for it.

    Like the Arduino IDE, the folder takes the sketch's name and so does the .ino holding
    setup() and loop(). A taken name becomes ``MySketch (1)``, ``(2)``… without a prompt.
    Only the name is checked here: storage is read by the save worker, never the GUI thread.
    """

    def __init__(self, parent=None, default_parent: str = "", name: str = DEFAULT_SKETCH_NAME,
                 *, micropython: bool = False):
        super().__init__(parent)
        self.setObjectName("ghost-save-dialog")
        caption = f"Save {ghost_sketch_title(micropython=True)}" if micropython else "Save sketch"
        self.setWindowTitle(caption)
        self.setModal(True)
        self._micropython = micropython
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        title = QLabel(caption, self)
        title.setProperty("role", "title")
        title.setWordWrap(True)
        layout.addWidget(title)
        form = QFormLayout()
        form.setSpacing(8)
        self.name_edit = QLineEdit(name, self)
        self.name_edit.setAccessibleName("Sketch name")
        self.name_edit.selectAll()
        form.addRow("Sketch name", self.name_edit)
        location = QWidget(self)
        row = QHBoxLayout(location)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.location_edit = QLineEdit(default_parent, location)
        self.location_edit.setAccessibleName("Save in folder")
        row.addWidget(self.location_edit, 1)
        browse = QPushButton("Browse…", location)
        browse.setAutoDefault(False)
        browse.clicked.connect(self._browse)
        row.addWidget(browse)
        form.addRow("Save in", location)
        layout.addLayout(form)
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        self.note.setObjectName("ghost-save-note")
        layout.addWidget(self.note)
        buttons = QDialogButtonBox(self)
        self.save_button = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        self.save_button.setProperty("role", "primary")
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.name_edit.textChanged.connect(self._describe)
        self.location_edit.textChanged.connect(self._describe)
        from main.qt.responsive import fit_dialog
        fit_dialog(self, (520, 250), (320, 200))
        self._describe()
        self.name_edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def sketch_name(self) -> str:
        return self.name_edit.text()

    def save_parent(self) -> str:
        return self.location_edit.text().strip()

    def problem(self) -> str:
        if not self.save_parent():
            return "Choose a folder to save the sketch in."
        return sketch_name_problem(self.sketch_name())

    def _describe(self, *_args) -> None:
        problem = self.problem()
        name = self.sketch_name()
        main = "main.py and its .venv" if self._micropython else f"{name}.ino as its main sketch"
        self.note.setText(problem or (f"Creates the folder '{name}' with {main}. "
                                      f"If that name is taken there, '{name} (1)', '{name} (2)'… is used."))
        self.save_button.setEnabled(not problem)

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Save sketch in", self.save_parent())
        if chosen:
            self.location_edit.setText(chosen)

    def _accept_if_valid(self) -> None:
        if not self.problem():
            self.accept()


def ask_ghost_save_location(parent, default_parent: str, *, micropython=False) -> tuple[str, str] | None:
    """(folder to save in, sketch name), or None when the user cancels."""
    dialog = GhostSaveDialog(parent, default_parent, micropython=micropython)
    try:
        if dialog.exec() != GhostSaveDialog.DialogCode.Accepted:
            return None
        return dialog.save_parent(), dialog.sketch_name()
    finally:
        dialog.deleteLater()


class GhostSketchController(QObject):
    """Keep temporary build flushes separate from the user's Save intent."""

    _saved = Signal(dict)
    _saved_cleanup_finished = Signal(str, str)

    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        self.is_saving = False
        self._callback = self._failure_callback = None
        self._locked_windows = []
        self._editor_enabled = None
        self._tools_enabled = None
        self._promotion_recovery = None
        self._save_warning = ""
        self._sketch_name = None
        self._retirements = ()
        self._session_deadline = 0.0
        self._session_timer = QTimer(self)
        self._session_timer.setInterval(40)
        self._session_timer.timeout.connect(self._check_session_retirements)
        self._restart_assistant = False
        self._leaving = False
        self._had_sessions = False
        self._sessions_ended = False
        self._saved.connect(self._finish_copy)
        self._saved_cleanup_finished.connect(self._finish_saved_cleanup)

    @property
    def temporary(self) -> bool:
        return getattr(self.workspace._backend, "is_ghost_sketch", False) is True

    @property
    def title(self) -> str:
        return ghost_sketch_title(micropython=getattr(self.workspace._backend, "is_micropython", False) is True)

    @property
    def needs_recovery(self) -> bool:
        return self._promotion_recovery is not None

    def confirm_leave(self, callback: Callable[[bool], None], *, closing: bool = False) -> None:
        """A successful build does not make a temporary project permanent."""
        if self.is_saving:
            callback(False)
            return
        if not self.temporary and not self.needs_recovery:
            callback(True)
            return
        parent = QApplication.activeModalWidget() or self.workspace
        warning = self._session_warning()
        if not self.needs_recovery and self.unchanged():
            # Nothing to keep, so no save question. Sessions end as for any sketch: unasked on
            # close, confirmed on a project switch.
            callback(closing or not warning or confirm_session_end(
                parent, "Switch project?", warning, "End Sessions and Switch"))
            return
        message = ("The saved project files are on disk. Choose Save to retry opening the project."
                   if self.needs_recovery else
                   f"This {self.title} has no permanent location. Save the project before leaving?")
        if warning:
            message += "\n\n" + warning
        choice = QMessageBox.question(
            parent, f"Save {self.title}?",
            message,
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if choice == QMessageBox.StandardButton.Save:
            self.request_save(callback=lambda: callback(True), failure_callback=lambda: callback(False),
                              leaving=True, confirmed_warning=warning)
        else:
            callback(choice == QMessageBox.StandardButton.Discard)

    def unchanged(self) -> bool:
        backend = self.workspace._backend
        from main.core.ghost_sketch import ghost_project_unchanged
        if not ghost_project_unchanged(getattr(backend, "sketch_dir_path", None)):
            return False
        # Text typed and then undone leaves a dirty flag but matches the untouched starter.
        bridge = getattr(getattr(self.workspace, "_editor_panel", None), "bridge", None)
        buffers = bridge.source_snapshots() if bridge is not None else {}
        for path, modified in (getattr(backend, "modified_files", None) or {}).items():
            if not modified:
                continue
            try:
                path = Path(path).resolve()
                text = buffers.get(str(path))
                if text is None or text.encode("utf-8") != path.read_bytes():
                    return False
            except (OSError, ValueError):
                return False
        return True

    def _session_warning(self):
        return getattr(self.workspace, "project_session_warning", lambda: "")()

    def request_save(self, callback=None, failure_callback=None, *, leaving=False, confirmed_warning="") -> None:
        if self.is_saving:
            return
        if self.needs_recovery:
            self._callback, self._failure_callback = callback, failure_callback
            self._leaving = leaving
            self.is_saving = True
            self.workspace._ghost_save_in_progress = True
            self._lock(True)
            self._apply_promotion(self._promotion_recovery)
            return
        if not self.temporary or self.workspace._is_busy():
            if failure_callback:
                failure_callback()
            return
        source = str(self.workspace._backend.sketch_dir_path)
        parent = QApplication.activeModalWidget() or self.workspace
        backend = self.workspace._backend
        options = {"micropython": True} if getattr(backend, "is_micropython", False) is True else {}
        chosen = ask_ghost_save_location(parent, backend.get_default_project_parent(), **options)
        if not chosen:
            if failure_callback:
                failure_callback()
            return
        destination, sketch_name = chosen
        warning = self._session_warning()
        if warning and warning != confirmed_warning:
            message = warning + "\n\nNew sessions will open in the saved folder."
            if not confirm_session_end(parent, "Reset sessions for the saved sketch?", message,
                                       "Save and Reset Sessions"):
                if failure_callback:
                    failure_callback()
                return
        # Recheck after the native modal dialog has processed workspace events.
        if (self.is_saving or not self.temporary or self.workspace._is_busy()
                or str(self.workspace._backend.sketch_dir_path) != source):
            if failure_callback:
                failure_callback()
            return
        self._callback, self._failure_callback = callback, failure_callback
        self._save_warning = ""
        self.is_saving = True
        self.workspace._ghost_save_in_progress = True
        self._source_project = source
        self._destination = destination
        self._sketch_name = sketch_name
        self._leaving = leaving
        self._had_sessions = bool(warning)
        self._sessions_ended = False
        self._retirements = ()
        self._restart_assistant = False
        self._lock(True)
        try:
            retire = getattr(self.workspace, "retire_project_sessions", None)
            if retire:
                self._restart_assistant, self._retirements = retire()
        except Exception as exc:
            self._fail(f"The project sessions could not stop. The Ghost Sketch remains open.\n\n{exc}")
            return
        self._session_deadline = time.monotonic() + 12.0
        self._check_session_retirements()

    def _check_session_retirements(self) -> None:
        if any(not retirement.done() for retirement in self._retirements):
            if time.monotonic() < self._session_deadline:
                if not self._session_timer.isActive():
                    self._session_timer.start()
                return
        self._session_timer.stop()
        try:
            wait_for_sessions(self._retirements, timeout=0)
        except Exception as exc:
            self._fail(f"The Ghost Sketch remains open. Its project sessions could not stop.\n\n{exc}")
            return
        self._sessions_ended = self._had_sessions
        self._retirements = ()
        try:
            self.workspace._editor_panel.trigger_save_all(
                callback=self._copy_project, failure_callback=self._flush_failed)
        except Exception as exc:
            self._fail(f"The editor could not save its temporary files: {exc}")

    def _lock(self, locked: bool, keep_editor_locked: bool = False) -> None:
        editor = self.workspace._editor_panel
        if locked:
            if self._editor_enabled is None:
                self._editor_enabled = editor.isEnabled()
                panels = (getattr(self.workspace, "_terminal_panel", None),
                          getattr(self.workspace, "_ai_panel", None))
                self._tools_enabled = [(panel, panel.isEnabled()) for panel in panels if panel is not None]
            windows = [self.workspace, getattr(self.workspace, "_detached_window", None)]
            self._locked_windows = [(window, window.isEnabled()) for window in windows if window is not None]
            for window, _ in self._locked_windows:
                window.setEnabled(False)
            script = ("if (window.editorInstance) { if (!Object.hasOwn(window, '__mcuGhostReadOnly')) { "
                      "window.__mcuGhostReadOnly = window.getRequestedEditorReadOnly?.() ?? window.editorInstance.getRawOptions().readOnly; } "
                      "window.editorInstance.updateOptions({readOnly:true}); }")
        else:
            for window, enabled in self._locked_windows:
                window.setEnabled(enabled)
            self._locked_windows = []
            if keep_editor_locked:
                editor.setEnabled(False)
                for panel, _ in self._tools_enabled or ():
                    panel.setEnabled(False)
                script = "window.editorInstance?.updateOptions({readOnly:true});"
            else:
                if self._editor_enabled is not None:
                    editor.setEnabled(self._editor_enabled)
                self._editor_enabled = None
                for panel, enabled in self._tools_enabled or ():
                    panel.setEnabled(enabled)
                self._tools_enabled = None
                script = ("if (window.editorInstance && Object.hasOwn(window, '__mcuGhostReadOnly')) { "
                          "window.editorInstance.updateOptions({readOnly:!!window.__mcuGhostReadOnly}); "
                          "delete window.__mcuGhostReadOnly; }")
        editor._view.page().runJavaScript(script)

    def _flush_failed(self) -> None:
        self._fail("The editor could not confirm all temporary files were saved. The Ghost Sketch remains open.")

    def _copy_project(self) -> None:
        backend = self.workspace._backend
        if str(backend.sketch_dir_path) != self._source_project or not self.temporary:
            self._fail("The project changed before it could be saved.")
            return

        def copy():
            try:
                result = backend.save_ghost_project(self._destination, sketch_name=self._sketch_name)
            except Exception as exc:
                result = {"success": False, "error": str(exc)}
            self._saved.emit(result)

        try:
            threading.Thread(target=copy, name="MCU_GhostSave", daemon=True).start()
        except RuntimeError as exc:
            self._fail(f"The project save could not start: {exc}")

    @Slot(dict)
    def _finish_copy(self, result: dict) -> None:
        if not self.is_saving:
            return
        if result.get("success") is not True:
            self._fail(result.get("error") or "The project could not be saved. The Ghost Sketch remains open.")
            return
        payload = result["project"]
        self._save_warning = str(result.get("warning") or "")

        self._apply_promotion(payload)

    def _apply_promotion(self, payload: dict) -> None:

        def applied():
            resume = getattr(self.workspace, "resume_project_sessions", None)
            if resume:
                try:
                    resume(payload["path"], self._restart_assistant and not self._leaving)
                except Exception:
                    self._save_warning = (self._save_warning + " "
                                          + "The sketch was saved. Reopen its tools to start fresh sessions.").strip()
            # Release only the exact temporary project after the retained models
            # have acknowledged their new source paths.
            self._promotion_recovery = None
            self._release_project(payload["old_path"], preserve_recovery=True, saved_path=payload["path"])

        def failed():
            self._promotion_recovery = payload
            self._fail(
                "The project files were saved. The temporary copy is still available. "
                "Press Save to retry opening the saved project.",
                keep_editor_locked=True,
            )

        self.workspace._editor_panel.promote_ghost_paths(
            payload, callback=applied,
            failure_callback=failed,
        )

    @Slot(str, str)
    def _finish_saved_cleanup(self, saved_path: str, cleanup_error: str) -> None:
        warning, self._save_warning = self._save_warning, ""
        if cleanup_error:
            warning = f"{warning or f'Saved to {saved_path}.'} {cleanup_error}"
        try:
            self.workspace._backend.emit("notification", {
                "title": f"{self.title} saved",
                "message": warning or f"Saved to {saved_path}",
                "type": "warning" if warning else "success"})
        except Exception:
            pass  # Reporting cannot veto already-published source files.
        leaving = self._leaving
        self._complete(True)
        # Refresh the editor from the saved folder (owner's ask), so every tab
        # reads the saved copy and nothing is left from the deleted Ghost.
        try:
            backend = self.workspace._backend
            if not leaving and str(backend.sketch_dir_path) == saved_path:
                self.workspace._editor_panel.reload_project()
        except Exception:
            pass  # The tabs already point at the saved paths.

    def _release_project(self, path: str, preserve_recovery: bool = False, *, retirements=(), saved_path="") -> None:
        backend = self.workspace._backend
        def release():
            error = ""
            try:
                wait_for_sessions(retirements)
                result = (backend.release_saved_ghost(path) if preserve_recovery
                          else backend.discard_ghost_project(path))
                if result.get("warning"):
                    backend.emit("notification", {
                        "title": "Ghost Sketch recovery retained" if result.get("retained") else "Ghost Sketch cleanup",
                        "message": result["warning"], "type": "warning"})
                if result.get("success") is not True:
                    error = result.get("error") or f"Could not remove the temporary sketch at {path}."
            except Exception as exc:
                error = f"Temporary sketch retained at {path}. {exc}"
            if saved_path:
                self._saved_cleanup_finished.emit(saved_path, error)
            elif error:
                try:
                    backend.emit("notification", {"title": "Temporary sketch kept", "message": error, "type": "warning"})
                except Exception:
                    pass  # Retain the temporary project when reporting is unavailable.
        try:
            # An accepted last-window close may end the Qt loop immediately.
            # Python must finish this owned deletion before normal process exit.
            threading.Thread(target=release, name="MCU_GhostCleanup", daemon=False).start()
        except RuntimeError:
            if saved_path:
                self._finish_saved_cleanup(saved_path, f"Could not remove the temporary sketch at {path}.")

    def discard_after_close(self, retirements=()) -> None:
        path = (self._promotion_recovery["old_path"] if self.needs_recovery else
                str(self.workspace._backend.sketch_dir_path))
        self._release_project(path, retirements=retirements)

    def release_after_switch(self, old_path: str) -> None:
        """Release only a project whose replacement has already been accepted."""
        if old_path and old_path != str(self.workspace._backend.sketch_dir_path):
            retirements = self.workspace.retiring_project_sessions()
            self._release_project(old_path, retirements=retirements)

    def _fail(self, message: str, keep_editor_locked: bool = False) -> None:
        # Notify before a caller's failure callback may close/delete its parent.
        failed = self._failure_callback
        self._failure_callback = None
        self._complete(False, keep_editor_locked=keep_editor_locked)
        if self._sessions_ended:
            message += "\n\nThe previous project sessions have ended."
        title = "Saved project could not open" if keep_editor_locked else "Ghost Sketch not saved"
        QMessageBox.warning(self.workspace, title, message)
        if failed:
            failed()

    def _complete(self, success: bool, keep_editor_locked: bool = False) -> None:
        callback = self._callback if success else self._failure_callback
        self._callback = self._failure_callback = None
        self._session_timer.stop()
        self._retirements = ()
        self._lock(False, keep_editor_locked=keep_editor_locked)
        self.is_saving = False
        self.workspace._ghost_save_in_progress = False
        toolbar = getattr(self.workspace, "_primary_toolbar", None)
        if toolbar is not None:
            toolbar._update_action_button_states()
        if callback:
            callback()
