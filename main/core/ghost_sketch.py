"""Owned temporary sketch roots and source-only permanent publication.

The ownership record lives beside the project, outside its build cache and
source set. Temporary projects remain available until their workspace releases
them. Publishing copies the sources only; once the editor has moved to the
saved copy, the workspace deletes the Ghost (owner's ask, Dec 16).
"""
from __future__ import annotations

import json
import errno
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

from src.modules.platform_runtime import app_cache_dir
from src.modules.micropython_tools import ensure_project_venv
from main.core.constants import AI_PROJECT_STORAGE_DIR, PROJECT_BUILD_CACHE_DIR
from main.core.file_utils import WEB_EXTENSIONS, organized_source_files
from main.core.sketch_project import (
    ARDUINO, ARDUINO_SOURCES, MICROPYTHON, MICROPYTHON_SOURCES, MICROPYTHON_STARTER,
    arduino_main_file, defines_asm_main, defines_c_main, micropython_entry_problem,
)

_MARKER = ".ghost-sketch.json"
_PROJECT_NAME = "GhostSketch"
_MARKER_BYTES = json.dumps({"schema": 1, "project": _PROJECT_NAME}, sort_keys=True).encode("utf-8")
_PYTHON_MARKER = json.dumps({"schema": 1, "project": _PROJECT_NAME, "language": MICROPYTHON},
                            sort_keys=True).encode("utf-8")
# Saving works like the Arduino IDE: the user names the sketch, the folder is created for it,
# and the .ino holding setup() and loop() takes the folder's name.
DEFAULT_SKETCH_NAME = "MySketch"
_MAX_NUMBERED_FOLDERS = 10_000
_WINDOWS_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?$", re.IGNORECASE)


_STARTER_FILE = "GhostSketch.ino"
_STARTER_SOURCE = "void setup() {\n\n}\n\nvoid loop() {\n\n}\n"
_PLC_STARTER_FILE = "GhostSketch.S"
_C_STARTER_FILE = "GhostSketch.c"


def _plc_starter_source() -> str:
    from main.core.project_scaffold import S_MAIN_TEMPLATE
    return S_MAIN_TEMPLATE


def _c_starter_source() -> str:
    from main.core.project_scaffold import C_MAIN_TEMPLATE
    return C_MAIN_TEMPLATE


def ghost_sketch_title(*, micropython: bool = False) -> str:
    return "MicroPython Ghost Sketch" if micropython else "Ghost Sketch"


def ghost_project_unchanged(project_path: str | Path | None) -> bool:
    """True when the temporary sketch still holds only its untouched starter file."""
    if not project_path:
        return False
    try:
        project = Path(project_path)
        python = ghost_project_language(project) == MICROPYTHON
        starter, content = ("main.py", MICROPYTHON_STARTER) if python else (_STARTER_FILE, _STARTER_SOURCE)
        if not python and (project / _PLC_STARTER_FILE).is_file():
            starter, content = _PLC_STARTER_FILE, _plc_starter_source()
        elif not python and (project / _C_STARTER_FILE).is_file():
            starter, content = _C_STARTER_FILE, _c_starter_source()
        sources = list(ghost_source_files(project).values())
        if len(sources) != 1 or sources[0].name != starter or not sources[0].is_file():
            return False
        return sources[0].read_bytes() == content.encode("utf-8")
    except (OSError, ValueError):
        return False


def _ghost_store_root() -> Path:
    return app_cache_dir() / "ghost-sketches"


def create_ghost_project_path(language: str = ARDUINO, main_extension: str = ".ino") -> Path:
    """Create an independent local project without asking for a save location.

    ``main_extension`` ".c" makes an Arduino C Ghost Sketch (a .c with main(), in plain C) and ".S" a PLC
    Ghost Sketch: Standard Arduino sketches whose main is C or AVR assembly."""
    if language not in (ARDUINO, MICROPYTHON):
        raise ValueError("Choose Arduino C, Arduino C++, PLC or MicroPython.")
    if main_extension not in (".ino", ".c", ".S"):
        raise ValueError("A Ghost Sketch starts from a .ino, a .c or a .S main.")
    store = _ghost_store_root().resolve()
    store.mkdir(parents=True, exist_ok=True)
    session = Path(tempfile.mkdtemp(prefix="ghost-", dir=store))
    project = session / _PROJECT_NAME
    try:
        project.mkdir()
        if language == MICROPYTHON:
            (project / "main.py").write_text(MICROPYTHON_STARTER, encoding="utf-8", newline="")
            ensure_project_venv(project)
        elif main_extension == ".S":
            (project / _PLC_STARTER_FILE).write_text(_plc_starter_source(), encoding="utf-8", newline="")
        elif main_extension == ".c":
            (project / _C_STARTER_FILE).write_text(_c_starter_source(), encoding="utf-8", newline="")
        else:
            (project / _STARTER_FILE).write_text(_STARTER_SOURCE, encoding="utf-8", newline="")
        (session / _MARKER).write_bytes(_PYTHON_MARKER if language == MICROPYTHON else _MARKER_BYTES)
    except Exception:
        shutil.rmtree(session)
        raise
    return project


def is_ghost_project(project_path: str | Path | None) -> bool:
    """Recognize only this application's marked, directly owned project roots."""
    return bool(ghost_project_language(project_path))


def has_ghost_recovery_history(project: Path) -> bool:
    """Check presence of a current or legacy recovery directory without opening it."""
    for parent in (project / PROJECT_BUILD_CACHE_DIR, project):
        try:
            (parent / AI_PROJECT_STORAGE_DIR).lstat()
        except FileNotFoundError:
            continue
        return True
    return False


def ghost_project_language(project_path: str | Path | None) -> str:
    if not project_path:
        return ""
    try:
        project = Path(project_path).absolute()
        session = project.parent
        if (project.name != _PROJECT_NAME or not session.name.startswith("ghost-")
                or session.parent.resolve() != _ghost_store_root().resolve()
                or session.is_symlink() or project.is_symlink() or not project.is_dir()):
            return ""
        marker = session / _MARKER
        if marker.is_symlink() or not marker.is_file():
            return ""
        with marker.open("rb") as stream:
            value = stream.read(512)
        return {_MARKER_BYTES: ARDUINO, _PYTHON_MARKER: MICROPYTHON}.get(value, "")
    except (OSError, ValueError, RuntimeError):
        return ""


def _source_extensions(project: Path):
    return MICROPYTHON_SOURCES if ghost_project_language(project) == MICROPYTHON else ARDUINO_SOURCES


def ghost_source_files(project: str | Path) -> dict[str, Path]:
    """The sketch's files by path relative to it: root sources, a C++ sketch's src, src/h and
    src/cpp files, and a Web Bundle's data/ files. Saving copies all of them."""
    project = Path(project)
    extensions = _source_extensions(project)
    files = {path.name: path for path in project.iterdir() if path.suffix.lower() in extensions}
    for path in organized_source_files(project, {*extensions, *WEB_EXTENSIONS}):
        files[path.relative_to(project).as_posix()] = path
    return files


def _source_snapshot(project: Path) -> dict[str, tuple[tuple[int, int, int, int], bytes]]:
    sources = {}
    for name, path in ghost_source_files(project).items():
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f"Use a regular source file before saving: {name}")
        identity = (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns)
        content = path.read_bytes()
        after = path.lstat()
        if identity != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            raise OSError("Sketch sources changed while preparing the save. Try again.")
        sources[name] = (identity, content)
    if not sources:
        raise ValueError("Add a supported sketch source before saving Ghost Sketch.")
    return sources


def promote_ghost_project(project_path: str | Path, destination: str | Path,
                          *, renames: dict[str, str] | None = None) -> Path:
    """Publish verified source bytes to an absent or empty destination: root sources,
    src, src/h and src/cpp files, and a Web Bundle's data/ files (``ghost_source_files``).

    All staging happens beside the destination. Existing destination content is
    never merged or overwritten, and the original Ghost project stays intact.
    ``renames`` gives a source its saved name (the main sketch takes the folder's).
    """
    renames = dict(renames or {})
    if not str(destination).strip():
        raise ValueError("Choose a folder to save Ghost Sketch.")
    source = Path(project_path).absolute()
    if not is_ghost_project(source):
        raise ValueError("This project is not an owned Ghost Sketch.")
    raw_target = Path(destination).expanduser().absolute()
    if raw_target.is_symlink():
        raise ValueError("Choose a regular folder for the saved project.")
    target = raw_target.resolve()
    store = _ghost_store_root().resolve()
    if target == store or target.is_relative_to(store):
        raise ValueError("Choose a permanent folder outside temporary Ghost Sketch storage.")
    if not target.parent.is_dir():
        raise ValueError("The selected save folder's parent is unavailable.")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise FileExistsError("Choose a new or empty project folder; existing files will not be overwritten.")
    destination_identity = target.stat() if target.exists() else None
    source_identity = source.stat()
    snapshot = _source_snapshot(source)
    extensions = _source_extensions(source)
    saved_names = [renames.get(name, name) for name in snapshot]

    def unsafe(name: str) -> bool:
        # Root sources keep the old rule; src/ and data/ files keep their folder.
        if "/" not in name:
            return Path(name).name != name or Path(name).suffix.lower() not in extensions
        parts = name.split("/")
        return (any(part in ("", ".", "..") for part in parts)
                or Path(parts[-1]).suffix.lower() not in {*extensions, *WEB_EXTENSIONS})

    if (any(name not in snapshot or "/" in name for name in renames)
            or len({name.casefold() for name in saved_names}) != len(saved_names)
            or any(unsafe(name) for name in saved_names)):
        raise ValueError("The saved source names would collide. Choose another sketch name.")
    stage = Path(tempfile.mkdtemp(prefix=".mcu-ghost-save-", dir=target.parent))
    try:
        for name, (_identity, content) in snapshot.items():
            saved = renames.get(name, name)
            (stage / saved).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, stage / saved)
            if (stage / saved).read_bytes() != content:
                raise OSError("Sketch sources changed while copying. Try again.")
        current_source = source.stat()
        if (not is_ghost_project(source)
                or (current_source.st_dev, current_source.st_ino) != (source_identity.st_dev, source_identity.st_ino)
                or _source_snapshot(source) != snapshot):
            raise OSError("Sketch sources changed while saving. Try again.")
        if destination_identity is not None:
            current = target.stat()
            if ((current.st_dev, current.st_ino) != (destination_identity.st_dev, destination_identity.st_ino)
                    or target.is_symlink() or any(target.iterdir())):
                raise FileExistsError("The selected folder changed while saving. Choose an empty folder.")
            # Windows cannot rename over an empty directory. rmdir refuses any
            # newly added contents; publication below also refuses a new owner.
            if os.name == "nt":
                target.rmdir()
        elif target.exists() or target.is_symlink():
            raise FileExistsError("The selected project folder already exists.")
        try:
            os.rename(stage, target)
        except OSError as error:
            # GVfs/SMB may reject replacing even an empty directory. Use the
            # Windows publication sequence only after that precise refusal,
            # checking that it is still the originally selected empty folder.
            if (os.name == "nt" or destination_identity is None
                    or error.errno not in (errno.EEXIST, errno.ENOTEMPTY)):
                raise
            current = target.lstat()
            if (not stat.S_ISDIR(current.st_mode)
                    or (current.st_dev, current.st_ino) !=
                    (destination_identity.st_dev, destination_identity.st_ino)):
                raise FileExistsError("The selected folder changed while saving. Choose an empty folder.") from error
            target.rmdir()  # Atomically refuses any newly added contents.
            os.rename(stage, target)
        return target
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def sketch_name_problem(name: str) -> str:
    """Why a sketch name cannot name both a folder and its main .ino, or "" when it can."""
    clean = str(name or "")
    if not clean.strip():
        return "Enter a sketch name."
    if clean != clean.strip():
        return "A sketch name cannot start or end with a space."
    if clean.endswith(".") or clean.startswith("."):
        return "A sketch name cannot start or end with a dot."
    if any(character in '<>:"/\\|?*' or ord(character) < 32 for character in clean):
        return 'A sketch name cannot contain < > : " / \\ | ? * or control characters.'
    if _WINDOWS_RESERVED.match(clean.split(" ")[0]):
        return "That name is reserved by Windows. Choose another sketch name."
    if len(clean) > 120:
        return "Use a sketch name of at most 120 characters."
    return ""


def plan_ghost_save(project_path: str | Path, parent: str | Path,
                    name: str = DEFAULT_SKETCH_NAME) -> tuple[Path, dict[str, str]]:
    """Choose ``parent/name``, or ``name (1)``, ``(2)``… when taken, and the main sketch's new name.

    Nothing is asked of the user: an existing folder, file or link with a candidate
    name is skipped, as is a candidate whose ``.ino`` would collide with another source.
    """
    problem = sketch_name_problem(name)
    if problem:
        raise ValueError(problem)
    folder = Path(parent).expanduser().absolute()
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Choose an existing folder to save the sketch in.")
    root = Path(project_path)
    extensions = _source_extensions(root)
    sources = {path.name: path.read_bytes() for path in root.iterdir()
               if path.suffix.lower() in extensions and path.is_file() and not path.is_symlink()}
    main = None
    if extensions == MICROPYTHON_SOURCES:
        problem = micropython_entry_problem(root / "main.py") if "main.py" in sources else "Add a root main.py before saving."
        if problem:
            raise ValueError(problem)
    else:
        main = arduino_main_file(sources)
        # Arduino C and PLC: a root .c that defines main() or a root .S that exports main.
        others_main = [source for source, content in sources.items()
                       if (Path(source).suffix == ".c" and defines_c_main(content))
                       or (Path(source).suffix == ".S" and defines_asm_main(content))]
        if main is None and len(others_main) == 1:
            main = others_main[0]
        elif main is not None and others_main or len(others_main) > 1:
            raise ValueError("Keep one main sketch before saving: delete all but one of "
                             + ", ".join(([main] if main else []) + others_main) + ".")
        if main is None:
            raise ValueError("Put one definition each of setup() and loop() in the main .ino before saving.")
    suffix = Path(main).suffix if main else ".ino"
    others = {source.casefold() for source in sources if source != main}
    for number in range(_MAX_NUMBERED_FOLDERS + 1):
        candidate = name if number == 0 else f"{name} ({number})"
        if os.path.lexists(folder / candidate):
            continue
        if main and f"{candidate}{suffix}".casefold() in others:
            continue
        renames = {main: f"{candidate}{suffix}"} if main and main != f"{candidate}{suffix}" else {}
        return folder / candidate, renames
    raise FileExistsError(f"Too many sketches named '{name}' already exist in this folder.")


def discard_ghost_project_path(project_path: str | Path) -> None:
    """Release one marked temporary session after its workspace accepts release."""
    project = Path(project_path).absolute()
    if not is_ghost_project(project):
        raise ValueError("Only an owned Ghost Sketch can be discarded.")
    session = project.parent
    identity = session.stat()
    if not is_ghost_project(project) or session.stat() != identity:
        raise OSError("Ghost Sketch ownership changed; temporary files were retained.")
    shutil.rmtree(session)
