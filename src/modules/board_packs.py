"""Board packs: the board tools Bootstrap installs, as a few small archives of this app's own release.

PlatformIO's registry serves every package as its own .tar.gz and limits how much one network may
download, so behind a school's single connection first starts were refused. A pack holds the same,
unchanged files of several packages in one Zstandard archive, similar files next to each other: about
a quarter of the size. ``direct/board-packs.json`` pins each pack's size, SHA-256 and contents;
``direct/build_board_packs.py`` builds both.

A pack is unpacked while it arrives. Ranged requests fill one file in order; a reader follows them,
hashes what it passes on and writes the files to a staging folder. Files with the same content (two
thirds of them: the ESP32 chips share their headers) are written once and hard-linked. Nothing enters
the package store before the whole pack matched its checksum, and a stopped download continues where
it was. Whatever a pack does not hold, or when it cannot be fetched, still comes from PlatformIO's registry.
"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from uuid import uuid4

try:
    from compression import zstd
except ImportError:  # Python before 3.14 (an older Ubuntu's own): the registry serves this host.
    zstd = None

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "direct/board-packs.json"
CHUNK = 8 * 1024 * 1024
CONNECTIONS = 6
PATIENCE = 60  # Seconds without one new byte before the registry is asked instead,
FIRST_BYTE = 30  # and before the first one: a classroom full of first starts shares one slow line.
SPARE_SPACE = 512 * 1024 ** 2


class NotEnoughSpace(RuntimeError):
    """Neither the packs nor the registry's larger archives fit on this drive."""


class _Damaged(ValueError):
    pass


def load_manifest() -> dict:
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        return data if data.get("schema") == 1 else {"packs": []}
    except (OSError, ValueError, AttributeError):
        return {"packs": []}


def _satisfies(package, spec) -> bool:
    from platformio.package.version import cast_version_to_semver
    if spec.external or spec.name != package["name"] or spec.owner not in (None, package["owner"]):
        return False
    return spec.requirements is None or cast_version_to_semver(package["version"]) in spec.requirements


def _remove(path) -> None:
    """Delete a finished file; Windows may still be scanning it for a moment."""
    for _ in range(10):
        try:
            path.unlink(missing_ok=True)
            return
        except OSError:
            time.sleep(.2)


class _Pack:
    """One pack's file while its ranges arrive; ``_Reader`` waits for the next one and hashes it."""

    def __init__(self, entry, folder, url):
        self.entry, self.size = entry, int(entry["size"])
        self.url = self.source = url + entry["file"]
        self.path, self.marks = folder / entry["file"], folder / (entry["file"] + ".parts")
        self.count = (self.size + CHUNK - 1) // CHUNK
        self.changed, self.error, self.finished = threading.Condition(), None, set()
        # Continue a stopped download: ranges written completely are listed in ``marks``.
        try:
            if self.path.stat().st_size == self.size:
                lines = self.marks.read_text(encoding="ascii").rpartition("\n")[0].split()  # Not a torn last line.
                self.finished = {int(line) for line in lines} & set(range(self.count))
        except (OSError, ValueError):
            pass
        if not self.finished:
            with open(self.path, "wb") as output:
                output.truncate(self.size)
            self.marks.write_text("", encoding="ascii")
        self.received = sum(end - start for start, end in map(self.span, self.finished))

    def span(self, number):
        return number * CHUNK, min(self.size, (number + 1) * CHUNK)

    def discard(self):
        _remove(self.marks)
        _remove(self.path)

    def fail(self, error):
        with self.changed:
            self.error = self.error or error
            self.changed.notify_all()

    def fetch(self, number, alive, pause):
        """Write one range, continuing after each dropped connection until ``alive`` gives up."""
        start, end = self.span(number)
        delay = 1.0
        while self.error is None:
            try:
                request = urllib.request.Request(self.source, headers={
                    "Range": f"bytes={start}-{end - 1}", "User-Agent": "MCU-Flasher"})
                with urllib.request.urlopen(request, timeout=30) as response, open(self.path, "r+b") as output:
                    if response.status != 206:
                        raise ValueError("the server does not send parts of a file")
                    self.source = response.url  # GitHub's storage address, valid for a while.
                    output.seek(start)
                    while start < end:
                        block = response.read1(min(256 * 1024, end - start))
                        if not block:
                            raise OSError("the connection closed early")
                        output.write(block)
                        start, delay = start + len(block), 1.0
                        alive(len(block))
                        with self.changed:
                            self.received += len(block)
                with self.changed:
                    with open(self.marks, "a", encoding="ascii") as marks:
                        marks.write(f"{number}\n")
                    self.finished.add(number)
                    self.changed.notify_all()
                return
            except (OSError, http.client.HTTPException) as error:
                if isinstance(error, urllib.error.HTTPError):
                    error.close()
                    if self.source != self.url:
                        self.source = self.url  # The storage address expired: ask for a new one.
                        continue
                    if error.code < 500 and error.code not in (408, 429):
                        raise
                if not alive(0):
                    raise
                pause(delay)
                delay = min(10.0, delay * 2)


class _Reader(io.RawIOBase):
    """The pack's bytes in order, each as soon as its range is complete."""

    def __init__(self, pack):
        super().__init__()
        self.pack, self.position, self.digest = pack, 0, hashlib.sha256()
        self.file = open(pack.path, "rb", buffering=0)

    def readable(self):
        return True

    def readinto(self, buffer):
        pack = self.pack
        if self.position >= pack.size:
            return 0
        number = self.position // CHUNK
        with pack.changed:
            while number not in pack.finished:
                if pack.error is not None:
                    raise pack.error
                pack.changed.wait()
        view = memoryview(buffer)[:pack.span(number)[1] - self.position]
        count = self.file.readinto(view)
        self.digest.update(view[:count])
        self.position += count
        return count

    def close(self):
        if not self.closed:
            self.file.close()
        super().close()


def _receive(pack, wanted, stage, workers, count_bytes) -> None:
    """Unpack the wanted packages while the pack arrives; returns only for a genuine, complete pack."""
    with _Reader(pack) as reader:
        problem = None
        try:
            if wanted:
                _unpack(reader, wanted, stage, workers, count_bytes)
        except Exception as error:  # pylint: disable=broad-except
            problem = error  # Damaged data fails here first; the checksum below tells which it was.
        while reader.read(1024 * 1024):
            pass
        if reader.digest.hexdigest() != pack.entry["sha256"]:
            raise _Damaged("the download does not match its checksum") from problem
        if problem is not None:
            raise problem


def _unpack(reader, wanted, stage, workers, count_bytes) -> None:
    import tarfile
    from src.modules.bootstrap_file_pool import FilePool
    from src.modules.bootstrap_platformio import extended_windows_path
    windows, root = sys.platform == "win32", extended_windows_path(stage)
    made, found = set(), {folder: [0, 0] for folder in wanted}
    first, targets, data = None, [], b""

    def write(targets, data, mode, mtime):
        for target in targets:
            if target is not targets[0]:
                try:
                    os.link(targets[0], target)
                    continue
                except OSError:
                    pass  # A drive without hard links: a second copy.
            with open(target, "xb") as output:
                output.write(data)
            if not windows:  # There, only extra calls for every file: no such modes, and nothing reads the time.
                os.chmod(target, mode)
                os.utime(target, (mtime, mtime))
        count_bytes(len(data) * len(targets))

    with zstd.ZstdFile(reader) as plain, \
            tarfile.open(fileobj=plain, mode="r|", bufsize=1024 * 1024, stream=True) as archive, \
            FilePool(workers, max_bytes=48 * 1024 * 1024) as pool:

        def submit():
            if targets:
                pool.submit(write, targets, data, first.mode, first.mtime, size=len(data))

        for member in archive:
            parts = member.name.split("/")
            if len(parts) < 3 or any(part in ("", ".", "..") or "\\" in part or ":" in part for part in parts):
                raise ValueError(f"unexpected entry {member.name!r}")
            if member.isreg():
                submit()
                first, targets, data = member, [], archive.extractfile(member).read()
            elif member.islnk():  # Follows the file it repeats, which may belong to a package not wanted here.
                if first is None or member.linkname != first.name:
                    raise ValueError(f"unexpected link {member.name!r}")
            elif not member.isdir():
                raise ValueError(f"unexpected entry {member.name!r}")
            total = found.get("/".join(parts[:2]))
            if total is None:
                continue
            target = os.path.join(root, *parts)
            parent = target if member.isdir() else os.path.dirname(target)
            if parent not in made:
                os.makedirs(parent, exist_ok=True)
                made.add(parent)
            if not member.isdir():
                total[0] += 1
                total[1] += len(data)
                targets.append(target)
        submit()
    for folder, package in wanted.items():
        expected = [package["files"], package["bytes"]]
        if found[folder] != expected or _written(os.path.join(root, *folder.split("/"))) != expected:
            raise ValueError(f"{package['name']} is incomplete after unpacking; an antivirus may have removed files")


def _written(folder) -> list:
    """[files, bytes] really on disk, from the folder listings alone."""
    files = size = 0
    pending = [folder]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
                else:
                    files += 1
                    size += entry.stat(follow_symlinks=False).st_size
    return [files, size]


def _publish(manager, source) -> None:
    """Hand one unpacked package to PlatformIO's own installer: its naming, versions and hooks."""
    from platformio.package.meta import PackageItem
    manager.lock()
    try:
        manager.call_pkg_script(manager._install_tmp_pkg(PackageItem(str(source))), "postinstall")
        manager.memcache_reset()
    finally:
        manager.unlock()


def _choose(manifest, needed, stores, keep_offline) -> dict:
    """{pack number: {"packages/name@version": package}} for what the store still lacks."""
    from platformio import util
    system, wanted = util.get_systype(), {}
    missing = {kind: [spec for spec in map(stores[kind].ensure_spec, specs) if stores[kind].get_package(spec) is None]
               for kind, specs in needed.items()}
    for number, entry in enumerate(manifest["packs"]):
        if entry["system"] not in ("*", system):
            continue
        chosen = {f"{package['kind']}/{package['name']}@{package['version']}": package for package in entry["packages"]
                  if any(_satisfies(package, spec) for spec in missing.get(package["kind"], ()))}
        if chosen or (keep_offline and entry.get("keep")):
            wanted[number] = chosen
    return wanted


def install(core, needed, *, log=print, keep_offline=False, retry=True) -> int:
    """Install what the store lacks of ``needed`` ({"packages": specs, "platforms": specs}) and packs hold.

    Returns how many packages were installed. A pack that cannot be fetched is reported and left to
    the registry; only a drive without room raises. ``keep_offline`` also stores the packs marked
    ``keep`` (rarely used cores), so those boards unpack on first use without a download.
    Call it under the store's lease and ``atomic_package_writes``.
    """
    manifest = load_manifest()
    if zstd is None or not manifest["packs"]:
        return 0
    from src.modules.bootstrap_package_recovery import STAGING
    from src.modules.bootstrap_platformio import extended_windows_path
    from src.modules.bootstrap_seed import managers
    core = Path(os.path.abspath(core))
    stores = managers(core)
    wanted = _choose(manifest, needed, stores, keep_offline)
    folder, staging = core / ".cache/board-packs", core / STAGING
    if folder.is_dir():  # Packs of an earlier version of this app.
        current = {entry["file"] + end for entry in manifest["packs"] for end in ("", ".parts")}
        for path in folder.iterdir():
            if path.name not in current:
                _remove(path)
    if not wanted:
        return 0
    for leftover in staging.glob("packs-*"):  # Unpacked by a run that was ended part-way.
        shutil.rmtree(extended_windows_path(leftover), ignore_errors=True)

    # From its own module: Python 3.15's concurrent.futures exposes this as a lazy import.
    from concurrent.futures import FIRST_COMPLETED, wait
    from concurrent.futures.thread import ThreadPoolExecutor
    from src.modules.bootstrap_file_pool import file_workers
    from src.modules.https_trust import ensure_https_trust
    ensure_https_trust()
    folder.mkdir(parents=True, exist_ok=True)
    unpacked = sum(package["bytes"] for chosen in wanted.values() for package in chosen.values())
    entries = [manifest["packs"][number] for number in wanted]
    room = unpacked + SPARE_SPACE + sum(entry["size"] for entry in entries if not (folder / entry["file"]).is_file())
    room -= sum(entry.get("linked", 0) for number, entry in zip(wanted, entries)
                if len(wanted[number]) == len(entry["packages"]))
    free = shutil.disk_usage(core).free
    if unpacked and free < room:
        raise NotEnoughSpace(f"The board tools need {room / 1e9:.1f} GB on this drive; {free / 1e9:.1f} GB is free.")
    packs = {number: _Pack(manifest["packs"][number], folder, manifest["url"]) for number in wanted}
    # A kept pack that is complete already has nothing to do until one of its boards is used.
    packs = {number: pack for number, pack in packs.items() if wanted[number] or len(pack.finished) < pack.count}
    if not packs:
        return 0

    download, resumed = sum(pack.size for pack in packs.values()), sum(pack.received for pack in packs.values())
    started, lock, stopped = time.monotonic(), threading.Lock(), threading.Event()
    state = {"written": 0, "heard": started, "patience": FIRST_BYTE}

    def alive(count):
        now = time.monotonic()
        if count:
            state["heard"], state["patience"] = now, PATIENCE
        return not stopped.is_set() and now - state["heard"] < state["patience"]

    def count_bytes(count):
        with lock:
            state["written"] += count

    ranges = iter([(pack, number) for pack in packs.values() for number in range(pack.count)
                   if number not in pack.finished])

    def fetch():
        while not stopped.is_set():
            with lock:
                pack, number = next(ranges, (None, None))
            if pack is None:
                return
            try:
                pack.fetch(number, alive, stopped.wait)
            except Exception as error:  # pylint: disable=broad-except
                pack.fail(error)  # Its reader reports it; the other packs go on.

    def report():
        received, parts, shares = sum(pack.received for pack in packs.values()), [], []
        if resumed < download:  # Else everything was kept by an earlier start.
            speed = (received - resumed) / max(.1, time.monotonic() - started) / 1e6
            parts.append(f"downloaded {received / 1e6:.0f} of {download / 1e6:.0f} MB"
                         + (f" at {speed:.1f} MB/s" if received < download else ""))
            shares.append(received / download)
        if unpacked:
            size, unit, digits = (1e9, "GB", 1) if unpacked >= 1e9 else (1e6, "MB", 0)
            parts.append(f"unpacked {state['written'] / size:.{digits}f} of {unpacked / size:.{digits}f} {unit}")
            shares.append(state["written"] / unpacked)
        log(f"Board tools: {min(99, int(100 * sum(shares) / len(shares)))}% ({', '.join(parts)})")

    count = sum(map(len, wanted.values()))
    what = f"{count} board tool package{'s' * (count != 1)}" if count else "the tools of rarely used boards"
    log(f"Fetching {what} ({download / 1e6:.0f} MB)..." if resumed < download else f"Adding {what} (already downloaded)...")
    # Plain folders, not tempfile's: Windows gives those to one account only, and a rename keeps that.
    stage = staging / ("packs-" + uuid4().hex)
    stage.mkdir(parents=True)
    # Each unpacker is one CPU core's work; a hard disk would only seek between them.
    workers = file_workers((core,))
    unpackers = 1 if workers <= 4 else 3
    installed, damaged = 0, False
    threads = [threading.Thread(target=fetch, name="mcu-board-pack", daemon=True) for _ in range(CONNECTIONS)]
    try:
        with ThreadPoolExecutor(unpackers, thread_name_prefix="mcu-board-unpack") as pool:
            running = {pool.submit(_receive, pack, wanted[number], stage / str(number),
                                   max(2, workers // unpackers), count_bytes): number
                       for number, pack in packs.items()}
            for thread in threads:
                thread.start()
            try:
                while running:
                    done, _ = wait(running, timeout=1.5, return_when=FIRST_COMPLETED)
                    for future in done:
                        number = running.pop(future)
                        pack = packs[number]
                        try:
                            future.result()
                            for name in wanted[number]:
                                _publish(stores[name.split("/")[0]], stage / str(number) / name)
                                installed += 1
                        except Exception as error:  # pylint: disable=broad-except
                            if isinstance(error, _Damaged):
                                pack.discard()
                                damaged = True
                            log(f"{pack.entry['file']} was not installed: {error}.")
                            continue
                        if not pack.entry.get("keep"):
                            pack.discard()
                    if running:
                        report()
            finally:
                stopped.set()
                for pack in packs.values():
                    pack.fail(InterruptedError("the download was stopped"))
    finally:
        for thread in threads:
            if thread.is_alive():
                thread.join(timeout=35)
        shutil.rmtree(extended_windows_path(stage), ignore_errors=True)
    if installed:
        log(f"Board tools: 100% ({installed} package{'s' * (installed != 1)} installed in "
            f"{time.monotonic() - started:.0f} s)")
    if damaged and retry:
        return installed + install(core, needed, log=log, keep_offline=keep_offline, retry=False)
    return installed
