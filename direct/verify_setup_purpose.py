"""The first start's question: Standard Arduino, MicroPython or both, before any download."""
from __future__ import annotations

import ast
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "direct"))

from src.modules import setup_purpose  # noqa: E402


class Store:
    """An in-memory shared configuration in place of the real file."""

    def __init__(self, data=None):
        self.data = data if data is not None else {"other": "kept"}

    def load(self, fresh=True):
        import copy
        return copy.deepcopy(self.data)

    def save(self, data):
        self.data = data
        return True

    def patches(self):
        return (patch("main.core.config._load_raw_config", side_effect=self.load),
                patch("main.core.config._save_raw_config", side_effect=self.save))


class PurposeChecks(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        for item in self.store.patches():
            item.start()
            self.addCleanup(item.stop)

    def test_unanswered_installation_keeps_the_old_default(self):
        self.assertIsNone(setup_purpose.saved())
        self.assertEqual(setup_purpose.current(), setup_purpose.ARDUINO)
        self.assertTrue(setup_purpose.wants_arduino())
        self.assertFalse(setup_purpose.wants_micropython())

    def test_answer_is_kept_in_the_shared_section_beside_other_settings(self):
        setup_purpose.save(setup_purpose.MICROPYTHON)
        self.assertEqual(self.store.data["shared"]["setup_purpose"], "micropython")
        self.assertEqual(self.store.data["other"], "kept")
        self.assertFalse(setup_purpose.wants_arduino())
        self.assertTrue(setup_purpose.wants_micropython())
        with self.assertRaises(ValueError):
            setup_purpose.save("rust")

    def test_adding_the_other_part_later_makes_both(self):
        self.assertEqual(setup_purpose.combine(None, "arduino"), "arduino")
        self.assertEqual(setup_purpose.combine("arduino", "arduino"), "arduino")
        self.assertEqual(setup_purpose.combine("micropython", "arduino"), "both")
        self.assertEqual(setup_purpose.combine("both", "micropython"), "both")
        setup_purpose.save("micropython")
        self.assertEqual(setup_purpose.apply_requests(["--install-arduino"]), "both")
        self.assertEqual(setup_purpose.saved(), "both")

    def test_first_start_is_asked_but_older_installations_never_are(self):
        with tempfile.TemporaryDirectory() as folder:
            core = Path(folder)
            with patch.object(setup_purpose, "micropython_present", return_value=False):
                self.assertTrue(setup_purpose.needs_question(core, []))
                self.assertFalse(setup_purpose.needs_question(core, ["--install-esp-idf"]))
                (core / "packages" / "toolchain-xtensa").mkdir(parents=True)
                self.assertFalse(setup_purpose.needs_question(core, []))
            self.assertEqual(setup_purpose.saved(), "arduino")
            self.store.data = {}
            with patch.object(setup_purpose, "micropython_present", return_value=True):
                self.assertFalse(setup_purpose.needs_question(core, []))
            self.assertEqual(setup_purpose.saved(), "both")
            # A recorded answer is final.
            with patch.object(setup_purpose, "arduino_present", side_effect=AssertionError):
                self.assertFalse(setup_purpose.needs_question(core, []))

    def test_terminal_question_accepts_numbers_and_names(self):
        for text, purpose in (("1", "arduino"), ("Standard Arduino", "arduino"), ("2\n", "micropython"),
                              ("m", "micropython"), ("3", "both"), ("Both", "both")):
            self.assertEqual(setup_purpose.parse_terminal_answer(text), purpose)
        self.assertIsNone(setup_purpose.parse_terminal_answer("rust"))

        class Tty(io.StringIO):
            def isatty(self):
                return True

        out = io.StringIO()
        self.assertEqual(setup_purpose.ask_in_terminal(Tty("x\n2\n"), out), "micropython")
        self.assertIn(setup_purpose.QUESTION, out.getvalue())
        self.assertEqual(setup_purpose.ask_in_terminal(Tty("\n"), io.StringIO()), "arduino")
        # Without a terminal nobody can answer: setup keeps doing what it always did.
        self.assertEqual(setup_purpose.ask_in_terminal(io.StringIO("2\n"), io.StringIO()), "arduino")

    def test_micropython_only_start_needs_no_arduino_boards(self):
        from src.modules import offline_mode
        config = {"shared": {"setup_purpose": "micropython"}}
        with patch.object(offline_mode, "offline_enabled", return_value=False), \
                patch("src.modules.offline_bootstrap.ready", side_effect=AssertionError):
            self.assertTrue(offline_mode.startup_ready(ROOT / "missing-core", config=config,
                                                       ignore_pending=True))


class LinuxWindowChecks(unittest.TestCase):
    def test_question_waits_for_the_shown_window_then_returns_the_choice(self):
        sys.path.insert(0, str(ROOT / "direct" / "ubuntu"))
        from direct.ubuntu.bootstrap_view import BootstrapWindow, REPLIES
        self.assertEqual({REPLIES[name] for name in ("arduino", "micropython", "both")},
                         {b"a", b"m", b"b"})
        window = BootstrapWindow(io.StringIO(), 1, reply=io.BytesIO())
        replies = iter(["shown", None, "micropython"])
        with patch.object(window, "_send", return_value=True) as send, \
                patch.object(window, "_read_reply", side_effect=lambda timeout: next(replies)), \
                patch.object(window, "alive", return_value=True):
            self.assertEqual(window.ask_purpose(), "micropython")
        send.assert_called_once_with("purpose_offer")

    def test_window_that_never_shows_the_question_is_not_waited_on(self):
        from direct.ubuntu.bootstrap_view import BootstrapWindow
        window = BootstrapWindow(io.StringIO(), 1, reply=io.BytesIO())
        with patch.object(window, "_send", return_value=True), \
                patch.object(window, "_read_reply", return_value=None):
            self.assertIsNone(window.ask_purpose())
        self.assertIsNone(BootstrapWindow(io.StringIO(), 1).ask_purpose())


class WindowsSetupChecks(unittest.TestCase):
    def test_arduino_tools_are_prepared_only_when_chosen(self):
        source = (ROOT / "src/modules/bootstrap.py").read_text(encoding="utf-8-sig")
        # Asked as soon as the window can show it; its answer is used after what every choice needs.
        asked = source.index("gui.ask_purpose, purpose_core)")
        self.assertLess(asked, source.index('log_section("Checking pip & Python Dependencies")'))
        self.assertLess(source.index("setup_purpose_chosen = purpose_answer.result()"),
                        source.index('log_section("Checking Arduino-CLI")'))
        tree = ast.parse(source)
        guarded = set()
        for node in ast.walk(tree):
            if (isinstance(node, ast.If) and isinstance(node.test, ast.Name)
                    and node.test.id == "arduino_wanted"):
                for child in ast.walk(node):
                    if isinstance(child, ast.Call) and isinstance(child.func, ast.Name):
                        guarded.add(child.func.id)
        self.assertIn("ensure_arduino_cli", guarded)
        self.assertIn('esp_idf_requested = "--install-esp-idf" in sys.argv or micropython_wanted', source)


class PanelChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_floating_panel_offers_three_choices_and_answers_once(self):
        from verify_controls import bootstrap_fixture
        from PySide6.QtWidgets import QFrame
        for lite in (False, True):
            dialog, _gui, _namespace = bootstrap_fixture(lite=lite)
            self.addCleanup(dialog.deleteLater)
            dialog.resize(720, 520)
            dialog.show()
            reply = Mock()
            dialog.show_purpose_offer(reply)
            self.app.processEvents()
            self.assertTrue(dialog.purpose_offer_open())
            scrim = dialog.findChild(QFrame, "purposeScrim")
            panel = dialog.findChild(QFrame, "purposePanel")
            self.assertEqual(scrim.geometry(), dialog.rect())
            self.assertTrue(dialog.rect().contains(panel.geometry().translated(scrim.pos())))
            names = {button.objectName() for button in dialog._purpose_buttons.values()}
            self.assertEqual(names, {"purpose_arduino", "purpose_micropython", "purpose_both"})
            # The question is the window's own card (glass, or paper in MCU Lite) over its frosted panes.
            from main.qt.setup_components import GlassCard
            from src.modules.bootstrap_paper import PaperCard
            self.assertIsInstance(panel, PaperCard if lite else GlassCard)
            frosted = [child for child in dialog._purpose_blurred if child.graphicsEffect() is not None]
            self.assertTrue(frosted, "the panes behind the question are blurred")
            self.assertNotIn(scrim, frosted)
            dialog._purpose_buttons["both"].click()
            self.app.processEvents()
            reply.assert_called_once_with("both")
            self.assertFalse(dialog.purpose_offer_open())
            self.assertTrue(all(child.graphicsEffect() is None for child in frosted), "the blur ends with the question")
            dialog.close()


if __name__ == "__main__":
    unittest.main()
