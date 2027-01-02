"""Bounded, user-isolated Firebase cloud sketches and account authentication.

All methods that touch storage or the network belong on a background worker.
Push is explicit and conditional: stale revisions never overwrite another push.
Pull has a recovery copy and only changes linked, root-level source/notes files.
"""
from __future__ import annotations

import base64
import binascii
import concurrent.futures
import concurrent.futures.thread
import contextlib
import functools
import hashlib
import json
import os
import re
import secrets
import stat
import string
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

from main.core.credential_store import (
    CredentialStore, SecureStorageError, user_cloud_directory,
)
from src.modules.offline_runtime import OfflineDependencyError, firebase_network_access
from main.core.cloud_folders import MCU, SIMULATOR, cloud_places, kind_folder
from main.core.file_utils import ORGANIZED_FOLDERS
from main.core.firebase_provider import firebase_configuration, validate_firebase_destination


MAX_FILES = 128
MAX_FILE_BYTES = 1024 * 1024
MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_RESPONSE_BYTES = 24 * 1024 * 1024
MAX_HISTORY_BYTES = 16 * 1024 * 1024
MAX_REVISIONS = 20
MAX_SKETCHES = 100
SOURCE_SUFFIXES = frozenset({".ino", ".cpp", ".c", ".h", ".hpp", ".s", ".py", ".txt"})
LINK_NAME = ".mcu_cloud_link.json"
# A sketch's src/ folder (its other .cpp and .h files) and data/ folder (its Web Bundle for LittleFS)
# travel with it. The published database rules take only flat names that end in a sketch suffix, so
# each such file is kept under one flat name: src/h/Name.h as "src~h~Name.h.txt", data/index.html as
# "data~index.html.txt". A file whose bytes are not UTF-8 text is kept as Base64, marked by ".b64" after
# its folder: "data.b64~logo.png.txt". In a part of the path, "%" is written "%25" and "~" "%7E".
# A Markdown note in the sketch folder itself travels the same way: README.md as "note~README.md.txt".
# So does the MCU Simulator's circuit beside the main sketch: Robot.mcusim as "circuit~Robot.mcusim.txt". An app
# from before the Simulator keeps that name as a plain text file, and sends it back unchanged.
# A whole MCU Simulator project (its circuit and one sketch folder for each board, no sketch of its own) uses the
# same names: sketches/Blink/Blink.ino as "sketches~Blink~Blink.ino.txt". Only the Simulator lists and opens those.
SKETCH_FOLDERS = ("src", "data")
FOLDER_SEPARATOR = "~"
NOTE_SUFFIX = ".md"
CIRCUIT_SUFFIX = ".mcusim"
SIMULATOR_FOLDER = "sketches"
SIMULATOR_PROJECT = "Simulator project"  # Its language in a list.
_ROOT_TOKENS = {"note": NOTE_SUFFIX, "circuit": CIRCUIT_SUFFIX}
_FOLDER_TOKENS = {"src": ("src", False), "data": ("data", False), "src.b64": ("src", True), "data.b64": ("data", True),
                  SIMULATOR_FOLDER: (SIMULATOR_FOLDER, False), SIMULATOR_FOLDER + ".b64": (SIMULATOR_FOLDER, True),
                  "note": ("", False), "note.b64": ("", True), "circuit": ("", False), "circuit.b64": ("", True)}
# Every file in data/ goes to the board; src/ carries what the Arduino IDE and PlatformIO compile there.
SRC_FOLDER_SUFFIXES = frozenset({".ino", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".s", ".txt"})
MAX_FOLDER_DEPTH = 8
MAX_FOLDER_ENTRIES = 4096
MAX_WORKING_FOLDERS = 1024
_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_REVISION_KEY = re.compile(r"^r[1-9][0-9]{0,9}$")
KEYRING_SAVE_WARNING = ("Signed in for this session only. Your login was not saved because the system "
                        "keyring is locked or did not respond. Unlock it, then sign in again to save it.")


class CloudError(RuntimeError):
    """Safe user-facing error; raw HTTP exceptions and credential URLs stay private."""


class CloudConflict(CloudError):
    """The cloud version changed after this local copy was downloaded."""


class CloudDenied(CloudError):
    """The account or the published database rules refused the request."""

    def __init__(self, message: str, *, token: bool = False):
        super().__init__(message)
        self.token = token  # The database refused the sign-in token itself, not the change.


class CloudNameConflict(CloudError):
    """An upload needs an explicit replace or numbered-copy decision."""

    def __init__(self, root, name, matches):
        super().__init__("A cloud sketch with this name already exists. Choose Replace or Save a copy.")
        self.root = str(root)
        self.name = name
        self.matches = [dict(row) for row in matches]


class CloudLocalCopy(CloudError):
    """This computer already holds the cloud sketch and the two differ: open that copy or replace it."""

    def __init__(self, root, sketch_id, name, edited, moved):
        super().__init__("This sketch is already saved on this computer. Open that copy or use the cloud version.")
        self.root, self.sketch_id, self.name = str(root), sketch_id, name
        self.edited, self.moved = bool(edited), bool(moved)


class CloudLocalConflict(CloudError):
    """A local name collision needs a reviewed replacement, never a numbered copy."""

    def __init__(self, root, sketch_id, name, local_state, revision):
        super().__init__("A local sketch project with this name already exists. Choose Replace or Cancel.")
        self.root, self.sketch_id, self.name = str(root), sketch_id, name
        self.local_state, self.revision = local_state, revision


def _sketch_name(value: str) -> str:
    if not isinstance(value, str):
        raise CloudError("Enter a valid sketch name of at most 100 characters.")
    value = value.strip()
    if (not value or len(value.encode("utf-16-le", errors="surrogatepass")) // 2 > 100
            or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value)):
        raise CloudError("Enter a valid sketch name of at most 100 characters.")
    return value


class CloudRecoveryError(CloudError):
    """A failed pull left changed disk sources; old editor models must reload."""

    local_sources_changed = True

    def __init__(self, message: str, *, project_root: Path, recovery_dir: Path):
        super().__init__(message)
        self.project_root = project_root
        self.recovery_dir = recovery_dir


def _safe_id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise CloudError("Cloud returned an invalid account or sketch identifier.")
    return value


def _source_name(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 240:
        raise CloudError("A sketch filename is invalid or too long.")
    if (value != Path(value).name or value.startswith(".") or any(c in value for c in '/\\:\x00<>"|?*')
            or any(ord(c) < 32 for c in value) or value.endswith((".", " "))
            or Path(value).suffix.lower() not in SOURCE_SUFFIXES):
        raise CloudError("Cloud sketches support only safe root source and text-note filenames.")
    if value.split(".", 1)[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                                                *(f"LPT{i}" for i in range(1, 10))}:
        raise CloudError("A sketch filename is reserved on Windows.")
    return value


def _path_part(value: str) -> bool:
    return bool(value) and value not in (".", "..") and not value.startswith(".") and not value.endswith((".", " ")) \
        and not any(c in value for c in '/\\:\x00<>"|?*') and not any(ord(c) < 32 for c in value) \
        and value.split(".", 1)[0].upper() not in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                                                   *(f"LPT{i}" for i in range(1, 10))}


def folder_entry(name: str) -> tuple[str, bool] | None:
    """For the cloud name of a src/ or data/ file: (its path in the sketch, such as "src/h/Name.h", and
    whether its content is Base64). None for a file of the sketch folder itself."""
    if FOLDER_SEPARATOR not in name or not name.endswith(".txt"):
        return None
    token, _, rest = name[:-4].partition(FOLDER_SEPARATOR)
    if token not in _FOLDER_TOKENS:
        return None
    folder, binary = _FOLDER_TOKENS[token]
    parts = [re.sub("%(25|7[Ee])", lambda match: "%" if match.group(1) == "25" else "~", part)
             for part in rest.split(FOLDER_SEPARATOR)]
    if not folder:  # A root Markdown note or circuit.
        if (len(parts) != 1 or not _path_part(parts[0])
                or Path(parts[0]).suffix.lower() != _ROOT_TOKENS[token.removesuffix(".b64")]):
            raise CloudError(f"The cloud sketch file {name} is not a valid Markdown note or circuit name.")
        return parts[0], binary
    if len(parts) > MAX_FOLDER_DEPTH or not all(_path_part(part) for part in parts):
        raise CloudError(f"The cloud sketch file {name} has an invalid {folder} folder path.")
    return "/".join((folder, *parts)), binary


def _folder_name(relative: str, binary: bool) -> str:
    """The flat cloud name of ``relative`` (``src/...`` or ``data/...``); ``binary``: kept as Base64."""
    folder, *parts = relative.split("/")
    if not parts:  # A root Markdown note or circuit: README.md is "note~README.md.txt".
        folder, parts = "circuit" if folder.lower().endswith(CIRCUIT_SUFFIX) else "note", [folder]
    name = (folder + (".b64" if binary else "") + FOLDER_SEPARATOR
            + FOLDER_SEPARATOR.join(part.replace("%", "%25").replace("~", "%7E") for part in parts) + ".txt")
    try:
        return _source_name(name)
    except CloudError:
        raise CloudError(f"{relative} has too long a path or name to save in a cloud sketch.") from None


def _sketch_path(root: Path, name: str) -> Path:
    """Where the cloud file ``name`` lives under the sketch folder ``root``."""
    entry = folder_entry(name)
    return root.joinpath(*entry[0].split("/")) if entry else root / _source_name(name)


def _check_sketch_parents(root: Path, path: Path) -> None:
    """Refuse a src/ or data/ path that runs through a link or a file on its way from ``root``."""
    parent = path.parent
    while parent != root and root in parent.parents:
        if _redirected_directory(parent) or (parent.exists() and not parent.is_dir()):
            raise CloudError("A src or data folder of this sketch is a link or a file. No local files were changed.")
        parent = parent.parent


def _folder_content(relative: str, raw: bytes) -> tuple[str, str]:
    """(cloud name, cloud content) of a src/ or data/ file: UTF-8 text as it is, other bytes as Base64."""
    try:
        return _folder_name(relative, False), raw.decode("utf-8")
    except UnicodeError:
        return _folder_name(relative, True), base64.b64encode(raw).decode("ascii")


APP_INSTRUCTION_NOTES = frozenset({"agents.md"})  # Always the app's, as in the sketch tabs.
_GENERATED_SIGNATURES = (b"Generated automatically by MCU Flash GUI", b"Auto-generated by MCU Flash GUI")


def _app_instruction_note(name: str, item: Path | None = None, raw: bytes | None = None) -> bool:
    """Whether a root Markdown note is an instruction file MCU Flasher writes for the sketch's coding
    assistants (AGENTS.md, or any note carrying its generator's signature). Each computer writes its own,
    so the cloud neither carries nor restores one."""
    if Path(name).name.casefold() in APP_INSTRUCTION_NOTES:
        return True
    if Path(name).suffix.lower() != NOTE_SUFFIX:
        return False
    if raw is None and item is not None:
        try:
            if item.is_symlink() or not item.is_file() or item.stat().st_size > MAX_FILE_BYTES:
                return False
            raw = item.read_bytes()
        except OSError:
            return False
    return raw is not None and any(signature in raw for signature in _GENERATED_SIGNATURES)


def _app_instruction_entry(root: Path, name: str) -> bool:
    """Whether the cloud file ``name`` (as a link lists it) is a root note that is the app's instruction file."""
    try:
        entry = folder_entry(name)
    except CloudError:
        return False
    return bool(entry) and "/" not in entry[0] and _app_instruction_note(entry[0], root / entry[0])


def _is_simulator_project(names) -> bool:
    """Whether cloud names, or the names in a folder, are a Simulator project: a circuit without a root sketch."""
    names = [str(name) for name in names]
    return (any(name.startswith(("circuit~", "circuit.b64~")) or name.lower().endswith(CIRCUIT_SUFFIX) for name in names)
            and not any(FOLDER_SEPARATOR not in name and (name == "main.py" or Path(name).suffix.lower() in
                                                          {".ino", ".cpp", ".c", ".s"}) for name in names))


def _folder_files(folder: Path) -> list[tuple[str, Path]]:
    """(path in the sketch, file) for each src/ and data/ file a cloud sketch carries, and each root .md
    note and .mcusim circuit (its path is just its name). For a Simulator project also its sketches.

    Hidden files and folders stay out, as in the sketch folder itself; a link is refused, never followed.
    """
    found: list[tuple[str, Path]] = []
    for item in sorted(folder.iterdir(), key=lambda path: path.name):
        if item.name.startswith(".") or item.suffix.lower() not in (NOTE_SUFFIX, CIRCUIT_SUFFIX):
            continue
        if _app_instruction_note(item.name, item):
            continue  # MCU Flasher writes AGENTS.md for each computer: it is never a cloud file.
        if _redirected_directory(item) or item.is_symlink():
            raise CloudError(f"{item.name} is a symbolic link. Cloud sketches keep real files only.")
        if item.is_file():
            found.append((item.name, item))
    project = _is_simulator_project(item.name for item in folder.iterdir() if not item.name.startswith("."))
    for top_name in (*SKETCH_FOLDERS, *([SIMULATOR_FOLDER] if project else [])):
        top = folder / top_name
        if not os.path.lexists(top):
            continue
        if _redirected_directory(top):
            raise CloudError(f"The sketch's {top_name} folder cannot be a symbolic link.")
        if not top.is_dir():
            continue
        pending = [(top, (top_name,))]
        entries = 0
        while pending:
            directory, parts = pending.pop()
            for item in sorted(directory.iterdir(), key=lambda path: path.name):
                entries += 1
                if entries > MAX_FOLDER_ENTRIES:
                    raise CloudError(f"The sketch's {top_name} folder holds too many entries for a cloud sketch.")
                if item.name.startswith(".") or top_name == SIMULATOR_FOLDER and (
                        len(parts) == 2 and item.name in ("bak", "build") or _app_instruction_note(item.name, item)):
                    continue
                relative = "/".join((*parts, item.name))
                if _redirected_directory(item):
                    raise CloudError(f"{relative} is a symbolic link. Cloud sketches keep real files only.")
                if item.is_dir():
                    if len(parts) >= MAX_FOLDER_DEPTH:
                        raise CloudError(f"{relative} is nested too deeply for a cloud sketch.")
                    pending.append((item, (*parts, item.name)))
                elif item.is_file() and (top_name != "src" or item.suffix.lower() in SRC_FOLDER_SUFFIXES):
                    found.append((relative, item))
    return found


def _working_folder_name(value: Any) -> str:
    """Keep human-readable sketch names valid on Windows and native Ubuntu."""
    text = str(value or "Sketch")
    text = "".join("_" if ord(char) < 32 or char in '/\\:\x00<>\"|?*' else char for char in text)
    text = re.sub(r"\s+", " ", text).strip(" .") or "Sketch"
    # Leave room for a collision suffix and for native source filenames.
    while len(text.encode("utf-8")) > 120:
        text = text[:-1]
    if text.split(".", 1)[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                                         *(f"LPT{i}" for i in range(1, 10))}:
        text = "Sketch-" + text
    return text


def _io_path(value: Path | str) -> Path:
    """Extend Windows file-operation paths only; keep UI/Linux path identities."""
    path = Path(value)
    if sys.platform != "win32":
        return path
    native = os.path.abspath(os.fspath(path))
    if native.startswith("\\\\?\\"):
        return Path(native)
    return Path("\\\\?\\UNC\\" + native[2:] if native.startswith("\\\\") else "\\\\?\\" + native)


def _redirected_directory(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    if is_junction is not None:
        return is_junction()
    if sys.platform != "win32":
        return False
    # Path.is_junction was added in Python 3.12. Other reparse tags, including
    # cloud placeholders, do not redirect a directory to another local folder.
    try:
        return path.lstat().st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except (OSError, ValueError):
        return False


def _renamed_main(files: dict, old: str, new: str) -> dict:
    """``files`` with the main Arduino sketch, ``<old>.ino``, and its circuit, ``<old>.mcusim``, renamed for the
    sketch ``new``. Other files, and a MicroPython ``main.py``, keep their names."""
    result = {}
    for key, entry in files.items():
        kept = str(entry.get("name", "")) if isinstance(entry, dict) else ""
        circuit = folder_entry(kept) if kept.startswith("circuit") else None
        name = (_source_name(f"{new}.ino") if kept.casefold() == f"{old}.ino".casefold() else
                _folder_name(new + CIRCUIT_SUFFIX, circuit[1])
                if circuit and circuit[0].casefold() == (old + CIRCUIT_SUFFIX).casefold() else None)
        if name:
            key = base64.urlsafe_b64encode(name.encode("utf-8")).decode("ascii").rstrip("=")
            entry = dict(entry, name=name)
        result[key] = entry
    return result


def read_project_link(root: Path | str) -> dict[str, Any] | None:
    path = _io_path(Path(root) / LINK_NAME)
    try:
        if path.is_symlink() or path.stat().st_size > 64 * 1024:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("schema") != 1:
            return None
        _safe_id(value.get("uid"))
        _safe_id(value.get("sketch_id"))
        if type(value.get("revision")) is not int or value["revision"] < 1:
            return None
        names = value.get("files")
        if not isinstance(names, list) or len(names) > MAX_FILES:
            return None
        for name in names:
            _source_name(name)
        if len(set(name.casefold() for name in names)) != len(names):
            return None
        if "name" in value and (not isinstance(value["name"], str) or not value["name"].strip()
                                or len(value["name"]) > 100 or any(ord(c) < 32 for c in value["name"])):
            return None
        return value
    except (OSError, ValueError, TypeError, CloudError):
        return None


def _atomic_json(path: Path, value: Any) -> None:
    path = _io_path(path)
    if path.is_symlink():
        raise CloudError("A linked cloud file cannot be a symbolic link.")
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _stable_read(item: Path) -> bytes:
    """A file's bytes, refused when it changes while being read."""
    if item.stat().st_size > MAX_FILE_BYTES:
        raise CloudError("Cloud sketches allow 128 files and 1 MiB per file.")
    with item.open("rb") as stream:
        before = os.fstat(stream.fileno())
        raw = stream.read(MAX_FILE_BYTES + 1)
        after = os.fstat(stream.fileno())
    if len(raw) > MAX_FILE_BYTES:
        raise CloudError("Cloud sketches allow 128 files and 1 MiB per file.")
    if before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size:
        raise CloudError("A sketch file changed during upload. Save it and try again.")
    return raw


def _root_snapshot(root: Path | str) -> dict[str, dict[str, str]]:
    folder = _io_path(root)
    if folder.is_symlink() or not folder.is_dir():
        raise CloudError("Select a real sketch project folder.")
    result = {}
    total = 0
    seen = set()
    try:
        # One shallow pass. Build inputs, journals, libraries and assets are excluded.
        for item in folder.iterdir():
            if item.name.startswith(".") or item.suffix.lower() not in SOURCE_SUFFIXES:
                continue
            name = _source_name(item.name)
            if item.is_symlink() or not item.is_file():
                raise CloudError("Root sketch sources cannot be symbolic links or directories.")
            if name.casefold() in seen:
                raise CloudError("Sketch filenames must also be distinct on Windows.")
            seen.add(name.casefold())
            if len(result) >= MAX_FILES or item.stat().st_size > MAX_FILE_BYTES:
                raise CloudError("Cloud sketches allow 128 files and 1 MiB per file.")
            with item.open("rb") as stream:
                before = os.fstat(stream.fileno())
                raw = stream.read(MAX_FILE_BYTES + 1)
                after = os.fstat(stream.fileno())
            if len(raw) > MAX_FILE_BYTES or before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size:
                raise CloudError("A sketch file changed during upload. Save it and try again.")
            total += len(raw)
            if total > MAX_SOURCE_BYTES:
                raise CloudError("Cloud sketches allow up to 4 MiB of source and notes.")
            if folder_entry(name) is not None:
                raise CloudError(f"Rename {name}: names that start with src~, data~, note~ or circuit~ stand for "
                                 "files in the src and data folders, Markdown notes and circuits of a cloud sketch.")
            text = raw.decode("utf-8")
            key = base64.urlsafe_b64encode(name.encode("utf-8")).decode("ascii").rstrip("=")
            result[key] = {"name": name, "content": text, "sha256": hashlib.sha256(raw).hexdigest()}
        # The src/ and data/ folders: the sketch's other C/C++ files and its Web Bundle.
        for relative, item in _folder_files(folder):
            if relative.casefold() in seen:
                raise CloudError("Sketch filenames must also be distinct on Windows.")
            seen.add(relative.casefold())
            if len(result) >= MAX_FILES:
                raise CloudError("Cloud sketches allow 128 files, counting those in src and data.")
            raw = _stable_read(item)
            name, text = _folder_content(relative, raw)
            content = text.encode("utf-8")
            if len(content) > MAX_FILE_BYTES:
                raise CloudError(f"{relative} is larger than the 1 MiB a cloud sketch file can hold.")
            total += len(content)
            if total > MAX_SOURCE_BYTES:
                raise CloudError("Cloud sketches allow up to 4 MiB of files, counting src and data.")
            key = base64.urlsafe_b64encode(name.encode("utf-8")).decode("ascii").rstrip("=")
            result[key] = {"name": name, "content": text, "sha256": hashlib.sha256(content).hexdigest()}
    except CloudError:
        raise
    except UnicodeError:
        raise CloudError("Cloud sketch source files must use UTF-8 text encoding.") from None
    except OSError:
        raise CloudError("A sketch source file could not be read. Check folder access and try again.") from None
    if not result:
        raise CloudError("This project has no root sketch sources or text notes to upload.")
    if not _is_simulator_project(entry["name"] for entry in result.values()) and not any(
            (entry["name"] == "main.py" or Path(entry["name"]).suffix.lower() in {".ino", ".cpp", ".c"})
            and entry["content"].strip() for entry in result.values()):
        raise CloudError("A cloud sketch needs a nonempty root sketch source.")
    return result


def _validate_snapshot(value: Any) -> dict[str, bytes]:
    if not isinstance(value, dict) or not value or len(value) > MAX_FILES:
        raise CloudError("The cloud snapshot has an invalid file list.")
    result: dict[str, bytes] = {}
    seen = set()
    total = 0
    for entry in value.values():
        if not isinstance(entry, dict) or not isinstance(entry.get("content"), str):
            raise CloudError("The cloud snapshot contains an invalid source file.")
        name = _source_name(entry.get("name"))
        folder = folder_entry(name)
        path = folder[0] if folder else name
        if path.casefold() in seen:
            raise CloudError("The cloud snapshot contains duplicate filenames.")
        seen.add(path.casefold())
        raw = entry["content"].encode("utf-8")
        total += len(raw)
        if len(raw) > MAX_FILE_BYTES or total > MAX_SOURCE_BYTES:
            raise CloudError("The cloud snapshot exceeds the source size limit.")
        if entry.get("sha256") != hashlib.sha256(raw).hexdigest():
            raise CloudError("Cloud source verification failed. No local files were changed.")
        if folder and folder[1]:
            try:
                raw = base64.b64decode(entry["content"], validate=True)
            except (binascii.Error, ValueError):
                raise CloudError(f"The cloud copy of {path} is damaged. No local files were changed.") from None
        if folder and "/" not in folder[0] and _app_instruction_note(path, raw=raw):
            continue  # An AGENTS.md saved by an older MCU Flasher: this computer writes its own.
        result[name] = raw
    if not _is_simulator_project(result) and not any(
            (name == "main.py" or Path(name).suffix.lower() in {".ino", ".cpp", ".c"}) and raw.strip()
            for name, raw in result.items()):
        raise CloudError("The cloud snapshot has no primary sketch source. No local files were changed.")
    return result


def new_sketch_tag(files: dict) -> str:
    """The hidden sketch ID: ``$MMDDYY\\HHMM!<sketch file holding setup and loop>#<8 random>``.

    Every update gets a new one, so two copies with the same ID hold the same sketch. It is never
    shown, logged or written into the sketch folder.
    """
    entries = [entry for entry in files.values() if isinstance(entry, dict) and isinstance(entry.get("name"), str)]
    names = [entry["name"] for entry in entries]
    main = next((entry["name"] for entry in entries if Path(entry["name"]).suffix.lower() in {".ino", ".cpp", ".c"}
                 and re.search(r"\bsetup\s*\(", entry.get("content") or "")
                 and re.search(r"\bloop\s*\(", entry.get("content") or "")), None)
    # Arduino C: the root .c that defines main().
    main = main or next((entry["name"] for entry in entries if Path(entry["name"]).suffix.lower() == ".c"
                         and FOLDER_SEPARATOR not in entry["name"]
                         and re.search(r"\bint\s+main\s*\(", entry.get("content") or "")), None)
    main = (main or next((name for name in names if name.lower().endswith(".ino")), None)
            or ("main.py" if "main.py" in names else (names[0] if names else "sketch")))
    return (time.strftime("$%m%d%y\\%H%M!") + Path(main).stem.lower() + "#"
            + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(8)))


def _shown(meta: dict) -> dict:
    """Sketch metadata for the window: everything but the hidden sketch ID."""
    return {key: value for key, value in meta.items() if key != "tag"}


def _source_hashes(files: dict) -> dict[str, str]:
    """name -> sha256 of a snapshot: what Auto-Save compares with the saved sources."""
    return {entry.get("name"): entry.get("sha256") for entry in files.values() if isinstance(entry, dict)}


def _edited_at(root: Path | str, files: dict, previous: dict | None) -> int | None:
    """When the newest changed source was saved (ms), or None when no source changed."""
    before = _source_hashes(previous or {})
    changed = [entry["name"] for entry in files.values() if before.get(entry["name"]) != entry["sha256"]]
    if not changed and len(before) == len(files):
        return None
    now = int(time.time() * 1000)
    saved = []
    for name in changed:
        try:
            saved.append(_io_path(_sketch_path(Path(root), name)).stat().st_mtime_ns // 1_000_000)
        except OSError:
            saved.append(now)
    # A removed file has no save time of its own: the change is dated now.
    return max(0, min(max(saved, default=now), now))


def _local_pull_state(root: Path) -> tuple[str, dict[str, bytes]]:
    """Capture bounded saved sources and folder/link identity for a pull prompt."""
    folder = _io_path(root)
    if _redirected_directory(folder) or not folder.is_dir() or any(_redirected_directory(_io_path(p)) for p in root.parents):
        raise CloudError("The existing local project is not a safe sketch folder.")
    identity = folder.stat()
    files: dict[str, bytes] = {}
    seen, total = set(), 0
    try:
        for count, path in enumerate(folder.iterdir()):
            if count >= 4096:
                raise CloudError("The existing project contains too many root entries to inspect safely.")
            if path.name.startswith(".") or path.suffix.lower() not in SOURCE_SUFFIXES:
                continue
            name = _source_name(path.name)
            if path.is_symlink() or not path.is_file() or name.casefold() in seen:
                raise CloudError("The existing project contains unsafe or conflicting source filenames.")
            seen.add(name.casefold())
            if len(files) >= MAX_FILES or path.stat().st_size > MAX_FILE_BYTES:
                raise CloudError("The existing project exceeds the cloud source size limit.")
            with path.open("rb") as stream:
                before = os.fstat(stream.fileno())
                raw = stream.read(MAX_FILE_BYTES + 1)
                after = os.fstat(stream.fileno())
            total += len(raw)
            if len(raw) > MAX_FILE_BYTES or total > MAX_SOURCE_BYTES:
                raise CloudError("The existing project exceeds the cloud source size limit.")
            if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                    after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                raise CloudError("The local project changed while checking it. Try opening it again.")
            files[name] = raw
        for relative, path in _folder_files(folder):
            raw = _stable_read(path)
            name, _ = _folder_content(relative, raw)
            if relative.casefold() in seen or len(files) >= MAX_FILES:
                raise CloudError("The existing project contains unsafe or conflicting source filenames.")
            seen.add(relative.casefold())
            total += len(raw)
            if total > MAX_SOURCE_BYTES:
                raise CloudError("The existing project exceeds the cloud source size limit.")
            files[name] = raw
        link_path = folder / LINK_NAME
        link_bytes = b""
        if link_path.exists() or link_path.is_symlink():
            if not read_project_link(root):
                raise CloudError("The existing local cloud link is damaged. Check the project before replacing it.")
            with link_path.open("rb") as stream:
                link_bytes = stream.read(64 * 1024 + 1)
            if len(link_bytes) > 64 * 1024:
                raise CloudError("The existing local cloud link changed while checking it. Try again.")
        state = {"identity": [identity.st_dev, identity.st_ino],
                 "files": {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()},
                 "link": hashlib.sha256(link_bytes).hexdigest()}
        digest = hashlib.sha256(json.dumps(state, sort_keys=True).encode("utf-8")).hexdigest()
        return digest, files
    except OSError:
        raise CloudError("The existing local sources could not be read safely. Check folder access and try again.") from None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class CloudSketchService:
    def __init__(self, *, credential_store: CredentialStore | None = None, transport=None,
                 data_dir: Path | str | None = None,
                 source_root_provider: Callable[[], Path | str] | None = None):
        self._store = credential_store or CredentialStore()
        self._transport = transport
        self._data_dir = Path(data_dir) if data_dir is not None else user_cloud_directory()
        self._source_root_provider = source_root_provider
        self._lock = threading.RLock()
        self._id_token = ""
        self._refresh_token = ""
        self._uid = ""
        self._email = ""
        self._expires_at = 0.0
        self._remember = False
        self._session_scope = ""
        self._windows_install_pending = sys.platform == "win32" and credential_store is None and data_dir is None

    def _config(self) -> dict:
        cfg = firebase_configuration()
        try:
            validate_firebase_destination(cfg["firebase_database_url"])
        except (ValueError, KeyError):
            raise CloudError("The built-in cloud connection is invalid.") from None
        if self._uid and self._session_scope and self._configuration_scope(cfg) != self._session_scope:
            raise CloudError("The cloud session belongs to another deployment. Sign out and sign in again.")
        return cfg

    @staticmethod
    def _configuration_scope(cfg: dict) -> str:
        # Keep old account records isolated if a future application release
        # changes the built-in deployment identity.
        identity = json.dumps([cfg["firebase_database_url"], cfg["firebase_api_key"],
                               cfg.get("firebase_project_id", "")], separators=(",", ":"))
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def _scope(self) -> str:
        cfg = self._config()
        if self._windows_install_pending:
            # Direct workspace launches also have to establish the copy's identity
            # before reading or writing this deployment's shared Windows vault.
            try:
                prepare_windows_account_credentials(Path(__file__).resolve().parents[2])
            except OSError as error:
                raise SecureStorageError(f"Windows could not initialize Cloud sign-in: {error}") from None
            self._windows_install_pending = False
        return self._configuration_scope(cfg)

    @property
    def configured(self) -> bool:
        try:
            self._config()
            return True
        except (CloudError, SecureStorageError, ValueError):
            return False

    @property
    def configuration_error(self) -> str:
        """Report a damaged built-in deployment separately from account failures."""
        try:
            self._config()
            return ""
        except (CloudError, SecureStorageError, ValueError) as error:
            return str(error)

    @property
    def is_authenticated(self) -> bool:
        return bool(self._uid and self._id_token)

    @property
    def account_id(self) -> str:
        """A short, stable name for the signed-in account on this computer (never the uid itself)."""
        return self._account_folder() if self.is_authenticated else ""

    @functools.cached_property
    def shared(self):
        """The sketches that this account shares by an ID, and those that others share."""
        from main.core.shared_sketches import SharedSketches
        return SharedSketches(self)

    def secret_vault(self, method: str, path: str = "", payload=None):
        """The signed-in account's Cloud Keys: its vault key and the values sealed with it."""
        with self._lock:
            return self._database(method, "secret_vault" + ("/" + path if path else ""), payload)[0]

    @property
    def account_info(self) -> dict:
        return {"uid": self._uid, "email": self._email, "remember_me": self._remember}

    @property
    def secure_storage_status(self) -> tuple[bool, str]:
        return self._store.status

    def saved_login(self) -> dict:
        with self._lock:
            try:
                value = self._store.get("login:" + self._scope()) or {}
                if isinstance(value.get("email"), str) and isinstance(value.get("password"), str):
                    return {"email": value["email"], "password": value["password"]}
                return {}
            except (SecureStorageError, CloudError):
                return {}

    def check_connection(self) -> bool:
        """Probe the configured Firebase endpoint without sending credentials or reading data."""
        try:
            endpoint = self._config()["firebase_database_url"] + "/.json?shallow=true"
            host = validate_firebase_destination(endpoint)
        except SecureStorageError:
            return False
        except (CloudError, ValueError):
            endpoint = "https://identitytoolkit.googleapis.com/"
            host = validate_firebase_destination(endpoint)
        request = urllib.request.Request(endpoint, headers={"Accept": "application/json"}, method="HEAD")
        try:
            with firebase_network_access(host):
                if self._transport:
                    self._transport(request, timeout=5.0, max_bytes=0)
                else:
                    opener = urllib.request.build_opener(_NoRedirect())
                    with opener.open(request, timeout=5.0):
                        pass
            return True
        except urllib.error.HTTPError as error:
            # Access-controlled endpoints still prove reachability. Redirects,
            # missing databases and server failures must not appear healthy.
            error.close()
            return error.code in (401, 403, 405)
        except Exception:
            return False

    def _request(self, method: str, url: str, payload=None, *, headers=None, form=False) -> tuple[Any, dict]:
        try:
            host = validate_firebase_destination(url)
        except ValueError as error:
            raise CloudError(str(error)) from None
        request_headers = {"Accept": "application/json", **(headers or {})}
        data = None
        if payload is not None:
            data = (urllib.parse.urlencode(payload).encode("utf-8") if form else
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if len(data) > MAX_RESPONSE_BYTES:
                raise CloudError("The cloud request exceeds the size limit.")
            request_headers["Content-Type"] = ("application/x-www-form-urlencoded" if form else "application/json")
        request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
        try:
            with firebase_network_access(host):
                if self._transport:
                    return self._transport(request, timeout=12.0, max_bytes=MAX_RESPONSE_BYTES)
                opener = urllib.request.build_opener(_NoRedirect())
                with opener.open(request, timeout=12.0) as response:
                    chunks = []
                    size = 0
                    started = time.monotonic()
                    while True:
                        if time.monotonic() - started > 30:
                            raise CloudError("The cloud response took too long. Try again later.")
                        chunk = response.read1(min(65536, MAX_RESPONSE_BYTES + 1 - size))
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_RESPONSE_BYTES:
                            raise CloudError("The cloud response exceeds the size limit.")
                        chunks.append(chunk)
                    raw = b"".join(chunks)
                    return json.loads(raw.decode("utf-8")), dict(response.headers.items())
        except CloudError:
            raise
        except OfflineDependencyError:
            raise CloudError("Could not reach cloud service. Check your internet connection and try again.") from None
        except urllib.error.HTTPError as error:
            status = error.code
            try:
                body = json.loads(error.read(8192).decode("utf-8"))
                detail = body.get("error", {})
                # Identity Toolkit nests a message; the Realtime Database sends its reason as the value.
                code = detail.get("message", "") if isinstance(detail, dict) else str(detail)
                code = code.split(" : ", 1)[0]
            except (ValueError, UnicodeError, AttributeError):
                code = ""
            finally:
                error.close()
            if status == 412:
                raise CloudConflict("This cloud sketch changed. Pull the latest version before pushing again.") from None
            messages = {
                "EMAIL_EXISTS": "An account already uses this email address.",
                "INVALID_EMAIL": "Enter a valid email address.",
                "WEAK_PASSWORD": "Use a stronger password with at least six characters.",
                "INVALID_LOGIN_CREDENTIALS": "The email or password is incorrect.",
                "EMAIL_NOT_FOUND": "The email or password is incorrect.",
                "INVALID_PASSWORD": "The email or password is incorrect.",
                "USER_DISABLED": "This account has been disabled.",
                "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many sign-in attempts. Try again later.",
                "OPERATION_NOT_ALLOWED": "Email/password accounts are not enabled for this service.",
                "CREDENTIAL_TOO_OLD_LOGIN_AGAIN": "Sign in again before deleting your account.",
                "INVALID_REFRESH_TOKEN": "Your saved session expired. Sign in again.",
                "TOKEN_EXPIRED": "Your saved session expired. Sign in again.",
                "USER_NOT_FOUND": "Your saved account is unavailable. Sign in again.",
            }
            if code in messages:
                raise CloudError(messages[code]) from None
            if status in (401, 403):
                reason = code.casefold()
                if "token" in reason or reason == "unauthorized request.":
                    raise CloudDenied("Your cloud session expired. Sign in again.", token=True) from None
                if reason == "permission denied":
                    raise CloudDenied("Cloud service denied access: its database rules refused this change.") from None
                raise CloudDenied("Cloud service denied access. Please check your account.") from None
            if status == 400:
                raise CloudError("Cloud service rejected this request. Please check your account details and try again.") from None
            raise CloudError("The cloud service is unavailable. Try again later.") from None
        except (OSError, ValueError, TypeError):
            raise CloudError("Could not reach the cloud service. Check internet access and try again.") from None

    def _auth_request(self, operation: str, payload: dict) -> Any:
        key = urllib.parse.quote(str(self._config()["firebase_api_key"]), safe="")
        value, _ = self._request("POST", f"https://identitytoolkit.googleapis.com/v1/accounts:{operation}?key={key}", payload)
        return value

    def _session(self, value: Any, *, expected_uid: str | None = None) -> None:
        if not isinstance(value, dict):
            raise CloudError("Cloud service returned an incomplete sign-in response.")
        token = value.get("idToken", value.get("id_token"))
        refresh = value.get("refreshToken", value.get("refresh_token"))
        uid = value.get("localId", value.get("user_id"))
        if not isinstance(token, str) or not token or not isinstance(refresh, str) or not refresh:
            raise CloudError("Cloud service returned an incomplete sign-in response.")
        uid = _safe_id(uid)
        if expected_uid and uid != expected_uid:
            raise CloudError("Cloud service returned a different account. Sign in again.")
        try:
            lifetime = max(1, min(int(value.get("expiresIn", value.get("expires_in", 3600))), 3600))
        except (ValueError, TypeError):
            raise CloudError("Cloud service returned an invalid session lifetime.") from None
        self._id_token, self._refresh_token, self._uid = token, refresh, uid
        self._email = value.get("email", self._email) or self._email
        # Wall-clock time: a monotonic clock may stand still while the computer sleeps.
        self._expires_at = time.time() + lifetime

    def _clear_session(self) -> None:
        self._id_token = self._refresh_token = self._uid = self._email = ""
        self._expires_at = 0.0
        self._remember = False
        self._session_scope = ""

    def _persist_session(self) -> None:
        if self._remember:
            scope = self._scope()
            self._mark_credentials_persisted(scope)
            self._store.set("session:" + scope, {
                "uid": self._uid, "email": self._email, "refresh_token": self._refresh_token,
            })

    def _credential_marker(self, scope: str) -> Path:
        return self._data_dir / (".credential-store-" + scope)

    def _has_persisted_credentials(self, scope: str) -> bool:
        marker = self._credential_marker(scope)
        try:
            return os.path.lexists(marker)
        except OSError:
            # An unreadable marker is treated as prior credential use.
            return True

    def _mark_credentials_persisted(self, scope: str) -> None:
        marker = self._credential_marker(scope)
        try:
            self._data_dir.mkdir(parents=True, exist_ok=True)
            if marker.is_symlink():
                raise OSError("linked marker")
            if not marker.exists():
                descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(descriptor)
        except OSError:
            raise SecureStorageError("Could not record secure credential use outside the application folder.") from None

    def _clear_credentials_marker(self, scope: str) -> None:
        marker = self._credential_marker(scope)
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            # A stale marker only prevents unsafe temporary sign-in if the vault
            # later becomes unavailable; it contains no credential material.
            pass

    def _save_after_sign_in(self, scope, password, save_login, remember_me, secure_storage) -> dict:
        """Store what the person asked for; a vault that cannot save keeps this session only."""
        try:
            if save_login:
                self._mark_credentials_persisted(scope)
                self._store.set("login:" + scope, {"email": self._email, "password": password})
            elif secure_storage:
                self._store.delete("login:" + scope)
            if not (save_login or remember_me) and secure_storage:
                self._clear_credentials_marker(scope)
            self._persist_session()
        except SecureStorageError:
            if not (save_login or remember_me):
                raise
            # The account accepted the password and only the vault write failed
            # (a locked or stuck desktop keyring). Nothing is stored: the
            # sign-in lasts for this session and the panel says so.
            self._remember = False
            return dict(self.account_info, storage_warning=KEYRING_SAVE_WARNING)
        return self.account_info

    def sign_in(self, email: str, password: str, *, save_login=False, remember_me=False) -> dict:
        with self._lock:
            self._clear_session()
            clean_email = (email or "").strip()
            if not clean_email or not isinstance(password, str) or not password:
                raise CloudError("Enter your email and password.")
            try:
                scope = self._scope()
                secure_storage = bool(self._store.status[0])
                if (save_login or remember_me) and not secure_storage:
                    raise SecureStorageError(self._store.status[1])
                if secure_storage:
                    # Never authenticate over an old remembered session. A locked
                    # vault is a visible failure even when the new session is
                    # intended to be temporary.
                    self._store.delete("session:" + scope)
                elif self._has_persisted_credentials(scope):
                    raise SecureStorageError(
                        "Secure credential storage is unavailable, and this provider has saved credentials "
                        "that cannot be cleared. Unlock or restore the OS credential vault, then try again."
                    )
                value = self._auth_request("signInWithPassword", {
                    "email": clean_email, "password": password, "returnSecureToken": True,
                })
                self._email = clean_email
                self._session(value)
                self._session_scope = scope
                self._remember = bool(remember_me)
                result = self._save_after_sign_in(scope, password, save_login, remember_me, secure_storage)
                self._sync_secret_keys()
                return result
            except SecureStorageError as error:
                self._clear_session()
                raise CloudError(str(error)) from None
            except Exception:
                self._clear_session()
                raise

    def create_account(self, email: str, password: str, *, save_login=False, remember_me=False) -> dict:
        with self._lock:
            self._clear_session()
            clean_email = (email or "").strip()
            if not clean_email or not isinstance(password, str) or len(password) < 6:
                raise CloudError("Enter an email and a password with at least six characters.")
            scope = self._scope()
            secure_storage = bool(self._store.status[0])
            if (save_login or remember_me) and not secure_storage:
                raise CloudError(self._store.status[1])
            try:
                if secure_storage:
                    self._store.delete("session:" + scope)
                elif self._has_persisted_credentials(scope):
                    raise SecureStorageError(
                        "Secure credential storage is unavailable, and this provider has saved credentials "
                        "that cannot be cleared. Unlock or restore the OS credential vault, then try again."
                    )
            except SecureStorageError as error:
                raise CloudError(str(error)) from None
            value = self._auth_request("signUp", {"email": clean_email, "password": password, "returnSecureToken": True})
            self._email = clean_email
            self._session(value)
            self._session_scope = scope
            self._remember = bool(remember_me)
            try:
                result = self._save_after_sign_in(scope, password, save_login, remember_me, secure_storage)
            except SecureStorageError:
                self._clear_session()
                raise CloudError("Account created, but secure credential cleanup or saving failed. "
                                 "Unlock your OS keyring and sign in again.") from None
            self._sync_secret_keys()
            return result

    def _sync_secret_keys(self) -> None:
        """Copy the account's Cloud Keys to this computer for its builds; signing in never fails on it:
        Secret Keys shows the reason when opened, and a build names the key it cannot find."""
        from main.core import secret_keys
        try:
            secret_keys.refresh_cloud(self)
        except Exception:
            with contextlib.suppress(OSError):
                secret_keys.forget_cloud()  # Never an earlier account's keys.

    def _refresh(self) -> None:
        if not self._refresh_token or not self._uid:
            raise CloudError("Sign in to your cloud account first.")
        key = urllib.parse.quote(str(self._config()["firebase_api_key"]), safe="")
        try:
            value, _ = self._request("POST", f"https://securetoken.googleapis.com/v1/token?key={key}",
                                     {"grant_type": "refresh_token", "refresh_token": self._refresh_token}, form=True)
            self._session(value, expected_uid=self._uid)
            self._persist_session()
        except SecureStorageError as error:
            self._clear_session()
            raise CloudError(str(error)) from None
        except CloudError:
            # Do not silently re-send a request or revive a failed session.
            self._clear_session()
            raise

    def restore_session(self) -> bool:
        with self._lock:
            self._clear_session()
            try:
                scope = self._scope()
                value = self._store.get("session:" + scope)
                if not value:
                    return False
                self._uid = _safe_id(value.get("uid"))
                self._session_scope = scope
                self._email = value.get("email", "")
                self._refresh_token = value.get("refresh_token", "")
                if not isinstance(self._refresh_token, str) or not self._refresh_token:
                    raise CloudError("Your saved session is incomplete. Sign in again.")
                self._remember = True
                self._refresh()
                self._sync_secret_keys()
                return True
            except SecureStorageError as error:
                self._clear_session()
                raise CloudError(str(error)) from None
            except Exception:
                self._clear_session()
                raise

    def sign_out(self, *, forget_saved=False) -> None:
        from main.core.secret_keys import forget_cloud
        forget_cloud()  # The account's Cloud Keys leave this computer with it.
        with self._lock:
            scope = self._session_scope
            if not scope:
                try:
                    scope = self._scope()
                except CloudError:
                    scope = ""
            self._clear_session()
            try:
                if scope:
                    self._store.delete("session:" + scope)
                    if forget_saved:
                        self._store.delete("login:" + scope)
                    if forget_saved or not self._store.get("login:" + scope):
                        self._clear_credentials_marker(scope)
            except SecureStorageError as error:
                raise CloudError(str(error)) from None

    def _database(self, method: str, path: str, payload=None, *, headers=None, query=None):
        """A request below the signed-in account's own part of the database."""
        return self._cloud(method, "users/" + _safe_id(self._uid) + "/" + path if self._uid else "", payload,
                           headers=headers, query=query)

    def _cloud(self, method: str, path: str, payload=None, *, headers=None, query=None):
        """A signed-in request at ``path`` from the top of the database, where the published rules decide."""
        if not self.is_authenticated:
            raise CloudError("Sign in to your cloud account first.")
        for attempt in range(2):
            if attempt or self._expires_at <= time.time() + 60:
                self._refresh()
            cfg = self._config()
            params = {"auth": self._id_token, **(query or {})}
            url = cfg["firebase_database_url"] + "/" + path + ".json?"
            try:
                return self._request(method, url + urllib.parse.urlencode(params), payload, headers=headers)
            except CloudDenied as denied:
                # A token the database already considers expired gets one fresh token.
                if attempt or not denied.token:
                    raise

    def delete_account(self, password: str) -> None:
        with self._lock:
            if not self.is_authenticated or not password:
                raise CloudError("Enter your current password to delete this account.")
            uid, email = self._uid, self._email
            value = self._auth_request("signInWithPassword", {"email": email, "password": password, "returnSecureToken": True})
            self._session(value, expected_uid=uid)
            # Cloud sketches are deleted while the fresh credential still authorizes
            # access. If Auth deletion fails, report the partial outcome accurately.
            self.shared.stop_sketch()
            self._database("DELETE", "cloud_sketches")
            self._database("DELETE", "secret_vault")
            try:
                self._auth_request("delete", {"idToken": self._id_token})
            except CloudError:
                raise CloudError("Cloud sketches were deleted, but account deletion did not finish. "
                                 "Sign in and retry deleting the account.") from None
            try:
                self.sign_out(forget_saved=True)
            except CloudError:
                raise CloudError("Account deleted. The OS keyring could not forget saved credentials; "
                                 "remove MCU Flasher cloud entries from the keyring.") from None

    def verify_account_password(self, password: str) -> bool:
        """Whether this is the signed-in account's own password (online). The session is left as it is."""
        with self._lock:
            if not self.is_authenticated or not password:
                return False
            try:
                value = self._auth_request("signInWithPassword", {"email": self._email, "password": password,
                                                                  "returnSecureToken": True})
            except CloudError as error:
                if str(error) == "The email or password is incorrect.":
                    return False
                raise
            return isinstance(value, dict) and _safe_id(value.get("localId")) == self._uid

    def send_password_reset(self, email: str) -> None:
        """Email a password-reset link; the answer never tells whether an account uses the address."""
        with self._lock:
            clean_email = (email or "").strip()
            if not clean_email:
                raise CloudError("Enter your email address.")
            try:
                self._auth_request("sendOobCode", {"requestType": "PASSWORD_RESET", "email": clean_email})
            except CloudError as error:
                if str(error) != "The email or password is incorrect.":  # EMAIL_NOT_FOUND stays private
                    raise

    def change_password(self, current: str, new: str) -> None:
        """Confirm the current password, set the new one and keep this sign-in (and a saved login) working."""
        with self._lock:
            if not self.is_authenticated or not current:
                raise CloudError("Enter your current password.")
            if not isinstance(new, str) or len(new) < 6:
                raise CloudError("Use a new password with at least six characters.")
            uid, email = self._uid, self._email
            value = self._auth_request("signInWithPassword", {"email": email, "password": current, "returnSecureToken": True})
            self._session(value, expected_uid=uid)
            # The change revokes older refresh tokens; the answer carries this session's new ones.
            value = self._auth_request("update", {"idToken": self._id_token, "password": new, "returnSecureToken": True})
            self._session(value, expected_uid=uid)
            try:
                scope = self._session_scope or self._scope()
                saved = self._store.get("login:" + scope) or {}
                if str(saved.get("email", "")).casefold() == email.casefold():
                    self._store.set("login:" + scope, {"email": saved["email"], "password": new})
                self._persist_session()
            except SecureStorageError:
                raise CloudError("Password changed. The OS keyring could not update your saved login; "
                                 "sign in with the new password.") from None

    def _meta(self, sketch_id: str) -> dict:
        value, _ = self._database("GET", "cloud_sketches/" + _safe_id(sketch_id) + "/meta")
        if not isinstance(value, dict) or value.get("id") != sketch_id or value.get("owner_uid") != self._uid:
            raise CloudError("This cloud sketch is unavailable for your account.")
        if type(value.get("revision")) is not int or not 1 <= value["revision"] <= 1000000000:
            raise CloudError("The cloud sketch revision is invalid.")
        return value

    def _list_row(self, sketch_id: str) -> dict:
        meta = self._meta(sketch_id)
        try:
            keys, _ = self._database("GET", f"cloud_sketches/{sketch_id}/versions/r{meta['revision']}/files",
                                     query={"shallow": "true"})
        except CloudError:
            return meta
        names = []
        if isinstance(keys, dict):
            for key in keys:
                padded = key + "=" * (-len(key) % 4)
                try:
                    names.append(base64.b64decode(padded, altchars=b"-_", validate=True).decode("utf-8"))
                except ValueError:
                    continue
        roots = [name[:-4] if name.endswith(".txt") and Path(name[:-4]).suffix else name
                 for name in names if FOLDER_SEPARATOR not in name]
        inos = any(name.lower().endswith(".ino") for name in roots)
        language = (SIMULATOR_PROJECT if _is_simulator_project(
                        [*roots, *(name for name in names if name.startswith("circuit"))])
                    else "MicroPython" if "main.py" in roots and not inos
                    else "PLC" if not inos and any(name.endswith(".S") for name in roots)
                    else "Standard Arduino")
        return dict(meta, language=language)

    def list_sketches(self, *, languages=True, simulator=False) -> list[dict]:
        """The account's cloud sketches, newest first. ``simulator`` adds the Simulator's projects, which MCU Flasher
        cannot open; without ``languages`` every row comes, and none says what it is."""
        with self._lock:
            value, _ = self._database("GET", "cloud_sketches", query={"shallow": "true"})
            if value is None:
                return []
            if not isinstance(value, dict) or len(value) > MAX_SKETCHES:
                raise CloudError("This account exceeds the supported 100 cloud sketches.")
            ids = [_safe_id(key) for key in value]
            # An owned, finite pool reads metadata and shallow file names only; it never
            # downloads sources or history just to show the project selector.
            with concurrent.futures.thread.ThreadPoolExecutor(max_workers=2, thread_name_prefix="cloud-list") as pool:
                rows = [_shown(row) for row in pool.map(self._list_row if languages else self._meta, ids)
                        if simulator or row.get("language") != SIMULATOR_PROJECT]
            return sorted(rows, key=lambda row: row.get("updated_at", 0), reverse=True)

    def sketch(self, sketch_id: str) -> dict:
        """One cloud sketch as list_sketches shows it, without reading the whole list."""
        with self._lock:
            return _shown(self._meta(_safe_id(sketch_id)))

    def _record(self, sketch_id: str) -> tuple[dict, str]:
        value, headers = self._database("GET", "cloud_sketches/" + _safe_id(sketch_id),
                                         headers={"X-Firebase-ETag": "true"})
        etag = next((str(v) for k, v in headers.items() if k.lower() == "etag"), "")
        if not etag:
            raise CloudError("Cloud service did not provide a revision guard. No cloud files were changed.")
        if not isinstance(value, dict) or value.get("schema") != 1:
            raise CloudError("This cloud sketch is unavailable or uses an unsupported format.")
        meta = value.get("meta", {})
        if not isinstance(meta, dict) or meta.get("id") != sketch_id or meta.get("owner_uid") != self._uid:
            raise CloudError("This cloud sketch is unavailable for your account.")
        revision = meta.get("revision")
        if type(revision) is not int or not 1 <= revision <= 1000000000:
            raise CloudError("The cloud sketch revision is invalid.")
        versions = value.get("versions")
        if not isinstance(versions, dict) or not versions or len(versions) > MAX_REVISIONS:
            raise CloudError("The cloud sketch version history is invalid.")
        if "r" + str(revision) not in versions:
            raise CloudError("The cloud sketch current revision is missing.")
        for key, entry in versions.items():
            if (not isinstance(key, str) or not _REVISION_KEY.fullmatch(key)
                    or not isinstance(entry, dict) or type(entry.get("revision")) is not int
                    or entry.get("revision") != int(key[1:])
                    or not isinstance(entry.get("files"), dict)):
                raise CloudError("The cloud sketch version history is invalid.")
        return value, etag

    def _cloud_source_root(self) -> Path:
        if self._source_root_provider is None:
            # Read the same configured source/download location used by Boards
            # and Libs; a copied settings path is normalized by this helper.
            from main.core.board_catalog import _get_download_dir
            source_root = _get_download_dir()
        else:
            source_root = self._source_root_provider()
        root = Path(os.path.abspath(os.path.expanduser(os.path.expandvars(os.fspath(source_root))))) / "Cloud"
        if _io_path(root).is_symlink() or any(_io_path(parent).is_symlink() for parent in root.parents):
            raise CloudError("The cloud sketch location cannot use symbolic links.")
        return root

    @staticmethod
    def _cloud_entries(places):
        """(folder, entry) for everything directly in each of ``places``."""
        for place in places:
            for count, item in enumerate(_io_path(place).iterdir()):
                if count >= MAX_WORKING_FOLDERS:
                    raise CloudError("The Cloud folder contains too many entries to inspect safely.")
                yield place, item

    def _owns_working_link(self, value: dict | None, sketch_id: str, *, scope: str | None = None) -> bool:
        return bool(value and value["uid"] == self._uid and value["sketch_id"] == sketch_id
                    and value.get("provider") == (scope if scope is not None else self._scope()))

    def _copy_existing_working_sources(self, original: Path, destination: Path, sketch_id: str) -> None:
        """Copy saved edits to the new location; retain the old project/journals."""
        source = _io_path(original)
        if source.is_symlink() or any(_io_path(parent).is_symlink() for parent in original.parents):
            raise CloudError("An existing cloud folder cannot use symbolic links.")
        old_link = read_project_link(original)
        if not self._owns_working_link(old_link, sketch_id):
            raise CloudError("The existing cloud copy no longer belongs to this account.")
        source_identity = source.stat()
        target = _io_path(destination)
        target_identity = target.stat()
        link_bytes = (source / LINK_NAME).read_bytes()
        # Build caches, AI journals and unknown assets remain in the original
        # copy. Do not traverse, move, rename, delete or recreate those trees.
        def source_snapshot():
            files: dict[str, bytes] = {}
            seen = set()
            total = 0
            for path in source.iterdir():
                if path.name.startswith(".") or path.suffix.lower() not in SOURCE_SUFFIXES:
                    continue
                name = _source_name(path.name)
                if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
                    raise CloudError("An existing cloud source cannot be safely copied to the new location.")
                with path.open("rb") as stream:
                    content = stream.read(MAX_FILE_BYTES + 1)
                total += len(content)
                if len(files) >= MAX_FILES or len(content) > MAX_FILE_BYTES or total > MAX_SOURCE_BYTES:
                    raise CloudError("The existing cloud copy exceeds the source size limit.")
                if name.casefold() in seen:
                    raise CloudError("The existing cloud copy contains conflicting filenames.")
                seen.add(name.casefold())
                files[name] = content
            for relative, path in _folder_files(source):
                content = _stable_read(path)
                total += len(content)
                if len(files) >= MAX_FILES or total > MAX_SOURCE_BYTES:
                    raise CloudError("The existing cloud copy exceeds the source size limit.")
                files[_folder_content(relative, content)[0]] = content
            return files

        files = source_snapshot()
        created: dict[str, tuple[bytes, tuple[int, int]]] = {}
        try:
            for name, content in files.items():
                _sketch_path(target, name).parent.mkdir(parents=True, exist_ok=True)
                with _sketch_path(target, name).open("xb") as stream:
                    identity = os.fstat(stream.fileno())
                    created[name] = content, (identity.st_dev, identity.st_ino)
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
            current_source = source.stat()
            current_target = target.stat()
            if (source.is_symlink() or target.is_symlink()
                    or any(_io_path(parent).is_symlink() for parent in (*original.parents, *destination.parents))
                    or (source_identity.st_dev, source_identity.st_ino) != (current_source.st_dev, current_source.st_ino)
                    or (target_identity.st_dev, target_identity.st_ino) != (current_target.st_dev, current_target.st_ino)
                    or (source / LINK_NAME).is_symlink() or (source / LINK_NAME).read_bytes() != link_bytes
                    or source_snapshot() != files):
                raise CloudError("The existing cloud sources changed while copying. The original folder was preserved.")
            for name, (content, identity) in created.items():
                path = _sketch_path(target, name) if name != LINK_NAME else target / name
                current = path.stat()
                if path.is_symlink() or (current.st_dev, current.st_ino) != identity or path.read_bytes() != content:
                    raise CloudError("The new cloud folder changed while copying. Existing files were preserved.")
            with (target / LINK_NAME).open("xb") as stream:
                identity = os.fstat(stream.fileno())
                created[LINK_NAME] = link_bytes, (identity.st_dev, identity.st_ino)
                stream.write(link_bytes)
                stream.flush()
                os.fsync(stream.fileno())
        except (OSError, CloudError):
            # Only remove byte-identical files created by this attempt. Never
            # delete another process's replacement or any changed user content.
            for name, (content, identity) in created.items():
                try:
                    path = _sketch_path(target, name) if name != LINK_NAME else target / name
                    current = path.stat()
                    if (not path.is_symlink() and (current.st_dev, current.st_ino) == identity
                            and current.st_size == len(content) and path.read_bytes() == content):
                        path.unlink()
                except OSError:
                    pass
            raise

    def working_directory(self, sketch_id: str, sketch_name: str | None = None, *, is_project_open=None,
                          simulator: bool | None = None) -> Path:
        """Resolve an account-owned, readable Cloud folder without pulling edits. A new one goes to Cloud/MCU, or
        with ``simulator`` to Cloud/SIMULATOR; one from before those folders is used where it lies."""
        with self._lock:
            if not self._uid:
                raise CloudError("Sign in to your cloud account first.")
            sketch_id = _safe_id(sketch_id)
            scope = self._scope()
            root = self._cloud_source_root()
            _io_path(root).mkdir(parents=True, exist_ok=True)
            places = cloud_places(root)
            location_file = self._data_dir / "locations" / scope[:16] / self._account_folder() / (sketch_id + ".json")
            previous: Path | None = None
            preferred_name: str | None = None
            try:
                stored = _io_path(location_file)
                if not stored.is_symlink() and stored.stat().st_size <= 16 * 1024:
                    value = json.loads(stored.read_text(encoding="utf-8"))
                    if (isinstance(value, dict) and value.get("schema") == 1
                            and isinstance(value.get("path"), str) and isinstance(value.get("folder"), str)
                            and value["folder"] == Path(value["folder"]).name
                            and len(value["folder"].encode("utf-8")) <= 150):
                        mapped = Path(value["path"])
                        safe_mapped = (mapped.is_absolute() and not _io_path(mapped).is_symlink()
                                       and not any(_io_path(parent).is_symlink() for parent in mapped.parents))
                        if safe_mapped and self._owns_working_link(read_project_link(mapped), sketch_id, scope=scope):
                            previous = mapped
                            preferred_name = _working_folder_name(value["folder"])
                            if mapped.parent in places:
                                return mapped
                        elif safe_mapped and mapped.parent in places and mapped.name == value["folder"]:
                            # A reserved empty folder can be reused after a failed
                            # first download; unknown material is never overwritten.
                            if _io_path(mapped).is_dir() and not any(_io_path(mapped).iterdir()):
                                return mapped
            except (OSError, ValueError, TypeError):
                pass
            if previous is None:
                legacy = self._data_dir / "projects" / scope[:16] / self._account_folder() / sketch_id
                if self._owns_working_link(read_project_link(legacy), sketch_id, scope=scope):
                    previous = legacy
            if previous is not None and is_project_open is not None and is_project_open(previous):
                # A location change must not create a second workspace beside
                # an open legacy copy whose dirty buffers still own that folder.
                return previous
            for place, item in self._cloud_entries(places):
                candidate = place / item.name
                if item.is_dir() and not item.is_symlink() and self._owns_working_link(read_project_link(candidate), sketch_id, scope=scope):
                    _io_path(location_file.parent).mkdir(parents=True, exist_ok=True)
                    _atomic_json(location_file, {"schema": 1, "folder": candidate.name, "path": str(candidate)})
                    return candidate
            if sketch_name is None:
                old = read_project_link(previous) if previous is not None else None
                sketch_name = old.get("name") if old else self._meta(sketch_id).get("name")
            if simulator is None:
                old = read_project_link(previous) if previous is not None else None
                simulator = (_is_simulator_project(old["files"]) if old else
                             self._list_row(sketch_id).get("language") == SIMULATOR_PROJECT)
            before, root = root, kind_folder(root, SIMULATOR if simulator else MCU)
            # A project that still lies beside the two folders takes its name too: never a second one without asking.
            folders = {item.name.casefold(): place / item.name for place, item in self._cloud_entries((before, root))
                       if place == root or place / item.name not in places}
            name = preferred_name or _working_folder_name(sketch_name)
            for _attempt in range(2):
                folder = name
                if folder.casefold() in folders:
                    occupied = folders[folder.casefold()]
                    link = read_project_link(occupied)
                    if link and (link["uid"] != self._uid or link.get("provider") != scope):
                        raise CloudError("A local project with this name belongs to another cloud account. Rename the cloud sketch before opening it.")
                    state, _ = _local_pull_state(occupied)
                    meta = self._meta(sketch_id)
                    raise CloudLocalConflict(occupied, sketch_id, meta["name"], state, meta["revision"])
                destination = root / folder
                try:
                    _io_path(destination).mkdir(exist_ok=False)
                except FileExistsError:
                    folders[folder.casefold()] = destination
                    continue
                if previous is not None:
                    try:
                        self._copy_existing_working_sources(previous, destination, sketch_id)
                    except (OSError, CloudError):
                        try:
                            _io_path(destination).rmdir()
                        except OSError:
                            pass
                        raise CloudError("The existing cloud copy could not be transferred safely. "
                                         "Its original folder and saved edits were preserved; try opening it again.") from None
                _io_path(location_file.parent).mkdir(parents=True, exist_ok=True)
                _atomic_json(location_file, {"schema": 1, "folder": folder, "path": str(destination)})
                return destination
            raise CloudError("A safe cloud sketch folder could not be created.")

    def _account_folder(self) -> str:
        # Short, deterministic names avoid exceeding traditional Windows path
        # limits even under a long user profile; full identities stay in the link.
        return hashlib.sha256(_safe_id(self._uid).encode("utf-8")).hexdigest()[:16]

    def _link_value(self, meta: dict, files: list[str], *, source_revision=None, hashes=None) -> dict:
        value = {"schema": 1, "uid": self._uid, "provider": self._scope(),
                 "sketch_id": meta["id"], "revision": meta["revision"],
                 "source_revision": source_revision or meta["revision"], "files": files, "name": meta["name"]}
        if hashes is not None:
            value["sha256"] = hashes  # The cloud revision's sources, for Auto-Save's local comparison.
        return value

    def _link(self, root: Path, meta: dict, files: list[str], *, source_revision=None, hashes=None) -> None:
        _atomic_json(root / LINK_NAME, self._link_value(meta, files, source_revision=source_revision, hashes=hashes))
        self._save_tag(root, meta)

    def _tag_file(self, sketch_id: str) -> Path:
        return self._data_dir / "tags" / self._scope()[:16] / self._account_folder() / (_safe_id(sketch_id) + ".json")

    def _save_tag(self, root: Path | str, meta: dict) -> None:
        """Keep which sketch ID this computer's copy holds, in app data: never in the sketch folder."""
        try:
            path = _io_path(self._tag_file(meta["id"]))
            if meta.get("tag"):
                path.parent.mkdir(parents=True, exist_ok=True)
                _atomic_json(path, {"schema": 1, "tag": meta["tag"], "path": str(root)})
            else:
                path.unlink(missing_ok=True)
        except (OSError, CloudError):
            pass  # Only the open prompt reads it, and it falls back to revision numbers.

    def _local_tag(self, root: Path | str, sketch_id: str) -> str | None:
        try:
            value = json.loads(_io_path(self._tag_file(sketch_id)).read_text(encoding="utf-8"))
            if isinstance(value, dict) and value.get("path") == str(root) and isinstance(value.get("tag"), str):
                return value["tag"]
        except (OSError, ValueError, CloudError):
            pass
        return None

    def _assign_tag(self, meta: dict, files: dict) -> str | None:
        """Give an old cloud sketch its hidden ID; None while the published rules refuse the field."""
        tag = new_sketch_tag(files)
        try:
            self._database("PUT", f"cloud_sketches/{meta['id']}/meta/tag", tag, headers={"If-Match": "null_etag"})
        except CloudConflict:
            tag = self._meta(meta["id"]).get("tag")  # Another computer gave it one first.
        except CloudError:
            return None
        if tag:
            meta["tag"] = tag
        return tag

    def local_copy_state(self, root: Path | str, sketch_id: str) -> tuple[bool, bool]:
        """(edited on this computer, changed in Cloud) for this computer's linked copy of a cloud sketch.

        The hidden sketch IDs decide; revisions stand in for copies from before IDs. An old cloud sketch
        without an ID gets one now.
        """
        with self._lock:
            sketch_id = _safe_id(sketch_id)
            link = read_project_link(root)
            if not self._owns_working_link(link, sketch_id):
                raise CloudError("This folder belongs to another cloud sketch or account.")
            meta = self._meta(sketch_id)
            cloud_tag = meta.get("tag")
            if not cloud_tag:
                record, _ = self._record(sketch_id)
                cloud_tag = self._assign_tag(meta, record["versions"]["r" + str(meta["revision"])]["files"])
            local_tag = self._local_tag(root, sketch_id)
            try:
                edited = link.get("sha256") != _source_hashes(_root_snapshot(root))
            except CloudError:
                edited = True
            moved = local_tag != cloud_tag if local_tag and cloud_tag else link["revision"] != meta["revision"]
            return edited, moved

    def _put_record(self, sketch_id: str, record: dict, etag: str) -> None:
        # Rules published before the sketch ID (or edit times) existed refuse the whole save:
        # it goes on without each newer field in turn.
        denied = None
        for optional in (None, "tag", "edited_at"):
            if optional is not None:
                if optional not in record["meta"]:
                    continue
                del record["meta"][optional]
            try:
                self._database("PUT", "cloud_sketches/" + sketch_id, record, headers={"If-Match": etag})
                return
            except CloudDenied as error:
                if error.token:
                    raise
                denied = error
        raise denied

    def _append_revision(self, record: dict, files: dict, *, edited_at: int | None = None) -> None:
        revision = record["meta"]["revision"] + 1
        if revision > 1000000000:
            raise CloudError("This cloud sketch has reached its revision limit.")
        now = max(int(time.time() * 1000), record["meta"]["created_at"])
        record["meta"].update(revision=revision, updated_at=now, file_count=len(files), tag=new_sketch_tag(files))
        if edited_at is not None:
            record["meta"]["edited_at"] = edited_at
        versions = record["versions"]
        versions["r" + str(revision)] = {"revision": revision, "created_at": now, "files": files}
        ordered = sorted(versions, key=lambda key: int(key[1:]))
        while len(ordered) > MAX_REVISIONS or len(json.dumps(versions, ensure_ascii=False).encode("utf-8")) > MAX_HISTORY_BYTES:
            if len(ordered) == 1:
                raise CloudError("This source snapshot is too large for cloud version history.")
            del versions[ordered.pop(0)]

    def rename_sketch(self, sketch_id: str, name: str, expected_revision: int, *, root: Path | str | None = None) -> dict:
        """Rename the sketch and its main ``.ino`` in a new revision; ``root``, its local copy already renamed
        the same way, then links to that revision."""
        with self._lock:
            sketch_id, name = _safe_id(sketch_id), _sketch_name(name)
            record, etag = self._record(sketch_id)
            if type(expected_revision) is not int or record["meta"]["revision"] != expected_revision:
                raise CloudConflict("This cloud sketch changed. Refresh before renaming it.")
            rows = self.list_sketches(languages=False)
            if any(row["id"] != sketch_id and row.get("name", "").strip().casefold() == name.casefold() for row in rows):
                raise CloudError("A cloud sketch with this name already exists. Enter a different name.")
            if record["meta"]["name"] == name:
                return _shown(record["meta"])
            files = _renamed_main(record["versions"]["r" + str(expected_revision)]["files"], record["meta"]["name"], name)
            _validate_snapshot(files)
            record["meta"]["name"] = name
            # Published rules require each mutation to advance the revision and
            # retain a matching immutable source snapshot, including a rename.
            self._append_revision(record, files)
            self._put_record(sketch_id, record, etag)
            link = read_project_link(root) if root is not None else None
            if (self._owns_working_link(link, sketch_id) and link["revision"] == expected_revision
                    and link.get("source_revision", expected_revision) == expected_revision):
                # The local copy was renamed alongside: it now matches the new revision's names.
                hashes = {entry["name"]: entry["sha256"] for entry in files.values()}
                self._link(Path(root), record["meta"], sorted(hashes), hashes=hashes)
            return _shown(record["meta"])

    def linked_folder(self, sketch_id: str) -> Path | None:
        """This account's local copy of ``sketch_id`` in the Cloud folder, without creating one."""
        with self._lock:
            sketch_id = _safe_id(sketch_id)
            try:
                for place, item in self._cloud_entries(cloud_places(self._cloud_source_root())):
                    candidate = place / item.name
                    if item.is_dir() and not item.is_symlink() and self._owns_working_link(
                            read_project_link(candidate), sketch_id):
                        return candidate
            except (OSError, CloudError):
                pass
            return None

    def delete_sketch(self, sketch_id: str, expected_revision: int) -> None:
        with self._lock:
            sketch_id = _safe_id(sketch_id)
            record, etag = self._record(sketch_id)
            if type(expected_revision) is not int or record["meta"]["revision"] != expected_revision:
                raise CloudConflict("This cloud sketch changed. Refresh before deleting it.")
            self.shared.stop_sketch(sketch_id)  # Nobody opens by an ID what its owner deleted.
            self._database("DELETE", "cloud_sketches/" + sketch_id, headers={"If-Match": etag})
            # Local working sources, links and recovery copies belong to the user.

    def upload_project(self, root: Path | str, name: str | None = None, *, duplicate=False,
                       replace_id: str | None = None, expected_revision: int | None = None) -> dict:
        with self._lock:
            display_name = _sketch_name(name if name is not None else Path(root).name)
            rows = self.list_sketches(languages=False)
            matches = [row for row in rows if row.get("name", "").strip().casefold() == display_name.casefold()]
            if replace_id is not None:
                replace_id = _safe_id(replace_id)
                if duplicate or not any(row["id"] == replace_id for row in matches):
                    raise CloudConflict("The sketch name changed. Refresh and choose the upload action again.")
                record, etag = self._record(replace_id)
                if (type(expected_revision) is not int or record["meta"]["revision"] != expected_revision
                        or record["meta"]["name"].strip().casefold() != display_name.casefold()):
                    raise CloudConflict("This cloud sketch changed. Refresh before replacing it.")
                snapshot = _root_snapshot(root)
                latest = record["versions"].get("r" + str(expected_revision), {}).get("files")
                project = _is_simulator_project(entry["name"] for entry in snapshot.values())
                if latest and project != _is_simulator_project(entry.get("name") for entry in latest.values()):
                    raise CloudError(f"“{display_name}” in your cloud is a {'sketch' if project else 'Simulator project'}. "
                                     "Keep both, or choose another name.")
                self._append_revision(record, snapshot, edited_at=_edited_at(root, snapshot, latest))
                self._put_record(replace_id, record, etag)
                return _shown(record["meta"])
            if matches and not duplicate:
                raise CloudNameConflict(root, display_name, matches)
            if duplicate:
                used = {row.get("name", "").strip().casefold() for row in rows}
                for number in range(1, MAX_SKETCHES + 2):
                    suffix = f" ({number})"
                    stem = display_name
                    while len(stem.encode("utf-16-le")) // 2 > 100 - len(suffix):
                        stem = stem[:-1]
                    candidate = stem.rstrip() + suffix
                    if candidate.casefold() not in used:
                        display_name = candidate
                        break
            if len(rows) >= MAX_SKETCHES:
                raise CloudError("This account already has 100 cloud sketches.")
            sources = _root_snapshot(root)
            sketch_id = uuid.uuid4().hex
            now = int(time.time() * 1000)
            meta = {"id": sketch_id, "name": display_name, "owner_uid": self._uid, "revision": 1,
                    "created_at": now, "updated_at": now, "file_count": len(sources),
                    "edited_at": _edited_at(root, sources, None), "tag": new_sketch_tag(sources)}
            value = {"schema": 1, "meta": meta, "versions": {"r1": {"revision": 1, "created_at": now, "files": sources}}}
            self._put_record(sketch_id, value, "null_etag")
            # Upload creates a remote sketch. The original local project retains
            # its identity; the selector explicitly pulls into a separate window.
            return _shown(meta)

    def push_project(self, root: Path | str, sketch_id: str, expected_revision: int) -> dict:
        with self._lock:
            sketch_id = _safe_id(sketch_id)
            link = read_project_link(root)
            if (not link or link["uid"] != self._uid or link.get("provider") != self._scope()
                    or link["sketch_id"] != sketch_id):
                raise CloudError("Open or pull this cloud sketch with the current account before pushing.")
            if type(expected_revision) is not int or expected_revision != link["revision"]:
                raise CloudConflict("The local cloud revision changed. Reload its cloud status before pushing.")
            sources = _root_snapshot(root)
            record, etag = self._record(sketch_id)
            if record["meta"]["revision"] != expected_revision:
                raise CloudConflict("This cloud sketch changed. Pull the latest version before pushing again.")
            latest = record["versions"].get("r" + str(expected_revision), {}).get("files") or {}
            # Sources the cloud already holds add no revision: the 20-version history keeps real edits.
            if _source_hashes(latest) != _source_hashes(sources):
                self._append_revision(record, sources, edited_at=_edited_at(root, sources, latest))
                self._put_record(sketch_id, record, etag)
            elif not record["meta"].get("tag"):
                self._assign_tag(record["meta"], latest)  # An old cloud sketch gets its ID when used.
            try:
                self._link(Path(root), record["meta"], [entry["name"] for entry in sources.values()],
                           hashes=_source_hashes(sources))
            except OSError:
                raise CloudError("Cloud push completed, but its local link could not be saved. "
                                 "Pull the sketch before pushing again.") from None
            return _shown(record["meta"])

    def list_revisions(self, sketch_id: str) -> list[dict]:
        with self._lock:
            record, _ = self._record(_safe_id(sketch_id))
            rows = []
            for revision, entry in record["versions"].items():
                try:
                    number = int(revision[1:])
                    if number < 1 or not isinstance(entry, dict):
                        raise ValueError
                except (ValueError, TypeError):
                    raise CloudError("The cloud version history contains an invalid revision.") from None
                rows.append({"revision": number, "created_at": entry.get("created_at", 0),
                             "file_count": len(entry.get("files", {}))})
            return sorted(rows, key=lambda row: row["revision"], reverse=True)

    def pull_project(self, sketch_id: str, destination: Path | str | None = None,
                     revision: int | None = None, *, source_guard=None,
                     replace_existing=False, expected_local_state=None, expected_revision=None,
                     publication_guard=None) -> Path:
        with self._lock:
            if replace_existing and (destination is None or type(expected_revision) is not int):
                raise CloudError("Replacement requires the reviewed local folder and cloud revision.")
            record, _ = self._record(_safe_id(sketch_id))
            if expected_revision is not None and (type(expected_revision) is not int
                    or record["meta"]["revision"] != expected_revision):
                raise CloudConflict("The cloud sketch changed after the replacement prompt. Refresh and try again.")
            wanted = revision if revision is not None else record["meta"]["revision"]
            if type(wanted) is not int or "r" + str(wanted) not in record["versions"]:
                raise CloudError("The requested cloud revision is no longer available.")
            sources = _validate_snapshot(record["versions"]["r" + str(wanted)].get("files"))
            if not record["meta"].get("tag"):
                self._assign_tag(record["meta"], record["versions"]["r" + str(record["meta"]["revision"])]["files"])
            root = Path(destination) if destination is not None else self.working_directory(
                sketch_id, record["meta"]["name"], simulator=_is_simulator_project(sources))
            io_root = _io_path(root)
            if _redirected_directory(io_root) or any(_redirected_directory(_io_path(parent)) for parent in root.parents):
                raise CloudError("A cloud working folder cannot use symbolic links.")
            if replace_existing and not io_root.is_dir():
                raise CloudConflict("The local project changed after the replacement prompt. Open it again to review the new files.")
            io_root.mkdir(parents=True, exist_ok=True)
            root_identity = io_root.stat()
            old_link = read_project_link(root)
            if (old_link and (old_link["uid"] != self._uid or (old_link["sketch_id"] != sketch_id and not replace_existing)
                              or old_link.get("provider") != self._scope())):
                raise CloudError("This folder belongs to another cloud sketch or account.")
            tracked = {name for name in (old_link["files"] if old_link else [])
                       if not _app_instruction_entry(io_root, name)}  # Never replaced or deleted by a pull.
            # Opening a sketch moves its root sources into src/ (sketch_layout.organize). The moved file is the
            # linked one: left alone, a pull put a second web_page.h beside src/h/web_page.h.
            cloud_paths = {entry[0]: name for name in sources if (entry := folder_entry(name))}
            for name in [name for name in tracked if folder_entry(name) is None]:
                folder = ORGANIZED_FOLDERS.get(Path(name).suffix.lower())
                if folder and not (io_root / name).exists() and (io_root / folder / name).is_file():
                    moved = f"{folder}/{name}"
                    tracked.add(cloud_paths.get(moved) or _folder_name(moved, False))
            if replace_existing:
                local_state, local_sources = _local_pull_state(root)
                if not expected_local_state or local_state != expected_local_state:
                    raise CloudConflict("The local project changed after the replacement prompt. Open it again to review the new files.")
                tracked.update(local_sources)
            tracked_names = {name.casefold() for name in tracked}
            for filename, content in sources.items():
                path = _sketch_path(io_root, filename)
                _check_sketch_parents(io_root, path)
                known = filename in tracked or (sys.platform == "win32" and filename.casefold() in tracked_names)
                # A src/ or data/ file already holding the cloud's bytes (copied by hand, or linked before
                # cloud sketches carried those folders) is the same file, not an unlinked one.
                same = path.is_file() and not path.is_symlink() and path.read_bytes() == content
                if path.exists() and not known and not same:
                    raise CloudError("Pull would overwrite an unlinked local file. Choose an empty cloud folder.")
            # Never follow links, overwrite directories, or delete an unknown file.
            touched = tracked | set(sources)
            if sys.platform == "win32":
                native_names = {name.casefold(): name for name in tracked}
                native_names.update({name.casefold(): name for name in sources})
                touched = set(native_names.values())
            old_files: dict[str, bytes] = {}
            for filename in touched:
                path = _sketch_path(io_root, filename)
                _check_sketch_parents(io_root, path)
                if path.is_symlink() or (path.exists() and not path.is_file()):
                    raise CloudError("A linked source path is not a regular file. No local files were changed.")
                if path.exists():
                    if path.stat().st_size > MAX_FILE_BYTES:
                        raise CloudError("A local source is too large to preserve safely before pulling.")
                    old_files[filename] = path.read_bytes()
            link_path = io_root / LINK_NAME
            if link_path.exists() and old_link is None:
                raise CloudError("The local cloud link is damaged. Choose another empty folder.")
            old_link_bytes = link_path.read_bytes() if old_link else None
            backup = self._data_dir / "recovery" / self._scope()[:16] / self._account_folder() / sketch_id / uuid.uuid4().hex[:16]
            io_backup = _io_path(backup)
            io_backup.mkdir(parents=True, exist_ok=False)
            for filename, content in old_files.items():
                (io_backup / filename).write_bytes(content)
            if old_link_bytes is not None:
                (io_backup / LINK_NAME).write_bytes(old_link_bytes)
            _atomic_json(backup / "recovery.json", {"schema": 1, "source_revision": wanted,
                                                    "files": list(old_files), "created_at": int(time.time() * 1000)})
            staged: dict[str, Path] = {}
            published: dict[str, tuple[int, int]] = {}
            changed: list[str] = []
            link_change_attempted = False
            latest = record["versions"].get("r" + str(record["meta"]["revision"]), {}).get("files") or {}
            new_link_bytes = json.dumps(self._link_value(record["meta"], list(sources), source_revision=wanted,
                                                         hashes=_source_hashes(latest)),
                                        ensure_ascii=False, separators=(",", ":")).encode("utf-8")

            def check_root():
                current = io_root.stat()
                if (_redirected_directory(io_root) or any(_redirected_directory(_io_path(parent)) for parent in root.parents)
                        or (current.st_dev, current.st_ino) != (root_identity.st_dev, root_identity.st_ino)):
                    raise CloudError("The working folder changed during pull. No further source files were replaced.")

            def matches_file(path, content, identity=None):
                if path.is_symlink():
                    return False
                if content is None:
                    return not path.exists()
                if not path.is_file():
                    return False
                info = path.stat()
                return (info.st_size == len(content)
                        and (identity is None or (info.st_dev, info.st_ino) == identity)
                        and path.read_bytes() == content)

            def check_source(filename):
                if not matches_file(_sketch_path(io_root, filename), old_files.get(filename)):
                    raise CloudError("A local source changed during pull. Save your changes and try again.")

            guard = contextlib.ExitStack()
            if source_guard is not None:
                try:
                    guard.enter_context(source_guard([_sketch_path(root, name) for name in sorted(touched)]))
                except ValueError:
                    guard.close()
                    raise CloudError("Review pending AI changes before pulling or reverting this sketch.") from None
            try:
                for filename, content in sources.items():
                    temporary = io_root / (".mcu-cloud-" + uuid.uuid4().hex + ".tmp")
                    staged[filename] = temporary  # Also clean partial writes/failed fsync.
                    with temporary.open("xb") as stream:
                        stream.write(content)
                        stream.flush()
                        os.fsync(stream.fileno())
                # Network/vault and window registry work remain on this worker.
                # Recheck remote state before the final local byte/identity pass.
                if self._meta(sketch_id)["revision"] != record["meta"]["revision"]:
                    raise CloudConflict("The cloud sketch changed during pull. Refresh and try again.")
                if publication_guard is not None:
                    publication_guard()
                check_root()
                if replace_existing and _local_pull_state(root)[0] != expected_local_state:
                    raise CloudConflict("The local project changed during replacement. No source files were replaced.")
                for filename in touched:
                    check_source(filename)
                if ((old_link_bytes is not None and (not link_path.exists() or link_path.is_symlink()
                                                    or link_path.stat().st_size > 64 * 1024
                                                    or link_path.read_bytes() != old_link_bytes))
                        or (old_link_bytes is None and link_path.exists())):
                    raise CloudError("The local cloud link changed during pull. Try again after checking the project.")
                for filename, temporary in staged.items():
                    check_root()
                    check_source(filename)
                    identity = temporary.stat()
                    target = _sketch_path(io_root, filename)
                    if target.parent != io_root:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        _check_sketch_parents(io_root, target)
                    os.replace(temporary, target)
                    published[filename] = identity.st_dev, identity.st_ino
                    changed.append(filename)
                cloud_names = {name.casefold() for name in sources}
                for filename in tracked - set(sources):
                    if sys.platform == "win32" and filename.casefold() in cloud_names:
                        continue  # A case-only rename still denotes the newly installed file.
                    check_root()
                    check_source(filename)
                    _sketch_path(io_root, filename).unlink(missing_ok=True)
                    changed.append(filename)
                check_root()
                for filename in changed:
                    if not matches_file(_sketch_path(io_root, filename), sources.get(filename), published.get(filename)):
                        raise CloudError("A local source changed during pull. Save your changes and try again.")
                if not matches_file(link_path, old_link_bytes):
                    raise CloudError("The local cloud link changed during pull. Try again after checking the project.")
                link_change_attempted = True
                self._link(root, record["meta"] if wanted == record["meta"]["revision"] else _shown(record["meta"]),
                           list(sources), source_revision=wanted, hashes=_source_hashes(latest))
            except (OSError, CloudError) as failure:
                rollback_failed = False
                external_changes = False
                for filename in reversed(changed):
                    try:
                        check_root()
                        target = _sketch_path(io_root, filename)
                        if not matches_file(target, sources.get(filename), published.get(filename)):
                            # A concurrent writer owns these bytes. Preserve them
                            # and require reload/manual recovery instead of undoing them.
                            rollback_failed = True
                            external_changes = True
                            continue
                        if filename in old_files:
                            recovery_temp = io_root / (".mcu-cloud-" + uuid.uuid4().hex + ".tmp")
                            try:
                                recovery_temp.write_bytes(old_files[filename])
                                os.replace(recovery_temp, target)
                            finally:
                                recovery_temp.unlink(missing_ok=True)
                        else:
                            target.unlink(missing_ok=True)
                    except (OSError, CloudError):
                        rollback_failed = True
                if link_change_attempted:
                    try:
                        check_root()
                        if not (matches_file(link_path, new_link_bytes) or matches_file(link_path, old_link_bytes)):
                            external_changes = True
                            raise CloudError("The cloud link was changed by another writer.")
                        if old_link_bytes is not None:
                            _atomic_json(link_path, json.loads(old_link_bytes.decode("utf-8")))
                        else:
                            link_path.unlink(missing_ok=True)
                    except (OSError, ValueError, CloudError):
                        rollback_failed = True
                if rollback_failed:
                    raise CloudRecoveryError(
                        "Pull could not finish or fully restore files. "
                        + ("Concurrent external changes were retained. " if external_changes else "")
                        + f"Recovery copies are in {backup}.",
                        project_root=root, recovery_dir=backup,
                    ) from None
                if not changed and isinstance(failure, CloudError):
                    raise failure
                raise CloudError("Pull could not finish. Previous linked files were restored and a recovery copy was kept.") from None
            finally:
                try:
                    check_root()
                    for temporary in staged.values():
                        temporary.unlink(missing_ok=True)
                except (OSError, CloudError):
                    pass  # Never clean a replaced/redirected project root.
                finally:
                    guard.close()
            return root


def prepare_windows_account_credentials(app_root: Path) -> bool:
    """Forget this deployment's saved Cloud account on the first launch of a new copy."""
    from main.core.config_store import config_lock
    from src.modules.platform_runtime import app_home

    home = app_home(app_root, system="win32")
    receipt = home / "state" / "cloud-account-initialized"
    if receipt.is_file():
        return False
    with config_lock(receipt):
        if receipt.is_file():
            return False
        scope = CloudSketchService._configuration_scope(firebase_configuration())
        local_marker = home / "data" / "cloud" / (".credential-store-" + scope)
        # A runtime can be seeded or repaired before Bootstrap gets here. The
        # copy must already have its own Cloud marker to adopt a legacy sign-in.
        first_launch = not local_marker.is_file()
        if first_launch:
            store = CredentialStore(platform="win32")
            store.delete("session:" + scope)
            store.delete("login:" + scope)
        receipt.touch(exist_ok=False)
    return first_launch
