#!/usr/bin/env python3
"""Create/repair the native Linux environment without changing system Python."""
from __future__ import annotations
import argparse
import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_DIR = ROOT / ".venv-linux"
sys.path.insert(0, str(ROOT))
# The Bootstrap window (direct/ubuntu/bootstrap_view.py) reads these headings.
STAGE_TITLES = ("System prerequisites", "Private Python environment", "Python packages",
                "Runtime check", "Arduino CLI", "OpenCode AI Assistant", "Board toolchains",
                "Finishing setup")


def announce(title: str) -> None:
    text = f"── [{STAGE_TITLES.index(title) + 1}/{len(STAGE_TITLES)}] {title} ──"
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        print(f"-- [{STAGE_TITLES.index(title) + 1}/{len(STAGE_TITLES)}] {title} --", flush=True)


def clean_native_bootstrap_environment() -> dict[str, str]:
    """Keep proxy/certificate/PATH choices while forcing private pip destinations."""
    from src.modules.offline_bootstrap import clean_bootstrap_environment
    env = clean_bootstrap_environment()
    for name in ("PIP_TARGET", "PIP_PREFIX", "PIP_ROOT", "PIP_USER",
                 "PYTHONEXEPATH", "PIO_PYTHON_EXE", "PLATFORMIO_PYTHON_EXE", "PLATFORMIO_PENV_DIR"):
        env.pop(name, None)
    # A user pip.conf can otherwise redirect venv installs with target/prefix.
    # Environment proxy, index and certificate settings remain available.
    env["PIP_CONFIG_FILE"] = os.devnull
    env["PYTHONNOUSERSITE"] = "1"
    return env


def prepare_environment_directory(directory: Path) -> None:
    """Repair only interpreter links inside the owned native venv; never clear it."""
    name = directory.name
    if directory.is_symlink():
        raise RuntimeError(f"{name} must be a local directory, not a symbolic link.")
    if not directory.exists():
        return
    if not directory.is_dir():
        raise RuntimeError(f"{name} is not a directory. Preserve it and choose a writable application folder.")
    if any(directory.iterdir()) and not (directory / "pyvenv.cfg").is_file():
        raise RuntimeError(f"{name} contains unrecognized files without pyvenv.cfg. "
                           "Move that directory aside before Bootstrap; it will not be deleted.")
    if (directory / "pyvenv.cfg").is_symlink():
        raise RuntimeError(f"{name}/pyvenv.cfg must be a local file, not a symbolic link.")
    for folder in ("bin", "lib", "include", f"lib/python3.{sys.version_info[1]}",
                   f"lib/python3.{sys.version_info[1]}/site-packages"):
        if (directory / folder).is_symlink():
            raise RuntimeError(f"{name}/{folder} must be a local directory. "
                               "Move the linked environment aside before Bootstrap.")
    # Standard venv's lib64 alias is safe only when it stays in this venv.
    alias = directory / "lib64"
    if alias.is_symlink() and alias.resolve() != (directory / "lib").resolve():
        raise RuntimeError(f"{name}/lib64 points outside this environment. "
                           "Move the linked environment aside before Bootstrap.")
    base = Path(sys._base_executable).resolve()
    bin_dir = directory / "bin"
    # EnvBuilder leaves existing symlinks untouched. Copied or moved checkouts
    # can therefore retain dead interpreter links or a different Python ABI.
    names = {"python", "python3", f"python3.{sys.version_info[1]}", Path(sys._base_executable).name}
    for name in names:
        candidate = bin_dir / name
        if candidate.is_symlink() and candidate.resolve() != base:
            candidate.unlink()


def validate_runtime(python: Path, preflight: str, *, env) -> None:
    """Run the runtime check; pip trusts Qt's metadata, so damaged Qt files get one forced reinstall."""
    check = [str(python), "-c", preflight]
    try:
        subprocess.run(check, check=True, env=env, cwd=ROOT)
        return
    except subprocess.CalledProcessError:
        pass  # Reinstall the installed Qt below, then check once more.
    version = subprocess.run([str(python), "-c", "from importlib.metadata import version; print(version('PySide6'))"],
                             capture_output=True, text=True, env=env, cwd=ROOT).stdout.strip()
    if version:
        print(f"Reinstalling PySide6 {version}, whose files failed the runtime check...", flush=True)
        subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-user",
                        "--force-reinstall", "--no-deps", "--only-binary=:all:",
                        *(f"{name}=={version}" for name in ("PySide6", "PySide6-Essentials", "PySide6-Addons", "shiboken6"))],
                       env=env, cwd=ROOT)
    # The check's own error explains a failure better than the reinstall's (e.g. offline).
    subprocess.run(check, check=True, env=env, cwd=ROOT)


def main(argv=None) -> int:
    from src.modules.ubuntu_release import enforce_supported_ubuntu
    if not enforce_supported_ubuntu():
        return 1
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launch", action="store_true")
    parser.add_argument("--project", help="Sketch folder to open after setup")
    parser.add_argument("--new-window", action="store_true")
    parser.add_argument("--plan", type=Path, help="Offline board/library package plan")
    parser.add_argument("--board-source", type=Path, action="append",
                        help="Arduino declaration source root; repeat for multiple roots")
    parser.add_argument("--window-only", action="store_true",
                        help="Prepare only what the Bootstrap window needs (first desktop run)")
    args = parser.parse_args(argv)
    if not sys.platform.startswith("linux"):
        print("This setup is for native Linux. Use direct/windows/run.vbs on Windows.", file=sys.stderr)
        return 1
    if sys.version_info < (3, 10):
        print("Python 3.10 or newer is required.", file=sys.stderr)
        return 1
    from src.modules.runtime_resources import enforce_minimum_cpu_requirement
    if not enforce_minimum_cpu_requirement():
        return 1
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("Run setup as your normal desktop account, without sudo.", file=sys.stderr)
        return 1
    from src.modules.platform_runtime import native_platformio_dir
    from src.modules.ubuntu_release import linux_label, package_manager
    label = linux_label()
    env = clean_native_bootstrap_environment()
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") or os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME"):
        # A terminal inside the app can inherit its conditional Python guard.
        # Relaunch bootstrap before running installers in that interpreter.
        return subprocess.call([sys.executable, "-B", str(Path(__file__).resolve()),
                                *(sys.argv[1:] if argv is None else argv)], env=env, cwd=ROOT)
    stage = f"{label} prerequisites"
    try:
        announce("System prerequisites")
        from direct.ubuntu.system_setup import ensure_system_dependencies
        ensure_system_dependencies(require_display=args.launch, env=env)
        try:
            from direct.ubuntu.system_setup import ensure_serial_access
            ensure_serial_access(env=env)
        except Exception as error:  # Uploads explain the manual step; setup goes on.
            print(f"Could not check USB serial access: {error}", flush=True)
        stage = "persistent Ubuntu installation"
        from direct.ubuntu.user_install import persistent_setup_root, register_completed_installation
        installed = persistent_setup_root(ROOT)
        if installed != ROOT:
            forwarded = ["--launch"] if args.launch else []
            if args.window_only:
                forwarded.append("--window-only")
            if args.project:
                forwarded += ["--project", str(Path(args.project).absolute())]
            if args.new_window:
                forwarded.append("--new-window")
            if args.plan:
                forwarded += ["--plan", str(args.plan.absolute())]
            for source in args.board_source or ():
                forwarded += ["--board-source", str(source.absolute())]
            return subprocess.call([sys.executable, "-B", str(installed / "direct/ubuntu/setup.py"),
                                    *forwarded], cwd=installed, env=env)
        from src.modules.ubuntu_architecture import host_architecture
        from direct.ubuntu.runtime_architecture import (needs_architecture_repair,
                                                       private_site_packages,
                                                       record_runtime_architecture)
        architecture = host_architecture()
        stage = "private Python environment"
        announce("Private Python environment")
        # Never clear a repaired environment or install into system Python.
        prepare_environment_directory(ENV_DIR)
        venv.EnvBuilder(with_pip=True, symlinks=True).create(ENV_DIR)
        python = ENV_DIR / "bin/python"
        if args.window_only:
            # Just the window's Qt, from the same PySide6 release line as the full runtime;
            # the complete setup then runs inside the Bootstrap window.
            stage = "Python dependencies"
            print("Downloading the setup window's Qt (about 100 MB)...", flush=True)
            subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-user",
                            "--prefer-binary", "--only-binary=PySide6-Essentials,shiboken6",
                            "-r", str(ROOT / "direct/ubuntu/requirements-window.txt")],
                           check=True, env=env, cwd=ROOT)
            print("The setup window is ready.", flush=True)
            return 0
        force_reinstall = needs_architecture_repair(ENV_DIR, architecture)
        if architecture == "arm64":
            from direct.ubuntu.arm_qt5 import install_bridge
            install_bridge(private_site_packages(ENV_DIR))
        stage = "Python dependencies"
        announce("Python packages")
        reinstall = ["--force-reinstall"] if force_reinstall else []
        if force_reinstall:
            print("This private runtime contains packages for another CPU architecture; replacing native wheels.", flush=True)
        subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                        "--no-user", "--prefer-binary", "--only-binary=PySide6,PySide6-Essentials,PySide6-Addons,shiboken6,PyQt5,PyQt5-Qt5,QScintilla",
                        *reinstall,
                        "-r", str(ROOT / "direct/ubuntu/requirements.txt")], check=True, env=env, cwd=ROOT)
        record_runtime_architecture(ENV_DIR, architecture)
        stage = "native runtime validation"
        announce("Runtime check")
        validate_runtime(python, "from direct.ubuntu.preflight import runtime_preflight; runtime_preflight()", env=env)
        # The first start's choice: a MicroPython-only installation downloads no Arduino
        # tools (Settings → Standard Arduino setup adds them later).
        from src.modules.setup_purpose import wants_arduino
        arduino = wants_arduino()
        if arduino:
            stage = "native Arduino CLI"
            announce("Arduino CLI")
            from direct.ubuntu.arduino_cli import ensure_arduino_cli
            ensure_arduino_cli(env=env)
        stage = "OpenCode AI Assistant"
        announce("OpenCode AI Assistant")
        from direct.ubuntu.opencode_setup import ensure_opencode_cli
        ensure_opencode_cli(env=env)
        from src.modules.opencode_repair import set_aside_unusable_databases
        for moved in set_aside_unusable_databases():
            print(f"OpenCode could not open its session database; it was set aside as {moved}.", flush=True)
        core = native_platformio_dir(ROOT)
        command = [str(python), "-B", str(ROOT / "src/modules/offline_bootstrap.py"),
                   "--core", str(core)]
        from src.modules.offline_mode import finish_bootstrap
        # Native Ubuntu cannot reuse Windows toolchains. Prepare the configured
        # common board packs in online mode too; SCons alone cannot resolve or
        # compile a retained Arduino board selection such as ESP32 Dev Module.
        if args.plan:
            command += ["--plan", str(args.plan)]
        for source in args.board_source or ():
            command += ["--board-source", str(source)]
        # Quick mode unless Offline Mode or an explicit plan asks for every toolchain:
        # each board's tools then download on its first compile. The private runtime
        # chooses, because only it can read the package store (system Python lacks PlatformIO).
        command += ["--auto"]
        from src.modules.package_jobs import package_store_lease
        if arduino:
            stage = "native board toolchains"
            announce("Board toolchains")
            with package_store_lease(core, mode="prepare", wait=True,
                                     on_wait=lambda: print("Waiting for active builds or board preparation before repairing toolchains...")):
                subprocess.run(command, check=True, env=env, cwd=ROOT)
                finish_bootstrap(core)
        announce("Finishing setup")
        if arduino:
            from src.modules.default_board_folders import prepare_default_board_folders
            prepare_default_board_folders(python, env=env)
        else:
            print("Standard Arduino tools were not downloaded (MicroPython only). "
                  "Add them later in Settings → Standard Arduino setup.", flush=True)
        # Ubuntu, Linux Mint and Fedora all list MCU Flasher in their app menus.
        stage = "Applications registration"
        register_completed_installation(ROOT)
        print(f"{label} runtime ready. Launch with: bash direct/ubuntu/run.sh")
        if args.launch:
            command = [str(python), str(ROOT / "mcu_flash_gui.py")]
            if args.project:
                command += ["--project", args.project]
            if args.new_window:
                command += ["--new-window"]
            return subprocess.call(command, cwd=ROOT, env=env)
        return 0
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        recovery = {
            f"{label} prerequisites": "",
            "private Python environment": ("Reinstall python3, then rerun Bootstrap." if package_manager() == "dnf" else
                                           "Install python3-venv (or the matching python3.X-venv for a custom interpreter), then rerun Bootstrap."),
            "Python dependencies": f"Check network access and available disk space, then rerun Bootstrap. Use 64-bit {label} Python 3.10 or newer on amd64/ARM64; ARM64's Qt5 viewer uses {label}'s native PyQt5 and QScintilla packages.",
            "native runtime validation": f"Read the dependency error above, install its {label} prerequisites, then rerun Bootstrap.",
            "native Arduino CLI": "Check network access and the native CLI error above, then rerun Bootstrap; existing files are preserved.",
            "OpenCode AI Assistant": "Check network access and the native CLI error above, then rerun Bootstrap; existing files are preserved.",
            "native board toolchains": "Check the toolchain output above and network access, then rerun Bootstrap; prepared packages are preserved.",
        }
        print(f"{label} Bootstrap failed during {stage}: {exc}\n{recovery.get(stage, 'Existing files are preserved. Correct the error and rerun Bootstrap.')}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
