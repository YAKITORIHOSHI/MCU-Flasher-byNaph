"""Sketches, the folders they are saved in, and the simulator project that keeps one such folder for each board."""

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path
import os
import re
import shutil
import tempfile
import threading
import time

from main.core.file_utils import WEB_EXTENSIONS, WEB_FOLDER, is_app_instruction_note, write_source_text
from main.core import secret_keys
from main.core.cloud_sketch_service import LINK_NAME, folder_entry, read_project_link
from main.core.constants import PROJECT_BUILD_CACHE_DIR, is_application_codebase_dir
from main.core.ghost_sketch import sketch_name_problem
from main.core.simulator_link import find_simulator, note_saves
from main.core.sketch_project import arduino_entrypoints, defines_asm_main, defines_c_main, read_entry
from src.modules.platform_runtime import app_cache_dir

ENTRY_EXTENSIONS = (".ino", ".pde")
C_MAIN, PYTHON, PYTHON_MAIN = ".c", ".py", "main.py"  # the main file of a sketch in plain C, and of one in MicroPython
SOURCE_EXTENSIONS = (".c", ".cpp", ".S", ".h", ".hpp", ".hh", ".tpp", ".ipp", ".inc")
NOTE_EXTENSIONS = (".md", ".txt", ".html", ".css", ".js")
WEB_BUNDLE_EXTENSIONS = (*WEB_EXTENSIONS, ".htm")
SOURCE_LIMIT = 2 * 1024 * 1024
CIRCUIT = ".mcusim"
GHOST_STORE = "simulator-ghosts"  # the folder of the app's cache for projects that were never saved
SKETCHES = "sketches"  # the folder of a simulator project that holds the boards' sketches
BOM = b"\xef\xbb\xbf"
WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                   *(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in "123456789¹²³")}


@dataclass(frozen=True)
class Sketch:
    text: str
    name: str = "Blink.ino"  # the main file, called as the sketch itself, or main.py
    files: dict[str, str] = field(default_factory=dict)
    title: str = ""  # the name of a MicroPython sketch, which its main file cannot tell

    def __post_init__(self):
        if (not isinstance(self.text, str) or not isinstance(self.name, str) or not isinstance(self.title, str)
                or not (Path(self.name).suffix in (*ENTRY_EXTENSIONS, C_MAIN) or self.name == PYTHON_MAIN)
                or sketch_name_problem(self.label) or not _file_name(self.name) or not isinstance(self.files, dict)):
            raise ValueError("Invalid sketch entry point.")
        seen = {self.name.casefold()}
        for name, source in self.files.items():
            if not isinstance(name, str) or not isinstance(source, str):
                raise ValueError("Invalid companion source.")
            if not belongs(name, self.is_python) or name.casefold() in seen:
                raise ValueError(f"Invalid or duplicate companion source: {name}")
            seen.add(name.casefold())

    @property
    def is_python(self) -> bool:
        return self.name == PYTHON_MAIN

    @property
    def label(self) -> str:
        """The name of the sketch and of its folder."""
        return self.title if self.is_python and self.title else Path(self.name).stem

    def all(self) -> dict[str, str]:
        return {self.name: self.text, **self.files}

    def digest(self) -> str:
        """The same for equal code, whatever the main sketch is called."""
        return sha256("\0".join((self.text, *(part for row in sorted(self.files.items()) for part in row)))
                      .encode("utf-8", "replace")).hexdigest()

    def code(self) -> "Sketch":
        """What a build depends on. Editing a Markdown note never makes compiled code out of date."""
        return replace(self, files={name: text for name, text in self.files.items()
                                    if not name.lower().endswith(".md")})

    def mains(self) -> list[str]:
        """Every file that claims to be the main sketch, by MCU Flasher's rules."""
        found = []
        for name, text in self.all().items():
            suffix = Path(name).suffix
            source = text.encode("utf-8", "replace")
            if "/" in name:
                continue
            if (suffix in ENTRY_EXTENSIONS and all(arduino_entrypoints(source).values())
                    or suffix == ".c" and defines_c_main(source) or suffix == ".S" and defines_asm_main(source)):
                found.append(name)
        return found

    def stage(self, root: Path) -> Path:
        folder = root / self.label
        folder.mkdir()
        for name, text in self.all().items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return folder


def belongs(name: str, python: bool = False) -> bool:
    """Whether a sketch keeps a file at this path: MCU Flasher's root files, code under src and web files in data.
    A MicroPython sketch has its modules beside main.py, and no C or C++."""
    parts, suffix = name.split("/"), Path(name).suffix
    if not all(map(_file_name, parts)):
        return False
    if python:
        return is_web_bundle_file(name) or len(parts) == 1 and (suffix == PYTHON or suffix.lower() in NOTE_EXTENSIONS)
    if len(parts) == 1:
        return suffix in (*ENTRY_EXTENSIONS, *SOURCE_EXTENSIONS) or suffix.lower() in NOTE_EXTENSIONS
    return parts[0] == "src" and suffix in SOURCE_EXTENSIONS or is_web_bundle_file(name)


def is_web_bundle_file(name: str) -> bool:
    path = Path(name)
    return path.parent == Path(WEB_FOLDER) and path.suffix.lower() in WEB_BUNDLE_EXTENSIONS


def _file_name(name: str) -> bool:
    return (bool(name) and not name.endswith((".", " "))
            and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            and name.partition(".")[0].rstrip().upper() not in WINDOWS_DEVICES)


def _text(payload: bytes) -> str:
    return payload.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def find_entry(root: Path) -> str | None:
    """The main file of a sketch folder, in the order that MCU Flasher looks for it."""
    for suffix in ENTRY_EXTENSIONS:
        if (root / (root.name + suffix)).is_file():
            return root.name + suffix
    named = root / (root.name + C_MAIN)
    try:
        if named.is_file() and defines_c_main(read_entry(named)):
            return named.name
        return PYTHON_MAIN if (root / PYTHON_MAIN).is_file() and not any(root.glob("*.ino")) else None
    except (OSError, ValueError):
        return None


class SketchFolder:
    """A sketch folder, with the content every file had when it was last read or written here."""

    def __init__(self, root: Path, entry: str):
        self.root, self.entry = root, entry
        self.disk: dict[str, bytes] = {}
        self.seen = ""  # digest of the code that a board copied from here, when it did
        self.seen_circuit = None  # digest of the circuit that was beside it then
        self._stamp = None

    @classmethod
    def open(cls, path: Path) -> "SketchFolder":
        path = path.resolve(strict=True)
        root = path if path.is_dir() else path.parent
        entry = find_entry(root)
        if entry is None or path.is_file() and path.suffix not in (*ENTRY_EXTENSIONS, C_MAIN, PYTHON, CIRCUIT):
            raise ValueError("Choose a sketch folder, or the main file in it: a .ino or .c with the folder's name, or main.py.")
        folder = cls(root, entry)
        folder.read()
        return folder

    @classmethod
    def create(cls, parent: Path, name: str, sketch: Sketch) -> "SketchFolder":
        """Give a sketch its own folder. A taken name becomes "name (1)", "name (2)" and so on, as in MCU Flasher."""
        root = _free_folder(parent, name)
        folder = cls(root, PYTHON_MAIN if sketch.is_python else
                     root.name + (C_MAIN if Path(sketch.name).suffix == C_MAIN else ".ino"))
        folder.write(replace(sketch, name=folder.entry, title=folder.title))
        return folder

    @property
    def title(self) -> str:
        """The name that a MicroPython sketch has from its folder. Any other has it from its main file."""
        return self.root.name if self.entry == PYTHON_MAIN else ""

    @property
    def circuit(self) -> Path:
        """A circuit beside the sketch, as the cloud keeps it and older versions saved it."""
        return self.root / f"{self.title or Path(self.entry).stem}{CIRCUIT}"

    def circuit_digest(self) -> str:
        """The same until the Cloud brings another circuit beside the sketch. Nothing when there is none."""
        try:
            return sha256(self.circuit.read_bytes()).hexdigest()
        except OSError:
            return ""

    def _paths(self) -> dict[str, Path]:
        src, web = self.root / "src", self.root / WEB_FOLDER
        found = [*self.root.iterdir(), *(web.iterdir() if web.is_dir() and not web.is_symlink() else ()),
                 *(src.rglob("*") if src.is_dir() and not src.is_symlink() else ())]
        named = {path.relative_to(self.root).as_posix(): path for path in sorted(found)}
        return {name: path for name, path in named.items()
                if not path.name.startswith(".") and belongs(name, self.entry == PYTHON_MAIN) and path.is_file() and not path.is_symlink()
                and not is_app_instruction_note(path)}

    def _signature(self, paths) -> dict:
        return {name: ((info := path.stat()).st_mtime_ns, info.st_size) for name, path in paths.items()}

    def read(self) -> dict[str, str]:
        """Read the folder again and return the files' text."""
        paths = self._paths()
        stamp, disk, remaining = self._signature(paths), {}, SOURCE_LIMIT
        optional = {name for name in paths if is_web_bundle_file(name) or Path(name).suffix.lower() in NOTE_EXTENSIONS}
        for name in sorted(paths, key=optional.__contains__):
            with paths[name].open("rb") as source:
                payload = source.read(remaining + 1)
            if len(payload) > remaining:
                if name in optional:
                    continue  # A note or page too large for the editor stays on disk as it is.
                raise ValueError("The sketch sources exceed the 2 MiB project limit.")
            try:
                payload.decode("utf-8-sig")
            except UnicodeDecodeError:
                if name in optional:
                    continue
                raise ValueError(f"{name} is not UTF-8 text. Save it as UTF-8, then open the sketch again.") from None
            remaining -= len(payload)
            disk[name] = payload
        self.disk, self._stamp = disk, stamp
        return self.texts()

    def texts(self) -> dict[str, str]:
        return {name: _text(payload) for name, payload in self.disk.items()}

    def sketch(self) -> Sketch:
        texts = self.texts()
        if self.entry not in texts:
            raise ValueError("The sketch entry point could not be read.")
        return Sketch(texts.pop(self.entry), self.entry, texts, self.title)

    def unsaved(self, sketch: Sketch) -> bool:
        return self.texts() != sketch.all()

    def saved(self, name: str, text: str) -> bool:
        return name in self.disk and _text(self.disk[name]) == text

    def changed(self) -> bool:
        """Whether another app, such as MCU Flasher, changed the folder since it was last read or written."""
        try:
            return self._signature(self._paths()) != self._stamp
        except OSError:
            return False  # A folder that is gone or offline keeps what is open here.

    def merge(self, mine: Sketch) -> tuple[Sketch, Sketch, list[str]]:
        """Read the folder again and combine it with the open sketch.

        Returns the result with this window's version of every file both sides changed, the same with the
        folder's version, and the names of those files."""
        base, ours = self.texts(), mine.all()
        theirs = self.read()
        keep, take, both = {}, {}, []
        for name in dict.fromkeys((*ours, *theirs)):
            was, here, there = base.get(name), ours.get(name), theirs.get(name)
            if there == was or there == here:
                keep[name] = take[name] = here
            elif here == was:
                keep[name] = take[name] = there
            else:
                both.append(name)
                keep[name], take[name] = here, there
        results = []
        for files in (keep, take):
            files = {name: text for name, text in files.items() if text is not None}
            text = files.pop(mine.name, mine.text)  # The main sketch never closes under the person editing it.
            results.append(Sketch(text, mine.name, files, mine.title))
        return *results, both

    def write(self, sketch: Sketch) -> None:
        """Save what changed. A file another app changed since it was read raises instead of being replaced."""
        if not self.root.is_dir():
            self.disk.clear()  # Moved or deleted while open: write everything again.
        for name, text in sketch.all().items():
            self.put(name, text)
        self._stamp = self._signature(self._paths())

    def put(self, name: str, text: str) -> None:
        old = self.disk.get(name)
        if old is not None and _text(old) == text:
            return
        payload = text.replace("\n", "\r\n") if old and b"\r\n" in old else text
        if old and old.startswith(BOM):
            payload = "\ufeff" + payload
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        note_saves(self.root, {name: text})
        write_source_text(path, payload, expected=old)
        self.disk[name] = payload.encode("utf-8")

    def add(self, name: str, text: str) -> None:
        if (self.root / name).exists():
            raise ValueError(f"File '{Path(name).name}' already exists.")
        self.put(name, text)
        self._stamp = self._signature(self._paths())

    def rename(self, old: str, new: str) -> None:
        target = self.root / new
        if target.exists() and old.casefold() != new.casefold():
            raise ValueError(f"File '{target.name}' already exists.")
        target.parent.mkdir(parents=True, exist_ok=True)
        note_saves(self.root, {old: None, new: _text(self.disk[old])})
        (self.root / old).rename(target)
        self.disk[new] = self.disk.pop(old)
        self._stamp = self._signature(self._paths())

    def delete(self, name: str) -> None:
        """Move a file to the sketch's hidden bak folder, as MCU Flasher does."""
        from main.core.project_bak import move_to_bak

        note_saves(self.root, {name: None})
        move_to_bak(self.root, self.root / name)
        self.disk.pop(name, None)
        self._stamp = self._signature(self._paths())

    def become(self, sketch: Sketch) -> None:
        """Take an empty sketch in another language, whose main file is another one."""
        old, self.entry = self.entry, PYTHON_MAIN if sketch.is_python else self.root.name + Path(sketch.name).suffix
        if self.entry != old:
            note_saves(self.root, {old: None})
            (self.root / old).unlink(missing_ok=True)
            self.disk.pop(old, None)
        self.write(replace(sketch, name=self.entry, title=self.title))

    def rename_folder(self, name: str) -> None:
        """Give the sketch another name: its folder and its main file."""
        if problem := sketch_name_problem(name):
            raise ValueError(problem)
        target = self.root.with_name(name)
        entry = self.entry if self.entry == PYTHON_MAIN else name + Path(self.entry).suffix
        if target.exists() and not target.samefile(self.root):
            raise ValueError(f"{name} already exists. Choose another name.")
        if entry.casefold() != self.entry.casefold() and (self.root / entry).exists():
            raise ValueError(f"{entry} already exists in this sketch. Choose another name.")
        self.root.rename(target)
        self.root = target
        (target / self.entry).rename(target / entry)
        self.disk = {entry if key == self.entry else key: text for key, text in self.disk.items()}
        self.entry = entry
        self._stamp = self._signature(self._paths())


def _free_folder(parent: Path, name: str) -> Path:
    """Where ``name`` can go in ``parent``. A taken name becomes "name (1)", "name (2)" and so on."""
    if problem := sketch_name_problem(name):
        raise ValueError(problem)
    if not parent.is_dir() or is_application_codebase_dir(parent):
        raise ValueError("Choose an existing folder outside MCU Flasher to save in.")
    root, number = parent / name, 1
    while root.exists() or root.is_symlink():
        root, number = parent / f"{name} ({number})", number + 1
    return root


@dataclass
class BoardSketch:
    """The sketch that one board runs."""
    sketch: Sketch
    folder: SketchFolder | None = None  # its own folder in the project
    origin: SketchFolder | None = None  # the sketch it was copied from, which MCU Flasher may go on editing
    unstarted: bool = False  # a new board's sketch, whose language nobody has chosen yet


class Replaced(RuntimeError):
    """Something else wrote a newer circuit into the project."""


class ProjectFolder:
    """A simulator project: the circuit, and an ordinary sketch folder for each board under ``sketches``."""

    def __init__(self, circuit: Path):
        self.circuit = circuit
        self._stamp, self._stamping = None, threading.Lock()

    @classmethod
    def create(cls, parent: Path, name: str) -> "ProjectFolder":
        root = _free_folder(parent, name)
        (root / SKETCHES).mkdir(parents=True)
        return cls(root / f"{root.name}{CIRCUIT}")

    @property
    def root(self) -> Path:
        return self.circuit.parent

    def names(self) -> list[str]:
        """The sketches in the project, whether a board runs them or not."""
        places = (self.root / SKETCHES).iterdir() if (self.root / SKETCHES).is_dir() else ()
        return sorted((place.name for place in places if not place.is_symlink() and place.is_dir() and find_entry(place)),
                      key=str.casefold)

    def sketch_folder(self, name: str) -> SketchFolder:
        if not isinstance(name, str) or not _file_name(name) or (self.root / SKETCHES / name).is_symlink():
            raise ValueError("Invalid sketch folder.")
        return SketchFolder.open(self.root / SKETCHES / name)

    def add(self, sketch: Sketch, origin: SketchFolder | None = None) -> SketchFolder:
        """Give a sketch its own folder here. One that was copied from ``origin`` keeps that folder's other files."""
        (self.root / SKETCHES).mkdir(exist_ok=True)
        folder = SketchFolder.create(self.root / SKETCHES, sketch.label, sketch)
        if origin is not None and origin.root.is_dir():
            for place, folders, files in os.walk(origin.root):
                here = Path(place).relative_to(origin.root)
                folders[:] = [name for name in folders if not name.startswith(".") and not (Path(place) / name).is_symlink()
                              and (here.parts or name not in ("bak", "build", SKETCHES))]
                for name in files:
                    source, target = Path(place) / name, folder.root / here / name
                    if (name.startswith(".") or source.is_symlink() or target.exists()
                            or not here.parts and source.suffix == CIRCUIT or is_app_instruction_note(source)
                            or (here / name).as_posix() in origin.disk):
                        continue  # the code itself is written already, without what was deleted from it here
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
            keys = secret_keys.local_path(origin.root)
            if keys.is_file():  # still sealed for this computer
                secret_keys.local_path(folder.root).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(keys, secret_keys.local_path(folder.root))
            if (folder.root.name, folder.entry) == (origin.root.name, origin.entry) and (origin.root / LINK_NAME).is_file():
                shutil.copy2(origin.root / LINK_NAME, folder.root / LINK_NAME)  # it pushes and pulls from here too
        return folder

    def rename(self, name: str, folders) -> None:
        """Rename the project, its circuit and where its open ``folders`` are."""
        root, target = self.root, self.root.with_name(name)
        if target.exists() and not target.samefile(root):
            raise ValueError(f"{name} already exists. Choose another name.")
        root.rename(target)
        circuit = target / self.circuit.name
        if circuit.stem == root.name:
            circuit = circuit.rename(target / f"{name}{CIRCUIT}")
        self.circuit = circuit
        for folder in folders:
            folder.root = target / folder.root.relative_to(root)
        self.mark()

    def _read_stamp(self):
        try:
            info = self.circuit.stat()
        except OSError:
            return None
        return info.st_mtime_ns, info.st_size

    def mark(self) -> None:
        """The open circuit and the file are the same now, or the person chose to keep the open one."""
        self._stamp = self._read_stamp()

    def _renamed(self) -> Path | None:
        """The circuit under its new name, after a pull brought the project back from a computer where it was renamed."""
        if self.circuit.is_file() or (link := read_project_link(self.root)) is None:
            return None
        names = [entry[0] for entry in map(folder_entry, link["files"]) if entry is not None]
        return next((self.root / name for name in names if "/" not in name and name.lower().endswith(CIRCUIT)
                     and (self.root / name).is_file()), None)

    def follow(self) -> None:
        """Go on in the circuit's new file. One that is written under the old name would be a second circuit, and nobody
        could tell which of them opens next."""
        self.circuit = self._renamed() or self.circuit

    def _replaced(self) -> bool:
        stamp = self._read_stamp()
        return stamp != self._stamp if stamp is not None else self._renamed() is not None

    def changed(self) -> bool:
        """Whether something else, such as a file sync or a pull, replaced the circuit."""
        if not self._stamping.acquire(blocking=False):
            return False  # the project saves itself at this moment, and nobody has to wait for that
        try:
            return self._replaced()
        finally:
            self._stamping.release()

    @contextmanager
    def replacing(self):
        """Around the moment in which another thread puts a new circuit in its place. What came from outside stays."""
        with self._stamping:
            if self._replaced():
                raise Replaced(f"{self.circuit.name} was replaced outside the Simulator.")
            yield
            self.mark()


class GhostFolder(ProjectFolder):
    """Where the files of an unsaved project are while an assistant works on it: a folder in the app's own cache."""

    @classmethod
    def make(cls) -> "GhostFolder":
        store = app_cache_dir() / GHOST_STORE
        store.mkdir(parents=True, exist_ok=True)
        for left in store.glob("ghost-*"):  # from a Simulator that was killed a week ago or more
            if time.time() - left.stat().st_mtime > 7 * 86400 and not find_simulator(left / "GhostSketch"):
                shutil.rmtree(left, ignore_errors=True)
        return cls.create(Path(tempfile.mkdtemp(prefix="ghost-", dir=store)), "GhostSketch")

    def changed(self) -> bool:
        return False  # its circuit is only a copy of the open one

    def has_notes(self) -> bool:
        """Whether something is here that belongs to no board, such as a plan that the assistant wrote."""
        own = {SKETCHES, "AGENTS.md", self.circuit.name}
        return any(path.name not in own and not path.name.startswith(".") for path in self.root.iterdir())

    def publish(self, parent: Path, name: str, folders) -> ProjectFolder:
        """Copy the project to the place that the person chose, and move its open ``folders`` there."""
        root = _free_folder(parent, name)
        try:
            shutil.copytree(self.root, root, symlinks=True)
            circuit = (root / self.circuit.name).rename(root / f"{root.name}{CIRCUIT}")
        except OSError:
            shutil.rmtree(root, ignore_errors=True)
            raise
        for folder in folders:
            folder.root = root / folder.root.relative_to(self.root)
        project = ProjectFolder(circuit)
        project.mark()
        return project

    def remove(self) -> None:
        shutil.rmtree(self.root.parent, ignore_errors=True)
