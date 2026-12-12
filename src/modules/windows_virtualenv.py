"""Environment creation for the app's embeddable Windows Python."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from src.modules.platform_runtime import app_cache_dir


# Immutable PyPA release asset with the virtualenv dependencies and pip seed.
VIRTUALENV_URL = "https://github.com/pypa/virtualenv/releases/download/21.17.2/virtualenv.pyz"
VIRTUALENV_SIZE = 8_934_551
VIRTUALENV_SHA256 = "67a3d5bcf51f1af4971536d88ca6ca396934f15648965a7c3ebac7baaaee8286"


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
