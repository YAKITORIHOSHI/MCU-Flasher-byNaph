#!/usr/bin/env python3
"""OpenCode's unusable session database, its plugin packages and background server, its stop message and the Windows runtime's missing files."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.modules import opencode_npm, opencode_repair as repair
from src.modules.private_python_guard import restore_missing_runtime_files


def database(path: Path, *tables: str) -> None:
    with closing(sqlite3.connect(path)) as connection:
        for table in tables:
            connection.execute(f"CREATE TABLE {table} (id TEXT)")
        connection.commit()


class PluginPackageChecks(unittest.TestCase):
    """OpenCode 1.x finds its plugin packages in place, so it never installs them while Enter waits."""

    READY = ["node_modules", "package-lock.json", "package.json"]

    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="mcu-opencode-packages-")))
        self.config, self.code = home / "opencode", 0
        self.enterContext(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(home)}))
        self.enterContext(patch("src.modules.agent_setup.system_npm", return_value=["npm"]))
        self.version = self.enterContext(patch.object(opencode_npm.subprocess, "run", return_value=SimpleNamespace(stdout="1.19.6\n")))
        self.npm = self.enterContext(patch.object(opencode_npm, "run_npm", side_effect=self.install))

    def install(self, command, timeout):
        self.assertLess(timeout, 60, "the assistant's terminal waits for it")
        folder = Path(command[command.index("--prefix") + 1])
        lock = json.loads((folder / "package-lock.json").read_text(encoding="utf-8"))["packages"]
        self.assertEqual(json.loads((folder / "package.json").read_text(encoding="utf-8"))["dependencies"], lock[""]["dependencies"])
        self.assertTrue(all(package["integrity"].startswith("sha512-") for name, package in lock.items() if name))
        (folder / "node_modules/@opencode-ai/plugin").mkdir(parents=True)
        return SimpleNamespace(returncode=self.code)

    def prepare(self):
        return opencode_npm.prepare_plugin_packages("/fixture/opencode")

    def files(self):
        return sorted(path.name for path in self.config.iterdir())

    def test_a_new_account_gets_them_once(self):
        self.assertTrue(self.prepare())
        self.assertEqual(self.files(), self.READY)
        self.assertFalse(self.prepare())
        self.npm.assert_called_once()
        self.version.assert_called_once()  # A start with everything in place runs nothing.

    def test_an_install_that_was_cut_short_is_replaced(self):
        (self.config / "node_modules/half").mkdir(parents=True)
        (self.config / "package.json").write_text('{"dependencies": {"@opencode-ai/plugin": "1.18.0"}}', encoding="utf-8")
        self.assertTrue(self.prepare())
        self.assertEqual(self.files(), self.READY)
        self.assertEqual([path.name for path in (self.config / "node_modules").iterdir()], ["@opencode-ai"])

    def test_a_failed_download_changes_nothing(self):
        (self.config / "node_modules/half").mkdir(parents=True)
        self.code = 1
        self.assertFalse(self.prepare())
        self.assertEqual(self.files(), ["node_modules"])
        self.assertTrue((self.config / "node_modules/half").is_dir())

    def test_the_users_own_packages_and_opencode_2_are_left_alone(self):
        self.config.mkdir()
        for own in ('{"dependencies": {"@opencode-ai/plugin": "1.19.6", "zod": "4"}}', '{"name": "mine", "dependencies": {}}', "[]", "{ // mine"):
            (self.config / "package.json").write_text(own, encoding="utf-8")
            self.assertFalse(self.prepare())
            self.assertEqual((self.config / "package.json").read_text(encoding="utf-8"), own)
        (self.config / "package.json").unlink()
        self.version.return_value.stdout = "2.5.1\n"
        self.assertFalse(self.prepare())
        self.npm.assert_not_called()


class BackgroundServerChecks(unittest.TestCase):
    """OpenCode 2 waits 5 seconds for a server that its note names and that no longer runs."""

    HELP = "FLAGS\n  --standalone   Run with a private server instead of the background service\n"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="mcu-open-code-server-")))
        self.said = {"--version": "2.6.7\n", "--help": self.HELP}
        self.run = self.enterContext(patch.object(opencode_npm.subprocess, "run", side_effect=lambda command, **_options:
                                                  SimpleNamespace(stdout=self.said[command[1]])))

    def npm_package(self, name, version):
        program = self.root / name / "bin/opencode"
        program.parent.mkdir(parents=True)
        program.write_bytes(b"")
        (program.parent.parent / "package.json").write_text(json.dumps({"name": name, "version": version}), encoding="utf-8")
        return program

    def test_opencode_2_gets_a_server_of_its_own_and_opencode_1_nothing_new(self):
        self.assertEqual(opencode_npm.private_server("/fixture/opencode"), ("--standalone",))
        self.said["--help"] = "FLAGS\n  --print-logs\n"  # a later version that dropped it
        self.assertEqual(opencode_npm.private_server("/fixture/opencode"), ())
        self.said.update({"--version": "1.19.6\n", "--help": self.HELP})
        self.assertEqual(opencode_npm.private_server("/fixture/opencode"), ())
        self.run.side_effect = subprocess.TimeoutExpired("opencode", 15)
        self.assertEqual(opencode_npm.private_server("/fixture/opencode"), (), "it starts as before")

    def test_an_npm_package_says_its_version_without_a_start(self):
        for name, version, major in (("opencode-ai", "1.19.6", 1), ("@opencode/cli", "2.6.7", 2)):
            self.assertEqual(opencode_npm.major_version(self.npm_package(name, version)), major)
        self.run.assert_not_called()
        self.assertEqual(opencode_npm.major_version(self.npm_package("something-else", "7.0.0")), 2)

    def test_only_the_note_of_a_server_that_is_gone_goes(self):
        environment = {"XDG_STATE_HOME": str(self.root)}
        note = self.root / "opencode/service.json"
        self.assertFalse(repair.forget_dead_server(environment))
        note.parent.mkdir()
        for options, kept in (["-Xopencode"], True), ([], False):  # an OpenCode, and a program that got its number
            with subprocess.Popen([sys.executable, *options, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE) as server:
                text = json.dumps({"url": "http://127.0.0.1:1", "pid": server.pid})
                note.write_text(text, encoding="utf-8")
                self.assertEqual(repair.forget_dead_server(environment), not kept)
                self.assertEqual(note.is_file(), kept)
                server.stdin.close()
                server.wait(10)
            note.write_text(text, encoding="utf-8")
            self.assertTrue(repair.forget_dead_server(environment))
            self.assertFalse(note.exists())
        for strange in ("", "[]", '{"pid": "7"}', '{"pid": true}', '{"pid": 0}', "{"):
            note.write_text(strange, encoding="utf-8")
            self.assertFalse(repair.forget_dead_server(environment))
            self.assertTrue(note.is_file())

    def test_the_note_is_found_where_opencode_puts_it(self):
        home = "USERPROFILE" if os.name == "nt" else "HOME"
        note = self.root / ".local/state/opencode/service.json"
        note.parent.mkdir(parents=True)
        note.write_text('{"pid": 7}', encoding="utf-8")
        with patch.object(repair, "_opencode_runs", return_value=False):
            self.assertTrue(repair.forget_dead_server({home: str(self.root)}))


class SessionDatabaseChecks(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="mcu-opencode-repair-")))
        self.environment = {"XDG_DATA_HOME": str(self.data)}
        self.folder = self.data / "opencode"
        self.folder.mkdir()

    def test_only_a_database_without_a_session_table_is_set_aside_with_its_companions(self):
        database(self.folder / "opencode.db", "kv", "account")
        (self.folder / "opencode.db-wal").write_bytes(b"wal")
        (self.folder / "opencode.db-shm").write_bytes(b"shm")
        database(self.folder / "opencode-next.db", "session_v2", "kv")  # OpenCode opens this one.
        database(self.folder / "opencode-empty.db")  # OpenCode creates its tables in an empty one.
        moved = repair.set_aside_unusable_databases(self.environment)
        self.assertEqual(len(moved), 1)
        self.assertTrue(moved[0].name.startswith("opencode.db.unusable-"))
        self.assertFalse((self.folder / "opencode.db").exists())
        for suffix in ("-wal", "-shm"):  # SQLite rebuilds -shm when it reads, so only where they went counts.
            self.assertTrue(Path(str(moved[0]) + suffix).is_file())
            self.assertFalse((self.folder / f"opencode.db{suffix}").exists())
        self.assertTrue((self.folder / "opencode-next.db").is_file())
        self.assertTrue((self.folder / "opencode-empty.db").is_file())
        # The backup is never moved again, and a readable database is left alone.
        self.assertEqual(repair.set_aside_unusable_databases(self.environment), [])

    def test_a_2x_database_is_kept_until_opencode_1x_refuses_it(self):
        # OpenCode 2.x (its own installer) makes session_v2; npm's 1.x opens only `session`.
        database(self.folder / "opencode.db", "session_v2", "kv")
        self.assertEqual(repair.set_aside_unusable_databases(self.environment), [])
        moved = repair.set_aside_refused_database(self.environment, attempts=1)
        self.assertEqual(len(moved), 1)
        self.assertFalse((self.folder / "opencode.db").exists())

    def test_a_refusal_sets_aside_only_the_database_no_version_opens(self):
        database(self.folder / "opencode.db", "session_v2")  # A working 2.x database stays.
        database(self.folder / "opencode-next.db", "kv")
        moved = repair.set_aside_unusable_databases(self.environment, refused=True)
        self.assertEqual([path.name.split(".unusable-")[0] for path in moved], ["opencode-next.db"])
        self.assertTrue((self.folder / "opencode.db").is_file())

    def test_old_session_table_and_unreadable_files_are_kept(self):
        database(self.folder / "opencode.db", "session", "message")
        (self.folder / "opencode-next.db").write_bytes(b"not a database")
        self.assertEqual(repair.unusable_databases(self.folder), [])

    def test_data_folder_follows_xdg_and_the_home_folder(self):
        self.assertEqual(repair.data_directory({"XDG_DATA_HOME": "/x"}), Path("/x/opencode"))
        home = "USERPROFILE" if os.name == "nt" else "HOME"
        self.assertEqual(repair.data_directory({home: "/home/u"}), Path("/home/u/.local/share/opencode"))

    def test_stop_message_shows_the_last_output_or_the_repair(self):
        output = "\x1b[2J\x1b[31mError: provider failed\x1b[0m\r\n\r\n"
        self.assertEqual(repair.stopped_message("OpenCode", EOFError("The Windows terminal exited."), output),
                         "OpenCode stopped. Its last message: Error: provider failed")
        self.assertEqual(repair.stopped_message("OpenCode", EOFError(), ""), "OpenCode stopped.")
        self.assertIn("lost its Windows terminal", repair.stopped_message("OpenCode", OSError("pipe"), output))
        database(self.folder / "opencode.db", "kv")
        previous = os.environ.get("XDG_DATA_HOME")
        os.environ["XDG_DATA_HOME"] = str(self.data)
        try:
            text = repair.stopped_message("OpenCode", EOFError(), f"Error: {repair.DATABASE_ERROR}\n")
        finally:
            if previous is None:
                os.environ.pop("XDG_DATA_HOME", None)
            else:
                os.environ["XDG_DATA_HOME"] = previous
        self.assertIn("set it aside", text)
        self.assertFalse((self.folder / "opencode.db").exists())
        # Already set aside while the session ran: said so, nothing else is moved.
        self.assertIn("set it aside", repair.stopped_message("OpenCode", EOFError(), repair.DATABASE_ERROR,
                                                             [self.folder / "opencode.db.unusable-x"]))


class RuntimeFileChecks(unittest.TestCase):
    def test_missing_runtime_files_come_back_and_present_ones_stay(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="mcu-runtime-restore-")))
        source, target = base / "python-runtime", base / "_python"
        for root in (source, target):
            (root / "Lib").mkdir(parents=True)
            (root / "python.exe").write_bytes(b"MZ")
        (source / "Lib/os.pyc").write_bytes(b"seed")
        (target / "Lib/os.pyc").write_bytes(b"local")
        (source / "Lib/html").mkdir()
        (source / "Lib/html/entities.pyc").write_bytes(b"entities")
        (target / "Lib/site-packages").mkdir()
        (target / "Lib/site-packages/kept.py").write_text("kept")
        self.assertEqual(restore_missing_runtime_files(target, source), ["Lib/html/entities.pyc"])
        self.assertEqual((target / "Lib/html/entities.pyc").read_bytes(), b"entities")
        self.assertEqual((target / "Lib/os.pyc").read_bytes(), b"local")
        self.assertTrue((target / "Lib/site-packages/kept.py").is_file())
        self.assertEqual(restore_missing_runtime_files(target, source), [])
        # A folder that is no runtime copy is left for run.vbs to replace whole.
        empty = base / "empty"
        empty.mkdir()
        self.assertEqual(restore_missing_runtime_files(empty, source), [])
        self.assertEqual(list(empty.iterdir()), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
