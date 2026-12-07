#!/usr/bin/env python3
"""Package the Xtensa, RISC-V and AVR compilers for the APK.

Android only executes files installed from the APK's native library folder, so
the aarch64 host programs and a glibc runtime go to jniLibs as lib*.so, patched
to load glibc through a fixed path inside the app's private files. Headers and
target libraries go to an asset ZIP that the app unpacks on first start.
Inputs are pinned by SHA-256; reruns are skipped while the stamp matches.
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import venv
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
CACHE = PROJECT / ".toolchain-cache"
JNI = PROJECT / "app/src/main/jniLibs/arm64-v8a"
ASSETS = PROJECT / "app/src/main/assets/toolchain"

TOOLCHAIN = ("https://github.com/espressif/crosstool-NG/releases/download/esp-15.2.0_20251204/"
             "xtensa-esp-elf-15.2.0_20251204-aarch64-linux-gnu.tar.gz",
             "ed724a17824eea095055a43f9be6d802cdbc93b3f439352c2f8fd7b331f7ba7e")
RISCV_TOOLCHAIN = ("https://github.com/espressif/crosstool-NG/releases/download/esp-15.2.0_20251204/"
                   "riscv32-esp-elf-15.2.0_20251204-aarch64-linux-gnu.tar.gz",
                   "79c97ecc6b625429c59f5a960240dff49938ca095503b5094f74da6438b3ef49")
ESP8266_TOOLCHAIN = ("https://github.com/earlephilhower/esp-quick-toolchain/releases/download/3.1.0-gcc10.3/"
                     "aarch64-linux-gnu.xtensa-lx106-elf-e5f9fec.220621.tar.gz",
                     "1c8a1c35a9c94e5b5e28ad44722e37724b8ea6f243a327497d1c57dc9774b1e9")
AVR_TOOLCHAIN = ("https://downloads.arduino.cc/tools/"
                 "avr-gcc-7.3.0-atmel3.6.1-arduino7-aarch64-pc-linux-gnu.tar.bz2",
                 "03d322b9df6da17289e9e7c6233c34a8535d9c645c19efc772ba19e56914f339")
AVR_CORE = ("https://downloads.arduino.cc/cores/staging/avr-1.8.8.tar.bz2",
            "a234c2a43dcd01ce54be665806f183b8e6ec4e966d2e3e0c3358b63023d6390c")
GLIBC = ("https://deb.debian.org/debian/pool/main/g/glibc/libc6_2.31-13+deb11u11_arm64.deb",
         "baaa9aa184e2f21738c5819055e6740cc5b22f198e3f416e33f82b40ff6933d8")
PATCHELF = "patchelf==0.19.3.0"
VERSION = "esp-15.2.0_20251204+lx106-10.3.0+avr-7.3.0-arduino7+avr-core-1.8.8+glibc-2.31-13+deb11u11"
GCC = "lib/gcc/xtensa-esp-elf/15.2.0"
LIBEXEC = "libexec/gcc/xtensa-esp-elf/15.2.0"
# glibc 2.31 predates clone3, rseq and faccessat2, which app seccomp filters reject.
FARM = "/data/data/com.platformio.mcuflasher/files/xt"
GLIBC_DIR = f"{FARM}/glibc"

# Farm path -> packaged library name. The farm mirrors the toolchain layout so gcc finds its parts.
PROGRAMS = {
    "bin/xtensa-esp-elf-gcc": "libxt_gcc.so",
    "bin/xtensa-esp-elf-g++": "libxt_gxx.so",
    "bin/xtensa-esp-elf-ar": "libxt_ar.so",
    "bin/xtensa-esp-elf-size": "libxt_size.so",
    f"{LIBEXEC}/cc1": "libxt_cc1.so",
    f"{LIBEXEC}/cc1plus": "libxt_cc1plus.so",
    f"{LIBEXEC}/collect2": "libxt_collect2.so",
    "xtensa-esp-elf/bin/as": "libxt_as.so",
    "xtensa-esp-elf/bin/ld": "libxt_ld.so",
}
DYNCONFIG = {f"lib/xtensa_{chip}.so": f"libxt_dynconfig_{chip}.so" for chip in ("esp32", "esp32s2", "esp32s3")}


def esp_programs(triplet: str, gcc_version: str, package: str) -> dict[str, str]:
    libexec = f"libexec/gcc/{triplet}/{gcc_version}"
    return {
        **{f"bin/{triplet}-{name}": f"libxt_{package}_{label}.so"
           for name, label in (("gcc", "gcc"), ("g++", "gxx"), ("ar", "ar"))},
        **{f"{libexec}/{name}": f"libxt_{package}_{name}.so" for name in ("cc1", "cc1plus", "collect2")},
        **{f"{triplet}/bin/{name}": f"libxt_{package}_{name}.so" for name in ("as", "ld")},
    }


RISCV_PROGRAMS = esp_programs("riscv32-esp-elf", "15.2.0", "riscv")
ESP8266_PROGRAMS = esp_programs("xtensa-lx106-elf", "10.3.0", "esp8266")
AVR_GCC = "lib/gcc/avr/7.3.0"
AVR_LIBEXEC = "libexec/gcc/avr/7.3.0"
AVR_PROGRAMS = {
    "bin/avr-gcc": "libxt_avr_gcc.so",
    "bin/avr-g++": "libxt_avr_gxx.so",
    "bin/avr-gcc-ar": "libxt_avr_gcc_ar.so",
    "bin/avr-objcopy": "libxt_avr_objcopy.so",
    "avr/bin/ar": "libxt_avr_ar.so",
    "avr/bin/as": "libxt_avr_as.so",
    "avr/bin/ld": "libxt_avr_ld.so",
    "avr/bin/nm": "libxt_avr_nm.so",
    **{f"{AVR_LIBEXEC}/{name}": f"libxt_avr_{name.replace('-', '_')}.so"
       for name in ("cc1", "cc1plus", "collect2", "lto-wrapper", "lto1")},
}
AVR_LTO = f"{AVR_LIBEXEC}/liblto_plugin.so"
AVR_LTO_LIBRARY = "libxt_avr_lto_plugin.so"
AVR_TARGET_DIRS = (
    f"{AVR_GCC}/include/", f"{AVR_GCC}/include-fixed/", f"{AVR_GCC}/avr5/",
    "avr/include/", "avr/lib/avr5/", "avr/lib/ldscripts/avr5",
)
# The driver starts with the chip spec. The LTO wrapper invokes the driver again for avr5.
AVR_DEVICE_SPECS = {f"{AVR_GCC}/device-specs/specs-{name}" for name in ("atmega328p", "avr5")}
RUNTIME = {
    "ld-linux-aarch64.so.1": "libxt_glibc_ld.so",
    "libc.so.6": "libxt_glibc_c.so",
    "libm.so.6": "libxt_glibc_m.so",
    "libdl.so.2": "libxt_glibc_dl.so",
}
XTENSA_MULTILIBS = ("esp32/psram/no-rtti", "esp32s2/no-rtti", "esp32s3/no-rtti")
RISCV_MULTILIBS = ("rv32imc_zicsr_zifencei/ilp32", "rv32imac_zicsr_zifencei_zaamo_zalrsc/ilp32",
                 "rv32imafc_zicsr_zifencei_zaamo_zalrsc/ilp32f")
TARGET_LIB_FILES = {
    "libc.a", "libm.a", "libstdc++.a", "libsupc++.a", "libgloss.a", "libnosys.a",
    "libpthread_stubs.a", "crt0.o", "default.specs", "nosys.specs",
}


def fetch(url: str, digest: str) -> Path:
    target = CACHE / url.rsplit("/", 1)[1]
    if not target.exists() or sha256(target) != digest:
        partial = target.with_suffix(target.suffix + ".part")
        print(f"Downloading {url}", flush=True)
        try:
            with urllib.request.urlopen(url, timeout=45) as response, open(partial, "wb") as out:
                shutil.copyfileobj(response, out, 1 << 20)
            if sha256(partial) != digest:
                sys.exit(f"SHA-256 mismatch for {url}")
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
    return target


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def patchelf() -> Path:
    env = CACHE / "venv"
    tool = env / "bin/patchelf"
    if not tool.exists():
        venv.create(env, with_pip=True)
        subprocess.run([env / "bin/python", "-m", "pip", "install", "--quiet", PATCHELF], check=True)
    return tool


def deb_member(deb: Path, prefix: str) -> tarfile.TarFile:
    data = deb.read_bytes()
    assert data.startswith(b"!<arch>\n")
    offset = 8
    while offset < len(data):
        name = data[offset:offset + 16].decode().strip()
        size = int(data[offset + 48:offset + 58])
        body = data[offset + 60:offset + 60 + size]
        if name.startswith(prefix):
            return tarfile.open(fileobj=io.BytesIO(body))
        offset += 60 + size + (size & 1)
    sys.exit(f"{deb.name} has no {prefix}")


def add_avr(toolchain: Path, core: Path, work: Path, target_files: dict[str, bytes]) -> None:
    wanted = {**AVR_PROGRAMS, f"{AVR_LTO}.0.0.0": AVR_LTO_LIBRARY}
    with tarfile.open(toolchain) as archive:
        for entry in archive:
            path = entry.name.removeprefix("avr/")
            if not (entry.isfile() or entry.islnk()):
                continue
            if path in wanted:
                binary = work / wanted.pop(path)
                with archive.extractfile(entry) as source, binary.open("wb") as output:
                    shutil.copyfileobj(source, output)
            elif path.startswith(AVR_TARGET_DIRS) or path in AVR_DEVICE_SPECS:
                with archive.extractfile(entry) as source:
                    target_files[f"avr/{path}"] = source.read()
    if wanted:
        sys.exit(f"AVR compiler archive lacks {sorted(wanted)}")
    missing = {f"avr/{path}" for path in AVR_DEVICE_SPECS} - target_files.keys()
    if missing:
        sys.exit(f"AVR compiler archive lacks {sorted(missing)}")
    with tarfile.open(core) as archive:
        for entry in archive:
            path = entry.name.removeprefix("ArduinoCore-avr-1.8.8/")
            if entry.isfile() and (path.startswith(("cores/arduino/", "variants/standard/",
                                                   "variants/eightanaloginputs/", "libraries/"))
                                   or path in {"boards.txt", "platform.txt", "LICENSE", "README.md"}):
                with archive.extractfile(entry) as source:
                    target_files[f"avr-core/{path}"] = source.read()
    if "avr-core/cores/arduino/Arduino.h" not in target_files:
        sys.exit("AVR board archive lacks Arduino.h")


def read_esp_tools(
    archive: Path, triplet: str, gcc_version: str, programs: dict[str, str],
    multilibs: tuple[str, ...], prefix: str, work: Path, target_files: dict[str, bytes],
    extra_includes: tuple[str, ...] = (),
) -> None:
    gcc = f"lib/gcc/{triplet}/{gcc_version}"
    include_dirs = (f"{gcc}/include/", f"{gcc}/include-fixed/", f"{triplet}/include/", *extra_includes)
    gcc_libs = {f"{gcc}/{folder}/{name}" for folder in multilibs
                for name in ("crtbegin.o", "crtend.o", "crti.o", "crtn.o", "libgcc.a")}
    target_libs = {f"{triplet}/lib/{folder}/{name}" for folder in multilibs for name in TARGET_LIB_FILES}
    if not multilibs:
        gcc_libs.add(f"{gcc}/libgcc.a")
        target_libs.update(f"{triplet}/lib/{name}" for name in TARGET_LIB_FILES | {"libssp.a", "libssp_nonshared.a"})
    missing = set(programs)
    with tarfile.open(archive) as tar:
        for member in tar:
            if not (member.isfile() or member.islnk()):
                continue
            path = member.name.partition("/")[2]
            if path in programs:
                out = work / programs[path]
                with tar.extractfile(member) as source, out.open("wb") as target:
                    shutil.copyfileobj(source, target)
                missing.discard(path)
            elif path.startswith(include_dirs) or path in gcc_libs or path in target_libs:
                with tar.extractfile(member) as source:
                    target_files[prefix + path] = source.read()
    if missing:
        sys.exit(f"{triplet} archive lacks {sorted(missing)}")
    for path in gcc_libs:
        if path.endswith("/libgcc.a") and prefix + path not in target_files:
            sys.exit(f"{triplet} archive lacks required multilib {path}")


def main() -> None:
    stamp_text = json.dumps([VERSION, FARM, sha256(Path(__file__))])
    stamp = ASSETS / "toolchain.json"
    links = {
        **PROGRAMS, **DYNCONFIG, **{f"glibc/{key}": value for key, value in RUNTIME.items()},
        **{f"riscv/{key}": value for key, value in RISCV_PROGRAMS.items()},
        **{f"esp8266/{key}": value for key, value in ESP8266_PROGRAMS.items()},
        **{f"avr/{key}": value for key, value in AVR_PROGRAMS.items()},
        "avr/bin/avr-ar": AVR_PROGRAMS["avr/bin/ar"],
        "avr/avr/bin/liblto_plugin.so": AVR_LTO_LIBRARY,
        f"avr/{AVR_LTO}": AVR_LTO_LIBRARY,
    }
    target_zip = ASSETS / "arduino-tools.zip"
    if stamp.exists() and json.loads(stamp.read_text()).get("stamp") == stamp_text and \
            target_zip.is_file() and all((JNI / name).is_file() for name in links.values()):
        return
    CACHE.mkdir(exist_ok=True)
    tool = patchelf()
    toolchain = fetch(*TOOLCHAIN)
    riscv_toolchain = fetch(*RISCV_TOOLCHAIN)
    esp8266_toolchain = fetch(*ESP8266_TOOLCHAIN)
    avr_toolchain = fetch(*AVR_TOOLCHAIN)
    avr_core = fetch(*AVR_CORE)
    deb = fetch(*GLIBC)
    work = CACHE / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    target_files: dict[str, bytes] = {}
    read_esp_tools(toolchain, "xtensa-esp-elf", "15.2.0", {**PROGRAMS, **DYNCONFIG},
                   XTENSA_MULTILIBS, "", work, target_files)
    read_esp_tools(riscv_toolchain, "riscv32-esp-elf", "15.2.0", RISCV_PROGRAMS,
                   RISCV_MULTILIBS, "riscv/", work, target_files)
    read_esp_tools(esp8266_toolchain, "xtensa-lx106-elf", "10.3.0", ESP8266_PROGRAMS,
                   (), "esp8266/", work, target_files,
                   # The ESP8266 core's .S recipe includes <xtensa/coreasm.h> from the toolchain's include/.
                   extra_includes=("include/xtensa/",))
    add_avr(avr_toolchain, avr_core, work, target_files)

    JNI.mkdir(parents=True, exist_ok=True)
    programs = (*PROGRAMS.values(), *RISCV_PROGRAMS.values(), *ESP8266_PROGRAMS.values(), *AVR_PROGRAMS.values())
    for name in programs:
        path = work / name
        subprocess.run([tool, "--page-size", "65536", "--set-interpreter", f"{GLIBC_DIR}/ld-linux-aarch64.so.1",
                        "--set-rpath", GLIBC_DIR, path], check=True)
        shutil.copyfile(path, JNI / name)
    subprocess.run([tool, "--page-size", "65536", "--set-rpath", GLIBC_DIR, work / AVR_LTO_LIBRARY], check=True)
    shutil.copyfile(work / AVR_LTO_LIBRARY, JNI / AVR_LTO_LIBRARY)
    for name in DYNCONFIG.values():
        shutil.copyfile(work / name, JNI / name)
    with deb_member(deb, "data.tar") as tar:
        members = {os.path.normpath(m.name): m for m in tar}
        for name, member in members.items():
            base = name.rsplit("/", 1)[-1]
            if base in RUNTIME and "aarch64-linux-gnu" in name:
                resolved = member
                while resolved.issym():
                    resolved = members[os.path.normpath(os.path.join(os.path.dirname(name), resolved.linkname))]
                (JNI / RUNTIME[base]).write_bytes(tar.extractfile(resolved).read())
    if not all((JNI / name).exists() for name in RUNTIME.values()):
        sys.exit("glibc package lacks a runtime library")

    ASSETS.mkdir(parents=True, exist_ok=True)
    target_temp = target_zip.with_suffix(".part")
    with zipfile.ZipFile(target_temp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in sorted(target_files):
            z.writestr(path, target_files[path])
    target_temp.replace(target_zip)
    (ASSETS / "xtensa-esp32.zip").unlink(missing_ok=True)
    stamp_temp = stamp.with_suffix(".part")
    stamp_temp.write_text(json.dumps({
        "stamp": stamp_text, "version": VERSION, "farm": FARM,
        "links": links,
        "dynconfig": "lib/xtensa_esp32.so", "target": target_zip.name,
    }, indent=1))
    stamp_temp.replace(stamp)
    shutil.rmtree(work)
    print(f"Toolchain {VERSION}: {len(target_files)} target files, "
          f"{sum(p.stat().st_size for p in JNI.iterdir()) >> 20} MiB of programs")


if __name__ == "__main__":
    main()
