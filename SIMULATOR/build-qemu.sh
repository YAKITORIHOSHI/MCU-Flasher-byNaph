#!/usr/bin/env bash
# Build the simulator's ESP32 emulators from Espressif's QEMU with esp32-gpio.patch, which wires the pins.
#   ./build-qemu.sh linux|windows      on Ubuntu 24.04 (x86-64), whose glibc 2.39 is the oldest one supported
# The result is prebuilt/qemu-<system>-amd64.zip, which the simulator's setup unpacks. Each emulator is one file
# that needs nothing else installed. Packages, with deb-src lines in APT for the Windows build:
#   build-essential git pkg-config python3-venv ninja-build meson flex bison zip libglib2.0-dev libgcrypt20-dev
#   libgpg-error-dev zlib1g-dev libpcre2-dev, and for Windows: dpkg-dev autoconf automake libtool libltdl-dev
#   gcc-mingw-w64-x86-64 g++-mingw-w64-x86-64 libz-mingw-w64-dev libgcrypt-mingw-w64-dev libgpg-error-mingw-w64-dev
set -euo pipefail

simulator_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
qemu_release=esp-develop-9.2.2-20261109
qemu_revision=7411393a2f61e6f0b05af00276d30780769e0839
jobs="${MCU_SIM_BUILD_JOBS:-6}"
system="${1:-}"
if [[ $(uname -sm) != 'Linux x86_64' || ! $system =~ ^(linux|windows)$ ]]; then
    printf 'Usage, on Linux x86-64: %s linux|windows\n' "$0" >&2
    exit 1
fi
work="$(mktemp -d "${TMPDIR:-/tmp}/mcu-sim-qemu.XXXXXX")"
trap 'rm -rf -- "$work"' EXIT
exe=
options=(--prefix=/qemu --bindir=/qemu/bin --datadir=/qemu/share
         --without-default-features --enable-gcrypt --enable-fdt=internal --disable-pixman --disable-slirp
         --disable-werror --disable-docs)
strip=(strip)

windows_libraries() {
    local host=$1 prefix="$work/prefix" glib
    mkdir -p "$prefix/lib/pkgconfig" "$prefix/lib/glib-2.0/include" "$prefix/include/glib-2.0/glib" \
        "$prefix/include/glib-2.0/gmodule" "$work/bin" "$work/libraries"
    # QEMU looks for a pkg-config with the target's name. It must see only the Windows libraries.
    printf '#!/bin/sh\nexec pkg-config "$@"\n' > "$work/bin/$host-pkg-config"
    chmod +x "$work/bin/$host-pkg-config"
    export PATH="$work/bin:$PATH" PKG_CONFIG_LIBDIR="$prefix/lib/pkgconfig:/usr/$host/lib/pkgconfig"
    cat > "$work/cross.txt" <<CROSS
[binaries]
c = '$host-gcc-posix'
cpp = '$host-g++-posix'
ar = '$host-ar'
strip = '$host-strip'
windres = '$host-windres'
pkg-config = 'pkg-config'
[properties]
needs_exe_wrapper = true
[host_machine]
system = 'windows'
cpu_family = 'x86_64'
cpu = 'x86_64'
endian = 'little'
CROSS
    cd "$work/libraries"
    apt-get source glib2.0 libffi pcre2
    git clone --depth 1 --branch 0.4 https://github.com/frida/proxy-libintl.git
    (cd pcre2-*/ && ./configure --host="$host" CC="$host-gcc-posix" --prefix="$prefix" --enable-static --disable-shared \
        && make -j "$jobs" libpcre2-8.la \
        && make install-libLTLIBRARIES install-includeHEADERS install-nodist_includeHEADERS install-pkgconfigDATA)
    (cd libffi-*/ && ./autogen.sh && ./configure --host="$host" CC="$host-gcc-posix" --prefix="$prefix" \
        --enable-static --disable-shared --disable-docs && make -j "$jobs" install)
    glib="$(echo "$work"/libraries/glib2.0-*/)"
    cp -r proxy-libintl "$glib/subprojects/"
    meson setup "$work/glib" "$glib" --cross-file "$work/cross.txt" --prefix="$prefix" --libdir=lib \
        -Ddefault_library=static --buildtype=release -Dtests=false -Dintrospection=disabled -Dman-pages=disabled \
        -Ddocumentation=false -Dsysprof=disabled -Dglib_debug=disabled
    # GIO is not needed and does not build with this MinGW, so take the three base libraries by hand.
    ninja -C "$work/glib" -j "$jobs" glib/libglib-2.0.a gthread/libgthread-2.0.a gmodule/libgmodule-2.0.a \
        subprojects/proxy-libintl/libintl.a
    cp "$glib"/glib/*.h "$work"/glib/glib/*.h "$prefix/include/glib-2.0/glib/"
    cp -r "$glib/glib/deprecated" "$prefix/include/glib-2.0/glib/"
    cp "$glib/glib/glib.h" "$glib/gmodule/gmodule.h" "$prefix/include/glib-2.0/"
    cp "$work"/glib/gmodule/*.h "$prefix/include/glib-2.0/gmodule/"
    cp "$work/glib/glib/glibconfig.h" "$prefix/lib/glib-2.0/include/"
    cp "$work"/glib/meson-private/{glib,gthread,gmodule,gmodule-no-export,gmodule-export}-2.0.pc "$prefix/lib/pkgconfig/"
    local archive
    for archive in glib/libglib-2.0.a gthread/libgthread-2.0.a gmodule/libgmodule-2.0.a \
            subprojects/proxy-libintl/libintl.a; do
        # Meson makes thin archives. QEMU's link needs whole ones.
        printf 'CREATE %s\nADDLIB %s\nSAVE\nEND\n' "$prefix/lib/$(basename "$archive")" "$(basename "$archive")" |
            (cd "$work/glib/$(dirname "$archive")" && "$host-ar" -M)
    done
    sed -i 's/^Cflags: /Cflags: -DGLIB_STATIC_COMPILATION -DGMODULE_STATIC_COMPILATION -DPCRE2_STATIC /' \
        "$prefix/lib/pkgconfig/glib-2.0.pc"
}

if [[ $system == windows ]]; then
    host=x86_64-w64-mingw32
    windows_libraries "$host"
    exe=.exe
    strip=("$host-strip")
    options+=(--cross-prefix="$host-" --cc="$host-gcc-posix" --cxx="$host-g++-posix" --static)
else
    # Everything goes into the program, so it runs on any Linux.
    options+=(-Dprefer_static=true)
fi

git clone --depth 1 --branch "$qemu_release" https://github.com/espressif/qemu.git "$work/source"
if [[ $(git -C "$work/source" rev-parse HEAD) != "$qemu_revision" ]]; then
    printf '%s\n' 'The Espressif QEMU release revision has changed.' >&2
    exit 1
fi
# Espressif's build file turns network emulation (slirp) on even when it is disabled. The simulator has no network.
sed -i "s/^if not get_option('slirp').auto() or have_system$/if get_option('slirp').enabled()/" "$work/source/meson.build"
grep -q "^if get_option('slirp').enabled()$" "$work/source/meson.build"
# esp32-gpio.patch is for the ESP32 and ESP32-S3. The ESP32-C3 emulator stays as Espressif makes it.
for arch in riscv32 xtensa; do
    [[ $arch == xtensa ]] && git -C "$work/source" apply "$simulator_dir/esp32-gpio.patch"
    mkdir "$work/$arch"
    cd "$work/$arch"
    ../source/configure --target-list="$arch-softmmu" "${options[@]}"
    ninja -j "$jobs" "qemu-system-$arch$exe"
done

package="$work/package/qemu"
install -d "$package/bin" "$package/share/qemu" "$simulator_dir/prebuilt"
for arch in riscv32 xtensa; do
    "${strip[@]}" -o "$package/bin/qemu-system-$arch$exe" "$work/$arch/qemu-system-$arch$exe"
    chmod 755 "$package/bin/qemu-system-$arch$exe"
done
install -m 0644 ../source/pc-bios/{esp32-v3-rom,esp32-v3-rom-app,esp32s3_rev0_rom,esp32c3-rom}.bin "$package/share/qemu/"
install -m 0644 ../source/COPYING "$simulator_dir/esp32-gpio.patch" "$simulator_dir/build-qemu.sh" "$package/"
printf 'QEMU %s (%s) with esp32-gpio.patch, built by build-qemu.sh.\nSource: https://github.com/espressif/qemu\n' \
    "$qemu_release" "$qemu_revision" > "$package/README.txt"
(cd "$work/package" && zip -9qrX "$work/qemu.zip" qemu)
mv -f -- "$work/qemu.zip" "$simulator_dir/prebuilt/qemu-$system-amd64.zip"
printf 'ESP32 emulators ready in %s\n' "$simulator_dir/prebuilt/qemu-$system-amd64.zip"
