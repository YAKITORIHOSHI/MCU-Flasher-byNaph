#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mcu_flash_gui.py — Root entry point for MCU Flasher by Naph.
Delegates directly to main.mcu_flash_gui.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Ensure root and main are on sys.path
_ROOT = Path(__file__).resolve().parent
_MAIN_DIR = _ROOT / "main"
_MODULES_DIR = _ROOT / "src" / "modules"

_ENV_SITE = _ROOT / "env" / "Lib" / "site-packages"

for _p in (_ROOT, _MAIN_DIR, _MODULES_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

if sys.platform == "win32" and _ENV_SITE.is_dir() and str(_ENV_SITE) not in sys.path:
    sys.path.insert(0, str(_ENV_SITE))

from src.modules.ubuntu_release import enforce_supported_ubuntu
if not enforce_supported_ubuntu():
    raise SystemExit(1)

# After admission: a refused host must not gain any per-user state.
from src.modules.bytecode_cache import enable as _enable_bytecode_cache
_enable_bytecode_cache()

# Check hardware before runtime handoff or importing any GUI/backend services.
from src.modules.runtime_resources import enforce_minimum_cpu_requirement

if not enforce_minimum_cpu_requirement():
    raise SystemExit(1)

# Strict enforcement: NEVER run with system/desktop Python
from src.modules.private_python_guard import enforce_private_python
enforce_private_python()

# A Linux account that joined dialout after signing in gets it now, not at the next sign-in.
from src.modules.platform_runtime import keep_files_private_to_group, regain_serial_group
regain_serial_group()
keep_files_private_to_group()

from src.modules.offline_runtime import activate
from src.modules.offline_mode import offline_enabled
activate(offline_enabled())

# Hide background subprocess consoles on Windows
if sys.platform == "win32":
    try:
        from win_subprocess_hide import install, install_venv_site_hook
        install()
        install_venv_site_hook(_ROOT)
    except Exception:
        pass

from main.mcu_flash_gui import main

if __name__ == "__main__":
    sys.exit(main())
