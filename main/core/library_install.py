"""Install an Arduino library by name, as the Library Manager's Download does, for `mcu-flasher library`.

The sketch's AI runs `mcu-flasher library "Adafruit NeoPixel"` when the user asks it to get a library.
MCU Flasher (main/qt/ai_buttons.py) then finds the library in the Arduino library index, downloads its
latest release (or the version named after an @), checks its size and checksum, and unpacks it into the
download folder's Libs, where every Compile finds it. Nothing is installed while a build runs.
"""
from __future__ import annotations

import json
import os
import threading

SUGGESTIONS = 8


def _engine():
    from src.modules import arduino_lib_req as engine
    return engine


def library_catalog(*, fetch: bool = True) -> dict | None:
    """The Library Manager's catalog: its saved index, or the index downloaded now when none is saved."""
    engine = _engine()
    try:
        catalog = engine._read_library_catalog()
    except Exception:
        catalog = None
    if catalog or not fetch:
        return catalog or None
    import urllib.request
    request = urllib.request.Request(engine.LIBRARY_INDEX_URL, headers=engine.DEFAULT_HEADERS)
    with urllib.request.urlopen(request, timeout=30) as response:
        text = response.read().decode("utf-8-sig")
    data = engine._validate_index_payload(json.loads(text), "libraries")
    try:
        engine._write_index_cache(engine.LIBRARY_CACHE_FILE, text)
    except OSError:
        pass  # A read-only cache still installs from the index just downloaded.
    return engine._group_libraries(data["libraries"])


def _letters(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


def find_library(query: str, catalog: dict) -> tuple[dict | None, list[str]]:
    """The one library a name (or a header such as Adafruit_NeoPixel.h) means, else close names to offer."""
    wanted = query.strip().casefold()
    exact = [item for name, item in catalog.items() if name.casefold() == wanted]
    if exact:
        return exact[0], []
    by_header = [item for item in catalog.values()
                 if any(header.casefold() == wanted for header in item.get("includes") or ())]
    if len(by_header) == 1:
        return by_header[0], []
    # Forks and bundles often ship a popular header too: Adafruit_NeoPixel.h means Adafruit NeoPixel,
    # the one library whose name spells the header's own name.
    stem = _letters(wanted.rsplit(".", 1)[0]) if by_header else ""
    named = [item for item in by_header if stem and _letters(item.get("name", "")) == stem]
    if len(named) == 1:
        return named[0], []
    close = sorted((name for name in catalog if wanted in name.casefold()), key=lambda name: (len(name), name))
    if len(close) == 1 and not by_header:
        return catalog[close[0]], []
    return None, [item["name"] for item in by_header] + close[:SUGGESTIONS]


def install_library(request: str, cancel: threading.Event | None = None, *, download_dir: str | None = None,
                    catalog: dict | None = None) -> dict:
    """Download, verify and unpack one library. Returns success, message and, when installed, its folder."""
    engine = _engine()
    cancel = cancel or threading.Event()
    query, _, version_wanted = request.strip().partition("@")
    query, version_wanted = query.strip(), version_wanted.strip()
    if not query:
        return {"success": False, "message": 'Name the library, for example: mcu-flasher library "Adafruit NeoPixel"'}
    try:
        from src.modules.package_jobs import builds_running
        if builds_running():
            return {"success": False, "message": "MCU Flasher is compiling or uploading. Try again when it finishes."}
    except OSError:
        pass
    try:
        catalog = catalog if catalog is not None else library_catalog()
    except Exception as error:
        return {"success": False, "message": f"The Arduino library index could not be read: {error}"}
    if not catalog:
        return {"success": False, "message": "The Arduino library index is not available. Connect to the internet "
                                             "or open the Library Manager once, then try again."}
    item, suggestions = find_library(query, catalog)
    if item is None:
        if suggestions:
            return {"success": False, "message": f"No library is named exactly {query!r}. Did you mean: "
                                                 + "; ".join(suggestions) + "?"}
        return {"success": False, "message": f"No library named {query!r} is in the Arduino library index."}
    versions = item.get("versions") or []
    version = next((entry for entry in versions if entry.get("version") == version_wanted), None) \
        if version_wanted else (versions[0] if versions else None)
    if version is None or not version.get("url"):
        known = ", ".join(entry.get("version", "?") for entry in versions[:SUGGESTIONS])
        return {"success": False, "message": f"{item['name']} has no release {version_wanted or ''} to download."
                                             + (f" Releases: {known}." if known else "")}
    if download_dir is None:
        from main.core.board_catalog import _get_download_dir
        download_dir = _get_download_dir()
    destination = os.path.join(download_dir, "Libs")
    archive = engine._archive_filename(version["url"], version.get("archiveFileName", ""))
    folder = os.path.join(destination, engine._get_folder_name(archive))
    label = f"{item['name']} {version.get('version', '')}".strip()
    if os.path.isdir(folder):
        return {"success": True, "folder": folder, "already": True,
                "message": f"{label} is already installed: {folder}"}
    os.makedirs(destination, exist_ok=True)
    partial = os.path.join(destination, archive + ".part")
    staging = f"{folder}.part-{os.getpid()}-{threading.get_ident()}"
    try:
        engine._download_package_archive(version["url"], partial, {**item, **version}, cancel, lambda *_: None)
        if cancel.is_set():
            raise InterruptedError("Library download cancelled")
        engine._verify_download(partial, version.get("size", 0), version.get("checksum", ""))
        engine._validate_archive_file(partial)
        engine._extract_archive(partial, staging, cancel)
        if cancel.is_set():
            raise InterruptedError("Library download cancelled")
        engine._promote_directory(staging, folder)
    except Exception as error:
        return {"success": False, "message": f"{label} could not be installed: {error}"}
    finally:
        import shutil
        if os.path.isdir(staging):
            shutil.rmtree(staging, ignore_errors=True)
        for leftover in (partial, partial + ".json"):
            try:
                os.remove(leftover)
            except OSError:
                pass
    return {"success": True, "folder": folder,
            "message": f"Installed {label} in {folder}. Compile finds it: #include its header in the sketch."}
