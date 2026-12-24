"""Per-sketch Python environments and the optional, pinned ESP-IDF installation."""
from __future__ import annotations

from collections import deque
from concurrent.futures.thread import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4
import zipfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from main.core import constants
from src.modules.platform_runtime import app_cache_dir, native_env_name

MICROPYTHON_VERSION = "1.29.0"
IDF_VERSION = "v5.5.2"
MPY_CROSS = "mpy-cross==1.29.0.post2"
PROGRAM_TOOLS = (MPY_CROSS, f"mpremote=={MICROPYTHON_VERSION}", "pyserial==3.5", "platformdirs==4.9.4")


@dataclass(frozen=True)
class Board:
    """A generic board from micropython.org/download: picker name, firmware ID and esptool chip."""

    name: str
    id: str
    chip: str


# Setup prepares each of these right after installing ESP-IDF, in this order.
BOARDS = (
    Board("ESP32 / WROOM", "ESP32_GENERIC", "esp32"),
    Board("ESP32-S2", "ESP32_GENERIC_S2", "esp32s2"),
    Board("ESP32-S3", "ESP32_GENERIC_S3", "esp32s3"),
    Board("ESP32-C2", "ESP32_GENERIC_C2", "esp32c2"),
    Board("ESP32-C3", "ESP32_GENERIC_C3", "esp32c3"),
    Board("ESP32-C5", "ESP32_GENERIC_C5", "esp32c5"),
    Board("ESP32-C6", "ESP32_GENERIC_C6", "esp32c6"),
    Board("ESP32-H2", "ESP32_GENERIC_H2", "esp32h2"),
    Board("ESP32-P4", "ESP32_GENERIC_P4", "esp32p4"),
    Board("ESP8266", "ESP8266_GENERIC", "esp8266"),
)
# A chip's eFuses can call for another build than its picker board's: an ESP32-S3 with 8 MB or more
# of PSRAM in its package (R8, R8V, R16V) has octal PSRAM, a mode ESP-IDF fixes at build time.
# Flash size needs no variant: MicroPython sizes its filesystem from the chip at every start.
VARIANTS = (Board("ESP32-S3 · Octal PSRAM", "ESP32_GENERIC_S3-SPIRAM_OCT", "esp32s3"),)
# Setup and Bootstrap prepare each of these, so no upload waits for its firmware.
FIRMWARE_TARGETS = BOARDS + VARIANTS
FIRMWARE_BOARDS = tuple(board.id for board in FIRMWARE_TARGETS)
# ESP-IDF builds the ESP32 family; ESP8266 runs MicroPython's official prebuilt firmware.
CHIPS = tuple(board.chip for board in BOARDS if board.chip != "esp8266")
# ESP-IDF stores cloned by earlier releases left out these chips' Bluetooth controller libraries.
_BT_LIBS = {chip: f"components/bt/controller/lib_{chip}/{chip}-bt-lib" for chip in ("esp32c2", "esp32c5", "esp32c6", "esp32h2")}
_PROJECT_RECEIPT = ".mcu-flasher-micropython.json"
# builds/<board>/failed.json: the source a board's firmware did not build from. Bootstrap
# leaves that board to its next upload instead of retrying it at every start.
_FAILED_MARK = "failed.json"
# Windows CMake caches the compiler's absolute path; old build attempts used the long SDK path.
# Layout 3 stages the boards' shared files and partition tables, so builds that failed under 2 retry.
_WINDOWS_BUILD_LAYOUT = 3
# The release commits: stores set up from Git clones of these tags stay ready.
_SETUP_RECEIPT = {"schema": 2, "idf": "30aaf64524299d3bde422ca9a2848090d1bc5d0f",
                  "micropython": "0fd6c573ea815774668bbb16b8e197c8822368b2", "chips": list(CHIPS)}
_SETUP_FINISHED = "ESP-IDF setup finished."


@dataclass(frozen=True)
class _Release:
    """An official release archive that holds every submodule: (file, size, SHA-256, URLs)."""

    name: str
    size: int
    sha256: str
    urls: tuple[str, ...]
    skip: tuple[str, ...] = ()  # Paths below the release folder that the store leaves out.


# Downloaded once into the store's dist/ and kept there, so setup never downloads them again.
_IDF_RELEASE = _Release(
    f"esp-idf-{IDF_VERSION}.zip", 1_504_904_751,
    "2c7b0f38185a74eac04f1a7c7e09786cac5e271f76ffc4e672c2e5735e626e1d",
    (f"https://github.com/espressif/esp-idf/releases/download/{IDF_VERSION}/esp-idf-{IDF_VERSION}.zip",
     f"https://dl.espressif.com/github_assets/espressif/esp-idf/releases/download/{IDF_VERSION}/esp-idf-{IDF_VERSION}.zip"))
_MP_RELEASE = _Release(
    f"micropython-{MICROPYTHON_VERSION}.tar.xz", 160_918_600,
    "d925a7c664e79a2bdf3dfcb285ba5e2237041cc35a0bd4ee573b6c5711efeca0",
    (f"https://github.com/micropython/micropython/releases/download/v{MICROPYTHON_VERSION}/"
     f"micropython-{MICROPYTHON_VERSION}.tar.xz",),
    # Other ports' submodules (1.4 GB): the ESP32 configurations initialize only
    # lib/berkeley-db-1.xx and lib/micropython-lib.
    tuple(f"lib/{name}" for name in (
        "alif_ensemble-cmsis-dfp", "alif-security-toolkit", "arduino-lib", "asf4", "axtls", "btstack",
        "CMSIS_5", "CMSIS_6", "cyw43-driver", "fsp", "libffi", "libhydrogen", "libmetal", "lwip", "mbedtls",
        "mynewt-nimble", "nrfx", "nxp_driver", "open-amp", "pico-sdk", "protobuf-c", "psoc-edge",
        "stm32lib", "tinyusb", "wiznet5k")))
# MicroPython's own ESP8266_GENERIC build of the same release, flashed as one image at 0x0.
_ESP8266_RELEASE = _Release(
    f"ESP8266_GENERIC-20260824-v{MICROPYTHON_VERSION}.bin", 643_424,
    "94bfdf94a6c48ac5dfe79203577baad61a58c2525cc39a010b934a6666d4c551",
    (f"https://micropython.org/resources/firmware/ESP8266_GENERIC-20260824-v{MICROPYTHON_VERSION}.bin",))
# Every ESP32-family board's firmware, built by this setup from the same MicroPython and ESP-IDF releases,
# kept as one release asset per board (board id: archive size and SHA-256). Setup downloads these
# instead of compiling each board for about ten minutes; a board missing here, or whose download fails,
# is built locally as before. Each archive holds exactly _PREBUILT_FILES, as the build folder names them.
_FIRMWARE_TAG = f"micropython-v{MICROPYTHON_VERSION}-firmware"
_FIRMWARE_ASSETS: dict[str, tuple[int, str]] = {
    "ESP32_GENERIC": (2_414_775, "0227574d2cadbab61d81f842e6c4569132ba339b42634cef1aa3318551da7568"),
    "ESP32_GENERIC_S2": (2_071_906, "c743d8eedce96ecccfcebaa2b79a972bce698fd76e49c1ab3b69f39d0aa12270"),
    "ESP32_GENERIC_S3": (2_409_746, "25f47417b8b2b45bbd0fdc25c7d886c612c102d51109a3f662df4705b591cff8"),
    "ESP32_GENERIC_C2": (1_989_191, "7f8d9d8f6029a0d089e742eb4258449be7a0c0c41ab3e8bd903f9d69430b4292"),
    "ESP32_GENERIC_C3": (2_150_232, "765529a21e4f8a53e6461b1c3befbebf3ef167b95291d400992a30d973a1aba0"),
    "ESP32_GENERIC_C5": (2_440_096, "146940abbfbf2f5862d9358dcfd994a8dd6fdc35da0119543c74c119b53a49bb"),
    "ESP32_GENERIC_C6": (2_431_835, "5b404d8b128caea46920359baf999033df294ead9ea67b9585441e5b8552ea2e"),
    "ESP32_GENERIC_H2": (1_891_942, "ce5df207243b8451a2f5ad7a6b9b80d7eef9d1f58add1bb4abb5a674bfdc867e"),
    "ESP32_GENERIC_S3-SPIRAM_OCT": (2_413_753, "2ef847deaa530025581dc636fa95b7d83ac978cb7a694f559e7c5bfa56cae1e1"),
    "ESP32_GENERIC_P4": (1_936_671, "8980e5d4d22dbe587ded922c544318ee794d8bc1d39c7a4dda6ec56452fe220b"),
}
_PREBUILT_FILES = ("flasher_args.json", "bootloader/bootloader.bin", "partition_table/partition-table.bin",
                   "micropython.bin", "firmware.bin")
_RELEASE_MARK = ".mcu-flasher-release.json"
# A download runs while it moves: a slow link must finish, a silent one must not hang setup.
_DOWNLOAD_LIMIT = 6 * 3600
_DOWNLOAD_STALL = 600
# Windows stops at 259 characters, and the deepest toolchain file (RISC-V, for the S3's ULP)
# is 182 below <store>\tools\: tools run through a store spelling of at most 70.
_IDF_ROOT_LIMIT = 70
# GCC probes include files through uncollapsed bin/../lib/gcc/... paths. Reserve room
# for the longest paths observed in the pinned archives, including the multilib suffix.
_WINDOWS_GCC_PROBE_LENGTH = {"xtensa-esp-elf": 175, "riscv32-esp-elf": 188}
_IDF_SCRIPT_RUNNER = """\
import os, runpy, sys
sys.argv[:] = sys.argv[1:]
script = sys.argv[0]
sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
runpy.run_path(script, run_name="__main__")
"""

# Keep Espressif's versions and hashes. This app uses neither GDB nor JTAG/DFU
# to build or flash these boards. S3 may still need the RISC-V ULP toolchain.
_BUILD_TOOLS = {
    "xtensa-esp-elf", "riscv32-esp-elf", "esp32ulp-elf", "cmake", "ninja",
    "idf-exe", "esp-rom-elfs",
}
_MINGIT_RELEASE = "2.56.1"
_MINGIT = {
    "amd64": ("64-bit", 39_849_768, "4a92850b6e917da4fd010669b614b55dccf5b0ec333a534cc4be4700dfefdafd"),
    "arm64": ("arm64", 37_983_254, "96571e442e90523a90e5fd8661b4c4e43bc192910f3c6db938816e6955b4cc8c"),
    "x86": ("32-bit", 40_932_149, "e9b2c628c6d3bfc86405568d05979c605ee994172eb232cc4cbc4daf54425829"),
}


def _lite_engine_path(variable: str) -> Path | None:
    """Bind tool subprocesses to the same runtime and store as Lite's copied backend."""
    state = os.environ.get("MCU_LITE_STATE")
    value = os.environ.get(variable)
    if state and value and Path(__file__).resolve().parents[2] == Path(state) / "engine":
        path = Path(value)
        if path.is_absolute():
            return path
    return None


def private_python() -> Path:
    if base := _lite_engine_path("MCU_LITE_MICROPYTHON_PYTHON"):
        return base
    root = Path(__file__).resolve().parents[2]
    if sys.platform == "win32":
        return root / "src" / "_python" / "python.exe"
    return root / native_env_name() / "bin" / "python"


def venv_python(root: Path) -> Path:
    return root / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def _create_venv(base: Path, root: Path, *, copies: bool = False, **options) -> None:
    """Create a managed environment with Bootstrap's virtualenv on embeddable Windows Python."""
    from src.modules.windows_virtualenv import embeddable_python, give_own_interpreter, virtualenv_arguments

    copy = ["--copies"] if copies else []
    if embeddable_python(base):
        arguments = virtualenv_arguments(base, root, copies=copies)
    elif run_tool([base, "-I", "-c", "import venv, ensurepip"], cwd=base.parent, check=False):
        arguments = ["-m", "virtualenv", "--no-periodic-update", "--app-data",
                     app_cache_dir() / "virtualenv", *copy, root]
    else:
        arguments = ["-m", "venv", "--without-pip", *copy, root]
    run_tool([base, "-I", "-B", *arguments], **options)
    give_own_interpreter(base, root)


def _record(path: Path) -> dict:
    if path.is_symlink():
        return {}
    try:
        with path.open("rb") as stream:
            value = json.loads(stream.read(32_768))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_record(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".mcu-mpy-", delete=False) as stream:
        staging = Path(stream.name)
        try:
            stream.write(json.dumps(value).encode("utf-8"))
            stream.close()
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)


def _environment() -> dict[str, str]:
    # ESP-IDF and pip must use this host's private runtime and their own stores.
    return {key: value for key, value in os.environ.items()
            if not key.upper().startswith(("PYTHON", "IDF_", "PIP_"))
            and key.upper() not in ("VIRTUAL_ENV", "ESP_IDF_VERSION", "OPENOCD_SCRIPTS")}


def run_tool(command, *, cwd: Path, environment=None, report=None, cancelled=None,
             timeout=120, stall=None, capture=False, check=True):
    """Stream a bounded tool invocation and retire its owned children on exit.

    ``timeout`` bounds the whole run; ``stall``, when given, also ends it after that many
    seconds without output.
    """
    from main.core.process_drain import _read_available

    if cancelled and cancelled():
        raise InterruptedError("MicroPython operation cancelled.")
    command = [str(arg) for arg in command]
    options = {"cwd": str(cwd), "env": _environment() if environment is None else environment,
               "stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
               "bufsize": 0}
    job = None
    if sys.platform == "win32":
        from src.modules.windows_tool_session import spawn_windows_job
        process, job = spawn_windows_job(command, creationflags=subprocess.CREATE_NO_WINDOW, **options)
    else:
        process = subprocess.Popen(command, start_new_session=True, **options)

    deadline = time.monotonic() + timeout
    quiet_until = time.monotonic() + stall if stall else None
    tail = deque(maxlen=4096 if capture else 100)
    failure_lines = []
    pending = bytearray()
    last_progress = None

    def show(line):
        nonlocal last_progress
        line = line.decode("utf-8", "replace").strip()
        if line:
            progress = line if line.endswith("%") and line[:-1].isdigit() else None
            if progress is not None and progress == last_progress:
                return
            last_progress = progress
            if progress is None or capture:
                # A failure quotes the tail; bare download percentages explain nothing.
                tail.append(line)
            if len(failure_lines) < 12 and (failure_lines or line.startswith(("FAILED:", "CMake Error"))):
                failure_lines.append(line)
            if report:
                report(line)

    try:
        while True:
            if cancelled and cancelled():
                raise InterruptedError("MicroPython operation cancelled.")
            now = time.monotonic()
            if now >= deadline:
                raise TimeoutError(f"{Path(command[0]).name} exceeded its {timeout}-second time limit.")
            if quiet_until is not None and now >= quiet_until:
                raise TimeoutError(f"{Path(command[0]).name} made no progress for {stall} seconds.")
            chunk = _read_available(process.stdout)
            if chunk:
                if stall:
                    quiet_until = time.monotonic() + stall
                for line in chunk.replace(b"\r", b"\n").splitlines(keepends=True):
                    pending.extend(line)
                    if line.endswith(b"\n") or len(pending) >= 65_536:
                        show(pending)
                        pending.clear()
            elif process.poll() is not None:
                break
            else:
                time.sleep(0.04)
        if pending:
            show(pending)
        if check and process.returncode:
            detail = "\n".join(failure_lines or list(tail)[-8:])
            failure = RuntimeError(f"{Path(command[0]).name} exited with code {process.returncode}."
                                   + (f"\n{detail}" if detail else ""))
            failure.returncode = process.returncode
            raise failure
        return list(tail) if capture else process.returncode
    finally:
        # Closing the Job also terminates children holding inherited handles.
        if job is not None:
            job.close()
        elif process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.stdout.close()
        process.wait(timeout=5)


@dataclass(frozen=True)
class SetupStatus:
    """One live ESP-IDF setup line: what runs now, its own percentage and the overall one."""

    phase: str
    item: str
    percent: int | None
    overall: float
    boards: tuple[tuple[str, str], ...] = ()


_TOOL_LIST = re.compile(r"^Installing tools: (.+)$")
_TOOL_START = re.compile(r"^(Installing|Skipping) [\w.+-]+@\S+")
_PIP_COLLECTING = re.compile(r"^Collecting \S")
_NINJA_STEP = re.compile(r"^\[(\d+)/(\d+)\] ")


class SetupProgress:
    """Turn ESP-IDF setup output into one replace-in-place progress line.

    Setup output stays complete in setup.log and Technical details; only the
    live line summarizes it. Bare download percentages are progress, so they
    update the line instead of being repeated as log text.
    """

    STAGES = {
        "git": ("Downloading", "private Git", 2),
        "esp-idf": ("Downloading", "ESP-IDF", 24),
        "esp-idf-unpack": ("Unpacking", "ESP-IDF", 4),
        "micropython": ("Downloading", "MicroPython", 3),
        "micropython-unpack": ("Unpacking", "MicroPython", 2),
        "tools": ("Installing", "ESP32-family toolchains", 35),
        "python": ("Preparing", "ESP-IDF Python environment", 20),
        "firmware": ("Building", "MicroPython firmware", 40),
    }
    MIN_INTERVAL = 0.12

    def __init__(self, emit=None, *, clock=time.monotonic):
        self._emit = emit
        self._clock = clock
        self._done = set()
        self._stage = None
        self._fraction = 0.0
        self._shown = None
        self._last_emit = float("-inf")
        self._tools = [0, 0, None, 0.0]  # listed, finished, active tool, its fraction
        self._collected = 0
        self._board = None  # index, count, name, largest Ninja step total
        self._boards = ()

    @property
    def stage(self):
        return self._stage

    def begin(self, key):
        if self._stage is not None and self._stage != key:
            self._done.add(self._stage)
        self._stage, self._fraction = key, 0.0
        self._publish(force=True)

    def skip(self, key):
        self._done.add(key)

    def fraction(self, value):
        """Report a stage fraction measured directly (for example a sized download)."""
        self._advance(value)

    def board(self, index, count, name):
        """Begin building the firmware of board ``index`` of ``count``; the live line names it."""
        self._board = [index, count, name, 0]
        self._fraction = max(self._fraction, index / count)
        self._publish(force=True)

    def board_queue(self, rows, fraction, *, force=False):
        self._boards = tuple(rows)
        self._fraction = max(self._fraction, min(1.0, fraction))
        self._publish(force=force)

    def finish(self):
        if self._stage is not None:
            self._done.add(self._stage)
            self._fraction = 0.0
        self._stage = None

    def overall(self):
        total = sum(weight for _phase, _item, weight in self.STAGES.values())
        done = sum(self.STAGES[key][2] for key in self._done if key in self.STAGES)
        if self._stage in self.STAGES and self._stage not in self._done:
            done += self.STAGES[self._stage][2] * self._fraction
        return max(0.0, min(100.0, 100.0 * done / total))

    def consume(self, line):
        """Update the live line from one output line; True when the line is only progress."""
        stage = self._stage
        if stage is None:
            return False
        text = line.strip()
        if stage == "tools":
            listed, finished, active, part = self._tools
            if text.endswith("%") and text[:-1].isdigit():
                if active is not None:
                    self._tools[3] = 0.85 * min(100, int(text[:-1])) / 100
                    self._advance_tools()
                return True
            if text == "Done":
                return True
            if (match := _TOOL_LIST.match(text)):
                self._tools[0] = listed + len([name for name in match.group(1).split(",") if name.strip()])
            elif (match := _TOOL_START.match(text)):
                if active is not None:
                    finished += 1
                if match.group(1) == "Skipping":
                    self._tools = [self._tools[0], finished + 1, None, 0.0]
                else:
                    self._tools = [self._tools[0], finished, text.split()[1], 0.0]
            elif text.startswith("Extracting ") and active is not None:
                self._tools[3] = 0.9
            self._advance_tools()
            return False
        if stage == "python":
            if _PIP_COLLECTING.match(text):
                self._collected += 1
                # The core requirements resolve to a few dozen packages.
                self._advance(0.9 * (1 - 0.94 ** self._collected))
            elif text.startswith("Successfully installed "):
                self._advance(0.95)
            return False
        if stage == "firmware" and self._board and (match := _NINJA_STEP.match(text)):
            # The bootloader's nested build counts fewer steps than the firmware's own.
            if int(match[2]) >= self._board[3]:
                self._board[3] = int(match[2])
                self._advance((self._board[0] + int(match[1]) / int(match[2])) / self._board[1])
        return False

    def _advance_tools(self):
        listed, finished, active, part = self._tools
        if listed:
            self._advance((finished + (part if active is not None else 0.0)) / listed)

    def _advance(self, value):
        value = max(0.0, min(1.0, float(value)))
        if value > self._fraction:
            self._fraction = value
            self._publish()

    def _publish(self, *, force=False):
        if self._emit is None or self._stage not in self.STAGES:
            return
        phase, item, _weight = self.STAGES[self._stage]
        percent = int(self._fraction * 100)
        if self._stage == "firmware" and self._board:
            index, count, name, _total = self._board
            item, percent = f"{name} firmware ({index + 1} of {count})", int(max(0.0, self._fraction * count - index) * 100)
        if self._stage == "python" and not self._collected and percent == 0:
            percent = None  # Creating the environment reports no measurable progress.
        shown = (self._stage, item, percent, self._boards)
        now = self._clock()
        if not force and (shown == self._shown or now - self._last_emit < self.MIN_INTERVAL):
            return
        self._shown, self._last_emit = shown, now
        self._emit(SetupStatus(phase, item, percent, self.overall(), self._boards))


def _is_junction(path: Path | os.DirEntry) -> bool:
    if hasattr(path, "is_junction"):
        return path.is_junction()
    if sys.platform == "win32":
        try:
            return os.lstat(path).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
        except FileNotFoundError:
            pass
    return False


def _clean_project_root(project: Path | None) -> Path:
    if project is None:
        raise ValueError("Open a MicroPython sketch folder before cleaning.")
    try:
        project = Path(project).expanduser()
        if not stat.S_ISDIR(project.lstat().st_mode) or _is_junction(project):
            raise ValueError(f"Clean requires a real sketch directory ({project}).")
        project = project.resolve(strict=True)
        home = Path.home().resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError(f"Could not verify the sketch folder {project}. {error}") from error
    if project == project.parent or os.path.ismount(project):
        raise ValueError(f"Clean cannot remove files from a filesystem root ({project}).")
    if constants.is_application_codebase_dir(project) or constants.SCRIPT_DIR.is_relative_to(project):
        raise ValueError(f"Clean cannot remove files from or around the MCU Flasher application ({project}).")
    if home.is_relative_to(project):
        raise ValueError(f"Clean cannot remove files from your home directory or a folder containing it ({project}).")
    return project


def _retry_clean_removal(remove, path, error):
    if sys.platform != "win32" or not isinstance(error, PermissionError) or remove not in (os.unlink, os.rmdir):
        raise error
    info = os.lstat(path)
    if not info.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
        raise error
    if os.chmod in os.supports_follow_symlinks:
        os.chmod(path, stat.S_IWRITE, follow_symlinks=False)
    elif not stat.S_ISLNK(info.st_mode) and not _is_junction(Path(path)):
        os.chmod(path, stat.S_IWRITE)
    else:
        raise error
    remove(path)


def _remove_clean_tree(path: Path) -> None:
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_retry_clean_removal)
    else:
        shutil.rmtree(path, onerror=lambda remove, name, error: _retry_clean_removal(remove, name, error[1]))


def _receipt_marked(path: Path) -> bool:
    try:
        return stat.S_ISREG((path / _PROJECT_RECEIPT).lstat().st_mode)
    except OSError:
        return False


def _tree_removable(path: Path) -> bool:
    """rmtree would cross mount points, and Windows misreads names ending in a dot or space."""
    pending = [path]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.name.endswith((".", " ")):
                    return False
                junction = _is_junction(entry)
                if junction or entry.is_dir(follow_symlinks=False):
                    child = Path(entry.path)
                    if os.path.ismount(child):
                        return False
                    if not junction:
                        pending.append(child)
    return True


def clean_project(project: Path | None) -> tuple[list[str], list[str]]:
    """Remove a MicroPython sketch's regenerable folders, returning their relative paths and any failures.

    Compile and upload stage their bytes outside the sketch, so only Python's __pycache__ folders
    and the .venv copies an interrupted refresh left behind go; every other file stays."""
    root = _clean_project_root(project)
    removed, failures = [], []
    # shortcut: path-based traversal, so a folder swapped for a link between scan and delete
    # can redirect a delete; use dir_fd traversal if sketches may live in folders other users can write.
    for folder, names, _files in os.walk(root):
        here, descend = Path(folder), []
        for name in sorted(names):
            path = here / name
            relative = path.relative_to(root).as_posix()
            try:
                if (name.lower() in {".venv", ".git"} or name.endswith((".", " ")) or path.is_symlink()
                        or _is_junction(path) or os.path.ismount(path)):
                    continue
                previous = (here == root and re.fullmatch(r"\.venv-previous-[0-9a-f]{8}", name)
                            and _receipt_marked(path))
                if name.lower() == "__pycache__" or previous:
                    if _tree_removable(path):
                        (_remove_venv_tree if previous else _remove_clean_tree)(path)
                        removed.append(relative)
                    continue
            except OSError as error:
                failures.append(f"{relative}: {error}")
                continue
            descend.append(name)
        names[:] = descend
    return removed, failures


def project_environment_record(project: Path) -> dict:
    root = project / ".venv"
    if root.is_symlink() or _is_junction(root):
        return {}
    record = _record(root / _PROJECT_RECEIPT)
    return record if record.get("schema") == 1 and record.get("kind") == "micropython" else {}


def ensure_project_venv(project: Path) -> Path:
    """Create a project environment from the application's native private Python."""
    from src.modules.file_access import rename_exclusive

    base = private_python()
    root = project / ".venv"
    exe = venv_python(root)
    record = project_environment_record(project)
    identity = {"schema": 1, "kind": "micropython", "host": sys.platform,
                "base": str(base), "python": str(exe),
                "abi": f"{platform.machine()}-{sys.version_info.major}.{sys.version_info.minor}"}
    if record == identity and exe.is_file() and (root / "pyvenv.cfg").is_file():
        return exe
    if not base.is_file():
        raise RuntimeError("The application's private Python is unavailable. Run Bootstrap Repair.")
    previous = None
    if root.exists() or root.is_symlink():
        if not record:
            raise ValueError("This project already has a .venv. Move it aside to create a MicroPython environment.")
        previous = project / f".venv-previous-{uuid4().hex[:8]}"
        rename_exclusive(root, previous)

    created = None
    try:
        root.mkdir()
        created = root.stat()
        # A same-host retry can identify an interrupted creation.
        _write_record(root / _PROJECT_RECEIPT, dict(identity, preparing=True))
        _create_venv(base, root, copies=True, cwd=base.parent, timeout=180)
        if not exe.is_file() or not (root / "pyvenv.cfg").is_file():
            raise RuntimeError("Private Python did not create the MicroPython environment.")
        _write_record(root / _PROJECT_RECEIPT, identity)
        return exe
    except Exception:
        try:
            if created is not None and not root.is_symlink() and os.path.samestat(created, root.stat()):
                shutil.rmtree(root)
        except FileNotFoundError:
            pass
        if previous is not None and not root.exists() and not root.is_symlink():
            rename_exclusive(previous, root)
        raise


def install_project_tools(project: Path, *, report, cancelled) -> Path:
    """Install only the sketch's pinned compiler and serial tools on first use."""
    interpreter = ensure_project_venv(project)
    check = ("from importlib.metadata import version; import sys; "
             "sys.exit(any(version(name) != wanted for name, wanted in "
             "(spec.split('==') for spec in sys.argv[1:])))")
    result = run_tool([interpreter, "-I", "-B", "-c", check, *PROGRAM_TOOLS], cwd=project,
                      cancelled=cancelled, check=False)
    if not result:
        return interpreter
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") == "1" and not tool_wheels_ready():
        raise RuntimeError("This sketch needs mpy-cross and mpremote. Prepare its tools with Offline Mode turned off.")
    report("Preparing mpy-cross and mpremote in this sketch’s .venv…")
    env = _environment()
    scratch = tool_store() / "tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    env.update(TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch))
    for key in ("MCU_FLASHER_WORKSPACE_RUNTIME", "MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_APP_ROOT"):
        env.pop(key, None)
    run_tool([private_python(), "-I", "-B", Path(__file__).resolve(), "--prepare-project-tools", project.absolute()],
             cwd=project, environment=env, report=report, cancelled=cancelled, timeout=300)
    run_tool([interpreter, "-I", "-B", "-c", check, *PROGRAM_TOOLS], cwd=project, cancelled=cancelled)
    return interpreter


def _remove_venv_tree(path: Path) -> None:
    # Antivirus and indexers can briefly lock freshly copied executables.
    for _ in range(5):
        try:
            _remove_clean_tree(path)
            return
        except OSError:
            time.sleep(0.5)
    _remove_clean_tree(path)


def refresh_project_venv(project: Path, *, report, cancelled) -> Path | None:
    """Reinstall the sketch tools while retaining the old environment for rollback."""
    from src.modules.file_access import rename_exclusive

    project = _clean_project_root(project)
    root = project / ".venv"
    if not os.path.lexists(root):
        return install_project_tools(project, report=report, cancelled=cancelled)
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") == "1":
        report("Offline Mode is on, so .venv was kept.")
        return None
    if not project_environment_record(project):
        report("Kept .venv because MCU Flasher did not create it.")
        return None

    previous = project / f".venv-previous-{uuid4().hex[:8]}"
    rename_exclusive(root, previous)
    try:
        interpreter = install_project_tools(project, report=report, cancelled=cancelled)
    except BaseException as error:
        try:
            if not root.is_symlink() and not _is_junction(root) and root.is_dir():
                _remove_venv_tree(root)
            rename_exclusive(previous, root)
        except OSError as restore_error:
            raise RuntimeError(f"{error} Could not restore .venv. The previous environment is at {previous}. "
                               f"{restore_error}") from restore_error
        raise
    try:
        _remove_venv_tree(previous)
    except OSError as error:
        report(f"Could not remove {previous.name}; the next Clean removes it. {error}")
    return interpreter


def _pip_command(interpreter, packages, action="install", *, quiet=False):
    # Kept wheels install the sketch tools without internet; anything else comes from the index.
    offline = (["--no-index", "--find-links", str(_wheelhouse())]
               if action == "install" and set(packages) <= set(PROGRAM_TOOLS) and tool_wheels_ready() else [])
    return [str(interpreter), "-I", "-B", "-m", "pip", "--isolated", action, *(["--quiet"] if quiet else []),
            "--disable-pip-version-check", "--only-binary=:all:", "--no-input", "--no-cache-dir",
            "--retries", "2", "--timeout", "20", *offline,
            *(["--dest", str(_wheelhouse())] if action == "download" else []), *packages]


def _wheelhouse() -> Path:
    return tool_store() / "wheels"


def tool_wheels_ready() -> bool:
    """Whether the store keeps every pinned sketch tool's wheel, so a new sketch gets its tools offline."""
    folder = _wheelhouse()
    return all(any(folder.glob(f"{name.replace('-', '_')}-{version}-*.whl"))
               for name, version in (spec.split("==") for spec in PROGRAM_TOOLS))


def prepare_tool_wheels(interpreter, *, cwd: Path, report=None, cancelled=None, environment=None) -> None:
    """Keep the pinned sketch tools' wheels in the store while online (``interpreter`` has pip and the
    sketches' Python version). A failure is reported, never raised: firmware matters more."""
    _wheelhouse().mkdir(parents=True, exist_ok=True)
    try:
        run_tool(_pip_command(interpreter, PROGRAM_TOOLS, "download"), cwd=cwd, environment=environment,
                 report=report, cancelled=cancelled, timeout=_DOWNLOAD_LIMIT, stall=_DOWNLOAD_STALL)
    except InterruptedError:  # Cancelled: an OSError, but never a failure to shrug off.
        raise
    except (RuntimeError, OSError) as error:
        if report:
            report(f"The sketch tools' wheels were not kept ({error}); the next online start tries again.")


def _pip_install(interpreter, packages, *, cwd, report, cancelled, environment=None):
    run_tool(_pip_command(interpreter, packages), cwd=cwd, environment=environment,
             report=report, cancelled=cancelled, timeout=_DOWNLOAD_LIMIT, stall=_DOWNLOAD_STALL)


def _prepare_project_packages(project: Path) -> int:
    """Install pinned tools in a managed sketch, in a Bootstrap child process."""
    interpreter = venv_python(project / ".venv")
    record = project_environment_record(project)
    if record.get("python") != str(interpreter) or record.get("base") != str(private_python()) or not interpreter.is_file():
        raise RuntimeError("The sketch’s managed Python environment could not be verified.")
    python = [str(interpreter), "-I", "-B", "-m"]
    # Children share this worker's process group (or Windows Job) for cancellation.
    # Quiet: the Build Console shows one line of ours, never pip's paths into the tool store.
    # Errors still reach it, on stderr.
    if subprocess.call([*python, "pip", "--version"], cwd=project,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL):
        subprocess.run([*python, "ensurepip"], cwd=project, check=True, stdout=subprocess.DEVNULL)
    if not tool_wheels_ready():
        # Online, keep the wheels too: later sketches then get their tools without internet.
        _wheelhouse().mkdir(parents=True, exist_ok=True)
        subprocess.call(_pip_command(interpreter, PROGRAM_TOOLS, "download", quiet=True), cwd=project)
    code = subprocess.call(_pip_command(interpreter, PROGRAM_TOOLS, quiet=True), cwd=project)
    if not code:
        names = [spec.replace("==", " ") for spec in PROGRAM_TOOLS]
        print(f"Installed {', '.join(names[:-1])} and {names[-1]}", flush=True)
    return code


def _local_windows_store(src: Path) -> Path | None:
    """The PC's own disk for ESP-IDF when the app runs from a network share.

    GCC needs a short junction to each compiler bundle, and a Windows junction
    cannot point at a share (\\\\server\\share or a drive letter mapped to one), so
    setup stopped at "could not prepare the short Windows path for xtensa-esp-elf".
    Builds over the network would also be far slower."""
    if sys.platform != "win32":
        return None
    from src.modules.windows_components import on_network_share

    local = os.environ.get("LOCALAPPDATA", "")
    if not on_network_share(src) or not Path(local).is_absolute() or on_network_share(local):
        return None
    return Path(local) / "MCU-Flasher" / "micropython"


def tool_store() -> Path:
    src = Path(__file__).resolve().parents[2] / "src"
    name = "micropython" if sys.platform == "win32" else ".micropython"
    store = _lite_engine_path("MCU_LITE_MICROPYTHON_STORE") or _local_windows_store(src) or src / name
    return store / f"{sys.platform}-{platform.machine().lower()}" / IDF_VERSION


def micropython_source() -> Path:
    """MicroPython's official release, unpacked into src/ from its archive in installers/."""
    return tool_store().parents[2] / f"micropython-{MICROPYTHON_VERSION}"


def ensure_micropython_source(store: Path, *, report, cancelled, progress=None) -> Path:
    """Unpack the release archive in installers/ once; a copy without it (app updates skip installers/,
    a Linux installation leaves it out) downloads it there.

    Callers hold ``store``'s ``_idf_lock``: setup and firmware builds read this folder.
    """
    progress = progress if progress is not None else SetupProgress()
    source = micropython_source()
    earlier = store / "micropython"  # Where setups before the bundled archive unpacked the same release.
    if _record(source / _RELEASE_MARK).get("sha256") == _MP_RELEASE.sha256:
        progress.skip("micropython")
        progress.skip("micropython-unpack")
    elif _record(earlier / _RELEASE_MARK).get("sha256") == _MP_RELEASE.sha256:
        progress.skip("micropython")
        progress.skip("micropython-unpack")
        report(f"Moving MicroPython {MICROPYTHON_VERSION} from the SDK folder to {source}…")
        _remove_tree(source)
        _rename_into_place(earlier, source, cancelled=cancelled)
    else:
        progress.begin("micropython")
        archive = _download(_MP_RELEASE, Path(__file__).resolve().parents[2] / "installers",
                            report=report, cancelled=cancelled, progress=progress)
        progress.begin("micropython-unpack")
        report(f"Unpacking {_MP_RELEASE.name} to {source}…")
        _unpack_release(source, archive, _MP_RELEASE, cancelled=cancelled, progress=progress.fraction)
    # An older release or a Git clone that nothing builds from anymore.
    _remove_tree(earlier)
    return source


def reclaim_relocated_store() -> None:
    """Move the store older releases kept outside the app (<drive>:\\.mcuflasher-app\\idf-<hash>) into src."""
    if sys.platform != "win32":
        return
    from src.modules.windows_tool_paths import drive_tool_folder

    store = tool_store().parents[1]
    old = drive_tool_folder(store.resolve(), "idf")
    if not old.is_dir() or _is_junction(old):
        return
    for host in [item for item in old.iterdir() if item.is_dir()]:
        for version in [item for item in host.iterdir() if item.is_dir()]:
            target = store / host.name / version.name
            if not (target / "ready.json").is_file():
                # The relocated copy was the one in use; an unfinished in-app copy yields to it.
                _remove_tree(target)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.rename(version, target)  # The same drive: a rename, never a copy.
    _remove_tree(old)


def _idf_execution_paths(root: Path, base: Path) -> tuple[Path, Path]:
    """Choose Windows-safe tool paths while retaining the physical store and lock."""
    if sys.platform != "win32":
        return root, base
    from src.modules.windows_tool_paths import esp_idf_installation_alias, esp_idf_path_ok, windows_short_path

    def spelling(path, limit, link):
        for candidate in (path, windows_short_path(path)):
            if esp_idf_path_ok(candidate, limit):
                return candidate
        if esp_idf_path_ok(live := link(), limit):
            return live
        raise ValueError("The short spelling is incompatible with ESP-IDF.")

    def application_python():
        # <app>/src/_python/python.exe through a short link to <app>.
        application = base.parents[2].resolve(strict=True)
        return esp_idf_installation_alias(application) / base.resolve(strict=True).relative_to(application)

    try:
        # The store's files stay in src; only a link to it, holding no files, sits at the drive root.
        return (spelling(root, _IDF_ROOT_LIMIT, lambda: esp_idf_installation_alias(root.resolve(strict=True), "esp")),
                spelling(base, 90, application_python))
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as error:
        raise RuntimeError("ESP-IDF needs a short Windows path without spaces or parentheses. "
                           "Use a folder such as D:\\MCUFlasher and retry.") from error


def _same_interpreter(recorded, current: Path) -> bool:
    """One interpreter location, whatever spelling (case, 8.3 name, junction) recorded it."""
    if not isinstance(recorded, str) or not recorded:
        return False

    def location(value):
        # Resolve the folder, not the file: a Linux venv's python links to the
        # system interpreter, and a moved application must still not match.
        path = os.path.abspath(value)
        return os.path.normcase(os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path)))

    try:
        return location(recorded) == location(str(current))
    except (OSError, ValueError):
        return False


def idf_ready() -> bool:
    root = tool_store()
    record = _record(root / "ready.json")
    return (_same_interpreter(record.pop("base", None), private_python())
            and record == _SETUP_RECEIPT
            and (root / "esp-idf/tools/idf.py").is_file()
            and (root / "tools").is_dir()
            and (root / "build-tools.json").is_file()
            and venv_python(root / "python").is_file()
            and not _venv_home_lost(root / "python"))


def _venv_config(environment: Path) -> dict[str, str]:
    """pyvenv.cfg's settings, names in lower case; empty when it is missing or unreadable."""
    config = environment / "pyvenv.cfg"
    try:
        if config.is_symlink():
            return {}
        text = config.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    values = {}
    for line in text.splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip():
            values[name.strip().lower()] = value.strip()
    return values


def _home_has_stdlib(home: Path) -> bool:
    """Whether a venv's interpreter finds Python's standard library from ``home``."""
    try:
        if not home.is_dir():
            return False
        if sys.platform != "win32":
            return True
        # The private runtime is python.org's embeddable package with python314.zip unpacked as Lib
        # (sourceless .pyc files); older copies kept the zip.
        return ((home / "Lib/os.py").is_file() or (home / "Lib/os.pyc").is_file()
                or any(home.glob("python3*.zip")))
    except OSError:
        return False


def _venv_home_lost(environment: Path) -> bool:
    """Whether ``environment``'s pyvenv.cfg names a base Python folder that is gone.

    A Windows venv's python.exe loads the standard library from that folder. When the application
    moved (Program Files to Documents, a network share to the PC) or the short drive-root link it
    was created through was removed, the copy stops at "Fatal Python error: Failed to import
    encodings module" and every ESP-IDF step fails with python.exe exit code 1. ``python --version``
    does not notice: it answers before the standard library loads."""
    home = _venv_config(environment).get("home")
    return bool(home) and not _home_has_stdlib(Path(home))


_PYTHON_STARTS = "import encodings, os, sys; print(sys.version.split()[0])"


def _python_starts(python: Path, *, cwd: Path, environment, cancelled) -> bool:
    """Whether ``python`` starts with its standard library (``--version`` exits before loading it)."""
    if not python.is_file():
        return False
    try:
        return not run_tool([python, "-I", "-B", "-c", _PYTHON_STARTS], cwd=cwd, environment=environment,
                            cancelled=cancelled, check=False, timeout=60)
    except (OSError, TimeoutError, subprocess.SubprocessError):
        return False


def _point_venv_at(environment: Path, base: Path) -> None:
    """Name ``base`` as ``environment``'s interpreter in pyvenv.cfg, keeping every installed package."""
    config = environment / "pyvenv.cfg"
    folder = str(base.parent)
    wanted = {"home": folder, "executable": str(base), "base-prefix": folder,
              "base-exec-prefix": folder, "base-executable": str(base)}
    lines, written = [], set()
    for line in config.read_text(encoding="utf-8", errors="replace").splitlines():
        name = line.partition("=")[0].strip().lower()
        if "=" in line and name in wanted:
            if name not in written:
                lines.append(f"{name} = {wanted[name]}")
                written.add(name)
            continue
        lines.append(line)
    if "home" not in written:
        lines.insert(0, f"home = {folder}")
    staging = config.with_name(f".pyvenv-{uuid4().hex[:8]}.cfg")
    try:
        staging.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(staging, config)
    finally:
        staging.unlink(missing_ok=True)


def _same_python_release(environment: Path, version: str) -> bool:
    """Whether the venv was made by the same Python major.minor as ``version`` (its packages' ABI)."""
    recorded = _venv_config(environment)
    recorded = recorded.get("version_info") or recorded.get("version") or ""
    return recorded.split(".")[:2] == version.split(".")[:2] and len(version.split(".")) >= 2


def _heal_idf_python(root: Path, base: Path, version: str, env: dict, report, cancelled) -> bool:
    """Keep ESP-IDF's Python environment usable; False when it has to be created again.

    An environment whose base Python folder is gone (see ``_venv_home_lost``) is pointed at this
    application's private Python when that is the same release, so its packages stay and setup
    does not download them again."""
    environment = root / "python"
    python = venv_python(environment)
    if not python.is_file() or not (environment / "pyvenv.cfg").is_file():
        return False
    home = _venv_config(environment).get("home", "")
    if not _venv_home_lost(environment) and _python_starts(python, cwd=root, environment=env, cancelled=cancelled):
        return True
    if sys.platform != "win32":
        # A Linux or macOS venv's python links to its interpreter; a new one is the only repair.
        return False
    if not _same_python_release(environment, version):
        report("ESP-IDF's Python environment was made by another Python release; creating it again…")
        return False
    report(f"ESP-IDF's Python environment pointed at {home or 'no Python'}, which this copy no longer uses; "
           f"pointing it at {base.parent}…")
    try:
        _point_venv_at(environment, base)
    except OSError as error:
        report(f"Could not update {environment / 'pyvenv.cfg'} ({error}); creating the environment again…")
        return False
    if _python_starts(python, cwd=root, environment=env, cancelled=cancelled):
        return True
    report("ESP-IDF's Python environment still did not start; creating it again…")
    return False


def _ensure_store_folders(root: Path) -> None:
    """Create the store's working folders an older or interrupted setup did not leave."""
    for name in ("dist", "tmp", "builds", "wheels"):
        folder = root / name
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except FileExistsError as error:
            raise RuntimeError(f"{folder} is a file, so setup cannot use it as a folder. Move it aside and retry.") from error
        except OSError as error:
            raise RuntimeError(f"Could not create {folder}: {error}") from error


def setup_problem() -> str:
    """Why the last ESP-IDF setup stopped, from its log; empty when ready or never attempted."""
    if idf_ready():
        return ""
    log = tool_store() / "setup.log"
    try:
        if log.is_symlink():
            return ""
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 16_384))
            lines = stream.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    for index in range(len(lines) - 1, -1, -1):
        line = lines[index].strip()
        if line == _SETUP_FINISHED:
            return ""
        if line == "ESP-IDF setup cancelled.":
            return line
        if line.startswith("ESP-IDF setup failed: "):
            detail = [row.strip() for row in lines[index + 1:index + 5] if row.strip()]
            return "\n".join([line, *detail])[:900]
    return "The previous ESP-IDF setup did not finish." if lines else ""


@contextmanager
def _idf_lock(root: Path):
    """One installer or firmware build at a time across workspace processes."""
    if root.resolve() != root.absolute():
        raise RuntimeError("The MicroPython SDK folder is redirected. Setup needs a folder inside the application.")
    root.mkdir(parents=True, exist_ok=True)
    from main.core.file_utils import hide_generated_directory

    hide_generated_directory(root.parent.parent)
    with (root / "activity.lock").open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("ESP-IDF is in use by another MCU Flasher window. Try again when it finishes.") from error
        yield


def _idf_environment(root: Path) -> dict[str, str]:
    env = _environment()
    scratch = root / "tmp"
    scratch.mkdir(exist_ok=True)
    env.update(TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch),
               PIP_CACHE_DIR=str(root / "pip-cache"), PIP_CONFIG_FILE=os.devnull,
               PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_INPUT="1",
               IDF_COMPONENT_CACHE_PATH=str(root / "component-cache"), CCACHE_DIR=str(root / "ccache"),
               IDF_PATH=str(root / "esp-idf"), IDF_TOOLS_PATH=str(root),
               IDF_PYTHON_ENV_PATH=str(root / "python"), GIT_TERMINAL_PROMPT="0",
               GIT_HTTP_LOW_SPEED_LIMIT="1", GIT_HTTP_LOW_SPEED_TIME="90",
               GIT_OPTIONAL_LOCKS="0", IDF_SKIP_CHECK_SUBMODULES="1", PYTHONUNBUFFERED="1",
               # Unpacked releases have no .git: Git must not describe an enclosing checkout
               # as MicroPython's version.
               GIT_CEILING_DIRECTORIES=os.pathsep.join((str(root), str(micropython_source().parent))))
    from src.modules.windows_tool_paths import git_child_config
    git_child_config(env, ("credential.helper", ""))
    if sys.platform == "win32":
        # Select native Windows paths even when starting from MSYS/Git Bash.
        for name in ("MSYSTEM", "MSYSTEM_PREFIX", "MSYS"):
            env.pop(name, None)
        # CMake starts Python scripts of its own. Keep their output in the encoding idf.py reads.
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # Git writes files marked "text" with Windows' CRLF, so ESP-IDF rejected git components
        # (tinyusb) as corrupted: lock hashes are of the LF files every other system checks out.
        git_child_config(env, ("core.longpaths", "true"), ("core.autocrlf", "false"), ("core.eol", "lf"))
    return env


def _git_path(root):
    if sys.platform == "win32":
        private = root / "mingit" / "cmd" / "git.exe"
        if private.is_file():
            return str(private)
    return shutil.which("git")


def _prepare_git(root, env, report, cancelled, progress=None):
    git = _git_path(root)
    if git is None:
        if sys.platform != "win32":
            raise RuntimeError("Git is required to download ESP-IDF's components. Install Git, then retry.")
        if progress is not None:
            progress.begin("git")
        git = str(_install_mingit(root, report, cancelled, progress))
    elif progress is not None:
        progress.skip("git")
    env["PATH"] = str(Path(git).parent) + os.pathsep + env.get("PATH", "")
    return git


def _install_mingit(root, report, cancelled, progress=None):
    """Publish an official, checksum-pinned Windows Git under the SDK lock."""
    from src.modules.windows_components import _unpack

    machine = platform.machine().lower()
    entry = _MINGIT.get({"x86_64": "amd64", "aarch64": "arm64", "i386": "x86"}.get(machine, machine))
    if entry is None:
        raise RuntimeError(f"Git is unavailable and this Windows architecture has no bundled MinGit selection ({machine}).")
    arch, size, digest = entry
    filename = f"MinGit-{_MINGIT_RELEASE}-{arch}.zip"
    release = _Release(filename, size, digest, (
        f"https://github.com/git-for-windows/git/releases/download/v{_MINGIT_RELEASE}.windows.1/{filename}",))
    archive = _download(release, root / "dist", report=report, cancelled=cancelled, progress=progress)
    with tempfile.TemporaryDirectory(prefix=".mingit-", dir=root) as staging:
        content = Path(staging) / "git"
        _unpack(archive, content)
        with (content / "cmd/git.exe").open("rb") as binary:
            if binary.read(2) != b"MZ":
                raise ValueError("The private Git archive has no Windows Git executable.")
        _rename_into_place(content, root / "mingit", cancelled=cancelled)
    return root / "mingit/cmd/git.exe"


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _download(release: _Release, folder: Path, *, report, cancelled, progress=None) -> Path:
    """Fetch a pinned archive once into ``folder``; an interrupted transfer resumes where it stopped."""
    from http.client import HTTPException
    from urllib.request import Request, urlopen

    from src.modules.https_trust import ensure_https_trust
    # A fresh Windows lacks GitHub's root certificate until a Windows program asks for it.
    ensure_https_trust()
    target = folder / release.name
    if target.is_file() and target.stat().st_size == release.size and _file_sha256(target) == release.sha256:
        report(f"Using the downloaded {release.name}.")
        return target
    folder.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    sources, stalls = list(release.urls), 0
    kept, total = (partial.stat().st_size if partial.is_file() else 0) / 1024**2, release.size / 1024**2
    report(f"Resuming {release.name} at {kept:,.0f} of {total:,.0f} MB…" if 0 < kept < total
           else f"Downloading {release.name} ({total:,.0f} MB)…")
    deadline = time.monotonic() + _DOWNLOAD_LIMIT
    while (done := partial.stat().st_size if partial.is_file() else 0) != release.size:
        if cancelled and cancelled():
            raise InterruptedError("MicroPython operation cancelled.")
        if time.monotonic() > deadline:
            raise RuntimeError(f"{release.name} did not finish downloading in {_DOWNLOAD_LIMIT // 3600} hours. "
                               "Retry setup to resume it.")
        before = done
        headers = {"User-Agent": "MCU-Flasher", "Accept-Encoding": "identity"}
        if 0 < done < release.size:
            headers["Range"] = f"bytes={done}-"
        error = None
        try:
            with urlopen(Request(sources[0], headers=headers), timeout=60) as response:
                if "Range" in headers and response.status == 206:
                    if not response.headers.get("Content-Range", "").startswith(f"bytes {done}-"):
                        raise OSError("the server resumed at another position")
                    mode = "ab"
                else:
                    # A full reply restarts the file; anything else (a portal's page) must not replace it.
                    length = response.headers.get("Content-Length")
                    if length is not None and length.strip() != str(release.size):
                        raise OSError(f"the server sent {length} bytes instead of the release")
                    mode, done = "wb", 0
                with partial.open(mode) as output:
                    received = done
                    while block := response.read(1 << 20):
                        if cancelled and cancelled():
                            raise InterruptedError("MicroPython operation cancelled.")
                        received += len(block)
                        if received > release.size:
                            raise RuntimeError(f"{release.name} is larger than its release. Retry setup.")
                        output.write(block)
                        if progress is not None:
                            progress.fraction(received / release.size)
        except InterruptedError:
            raise
        except (OSError, HTTPException) as caught:
            error = caught
        # A moving transfer may drop many times; one that stops advancing moves to the next source.
        after = partial.stat().st_size if partial.is_file() else 0
        if error is None and after != release.size:
            error = OSError("the transfer ended early")
        stalls = 0 if after > before else stalls + 1
        if stalls >= 3:
            sources.pop(0)
            stalls = 0
            if not sources:
                raise RuntimeError(f"{release.name} could not be downloaded: {error or 'the transfer stopped'}. "
                                   "Retry setup to resume it.")
        if error is not None:
            report(f"{release.name}: {error}. Resuming…")
            time.sleep(2)
    if _file_sha256(partial) != release.sha256:
        partial.unlink()
        raise RuntimeError(f"{release.name} did not match its published SHA-256. Retry setup to download it again.")
    os.replace(partial, target)
    return target


def _unpack_release(destination: Path, archive: Path, release: _Release, *, cancelled, progress) -> None:
    """Unpack a release's top folder as ``destination`` without Git history; the mark comes last."""
    def check():
        if cancelled and cancelled():
            raise InterruptedError("MicroPython operation cancelled.")

    def wanted(name):
        return bool(name) and ".git" not in name.split("/") and not any(
            name == path or name.startswith(path + "/") for path in release.skip)

    _remove_tree(destination)
    destination.mkdir()
    if archive.name.endswith(".zip"):
        import zipfile
        with zipfile.ZipFile(archive) as bundle:
            members = bundle.infolist()
            for index, member in enumerate(members, 1):
                check()
                member.filename = member.filename.partition("/")[2]
                if wanted(member.filename):
                    bundle.extract(member, destination)
                progress(index / len(members))
    else:
        import tarfile
        with archive.open("rb") as raw, tarfile.open(fileobj=raw, mode="r:xz") as bundle:
            def members():
                for member in bundle:
                    check()
                    member.name = member.name.partition("/")[2]
                    # shortcut: links are skipped (1.29.0 has one, an agent note in lib/tinyusb); Windows
                    # refuses them without privileges and tarfile's fallback rereads the whole archive.
                    # Copy their targets instead if a release ever needs one to build.
                    if wanted(member.name) and not (member.issym() or member.islnk()):
                        yield member
                    progress(raw.tell() / release.size)
            bundle.extractall(destination, members=members(), filter="data")
    _write_record(destination / _RELEASE_MARK, {"sha256": release.sha256})


def _idf_build_tools(root: Path) -> Path:
    """Select only build and serial-flash dependencies from the pinned manifest."""
    source = json.loads((root / "esp-idf/tools/tools.json").read_text(encoding="utf-8"))
    selected = [tool for tool in source["tools"] if tool["name"] in _BUILD_TOOLS]
    if {tool["name"] for tool in selected} != _BUILD_TOOLS:
        raise RuntimeError("The ESP-IDF release is missing one or more pinned build tool definitions.")
    manifest = root / "build-tools.json"
    _write_record(manifest, dict(source, tools=selected))
    return manifest


def _remove_tree(path: Path) -> None:
    """Remove an app-owned download, including Git's read-only pack files on Windows."""
    def writable(function, name, _error):
        os.chmod(name, 0o700)
        function(name)

    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=writable)
        else:
            shutil.rmtree(path, onerror=writable)


# A toolchain is only usable once its per-multilib C++ headers exist; executables alone
# answer --version from a half-extracted tree.
_CPP_SENTINELS = ("bits/c++config.h", "bits/cpu_defines.h")
# lib/gcc folders that are never multilibs (a multilib folder holds a libgcc.a).
_GCC_ONLY_DIRS = ("include", "include-fixed", "install-tools", "plugin")


def _subdirs(folder: Path) -> list[Path]:
    """Real subfolders of ``folder`` (never links), sorted; empty when it is missing."""
    try:
        return [folder / name for name in sorted(os.listdir(folder))
                if not (folder / name).is_symlink() and (folder / name).is_dir()]
    except OSError:
        return []


def _gcc_multilibs(gcc: Path) -> tuple[str, ...]:
    """Relative paths of every multilib a GCC release provides, '' for the default."""
    found = []

    def walk(folder: Path, relative: str) -> None:
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return
        if any(entry.name == "libgcc.a" and entry.is_file() for entry in entries):
            found.append(relative)
        for entry in entries:
            if entry.is_dir(follow_symlinks=False) and entry.name not in _GCC_ONLY_DIRS:
                walk(Path(entry.path), f"{relative}/{entry.name}" if relative else entry.name)

    if gcc.is_dir():
        walk(gcc, "")
    return tuple(sorted(found)) if found else ("",)


def _toolchain_complete(folder: Path) -> bool:
    """Whether a toolchain's every C++ header set is really on disk.

    GCC installs one set of configured headers per multilib — ``bits/c++config.h`` and
    ``bits/cpu_defines.h`` under ``include/c++/<gcc>/<triple>[/<multilib>]`` for each
    multilib that has a libgcc.a. An interrupted extraction can leave executables that
    answer --version next to missing headers, which otherwise only shows up as a build
    failure (bits/c++config.h: No such file or directory).
    """
    sysroots = list(_toolchain_sysroots(folder))
    for prefix, sysroot in sysroots:
        headers = sysroot / "include/c++"
        for version in _subdirs(headers):
            triple = headers / version.name / sysroot.name
            gcc = prefix / "lib/gcc" / sysroot.name / version.name
            for multilib in _gcc_multilibs(gcc):
                base = triple / multilib if multilib else triple
                if not all((base / sentinel).is_file() for sentinel in _CPP_SENTINELS):
                    return False
    return bool(sysroots)


def _toolchain_sysroots(folder: Path):
    """``(prefix, sysroot)`` pairs holding C++ headers in one toolchain version folder."""
    for prefix in _subdirs(folder):
        for sysroot in _subdirs(prefix):
            if (sysroot / "include/c++").is_dir():
                yield prefix, sysroot


def _repair_windows_toolchains(command, *, root, cwd, env, report, cancelled):
    """Replace only pinned compiler versions with a missing configured header."""
    tools = root / "tools"
    manifest = _record(root / "build-tools.json")
    for tool in manifest.get("tools", ()):
        name = tool.get("name")
        if name not in _WINDOWS_GCC_PROBE_LENGTH:
            continue
        for release in tool.get("versions", ()):
            version = release.get("name", "")
            if release.get("status") != "recommended" or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]*", version):
                continue
            folder = tools / name / version
            if not folder.is_dir() or folder.resolve() != tools.resolve() / name / version:
                continue
            if _toolchain_complete(folder):
                continue
            report(f"The {name}@{version} toolchain has missing C++ headers. Reinstalling it…")
            staged = Path(tempfile.mkdtemp(prefix=".toolchain-repair-", dir=root))
            backup = staged / version
            _rename_into_place(folder, backup, cancelled=cancelled)
            try:
                _install_idf_tools([*command, "install", f"{name}@{version}"], cwd=cwd,
                                   env=env, report=report, cancelled=cancelled)
                if not folder.is_dir() or not _toolchain_complete(folder):
                    raise RuntimeError(f"The replacement {name}@{version} toolchain is incomplete.")
            except BaseException:
                if not folder.exists():
                    _rename_into_place(backup, folder)
                    staged.rmdir()
                else:
                    report(f"The earlier tool files were retained at {backup}.")
                raise
            _remove_tree(staged)


def _rename_into_place(source: Path, destination: Path, *, cancelled=None, attempts=None, delay=0.5) -> None:
    """Publish a finished download; Windows antivirus and indexers briefly lock new folders."""
    from src.modules.file_access import rename_exclusive

    attempts = attempts or (60 if sys.platform == "win32" else 1)
    for attempt in range(attempts):
        try:
            rename_exclusive(source, destination)
            return
        except FileExistsError:
            raise
        except OSError:
            if attempt + 1 >= attempts:
                raise
            if cancelled and cancelled():
                raise InterruptedError("MicroPython operation cancelled.") from None
            time.sleep(delay)


def _install_idf_tools(command, *, cwd, env, report, cancelled):
    try:
        run_tool(command, cwd=cwd, environment=env, report=report, cancelled=cancelled, timeout=_DOWNLOAD_LIMIT, stall=_DOWNLOAD_STALL)
    except RuntimeError as error:
        if "failed to download, and retry count has expired" not in str(error).casefold():
            raise
        report("The ESP-IDF tool download failed. Retrying from Espressif’s mirror…")
        mirror = dict(env, IDF_GITHUB_ASSETS="dl.espressif.com/github_assets")
        run_tool(command, cwd=cwd, environment=mirror, report=report, cancelled=cancelled, timeout=_DOWNLOAD_LIMIT, stall=_DOWNLOAD_STALL)


def idf_script_command(python, script, *arguments, unbuffered=False):
    """Run an ESP-IDF script with its sibling imports and platform encoding."""
    if sys.platform == "win32":
        # The embeddable runtime's ._pth suppresses the script directory. IDF imports siblings.
        # Select UTF-8 explicitly because isolated mode ignores PYTHONUTF8.
        return [python, "-I", "-B", "-u", "-X", "utf8", "-c", _IDF_SCRIPT_RUNNER, script, *arguments]
    return [python, "-E", "-s", "-B", *(["-u"] if unbuffered else []), script, *arguments]


def _idf_export(root, base, env, cancelled):
    idf = root / "esp-idf/tools/idf_tools.py"
    command = idf_script_command(base, idf, "--tools-json", root / "build-tools.json", "export", "--format", "key-value")
    lines = run_tool(command, cwd=root, environment=env, cancelled=cancelled, capture=True)
    activated = dict(env)
    for line in lines:
        name, separator, value = line.partition("=")
        if separator and (name in ("PATH", "OPENOCD_SCRIPTS", "ESP_ROM_ELF_DIR") or name.startswith("IDF_")):
            activated[name] = value.replace("%PATH%", env.get("PATH", "")).replace("$PATH", env.get("PATH", ""))
    # ESP-IDF's export sets this too. Managed components pick their Kconfig by it: without it the ESP32-P4's
    # esp_wifi_remote read no idf_v5.5 settings, chose no Wi-Fi co-processor, and esp_hosted stopped the
    # build at "Unknown Slave Target".
    activated["ESP_IDF_VERSION"] = ".".join(IDF_VERSION.removeprefix("v").split(".")[:2])
    interpreter = venv_python(root / "python")
    activated["PATH"] = str(interpreter.parent) + os.pathsep + activated.get("PATH", "")
    return activated


def _idf_command(root: Path, board: str, build: Path, *, source: Path | None = None):
    base, _, variant = board.partition("-")  # ESP32_GENERIC_S3-SPIRAM_OCT: a board and its variant
    project_defines = ["-D", f"MICROPY_DIR={source.as_posix()}",
                       "-D", f"MICROPY_PORT_DIR={(source / 'ports/esp32').as_posix()}"] if source else []
    return idf_script_command(venv_python(root / "python"), root / "esp-idf/tools/idf.py",
                               "-B", build, *project_defines, "-D", f"MICROPY_BOARD={base}",
                               *(["-D", f"MICROPY_BOARD_VARIANT={variant}"] if variant else []))


def _windows_gcc_paths(root: Path, path: str) -> str:
    """Keep CMake and GCC on a short junction to each installed compiler bundle."""
    from src.modules.windows_tool_paths import esp_idf_installation_alias, esp_idf_path_ok

    sdk_tools = root / "tools"
    entries = path.split(os.pathsep)
    for index, entry in enumerate(entries):
        bin_dir = Path(entry)
        if not bin_dir.is_relative_to(sdk_tools):
            continue
        parts = bin_dir.relative_to(sdk_tools).parts
        if len(parts) != 4 or parts[0] != parts[2] or parts[3] != "bin":
            continue
        reserve = _WINDOWS_GCC_PROBE_LENGTH.get(parts[0])
        if reserve is None:
            continue
        try:
            bundle = bin_dir.parent.resolve(strict=True)
            if not bundle.is_relative_to(root.resolve(strict=True) / "tools"):
                raise ValueError("The compiler bundle is outside the MCU Flasher SDK.")
            # CMake can expand DOS short names. Use the physical length to decide when
            # it needs a junction directly to the bundle, below the SDK and version folders.
            limit = 259 - reserve
            if esp_idf_path_ok(bundle, limit):
                continue
            alias = esp_idf_installation_alias(bundle, "gcc")
            if not esp_idf_path_ok(alias, limit):
                raise ValueError("The compiler junction is too long for GCC.")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise RuntimeError(f"ESP-IDF could not prepare the short Windows path for {parts[0]}. {error}") from error
        entries[index] = str(alias / "bin")
    return os.pathsep.join(entries)


def firmware_for_chip(board: str, port: str, *, report, cancelled) -> str:
    """The build the chip on ``port`` needs: its picker board's, or the variant its eFuses call for."""
    if board != "ESP32_GENERIC_S3":
        return board
    root = tool_store()
    try:
        lines = run_tool([venv_python(root / "python"), "-I", "-B", "-u", "-m", "esptool", "--chip", "esp32s3",
                          "--port", port, "chip_id"], cwd=root, cancelled=cancelled, timeout=60, capture=True)
    except (OSError, RuntimeError) as error:
        report(f"The board's PSRAM could not be read ({error}); writing the ESP32-S3 firmware.")
        return board
    psram = re.search(r"Embedded PSRAM (\d+)\s*MB", "\n".join(lines))
    if psram and int(psram.group(1)) >= 8:
        report(f"This ESP32-S3 has {psram.group(1)} MB of octal PSRAM: writing its Octal-SPIRAM firmware.")
        return VARIANTS[0].id
    return board


# ESP-IDF scripts import their sibling files (idf_tools.py imports python_version_checker), and idf.py
# runs ``python idf_tools.py check-python-dependencies`` itself. Python adds a script's folder to
# sys.path, but on Windows the embeddable runtime's ._pth turns that off (sys.flags.safe_path) for
# every environment made from it. This site-packages hook puts it back for .py scripts only.
_SCRIPT_DIRECTORY_HOOK_NAME = "_mcu_flasher_script_dir.pth"
_SCRIPT_DIRECTORY_HOOK = (
    "import sys, os; sys.flags.safe_path and sys.argv and sys.argv[0].lower().endswith('.py') "
    "and os.path.isfile(sys.argv[0]) and sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[0])))\n"
)


def _ensure_script_directory_hook(root: Path) -> None:
    """Let ESP-IDF's Python run its scripts directly on Windows (see _SCRIPT_DIRECTORY_HOOK)."""
    if sys.platform != "win32":
        return
    site_packages = root / "python/Lib/site-packages"
    if not site_packages.is_dir():
        return
    hook = site_packages / _SCRIPT_DIRECTORY_HOOK_NAME
    try:
        if hook.read_text(encoding="utf-8") == _SCRIPT_DIRECTORY_HOOK:
            return
    except OSError:
        pass
    hook.write_text(_SCRIPT_DIRECTORY_HOOK, encoding="utf-8")


def _ensure_idf_python_version(root: Path) -> None:
    """Record the pinned ESP-IDF major/minor for the app-managed Python environment."""
    from src.modules.file_access import rename_exclusive

    environment = root / "python"
    marker = environment / "idf_version.txt"
    if marker.exists() or marker.is_symlink():
        return
    if environment.resolve() != root.resolve() / "python" or not venv_python(environment).is_file():
        raise RuntimeError("The application’s ESP-IDF Python environment is unavailable.")

    # ESP-IDF creates this marker only when it creates the venv itself.
    version = ".".join(IDF_VERSION.removeprefix("v").split(".")[:2])
    with tempfile.TemporaryDirectory(prefix=".idf-version-", dir=environment) as staging:
        candidate = Path(staging) / marker.name
        candidate.write_text(version, encoding="utf-8")
        try:
            rename_exclusive(candidate, marker)
        except FileExistsError:
            # An existing marker belongs to ESP-IDF's own compatibility check.
            pass


def install_idf(*, report, cancelled, progress=None, firmware=None):
    """Download the two matching releases and the ESP32-family host tools, then prepare each board's firmware.

    ``report`` receives the installer's own output lines; ``progress``, when
    given, receives a ``SetupStatus`` for one replace-in-place progress line;
    ``firmware(board, index, count, ok)`` marks each board's start (``ok`` is
    None) and its outcome. Returns the boards whose firmware did not build.
    """
    if os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME") or os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME"):
        raise RuntimeError("ESP-IDF setup runs in Bootstrap. Start it from Settings to reopen this workspace afterward.")
    root = tool_store()
    with _idf_lock(root):
        if idf_ready():
            _ensure_idf_python_version(root)
            _ensure_script_directory_hook(root)
            return []
        tracker = SetupProgress(progress)
        with _setup_log(root, report, tracker, "w") as record:
            record(f"ESP-IDF setup log: {root / 'setup.log'}")
            try:
                failed = _prepare_idf(root, record, cancelled, tracker, firmware)
            except (InterruptedError, KeyboardInterrupt):
                record("ESP-IDF setup cancelled.")
                raise
            except Exception as error:
                record(f"ESP-IDF setup failed: {error}")
                raise
            if not idf_ready():
                # The workspace asks this same question; never report success it would refuse.
                record("ESP-IDF setup failed: the finished SDK did not pass the readiness check.")
                raise RuntimeError("The finished SDK did not pass the readiness check.")
            record(_SETUP_FINISHED)
            return failed


@contextmanager
def _setup_log(root: Path, report, tracker: SetupProgress, mode: str):
    """``record(line)``: setup.log and ``report`` get each line, except what only moves the live line."""
    with (root / "setup.log").open(mode, encoding="utf-8", errors="replace", buffering=1) as log:
        def record(line):
            if tracker.consume(line):
                return
            log.write(line + "\n")
            report(line)

        yield record


def _firmware_built(root: Path, board: Board) -> bool:
    """Whether ``board`` has firmware from the current MicroPython source (a quick file check)."""
    if board.chip == "esp8266":
        image = root / "dist" / _ESP8266_RELEASE.name
        return image.is_file() and image.stat().st_size == _ESP8266_RELEASE.size
    build = root / "builds" / board.id / "firmware"
    port = _firmware_project(root, board.id)
    return (build / "firmware.bin").is_file() and not _stale_build(build, port)


def _windows_project(root: Path, board: str) -> Path:
    return root / "tmp" / "mpy" / board


def _firmware_project(root: Path, board: str) -> Path:
    layout = root / "builds" / board / "windows-build.json"
    if sys.platform == "win32" and _record(layout).get("layout") == _WINDOWS_BUILD_LAYOUT:
        return _windows_project(root, board)
    return micropython_source() / "ports/esp32"


def firmware_ready(board: str) -> bool:
    """Whether ``board``'s firmware (a FIRMWARE_TARGETS id) is built from the current source, so writing it
    needs no build."""
    entry = next((item for item in FIRMWARE_TARGETS if item.id == board), None)
    return entry is not None and _firmware_built(tool_store(), entry)


def _firmware_failure_receipt() -> dict:
    receipt = {"source": str(micropython_source() / "ports/esp32")}
    if sys.platform == "win32":
        receipt["layout"] = _WINDOWS_BUILD_LAYOUT
    return receipt


def firmware_pending() -> list[Board]:
    """Boards Bootstrap prepares: ESP-IDF is ready, but their firmware is missing or was built from
    an earlier source, and their last build from this source did not fail."""
    if not idf_ready():
        return []
    root = tool_store()
    failure = _firmware_failure_receipt()
    return [board for board in FIRMWARE_TARGETS if not _firmware_built(root, board)
            and _record(root / "builds" / board.id / _FAILED_MARK) != failure]


def prepare_firmware(*, report, cancelled, progress=None, firmware=None):
    """Build the boards ``firmware_pending`` lists, so an upload never waits for its firmware.

    The arguments are ``install_idf``'s; setup.log keeps this output after the setup's own.
    Returns the boards whose firmware did not build.
    """
    root = tool_store()
    with _idf_lock(root):
        boards = firmware_pending()
        if not tool_wheels_ready():
            prepare_tool_wheels(venv_python(root / "python"), cwd=root, report=report, cancelled=cancelled,
                                environment=_environment())
        if not boards:
            return []
        tracker = SetupProgress(progress)
        tracker.STAGES = {"firmware": SetupProgress.STAGES["firmware"]}  # The bar counts only this stage.
        with _setup_log(root, report, tracker, "a") as record:
            record(f"Preparing MicroPython firmware for {', '.join(board.id for board in boards)}…")
            try:
                execution, env = _firmware_environment(root, cancelled)
                return _prepare_boards(execution, boards, env, record, cancelled, tracker, firmware)
            except (InterruptedError, KeyboardInterrupt):
                record("MicroPython firmware preparation cancelled.")
                raise
            except Exception as error:
                record(f"MicroPython firmware preparation failed: {error}")
                raise


# Released firmware archives (about 2 MB each) fetched at once. The network sets their pace, so one at a
# time only waited; four keeps GitHub and a slow link comfortable.
_FETCH_WORKERS = 4


def _released_firmware(board: Board) -> bool:
    """Whether ``board``'s firmware comes ready-made: MicroPython's ESP8266 image or a released archive."""
    return board.chip == "esp8266" or _firmware_asset(board.id) is not None


def _prepare_boards(root: Path, boards, env: dict, report, cancelled, progress, firmware=None) -> list[str]:
    """Prepare firmware, reporting the IDs that did not build.

    Ready-made firmware downloads side by side first; a board without one, or whose archive could not be
    used, builds here afterwards (in turn, or two at a time on Windows, where each has its own project).
    """
    progress.begin("firmware")
    boards = list(boards)
    failed, build = _fetch_released_boards(root, [board for board in boards if _released_firmware(board)],
                                           report, cancelled, progress, firmware)
    build = sorted(build + [board for board in boards if not _released_firmware(board)], key=boards.index)
    if build:
        progress.board_queue((), 0.0)  # The builds show their own line.
        if sys.platform == "win32":
            failed += _prepare_windows_boards(root, build, env, report, cancelled, progress, firmware)
        else:
            failed += _build_boards_in_turn(root, build, env, report, cancelled, progress, firmware)
    progress.fraction(1.0)
    progress.finish()
    return [board.id for board in boards if board.id in failed]


def _fetch_released_boards(root: Path, boards, report, cancelled, progress, firmware) -> tuple[list[str], list]:
    """Download and unpack ``boards``' ready-made firmware side by side.

    Returns the IDs that failed and the boards left to a local build (their archive could not be used).
    Each board's output lines carry its ID, as the Windows builds' do.
    """
    if not boards:
        return [], []
    from src.modules.https_trust import ensure_https_trust
    ensure_https_trust()  # Once, before the workers' first downloads.
    lock = threading.Lock()
    stop = threading.Event()
    states = ["Waiting"] * len(boards)
    finished = [0]

    def stopped():
        return stop.is_set() or bool(cancelled and cancelled())

    def publish(*, force=False):
        progress.board_queue(list(zip((board.id for board in boards), states)), finished[0] / len(boards),
                             force=force)

    def fetch_one(index, board):
        if stopped():
            raise InterruptedError("MicroPython firmware preparation cancelled.")

        def say(line):
            with lock:
                report(f"[{board.id}] {line}")

        with lock:
            states[index] = "Downloading…"
            publish(force=True)
        local = False
        if board.chip == "esp8266":
            try:
                _download(_ESP8266_RELEASE, root / "dist", report=say, cancelled=stopped)
                ok = True
            except InterruptedError:
                raise
            except Exception as error:
                if stopped():
                    raise InterruptedError("MicroPython firmware preparation cancelled.") from error
                say(f"MicroPython firmware for {board.id} could not be downloaded: {error}")
                ok = False
        else:
            ok = _install_prebuilt_firmware(root, board.id, report=say, cancelled=stopped)
            local = not ok
        if stopped():
            raise InterruptedError("MicroPython firmware preparation cancelled.")
        mark = root / "builds" / board.id / _FAILED_MARK
        with lock:
            if ok:
                mark.unlink(missing_ok=True)
            elif not local:
                _write_record(mark, _firmware_failure_receipt())
            states[index] = "Ready" if ok else "Builds next" if local else "Download failed"
            finished[0] += 1
            publish(force=True)
            if firmware is not None and not local:
                firmware(board, index, len(boards), ok)
        return ok, local

    publish(force=True)
    with ThreadPoolExecutor(max_workers=min(_FETCH_WORKERS, len(boards)),
                            thread_name_prefix="mcu-micropython-download") as pool:
        futures = [pool.submit(fetch_one, index, board) for index, board in enumerate(boards)]
        try:
            outcomes = [future.result() for future in futures]
        except BaseException:
            stop.set()
            for future in futures:
                future.cancel()
            raise
    failed = [board.id for board, (ok, local) in zip(boards, outcomes) if not ok and not local]
    return failed, [board for board, (_ok, local) in zip(boards, outcomes) if local]


def _build_boards_in_turn(root: Path, boards, env: dict, report, cancelled, progress, firmware) -> list[str]:
    """Build each board's firmware here, one after another (they share MicroPython's ESP32 project)."""
    failed = []
    for index, board in enumerate(boards):
        if firmware is not None:
            firmware(board, index, len(boards), None)  # The header switches before the board's first progress.
        progress.board(index, len(boards), board.id)
        # Earlier releases configured a probe here; the firmware build fetches the same components.
        _remove_tree(root / "builds" / board.id / "submodules")
        mark = root / "builds" / board.id / _FAILED_MARK
        try:
            _build_firmware(root, board.id, env, report=report, cancelled=cancelled, prebuilt=False)
            mark.unlink(missing_ok=True)
        except InterruptedError:
            raise
        except Exception as error:
            # The other boards stay usable, and using this one builds it again.
            report(f"MicroPython firmware for {board.id} did not build: {error}")
            failed.append(board.id)
            _write_record(mark, _firmware_failure_receipt())
        if firmware is not None:
            firmware(board, index, len(boards), board.id not in failed)
    return failed


def _firmware_jobs(root: Path) -> int:
    """Compiler jobs for firmware builds, which read only the SDK store and MicroPython's source.

    The application's own folder is left out of the disk check: run from a network drive it
    capped every build at one compiler, so each Windows board took about ten minutes."""
    from main.core.build_resources import get_optimal_compiler_jobs

    return get_optimal_compiler_jobs(storage_paths=(root, micropython_source()), storage_wait=True,
                                     storage_only=True)


def _prepare_windows_boards(root, boards, env, report, cancelled, progress, firmware):
    """Share one compiler budget and give each Windows build its own IDF project."""
    budget = _firmware_jobs(root)
    workers = min(2, len(boards), budget)
    jobs = max(1, budget // workers)
    source = (ensure_micropython_source(root, report=report, cancelled=cancelled)
              if any(board.chip != "esp8266" for board in boards) else None)
    env = dict(env, PATH=_windows_gcc_paths(root, env.get("PATH", "")))
    lock = threading.Lock()
    stop = threading.Event()
    states = ["Pending"] * len(boards)
    fractions = [0.0] * len(boards)

    def stopped():
        return stop.is_set() or bool(cancelled and cancelled())

    def publish(*, force=False):
        rows = zip((board.id for board in boards), states)
        progress.board_queue(rows, sum(fractions) / len(boards), force=force)

    def build_one(index, board):
        if stopped():
            raise InterruptedError("MicroPython firmware preparation cancelled.")
        largest_step_total = 0
        with lock:
            states[index] = "Building…"
            publish(force=True)

        def record(line):
            nonlocal largest_step_total
            with lock:
                report(f"[{board.id}] {line}")
                match = _NINJA_STEP.match(line)
                if match and int(match[2]) >= max(1, largest_step_total):
                    largest_step_total = int(match[2])
                    fractions[index] = max(fractions[index], min(0.99, int(match[1]) / largest_step_total))
                    states[index] = line[:128]
                elif not match and line.startswith(("Building MicroPython", "Executing action:", "Using MicroPython")):
                    states[index] = line[:128]
                publish()

        mark = root / "builds" / board.id / _FAILED_MARK
        ok = False
        try:
            _remove_tree(mark.parent / "submodules")
            _build_firmware(root, board.id, env, report=record, cancelled=stopped, source=source, jobs=jobs,
                            prebuilt=False)
            if stopped():
                raise InterruptedError("MicroPython firmware preparation cancelled.")
            mark.unlink(missing_ok=True)
            ok = True
        except InterruptedError:
            raise
        except Exception as error:
            if stopped():
                raise InterruptedError("MicroPython firmware preparation cancelled.") from error
            record(f"Firmware build failed: {error}")
            _write_record(mark, _firmware_failure_receipt())
        with lock:
            if stopped():
                raise InterruptedError("MicroPython firmware preparation cancelled.")
            states[index] = "Ready" if ok else "Build failed"
            fractions[index] = 1.0
            publish(force=True)
            if firmware is not None:
                firmware(board, index, len(boards), ok)
        return ok

    publish(force=True)
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="mcu-micropython-firmware") as pool:
        futures = [pool.submit(build_one, index, board) for index, board in enumerate(boards)]
        try:
            return [board.id for board, future in zip(boards, futures) if not future.result()]
        except BaseException:
            stop.set()
            for future in futures:
                future.cancel()
            raise


def _prepare_idf(root: Path, report, cancelled, progress=None, firmware=None):
    progress = progress if progress is not None else SetupProgress()
    (root / "ready.json").unlink(missing_ok=True)
    base = private_python()
    if not base.is_file():
        raise RuntimeError("The application's private Python is unavailable. Run Bootstrap Repair.")
    physical_root, private_base = root, base
    _ensure_store_folders(physical_root)
    root, base = _idf_execution_paths(root, base)
    if root != physical_root:
        report(f"Using Windows tool path {root}. The SDK stays at {physical_root}.")
    env = _idf_environment(root)
    for stale in (*physical_root.glob(".clone-*"), *physical_root.glob(".*.download*")):
        # Earlier releases staged Git clones here; a locked one could outlive its cleanup.
        try:
            _remove_tree(stale)
        except OSError:
            pass
    # ESP32-S3's USB component still arrives through Git, on its first configuration.
    _prepare_git(root, env, report, cancelled, progress)
    versions = run_tool([base, "-I", "-B", "-c", "import sys; print(sys.version.split()[0])"],
                        cwd=root, environment=env, cancelled=cancelled, capture=True)
    report(f"Using the application’s private Python {versions[-1]}.")
    idf = root / "esp-idf"
    # Stores set up before release archives hold a Git clone, published once its submodules were complete.
    if ((idf / ".git").exists() and (root / "build-tools.json").is_file()
            or _record(idf / _RELEASE_MARK).get("sha256") == _IDF_RELEASE.sha256):
        progress.skip("esp-idf")
        progress.skip("esp-idf-unpack")
    else:
        progress.begin("esp-idf")
        archive = _download(_IDF_RELEASE, root / "dist", report=report, cancelled=cancelled, progress=progress)
        progress.begin("esp-idf-unpack")
        report(f"Unpacking {_IDF_RELEASE.name} to {idf}…")
        _unpack_release(idf, archive, _IDF_RELEASE, cancelled=cancelled, progress=progress.fraction)
    ensure_micropython_source(physical_root, report=report, cancelled=cancelled, progress=progress)
    chips = [board.name.split(" /")[0] for board in BOARDS if board.chip in CHIPS]
    report(f"Installing ESP-IDF tools for {', '.join(chips[:-1])} and {chips[-1]}…")
    progress.begin("tools")
    build_tools = _idf_build_tools(root)
    tools = idf_script_command(base, idf / "tools/idf_tools.py", "--tools-json", build_tools, unbuffered=True)
    _install_idf_tools([*tools, "install", "--targets", ",".join(CHIPS)], cwd=idf, env=env,
                       report=report, cancelled=cancelled)
    if sys.platform == "win32":
        _repair_windows_toolchains(tools, root=root, cwd=idf, env=env,
                                   report=report, cancelled=cancelled)
    else:
        _install_idf_tools([*tools, "install", "--targets", ",".join(CHIPS), "cmake", "ninja"], cwd=idf,
                           env=env, report=report, cancelled=cancelled)
    report("Preparing ESP-IDF’s private Python environment…")
    progress.begin("python")
    python = venv_python(root / "python")
    if not _heal_idf_python(root, base, versions[-1], env, report, cancelled):
        # The official installer refuses to create its own environment from
        # a venv. Create it with our private host interpreter first. A python.exe
        # that cannot start (empty DLLs from an earlier symlinked copy on a network
        # share, or a base Python folder that is gone) is never reused: virtualenv
        # would keep those files.
        _remove_tree(root / "python")
        _create_venv(base, root / "python", copies=sys.platform == "win32", cwd=root, environment=env,
                     report=report, cancelled=cancelled, timeout=180)
    # Retry pip preparation even if an interrupted setup left python.exe.
    if run_tool([python, "-I", "-B", "-m", "pip", "--version"],
                cwd=root, environment=env, cancelled=cancelled, check=False):
        run_tool([python, "-I", "-B", "-m", "ensurepip"], cwd=root,
                 environment=env, report=report, cancelled=cancelled, timeout=180)
    _ensure_idf_python_version(root)
    _ensure_script_directory_hook(root)
    run_tool([*tools, "install-python-env", "--features=core"],
             cwd=idf, environment=env, report=report, cancelled=cancelled, timeout=_DOWNLOAD_LIMIT, stall=_DOWNLOAD_STALL)
    _pip_install(python, [MPY_CROSS], cwd=root, report=report, cancelled=cancelled, environment=env)
    report("Keeping the sketch tools' wheels, so new sketches get mpy-cross and mpremote offline…")
    prepare_tool_wheels(python, cwd=root, report=report, cancelled=cancelled, environment=env)
    activated = _idf_export(root, base, env, cancelled)
    version = run_tool(idf_script_command(python, idf / "tools/idf.py", "--version"),
                       cwd=root, environment=activated, cancelled=cancelled, capture=True)
    if not any(IDF_VERSION in line for line in version):
        raise RuntimeError(f"ESP-IDF did not report {IDF_VERSION}.")
    report("Preparing MicroPython firmware for each supported board…")
    failed = _prepare_boards(root, FIRMWARE_TARGETS, activated, report, cancelled, progress, firmware)
    if len(failed) == len(FIRMWARE_TARGETS):
        raise RuntimeError("No MicroPython firmware built; the reasons are above.")
    _write_record(root / "ready.json", dict(_SETUP_RECEIPT, base=str(private_base)))
    return failed


def _stale_build(build: Path, port: Path) -> bool:
    """Whether CMake would refuse ``build``: it was configured where the store or the source no longer is."""
    expected = {"CMAKE_CACHEFILE_DIR:INTERNAL": build, "CMAKE_HOME_DIRECTORY:INTERNAL": port}
    try:
        with (build / "CMakeCache.txt").open(encoding="utf-8", errors="replace") as cache:
            recorded = {name: value.strip() for name, _, value in (line.partition("=") for line in cache)
                        if name in expected}
    except OSError:
        return False
    try:
        return any(not os.path.samefile(value, expected[name]) for name, value in recorded.items())
    except OSError:
        return True


def _record_release_lockfiles(root: Path, port: Path, env: dict, cancelled) -> None:
    """MicroPython's build compares its component lockfiles with `git diff` and fails a strict build
    when that cannot run. A release has no history, so record its own lockfiles as the base."""
    if (port / f".git/refs/tags/v{MICROPYTHON_VERSION}").is_file():
        return
    _remove_tree(port / ".git")
    quiet = dict(env, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    for command in (["init", "-q"], ["add", "lockfiles"],
                    ["-c", "user.name=MCU Flasher", "-c", "user.email=setup@mcu-flasher.invalid",
                     "commit", "-q", "--no-verify", "-m", f"MicroPython {MICROPYTHON_VERSION} lockfiles"],
                    ["tag", f"v{MICROPYTHON_VERSION}"]):
        run_tool([_git_path(root) or "git", *command], cwd=port, environment=quiet, cancelled=cancelled)


@contextmanager
def idf_firmware(board: str, *, report, cancelled):
    """Yield the exact IDF project/flash command for ``board``: the firmware Bootstrap prepared,
    or a fresh build when it has none from the current source."""
    root = tool_store()
    with _idf_lock(root):
        if not idf_ready():
            raise RuntimeError("Install ESP-IDF from Settings to build MicroPython firmware.")
        prepared = firmware_ready(board)
        root, env = _firmware_environment(root, cancelled)
        if prepared:
            # A rebuild would only reconfigure (online) and confirm the same images.
            chip = next(entry.chip for entry in FIRMWARE_TARGETS if entry.id == board)
            project = _firmware_project(root, board)
            source = micropython_source() if project == _windows_project(root, board) else None
            command = [venv_python(root / "python")] if chip == "esp8266" else _idf_command(
                root, board, root / "builds" / board / "firmware", source=source)
            build = root / "dist" / _ESP8266_RELEASE.name if chip == "esp8266" else root / "builds" / board / "firmware"
            report(f"Using the MicroPython {MICROPYTHON_VERSION} {board} firmware Bootstrap prepared.")
        else:
            command, build = _build_firmware(root, board, env, report=report, cancelled=cancelled)
        yield command, _firmware_project(root, board), env, build


def _firmware_environment(root: Path, cancelled) -> tuple[Path, dict]:
    """The store's execution path and ESP-IDF's exported environment, for firmware builds."""
    root, base = _idf_execution_paths(root, private_python())
    _ensure_idf_python_version(root)
    _ensure_script_directory_hook(root)
    env = _idf_environment(root)
    git = _git_path(root)
    if not git:
        raise RuntimeError("Git is unavailable. Run MicroPython setup again.")
    env["PATH"] = str(Path(git).parent) + os.pathsep + env.get("PATH", "")
    return root, _idf_export(root, base, env, cancelled)


def _firmware_asset(board: str) -> _Release | None:
    """``board``'s released firmware archive, or None when the release has none for it."""
    pinned = _FIRMWARE_ASSETS.get(board)
    if pinned is None:
        return None
    name = f"micropython-{MICROPYTHON_VERSION}-{board}.zip"
    return _Release(name, *pinned, (f"https://github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/releases/download/"
                                    f"{_FIRMWARE_TAG}/{name}",))


def _install_prebuilt_firmware(root: Path, board: str, *, report, cancelled) -> bool:
    """Put ``board``'s released firmware in its build folder, as a build would leave it.

    The archive is checked against its pinned size and SHA-256 and must hold exactly the
    flash images for ``board``'s chip. False, after saying why, leaves the board to a local build.
    """
    release = _firmware_asset(board)
    if release is None:
        return False
    chip = next(entry.chip for entry in FIRMWARE_TARGETS if entry.id == board)
    build = root / "builds" / board / "firmware"
    staging = build.with_name("firmware.prebuilt")
    try:
        archive = _download(release, root / "dist" / "firmware", report=report, cancelled=cancelled)
        _remove_tree(staging)
        with zipfile.ZipFile(archive) as bundle:
            if sorted(bundle.namelist()) != sorted(_PREBUILT_FILES):
                raise RuntimeError("the archive holds other files than the firmware images")
            for name in _PREBUILT_FILES:
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(bundle.read(name))
        options = json.loads((staging / "flasher_args.json").read_text(encoding="utf-8"))["extra_esptool_args"]
        if options.get("chip") != chip:
            raise RuntimeError(f"the firmware is for {options.get('chip')}, not {chip}")
        if cancelled and cancelled():
            raise InterruptedError("MicroPython operation cancelled.")
        # A Windows layout record would point the flash step at a local build's project folder.
        (build.parent / "windows-build.json").unlink(missing_ok=True)
        _remove_tree(build)
        os.replace(staging, build)
    except InterruptedError:
        raise
    except Exception as error:
        report(f"The released {board} firmware could not be used ({error}); building it here instead.")
        try:
            _remove_tree(staging)
        except OSError:
            pass
        return False
    report(f"Using MicroPython {MICROPYTHON_VERSION}'s released {board} firmware (no build needed).")
    return True


def _build_firmware(root: Path, board: str, env: dict, *, report, cancelled, source=None, jobs=None, prebuilt=True):
    """Build ``board`` with ESP-IDF's exported ``env``; return its idf.py command and build folder.

    ESP8266 has no ESP-IDF build: its command is the SDK's Python (for esptool)
    and its "build" is MicroPython's official firmware image. An ESP32-family board
    with a released firmware archive takes that instead of compiling, unless ``prebuilt`` is False
    (Bootstrap already tried it).
    """
    chip = next(entry.chip for entry in FIRMWARE_TARGETS if entry.id == board)
    if chip == "esp8266":
        report(f"Using MicroPython {MICROPYTHON_VERSION}'s official {board} firmware from micropython.org.")
        image = _download(_ESP8266_RELEASE, root / "dist", report=report, cancelled=cancelled)
        return [venv_python(root / "python")], image
    if prebuilt and _install_prebuilt_firmware(root, board, report=report, cancelled=cancelled):
        build = root / "builds" / board / "firmware"
        return _idf_command(root, board, build), build
    if source is None:
        source = ensure_micropython_source(root, report=report, cancelled=cancelled)
    port = source / "ports/esp32"
    build = root / "builds" / board / "firmware"
    layout = build.parent / "windows-build.json"
    expected_layout = {"layout": _WINDOWS_BUILD_LAYOUT}
    new_layout = sys.platform == "win32" and _record(layout) != expected_layout
    if jobs is None:
        jobs = _firmware_jobs(root)
    if sys.platform == "win32":
        from src.modules.micropython_windows import prepare_project

        project = _windows_project(root, board)
        prepare_project(source, project)
        scratch = project / "scratch"
        scratch.mkdir(exist_ok=True)
        # Both the configuration and Ninja must inherit the same compiler paths.
        env = dict(env, PATH=_windows_gcc_paths(root, env.get("PATH", "")),
                   TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch),
                   IDF_COMPONENT_CACHE_PATH=str(project / "component-cache"), MCU_FLASHER_QSTR_JOBS=str(jobs))
    else:
        project = port
    if new_layout or _stale_build(build, project):
        _remove_tree(build)
    if new_layout:
        _write_record(layout, expected_layout)
    _record_release_lockfiles(root, project, env, cancelled)
    library = _BT_LIBS.get(chip)
    if library and not any((root / "esp-idf" / library).glob("*")):
        run_tool([_git_path(root) or "git", "-c", "protocol.file.allow=never", "submodule", "update", "--init",
                  "--filter=tree:0", "--", library], cwd=root / "esp-idf", environment=env, report=report,
                 cancelled=cancelled, timeout=_DOWNLOAD_LIMIT, stall=_DOWNLOAD_STALL)
    command = _idf_command(root, board, build, source=source if sys.platform == "win32" else None)
    compiler = run_tool([command[0], "-I", "-B", "-c", "from mpy_cross import mpy_cross; print(mpy_cross)"],
                        cwd=project, environment=env, cancelled=cancelled, capture=True)
    env["MICROPY_MPYCROSS"] = compiler[-1]
    env["MICROPY_MAINTAINER_BUILD"] = "1"
    # The release's own version, whether the store came from Git or a release archive.
    env["MICROPY_GIT_TAG"] = f"v{MICROPYTHON_VERSION}"
    env["MICROPY_GIT_HASH"] = _SETUP_RECEIPT["micropython"][:10]
    report(f"Building MicroPython {MICROPYTHON_VERSION} for {board} with ESP-IDF {IDF_VERSION}…")
    # The first configuration of a board downloads its ESP-IDF components.
    run_tool([*command, "reconfigure"], cwd=project, environment=env, report=report,
             cancelled=cancelled, timeout=_DOWNLOAD_LIMIT, stall=_DOWNLOAD_STALL)
    cmake = shutil.which("cmake", path=env["PATH"])
    if not cmake:
        raise RuntimeError("CMake is missing from the ESP-IDF environment. Run the optional setup again.")
    run_tool([cmake, "--build", build, "--parallel", str(jobs)], cwd=project, environment=env,
             report=report, cancelled=cancelled, timeout=1800)
    makeimg = idf_script_command(command[0], port / "makeimg.py", build / "sdkconfig",
                                 build / "bootloader/bootloader.bin", build / "partition_table/partition-table.bin",
                                 build / "micropython.bin", build / "firmware.bin", build / "micropython.uf2")
    run_tool(makeimg, cwd=project, environment=env, report=report, cancelled=cancelled)
    return command, build


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Prepare a sketch's pinned MicroPython tools in Bootstrap.")
    parser.add_argument("--prepare-project-tools", type=Path, required=True)
    raise SystemExit(_prepare_project_packages(parser.parse_args().prepare_project_tools))
