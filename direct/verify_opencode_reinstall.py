#!/usr/bin/env python3
"""Verify OpenCode's Repair: backup, every uninstall channel, the wipe and the reinstall.

Everything runs in a temporary home with recorded commands: nothing is stopped, removed or installed.
"""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

from src.modules import opencode_reinstall as opencode_repair


class Recorder:
    def __init__(self, replies=None, install=None):
        self.commands, self.replies, self.install = [], replies or {}, install

    def __call__(self, command, on_line, cancelled, timeout=0):
        self.commands.append(list(command))
        if self.install and self.install[0](command):
            self.install[1]()
        for key, reply in self.replies.items():
            if key in " ".join(command):
                return reply
        return 0, []


def tree(home: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class OpenCodeRepair(unittest.TestCase):
    def home(self) -> Path:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def test_linux_backs_up_wipes_every_channel_and_reinstalls(self):
        home = self.home()
        tree(home, {".config/opencode/opencode.json": "{}", ".local/share/opencode/auth.json": "keys",
                    ".local/share/opencode/opencode.db": "sessions", ".local/state/opencode/x": "",
                    ".cache/opencode/y": "", ".opencode/bin/opencode": "old", ".local/bin/opencode": "old",
                    ".bashrc": "alias ll='ls -l'\n# opencode\nexport PATH=/home/me/.opencode/bin:$PATH\nexport A=1\n",
                    "Apps/OpenCode-1.0.AppImage": ""})

        def reinstall():
            tree(home, {".opencode/bin/opencode": "new"})
        run = Recorder({"npm ls -g opencode-ai": (0, []), "npm ls -g @opencode/cli": (1, []),
                        "dpkg-query": (0, ["bash\n", "opencode-desktop\n"])},
                       install=(lambda command: command[:2] == ["bash", "-c"], reinstall))
        tools = {"npm": "/usr/bin/npm", "curl": "/usr/bin/curl", "dpkg-query": "/usr/bin/dpkg-query"}
        from src.modules import elevation
        with patch.object(elevation, "run", side_effect=elevation.ElevationDeclined("no")) as elevated:
            result = opencode_repair.repair(home=home, environ={}, windows=False, which=tools.get, run=run)
        self.assertEqual(elevated.call_args_list[0].args[0], ["/usr/bin/apt-get", "purge", "-y", "opencode-desktop"])
        self.assertEqual((result.backup / "auth.json").read_text(), "keys")
        self.assertTrue((result.backup / "config" / "opencode.json").is_file())
        for gone in (".config/opencode", ".local/share/opencode", ".local/state/opencode", ".cache/opencode",
                     ".local/bin/opencode"):
            self.assertFalse((home / gone).exists(), gone)
        self.assertEqual((home / ".opencode/bin/opencode").read_text(), "new", "installed again")
        self.assertEqual(result.executable, str(home / ".opencode/bin/opencode"))
        self.assertEqual((home / ".bashrc").read_text(), "alias ll='ls -l'\nexport A=1\n")
        self.assertIn("# opencode", (home / ".bashrc.bak").read_text())
        self.assertIn(["pkill", "-x", "opencode"], run.commands)
        self.assertIn(["/usr/bin/npm", "uninstall", "-g", "opencode-ai"], run.commands)
        self.assertNotIn(["/usr/bin/npm", "uninstall", "-g", "@opencode/cli"], run.commands)
        self.assertEqual(run.commands[-1], ["bash", "-c", opencode_repair.LINUX_INSTALL])
        self.assertTrue(any("sudo apt-get purge -y opencode-desktop" in note for note in result.notes),
                        "a declined password prompt leaves the step to the person")
        self.assertTrue(any("AppImage" in note for note in result.notes))
        self.assertFalse(any("sudo" in " ".join(command) for command in run.commands))

    def test_windows_order_and_a_failed_reinstall_names_the_backup(self):
        home = self.home()
        tree(home, {".config/opencode/opencode.json": "{}", ".local/share/opencode/auth.json": "keys",
                    "AppData/Roaming/ai.opencode.desktop/z": ""})
        environ = {"APPDATA": str(home / "AppData/Roaming"), "LOCALAPPDATA": str(home / "AppData/Local")}
        run = Recorder({"winget install": (3, ["No package found"]), "npm ls -g opencode-ai": (0, [])})
        tools = {"winget": "winget", "npm": "npm"}
        with self.assertRaises(opencode_repair.RepairError) as caught:
            opencode_repair.repair(home=home, environ=environ, windows=True, which=tools.get, run=run)
        message = str(caught.exception)
        self.assertIn("could not install it again (exit 3)", message)
        self.assertIn("opencode-backup-", message)
        names = [" ".join(command) for command in run.commands]
        self.assertEqual(names[:2], ["taskkill /F /T /IM opencode.exe", "taskkill /F /T /IM opencode-desktop.exe"])
        self.assertLess(names.index("winget uninstall -e --id SST.opencode --disable-interactivity"),
                        names.index("npm uninstall -g opencode-ai"))
        self.assertEqual(names[-1], "winget install -e --id SST.opencode --disable-interactivity")
        self.assertFalse((home / "AppData/Roaming/ai.opencode.desktop").exists())
        self.assertFalse((home / ".local/share/opencode").exists())
        backups = list(home.glob("opencode-backup-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "auth.json").read_text(), "keys")

    def test_without_winget_it_says_how_to_finish(self):
        home = self.home()
        with self.assertRaises(opencode_repair.RepairError) as caught:
            opencode_repair.repair(home=home, environ={}, windows=True, which=lambda _name: None, run=Recorder())
        self.assertIn("winget is not on this computer", str(caught.exception))

    def test_a_backup_never_overwrites_an_earlier_one(self):
        home = self.home()
        first = opencode_repair.backup(home, {}, windows=False, now=0)
        second = opencode_repair.backup(home, {}, windows=False, now=0)
        self.assertNotEqual(first, second)

    def test_path_lines_only_the_installers(self):
        text = "# opencode\nexport PATH=$HOME/.opencode/bin:$PATH\n# opencode notes stay\nexport B=2\n"
        self.assertEqual(opencode_repair.strip_path_lines(text), "# opencode notes stay\nexport B=2\n")

    def test_the_app_finds_a_winget_copy_before_path_is_refreshed(self):
        source = (ROOT / "src/modules/opencode_npm.py").read_text(encoding="utf-8")
        self.assertIn('"Microsoft" / "WinGet" / "Links" / "opencode.exe"', source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
