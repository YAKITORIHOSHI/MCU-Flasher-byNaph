"""Download one coding agent for this account, on request and without an administrator.

Makers' installers are fetched over HTTPS into a private folder and run as files, so
a transfer that breaks off never runs half of one; they verify their own payloads.
npm agents use npm 10+ from the system, or a private Node.js checked against the
publisher's checksums. An isolated agent (Hermes on Linux and macOS) installs whole
into this app's folder: its installer runs with a stand-in home there. Detection
afterwards is by files, in main/core/ai_agents.py.
"""
from __future__ import annotations

from collections import deque
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

from main.core import ai_agents
from src.modules.windows_components import NODE_DIST, _fetch_text, _unpack, node_lts_release, published_sha256

MINIMUM_NODE = 20
MAX_SCRIPT = 2 * 1024 * 1024
MAX_ARCHIVE = 256 * 1024 * 1024
INSTALL_SECONDS = 1800
_ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
# Hermes's Windows installer starts PortableGit's 7-Zip self-extractor, whose
# "Please, wait..." window has no quiet switch; start it with a hidden window.
_SELF_EXTRACTOR = re.compile(rb'\[System\.Diagnostics\.Process\]::Start\(\$sfxPath,\s*("(?:[^"`]|`.)*")\)')
_HIDDEN_SELF_EXTRACTOR = (rb'[System.Diagnostics.Process]::Start((New-Object System.Diagnostics.ProcessStartInfo -Property '
                          rb'@{FileName = $sfxPath; Arguments = \1; UseShellExecute = $false; '
                          rb'CreateNoWindow = $true; WindowStyle = "Hidden"}))')
_POWERSHELL = ("powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass")
# The same launch through Start-Process, in its -FilePath, positional and quoted
# spellings; a statement may continue on the next line with a backtick.
_START_PROCESS_EXTRACTOR = re.compile(
    rb'Start-Process\s+(?:-FilePath\s+)?"?\$sfxPath\b"?[^\r\n]*(?:\r?\n`[^\r\n]*)*', re.IGNORECASE)


def _hide_self_extractor(script: bytes) -> bytes:
    """Every way the installer may start the self-extractor, started with a hidden window instead."""
    script = _SELF_EXTRACTOR.sub(_HIDDEN_SELF_EXTRACTOR, script)

    def hidden(match):
        statement = match[0]
        if re.search(rb"-WindowStyle\s+Hidden\b", statement, re.IGNORECASE):
            return statement
        if re.search(rb"-NoNewWindow\b", statement, re.IGNORECASE):
            return re.sub(rb"-NoNewWindow\b", b"-WindowStyle Hidden", statement, count=1, flags=re.IGNORECASE)
        if re.search(rb"-WindowStyle\s+\S+", statement, re.IGNORECASE):
            return re.sub(rb"(-WindowStyle\s+)\S+", rb"\g<1>Hidden", statement, count=1, flags=re.IGNORECASE)
        # Named parameters may precede positionals, so the statement's own arguments keep their places.
        return b"Start-Process -WindowStyle Hidden" + statement[len(b"Start-Process"):]

    return _START_PROCESS_EXTRACTOR.sub(hidden, script)


class AgentSetupError(RuntimeError):
    """A download that did not finish, with words for the user."""


class Cancelled(AgentSetupError):
    pass


def _check(cancelled):
    if cancelled():
        raise Cancelled("The download was cancelled.")


def clean_line(text: str) -> str:
    """One progress line as text: no colours, control characters or carriage-return drafts."""
    text = _ANSI.sub("", text).rstrip("\r\n").rsplit("\r", 1)[-1]
    return "".join(char for char in text if char.isprintable()).strip()[:300]


def fetch_script(url: str, *, cancelled=lambda: False, opener=None, on_progress=None) -> bytes:
    """A complete installer script over HTTPS, or an error; never a web page.

    ``on_progress(received, total)`` reports the transfer as it runs; ``total`` is 0 when
    the server does not say how long the script is.
    """
    import urllib.request
    if not url.startswith("https://"):
        raise AgentSetupError("Installers are downloaded only over HTTPS.")
    opener = opener or urllib.request.urlopen
    request = urllib.request.Request(url, headers={"User-Agent": "mcu-flasher-setup/1.0"})
    try:
        with opener(request, timeout=30) as response:
            if not str(response.geturl()).startswith("https://"):
                raise AgentSetupError("The installer was redirected away from HTTPS.")
            total = int((getattr(response, "headers", None) or {}).get("Content-Length") or 0)
            parts, received = [], 0
            while block := response.read(64 * 1024):
                _check(cancelled)
                received += len(block)
                parts.append(block)
                if received > MAX_SCRIPT:
                    break
                if on_progress is not None:
                    on_progress(received, total)
            data = b"".join(parts)
    except AgentSetupError:
        raise
    except OSError as exc:
        raise AgentSetupError(f"The installer could not be downloaded: {exc}") from exc
    _check(cancelled)
    if len(data) > MAX_SCRIPT or len(data) < 64:
        raise AgentSetupError("The downloaded installer has an unexpected size.")
    start = data.removeprefix(b"\xef\xbb\xbf").lstrip()[:512].lower()
    if start.startswith((b"<", b"{")) or b"<html" in start:
        raise AgentSetupError("The site answered with a page instead of its installer. Try again later.")
    if url.endswith(".sh") and not start.startswith(b"#!"):
        raise AgentSetupError("The downloaded file is not an installer script.")
    return data


def _end_tree(process):
    """End a POSIX installer's process group, even after its leader already left it."""
    import signal

    for sign in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sign)
        except OSError:
            break        # Nothing of the installer's is running any more.
        try:
            process.wait(3)
            break
        except subprocess.TimeoutExpired:
            continue
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        pass


def _job_process_ids(job) -> set[int]:
    """The processes a Windows job owns right now (JobObjectBasicProcessIdList)."""
    import ctypes
    from ctypes import wintypes

    class ProcessIdList(ctypes.Structure):
        _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD),
                    ("ids", ctypes.c_size_t * 1024)]
    listing = ProcessIdList()
    if job.kernel.QueryInformationJobObject(job.handle, 3, ctypes.byref(listing), ctypes.sizeof(listing), None):
        return {listing.ids[index] for index in range(min(listing.listed, 1024))}
    return set()


def _hide_job_windows(job, stop) -> None:
    """Put away the windows a running installer's own processes open, until the run ends.

    PortableGit's 7-Zip self-extractor shows its "Please, wait…" dialog whatever window
    state it is started with; its processes live in the installer's job, so each visible
    window one of them owns is hidden again. No other program's window is touched.
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
    owner = wintypes.DWORD()
    pids = [set()]

    def visit(window, _pointer):
        if user32.IsWindowVisible(window):
            if user32.GetWindowThreadProcessId(window, ctypes.byref(owner)) and owner.value in pids[0]:
                user32.ShowWindowAsync(window, 0)   # SW_HIDE
        return True

    walk = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
    while not stop.is_set():
        pids[0] = _job_process_ids(job)
        if pids[0]:
            user32.EnumWindows(walk, 0)
        stop.wait(.25)


def run_streamed(command, *, env, cwd, on_line, cancelled, timeout=INSTALL_SECONDS) -> tuple[int, list[str]]:
    """Run one tool, pass on its lines as they come, and end its whole tree when stopped."""
    _check(cancelled)
    options = dict(cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                   stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
    job = None
    watcher = None
    stop_watcher = threading.Event()
    try:
        if sys.platform == "win32":
            from src.modules.windows_tool_session import spawn_windows_job
            process, job = spawn_windows_job(list(command), creationflags=subprocess.CREATE_NO_WINDOW, **options)
        else:
            process = subprocess.Popen(list(command), start_new_session=True, **options)
    except OSError as exc:
        raise AgentSetupError(f"{Path(command[0]).name} could not start: {exc}") from exc
    if job is not None:
        watcher = threading.Thread(target=_hide_job_windows, args=(job, stop_watcher),
                                   name="MCU_AgentSetupWindows", daemon=True)
        watcher.start()
    lines, tail = queue.Queue(maxsize=2000), deque(maxlen=12)

    def read():
        for line in process.stdout:
            try:
                lines.put(line, timeout=30)
            except queue.Full:
                return
        lines.put(None)
    threading.Thread(target=read, name="MCU_AgentSetupOutput", daemon=True).start()
    deadline = time.monotonic() + timeout
    try:
        while True:
            _check(cancelled)
            if time.monotonic() > deadline:
                raise AgentSetupError(f"The installer did not finish within {timeout // 60} minutes.")
            try:
                line = lines.get(timeout=.2)
            except queue.Empty:
                if process.poll() is not None and lines.empty():
                    break
                continue
            if line is None:
                break
            text = clean_line(line)
            if text:
                tail.append(text)
                on_line(text)
        # Background helpers may keep the pipe open after the installer itself ended.
        while process.poll() is None:
            _check(cancelled)
            if time.monotonic() > deadline:
                raise AgentSetupError(f"The installer did not finish within {timeout // 60} minutes.")
            time.sleep(.1)
        return process.returncode, list(tail)
    finally:
        if watcher is not None:
            stop_watcher.set()
            watcher.join(timeout=.5)
        if job is None:
            _end_tree(process)
        else:
            try:
                if job.active_count():
                    job.stop()
                process.wait(timeout=2)
            finally:
                job.close()


def _environment(agent_id, extra=(), *, installer=False):
    env = {key: value for key, value in os.environ.items()
           if key not in ("PYTHONHOME", "PYTHONPATH", "PIP_NO_INDEX", "MCU_FLASHER_OFFLINE_RUNTIME",
                          "MCU_FLASHER_WORKSPACE_RUNTIME") and key.lower() != "npm_config_ignore_scripts"}
    env.update((ai_agents.installer_environment if installer else ai_agents.agent_environment)(agent_id, env))
    if installer and sys.platform == "win32" and agent_id == "hermes":
        env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    env.update(extra)
    env.setdefault("NO_COLOR", "1")
    return ai_agents.without_removed(env)


def _prepare_isolation(place):
    """The agent's own folders, private like the home folder it stands in for."""
    try:
        place.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for folder in (place.data, place.home, place.temp):
            folder.mkdir(mode=0o700, exist_ok=True)
    except OSError as exc:
        raise AgentSetupError(f"The agent's folder could not be created in {place.root}: {exc}") from exc


def _keep_off_path(agent_id, launcher, place, *, on_line, cancelled, run):
    """Hermes adds its commands to ~/.local/bin whenever it updates itself; this copy must not."""
    if agent_id != "hermes":
        return
    on_line("Keeping Hermes inside MCU Flasher's folder…")
    code, tail = run([launcher, "config", "set", "cli.expose_on_path", "false"],
                     env=_environment(agent_id, installer=True), cwd=place.root, on_line=on_line, cancelled=cancelled)
    if code:
        reason = tail[-1] if tail else ""
        raise AgentSetupError(f"Hermes was installed, but its commands could not be kept out of ~/.local/bin "
                              f"(exit {code}). {reason}".strip())


def _node_major(node: str) -> int:
    try:
        result = subprocess.run([node, "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        match = re.match(r"v(\d+)\.", result.stdout.strip())
        return int(match[1]) if match else 0
    except (OSError, subprocess.SubprocessError):
        return 0


def system_npm() -> list[str] | None:
    """An npm whose Node.js is new enough, as a command, or None."""
    names = (["npm.cmd"], ["node.exe"]) if sys.platform == "win32" else (["npm"], ["node"])
    folders = [None, *(ai_agents._windows_directories() if sys.platform == "win32" else ai_agents._posix_directories())]
    for folder in folders:
        path = None if folder is None else str(folder)
        npm, node = (next((found for name in group if (found := shutil.which(name, path=path))), None) for group in names)
        if npm and node and _node_major(node) >= MINIMUM_NODE:
            return [npm]
    return None


def _download_file(url, target, digest, *, on_line, cancelled):
    import hashlib
    import urllib.request
    request = urllib.request.Request(url, headers={"User-Agent": "mcu-flasher-setup/1.0"})
    sha, received, announced = hashlib.sha256(), 0, 0
    try:
        with urllib.request.urlopen(request, timeout=60) as response, Path(target).open("wb") as output:
            total = int((getattr(response, "headers", None) or {}).get("Content-Length") or 0)
            while block := response.read(256 * 1024):
                _check(cancelled)
                received += len(block)
                if received > MAX_ARCHIVE:
                    raise AgentSetupError("The download is larger than expected.")
                sha.update(block)
                output.write(block)
                if total:
                    percent = received * 100 // total
                    if percent >= announced + 10:
                        announced = percent
                        on_line(f"Downloading Node.js… {percent}%")
                elif received >= announced + 4 * 1024 * 1024:
                    announced = received
                    on_line(f"Downloading Node.js… {received / 1048576:.1f} MB")
    except AgentSetupError:
        raise
    except OSError as exc:
        raise AgentSetupError(f"Node.js could not be downloaded: {exc}") from exc
    if sha.hexdigest() != digest:
        raise AgentSetupError("The downloaded Node.js does not match its publisher's checksum.")


def node_archive_name(version: str) -> str:
    import platform
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    if sys.platform == "win32":
        return f"node-{version}-win-{arch}.zip"
    return f"node-{version}-{'darwin' if sys.platform == 'darwin' else 'linux'}-{arch}.tar.{'gz' if sys.platform == 'darwin' else 'xz'}"


def ensure_private_node(*, on_line, cancelled, fetch=_fetch_text, download=_download_file) -> Path:
    """The folder holding the app's own node and npm, downloaded once and verified."""
    present = ai_agents.node_directory()
    if present is not None:
        return present
    on_line("Preparing Node.js for this agent…")
    try:
        version = node_lts_release(fetch)
        name = node_archive_name(version)
        digest = published_sha256(fetch(f"{NODE_DIST}/{version}/SHASUMS256.txt"), name)
    except (OSError, ValueError) as exc:
        raise AgentSetupError(f"The Node.js release could not be read: {exc}") from exc
    if not digest:
        raise AgentSetupError(f"Node.js publishes no checksum for {name}.")
    root = ai_agents.agents_root() / "node"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".download-", dir=root) as staging:
        archive = Path(staging) / name
        download(f"{NODE_DIST}/{version}/{name}", archive, digest, on_line=on_line, cancelled=cancelled)
        content = Path(staging) / "content"
        content.mkdir()
        _check(cancelled)
        on_line("Unpacking Node.js…")
        if name.endswith(".zip"):
            _unpack(archive, content)
        else:
            with tarfile.open(archive) as bundle:
                bundle.extractall(content, filter="data")
        folder = content / re.sub(r"\.(zip|tar\.[gx]z)$", "", name)
        node = folder / ("node.exe" if sys.platform == "win32" else "bin/node")
        if not node.is_file():
            raise AgentSetupError("The Node.js archive holds no node program.")
        target = root / version
        if not target.exists():
            os.replace(folder, target)
    return root / version if sys.platform == "win32" else root / version / "bin"


def _npm_command(*, on_line, cancelled) -> tuple[list[str], dict]:
    found = system_npm()
    if found:
        return found, {}
    folder = ensure_private_node(on_line=on_line, cancelled=cancelled)
    path = {"PATH": os.pathsep.join([str(folder), os.environ.get("PATH") or os.defpath])}
    if sys.platform == "win32":
        return [str(folder / "npm.cmd")], path
    return [str(folder / "node"), str(folder.parent / "lib/node_modules/npm/bin/npm-cli.js")], path


def install(agent_id: str, *, on_line=lambda _line: None, cancelled=lambda: False, fetch=fetch_script, run=run_streamed) -> str:
    """Download one agent and return its executable; raises AgentSetupError with words otherwise."""
    spec, plan = ai_agents.agent(agent_id), ai_agents.install_plan(agent_id)
    if plan is None:
        raise AgentSetupError(f"{spec.name} is provided by Setup. Run it with --repair if it is missing.")
    existing = ai_agents.find_agent(agent_id)
    if existing:
        return existing
    _check(cancelled)
    place = ai_agents.isolation(agent_id)
    if place is not None:
        _prepare_isolation(place)
    windows = sys.platform == "win32"
    windows_hermes = windows and agent_id == "hermes"
    on_line(f"Downloading {spec.name}…" if windows else f"Contacting {plan.source}…")

    def progress(line):
        # Installer banners are decorative. Keep the current phase during a quiet download.
        if windows and (re.fullmatch(r"[+\-|=\s]+", line) or (line.startswith("|") and line.endswith("|"))):
            return
        if windows_hermes and line.lower() == "[ok] dependencies installed":
            line = "Python dependencies installed. Preparing the Hermes command…"
        on_line(line)

    if plan.kind == "npm":
        command, extra = _npm_command(on_line=on_line, cancelled=cancelled)
        prefix = ai_agents.agent_prefix(agent_id)
        prefix.mkdir(parents=True, exist_ok=True)
        command += ["install", "--global", "--prefix", str(prefix), "--no-audit", "--no-fund", "--no-update-notifier",
                    "--loglevel=error", f"{plan.package}@latest"]
        on_line(f"Installing {plan.package}…")
        code, tail = run(command, env=_environment(agent_id, extra), cwd=prefix, on_line=on_line, cancelled=cancelled)
    else:
        seen, announced = [0.0], [-1]

        def report(received, total):
            """The script's own transfer, at a pace anyone can read."""
            now = time.monotonic()
            done = total and received >= total
            if not done and now - seen[0] < .5:
                return
            if total:
                percent = min(100, received * 100 // total)
                if percent == announced[0]:
                    return
                announced[0], seen[0] = percent, now
                on_line(f"Downloading {spec.name}… {percent}%")
            elif announced[0] < 0 or received >= announced[0] + 512 * 1024:
                announced[0], seen[0] = received, now
                on_line(f"Downloading {spec.name}… {received / 1048576:.1f} MB")

        script = fetch(plan.url, cancelled=cancelled, on_progress=report)
        if plan.shell == "powershell":
            script = _hide_self_extractor(script)
        with tempfile.TemporaryDirectory(prefix="mcu-agent-", dir=place.temp if place else None) as folder:
            path = Path(folder) / plan.url.rsplit("/", 1)[1]
            path.write_bytes(script)
            if plan.shell == "powershell":
                command = [*_POWERSHELL, "-File", str(path)]
            else:
                program = shutil.which(plan.shell)
                if not program:
                    raise AgentSetupError(f"{plan.shell} is needed to run this installer.")
                command = [program, str(path)]
            env = _environment(agent_id, dict(plan.environment), installer=True)
            on_line(f"Installing {spec.name}…")
            code, tail = run([*command, *plan.arguments], env=env, cwd=folder,
                             on_line=progress if windows else on_line, cancelled=cancelled)
            if windows_hermes and code == 0:
                _check(cancelled)
                if launcher := ai_agents.find_agent(agent_id):
                    on_line("Verifying the Hermes command…")
                    # Call the launcher through PowerShell so native programs and CMD shims
                    # both receive literal arguments with the installer's clean environment.
                    env["MCU_HERMES_LAUNCHER"] = launcher
                    probe = [*_POWERSHELL, "-Command",
                             "$ErrorActionPreference = 'Stop'; & $env:MCU_HERMES_LAUNCHER --version; exit $LASTEXITCODE"]
                    code, tail = run(probe, env=env, cwd=folder, on_line=progress,
                                     cancelled=cancelled, timeout=60)
    if windows:
        _check(cancelled)
    found = ai_agents.find_agent(agent_id)
    if found and (not windows_hermes or code == 0):
        if place is not None:
            _keep_off_path(agent_id, found, place, on_line=on_line, cancelled=cancelled, run=run)
        try:
            from main.core.file_utils import forget_installed_agents
            forget_installed_agents()       # Its skills are written when it next starts.
        except Exception:
            pass
        return found
    reason = next((line for line in reversed(tail) if re.search(r"error|fail|cannot|not found|denied", line, re.I)),
                  tail[-1] if tail else "")
    raise AgentSetupError((f"{spec.name} was not installed (exit {code}). {reason}" if code else
                           f"The installer finished, but {spec.name} was not found. {reason}").strip())
