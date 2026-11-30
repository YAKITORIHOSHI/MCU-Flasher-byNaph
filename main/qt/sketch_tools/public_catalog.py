"""Read the offline PlatformIO board catalog bundled with the app."""
from __future__ import annotations

from functools import lru_cache
import json
import re
from src.modules.sketch_tool_assets import ASSET_ROOT


PUBLIC_CATALOG_PATH = ASSET_ROOT / "public-boards.json"
_MAX_BYTES = 8 * 1024 * 1024
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.+-]{1,128}\Z")


def _records(items):
    if not isinstance(items, list) or not items:
        raise ValueError("Expected a nonempty public board catalog")
    records = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid public board record")
        platform, board_id, name = (item.get(key) for key in ("platform", "id", "name"))
        if (not isinstance(platform, str) or not _IDENTIFIER.fullmatch(platform)
                or not isinstance(board_id, str) or not _IDENTIFIER.fullmatch(board_id)
                or not isinstance(name, str) or not name.strip() or len(name) > 256):
            raise ValueError("Invalid identity in the public board catalog")
        frameworks = item.get("frameworks")
        if not isinstance(frameworks, list) or any(
                not isinstance(value, str) or not _IDENTIFIER.fullmatch(value) for value in frameworks):
            raise ValueError("Invalid framework list in the public board catalog")
        key = platform.lower(), board_id.lower()
        record = {"platform": key[0], "id": key[1], "name": " ".join(name.split()),
                  "frameworks": sorted(set(frameworks))}
        if key in records and records[key] != record:
            raise ValueError(f"Conflicting public records for {platform}:{board_id}")
        records[key] = record
    return [records[key] for key in sorted(records)]


@lru_cache(maxsize=1)
def read_public_catalog():
    try:
        with PUBLIC_CATALOG_PATH.open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) <= _MAX_BYTES:
            payload = json.loads(raw)
            if isinstance(payload, dict) and payload.get("version") == 1:
                return _records(payload.get("boards"))
    except (OSError, ValueError, RecursionError):
        pass
    return []
