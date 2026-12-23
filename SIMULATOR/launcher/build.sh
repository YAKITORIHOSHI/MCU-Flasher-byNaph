#!/usr/bin/env bash
# Build the simulator's executables on Ubuntu 24.04 (x86-64): packages gcc, mono-mcs and libmono-system-windows-forms4.0-cil.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
out="$(dirname "$here")"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
cc -std=c11 -O2 -Wall -Wextra -Wpedantic -Werror -D_FORTIFY_SOURCE=2 -fPIE -pie -s -Wl,-z,relro,-z,now \
    -Wl,--build-id=none "$here/linux.c" -o "$work/linux"
for name in UBUNTU LINUX_MINT FEDORA; do install -m 0755 "$work/linux" "$out/$name"; done
mcs -nologo -target:winexe -platform:x64 -optimize+ -r:System.Windows.Forms.dll -r:System.Drawing.dll \
    -win32icon:"$out/../src/assets/simulator_icon.ico" -out:"$work/WINDOWS.exe" "$here/windows.cs"
install -m 0755 "$work/WINDOWS.exe" "$out/WINDOWS.exe"
