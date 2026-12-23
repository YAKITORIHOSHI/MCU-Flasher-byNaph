#!/usr/bin/env bash
# Start MCU Simulator on Linux. UBUNTU, LINUX_MINT, FEDORA and the menu entry start this too.
#   ./run.sh [--board BOARD] [firmware]    update, install what is missing, then open the simulator
#   ./run.sh --setup [esp32]               update and set up in this terminal, with the ESP32 compiler if requested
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
# Only the system's own Python: never one that was installed beside it, whatever the PATH says.
/usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null ||
    fail 'MCU Simulator needs Python 3.10 or newer. Install the python3 package, then start it again.'
exec /usr/bin/python3 -B "$here/mcu_simulator/bootstrap.py" "$@"
