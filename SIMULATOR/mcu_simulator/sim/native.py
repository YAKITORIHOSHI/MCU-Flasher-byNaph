"""The fast build of a processor core (``core.py``), which setup copies from ``prebuilt`` into the runtime."""

from hashlib import sha256
from importlib import import_module
from pathlib import Path
from sysconfig import get_config_var

from . import host


def core_path(package: Path) -> Path:
    """Where the build for this source and this Python is. Any change to the source leads to another folder."""
    sources = (package / "core.py", package / "core.pxd")
    version = sha256(b"".join(source.read_bytes() for source in sources)).hexdigest()[:16]
    return host.PRIVATE_RUNTIME / f"{package.name}-native" / version / f"core{get_config_var('EXT_SUFFIX')}"


def prefer_fast(package: str, path: list) -> None:
    """Import a package's ``core`` from that build where it is there and loads."""
    try:
        native = core_path(Path(path[0]))
    except OSError:
        return
    if native.is_file():
        path.insert(0, str(native.parent))
        try:
            import_module(f"{package}.core")
        except (ImportError, OSError):
            path.pop(0)
