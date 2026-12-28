"""Where parts keep their files, such as the card of an SD module: in the project, so they go where it goes.

``<project>/.components/<kind>`` holds them, with one folder for each kind of file. Until a project is saved, its parts use
a reserve folder of the app. What a part left there comes along when the project has no file of that name yet."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

COMPONENTS = ".components"


class PartFiles:
    """The files of one window's parts. ``project`` gives the folder of its saved project, or None."""

    def __init__(self, project=lambda: None):
        self._project = project
        self._made: set[Path] = set()  # in the reserve, by a project that is not saved yet

    def folder(self, kind: str, reserve: Path) -> Path:
        project = self._project()
        return reserve if project is None else project / COMPONENTS / kind

    def chosen(self, typed: str, kind: str, reserve: Path) -> Path:
        """The folder that a person typed. One of a project that was moved or renamed since stands for the usual one."""
        folder = Path(os.path.expanduser(typed.strip())) if typed.strip() else None
        if folder is None or re.split(r"[\\/]+", str(folder))[-2:] == [COMPONENTS, kind] and not folder.is_dir():
            return self.folder(kind, reserve)
        return folder

    def fetch(self, kind: str, name: str, reserve: Path, keep_free: int = 0) -> None:
        """Get a file that this project's part had in the reserve. Its own files move, and older ones are copied, since
        another project may use them too. Raises OSError when there is no room."""
        kept, folder = reserve / name, self.folder(kind, reserve)
        if folder == reserve:
            if not kept.exists():
                self._made.add(kept)
            return
        if (folder / name).exists() or not kept.is_file():
            return
        folder.mkdir(parents=True, exist_ok=True)
        if kept in self._made:
            try:
                os.replace(kept, folder / name)
                return
            except OSError:
                pass  # on another drive, or open in another window
        if shutil.disk_usage(folder).free < kept.stat().st_size + keep_free:
            raise OSError(None, f"the drive of {folder} has no room for it")
        part = folder / f"{name}.part"
        try:
            shutil.copyfile(kept, part)
            os.replace(part, folder / name)
        except OSError:
            part.unlink(missing_ok=True)
            raise
