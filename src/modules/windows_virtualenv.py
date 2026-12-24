"""Environment creation for the app's embeddable Windows Python."""
from __future__ import annotations

import contextlib
import csv
import hashlib
import os
import shutil
import sys
from pathlib import Path

from src.modules.bootstrap_platformio import extended_windows_path
from src.modules.platform_runtime import app_cache_dir


# Immutable PyPA release asset with the virtualenv dependencies and pip seed.
VIRTUALENV_URL = "https://github.com/pypa/virtualenv/releases/download/21.17.2/virtualenv.pyz"
VIRTUALENV_SIZE = 8_934_551
VIRTUALENV_SHA256 = "67a3d5bcf51f1af4971536d88ca6ca396934f15648965a7c3ebac7baaaee8286"

# Files of the Qt wheels that only a debugger or a debug build reads; the release ZIP leaves them out.
QT_DEBUG_ONLY = (".pdb", ".debug.pak", ".debug.bin", ".obj")


def embeddable_python(base: Path) -> bool:
    """The portable distribution opts into isolated paths through its ._pth."""
    return sys.platform == "win32" and any(base.parent.glob("python*._pth"))


def verified_zipapp(path: Path) -> bool:
    try:
        if path.is_symlink() or path.stat().st_size != VIRTUALENV_SIZE:
            return False
        with path.open("rb") as archive:
            return hashlib.file_digest(archive, "sha256").hexdigest() == VIRTUALENV_SHA256
    except OSError:
        return False


def virtualenv_arguments(base: Path, root: Path, *, copies: bool = False) -> list[str]:
    # Windows environments always get real copies. virtualenv otherwise makes
    # symlinks where it may, and on a network share (\\server\share, a mapped
    # drive) those arrive as empty files: python.exe then fails to start with
    # 0xC0000715 because python314.dll is 0 bytes.
    copies = copies or sys.platform == "win32"
    archive = base.parent / "virtualenv.pyz"
    if verified_zipapp(archive):
        # CPython's ._pth also excludes a directly invoked zipapp from sys.path.
        # run_path supplies exactly that archive and its original argument list.
        launcher = ["-c", "import runpy, sys; sys.argv = sys.argv[1:]; "
                    "runpy.run_path(sys.argv[0], run_name='__main__')", str(archive)]
    else:
        # Earlier installations already prepared virtualenv in site-packages.
        launcher = ["-m", "virtualenv"]
    return [*launcher, "--no-periodic-update", "--no-download",
            "--app-data", str(app_cache_dir() / "virtualenv"), "--python", str(base),
            *(["--copies"] if copies else []), str(root)]


def give_own_interpreter(base: Path, root: Path) -> bool:
    """Put a whole Python into an environment whose python.exe only starts the base Python; True if it did.

    virtualenv makes it so when the base Python carries Lib/venv, as the release ZIP of December 23 and the
    full Python of older ones did. The embeddable base's ._pth then rules the environment too: a script's own
    folder and every PYTHON... setting are ignored, and MCU Lite's worker found none of its modules.
    """
    scripts = root / "Scripts"
    if not embeddable_python(base) or (scripts / "python3.dll").is_file():
        return False
    libraries = sorted((file for file in base.parent.iterdir() if file.suffix.lower() in (".dll", ".pyd")),
                       key=lambda file: file.name.lower() == "python3.dll")
    programs = [(base.with_name(f"{name}.exe"), f"{name}{three}.exe") for name in ("pythonw", "python") for three in ("3", "")]
    # python3.dll comes last: until it is there, the next start does all of this again.
    for source, name in [*((file, file.name) for file in libraries[:-1]), *programs, (libraries[-1], libraries[-1].name)]:
        target, fresh, old = scripts / name, scripts / f"{name}.new", scripts / f"{name}.old"
        shutil.copyfile(source, fresh)
        if target.is_file():
            os.replace(target, old)  # Windows renames a running program, but does not replace it.
        os.replace(fresh, target)
        with contextlib.suppress(OSError):
            old.unlink(missing_ok=True)
    return True


def reuse_bundled_qt(base: Path, target: Path) -> int:
    """Put the Qt wheels of the release ZIP's Python into env's site-packages instead of downloading 260 MB again.

    Only whole wheels, exactly as their own RECORD lists them, and never beside another version: copying
    single folders once mixed versions. In any doubt this returns 0 and pip installs Qt. Files are
    hard-linked (copied where a drive cannot), and pip replaces files, it never writes into them. The
    metadata comes last, so the next start completes one that was ended part-way.
    """
    def wheels(site):
        return {info.name.lower(): info for info in site.glob("*.dist-info")
                if info.name.lower().startswith(("pyside6", "shiboken6"))}

    base, target = Path(extended_windows_path(base)), Path(extended_windows_path(target))
    found = wheels(base)
    names = [name.partition("-")[0] for name in found]
    versions = {tuple(name.partition("-")[2].split(".")[:3]) for name in found}
    main = next((info.name for name, info in found.items() if name.startswith("pyside6-")), None)
    if (main is None or "shiboken6" not in names or len(set(names)) != len(names) or len(versions) != 1
            or not wheels(target).keys() <= found.keys() or (target / main / "RECORD").is_file()):
        return 0
    files = []
    for info in found.values():
        with open(info / "RECORD", encoding="utf-8", newline="") as record:
            for name, _digest, size in csv.reader(record):
                source = base / name
                if name.startswith("..") or (name.lower().endswith(QT_DEBUG_ONLY) and not source.is_file()):
                    continue  # Console scripts belong to the Python they were installed for.
                if not source.is_file() or (size and source.stat().st_size != int(size)):
                    return 0
                files.append(name)
    files.sort(key=lambda name: (".dist-info/" in name, name.startswith(main), name.endswith("/RECORD")))
    for folder in {(target / name).parent for name in files}:
        folder.mkdir(parents=True, exist_ok=True)
    for name in files:
        source, copy = base / name, target / name
        try:
            os.link(source, copy)
        except OSError:  # Already there from an interrupted start, or a drive without hard links.
            if not copy.is_file() or copy.stat().st_size != source.stat().st_size:
                shutil.copyfile(source, copy)
    return len(found)
