"""Bootstrap-only native OpenCode installation; never opens an AI session."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path, PurePosixPath
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from main.platforms.ubuntu_opencode import MANAGED_OWNER, _native_executable, find_opencode_cli
from src.modules.platform_runtime import native_tools_name
from src.modules.ubuntu_architecture import elf_matches_host, host_architecture, native_tool_architecture

# Official immutable release and GitHub asset SHA-256, reviewed 2026-10-09:
# https://github.com/anomalyco/opencode/releases/tag/v1.18.35
# https://api.github.com/repos/anomalyco/opencode/releases/tags/v1.18.35
# The official installer selects baseline builds on older x64 CPUs.
VERSION = "1.18.35"
ARCHIVE_NAME = "opencode-linux-x64-baseline.tar.gz"
ARCHIVE_URL = f"https://github.com/anomalyco/opencode/releases/download/v{VERSION}/{ARCHIVE_NAME}"
ARCHIVE_SHA256 = "90c97d4a24d36437bce36f27195c9cd2e0b70ed037a04d1c6a6740eb246c2a73"
ARCHIVE_SIZE = 60_669_350
ARM64_ARCHIVE_NAME = "opencode-linux-arm64.tar.gz"
ARM64_ARCHIVE_URL = f"https://github.com/anomalyco/opencode/releases/download/v{VERSION}/{ARM64_ARCHIVE_NAME}"
ARM64_ARCHIVE_SHA256 = "f7f2ba59ee8aa94d388f9696575a32d20e71c2ee48def9f80fc693a60fec6c72"
ARM64_ARCHIVE_SIZE = 60_487_957
# OpenCode itself comes from npm (the opencode-ai package and its postinstall), installed into this
# checkout with Node.js first; the pinned release above is the fallback when npm cannot install it.
NPM_PREFIX = "opencode-npm"
NPM_TIMEOUT = 1200
MAX_DOWNLOAD_BYTES = 96 * 1024 * 1024
MAX_BINARY_BYTES = 384 * 1024 * 1024
INSTALL_LOCK_TIMEOUT = 60.0


def _archive_spec() -> tuple[str, str, str, int]:
    if host_architecture() == "arm64":
        return ARM64_ARCHIVE_NAME, ARM64_ARCHIVE_URL, ARM64_ARCHIVE_SHA256, ARM64_ARCHIVE_SIZE
    return ARCHIVE_NAME, ARCHIVE_URL, ARCHIVE_SHA256, ARCHIVE_SIZE


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(256 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _version(executable: str, env) -> str | None:
    """Probe only --version in an empty directory, without provider/auth calls."""
    try:
        with tempfile.TemporaryDirectory(prefix="mcu-opencode-version-") as cwd:
            result = subprocess.run([executable, "--version"], cwd=cwd, env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace", timeout=20, check=False)
        if result.returncode:
            return None
        output = result.stdout.strip()
        if len(output) > 4096:
            return None
        match = re.fullmatch(r"(?:opencode\s+)?v?(\d+\.\d+\.\d+(?:[-+][\w.-]+)?)", output,
                             flags=re.IGNORECASE)
        return match.group(1) if match else None
    except (OSError, subprocess.SubprocessError):
        return None


def _installation_state(directory: Path) -> dict | None:
    certificate = directory / "installation.json"
    if directory.is_symlink() or certificate.is_symlink():
        raise RuntimeError("The OpenCode installation must be local, without symbolic links.")
    if not directory.exists():
        return None
    if not directory.is_dir():
        raise RuntimeError("The app-owned OpenCode location contains a file; preserve it and move it aside before Bootstrap.")
    try:
        if certificate.stat().st_size > 8192:
            raise ValueError("oversized certificate")
        state = json.loads(certificate.read_text(encoding="utf-8"))
        if state.get("owner") != MANAGED_OWNER or state.get("schema") != 1:
            raise ValueError("unrecognized certificate")
        if any(path.name not in {"opencode", "installation.json"} or path.is_symlink()
               or not path.is_file() for path in directory.iterdir()):
            raise ValueError("unrecognized content")
        return state
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise RuntimeError("The app-owned OpenCode folder contains unrecognized content. "
                           "Preserve it and move it aside before Bootstrap.") from exc


def _download(destination: Path, log) -> None:
    _, archive_url, archive_sha256, archive_size = _archive_spec()
    request = urllib.request.Request(archive_url, headers={"User-Agent": "MCU-Flasher-Ubuntu-Bootstrap"})
    digest, count = hashlib.sha256(), 0
    deadline, last_log = time.monotonic() + 300.0, 0.0
    with urllib.request.urlopen(request, timeout=30) as response, destination.open("wb") as stream:
        if not response.geturl().startswith("https://"):
            raise RuntimeError("OpenCode download redirected outside HTTPS.")
        while True:
            if time.monotonic() > deadline:
                raise RuntimeError("OpenCode download exceeded its five-minute limit.")
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            count += len(chunk)
            if count > MAX_DOWNLOAD_BYTES or count > archive_size:
                raise RuntimeError("OpenCode archive exceeded its reviewed size.")
            stream.write(chunk)
            digest.update(chunk)
            now = time.monotonic()
            if now - last_log >= 5:
                log(f"Downloading OpenCode {VERSION}: {count * 100 // archive_size}%")
                last_log = now
    if count != archive_size or digest.hexdigest() != archive_sha256:
        raise RuntimeError("OpenCode archive failed its pinned size/SHA-256 verification.")


def _extract(archive: Path, destination: Path) -> None:
    """Copy just the bounded root executable; never extract arbitrary archive paths."""
    found, entries = False, 0
    with tarfile.open(archive, mode="r:gz") as bundle:
        for member in bundle:
            entries += 1
            name = PurePosixPath(member.name)
            if entries > 8 or name.is_absolute() or ".." in name.parts:
                raise RuntimeError("OpenCode archive contains an unexpected path.")
            if member.isdir() and str(name) == ".":
                continue
            if name.parts != ("opencode",) or not member.isfile() or found:
                raise RuntimeError("OpenCode archive contains unexpected files or links.")
            if not 0 < member.size <= MAX_BINARY_BYTES:
                raise RuntimeError("OpenCode executable exceeds its extraction limit.")
            source = bundle.extractfile(member)
            if source is None:
                raise RuntimeError("OpenCode archive executable is unreadable.")
            with source, destination.open("xb") as stream:
                shutil.copyfileobj(source, stream, length=256 * 1024)
            if destination.stat().st_size != member.size:
                raise RuntimeError("OpenCode executable extraction was truncated.")
            found = True
    if not found:
        raise RuntimeError("OpenCode archive does not contain its native executable.")
    _finish_executable(destination)


def _finish_executable(destination: Path) -> None:
    destination.chmod(0o755)
    if not elf_matches_host(destination):
        raise RuntimeError(f"OpenCode archive does not contain a native Linux {host_architecture()} executable.")


@contextmanager
def _installation_lock(tools: Path):
    """Serialize the complete owned-install check and promotion, with bounded wait."""
    import fcntl  # Native POSIX operation; Windows source fixtures may import the helper.
    descriptor = os.open(tools / ".opencode.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise RuntimeError("The OpenCode preparation lock must be a local regular file.")
        deadline = time.monotonic() + INSTALL_LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Another Ubuntu OpenCode preparation is still active; retry Bootstrap afterward.")
                time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        yield
    finally:
        os.close(descriptor)


def _npm_install(tools: Path, environment: dict, log) -> tuple[Path, str]:
    """npm install -g opencode-ai@latest --allow-scripts=opencode-ai into this checkout."""
    from src.modules.agent_setup import AgentSetupError, _npm_command
    try:
        npm, extra = _npm_command(on_line=log, cancelled=lambda: False)
    except AgentSetupError as error:
        raise RuntimeError(f"Node.js is unavailable: {error}") from None
    prefix = tools / NPM_PREFIX
    command = [*npm, "install", "-g", f"--prefix={prefix}", "--no-audit", "--no-fund", "--no-update-notifier",
               "--loglevel=error", "--ignore-scripts=false", "--allow-scripts=opencode-ai", "opencode-ai@latest"]
    child = {**environment, **extra, "npm_config_cache": str(tools / ".npm-cache")}
    log("Installing OpenCode with npm (opencode-ai@latest)…")
    try:
        result = subprocess.run(command, env=child, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                timeout=NPM_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"npm did not run: {error}") from None
    if result.returncode:
        tail = [line for line in result.stdout.strip().splitlines() if line.strip()][-3:]
        raise RuntimeError("npm exited with " + str(result.returncode) + (": " + " | ".join(tail) if tail else ""))
    executable = prefix / "bin" / "opencode"
    native = _native_executable(executable)
    # The postinstall swaps a small placeholder script for the real program.
    if not native or Path(native).resolve().stat().st_size < 1024 * 1024:
        raise RuntimeError("npm installed OpenCode without its program (its postinstall did not finish).")
    version = _version(str(executable), child)
    if not version:
        raise RuntimeError("The npm-installed OpenCode did not answer --version.")
    return executable, version


def ensure_opencode_cli(*, root: Path | None = None, env=None, log=print) -> str:
    """Keep an installed native CLI as it is, or atomically prepare the pinned owned binary.

    Installed OpenCode is never probed, updated or downloaded again. Its
    ``--version`` is not evidence of absence: with OpenCode open in a terminal
    the probe could fail, and Bootstrap then downloaded and replaced it.
    """
    from src.modules.ubuntu_release import require_supported_ubuntu
    require_supported_ubuntu()
    if sys.platform == "win32":
        raise RuntimeError("Native OpenCode Bootstrap requires Linux.")
    architecture = native_tool_architecture()
    archive_name, _, archive_sha256, _ = _archive_spec()
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise RuntimeError("Prepare OpenCode as the desktop account, without sudo.")
    if os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME") or os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME"):
        raise RuntimeError("OpenCode installation is Bootstrap-only. Close the workspace and run Bootstrap.")
    environment = dict(os.environ if env is None else env)
    for key in ("PYTHONHOME", "PYTHONPATH", "MCU_FLASHER_WORKSPACE_RUNTIME", "MCU_FLASHER_OFFLINE_RUNTIME", "PIP_NO_INDEX"):
        environment.pop(key, None)
    directory = (ROOT if root is None else Path(root)) / native_tools_name() / "opencode"
    tools = directory.parent
    if tools.is_symlink() or tools.exists() and not tools.is_dir():
        raise RuntimeError(f"{tools.name} must be a local directory, without symbolic links.")
    tools.mkdir(parents=True, exist_ok=True)
    with _installation_lock(tools):
        state = _installation_state(directory)
        # Check owned state only after acquiring the lock. Another Bootstrap may
        # have completed while this one waited, and discovery must see that state.
        owned = (tools / NPM_PREFIX / "bin" / "opencode" if state and state.get("npm_prefix") == NPM_PREFIX
                 else directory / "opencode")
        candidate = (_native_executable(owned)
                     if state and state.get("architecture", "linux-amd64") == architecture else None)
        if candidate and _sha256(Path(candidate).resolve()) == state.get("binary_sha256"):
            log(f"OpenCode {state.get('version') or VERSION} is installed ({candidate}); Bootstrap keeps it as it is.")
            return candidate
        existing = find_opencode_cli()
        if existing and Path(existing) not in (directory / "opencode", tools / NPM_PREFIX / "bin" / "opencode"):
            log(f"OpenCode is installed ({existing}); Bootstrap keeps it as it is.")
            return existing
        # Missing or damaged (by its certificate): install it again, npm first.
        try:
            executable, version = _npm_install(tools, environment, log)
        except RuntimeError as error:
            log(f"npm could not install OpenCode ({error}); preparing the pinned OpenCode {VERSION} release instead.")
        else:
            program = executable.resolve()
            stat = program.stat()
            certificate = {"schema": 1, "owner": MANAGED_OWNER, "version": version, "architecture": architecture,
                           "source": "npm", "npm_prefix": NPM_PREFIX, "binary_sha256": _sha256(program),
                           "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
            directory.mkdir(exist_ok=True)
            (directory / "opencode").unlink(missing_ok=True)
            staged = tools / ".opencode-installation.json.new"
            staged.write_text(json.dumps(certificate, indent=2) + "\n", encoding="utf-8")
            os.replace(staged, directory / "installation.json")
            log(f"OpenCode {version} is installed with npm and ready ({executable}).")
            return str(executable)
        with tempfile.TemporaryDirectory(prefix=".opencode-prepare-", dir=tools) as temporary:
            staging = Path(temporary)
            archive = staging / archive_name
            log(f"Preparing OpenCode {VERSION} for {architecture}…")
            _download(archive, log)
            prepared = staging / "installation"
            prepared.mkdir()
            binary = prepared / "opencode"
            _extract(archive, binary)
            version = _version(str(binary), environment)
            if version != VERSION:
                raise RuntimeError("The prepared OpenCode binary failed its pinned --version check.")
            stat = binary.stat()
            certificate = {"schema": 1, "owner": MANAGED_OWNER, "version": VERSION,
                           "architecture": architecture,
                           "archive": archive_name, "archive_sha256": archive_sha256,
                           "binary_sha256": _sha256(binary), "size": stat.st_size,
                           "mtime_ns": stat.st_mtime_ns}
            (prepared / "installation.json").write_text(json.dumps(certificate, indent=2) + "\n", encoding="utf-8")
            backup = tools / (".opencode-backup-" + uuid4().hex)
            if directory.exists():
                os.replace(directory, backup)
            try:
                os.replace(prepared, directory)
            except OSError:
                if backup.exists():
                    os.replace(backup, directory)
                raise
            if backup.exists():
                shutil.rmtree(backup)
            log(f"OpenCode {VERSION} is verified and ready ({directory / 'opencode'}).")
            return str(directory / "opencode")
