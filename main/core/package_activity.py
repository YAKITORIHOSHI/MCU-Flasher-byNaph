"""Deliver separate downloader jobs through the existing backend notification bus."""
from __future__ import annotations

from src.modules.package_jobs import TERMINAL, JobReader


_STOPPED = {"failed": "failed", "interrupted": "stopped", "cancelled": "cancelled"}


def milestone(snapshot, transition):
    """The notification a stage change earns: download completed, then installation (a library) or
    preparation (a board) completed, or where it stopped. The progress card shows every other stage."""
    stage, name, seq = transition["stage"], snapshot["title"], int(transition["seq"])
    before = [entry.get("stage") for entry in snapshot.get("history", [])
              if isinstance(entry, dict) and int(entry.get("seq", 0)) < seq]
    library = snapshot.get("kind") == "library"
    downloading = "downloading" in before and before[-1] in ("downloading", "verifying")
    what = "Installation" if library else "Preparation"
    if stage in _STOPPED:
        level, title = ("warning" if stage == "cancelled" else "error"), f"{'Download' if downloading else what} {_STOPPED[stage]}"
        message = f"{name}: {transition['message']}"
    elif downloading and stage not in ("downloading", "verifying"):
        level, title, message = "success", "Download completed", f"{name} was downloaded and verified."
    elif stage == "ready" and library and "extracting" in before:
        level, title, message = "success", "Installation completed", f"{name} is installed and ready for your sketches."
    elif stage in ("ready", "unavailable") and not library and "preparing" in before:
        level = "success" if stage == "ready" else "warning"
        title, message = "Preparation completed", f"{name}: {transition['message']}"
    else:
        return None
    return {"id": f"package_{snapshot['job_id']}_{seq}", "category": "library_install" if library else "board_install",
            "type": level, "title": title, "message": message,
            "details": {"job_id": snapshot["job_id"], "stage": stage,
                        **(snapshot.get("details", {}) if stage == snapshot["stage"] else {})}}


class PackageActivityMonitor:
    def __init__(self, backend, stop, root=None):
        self.backend = backend
        self.stop = stop
        self.reader = JobReader(root)
        self.pending_refresh = False

    def poll(self):
        for snapshot, transitions in self.reader.read_updates():
            self.backend.emit("package:progress", snapshot)
            for transition in transitions:
                notice = milestone(snapshot, transition)
                if notice:
                    self.backend.emit("notification", notice)
            # A failed or stopped preparation may still have installed packages.
            if snapshot["stage"] in TERMINAL:
                self.pending_refresh = True
        if (self.pending_refresh and not self.backend.is_busy
                and not getattr(self.backend, "_catalog_refresh_running", False)):
            accepted = self.backend.refresh_board_catalog(invalidate_parsed=True)
            self.pending_refresh = accepted is False

    def run(self):
        failed = False
        while not self.stop.is_set():
            try:
                self.poll()
                failed = False
            except Exception as exc:
                if not failed:
                    self.backend.emit("notification", {"title": "Package progress", "type": "warning",
                                                        "message": f"Package progress could not be read: {exc}"})
                    failed = True
            self.stop.wait(.5)
