"""Where the Cloud folder keeps each kind of project: SKETCH for sketches, SIMULATOR for MCU Simulator's projects.

Until December 2026 everything lay side by side in Cloud. ``organize`` moves those folders once, each as a whole, and never
one that a window has open or whose new place is taken. Those stay where they are, and keep working there."""
from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

SKETCH, SIMULATOR = KINDS = ("SKETCH", "SIMULATOR")
_LINK = ".mcu_cloud_link.json"  # cloud_sketch_service.LINK_NAME
_ENTRIES = {".ino", ".cpp", ".c", ".s"}
_MOST = 1024


def folder_kind(folder: Path) -> str | None:
    """SKETCH, SIMULATOR, or None for a folder that is neither."""
    try:
        names = [item.name for _, item in zip(range(4096), os.scandir(folder))]
    except OSError:
        return None
    sketch = any(name == "main.py" or Path(name).suffix.lower() in _ENTRIES for name in names)
    if not sketch and any(name.lower().endswith(".mcusim") for name in names):
        return SIMULATOR
    return SKETCH if sketch or _LINK in names else None


def current(path: str) -> str:
    """The path of a project, or of a file in it, after its Cloud folder was organized."""
    try:
        place = Path(path)
        if place.exists():
            return path
        parts = place.parts
        for at in (index for index, part in enumerate(parts[:-1]) if part == "Cloud" and parts[index + 1] not in KINDS):
            for kind in KINDS:
                moved = Path(*parts[:at + 1], kind, *parts[at + 1:])
                if moved.exists():
                    return str(moved)
    except (OSError, ValueError):
        pass
    return path


def before(path: str) -> str:
    """The path that a project in Cloud/SKETCH or Cloud/SIMULATOR had before those folders."""
    parts = Path(path).parts
    at = next((index for index, part in enumerate(parts[:-1]) if part == "Cloud" and parts[index + 1] in KINDS), None)
    return path if at is None else str(Path(*parts[:at + 1], *parts[at + 2:]))


def _is_project(place: Path) -> bool:
    """Whether a folder with the name of a kind is a project of that name, and not the folder for the kind."""
    names = (_LINK, "main.py", *(place.name + suffix for suffix in (".ino", ".c", ".S", ".mcusim")))
    return any((place / name).is_file() for name in names)


def _simulator_has(folder: Path) -> bool:
    from main.core.simulator_link import _server_name, find_simulator
    try:
        return find_simulator(folder)
    except ImportError:  # MCU Lite's worker runs without Qt
        name = _server_name(folder)
        try:
            return name in os.listdir(r"\\.\pipe") if sys.platform == "win32" else os.path.exists(os.path.join(tempfile.gettempdir(), name))
        except OSError:
            return True


def is_open(folder: Path) -> bool:
    """Whether a window of MCU Flasher, MCU Lite or MCU Simulator works in the folder."""
    from main.core import config
    if config.find_project_window(folder) or _simulator_has(folder):
        return True
    same = lambda value: os.path.normcase(os.path.abspath(str(value))) == os.path.normcase(os.path.abspath(str(folder)))
    if any(map(same, config.get_occupied_folders())):
        return True
    sketches = folder / "sketches"
    return sketches.is_dir() and any(config.find_project_window(item) for item in sketches.iterdir() if item.is_dir())


def kind_folder(root: Path, kind: str) -> Path:
    """The folder for one kind, made when it is missing. Where a project already has that name, everything stays in ``root``."""
    place = root / kind
    if place.is_symlink() or _is_project(place):
        return root
    try:
        place.mkdir(parents=True, exist_ok=True)
    except OSError:
        return root
    return place


def cloud_places(root: Path) -> tuple[Path, ...]:
    """Every folder that can hold a project of the Cloud."""
    return (*(root / kind for kind in KINDS if (root / kind).is_dir() and not (root / kind).is_symlink()), root)


def organize(root: Path, *, opened=is_open) -> dict[str, str]:
    """Move the projects in ``root`` to the folder of their kind. Returns {old path: new path}."""
    moved: dict[str, str] = {}
    try:
        found = [] if root.is_symlink() else [root / item.name for _, item in zip(range(_MOST), os.scandir(root)) if item.is_dir(follow_symlinks=False)]
    except OSError:
        return moved
    # On Windows a project named "Sketch" lies where the folder SKETCH belongs, so it goes first.
    for folder in sorted(found, key=lambda path: path.name.upper() not in KINDS):
        named = folder.name.upper() in KINDS
        if folder.name.startswith(".") or named and not _is_project(folder) or (kind := folder_kind(folder)) is None:
            continue
        try:
            if opened(folder):
                continue
            if folder.name.upper() == kind and os.path.normcase(kind) == os.path.normcase(folder.name):
                aside = root / f".{uuid.uuid4().hex[:8]}"
                os.rename(folder, aside)
                target = root / kind / folder.name
                try:
                    target.parent.mkdir()
                    os.rename(aside, target)
                except OSError:
                    target.parent.rmdir()
                    os.rename(aside, folder)
                    continue
            else:
                target = kind_folder(root, kind) / folder.name
                if target.parent == root or os.path.lexists(target):
                    continue
                os.rename(folder, target)
        except OSError:
            continue  # in use, or not ours to move: the next start tries again
        moved[str(folder)] = str(target)
    return moved


def _follow(shared: dict, moved: dict[str, str]) -> None:
    """Let the saved lists name the new places."""
    for name, value in list(shared.items()):
        if isinstance(value, str) and value in moved:
            shared[name] = moved[value]
        elif isinstance(value, list):
            shared[name] = [moved.get(item, item) if isinstance(item, str) else item for item in value]
        elif isinstance(value, dict) and value.keys() & moved.keys():
            shared[name] = {moved.get(key, key): item for key, item in value.items()}


def organize_downloads(root: Path | None = None) -> dict[str, str]:
    """``organize`` for this person's own Cloud folder, once at the start of a program. A problem never stops the start."""
    try:
        from main.core import config
        from main.core.config_store import config_lock
        if root is None:
            from main.core.board_catalog import _get_download_dir
            root = Path(os.path.abspath(os.path.expanduser(os.path.expandvars(os.fspath(_get_download_dir())))))
        cloud = root / "Cloud"
        if not cloud.is_dir():
            return {}
        with config_lock(config.LOCAL_GUI_CONFIG):
            if moved := organize(cloud):
                data = config._load_raw_config(fresh=True)
                _follow(data, moved)
                _follow(data.setdefault("shared", {}), moved)
                config._save_raw_config(data)
        return moved
    except Exception:
        return {}
