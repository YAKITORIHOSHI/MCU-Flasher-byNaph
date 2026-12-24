#!/usr/bin/env python3
"""Verify the board packs Bootstrap installs: ranges, resume, checksum, links and publication.

Packs are built here by the release builder's own writer and served from a loopback server.
No registry, release, live store or hardware is touched.
"""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

from src.modules import board_packs
from src.modules.bootstrap_package_recovery import STAGING, atomic_package_writes


class Server(BaseHTTPRequestHandler):
    """Ranges of ``files``; ``answer`` may change or refuse one."""

    def do_GET(self):
        state = self.server.state
        name = self.path.rpartition("/")[2]
        first, last = map(int, self.headers["Range"].removeprefix("bytes=").split("-"))
        with state["lock"]:
            state["requests"].append((name, first))
        if name not in state["files"]:
            return self.send_error(404)
        data = state["answer"](name, first, state["files"][name][first:last + 1])
        if data is None:
            return self.send_error(503)
        self.send_response(206)
        self.send_header("Content-Length", str(last + 1 - first))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


@unittest.skipIf(board_packs.zstd is None, "Python before 3.14: this host uses the registry")
class BoardPackChecks(unittest.TestCase):
    def setUp(self):
        from direct.build_board_packs import write_pack
        self.write_pack = write_pack
        audit = ROOT / "temp/audit/board-packs-check"
        audit.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=audit)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.core = self.root / "core"
        for name in ("packages", "platforms", ".cache/tmp"):
            (self.core / name).mkdir(parents=True)
        for patcher in (patch.dict(os.environ, {"PLATFORMIO_CORE_DIR": str(self.core)}),
                        patch.object(board_packs, "MANIFEST", self.root / "board-packs.json"),
                        patch.object(board_packs, "CHUNK", 1000), patch.object(board_packs, "SPARE_SPACE", 0),
                        patch.object(board_packs, "PATIENCE", 3), patch("platformio.util.get_systype", lambda: "windows_amd64")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        self.state = self.server.state = {"files": {}, "requests": [], "lock": threading.Lock(),
                                          "answer": lambda _name, _first, data: data}
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.packs, self.lines = [], []

    def pack(self, file, packages, **entry):
        """``packages``: {(kind, name, version): {path: bytes or None for an empty folder}}."""
        entries, listed = [], []
        for (kind, name, version), files in packages.items():
            manifest = "platform.json" if kind == "platforms" else "package.json"
            spec = {"owner": "platformio", "id": 1, "name": name, "requirements": None, "uri": None}
            files = {**files, manifest: json.dumps({"name": name, "version": version}).encode(), ".piopm": json.dumps(
                {"type": "platform" if kind == "platforms" else "tool", "name": name, "version": version, "spec": spec}).encode()}
            for path, data in files.items():
                member = tarfile.TarInfo(path)
                member.size, member.mode, member.mtime = len(data or b""), 0o755 if path.startswith("bin/") else 0o644, 1e9
                entries.append((f"{kind}/{name}@{version}/{path}", None if data is None else io.BytesIO(data), member))
            contents = [data for data in files.values() if data is not None]
            listed.append({"kind": kind, "owner": "platformio", "name": name, "version": version,
                           "files": len(contents), "bytes": sum(map(len, contents))})
        linked = self.write_pack(self.root / file, entries, 3, 0)
        data = self.state["files"][file] = (self.root / file).read_bytes()
        self.packs.append({"file": file, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "system": "*",
                           "linked": linked, "packages": listed, **entry})
        self.publish()
        return linked

    def publish(self):
        board_packs.MANIFEST.write_text(json.dumps({
            "schema": 1, "url": f"http://127.0.0.1:{self.server.server_port}/", "packs": self.packs}), encoding="utf-8")

    def install(self, *packages, platforms=(), **options):
        with atomic_package_writes(self.core, log=self.lines.append):
            return board_packs.install(self.core, {"packages": packages, "platforms": platforms},
                                       log=self.lines.append, **options)

    def two_chips(self):
        noise = os.urandom(6000)
        return self.pack("chips.tar.zst", {
            ("packages", "chip-a", "1.0.0"): {"include/same.h": noise, "bin/tool.exe": b"tool", "empty": None},
            ("packages", "chip-b", "1.0.0"): {"include/same.h": noise, "lib/b.a": b"b" * 50}})

    def assert_store_untouched(self):
        self.assertEqual(list((self.core / "packages").iterdir()), [])
        self.assertEqual(list((self.core / STAGING).iterdir()), [])

    def test_packages_and_platforms_arrive_complete_and_equal_files_share_one_copy(self):
        self.assertEqual(self.two_chips(), 6000)
        self.pack("platforms.tar.zst", {("platforms", "avr", "5.3.0"): {"boards/uno.json": b"{}"}})
        self.pack("other.tar.zst", {("packages", "chip-a", "1.0.0"): {"x": b"x"}}, system="linux_x86_64")
        self.assertEqual(self.install("platformio/chip-a@~1.0.0", "platformio/chip-b", platforms=["avr"]), 3)
        packages = self.core / "packages"
        same = [(packages / name / "include/same.h").stat() for name in ("chip-a", "chip-b")]
        self.assertEqual(same[0].st_ino, same[1].st_ino)
        self.assertTrue((packages / "chip-a/empty").is_dir())
        self.assertEqual((packages / "chip-a/bin/tool.exe").read_bytes(), b"tool")
        if os.name == "posix":
            self.assertEqual((packages / "chip-a/bin/tool.exe").stat().st_mode & 0o777, 0o755)
        self.assertTrue((self.core / "platforms/avr/boards/uno.json").is_file())
        self.assertNotIn("other.tar.zst", {name for name, _first in self.state["requests"]})
        self.assertEqual(list((self.core / ".cache/board-packs").iterdir()), [], "Unpacked packs are not kept")
        self.assertEqual(list((self.core / STAGING).iterdir()), [])
        self.assertTrue(self.lines[-1].startswith("Board tools: 100%"), self.lines)
        self.state["requests"].clear()
        self.assertEqual(self.install("platformio/chip-a", platforms=["avr"]), 0, "Installed packages are not fetched again")
        self.assertEqual(self.state["requests"], [])

    def test_one_package_of_a_pack_gets_a_file_stored_under_another(self):
        self.two_chips()
        self.assertEqual(self.install("platformio/chip-b"), 1)
        self.assertEqual((self.core / "packages/chip-b/include/same.h").stat().st_size, 6000)
        self.assertFalse((self.core / "packages/chip-a").exists())

    def test_a_drive_without_hard_links_gets_copies(self):
        self.two_chips()
        with patch.object(os, "link", side_effect=OSError("not supported")):
            self.assertEqual(self.install("platformio/chip-a", "platformio/chip-b"), 2)
        contents = {(self.core / "packages" / name / "include/same.h").read_bytes() for name in ("chip-a", "chip-b")}
        self.assertEqual(len(contents), 1)

    def test_dropped_connections_and_a_stopped_run_continue_where_they_were(self):
        self.two_chips()
        dropped = set()

        def drop_once(name, first, data):
            if first in dropped or len(data) < 1000:
                return data
            dropped.add(first)
            return data[:300]
        self.state["answer"] = drop_once
        self.assertEqual(self.install("platformio/chip-a"), 1)
        self.assertIn(300, {first % 1000 for _name, first in self.state["requests"]}, "Only the rest is asked for again")

        self.state["answer"] = lambda name, first, data: data if first < 3000 else None  # A server that stops answering.
        self.assertEqual(self.install("platformio/chip-b"), 0)
        self.assertFalse((self.core / "packages/chip-b").exists())
        self.assertEqual(list((self.core / STAGING).iterdir()), [])
        with open(self.core / ".cache/board-packs/chips.tar.zst.parts", "a", encoding="ascii") as marks:
            marks.write("5")  # Ended in the middle of a line: this range is not finished.
        self.state["requests"].clear()
        self.state["answer"] = lambda _name, _first, data: data
        self.assertEqual(self.install("platformio/chip-b"), 1)
        asked = {first for _name, first in self.state["requests"]}
        self.assertTrue(asked.isdisjoint({0, 1000, 2000}) and 5000 in asked, asked)

    def test_a_damaged_pack_is_fetched_once_more_and_never_installed(self):
        self.two_chips()
        for spoiled, installed in ((1, 1), (99, 0)):
            left = [spoiled]

            def damage(_name, first, data, left=left):
                if first == 2000 and left[0]:
                    left[0] -= 1
                    return bytes([data[0] ^ 1]) + data[1:]
                return data
            self.state["answer"] = damage
            self.assertEqual(self.install("platformio/chip-a" if installed else "platformio/chip-b"), installed)
        self.assertFalse((self.core / "packages/chip-b").exists())
        self.assertTrue(any("does not match its checksum" in line for line in self.lines))

    def test_a_missing_pack_is_left_to_the_registry(self):
        self.two_chips()
        self.pack("tools.tar.zst", {("packages", "tool", "2.0.0"): {"bin/t": b"t"}})
        del self.state["files"]["chips.tar.zst"]
        self.assertEqual(self.install("platformio/chip-a", "platformio/tool"), 1)
        self.assertTrue(any("chips.tar.zst was not installed: HTTP Error 404" in line for line in self.lines), self.lines)
        self.assertEqual([path.name for path in (self.core / "packages").iterdir()], ["tool"])
        self.assertEqual(self.install("platformio/unknown", "platformio/tool@~3.0.0"), 0)

    def test_a_kept_pack_serves_its_boards_later_without_a_network(self):
        self.pack("cores.tar.zst", {("packages", "core-a", "1.0.0"): {"a": b"a"}, ("packages", "core-b", "1.0.0"): {"b": b"b"}},
                  keep=True)
        (self.core / ".cache/board-packs").mkdir()
        (self.core / ".cache/board-packs/old-pack.tar.zst").write_bytes(b"of an earlier version")
        self.assertEqual(self.install(keep_offline=True), 0)
        self.assertEqual({path.name for path in (self.core / ".cache/board-packs").iterdir()},
                         {"cores.tar.zst", "cores.tar.zst.parts"})
        self.state["files"].clear()
        self.state["requests"].clear()
        unpack = board_packs._unpack
        with patch.object(board_packs, "_unpack", lambda *args: (unpack(*args), time.sleep(1.6))):
            self.assertEqual(self.install("platformio/core-b"), 1)
        self.assertEqual(self.lines[-3:-1], ["Adding 1 board tool package (already downloaded)...",
                                             "Board tools: 99% (unpacked 0 of 0 MB)"])
        self.assertEqual(self.state["requests"], [])
        self.assertTrue((self.core / "packages/core-b/b").is_file())
        self.assertFalse((self.core / "packages/core-a").exists())

    def test_a_full_drive_is_named_before_anything_is_written(self):
        self.two_chips()
        with patch.object(board_packs, "SPARE_SPACE", 1 << 60), self.assertRaisesRegex(board_packs.NotEnoughSpace, "GB is free"):
            self.install("platformio/chip-a")
        self.assertEqual(self.state["requests"], [])
        self.assertEqual(list((self.core / "packages").iterdir()), [])

    def test_names_that_leave_the_staging_folder_are_refused(self):
        for name in ("packages/bad@1.0.0/../../../evil", "/packages/bad@1.0.0/evil", "packages/bad@1.0.0/C:evil",
                     "packages/bad@1.0.0/..\\evil"):
            with self.subTest(name=name):
                self.packs.clear()
                data = io.BytesIO(b"evil")
                member = tarfile.TarInfo(name)
                member.size = 4
                self.write_pack(self.root / "bad.tar.zst", [(name, data, member)], 3, 0)
                packed = self.state["files"]["bad.tar.zst"] = (self.root / "bad.tar.zst").read_bytes()
                self.packs.append({"file": "bad.tar.zst", "size": len(packed), "sha256": hashlib.sha256(packed).hexdigest(),
                                   "system": "*", "packages": [{"kind": "packages", "owner": "platformio", "name": "bad",
                                                                "version": "1.0.0", "files": 1, "bytes": 4}]})
                self.publish()
                self.assertEqual(self.install("platformio/bad"), 0)
                self.assert_store_untouched()
                self.assertFalse(list(self.root.rglob("*evil")))

    def test_shipped_manifest_names_each_package_once_per_system(self):
        manifest = json.loads((ROOT / "direct/board-packs.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], 1)
        for system in ("windows_amd64", "linux_x86_64"):
            names = [(package["kind"], package["name"], package["version"]) for entry in manifest["packs"]
                     if entry["system"] in ("*", system) for package in entry["packages"]]
            self.assertEqual(len(names), len(set(names)), system)
            self.assertEqual(len(names), 44, f"{system} lacks packages; run direct/build_board_packs.py for it too")
            # Espressif's platform.py chooses these by the system it runs on; a plan made elsewhere named the others.
            debuggers = [version[:5] for _, name, version in names if name.endswith("-esp-elf-gdb")]
            self.assertEqual(debuggers, ["11.2." if system == "windows_amd64" else "12.1."] * 2)
        for entry in manifest["packs"]:
            self.assertRegex(entry["sha256"], "^[0-9a-f]{64}$")
            self.assertIn(entry["sha256"][:8], entry["file"], "A new build never replaces a pack older versions still name")


if __name__ == "__main__":
    unittest.main()
