"""How a library is named in logs and notifications: its name and version, never its folder.

PlatformIO and the app refer to a linked library by its folder (``symlink://C:/Users/.../Libs/
Adafruit_NeoPixel-1.16.0``). A person reads "Adafruit NeoPixel 1.16.0"; the folder says where the
user keeps their files and nothing about the library, so it stays out of every line they see.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

__all__ = ["library_label", "hide_library_paths"]

_SCHEME = re.compile(r"^(?:symlink|file)://", re.IGNORECASE)
# One linked library inside a line: it ends where the line ends, at the next one in a list,
# at PlatformIO's "has been installed", or at a closing bracket.
_LINKED = re.compile(
    r"(?<![A-Za-z])(?:symlink|file)://.+?"
    r"(?=,\s*(?:symlink|file)://|\s+has\s+been\b|\s*[)\]]|\s*$)",
    re.IGNORECASE,
)
# PlatformIO's dependency graph: "Adafruit NeoPixel @ 1.16.0 (License: BSD, Path: /home/...)".
_PATH_FIELD = re.compile(r",\s*Path:\s*[^)]*(?=\))")
_PATH_ONLY = re.compile(r"\s*\(\s*Path:\s*[^)]*\)")
_VERSIONED = re.compile(r"(.+?)[-_@ ]v?(\d+(?:\.\d+)+[0-9A-Za-z.+-]*)")


def _manifest(folder: Path) -> tuple[str, str]:
    """The name and version the library declares about itself, when its folder is here."""
    try:
        properties = folder / "library.properties"
        if properties.is_file():
            fields = {}
            for line in properties.read_text(encoding="utf-8", errors="replace").splitlines():
                key, sep, value = line.partition("=")
                if sep:
                    fields.setdefault(key.strip().lower(), value.strip())
            if fields.get("name"):
                return fields["name"], fields.get("version", "")
        manifest = folder / "library.json"
        if manifest.is_file():
            data = json.loads(manifest.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict) and str(data.get("name") or "").strip():
                return str(data["name"]).strip(), str(data.get("version") or "").strip()
    except (OSError, ValueError):
        pass
    return "", ""


def library_label(entry) -> str:
    """``symlink://.../Adafruit_NeoPixel-1.16.0`` or a folder -> ``Adafruit NeoPixel 1.16.0``."""
    text = _SCHEME.sub("", str(entry).strip()).strip().strip("\"'")
    name, version = _manifest(Path(text)) if text else ("", "")
    if not name:
        base = re.split(r"[\\/]", text.rstrip("\\/"))[-1] if text else ""
        match = _VERSIONED.fullmatch(base)
        name, version = (match.group(1), match.group(2)) if match else (base, "")
        name = re.sub(r"[_]+", " ", name).strip() or "library"
    return f"{name} {version}".strip()


def hide_library_paths(text: str) -> str:
    """Replace every linked library's folder in a log line with the library's name and version."""
    if not text:
        return text
    if "://" in text:
        text = _LINKED.sub(lambda match: library_label(match.group(0)), text)
    if "Path:" in text:
        text = _PATH_ONLY.sub("", _PATH_FIELD.sub("", text))
    return text
