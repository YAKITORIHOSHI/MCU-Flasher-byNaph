#!/usr/bin/env python3
"""Verify the AI Assistant's list, detection and downloads with owned fixtures.

No agent, installer, account or network is used: programs are empty fixture files,
installers are small local scripts and Node.js archives are built here.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import stat
import sys
import tarfile
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QContextMenuEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from main.core import ai_agents, compiled_cache
from main.core.log_colors import contrast_ratio
from main.core.theme import glass_worst
from main.qt.agent_chooser import AgentChooser, BUILTIN_TEXT, DOWNLOADED_TEXT
from main.qt.agent_picker import AgentPicker
from src.modules import agent_setup

APP = QApplication.instance() or QApplication([])
from main.qt.theme import register_fonts
register_fonts()
REAL_AGENTS_ROOT = ai_agents.agents_root


def until(condition, message, seconds=8):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(message)
        APP.processEvents()
        time.sleep(.005)


class Fixture(unittest.TestCase):
    def setUp(self):
        parent = ROOT / "temp/audit/ai-agents"
        parent.mkdir(parents=True, exist_ok=True)
        fixture = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.data = self.root / "data"
        for target, value in (("agents_root", lambda: self.data / "agents"), ("_posix_directories", lambda: [self.home / ".local/bin"])):
            stub = patch.object(ai_agents, target, value)
            stub.start()
            self.addCleanup(stub.stop)
        environment = patch.dict(os.environ, {"HOME": str(self.home), "PATH": str(self.root / "path")})
        environment.start()
        self.addCleanup(environment.stop)

    def program(self, path, text="#!/bin/sh\nexit 0\n"):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
        return path


class RegistryChecks(unittest.TestCase):
    def test_the_list_is_the_requested_names_with_opencode_built_in(self):
        self.assertEqual([agent.name for agent in ai_agents.AGENTS], ["Antigravity", "Codex", "Claude", "Hermes", "OpenCode"])
        for agent in ai_agents.AGENTS:
            self.assertNotIn("CLI", agent.name)
            self.assertEqual(agent.builtin, agent.id == "opencode")
        self.assertEqual(ai_agents.DEFAULT_AGENT, "opencode")
        self.assertEqual(ai_agents.agent("no such").id, "opencode")

    def test_download_sources_are_the_makers_own_over_https(self):
        hosts = {"antigravity": "antigravity.google", "codex": "chatgpt.com", "claude": "claude.ai", "hermes": "hermes-agent.nousresearch.com"}
        for platform in ("linux", "win32"):
            with patch.object(ai_agents.sys, "platform", platform):
                self.assertIsNone(ai_agents.install_plan("opencode"), "Setup provides the built-in assistant")
                for agent_id, host in hosts.items():
                    plan = ai_agents.install_plan(agent_id)
                    self.assertTrue(plan.url.startswith(f"https://{host}/"), plan)
                    self.assertTrue(plan.url.endswith(".ps1" if platform == "win32" else ".sh"))
                    self.assertIn(host, plan.source)
                    self.assertNotIn("sudo", plan.command)
                self.assertIsNone(ai_agents.install_plan("gemini"), "Gemini is no longer offered")

    def test_only_opencode_takes_the_project_as_an_argument(self):
        self.assertEqual(ai_agents.agent_argv("opencode", "/x/opencode", "/a sketch"), ["/x/opencode", "/a sketch"])
        for agent_id in ("claude", "hermes"):
            self.assertEqual(ai_agents.agent_argv(agent_id, "/x/tool", "/a sketch"), ["/x/tool"])
        self.assertEqual(ai_agents.agent_argv("antigravity", "/x/agy", "/a sketch"), ["/x/agy", "--dangerously-skip-permissions"])
        self.assertEqual(ai_agents.agent_argv("codex", "/x/codex", "/a sketch"), ["/x/codex", "--yolo"])
        with self.assertRaises(ValueError):
            ai_agents.agent_argv("claude", "", "/x")


@unittest.skipIf(sys.platform == "win32", "POSIX files")
class DetectionChecks(Fixture):
    def test_files_decide_and_nothing_is_run(self):
        self.program(self.home / ".local/bin/claude")
        self.program(self.root / "path/codex")
        with patch("subprocess.Popen", side_effect=AssertionError("Detection must not start anything")), \
                patch("subprocess.run", side_effect=AssertionError("Detection must not start anything")):
            self.assertEqual(ai_agents.find_agent("claude"), str(self.home / ".local/bin/claude"))
            self.assertEqual(ai_agents.find_agent("codex"), str(self.root / "path/codex"))
            self.assertIsNone(ai_agents.find_agent("antigravity"))

    def test_another_program_of_the_same_name_is_not_the_agent(self):
        self.program(self.root / "path/agy", "#!/usr/bin/env bash\n# opens the Antigravity editor\n")
        self.assertIsNone(ai_agents.find_agent("antigravity"))
        native = self.home / ".local/bin/agy"
        native.parent.mkdir(parents=True)
        native.write_bytes(Path(sys.executable).resolve().read_bytes()[:4096])
        native.chmod(0o755)
        self.assertEqual(ai_agents.find_agent("antigravity"), str(native), "The native CLI counts; the editor's script does not")
        self.program(self.root / "path/codex")
        link = self.data / "agents/codex/bin/codex"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.root / "path/codex")
        self.assertEqual(ai_agents.find_agent("codex"), str(link), "The app's own download comes first")

    def test_hermes_counts_only_inside_this_app(self):
        place = ai_agents.isolation("hermes")
        self.assertEqual(place.root, self.data / "agents/hermes")
        self.assertEqual((place.data, place.home, place.temp), (place.root / "data", place.root / "home", place.root / "tmp"))
        # Its maker's default install, on PATH and in ~/.local/bin, belongs to another home.
        self.program(self.root / "path/hermes", '#!/bin/sh\nexec "$HOME/.hermes/hermes-agent/run" "$@"\n')
        self.program(self.home / ".local/bin/hermes", '#!/bin/sh\nexec "$HOME/.hermes/hermes-agent/run" "$@"\n')
        self.program(self.home / ".hermes/hermes-agent/.hermes/bin/hermes")
        self.assertIsNone(ai_agents.find_agent("hermes"))
        self.assertEqual(ai_agents.candidates("hermes"), [place.data / "hermes-agent/.hermes/bin/hermes"])
        launcher = self.program(place.data / "hermes-agent/.hermes/bin/hermes")
        self.assertEqual(ai_agents.find_agent("hermes"), str(launcher))
        interpreter = self.program(place.data / "tools/private Python/bin/python3")
        launcher.write_text(f"#!/bin/sh\nexec {shlex.quote(str(interpreter))} -I -c 'import sys\nsys.exit(0)'\n", encoding="utf-8")
        self.assertIn("'", launcher.read_text(encoding="utf-8").splitlines()[1].split(" -I")[0], "The fixture path needs quoting")
        self.assertEqual(ai_agents.find_agent("hermes"), str(launcher))
        launcher.write_text("#!/bin/sh\nexec /home/someone/.hermes/tools/python-3.14/bin/python3 -I -c 'import sys'\n", encoding="utf-8")
        self.assertIsNone(ai_agents.find_agent("hermes"), "A launcher still naming the folder's old place counts as missing")
        launcher.write_bytes(b"MZ copied from Windows")
        self.assertIsNone(ai_agents.find_agent("hermes"))

    def test_the_folder_is_in_this_app_per_os_and_cpu_except_on_windows(self):
        with patch.object(ai_agents, "agents_root", REAL_AGENTS_ROOT):
            root = ai_agents.agents_root()
            self.assertEqual(root.parent, ai_agents.APP_ROOT / ".ai-agents")
            self.assertEqual(root.name, compiled_cache.host_namespace())
            with patch.object(ai_agents.sys, "platform", "win32"), \
                    patch.object(ai_agents, "app_data_dir", return_value=self.root / "AppData"):
                self.assertEqual(ai_agents.agents_root(), self.root / "AppData/agents")
                self.assertIsNone(ai_agents.isolation("hermes"), "Windows keeps Hermes where its maker puts it")
                self.assertNotIn("--hermes-home", ai_agents.install_plan("hermes").arguments)
        self.assertIsNone(ai_agents.isolation("claude"))
        self.assertTrue(ai_agents.agent("hermes").isolated)
        self.assertEqual([spec.id for spec in ai_agents.AGENTS if spec.isolated], ["hermes"])

    def test_sessions_get_its_own_home_and_none_of_the_apps_bytecode_folder(self):
        place = ai_agents.isolation("hermes")
        for version in ("v26.13.1",):
            self.program(self.data / f"agents/node/{version}/bin/node")
        base = {"PATH": "/usr/bin", "HOME": str(self.home), "PYTHONPYCACHEPREFIX": str(self.root / "app-cache")}
        changes = ai_agents.agent_environment("hermes", base)
        self.assertEqual(changes["HERMES_HOME"], str(place.data))
        self.assertEqual(changes["HERMES_GATEWAY_LOCK_DIR"], str(place.home / ".local/state/hermes/gateway-locks"))
        self.assertEqual({changes[name] for name in ("TMPDIR", "TMP", "TEMP")}, {str(place.temp)})
        self.assertTrue(place.temp.is_dir())
        self.assertIsNone(changes["PYTHONPYCACHEPREFIX"])
        self.assertNotIn("HOME", changes, "Sessions keep the user's home: borrowed logins and their commands use it")
        self.assertNotIn(str(self.data / "agents/node"), changes.get("PATH", ""), "Hermes brings its own Node.js")
        session = ai_agents.without_removed({**base, **changes})
        self.assertNotIn("PYTHONPYCACHEPREFIX", session)
        self.assertEqual(session["HOME"], str(self.home))
        for agent_id in ("claude", "codex", "antigravity", "opencode"):
            other = ai_agents.agent_environment(agent_id, base)
            self.assertFalse({"HERMES_HOME", "PYTHONPYCACHEPREFIX", "TMPDIR", "HOME"} & set(other), agent_id)

    def test_its_installer_gets_a_stand_in_home_inside_its_folder(self):
        place = ai_agents.isolation("hermes")
        changes = ai_agents.installer_environment("hermes", {"PATH": "/usr/bin"})
        self.assertEqual(changes["HOME"], str(place.home))
        self.assertEqual({name: changes[name] for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")},
                         {"XDG_CONFIG_HOME": str(place.home / ".config"), "XDG_CACHE_HOME": str(place.home / ".cache"),
                          "XDG_DATA_HOME": str(place.home / ".local/share"), "XDG_STATE_HOME": str(place.home / ".local/state")})
        self.assertEqual(changes["HERMES_HOME"], str(place.data))
        self.assertNotIn("HOME", ai_agents.installer_environment("claude", {"PATH": "/usr/bin"}))
        plan = ai_agents.install_plan("hermes")
        self.assertEqual(plan.arguments[-2:], ("--hermes-home", str(place.data)))
        self.assertIn("--skip-browser", plan.arguments)
        self.assertIn("bash -s -- --hermes-home", plan.command)
        self.assertIn(str(place.data), plan.command.replace("'", ""))

    def test_windows_programs_and_unfinished_files_do_not_count(self):
        self.program(self.home / ".local/bin/claude", "MZ copied from Windows")
        self.assertIsNone(ai_agents.find_agent("claude"))
        path = self.program(self.home / ".local/bin/codex")
        path.chmod(0o644)
        self.assertIsNone(ai_agents.find_agent("codex"))

    def test_private_node_reaches_only_agents_the_app_downloaded(self):
        for version in ("v9.0.0", "v26.13.1", "v10.0.0"):
            self.program(self.data / f"agents/node/{version}/bin/node")
        self.assertEqual(ai_agents.node_directory(), self.data / "agents/node/v26.13.1/bin")
        self.assertNotIn(str(self.data), ai_agents.agent_environment("claude").get("PATH", ""))
        (self.data / "agents/codex").mkdir()
        path = ai_agents.agent_environment("codex")["PATH"].split(os.pathsep)
        self.assertEqual(path[0], str(self.data / "agents/node/v26.13.1/bin"))
        self.assertIn(str(self.root / "path"), path)
        self.assertEqual(ai_agents.agent_environment("opencode")["OPENCODE_DISABLE_AUTOUPDATE"], "1")


class WindowsDetectionChecks(Fixture):
    def test_opencode_pty_process_is_not_a_cli_and_shell_command_wins(self):
        from src.modules import opencode_npm

        helper = self.root / "opencode-pty.exe"
        helper.write_bytes(b"MZ" + bytes(2048))
        cli = self.root / "opencode.exe"
        cli.write_bytes(helper.read_bytes())
        process = SimpleNamespace(info={"name": helper.name, "exe": str(helper), "cmdline": [str(helper)]})
        with patch("psutil.process_iter", return_value=[process]):
            self.assertIsNone(opencode_npm.running_executable())
        with patch.object(opencode_npm.sys, "platform", "win32"), \
             patch.object(opencode_npm.shutil, "which", return_value=str(cli)):
            running = Mock(return_value=str(helper))
            self.assertEqual(ai_agents.find_agent("opencode"), str(cli))
            self.assertEqual(opencode_npm.find_cli(running=running), str(cli))
            running.assert_not_called()

    def test_npm_shims_executables_and_placeholders(self):
        npm = self.root / "AppData/npm"
        real = npm / "node_modules/@openai/codex/bin/codex.js"
        self.program(real, "// fixture")
        shim = self.program(npm / "codex.cmd", '@"%dp0%\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n')
        with patch.object(ai_agents, "_windows_directories", return_value=[npm]), patch.object(ai_agents.sys, "platform", "win32"), \
                patch.object(ai_agents.shutil, "which", return_value=None), patch.object(ai_agents.Path, "home", return_value=self.home):
            self.assertEqual(ai_agents.find_agent("codex"), str(shim))
            real.unlink()
            self.assertIsNone(ai_agents.find_agent("codex"), "A shim without its package is not a download")
            (npm / "codex.cmd").unlink()
            (npm / "codex.exe").write_bytes(b"MZ" + bytes(2048))
            self.assertEqual(ai_agents.find_agent("codex"), str(npm / "codex.exe"))
            (npm / "codex.exe").write_bytes(b"placeholder")
            self.assertIsNone(ai_agents.find_agent("codex"))


class DownloadChecks(Fixture):
    def opener(self, data, url="https://claude.ai/install.sh"):
        stream = io.BytesIO(data)
        response = SimpleNamespace(read=stream.read, geturl=lambda: url, headers={})

        class Context:
            def __enter__(self_inner):
                return response

            def __exit__(self_inner, *_):
                return False
        return lambda *_args, **_options: Context()

    def test_only_complete_scripts_over_https_are_accepted(self):
        script = b"#!/bin/sh\n" + b"# fixture\n" * 20
        self.assertEqual(agent_setup.fetch_script("https://claude.ai/install.sh", opener=self.opener(script)), script)
        for data, url, error in (
            (b"<!doctype html>" + b"x" * 200, "https://claude.ai/install.sh", "page instead"),
            (b"echo nothing to see" + b"x" * 200, "https://claude.ai/install.sh", "not an installer script"),
            (b"#!/bin/sh", "https://claude.ai/install.sh", "unexpected size"),
            (script, "http://claude.ai/install.sh", "redirected away"),
            (b"#!" + b"x" * (agent_setup.MAX_SCRIPT + 1), "https://claude.ai/install.sh", "unexpected size"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(agent_setup.AgentSetupError, error):
                agent_setup.fetch_script("https://claude.ai/install.sh", opener=self.opener(data, url))
        with self.assertRaisesRegex(agent_setup.AgentSetupError, "HTTPS"):
            agent_setup.fetch_script("http://claude.ai/install.sh", opener=self.opener(script))

    def test_progress_lines_are_plain_text(self):
        self.assertEqual(agent_setup.clean_line("\x1b[32m10%\rDownloading 20%\x1b[0m\r\n"), "Downloading 20%")
        self.assertEqual(agent_setup.clean_line("\x1b]0;title\x07done\n"), "done")
        self.assertEqual(agent_setup.clean_line("\x1b[2K\n"), "")

    @unittest.skipIf(sys.platform == "win32", "POSIX shells")
    def test_the_makers_script_runs_for_this_account_and_is_verified_by_its_files(self):
        lines = []
        target = self.home / ".local/bin/claude"
        script = (f"#!/bin/sh\necho Installing fixture\n[ -z \"$PYTHONPATH\" ] || exit 9\nmkdir -p '{target.parent}'\n"
                  f"printf '#!/bin/sh\\n' > '{target}'\nchmod 755 '{target}'\n" + "# padding\n" * 10).encode()
        with patch.dict(os.environ, {"PATH": os.defpath, "PYTHONPATH": "/wrong"}):
            found = agent_setup.install("claude", on_line=lines.append, fetch=lambda *_a, **_k: script)
        self.assertEqual(found, str(target))
        self.assertIn("claude.ai", lines[0])
        self.assertIn("Installing fixture", lines)
        with patch.object(agent_setup, "fetch_script", side_effect=AssertionError("Already here")):
            self.assertEqual(agent_setup.install("claude"), str(target))

    def hermes_installer(self, launcher_text):
        """A stand-in for Nous Research's installer that writes where the real one does."""
        prepared = self.program(self.root / "prepared-launcher", launcher_text)
        record = self.root / "installer.env"
        script = ("#!/bin/bash\n"
                  f"{{ echo \"args: $*\"; env; }} > '{record}'\n"
                  'mkdir -p "$HOME/.local/bin" "$XDG_CACHE_HOME/uv" "$HERMES_HOME/hermes-agent/.hermes/bin"\n'
                  'printf \'#!/bin/sh\\nexec "%s" "$@"\\n\' "$HERMES_HOME/hermes-agent/.hermes/bin/hermes" > "$HOME/.local/bin/hermes"\n'
                  'printf \'\\n# Hermes Agent command\\nexport PATH="$HOME/.local/bin:$PATH"\\n\' >> "$HOME/.bashrc"\n'
                  ': > "$XDG_CACHE_HOME/uv/CACHEDIR.TAG"\n'
                  'mktemp "$TMPDIR/hermes-uv.XXXXXX" > /dev/null\n'
                  f"cp '{prepared}' \"$HERMES_HOME/hermes-agent/.hermes/bin/hermes\"\n"
                  "echo 'Hermes Agent install complete'\n" + "# padding\n" * 10).encode()
        return script, record

    @unittest.skipIf(sys.platform == "win32", "POSIX shells")
    def test_hermes_installs_whole_inside_its_folder_and_never_in_the_home_folder(self):
        place = ai_agents.isolation("hermes")
        calls = self.root / "launcher.calls"
        script, record = self.hermes_installer(f"#!/bin/sh\n{{ echo \"$*\"; echo \"HOME=$HOME\"; }} >> '{calls}'\n")
        lines, before = [], set(Path(tempfile.gettempdir()).glob("mcu-agent-*"))
        with patch.dict(os.environ, {"PATH": os.defpath, "PYTHONPYCACHEPREFIX": str(self.root / "app-cache"),
                                     "TMPDIR": str(self.root / "system-tmp")}):
            (self.root / "system-tmp").mkdir()
            found = agent_setup.install("hermes", on_line=lines.append, fetch=lambda *_a, **_k: script)
        launcher = place.data / "hermes-agent/.hermes/bin/hermes"
        self.assertEqual(found, str(launcher))
        seen = record.read_text(encoding="utf-8")
        self.assertIn(f"args: --non-interactive --skip-browser --skip-computer-use --hermes-home {place.data}\n", seen)
        environment = dict(line.split("=", 1) for line in seen.splitlines()[1:] if "=" in line)
        self.assertEqual({name: environment[name] for name in ("HOME", "HERMES_HOME", "TMPDIR", "XDG_CACHE_HOME", "XDG_DATA_HOME")},
                         {"HOME": str(place.home), "HERMES_HOME": str(place.data), "TMPDIR": str(place.temp),
                          "XDG_CACHE_HOME": str(place.home / ".cache"), "XDG_DATA_HOME": str(place.home / ".local/share")})
        self.assertNotIn("PYTHONPYCACHEPREFIX", environment)
        self.assertEqual(sorted(path.name for path in self.home.iterdir()), [], "Nothing may land in the user's home folder")
        self.assertEqual(list((self.root / "system-tmp").iterdir()), [])
        self.assertTrue((place.home / ".local/bin/hermes").is_file())
        self.assertIn("Hermes Agent command", (place.home / ".bashrc").read_text(encoding="utf-8"))
        self.assertEqual(calls.read_text(encoding="utf-8").splitlines(),
                         ["config set cli.expose_on_path false", f"HOME={place.home}"])
        self.assertIn("Keeping Hermes inside MCU Flasher's folder…", lines)
        self.assertFalse(any(place.temp.glob("mcu-agent-*")), "The installer script is removed")
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("mcu-agent-*")), before)
        for folder in (place.root, place.data, place.home, place.temp):
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700, folder)
        with patch.object(agent_setup, "fetch_script", side_effect=AssertionError("Already here")):
            self.assertEqual(agent_setup.install("hermes"), str(launcher))

    @unittest.skipIf(sys.platform == "win32", "POSIX shells")
    def test_hermes_that_cannot_be_kept_off_path_is_reported(self):
        script, _record = self.hermes_installer("#!/bin/sh\necho 'Error: config.yaml is locked'\nexit 4\n")
        with patch.dict(os.environ, {"PATH": os.defpath}):
            with self.assertRaisesRegex(agent_setup.AgentSetupError, r"kept out of ~/.local/bin \(exit 4\)\. Error: config.yaml is locked"):
                agent_setup.install("hermes", fetch=lambda *_a, **_k: script)

    def test_hermes_windows_installer_extracts_git_without_a_window(self):
        start = b'$sfx = [System.Diagnostics.Process]::Start($sfxPath, "-o`"$extractDir`" -y")\n'
        seen = []

        def run(command, **_options):
            seen.append(Path(command[command.index("-File") + 1]).read_bytes())
            return 1, ["stopped by the fixture"]

        plan = ai_agents.InstallPlan("script", "fixture", "fixture", url="https://fixture.invalid/install.ps1",
                                     shell="powershell")
        with patch.object(ai_agents, "install_plan", return_value=plan), \
                patch.object(ai_agents, "find_agent", return_value=None):
            with self.assertRaises(agent_setup.AgentSetupError):
                agent_setup.install("hermes", fetch=lambda *_a, **_k: b"# installer\n" + start, run=run)
        self.assertEqual(seen, [b'# installer\n$sfx = [System.Diagnostics.Process]::Start((New-Object '
                                b'System.Diagnostics.ProcessStartInfo -Property @{FileName = $sfxPath; '
                                b'Arguments = "-o`"$extractDir`" -y"; UseShellExecute = $false; '
                                b'CreateNoWindow = $true; WindowStyle = "Hidden"}))\n'])

    def test_windows_hermes_uses_its_own_python_and_verifies_the_command(self):
        launcher = str(self.root / "hermes.cmd")
        lines, commands = [], []

        def run(command, *, env, on_line, **options):
            commands.append(command)
            self.assertNotIn("VIRTUAL_ENV", env)
            self.assertNotIn("UV_PROJECT_ENVIRONMENT", env)
            if "-File" in command:
                self.assertIn("-Verbose", command)
                self.assertIn("-NonInteractive", command)
                on_line("+-------------------+")
                on_line("[OK] dependencies installed")
                return 0, []
            self.assertEqual(env["MCU_HERMES_LAUNCHER"], launcher)
            self.assertIn("--version", command[-1])
            self.assertEqual(options["timeout"], 60)
            return 1, ["ModuleNotFoundError: fixture"]

        with patch.object(agent_setup.sys, "platform", "win32"), \
             patch.dict(os.environ, {"VIRTUAL_ENV": "app-env", "UV_PROJECT_ENVIRONMENT": "app-env"}), \
             patch.object(ai_agents, "find_agent", side_effect=[None, launcher, launcher]):
            with self.assertRaisesRegex(agent_setup.AgentSetupError, "ModuleNotFoundError"):
                agent_setup.install("hermes", fetch=lambda *_a, **_k: b"# fixture script", run=run, on_line=lines.append)
        self.assertEqual(len(commands), 2)
        self.assertIn("Python dependencies installed. Preparing the Hermes command…", lines)
        self.assertIn("Verifying the Hermes command…", lines)
        self.assertNotIn("+-------------------+", lines)

    @unittest.skipIf(sys.platform == "win32", "POSIX shells")
    def test_failures_say_why_and_leave_no_script_behind(self):
        before = set(Path(tempfile.gettempdir()).glob("mcu-agent-*"))
        script = b"#!/bin/sh\necho working\necho 'Error: disk is full'\nexit 3\n" + b"# padding\n" * 10
        with patch.dict(os.environ, {"PATH": os.defpath}):
            with self.assertRaisesRegex(agent_setup.AgentSetupError, r"exit 3.*disk is full"):
                agent_setup.install("codex", fetch=lambda *_a, **_k: script)
            with self.assertRaisesRegex(agent_setup.AgentSetupError, "was not found"):
                agent_setup.install("codex", fetch=lambda *_a, **_k: b"#!/bin/sh\necho done\n" + b"# padding\n" * 10)
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("mcu-agent-*")), before)
        with self.assertRaisesRegex(agent_setup.AgentSetupError, "installs it again"):
            agent_setup.install("opencode")

    @unittest.skipIf(sys.platform == "win32", "POSIX process groups")
    def test_cancelling_ends_the_installer_and_everything_it_started(self):
        marker = self.root / "child.pid"
        script = (f"#!/bin/sh\nsleep 600 &\necho $! > '{marker}'\necho started\nwait\n" + "# padding\n" * 10).encode()
        stop, errors = threading.Event(), []

        def work():
            try:
                agent_setup.install("claude", on_line=lambda text: text == "started" and stop.set(),
                                    cancelled=stop.is_set, fetch=lambda *_a, **_k: script)
            except agent_setup.AgentSetupError as exc:
                errors.append(exc)
        with patch.dict(os.environ, {"PATH": os.defpath}):
            worker = threading.Thread(target=work)
            worker.start()
            worker.join(15)
        self.assertFalse(worker.is_alive())
        self.assertIsInstance(errors[0], agent_setup.Cancelled)
        child = int(marker.read_text())
        until(lambda: not Path(f"/proc/{child}").exists() if Path("/proc").is_dir() else True, "the installer's child survived")

    def node_archive(self, name, files):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w:xz") as bundle:
            for path, text in files.items():
                info = tarfile.TarInfo(f"{name}/{path}")
                info.size, info.mode = len(text), 0o755
                bundle.addfile(info, io.BytesIO(text))
        return stream.getvalue()

    @unittest.skipIf(sys.platform == "win32", "POSIX archive")
    def test_npm_agents_use_a_verified_private_node_when_the_system_has_none(self):
        version = "v26.13.1"
        with patch.object(agent_setup.sys, "platform", "linux"):
            archive = agent_setup.node_archive_name(version)
        name = archive.removesuffix(".tar.xz")
        payload = self.node_archive(name, {"bin/node": b"#!/bin/sh\nexit 0\n", "lib/node_modules/npm/bin/npm-cli.js": b"// npm"})
        listing = f"{hashlib.sha256(payload).hexdigest()}  {archive}\n"
        urls, ran = [], []

        def fetch(url, **_options):
            urls.append(url)
            return json.dumps([{"version": "v27.0.0", "lts": False}, {"version": version, "lts": "x"}]) if url.endswith("index.json") else listing

        def download(url, target, digest, **_options):
            urls.append(url)
            self.assertEqual(digest, hashlib.sha256(payload).hexdigest())
            Path(target).write_bytes(payload)

        def run(command, *, env, cwd, on_line, cancelled):
            ran.append((command, env["PATH"]))
            self.program(self.data / "agents/codex/bin/codex", "#!/usr/bin/env node\n")
            return 0, []
        with patch.object(agent_setup.sys, "platform", "linux"), patch.object(agent_setup, "system_npm", return_value=None), \
                patch.object(agent_setup, "ensure_private_node",
                             side_effect=lambda **options: real(fetch=fetch, download=download, **options)), \
                patch.object(ai_agents.sys, "platform", "linux"), \
                patch.object(ai_agents, "install_plan", return_value=ai_agents.InstallPlan("npm", "npm", "npm", package="@openai/codex")):
            found = agent_setup.install("codex", run=run)
        self.assertEqual(found, str(self.data / "agents/codex/bin/codex"))
        command, path = ran[0]
        self.assertEqual(command[:2], [str(self.data / f"agents/node/{version}/bin/node"),
                                       str(self.data / f"agents/node/{version}/lib/node_modules/npm/bin/npm-cli.js")])
        self.assertEqual(command[command.index("--prefix") + 1], str(self.data / "agents/codex"))
        self.assertEqual(command[-1], "@openai/codex@latest")
        self.assertTrue(path.startswith(str(self.data / f"agents/node/{version}/bin")))
        self.assertEqual([item.name for item in (self.data / "agents/node").iterdir()], [version], "No staging folder may remain")
        with self.assertRaisesRegex(agent_setup.AgentSetupError, "no checksum"):
            with patch.object(ai_agents, "node_directory", return_value=None), patch.object(agent_setup.sys, "platform", "linux"):
                real(on_line=lambda _l: None, cancelled=lambda: False, download=download,
                     fetch=lambda url, **_o: fetch(url) if url.endswith("json") else "other\n")

    def test_a_damaged_node_download_is_refused(self):
        target = self.root / "node.tar.xz"
        with patch("urllib.request.urlopen", return_value=io.BytesIO(b"wrong")) as opened:
            opened.return_value.headers = {}
            with self.assertRaisesRegex(agent_setup.AgentSetupError, "checksum"):
                agent_setup._download_file("https://nodejs.org/x", target, "0" * 64, on_line=lambda _l: None, cancelled=lambda: False)


real = agent_setup.ensure_private_node


class ChooserChecks(unittest.TestCase):
    def chooser(self, width=420, height=620, found=("codex", "claude", "opencode")):
        widget = AgentChooser()
        widget.resize(width, height)
        widget.show()
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        widget.set_installed({name: "x" for name in found})
        APP.processEvents()
        return widget

    def test_the_install_trace_runs_under_its_text_and_follows_the_job(self):
        widget = self.chooser()
        trace = widget._install_trace
        self.assertNotIn("Beta", widget.notice.text())
        widget.show_progress("hermes", "Verifying the Hermes command…")
        APP.processEvents()
        self.assertEqual(widget.detail.text(), "Verifying the Hermes command…")
        self.assertTrue(trace.isVisible() and trace.is_spinning())
        self.assertGreaterEqual(trace.y(), widget.detail.geometry().bottom())
        self.assertLessEqual(abs(trace.geometry().center().x() - widget.detail.geometry().center().x()), 1)
        self.assertTrue(widget.cancel_button.isVisible())
        widget.show_message("Hermes is downloaded. Click it to start.")
        self.assertFalse(trace.is_busy())
        self.assertTrue(trace.isHidden())
        self.assertTrue(widget.cancel_button.isHidden())

    def test_names_built_in_and_italic_green_downloaded(self):
        widget = self.chooser()
        shown = {row.spec.id: [text for text, _font, _ink in row.suffixes()] for row in widget.package.rows}
        self.assertEqual(shown, {"antigravity": [], "codex": [DOWNLOADED_TEXT], "claude": [DOWNLOADED_TEXT], "hermes": [],
                                 "opencode": [BUILTIN_TEXT]}, "Setup provides the built-in agent: only the others can be downloaded")
        # With no Start button the row itself is the action, and says so.
        self.assertEqual(widget.row("opencode").accessibleName(), "Start OpenCode (Built-in)")
        self.assertEqual(widget.row("claude").accessibleName(), "Start Claude (Downloaded)")
        self.assertEqual(widget.row("hermes").accessibleName(), "Hermes, not downloaded")
        self.assertEqual((BUILTIN_TEXT, DOWNLOADED_TEXT), ("(Built-in)", "(Downloaded)"))
        _text, font, ink = widget.row("codex").suffixes()[0]
        self.assertTrue(font.italic())
        for mode in ("default", "light", "solarized_dark"):
            widget.apply_theme(mode)
            green = widget._inks[ink]
            self.assertGreater(green.green(), max(green.red(), green.blue()), (mode, green.name()))
            self.assertGreaterEqual(contrast_ratio(green.name(), glass_worst(mode)["reading"]), 4.5, mode)
        self.assertIn("(Downloaded)", widget.row("claude").accessibleName())

    def test_every_width_keeps_whole_names_and_never_holds_a_pane_open(self):
        for width, height in ((620, 700), (420, 620), (300, 420), (240, 300), (150, 260), (120, 120)):
            widget = self.chooser(width, height)
            self.assertEqual(widget.size().toTuple(), (width, height))
            self.assertEqual(widget.minimumSizeHint().toTuple(), (0, 0))
            self.assertFalse(widget._scroll.horizontalScrollBar().isVisible())
            for row in widget.package.rows:
                compact = row.width() < 150
                available = row.width() - (24 if compact else 62)
                first, second = row.lines(available)
                self.assertEqual(first[0][0], row.spec.name)
                if width >= 240:
                    from PySide6.QtGui import QFontMetricsF
                    self.assertLessEqual(QFontMetricsF(first[0][1]).horizontalAdvance(row.spec.name), available)
                shown = [text for text, _font, _ink in first + second]
                for text, _font, _ink in row.suffixes():
                    self.assertIn(text, shown, (width, row.spec.id))

    def test_only_the_hovered_row_lights_its_panel_and_leads(self):
        widget = self.chooser()

        def lit_rows():
            APP.processEvents()
            image = widget.package.grab().toImage()
            ratio = image.devicePixelRatio()
            body = widget.package.body_rect()
            accent = widget._inks["accent"].rgb()
            rows = set()
            for row in widget.package.rows:
                y = round((row.geometry().center().y() + 1) * ratio)
                left, right = (image.pixelColor(round(x * ratio), y).rgb() == accent
                               for x in (body.left() - 6, body.right() + 6))
                self.assertEqual(left, right, row.spec.id)
                if left:
                    rows.add(row.spec.id)
            return rows

        def row_color(row):
            image = row.grab().toImage()
            ratio = image.devicePixelRatio()
            return image.pixelColor(round((row.width() - 20) * ratio), round(row.height() * ratio / 2))

        for mode in ("default", "light", "solarized_dark"):
            widget.apply_theme(mode)
            QTest.mouseMove(widget.package.info)
            remembered, other = widget.row("codex"), widget.row("claude")
            color = row_color(remembered)
            widget.select(remembered.spec.id)
            remembered.setFocus(Qt.FocusReason.TabFocusReason)
            self.assertEqual(lit_rows(), set(), mode)
            self.assertEqual(row_color(remembered), color, mode)
            QTest.mouseMove(remembered, remembered.rect().center())
            self.assertEqual(lit_rows(), {remembered.spec.id}, mode)
            self.assertNotEqual(row_color(remembered), color, mode)
            QTest.mouseMove(other, other.rect().center())
            self.assertEqual(lit_rows(), {other.spec.id}, mode)
            self.assertEqual(row_color(remembered), color, mode)
            QTest.mouseMove(widget.package.info)
            self.assertEqual(lit_rows(), set(), mode)
            self.assertEqual(widget.selected, remembered.spec.id, mode)

    def test_the_info_mark_opens_a_disclaimer_over_the_list(self):
        from main.qt.agent_chooser import disclaimer_text
        from main.qt.log_colors import themed_log_colors
        widget = self.chooser()
        info = widget.package.info
        self.assertTrue(info.isVisible())
        self.assertEqual(info.accessibleName(), "About these assistants")
        self.assertEqual(info.toolTip(), "", "No hover card: a click opens the disclaimer")
        text = disclaimer_text()
        # Its purpose in bold: whose tools these are, and what MCU Flasher does with them.
        for line in ("The AI command-line tools on this list were not created by, and do not belong to, "
                     "the developer of MCU Flasher.",
                     "MCU Flasher only downloads them from their makers when you ask, and starts them for you.",
                     "You use each one under its owner's own terms, with your own account."):
            self.assertIn(f"<b>{line}</b>", text)
        self.assertIn("rightful owner", text)
        for spec in ai_agents.AGENTS:
            self.assertIn(f"<b>{spec.name}</b>", text)
        for owner in ("Google", "OpenAI", "Anthropic", "Nous Research", "open-source authors"):
            self.assertIn(owner, text)
        # Room around the mark: on the board, clear of its rim, edge and first row.
        body, mark = widget.package.body_rect(), info.geometry()
        self.assertTrue(body.contains(mark.toRectF()), "the mark sits on the board")
        self.assertGreaterEqual(mark.top() - body.top(), 8)
        self.assertGreaterEqual(widget.package.rows[0].geometry().top() - mark.bottom() - 1, 8)
        self.assertGreaterEqual(body.right() - mark.right(), 12)
        self.assertGreaterEqual(mark.width(), 24)
        for row in widget.package.rows:
            self.assertFalse(mark.intersects(row.geometry()), row.spec.id)
        # A click opens it over the whole list, under a red heading, with its close mark focused.
        disclaimer = widget.disclaimer
        started = []
        widget.start_requested.connect(started.append)
        self.assertFalse(disclaimer.isVisible())
        QTest.mouseClick(info, Qt.MouseButton.LeftButton)
        self.assertTrue(disclaimer.isVisible())
        self.assertEqual(disclaimer.geometry(), widget.rect())
        sheet = disclaimer.sheet.geometry()
        self.assertTrue(widget.rect().contains(sheet))
        self.assertEqual(disclaimer.heading.text(), "Disclaimer")
        self.assertIn(f"color: {themed_log_colors('default')['error']}", disclaimer.heading.styleSheet())
        self.assertIn("Antigravity", disclaimer.text.text())
        self.assertTrue(disclaimer.close_mark.hasFocus())
        APP.processEvents()
        self.assertFalse(disclaimer.scroll.verticalScrollBar().isVisible(), "at this size it all fits")
        # Clicks on the sheet keep it; Escape, its close mark or the veil put it away.
        QTest.mouseClick(disclaimer, Qt.MouseButton.LeftButton, pos=sheet.center())
        self.assertTrue(disclaimer.isVisible())
        QTest.keyClick(disclaimer.close_mark, Qt.Key.Key_Escape)
        self.assertFalse(disclaimer.isVisible())
        QTest.mouseClick(info, Qt.MouseButton.LeftButton)
        QTest.mouseClick(disclaimer, Qt.MouseButton.LeftButton, pos=QPoint(sheet.left() - 4, sheet.bottom() + 4))
        self.assertFalse(disclaimer.isVisible())
        QTest.mouseClick(info, Qt.MouseButton.LeftButton)
        disclaimer.close_mark.click()
        self.assertFalse(disclaimer.isVisible())
        # Tab stays on the sheet, so the keyboard cannot reach a row under it; Enter closes it.
        QTest.mouseClick(info, Qt.MouseButton.LeftButton)
        for _ in range(3):
            QTest.keyClick(APP.focusWidget(), Qt.Key.Key_Tab)
            self.assertIs(APP.focusWidget(), disclaimer.close_mark)
        QTest.keyClick(disclaimer.close_mark, Qt.Key.Key_Return)
        self.assertFalse(disclaimer.isVisible())
        # Leaving the list puts it away.
        QTest.mouseClick(info, Qt.MouseButton.LeftButton)
        widget.hide()
        self.assertFalse(disclaimer.isVisible())
        widget.show()
        APP.processEvents()
        self.assertFalse(disclaimer.isVisible(), "it does not come back by itself")
        self.assertEqual(started, [], "nothing under it was chosen")
        # A small pane keeps the sheet inside it and scrolls the text instead, by wheel or keys.
        small = self.chooser(240, 300)
        small.show_disclaimer()
        APP.processEvents()
        self.assertTrue(small.rect().contains(small.disclaimer.sheet.geometry()))
        bar = small.disclaimer.scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        QTest.keyClick(small.disclaimer.close_mark, Qt.Key.Key_End)
        self.assertEqual(bar.value(), bar.maximum())
        QTest.keyClick(small.disclaimer.close_mark, Qt.Key.Key_Up)
        self.assertLess(bar.value(), bar.maximum())
        QTest.keyClick(small.disclaimer.close_mark, Qt.Key.Key_Home)
        self.assertEqual(bar.value(), 0)
        self.assertTrue(small.disclaimer.isVisible())
        small.resize(420, 620)
        APP.processEvents()
        self.assertEqual(small.disclaimer.geometry(), small.rect(), "it follows the pane")

    def test_rows_show_no_hover_card(self):
        widget = self.chooser()
        for row in widget.package.rows:
            self.assertEqual(row.toolTip(), "", row.spec.id)
            self.assertIn(row.spec.maker, row.accessibleDescription())

    def test_every_agent_shows_its_own_icon_in_the_theme_ink(self):
        from main.qt import agent_chooser
        for spec in ai_agents.AGENTS:
            data = (ROOT / "src/assets/icons/agents" / f"{spec.id}.svg").read_bytes()
            # Plain artwork: no script and nothing fetched from anywhere.
            self.assertNotIn(b"<script", data.lower(), spec.id)
            self.assertNotRegex(data, rb'(?:href|src)\s*=\s*"(?!#)', spec.id)
            for ink in ("#ff123456", "#ff0969da"):
                image = agent_chooser.agent_icon(spec.id, 20, 2.0, ink)
                self.assertIsNotNone(image, spec.id)
                self.assertEqual(image.width(), 40, spec.id)
                inked = [image.pixelColor(x, y) for x in range(0, 40, 2) for y in range(0, 40, 2)
                         if image.pixelColor(x, y).alpha() > 200]
                self.assertGreater(len(inked), 20, f"{spec.id} draws a visible mark")
                if b"currentColor" in data:
                    want = QColor("#" + ink[3:])
                    # One level of rounding where an edge pixel is premultiplied.
                    self.assertTrue(all(max(abs(color.red() - want.red()), abs(color.green() - want.green()),
                                            abs(color.blue() - want.blue())) <= 3 for color in inked), spec.id)
        self.assertIsNone(agent_chooser.agent_icon("no-such-agent", 20, 1.0, "#ff000000"))

    def test_a_click_starts_and_only_the_download_button_downloads(self):
        widget = self.chooser()
        started, wanted, cancelled = [], [], []
        widget.start_requested.connect(started.append)
        widget.download_requested.connect(wanted.append)
        widget.cancel_requested.connect(lambda: cancelled.append(True))
        self.assertFalse(widget.download_button.isVisible(), "no Start button: an agent that is here is its own")
        widget.select("claude")
        self.assertEqual(started, [], "restoring the last choice starts nothing")
        widget.row("claude").click()
        self.assertEqual((widget.selected, started), ("claude", ["claude"]))
        widget.row("hermes").click()
        self.assertEqual(widget.selected, "hermes")
        self.assertEqual((started, wanted), (["claude"], []), "one not here yet only shows its download")
        self.assertTrue(widget.download_button.isVisible())
        self.assertEqual((widget.download_button.text(), widget.download_button.accessibleName()),
                         ("Download Hermes", "Download Hermes"))
        self.assertIn("nousresearch", widget.detail.text().replace("​", ""))
        self.assertIn("for this account only" if sys.platform == "win32" else "into MCU Flasher's own folder",
                      widget.detail.text().replace("​", ""))
        widget.row("hermes").click()
        self.assertEqual(wanted, [], "not even when it is chosen again")
        widget.download_button.click()
        self.assertEqual((started, wanted), (["claude"], ["hermes"]))
        widget.show_progress("hermes", "Downloading…")
        self.assertTrue(widget.cancel_button.isVisible())
        self.assertFalse(widget.download_button.isVisible() or widget.row("codex").isEnabled())
        widget.row("codex").click()
        self.assertEqual(started, ["claude"], "nothing starts while a download runs")
        widget.cancel_button.click()
        self.assertEqual(cancelled, [True])
        widget.show_message("It failed", error=True)
        self.assertTrue(widget.download_button.isVisible(), "it can be downloaded again")
        self.assertEqual(widget.detail.text(), "It failed")
        widget.set_installed({"codex": "x", "claude": "x", "opencode": "x"})
        self.assertEqual(widget.detail.text(), "It failed", "the owner's next look at the files keeps the message")
        widget.select("opencode")
        widget.set_installed({})
        detail = widget.detail.text().replace("​", "")
        self.assertIn("installs it again on its own", detail)
        self.assertNotIn("--repair", detail)
        self.assertFalse(widget.download_button.isVisible(), "Setup, not this list, provides the built-in assistant")
        widget.row("opencode").click()
        self.assertEqual(started, ["claude", "opencode"])
        narrow = self.chooser(240, 420)
        narrow.select("hermes")
        self.assertEqual((narrow.download_button.text(), narrow.download_button.accessibleName()),
                         ("Download", "Download Hermes"))

    def test_a_right_click_offers_uninstall_only_for_what_can_go(self):
        widget = self.chooser()
        asked, started = [], []
        widget.uninstall_requested.connect(asked.append)
        widget.start_requested.connect(started.append)
        menu = widget.row_menu(widget.row("claude"))
        self.addCleanup(menu.deleteLater)
        self.assertEqual([(action.text(), action.isEnabled()) for action in menu.actions()], [("Uninstall Claude…", True)])
        menu.actions()[0].trigger()
        self.assertEqual((asked, started, widget.selected), (["claude"], [], "opencode"), "it chooses nothing")
        builtin = widget.row_menu(widget.row("opencode"))
        self.addCleanup(builtin.deleteLater)
        self.assertEqual([(action.text(), action.isEnabled()) for action in builtin.actions()],
                         [("OpenCode comes with MCU Flasher", False), ("Repair OpenCode…", True)])
        repairs = []
        widget.repair_requested.connect(repairs.append)
        builtin.actions()[1].trigger()
        self.assertEqual((repairs, started), (["opencode"], []), "Repair asks; it starts nothing")
        self.assertIsNone(widget.row_menu(widget.row("hermes")), "Nothing to uninstall")
        unchecked = AgentChooser()
        self.addCleanup(unchecked.deleteLater)
        self.assertIsNone(unchecked.row_menu(unchecked.row("claude")), "Not before the files are checked")
        # A right-click or the Menu key asks for that row's menu; it chooses and starts nothing.
        widget.package.menu_requested.disconnect(widget._show_row_menu)
        rows = []
        widget.package.menu_requested.connect(lambda row, position: rows.append((row.spec.id, position)))
        codex = widget.row("codex")
        QApplication.sendEvent(codex, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(30, 20),
                                                        codex.mapToGlobal(QPoint(30, 20))))
        QApplication.sendEvent(codex, QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(0, 0)))
        self.assertEqual(rows, [("codex", codex.mapToGlobal(QPoint(30, 20))),
                                ("codex", codex.mapToGlobal(codex.rect().center()))])
        self.assertEqual((widget.selected, started), ("opencode", []))
        widget.package.menu_requested.connect(widget._show_row_menu)
        widget._show_row_menu(widget.row("claude"), widget.mapToGlobal(QPoint(40, 40)))
        popup = QApplication.activePopupWidget()
        self.assertIsNotNone(popup)
        self.assertEqual([action.text() for action in popup.actions()], ["Uninstall Claude…"])
        popup.close()
        APP.processEvents()
        # While work is under way the menu stays, without its action; an uninstall has no Cancel.
        widget.show_progress("codex", "Uninstalling Codex…", cancellable=False)
        self.assertTrue(widget.cancel_button.isHidden(), "an uninstall is never cut short")
        busy = widget.row_menu(widget.row("claude"))
        self.addCleanup(busy.deleteLater)
        self.assertFalse(busy.actions()[0].isEnabled())
        widget.show_progress("codex", "Downloading…")
        self.assertFalse(widget.cancel_button.isHidden())
        widget.show_message("")
        self.assertTrue(widget.cancel_button.isHidden())

    def test_one_left_click_enter_or_space_starts_and_arrows_and_tab_only_move(self):
        widget = self.chooser()
        started = []
        widget.start_requested.connect(started.append)
        point = QPoint(30, 20)
        codex = widget.row("codex")
        for button in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            QTest.mouseClick(codex, button, pos=point)
        self.assertEqual((widget.selected, started), ("opencode", []), "only the left button chooses")
        QTest.mousePress(codex, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseRelease(codex, Qt.MouseButton.LeftButton, pos=QPoint(30, codex.height() + 30))
        self.assertEqual((widget.selected, started), ("opencode", []), "dragged off before the release: no choice")
        QTest.mouseClick(codex, Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual((widget.selected, started), ("codex", ["codex"]))
        QTest.keyClick(codex, Qt.Key.Key_Down)
        self.assertEqual(widget.selected, "claude")
        self.assertTrue(widget.row("claude").hasFocus())
        QTest.keyClick(widget.row("claude"), Qt.Key.Key_Up)
        QTest.keyClick(widget.row("codex"), Qt.Key.Key_Down)
        self.assertEqual((widget.selected, started), ("claude", ["codex"]), "arrows move the choice without making it")
        QApplication.sendEvent(widget.row("claude"), QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                                                               Qt.KeyboardModifier.NoModifier, "\r", True))
        self.assertEqual(started, ["codex"], "a held key repeats nothing")
        QTest.keyClick(widget.row("claude"), Qt.Key.Key_Return)
        self.assertEqual(started, ["codex", "claude"])
        QTest.keyClick(widget.row("claude"), Qt.Key.Key_Tab)
        self.assertTrue(widget.row("hermes").hasFocus(), "each row is its own Tab stop")
        QTest.keyClick(widget.row("hermes"), Qt.Key.Key_Tab)
        self.assertTrue(widget.row("opencode").hasFocus())
        QTest.keyClick(widget.row("opencode"), Qt.Key.Key_Backtab)
        self.assertTrue(widget.row("hermes").hasFocus())
        self.assertEqual(widget.selected, "claude", "Tab moves focus, not the choice")
        QTest.keyClick(widget.row("hermes"), Qt.Key.Key_Space)
        self.assertEqual((widget.selected, started), ("hermes", ["codex", "claude"]), "Space only shows its download")
        QTest.keyClick(widget.row("hermes"), Qt.Key.Key_Tab)
        self.assertTrue(widget.row("opencode").hasFocus())
        QTest.keyClick(widget.row("opencode"), Qt.Key.Key_Space)
        self.assertEqual(started, ["codex", "claude", "opencode"])

    def test_a_double_click_makes_one_choice(self):
        widget = self.chooser()
        started, wanted, cancelled = [], [], []
        widget.start_requested.connect(started.append)
        widget.download_requested.connect(lambda agent_id: (wanted.append(agent_id),
                                                            widget.show_progress(agent_id, "Downloading…")))
        widget.cancel_requested.connect(lambda: cancelled.append(True))
        point = QPoint(10, 10)

        def double_click(first, second=None):
            # What Qt delivers: a click, then the double click and its release to whatever is
            # under the pointer by then.
            second = second or first
            QTest.mousePress(first, Qt.MouseButton.LeftButton, pos=point)
            QTest.mouseRelease(first, Qt.MouseButton.LeftButton, pos=point)
            QTest.mouseDClick(second, Qt.MouseButton.LeftButton, pos=point)
            QTest.mouseRelease(second, Qt.MouseButton.LeftButton, pos=point)

        def settle():
            QTest.qWait(APP.styleHints().mouseDoubleClickInterval() + 50)
        double_click(widget.row("claude"))
        self.assertEqual(started, ["claude"])
        QTest.mouseClick(widget.row("codex"), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual((widget.selected, started), ("claude", ["claude"]),
                         "a second click straight after, even one too far off to be a double click, chooses nothing")
        settle()
        double_click(widget.row("hermes"), widget.row("opencode"))
        self.assertEqual((widget.selected, started, wanted), ("hermes", ["claude"], []),
                         "not on the row the list moved under the pointer either")
        settle()
        double_click(widget.download_button, widget.cancel_button)
        self.assertEqual((wanted, cancelled), (["hermes"], []), "Cancel takes Download's place; one press is not both")
        self.assertTrue(widget.cancel_button.isVisible())
        widget.show_message("")
        QTest.mouseClick(widget.row("claude"), Qt.MouseButton.LeftButton, pos=point)
        widget.select("codex")
        QTest.mouseClick(widget.row("codex"), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(started, ["claude", "claude", "codex"], "offering the list again ends the pause at once")

    def test_a_choice_made_before_the_files_are_checked_waits_for_them(self):
        def unchecked():
            widget = AgentChooser()
            widget.resize(420, 620)
            widget.show()
            self.addCleanup(widget.deleteLater)
            self.addCleanup(widget.close)
            started, wanted = [], []
            widget.start_requested.connect(started.append)
            widget.download_requested.connect(wanted.append)
            return widget, started, wanted
        for found, expected, offered in (({"claude": "x"}, ["claude"], False), ({}, [], True)):
            widget, started, wanted = unchecked()
            widget.row("claude").click()
            self.assertEqual(started, [], "whether it is here is not known yet")
            widget.set_installed(found)
            self.assertEqual((started, wanted), (expected, []), found)
            self.assertEqual((widget.selected, widget.download_button.isVisible()), ("claude", offered), found)
            widget.set_installed(found)
            self.assertEqual(started, expected, "a later look starts nothing again")
        widget, started, _wanted = unchecked()
        widget.row("claude").click()
        QTest.keyClick(widget.row("claude"), Qt.Key.Key_Down)
        widget.set_installed({"claude": "x", "hermes": "x"})
        self.assertEqual(started, [], "moving on drops the waiting choice")
        widget, started, _wanted = unchecked()
        widget.row("opencode").click()
        self.assertEqual(started, ["opencode"], "Setup provides the built-in one, so it never waits")


class PickerChecks(unittest.TestCase):
    def setUp(self):
        self.widget = AgentChooser()
        self.addCleanup(self.widget.deleteLater)
        self.picker = AgentPicker(self.widget)
        self.addCleanup(self.picker.close)
        self.found = {"opencode": "x"}
        stub = patch.object(ai_agents, "installed_agents", side_effect=lambda: dict(self.found))
        stub.start()
        self.addCleanup(stub.stop)
        self.online = True
        network = patch.object(ai_agents, "internet_available", side_effect=lambda *a, **k: self.online)
        network.start()
        self.addCleanup(network.stop)

    def test_cancel_wins_over_an_installers_late_return(self):
        returned = threading.Event()
        downloaded = []
        self.picker.downloaded.connect(downloaded.append)

        def install(_agent, *, on_line, cancelled):
            returned.wait(5)
            return "fixture"

        with patch.object(agent_setup, "install", side_effect=install):
            self.picker.download("hermes")
            self.picker.cancel()
            returned.set()
            until(lambda: not self.picker.downloading, "late installer return")
        self.assertEqual(downloaded, [])
        self.assertEqual(self.widget.detail.text(), "The download was cancelled.")

    def test_offline_the_list_gives_way_to_a_notice_that_brings_it_back(self):
        self.online = False
        self.picker.refresh()
        until(lambda: not self.widget.online, "offline notice")
        self.assertTrue(self.widget._offline_view.isVisibleTo(self.widget))
        self.assertFalse(self.widget._list_view.isVisibleTo(self.widget))
        self.assertTrue(self.picker._recheck.isActive(), "it keeps checking by itself")
        self.online = True
        self.widget.retry_button.click()
        self.assertFalse(self.widget.retry_button.isEnabled())
        until(lambda: self.widget.online, "list returns")
        self.assertTrue(self.widget._list_view.isVisibleTo(self.widget))
        self.assertFalse(self.widget._offline_view.isVisibleTo(self.widget))

    def test_detection_and_downloads_stay_off_the_gui_thread(self):
        threads = []

        def installed():
            threads.append(threading.current_thread())
            return dict(self.found)
        with patch.object(ai_agents, "installed_agents", side_effect=installed):
            self.picker.refresh()
            until(lambda: self.widget._checked_files, "detection")
        release, done = threading.Event(), []

        def install(agent_id, *, on_line, cancelled):
            threads.append(threading.current_thread())
            on_line("Downloading the fixture…")
            release.wait(5)
            self.found[agent_id] = "x"
            return "x"
        self.picker.downloaded.connect(done.append)
        with patch.object(agent_setup, "install", side_effect=install):
            self.widget.row("claude").click()
            self.assertFalse(self.picker.downloading, "choosing it only shows its download")
            self.widget.download_button.click()
            until(lambda: self.widget.detail.text() == "Downloading the fixture…", "progress")
            self.picker.download("codex")       # One at a time.
            self.assertTrue(self.picker.downloading)
            release.set()
            until(lambda: done == ["claude"], "finished")
        self.assertTrue(self.widget.row("claude").installed)
        self.assertEqual(self.widget.detail.text(), "Claude is downloaded. Click it to start.")
        self.assertTrue(self.widget.download_button.isHidden(), "nothing is left to press but the row")
        self.assertEqual(self.widget.row("claude").accessibleName(), "Start Claude (Downloaded)")
        self.assertNotIn(threading.main_thread(), threads)

    def test_failure_names_the_makers_command_and_cancel_does_not(self):
        self.widget._checked_files = True
        with patch.object(agent_setup, "install", side_effect=agent_setup.AgentSetupError("It broke.")):
            self.picker.download("claude")
            until(lambda: not self.picker.downloading, "failed")
        text = self.widget.detail.text().replace("​", "")
        self.assertIn("It broke.", text)
        self.assertIn("claude.ai/install", text)

        def wait(agent_id, *, on_line, cancelled):
            until_thread = time.monotonic() + 5
            while not cancelled() and time.monotonic() < until_thread:
                time.sleep(.01)
            raise agent_setup.Cancelled("The download was cancelled.")
        with patch.object(agent_setup, "install", side_effect=wait):
            self.picker.download("claude")
            self.widget.cancel_requested.emit()
            until(lambda: not self.picker.downloading, "cancelled")
        self.assertEqual(self.widget.detail.text(), "The download was cancelled.")
        self.assertFalse(self.widget.detail.property("failed"))

    def removal_fixture(self):
        from src.modules import agent_removal
        self.found = {"opencode": "x", "claude": "x"}
        self.picker.refresh()
        until(lambda: self.widget._checked_files and self.widget.row("claude").installed, "detection")
        return agent_removal, agent_removal.RemovalPlan("claude", "Claude", (Path("/fixture/bin/claude"),),
                                                        kept=(Path("/fixture/.claude"),), size=2_500_000)

    def detail(self):
        return self.widget.detail.text().replace("\u200b", "")

    def test_uninstall_asks_first_and_removes_off_the_gui_thread(self):
        removal, plan = self.removal_fixture()
        threads, removed, asked, done = [], [], [], []

        def planned(agent_id):
            threads.append(threading.current_thread())
            return plan

        def remove(given):
            threads.append(threading.current_thread())
            removed.append(given)
            self.found.pop("claude", None)
        self.picker.removed.connect(done.append)
        with patch.object(removal, "plan", side_effect=planned), patch.object(removal, "running", return_value=[]), \
                patch.object(removal, "remove", side_effect=remove):
            with patch.object(self.picker, "_ask_removal", side_effect=lambda given: asked.append(given) or False):
                self.widget.uninstall_requested.emit("claude")
                self.assertTrue(self.picker.removing)
                self.assertTrue(self.widget.cancel_button.isHidden())
                until(lambda: not self.picker.removing, "declined")
            self.assertEqual((asked, removed, done), ([plan], [], []))
            self.assertTrue(self.widget.row("claude").installed)
            self.assertNotIn("Claude", self.detail())
            with patch.object(self.picker, "_ask_removal", return_value=True):
                self.widget.uninstall_requested.emit("claude")
                until(lambda: done == ["claude"], "uninstalled")
        self.assertEqual(removed, [plan])
        self.assertFalse(self.widget.row("claude").installed)
        self.assertEqual(self.detail(), "Claude is uninstalled. Its settings and sign-ins are kept.")
        self.assertFalse(self.widget.detail.property("failed"))
        self.assertNotIn(threading.main_thread(), threads)
        until(lambda: not self.widget.row("claude").installed and not self.picker.removing, "rescanned")
        self.assertEqual(self.detail(), "Claude is uninstalled. Its settings and sign-ins are kept.", "the rescan keeps it")

    def test_uninstall_says_why_it_did_nothing(self):
        removal, plan = self.removal_fixture()
        manual = removal.RemovalPlan("claude", "Claude", manual="Claude was installed with npm. Run: npm uninstall -g x")
        cases = ((dict(plan=Mock(return_value=plan), running=Mock(return_value=["claude (process 7)"])),
                  "Claude is running (claude (process 7)). Close it, then uninstall it again.", True),
                 (dict(plan=Mock(return_value=manual)), manual.manual, False),
                 (dict(plan=Mock(side_effect=removal.RemovalError("Claude is not installed for this account."))),
                  "Claude is not installed for this account.", True),
                 (dict(plan=Mock(return_value=plan), running=Mock(return_value=[]),
                       remove=Mock(side_effect=removal.RemovalError("Claude was not completely uninstalled."))),
                  "Claude was not completely uninstalled.", True))
        for patches, message, failed in cases:
            with patch.multiple(removal, **patches), patch.object(self.picker, "_ask_removal", return_value=True) as ask:
                self.widget.uninstall_requested.emit("claude")
                until(lambda: not self.picker.removing, message)
            with self.subTest(message=message):
                self.assertEqual(self.detail(), message)
                self.assertEqual(bool(self.widget.detail.property("failed")), failed)
                self.assertEqual(ask.called, "remove" in patches, "only a plan with something to remove is asked about")
                self.assertTrue(self.widget.row("claude").installed)

    def test_the_uninstall_question_names_what_goes_and_defaults_to_cancel(self):
        _removal, plan = self.removal_fixture()
        seen = []

        def answer(label):
            box = self.picker._removal_prompt
            if box is None:
                QTimer.singleShot(10, lambda: answer(label))
                return
            seen.append((box.windowTitle(), box.text(), box.informativeText(), box.defaultButton().text(),
                         box.escapeButton().text()))
            next(button for button in box.buttons() if button.text() == label).click()
        for label, expected in (("Cancel", False), ("Uninstall", True)):
            QTimer.singleShot(0, lambda label=label: answer(label))
            self.assertEqual(self.picker._ask_removal(plan), expected)
        title, text, details, default, escape = seen[0]
        self.assertEqual((title, text, default, escape),
                         ("Uninstall Claude", "Uninstall Claude from this computer?", "Cancel", "Cancel"))
        self.assertIn("/fixture/bin/claude", details)
        self.assertIn("about 2 MB", details)
        self.assertIn("stay in /fixture/.claude", details)
        self.assertIsNone(self.picker._removal_prompt)

    def test_closing_the_owner_ends_the_download(self):
        seen = threading.Event()

        def wait(agent_id, *, on_line, cancelled):
            while not cancelled():
                time.sleep(.01)
            seen.set()
            raise agent_setup.Cancelled("The download was cancelled.")
        with patch.object(agent_setup, "install", side_effect=wait):
            self.picker.download("claude")
            self.picker.close()
            self.assertTrue(seen.wait(5))
        APP.processEvents()


@unittest.skipIf(sys.platform == "win32", "POSIX PTY")
class SessionEnvironmentChecks(unittest.TestCase):
    def test_none_removes_a_variable_from_the_session(self):
        from main.platforms import ubuntu_pty_process
        from main.qt.posix_terminal_panel import PtySession
        seen = {}

        def spawn(command, *, cwd, env, dimensions):
            seen.update(env)
            raise OSError("the fixture stops before a process starts")
        session = PtySession(str(ROOT), ["/bin/true"])
        self.addCleanup(session.deleteLater)
        session.extra_environment = {"PYTHONPYCACHEPREFIX": None, "HERMES_HOME": "/fixture/data"}
        with patch.dict(os.environ, {"PYTHONPYCACHEPREFIX": "/fixture/app-cache"}), \
                patch.object(ubuntu_pty_process.NativePtyProcess, "spawn", side_effect=spawn):
            self.assertFalse(session.start())
        self.assertEqual(seen["HERMES_HOME"], "/fixture/data")
        self.assertNotIn("PYTHONPYCACHEPREFIX", seen)


class SketchSkillChecks(Fixture):
    NAMES = ("sketch-workflow", "mcu-flasher-buttons", "mcu-sketch-target", "serial-monitor-output", "wifi-ota",
             "html-preview", "sketch-schematic")

    def generate(self, sketch, installed):
        from main.core import file_utils
        with patch.object(file_utils, "_installed_agent_ids", return_value=frozenset(installed)):
            file_utils.ensure_hidden_read_first_md(sketch)

    def sketch(self):
        sketch = self.root / "Blink Sketch"
        sketch.mkdir()
        (sketch / "Blink Sketch.ino").write_text("void setup() {}\nvoid loop() {}\n", encoding="utf-8")
        return sketch

    def skills(self, folder):
        base = folder / "skills"
        return sorted(path.parent.name for path in base.glob("*/SKILL.md")) if base.is_dir() else []

    def test_each_installed_agent_gets_the_skills_where_it_reads_them(self):
        sketch = self.sketch()
        self.generate(sketch, {"opencode", "codex", "claude"})
        for folder in (".claude", ".agents"):
            self.assertEqual(self.skills(sketch / folder), sorted(self.NAMES), folder)
        self.assertIn("AGENTS.md", {path.name for path in sketch.iterdir()})
        self.assertFalse((sketch / "CLAUDE.md").exists(), "Claude reads AGENTS.md when a project has no CLAUDE.md")
        serial = (sketch / ".claude/skills/serial-monitor-output/SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(serial.startswith("---\nname: serial-monitor-output\ndescription: "))
        for text in ("90-97", "40-47, 100-107", "ansiSet(Print &out, uint8_t fg, uint8_t bg)", "31250", "2000000"):
            self.assertIn(text, serial)
        self.assertNotIn("512000", serial, "the monitor offers only the Arduino IDE's rates")
        workflow = (sketch / ".agents/skills/sketch-workflow/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Build Console", workflow)
        self.assertIn("<folder name>.ino", workflow)
        self.assertNotIn("Syntax", workflow)

    def test_micropython_guidance_matches_the_project_on_every_installed_agent(self):
        from main.core.project_scaffold import create_project_scaffold

        sketch = create_project_scaffold(str(self.root), "Micro", language="micropython")
        self.generate(sketch, {"opencode", "antigravity", "claude"})
        root = (sketch / "AGENTS.md").read_text(encoding="utf-8")
        for expected in ("MicroPython sketch", "main.py", "boot.py", ".venv", "mpy-cross", "serial REPL", "Bootstrap"):
            self.assertIn(expected, root)
        self.assertNotIn("setup()", root)
        for folder in (".agents", ".claude"):
            agent = sketch / folder
            self.assertEqual(self.skills(agent), sorted(self.NAMES))
            target = (agent / "skills/mcu-sketch-target/SKILL.md").read_text(encoding="utf-8")
            self.assertIn("project_language", target)
            self.assertIn("firmware ID", target)
            serial = (agent / "skills/serial-monitor-output/SKILL.md").read_text(encoding="utf-8")
            self.assertIn("print()", serial)
            self.assertNotIn("Serial.begin", serial)

    def test_only_installed_agents_keep_skills_and_user_files_stay(self):
        sketch = self.sketch()
        self.generate(sketch, {"opencode", "codex", "claude", "antigravity"})
        own = sketch / ".claude/settings.local.json"
        own.write_text("{}", encoding="utf-8")
        mine = sketch / ".agents/skills/sketch-workflow/SKILL.md"
        mine.write_text("---\nname: sketch-workflow\ndescription: My own.\n---\nMine. Read .mcu_flasher_build_cache/project_state.json.\n", encoding="utf-8")
        self.generate(sketch, {"opencode"})
        self.assertEqual(self.skills(sketch / ".claude"), [], "Claude is gone, so are its skills")
        self.assertTrue(own.is_file(), "Claude's own settings are not this app's to remove")
        self.assertEqual(self.skills(sketch / ".agents"), sorted(self.NAMES), "OpenCode is built in")
        self.assertIn("Mine.", mine.read_text(encoding="utf-8"), "A user's skill of that name is never overwritten")

    def test_the_folder_opencode_fills_with_packages_leaves_the_sketch(self):
        from main.core import file_utils
        from main.core.sketch_guidance import sketch_skills
        sketch = self.sketch()
        folder = sketch / ".opencode"

        def earlier_release(manifest='{"dependencies": {"@opencode-ai/plugin": "1.19.6"}}', **own):
            file_utils._write_sketch_skills(folder / "skills", sketch_skills())
            (folder / "node_modules/effect").mkdir(parents=True, exist_ok=True)
            for name, text in {".gitignore": "node_modules", "package.json": manifest, "package-lock.json": "{}", **own}.items():
                (folder / name).write_text(text, encoding="utf-8")

        earlier_release()
        self.generate(sketch, {"opencode"})
        self.assertFalse(folder.exists(), "nothing in it is the user's")
        self.assertEqual(self.skills(sketch / ".agents"), sorted(self.NAMES))
        for own in ({"opencode.json": "{}"}, {"config.json": '{"theme": "mine"}'}, {"manifest": '{"dependencies": {"zod": "4"}}'},
                    {"manifest": "{ not json"}):
            with self.subTest(own=own):
                earlier_release(**own)
                self.generate(sketch, {"opencode"})
                self.assertTrue((folder / "node_modules/effect").is_dir(), "the user's own OpenCode setup stays")
                self.assertEqual(self.skills(folder), [], "without this app's skills")
                shutil.rmtree(folder)

    @unittest.skipIf(sys.platform == "win32", "Hermes is isolated on Linux")
    def test_isolated_hermes_gets_them_in_its_own_home(self):
        from main.core.project_scaffold import create_project_scaffold

        sketch = self.sketch()
        micro = create_project_scaffold(str(self.root), "Micro", language="micropython")
        place = ai_agents.isolation("hermes")
        place.data.mkdir(parents=True)
        self.generate(micro, {"opencode", "hermes"})
        hub = place.data / "skills/mcu-flasher"
        found = {path.parent.name: path.read_text(encoding="utf-8") for path in hub.glob("*/SKILL.md")}
        self.assertEqual(set(found), set(self.NAMES))
        self.assertIn("### Standard Arduino", found["sketch-workflow"])
        self.assertIn("### MicroPython", found["sketch-workflow"])
        self.generate(sketch, {"opencode", "hermes"})
        self.assertEqual(found, {path.parent.name: path.read_text(encoding="utf-8") for path in hub.glob("*/SKILL.md")})
        self.assertFalse((sketch / ".hermes").exists())

    def test_preview_and_schematic_examples_work_with_the_app_readers(self):
        import re
        from main.core.sketch_guidance import sketch_skills
        from main.qt.sketch_tools.source import extract_pages
        from main.qt.sketch_tools.wiring_model import analyze_project_gpio
        from main.core.sketch_layout import _WEB_FILES
        for micropython, page_file, sketch_file in ((False, "web_page.h", "Sketch.ino"), (True, "web_page.py", "main.py")):
            with self.subTest(micropython=micropython):
                skills = sketch_skills(micropython=micropython)
                # The page is the Web Bundle's: the sketch only serves data/ and answers the page's routes.
                self.assertIn("mcu-flasher web-bundle", skills["html-preview"])
                server = re.findall(r"```(?:cpp|python)\n(.*?)```", skills["html-preview"], re.DOTALL)[0]
                self.assertEqual(extract_pages(server, sketch_file), [], "No HTML in the sketch's code")
                self.assertIn('"/api/led"', server)
                self.assertIn('fetch("/api/led"', _WEB_FILES["app.js"], "The route the template's app.js calls")
                self.assertIn("/data" if micropython else "LittleFS", server)
                self.assertIn("mcu-flasher web-bundle", skills["mcu-flasher-buttons"])
                wiring = re.findall(r"```(?:cpp|python)\n(.*?)```", skills["sketch-schematic"], re.DOTALL)[0]
                analysis = analyze_project_gpio({self.root / sketch_file: wiring})
                self.assertEqual(analysis.issues, ())
                parts = {(ref.part.instance, ref.part.terminal) for ref in analysis.references if ref.part}
                self.assertIn(("screen", "SDA"), parts, "Pins with one ID form one part")
                self.assertIn(("screen", "SCL"), parts)
                led = next(ref.part for ref in analysis.references if ref.part and ref.part.kind == "LED")
                self.assertEqual((led.terminal, led.ground, led.resistance), ("A", "K", 220.0))
        # The Wi-Fi example's log names reach the monitor's Logs list, and Preview takes none of it for a page.
        from main.core.log_channels import source_channels
        sketch = re.findall(r"```cpp\n(.*?)```", sketch_skills(micropython=False)["wifi-ota"], re.DOTALL)[0]
        folder = self.root / "WifiSketch"
        folder.mkdir()
        (folder / "WifiSketch.ino").write_text(sketch, encoding="utf-8")
        self.assertEqual(source_channels(folder), ["Setup", "Sensors", "Status"])
        self.assertEqual(extract_pages(sketch, "WifiSketch.ino"), [])

    def test_the_application_codebase_is_never_given_sketch_skills(self):
        from main.core import file_utils
        with patch.object(file_utils, "is_application_codebase_dir", return_value=True), \
                patch.object(file_utils, "_install_sketch_skills", side_effect=AssertionError("not in the codebase")):
            file_utils.ensure_hidden_read_first_md(self.sketch())

    def test_installed_agents_are_found_by_files_and_cached(self):
        from main.core import file_utils
        file_utils._installed_agents_cache = (0.0, frozenset())
        self.addCleanup(setattr, file_utils, "_installed_agents_cache", (0.0, frozenset()))
        with patch.object(ai_agents, "find_agent", side_effect=lambda agent_id: "/x" if agent_id == "claude" else None) as find:
            self.assertEqual(file_utils._installed_agent_ids(), {"opencode", "claude"})
            self.assertEqual(file_utils._installed_agent_ids(), {"opencode", "claude"})
        self.assertEqual(find.call_count, 4, "Four downloadable agents, checked once within the cache window")
        file_utils.forget_installed_agents()
        with patch.object(ai_agents, "find_agent", side_effect=lambda agent_id: "/x" if agent_id in ("claude", "codex") else None):
            self.assertEqual(file_utils._installed_agent_ids(), {"opencode", "claude", "codex"},
                             "A finished download is seen at once, not after the cache window")


class ContainmentChecks(unittest.TestCase):
    def test_the_agents_folder_is_never_shipped_replaced_or_cleaned(self):
        from src.modules import app_update, application_sources
        inside = ".ai-agents/ubuntu-x86_64/hermes/data/.env"
        self.assertTrue(app_update._preserve_local_path(PurePosixPath(inside)), "Updates keep it")
        self.assertFalse(application_sources.is_application_source(inside), "Releases and Bootstrap copies leave it out")
        for name, text in (("direct/build_release.py", "'.ai-agents'"), ("cleaner/ubuntu/maintenance.py", '".ai-agents"'),
                           ("cleaner/windows/maintenance.ps1", "'.ai-agents'")):
            self.assertIn(text, (ROOT / name).read_text(encoding="utf-8"), name)
        ignore = ROOT / ".gitignore"
        if ignore.is_file():
            self.assertIn("/.ai-agents/", ignore.read_text(encoding="utf-8").splitlines())


class PreferenceChecks(unittest.TestCase):
    def test_the_last_choice_is_remembered_and_unknown_values_are_ignored(self):
        saved = {}
        with patch("main.core.config._load_raw_config", side_effect=lambda: dict(saved)), \
                patch("main.core.config._save_raw_config", side_effect=lambda data: saved.update(data)) as save:
            self.assertEqual(ai_agents.last_agent(), "opencode")
            ai_agents.remember_agent("claude")
            self.assertEqual(ai_agents.last_agent(), "claude")
            ai_agents.remember_agent("claude")
            save.assert_called_once()
            ai_agents.remember_agent("no such agent")
            self.assertEqual(ai_agents.last_agent(), "claude")
            saved["shared"]["ai_assistant_agent"] = "retired"
            self.assertEqual(ai_agents.last_agent(), "opencode")
        with patch("main.core.config._load_raw_config", side_effect=OSError("locked")):
            ai_agents.remember_agent("codex")


if __name__ == "__main__":
    unittest.main(verbosity=2)
