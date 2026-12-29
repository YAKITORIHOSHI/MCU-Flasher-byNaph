"""Build the fast cores that the simulator ships: the Uno's processor in ``prebuilt/avr-native``, the micro:bit's in
``prebuilt/arm-native`` and the equations of the circuit in ``prebuilt/solver-native``.

Run it with any Python that has pip, after every change to ``core.py`` or ``core.pxd`` in ``sim/avr``,
``sim/arm`` or ``sim/solver``. It builds what is out of date, takes about a minute and needs the internet:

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

from sim.native import core_path  # noqa: E402

# Ubuntu 24.04 and Mint 22 have Python 3.12, Ubuntu 26.04, Mint 23 and Fedora 44 have 3.14, and Fedora 45 has 3.15.
LINUX_HEADERS = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
LINUX_PYTHONS = ("3.12.16", "3.13.18", "3.14.11", "3.15.3")
WINDOWS_PYTHON = HERE.parents[1] / "src" / "python-runtime" / "mcu-runtime.txt"
NUGET_CATALOG = "https://api.nuget.org/v3/registration5-semver1/python/{version}.json"
NUGET_PACKAGE = "https://api.nuget.org/v3-flatcontainer/python/{version}/python.{version}.nupkg"
PREBUILT = HERE.parent / "prebuilt"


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


def _pointers(source: str) -> str:
    """The micro:bit's registers and memories as C pointers in place of memoryviews."""
    for name, kind in (("registers", "p_uint"), ("flash", "p_ushort"), ("ram", "p_uchar")):
        source, found = re.subn(rf'memoryview\(self\.{name}\)(\.cast\("\w"\))?',
                                f"cython.cast(cython.{kind}, cython.cast(cython.p_char, self.{name}))", source)
        if found != 1:
            raise BuildError(f"sim/arm/core.py reaches its {name} in another way than this script expects.")
    return source.replace("import heapq\n", "import cython\nimport heapq\n", 1)


def _plain_numbers(source: str) -> str:
    """The circuit's equations with C's own exp and sqrt, and with numbers in place of the names that `core.py` gives them.
    Those names stay for whoever imports them, but looking one up takes longer than the sum around it."""
    changed, found = re.subn(r"^from math import (.+)$", r"import cython\nfrom cython.cimports.libc.math import \1", source, flags=re.M)
    if found != 1:
        raise BuildError("sim/solver/core.py imports its functions in another way than this script expects.")
    values = {}
    exec(source[:source.index("\ndef ")], values)
    names = {name: repr(value) for name, value in values.items() if name.isupper() and isinstance(value, (int, float))}
    return re.sub(r"^[ ]+\S.*$", lambda line: re.sub(r"(?<![\w.])(" + "|".join(names) + r")\b", lambda name: names[name[0]], line[0]), changed, flags=re.M)


# Every place of its arrays comes from its own plan of the circuit, so nothing has to check them again.
_UNCHECKED = tuple(word for option in ("boundscheck=False", "wraparound=False", "initializedcheck=False", "cdivision=True") for word in ("-X", option))

# How each core becomes C, options for Cython and the compiler, and a function that shows whether its .pxd was applied.
CORES = {"avr": (lambda source: _direct_registers(_switched(source)), ("-X", "infer_types=True"), (), "__pyx_f_3sim_3avr_4core__h_adc"),
         "arm": (_pointers, (), ("-fwrapv",), "__pyx_f_3sim_3arm_4core_6ARMCPU_load"),
         "solver": (_plain_numbers, _UNCHECKED, (), "__pyx_f_3sim_6solver_4core_4Core__fill")}


def _cythonize(name: str, work: Path, environment: dict) -> Path:
    change, options, _, proof = CORES[name]
    source = HERE / "sim" / name / "core.py"
    package = work / name / "sim" / name
    package.mkdir(parents=True)
    (package / "core.py").write_text(change(source.read_text(encoding="utf-8")), encoding="utf-8")
    shutil.copy2(source.with_name("core.pxd"), package / "core.pxd")
    # Cython finds core.pxd (the C types that make the CPU fast) through the package path.
    for folder in (package.parent, package):
        (folder / "__init__.py").write_text("", encoding="utf-8")
    root = work / name
    output = root / "core.c"
    command = [*_build_tool(work / "tools", "cython"), "-3", *options,
               "-X", "annotation_typing=False", "-I", str(root),
               str(Path("sim") / name / "core.py"), "-o", str(output)]
    print(f"Translating sim/{name}/core.py to C...", flush=True)
    if subprocess.run(command, env=environment, cwd=root).returncode or not output.is_file():
        raise BuildError(f"Cython could not translate sim/{name}/core.py.")
    # Without core.pxd the module still loads but runs about ten times slower.
    if proof not in output.read_text(encoding="utf-8", errors="replace"):
        raise BuildError(f"Cython did not apply sim/{name}/core.pxd, so the native CPU would not be faster.")
    return output


def _compile(c_file: Path, output: Path, include: Path, libs: Path | None, flags, tools: Path, environment: dict) -> None:
    windows = libs is not None
    command = [*_build_tool(tools, "ziglang"), "cc", "-target", "x86_64-windows-gnu" if windows else "x86_64-linux-gnu.2.17",
               "-shared", "-O3", "-DNDEBUG", *flags, *([] if windows else ["-fPIC"]), "-s", f"-I{include}", str(c_file),
               "-o", str(output)]
    if windows:
        command += [f"-L{libs}", f"-l{next(libs.glob('python3?*.lib')).stem}"]
    result = subprocess.run(command, env=environment, capture_output=True, text=True, errors="replace")
    if result.returncode or not output.is_file():
        raise BuildError(f"Zig could not compile {output.name}:\n{result.stderr[-3000:]}")
    print(f"  {output.name}  {output.stat().st_size // 1024} KB", flush=True)


def _destination(name: str) -> Path:
    return PREBUILT / f"{name}-native" / core_path(HERE / "sim" / name).parent.name


def build(names) -> None:
    destinations = {name: _destination(name) for name in names}
    with TemporaryDirectory(prefix="mcu-sim-avr-") as folder:
        work = Path(folder)
        tools, built = work / "tools", work / "built"
        tools.mkdir()
        for name in names:
            (built / name).mkdir(parents=True)
        # Zig's caches stay in the temporary folder as well.
        environment = {**os.environ, "ZIG_GLOBAL_CACHE_DIR": str(work / "zig"), "ZIG_LOCAL_CACHE_DIR": str(work / "zig")}
        needed = [name for name, module in (("Cython>=3.1.6,<4", "Cython"), ("ziglang", "ziglang")) if find_spec(module) is None]
        if needed and subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "install", "--quiet",
                                      "--only-binary", ":all:", "--target", str(tools), *needed]).returncode:
            raise BuildError("pip could not download " + ", ".join(needed) + ".")
        c_files = {name: _cythonize(name, work, environment) for name in names}
        print("Compiling it for each Python…", flush=True)
        sums = _fetch(LINUX_HEADERS + "SHA256SUMS").decode()
        version = re.match(r"Python (3\.\d+\.\d+)", WINDOWS_PYTHON.read_text(encoding="utf-8"))[1]

        def linux(python: str) -> None:
            tag, include = "".join(python.split(".")[:2]), _linux_headers(python, sums, work)
            for name, c_file in c_files.items():
                _compile(c_file, built / name / f"core.cpython-{tag}-x86_64-linux-gnu.so", include, None, CORES[name][2],
                         tools, environment)

        def windows() -> None:
            tag, headers = "".join(version.split(".")[:2]), _windows_headers(version, work)
            for name, c_file in c_files.items():
                _compile(c_file, built / name / f"core.cp{tag}-win_amd64.pyd", *headers, CORES[name][2], tools, environment)

        with ThreadPoolExecutor(3) as pool:
            for job in [pool.submit(windows), *(pool.submit(linux, python) for python in LINUX_PYTHONS)]:
                job.result()
        if destinations != {name: _destination(name) for name in names}:
            raise BuildError("The source changed during the build. Run this again.")
        for name, destination in destinations.items():
            shutil.rmtree(destination.parent, ignore_errors=True)
            shutil.copytree(built / name, destination, ignore=shutil.ignore_patterns("*.lib", "*.pdb"))


def main() -> int:
    try:
        if names := [name for name in CORES if not _destination(name).is_dir()]:
            build(names)
        import bootstrap
        bootstrap.prepare_native_core(bootstrap.Lines())
    except (BuildError, OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile, tarfile.TarError) as exc:
        print(f"\nCould not build the fast processors. {exc}", file=sys.stderr)
        return 2
    print(f"The fast processors are ready in {PREBUILT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
