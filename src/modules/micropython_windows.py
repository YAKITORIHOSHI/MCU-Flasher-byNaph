"""Prepare MicroPython's Windows ESP32 project and run its long qstr commands."""
from __future__ import annotations

from contextlib import contextmanager
import importlib.util
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile


_QSTR_SCAN = (
    "    COMMAND ${Python3_EXECUTABLE} ${MICROPY_PY_DIR}/makeqstrdefs.py pp ${CMAKE_C_COMPILER} -E "
    "output ${MICROPY_GENHDR_DIR}/qstr.i.last cflags ${MICROPY_CPP_FLAGS} -DNO_QSTR "
    "cxxflags ${MICROPY_CPP_FLAGS} -DNO_QSTR sources ${MICROPY_SOURCE_QSTR}\n"
    "    DEPENDS ${MICROPY_MPVERSION}\n"
)
_QSTR_PREPROCESS = r'''    COMMAND cat ${MICROPY_QSTRDEFS_PY} ${MICROPY_QSTRDEFS_PORT} ${MICROPY_QSTRDEFS_COLLECTED} | sed "s/^Q(.*)/\"&\"/" | ${CMAKE_C_COMPILER} -E ${MICROPY_CPP_FLAGS} - | sed "s/^\\\"\\(Q(.*)\\)\\\"/\\1/" > ${MICROPY_QSTRDEFS_PREPROCESSED}'''
_QSTR_ARGUMENTS = '''set(MCU_QSTR_HELPER "${CMAKE_CURRENT_LIST_DIR}/qstr.py")
set(MCU_QSTR_FLAGS "${MICROPY_GENHDR_DIR}/flags.txt")
set(MCU_QSTR_SOURCES "${MICROPY_GENHDR_DIR}/sources.txt")
file(GENERATE OUTPUT "${MCU_QSTR_FLAGS}" CONTENT "$<JOIN:${MICROPY_CPP_FLAGS},\\n>\\n" TARGET ${MICROPY_TARGET})
file(GENERATE OUTPUT "${MCU_QSTR_SOURCES}" CONTENT "$<JOIN:${MICROPY_SOURCE_QSTR},\\n>\\n" TARGET ${MICROPY_TARGET})
'''


def _replace(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise RuntimeError("MicroPython's ESP32 CMake rules do not match the supported release. Retry MicroPython setup.")
    return text.replace(old, new, 1)


def windows_qstr_rules(rules: str) -> str:
    """Keep upstream dependencies and qstr processing, passing large lists as files."""
    rules = _replace(rules, "# Generate qstrs", _QSTR_ARGUMENTS + "\n# Generate qstrs")
    rules = _replace(rules, _QSTR_SCAN, '''    COMMAND "${Python3_EXECUTABLE}" -B "${MCU_QSTR_HELPER}" scan
        "${MICROPY_PY_DIR}/makeqstrdefs.py" "${CMAKE_C_COMPILER}" "${MICROPY_QSTRDEFS_LAST}"
        "${MCU_QSTR_FLAGS}" "${MCU_QSTR_SOURCES}"
    DEPENDS ${MICROPY_MPVERSION} ${MICROPY_PY_DIR}/makeqstrdefs.py ${MCU_QSTR_HELPER} ${MCU_QSTR_FLAGS} ${MCU_QSTR_SOURCES}
''')
    rules = _replace(rules, _QSTR_PREPROCESS, '''    COMMAND "${Python3_EXECUTABLE}" -B "${MCU_QSTR_HELPER}" preprocess
        "${CMAKE_C_COMPILER}" "${MICROPY_QSTRDEFS_PREPROCESSED}" "${MCU_QSTR_FLAGS}"
        ${MICROPY_QSTRDEFS_PY} ${MICROPY_QSTRDEFS_PORT} ${MICROPY_QSTRDEFS_COLLECTED}''')
    rules = _replace(rules, "    DEPENDS ${MICROPY_QSTRDEFS_PY}",
                     "    DEPENDS ${MICROPY_QSTRDEFS_PY} ${MCU_QSTR_HELPER} ${MCU_QSTR_FLAGS}")
    return rules.replace("    COMMAND touch ", "    COMMAND ${CMAKE_COMMAND} -E touch ")


def _write_if_changed(path: Path, data: bytes) -> None:
    try:
        if path.read_bytes() == data:
            return
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as stage:
        temporary = Path(stage) / path.name
        temporary.write_bytes(data)
        os.replace(temporary, path)


def prepare_project(source: Path, project: Path) -> None:
    """Stage only this board's project files; the verified MicroPython release stays shared.

    The project lives on a short path, away from the release, so every path that upstream finds
    next to its own files must point back at the release. ESP-IDF also reads some files in its
    own scripts, without the command line's -D values: the release's location is written in.
    """
    port = source / "ports/esp32"
    release = source.as_posix()
    top = (port / "CMakeLists.txt").read_text(encoding="utf-8")
    top = top.replace("${CMAKE_CURRENT_LIST_DIR}/boards/", "${MICROPY_PORT_DIR}/boards/")
    common = (port / "esp32_common.cmake").read_text(encoding="utf-8")
    common = _replace(common, "include(${MICROPY_DIR}/py/mkrules.cmake)",
                      'include("${CMAKE_CURRENT_LIST_DIR}/mkrules.cmake")')
    common = _replace(common, "get_filename_component(MICROPY_DIR ${CMAKE_CURRENT_LIST_DIR}/../.. ABSOLUTE)",
                      f'set(MICROPY_DIR "{release}")')
    main = (port / "main/CMakeLists.txt").read_text(encoding="utf-8")
    main = _replace(main, "include(${MICROPY_PORT_DIR}/esp32_common.cmake)",
                    'include("${CMAKE_CURRENT_LIST_DIR}/../esp32_common.cmake")')
    main = _replace(main, "get_filename_component(MICROPY_DIR ${CMAKE_CURRENT_LIST_DIR}/../../.. ABSOLUTE)",
                    f'set(MICROPY_DIR "{release}")')
    rules = windows_qstr_rules((source / "py/mkrules.cmake").read_text(encoding="utf-8"))
    for relative, content in (("CMakeLists.txt", top), ("esp32_common.cmake", common),
                              ("main/CMakeLists.txt", main), ("mkrules.cmake", rules)):
        _write_if_changed(project / relative, content.encode("utf-8"))
    _write_if_changed(project / "main/idf_component.yml", (port / "main/idf_component.yml").read_bytes())
    _write_if_changed(project / "qstr.py", Path(__file__).read_bytes())
    for lockfile in (port / "lockfiles").glob("dependencies.lock.*"):
        _write_if_changed(project / "lockfiles" / lockfile.name, lockfile.read_bytes())
    # Board files name their shared settings as boards/..., and the sdkconfig names its partition
    # table by file name: both are read from the project folder.
    for shared in (port / "boards").iterdir():
        if shared.is_file():
            _write_if_changed(project / "boards" / shared.name, shared.read_bytes())
    for table in port.glob("partitions-*.csv"):
        _write_if_changed(project / table.name, table.read_bytes())


@contextmanager
def _response_command(args, directory: Path):
    """Use GCC's @file syntax for paths, options (including quotes), and sources."""
    with tempfile.TemporaryDirectory(prefix="qstr-", dir=directory) as folder:
        args_file = Path(folder) / "args.rsp"
        with args_file.open("w", encoding="utf-8", newline="\n") as stream:
            for arg in args[1:]:
                escaped = arg.replace("\\", "\\\\").replace('"', '\\"')
                stream.write(f'"{escaped}"\n')
        yield [args[0], "@" + str(args_file)]


def _arguments(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line]


def _scan(script: Path, compiler: str, output: Path, flags: Path, sources: Path) -> None:
    # Use the release's own C/C++ selection, qstr filtering, and line mapping.
    from multiprocessing import dummy
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location("makeqstrdefs", script)
    qstr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(qstr)

    @contextmanager
    def preprocess_command(args, **kwargs):
        with _response_command(args, output.parent) as command, subprocess.Popen(command, **kwargs) as process:
            yield process

    jobs = max(1, int(os.environ.get("MCU_FLASHER_QSTR_JOBS", "1")))
    qstr.multiprocessing = SimpleNamespace(cpu_count=lambda: jobs, dummy=dummy)
    qstr.subprocess = SimpleNamespace(Popen=preprocess_command, PIPE=subprocess.PIPE,
                                      CalledProcessError=subprocess.CalledProcessError)
    options = _arguments(flags) + ["-DNO_QSTR"]
    qstr.args = SimpleNamespace(pp=[compiler, "-E"], cflags=options, cxxflags=options, dependencies=[],
                                changed_sources=[], sources=_arguments(sources), output=[str(output)])
    qstr.preprocess()


def _preprocess(compiler: str, output: Path, flags: Path, inputs: list[Path]) -> None:
    # Match the upstream cat/sed pipeline without requiring Unix tools from PATH.
    data = b"".join(path.read_bytes() for path in inputs)
    quoted = re.sub(rb"^Q\(.*\)", lambda match: b'"' + match[0] + b'"', data, flags=re.M)
    with _response_command([compiler, "-E", *_arguments(flags), "-"], output.parent) as command:
        processed = subprocess.run(command, input=quoted, stdout=subprocess.PIPE, check=True).stdout
    output.write_bytes(re.sub(rb'^"(Q\(.*\))"', rb"\1", processed, flags=re.M))


def _main(arguments: list[str]) -> None:
    action, *args = arguments
    if action == "scan":
        script, compiler, output_name, flag_name, sources = args
    elif action == "preprocess":
        compiler, output_name, flag_name, *inputs = args
    else:
        raise ValueError(f"Unknown MicroPython qstr operation {action!r}")
    output = Path(output_name)
    with tempfile.TemporaryDirectory(prefix="qstr-", dir=output.parent) as stage:
        # Publish the result only if every compiler process succeeded.
        temporary = Path(stage) / output.name
        if action == "scan":
            _scan(Path(script), compiler, temporary, Path(flag_name), Path(sources))
        else:
            _preprocess(compiler, temporary, Path(flag_name), [Path(name) for name in inputs])
        os.replace(temporary, output)


if __name__ == "__main__":
    _main(sys.argv[1:])
