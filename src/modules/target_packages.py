#!/usr/bin/env python3
"""Prepare one selected board's build and upload tools the first time it is used.

Bootstrap prepares the private runtime, the board list, the default boards and every
ESP32 board. Any other board's compiler, framework and uploader are added the first
time that board is compiled, from the app's own board packs or a download, and only
the packages its PlatformIO platform requires for building and uploading it. Offline
Mode keeps Bootstrap's complete preparation instead.

This runs in its own process, outside the workspace's installed-only guard. It
reads the store as a build does and takes the store's writer lease only while
something is missing, so running builds finish first and new ones wait.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SCHEMA = 1
STAMPS = ".mcu-targets"


# Libraries a core package must still hold: one that lost them is downloaded again.
# shortcut: only ArduinoOTA (Wi-Fi uploads) is checked; add others here if they go missing too.
REQUIRED_LIBRARIES = {"framework-arduinoespressif32": ("ArduinoOTA",),
                      "framework-arduinoespressif8266": ("ArduinoOTA",)}


class MissingPackage(RuntimeError):
    pass


def missing_libraries(package_dir) -> list[str]:
    package_dir = Path(package_dir)
    return [name for name in REQUIRED_LIBRARIES.get(package_dir.name.split("@")[0], ())
            if not (package_dir / "libraries" / name).is_dir()]


def _key(platform, board, framework, protocol=""):
    frameworks = ",".join(part.strip() for part in str(framework or "").split(",") if part.strip())
    return [str(platform or "").strip(), str(board or "").strip(), frameworks, str(protocol or "").strip()]


def stamp_path(core, platform, board, framework, protocol="") -> Path:
    digest = hashlib.sha256(json.dumps(_key(platform, board, framework, protocol)).encode("utf-8")).hexdigest()
    return Path(core) / STAMPS / f"{digest[:32]}.json"


def target_ready(core, platform, board, framework, protocol="") -> bool:
    """A few stat calls before each build: was this exact target prepared, and is it intact?"""
    try:
        path = stamp_path(core, platform, board, framework, protocol)
        if path.stat().st_size > 256 * 1024:
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema") != SCHEMA or data.get("host") != sys.platform:
            return False
        if data.get("target") != _key(platform, board, framework, protocol):
            return False
        files = data.get("files")
        if not isinstance(files, list) or not files:
            return False
        core = Path(core)
        for item in files:
            relative = Path(str(item))
            if relative.is_absolute() or ".." in relative.parts or not (core / relative).is_file():
                return False
            if relative.parts[0] == "packages" and len(relative.parts) > 2 and missing_libraries(
                    core / "packages" / relative.parts[1]):
                return False
        manifest = core / str(data.get("platform_manifest") or "")
        return json.loads(manifest.read_text(encoding="utf-8")).get("version") == data.get("platform_version")
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def configuration_text(platform, board, framework, extra="", env_name="mcu_env") -> str:
    """The build's own target lines, so upload protocol choices select the same uploader."""
    return (f"[platformio]\ndefault_envs = {env_name}\n\n[env:{env_name}]\n"
            f"platform = {platform}\nboard = {board}\nframework = {framework}\n{extra}")


def _relative(path, core) -> str:
    return Path(os.path.abspath(path)).relative_to(Path(os.path.abspath(core))).as_posix()


def _requirements(platform, env_name="mcu_env") -> list:
    """(name, spec) of every package that building and uploading the configured target needs."""
    from platformio.dependencies import get_core_dependencies
    from platformio.package.meta import PackageSpec
    # Dependency selection only: never platform.run(), never -t upload.
    platform.configure_project_packages(env_name, ["upload"])
    return [("tool-scons", PackageSpec(owner="platformio", name="tool-scons",
                                       requirements=get_core_dependencies()["tool-scons"]))] + [
        (name, platform.get_package_spec(name))
        for name, options in platform.packages.items() if not options.get("optional")]


def missing_for_boards(package, boards, framework, tools, scratch) -> dict:
    """What these boards of one installed platform still lack, each package once: ``{name: spec}``.

    PlatformIO's own platform code chooses for every board, so one pass finds all of it and
    Bootstrap downloads it together instead of board by board.
    """
    from platformio import app
    from platformio.platform.factory import PlatformFactory
    from platformio.project.config import ProjectConfig
    missing, chooser = {}, PlatformFactory.new(package)
    for board in boards:
        config = Path(scratch) / f"bootstrap-plan-{board}.ini"
        # Builds name the board's own upload protocol, and a named one can need one more package.
        protocol = str(chooser.board_config(board).get("upload.protocol", "") or "").strip()
        config.write_text(configuration_text(package.metadata.name, board, framework, f"upload_protocol = {protocol}\n"
                                             if protocol else ""), encoding="utf-8")
        try:
            app.set_session_var("custom_project_conf", str(config))
            ProjectConfig.get_instance(str(config))
            platform = PlatformFactory.new(package)
            platform.project_env = "mcu_env"
            for _name, spec in _requirements(platform):
                if spec.humanize() not in missing and tools.get_package(spec) is None:
                    missing[spec.humanize()] = spec
        finally:
            config.unlink(missing_ok=True)
    return missing


def prepare(config_path, core, *, env_name="mcu_env", protocol="", log=print, install=True, managers=None) -> dict:
    """Install the selected target's required packages; never builds, uploads or opens a port.

    ``managers`` are the caller's own platform and tool managers: a pass over hundreds of boards
    then reads the installed packages once, not once per board."""
    from platformio import app
    from platformio.package.manager.platform import PlatformPackageManager
    from platformio.package.manager.tool import ToolPackageManager
    from platformio.package.meta import PackageSpec
    from platformio.platform.factory import PlatformFactory
    from platformio.project.config import ProjectConfig
    from src.modules.offline_bootstrap import prefetch_package_archives

    core = Path(os.path.abspath(core))
    app.set_session_var("custom_project_conf", str(config_path))
    config = ProjectConfig.get_instance(str(config_path))
    section = f"env:{env_name}"
    board = config.get(section, "board")
    framework = ",".join(config.get(section, "framework") or [])
    platform_spec = PackageSpec(config.get(section, "platform"))
    platforms, tools = managers or (PlatformPackageManager(str(core / "platforms")),
                                    ToolPackageManager(str(core / "packages")))
    changed = False
    package = platforms.get_package(platform_spec)
    if package is None:
        if not install:
            raise MissingPackage(f"Board platform {platform_spec.humanize()} is not installed")
        log(f"Downloading the {platform_spec.humanize()} board platform...")
        # Only the platform definition: its packages are chosen for this board below.
        package = platforms.install(platform_spec, skip_dependencies=True)
        if package is None:
            raise RuntimeError(f"PlatformIO did not install {platform_spec.humanize()}")
        changed = True
    platform = PlatformFactory.new(package)
    platform.project_env = env_name
    platform.ensure_engine_compatible()
    board_config = platform.board_config(board)  # Raises for a board this platform does not define.
    requirements = _requirements(platform, env_name)
    damaged = [(name, tools.get_package(spec)) for name, spec in requirements]
    damaged = [(name, item) for name, item in damaged if item is not None and missing_libraries(item.path)]
    if damaged and not install:
        raise MissingPackage("Damaged " + ", ".join(name for name, _ in damaged))
    for name, item in damaged:
        log(f"{name} is missing {', '.join(missing_libraries(item.path))}; downloading it again...")
        tools.uninstall(item, skip_dependencies=True)
        changed = True
    missing = [(name, spec) for name, spec in requirements if tools.get_package(spec) is None]
    if missing and not install:
        raise MissingPackage("Missing " + ", ".join(name for name, _ in missing))
    if missing:
        names = ", ".join(name for name, _ in missing)
        log(f"{board_config.get('name', board)} needs {len(missing)} tool package(s): {names}")
        prefetch_package_archives(core, [spec for _, spec in missing], log=log)
        tools.memcache_reset()  # A board pack may have installed some of them already.
        for name, spec in missing:
            log(f"Installing {spec.humanize()}...")
            if tools.install(spec) is None:
                raise RuntimeError(f"PlatformIO did not install {spec.humanize()}")
        tools.memcache_reset()
        changed = True
    files = [_relative(Path(package.path) / "platform.json", core),
             _relative(Path(package.path) / "boards" / f"{board}.json", core)]
    for name, spec in requirements:
        installed = tools.get_package(spec)
        if installed is None:
            raise RuntimeError(f"{board} is still missing {name} after preparation")
        for item in ("package.json", ".piopm"):
            if (Path(installed.path) / item).is_file():
                files.append(_relative(Path(installed.path) / item, core))
    platform_manifest = _relative(Path(package.path) / "platform.json", core)
    stamp = stamp_path(core, config.get(section, "platform"), board, framework, protocol)
    stamp.parent.mkdir(parents=True, exist_ok=True)
    temporary = stamp.with_suffix(".tmp")
    temporary.write_text(json.dumps({
        "schema": SCHEMA, "host": sys.platform,
        "target": _key(config.get(section, "platform"), board, framework, protocol),
        "platform_manifest": platform_manifest, "platform_version": str(package.metadata.version),
        "files": sorted(set(files)),
    }, indent=2), encoding="utf-8")
    os.replace(temporary, stamp)
    return {"changed": changed, "board": board, "framework": framework,
            "packages": [name for name, _ in requirements]}


def _environment(core: Path) -> None:
    for name, value in {"CORE": core, "PACKAGES": core / "packages", "PLATFORMS": core / "platforms",
                        "GLOBALLIB": core / "lib", "CACHE": core / ".cache"}.items():
        os.environ[f"PLATFORMIO_{name}_DIR"] = str(value)
    for name in ("PLATFORMIO_NO_TELEMETRY", "PLATFORMIO_DISABLE_UPGRADE_CHECK", "PLATFORMIO_DISABLE_PROMPTS"):
        os.environ[name] = "1"
    os.environ["PLATFORMIO_SETTING_ENABLE_TELEMETRY"] = "false"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--env", default="mcu_env")
    parser.add_argument("--protocol", default="")
    parser.add_argument("--events-root", type=Path)
    args = parser.parse_args(argv)
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") or os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME"):
        print("Board tool preparation runs in its own process, outside the workspace.", file=sys.stderr)
        return 2
    core = Path(os.path.abspath(args.core))
    try:
        core.mkdir(parents=True, exist_ok=True)
        _environment(core)
        from src.modules.bootstrap_package_recovery import atomic_package_writes
        from src.modules.bootstrap_platformio import archive_paths, parallel_archive_writes
        from src.modules.offline_bootstrap import _bootstrap_http_timeouts
        from src.modules.package_jobs import package_store_lease
        from src.modules.platformio_locks import package_locks
        root = args.events_root
        report = None
        # A prepared target is a reader, like a build: no waiting on other windows.
        with package_store_lease(core, wait=True, root=root):
            try:
                report = prepare(args.config, core, env_name=args.env, protocol=args.protocol, install=False)
            except MissingPackage:
                report = None
        if report is None:
            with package_store_lease(core, "prepare", wait=True, root=root,
                                     on_wait=lambda: print("Waiting for other builds to finish before adding tools...",
                                                           flush=True)):
                with _bootstrap_http_timeouts(), package_locks(), parallel_archive_writes(), archive_paths(), \
                        atomic_package_writes(core):
                    report = prepare(args.config, core, env_name=args.env, protocol=args.protocol,
                                     log=lambda text: print(text, flush=True))
        print(("Board tools are ready." if report["changed"] else "Board tools were already prepared."), flush=True)
        return 0
    except Exception as exc:  # Reported to the build console; nothing is half-published.
        print(f"Board tool preparation failed: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
