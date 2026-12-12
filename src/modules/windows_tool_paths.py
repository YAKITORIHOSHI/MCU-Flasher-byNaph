"""Keep Windows tool-specific path identities consistent across junctions."""
from __future__ import annotations

import hashlib
import ntpath
import os
import re
import subprocess
import sys
from pathlib import Path
from contextlib import contextmanager
from functools import wraps


def git_child_config(environment, *settings):
    """Scope Git settings to this child and all of its nested Git calls."""
    count = int(environment.get("GIT_CONFIG_COUNT", "0"))
    if count < 0:
        raise ValueError("Invalid GIT_CONFIG_COUNT in bootstrap environment")
    for index, (key, value) in enumerate(settings, start=count):
        environment[f"GIT_CONFIG_KEY_{index}"] = key
        environment[f"GIT_CONFIG_VALUE_{index}"] = value
    environment["GIT_CONFIG_COUNT"] = str(count + len(settings))


def windows_short_path(path: Path) -> Path:
    """Use an existing DOS spelling only after checking it names the same file."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            get_short_path = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
            get_short_path.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
            get_short_path.restype = wintypes.DWORD
            buffer = ctypes.create_unicode_buffer(32768)
            size = get_short_path(str(path), buffer, len(buffer))
            if 0 < size < len(buffer):
                short = Path(buffer.value)
                if short.samefile(path):
                    return short
        except (OSError, AttributeError):
            pass
    return path


def python_install_path(path):
    """Keep pip's target prefix short without changing the actual interpreter."""
    path = Path(path)
    if sys.platform != "win32":
        return path
    if (short := windows_short_path(path)) != path:
        return short
    raw = os.fspath(path)
    if raw.startswith("\\\\") and not raw.startswith(("\\\\?\\", "\\\\.\\")):
        # A network share (\\server\share, or a mapped drive resolved to it)
        # has no 8.3 names, and Windows refuses to load an extension DLL such
        # as PySide6's Shiboken through \\?\UNC ("The parameter is incorrect").
        return path
    # Python and pip support extended paths even when NTFS 8.3 names are off.
    value = os.path.abspath(raw)
    if value.startswith("\\\\?\\"):
        return Path(value)
    return Path("\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\") else "\\\\?\\" + value)


def esp_idf_path_ok(path: Path, limit: int = 90) -> bool:
    value = str(path)
    return len(value) <= limit and value.isascii() and not any(c.isspace() or c in "();" for c in value)


def drive_tool_folder(path: Path, prefix: str) -> Path:
    """A short folder for ``path`` in the app's namespace at the root of its own drive."""
    identity = hashlib.sha256(os.path.normcase(str(path)).encode("utf-8")).hexdigest()[:12]
    return Path(path.anchor) / ".mcuflasher-app" / f"{prefix}-{identity}"


def esp_idf_installation_alias(application: Path, prefix: str = "mpy") -> Path:
    """Give IDF a stable, verified short junction to a folder of the application, on its own drive."""
    application = application.resolve(strict=True)
    drive = application.drive
    if not re.fullmatch(r"[A-Za-z]:", drive):
        raise OSError("The application must be on a local Windows drive to use a short ESP-IDF path.")
    alias = drive_tool_folder(application, prefix)
    namespace = alias.parent
    namespace.mkdir(exist_ok=True)
    attrs = namespace.lstat().st_file_attributes
    if not namespace.is_dir() or attrs & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
        raise OSError(f"The Windows tool namespace is redirected: {namespace}")
    if not os.path.lexists(alias):
        # cmd expands these quoted variables once. Delayed expansion is off,
        # so literal percent or exclamation marks in the install path survive.
        env = dict(os.environ, MCU_IDF_ALIAS=str(alias), MCU_IDF_APP=str(application))
        command = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/cmd.exe"
        command_line = f'"{command}" /d /v:off /c mklink /J "%MCU_IDF_ALIAS%" "%MCU_IDF_APP%"'
        result = subprocess.run(command_line, executable=str(command), cwd=namespace, env=env,
                                stdin=subprocess.DEVNULL,
                                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
        if result.returncode and not os.path.lexists(alias):
            detail = result.stderr.decode("utf-8", "replace").strip()
            raise OSError(detail or f"Windows could not create the ESP-IDF path alias: {alias}")
    if not (alias.lstat().st_reparse_tag == 0xA0000003 and alias.is_dir() and alias.samefile(application)):
        raise OSError(f"The ESP-IDF path alias has a different owner: {alias}")
    from main.core.file_utils import hide_generated_directory
    hide_generated_directory(namespace)
    return alias


def pip_environment(environment=None):
    """Give wheel builders a short physical temp directory on Windows.

    Setuptools expands core junctions. Pip's TAR extraction also combines native
    and forward slashes, which is invalid in extended-path namespaces. Use the
    app's ordinary short temp folder for pip, retaining compiler temp routing.
    """
    result = dict(os.environ if environment is None else environment)
    if sys.platform != "win32":
        return result
    directory = result.get("MCU_FLASHER_PIP_TEMP_DIR")
    if directory:
        for name in ("TEMP", "TMP", "TMPDIR"):
            result[name] = directory
    return result


def install_espidf_component_relpaths():
    """Keep IDF component objects inside their distinct SCons build folders."""
    if sys.platform != "win32" or getattr(os.path.relpath, "_mcu_espidf_component_relpath", False):
        return
    original = os.path.relpath

    @wraps(original)
    def relpath(path, start=None):
        # ESP-IDF resolves its components base, but passes the junction source
        # spelling to relpath. Those different roots otherwise generate enough
        # '..' segments to escape both app and bootloader object directories.
        if sys.platform == "win32" and start is not None:
            source, base = os.fspath(path), os.fspath(start)
            if isinstance(source, str) and isinstance(base, str):
                normalized = ntpath.normpath(base)
                package = ntpath.basename(ntpath.dirname(normalized))
                if (ntpath.isabs(source) and ntpath.isabs(base)
                        and ntpath.basename(normalized).lower() == "components"
                        and re.fullmatch(r"framework-espidf(?:@.+)?", package, re.IGNORECASE)):
                    canonical_base = os.path.realpath(base)
                    canonical_source = os.path.realpath(source)
                    try:
                        contained = ntpath.normcase(ntpath.commonpath((canonical_base, canonical_source))) == ntpath.normcase(canonical_base)
                    except ValueError:
                        contained = False  # Different drives retain native behavior.
                    if contained:
                        return original(canonical_source, canonical_base)
        return original(path, start)

    relpath._mcu_espidf_component_relpath = True
    os.path.relpath = relpath


@contextmanager
def espidf_component_relpaths():
    """Scope the IDF path adapter to a bootstrap builder invocation."""
    original = os.path.relpath
    install_espidf_component_relpaths()
    installed = os.path.relpath
    try:
        yield
    finally:
        if os.path.relpath is installed:
            os.path.relpath = original


def zephyr_cmake_environment(command, environment):
    """Give Zephyr CMake the same canonical base it uses for source files."""
    from src.modules.zephyr_compat import cmake_environment
    environment = cmake_environment(command, environment)
    if sys.platform != "win32" or not command or not environment:
        return environment
    if isinstance(command, (list, tuple)):
        executable = os.fsdecode(command[0])
    elif isinstance(command, str):
        # Windows' subprocess audit event receives the serialized command line.
        # Inspect its program only; never rewrite or replay the command.
        match = re.match(r'^\s*(?:"([^"]+)"|([^\s"]+))', command)
        if not match:
            return environment
        executable = match[1] or match[2]
    else:
        return environment
    executable = ntpath.basename(executable).lower()
    base = environment.get("ZEPHYR_BASE")
    if executable not in ("cmake", "cmake.exe") or not isinstance(base, str):
        return environment
    if not ntpath.basename(base.rstrip("\\/")).startswith("framework-zephyr"):
        return environment
    # CMake resolves junctions for some CMAKE_CURRENT_LIST_FILE values. Using
    # the alias as ZEPHYR_BASE makes its relative library names escape the
    # framework and include the installation folder's spaces. Keep package,
    # project and compiler arguments short; only this CMake base is canonical.
    canonical = os.path.realpath(base).replace("\\", "/")
    if canonical == base:
        return environment
    result = dict(environment)
    result["ZEPHYR_BASE"] = canonical
    return result
