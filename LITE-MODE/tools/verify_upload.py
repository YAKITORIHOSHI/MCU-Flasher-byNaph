#!/usr/bin/env python3
"""Hardware-free check that Lite's uploads may use the main app's Python, and no other one.

Lite runs a copy of the backend from its state folder. A copy that looked for the app's Python beside itself
refused every wired ESP32 upload on Linux. This builds a small app folder of its own, with a real Python
environment and a stand-in esptool, and starts the backend copy as the worker does. Any Python can run it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = ROOT.parent
ESPTOOL = """import json, sys
from src.modules.private_python_guard import is_running_private_python
print(json.dumps({"arguments": sys.argv[1:], "private": is_running_private_python()}))
"""
# worker.main() up to the backend's first import, then the question every esptool command starts with.
PROBE = """import json, os, subprocess, sys
from pathlib import Path
application, pretend = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, str(application / "LITE-MODE" / "python"))
from isolation import child_setup, environment, state_directory
from worker import ORIGINAL, snapshot_engine
assert ORIGINAL == application, ORIGINAL
state = state_directory()
state.mkdir(parents=True, exist_ok=True)
engine = snapshot_engine(ORIGINAL, state)
os.environ.update(environment(state))
sys.path.insert(0, str(engine))
child_setup()
from src.modules import private_python_guard as guard
from main.platforms import ubuntu_esptool
if pretend:
    sys.executable = pretend
answer = {"engine": Path(guard.__file__).is_relative_to(engine), "private": guard.is_running_private_python()}
if sys.platform != "win32":
    try:
        command = ubuntu_esptool.esptool_command()
    except RuntimeError as exc:
        answer["refused"] = str(exc)
    else:
        child = subprocess.run([*command, "write-flash", "0x0", "firmware.bin"], capture_output=True, text=True,
                               timeout=60, check=False)
        answer["esptool"] = json.loads(child.stdout) if child.returncode == 0 else child.stderr
print("ANSWER" + json.dumps(answer))
"""


def application(folder):
    """An app folder with the files that Lite's backend copy is made from, and no Python yet."""
    for pattern in ("main/**/*.py", "src/modules/*.py", "src/dbs/*.py", "LITE-MODE/python/*.py"):
        for source in ORIGINAL.glob(pattern):
            if "__pycache__" not in source.parts:
                target = folder / source.relative_to(ORIGINAL)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
    return folder


def linux_python(folder):
    """A real environment, as Bootstrap makes it, whose esptool only reports how it was started."""
    import venv  # Absent from the app's own Python for Windows, where nothing here asks for it.
    venv.EnvBuilder(symlinks=True).create(folder)
    package = next((folder / "lib").glob("python3*/site-packages")) / "esptool"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "__main__.py").write_text(ESPTOOL, encoding="utf-8")
    return folder / "bin" / "python"


def ask(python, app, *, pretend="", state=None):
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PYTHON", "MCU_", "PLATFORMIO_"))}
    if state is not None:
        env["MCU_LITE_STATE"] = str(state)
    result = subprocess.run([str(python), "-B", "-c", PROBE, str(app), str(pretend)], cwd=app / "LITE-MODE", env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    lines = [line for line in result.stdout.splitlines() if line.startswith("ANSWER")]
    if result.returncode or not lines:
        raise AssertionError(f"The backend copy did not start:\n{result.stdout}{result.stderr}")
    return json.loads(lines[-1].removeprefix("ANSWER"))


def main():
    scratch = ROOT / "temp"
    scratch.mkdir(exist_ok=True)
    checks = []

    def check(condition, name, detail=""):
        if not condition:
            raise AssertionError(f"{name}: {detail}" if detail else name)
        checks.append(name)
        print("PASS", name)

    with tempfile.TemporaryDirectory(prefix="upload-", dir=scratch) as temporary:
        base = Path(temporary).resolve()
        app = application(base / "app")
        if sys.platform == "win32":
            # Windows tells the app's Python by where python.exe stands.
            for name in ("src/_python/python.exe", "src/_python/pythonw.exe", "env/Scripts/python.exe"):
                answer = ask(sys.executable, app, pretend=app / name)
                check(answer["engine"] and answer["private"], f"Lite's backend copy takes the main app's {name}", answer)
            for foreign in (base / "other/src/_python/python.exe",
                            app / "src/.user-data/windows/lite/engine/env/Scripts/python.exe"):
                answer = ask(sys.executable, app, pretend=foreign)
                check(not answer["private"], f"Lite's backend copy refuses a Python at {foreign.relative_to(base)}", answer)
        else:
            python = linux_python(app / ".venv-linux")
            for name, state in (("its folder inside the app", None), ("a folder of its own", base / "state")):
                answer = ask(python, app, state=state)
                check(answer["engine"] and answer["private"] and "refused" not in answer,
                      f"with its state in {name}, Lite's backend copy takes the main app's Python", answer)
                check(answer.get("esptool") == {"arguments": ["write-flash", "0x0", "firmware.bin"], "private": True},
                      f"with its state in {name}, an ESP32 upload starts the app's own esptool", answer)
            foreign = linux_python(base / "other" / ".venv-linux")
            planted = linux_python(app / "src/.user-data/linux/lite/engine/.venv-linux")
            for name, other in (("another app folder's Python", foreign), ("a Python inside the backend copy", planted),
                                ("the computer's own Python", Path(sys.base_prefix) / "bin/python3")):
                answer = ask(other, app)
                check(not answer["private"] and "private Python" in answer.get("refused", ""),
                      f"an ESP32 upload still refuses {name}", answer)
    print(f"\n{len(checks)} upload runtime checks passed. No downloads or device access.")


if __name__ == "__main__":
    main()
