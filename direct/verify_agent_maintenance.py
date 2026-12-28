#!/usr/bin/env python3
"""Assistant upkeep that never runs an agent: Hermes's unusable gateway leftovers, and
uninstalling an agent's program while its settings and sign-ins stay.

Every check works on fixture folders under the system temporary folder, with a stand-in
home folder; no real agent, gateway, sign-in or installation is touched.
"""
from __future__ import annotations

import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from main.core import ai_agents  # noqa: E402

POSIX = sys.platform != "win32"


def _bind(path: Path) -> socket.socket:
    """A listening socket at any path length, bound through the folder's descriptor."""
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    folder = os.open(path.parent, os.O_PATH | os.O_DIRECTORY)
    try:
        listener.bind(f"/proc/self/fd/{folder}/{path.name}")
    finally:
        os.close(folder)
    listener.listen(1)
    return listener


@unittest.skipUnless(sys.platform.startswith("linux"), "Hermes is isolated, and these sockets bound, on Linux")
class HermesGatewayLeftovers(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="mcu-hermes-"))
        self.addCleanup(self._remove, self.base)

    @staticmethod
    def _remove(path):
        import shutil
        shutil.rmtree(path, ignore_errors=True)

    def place(self, length: int) -> ai_agents.Isolation:
        """An isolation whose data folder makes gateway.sock exactly ``length`` bytes long."""
        stem = self.base / "app"
        filler = max(1, length - len(os.fsencode(str(stem / "data" / "gateway.sock"))))
        root = Path(str(stem) + "x" * filler)
        place = ai_agents.Isolation(root=root, data=root / "data", home=root / "home", temp=root / "tmp")
        place.data.mkdir(parents=True)
        os.chmod(place.data, 0o700)
        self.assertEqual(len(os.fsencode(str(place.data / "gateway.sock"))), length)
        return place

    def clear(self, place):
        with patch.object(ai_agents, "isolation", return_value=place):
            return ai_agents.clear_unreachable_control("hermes")

    def test_a_dead_socket_too_long_to_reach_is_removed(self):
        # The reported failure: ~/.hermes moved into a 118-byte folder path.
        place = self.place(118)
        _bind(place.data / "gateway.sock").close()          # Its gateway is gone; the file stays.
        self.assertEqual(self.clear(place), [place.data / "gateway.sock"])
        self.assertFalse(os.path.lexists(place.data / "gateway.sock"))

    def test_a_live_socket_is_never_removed(self):
        place = self.place(118)
        listener = _bind(place.data / "gateway.sock")
        self.addCleanup(listener.close)
        self.assertEqual(self.clear(place), [])
        self.assertTrue(os.path.lexists(place.data / "gateway.sock"))

    def test_a_reachable_socket_is_left_to_hermes(self):
        place = self.place(100)
        _bind(place.data / "gateway.sock").close()
        self.assertEqual(self.clear(place), [])
        self.assertTrue(os.path.lexists(place.data / "gateway.sock"))

    def test_a_regular_file_of_that_name_is_not_ours_to_remove(self):
        place = self.place(118)
        (place.data / "gateway.sock").write_text("not a socket", encoding="utf-8")
        self.assertEqual(self.clear(place), [])
        self.assertTrue((place.data / "gateway.sock").is_file())

    def test_a_pointer_to_nothing_is_removed_and_one_to_a_socket_stays(self):
        place = self.place(118)
        pointer = place.data / "gateway.sock.path"
        pointer.write_text(str(self.base / "hermes-gw-0123456789abcdef/control.sock"), encoding="utf-8")
        self.assertEqual(self.clear(place), [pointer])
        live_folder = self.base / "hermes-gw-live"
        live_folder.mkdir()
        listener = _bind(live_folder / "control.sock")
        self.addCleanup(listener.close)
        pointer.write_text(str(live_folder / "control.sock"), encoding="utf-8")
        self.assertEqual(self.clear(place), [])
        self.assertTrue(pointer.is_file())
        pointer.write_bytes(b"\xff\xfe not a path")
        self.assertEqual(self.clear(place), [pointer])

    def test_only_the_isolated_hermes_is_touched(self):
        place = self.place(118)
        _bind(place.data / "gateway.sock").close()
        with patch.object(ai_agents, "isolation", return_value=place):
            self.assertEqual(ai_agents.clear_unreachable_control("claude"), [])
        with patch.object(ai_agents, "isolation", return_value=None):
            self.assertEqual(ai_agents.clear_unreachable_control("hermes"), [])
        self.assertTrue(os.path.lexists(place.data / "gateway.sock"))

    def test_every_session_start_clears_them(self):
        place = self.place(118)
        _bind(place.data / "gateway.sock").close()
        with patch.object(ai_agents, "isolation", return_value=place), \
                patch.object(ai_agents, "node_directory", return_value=None):
            environment = ai_agents.agent_environment("hermes", {"PATH": "/usr/bin"})
        self.assertEqual(environment["HERMES_HOME"], str(place.data))
        self.assertFalse(os.path.lexists(place.data / "gateway.sock"))



@unittest.skipUnless(POSIX, "The makers' Linux layouts, in a stand-in home folder")
class AgentRemoval(unittest.TestCase):
    """What Uninstall removes, keeps and refuses, on the layouts each maker's installer writes."""

    def setUp(self):
        import shutil
        from src.modules import agent_removal
        self.removal = agent_removal
        self.base = Path(tempfile.mkdtemp(prefix="mcu-removal-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.addCleanup(self._open_all)
        self.home = self.base / "home"
        self.agents = self.base / "app/.ai-agents/host"
        for folder in (self.home / ".local/bin", self.agents):
            folder.mkdir(parents=True)
        for patcher in (patch.object(Path, "home", return_value=self.home),
                        patch.dict(os.environ, {"HOME": str(self.home)}),
                        patch.object(ai_agents, "agents_root", return_value=self.agents),
                        patch.object(ai_agents, "isolation", return_value=None),
                        patch("main.core.file_utils.forget_installed_agents")):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("CODEX_HOME", None)
        # Something of the user's beside every launcher, which must stay.
        self.write(self.home / ".local/bin/esptool", "#!/bin/sh\n")

    def _open_all(self):
        for folder, _folders, _files in os.walk(self.base):
            os.chmod(folder, 0o700)

    @staticmethod
    def write(path: Path, text="program", mode=0o755) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.chmod(path, mode)
        return path

    def link(self, path: Path, target: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)
        return path

    def plan(self, agent_id, launcher):
        with patch.object(ai_agents, "find_agent", return_value=str(launcher)):
            return self.removal.plan(agent_id)

    def assert_gone(self, *paths):
        for path in paths:
            self.assertFalse(os.path.lexists(path), path)

    def assert_kept(self, *paths):
        for path in paths:
            self.assertTrue(os.path.lexists(path), path)

    def claude(self):
        version = self.write(self.home / ".local/share/claude/versions/2.1.0", "claude")
        launcher = self.link(self.home / ".local/bin/claude", version)
        settings = self.write(self.home / ".claude/settings.json", "{}", 0o600)
        config = self.write(self.home / ".claude.json", "{}", 0o600)
        return launcher, settings, config

    def test_claude_loses_its_program_and_keeps_its_settings(self):
        launcher, settings, config = self.claude()
        plan = self.plan("claude", launcher)
        self.assertEqual(plan.paths, (launcher, self.home / ".local/share/claude"))
        self.assertEqual(plan.kept, (self.home / ".claude", self.home / ".claude.json"))
        self.assertFalse(plan.everything)
        self.assertGreater(plan.size, 0)
        text = self.removal.describe(plan)
        self.assertIn("~/.local/bin/claude", text)
        self.assertIn("~/.local/share/claude", text)
        self.assertIn("stay in ~/.claude and ~/.claude.json", text)
        self.removal.remove(plan)
        self.assert_gone(launcher, self.home / ".local/share/claude")
        self.assert_kept(settings, config, self.home / ".local/bin/esptool", self.home / ".local/share")

    def test_codex_loses_its_releases_and_keeps_its_home(self):
        release = self.write(self.home / ".codex/packages/standalone/releases/1.0/bin/codex")
        self.link(self.home / ".codex/packages/standalone/current", self.home / ".codex/packages/standalone/releases/1.0")
        launcher = self.link(self.home / ".local/bin/codex", self.home / ".codex/packages/standalone/current/bin/codex")
        auth = self.write(self.home / ".codex/auth.json", "{}", 0o600)
        daemon = self.write(self.home / ".codex/packages/app-server-daemon/daemon")
        plan = self.plan("codex", launcher)
        self.assertEqual(plan.paths, (launcher, self.home / ".codex/packages/standalone"))
        self.assertEqual((plan.kept, plan.tidy), ((self.home / ".codex",), (self.home / ".codex/packages",)))
        self.removal.remove(plan)
        self.assert_gone(launcher, release, self.home / ".codex/packages/standalone")
        self.assert_kept(auth, daemon, self.home / ".codex/packages")
        # Without anything else there, the emptied packages folder goes too; the home stays.
        daemon.unlink()
        daemon.parent.rmdir()
        self.write(self.home / ".codex/packages/standalone/releases/2.0/bin/codex")
        launcher = self.link(self.home / ".local/bin/codex", self.home / ".codex/packages/standalone/releases/2.0/bin/codex")
        self.removal.remove(self.plan("codex", launcher))
        self.assert_gone(self.home / ".codex/packages")
        self.assert_kept(auth)

    def test_antigravity_loses_its_program_and_the_copies_its_updates_left(self):
        launcher = self.write(self.home / ".local/bin/agy")
        old = self.write(self.home / ".local/bin/agy.1795635612002596960.old")
        unrelated = [self.write(self.home / ".local/bin" / name) for name in ("agy.old", "agy.12.old.bak", "agy-tools")]
        plan = self.plan("antigravity", launcher)
        self.assertEqual(plan.paths, (launcher, old))
        self.assertIn("stay where Antigravity keeps them", self.removal.describe(plan))
        self.removal.remove(plan)
        self.assert_gone(launcher, old)
        self.assert_kept(*unrelated)

    def test_hermes_loses_its_whole_folder_but_nothing_its_links_point_to(self):
        root = self.agents / "hermes"
        place = ai_agents.Isolation(root=root, data=root / "data", home=root / "home", temp=root / "tmp")
        launcher = self.write(place.data / "hermes-agent/.hermes/bin/hermes")
        outside = self.write(self.home / "notes.txt", "mine")
        self.link(place.home / ".local/bin/notes", outside)
        locked = self.write(place.data / "cache/uv/locked/file")
        os.chmod(locked.parent, 0o555)          # Caches keep folders like this.
        with patch.object(ai_agents, "isolation", return_value=place):
            plan = self.plan("hermes", launcher)
            self.assertEqual((plan.paths, plan.everything), ((root,), True))
            self.assertIn("are removed too", self.removal.describe(plan))
            self.removal.remove(plan)
        self.assert_gone(root)
        self.assert_kept(outside, self.agents)
        self.assertEqual(outside.read_text(encoding="utf-8"), "mine")

    def test_an_agent_in_the_apps_own_folder_goes_whole(self):
        launcher = self.write(self.agents / "codex/bin/codex")
        plan = self.plan("codex", launcher)
        self.assertEqual(plan.paths, (self.agents / "codex",))
        self.removal.remove(plan)
        self.assert_gone(self.agents / "codex")
        self.assert_kept(self.agents)

    def test_npm_and_homebrew_remove_what_they_installed(self):
        script = self.write(self.home / ".npm-global/lib/node_modules/@openai/codex/bin/codex.js")
        launcher = self.link(self.home / ".npm-global/bin/codex", script)
        npm = self.write(self.home / ".npm-global/bin/npm", f"#!/bin/sh\nrm -r '{script.parents[1]}' '{launcher}'\n")
        plan = self.plan("codex", launcher)
        prefix = str(self.home / ".npm-global")
        self.assertEqual(plan.command, (str(npm), "uninstall", "--global", "--prefix", prefix, "@openai/codex"))
        self.assertIn("npm uninstall --global", self.removal.describe(plan))
        with patch.object(self.removal.elevation, "run") as elevated:
            self.removal.remove(plan)
        elevated.assert_not_called()
        self.assert_gone(launcher, script)
        # A prefix only an administrator may change: the same command once more, with those rights.
        self.link(launcher, self.write(script))
        self.write(npm, "#!/bin/sh\necho 'npm error code EACCES' >&2\nexit 243\n")
        with patch.object(self.removal.elevation, "run", side_effect=lambda *_a, **_k: launcher.unlink()) as elevated:
            self.removal.remove(plan)
        self.assertEqual(elevated.call_args.args[0], plan.command)
        self.link(launcher, script)
        with patch.object(self.removal.elevation, "run", side_effect=self.removal.elevation.ElevationDeclined("Said no.")), \
                self.assertRaises(self.removal.RemovalError) as raised:
            self.removal.remove(plan)
        self.assertIn("Said no.", str(raised.exception))
        brew = self.write(self.base / "opt/homebrew/Cellar/codex/1.0/bin/codex")
        with patch.object(self.removal.shutil, "which", return_value="/opt/homebrew/bin/brew"):
            plan = self.plan("codex", self.link(self.base / "opt/homebrew/bin/codex", brew))
        self.assertEqual(plan.command, ("/opt/homebrew/bin/brew", "uninstall", "codex"))

    def test_npm_on_windows_is_recognized_by_its_command_script(self):
        # npm links nothing there: codex.cmd is a script that names the package's file.
        prefix = self.home / "AppData/Roaming/npm"
        script = self.write(prefix / "node_modules/@openai/codex/bin/codex.js")
        launcher = self.write(prefix / "codex.cmd", '@ECHO off\r\n"%_prog%"  "%dp0%\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n')
        npm = self.write(prefix / "npm.cmd", "@echo off\r\n")
        with patch.object(self.removal, "_windows", return_value=True):
            plan = self.plan("codex", launcher)
            self.assertEqual(plan.command, (str(npm), "uninstall", "--global", "--prefix",
                                            os.path.realpath(prefix).replace("\\", os.sep), "@openai/codex"))
            npm.unlink()
            with patch.object(self.removal.shutil, "which", return_value=None), \
                    patch.object(ai_agents, "node_directory", return_value=None):
                self.assertIn("npm uninstall -g @openai/codex", self.plan("codex", launcher).manual)
        self.assert_kept(script)

    def test_what_this_account_may_not_delete_is_given_back_once(self):
        launcher, settings, _config = self.claude()
        share = self.home / ".local/share/claude"
        plan = self.plan("claude", launcher)
        real, locked = self.removal.clear, [True]

        def clear(path):
            return [(str(share / "versions/2.1.0"), PermissionError(13, "Permission denied"))] if locked[0] else real(path)

        def reclaim(paths, processes=()):
            self.assertEqual((list(paths), list(processes)), ([launcher, share], []))
            locked[0] = False
        with patch.object(self.removal, "clear", clear), \
                patch.object(self.removal.elevation, "reclaim", side_effect=reclaim) as asked:
            self.removal.remove(plan, wait=lambda _seconds: None)
        asked.assert_called_once()
        self.assert_gone(launcher, share)
        self.assert_kept(settings)
        # Declined: it says so, names the file, and does not ask again.
        launcher, _settings, _config = self.claude()
        locked[0] = True
        with patch.object(self.removal, "clear", clear), patch.object(
                self.removal.elevation, "reclaim", side_effect=self.removal.elevation.ElevationDeclined("Said no.")) as asked, \
                self.assertRaises(self.removal.RemovalError) as raised:
            self.removal.remove(plan, wait=lambda _seconds: None)
        asked.assert_called_once()
        for words in ("not completely uninstalled", "Said no.", "versions/2.1.0", "Permission denied"):
            self.assertIn(words, str(raised.exception))

    def test_one_stubborn_file_does_not_stop_the_rest(self):
        root = self.base / "tree"
        kept, others = self.write(root / "a/held"), [self.write(root / f"{name}/deep/file") for name in "bcd"]
        real = os.unlink

        def unlink(path, *args, **options):
            if os.fspath(path).endswith("held"):
                raise PermissionError(13, "Permission denied", path)
            return real(path, *args, **options)
        with patch.object(os, "unlink", unlink):
            left = self.removal.clear(root)
        self.assert_gone(*others)
        self.assert_kept(kept)
        self.assertIn("held", self.removal._reason(left), "the file that stayed is named, not the folder around it")
        self.assertEqual(self.removal.clear(root), [])
        self.assert_gone(root)

    def test_windows_paths_past_260_characters_are_reached(self):
        with patch.object(self.removal.sys, "platform", "win32"), \
                patch.object(self.removal.os.path, "abspath", side_effect=lambda path: path):
            self.assertEqual(self.removal._long(r"C:\Users\a\hermes"), "\\\\?\\C:\\Users\\a\\hermes")
            self.assertEqual(self.removal._long(r"\\nas\share\x"), r"\\?\UNC\nas\share\x")
        for path in (r"C:\Users\a", r"\\nas\share\x"):
            long = "\\\\?\\UNC" + path[1:] if path.startswith("\\\\") else "\\\\?\\" + path
            self.assertEqual(self.removal._shown(long), path)

    def test_installs_made_another_way_are_described_and_left_alone(self):
        script = self.write(self.home / ".npm-global/lib/node_modules/@openai/codex/bin/codex.js")
        npm = self.link(self.home / ".npm-global/bin/codex", script)
        for patcher in (patch.object(self.removal.shutil, "which", return_value=None),
                        patch.object(ai_agents, "node_directory", return_value=None),
                        patch.object(self.removal.os, "access", return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        plan = self.plan("codex", npm)
        self.assertEqual(plan.paths, ())
        self.assertIn("npm uninstall -g @openai/codex", plan.manual)
        brew = self.write(self.base / "opt/homebrew/Cellar/codex/1.0/bin/codex")
        plan = self.plan("codex", self.link(self.base / "opt/homebrew/bin/codex", brew))
        self.assertIn("brew uninstall codex", plan.manual)
        cask = self.write(self.base / "opt/homebrew/Caskroom/claude-code/2.0/claude")
        plan = self.plan("claude", self.link(self.base / "opt/homebrew/bin/claude", cask))
        self.assertIn("brew uninstall --cask claude-code", plan.manual)
        system = self.write(self.base / "usr/bin/claude")
        plan = self.plan("claude", system)
        self.assertIn("does not know how Claude was installed", plan.manual)
        # A launcher in the usual place that leads somewhere else is not the installer's either.
        elsewhere = self.write(self.base / "elsewhere/claude")
        plan = self.plan("claude", self.link(self.home / ".local/bin/claude", elsewhere))
        self.assertEqual(plan.paths, ())
        for path in (script, npm, brew, cask, system, elsewhere):
            self.assert_kept(path)
        with self.assertRaises(self.removal.RemovalError):
            self.removal.remove(plan)

    def test_the_built_in_unknown_and_missing_agents_are_refused(self):
        for agent_id, words in (("opencode", "comes with MCU Flasher"), ("nobody", "does not know this assistant")):
            with self.assertRaises(self.removal.RemovalError) as raised:
                self.removal.plan(agent_id)
            self.assertIn(words, str(raised.exception))
        with patch.object(ai_agents, "find_agent", return_value=None), self.assertRaises(self.removal.RemovalError) as raised:
            self.removal.plan("claude")
        self.assertIn("not installed", str(raised.exception))

    def test_only_this_accounts_folders_below_its_own_roots_are_removed(self):
        outside = self.write(self.base / "outside/program")
        for paths in ((self.home,), (self.agents,), (outside,), (self.home / "../outside/program",)):
            plan = self.removal.RemovalPlan("claude", "Claude", tuple(Path(path) for path in paths))
            with self.assertRaises(self.removal.RemovalError, msg=paths):
                self.removal.remove(plan)
        self.assert_kept(outside, self.home, self.agents)
        launcher, _settings, _config = self.claude()
        plan = self.plan("claude", launcher)
        with patch.object(os, "getuid", return_value=os.getuid() + 1), self.assertRaises(self.removal.RemovalError) as raised:
            self.removal.remove(plan)
        self.assertIn("another account", str(raised.exception))
        self.assert_kept(launcher, self.home / ".local/share/claude")

    def test_its_own_programs_are_named_and_closed_first(self):
        import shutil
        import subprocess
        import time
        launcher, settings, _config = self.claude()
        share = self.home / ".local/share/claude"
        # A program inside it, found by its executable, and the launcher's script, found by
        # its command line. Both wait without starting anything else.
        program = share / "tools/sleep"
        program.parent.mkdir(parents=True)
        shutil.copy2(shutil.which("sleep"), program)
        self.write(share / "versions/2.1.0", "#!/bin/sh\ntrap '' TERM\nread line\n")
        plan, children = self.plan("claude", launcher), []
        self.assertEqual(plan.busy, ())
        for command in ([str(program), "30"], [str(launcher)]):
            children.append(subprocess.Popen(command, stdin=subprocess.PIPE))
            self.addCleanup(children[-1].wait)
            self.addCleanup(children[-1].kill)
        other = subprocess.Popen([shutil.which("sleep"), "30"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        deadline = time.monotonic() + 5
        while len(self.removal.running(plan)) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        plan = self.plan("claude", launcher)
        self.assertEqual(len(plan.busy), 2)
        self.assertIn("is running and is closed first", self.removal.describe(plan))
        self.removal.remove(plan)
        self.assertEqual([child.wait(5) is not None for child in children], [True, True])
        self.assertIsNone(other.poll(), "no other program is touched")
        self.assert_gone(launcher, share)
        self.assert_kept(settings)

    def test_windows_layouts_are_recognized(self):
        local = self.base / "Local"
        with patch.object(self.removal, "_windows", return_value=True), \
                patch.dict(os.environ, {"LOCALAPPDATA": str(local), "APPDATA": str(self.base / "Roaming")}):
            claude = self.write(self.home / ".local/bin/claude.exe")
            self.write(self.home / ".local/share/claude/versions/2.1.0.exe")
            self.assertEqual(self.plan("claude", claude).paths, (claude, self.home / ".local/share/claude"))
            codex = self.write(local / "Programs/OpenAI/Codex/bin/codex.exe")
            plan = self.plan("codex", codex)
            self.assertEqual((plan.paths, plan.tidy), ((local / "Programs/OpenAI/Codex",), (local / "Programs/OpenAI",)))
            agy = self.write(local / "agy/bin/agy.exe")
            plan = self.plan("antigravity", agy)
            self.assertEqual((plan.paths, plan.tidy), ((local / "agy/bin",), (local / "agy",)))
            hermes = self.write(local / "hermes/bin/hermes.exe")
            plan = self.plan("hermes", hermes)
            self.assertEqual((plan.paths, plan.everything), ((local / "hermes",), True))
            self.removal.remove(plan)
            self.assert_gone(local / "hermes")
            self.assert_kept(local)
            plan = self.removal.RemovalPlan("hermes", "Hermes", (local,))
            with self.assertRaises(self.removal.RemovalError):
                self.removal.remove(plan)


class UpdatesAreNotExits(unittest.TestCase):
    """An assistant that leaves its screen to update itself, told from one the person ended."""

    def setUp(self):
        from main.core import agent_updates
        self.updates = agent_updates
        self.folder = Path(tempfile.mkdtemp(prefix="mcu-updates-"))
        import shutil
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.program = self.folder / "codex"
        self.program.write_text("old")
        self.now = 1000.0
        self.watch = agent_updates.UpdateWatch(self.program, clock=lambda: self.now, wait=self.pass_time)

    def pass_time(self, seconds):
        self.now += seconds

    def replace(self, seconds_ago=0.0):
        import time
        self.program.unlink()
        self.program.write_text("a newer one")
        for path in (self.program, self.folder):
            os.utime(path, (time.time() - seconds_ago,) * 2)

    def test_the_last_lines_of_an_updater_are_recognized(self):
        for text in ("Updating Codex via `npm install -g @openai/codex`...\r\nchanged 1 package in 9s\r\n\r\n"
                     "\x1b[32m🎉 Update ran successfully! Please restart Codex.\x1b[0m\r\n",
                     "Successfully updated from 2.1.0 to version 2.2.0\n", "✓ Update complete!\n",
                     "Antigravity was updated.", "Please restart claude"):
            self.assertTrue(self.updates.said_update(text), text)
        for text in ("Goodbye!\n", "To continue this session, run codex resume 0199\n", "> update the LED sketch\nDone.",
                     "Update available! 1.0 -> 1.1\n› 2. Skip\n", "Update ran successfully\n" + "line\n" * 40, ""):
            self.assertFalse(self.updates.said_update(text), text)

    def test_a_plain_exit_is_no_update(self):
        self.assertFalse(self.watch.ended("Goodbye!", leftovers=lambda: 0))
        self.assertEqual(self.now, 1000.0, "the list comes back at once")
        self.assertFalse(self.watch.ended("Goodbye!", leftovers=lambda: 1))
        self.assertLess(self.now, 1004.0, "a helper it left behind holds nothing up for long")

    def test_a_program_that_updated_itself_long_before_the_exit_is_no_update(self):
        self.replace(seconds_ago=600)
        self.assertFalse(self.watch.updated("Goodbye!"))
        self.replace()
        self.assertTrue(self.watch.updated("Goodbye!"))

    def test_an_updater_still_at_work_is_waited_for(self):
        waits = []

        def wait(seconds):
            self.now += seconds
            if 1002 <= self.now < 1030 and self.program.exists():
                self.program.unlink()           # The new one is not there yet.
            elif self.now >= 1030 and not self.program.exists():
                self.program.write_text("a newer one")
        self.watch._wait = wait
        self.assertTrue(self.watch.ended("Update installed. Restarting", leftovers=lambda: self.now < 1031,
                                         on_wait=lambda: waits.append(1)))
        self.assertEqual(waits, [1])
        self.assertGreaterEqual(self.now, 1031)
        self.assertTrue(self.program.exists())

    def test_closing_the_workspace_ends_the_wait(self):
        self.assertFalse(self.watch.ended("Update installed", leftovers=lambda: 1, running=lambda: self.now < 1005))

    def test_a_program_that_only_ever_updates_is_not_started_forever(self):
        limit = self.updates.RestartLimit(clock=lambda: self.now)
        self.assertTrue(limit.allow())
        self.pass_time(20)
        self.assertFalse(limit.allow())
        self.pass_time(120)
        self.assertTrue(limit.allow())


class ElevatedSteps(unittest.TestCase):
    """What may run as administrator, and what such a step is given. Nothing here asks for real."""

    @unittest.skipIf(sys.platform == "win32", "how Linux asks")
    def test_only_programs_this_account_cannot_change_are_run(self):
        from src.modules import elevation
        with tempfile.TemporaryDirectory() as folder:
            mine = Path(folder) / "tool"
            mine.write_text("#!/bin/sh\n")
            mine.chmod(0o755)
            with patch.object(elevation, "available", return_value=True), \
                    patch.object(elevation, "trusted", side_effect=lambda path: not str(path).startswith(folder)), \
                    patch.object(elevation.subprocess, "run") as run:
                for command in ([str(mine)], ["chown", "x"]):
                    with self.assertRaises(elevation.ElevationError):
                        elevation.run(command)
                run.assert_not_called()
                run.return_value.returncode = 126
                with self.assertRaises(elevation.ElevationDeclined):
                    elevation.run(["/usr/bin/true"])
                run.return_value.returncode = 3
                self.assertEqual(elevation.run(["/usr/bin/true"]), 3)
                self.assertEqual(run.call_args.args[0], ["/usr/bin/pkexec", "/usr/bin/true"])

    @unittest.skipIf(sys.platform == "win32", "how Linux asks")
    def test_linux_gives_files_back_without_following_links(self):
        from src.modules import elevation
        with patch.object(elevation, "run", return_value=0) as run:
            elevation.reclaim(["/home/x/agent"], [41])
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ["/usr/bin/kill", "-KILL", "41"],
            ["/usr/bin/chown", "-R", "-h", "-P", f"{os.getuid()}:{os.getgid()}", "--", "/home/x/agent"]])

    def test_windows_script_quotes_paths_and_deletes_nothing(self):
        from src.modules.elevation import windows_reclaim_script
        script = windows_reclaim_script([r"C:\Users\O'Neil $(x)\hermes"], [7, 8], "S-1-5-21-1")
        self.assertIn(r"'C:\Users\O''Neil $(x)\hermes'", script)
        self.assertIn("@(7, 8)", script)
        self.assertIn("/SKIPSL", script)
        for word in ("Remove-Item", "rmdir", " del ", "/reset"):
            self.assertNotIn(word, script)


if __name__ == "__main__":
    unittest.main(verbosity=2)
