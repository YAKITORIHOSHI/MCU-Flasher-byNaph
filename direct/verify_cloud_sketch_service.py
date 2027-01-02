#!/usr/bin/env python3
"""Isolated cloud REST/security checks; no real account, keyring, DB or hardware."""
from __future__ import annotations

import contextlib
import ast
import base64
import copy
import hashlib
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
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from main.core import cloud_sketch_service as cloud
from main.core.credential_store import CredentialStore, SecureStorageError
from src.modules import offline_runtime as offline

CONFIG = cloud.firebase_configuration()


def isolate_secret_keys(folder: Path) -> contextlib.ExitStack:
    """Signing in copies Cloud Keys into Secret Keys' folder: keep it, and its key, out of the app's data."""
    from main.core import secret_keys
    stack = contextlib.ExitStack()
    stack.enter_context(patch.object(secret_keys, "_home", lambda: folder / "secret-keys"))
    stack.enter_context(patch.object(secret_keys, "_computer_key_cache", None))
    return stack


def setUpModule():
    (ROOT / "temp" / "audit").mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="cloud-secret-keys-", dir=ROOT / "temp" / "audit"))
    unittest.addModuleCleanup(shutil.rmtree, folder, True)
    unittest.addModuleCleanup(isolate_secret_keys(folder).close)


class CloudStatusChecks(unittest.TestCase):
    """Exercise the production completion messages without constructing Qt."""

    def finish(self, state, *, refresh_error="", error=""):
        path = ROOT / "main/qt/cloud_sketch_panel.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        panel_class = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                           and node.name == "CloudSketchPanel")
        method = next(node for node in panel_class.body if isinstance(node, ast.FunctionDef)
                      and node.name == "_finish_job")
        method.decorator_list = []
        scope = {}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), "exec"), scope)
        panel = SimpleNamespace(_closed=False, _generation=1, _status=Mock(), _complete_job=Mock(), signed_in=Mock(),
                                _this_sketch=False, _noun="sketch")
        panel._apply_state = lambda value: setattr(panel, "_state", value)
        scope["_finish_job"](panel, 1, dict(kind="initialize", state=state,
                                          refresh_error=refresh_error, error=error))
        panel._complete_job.assert_called_once()
        return panel._status.setText.call_args.args[0]

    def test_locked_configuration_is_visible_in_primary_status(self):
        message = self.finish(dict(authenticated=False, connectivity=False,
                                   configuration_error="The desktop keyring is locked."))
        self.assertEqual(message, "The desktop keyring is locked.")

    def test_database_access_failure_retains_safe_reason_after_authentication(self):
        message = self.finish(dict(authenticated=True, connectivity=True),
                              refresh_error="Firebase denied access. Check database security rules.")
        self.assertIn("denied access", message)
        self.assertNotIn("ready", message)

    def test_operation_error_takes_precedence_over_configuration_diagnostic(self):
        self.assertEqual(self.finish(dict(authenticated=False, configuration_error="keyring locked"),
                                     error="Sign-in failed"), "Sign-in failed")


class RedirectedDirectoryChecks(unittest.TestCase):
    MOUNT_POINT_TAG = 0xA0000003

    def legacy_path(self, tag=0):
        path = Mock(spec=["is_symlink", "lstat"])
        path.is_symlink.return_value = False
        path.lstat.return_value = SimpleNamespace(st_reparse_tag=tag)
        return path

    def test_legacy_windows_junction_is_redirected(self):
        path = self.legacy_path(self.MOUNT_POINT_TAG)
        with patch.object(cloud.sys, "platform", "win32"), patch.object(
                cloud.stat, "IO_REPARSE_TAG_MOUNT_POINT", self.MOUNT_POINT_TAG, create=True):
            self.assertTrue(cloud._redirected_directory(path))
        path.lstat.assert_called_once_with()

    def test_legacy_windows_regular_and_cloud_placeholder_folders_are_preserved(self):
        for tag in (0, 0x9000001A):  # IO_REPARSE_TAG_CLOUD is not a junction.
            with self.subTest(tag=hex(tag)):
                path = self.legacy_path(tag)
                with patch.object(cloud.sys, "platform", "win32"), patch.object(
                        cloud.stat, "IO_REPARSE_TAG_MOUNT_POINT", self.MOUNT_POINT_TAG, create=True):
                    self.assertFalse(cloud._redirected_directory(path))
                path.lstat.assert_called_once_with()

    def test_legacy_windows_missing_and_unavailable_paths_are_not_redirected(self):
        for error in (FileNotFoundError, NotADirectoryError, PermissionError, ValueError):
            with self.subTest(error=error.__name__):
                path = self.legacy_path()
                path.lstat.side_effect = error("Fixture unavailable path")
                with patch.object(cloud.sys, "platform", "win32"):
                    self.assertFalse(cloud._redirected_directory(path))

    def test_symbolic_links_are_rejected_before_junction_inspection(self):
        path = Mock(spec=["is_symlink", "is_junction", "lstat"])
        path.is_symlink.return_value = True
        self.assertTrue(cloud._redirected_directory(path))
        path.is_junction.assert_not_called()
        path.lstat.assert_not_called()

    def test_modern_junction_method_is_preserved(self):
        for platform in ("win32", "linux"):
            for redirected in (False, True):
                with self.subTest(platform=platform, redirected=redirected):
                    path = Mock(spec=["is_symlink", "is_junction", "lstat"])
                    path.is_symlink.return_value = False
                    path.is_junction.return_value = redirected
                    with patch.object(cloud.sys, "platform", platform):
                        self.assertEqual(cloud._redirected_directory(path), redirected)
                    path.is_junction.assert_called_once_with()
                    path.lstat.assert_not_called()

    def test_legacy_non_windows_paths_do_not_use_windows_reparse_tags(self):
        path = self.legacy_path(self.MOUNT_POINT_TAG)
        with patch.object(cloud.sys, "platform", "linux"):
            self.assertFalse(cloud._redirected_directory(path))
        path.lstat.assert_not_called()


class MemoryStore:
    status = True, "Fixture secure store"

    def __init__(self):
        self.values = {}

    def get(self, key):
        return copy.deepcopy(self.values.get(key))

    def set(self, key, value):
        self.values[key] = copy.deepcopy(value)

    def delete(self, key):
        self.values.pop(key, None)


class MemoryHTTP:
    def __init__(self):
        self.data = {}
        self.calls = []
        self.uid = "fixture-user"
        self.force_conflict = False
        self.reject_edit_times = False  # Rules published before edit times existed.
        self.reject_tags = False  # Rules published before the hidden sketch ID existed.

    def response(self):
        return {"localId": self.uid, "idToken": "fixture-id-token", "refreshToken": "fixture-refresh-token",
                "expiresIn": "3600", "email": "user@example.com"}

    def fail(self, request, code=400, message="INVALID_LOGIN_CREDENTIALS"):
        raise urllib.error.HTTPError(request.full_url, code, "Fixture", {},
                                     io.BytesIO(json.dumps({"error": {"message": message}}).encode()))

    def __call__(self, request, *, timeout, max_bytes):
        self.calls.append(request)
        assert 0 < timeout <= 15 and max_bytes <= cloud.MAX_RESPONSE_BYTES
        url = urllib.parse.urlsplit(request.full_url)
        if url.hostname == "identitytoolkit.googleapis.com":
            return ({} if url.path.endswith(":delete") else self.response()), {}
        if url.hostname == "securetoken.googleapis.com":
            return {"user_id": self.uid, "id_token": "fixture-refreshed-id-token",
                    "refresh_token": "fixture-new-refresh", "expires_in": "3600"}, {}
        assert url.hostname == urllib.parse.urlsplit(CONFIG["firebase_database_url"]).hostname
        if request.get_method() == "HEAD":
            return None, {}
        assert urllib.parse.parse_qs(url.query)["auth"][0].startswith("fixture-")
        names = url.path.removesuffix(".json").strip("/").split("/")
        assert names[:2] == ["users", self.uid]
        parent = self.data
        for name in names[:-1]:  # A read never creates the nodes on its way.
            parent = (parent.get(name) or {}) if request.get_method() == "GET" else parent.setdefault(name, {})
        key = names[-1]
        old = parent.get(key)
        etag = ('"' + hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest() + '"') if old else "null_etag"
        method = request.get_method()
        if method == "GET":
            result = ({name: True for name in old} if isinstance(old, dict) else old) if "shallow=true" in url.query else old
            return copy.deepcopy(result), {"ETag": etag}
        if method == "PUT":
            if self.force_conflict or request.get_header("If-match") != etag:
                self.fail(request, 412, "Fixture conflict")
            body = json.loads(request.data)
            meta = body.get("meta", {}) if isinstance(body, dict) else {}
            if self.reject_edit_times and "edited_at" in meta:
                self.fail(request, 401, "Permission denied")
            if self.reject_tags and ("tag" in meta or key == "tag"):
                self.fail(request, 401, "Permission denied")
            parent[key] = json.loads(request.data)
            return copy.deepcopy(parent[key]), {}
        if method == "DELETE":
            if self.force_conflict or (request.get_header("If-match") and request.get_header("If-match") != etag):
                self.fail(request, 412, "Fixture conflict")
            parent.pop(key, None)
            return None, {}
        raise AssertionError(method)


class CloudChecks(unittest.TestCase):
    def setUp(self):
        audit = ROOT / "temp" / "audit"
        audit.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(prefix="cloud-service-", dir=audit))
        self.addCleanup(shutil.rmtree, cloud._io_path(self.folder))
        self.store = MemoryStore()
        self.http = MemoryHTTP()
        self.service = self.make_service()
        self.local = self.folder / "local"
        self.local.mkdir()
        (self.local / "Sketch.ino").write_bytes(b"void setup() {}\nvoid loop() {}\n")
        (self.local / "Header.h").write_bytes(b"#pragma once\n")
        real_network = patch.object(cloud.urllib.request, "build_opener", side_effect=AssertionError("Real HTTP forbidden"))
        real_network.start()
        self.addCleanup(real_network.stop)

    def make_service(self):
        return cloud.CloudSketchService(credential_store=self.store,
                                        transport=self.http, data_dir=self.folder / "user-cloud",
                                        source_root_provider=lambda: self.folder / "_MCUFlasherByNaph_src")

    def login(self, **options):
        return self.service.sign_in(" user@example.com ", " literal password ", **options)

    def upload(self):
        self.login()
        original = self.local
        result = self.service.upload_project(original)
        self.assertFalse((original / cloud.LINK_NAME).exists())
        self.local = self.service.pull_project(result["id"])
        return result

    def test_temporary_login_preserves_literal_password_and_saves_nothing(self):
        result = self.login()
        self.assertEqual(result["uid"], "fixture-user")
        payload = json.loads(self.http.calls[0].data)
        self.assertEqual(payload["password"], " literal password ")
        self.assertEqual(payload["email"], "user@example.com")
        self.assertFalse(self.store.values)

    def test_listing_classifies_current_revisions_using_only_shallow_file_keys(self):
        self.login()
        (self.local / "Sketch.ino").unlink()
        (self.local / "Sketch.INO").write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
        (self.local / "main.py").write_text("from machine import Pin\n", encoding="utf-8")
        arduino = self.service.upload_project(self.local, "Sensor")
        previous = self.service.upload_project(self.local, "Script")
        python_root = self.folder / "python"
        python_root.mkdir()
        shutil.copyfile(self.local / "main.py", python_root / "main.py")
        micropython = self.service.upload_project(python_root, "Script", replace_id=previous["id"],
                                                  expected_revision=previous["revision"])
        records = self.http.data["users"][self.http.uid]["cloud_sketches"]
        records[micropython["id"]]["versions"]["r2"]["files"].update(a=True, _w=True)
        self.http.calls.clear()

        rows = self.service.list_sketches()
        self.assertEqual({row["id"]: row["language"] for row in rows},
                         {arduino["id"]: "Standard Arduino", micropython["id"]: "MicroPython"})
        base = f"/users/{self.http.uid}/cloud_sketches"
        expected = [("GET", base, ["true"])]
        for meta in (arduino, micropython):
            sketch = f"{base}/{meta['id']}"
            expected.extend([("GET", sketch + "/meta", None),
                             ("GET", f"{sketch}/versions/r{meta['revision']}/files", ["true"])])
        requests = []
        for request in self.http.calls:
            url = urllib.parse.urlsplit(request.full_url)
            requests.append((request.get_method(), url.path.removesuffix(".json"),
                             urllib.parse.parse_qs(url.query).get("shallow")))
        self.assertCountEqual(requests, expected)

        files_path = f"{base}/{micropython['id']}/versions/r{micropython['revision']}/files.json"

        def unavailable(request, **kwargs):
            url = urllib.parse.urlsplit(request.full_url)
            if url.path == files_path and urllib.parse.parse_qs(url.query).get("shallow") == ["true"]:
                self.http.fail(request, 500, "Fixture file keys unavailable")
            return self.http(request, **kwargs)

        with patch.object(self.service, "_transport", unavailable):
            rows = {row["id"]: row for row in self.service.list_sketches()}
        self.assertNotIn("language", rows[micropython["id"]])
        self.assertEqual(rows[arduino["id"]]["language"], "Standard Arduino")

    def test_duplicate_upload_requires_choice_and_numbers_available_names(self):
        self.login()
        first = self.service.upload_project(self.local, "Sensor")
        with self.assertRaises(cloud.CloudNameConflict) as caught:
            self.service.upload_project(self.local, " sensor ")
        self.assertEqual(caught.exception.matches[0]["id"], first["id"])
        self.assertEqual(len(self.service.list_sketches()), 1)
        for number in (1, 2):
            copy = self.service.upload_project(self.local, "Sensor", duplicate=True)
            self.assertEqual(copy["name"], f"Sensor ({number})")
            self.assertNotEqual(copy["id"], first["id"])
        self.assertFalse((self.local / cloud.LINK_NAME).exists())

    def test_replace_retains_identity_history_and_local_sources(self):
        meta = self.upload()
        original = (self.local / "Sketch.ino").read_bytes()
        result = self.service.upload_project(self.local, meta["name"], replace_id=meta["id"], expected_revision=1)
        self.assertEqual(result["id"], meta["id"])
        self.assertEqual(result["revision"], 2)
        self.assertEqual([row["revision"] for row in self.service.list_revisions(meta["id"])], [2, 1])
        self.assertEqual((self.local / "Sketch.ino").read_bytes(), original)
        self.assertEqual(cloud.read_project_link(self.local)["revision"], 1)
        with self.assertRaises(cloud.CloudConflict):
            self.service.upload_project(self.local, meta["name"], replace_id=meta["id"], expected_revision=1)

    def test_rename_keeps_versions_and_delete_keeps_local_working_copy(self):
        meta = self.upload()
        before = {path.name: path.read_bytes() for path in self.local.iterdir() if path.is_file()}
        renamed = self.service.rename_sketch(meta["id"], "測定 sketch", 1)
        self.assertEqual(renamed["name"], "測定 sketch")
        self.assertEqual(renamed["revision"], 2)
        self.assertEqual(self.service.working_directory(meta["id"], renamed["name"]), self.local)
        self.assertEqual(len(self.service.list_revisions(meta["id"])), 2)
        with self.assertRaises(cloud.CloudConflict):
            self.service.delete_sketch(meta["id"], 1)
        self.service.delete_sketch(meta["id"], 2)
        self.assertEqual(self.service.list_sketches(), [])
        self.assertEqual({path.name: path.read_bytes() for path in self.local.iterdir() if path.is_file()}, before)

    def test_rename_takes_the_main_ino_along_and_relinks_the_renamed_local_copy(self):
        self.login()
        project = self.folder / "Sensor"
        project.mkdir()
        (project / "Sensor.ino").write_bytes(b"void setup() {}\nvoid loop() {}\n")
        (project / "Header.h").write_bytes(b"#pragma once\n")
        meta = self.service.upload_project(project, "Sensor")
        local = self.service.pull_project(meta["id"])
        self.assertEqual(self.service.linked_folder(meta["id"]), local)
        self.assertIsNone(self.service.linked_folder("missing"))
        # The app renamed the local copy first, folder and main .ino, as it does for any sketch.
        moved = local.with_name("Gauge")
        local.rename(moved)
        (moved / "Sensor.ino").rename(moved / "Gauge.ino")
        renamed = self.service.rename_sketch(meta["id"], "Gauge", meta["revision"], root=moved)
        self.assertEqual(renamed["name"], "Gauge")
        link = cloud.read_project_link(moved)
        self.assertEqual((link["revision"], link["source_revision"], link["name"]),
                         (renamed["revision"], renamed["revision"], "Gauge"))
        self.assertEqual(sorted(link["files"]), ["Gauge.ino", "Header.h"])
        record, _etag = self.service._record(meta["id"])
        files = record["versions"]["r" + str(renamed["revision"])]["files"]
        self.assertEqual(sorted(entry["name"] for entry in files.values()), ["Gauge.ino", "Header.h"])
        self.assertEqual(self.service.pull_project(meta["id"]), moved)
        self.assertEqual(sorted(path.name for path in moved.iterdir() if not path.name.startswith(".")),
                         ["Gauge.ino", "Header.h"])

    def test_rename_rejects_existing_name_and_guarded_changes_reject_races(self):
        self.login()
        first = self.service.upload_project(self.local, "Sensor")
        second = self.service.upload_project(self.local, "Other")
        with self.assertRaisesRegex(cloud.CloudError, "already exists"):
            self.service.rename_sketch(second["id"], " sensor ", 1)
        for operation in (
                lambda: self.service.rename_sketch(first["id"], "Renamed", 1),
                lambda: self.service.delete_sketch(first["id"], 1),
                lambda: self.service.upload_project(self.local, "Sensor", replace_id=first["id"], expected_revision=1)):
            self.http.force_conflict = True
            with self.assertRaises(cloud.CloudConflict):
                operation()
            self.http.force_conflict = False
        for request in self.http.calls:
            url = urllib.parse.urlsplit(request.full_url)
            self.assertFalse("/versions/" in url.path and "shallow" in urllib.parse.parse_qs(url.query), url.path)
        self.assertEqual({row["name"] for row in self.service.list_sketches()}, {"Sensor", "Other"})

    def test_invalid_or_long_names_are_rejected_without_writes(self):
        self.login()
        for name in (" ", "x" * 101, "bad\nname", "😀" * 51):
            with self.subTest(name=name), self.assertRaises(cloud.CloudError):
                self.service.upload_project(self.local, name)
        self.assertFalse(self.http.data)

    def test_numbered_copy_keeps_names_within_firebase_utf16_limit(self):
        self.login()
        name = "😀" * 50
        self.service.upload_project(self.local, name)
        result = self.service.upload_project(self.local, name, duplicate=True)
        self.assertEqual(result["name"], "😀" * 48 + " (1)")
        self.assertEqual(len(result["name"].encode("utf-16-le")) // 2, 100)

    def test_save_login_and_remember_session_are_distinct(self):
        self.login(save_login=True)
        self.assertEqual(self.service.saved_login()["password"], " literal password ")
        self.assertFalse(any(key.startswith("session:") for key in self.store.values))
        self.login(remember_me=True)
        self.assertFalse(any(key.startswith("login:") for key in self.store.values))
        session = next(iter(self.store.values.values()))
        self.assertIn("refresh_token", session)
        self.assertNotIn("password", session)
        child = self.make_service()
        self.http.calls.clear()
        self.assertTrue(child.restore_session())
        self.assertEqual(child.account_info["uid"], "fixture-user")
        self.assertIn("grant_type=refresh_token", self.http.calls[0].data.decode())
        child.sign_out(forget_saved=True)
        self.assertFalse(self.store.values)

    def test_password_reset_mail_never_reveals_whether_an_account_exists(self):
        self.service.send_password_reset(" user@example.com ")
        request = self.http.calls[-1]
        self.assertTrue(urllib.parse.urlsplit(request.full_url).path.endswith("accounts:sendOobCode"))
        self.assertEqual(json.loads(request.data), {"requestType": "PASSWORD_RESET", "email": "user@example.com"})
        self.service._transport = lambda request, **_: self.http.fail(request, 400, "EMAIL_NOT_FOUND")
        self.service.send_password_reset("nobody@example.com")
        self.service._transport = lambda request, **_: self.http.fail(request, 400, "TOO_MANY_ATTEMPTS_TRY_LATER")
        with self.assertRaisesRegex(cloud.CloudError, "Try again later"):
            self.service.send_password_reset("user@example.com")
        with self.assertRaisesRegex(cloud.CloudError, "Enter your email"):
            self.service.send_password_reset("  ")

    def test_password_change_rechecks_the_old_one_and_keeps_session_and_saved_login(self):
        self.login(save_login=True, remember_me=True)
        with self.assertRaisesRegex(cloud.CloudError, "six characters"):
            self.service.change_password(" literal password ", "short")
        transport = self.service._transport
        self.service._transport = lambda request, **_: self.http.fail(request)
        with self.assertRaisesRegex(cloud.CloudError, "incorrect"):
            self.service.change_password("wrong password", "new secret")
        self.assertTrue(self.service.is_authenticated, "A wrong current password keeps the session")
        self.assertEqual(self.service.saved_login()["password"], " literal password ")
        self.service._transport = transport
        before = len(self.http.calls)
        self.service.change_password(" literal password ", "new secret")
        check, update = self.http.calls[before:]
        self.assertEqual(json.loads(check.data)["password"], " literal password ")
        self.assertTrue(urllib.parse.urlsplit(update.full_url).path.endswith("accounts:update"))
        self.assertEqual(json.loads(update.data),
                         {"idToken": "fixture-id-token", "password": "new secret", "returnSecureToken": True})
        self.assertTrue(self.service.is_authenticated)
        self.assertEqual(self.service.saved_login()["password"], "new secret")
        session = next(value for key, value in self.store.values.items() if key.startswith("session:"))
        self.assertNotIn("password", session)
        self.assertEqual(session["refresh_token"], "fixture-refresh-token")

    def test_account_password_check_leaves_the_session_alone(self):
        # Secret Keys accepts the account's own password when its own is forgotten.
        self.assertFalse(self.service.verify_account_password("anything"), "Signed out: nothing to check")
        self.login()
        self.service._id_token = "current-session-token"
        before = len(self.http.calls)
        self.assertTrue(self.service.verify_account_password(" literal password "))
        check = self.http.calls[before]
        self.assertTrue(urllib.parse.urlsplit(check.full_url).path.endswith("accounts:signInWithPassword"))
        self.assertEqual(json.loads(check.data)["email"], "user@example.com")
        self.assertEqual(self.service._id_token, "current-session-token", "A check is not a new sign-in")
        transport = self.service._transport
        self.service._transport = lambda request, **_: self.http.fail(request)
        self.assertFalse(self.service.verify_account_password("wrong password"))
        self.service._transport = lambda request, **_: self.http.fail(request, 400, "TOO_MANY_ATTEMPTS_TRY_LATER")
        with self.assertRaisesRegex(cloud.CloudError, "Try again later"):
            self.service.verify_account_password("any password")
        self.service._transport = transport
        self.http.uid = "someone-else"
        self.assertFalse(self.service.verify_account_password(" literal password "), "Another account's password")
        self.assertTrue(self.service.is_authenticated)

    def test_cloud_auth_and_probe_work_independently_of_offline_mode(self):
        original = self.service._transport
        def offline_aware_transport(request, **kwargs):
            host = urllib.parse.urlsplit(request.full_url).hostname
            offline._audit("socket.getaddrinfo", (host, 443, 0, 0, 0))
            offline._audit("socket.connect", (None, ("8.8.8.8", 443)))
            return original(request, **kwargs)
        self.service._transport = offline_aware_transport
        for enabled in (False, True):
            with self.subTest(offline_mode=enabled), patch.dict(os.environ, {"MCU_FLASHER_OFFLINE_RUNTIME": "1" if enabled else ""}):
                self.assertTrue(self.service.check_connection())
                self.login()
                self.assertTrue(self.service.is_authenticated)
                self.assertFalse(offline.network_access_disabled())
                offline._audit("socket.getaddrinfo", ("example.invalid", 443, 0, 0, 0))
                offline._audit("socket.connect", (None, ("8.8.8.8", 443)))
        self.assertGreaterEqual(len(self.http.calls), 4)

    def test_connection_probe_uses_firebase_head_without_credentials_or_database_content(self):
        self.assertTrue(self.service.check_connection())
        request = self.http.calls[0]
        self.assertEqual(request.get_method(), "HEAD")
        self.assertEqual(urllib.parse.urlsplit(request.full_url).hostname, urllib.parse.urlsplit(CONFIG["firebase_database_url"]).hostname)
        self.assertIsNone(request.data)
        self.assertEqual(urllib.parse.urlsplit(request.full_url).query, "shallow=true")

    def test_provider_configuration_ignores_vault_and_environment_overrides(self):
        names = {"FIREBASE_API_KEY": "environment-key", "FIREBASE_DATABASE_URL": "https://evil.invalid", "FIREBASE_PROJECT_ID": "other"}
        self.store.set("provider_configuration", names)
        with patch.dict(os.environ, names, clear=False):
            self.assertEqual(self.service._config(), CONFIG)
            copy = cloud.firebase_configuration()
            copy["firebase_api_key"] = "modified"
            self.assertEqual(self.service._config(), CONFIG)


    def test_removed_runtime_provider_override_cannot_redirect_probe(self):
        self.service._config_provider = lambda: {}
        self.assertTrue(self.service.check_connection())
        self.assertEqual(urllib.parse.urlsplit(self.http.calls[-1].full_url).hostname,
                         urllib.parse.urlsplit(CONFIG["firebase_database_url"]).hostname)


    def test_locked_credential_vault_does_not_change_builtin_provider(self):
        with patch.object(self.store, "get", side_effect=SecureStorageError("Desktop keyring is locked")):
            self.assertTrue(self.service.configured)
            self.assertEqual(self.service.configuration_error, "")
            self.assertTrue(self.service.check_connection())


    def test_probe_rejects_server_errors_and_redirects_but_accepts_auth_required(self):
        for code in (301, 302, 400, 401, 403, 404, 405, 429, 500, 503):
            with self.subTest(status=code):
                body = io.BytesIO(b"unread provider response")
                error = urllib.error.HTTPError("https://fixture.firebaseio.com", code, "fixture", {}, body)
                with patch.object(self.service, "_transport", side_effect=error):
                    self.assertEqual(self.service.check_connection(), code in (401, 403, 405))
                self.assertTrue(body.closed)

    def test_saved_credentials_fail_closed(self):
        self.store.status = False, "Fixture keyring is locked"
        with self.assertRaisesRegex(cloud.CloudError, "locked"):
            self.login(save_login=True)
        self.assertFalse(self.http.calls)

    def test_keyring_that_cannot_save_keeps_this_session_only(self):
        # A locked or stuck desktop keyring must not stop a correct sign-in:
        # nothing is stored, the session is not remembered, and it is said.
        self.store.set = Mock(side_effect=SecureStorageError("The desktop keyring did not respond."))
        for options in ({"remember_me": True}, {"save_login": True}, {"save_login": True, "remember_me": True}):
            with self.subTest(**options):
                result = self.login(**options)
                self.assertEqual(result["storage_warning"], cloud.KEYRING_SAVE_WARNING)
                self.assertTrue(self.service.is_authenticated)
                self.assertFalse(self.service.account_info["remember_me"])
                self.assertFalse(self.store.values)
        result = self.service.create_account("new@example.invalid", "fixture password", remember_me=True)
        self.assertEqual(result["storage_warning"], cloud.KEYRING_SAVE_WARNING)
        self.assertTrue(self.service.is_authenticated)
        self.assertFalse(self.store.values)

    def test_locked_vault_cannot_reuse_a_prior_saved_session(self):
        scope = self.service._scope()
        self.store.values["session:" + scope] = {
            "uid": "old-user", "email": "old@example.invalid", "refresh_token": "old-refresh",
        }
        self.store.delete = Mock(side_effect=SecureStorageError("Fixture keyring is locked"))
        with self.assertRaisesRegex(cloud.CloudError, "locked"):
            self.login()
        with self.assertRaisesRegex(cloud.CloudError, "locked"):
            self.service.create_account("new@example.invalid", "fixture password")
        self.assertFalse(self.http.calls)
        self.assertFalse(self.service.is_authenticated)

    def test_missing_vault_blocks_ephemeral_login_if_this_provider_has_saved_credentials(self):
        self.login(save_login=True)
        marker = next((self.folder / "user-cloud").glob(".credential-store-*"))
        self.assertEqual(marker.read_bytes(), b"")
        marker_content = b"".join(path.read_bytes() for path in (self.folder / "user-cloud").glob(".credential-store-*"))
        self.assertNotIn(b"literal password", marker_content)
        self.assertNotIn(b"fixture-refresh-token", marker_content)
        self.store.status = False, "Fixture keyring is unavailable"
        child = self.make_service()
        self.http.calls.clear()
        with self.assertRaisesRegex(cloud.CloudError, "saved credentials"):
            child.sign_in("other@example.invalid", "other password")
        self.assertFalse(self.http.calls)

    def test_credential_marker_tracks_remaining_saved_vault_entries(self):
        scope = self.service._scope()
        marker = self.folder / "user-cloud" / (".credential-store-" + scope)
        self.login(remember_me=True)
        self.assertTrue(marker.is_file())
        self.service.sign_out()
        self.assertFalse(marker.exists())

        self.login(save_login=True, remember_me=True)
        self.service.sign_out()
        self.assertTrue(marker.is_file())
        self.service.sign_out(forget_saved=True)
        self.assertFalse(marker.exists())

    def test_new_windows_install_forgets_cloud_sign_in_once(self):
        self.login(save_login=True, remember_me=True)
        self.http.calls.clear()
        other = "webrepl:fixture"
        self.store.values[other] = {"password": "device-password"}
        root = self.folder / "new-install"
        # Launchers can prepare the environment before the first account check.
        (root / "env").mkdir(parents=True)
        (root / "env/pyvenv.cfg").touch()
        with patch.object(cloud, "CredentialStore", return_value=self.store) as store:
            self.assertTrue(cloud.prepare_windows_account_credentials(root))
            self.assertFalse(cloud.prepare_windows_account_credentials(root))
        store.assert_called_once_with(platform="win32")
        self.assertEqual(set(self.store.values), {other})
        self.assertFalse(self.http.calls)

    def test_existing_windows_install_preserves_cloud_credentials_through_env_repair(self):
        self.login(save_login=True, remember_me=True)
        root = self.folder / "upgraded-install"
        marker = root / "src/.user-data/windows/data/cloud" / (".credential-store-" + self.service._scope())
        marker.parent.mkdir(parents=True)
        marker.touch()
        with patch.object(cloud, "CredentialStore") as store:
            self.assertFalse(cloud.prepare_windows_account_credentials(root))
            marker.unlink()
            self.assertFalse(cloud.prepare_windows_account_credentials(root))
        store.assert_not_called()

    def test_direct_windows_launch_resets_vault_before_suggesting_saved_login(self):
        self.login(save_login=True, remember_me=True)
        self.http.calls.clear()
        root = self.folder / "direct-launch"
        source = root / "main/core/cloud_sketch_service.py"
        with patch.object(cloud.sys, "platform", "win32"), patch.object(cloud, "__file__", str(source)), \
                patch.object(cloud, "user_cloud_directory", return_value=root / "cloud"), \
                patch.object(cloud, "CredentialStore", return_value=self.store):
            service = cloud.CloudSketchService(transport=self.http)
            self.assertEqual(service.saved_login(), {})
            self.assertFalse(service.restore_session())
        self.assertFalse(self.http.calls)

    def test_windows_vault_failure_leaves_reset_pending(self):
        root = self.folder / "new-install"
        with patch.object(cloud, "CredentialStore", return_value=self.store):
            with patch.object(self.store, "delete", side_effect=SecureStorageError("Fixture vault locked")):
                with self.assertRaisesRegex(SecureStorageError, "locked"):
                    cloud.prepare_windows_account_credentials(root)
            self.assertTrue(cloud.prepare_windows_account_credentials(root))

    def test_error_never_exposes_credential_url_or_arbitrary_remote_message(self):
        original = self.http.__call__
        def malicious(request, **kwargs):
            self.http.fail(request, 500, "password=actual-secret auth=actual-secret")
        self.service._transport = malicious
        with self.assertRaises(cloud.CloudError) as caught:
            self.login()
        self.assertNotIn("actual-secret", str(caught.exception))
        self.assertNotIn("fixture-key", str(caught.exception))
        self.assertNotIn("https://", str(caught.exception))

    def test_token_refresh_and_uid_mismatch(self):
        self.login(remember_me=True)
        self.service._expires_at = 0
        self.assertEqual(self.service.list_sketches(), [])
        self.assertIn("fixture-refreshed-id-token", self.http.calls[-1].full_url)
        self.service._expires_at = 0
        self.http.uid = "other-account"
        with self.assertRaisesRegex(cloud.CloudError, "different account"):
            self.service.list_sketches()
        self.assertFalse(self.service.is_authenticated)

    def test_an_expired_database_token_is_refreshed_once_and_rule_denials_say_so(self):
        self.login(remember_me=True)
        original = self.http.__call__
        database_host = urllib.parse.urlsplit(CONFIG["firebase_database_url"]).hostname
        expired = []

        def database(request, **kwargs):
            if urllib.parse.urlsplit(request.full_url).hostname == database_host and not expired:
                expired.append(request.full_url)
                raise urllib.error.HTTPError(request.full_url, 401, "Fixture", {},
                                             io.BytesIO(b'{"error": "Auth token is expired"}'))
            return original(request, **kwargs)
        self.service._transport = database
        self.assertEqual(self.service.list_sketches(), [])
        self.assertIn("fixture-refreshed-id-token", self.http.calls[-1].full_url)

        def rules(request, **kwargs):
            if urllib.parse.urlsplit(request.full_url).hostname == database_host:
                raise urllib.error.HTTPError(request.full_url, 401, "Fixture", {},
                                             io.BytesIO(b'{"error": "Permission denied"}'))
            return original(request, **kwargs)
        self.service._transport = rules
        with self.assertRaisesRegex(cloud.CloudDenied, "database rules refused"):
            self.service.list_sketches()
        self.assertTrue(self.service.is_authenticated)

    def test_upload_excludes_all_cache_and_hidden_material(self):
        cache = self.local / ".mcu_flasher_build_cache"
        cache.mkdir()
        (cache / "secret.txt").write_text("fixture secret", encoding="utf-8")
        (self.local / ".private.txt").write_text("fixture hidden", encoding="utf-8")
        (self.local / "asset.png").write_bytes(b"image")
        meta = self.upload()
        self.assertEqual(meta["file_count"], 2)
        record = self.http.data["users"]["fixture-user"]["cloud_sketches"][meta["id"]]
        self.assertEqual({entry["name"] for entry in record["versions"]["r1"]["files"].values()}, {"Sketch.ino", "Header.h"})
        link = cloud.read_project_link(self.local)
        self.assertEqual(link["revision"], 1)
        self.assertEqual(link["name"], meta["name"])
        self.assertNotIn("token", json.dumps(link))
        self.assertEqual(self.service.list_sketches()[0]["id"], meta["id"])

    def test_push_conditional_guard_and_history_revert(self):
        meta = self.upload()
        (self.local / "Sketch.ino").write_bytes(b"// revision two\n")
        meta = self.service.push_project(self.local, meta["id"], 1)
        self.assertEqual(meta["revision"], 2)
        self.assertEqual([row["revision"] for row in self.service.list_revisions(meta["id"])], [2, 1])
        folder = self.service.pull_project(meta["id"], self.folder / "revert-copy", revision=1)
        self.assertEqual((folder / "Sketch.ino").read_bytes(), b"void setup() {}\nvoid loop() {}\n")
        self.assertEqual(cloud.read_project_link(folder)["revision"], 2)
        self.assertEqual(cloud.read_project_link(folder)["source_revision"], 1)
        self.assertEqual(self.service.push_project(folder, meta["id"], 2)["revision"], 3)
        self.assertNotEqual(folder, self.local)
        self.assertEqual(self.service.working_directory(meta["id"]),
                         self.folder / "_MCUFlasherByNaph_src" / "Cloud" / "MCU" / meta["name"])

    def test_edit_time_follows_changed_sources_only(self):
        saved = 1_700_000_000
        os.utime(self.local / "Sketch.ino", (saved, saved))
        os.utime(self.local / "Header.h", (saved - 60, saved - 60))
        meta = self.upload()
        self.assertEqual(meta["edited_at"], saved * 1000)
        same = self.service.push_project(self.local, meta["id"], 1)
        self.assertEqual((same["revision"], same["edited_at"]), (1, saved * 1000), "Unchanged sources add no version")
        (self.local / "Sketch.ino").write_bytes(b"// edited\n")
        os.utime(self.local / "Sketch.ino", (saved + 30, saved + 30))
        pushed = self.service.push_project(self.local, meta["id"], 1)
        self.assertEqual((pushed["revision"], pushed["edited_at"]), (2, (saved + 30) * 1000))
        self.assertEqual(self.service.rename_sketch(meta["id"], "Renamed", 2)["edited_at"], (saved + 30) * 1000)
        self.assertEqual(cloud.read_project_link(self.local)["sha256"]["Sketch.ino"],
                         hashlib.sha256(b"// edited\n").hexdigest())

    def test_rules_published_before_edit_times_still_save_sketches(self):
        self.http.reject_edit_times = True
        meta = self.upload()
        self.assertNotIn("edited_at", meta)
        (self.local / "Sketch.ino").write_bytes(b"// edited\n")
        self.assertEqual(self.service.push_project(self.local, meta["id"], 1)["revision"], 2)
        self.assertNotIn("edited_at", self.service.list_sketches(languages=False)[0])

    def test_auto_save_pushes_saved_edits_when_idle_and_pauses_on_conflict(self):
        from main.core import cloud_autosave
        meta = self.upload()
        self.service.push_project(self.local, meta["id"], 1)  # Store hashes in the local link.
        events = []
        backend = SimpleNamespace(sketch_dir_path=self.local, is_busy=False, active_operation=None,
                                  _current_op_phase=None, cloud_sketch_service=self.service,
                                  emit=lambda kind, payload: events.append((kind, saver.pushing_path)))
        stopped = threading.Event()
        stopped.set()  # No background polls: the test drives each one.
        with patch.object(cloud_autosave, "_cpu_ready", return_value=True), \
                patch("main.core.config.get_cloud_autosave", return_value=True), \
                patch("main.core.config.get_cloud_autosave_seconds", return_value=15):
            saver = cloud_autosave.CloudAutoSave(backend, stopped)
            self.assertEqual(saver.tick(now=1000.0), "saved")
            (self.local / "Sketch.ino").write_bytes(b"// autosaved\n")
            backend.is_busy = True
            self.assertEqual(saver.tick(now=1000.0), "busy")
            backend.is_busy = False
            backend.modified_files = {str(self.local / "Sketch.ino"): True}
            self.assertEqual(saver.tick(now=1000.0), "unsaved", "Auto-Save writes the edits before a push")
            backend.modified_files = {str(self.local / "Sketch.ino"): False}
            self.assertEqual(saver.tick(now=1000.0), "pushed")
            self.assertEqual(cloud.read_project_link(self.local)["revision"], 2)
            (self.local / "Sketch.ino").write_bytes(b"// typed again\n")
            self.assertEqual(saver.tick(now=1014.0), "waiting", "At most one push per the chosen seconds")
            with patch.object(self.service, "push_project", side_effect=cloud.CloudError("Fixture offline")), \
                    self.assertRaisesRegex(cloud.CloudError, "Fixture offline"):
                saver.tick(now=1030.0)
            self.assertEqual(saver.pushing_path, "")
            elsewhere = self.service.pull_project(meta["id"], self.folder / "elsewhere")
            (elsewhere / "Sketch.ino").write_bytes(b"// another computer\n")
            self.service.push_project(elsewhere, meta["id"], 2)
            self.assertEqual(saver.tick(now=2000.0), "conflict")
            self.assertEqual(saver.tick(now=3000.0), "paused")
        active = ("project:cloud_autosave", str(self.local))
        idle = ("project:cloud_autosave", "")
        self.assertEqual(events, [active, idle, active, idle, active, ("notification", str(self.local)), idle])
        self.assertEqual(cloud.read_project_link(self.local)["revision"], 2, "A conflict never overwrites")

    def test_cloud_auto_save_is_on_only_with_auto_save(self):
        from main.core import config
        for saving, pushing, expected in ((True, True, True), (False, True, False), (True, False, False)):
            shared = {"autosave_enabled": saving, "cloud_autosave": pushing}
            with patch.object(config, "_load_raw_config", return_value={"shared": shared}):
                self.assertIs(config.get_cloud_autosave(), expected, shared)

    def test_hidden_sketch_id_marks_each_update_and_stays_out_of_the_sketch(self):
        tag_format = re.compile(r"\$\d{6}\\\d{4}!sketch#[A-Za-z0-9]{8}")
        meta = self.upload()
        self.assertNotIn("tag", meta, "The window never receives the ID")
        stored = lambda: self.http.data["users"][self.http.uid]["cloud_sketches"][meta["id"]]["meta"]
        first = stored()["tag"]
        self.assertRegex(first, tag_format)
        self.assertNotIn("tag", self.service.list_sketches()[0])
        for path in self.local.rglob("*"):
            self.assertNotIn(first.encode(), path.read_bytes() if path.is_file() else b"", path)
        self.assertEqual(self.service.local_copy_state(self.local, meta["id"]), (False, False))
        (self.local / "Sketch.ino").write_bytes(b"void setup() {}\nvoid loop() { /* edit */ }\n")
        self.assertEqual(self.service.local_copy_state(self.local, meta["id"]), (True, False))
        pushed = self.service.push_project(self.local, meta["id"], 1)
        self.assertNotIn("tag", pushed)
        second = stored()["tag"]
        self.assertRegex(second, tag_format)
        self.assertNotEqual(first, second, "An update gets a new ID")
        self.assertEqual(self.service.local_copy_state(self.local, meta["id"]), (False, False))
        elsewhere = self.service.pull_project(meta["id"], self.folder / "elsewhere")
        (elsewhere / "Sketch.ino").write_bytes(b"void setup() {}\nvoid loop() { /* other computer */ }\n")
        self.service.push_project(elsewhere, meta["id"], 2)
        self.assertEqual(self.service.local_copy_state(self.local, meta["id"]), (False, True))
        # An old cloud sketch without an ID gets one when it is opened or pulled.
        del stored()["tag"]
        self.assertEqual(self.service.local_copy_state(elsewhere, meta["id"]), (False, True),
                         "Without IDs to compare, the revisions decide")
        self.assertRegex(stored()["tag"], tag_format)
        del stored()["tag"]
        self.service.pull_project(meta["id"], elsewhere)
        self.assertRegex(stored()["tag"], tag_format)
        self.assertEqual(self.service.local_copy_state(elsewhere, meta["id"]), (False, False))

    def test_rules_published_before_sketch_ids_still_save_sketches(self):
        self.http.reject_tags = True
        meta = self.upload()
        self.assertNotIn("tag", self.http.data["users"][self.http.uid]["cloud_sketches"][meta["id"]]["meta"])
        (self.local / "Sketch.ino").write_bytes(b"void setup() {}\nvoid loop() { /* edit */ }\n")
        self.assertEqual(self.service.local_copy_state(self.local, meta["id"]), (True, False))
        self.assertEqual(self.service.push_project(self.local, meta["id"], 1)["revision"], 2)
        self.assertEqual(self.service.local_copy_state(self.local, meta["id"]), (False, False))

    def test_auto_save_restores_the_saved_sign_in_once_the_network_is_back(self):
        from main.core import cloud_autosave
        meta = self.upload()
        self.service.push_project(self.local, meta["id"], 1)
        (self.local / "Sketch.ino").write_bytes(b"// edited offline\n")
        self.service._clear_session()  # The app started before the network came up.
        events = []
        backend = SimpleNamespace(sketch_dir_path=self.local, is_busy=False, active_operation=None,
                                  _current_op_phase=None, cloud_sketch_service=self.service,
                                  emit=lambda kind, payload: events.append((kind, payload)))
        stopped = threading.Event()
        stopped.set()
        attempts = []

        def restore():
            attempts.append(1)
            if len(attempts) == 1:
                raise cloud.CloudError("Fixture offline")
            self.login()
            return True
        with patch.object(cloud_autosave, "_cpu_ready", return_value=True), \
                patch("main.core.config.get_cloud_autosave", return_value=True), \
                patch("main.core.config.get_cloud_autosave_seconds", return_value=15), \
                patch.object(self.service, "restore_session", side_effect=restore):
            saver = cloud_autosave.CloudAutoSave(backend, stopped)
            self.assertEqual(saver.tick(now=100.0), "signed out")
            self.assertEqual(saver.tick(now=130.0), "signed out", "One restore a minute while offline")
            self.assertEqual(len(attempts), 1)
            self.assertEqual(saver.tick(now=161.0), "pushed")
            self.assertEqual(len(attempts), 2)
        self.assertEqual(cloud.read_project_link(self.local)["revision"], 2)
        # A push failure is told once, not on every poll.
        saver._report("Fixture refused.")
        saver._report("Fixture refused.")
        self.assertEqual([kind for kind, _ in events].count("notification"), 1)
        # Nothing saved (or a deliberate sign-out): no more restores.
        self.service._clear_session()
        quiet = cloud_autosave.CloudAutoSave(backend, stopped)
        with patch.object(self.service, "restore_session", return_value=False) as nothing:
            quiet._restore(self.service, 0.0)
            quiet._restore(self.service, 1000.0)
        self.assertEqual(nothing.call_count, 1)

    def test_readable_cloud_folder_reopens_saved_edits_without_a_pull(self):
        self.login()
        meta = self.service.upload_project(self.local, "My Arduino Sketch")
        working = self.service.pull_project(meta["id"])
        self.assertEqual(working, self.folder / "_MCUFlasherByNaph_src" / "Cloud" / "MCU" / "My Arduino Sketch")
        (working / "Sketch.ino").write_bytes(b"// saved unsynced edits\n")
        self.http.calls.clear()
        self.assertEqual(self.service.working_directory(meta["id"], "Renamed on cloud"), working)
        self.assertFalse(self.http.calls)
        self.assertEqual((working / "Sketch.ino").read_bytes(), b"// saved unsynced edits\n")
        self.assertFalse((self.folder / "user-cloud" / "projects").exists())

    def test_generated_source_location_uses_the_configured_download_root(self):
        from main.core import board_catalog
        configured = self.folder / "Configured source location"
        configured.mkdir()
        for name in ("Boards", "Libs"):
            (configured / name).mkdir()
            (configured / name / "keep.txt").write_bytes(b"owned existing content")
        self.login()
        meta = self.service.upload_project(self.local, "Sketch one")
        self.service._source_root_provider = None
        with patch.object(board_catalog, "_get_download_dir", return_value=str(configured)) as download_root:
            working = self.service.pull_project(meta["id"])
        download_root.assert_called_once_with()
        self.assertEqual(working, configured / "Cloud" / "MCU" / "Sketch one")
        self.assertEqual({entry.name for entry in configured.iterdir()}, {"Boards", "Libs", "Cloud"})
        for name in ("Boards", "Libs"):
            self.assertEqual((configured / name / "keep.txt").read_bytes(), b"owned existing content")

    def test_safe_names_case_collisions_and_different_accounts_never_share_sources(self):
        self.login()
        first = self.service.upload_project(self.local, "../CON:<bad>\\Sketch")
        one = self.service.pull_project(first["id"])
        self.assertEqual(one.parent, self.folder / "_MCUFlasherByNaph_src" / "Cloud" / "MCU")
        self.assertNotIn(first["id"], one.name)
        self.assertNotIn("..", one.name)
        two_meta = self.service.upload_project(self.local, first["name"].upper(), duplicate=True)
        two = self.service.pull_project(two_meta["id"])
        self.assertNotEqual(one.name.casefold(), two.name.casefold())
        self.http.uid = "other-account"
        self.login()
        third = self.service.upload_project(self.local, first["name"])
        with self.assertRaisesRegex(cloud.CloudError, "another cloud account"):
            self.service.pull_project(third["id"])
        renamed = self.service.rename_sketch(third["id"], "Other account sketch", third["revision"])
        three = self.service.pull_project(renamed["id"])
        self.assertNotEqual(one, three)
        self.assertNotEqual(two, three)
        self.assertEqual(cloud.read_project_link(one)["uid"], "fixture-user")
        self.assertEqual(cloud.read_project_link(three)["uid"], "other-account")
        (three / "Sketch.ino").write_bytes(b"// another account\n")
        self.assertEqual((one / "Sketch.ino").read_bytes(), b"void setup() {}\nvoid loop() {}\n")

    def test_same_account_different_sketch_needs_reviewed_replacement(self):
        self.login()
        first = self.service.upload_project(self.local, "BLE/Device")
        working = self.service.pull_project(first["id"])
        (self.local / "Sketch.ino").write_bytes(b"// second cloud sketch\n")
        second = self.service.upload_project(self.local, "BLE:Device")
        with self.assertRaises(cloud.CloudLocalConflict) as caught:
            self.service.working_directory(second["id"], second["name"])
        self.assertEqual(Path(caught.exception.root), working)
        self.assertEqual(cloud.read_project_link(working)["sketch_id"], first["id"])
        self.replace_conflict(second, working, caught.exception)
        self.assertEqual(cloud.read_project_link(working)["sketch_id"], second["id"])
        self.assertEqual((working / "Sketch.ino").read_bytes(), b"// second cloud sketch\n")
        self.assertEqual(list(working.parent.iterdir()), [working])

    def test_cloud_link_for_another_provider_is_rejected(self):
        meta = self.upload()
        link_path = self.local / cloud.LINK_NAME
        link = json.loads(link_path.read_text(encoding="utf-8"))
        link["provider"] = "untrusted-provider"
        link_path.write_text(json.dumps(link), encoding="utf-8")
        with self.assertRaises(cloud.CloudError):
            self.service.push_project(self.local, meta["id"], 1)


    def test_existing_legacy_saved_sources_are_copied_and_journals_left_untouched(self):
        self.login()
        meta = self.service.upload_project(self.local, "Legacy sketch")
        legacy = (self.folder / "user-cloud" / "projects" / self.service._scope()[:16]
                  / self.service._account_folder() / meta["id"])
        self.service.pull_project(meta["id"], legacy)
        (legacy / "Sketch.ino").write_bytes(b"// saved legacy edit\n")
        (legacy / "Header.h").unlink()
        (legacy / "New.cpp").write_bytes(b"// newly added source\n")
        journal = legacy / ".mcu_flasher_build_cache" / ".mcu_ai_edits"
        journal.mkdir(parents=True)
        (journal / "edit1.txt").write_bytes(b"protected journal")
        (legacy / "asset.png").write_bytes(b"user asset")
        self.http.calls.clear()
        working = self.service.working_directory(meta["id"], meta["name"])
        self.assertEqual(working, self.folder / "_MCUFlasherByNaph_src" / "Cloud" / "MCU" / "Legacy sketch")
        self.assertEqual((working / "Sketch.ino").read_bytes(), b"// saved legacy edit\n")
        self.assertEqual((working / "New.cpp").read_bytes(), b"// newly added source\n")
        self.assertFalse((working / "Header.h").exists())
        self.assertFalse((working / ".mcu_flasher_build_cache").exists())
        self.assertEqual((journal / "edit1.txt").read_bytes(), b"protected journal")
        self.assertEqual((legacy / "asset.png").read_bytes(), b"user asset")
        self.assertEqual((legacy / "Sketch.ino").read_bytes(), b"// saved legacy edit\n")
        self.assertFalse(self.http.calls)

    def test_relocated_generated_root_preserves_existing_saved_sources(self):
        meta = self.upload()
        first = self.local
        (first / "Sketch.ino").write_bytes(b"// unpushed relocation edit\n")
        self.service._source_root_provider = lambda: self.folder / "Relocated sources"
        moved = self.service.working_directory(meta["id"], meta["name"])
        self.assertEqual(moved, self.folder / "Relocated sources" / "Cloud" / "MCU" / meta["name"])
        self.assertEqual((moved / "Sketch.ino").read_bytes(), b"// unpushed relocation edit\n")
        self.assertEqual((first / "Sketch.ino").read_bytes(), b"// unpushed relocation edit\n")
        reopened = self.make_service()
        reopened._source_root_provider = lambda: self.folder / "Relocated sources"
        reopened.sign_in("user@example.com", "literal password")
        self.assertEqual(reopened.working_directory(meta["id"], meta["name"]), moved)

    def test_location_adoption_reuses_open_linked_folder_before_copying(self):
        meta = self.upload()
        original = self.local
        saved = b"// saved editing copy; open window also owns dirty models\n"
        (original / "Sketch.ino").write_bytes(saved)
        self.service._source_root_provider = lambda: self.folder / "Relocated sources"
        self.http.calls.clear()
        is_open = Mock(side_effect=lambda path: path == original)
        self.assertEqual(self.service.working_directory(meta["id"], meta["name"], is_project_open=is_open), original)
        is_open.assert_called_once_with(original)
        self.assertFalse(self.http.calls)
        self.assertFalse(list((self.folder / "Relocated sources/Cloud").iterdir()))
        moved = self.service.working_directory(meta["id"], meta["name"], is_project_open=lambda path: False)
        self.assertNotEqual(moved, original)
        self.assertEqual((moved / "Sketch.ino").read_bytes(), saved)
        self.assertEqual((original / "Sketch.ino").read_bytes(), saved)

    def test_source_added_during_legacy_copy_is_retained_and_retry_uses_clean_destination(self):
        self.login()
        meta = self.service.upload_project(self.local, "Legacy retry")
        legacy = (self.folder / "user-cloud" / "projects" / self.service._scope()[:16]
                  / self.service._account_folder() / meta["id"])
        self.service.pull_project(meta["id"], legacy)
        sync = cloud.os.fsync
        changed = False
        def add_source_on_copy(descriptor):
            nonlocal changed
            sync(descriptor)
            if not changed:
                changed = True
                (legacy / "Added.cpp").write_bytes(b"// saved while copying\n")
        with patch.object(cloud.os, "fsync", side_effect=add_source_on_copy):
            with self.assertRaisesRegex(cloud.CloudError, "original folder and saved edits were preserved"):
                self.service.working_directory(meta["id"], meta["name"])
        cloud_root = self.folder / "_MCUFlasherByNaph_src" / "Cloud" / "MCU"
        self.assertFalse(any(cloud_root.iterdir()))
        self.assertEqual((legacy / "Added.cpp").read_bytes(), b"// saved while copying\n")
        working = self.service.working_directory(meta["id"], meta["name"])
        self.assertEqual(working.name, "Legacy retry")
        self.assertEqual((working / "Added.cpp").read_bytes(), b"// saved while copying\n")

    def test_external_edit_to_new_copy_is_never_removed_during_failed_copy_cleanup(self):
        self.login()
        meta = self.service.upload_project(self.local, "Copy race")
        legacy = (self.folder / "user-cloud" / "projects" / self.service._scope()[:16]
                  / self.service._account_folder() / meta["id"])
        self.service.pull_project(meta["id"], legacy)
        destination = self.folder / "_MCUFlasherByNaph_src" / "Cloud" / "MCU" / "Copy race"
        sync = cloud.os.fsync
        def change_destination(descriptor):
            sync(descriptor)
            path = destination / "Sketch.ino"
            if path.exists():
                path.write_bytes(b"// external destination edit\n")
        with patch.object(cloud.os, "fsync", side_effect=change_destination):
            with self.assertRaisesRegex(cloud.CloudError, "original folder and saved edits were preserved"):
                self.service.working_directory(meta["id"], meta["name"])
        self.assertEqual((destination / "Sketch.ino").read_bytes(), b"// external destination edit\n")
        self.assertEqual((legacy / "Sketch.ino").read_bytes(), b"void setup() {}\nvoid loop() {}\n")
        self.assertFalse((destination / cloud.LINK_NAME).exists())
        with self.assertRaises(cloud.CloudLocalConflict):
            self.service.working_directory(meta["id"], meta["name"])
        self.assertEqual((destination / "Sketch.ino").read_bytes(), b"// external destination edit\n")

    def test_unknown_folder_and_empty_reservation_never_overwrite_user_material(self):
        self.login()
        meta = self.service.upload_project(self.local, "Occupied sketch")
        occupied = self.folder / "_MCUFlasherByNaph_src" / "Cloud" / "MCU" / meta["name"]
        occupied.mkdir(parents=True)
        (occupied / "Sketch.ino").write_bytes(b"unrelated user project")
        with self.assertRaises(cloud.CloudLocalConflict) as caught:
            self.service.working_directory(meta["id"], meta["name"])
        conflict = caught.exception
        self.assertEqual(Path(conflict.root), occupied)
        self.assertEqual((occupied / "Sketch.ino").read_bytes(), b"unrelated user project")
        working = self.service.pull_project(meta["id"], occupied, replace_existing=True,
            expected_local_state=conflict.local_state, expected_revision=conflict.revision)
        self.assertEqual(working, occupied)
        self.assertEqual(self.service.working_directory(meta["id"], meta["name"]), working)
        self.service.pull_project(meta["id"])
        self.assertEqual((occupied / "Sketch.ino").read_bytes(), b"void setup() {}\nvoid loop() {}\n")
        backups = list((self.folder / "user-cloud" / "recovery").rglob("Sketch.ino"))
        self.assertTrue(any(path.read_bytes() == b"unrelated user project" for path in backups))
        self.assertEqual([path.name for path in occupied.parent.iterdir()], [occupied.name])

    def local_conflict(self, name="Collision"):
        self.login()
        meta = self.service.upload_project(self.local, name)
        occupied = self.folder / "_MCUFlasherByNaph_src" / "Cloud" / "MCU" / name
        occupied.mkdir(parents=True)
        (occupied / "Sketch.ino").write_bytes(b"// saved local source\n")
        with self.assertRaises(cloud.CloudLocalConflict) as caught:
            self.service.working_directory(meta["id"], name)
        return meta, occupied, caught.exception

    def replace_conflict(self, meta, occupied, conflict):
        return self.service.pull_project(meta["id"], occupied, replace_existing=True,
            expected_local_state=conflict.local_state, expected_revision=conflict.revision)

    def test_replacement_rejects_changed_local_bytes_and_new_sources(self):
        meta, occupied, conflict = self.local_conflict()
        (occupied / "Sketch.ino").write_bytes(b"// externally changed\n")
        with self.assertRaisesRegex(cloud.CloudConflict, "after the replacement prompt"):
            self.replace_conflict(meta, occupied, conflict)
        self.assertEqual((occupied / "Sketch.ino").read_bytes(), b"// externally changed\n")
        with self.assertRaises(cloud.CloudLocalConflict) as caught:
            self.service.working_directory(meta["id"], meta["name"])
        (occupied / "Added.cpp").write_bytes(b"// newly saved\n")
        with self.assertRaises(cloud.CloudConflict):
            self.replace_conflict(meta, occupied, caught.exception)
        self.assertFalse((occupied / cloud.LINK_NAME).exists())

    def test_replacement_rejects_changed_remote_revision(self):
        meta, occupied, conflict = self.local_conflict()
        record = self.http.data["users"][self.http.uid]["cloud_sketches"][meta["id"]]
        self.service._append_revision(record, record["versions"]["r1"]["files"])
        with self.assertRaisesRegex(cloud.CloudConflict, "cloud sketch changed"):
            self.replace_conflict(meta, occupied, conflict)
        self.assertEqual((occupied / "Sketch.ino").read_bytes(), b"// saved local source\n")

    def test_replacement_rechecks_cloud_revision_after_staging(self):
        meta, occupied, conflict = self.local_conflict()
        record = self.http.data["users"][self.http.uid]["cloud_sketches"][meta["id"]]
        real_fsync = cloud.os.fsync
        changed = False
        def advance_revision(descriptor):
            nonlocal changed
            if not changed and any(occupied.glob(".mcu-cloud-*.tmp")):
                changed = True
                self.service._append_revision(record, record["versions"]["r1"]["files"])
            return real_fsync(descriptor)
        with patch.object(cloud.os, "fsync", side_effect=advance_revision):
            with self.assertRaisesRegex(cloud.CloudConflict, "cloud sketch changed"):
                self.replace_conflict(meta, occupied, conflict)
        self.assertTrue(changed)
        self.assertEqual((occupied / "Sketch.ino").read_bytes(), b"// saved local source\n")
        self.assertFalse((occupied / cloud.LINK_NAME).exists())
        self.assertFalse(list(occupied.glob(".mcu-cloud-*.tmp")))

    def test_failed_pull_retains_external_edit_to_published_source(self):
        meta, occupied, conflict = self.local_conflict()
        record = self.http.data["users"][self.http.uid]["cloud_sketches"][meta["id"]]
        files = record["versions"]["r1"]["files"]
        record["versions"]["r1"]["files"] = dict(sorted(files.items(), key=lambda pair: pair[1]["name"] != "Sketch.ino"))
        real_replace = cloud.os.replace
        external = b"// concurrent external edit after publication\n"
        def fail_second_source(src, dst):
            if Path(dst) == cloud._io_path(occupied / "Header.h"):
                (occupied / "Sketch.ino").write_bytes(external)
                raise OSError("fixture storage failure")
            return real_replace(src, dst)
        with patch.object(cloud.os, "replace", side_effect=fail_second_source):
            with self.assertRaises(cloud.CloudRecoveryError) as caught:
                self.replace_conflict(meta, occupied, conflict)
        self.assertEqual((occupied / "Sketch.ino").read_bytes(), external)
        self.assertEqual((caught.exception.recovery_dir / "Sketch.ino").read_bytes(), b"// saved local source\n")
        self.assertFalse((occupied / cloud.LINK_NAME).exists())

    def test_pull_rechecks_each_source_before_publication(self):
        meta = self.upload()
        folder = self.service.pull_project(meta["id"], self.folder / "concurrent-copy")
        real_replace = cloud.os.replace
        original = (folder / "Sketch.ino").read_bytes()
        external = b"// header changed after first source was installed\n"
        def edit_next_source(src, dst):
            result = real_replace(src, dst)
            if Path(dst) == cloud._io_path(folder / "Sketch.ino"):
                (folder / "Header.h").write_bytes(external)
            return result
        with patch.object(cloud.os, "replace", side_effect=edit_next_source):
            with self.assertRaises(cloud.CloudError):
                self.service.pull_project(meta["id"], folder)
        self.assertEqual((folder / "Header.h").read_bytes(), external)
        self.assertEqual((folder / "Sketch.ino").read_bytes(), original)

    def test_partial_staging_write_is_removed_and_retry_succeeds(self):
        meta, occupied, conflict = self.local_conflict()
        real_fsync = cloud.os.fsync
        def deny_staging_flush(descriptor):
            if any(occupied.glob(".mcu-cloud-*.tmp")):
                raise OSError("fixture staging failure")
            return real_fsync(descriptor)
        with patch.object(cloud.os, "fsync", side_effect=deny_staging_flush):
            with self.assertRaises(cloud.CloudError):
                self.replace_conflict(meta, occupied, conflict)
        self.assertFalse(list(occupied.glob(".mcu-cloud-*.tmp")))
        self.assertEqual((occupied / "Sketch.ino").read_bytes(), b"// saved local source\n")
        self.replace_conflict(meta, occupied, conflict)
        self.assertEqual((occupied / "Sketch.ino").read_bytes(), b"void setup() {}\nvoid loop() {}\n")

    def test_replacement_rechecks_link_after_prompt_and_root_after_staging(self):
        meta = self.upload()
        state, _ = cloud._local_pull_state(self.local)
        link = self.local / cloud.LINK_NAME
        original_link = link.read_bytes()
        value = json.loads(original_link)
        value["name"] = "Changed locally"
        link.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaises(cloud.CloudConflict):
            self.service.pull_project(meta["id"], self.local, replace_existing=True,
                expected_local_state=state, expected_revision=1)
        link.write_bytes(original_link)
        saved = self.local.with_name("moved-original")
        external = b"// external replacement folder\n"
        def replace_root():
            self.local.rename(saved)
            self.local.mkdir()
            (self.local / "Sketch.ino").write_bytes(external)
        with self.assertRaisesRegex(cloud.CloudError, "working folder changed"):
            self.service.pull_project(meta["id"], self.local, replace_existing=True,
                expected_local_state=state, expected_revision=1, publication_guard=replace_root)
        self.assertEqual((self.local / "Sketch.ino").read_bytes(), external)
        self.assertEqual((saved / "Sketch.ino").read_bytes(), b"void setup() {}\nvoid loop() {}\n")

    def test_failed_link_publication_retains_external_link(self):
        meta = self.upload()
        original = (self.local / "Sketch.ino").read_bytes()
        old_link = json.loads((self.local / cloud.LINK_NAME).read_bytes())
        old_link["name"] = "external link edit"
        def edit_link_and_fail(*args, **kwargs):
            (self.local / cloud.LINK_NAME).write_text(json.dumps(old_link), encoding="utf-8")
            raise OSError("fixture link write failure")
        with patch.object(self.service, "_link", side_effect=edit_link_and_fail):
            with self.assertRaises(cloud.CloudRecoveryError):
                self.service.pull_project(meta["id"], self.local)
        self.assertEqual(json.loads((self.local / cloud.LINK_NAME).read_bytes()), old_link)
        self.assertEqual((self.local / "Sketch.ino").read_bytes(), original)

    def test_replacement_rejects_deleted_destination_without_recreating_it(self):
        meta, occupied, conflict = self.local_conflict()
        shutil.rmtree(occupied)
        with self.assertRaises(cloud.CloudConflict):
            self.replace_conflict(meta, occupied, conflict)
        self.assertFalse(occupied.exists())

    @unittest.skipUnless(sys.platform == "win32", "Native Windows junction check")
    def test_replacement_refuses_a_redirected_project_folder(self):
        from main.platforms import windows
        meta, occupied, conflict = self.local_conflict()
        original = occupied.with_name("preserved-original")
        occupied.rename(original)
        self.assertTrue(windows._create_compiler_junction(occupied, original.resolve()))
        self.addCleanup(os.rmdir, occupied)
        with self.assertRaisesRegex(cloud.CloudError, "symbolic links"):
            self.replace_conflict(meta, occupied, conflict)
        self.assertEqual((original / "Sketch.ino").read_bytes(), b"// saved local source\n")

    def test_replacement_removes_old_root_sources_and_preserves_assets_and_journals(self):
        meta, occupied, conflict = self.local_conflict()
        (occupied / "Old.cpp").write_bytes(b"// obsolete source\n")
        (occupied / "asset.dat").write_bytes(b"keep asset")
        journal = occupied / ".mcu_flasher_build_cache" / ".mcu_ai_edits" / "edit1.txt"
        journal.parent.mkdir(parents=True)
        journal.write_bytes(b"keep journal")
        with self.assertRaises(cloud.CloudLocalConflict) as caught:
            self.service.working_directory(meta["id"], meta["name"])
        self.replace_conflict(meta, occupied, caught.exception)
        self.assertFalse((occupied / "Old.cpp").exists())
        self.assertEqual((occupied / "asset.dat").read_bytes(), b"keep asset")
        self.assertEqual(journal.read_bytes(), b"keep journal")
        backups = list((self.folder / "user-cloud" / "recovery").rglob("Old.cpp"))
        self.assertEqual(backups[0].read_bytes(), b"// obsolete source\n")

    def test_replacement_refuses_a_different_account_even_with_confirmation(self):
        meta = self.upload()
        state, _ = cloud._local_pull_state(self.local)
        self.http.uid = "other-account"
        self.login()
        other = self.service.upload_project(self.local, "Other sketch")
        with self.assertRaisesRegex(cloud.CloudError, "another cloud sketch or account"):
            self.service.pull_project(other["id"], self.local, replace_existing=True,
                expected_local_state=state, expected_revision=other["revision"])
        self.assertEqual(cloud.read_project_link(self.local)["sketch_id"], meta["id"])

    def test_case_only_source_rename_keeps_cloud_source(self):
        meta, occupied, conflict = self.local_conflict()
        (occupied / "Sketch.ino").rename(occupied / "sketch.ino")
        with self.assertRaises(cloud.CloudLocalConflict) as caught:
            self.service.working_directory(meta["id"], meta["name"])
        self.replace_conflict(meta, occupied, caught.exception)
        self.assertEqual((occupied / "Sketch.ino").read_bytes(), b"void setup() {}\nvoid loop() {}\n")
        self.assertEqual(len(list(occupied.glob("*.ino"))), 1)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Native case-sensitive source rollback")
    def test_case_only_source_rename_rollback_restores_original_spelling(self):
        meta, occupied, conflict = self.local_conflict()
        (occupied / "Sketch.ino").rename(occupied / "sketch.ino")
        with self.assertRaises(cloud.CloudLocalConflict) as caught:
            self.service.working_directory(meta["id"], meta["name"])
        with patch.object(self.service, "_link", side_effect=OSError("fixture link failure")):
            with self.assertRaisesRegex(cloud.CloudError, "Previous linked files were restored"):
                self.replace_conflict(meta, occupied, caught.exception)
        self.assertFalse((occupied / "Sketch.ino").exists())
        self.assertEqual((occupied / "sketch.ino").read_bytes(), b"// saved local source\n")
        self.assertFalse((occupied / "Header.h").exists())
        self.assertFalse((occupied / cloud.LINK_NAME).exists())

    def test_failed_replacement_restores_unlinked_sources(self):
        meta, occupied, conflict = self.local_conflict()
        real_replace = cloud.os.replace
        def fail_header(src, dst):
            if Path(dst) == cloud._io_path(occupied / "Header.h"):
                raise OSError("fixture storage failure")
            return real_replace(src, dst)
        with patch.object(cloud.os, "replace", side_effect=fail_header):
            with self.assertRaisesRegex(cloud.CloudError, "Previous linked files were restored"):
                self.replace_conflict(meta, occupied, conflict)
        self.assertEqual((occupied / "Sketch.ino").read_bytes(), b"// saved local source\n")
        self.assertFalse((occupied / cloud.LINK_NAME).exists())

    def test_stale_base_or_racing_etag_never_overwrites(self):
        meta = self.upload()
        folder = self.service.pull_project(meta["id"], self.folder / "stale-copy")
        (self.local / "Sketch.ino").write_bytes(b"// revision two\n")
        self.service.push_project(self.local, meta["id"], 1)
        before = copy.deepcopy(self.http.data)
        with self.assertRaises(cloud.CloudConflict):
            self.service.push_project(folder, meta["id"], 1)
        self.assertEqual(self.http.data, before)
        self.http.force_conflict = True
        (self.local / "Sketch.ino").write_bytes(b"// revision three\n")
        with self.assertRaises(cloud.CloudConflict):
            self.service.push_project(self.local, meta["id"], 2)
        self.assertEqual(self.http.data, before)
        self.assertEqual(cloud.read_project_link(self.local)["revision"], 2)

    def test_pull_preserves_unknown_files_and_protected_journals(self):
        meta = self.upload()
        folder = self.service.pull_project(meta["id"], self.folder / "protected-copy")
        cache = folder / ".mcu_flasher_build_cache" / ".mcu_ai_edits"
        cache.mkdir(parents=True)
        (cache / "edit1.txt").write_bytes(b"protected")
        (folder / "untracked.txt").write_bytes(b"keep")
        (self.local / "Header.h").unlink()
        self.service.push_project(self.local, meta["id"], 1)
        self.service.pull_project(meta["id"], folder)
        self.assertFalse((folder / "Header.h").exists())
        self.assertEqual((folder / "untracked.txt").read_bytes(), b"keep")
        self.assertEqual((cache / "edit1.txt").read_bytes(), b"protected")
        backups = list((self.folder / "user-cloud" / "recovery").rglob("Header.h"))
        self.assertTrue(backups)

    def test_pull_refuses_untracked_overwrite_and_bad_digest_or_traversal(self):
        meta = self.upload()
        destination = self.folder / "occupied"
        destination.mkdir()
        (destination / "Sketch.ino").write_bytes(b"untouched")
        with self.assertRaisesRegex(cloud.CloudError, "unlinked"):
            self.service.pull_project(meta["id"], destination)
        self.assertEqual((destination / "Sketch.ino").read_bytes(), b"untouched")
        files = self.http.data["users"]["fixture-user"]["cloud_sketches"][meta["id"]]["versions"]["r1"]["files"]
        entry = next(iter(files.values()))
        original = entry.copy()
        entry["sha256"] = "0" * 64
        with self.assertRaisesRegex(cloud.CloudError, "verification failed"):
            self.service.pull_project(meta["id"])
        entry.update(original)
        entry["name"] = "../escape.ino"
        with self.assertRaises(cloud.CloudError):
            self.service.pull_project(meta["id"])
        self.assertFalse((self.folder / "escape.ino").exists())

    def test_source_guard_covers_new_and_removed_files_and_blocks_pending_ai(self):
        meta = self.upload()
        folder = self.service.pull_project(meta["id"], self.folder / "guarded-copy")
        (self.local / "Header.h").unlink()
        (self.local / "New.h").write_bytes(b"#pragma once\n")
        self.service.push_project(self.local, meta["id"], 1)
        seen = []
        @contextlib.contextmanager
        def guard(paths):
            seen.extend(path.name for path in paths)
            raise ValueError("Fixture pending AI review")
            yield
        with self.assertRaisesRegex(cloud.CloudError, "pending AI"):
            self.service.pull_project(meta["id"], folder, source_guard=guard)
        self.assertEqual(set(seen), {"Sketch.ino", "Header.h", "New.h"})
        self.assertTrue((folder / "Header.h").exists())
        self.assertFalse((folder / "New.h").exists())

    def test_partial_pull_storage_failure_restores_sources(self):
        meta = self.upload()
        folder = self.service.pull_project(meta["id"], self.folder / "rollback-copy")
        (self.local / "Sketch.ino").write_bytes(b"new source")
        (self.local / "Header.h").write_bytes(b"new header")
        self.service.push_project(self.local, meta["id"], 1)
        old = {name: (folder / name).read_bytes() for name in ("Sketch.ino", "Header.h")}
        replace = cloud.os.replace
        calls = 0
        def failing_replace(src, dst):
            nonlocal calls
            if Path(dst).parent == cloud._io_path(folder) and Path(dst).suffix == ".h":
                calls += 1
                if calls == 1:
                    raise OSError("Fixture storage failure")
            return replace(src, dst)
        with patch.object(cloud.os, "replace", side_effect=failing_replace):
            with self.assertRaisesRegex(cloud.CloudError, "Previous linked files were restored"):
                self.service.pull_project(meta["id"], folder)
        self.assertEqual({name: (folder / name).read_bytes() for name in old}, old)
        self.assertEqual(cloud.read_project_link(folder)["revision"], 1)

    def test_account_deletion_reauthenticates_before_database_then_identity(self):
        meta = self.upload()
        self.http.calls.clear()
        self.service.delete_account(" current literal password ")
        self.assertEqual(json.loads(self.http.calls[0].data)["password"], " current literal password ")
        # Its shared IDs stop first, then the sketches and the Secret Keys vault go, before the identity itself.
        self.assertEqual([(call.get_method(), call.full_url.split("?")[0].rsplit("/", 1)[1]) for call in self.http.calls[1:4]],
                         [("GET", "shared_ids.json"), ("DELETE", "cloud_sketches.json"), ("DELETE", "secret_vault.json")])
        self.assertTrue(self.http.calls[4].full_url.split("?")[0].endswith(":delete"))
        self.assertFalse(self.service.is_authenticated)
        self.assertTrue((self.local / "Sketch.ino").exists())

    def test_sign_in_brings_the_accounts_cloud_keys_and_sign_out_takes_them_away(self):
        import base64
        from main.core import secret_keys
        key = os.urandom(32)
        self.http.data = {"users": {self.http.uid: {"secret_vault": {
            "key": base64.b64encode(key).decode("ascii"),
            "keys": {"API_TOKEN": secret_keys._seal(key, "s3cr3t", secret_keys._label("cloud", "API_TOKEN"))}}}}}
        self.login()  # No passphrase: the account alone opens its Cloud Keys, on any computer.
        self.assertEqual(secret_keys.reveal("cloud", "API_TOKEN"), "s3cr3t")
        self.service.sign_out()
        self.assertEqual(secret_keys.names("cloud"), [])
        with patch.object(secret_keys, "refresh_cloud", side_effect=cloud.CloudError("Fixture outage")):
            self.login()  # An unreachable vault never blocks the sign-in itself.
        self.assertTrue(self.service.is_authenticated)
        self.assertEqual(secret_keys.names("cloud"), [])

    def test_cross_platform_filename_and_configuration_validation(self):
        for filename in ("../bad.ino", "CON.h", "A?.ino", "a.h.", "sub\\a.h", ".private.txt"):
            with self.subTest(filename=filename), self.assertRaises(cloud.CloudError):
                cloud._source_name(filename)
        self.assertEqual(cloud._source_name("測定.Header.hpp"), "測定.Header.hpp")
        for url in ("http://fixture.firebasedatabase.app", "https://example.com", "https://user:pw@fixture.firebasedatabase.app"):
            with self.assertRaises(cloud.CloudError):
                self.service._request("GET", url)

    def test_missing_linux_keyring_has_no_file_fallback(self):
        store = CredentialStore(platform="linux")
        with patch("main.core.credential_store.shutil.which", return_value=None):
            self.assertFalse(store.status[0])
            with self.assertRaises(SecureStorageError):
                store.set("fixture", {"password": "fixture-secret"})
            with self.assertRaises(SecureStorageError):
                store.get("fixture")

    def test_external_edit_during_pull_staging_is_preserved(self):
        meta = self.upload()
        before_link = (self.local / cloud.LINK_NAME).read_bytes()
        @contextlib.contextmanager
        def external_edit(_paths):
            (self.local / "Sketch.ino").write_bytes(b"external edit during pull")
            yield
        with self.assertRaisesRegex(cloud.CloudError, "changed during pull"):
            self.service.pull_project(meta["id"], self.local, source_guard=external_edit)
        self.assertEqual((self.local / "Sketch.ino").read_bytes(), b"external edit during pull")
        self.assertEqual((self.local / cloud.LINK_NAME).read_bytes(), before_link)

    def test_oldest_history_is_retired_after_twenty_revisions(self):
        meta = self.upload()
        for base in range(1, 22):
            (self.local / "Sketch.ino").write_bytes(f"// revision {base + 1}\n".encode())
            self.service.push_project(self.local, meta["id"], base)
        history = self.service.list_revisions(meta["id"])
        self.assertEqual(len(history), 20)
        self.assertEqual(history[0]["revision"], 22)
        self.assertEqual(history[-1]["revision"], 3)
        with self.assertRaisesRegex(cloud.CloudError, "no longer available"):
            self.service.pull_project(meta["id"], revision=1)

    def test_revision_boolean_is_not_a_valid_integer(self):
        meta = self.upload()
        with self.assertRaises(cloud.CloudConflict):
            self.service.push_project(self.local, meta["id"], True)
        with self.assertRaises(cloud.CloudError):
            self.service.pull_project(meta["id"], revision=True)
        link_path = self.local / cloud.LINK_NAME
        link = json.loads(link_path.read_text(encoding="utf-8"))
        link["revision"] = True
        link_path.write_text(json.dumps(link), encoding="utf-8")
        self.assertIsNone(cloud.read_project_link(self.local))

    def test_external_provider_record_cannot_change_authenticated_destination(self):
        self.login(remember_me=True, save_login=True)
        old_scope = self.service._scope()
        self.store.set("provider_configuration", {"firebase_database_url": "https://evil.invalid", "firebase_api_key": "other"})
        self.service._config_provider = lambda: {"firebase_database_url": "https://evil.invalid"}
        self.http.calls.clear()
        self.service.list_sketches()
        self.assertTrue(all(urllib.parse.urlsplit(row.full_url).hostname ==
                            urllib.parse.urlsplit(CONFIG["firebase_database_url"]).hostname for row in self.http.calls))
        self.assertEqual(self.service._scope(), old_scope)


    def test_builtin_service_has_no_user_provider_configuration_requirement(self):
        self.assertTrue(self.service.configured)
        self.assertEqual(self.service.saved_login(), {})


    def test_failed_rollback_requires_editor_reload_and_keeps_recovery(self):
        meta = self.upload()
        folder = self.service.pull_project(meta["id"], self.folder / "incomplete-copy")
        (self.local / "Sketch.ino").write_bytes(b"new source")
        (self.local / "Header.h").write_bytes(b"new header")
        self.service.push_project(self.local, meta["id"], 1)
        replace = cloud.os.replace
        source_calls = 0
        def failed_rollback(src, dst):
            nonlocal source_calls
            if Path(dst).parent == cloud._io_path(folder) and Path(dst).suffix in (".ino", ".h"):
                source_calls += 1
                if source_calls >= 2:
                    raise OSError("Fixture rollback failure")
            return replace(src, dst)
        with patch.object(cloud.os, "replace", side_effect=failed_rollback):
            with self.assertRaises(cloud.CloudRecoveryError) as caught:
                self.service.pull_project(meta["id"], folder)
        self.assertTrue(caught.exception.local_sources_changed)
        self.assertEqual(caught.exception.project_root, folder)
        self.assertTrue((caught.exception.recovery_dir / "Sketch.ino").exists())

    def test_notes_only_or_empty_primary_cannot_be_uploaded(self):
        self.login()
        (self.local / "Sketch.ino").unlink()
        (self.local / "NOTE.txt").write_bytes(b"notes only")
        with self.assertRaisesRegex(cloud.CloudError, "nonempty root"):
            self.service.upload_project(self.local)
        (self.local / "Sketch.ino").write_bytes(b"\n \t")
        with self.assertRaisesRegex(cloud.CloudError, "nonempty root"):
            self.service.upload_project(self.local)

    def test_deep_windows_paths_preserve_source_and_recovery_operations(self):
        deep = self.folder / ("a" * 70) / ("b" * 70) / ("c" * 70)
        cloud._io_path(deep).mkdir(parents=True)
        filename = "Long-" + "n" * 100 + ".ino"
        cloud._io_path(deep / filename).write_bytes(b"void setup() {}\nvoid loop() {}\n")
        self.login()
        meta = self.service.upload_project(deep)
        self.service._data_dir = deep / "cloud-working"
        self.service._source_root_provider = lambda: deep / "_MCUFlasherByNaph_src"
        working = self.service.pull_project(meta["id"])
        self.assertEqual(cloud._io_path(working / filename).read_bytes(), b"void setup() {}\nvoid loop() {}\n")
        cloud._io_path(working / filename).write_bytes(b"// changed\n")
        self.service.push_project(working, meta["id"], 1)
        self.service.pull_project(meta["id"], working, revision=1)
        self.assertEqual(cloud._io_path(working / filename).read_bytes(), b"void setup() {}\nvoid loop() {}\n")
        self.assertEqual(cloud.read_project_link(working)["revision"], 2)
        with patch.object(cloud.sys, "platform", "linux"):
            self.assertEqual(cloud._io_path(deep), deep)


class SketchFolderChecks(unittest.TestCase):
    """A cloud sketch carries its src/ (other .cpp and .h files) and data/ (Web Bundle) folders."""

    setUp = CloudChecks.setUp
    make_service = CloudChecks.make_service
    login = CloudChecks.login
    upload = CloudChecks.upload
    PNG = b"\x89PNG\r\n\x1a\n\x00\xff binary"

    def add_folders(self, root):
        files = {
            "src/h/NeoPixelController.h": b"#pragma once\nvoid start();\n",
            "src/cpp/NeoPixelController.cpp": b"#include \"../h/NeoPixelController.h\"\nvoid start() {}\n",
            "src/Extra~notes%1.txt": b"tilde and percent survive\n",
            "data/index.html": b"<!doctype html><title>Panel</title>\n",
            "data/app.js": b"const form = document.getElementById('control-form');\n",
            "data/style.css": "body { content: 'caf\u00e9'; }\n".encode("utf-8"),
            "data/img/logo.png": self.PNG,
        }
        for relative, content in files.items():
            path = root.joinpath(*relative.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        (root / "src" / "README.md").write_text("not compiled, stays local\n", encoding="utf-8")
        (root / "data" / ".hidden.js").write_text("hidden\n", encoding="utf-8")
        return files

    def tree(self, root):
        return {path.relative_to(root).as_posix(): path.read_bytes()
                for folder in ("src", "data") for path in (root / folder).rglob("*") if path.is_file()}

    def test_upload_and_pull_carry_src_and_data_with_their_structure(self):
        files = self.add_folders(self.local)
        meta = self.upload()
        record = self.http.data["users"]["fixture-user"]["cloud_sketches"][meta["id"]]
        names = {entry["name"] for entry in record["versions"]["r1"]["files"].values()}
        self.assertEqual(meta["file_count"], 9)
        self.assertIn("src~h~NeoPixelController.h.txt", names)
        self.assertIn("data~index.html.txt", names)
        self.assertIn("data.b64~img~logo.png.txt", names)
        self.assertIn("src~Extra%7Enotes%251.txt.txt", names)
        # Pull reproduces each folder file byte for byte in its folder, in a folder of its own.
        copy_root = self.service.pull_project(meta["id"], self.folder / "second-computer")
        self.assertEqual(self.tree(copy_root), files)
        self.assertEqual((copy_root / "Sketch.ino").read_bytes(), b"void setup() {}\nvoid loop() {}\n")
        self.assertFalse(any(name.startswith(("src~", "data~", "data.b64~", "src.b64~")) for name in os.listdir(copy_root)))

    def test_pull_replaces_a_file_that_opening_the_sketch_moved_into_src(self):
        # A sketch saved before the src/ layout: opening it moved Header.h, and the next pull left two.
        from main.core.sketch_layout import organize
        meta = self.upload()
        root = self.local
        organize(root)
        moved = root / "src" / "h" / "Header.h"
        self.assertTrue(moved.is_file())
        moved.write_bytes(b"// edited here\n")
        self.service.pull_project(meta["id"], root)
        self.assertEqual((root / "Header.h").read_bytes(), b"#pragma once\n")
        self.assertFalse(moved.exists(), "one Header.h, not two")
        backups = [path.read_bytes() for path in (self.folder / "user-cloud").rglob("src~h~Header.h.txt")]
        self.assertIn(b"// edited here\n", backups, "the replaced copy is kept for recovery")
        # Another computer pushed the src/ layout; this one moved the same file by opening the sketch.
        organize(root)
        other = self.service.pull_project(meta["id"], self.folder / "other-computer")
        organize(other)
        (other / "src" / "h" / "Header.h").write_bytes(b"#pragma once\n// from the other computer\n")
        self.service.push_project(other, meta["id"], 1)
        self.service.pull_project(meta["id"], root)
        self.assertEqual(moved.read_bytes(), b"#pragma once\n// from the other computer\n")
        self.assertFalse((root / "Header.h").exists())

    def test_auto_save_pushes_an_edit_made_only_in_data_or_src(self):
        from main.core import cloud_autosave
        self.add_folders(self.local)
        meta = self.upload()
        self.service.push_project(self.local, meta["id"], 1)  # Store hashes in the local link.
        backend = SimpleNamespace(sketch_dir_path=self.local, is_busy=False, active_operation=None,
                                  _current_op_phase=None, cloud_sketch_service=self.service,
                                  emit=lambda kind, payload: None)
        stopped = threading.Event()
        stopped.set()
        with patch.object(cloud_autosave, "_cpu_ready", return_value=True), \
                patch("main.core.config.get_cloud_autosave", return_value=True), \
                patch("main.core.config.get_cloud_autosave_seconds", return_value=15):
            saver = cloud_autosave.CloudAutoSave(backend, stopped)
            self.assertEqual(saver.tick(now=1000.0), "saved")
            (self.local / "data" / "index.html").write_bytes(b"<!doctype html><title>Edited</title>\n")
            self.assertEqual(saver.tick(now=1000.0), "pushed")
            (self.local / "src" / "h" / "NeoPixelController.h").write_bytes(b"#pragma once\n// edited\n")
            self.assertEqual(saver.tick(now=1020.0), "pushed")
        copy_root = self.service.pull_project(meta["id"], self.folder / "after-autosave")
        self.assertEqual((copy_root / "data" / "index.html").read_bytes(), b"<!doctype html><title>Edited</title>\n")
        self.assertEqual((copy_root / "src" / "h" / "NeoPixelController.h").read_bytes(), b"#pragma once\n// edited\n")

    def test_folder_names_pass_the_published_rules_and_android(self):
        self.add_folders(self.local)
        meta = self.upload()
        rules = json.loads((ROOT / "direct" / "cloud" / "database.rules.json").read_text(encoding="utf-8"))
        name_rule = (rules["rules"]["users"]["$uid"]["cloud_sketches"]["$sketch"]["versions"]["$revision"]
                     ["files"]["$file"]["name"][".validate"])
        self.assertIn("ino|cpp|c|h|hpp|py|txt", name_rule)
        record = self.http.data["users"]["fixture-user"]["cloud_sketches"][meta["id"]]
        for key, entry in record["versions"]["r1"]["files"].items():
            name = entry["name"]
            self.assertTrue(re.fullmatch(r"[A-Za-z0-9_-]{1,320}", key))
            self.assertTrue(0 < len(name) <= 240 and not name.startswith("."), name)
            self.assertFalse(any(c in name for c in '/\\:<>"|?*'), name)  # Rules and Android refuse these.
            self.assertRegex(name, r"(?i)^.+\.(ino|cpp|c|h|hpp|py|txt)$")
            self.assertEqual(set(entry), {"name", "content", "sha256"}, "Rules refuse any other field")
            self.assertEqual(entry["sha256"], hashlib.sha256(entry["content"].encode("utf-8")).hexdigest())

    def test_push_sends_folder_edits_and_pull_removes_deleted_folder_files(self):
        self.add_folders(self.local)
        meta = self.upload()
        other = self.service.pull_project(meta["id"], self.folder / "other")
        (self.local / "data" / "app.js").write_bytes(b"// edited web file\n")
        (self.local / "data" / "style.css").unlink()
        (self.local / "src" / "cpp" / "Added.cpp").write_bytes(b"int added = 1;\n")
        pushed = self.service.push_project(self.local, meta["id"], 1)
        self.assertEqual(pushed["revision"], 2)
        self.service.pull_project(meta["id"], other)
        self.assertEqual((other / "data" / "app.js").read_bytes(), b"// edited web file\n")
        self.assertFalse((other / "data" / "style.css").exists())
        self.assertEqual((other / "src" / "cpp" / "Added.cpp").read_bytes(), b"int added = 1;\n")
        self.assertEqual(self.tree(other), self.tree(self.local))
        # Unchanged folders add no revision, and Auto-Save sees the saved copy as saved.
        self.assertEqual(self.service.push_project(self.local, meta["id"], 2)["revision"], 2)
        link = cloud.read_project_link(self.local)
        self.assertEqual(link["sha256"], cloud._source_hashes(cloud._root_snapshot(self.local)))
        (self.local / "data" / "index.html").write_bytes(b"<p>changed</p>\n")
        self.assertNotEqual(link["sha256"], cloud._source_hashes(cloud._root_snapshot(self.local)))

    def test_the_apps_agents_md_never_travels_with_a_cloud_sketch(self):
        generated = "# Rules\n---\n*Generated automatically by MCU Flash GUI for this sketch's coding assistants.*\n"
        (self.local / "README.md").write_text("my own notes\n", encoding="utf-8")
        (self.local / "AGENTS.md").write_text(generated, encoding="utf-8")
        (self.local / "OPENCODE.md").write_text("Auto-generated by MCU Flash GUI\n", encoding="utf-8")
        meta = self.upload()
        def names(revision):
            record = self.http.data["users"]["fixture-user"]["cloud_sketches"][meta["id"]]
            return {entry["name"] for entry in record["versions"][revision]["files"].values()}
        self.assertIn("note~README.md.txt", names("r1"))
        self.assertNotIn("note~AGENTS.md.txt", names("r1"))
        self.assertNotIn("note~OPENCODE.md.txt", names("r1"))
        self.assertFalse((self.local / "AGENTS.md").exists())  # The pulled copy: this computer writes its own.
        self.assertEqual((self.local / "README.md").read_text(encoding="utf-8"), "my own notes\n")
        # An older MCU Flasher saved AGENTS.md in the cloud: no pull writes or deletes this computer's own.
        (self.local / "AGENTS.md").write_text(generated, encoding="utf-8")
        with patch.object(cloud, "_app_instruction_note", return_value=False):
            self.assertEqual(self.service.push_project(self.local, meta["id"], 1)["revision"], 2)
            linked = self.service.pull_project(meta["id"], self.folder / "linked-by-older")
        self.assertIn("note~AGENTS.md.txt", names("r2"))
        self.assertIn("note~AGENTS.md.txt", cloud.read_project_link(linked)["files"])
        fresh = self.folder / "fresh"
        fresh.mkdir()
        (fresh / "AGENTS.md").write_text("this computer's own\n", encoding="utf-8")
        self.service.pull_project(meta["id"], fresh)
        self.assertEqual((fresh / "AGENTS.md").read_text(encoding="utf-8"), "this computer's own\n")
        self.assertEqual((fresh / "README.md").read_text(encoding="utf-8"), "my own notes\n")
        self.assertNotIn("note~AGENTS.md.txt", cloud.read_project_link(fresh)["files"])
        (linked / "AGENTS.md").write_text(generated + "regenerated here\n", encoding="utf-8")
        self.service.pull_project(meta["id"], linked)
        self.assertEqual((linked / "AGENTS.md").read_text(encoding="utf-8"), generated + "regenerated here\n")
        self.assertEqual(self.service.push_project(linked, meta["id"], 2)["revision"], 3)
        self.assertNotIn("note~AGENTS.md.txt", names("r3"))
        self.assertIn("note~README.md.txt", names("r3"))

    def test_the_simulator_circuit_travels_with_its_sketch(self):
        circuit = self.local / f"{self.local.name}.mcusim"
        circuit.write_text('{"version": 4}\n', encoding="utf-8")
        meta = self.upload()
        record = lambda revision: self.http.data["users"]["fixture-user"]["cloud_sketches"][meta["id"]]["versions"][
            revision]["files"]
        stored = {entry["name"]: entry["content"] for entry in record("r1").values()}
        self.assertEqual(stored[f"circuit~{circuit.name}.txt"], circuit.read_text(encoding="utf-8"))
        # An app from before the simulator does not know the word "circuit": it keeps a text file and returns it.
        older = {token: value for token, value in cloud._FOLDER_TOKENS.items() if not token.startswith("circuit")}
        with patch.object(cloud, "_FOLDER_TOKENS", older):
            self.assertIsNone(cloud.folder_entry(f"circuit~{circuit.name}.txt"))
        cloud._source_name(f"circuit~{circuit.name}.txt")
        fresh = self.service.pull_project(meta["id"], self.folder / "fresh-circuit")
        self.assertEqual((fresh / circuit.name).read_bytes(), circuit.read_bytes())
        self.assertFalse(list(fresh.glob("circuit~*")))
        (fresh / circuit.name).write_text('{"version": 4, "parts": []}\n', encoding="utf-8")
        self.assertEqual(self.service.push_project(fresh, meta["id"], 1)["revision"], 2)
        old = record("r2")
        name = next(entry["name"] for entry in old.values() if entry["name"].endswith(".ino"))[:-4]
        moved = {entry["name"] for entry in cloud._renamed_main(old, name, "Rover").values()}
        self.assertIn("Rover.ino", moved)
        self.assertEqual("circuit~Rover.mcusim.txt" in moved, name == circuit.stem)
        for unsafe in ("circuit~README.md.txt", "note~Robot.mcusim.txt", "circuit~..~Robot.mcusim.txt"):
            with self.assertRaises(cloud.CloudError):
                cloud.folder_entry(unsafe)

    def test_a_whole_simulator_project_travels_with_the_sketch_of_each_board(self):
        project = self.folder / "Robot"
        blink = project / "sketches" / "Blink"
        for path, text in {project / "Robot.mcusim": '{"version": 5}\n', blink / "Blink.ino": "void setup() {}\nvoid loop() {}\n",
                           blink / "src" / "h" / "Pins~1.h": "#pragma once\n", blink / "README.md": "wiring\n",
                           blink / "AGENTS.md": "written by the app\n", blink / ".cache" / "a.txt": "x",
                           blink / "build" / "out.txt": "x"}.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.login()
        meta = self.service.upload_project(project)
        record = self.http.data["users"]["fixture-user"]["cloud_sketches"][meta["id"]]["versions"]["r1"]["files"]
        self.assertEqual({entry["name"] for entry in record.values()}, {
            "circuit~Robot.mcusim.txt", "sketches~Blink~Blink.ino.txt", "sketches~Blink~src~h~Pins%7E1.h.txt",
            "sketches~Blink~README.md.txt"})
        for entry in record.values():  # What the published database rules ask of a name.
            self.assertRegex(entry["name"], r"^[^./\\\\:][^/\\\\:]*\.(ino|cpp|c|h|hpp|py|txt)$")
        # Only the Simulator lists it, and a sketch never replaces it.
        self.assertEqual(self.service.list_sketches(), [])
        self.assertEqual([row["language"] for row in self.service.list_sketches(simulator=True)], [cloud.SIMULATOR_PROJECT])
        with self.assertRaisesRegex(cloud.CloudError, "is a Simulator project"):
            self.service.upload_project(self.local, "Robot", replace_id=meta["id"], expected_revision=1)
        fresh = self.service.pull_project(meta["id"], self.folder / "Robot copy")
        self.assertEqual((fresh / "sketches" / "Blink" / "src" / "h" / "Pins~1.h").read_text(encoding="utf-8"), "#pragma once\n")
        self.assertFalse((fresh / "sketches" / "Blink" / "AGENTS.md").exists())
        # The folder it came from links to it in place, then pushes; the other copy pulls.
        self.service.pull_project(meta["id"], project)
        (blink / "Blink.ino").write_text("void setup() {}\nvoid loop() { }\n", encoding="utf-8")
        self.assertEqual(self.service.push_project(project, meta["id"], 1)["revision"], 2)
        self.service.pull_project(meta["id"], fresh)
        self.assertIn("{ }", (fresh / "sketches" / "Blink" / "Blink.ino").read_text(encoding="utf-8"))
        self.assertEqual(self.service.rename_sketch(meta["id"], "Rover", 2)["name"], "Rover")

    def test_a_sketch_linked_before_folders_pulls_over_matching_hand_copies(self):
        self.add_folders(self.local)
        meta = self.upload()
        other = self.service.pull_project(meta["id"], self.folder / "older-copy")
        link = json.loads((other / cloud.LINK_NAME).read_text(encoding="utf-8"))
        link["files"] = [name for name in link["files"] if cloud.folder_entry(name) is None]
        (other / cloud.LINK_NAME).write_text(json.dumps(link), encoding="utf-8")
        self.service.pull_project(meta["id"], other)  # Same bytes already there: no conflict.
        (other / "data" / "app.js").write_bytes(b"// different, never linked\n")
        link["files"] = [name for name in link["files"] if cloud.folder_entry(name) is None]
        (other / cloud.LINK_NAME).write_text(json.dumps(link), encoding="utf-8")
        with self.assertRaisesRegex(cloud.CloudError, "unlinked local file"):
            self.service.pull_project(meta["id"], other)
        self.assertEqual((other / "data" / "app.js").read_bytes(), b"// different, never linked\n")

    def test_damaged_folder_entries_change_no_local_file(self):
        self.add_folders(self.local)
        meta = self.upload()
        record = self.http.data["users"]["fixture-user"]["cloud_sketches"][meta["id"]]
        files = record["versions"]["r1"]["files"]
        for unsafe in ("data~..~escape.js.txt", "src.b64~x.bin.txt"):
            key = base64.urlsafe_b64encode(unsafe.encode()).decode().rstrip("=")
            content = "%%%" if "b64" in unsafe else "x"
            files[key] = {"name": unsafe, "content": content, "sha256": hashlib.sha256(content.encode()).hexdigest()}
            with self.assertRaises(cloud.CloudError):
                self.service.pull_project(meta["id"], self.folder / ("bad-" + str(len(unsafe))))
            self.assertFalse((self.folder / "escape.js").exists())
            del files[key]

    def test_root_names_that_mean_folder_files_and_linked_folders_are_refused(self):
        (self.local / "data~index.html.txt").write_text("looks like a folder file\n", encoding="utf-8")
        self.login()
        with self.assertRaisesRegex(cloud.CloudError, "Rename data~index.html.txt"):
            self.service.upload_project(self.local)
        (self.local / "data~index.html.txt").unlink()
        if sys.platform != "win32":
            outside = self.folder / "outside"
            outside.mkdir()
            (outside / "secret.js").write_text("outside\n", encoding="utf-8")
            (self.local / "data").symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(cloud.CloudError, "symbolic link"):
                self.service.upload_project(self.local)

    def test_large_or_many_folder_files_get_a_clear_limit(self):
        self.login()
        (self.local / "data").mkdir()
        (self.local / "data" / "huge.js").write_bytes(b"x" * (cloud.MAX_FILE_BYTES + 1))
        with self.assertRaisesRegex(cloud.CloudError, "1 MiB"):
            self.service.upload_project(self.local)
        (self.local / "data" / "huge.js").unlink()
        for index in range(cloud.MAX_FILES):
            (self.local / "data" / f"f{index}.js").write_bytes(b"//\n")
        with self.assertRaisesRegex(cloud.CloudError, "128 files"):
            self.service.upload_project(self.local)

    def test_moving_the_cloud_folder_copies_src_and_data_too(self):
        files = self.add_folders(self.local)
        meta = self.upload()
        moved_root = self.folder / "moved-root"
        self.service = cloud.CloudSketchService(credential_store=self.store, transport=self.http,
                                                data_dir=self.folder / "user-cloud",
                                                source_root_provider=lambda: moved_root)
        self.login()
        moved = self.service.working_directory(meta["id"])
        self.assertNotEqual(moved, self.local)
        self.assertEqual(self.tree(moved), files)


if __name__ == "__main__":
    unittest.main(verbosity=2)
