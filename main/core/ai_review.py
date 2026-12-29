#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.core.ai_review — AI Edit Review Manager & Filesystem Watcher.

Faithfully implements the AI Accept/Decline review architecture from
the reference codebase, optimized for PySide6 Qt:
  • Calculates accurate line-level diffs (added/modified/removed hunks)
    for Monaco editor decorations.
  • Maintains atomic, two-replica persistent review journals (.state/pending_reviews.json
    and .bak) and integrates with AIEditBackupStore for session history.
  • Provides a lightweight, debounced file watcher that detects OpenCode AI edits
    via .ai_edit_signal and sketch source file modifications.
  • Emits Qt signals to trigger Monaco's floating Accept/Decline review banner.
  • Distinguishes manual user editor saves from external AI edits.
"""
from __future__ import annotations

import math
import os
import re
import time
import json
import difflib
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Callable

# pyrefly: ignore [missing-import]
from PySide6.QtCore import QObject, Signal, QThread, QTimer, QFileSystemWatcher, Qt

from main.core.file_utils import (
    ensure_file_writable,
    hide_hidden_attribute,
    get_ai_review_state_file,
    AIEditBackupStore,
    C_SOURCE_EXTENSIONS,
    SOURCE_FOLDERS,
    WEB_EXTENSIONS,
    WEB_FOLDER,
    retry_transient_file_operation,
    APP_INSTRUCTION_NOTES,
)
from main.core import ai_revert
from main.core.ghost_sketch import has_ghost_recovery_history, is_ghost_project
from main.core.simulator_link import saved_by_simulator

# A restored review whose file no longer holds the AI content it recorded was
# changed while MCU Flasher was not watching this project (the app was closed
# or the window showed another sketch). Those edits are outside its scope.
DISMISSED_NOTE = ("The file changed while this project was not open in MCU Flasher, "
                  "so that change is not reviewed.")


class _JournalCommit:
    """A caller's handle on one queued journal snapshot."""
    __slots__ = ("event", "error")

    def __init__(self):
        self.event = threading.Event()
        self.error = ""

    def wait(self, timeout: Optional[float] = 10.0) -> str:
        if not self.event.wait(timeout):
            return "The AI review journal is still being written. Try again."
        return self.error


class _JournalWriter:
    """One background writer for every pending-review journal in this process.

    Managers snapshot their state under their own lock; serializing it and the
    two fsync'd replica writes happen here, so GUI calls never wait on storage
    (antivirus/sync-root sharing locks, HDDs, USB sticks). A newer snapshot of
    the same journal supersedes queued older ones and answers their callers.
    """

    def __init__(self):
        self._condition = threading.Condition()
        self._pending: dict[str, dict] = {}
        self._active: Optional[str] = None
        self._thread: Optional[threading.Thread] = None

    def submit(self, key: str, write, paths, data: dict, on_result) -> _JournalCommit:
        commit = _JournalCommit()
        with self._condition:
            previous = self._pending.pop(key, None)
            commits = (previous["commits"] if previous else []) + [commit]
            self._pending[key] = {"write": write, "paths": paths, "data": data,
                                  "on_result": on_result, "commits": commits}
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, daemon=True,
                                                name="MCU_AIReviewJournal")
                self._thread.start()
            self._condition.notify_all()
        return commit

    def flush(self, keys=None, timeout: float = 5.0) -> bool:
        """Wait until the named (or all) journals have no queued or active write."""
        wanted = None if keys is None else {str(key) for key in keys if key}
        if wanted is not None and not wanted:
            return True
        deadline = time.monotonic() + max(0.0, timeout)

        def busy():
            names = set(self._pending)
            if self._active is not None:
                names.add(self._active)
            return bool(names if wanted is None else names & wanted)

        with self._condition:
            while busy():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
        return True

    def _loop(self):
        while True:
            with self._condition:
                while not self._pending:
                    self._condition.wait()
                key = next(iter(self._pending))
                job = self._pending.pop(key)
                self._active = key
            error = ""
            try:
                # Backup first: it is the commit point that load() compares.
                for path in job["paths"]:
                    job["write"](path, job["data"])
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            try:
                job["on_result"](error)
            except Exception:
                pass
            for commit in job["commits"]:
                commit.error = error
                commit.event.set()
            with self._condition:
                self._active = None
                self._condition.notify_all()


_JOURNAL = _JournalWriter()


def flush_review_journals(timeout: float = 3.0) -> bool:
    return _JOURNAL.flush(timeout=timeout)


import atexit  # noqa: E402  (registered beside the writer it drains)
atexit.register(flush_review_journals)

def _line_opcodes(before_lines: list, after_lines: list) -> list:
    """SequenceMatcher's line opcodes, bounded to the changed middle for very large files."""
    # SequenceMatcher gives accurate VS Code-like hunks for normal sketches.
    # For very large generated files, bound the work to the changed middle
    # region so diff calculation never freezes the GUI.
    if len(before_lines) + len(after_lines) > 8000:
        prefix = 0
        limit = min(len(before_lines), len(after_lines))
        while prefix < limit and before_lines[prefix] == after_lines[prefix]:
            prefix += 1
        old_tail, new_tail = len(before_lines), len(after_lines)
        while old_tail > prefix and new_tail > prefix and before_lines[old_tail - 1] == after_lines[new_tail - 1]:
            old_tail -= 1
            new_tail -= 1
        if old_tail == prefix:
            tag = "insert"
        elif new_tail == prefix:
            tag = "delete"
        else:
            tag = "replace"
        # The unchanged head and tail stay as opcodes too: accepting one change rebuilds the file from them.
        return [opcode for opcode in (("equal", 0, prefix, 0, prefix), (tag, prefix, old_tail, prefix, new_tail),
                                      ("equal", old_tail, len(before_lines), new_tail, len(after_lines)))
                if opcode[2] > opcode[1] or opcode[4] > opcode[3]]
    return difflib.SequenceMatcher(None, before_lines, after_lines, autojunk=False).get_opcodes()


def build_ai_line_diff(before_content: str, after_content: str, *, with_ops: bool = False) -> dict:
    """Build compact ranges in the after-model, with separate deletion anchors.

    Removed text has no range in that model. Its red marker anchors to the next
    surviving line (or the last line at EOF), without recoloring that line's
    added/modified text. The original range remains available for its tooltip.
    with_ops names each change's opcode ("op"), so one change can be accepted alone.
    """
    before_lines = str(before_content or "").splitlines()
    after_lines = str(after_content or "").splitlines()
    if before_content == after_content:
        return {"changes": [], "added": 0, "removed": 0, "modified": 0, "firstLine": 1}
    opcodes = _line_opcodes(before_lines, after_lines)

    changes = []
    added = removed = modified = 0
    first_line = None
    line_count = max(1, len(after_lines))

    def append_change(kind, start, end, **metadata):
        nonlocal first_line
        start = min(line_count, max(1, start))
        end = min(line_count, max(start, end))
        if not with_ops:
            metadata.pop("op", None)
        changes.append({"type": kind, "startLine": start, "endLine": end, **metadata})
        first_line = start if first_line is None else min(first_line, start)

    def append_removed(anchor, before_start, before_end, op):
        append_change(
            "removed", anchor, anchor, anchorOnly=True,
            removedCount=before_end - before_start + 1,
            beforeStartLine=before_start, beforeEndLine=before_end, op=op,
        )

    for op, (tag, i1, i2, j1, j2) in enumerate(opcodes):
        if tag == "equal":
            continue
        old_count, new_count = i2 - i1, j2 - j1
        if not old_count and not new_count:
            continue
        if tag == "insert":
            added += new_count
            append_change("added", j1 + 1, j2, op=op)
        elif tag == "delete":
            removed += old_count
            append_removed(j1 + 1, i1 + 1, i2, op)
        else:
            shared = min(old_count, new_count)
            modified += shared
            if shared:
                append_change("modified", j1 + 1, j1 + shared,
                              beforeStartLine=i1 + 1, beforeEndLine=i1 + shared, op=op)
            if new_count > shared:
                added += new_count - shared
                append_change("added", j1 + shared + 1, j2, op=op)
            if old_count > shared:
                removed += old_count - shared
                append_removed(j1 + shared + 1, i1 + shared + 1, i2, op)

    return {
        "changes": changes,
        "added": added,
        "removed": removed,
        "modified": modified,
        "firstLine": first_line or 1,
    }


def review_hunks(diff: dict) -> list[list]:
    """[first line, last line, opcodes] of each change as the editor counts them (1/3, 2/3...):
    its line ranges in the AI's text, adjacent ones joined. The diff needs with_ops."""
    hunks = []
    for change in sorted(diff.get("changes", []), key=lambda item: item["startLine"]):
        if hunks and change["startLine"] <= hunks[-1][1] + 1:
            hunks[-1][1] = max(hunks[-1][1], change["endLine"])
            hunks[-1][2].add(change["op"])
        else:
            hunks.append([change["startLine"], change["endLine"], {change["op"]}])
    return hunks


def accept_one_change(before_content: str, after_content: str, line: int) -> str | None:
    """before_content with only the change at ``line`` (a line of it in the AI's text) taken from
    after_content; None when no change is there. Unchanged lines keep the before text and line endings."""
    before, after = str(before_content or ""), str(after_content or "")
    chosen = next((ops for first, last, ops in review_hunks(build_ai_line_diff(before, after, with_ops=True))
                   if first <= int(line) <= last), None)
    if chosen is None:
        return None
    before_lines, after_lines = before.splitlines(True), after.splitlines(True)
    opcodes = _line_opcodes(before.splitlines(), after.splitlines())
    newline = "\r\n" if "\r\n" in after else "\n"
    text = ""
    for op, (tag, i1, i2, j1, j2) in enumerate(opcodes):
        for line in (after_lines[j1:j2] if tag != "equal" and op in chosen else before_lines[i1:i2]):
            if text and not text.endswith(("\n", "\r")):
                text += newline  # The old last line had no line break; a line now follows it.
            text += line
    return text


def _context_source(context: dict | None) -> str:
    context = context or {}
    if type(context.get("sourceVersion")) is not int or context["sourceVersion"] != 1:
        return "external"
    source = context.get("source")
    return source if source in ("cli", "assistant", "mixed") else "external"


def _context_sources(context: dict | None) -> set[str]:
    context = context or {}
    source = _context_source(context)
    if type(context.get("sourceVersion")) is not int or context["sourceVersion"] != 1:
        return {"external"}
    values = context.get("sources", [source])
    if not isinstance(values, (list, tuple)):
        values = [source]
    sources = {value if value in ("cli", "assistant") else "external" for value in values}
    if source != "mixed":
        sources.add(source)
    return sources or {"external"}


# Coding agents a prompt can name, as main.core.ai_agents names them.
_AGENT_IDS = frozenset(("opencode", "claude", "codex", "antigravity", "hermes"))


def _context_agents(context: dict | None) -> set[str]:
    """The coding agents a prompt context names; none for older or unnamed prompts."""
    context = context or {}
    if type(context.get("sourceVersion")) is not int or context["sourceVersion"] != 1:
        return set()
    values = context.get("agents", [context.get("agent")])
    if not isinstance(values, (list, tuple)):
        values = [context.get("agent")]
    return {value for value in values if value in _AGENT_IDS}


_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _context_session(context: dict | None) -> dict:
    """The assistant session a prompt context came from, as record fields; {} for none.

    A session is one run of a coding agent, from its start, a restart or a /new or
    /clear to the next: AI Changes shows each in its own section.
    """
    context = context or {}
    session = context.get("session")
    if not isinstance(session, str) or not _SESSION_ID.fullmatch(session):
        return {}
    fields = {"sessionId": session}
    started = context.get("sessionStarted")
    if isinstance(started, (int, float)) and not isinstance(started, bool) and math.isfinite(started) and started > 0:
        try:
            fields["sessionStarted"] = datetime.fromtimestamp(started, timezone.utc).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            pass
    source = context.get("sessionSource", context.get("source"))
    if source in ("cli", "assistant"):
        fields["sessionSource"] = source
    agent = context.get("sessionAgent", context.get("agent"))
    if agent in _AGENT_IDS:
        fields["sessionAgent"] = agent
    return fields


def _merge_prompt_context(first: dict | None, latest: dict | None) -> dict | None:
    if first == latest:
        return first
    sources = set()
    agents = set()
    for context in (first, latest):
        sources.update(_context_sources(context))
        agents.update(_context_agents(context))
    prompts = list(dict.fromkeys(str((context or {}).get("prompt", ""))
                                 for context in (first, latest)))
    source = "external" if "external" in sources else "mixed" if len(sources) > 1 else next(iter(sources), "external")
    merged = {"id": (first or latest or {}).get("id", ""),
              "prompt": "\n\n".join(prompt for prompt in prompts if prompt)[:2000],
              "sourceVersion": 1, "source": source, "sources": sorted(sources), "agents": sorted(agents)}
    # The group keeps the first prompt's id, so it keeps that prompt's session too.
    session = _context_session(first or latest)
    if session:
        merged.update(session=session["sessionId"], sessionSource=session.get("sessionSource"),
                      sessionAgent=session.get("sessionAgent"))
        started = (first or latest or {}).get("sessionStarted")
        if started is not None:
            merged["sessionStarted"] = started
    return merged


class AIReviewManager:
    """
    Manages pending AI review proposals, multi-file review queues,
    persistent journal replicas, and multi-level Undo/Redo stacks.
    """

    def __init__(self, project_dir: Optional[str | Path] = None):
        self.project_dir: Optional[Path] = (
            Path(project_dir).resolve(strict=False) if project_dir else None
        )
        self._pending_ai_edits: dict[str, dict] = {}
        self._pending_ai_lock = threading.RLock()
        self._ai_decision_history: list[dict] = []
        self._ai_decision_redo: list[dict] = []
        self._ai_decision_history_limit: int = 50
        self._ai_backup_store: Optional[AIEditBackupStore] = None
        self._ai_review_revision: int = 0
        self._ai_review_generation: int = 0
        self._ai_review_journal_error: str = ""
        self._ai_review_journal_recovery_required: bool = False
        self._ai_review_state_path: Optional[Path] = None
        self._ai_changes: list[dict] = []
        self._change_sizes: dict[tuple, int] = {}
        self._change_group = ""
        self._change_group_time = 0.0
        self.history_changed_callback = None
        # The editor page's review and history bar belong to one sketch.
        self.project_bound_callback: Optional[Callable[[], None]] = None
        # Immutable copies published under the lock after every mutation. GUI
        # reads (review lists, pending checks, AI Changes) use these and never
        # wait for a watcher scan, a diff or a journal write holding the lock.
        self._published_reviews: tuple = ()
        self._published_snapshots: dict[str, dict] = {}
        self._published_changes: tuple = ()
        self._dismissed_on_load: list[dict] = []

        if self.project_dir:
            self.bind_project(self.project_dir)

    @staticmethod
    def _path_key(path: str | Path) -> str:
        try:
            return os.path.normcase(str(Path(path or "").resolve(strict=False)))
        except (OSError, ValueError):
            return os.path.normcase(os.path.abspath(str(path or "")))

    def _path_is_in_project(self, path: str | Path) -> bool:
        if not self.project_dir or not path:
            return False
        try:
            p_root = Path(self.project_dir).resolve(strict=False)
            candidate = Path(path).resolve(strict=False)
            return os.path.commonpath(
                [os.path.normcase(str(p_root)), os.path.normcase(str(candidate))]
            ) == os.path.normcase(str(p_root))
        except (OSError, ValueError):
            return False

    @staticmethod
    def _read_text_exact(path: str | Path) -> str:
        with open(path, "r", encoding="utf-8", errors="replace", newline="") as stream:
            return stream.read()

    @staticmethod
    def _write_text_atomic(path: str | Path, content: str) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        ensure_file_writable(target)
        fd, temp_path = tempfile.mkstemp(
            prefix=f".{target.name}.ai-review-",
            suffix=".tmp",
            dir=str(target.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", errors="strict", newline="") as stream:
                stream.write(str(content))
                stream.flush()
                os.fsync(stream.fileno())
            ensure_file_writable(target)
            retry_transient_file_operation(lambda: os.replace(temp_path, target))
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise

    def _ensure_history_storage_locked(self) -> None:
        if self._ai_review_state_path is None:
            try:
                self._ai_review_state_path = get_ai_review_state_file(self.project_dir)
            except Exception:
                pass
        if self._ai_backup_store is None:
            try:
                self._ai_backup_store = AIEditBackupStore(self.project_dir)
            except Exception as exc:
                print(f"[MCU Flasher] AI edit backup session could not start: {exc}")

    def bind_project(self, project_dir: str | Path) -> None:
        """Switch review journal and backup session when sketch project changes."""
        resolved = Path(project_dir).resolve(strict=False) if project_dir else None
        if not resolved or not resolved.is_dir():
            return

        with self._pending_ai_lock:
            try:
                if self._pending_ai_edits:
                    self._commit_pending_ai_edits_locked()
            except Exception:
                pass

            # Rebinding the project this manager already watches (the window
            # reloads it) keeps its reviews as they are: they were observed in
            # this session, and a scan may still be settling a newer edit.
            rebinding = self._ai_review_state_path is not None and self.project_dir == resolved
            self.project_dir = resolved
            self._pending_ai_edits = {}
            if not rebinding:
                # Undo AI and Redo AI belong to the sketch they were made in.
                self._ai_decision_history = []
                self._ai_decision_redo = []
            self._ai_changes = []
            self._change_sizes = {}
            self._change_group = ""
            self._change_group_time = 0.0
            self._ai_review_revision = 0
            self._ai_review_generation = 0
            self._ai_review_journal_error = ""
            self._ai_review_journal_recovery_required = False
            if not rebinding:
                # A rebind keeps the report of the first load until it is taken.
                self._dismissed_on_load = []

            old_backup = self._ai_backup_store
            self._ai_backup_store = None
            self._ai_review_state_path = None
            # A fresh Ghost Sketch needs recovery storage once it has an edit
            # to record. An existing recovery directory must still reopen.
            try:
                fresh_ghost = is_ghost_project(resolved) and not has_ghost_recovery_history(resolved)
            except OSError:
                fresh_ghost = False
            if not fresh_ghost:
                self._ensure_history_storage_locked()

            self._load_pending_ai_edits_locked(reconcile=not rebinding)
            dismissed = [] if rebinding else list(self._dismissed_on_load)
            backup = self._ai_backup_store

        self._project_bound()

        if old_backup:
            try:
                old_backup.shutdown(timeout=0.8)
            except Exception:
                pass

        if backup:
            # Keep a recovery copy of each dismissed review's original text:
            # with the review gone, Reject can no longer restore it.
            for payload in dismissed:
                try:
                    backup.record_edit(
                        dict(payload, project=str(resolved)), status="dismissed",
                        decision_entry={"action": "dismissed", "appliedExists": payload.get("diskExists", False),
                                        "appliedContent": payload.get("diskContent", ""),
                                        "undoExists": payload.get("beforeExists", True),
                                        "undoContent": payload.get("beforeContent", "")})
                except Exception:
                    pass

    def _project_bound(self) -> None:
        if callable(self.project_bound_callback):
            try:
                self.project_bound_callback()
            except RuntimeError:
                pass  # The window is closing.

    def forget_decisions(self) -> None:
        """A Cloud pull replaced the sources: Undo AI would put text from before it over them."""
        with self._pending_ai_lock:
            self._ai_decision_history, self._ai_decision_redo = [], []
        self._project_bound()

    def _ai_review_backup_path(self) -> Optional[Path]:
        sp = self._ai_review_state_path
        return sp.with_suffix(sp.suffix + ".bak") if sp else None

    @staticmethod
    def _write_journal_atomic(path: Path, data: dict) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        ensure_file_writable(target)
        fd, temp_path = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", errors="strict", newline="") as stream:
                json.dump(data, stream, ensure_ascii=False, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            ensure_file_writable(target)
            retry_transient_file_operation(lambda: os.replace(temp_path, target))
            hide_hidden_attribute(target)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise

    def _next_ai_review_revision_locked(self) -> str:
        self._ai_review_revision += 1
        return str(self._ai_review_revision)

    def _ai_review_state_data_locked(self, generation: Optional[int] = None) -> dict:
        return {
            "version": 3,
            "generation": (
                self._ai_review_generation if generation is None else int(generation)
            ),
            "revision": self._ai_review_revision,
            "reviews": list(self._pending_ai_edits.values()),
            "changes": self._ai_changes,
        }

    def _commit_pending_ai_edits_locked(self) -> Optional[_JournalCommit]:
        """Queue a snapshot of the journal; the shared writer persists it.

        The snapshot copies every record, so later mutations under the lock
        cannot change what the writer serializes. Callers that must report
        the outcome (history deletion) wait on the returned commit.
        """
        self._publish_locked()
        state_path = self._ai_review_state_path
        if not state_path:
            return None
        backup_path = self._ai_review_backup_path()
        if not backup_path:
            return None

        generation = max(
            self._ai_review_generation + 1,
            self._ai_review_revision,
        )
        self._ai_review_generation = generation
        data = {
            "version": 3,
            "generation": generation,
            "revision": self._ai_review_revision,
            "reviews": [dict(item) for item in self._pending_ai_edits.values()],
            "changes": [dict(item) for item in self._ai_changes],
        }
        key = str(state_path)

        def finished(error, key=key):
            # A late result for a project this manager no longer shows is ignored.
            if str(self._ai_review_state_path or "") != key:
                return
            self._ai_review_journal_error = error
            if not error:
                self._ai_review_journal_recovery_required = False

        # Resolve the writer now: fixtures and callers may replace it per call.
        return _JOURNAL.submit(key, self._write_journal_atomic, (backup_path, state_path), data, finished)

    def _publish_locked(self) -> None:
        keys = list(self._pending_ai_edits)
        snapshots, reviews = {}, []
        for index, key in enumerate(keys, 1):
            snapshot = dict(self._pending_ai_edits[key])
            snapshot["pendingCount"] = len(keys)
            snapshot["reviewIndex"] = index
            snapshot["fileName"] = Path(snapshot["path"]).name
            snapshots[key] = snapshot
            reviews.append({
                "reviewId": snapshot.get("reviewId"),
                "revision": snapshot.get("revision"),
                "path": snapshot.get("path"),
                "fileName": snapshot.get("fileName"),
                "beforeExists": snapshot.get("beforeExists"),
                "afterExists": snapshot.get("afterExists"),
                "diff": snapshot.get("diff"),
                "pendingCount": snapshot.get("pendingCount"),
                "reviewIndex": snapshot.get("reviewIndex"),
                "prompt": snapshot.get("prompt", ""),
                "promptSource": snapshot.get("promptSource", "external"),
                "promptSourceVersion": snapshot.get("promptSourceVersion", 0),
                "promptSources": list(snapshot.get("promptSources", [])),
                "promptAgents": list(snapshot.get("promptAgents", [])),
            })
        self._published_snapshots = snapshots
        self._published_reviews = tuple(reviews)
        self._published_changes = tuple(dict(item) for item in self._ai_changes)

    def _review_still_on_disk(self, review: dict) -> tuple[bool, bool, str]:
        """(matches, exists, text): does the file still hold the recorded AI result?

        An unreadable file keeps its review: only evidence of a change drops one.
        """
        target = Path(str(review.get("path", "")))
        try:
            text = self._read_text_exact(target)
        except FileNotFoundError:
            return not bool(review.get("afterExists", True)), False, ""
        except OSError:
            return True, True, ""
        if not bool(review.get("afterExists", True)):
            return False, True, text
        return text == str(review.get("content", "")), True, text

    def take_dismissed_reviews(self) -> list[dict]:
        """Reviews dropped at the last project load (file changed outside the app)."""
        with self._pending_ai_lock:
            dismissed, self._dismissed_on_load = self._dismissed_on_load, []
        return [{"path": item.get("path", ""), "fileName": Path(str(item.get("path", ""))).name}
                for item in dismissed]

    def _load_pending_ai_edits_locked(self, reconcile: bool = True) -> None:
        try:
            self._load_journal_locked(reconcile)
        finally:
            self._publish_locked()

    def _load_journal_locked(self, reconcile: bool) -> None:
        state_path = self._ai_review_state_path
        if not state_path or not state_path.parent.is_dir():
            return
        backup_path = self._ai_review_backup_path()
        # A snapshot this process queued for the same journal must land first.
        _JOURNAL.flush({str(state_path)}, timeout=5.0)
        candidates = [c for c in (state_path, backup_path) if c and c.exists()]
        if not candidates:
            return

        loaded_candidates = []
        for candidate in candidates:
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                version = int(data.get("version", 1) or 1)
                reviews = data.get("reviews", [])
                if not isinstance(reviews, list):
                    continue
                revision = int(data.get("revision", 0) or 0)
                generation = int(data.get("generation", revision))

                loaded = {}
                for raw in reviews:
                    if not isinstance(raw, dict):
                        continue
                    p = raw.get("path")
                    if not self._path_is_in_project(p):
                        continue
                    before_c = str(raw.get("beforeContent", ""))
                    after_c = str(raw.get("content", ""))
                    raw["beforeContent"] = before_c
                    raw["content"] = after_c
                    raw["beforeExists"] = bool(raw.get("beforeExists", True))
                    raw["afterExists"] = bool(raw.get("afterExists", True))
                    raw["diff"] = build_ai_line_diff(before_c, after_c)
                    raw["revision"] = str(raw.get("revision", "0"))
                    loaded[self._path_key(p)] = raw

                loaded_candidates.append({
                    "path": candidate,
                    "generation": generation,
                    "revision": revision,
                    "reviews": loaded,
                    "changes": [item for item in data.get("changes", [])
                                if isinstance(item, dict) and self._path_is_in_project(item.get("path"))]
                                if isinstance(data.get("changes", []), list) else [],
                })
            except Exception:
                continue

        if loaded_candidates:
            loaded_candidates.sort(key=lambda x: x["generation"], reverse=True)
            best = loaded_candidates[0]
            self._pending_ai_edits = best["reviews"]
            self._ai_review_revision = best["revision"]
            self._ai_review_generation = best["generation"]
            self._ai_changes = best["changes"]
            self._bound_changes_locked()
            if reconcile:
                self._dismiss_reviews_changed_outside_locked()

    def _dismiss_reviews_changed_outside_locked(self) -> None:
        """Drop restored reviews whose files changed while nothing watched them.

        MCU Flasher reviews AI edits it observes while the project is open. A
        file that no longer holds a restored review's AI result was edited
        while the app was closed (or showed another project); presenting that
        review would ask the user to judge edits the app never saw, and Reject
        would overwrite them. The file is left exactly as it is.
        """
        dismissed = []
        self._dismissed_on_load = []
        for key, review in list(self._pending_ai_edits.items()):
            matches, exists, text = self._review_still_on_disk(review)
            if matches:
                continue
            self._pending_ai_edits.pop(key, None)
            dismissed.append(dict(review, diskExists=exists, diskContent=text))
        open_reviews = {str(item.get("reviewId", "")) for item in self._pending_ai_edits.values()}
        changed = bool(dismissed)
        for item in self._ai_changes:
            # Cards still "pending" without a live review (including stale ones
            # left by older journals) can no longer be decided.
            if item.get("status", "pending") == "pending" and str(item.get("reviewId", "")) not in open_reviews:
                item["status"] = "dismissed"
                item["statusNote"] = DISMISSED_NOTE
                changed = True
        self._dismissed_on_load = dismissed
        if changed:
            self._next_ai_review_revision_locked()
            self._commit_pending_ai_edits_locked()

    def _bound_changes_locked(self) -> None:
        self._ai_changes = self._ai_changes[-200:]
        total = 0
        sizes = {}
        for index in range(len(self._ai_changes) - 1, -1, -1):
            item = self._ai_changes[index]
            for field in ("beforeContent", "content"):
                value = item.get(field, "")
                if not isinstance(value, str):
                    value = str(value)
                    item[field] = value
                if len(value) > 60000:
                    item["previewTruncated"] = True
                    item[field] = value[:60000]
            # Serializing all 200 cards on every edit costs tens of
            # milliseconds under the lock; a card's size only changes with it.
            key = (item.get("id"), item.get("updatedAt"), item.get("status"), item.get("statusNote"),
                   len(item.get("beforeContent", "")), len(item.get("content", "")), item.get("prompt"))
            size = self._change_sizes.get(key)
            if size is None:
                size = len(json.dumps(item, ensure_ascii=False).encode("utf-8"))
            sizes[key] = size
            total += size
            if total > 4 * 1024 * 1024:
                del self._ai_changes[:index + 1]
                break
        self._change_sizes = sizes

    def _history_changed(self) -> None:
        if callable(self.history_changed_callback):
            try:
                self.history_changed_callback()
            except RuntimeError:
                pass

    def get_ai_changes(self) -> list[dict]:
        # Lock-free: the GUI must not wait for a scan or journal write.
        return [dict(item) for item in self._published_changes]

    def delete_ai_changes(self, change_id: str = "") -> dict:
        """Remove display history only; pending reviews and recovery remain intact.

        Runs on a worker: it waits for its own journal write to report failure.
        """
        with self._pending_ai_lock:
            original = self._ai_changes
            self._ai_changes = [item for item in original if item.get("id") != change_id] if change_id else []
            commit = self._commit_pending_ai_edits_locked()
            error = commit.wait() if commit else ""
            if error:
                self._ai_review_journal_error = error
                self._ai_changes = original
                # Repair a successfully written first replica after a failed
                # second write; report the original failure either way.
                repair = self._commit_pending_ai_edits_locked()
                if repair:
                    repair.wait()
                return {"success": False, "error": error}
        self._history_changed()
        return {"success": True}

    def _record_change_locked(self, payload: dict, before: str, context: Optional[dict]) -> None:
        now = time.monotonic()
        context = context or {}
        group = str(context.get("id", ""))[:160]
        title = str(context.get("prompt", ""))[:2000]
        previous_prompt = str(payload.get("prompt", ""))
        if previous_prompt and title and previous_prompt != title:
            title = (previous_prompt + "\n\n" + title)[:2000]
        elif previous_prompt and not title:
            title = previous_prompt[:2000]
        prompt_source = _context_source(context)
        if not group:
            if not self._change_group or now - self._change_group_time > 8:
                self._change_group = f"external:{time.time_ns()}"
            group = self._change_group
            title = title or "External assistant changes (prompt unavailable)"
        self._change_group_time = now
        record_id = f"{group}:{self._path_key(payload['path'])}"
        existing = next((item for item in self._ai_changes if item.get("id") == record_id), None)
        sources = set(payload.get("promptSources", []))
        sources.update(_context_sources(context))
        agents = {value for value in payload.get("promptAgents", []) if value in _AGENT_IDS}
        agents.update(_context_agents(context))
        payload.update(groupId=group, prompt=title or "Assistant changes", promptSourceVersion=1,
                       promptSources=sorted(sources), promptSource=("external" if "external" in sources else
                           "mixed" if len(sources) > 1 else prompt_source), promptAgents=sorted(agents))
        # Its section in AI Changes: the assistant session that sent the prompt, if any,
        # and its row: that prompt alone, while the review keeps every prompt behind the file.
        for field in ("sessionId", "sessionStarted", "sessionSource", "sessionAgent"):
            payload.pop(field, None)
        payload.update(_context_session(context))
        payload["groupPrompt"] = str(context.get("prompt", ""))[:2000] or title or "Assistant changes"
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        record = dict(payload, id=record_id, groupId=group, prompt=title or "Assistant changes",
                      timestamp=existing.get("timestamp", stamp) if existing else stamp,
                      updatedAt=stamp, status="pending", beforeContent=existing.get("beforeContent", before) if existing else before)
        if existing:
            self._ai_changes.remove(existing)
        self._ai_changes.append(record)
        self._bound_changes_locked()

    def _snapshot_for_key_locked(self, key: str) -> dict:
        payload = self._pending_ai_edits.get(key)
        if not payload:
            return {}
        keys = list(self._pending_ai_edits.keys())
        snapshot = dict(payload)
        snapshot["pendingCount"] = len(keys)
        snapshot["reviewIndex"] = keys.index(key) + 1
        snapshot["fileName"] = Path(snapshot["path"]).name
        return snapshot

    def queue_ai_edit_snapshot(
        self,
        path: str | Path,
        before_content: str,
        after_content: str,
        before_exists: bool = True,
        after_exists: bool = True,
        *,
        expected_project: Optional[Path] = None,
        expected_valid: Optional[Callable[[], bool]] = None,
        prompt_context: Optional[dict] = None,
    ) -> bool | str:
        """Queue a detected external AI edit for user review in Monaco."""
        if not path or not self._path_is_in_project(path):
            return False
        before_content = str(before_content or "")
        after_content = str(after_content or "")
        before_exists = bool(before_exists)
        after_exists = bool(after_exists)
        if before_exists == after_exists and before_content == after_content:
            return False

        resolved_path = str(Path(path).resolve(strict=False))
        key = self._path_key(resolved_path)

        diff, diff_basis = None, None
        for attempt in range(3):
            with self._pending_ai_lock:
                outcome = self._queue_snapshot_locked(
                    key, resolved_path, before_content, after_content, before_exists, after_exists,
                    expected_project, expected_valid, prompt_context, diff if diff_basis is not None else None,
                    diff_basis, final=attempt == 2)
            if not isinstance(outcome, tuple):
                if outcome is True:
                    self._history_changed()
                return outcome
            # A large source's diff takes time: compute it without the lock,
            # then recheck that the review it extends has not changed meanwhile.
            diff_basis = outcome
            diff = build_ai_line_diff(outcome[1], after_content)
        return False

    def _queue_snapshot_locked(self, key, resolved_path, before_content, after_content, before_exists,
                               after_exists, expected_project, expected_valid, prompt_context,
                               diff, diff_basis, final):
        """One attempt under the lock: True/False/"cancelled", or a diff basis to compute."""
        # A slow filesystem scan may finish after the workspace switched.
        # Recheck under the same lock that bind_project uses, before any
        # journal mutation; the earlier path check alone can race a switch.
        if expected_project is not None and self.project_dir != expected_project:
            return False
        if expected_valid is not None and not expected_valid():
            return False
        if not self._path_is_in_project(resolved_path):
            return False
        existing = self._pending_ai_edits.get(key)
        if existing:
            original_content = str(existing.get("beforeContent", ""))
            original_exists = bool(existing.get("beforeExists", True))
            review_id = str(existing.get("reviewId") or key)
        else:
            original_content = before_content
            original_exists = before_exists
            review_id = f"{key}:{time.time_ns()}"

        # If user or AI reverted back to original, clear review
        if existing and original_exists == after_exists and original_content == after_content:
            self._pending_ai_edits.pop(key, None)
            for item in self._ai_changes:
                if item.get("reviewId") == existing.get("reviewId"):
                    item["status"] = "cancelled"
            self._next_ai_review_revision_locked()
            try:
                self._commit_pending_ai_edits_locked()
            except Exception:
                pass
            if self._ai_backup_store:
                try:
                    self._ai_backup_store.mark_cancelled(existing)
                except Exception:
                    pass
            self._history_changed()
            return "cancelled"

        basis = (str(existing.get("revision", "")) if existing else None, original_content)
        if diff is None or diff_basis != basis:
            if not final:
                return basis
            diff = build_ai_line_diff(original_content, after_content)

        payload = {
            "reviewId": review_id,
            "revision": self._next_ai_review_revision_locked(),
            "path": resolved_path,
            "beforeContent": original_content,
            "content": after_content,
            "beforeExists": original_exists,
            "afterExists": after_exists,
            "diff": diff,
        }
        if existing:
            for field in ("originalContent", "acceptedChanges"):  # Changes already accepted one by one.
                if field in existing:
                    payload[field] = existing[field]
            payload["prompt"] = existing.get("prompt", "")
            payload["promptSources"] = (list(existing.get("promptSources", []))
                if existing.get("promptSourceVersion") == 1 else ["external"])
            payload["promptAgents"] = list(existing.get("promptAgents", []))
        # If a manual save or project switch won meanwhile, do not start journal I/O.
        if expected_valid is not None and not expected_valid():
            return False
        if self._ai_review_state_path is None and is_ghost_project(self.project_dir):
            self._ensure_history_storage_locked()
        self._pending_ai_edits[key] = payload
        self._record_change_locked(payload, before_content, prompt_context)
        self._ai_decision_redo.clear()
        if self._ai_backup_store:
            try:
                payload["project"] = str(self.project_dir or "")
                payload["backupFile"] = self._ai_backup_store.record_edit(
                    payload, status="pending"
                )
            except Exception:
                pass
        try:
            self._commit_pending_ai_edits_locked()
        except Exception:
            pass
        return True

    def consume_ai_edit_snapshot(self, path: str) -> dict:
        """Fetch active review snapshot for Monaco editor (lock-free published copy)."""
        snapshot = self._published_snapshots.get(self._path_key(path))
        return dict(snapshot) if snapshot else {}

    def get_ai_edit_reviews(self) -> list[dict]:
        """Return all pending reviews for JS navigation & status counters."""
        return [dict(item) for item in self._published_reviews]

    def has_pending_ai_edit(self, path: str) -> bool:
        return self._path_key(path) in self._published_snapshots

    def has_any_pending_ai_edits(self) -> bool:
        return bool(self._published_snapshots)

    def get_ai_review_journal_error(self) -> str:
        with self._pending_ai_lock:
            return self._ai_review_journal_error

    def _holds_text_before_edit(self, target: Path, payload: dict) -> bool:
        """Whether the file lost the AI's text to the one it had before, not to newer changes."""
        before = {payload.get("beforeContent", ""), payload.get("originalContent", payload.get("beforeContent", ""))}
        try:
            text = self._read_text_exact(target)
        except OSError:
            return False
        return text != payload.get("content", "") and text in before

    def _resolve_ai_edit(self, path: str, revision: str, accept: bool, change: Optional[int] = None) -> dict:
        key = self._path_key(path)
        with self._pending_ai_lock:
            payload = self._pending_ai_edits.get(key)
            if not payload:
                return {"success": False, "error": "This AI review is no longer pending."}

            if str(revision or "") and str(payload.get("revision", "")) != str(revision):
                return {
                    "success": False,
                    "conflict": True,
                    "error": "The AI edit changed while it was being reviewed. The latest version has been reopened.",
                    "snapshot": self._snapshot_for_key_locked(key),
                }

            if accept and change is not None and payload.get("afterExists", True) and payload.get("beforeExists", True):
                # One change (1/3, then 2/3...), named by its first line: it joins the review's baseline
                # and the rest stay pending.
                # The file on disk already holds the AI's text, so nothing is written.
                partial = accept_one_change(payload.get("beforeContent", ""), payload.get("content", ""), int(change))
                if partial is None:
                    return {"success": False, "error": "That change is no longer in this AI review.",
                            "snapshot": self._snapshot_for_key_locked(key)}
                if partial != payload.get("content", ""):
                    updated = dict(payload)
                    updated.setdefault("originalContent", payload.get("beforeContent", ""))
                    updated["beforeContent"] = partial
                    updated["acceptedChanges"] = int(payload.get("acceptedChanges", 0) or 0) + 1
                    updated["revision"] = self._next_ai_review_revision_locked()
                    updated["diff"] = build_ai_line_diff(partial, updated["content"])
                    self._pending_ai_edits[key] = updated
                    try:
                        self._commit_pending_ai_edits_locked()
                    except Exception:
                        pass
                    return {"success": True, "action": "accepted", "partial": True, "path": updated["path"],
                            "appliedContent": updated["content"], "snapshot": self._snapshot_for_key_locked(key),
                            "pendingCount": len(self._pending_ai_edits)}
                # The last change: the whole edit is accepted below.

            target = Path(payload["path"])
            if accept and payload.get("afterExists", True) and self._holds_text_before_edit(target, payload):
                # An earlier text was saved over the AI's: accepting puts the edit back into the file.
                try:
                    self._write_text_atomic(target, payload.get("content", ""))
                except Exception as exc:
                    return {"success": False, "error": f"Could not write the AI edit to the file: {exc}"}
            if not accept:
                try:
                    if bool(payload.get("beforeExists", True)):
                        self._write_text_atomic(target, payload.get("beforeContent", ""))
                    elif target.exists():
                        ensure_file_writable(target)
                        target.unlink(missing_ok=True)
                except Exception as exc:
                    return {
                        "success": False,
                        "error": f"Could not restore the original file: {exc}",
                    }

            resolved = dict(payload)
            original = resolved.pop("originalContent", None)
            # Reject after changes were accepted one by one keeps those: AI Changes lists them as accepted.
            kept = (dict(resolved, beforeContent=original, content=resolved.get("beforeContent", ""))
                    if not accept and original is not None and original != resolved.get("beforeContent") else None)
            if accept and original is not None:
                # Changes accepted one by one: Undo and the history start from the file before the AI.
                resolved["beforeContent"] = original
            final_exists = (
                bool(resolved.get("afterExists", True))
                if accept else bool(resolved.get("beforeExists", True))
            )
            final_content = (
                str(resolved.get("content", ""))
                if accept else str(resolved.get("beforeContent", ""))
            )

            decision_entry = {
                "decisionId": f"{self._next_ai_review_revision_locked()}:{key}",
                "reviewId": resolved.get("reviewId", key),
                "project": str(self.project_dir or ""),
                "path": resolved["path"],
                "fileName": Path(resolved["path"]).name,
                "action": "accepted" if accept else "rejected",
                "prompt": resolved.get("prompt", ""),
                "promptSource": resolved.get("promptSource", "external"),
                "promptSourceVersion": resolved.get("promptSourceVersion", 0),
                "promptSources": list(resolved.get("promptSources", [])),
                "promptAgents": list(resolved.get("promptAgents", [])),
                "appliedExists": final_exists,
                "appliedContent": final_content,
                "undoExists": (
                    bool(resolved.get("beforeExists", True))
                    if accept else bool(resolved.get("afterExists", True))
                ),
                "undoContent": (
                    str(resolved.get("beforeContent", ""))
                    if accept else str(resolved.get("content", ""))
                ),
            }

            self._pending_ai_edits.pop(key, None)
            for item in self._ai_changes:
                if item.get("reviewId") == resolved.get("reviewId"):
                    item["status"] = "accepted" if accept or kept else "rejected"
                    if kept:
                        item["content"] = kept["content"]
            try:
                self._commit_pending_ai_edits_locked()
            except Exception:
                pass

            if self._ai_backup_store:
                try:
                    resolved["project"] = decision_entry["project"]
                    decision_entry["backupFile"] = self._ai_backup_store.record_edit(
                        dict(kept, project=resolved["project"]) if kept else resolved,
                        status="accepted" if kept else decision_entry["action"],
                        decision_entry=decision_entry,
                    )
                except Exception:
                    pass

            self._ai_decision_history.append(decision_entry)
            if len(self._ai_decision_history) > self._ai_decision_history_limit:
                del self._ai_decision_history[:-self._ai_decision_history_limit]
            self._ai_decision_redo.clear()

            next_path = next(iter(self._pending_ai_edits.values()), {}).get("path", "")
            pending_count = len(self._pending_ai_edits)

        self._history_changed()
        return {
            "success": True,
            "action": "accepted" if accept else "rejected",
            "path": resolved["path"],
            "appliedContent": final_content,
            "beforeExists": bool(resolved.get("beforeExists", True)),
            "afterExists": bool(resolved.get("afterExists", True)),
            "nextPath": next_path,
            "pendingCount": pending_count,
            "undoAvailable": True,
        }

    def accept_ai_edit(self, path: str, revision: str = "", change: Optional[int] = None) -> dict:
        """Accept the whole edit, or with ``change`` (a line of it in the AI's text) only that change."""
        return self._resolve_ai_edit(path, revision, accept=True, change=change)

    def reject_ai_edit(self, path: str, revision: str = "") -> dict:
        return self._resolve_ai_edit(path, revision, accept=False)

    def _ai_history_summary_locked(self) -> dict:
        def _summary(entry):
            if not entry:
                return None
            return {
                "decisionId": entry.get("decisionId", ""),
                "path": entry.get("path", ""),
                "fileName": entry.get("fileName") or Path(entry.get("path", "")).name,
                "action": entry.get("action", "edited"),
                "prompt": entry.get("prompt", ""),
                "promptSource": entry.get("promptSource", "external"),
                "promptSourceVersion": entry.get("promptSourceVersion", 0),
                "promptSources": list(entry.get("promptSources", [])),
                "promptAgents": list(entry.get("promptAgents", [])),
            }

        undo_entry = self._ai_decision_history[-1] if self._ai_decision_history else None
        redo_entry = self._ai_decision_redo[-1] if self._ai_decision_redo else None
        return {
            "canUndo": bool(undo_entry),
            "canRedo": bool(redo_entry),
            "undoDepth": len(self._ai_decision_history),
            "redoDepth": len(self._ai_decision_redo),
            "undo": _summary(undo_entry),
            "redo": _summary(redo_entry),
        }

    def get_ai_history_state(self) -> dict:
        with self._pending_ai_lock:
            return self._ai_history_summary_locked()

    def _apply_ai_history_decision(self, direction: str, force: bool = False) -> dict:
        undoing = str(direction).lower() == "undo"
        with self._pending_ai_lock:
            if self._pending_ai_edits:
                return {
                    "success": False,
                    "error": "Accept or reject the pending AI review before using AI Undo/Redo.",
                    "history": self._ai_history_summary_locked(),
                }
            source = self._ai_decision_history if undoing else self._ai_decision_redo
            destination = self._ai_decision_redo if undoing else self._ai_decision_history
            if not source:
                return {
                    "success": False,
                    "error": "There is no AI decision to undo." if undoing else "There is no AI decision to redo.",
                    "history": self._ai_history_summary_locked(),
                }

            entry = source[-1]
            path = entry.get("path", "")
            target = Path(path)
            existed = target.exists()
            target_exists = bool(entry.get("undoExists" if undoing else "appliedExists", True))
            target_content = str(entry.get("undoContent" if undoing else "appliedContent", ""))

            try:
                if target_exists:
                    self._write_text_atomic(target, target_content)
                elif target.exists():
                    ensure_file_writable(target)
                    target.unlink(missing_ok=True)
            except Exception as exc:
                return {
                    "success": False,
                    "error": f"Could not {'undo' if undoing else 'redo'} the AI decision: {exc}",
                    "history": self._ai_history_summary_locked(),
                }

            source.pop()
            destination.append(entry)
            if len(destination) > self._ai_decision_history_limit:
                del destination[:-self._ai_decision_history_limit]

            return {
                "success": True,
                "direction": "undo" if undoing else "redo",
                "action": entry.get("action", "edited"),
                "path": path,
                "fileName": entry.get("fileName") or Path(path).name,
                "appliedContent": target_content,
                "exists": target_exists,
                "workspaceShapeChanged": existed != target_exists,
                "history": self._ai_history_summary_locked(),
            }

    def undo_ai_edit_decision(self, force: bool = False) -> dict:
        return self._apply_ai_history_decision("undo", force=bool(force))

    def redo_ai_edit_decision(self, force: bool = False) -> dict:
        return self._apply_ai_history_decision("redo", force=bool(force))

    # ── Reverting one edit ───────────────────────────────────────────────

    _REVERT_SUFFIXES = frozenset((".ino", ".cpp", ".c", ".h", ".hpp", ".s", ".py", ".txt", ".md"))

    def _history_root(self) -> Optional[Path]:
        store = self._ai_backup_store
        return Path(store.root) if store else None

    def list_ai_sessions(self) -> list[dict]:
        """Saved sessions of this sketch, newest first. Reads headers; use a worker."""
        root, store = self._history_root(), self._ai_backup_store
        project = self.project_dir
        if root is None or project is None:
            return []
        sessions = ai_revert.list_sessions(root, skip=Path(store.session_dir))
        for session in sessions:
            for item in session["edits"]:
                target = ai_revert.project_path(item, project)
                item["path"] = str(target) if target else item["path"]
                item["available"] = self._revert_target_allowed(target)
        return sessions

    def _revert_target_allowed(self, target: Optional[Path]) -> bool:
        return (target is not None and target.suffix.lower() in self._REVERT_SUFFIXES
                and not any(part.startswith(".") for part in target.relative_to(self.project_dir).parts)
                and self._path_is_in_project(target))

    def get_ai_edit(self, edit_id: str) -> dict:
        """One edit with both complete texts: a history card, or a saved session's record."""
        root = self._history_root()
        if edit_id.startswith("archive:"):
            if root is None:
                raise ValueError("This sketch has no saved AI sessions.")
            return ai_revert.read_edit(root, edit_id)
        record = next((dict(item) for item in self._published_changes if item.get("id") == edit_id), None)
        if record is None:
            raise ValueError("This AI edit is no longer in the history.")
        if not record.get("previewTruncated"):
            return record
        # Cards of large files keep a preview; the session record keeps the whole text.
        review_id, store = str(record.get("reviewId", "")), self._ai_backup_store
        if store:
            with store._lock:
                number = store._review_to_edit.get(review_id)
                saved = dict(store._records.get(number) or {})
            if saved:
                return dict(record, beforeContent=saved["beforeContent"], content=saved["afterContent"])
        for session in ai_revert.list_sessions(root) if root else ():
            for item in session["edits"]:
                if review_id and item["reviewId"] == review_id:
                    saved = ai_revert.read_edit(root, item["id"])
                    return dict(record, beforeContent=saved["beforeContent"], content=saved["content"])
        raise ValueError("Only a preview of this edit was kept, so it cannot be reverted.")

    def plan_ai_revert(self, edit_ids, restore: bool = False) -> dict:
        """What reverting these edits (newest first) would leave; writes nothing.

        ``restore`` puts each file back as it was before its oldest edit here. Without
        it only the edits' own lines are undone and later changes stay.
        """
        project = self.project_dir
        if project is None:
            return {"success": False, "error": "No sketch is open."}
        files, problems = {}, []
        for edit_id in edit_ids:
            try:
                record = self.get_ai_edit(str(edit_id))
            except (OSError, ValueError) as exc:
                problems.append(str(exc))
                continue
            target = ai_revert.project_path(record, project)
            if not self._revert_target_allowed(target):
                problems.append(f"{Path(str(record.get('path', ''))).name or 'A file'} is not a source of this sketch.")
                continue
            key = self._path_key(target)
            if key in self._published_snapshots:
                return {"success": False, "pending": str(target),
                        "error": f"Accept or reject the pending review of {target.name} first."}
            item = files.get(key)
            if item is None:
                try:
                    current, exists = self._read_text_exact(target), True
                except FileNotFoundError:
                    current, exists = "", False
                except OSError as exc:
                    return {"success": False, "error": f"Could not read {target.name}: {exc}"}
                item = files[key] = {"path": str(target), "fileName": target.name, "exists": exists, "current": current,
                                     "resultExists": exists, "result": current, "undone": 0, "blocked": 0, "ids": []}
            item["ids"].append(str(edit_id))
            before, after = str(record.get("beforeContent", "")), str(record.get("content", ""))
            before_exists = bool(record.get("beforeExists", True))
            after_exists = bool(record.get("afterExists", True))
            if restore:
                item.update(resultExists=before_exists, result=before if before_exists else "", undone=item["undone"] + 1)
            elif not before_exists or not after_exists:
                # The edit created or deleted the file: undo that only while nothing else changed it.
                if item["resultExists"] == after_exists and (not after_exists or item["result"] == after):
                    item.update(resultExists=before_exists, result=before if before_exists else "", undone=item["undone"] + 1)
                else:
                    item["blocked"] += 1
            elif not item["resultExists"]:
                item["blocked"] += 1
            else:
                text, undone, blocked = ai_revert.undo_change(item["result"], before, after)
                item["result"], item["undone"] = text, item["undone"] + undone
                item["blocked"] += blocked
        if not files:
            return {"success": False, "error": problems[0] if problems else "There is no AI edit to revert."}
        planned = list(files.values())
        for item in planned:
            item["changed"] = (item["exists"], item["current"]) != (item["resultExists"], item["result"])
        return {"success": True, "restore": bool(restore), "files": planned, "problems": problems,
                "blocked": sum(item["blocked"] for item in planned),
                "changed": sum(item["changed"] for item in planned)}

    def apply_ai_revert(self, plan: dict) -> dict:
        """Write one reviewed plan; AI Undo takes it back. Nothing is written after a newer change."""
        changes = [item for item in plan.get("files", ()) if item.get("changed")]
        if not changes:
            return {"success": False, "error": "These files already are as they were before the edit."}
        with self._pending_ai_lock:
            for item in changes:
                target = Path(item["path"])
                if not self._path_is_in_project(target) or self._path_key(target) in self._pending_ai_edits:
                    return {"success": False, "error": f"Accept or reject the pending review of {target.name} first."}
                try:
                    current, exists = self._read_text_exact(target), True
                except FileNotFoundError:
                    current, exists = "", False
                except OSError as exc:
                    return {"success": False, "error": f"Could not read {target.name}: {exc}"}
                if (current, exists) != (item["current"], item["exists"]):
                    return {"success": False, "conflict": True,
                            "error": f"{target.name} changed since this preview. Open the revert again."}
            written = []
            try:
                for item in changes:
                    written.append(item)
                    self._publish_revert(Path(item["path"]), item["resultExists"], item["result"])
            except Exception as exc:
                for item in reversed(written):
                    try:
                        self._publish_revert(Path(item["path"]), item["exists"], item["current"])
                    except Exception:
                        pass
                return {"success": False, "error": f"Could not revert {Path(written[-1]['path']).name}: {exc}"}
            stamp = datetime.now().astimezone()
            for item in changes:
                key = self._path_key(item["path"])
                review_id = f"revert:{key}:{time.time_ns()}"
                entry = {
                    "decisionId": f"{self._next_ai_review_revision_locked()}:{key}", "reviewId": review_id,
                    "project": str(self.project_dir or ""), "path": item["path"], "fileName": item["fileName"],
                    "action": "reverted", "prompt": "", "promptSource": "external", "promptSourceVersion": 0,
                    "promptSources": [], "promptAgents": [], "appliedExists": item["resultExists"], "appliedContent": item["result"],
                    "undoExists": item["exists"], "undoContent": item["current"],
                }
                if self._ai_backup_store:
                    try:
                        entry["backupFile"] = self._ai_backup_store.record_edit(
                            {"reviewId": review_id, "project": entry["project"], "path": item["path"],
                             "beforeExists": item["exists"], "afterExists": item["resultExists"],
                             "beforeContent": item["current"], "content": item["result"]},
                            status="reverted", decision_entry=entry)
                    except Exception:
                        pass
                self._ai_decision_history.append(entry)
                note = (f"Reverted {stamp:%b %d, %Y %H:%M}; "
                        + ("the file is as it was before this edit." if plan.get("restore") else
                           "lines edited again since were kept." if item["blocked"] else "later changes were kept."))
                for card in self._ai_changes:
                    if card.get("id") in item["ids"] and card.get("status") != "pending":
                        card["status"], card["statusNote"] = "reverted", note
            del self._ai_decision_history[:-self._ai_decision_history_limit]
            self._ai_decision_redo.clear()
            try:
                self._commit_pending_ai_edits_locked()
            except Exception:
                pass
        self._history_changed()
        return {"success": True, "files": [{"path": item["path"], "fileName": item["fileName"],
                                            "exists": item["resultExists"], "content": item["result"],
                                            "shapeChanged": item["exists"] != item["resultExists"]} for item in changes]}

    def _publish_revert(self, target: Path, exists: bool, content: str) -> None:
        if exists:
            self._write_text_atomic(target, content)
        elif target.exists():
            ensure_file_writable(target)
            target.unlink(missing_ok=True)

    def shutdown(self) -> None:
        state_path = self._ai_review_state_path
        if state_path:
            _JOURNAL.flush({str(state_path)}, timeout=2.0)
        if self._ai_backup_store:
            try:
                self._ai_backup_store.shutdown(timeout=1.0)
            except Exception:
                pass


class AIEditWatcher(QObject):
    """
    Lightweight, high-frequency sketch file & signal watcher.
    Filesystem events wake one background scan; a quiet fallback catches
    unsupported watchers without repeatedly seeking through a USB/HDD project
    on the GUI thread. Scan completions belong to the captured project only.
    """
    ai_edit_detected = Signal(str, str, str, bool, bool)  # (path, before, after, before_exists, after_exists)
    simulator_saved = Signal(str, str, bool, bool)        # (path, after, before_exists, after_exists)
    ai_edit_cancelled = Signal(str, bool)                 # (path, exists): the file is back to what it was
    _scan_finished = Signal(object)

    SKETCH_EXTS = {".ino", ".cpp", ".c", ".h", ".hpp", ".s", ".py", ".txt", ".md"}

    def __init__(
        self,
        project_dir: Optional[str | Path],
        review_manager: AIReviewManager,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.project_dir: Optional[Path] = (
            Path(project_dir).resolve(strict=False) if project_dir else None
        )
        self.review_manager = review_manager
        self.has_unsaved_changes: Callable[[Path], bool] = lambda _path: False  # asked from the scan's thread
        self._baseline_contents: dict[str, str] = {}
        self._baseline_mtimes: dict[str, tuple] = {}
        self._pending_settle: dict[str, dict] = {}
        self._last_signal_mtime: float = 0.0
        self._lock = threading.Lock()
        self._generation = 0
        self._scan_running = False
        self._scan_pending = False
        self._baseline_ready = False
        self._force_read = False
        self._save_versions: dict[str, int] = {}
        self._closed = False
        self._user_operations: set[str] = set()
        self._prompt_context_after = time.time()

        # File events are immediate. The fallback is deliberately less frequent
        # even on high-core PCs: faster CPUs do not improve mechanical seeks.
        self._idle_interval = 5000
        self._settle_interval = 250
        self._timer = QTimer(self)
        self._timer.setInterval(self._idle_interval)
        self._timer.timeout.connect(self._poll_step)
        self._wake_timer = QTimer(self)
        self._wake_timer.setSingleShot(True)
        self._wake_timer.setInterval(100)
        self._wake_timer.timeout.connect(self._poll_step)
        self._scan_finished.connect(self._finish_scan, Qt.ConnectionType.QueuedConnection)

        # OS-level filesystem watcher (Windows ReadDirectoryChangesW): zero-overhead event notification
        self._fs_watcher = QFileSystemWatcher(self)
        self._fs_watcher.directoryChanged.connect(self._on_fs_changed)
        self._fs_watcher.fileChanged.connect(self._on_fs_changed)

        if self.project_dir:
            try:
                self._fs_watcher.addPath(str(self.project_dir))
            except Exception:
                pass
            self._timer.start()
            self._poll_step()

    def _on_fs_changed(self, path: str) -> None:
        """Coalesce event bursts, including replacements with coarse timestamps."""
        with self._lock:
            self._force_read = True
        self._wake_timer.start()

    def bind_project(self, project_dir: str | Path) -> None:
        """Switch watcher target when project folder changes."""
        if QThread.currentThread() != self.thread():
            QTimer.singleShot(0, self, lambda: self.bind_project(project_dir))
            return
        resolved = Path(project_dir).resolve(strict=False) if project_dir else None
        with self._lock:
            self.project_dir = resolved
            self._baseline_contents.clear()
            self._baseline_mtimes.clear()
            self._pending_settle.clear()
            self._last_signal_mtime = 0.0
            self._generation += 1
            self._baseline_ready = False
            self._prompt_context_after = time.time()
            self._force_read = False
            self._save_versions.clear()
            self._scan_pending = False

            old_paths = self._fs_watcher.directories() + self._fs_watcher.files()
            if old_paths:
                self._fs_watcher.removePaths(old_paths)

            if self.project_dir:
                try:
                    self._fs_watcher.addPath(str(self.project_dir))
                except Exception:
                    pass
                if not self._timer.isActive():
                    self._timer.start()
            else:
                self._timer.stop()
        self._wake_timer.stop()
        if self.project_dir:
            self._poll_step()

    def _is_sketch_file(self, path: Path) -> bool:
        if not path.is_file():
            return False
        if path.name.startswith("."):
            return False
        if path.name.lower() in APP_INSTRUCTION_NOTES and path.parent.resolve(strict=False) == self.project_dir:
            return False  # The app's AGENTS.md is never an AI edit to review.
        return path.suffix.lower() in self.SKETCH_EXTS

    def _rebuild_baseline(self) -> None:
        """Schedule, rather than synchronously reading every source at startup."""
        with self._lock:
            self._baseline_ready = False
        self._poll_step()

    @staticmethod
    def _signature(stat) -> tuple:
        return (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)

    def note_user_save(self, path: str | Path, content: Optional[str] = None) -> None:
        """Record manual user saves so they are never flagged as external AI edits."""
        target = Path(path)
        key = AIReviewManager._path_key(target)
        try:
            stat = target.stat()
            saved_content = content if content is not None else AIReviewManager._read_text_exact(target)
        except FileNotFoundError:
            stat, saved_content = None, ""
        except OSError:
            return
        with self._lock:
            self._save_versions[key] = self._save_versions.get(key, 0) + 1
            self._pending_settle.pop(key, None)
            if stat is None:
                self._baseline_mtimes.pop(key, None)
                self._baseline_contents.pop(key, None)
            else:
                self._baseline_mtimes[key] = self._signature(stat)
                self._baseline_contents[key] = saved_content

    def knows_text(self, path: str | Path, text: str) -> bool:
        """False while ``path`` holds an edit made outside the editor that is not in review yet."""
        with self._lock:
            if self._closed or not self._baseline_ready:
                return True  # Nothing is compared, so no review will follow.
            known = self._baseline_contents.get(AIReviewManager._path_key(path))
            return known is None or (known == text and not self._scan_running)

    @contextmanager
    def user_file_operation(self, *paths):
        """Invalidate scans before a manual add/rename/delete can touch disk."""
        keys = {AIReviewManager._path_key(path) for path in paths}
        # Match the scan's manager -> watcher lock order.
        with self.review_manager._pending_ai_lock:
            if any(key in self.review_manager._pending_ai_edits for key in keys):
                raise ValueError("Review pending AI changes before modifying this file.")
            with self._lock:
                self._user_operations.update(keys)
                for key in keys:
                    self._save_versions[key] = self._save_versions.get(key, 0) + 1
                    self._pending_settle.pop(key, None)
        try:
            yield
        finally:
            for path in paths:
                self.note_user_save(path)
            with self._lock:
                self._user_operations.difference_update(keys)

    def _poll_step(self) -> None:
        """Dispatch one scan, retaining only one latest pending request."""
        with self._lock:
            if self._closed or not self.project_dir:
                return
            if self._scan_running:
                self._scan_pending = True
                return
            self._scan_running = True
            request = (self._generation, self.project_dir, self._baseline_ready,
                       dict(self._baseline_contents), dict(self._baseline_mtimes),
                       {key: dict(value) for key, value in self._pending_settle.items()},
                       dict(self._save_versions), self._force_read)
            self._force_read = False

        def scan():
            try:
                result = self._scan_project(request)
            except Exception as exc:
                result = {"generation": request[0], "error": str(exc), "events": []}
            with self._lock:
                if self._closed:
                    return
            try:
                # The parent window can delete the QObject after the closed
                # check while a slow scan finishes. Do not report that normal
                # teardown as an unhandled worker failure. Live stale-project
                # completions still reach _finish_scan to release the slot.
                self._scan_finished.emit(result)
            except RuntimeError:
                pass

        try:
            threading.Thread(target=scan, name="MCU_SketchWatcher", daemon=True).start()
        except Exception as exc:
            self._finish_scan({"generation": request[0], "error": str(exc), "events": []})

    def _scan_project(self, request) -> dict:
        generation, project, ready, contents, signatures, pending, versions, force = request
        now = time.monotonic()
        signal_file = project / ".ai_edit_signal"
        prompt_context = None
        try:
            context_file = project / ".mcu_flasher_build_cache" / "ai_prompt.json"
            if context_file.stat().st_size <= 8192:
                candidate = json.loads(context_file.read_text(encoding="utf-8"))
                if (isinstance(candidate, dict) and float(candidate.get("time", 0)) >= self._prompt_context_after
                        and 0 <= time.time() - float(candidate.get("time", 0)) < 3600):
                    prompt_context = candidate
        except (OSError, ValueError, TypeError):
            pass
        try:
            signal_file.stat()
            force = True
            signal_file.unlink(missing_ok=True)
        except OSError:
            pass
        current, watched = {}, []
        # Files added by hand or by an AI to src/ or data/ count too. Those folders are polled, never
        # watched: Windows refuses to rename or delete a watched folder.
        folders = ((project, self.SKETCH_EXTS), *((project / name, C_SOURCE_EXTENSIONS) for name in SOURCE_FOLDERS),
                   (project / WEB_FOLDER, WEB_EXTENSIONS))
        for folder, extensions in folders:
            try:
                entries = os.scandir(folder)
            except OSError:
                if folder is project:
                    raise
                continue  # Most sketches have no src/ or data/.
            with entries:
                for entry in entries:
                    path = Path(entry.path)
                    # Filter names before metadata access: user asset directories or
                    # thousands of unrelated files cost no per-entry stat/resolve.
                    if (path.name.startswith(".") or path.suffix.lower() not in extensions
                            or not entry.is_file(follow_symlinks=False)):
                        continue
                    if folder == project and path.name.lower() in APP_INSTRUCTION_NOTES:
                        continue  # The app's AGENTS.md is never an AI edit to review.
                    key = (AIReviewManager._path_key(path) if entry.is_symlink()
                           else os.path.normcase(os.path.abspath(entry.path)))
                    try:
                        stat = entry.stat()
                        # Windows directory snapshots can omit file identity and
                        # report different creation metadata than a handle stat.
                        # Use the same reliable identity for scan and read checks.
                        if not stat.st_ino:
                            stat = path.stat()
                        current[key] = (path, self._signature(stat))
                    except OSError:
                        continue
                    if folder is project:
                        watched.append(path)
        for key, (path, signature) in current.items():
            if not ready:
                try:
                    contents[key] = AIReviewManager._read_text_exact(path)
                    signatures[key] = signature
                except OSError:
                    pass
                continue
            previous = signatures.get(key)
            if previous != signature or force:
                item = pending.setdefault(key, {
                    "path": str(path), "before": contents.get(key, ""),
                    "before_exists": previous is not None,
                    "last_change_time": now, "last_mtime": signature,
                    "prompt_context": prompt_context,
                })
                if item["last_mtime"] != signature:
                    item["prompt_context"] = _merge_prompt_context(item.get("prompt_context"), prompt_context)
                    item["last_mtime"] = signature
                    item["last_change_time"] = now
        if ready:
            for key in set(signatures) - set(current):
                item = pending.setdefault(key, {
                    "path": key, "before": contents.get(key, ""), "before_exists": True,
                    "last_change_time": now, "last_mtime": None,
                    "prompt_context": prompt_context,
                })
                if item["last_mtime"] is not None:
                    item["prompt_context"] = _merge_prompt_context(item.get("prompt_context"), prompt_context)
                    item["last_mtime"] = None
                    item["last_change_time"] = now
        pending = {key: value for key, value in pending.items() if key in current or key in signatures}
        events = []
        event_contexts = {}
        for key, item in list(pending.items()):
            if now - item["last_change_time"] < 0.35:
                continue
            if key not in current:
                pending.pop(key, None)
                contents.pop(key, None)
                signatures.pop(key, None)
                events.append((key, item["path"], item["before"], "", True, False))
                event_contexts[key] = item.get("prompt_context")
                continue
            path, signature = current[key]
            try:
                after = retry_transient_file_operation(
                    lambda: AIReviewManager._read_text_exact(path), attempts=3, delay=0.05)
                # Do not combine bytes from an in-flight replacement with its
                # previous signature. Wait for another settled pass instead.
                if signature != self._signature(path.stat()):
                    item["last_change_time"] = time.monotonic()
                    continue
            except OSError:
                continue
            before, exists = item["before"], item["before_exists"]
            signatures[key], contents[key] = signature, after
            pending.pop(key, None)
            if before != after or not exists:
                events.append((key, str(path), before, after, exists, True))
                event_contexts[key] = item.get("prompt_context")

        published = []
        with self._lock:
            if self._closed or generation != self._generation:
                return {"generation": generation, "events": []}
            # Manual saves while a slow scan was reading win for that file.
            for key in set(current) | set(self._baseline_mtimes):
                if versions.get(key, 0) != self._save_versions.get(key, 0):
                    continue
                if key in contents:
                    self._baseline_contents[key] = contents[key]
                    self._baseline_mtimes[key] = signatures[key]
                elif key not in signatures:
                    self._baseline_contents.pop(key, None)
                    self._baseline_mtimes.pop(key, None)
                if key in pending:
                    self._pending_settle[key] = pending[key]
                else:
                    self._pending_settle.pop(key, None)
            self._baseline_ready = True
            for key in list(self._pending_settle):
                if key not in current and key not in signatures:
                    self._pending_settle.pop(key, None)
            eligible = [event for event in events
                        if versions.get(event[0], 0) == self._save_versions.get(event[0], 0)
                        and event[0] not in self._user_operations]
        # The MCU Simulator works in the same folder: what it saves is the user's own edit. A file with
        # unsaved changes here, or one already in review, still goes through the review.
        simulator = []
        for event in list(eligible):
            key, path, _before, after, _existed, exists = event
            relative = os.path.relpath(path, project).replace(os.sep, "/")
            if not saved_by_simulator(project, relative, after if exists else None):
                continue
            if self.has_unsaved_changes(Path(path)) or self.review_manager.has_pending_ai_edit(path):
                event_contexts[key] = {"id": f"simulator:{time.time_ns()}", "prompt": "Saved in MCU Simulator"}
            else:
                eligible.remove(event)
                simulator.append(event)
        cancelled = []
        # Journal I/O is rare, but must also stay off the GUI thread. The
        # manager checks the captured project atomically with journal mutation.
        for key, *event in eligible:
            with self._lock:
                valid = (not self._closed and generation == self._generation
                         and versions.get(key, 0) == self._save_versions.get(key, 0)
                         and key not in self._user_operations)
            if not valid:
                continue
            def still_valid():
                with self._lock:
                    return (not self._closed and generation == self._generation
                            and versions.get(key, 0) == self._save_versions.get(key, 0)
                            and key not in self._user_operations)
            result = self.review_manager.queue_ai_edit_snapshot(
                *event, expected_project=project, expected_valid=still_valid,
                prompt_context=event_contexts.get(key))
            if result == "cancelled":
                cancelled.append((key, event[0], event[4]))
            elif result:
                published.append((key, *event))
        return {"generation": generation, "events": published, "simulator": simulator, "cancelled": cancelled,
                "files": [str(path) for path in watched], "save_versions": versions}

    def _finish_scan(self, result) -> None:
        """Queued GUI completion: Qt watcher/timer changes never run in workers."""
        with self._lock:
            self._scan_running = False
            valid = not self._closed and result.get("generation") == self._generation
            again = self._scan_pending
            self._scan_pending = False
            settling = bool(self._pending_settle)
        if valid and not result.get("error"):
            # Watching actual sources matters on Linux: directory events alone
            # need not report modifications to existing files. Bound kernel slots.
            wanted = set(result.get("files", [])[:512])
            existing = set(self._fs_watcher.files())
            if existing - wanted:
                self._fs_watcher.removePaths(list(existing - wanted))
            if wanted - existing:
                self._fs_watcher.addPaths(list(wanted - existing))
            for key, *event in result.get("events", []):
                with self._lock:
                    saved_since_scan = (result.get("save_versions", {}).get(key, 0)
                                        != self._save_versions.get(key, 0))
                if not saved_since_scan:
                    self.ai_edit_detected.emit(*event)
            for _key, path, exists in result.get("cancelled", []):
                self.ai_edit_cancelled.emit(path, exists)
            for key, path, _before, after, existed, exists in result.get("simulator", []):
                self.simulator_saved.emit(path, after, existed, exists)
            self._timer.setInterval(self._settle_interval if settling else self._idle_interval)
        if not self._closed and (again or not valid):
            self._wake_timer.start()

    def shutdown(self) -> None:
        self._timer.stop()
        self._wake_timer.stop()
        with self._lock:
            self._closed = True
            self._generation += 1
            self._scan_pending = False
