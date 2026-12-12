#!/usr/bin/env python3
"""HTTPS downloads on Windows trust the bundled certificate list as well as Windows'.

Some Windows installations hold only a few root certificates, so GitHub's chain
fails there. https_trust adds certifi's list to Python's default HTTPS context and
names it in SSL_CERT_FILE for child processes; nothing changes on other systems.
"""
from __future__ import annotations

from pathlib import Path
import ssl
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.modules import https_trust  # noqa: E402


class HttpsTrustChecks(unittest.TestCase):
    def setUp(self):
        self.original = ssl._create_default_https_context
        self.addCleanup(setattr, ssl, "_create_default_https_context", self.original)

    def test_other_systems_are_left_alone(self):
        environ = {}
        self.assertIsNone(https_trust.ensure_https_trust(platform="linux", environ=environ))
        self.assertEqual(environ, {})
        self.assertIs(ssl._create_default_https_context, self.original)

    def test_windows_contexts_load_the_bundle_and_children_inherit_it(self):
        bundle = https_trust.certificate_bundle()
        if not bundle:
            self.skipTest("certifi is not installed in this environment")
        bundle = str(bundle)
        environ = {}
        self.assertEqual(str(https_trust.ensure_https_trust(platform="win32", environ=environ)), bundle)
        self.assertEqual(environ["SSL_CERT_FILE"], bundle)
        loaded = []
        with patch.object(ssl.SSLContext, "load_verify_locations",
                          lambda self, *a, **k: loaded.append(k.get("cafile"))):
            ssl._create_default_https_context()
        self.assertIn(bundle, loaded)
        # Idempotent, and an existing choice of the user is kept.
        environ = {"SSL_CERT_FILE": "chosen.pem"}
        https_trust.ensure_https_trust(platform="win32", environ=environ)
        https_trust.ensure_https_trust(platform="win32", environ=environ)
        self.assertEqual(environ["SSL_CERT_FILE"], "chosen.pem")

    def test_downloaders_call_it(self):
        for relative in ("src/modules/bootstrap.py", "src/modules/micropython_tools.py", "main/mcu_flash_gui.py"):
            text = (ROOT / relative).read_text(encoding="utf-8-sig")
            self.assertIn("ensure_https_trust", text, relative)


if __name__ == "__main__":
    unittest.main(verbosity=2)
