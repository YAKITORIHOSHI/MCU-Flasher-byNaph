#!/usr/bin/env python3
"""Prepare the complete declared offline package set, in bootstrap only."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform as host_platform
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.modules.bootstrap_timing import timed_stage
SCHEMA = 4
MARKER = ".mcu-offline-ready.json"
ASSETS = (
    "src/editor/index.html", "src/editor/bundle.js", "src/editor/18.bundle.js",
    "src/editor/project_files.js",
    "src/editor/editor.worker.js", "src/editor/8f3abbcbc983396e1f13.ttf",
    "src/editor/qwebchannel.js", "src/editor/terminal.html",
    "src/assets/xterm/xterm.css", "src/assets/xterm/xterm.js", "src/assets/xterm/xterm-addon-fit.js",
    # VS Code's terminal engine: WebGL rendering and Unicode 11 widths, plus every page's keys and links.
    "src/assets/xterm/xterm-addon-webgl.js", "src/assets/xterm/xterm-addon-unicode11.js",
    "src/editor/terminal_links.js",
)
_AVR_ARDUINO_SCRIPT = "builder/frameworks/arduino.py"
# These reviewed builders choose host packages by core, not MCU. Unknown
# revisions and locally modified scripts retain the conservative MCU probes.
# Hash decoded source with universal newlines so Windows/Linux packs agree.
_REVIEWED_AVR_BUILDERS = {
    ("atmelavr", "5.3.0"): {
        "platform.py": "051f3a1428c132005e25fd810e8a7c0397376c8fdd00657a1b2501ada457afda",
        "builder/main.py": "9be1c45718075fd5049ed30b10add528f8bbe452132552008469d0e70f37c888",
        _AVR_ARDUINO_SCRIPT: "ffcbab35f112ce9d75e958f505d29b499e78f46c3e341a3fde02fd402ef28b1a",
    },
    ("atmelmegaavr", "1.10.0"): {
        "platform.py": "18a653fc0f43bf57d83efd22ef9bb4eb2aac9d14400464a63d15ec0c417f1a0d",
        "builder/main.py": "ca2ac3f6bfab379d9c248275790acab1ed60031ea9e8ca9a5e211974baaec47b",
        _AVR_ARDUINO_SCRIPT: "e65a0c550813bbaef84c4276fcf8cf86472db36d0bf85ba0df706e186cf2f8ec",
        "builder/frameworks/_bare.py": "c4cc6d6ae1d00e97035ac3342d5eb0795fc8c9d47147453302e4a6593c6b45c9",
    },
}
_STM32_ARDUINO_SCRIPT = "builder/frameworks/arduino.py"
_REVIEWED_STM32_BUILDERS = {
    ("ststm32", "20.0.0"): {
        "platform.py": "970ee6fc6f2d650b5dc5ec98a68b762edb6a4d7ef6f5bd0f59805ae16fa35c81",
        "builder/main.py": "8c012f6d7f8d5e3065ef3157abc441c976ab7a765fd6399c41dd9ae1722f8c7b",
        _STM32_ARDUINO_SCRIPT: "e5e309e7f0275b8d346131536c503df64403e16103e4fb0c61c51f6f563b8d5f",
    },
}
# The platform wrapper dispatches into these installed framework scripts.
# Validate their exact package versions and source before sharing preparation.
_REVIEWED_STM32_ARDUINO_PACKAGES = {
    ("framework-arduinoststm32", "4.30000.0"): {
        "tools/platformio/platformio-build.py": "7b781cdd51d8b0995ca63b0c057fc9aaa7da9f6aba2e37937609eea362e04583",
    },
    ("framework-arduinoststm32-maple", "3.10000.201129"): {
        "tools/platformio-build-stm32f1.py": "bc854501f3f96d12b0308c298f13c27fe7f8fef546e3a77c5a1d1347009c34d8",
        "tools/platformio-build-stm32f4.py": "68584c6fb6f989077b3b32f891966267a0517dd2ca67d8f13757929c9e6a4cd3",
    },
    ("framework-arduinoststm32l0", "2.10.220528"): {
        "tools/platformio-build.py": "ef2c3b5969381fd9ac98af9b62a32e6ef3544c19aa41f4dccf0c5c9794f9e8cb",
    },
}
_REVIEWED_STM32_NATIVE_SCRIPTS = {
    "zephyr": {"builder/frameworks/zephyr.py": "ee841ccb8bef4d31664ac871a875c65733c76d842c1b172f090ce87761f0057d"},
    "mbed": {"builder/frameworks/mbed.py": "08d0bc4501765337f62f1571f123bae1f502b6b14f459ffcac90d27680ceefc8"},
}
_UNAVAILABLE_FRAMEWORK_VERSIONS = {"zephyr": "3.40402.0", "mbed": "6.61700.231105"}
_REVIEWED_STM32_NATIVE_PACKAGES = {
    "zephyr": {"scripts/platformio/platformio-build.py": "49741b887efb67252b6d7bb7be80ace7ac448f5888ae8513ab0e491b958e28d3"},
    "mbed": {"platformio/pio_mbed_adapter.py": "447a3d2beda11296e710935b3b2dee7a17d0cf3b7740b86484f3e69b9d601685"},
}
# This exact ESP8266 Arduino dispatcher builds only in $BUILD_DIR. Its framework
# package script was reviewed too; unknown versions retain serial preparation.
_REVIEWED_ESP8266_BUILDERS = {
    ("espressif8266", "4.2.1"): {
        "platform.py": "94f42a90239d1d13e4ac20b0889fb5436b2747e32fd911db01d60b3e4cc747cc",
        "builder/main.py": "18cec6eadeeb724b84c4de0376d19edd323d01c782b415e73134c8fcf28ec91d",
        "builder/frameworks/arduino.py": "e731251bf95ffdf13be196e972ee6299cfbd065b21f5bb8ab0b901621e60c3f5",
    },
}
_ESP8266_PACKAGE_SCRIPT = {"tools/platformio-build.py": "3b2fc7e9d704ae8775c8dc3ce87f752a9d31d2cad486c02113e3d71071dd17ed"}


def _reviewed_source_files(directory, signatures, limit=65536):
    """Match a finite source set without executing code or reading huge files."""
    try:
        for relative, expected in signatures.items():
            with (Path(directory) / relative).open("rb") as source:
                data = source.read(limit + 1)
            if len(data) > limit:
                return False
            text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
            if hashlib.sha256(text.encode("utf-8")).hexdigest() != expected:
                return False
        return True
    except (OSError, TypeError, UnicodeError, ValueError):
        return False


def _reviewed_avr_builder(instance):
    """Read-only, bounded source validation for MCU-independent AVR setup."""
    try:
        signatures = _REVIEWED_AVR_BUILDERS.get((instance.name, instance.version))
        if not signatures or instance.frameworks.get("arduino", {}).get("script") != _AVR_ARDUINO_SCRIPT:
            return False
        return _reviewed_source_files(instance.get_dir(), signatures)
    except (AttributeError, OSError, TypeError, UnicodeError, ValueError):
        return False


def _reviewed_stm32_builder(instance):
    """Validate only the reviewed STM32 Arduino platform dispatch."""
    try:
        signatures = _REVIEWED_STM32_BUILDERS.get((instance.name, instance.version))
        return bool(signatures and
                    instance.frameworks.get("arduino", {}).get("script") == _STM32_ARDUINO_SCRIPT and
                    _reviewed_source_files(instance.get_dir(), signatures))
    except (AttributeError, OSError, TypeError, UnicodeError, ValueError):
        return False


def _reviewed_stm32_dispatch(instance, board, cache):
    """Return an exact installed Arduino dispatch, or retain MCU preparation."""
    try:
        framework = instance.frameworks.get("arduino", {})
        if framework.get("script") != _STM32_ARDUINO_SCRIPT:
            return None  # Arduino Mbed, MXChip and custom dispatches stay exact.
        core = board.get("build.core", "")
        if core == "maple":
            package = "framework-arduinoststm32-maple"
            relative = f"tools/platformio-build-{board.get('build.mcu', '')[:7]}.py"
        elif core == "stm32l0":
            package, relative = "framework-arduinoststm32l0", "tools/platformio-build.py"
        else:
            package, relative = "framework-arduinoststm32", "tools/platformio/platformio-build.py"
        if framework.get("package") != package or instance.packages.get(package, {}).get("owner") != "platformio":
            return None
        directory = instance.get_package_dir(package)
        if not directory:
            return None
        key = (str(directory), package, relative)
        if key not in cache:
            cache[key] = None
            with (Path(directory) / "package.json").open("rb") as manifest_file:
                raw = manifest_file.read(65537)
            if len(raw) > 65536:
                return None
            manifest = json.loads(raw.decode("utf-8-sig"))
            identity = (manifest.get("name"), manifest.get("version"))
            signatures = _REVIEWED_STM32_ARDUINO_PACKAGES.get(identity, {})
            expected = signatures.get(relative)
            if identity[0] == package and expected and _reviewed_source_files(directory, {relative: expected}):
                cache[key] = (package, identity[1], relative)
        return cache[key]
    except (AttributeError, OSError, TypeError, UnicodeError, ValueError):
        return None


def load_plan(path=None):
    path = Path(path or ROOT / "direct/offline-packages.json")
    plan = json.loads(path.read_text(encoding="utf-8"))
    return _validate_plan(plan)


def _validate_plan(plan):
    if not isinstance(plan, dict) or plan.get("schema") != 1:
        raise ValueError("Invalid offline bootstrap package plan")
    for key in ("platforms", "libraries"):
        entries = plan.get(key, [])
        if not isinstance(entries, list) or (key == "platforms" and not entries):
            raise ValueError(f"Invalid {key} in offline package plan")
        for name in entries:
            if not isinstance(name, str) or not name.strip() or any(c in name for c in "\r\n"):
                raise ValueError(f"Invalid {key} specification in offline package plan")
    if "frameworks" in plan:
        entries = plan["frameworks"]
        if not isinstance(entries, list) or not entries:
            raise ValueError("Invalid frameworks in offline package plan")
        for name in entries:
            if not isinstance(name, str) or not name.strip() or any(c in name for c in "\r\n"):
                raise ValueError("Invalid frameworks specification in offline package plan")
    return plan


def requested_plan(argv=None):
    """Return an explicit bootstrap plan and its path, or the default plan."""
    argv = list(sys.argv[1:] if argv is None else argv)
    path = None
    if "--plan" in argv:
        index = argv.index("--plan")
        if index + 1 >= len(argv) or argv[index + 1].startswith("--"):
            raise ValueError("--plan requires the path to an offline package plan")
        path = Path(argv[index + 1]).resolve()
    return load_plan(path), path


def plan_hash(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def _store_metadata_readable(core):
    """Bounded read-only check of metadata PIO enumerates, including new entries.

    A certificate cannot hide damaged metadata in an unrelated package: PIO
    reads every installed entry before resolving even a single tool request.
    Payload qualification still belongs to Bootstrap's actual builder probes.
    """
    from platformio.package.meta import PackageMetadata, PackageSpec
    core = Path(core)
    for kind, expected_type in (("packages", "tool"), ("platforms", "platform"), ("lib", "library")):
        store = core / kind
        if store.is_symlink():
            return False
        if not store.exists():
            continue
        for folder in store.iterdir():
            if folder.name.startswith("_tmp_installing"):
                continue
            if folder.is_symlink():
                return False
            if not folder.is_dir():
                continue
            metadata = next((folder / relative for relative in
                             (".git/.piopm", ".hg/.piopm", ".svn/.piopm", ".piopm")
                             if (folder / relative).exists() or (folder / relative).is_symlink()), None)
            if metadata is None:
                continue  # Unknown local folders are never repaired by startup.
            if metadata.is_symlink() or not metadata.resolve().is_relative_to(folder.resolve()):
                return False
            with metadata.open("rb") as stream:
                raw = stream.read(524289)
            if len(raw) > 524288:
                return False
            value = json.loads(raw)
            if (not isinstance(value, dict) or value.get("type") != expected_type
                    or not isinstance(value.get("name"), str) or not value["name"]
                    or not isinstance(value.get("version"), str) or not value["version"]
                    or not isinstance(value.get("spec"), dict) or not value["spec"]):
                return False
            spec = dict(value["spec"])
            if "url" in spec:  # PlatformIO's legacy metadata compatibility.
                spec["uri"] = spec.pop("url")
            value["spec"] = PackageSpec(**spec)
            parsed = PackageMetadata(**value)  # Validate versions and PIO fields.
            manifests = {"packages": ("package.json",), "platforms": ("platform.json",),
                         "lib": ("library.json", "library.properties", "module.json", "package.json")}[kind]
            manifest = next((folder / name for name in manifests if (folder / name).is_file()), None)
            if manifest is None or manifest.is_symlink():
                return False
            with manifest.open("rb") as stream:
                raw = stream.read(524289)
            if not raw or len(raw) > 524288:
                return False
            if manifest.suffix == ".json":
                declared = json.loads(raw)
                if not isinstance(declared, dict):
                    return False
                if declared.get("name") and declared["name"] != parsed.name:
                    return False
                if declared.get("version"):
                    from platformio.package.version import cast_version_to_semver
                    if cast_version_to_semver(declared["version"]) != parsed.version:
                        return False
    return True


def ready(core, plan=None):
    """Read-only launch gate; changed/deleted packages require bootstrap repair."""
    try:
        data = json.loads((Path(core) / MARKER).read_text(encoding="utf-8"))
        expected = plan_hash(plan or load_plan())
        actual = data.get("plan") if plan is not None else data.get("default_plan")
        if data.get("schema") != SCHEMA or actual != expected:
            return False
        if data.get("host") != sys.platform:
            return False
        if data.get("architecture") != host_platform.machine():
            return False
        if not all((ROOT / item).is_file() for item in ASSETS):
            return False
        if not all((ROOT / item).is_file() for item in data.get("guards", [])):
            return False
        from src.modules.bootstrap_board_coverage import REPORT
        coverage = data.get("board_coverage")
        if not isinstance(coverage, dict) or coverage.get("schema") != 1 or coverage.get("path") != REPORT:
            return False
        counts = [coverage.get(name) for name in ("total", "ready_count", "unavailable_count")]
        if (any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in counts)
                or counts[0] != counts[1] + counts[2] or REPORT not in data["files"]):
            return False
        return (all((Path(core) / item).is_file() for item in data["files"])
                and bool(data["files"]) and _store_metadata_readable(core))
    except (OSError, ValueError, KeyError, TypeError, UnicodeError, AssertionError, AttributeError, ImportError):
        return False


def clean_bootstrap_environment(env=None):
    env = dict(os.environ if env is None else env)
    for name in ("MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_WORKSPACE_RUNTIME", "PIP_NO_INDEX", "PYTHONHOME", "PYTHONPATH"):
        env.pop(name, None)
    env["PLATFORMIO_NO_TELEMETRY"] = "1"
    env["PLATFORMIO_SETTING_ENABLE_TELEMETRY"] = "false"
    env["PLATFORMIO_DISABLE_UPGRADE_CHECK"] = "true"
    env["PLATFORMIO_NO_ANSI"] = "true"
    env["PLATFORMIO_DISABLE_COLOR"] = "true"
    env["PLATFORMIO_DISABLE_PROMPTS"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if sys.platform != "win32":
        # pip's download cache stays inside the app, not the account (Windows Bootstrap keeps it
        # beside PlatformIO's cache, on the short path).
        from src.modules.platform_runtime import app_cache_dir
        env.setdefault("PIP_CACHE_DIR", str(app_cache_dir() / "pip"))
    if sys.platform == "win32":
        # Zephyr's upstream module installer expands our short junction before
        # Git checkouts. Scope long-path support to bootstrap children only.
        from src.modules.windows_tool_paths import git_child_config
        git_child_config(env, ("core.longpaths", "true"))
    return env


def install_runtime_guard(core=None):
    """Guard Python children of the app; bootstrap itself remains online."""
    import sysconfig
    directories = {Path(sysconfig.get_paths()["purelib"])}
    if sys.platform == "win32":
        directories.update(ROOT / item for item in ("env/Lib/site-packages", "src/_python/Lib/site-packages"))
        if core:
            directories.add(Path(core) / "penv/Lib/site-packages")
    code = "import os, sys; sys.path.insert(0, os.environ.get('MCU_FLASHER_APP_ROOT', '')) if os.environ.get('MCU_FLASHER_WORKSPACE_RUNTIME') or os.environ.get('MCU_FLASHER_OFFLINE_RUNTIME') else None; __import__('src.modules.offline_runtime', fromlist=['activate']).activate(bool(os.environ.get('MCU_FLASHER_OFFLINE_RUNTIME'))) if os.environ.get('MCU_FLASHER_WORKSPACE_RUNTIME') or os.environ.get('MCU_FLASHER_OFFLINE_RUNTIME') else None\n"
    hooks = []
    for directory in directories:
        if not directory.is_dir():
            continue
        hook = directory / "mcu_flasher_offline.pth"
        if not hook.resolve().is_relative_to(ROOT.resolve()):
            raise RuntimeError("Bootstrap must use this application's private Python environment")
        hook.write_text(code, encoding="utf-8")
        hooks.append(str(hook.resolve().relative_to(ROOT.resolve())))
    return hooks


def package_plan(platform, boards, log=None, unavailable=None, allowed_frameworks=None):
    """Plan exact variants; an absent framework filter retains full coverage."""
    from platformio.package.meta import PackageSpec
    from platformio.platform.factory import PlatformFactory
    specs = {}
    primary_owners = {}
    optional_specs = []
    probes = {}
    active_packages = set()
    selected_requirements = set()
    excluded_requirements = set()
    excluded_framework_packages = set()
    selected_framework_packages = set()
    reviewed_avr = None
    reviewed_stm32 = None
    stm32_dispatches = {}
    if allowed_frameworks is not None:
        allowed_frameworks = set(allowed_frameworks)
    configurations = [(None, None)] + [(board.id, framework) for board in boards.values()
                                      for framework in board.get("frameworks", [])]
    for board_id, framework in configurations:
        instance = PlatformFactory.new(platform)
        if reviewed_avr is None:
            reviewed_avr = _reviewed_avr_builder(instance)
        if reviewed_stm32 is None:
            reviewed_stm32 = _reviewed_stm32_builder(instance)
        if board_id:
            options = {"board": board_id, "framework": [framework], "pioframework": [framework]}
            instance.configure_default_packages(options, ["upload", "buildfs", "bootloader", "debug"])
        selected = (not board_id or
                    ((allowed_frameworks is None or framework in allowed_frameworks)
                     and framework not in (unavailable or {}).get(board_id, {})))
        if allowed_frameworks is not None:
            for declared, metadata in getattr(instance, "frameworks", {}).items():
                package = metadata.get("package")
                if package:
                    (selected_framework_packages if declared in allowed_frameworks
                     else excluded_framework_packages).add(package)
        required = []
        for name, metadata in instance.packages.items():
            if selected and not metadata.get("optional"):
                active_packages.add((metadata.get("owner"), name))
            version = metadata.get("version")
            if version:
                spec = PackageSpec(owner=metadata.get("owner"), name=name, requirements=version)
                if not metadata.get("optional"):
                    if not spec.external:
                        identity = (spec.name, str(spec.requirements))
                        primary_owners.setdefault(identity, set()).add(spec.owner)
                    if board_id:
                        (selected_requirements if selected else excluded_requirements).add(spec.humanize())
                    if selected:
                        specs[spec.humanize()] = spec
                        required.append(spec.humanize())
                elif selected:
                    optional_specs.append((spec, False, metadata.get("type")))
            if selected:
                for version in metadata.get("optionalVersions", []):
                    spec = PackageSpec(owner=metadata.get("owner"), name=name, requirements=version)
                    # An authored owner/source must not be replaced by inferred
                    # ownership, even if a duplicate bare variant appears later.
                    bare = not spec.external and not spec.raw
                    optional_specs.append((spec, bare, metadata.get("type")))
        if board_id and selected:
            board = boards[board_id]
            key = (framework, board.get("build.mcu", ""), board.get("build.core", ""), tuple(sorted(required)))
            if reviewed_avr and framework == "arduino":
                script = instance.frameworks.get(framework, {}).get("script", "")
                if script == _AVR_ARDUINO_SCRIPT:
                    key = ("reviewed-avr", framework, board.get("build.core", ""), script, tuple(sorted(required)))
            if reviewed_stm32 and framework == "arduino":
                dispatch = _reviewed_stm32_dispatch(instance, board, stm32_dispatches)
                if dispatch:
                    key = ("reviewed-stm32", framework, board.get("build.core", ""),
                           _STM32_ARDUINO_SCRIPT, dispatch, tuple(sorted(required)))
            probes.setdefault(key, (board_id, framework))
    if allowed_frameworks is not None and not probes:
        raise RuntimeError("No declared board/framework matches the configured offline framework filter: "
                           + ", ".join(sorted(allowed_frameworks)))
    omitted_gperf = False
    omitted_mconf = False
    for spec, bare, kind in optional_specs:
        if bare:
            owners = primary_owners.get((spec.name, str(spec.requirements)), set())
            if len(owners) == 1 and None not in owners:
                spec.owner = next(iter(owners))
        if allowed_frameworks is not None:
            if spec.name in excluded_framework_packages - selected_framework_packages:
                continue
            # Frameworks/compiler variants may share a package name. Omit
            # only exact versions proven exclusive to excluded configurations.
            if (kind in ("framework", "toolchain") and
                    spec.humanize() in excluded_requirements - selected_requirements):
                continue
        if (sys.platform == "win32" and (spec.owner, spec.name) == ("platformio", "tool-gperf")
                and (spec.owner, spec.name) not in active_packages):
            omitted_gperf = True
            continue
        # ESP-IDF's Windows menuconfig executable is listed as an optional
        # platform default even on Linux. This reviewed release has Windows
        # archives only; preserve required/custom/newer declarations instead
        # of suppressing arbitrary package installation failures.
        if (sys.platform != "win32" and not spec.external
                and (spec.owner, spec.name, str(spec.requirements)) ==
                ("platformio", "tool-mconf", "~1.4060000.0")
                and (spec.owner, spec.name) not in active_packages):
            omitted_mconf = True
            continue
        specs.setdefault(spec.humanize(), spec)
    if omitted_gperf and log:
        log("Skipping optional platformio/tool-gperf: no selected configuration requires this Unix-only package on Windows.")
    if omitted_mconf and log:
        log("Skipping optional platformio/tool-mconf @ ~1.4060000.0: this Windows-only menuconfig package is not required on Ubuntu.")
    if allowed_frameworks is not None:
        excluded = excluded_framework_packages - selected_framework_packages
        specs = {identity: spec for identity, spec in specs.items()
                 if spec.name not in excluded or identity in selected_requirements}
    return list(specs.values()), list(probes.values())


def _parallel_builder_safe(platform, probes):
    """Reviewed AVR/ESP8266 Arduino setup writes inside each scratch project.

    Native frameworks can mutate shared Python environments, framework module
    trees or generated package files. Separate cache/temp directories do not
    isolate those writes. Unknown and package-dispatched builders stay serial.
    """
    if not probes or any(framework != "arduino" for _, framework in probes):
        return False
    if _reviewed_avr_builder(platform):
        return True
    try:
        signatures = _REVIEWED_ESP8266_BUILDERS.get((platform.name, platform.version))
        framework = platform.frameworks.get("arduino", {})
        if (not signatures or framework.get("script") != "builder/frameworks/arduino.py" or
                framework.get("package") != "framework-arduinoespressif8266" or
                not _reviewed_source_files(platform.get_dir(), signatures)):
            return False
        directory = Path(platform.get_package_dir("framework-arduinoespressif8266"))
        manifest = json.loads((directory / "package.json").read_text(encoding="utf-8-sig"))
        return (manifest.get("name") == "framework-arduinoespressif8266" and
                manifest.get("version") == "3.30102.0" and
                _reviewed_source_files(directory, _ESP8266_PACKAGE_SCRIPT))
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def _unavailable_frameworks(platform):
    """Reject reviewed stale upstream declarations without changing hardware."""
    from src.modules.zephyr_compat import unavailable_framework_reason as zephyr_reason
    from src.modules.mbed_compat import unavailable_framework_reason as mbed_reason
    if not _reviewed_stm32_builder(platform):
        return {}
    result = {}
    for framework, reason_function in (("zephyr", zephyr_reason), ("mbed", mbed_reason)):
        scripts = _REVIEWED_STM32_NATIVE_SCRIPTS[framework]
        if (platform.frameworks.get(framework, {}).get("script") not in scripts
                or not _reviewed_source_files(platform.get_dir(), scripts)):
            continue
        directory = platform.get_package_dir("framework-" + framework)
        if not directory or not _reviewed_source_files(directory, _REVIEWED_STM32_NATIVE_PACKAGES[framework], limit=131072):
            continue
        for board in platform.get_boards().values():
            if framework not in board.get("frameworks", []):
                continue
            reason = reason_function(platform.name, platform.version, board, directory)
            if reason:
                result.setdefault(board.id, {})[framework] = reason
    return result


def _installed_builder_probes(package, platform, specs, probes, log, unavailable=None, allowed_frameworks=None):
    """Enable reviewed package-script sharing only after installation finishes."""
    identity = (getattr(platform, "name", None), getattr(platform, "version", None))
    if identity not in _REVIEWED_STM32_BUILDERS and not unavailable:
        return probes
    installed_specs, installed_probes = package_plan(package, platform.get_boards(), allowed_frameworks=allowed_frameworks)
    before = {spec.humanize() for spec in specs}
    after = {spec.humanize() for spec in installed_specs}
    if before != after:
        raise RuntimeError("Offline package specifications changed after installation; restart bootstrap preparation")
    if unavailable:
        filtered_specs, installed_probes = package_plan(package, platform.get_boards(), unavailable=unavailable, allowed_frameworks=allowed_frameworks)
        if not {spec.humanize() for spec in filtered_specs}.issubset(after):
            raise RuntimeError("Supported framework planning introduced unprepared offline packages")
    if len(installed_probes) < len(probes):
        log(f"Reviewed STM32 preparation: {len(probes)} to {len(installed_probes)} builder probes; supported MCU-dependent frameworks retain their targets.")
    return installed_probes


def verify_package_dependencies(manager, package):
    """Do not certify dependencies that PlatformIO skipped with a warning."""
    pending, seen = [package], set()
    while pending:
        item = pending.pop()
        path = str(Path(item.path).resolve())
        if path in seen:
            continue
        seen.add(path)
        for dependency in manager.get_pkg_dependencies(item) or ():
            spec = manager.dependency_to_spec(dependency)
            installed = manager.get_package(spec)
            if not installed:
                builtin = getattr(manager, "is_builtin_lib", None)
                if callable(builtin) and not spec.external and not spec.owner and builtin(spec.name):
                    continue  # Provided by a prepared framework, e.g. Wire/SPI.
                raise RuntimeError(f"Offline dependency preparation incomplete: {spec.humanize()}")
            pending.append(installed)


def _requested_builder_probes(core, specification, platform_name, probes, requested_targets, allowed_frameworks):
    """Append validated exact index targets without replacing broad plan scope."""
    if allowed_frameworks is not None and "arduino" not in allowed_frameworks:
        return probes
    from main.core.board_catalog import _load_platformio_board_catalog, _arduino_match_features
    from src.modules.board_index_targets import exact_arduino_match, explicit_board_match
    requested = [row for row in requested_targets if isinstance(row, dict) and
                 (row.get("platform_spec") == specification or row.get("platform") == platform_name)]
    if not requested:
        return probes
    catalog = [row for row in _load_platformio_board_catalog(core, force_read=True)
               if row.get("platform") == platform_name]
    features = {id(row): _arduino_match_features(row, candidate=True) for row in catalog}
    extended = list(probes)
    for row in requested:
        record = row.get("record")
        if not isinstance(record, dict):
            continue
        match = (explicit_board_match(record, str(row["board"]), catalog) if row.get("board") else
                 exact_arduino_match(record, catalog, features))
        if match and "arduino" in (match.get("frameworks") or []):
            pair = (str(match["id"]), "arduino")
            if pair not in extended:
                extended.append(pair)
    return extended


_BOOTSTRAP_HTTP_LOCK = threading.RLock()


@contextmanager
def _bootstrap_http_timeouts(connect_timeout=10, read_timeout=30):
    """Bound only PlatformIO manager HTTP, leaving local work and TLS intact."""
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") or os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME"):
        raise RuntimeError("Package download timeouts belong to bootstrap")
    from functools import wraps
    from platformio import http
    # The package-lock helper adapts OS lock methods; it does not serialize
    # Python threads. Own this global adapter before capturing or restoring it.
    with _BOOTSTRAP_HTTP_LOCK:
        original = http.HTTPSession.request

        def bounded(value, maximum):
            if value is None:
                return maximum
            # Preserve invalid values for Requests' ordinary argument diagnostic.
            return min(value, maximum) if isinstance(value, (int, float)) and value > 0 else value

        @wraps(original)
        def request(session, method, url, *args, **kwargs):
            timeout = kwargs.get("timeout", http.__default_requests_timeout__)
            if isinstance(timeout, tuple) and len(timeout) == 2:
                connect, read = timeout
            else:
                connect = read = timeout
            kwargs["timeout"] = (bounded(connect, connect_timeout), bounded(read, read_timeout))
            return original(session, method, url, *args, **kwargs)

        http.HTTPSession.request = request
        try:
            yield
        finally:
            http.HTTPSession.request = original


def _archive_progress(done, total, received, expected):
    """One "Preloaded package archives" line: archives finished, overall percent, megabytes.

    The percent follows the bytes received when every archive's size is known, so one
    large toolchain that is still arriving moves the bar instead of holding it at 67%."""
    if expected and done < total:
        percent = min(99, received * 100 // expected)
    else:
        percent = done * 100 // total if total else 100
    megabytes = f"{received / 1_000_000:.1f}" if received < 10_000_000 else f"{received // 1_000_000}"
    size = f"{megabytes} of {expected // 1_000_000 or 1} MB" if expected else f"{megabytes} MB"
    return f"Preloaded package archives: {done}/{total} ({percent}%), {size}"


def _new_download_bytes(folder, existing_names):
    """Bytes written to ``folder`` by downloads that started after ``existing_names`` was taken."""
    received = 0
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name in existing_names or entry.name.endswith((".db", ".lock")):
                    continue
                try:
                    if entry.is_file(follow_symlinks=False):
                        received += entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
    except OSError:
        return 0
    return received


def prefetch_package_archives(core, specs, *, log=print, workers=6, interval=1.5, keep_offline=False):
    """Install what the app's own board packs hold, then download the other missing archives together,
    before the serial install loop.

    PlatformIO's manager holds one store lock per install, so its downloads run
    one at a time. This fills the same checksum-verified download cache. A failure
    here is only a lost optimization: the install below repeats it and reports it.
    While the archives arrive, a progress line every ``interval`` seconds reports the
    bytes received, so setup never looks stuck on one large package.
    """
    import logging
    # From its own module: Python 3.15's concurrent.futures exposes this as a lazy import.
    from concurrent.futures import as_completed
    from concurrent.futures.thread import ThreadPoolExecutor
    from platformio.package.manager.tool import ToolPackageManager
    from platformio.registry.mirror import RegistryFileMirrorIterator
    from src.modules import board_packs
    store = str(Path(core) / "packages")
    specs = list(specs)
    board_packs.install(core, {"packages": specs}, log=log, keep_offline=keep_offline)
    existing = ToolPackageManager(store)
    pending = [spec for spec in specs if not spec.external and not existing.get_package(spec)]
    if not pending:
        return 0
    log(f"Downloading {len(pending)} missing package archives together...")
    try:
        download_folder = Path(existing.get_download_dir())
        before = {entry.name for entry in os.scandir(download_folder)} if download_folder.is_dir() else set()
    except (OSError, AttributeError):
        download_folder, before = None, set()
    sizes = {}
    written = threading.Lock()
    finished = threading.Event()
    state = {"done": 0, "shown": None}

    def report(final=False):
        received = _new_download_bytes(download_folder, before) if download_folder else 0
        expected = sum(sizes.values()) if len(sizes) == len(pending) else 0
        with written:
            line = _archive_progress(state["done"], len(pending), received, expected)
            if final or line != state["shown"]:
                state["shown"] = line
                log(line)

    def ticker():
        while not finished.wait(interval):
            report()

    # All managers of one PlatformIO class share one named logger; the workers
    # silence it, and it must be back at its own level before the serial
    # install loop below prints its per-package lines.
    logger = existing.log
    restore_level = logger.level
    try:
        def fetch(index, spec):
            manager = ToolPackageManager(store)
            manager.set_log_level(logging.WARNING)  # Silent: no interleaved progress.
            package = manager.fetch_registry_package(spec)
            version = manager.pick_best_registry_version(package["versions"], spec)
            archive = manager.pick_compatible_pkg_file(version["files"]) if version else None
            if not archive:
                return False
            size = archive.get("size")
            if isinstance(size, int) and size > 0:
                sizes[index] = size
            for url, checksum in RegistryFileMirrorIterator(archive["download_url"]):
                manager.download(url, checksum or archive["checksum"]["sha256"])
                return True
            return False

        def attempt(index, spec):
            try:
                return fetch(index, spec)
            except Exception as exc:  # pylint: disable=broad-except
                with written:
                    log(f"Concurrent download skipped for {spec.humanize()}: {exc}")
                return False

        progress = threading.Thread(target=ticker, name="mcu-package-download-progress", daemon=True)
        progress.start()
        try:
            with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="mcu-package-download") as executor:
                futures = [executor.submit(attempt, index, spec) for index, spec in enumerate(pending)]
                for future in as_completed(futures):
                    if not future.result():
                        continue  # Its own skipped line explains the miss.
                    with written:
                        state["done"] += 1
                    report(final=True)
        finally:
            finished.set()
            progress.join(timeout=5)
        return state["done"]
    finally:
        logger.setLevel(restore_level)


def prepare(core, plan=None, log=print, jobs=None, event=None, requested_targets=None, board_sources=()):
    from src.modules.ubuntu_release import require_supported_ubuntu
    require_supported_ubuntu()
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") or os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME"):
        raise RuntimeError("Offline packages can only be prepared by bootstrap, outside the workspace process")
    from src.modules.bootstrap_platformio import archive_paths, parallel_archive_writes
    from src.modules.bootstrap_package_recovery import atomic_package_writes
    from src.modules.platformio_locks import package_locks
    with timed_stage(log, "complete offline package preparation"):
        with _bootstrap_http_timeouts(), package_locks(), parallel_archive_writes(), archive_paths(), \
                atomic_package_writes(core, log=log):
            return _prepare(core, plan, log, jobs=jobs, event=event,
                            requested_targets=requested_targets, board_sources=board_sources)


def refresh_board_coverage(core, sources, *, plan=None, log=print, jobs=None):
    """Refresh original Arduino targets while reusing certified PIO packages."""
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") or os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME"):
        raise RuntimeError("Bootstrap board coverage belongs to the preparation worker")
    from src.modules.bootstrap_arduino_sources import prepare_sources
    core = Path(os.path.abspath(core))
    sources = tuple(sources)
    marker = core / MARKER
    if marker.stat().st_size > 16 * 1024 * 1024:
        raise RuntimeError("Offline preparation certificate exceeds supported bounds")
    data = json.loads(marker.read_text(encoding="utf-8"))
    actual_plan = _validate_plan(data["prepared_plan"])
    if not ready(core, actual_plan) or (plan is not None and plan_hash(plan) != plan_hash(actual_plan)):
        raise RuntimeError("Coverage refresh requires a valid certificate for the exact prepared package plan")
    sources_by_platform = data.get("platform_sources")
    manifests = data.get("board_manifests")
    if (not isinstance(sources_by_platform, dict) or not sources_by_platform
            or not all(isinstance(spec, str) and isinstance(name, str) for spec, name in sources_by_platform.items())
            or not isinstance(manifests, dict)):
        raise RuntimeError("Offline preparation certificate lacks exact platform/manifest receipts")
    # A failed mutation must not leave the previous success certificate behind.
    marker.unlink()
    source_preparation = None
    if "frameworks" not in actual_plan or "arduino" in actual_plan["frameworks"]:
        with timed_stage(log, "Arduino source preparation using certified packages"):
            source_preparation = prepare_sources(core, sources, emit=lambda stage, **details: log(details.get("message", stage)), jobs=jobs)
    with timed_stage(log, "board coverage refresh using certified packages"):
        return _publish_board_coverage(core, sources, data, log=log, source_preparation=source_preparation)


def _publish_board_coverage(core, sources, data, *, log=print, source_preparation=None):
    from src.modules.bootstrap_board_coverage import REPORT, report_coverage, required_native_files
    from main.core.file_utils import write_generated_text
    core = Path(core)
    coverage = report_coverage(core, sources, plan=data["prepared_plan"],
                               platform_sources=data["platform_sources"], board_manifests=data["board_manifests"],
                               log=log, source_preparation=source_preparation)
    native_files, native_guards = required_native_files(core, coverage)
    data["files"] = sorted((set(data["files"]) - set(data.get("native_files", []))) | set(native_files) | {REPORT})
    data["guards"] = sorted((set(data.get("guards", [])) - set(data.get("native_guards", []))) | set(native_guards))
    data["native_files"] = native_files
    data["native_guards"] = native_guards
    data["board_coverage"] = {"schema": 1, "path": REPORT, "total": coverage["total"],
                              "ready_count": coverage["ready_count"],
                              "unavailable_count": coverage["unavailable_count"], "sources": coverage["sources"]}
    write_generated_text(core / MARKER, json.dumps(data, indent=2))
    log("Bootstrap board coverage refreshed using the prepared offline packages.")
    return coverage


def finalize_board_coverage(core, sources, *, plan, source_preparation=None, log=print):
    """Certify final downloader results after all target associations are published."""
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") or os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME"):
        raise RuntimeError("Bootstrap board coverage belongs to the preparation worker")
    from src.modules.bootstrap_board_coverage import report_coverage
    core = Path(os.path.abspath(core))
    marker = core / MARKER
    data = None
    try:
        if marker.stat().st_size <= 16 * 1024 * 1024:
            candidate = json.loads(marker.read_text(encoding="utf-8"))
            if (ready(core, plan) and isinstance(candidate.get("platform_sources"), dict)
                    and isinstance(candidate.get("board_manifests"), dict)):
                data = candidate
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    if marker.exists():
        marker.unlink()
    if data is not None:
        return _publish_board_coverage(core, sources, data, log=log, source_preparation=source_preparation)
    # Native targets can be certified without a complete PlatformIO certificate.
    # Keep that report truthful without manufacturing aggregate package readiness.
    return report_coverage(core, sources, plan=plan, platform_sources={}, board_manifests={},
                           log=log, source_preparation=source_preparation)


def _prepare(core, plan, log, jobs=None, event=None, requested_targets=None, board_sources=()):
    from platformio.package.manager.platform import PlatformPackageManager
    from platformio.package.manager.tool import ToolPackageManager
    from platformio.package.manager.library import LibraryPackageManager
    from platformio.platform.factory import PlatformFactory
    from src.modules.bootstrap_seed import prepare_scons
    from src.modules.bootstrap_platformio import command
    from src.modules import bootstrap_builders
    import subprocess
    import time
    import threading
    board_sources = tuple(board_sources)

    if jobs is not None and (not isinstance(jobs, int) or isinstance(jobs, bool) or jobs <= 0):
        raise ValueError("Bootstrap builder jobs must be a positive integer")
    try:
        from main.core.build_resources import get_optimal_compiler_jobs
        safe_jobs = get_optimal_compiler_jobs(storage_paths=(ROOT, core), storage_wait=True)
    except Exception:
        safe_jobs = 1  # Missing resource evidence cannot grant extra workers.
    jobs = safe_jobs if jobs is None else min(jobs, safe_jobs)

    def report(stage, **details):
        if event is not None:
            event(stage, **details)

    # Resolve relative components without expanding the short Windows junction.
    core = Path(os.path.abspath(core))
    plan = _validate_plan(plan) if plan is not None else load_plan()
    env = clean_bootstrap_environment()
    # Package managers also run in this bootstrap process, outside CLI children.
    for name in ("PLATFORMIO_SETTING_ENABLE_TELEMETRY", "PLATFORMIO_DISABLE_UPGRADE_CHECK"):
        os.environ[name] = env[name]
    for name, value in {"CORE": core, "PACKAGES": core / "packages", "PLATFORMS": core / "platforms",
                        "GLOBALLIB": core / "lib", "CACHE": core / ".cache"}.items():
        os.environ[f"PLATFORMIO_{name}_DIR"] = str(value)
        env[f"PLATFORMIO_{name}_DIR"] = str(value)
    core.mkdir(parents=True, exist_ok=True)
    # Do not retain a prior success certificate after a partial repair.
    (core / MARKER).unlink(missing_ok=True)
    from src.modules.bootstrap_package_recovery import recover_packages
    with timed_stage(log, "package recovery scan"):
        recover_packages(core, log=log)
    platform_manager = PlatformPackageManager(str(core / "platforms"))
    tools = ToolPackageManager(str(core / "packages"))
    libraries = LibraryPackageManager(str(core / "lib"))
    report("preparing", message="Preparing the offline build tools", progress=None)
    from src.modules import board_packs
    from src.modules.bootstrap_seed import scons_spec
    board_packs.install(core, {"platforms": plan["platforms"], "packages": [scons_spec()]}, log=log)
    with timed_stage(log, "SCons preparation"):
        prepare_scons(core, manager=tools, log=log)
    files = set()
    board_manifests = {}
    platform_sources = {}
    exact_builder_targets = set()
    unavailable_targets = {}
    unavailable_manifests = {}
    builder_output_dir = ROOT / "logs" / f"offline-builders-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    builder_number = 0
    isolated_probes = []
    probe_cancel = threading.Event()
    if not all((ROOT / item).is_file() for item in ASSETS):
        raise RuntimeError("Offline editor/terminal assets are missing from this application copy")
    allowed_frameworks = set(plan["frameworks"]) if "frameworks" in plan else None
    for name in plan["platforms"]:
        scope = ", ".join(sorted(allowed_frameworks)) if allowed_frameworks is not None else "all declared frameworks"
        log(f"Bootstrap offline pack: {name} ({scope}; upload/debug tools)")
        report("preparing", message=f"Preparing {name} ({scope})", platform=name, progress=None)
        with timed_stage(log, f"platform download/extraction/verification: {name}"):
            package = platform_manager.install(name, skip_dependencies=True)
        platform = PlatformFactory.new(package)
        # Preserve the exact requested owner/version/source while exposing the
        # installed platform's real target name. External URLs are not names.
        prior = next((source for source, actual in platform_sources.items()
                      if actual == platform.name and source != name), None)
        if prior:
            raise RuntimeError(f"Multiple PlatformIO specifications resolve to {platform.name}; select one exact source")
        platform_sources[name] = platform.name
        with timed_stage(log, f"package plan: {platform.name}"):
            specs, probes = package_plan(package, platform.get_boards(), log=log, allowed_frameworks=allowed_frameworks)
        log(f"Bootstrap plan: {platform.name}: {len(specs)} package specifications; "
            f"{len(probes)} initial builder probes")
        files.add(str((Path(package.path) / "platform.json").relative_to(core)))
        with timed_stage(log, f"concurrent package downloads: {platform.name}"):
            prefetch_package_archives(core, specs, log=log)
        tools.memcache_reset()  # The board packs may have installed some of them already.
        for index, spec in enumerate(specs):
            log(f"Preparing {spec.humanize()}")
            report("preparing", message=f"Preparing {spec.humanize()} ({index + 1} of {len(specs)} packages)",
                   platform=name, progress=index * 100 // len(specs))
            with timed_stage(log, f"package download/extraction/verification: {spec.humanize()}"):
                installed = tools.install(spec)
                verify_package_dependencies(tools, installed)
            files.add(str((Path(installed.path) / "package.json").relative_to(core)))
            files.add(str((Path(installed.path) / ".piopm").relative_to(core)))
        unavailable = _unavailable_frameworks(platform)
        for board, frameworks in unavailable.items():
            unavailable_targets[(platform.name, board)] = frameworks
            with (Path(platform.get_dir()) / "boards" / (board + ".json")).open("rb") as manifest_file:
                manifest = manifest_file.read(65537)
            if len(manifest) > 65536:
                raise RuntimeError("Unavailable target manifest exceeds reviewed bounds")
            unavailable_manifests[(platform.name, board)] = hashlib.sha256(manifest).hexdigest()
            for framework, reason in frameworks.items():
                log(f"Unavailable upstream target {platform.name}:{board} ({framework}): {reason}")
        probes = _installed_builder_probes(package, platform, specs, probes, log, unavailable=unavailable, allowed_frameworks=allowed_frameworks)
        # Shared package probes cover the full plan. User-index preparation
        # additionally exercises its exact requested IDs, including custom
        # builders whose behavior depends on the board beyond MCU/packages.
        if requested_targets:
            probes = _requested_builder_probes(core, name, platform.name, probes,
                                              requested_targets, allowed_frameworks)

        def _run_single_probe(item, probe_platform=name, number_offset=builder_number, probe_count=len(probes)):
            if probe_cancel.is_set():
                raise InterruptedError("Remaining Bootstrap probes were cancelled after a preparation failure")
            local_number, (board, framework) = item
            probe_num = number_offset + local_number
            with tempfile.TemporaryDirectory(prefix="offline-prewarm-", dir=core) as scratch:
                project = Path(scratch)
                (project / "src").mkdir()
                source = "#include <Arduino.h>\nvoid setup() {}\nvoid loop() {}\n" if framework == "arduino" else "int main(void) { return 0; }\n"
                (project / "src/main.cpp").write_text(source)
                (project / "platformio.ini").write_text(f"[env:offline]\nplatform = {probe_platform}\nboard = {board}\nframework = {framework}\n")
                label = f"{probe_platform}:{board} ({framework})"
                log(f"Preparing builder {label} [{local_number}/{probe_count}]")
                # Builders started so far: isolated ones run a few at a time, so the share runs slightly ahead.
                report("preparing", message=f"Preparing builder {label} ({local_number} of {probe_count})",
                       platform=probe_platform, board=board, framework=framework,
                       progress=(local_number - 1) * 100 // max(1, probe_count))
                output_path = builder_output_dir / f"builder-{probe_num:04d}.log"
                probe_env = dict(env)
                worker_cache = project / ".pio-cache"
                worker_cache.mkdir(parents=True, exist_ok=True)
                probe_env["PLATFORMIO_CACHE_DIR"] = str(worker_cache)
                probe_env["PLATFORMIO_BUILD_CACHE_DIR"] = str(worker_cache / "build")
                probe_tmp = project / ".tmp"
                probe_tmp.mkdir(parents=True, exist_ok=True)
                probe_env["TMP"] = str(probe_tmp)
                probe_env["TEMP"] = str(probe_tmp)
                probe_env["TMPDIR"] = str(probe_tmp)
                probe_env["PLATFORMIO_BUILD_JOBS"] = "1"
                probe_env["PLATFORMIO_RUN_JOBS"] = "1"
                probe_env["SCONSFLAGS"] = "-j1"
                bootstrap_builders.run_builder(command() + ["run", "--jobs", "1", "-d", str(project),
                                              "-e", "offline", "-t", "envdump"], env=probe_env, label=label,
                                              output_path=output_path, log=log, cancel=probe_cancel)

        probe_items = list(enumerate(probes, 1))
        if _parallel_builder_safe(platform, probes):
            # Installation remains serial. Run finite reviewed probes together
            # only after every platform/package/library mutation has completed.
            isolated_probes.extend((_run_single_probe, item) for item in probe_items)
        else:
            for item in probe_items:
                _run_single_probe(item)
        builder_number += len(probes)
        exact_builder_targets.update((platform.name, board, framework) for board, framework in probes)
        # Bind readiness to the exact definitions whose builders were prepared.
        # This runs in Bootstrap's worker, never in the startup/GUI gate.
        for manifest in sorted((Path(package.path) / "boards").glob("*.json")):
            with manifest.open("rb") as manifest_file:
                manifest_bytes = manifest_file.read(65537)
            if len(manifest_bytes) > 65536:
                raise RuntimeError(f"Board definition exceeds preparation bounds: {manifest.name}")
            board_manifests[str(manifest.relative_to(core))] = hashlib.sha256(manifest_bytes).hexdigest()
    for spec in plan.get("libraries", []):
        log(f"Preparing offline sketch library {spec}")
        report("preparing", message=f"Preparing sketch library {spec}", progress=None)
        with timed_stage(log, f"library download/extraction/verification: {spec}"):
            installed = libraries.install(spec)
            verify_package_dependencies(libraries, installed)
        files.add(str((Path(installed.path) / ".piopm").relative_to(core)))
    if isolated_probes:
        worker_count = max(1, min(jobs, len(isolated_probes)))
        log(f"Running {len(isolated_probes)} reviewed builder probes across platforms "
            f"({worker_count} concurrent workers)...")
        # From its own module: Python 3.15's concurrent.futures exposes this as a lazy import.
        from concurrent.futures.thread import ThreadPoolExecutor
        def run_isolated(probe):
            worker, item = probe
            try:
                worker(item)
            except BaseException:
                probe_cancel.set()
                raise
        with timed_stage(log, "reviewed concurrent builder probes"):
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                list(executor.map(run_isolated, isolated_probes))
    # Include all builder-created host packages, not only manifest defaults.
    for manifest in (core / "packages").glob("*/package.json"):
        files.add(str(manifest.relative_to(core)))
    for folder in (core / "packages", core / "lib"):
        for metadata in folder.glob("*/.piopm"):
            files.add(str(metadata.relative_to(core)))
    report("refreshing", message="Verifying the installed board catalog", progress=None)
    with timed_stage(log, "installed board catalog"):
        catalog = subprocess.run(command() + ["boards", "--json-output"],
                                 capture_output=True, text=True, env=env, check=True, timeout=120,
                                 creationflags=0x08000000 if sys.platform == "win32" else 0)
    records = json.loads(catalog.stdout)
    if not isinstance(records, list):
        raise RuntimeError("PlatformIO returned an invalid offline board catalog")
    for record in records:
        unavailable = unavailable_targets.get((record.get("platform"), record.get("id")))
        if unavailable:
            declared = list(record.get("frameworks") or [])
            record["declared_frameworks"] = declared
            record["frameworks"] = [name for name in declared if name not in unavailable]
            record["unavailable_frameworks"] = unavailable
            record["unavailability_manifest_sha256"] = unavailable_manifests[(record["platform"], record["id"])]
            record["unavailability_platform_version"] = "20.0.0"
            record["unavailability_framework_versions"] = {name: _UNAVAILABLE_FRAMEWORK_VERSIONS[name]
                                                            for name in unavailable}
    (core / ".mcu-offline-catalog.json").write_text(json.dumps(records), encoding="utf-8")
    files.add(".mcu-offline-catalog.json")
    from src.modules.bootstrap_board_coverage import REPORT, report_coverage, required_native_files
    from src.modules.bootstrap_arduino_sources import prepare_sources
    source_preparation = None
    if "frameworks" not in plan or "arduino" in plan["frameworks"]:
        def emit_source_preparation(stage, **details):
            report(stage, **details)
            if details.get("message"):
                log(str(details["message"]))
        with timed_stage(log, "Arduino source preparation"):
            source_preparation = prepare_sources(core, board_sources, emit=emit_source_preparation, jobs=jobs)
    report("refreshing", message="Checking Arduino declaration coverage against prepared definitions", progress=None)
    with timed_stage(log, "Arduino declaration coverage"):
        coverage = report_coverage(core, board_sources, plan=plan, platform_sources=platform_sources,
                                   board_manifests=board_manifests, log=log, source_preparation=source_preparation)
    files.add(REPORT)
    native_files, native_guards = required_native_files(core, coverage)
    files.update(native_files)
    guards = install_runtime_guard(core)
    guards.extend(["src/modules/zephyr_compat.py", "src/modules/zephyr_board_aliases.cmake", "src/modules/mbed_compat.py",
                   "src/modules/platformio_locks.py", "src/modules/board_index_targets.py",
                   "src/modules/bootstrap_package_recovery.py",
                   "src/modules/arduino_cli_support.py", "src/modules/arduino_board_selection.py",
                   "src/modules/bootstrap_board_coverage.py",
                   "src/modules/bootstrap_arduino_sources.py",
                   "main/core/arduino_backend.py", "main/core/arduino_inputs.py",
                   "main/core/compiled_cache.py"])
    guards.extend(native_guards)
    payload = {"schema": SCHEMA, "plan": plan_hash(plan), "host": sys.platform,
               "default_plan": plan_hash(load_plan()), "prepared_plan": plan,
               "architecture": host_platform.machine(), "files": sorted(files), "guards": guards,
               "native_files": native_files, "native_guards": native_guards,
               "board_manifests": board_manifests,
               "board_coverage": {"schema": 1, "path": REPORT, "total": coverage["total"],
                                  "ready_count": coverage["ready_count"],
                                  "unavailable_count": coverage["unavailable_count"], "sources": coverage["sources"]},
               "platform_sources": platform_sources,
               "exact_builder_targets": [{"platform": platform, "board": board, "framework": framework}
                                          for platform, board, framework in sorted(exact_builder_targets)],
               "unavailable_targets": [{"platform": platform, "board": board, "frameworks": frameworks}
                                       for (platform, board), frameworks in sorted(unavailable_targets.items())]}
    temporary = core / (MARKER + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(temporary, core / MARKER)
    log("Offline bootstrap package preparation complete. Workspace downloads are disabled.")


CATALOG_MARKER = ".mcu-catalog-ready.json"
# 2: Bootstrap also prepares the default boards' tools (DEFAULT_TARGETS), so
# installations made by the catalog-only stage run Bootstrap once more.
# 3: Bootstrap prepares every ESP32 board (FULL_COVERAGE_PLATFORMS), so earlier
# installations run Bootstrap once more and fetch the other chips' libraries.
CATALOG_SCHEMA = 3
# One common board per default platform. Bootstrap prepares exactly the
# packages its first compile would (target_packages.py, same per-target stamp),
# so these build without a download.
DEFAULT_TARGETS = {"atmelavr": "uno", "espressif8266": "nodemcuv2", "espressif32": "esp32dev"}
# Every board of these platforms that the framework supports is prepared too, so none of
# them downloads anything on first use. Boards share a few package sets (one Arduino
# library package per chip), so only the first board of each set downloads; the rest
# only record their stamp. ESP32 (9.0.0): 342 boards, 8 sets, about 420 MB more.
FULL_COVERAGE_PLATFORMS = ("espressif32",)
# After this many failed boards (a mirror is down), the rest are left to first use.
FULL_COVERAGE_FAILURES = 3


def _prepare_board(core, name, platform, board, framework, scratch, log, *, quiet=False, managers=None):
    """Prepare one board's tools and stamp; True when ready. Raises on failure."""
    from src.modules.target_packages import configuration_text, prepare as prepare_target, target_ready
    manifest = platform.board_config(board)
    title = manifest.get("name", board)
    protocol = str(manifest.get("upload.protocol", "") or "").strip()
    # A board picked from an Arduino index may carry no upload protocol of its own: its build
    # then uses the board's default, the same packages, so that stamp is written too.
    protocols = [protocol] + ([""] if protocol else [])
    pending = [item for item in protocols if not target_ready(core, name, board, framework, item)]
    if not pending:
        if not quiet:
            log(f"Board tools already prepared: {title}.")
        return True
    config = scratch / f"bootstrap-target-{board}.ini"
    try:
        for item in pending:
            extra = f"upload_protocol = {item}\n" if item else ""
            config.write_text(configuration_text(name, board, framework, extra), encoding="utf-8")
            if quiet or item != pending[0]:
                prepare_target(config, core, protocol=item, log=log, managers=managers)
            else:
                with timed_stage(log, f"board tools: {title}"):
                    prepare_target(config, core, protocol=item, log=log, managers=managers)
    finally:
        config.unlink(missing_ok=True)
    return True


def _boards_with(platform, framework):
    """Every board of an installed platform that supports ``framework``."""
    get_boards = getattr(platform, "get_boards", None)
    return sorted(board for board, manifest in get_boards().items()
                  if framework in list(manifest.get("frameworks") or [])) if callable(get_boards) else []


def prepare_every_board(core, name, platform, framework, scratch, log=print, managers=None):
    """Prepare every board of ``platform`` that supports ``framework``; (ready, total)."""
    boards = _boards_with(platform, framework)
    if not boards:
        return 0, 0
    title = getattr(platform, "title", name)
    log(f"Preparing tools for every {title} board ({len(boards)} boards)...")
    ready, failures = 0, []
    for board in boards:
        if len(failures) >= FULL_COVERAGE_FAILURES:
            break
        try:
            _prepare_board(core, name, platform, board, framework, scratch, log, quiet=True, managers=managers)
            ready += 1
        except Exception as error:  # Left to that board's first compile.
            failures.append(board)
            log(f"Board tools for {board} were not prepared ({error}); they download on its first compile.")
    left = len(boards) - ready
    if left:
        log(f"{title}: {ready} of {len(boards)} boards are ready; the other {left} prepare on first compile.")
    else:
        log(f"{title}: all {len(boards)} boards are ready without a download on first use.")
    return ready, len(boards)


def prepare_default_targets(core, plan, log=print):
    """Install the default boards' compilers, frameworks and uploaders during Bootstrap,
    and every board's for FULL_COVERAGE_PLATFORMS (all ESP32 boards).

    All of them are planned first and their packages fetched together, as the app's own board
    packs where those hold them. A board whose download fails is reported and left to its first
    compile, so a slow mirror never blocks the launch. Returns the default boards that are ready.
    """
    from platformio.package.manager.platform import PlatformPackageManager
    from platformio.package.manager.tool import ToolPackageManager
    from platformio.platform.factory import PlatformFactory
    from src.modules.board_packs import NotEnoughSpace
    from src.modules.target_packages import missing_for_boards
    core = Path(core)
    frameworks = list(plan.get("frameworks") or ["arduino"])
    framework = "arduino" if "arduino" in frameworks else frameworks[0]
    scratch = core / ".tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    platforms = PlatformPackageManager(str(core / "platforms"))
    tools = ToolPackageManager(str(core / "packages"))
    prepared, targets, missing = [], [], {}
    for name in plan["platforms"]:
        board = DEFAULT_TARGETS.get(name)
        package = platforms.get_package(name) if board or name in FULL_COVERAGE_PLATFORMS else None
        if package is None:
            continue
        try:
            platform = PlatformFactory.new(package)
        except Exception as error:
            log(f"Board tools for {name} were not prepared ({error}); they download on first compile.")
            continue
        targets.append((name, platform, board))
        boards = _boards_with(platform, framework) if name in FULL_COVERAGE_PLATFORMS else []
        try:
            missing.update(missing_for_boards(package, boards or [board], framework, tools, scratch))
        except Exception as error:  # Only the shared download is lost: each board still prepares itself.
            log(f"The {name} boards are prepared one by one ({error}).")
    try:
        with timed_stage(log, "board tool packages"):
            prefetch_package_archives(core, missing.values(), log=log, keep_offline=True)
    except NotEnoughSpace as error:
        log(f"Warning: {error} Free some space and start again; until then each board's tools download "
            "on its first compile.")
        return prepared
    tools.memcache_reset()
    for name, platform, board in targets:
        if board:
            try:
                _prepare_board(core, name, platform, board, framework, scratch, log, managers=(platforms, tools))
                prepared.append(board)
            except Exception as error:  # Left to that board's first compile.
                log(f"Board tools for {board} were not prepared ({error}); they download on its first compile.")
        if name in FULL_COVERAGE_PLATFORMS:
            with timed_stage(log, f"board tools: every {name} board"):
                prepare_every_board(core, name, platform, framework, scratch, log=log, managers=(platforms, tools))
    return prepared


def catalog_ready(core, plan=None):
    """Read-only gate for Bootstrap's quick mode: SCons, the board list, every ESP32 board's
    tools and the other default boards' tools.

    Other boards' compilers, frameworks and uploaders are prepared on their first
    compile (src/modules/target_packages.py). Offline Mode still requires ``ready``.
    """
    try:
        core = Path(core)
        data = json.loads((core / CATALOG_MARKER).read_text(encoding="utf-8"))
        if (data.get("schema") != CATALOG_SCHEMA or data.get("host") != sys.platform
                or data.get("architecture") != host_platform.machine()
                or data.get("plan") != plan_hash(plan or load_plan())):
            return False
        if not all((ROOT / item).is_file() for item in ASSETS):
            return False
        files = data.get("files")
        return (isinstance(files, list) and bool(files) and all((core / item).is_file() for item in files)
                and _store_metadata_readable(core))
    except (OSError, ValueError, KeyError, TypeError, UnicodeError, AttributeError, ImportError):
        return False


def prepare_catalog(core, plan=None, log=print):
    """Bootstrap's quick mode: SCons, platform definitions, the board list, plan libraries and the
    tools of the default boards and of every ESP32 board. Other boards' tools are prepared on their
    first compile, from the packs kept for them or a download.
    """
    from platformio.package.manager.library import LibraryPackageManager
    from platformio.package.manager.platform import PlatformPackageManager
    from platformio.platform.factory import PlatformFactory
    from src.modules import board_packs
    from src.modules.bootstrap_package_recovery import atomic_package_writes, recover_packages
    from src.modules.bootstrap_platformio import archive_paths, command, parallel_archive_writes
    from src.modules.bootstrap_seed import prepare_scons, scons_spec
    from src.modules.platformio_locks import package_locks
    # From its own module: Python 3.15's concurrent.futures exposes this as a lazy import.
    from concurrent.futures.thread import ThreadPoolExecutor
    import subprocess
    core = Path(os.path.abspath(core))
    plan = _validate_plan(plan) if plan is not None else load_plan()
    env = clean_bootstrap_environment()
    for name in ("PLATFORMIO_SETTING_ENABLE_TELEMETRY", "PLATFORMIO_DISABLE_UPGRADE_CHECK"):
        os.environ[name] = env[name]
    for name, value in {"CORE": core, "PACKAGES": core / "packages", "PLATFORMS": core / "platforms",
                        "GLOBALLIB": core / "lib", "CACHE": core / ".cache"}.items():
        os.environ[f"PLATFORMIO_{name}_DIR"] = str(value)
        env[f"PLATFORMIO_{name}_DIR"] = str(value)
    core.mkdir(parents=True, exist_ok=True)
    (core / CATALOG_MARKER).unlink(missing_ok=True)
    if not all((ROOT / item).is_file() for item in ASSETS):
        raise RuntimeError("Editor/terminal assets are missing from this application copy")
    files = set()
    with _bootstrap_http_timeouts(), package_locks(), parallel_archive_writes(), archive_paths(), \
            atomic_package_writes(core, log=log), ThreadPoolExecutor(1) as beside:
        with timed_stage(log, "package recovery scan"):
            recover_packages(core, log=log)
        board_packs.install(core, {"platforms": plan["platforms"], "packages": [scons_spec()]}, log=log)
        with timed_stage(log, "SCons preparation"):
            scons = prepare_scons(core, log=log)
        for item in ("package.json", ".piopm"):
            files.add(str((Path(scons.path) / item).relative_to(core)))
        platforms = PlatformPackageManager(str(core / "platforms"))
        unavailable_targets = {}
        for name in plan["platforms"]:
            with timed_stage(log, f"board definitions: {name}"):
                package = platforms.get_package(name) or platforms.install(name, skip_dependencies=True)
            platform = PlatformFactory.new(package)
            files.add(str((Path(package.path) / "platform.json").relative_to(core)))
            log(f"Board list ready: {platform.title} ({len(platform.get_boards())} boards).")
            for board, frameworks in _unavailable_frameworks(platform).items():
                unavailable_targets[(platform.name, board)] = frameworks
        # PlatformIO lists the boards from their definitions alone, so it works beside the downloads.
        listing = beside.submit(subprocess.run, command() + ["boards", "--json-output"], capture_output=True,
                                text=True, env=env, check=True, timeout=120,
                                creationflags=0x08000000 if sys.platform == "win32" else 0)
        libraries = LibraryPackageManager(str(core / "lib"))
        for spec in plan.get("libraries", []):
            with timed_stage(log, f"library: {spec}"):
                installed = libraries.get_package(spec) or libraries.install(spec)
            files.add(str((Path(installed.path) / ".piopm").relative_to(core)))
        prepare_default_targets(core, plan, log=log)
        with timed_stage(log, "board list"):
            catalog = listing.result()
    records = json.loads(catalog.stdout)
    if not isinstance(records, list):
        raise RuntimeError("PlatformIO returned an invalid board list")
    for record in records:
        unavailable = unavailable_targets.get((record.get("platform"), record.get("id")))
        if unavailable:
            declared = list(record.get("frameworks") or [])
            record["declared_frameworks"] = declared
            record["frameworks"] = [item for item in declared if item not in unavailable]
            record["unavailable_frameworks"] = unavailable
    (core / ".mcu-offline-catalog.json").write_text(json.dumps(records), encoding="utf-8")
    files.add(".mcu-offline-catalog.json")
    install_runtime_guard(core)
    payload = {"schema": CATALOG_SCHEMA, "host": sys.platform, "architecture": host_platform.machine(),
               "plan": plan_hash(plan), "files": sorted(files)}
    temporary = core / (CATALOG_MARKER + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(temporary, core / CATALOG_MARKER)
    log(f"Board list prepared ({len(records)} boards). Other boards' tools are added on their first compile.")


def board_store_ready(core, plan=None):
    """The launch gate: the complete preparation, or quick mode when Offline Mode is off."""
    if ready(core, plan):
        return True
    from src.modules.offline_mode import offline_enabled
    return not offline_enabled() and catalog_ready(core, plan)


def board_stage_arguments(core, plan_path=None):
    """How Bootstrap's board stage runs: complete only for Offline Mode or an explicit plan."""
    from src.modules.offline_mode import offline_enabled
    plan = load_plan(plan_path) if plan_path else None
    if ready(core, plan):
        # Existing package certificates need only a fresh declaration audit.
        return ["--coverage-only"]
    if plan_path or offline_enabled():
        return []
    return ["--catalog-only"]


def prepare_runtime(core, log=print):
    """Prepare the online runtime without exhaustive offline board/library packs."""
    from src.modules.ubuntu_release import require_supported_ubuntu
    require_supported_ubuntu()
    if os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME") or os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME"):
        raise RuntimeError("Runtime preparation belongs to Bootstrap, outside the workspace process")
    from src.modules.bootstrap_platformio import archive_paths
    from src.modules.bootstrap_package_recovery import atomic_package_writes, recover_packages
    from src.modules.bootstrap_seed import prepare_scons
    from src.modules.platformio_locks import package_locks
    core = Path(os.path.abspath(core))
    with _bootstrap_http_timeouts(), package_locks(), archive_paths(), atomic_package_writes(core):
        core.mkdir(parents=True, exist_ok=True)
        for name, directory in (("CORE", core), ("PACKAGES", core / "packages"),
                                ("PLATFORMS", core / "platforms"), ("GLOBALLIB", core / "lib")):
            os.environ[f"PLATFORMIO_{name}_DIR"] = str(directory)
        recover_packages(core, log=log)
        prepare_scons(core, log=log)
        install_runtime_guard(core)
    log("Online runtime prepared. Additional boards use explicit Bootstrap preparation when requested.")


def _print_line(text, _lock=threading.Lock()):
    """One whole line. print() writes the newline separately, so lines from two threads ran together."""
    with _lock:
        sys.stdout.write(f"{text}\n")
        sys.stdout.flush()


def main(argv=None):
    from src.modules.ubuntu_release import enforce_supported_ubuntu
    if not enforce_supported_ubuntu():
        return 1
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", required=True, type=Path)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--jobs", type=int, default=None, help="Number of parallel builder workers")
    parser.add_argument("--board-source", type=Path, action="append",
                        help="Arduino declaration source root; repeat for multiple roots")
    parser.add_argument("--coverage-only", action="store_true",
                        help="Prepare changed original Arduino targets and refresh coverage while reusing certified PlatformIO packages")
    parser.add_argument("--runtime-only", action="store_true",
                        help="Prepare only the online runtime, without exhaustive offline board/library packs")
    parser.add_argument("--catalog-only", action="store_true",
                        help="Prepare SCons, the board list and the default and ESP32 boards' tools; "
                             "other boards' tools are added on their first compile")
    parser.add_argument("--auto", action="store_true",
                        help="Choose the mode here, in the private runtime that can read the package store")
    args = parser.parse_args(argv)
    try:
        if args.auto:
            mode = board_stage_arguments(args.core, args.plan)
            args.coverage_only = "--coverage-only" in mode
            args.catalog_only = "--catalog-only" in mode
        if args.catalog_only:
            if args.coverage_only or args.runtime_only:
                raise ValueError("--catalog-only cannot be combined with another preparation mode")
            prepare_catalog(args.core, load_plan(args.plan) if args.plan else None, log=_print_line)
            return 0
        if args.runtime_only:
            if args.coverage_only or args.plan or args.board_source:
                raise ValueError("--runtime-only cannot be combined with an offline plan or coverage audit")
            prepare_runtime(args.core)
            return 0
        if any(not source.is_dir() for source in args.board_source or ()):
            raise ValueError("Every --board-source must name an existing Arduino board source directory")
        from src.modules.bootstrap_board_coverage import default_board_sources, retained_board_sources
        sources = retained_board_sources(args.core, [*default_board_sources(), *(args.board_source or ())])
        if args.coverage_only:
            refresh_board_coverage(args.core, sources, plan=load_plan(args.plan) if args.plan else None,
                                   log=_print_line, jobs=args.jobs)
        else:
            prepare(args.core, load_plan(args.plan), log=_print_line, jobs=args.jobs, board_sources=sources)
        return 0
    except Exception as exc:
        print(f"Offline bootstrap failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
