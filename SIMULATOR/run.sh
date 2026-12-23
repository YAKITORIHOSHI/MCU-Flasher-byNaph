#!/usr/bin/env bash
# Start MCU Simulator on Linux. UBUNTU, LINUX_MINT, FEDORA and the menu entry start this too.
#   ./run.sh [--board BOARD] [firmware]    setup checks and installs what is missing, then the simulator opens
#   ./run.sh --setup [esp32]               setup only, in this terminal; with esp32, also the ESP32 compiler
set -euo pipefail

fail() {
    printf '%s\n' "$1" >&2
    if [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] && command -v zenity >/dev/null 2>&1; then
        zenity --error --title='MCU Simulator BETA' --width=520 --no-markup --text="$1" 2>/dev/null || true
    fi
    exit 1
}

here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
[[ "$(uname -sm)" == 'Linux x86_64' ]] ||
    fail 'MCU Simulator runs on 64-bit AMD and Intel computers (AMD64) with Windows or Linux. ARM is not supported.'
# The system's own Python: it matches the system's libraries, which another Python on the PATH may not.
for python in /usr/bin/python3 "$(command -v python3 || true)"; do
    if [[ -x "$python" ]] && "$python" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
        exec "$python" -B "$here/mcu_simulator/bootstrap.py" "$@"
    fi
done
fail 'MCU Simulator needs Python 3.10 or newer. Install the python3 package, then start it again.'
