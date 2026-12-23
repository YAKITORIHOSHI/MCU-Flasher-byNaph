"""Sketch folder layout: headers in src/h and src/hpp, sources in src/cpp and src/c, assembly in src/S,
web files in data/ on request. A root .c with main() is the main sketch and stays in the root.

The Arduino IDE and PlatformIO both compile a sketch's src folder, so ``LED_WEB.ino`` includes
``"src/h/LED_WEB.h"`` and ``src/cpp/LED_WEB.cpp`` includes ``"../h/LED_WEB.h"``. Moving files keeps
every quoted include of a sketch file pointing at it; library includes (<...>) are never touched.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from main.core.file_utils import ORGANIZED_FOLDERS, get_project_root_source_files

_QUOTED_INCLUDE = re.compile(rb'^([ \t]*#[ \t]*include[ \t]*")([^"\r\n]+)(")', re.MULTILINE)
_C_SOURCES = (".ino", ".cpp", ".c", ".h", ".hpp", ".s")


def organize(sketch_dir) -> list[tuple[Path, Path]]:
    """Move root .h, .hpp, .cpp, .c and .S files into src/h, src/hpp, src/cpp, src/c and src/S; returns
    the (old, new) moves. A name taken in its destination by other content stays where it is, and so does
    a root .c that defines main() or root .S that exports main (the main sketch, also while a duplicate
    main waits to be deleted)."""
    from main.core.sketch_project import asm_main_files, c_main_files
    root = Path(sketch_dir)
    moves = {}
    sources = get_project_root_source_files(root, tuple(ORGANIZED_FOLDERS))
    mains = set(c_main_files(root, sources)) | set(asm_main_files(root, sources))
    for path in sources:
        folder = ORGANIZED_FOLDERS[path.suffix.lower()]
        target = root / folder / path.name
        if path.parent == root and path not in mains and not path.is_symlink() \
                and (not target.exists() or target.is_file() and target.read_bytes() == path.read_bytes()):
            moves[path.name] = (path, target)
    if not moves:
        return []
    root_names = {entry.name for entry in root.iterdir() if entry.is_file()}
    for path, target in moves.values():
        target.parent.mkdir(parents=True, exist_ok=True)
        path.replace(target)  # A second copy an earlier pull left there holds the same bytes.

    def location(name: str) -> Path:
        return moves[name][1] if name in moves else root / name

    for path in get_project_root_source_files(root, _C_SOURCES):
        _rewrite_includes(path, root_names, location)
    return list(moves.values())


def _rewrite_includes(path: Path, root_names: set[str], location) -> None:
    # Bytes in, bytes out: any encoding and line ending survives; only include paths change.
    original = path.read_bytes()

    def fix(match):
        name = match.group(2).decode("utf-8", "surrogateescape")
        if "/" in name or "\\" in name or name not in root_names:
            return match.group(0)
        relative = os.path.relpath(location(name), path.parent).replace(os.sep, "/")
        return match.group(1) + relative.encode("utf-8", "surrogateescape") + match.group(3)

    changed = _QUOTED_INCLUDE.sub(fix, original)
    if changed != original:
        temporary = path.with_name(f".{path.name}.layout")
        temporary.write_bytes(changed)
        os.replace(temporary, path)


_WEB_FILES = {
    "index.html": """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{name}</title>
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <main>
    <h1>{name}</h1>
    <p id="status">Waiting for the board…</p>
    <button id="toggle" type="button">Toggle LED</button>
  </main>
  <script src="app.js"></script>
</body>
</html>
""",
    "style.css": """:root { color-scheme: light dark; font-family: system-ui, sans-serif; }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; }
main { text-align: center; padding: 24px; }
button { font: inherit; padding: 10px 20px; border-radius: 8px; border: 1px solid currentColor; cursor: pointer; }
""",
    "app.js": """// Served from the board's LittleFS. The sketch answers /api/led with the LED state ("on" or "off").
const status = document.getElementById("status");

async function led(method) {
  try {
    const response = await fetch("/api/led", { method });
    status.textContent = `LED is ${await response.text()}`;
  } catch (error) {
    status.textContent = "The board did not answer.";
  }
}

document.getElementById("toggle").addEventListener("click", () => led("POST"));
led("GET");
""",
}


WEB_BUNDLE_FILES = tuple(_WEB_FILES)


def web_bundle(sketch_dir) -> list[Path]:
    """Create data/index.html, style.css and app.js; files that already exist are kept."""
    data = Path(sketch_dir) / "data"
    data.mkdir(exist_ok=True)
    created = []
    for name, content in _WEB_FILES.items():
        target = data / name
        try:
            with target.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(content.replace("{name}", Path(sketch_dir).name))
        except FileExistsError:
            continue
        created.append(target)
    return created
