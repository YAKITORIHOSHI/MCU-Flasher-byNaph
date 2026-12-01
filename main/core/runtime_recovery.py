"""Recognize dependency failures that the host Bootstrap can repair."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

_RUNTIME_MODULES = frozenset({
    "PySide6", "shiboken6", "psutil", "requests", "serial", "urllib3",
    "certifi", "charset_normalizer", "idna",
})


def bootstrap_can_repair(error: Exception) -> bool:
    """Wrong source imports and user files must not trigger installer recovery."""
    name = str(getattr(error, "name", "") or "").split(".", 1)[0]
    if isinstance(error, ModuleNotFoundError):
        return name in _RUNTIME_MODULES
    if not isinstance(error, (ImportError, OSError)):
        return False
    message = str(error).casefold()
    loader_failure = any(marker in message for marker in (
        "dll load failed", "cannot open shared object file", "library not loaded",
        "could not load library", "failed to load library",
    ))
    known_runtime = name in _RUNTIME_MODULES or any(
        module.casefold() in message for module in ("PySide6", "shiboken6")
    )
    return loader_failure and known_runtime


def start_workspace_restart(app_root: Path, *, project="", mode="") -> subprocess.Popen:
    """Start the helper that will open the launcher after this process exits."""
    environment = os.environ.copy()
    for key in ("PYTHONHOME", "PYTHONPATH", "MCU_FLASHER_WORKSPACE_RUNTIME",
                "MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_APP_ROOT", "PIP_NO_INDEX"):
        environment.pop(key, None)
    command = [sys.executable, "-B", str(app_root / "direct/restart_workspace.py"), "--parent", str(os.getpid())]
    if mode:
        command.append(mode)
    command.extend(("--project", str(project)))
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
    return subprocess.Popen(command, cwd=app_root, env=environment, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
