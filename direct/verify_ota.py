"""Wi-Fi (OTA) uploads without hardware: sketch recognition, upload warnings, mDNS answers, and a
simulated ArduinoOTA board on localhost written from Espressif's tools/espota.py and ArduinoOTA.cpp.

Settings and the credential store are replaced by in-memory fakes; nothing reaches the user's
config, keyring or network beyond 127.0.0.1.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import socket
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from main.core import ota, ota_network, ota_upload  # noqa: E402

OTA_SKETCH = r'''#include <WiFi.h>
#include <ArduinoOTA.h>
#define WIFI_SSID "HomeNet"
const char* password = "hunter22";  // the router's password
// ArduinoOTA.setPassword("not-this-one");
/* WiFi.begin("CommentNet", "x"); */
const char* help = "http://garage-door.local/";  // a URL is a string, not a comment
const char page[] PROGMEM = R"rawliteral(
<script>var re = /\/*/; // "odd
</script>)rawliteral";
void setup() {
  WiFi.begin(WIFI_SSID, password);
  ArduinoOTA.setHostname("garage-door");
  ArduinoOTA.setPassword("ota-secret");
  ArduinoOTA.begin();
}
void loop() { ArduinoOTA.handle(); }
'''


class MemoryConfig:
    def __init__(self):
        self.data = {}

    def load(self, fresh=False):
        return json.loads(json.dumps(self.data))

    def save(self, data):
        self.data = json.loads(json.dumps(dict(data)))


class Vault:
    """The OS credential store's interface, in memory."""

    def __init__(self, records):
        self.records = records
        self.status = (True, "")

    def get(self, name):
        return self.records.get(name)

    def set(self, name, value):
        self.records[name] = dict(value)

    def delete(self, name):
        self.records.pop(name, None)


class Fixture(unittest.TestCase):
    def setUp(self):
        audit = ROOT / "temp/audit/ota"
        audit.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=audit)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config, self.vault = MemoryConfig(), {}
        for target, value in (("main.core.config._load_raw_config", self.config.load),
                              ("main.core.config._save_raw_config", self.config.save),
                              ("main.core.credential_store.CredentialStore", lambda: Vault(self.vault))):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def sketch(self, text=OTA_SKETCH, name="GarageDoor"):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.ino").write_text(text, encoding="utf-8")
        return folder


class SketchChecks(Fixture):
    def test_wifi_settings_come_from_code_not_comments_strings_or_pages(self):
        profile = ota.network_profile(self.sketch())
        self.assertEqual(profile["wifi"], {"HomeNet": ota._digest("hunter22")})
        self.assertEqual((profile["ota"], profile["web_ota"], profile["wifi_unknown"]), (True, False, False))
        self.assertEqual(profile["ota_password"], ota._digest("ota-secret"))
        self.assertEqual(profile["ota_password_literal"], "ota-secret")
        self.assertEqual(profile["hostname"], "garage-door")
        self.assertEqual(ota.ota_tags(self.sketch()), ["OTA"])

    def test_wifimulti_access_points_hashes_and_unknown_names(self):
        folder = self.sketch(r'''#include <WiFiMulti.h>
WiFiMulti multi;
String ssid = savedSsid();
void setup() {
  multi.addAP("Upstairs", "pw1");
  multi.addAP(F("Downstairs"), "pw2");
  WiFi.softAP("Setup-AP");
  WiFi.begin();
  WiFi.begin(ssid.c_str(), readPassword());
  ArduinoOTA.setPasswordHash("21232F297A57A5A743894A0E4A801FC3");
  ArduinoOTA.begin();
}''', "Multi")
        profile = ota.network_profile(folder)
        self.assertEqual(profile["wifi"], {"Upstairs": ota._digest("pw1"), "Downstairs": ota._digest("pw2")})
        self.assertEqual(profile["access_point"], {"Setup-AP": ota._digest("")})
        self.assertTrue(profile["wifi_unknown"], "A name the code computes is unknown, not missing")
        self.assertEqual(profile["ota_password"], ota._digest("hash:21232f297a57a5a743894a0e4a801fc3"))
        self.assertIsNone(profile["ota_password_literal"])

    def test_tags_follow_arduino_ota_and_web_updates(self):
        self.assertEqual(ota.ota_tags(self.sketch("void setup(){}\nvoid loop(){}\n", "Blink")), [])
        self.assertEqual(ota.ota_tags(self.sketch("// ArduinoOTA.begin();\nvoid setup(){}", "Commented")), [])
        web = self.sketch('#include <ElegantOTA.h>\nvoid setup(){ ElegantOTA.begin(&server); }', "Elegant")
        self.assertEqual(ota.ota_tags(web), ["OTA"])
        self.assertFalse(ota.network_profile(web)["ota"])
        self.assertEqual(ota.ota_tags(self.root / "missing"), [])

    def test_warnings_name_each_change_that_strands_the_board(self):
        folder = self.sketch()
        before = ota.network_profile(folder)
        self.assertEqual(ota.upload_warnings(before, before, "192.168.1.50"), [])
        self.assertEqual(ota.upload_warnings(None, before, "192.168.1.50"), [])

        def after(old, new):
            (folder / "GarageDoor.ino").write_text(OTA_SKETCH.replace(old, new), encoding="utf-8")
            return " ".join(ota.upload_warnings(before, ota.network_profile(folder), "192.168.1.50"))

        self.assertIn("changed from HomeNet to Cafe", after('"HomeNet"', '"Cafe"'))
        self.assertIn("password for Wi-Fi network HomeNet changed", after('"hunter22"', '"hunter23"'))
        self.assertIn("OTA password changed", after('"ota-secret"', '"new-secret"'))
        self.assertIn("removes the OTA password", after('ArduinoOTA.setPassword("ota-secret");', ""))
        self.assertIn("changes from garage-door to the default name", after('ArduinoOTA.setHostname("garage-door");', ""))
        self.assertIn("No Wi-Fi network name was found", after("WiFi.begin(WIFI_SSID, password);", ""))
        stranded = after("ArduinoOTA.begin();", "")
        self.assertIn("does not start ArduinoOTA", stranded)
        self.assertIn("USB cable", stranded)
        self.assertIn("/update", " ".join(ota.upload_warnings(None, dict(before, ota=False, web_ota=True), "x")))

    def test_records_keep_digests_only(self):
        folder = self.sketch()
        device = {"device": "192.168.1.50", "hostname": "garage-door.local"}
        ota.remember_upload(folder, ota.network_profile(folder), device, "ESP32 Dev Module")
        saved = json.dumps(self.config.data) + (folder / ".mcu_flasher_build_cache" / "ota_upload.json").read_text()
        for secret in ("hunter22", "ota-secret"):
            self.assertNotIn(secret, saved)
        self.assertEqual(set(self.config.data["shared"]["ota_devices"]), {"garage-door.local", "192.168.1.50"})
        self.assertEqual(ota.last_upload({"device": "192.168.1.50"}, None)["wifi"], {"HomeNet": ota._digest("hunter22")})
        # A USB upload records the project only; a new board compares with it.
        other = self.sketch(OTA_SKETCH.replace("HomeNet", "Cafe"), "Other")
        ota.remember_upload(other, board="ESP32 Dev Module")
        self.assertEqual(len(self.config.data["shared"]["ota_devices"]), 2)
        self.assertEqual(ota.last_upload({"device": "10.0.0.9"}, other)["wifi"], {"Cafe": ota._digest("hunter22")})
        self.assertIsNone(ota.last_upload({"device": "10.0.0.9"}, self.root / "never-uploaded"))


class _Packet:
    def __init__(self, answers, additional):
        self.data = bytearray(struct.pack("!6H", 0, 0x8400, 0, answers, 0, additional))
        self._length_at = 0

    def name(self, *labels, then=None) -> int:
        start = len(self.data)
        for label in labels:
            self.data += bytes([len(label)]) + label.encode()
        self.data += struct.pack("!H", 0xC000 | then) if then is not None else b"\0"
        return start

    def record(self, kind, ttl, owner=None):
        if owner is not None:
            self.data += struct.pack("!H", 0xC000 | owner)
        self.data += struct.pack("!HHI", kind, 1, ttl)
        self._length_at = len(self.data)
        self.data += b"\0\0"

    def end(self):
        struct.pack_into("!H", self.data, self._length_at, len(self.data) - self._length_at - 2)


def mdns_answer(*, ttl=120, address="192.168.1.50", txt=("board=esp32s3", "tcp_check=no", "auth_upload=yes")):
    """What ArduinoOTA's MDNS.enableArduino() answers, with compressed names."""
    packet = _Packet(1, 3 if address else 2)
    service = packet.name("_arduino", "_tcp", "local")
    local = service + len("_arduino") + len("_tcp") + 2
    packet.record(12, ttl)
    instance = packet.name("Garage-Door", then=service)
    packet.end()
    packet.record(33, ttl, owner=instance)
    packet.data += struct.pack("!3H", 0, 0, 3232)
    host = packet.name("garage-door", then=local)
    packet.end()
    packet.record(16, ttl, owner=instance)
    packet.data += b"".join(bytes([len(item)]) + item.encode() for item in txt)
    packet.end()
    if address:
        packet.record(1, ttl, owner=host)
        packet.data += socket.inet_aton(address)
        packet.end()
    return bytes(packet.data)


class DiscoveryChecks(Fixture):
    BOARD = {"device": "192.168.1.50", "instance": "Garage-Door", "hostname": "garage-door.local",
             "ota_port": 3232, "board": "esp32s3", "auth": True, "gone": False}

    def test_question_asks_for_a_direct_answer(self):
        packet = ota_network.query_packet()
        self.assertIn(b"\x08_arduino\x04_tcp\x05local\x00", packet)
        self.assertEqual(packet[-4:], struct.pack("!2H", 12, 0x8001), "PTR with the unicast-response bit")

    def test_answers_resolve_compressed_names(self):
        self.assertEqual(ota_network.parse_response(mdns_answer(), "192.168.1.1"), [self.BOARD])
        self.assertEqual(ota_network.parse_response(mdns_answer(address=None), "10.0.0.7")[0]["device"], "10.0.0.7")
        self.assertTrue(ota_network.parse_response(mdns_answer(ttl=0), "x")[0]["gone"], "A goodbye drops the board")
        with patch.object(ota_network, "query", return_value=ota_network.parse_response(mdns_answer(ttl=0), "x")), \
                patch.object(ota_network, "_avahi", return_value=[]):
            self.assertEqual(ota_network.discover(0.1), [])

    def test_damaged_or_foreign_packets_are_ignored(self):
        looping = bytearray(struct.pack("!6H", 0, 0x8400, 0, 1, 0, 0)) + struct.pack("!H", 0xC00C)
        self.assertEqual(ota_network.parse_response(bytes(looping) + b"\0" * 10, "x"), [])
        self.assertEqual(ota_network.parse_response(mdns_answer()[:60], "x"), [])
        self.assertEqual(ota_network.parse_response(ota_network.query_packet(), "x"), [], "A question is not an answer")

    def test_avahi_lines_on_linux(self):
        text = ('+;wlo1;IPv4;Garage\\032Door;_arduino._tcp;local\n'
                '=;wlo1;IPv4;Garage\\032Door;_arduino._tcp;local;garage-door.local;192.168.1.50;3232;'
                '"auth_upload=yes" "ssh_upload=no" "tcp_check=no" "board=esp32"\n'
                '=;wlo1;IPv6;Garage\\032Door;_arduino._tcp;local;garage-door.local;fe80::1;3232;"board=esp32"\n')
        self.assertEqual(ota_network.parse_avahi(text), [dict(self.BOARD, instance="Garage Door", board="esp32")])

    def test_port_rows_name_the_chosen_board_and_sort_by_address(self):
        row = ota.port_entry(self.BOARD, 5.0)
        self.assertEqual((row["device"], row["description"], row["network"]), ("192.168.1.50", "ESP32-S3 (Wi-Fi OTA)", True))
        from main.core.config import remember_port_board
        remember_port_board("192.168.1.50", "My Garage Board")
        self.assertEqual(ota.port_entry(self.BOARD, 5.0)["description"], "My Garage Board (Wi-Fi OTA)")
        registry = {"192.168.1.50": row, "192.168.1.9": dict(row, device="192.168.1.9")}
        listed = ota.ordered_network_ports(registry)
        self.assertEqual([entry["device"] for entry in listed], ["192.168.1.9", "192.168.1.50"])
        self.assertNotIn("seen", listed[0])
        self.assertTrue(ota.is_network_port("192.168.1.9") and not ota.is_network_port("/dev/ttyUSB0"))


class FakeBoard(threading.Thread):
    """ArduinoOTA's side of the upload on 127.0.0.1 (ArduinoOTA.cpp, arduino-esp32 3.3)."""

    def __init__(self, *, password=None, stored="sha256", nonce_length=64, end=b"OK", silent_ok=False):
        super().__init__(daemon=True)
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("127.0.0.1", 0))
        self.udp.settimeout(20)
        self.port = self.udp.getsockname()[1]
        self.password, self.stored, self.nonce_length = password, stored, nonce_length
        self.end_reply, self.silent_ok = end, silent_ok
        self.messages, self.received, self.error, self.resets = [], b"", None, 0
        self.start()

    def _secret(self):
        md5 = self.stored == "md5" or self.nonce_length == 32
        return (hashlib.md5 if md5 else hashlib.sha256)(self.password.encode()).hexdigest()

    def _expected(self, nonce, cnonce):
        if self.nonce_length == 32:
            return hashlib.md5(f"{self._secret()}:{nonce}:{cnonce}".encode()).hexdigest()
        key = hashlib.pbkdf2_hmac("sha256", self._secret().encode(), f"{nonce}:{cnonce}".encode(), 10000).hex()
        return hashlib.sha256(f"{key}:{nonce}:{cnonce}".encode()).hexdigest()

    def run(self):
        try:
            self._serve()
        except Exception as error:
            self.error = error
        finally:
            self.udp.close()

    def stop(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(b"quit", ("127.0.0.1", self.port))

    def _serve(self):
        invitation = nonce = None
        while True:
            data, sender = self.udp.recvfrom(512)
            text = data.decode()
            if text == "quit":
                return
            self.messages.append(text)
            if nonce is None:
                _command, tcp_port, size, digest = text.split()
                invitation = int(tcp_port), int(size), digest
                if not self.password:
                    if not self.silent_ok:
                        self.udp.sendto(b"OK", sender)
                    break
                nonce = secrets.token_hex(self.nonce_length // 2)
                self.udp.sendto(f"AUTH {nonce}".encode(), sender)
                continue
            _command, cnonce, response = text.split()
            if cnonce == "0":
                self.resets += 1
                return
            if response == self._expected(nonce, cnonce):
                self.udp.sendto(b"OK", sender)
                break
            self.udp.sendto(b"Authentication Failed", sender)
            nonce = None
        tcp_port, size, digest = invitation
        with socket.create_connection(("127.0.0.1", tcp_port), timeout=20) as link:
            while len(self.received) < size:
                chunk = link.recv(4096)
                if not chunk:
                    return
                self.received += chunk
                link.sendall(str(len(chunk)).encode())
            link.sendall(self.end_reply if hashlib.md5(self.received).hexdigest() == digest else b"Error: MD5 Check Failed")


class TransferChecks(Fixture):
    def setUp(self):
        super().setUp()
        self.firmware = self.root / "firmware.bin"
        self.data = secrets.token_bytes(5 * 1024 + 321)
        self.firmware.write_bytes(self.data)

    def send(self, board, **options):
        options.setdefault("invite_timeout", 5.0)
        options.setdefault("tries", 2)
        try:
            return ota_network.send("127.0.0.1", self.firmware, port=board.port, **options)
        finally:
            board.join(10)
            self.assertIsNone(board.error)

    def test_upload_without_a_password(self):
        seen = []
        board = FakeBoard()
        self.assertIn("restarting", self.send(board, progress=lambda sent, total: seen.append((sent, total))))
        self.assertEqual(board.received, self.data)
        self.assertEqual(seen[-1], (len(self.data), len(self.data)))
        self.assertEqual(len(seen), 6, "1024-byte chunks, as espota.py sends")

    def test_a_lost_ok_still_uploads_when_the_board_connects(self):
        board = FakeBoard(silent_ok=True)
        self.send(board)
        self.assertEqual(board.received, self.data)

    def test_each_password_scheme(self):
        for stored, nonce_length, messages in (("sha256", 64, 2), ("md5", 64, 4), ("md5", 32, 2)):
            with self.subTest(stored=stored, nonce_length=nonce_length):
                asked = []
                board = FakeBoard(password="ota-secret", stored=stored, nonce_length=nonce_length)
                self.send(board, password=lambda retry: asked.append(retry) or "ota-secret")
                self.assertEqual(board.received, self.data)
                self.assertEqual(asked, [False])
                self.assertEqual(len(board.messages), messages, "SHA-256 first, then MD5 after a new invitation")

    def test_a_wrong_password_asks_again(self):
        answers = iter(["wrong", "ota-secret"])
        asked = []
        board = FakeBoard(password="ota-secret")
        self.send(board, password=lambda retry: asked.append(retry) or next(answers))
        self.assertEqual((asked, board.received), ([False, True], self.data))

    def test_no_password_cancels_and_frees_the_board(self):
        board = FakeBoard(password="ota-secret")
        with self.assertRaises(ota_network.OtaCancelled):
            self.send(board, password=lambda retry: None)
        self.assertEqual(board.resets, 1, "200 0 0 returns the board to idle")

    def test_stop_during_the_transfer_keeps_the_old_firmware(self):
        progress = []
        board = FakeBoard()
        with self.assertRaises(ota_network.OtaCancelled):
            self.send(board, progress=lambda sent, total: progress.append(sent), stopped=lambda: len(progress) >= 2)
        self.assertLess(len(board.received), len(self.data))

    def test_board_errors_and_silence(self):
        board = FakeBoard(end=b"Error: Flash Write Failed")
        with self.assertRaisesRegex(ota_network.OtaError, "rejected the firmware: Error: Flash Write Failed"):
            self.send(board)
        self.assertIn("before confirming", self.send(FakeBoard(end=b"")))
        closed = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        closed.close()
        with self.assertRaisesRegex(ota_network.OtaError, "No answer from 127.0.0.1"):
            ota_network.send("127.0.0.1", self.firmware, port=port, tries=2, invite_timeout=0.3)


class FakeApi:
    """The backend attributes the Wi-Fi worker uses; dialogs answer at once."""

    def __init__(self, project, build, board, *, confirm=True, typed=None):
        self.sketch_dir_path = project
        self.current_board = "ESP32 Dev Module"
        self.current_port = self._active_port_label = "127.0.0.1"
        self._network_ports = {"127.0.0.1": {"device": "127.0.0.1", "hostname": "garage-door.local",
                                             "ota_port": board.port, "auth": bool(board.password), "network": True}}
        self._stop_requested = False
        self.is_busy, self.active_operation, self._current_op_phase = True, "flash", "flashing"
        self.events, self.scans, self.build = [], 0, build
        self.answers = {"compat_confirm:requested": confirm, "ota_password:requested": typed}

    def emit(self, event, payload):
        self.events.append((event, payload))
        if callable(payload.get("callback") if isinstance(payload, dict) else None):
            payload["callback"](self.answers[event])

    def _compile_worker(self, is_upload=False):
        raise AssertionError("A current build is sent as it is")

    def _needs_recompile(self, board_name=None):
        return False, ""

    def _board_build_dir(self, board_name=None):
        return self.build

    def _print_info_box(self, title, fields):
        self.events.append(("info_box", {"title": title, "fields": fields}))

    def _append_upload_progress(self, *args, **kwargs):
        from main.web_bridge import MCUWebBackendAPI  # The real row, as USB uploads draw it.
        MCUWebBackendAPI._append_upload_progress(self, *args, **kwargs)

    def request_port_scan(self):
        self.scans += 1

    def asked(self, event):
        return [payload for name, payload in self.events if name == event]

    def finished(self):
        idle = [payload for name, payload in self.events if name == "operation:phase" and payload.get("phase") == "idle"]
        return idle[-1]["success"] if idle else None


class WorkerChecks(Fixture):
    def setUp(self):
        super().setUp()
        self.project = self.sketch()
        self.build = self.root / "build"
        self.build.mkdir()
        self.data = secrets.token_bytes(3000)
        (self.build / "firmware.bin").write_bytes(self.data)

    def upload(self, board, **answers):
        api = FakeApi(self.project, self.build, board, **answers)
        ota_upload.run(api, can_skip=True)
        if not board.messages:
            board.stop()
        board.join(10)
        self.assertIsNone(board.error)
        return api

    def edit(self, old, new):
        source = self.project / "GarageDoor.ino"
        source.write_text(source.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")

    def test_first_upload_uses_the_sketch_password_and_remembers_the_board(self):
        board = FakeBoard(password="ota-secret")
        api = self.upload(board)
        self.assertTrue(api.finished())
        self.assertEqual(board.received, self.data)
        self.assertEqual(api.asked("compat_confirm:requested") + api.asked("ota_password:requested"), [])
        self.assertEqual(self.vault, {"ota:garage-door.local": {"password": "ota-secret"}})
        self.assertEqual(self.config.data["shared"]["port_board_map"], {"127.0.0.1": "ESP32 Dev Module"})
        self.assertNotIn("ota-secret", json.dumps(self.config.data))
        self.assertEqual((api.is_busy, api.active_operation, api.scans), (False, None, 1))

    def test_progress_is_the_flashing_bar_in_one_row(self):
        api = self.upload(FakeBoard(password="ota-secret"))
        rows = [payload for name, payload in api.events if name == "console:log" and "Flashing" in payload["text"]]
        self.assertEqual({row["progress_key"] for row in rows}, {"0:upload-flash-1"})
        self.assertEqual(rows[-1]["text"].split("Flashing ", 1)[1], f"Firmware [ {'▰' * 30} ] | 100.0% | 2KB/2KB")
        self.assertFalse(any("Wi-Fi upload:" in str(payload.get("text")) for name, payload in api.events
                             if name == "console:log"))

    def test_a_changed_network_asks_first_and_cancel_sends_nothing(self):
        self.upload(FakeBoard(password="ota-secret"))
        self.edit('"HomeNet"', '"Cafe"')
        board = FakeBoard(password="ota-secret")
        api = self.upload(board, confirm=False)
        [question] = api.asked("compat_confirm:requested")
        self.assertIn("changed from HomeNet to Cafe", question["message"])
        self.assertFalse(api.finished())
        self.assertEqual(board.messages, [], "Nothing reaches the board before the user agrees")
        api = self.upload(FakeBoard(password="ota-secret"), confirm=True)
        self.assertTrue(api.finished())
        self.assertEqual(ota.last_upload({"device": "127.0.0.1"}, None)["wifi"], {"Cafe": ota._digest("hunter22")})

    def test_a_new_ota_password_is_kept_for_the_next_upload(self):
        self.upload(FakeBoard(password="ota-secret"))
        self.edit('"ota-secret"', '"new-secret"')
        api = self.upload(FakeBoard(password="ota-secret"))  # The board still runs the old sketch.
        self.assertTrue(api.finished())
        self.assertEqual(self.vault["ota:garage-door.local"], {"password": "new-secret"})
        self.assertIn("OTA password changed", api.asked("compat_confirm:requested")[0]["message"])

    def test_a_board_password_nobody_saved_is_asked_for(self):
        self.edit('ArduinoOTA.setPassword("ota-secret");', 'ArduinoOTA.setPassword(OTA_PASS);')
        api = self.upload(FakeBoard(password="typed-secret"), typed="typed-secret")
        self.assertTrue(api.finished())
        self.assertEqual(len(api.asked("ota_password:requested")), 1)
        self.assertEqual(self.vault, {"ota:garage-door.local": {"password": "typed-secret"}})

    def test_a_board_without_a_password_never_opens_the_credential_store(self):
        self.edit('ArduinoOTA.setPassword("ota-secret");', "")
        with patch("main.core.credential_store.CredentialStore") as store:
            api = self.upload(FakeBoard())
        self.assertTrue(api.finished())
        store.assert_not_called()

    def test_failures_end_the_operation(self):
        api = self.upload(FakeBoard(end=b"Error: Flash Write Failed"))
        self.assertFalse(api.finished())
        self.assertTrue(any("Flash Write Failed" in str(payload.get("text")) for name, payload in api.events
                            if name == "console:log"))
        self.assertEqual((api.is_busy, api.active_operation), (False, None))
        self.assertTrue(ota_upload.wifi_upload_problem({"platform": "atmelavr", "framework": "arduino"}))
        self.assertTrue(ota_upload.wifi_upload_problem({"platform": "espressif32", "framework": "espidf"}))
        self.assertEqual(ota_upload.wifi_upload_problem({"platform": "espressif32", "framework": "arduino"}), "")


class BackendChecks(Fixture):
    def test_wifi_boards_join_the_port_list_without_a_serial_stream(self):
        from main import web_bridge
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api._network_ports = {"192.168.1.50": ota.port_entry(DiscoveryChecks.BOARD, 1.0)}
        with patch.object(web_bridge.serial.tools.list_ports, "comports", return_value=[]):
            self.assertEqual([port["device"] for port in api._scan_ports()], ["192.168.1.50"])
        self.assertTrue(api._is_port_present("192.168.1.50"))
        self.assertFalse(api._is_port_present("192.168.1.51"))
        api.current_port = "192.168.1.50"
        self.assertIsNone(api._start_serial_monitor(), "No serial lock or reader is touched for an IP address")


if __name__ == "__main__":
    unittest.main(verbosity=2)
