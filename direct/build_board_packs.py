#!/usr/bin/env python3
"""Build the board packs that Bootstrap installs (src/modules/board_packs.py).

    .venv-linux/bin/python direct/build_board_packs.py --archives <folder>... --output temp/audit/board-packs

Asks PlatformIO's own platform code which packages every Arduino board of the default plan needs on
``--system``, takes their registry archives and repacks the same files, similar ones next to each
other and equal ones once, as a few Zstandard archives. An archive counts only when it has the registry's SHA-256:
``--archives`` are folders that may hold them (PlatformIO's ``.cache/downloads``), ``--download``
fetches the rest from the registry, which limits downloads per network.

It writes the packs, ``board-packs.json`` and ``RELEASE.md`` to ``--output``. A published pack that still
holds the right packages stays as it is, and so do other systems' packs; run it once per system. Upload
new packs to the release that the JSON names first, then replace ``direct/board-packs.json``. Never
delete an uploaded pack: installed copies of older versions still name it.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compression import zstd
from compression.zstd import CompressionParameter
from src.modules import board_packs
from src.modules.bootstrap_seed import scons_spec
from src.modules.offline_bootstrap import DEFAULT_TARGETS, FULL_COVERAGE_PLATFORMS, _boards_with, load_plan
from src.modules.target_packages import missing_for_boards

RELEASE = "https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/download/board-packs/"
# Download order: what takes longest to unpack first. The first start installs all of it except KEEP,
# which holds what only other boards need: it stays packed until one of them is used.
GROUPS = ("esp32-toolchains", "esp32-libraries", "tools", "frameworks", "other-cores", "other-tools", "platforms")
KEEP = ("other-cores", "other-tools")
SYSTEMS = {"windows_amd64": "win32", "linux_x86_64": "linux"}  # What sys.platform says there.
LINKS = 500  # NTFS allows 1,024 names for one file.


def group(package):
    name, shared = package["name"], package["system"] == "*"  # Shared: the same on every operating system.
    if package["kind"] == "platforms" or name == "tool-scons":
        return "platforms"
    if not package["first"]:
        return "other-cores" if shared else "other-tools"
    if name in ("toolchain-riscv32-esp", "toolchain-xtensa-esp-elf"):
        return "esp32-toolchains"
    if name.startswith("framework-arduinoespressif32-"):
        return "esp32-libraries"
    return "frameworks" if shared else "tools"


def identities(packages):
    return {(item["kind"], item["owner"], item["name"], item["version"]) for item in packages}


class Registry:
    """The registry's newest matching package file, and that file from the given folders."""

    def __init__(self, managers, folders, download):
        self.managers, self.download = managers, download
        self.files = {}
        for folder in folders:
            for path in sorted(Path(folder).iterdir()):
                if path.is_file() and path.stat().st_size > 4096:
                    with path.open("rb") as stream:
                        self.files[hashlib.file_digest(stream, "sha256").hexdigest()] = path

    def find(self, kind, spec):
        manager = self.managers[kind]
        spec = manager.ensure_spec(spec)
        package = manager.fetch_registry_package(spec)
        version = manager.pick_best_registry_version(package["versions"], spec)
        file = manager.pick_compatible_pkg_file(version["files"])
        checksum = file["checksum"]["sha256"]
        if checksum not in self.files:
            if not self.download:
                raise SystemExit(f"No archive of {spec.humanize()} {version['name']} ({checksum}); use --download")
            self.files[checksum] = Path(manager.download(file["download_url"], checksum))
        return {"kind": kind, "owner": package["owner"]["username"], "id": package["id"], "name": package["name"],
                "version": version["name"], "archive": self.files[checksum],
                "system": "*" if manager.is_system_compatible(file.get("system"), custom_system="none") else "host"}


def contents(package, manager):
    """[(path, tar, member)] of one registry archive plus its PlatformIO metadata; links become files."""
    from platformio.package.meta import PackageMetadata, PackageSpec
    raw = tempfile.TemporaryFile(dir=manager.package_dir)  # Seekable without decompressing it again.
    with tarfile.open(package["archive"]) as packed:
        packed.fileobj.seek(0)
        while block := packed.fileobj.read(8 * 1024 * 1024):
            raw.write(block)
    raw.seek(0)
    tar = tarfile.open(fileobj=raw)
    entries, folders = {}, set()
    for member in tar.getmembers():
        name = member.name.removeprefix("./").strip("/")
        if member.isdir():
            folders.add(name)
        elif name:
            entries[name] = member
    for name, member in list(entries.items()):
        while not member.isreg():
            target = member.linkname if member.islnk() else os.path.join(os.path.dirname(name), member.linkname)
            member = entries[os.path.normpath(target).removeprefix("./")]
        entries[name] = member
    manifest = next(name for name in manager.manifest_names if name in entries)
    declared = json.load(tar.extractfile(entries[manifest]))
    metadata = PackageMetadata(type=manager.pkg_type, name=declared["name"], version=declared["version"],
                               spec=PackageSpec(owner=package["owner"], id=package["id"], name=package["name"]))
    data = json.dumps(metadata.as_dict(), ensure_ascii=False).encode("utf-8")
    note = tarfile.TarInfo(".piopm")
    note.size, note.mode, note.mtime = len(data), 0o644, entries[manifest].mtime
    folder = f"{package['kind']}/{package['name']}@{package['version']}"
    result = [(f"{folder}/{name}", tar.extractfile(member), member) for name, member in entries.items()]
    result.append((f"{folder}/.piopm", io.BytesIO(data), note))
    used = {parent for name in entries for parent in map(str, Path(name).parents)}
    result += [(f"{folder}/{name}", None, tar.getmember(name) if name in tar.getnames() else None)
               for name in sorted(folders - used - {"", "."})]
    package["files"] = sum(source is not None for _, source, _ in result)
    package["bytes"] = sum(member.size for _, source, member in result if source is not None)
    package["license"], package["source"] = declared.get("license"), declared.get("repository") or declared.get("homepage")
    return result


def write_pack(path, entries, level, workers):
    """Write the pack; returns the bytes saved by files stored once and linked after it."""
    def order(entry):
        name, source, member = entry
        return source is not None, os.path.splitext(name)[1], os.path.basename(name), member.size if source else 0, name

    groups, same, linked = [], {}, 0
    for name, source, member in sorted(entries, key=order):
        repeats = []
        if source is not None:
            key = member.size, hashlib.file_digest(source, "sha256").digest(), member.mode & 0o755
            source.seek(0)
            if len(same.setdefault(key, repeats)) < LINKS and same[key] is not repeats:
                same[key].append(name)
                linked += member.size
                continue
            same[key] = repeats
        groups.append((name, source, member, repeats))
    options = {CompressionParameter.compression_level: level, CompressionParameter.window_log: 27,
               CompressionParameter.enable_long_distance_matching: 1, CompressionParameter.nb_workers: workers}
    with zstd.open(path, "wb", options=options) as output, \
            tarfile.open(fileobj=output, mode="w|", format=tarfile.PAX_FORMAT, bufsize=1024 * 1024) as archive:
        for name, source, member, repeats in groups:
            info = tarfile.TarInfo(name)
            info.mtime = int(member.mtime) if member else 0
            if source is None:
                info.type, info.mode = tarfile.DIRTYPE, 0o755
            else:
                info.size, info.mode = member.size, member.mode & 0o755 | 0o600
            archive.addfile(info, source)
            for repeat in repeats:
                link = tarfile.TarInfo(repeat)
                link.type, link.linkname = tarfile.LNKTYPE, name
                archive.addfile(link)
    return linked


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--system", default="windows_amd64", choices=SYSTEMS)
    parser.add_argument("--archives", action="append", default=[], type=Path)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--level", type=int, default=19)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--only", action="append", choices=GROUPS, help="Build these groups alone, to try a change")
    parser.add_argument("--published", type=Path, default=board_packs.MANIFEST, help="The manifest to continue")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    published = json.loads(args.published.read_text(encoding="utf-8"))["packs"] if args.published.is_file() else []
    with tempfile.TemporaryDirectory(dir=args.output) as folder:
        core = Path(folder)
        for name, path in (("CORE", core), ("CACHE", args.output / "registry")):
            os.environ[f"PLATFORMIO_{name}_DIR"] = str(path.absolute())
        os.environ["PLATFORMIO_SETTING_ENABLE_TELEMETRY"] = "false"
        import platformio.public  # noqa: F401  What every platform.py imports, before sys.platform changes below.
        from platformio import util
        from platformio.platform.factory import PlatformFactory
        from src.modules.bootstrap_seed import managers
        util.get_systype = lambda: args.system
        load_module = PlatformFactory.load_platform_module

        def load_for_system(name, path):
            # Espressif's platform asks Python for the system, and wants an older debugger on Windows.
            with patch.object(sys, "platform", SYSTEMS[args.system]):
                return load_module(name, path)
        PlatformFactory.load_platform_module = staticmethod(load_for_system)
        stores = managers(core)
        for kind in ("platforms", "packages"):
            (core / kind).mkdir()
        registry = Registry(stores, args.archives, args.download)
        packages = [registry.find("packages", scons_spec())]
        needed, first = {}, {}
        for name in load_plan()["platforms"]:
            packages.append(registry.find("platforms", name))
            for path, source, _member in contents(packages[-1], stores["platforms"]):
                if source is not None:
                    target = core / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(source.read())
            stores["platforms"].memcache_reset()
            platform = stores["platforms"].get_package(name)
            boards = _boards_with(PlatformFactory.new(platform), "arduino")
            print(f"{name} {packages[-1]['version']}: {len(boards)} boards", flush=True)
            needed.update(missing_for_boards(platform, boards, "arduino", stores["packages"], core))
            first.update(missing_for_boards(platform, boards if name in FULL_COVERAGE_PLATFORMS else
                                            [DEFAULT_TARGETS[name]], "arduino", stores["packages"], core))
        needed.pop(scons_spec().humanize(), None)
        packages += [{**registry.find("packages", spec), "first": text in first} for text, spec in needed.items()]
        packs = [entry for entry in published if entry["system"] not in ("*", args.system)]
        for label in GROUPS:
            chosen = sorted((item for item in packages if group(item) == label),
                            key=lambda item: (item["name"], item["version"]))
            if not chosen or args.only and label not in args.only:
                continue
            system = "*" if all(item["system"] == "*" for item in chosen) else args.system
            same = next((entry for entry in published if entry["system"] == system and entry["file"].startswith(f"{label}-")
                         and identities(entry["packages"]) == identities(chosen)), None)
            if same:
                print(f"{same['file']}: unchanged", flush=True)
                packs.append(same)
                continue
            partial = args.output / f"{label}.tmp"
            entries = [entry for item in chosen for entry in contents(item, stores[item["kind"]])]
            linked = write_pack(partial, entries, args.level, args.workers)
            with partial.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            file = f"{label}{'' if system == '*' else '-' + system}-{digest[:8]}.tar.zst"
            os.replace(partial, args.output / file)
            packs.append({"file": file, "size": (args.output / file).stat().st_size, "sha256": digest, "system": system,
                          "linked": linked,
                          **({"keep": True} if label in KEEP else {}),
                          "packages": [{key: item[key] for key in ("kind", "owner", "name", "version", "files", "bytes")}
                                       for item in chosen]})
            print(f"{file}: {sum(item['archive'].stat().st_size for item in chosen) / 1e6:.1f} -> "
                  f"{packs[-1]['size'] / 1e6:.1f} MB, {sum(item['files'] for item in chosen)} files, "
                  f"{sum(item['bytes'] for item in chosen) / 1e6:.0f} MB unpacked", flush=True)
    packs.sort(key=lambda entry: next(place for place, label in enumerate(GROUPS) if entry["file"].startswith(f"{label}-")))
    (args.output / "board-packs.json").write_text(
        json.dumps({"schema": 1, "url": RELEASE, "packs": packs}, indent=1) + "\n", encoding="utf-8")
    rows = [f"| {item['owner']}/{item['name']} | {item['version']} | {item['license'] or ''} | "
            f"{(item['source'] or {}).get('url', '') if isinstance(item['source'], dict) else item['source'] or ''} |"
            for item in packages if "files" in item]
    notes = args.output / "RELEASE.md"
    if notes.is_file():  # Of the packs that stay.
        rows = sorted({*rows, *(line for line in notes.read_text(encoding="utf-8").splitlines()[5:] if line)})
    notes.write_text("\n".join(
        ["The board tools that MCU Flasher's Bootstrap installs: PlatformIO's own registry packages, unchanged, in a few",
         "smaller archives. The app downloads and checks them itself; there is nothing to install by hand.", "",
         "| Package | Version | License | Source |", "| --- | --- | --- | --- |", *rows, ""]), encoding="utf-8")


if __name__ == "__main__":
    main()
