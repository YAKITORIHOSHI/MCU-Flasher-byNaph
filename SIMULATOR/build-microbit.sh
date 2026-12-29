#!/usr/bin/env bash
# Build what the simulated micro:bit runs beside Arduino's core: its own runtime (Lancaster University's DAL with ARM's
# mbed library) as a ready library, and MicroPython's release for the board.
#   ./build-microbit.sh [folder of arm-none-eabi-g++]      on Linux; the default is the Simulator's own compiler
# The result is prebuilt/microbit.zip, which the simulator's setup unpacks. Everything in it is free software: the licenses
# are inside. Nordic's Bluetooth stack is not, so microbit_dal/stand-ins answers for it.
set -euo pipefail

simulator_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
compiler="${1:-$simulator_dir/.runtime/linux-amd64/arm-gcc/bin}/arm-none-eabi-"
work="$(mktemp -d "${TMPDIR:-/tmp}/mcu-sim-microbit.XXXXXX")"
trap 'rm -rf -- "$work"' EXIT
fetch() {  # repository, commit, folder
    git init -q "$work/$3"
    git -C "$work/$3" fetch -q --depth 1 "https://github.com/lancaster-university/$1.git" "$2"
    git -C "$work/$3" checkout -q FETCH_HEAD
}
fetch microbit-dal 2443bebacee0eee8d57d032a3d9617c87f50232e dal        # v2.2.0-rc6
fetch microbit 1d1baa561f82ab0d16d1916b0026955c67d95e74 microbit       # v2.2.0-rc6
fetch mbed-classic 03f4fbc2530071f145b2eb11a7651c93e6dc15e4 mbed       # microbit_hfclk+mb6, the one that this DAL asks for
micropython=https://github.com/bbcmicrobit/micropython
curl -fsSL -o "$work/micropython.hex" "$micropython/releases/download/v1.1.1/micropython-microbit-v1.1.1.hex"
echo "d3686e669677d456ece9d206a44b8acbe73ddf73e1a3211ff89b93972b953152  $work/micropython.hex" | sha256sum -c --quiet
git init -q "$work/micropython" && git -C "$work/micropython" fetch -q --depth 1 "$micropython.git" v1.1.1
git -C "$work/micropython" show FETCH_HEAD:LICENSE > "$work/micropython.license"

out="$work/out" platform="$work/out/dal/hardware/dal/1"
mkdir -p "$platform/dal/include" "$out/micropython" "$out/licenses" "$work/objects"
cp -r "$simulator_dir/microbit_dal/platform/." "$platform/"
include="$platform/dal/include"

# Of mbed's many boards, only the parts for this chip. One flat folder of headers keeps every path short on Windows.
wanted='TARGET_(NORDIC|NRF51_MICROBIT|MCU_NRF51822|MCU_NRF51_16K|MCU_NORDIC_16K|MCU_NRF51_16K_S110)'
chip="$(cd "$work/mbed" && find api common hal targets -type f | grep -Ev '/softdevice|/Lib/' |
        awk -F/ -v wanted="^$wanted\$" '{ for (i = 1; i < NF; i++) if ($i ~ /^TARGET_/ && $i !~ wanted || $i ~ /^TOOLCHAIN_/ && $i != "TOOLCHAIN_GCC_ARM") next; print }')"
headers() { while read -r file; do cp --update=none "$1/$file" "$include/"; done; }
grep '\.h$' <<< "$chip" | headers "$work/mbed"
(cd "$work" && find dal/inc microbit/inc -name '*.h' ! -path '*/bluetooth/*') | headers "$work"
# The Bluetooth names that the runtime reports events with are plain numbers, so sketches may go on using them.
cp "$work"/dal/inc/bluetooth/{ExternalEvents,MESEvents}.h "$simulator_dir"/microbit_dal/stand-ins/*.h "$include/"
cp "$simulator_dir/microbit_dal/stand-ins/bluetooth.cpp" "$work/"

printf '%s\n' -DNRF51 -DTARGET_NORDIC -DTARGET_M0 -D__MBED__=1 -DMCU_NORDIC_16K -DTARGET_NRF51_MICROBIT -DTARGET_MCU_NRF51822 \
    -DTARGET_MCU_NORDIC_16K -DTARGET_MCU_NRF51_16K_S110 -DTARGET_NRF_LFCLK_RC -D__CORTEX_M0 -DARM_MATH_CM0 -D__thumb2__ \
    -DTOOLCHAIN_GCC -DTOOLCHAIN_GCC_ARM > "$platform/dal/flags"
common=(-mcpu=cortex-m0 -mthumb -c -Os -w -ffunction-sections -fdata-sections "@$platform/dal/flags" "-I$include"
        -include "$include/simulator_dal.h" "-ffile-prefix-map=$work=.")
cxx=("${compiler}g++" "${common[@]}" -std=c++11 -fwrapv -fno-rtti -fno-exceptions -fno-unwind-tables -fno-threadsafe-statics)
{
    grep -E '\.(c|cpp)$' <<< "$chip" | sed 's|^|mbed/|'
    (cd "$work" && ls dal/source/{core,types,drivers}/*.cpp microbit/source/*.cpp bluetooth.cpp)
} > "$work/sources"
compile() {
    object="$work/objects/$(tr / _ <<< "$1").o"
    case "$1" in
        *.cpp) "${cxx[@]}" "$work/$1" -o "$object" ;;
        *) "${compiler}gcc" "${common[@]}" -std=gnu99 "$work/$1" -o "$object" ;;
    esac
}
running=0
while read -r source; do
    compile "$source" &
    if (( ++running >= 4 )); then wait -n; (( running-- )); fi
done < "$work/sources"
while (( running-- > 0 )); do wait -n; done
"${compiler}gcc" -mcpu=cortex-m0 -mthumb -c -x assembler-with-cpp "$work/dal/source/asm/CortexContextSwitch.s.gcc" -o "$work/objects/switch.o"
cmsis="$work/mbed/targets/cmsis/TARGET_NORDIC/TARGET_MCU_NRF51822/TOOLCHAIN_GCC_ARM"
"${compiler}gcc" "${common[@]}" "$cmsis/startup_NRF51822.S" -o "$platform/dal/startup.o"
"${compiler}gcc" "${common[@]}" "$simulator_dir/microbit_dal/stand-ins/settings.c" -o "$platform/dal/settings.o"
"${compiler}ar" rcsD "$platform/dal/libdal.a" "$work"/objects/*.o
"${compiler}strip" --strip-debug --enable-deterministic-archives "$platform/dal/libdal.a" "$platform/dal/startup.o"
# Without the Bluetooth stack in front of it, the program starts where the chip does. The runtime keeps its own settings
# in the pages above 0x3BC00, and uses the memory below 0x20002000 as a second heap, as on the board.
sed -E 's/(FLASH \(rx\) : ORIGIN = )0x[0-9A-Fa-f]+, LENGTH = 0x[0-9A-Fa-f]+/\10x00000000, LENGTH = 0x3BC00\n  SETTINGS (r) : ORIGIN = 0x0003BC00, LENGTH = 0x400/
        s/^SECTIONS\s*$/SECTIONS { .settings : { KEEP(*(.settings)) } > SETTINGS }\n&/' \
    "$cmsis/TARGET_MCU_NRF51_16K_S110/NRF51822.ld" > "$platform/dal/microbit.ld"
grep -q 'ORIGIN = 0x00000000, LENGTH = 0x3BC00' "$platform/dal/microbit.ld" && grep -q '\.settings' "$platform/dal/microbit.ld"

cp "$work/micropython.hex" "$out/micropython/microbit.hex"
cp "$work/dal/LICENSE" "$out/licenses/microbit-dal.txt"
cp "$work/micropython.license" "$out/licenses/micropython.txt"
curl -fsSL -o "$out/licenses/mbed-classic.txt" https://raw.githubusercontent.com/ARMmbed/mbed-os/mbed_lib_rev127/LICENSE
find "$out" -exec touch -h -d '2026-01-01 UTC' {} +
target="$simulator_dir/prebuilt/microbit.zip"
rm -f "$target"
(cd "$out" && find . -type f | LC_ALL=C sort | TZ=UTC zip -q -X -9 "$target" -@)
printf 'Wrote %s, %s bytes\n' "$target" "$(stat -c %s "$target")"
