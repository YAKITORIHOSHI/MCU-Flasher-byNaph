"""Check that the AI skills in SIMULATOR/.agents/skills still describe the simulator as it is.

Fails when a skill names a file, function, class, test, launcher option or setting that no longer
exists, when a module is described by no skill, or when an AI tool's entry file has drifted.

Run:  <python> selftest/test_skills.py          needs only Python, no PySide6
      <python> selftest/test_skills.py --sync   rewrites the .claude/skills pointers, then checks
"""

from __future__ import annotations

import ast
import re
import sys
from functools import cache
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]  # mcu_simulator
SIMULATOR = HERE.parent
CHECKOUT = SIMULATOR.parent                 # the MCU Flasher folder that holds SIMULATOR
SKILLS = SIMULATOR / ".agents" / "skills"
POINTERS = SIMULATOR / ".claude" / "skills"
RULES = tuple(f"simulator-{area}-rules" for area in ("user", "window", "map", "circuit", "device", "app"))

CODE = re.compile(r"`([^`\n]+)`")
FENCE = re.compile(r"^```.*?^```[ \t]*$", re.M | re.S)
FILE = re.compile(r"(?:\.\./|\.)?[\w.-]+(?:/[\w. -]+)*\.(?:py|pxd|sh|cmd|mjs|json|patch|md|svg)|[\w.-]+(?:/[\w.-]+)+/?")
SETTING = re.compile(r"MCU_(?:SIM|FLASHER)_[A-Z0-9_]+")
OPTION = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]+")

failures: list[str] = []
passed = 0


def check(name: str, problems) -> None:
    global passed
    problems = list(problems)
    if problems:
        failures.extend(problems)
        print(f"  FAIL  {name}")
        for problem in problems:
            print(f"          {problem}")
    else:
        passed += 1
        print(f"  PASS  {name}")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def header(text: str) -> dict[str, str] | None:
    """The name and description at the top of a SKILL.md."""
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if match is None:
        return None
    return {key.strip(): value.strip() for key, _, value in
            (line.partition(":") for line in match[1].splitlines())}


def pointer(name: str, description: str) -> str:
    """Claude Code reads .claude/skills only, so each skill has a short entry there that leads to the real one."""
    return (f"---\nname: {name}\ndescription: {description}\n---\n\n"
            f"Read `../../../.agents/skills/{name}/SKILL.md` (from the SIMULATOR folder: "
            f"`.agents/skills/{name}/SKILL.md`) now and follow it. This entry holds nothing else.\n\n"
            "Edit the skill there, never here. `selftest/test_skills.py --sync` rewrites this entry.\n")


# ── what the code really contains ────────────────────────────────────────────
@cache
def tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def names_in(target) -> set[str]:
    return {node.id for node in ast.walk(target) if isinstance(node, ast.Name)}


def definitions(body) -> dict[str, ast.stmt]:
    found = {}
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found[node.name] = node
        elif isinstance(node, ast.Assign):
            found.update((name, node) for target in node.targets for name in names_in(target))
        elif isinstance(node, ast.AnnAssign):
            found.update((name, node) for name in names_in(node.target))
        elif isinstance(node, (ast.If, ast.Try)):
            found.update(definitions([*node.body, *node.orelse]))
    return found


@cache
def classes() -> dict[str, ast.ClassDef]:
    return {name: node for path in sources() for name, node in definitions(tree(path).body).items()
            if isinstance(node, ast.ClassDef)}


def members(node: ast.ClassDef, seen=()) -> dict[str, ast.stmt]:
    """Methods, class attributes and self attributes, inherited ones included."""
    found = {}
    for base in node.bases:
        parent = classes().get(getattr(base, "id", getattr(base, "attr", "")))
        if parent is not None and parent.name not in seen:
            found.update(members(parent, (*seen, node.name)))
    found.update((item.attr, item) for item in ast.walk(node)
                 if isinstance(item, ast.Attribute) and isinstance(item.ctx, ast.Store)
                 and isinstance(item.value, ast.Name) and item.value.id == "self")
    found.update(definitions(node.body))
    return found


def has_symbol(path: Path, dotted: str) -> bool:
    if path.suffix != ".py":
        return dotted in read(path)
    names = definitions(tree(path).body)
    for part in dotted.split("."):
        node = names.get(part)
        if node is None:
            return False
        names = members(node) if isinstance(node, ast.ClassDef) else {}
    return True


@cache
def sources() -> tuple[Path, ...]:
    return tuple(sorted(path for path in HERE.rglob("*.py") if "__pycache__" not in path.parts))


@cache
def corpus() -> str:
    """Everything that can define a setting or a launcher option."""
    files = [path for path in sources() if path != Path(__file__).resolve()]
    files += [path for name in ("run.sh", "build-qemu.sh") if (path := SIMULATOR / name).is_file()]
    return "\n".join(map(read, files))


def locate(name: str) -> Path | None:
    """Paths are written from mcu_simulator or SIMULATOR, and as ../ for the MCU Flasher checkout around it."""
    bases = (SIMULATOR,) if name.startswith("../") else (HERE, SIMULATOR)
    return next((path for base in bases if (path := base / name).exists()), None)


def broken_references(text: str, skills) -> list[str]:
    problems = []
    prose = FENCE.sub("", text)
    for token in CODE.findall(prose):
        if any(mark in token for mark in "<>*{}$~") or "://" in token:
            continue  # a pattern or an example, not a name
        name, separator, symbol = token.partition("::")
        if FILE.fullmatch(name):
            path = locate(name)
            if path is None:
                problems.append(f"`{token}`: there is no {name}")
            elif separator and not has_symbol(path, symbol):
                problems.append(f"`{token}`: {name} has no {symbol}")
        elif separator:
            problems.append(f"`{token}`: write it as folder/file.py::name")
        elif token.startswith("simulator-") and token not in skills:
            problems.append(f"`{token}`: there is no such skill")
    for name in re.findall(r"\bselftest/\w+\.py", text):
        if locate(name) is None:
            problems.append(f"{name} does not exist")
    known = corpus()
    problems += [f"{name}: no source reads this setting" for name in sorted(set(SETTING.findall(text)))
                 if name not in known and not (name.startswith("MCU_SIM_QEMU_") and "MCU_SIM_QEMU_" in known)]
    own = read(Path(__file__))
    problems += [f"{name}: no launcher or selftest takes this option" for name in sorted(set(OPTION.findall(text)))
                 if name not in known and f'"{name}"' not in own]
    return problems


def header_problems(name: str, text: str) -> list[str]:
    fields = header(text)
    if fields is None:
        return ["the file must start with a --- header"]
    problems = []
    if fields.get("name") != name or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) or len(name) > 64:
        problems.append("name must be the folder's name, in lower case with hyphens")
    description = fields.get("description", "")
    if not 1 <= len(description) <= 1024 or ": " in description or " #" in description or "<" in description:
        problems.append("description needs 1 to 1024 characters, without ': ', ' #' or '<'")
    if len(text) > 20_000 or text.count("\n") > 500:
        problems.append("too long for one skill, so split it")
    return problems


def rule_problems(text: str) -> list[str]:
    """Each decision says what the user asked, where the code does it and which test holds it."""
    problems = []
    for rule in re.split(r"^### ", text, flags=re.M)[1:]:
        title, _, body = rule.partition("\n")
        for label in ("Asked", "Where", "Guard"):
            line = re.search(rf"^- \*\*{label}:\*\* (.+)$", body, re.M)
            if line is None:
                problems.append(f"{title}: no {label} line")
            elif label == "Guard" and "selftest/" not in line[1] and "No test yet" not in line[1]:
                problems.append(f"{title}: name the test, or write No test yet")
    return problems


def main() -> int:
    skills = {path.parent.name: read(path) for path in sorted(SKILLS.glob("*/SKILL.md"))}
    print(f"{len(skills)} skills in {SKILLS}")
    check("the skills folder holds the rules", [f"{name} is missing" for name in RULES if name not in skills])
    expected = {name: pointer(name, (header(text) or {}).get("description", "")) for name, text in skills.items()}
    if "--sync" in sys.argv:
        for name, text in expected.items():
            path = POINTERS / name / "SKILL.md"
            if not path.is_file() or read(path) != text:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8", newline="\n")
                print(f"  wrote {path.relative_to(SIMULATOR)}")

    for name, text in skills.items():
        check(name, header_problems(name, text) + broken_references(text, skills))
    check("every user rule names its code and its test", rule_problems("\n".join(skills.get(name, "") for name in RULES)))

    entry = SIMULATOR / "AGENTS.md"
    guide = read(entry) if entry.is_file() else ""
    check("AGENTS.md lists every skill and names nothing missing",
          [f"AGENTS.md does not list {name}" for name in skills if f"`.agents/skills/{name}/SKILL.md`" not in guide]
          + broken_references(guide, skills))
    check("Claude Code and Gemini CLI start from AGENTS.md",
          [f"{name} must contain a line {line}" for name, line in (("CLAUDE.md", "@AGENTS.md"), ("GEMINI.md", "@./AGENTS.md"))
           if not (path := SIMULATOR / name).is_file() or line not in read(path).splitlines()])
    if not POINTERS.is_dir():
        expected = {}  # A fresh copy: Git leaves Claude Code's own folder out, and --sync writes it.
    found = {path.parent.name: read(path) for path in POINTERS.glob("*/SKILL.md")}
    check("Claude Code's entries match the skills (--sync rewrites them)",
          [f".claude/skills/{name} is missing or old" for name, text in expected.items() if found.get(name) != text]
          + [f".claude/skills/{name} has no skill behind it, so delete it" for name in found.keys() - expected.keys()])

    everything = "\n".join(skills.values())
    check("every module is described by a skill",
          [f"{name} is in no skill. Add it to the one that covers its area." for path in sources()
           if (name := path.relative_to(HERE).as_posix()) not in everything
           and (path.name != "__init__.py" or len(definitions(tree(path).body)) > 1)])
    print(f"\n{passed} passed, {len(failures)} problems")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
