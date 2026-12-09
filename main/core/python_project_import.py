"""Organize a selected standalone Python file and prepare MicroPython sketches."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import stat

from main.core.constants import is_application_codebase_dir
from main.core.ghost_sketch import sketch_name_problem
from main.core.sketch_project import python_source_tree, read_entry
from src.modules.file_access import rename_exclusive
from src.modules.micropython_tools import ensure_project_venv

_INTERNAL_FOLDERS = {".mcu_flasher_build_cache", ".pio", ".vscode", ".clangd", ".opencode",
                     ".claude", ".agents", ".venv", ".git", "__pycache__"}


@dataclass(frozen=True)
class PythonImport:
    source: Path
    folder: Path
    destination: Path
    identity: tuple[int, int, str]
    micropython: bool
    problem: str


def is_shared_folder(folder: Path) -> bool:
    """Common system folders can contain independent files and projects."""
    home = Path.home()
    locations = [home, *(home / name for name in ("Desktop", "Documents", "Downloads"))]
    try:
        from PySide6.QtCore import QStandardPaths
        for kind in (QStandardPaths.StandardLocation.DesktopLocation, QStandardPaths.StandardLocation.DocumentsLocation,
                     QStandardPaths.StandardLocation.DownloadLocation):
            location = QStandardPaths.writableLocation(kind)
            if location:
                locations.append(Path(location))
    except ImportError:
        pass
    return (folder == folder.parent or any(folder == location.resolve() for location in locations))


def inspect_python_import(path: Path) -> PythonImport:
    path = path.expanduser().absolute()
    if path.suffix.lower() != ".py":
        raise ValueError("Choose a Python .py file.")
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError("Select the original Python file.")
    path = path.resolve(strict=True)
    if (is_application_codebase_dir(path)
            or any(part.casefold() in _INTERNAL_FOLDERS or part.casefold().startswith(".venv-previous-")
                   for part in path.parent.parts)):
        raise ValueError("Select a Python file outside application and environment folders.")
    problem = sketch_name_problem(path.stem)
    if problem:
        raise ValueError(problem)
    content = read_entry(path)
    # Any Python file opens as a MicroPython sketch (Open With included); only unreadable code is refused.
    try:
        python_source_tree(content, path.name)
        micro, problem = True, ""
    except ValueError as error:
        micro, problem = False, str(error)
    dedicated = path.parent.name == path.stem and not is_shared_folder(path.parent)
    folder = path.parent if dedicated else path.parent / path.stem
    name = "main.py" if micro and path.name.casefold() == "main.py" else path.name
    identity = (metadata.st_dev, metadata.st_ino, hashlib.sha256(content).hexdigest())
    return PythonImport(path, folder, folder / name, identity, micro, problem)


def _entry_point(filename: str) -> bytes:
    """Start the imported file with the same globals as a normal main.py."""
    return (f"__file__ = {filename!r}\n"
            "with open(__file__, 'r') as _source:\n"
            "    _program = compile(_source.read(), __file__, 'exec')\n"
            "exec(_program)\n").encode("utf-8")


def import_python_file(plan: PythonImport) -> Path:
    """Apply a confirmed plan, keeping the original file if sketch setup fails."""
    if inspect_python_import(plan.source) != plan:
        raise ValueError("The Python file changed. Select it again before importing.")
    create_folder = plan.folder != plan.source.parent
    move_file = create_folder or plan.destination.name != plan.source.name
    entry = plan.folder / "main.py"
    loader = _entry_point(plan.destination.name) if plan.micropython and plan.destination.name != "main.py" else None
    if create_folder:
        plan.folder.mkdir(exist_ok=False)
    moved = wrote_loader = False
    try:
        if move_file:
            rename_exclusive(plan.source, plan.destination)
            moved = True
        if loader:
            with entry.open("xb") as stream:
                stream.write(loader)
            wrote_loader = True
        if plan.micropython:
            ensure_project_venv(plan.folder)
        return plan.destination
    except Exception:
        if moved:
            try:
                rename_exclusive(plan.destination, plan.source)
            except OSError as error:
                raise OSError(f"The source file is still at {plan.destination}.") from error
        if wrote_loader:
            try:
                if not entry.is_symlink() and entry.read_bytes() == loader:
                    entry.unlink()
            except OSError:
                pass
        if create_folder:
            try:
                plan.folder.rmdir()
            except OSError:
                pass  # Keep files added while the wizard was preparing the project.
        raise
