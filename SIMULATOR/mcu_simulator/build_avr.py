"""Build the fast Uno processor that the simulator ships in ``prebuilt/avr-native``.

Run it with any Python that has pip, after every change to ``sim/avr/core.py`` or
``core.pxd``. It takes about a minute and needs the internet:

* Cython turns ``core.py`` into C, and Zig compiles that for each Python version that a
  supported system has, and for Windows' bundled Python. Zig compiles for the other
  system too, so one computer makes them all.
* Python's C headers come from python-build-standalone (Linux) and python.org's NuGet
  package (Windows). Both are checked against the checksums their publishers list.

Everything else stays in a temporary folder. Setup (``bootstrap.py``) copies the right file
into the simulator's runtime. A Python without a file runs the same ``core.py``, about ten
times slower.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from sim.avr import native_core_path  # noqa: E402

# Ubuntu 24.04 and Mint 22 have Python 3.12, Ubuntu 26.04, Mint 23 and Fedora 44 have 3.14, and Fedora 45 has 3.15.
LINUX_HEADERS = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
LINUX_PYTHONS = ("3.12.16", "3.13.18", "3.14.11", "3.15.3")
WINDOWS_PYTHON = HERE.parents[1] / "src" / "python-runtime" / "mcu-runtime.txt"
NUGET_CATALOG = "https://api.nuget.org/v3/registration5-semver1/python/{version}.json"
NUGET_PACKAGE = "https://api.nuget.org/v3-flatcontainer/python/{version}/python.{version}.nupkg"
PREBUILT = HERE.parent / "prebuilt" / "avr-native"


class BuildError(RuntimeError):
    """Why the native processor cannot be built, written for the person who runs this."""


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "mcu-simulator-build"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def _linux_headers(version: str, sums: str, work: Path) -> Path:
    name = f"cpython-{version}+20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
    data = _fetch(LINUX_HEADERS + name.replace("+", "%2B"))
    if f"{hashlib.sha256(data).hexdigest()}  {name}" not in sums:
        raise BuildError(f"{name} did not match its published checksum.")
    archive = work / name
    archive.write_bytes(data)
    with tarfile.open(archive) as bundle:
        bundle.extractall(work / version, [entry for entry in bundle if entry.name.startswith("python/include/")], filter="data")
    return next((work / version / "python" / "include").glob("python3.*"))


def _windows_headers(version: str, work: Path) -> tuple[Path, Path]:
    entry = json.loads(_fetch(NUGET_CATALOG.format(version=version)))["catalogEntry"]
    if isinstance(entry, str):
        entry = json.loads(_fetch(entry))
    package = _fetch(NUGET_PACKAGE.format(version=version))
    if (entry.get("packageHashAlgorithm", "SHA512").upper() != "SHA512"
            or hashlib.sha512(package).digest() != base64.b64decode(entry["packageHash"])):
        raise BuildError("The Windows Python headers did not match nuget.org's checksum.")
    archive = work / "python.nupkg"
    archive.write_bytes(package)
    with zipfile.ZipFile(archive) as bundle:
        for name in bundle.namelist():
            if name.startswith(("tools/include/", "tools/libs/")) and ".." not in name.split("/"):
                bundle.extract(name, work / "windows")
    return work / "windows" / "tools" / "include", work / "windows" / "tools" / "libs"


def _build_tool(tools: Path, module: str) -> list[str]:
    launcher = ("import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); "
                "runpy.run_module(sys.argv.pop(1), run_name='__main__', alter_sys=True)")
    return [sys.executable, "-X", "utf8", "-c", launcher, str(tools), module]


def _switched(source: str) -> str:
    """The CPU with its Python call per instruction replaced by a C switch over the very same handlers."""
    names = sorted(re.findall(r"^def (_h_\w+)\(", source, re.M))
    start = source.index("            # build_avr.py:")
    end = source.index("        return cycle_budget\n", start)
    switch = "".join(f"            {'el' if number else ''}if op[0] == {number}:\n                {name}(self, op[1], op[2])\n"
                     for number, name in enumerate(names))
    source = (source[:start] + "            op = ops + 3 * self.pc\n" + switch
              + "            else:\n                self.pc = (self.pc + 1) & self.pc_mask\n"
                "                self.cycles += 1\n" + source[end:])
    source = source.replace("        code = self.code\n", """        cython.declare(program=bytes, ops=cython.p_int, op=cython.p_int)
        program = self.ops
        ops = cython.cast(cython.p_int, cython.cast(cython.p_char, program))
""", 1)
    return source.replace("import heapq\n", "import cython\nimport heapq\n", 1)


REGISTER = r"\[(?:\d\d?|(?:d|r|dd|d2|r2|addr)(?: \+ 1)?|[dr] \+ 16|packed & 0x1F)\]"


def _direct_registers(source: str) -> str:
    """Let the instruction handlers reach the CPU registers without a bounds check.

    A register number comes from the opcode, so it always fits. An address that the sketch works out, such as the stack
    pointer, keeps its check, because a sketch gone wrong must not write outside the CPU's memory.
    """
    def handler(match):
        text = match[0]
        if len(re.findall(r"\bdata\[", text)) == len(re.findall(r"\bdata" + REGISTER, text)):
            return text.replace("cp.data", "cp.regs")
        return re.sub(r"\bcp\.data(?=" + REGISTER + ")", "cp.regs", text)

    source = re.sub(r"^def _h_\w+\(.*?(?=^\S)", handler, source, flags=re.M | re.S)
    source = re.sub(r"^(        )(self\.data = bytearray\(.*)$", r"\1\2\n\1self.regs = self.data", source, count=1, flags=re.M)
    return source.replace("self.data[95]", "self.regs[95]")


def _cythonize(source: Path, work: Path, environment: dict) -> Path:
    package = work / "generated" / "sim" / "avr"
    package.mkdir(parents=True)
    (package / "core.py").write_text(_direct_registers(_switched(source.read_text(encoding="utf-8"))), encoding="utf-8")
    shutil.copy2(source.with_name("core.pxd"), package / "core.pxd")
    # Cython finds core.pxd (the C types that make the CPU fast) through the package path.
    for folder in (package.parent, package):
        (folder / "__init__.py").write_text("", encoding="utf-8")
    root = work / "generated"
    output = root / "core.c"
    command = [*_build_tool(work / "tools", "cython"), "-3", "-X", "infer_types=True",
               "-X", "annotation_typing=False", "-I", str(root),
               str(Path("sim") / "avr" / "core.py"), "-o", str(output)]
    print("Translating the AVR CPU to C...", flush=True)
    if subprocess.run(command, env=environment, cwd=root).returncode or not output.is_file():
        raise BuildError("Cython could not translate sim/avr/core.py.")
    # Without core.pxd the module still loads but runs about ten times slower.
    if "__pyx_f_3sim_3avr_4core__h_adc" not in output.read_text(encoding="utf-8", errors="replace"):
        raise BuildError("Cython did not apply sim/avr/core.pxd, so the native CPU would not be faster.")
    return output


def _compile(c_file: Path, output: Path, include: Path, libs: Path | None, tools: Path, environment: dict) -> None:
    windows = libs is not None
    command = [*_build_tool(tools, "ziglang"), "cc", "-target", "x86_64-windows-gnu" if windows else "x86_64-linux-gnu.2.17",
               "-shared", "-O3", "-DNDEBUG", *([] if windows else ["-fPIC"]), "-s", f"-I{include}", str(c_file),
               "-o", str(output)]
    if windows:
        command += [f"-L{libs}", f"-l{next(libs.glob('python3?*.lib')).stem}"]
    result = subprocess.run(command, env=environment, capture_output=True, text=True, errors="replace")
    if result.returncode or not output.is_file():
        raise BuildError(f"Zig could not compile {output.name}:\n{result.stderr[-3000:]}")
    print(f"  {output.name}  {output.stat().st_size // 1024} KB", flush=True)


def build() -> Path:
    destination = PREBUILT / native_core_path().parent.name
    PREBUILT.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="mcu-sim-avr-") as folder:
        work = Path(folder)
        tools, built = work / "tools", work / "built"
        tools.mkdir()
        built.mkdir()
        # Zig's caches stay in the temporary folder as well.
        environment = {**os.environ, "ZIG_GLOBAL_CACHE_DIR": str(work / "zig"), "ZIG_LOCAL_CACHE_DIR": str(work / "zig")}
        needed = [name for name, module in (("Cython>=3.1.6,<4", "Cython"), ("ziglang", "ziglang")) if find_spec(module) is None]
        if needed and subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "install", "--quiet",
                                      "--only-binary", ":all:", "--target", str(tools), *needed]).returncode:
            raise BuildError("pip could not download " + ", ".join(needed) + ".")
        c_file = _cythonize(HERE / "sim" / "avr" / "core.py", work, environment)
        print("Compiling it for each Python…", flush=True)
        sums = _fetch(LINUX_HEADERS + "SHA256SUMS").decode()
        version = re.match(r"Python (3\.\d+\.\d+)", WINDOWS_PYTHON.read_text(encoding="utf-8"))[1]

        def linux(python: str) -> None:
            tag = "".join(python.split(".")[:2])
            _compile(c_file, built / f"core.cpython-{tag}-x86_64-linux-gnu.so", _linux_headers(python, sums, work), None,
                     tools, environment)

        def windows() -> None:
            tag = "".join(version.split(".")[:2])
            _compile(c_file, built / f"core.cp{tag}-win_amd64.pyd", *_windows_headers(version, work), tools, environment)

        with ThreadPoolExecutor(3) as pool:
            for job in [pool.submit(windows), *(pool.submit(linux, python) for python in LINUX_PYTHONS)]:
                job.result()
        if PREBUILT / native_core_path().parent.name != destination:
            raise BuildError("The AVR core changed during the build. Run this again.")
        for old in PREBUILT.iterdir():
            shutil.rmtree(old)
        shutil.copytree(built, destination, ignore=shutil.ignore_patterns("*.lib", "*.pdb"))
    return destination


def main() -> int:
    try:
        destination = build()
        import bootstrap
        bootstrap.prepare_native_core(bootstrap.Lines())
    except (BuildError, OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile, tarfile.TarError) as exc:
        print(f"\nCould not build the Uno processor. {exc}", file=sys.stderr)
        return 2
    print(f"The Uno processor is ready in {destination}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
