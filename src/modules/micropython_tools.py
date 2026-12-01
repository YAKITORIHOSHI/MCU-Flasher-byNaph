"""Per-sketch Python environments and the optional, pinned ESP-IDF installation."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.modules.platform_runtime import app_data_dir, native_env_name

MICROPYTHON_VERSION = "1.29.0"
IDF_VERSION = "v5.5.2"
MPY_CROSS = "mpy-cross==1.29.0.post2"
PROGRAM_TOOLS = (MPY_CROSS, f"mpremote=={MICROPYTHON_VERSION}", "pyserial==3.5", "platformdirs==4.9.4")
CHIPS = ("esp32", "esp32s3")
_IDF_SOURCE = ("https://github.com/espressif/esp-idf.git", IDF_VERSION, "30aaf64524299d3bde422ca9a2848090d1bc5d0f")
_MP_SOURCE = ("https://github.com/micropython/micropython.git", f"v{MICROPYTHON_VERSION}", "0fd6c573ea815774668bbb16b8e197c8822368b2")
_OTHER_CHIP_SUBMODULES = {
    f"components/bt/controller/lib_{chip}/{chip}-bt-lib"
    for chip in ("esp32c2", "esp32c5", "esp32c6", "esp32h2")
}
_PROJECT_RECEIPT = ".mcu-flasher-micropython.json"
_SETUP_RECEIPT = {"schema": 1, "idf": _IDF_SOURCE[2], "micropython": _MP_SOURCE[2], "chips": list(CHIPS)}


def _lite_engine_path(variable: str) -> Path | None:
    """Bind tool subprocesses to the same runtime and store as Lite's copied backend."""
    state = os.environ.get("MCU_LITE_STATE")
    value = os.environ.get(variable)
    if state and value and Path(__file__).resolve().parents[2] == Path(state) / "engine":
        path = Path(value)
        if path.is_absolute():
            return path
    return None


def private_python() -> Path:
    if base := _lite_engine_path("MCU_LITE_MICROPYTHON_PYTHON"):
        return base
    root = Path(__file__).resolve().parents[2]
    if sys.platform == "win32":
        return root / "src" / "_python" / "python.exe"
    return root / native_env_name() / "bin" / "python"


def venv_python(root: Path) -> Path:
    return root / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def _record(path: Path) -> dict:
    if path.is_symlink():
        return {}
    try:
        with path.open("rb") as stream:
            value = json.loads(stream.read(32_768))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_record(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".mcu-mpy-", delete=False) as stream:
        staging = Path(stream.name)
        try:
            stream.write(json.dumps(value).encode("utf-8"))
            stream.close()
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)


def _environment() -> dict[str, str]:
    # ESP-IDF and pip must use this host's private runtime and their own stores.
    return {key: value for key, value in os.environ.items()
            if not key.upper().startswith(("PYTHON", "IDF_", "PIP_"))
            and key.upper() not in ("VIRTUAL_ENV", "ESP_IDF_VERSION", "OPENOCD_SCRIPTS")}


def run_tool(command, *, cwd: Path, environment=None, report=None, cancelled=None,
             timeout=120, capture=False, check=True):
    """Stream a bounded tool invocation and retire its owned children on exit."""
    from main.core.process_drain import _read_available

    if cancelled and cancelled():
        raise InterruptedError("MicroPython operation cancelled.")
    command = [str(arg) for arg in command]
    options = {"cwd": str(cwd), "env": _environment() if environment is None else environment,
               "stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
               "bufsize": 0}
    job = None
    if sys.platform == "win32":
        from src.modules.windows_tool_session import spawn_windows_job
        process, job = spawn_windows_job(command, creationflags=subprocess.CREATE_NO_WINDOW, **options)
    else:
        process = subprocess.Popen(command, start_new_session=True, **options)

    deadline = time.monotonic() + timeout
    tail = deque(maxlen=100)
    pending = bytearray()

    def show(line):
        line = line.decode("utf-8", "replace").strip()
        if line:
            tail.append(line)
            if report:
                report(line)

    try:
        while True:
            if cancelled and cancelled():
                raise InterruptedError("MicroPython operation cancelled.")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"{Path(command[0]).name} exceeded its {timeout}-second time limit.")
            chunk = _read_available(process.stdout)
            if chunk:
                for line in chunk.replace(b"\r", b"\n").splitlines(keepends=True):
                    pending.extend(line)
                    if line.endswith(b"\n") or len(pending) >= 65_536:
                        show(pending)
                        pending.clear()
            elif process.poll() is not None:
                break
            else:
                time.sleep(0.04)
        if pending:
            show(pending)
        if check and process.returncode:
            detail = "\n".join(list(tail)[-8:])
            raise RuntimeError(f"{Path(command[0]).name} exited with code {process.returncode}."
                               + (f"\n{detail}" if detail else ""))
        return list(tail) if capture else process.returncode
    finally:
        # Closing the Job also terminates children holding inherited handles.
        if job is not None:
            job.close()
        elif process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.stdout.close()
        process.wait(timeout=5)


def project_environment_record(project: Path) -> dict:
    root = project / ".venv"
    if root.is_symlink():
        return {}
    record = _record(root / _PROJECT_RECEIPT)
    return record if record.get("schema") == 1 and record.get("kind") == "micropython" else {}


def ensure_project_venv(project: Path) -> Path:
    """Create a project environment from the application's native private Python."""
    from src.modules.file_access import rename_exclusive

    base = private_python()
    root = project / ".venv"
    exe = venv_python(root)
    record = project_environment_record(project)
    identity = {"schema": 1, "kind": "micropython", "host": sys.platform,
                "base": str(base), "python": str(exe),
                "abi": f"{platform.machine()}-{sys.version_info.major}.{sys.version_info.minor}"}
    if record == identity and exe.is_file() and (root / "pyvenv.cfg").is_file():
        return exe
    if not base.is_file():
        raise RuntimeError("The application's private Python is unavailable. Run Bootstrap Repair.")
    previous = None
    if root.exists() or root.is_symlink():
        if not record:
            raise ValueError("This project already has a .venv. Move it aside to create a MicroPython environment.")
        previous = project / f".venv-previous-{uuid4().hex[:8]}"
        rename_exclusive(root, previous)

    created = None
    try:
        root.mkdir()
        created = root.stat()
        # A same-host retry can identify an interrupted creation.
        _write_record(root / _PROJECT_RECEIPT, dict(identity, preparing=True))
        run_tool([base, "-I", "-B", "-m", "venv", "--without-pip", "--copies", root],
                 cwd=base.parent, timeout=45)
        if not exe.is_file() or not (root / "pyvenv.cfg").is_file():
            raise RuntimeError("Private Python did not create the MicroPython environment.")
        _write_record(root / _PROJECT_RECEIPT, identity)
        return exe
    except Exception:
        try:
            if created is not None and not root.is_symlink() and os.path.samestat(created, root.stat()):
                shutil.rmtree(root)
        except FileNotFoundError:
            pass
        if previous is not None and not root.exists() and not root.is_symlink():
            rename_exclusive(previous, root)
        raise


def install_project_tools(project: Path, *, report, cancelled) -> Path:
    """Install only the sketch's pinned compiler and serial tools on first use."""
    interpreter = ensure_project_venv(project)
    check = ("from importlib.metadata import version; import sys; "
             "sys.exit(any(version(name) != wanted for name, wanted in "
             "(spec.split('==') for spec in sys.argv[1:])))")
    result = run_tool([interpreter, "-I", "-B", "-c", check, *PROGRAM_TOOLS], cwd=project,
                      cancelled=cancelled, check=False)
    if not result:
        return interpreter
    if os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME") == "1":
        raise RuntimeError("This sketch needs mpy-cross and mpremote. Prepare its tools with Offline Mode turned off.")
    report("Preparing mpy-cross and mpremote in this sketch’s .venv…")
    env = _environment()
    for key in ("MCU_FLASHER_WORKSPACE_RUNTIME", "MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_APP_ROOT"):
        env.pop(key, None)
    run_tool([private_python(), "-I", "-B", Path(__file__).resolve(), "--prepare-project-tools", project.absolute()],
             cwd=project, environment=env, report=report, cancelled=cancelled, timeout=300)
    run_tool([interpreter, "-I", "-B", "-c", check, *PROGRAM_TOOLS], cwd=project, cancelled=cancelled)
    return interpreter


def _pip_command(interpreter, packages):
    return [str(interpreter), "-I", "-B", "-m", "pip", "--isolated", "install",
            "--disable-pip-version-check", "--only-binary=:all:", "--no-input",
            "--retries", "2", "--timeout", "20", *packages]


def _pip_install(interpreter, packages, *, cwd, report, cancelled):
    run_tool(_pip_command(interpreter, packages), cwd=cwd,
             report=report, cancelled=cancelled, timeout=240)


def _prepare_project_packages(project: Path) -> int:
    """Install pinned tools in a managed sketch, in a Bootstrap child process."""
    interpreter = venv_python(project / ".venv")
    record = project_environment_record(project)
    if record.get("python") != str(interpreter) or record.get("base") != str(private_python()) or not interpreter.is_file():
        raise RuntimeError("The sketch’s managed Python environment could not be verified.")
    python = [str(interpreter), "-I", "-B", "-m"]
    # Children share this worker's process group (or Windows Job) for cancellation.
    if subprocess.call([*python, "pip", "--version"], cwd=project,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL):
        subprocess.run([*python, "ensurepip"], cwd=project, check=True)
    return subprocess.call(_pip_command(interpreter, PROGRAM_TOOLS), cwd=project)


def tool_store() -> Path:
    data = _lite_engine_path("MCU_LITE_MICROPYTHON_DATA") or app_data_dir()
    return data / "micropython" / f"{sys.platform}-{platform.machine().lower()}" / IDF_VERSION


def idf_ready() -> bool:
    root = tool_store()
    return (_record(root / "ready.json") == dict(_SETUP_RECEIPT, base=str(private_python()))
            and (root / "esp-idf/tools/idf.py").is_file()
            and (root / "micropython/ports/esp32/CMakeLists.txt").is_file()
            and (root / "tools").is_dir()
            and venv_python(root / "python").is_file())


def bootstrap_offer_pending() -> bool:
    return not idf_ready() and not _record(tool_store().parent / "bootstrap-offer.json").get("seen")


def remember_bootstrap_offer() -> None:
    _write_record(tool_store().parent / "bootstrap-offer.json", {"seen": True})


@contextmanager
def _idf_lock(root: Path):
    """One installer or firmware build at a time across workspace processes."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / "activity.lock").open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("ESP-IDF is in use by another MCU Flasher window. Try again when it finishes.") from error
        yield


def _idf_environment(root: Path) -> dict[str, str]:
    env = _environment()
    env.update(IDF_PATH=str(root / "esp-idf"), IDF_TOOLS_PATH=str(root),
               IDF_PYTHON_ENV_PATH=str(root / "python"), GIT_TERMINAL_PROMPT="0",
               GIT_HTTP_LOW_SPEED_LIMIT="1", GIT_HTTP_LOW_SPEED_TIME="90",
               IDF_SKIP_CHECK_SUBMODULES="1",
               PYTHONUNBUFFERED="1")
    return env


def _checkout(root, name, source, git, env, report, cancelled):
    path = root / name
    url, tag, commit = source
    if not path.exists():
        from src.modules.file_access import rename_exclusive
        with tempfile.TemporaryDirectory(prefix=".clone-", dir=root) as staging:
            clone = Path(staging) / name
            run_tool([git, "clone", "--progress", "--depth", "1", "--single-branch", "--branch", tag, url, clone],
                     cwd=root, environment=env, report=report, cancelled=cancelled, timeout=600)
            _verify_checkout(git, clone, commit, env, cancelled)
            rename_exclusive(clone, path)
    _verify_checkout(git, path, commit, env, cancelled)
    return path


def _verify_checkout(git, path, commit, env, cancelled):
    result = run_tool([git, "rev-parse", "HEAD"], cwd=path, environment=env, cancelled=cancelled, capture=True)
    if not result or result[-1] != commit:
        raise RuntimeError(f"{path.name} does not match the pinned release. Move the changed checkout aside and retry.")


def _prepare_idf_submodules(git, idf, env, report, cancelled):
    rows = run_tool([git, "config", "--file", ".gitmodules", "--get-regexp", r"^submodule\..*\.path$"],
                    cwd=idf, environment=env, capture=True, cancelled=cancelled)
    paths = [row.split(None, 1)[1] for row in rows]
    if not _OTHER_CHIP_SUBMODULES.issubset(paths):
        raise RuntimeError("The ESP-IDF checkout has a different submodule inventory from the pinned release.")
    selected = [path for path in paths if path not in _OTHER_CHIP_SUBMODULES]
    run_tool([git, "-c", "protocol.file.allow=never", "submodule", "update", "--init", "--recursive",
              "--filter=tree:0", "--jobs", "4", "--", *selected],
             cwd=idf, environment=env, report=report, cancelled=cancelled, timeout=1200)
    status = run_tool([git, "submodule", "status", "--recursive", "--", *selected],
                      cwd=idf, environment=env, capture=True, cancelled=cancelled)
    if len(status) < len(selected) or any(row.startswith(("-", "+", "U")) for row in status):
        raise RuntimeError("One or more ESP-IDF submodules are missing their pinned revision.")


def _idf_export(root, base, env, cancelled):
    idf = root / "esp-idf/tools/idf_tools.py"
    lines = run_tool([base, "-E", "-s", "-B", idf, "export", "--format", "key-value"],
                     cwd=root, environment=env, cancelled=cancelled, capture=True)
    activated = dict(env)
    for line in lines:
        name, separator, value = line.partition("=")
        if separator and (name in ("PATH", "OPENOCD_SCRIPTS", "ESP_ROM_ELF_DIR") or name.startswith("IDF_")):
            activated[name] = value.replace("%PATH%", env.get("PATH", "")).replace("$PATH", env.get("PATH", ""))
    interpreter = venv_python(root / "python")
    activated["PATH"] = str(interpreter.parent) + os.pathsep + activated.get("PATH", "")
    return activated


def _idf_command(root: Path, board: str, build: Path):
    return [venv_python(root / "python"), "-E", "-s", "-B", root / "esp-idf/tools/idf.py",
            "-B", build, "-D", f"MICROPY_BOARD={board}"]


def _ensure_idf_python_version(root: Path) -> None:
    """Record the pinned ESP-IDF major/minor for the app-managed Python environment."""
    from src.modules.file_access import rename_exclusive

    environment = root / "python"
    marker = environment / "idf_version.txt"
    if marker.exists() or marker.is_symlink():
        return
    if environment.resolve() != root.resolve() / "python" or not venv_python(environment).is_file():
        raise RuntimeError("The application’s ESP-IDF Python environment is unavailable.")

    # ESP-IDF creates this marker only when it creates the venv itself.
    version = ".".join(IDF_VERSION.removeprefix("v").split(".")[:2])
    with tempfile.TemporaryDirectory(prefix=".idf-version-", dir=environment) as staging:
        candidate = Path(staging) / marker.name
        candidate.write_text(version, encoding="utf-8")
        try:
            rename_exclusive(candidate, marker)
        except FileExistsError:
            # An existing marker belongs to ESP-IDF's own compatibility check.
            pass


def install_idf(*, report, cancelled):
    """Download the two matching releases and only the ESP32/S3 host tools."""
    if os.environ.get("MCU_FLASHER_WORKSPACE_RUNTIME") or os.environ.get("MCU_FLASHER_OFFLINE_RUNTIME"):
        raise RuntimeError("ESP-IDF setup runs in Bootstrap. Start it from Settings to reopen this workspace afterward.")
    root = tool_store()
    with _idf_lock(root):
        if idf_ready():
            _ensure_idf_python_version(root)
            return
        (root / "ready.json").unlink(missing_ok=True)
        base = private_python()
        env = _idf_environment(root)
        git = shutil.which("git")
        if not git:
            raise RuntimeError("Git is required to download MicroPython and ESP-IDF. Install Git, then retry.")
        versions = run_tool([base, "-I", "-B", "-c", "import sys; print(sys.version.split()[0])"],
                            cwd=root, cancelled=cancelled, capture=True)
        report(f"Using the application’s private Python {versions[-1]}.")
        report(f"Downloading ESP-IDF {IDF_VERSION} and MicroPython {MICROPYTHON_VERSION}…")
        idf = _checkout(root, "esp-idf", _IDF_SOURCE, git, env, report, cancelled)
        mp = _checkout(root, "micropython", _MP_SOURCE, git, env, report, cancelled)
        _prepare_idf_submodules(git, idf, env, report, cancelled)
        report("Installing ESP-IDF tools for ESP32 and ESP32-S3…")
        tools = [base, "-E", "-s", "-B", "-u", idf / "tools/idf_tools.py"]
        run_tool([*tools, "install", "--targets", ",".join(CHIPS)],
                 cwd=idf, environment=env, report=report, cancelled=cancelled, timeout=1200)
        if sys.platform != "win32":
            run_tool([*tools, "install", "--targets", ",".join(CHIPS), "cmake", "ninja"],
                     cwd=idf, environment=env, report=report, cancelled=cancelled, timeout=600)
        python = venv_python(root / "python")
        if not python.is_file():
            # The official installer refuses to create its own environment from
            # a venv. Create it with our private host interpreter first.
            run_tool([base, "-I", "-B", "-m", "venv", root / "python"],
                     cwd=root, environment=env, report=report, cancelled=cancelled, timeout=180)
        _ensure_idf_python_version(root)
        run_tool([*tools, "install-python-env", "--features=core"],
                 cwd=idf, environment=env, report=report, cancelled=cancelled, timeout=600)
        _pip_install(python, [MPY_CROSS], cwd=root, report=report, cancelled=cancelled)
        activated = _idf_export(root, base, env, cancelled)
        version = run_tool([python, "-E", "-s", "-B", idf / "tools/idf.py", "--version"],
                           cwd=root, environment=activated, cancelled=cancelled, capture=True)
        if not any(IDF_VERSION in line for line in version):
            raise RuntimeError(f"ESP-IDF did not report {IDF_VERSION}.")
        port = mp / "ports/esp32"
        for board in ("ESP32_GENERIC", "ESP32_GENERIC_S3"):
            setup = root / "builds" / board / "submodules"
            run_tool([*_idf_command(root, board, setup), "-D", "UPDATE_SUBMODULES=1", "reconfigure"],
                     cwd=port, environment=activated, report=report, cancelled=cancelled, timeout=600)
        _write_record(root / "ready.json", dict(_SETUP_RECEIPT, base=str(base)))


@contextmanager
def idf_firmware(board: str, *, report, cancelled):
    """Build the upstream runtime and yield the exact IDF project/flash command."""
    root = tool_store()
    with _idf_lock(root):
        if not idf_ready():
            raise RuntimeError("Install ESP-IDF from Settings to build MicroPython firmware.")
        _ensure_idf_python_version(root)
        port = root / "micropython/ports/esp32"
        build = root / "builds" / board / "firmware"
        env = _idf_export(root, private_python(), _idf_environment(root), cancelled)
        command = _idf_command(root, board, build)
        compiler = run_tool([command[0], "-I", "-B", "-c", "from mpy_cross import mpy_cross; print(mpy_cross)"],
                            cwd=port, environment=env, cancelled=cancelled, capture=True)
        env["MICROPY_MPYCROSS"] = compiler[-1]
        env["MICROPY_MAINTAINER_BUILD"] = "1"
        report(f"Building MicroPython {MICROPYTHON_VERSION} for {board} with ESP-IDF {IDF_VERSION}…")
        run_tool([*command, "reconfigure"], cwd=port, environment=env, report=report,
                 cancelled=cancelled, timeout=600)
        from main.core.build_resources import get_optimal_compiler_jobs
        cmake = shutil.which("cmake", path=env["PATH"])
        if not cmake:
            raise RuntimeError("CMake is missing from the ESP-IDF environment. Run the optional setup again.")
        jobs = get_optimal_compiler_jobs(storage_paths=(root,))
        run_tool([cmake, "--build", build, "--parallel", str(jobs)], cwd=port, environment=env,
                 report=report, cancelled=cancelled, timeout=1800)
        run_tool([command[0], "-E", "-s", "-B", port / "makeimg.py",
                  build / "sdkconfig", build / "bootloader/bootloader.bin",
                  build / "partition_table/partition-table.bin", build / "micropython.bin",
                  build / "firmware.bin", build / "micropython.uf2"],
                 cwd=port, environment=env, report=report, cancelled=cancelled)
        yield command, port, env, build


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Prepare a sketch's pinned MicroPython tools in Bootstrap.")
    parser.add_argument("--prepare-project-tools", type=Path, required=True)
    raise SystemExit(_prepare_project_packages(parser.parse_args().prepare_project_tools))
