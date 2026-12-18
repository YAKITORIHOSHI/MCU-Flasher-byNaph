"""Recognize OTA sketches (saved or Ghost) and the Wi-Fi settings a network upload depends on.

A board reached over Wi-Fi keeps that link only while the sketch it runs joins the same
network and starts ArduinoOTA again. Before a Wi-Fi upload the new sketch is compared with
the one last uploaded to that board (or from this project), so a changed network name or
password, or a sketch without OTA, is caught while the board can still be reached.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from ipaddress import ip_address
from pathlib import Path

from main.core.file_utils import get_project_root_source_files

C_SOURCES = frozenset({".ino", ".cpp", ".c", ".h", ".hpp", ".s"})
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_RECORDS = 64
OTA_TAG = "OTA"

_STRING = r'"((?:\\.|[^"\\\n])*)"'
# Comments and raw strings (web pages: R"rawliteral(…)rawliteral") become spaces; string literals
# stay, so "http://…" is never read as a comment and a page's JS or CSS hides no code.
_COMMENT = re.compile(r'\b(?:u8|[uUL])?R"([^()\\\s"]{0,16})\(.*?\)\1"|("(?:\\.|[^"\\\n])*")'
                      r'|//[^\n]*|/\*.*?(?:\*/|\Z)', re.DOTALL)
_ARDUINO_OTA = re.compile(r"\bArduinoOTA\s*\.\s*begin\s*\(")
_WEB_OTA = re.compile(
    r"\b(?:Async)?ElegantOTA\s*\.\s*begin\s*\(|\b(?:ESP8266)?HTTPUpdateServer\b"
    r"|\b(?:httpUpdate|ESPhttpUpdate)\s*\.\s*update\s*\(|\besp_https?_ota\s*\(")
_DEFINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+(\w+)[ \t]+(?:F\(\s*)?" + _STRING, re.MULTILINE)
_ASSIGN = re.compile(r"\b(\w+)\s*(?:\[[^\]\n]*\]\s*)?(?:PROGMEM\s*)?=\s*(?:F\(\s*)?" + _STRING)
_CALL = re.compile(
    r"\bWiFi\s*\.\s*(begin|softAP)\s*\(|\b\w+\s*\.\s*(addAP)\s*\("
    r"|\bArduinoOTA\s*\.\s*(setPassword|setPasswordHash|setHostname)\s*\(")
_TOKEN = re.compile(r'"(?:\\.|[^"\\\n])*"|[(),;{}]|[^"(),;{}]+')
_LITERAL = re.compile(r"(?:F\(\s*)?" + _STRING + r"\s*\)?")
_NAME = re.compile(r"(\w+)(?:\s*\.\s*c_str\s*\(\s*\))?")


CHIP_NAMES = {"esp32": "ESP32", "esp32s2": "ESP32-S2", "esp32s3": "ESP32-S3", "esp32c2": "ESP32-C2",
              "esp32c3": "ESP32-C3", "esp32c5": "ESP32-C5", "esp32c6": "ESP32-C6", "esp32c61": "ESP32-C61",
              "esp32h2": "ESP32-H2", "esp32p4": "ESP32-P4", "esp8266": "ESP8266"}


def is_network_port(port: str | None) -> bool:
    """A Wi-Fi (OTA) port is an IP address; serial ports are COM names or /dev nodes."""
    try:
        ip_address(str(port or "").strip())
        return True
    except ValueError:
        return False


def port_entry(board: dict, seen: float) -> dict:
    """A port-list row for an OTA board: its IP, and the board chosen for it or the chip it announces."""
    from main.core.config import get_remembered_board_for_port
    announced = str(board.get("board") or "")
    webrepl = bool(board.get("webrepl"))  # A MicroPython board serving WebREPL, not ArduinoOTA.
    name = (get_remembered_board_for_port(board["device"])
            or CHIP_NAMES.get(re.sub(r"[-_\s]", "", announced.lower()), announced)
            or ("MicroPython board" if webrepl else "OTA board"))
    details = {key: board.get(key) for key in ("hostname", "instance", "ota_port", "auth", "board", "webrepl")}
    return {"device": board["device"], "description": f"{name} (Wi-Fi {'WebREPL' if webrepl else 'OTA'})",
            "hwid": f"{'WebREPL' if webrepl else 'mDNS'} {board.get('hostname') or board['device']}",
            "network": True, **details, "seen": seen}


def ordered_network_ports(registry: dict) -> list[dict]:
    def order(address):
        value = ip_address(address)
        return value.version, value.packed
    return [{key: value for key, value in registry[address].items() if key not in ("seen", "missed")}
            for address in sorted(registry, key=order)]


def _sketch_code(folder) -> str:
    texts = []
    for path in get_project_root_source_files(folder, C_SOURCES):
        try:
            with Path(path).open("rb") as stream:
                data = stream.read(MAX_SOURCE_BYTES + 1)
        except OSError:
            continue
        if len(data) <= MAX_SOURCE_BYTES:
            text = data.decode("utf-8-sig", errors="replace")
            texts.append(_COMMENT.sub(lambda match: match[2] or " ", text))
    return "\n".join(texts)


def _unescape(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def _arguments(code: str, start: int) -> list[str]:
    """Top-level arguments of the call whose opening parenthesis ends at ``start``."""
    depth, arguments, part = 0, [], ""
    for token in _TOKEN.finditer(code, start):
        text = token[0]
        if text in ";{}":
            return []
        if text == "(":
            depth += 1
        elif text == ")":
            if depth == 0:
                return [item.strip() for item in arguments + [part]] if arguments or part.strip() else []
            depth -= 1
        elif text == "," and depth == 0:
            arguments.append(part)
            part = ""
            continue
        part += text
    return []


def _resolve(argument: str, names: dict[str, str]) -> str | None:
    if literal := _LITERAL.fullmatch(argument):
        return _unescape(literal[1])
    name = _NAME.fullmatch(argument)
    return names.get(name[1]) if name else None


def _digest(value: str) -> str:
    """Enough to notice a changed password; the password itself is never stored."""
    return hashlib.sha256(("mcu-flasher-ota:" + value).encode("utf-8")).hexdigest()[:16]


def network_profile(folder) -> dict:
    """What a Wi-Fi upload needs to know about the sketch in ``folder`` (saved or Ghost)."""
    try:
        code = _sketch_code(folder) if folder else ""
    except OSError:
        code = ""
    names = {match[1]: _unescape(match[2]) for match in _DEFINE.finditer(code)}
    names.update((match[1], _unescape(match[2])) for match in _ASSIGN.finditer(code))
    profile = {"ota": bool(_ARDUINO_OTA.search(code)), "web_ota": bool(_WEB_OTA.search(code)),
               "wifi": {}, "access_point": {}, "wifi_unknown": False,
               "ota_password": None, "ota_password_literal": None, "hostname": None}
    for call in _CALL.finditer(code):
        method = call[1] or call[2] or call[3]
        values = [_resolve(item, names) for item in _arguments(code, call.end())]
        first = values[0] if values else None
        if method in ("begin", "addAP", "softAP"):
            if method == "begin" and not values:
                continue  # WiFi.begin() rejoins the network the board saved earlier.
            if first is None:
                profile["wifi_unknown"] = True
                continue
            password = values[1] if len(values) > 1 else ""
            target = profile["access_point" if method == "softAP" else "wifi"]
            target[first] = _digest(password) if password is not None else None
        elif method == "setHostname":
            profile["hostname"] = first
        elif first is not None:
            hashed = method == "setPasswordHash"
            profile["ota_password"] = _digest("hash:" + first.lower() if hashed else first)
            profile["ota_password_literal"] = None if hashed else first
        else:
            profile["ota_password"] = "unknown"
    return profile


def ota_tags(folder) -> list[str]:
    """The project selector's extra tag: "OTA" for a sketch that updates over Wi-Fi."""
    profile = network_profile(folder)
    return [OTA_TAG] if profile["ota"] or profile["web_ota"] else []


def is_ota_sketch(folder) -> bool:
    return bool(ota_tags(folder))


def upload_warnings(before: dict | None, after: dict, address: str) -> list[str]:
    """Reasons to check the sketch before sending it to the board at ``address`` over Wi-Fi."""
    notes = []
    if not after.get("ota"):
        note = (f"This sketch does not start ArduinoOTA (no ArduinoOTA.begin()). After this upload the "
                f"board at {address} cannot take another Wi-Fi upload; you will need its USB cable.")
        if after.get("web_ota"):
            note += " Its web page update (/update) can still replace the firmware from a browser."
        notes.append(note)
    if not before:
        return notes
    for kind, label in (("wifi", "Wi-Fi network"), ("access_point", "access point")):
        old, new = dict(before.get(kind) or {}), dict(after.get(kind) or {})
        if old and new and not set(old) & set(new):
            notes.append(f"The {label} changed from {', '.join(sorted(old))} to {', '.join(sorted(new))}. "
                         "If the board cannot join it, it drops off this network.")
        elif old and not new and kind == "wifi" and not after.get("wifi_unknown"):
            notes.append(f"No Wi-Fi network name was found in this sketch; the board last joined "
                         f"{', '.join(sorted(old))}. Check that the sketch still connects to Wi-Fi.")
        for name in sorted(set(old) & set(new)):
            if old[name] != new[name]:
                notes.append(f"The password for {label} {name} changed. If it is wrong, the board cannot "
                             "rejoin Wi-Fi after it restarts.")
    if after.get("ota") and before.get("ota_password") != after.get("ota_password"):
        notes.append("The OTA password changed. The next Wi-Fi upload will need the new password."
                     if after.get("ota_password") else "This sketch removes the OTA password.")
    if after.get("ota") and before.get("hostname") and after.get("hostname") != before.get("hostname"):
        notes.append(f"The board's network name changes from {before['hostname']} to "
                     f"{after.get('hostname') or 'the default name'}.")
    return notes


def _stored(profile: dict) -> dict:
    return {key: value for key, value in profile.items() if key != "ota_password_literal"}


def device_keys(device: dict) -> list[str]:
    """Names one board answers to: its mDNS host, then its address."""
    keys = [str(device.get(name) or "").lower() for name in ("hostname", "device")]
    return [key for key in dict.fromkeys(keys) if key]


def _project_record(project) -> Path:
    from main.core.file_utils import get_project_build_cache_root
    return get_project_build_cache_root(project, create=False) / "ota_upload.json"


def last_upload(device: dict, project) -> dict | None:
    """The sketch last sent to this board over Wi-Fi, else the one last uploaded from this project."""
    from main.core.config import _load_raw_config
    records = _load_raw_config().get("shared", {}).get("ota_devices", {})
    for key in device_keys(device):
        record = records.get(key)
        if isinstance(record, dict) and isinstance(record.get("profile"), dict):
            return record["profile"]
    try:
        record = json.loads(_project_record(project).read_text(encoding="utf-8")) if project else None
    except (OSError, ValueError):
        return None
    return record.get("profile") if isinstance(record, dict) and isinstance(record.get("profile"), dict) else None


def remember_upload(project, profile: dict | None = None, device: dict | None = None, board: str = "") -> None:
    """Record what was uploaded so the next Wi-Fi upload can compare against it.

    The project's record lives in its own MCU Flasher folder; a board's record (Wi-Fi uploads
    only) is shared by every project, because the board keeps running the last sketch it got.
    """
    try:
        profile = network_profile(project) if profile is None else profile
        entry = {"profile": _stored(profile), "board": board, "project": str(project or ""), "at": time.time()}
        if project:
            from main.core.file_utils import get_project_build_cache_root
            (get_project_build_cache_root(project) / "ota_upload.json").write_text(json.dumps(entry, indent=2), encoding="utf-8")
        if device:
            from main.core.config import _load_raw_config, _save_raw_config
            data = _load_raw_config()
            shared = data.setdefault("shared", {})
            records = dict(shared.get("ota_devices") or {})
            records.update((key, entry) for key in device_keys(device))
            newest = sorted(records.items(), key=lambda item: item[1].get("at", 0) if isinstance(item[1], dict) else 0)
            shared["ota_devices"] = dict(newest[-MAX_RECORDS:])
            _save_raw_config(data)
    except Exception:
        pass  # A missing record only means the next upload cannot compare Wi-Fi settings.
