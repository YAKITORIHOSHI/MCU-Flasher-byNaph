#!/usr/bin/env bash
# Build MicroPython for the emulated ESP32 boards. It is MicroPython's own generic firmware for each chip, with the
# simulator's radio, I2C and SPI linked into it (mcu_simulator/esp32_link/micropython.c) and the board in micropython/.
#   ./build-micropython.sh [folder that keeps the downloads, 2.2 GB]      on 64-bit Linux with cmake, ninja, git and python3-venv
# The result is prebuilt/micropython.zip. The app reads it as it is. The versions are MCU Flasher's own, from
# ../src/modules/micropython_tools.py, so a sketch meets the same MicroPython here and on a real board.
set -euo pipefail

simulator_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
jobs="${MCU_SIM_BUILD_JOBS:-$(nproc)}"
work="$(mktemp -d "${TMPDIR:-/tmp}/mcu-sim-micropython.XXXXXX")"
trap 'rm -rf -- "$work"' EXIT
downloads="${1:-$work/downloads}"
mkdir -p "$downloads" "$work/rom" "$work/out"
downloads="$(cd "$downloads" && pwd)"

github=https://github.com
fetch() {  # SHA-256, address
    local file="$downloads/${2##*/}"
    if ! echo "$1  $file" | sha256sum -c --quiet 2>/dev/null; then
        curl -fL --retry 3 -o "$file" "$2"
        echo "$1  $file" | sha256sum -c --quiet
    fi
}
toolchains="$github/espressif/crosstool-NG/releases/download/esp-14.2.0_20251107"
fetch 2c7b0f38185a74eac04f1a7c7e09786cac5e271f76ffc4e672c2e5735e626e1d "$github/espressif/esp-idf/releases/download/v5.5.2/esp-idf-v5.5.2.zip"
fetch d925a7c664e79a2bdf3dfcb285ba5e2237041cc35a0bd4ee573b6c5711efeca0 "$github/micropython/micropython/releases/download/v1.29.0/micropython-1.29.0.tar.xz"
fetch b0065b3b28d2b5d3bf4868f2fda6bc95d6081025583d1c17b286884bead0305d "$toolchains/xtensa-esp-elf-14.2.0_20251107-x86_64-linux-gnu.tar.xz"
fetch 1d3a1b6a064686d9b77c4db7731f82e26c072e312e27969c45fe96410ecb2671 "$toolchains/riscv32-esp-elf-14.2.0_20251107-x86_64-linux-gnu.tar.xz"
fetch d13a808365b78465fa6591636dfbbb9604d9d15a397c3d9cd22626d54828ac2c "$github/espressif/binutils-gdb/releases/download/esp32ulp-elf-2.38_20240113/esp32ulp-elf-2.38_20240113-linux-amd64.tar.gz"
fetch 921f000164a421c7628fbfee55b173384aafaa51883adc65cd27bf9b0af9e9a9 "$github/espressif/esp-rom-elfs/releases/download/20241011/esp-rom-elfs-20241011.tar.gz"
unzip -q "$downloads/esp-idf-v5.5.2.zip" -d "$work"
for archive in "$downloads"/{micropython-1.29.0,xtensa-esp-elf-*,riscv32-esp-elf-*,esp32ulp-elf-*}.tar.?z; do tar -xf "$archive" -C "$work"; done
tar -xf "$downloads/esp-rom-elfs-20241011.tar.gz" -C "$work/rom"
# Espressif's component manager would get this one part from a server of its own. It is the version that MicroPython asks for.
git init -q "$work/protocols"
git -C "$work/protocols" fetch -q --depth 1 "$github/espressif/esp-protocols.git" 5d69d3f0ac34da638e8cb99eacb19d5b862afa8b  # mdns-v1.3.2
git -C "$work/protocols" checkout -q FETCH_HEAD

export IDF_PATH="$work/esp-idf-v5.5.2" ESP_IDF_VERSION=5.5 ESP_ROM_ELF_DIR="$work/rom/" IDF_COMPONENT_MANAGER=0 IDF_PYTHON_ENV_PATH="$work/python"
python3 -m venv "$work/python"
grep -v component-manager "$IDF_PATH/tools/requirements/requirements.core.txt" > "$work/requirements.txt"
"$work/python/bin/pip" -q --disable-pip-version-check install -r "$work/requirements.txt" 'idf-component-manager>=2.2' 'esptool<5'
export PATH="$work/python/bin:$work/xtensa-esp-elf/bin:$work/riscv32-esp-elf/bin:$work/esp32ulp-elf/bin:$IDF_PATH/tools:$PATH"

source="$work/micropython-1.29.0"
change() {  # file below MicroPython, sed expression, what must stand there afterwards
    sed -i -E "$2" "$source/$1"
    grep -qF "$3" "$source/$1"
}
# The bus that a sketch makes of any two pins (SoftI2C) goes to the simulator like the chip's own.
change extmod/machine_i2c.c 's/^(static const mp_machine_i2c_p_t mp_machine_soft_i2c_p = \{)/int simulator_soft_i2c_transfer(mp_obj_base_t *, uint16_t, size_t, mp_machine_i2c_buf_t *, unsigned int);\n\1/; s/\.transfer = mp_machine_soft_i2c_transfer,/.transfer = simulator_soft_i2c_transfer,/' '.transfer = simulator_soft_i2c_transfer,'
# One Ethernet chip of the ESP32 also comes from that server. No board here has it.
change ports/esp32/modnetwork.h 's/(#define PHY_LAN867X_ENABLED) .*/\1 (0)/' '#define PHY_LAN867X_ENABLED (0)'
change ports/esp32/esp32_common.cmake '/^list\(APPEND IDF_COMPONENTS/,/^\)/s/^    app_update$/    mdns\n    app_update/' '    mdns'
cp "$simulator_dir/micropython/inisetup.py" "$source/ports/esp32/modules/inisetup.py"
SOURCE_DATE_EPOCH="$(stat -c %Y "$source/py/mpconfig.h")"  # the date of the release, which its first line shows
export SOURCE_DATE_EPOCH

wrap="$(cd "$simulator_dir/mcu_simulator" && python3 -c 'from sim import esp_link; print(esp_link.linker_options(micropython=True))')"
make -C "$source/mpy-cross" -j "$jobs" > "$work/log" 2>&1 || { tail -n 40 "$work/log"; exit 1; }
for chip in esp32 esp32s3 esp32c3; do
    printf 'MicroPython for the %s…\n' "$chip"
    { cmake -G Ninja -S "$source/ports/esp32" -B "$work/$chip" -DPYTHON="$work/python/bin/python" -DPYTHON_DEPS_CHECKED=1 -DESP_PLATFORM=1 \
          -DMICROPY_BOARD=SIMULATOR -DMICROPY_BOARD_DIR="$simulator_dir/micropython" -DSIMULATOR_CHIP="$chip" \
          -DUSER_C_MODULES="$simulator_dir/micropython/micropython.cmake" -DSIMULATOR_WRAP="$wrap" \
          -DEXTRA_COMPONENT_DIRS="$work/protocols/components/mdns" && cmake --build "$work/$chip" -j "$jobs"; } > "$work/log" 2>&1 ||
        { grep -m 5 -E ' error|Error' "$work/log" || true; tail -n 20 "$work/log"; exit 1; }
    python3 - "$work/$chip" "$work/out/$chip.bin" <<'PYTHON'
import json, pathlib, sys
folder, image = pathlib.Path(sys.argv[1]), bytearray()
for offset, file in sorted((int(offset, 0), file) for offset, file in json.loads((folder / "flasher_args.json").read_text())["flash_files"].items()):
    image += b"\xff" * (offset - len(image)) + (folder / file).read_bytes()
pathlib.Path(sys.argv[2]).write_bytes(image)
PYTHON
done

mkdir "$work/out/licenses"
cp "$source/LICENSE" "$work/out/licenses/micropython.txt"
cp "$IDF_PATH/LICENSE" "$work/out/licenses/esp-idf.txt"
# What it was made of, so that a test can tell when it has to be made again.
(cd "$simulator_dir" && cat mcu_simulator/esp32_link/{link,micropython}.c micropython/* | tr -d '\r' | sha256sum | cut -c 1-64) > "$work/out/sources.sha256"
find "$work/out" -exec touch -h -d '2026-01-01 UTC' {} +
target="$simulator_dir/prebuilt/micropython.zip"
rm -f "$target"
(cd "$work/out" && find . -type f | LC_ALL=C sort | TZ=UTC zip -q -X -9 "$target" -@)
printf 'Wrote %s, %s bytes\n' "$target" "$(stat -c %s "$target")"
