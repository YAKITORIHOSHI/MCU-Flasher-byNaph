"""Repository-backed application updates for MCU Flasher Bootstrap.

Bootstrap checks the canonical GitHub repository before the GUI starts.  When
the configured branch moves ahead of this copy, it stages a fresh, shallow Git
clone and only then refreshes the application-owned source files in place. If
Git is not available, it uses GitHub's immutable archive for the same verified
commit, so a normal Windows or native Ubuntu installation does not depend on a
separately installed Git client.

An update never moves a copy backwards. A copy records the commit it holds in
``src/dbs/source_revision.json``, written by the release build and by every
update. GitHub must say the branch is newer than that before anything changes,
and a copy that cannot say what it holds is left exactly as it is: replacing it
could destroy newer work, and a missed update costs nothing.

The updater intentionally does not turn an installation into a working copy.
Its checkout, update record and rollback material live under per-user state.
Settings, sketches, project caches, private runtimes, installers and catalog
data remain in the existing installation and are never copied from GitHub.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import errno
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
import uuid
import zipfile


REPOSITORY = "YAKITORIHOSHI/MCU-Flasher-byNaph"
REPOSITORY_URL = f"https://github.com/{REPOSITORY}.git"
DEFAULT_BRANCH = "main"
# The list form carries no diff: a single-commit answer lists every changed file, and a
# large commit (one removed 101 files) passed the metadata limit and stopped every update.
COMMIT_API_URL = f"https://api.github.com/repos/{REPOSITORY}/commits?sha={{branch}}&per_page=1"
# Page 2 omits the changed-file list, which keeps this response to a few kilobytes.
COMPARE_API_URL = f"https://api.github.com/repos/{REPOSITORY}/compare/{{base}}...{{head}}?page=2&per_page=1"
# A release ZIP records the commit it was built from, beside its other generated data.
BUNDLED_REVISION_FILE = "src/dbs/source_revision.json"
SOURCE_ARCHIVE_URL = f"https://codeload.github.com/{REPOSITORY}/zip/{{commit}}"

STATE_SCHEMA = 2
MAX_METADATA_BYTES = 512 * 1024
MAX_STATE_BYTES = 4 * 1024 * 1024
MAX_SOURCE_FILES = 20_000
MAX_SOURCE_BYTES = 2 * 1024 * 1024 * 1024
MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_ARCHIVE_EXTRACTED_BYTES = 2 * 1024 * 1024 * 1024
MAX_ARCHIVE_FILES = 30_000
MIN_FREE_SPACE_BYTES = 256 * 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 1024 * 1024
CLONE_TIMEOUT_SECONDS = 15 * 60
# A verified blobless checkout kept between updates, beside the update record, so
# an update downloads only the files that changed. Past this size it starts over.
SOURCE_CACHE_DIRECTORY = "source-cache"
MAX_SOURCE_CACHE_BYTES = 512 * 1024 * 1024
ARCHIVE_TIMEOUT_SECONDS = 15 * 60
# GitHub's archive arrives without a size, so the bar measures it against the size of
# the last archive this copy downloaded, or this estimate before the first one.
ARCHIVE_SIZE_ESTIMATE_BYTES = 44 * 1024 * 1024
# How much of one update's bar each stage fills. Unpacking and installing take seconds
# to minutes and were silent, which left the download's last numbers standing still.
CLONE_STAGE_SHARE = (0.0, 85.0)
ARCHIVE_STAGE_SHARES = {"download": (0.0, 70.0), "unpack": (70.0, 82.0)}
INSTALL_STAGE_SHARE = (85.0, 100.0)
ARCHIVE_INSTALL_STAGE_SHARE = (82.0, 100.0)
# Each startup request gets this long. A launch normally makes two, and a window
# appears only afterwards, so the launcher's whole check is bounded by the budget.
# Running out of it only postpones an update to a later launch.
STARTUP_CHECK_TIMEOUT_SECONDS = 3.0
STARTUP_CHECK_BUDGET_SECONDS = 6.0
GIT_FALLBACK_TIMEOUT_SECONDS = 10.0
GIT_FALLBACK_HISTORY = 128
# ``urlopen`` applies its timeout to individual socket operations. These bound
# how far one blocked operation can overrun a deadline, and a stall this long is
# treated as failure, so an ordinary pause must fit: one second made slow links
# look offline and ended archive downloads at their first brief stall.
METADATA_IO_SLICE_SECONDS = 2.0
ARCHIVE_IO_SLICE_SECONDS = 30.0
# A scanner can briefly hold a file just written. Only these Windows sharing
# errors retry, with the same elapsed-time discipline as the release seed.
_WINDOWS_SHARING_ERRORS = frozenset((5, 32, 33))
REPLACE_ATTEMPTS = 8
REPLACE_RETRY_SECONDS = 0.25

REQUIRED_SOURCE_FILES = frozenset((
    "mcu_flash_gui.py",
    "src/modules/bootstrap.py",
    "src/modules/launcher.py",
    "direct/ubuntu/run.sh",
    "LAUNCHER/README.md",
))
# The three programs of one folder, by files each cannot start without.
PROGRAM_FILES = {
    "MCU Flasher": ("mcu_flash_gui.py", "main/core/config.py", "src/modules/bootstrap.py", "direct/ubuntu/run.sh",
                    "direct/windows/run.vbs", "LAUNCHER/UBUNTU"),
    "MCU Lite": ("LITE-MODE/WINDOWS.exe", "LITE-MODE/UBUNTU", "LITE-MODE/UBUNTU_ARM64", "LITE-MODE/run.sh",
                 "LITE-MODE/python/worker.py"),
    "MCU Simulator": ("SIMULATOR/WINDOWS.exe", "SIMULATOR/UBUNTU", "SIMULATOR/run.sh",
                      "SIMULATOR/mcu_simulator/bootstrap.py", "SIMULATOR/mcu_simulator/main.py"),
}
RESTORES_A_DAY = 3
_COMMIT = re.compile(r"^[0-9a-f]{40,64}$")
_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_INVALID_PATH_CHARACTERS = frozenset('<>:"|?*')
_LFS_PREFIX = b"version https://git-lfs.github.com/spec/v1\n"
_WINDOWS_RESERVED_BASENAMES = frozenset((
    "con", "prn", "aux", "nul",
    *(f"com{number}" for number in range(1, 10)),
    *(f"lpt{number}" for number in range(1, 10)),
))

_PROTECTED_TOP_LEVEL = frozenset((
    ".git", ".mcu_flasher_build_cache", ".mcu_ai_edits", ".pio", ".vscode",
    ".clangd", ".opencode", "temp", "logs", "env", ".venv", ".venv-linux",
    ".venv-macos", ".ubuntu-tools", ".macos-tools", ".ai-agents", "index_json", "installers",
    "mcu_flasher_apk",  # The phone app's source: no desktop copy runs it.
))
_PROTECTED_DYNAMIC_FILES = frozenset((
    "src/dbs/bootstrap_config.json",
    "src/dbs/arduino_browser_settings.json",
    "src/dbs/arduino_cli_path.txt",
    "src/dbs/dbs_notif.json",
    "src/gui_config.json",
    ".mcu_gui_config.json",
    ".mcu_cloud_link.json",
    ".owner_config.json",
    ".owner_tickets.json",
    "agents.md",
    # This copy's own record. An update writes it directly and never takes it from a checkout.
    "src/dbs/source_revision.json",
    # The active Windows launcher may still have a process handle while its
    # Bootstrap child runs. Its source update is deferred to a packaged update.
    "launcher/windows.exe",
))
_PROTECTED_PREFIXES = frozenset((
    "src/_python",
    "src/env",
    "src/.user-data",
))


class ApplicationUpdateError(RuntimeError):
    """A repository update could not be checked or installed safely."""


class _GitUnavailable(ApplicationUpdateError):
    """The optional local Git client cannot start; archive fallback is allowed."""


class _UnknownRecordedCommit(ApplicationUpdateError):
    """GitHub has never seen the commit a copy records, so it cannot compare it."""


# A shallow clone is about 16 MB, which a slow link needs minutes for. Git reports
# its own phases; they are spread over one bar so it never runs back to zero.
_CLONE_PHASES = {
    "receiving objects": (0.0, 85.0, "Downloading"),
    "resolving deltas": (85.0, 93.0, "Unpacking"),
    "updating files": (93.0, 100.0, "Writing files"),
    "checking out files": (93.0, 100.0, "Writing files"),
}
_GIT_PROGRESS = re.compile(
    r"^(?:remote:\s*)?(?P<phase>[A-Za-z][A-Za-z ]*?):\s+(?:(?P<percent>\d{1,3})%\s*)?"
    r"(?:\((?P<done>\d+)/(?P<total>\d+)\))?,?\s*(?P<rest>.*)$"
)
# Progress is reported at most this often, and at least this often while a phase
# is quiet, so the elapsed time keeps moving even while GitHub prepares the pack.
PROGRESS_INTERVAL_SECONDS = 0.25
PROGRESS_HEARTBEAT_SECONDS = 1.0


@dataclass(frozen=True)
class TransferProgress:
    """How far a source download has come, for a progress bar or a log line."""

    phase: str
    # Across the whole download, 0–100; None while nothing can be measured yet.
    percent: float | None
    detail: str = ""
    elapsed: float = 0.0

    def describe(self) -> str:
        parts = [self.phase]
        if self.percent is not None:
            parts.append(f"{self.percent:.0f}%")
        if self.detail:
            parts.append(self.detail)
        minutes, seconds = divmod(int(self.elapsed), 60)
        parts.append(f"{minutes}:{seconds:02d} elapsed")
        return " · ".join(parts)


def estimated_percent(received: int, expected: int | None) -> float | None:
    """How much of a download whose size is only estimated has arrived.

    Up to 90% this is the plain fraction. Past that the bar keeps creeping towards
    99% however far the estimate was off, instead of standing at a cap."""
    if not expected or expected <= 0:
        return None
    fraction = max(0.0, float(received)) / float(expected)
    if fraction <= 0.9:
        return fraction * 100.0
    return 90.0 + 9.0 * (1.0 - math.exp(-(fraction - 0.9) / 0.2))


def _stage_progress(progress: Callable[[TransferProgress], None] | None, share: tuple[float, float],
                    began: float) -> Callable[[TransferProgress], None] | None:
    """Spread one stage's 0-100% over its share of the update's single bar.

    The elapsed time is the whole update's, so the clock keeps running from one
    stage to the next instead of restarting or freezing between them."""
    if progress is None:
        return None
    low, high = share

    def send(update: TransferProgress) -> None:
        percent = None if update.percent is None else (
            low + (high - low) * max(0.0, min(100.0, float(update.percent))) / 100.0)
        progress(TransferProgress(update.phase, percent, update.detail, time.monotonic() - began))
    return send


def _counted_progress(progress: Callable[[TransferProgress], None] | None, phase: str,
                      unit: str = "files") -> Callable[..., None]:
    """Report a counted step at most every PROGRESS_INTERVAL_SECONDS (and on request)."""
    started = time.monotonic()
    last_sent = [-1.0]

    def send(done: int, total: int, force: bool = False) -> None:
        if progress is None:
            return
        now = time.monotonic()
        if not force and now - last_sent[0] < PROGRESS_INTERVAL_SECONDS:
            return
        last_sent[0] = now
        percent = 100.0 if total <= 0 else min(100.0, done * 100.0 / total)
        try:
            progress(TransferProgress(phase, percent, f"{done}/{total} {unit}", now - started))
        except Exception:
            pass  # A display failure must not stop or fail the update itself.
    return send


def parse_git_progress(line: str) -> tuple[str, float | None, str] | None:
    """Read one of git's progress records as (phase, overall percent, detail)."""
    match = _GIT_PROGRESS.match(line.strip())
    if not match:
        return None
    key = match.group("phase").strip().casefold()
    rest = match.group("rest").strip().rstrip(".").strip()
    if rest.casefold().endswith("done"):
        rest = rest[:-4].rstrip(", ").strip()
    detail = rest
    if match.group("done") and match.group("total") and not rest:
        detail = f"{match.group('done')}/{match.group('total')}"
    if key in _CLONE_PHASES:
        if match.group("percent") is None:
            return None
        start, end, label = _CLONE_PHASES[key]
        fraction = min(100, int(match.group("percent"))) / 100.0
        return label, start + (end - start) * fraction, detail
    if line.lstrip().startswith("remote:") and key in {
            "enumerating objects", "counting objects", "compressing objects", "total"}:
        # GitHub is still assembling the pack: nothing has arrived to measure yet.
        return "GitHub is preparing the source", None, ""
    return None


@dataclass(frozen=True)
class SourceCandidate:
    """One immutable commit selected from the configured GitHub branch."""

    commit: str
    branch: str
    repository: str = REPOSITORY
    # When GitHub says this commit was made. Only needed to judge a rewritten branch.
    committed_at: str = ""

    def __post_init__(self) -> None:
        if self.repository != REPOSITORY or not _COMMIT.fullmatch(self.commit):
            raise ApplicationUpdateError("The GitHub source revision is invalid.")
        _validate_branch(self.branch)

    def to_dict(self) -> dict[str, str]:
        return {"repository": self.repository, "branch": self.branch, "commit": self.commit}


@dataclass(frozen=True)
class UpdateCheck:
    """A bounded non-mutating update result."""

    status: str
    candidate: SourceCandidate | None = None
    detail: str = ""


@dataclass(frozen=True)
class InstalledUpdate:
    """A verified repository source refresh that is ready to restart."""

    candidate: SourceCandidate
    changed_files: int
    preserved_files: int
    strategy: str


@dataclass(frozen=True)
class _Operation:
    relative: PurePosixPath
    prior_exists: bool


def _validate_branch(branch: str) -> str:
    if not isinstance(branch, str):
        raise ApplicationUpdateError("The GitHub update branch is invalid.")
    branch = branch.strip()
    if (not _BRANCH.fullmatch(branch) or ".." in branch
            or branch.startswith("/") or branch.endswith("/")):
        raise ApplicationUpdateError("The GitHub update branch is invalid.")
    return branch


def update_branch(config: object | None = None, *, environ: dict[str, str] | None = None) -> str:
    """Return the explicitly selected source branch, defaulting to main."""
    env = os.environ if environ is None else environ
    configured = str(env.get("MCU_FLASHER_UPDATE_BRANCH", "")).strip()
    if not configured and isinstance(config, dict):
        selected = config.get("app_update_branch", "")
        configured = selected.strip() if isinstance(selected, str) else ""
    return _validate_branch(configured or DEFAULT_BRANCH)


def automatic_updates_enabled(config: object | None = None, *, environ: dict[str, str] | None = None) -> bool:
    """Source updates install by themselves; only the environment's opt-outs and a policy
    other than "auto" stop them. A ``skip_updates`` value an older version saved is ignored."""
    env = os.environ if environ is None else environ
    if str(env.get("MCU_FLASHER_DISABLE_APP_UPDATE", "")).strip().casefold() in {"1", "true", "yes"}:
        return False
    if str(env.get("MCU_FLASH_GUI_SKIP_UPDATES", "")).strip().casefold() in {"1", "true", "yes"}:
        return False
    if not isinstance(config, dict):
        return True
    return str(config.get("app_update_policy", "auto")).strip().casefold() in {"", "auto"}


def _installation_root(root: Path | str) -> Path:
    path = Path(root).expanduser()
    try:
        info = path.lstat()
    except OSError as exc:
        raise ApplicationUpdateError(f"The application folder cannot be inspected: {path}") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise ApplicationUpdateError("The application folder is redirected or invalid.")
    try:
        return path.resolve(strict=True)
    except OSError as exc:
        raise ApplicationUpdateError("The application folder cannot be resolved.") from exc


def update_skip_reason(root: Path | str) -> str | None:
    """Return why this installation cannot safely receive an auto refresh."""
    try:
        install_root = _installation_root(root)
    except ApplicationUpdateError as exc:
        return str(exc)
    if (install_root / ".git").exists():
        return "this is a Git working copy; source control manages its updates"
    if not all((install_root / relative).is_file() for relative in REQUIRED_SOURCE_FILES):
        return "the installation does not have the required MCU Flasher source layout"
    return None


def _user_state_base(*, environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    override = str(env.get("MCU_FLASHER_STATE_DIR", "")).strip()
    if override:
        return Path(os.path.expandvars(os.path.expanduser(override)))
    from src.modules.platform_runtime import app_home
    return app_home() / "state"


def _installation_key(root: Path) -> str:
    value = str(root).casefold() if os.name == "nt" else str(root)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def update_state_path(root: Path | str, *, state_base: Path | str | None = None) -> Path:
    install_root = _installation_root(root)
    base = Path(state_base) if state_base is not None else _user_state_base()
    return base / "application-updates" / _installation_key(install_root) / "update-state.json"


def _read_json(path: Path, *, limit: int = MAX_STATE_BYTES) -> dict[str, Any]:
    try:
        if not path.is_file() or path.stat().st_size > limit:
            return {}
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, UnicodeError, ValueError):
        return {}


def _write_json_atomically(path: Path, value: dict[str, Any]) -> None:
    temporary: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(value, sort_keys=True, indent=2) + "\n"
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        raise ApplicationUpdateError(f"The update record could not be saved: {exc}") from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _api_response_is_allowed(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname is not None and parsed.hostname.casefold() == "api.github.com"


def _archive_response_is_allowed(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname is not None and parsed.hostname.casefold() == "codeload.github.com"


def _network_deadline(timeout: float, operation: str) -> float:
    """Return a finite monotonic deadline for one remote operation."""
    try:
        seconds = float(timeout)
    except (TypeError, ValueError) as exc:
        raise ApplicationUpdateError(f"{operation} has an invalid time budget.") from exc
    if not 0.0 < seconds < float("inf"):
        raise ApplicationUpdateError(f"{operation} has an invalid time budget.")
    return time.monotonic() + seconds


def _remaining_network_timeout(deadline: float, operation: str,
                               io_slice: float = METADATA_IO_SLICE_SECONDS) -> float:
    """Bound each socket operation and reject an elapsed overall budget."""
    remaining = deadline - time.monotonic()
    if remaining <= 0.0:
        raise ApplicationUpdateError(f"{operation} timed out before it could finish.")
    return max(0.001, min(remaining, io_slice))


def _ensure_network_time(deadline: float, operation: str) -> None:
    if time.monotonic() >= deadline:
        raise ApplicationUpdateError(f"{operation} timed out before it could finish.")


def _read_limited_response(response: Any, *, maximum: int, deadline: float, operation: str) -> bytes:
    """Read a small response without letting a trickle defeat its deadline."""
    received = bytearray()
    while len(received) <= maximum:
        _ensure_network_time(deadline, operation)
        chunk = response.read(min(64 * 1024, maximum + 1 - len(received)))
        _ensure_network_time(deadline, operation)
        if not chunk:
            return bytes(received)
        if not isinstance(chunk, bytes):
            raise ApplicationUpdateError(f"{operation} returned an invalid response.")
        received.extend(chunk)
    return bytes(received)


def _commit_date(payload: object) -> str:
    """The committer date from GitHub commit metadata, or nothing if it is not usable."""
    try:
        value = payload["commit"]["committer"]["date"]  # type: ignore[index]
    except (KeyError, TypeError):
        return ""
    return value if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value) else ""


def parse_remote_commit(payload: object, branch: str) -> SourceCandidate:
    """Validate GitHub commit metadata before it controls a checkout."""
    branch = _validate_branch(branch)
    if not isinstance(payload, dict):
        raise ApplicationUpdateError("GitHub returned invalid source update metadata.")
    commit = str(payload.get("sha", "")).strip().casefold()
    return SourceCandidate(commit=commit, branch=branch, committed_at=_commit_date(payload))


def _read_remote_commit(*, branch: str, timeout: float,
                        opener: Callable[..., Any] = urlopen) -> SourceCandidate:
    operation = "GitHub source metadata"
    deadline = _network_deadline(timeout, operation)
    request = Request(
        COMMIT_API_URL.format(branch=quote(branch, safe="")),
        headers={"Accept": "application/vnd.github+json", "User-Agent": "MCU-Flasher-Bootstrap"},
    )
    try:
        with opener(request, timeout=_remaining_network_timeout(deadline, operation)) as response:
            _ensure_network_time(deadline, operation)
            status = int(getattr(response, "status", None) or response.getcode())
            if not _api_response_is_allowed(response.geturl()):
                raise ApplicationUpdateError("GitHub source metadata was redirected to an untrusted location.")
            if status != 200:
                raise ApplicationUpdateError(f"GitHub returned source update status {status}.")
            raw = _read_limited_response(response, maximum=MAX_METADATA_BYTES,
                                         deadline=deadline, operation=operation)
    except HTTPError as exc:
        raise ApplicationUpdateError(f"GitHub could not check for a source update ({exc.code}).") from exc
    except (URLError, OSError, TimeoutError) as exc:
        raise ApplicationUpdateError(f"GitHub could not be reached: {exc}") from exc
    if len(raw) > MAX_METADATA_BYTES:
        raise ApplicationUpdateError("GitHub source metadata is too large.")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise ApplicationUpdateError("GitHub source metadata is invalid.") from exc
    if not isinstance(payload, list) or len(payload) != 1:
        raise ApplicationUpdateError("GitHub returned invalid source update metadata.")
    return parse_remote_commit(payload[0], branch)


_RECORD_DATE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def _recorded_commit(install_root: Path) -> str | None:
    """The commit this copy's own record names, written by a release build or an update."""
    commit = _read_json(install_root / BUNDLED_REVISION_FILE, limit=4096).get("commit")
    return commit if isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit) else None


def _recorded_date(record: dict[str, Any], *keys: str) -> str:
    """The first fixed-width UTC commit date a record carries, or nothing usable."""
    for key in keys:
        value = record.get(key)
        if isinstance(value, str) and _RECORD_DATE.fullmatch(value):
            return value
    return ""


def _known_dates(install_root: Path, state: dict[str, Any]) -> dict[str, str]:
    """When each known commit was made, as far as this copy's own records say.

    GitHub can only compare commits it has. A record whose commit was amended or
    never pushed (one release recorded such a commit) answers 404 forever; its
    date is then the only honest way to tell whether the branch is later work.
    ``timestamp`` is what that hand-made release record called its date.
    """
    dates: dict[str, str] = {}
    record = _read_json(install_root / BUNDLED_REVISION_FILE, limit=4096)
    recorded = _recorded_commit(install_root)
    if recorded:
        dates[recorded] = _recorded_date(record, "committed_at", "timestamp")
    applied = state.get("applied_commit")
    if isinstance(applied, str) and applied not in dates:
        dates[applied] = _recorded_date(state, "applied_committed_at")
    return dates


def _known_commits(install_root: Path, state: dict[str, Any]) -> list[str]:
    """Every commit this copy is known to hold.

    Both can be true at once and either can be the newer: a release extracted over an
    updated folder has a newer record than the per-user state left from before, and an
    update applied by an older version has newer state than the release's own record.
    """
    known = []
    recorded = _recorded_commit(install_root)
    if recorded:
        known.append(recorded)
    applied = state.get("applied_commit")
    if (isinstance(applied, str) and _COMMIT.fullmatch(applied) and applied not in known
            and state.get("repository") in (None, REPOSITORY)):
        known.append(applied)
    return known


def _branch_offers_newer_source(installed: str, candidate: SourceCandidate, *, timeout: float,
                                opener: Callable[..., Any] = urlopen) -> bool:
    """Ask GitHub how the branch relates to a commit this copy holds.

    A fresh release may be newer than the update branch, so "different" alone must
    never replace it. A rewritten branch has diverged, so neither contains the other:
    it is followed only when it really is the later work.
    """
    operation = "GitHub source comparison"
    deadline = _network_deadline(timeout, operation)
    request = Request(COMPARE_API_URL.format(base=installed, head=candidate.commit),
                      headers={"Accept": "application/vnd.github+json", "User-Agent": "MCU-Flasher-Bootstrap"})
    try:
        with opener(request, timeout=_remaining_network_timeout(deadline, operation)) as response:
            if not _api_response_is_allowed(response.geturl()):
                raise ApplicationUpdateError("GitHub source comparison redirected to an unsafe location.")
            raw = _read_limited_response(response, maximum=MAX_METADATA_BYTES, deadline=deadline, operation=operation)
        comparison = json.loads(raw.decode("utf-8"))
        status = comparison.get("status")
    except ApplicationUpdateError:
        raise
    except HTTPError as exc:
        if exc.code in (404, 422):
            # GitHub answered, and it has no such commit (or no shared history with it).
            raise _UnknownRecordedCommit(f"GitHub does not know the recorded commit {installed[:7]}.") from exc
        raise ApplicationUpdateError(f"GitHub source comparison is unavailable: {exc}") from exc
    except (URLError, OSError, TimeoutError, UnicodeError, ValueError, AttributeError) as exc:
        raise ApplicationUpdateError(f"GitHub source comparison is unavailable: {exc}") from exc
    if status not in ("ahead", "behind", "identical", "diverged"):
        raise ApplicationUpdateError("GitHub returned an unrecognized source comparison.")
    if status != "diverged":
        return status == "ahead"
    installed_at = _commit_date(comparison.get("base_commit"))
    # These dates are fixed-width UTC, so they compare as text. Without both, nothing says this is newer.
    return bool(installed_at and candidate.committed_at and candidate.committed_at > installed_at)


def _check_git_history(branch: str, known: list[str], timeout: float) -> UpdateCheck:
    """Check the same upstream when its REST API is unreachable. Fetch commit objects only."""
    deadline = _network_deadline(timeout, "Git source check")
    with tempfile.TemporaryDirectory(prefix="mcu-update-check-") as directory:
        scratch = Path(directory)

        def git(*arguments):
            return _run_git(list(arguments), cwd=scratch,
                            timeout=_remaining_network_timeout(deadline, "Git source check", timeout))

        git("init", "--bare", "--template=")
        _git_with_progress(["-c", "protocol.version=2", "fetch", "--quiet", "--no-tags", "--filter=tree:0",
                            f"--depth={GIT_FALLBACK_HISTORY}", REPOSITORY_URL, f"refs/heads/{branch}"],
                           cwd=scratch, deadline=deadline, progress=None, cancelled=None, operation="check")
        history = git("log", f"--max-count={GIT_FALLBACK_HISTORY}", "--format=%H %ct", "FETCH_HEAD")
    try:
        commits = [line.split() for line in history.decode("ascii").splitlines()]
        commit, timestamp = commits[0]
        committed_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(timestamp)))
        candidate = SourceCandidate(commit=commit, branch=branch, committed_at=committed_at)
    except (UnicodeError, ValueError, IndexError, OSError, OverflowError) as error:
        raise ApplicationUpdateError("Git returned invalid source update metadata.") from error
    if not known:
        return UpdateCheck("unidentified", candidate, "this copy does not record which version it is, so it is left as it is")
    if candidate.commit in known:
        return UpdateCheck("current", candidate, "checked through Git after the GitHub API was unavailable")
    ancestors = {entry[0] for entry in commits if len(entry) == 2}
    if not all(installed in ancestors for installed in known):
        raise ApplicationUpdateError("Git could not verify that the branch is newer than every installed revision.")
    return UpdateCheck("available", candidate, "checked through Git after the GitHub API was unavailable")


def check_for_update(root: Path | str, *, config: object | None = None, timeout: float = 3.0,
                     state_base: Path | str | None = None,
                     opener: Callable[..., Any] = urlopen, git_timeout: float = 0) -> UpdateCheck:
    """Check the canonical GitHub branch with a short, bounded startup request."""
    reason = update_skip_reason(root)
    if reason:
        return UpdateCheck("skipped", detail=reason)
    try:
        branch = update_branch(config)
    except ApplicationUpdateError as exc:
        return UpdateCheck("unavailable", detail=str(exc))

    install_root = _installation_root(root)
    state_file = update_state_path(install_root, state_base=state_base)
    state = _read_json(state_file)
    known = _known_commits(install_root, state)
    detail = ""
    try:
        candidate = _read_remote_commit(branch=branch, timeout=timeout, opener=opener)
        if not known:
            return UpdateCheck(
                "unidentified", candidate,
                "this copy does not record which version it is, so it is left as it is")
        # Replacing needs the branch to be newer than everything this copy might hold.
        current = candidate.commit in known
        dates = _known_dates(install_root, state)
        for installed in known:
            if current:
                break
            try:
                current = not _branch_offers_newer_source(installed, candidate, timeout=timeout, opener=opener)
            except _UnknownRecordedCommit:
                # Judge an unknown commit as a rewritten branch is judged: only clearly
                # later work replaces it, and without both dates nothing does.
                recorded_at = dates.get(installed, "")
                if not (recorded_at and candidate.committed_at):
                    raise
                current = not candidate.committed_at > recorded_at
    except ApplicationUpdateError as exc:
        if not git_timeout:
            return UpdateCheck("unavailable", detail=str(exc))
        try:
            checked = _check_git_history(branch, known, git_timeout)
        except ApplicationUpdateError as fallback:
            return UpdateCheck("unavailable", detail=f"{exc} Git source check: {fallback}")
        if checked.status == "unidentified":
            return checked
        candidate = checked.candidate
        current = checked.status == "current"
        detail = checked.detail
    cached = {
        "schema": STATE_SCHEMA,
        "repository": candidate.repository,
        "branch": candidate.branch,
        "latest_commit": candidate.commit,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "applied_commit": state.get("applied_commit") if isinstance(state.get("applied_commit"), str) else "",
        "applied_at": state.get("applied_at") if isinstance(state.get("applied_at"), str) else "",
        "managed_files": state.get("managed_files") if isinstance(state.get("managed_files"), list) else [],
    }
    if _recorded_date(state, "applied_committed_at"):
        cached["applied_committed_at"] = state["applied_committed_at"]
    # A normal current check is deliberately read-only.  Slow HDD/removable
    # installations should not pay a metadata write at every Bootstrap start.
    if any(state.get(key) != value for key, value in cached.items() if key != "checked_at"):
        try:
            _write_json_atomically(state_file, cached)
        except ApplicationUpdateError:
            # A read-only per-user state directory must not prevent the app from launching.
            pass
    return UpdateCheck("current" if current else "available", candidate, detail)


def _safe_relative(name: str) -> PurePosixPath:
    if not isinstance(name, str) or not name or len(name) > 1024 or "\\" in name or name.startswith("/"):
        raise ApplicationUpdateError("The staged source contains an unsafe path.")
    path = PurePosixPath(name)
    if not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise ApplicationUpdateError("The staged source contains an unsafe path.")
    for part in path.parts:
        if ("\x00" in part or any(character in _INVALID_PATH_CHARACTERS for character in part)
                or part.endswith((".", " "))):
            raise ApplicationUpdateError("The staged source contains an unsupported path.")
        # Windows treats these device aliases as special even when an extension
        # is present. Reject them on every host so an archive staged on Linux
        # cannot later become an unsafe or unusable Windows source update.
        if part.split(".", 1)[0].casefold() in _WINDOWS_RESERVED_BASENAMES:
            raise ApplicationUpdateError("The staged source contains an unsupported path.")
    return path


def _preserve_local_path(relative: PurePosixPath) -> bool:
    value = relative.as_posix().casefold()
    top = relative.parts[0].casefold()
    if top in _PROTECTED_TOP_LEVEL or value in _PROTECTED_DYNAMIC_FILES:
        return True
    return any(value == prefix or value.startswith(prefix + "/") for prefix in _PROTECTED_PREFIXES)


def _safe_file_below(root: Path, relative: PurePosixPath) -> Path:
    try:
        info = root.lstat()
    except OSError as exc:
        raise ApplicationUpdateError("The staged source root is unavailable.") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise ApplicationUpdateError("The staged source root is redirected or invalid.")
    current = root
    for index, part in enumerate(relative.parts):
        current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise ApplicationUpdateError("The staged source is incomplete.") from exc
        if stat.S_ISLNK(info.st_mode):
            raise ApplicationUpdateError("The staged source contains a redirected file.")
        if index + 1 == len(relative.parts):
            if not stat.S_ISREG(info.st_mode):
                raise ApplicationUpdateError("The staged source contains a non-regular file.")
        elif not stat.S_ISDIR(info.st_mode):
            raise ApplicationUpdateError("The staged source has an invalid directory layout.")
    return current


def _safe_destination(root: Path, relative: PurePosixPath) -> Path:
    current = root
    for part in relative.parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            try:
                current.mkdir()
                info = current.lstat()
            except OSError as exc:
                raise ApplicationUpdateError("The application update directory could not be created.") from exc
        except OSError as exc:
            raise ApplicationUpdateError("The application update destination could not be inspected.") from exc
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise ApplicationUpdateError("The application update destination is redirected or invalid.")
    return current / relative.parts[-1]


def _is_lfs_pointer(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            return stream.read(len(_LFS_PREFIX)) == _LFS_PREFIX
    except OSError as exc:
        raise ApplicationUpdateError("A staged source file could not be inspected.") from exc


def _paths_from_names(source_root: Path, names: Iterable[str]) -> tuple[list[PurePosixPath], int]:
    all_paths: set[str] = set()
    selected: list[PurePosixPath] = []
    seen: set[str] = set()
    preserved = 0
    total = 0
    for name in names:
        relative = _safe_relative(name)
        normalized = relative.as_posix()
        key = normalized.casefold()
        if key in seen:
            raise ApplicationUpdateError("The staged source contains colliding file names.")
        seen.add(key)
        all_paths.add(normalized)
        if _preserve_local_path(relative):
            preserved += 1
            continue
        source = _safe_file_below(source_root, relative)
        if _is_lfs_pointer(source):
            raise ApplicationUpdateError("The staged source has an unresolved Git LFS file.")
        try:
            size = source.stat().st_size
        except OSError as exc:
            raise ApplicationUpdateError("A staged source file could not be inspected.") from exc
        if size < 0 or size > MAX_SOURCE_BYTES:
            raise ApplicationUpdateError("The staged source contains an oversized file.")
        total += size
        if total > MAX_SOURCE_BYTES or len(selected) >= MAX_SOURCE_FILES:
            raise ApplicationUpdateError("The staged source exceeds the safe update limit.")
        selected.append(relative)
    if REQUIRED_SOURCE_FILES - all_paths:
        raise ApplicationUpdateError("The staged source is not a complete MCU Flasher application.")
    return sorted(selected, key=lambda item: item.as_posix()), preserved


def _files_equal(first: Path, second: Path) -> bool:
    try:
        if first.stat().st_size != second.stat().st_size:
            return False
        with first.open("rb") as left, second.open("rb") as right:
            while True:
                left_chunk = left.read(DOWNLOAD_CHUNK_BYTES)
                right_chunk = right.read(DOWNLOAD_CHUNK_BYTES)
                if left_chunk != right_chunk:
                    return False
                if not left_chunk:
                    return True
    except OSError:
        return False


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(DOWNLOAD_CHUNK_BYTES), b""):
                digest.update(block)
    except OSError as exc:
        raise ApplicationUpdateError("An application update file could not be verified.") from exc
    return digest.hexdigest()


def _replace_file(temporary: Path, destination: Path) -> None:
    """Publish one finished file, waiting out a brief Windows sharing violation."""
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temporary, destination)
            return
        except OSError as exc:
            if (getattr(exc, "winerror", None) not in _WINDOWS_SHARING_ERRORS
                    or attempt + 1 == REPLACE_ATTEMPTS):
                raise
            time.sleep(REPLACE_RETRY_SECONDS)


def _copy_file_atomically(source: Path, destination: Path, mode: int | None = None) -> None:
    # A short name: the file's own plus 49 characters passed Windows' 259-character limit in the backup folder.
    temporary = destination.parent / f".{uuid.uuid4().hex[:8]}.tmp"
    try:
        with source.open("rb") as reader, temporary.open("xb") as writer:
            shutil.copyfileobj(reader, writer, length=DOWNLOAD_CHUNK_BYTES)
            writer.flush()
            os.fsync(writer.fileno())
        if mode is not None:
            try:
                os.chmod(temporary, mode)
            except OSError:
                pass
        _replace_file(temporary, destination)
    except OSError as exc:
        raise ApplicationUpdateError(f"An application source file could not be installed: {exc}") from exc
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _backup_file(source: Path, backup_root: Path, relative: PurePosixPath) -> None:
    destination = _safe_destination(backup_root, relative)
    try:
        mode = stat.S_IMODE(source.stat().st_mode)
    except OSError as exc:
        raise ApplicationUpdateError("The existing application file could not be backed up.") from exc
    _copy_file_atomically(source, destination, mode)


def _rollback(install_root: Path, backup_root: Path, operations: list[_Operation]) -> list[str]:
    """Restore changed files and retain concise evidence if recovery is incomplete."""
    failures: list[str] = []
    for operation in reversed(operations):
        try:
            destination = _safe_destination(install_root, operation.relative)
            if operation.prior_exists:
                backup = _safe_file_below(backup_root, operation.relative)
                _copy_file_atomically(backup, destination, stat.S_IMODE(backup.stat().st_mode))
            elif destination.exists() or destination.is_symlink():
                info = destination.lstat()
                if stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode):
                    destination.unlink()
        except Exception as exc:
            # Keep rolling back the other files, but never hide a partial
            # recovery from Bootstrap or the person who must repair it.
            failures.append(f"{operation.relative.as_posix()} ({type(exc).__name__})")
    return failures


def _managed_paths(state: dict[str, Any]) -> set[PurePosixPath]:
    paths: set[PurePosixPath] = set()
    value = state.get("managed_files")
    if not isinstance(value, list) or len(value) > MAX_SOURCE_FILES:
        return paths
    for item in value:
        if not isinstance(item, str):
            continue
        try:
            relative = _safe_relative(item)
        except ApplicationUpdateError:
            continue
        if not _preserve_local_path(relative):
            paths.add(relative)
    return paths


def install_staged_source(root: Path | str, source_root: Path | str, source_names: Iterable[str],
                          candidate: SourceCandidate, *, strategy: str,
                          report: Callable[[str], None] | None = None,
                          state_base: Path | str | None = None,
                          cancelled: Callable[[], bool] | None = None,
                          progress: Callable[[TransferProgress], None] | None = None,
                          archive_bytes: int | None = None, only_missing: bool = False) -> InstalledUpdate:
    """Apply a pre-validated staged source tree; public for isolated verification.

    ``only_missing`` adds files that are gone and changes none that exist."""
    reason = None if only_missing else update_skip_reason(root)
    if reason:
        raise ApplicationUpdateError(f"Automatic application update skipped: {reason}.")
    from src.modules.bootstrap_platformio import extended_windows_path
    install_root = _installation_root(root)
    staged_root = Path(extended_windows_path(source_root))
    selected, preserved = _paths_from_names(staged_root, source_names)
    report = report or (lambda _message: None)
    state_file = update_state_path(install_root, state_base=state_base)
    previous_state = _read_json(state_file)
    previous_managed = _managed_paths(previous_state)
    stale = sorted(previous_managed - set(selected), key=lambda item: item.as_posix())
    try:
        stage_parent = state_file.parent / "staging"
        stage_parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(stage_parent).free < MIN_FREE_SPACE_BYTES:
            raise ApplicationUpdateError("There is not enough free disk space to stage the source update.")
        backup_root = Path(extended_windows_path(tempfile.mkdtemp(prefix="backup-", dir=stage_parent)))
    except OSError as exc:
        if isinstance(exc, ApplicationUpdateError):
            raise
        raise ApplicationUpdateError(f"The source update staging folder could not be created: {exc}") from exc

    operations: list[_Operation] = []
    changed = 0
    try:
        if cancelled is not None and cancelled():
            raise ApplicationUpdateError("Application update skipped before installation.")
        report("Verifying and refreshing application source files…")
        # Comparing every file takes a while on Windows, where each read is scanned.
        installing = _counted_progress(progress, "Installing application files")
        installing(0, len(selected), force=True)
        for index, relative in enumerate(selected, 1):
            installing(index, len(selected))
            source = _safe_file_below(staged_root, relative)
            destination = _safe_destination(install_root, relative)
            existed = destination.exists() or destination.is_symlink()
            if existed:
                info = destination.lstat()
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                    raise ApplicationUpdateError("An existing application source file is redirected or invalid.")
                if only_missing or _files_equal(source, destination):
                    continue
                _backup_file(destination, backup_root, relative)
            _copy_file_atomically(source, destination, stat.S_IMODE(source.stat().st_mode))
            operations.append(_Operation(relative, existed))
            changed += 1

        installing(len(selected), len(selected), force=True)
        for relative in stale:
            destination = _safe_destination(install_root, relative)
            if not (destination.exists() or destination.is_symlink()):
                continue
            info = destination.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise ApplicationUpdateError("A stale application source file is redirected or invalid.")
            _backup_file(destination, backup_root, relative)
            destination.unlink()
            operations.append(_Operation(relative, True))
            changed += 1

        for relative in (PurePosixPath(name) for name in REQUIRED_SOURCE_FILES):
            source = _safe_file_below(staged_root, relative)
            destination = _safe_file_below(install_root, relative)
            if _digest(source) != _digest(destination):
                raise ApplicationUpdateError("A critical application source file did not verify after installation.")

        # The record lives in the copy, so it stays true if the folder moves to another
        # path or computer, where the per-user state below does not follow.
        record = PurePosixPath(BUNDLED_REVISION_FILE)
        destination = _safe_destination(install_root, record)
        existed = destination.exists() or destination.is_symlink()
        if existed:
            _backup_file(destination, backup_root, record)
        written = {"repository": candidate.repository, "commit": candidate.commit}
        if candidate.committed_at:
            # Lets a later check judge this copy by date if GitHub ever loses the commit.
            written["committed_at"] = candidate.committed_at
        _write_json_atomically(destination, written)
        operations.append(_Operation(record, existed))

        next_state = {
            "schema": STATE_SCHEMA,
            "repository": candidate.repository,
            "branch": candidate.branch,
            "latest_commit": candidate.commit,
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "applied_commit": candidate.commit,
            "applied_committed_at": candidate.committed_at,
            "applied_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "strategy": strategy,
            "managed_files": [relative.as_posix() for relative in selected],
        }
        recorded_size = archive_bytes or previous_state.get("archive_bytes")
        if isinstance(recorded_size, int) and 0 < recorded_size <= MAX_ARCHIVE_BYTES:
            # The next archive download measures its progress against this size.
            next_state["archive_bytes"] = recorded_size
        _write_json_atomically(state_file, next_state)
        report("GitHub source update verified. Restarting MCU Flasher…")
        return InstalledUpdate(candidate, changed, preserved, strategy)
    except BaseException as failure:
        rollback_failures = _rollback(install_root, backup_root, operations)
        if rollback_failures and isinstance(failure, Exception):
            detail = ", ".join(rollback_failures[:5])
            if len(rollback_failures) > 5:
                detail += ", …"
            raise ApplicationUpdateError(
                f"{failure} Automatic recovery was incomplete ({detail}); manual recovery may be needed."
            ) from failure
        raise
    finally:
        try:
            shutil.rmtree(backup_root)
        except OSError:
            pass


def _git_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_SHALLOW_FILE"):
        environment.pop(key, None)
    environment.update({
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ALLOW_PROTOCOL": "https",
        # The updater preserves existing installer payloads. Avoid hydrating
        # their Git LFS binaries only to skip them during the source refresh.
        "GIT_LFS_SKIP_SMUDGE": "1",
        "LC_ALL": "C",
    })
    if sys.platform == "win32":
        from src.modules.windows_tool_paths import git_child_config
        git_child_config(environment, ("core.longpaths", "true"))
    return environment


def _git_executable() -> str:
    git = shutil.which("git")
    if not git and sys.platform == "win32":
        from src.modules.micropython_tools import _git_path, tool_store
        git = _git_path(tool_store())
    if not git:
        raise _GitUnavailable("Git is not available for the preferred source clone.")
    return git


# Windows has no Git of its own. The first update fetches the same checksum-pinned
# MinGit that MicroPython setup uses, into the same private tool store, so this and
# every later update clone and then download only the files that changed. It gets
# this long; a slow link resumes the rest on the next update and uses the archive now.
WINDOWS_GIT_TIMEOUT_SECONDS = 10 * 60


class _GitProgress:
    """MicroPython's download progress (``fraction``) shown on the update's bar."""

    def __init__(self, progress: Callable[[TransferProgress], None] | None, total: int) -> None:
        self._progress, self._total, self._started, self._sent = progress, total, time.monotonic(), -1.0

    def fraction(self, value: float) -> None:
        if self._progress is None:
            return
        now = time.monotonic()
        if value < 1.0 and now - self._sent < PROGRESS_INTERVAL_SECONDS:
            return
        self._sent = now
        done = max(0.0, min(1.0, float(value)))
        megabytes = self._total / 1024 ** 2
        try:
            self._progress(TransferProgress("Downloading Git for Windows", done * 100.0,
                                            f"{done * megabytes:.0f} of {megabytes:.0f} MB",
                                            now - self._started))
        except Exception:
            pass  # A display failure must not stop or fail the update itself.


def git_ready() -> bool:
    """Whether an update can check and clone through Git here: Git on PATH, or Windows' private MinGit."""
    if shutil.which("git"):
        return True
    if sys.platform != "win32":
        return False
    try:
        from src.modules.micropython_tools import _git_path, tool_store
        return bool(_git_path(tool_store()))
    except Exception:
        return False


def git_check_timeout() -> float:
    """The Git source check's budget when the GitHub API does not answer: none without Git."""
    return GIT_FALLBACK_TIMEOUT_SECONDS if git_ready() else 0


def _provide_windows_git(report: Callable[[str], None],
                         progress: Callable[[TransferProgress], None] | None = None,
                         cancelled: Callable[[], bool] | None = None) -> bool:
    """Make sure a Windows update can clone. True when Git is ready.

    Any failure (no network, ESP-IDF setup holding the tool store, a redirected
    folder) is reported and leaves the source archive for this update."""
    if sys.platform != "win32" or shutil.which("git"):
        return True
    try:
        from src.modules import micropython_tools as tools

        root = tools.tool_store()
        if tools._git_path(root):
            return True
        entry = tools._MINGIT.get({"x86_64": "amd64", "aarch64": "arm64", "i386": "x86"}.get(
            platform.machine().lower(), platform.machine().lower()))
        size = entry[1] if entry else 40 * 1024 ** 2
        report(f"Downloading Git for Windows ({size / 1024 ** 2:.0f} MB, once) so updates download "
               "only what changed…")
        deadline = time.monotonic() + WINDOWS_GIT_TIMEOUT_SECONDS

        def stop() -> bool:
            return bool(cancelled is not None and cancelled()) or time.monotonic() > deadline

        with tools._idf_lock(root):
            if tools._git_path(root) is None:
                tools._install_mingit(root, report, stop, _GitProgress(progress, size))
        if tools._git_path(root):
            report("Git for Windows is ready.")
            return True
        report("Git for Windows could not be prepared; using GitHub's source archive for this update.")
    except InterruptedError as exc:
        if cancelled is not None and cancelled():
            raise _Cancelled("The GitHub source update was cancelled.") from exc
        report("Git for Windows is still downloading; this update uses GitHub's source archive, "
               "and the next one finishes the download.")
    except Exception as exc:  # The archive below still installs the update.
        report(f"Git for Windows could not be prepared ({exc}); using GitHub's source archive "
               "for this update.")
    return False


def _run_git(arguments: list[str], *, cwd: Path, timeout: float, stdin_data: bytes | None = None) -> bytes:
    git = _git_executable()
    environment = _git_environment()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        completed = subprocess.run(
            [git, *arguments], cwd=str(cwd), env=environment, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=max(1.0, float(timeout)), check=False,
            creationflags=flags,
            **({"input": stdin_data} if stdin_data is not None else {"stdin": subprocess.DEVNULL}),
        )
    except FileNotFoundError as exc:
        raise _GitUnavailable("Git is not available for the preferred source clone.") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ApplicationUpdateError(f"The GitHub source clone could not finish: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip().splitlines()
        suffix = detail[-1][:300] if detail else f"exit code {completed.returncode}"
        raise ApplicationUpdateError(f"The GitHub source clone failed: {suffix}")
    return completed.stdout


def _stop_git(process: subprocess.Popen) -> None:
    """End the clone and the transport helpers it started, then reap it."""
    if process.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            else:
                import signal
                os.killpg(process.pid, signal.SIGTERM)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "nt":
                    process.kill()
                else:
                    import signal
                    os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


class _Cancelled(ApplicationUpdateError):
    """The person stopped the download, or updates are off for this run; never retried."""


class _NetworkFailure(ApplicationUpdateError):
    """GitHub could not be reached. A full clone over the same link would fail too."""


# What git says when the connection, not the repository, is the problem.
_NETWORK_FAILURES = (
    "could not resolve host", "failed to connect", "couldn't connect", "connection timed out",
    "connection reset", "connection refused", "operation timed out", "network is unreachable",
    "rpc failed", "early eof", "unexpected disconnect", "the remote end hung up", "http/2 stream",
    # Whole phrases: a bare "ssl" also matches folder names such as /home/russlee.
    "ssl certificate", "ssl connect", "ssl_read", "ssl_write", "openssl", "gnutls", "schannel",
    "tls connection",
)
NETWORK_RETRY_DELAY_SECONDS = 2.0


def _git_with_progress(arguments: list[str], *, cwd: Path, deadline: float,
                       progress: Callable[[TransferProgress], None] | None,
                       cancelled: Callable[[], bool] | None, started: float | None = None,
                       span: tuple[float, float] = (0.0, 100.0), phase: str = "Connecting to GitHub",
                       stdin_data: bytes | None = None, operation: str = "clone",
                       final: str | None = "Source downloaded") -> None:
    """Run one git network or checkout command and pass on what it says while it works.

    Git writes its progress to stderr, separated by carriage returns. It is read on
    a thread so the deadline, cancellation and a steady elapsed-time heartbeat keep
    working while GitHub is silent. ``span`` places this command's share on one bar
    shared by every step of an update, so the bar never runs back towards zero.
    """
    import queue
    import threading

    git = _git_executable()
    started = time.monotonic() if started is None else started
    low, high = span
    options: dict[str, Any] = {}
    if os.name == "nt":
        options["creationflags"] = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    else:
        options["start_new_session"] = True
    if time.monotonic() >= deadline:
        raise ApplicationUpdateError(f"The GitHub source {operation} ran out of time.")
    try:
        process = subprocess.Popen(
            [git, *arguments], cwd=str(cwd), env=_git_environment(),
            stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **options,
        )
    except FileNotFoundError as exc:
        raise _GitUnavailable("Git is not available for the preferred source clone.") from exc
    except OSError as exc:
        raise ApplicationUpdateError(f"The GitHub source {operation} could not start: {exc}") from exc

    chunks: "queue.Queue[bytes | None]" = queue.Queue()

    def read_stderr() -> None:
        try:
            while True:
                chunk = process.stderr.read1(4096) if hasattr(process.stderr, "read1") else process.stderr.read(4096)
                if not chunk:
                    break
                chunks.put(chunk)
        except (OSError, ValueError):
            pass
        finally:
            chunks.put(None)

    def write_stdin() -> None:
        # A long object list must not wait on a full pipe while stderr is being read.
        try:
            process.stdin.write(stdin_data)
        except (OSError, ValueError):
            pass
        finally:
            try:
                process.stdin.close()
            except (OSError, ValueError):
                pass

    reader = threading.Thread(target=read_stderr, name="MCUSourceUpdateProgress", daemon=True)
    reader.start()
    writer = None
    if stdin_data is not None:
        writer = threading.Thread(target=write_stdin, name="MCUSourceUpdateInput", daemon=True)
        writer.start()
    pending = ""
    messages: list[str] = []
    detail = ""
    initial = phase
    # A later step starts where the earlier ones left the bar.
    percent: float | None = low if low > 0 else None
    last_sent = 0.0
    sent_state: tuple[str, int | None, str] | None = None

    def send(force: bool = False) -> None:
        nonlocal last_sent, sent_state
        if progress is None:
            return
        now = time.monotonic()
        state = (phase, None if percent is None else int(percent), detail)
        due = now - last_sent >= (PROGRESS_INTERVAL_SECONDS if state != sent_state else PROGRESS_HEARTBEAT_SECONDS)
        if not (force or due):
            return
        last_sent, sent_state = now, state
        try:
            progress(TransferProgress(phase, percent, detail, now - started))
        except Exception:
            pass  # A display failure must not stop or fail the download itself.

    def consume(text: str) -> None:
        nonlocal phase, percent, detail
        parsed = parse_git_progress(text)
        if parsed is None:
            if text.strip():
                messages.append(text.strip()[:300])
                del messages[:-20]
            return
        new_phase, new_percent, new_detail = parsed
        if new_percent is None and percent is not None:
            return  # A late remote line must not empty a bar that has started filling.
        if new_phase == "Downloading" and initial != "Connecting to GitHub":
            new_phase = initial  # "Downloading 33 changed files" says more than git's own name.
        phase, detail = new_phase, new_detail
        if new_percent is not None:
            new_percent = low + (high - low) * new_percent / 100.0
        percent = new_percent if new_percent is None or percent is None else max(percent, new_percent)

    send(force=True)
    finished = False
    try:
        while not finished:
            if cancelled is not None and cancelled():
                raise _Cancelled(f"The GitHub source {operation} was cancelled.")
            if time.monotonic() >= deadline:
                raise ApplicationUpdateError(
                    f"The GitHub source {operation} did not finish within {CLONE_TIMEOUT_SECONDS // 60} minutes.")
            try:
                chunk = chunks.get(timeout=0.2)
            except queue.Empty:
                send()
                continue
            if chunk is None:
                finished = True
            else:
                pending += chunk.decode("utf-8", errors="replace")
            *complete, pending = re.split(r"[\r\n]", pending)
            if finished:
                complete.append(pending)
                pending = ""
            for text in complete:
                consume(text)
            send()
        remaining = max(1.0, deadline - time.monotonic())
        try:
            returncode = process.wait(timeout=remaining)
        except subprocess.TimeoutExpired as exc:
            raise ApplicationUpdateError(f"The GitHub source {operation} could not finish in time.") from exc
    except BaseException:
        _stop_git(process)
        raise
    finally:
        reader.join(timeout=2)
        if writer is not None:
            writer.join(timeout=2)
        try:
            process.stderr.close()
        except OSError:
            pass
    if returncode != 0:
        suffix = messages[-1] if messages else f"exit code {returncode}"
        failure = (_NetworkFailure if any(marker in message.casefold() for message in messages
                                          for marker in _NETWORK_FAILURES) else ApplicationUpdateError)
        raise failure(f"The GitHub source {operation} failed: {suffix}")
    if final:
        phase, percent, detail = final, high, ""
        send(force=True)


def _clone_with_progress(arguments: list[str], *, cwd: Path, timeout: float,
                         progress: Callable[[TransferProgress], None] | None,
                         cancelled: Callable[[], bool] | None) -> None:
    """One complete ``git clone --progress`` on its own bar."""
    _git_with_progress(arguments, cwd=cwd, deadline=time.monotonic() + max(1.0, float(timeout)),
                       progress=progress, cancelled=cancelled)


def _canonical_remote(value: str) -> str:
    return value.strip().removesuffix("/").casefold()


def _remove_tree(path: Path) -> None:
    """Remove a staging or cache folder, including Git's read-only pack files on Windows."""
    def make_writable(function, name, _error):
        try:
            os.chmod(name, stat.S_IWRITE | stat.S_IREAD)
            function(name)
        except OSError:
            pass

    if not os.path.lexists(path):
        return
    if path.is_symlink() or not path.is_dir():
        try:
            path.unlink()
        except OSError:
            pass
        return
    try:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=make_writable)
        else:
            shutil.rmtree(path, onerror=make_writable)
    except OSError:
        pass


def _tree_bytes(path: Path) -> int:
    total = 0
    for folder, _directories, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def _verified_checkout(checkout: Path, candidate: SourceCandidate, cwd: Path) -> list[str]:
    """Origin, exact commit and the tracked file list of a finished checkout."""
    origin = _run_git(["-C", str(checkout), "remote", "get-url", "origin"], cwd=cwd, timeout=30).decode("utf-8", errors="strict")
    if _canonical_remote(origin) != _canonical_remote(REPOSITORY_URL):
        raise ApplicationUpdateError("The cloned GitHub source does not have the expected origin.")
    revision = _run_git(["-C", str(checkout), "rev-parse", "HEAD"], cwd=cwd, timeout=30).decode("ascii", errors="strict").strip().casefold()
    if revision != candidate.commit:
        raise ApplicationUpdateError("The cloned GitHub source does not match the verified commit.")
    raw_paths = _run_git(["-C", str(checkout), "ls-files", "-z"], cwd=cwd, timeout=60)
    try:
        return [part.decode("utf-8", errors="strict") for part in raw_paths.split(b"\0") if part]
    except UnicodeError as exc:
        raise ApplicationUpdateError("The cloned GitHub source has an invalid file name.") from exc


def _claim_source_cache(cache: Path, checkout: Path) -> bool:
    """Take the kept checkout for this update; a second launcher simply clones afresh."""
    try:
        if cache.is_symlink() or not (cache / ".git").is_dir():
            _remove_tree(cache)
            return False
        if _tree_bytes(cache / ".git") > MAX_SOURCE_CACHE_BYTES:
            _remove_tree(cache)
            return False
        os.rename(cache, checkout)
        return True
    except OSError:
        return False


def _keep_source_cache(checkout: Path, cache: Path) -> None:
    """Keep a verified checkout so the next update downloads only what changed."""
    try:
        if checkout.is_dir() and not os.path.lexists(cache):
            os.rename(checkout, cache)
    except OSError:
        pass  # Only the next update's speed depends on this.


def _return_source_cache(checkout: Path, cache: Path, reused: bool) -> None:
    """Put a kept checkout back after an interrupted update; its objects are intact.

    Git writes fetched packs atomically, and every use writes the files again, so
    a download cut off half way leaves nothing that the next update could trust.
    A first download that never finished is simply discarded.
    """
    if reused:
        _keep_source_cache(checkout, cache)
    else:
        _remove_tree(checkout)


MAX_SEED_FILE_BYTES = 64 * 1024 * 1024


def _missing_objects(in_checkout: list[str], commit: str, stage: Path) -> list[str]:
    listed = _run_git([*in_checkout, "rev-list", "--objects", "--missing=print", "--no-object-names",
                       commit], cwd=stage, timeout=120)
    missing = sorted({line[1:].strip() for line in listed.decode("ascii", errors="strict").splitlines()
                      if line.startswith("?")})
    if any(not _COMMIT.fullmatch(identifier) for identifier in missing):
        raise ApplicationUpdateError("Git listed an invalid object identifier.")
    return missing


def _tree_files(in_checkout: list[str], commit: str, stage: Path) -> list[tuple[str, str]]:
    """Every regular file of a commit as (object id, path), read from its trees only."""
    listing = _run_git([*in_checkout, "ls-tree", "-r", "-z", "--full-tree", commit], cwd=stage, timeout=120)
    files: list[tuple[str, str]] = []
    for record in listing.split(b"\0"):
        meta, _, raw_name = record.partition(b"\t")
        fields = meta.split(b" ")
        if len(fields) != 3 or fields[1] != b"blob":
            continue
        identifier = fields[2].decode("ascii", errors="strict")
        if not _COMMIT.fullmatch(identifier):
            raise ApplicationUpdateError("Git listed an invalid object identifier.")
        try:
            name = raw_name.decode("utf-8", errors="strict")
        except UnicodeError as exc:
            raise ApplicationUpdateError("The GitHub source has an invalid file name.") from exc
        files.append((identifier, name if fields[0] in (b"100644", b"100755") else ""))
    return files


def _never_installed(name: str) -> bool:
    """Paths an update always leaves alone (installers, catalogs, local settings)."""
    try:
        return _preserve_local_path(_safe_relative(name))
    except ApplicationUpdateError:
        return False  # Refused, with its reason, when the staged source is installed.


def _sparse_pattern(name: str) -> str:
    escaped = "".join("\\" + character if character in "\\*?[" else character for character in name)
    return f"!/{escaped}\n"


def _seed_installed_contents(in_checkout: list[str], files: list[tuple[str, str]], installed: Path,
                             missing: list[str], stage: Path,
                             cancelled: Callable[[], bool] | None = None) -> int:
    """Copy into a new checkout every file the installation already holds unchanged.

    Without a kept checkout (the first update, or one installed by an older updater)
    Git would otherwise download every file again, about 16 MB, although nearly all
    of them are already on disk. A file counts only when its bytes hash to the exact
    object the verified commit names, so nothing local can change what is installed;
    anything else is simply downloaded. Returns how many files were reused.
    """
    wanted = set(missing)
    matched: list[str] = []
    total = 0
    for identifier, name in files:
        if not wanted:
            break
        if cancelled is not None and cancelled():
            raise _Cancelled("The GitHub source update was cancelled.")
        if identifier not in wanted or not name or "\n" in name or "\r" in name:
            continue  # --stdin-paths reads one name per line.
        try:
            path = _safe_file_below(installed, _safe_relative(name))
            size = path.stat().st_size
            if size > MAX_SEED_FILE_BYTES or total + size > MAX_SOURCE_BYTES:
                continue
            digest = hashlib.new("sha1" if len(identifier) == 40 else "sha256")
            digest.update(b"blob %d\0" % size)
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
        except (ApplicationUpdateError, OSError):
            continue
        if digest.hexdigest() == identifier:
            matched.append(str(path))
            total += size
            wanted.discard(identifier)
    if not matched:
        return 0
    # Git hashes each file again as it stores it: a file that changed in between
    # becomes an unrelated object, and the commit's own still counts as missing.
    _run_git([*in_checkout, "hash-object", "-w", "--no-filters", "--stdin-paths"], cwd=stage,
             timeout=300, stdin_data="".join(f"{name}\n" for name in matched).encode("utf-8"))
    return len(matched)


def _cached_git_source(stage: Path, checkout: Path, hooks: Path, candidate: SourceCandidate, *,
                       reused: bool, deadline: float, started: float,
                       progress: Callable[[TransferProgress], None] | None,
                       cancelled: Callable[[], bool] | None,
                       installed: Path | None = None,
                       report: Callable[[str], None] | None = None) -> list[str]:
    """Bring a blobless checkout to the verified commit, downloading only missing files.

    The checkout keeps every file's contents from earlier updates. A shallow fetch of
    the new commit brings its folder listings (kilobytes), ``rev-list --missing``
    names the file contents this copy lacks, and one fetch downloads just those.
    Without a kept checkout, files the installation already holds unchanged are
    reused from disk (``installed``), so even the first update downloads only what
    changed. Every step is a visible git progress record.
    """
    hook = ["-c", f"core.hooksPath={hooks}"]
    in_checkout = ["-C", str(checkout), *hook]
    common = dict(cwd=stage, deadline=deadline, progress=progress, cancelled=cancelled, started=started)
    if reused:
        origin = _run_git(["-C", str(checkout), "remote", "get-url", "origin"], cwd=stage, timeout=30)
        promisor = _run_git(["-C", str(checkout), "config", "--get", "remote.origin.promisor"], cwd=stage, timeout=30)
        if (_canonical_remote(origin.decode("utf-8", errors="replace")) != _canonical_remote(REPOSITORY_URL)
                or promisor.strip() != b"true"):
            raise ApplicationUpdateError("The kept source checkout is not a GitHub source checkout.")
    else:
        _git_with_progress([
            *hook, "clone", "--progress", "--filter=blob:none", "--depth", "1", "--no-tags",
            "--single-branch", "--no-checkout", "--branch", candidate.branch, REPOSITORY_URL, str(checkout),
        ], span=(0.0, 3.0), final=None, operation="clone", **common)
    # The exact verified commit, never whatever the branch has moved on to since.
    _git_with_progress([
        *in_checkout, "fetch", "--progress", "--filter=blob:none", "--depth", "1", "--no-tags",
        "origin", candidate.commit,
    ], span=(3.0, 6.0), phase="Reading the new revision", final=None, operation="update", **common)
    files = _tree_files(in_checkout, candidate.commit, stage)
    # Installers, catalogs and local settings are never installed by an update, so
    # their contents (about 9 MB, mostly Windows driver installers) are neither
    # downloaded nor written: a sparse checkout leaves them out.
    kept = [name for _identifier, name in files if name and _never_installed(name)]
    needed = {identifier for identifier, name in files if not (name and _never_installed(name))}
    sparse = checkout / ".git" / "info" / "sparse-checkout"
    sparse.parent.mkdir(parents=True, exist_ok=True)
    sparse.write_text("/*\n" + "".join(_sparse_pattern(name) for name in kept), encoding="utf-8")
    _run_git([*in_checkout, "config", "core.sparseCheckout", "true" if kept else "false"], cwd=stage, timeout=30)
    _run_git([*in_checkout, "config", "core.sparseCheckoutCone", "false"], cwd=stage, timeout=30)
    missing = [identifier for identifier in _missing_objects(in_checkout, candidate.commit, stage)
               if identifier in needed]
    seeded = 0
    if missing and installed is not None:
        try:
            seeded = _seed_installed_contents(in_checkout, files, installed, missing, stage, cancelled)
        except _Cancelled:
            raise
        except ApplicationUpdateError:
            seeded = 0  # Only the download size depends on this.
        if seeded:
            missing = [identifier for identifier in _missing_objects(in_checkout, candidate.commit, stage)
                       if identifier in needed]
            if report is not None:
                report(f"Reusing {seeded} unchanged file{'' if seeded == 1 else 's'} already installed.")
    if missing:
        _git_with_progress([
            *in_checkout, "-c", "fetch.negotiationAlgorithm=noop", "fetch", "--progress", "--no-tags",
            "--no-write-fetch-head", "--recurse-submodules=no", "--filter=blob:none", "--stdin", "origin",
        ], span=(6.0, 92.0), phase=f"Downloading {len(missing)}{' changed' if reused or seeded else ''} file{'' if len(missing) == 1 else 's'}", final=None,
            operation="update", stdin_data="".join(f"{identifier}\n" for identifier in missing).encode("ascii"),
            **common)
    # Every file is written again from Git's own objects, so nothing left in a kept
    # checkout can survive into the installation unnoticed.
    for entry in checkout.iterdir():
        if entry.name != ".git":
            _remove_tree(entry)
    _git_with_progress([*in_checkout, "checkout", "--progress", "--force", "--detach", candidate.commit],
                       span=(92.0, 100.0), phase="Writing files", final="Source downloaded",
                       operation="update", **common)
    _run_git([*in_checkout, "clean", "-ffdxq"], cwd=stage, timeout=120)
    return _verified_checkout(checkout, candidate, stage)


def _prepare_git_source(stage: Path, candidate: SourceCandidate,
                        report: Callable[[str], None],
                        progress: Callable[[TransferProgress], None] | None = None,
                        cancelled: Callable[[], bool] | None = None,
                        cache: Path | None = None,
                        installed: Path | None = None) -> tuple[Path, list[str]]:
    hooks = stage / "empty-hooks"
    hooks.mkdir()
    started = time.monotonic()
    deadline = started + CLONE_TIMEOUT_SECONDS
    if cache is not None:
        checkout = stage / "repository"
        reused = _claim_source_cache(cache, checkout)
        report("Downloading only what changed in the verified GitHub source revision…" if reused else
               "Reading the verified GitHub source revision…" if installed is not None else
               "Downloading the verified GitHub source revision (about 16 MB, once)…")
        attempt = 0
        while True:
            attempt += 1
            try:
                return checkout, _cached_git_source(stage, checkout, hooks, candidate, reused=reused,
                                                    deadline=deadline, started=started,
                                                    progress=progress, cancelled=cancelled,
                                                    installed=installed, report=report)
            except (_GitUnavailable, _Cancelled):
                _return_source_cache(checkout, cache, reused)
                raise
            except _NetworkFailure:
                # A dropped connection is not a reason to download everything again over
                # the same link: try the small download once more, then leave the update
                # for the next launch and keep what was already downloaded.
                # A first download whose clone finished goes on from what it has.
                reused = (checkout / ".git").is_dir()
                if attempt >= 2 or time.monotonic() + NETWORK_RETRY_DELAY_SECONDS >= deadline:
                    _return_source_cache(checkout, cache, reused)
                    raise
                report("GitHub could not be reached; trying again…")
                if not reused:
                    _remove_tree(checkout)
                pause = time.monotonic() + NETWORK_RETRY_DELAY_SECONDS
                while time.monotonic() < pause:
                    if cancelled is not None and cancelled():
                        _return_source_cache(checkout, cache, reused)
                        raise _Cancelled("The GitHub source update was cancelled.")
                    time.sleep(0.1)
            except ApplicationUpdateError as exc:
                if cancelled is not None and cancelled():
                    _return_source_cache(checkout, cache, reused)
                    raise _Cancelled("The GitHub source update was cancelled.") from exc
                if time.monotonic() >= deadline:
                    raise
                # A server without partial clone, an old Git or a damaged kept checkout:
                # the plain shallow clone below is the long-proven path.
                report(f"Incremental source download unavailable ({exc}); cloning the full revision…")
                _remove_tree(checkout)
                break
    report("Cloning the verified GitHub source revision (about 16 MB)…")
    checkout = stage / "repository-full"
    _git_with_progress([
        "-c", f"core.hooksPath={hooks}", "clone", "--progress", "--depth", "1", "--no-tags",
        "--single-branch", "--branch", candidate.branch, REPOSITORY_URL, str(checkout),
    ], cwd=stage, deadline=deadline, progress=progress, cancelled=cancelled, started=started)
    return checkout, _verified_checkout(checkout, candidate, stage)


def _download_source_archive(candidate: SourceCandidate, archive: Path, *, report: Callable[[str], None],
                             opener: Callable[..., Any] = urlopen,
                             progress: Callable[[TransferProgress], None] | None = None,
                             cancelled: Callable[[], bool] | None = None,
                             expected_bytes: int | None = None) -> int:
    """Download the archive and return its size in bytes."""
    report("Git is unavailable; downloading the same verified GitHub source revision…")
    operation = "GitHub source download"
    deadline = _network_deadline(ARCHIVE_TIMEOUT_SECONDS, operation)
    started = time.monotonic()
    last_sent = 0.0

    def send(total: int | None, force: bool = False) -> None:
        nonlocal last_sent
        now = time.monotonic()
        if progress is None or not (force or now - last_sent >= PROGRESS_INTERVAL_SECONDS):
            return
        last_sent = now
        megabytes = received / (1024 * 1024)
        rate = megabytes / max(0.001, now - started)
        if total:
            percent = min(100.0, received * 100.0 / total)
            amount = f"{megabytes:.2f} of {total / (1024 * 1024):.2f} MiB"
        else:
            # codeload streams without a length: measure against the expected size.
            percent = estimated_percent(received, expected_bytes)
            amount = f"{megabytes:.2f} MiB"
            if expected_bytes and received < expected_bytes:
                amount = f"{megabytes:.2f} of about {expected_bytes / (1024 * 1024):.0f} MiB"
        if force and received and total is None and expected_bytes:
            percent = 100.0  # The stream has ended: whatever arrived is the whole archive.
        try:
            progress(TransferProgress("Downloading the source archive", percent,
                                      f"{amount} | {rate:.2f} MiB/s", now - started))
        except Exception:
            pass
    request = Request(
        SOURCE_ARCHIVE_URL.format(commit=candidate.commit),
        headers={"Accept": "application/zip", "User-Agent": "MCU-Flasher-Bootstrap"},
    )
    received = 0
    try:
        with opener(request, timeout=_remaining_network_timeout(deadline, operation, ARCHIVE_IO_SLICE_SECONDS)) as response:
            _ensure_network_time(deadline, operation)
            status = int(getattr(response, "status", None) or response.getcode())
            if status != 200 or not _archive_response_is_allowed(response.geturl()):
                raise ApplicationUpdateError("GitHub source download was redirected to an untrusted location.")
            length = response.headers.get("Content-Length") if getattr(response, "headers", None) else None
            if length and (not str(length).isdigit() or int(length) > MAX_ARCHIVE_BYTES):
                raise ApplicationUpdateError("The GitHub source archive is too large.")
            total = int(length) if length else None
            send(total, force=True)
            with archive.open("xb") as stream:
                while True:
                    if cancelled is not None and cancelled():
                        raise ApplicationUpdateError("The GitHub source download was cancelled.")
                    _ensure_network_time(deadline, operation)
                    chunk = response.read(DOWNLOAD_CHUNK_BYTES)
                    _ensure_network_time(deadline, operation)
                    if not chunk:
                        break
                    if not isinstance(chunk, bytes):
                        raise ApplicationUpdateError("GitHub source download returned an invalid response.")
                    received += len(chunk)
                    if received > MAX_ARCHIVE_BYTES:
                        raise ApplicationUpdateError("The GitHub source archive is too large.")
                    stream.write(chunk)
                    send(total)
            send(total, force=True)
            return received
    except HTTPError as exc:
        raise ApplicationUpdateError(f"GitHub could not download the source update ({exc.code}).") from exc
    except (URLError, OSError, TimeoutError) as exc:
        raise ApplicationUpdateError(f"GitHub source download failed: {exc}") from exc
    if not received:
        raise ApplicationUpdateError("GitHub returned an empty source archive.")


def _extract_source_archive(archive: Path, destination: Path, *,
                            progress: Callable[[TransferProgress], None] | None = None,
                            ) -> tuple[Path, list[str]]:
    """Extract one GitHub checkout wrapper, rejecting links and path escapes."""
    from src.modules.bootstrap_platformio import extended_windows_path
    try:
        with zipfile.ZipFile(archive) as bundle:
            infos = bundle.infolist()
            if len(infos) > MAX_ARCHIVE_FILES:
                raise ApplicationUpdateError("The GitHub source archive contains too many files.")
            wrapper: str | None = None
            files: list[tuple[PurePosixPath, zipfile.ZipInfo]] = []
            seen: set[str] = set()
            total = 0
            for info in infos:
                name = info.filename.rstrip("/") if info.is_dir() else info.filename
                if not name:
                    continue
                full = _safe_relative(name)
                # GitHub lists the wrapper folder itself first; only a file there is invalid.
                if len(full.parts) < 2 and not info.is_dir():
                    raise ApplicationUpdateError("The GitHub source archive has an invalid layout.")
                if wrapper is None:
                    wrapper = full.parts[0]
                elif full.parts[0] != wrapper:
                    raise ApplicationUpdateError("The GitHub source archive has multiple roots.")
                if info.is_dir():
                    continue
                mode = info.external_attr >> 16
                if stat.S_IFMT(mode) not in {0, stat.S_IFREG}:
                    raise ApplicationUpdateError("The GitHub source archive contains a non-regular file.")
                relative = PurePosixPath(*full.parts[1:])
                key = relative.as_posix().casefold()
                if key in seen:
                    raise ApplicationUpdateError("The GitHub source archive contains colliding file names.")
                seen.add(key)
                if info.file_size < 0 or info.file_size > MAX_ARCHIVE_EXTRACTED_BYTES:
                    raise ApplicationUpdateError("The GitHub source archive contains an oversized file.")
                total += info.file_size
                if total > MAX_ARCHIVE_EXTRACTED_BYTES:
                    raise ApplicationUpdateError("The GitHub source archive expands beyond the safe limit.")
                if info.file_size > 8 * 1024 * 1024 and info.compress_size * 500 < info.file_size:
                    raise ApplicationUpdateError("The GitHub source archive has an unsafe compression ratio.")
                files.append((relative, info))
            if wrapper is None:
                raise ApplicationUpdateError("The GitHub source archive is empty.")
            source_root = Path(extended_windows_path(destination / "source"))
            source_root.mkdir()
            unpacking = _counted_progress(progress, "Unpacking the source archive")
            for index, (relative, info) in enumerate(files, 1):
                unpacking(index, len(files))
                if _preserve_local_path(relative):
                    continue  # Never installed (installers/, say): long or large paths stay out of staging.
                output = _safe_destination(source_root, relative)
                with bundle.open(info, "r") as reader, output.open("xb") as writer:
                    shutil.copyfileobj(reader, writer, length=DOWNLOAD_CHUNK_BYTES)
                mode = info.external_attr >> 16
                if mode:
                    try:
                        os.chmod(output, stat.S_IMODE(mode))
                    except OSError:
                        pass
            unpacking(len(files), len(files), force=True)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ApplicationUpdateError(f"The GitHub source archive could not be extracted safely: {exc}") from exc
    return source_root, [relative.as_posix() for relative, _info in files]


UPDATE_LOCK_FILE = "update.lock"
UPDATE_LOCK_POLL_SECONDS = 0.25


@contextmanager
def _exclusive_update(state_directory: Path, *, report: Callable[[str], None],
                      cancelled: Callable[[], bool] | None, timeout: float):
    """One update of an installation at a time; a second launch waits for the first.

    Two launches a few seconds apart used to download the same 16 MB side by side
    and install it twice. The lock is released by the system if a launcher dies.
    """
    try:
        state_directory.mkdir(parents=True, exist_ok=True)
        stream = (state_directory / UPDATE_LOCK_FILE).open("a+b")
    except OSError as exc:
        raise ApplicationUpdateError(f"The source update lock could not be opened: {exc}") from exc
    with stream:
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        deadline = time.monotonic() + timeout
        announced = False
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise ApplicationUpdateError(f"The source update lock could not be taken: {exc}") from exc
            if not announced:
                report("Another MCU Flasher launch is installing this update; waiting for it…")
                announced = True
            if cancelled is not None and cancelled():
                raise _Cancelled("The GitHub source update was cancelled.")
            if time.monotonic() >= deadline:
                raise ApplicationUpdateError("Another launch is still installing the source update.")
            time.sleep(UPDATE_LOCK_POLL_SECONDS)
        try:
            yield
        finally:
            stream.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass  # Closing the file releases it as well.


def apply_source_update(root: Path | str, candidate: SourceCandidate, *,
                        report: Callable[[str], None] | None = None,
                        state_base: Path | str | None = None,
                        opener: Callable[..., Any] = urlopen,
                        cancelled: Callable[[], bool] | None = None,
                        progress: Callable[[TransferProgress], None] | None = None) -> InstalledUpdate:
    """Stage a clone (or immutable archive fallback), verify it and refresh the app."""
    reason = update_skip_reason(root)
    if reason:
        raise ApplicationUpdateError(f"Automatic application update skipped: {reason}.")
    if cancelled is not None and cancelled():
        raise ApplicationUpdateError("Application update skipped before staging.")
    install_root = _installation_root(root)
    report = report or (lambda _message: None)
    state_file = update_state_path(install_root, state_base=state_base)
    with _exclusive_update(state_file.parent, report=report, cancelled=cancelled,
                           timeout=CLONE_TIMEOUT_SECONDS + ARCHIVE_TIMEOUT_SECONDS):
        if _recorded_commit(install_root) == candidate.commit:
            # The launch this one waited for has just installed the same revision.
            report("This update was installed by another launch.")
            return InstalledUpdate(candidate, 0, 0, "already-installed")
        return _apply_source_update_locked(install_root, candidate, report=report, state_file=state_file,
                                           state_base=state_base, opener=opener, cancelled=cancelled,
                                           progress=progress)


def _apply_source_update_locked(install_root: Path, candidate: SourceCandidate, *,
                                report: Callable[[str], None], state_file: Path,
                                state_base: Path | str | None, opener: Callable[..., Any],
                                cancelled: Callable[[], bool] | None,
                                progress: Callable[[TransferProgress], None] | None,
                                only_missing: bool = False) -> InstalledUpdate:
    try:
        stage_parent = state_file.parent / "staging"
        stage_parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(stage_parent).free < MIN_FREE_SPACE_BYTES:
            raise ApplicationUpdateError("There is not enough free disk space to stage the source update.")
        stage = Path(tempfile.mkdtemp(prefix="source-", dir=stage_parent))
    except OSError as exc:
        if isinstance(exc, ApplicationUpdateError):
            raise
        raise ApplicationUpdateError(f"The source update staging folder could not be created: {exc}") from exc

    cache = state_file.parent / SOURCE_CACHE_DIRECTORY
    verified_checkout: Path | None = None
    began = time.monotonic()
    archive_bytes: int | None = None
    install_share = INSTALL_STAGE_SHARE
    try:
        try:
            if not _provide_windows_git(report, progress, cancelled):
                raise _GitUnavailable("Git for Windows is not ready yet.")
            source_root, names = _prepare_git_source(stage, candidate, report,
                                                     _stage_progress(progress, CLONE_STAGE_SHARE, began),
                                                     cancelled, cache, installed=install_root)
            strategy = "git-clone"
            if source_root.name == "repository":
                verified_checkout = source_root
        except _GitUnavailable:
            report("Git is not installed yet, so this update uses GitHub's source archive. Bootstrap "
                   "installs Git with its other system tools, and later updates download only what changed…"
                   if sys.platform.startswith("linux") and not shutil.which("git") else
                   "Clone unavailable; using GitHub's immutable source archive instead…")
            archive = stage / "source.zip"
            recorded = _read_json(state_file).get("archive_bytes")
            expected = recorded if isinstance(recorded, int) and 0 < recorded <= MAX_ARCHIVE_BYTES \
                else ARCHIVE_SIZE_ESTIMATE_BYTES
            archive_bytes = _download_source_archive(
                candidate, archive, report=report, opener=opener, cancelled=cancelled,
                progress=_stage_progress(progress, ARCHIVE_STAGE_SHARES["download"], began),
                expected_bytes=expected)
            source_root, names = _extract_source_archive(
                archive, stage, progress=_stage_progress(progress, ARCHIVE_STAGE_SHARES["unpack"], began))
            strategy = "github-source-archive"
            install_share = ARCHIVE_INSTALL_STAGE_SHARE
        return install_staged_source(install_root, source_root, names, candidate, strategy=strategy,
                                     report=report, state_base=state_base, cancelled=cancelled,
                                     progress=_stage_progress(progress, install_share, began),
                                     archive_bytes=archive_bytes, only_missing=only_missing)
    finally:
        # A checkout verified at the exact commit is kept even if installing failed
        # (a locked file, say), so the retry needs no second download. Every use
        # writes its files again from Git's objects.
        if verified_checkout is not None:
            _keep_source_cache(verified_checkout, cache)
        _remove_tree(stage)


def missing_programs(root: Path | str) -> list[str]:
    return [name for name, files in PROGRAM_FILES.items() if not all((Path(root) / file).is_file() for file in files)]


def restore_missing_programs(root: Path | str, config: object | None = None, *,
                             state_base: Path | str | None = None, start: Callable[..., Any] = subprocess.Popen) -> str:
    """Begin downloading a program that is gone from this folder; return what to tell the person, if anything.

    A process of its own does it, so the program being started neither waits for it nor ends it."""
    missing = ", ".join(missing_programs(root))
    if not missing or not automatic_updates_enabled(config) or (Path(root) / ".git").exists():
        return ""
    try:
        install_root = _installation_root(root)
        record = update_state_path(install_root, state_base=state_base).with_name("restore.json")
        today, earlier = time.strftime("%Y-%m-%d"), _read_json(record)
        tries = earlier.get("tries", 0) if earlier.get("day") == today else 0
        if tries >= RESTORES_A_DAY:
            # An antivirus that removes a program again would otherwise cost a download at every start.
            return (f"Still missing after {tries} downloads today: {missing}. Check the internet connection, "
                    "and whether an antivirus removes it.")
        _write_json_atomically(record, {"day": today, "tries": tries + 1})
        logs = install_root / "logs"
        logs.mkdir(exist_ok=True)
        apart = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        with (logs / "restore-programs.log").open("w", encoding="utf-8") as log:
            start([sys.executable, "-B", "-X", "utf8", str(install_root / "src/modules/app_update.py")],
                  cwd=install_root, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **apart)
    except (OSError, ApplicationUpdateError) as exc:
        return f"Missing from this folder: {missing}. It could not be downloaded again: {exc}"
    return f"Missing from this folder: {missing}. Downloading again in the background…"


def restore_recorded_source(root: Path | str, *, report: Callable[[str], None] = print,
                            state_base: Path | str | None = None, opener: Callable[..., Any] = urlopen) -> int:
    """Put back the files of this copy's own revision that are gone, and return how many."""
    install_root = _installation_root(root)
    state_file = update_state_path(install_root, state_base=state_base)
    with _exclusive_update(state_file.parent, report=report, cancelled=None,
                           timeout=CLONE_TIMEOUT_SECONDS + ARCHIVE_TIMEOUT_SECONDS):
        if not missing_programs(install_root):
            return 0  # An update came first, and brought everything.
        # A copy that differs from its record (a plain GitHub ZIP) fails the check of its critical files,
        # which undoes this; its next update brings the missing program.
        record = _read_json(install_root / BUNDLED_REVISION_FILE, limit=4096)
        candidate = SourceCandidate(str(record.get("commit")), DEFAULT_BRANCH,
                                    committed_at=_recorded_date(record, "committed_at"))
        return _apply_source_update_locked(
            install_root, candidate, report=report, state_file=state_file, state_base=state_base, opener=opener,
            cancelled=None, progress=None, only_missing=True).changed_files


if __name__ == "__main__":  # Started by restore_missing_programs.
    _root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(_root))
    from src.modules.https_trust import ensure_https_trust
    ensure_https_trust()
    print("Missing:", ", ".join(missing_programs(_root)), flush=True)
    print("Files put back:", restore_recorded_source(_root, report=lambda text: print(text, flush=True)), flush=True)
