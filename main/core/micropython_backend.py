"""MicroPython operations using the workspace's saved project and exact target."""
from __future__ import annotations

import json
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
from src.modules.micropython_tools import (BOARDS, firmware_for_chip, firmware_ready, idf_firmware, idf_ready,
                                           install_project_tools, run_tool, tool_store)

# micropython_serial.py's exit code when the port answers, but not as a MicroPython REPL.
_NO_REPL = 3
# ... and when an ESP32-S3 runs the generic build for the other PSRAM mode (octal R8/R16V vs. quad).
_WRONG_BUILD = 5
# The Espressif devkits earlier releases paired with these firmwares, so the Schematic keeps their pinouts.
_DEVKITS = {"ESP32_GENERIC": "esp32dev", "ESP32_GENERIC_S2": "esp32-s2-saola-1", "ESP32_GENERIC_S3": "esp32-s3-devkitc-1",
            "ESP32_GENERIC_C3": "esp32-c3-devkitm-1", "ESP32_GENERIC_C6": "esp32-c6-devkitc-1"}


def board_info(name: str) -> dict:
    """The target of a MicroPython board picker row, or {} for any other name."""
    board = next((entry for entry in BOARDS if entry.name == name), None)
    if board is None:
        return {}
    return {"platform": "espressif8266" if board.chip == "esp8266" else "espressif32",
            "board": _DEVKITS.get(board.id, board.id), "mcu": board.chip, "micropython_board": board.id,
            "fqbn": board.id, "framework": "micropython", "upload_protocol": "esptool", "require_upload_port": True}


def boards() -> dict:
    """The MicroPython board picker's rows, by name."""
    return {board.name: board_info(board.name) for board in BOARDS}


def _board(info: dict):
    return next((entry for entry in BOARDS if entry.id == info.get("micropython_board")), None)


def serial_chip(info: dict) -> str:
    board = _board(info)
    return board.chip if board else ""


def program_target(info: dict) -> bool:
    """Compile checks the sketch for one of the MicroPython boards."""
    return _board(info) is not None


def firmware_board(info: dict) -> str:
    board = _board(info)
    return board.id if board else ""


def _flash_recipe(build: Path, chip: str, *, external_bridge: bool):
    """Read ESP-IDF's generated offsets and verify the complete image set."""
    if chip == "esp8266":
        # MicroPython's one ESP8266 image starts at 0x0; esptool reads the flash size from the chip.
        return (["--before", "default_reset", "--after", "no_reset" if external_bridge else "hard_reset"],
                ["write_flash", "--flash_size", "detect", "0x0", str(build)])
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
    # Address order: ESP-IDF lists the app before the partition table, and the Console numbers
    # the images bootloader, partitions, firmware, so esptool writes them in that order.
    for offset, relative in sorted(recipe["flash_files"].items(), key=lambda item: int(item[0], 0)):
        address = int(offset, 0)
        image = (build / relative).resolve()
        if not image.is_relative_to(build.resolve()) or not image.is_file() or image.stat().st_size == 0:
            raise ValueError(f"ESP-IDF reported a missing flash image at {offset}.")
        images.extend((hex(address), str(image)))
        filenames.add(image.name)
    if not {"bootloader.bin", "partition-table.bin", "micropython.bin"}.issubset(filenames):
        raise ValueError("ESP-IDF did not produce a complete bootloader, partition table and runtime.")
    return command, ["write_flash", *recipe["write_flash_args"], *images]


_DENIED = 4  # micropython_serial: the board refused the WebREPL password.


def _port_access_denied(error) -> bool:
    text = str(error).lower()
    return "permission denied" in text or "errno 13" in text or "access is denied" in text


def _run_upload(command, **options) -> None:
    """Run micropython_serial.py. Its failure reads as its own sentence: the lines it printed
    before (board facts, progress) are already in the console in their readable form."""
    try:
        run_tool(command, **options)
    except RuntimeError as error:
        returncode = getattr(error, "returncode", None)
        if returncode is None:
            raise
        reason = ""
        for line in reversed(str(error).splitlines()[1:]):
            for lead in ("MicroPython upload failed. ", "MicroPython upload paused. "):
                if line.startswith(lead):
                    reason = line[len(lead):]
                    break
            if reason:
                break
        failure = RuntimeError(reason or f"The MicroPython uploader stopped (exit code {returncode}).")
        failure.returncode = returncode
        raise failure from None


def _webrepl_upload(api, command, staging: Path, log, project, host: str) -> None:
    """Upload over Wi-Fi (WebREPL) with the board's password: saved, the sketch's, or asked for."""
    from main.core.ota_upload import _ask
    from main.core.webrepl import app_password, keep_password, saved_password, sketch_password
    from src.modules.micropython_tools import _environment

    # Each password MCU Flasher knows is tried once, quietly: only the last one's refusal is news.
    sources = (("the password saved on this computer", saved_password(host)),
               ("the password in the sketch", sketch_password(project)),
               ("MCU Flasher's WebREPL password", app_password()))
    candidates, seen = [], set()
    for label, value in sources:
        if value and value not in seen:
            seen.add(value)
            candidates.append((label, value))
    failed, label = False, ""
    while True:
        if candidates:
            label, password = candidates.pop(0)
        else:
            if label:
                log.write(f"  The board did not accept {label}. Enter its WebREPL password to continue.", "warning")
            password = _ask(api, "ota_password:requested", {
                "address": host, "hostname": "", "failed": failed, "webrepl": True})
            label = "that password"
        if not password:
            raise InterruptedError("The Wi-Fi upload needs the board's WebREPL password.")
        try:
            _run_upload(command, cwd=staging, environment=dict(_environment(), MCU_WEBREPL_PASSWORD=password),
                        report=log.report, timeout=240)
        except RuntimeError as error:
            if getattr(error, "returncode", None) != _DENIED:
                raise
            failed = True
            if candidates:
                log.write(f"  The board uses another WebREPL password than {label}; trying "
                          f"{candidates[0][0]}…", "dim")
            continue
        keep_password(host, password)
        return


def start(api, kind: str, *, erase: bool = False) -> None:
    if api.is_busy or api.active_operation or api._operation_worker_alive():
        return
    title = {"compile": "MicroPython Compile", "upload": "MicroPython Upload",
             "firmware": "Build MicroPython Firmware", "flash": "Flash MicroPython Firmware"}[kind]
    if api._block_if_pending_ai_edits(title):
        return
    project, selected_board, port = api.sketch_dir_path, api.current_board, api.current_port
    from main.core.ota import is_network_port
    wifi = is_network_port(port)  # A board's address: its WebREPL takes uploads over Wi-Fi.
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
        if wifi:
            api._settle_wifi_monitor()  # Serial Monitor's WebREPL session, if still connecting, closes first.
        verify_port(info)

    def flash(info, speed, *, then_upload=False):
        """Build the board's MicroPython firmware (an unchanged build is reused); unless only
        building, write it with esptool."""
        nonlocal monitor_paused
        board = firmware_board(info)
        if not board:
            raise RuntimeError("Select a MicroPython board in Controls.")
        chip = serial_chip(info)
        if kind != "firmware":
            # The connected chip picks the build: an ESP32-S3 with octal PSRAM needs its own.
            verify_port(info)
            api._stop_serial_monitor()
            monitor_paused = True
            board = firmware_for_chip(board, port, report=log.report, cancelled=cancelled)
        if then_upload and not firmware_ready(board):
            log.heading("BUILDING MICROPYTHON FIRMWARE", "ESP-IDF", stage="Firmware build", activity="Compiling")
        with idf_firmware(board, report=log.report, cancelled=cancelled) as (command, directory, env, build):
            if cancelled():
                raise InterruptedError("MicroPython operation cancelled.")
            log.report(f"Firmware saved to {build}.")
            if kind == "firmware":
                return
            # Its own heading: this writes MicroPython itself, not the sketch.
            log.heading("FLASHING MICROPYTHON FIRMWARE", "esptool", stage="Firmware flash",
                        activity="Flashing Firmware")
            upload_started = time.monotonic()
            bridge = api._monitor_restarts_upload(port, info)
            reset, images = _flash_recipe(build, chip, external_bridge=bridge)
            target = [command[0], "-I", "-B", "-u", "-m", "esptool",
                      "--chip", chip, "--port", port, "--baud", speed]
            begin_write(info)
            log.esptool(info, port, speed)
            try:
                if erase:
                    run_tool([*target, "--after", "no_reset", "erase_flash"],
                             cwd=directory, environment=env, report=log.report, timeout=120)
                    verify_port(info)
                run_tool([*target, *reset, *images], cwd=directory, environment=env,
                         report=log.report, timeout=240)
            finally:
                log.esptool_done()
            if bridge:
                api.set_baud_rate(MICROPYTHON_REPL_BAUD, allow_reset=False)
                api._require_board_restart(port, selected_board, info)
            if then_upload:
                log.write(f"  MicroPython {board} firmware written.", "success")
            else:
                log.uploaded(upload_started)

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
            if wifi and kind == "flash":
                raise RuntimeError("Firmware flashing uses the board's USB port. Select it in Controls.")
            if kind == "upload":
                speed, protocol = ("", "MicroPython WebREPL (Wi-Fi)") if wifi else (str(MICROPYTHON_REPL_BAUD),
                                                                                    "MicroPython REPL")
            elif kind == "flash":
                # MicroPython has no Upload speed menu: firmware always flashes at 460800.
                info = dict(info, require_upload_port=True, upload_protocol="esptool")
                speed, protocol = str(DEFAULT_UPLOAD_SPEED), "esptool"
            log.target(info, port=port if protocol else "", speed=speed, protocol=protocol)
            if kind == "compile" and not program_target(info):
                raise RuntimeError("Select a MicroPython board in Controls before compiling.")
            if not idf_ready():
                raise RuntimeError("Install ESP-IDF from MicroPython settings before using this sketch.")
            if kind in ("upload", "flash"):
                log.stage = "Upload"
                if not chip:
                    raise RuntimeError("Select a MicroPython board in Controls.")
                verify_port(info)
            log.stage = compile_stage
            compile_started = time.monotonic()
            if firmware:
                flash(info, speed)
                if kind == "firmware":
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
                    data = data_files(files, Path(staging))
                    log.compiled(len(files) - len(data), compile_started, data=data)
                    if kind == "upload":
                        files = _with_webrepl(files, Path(staging), log, project)
                        log.heading("UPLOADING", protocol, stage="Upload", activity="Uploading")
                        upload_started = time.monotonic()
                        begin_write(info)
                        script = Path(__file__).resolve().parents[2] / "src/modules/micropython_serial.py"
                        if wifi:
                            # Over Wi-Fi the board's WebREPL takes the files; firmware needs its USB port.
                            log.connecting(f"  Connecting to the board's WebREPL at {port}…", "  Connected to the board's WebREPL")
                            _webrepl_upload(api, [python, "-I", "-B", "-u", script, port, chip, *files],
                                            Path(staging), log, project, port)
                        else:
                            log.connecting("  Connecting to the MicroPython REPL…")
                            try:
                                _run_upload([python, "-I", "-B", "-u", script, port, chip, *files],
                                            cwd=Path(staging), report=log.report, timeout=240)
                            except RuntimeError as error:
                                if getattr(error, "returncode", None) not in (_NO_REPL, _WRONG_BUILD):
                                    raise
                                # The board runs other firmware (an Arduino sketch), or the generic ESP32-S3
                                # build for the other PSRAM mode: give it the chip's MicroPython, then upload.
                                log.write("  The board does not run MicroPython; writing MicroPython firmware first."
                                          if error.returncode == _NO_REPL else
                                          "  The board's MicroPython build does not match its PSRAM; writing the "
                                          "build its chip needs first.", "warning")
                                flash(info, str(DEFAULT_UPLOAD_SPEED), then_upload=True)
                                # The same upload carries on: one sketch upload, paused for the firmware.
                                log.heading("RESUMING UPLOAD", protocol, stage="Upload", activity="Uploading")
                                # Native USB drops while the new firmware starts, so the write check would call
                                # the port lost: the uploader waits for it instead.
                                api._stop_serial_monitor()
                                log.connecting("  Connecting to the new MicroPython REPL…")
                                _run_upload([python, "-I", "-B", "-u", script, "--after-flash", port, chip, *files],
                                            cwd=Path(staging), report=log.report, timeout=240)
                        log.uploaded(upload_started, files=len(files) - len(data))
                        log.data_written(data)
            if cancelled():
                raise InterruptedError("MicroPython operation cancelled.")
            success = True
            log.progress("Completed")
        except InterruptedError:
            log.write(f"  ■ {log.stage} stopped by user.", "warning")
            log.progress("Cancelled")
        except Exception as error:
            detail = log.failed(error)
            if not wifi and _port_access_denied(error):
                from src.modules.platform_runtime import serial_access_hint
                log.write("  " + serial_access_hint(port), "warning")
                if hasattr(api, "_offer_serial_access"):
                    api._offer_serial_access(port)
            log.progress("Failed")
            api.emit("notification", {"title": f"MicroPython {log.stage.lower()} failed", "message": detail, "type": "error"})
        finally:
            try:
                if monitor_paused and api.current_port == port and not api.serial_running:
                    if success and not wifi:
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


def _with_webrepl(files: list[Path], staging: Path, log, project: Path) -> list[Path]:
    """Upload MCU Flasher's boot.py with a sketch that has no boot.py and never starts WebREPL: once
    the board joins Wi-Fi, the port list finds its WebREPL and uploads go over Wi-Fi."""
    from main.core.webrepl import app_password, boot_script, sketch_password
    if any(path.name == "boot.py" or b"webrepl.start" in path.read_bytes() for path in files):
        return files
    # shortcut: the app's password is per computer; a sketch's webrepl_cfg.py PASS travels with it to others.
    password = sketch_password(project) or app_password()
    if not password:
        return files
    boot = staging / "boot.py"
    boot.write_text(boot_script(password), encoding="utf-8")
    log.write("  Adding MCU Flasher's boot.py: WebREPL takes uploads over Wi-Fi once the sketch joins a network.",
              "magenta")
    return [*files[:-1], boot, files[-1]]  # main.py stays last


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
    from main.core.secret_keys import MODULE, build_values, python_module
    skipped = []
    secrets = build_values(project, sources, skipped)
    if skipped:
        report(f"The sketch declares {', '.join(skipped)} itself, so its own value is used, not the Secret Key.")
    if secrets and any(path.stem == MODULE for path in sources):
        report(f"This sketch has its own {MODULE}.py, so Secret Keys were not added.")
    elif secrets:
        # Secret Keys travel to the board as a module of their own, never through the sketch folder.
        module = staging / f"{MODULE}.py"
        module.write_text(python_module(secrets), encoding="utf-8")
        staged.insert(0, module)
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
    # data/ goes to the board's own filesystem (LittleFS on ESP32) as /data, subfolders included, ahead of
    # boot.py and main.py, as an Arduino sketch's data/ goes to its LittleFS partition.
    folder = project / "data"
    web = sorted(path for path in folder.rglob("*") if path.is_file()
                 and not any(part.startswith(".") for part in path.relative_to(folder).parts)) if folder.is_dir() else []
    places = [path.relative_to(folder).as_posix() for path in web]
    if len({place.casefold() for place in places}) != len(places):
        raise ValueError("Use distinct file names in data/, including on case-insensitive filesystems.")
    data = []
    for source, place in zip(web, places):
        if cancelled():
            raise InterruptedError("MicroPython operation cancelled.")
        target = staging / "data" / place
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(read_entry(source))
        data.append(target)
    staged[:0] = data
    return python, staged


def data_files(files: list[Path], staging: Path) -> list[Path]:
    """The staged files that go to the board's /data, not the sketch's own modules."""
    return [path for path in files if Path(path).relative_to(staging).parts[:1] == ("data",)]
