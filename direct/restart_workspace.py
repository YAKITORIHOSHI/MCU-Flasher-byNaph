"""Wait for a saved workspace to exit, then reopen it through the host launcher."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def restart(parent_pid, project="", reopen=False, *, install_esp_idf=False, install_arduino=False):
    import psutil
    try:
        parent = psutil.Process(int(parent_pid))
        parent.wait(timeout=60)
    except psutil.NoSuchProcess:
        pass
    except psutil.TimeoutExpired:
        return 1
    environment = os.environ.copy()
    for key in ("PYTHONHOME", "PYTHONPATH", "MCU_FLASHER_WORKSPACE_RUNTIME",
                "MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_APP_ROOT", "PIP_NO_INDEX"):
        environment.pop(key, None)
    if sys.platform == "win32":
        system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/wscript.exe"
        command = [str(system), str(ROOT / "direct/windows/run.vbs")]
        options = {"creationflags": subprocess.CREATE_NO_WINDOW}
    else:
        # A relaunch from the desktop shows refusals the way its menu entry does.
        command = ["bash", str(ROOT / "direct/ubuntu/run.sh")]
        if reopen or install_esp_idf or install_arduino:
            command.append("--desktop")
        options = {"start_new_session": True}
    if install_esp_idf:
        command.append("--install-esp-idf")
    elif install_arduino:
        command.append("--install-arduino")
    elif not reopen:
        command.append("--repair")
    if project:
        command.extend(("--project", str(project)))
    subprocess.Popen(command, cwd=ROOT, env=environment, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent", type=int, required=True)
    parser.add_argument("--project", default="")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--reopen", action="store_true", help="Relaunch normally instead of repairing")
    modes.add_argument("--install-esp-idf", action="store_true", help="Install ESP-IDF in Bootstrap before reopening")
    modes.add_argument("--install-arduino", action="store_true",
                       help="Install the Standard Arduino tools in Bootstrap before reopening")
    arguments = parser.parse_args()
    raise SystemExit(restart(arguments.parent, arguments.project, arguments.reopen,
                             install_esp_idf=arguments.install_esp_idf,
                             install_arduino=arguments.install_arduino))
