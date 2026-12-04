"""MicroPython operations using the workspace's saved project and exact target."""
from __future__ import annotations

import json
import re
from collections import deque
from pathlib import Path
import tempfile
import threading
import time

from main.core.config import load_gui_config, port_occupied_owner
from main.core.constants import DEFAULT_UPLOAD_SPEED, MICROPYTHON_REPL_BAUD
from main.core.file_utils import get_project_root_source_files
from main.core.micropython_log import MicroPythonBuildLog, MicroPythonCompileError
from main.core.sketch_project import read_entry
from src.modules.micropython_tools import idf_firmware, idf_ready, install_project_tools, run_tool, tool_store

_ESP32_CHIPS = frozenset({"esp32", "esp32c2", "esp32c3", "esp32c5", "esp32c6", "esp32h2", "esp32p4", "esp32s2", "esp32s3"})
_FIRMWARE_BOARDS = {
    ("esp32", "esp32dev"): "ESP32_GENERIC",
    ("esp32s2", "esp32-s2-saola-1"): "ESP32_GENERIC_S2",
    ("esp32s3", "esp32-s3-devkitc-1"): "ESP32_GENERIC_S3",
    ("esp32c3", "esp32-c3-devkitm-1"): "ESP32_GENERIC_C3",
    ("esp32c6", "esp32-c6-devkitc-1"): "ESP32_GENERIC_C6",
}
FIRMWARE_BOARD_NAMES = "ESP32 Dev Module, ESP32-S2-Saola-1, ESP32-S3-DevKitC-1, ESP32-C3-DevKitM-1 or ESP32-C6-DevKitC-1"


# MCU families in the upstream MicroPython firmware catalog. mpy-cross checks
# Python source at the family level; firmware and REPL upload have separate gates.
_OTHER_PROGRAM_CHIPS = re.compile(
    r"esp8266|rp2040|rp2350[ab]?|(?:at)?samd(?:21|51)[a-z0-9]+|"
    r"stm32(?:f0|f4|f7|g0|g4|h5|h7|l0|l1|l4|n6|u5|wb|wl)[a-z0-9]+|"
    r"m?imxrt(?:101[015]|102[01]|105[02]|106[0124]|117[06])[a-z0-9]*|"
    r"nrf(?:51(?:422|822)|528(?:32|40)|9160)|ra(?:4m1|4w1|6m1|6m2|6m5)|"
    r"cc3200|ae722f80f55d5xx|pse846gps2dbzc4"
)


def _chip_name(info: dict) -> str:
    return str(info.get("mcu") or info.get("build_mcu") or "").strip().lower().replace("-", "")


def _exact_platformio_board(info: dict) -> bool:
    return bool(info.get("board") and info.get("pio_resolved") is not False
                and info.get("pio_resolution_status") != "ambiguous")


def serial_chip(info: dict) -> str:
    chip = _chip_name(info)
    if _exact_platformio_board(info) and info.get("platform") == "espressif32" and chip in _ESP32_CHIPS:
        return chip
    return ""


def program_target(info: dict) -> bool:
    chip = _chip_name(info)
    if serial_chip(info):
        return True
    if not _OTHER_PROGRAM_CHIPS.fullmatch(chip):
        return False
    if _exact_platformio_board(info):
        return True
    if info.get("backend") == "arduino-cli":
        from src.modules.arduino_cli_support import source_target_proof
        return source_target_proof(info)
    return False


def firmware_board(info: dict) -> str:
    return _FIRMWARE_BOARDS.get((serial_chip(info), info.get("board")), "")


def _flash_recipe(build: Path, chip: str, *, external_bridge: bool):
    """Read ESP-IDF's generated offsets and verify the complete image set."""
    recipe = json.loads((build / "flasher_args.json").read_text(encoding="utf-8"))
    options = recipe["extra_esptool_args"]
    if options["chip"] != chip:
        raise ValueError("The built MicroPython firmware targets a different chip.")
    reset = "no_reset" if external_bridge else options["after"]
    command = ["--before", options["before"], "--after", reset]
    if not options["stub"]:
        command.append("--no-stub")
    images = []
    filenames = set()
    for offset, relative in recipe["flash_files"].items():
        address = int(offset, 0)
        image = (build / relative).resolve()
        if not image.is_relative_to(build.resolve()) or not image.is_file() or image.stat().st_size == 0:
            raise ValueError(f"ESP-IDF reported a missing flash image at {offset}.")
        images.extend((hex(address), str(image)))
        filenames.add(image.name)
    if not {"bootloader.bin", "partition-table.bin", "micropython.bin"}.issubset(filenames):
        raise ValueError("ESP-IDF did not produce a complete bootloader, partition table and runtime.")
    return command, ["write_flash", *recipe["write_flash_args"], *images]


def start(api, kind: str, *, erase: bool = False) -> None:
    if api.is_busy or api.active_operation or api._operation_worker_alive():
        return
    title = {"compile": "MicroPython Compile", "upload": "MicroPython Upload",
             "firmware": "Build MicroPython Firmware", "flash": "Flash MicroPython Firmware"}[kind]
    if api._block_if_pending_ai_edits(title):
        return
    project, selected_board, port = api.sketch_dir_path, api.current_board, api.current_port
    cfg = load_gui_config()
    if getattr(api, "clear_console_on_action", cfg.get("clear_console_on_action", True)):
        api.emit("console:clear", None)
    if getattr(api, "clear_serial_on_action", cfg.get("clear_serial_on_action", False)):
        api.clear_serial_output()

    op = "upload" if kind in ("upload", "flash") else "compile"
    api._begin_operation_session()
    api.is_busy = True
    api.active_operation = op
    api._current_op_phase = "compiling"
    api.emit("operation:phase", {"phase": "compile", "is_busy": True, "can_stop": True, "op": op})
    api.emit("window:closable", {"closable": True})

    log = MicroPythonBuildLog(api, project, selected_board, port)

    def cancelled():
        return api._stop_requested

    monitor_paused = False

    def verify_port(info):
        if not port:
            raise RuntimeError("Select a serial port for this MicroPython operation.")
        api._check_write_connection(port, info)
        if api.current_board != selected_board or port_occupied_owner(port):
            raise RuntimeError("The selected target changed or its serial port is in use by another window.")

    def begin_write(info):
        nonlocal monitor_paused
        verify_port(info)
        with api._lock:
            if cancelled():
                raise InterruptedError("MicroPython operation cancelled.")
            api._current_op_phase = "flashing"
        api.emit("operation:phase", {"phase": "flash", "is_busy": True, "can_stop": False, "op": op})
        api.emit("window:closable", {"closable": False})
        api._stop_serial_monitor()
        monitor_paused = True
        verify_port(info)

    def worker():
        success = False
        try:
            firmware = kind in ("firmware", "flash")
            compile_stage = "Firmware build" if firmware else "Compilation"
            if firmware:
                log.heading("BUILDING MICROPYTHON FIRMWARE", "ESP-IDF", stage=compile_stage, activity="Compiling")
            else:
                log.heading("COMPILING", "mpy-cross", stage=compile_stage, activity="Compiling")
            info = dict(api._resolve_board_info(selected_board) or {}) if selected_board else {}
            chip = serial_chip(info)
            speed, protocol = "", ""
            if kind == "upload":
                speed, protocol = str(MICROPYTHON_REPL_BAUD), "MicroPython REPL"
            elif kind == "flash":
                # MicroPython has no Upload speed menu: firmware always flashes at 460800.
                info = dict(info, require_upload_port=True, upload_protocol="esptool")
                speed, protocol = str(DEFAULT_UPLOAD_SPEED), "esptool"
            log.target(info, port=port if protocol else "", speed=speed, protocol=protocol)
            if kind == "compile" and not program_target(info):
                raise RuntimeError("Select a MicroPython-compatible MCU in Controls before compiling.")
            if not idf_ready():
                raise RuntimeError("Install ESP-IDF from MicroPython settings before using this sketch.")
            if kind in ("upload", "flash"):
                log.stage = "Upload"
                if not chip:
                    raise RuntimeError("Select an exact ESP32-family board in Controls.")
                verify_port(info)
            log.stage = compile_stage
            compile_started = time.monotonic()
            if firmware:
                board = firmware_board(info)
                if not board:
                    raise RuntimeError(f"Firmware builds need {FIRMWARE_BOARD_NAMES}.")
                with idf_firmware(board, report=log.report, cancelled=cancelled) as (command, directory, env, build):
                    if cancelled():
                        raise InterruptedError("MicroPython operation cancelled.")
                    log.report(f"Firmware build saved to {build}.")
                    if kind == "flash":
                        log.heading("UPLOADING", "esptool", stage="Upload", activity="Uploading")
                        upload_started = time.monotonic()
                        bridge = api._monitor_restarts_upload(port, info)
                        reset, images = _flash_recipe(build, chip, external_bridge=bridge)
                        target = [command[0], "-I", "-B", "-u", "-m", "esptool",
                                  "--chip", chip, "--port", port, "--baud", speed]
                        begin_write(info)
                        if erase:
                            run_tool([*target, "--after", "no_reset", "erase_flash"],
                                     cwd=directory, environment=env, report=log.report, timeout=120)
                            verify_port(info)
                        run_tool([*target, *reset, *images], cwd=directory, environment=env,
                                 report=log.report, timeout=240)
                        if bridge:
                            api.set_baud_rate(MICROPYTHON_REPL_BAUD, allow_reset=False)
                            api._require_board_restart(port, selected_board, info)
                        log.uploaded(upload_started)
                    else:
                        elapsed = time.monotonic() - compile_started
                        log.write(f"  Firmware build successful! ({elapsed:.2f}s)", "success")
            else:
                if not project or not (project / "main.py").is_file():
                    raise RuntimeError("Open a MicroPython sketch with a root main.py file.")
                scratch = tool_store() / "sketch-work"
                scratch.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix="sketch-", dir=scratch) as staging:
                    python, files = _compile(project, Path(staging), log.report, cancelled)
                    if cancelled():
                        raise InterruptedError("MicroPython operation cancelled.")
                    log.compiled(len(files), compile_started)
                    if kind == "upload":
                        log.heading("UPLOADING", protocol, stage="Upload", activity="Uploading")
                        upload_started = time.monotonic()
                        begin_write(info)
                        log.write("  Connecting to the MicroPython REPL…", "magenta")
                        script = Path(__file__).resolve().parents[2] / "src/modules/micropython_serial.py"
                        run_tool([python, "-I", "-B", "-u", script, port, chip, *files],
                                 cwd=Path(staging), report=log.report, timeout=240)
                        log.uploaded(upload_started, files=len(files))
            if cancelled():
                raise InterruptedError("MicroPython operation cancelled.")
            success = True
            log.progress("Completed")
        except InterruptedError:
            log.write(f"  ■ {log.stage} stopped by user.", "warning")
            log.progress("Cancelled")
        except Exception as error:
            detail = log.failed(error)
            log.progress("Failed")
            api.emit("notification", {"title": f"MicroPython {log.stage.lower()} failed", "message": detail, "type": "error"})
        finally:
            try:
                if monitor_paused and api.current_port == port and not api.serial_running:
                    if success:
                        api.set_baud_rate(MICROPYTHON_REPL_BAUD, allow_reset=False)
                    api._start_serial_monitor(operation_handoff=True)
            finally:
                api.is_busy = False
                api.active_operation = api._current_op_phase = None
                api.emit("operation:phase", {"phase": "idle", "is_busy": False, "op": op, "success": success})
                api.emit("window:closable", {"closable": True})

    api._operation_worker = threading.Thread(target=worker, name="MCU_MicroPython", daemon=True)
    try:
        api._operation_worker.start()
    except RuntimeError as error:
        api._operation_worker = None
        api._release_requested_operation()
        log.failed(error)
        log.progress("Failed")


def _compile(project: Path, staging: Path, report, cancelled):
    """Compile and deploy the same snapshot, keeping generated bytes off the sketch."""
    sources = get_project_root_source_files(project, {".py"})
    if not any(path.name == "main.py" for path in sources):
        raise RuntimeError("Add a root main.py to this MicroPython sketch.")
    sources.sort(key=lambda path: (path.name == "main.py", path.name == "boot.py", path.name))
    folded_names = {path.name.casefold() for path in sources}
    if len(folded_names) != len(sources):
        raise ValueError("Use distinct Python filenames, including on case-insensitive filesystems.")
    staged = []
    for source in sources:
        if cancelled():
            raise InterruptedError("MicroPython operation cancelled.")
        target = staging / source.name
        target.write_bytes(read_entry(source))
        staged.append(target)
    python = install_project_tools(project, report=report, cancelled=cancelled)
    for target in staged:
        report(f"Compiling {target.name}…")
        output = deque(maxlen=100)
        result = run_tool([python, "-I", "-B", "-m", "mpy_cross", "-s", target.name,
                           "-o", target.with_suffix(".mpy"), "--", target.name],
                          cwd=staging, report=output.append, cancelled=cancelled, check=False)
        if result:
            raise MicroPythonCompileError(target.name, result, tuple(output))
        for line in output:
            report(line)
    return python, staged
