#!/usr/bin/env python3
"""Libraries that a sketch's libraries depend on.

A library's manifest names what it needs (library.properties `depends=`, library.json
`dependencies`): Adafruit SSD1306 needs Adafruit GFX Library and Adafruit BusIO. Compile
pins every such library a collection already holds, so PlatformIO links it instead of
asking its registry. One no collection holds is downloaded once, from the Arduino library
index into the Libs folder, by running this file as a script: the same archives, checks
and folders as a download from Resources.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _key(name) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def manifest_name(folder: Path) -> str:
    """PlatformIO's name for a library folder: its manifest name, else the folder's."""
    try:
        if (folder / "library.json").is_file():
            name = json.loads((folder / "library.json").read_text(encoding="utf-8", errors="replace")).get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
        if (folder / "library.properties").is_file():
            for line in (folder / "library.properties").read_text(encoding="utf-8", errors="replace").splitlines():
                key, _, value = line.partition("=")
                if key.strip() == "name" and value.strip():
                    return value.strip()
    except (OSError, ValueError, AttributeError):
        pass
    return folder.name


def declared(folder: Path, platform: str = "") -> list[str]:
    """The names a library's manifest depends on; library.json wins, as in PlatformIO."""
    names: list[str] = []
    try:
        if (folder / "library.json").is_file():
            data = json.loads((folder / "library.json").read_text(encoding="utf-8", errors="replace"))
            items = data.get("dependencies") if isinstance(data, dict) else None
            if isinstance(items, dict):
                items = [{"name": name} for name in items]
            for item in items if isinstance(items, list) else ():
                item = {"name": item} if isinstance(item, str) else item
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    continue
                platforms = item.get("platforms")
                platforms = [platforms] if isinstance(platforms, str) else platforms
                if platform and isinstance(platforms, list) and not {"*", platform} & set(platforms):
                    continue
                names.append(item["name"].split("/")[-1].strip())
            return [name for name in names if name]
        if (folder / "library.properties").is_file():
            for line in (folder / "library.properties").read_text(encoding="utf-8", errors="replace").splitlines():
                key, _, value = line.partition("=")
                if key.strip() == "depends":
                    # "ArduinoJson (>=6.0.0), Adafruit BusIO": names without their version limits.
                    names += [re.sub(r"\s*\(.*\)\s*$", "", part).strip() for part in value.split(",")]
    except (OSError, ValueError, AttributeError):
        pass
    return [name for name in names if name]


def _folders(collection) -> list[Path]:
    try:
        return [item for item in sorted(Path(collection).iterdir()) if item.is_dir()]
    except (OSError, TypeError):
        return []


def closure(folders, collections, builtin=None, disabled=frozenset(), platform: str = ""):
    """Every library the given folders need, transitively.

    Returns (folders a collection holds, [(missing name, needed by)]). The board core's own
    libraries (builtin) count as present, as PlatformIO treats them; copies turned off in
    Resources (disabled: normalized paths) do not count.
    """
    provided: dict[str, Path] = {}
    for collection in collections:
        for folder in _folders(collection):
            if os.path.normcase(os.path.normpath(str(folder))) not in disabled:
                provided.setdefault(_key(manifest_name(folder)), folder)
    builtins = {_key(manifest_name(folder)) for folder in _folders(builtin)} if builtin else set()
    found: list[Path] = []
    missing: list[tuple[str, str]] = []
    seen: set[str] = set()
    queue = [Path(folder) for folder in folders]
    while queue:
        folder = queue.pop()
        for name in declared(folder, platform):
            key = _key(name)
            if not key or key in seen or key in builtins:
                continue
            seen.add(key)
            match = provided.get(key)
            if match is None:
                missing.append((name, manifest_name(folder)))
            else:
                found.append(match)
                queue.append(match)
    return found, missing


def find_library(name: str, folders) -> Path | None:
    """The folder among these whose library is called name."""
    key = _key(name)
    return next((Path(folder) for folder in folders if _key(manifest_name(Path(folder))) == key), None)


# ── Downloading (run as a script, so the browser module's environment stays in the child) ──

def _catalog() -> dict:
    from src.modules import arduino_lib_req as engine
    data = engine._read_index_cache(engine.LIBRARY_CACHE_FILE, "libraries")
    if data is None:
        import gzip
        import urllib.request
        print("Downloading the Arduino library index…", flush=True)
        request = urllib.request.Request(engine.LIBRARY_INDEX_URL + ".gz", headers=engine.DEFAULT_HEADERS)
        with urllib.request.urlopen(request, timeout=60) as response:
            text = gzip.decompress(response.read()).decode("utf-8")
        data = engine._validate_index_payload(json.loads(text), "libraries")
        engine._write_index_cache(engine.LIBRARY_CACHE_FILE, text)
    return engine._group_libraries(data["libraries"])


def download(name: str, destination: Path, catalog: dict) -> Path:
    """Fetch the newest release of a library into destination; return its folder."""
    import threading
    from src.modules import arduino_lib_req as engine
    key = _key(name)
    entry = catalog.get(name) or next((item for title, item in catalog.items() if _key(title) == key), None)
    if not entry or not entry.get("versions"):
        raise LookupError(f"{name} is not in the Arduino library index")
    release = entry["versions"][0]
    archive = engine._archive_filename(release["url"], release.get("archiveFileName", ""))
    folder = destination / engine._get_folder_name(archive)
    partial = destination / f"{archive}.part"
    staging = Path(f"{folder}.part-{os.getpid()}")
    destination.mkdir(parents=True, exist_ok=True)
    try:
        engine._download_package_archive(release["url"], str(partial), release, threading.Event(),
                                         lambda done, total: None)
        engine._verify_download(str(partial), release.get("size", 0), release.get("checksum", ""))
        engine._validate_archive_file(str(partial))
        engine._extract_archive(str(partial), str(staging))
        engine._promote_directory(str(staging), str(folder))
    finally:
        for leftover in (partial, Path(f"{partial}.json")):
            try:
                leftover.unlink()
            except OSError:
                pass
        if staging.is_dir():
            import shutil
            shutil.rmtree(staging, ignore_errors=True)
    print(f"{entry['name']} {release['version']} installed", flush=True)
    return folder


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Download libraries a sketch's libraries depend on.")
    parser.add_argument("--dest", type=Path, required=True, help="The Libs folder")
    parser.add_argument("--collection", type=Path, action="append", default=[],
                        help="A library folder whose libraries count as installed")
    parser.add_argument("--builtin", type=Path, help="The board core's own libraries folder")
    parser.add_argument("--platform", default="")
    parser.add_argument("names", nargs="+")
    arguments = parser.parse_args(argv)
    sys.path.insert(0, str(ROOT))
    try:
        catalog = _catalog()
    except Exception as exc:  # No index means nothing can be downloaded; the build reports the library.
        print(f"Error: the Arduino library index is unavailable ({exc})", flush=True)
        return 1
    collections = [arguments.dest, *arguments.collection]
    pending = list(dict.fromkeys(arguments.names))
    failed = 0
    while pending:
        name = pending.pop(0)
        if find_library(name, [folder for collection in collections for folder in _folders(collection)]):
            continue
        print(f"Downloading {name}…", flush=True)
        try:
            folder = download(name, arguments.dest, catalog)
        except Exception as exc:
            print(f"Error: {name} could not be downloaded ({exc})", flush=True)
            failed += 1
            continue
        _found, missing = closure([folder], collections, arguments.builtin, platform=arguments.platform)
        pending += [dependency for dependency, _needed_by in missing if dependency not in pending]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
