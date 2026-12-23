"""Keep finished Arduino builds between runs, so an unchanged sketch starts at once.

``Firmware`` stores each compiled program with the date and size of every file it was built
from. A board core or library that changes later makes the stored copy invalid.
``Workspace`` keeps an ESP32 build folder, so an edited sketch rebuilds only its own code
instead of the whole board core. One build owns a workspace at a time, across all windows.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from PySide6.QtCore import QLockFile

from gui.sketch_project import Sketch
from sim import host

FORMAT = 1
KEPT_BUILDS = 60
WORKSPACES = 3


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _dependencies(build: Path) -> set[str]:
    """Every source and header named by the compiler's .d files."""
    lines = set()
    for listing in build.rglob("*.d"):
        try:
            text = listing.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            if not host.WINDOWS:
                raise
            text = listing.read_text(encoding="mbcs")  # GCC names files in the Windows code page
        # "object.o: source.cpp header.h \" with spaces in a path written as "\ "
        _, _, sources = re.sub(r"\\\r?\n", "\n", text).partition(": ")
        lines.update(sources.splitlines())
    paths = {name for line in lines for name in re.split(r"(?<!\\)\s+", line)
             if name and not name.endswith(":")}
    return {name.replace("\\ ", " ").replace("\\#", "#").replace("$$", "$") for name in paths}


class Firmware:
    """One stored build, named by the sketch, its board and the tools that compile it."""

    def __init__(self, sketch: Sketch, target: str, tools: list[Path], libraries: list[Path], *, key_digest: str = ""):
        self._file = None
        digest = hashlib.sha256()
        installed = [folder for collection in libraries for folder in sorted(collection.iterdir())]
        for value in (FORMAT, target, sketch.name, sketch.text, sorted(sketch.files.items()),
                      [(str(path), _stamp(path)) for path in (*tools, *installed)]):
            digest.update(repr(value).encode("utf-8", "surrogatepass") + b"\0")
        if key_digest:
            digest.update(b"secret-keys:" + key_digest.encode("ascii"))
        if (cache := host.build_cache()) is not None:
            self._file = cache / "firmware" / f"{digest.hexdigest()[:40]}.zip"

    def restore(self, destination: Path) -> str | None:
        """Write the stored program to ``destination`` and return its build report."""
        if self._file is None:
            return None
        try:
            with zipfile.ZipFile(self._file) as stored:
                for name, *stamp in json.loads(stored.read("inputs.json")):
                    if _stamp(Path(name)) != tuple(stamp):
                        return None
                report = stored.read("report.txt").decode("utf-8")
                destination.write_bytes(stored.read("firmware"))
            os.utime(self._file)
            return report
        except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile):
            return None

    def store(self, image: Path, build: Path, root: Path, report: str) -> None:
        if self._file is None:
            return
        try:
            inputs = []
            root = root.resolve()
            for name in _dependencies(build):
                path = Path(name).resolve()
                if path.is_relative_to(root):
                    continue  # the sketch itself, already part of this build's name
                if (stamp := _stamp(path)) is None:
                    return
                inputs.append((str(path), *stamp))
            if not inputs:
                return
            self._file.parent.mkdir(parents=True, exist_ok=True)
            handle, name = tempfile.mkstemp(dir=self._file.parent, suffix=".part")
            try:
                with os.fdopen(handle, "wb") as output, zipfile.ZipFile(
                        output, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as stored:
                    stored.writestr("inputs.json", json.dumps(sorted(inputs)))
                    stored.writestr("report.txt", report)
                    stored.write(image, "firmware")
                os.replace(name, self._file)
            except BaseException:
                Path(name).unlink(missing_ok=True)
                raise
            kept = sorted(self._file.parent.glob("*.zip"), key=lambda path: path.stat().st_mtime, reverse=True)
            for old in kept[KEPT_BUILDS:]:
                old.unlink(missing_ok=True)
        except (OSError, ValueError):
            return  # The build itself succeeded; only its stored copy is missing.


class Workspace:
    """A build folder that outlives the build. ``claim`` returns None when none is free."""

    def __init__(self, path: Path, lock: QLockFile):
        self.path = path
        self._lock = lock
        self._unfinished = path / "unfinished"

    @classmethod
    def claim(cls, name: str) -> Workspace | None:
        if (cache := host.build_cache()) is None:
            return None
        folder = cache / "builds"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
        for number in range(1, WORKSPACES + 1):
            lock = QLockFile(str(folder / f"{name}-{number}.lock"))
            lock.setStaleLockTime(0)  # only a program that has ended leaves a stale lock
            if not lock.tryLock(0):
                continue
            workspace = cls(folder / f"{name}-{number}", lock)
            try:
                workspace._prepare()
                return workspace
            except OSError:
                lock.unlock()
        return None

    def _prepare(self) -> None:
        if self._unfinished.exists():
            # A build that was stopped halfway can leave damaged object files behind.
            shutil.rmtree(self.path)
        self.path.mkdir(exist_ok=True)
        self._unfinished.touch()

    def stage(self, sketch: Sketch) -> Path:
        """Update the sketch folder and leave unchanged files alone, so they are not compiled again."""
        with tempfile.TemporaryDirectory(dir=self.path) as fresh:
            source = sketch.stage(Path(fresh))
            target = self.path / "sketch" / source.name
            for folder in (self.path / "sketch").glob("*"):
                if folder != target:
                    shutil.rmtree(folder)
            target.mkdir(parents=True, exist_ok=True)
            wanted = {path.relative_to(source): path for path in source.rglob("*") if path.is_file()}
            for path in [path for path in target.rglob("*") if path.is_file()]:
                if path.relative_to(target) not in wanted:
                    path.unlink()
            for name, path in wanted.items():
                current = target / name
                if not current.is_file() or current.read_bytes() != path.read_bytes():
                    current.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(path, current)
        return target

    def release(self, *, finished: bool) -> None:
        if finished:
            self._unfinished.unlink(missing_ok=True)
        self._lock.unlock()
