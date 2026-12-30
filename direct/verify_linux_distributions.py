#!/usr/bin/env python3
"""Linux distribution adapters, with fake package managers only.

Never installs a package, authenticates, opens a dialog or starts the application.
Real Fedora and Linux Mint userlands need a real machine; no CI runs them any more.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from direct.ubuntu import arm_qt5, fedora_packages, launch, preflight, system_setup
from src.modules import ubuntu_release as release

FEDORA = {"ID": "fedora", "VERSION_ID": "44"}
MINT = {"ID": "linuxmint", "ID_LIKE": "ubuntu debian", "VERSION_ID": "22.3", "UBUNTU_CODENAME": "noble"}
UBUNTU = {"ID": "ubuntu", "VERSION_ID": "24.04"}


def host(record):
    return patch.object(release.platform, "freedesktop_os_release", return_value=record)


class PackageTables(unittest.TestCase):
    def test_fedora_checks_exactly_the_libraries_and_tools_ubuntu_checks(self):
        for fedora, ubuntu in ((fedora_packages.SYSTEM_LIBRARIES, preflight.SYSTEM_LIBRARIES),
                               (fedora_packages.ARM_SYSTEM_LIBRARIES, preflight.ARM_SYSTEM_LIBRARIES),
                               (fedora_packages.SYSTEM_TOOLS, preflight.SYSTEM_TOOLS)):
            self.assertEqual([name for name, _ in fedora], [name for name, _ in ubuntu])
        self.assertEqual(fedora_packages.CLIPBOARD_PACKAGES, preflight.CLIPBOARD_PACKAGES)

    def test_every_processor_gets_the_libraries_of_both_displays(self):
        for record in (UBUNTU, MINT, FEDORA):
            for architecture in ("amd64", "arm64"):
                with self.subTest(record["ID"], architecture=architecture), host(record):
                    names = [name for name, _ in preflight.system_libraries(architecture)]
                    self.assertEqual(len(names), len(set(names)))
                    self.assertLessEqual({"xcb-cursor", "xkbcommon-x11", "xcb-icccm", "xcb-keysyms", "EGL",  # X11
                                          "wayland-client", "wayland-cursor", "wayland-egl"}, set(names))

    def test_no_ubuntu_package_name_reaches_fedora_setup(self):
        ubuntu_only = {package for _, package in preflight.SYSTEM_LIBRARIES + preflight.ARM_SYSTEM_LIBRARIES}
        ubuntu_only |= {"python3-venv", "build-essential", "libsecret-tools", *arm_qt5.SYSTEM_PACKAGES}
        ubuntu_only -= {"bash", "git"}
        self.assertFalse(ubuntu_only & system_setup.ALLOWED_FEDORA_PACKAGES)
        with host(FEDORA), patch.object(preflight, "host_architecture", return_value="arm64"):
            command = preflight.system_install_command()
        self.assertTrue(command.startswith("sudo dnf install "))
        self.assertFalse(ubuntu_only & set(command.split()))
        for name in ("libglvnd-egl", "systemd-libs", "libsecret", "git-core", "python3-qt5", "zlib-ng-compat"):
            self.assertIn(name, command.split())

    def test_mint_uses_the_noble_names_of_its_ubuntu_base(self):
        with host(MINT):
            self.assertEqual(preflight.system_libraries("amd64"), preflight.SYSTEM_LIBRARIES)
            self.assertEqual(preflight.system_tools(), preflight.SYSTEM_TOOLS)
            self.assertEqual(preflight.normalize_packages(["libasound2"]), ("libasound2t64",))


class PreflightOnEachDistribution(unittest.TestCase):
    def missing_everything(self, record, machine="x86_64"):
        with host(record), patch.object(preflight.sys, "version_info", (3, 14)), \
                patch.object(preflight.os, "uname", return_value=type("U", (), {"machine": machine})), \
                patch.object(preflight.importlib.util, "find_spec", return_value=None), \
                patch.object(preflight.shutil, "which", return_value=None), \
                patch.object(preflight.ctypes.util, "find_library", return_value=None), \
                patch.object(arm_qt5.PathFinder, "find_spec", return_value=None):
            with self.assertRaises(preflight.MissingSystemDependencies) as caught:
                preflight.host_preflight()
        return caught.exception

    def test_fedora_reports_only_its_own_packages_and_command(self):
        for machine, expected in (("x86_64", "libglvnd-egl"), ("aarch64", "python3-qscintilla-qt5")):
            with self.subTest(machine=machine):
                missing = self.missing_everything(FEDORA, machine)
                self.assertIn(expected, missing.packages)
                self.assertIn("python3", missing.packages)
                self.assertNotIn("python3-venv", missing.packages)
                self.assertLessEqual(set(missing.packages), system_setup.ALLOWED_FEDORA_PACKAGES)
                self.assertIn("Fedora system dependencies are missing", str(missing))
                self.assertIn("Fedora Bootstrap", str(missing))
                self.assertIn("sudo dnf install", str(missing))
                self.assertNotIn("apt", str(missing))

    def test_mint_reports_apt_packages_under_its_own_name(self):
        missing = self.missing_everything(MINT)
        self.assertIn("python3-venv", missing.packages)
        self.assertLessEqual(set(missing.packages), system_setup.ALLOWED_PACKAGES)
        self.assertIn("Linux Mint system dependencies are missing", str(missing))
        self.assertIn("sudo apt install", str(missing))

    def test_fedora_arm_viewer_uses_its_architecture_library_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            absent = Path(folder) / "ubuntu-dist-packages"
            with patch.object(arm_qt5, "SYSTEM_DIST_PACKAGES", absent):
                root = arm_qt5._system_packages_root()
                self.assertEqual(root, Path(f"/usr/lib64/python{sys.version_info[0]}.{sys.version_info[1]}/site-packages"))
                with patch.object(arm_qt5.PathFinder, "find_spec", return_value=None):
                    self.assertEqual(arm_qt5.missing_system_packages(fedora=True), arm_qt5.FEDORA_SYSTEM_PACKAGES)
            ubuntu = Path(folder) / "dist-packages"
            (ubuntu / "PyQt5").mkdir(parents=True)
            with patch.object(arm_qt5, "SYSTEM_DIST_PACKAGES", ubuntu):
                self.assertEqual(arm_qt5._system_packages_root(), ubuntu)
                with patch.object(arm_qt5.PathFinder, "find_spec", return_value=None):
                    self.assertEqual(arm_qt5.missing_system_packages(), arm_qt5.SYSTEM_PACKAGES)


class InstallCommands(unittest.TestCase):
    def install(self, record, packages, *, atomic=False, tools=True):
        calls = []

        def run(command, **_):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "ostree-booted"
            if atomic:
                marker.touch()
            with host(record), patch.object(system_setup.sys, "platform", "linux"), \
                    patch.object(system_setup.os, "geteuid", return_value=1000), \
                    patch.object(system_setup.os, "access", return_value=tools), \
                    patch.object(system_setup.sys.stdin, "isatty", return_value=True), \
                    patch.object(system_setup, "ATOMIC_MARKER", marker), \
                    patch.object(system_setup.subprocess, "run", side_effect=run):
                system_setup.install_system_packages(packages)
        return calls

    def test_fedora_installs_through_dnf_and_never_apt(self):
        calls = self.install(FEDORA, ["libglvnd-egl", "git-core"])
        self.assertEqual(len(calls), 1)
        command = calls[0]
        self.assertEqual(command[:3], ["/usr/bin/sudo", "/usr/bin/dnf", "install"])
        self.assertIn("--assumeyes", command)
        self.assertIn("--refresh", command)
        self.assertIn("--setopt=install_weak_deps=False", command)
        self.assertEqual(command[-2:], ["libglvnd-egl", "git-core"])
        self.assertNotIn("apt-get", " ".join(command))

    def test_mint_and_ubuntu_install_through_apt_get(self):
        for record in (MINT, UBUNTU):
            with self.subTest(record=record["ID"]):
                calls = self.install(record, ["git"])
                self.assertEqual([command[1] for command in calls], ["/usr/bin/apt-get", "/usr/bin/apt-get"])
                self.assertIn("update", calls[0])
                self.assertEqual(calls[1][-1], "git")
                self.assertIn("--no-install-recommends", calls[1])

    def test_each_distribution_refuses_another_distributions_package(self):
        for record, foreign in ((FEDORA, "python3-venv"), (MINT, "libglvnd-egl"), (UBUNTU, "git-core")):
            with self.subTest(record=record["ID"]):
                with self.assertRaisesRegex(RuntimeError, "unknown .* prerequisite package"):
                    self.install(record, [foreign])

    def test_fedora_atomic_gets_guidance_instead_of_a_failing_dnf(self):
        with self.assertRaisesRegex(RuntimeError, "rpm-ostree install git-core"):
            self.install(FEDORA, ["git-core"], atomic=True)

    def test_missing_package_manager_reports_the_manual_command(self):
        with self.assertRaisesRegex(RuntimeError, "Fedora's dnf.*\nsudo dnf install git-core"):
            self.install(FEDORA, ["git-core"], tools=False)


class SerialAccess(unittest.TestCase):
    """Bootstrap offers once to add the account to the serial group; nothing real runs."""

    def offer(self, *, needed=("dialout", None), marker_exists=False, returncode=0, elevation=("/usr/bin/pkexec",)):
        calls = []

        def run(command, **_):
            calls.append(command)
            return subprocess.CompletedProcess(command, returncode)

        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "state/mcu-flasher/serial-group-offered"
            if marker_exists:
                marker.parent.mkdir(parents=True)
                marker.touch()
            with patch.object(system_setup.sys, "platform", "linux"), \
                    patch.object(system_setup.os, "geteuid", return_value=1000), \
                    patch.object(system_setup, "_account", return_value="maker"), \
                    patch.object(system_setup, "serial_group_needed", side_effect=list(needed)), \
                    patch.object(system_setup, "_elevation", return_value=list(elevation) if elevation else None), \
                    patch.object(system_setup.os, "access", return_value=True), \
                    patch.object(system_setup.subprocess, "run", side_effect=run), \
                    patch("builtins.print") as printed:
                system_setup.ensure_serial_access(marker=marker)
                text = " ".join(str(call.args[0]) for call in printed.call_args_list)
                return calls, marker.exists(), text

    def test_member_is_left_alone(self):
        calls, marked, text = self.offer(needed=(None,))
        self.assertEqual(calls, [])
        self.assertFalse(marked)
        self.assertEqual(text, "")

    def test_missing_membership_is_added_through_the_administrator_prompt_once(self):
        calls, marked, text = self.offer()
        self.assertEqual(calls, [["/usr/bin/pkexec", str(system_setup.USERMOD), "-aG", "dialout", "maker"]])
        self.assertTrue(marked)
        self.assertIn("MCU Flasher picks it up when it opens", text)

    def test_declined_prompt_gives_the_manual_command(self):
        calls, marked, text = self.offer(needed=("dialout", "dialout"), returncode=126)
        self.assertEqual(len(calls), 1)
        self.assertTrue(marked)
        self.assertIn("sudo usermod -aG dialout $USER", text)

    def test_second_launch_never_asks_again(self):
        calls, _, text = self.offer(marker_exists=True)
        self.assertEqual(calls, [])
        self.assertIn("sudo usermod -aG dialout $USER", text)

    def test_no_administrator_prompt_only_explains(self):
        calls, marked, text = self.offer(elevation=None)
        self.assertEqual(calls, [])
        self.assertFalse(marked)
        self.assertIn("sudo usermod -aG dialout $USER", text)

    def port_state(self, members, *, readable=False):
        import grp
        import pwd
        from src.modules import platform_runtime
        group = grp.struct_group(("dialout", "x", 20, list(members)))
        account = pwd.struct_passwd(("maker", "x", 1000, 1000, "", "/home/maker", "/bin/bash"))
        stat = type("Stat", (), {"st_gid": 20})()
        patches = (patch.object(platform_runtime.sys, "platform", "linux"),
                   patch.object(platform_runtime.Path, "exists", return_value=True),
                   patch.object(platform_runtime.os, "access", return_value=readable),
                   patch.object(platform_runtime.os, "stat", return_value=stat),
                   patch.object(grp, "getgrgid", return_value=group),
                   patch.object(pwd, "getpwuid", return_value=account))
        return platform_runtime, patches

    def test_an_installed_app_offers_the_serial_group_when_the_port_refuses(self):
        # Installs that predate setup's one-time offer never ran it; the app asks instead.
        runtime, patches = self.port_state(["someone"])
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            self.assertEqual(runtime.serial_access_group("/dev/ttyACM0"), "dialout")
            self.assertIn("sudo usermod -aG dialout $USER", runtime.serial_access_hint("/dev/ttyACM0"))
        runtime, patches = self.port_state(["maker"])
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            # Already listed: reopening MCU Flasher picks the group up, so nothing is offered.
            self.assertIsNone(runtime.serial_access_group("/dev/ttyACM0"))
            self.assertIn("Close MCU Flasher and open it again", runtime.serial_access_hint("/dev/ttyACM0"))
        runtime, patches = self.port_state([], readable=True)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            self.assertIsNone(runtime.serial_access_group("/dev/ttyACM0"))
        self.assertIsNone(runtime.serial_access_group("192.168.4.1"))

    def regain(self, members, held, *, probe="20 1000", returncode=0, env=None):
        import grp
        import pwd
        from src.modules import platform_runtime as runtime
        group = grp.struct_group(("dialout", "x", 20, list(members)))
        account = pwd.struct_passwd(("maker", "x", 1000, 1000, "", "/home/maker", "/bin/bash"))
        result = type("Done", (), {"returncode": returncode, "stdout": probe})()
        environ = dict(env or {})
        with patch.object(runtime.sys, "platform", "linux"), \
                patch.object(runtime.os, "geteuid", return_value=1000), \
                patch.object(runtime.os, "getuid", return_value=1000), \
                patch.object(runtime.os, "getgroups", return_value=list(held)), \
                patch.object(runtime.os, "getgid", return_value=1000), \
                patch.object(runtime.os, "getegid", return_value=1000), \
                patch.dict(runtime.os.environ, environ, clear=True), \
                patch.object(grp, "getgrnam", side_effect=lambda name: group if name == "dialout" else (_ for _ in ()).throw(KeyError(name))), \
                patch.object(pwd, "getpwuid", return_value=account), \
                patch.object(runtime.shutil, "which", return_value="/usr/bin/sg"), \
                patch("subprocess.run", return_value=result) as run, \
                patch.object(runtime.os, "execv") as execv:
            wanted = runtime.serial_group_to_regain()
            runtime.regain_serial_group()
            marked = runtime.os.environ.get("MCU_FLASHER_SERIAL_GROUP")
        return wanted, run, execv, marked

    def test_a_group_joined_after_sign_in_is_picked_up_when_mcu_flasher_opens(self):
        # Mint: the account was added to dialout, but the desktop session predates it.
        wanted, run, execv, marked = self.regain(["maker"], [1000, 4, 27])
        self.assertEqual(wanted, "dialout")
        self.assertEqual(run.call_args.args[0], ["/usr/bin/sg", "dialout", "-c", "id -G"])
        self.assertIs(run.call_args.kwargs["stdin"], __import__("subprocess").DEVNULL)  # Never waits on a password.
        self.assertEqual(execv.call_args.args[0], "/usr/bin/sg")
        sg_argv = execv.call_args.args[1]
        self.assertEqual(sg_argv[:3], ["/usr/bin/sg", "dialout", "-c"])
        self.assertTrue(sg_argv[3].startswith("exec "))
        self.assertEqual(marked, "dialout")

    def test_the_group_is_never_regained_twice_or_without_need(self):
        for members, held, env in ((["maker"], [1000, 20], None), (["someone"], [1000], None),
                                   (["maker"], [1000], {"MCU_FLASHER_SERIAL_GROUP": "dialout"})):
            wanted, run, execv, _ = self.regain(members, held, env=env)
            self.assertIsNone(wanted)
            run.assert_not_called()
            execv.assert_not_called()
        # sg would ask for a password or did not give the group: carry on as before.
        for probe, code in (("1000", 0), ("", 1)):
            wanted, run, execv, marked = self.regain(["maker"], [1000], probe=probe, returncode=code)
            self.assertEqual(wanted, "dialout")
            execv.assert_not_called()
            self.assertIsNone(marked)

    def test_the_serial_group_offer_is_made_once_per_session(self):
        from main import web_bridge
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        events = []
        api.emit = lambda name, data: events.append((name, data))
        with patch("src.modules.platform_runtime.serial_access_group", return_value="dialout"):
            self.assertTrue(api._offer_serial_access("/dev/ttyACM0"))
            self.assertFalse(api._offer_serial_access("/dev/ttyACM0"))
        self.assertEqual(events, [("serial_access:needed", {"port": "/dev/ttyACM0", "group": "dialout"})])

    def test_group_membership_reads_the_group_database(self):
        import grp
        import pwd
        group = grp.struct_group(("dialout", "x", 20, ["someone"]))
        account = pwd.struct_passwd(("maker", "x", 1000, 1000, "", "/home/maker", "/bin/bash"))
        with patch.object(grp, "getgrnam", return_value=group), patch.object(pwd, "getpwnam", return_value=account):
            self.assertEqual(system_setup.serial_group_needed("maker"), "dialout")
            group.gr_mem.append("maker")
            self.assertIsNone(system_setup.serial_group_needed("maker"))


class NewerPython(unittest.TestCase):
    def source_files(self):
        for folder in ("main", "src/modules"):
            yield from (ROOT / folder).rglob("*.py")

    def test_thread_pools_come_from_their_defining_module(self):
        # Fedora 45 ships Python 3.15, whose concurrent.futures exposes the pool as a lazy
        # import. Inside the PySide6 process that form reached the caller unresolved, and
        # catalog loading failed with "'lazy_import' object is not callable".
        for path in self.source_files():
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                self.assertNotRegex(text, r"from concurrent\.futures import [^\n]*ThreadPoolExecutor")
                self.assertNotRegex(text, r"\bfutures\.ThreadPoolExecutor\b")


class Terminals(unittest.TestCase):
    def chosen(self, record):
        started = []
        available = {"ptyxis", "x-terminal-emulator", "gnome-terminal"}
        with host(record), patch.object(release.sys, "platform", "linux"), \
                patch.object(launch.sys, "platform", "linux"), \
                patch.object(launch.shutil, "which", side_effect=lambda name: name if name in available else None), \
                patch.object(launch.subprocess, "Popen", side_effect=lambda command, **_: started.append(command)):
            self.assertTrue(launch.bootstrap_terminal([], {}))
        return started[0][0]

    def test_terminal_preference_follows_the_distribution(self):
        self.assertEqual(self.chosen(FEDORA), "ptyxis")
        self.assertEqual(self.chosen({"ID": "ubuntu", "VERSION_ID": "26.04"}), "ptyxis")
        self.assertEqual(self.chosen(MINT), "x-terminal-emulator")
        self.assertEqual(self.chosen(UBUNTU), "x-terminal-emulator")


@unittest.skipUnless(sys.platform.startswith("linux"), "Native Bash fixtures")
class PythonRescueScript(unittest.TestCase):
    """A stripped desktop without Python recovers through its own package manager."""

    def rescue(self, release_text):
        audit = ROOT / "temp/audit/linux-distributions"
        audit.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=audit) as directory:
            fixture = Path(directory)
            folder = fixture / "direct/ubuntu"
            folder.mkdir(parents=True)
            os_release = fixture / "os-release"
            os_release.write_text(release_text)
            guard = (ROOT / "direct/ubuntu/release_guard.sh").read_text()
            quoted = "'" + str(os_release) + "'"
            (folder / "release_guard.sh").write_text(guard.replace("/etc/os-release", quoted).replace("/usr/lib/os-release", quoted))
            (folder / "architecture_guard.sh").write_text((ROOT / "direct/ubuntu/architecture_guard.sh").read_text())
            log = fixture / "sudo.log"
            sudo = fixture / "sudo"
            sudo.write_text("#!/bin/bash\nprintf '%s\\n' \"$*\" >> '" + str(log) + "'\n")
            sudo.chmod(0o700)
            tool = fixture / "tool"
            tool.write_text("#!/bin/bash\n")
            tool.chmod(0o700)
            script = (ROOT / "direct/ubuntu/run.sh").read_text()
            # This checkout's own path can contain spaces, so each substitute stays one shell word.
            for old, replacement in (("/usr/bin/python3", fixture / "absent-python"), ("/usr/bin/sudo", sudo),
                                     ("/usr/bin/dnf", tool), ("/usr/bin/apt-get", tool),
                                     ("/usr/bin/zenity", fixture / "no-dialog"), ("/usr/bin/kdialog", fixture / "no-dialog")):
                script = script.replace(old, "'" + str(replacement) + "'")
            run = folder / "run.sh"
            run.write_text(script)
            env = {name: value for name, value in os.environ.items() if name not in ("DISPLAY", "WAYLAND_DISPLAY")}
            result = subprocess.run(["bash", str(run), "--bootstrap-window"], capture_output=True, text=True,
                                    env=env, stdin=subprocess.DEVNULL, timeout=20)
            self.assertFalse(result.returncode == 0)
            return result.stdout + result.stderr, log.read_text() if log.exists() else ""

    def test_fedora_rescue_uses_dnf_and_only_python3(self):
        output, sudo = self.rescue("ID=fedora\nVERSION_ID=44\n")
        self.assertIn("Fedora Bootstrap will install python3.", output)
        self.assertIn("install --assumeyes --refresh --setopt=install_weak_deps=False", sudo)
        self.assertNotIn("python3-venv", sudo)
        self.assertEqual(len(sudo.splitlines()), 1)

    def test_mint_rescue_uses_apt_under_its_own_name(self):
        output, sudo = self.rescue('ID=linuxmint\nVERSION_ID="22.3"\nUBUNTU_CODENAME=noble\n')
        self.assertIn("Linux Mint Bootstrap will install python3 python3-venv.", output)
        self.assertIn("python3-venv", sudo)
        self.assertEqual(len(sudo.splitlines()), 2)  # update, then install.


if __name__ == "__main__":
    unittest.main(verbosity=2)
