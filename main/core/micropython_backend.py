"""MicroPython operations using the workspace's saved project and exact target."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading

from main.core.config import load_gui_config, port_occupied_owner
from main.core.file_utils import get_project_root_source_files
from main.core.sketch_project import read_entry
from src.modules.micropython_tools import idf_firmware, install_project_tools, run_tool
from src.modules.platform_runtime import app_cache_dir

_ESP32_CHIPS = frozenset({"esp32", "esp32c2", "esp32c3", "esp32c5", "esp32c6", "esp32p4", "esp32s2", "esp32s3"})
_FIRMWARE_BOARDS = {
    ("esp32", "esp32dev"): "ESP32_GENERIC",
    ("esp32s3", "esp32-s3-devkitc-1"): "ESP32_GENERIC_S3",
}


def serial_chip(info: dict) -> str:
    chip = str(info.get("mcu") or info.get("build_mcu") or "").lower().replace("-", "")
    if (info.get("platform") == "espressif32" and info.get("pio_resolved") is not False
            and info.get("pio_resolution_status") != "ambiguous" and info.get("board")
            and chip in _ESP32_CHIPS):
        return chip
    return ""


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

    def report(line, tag="info"):
        if line.startswith("SERIAL "):
            api.emit("serial:log", {"text": line[7:], "tag": "serial", "newline": True, "stream": False})
        else:
            api.emit("console:log", {"text": line, "tag": tag, "newline": True})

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
            info = api._resolve_board_info(selected_board) if selected_board else {}
            chip = serial_chip(info)
            if kind in ("upload", "flash"):
                if not chip:
                    raise RuntimeError("Select an exact ESP32-family board in Controls.")
                verify_port(info)
            if kind in ("firmware", "flash"):
                board = firmware_board(info)
                if not board:
                    raise RuntimeError("Firmware builds support ESP32 Dev Module and ESP32-S3-DevKitC-1.")
                with idf_firmware(board, report=report, cancelled=cancelled) as (command, directory, env, build):
                    if kind == "flash":
                        from main.core.target_profile import serial_upload_speed
                        info = dict(info, require_upload_port=True, upload_protocol="esptool")
                        speed = serial_upload_speed(info, str(getattr(api, "upload_speed", ""))) or "115200"
                        bridge = api._monitor_restarts_upload(port, info)
                        reset, images = _flash_recipe(build, chip, external_bridge=bridge)
                        target = [command[0], "-I", "-B", "-u", "-m", "esptool",
                                  "--chip", chip, "--port", port, "--baud", speed]
                        begin_write(info)
                        if erase:
                            run_tool([*target, "--after", "no_reset", "erase_flash"],
                                     cwd=directory, environment=env, report=report, timeout=120)
                            verify_port(info)
                        run_tool([*target, *reset, *images], cwd=directory, environment=env,
                                 report=report, timeout=240)
                        if bridge:
                            api.set_baud_rate(115200, allow_reset=False)
                            api._require_board_restart(port, selected_board, info)
                    else:
                        report(f"Firmware build saved to {build}.")
            else:
                if not project or not (project / "main.py").is_file():
                    raise RuntimeError("Open a MicroPython sketch with a root main.py file.")
                scratch = app_cache_dir() / "micropython-work"
                scratch.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix="sketch-", dir=scratch) as staging:
                    python, files = _compile(project, Path(staging), report, cancelled)
                    if kind == "upload":
                        begin_write(info)
                        script = Path(__file__).resolve().parents[2] / "src/modules/micropython_serial.py"
                        run_tool([python, "-I", "-B", "-u", script, port, chip, *files],
                                 cwd=Path(staging), report=report, timeout=240)
            if cancelled():
                raise InterruptedError("MicroPython operation cancelled.")
            success = True
            report(f"{title} completed.", "success")
        except InterruptedError:
            report(f"{title} cancelled.", "warning")
        except Exception as error:
            report(str(error), "error")
            api.emit("notification", {"title": f"{title} failed", "message": str(error), "type": "error"})
        finally:
            try:
                if monitor_paused and api.current_port == port and not api.serial_running:
                    if success:
                        api.set_baud_rate(115200, allow_reset=False)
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
        report(str(error), "error")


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
        run_tool([python, "-I", "-B", "-m", "mpy_cross", "-s", target.name,
                  "-o", target.with_suffix(".mpy"), "--", target.name],
                 cwd=staging, report=report, cancelled=cancelled)
    return python, staged
