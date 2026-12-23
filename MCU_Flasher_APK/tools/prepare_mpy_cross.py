#!/usr/bin/env python3
"""Build MicroPython's mpy-cross for the APK, which checks a sketch's Python before an upload.

The desktop's pinned source archive and the NDK's clang make one arm64 program for jniLibs. It has its own
stamp: a change to prepare_toolchain.py makes every phone unpack the Arduino compilers again.
Usage: prepare_mpy_cross.py NDK_FOLDER
"""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from prepare_toolchain import CACHE, JNI, PROJECT, fetch, sha256

NAME = "micropython-1.29.0"
SOURCE = (f"https://github.com/micropython/micropython/releases/download/v1.29.0/{NAME}.tar.xz",
          "d925a7c664e79a2bdf3dfcb285ba5e2237041cc35a0bd4ee573b6c5711efeca0")
PARTS = tuple(f"{NAME}/{part}/" for part in ("mpy-cross", "py", "extmod", "shared/runtime"))


def main() -> None:
    ndk = Path(sys.argv[1])
    target, stamp = JNI / "libmpy_cross.so", CACHE / "mpy-cross.stamp"
    stamp_text = json.dumps([ndk.name, sha256(Path(__file__))])
    if target.is_file() and stamp.is_file() and stamp.read_text() == stamp_text:
        return
    CACHE.mkdir(exist_ok=True)
    # The desktop's copy is a Git LFS file: a clone without LFS has only its pointer.
    archive = PROJECT.parent / "installers" / f"{NAME}.tar.xz"
    if not archive.is_file() or sha256(archive) != SOURCE[1]:
        archive = fetch(*SOURCE)
    tools = next((ndk / "toolchains/llvm/prebuilt").iterdir()) / "bin"
    with tempfile.TemporaryDirectory() as work:
        with tarfile.open(archive) as tar:
            tar.extractall(work, (member for member in tar if member.name.startswith(PARTS)), filter="data")
        build = Path(work) / NAME / "mpy-cross"
        subprocess.run(["make", "-C", build, f"-j{os.cpu_count()}", f"CC={tools / 'aarch64-linux-android24-clang'}",
                        f"STRIP={tools / 'llvm-strip'}", f"SIZE={tools / 'llvm-size'}"],
                       check=True, stdout=subprocess.DEVNULL)
        JNI.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(build / "build/mpy-cross", target)
    stamp.write_text(stamp_text)
    print(f"mpy-cross for {NAME}: {target.stat().st_size >> 10} KiB")


if __name__ == "__main__":
    main()
