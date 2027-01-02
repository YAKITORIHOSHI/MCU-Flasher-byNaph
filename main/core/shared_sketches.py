"""Shared Sketch: a cloud sketch that other people open by an ID.

The owner shares one version of a cloud sketch. Its copy lies at ``/shared_sketches/<ID>``, apart from the owner's
account, and opens either a chosen number of times or always. The database rules keep the count, not this program:
they let nobody list the IDs, give out the files only after a counted use, and refuse a use past the limit.
An ID tells its kind: ``mc-flshr-sktch-`` for a sketch, ``mc-flshr-simul-`` for a project of MCU Simulator.

Methods touch the network and belong on a worker thread, as those of ``CloudSketchService`` do.
"""
from __future__ import annotations

import concurrent.futures.thread
import os
import re
import secrets
import shutil
import time
import uuid
from pathlib import Path

from main.core.cloud_sketch_service import (
    CIRCUIT_SUFFIX, CloudDenied, CloudError, CloudSketchService, _io_path, _is_simulator_project, _safe_id,
    _sketch_path, _validate_snapshot, _working_folder_name,
)

FOLDER = "SHARED"
SKETCH, SIMULATOR = "sktch", "simul"
PERMANENT = 0  # The limit of an ID that always works.
MAX_USES = 100000
MAX_SHARES = 100
# Without the characters that read alike: 0 and O, 1, l and I.
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
_ID = re.compile(r"(?<![A-Za-z0-9])mc-flshr-(sktch|simul)-([A-Za-z0-9]{8})(?![A-Za-z0-9])", re.IGNORECASE)
_CLAIM_SECONDS = 100  # The rules give out the files for two minutes after a use.
NOT_READY = "Shared sketches are not switched on in the cloud yet. Try again later."


def new_share_id(kind: str) -> str:
    return f"mc-flshr-{kind}-" + "".join(secrets.choice(_ALPHABET) for _ in range(8))


def read_share_id(text: str) -> str:
    """The ID in what a person typed or pasted, also from the middle of a message."""
    found = _ID.search(str(text or ""))
    if not found:
        raise CloudError("Enter an ID such as mc-flshr-sktch-AbCd2345.")
    return f"mc-flshr-{found.group(1).lower()}-{found.group(2)}"


def share_kind(share_id: str) -> str:
    return share_id.split("-")[2]


def uses_text(row: dict) -> str:
    """How far an ID is used, as its owner reads it."""
    used = row["used"]
    if row["limit"] == PERMANENT:
        return "Permanent · " + ("not used yet" if not used else f"used {used} time{'' if used == 1 else 's'}")
    return f"Used {used} of {row['limit']} time{'' if row['limit'] == 1 else 's'}" + (" · used up" if used >= row["limit"] else "")


def offer_text(row: dict) -> str:
    """What an ID gives, as the person who entered it reads it before it takes a use."""
    count, left = row["file_count"], row["limit"] - row["used"]
    return f"{row['name']} · {count} file{'' if count == 1 else 's'}\n" + (
        "This ID is permanent." if row["limit"] == PERMANENT else
        f"This ID works {left} more time{'' if left == 1 else 's'}. Opening it takes one.")


class SharedSketches:
    def __init__(self, service: CloudSketchService):
        self._service = service
        self._claimed: dict[tuple[str, str], float] = {}  # (account, ID) -> when its use was counted

    # ── For the person who shares ────────────────────────────────────────────

    def create(self, sketch_id: str, limit: int) -> dict:
        """Share the version that the cloud holds now. ``limit``: how often the ID works, or PERMANENT."""
        if type(limit) is not int or not PERMANENT <= limit <= MAX_USES:
            raise CloudError(f"Choose between 1 and {MAX_USES} uses, or a permanent ID.")
        service = self._service
        with service._lock:
            record, _ = service._record(sketch_id)
            meta = record["meta"]
            files = record["versions"]["r" + str(meta["revision"])]["files"]
            sources = _validate_snapshot(files)  # also leaves out an AGENTS.md from an older MCU Flasher
            files = {key: {name: entry[name] for name in ("name", "content", "sha256")}
                     for key, entry in files.items() if entry["name"] in sources}
            if len(self._index()) >= MAX_SHARES:
                raise CloudError(f"This account already shares {MAX_SHARES} IDs. Stop sharing one first.")
            share_id = new_share_id(SIMULATOR if _is_simulator_project(sources) else SKETCH)
            now = int(time.time() * 1000)
            info = {"name": meta["name"], "file_count": len(files), "created_at": now, "limit": limit}
            self._patch_root({
                f"shared_sketches/{share_id}": {"owner": service._uid, "info": info, "used": 0, "files": files},
                f"users/{service._uid}/shared_ids/{share_id}": {"sketch_id": sketch_id, "created_at": now}})
            return {"id": share_id, "sketch_id": sketch_id, "used": 0, **info}

    def rows(self, sketch_id: str | None = None) -> list[dict]:
        """The account's shared IDs, or those of one cloud sketch, newest first."""
        with self._service._lock:
            index = {share_id: entry for share_id, entry in self._index().items()
                     if sketch_id is None or entry["sketch_id"] == sketch_id}
            if not index:
                return []
            with concurrent.futures.thread.ThreadPoolExecutor(max_workers=2, thread_name_prefix="cloud-shared") as pool:
                found = list(pool.map(self._look_up, index))
            return sorted((dict(row, sketch_id=index[row["id"]]["sketch_id"]) for row in found if row),
                          key=lambda row: row["created_at"], reverse=True)

    def stop(self, share_ids: str | list[str]) -> None:
        """Remove shared copies: their IDs open nothing from now on. Copies that people already have stay theirs."""
        share_ids = [share_ids] if isinstance(share_ids, str) else list(share_ids)
        service = self._service
        with service._lock:
            if share_ids:
                self._patch_root({path: None for share_id in map(read_share_id, share_ids)
                                  for path in (f"shared_sketches/{share_id}", f"users/{service._uid}/shared_ids/{share_id}")})

    def stop_sketch(self, sketch_id: str | None = None) -> None:
        """Stop every ID of one cloud sketch, or of the whole account."""
        with self._service._lock:
            self.stop([share_id for share_id, entry in self._index().items()
                       if sketch_id is None or entry["sketch_id"] == sketch_id])

    # ── For the person who has an ID ─────────────────────────────────────────

    def look_up(self, text: str) -> dict:
        """What an ID opens: its name, kind, limit and count. Uses nothing."""
        share_id = read_share_id(text)
        with self._service._lock:
            row = self._look_up(share_id)
        if row is None:
            raise CloudError("No shared sketch has this ID. Check its letters, capitals included, "
                             "or ask for a new ID: its owner may have stopped sharing it.")
        if row["limit"] != PERMANENT and row["used"] >= row["limit"] and not self._has_claim(share_id):
            raise CloudError(f"This ID was for {row['limit']} use{'' if row['limit'] == 1 else 's'}, and "
                             f"{'it is' if row['limit'] == 1 else 'all are'} used. Ask its owner for a new one.")
        return row

    def download(self, text: str) -> Path:
        """Use the ID once and save its sketch as a new local folder in SHARED."""
        service = self._service
        with service._lock:
            row = self.look_up(text)
            share_id = row["id"]
            if not self._has_claim(share_id):
                try:
                    self._request("PATCH", f"shared_sketches/{share_id}",
                                  {"used": {".sv": {"increment": 1}}, f"claims/{service._uid}": {".sv": "timestamp"}})
                except CloudDenied as error:
                    if error.token:
                        raise
                    self.look_up(share_id)  # says that it was stopped, or that someone else had its last use
                    raise
                self._claimed[service._uid, share_id] = time.monotonic()
            for last in (False, False, True):
                try:
                    files, _ = self._request("GET", f"shared_sketches/{share_id}/files")
                    break
                except CloudDenied:
                    raise
                except CloudError:
                    if last:
                        raise CloudError("The download stopped before it was complete. Try the same ID again now: "
                                         "for a short while that takes no second use.") from None
            folder = self._save(row["name"], _validate_snapshot(files))
            self._claimed.pop((service._uid, share_id), None)
            return folder

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _has_claim(self, share_id: str) -> bool:
        counted = self._claimed.get((self._service._uid, share_id))
        return counted is not None and time.monotonic() - counted < _CLAIM_SECONDS

    def _request(self, method: str, path: str, payload=None):
        try:
            return self._service._cloud(method, path, payload)
        except CloudDenied as error:
            if error.token:
                raise
            raise CloudDenied(NOT_READY) from None

    def _patch_root(self, changes: dict) -> None:
        self._request("PATCH", "", changes)

    def _index(self) -> dict:
        value, _ = self._service._database("GET", "shared_ids")
        return {share_id: entry for share_id, entry in value.items()
                if _ID.fullmatch(share_id) and isinstance(entry, dict) and isinstance(entry.get("sketch_id"), str)
                } if isinstance(value, dict) else {}

    def _look_up(self, share_id: str) -> dict | None:
        info, _ = self._request("GET", f"shared_sketches/{share_id}/info")
        if info is None:
            return None
        used, _ = self._request("GET", f"shared_sketches/{share_id}/used")
        if (not isinstance(info, dict) or not isinstance(info.get("name"), str)
                or any(type(number) is not int for number in
                       (used, info.get("limit"), info.get("created_at"), info.get("file_count")))):
            raise CloudError("The cloud returned an invalid shared sketch.")
        return {"id": share_id, "kind": share_kind(share_id), "used": used,
                **{key: info.get(key) for key in ("name", "file_count", "created_at", "limit")}}

    def _save(self, name: str, sources: dict[str, bytes]) -> Path:
        """Write a new folder in SHARED whose main sketch has the folder's name. Nothing is ever replaced."""
        root = self._service._cloud_source_root().parent / FOLDER
        io_root = _io_path(root)
        if io_root.is_symlink():
            raise CloudError("The SHARED folder cannot be a symbolic link.")
        staging = io_root / (".mcu-shared-" + uuid.uuid4().hex)
        try:
            staging.mkdir(parents=True)
            for filename, content in sources.items():
                path = _sketch_path(staging, filename)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            taken = {item.name.casefold() for item in io_root.iterdir()}
            stem = _working_folder_name(name)
            folder = next(candidate for number in range(len(taken) + 1)
                          if (candidate := stem + (f" ({number})" if number else "")).casefold() not in taken)
            _name_main(staging, folder)
            os.rename(staging, io_root / folder)
        except OSError as error:
            raise CloudError(f"The shared sketch could not be saved in {root}. {error.strerror or ''}".strip()) from None
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return root / folder


def _name_main(folder: Path, name: str) -> None:
    """Give the main sketch, or the circuit of a Simulator project, the name that its folder gets."""
    from main.core.sketch_project import inspect_sketch_root
    circuits = [item for item in folder.iterdir() if item.suffix.lower() == CIRCUIT_SUFFIX]
    if _is_simulator_project(item.name for item in folder.iterdir()):
        main = circuits[0]
    else:
        source = inspect_sketch_root(folder).get("source")
        main = Path(source) if source else None
        if main is None or main.name == "main.py":
            return
    for item in {main, *(circuit for circuit in circuits if circuit.stem == main.stem)}:
        target = folder / (name + item.suffix)
        if not os.path.lexists(target):
            os.rename(folder / item.name, target)
