#!/usr/bin/env python3
"""MCU Simulator's own setup. It runs at every start and installs what is missing.

The simulator needs other things than MCU Flasher, so this is a list of its own:

==================  ===============================================================
System libraries    Linux only: what Qt's window and code editor load (apt or dnf)
Python packages     Qt with WebEngine, psutil, requests: MCU Flasher's when it has
                    all of them, otherwise a private copy
Uno processor       ``prebuilt/avr-native``, one file for each Python version
ESP32 emulators     ``prebuilt/qemu-<system>-amd64.zip``
Arduino CLI         downloaded, on Linux with pyserial for the ESP32 compiler's own scripts
Uno compiler        Arduino AVR Boards and the Servo library, through Arduino CLI
ESP32 compiler      Espressif's Arduino core. It is large, so the window asks first
Menu entry          the applications menu, or the Start menu
==================  ===============================================================

Every download is pinned and checked against its SHA-256. The start has two steps,
because the setup window itself needs Qt:

1. ``bootstrap.py [arguments]`` on Linux, started by ``run.sh``, or ``--runtime`` on
   Windows, started by ``WINDOWS.exe``: the system, its libraries and Python packages.
2. ``bootstrap.py --window [arguments]``: everything else, in the setup window, which
   then starts ``main.py``.

``run.sh --setup`` does it all in a terminal without a window, and ``--setup esp32``
also installs the ESP32 compiler. Only the standard library is used until Qt is there.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
SIMULATOR = HERE.parent
ROOT = SIMULATOR.parent  # the MCU Flasher folder that holds SIMULATOR
for _path in (str(HERE), str(ROOT)):  # ROOT ends up first: its main package, not this folder's main.py
    if _path not in sys.path:
        sys.path.insert(0, _path)

from sim import host  # noqa: E402
from sim.avr import native_core_path  # noqa: E402

WINDOWS = host.WINDOWS
RUNTIME = host.PRIVATE_RUNTIME
SITE = RUNTIME / "site"
LOG = RUNTIME / "setup.log"
# The packages folder this start uses, for main.py. Windows' Python ignores PYTHONPATH.
SITE_VARIABLE = "MCU_SIM_SITE"
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
MB = 1024 * 1024

# Wheels that fit every Python from 3.10, so a Python update on Linux keeps them working.
_PYPI = "https://files.pythonhosted.org/packages/"
WHEELS = tuple((_PYPI + path, digest) for path, digest in ((
    ("d7/6e/afda9ab9c5a148af65ac154815b1a857407e35c3b9a629bf08bceb308ff2/shiboken6-6.12.1-cp310-abi3-win_amd64.whl",
     "2f1946526681a6b18c5cb9bc3dd40c30d1eb1e074d5ae092ab05ecdd9b50b8ff"),
    ("6f/f0/8db372b4730d9a847edd7c1007f23a468e5ee529a322a2e7d26fc788186f/pyside6_essentials-6.12.1-cp310-abi3-win_amd64.whl",
     "b5b31abbf2d5c64e8b756d81b198744ef62b0a3c47f0e33ca87523fdd369a9ea"),
    # The code editor: WebChannel comes with the add-ons, WebEngine is a wheel of its own.
    ("0a/26/fcf4afdbba5c9594b3dab24891363561ef1aafbcbd966914ab834923315e/pyside6_addons-6.12.1-cp310-abi3-win_amd64.whl",
     "14c5264550e47d0a0647cee989bb1568021c37c8cec976c39a492a14e9ca2bb7"),
    ("ee/09/342258fc4f1aa13ac3e7052a83d5ad92fdc2bbbceca6a7f47963efee08f8/pyside6_webengine-6.12.1.140-cp310-abi3-win_amd64.whl",
     "53e48784eb270d75e2f6551bcb7285a9774f2a645c75d9be1f001d45caea65b6"),
    ("b4/90/e2159492b5426be0c1fef7acba807a03511f97c5f86b3caeda6ad92351a7/psutil-7.2.2-cp37-abi3-win_amd64.whl",
     "eb7e81434c8d223ec4a219b5fc1c47d0417b12be7ea866e24fb5ad6e84b3d988"),
) if WINDOWS else (
    ("09/5d/9312919bf4b9697d55eab81345e7e549e0d45f0414452ef7624782f5721e/shiboken6-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl",
     "d03e14ac31e1c14929ac3962120000165a14d87ffef518c6b06457786c1b6f03"),
    ("84/58/7ecca315073e1ef37bacc1d5afcf005cb91a9ca1c98224d17cfd7bb252f4/pyside6_essentials-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl",
     "a00502f8690532b30eb5a40fc2b9268cb43448c668030812f29b542c09f5cec2"),
    ("dc/de/e479c2f6debdb365029c5e7270636732900d12fcecbe0d6ffb9b1cb0e511/pyside6_addons-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl",
     "c6a0f5f9a0b20ee3e90f0213ad91502d42d7537e462aa4f60b5ea4cd0c71acd3"),
    ("e0/7b/73f8ff53d41a89348ab63a83699662bda365810c3fe975f8169e4a255cfb/pyside6_webengine-6.12.1.140-cp310-abi3-manylinux_2_34_x86_64.whl",
     "f45705ea632c2d54fab512cb158b98e33a6fa7c682c31b5680191c3d67507572"),
    ("b5/70/5d8df3b09e25bce090399cf48e452d25c935ab72dad19406c77f4e828045/"
     "psutil-7.2.2-cp36-abi3-manylinux2010_x86_64.manylinux_2_12_x86_64.manylinux_2_28_x86_64.whl",
     "076a2d2f923fd4821644f5ba89f059523da90dc9014e85f8e45a5774ca5bc6f9"),
)) + (
    ("a0/f4/c67b0b3f1b9245e8d266f0f112c500d50e5b4e83cb6f3b71b6528104182a/requests-2.34.2-py3-none-any.whl",
     "2a0d60c172f83ac6ab31e4554906c0f3b3588d37b5cb939b1c061f4907e278e0"),
    ("2a/6c/4df62db7d535c9b55abf7dfc92f86f15234eb82f7f45ce9ffc2be9f70743/urllib3-2.8.1-py3-none-any.whl",
     "12e17a1ecf5a4b92c85b50e43c624b039033bf0ffadb98f77cd8e53fa57b0435"),
    ("6d/39/5eec3296860b94ac20bb8ed807725b88f6adfab3f343df592afd975f5f86/certifi-2026.11.20-py3-none-any.whl",
     "7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f"),
    ("30/a7/caf58945e4b58d65a2e1600a58874c054186ed409c4ea39de423a0862dcb/idna-3.22-py3-none-any.whl",
     "31a31af1332d71003834bba75d6ace36b5c68932a27e803d745d3fb0e78988e4"),
    ("d2/0d/07ab8eb9b7015274353eac2add4067bde1ab1b51912bbae505392905eedd/charset_normalizer-3.5.3-py3-none-any.whl",
     "96e268b0cbda016ac519513294fcd17032264085b600abaac58b93049477e132"),
))
CLI_VERSION = "1.6.1"
_CLI = f"https://github.com/arduino/arduino-cli/releases/download/v{CLI_VERSION}/arduino-cli_{CLI_VERSION}_"
ARDUINO_CLI = ((_CLI + "Windows_64bit.zip", "af2575009a30a0e7963985322857c8ec2439f8ed026c06f293219ee314f99d87") if WINDOWS else
               (_CLI + "Linux_64bit.tar.gz", "dfc19ec8da960ac5ab8b527a8964ce1ba9252b29bf025971c496efc3294f24c4"))
PYSERIAL = (_PYPI + "07/bc/587a445451b253b285629263eb51c2d8e9bcea4fc97826266d186f96f558/pyserial-3.5-py2.py3-none-any.whl",
            "c4451db6ba391ca6ca299fb3ec7bae67a5c55dde170964c7a14ceefec02f2cf0")
AVR_CORE, SERVO, ESP32_CORE = "arduino:avr@1.8.8", "Servo@1.3.0", "esp32:esp32@3.0.7"
ESP32_INDEX = "https://espressif.github.io/arduino-esp32/package_esp32_index.json"
QEMU = SIMULATOR / "prebuilt" / f"qemu-{host.TAG}.zip"
NATIVE_CORES = SIMULATOR / "prebuilt" / "avr-native"
# Everything the simulator imports from its Python packages.
PROBE = ("from PySide6 import QtNetwork, QtSvg, QtSvgWidgets, QtWebChannel, QtWebEngineCore, QtWebEngineWidgets, QtWidgets; "
         "import psutil, requests, PySide6; print(PySide6.__version__)")
# MCU Flasher's own files that the simulator runs on.
SHARED_FILES = ("main/qt/theme.py", "main/core/theme.py", "src/modules/runtime_resources.py", "src/modules/bootstrap_qt.py",
                "src/editor/bundle.js", "src/assets/simulator_icon.ico", "src/assets/simulator_icon.png")


class SetupError(RuntimeError):
    """Why the simulator cannot start, written for the person who started it."""


class Cancelled(Exception):
    """The person stopped an optional download."""


class Report:
    """What setup says: in the log file, and on the terminal unless a window shows it."""

    cancelled = threading.Event()

    def __init__(self, fresh: bool = False):
        self._lock = threading.Lock()
        self._file = None
        try:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            if fresh and LOG.is_file():
                os.replace(LOG, LOG.with_name("setup.previous.log"))
            self._file = LOG.open("a", encoding="utf-8", errors="replace")
        except OSError:
            pass  # Setup works without its log.

    def write(self, text: str) -> None:
        with self._lock:
            if self._file is not None:
                self._file.write(f"{time.strftime('%H:%M:%S')} {text}\n")
                self._file.flush()

    def log(self, text: str, tag: str = "normal") -> None:
        self.write(text)
        self.show(text, tag)

    def show(self, text: str, tag: str) -> None:
        print(text, flush=True)

    def section(self, text: str) -> None:
        self.log(text, "section")

    def status(self, text: str) -> None:
        pass

    def progress(self, percent: float) -> None:
        pass

    def live(self, action: str, item: str, detail: str = "", percent: int | None = None) -> None:
        """The one row that changes in place during a download."""

    def clear(self) -> None:
        pass

    def offer_esp32(self) -> bool:
        return False


# ── This computer ───────────────────────────────────────────────────────────

def _machine() -> str:
    """This computer's real processor. An x64 program on Windows for ARM is told AMD64."""
    if WINDOWS:
        import ctypes
        process, native = ctypes.c_ushort(), ctypes.c_ushort()
        try:
            kernel = ctypes.windll.kernel32
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            if kernel.IsWow64Process2(ctypes.c_void_p(kernel.GetCurrentProcess()), ctypes.byref(process), ctypes.byref(native)):
                return "amd64" if native.value == 0x8664 else f"machine {native.value:#06x}"
        except AttributeError:
            pass
    return platform.machine().lower()


def admit() -> str:
    """Name this system, or refuse one the simulator does not support."""
    if _machine() not in ("x86_64", "amd64") or sys.maxsize <= 2 ** 32:
        raise SetupError("MCU Simulator runs on 64-bit AMD and Intel computers (AMD64). ARM is not supported.")
    if WINDOWS:
        version = sys.getwindowsversion()
        if version.major < 10:
            raise SetupError("MCU Simulator requires Windows 10 or Windows 11.")
        return f"Windows {11 if version.build >= 22000 else 10} (build {version.build})"
    from src.modules.ubuntu_release import linux_distribution
    try:
        linux_distribution()
    except RuntimeError as error:
        raise SetupError(str(error).replace("MCU Flasher", "MCU Simulator")) from error
    return platform.freedesktop_os_release()["PRETTY_NAME"]


def check_folder() -> None:
    missing = [name for name in SHARED_FILES if not (ROOT / name).is_file()]
    if missing:
        raise SetupError("MCU Simulator is part of MCU Flasher and needs its complete folder. Missing: " + ", ".join(missing))


def need_space(megabytes: int, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(folder).free // MB
    if free < megabytes:
        raise SetupError(f"Setup needs {megabytes / 1000:.1f} GB of free space for {folder}, and {free / 1000:.1f} GB is free.")


def missing_libraries() -> list[str]:
    """The packages of the libraries that Qt loads and this Linux does not have."""
    import ctypes
    import ctypes.util
    from direct.ubuntu import preflight
    missing = []
    for name, package in preflight.system_libraries("amd64"):
        if name in ("usb-1.0", "udev"):
            continue  # MCU Flasher's uploads use these. The simulator has no USB.
        try:
            ctypes.CDLL(ctypes.util.find_library(name) or f"lib{name}.so.missing")
        except OSError:
            missing.append(package)
    return missing


def prepare_libraries(report: Report) -> None:
    missing = missing_libraries()
    if missing:
        from direct.ubuntu.system_setup import install_system_packages
        report.log("Installing system libraries: " + ", ".join(dict.fromkeys(missing)))
        try:
            install_system_packages(missing, env=clean_environment())
        except RuntimeError as error:
            raise SetupError(str(error).replace("MCU Flasher", "MCU Simulator")) from error
        if remaining := missing_libraries():
            raise SetupError("These system libraries are still missing: " + ", ".join(dict.fromkeys(remaining)))
    report.log("System libraries: ready", "ok")


# ── Downloads and programs ──────────────────────────────────────────────────

def clean_environment() -> dict[str, str]:
    environment = {key: value for key, value in os.environ.items() if not key.startswith("ARDUINO_")}
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    return environment


@contextmanager
def exclusive(report: Report):
    """One setup at a time: two starts at once would write the same files."""
    RUNTIME.mkdir(parents=True, exist_ok=True)
    with (RUNTIME / "setup.lock").open("a+b") as lock:
        if WINDOWS:
            import msvcrt

            def take() -> None:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def take() -> None:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        waiting = False
        while True:
            try:
                take()
                break
            except OSError:
                if not waiting:
                    report.log("Another MCU Simulator setup is running. Waiting for it…")
                    waiting = True
                time.sleep(.5)
        yield


def download(assets, folder: Path, report: Report, item: str) -> list[Path]:
    """Fetch (address, SHA-256) pairs together. A finished file is kept, so a second try only gets the rest."""
    folder.mkdir(parents=True, exist_ok=True)
    received, sizes, lock = {}, {}, threading.Lock()

    def show() -> None:
        with lock:
            done, total = sum(received.values()), sum(sizes.values())
        known = len(sizes) == len(assets) and total
        report.live("Downloading", item, f"{done // MB} of {total // MB} MB" if known else f"{done // MB} MB",
                    min(100, int(100 * done / total)) if known else None)

    def fetch(asset) -> Path:
        url, expected = asset
        target = folder / url.rsplit("/", 1)[-1]
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
            sizes[url] = received[url] = target.stat().st_size
            return target
        partial = target.with_name(target.name + ".part")
        for attempt in range(1, 4):
            digest = hashlib.sha256()
            received[url] = 0
            try:
                with urlopen(Request(url, headers={"User-Agent": "MCU-Simulator"}), timeout=45) as response, \
                        partial.open("wb") as stream:
                    sizes[url] = int(response.headers.get("Content-Length") or 0)
                    while chunk := response.read(256 * 1024):
                        if report.cancelled.is_set():
                            raise Cancelled
                        digest.update(chunk)
                        stream.write(chunk)
                        with lock:
                            received[url] += len(chunk)
                if digest.hexdigest() != expected:
                    raise OSError("the file did not match its published checksum")
                os.replace(partial, target)
                return target
            except OSError as error:
                report.write(f"{target.name}, try {attempt}: {error}")
                if attempt == 3:
                    raise SetupError(f"Could not download {target.name}: {error}. "
                                     "Check the internet connection, then start MCU Simulator again.") from error
                time.sleep(2 * attempt)

    with ThreadPoolExecutor(4) as pool:
        pending = [pool.submit(fetch, asset) for asset in assets]
        while not all(job.done() for job in pending):
            show()
            time.sleep(.2)
        report.clear()
        return [job.result() for job in pending]


def unpack(archive: Path, folder: Path) -> None:
    if archive.name.endswith(".tar.gz"):
        with tarfile.open(archive) as bundle:
            bundle.extractall(folder, filter="data")
        return
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(folder)
        if not WINDOWS:
            for entry in bundle.infolist():  # zipfile drops the permission to run a program.
                if entry.external_attr >> 16 & 0o111:
                    (folder / entry.filename).chmod(0o755)


def publish(prepared: Path, destination: Path) -> None:
    """Put a complete folder in place. The old one goes only after the new one is there."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    previous = destination.with_name(f"{destination.name}.old-{os.getpid()}")
    try:
        if destination.exists():
            destination.rename(previous)
        prepared.rename(destination)
    except OSError as error:
        if previous.exists() and not destination.exists():
            previous.rename(destination)
        raise SetupError(f"Could not replace {destination}: {error}. Close MCU Simulator, then start it again.") from error
    shutil.rmtree(previous, ignore_errors=True)


def answer(command: list[str], timeout: int = 60, env: dict[str, str] | None = None) -> str | None:
    """What a program prints, or None when it does not run here."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                stdin=subprocess.DEVNULL, timeout=timeout, env=env or clean_environment(), **QUIET)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


# ── Python packages ─────────────────────────────────────────────────────────

def _wheel_names() -> str:
    return "\n".join(url.rsplit("/", 1)[-1] for url, _digest in WHEELS)


def _runtimes() -> list[tuple[str, Path | None]]:
    """(Python, packages folder) to try. MCU Flasher's own packages come first, so Qt is not downloaded twice."""
    own = (sys.executable, SITE)
    if WINDOWS:
        shared = ROOT / "src" / "_python" / "Lib" / "site-packages"
        # Windows does not load programs from a network folder reliably.
        return [own] if str(ROOT).startswith("\\\\") else [(sys.executable, shared), own]
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    pythons = (os.environ.get("MCU_FLASHER_PYTHON"), data / "mcu-flasher/application/.venv-linux/bin/python",
               ROOT / ".venv-linux/bin/python")
    return [*((str(python), None) for python in pythons if python and os.access(python, os.X_OK)), own]


def _environment(site: Path | None) -> dict[str, str]:
    environment = clean_environment()
    environment.pop(SITE_VARIABLE, None)
    if site is not None:
        environment[SITE_VARIABLE] = str(site)
    return environment


def _packages_work(python: str, site: Path | None) -> str | None:
    if site is not None and not (site / "PySide6").is_dir():
        return None
    if site == SITE and (not (SITE / "wheels.txt").is_file() or (SITE / "wheels.txt").read_text("utf-8") != _wheel_names()):
        return None
    code = f"import sys; sys.path.insert(0, {str(site)!r}); {PROBE}" if site is not None else PROBE
    return answer([python, "-B", "-X", "utf8", "-c", code], 120)


def prepare_packages(report: Report) -> tuple[str, dict[str, str]]:
    """The Python that runs the simulator, and its environment."""
    for python, site in _runtimes():
        if version := _packages_work(python, site):
            report.log(f"Python packages: Qt {version} in {site or python}", "ok")
            return python, _environment(site)
    if sys.version_info < (3, 10):
        raise SetupError("MCU Simulator requires Python 3.10 or newer.")
    with exclusive(report):
        if not _packages_work(sys.executable, SITE):
            need_space(1500, RUNTIME)
            report.log("Downloading Qt and the code editor…")
            archives = download(WHEELS, RUNTIME / "downloads", report, "Qt and the code editor")
            with TemporaryDirectory(prefix="site-", dir=RUNTIME) as folder:
                prepared = Path(folder) / "site"
                for archive in archives:
                    report.live("Unpacking", archive.name.split("-")[0])
                    unpack(archive, prepared)
                (prepared / "wheels.txt").write_text(_wheel_names(), encoding="utf-8")
                publish(prepared, SITE)
            report.clear()
            shutil.rmtree(RUNTIME / "downloads", ignore_errors=True)
    version = _packages_work(sys.executable, SITE)
    if not version:
        failed = subprocess.run([sys.executable, "-B", "-c", f"import sys; sys.path.insert(0, {str(SITE)!r}); {PROBE}"],
                                capture_output=True, text=True, errors="replace", env=clean_environment(), **QUIET)
        raise SetupError("Qt was installed but does not start: " + (failed.stderr.strip().splitlines() or ["no reason given"])[-1])
    report.log(f"Python packages: Qt {version} in {SITE}", "ok")
    return sys.executable, _environment(SITE)


# ── The simulator's own tools ───────────────────────────────────────────────

def prepare_native_core(report: Report) -> None:
    """The fast Uno processor for this Python. Without one, the simulator uses its much slower Python version."""
    core = native_core_path()
    if not core.is_file():
        prebuilt = NATIVE_CORES / core.parent.name / core.name
        if not prebuilt.is_file():
            report.log(f"Uno processor: no fast version for Python {platform.python_version()}, so the Uno runs slowly", "warn")
            return
        core.parent.mkdir(parents=True, exist_ok=True)
        staged = core.with_name(f"{core.name}.{os.getpid()}")
        shutil.copyfile(prebuilt, staged)
        os.replace(staged, core)
    probe = f"import sys; sys.path.insert(0, {str(HERE)!r}); from sim.avr import core; print(core.__file__)"
    if answer([sys.executable, "-B", "-c", probe]) != str(core):
        raise SetupError(f"The Uno processor does not load: {core}")
    report.log("Uno processor: ready", "ok")


def prepare_qemu(report: Report) -> None:
    folder = RUNTIME / "qemu"
    note = folder / "archive.sha256"
    if not QEMU.is_file():
        raise SetupError(f"{QEMU} is missing. Keep the complete application folder together.")
    digest = hashlib.sha256(QEMU.read_bytes()).hexdigest()

    def version() -> str | None:
        found = [answer([str(folder / "bin" / f"qemu-system-{arch}{host.EXE}"), "--version"]) for arch in ("xtensa", "riscv32")]
        return found[0].splitlines()[0] if all(found) else None

    if not (note.is_file() and note.read_text("utf-8") == digest and version()):
        report.status("Unpacking the ESP32 emulators…")
        need_space(300, RUNTIME)
        with TemporaryDirectory(prefix="qemu-", dir=RUNTIME) as work:
            unpack(QEMU, Path(work))
            (Path(work) / "qemu" / note.name).write_text(digest, encoding="utf-8")
            publish(Path(work) / "qemu", folder)
        if not version():
            raise SetupError(f"The ESP32 emulators do not start: {folder}")
    report.log(f"ESP32 emulators: {version().replace('QEMU emulator version', 'QEMU')}", "ok")


def _cli() -> Path:
    return RUNTIME / "arduino-cli" / f"arduino-cli{host.EXE}"


def _cli_version() -> str | None:
    found = re.search(r"Version: (\S+)", answer([str(_cli()), "version"]) or "")
    return found and found[1]


def prepare_cli(report: Report) -> None:
    if _cli_version() != CLI_VERSION:
        need_space(100, RUNTIME)
        archive, = download((ARDUINO_CLI,), RUNTIME / "downloads", report, "Arduino CLI")
        with TemporaryDirectory(prefix="cli-", dir=RUNTIME) as work:
            unpack(archive, Path(work))
            _cli().parent.mkdir(parents=True, exist_ok=True)
            os.replace(Path(work) / _cli().name, _cli())
        if _cli_version() != CLI_VERSION:
            raise SetupError(f"Arduino CLI does not start: {_cli()}")
    probe = ["python3", "-c", "import serial; print(serial.__file__)"]
    if not WINDOWS and not (answer(probe, env={**os.environ, "PYTHONPATH": str(host.PYSERIAL)}) or "").startswith(str(host.PYSERIAL)):
        archive, = download((PYSERIAL,), RUNTIME / "downloads", report, "pyserial")
        with TemporaryDirectory(prefix="pyserial-", dir=RUNTIME) as work:
            unpack(archive, Path(work) / "new")
            publish(Path(work) / "new", host.PYSERIAL)
    report.log(f"Arduino CLI: {CLI_VERSION}", "ok")


def _arduino(report: Report, root: Path, item: str, *commands: tuple[str, ...]) -> None:
    """Run Arduino CLI commands that install into ``root``, and show what they download."""
    downloads = root / "downloads"
    for folder in (root / "data", downloads, root / "user"):
        folder.mkdir(parents=True, exist_ok=True)
    environment = clean_environment()
    environment.update(ARDUINO_DIRECTORIES_DATA=str(root / "data"), ARDUINO_DIRECTORIES_DOWNLOADS=str(downloads),
                       ARDUINO_DIRECTORIES_USER=str(root / "user"), ARDUINO_UPDATER_ENABLE_NOTIFICATION="false")
    for command in commands:
        process = subprocess.Popen([str(_cli()), *command, "--no-color"], env=environment, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **QUIET)
        lines: list[str] = []

        def read() -> None:
            for raw in process.stdout:
                if line := raw.decode("utf-8", "replace").strip():
                    lines.append(line)
                    report.write(line)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        while reader.is_alive():
            if report.cancelled.is_set():
                process.kill()
                reader.join()
                process.wait()
                raise Cancelled
            size = sum(path.stat().st_size for path in downloads.rglob("*") if path.is_file())
            doing = "Unpacking" if lines and lines[-1].startswith(("Installing", "Configuring")) else "Downloading"
            report.live(doing, item, f"{size // MB} MB so far" if size >= MB and doing == "Downloading" else "")
            reader.join(.4)
        report.clear()
        if process.wait():
            raise SetupError(f"Arduino CLI could not finish “{' '.join(command[:3])}”: {lines[-1] if lines else 'no reason given'}. "
                             "Check the internet connection, then start MCU Simulator again.")
    shutil.rmtree(downloads, ignore_errors=True)  # The tools are unpacked, so the archives can go.


def prepare_avr(report: Report) -> None:
    root = RUNTIME / "arduino-cli"
    if host.avr_data() is None:
        need_space(800, RUNTIME)
        _arduino(report, root, "Uno compiler", ("core", "update-index"), ("core", "install", AVR_CORE))
        if host.avr_data() is None:
            raise SetupError("Arduino CLI finished, but there is no Uno compiler for this computer.")
    libraries = host.avr_data().parent / "user" / "libraries"
    if not (libraries / "Servo" / "library.properties").is_file():
        _arduino(report, libraries.parents[1], "Servo library", ("lib", "update-index"), ("lib", "install", SERVO))
    report.log("Uno compiler: ready", "ok")


def without_esp32(sketch: str) -> bool:
    """Whether setup opens a sketch whose saved circuit has no ESP32 board, so that it need not ask."""
    path = Path(sketch)
    circuit = path / f"{path.name}.mcusim" if path.is_dir() else path.with_suffix(".mcusim")
    try:
        return '"esp32' not in circuit.read_text("utf-8")
    except (OSError, ValueError):
        return False


def prepare_esp32(report: Report, *, wanted: bool = False, sketch: str = "") -> None:
    if host.esp_arduino_data() is None:
        if not wanted and sketch and without_esp32(sketch):
            report.log("ESP32 compiler: not installed, and this circuit has no ESP32 board", "dim")
            return
        if not (wanted or report.offer_esp32()):
            report.log("ESP32 compiler: not installed. Setup offers it again at the next start", "dim")
            return
        try:
            need_space(5000, host.ESP_RUNTIME)
            index = ("--additional-urls", ESP32_INDEX)
            _arduino(report, host.ESP_RUNTIME, "ESP32 compiler", ("core", "update-index", *index),
                     ("core", "install", ESP32_CORE, *index))
        except Cancelled:
            report.log("ESP32 compiler: cancelled. Setup offers it again at the next start", "warn")
            return
        if host.esp_arduino_data() is None:
            raise SetupError("Arduino CLI finished, but there is no ESP32 compiler for this computer.")
    report.log("ESP32 compiler: ready", "ok")


def add_menu_entry(report: Report) -> None:
    """The simulator's name and icon in the applications or Start menu. A problem here never stops the start."""
    try:
        done = _start_menu() if WINDOWS else _applications_menu()
    except Exception as error:
        report.log(f"Menu entry: {error}", "warn")
    else:
        report.log("Menu entry: " + done, "ok")


def _start_menu() -> str:
    from src.modules import start_menu
    link = start_menu.entry_path(name="MCU Simulator")
    icon = start_menu.local_icon(ROOT / "src" / "assets" / "simulator_icon.ico")
    result = subprocess.run([sys.executable, "-I", start_menu.__file__, str(link), str(SIMULATOR / "WINDOWS.exe"), str(icon),
                             str(SIMULATOR), host.APP_ID, "Build Arduino sketches and simulate the circuit"],
                            capture_output=True, text=True, errors="replace", timeout=start_menu.WRITE_SECONDS, **QUIET)
    if result.returncode:
        raise SetupError((result.stderr.strip().splitlines() or ["the Start menu entry was not written"])[-1])
    return "in the Start menu"


def _applications_menu() -> str:
    from direct.ubuntu.install_desktop import register_simulator
    folder = register_simulator(ROOT, Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"))
    return "in the applications menu" if folder == str(SIMULATOR) else f"already there for {folder}"


STEPS = (("Uno processor", prepare_native_core), ("ESP32 emulators", prepare_qemu), ("Arduino CLI", prepare_cli),
         ("Uno compiler", prepare_avr), ("ESP32 compiler", prepare_esp32), ("Menu entry", add_menu_entry))


def prepare_tools(report: Report, *, esp32: bool = False, sketch: str = "") -> None:
    """Everything after the Python packages. ``sketch`` opens afterwards."""
    with exclusive(report):
        for pattern in ("*.old-*", "qemu-*", "cli-*", "site-*", "pyserial-*"):
            for leftover in RUNTIME.glob(pattern):
                shutil.rmtree(leftover, ignore_errors=True)  # From a setup that was closed halfway.
        for number, (name, step) in enumerate(STEPS):
            report.status(f"{name}…")
            report.progress(100 * number / len(STEPS))
            if step is prepare_esp32:
                step(report, wanted=esp32, sketch=sketch)
            else:
                step(report)
        shutil.rmtree(RUNTIME / "downloads", ignore_errors=True)
    report.progress(100)


# ── Starting ────────────────────────────────────────────────────────────────

class Notice(Report):
    """Linux's small native progress window, until Qt is there to show the real one."""

    def __init__(self):
        super().__init__(fresh=True)
        self._window = None
        self._zenity = shutil.which("zenity") if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") else None

    def _tell(self, text: str) -> None:
        if self._zenity is None:
            return
        if self._window is None:
            self._window = subprocess.Popen(
                [self._zenity, "--progress", "--pulsate", "--no-cancel", "--auto-close", "--width=520",
                 "--title=MCU Simulator BETA", "--text=" + text], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        try:
            self._window.stdin.write(f"# {text.replace('&', '&amp;').replace('<', '&lt;')}\n")
            self._window.stdin.flush()
        except (OSError, ValueError):
            pass  # The window is only a view.

    def show(self, text: str, tag: str) -> None:
        super().show(text, tag)
        if tag == "normal":  # A finished check is no news. Only real work opens the window.
            self._tell(text)

    def live(self, action, item, detail="", percent=None) -> None:
        self._tell(f"{action} {item}" + (f" ({detail})" if detail else ""))

    def close(self) -> None:
        if self._window is not None:
            try:
                self._window.stdin.close()
                self._window.wait(3)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                self._window.kill()

    def fail(self, text: str) -> None:
        self.write(f"Setup failed: {text}")
        self.close()
        print(text, file=sys.stderr, flush=True)
        if self._zenity:
            subprocess.run([self._zenity, "--error", "--title=MCU Simulator BETA", "--width=560", "--no-markup",
                            f"--text={text}\n\nLog: {LOG}"], check=False, stderr=subprocess.DEVNULL)


class Lines(Report):
    """Plain lines for a terminal, or for WINDOWS.exe, which shows the last one."""

    _shown = ""

    def live(self, action, item, detail="", percent=None) -> None:
        text = f"{action} {item}" + (f" ({detail})" if detail else "")
        # A terminal keeps every line, so it gets one for each tenth.
        step = text if WINDOWS else f"{action} {item} {percent // 10 if percent is not None else ''}"
        if step != self._shown:
            self._shown = step
            print(text, flush=True)


def _first_step(report: Report) -> tuple[str, dict[str, str]]:
    system = admit()
    report.log(f"MCU Simulator BETA setup on {system}, Python {platform.python_version()}", "dim")
    check_folder()
    if not WINDOWS:
        if os.geteuid() == 0 and "--setup" not in sys.argv:
            raise SetupError("Start MCU Simulator from your normal account, without sudo.")
        prepare_libraries(report)
    return prepare_packages(report)


def main(argv: list[str]) -> int:
    mode, arguments = (argv[0], argv[1:]) if argv[:1] and argv[0] in ("--runtime", "--window", "--setup") else ("", argv)
    if mode == "--window":
        if site := os.environ.get(SITE_VARIABLE):
            sys.path.insert(0, site)
        import bootstrap_window
        return bootstrap_window.run(arguments)
    report = Lines(fresh=True) if mode else Notice()
    try:
        python, environment = _first_step(report)
        if mode == "--setup":
            if Path(python).resolve() != Path(sys.executable).resolve() and "MCU_SIM_SETUP" not in environment:
                # The Uno processor belongs to the Python that runs the simulator.
                environment["MCU_SIM_SETUP"] = "1"
                return subprocess.call([python, "-B", __file__, *argv], env=environment)
            prepare_tools(report, esp32=arguments[:1] == ["esp32"])
            report.log("MCU Simulator is ready", "ok")
            return 0
    except (SetupError, OSError, ValueError, zipfile.BadZipFile, tarfile.TarError, subprocess.SubprocessError) as error:
        if isinstance(report, Notice):
            report.fail(str(error))
        else:
            report.write(f"Setup failed: {error}")
            print(error, file=sys.stderr, flush=True)
        return 1
    if mode == "--runtime":
        # WINDOWS.exe starts the second step itself and passes this folder on.
        print(f"{SITE_VARIABLE}={environment[SITE_VARIABLE]}", flush=True)
        return 0
    report.close()
    os.execve(python, [python, "-B", __file__, "--window", *arguments], environment)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
