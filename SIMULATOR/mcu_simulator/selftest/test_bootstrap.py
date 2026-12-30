"""The simulator's setup: which systems it takes, its shipped files, downloads, repair, and that it misses no package."""

import ast
import hashlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import tokenize
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import bootstrap
from sim import host
from sim.native import core_path

ARCHES = ("xtensa", "riscv32")


class Quiet(bootstrap.Report):
    """A report without a log file."""

    def __init__(self):
        self.lines, self.cancelled = [], threading.Event()

    def write(self, text):
        self.lines.append(text)


def refused(action, *words) -> None:
    try:
        action()
    except bootstrap.SetupError as error:
        assert all(word in str(error) for word in words), error
    else:
        raise AssertionError(f"This must be refused: {words}")


def test_admission() -> None:
    assert bootstrap.admit()
    for machine in ("aarch64", "arm64", "armv7l", "i686"):
        with patch.object(bootstrap, "_machine", lambda machine=machine: machine):
            refused(bootstrap.admit, "AMD64", "ARM is not supported")
    if not host.WINDOWS:
        from src.modules import ubuntu_release
        with patch.object(ubuntu_release, "linux_distribution", side_effect=RuntimeError("MCU Flasher needs Ubuntu")):
            refused(bootstrap.admit, "MCU Simulator needs Ubuntu")


def test_only_the_applications_python() -> None:
    if host.WINDOWS:
        with TemporaryDirectory() as folder, patch.object(sys, "base_prefix", folder):
            refused(bootstrap.admit, "only on MCU Flasher's own Python")
        return
    with TemporaryDirectory() as folder:
        other, script = Path(folder) / "bin" / "python3", Path(folder) / "mcu_simulator" / "bootstrap.py"
        for file, text in ((other, "#!/bin/sh\necho another Python\n"), (script, "import sys; print(sys.executable)\n")):
            file.parent.mkdir()
            file.write_text(text)
        other.chmod(0o755)
        shutil.copy(bootstrap.SIMULATOR / "run.sh", folder)
        ran = subprocess.run([Path(folder) / "run.sh"], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "PATH": f"{other.parent}:{os.environ['PATH']}"})
        assert ran.stdout == "/usr/bin/python3\n", ran
    print("Another Python on the PATH never runs")


def test_shipped_files() -> None:
    """Every supported Python has a fast processor for today's source, and the emulators have today's patch."""
    expected = {f"core.cpython-{tag}-x86_64-linux-gnu.so" for tag in ("312", "313", "314", "315")} | {"core.cp314-win_amd64.pyd"}
    for name in ("avr", "arm", "solver"):
        version = core_path(bootstrap.HERE / "sim" / name).parent.name
        cores = {path.name for path in (bootstrap.NATIVE_CORES / f"{name}-native" / version).glob("core.*")}
        assert cores == expected, f"Run build_avr.py: sim/{name} changed or a file is missing ({expected - cores})"
    for system, suffix in (("linux", ""), ("windows", ".exe")):
        with zipfile.ZipFile(bootstrap.SIMULATOR / "prebuilt" / f"qemu-{system}-amd64.zip") as bundle:
            names = set(bundle.namelist())
            assert {f"qemu/bin/qemu-system-{arch}{suffix}" for arch in ARCHES} <= names, system
            assert sum(name.endswith("rom.bin") for name in names) >= 3 and "qemu/COPYING" in names, system
            patched = bundle.read("qemu/esp32-gpio.patch").replace(b"\r\n", b"\n")
        assert patched == (bootstrap.SIMULATOR / "esp32-gpio.patch").read_bytes().replace(b"\r\n", b"\n"), \
            f"Run build-qemu.sh {system}: the patch changed"
    clean = lambda path: path.read_bytes().replace(b"\r\n", b"\n")
    with zipfile.ZipFile(bootstrap.SIMULATOR / "prebuilt" / "micropython.zip") as bundle:
        assert {"esp32.bin", "esp32s3.bin", "esp32c3.bin", "licenses/micropython.txt", "licenses/esp-idf.txt"} <= set(bundle.namelist())
        board = sorted((bootstrap.SIMULATOR / "micropython").glob("*"), key=lambda path: path.name)
        sources = b"".join(map(clean, (HERE / "esp32_link" / "link.c", HERE / "esp32_link" / "micropython.c", *board)))
        assert bundle.read("sources.sha256").decode().strip() == hashlib.sha256(sources).hexdigest(), "Run build-micropython.sh"
    with zipfile.ZipFile(bootstrap.MICROBIT_RUNTIME) as bundle:
        names = set(bundle.namelist())
        assert {"micropython/microbit.hex", "licenses/micropython.txt", "licenses/microbit-dal.txt"} <= names
        dal, runtime = bootstrap.SIMULATOR / "microbit_dal", "dal/hardware/dal/1/"
        shipped = {path: runtime + path.relative_to(dal / "platform").as_posix() for path in (dal / "platform").rglob("*.*") if path.is_file()}
        shipped |= {path: f"{runtime}dal/include/{path.name}" for path in (dal / "stand-ins").glob("*.h")}
        for path, name in shipped.items():
            assert name in names and bundle.read(name).replace(b"\r\n", b"\n") == clean(path), f"Run build-microbit.sh: {path.name} changed"
    for name in ("WINDOWS.exe", "UBUNTU", "LINUX_MINT", "FEDORA", "run.sh"):
        path = bootstrap.SIMULATOR / name
        assert path.is_file() and (host.WINDOWS or os.access(path, os.X_OK)), name
    bootstrap.check_folder(Quiet())


def newer_strings(source: str) -> list[int]:
    """The lines with an f-string that only Python 3.12 reads: with its own quotes or a backslash between its braces."""
    lines, strings, found = source.splitlines(True), [], []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        kind = tokenize.tok_name[token.type]
        if kind == "FSTRING_START":
            strings.append((token.string.lstrip("rRfF"), []))
        elif kind == "FSTRING_END":
            strings.pop()
        elif strings and kind == "OP" and token.string == "{":
            strings[-1][1].append(token.end)
        elif strings and kind == "OP" and token.string == "}" and strings[-1][1]:
            (row, column), (last, end) = strings[-1][1].pop(), token.start
            inside = lines[row - 1][column:end] if row == last else lines[row - 1][column:] + "".join(lines[row:last - 1]) + lines[last - 1][:end]
            if strings[-1][0] in inside or "\\" in inside:
                found.append(row)
    return found


def test_older_pythons() -> None:
    """Linux Mint 21 and Ubuntu 22.04 have Python 3.10, which has to read every file, also those of MCU Flasher."""
    assert newer_strings("""f'{" id='a'" if x else ""}'\n""") in ([1], []) and not newer_strings("""f"{x['a']:>{wide}}"\n""")
    flasher = HERE.parents[1]
    files = [*(path for folder in ("gui", "sim", "selftest", "assistant") for path in (HERE / folder).rglob("*.py")), *HERE.glob("*.py"),
             *(path for folder in ("main", "src/modules", "src/dbs", "direct") for path in (flasher / folder).rglob("*.py"))]
    assert len(files) > 300, len(files)
    for path in files:
        source = path.read_text("utf-8-sig")
        ast.parse(source, str(path), feature_version=(3, 10))
        assert not (lines := newer_strings(source)), f"Python 3.10 cannot read {path}, line {lines}"


def test_restored_folder() -> None:
    """MCU Flasher is gone: its files come back, and none that is still there changes."""
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(bootstrap, "ROOT", Path(folder) / "app"), \
            patch.dict(os.environ, {"MCU_FLASH_GUI_SKIP_UPDATES": "0"}):
        archive, kept = Path(folder) / "main.zip", bootstrap.ROOT / "README.md"
        with zipfile.ZipFile(archive, "w") as bundle:
            for name in (*bootstrap.SHARED_FILES, "README.md", "installers/driver.exe", "../../escaped"):
                bundle.writestr(f"MCU-Flasher-main/{name}", name)
            script = zipfile.ZipInfo("MCU-Flasher-main/direct/ubuntu/run.sh")
            script.external_attr = 0o755 << 16
            bundle.writestr(script, "#!/bin/sh")
        kept.parent.mkdir()
        kept.write_text("mine")
        with patch.object(bootstrap, "SOURCE_ARCHIVE", archive.as_uri()):
            (bootstrap.ROOT / ".git").touch()
            refused(lambda: bootstrap.check_folder(Quiet()), "complete folder", bootstrap.UPDATE_MODULE)
            (bootstrap.ROOT / ".git").unlink()
            bootstrap.check_folder(Quiet())
        assert kept.read_text() == "mine" and not (bootstrap.ROOT / "installers").exists()
        assert sorted(path.name for path in Path(folder).iterdir()) == ["app", "main.zip"]
        assert host.WINDOWS or os.access(bootstrap.ROOT / "direct/ubuntu/run.sh", os.X_OK)
        assert not list(bootstrap.ROOT.rglob("*.part"))
        (bootstrap.ROOT / bootstrap.UPDATE_MODULE).unlink()
        with patch.object(bootstrap, "SOURCE_ARCHIVE", (Path(folder) / "gone.zip").as_uri()):
            refused(lambda: bootstrap.check_folder(Quiet()), "could not be downloaded", "internet")


def test_no_package_is_missed() -> None:
    """Whatever the simulator imports is Python's own, this checkout's, or in the list that setup installs."""
    installed = {url.rsplit("/", 1)[-1].split("-")[0].lower() for url, _digest in bootstrap.WHEELS}
    known = {"PySide6" if "pyside6_essentials" in installed else "", *installed} | {"shiboken6"}
    known.add("win32gui")  # MCU Flasher's. On Windows the AI tab looks for it, and says so when it is not there.
    local = {path.stem for path in HERE.iterdir()} | {"src", "main", "direct"} | \
            {path.stem for path in (bootstrap.ROOT / "src" / "modules").iterdir()}
    for path in [*HERE.glob("*.py"), *HERE.glob("gui/**/*.py"), *HERE.glob("sim/**/*.py")]:
        if path.name == "build_avr.py":
            continue  # Only for whoever changes the processor. It fetches its own tools.
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import) else
                     [node.module] if isinstance(node, ast.ImportFrom) and not node.level else [])
            for name in names:
                top = name.split(".")[0]
                assert top in sys.stdlib_module_names or top in local or top in known, f"{path.name} imports {name}"
    load = (f"import runpy; runpy.run_path({str(HERE / 'bootstrap.py')!r}); "
            "from src.modules import app_update; app_update.git_check_timeout()")
    subprocess.run([sys.executable, "-I", "-S", "-B", "-c", load], check=True)


def test_downloads() -> None:
    payload, requests = b"tool" * 100_000, []

    class Server(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            broken = self.path == "/flaky.zip" and requests.count(self.path) == 1
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload[:1000] if broken else payload)

        def log_message(self, *_arguments):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address, digest = f"http://127.0.0.1:{server.server_port}", hashlib.sha256(payload).hexdigest()
    with TemporaryDirectory() as folder, patch.object(bootstrap.time, "sleep", lambda _seconds, wait=threading.Event().wait: wait(.01)):
        folder = Path(folder)
        good, flaky = bootstrap.download(((address + "/good.zip", digest), (address + "/flaky.zip", digest)), folder, Quiet(), "test")
        assert good.read_bytes() == flaky.read_bytes() == payload and requests.count("/flaky.zip") == 2
        bootstrap.download(((address + "/good.zip", digest),), folder, Quiet(), "test")
        assert requests.count("/good.zip") == 1, "A finished file is not fetched again"
        refused(lambda: bootstrap.download(((address + "/bad.zip", "0" * 64),), folder, Quiet(), "test"), "bad.zip", "checksum")
        assert not (folder / "bad.zip").exists()
        stopped = Quiet()
        stopped.cancelled.set()
        try:
            bootstrap.download(((address + "/stopped.zip", digest),), folder, stopped, "test")
        except bootstrap.Cancelled:
            pass
        else:
            raise AssertionError("Closing the window stops a download")
    server.shutdown()


def test_repair() -> None:
    """A tool that is damaged, or left over from an older release, is put back."""
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(bootstrap, "RUNTIME", Path(folder)):
        report = Quiet()
        bootstrap.prepare_qemu(report)
        emulator = Path(folder) / "qemu" / "bin" / f"qemu-system-xtensa{host.EXE}"
        size = emulator.stat().st_size
        first = emulator.stat().st_mtime_ns
        bootstrap.prepare_qemu(report)
        assert emulator.stat().st_mtime_ns == first, "A working emulator is left alone"
        emulator.write_bytes(b"broken")
        bootstrap.prepare_qemu(report)
        assert emulator.stat().st_size == size
        assert [path.name for path in Path(folder).iterdir()] == ["qemu"], "Nothing is left behind"

        old, new = Path(folder) / "tool", Path(folder) / "work"
        old.mkdir()
        (old / "a").write_text("old")
        refused(lambda: bootstrap.publish(new, old), "Could not replace")
        assert (old / "a").read_text() == "old", "A failed swap keeps the old tool"


def test_compilers_without_arduinos_clock() -> None:
    """A PC whose clock runs late installs the Uno compiler: nothing asks Arduino for a freshly signed index."""
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(bootstrap, "RUNTIME", Path(folder)):
        data, asked = Path(folder) / "arduino-cli" / "data", []
        servo = Path(folder) / "Servo-1.3.0.zip"
        with zipfile.ZipFile(servo, "w") as archive:
            archive.writestr("Servo-1.3.0/library.properties", "name=Servo")
        with zipfile.ZipFile(Path(folder) / "3.1.1.zip", "w") as archive:
            archive.writestr("Keypad-3.1.1/library.properties", "name=Keypad")
        (attiny := Path(folder) / "source/ATTinyCore-1.5.2").mkdir(parents=True)
        (attiny / "platform.txt").write_text("name=ATTinyCore")
        with tarfile.open(Path(folder) / "ATTinyCore-1.5.2.tar.bz2", "w:bz2") as archive:
            archive.add(attiny, attiny.name)

        def arduino(_report, _root, _item, *commands):
            asked.extend(command[:2] for command in commands)
            assert (data / "package_index.json").stat().st_size > 1_000_000 and (data / "library_index.json").is_file()
            data.joinpath("packages").mkdir(exist_ok=True)

        def installed():
            return data if (data / "packages").is_dir() else None

        with patch.object(bootstrap, "_arduino", arduino), patch.object(host, "avr_data", installed), \
                patch.object(bootstrap, "need_space"), patch.object(
                    bootstrap, "download", side_effect=lambda assets, *_: [Path(folder) / Path(assets[0][0]).name]) as fetched:
            bootstrap.prepare_avr(Quiet())
            bootstrap.prepare_avr(Quiet())
        assert asked == [("core", "install")] and fetched.call_count == 3, asked
        assert all((Path(folder) / f"arduino-cli/user/libraries/{name}/library.properties").is_file() for name in ("Servo", "Keypad"))
        assert (data / "packages/ATTinyCore/hardware/avr/1.5.2/platform.txt").is_file(), "The ATtiny compiler comes with it"
        shutil.rmtree(Path(folder) / "arduino-cli/user/libraries/Keypad")
        with patch.object(host, "avr_data", installed), patch.object(bootstrap, "download", side_effect=bootstrap.SetupError("offline")):
            bootstrap.prepare_avr(Quiet())  # the app starts without that library


def test_microbit_compiler() -> None:
    """Its compiler goes into short folders without the parts that a micro:bit never needs. A failed download only leaves a note."""
    deep = "arm-none-eabi/include/c++/8.3.1/ext/pb_ds/detail/cc_hash_table_map_/constructor_destructor_no_store_hash_fn_imps.hpp"
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(bootstrap, "RUNTIME", Path(folder) / "runtime"):
        runtime, data, archives = bootstrap.RUNTIME, Path(folder) / "runtime/arduino-cli/data", []
        data.mkdir(parents=True)
        for name, files in (("0.8.0.zip", ("arduino-nRF5-0.8.0/platform.txt",)), ("arm-gcc.zip", (
                f"xpack-arm-none-eabi-gcc-8.3.1-1.4/{deep}", "xpack-arm-none-eabi-gcc-8.3.1-1.4/bin/arm-none-eabi-g++",
                "xpack-arm-none-eabi-gcc-8.3.1-1.4/share/doc/gcc.pdf", "xpack-arm-none-eabi-gcc-8.3.1-1.4/arm-none-eabi/lib/arm/libc.a"))):
            archives.append(Path(folder) / name)
            with zipfile.ZipFile(archives[-1], "w") as bundle:
                for file in files:
                    bundle.writestr(file, "")
        core = data / "packages/sandeepmistry/hardware/nRF5/0.8.0"
        unpacked, notes = [], []
        report = type("Report", (bootstrap.Report,), {"log": lambda self, text, level="": notes.append((text, level)), "live": lambda *a: None,
                                                      "clear": lambda self: None})()
        real = bootstrap.unpack
        with patch.object(bootstrap, "need_space"), patch.object(host, "avr_data", return_value=data), \
                patch.object(host, "microbit_core", lambda: core if (core / "platform.txt").is_file() else None), \
                patch.object(host, "arm_gcc", lambda: next(runtime.glob("arm-gcc/bin/arm-none-eabi-g++"), None)), \
                patch.object(bootstrap, "unpack", lambda archive, into, unused=None: (unpacked.append(into), real(archive, into, unused))):
            with patch.object(bootstrap, "download", side_effect=bootstrap.SetupError("No internet.")):
                bootstrap.prepare_microbit(report)
            assert notes.pop()[1] == "warn" and not unpacked
            with patch.object(bootstrap, "download", return_value=archives):
                bootstrap.prepare_microbit(report)
            assert len(unpacked) == 3, "The compiler, Arduino's core and the board's own runtime"
            assert host.microbit_runtime() is not None
            bootstrap.prepare_microbit(report)
            assert len(unpacked) == 3, "It is all there"
            (data / "packages/dal/archive.sha256").write_text("of an older Simulator", encoding="utf-8")
            bootstrap.prepare_microbit(report)
            assert len(unpacked) == 4, "An update brings a newer runtime"
        assert notes == [("micro:bit compiler: ready", "ok")] * 3, notes
        assert sorted(path.relative_to(runtime / "arm-gcc").as_posix() for path in (runtime / "arm-gcc").rglob("*") if path.is_file()) == [
            deep, "bin/arm-none-eabi-g++"]
        inside = max(len(str(path.relative_to(runtime))) for path in unpacked) + len(f"/xpack-arm-none-eabi-gcc-8.3.1-1.4/{deep}")
        assert len(r"C:\Users\a name of 20 letters\AppData\Local\Naph\MCU Simulator\windows-amd64\ ") + inside < 260, "Too long for Windows"


def test_flashers_arduino_cli() -> None:
    """The Arduino CLI that MCU Flasher installed is used, not downloaded again."""
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(bootstrap, "RUNTIME", Path(folder)), \
            patch.object(host, "PYSERIAL", Path(folder) / "pyserial"), patch.object(host, "arduino_cli", return_value="/flasher/arduino-cli"), \
            patch.object(bootstrap, "publish"), patch.object(bootstrap, "unpack"), \
            patch.object(bootstrap, "download", return_value=[Path(folder) / "pyserial.whl"]) as fetched:
        with patch.object(bootstrap, "answer", lambda command, *_a, **_k: "arduino-cli  Version: 1.3.1 Commit: x" if "version" in command else ""):
            report = Quiet()
            bootstrap.prepare_cli(report)
        assert all(call.args[0] != (bootstrap.ARDUINO_CLI,) for call in fetched.call_args_list), fetched.call_args_list
        assert any("1.3.1" in line for line in report.lines), report.lines
        for old in ("Version: 0.35.3 Commit: x", None):
            with patch.object(bootstrap, "answer", lambda command, *_a, old=old, **_k: old):
                assert not bootstrap._cli_version()


def test_menu_entries() -> None:
    from src.modules import start_menu
    assert start_menu.PROGRAMS["MCU Simulator"][3] == host.APP_ID, "the taskbar groups the windows with their entry"
    with patch.object(bootstrap, "WINDOWS", True), \
            patch.object(start_menu, "ensure_entry", side_effect=lambda root, name: (name != "MCU Lite", name)) as wrote:
        try:
            bootstrap._start_menu()
        except bootstrap.SetupError as error:
            assert str(error) == "MCU Lite", error
    assert [call.kwargs["name"] for call in wrote.call_args_list] == ["MCU Flasher", "MCU Lite", "MCU Simulator"]
    print("Setup lists all three programs in the Start menu, and names one that it could not write")


def test_private_python() -> None:
    """Windows' own Python leaves the script's folder off the import path, like -I does. MCU Flasher's start hook
    (src/modules/win_subprocess_hide.py) then puts MCU Flasher's folders on it, before any line of the Simulator."""
    import PySide6
    packages, root = Path(PySide6.__file__).parents[1], bootstrap.ROOT
    for hook in ([], [str(root / "src" / "modules"), str(root)]):
        for script, module in (("bootstrap.py", "bootstrap_window"), ("main.py", "gui.theme")):
            load = (f"import runpy, sys; sys.path[:0] = {hook!r}; sys.path.append({str(packages)!r}); "
                    f"runpy.run_path({str(HERE / script)!r}); import {module}")
            subprocess.run([sys.executable, "-I", "-B", "-c", load], check=True)


def test_broken_window() -> None:
    """Updates come through the setup window. A release whose window cannot open still gets the next one."""
    broken = SimpleNamespace(run=lambda *_arguments, **_options: 1 / 0)
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(bootstrap, "LOG", Path(folder) / "setup.log"), \
            patch.dict(sys.modules, bootstrap_window=broken), patch.object(bootstrap, "_message", create=True) as message, \
            patch.dict(os.environ, DISPLAY="", WAYLAND_DISPLAY=""), \
            patch.object(bootstrap, "restart_after_update", return_value=0) as restart, \
            patch.object(bootstrap, "update_application", return_value=True) as update:
        assert bootstrap.main(["--window", "my sketch"]) == 0
        restart.assert_called_once_with(["my sketch"])
        update.return_value = False  # Nothing newer: say why, and leave the whole story in the log.
        assert bootstrap.main(["--window", bootstrap.RESUME_UPDATE]) == 1
        restart.assert_called_once()
        assert update.call_args.kwargs == {"resumed": True}
        log = bootstrap.LOG.read_text(encoding="utf-8")
        assert "ZeroDivisionError" in log and "MCU Simulator could not open: division by zero" in log, log
        assert not host.WINDOWS or "division by zero" in message.call_args.args[0]


def test_updates() -> None:
    """The shared updater gates, installs and rolls back a whole installation without using the network."""
    from src.modules import app_update, crash_detector, https_trust
    policy = dict(MCU_FLASH_GUI_SKIP_UPDATES="0", MCU_FLASHER_DISABLE_APP_UPDATE="0", MCU_FLASHER_UPDATE_BRANCH="main")
    candidate = app_update.SourceCandidate(commit="b" * 40, branch="main")
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.dict(os.environ, policy):
        root, stage, state = (Path(folder).resolve() / name for name in ("install", "new source", "state"))
        launcher = "SIMULATOR/WINDOWS.exe"
        names = app_update.REQUIRED_SOURCE_FILES | {bootstrap.UPDATE_MODULE, launcher}
        for copy, text in ((root, "old"), (stage, "new")):
            for name in names:
                path = copy / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
        revision = root / app_update.BUNDLED_REVISION_FILE
        revision.parent.mkdir()
        revision.write_text(json.dumps(dict(repository=app_update.REPOSITORY, commit="a" * 40)), encoding="utf-8")

        replace = app_update._replace_file

        def locked(temporary, destination):
            if destination == root / launcher:
                raise PermissionError("Launcher file is in use")
            replace(temporary, destination)

        def check(**_options):
            return candidate

        with patch.object(bootstrap, "ROOT", root), patch.dict(os.environ, MCU_FLASHER_STATE_DIR=str(state)), \
                patch.object(crash_detector, "running_sessions", return_value=[]) as sessions, \
                patch.object(https_trust, "ensure_https_trust"), patch.object(app_update, "git_check_timeout", return_value=0), \
                patch.object(app_update, "_read_remote_commit", side_effect=check) as remote, \
                patch.object(app_update, "_branch_offers_newer_source", return_value=True), \
                patch.object(app_update, "_provide_windows_git", return_value=True), \
                patch.object(app_update, "_prepare_git_source", return_value=(stage, names)) as download, \
                patch.object(bootstrap, "_launcher_has_exited", return_value=True) as released, \
                patch.object(bootstrap, "_other_window_is_open", return_value=False):
            for switch in ("MCU_FLASH_GUI_SKIP_UPDATES", "MCU_FLASHER_DISABLE_APP_UPDATE"):
                with patch.dict(os.environ, {switch: "1"}):
                    assert not bootstrap.update_application(Quiet())
            config = revision.with_name("bootstrap_config.json")
            config.write_text('{"app_update_policy": "manual"}', encoding="utf-8")
            assert not bootstrap.update_application(Quiet())
            config.unlink()
            (root / ".git").touch()  # A worktree marker protects this copy too.
            assert not bootstrap.update_application(Quiet())
            (root / ".git").unlink()
            sessions.return_value = [{"pid": 10, "installation_root": str(root).casefold()}]
            assert not bootstrap.update_application(Quiet())
            sessions.assert_called_with(root)
            sessions.return_value = []
            remote.assert_not_called()

            remote.side_effect = app_update.ApplicationUpdateError("Offline")
            assert not bootstrap.update_application(Quiet())
            remote.side_effect = check
            released.return_value = False
            assert not bootstrap.update_application(Quiet()), "Wait for the launcher to release its file"
            released.return_value = True
            with patch.object(bootstrap, "_other_window_is_open", return_value=True):
                assert not bootstrap.update_application(Quiet()), "An open Simulator or Lite window defers the update"
            download.assert_not_called()

            with patch.object(app_update, "_replace_file", side_effect=locked):
                assert not bootstrap.update_application(Quiet())
            assert all((root / name).read_text("utf-8") == "old" for name in names), "A locked launcher rolls back"
            assert json.loads(revision.read_text("utf-8"))["commit"] == "a" * 40

            report, progress = Quiet(), []
            report.live = lambda *event: progress.append(event)
            assert bootstrap.update_application(report)
            assert progress[-1][-1] == 100, progress
            lock = app_update.update_state_path(root).with_name(app_update.UPDATE_LOCK_FILE)
            assert lock.is_file() and (root / launcher).read_text("utf-8") == "new"
            assert json.loads(revision.read_text("utf-8"))["commit"] == candidate.commit
            count = remote.call_count
            assert not bootstrap.update_application(Quiet(), resumed=True)
            assert remote.call_count == count, "Resuming setup does not check again"


def test_update_restart() -> None:
    """Terminal setup updates first, and both launchers restart with the same arguments."""
    import psutil
    resume, marker = bootstrap.RESUME_UPDATE, bootstrap.SITE_VARIABLE
    with patch.object(bootstrap, "admit", return_value="Test system"), patch.object(bootstrap, "Lines", return_value=Quiet()), \
            patch.object(bootstrap, "_first_step", return_value=(sys.executable, {marker: "Qt"})) as runtime, \
            patch.object(bootstrap, "prepare_tools") as tools, \
            patch.object(bootstrap, "update_application", return_value=True) as update, \
            patch.object(bootstrap, "restart_after_update", return_value=0) as restart, patch.dict(os.environ):
        os.environ.pop("MCU_SIM_SETUP", None)
        assert bootstrap.main(["--setup", "esp32"]) == 0
        runtime.assert_not_called()
        restart.assert_called_once_with(["--setup", "esp32"])
        update.return_value = False
        assert bootstrap.main([resume, "--setup", "esp32"]) == 0
        assert update.call_args.kwargs == {"resumed": True}
        tools.assert_called_once_with(update.call_args.args[0], esp32=True)
        update.reset_mock()
        assert bootstrap.main(["--runtime", resume]) == 0
        update.assert_not_called()

    arguments = ["--board", "uno", "My Blink.hex"]
    command = ["/bin/bash", str(bootstrap.SIMULATOR / "run.sh"), resume, *arguments]
    with patch.object(bootstrap, "WINDOWS", False), patch.object(os, "execv", return_value=0) as exe:
        assert bootstrap.restart_after_update(arguments) == 0
        exe.assert_called_once_with(command[0], command)
    with patch.object(bootstrap, "WINDOWS", True), patch.object(subprocess, "Popen") as launch, \
            patch.object(psutil, "Process") as process:
        parent = process.return_value.parent.return_value
        parent.exe.return_value = str(bootstrap.SIMULATOR / "WINDOWS.exe")
        assert bootstrap._launcher_has_exited()
        parent.wait.assert_called_once_with(timeout=5)
        parent.wait.side_effect = psutil.TimeoutExpired(5)
        assert not bootstrap._launcher_has_exited()
        assert bootstrap.restart_after_update(arguments) == 0
        launch.assert_called_once_with([str(bootstrap.SIMULATOR / "WINDOWS.exe"), resume, *arguments])
    source = (bootstrap.SIMULATOR / "launcher" / "windows.cs").read_text("utf-8")
    assert f'arguments[0] == "{resume}"' in source and '"--runtime", runtimeArguments' in source


def test_esp32_question() -> None:
    """A sketch whose circuit has only Unos opens without the question about the large ESP32 compiler."""
    with TemporaryDirectory() as folder, patch.object(host, "esp_arduino_data", return_value=None):
        project = Path(folder) / "My Blink"
        project.mkdir()
        circuit, asked = project / "My Blink.mcusim", []
        report = SimpleNamespace(log=lambda *_line: None, offer_esp32=lambda: asked.append(1))

        def asks(sketch) -> bool:
            asked.clear()
            bootstrap.prepare_esp32(report, sketch=sketch)
            return bool(asked)

        assert asks("") and asks(str(project)), "A new circuit can still get any board"
        circuit.write_text('{"boards": [{"type": "uno"}]}', "utf-8")
        assert not any(map(asks, (str(project), str(circuit), str(project / "My Blink.ino"))))
        circuit.write_text('{"boards": [{"type": "uno"}, {"type": "esp32s3"}]}', "utf-8")
        assert asks(str(project))


def test_window():
    """Every step has a trace on the board, the ESP32 offer waits for an answer, and a failure stays on screen."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import bootstrap_window as setup
    app = setup.theme.application(["test"])
    assert len(setup.STEPS) == len(setup.PINS) + 1 == 8, "The last trace goes to the bottom of the chip"
    source = Path(bootstrap.__file__).read_text("utf-8")
    for step in setup.STEPS:
        assert f'"{step}: ' in source, f"No line in setup finishes the row {step}"
    window = setup.SetupWindow()
    step = bootstrap.UPDATE_STEP
    assert tuple(window.board.states) == (step, *setup.STEPS)
    window.show_status(f"{step}…")
    window.show_live("Downloading, 50%", 50)
    assert window.board.active == step and window.board._percent == 50
    window.show_log(f"{step}: installed", "ok")
    assert window.board.states[step] == "done" and not window.board._clock.isActive()
    image = window.grab().toImage()
    assert window.windowFlags() & setup.Qt.WindowType.FramelessWindowHint
    assert image.pixelColor(0, 0).alpha() == 0 and image.pixelColor(image.rect().center()).alpha() == 255, "Round corners"

    def steps(install, fail=False):
        window = setup.SetupWindow()
        report = setup.WindowReport(window)
        report.write = lambda text: None
        window.show()
        answers = []

        def work():
            for step in setup.STEPS[:5]:
                report.status(f"{step}…")
                report.live("Downloading", f"the {step}", "1 of 2 MB", 50)
                report.log(f"{step}: ready", "ok")
            report.status("ESP32 compiler…")
            answers.append(report.offer_esp32())
            if not fail:
                report.log("ESP32 compiler: not installed. Setup offers it again", "dim")

        thread = threading.Thread(target=work)
        thread.start()
        while thread.is_alive() or (not fail and window.board.states["ESP32 compiler"] != "skipped"):
            app.processEvents()
            if window._answer is not None:
                assert window.board.states["AVR compilers"] == "done" and not window.notice.text() == ""
                (window.install_button if install else window.stop_button).click()
        assert answers == [install], answers
        return window

    window = steps(install=False)
    assert window.board.states["Menu entries"] == "waiting" and not window.board._clock.isActive()
    window.running = False
    window.close()
    window = steps(install=True, fail=True)
    window.finish(bootstrap.SetupError("No route to host"))
    assert window.isVisible() and not window.succeeded and "No route" in window.notice.text()
    assert window.board.states["ESP32 compiler"] == "failed" and window.stop_button.text() == "Close"
    window.close()
    assert not bootstrap.Report.cancelled.is_set(), "Closing after a failure cancels nothing"
    assert window.board.grab().width() == window.board.width()

    app.processEvents()
    arguments = ["My Blink.hex"]

    def cancel_update(report, *, resumed):
        report._tell(report._window.close)
        assert report.cancelled.wait(5)
        return True  # The files were already being replaced, so installation still finishes.

    with TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(bootstrap, "LOG", Path(folder) / "setup.log"), \
            patch.object(setup.theme, "application", return_value=app), \
            patch.object(bootstrap, "update_application", return_value=True) as update, \
            patch.object(bootstrap, "prepare_tools") as tools, \
            patch.object(bootstrap, "restart_after_update", return_value=0) as restart:
        assert setup.run(arguments) == 0
        restart.assert_called_once_with(arguments)
        app.processEvents()
        restart.reset_mock()
        update.side_effect = cancel_update
        with patch.object(bootstrap.Report, "cancelled", threading.Event()) as cancelled:
            assert setup.run(arguments) == 0 and cancelled.is_set()
        restart.assert_not_called()
        tools.assert_not_called()


if __name__ == "__main__":
    for test in (test_admission, test_only_the_applications_python, test_menu_entries, test_shipped_files, test_older_pythons,
                 test_restored_folder, test_no_package_is_missed, test_downloads, test_repair,
                 test_compilers_without_arduinos_clock, test_microbit_compiler, test_flashers_arduino_cli, test_private_python,
                 test_broken_window, test_updates, test_update_restart, test_esp32_question, test_window):
        test()
        print(test.__name__.removeprefix("test_").replace("_", " "), "passed")
