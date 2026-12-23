"""An Arduino sketch: its main file, the files beside it, and the folder MCU Flasher shares with the simulator."""

from dataclasses import dataclass, field, replace
from pathlib import Path
import re

from main.core.file_utils import WEB_EXTENSIONS, WEB_FOLDER, is_app_instruction_note, write_source_text
from main.core.ghost_sketch import sketch_name_problem
from main.core.simulator_link import note_saves
from main.core.sketch_project import arduino_entrypoints, defines_asm_main, defines_c_main

ENTRY_EXTENSIONS = (".ino", ".pde")
SOURCE_EXTENSIONS = (".c", ".cpp", ".S", ".h", ".hpp", ".hh", ".tpp", ".ipp", ".inc")
NOTE_EXTENSIONS = (".md", ".txt", ".html", ".css", ".js")
WEB_BUNDLE_EXTENSIONS = (*WEB_EXTENSIONS, ".htm")
SOURCE_LIMIT = 2 * 1024 * 1024
BOM = b"\xef\xbb\xbf"
WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                   *(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in "123456789¹²³")}


@dataclass(frozen=True)
class Sketch:
    text: str
    name: str = "Blink.ino"
    files: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if (not isinstance(self.text, str) or not isinstance(self.name, str)
                or Path(self.name).suffix not in ENTRY_EXTENSIONS or sketch_name_problem(Path(self.name).stem)
                or not _file_name(self.name) or not isinstance(self.files, dict)):
            raise ValueError("Invalid Arduino sketch entry point.")
        seen = {self.name.casefold()}
        for name, source in self.files.items():
            if not isinstance(name, str) or not isinstance(source, str):
                raise ValueError("Invalid Arduino companion source.")
            if not belongs(name) or name.casefold() in seen:
                raise ValueError(f"Invalid or duplicate Arduino companion source: {name}")
            seen.add(name.casefold())

    def all(self) -> dict[str, str]:
        return {self.name: self.text, **self.files}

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
        folder = root / Path(self.name).stem
        folder.mkdir()
        for name, text in self.all().items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return folder


def belongs(name: str) -> bool:
    """Whether a sketch keeps a file at this path: MCU Flasher's root files, code under src and web files in data."""
    parts, suffix = name.split("/"), Path(name).suffix
    if not all(map(_file_name, parts)):
        return False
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


class SketchFolder:
    """A sketch folder, with the content every file had when it was last read or written here."""

    def __init__(self, root: Path, entry: str):
        self.root, self.entry = root, entry
        self.linked = False  # its .mcusim points at this folder's sketch
        self.disk: dict[str, bytes] = {}
        self._stamp = self._circuit_stamp = None

    @classmethod
    def open(cls, path: Path) -> "SketchFolder":
        path = path.resolve(strict=True)
        root = path if path.is_dir() else path.parent
        entry = next((root.name + suffix for suffix in ENTRY_EXTENSIONS if (root / (root.name + suffix)).is_file()), None)
        if entry is None or path.is_file() and path.suffix not in (*ENTRY_EXTENSIONS, ".mcusim"):
            raise ValueError("Choose an Arduino .ino file or a folder containing its matching sketch.")
        folder = cls(root, entry)
        folder.read()
        return folder

    @classmethod
    def create(cls, parent: Path, name: str, sketch: Sketch) -> "SketchFolder":
        """Give a sketch its own folder. A taken name becomes "name (1)", "name (2)" and so on, as in MCU Flasher."""
        from main.core.constants import is_application_codebase_dir

        if problem := sketch_name_problem(name):
            raise ValueError(problem)
        if not parent.is_dir() or is_application_codebase_dir(parent):
            raise ValueError("Choose an existing folder outside MCU Flasher to save the sketch in.")
        root, number = parent / name, 1
        while root.exists() or root.is_symlink():
            root, number = parent / f"{name} ({number})", number + 1
        folder = cls(root, f"{root.name}.ino")
        folder.write(replace(sketch, name=folder.entry))
        return folder

    @property
    def circuit(self) -> Path:
        return self.root / f"{Path(self.entry).stem}.mcusim"

    def moved_to(self, root: Path) -> "SketchFolder":
        """Keep the saved text when its folder, main sketch and circuit have been renamed together."""
        folder = SketchFolder(root, root.name + Path(self.entry).suffix)
        folder.linked = self.linked
        folder.disk = {folder.entry if name == self.entry else name: text for name, text in self.disk.items()}
        folder.mark_circuit()
        return folder

    def _read_circuit_stamp(self):
        try:
            info = self.circuit.stat()
        except OSError:
            return None
        return info.st_mtime_ns, info.st_size

    def mark_circuit(self) -> None:
        """The open circuit and the .mcusim are the same now, or the person chose to keep the open one."""
        self._circuit_stamp = self._read_circuit_stamp()

    def circuit_changed(self) -> bool:
        """Whether something else, such as a cloud pull in MCU Flasher, replaced the .mcusim."""
        stamp = self._read_circuit_stamp()
        return stamp is not None and stamp != self._circuit_stamp

    def _paths(self) -> dict[str, Path]:
        src, web = self.root / "src", self.root / WEB_FOLDER
        found = [*self.root.iterdir(), *(web.iterdir() if web.is_dir() and not web.is_symlink() else ()),
                 *(src.rglob("*") if src.is_dir() and not src.is_symlink() else ())]
        named = {path.relative_to(self.root).as_posix(): path for path in sorted(found)}
        return {name: path for name, path in named.items()
                if not path.name.startswith(".") and belongs(name) and path.is_file() and not path.is_symlink()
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
                raise ValueError("The Arduino sketch sources exceed the 2 MiB project limit.")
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
            raise ValueError("The Arduino sketch entry point could not be read.")
        return Sketch(texts.pop(self.entry), self.entry, texts)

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
            results.append(Sketch(text, mine.name, files))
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

    def keep_circuit(self) -> None:
        """Copy a .mcusim from before it was linked to the folder into bak, with the sketch it holds."""
        from main.core.project_bak import available_bak_name, ensure_bak_directory
        import shutil

        if self.circuit.is_file():
            shutil.copy2(self.circuit, available_bak_name(ensure_bak_directory(self.root), self.circuit.name))
