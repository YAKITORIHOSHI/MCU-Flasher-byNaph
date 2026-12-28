#!/usr/bin/env python3
"""Accept and Reject for the edits an AI CLI in Lite's terminal makes to the open sketch.

Main's review manager and its way of finding edits, as they are, so both apps count and decide alike. Lite keeps
only the edits that wait for a decision, in its own state: no AI history, no Undo of a decision, and nothing new
in the sketch's folder. Edits made while the terminal is closed load without a question, as saves from the user's
usual editor always did."""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import threading

from isolation import writable_here

MAX_TEXT = 1024 * 1024  # What the code editor opens (MAX_EDIT_BYTES in worker.py).
# Removed and replaced lines sent with one edit; Main shows as many of a block.
BLOCK_LINES, BLOCK_CHARS, EDIT_LINES = 40, 400, 1200


def _shown(text):
    """Whether the code editor can show this text: Main reads bytes that are not UTF-8 as U+FFFD."""
    return "\ufffd" not in text and "\0" not in text and len(text.encode("utf-8", "replace")) <= MAX_TEXT


def _main_review(state, review):
    """Main's manager with its journal in Lite's state, and Main's edit watcher without Qt's timers."""
    from main.core.ai_review import AIEditWatcher, AIReviewManager, accept_one_change  # noqa: F401 - decides one by one

    class Manager(AIReviewManager):
        def _ensure_history_storage_locked(self):
            if self._ai_review_state_path is None:
                key = hashlib.sha256(os.path.normcase(str(self.project_dir)).encode()).hexdigest()[:20]
                self._ai_review_state_path = state / "reviews" / f"{key}.json"

        def _record_change_locked(self, payload, before, context):
            """Lite has no AI history."""

        def queue_ai_edit_snapshot(self, path, before_content, after_content, before_exists=True, after_exists=True,
                                   **options):
            if not self.has_pending_ai_edit(path) and not (review.watching and _shown(before_content)
                                                           and _shown(after_content)):
                return False
            # Main names a deleted file by its key, which Windows writes in lower case.
            path = review.names.get(self._path_key(path), path)
            return super().queue_ai_edit_snapshot(path, before_content, after_content, before_exists, after_exists,
                                                  **options)

    class Watch:
        SKETCH_EXTS = AIEditWatcher.SKETCH_EXTS
        _signature = staticmethod(AIEditWatcher._signature)
        _scan_project = AIEditWatcher._scan_project
        note_user_save = AIEditWatcher.note_user_save
        has_unsaved_changes = staticmethod(lambda _path: False)

        def __init__(self, project):
            self.project, self.review_manager = project, review.manager
            self._lock = threading.Lock()
            self._baseline_contents, self._baseline_mtimes, self._pending_settle = {}, {}, {}
            self._save_versions, self._user_operations = {}, set()
            self._baseline_ready = self._closed = False
            self._generation = 0
            self._prompt_context_after = math.inf  # Prompts belong to Main's AI history.

        def scan(self):
            with self._lock:
                request = (self._generation, self.project, self._baseline_ready, dict(self._baseline_contents),
                           dict(self._baseline_mtimes), {key: dict(item) for key, item in self._pending_settle.items()},
                           dict(self._save_versions), False)
            self._scan_project(request)
            return bool(self._pending_settle)

    return Manager(), Watch


class LiteReview:
    def __init__(self, state, output, log):
        self.output, self.log = output, log
        self.watching = False  # Lite's terminal has a shell.
        self.source = self.watch = None
        self.names = {}
        self._sent, self._guard = {}, threading.RLock()
        try:
            self.manager, self._watch = _main_review(state, self)
        except ImportError:  # The engine of an older Lite window: it loads every edit without a question.
            self.manager = None

    def open(self, source):
        """Another sketch: read what it holds now, and take up the edits left undecided."""
        if self.manager is None or self.source == source:
            return
        self.source, self.names = source, {}
        self.manager.bind_project(source)
        self.watch = self._watch(source)
        self.watch.scan()
        for item in self.manager.take_dismissed_reviews():
            self.log(f"Earlier AI edit of {item['fileName']} is no longer in review: the file changed while this sketch "
                     "was closed. It was kept as it is.")
        self._sent = {}
        self.publish(always=True)

    def note_names(self, files):
        """The sketch's file names as they are written, for the ones that get deleted."""
        if self.source is not None:
            self.names.update((self.manager._path_key(self.source / name), str(self.source / name)) for name in files)

    def scan(self):
        """Look for edits once. True while one still settles, so that the next look comes soon."""
        if self.watch is None:
            return False
        settling = self.watch.scan()
        self.publish()
        return settling

    def saved(self, name):
        """The code editor's Save is the user's own change. On a file in review it joins the AI's text."""
        if self.watch is None:
            return
        path = self.source / name
        reviewed = self.manager.consume_ai_edit_snapshot(str(path))
        self.watch.note_user_save(path)
        if reviewed:
            self.manager.queue_ai_edit_snapshot(str(path), reviewed["content"], self.manager._read_text_exact(path))
            self.publish()

    def require_decided(self, action):
        """Main's rule: nothing is built from an edit that still waits for a decision."""
        count = len(self.manager.get_ai_edit_reviews()) if self.manager is not None else 0
        if count:
            raise ValueError(f"{action} waits: accept or reject {'the AI edit' if count == 1 else f'{count} AI edits'} first")

    def decide(self, request):
        """Accept one change (the hunk with line `change`) or the whole edit, or Reject what is left of it.
        Returns the file's name when its text on the disk changed."""
        name, revision = str(request.get("name", "")), str(request.get("revision", ""))
        accept, error, rewritten = request["cmd"] == "review_accept", "", None
        if self.manager is None or self.source is None:
            return None
        path = str(self.source / name)
        try:
            if accept:
                change = request.get("change")
                result = self.manager.accept_ai_edit(path, revision, None if change is None else int(change))
            else:
                waiting = self.manager.consume_ai_edit_snapshot(path)
                if waiting and not self.manager._review_still_on_disk(waiting)[0]:
                    raise ValueError(f"{name} just changed again. Look at the new version first.")
                with writable_here(self.source):
                    result = self.manager.reject_ai_edit(path, revision)
                if result.get("success"):
                    self.watch.note_user_save(path)
                    rewritten = name
            error = "" if result.get("success") else str(result.get("error", ""))
        except (OSError, ValueError) as exc:
            error = str(exc)
        self.publish(always=True, error=error)
        return rewritten

    def publish(self, *, always=False, error=""):
        """Each new or changed edit, then the list of those that wait, in Main's order."""
        with self._guard:
            source = str(self.source)
            waiting = [(self._name(item["path"]), item) for item in self.manager.get_ai_edit_reviews()]
            revisions = {name: item["revision"] for name, item in waiting}
            if not always and revisions == self._sent:
                return
            for name, item in waiting:
                if self._sent.get(name) != item["revision"]:
                    snapshot = self.manager.consume_ai_edit_snapshot(item["path"])
                    if snapshot.get("revision") == item["revision"]:
                        self.output.send("review:edit", {"path": source, "edit": self._edit(name, snapshot)})
            self._sent = revisions
            self.output.send("review", {"path": source, "waiting": list(revisions), "error": error})

    def close(self):
        if self.manager is not None:
            from main.core.ai_review import flush_review_journals
            flush_review_journals()

    def _name(self, path):
        return os.path.relpath(path, self.source).replace(os.sep, "/")

    @staticmethod
    def _edit(name, snapshot):
        before, content = snapshot.get("beforeContent", ""), snapshot.get("content", "")
        old, left, changes = before.splitlines(), EDIT_LINES, []
        diff = snapshot.get("diff") or {}
        for change in diff.get("changes", ()):
            row = {"kind": change["type"], "first": change["startLine"], "last": change["endLine"]}
            if "beforeStartLine" in change:
                first, last = change["beforeStartLine"] - 1, change["beforeEndLine"]
                lines = old[first:min(last, first + min(BLOCK_LINES, left))]
                left -= len(lines)
                row["before"] = [line if len(line) <= BLOCK_CHARS else line[:BLOCK_CHARS] + " \u2026" for line in lines]
                row["more"] = last - first - len(lines)
                # Nothing after these lines survived: they stood at the end of the file.
                row["at_end"] = change["type"] == "removed" and last == len(old)
            changes.append(row)
        gone = not snapshot.get("afterExists", True)
        return {"name": name, "revision": snapshot["revision"], "base": hashlib.sha256(content.encode("utf-8", "replace")).hexdigest(),
                "new": not snapshot.get("beforeExists", True), "deleted": gone,
                "accepted": int(snapshot.get("acceptedChanges", 0) or 0),
                "added": diff.get("added", 0), "modified": diff.get("modified", 0), "removed": diff.get("removed", 0),
                "changes": [] if gone else changes, "text": before.replace("\r\n", "\n") if gone else ""}
