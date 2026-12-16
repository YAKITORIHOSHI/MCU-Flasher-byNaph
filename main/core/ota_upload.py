"""Upload over Wi-Fi: compile, make sure the sketch keeps the board reachable, then send it (ArduinoOTA)."""
from __future__ import annotations

import threading
import time

from main.core import ota
from main.core.ota_network import DEFAULT_OTA_PORT, FILESYSTEM, OtaCancelled, OtaError, send

PROMPT_SECONDS = 300
MONITOR_RESTART_SECONDS = 2.0  # ArduinoOTA restarts the board about a second after its final OK.


def wifi_upload_problem(info: dict) -> str:
    """Why this target cannot take a Wi-Fi (ArduinoOTA) upload, or ''."""
    if (str(info.get("platform") or "").lower() not in {"espressif32", "espressif8266"}
            or str(info.get("framework") or "arduino").lower() != "arduino" or info.get("backend") == "arduino-cli"):
        return ("Wi-Fi (OTA) uploads work with ESP32 and ESP8266 Arduino sketches. "
                "Select the board's USB port for this target.")
    return ""


def _ask(api, event: str, payload: dict):
    """Show a question on the GUI thread and wait for the answer (None when stopped or unanswered)."""
    answer, done = [], threading.Event()
    api.emit(event, dict(payload, callback=lambda value: (answer.append(value), done.set())))
    deadline = time.monotonic() + PROMPT_SECONDS
    while not done.wait(0.25):
        if getattr(api, "_stop_requested", False) or time.monotonic() > deadline:
            return None
    return answer[0] if answer else None


def _vault_name(device: dict) -> str:
    return "ota:" + (ota.device_keys(device) or [device["device"]])[0]


def _saved_password(device: dict) -> str | None:
    try:
        from main.core.credential_store import CredentialStore
        record = CredentialStore().get(_vault_name(device)) or {}
        return record.get("password") or None
    except Exception:
        return None


def _keep_password(device: dict, profile: dict, worked: str | None) -> None:
    """Remember the password the board asks for after this upload: the new sketch's, else the one that worked."""
    if not worked and not profile.get("ota_password"):
        return  # No password before or after this upload: leave the credential store alone.
    try:
        from main.core.credential_store import CredentialStore
        store = CredentialStore()
        if not store.status[0]:
            return
        password = profile.get("ota_password_literal") or (worked if profile.get("ota_password") else None)
        if password:
            store.set(_vault_name(device), {"password": password})
        else:
            store.delete(_vault_name(device))
    except Exception:
        pass  # Without the vault the board's password is asked again next time.


def _password_source(api, device: dict, profile: dict):
    """Passwords to try, in order: the one saved for this board, this sketch's, then the user's."""
    state = {"queue": None, "last": None}

    def next_password(retry: bool):
        if state["queue"] is None:  # The credential store is opened only when the board asks.
            candidates = (_saved_password(device), profile.get("ota_password_literal"))
            state["queue"] = [value for value in dict.fromkeys(candidates) if value]
        if state["queue"]:
            state["last"] = state["queue"].pop(0)
        else:
            state["last"] = _ask(api, "ota_password:requested", {
                "address": device["device"], "hostname": device.get("hostname") or "", "failed": retry})
        return state["last"] or None

    next_password.last = lambda: state["last"]
    return next_password


def _console(api, text: str, tag: str = "info", **extra) -> None:
    api.emit("console:log", {"text": text, "tag": tag, "newline": True, **extra})


def _send_filesystem(api, address: str, port: int, bundle: dict, passwords) -> bool:
    """data/'s LittleFS image goes first, while the running sketch's OTA handler (and password) answers;
    the board restarts after it. A failed write is reported and the firmware still goes."""
    shown = [-1]

    def progress(sent, total):
        percent = sent * 100 // max(total, 1)
        if percent != shown[0]:
            shown[0] = percent
            api._append_upload_progress("LittleFS", 1, 1, percent, sent, total, key="littlefs-flash")

    started = time.monotonic()
    try:
        result = send(address, bundle["image"], port=port, password=passwords, progress=progress,
                      stopped=lambda: bool(api._stop_requested), command=FILESYSTEM,
                      log=lambda text: api._littlefs_log(f"  {text}", "dim"))
    except OtaCancelled:
        raise
    except (OtaError, OSError) as exc:
        api._littlefs_log(f"  LittleFS not written: {exc}", "error")
        api.emit("notification", {"title": "LittleFS not written", "type": "warning",
                                  "message": f"data/ did not reach {address} over Wi-Fi; the firmware is sent next. {exc}"})
        return False
    api._web_bundle_written(bundle, time.monotonic() - started, verified=result.startswith("The board checked"))
    _console(api, "  Waiting for the board to restart, then sending the firmware…", "dim")
    deadline = time.monotonic() + MONITOR_RESTART_SECONDS
    while time.monotonic() < deadline and not api._stop_requested:
        time.sleep(0.1)
    return True


def run(api, can_skip: bool = False) -> None:
    """Compile (unless the saved build is current), check the sketch, then send it over Wi-Fi."""
    address = str(getattr(api, "_active_port_label", "") or "")
    board_name = str(getattr(api, "current_board", "") or "")
    success = written = monitor_paused = reopen = False
    try:
        if not can_skip and not api._compile_worker(is_upload=True):
            return
        if api._stop_requested:
            return
        if api.current_board != board_name or api.current_port != address:
            raise OtaError("The selected board or Wi-Fi port changed during compilation. Upload again.")
        needs_build, reason = api._needs_recompile(board_name)
        if needs_build:
            raise OtaError(f"Saved build is unavailable for upload: {reason}. Compile again.")
        firmware = api._board_build_dir(board_name) / "firmware.bin"
        if not firmware.is_file():
            raise OtaError("This build has no firmware.bin to send over Wi-Fi. Compile again.")
        device = dict(api._network_ports.get(address) or {"device": address})
        profile = ota.network_profile(api.sketch_dir_path)
        notes = ota.upload_warnings(ota.last_upload(device, api.sketch_dir_path), profile, address)
        if notes:
            _console(api, "  Waiting for you to check the sketch before the Wi-Fi upload…", "warning")
            for note in notes:
                _console(api, f"  • {note}", "warning")
            message = (f"Check your sketch before sending it to {address} over Wi-Fi:\n\n"
                       + "\n\n".join(f"• {note}" for note in notes) + "\n\nUpload anyway?")
            if not _ask(api, "compat_confirm:requested", {"title": "Check your sketch — Wi-Fi upload", "message": message}):
                _console(api, "  Wi-Fi upload cancelled. The board keeps the sketch it is running.")
                return
        api.active_operation = "upload"
        api._current_op_phase = "uploading"
        api.emit("operation:phase", {"phase": "upload", "is_busy": True, "can_stop": True, "op": "upload"})
        api.emit("window:closable", {"closable": False})
        reopen = api.serial_running or api.monitor_follows_port  # Lite's monitor opens on Connect only.
        api._stop_serial_monitor()  # The sketch answers BUSY during OTA: its command link stays closed.
        monitor_paused = True
        api._settle_wifi_monitor()  # A monitor link still connecting closes before the invitation.
        port = int(device.get("ota_port") or DEFAULT_OTA_PORT)
        platform = str(api._resolve_board_info(board_name).get("platform") or "").lower()
        data = api._web_bundle_dir(platform)
        api._print_info_box("Wi-Fi Upload", [
            ("Board", board_name), ("Address", f"{address}:{port}"),
            ("Network name", device.get("hostname") or "—"),
            ("Password", "required" if device.get("auth") else "not required"),
            ("Firmware", f"{firmware.stat().st_size:,} bytes"),
            *([("LittleFS", "data/, sent before the firmware")] if data else [])])
        shown = [-1]

        def progress(sent, total):
            percent = sent * 100 // max(total, 1)
            if percent != shown[0]:
                shown[0] = percent
                api._append_upload_progress("Firmware", 1, 1, percent, sent, total)  # USB uploads' bar.

        started = time.monotonic()
        passwords = _password_source(api, device, profile)
        bundle = api._littlefs_ota_image(platform, board_name) if data else None
        filesystem = bool(bundle) and _send_filesystem(api, address, port, bundle, passwords)
        if api._stop_requested:
            raise OtaCancelled("Upload stopped. The board keeps the firmware it was running.")
        # After data/ the board restarts: ask again every 3 s, and with the password that just worked.
        password = ((lambda retry: passwords(retry) if retry or not passwords.last() else passwords.last())
                    if filesystem else passwords)
        result = send(address, firmware, port=port, password=password, progress=progress,
                      stopped=lambda: bool(api._stop_requested), log=lambda text: _console(api, f"  {text}", "dim"),
                      **({"tries": 30, "invite_timeout": 3.0} if filesystem else {}))
        written = success = True
        _console(api, f"  {result}", "success")
        _console(api, f"  Wi-Fi upload finished in {time.monotonic() - started:.1f}s", "success")
        api.emit("notification", {"title": "Upload completed", "type": "success",
                                  "message": f"Sent over Wi-Fi to {board_name} at {address}"
                                             + (", with data/ on LittleFS." if filesystem else ".")})
        api.emit("console:progress", {"action": "Completed", "percent": 100})
        ota.remember_upload(api.sketch_dir_path, profile, device, board_name)
        _keep_password(device, profile, passwords.last())
        from main.core.config import remember_port_board
        remember_port_board(address, board_name)
        api.request_port_scan()
    except OtaCancelled as exc:
        _console(api, f"  ■ {exc}", "warning")
        api.emit("notification", {"title": "Upload cancelled", "message": str(exc), "type": "warning"})
        api.emit("console:progress", {"action": "Cancelled"})
    except (OtaError, OSError) as exc:
        _console(api, f"Upload failed: {exc}", "error")
        api.emit("notification", {"title": "Upload failed", "message": str(exc), "type": "error"})
    finally:
        api.is_busy = False
        api.active_operation = None
        api._current_op_phase = None
        api.emit("operation:phase", {"phase": "idle", "is_busy": False, "op": "upload",
                                     "success": success, "firmware_written": written})
        api.emit("window:closable", {"closable": True})
        if monitor_paused and api.current_port == address and (written or reopen):
            # Off this worker, so the next action never waits for the board to come back.
            restart = threading.Timer(MONITOR_RESTART_SECONDS if written else 0.0, api._start_serial_monitor)
            restart.daemon = True
            restart.start()
