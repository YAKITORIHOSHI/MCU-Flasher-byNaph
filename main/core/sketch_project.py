"""Recognize a sketch from its root entry point without opening or changing it."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from main.core.constants import is_application_codebase_dir
from main.core.file_utils import get_project_root_source_files
from src.modules.micropython_tools import project_environment_record

ARDUINO = "arduino"
MICROPYTHON = "micropython"
# .s is how every extension check spells .S (assembly); .md notes stay in the sketch root and never build.
ARDUINO_SOURCES = frozenset({".ino", ".cpp", ".c", ".h", ".hpp", ".s", ".txt", ".md"})
MICROPYTHON_SOURCES = frozenset({".py", ".txt", ".md"})
PROJECT_SOURCES = ARDUINO_SOURCES | MICROPYTHON_SOURCES
MICROPYTHON_STARTER = 'import micropython\n\nprint("Hello from MicroPython!")\n'
MAX_ENTRY_BYTES = 2 * 1024 * 1024

_CPP_NONCODE = re.compile(
    r'^[ \t]*\#(?:[^\n]*\\\r?\n)*[^\n]*|//[^\n]*|/\*.*?(?:\*/|\Z)'
    r'|R"([^\s()\\]{0,16})\(.*?\)\1"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
    re.MULTILINE | re.DOTALL,
)
_ARDUINO_TOKENS = re.compile(
    r"\bvoid\s+(setup|loop)\s*\(\s*(?:void\s*)?\)\s*(?:noexcept\s*)?\{|[{}]"
)
# A Standard Arduino sketch in plain C: a root .c that defines int main() at file level.
_C_MAIN_TOKENS = re.compile(r"\bint\s+(main)\s*\(\s*(?:void\s*)?\)\s*\{|[{}]")
# A PLC sketch: a root .S (AVR assembly, preprocessed) that exports main and defines its label.
_ASM_NONCODE = re.compile(r'/\*.*?(?:\*/|\Z)|//[^\n]*|;[^\n]*|^[ \t]*\#[^\n]*|"(?:\\.|[^"\\])*"',
                          re.MULTILINE | re.DOTALL)
_ASM_GLOBAL_MAIN = re.compile(r"^[ \t]*\.glob(?:a)?l[ \t]+(?:[\w.$]+[ \t]*,[ \t]*)*main\b", re.MULTILINE)
_ASM_MAIN_LABEL = re.compile(r"^[ \t]*main[ \t]*:", re.MULTILINE)
# The main file's extension for each kind of root main; .S is the only one written in upper case.
MAIN_EXTENSIONS = {".ino": ".ino", ".c": ".c", ".s": ".S"}


def arduino_entrypoints(source: bytes) -> dict[str, int]:
    """Recognize top-level Arduino definitions, ignoring comments and prototypes."""
    code = _CPP_NONCODE.sub(" ", source.decode("utf-8-sig", errors="replace"))
    counts = {"setup": 0, "loop": 0}
    depth = 0
    for match in _ARDUINO_TOKENS.finditer(code):
        role = match[1]
        if role and depth == 0:
            counts[role] += 1
        depth = max(0, depth + (-1 if match[0] == "}" else 1))
    return counts


def defines_c_main(source: bytes | str) -> bool:
    """True when C source defines a top-level int main(void), ignoring comments, strings and prototypes."""
    if isinstance(source, bytes):
        source = source.decode("utf-8-sig", errors="replace")
    code = _CPP_NONCODE.sub(" ", source)
    depth = 0
    for match in _C_MAIN_TOKENS.finditer(code):
        if match[1]:
            if depth == 0:
                return True
            depth += 1
        else:
            depth = max(0, depth + (-1 if match[0] == "}" else 1))
    return False


def defines_asm_main(source: bytes | str) -> bool:
    """True when assembly exports main (.global main) and defines its label, ignoring comments and strings."""
    if isinstance(source, bytes):
        source = source.decode("utf-8-sig", errors="replace")
    code = _ASM_NONCODE.sub(" ", source)
    return bool(_ASM_GLOBAL_MAIN.search(code) and _ASM_MAIN_LABEL.search(code))


def asm_main_files(folder: Path, entries: list[Path]) -> list[Path]:
    """Root .S files that export main (a PLC sketch's main); a .S in src/S is a helper."""
    found = []
    for path in entries:
        if path.parent == folder and path.suffix.lower() == ".s":
            try:
                if defines_asm_main(read_entry(path)):
                    found.append(path)
            except (OSError, ValueError):
                continue
    return sorted(found, key=lambda path: path.name.lower())


def main_kind(name: str) -> str:
    """"plc" for a .S main, "c" for a .c main, "ino" otherwise."""
    suffix = Path(name).suffix.lower()
    return "plc" if suffix == ".s" else "c" if suffix == ".c" else "ino"


def c_main_files(folder: Path, entries: list[Path]) -> list[Path]:
    """Root .c files that define main(); a .c in src/c is a helper source even with a main()."""
    found = []
    for path in entries:
        if path.parent == folder and path.suffix.lower() == ".c":
            try:
                if defines_c_main(read_entry(path)):
                    found.append(path)
            except (OSError, ValueError):
                continue
    return sorted(found, key=lambda path: path.name.lower())


def main_sketch_files(folder: Path, entries: list[Path] | None = None) -> list[str]:
    """Every root file that claims to be the main sketch: the .ino with setup() and loop(), each .c that
    defines main() and each .S that exports main. More than one name means the sketch has duplicate mains."""
    folder = Path(folder)
    if entries is None:
        entries = get_project_root_source_files(folder, (".ino", ".c", ".s"))
    names = []
    for path in entries:
        if path.parent == folder and path.suffix.lower() == ".ino":
            try:
                counts = arduino_entrypoints(read_entry(path))
            except (OSError, ValueError):
                continue
            if counts["setup"] and counts["loop"]:
                names.append(path.name)
    return (names + [path.name for path in c_main_files(folder, entries)]
            + [path.name for path in asm_main_files(folder, entries)])


def duplicate_main_message(names: list[str]) -> str:
    listed = ", ".join(names[:-1]) + " and " + names[-1]
    return (f"{listed} each define a main sketch. Compile and Upload wait until you delete all but one, "
            "so this sketch keeps a single main.")


def read_entry(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_ENTRY_BYTES + 1)
    if len(data) > MAX_ENTRY_BYTES:
        raise ValueError(f"{path.name} is too large to verify as a sketch entry point.")
    return data


def arduino_main_file(sources: dict[str, bytes]) -> str | None:
    """Find the single .ino that provides both Arduino callbacks."""
    owners = {name: arduino_entrypoints(content) for name, content in sources.items()
              if Path(name).suffix.lower() == ".ino"}
    return main_from_entrypoints(owners)


def main_from_entrypoints(owners: dict[str, dict[str, int]]) -> str | None:
    if any(sum(counts[role] for counts in owners.values()) != 1 for role in ("setup", "loop")):
        return None
    return next((name for name, counts in owners.items() if counts["setup"] and counts["loop"]), None)


def arduino_folder_problem(folder_name: str, main: str | None) -> str:
    if main is None:
        return (f"Put one definition each of setup() and loop() in {folder_name}.ino. "
                "The main Standard Arduino sketch must be a root .ino (or a .c with main()) "
                "with the same name as its folder.")
    return f"The main sketch is {main}. Rename the folder to {Path(main).stem} to open it."


def python_source_tree(content: bytes, name: str) -> ast.Module:
    """Parse a Python file without running its imports or code."""
    try:
        tree = ast.parse(content, filename=name)
        compile(tree, name, "exec")
    except SyntaxError as error:
        raise ValueError(f"{name} line {error.lineno or 1} — {error.msg}") from error
    return tree


def uses_micropython(tree: ast.Module) -> bool:
    modules = {"machine", "micropython", "esp", "esp32", "rp2", "pyb", "utime", "uos", "usys", "uasyncio"}
    device_functions = {
        "network": {"WLAN", "STA_IF", "AP_IF"},
        "time": {"sleep_ms", "sleep_us", "ticks_ms", "ticks_us", "ticks_cpu", "ticks_add", "ticks_diff"},
    }
    imported = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                module = item.name.partition(".")[0]
                if module in modules:
                    return True
                imported[item.asname or module] = module
        elif isinstance(node, ast.ImportFrom) and not node.level:
            module = (node.module or "").partition(".")[0]
            if module in modules or any(item.name in device_functions.get(module, ()) for item in node.names):
                return True
    return any(isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
               and node.attr in device_functions.get(imported.get(node.value.id), ()) for node in ast.walk(tree))


def _has_micropython_code(path: Path) -> bool:
    try:
        return uses_micropython(python_source_tree(read_entry(path), path.name))
    except (OSError, ValueError):
        return False


def micropython_entry_problem(path: Path) -> str:
    try:
        if not python_source_tree(read_entry(path), path.name).body:
            return "Add a statement to main.py to make this a MicroPython sketch."
    except (OSError, ValueError) as error:
        return str(error)
    return ""


def inspect_sketch_root(folder: Path, entries: list[Path] | None = None) -> dict:
    """Return a validation result and the main file used by the project selector."""
    result = {"success": False, "folder": str(folder), "source": "", "entrypoints": {}}
    if not folder.is_dir():
        return dict(result, error="Select an existing sketch folder.")
    if is_application_codebase_dir(folder):
        return dict(result, error="The MCU Flasher application folder cannot be opened as a sketch project.")
    if entries is None:
        entries = get_project_root_source_files(folder, PROJECT_SOURCES)
    python_main = next((path for path in entries if path.name == "main.py"), None)
    inos = [path for path in entries if path.suffix.lower() == ".ino"]
    managed = project_environment_record(folder)
    c_mains = [] if managed else c_main_files(folder, entries) + asm_main_files(folder, entries)
    if managed or (python_main and not inos and not c_mains):
        result["language"] = MICROPYTHON
        if not python_main:
            return dict(result, error="This MicroPython sketch needs a root main.py file.")
        problem = micropython_entry_problem(python_main)
        if not problem and not managed and not any(_has_micropython_code(path) for path in entries
                                                  if path.suffix.lower() == ".py"):
            problem = "This folder has main.py. A MicroPython sketch needs MicroPython code or an MCU Flasher project environment."
        return dict(result, success=not problem, source=str(python_main), error=problem)
    if not inos and not c_mains:
        return dict(result, error="Select a folder containing a Standard Arduino sketch (a root .ino, "
                                  "or a root .c with main()), a PLC sketch (a root .S with a global main) "
                                  "or a MicroPython main.py.")
    result["language"] = ARDUINO
    owners = result["entrypoints"]
    try:
        for path in inos:
            owners[path.name] = arduino_entrypoints(read_entry(path))
    except (OSError, ValueError) as error:
        return dict(result, error=str(error))
    ino_mains = [name for name, counts in owners.items() if counts["setup"] and counts["loop"]]
    claims = ino_mains + [path.name for path in c_mains]
    if len(claims) > 1:
        # Opens anyway, so the user can keep one: the editor marks each main, Compile and Upload refuse.
        named = next((name for name in claims if Path(name).stem == folder.name), claims[0])
        return dict(result, success=True, source=str(folder / named), duplicate_main=claims,
                    warning=duplicate_main_message(claims))
    if c_mains and python_main:
        return dict(result, error="Keep the Standard Arduino files and MicroPython main.py in separate sketch folders.")
    if c_mains:
        main = c_mains[0].name
        extension = MAIN_EXTENSIONS[Path(main).suffix.lower()]
        if main == f"{folder.name}{extension}":
            return dict(result, success=True, source=str(folder / main), main_extension=extension)
        if Path(main).suffix != extension:
            case = "uppercase" if extension == ".S" else "lowercase"
            return dict(result, error=f"Rename {main} to use the {case} {extension} extension, "
                                      "then select the folder again.")
        result.update(source=str(folder / main), rename_to=Path(main).stem)
        return dict(result, error=f"The main sketch is {main}. Rename the folder to {Path(main).stem} to open it.")
    main = main_from_entrypoints(owners)
    if main == f"{folder.name}.ino":
        return dict(result, success=True, source=str(folder / main))
    if python_main:
        return dict(result, error="Keep the Arduino .ino files and MicroPython main.py in separate sketch folders.")
    if main and Path(main).suffix != ".ino":
        return dict(result, error=f"Rename {main} to use the lowercase .ino extension, then select the folder again.")
    if main:
        result.update(source=str(folder / main), rename_to=Path(main).stem)
    return dict(result, error=arduino_folder_problem(folder.name, main))
