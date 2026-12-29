#!/usr/bin/env python3
"""MCU Simulator's own setup. It updates the installation and installs what is missing.

The simulator needs other things than MCU Flasher, so this is a list of its own:

==================  ===============================================================
App update          MCU Flasher's shared updater, when included in this copy
System libraries    Linux only: what Qt's window and code editor load (apt or dnf)
Python packages     Qt with WebEngine, psutil, requests, pyserial, cryptography:
                    MCU Flasher's when it has all of them, otherwise a private copy
Fast processors     The Uno's in ``prebuilt/avr-native``, the micro:bit's in
                    ``prebuilt/arm-native`` and the equations of the circuit in
                    ``prebuilt/solver-native``, one file for each Python version
ESP32 emulators     ``prebuilt/qemu-<system>-amd64.zip``
Arduino CLI         Private copy, MCU Flasher's copy, or on PATH. On Linux with
                    pyserial for the ESP32 compiler's own scripts
Uno compiler        Arduino AVR Boards from the bundled index, and pinned zips of the
                    libraries Servo and Keypad
ATtiny compiler     A pinned ATTinyCore archive. It uses the Uno compiler's avr-gcc
micro:bit compiler  A pinned archive of Arduino's nRF5 core and one of the xPack ARM compiler, and
                    the micro:bit's own runtime from ``prebuilt/microbit.zip``
ESP32 compiler      Espressif's core from the bundled index. The window asks first
Menu entries        the applications menu, or the Start menu
==================  ===============================================================

MicroPython needs no setup: the app reads it from ``prebuilt/micropython.zip`` and ``prebuilt/microbit.zip``.

Setup verifies the checksums of the tool archives it downloads directly. The start has two steps,
because the setup window itself needs Qt.

1. ``bootstrap.py [arguments]`` on Linux, started by ``run.sh``, or ``--runtime`` on
   Windows, started by ``WINDOWS.exe``: the system, its libraries and Python packages.
2. ``bootstrap.py --window [arguments]``: the update, then the tools, in the setup window,
   which starts ``main.py``. After an update, setup starts again from the new files.

``run.sh --setup`` checks for updates first and does it all in a terminal without a window.
``--setup esp32`` also installs the ESP32 compiler. Only the standard library is required until Qt is there.
"""

from __future__ import annotations

import hashlib
import importlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import traceback
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
SIMULATOR = HERE.parent
ROOT = SIMULATOR.parent  # the MCU Flasher folder that holds SIMULATOR
# ROOT first, always: its main package, not this folder's main.py. MCU Flasher's Python can start with ROOT on the path.
sys.path[:0] = [str(ROOT), str(HERE)]

from sim import host  # noqa: E402
from sim.native import core_path  # noqa: E402

WINDOWS = host.WINDOWS
if WINDOWS:
    # A damaged tool only fails its check: Windows' own message about it would stop setup until someone closes it.
    # As in MCU Flasher's Bootstrap. Every program started from here inherits it.
    import ctypes
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
RUNTIME = host.PRIVATE_RUNTIME
SITE = RUNTIME / "site"
LOG = RUNTIME / "setup.log"
# The packages folder this start uses, for main.py. Windows' Python ignores PYTHONPATH.
SITE_VARIABLE = "MCU_SIM_SITE"
UPDATE_MODULE = "src/modules/app_update.py"
UPDATE_STEP = "App update"
SOURCE_ARCHIVE = "https://codeload.github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/zip/refs/heads/main"
RESUME_UPDATE = "--resume-application-update"
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
MB = 1024 * 1024

_PYPI = "https://files.pythonhosted.org/packages/"
PYSERIAL = (_PYPI + "07/bc/587a445451b253b285629263eb51c2d8e9bcea4fc97826266d186f96f558/pyserial-3.5-py2.py3-none-any.whl",
            "c4451db6ba391ca6ca299fb3ec7bae67a5c55dde170964c7a14ceefec02f2cf0")
# Part of cryptography, and the only wheel here that fits one Python version.
_CFFI = ({(3, 14): ("a7/06/1c3e01e3ba14c39f6d10bfbac52753b7e22259e38088e5cfe1d704918690/cffi-2.1.1-cp314-cp314-win_amd64.whl",
                    "3222ba5d678f80a030e6afbcc33dc1ae5cb45facabb61cee2c7016b8432fde48")} if WINDOWS else {
    (3, 12): ("b1/db/dceb9dd5b231e1da801793f8acc9f3c52a7e1afe40bb1aae37e02b0faad5/"
              "cffi-2.1.1-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
              "c1453022f490d2459a11819d83ad1d586e9ff65a12ac3e705ffebd46d3685dcf"),
    (3, 13): ("95/95/86342356ff5953b3fb06f7ef7c5bee212d45e770abc7218d451b9148313c/"
              "cffi-2.1.1-cp313-cp313-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
              "a931079504ecc49efed7744c476a5c343a92fabf66dec2db95edb1b2fdc770e2"),
    (3, 14): ("e9/02/4e7d553a7ac4b4238b38b3c1b80d486e9d4436f8d2acbf87a0997fe3f402/"
              "cffi-2.1.1-cp314-cp314-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
              "b0431303acaea1089ad4b3e9ce4e6518193def1118d4073ca848635ee4ea2e96"),
}).get(sys.version_info[:2])
# The others fit every Python from 3.10, so a Python update on Linux keeps them working.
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
    ("f6/b6/a1faf3a27ae9405fb34b1713cc73b2d8a26b04d5c561578fa2e6ef3e5bb9/cryptography-50.0.2-cp39-abi3-win_amd64.whl",
     "4e81d95e5bafc2d6e34e4bed780e53e4d5b9a2f928573428aa4d35fbec1eb0de"),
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
    ("40/cf/6b5c8e2fd9202d98988ab7cb5cc5c991704c4ad55f492ff408e4969f83f1/cryptography-50.0.2-cp39-abi3-manylinux_2_34_x86_64.whl",
     "1981f1db4630889b9ef7803fadef12b056f428cb6b85c27ba57b774793b6093c"),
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
    *([_CFFI] if _CFFI else []),
)) + (PYSERIAL,)
CLI_VERSION = "1.6.1"
_CLI = f"https://github.com/arduino/arduino-cli/releases/download/v{CLI_VERSION}/arduino-cli_{CLI_VERSION}_"
ARDUINO_CLI = ((_CLI + "Windows_64bit.zip", "af2575009a30a0e7963985322857c8ec2439f8ed026c06f293219ee314f99d87") if WINDOWS else
               (_CLI + "Linux_64bit.tar.gz", "dfc19ec8da960ac5ab8b527a8964ce1ba9252b29bf025971c496efc3294f24c4"))
SERVO = ("https://downloads.arduino.cc/libraries/github.com/arduino-libraries/Servo-1.3.0.zip",
         "d25b0d77f10a810d24876c570410f32cc3129f9cc3d0370c861a278b969b4b38")
KEYPAD = ("https://github.com/Chris--A/Keypad/archive/refs/tags/3.1.1.zip",
          "1e3259135ad5b108fcba0b759d1cd850fac6eec42b2b42049958016f05901788")
ATTINY_CORE = ("https://SpenceKonde.github.io/ATTinyCore/ATTinyCore-1.5.2.tar.bz2",
               "35bb47dc378daea53524eca3fa3838a350a6cf3dde0f12f0117ce636a11f8eb3")
MICROBIT_CORE = ("https://github.com/sandeepmistry/arduino-nRF5/archive/refs/tags/0.8.0.zip",
                 "2ef1e03b89d369a9b7e4f8544ede2037befbe7ebfbf53fff6370f3136fb726fb")
_GCC = "https://github.com/xpack-dev-tools/arm-none-eabi-gcc-xpack/releases/download/v8.3.1-1.4/xpack-arm-none-eabi-gcc-8.3.1-1.4-"
ARM_GCC = ((_GCC + "win32-x64.zip", "2f415819d96a50eb8f75974718e57762d1476a9f9722f4661e43b034fffe1a27") if WINDOWS else
           (_GCC + "linux-x64.tar.gz", "31338c3b8bdb32d9082a857f6d65a57c033e7d6eba1662a30c7fb3e83ff46597"))
# Of the ARM compiler: debuggers, manuals and the libraries for other processors than the micro:bit's Cortex-M0.
ARM_UNUSED = re.compile(r"/(?:share|distro-info|install-tools|plugin)/|/bin/(?:[^/]*(?:gdb|gcov|gprof)|libpython)|"
                        r"/lib(?:/gcc/arm-none-eabi/[^/]+)?/(?:arm/|thumb/(?!v6-m))|/lto1")
AVR_CORE, ESP32_CORE = "arduino:avr@1.8.8", "esp32:esp32@3.0.7"
ESP32_INDEX = "https://espressif.github.io/arduino-esp32/package_esp32_index.json"
QEMU = SIMULATOR / "prebuilt" / f"qemu-{host.TAG}.zip"
NATIVE_CORES = SIMULATOR / "prebuilt"
MICROBIT_RUNTIME = SIMULATOR / "prebuilt" / "microbit.zip"
# Everything the simulator imports from its Python packages.
PROBE = ("from PySide6 import QtNetwork, QtSvg, QtSvgWidgets, QtWebChannel, QtWebEngineCore, QtWebEngineWidgets, QtWidgets; "
         "import psutil, requests, serial, PySide6; "  # serial and AESGCM: MCU Flasher's code for projects and Secret Keys
         + ("from cryptography.hazmat.primitives.ciphers.aead import AESGCM; " if _CFFI else "")
         + "print(PySide6.__version__)")
# MCU Flasher's own files that the simulator runs on.
SHARED_FILES = (UPDATE_MODULE, "main/qt/theme.py", "main/core/theme.py", "src/modules/runtime_resources.py", "src/modules/bootstrap_qt.py",
                "index_json/package_index.json", "index_json/package_esp32_index.json", "src/editor/bundle.js", "src/assets/simulator_icon.ico", "src/assets/simulator_icon.png")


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
                try:
                    self._file.write(f"{time.strftime('%H:%M:%S')} {text}\n")
                    self._file.flush()
                except OSError:
                    pass  # A log failure must not interrupt an update.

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
        if not Path(sys.base_prefix, "mcu-runtime.txt").is_file():
            raise SetupError("MCU Simulator runs only on MCU Flasher's own Python. Start it with WINDOWS.exe.")
        return f"Windows {11 if version.build >= 22000 else 10} (build {version.build})"
    from src.modules.ubuntu_release import linux_distribution
    try:
        linux_distribution()
    except RuntimeError as error:
        raise SetupError(str(error).replace("MCU Flasher", "MCU Simulator")) from error
    return platform.freedesktop_os_release()["PRETTY_NAME"]


def check_folder(report: Report) -> None:
    """The simulator is part of MCU Flasher and uses its files."""
    def missing() -> list[str]:
        return [name for name in SHARED_FILES if not (ROOT / name).is_file()]

    if missing() and not (ROOT / ".git").exists() and os.environ.get("MCU_FLASH_GUI_SKIP_UPDATES") != "1":
        restore_application(report)
    if gone := missing():
        raise SetupError("MCU Simulator is part of MCU Flasher and needs its complete folder. Missing: " + ", ".join(gone))


def restore_application(report: Report) -> None:
    """MCU Flasher is gone, and its updater with it. Download it, and add only the files that are not there."""
    report.log("MCU Flasher is missing. Downloading it again…")
    try:
        with TemporaryFile() as archive:
            with urlopen(Request(SOURCE_ARCHIVE, headers={"User-Agent": "MCU-Simulator"}), timeout=45) as response:
                while chunk := response.read(256 * 1024):
                    archive.write(chunk)
                    report.live("Downloading", "MCU Flasher", f"{archive.tell() // MB} MB")
            report.log("Putting the files back…")
            with zipfile.ZipFile(archive) as bundle:
                for entry in bundle.infolist():
                    name = entry.filename.partition("/")[2]
                    target = ROOT / name
                    # installers/ holds only Git LFS pointers here, and the phone app's source runs on no desktop.
                    if (entry.is_dir() or ".." in Path(name).parts or target.exists()
                            or name.startswith(("installers/", "MCU_Flasher_APK/"))):
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    partial = target.with_name(target.name + ".part")
                    with bundle.open(entry) as source, partial.open("wb") as stream:
                        shutil.copyfileobj(source, stream)
                    if entry.external_attr >> 16 & 0o111:
                        partial.chmod(0o755)
                    os.replace(partial, target)
    except (OSError, zipfile.BadZipFile) as error:
        raise SetupError(f"MCU Flasher could not be downloaded again: {error}. "
                         "Check the internet connection, then start MCU Simulator again.") from error
    importlib.invalidate_caches()  # Python remembers which modules a folder had.


def restore_programs(report: Report) -> None:
    """MCU Flasher's updater puts back a program that is gone, in the background."""
    from src.modules import app_update
    config = app_update._read_json(ROOT / "src/dbs/bootstrap_config.json", limit=app_update.MAX_METADATA_BYTES)
    if note := app_update.restore_missing_programs(ROOT, config):
        report.log(note, "warn")


def need_space(megabytes: int, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(folder).free // MB
    if free < megabytes:
        raise SetupError(f"Setup needs {megabytes / 1000:.1f} GB of free space for {folder}, and {free / 1000:.1f} GB is free.")


# ── Application updates ────────────────────────────────────────────────────

def _workspace_is_running() -> bool:
    try:
        from src.modules.crash_detector import running_sessions
        sessions = running_sessions(ROOT)
        if not WINDOWS:
            return bool(sessions)
        return any(session.get("installation_root") == str(ROOT).casefold() for session in sessions)
    except Exception:
        return False  # Session records are advisory, as in MCU Flasher's launcher.


def _launcher_has_exited() -> bool:
    if not WINDOWS:
        return True
    try:
        import psutil
    except ImportError:
        return True  # Direct terminal setup can run before the Python packages are installed.
    try:
        parent = psutil.Process().parent()
        if parent is not None and Path(parent.exe()).resolve() == SIMULATOR / "WINDOWS.exe":
            parent.wait(timeout=5)  # Windows holds the executable open until the launcher exits.
    except psutil.NoSuchProcess:
        pass
    except (psutil.Error, OSError):
        return False
    return True


def _other_window_is_open() -> bool:
    """Look for Simulator, Lite and older MCU Flasher windows without session records."""
    try:
        import psutil
    except ImportError:
        return False
    lite = ROOT / "LITE-MODE" / ("WINDOWS.exe" if WINDOWS else "UBUNTU")
    launchers = (lite, SIMULATOR / "WINDOWS.exe") if WINDOWS else (lite,)
    scripts = (HERE / "main.py", ROOT / "mcu_flash_gui.py", ROOT / "main" / "mcu_flash_gui.py")
    for process in psutil.process_iter(["name", "exe"]):
        try:
            name = (process.info["name"] or "").casefold()
            if name == lite.name.casefold() and (exe := process.info["exe"]) and Path(exe).resolve() in launchers:
                return True
            if "python" in name:
                for argument in process.cmdline()[1:]:
                    path = Path(argument)
                    if path.name.casefold() in ("mcu_flash_gui.py", "main.py"):
                        path = path if path.is_absolute() else Path(process.cwd()) / path
                        if path.resolve() in scripts:
                            return True
        except (psutil.Error, OSError, ValueError):
            pass  # The process may have closed, or belong to another user.
    return False


def update_application(report: Report, *, resumed: bool = False) -> bool:
    """Use the shared source updater. Return true when setup needs to start again."""
    if resumed:
        report.log(f"{UPDATE_STEP}: installed", "ok")
        return False
    try:
        from src.modules import app_update
        config = app_update._read_json(ROOT / "src/dbs/bootstrap_config.json", limit=app_update.MAX_METADATA_BYTES)
        if not app_update.automatic_updates_enabled(config):
            report.log(f"{UPDATE_STEP}: turned off", "dim")
            return False
        if reason := app_update.update_skip_reason(ROOT):
            report.write(reason)
            report.log(f"{UPDATE_STEP}: skipped", "dim")
            return False
        if _workspace_is_running():
            report.log(f"{UPDATE_STEP}: another window is open", "dim")
            return False

        report.status(f"{UPDATE_STEP}…")
        report.log("Checking for updates…", "dim")
        if WINDOWS:
            from src.modules.https_trust import ensure_https_trust
            ensure_https_trust()
        git_timeout = app_update.git_check_timeout()
        outcome = []

        def check() -> None:
            try:
                outcome.append(app_update.check_for_update(ROOT, config=config,
                                                          timeout=app_update.STARTUP_CHECK_TIMEOUT_SECONDS,
                                                          git_timeout=git_timeout))
            except Exception as error:
                outcome.append(app_update.UpdateCheck("unavailable", detail=str(error)))

        # DNS can outlast the request timeout.
        checker = threading.Thread(target=check, daemon=True)
        checker.start()
        checker.join(app_update.STARTUP_CHECK_BUDGET_SECONDS + git_timeout)
        if not outcome:
            raise TimeoutError("The update check timed out.")
        checked = outcome[0]
        if checked.detail:
            report.write(checked.detail)
        if checked.status == "current":
            report.log(f"{UPDATE_STEP}: up to date", "ok")
            return False
        if checked.status != "available" or checked.candidate is None:
            report.log(f"{UPDATE_STEP}: check unavailable", "dim")
            return False
        if report.cancelled.is_set():
            return False
        if not _launcher_has_exited() or _workspace_is_running() or _other_window_is_open():
            report.log(f"{UPDATE_STEP}: another window is open", "dim")
            return False
        report.status("Preparing update…")
        report.log("Installing an update…", "dim")

        def progress(update: app_update.TransferProgress) -> None:
            percent = round(update.percent) if update.percent is not None else None
            detail = " · ".join(filter(None, (f"{percent}%" if percent is not None else "", update.detail)))
            report.live(update.phase, "", detail, percent)

        app_update.apply_source_update(ROOT, checked.candidate, report=report.write, progress=progress,
                                       cancelled=report.cancelled.is_set)
    except Exception as error:
        report.write(f"App update: {type(error).__name__}: {error}")
        report.log(f"{UPDATE_STEP}: will try again on a later start", "warn")
        return False
    report.log(f"{UPDATE_STEP}: installed", "ok")
    return True


def restart_after_update(arguments: list[str]) -> int:
    """Start the new setup at its normal entry point with the original arguments."""
    try:
        if not WINDOWS:
            command = ["/bin/bash", str(SIMULATOR / "run.sh"), RESUME_UPDATE, *arguments]
            return os.execv(command[0], command)
        if arguments[:1] == ["--setup"]:
            return subprocess.call([sys.executable, "-B", "-X", "utf8", __file__, RESUME_UPDATE, *arguments])
        subprocess.Popen([str(SIMULATOR / "WINDOWS.exe"), RESUME_UPDATE, *arguments])
        return 0
    except OSError as error:
        raise SetupError("The update is installed. Start MCU Simulator again to finish setup.") from error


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


def unpack(archive: Path, folder: Path, unused: re.Pattern | None = None) -> None:
    """Unpack an archive, without the files whose path matches ``unused``."""
    wanted = lambda name: unused is None or not unused.search(name)
    if ".tar." in archive.name:
        with tarfile.open(archive) as bundle:
            bundle.extractall(folder, [entry for entry in bundle if wanted(entry.name)], filter="data")
        return
    with zipfile.ZipFile(archive) as bundle:
        entries = [entry for entry in bundle.infolist() if wanted(entry.filename)]
        bundle.extractall(folder, entries)
        if not WINDOWS:
            for entry in entries:  # zipfile drops the permission to run a program.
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
        # Windows does not load programs from a network folder reliably.
        shared = () if str(ROOT).startswith("\\\\") else (ROOT / "env", ROOT / "src" / "_python")
        return [*((sys.executable, folder / "Lib" / "site-packages") for folder in shared), own]
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    pythons = (data / "mcu-flasher/application/.venv-linux/bin/python", ROOT / ".venv-linux/bin/python")
    return [*((str(python), None) for python in pythons if os.access(python, os.X_OK)), own]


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
    """The fast processors and equations for this Python. Without one, the simulator uses its much slower Python version."""
    slow = []
    for board, name in ("Uno", "avr"), ("micro:bit", "arm"), ("circuit", "solver"):
        core = core_path(HERE / "sim" / name)
        if not core.is_file():
            prebuilt = NATIVE_CORES / f"{name}-native" / core.parent.name / core.name
            if not prebuilt.is_file():
                slow.append(board)
                continue
            core.parent.mkdir(parents=True, exist_ok=True)
            staged = core.with_name(f"{core.name}.{os.getpid()}")
            shutil.copyfile(prebuilt, staged)
            os.replace(staged, core)
        probe = f"import sys; sys.path.insert(0, {str(HERE)!r}); from sim.{name} import core; print(core.__file__)"
        if answer([sys.executable, "-B", "-c", probe]) != str(core):
            raise SetupError(f"The fast version of the {board} does not load: {core}")
    if slow:
        report.log(f"Fast processors: none for Python {platform.python_version()}, so the {' and the '.join(slow)} will be slow", "warn")
    else:
        report.log("Fast processors: ready", "ok")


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


def _cli_version() -> str | None:
    """The version of the Arduino CLI that builds use. Before 1.0 it took other options, so that one does not count."""
    found = re.search(r"Version: ([1-9]\d*\.\S+)", answer([host.arduino_cli() or "", "version"]) or "")
    return found and found[1]


def prepare_cli(report: Report) -> None:
    if not _cli_version():
        need_space(100, RUNTIME)
        cli = RUNTIME / "arduino-cli" / f"arduino-cli{host.EXE}"
        archive, = download((ARDUINO_CLI,), RUNTIME / "downloads", report, "Arduino CLI")
        with TemporaryDirectory(prefix="cli-", dir=RUNTIME) as work:
            unpack(archive, Path(work))
            cli.parent.mkdir(parents=True, exist_ok=True)
            os.replace(Path(work) / cli.name, cli)
        if not _cli_version():
            raise SetupError(f"Arduino CLI does not start: {cli}")
    probe = [sys.executable, "-c", "import serial; print(serial.__file__)"]
    if not WINDOWS and not (answer(probe, env={**os.environ, "PYTHONPATH": str(host.PYSERIAL)}) or "").startswith(str(host.PYSERIAL)):
        archive, = download((PYSERIAL,), RUNTIME / "downloads", report, "pyserial")
        with TemporaryDirectory(prefix="pyserial-", dir=RUNTIME) as work:
            unpack(archive, Path(work) / "new")
            publish(Path(work) / "new", host.PYSERIAL)
    report.log(f"Arduino CLI: {_cli_version()} in {Path(host.arduino_cli()).parent}", "ok")


def _arduino(report: Report, root: Path, item: str, *commands: tuple[str, ...]) -> None:
    """Run Arduino CLI commands that install into ``root``, and show what they download."""
    downloads = root / "downloads"
    for folder in (root / "data", downloads, root / "user"):
        folder.mkdir(parents=True, exist_ok=True)
    environment = clean_environment()
    environment.update(ARDUINO_DIRECTORIES_DATA=str(root / "data"), ARDUINO_DIRECTORIES_DOWNLOADS=str(downloads),
                       ARDUINO_DIRECTORIES_USER=str(root / "user"), ARDUINO_UPDATER_ENABLE_NOTIFICATION="false")
    for command in commands:
        process = subprocess.Popen([host.arduino_cli(), *command, "--no-color"], env=environment, stdin=subprocess.DEVNULL,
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


def _install_core(report: Report, root: Path, item: str, core: str, *options: str) -> None:
    """Install a board core with the indexes that come with MCU Flasher. Arduino signs its downloads of them, and
    Arduino CLI refuses one signed after the time this computer shows, which stopped setup on a PC whose clock ran late."""
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    for index in ("package_index.json", "package_esp32_index.json"):
        shutil.copyfile(ROOT / "index_json" / index, data / index)
    if not (data / "library_index.json").is_file():
        (data / "library_index.json").write_text('{"libraries": []}', encoding="utf-8")  # or the CLI downloads it
    install = ("core", "install", core, *options)
    try:
        _arduino(report, root, item, install)
    except SetupError as error:  # An index from before this core was published.
        report.write(str(error))
        _arduino(report, root, item, ("core", "update-index", *options), install)


def prepare_avr(report: Report) -> None:
    root = RUNTIME / "arduino-cli"
    if host.avr_data() is None:
        need_space(800, RUNTIME)
        _install_core(report, root, "Uno compiler", AVR_CORE)
        if host.avr_data() is None:
            raise SetupError("Arduino CLI finished, but there is no Uno compiler for this computer.")
    libraries = host.avr_data().parent / "user" / "libraries"
    if not (libraries / "Servo" / "library.properties").is_file():
        archive, = download((SERVO,), RUNTIME / "downloads", report, "Servo library")
        with TemporaryDirectory(prefix="servo-", dir=RUNTIME) as work:
            unpack(archive, Path(work))
            publish(Path(work) / archive.stem, libraries / "Servo")
    if not (libraries / "Keypad" / "library.properties").is_file():
        try:
            archive, = download((KEYPAD,), RUNTIME / "downloads", report, "Keypad library")
            with TemporaryDirectory(prefix="keypad-", dir=RUNTIME) as work:
                unpack(archive, Path(work))
                publish(next(Path(work).iterdir()), libraries / "Keypad")
        except SetupError as error:  # everything else works without it
            report.log(f"Keypad library: not installed. Setup tries again at the next start. {error}", "warn")
    if host.attiny_core() is None:
        report.status("ATtiny compiler…")
        archive, = download((ATTINY_CORE,), RUNTIME / "downloads", report, "ATtiny compiler")
        with TemporaryDirectory(prefix="attiny-", dir=RUNTIME) as work:
            unpack(archive, Path(work))
            name, version = archive.name.removesuffix(".tar.bz2").split("-")
            publish(Path(work) / f"{name}-{version}", host.avr_data() / "packages" / name / "hardware" / "avr" / version)
    report.log("AVR compilers: ready for the Arduino Uno and ATtiny", "ok")


def prepare_microbit(report: Report) -> None:
    """The compiler for micro:bit sketches. The simulator works without it, so a failed download only leaves a note."""
    if host.microbit_core() is None:
        try:
            need_space(600, RUNTIME)
            core, gcc = download((MICROBIT_CORE, ARM_GCC), RUNTIME / "downloads", report, "micro:bit compiler")
            with TemporaryDirectory(prefix="microbit-", dir=RUNTIME) as work:
                # Short folder names: the compiler's headers are nested deeply, and Windows stops at 260 characters.
                for folder, archive, destination, unused in (
                        (Path(work, "0"), gcc, RUNTIME / "arm-gcc", ARM_UNUSED),
                        (Path(work, "1"), core, host.avr_data() / "packages/sandeepmistry/hardware/nRF5" / core.stem, None)):
                    report.live("Unpacking", "micro:bit compiler")
                    unpack(archive, folder, unused)
                    publish(next(folder.iterdir()), destination)
            report.clear()
        except SetupError as error:
            report.log(f"micro:bit compiler: not installed. Setup tries again at the next start. {error}", "warn")
            return
        if host.microbit_core() is None:
            report.log("micro:bit compiler: it does not start on this computer", "warn")
            return
    folder = host.avr_data() / "packages" / "dal"
    note = folder / "archive.sha256"
    if not MICROBIT_RUNTIME.is_file():
        raise SetupError(f"{MICROBIT_RUNTIME} is missing. Keep the complete application folder together.")
    digest = hashlib.sha256(MICROBIT_RUNTIME.read_bytes()).hexdigest()
    if not (note.is_file() and note.read_text("utf-8") == digest and host.microbit_runtime()):
        with TemporaryDirectory(prefix="microbit-", dir=RUNTIME) as work:
            unpack(MICROBIT_RUNTIME, Path(work))
            (Path(work) / "dal" / note.name).write_text(digest, encoding="utf-8")
            publish(Path(work) / "dal", folder)
    report.log("micro:bit compiler: ready", "ok")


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
            _install_core(report, host.ESP_RUNTIME, "ESP32 compiler", ESP32_CORE, "--additional-urls", ESP32_INDEX)
        except Cancelled:
            report.log("ESP32 compiler: cancelled. Setup offers it again at the next start", "warn")
            return
        if host.esp_arduino_data() is None:
            raise SetupError("Arduino CLI finished, but there is no ESP32 compiler for this computer.")
    report.log("ESP32 compiler: ready", "ok")


def add_menu_entries(report: Report) -> None:
    """MCU Simulator, MCU Flasher and MCU Lite in the applications or Start menu. A problem never stops the start."""
    try:
        done = _start_menu() if WINDOWS else _applications_menu()
    except Exception as error:
        report.log(f"Menu entries: {error}", "warn")
    else:
        report.log("Menu entries: " + done, "ok")


def _start_menu() -> str:
    from src.modules import start_menu
    problems = [message for written, message in (start_menu.ensure_entry(ROOT, name=name) for name in start_menu.PROGRAMS)
                if not written]
    if problems:
        raise SetupError(" ".join(problems))
    return "all three programs are in the Start menu"


def _applications_menu() -> str:
    from direct.ubuntu.install_desktop import register_programs
    names = register_programs(ROOT, Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"))
    return ", ".join(names) + " in the applications menu"


STEPS = (("Fast processors", prepare_native_core), ("ESP32 emulators", prepare_qemu), ("Arduino CLI", prepare_cli),
         ("AVR compilers", prepare_avr), ("micro:bit compiler", prepare_microbit), ("ESP32 compiler", prepare_esp32), ("Menu entries", add_menu_entries))


def prepare_tools(report: Report, *, esp32: bool = False, sketch: str = "") -> None:
    """Everything after the Python packages. ``sketch`` opens afterwards."""
    with exclusive(report):
        for pattern in ("*.old-*", "qemu-*", "cli-*", "site-*", "pyserial-*", "servo-*", "keypad-*", "attiny-*", "microbit-*"):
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

def _message(text: str, icon: int, title: str = "MCU Simulator BETA") -> None:
    """Windows' own message box. It needs no Qt and stays in front of other windows until someone closes it."""
    ctypes.windll.user32.MessageBoxW(None, text, title, icon | 0x10000)


class Notice(Report):
    """Linux's small native progress window, until Qt is there to show the real one. On Windows only an error."""

    def __init__(self, fresh: bool = True):
        super().__init__(fresh=fresh)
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
        elif WINDOWS:
            _message(f"{text}\n\nLog: {LOG}", 0x10)


class Lines(Report):
    """Plain lines for a terminal, or for WINDOWS.exe, which shows the last one."""

    _shown = ""

    def live(self, action, item, detail="", percent=None) -> None:
        text = f"{action} {item}".rstrip() + (f" ({detail})" if detail else "")
        # A terminal keeps every line, so it gets one for each tenth.
        step = text if WINDOWS else f"{action} {item} {percent // 10 if percent is not None else ''}"
        if step != self._shown:
            self._shown = step
            print(text, flush=True)


def _first_step(report: Report, system: str) -> tuple[str, dict[str, str]]:
    report.log(f"MCU Simulator BETA setup on {system}, Python {platform.python_version()}", "dim")
    if not WINDOWS:
        if os.geteuid() == 0 and "--setup" not in sys.argv:
            raise SetupError("Start MCU Simulator from your normal account, without sudo.")
        prepare_libraries(report)
    return prepare_packages(report)


def repair(error: Exception, arguments: list[str], resumed: bool) -> int:
    """The setup window installs the updates, so a release whose window cannot open gets the next one here."""
    report, notice = Notice(fresh=False), "MCU Simulator BETA repair"
    report.write("".join(traceback.format_exception(error)))
    text = "The setup window could not open. MCU Simulator looks for an update that repairs it, and then opens again by itself."
    report.log(text)
    if WINDOWS:
        # WINDOWS.exe leaves as soon as this program shows a window, and only then can an update replace it.
        threading.Thread(target=_message, args=(text, 0x40, notice), daemon=True).start()
    try:
        if update_application(report, resumed=resumed):
            report.close()
            return restart_after_update(arguments)
    except SetupError as problem:
        error = problem
    if WINDOWS:
        user32 = ctypes.windll.user32
        user32.PostMessageW(user32.FindWindowW(None, notice), 0x10, 0, 0)  # WM_CLOSE: the answer replaces it.
    report.fail(f"MCU Simulator could not open: {error}\n\nEvery start looks for an update that repairs it.")
    return 1


def main(argv: list[str]) -> int:
    resumed = RESUME_UPDATE in argv
    argv = [argument for argument in argv if argument != RESUME_UPDATE]
    mode, arguments = (argv[0], argv[1:]) if argv[:1] and argv[0] in ("--runtime", "--window", "--setup") else ("", argv)
    if mode == "--window":
        if site := os.environ.get(SITE_VARIABLE):
            sys.path.insert(0, site)
        try:
            import bootstrap_window
            return bootstrap_window.run(arguments, resumed=resumed)
        except Exception as error:
            return repair(error, arguments, resumed)
    continuing_setup = "MCU_SIM_SETUP" in os.environ
    fresh = not (resumed or continuing_setup)
    report = Lines(fresh=fresh) if mode else Notice(fresh=fresh)
    try:
        check_folder(report)
        system = admit()
        if mode == "--setup" and not continuing_setup:
            if update_application(report, resumed=resumed):
                return restart_after_update(argv)
            restore_programs(report)
        python, environment = _first_step(report, system)
        if mode == "--setup":
            if Path(python).resolve() != Path(sys.executable).resolve() and "MCU_SIM_SETUP" not in environment:
                # The fast processors belong to the Python that runs the simulator.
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
    os.execve(python, [python, "-B", __file__, "--window", *([RESUME_UPDATE] if resumed else []), *arguments], environment)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
