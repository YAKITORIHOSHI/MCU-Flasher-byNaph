"""Lite's Cloud section: the account's Cloud sketches, opened here to compile and upload, and Shared Sketch.

The main app's CloudSketchService does the work in the main app's Cloud folder, so a Cloud sketch has one
copy on this computer whichever window opened it. Lite never edits that copy: it downloads it, brings an
unedited copy up to the newest revision, and saves the open sketch to Cloud as a new Cloud sketch.
Shared Sketch makes IDs for Cloud sketches, and saves what someone else's ID opens in the SHARED folder.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import threading

from isolation import writable_here

_WORKING = {
    "state": "Checking your Cloud account…", "sign_in": "Signing in…", "sign_out": "Signing out…",
    "list": "Loading your Cloud sketches…", "open": "Opening the Cloud sketch…", "upload": "Saving to Cloud…",
    "shared_look": "Looking for it…", "shared_open": "Saving the shared sketch…", "shares_of": "Loading its IDs…",
    "share": "Generating the ID…", "unshare": "Stopping the ID…",
}


def _when(value):
    try:
        return datetime.fromtimestamp(float(value) / 1000).strftime("%b %d, %Y %H:%M")
    except (ValueError, OSError, TypeError, OverflowError):
        return ""


def _row(row):
    detail = f"Updated {_when(row.get('updated_at'))}" if _when(row.get("updated_at")) else "Cloud sketch"
    count = row.get("file_count")
    if isinstance(count, int):
        detail += f" · {count} file{'' if count == 1 else 's'}"
    return {"id": row["id"], "name": str(row.get("name") or "Cloud sketch"), "revision": row["revision"],
            "detail": detail, "language": str(row.get("language", ""))}


def _open_in_another_window(folder):
    """True when another Lite window or a main-app window has folder open."""
    from main.core import config
    folders = list(config.get_occupied_folders())
    folders += [inst.get("active_sketch_dir") for pid, inst in config._peer_instances()
                if inst.get("active_sketch_dir") and config._instance_is_alive(pid, inst, {})]
    for value in folders:
        try:
            if Path(value).resolve() == folder.resolve():
                return True
        except (OSError, TypeError, ValueError):
            continue
    return False


class LiteCloud:
    """One Cloud request at a time, off the command loop; each ends with one "cloud" event."""

    def __init__(self, output, download_root, source, *, service=None):
        self.output = output
        self.download_root = Path(download_root)
        self.source = source  # () -> this window's open sketch folder, or None
        self._service = service
        self._restored = False
        self._sketches = []
        self._shared = {}  # what the entered ID opens
        self._shares = {}  # the chosen Cloud sketch and its IDs
        self._running = threading.Lock()

    def organize(self):
        """Sketches and simulator projects have folders of their own in the Cloud folder."""
        from main.core.cloud_folders import organize_downloads
        with writable_here(self.download_root):
            organize_downloads(self.download_root)

    @property
    def service(self):
        if self._service is None:
            from main.core.cloud_sketch_service import CloudSketchService
            # Lite's engine copy names a private download folder; Cloud sketches stay in the main app's.
            self._service = CloudSketchService(source_root_provider=lambda: self.download_root)
        return self._service

    def account(self):
        """The signed-in service for Secret Keys, restoring a saved session once as the Cloud tab does;
        None when signed out."""
        with self._running:  # Not while a Cloud request is using the service.
            service = self.service
            if service.configured and not service.is_authenticated and not self._restored:
                self._restored = True
                service.restore_session()
            return service if service.is_authenticated else None

    def request(self, request):
        action = str(request.get("action", ""))
        if action not in _WORKING:
            raise ValueError("Unknown Cloud request")
        if not self._running.acquire(blocking=False):
            raise RuntimeError("Wait for the Cloud request to finish")
        threading.Thread(target=self._run, args=(action, request), name="LiteCloud", daemon=True).start()

    def _run(self, action, request):
        result = {"message": "", "failed": False}
        try:
            # The main app's Cloud folder sits under the shared download folder Lite otherwise keeps read-only.
            with writable_here(self.download_root):
                result.update(getattr(self, "_" + action)(request) or {})
        except Exception as exc:
            from main.core.cloud_sketch_service import CloudNameConflict
            result.update(message=str(exc) or "The Cloud request could not finish. Try again.", failed=True)
            if isinstance(exc, CloudNameConflict):
                result["conflict"] = {"name": exc.name, "matches": [_row(row) for row in exc.matches if row.get("id")]}
        try:
            state = self.state()
        except Exception as exc:
            state = {"configured": False, "signed_in": False}
            result.update(message=result["message"] or str(exc), failed=True)
        finally:
            self._running.release()
        self.output.send("cloud", {**state, **result, "busy": False})

    def state(self):
        service = self.service
        signed_in = service.is_authenticated
        return {"configured": service.configured, "signed_in": signed_in,
                "email": service.account_info.get("email", "") if signed_in else "",
                "secure": bool(service.secure_storage_status[0]),
                "sketches": self._sketches if signed_in else [], "shared": self._shared if signed_in else {},
                "shares": self._shares if signed_in else {}}

    def _list(self, _request=None):
        self._sketches = [_row(row) for row in self.service.list_sketches()[:100]]

    def _state(self, _request):
        service = self.service
        if service.configured and not service.is_authenticated and not self._restored:
            self._restored = True  # One saved-session restore per window, as the main app's Cloud panel does.
            service.restore_session()
        if service.is_authenticated:
            self._list()

    def _sign_in(self, request):
        account = self.service.sign_in(str(request.get("email", "")), str(request.get("password", "")),
                                       remember_me=request.get("remember") is True)
        self._list()
        return {"message": f"Signed in as {account.get('email', '')}."}

    def _sign_out(self, _request):
        self.service.sign_out()
        self._sketches, self._shared, self._shares = [], {}, {}
        return {"message": "Signed out. Sketches on this computer are kept."}

    def _open(self, request):
        from main.core.cloud_sketch_service import CloudError, CloudLocalConflict, read_project_link
        service = self.service
        # "sketch", not "id": the window numbers every request it sends in "id".
        row = next((row for row in self._sketches if row["id"] == request.get("sketch")), None)
        if row is None:
            raise CloudError("Refresh the Cloud list, then choose the sketch again.")
        try:
            working = Path(service.working_directory(row["id"], row["name"], simulator=False))
        except CloudLocalConflict as conflict:
            # A sketch of this name is already on this computer: it opens, and is never replaced.
            self.output.send("cloud:open", {"path": conflict.root})
            return {"message": f"A sketch named {row['name']} is already saved on this computer, so that copy "
                               "opens. Replace it from Cloud Sketches in MCU Flasher if you want the cloud version."}
        link = read_project_link(working)
        message = ""
        if link is None:
            working = Path(service.pull_project(row["id"], destination=working))
            message = f"Downloaded {row['name']}."
        else:
            # The hidden sketch IDs tell whether this computer's copy and Cloud still hold the same sketch.
            edited, moved = service.local_copy_state(working, row["id"])
            unedited = not edited
        if link is not None and moved:
            source = self.source()
            mine = source is not None and Path(source).resolve() == working.resolve()
            if unedited and (mine or not _open_in_another_window(working)):
                service.pull_project(row["id"], destination=working)
                message = f"{row['name']} now holds Cloud revision {row['revision']}."
            elif not unedited:
                message = (f"This computer's copy of {row['name']} has changes that are not in Cloud, so it opens as "
                           "it is. Push or pull it in MCU Flasher.")
            else:
                message = (f"{row['name']} is open in another window, so it opens as it is. "
                           "Pull its newer revision there.")
        self.output.send("cloud:open", {"path": str(working)})
        return {"message": message}

    def _upload(self, request):
        from main.core.cloud_sketch_service import CloudError
        source = self.source()
        if source is None:
            raise CloudError("Open a sketch first: Save to Cloud copies the open sketch to your Cloud.")
        if request.get("replace"):
            options = {"replace_id": str(request["replace"]), "expected_revision": int(request.get("revision", 0))}
        else:
            options = {"duplicate": request.get("copy") is True}
        meta = self.service.upload_project(source, **options)
        self._list()
        return {"message": f"Saved {meta.get('name', Path(source).name)} to Cloud."}

    def _share_id(self, request):
        """The entered ID; one of a simulator project belongs to MCU Simulator."""
        from main.core.cloud_sketch_service import CloudError
        from main.core.shared_sketches import SKETCH, read_share_id, share_kind
        share = read_share_id(request.get("share"))
        if share_kind(share) != SKETCH:
            raise CloudError("This ID opens a project of MCU Simulator. Enter it under Shared Sketch there.")
        return share

    def _shared_look(self, request):
        from main.core.shared_sketches import offer_text
        self._shared = {}
        row = self.service.shared.look_up(self._share_id(request))
        self._shared = {"id": row["id"], "detail": offer_text(row)}

    def _shared_open(self, request):
        folder = self.service.shared.download(self._share_id(request))
        self._shared = {}
        self.output.send("cloud:open", {"path": str(folder)})
        return {"message": f"Saved {folder.name} in your SHARED folder."}

    def _shares_of(self, request):
        from main.core.shared_sketches import uses_text
        sketch = str(request.get("sketch", ""))
        self._shares = {"sketch": sketch, "ids": [
            {"id": row["id"], "detail": f"{uses_text(row)} · made {_when(row['created_at'])}"}
            for row in self.service.shared.rows(sketch)]}

    def _share(self, request):
        uses = request.get("uses")
        made = self.service.shared.create(str(request.get("sketch", "")), uses if type(uses) is int else -1)["id"]
        self._shares_of(request)
        return {"message": f"{made} is ready, and it is copied.", "made": made}

    def _unshare(self, request):
        from main.core.shared_sketches import read_share_id
        share = read_share_id(request.get("share"))
        self.service.shared.stop(share)
        self._shares_of(request)
        return {"message": f"{share} no longer works."}
