#!/usr/bin/env python3
"""Read-only native Linux dependency checks; never install packages or open a GUI."""
from __future__ import annotations

from importlib import metadata

import argparse
import ctypes
import ctypes.util
import importlib.util
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.modules.ubuntu_release import linux_label, package_manager, require_supported_ubuntu
from src.modules.ubuntu_architecture import elf_matches_host, host_architecture
from direct.ubuntu import fedora_packages

# Ubuntu package names are kept beside their SONAMEs so a first-run failure
# explains the actual missing dependency instead of Qt's generic xcb warning.
SYSTEM_LIBRARIES = (
    ("EGL", "libegl1"), ("GL", "libgl1"), ("nss3", "libnss3"),
    ("nspr4", "libnspr4"), ("gbm", "libgbm1"), ("xcb-dri3", "libxcb-dri3-0"),
    ("X11", "libx11-6"), ("X11-xcb", "libx11-xcb1"), ("Xext", "libxext6"),
    ("Xcomposite", "libxcomposite1"), ("Xdamage", "libxdamage1"),
    ("Xfixes", "libxfixes3"), ("Xrandr", "libxrandr2"), ("Xrender", "libxrender1"),
    ("Xtst", "libxtst6"), ("xkbfile", "libxkbfile1"), ("xkbcommon", "libxkbcommon0"),
    ("dbus-1", "libdbus-1-3"), ("fontconfig", "libfontconfig1"), ("freetype", "libfreetype6"),
    ("glib-2.0", "libglib2.0-0t64"), ("xcb", "libxcb1"),
    ("gssapi_krb5", "libgssapi-krb5-2"),  # QtNetwork links it, and a minimal install lacks it.
    ("asound", "libasound2t64"), ("xcb-cursor", "libxcb-cursor0"),
    ("xkbcommon-x11", "libxkbcommon-x11-0"), ("xcb-icccm", "libxcb-icccm4"),
    ("xcb-image", "libxcb-image0"), ("xcb-keysyms", "libxcb-keysyms1"),
    ("xcb-render-util", "libxcb-render-util0"), ("xcb-xinerama", "libxcb-xinerama0"),
    ("xcb-xkb", "libxcb-xkb1"), ("xcb-shape", "libxcb-shape0"),
    ("xcb-randr", "libxcb-randr0"), ("xcb-sync", "libxcb-sync1"),
    ("xcb-shm", "libxcb-shm0"), ("xcb-xfixes", "libxcb-xfixes0"),
    ("xcb-render", "libxcb-render0"), ("xcb-util", "libxcb-util1"),
    ("usb-1.0", "libusb-1.0-0"), ("udev", "libudev1"),
    ("wayland-client", "libwayland-client0"), ("wayland-cursor", "libwayland-cursor0"),  # Qt's window on a Wayland desktop
    ("wayland-egl", "libwayland-egl1"),
    ("pulse", "libpulse0"),  # Qt Multimedia links it, which has the camera of the Simulator's camera boards
)
# Qt's ARM64 wheels link these against Ubuntu instead of bundling them. This
# list comes from the PySide6 6.12.0 / WebEngine 6.12.0.140 ELF dependency closure
# (workspace and xcb); keep amd64's existing prerequisites intact.
ARM_SYSTEM_LIBRARIES = (
    ("opus", "libopus0"), ("lcms2", "liblcms2-2"),
    ("minizip", "libminizip1t64"), ("snappy", "libsnappy1v5"),
    ("webp", "libwebp7"), ("webpdemux", "libwebpdemux2"), ("webpmux", "libwebpmux3"),
    ("brotlidec", "libbrotli1"), ("zstd", "libzstd1"), ("z", "zlib1g"),
    ("expat", "libexpat1"), ("ICE", "libice6"), ("SM", "libsm6"),
)
SYSTEM_TOOLS = (("bash", "bash"), ("git", "git"), ("make", "build-essential"),
                ("gcc", "build-essential"), ("g++", "build-essential"),
                ("xdg-open", "xdg-utils"), ("ldd", "libc-bin"), ("rg", "ripgrep"),
                ("secret-tool", "libsecret-tools"),
                ("gnome-keyring-daemon", "gnome-keyring"))
CLIPBOARD_PACKAGES = ("xclip", "wl-clipboard")


def _uses_dnf() -> bool:
    return package_manager() == "dnf"


def system_libraries(architecture: str | None = None) -> tuple[tuple[str, str], ...]:
    """Return only this CPU's library prerequisites for this distribution, without loading Qt."""
    arm = (architecture or host_architecture()) == "arm64"
    if _uses_dnf():
        return fedora_packages.SYSTEM_LIBRARIES + (fedora_packages.ARM_SYSTEM_LIBRARIES if arm else ())
    return SYSTEM_LIBRARIES + (ARM_SYSTEM_LIBRARIES if arm else ())


def system_tools() -> tuple[tuple[str, str], ...]:
    return fedora_packages.SYSTEM_TOOLS if _uses_dnf() else SYSTEM_TOOLS


def normalize_packages(packages) -> tuple[str, ...]:
    require_supported_ubuntu()
    renamed = {} if _uses_dnf() else {"libasound2": "libasound2t64", "libglib2.0-0": "libglib2.0-0t64"}
    return tuple(dict.fromkeys(renamed.get(item, item) for item in packages))


class MissingSystemDependencies(RuntimeError):
    """Known distribution packages needed by Bootstrap, separate from fatal host errors."""

    def __init__(self, packages):
        self.packages = normalize_packages(packages)
        label = linux_label()
        super().__init__(f"{label} system dependencies are missing: " + ", ".join(self.packages) +
                         f"\nLaunch MCU Flasher normally to install them through {label} Bootstrap."
                         "\nManual alternative:\n" + system_install_command(self.packages))


def system_install_command(packages=None) -> str:
    """Return a manual recovery command; checks never execute it."""
    arm = host_architecture() == "arm64"
    if _uses_dnf():
        if not packages:
            packages = [fedora_packages.VENV_PACKAGE, *(package for _, package in fedora_packages.SYSTEM_TOOLS),
                        *fedora_packages.CLIPBOARD_PACKAGES, *(package for _, package in system_libraries()),
                        *(fedora_packages.ARM_QT5_PACKAGES if arm else ())]
        return "sudo dnf install " + " ".join(normalize_packages(packages))
    if not packages:
        packages = ["python3-venv", "build-essential", "git", "xdg-utils", "ripgrep", "libsecret-tools", "gnome-keyring", *CLIPBOARD_PACKAGES,
                    *(package for _, package in system_libraries())]
        if arm:
            from direct.ubuntu.arm_qt5 import SYSTEM_PACKAGES
            packages.extend(SYSTEM_PACKAGES)
    return "sudo apt install " + " ".join(normalize_packages(packages))


def host_preflight(*, require_display=False) -> None:
    require_supported_ubuntu()
    if not sys.platform.startswith("linux"):
        raise RuntimeError("This launcher requires native Linux. Use MCU_Flasher.exe on Windows.")
    label = linux_label()
    fedora = _uses_dnf()
    venv_package = fedora_packages.VENV_PACKAGE if fedora else "python3-venv"
    if sys.version_info < (3, 10):
        raise RuntimeError(f"Python 3.10 or newer is required. Install {label}'s "
                           + ("python3." if fedora else "python3 and python3-venv."))
    architecture = host_architecture(os.uname().machine)
    if struct.calcsize("P") != 8:
        raise RuntimeError(f"MCU Flasher requires a 64-bit {label} Python interpreter (amd64 or ARM64).")
    if require_display and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise RuntimeError(f"Open MCU Flasher from your {label} desktop session. No DISPLAY or WAYLAND_DISPLAY is available.")
    missing = []
    if architecture == "arm64":
        from direct.ubuntu.arm_qt5 import missing_system_packages
        missing.extend(missing_system_packages(fedora=fedora))
    if importlib.util.find_spec("ensurepip") is None:
        missing.append(venv_package)
    for executable, package in system_tools():
        if not shutil.which(executable):
            missing.append(package)
    # Prepare both desktop backends so switching between X11 and Wayland does
    # not silently disable the assistant's native clipboard integration.
    if not (shutil.which("xclip") or shutil.which("xsel")):
        missing.append("xclip")
    if not (shutil.which("wl-copy") and shutil.which("wl-paste")):
        missing.append("wl-clipboard")
    for name, package in system_libraries(architecture):
        try:
            library = ctypes.util.find_library(name)
            if not library:
                raise OSError(f"{name} was not found")
            ctypes.CDLL(library)
        except OSError:
            missing.append(package)
    if missing:
        raise MissingSystemDependencies(missing)


def _check_linked_libraries(paths) -> None:
    failures = []
    for path in paths:
        if not path.is_file():
            raise RuntimeError(f"A Qt runtime file is missing: {path}. Rerun {linux_label()} Bootstrap.")
        result = subprocess.run(["ldd", str(path)], capture_output=True, text=True, timeout=15, check=False)
        missing = [line.strip() for line in result.stdout.splitlines() if "not found" in line]
        if result.returncode or missing:
            detail = "; ".join(missing) or result.stderr.strip() or f"ldd returned {result.returncode}"
            failures.append(f"{path.name}: {detail}")
    if failures:
        raise RuntimeError("Qt native dependencies are unavailable:\n" + "\n".join(failures) + "\n"
                           f"Install the {linux_label()} desktop prerequisites:\n" + system_install_command())


def _check_qt_runtime_files(qt_root: Path, architecture: str, *, lite=False) -> None:
    """Validate native CPU and all linked dependencies before importing Qt."""
    paths = (qt_root / "lib/libQt6Core.so.6", qt_root / "plugins/platforms/libqxcb.so")
    if not lite:
        paths += (qt_root / "lib/libQt6WebEngineCore.so.6", qt_root / "libexec/QtWebEngineProcess")
    # Verify every target before letting ldd inspect any one of them. A copied
    # runtime must never reach native loading or a host loader for a foreign CPU.
    for native in paths:
        if not native.is_file():
            raise RuntimeError(f"A Qt runtime file is missing: {native}. Rerun {linux_label()} Bootstrap.")
        if not elf_matches_host(native, architecture):
            raise RuntimeError(f"{linux_label()}'s Qt runtime was copied from another CPU architecture. "
                               "Setup prepares one for this computer when MCU Flasher opens.")
    _check_linked_libraries(paths)


def bootstrap_ready(core) -> bool:
    """A native launch needs native CLI tools, SCons and the board list.

    Board toolchains are prepared per board on first compile; Offline Mode still
    requires Bootstrap's complete certificate (``board_store_ready``).
    """
    from main.platforms.ubuntu_arduino import find_arduino_cli
    from main.platforms.ubuntu_opencode import find_opencode_cli
    from src.modules.offline_bootstrap import board_store_ready
    from src.modules.offline_mode import offline_enabled, startup_ready
    from src.modules.setup_purpose import wants_arduino
    if not wants_arduino() and not offline_enabled():
        return bool(find_opencode_cli())  # MicroPython only: no Arduino tools by choice.
    # Old online installations only have SCons and no board list.
    # Let the launcher repair those before showing an unusable board selector.
    return bool(find_arduino_cli() and find_opencode_cli() and board_store_ready(core) and startup_ready(core))


def lite_bootstrap_ready(core) -> bool:
    from src.modules.offline_bootstrap import board_store_ready
    from src.modules.offline_mode import offline_enabled, startup_ready
    from src.modules.setup_purpose import wants_arduino
    if not wants_arduino() and not offline_enabled():
        return True
    return bool(board_store_ready(core) and startup_ready(core))


def check_qt_python_compatibility() -> None:
    """Reject affected Linux wheels using metadata, before any native Qt import."""
    if not sys.platform.startswith("linux") or sys.version_info >= (3, 12):
        return
    try:
        version = metadata.version("PySide6")
        parts = version.split(".", 2)
        release = int(parts[0]), int(parts[1])
    except (metadata.PackageNotFoundError, ValueError, IndexError) as exc:
        raise RuntimeError(f"The {linux_label()} Qt runtime version cannot be validated. "
                           "Setup repairs this when MCU Flasher opens.") from exc
    if release >= (6, 12):
        raise RuntimeError(f"PySide6 {version} is incompatible with {linux_label()} Python "
                           f"{sys.version_info[0]}.{sys.version_info[1]}. "
                           "This Linux wheel can crash while rendering. "
                           "Setup installs PySide6 below 6.12 when MCU Flasher opens.")


def check_platformio_click_compatibility() -> None:
    """Keep the native PlatformIO CLI off Click's deprecated parsing APIs."""
    if not sys.platform.startswith("linux"):
        return
    try:
        version = metadata.version("click")
        match = re.fullmatch(r"([0-9]+)\.([0-9]+)\.([0-9]+)(?:\.post[0-9]+)?"
                             r"(?:\+[a-zA-Z0-9]+(?:[._-][a-zA-Z0-9]+)*)?", version)
        if match is None:
            raise ValueError("Unrecognized Click version")
        release = tuple(int(part) for part in match.groups())
    except (metadata.PackageNotFoundError, ValueError, TypeError) as exc:
        raise RuntimeError(f"The {linux_label()} PlatformIO Click dependency cannot be validated. "
                           "Setup repairs this when MCU Flasher opens.") from exc
    if not (8, 1, 8) <= release < (8, 2, 0):
        raise RuntimeError(f"Click {version} is incompatible with {linux_label()}'s PlatformIO runtime. "
                           "PlatformIO still uses parsing APIs deprecated in Click 8.2. "
                           "Setup installs Click >=8.1.8,<8.2 when MCU Flasher opens.")


def runtime_preflight(root=ROOT, *, lite=False) -> None:
    """Validate private imports and native Qt plugins without creating windows."""
    require_supported_ubuntu()
    root = Path(root).resolve()
    expected = root / ".venv-linux"
    if sys.prefix == sys.base_prefix or Path(sys.prefix).resolve() != expected:
        raise RuntimeError(f"MCU Flasher must use its own .venv-linux environment. Rerun {linux_label()} Bootstrap.")
    architecture = host_architecture()
    from direct.ubuntu.runtime_architecture import check_runtime_architecture
    check_runtime_architecture(expected, architecture)
    check_qt_python_compatibility()
    # Do not import a copied amd64 Qt extension on ARM64 (or vice versa).
    qt_spec = importlib.util.find_spec("PySide6")
    if qt_spec is not None and qt_spec.origin:
        qt_root = Path(qt_spec.origin).parent / "Qt"
        if lite:
            _check_qt_runtime_files(qt_root, architecture, lite=True)
        else:
            _check_qt_runtime_files(qt_root, architecture)
    check_platformio_click_compatibility()
    sys.path.insert(0, str(root))
    try:
        import PySide6
        if lite:
            import PySide6.QtCore, PySide6.QtWidgets, PySide6.QtSvg
        else:
            import PySide6.QtWebEngineWidgets
        import serial
        import esptool
        import psutil
        import platformio
        if not lite:
            import ptyprocess
        from src.modules.mbed_compat import prepare_dependencies
        prepare_dependencies()
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        raise RuntimeError(f"{linux_label()} runtime dependency validation failed: {exc}\n"
                           f"Rerun {linux_label()} Bootstrap.") from exc
    if lite:
        return
    # Keep Qt5 and Qt6 native graphs in separate processes, as in production.
    parser = subprocess.run([sys.executable, "-I", "-B", "-c",
                             "from clang.cindex import Index; Index.create()"],
                            capture_output=True, text=True, timeout=15, check=False)
    if parser.returncode:
        raise RuntimeError(f"The LLVM source-navigation parser is unavailable. Rerun {linux_label()} Bootstrap.")
    result = subprocess.run([sys.executable, "-B", "-c",
                             "import PyQt5.QtWidgets, PyQt5.Qsci; "
                             "from pathlib import Path; from PyQt5.QtCore import QLibraryInfo; "
                             "print(Path(QLibraryInfo.location(QLibraryInfo.PluginsPath)) / 'platforms/libqxcb.so')"],
                            capture_output=True, text=True, timeout=30, check=False)
    if result.returncode:
        raise RuntimeError("The library sample viewer's PyQt5/QScintilla runtime is unavailable:\n" +
                           result.stderr.strip() + f"\nRerun {linux_label()} Bootstrap.")
    viewer_plugin = Path(result.stdout.strip())
    _check_linked_libraries((viewer_plugin,))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", action="store_true", help="Check the prepared private environment")
    parser.add_argument("--lite", action="store_true", help="Check Lite's headless worker and portal dependencies")
    parser.add_argument("--runtime-root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    parser.add_argument("--host", action="store_true", help="Check native Linux prerequisites")
    parser.add_argument("--require-display", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.host or not args.runtime:
            host_preflight(require_display=args.require_display)
        if args.runtime:
            runtime_preflight(args.runtime_root, lite=args.lite)
        return 0
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
