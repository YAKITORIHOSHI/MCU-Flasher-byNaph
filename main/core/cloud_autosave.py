"""Cloud Auto-Save: a background poll pushes a linked cloud sketch's saved changes.

It works only with Auto-Save on and never holds a local save: Auto-Save writes the
edits first, then a push sends them. It skips while the app compiles, uploads,
synchronizes or waits on AI review, waits for a quiet CPU, and pushes at most once
per the seconds chosen in Settings (15 by default). It looks every POLL_SECONDS, so a
new choice applies at once.
"""
from __future__ import annotations

import threading
import time

POLL_SECONDS = 5
CPU_READY_PERCENT = 70.0
# A saved sign-in that could not be restored (no network yet at startup) is tried again this often.
RESTORE_RETRY_SECONDS = 60


def _cpu_ready() -> bool:
    try:
        import psutil
        return psutil.cpu_percent(interval=None) < CPU_READY_PERCENT
    except Exception:
        return True


class CloudAutoSave:
    def __init__(self, backend, stop: threading.Event):
        self._backend = backend
        self._stop = stop
        self._last_push = None
        self._restore_at = None  # When the saved sign-in may be restored next; "never" once there is none.
        self._reported = set()  # Push failures already shown, so each one is told once a run.
        self._paused = None  # (sketch id, local revision) whose cloud copy moved on elsewhere
        self.pushing_path = ""
        threading.Thread(target=self._run, name="MCU_CloudAutoSave", daemon=True).start()

    def _run(self) -> None:
        from main.core.cloud_sketch_service import CloudError
        while not self._stop.wait(POLL_SECONDS):
            try:
                self.tick()
            except CloudError as error:
                self._report(str(error))  # The next poll tries again.
            except Exception:
                pass  # A file mid-save: the next poll tries again.

    def _report(self, message: str) -> None:
        """Tell why a push failed, once per reason, instead of retrying in silence."""
        if not message or message in self._reported:
            return
        self._reported.add(message)
        self._backend.emit("notification", {
            "title": "Cloud Auto-Save could not push", "type": "warning",
            "message": f"{message} Auto-Save keeps trying."})

    def _restore(self, service, now: float) -> None:
        """Restore a saved sign-in, again each minute while the network is down; never after sign-out."""
        from main.core.cloud_sketch_service import CloudDenied, CloudError
        if self._restore_at == "never" or (self._restore_at is not None and now < self._restore_at):
            return
        self._restore_at = now + RESTORE_RETRY_SECONDS
        try:
            if not service.restore_session():
                self._restore_at = "never"  # Nothing saved; signing in from the Cloud panel still works.
        except CloudDenied as error:
            if error.token:
                self._restore_at = "never"  # The saved session expired: only signing in again helps.
        except CloudError:
            pass  # Offline or the vault is locked: the next minute tries again.

    def tick(self, now: float | None = None) -> str:
        """One poll; returns what it did."""
        from main.core.cloud_sketch_service import CloudConflict, _root_snapshot, _source_hashes, read_project_link
        from main.core.config import get_cloud_autosave, get_cloud_autosave_seconds
        backend = self._backend
        now = time.monotonic() if now is None else now
        root = getattr(backend, "sketch_dir_path", None)
        if not root or not get_cloud_autosave():
            return "off"
        if self._last_push is not None and now - self._last_push < get_cloud_autosave_seconds():
            return "waiting"
        review = getattr(backend, "ai_review_manager", None)
        if (backend.is_busy or getattr(backend, "active_operation", None) is not None
                or getattr(backend, "_current_op_phase", None) is not None
                or (review is not None and review.has_any_pending_ai_edits()) or not _cpu_ready()):
            return "busy"
        if any(list(getattr(backend, "modified_files", {}).values())):
            return "unsaved"  # Auto-Save goes first: the cloud gets the sketch as it stands in the editor.
        link = read_project_link(root)
        if not link:
            return "not linked"
        service = backend.cloud_sketch_service
        if not service.is_authenticated:
            self._restore(service, now)
        if not service.is_authenticated or link["uid"] != service.account_info.get("uid"):
            return "signed out"
        if self._paused == (link["sketch_id"], link["revision"]):
            return "paused"
        if link.get("sha256") == _source_hashes(_root_snapshot(root)):
            return "saved"
        activity = {"backend": id(backend)}
        self.pushing_path = str(root)
        try:
            backend.emit("project:cloud_autosave", activity)
            meta = service.push_project(root, link["sketch_id"], link["revision"])
        except CloudConflict:
            self._paused = (link["sketch_id"], link["revision"])
            backend.emit("notification", {
                "title": "Cloud Auto-Save paused", "type": "warning",
                "message": f"{link.get('name') or 'This sketch'} changed in the cloud. "
                           "Pull it with the Cloud button; Auto-Save continues after that."})
            return "conflict"
        finally:
            self.pushing_path = ""
            backend.emit("project:cloud_autosave", activity)
        refresh = getattr(backend, "refresh_cloud_project_link", None)
        if callable(refresh):
            refresh()
        self._reported.clear()  # A later failure is news again.
        if meta.get("revision") == link["revision"]:
            return "saved"  # The cloud already held these sources: only the link was refreshed.
        self._last_push = now
        return "pushed"
