"""Flavour: a board's Arduino IDE Tools options, kept with each sketch.

The menus are the board's own. They come from the boards.txt of the Arduino core
that builds the board (PlatformIO's framework package, else the Arduino core the
catalog row came from), the same file Arduino IDE reads for its Tools menu. They
are listed as Arduino IDE lists them, sorted by menu name.

Every sketch starts at the board's defaults. A default changes nothing in the
build: the board builds exactly as its PlatformIO definition describes it. Only
an option the user picks becomes a setting, and only the difference between
that option and the default reaches platformio.ini. Restore to default removes
the sketch's settings for the board.

The choices live in the sketch's own build cache (``flavour.json``), one entry
per build target, so the main window and Lite read and write the same file.
An option whose effect PlatformIO cannot reproduce is listed but not offered.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Mapping

STORE_NAME = "flavour.json"
_SCHEMA = 1
_MAX_STORE = 256 * 1024
_MAX_BOARDS_TXT = 16 * 1024 * 1024
UPLOAD_SPEED_MENU = "UploadSpeed"
_BARE = "<defined>"  # -DNAME with no value

_PARSE_LOCK = threading.Lock()
_PARSED: dict[str, tuple[tuple, dict]] = {}
_STORE_LOCK = threading.RLock()

# boards.txt keys with nothing to reproduce in a build or an upload.
_IGNORED = re.compile(
    r"^(?:bootloader\.|program\.|debug\.(?!tool$)|recipe\.|tools\.|upload\.tool|upload\.protocol$"
    r"|build\.openocdscript|build\.copy_jtag_files|upload_port\.|pluggable_|"
    r"build\.extra_libs$|vid\.|pid\.|upload\.extra_flags$|upload\.flags$|build\.img_freq$"
    r"|build\.spiffs_|build\.rfcal_addr$|build\.flash_size_bytes$|build\.eeprom_start$"
    r"|build\.lwip_include$|build\.lwip_flags$|build\.stdcpp_lib$)"
    r"|(?:^|\.)(?:windows|linux|macosx)$")
# Keys PlatformIO takes as board settings.
_DIRECT = {
    "build.f_cpu": "board_build.f_cpu",
    "build.flash_mode": "board_build.flash_mode",
    "build.boot": "board_build.boot",
    "build.flash_size": "board_upload.flash_size",
    "upload.maximum_size": "board_upload.maximum_size",
    "upload.maximum_data_size": "board_upload.maximum_ram_size",
    "build.psram_type": "board_build.psram_type",
    "build.memory_type": "board_build.arduino.memory_type",
    "build.mcu": "board_build.mcu",
    "build.variant": "board_build.variant",
    "build.chip_variant": "board_build.chip_variant",
    "upload.use_1200bps_touch": "board_upload.use_1200bps_touch",
    "upload.wait_for_upload_port": "board_upload.wait_for_upload_port",
    "build.flash_ld": "board_build.ldscript",
    "debug.tool": "debug_tool",
}
_FREQUENCIES = {"build.flash_freq": "board_build.f_flash", "build.boot_freq": "board_build.f_boot"}
# Single values that the Arduino core turns into one macro.
_MACRO_KEYS = {
    "build.cdc_on_boot": "ARDUINO_USB_CDC_ON_BOOT",
    "build.msc_on_boot": "ARDUINO_USB_MSC_ON_BOOT",
    "build.dfu_on_boot": "ARDUINO_USB_DFU_ON_BOOT",
    "build.usb_mode": "ARDUINO_USB_MODE",
    "build.code_debug": "CORE_DEBUG_LEVEL",
}
# Keys whose value is a list of compiler flags.
_FLAG_KEYS = re.compile(
    r"^build\.(?:defines|extra_flags(?:\..+)?|loop_core|event_core|debug_port|debug_level|vtable_flags"
    r"|mmuflags|sslflags|zigbee_mode|exception_flags|stacksmash_flags|ssl_flags|float|lwip_lib|led"
    r"|non32xferflags|zigbee_libs)$")
# Macros the framework defines after the board's flags, so a board flag cannot change them:
# the sketch's value reaches every file through a forced header instead.
_FIXED_MACROS = {"espressif32": {"CORE_DEBUG_LEVEL", "ARDUINO_RUNNING_CORE", "ARDUINO_EVENT_RUNNING_CORE"}}
# ESP8266's PlatformIO builder spells some Arduino IDE choices as its own switches.
_LWIP = {"-llwip2-536-feat": "", "-llwip2-1460-feat": "LWIP2_HIGHER_BANDWIDTH",
         "-llwip2-536": "LWIP2_LOW_MEMORY_LOW_FLASH", "-llwip2-1460": "LWIP2_HIGHER_BANDWIDTH_LOW_FLASH",
         "-llwip6-536-feat": "LWIP2_IPV6_LOW_MEMORY", "-llwip6-1460-feat": "LWIP2_IPV6_HIGHER_BANDWIDTH"}
# Board macros Arduino IDE derives from the menus; the board's own identity define is never one.
_FRAMEWORK_DEFAULTS = {
    "espressif32": {"CORE_DEBUG_LEVEL": "0", "ARDUINO_RUNNING_CORE": "1", "ARDUINO_EVENT_RUNNING_CORE": "1",
                    "ARDUINO_USB_CDC_ON_BOOT": "0", "ARDUINO_USB_MSC_ON_BOOT": "0",
                    "ARDUINO_USB_DFU_ON_BOOT": "0"},
}
_USB_MODE_ONE = {"esp32c3", "esp32c5", "esp32c6", "esp32c61", "esp32h2"}


class FlavourError(ValueError):
    """A Flavour choice that cannot be read or kept."""


# ── boards.txt ────────────────────────────────────────────────────────────────

def parse_boards_txt(path: Path) -> dict:
    """Menus, options and base properties of every board in one boards.txt (cached)."""
    path = Path(path)
    stat = path.stat()
    identity = (stat.st_mtime_ns, stat.st_size)
    key = str(path)
    with _PARSE_LOCK:
        cached = _PARSED.get(key)
        if cached and cached[0] == identity:
            return cached[1]
    if stat.st_size > _MAX_BOARDS_TXT:
        raise FlavourError(f"{path.name} is too large to read")
    titles: dict[str, str] = {}
    boards: dict[str, dict] = {}
    with path.open("rb") as stream:
        text = stream.read(_MAX_BOARDS_TXT + 1).decode("utf-8", errors="replace")
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] == "#" or "=" not in line:
            continue
        left, value = line.split("=", 1)
        parts = left.strip().split(".")
        value = value.strip()
        if len(parts) == 2 and parts[0] == "menu":
            titles[parts[1]] = value
            continue
        if len(parts) < 2 or not parts[0]:
            continue
        board = boards.setdefault(parts[0], {"props": {}, "menus": {}})
        if parts[1] == "menu" and len(parts) >= 4:
            option = board["menus"].setdefault(parts[2], {}).setdefault(parts[3], {"label": "", "props": {}})
            if len(parts) == 4:
                option["label"] = value
            else:
                option["props"][".".join(parts[4:])] = value
        else:
            board["props"][".".join(parts[1:])] = value
    data = {"titles": titles, "boards": boards}
    with _PARSE_LOCK:
        _PARSED[key] = (identity, data)
        while len(_PARSED) > 24:
            _PARSED.pop(next(iter(_PARSED)))
    return data


def _expand(props: Mapping[str, str]) -> dict[str, str]:
    """Resolve {key} references the way Arduino IDE does, leaving unknown ones."""
    resolved = dict(props)
    pattern = re.compile(r"\{([A-Za-z0-9_.\-]+)\}")
    for _ in range(8):
        changed = False
        for key, value in resolved.items():
            if "{" not in value:
                continue
            new = pattern.sub(lambda m: resolved.get(m.group(1), m.group(0))
                              if m.group(1) != key else m.group(0), value)
            if new != value:
                resolved[key] = new
                changed = True
        if not changed:
            break
    return resolved


# ── which boards.txt describes this target ───────────────────────────────────

def _read_json(path: Path) -> dict:
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        value = json.loads(raw.decode("utf-8-sig")) if len(raw) <= 1024 * 1024 else {}
    except (OSError, ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _flag_list(value) -> list[str]:
    if isinstance(value, str):
        return value.split()
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return []


def _board_define(flags) -> str:
    """The -DARDUINO_<BOARD> a PlatformIO manifest names its board with."""
    for flag in _flag_list(flags):
        match = re.fullmatch(r"-DARDUINO_([A-Za-z0-9_]+)", flag)
        if match and not match.group(1).startswith(("USB_", "RUNNING_CORE", "EVENT_RUNNING_CORE", "ARCH_")):
            return match.group(1)
    return ""


def _framework_packages(core: Path, platform: str, build_core: str) -> list[Path]:
    """The platform's Arduino framework packages, its own core's first."""
    declared = _read_json(core / "platforms" / platform / "platform.json").get("packages") or {}
    names = [name for name in declared if str(name).startswith("framework-arduino")]
    if not names:
        return []
    default = str(((_read_json(core / "platforms" / platform / "platform.json").get("frameworks") or {})
                   .get("arduino") or {}).get("package") or "")
    wanted = str(build_core or "").lower()

    def rank(name):
        if wanted and wanted not in ("arduino", "esp32", "esp8266") and name.lower().endswith("-" + wanted):
            return 0
        return 1 if name == default else 2
    return [core / "packages" / name for name in sorted(names, key=rank)
            if (core / "packages" / name / "boards.txt").is_file()]


def locate_board(info: Mapping, core_dir) -> tuple[Path, str] | None:
    """The boards.txt and board id behind one build target, or None."""
    if not isinstance(info, Mapping):
        return None
    source = str(info.get("arduino_source_file") or "")
    arduino_id = str(info.get("arduino_board_id") or "").partition(":")[0]  # ATtinyX5:cpu=attiny85 is in ATtinyX5
    if info.get("backend") != "arduino-cli" and core_dir and info.get("platform"):
        manifest = _read_json(Path(str(info.get("pio_manifest") or ""))) if info.get("pio_manifest") else {}
        build = manifest.get("build") if isinstance(manifest.get("build"), dict) else {}
        define = _board_define(build.get("extra_flags"))
        if define:
            best = None
            for package in _framework_packages(Path(core_dir), str(info["platform"]), str(build.get("core") or "")):
                try:
                    boards = parse_boards_txt(package / "boards.txt")["boards"]
                except (OSError, FlavourError):
                    continue
                for board_id, board in boards.items():
                    props = board["props"]
                    if props.get("build.board") != define or str(props.get("hide", "")).lower() == "true":
                        continue
                    score = ((4 if board_id == arduino_id else 0)
                             + (2 if props.get("build.variant") == build.get("variant") else 0)
                             + (1 if props.get("build.mcu", "").lower() == str(build.get("mcu", "")).lower() else 0))
                    if best is None or score > best[0]:
                        best = (score, package / "boards.txt", board_id)
                if best is not None:
                    break  # The platform's own core describes it; later packages are other cores.
            if best is not None:
                return best[1], best[2]
    if source and arduino_id and Path(source).is_file():
        return Path(source), arduino_id
    return None


# ── the target's own build, for knowing which option is its default ─────────

def _hertz(value) -> int | None:
    text = str(value or "").strip().lower().rstrip("l")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(m|mhz|k|khz|hz)?", text)
    if not match:
        return None
    number = float(match.group(1))
    unit = match.group(2) or ""
    if unit.startswith("m"):
        number *= 1_000_000
    elif unit.startswith("k"):
        number *= 1_000
    return int(number)


def _macros(flags) -> dict[str, str]:
    macros = {}
    for flag in _flag_list(flags):
        if flag.startswith("-D") and len(flag) > 2:
            name, sign, value = flag[2:].partition("=")
            macros[name] = value if sign else _BARE
    return macros


def _native(info: Mapping, platform: str) -> dict:
    """The comparable settings the PlatformIO definition builds with."""
    manifest = _read_json(Path(str(info.get("pio_manifest") or ""))) if info.get("pio_manifest") else {}
    build = manifest.get("build") if isinstance(manifest.get("build"), dict) else {}
    upload = manifest.get("upload") if isinstance(manifest.get("upload"), dict) else {}
    arduino = build.get("arduino") if isinstance(build.get("arduino"), dict) else {}
    native: dict = {}
    if build.get("f_cpu"):
        native["f_cpu"] = _hertz(build["f_cpu"])
    if build.get("f_flash"):
        native["flash_freq"] = _hertz(build["f_flash"])
    mode = build.get("boot") or build.get("flash_mode")
    if mode:
        native["boot_mode"] = str(mode).lower()
    if upload.get("flash_size"):
        native["flash_size"] = str(upload["flash_size"]).upper()
    if platform == "espressif32":
        partitions = arduino.get("partitions") or build.get("partitions") or "default.csv"
        native["partitions"] = Path(str(partitions)).stem
    elif upload.get("speed"):
        native["upload_speed"] = int(upload["speed"])
    if build.get("mcu"):
        native["mcu"] = str(build["mcu"]).lower()
    macros = dict(_FRAMEWORK_DEFAULTS.get(platform, {}))
    if platform == "espressif32":
        macros["ARDUINO_USB_MODE"] = "1" if str(build.get("mcu", "")).lower() in _USB_MODE_ONE else "0"
    macros.update(_macros(build.get("extra_flags")))
    native["macros"] = macros
    return native


def _option_macros(props: Mapping[str, str]) -> dict[str, str]:
    macros: dict[str, str] = {}
    for key, value in props.items():
        if key in _MACRO_KEYS:
            if value != "":
                macros[_MACRO_KEYS[key]] = value
        elif _FLAG_KEYS.match(key):
            macros.update(_macros(value))
    return macros


def _comparable(props: Mapping[str, str]) -> dict:
    values: dict = {}
    if props.get("build.f_cpu"):
        values["f_cpu"] = _hertz(props["build.f_cpu"])
    if props.get("build.flash_freq"):
        values["flash_freq"] = _hertz(props["build.flash_freq"])
    mode = props.get("build.boot") or props.get("build.flash_mode")
    if mode:
        values["boot_mode"] = mode.lower()
    if props.get("build.flash_size"):
        values["flash_size"] = props["build.flash_size"].upper()
    if props.get("build.partitions"):
        values["partitions"] = props["build.partitions"]
    if props.get("upload.speed", "").isdigit():
        values["upload_speed"] = int(props["upload.speed"])
    if props.get("build.mcu"):
        values["mcu"] = props["build.mcu"].lower()
    return values


# ── what PlatformIO can reproduce ────────────────────────────────────────────

def _esp8266_mmu(flags: str) -> str | None:
    macros = _macros(flags)
    iram, icache = macros.get("MMU_IRAM_SIZE", "").lower(), macros.get("MMU_ICACHE_SIZE", "").lower()
    heap = macros.get("MMU_EXTERNAL_HEAP")
    if heap == "128":
        return "MMU_EXTERNAL_128K"
    if heap == "256":
        return "MMU_EXTERNAL_1024K"
    if (iram, icache) == ("0xc000", "0x4000"):
        return "MMU_CACHE16_IRAM48_SECHEAP_SHARED" if "MMU_IRAM_HEAP" in macros else "MMU_CACHE16_IRAM48"
    if (iram, icache) == ("0x8000", "0x4000") and "MMU_SEC_HEAP" in macros:
        return "MMU_CACHE16_IRAM32_SECHEAP_NOTSHARED"
    if (iram, icache) in (("0x8000", "0x8000"), ("", "")):
        return ""
    return None


def _dialect(props: Mapping[str, str], platform: str) -> dict[str, str]:
    """Arduino IDE properties as the target's PlatformIO builder spells them."""
    props = dict(props)
    if platform != "espressif8266":
        return props
    prefix = "-DPIO_FRAMEWORK_ARDUINO_"
    if "build.mmuflags" in props:
        mmu = _esp8266_mmu(props["build.mmuflags"])
        props["build.mmuflags"] = (prefix + mmu) if mmu else ("" if mmu == "" else "\0unsupported")
    if "build.lwip_lib" in props:
        lwip = _LWIP.get(props["build.lwip_lib"].strip())
        props["build.lwip_lib"] = "\0unsupported" if lwip is None else (prefix + lwip if lwip else "")
    if "build.exception_flags" in props:
        props["build.exception_flags"] = (prefix + "ENABLE_EXCEPTIONS"
                                          if "-fexceptions" in props["build.exception_flags"] else "")
    if props.get("build.flash_size", "").upper().endswith("M"):
        props["build.flash_size"] = props["build.flash_size"].upper() + "B"
    return props


def _supported_key(key: str, platform: str) -> bool:
    if _IGNORED.search(key):
        return True
    if key in _DIRECT or key in _FREQUENCIES or key in _MACRO_KEYS or _FLAG_KEYS.match(key):
        return True
    if key in ("build.partitions", "upload.speed", "upload.erase_cmd"):
        return True
    return False


def _option_supported(props: Mapping[str, str], platform: str) -> bool:
    partitions = props.get("build.partitions")
    if partitions is not None and partitions.strip() in ("", "custom"):
        return False  # Arduino IDE then reads the sketch's own partitions.csv; not mapped yet.
    if "build.custom_partitions" in props:
        return False
    erase = props.get("upload.erase_cmd", "").strip()
    if erase and erase not in ("-e", "erase_flash"):
        return False  # Erasing only part of the flash has no PlatformIO equivalent.
    if any(value == "\0unsupported" for value in _dialect(props, platform).values()):
        return False
    return all(_supported_key(key, platform) for key in props)


# ── the menus one target shows ───────────────────────────────────────────────

def _is_esp_serial(info: Mapping) -> bool:
    from main.core.target_profile import requires_upload_port
    return (str(info.get("platform") or "") in ("espressif32", "espressif8266")
            and info.get("backend") != "arduino-cli" and requires_upload_port(info))


def board_key(info: Mapping) -> str:
    """One stable name per build target, the same in the main window and in Lite."""
    if info.get("backend") == "arduino-cli":
        return "cli:" + str(info.get("arduino_fqbn") or "")
    return f"{info.get('platform', '')}:{info.get('board', '')}"


def menus_for(info: Mapping, core_dir) -> dict:
    """The target's menus: id, title, options (id, label, supported) and default."""
    located = locate_board(info, core_dir)
    platform = str(info.get("platform") or "")
    menus: list[dict] = []
    base: dict[str, str] = {}
    source = ""
    if located is not None:
        path, board_id = located
        data = parse_boards_txt(path)
        board = data["boards"].get(board_id) or {"props": {}, "menus": {}}
        base = dict(board["props"])
        source = f"{path.parent.name}/{path.name} ({board_id})"
        native = _native(info, platform) if info.get("backend") != "arduino-cli" else {}
        firsts = {menu_id: next(iter(options)) for menu_id, options in board["menus"].items() if options}
        # The chip is part of this target's own name already.
        chip_menu = (str(info.get("arduino_fqbn") or "").split(":") + [""] * 4)[3].partition("=")[0]
        for menu_id in sorted(board["menus"], key=str.casefold):
            options = board["menus"][menu_id]
            if not options or menu_id == chip_menu and info.get("backend") == "arduino-cli":
                continue
            rows = []
            for option_id, option in options.items():
                rows.append({"id": option_id, "label": option["label"] or option_id,
                             "props": dict(option["props"]),
                             "supported": info.get("backend") == "arduino-cli"
                             or _option_supported(option["props"], platform)})
            default = _native_default(menu_id, rows, base, board["menus"], firsts, native)
            menus.append({"id": menu_id, "title": data["titles"].get(menu_id, menu_id),
                          "options": rows, "default": default})
    if _is_esp_serial(info):
        from main.core.constants import DEFAULT_UPLOAD_SPEED, ESP_UPLOAD_SPEEDS
        speeds = [{"id": str(speed), "label": str(speed), "props": {}, "supported": True}
                  for speed in ESP_UPLOAD_SPEEDS]
        entry = {"id": UPLOAD_SPEED_MENU, "title": "Upload Speed", "options": speeds,
                 "default": str(DEFAULT_UPLOAD_SPEED)}
        menus = [menu for menu in menus if menu["id"] != UPLOAD_SPEED_MENU and not all(
            {key for key in option["props"] if not _IGNORED.search(key)} <= {"upload.speed"}
            for option in menu["options"])] + [entry]
        menus.sort(key=lambda menu: menu["id"].casefold())
    return {"menus": menus, "base": base, "source": source, "platform": platform}


def _native_default(menu_id, rows, base, all_menus, firsts, native) -> str:
    """The option the target's own definition already builds with, else the first one."""
    if not native:
        return rows[0]["id"]
    macro_names = set()
    for row in rows:
        macro_names |= set(_option_macros(row["props"]))
    comparable_keys = set()
    for row in rows:
        comparable_keys |= set(_comparable(row["props"]))
    fallback = None
    for row in rows:
        merged = dict(base)
        for other, option_id in firsts.items():
            if other != menu_id:
                merged.update(all_menus[other][option_id]["props"])
        merged.update(row["props"])
        resolved = _expand(merged)
        values = _comparable(resolved)
        compared = matched = 0
        mismatch = False
        for key in comparable_keys:
            if key in native and native[key] is not None and key in values:
                compared += 1
                if values[key] == native[key]:
                    matched += 1
                else:
                    mismatch = True
        option_macros = _option_macros(_expand(dict(base, **row["props"])))
        for name in macro_names:
            have = option_macros.get(name)
            if name in native["macros"] or have is not None:
                compared += 1
                if (native["macros"].get(name) or None) == (have or None):
                    matched += 1
                else:
                    mismatch = True
        if not mismatch and matched:
            return row["id"]
        if not mismatch and fallback is None:
            fallback = row["id"]
    return fallback or rows[0]["id"]


# ── the sketch's store ───────────────────────────────────────────────────────

def store_path(project_dir) -> Path:
    from main.core.file_utils import get_project_build_cache_root
    return get_project_build_cache_root(project_dir, create=False) / STORE_NAME


def _read_store(project_dir) -> dict:
    try:
        with store_path(project_dir).open("rb") as stream:
            raw = stream.read(_MAX_STORE + 1)
        value = json.loads(raw.decode("utf-8")) if len(raw) <= _MAX_STORE else {}
    except (OSError, ValueError, UnicodeError):
        return {"schema": _SCHEMA, "boards": {}}
    if not isinstance(value, dict) or value.get("schema") != _SCHEMA or not isinstance(value.get("boards"), dict):
        return {"schema": _SCHEMA, "boards": {}}
    return value


def _write_store(project_dir, store: dict) -> None:
    from main.core.file_utils import get_project_build_cache_root
    root = get_project_build_cache_root(project_dir, create=True)
    path = root / STORE_NAME
    store["boards"] = {key: value for key, value in store["boards"].items()
                       if isinstance(value, dict) and value.get("choices")}
    text = json.dumps(store, indent=2, sort_keys=True) + "\n"
    temporary = path.with_name(f"{STORE_NAME}.{os.getpid()}.{threading.get_ident()}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    os.replace(temporary, path)


def stored_choices(project_dir, info: Mapping) -> dict[str, str]:
    """The options this sketch picked for this target; empty means the board's defaults."""
    if not project_dir or not info:
        return {}
    entry = _read_store(project_dir)["boards"].get(board_key(info))
    choices = entry.get("choices") if isinstance(entry, dict) else None
    if not isinstance(choices, dict):
        return {}
    return {str(menu): str(option) for menu, option in choices.items()
            if isinstance(menu, str) and isinstance(option, (str, int))}


def describe(project_dir, info: Mapping, core_dir, *, board_name: str = "") -> dict:
    """What the Flavour menu shows for the open sketch and its selected board."""
    if not info:
        return {"available": False, "reason": "Select a board in Controls to see its options.",
                "board": board_name, "menus": []}
    if not project_dir:
        return {"available": False, "reason": "Open a sketch to set its board options.",
                "board": board_name, "menus": []}
    try:
        described = menus_for(info, core_dir)
    except (OSError, FlavourError) as error:
        return {"available": False, "reason": f"This board's options could not be read: {error}",
                "board": board_name, "menus": []}
    choices = stored_choices(project_dir, info)
    menus = []
    for menu in described["menus"]:
        ids = {option["id"] for option in menu["options"] if option["supported"]}
        selected = choices.get(menu["id"])
        if selected not in ids:
            selected = menu["default"]
        menus.append({"id": menu["id"], "title": menu["title"], "default": menu["default"], "selected": selected,
                      "options": [{"id": option["id"], "label": option["label"], "supported": option["supported"]}
                                  for option in menu["options"]]})
    if not menus:
        return {"available": False, "reason": "This board has no Arduino IDE options; it builds as defined.",
                "board": board_name, "menus": [], "key": board_key(info)}
    return {"available": True, "reason": "", "board": board_name, "menus": menus, "source": described["source"],
            "key": board_key(info), "changed": sum(menu["selected"] != menu["default"] for menu in menus)}


def choose(project_dir, info: Mapping, core_dir, menu_id: str, option_id: str, *, board_name: str = "") -> dict:
    """Keep one option for this sketch and target; a default removes the setting."""
    state = describe(project_dir, info, core_dir, board_name=board_name)
    menu = next((row for row in state["menus"] if row["id"] == menu_id), None)
    if menu is None:
        raise FlavourError(f"{board_name or 'This board'} has no option {menu_id}.")
    option = next((row for row in menu["options"] if row["id"] == str(option_id)), None)
    if option is None or not option["supported"]:
        raise FlavourError(f"{menu['title']}: that option is not available in this build.")
    with _STORE_LOCK:
        store = _read_store(project_dir)
        key = board_key(info)
        entry = store["boards"].get(key)
        if not isinstance(entry, dict):
            entry = {}
        choices = dict(entry.get("choices") or {})
        if option["id"] == menu["default"]:
            choices.pop(menu_id, None)
        else:
            choices[menu_id] = option["id"]
        store["boards"][key] = {"board": board_name or key, "choices": choices}
        _write_store(project_dir, store)
    return describe(project_dir, info, core_dir, board_name=board_name)


def restore_defaults(project_dir, info: Mapping, core_dir, *, board_name: str = "") -> dict:
    """Forget this sketch's options for the target: it builds as the board is defined."""
    with _STORE_LOCK:
        store = _read_store(project_dir)
        if store["boards"].pop(board_key(info), None) is not None:
            _write_store(project_dir, store)
    return describe(project_dir, info, core_dir, board_name=board_name)


def stored_upload_speed(project_dir, info: Mapping) -> str:
    """The sketch's ESP upload speed for this target, or the app's default."""
    from main.core.constants import DEFAULT_UPLOAD_SPEED, ESP_UPLOAD_SPEEDS
    value = stored_choices(project_dir, info).get(UPLOAD_SPEED_MENU, "")
    return value if value in {str(speed) for speed in ESP_UPLOAD_SPEEDS} else str(DEFAULT_UPLOAD_SPEED)


def remember_upload_speed(project_dir, info: Mapping, speed) -> None:
    """Controls' upload speed is the same setting as Flavour's Upload Speed."""
    from main.core.constants import DEFAULT_UPLOAD_SPEED
    if not project_dir or not info or not _is_esp_serial(info):
        return
    with _STORE_LOCK:
        store = _read_store(project_dir)
        key = board_key(info)
        entry = store["boards"].get(key) if isinstance(store["boards"].get(key), dict) else {}
        choices = dict(entry.get("choices") or {})
        if str(speed) == str(DEFAULT_UPLOAD_SPEED):
            if choices.pop(UPLOAD_SPEED_MENU, None) is None:
                return
        elif choices.get(UPLOAD_SPEED_MENU) == str(speed):
            return
        else:
            choices[UPLOAD_SPEED_MENU] = str(speed)
        store["boards"][key] = {"board": entry.get("board") or key, "choices": choices}
        _write_store(project_dir, store)


# ── into the build ───────────────────────────────────────────────────────────

def build_settings(project_dir, info: Mapping, core_dir, compatibility: Mapping[str, str] | None = None) -> dict:
    """platformio.ini settings, upload extras and notes for the sketch's choices.

    Returns {"options": {key: value}, "header": {macro: value}, "erase_all": bool, "notes": [str],
    "fqbn_options": str}. "header" macros go into a forced header (see header_text).
    With every option at its default, nothing changes.
    """
    result = {"options": {}, "header": {}, "erase_all": False, "notes": [], "fqbn_options": ""}
    choices = {menu: option for menu, option in stored_choices(project_dir, info).items()
               if menu != UPLOAD_SPEED_MENU}
    if not choices:
        return result
    described = menus_for(info, core_dir)
    menus = {menu["id"]: menu for menu in described["menus"]}
    selected: dict[str, dict] = {}
    defaults: dict[str, dict] = {}
    picked: list[str] = []
    for menu_id, menu in menus.items():
        if menu_id == UPLOAD_SPEED_MENU:
            continue
        options = {option["id"]: option for option in menu["options"]}
        default = options.get(menu["default"])
        option = options.get(choices.get(menu_id, ""), default)
        if option is None or default is None:
            continue
        if not option["supported"]:
            result["notes"].append(f"{menu['title']}: '{option['label']}' has no PlatformIO equivalent, so the "
                                   "board's own setting stays.")
            option = default
        defaults[menu_id] = default
        selected[menu_id] = option
        if option is not default:
            picked.append(f"{menu['title']}: {option['label']}")
    if not picked:
        return result
    if info.get("backend") == "arduino-cli":
        result["fqbn_options"] = ",".join(f"{menu_id}={selected[menu_id]['id']}" for menu_id in sorted(selected)
                                          if selected[menu_id] is not defaults[menu_id])
        result["notes"].append("Flavour: " + "; ".join(picked))
        return result

    def resolved(rows):
        merged = dict(described["base"])
        for menu_id in sorted(rows):
            merged.update(rows[menu_id]["props"])
        return _expand(merged)
    platform = described["platform"]
    before, after = _dialect(resolved(defaults), platform), _dialect(resolved(selected), platform)
    options: dict[str, str] = {}
    macro_changes: dict[str, str | None] = {}
    extra_flags: list[str] = []
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        if old == new or _IGNORED.search(key):
            continue
        new = new or ""
        if key in _DIRECT:
            if new:
                options[_DIRECT[key]] = new
            if key == "build.boot" and after.get("build.flash_mode"):
                # Arduino IDE's flash mode is boot mode plus app mode; PlatformIO reads both.
                options["board_build.flash_mode"] = after["build.flash_mode"]
        elif key in _FREQUENCIES:
            hertz = _hertz(new)
            if hertz:
                options[_FREQUENCIES[key]] = f"{hertz}L"
        elif key == "build.partitions":
            if new:
                options["board_build.partitions"] = new if new.endswith(".csv") else new + ".csv"
        elif key == "upload.speed":
            if new.isdigit():
                options["board_upload.speed"] = new
        elif key == "upload.erase_cmd":
            result["erase_all"] = bool(new.strip())
        elif key in _MACRO_KEYS:
            macro_changes[_MACRO_KEYS[key]] = new if new != "" else None
        elif _FLAG_KEYS.match(key):
            old_macros, new_macros = _macros(old or ""), _macros(new)
            for name in set(old_macros) | set(new_macros):
                if old_macros.get(name) != new_macros.get(name):
                    macro_changes[name] = new_macros.get(name)
            old_flags = {flag for flag in _flag_list(old or "") if not flag.startswith("-D")}
            extra_flags += [flag for flag in _flag_list(new) if not flag.startswith("-D") and flag not in old_flags]
        else:
            result["notes"].append(f"Flavour setting {key} has no PlatformIO equivalent and was left as defined.")
    if any(name.startswith("ZIGBEE_MODE_") for name in macro_changes):
        # The libraries come from the option itself (zigbee_libs), so PlatformIO must not add its own.
        for mode in ("ED", "ZCZR"):
            for suffix in ("", "_DEBUG"):
                macro_changes.setdefault(f"PIO_ARDUINO_ZIGBEE_MODE_{mode}{suffix}", None)
    fixed = _FIXED_MACROS.get(platform, set())
    for name in sorted(set(macro_changes) & fixed):
        value = macro_changes.pop(name)
        if value is not None:
            result["header"][name] = value
    if macro_changes:
        manifest = _read_json(Path(str(info.get("pio_manifest") or ""))) if info.get("pio_manifest") else {}
        build = manifest.get("build") if isinstance(manifest.get("build"), dict) else {}
        flags = _flag_list((compatibility or {}).get("board_build.extra_flags") or build.get("extra_flags"))
        for name, value in sorted(macro_changes.items()):
            flags = [flag for flag in flags if not (flag == f"-D{name}" or flag.startswith(f"-D{name}="))]
            if value is not None:
                flags.append(f"-D{name}" if value == _BARE else f"-D{name}={value}")
        options["board_build.extra_flags"] = " ".join(flags)
    if extra_flags:
        options["build_flags"] = " ".join(dict.fromkeys(extra_flags))
    result["options"] = options
    result["notes"].insert(0, "Flavour: " + "; ".join(picked))
    return result


def header_text(macros: Mapping[str, str]) -> str:
    """A forced header that gives every source file the sketch's value of each fixed macro."""
    lines = ["/* MCU Flasher Flavour: this sketch's board options. Generated; do not edit. */"]
    for name, value in sorted(macros.items()):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or "\n" in str(value):
            raise FlavourError(f"Flavour cannot define {name!r}")
        lines += [f"#undef {name}", f"#define {name} {value}" if value != _BARE else f"#define {name}"]
    return "\n".join(lines) + "\n"
