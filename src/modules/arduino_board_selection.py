"""Which exact Arduino board a prepared Arduino CLI target stands for.

PlatformIO builds every board it has an exact definition for. Every other board of a
downloaded package builds with that package's own core through Arduino CLI.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$")
# A board, or one chip of a family that names its chips in a menu: ATtinyX5:cpu=attiny85.
BOARD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}(?::[A-Za-z0-9_.-]{1,80}=[A-Za-z0-9_.+-]{1,160})?$")


def association_key(metadata):
    if not isinstance(metadata, dict):
        return ""
    package, architecture = (metadata.get(key) for key in ("package", "architecture"))
    url = metadata.get("index_url", "")
    if (not isinstance(package, str) or not _IDENTIFIER.fullmatch(package)
            or not isinstance(architecture, str) or not _IDENTIFIER.fullmatch(architecture)
            or not isinstance(url, str) or len(url) > 4096):
        return ""
    if url:
        try:
            parsed = urlsplit(url)
            if (parsed.scheme not in ("http", "https") or not parsed.netloc
                    or parsed.username or parsed.password or parsed.fragment or url != url.strip()):
                return ""
        except ValueError:
            return ""
    return json.dumps([url, package, architecture], ensure_ascii=False, separators=(",", ":"))


def selection_identity(metadata):
    """The package a certificate belongs to."""
    return ({key: metadata.get(key, "") for key in ("index_url", "package", "architecture")}
            if association_key(metadata) else {})


def _row_identity(row):
    if not isinstance(row, dict):
        return {}, ""
    arduino = row.get("arduino_cli")
    declared_fqbn = row.get("arduino_fqbn")
    prepared_fqbn = arduino.get("fqbn") if isinstance(arduino, dict) else None
    proof = row.get("arduino_source_proof")
    if isinstance(proof, dict):
        if row.get("arduino_backend_role") != "primary":
            return {}, ""
        parts = str(proof.get("core") or "").split(":")
        metadata = ({"package": parts[0], "architecture": parts[1], "index_url": proof.get("index_url", "")}
                    if len(parts) == 2 else {})
        fqbn = proof.get("fqbn")
    else:
        metadata = row.get("arduino_cli_selection")
        fqbn = declared_fqbn or prepared_fqbn
    identifier = row.get("arduino_id") or row.get("arduino_board_id")
    if not association_key(metadata) or fqbn != ":".join((metadata["package"], metadata["architecture"], str(identifier or ""))):
        return {}, ""
    if any(value is not None and value != fqbn for value in (declared_fqbn, prepared_fqbn)):
        return {}, ""
    return metadata, identifier


def row_allowed(row):
    """Whether the package, the board and every FQBN of a row name the same target."""
    metadata, identifier = _row_identity(row)
    return bool(metadata) and isinstance(identifier, str) and BOARD_ID.fullmatch(identifier) is not None
