"""Secret Keys: sealed stores, build injection and the window, hardware- and network-free."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from main.core import secret_keys  # noqa: E402

TRICKY = 'my "net" \\ ??= tab\there\nline ✓'


class Computer:
    """A computer: its own app data and key."""

    def __init__(self, root: Path):
        self.home = root
        self.patches = [mock.patch.object(secret_keys, "_home", lambda: root),
                        mock.patch.object(secret_keys, "_computer_key_cache", None)]
        if sys.platform == "win32":  # Windows keeps the real key in Credential Manager: never touch it here.
            key = os.urandom(32)
            self.patches.append(mock.patch.object(secret_keys, "_load_computer_key", lambda: key))

    def __enter__(self):
        for patch in self.patches:
            patch.start()
        return self

    def __exit__(self, *_exc):
        for patch in reversed(self.patches):
            patch.stop()


class FakeVault:
    """The signed-in account's secret_vault node, as the database stores it."""

    def __init__(self):
        self.data = {}
        self.is_authenticated = True
        self.account_id = "account0001"
        self.account_password = "account password"
        self.account_checks = 0

    def verify_account_password(self, password):
        self.account_checks += 1
        return password == self.account_password

    def secret_vault(self, method, path="", payload=None):
        node, parts = self.data, [part for part in path.split("/") if part]
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        if method == "GET":
            for part in parts:
                node = node.get(part, {})
            return node or None
        if method == "PUT" and not parts:
            self.data = dict(payload)
        elif method == "PUT":
            node[parts[-1]] = payload
        elif method == "DELETE":
            node.pop(parts[-1], None)
        return payload


class SecretKeyStores(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="secret-keys-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.one, self.two = self.tmp / "WEB_TEST", self.tmp / "OTHER"
        for sketch in (self.one, self.two):
            sketch.mkdir()
            (sketch / f"{sketch.name}.ino").write_text("void setup(){ WiFi.begin(WIFI_SSID, WIFI_PASSWORD); }\n"
                                                      "void loop(){}\n", encoding="utf-8")

    def sources(self, sketch):
        return sorted(sketch.glob("*.ino"))

    def test_local_keys_stay_sealed_in_their_own_sketch(self):
        with Computer(self.tmp / "pc"):
            secret_keys.store("local", "WIFI_SSID", TRICKY, self.one)
            stored = secret_keys.local_path(self.one)
            self.assertEqual(stored.parent.name, ".mcu_flasher_build_cache")
            raw = stored.read_text(encoding="utf-8")
            self.assertNotIn("my", raw)
            self.assertEqual(secret_keys.reveal("local", "WIFI_SSID", self.one), TRICKY)
            self.assertEqual(secret_keys.names("local", self.two), [])
            self.assertEqual(secret_keys.build_values(self.two, self.sources(self.two)), {})
            # The sketch's files list shows nothing new: only the hidden build folder changed.
            self.assertEqual(sorted(path.name for path in self.one.iterdir()), [".mcu_flasher_build_cache", "WEB_TEST.ino"])
            secret_keys.remove("local", "WIFI_SSID", self.one)
            self.assertEqual(secret_keys.names("local", self.one), [])

    def test_builds_get_only_named_keys_and_the_sketchs_own_wins(self):
        with Computer(self.tmp / "pc"):
            secret_keys.store("global", "WIFI_SSID", "home-net")
            secret_keys.store("global", "WIFI_PASSWORD", "hunter22")
            secret_keys.store("global", "UNUSED_TOKEN", "never sent")
            secret_keys.store("local", "WIFI_SSID", "lab-net", self.one)
            text = secret_keys.DEFAULT_TYPE
            self.assertEqual(secret_keys.build_values(self.one, self.sources(self.one)),
                             {"WIFI_SSID": (text, "lab-net"), "WIFI_PASSWORD": (text, "hunter22")})
            self.assertEqual(secret_keys.build_values(self.two, self.sources(self.two)),
                             {"WIFI_SSID": (text, "home-net"), "WIFI_PASSWORD": (text, "hunter22")})
            first = secret_keys.digest({"WIFI_SSID": "lab-net"})
            self.assertEqual(first, secret_keys.digest({"WIFI_SSID": "lab-net"}))
            self.assertNotEqual(first, secret_keys.digest({"WIFI_SSID": "lab-net2"}))
            self.assertEqual(secret_keys.digest({}), "")

    def test_each_sketch_says_which_store_wins_for_a_name_in_both(self):
        text = secret_keys.DEFAULT_TYPE
        with Computer(self.tmp / "pc"):
            for sketch in (self.one, self.two):
                secret_keys.store("local", "WIFI_SSID", "lab-net", sketch)
            secret_keys.store("global", "WIFI_SSID", "home-net")
            self.assertEqual(secret_keys.priority(self.one), "local")
            secret_keys.set_priority(self.one, "global")
            used = lambda sketch: secret_keys.build_values(sketch, self.sources(sketch))["WIFI_SSID"]
            self.assertEqual((used(self.one), used(self.two)), ((text, "home-net"), (text, "lab-net")))
            # Later changes to the sketch's own keys keep its choice.
            secret_keys.store("local", "WIFI_PASSWORD", "only here", self.one)
            secret_keys.remove("local", "WIFI_SSID", self.one)
            self.assertEqual(secret_keys.priority(self.one), "global")
            self.assertEqual(secret_keys.build_values(self.one, self.sources(self.one))["WIFI_PASSWORD"],
                             (text, "only here"))
            secret_keys.set_priority(self.one, "local")
            self.assertEqual(secret_keys.priority(self.one), "local")

    def test_without_keys_a_build_costs_no_cryptography(self):
        with Computer(self.tmp / "pc"), mock.patch.object(secret_keys, "_computer_key", side_effect=AssertionError):
            self.assertEqual(secret_keys.build_values(self.one, self.sources(self.one)), {})

    def test_another_computers_key_asks_for_the_value_again(self):
        with Computer(self.tmp / "pc"):
            secret_keys.store("local", "WIFI_SSID", "lab-net", self.one)
        with Computer(self.tmp / "laptop"):
            self.assertIsNone(secret_keys.reveal("local", "WIFI_SSID", self.one))
            with self.assertRaisesRegex(secret_keys.SecretKeyError, "another computer"):
                secret_keys.build_values(self.one, self.sources(self.one))

    def test_names_are_constants_and_values_are_bounded(self):
        for bad in ("wifi", "1ABC", "A-B", "", "MCU_ANY", "A" * 65):
            self.assertTrue(secret_keys.name_problem(bad), bad)
        self.assertEqual(secret_keys.name_problem("WIFI_SSID"), "")
        with Computer(self.tmp / "pc"), self.assertRaises(secret_keys.SecretKeyError):
            secret_keys.store("global", "BIG", "x" * (secret_keys.MAX_VALUE + 1))

    def test_generated_header_and_module_carry_values_exactly(self):
        values = {"WIFI_SSID": TRICKY, "EMPTY": "", "PORT": ("int", "8080"), "MAC": ("uint8_t[]", "DE:AD")}
        namespace = {}
        exec(secret_keys.python_module(values), namespace)
        self.assertEqual({name: namespace[name] for name in values},
                         {"WIFI_SSID": TRICKY, "EMPTY": "", "PORT": 8080, "MAC": b"\xde\xad"})
        compiler = shutil.which("cc") or shutil.which("gcc")
        if not compiler:
            self.skipTest("no C compiler")
        (self.tmp / secret_keys.HEADER).write_text(secret_keys.c_header(values), encoding="utf-8")
        program = self.tmp / "show.c"
        program.write_text('#include <stdio.h>\nstatic const unsigned char mac[] = MAC;\n'
                           'int main(void){fputs(WIFI_SSID, stdout);return EMPTY[0] + (PORT != 8080) + (mac[1] != 0xAD);}\n',
                           encoding="utf-8")
        built = self.tmp / "show"
        subprocess.run([compiler, "-include", str(self.tmp / secret_keys.HEADER), str(program), "-o", str(built)],
                       check=True, capture_output=True)
        self.assertEqual(subprocess.run([str(built)], capture_output=True, check=True).stdout.decode("utf-8"), TRICKY)

    def test_types_decide_how_a_build_writes_each_value(self):
        self.assertEqual(secret_keys.literals("int", "42"), ("((int)42)", "42"))
        self.assertEqual(secret_keys.literals("bool", "TRUE"), ("true", "True"))
        self.assertEqual(secret_keys.literals("IPAddress", "192.168.001.10"),
                         ("IPAddress(192, 168, 1, 10)", '"192.168.1.10"'))
        self.assertEqual(secret_keys.literals("py:list", "[1, 2]"), (None, "[1, 2]"))
        for type_, value in (("uint8_t", "256"), ("int8_t", "-129"), ("char", "AB"), ("float", "nan"),
                             ("py:dict", "[1]"), ("IPAddress", "1.2.3"), ("bool", "maybe")):
            self.assertTrue(secret_keys.value_problem(type_, value), (type_, value))
        with self.assertRaisesRegex(secret_keys.SecretKeyError, "cannot use"):
            secret_keys.c_header({"ITEMS": ("py:list", "[1, 2]")})
        with Computer(self.tmp / "pc"):
            secret_keys.store("global", "PORT", "8080", type_="int")
            self.assertEqual(secret_keys.entries("global"), [("PORT", "int", "8080")])
            with self.assertRaisesRegex(secret_keys.SecretKeyError, "whole number"):
                secret_keys.store("global", "PORT", "eighty", type_="int")

    def test_header_is_removed_when_no_key_is_used(self):
        with Computer(self.tmp / "pc"):
            mark = secret_keys.write_header(self.tmp, {"WIFI_SSID": "x"})
            self.assertTrue(mark.startswith("-DMCU_SECRET_KEYS_ID=k"))
            self.assertTrue((self.tmp / secret_keys.HEADER).is_file())
            self.assertEqual(secret_keys.write_header(self.tmp, {}), "")
            self.assertFalse((self.tmp / secret_keys.HEADER).exists())


class CloudVault(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="secret-vault-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.vault = FakeVault()

    def test_cloud_keys_follow_the_account_to_any_computer_without_a_passphrase(self):
        with Computer(self.tmp / "pc"):
            self.assertEqual(secret_keys.refresh_cloud(self.vault), [])  # A new account: no keys, nothing to unlock.
            secret_keys.store_cloud(self.vault, "API_TOKEN", "s3cr3t-value")
            self.assertNotIn("s3cr3t", repr(self.vault.data))
            self.assertEqual(secret_keys.names("cloud"), ["API_TOKEN"])
            sketch = self.tmp / "S"
            sketch.mkdir()
            (sketch / "main.py").write_text("from secret_keys import API_TOKEN\n", encoding="utf-8")
            # Cloud Keys are a wallet: no build reads them until one is added to Local or Global Keys.
            self.assertEqual(secret_keys.build_values(sketch, [sketch / "main.py"]), {})
            secret_keys.store_cloud(self.vault, "API_PORT", "443", "py:int")
            self.assertEqual(secret_keys.copy_from_cloud("local", "API_PORT", sketch), "py:int")
            self.assertEqual(secret_keys.copy_from_cloud("global", "API_TOKEN"), secret_keys.DEFAULT_TYPE)
            (sketch / "main.py").write_text("from secret_keys import API_TOKEN, API_PORT\n", encoding="utf-8")
            self.assertEqual(secret_keys.build_values(sketch, [sketch / "main.py"]),
                             {"API_TOKEN": (secret_keys.DEFAULT_TYPE, "s3cr3t-value"), "API_PORT": ("py:int", "443")})
            for scope, name in (("cloud", "API_TOKEN"), ("global", "NOT_THERE")):
                with self.assertRaises(secret_keys.SecretKeyError):
                    secret_keys.copy_from_cloud(scope, name)
            secret_keys.remove("global", "API_TOKEN")
            secret_keys.remove("local", "API_PORT", sketch)
            secret_keys.remove_cloud(self.vault, "API_PORT")
            vault_key = self.vault.data["key"]
            secret_keys.store_cloud(self.vault, "OTHER_TOKEN", "x")
            self.assertEqual(self.vault.data["key"], vault_key)  # One key per account, made with its first Cloud Key.
        with Computer(self.tmp / "laptop"):
            self.assertEqual(secret_keys.names("cloud"), [])
            self.assertEqual(secret_keys.refresh_cloud(self.vault), ["API_TOKEN", "OTHER_TOKEN"])  # Signed in is enough.
            self.assertEqual(secret_keys.reveal("cloud", "API_TOKEN"), "s3cr3t-value")
            secret_keys.remove_cloud(self.vault, "API_TOKEN")
            self.assertEqual(secret_keys.names("cloud"), ["OTHER_TOKEN"])
            secret_keys.forget_cloud()
            self.assertEqual(secret_keys.names("cloud"), [])
            self.vault.is_authenticated = False
            with self.assertRaises(secret_keys.SecretKeyError):
                secret_keys.store_cloud(self.vault, "API_TOKEN", "x")


    def test_one_password_per_account_opens_secret_keys_on_every_computer(self):
        with Computer(self.tmp / "pc"):
            for unusable in ("short", "x" * 19):  # A new password: 6 to 18 characters (owner, December 16).
                with self.assertRaisesRegex(secret_keys.SecretKeyError, "6 to 18"):
                    secret_keys.set_password(self.vault, unusable)
            self.assertNotIn("password", self.vault.data)
            for usable in ("sesame", "x" * 18):
                self.assertEqual(secret_keys.password_problem(usable), "", usable)
            # A password made under the old rule (8 or more, no cap) still opens the vault.
            older = "an older passphrase over 18"
            self.assertTrue(secret_keys.password_matches(older, secret_keys._password_check(older, b"0" * 16)))
            secret_keys.set_password(self.vault, "open sesame")
            check = self.vault.data["password"]
            self.assertTrue(check.startswith("scrypt:"))
            self.assertNotIn("open sesame", check)
            self.assertEqual(secret_keys.cached_password("account0001"), check)  # This computer's copy: offline too.
            self.assertEqual(secret_keys.cached_password("another-account"), "")
            self.assertTrue(secret_keys.password_matches("open sesame", check))
            for wrong in ("open sesame!", "", "Open sesame"):
                self.assertFalse(secret_keys.password_matches(wrong, check), wrong)
        with Computer(self.tmp / "laptop"):
            self.assertEqual(secret_keys.cached_password(), "")
            secret_keys.refresh_cloud(self.vault)  # Each sign-in brings the account's check along.
            self.assertTrue(secret_keys.password_matches("open sesame", secret_keys.cached_password("account0001")))
            secret_keys.forget_cloud()
            self.assertEqual(secret_keys.cached_password(), "")


class SecretKeysWindowChecks(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        self.tmp = Path(tempfile.mkdtemp(prefix="secret-window-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.sketch = self.tmp / "WEB_TEST"
        self.sketch.mkdir()
        computer = Computer(self.tmp / "pc")
        computer.__enter__()
        self.addCleanup(computer.__exit__)
        self.vault = FakeVault()
        self.backend = mock.Mock(sketch_dir_path=str(self.sketch), cloud_sketch_service=self.vault)
        from main.qt.secret_keys_window import SecretKeysWindow
        self.window = SecretKeysWindow(self.backend)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)

    def settle(self):
        """The account answers on a worker thread."""
        for _ in range(500):
            self.app.processEvents()
            if not self.window._busy:
                self.app.processEvents()
                return
            time.sleep(0.01)
        self.fail("The account did not answer.")

    def open(self, password=None):
        self.window.show()
        self.settle()
        if password is not None:
            self.assertEqual(self.window._gate_mode, "enter")
            self.window.password_edit.setText(password)
            self.window.gate_button.click()
            self.settle()
            self.grown()

    def grown(self):
        """Unlocking grows the window to the keys' size over a short animation."""
        for _ in range(300):
            if self.window._grow is None:
                self.app.processEvents()  # The entry row lines up with the columns' last sizes.
                return
            self.app.processEvents()
            time.sleep(0.01)
        self.fail("The window did not finish growing.")

    def test_every_opening_asks_for_the_accounts_password(self):
        window, vault = self.window, self.vault
        # No account and no password on this computer: Local and Global Keys open at once.
        vault.is_authenticated = False
        self.open()
        self.assertIs(window.pages.currentWidget(), window.keys_page)
        secret_keys.store("global", "OTA_PASSWORD", "board-pass")
        window.show_scope("global")
        self.assertEqual(window.table.rowCount(), 1)
        self.assertFalse(window.editor_row.isHidden())
        self.assertTrue(window.cloud_add_button.isHidden(), "Signed out: no Cloud Keys to add from")
        # Only Cloud Keys asks to sign in, and then for the account's Secret Keys password.
        window.show_scope("cloud")
        self.assertFalse(window.sign_in_panel.isHidden())

        def signed_in(*_args, **_kwargs):
            vault.is_authenticated = True

        with mock.patch("main.qt.cloud_sketch_panel.show_cloud_dialog", side_effect=signed_in) as cloud:
            window.sign_in_button.click()
        cloud.assert_called_once_with(self.backend, parent=window, sign_in_only=True)
        self.settle()
        self.assertIs(window.pages.currentWidget(), window.gate)
        # An account without one makes it: 6 to 18 characters, typed twice.
        self.assertEqual(window._gate_mode, "create")
        self.assertFalse(window.confirm_edit.isHidden())
        for new, again, problem in (("short", "short", "6 to 18"), ("x" * 19, "x" * 19, "6 to 18"),
                                   ("open sesame", "open sesame!", "do not match")):
            window.password_edit.setText(new)
            window.confirm_edit.setText(again)
            window.gate_button.click()
            self.assertIn(problem, window.gate_status.text())
        self.assertIs(window.pages.currentWidget(), window.gate)
        window.password_edit.setText("open sesame")
        window.confirm_edit.setText("open sesame")
        window.gate_button.click()
        self.settle()
        self.assertIs(window.pages.currentWidget(), window.keys_page)
        self.assertTrue(secret_keys.password_matches("open sesame", vault.data["password"]))
        self.assertEqual(window._scope, "cloud")
        self.assertTrue(window.sign_in_panel.isHidden())
        secret_keys.store("local", "WIFI_SSID", "lab-net", self.sketch)
        window.show_scope("local")
        self.assertEqual(window.table.rowCount(), 1)
        # Closing locks it: the next opening shows nothing until the password is entered again.
        window.hide()
        self.assertIs(window.pages.currentWidget(), window.gate)
        self.assertEqual(window.table.rowCount(), 0)
        window.show_scope("local")  # The main window refreshes the scope before showing it again.
        self.assertEqual(window.table.rowCount(), 0)
        self.open()
        self.assertEqual(window._gate_mode, "enter")
        window.password_edit.setText("wrong password")
        window.gate_button.click()
        self.settle()
        self.assertEqual(window.gate_status.text(), "Wrong password.")
        self.assertEqual(vault.account_checks, 1, "Not its own password: tried as the account's, online")
        self.assertIs(window.pages.currentWidget(), window.gate)
        window.password_edit.setText("open sesame")
        window.gate_button.click()
        self.assertIs(window.pages.currentWidget(), window.keys_page)
        self.assertEqual(window.table.rowCount(), 1)
        # Signed out (the session could not be restored), this computer's copy still opens it.
        window.hide()
        vault.is_authenticated = False
        self.open("open sesame")
        self.assertIs(window.pages.currentWidget(), window.keys_page)

    def test_the_account_password_opens_it_and_offers_a_new_one(self):
        window, vault = self.window, self.vault
        secret_keys.set_password(vault, "forgotten one")
        self.open(vault.account_password)
        self.assertEqual(window._gate_mode, "change")
        self.assertFalse(window.gate_skip.isHidden())
        window.password_edit.setText("brand new pw")
        window.confirm_edit.setText("brand new")
        window.gate_button.click()
        self.assertIn("do not match", window.gate_status.text())
        window.confirm_edit.setText("brand new pw")
        window.gate_button.click()
        self.settle()
        self.assertIs(window.pages.currentWidget(), window.keys_page)
        self.assertTrue(secret_keys.password_matches("brand new pw", vault.data["password"]))
        # Not now keeps the password the account has.
        window.hide()
        self.open(vault.account_password)
        window.gate_skip.click()
        self.assertIs(window.pages.currentWidget(), window.keys_page)
        self.assertTrue(secret_keys.password_matches("brand new pw", vault.data["password"]))
        window.hide()
        self.open("brand new pw")
        self.assertIs(window.pages.currentWidget(), window.keys_page)

    def test_typed_rows_hide_their_keys_and_a_taken_name_asks_first(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QLineEdit, QMessageBox
        window = self.window
        secret_keys.set_password(self.vault, "open sesame")
        self.open("open sesame")
        self.assertIn("WEB_TEST", window.hint.text())
        self.assertGreaterEqual(window.width(), 700, "Secret Keys starts wider than its 560 px")
        # Every type of both languages, under group headings.
        box = window.type_box
        types = [box.itemData(index) for index in range(box.count()) if box.itemData(index)]
        self.assertEqual(types, list(secret_keys.CPP_TYPES) + ["py:" + name for name in secret_keys.PY_TYPES])
        self.assertEqual(box.currentData(), secret_keys.DEFAULT_TYPE)
        # Under the MicroPython heading a type is its bare name; the closed box adds the language.
        names = [box.itemText(index) for index in range(box.count())]
        self.assertNotIn("(MicroPython)", " ".join(names))
        self.assertEqual(box.itemText(box.findData("py:int")), "int")
        box.setCurrentIndex(box.findData("py:int"))
        self.assertEqual(box.shown_text(), "int (MicroPython)")
        box.setCurrentIndex(box.findData("int"))
        self.assertEqual(box.shown_text(), "int")
        box.grab()  # The closed box paints its shown text.
        box.setCurrentIndex(box.findData(secret_keys.DEFAULT_TYPE))
        # Each entry field starts where its column does and is as wide as it allows.
        header = window.table.horizontalHeader()
        for column, field in enumerate((box, window.name_edit, window.value_edit)):
            start = window.table.viewport().mapTo(window, QPoint(header.sectionViewportPosition(column), 0)).x()
            self.assertEqual(field.mapTo(window, QPoint(0, 0)).x(), start, field.accessibleName())
        box.setCurrentIndex(box.findData("int"))
        window.name_edit.setText("PORT")
        window.value_edit.setText("eighty")
        self.assertEqual(window.value_edit.echoMode(), QLineEdit.EchoMode.Password)
        window.save_button.click()
        self.assertIn("whole number", window.status.text())
        window.value_edit.setText("8080")
        window.value_edit.setFocus()
        window.save_button.click()
        self.assertEqual(secret_keys.entries("local", self.sketch), [("PORT", "int", "8080")])
        self.assertIs(window.focusWidget(), window.name_edit, "A save leaves the cursor in Variable for the next key")
        self.assertEqual([window.table.horizontalHeaderItem(column).text() for column in range(3)],
                         ["Type", "Variable", "Key"])
        self.assertEqual((window.table.item(0, 0).text(), window.table.item(0, 1).text()), ("int", "PORT"))
        cell = window.table.cellWidget(0, 2)
        self.assertEqual(cell.text.text(), "\u2022" * 8)
        cell.eye.click()
        self.assertEqual(cell.text.text(), "8080")
        self.assertNotIn("8080", window.status.text())
        # A typed name that is taken asks before replacing it. A save empties the entry row.
        self.assertEqual((window.name_edit.text(), box.currentData()), ("", secret_keys.DEFAULT_TYPE))
        box.setCurrentIndex(box.findData("int"))
        window.name_edit.setText("PORT")
        window.value_edit.setText("9090")
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
            window.save_button.click()
        asked.assert_called_once()
        self.assertIn("PORT already exists in Local Keys", asked.call_args.args[2])
        self.assertEqual(secret_keys.reveal("local", "PORT", self.sketch), "8080")
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            window.save_button.click()
        self.assertEqual(secret_keys.reveal("local", "PORT", self.sketch), "9090")
        # A key picked from the table saves again without asking.
        window.table.setCurrentCell(0, 1)
        self.assertEqual((window.name_edit.text(), box.currentData()), ("PORT", "int"))
        window.value_edit.setText("7070")
        with mock.patch.object(QMessageBox, "question") as asked:
            window.save_button.click()
        asked.assert_not_called()
        self.assertEqual(secret_keys.reveal("local", "PORT", self.sketch), "7070")
        window.name_edit.setText("wifi")
        window.save_button.click()
        self.assertIn("capital", window.status.text())

    def test_cloud_keys_show_only_signed_in(self):
        window, vault = self.window, self.vault
        secret_keys.set_password(vault, "open sesame")
        self.open("open sesame")
        window.show_scope("cloud")
        self.settle()
        self.assertTrue(window.sign_in_panel.isHidden())
        box = window.type_box
        box.setCurrentIndex(box.findData("py:int"))
        window.name_edit.setText("API_PORT")
        window.value_edit.setText("443")
        window.save_button.click()
        self.settle()
        self.assertEqual(vault.data["types"]["API_PORT"], "py:int")
        self.assertEqual((window.table.item(0, 0).text(), window.table.item(0, 1).text()),
                         ("int (MicroPython)", "API_PORT"))
        # Signed out, Cloud Keys shows no names, fields or buttons: only the sign-in panel.
        vault.is_authenticated = False
        window.show_scope("cloud")
        self.assertFalse(window.sign_in_panel.isHidden())
        for widget in (window.table, window.editor_row, window.save_button, window.delete_button):
            self.assertTrue(widget.isHidden(), widget)
        self.assertEqual(window.table.rowCount(), 0)

        def signed_in(*_args, **_kwargs):
            vault.is_authenticated = True

        with mock.patch("main.qt.cloud_sketch_panel.show_cloud_dialog", side_effect=signed_in) as cloud:
            window.sign_in_button.click()
            cloud.assert_called_once_with(self.backend, parent=window, sign_in_only=True)
            self.assertTrue(window.sign_in_panel.isHidden())
            self.settle()
            self.assertEqual(window.table.rowCount(), 1)
            window.sign_in_button.click()  # Signed in already (from the Cloud window meanwhile): nothing to ask.
            self.settle()
            cloud.assert_called_once()
        window.show_scope("local")
        self.assertTrue(window.sign_in_panel.isHidden())
        self.assertFalse(window.table.isHidden())
        self.assertFalse(window.editor_row.isHidden())

    def test_an_account_that_does_not_answer_never_locks_local_and_global_keys(self):
        window, vault = self.window, self.vault
        secret_keys.store("global", "OTA_PASSWORD", "board-pass")
        with mock.patch.object(secret_keys, "refresh_cloud", side_effect=RuntimeError("Fixture outage")):
            self.open()
            self.assertIs(window.pages.currentWidget(), window.keys_page)
            self.assertIn("could not reach your account", window.status.text())
            window.show_scope("global")
            self.assertEqual(window.table.rowCount(), 1)
            self.assertTrue(window.cloud_add_button.isHidden())
            window.name_edit.setText("WIFI_SSID")
            window.value_edit.setText("lab-net")
            window.save_button.click()
            self.assertEqual(secret_keys.reveal("global", "WIFI_SSID"), "lab-net")
            # Only the Cloud tab waits for the account, with a way to try it again.
            window.show_scope("cloud")
            self.assertFalse(window.sign_in_panel.isHidden())
            self.assertEqual(window.sign_in_heading.text(), "Cloud Keys could not reach your account")
            self.assertEqual(window.sign_in_about.text(), "Fixture outage")
            self.assertEqual(window.sign_in_button.text(), "Try again")
            for widget in (window.table, window.editor_row, window.save_button, window.delete_button):
                self.assertTrue(widget.isHidden(), widget)
            window.show_scope("local")
            self.assertTrue(window.sign_in_panel.isHidden())
            window.show_scope("cloud")
        window.sign_in_button.click()  # The account answers now: it asks for its Secret Keys password.
        self.settle()
        self.assertIs(window.pages.currentWidget(), window.gate)
        self.assertEqual(window._gate_mode, "create")
        # With a password on this computer, an outage still opens everything with that password.
        window.hide()
        secret_keys.set_password(vault, "open sesame")
        with mock.patch.object(secret_keys, "refresh_cloud", side_effect=RuntimeError("Fixture outage")):
            self.open("open sesame")
        self.assertIs(window.pages.currentWidget(), window.keys_page)

    def test_cloud_keys_are_a_wallet_added_to_local_or_global_keys(self):
        window, vault = self.window, self.vault
        secret_keys.set_password(vault, "open sesame")
        secret_keys.store_cloud(vault, "API_TOKEN", "tok-123")
        secret_keys.store_cloud(vault, "API_PORT", "443", "py:int")
        self.open("open sesame")
        window.show_scope("global")
        self.assertFalse(window.cloud_add_button.isHidden())
        self.assertTrue(window.cloud_add_button.isEnabled())
        # Add from Cloud opens a window of its own over Secret Keys, not a dropdown.
        window.cloud_add_button.click()
        picker = window.cloud_picker
        self.assertIsNotNone(picker)
        self.assertTrue(picker.isWindow() and picker.isVisible())
        self.assertEqual(picker.windowTitle(), "Add from Cloud")
        self.assertIn("Global Keys", picker.about.text())
        names = sorted(picker.table.item(row, 0).text() for row in range(picker.table.rowCount()))
        self.assertEqual(names, ["API_PORT", "API_TOKEN"])
        shown = " ".join(picker.table.item(row, column).text() for row in range(picker.table.rowCount())
                         for column in range(2))
        self.assertNotIn("tok-123", shown, "The picker names keys and types, never their values")
        window.cloud_add_button.click()  # A second click brings the same window forward.
        self.assertIs(window.cloud_picker, picker)
        picker.reject()
        self.app.processEvents()
        self.assertIsNone(window.cloud_picker)
        self.assertEqual(secret_keys.entries("global"), [], "Cancel adds nothing")
        window.cloud_add_button.click()
        picker = window.cloud_picker
        port = next(row for row in range(picker.table.rowCount()) if picker.table.item(row, 0).text() == "API_PORT")
        self.assertFalse(picker.add_button.isEnabled(), "Nothing is ticked yet")
        self.tick(picker, port)
        self.assertEqual((picker.chosen(), picker.add_button.text()), (["API_PORT"], "Add key"))
        picker.add_button.click()
        self.app.processEvents()
        self.assertIsNone(window.cloud_picker)
        self.assertEqual(secret_keys.reveal("global", "API_PORT"), "443")
        self.assertEqual((window.table.item(0, 0).text(), window.table.item(0, 1).text()),
                         ("int (MicroPython)", "API_PORT"))
        self.assertIn("Added API_PORT from Cloud Keys to Global Keys", window.status.text())
        with mock.patch.object(window, "_replace", return_value=False):
            window._add_from_cloud(["API_PORT"])
        self.assertIn("kept as it was", window.status.text())
        window.show_scope("local")
        self.assertFalse(window.cloud_add_button.isHidden())
        window._add_from_cloud(["API_TOKEN"])
        self.assertEqual(secret_keys.reveal("local", "API_TOKEN", self.sketch), "tok-123")
        window.show_scope("cloud")
        self.settle()
        self.assertTrue(window.cloud_add_button.isHidden(), "Only Local and Global Keys add from the cloud")
        vault.is_authenticated = False
        window.show_scope("global")
        self.assertTrue(window.cloud_add_button.isHidden(), "Signed out: the button goes")

    @staticmethod
    def tick(picker, row, column=1):
        """A real click on a row: beside its box, or (column 0) on the box itself."""
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        cell = picker.table.visualItemRect(picker.table.item(row, column))
        spot = QPoint(cell.left() + 10, cell.center().y())
        QTest.mouseClick(picker.table.viewport(), Qt.MouseButton.LeftButton, pos=spot)

    def test_several_cloud_keys_are_added_at_once(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        window, vault = self.window, self.vault
        secret_keys.set_password(vault, "open sesame")
        for name in ("KEY_A", "KEY_B", "KEY_C", "KEY_D"):
            secret_keys.store_cloud(vault, name, f"cloud {name}")
        secret_keys.store("global", "KEY_A", "mine")
        secret_keys.store("global", "KEY_B", "mine")
        self.open("open sesame")
        window.show_scope("global")
        window.cloud_add_button.click()
        picker = window.cloud_picker
        self.tick(picker, 0, column=0)  # On the box.
        self.assertEqual(picker.chosen(), ["KEY_A"])
        self.tick(picker, 2)            # Beside it.
        self.tick(picker, 3)
        self.tick(picker, 3, column=0)  # The box again: not this one after all.
        self.tick(picker, 1)
        self.tick(picker, 1)
        self.assertEqual((picker.chosen(), picker.add_button.text()), (["KEY_A", "KEY_C"], "Add 2 keys"))
        picker.table.setCurrentCell(1, 0)
        QTest.keyClick(picker.table, Qt.Key.Key_Space)
        self.assertEqual(picker.chosen(), ["KEY_A", "KEY_B", "KEY_C"])
        with mock.patch.object(window, "_replace", return_value=False) as asked:
            QTest.keyClick(picker.table, Qt.Key.Key_Return)
            self.app.processEvents()
        asked.assert_called_once_with("KEY_A", "KEY_B")  # One question for every name already there.
        self.assertIsNone(window.cloud_picker)
        self.assertEqual([secret_keys.reveal("global", name) for name in ("KEY_A", "KEY_B", "KEY_C")],
                         ["mine", "mine", "cloud KEY_C"])
        self.assertEqual(window.status.text(), "Added KEY_C from Cloud Keys to Global Keys. "
                                               "KEY_A was kept as it was. KEY_B was kept as it was.")
        with mock.patch.object(window, "_replace", return_value=True):
            window._add_from_cloud(["KEY_A", "KEY_D"])
        self.assertEqual([secret_keys.reveal("global", name) for name in ("KEY_A", "KEY_D")],
                         ["cloud KEY_A", "cloud KEY_D"])

    def test_the_priority_switch_is_kept_with_the_sketch(self):
        window = self.window
        secret_keys.set_password(self.vault, "open sesame")
        self.open("open sesame")
        for scope in ("local", "global"):
            window.show_scope(scope)
            self.assertFalse(window.priority_row.isHidden())
        self.assertTrue(window.priority_buttons["local"].isChecked(), "A sketch's own keys win until it says otherwise")
        window.priority_buttons["global"].click()
        self.assertEqual(secret_keys.priority(self.sketch), "global")
        self.assertIn("Global Keys", window.status.text())
        window.show_scope("local")
        self.assertTrue(window.priority_buttons["global"].isChecked() and not window.priority_buttons["local"].isChecked())
        window.show_scope("cloud")
        self.assertTrue(window.priority_row.isHidden())
        self.backend.sketch_dir_path = None  # No sketch: nothing to keep the choice with.
        window.show_scope("global")
        self.assertTrue(window.priority_row.isHidden())

    def test_the_cloud_picker_finds_keys_and_closes_with_the_window(self):
        window, vault = self.window, self.vault
        secret_keys.set_password(vault, "open sesame")
        for index in range(8):
            secret_keys.store_cloud(vault, f"KEY_{index}", str(index))
        secret_keys.store_cloud(vault, "WIFI_SSID", "lab-net")
        self.open("open sesame")
        window.show_scope("local")
        window.cloud_add_button.click()
        picker = window.cloud_picker
        self.assertFalse(picker.find_edit.isHidden(), "A long list can be searched")
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        picker.find_edit.setText("nothing like it")
        QTest.keyClick(picker.find_edit, Qt.Key.Key_Return)
        self.assertEqual(picker.chosen(), [])
        self.assertTrue(picker.isVisible() and not picker.add_button.isEnabled())
        picker.find_edit.setText("wifi")
        QTest.keyClick(picker.find_edit, Qt.Key.Key_Return)  # Find and Enter add the match, once.
        self.app.processEvents()
        self.assertIsNone(window.cloud_picker)
        self.assertEqual(secret_keys.names("local", self.sketch), ["WIFI_SSID"])
        self.assertEqual(window.status.text(), "Added WIFI_SSID from Cloud Keys to Local Keys.")
        window.cloud_add_button.click()
        picker = window.cloud_picker
        window.hide()  # Closing Secret Keys locks it, and the picker goes with it.
        self.app.processEvents()
        self.assertIsNone(window.cloud_picker)
        self.assertEqual(secret_keys.names("local", self.sketch), ["WIFI_SSID"])

    def test_the_password_asks_in_a_small_window_that_grows_to_the_keys(self):
        from main.qt import secret_keys_window as module
        with mock.patch.object(module, "motion_enabled", return_value=True):
            self.check_centered_resize()

    def test_wayland_opens_a_compact_native_window_before_unlock(self):
        from main.qt import secret_keys_window as module
        with mock.patch.object(module.QGuiApplication, "platformName", return_value="wayland"):
            self.window = module.SecretKeysWindow(self.backend)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        with mock.patch.object(module, "motion_enabled", return_value=True):
            self.check_centered_resize()

    def test_growth_near_the_edge_keeps_its_center_until_it_needs_room(self):
        from main.qt import secret_keys_window as module
        window = self.window
        if window._wayland:
            self.skipTest("Wayland places the native frame")
        secret_keys.set_password(self.vault, "open sesame")
        self.open()
        area = module.work_area(window)
        window.move(area.x + 60, area.y + 60)
        self.app.processEvents()
        center = window.frameGeometry().center()
        window.password_edit.setText("open sesame")
        with mock.patch.object(module, "motion_enabled", return_value=True):
            window.gate_button.click()
        grow = window._grow
        grow.pause()
        grow.setCurrentTime(20)
        self.app.processEvents()
        self.assertLessEqual((window.frameGeometry().center() - center).manhattanLength(), 2)
        grow.resume()
        self.grown()
        self.assertGreaterEqual(window.frameGeometry().left(), area.x)
        self.assertGreaterEqual(window.frameGeometry().top(), area.y)

    def check_centered_resize(self):
        from main.qt.window_frame import DIALOG_BAR
        from main.qt import secret_keys_window as module
        window, vault = self.window, self.vault
        page = window.pages.geometry if window._wayland else window.frameGeometry
        size = window.pages.size if window._wayland else window.size

        def check_size(actual, expected):
            # Fractional DPI can round a native resize by one logical pixel.
            difference = actual - expected
            self.assertLessEqual(max(abs(difference.width()), abs(difference.height())), 1)

        secret_keys.set_password(vault, "open sesame")
        window.show()
        self.assertLessEqual(window.width(), module._GATE_SIZE[0])
        self.assertLessEqual(window.height(), module._GATE_SIZE[1] + DIALOG_BAR)
        self.settle()
        self.assertIs(window.pages.currentWidget(), window.gate)
        gate = window.size()
        center = page().center()
        self.assertLessEqual(gate.width(), module._GATE_SIZE[0])
        self.assertLessEqual(gate.height(), module._GATE_SIZE[1] + DIALOG_BAR)
        window.password_edit.setText("wrong password")
        window.gate_button.click()
        self.settle()
        self.assertFalse(window._unlocked)
        self.assertIsNone(window._grow)
        check_size(window.size(), gate)
        opening = window._opening
        window.password_edit.setText("open sesame")
        window.gate_button.click()
        self.assertEqual(window._opening, opening, "Resizing must preserve the unlocked session")
        grow = window._grow
        self.assertIsNotNone(grow, "Unlocking animates the resize")
        grow.pause()
        if window._wayland:
            expanded_frame = window.size()
            self.assertGreater(expanded_frame.width(), gate.width())
            self.assertGreater(expanded_frame.height(), gate.height())
            # The page grows in the room below the window's own title bar.
            center = window.rect().adjusted(0, window.layout().menuBar().height(), 0, 0).center()
        for elapsed in (40, 100, 180):
            grow.setCurrentTime(elapsed)
            self.app.processEvents()
            self.assertLessEqual((page().center() - center).manhattanLength(), 2)
            self.assertGreater(size().width(), gate.width())
            if window._wayland:
                check_size(window.size(), expanded_frame)
        grow.resume()
        self.grown()
        keys = size()
        self.assertLessEqual((page().center() - center).manhattanLength(), 2)
        self.assertGreater(keys.width(), gate.width())
        self.assertGreater(keys.height(), gate.height())
        self.assertGreaterEqual(window.minimumWidth(), min(module._KEYS_MINIMUM[0], keys.width()))
        window._lock()  # Signing into a different account can show the gate in place.
        self.assertIsNotNone(window._grow)
        self.grown()
        check_size(window.size(), gate)
        locked_center = (window.rect().adjusted(0, window.layout().menuBar().height(), 0, 0).center()
                         if window._wayland else center)
        self.assertLessEqual((page().center() - locked_center).manhattanLength(), 2)
        window.hide()  # The next opening asks in the small window again.
        self.open()
        check_size(window.size(), gate)
        # No password to ask (signed out, none on this computer): the keys open at full size at once.
        window.hide()
        vault.is_authenticated = False
        with mock.patch.object(secret_keys, "cached_password", return_value=""):
            self.open()
        self.assertIs(window.pages.currentWidget(), window.keys_page)
        self.assertIsNone(window._grow)
        check_size(size(), keys)


if __name__ == "__main__":
    unittest.main()
