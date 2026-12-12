"""HTTPS trust for downloads on Windows.

A fresh Windows holds only a few root certificates and fetches the others when a
Windows program first needs one. Python's ssl reads the Windows store but never asks
Windows to fetch a missing root, so GitHub downloads (ESP-IDF's MinGit, Arduino CLI
release checks) fail with CERTIFICATE_VERIFY_FAILED, "unable to get local issuer
certificate", while sites whose root Windows already has keep working.

This adds the certifi bundle next to the Windows store, never in its place:

- in this process, through the default context that urllib and http.client use;
- in child processes (ESP-IDF's tools), through SSL_CERT_FILE. OpenSSL reads that
  variable when a process starts, so setting it later only helps the children.
"""
from __future__ import annotations

import importlib
import os
import ssl
import sys
from pathlib import Path

_BUNDLE: Path | None = None
_ORIGINAL_CONTEXT = ssl._create_default_https_context


def certificate_bundle() -> Path | None:
    """certifi's bundle, or the copy that pip vendors when certifi is not installed yet."""
    for name in ("certifi", "pip._vendor.certifi"):
        try:
            path = Path(importlib.import_module(name).where())
        except Exception:
            continue
        if path.is_file():
            return path
    return None


def _https_context(*args, **kwargs):
    context = _ORIGINAL_CONTEXT(*args, **kwargs)
    if _BUNDLE is not None and not any(kwargs.get(name) for name in ("cafile", "capath", "cadata")):
        try:
            context.load_verify_locations(cafile=str(_BUNDLE))
        except (OSError, ssl.SSLError):
            pass
    return context


def ensure_https_trust(*, platform: str | None = None, environ=None) -> Path | None:
    """Trust certifi's roots as well as Windows' own. Safe to call more than once."""
    global _BUNDLE
    if (platform or sys.platform) != "win32":
        return None
    environ = os.environ if environ is None else environ
    if _BUNDLE is None or not _BUNDLE.is_file():
        _BUNDLE = certificate_bundle()
    if _BUNDLE is None:
        return None
    environ.setdefault("SSL_CERT_FILE", str(_BUNDLE))
    ssl._create_default_https_context = _https_context
    return _BUNDLE
