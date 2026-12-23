"""AVR core package (ATmega328P first)."""

from hashlib import sha256
from pathlib import Path
from sysconfig import get_config_var

from .. import host


def native_core_path() -> Path:
    package = Path(__file__).resolve().parent
    sources = (package / "core.py", package / "core.pxd")
    version = sha256(b"".join(source.read_bytes() for source in sources)).hexdigest()[:16]
    return host.PRIVATE_RUNTIME / "avr-native" / version / f"core{get_config_var('EXT_SUFFIX')}"


try:
    _native_core = native_core_path()
except OSError:
    pass
else:
    if _native_core.is_file():
        _native_directory = str(_native_core.parent)
        __path__.insert(0, _native_directory)
        try:
            from . import core
        except (ImportError, OSError):
            __path__.remove(_native_directory)
