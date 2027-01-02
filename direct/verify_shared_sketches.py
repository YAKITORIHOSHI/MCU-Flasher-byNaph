#!/usr/bin/env python3
"""Shared Sketch: IDs, uses, the SHARED folder. No real account, database or hardware.

On its own this runs against a small database in memory. Started through Firebase's ``emulators:exec --only
database,auth`` for the project ``demo-mcu-cloud-rules`` (see verify_cloud_rules.js), the same checks run once more
against the emulators with ``direct/cloud/database.rules.json``. Only loopback emulators are accepted.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from direct.verify_cloud_sketch_service import MemoryStore, isolate_secret_keys
from main.core import cloud_sketch_service as cloud
from main.core import shared_sketches as shared

RULES = ROOT / "direct" / "cloud" / "database.rules.json"
BLINK = "void setup() {\n  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);\n}\nvoid loop() {}\n"


def setUpModule():
    (ROOT / "temp" / "audit").mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="shared-secret-keys-", dir=ROOT / "temp" / "audit"))
    unittest.addModuleCleanup(shutil.rmtree, folder, True)
    unittest.addModuleCleanup(isolate_secret_keys(folder).close)


def refuse(request, code, body):
    raise urllib.error.HTTPError(request.full_url, code, "Fixture", {}, io.BytesIO(json.dumps(body).encode()))


class MemoryDatabase:
    """Accounts and a database in memory, with the published rules' answers for shared sketches."""

    def __init__(self):
        self.data, self.lock, self.people = {}, threading.RLock(), {}

    def read(self, path):
        value = self.data
        for name in filter(None, path.split("/")):
            value = value.get(name) if isinstance(value, dict) else None
        return value

    def write(self, path, value):
        *parents, last = path.split("/")
        node = self.data
        for name in parents:
            node = node.setdefault(name, {})
        node.pop(last, None) if value is None else node.__setitem__(last, value)

    def __call__(self, request, *, timeout, max_bytes):
        url = urllib.parse.urlsplit(request.full_url)
        if url.hostname == "identitytoolkit.googleapis.com":
            email = json.loads(request.data).get("email", "")
            uid = self.people.setdefault(email, f"person-{len(self.people)}")
            return {"localId": uid, "idToken": "token-" + uid, "refreshToken": "refresh", "expiresIn": "3600"}, {}
        query = urllib.parse.parse_qs(url.query)
        uid = query["auth"][0].removeprefix("token-")
        path = url.path.removesuffix(".json").strip("/")
        method, body = request.get_method(), json.loads(request.data) if request.data else None
        with self.lock:
            if method == "GET":
                value = self.read(path)
                if not self.may_read(path, uid):
                    refuse(request, 401, {"error": "Permission denied"})
                if "shallow" in query and isinstance(value, dict):
                    value = dict.fromkeys(value, True)
                return json.loads(json.dumps(value)), {"ETag": json.dumps(value)[:0] + "etag"}
            changes = ({f"{path}/{key}".strip("/"): value for key, value in body.items()} if method == "PATCH"
                       else {path: body})
            claim = path.startswith("shared_sketches/") and method == "PATCH"
            if not (self.may_claim(path, uid, body) if claim else
                    all(self.may_write(place, uid, value) for place, value in changes.items())):
                refuse(request, 401, {"error": "Permission denied"})
            for place, value in changes.items():
                if value == {".sv": {"increment": 1}}:
                    value = (self.read(place) or 0) + 1
                elif value == {".sv": "timestamp"}:
                    value = time.time()
                self.write(place, value)
            return body, {}

    def may_read(self, path, uid):
        top, name, *rest = path.split("/")
        if top == "users":
            return name == uid
        entry = self.read(f"{top}/{name}") or {}
        return rest in (["info"], ["used"]) or rest == ["files"] and (
            entry.get("info", {}).get("limit") == 0 or entry.get("claims", {}).get(uid, 0) > time.time() - 120)

    def may_write(self, path, uid, value):
        top, name = path.split("/")[:2]
        if top == "users":
            return name == uid
        entry = self.read(f"{top}/{name}")
        return (entry or {"owner": uid})["owner"] == uid and (value is None or value["owner"] == uid)

    def may_claim(self, path, uid, body):
        entry = self.read(path)
        return bool(entry and set(body) == {"used", "claims/" + uid}
                    and (entry["info"]["limit"] == 0 or entry["used"] < entry["info"]["limit"]))


class SharedChecks(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="shared-", dir=ROOT / "temp" / "audit"))
        self.addCleanup(shutil.rmtree, cloud._io_path(self.folder), True)
        self.database = self.make_database()
        self.owner, self.friend = self.person("owner"), self.person("friend")

    make_database = staticmethod(MemoryDatabase)

    def person(self, name):
        home = self.folder / name
        service = cloud.CloudSketchService(credential_store=MemoryStore(), data_dir=home / "cloud", transport=self.database,
                                           source_root_provider=lambda: home / "_MCUFlasherByNaph_src")
        service.create_account(f"{name}-{time.time_ns()}@example.com", "fixture-password")
        return service

    def sketch(self, name="Blink", files=None):
        root = self.folder / "local" / name
        for path, text in (files or {f"{name}.ino": BLINK, "src/h/Pins.h": "#pragma once\n", "data/index.html": "<p>",
                                     "AGENTS.md": "the app's own", ".secret-keys": "never"}).items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text, encoding="utf-8")
        return self.owner.upload_project(root)

    def files(self, folder):
        return {item.relative_to(folder).as_posix() for item in folder.rglob("*") if item.is_file()}

    def test_an_id_works_as_often_as_its_owner_chose(self):
        meta = self.sketch()
        row = self.owner.shared.create(meta["id"], 2)
        self.assertRegex(row["id"], r"^mc-flshr-sktch-[A-Za-z0-9]{8}$")
        seen = self.friend.shared.look_up(f"Here it is: {row['id']}.")
        self.assertEqual((seen["name"], seen["limit"], seen["used"], seen["kind"]), ("Blink", 2, 0, shared.SKETCH))
        first = self.friend.shared.download(row["id"])
        self.assertEqual(first, self.folder / "friend" / "_MCUFlasherByNaph_src" / "SHARED" / "Blink")
        self.assertEqual(self.files(first), {"Blink.ino", "src/h/Pins.h", "data/index.html"})
        self.assertEqual((first / "Blink.ino").read_text(encoding="utf-8"), BLINK)
        second = self.friend.shared.download(row["id"])
        self.assertEqual(self.files(second), {"Blink (1).ino", "src/h/Pins.h", "data/index.html"})
        with self.assertRaisesRegex(cloud.CloudError, "for 2 uses, and all are used"):
            self.friend.shared.download(row["id"])
        self.assertEqual({item.name for item in first.parent.iterdir()}, {"Blink", "Blink (1)"})
        rows = self.owner.shared.rows(meta["id"])
        self.assertEqual([(item["id"], item["used"]) for item in rows], [(row["id"], 2)])
        self.assertEqual(shared.uses_text(rows[0]), "Used 2 of 2 times · used up")
        self.assertEqual(self.owner.shared.rows("another"), [])
        self.assertEqual(self.friend.shared.rows(), [])

    def test_a_permanent_id_keeps_working_until_its_owner_stops_it(self):
        meta = self.sketch()
        row = self.owner.shared.create(meta["id"], shared.PERMANENT)
        for _use in range(4):
            self.friend.shared.download(row["id"])
        self.assertEqual(shared.uses_text(self.owner.shared.rows()[0]), "Permanent · used 4 times")
        self.owner.shared.stop(row["id"])
        self.assertEqual(self.owner.shared.rows(), [])
        with self.assertRaisesRegex(cloud.CloudError, "No shared sketch has this ID"):
            self.friend.shared.download(row["id"])

    def test_two_people_cannot_both_have_the_last_use(self):
        row = self.owner.shared.create(self.sketch()["id"], 1)
        others = [self.friend, *(self.person(f"other{number}") for number in range(3))]
        def use(person):
            try:
                return person.shared.download(row["id"])
            except cloud.CloudError as error:
                return str(error)
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(use, others))
        self.assertEqual(sum(isinstance(result, Path) for result in results), 1, results)
        self.assertTrue(all("for 1 use, and it is used" in result for result in results if isinstance(result, str)), results)

    def test_a_shared_copy_stays_as_it_was_shared(self):
        meta = self.sketch()
        row = self.owner.shared.create(meta["id"], shared.PERMANENT)
        local = self.folder / "local" / "Blink"
        (local / "Blink.ino").write_text(BLINK + "// newer\n", encoding="utf-8")
        self.owner.upload_project(local, replace_id=meta["id"], expected_revision=1)
        self.assertEqual((self.friend.shared.download(row["id"]) / "Blink.ino").read_text(encoding="utf-8"), BLINK)

    def test_a_simulator_project_has_ids_of_its_own(self):
        meta = self.sketch("Robot", {"Robot.mcusim": "{}", "sketches/Arm/Arm.ino": BLINK})
        row = self.owner.shared.create(meta["id"], shared.PERMANENT)
        self.assertRegex(row["id"], r"^mc-flshr-simul-[A-Za-z0-9]{8}$")
        self.assertEqual(self.friend.shared.look_up(row["id"])["kind"], shared.SIMULATOR)
        self.assertEqual(self.files(self.friend.shared.download(row["id"])), {"Robot.mcusim", "sketches/Arm/Arm.ino"})
        self.assertEqual(self.files(self.friend.shared.download(row["id"])), {"Robot (1).mcusim", "sketches/Arm/Arm.ino"})

    def test_the_main_sketch_has_the_name_of_its_folder(self):
        for name, files, expected in (
                ("Motor", {"Motor.ino": BLINK, "Motor.mcusim": "{}"}, {"Motor (1).ino", "Motor (1).mcusim"}),
                ("Plain", {"Plain.c": "int main(void) {\n  while (1) {}\n}\n"}, {"Plain (1).c"}),
                ("Script", {"main.py": "from machine import Pin\n"}, {"main.py"})):
            with self.subTest(name=name):
                row = self.owner.shared.create(self.sketch(name, files)["id"], shared.PERMANENT)
                self.friend.shared.download(row["id"])
                again = self.friend.shared.download(row["id"])
                self.assertEqual((again.name, self.files(again)), (f"{name} (1)", expected))

    def test_deleting_the_cloud_sketch_or_the_account_stops_its_ids(self):
        one, two = self.sketch("One"), self.sketch("Two")
        first, second = (self.owner.shared.create(meta["id"], 5)["id"] for meta in (one, two))
        self.owner.delete_sketch(one["id"], one["revision"])
        self.assertEqual([row["id"] for row in self.owner.shared.rows()], [second])
        self.owner.delete_account("fixture-password")
        for share_id in (first, second):
            with self.assertRaisesRegex(cloud.CloudError, "No shared sketch has this ID"):
                self.friend.shared.look_up(share_id)

    def test_an_interrupted_download_takes_no_second_use(self):
        row = self.owner.shared.create(self.sketch()["id"], 1)
        database, broken = self.database, [True]
        def transport(request, **options):
            if broken[0] and "/files.json" in request.full_url:
                raise OSError("Fixture network is gone")
            return database(request, **options)
        self.friend._transport = transport
        with self.assertRaisesRegex(cloud.CloudError, "takes no second use"):
            self.friend.shared.download(row["id"])
        broken[0] = False
        self.assertEqual(self.friend.shared.download(row["id"]).name, "Blink")
        self.assertEqual(self.owner.shared.rows()[0]["used"], 1)
        with self.assertRaisesRegex(cloud.CloudError, "it is used"):
            self.friend.shared.download(row["id"])

    def test_nobody_reads_the_files_without_a_use_or_another_account(self):
        row = self.owner.shared.create(self.sketch()["id"], 3)
        for path in (f"shared_sketches/{row['id']}/files", f"users/{self.owner._uid}/cloud_sketches",
                     f"users/{self.owner._uid}/shared_ids"):
            with self.subTest(path=path), self.assertRaises(cloud.CloudDenied):
                self.friend._cloud("GET", path)
        with self.assertRaises(cloud.CloudDenied):
            self.friend._cloud("PATCH", "", {f"shared_sketches/{row['id']}": None})
        self.assertEqual(self.owner.shared.rows()[0]["used"], 0)


class EmulatorDatabase:
    """Sends the app's requests to Firebase's own emulators."""

    def __init__(self):
        self.hosts = {"identitytoolkit.googleapis.com": os.environ["FIREBASE_AUTH_EMULATOR_HOST"],
                      urllib.parse.urlsplit(cloud.firebase_configuration()["firebase_database_url"]).hostname:
                          os.environ["FIREBASE_DATABASE_EMULATOR_HOST"]}
        for host in self.hosts.values():
            assert re.fullmatch(r"(127\.0\.0\.1|localhost):[0-9]{2,5}", host), "Only loopback emulators are accepted"
        rules = urllib.request.Request(f"http://{os.environ['FIREBASE_DATABASE_EMULATOR_HOST']}/.settings/rules.json?ns={self.NAMESPACE}",
                                       RULES.read_bytes(), {"Authorization": "Bearer owner"}, method="PUT")
        self.opener.open(rules, timeout=10).close()

    NAMESPACE = "demo-mcu-cloud-rules-default-rtdb"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def __call__(self, request, *, timeout, max_bytes):
        url = urllib.parse.urlsplit(request.full_url)
        host = self.hosts[url.hostname]
        path = "/" + url.hostname + url.path if url.hostname.startswith("identity") else url.path
        query = url.query + ("" if url.hostname.startswith("identity") else f"&ns={self.NAMESPACE}")
        again = urllib.request.Request(f"http://{host}{path}?{query}", request.data, dict(request.header_items()),
                                       method=request.get_method())
        with self.opener.open(again, timeout=timeout) as response:
            return json.loads(response.read()), dict(response.headers.items())


@unittest.skipUnless(os.environ.get("FIREBASE_DATABASE_EMULATOR_HOST"), "Firebase's emulators are not running")
class SharedRulesChecks(SharedChecks):
    make_database = EmulatorDatabase


class IdChecks(unittest.TestCase):
    def test_ids_are_read_out_of_what_a_person_pastes(self):
        for text in ("mc-flshr-sktch-AbCd2345", "  mc-flshr-sktch-AbCd2345\n", "ID: “MC-FLSHR-SKTCH-AbCd2345”, enjoy"):
            self.assertEqual(shared.read_share_id(text), "mc-flshr-sktch-AbCd2345")
        for text in ("", "mc-flshr-sktch-AbC", "mc-flshr-sktch-AbCd23456", "mc-flshr-other-AbCd2345", None):
            with self.subTest(text=text), self.assertRaises(cloud.CloudError):
                shared.read_share_id(text)
        made = {shared.new_share_id(shared.SIMULATOR) for _ in range(500)}
        self.assertEqual(len(made), 500)
        self.assertTrue(all(shared.read_share_id(item) == item and not set("0O1lI") & set(item[-8:]) for item in made))

    def test_a_cloud_without_the_new_rules_says_so(self):
        service = cloud.CloudSketchService(credential_store=MemoryStore(), transport=lambda request, **_options:
                                           refuse(request, 401, {"error": "Permission denied"}))
        with patch.object(service, "_uid", "me"), patch.object(service, "_id_token", "token"), \
                patch.object(service, "_expires_at", time.time() + 3600), \
                self.assertRaisesRegex(cloud.CloudError, "not switched on"):
            service.shared.look_up("mc-flshr-sktch-AbCd2345")


if __name__ == "__main__":
    unittest.main(verbosity=1)
