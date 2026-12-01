#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MCU Flasher by Naph — Modularized Architecture
"""
from __future__ import annotations

import sys
import os
import errno
import json
import time
import re
import tempfile
import subprocess
import threading
import hashlib
from datetime import datetime
from pathlib import Path


from main.core.constants import (
    is_application_codebase_dir, SCRIPT_DIR,
    PROJECT_BUILD_CACHE_DIR, PROJECT_BUILD_CACHE_MARKER, MAX_BAUD_RATE,
)

_PROJECT_CACHE_MIGRATION_LOCK = threading.RLock()
_MIGRATED_PROJECTS: set[str] = set()

def get_project_build_cache_root(project_dir, create=True) -> Path:
    """Return the one hidden folder owned by MCU Flasher for a sketch.

    User source files stay at the sketch root.  PlatformIO's staged ``src``
    tree, build objects, generated configuration, editor metadata, and AI
    recovery files all live below this directory instead.
    """
    project = Path(project_dir).expanduser().resolve(strict=False)
    root = project / PROJECT_BUILD_CACHE_DIR
    if create:
        root.mkdir(parents=True, exist_ok=True)
        try:
            marker = root / PROJECT_BUILD_CACHE_MARKER
            if not marker.exists():
                marker.write_text(
                    "MCU Flasher by Naph project build cache\n",
                    encoding="utf-8",
                )
        except OSError:
            pass
        hide_generated_directory(root)
    return root


def _looks_like_mcu_generated_staged_src(project: Path, src_dir: Path) -> bool:
    """Recognize the old app-created staged ``src`` directory conservatively."""
    try:
        entries = [entry for entry in src_dir.iterdir() if entry.is_file()]
        if not entries:
            return False
        if any(entry.name.lower().endswith(".ino.cpp") for entry in entries):
            return True
        root_names = {
            entry.name.lower()
            for entry in project.iterdir()
            if entry.is_file()
        }
        return all(entry.name.lower() in root_names for entry in entries)
    except OSError:
        return False


def _migrate_legacy_project_generated_files(project_dir) -> Path:
    """Move known MCU Flasher artifacts from the old sketch root into one cache.

    Migration is deliberately one-way and best-effort.  It never deletes an
    unrecognized user file and leaves a locked legacy entry in place for the
    next run rather than risking data loss.
    """
    project = Path(project_dir).expanduser().resolve(strict=False)
    cache = get_project_build_cache_root(project, create=True)
    norm_key = str(project).lower()
    if norm_key in _MIGRATED_PROJECTS:
        return cache

    with _PROJECT_CACHE_MIGRATION_LOCK:
        if norm_key in _MIGRATED_PROJECTS:
            return cache

        import shutil

        def move_if_possible(source: Path, destination: Path, predicate=True):
            if not predicate or not source.exists():
                return
            try:
                target = destination
                if target.exists():
                    # A previous interrupted migration may have left both
                    # copies. Keep the old generated copy inside the hidden
                    # cache rather than leaving it visible at the project root.
                    legacy_dir = cache / "legacy"
                    legacy_dir.mkdir(parents=True, exist_ok=True)
                    target = legacy_dir / source.name
                    suffix = 2
                    while target.exists():
                        target = legacy_dir / f"{source.name}.{suffix}"
                        suffix += 1
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
            except (OSError, shutil.Error):
                pass

        # These names were exclusively created by earlier MCU Flasher builds.
        for name in (
            ".mcu_gui_cache.json",
            ".mcu_flash_syntax_errors.json",
            ".mcu_gui_compat_cache.json",
            ".mcu_flash_tab_order.json",
            ".ai_edit_signal",
            ".ai_ready_signal",
            "MCU-FLASHER-SRC",
            "MCU_FLASHER_SRC",
            "compiled_builds",
            "build_artifacts",
            ".build_artifacts",
            ".pio_cache",
            ".mcu_ai_edits",
        ):
            move_if_possible(project / name, cache / name)

        old_ini = project / "platformio.ini"
        cache_ini = cache / "platformio.ini"
        try:
            ini_text = old_ini.read_text(encoding="utf-8", errors="replace")
        except OSError:
            ini_text = ""
        generated_ini = (
            "Generated automatically by MCU Flasher by Naph" in ini_text
            or "Generated automatically by MCU Flash GUI" in ini_text
        )
        if generated_ini:
            move_if_possible(old_ini, cache_ini)
        elif old_ini.is_file() and not cache_ini.exists():
            # Preserve a user-authored configuration at the root while giving
            # the app a private working copy that it can safely rewrite.
            try:
                shutil.copy2(old_ini, cache_ini)
            except OSError:
                pass

        old_src = project / "src"
        move_if_possible(
            old_src,
            cache / "src",
            predicate=old_src.is_dir()
            and (
                generated_ini
                or _looks_like_mcu_generated_staged_src(project, old_src)
            ),
        )

        # PlatformIO's old shared object tree is app-created in this workflow.
        # Keep it intact under the cache so incremental objects survive the
        # upgrade; the board migration below can then isolate its env.
        move_if_possible(project / ".pio", cache / ".pio")

        # Legacy helper documents are migrated only when their contents prove
        # MCU Flasher ownership. Keep project-root OpenCode rules at the root;
        # OpenCode discovers AGENTS.md and .opencodeignore there.
        for name in (
            "READ-FIRST.md", ".READ-FIRST.md",
            "SKILL.md", ".SKILL.md", "OPENCODE.md", ".ignore",
        ):
            candidate = project / name
            move_if_possible(
                candidate,
                cache / name,
                predicate=_is_mcu_generated_instruction_file(candidate),
            )

        hide_generated_directory(cache)
        _MIGRATED_PROJECTS.add(norm_key)
    return cache


def is_drive_hdd(path: str | Path | None = None) -> bool:
    """Compatibility hint: known rotational storage, without blocking the UI.

    Shared resource budgeting also accounts for removable/network storage and
    all relevant paths. Unknown devices are not presumed to be HDDs.
    """
    try:
        from main.core.storage_resources import _CACHE, ROTATIONAL
        target = os.path.normcase(os.path.abspath(os.fspath(path or SCRIPT_DIR)))
        return _CACHE.request(target) == ROTATIONAL
    except (OSError, TypeError, ValueError):
        return False
    return False


def _set_windows_file_attributes(path: Path, attributes: int,
                                 attempts: int = 6) -> bool:
    """Apply Windows attributes with a short retry for scanner interference."""
    if sys.platform != "win32":
        return False
    import ctypes
    for attempt in range(max(1, int(attempts))):
        try:
            if ctypes.windll.kernel32.SetFileAttributesW(str(path), attributes):
                return True
        except Exception:
            pass
        if attempt < attempts - 1:
            time.sleep(min(0.25, 0.04 * (attempt + 1)))
    return False

def hide_hidden_attribute(path) -> None:
    """Set the Windows hidden attribute (FILE_ATTRIBUTE_HIDDEN = 0x02) on
    app-generated files/folders so they don't clutter Windows Explorer.

    Hidden and read-only are independent attributes.  App-owned entries stay
    hidden on NTFS, FAT32, and exFAT, while READONLY is always cleared so the
    GUI and ordinary editors can still update them."""
    try:
        p = Path(path)
        if sys.platform != "win32":
            return
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
        if attrs != -1:
            desired = (attrs & ~0x01) | 0x02
            if desired != attrs:
                _set_windows_file_attributes(p, desired)
    except Exception:
        pass

def hide_generated_directory(path) -> None:
    """Hide an app-generated DIRECTORY without making its files unwritable.

    Windows supports FILE_ATTRIBUTE_HIDDEN on NTFS, FAT32, and exFAT.  A hidden
    parent keeps the whole generated tree out of Explorer without spending an
    attribute update on every compiler object inside it.  READONLY is cleared
    independently, so the directory remains editable.

    On non-Windows systems the caller uses a dot-prefixed directory name, which
    is the native hidden-directory convention.
    """
    try:
        p = Path(path)
        if sys.platform != "win32" or not p.is_dir():
            return
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
        if attrs != -1:
            desired = (attrs & ~0x01) | 0x02
            if desired != attrs:
                _set_windows_file_attributes(p, desired)
    except Exception:
        pass


def unhide_hidden_attribute(path) -> None:
    """Remove Windows hidden and system attributes on Windows."""
    try:
        p = Path(path)
        if not p.exists():
            return
        if sys.platform == "win32":
            import ctypes
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
            if attrs != -1 and ((attrs & 0x02) or (attrs & 0x04)):
                _set_windows_file_attributes(p, attrs & ~0x02 & ~0x04)
    except Exception:
        pass


def _hide_junction(path) -> None:
    """Hide only a junction entry; /L prevents applying the flag to its target."""
    if sys.platform != "win32":
        return
    try:
        subprocess.run(
            ["attrib", "/L", "+h", str(path)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception:
        pass

def ensure_file_writable(path) -> None:
    """Clear read-only protection while preserving hidden and system flags."""
    try:
        p = Path(path)
        if sys.platform == "win32":
            import ctypes
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
            if attrs != -1:
                desired = attrs & ~0x01
                if not desired:
                    desired = 0x80
                if desired != attrs:
                    _set_windows_file_attributes(p, desired)
        else:
            import stat
            mode = p.stat().st_mode
            if not mode & stat.S_IWUSR:
                os.chmod(p, stat.S_IMODE(mode) | stat.S_IWUSR)
    except Exception:
        pass


def write_generated_text(path, content: str, *, encoding="utf-8") -> None:
    """Publish app metadata atomically and hidden, including repeated writes.

    Windows rejects truncation of some hidden files. Replacing a prepared
    hidden sibling avoids exposing the target while updating its contents.
    Equal content needs only a bounded sequential read, not a temporary file,
    replacement, or changed timestamp. Never rely on coarse removable-drive
    timestamps to decide whether the content is unchanged.
    """
    target = Path(path)
    try:
        if not target.is_symlink():
            with target.open("r", encoding=encoding, newline="") as stream:
                unchanged = stream.read(len(content) + 1) == content
            if unchanged:
                hide_hidden_attribute(target)
                return
    except (OSError, UnicodeError):
        pass
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".mcu-generated-", suffix=".tmp", dir=target.parent)
    temporary = Path(temporary_name)
    try:
        hide_hidden_attribute(temporary)
        with os.fdopen(descriptor, "w", encoding=encoding, newline="") as stream:
            stream.write(content)
        ensure_file_writable(target)
        retry_transient_file_operation(lambda: os.replace(temporary, target))
        hide_hidden_attribute(target)
    finally:
        temporary.unlink(missing_ok=True)


def is_nonfatal_pio_clean_report(text: str) -> bool:
    """True for PlatformIO's non-fatal fs.rmtree retry reports, e.g.

        [WinError 145] The directory is not empty: '...' \n Please manually remove the file `...'

    These appear when a stale build cache can't be fully deleted (a file is
    locked by another process, e.g. antivirus scanning a removable drive).
    PlatformIO retries once and then CONTINUES the build, so these lines must
    never be rendered as fatal errors by the console classifiers."""
    low = text.lower()
    return (
        ("[winerror" in low and "is not empty" in low)
        or "manually remove the file" in low
    )


_TRANSIENT_FILE_LOCK_WINERRORS = {5, 32, 33, 145}


def is_transient_file_lock_error(error: BaseException) -> bool:
    """Return whether *error* looks like a short-lived Windows file lock.

    Defender, search indexing, and file preview providers can briefly open a
    newly-created compiler object or archive.  These are safe to retry; real
    source/configuration errors are not.
    """
    if sys.platform != "win32":
        return False
    winerror = getattr(error, "winerror", None)
    if winerror in _TRANSIENT_FILE_LOCK_WINERRORS:
        return True
    text = str(error).lower()
    return any(marker in text for marker in (
        "being used by another process",
        "sharing violation",
        "cannot access the file",
        "access is denied",
        "permission denied",
        "directory is not empty",
    ))


def retry_transient_file_operation(operation, attempts: int = 8,
                                   delay: float = 0.08):
    """Run one filesystem operation, retrying only transient lock failures."""
    last_error = None
    for attempt in range(max(1, int(attempts))):
        try:
            return operation()
        except OSError as error:
            last_error = error
            if not is_transient_file_lock_error(error) or attempt >= attempts - 1:
                raise
            time.sleep(min(0.5, delay * (attempt + 1)))
    if last_error is not None:
        raise last_error


# The share cannot stage a sibling or replace a file: no file data is at risk.
_ATOMIC_UNSUPPORTED_ERRNOS = (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EXDEV, errno.EEXIST)
_ATOMIC_UNSUPPORTED_WINERRORS = (1, 17, 50, 87, 183)
_NETWORK_FILESYSTEMS = ("cifs", "smb3", "smbfs", "nfs", "nfs4", "fuse.gvfsd-fuse", "fuse.sshfs", "fuse.rclone")


def is_network_storage(path) -> bool:
    """Network storage on any OS: Windows UNC paths and mapped drives, or a Linux
    SMB/NFS/GVfs/SSHFS mount (Ubuntu, Fedora, Mint) holding *path*."""
    return _on_network_mount(path)


def _on_network_mount(path) -> bool:
    """Windows UNC/mapped drives, or a Linux SMB/NFS/GVfs mount holding *path*."""
    if is_unc_or_network_path(path):
        return True
    if not sys.platform.startswith("linux"):
        return False
    try:
        import posixpath  # Linux mount points use POSIX rules, whichever OS runs a check.
        target = posixpath.abspath(os.fspath(path))
        best, kind = "", ""
        with open("/proc/self/mounts", encoding="utf-8", errors="replace") as mounts:
            for line in mounts:
                fields = line.split()
                if len(fields) < 3:
                    continue
                point = fields[1].replace("\\040", " ")
                if (target == point or target.startswith(point.rstrip("/") + "/")) and len(point) > len(best):
                    best, kind = point, fields[2]
        return kind in _NETWORK_FILESYSTEMS
    except OSError:
        return False


def _atomic_step_unsupported(error, target) -> bool:
    """True when staging or replacing failed because the storage refuses that step.

    Locks, read-only files, full disks and I/O errors stay authoritative. A
    network share that grants writing but not deleting/renaming reports access
    denied on replace; only there may the buffer be written into the file.
    """
    if error.errno in _ATOMIC_UNSUPPORTED_ERRNOS or getattr(error, "winerror", None) in _ATOMIC_UNSUPPORTED_WINERRORS:
        return True
    if sys.platform == "win32":
        return getattr(error, "winerror", None) == 5 and _on_network_mount(target)
    return error.errno in (errno.EPERM, errno.EACCES) and _on_network_mount(target)


def _write_in_place(target, encoded, check) -> None:
    def write():
        check()
        with Path(target).open("r+b") as stream:
            stream.write(encoded)
            stream.truncate()
            stream.flush()
            os.fsync(stream.fileno())
    retry_transient_file_operation(write, attempts=6, delay=0.08)


def project_source_path(path, project_root):
    """Return *path* when it is a file directly inside *project_root*, else None.

    Network shares can resolve differently per call (mapped drive vs UNC on
    Windows, GVfs/CIFS mounts on Linux), so the unresolved and the resolved
    forms are compared separately; either agreeing identifies a root source.
    """
    if not path or not project_root:
        return None
    candidate, root = Path(path), Path(project_root)
    forms = []
    try:
        forms.append((candidate.resolve(), root.resolve()))
    except (OSError, RuntimeError, ValueError):
        pass
    forms.append((candidate.absolute(), root.absolute()))
    for file_form, root_form in forms:
        if os.path.normcase(os.path.normpath(str(file_form.parent))) == \
                os.path.normcase(os.path.normpath(str(root_form))):
            return file_form
    return None


def write_source_text(path, content, *, expected):
    """Save a user buffer atomically; retain disk bytes on locks or conflicts.

    A network share (SMB/NAS on Windows, GVfs or CIFS on Linux) may refuse the
    staged sibling or replacing an existing file. Only then is the buffer
    written into the existing file, after the same conflict check.
    """
    import stat
    target = Path(path)
    encoded = content.encode("utf-8")

    def unchanged_on_disk():
        try:
            current = target.read_bytes()
        except FileNotFoundError:
            current = None
        if current != expected:
            raise RuntimeError("The file changed on disk while saving. Your buffer and the external changes were preserved; compare them before saving again.")

    mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else None
    try:
        descriptor, name = tempfile.mkstemp(prefix=".mcu-save-", suffix=".tmp", dir=target.parent)
    except OSError as error:
        if mode is None or not _atomic_step_unsupported(error, target):
            raise
        _write_in_place(target, encoded, unchanged_on_disk)
        return
    staged = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if mode is not None:
            try:
                staged.chmod(mode | stat.S_IWUSR)
            except OSError as error:
                # GVfs SMB mounts allow writing/replacing files but expose
                # synthetic permissions and reject chmod. Preserve modes where
                # supported; the actual write/replace still decides access.
                if (error.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS)
                        and getattr(error, "winerror", None) != 50):
                    raise

        def publish():
            unchanged_on_disk()
            os.replace(staged, target)
        try:
            retry_transient_file_operation(publish, attempts=6, delay=0.08)
        except OSError as error:
            if mode is None or not _atomic_step_unsupported(error, target):
                raise
            _write_in_place(target, encoded, unchanged_on_disk)
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            pass  # A scanner may hold this attempt's temporary file too.


def is_transient_platformio_lock_report(output_lines) -> bool:
    """Identify a build failure likely caused by a temporary AV/indexer lock."""
    joined = "\n".join(str(line or "") for line in (output_lines or [])).lower()
    if not joined:
        return False

    # A genuine compiler diagnostic must remain authoritative.  Do not retry
    # a code error merely because a later SCons summary mentions a file.
    if re.search(r":\d+(?::\d+)?:\s+(?:fatal\s+error|error)\s*:", joined):
        return False
    if any(marker in joined for marker in (
        "undefined reference to", "multiple definition of", "cannot find -l",
        "unknown board", "missing package", "library dependency finder",
    )):
        return False

    lock_markers = (
        "winerror 5", "winerror 32", "winerror 33", "winerror 145",
        "permissionerror", "sharing violation",
        "being used by another process", "cannot access the file",
        "access is denied", "permission denied", "directory is not empty",
        "manually remove the file",
    )
    if not any(marker in joined for marker in lock_markers):
        return False

    # Restrict the automatic retry to build-system/file-operation context.
    return any(marker in joined for marker in (
        ".pio", "scons", "compiler", "compiling", "archiving",
        "deleting", "removing", "renaming", "build",
    ))


def classify_platformio_failure(output_lines) -> str:
    """Classify a failed PlatformIO run without guessing that every failure
    means the cache is corrupt.

    Normal compiler/linker diagnostics are expected incremental-build state:
    SCons keeps all successful objects and recompiles only the failed/changed
    units after the source is fixed.  Only explicit signature-database or
    build-directory corruption is classified as ``cache`` and eligible for a
    selected-board-only repair.
    """
    lines = [str(line or "") for line in (output_lines or [])]
    joined = "\n".join(lines).lower()

    cache_markers = (
        "database disk image is malformed",
        "pickle data was truncated",
        "corrupt sconsign",
        "invalid sconsign",
        "sconsign file is corrupt",
        "cannot decode sconsign",
        "no input files",
        "please manually remove the file",
        "directory is not empty",
        "winerror 145",
    )
    source_patterns = (
        # Warnings/notes can precede a genuine SCons database failure and do
        # not explain a non-zero exit by themselves.  Only actual compiler
        # errors outrank an explicit cache-corruption signature.
        r":\d+(?::\d+)?:\s+(?:fatal\s+error|error)\s*:",
        r"\bundefined reference to\b",
        r"\bmultiple definition of\b",
        r"\bduplicate symbol\b",
        r"\bundefined symbol\b",
        r"\bcannot find -l",
        r"\bwill not fit in region\b",
        r"\boverflowed by\b",
        r"\bld(?:\.exe)?:.*(?:error|failed)\b",
        r"\bcollect2(?:\.exe)?: error\b",
    )
    if any(re.search(pattern, joined, re.IGNORECASE) for pattern in source_patterns):
        return "source"
    if is_transient_platformio_lock_report(lines):
        return "lock"
    if any(marker in joined for marker in cache_markers):
        return "cache"

    configuration_markers = (
        "unknown board",
        "unknown environment",
        "could not find the package",
        "could not find a version that satisfies",
        "missing package manifest",
        "platformio.ini",
        "library dependency finder",
        "dependency graph",
        "no such file or directory",
        "permission denied",
        "access is denied",
    )
    long_path_markers = (
        "enable long paths",
        "long paths",
        "path too long",
        "winerror 206",
    )
    if any(marker in joined for marker in long_path_markers):
        return "long_path"

    if any(marker in joined for marker in configuration_markers):
        return "configuration"
    return "tool"


def detect_global_f_macro_error(output_lines: list[str]) -> dict | None:
    """Detect whether compiler output indicates an invalid global F() macro expansion.

    GCC emits 'statement-expressions are not allowed outside functions nor in
    template-argument lists' when F() or PSTR() is evaluated at global/file
    scope.

    Returns:
        dict with details ('file', 'line', 'col', 'message') if detected, else None.
    """
    if not output_lines:
        return None

    stmt_expr_found = False
    expansion_info: dict[str, str | None] = {}

    stmt_re = re.compile(r"statement-expressions are not allowed outside functions", re.IGNORECASE)
    expansion_re = re.compile(
        r"^(?P<file>.+?):(?P<line>\d+)(?::(?P<col>\d+))?:\s*(?:note:\s*)?in expansion of macro ['\"]F['\"]",
        re.IGNORECASE,
    )
    direct_err_re = re.compile(
        r"^(?P<file>.+?):(?P<line>\d+)(?::(?P<col>\d+))?:\s*error:\s*statement-expressions are not allowed",
        re.IGNORECASE,
    )

    for line in output_lines:
        clean = str(line or "").strip()
        if stmt_re.search(clean):
            stmt_expr_found = True
            m_direct = direct_err_re.search(clean)
            if m_direct and not expansion_info.get("file"):
                expansion_info = {
                    "file": m_direct.group("file").replace("\\", "/").rsplit("/", 1)[-1],
                    "line": m_direct.group("line"),
                    "col": m_direct.group("col"),
                }
        m_exp = expansion_re.search(clean)
        if m_exp:
            expansion_info = {
                "file": m_exp.group("file").replace("\\", "/").rsplit("/", 1)[-1],
                "line": m_exp.group("line"),
                "col": m_exp.group("col"),
            }

    if stmt_expr_found:
        return {
            "file": expansion_info.get("file"),
            "line": expansion_info.get("line"),
            "col": expansion_info.get("col"),
            "message": "statement-expressions are not allowed outside functions nor in template-argument lists",
        }
    return None



def is_unc_or_network_path(path) -> bool:
    """Return True if *path* is a UNC path (``\\\\server\\share``) or lives on
    a mapped network drive.  Works for both raw UNC and IP-based paths."""
    s = str(path)
    if s.startswith("\\\\") or s.startswith("//"):
        return True
    # A mapped drive letter (e.g. Z:) can also point to a remote share.
    drive = os.path.splitdrive(s)[0]
    if drive and sys.platform == "win32":
        try:
            import ctypes
            _DRIVE_REMOTE = 4
            return ctypes.windll.kernel32.GetDriveTypeW(drive + os.sep) == _DRIVE_REMOTE
        except Exception:
            pass
    return False


def _unc_share_root(path) -> str:
    """Extract the UNC share root (``\\\\server\\share``) from a UNC path.

    Returns an empty string when *path* is not UNC."""
    s = str(path).replace("/", "\\")
    if not s.startswith("\\\\"):
        return ""
    parts = s.lstrip("\\").split("\\")
    if len(parts) >= 2:
        return f"\\\\{parts[0]}\\{parts[1]}"
    return ""


def _volume_cache_key_for(path) -> str:
    """Return a stable cache key representing the volume that *path* lives on.

    For regular drive-letter paths this is the drive root (``C:\\``).  For UNC
    paths it is the share root (``\\\\server\\share``).  Returns ``""`` if
    neither can be determined."""
    s = str(path)
    if s.startswith("\\\\") or s.startswith("//"):
        return _unc_share_root(s)
    drive = os.path.splitdrive(s)[0]
    return (drive + os.sep) if drive else ""


_volume_info_cache: dict = {}

def get_volume_info(path) -> tuple:
    """Return (filesystem_name, drive_type_label) for the volume containing
    `path`, e.g. ('NTFS', 'Fixed'), ('exFAT', 'Removable'), ('', '').
    UNC paths are recognised as ('Network', 'Network') unless the share's
    actual filesystem can be queried.  Results are cached per volume."""
    try:
        cache_key = _volume_cache_key_for(path)
        if not cache_key:
            return "", ""
        cached = _volume_info_cache.get(cache_key)
        if cached is not None:
            return cached
        fs_name, type_label = "", ""
        if sys.platform == "win32":
            import ctypes
            _type_names = {2: "Removable", 3: "Fixed", 4: "Network", 5: "CD/DVD", 6: "RAM"}
            # For UNC paths, GetDriveTypeW needs the share root with a trailing backslash.
            is_unc = cache_key.startswith("\\\\")
            probe_root = (cache_key.rstrip("\\") + "\\") if is_unc else cache_key
            _dt = ctypes.windll.kernel32.GetDriveTypeW(probe_root)
            type_label = _type_names.get(_dt, "Network" if is_unc else "")
            _buf = ctypes.create_unicode_buffer(64)
            if ctypes.windll.kernel32.GetVolumeInformationW(
                probe_root, None, 0, None, None, None, _buf, 64
            ):
                fs_name = _buf.value
            elif is_unc:
                fs_name = "Network"
        _volume_info_cache[cache_key] = (fs_name, type_label)
        return fs_name, type_label
    except Exception:
        return "", ""


def is_ntfs_path(path) -> bool:
    """True if the volume containing `path` is NTFS (the only volume type on
    which Windows hidden-attribute tricks are both reliable and harmless)."""
    fs_name, _ = get_volume_info(path)
    return fs_name.upper() == "NTFS"


_writability_cache: dict = {}

def is_volume_writable(path) -> bool:
    """Probe whether the volume containing `path` accepts writes.  Catches
    USB flash drives with the hardware lock switch engaged, read-only
    mounts, and volumes flagged dirty after an unsafe removal.  Result is
    cached per volume.  Handles both drive-letter and UNC paths."""
    cache_key = None
    try:
        cache_key = _volume_cache_key_for(path)
        if not cache_key or cache_key in _writability_cache:
            return _writability_cache.get(cache_key, True)
        # Probe inside the nearest existing directory along the path.  Never
        # probe the volume root itself — roots are frequently unwritable for
        # standard users (e.g. C:\) even though the volume works fine.
        probe_dir = os.path.abspath(str(path))
        if not os.path.isdir(probe_dir):
            probe_dir = os.path.dirname(probe_dir)
        # For UNC paths, volume_root is the share root.
        volume_root = cache_key
        while probe_dir and not os.path.isdir(probe_dir):
            _parent = os.path.dirname(probe_dir)
            if _parent == probe_dir or os.path.normpath(_parent) == os.path.normpath(volume_root):
                break
            probe_dir = _parent
        if (
            not probe_dir
            or not os.path.isdir(probe_dir)
            or os.path.normpath(probe_dir) == os.path.normpath(volume_root)
        ):
            return True  # no sensible place to probe — don't guess False
        import tempfile as _tf
        _probe = _tf.NamedTemporaryFile(
            prefix=".mcu_fs_probe_", suffix=".tmp", dir=probe_dir, delete=False
        )
        _probe.close()
        os.unlink(_probe.name)
        result = True
    except OSError:
        result = False
    except Exception:
        result = True
    if cache_key:
        _writability_cache[cache_key] = result
    return result


def robust_rmtree(path, max_attempts: int = 5) -> bool:
    """Delete a file or directory tree as robustly as possible across every
    filesystem a sketch may live on (NTFS, exFAT, FAT32, removable drives):

      1. clears hidden/system/read-only attributes on every entry (Windows),
      2. retries the whole removal with short backoff — transient WinError 145
         ("directory is not empty") on removable/exFAT volumes is normally
         antivirus/indexer locking that clears within a second,
      3. sweeps leftover '*.trash-*' siblings from previous failed removals,
      4. as a last resort renames the tree to a hidden '*.trash-<ts>' sibling —
         rename touches only the directory entry, so it succeeds even when
         children are locked — then removes the renamed copy best-effort.

    Returns True if `path` no longer exists afterwards."""
    import stat as _stat
    target = Path(path)
    if not target.exists() and not target.is_symlink():
        return True

    def _on_rm_error(func, p, exc_info):
        try:
            if sys.platform == "win32":
                import ctypes
                ctypes.windll.kernel32.SetFileAttributesW(str(p), 128)  # FILE_ATTRIBUTE_NORMAL
            os.chmod(p, _stat.S_IWRITE)
            func(p)
        except Exception:
            pass

    # 3. Sweep old trash siblings from earlier failed removals.
    try:
        import glob as _glob
        for stale in _glob.glob(str(target.parent / (target.name + ".trash-*"))):
            stale_p = Path(stale)
            if stale_p.is_dir():
                import shutil as _sh
                try:
                    _sh.rmtree(stale_p, onerror=_on_rm_error)
                except Exception:
                    pass
            else:
                try:
                    stale_p.unlink()
                except Exception:
                    pass
    except Exception:
        pass

    for attempt in range(max_attempts):
        if not target.exists():
            return True
        try:
            if sys.platform == "win32":
                import ctypes
                ctypes.windll.kernel32.SetFileAttributesW(str(target), 128)
            if target.is_dir():
                import shutil as _sh
                _sh.rmtree(target, onerror=_on_rm_error)
            else:
                try:
                    target.unlink()
                except OSError:
                    os.chmod(str(target), _stat.S_IWRITE)
                    target.unlink()
            return True
        except Exception:
            time.sleep(0.2 * (attempt + 1))

    # 4. Last resort: rename the locked tree aside (rename touches only the
    # directory entry, so it succeeds even when children are still locked).
    try:
        if not target.exists():
            return True
        trash = target.with_name(target.name + f".trash-{int(time.time())}")
        if target.is_dir():
            os.rename(str(target), str(trash))
            import shutil as _sh
            try:
                _sh.rmtree(trash, onerror=_on_rm_error)
            except Exception:
                pass
        else:
            try:
                target.unlink()
            except OSError:
                os.rename(str(target), str(trash))
                trash.unlink(missing_ok=True)
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(str(trash), 0x02)  # keep Explorer clean
        return not target.exists()
    except Exception:
        return not target.exists()


def get_project_temp_file(project_dir, filename: str) -> Path:
    """Return an app-owned metadata file inside the project's hidden cache."""
    try:
        cache = _migrate_legacy_project_generated_files(project_dir)
        return cache / filename
    except Exception:
        return Path(tempfile.gettempdir()) / filename


AI_PROJECT_STORAGE_DIR = ".mcu_ai_edits"


def _legacy_ai_review_state_file(project_dir) -> Path:
    """Return the pre-v20 LocalAppData journal path for one-time migration."""
    project_path = Path(project_dir).resolve(strict=False)
    project_hash = hashlib.sha256(
        os.path.normcase(str(project_path)).encode("utf-8")
    ).hexdigest()[:20]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        state_dir = Path(local_app_data) / "MCU Flasher by Naph" / "ai-reviews"
    else:
        state_dir = Path.home() / ".mcu_flash_gui" / "ai-reviews"
    return state_dir / f"{project_hash}.json"


def get_ai_project_storage_root(project_dir, create=True) -> Path:
    """Return the hidden project-local root used by AI review and backups.

    The root always lives beside the sketch files, so projects remain portable
    when moved to another drive or computer.  Creation is retried because USB
    flash drives and secondary volumes can be briefly locked by antivirus or
    indexing services.  Only the DIRECTORY receives the Windows hidden bit;
    the .txt/.json files remain normal and atomically writable on NTFS, FAT32,
    and exFAT.
    """
    if not project_dir:
        raise OSError("No active sketch project is available for AI edit storage.")
    project_path = Path(project_dir).expanduser().resolve(strict=False)
    if not project_path.is_dir():
        raise OSError(f"Sketch project folder is unavailable: {project_path}")

    cache_root = (
        _migrate_legacy_project_generated_files(project_path)
        if create else get_project_build_cache_root(project_path, create=False)
    )
    root = cache_root / AI_PROJECT_STORAGE_DIR
    if not create:
        return root

    last_error = None
    for attempt in range(6):
        try:
            root.mkdir(parents=False, exist_ok=True)
            hide_generated_directory(root)
            return root
        except OSError as exc:
            last_error = exc
            time.sleep(0.12 * (attempt + 1))
    raise OSError(
        f"Could not create project-local AI edit storage at {root}: {last_error}"
    )


def hide_ai_history(root) -> None:
    """Keep every AI history folder hidden, also after a copy lost the attribute.

    Other systems hide the whole tree through its dot-prefixed folders. Only folder
    names are visited, never the saved texts.
    """
    if sys.platform != "win32":
        return
    root = Path(root)
    for folder in (root.parent, root):
        hide_generated_directory(folder)
    try:
        for day in os.scandir(root):
            if not day.is_dir(follow_symlinks=False):
                continue
            hide_generated_directory(day.path)
            for session in os.scandir(day.path):
                if session.is_dir(follow_symlinks=False):
                    hide_generated_directory(session.path)
    except OSError:
        pass


def get_ai_review_state_file(project_dir) -> Path:
    """Return the project-local pending-review journal and migrate v19 data."""
    root = get_ai_project_storage_root(project_dir, create=True)
    state_dir = root / ".state"
    state_dir.mkdir(parents=True, exist_ok=True)
    hide_generated_directory(state_dir)
    target = state_dir / "pending_reviews.json"

    # Preserve any unresolved v19 review when a project is first opened in v20.
    # Both replicas are copied because the backup is the journal commit point.
    legacy = _legacy_ai_review_state_file(project_dir)
    for source, destination in (
        (legacy, target),
        (legacy.with_suffix(legacy.suffix + ".bak"), target.with_suffix(target.suffix + ".bak")),
    ):
        if destination.exists() or not source.exists():
            continue
        try:
            import shutil
            shutil.copy2(source, destination)
        except OSError:
            # Migration is best effort.  Never delete or alter the legacy copy.
            pass
    return target


def get_ai_edit_backup_root(project_dir, create=True) -> Path:
    """Return the hidden project-local root for dated AI edit sessions."""
    return get_ai_project_storage_root(project_dir, create=create)

class AIEditBackupStore:
    """RAM-first AI edit history with asynchronous plain-text backups.

    The complete current-session records stay in memory. Accept, Reject,
    Undo, and Redo therefore never read an edit backup from disk. A single
    background writer mirrors each record to the dated session folder so a
    crash still leaves human-readable recovery copies.
    """

    FORMAT_VERSION = 1

    def __init__(self, project_dir, root=None):
        self.project_dir = Path(project_dir).expanduser().resolve(strict=False)
        self.current_project: str = str(self.project_dir)
        self.root = Path(root) if root else get_ai_edit_backup_root(self.project_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.started_at = datetime.now().astimezone()
        date_name = f"{self.started_at.month}-{self.started_at.day}-{str(self.started_at.year)[-2:]}"
        self.date_dir = self.root / date_name
        self.date_dir.mkdir(parents=True, exist_ok=True)
        hide_generated_directory(self.root)
        hide_generated_directory(self.date_dir)
        self.session_dir, self.session_number = self._allocate_session_dir()

        # Full bodies for every edit made during this app session. Live
        # Undo/Redo consults these dictionaries and the EditorApi stacks only.
        self._records = {}
        self._review_to_edit = {}
        self._edit_counter = 0
        self._lock = threading.RLock()

        # Coalescing write queue: repeated status changes for edit1.txt replace
        # the pending write instead of creating a backlog or touching the UI.
        self._write_condition = threading.Condition()
        self._pending_writes = {}
        self._closing = False
        self._last_write_error = ""
        self._writer_thread = threading.Thread(
            target=self._writer_loop,
            daemon=True,
            name="AI-Edit-Backup-Writer",
        )
        self._writer_thread.start()

        # Old sessions are indexed in the background without loading their
        # source bodies into RAM. This keeps startup fast while avoiding a new
        # directory scan whenever recovery history is requested.
        self._archive_index = []
        self._archive_index_ready = False
        self._archive_index_thread = threading.Thread(
            target=self._build_archive_index,
            daemon=True,
            name="AI-Edit-Backup-Indexer",
        )
        self._archive_index_thread.start()

        self._schedule_write(
            self.session_dir / "session.txt",
            self._format_session_info(closed=False),
        )

    def _allocate_session_dir(self):
        # mkdir(exist_ok=False) makes session allocation safe even when two
        # MCU Flasher windows start at almost the same time.
        for number in range(1, 100000):
            candidate = self.date_dir / f"session{number}"
            try:
                candidate.mkdir(parents=False, exist_ok=False)
                hide_generated_directory(candidate)
                return candidate, number
            except FileExistsError:
                continue
        raise OSError(f"Could not allocate an AI backup session under {self.date_dir}")

    @staticmethod
    def _timestamp():
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def _format_session_info(self, closed=False):
        lines = [
            "MCU Flasher by Naph - AI Edit Backup Session",
            "================================================",
            f"Format-Version: {self.FORMAT_VERSION}",
            f"Session: session{self.session_number}",
            f"Started: {self.started_at.isoformat(timespec='seconds')}",
            f"PID: {os.getpid()}",
            f"State: {'closed-cleanly' if closed else 'active'}",
            f"Edit-Count: {self._edit_counter}",
        ]
        if closed:
            lines.append(f"Closed: {self._timestamp()}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _safe_text(value):
        return str(value if value is not None else "")

    @staticmethod
    def _header_text(value):
        """One header line's value: a line break would start a header of its own."""
        return " ".join(str(value if value is not None else "").split())[:200]

    def _format_record(self, record):
        history = record.get("historyActions") or []
        history_lines = [
            f"  {item.get('timestamp', '')} | {item.get('direction', '')} | "
            f"exists={item.get('exists', '')}"
            for item in history
        ] or ["  (none)"]
        return "\n".join([
            "MCU Flasher by Naph - AI Edit Backup",
            "=======================================",
            f"Format-Version: {self.FORMAT_VERSION}",
            f"Edit-Number: {record.get('editNumber', '')}",
            f"Session: session{self.session_number}",
            f"AI-Session: {record.get('aiSession', '')}",
            f"AI-Session-Started: {record.get('aiSessionStarted', '')}",
            f"AI-Session-Source: {record.get('aiSessionSource', '')}",
            f"AI-Agent: {record.get('aiSessionAgent', '')}",
            f"Created: {record.get('createdAt', '')}",
            f"Updated: {record.get('updatedAt', '')}",
            f"Status: {record.get('status', 'pending')}",
            f"Decision: {record.get('decision', '')}",
            f"Review-ID: {record.get('reviewId', '')}",
            f"Decision-ID: {record.get('decisionId', '')}",
            f"Project: {record.get('project', '')}",
            f"File: {record.get('path', '')}",
            f"Before-Exists: {bool(record.get('beforeExists', True))}",
            f"After-Exists: {bool(record.get('afterExists', True))}",
            f"Applied-Exists: {record.get('appliedExists', '')}",
            f"Undo-Exists: {record.get('undoExists', '')}",
            "",
            "History:",
            *history_lines,
            "",
            "<<< BEFORE CONTENT >>>",
            self._safe_text(record.get("beforeContent", "")),
            "<<< END BEFORE CONTENT >>>",
            "",
            "<<< AFTER / AI CONTENT >>>",
            self._safe_text(record.get("afterContent", "")),
            "<<< END AFTER / AI CONTENT >>>",
            "",
            "<<< CURRENT APPLIED CONTENT >>>",
            self._safe_text(record.get("appliedContent", "")),
            "<<< END CURRENT APPLIED CONTENT >>>",
            "",
            "<<< UNDO TARGET CONTENT >>>",
            self._safe_text(record.get("undoContent", "")),
            "<<< END UNDO TARGET CONTENT >>>",
            "",
        ])

    def _schedule_write(self, target, content):
        target = str(Path(target))
        with self._write_condition:
            self._pending_writes[target] = str(content)
            self._write_condition.notify()

    @staticmethod
    def _write_text_atomic(target, content):
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        file_descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
        )
        try:
            with os.fdopen(
                file_descriptor, "w", encoding="utf-8", errors="strict", newline=""
            ) as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            ensure_file_writable(target)
            retry_transient_file_operation(lambda: os.replace(temporary_name, target))
            hide_hidden_attribute(target)
        except Exception:
            try:
                os.close(file_descriptor)
            except OSError:
                pass
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise

    def _writer_loop(self):
        while True:
            with self._write_condition:
                while not self._pending_writes and not self._closing:
                    self._write_condition.wait(timeout=0.5)
                if self._closing and not self._pending_writes:
                    return
                target = next(iter(self._pending_writes))
                content = self._pending_writes.pop(target)
            try:
                self._write_text_atomic(target, content)
                self._last_write_error = ""
            except Exception as exc:
                self._last_write_error = str(exc)
                # Requeue the newest copy and back off. The GUI thread is never
                # blocked by a temporarily locked antivirus/indexer handle.
                with self._write_condition:
                    self._pending_writes[target] = content
                time.sleep(0.25)

    def _build_archive_index(self):
        try:
            hide_ai_history(self.root)
            current = os.path.normcase(str(self.session_dir.resolve(strict=False)))
            indexed = []
            for candidate in self.root.glob("*/*/edit*.txt"):
                try:
                    parent = os.path.normcase(str(candidate.parent.resolve(strict=False)))
                    if parent == current:
                        continue
                    stat = candidate.stat()
                    indexed.append({
                        "path": str(candidate),
                        "modified": stat.st_mtime,
                        "size": stat.st_size,
                    })
                except OSError:
                    continue
            indexed.sort(key=lambda item: item["modified"], reverse=True)
            self._archive_index = indexed
        finally:
            self._archive_index_ready = True

    def record_edit(self, payload, status="pending", decision_entry=None):
        review_id = self._safe_text(payload.get("reviewId") or payload.get("path"))
        if not review_id:
            return ""
        with self._lock:
            edit_number = self._review_to_edit.get(review_id)
            if edit_number is None:
                self._edit_counter += 1
                edit_number = self._edit_counter
                self._review_to_edit[review_id] = edit_number
                created_at = self._timestamp()
            else:
                created_at = self._records.get(edit_number, {}).get(
                    "createdAt", self._timestamp()
                )
            existing = dict(self._records.get(edit_number, {}))
            project_dir = getattr(self, "current_project", "")
            record = {
                **existing,
                "editNumber": edit_number,
                "reviewId": review_id,
                "createdAt": created_at,
                "updatedAt": self._timestamp(),
                "status": status,
                "project": self._safe_text(
                    payload.get("project") or project_dir
                ),
                "path": self._safe_text(payload.get("path")),
                "beforeExists": bool(payload.get("beforeExists", True)),
                "afterExists": bool(payload.get("afterExists", True)),
                "beforeContent": self._safe_text(payload.get("beforeContent", "")),
                "afterContent": self._safe_text(payload.get("content", "")),
                "historyActions": list(existing.get("historyActions") or []),
            }
            # The assistant session that made it, so earlier sessions list it in its own.
            for field, key in (("aiSession", "sessionId"), ("aiSessionStarted", "sessionStarted"),
                               ("aiSessionSource", "sessionSource"), ("aiSessionAgent", "sessionAgent")):
                if key in payload:
                    record[field] = self._header_text(payload.get(key))
            if decision_entry:
                record.update({
                    "decision": self._safe_text(decision_entry.get("action")),
                    "decisionId": self._safe_text(decision_entry.get("decisionId")),
                    "appliedExists": bool(decision_entry.get("appliedExists", True)),
                    "appliedContent": self._safe_text(decision_entry.get("appliedContent", "")),
                    "undoExists": bool(decision_entry.get("undoExists", True)),
                    "undoContent": self._safe_text(decision_entry.get("undoContent", "")),
                })
            self._records[edit_number] = record
            backup_path = self.session_dir / f"edit{edit_number}.txt"
            self._schedule_write(backup_path, self._format_record(record))
            self._schedule_write(
                self.session_dir / "session.txt",
                self._format_session_info(closed=False),
            )
            return str(backup_path)

    def record_history_action(self, entry, direction, exists, content):
        review_id = self._safe_text(entry.get("reviewId") or entry.get("sourceReviewId"))
        if not review_id:
            # Older decisions created before this store was initialized still
            # receive their own recovery record when first undone/redone.
            review_id = self._safe_text(entry.get("decisionId") or entry.get("path"))
        payload = {
            "reviewId": review_id,
            "project": entry.get("project", ""),
            "path": entry.get("path", ""),
            "beforeExists": entry.get("originalBeforeExists", entry.get("undoExists", True)),
            "afterExists": entry.get("originalAfterExists", entry.get("appliedExists", True)),
            "beforeContent": entry.get("originalBeforeContent", entry.get("undoContent", "")),
            "content": entry.get("originalAfterContent", entry.get("appliedContent", "")),
        }
        with self._lock:
            backup_path = self.record_edit(payload, status=f"{direction}-applied", decision_entry=entry)
            edit_number = self._review_to_edit.get(review_id)
            if edit_number is not None:
                record = self._records.get(edit_number)
                if record is not None:
                    record.setdefault("historyActions", []).append({
                        "timestamp": self._timestamp(),
                        "direction": direction,
                        "exists": bool(exists),
                    })
                    record["appliedExists"] = bool(exists)
                    record["appliedContent"] = self._safe_text(content)
                    record["updatedAt"] = self._timestamp()
                    self._schedule_write(
                        self.session_dir / f"edit{edit_number}.txt",
                        self._format_record(record),
                    )
            return backup_path

    def mark_cancelled(self, payload):
        return self.record_edit(payload, status="cancelled")

    def get_memory_state(self):
        with self._lock:
            return {
                "sessionPath": str(self.session_dir),
                "currentSessionEditsInRam": len(self._records),
                "archiveIndexReady": bool(self._archive_index_ready),
                "archivedEditCount": len(self._archive_index),
                "lastWriteError": self._last_write_error,
            }

    def shutdown(self, timeout=1.5):
        # Queue the final session marker first, then ask the writer to drain.
        self._schedule_write(
            self.session_dir / "session.txt",
            self._format_session_info(closed=True),
        )
        with self._write_condition:
            self._closing = True
            self._write_condition.notify_all()
        self._writer_thread.join(timeout=max(0.0, float(timeout)))

        # If Windows was still holding a file and the daemon worker did not
        # drain in time, make one final best-effort synchronous pass before the
        # process exits. This runs only during application shutdown.
        with self._write_condition:
            remaining = list(self._pending_writes.items())
            self._pending_writes.clear()
        for target, content in remaining:
            try:
                self._write_text_atomic(target, content)
            except Exception:
                pass

def _is_mcu_generated_instruction_file(path) -> bool:
    """True only for a legacy/current instruction file proven app-owned."""
    try:
        p = Path(path)
        if not p.is_file() or p.stat().st_size > 2 * 1024 * 1024:
            return False
        text = p.read_text(encoding="utf-8", errors="replace")
        if (
            "Auto-generated by MCU Flash GUI" in text
            or "Generated automatically by MCU Flash GUI" in text
        ):
            return True
        return (
            "project-sketch-scope" in text
            and "CRITICAL OPENCODE AI WORKSPACE INSTRUCTIONS" in text
            and "MCU Flash GUI" in text
        )
    except OSError:
        return False


def application_agent_guidance(project_dir) -> str:
    """Add application rules only to this codebase, never to ordinary sketches."""
    if not is_application_codebase_dir(project_dir):
        return ""
    return (
        "## Application development scope\n\n"
        "- Keep this application repository on `main`; create another branch only when explicitly requested by the user.\n\n"
        "- Cloud cards fit the current scroll viewport, including gutter changes without a panel resize; coalesce fitting with an owned timer and retire it on disposal.\n\n"
        "- First Lite launch uses shared Bootstrap (`--lite`, then `--from-bootstrap`) and prefers "
        "prepared main Python. Discover main native board manifests and configured library downloads "
        "read-only before redirecting the environment. Unresolved rows cannot replace exact picker "
        "targets. Resources lists boards, libraries and samples beside a bounded native read-only code "
        "viewer; keep Lite free of WebEngine and Qt5. Main and Lite share one physical native package "
        "store with canonical physical-core coordination and legacy event-root markers. Prepared builds "
        "take reader leases. Only package changes take the writer gate. Consolidate old Lite stores off "
        "the command thread with activity guards: Lite's own start offers no Stop and closing ends it. "
        "Verify inventory and bytes before deleting duplicates, move unique packages and preserve "
        "differing versions, settings, projects, recovery and unknown content. Update one Package files "
        "row per package; dispatch the retained sketch and last board once idle. "
        "Preflight checks headless/portal dependencies and reuses an owned runtime if an older "
        "launcher lacks `--lite`. Scroll the whole Developer Access dashboard on short screens. Verify "
        "resources, launch routing, previews and half-laptop portal geometry in owned fixtures.\n\n"
        "- Bootstrap copies public application sources from Git tracked paths or the release-generated `.mcu-flasher-sources.json` through `src/modules/application_sources.py`, including LITE-MODE and future public folders without new allowlist entries. Preserve private state and runtime/scratch exclusions; legacy ZIPs use the reviewed fallback. Verify user_install and release_sources in owned fixtures.\n\n"
        "- Apply Lite's native scaling once and refit on monitor changes. Pack full action rows, use "
        "narrow Monitor/Sketch & Connection views, reserve solid scrollbar gutters and card-shadow "
        "clearance, and scroll short layouts/dialogs. Keep Stop visible and enable it only with worker "
        "cancellation authority. Fixed registry searches have a 30-second elapsed limit. Retire owned "
        "Windows Jobs/POSIX process groups and suppress stopped work's results and success. Verify the "
        "Rust matrix, worker fixtures and renderer previews. The top "
        "Lite dialog is egui-modal, with the board picker above Resources. Open sketch and Resources share "
        "one size. Lite reopens as it was left (`window.json`), never with a port. Lite windows share one "
        "state directory through per-worker locks "
        "and sessions, refresh backend snapshots only when alone, serialize package changes and share one "
        "Developer Access portal. Open another sketch in its own window (`--project`). Read live peer "
        "registries in both directions (`_peer_instance_registries`) for exclusive port claims. Sketch "
        "claims stay per product. On Ubuntu and Windows, keep the first port claim on USB drop "
        "(`_returning_port`) and reselect on return without connecting in Lite. Release only on another "
        "selection, No port or close. `annotate_port_owners` marks held ports and `port_owner_window` "
        "names owners. `_start_serial_monitor` refuses ports held by another window. Main's dropdown "
        "checks only claiming PIDs on open, disables held rows and skips them for keyboard/wheel. Recheck "
        "before `select_port` and show no port on refusal.\n"
        "- Developer Access is an independent modeless window tied to workspace lifetime; its forms and notices use nonblocking window-modal open() scoped only to the portal. Preserve single-window reuse and maximized state. Lite's Windows helper overrides hidden subprocess startup with SW_SHOWNOACTIVATE and acknowledges actual native visibility; activate only after the owned foreground grant succeeds. Bootstrap's disclosure names the other view: Technical details / Activity summary.\n\n"
        "- Fit Lite pickers inside the workspace including the full frame, title bar and shadow. Keep path/search and confirmation controls visible with their own scrolling lists. Parent the system folder chooser to Lite and resolve and validate sketch paths in the worker before creating a new window. Developer Access aligns equal-width filters with Search at laptop widths, measures one styled field height and insets the count tiles from the ribbon's painted margins.\n\n"
        "This directory contains the MCU Flasher application. When the user requests app changes, "
        "the root-sketch restriction in Step 2 applies to firmware work only. App work may edit "
        "`main/`, `src/` source/assets, `direct/`, `desktop/`, `LAUNCHER/`, `cleaner/`, "
        "documentation, `.github/` and `.agents/skills/` "
        "within this checkout. Preserve live hardware specifications, user sketches, settings, "
        "and the protected cache/journal boundaries above.\n\n"
        "- Read `.agents/skills/mcu-flash-gui-dev/SKILL.md` for app development; use "
        "frontend-design for visual changes and project-hygiene for metadata, Fresh cleanup "
        "and public release preparation.\n"
        "- The shipping GUI/backend still uses Python; native Rust development is separate. "
        "Read `audit/migration/CURRENT.md` before continuing migration work and preserve exact "
        "source/host evidence and unfinished platform gates.\n"
        "- Keep the workspace compact: board selection stays in Controls; no target-board banner. "
        "Every toolbar widget must have a parent before being shown. Only explicit Project, dialogs, "
        "menus and Detach Editor actions open additional windows. Project opens independent sketch "
        "windows without replacing dirty buffers; permit a half-monitor complete frame by subtracting "
        "measured native borders from the client minimum in Qt logical pixels, and preserve normal "
        "resizing and maximization. Cap that minimum at 960 logical pixels on wider monitors. Wayland reports no docks to clients, so there the half comes from `tiling_area_width`, which leaves room for an unseen side panel; GNOME refuses to tile a window whose minimum exceeds its half. The complete frame is never shorter than three quarters of the monitor's usable height (`workspace_minimum_height`), title bar included.\n"
        "- Switching tool or source tabs moves nothing outside that tool: size the tool pane from its tallest tool, keep one owner for each toolbar's margins, and never let a selected or hover state change a tab's box, font weight or label position. The one exception is a compact icon-only tool strip: the selected tool slides open to show its name beside its icon (`WorkspaceTabBar.set_compact_labels`), only when the widest name fits, so the strip never scrolls and nothing outside the tool pane moves. Verify with `direct/verify_monitor_matrix.py`.\n"
        "- Workbench analyzes root sources and unsaved buffers off Qt and reuses unchanged analysis. Keep Preview local, "
        "refresh its latest source before Reload and connect to the device only in Live. Schematic requires the Controls board "
        "and GPIO, uses documented header layouts or logical pins, and saves PNGs. Build the diagram only when selected "
        "and retire its browser when hidden after exports finish. Fit its fixed dialogs to the monitor in Qt logical pixels. "
        "Verify with `direct/verify_sketch_tools.py`.\n"
        "- Normal serial monitoring uses `main/core/monitor_connection.py`: inactive DTR/RTS before open, atomic POSIX idle-line clearing, HUPCL disabled during configuration, no reset on open/reconnect/close, and baud I/O off Qt. Automatic project baud detection bypasses the reset preference; a sketch's own `Serial.begin()` rate wins over board defaults, and only an uploaded sketch selects it. Upload and recovery workers check their declared restart before success: they attach the Serial Monitor first and run the waveform on its connection, holding received bytes so reset notices precede the boot log instead of splitting its lines. ESP uploads through an external USB-UART bridge ask esptool to stay in the bootloader (`MCU_FLASHER_ESPTOOL_AFTER`) for that restart; Espressif native USB keeps esptool's own reset. No delayed GUI hardware pulse or 1200-baud touch, after a write or on Reset. Verify with `direct/verify_monitor_connection.py`, `direct/verify_serial_reader.py` and serial/upload/reset fixtures; driver transients require physical evidence.\n- The attached editor/monitor stack stays left and OpenCode stays right, including compact/portrait windows. With the editor detached, the monitors stay left and OpenCode right, side by side, never stacked. Project opens never reveal or launch a hidden assistant. Windows terminal/assistant child titles include the owned PID. CMD uses environment-bound quoted pushd from local storage and cleans only its own recorded new mapping; never replay input for cleanup. Verify native Windows with `direct/verify_cmd_directory.py`.\n- Every application-owned combo dropdown uses `main/qt/combo_popup.py`, retaining selection, scrolling and screen bounds. Workspace combos paint cached frosted material and fade/slide their contents in through `main/qt/motion.py` without moving the native popup window: the live list is concealed before its first frame and one cached image animates, never a per-frame effect over live rows (Windows' animation switch and `MCU_FLASHER_REDUCED_MOTION=1` turn motion off); Qt menus use `GlassMenu` on the same material. Developer Access explicitly uses its paper popup mode with black borders and yellow selection. Scope terminal frame styles to their object names. Verify `direct/verify_combo_popups.py` and native layout scales.\n"
        "- Use xterm's parsed screen to decide Assistant readiness. Show the first rendered interactive frame as "
        "startup continues so the CLI's own animation is visible. Fit the saved font and grid before starting the PTY. "
        "On Windows the fitted WebView starts behind the original Qt card and xterm acknowledges parsed output. "
        "Keep one themed card through startup, including slow-start help and Show startup output. "
        "Share the Project Terminal's scrollback, clipboard shortcuts and links. Verify with `direct/verify_assistant_startup.py`.\n"
        "- Serial hotplug compares `port_inventory` evidence off the GUI thread; close a monitor connection "
        "once, through `retire_connection`, after its reader left. List one row per build target "
        "(`board_labels.py`); never guess a saved board. Verify port_replug and board_labels.\n"
        "- The AI Assistant opens on its agent list: find agents by files alone (`ai_agents.py`), download "
        "one only when chosen (`agent_setup.py`); one click on a row starts it. Right-click offers Uninstall "
        "only for installs `agent_removal.py` recognizes, never while the agent runs, and keeps its settings "
        "and sign-ins. The circled i opens the ownership disclaimer over the list. On Linux and macOS Hermes "
        "stays whole in git-ignored `.ai-agents/<host>/hermes` (its own HERMES_HOME and a stand-in home for "
        "its installer); never in `~/.hermes` or `~/.local/bin`. AI Changes groups edits by AI session, then "
        "prompt; `/new`, `/clear` or a restarted agent begins a new section. Revert AI edits through "
        "`ai_revert.py` and the review journal; history stays hidden in the sketch. Verify ai_agents, "
        "agent_maintenance, ai_changes and ai_revert.\n"
        "- Windows components come from winget, checked per-user archives or bundled installers "
        "(`windows_components.py`); a normal start asks for no permission and `PromptLedger` asks once.\n"
        "- Preserve keyboard focus, source-tab dirty state/order and editor buffers through "
        "resizing, theme changes and detach/reattach.\n"
        "- Compact Actions/Options share the cached popup material with antialiased alpha corners, transparent scroll surfaces and no native square shadow or binary mask. Finish popup deletion before dispatching dialog actions. Settings keeps one owned window-modal open(), deletes on close, and uses an editable Auto-Save delay without spin buttons. Preserve the full native text-edit width and remove button hit areas; styled NoButtons can collapse the editor. Verify repeated opening, heartbeat, focus and popup release on native Windows with direct/verify_controls.py.\n- Installed-package Ctrl+F focuses the filter; the separate PyQt5/QScintilla sample viewer owns Ctrl+F/F3/Shift+F3/Escape and Ctrl+Click/F12. Both editors use `src/modules/source_navigation.py`: bounded disposable LLVM parsing with owned Windows job containment, immutable snapshots and actual selected include/define/compiler context. Offer conservative candidates for unsupported or ambiguous targets; follow only explicit includes. Keep one locked temporary header preview, exact symbol ranges and back/forward history without writing preview paths. Preserve toolkit isolation; verify source_navigation, editor_features and library_samples.\n- Windows input handoff uses `main/qt/native_input.py` only on owned input clicks or deliberate keyboard focus moves; activation/restoration events and layout containers cannot take input. Transfer only from this workspace's verified foreign HWND to its own Qt process. Balance AttachThreadInput, verify native focus and never activate another application. Show/resize/readiness callbacks must not grab focus. Terminal tabs on both platforms share `terminal_tab_rules` chips and paint round close marks through `ClosableTerminalTabs`, inked for the tab actually painted under them. Verify native_input on an isolated Windows machine, never a developer's desktop; native Windows 11 remains pending until tested there.\n- Upload readiness reads authoritative backend operation/live-worker and Ghost save/recovery state, with reason-specific tooltips and a refresh after acknowledged saves. A stale display label cannot block an idle action. Preserve active flashing and cleanup guards.\n- Atomic source saves compare disk bytes, retry sharing locks within a bound and acknowledge only the exact saved model revision. Preserve source modes where supported; SMB/GVfs shares may reject chmod with ENOTSUP/ENOSYS (Windows ERROR_NOT_SUPPORTED). Ignore only unsupported mode changes on the staged sibling, never real permission, write, fsync or replace failures. Lite uses the main catalog default platform/framework for a selected board, without a framework dropdown or legacy Lite framework overrides. Keep newer buffers dirty. Configured Windows sync roots use owned local build workspaces without moving sketches or deleting old caches. Locks never trigger cache cleaning; Restart Manager diagnostics are read-only and never stop backup programs. Verify file_access and editor_features.\n- Ubuntu Bootstrap stages verified per-user sources under XDG data and prepares runtime at its final path before registering the MCU Flasher All Apps entry and, when LITE-MODE is present, `dev.naph.mcuflasher.lite.desktop`. Existing installations gain the Lite entry on their next normal launch (`refresh_registered_lite`). `install_icon` bumps hicolor's timestamp on changes for immediate GNOME discovery. Desktop launches show updates, repair and workspace opening in the Windows `BootstrapDialog` through `direct/ubuntu/bootstrap_window.py` on the private runtime, using launcher JSON (`direct/ubuntu/bootstrap_view.py`). Keep it across post-update exec via `MCU_FLASHER_BOOTSTRAP_WINDOW`. Stream setup output through it with pkexec for apt. First run without private Qt installs only window Qt at the final runtime (`direct/ubuntu/requirements-window.txt`, `setup.py --window-only`) behind zenity, then `open_first_run_window` with terminal fallback. Forward terminal launches with `--bootstrap-window` to keep failures readable and the workspace detached. A portable copy needing runtime work hands off to an existing installation without a terminal. Reuse owned installations without source downgrades. Git checkout installs record the checkout's HEAD commit and date. Preserve projects, caches, journals, private preferences and interrupted stages. Keep `--check` read-only. Verify user_install, ubuntu_bootstrap and ubuntu_bootstrap_window.\n- Settings controls Monaco language-defined bracket/quote pairing, wrapping, overtype, paired deletion and indentation through `editor_auto_pairs`; apply saved/live options without hand-written key interception. Verify escaping, undo and multiple cursors in editor_features. Developer tickets use one dedicated create dialog and add cards only after successful creation, never an inline draft card. Keep paper dropdowns, centered severity, in-button save progress, deletion of only the affected card, newest-created ordering and fresh category-usage checks. Successful cloud snapshots (including null) honor remote removals; only explicitly unsent creations may sync from absent cache rows. Serialize reconciliation with mutations, require cloud-delete acknowledgement and restore/report failed deletions.\n- Updates never ask and are always on: found component and source updates install automatically. Bootstrap has no Skip Updates box and ignores a saved `skip_updates`; only `MCU_FLASH_GUI_SKIP_UPDATES=1` (offline deployments) skips optional component and source updates, rechecked during probes and before each optional install. Required repair remains independent. Windows Bootstrap resumes across one verified Python environment relay; after a failed child releases its slot, reacquire it exclusively without replacing an unrelated owner. Verify native Windows restart with bootstrap-handoff and app_update. An arduino-cli update installs the release and believes only the version the installed executable reports, remembering that path; never run `arduino-cli upgrade`, which upgrades cores and libraries, not the CLI. Verify direct/verify_bootstrap_updates.py and direct/verify_app_update.py.\n"
        "- Use translucent surfaces over one pre-rendered out-of-focus circuit board per theme "
        "(`src/assets/glass/`, `direct/render_glass_scenes.py`). `main/qt/glass.py` caches one image per "
        "window and clips the frosted scene under each sheet before tint, rim and shadow. Use smoked glass "
        "for code, logs and terminals, solid native children and selected chips, and separately cached "
        "frosted combo popups. Web pages align the same scene through `PageBackdrop`. Its owned queued "
        "timer validates native widgets and retires ancestor filters on destruction. Keep 4.5:1 text "
        "contrast against `glass_worst`, controls inside rounded sheets and Fusion on all hosts. For stray "
        "lines, inspect unscoped one-sided borders cascading into labels, `setDocumentMode` tab baselines "
        "and unstyled QFrame lines. Verify with `direct/verify_glass.py` and "
        "`direct/verify_monitor_matrix.py` for bright hairlines and overflow.\n"
        "- Keep `--disable-rgba-4444-textures` beside Chromium's low-end mode, which reports 512 MB of RAM and then rasterizes GPU tiles at 4 bits per channel: page surfaces leave the theme and gradients dither into stripes. `--disable-gpu` fixtures cannot see this. Verify with `direct/verify_renderer_color_depth.py`.\n"
        "- Windows taskbar icons come from per-window shell properties: top-level windows with their own button call `window_shown` and `window_hidden` from `main/qt/taskbar.py`. Store relaunch properties before the window's AppUserModelID and remove them before it closes. Helper processes claim the same identity (`app_identity.py`). Verify with `direct/verify_taskbar_identity.py`.\n"
        "- Interface size scales the whole window through Qt's own factor, never per widget: Automatic enlarges small high-resolution and large low-scale screens and tightens small high-scale ones. Settings names Automatic's choice for the current display and records it on save; a changed size offers a save-acknowledged restart of that window only (`restart_workspace.py --reopen`). An existing `QT_SCALE_FACTOR` wins and Settings says so. Verify with `direct/verify_interface_size.py` and `direct/verify_controls.py`.\n"
        "- AI review covers edits observed while the project is open: a restored pending review whose file no longer holds its recorded AI result is dismissed with a notification and a recovery copy, never by writing the file. GUI reads of review state use lock-free published snapshots; the review journal and notification history (the open sketch's `.mcu_flasher_build_cache/dbs_notif.json`) are written by background writers, and AI Changes refreshes once per burst, only while visible, highlighting changed ranges. Verify with `direct/verify_ai_changes.py` and `direct/verify_notification_writes.py`.\n"
        "- Initialize editor surfaces, fonts and resource options before loading Monaco; use the "
        "native theme's reading background and one initial source manifest. Compile/Upload must "
        "await complete model loading and acknowledged buffer saves.\n"
        "- A launch without an explicit project opens the project selector. Ghost Sketch requires "
        "an explicit action; dialog Return defaults must not create it while editing another field.\n"
        "- Launch every PlatformIO action through `src/modules/platformio_build_env.py` with `RUN_OPTIONS`. PlatformIO deletes `.pio/build` when its project checksum changes, and `PLATFORMIO_*` variables are part of it, so actions must share one environment. "
        "Hash only libraries a build used, from the hook's record; other downloads must not invalidate reuse or retire objects, and oversized library folders must never fail a build. Workspace keys use only compile-relevant board fields, never catalog scores or paths. "
        "Upload with `nobuild` skips the framework script that lists extra flash images, so the hook records a build's list (an ESP32's bootloader, partition table and boot_app0) and restores it for nobuild uploads; a missing recorded image fails the upload instead of writing a partial set. "
        "Verify real incremental behavior with `direct/verify_incremental_builds.py` and uploaded images with `direct/verify_upload_images.py`.\n"
        "- Preserve incremental sketch objects after source edits and failures. Verify source, "
        "dependency and firmware bytes before reuse; keep Hard/Soft Reset builds in shared "
        "exact-board, framework and native-host storage independent of sketch projects and project Clean.\n"
        "- Move the same primary action row and shortcuts with the detached editor and restore them "
        "above Controls. Keep board/port Controls in the main window and project callbacks/busy state "
        "bound to the original workspace.\n"
        "- Ghost Sketch uses owned temporary storage. After EEXIST/ENOTEMPTY from rename to an empty "
        "SMB/GVfs destination, recheck native identity before rmdir and preserve occupied or replaced "
        "folders. Compile/Upload flush temporary inputs without a location prompt. Save/Ctrl+S/Save All "
        "asks for name (`MySketch` by default) and location, creates a folder adding `(1)`, `(2)`… for "
        "conflicts without prompting, and names its setup()/loop() .ino after the folder. Lock editing "
        "through acknowledged buffer flush, supported root-source copy and model-path remap. Preserve "
        "undo/tab state, disable autosave until permanent save and require Save/Discard/Cancel on close or "
        "switch even after a clean compile. Release only the exact eligible marked session. After "
        "acknowledged save, retain the temporary original if the AI recovery-history directory exists. "
        "Check only its existence, never backup contents or `.state`. Keep automatic saved-session cleanup "
        "separate from explicit discard.\n"
        "- Ghost Sketch warns about live Terminal and Assistant sessions, including hidden sessions. Cancel keeps them open. "
        "Wait off Qt for retirement before the final buffer flush and source copy. Rebind the tools after editor acknowledgement "
        "and restart only an Assistant that was visible and running when saving in place. Delay Ghost cleanup after discard until "
        "its sessions have stopped. Include the same warning when replacing a project or restarting its workspace.\n"
        "- Windows launches the embedded tools with hidden consoles and owned Jobs. Report early startup failures in the tool pane. "
        "Terminal and Assistant share an owned temporary UNC drive per share in the workspace and release it when the last CMD "
        "consumer exits. Build from local staging with sources read directly from the network. Keep the shared downloader while "
        "another workspace uses it. Finish Bootstrap's package cleanup before workspace handoff and bound teardown of its owned board worker.\n"
        "- Use Qt logical sizing without applying DPI twice. Fit window frames to the current "
        "monitor work area, reflow compact rows and scroll short details. Preserve "
        "saved content fonts. Reserve height for tool tabs and the tallest tool's "
        "controls before log output. Verify with `direct/verify_responsive.py`.\n"
        "- Keep setup and downloader palettes consistent with the workspace, including Solarized. "
        "Revalidate busy/target state in Actions and Settings callbacks; report failed settings "
        "writes. Verify auxiliary screens with isolated fixtures, without installing or launching.\n"
        "- Support Windows, native Ubuntu 24.04 or newer, Linux Mint 22.x, Fedora 44 or newer and macOS 14 or newer "
        "through separate reviewed policies and package adapters. Validate native OS-release before startup, setup or repair; "
        "reject missing/malformed releases without cleanup, never admit a host from `ID_LIKE`, and never route Fedora through apt. "
        "Require four CPU cores (physical when detectable, logical fallback), and keep four/six-core resource budgets.\n"
        "- Show the workspace before starting services. Keep discovery and parsing off the GUI "
        "thread; bound log events, display histories and caches. Code is checked only by compiling "
        "(Build Console); never reintroduce a live syntax checker.\n"
        "- Consider HDD/removable/network storage independently of CPU speed. Keep storage "
        "probes and source scans off the GUI thread, avoid unchanged metadata writes, and "
        "verify actual source bytes before firmware reuse on coarse-timestamp filesystems.\n"
        "- Preserve PTY capability replies, Unicode, bracketed paste and output backpressure "
        "for coding CLIs. Clear is display-only. Never replay commands or hardware writes. "
        "A project terminal tab closes when its shell ends by itself (`exit`, Ctrl+D); a failed start or renderer keeps its tab. "
        "`src/editor/terminal_links.js` opens http(s) links (including wrapped URLs and OSC 8) through the host, copies with Ctrl+Shift+C or Ctrl+C on a selection, "
        "and pastes with Ctrl+Shift+V or Shift+Insert; plain Ctrl+V pastes only on Windows and stays ^V for vim/nano on Linux. Verify `direct/verify_terminal_scroll.py`.\n"
        "- Run hardware-free `direct/verify_runtime.py` using the private runtime; on Windows "
        "also run `direct/verify_terminal.py`. Put captures and audit scratch work in `temp/`. "
        "Use `direct/verify_performance.py` for isolated resource regressions. "
        "Mock persistence/hardware calls; never run metadata generation against live caches "
        "during verification. Run verifiers with `DISPLAY` and `WAYLAND_DISPLAY` removed, or through "
        "`direct/run_verifiers.py`, and give native dialogs an owned recorder: "
        "a fixture must never open a real window on the developer's desktop.\n"
        "- Network packaging may ignore only unsupported host chmod on its owned scratch ZIP. "
        "Archive entry modes and hashes remain mandatory. Before Fresh cleanup, finish checks that need "
        "the private runtime. Prepare public archives from committed defaults with `direct/build_release.py`. "
        "Put project files directly at the ZIP root and retain the complete private Windows runtime. "
        "Bundle only CP210x, CH34x and WebView2 under `installers/`. Verify their hashes, archive contents "
        "and Git integrity before pushing. Local settings and protected state stay out of the release.\n"
        "- Linux and macOS Bootstrap is quick: SCons, the default plan's platform definitions, board list, libraries and the default boards' tools (`DEFAULT_TARGETS`: Uno, NodeMCU, ESP32 Dev; same per-target stamps as Compile; a failed board is left to its first compile) (`offline_bootstrap.py --auto` chooses `--catalog-only`, gated by `catalog_ready`/`board_store_ready`). Offline Mode or an explicit plan keeps the complete preparation and certificate. Compile and Upload prepare the selected exact target's required build/upload packages before the build's package lease (`_prepare_target_tools`, `src/modules/target_packages.py`): a separate process outside the workspace guard, a reader first and the writer lease only while something is missing, with a per-target stamp so later builds cost a few stat calls. Never fetch other chips' toolchains or optional debuggers. Verify target_packages.\n- Bootstrap dependency work uses finite elapsed-time budgets, never console-silence "
        "retries. Preserve cancellation of owned children, independent staged-package "
        "verification and native copy semantics; measure performance only in owned temp "
        "fixtures and retain phase timings without reducing declared coverage.\n"
        "- Package file work runs concurrently through `src/modules/bootstrap_file_pool.py` with the same native `copy2` and both hash passes, and reports `Package files:` progress so quiet phases never look frozen. "
        "The seed fetches only its pinned package tail unless a complete archive is cached; keep `direct/verify_bootstrap_file_pool.py` passing.\n"
        "- Before standalone Windows, native Linux or macOS launch, bound GitHub source checks by elapsed "
        "time. Releases and applied updates record commit and `committed_at` in "
        "`src/dbs/source_revision.json`. Update only when the branch is newer than every recorded "
        "revision. For a comparison returning 404/422, accept only a later branch commit date. Leave "
        "unrecorded copies alone. Keep a verified blobless checkout in per-user `source-cache`, fetch the "
        "exact commit and only missing file contents, retry a dropped connection once and retain the "
        "checkout for the next launch. Fall back to a plain shallow clone only when partial clone is "
        "unavailable. Without the checkout, reuse installed files whose bytes match commit objects "
        "(`_seed_installed_contents`). Sparse checkout excludes installers, catalogs and local settings "
        "from downloads and writes. Atomically replace only app-owned source and preserve settings, "
        "protected caches, private runtimes and installers. `_exclusive_update` makes later launches wait "
        "and reuse the installed revision. Show Git's progress bar and elapsed time in terminals and both "
        "Bootstrap windows, with zenity only when Ubuntu's private Qt is missing. Ubuntu checks host "
        "libraries first, overlaps the private-runtime check with GitHub, waits before replacing files and "
        "checks again afterwards. Defer automatic updates while any workspace is active and retain current "
        "source on failure. Verify `direct/verify_app_update.py` and `direct/verify_ubuntu_launcher.py`.\n"
        "- Measure toolbar and panel content against their allocated logical widths, including "
        "native margins and spacing. Keep primary-toolbar native insets symmetric and its bottom "
        "divider clear of buttons in normal and short windows. Keep Project and Resources reachable "
        "through native toolbar "
        "overflow and resize/theme changes; verify real QMainWindow containers, not only ordinary layouts. "
        "Keep at least 12 logical pixels between the title, the build actions and the project actions: a narrow window splits the gaps evenly, a wide one centers the actions, and a layout that cannot keep them chooses a shorter title. The compact Actions button carries its list mark. In Controls' two-row short layout the port field runs on to the upload speed, which sits flush under the options button.\n"
        "- Accepted workspace closes must retire owned browser pages while Qt runs; preserve "
        "close vetoes and other workspaces. Verify normal process exit with `direct/verify_shutdown.py`.\n"
        "- With behavior changes, update README (how to download, clone and use), RELEASE_NOTES "
        "(what the release does and contains; never dated change or update entries; the same for "
        "LITE-MODE), relevant SKILL.md instructions and descriptions, and existing agent metadata. "
        "Change history belongs in commit messages. Keep this application guidance template "
        "and the checkout's AGENTS.md aligned without regenerating live project/cache metadata.\n\n"
    )


def ensure_hidden_read_first_md(sketch_dir) -> None:
    """
    Generate portable project-root assistant guidance and OpenCode ignores.
    Keep hardware values out of generated files so they remain valid after a
    project moves to another computer. OpenCode discovers project AGENTS.md at
    the root; generated instructions are not duplicated into protected caches.
    """
    try:
        s_dir = Path(sketch_dir)
        if not s_dir.exists() or not s_dir.is_dir():
            return
        from src.modules.micropython_tools import project_environment_record
        micropython = bool(project_environment_record(s_dir))
        sketch_files = (
            "  - `main.py` and other root `*.py` files (MicroPython sketch sources)\n"
            "  - `NOTE.txt` and other root text notes requested by the user\n"
            "- Compile checks the sketch with mpy-cross. Upload sends the root Python files to the selected MicroPython board.\n"
            "- The app manages the host tools inside `.venv/`. Keep project code and board modules in the sketch root.\n"
        ) if micropython else (
            "  - `*.ino` (Main Arduino sketch file at root)\n"
            "  - `*.h` / `*.hpp` (C/C++ header files at root)\n"
            "  - `*.cpp` / `*.c` (C/C++ source code files at root)\n"
            "  - `NOTE.txt` / `*.txt` (Notes & project documentation files created for the user)\n"
        )

        # 1. Clean up old obsolete duplicate instruction files
        redundant_files = (
            "READ-FIRST.md", ".READ-FIRST.md", "SKILL.md", ".SKILL.md",
            "OPENCODE.md", ".ignore"
        )
        for r_name in redundant_files:
            rf = s_dir / r_name
            if rf.is_file() and _is_mcu_generated_instruction_file(rf):
                try:
                    ensure_file_writable(rf)
                    rf.unlink(missing_ok=True)
                except Exception:
                    pass

        # 2. Native OpenCode ignore configuration
        # Written at s_dir root so OpenCode CLI immediately respects it and never scans build caches
        ignore_content = (
            "# Auto-generated by MCU Flash GUI for OpenCode AI\n"
            f"{PROJECT_BUILD_CACHE_DIR}/\n"
            f"{PROJECT_BUILD_CACHE_DIR}/**\n"
            f"{AI_PROJECT_STORAGE_DIR}/\n"
            f"{AI_PROJECT_STORAGE_DIR}/**\n"
            "build_artifacts/\n"
            ".build_artifacts/\n"
            ".pio/\n"
            "MCU-FLASHER-SRC/\n"
            "compiled_builds/\n"
            ".mcu_gui_cache.json\n"
            ".mcu_flash_syntax_errors.json\n"
            ".mcu_gui_compat_cache.json\n"
            ".mcu_flash_tab_order.json\n"
            ".mcu_flasher_project_hardware.json\n"
            ".ai_edit_signal\n"
            ".ai_ready_signal\n"
            ".vscode/\n"
            ".clangd/\n"
            ".cache/\n"
            ".venv/\n"
            ".venv-previous-*/\n"
        )
        ign_path = s_dir / ".opencodeignore"
        try:
            if not ign_path.is_file() or _is_mcu_generated_instruction_file(ign_path):
                write_generated_text(ign_path, ignore_content)
        except Exception:
            pass

        # 3. Project-root instructions. OpenCode discovers AGENTS.md here;
        # paths and mutable hardware state stay portable across computers.
        agents_content = (
            "# MCU Flasher Project Instructions\n\n"
            "## Project and Live Hardware State\n\n"
            "- The project root is the directory containing this `AGENTS.md`. Use project-relative paths so this project can move between computers.\n"
            "- Hardware selection and connection details change at runtime. When asked, use the current MCU Flasher GUI state. If it is unavailable, read `"
            f"{PROJECT_BUILD_CACHE_DIR}/project_state.json` (read-only) and report only what that saved state says. If the file or requested value is absent, say the state is unavailable; never infer a board or port from project files.\n"
            "- Do not treat board, port, baud-rate, upload-speed, absolute-path, or source-file values from older generated instructions as current.\n\n"
            "## EXECUTION SEQUENCE\n\n"
            "### 1STEP 1: Hardware & Board Questions\n"
            f"- Use current GUI state or inspect `{PROJECT_BUILD_CACHE_DIR}/project_state.json` (read-only). If it reports `hardware.mcu_connected` as false or `hardware.port` as null, say no microcontroller is connected. If it reports `hardware.board_selected` as false or `hardware.board_name` as null, say no board is selected.\n"
            "- Never inspect `platformio.ini`, scan hardware package folders, or guess board selection.\n\n"
            "### 2STEP 2: Read & Edit ONLY Main Sketch Files at Root\n"
            "- For firmware work, use only primary sketch source files at this project's root:\n"
            + sketch_files
            + "- Do NOT search, traverse, or inspect parent directories or external sibling folders.\n"
            "- Do NOT create nested source directories or submodules unless explicitly requested.\n\n"
            "### 3STEP 3: Check Notifications & History When Troubleshooting\n"
            f"- If the user asks about a compilation error, upload failure, or reset issue, read `{PROJECT_BUILD_CACHE_DIR}/dbs_notif.json` (read-only) to see:\n"
            "  - Recent compiler errors, missing library warnings, and toolchain logs\n"
            "  - Upload status, device connect/disconnect logs, and library installations.\n\n"
            "### 4STEP 4: Strict No-Touch on Build & Cache Files\n"
            f"- Files inside `{PROJECT_BUILD_CACHE_DIR}/` are internal build inputs, backups, and PlatformIO toolchain data.\n"
            f"- **NEVER** edit, modify, rename, or delete files inside `{PROJECT_BUILD_CACHE_DIR}/`, `.pio/`, `.vscode/`, `.clangd/`, `.opencode/`, `.claude/` or `.agents/`.\n"
            "- Compiler errors appear in MCU Flasher's Build Console with file and line; the app checks code only by compiling it.\n\n"
            "### 5AI Edit Backup & Recovery\n"
            f"- Backup root: `{PROJECT_BUILD_CACHE_DIR}/{AI_PROJECT_STORAGE_DIR}` (relative to the project root).\n"
            "- Folder layout: `M-D-YY/sessionN/editN.txt`. Each edit file contains exact BEFORE, AI/AFTER, current-applied, and Undo-target copies.\n"
            f"- The hidden `{PROJECT_BUILD_CACHE_DIR}/{AI_PROJECT_STORAGE_DIR}` folder travels with this sketch project across drives and computers.\n"
            "- Treat the backup tree as READ-ONLY. Never modify, rename, or delete backup files.\n"
            f"- Never read or edit `{PROJECT_BUILD_CACHE_DIR}/{AI_PROJECT_STORAGE_DIR}/.state`; it is application journal data.\n"
            "- When the user explicitly asks to recover or compare an earlier AI edit, locate the matching project/file entry and restore only the requested content section.\n\n"
            + application_agent_guidance(s_dir) + "---\n"
            "*Generated automatically by MCU Flash GUI for this sketch's coding assistants (OpenCode, Claude, Codex, Antigravity and Hermes); each also gets these instructions' skills where it reads them. Paths are project-relative; hardware state is read at runtime.*\n"
        )

        agents_file = s_dir / "AGENTS.md"
        try:
            if not agents_file.is_file() or _is_mcu_generated_instruction_file(agents_file):
                write_generated_text(agents_file, agents_content)
        except Exception:
            pass

        # 4. Portable skills, for each coding agent on this computer, where it reads them.
        if not is_application_codebase_dir(s_dir):
            _install_sketch_skills(s_dir, micropython=micropython)
    except Exception:
        pass

# Where each coding agent reads a project's skills. OpenCode is built in, so its copy is
# always written; Codex and Antigravity share the open .agents/skills folder, and Claude
# Code (which OpenCode also reads) uses .claude/skills. The isolated Hermes reads trusted
# git checkouts only, so it gets these skills in its own home instead.
_AGENT_SKILL_FOLDERS = (("opencode", ".opencode"), ("claude", ".claude"), ("codex", ".agents"), ("antigravity", ".agents"))
_SKILL_MARKER = "Generated automatically by MCU Flash GUI"
_installed_agents_cache: tuple[float, frozenset] = (0.0, frozenset())


def _installed_agent_ids() -> frozenset:
    """Coding agents on this computer, by files only; OpenCode always. Cached for 15 seconds."""
    global _installed_agents_cache
    stamp, found = _installed_agents_cache
    now = time.monotonic()
    if stamp and now - stamp < 15:
        return found
    ids = {"opencode"}
    try:
        from main.core import ai_agents
        for spec in ai_agents.AGENTS:
            if not spec.builtin and ai_agents.find_agent(spec.id):
                ids.add(spec.id)
    except Exception:
        pass
    _installed_agents_cache = (now, frozenset(ids))
    return _installed_agents_cache[1]


def forget_installed_agents() -> None:
    """A download just finished: the next guidance refresh looks for agents again."""
    global _installed_agents_cache
    _installed_agents_cache = (0.0, frozenset())


def _sketch_skills(*, micropython=False) -> dict[str, str]:
    """The skills every coding agent gets in a sketch, by name."""
    cache = PROJECT_BUILD_CACHE_DIR
    backups = f"{cache}/{AI_PROJECT_STORAGE_DIR}"
    footer = f"\n---\n*{_SKILL_MARKER} for this sketch's coding assistants; it is rewritten when the sketch opens.*\n"
    source_rules = (
        "- `main.py` runs on boot. Add Python modules as root `*.py` files.\n"
        "- Use the board's MicroPython APIs. Use `print()` for output in Serial Monitor.\n"
        "- Build Console reports mpy-cross errors. Upload copies the saved Python files to the selected board.\n"
        "- Keep the app-managed `.venv/` out of edits.\n\n"
    ) if micropython else (
        "- `*.ino` (the main Arduino sketch and its other tabs)\n"
        "- `*.h` and `*.hpp` (headers)\n"
        "- `*.cpp` and `*.c` (C/C++ sources)\n\n"
    )
    workflow = (
        "---\n"
        "name: sketch-workflow\n"
        "description: \"Root-sketch workflow in MCU Flasher: live board and port state, which files to edit, "
        "where compile and upload results are, and what never to touch. Use for any firmware or hardware task in this sketch.\"\n"
        "---\n\n"
        "# Sketch workflow in MCU Flasher\n\n"
        "MCU Flasher compiles, uploads and monitors this sketch. You edit its source files; the user presses "
        "Compile or Upload. Do not run compilers, PlatformIO or upload tools yourself.\n\n"
        "## 1. Live hardware state\n"
        f"Board, port and speeds change while the app runs. Read `{cache}/project_state.json` (read-only) and its "
        "`hardware` object. If `hardware.mcu_connected` is false or `hardware.port` is null, say no microcontroller is "
        "connected. If `hardware.board_selected` is false or `hardware.board_name` is null, say no board is selected. "
        "Report only values present there; never infer a board or port from `platformio.ini`, package folders or older "
        "generated text.\n\n"
        "## 2. Edit only the sketch's root files\n"
        + source_rules
        + "- `NOTE.txt` and other root text notes the user asks for\n\n"
        "Never read parent or sibling folders, and never create nested source folders unless the user asks.\n\n"
        "## 3. Compile and upload results\n"
        "The Build Console shows every compiler error and warning with its file and line, and the upload log. When the "
        "user reports a failed build, ask for those lines or read the recent results in "
        f"`{cache}/dbs_notif.json` (read-only): compiler errors, missing libraries, upload status and device connect or "
        "disconnect events. Fix the reported file and line in the root sources; the app checks syntax only by compiling.\n\n"
        "## 4. Never touch\n"
        f"`{cache}/`, `.pio/`, `.vscode/`, `.clangd/`, `.opencode/`, `.claude/` and `.agents/` hold build inputs, caches, "
        "backups and these instructions. Never edit, rename or delete anything inside them.\n\n"
        "## 5. AI edit backups\n"
        f"Every AI edit is backed up in `{backups}`, laid out as `M-D-YY/sessionN/editN.txt` with the exact before, after, "
        f"applied and undo copies. Treat it as read-only and never read `{backups}/.state`. When the user asks to recover or "
        "compare an earlier AI edit, find the matching file entry and restore only the requested part. The user can also "
        "revert an edit, a prompt or a whole AI session from the app's AI Changes tab, where each session has its own "
        "section.\n"
        + footer
    )
    if micropython:
        return {"sketch-workflow": workflow}
    serial = (
        "---\n"
        "name: serial-monitor-output\n"
        "description: \"How MCU Flasher's Serial Monitor shows a sketch's Serial output: the baud it follows, line endings, "
        "clearing, and the ANSI color palette (30-37/90-97 text, 40-47/100-107 backgrounds). Use when writing Serial "
        "diagnostics or colored output.\"\n"
        "---\n\n"
        "# Serial Monitor output\n\n"
        "- **Baud**: after an upload the monitor follows the sketch's `Serial.begin(rate)`. Keep one literal rate in a root "
        "source (for example `Serial.begin(115200);`). The monitor offers the Arduino IDE's rates and 1500000: 300, 600, "
        "750, 1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 74880, 115200, 230400, 250000, 460800, 500000, "
        "921600, 1000000, 1500000 and 2000000; use one of them.\n"
        "- **Input**: the Send bar adds the line ending the user picked (none, newline, carriage return or both). Read "
        "with `Serial.readStringUntil('\\n')` and `trim()` the result.\n"
        "- **Timestamps** are added by the monitor when the user turns them on; do not print your own unless asked.\n"
        "- **Clearing**: `\\033[2J` clears the monitor's view when that option is on.\n\n"
        "## ANSI colors\n"
        "The monitor paints ANSI SGR sequences (`ESC [ codes m`) with a real 16-color palette. Normal and bright colors "
        "stay distinct, a black or white background is black or white, and text is kept readable on the user's theme.\n\n"
        "| Codes | Meaning |\n"
        "|---|---|\n"
        "| 0 | reset everything |\n"
        "| 1, 2, 3, 4, 7, 9 | bold, dim, italic, underline, inverse, strikethrough (22-29 undo them) |\n"
        "| 30-37 | text: black, red, green, yellow, blue, magenta, cyan, white |\n"
        "| 90-97 | bright text in the same order |\n"
        "| 40-47, 100-107 | normal and bright backgrounds |\n"
        "| 39, 49 | default text, default background |\n"
        "| 38;5;n / 48;5;n, 38;2;r;g;b / 48;2;r;g;b | 256-color and truecolor text / background |\n\n"
        "Helpers for any `Print` (Serial, Serial1, ...):\n\n"
        "```cpp\n"
        "constexpr uint8_t C_RST = 0;\n"
        "constexpr uint8_t C_RED = 31,  C_GREEN = 32,  C_YELLOW = 33,  C_BLUE = 34;   // +60: bright (91-94)\n"
        "constexpr uint8_t BG_BLUE = 44, BG_RED = 41;                                 // +60: bright (101, 104)\n\n"
        "inline void ansiSet(Print &out, uint8_t code) { out.print(\"\\033[\"); out.print(code); out.print('m'); }\n"
        "inline void ansiSet(Print &out, uint8_t fg, uint8_t bg) {\n"
        "  out.print(\"\\033[\"); out.print(fg); out.print(';'); out.print(bg); out.print('m');\n"
        "}\n"
        "inline void ansiReset(Print &out) { ansiSet(out, C_RST); }\n\n"
        "// ansiSet(Serial, 92); Serial.println(F(\"OK\")); ansiReset(Serial);\n"
        "// ansiSet(Serial, 97, 44) -> ESC[97;44m\n"
        "```\n\n"
        "End every colored line with a reset (`ESC[0m`) so later output, and the next boot log, start plain. On AVR boards "
        "wrap literal text in `F()` to keep it out of RAM.\n"
        + footer
    )
    target = (
        "---\n"
        "name: mcu-sketch-target\n"
        "description: \"Exact target and declared framework, architecture-specific GPIO/library constraints, upload transport and root firmware source boundaries.\"\n"
        "---\n\n"
        "# Microcontroller Target & Hardware Specifications\n\n"
        "## Current Target & Live Hardware State\n"
        "No board, port, baud rate, upload speed, platform, or FQBN is embedded here. Read current GUI state or `"
        f"{PROJECT_BUILD_CACHE_DIR}/project_state.json` (read-only) when a task needs those values. If the requested value is unavailable, ask rather than guessing.\n\n"
        "## Project State JSON Schema\n"
        f"The `{PROJECT_BUILD_CACHE_DIR}/project_state.json` file contains a `hardware` block updated automatically in the background:\n"
        "- `board_selected` (boolean): `true` if a board is currently selected in the GUI, `false` otherwise.\n"
        "- `board_name` (string | null): Resolved board display name (e.g. `\"ESP32 Dev Module\"`, `\"Arduino Uno\"`).\n"
        "- `mcu_connected` (boolean): `true` if a microcontroller is actively detected on a communication port, `false` otherwise.\n"
        "- `port` (string | null): Operating system port device path (e.g. `\"COM4\"`, `\"/dev/ttyUSB0\"`).\n"
        "- `port_name` (string | null): Active port device name (e.g. `\"COM4\"`, `\"/dev/ttyUSB0\"`).\n"
        "- `port_number` (integer | null): Integer port index extracted from the device string (e.g. `4` for `COM4`, `0` for `/dev/ttyUSB0`).\n"
        "- `platform` (string | null): Microcontroller platform identifier (e.g. `\"espressif32\"`, `\"espressif8266\"`, `\"atmelavr\"`).\n"
        "- `framework` (string | null): Declared firmware framework (e.g. `\"arduino\"`).\n"
        "- `baud_rate` (integer): Serial monitor baud rate (e.g. `115200`).\n\n"
        "## Architecture-Specific Firmware Constraints\n\n"
        "### ESP32 (ESP32-WROOM, ESP32-WROVER, ESP32-S2, ESP32-S3, ESP32-C3)\n"
        "- **Strapping Pins**: Pay careful attention to boot strapping pins:\n"
        "  - `GPIO 0`: Boot mode selection (LOW = UART download bootloader, HIGH = SPI boot/run). Avoid pulling LOW during normal boot.\n"
        "  - `GPIO 2`: Must be left floating or pulled LOW during flashing on ESP32-WROOM modules.\n"
        "  - `GPIO 12` (MTDI): Selects flash voltage (LOW = 3.3V, HIGH = 1.8V). Pulling HIGH at boot will brick/brownout flash on 3.3V flash modules.\n"
        "  - `GPIO 15` (MTDO): Boot log silencing (pull LOW to suppress ROM debug output).\n"
        "  - Do not attach external pull-up/pull-down loads, sensors, or relays to strapping pins without verified circuit isolation.\n"
        "- **Prohibited SPI Flash Pins**: `GPIO 6` through `GPIO 11` (CLK, SD0, SD1, SD2, SD3, CMD) connect directly to the integrated SPI flash IC. Never configure or use GPIO 6–11 in user firmware; accessing them will immediately crash the CPU.\n"
        "- **ADC2 & WiFi Coexistence Conflict**: All ADC2 channels (`GPIO 0`, `GPIO 2`, `GPIO 4`, `GPIO 12`, `GPIO 13`, `GPIO 14`, `GPIO 15`, `GPIO 25`, `GPIO 26`, `GPIO 27`) share internal hardware with the Wi-Fi subsystem. When Wi-Fi is active (`WiFi.begin()`), `analogRead()` calls on ADC2 channels fail and return invalid readings. Always use ADC1 channels (`GPIO 32` through `GPIO 39`) for analog input whenever Wi-Fi is used.\n"
        "- **Input-Only Pins (GPI)**: `GPIO 34`, `GPIO 35`, `GPIO 36` (SENSOR_VP), and `GPIO 39` (SENSOR_VN) are input-only. They have no internal pull-up or pull-down resistors (`pinMode(pin, INPUT_PULLUP)` is unsupported). External pull resistors are required.\n\n"
        "### ESP8266 (NodeMCU, Wemos D1 Mini, ESP-01)\n"
        "- **Watchdog Timer (WDT) Starvation**: The single-core CPU handles WiFi, TCP/IP, and user code sequentially. Blocking loops longer than ~1–3 seconds cause hardware/software watchdog resets (`wdt reset`). In heavy loops, always call `yield()` or `delay(0)` to service WiFi and feed the watchdog.\n"
        "- **Strapping & Boot Pins**: `GPIO 0` (must be HIGH for run mode, LOW for UART flash), `GPIO 2` (must be HIGH at boot), `GPIO 15` (must be pulled LOW at boot).\n"
        "- **Deep Sleep Wake Connection**: To wake from `ESP.deepSleep()`, connect `GPIO 16` (D0 / WAKE) directly to the `RST` pin.\n\n"
        "### AVR Architecture (Arduino Uno, Nano, Mega 2560, Leonardo)\n"
        "- **SRAM Budget & F() Macro**: ATmega328P has only 2 KB of SRAM. Constant string literals placed in `Serial.print(\"...\")` consume SRAM by default. Always wrap string literals in the `F()` macro (e.g. `Serial.println(F(\"Message\"))`) to store them in Flash memory (PROGMEM).\n"
        "- **Hardware UART Pins**: `GPIO 0` (RX) and `GPIO 1` (TX) are directly connected to the USB-serial bridge. Avoid using pins 0 and 1 for general I/O to prevent upload errors and corrupted serial monitoring.\n\n"
        "### STM32 & RP2040 (Raspberry Pi Pico)\n"
        "- **Native USB CDC**: Native USB CDC ports require a 1200 bps touch sequence to trigger bootloader mode. When waiting for serial output in `setup()`, use a non-blocking timeout: `while (!Serial && millis() < 3000);` so execution continues if no host serial monitor connects.\n\n"
        "## Coding & File Boundaries\n"
        "- **Exact target**: Use the resolved PlatformIO definition and declared framework. Arduino `.ino` sketches require Arduino; other frameworks need matching sources/libraries. Never substitute a family or invent hardware.\n"
        "- **Host and ports**: Windows uses COM ports; Linux/macOS uses native device paths. USB/debug programmer targets may use native transports without a serial port.\n"
        "- **Arduino / ESP32 Code**: Write high-quality, non-blocking Arduino C++ code.\n"
        "- **Libraries**: Use standard Arduino libraries matching the architecture (e.g. `Adafruit_NeoPixel`, `FastLED`, `WiFi`, `BluetoothSerial`, `Wire`, `SPI`).\n"
        "- **Pin Assignments**: Verify GPIO pin compatibility with the current board before assigning pins.\n"
        f"- **File Boundary**: Firmware edits stay strictly in root sketch files (`*.ino`, `*.cpp`, `*.c`, `*.h`, `*.hpp`, `NOTE.txt`) relative to the active project. Never touch `{PROJECT_BUILD_CACHE_DIR}/`, `.pio/`, or other cache/toolchain folders.\n"
    )

    return {"sketch-workflow": workflow, "mcu-sketch-target": target + footer, "serial-monitor-output": serial}


def _is_generated_skill(path: Path, name: str) -> bool:
    """A skill file this app wrote: ours by marker, or an older generated copy of that name."""
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 256 * 1024:
            return False
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return _SKILL_MARKER in text or (f"name: {name}\n" in text and PROJECT_BUILD_CACHE_DIR in text)


def _remove_generated_skills(root: Path, names) -> None:
    """Retire this app's skills from an agent folder whose agent is gone; leave everything else."""
    skills = root / "skills"
    for name in names:
        target = skills / name / "SKILL.md"
        if _is_generated_skill(target, name):
            try:
                ensure_file_writable(target)
                target.unlink()
            except OSError:
                continue
        for folder in (skills / name,):
            try:
                folder.rmdir()          # Only when nothing else is in it.
            except OSError:
                pass
    for folder in (skills, root):
        try:
            folder.rmdir()
        except OSError:
            pass


def _install_sketch_skills(s_dir: Path, *, micropython=False) -> None:
    """Write the sketch skills for every installed coding agent and retire them for the others."""
    skills = _sketch_skills(micropython=micropython)
    standard_skills = ("sketch-workflow", "mcu-sketch-target", "serial-monitor-output")
    installed = _installed_agent_ids()
    wanted = {folder for agent_id, folder in _AGENT_SKILL_FOLDERS if agent_id in installed}
    for folder in dict.fromkeys(folder for _agent_id, folder in _AGENT_SKILL_FOLDERS):
        root = s_dir / folder
        if folder not in wanted:
            _remove_generated_skills(root, standard_skills)
            continue
        try:
            if micropython:
                _remove_generated_skills(root, set(standard_skills) - skills.keys())
            for name, content in skills.items():
                target = root / "skills" / name / "SKILL.md"
                if target.exists() and not _is_generated_skill(target, name):
                    continue        # A skill of the user's own with that name stays.
                target.parent.mkdir(parents=True, exist_ok=True)
                write_generated_text(target, content)
            hide_generated_directory(root)
        except OSError:
            pass
    # Hermes uses one shared skill directory for every open sketch.
    if "hermes" in installed and not micropython:
        try:
            from main.core.ai_agents import isolation
            place = isolation("hermes")
            if place is not None and place.data.is_dir():
                for name, content in skills.items():
                    target = place.data / "skills" / "mcu-flasher" / name / "SKILL.md"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    write_generated_text(target, content)
        except OSError:
            pass


def get_sketch_files_fast(sketch_dir, supported_extensions=None, *, strict=False) -> list[Path]:
    """Perform an optimized, shallow-pruned directory walk over sketch_dir.
    Prunes hidden/internal directories (.pio, .git, build, MCU-FLASHER-SRC, etc.)
    at the directory level BEFORE recursing, avoiding massive disk scan freezes.
    strict=True rejects missing roots and any scan failure instead of returning
    an empty or partial list; ordinary editor listing remains best-effort."""
    if not sketch_dir:
        if strict:
            raise FileNotFoundError("Sketch folder is unavailable")
        return []
    s_dir = Path(sketch_dir)
    if not s_dir.exists():
        if strict:
            raise FileNotFoundError("Sketch folder is unavailable")
        return []

    # SAFETY GUARD: Never treat MCU Flasher application codebase as a sketch!
    if is_application_codebase_dir(s_dir):
        if strict:
            raise ValueError("Application codebase is not a sketch folder")
        return []

    ignored_dir_names = {
        ".git", ".vscode", "env", "node_modules", "__pycache__",
        ".platformio", "build", ".pio", "src", "mcu-flasher-src", "mcu_flasher_src",
        "compiled_builds", "build_artifacts", ".build_artifacts", ".clangd", ".cache", "_temp",
        ".mcu_ai_edits", PROJECT_BUILD_CACHE_DIR, "logs", "installers", "direct", "index_json",
        ".agents", ".github",
        # Deleted files wait here to be restored by hand; they are not project sources.
        "bak",
    }

    results = []
    default_sketch_exts = {".ino", ".cpp", ".c", ".h", ".hpp", ".txt"}
    supp_set = {ext.lower() for ext in supported_extensions} if supported_extensions is not None else default_sketch_exts

    def _walk(current_dir):
        try:
            with os.scandir(current_dir) as entries:
                for entry in entries:
                    name_low = entry.name.lower()
                    if name_low.startswith(".") or name_low in ignored_dir_names or name_low.startswith("mcu-flasher"):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        _walk(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        p = Path(entry.path)
                        if p.suffix.lower() in supp_set:
                            results.append(p)
        except Exception:
            if strict:
                raise
            pass

    _walk(s_dir)
    return results


def get_project_root_source_files(sketch_dir, supported_extensions=None) -> list[Path]:
    """List root-level sketch sources with one directory read.

    ``Path.glob('*.ino')`` repeated for every extension is noticeably slow on
    SMB/UNC shares and can produce inconsistent results when the share briefly
    drops a directory handle.  The compiler only treats root-level sketch
    sources as the Arduino project inputs, so enumerate the directory once.
    A short retry handles transient network-share errors without hiding a real
    missing-project condition.
    """
    if not sketch_dir:
        return []
    root = Path(sketch_dir)
    if not root.is_dir():
        return []
    extensions = {
        str(ext).lower() if str(ext).startswith(".") else f".{str(ext).lower()}"
        for ext in (supported_extensions or (".ino", ".cpp", ".c", ".h", ".hpp", ".txt"))
    }
    attempts = 2 if is_unc_or_network_path(root) else 1
    for attempt in range(attempts):
        try:
            files: list[Path] = []
            with os.scandir(root) as entries:
                for entry in entries:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            if Path(entry.name).suffix.lower() in extensions:
                                files.append(Path(entry.path))
                    except OSError:
                        continue
            return sorted(files, key=lambda path: path.name.lower())
        except OSError:
            if attempt + 1 < attempts:
                time.sleep(0.15)
    return []


def get_mcu_flasher_src_dir(sketch_dir) -> Path:
    """Return dedicated MCU-FLASHER-SRC folder inside sketch_dir for app-generated files,
    ensuring it exists and is marked as a hidden directory on Windows."""
    try:
        mcu_src = _migrate_legacy_project_generated_files(sketch_dir) / "MCU-FLASHER-SRC"
        mcu_src.mkdir(parents=True, exist_ok=True)
        hide_generated_directory(mcu_src)
        return mcu_src
    except Exception:
        return Path(sketch_dir)

def _is_mcu_generated_ide_metadata(path) -> bool:
    """Recognize legacy IDE files by MCU Flasher paths, not filename alone."""
    try:
        path = Path(path)
        if not path.is_file():
            return False
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            text = stream.read(65536).replace("\\", "/").lower()
        return any(marker in text for marker in (
            "generated automatically by mcu flash", "auto-generated by mcu flash",
            PROJECT_BUILD_CACHE_DIR.lower(), "mcu-flasher-src", "mcu_flasher_src",
            ".platformio-mcu-gui", "/.pio/build/mcu_env", "/.pio/build/mcu_flash",
        ))
    except OSError:
        return False


def hide_internal_project_metadata(sketch_dir) -> None:
    """Hide the explicit app-generated allowlist in Windows Explorer.

    User sources and every unrecognized root entry remain visible and
    writable. Unknown names are never inferred to be metadata merely because
    of their extension, preventing the app from hiding user docs, assets,
    configuration, or future source types.
    """
    try:
        s_dir = Path(sketch_dir)
        if not s_dir.exists():
            return

        # Callers that already have the staged cache must still operate on the
        # project root; otherwise instruction files would be nested forever.
        if s_dir.name.lower() == PROJECT_BUILD_CACHE_DIR.lower():
            s_dir = s_dir.parent
        _migrate_legacy_project_generated_files(s_dir)

        try:
            is_codebase_root = s_dir.resolve(strict=False) == SCRIPT_DIR.resolve(strict=False)
        except Exception:
            is_codebase_root = False

        # Older releases could hide the codebase itself through a junction
        # attribute. Repair only these exact directories; do not walk children.
        if is_codebase_root:
            unhide_hidden_attribute(s_dir)
            unhide_hidden_attribute(s_dir / "src")
            unhide_hidden_attribute(s_dir / "src" / "modules")
            unhide_hidden_attribute(s_dir / "platformio.ini")
        
        # Ensure OpenCode ignore files & instructions exist first before anything else
        ensure_hidden_read_first_md(s_dir)

        # Purge any misplaced hardware state files or stale ready signals from root
        try:
            (s_dir / ".mcu_flasher_project_hardware.json").unlink(missing_ok=True)
            (s_dir / "index_json" / ".mcu_flasher_project_hardware.json").unlink(missing_ok=True)
            (s_dir / ".ai_ready_signal").unlink(missing_ok=True)
        except Exception:
            pass

        internal_names = [
            PROJECT_BUILD_CACHE_DIR,
            ".pio", "MCU-FLASHER-SRC", "MCU_FLASHER_SRC",
            "compiled_builds", "build_artifacts", ".build_artifacts",
            ".mcu_gui_cache.json", ".mcu_flash_syntax_errors.json",
            ".mcu_gui_compat_cache.json", ".mcu_flash_tab_order.json",
            ".mcu_flasher_project_hardware.json",
            ".ai_edit_signal", ".ai_ready_signal",
            ".pio_cache", ".mcu_ai_edits", ".opencode", ".agents",
        ]
        if is_codebase_root:
            # The application root is code, not a user sketch. Keep its source
            # tree and PlatformIO file visible while still hiding app caches.
            internal_names = [
                ".pio", "index_json", "compiled_builds", "build_artifacts",
                ".build_artifacts", ".mcu_gui_cache.json",
                ".mcu_flash_syntax_errors.json", ".mcu_gui_compat_cache.json",
                ".mcu_flash_tab_order.json", ".ai_edit_signal", ".pio_cache",
                ".mcu_ai_edits", PROJECT_BUILD_CACHE_DIR, "env", "logs", ".opencode",
                ".agents", "compile_commands.json",
            ]
        for name in internal_names:
            p = s_dir / name
            if p.exists():
                if p.is_dir():
                    hide_generated_directory(p)
                else:
                    hide_hidden_attribute(p)

        # Generic instruction names can also belong to the user. Hide only
        # files carrying the generator's signature, while keeping CLI access.
        for name in (
            ".opencodeignore", "AGENTS.md", "OPENCODE.md", ".ignore",
            "READ-FIRST.md", ".READ-FIRST.md", "SKILL.md", ".SKILL.md",
        ):
            p = s_dir / name
            if _is_mcu_generated_instruction_file(p):
                hide_hidden_attribute(p)

        for name in ("compile_commands.json", ".clangd", "platformio.ini"):
            path = s_dir / name
            if _is_mcu_generated_ide_metadata(path):
                hide_hidden_attribute(path)
        vscode = s_dir / ".vscode"
        if any(_is_mcu_generated_ide_metadata(vscode / name) for name in ("c_cpp_properties.json", "settings.json")):
            hide_generated_directory(vscode)

        # First-use bootstrap sentinels are app-created; keep this shallow.
        for path in s_dir.glob(".pio_bootstrap_first_use_*"):
            if path.is_file():
                hide_hidden_attribute(path)

        # The allowlist is authoritative.  Do not sweep and unhide unknown
        # entries: they may be user-hidden files, private assets, or files
        # created by another tool.  This also prevents a scanner/other process
        # from being needlessly disturbed by attribute churn on user files.
        if is_codebase_root:
            for generated_dir in (
                s_dir / "src" / ".platformio-mcu-gui",
                s_dir / "src" / "_board-frameworks",
                s_dir / "env",
                s_dir / "logs",
                s_dir / "index_json",
            ):
                if generated_dir.is_dir():
                    hide_generated_directory(generated_dir)
            compile_commands = s_dir / "compile_commands.json"
            if compile_commands.is_file():
                hide_hidden_attribute(compile_commands)
    except Exception:
        pass

def heal_platformio_ini_symlinks_and_dirs(ini_path, sketch_dir=None) -> bool:
    """Heal platformio.ini when moved across devices or user accounts.
    Scans for symlink://<path> entries in lib_deps and paths in lib_extra_dirs.
    If a target path does not exist on the current machine (for example, because
    it points to another user's profile), this function re-navigates it to the
    current device's download directory (Libs/<folder>),
    or standard Arduino/PlatformIO library locations using arduino_lib_req helper.
    """
    try:
        p = Path(ini_path)
        if not p.exists() or not p.is_file():
            return False

        ensure_file_writable(p)
        content = p.read_text(encoding="utf-8", errors="replace")
        old_content = content

        try:
            from src.modules.arduino_lib_req import heal_library_path_on_current_device
        except Exception:
            heal_library_path_on_current_device = lambda s: s

        try:
            from main.core.board_catalog import _get_download_dir
            download_dir = _get_download_dir()
        except Exception:
            download_dir = str(Path.home() / "Documents" / "Arduino")
        current_libs_dir = Path(download_dir) / "Libs"
        modified = False

        # 1. Heal symlink:// entries
        def _heal_symlink_match(match):
            nonlocal modified
            full_slug = match.group(0)
            healed = heal_library_path_on_current_device(full_slug)
            if healed != full_slug:
                modified = True
            return healed

        symlink_pattern = re.compile(r'symlink://[^\s\n\r]+', re.IGNORECASE)
        content = symlink_pattern.sub(_heal_symlink_match, content)

        # 2. Heal lib_extra_dirs
        def _heal_extra_dirs_match(match):
            nonlocal modified
            line = match.group(0)
            raw_dirs = match.group(2).strip()

            dir_parts = [d.strip() for d in raw_dirs.split(",") if d.strip()]
            valid_dirs = []
            for d in dir_parts:
                d_obj = Path(d.replace("\\", "/"))
                if d_obj.exists():
                    valid_dirs.append(d_obj.resolve().as_posix())
                else:
                    if current_libs_dir.exists():
                        valid_dirs.append(current_libs_dir.resolve().as_posix())
                        modified = True

            if not valid_dirs and current_libs_dir.exists():
                valid_dirs.append(current_libs_dir.resolve().as_posix())
                modified = True

            if valid_dirs:
                return f"lib_extra_dirs = {', '.join(valid_dirs)}"
            return line

        extra_dirs_pattern = re.compile(r'^(lib_extra_dirs\s*=)(.*)$', re.MULTILINE | re.IGNORECASE)
        content = extra_dirs_pattern.sub(_heal_extra_dirs_match, content)

        if modified or content != old_content:
            _write_ok = False
            for _i in range(6):
                try:
                    ensure_file_writable(p)
                    if _is_mcu_generated_ide_metadata(p):
                        write_generated_text(p, content)
                    else:
                        p.write_text(content, encoding="utf-8")
                    _write_ok = True
                    break
                except Exception:
                    time.sleep(0.15 * (_i + 1))
            if not _write_ok:
                try:
                    _bak = p.with_suffix(p.suffix + ".locked")
                    write_generated_text(_bak, content)
                except Exception:
                    pass
                return False
            if sketch_dir and sketch_dir.exists():
                _healed_stale = any(
                    s.startswith("symlink://") and not Path(s[len("symlink://"):]).exists()
                    for s in symlink_pattern.findall(old_content)
                )
                if _healed_stale:
                    libdeps_dir = get_project_build_cache_root(
                        sketch_dir, create=False
                    ) / ".pio" / "libdeps"
                    if libdeps_dir.exists():
                        robust_rmtree(libdeps_dir)
            return True
        return False
    except Exception:
        return False


def align_sketch_filename_case(folder_path: Path | str) -> list[tuple[Path, Path]]:
    """Ensure sketch (.ino), header (.h/.hpp), and source (.cpp/.c) filenames
    match the exact casing of their parent project directory.

    For example, if folder is 'TestSketch' and the file is 'Testsketch.ino',
    safely renames 'Testsketch.ino' -> 'TestSketch.ino' (and matching .h/.cpp).
    Uses a temporary two-step rename to guarantee Windows NTFS case updates.

    Returns a list of (old_path, new_path) pairs for all renamed files.
    """
    renamed: list[tuple[Path, Path]] = []
    try:
        if not folder_path:
            return renamed
        folder = Path(folder_path)
        if not folder.exists() or not folder.is_dir():
            return renamed

        folder_name = folder.name
        folder_name_lower = folder_name.lower()

        # Check all files directly inside the project root
        try:
            entries = list(folder.iterdir())
        except Exception:
            return renamed

        for f in entries:
            try:
                if not f.is_file():
                    continue

                ext = f.suffix.lower()
                if ext not in (".ino", ".h", ".hpp", ".cpp", ".c"):
                    continue

                stem = f.stem
                # Check if file stem matches folder name case-insensitively but differs in exact case
                if stem.lower() == folder_name_lower and stem != folder_name:
                    target_filename = f"{folder_name}{f.suffix}"
                    target_path = folder / target_filename

                    # If target already exists as a distinct file, don't overwrite
                    if target_path.exists() and target_path.resolve() != f.resolve():
                        continue

                    ensure_file_writable(f)
                    # Use a two-step temporary rename to force Windows NTFS to record the case change
                    temp_name = folder / f"__case_align_{int(time.time() * 1000)}_{f.name}"
                    f.rename(temp_name)
                    temp_name.rename(target_path)
                    renamed.append((f, target_path))
            except Exception:  # noqa: broad-except for resilient fallback
                try:
                    target_filename = f"{folder_name}{f.suffix}"
                    target_path = folder / target_filename
                    f.replace(target_path)
                    renamed.append((f, target_path))
                except Exception:
                    pass
    except Exception:
        pass
    return renamed


__all__ = [
    "AIEditBackupStore",
    "AI_PROJECT_STORAGE_DIR",
    "_TRANSIENT_FILE_LOCK_WINERRORS",
    "_hide_junction",
    "_is_mcu_generated_instruction_file",
    "_legacy_ai_review_state_file",
    "_looks_like_mcu_generated_staged_src",
    "_migrate_legacy_project_generated_files",
    "_set_windows_file_attributes",
    "_unc_share_root",
    "_volume_cache_key_for",
    "align_sketch_filename_case",
    "classify_platformio_failure",
    "detect_global_f_macro_error",
    "ensure_file_writable",
    "ensure_hidden_read_first_md",
    "get_ai_edit_backup_root",
    "get_ai_project_storage_root",
    "get_ai_review_state_file",
    "get_mcu_flasher_src_dir",
    "get_project_build_cache_root",
    "get_project_root_source_files",
    "get_project_temp_file",
    "get_sketch_files_fast",
    "get_volume_info",
    "heal_platformio_ini_symlinks_and_dirs",
    "hide_generated_directory",
    "hide_hidden_attribute",
    "hide_internal_project_metadata",
    "write_generated_text",
    "is_application_codebase_dir",
    "is_drive_hdd",
    "is_nonfatal_pio_clean_report",
    "is_ntfs_path",
    "is_transient_file_lock_error",
    "is_transient_platformio_lock_report",
    "is_unc_or_network_path",
    "is_volume_writable",
    "retry_transient_file_operation",
    "robust_rmtree",
    "unhide_hidden_attribute"
]
