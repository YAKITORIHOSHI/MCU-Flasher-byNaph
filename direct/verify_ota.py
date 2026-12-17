"""Wi-Fi (OTA) uploads without hardware: sketch recognition, upload warnings, mDNS answers, and a
simulated ArduinoOTA board on localhost written from Espressif's tools/espota.py and ArduinoOTA.cpp.
The Serial Monitor on a Wi-Fi port talks to a simulated command server (the OTA sample sketch's
WiFiServer server(5000)) on 127.0.0.1.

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
import time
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

    def test_a_known_board_is_asked_at_its_own_address(self):
        board = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        board.bind(("127.0.0.1", 0))
        board.settimeout(5)
        self.addCleanup(board.close)

        def answer():
            try:
                question, sender = board.recvfrom(9000)
            except OSError:
                return
            if question == ota_network.query_packet():
                board.sendto(mdns_answer(), sender)  # Legacy unicast: straight back to the asking port.
        threading.Thread(target=answer, daemon=True).start()
        with patch.object(ota_network, "MDNS_PORT", board.getsockname()[1]), \
                patch.object(ota_network, "_interfaces", return_value=["127.0.0.1"]):
            self.assertEqual(ota_network.query(2.0, hosts=["127.0.0.1"]), [self.BOARD])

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


class RestartingBoard(FakeBoard):
    """Takes data/'s LittleFS image, restarts, then takes the firmware: two uploads at one address."""

    def run(self):
        self.uploads = []
        try:
            for _ in range(2):
                self.received = b""
                self._serve()
                self.uploads.append(self.received)
        except Exception as error:
            self.error = error
        finally:
            self.udp.close()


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

    monitor_follows_port, serial_running = True, False  # The main window's monitor follows its port.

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
        self.monitor_back = threading.Event()
        self.filesystem = secrets.token_bytes(2500)

    def _resolve_board_info(self, board_name=None):
        return {"platform": "espressif32"}

    def _web_bundle_dir(self, platform=None):
        from main.web_bridge import MCUWebBackendAPI
        return MCUWebBackendAPI._web_bundle_dir(self, platform)

    def _littlefs_ota_image(self, platform, board_name):
        image = self.build / "web_bundle_littlefs.bin"
        image.write_bytes(self.filesystem)
        return {"image": str(image), "size": len(self.filesystem), "files": 1, "offset": 0x290000}

    def _littlefs_log(self, text, tag="littlefs", **details):
        from main.web_bridge import MCUWebBackendAPI
        MCUWebBackendAPI._littlefs_log(self, text, tag, **details)

    def _web_bundle_written(self, *args, **kwargs):
        from main.web_bridge import MCUWebBackendAPI
        MCUWebBackendAPI._web_bundle_written(self, *args, **kwargs)

    @staticmethod
    def _data_summary(source):
        from main.web_bridge import MCUWebBackendAPI
        return MCUWebBackendAPI._data_summary(source)

    def _stop_serial_monitor(self):
        self.events.append(("monitor", "closed"))

    def _settle_wifi_monitor(self):
        self.events.append(("monitor", "settled"))

    def _start_serial_monitor(self):
        self.events.append(("monitor", "reopened"))
        self.monitor_back.set()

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

    def _print_info_box(self, title, fields, **_style):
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

    def test_the_monitor_lets_go_of_the_board_until_it_restarts(self):
        with patch.object(FakeApi, "monitor_follows_port", False):  # Lite: the monitor opens on Connect.
            failed = self.upload(FakeBoard(end=b"Error: Flash Write Failed"))
        self.assertFalse(failed.monitor_back.wait(0.2), "A failed upload opens no monitor nobody asked for")
        self.assertEqual([payload for name, payload in failed.events if name == "monitor"], ["closed", "settled"])
        with patch.object(ota_upload, "MONITOR_RESTART_SECONDS", 0.05), patch.object(FakeApi, "monitor_follows_port", False):
            api = self.upload(FakeBoard(password="ota-secret"))
            self.assertTrue(api.monitor_back.wait(2), "The new sketch's output is shown, as after USB uploads")
        steps = [payload if name == "monitor" else payload["text"].strip() for name, payload in api.events
                 if name == "monitor" or (name == "console:log" and "invitation" in payload["text"])]
        self.assertEqual(steps, ["closed", "settled", "Sending invitation to 127.0.0.1:" + str(api._network_ports["127.0.0.1"]
                                                                                    ["ota_port"]) + "…", "reopened"])
        self.assertEqual(api.events[-1], ("monitor", "reopened"), "Reopened after the upload ended")

    def test_progress_is_the_flashing_bar_in_one_row(self):
        api = self.upload(FakeBoard(password="ota-secret"))
        rows = [payload for name, payload in api.events if name == "console:log" and "Flashing" in payload["text"]]
        self.assertEqual({row["progress_key"] for row in rows}, {"0:upload-flash-1"})
        self.assertEqual(rows[-1]["text"].split("Flashing ", 1)[1], f"Firmware [ {'▰' * 30} ] | 100.0% | 2KB/2KB")
        self.assertFalse(any("Wi-Fi upload:" in str(payload.get("text")) for name, payload in api.events
                             if name == "console:log"))

    def test_data_goes_to_littlefs_before_the_firmware(self):
        (self.project / "data").mkdir()
        (self.project / "data" / "config.json").write_text("{}", encoding="utf-8")
        board = RestartingBoard(password="ota-secret")
        with patch.object(ota_upload, "MONITOR_RESTART_SECONDS", 0.05):
            api = self.upload(board)
        self.assertTrue(api.finished())
        invitations = [message.split()[0] for message in board.messages if len(message.split()) == 4]
        self.assertEqual(invitations, ["100", "0"], "data/ first (U_SPIFFS / U_FS), then the firmware")
        self.assertEqual(board.uploads, [api.filesystem, self.data])
        self.assertEqual(api.asked("ota_password:requested"), [], "The password that worked is used again")
        texts = [payload["text"] for name, payload in api.events if name == "console:log"]
        self.assertIn("  data/ (1 file) written to LittleFS at 0x290000.", texts)
        rows = {payload["progress_key"] for name, payload in api.events
                if name == "console:log" and "Flashing" in payload["text"]}
        self.assertEqual(rows, {"0:littlefs-flash", "0:upload-flash-1"}, "LittleFS keeps its own progress row")

    def test_a_changed_network_asks_first_and_cancel_sends_nothing(self):
        self.upload(FakeBoard(password="ota-secret"))
        self.edit('"HomeNet"', '"Cafe"')
        board = FakeBoard(password="ota-secret")
        api = self.upload(board, confirm=False)
        [question] = api.asked("compat_confirm:requested")
        self.assertIn("changed from HomeNet to Cafe", question["message"])
        self.assertFalse(api.finished())
        self.assertEqual(board.messages, [], "Nothing reaches the board before the user agrees")
        self.assertNotIn(("monitor", "closed"), api.events, "A cancelled upload leaves the monitor alone")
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
    def test_wifi_boards_join_the_port_list(self):
        from main import web_bridge
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api._network_ports = {"192.168.1.50": ota.port_entry(DiscoveryChecks.BOARD, 1.0)}
        with patch.object(web_bridge.serial.tools.list_ports, "comports", return_value=[]):
            self.assertEqual([port["device"] for port in api._scan_ports()], ["192.168.1.50"])
        self.assertTrue(api._is_port_present("192.168.1.50"))
        self.assertFalse(api._is_port_present("192.168.1.51"))

    def test_a_wifi_board_leaves_the_list_when_two_looks_miss_it_unless_in_use(self):
        from main import web_bridge
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api._network_ports, api.current_port, api.is_busy = {}, "", False
        api.serial_running, api._serial_conn, api._operation_serial_guard = False, None, None
        address = DiscoveryChecks.BOARD["device"]
        api._merge_network_ports([DiscoveryChecks.BOARD], thorough=False)
        with patch.object(web_bridge.sys, "platform", "linux"):
            for _ in range(3):  # Linux heard nothing without avahi: no evidence the board left.
                api._merge_network_ports([], thorough=False)
        api._merge_network_ports([], thorough=True)
        self.assertIn(address, api._network_ports)  # One missed answer is not enough.
        api.current_port, api.is_busy = address, True
        api._merge_network_ports([], thorough=True)
        self.assertIn(address, api._network_ports)  # An upload to it is running.
        api.is_busy = False
        api._merge_network_ports([], thorough=True)
        self.assertNotIn(address, api._network_ports)
        self.assertNotIn("missed", ota.ordered_network_ports(
            {address: {**ota.port_entry(DiscoveryChecks.BOARD, 1.0), "missed": 1}})[0])


def wait_for(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


class CommandBoard:
    """The OTA sample sketch's command server on 127.0.0.1: one client at a time, ping answers pong."""

    def __init__(self, port=0):
        self.server = socket.create_server(("127.0.0.1", port))
        self.port = self.server.getsockname()[1]
        self.sessions, self.received, self.client = [], [], None
        self.closed = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return  # stop()
            self.closed.clear()
            self.client = client
            self.sessions.append(client)
            pending = b""
            with client:
                while chunk := self._recv(client):
                    self.received.append(chunk)
                    pending += chunk
                    while b"\n" in pending:
                        line, pending = pending.split(b"\n", 1)
                        if line.strip():  # client.println(handleCommand(cmd))
                            client.sendall(b"pong\r\n" if line.strip() == b"ping" else b"unknown command\r\n")
            self.closed.set()

    @staticmethod
    def _recv(client):
        try:
            return client.recv(1024)
        except OSError:
            return b""

    def stop(self):
        self.server.close()


class MonitorChecks(Fixture):
    """The Serial Monitor on a Wi-Fi port: the real backend reader and Send over TCP to a fake board."""

    def setUp(self):
        super().setUp()
        from main import web_bridge
        from main.core.serial_send import SerialSendQueue
        from src.modules.recovery import RecoveryBudget
        api = web_bridge.MCUWebBackendAPI.__new__(web_bridge.MCUWebBackendAPI)
        api._serial_lock, api._serial_generation = threading.Lock(), 0
        api._serial_conn = api._serial_thread = api._serial_log_finalize = api._serial_log_flush = None
        api._serial_notice_condition, api._serial_notice_pending = threading.Condition(), None
        api._serial_notice_active = api._serial_notice_stopped = False
        api._serial_notice_thread = None
        api._serial_recovery_budget, api._stop_port_monitor = RecoveryBudget(), threading.Event()
        api.current_port, api.current_baud, api.current_board = "127.0.0.1", 115200, "ESP32 Dev Module"
        api.serial_running, api.serial_collapse_noise = False, True
        api.is_busy, api.active_operation = False, None
        api._sync_project_hardware_state = lambda *args, **kwargs: None
        api._serial_send_queue = SerialSendQueue(api)
        self.events = []
        api.emit = lambda name, payload=None: self.events.append((name, payload))
        self.api = api
        for target, value in (("main.web_bridge.port_owner_window", lambda port: None),
                              ("main.core.monitor_connection.WIFI_RETRY_SECONDS", 0.1)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.close_monitor)

    def close_monitor(self):
        self.api._stop_port_monitor.set()  # Retries still pending do nothing.
        self.api._serial_send_queue.stop()
        self.api._stop_serial_monitor()

    def use_port(self, port):
        patcher = patch("main.core.monitor_connection.COMMAND_PORT", port)
        patcher.start()
        self.addCleanup(patcher.stop)

    def board(self, port=0):
        board = CommandBoard(port)
        self.addCleanup(board.stop)
        self.use_port(board.port)
        return board

    def stream(self):
        return "".join(payload["text"] for name, payload in self.events if name == "serial:log" and payload.get("stream"))

    def notes(self, tag):
        return [payload["text"] for name, payload in self.events
                if name == "serial:log" and not payload.get("stream") and payload.get("tag") == tag]

    def states(self):
        return [payload.get("state") for name, payload in self.events if name == "serial:status"]

    def online(self):
        return [bool(payload.get("online")) for name, payload in self.events if name == "serial:status"]

    def test_board_lines_replies_and_commands_share_the_monitor(self):
        board = self.board()
        self.api._start_serial_monitor()
        self.assertEqual(self.states(), ["connecting", "connected"])
        self.assertTrue(wait_for(lambda: board.sessions))
        self.assertEqual(self.notes("info"), [f"--- Serial Monitor connected to 127.0.0.1:{board.port} over Wi-Fi ---"])
        link = self.api._serial_conn
        self.assertTrue(link._sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE), "A silent restart is noticed")
        board.client.sendall(b"boot ok\r\n")  # Sent by the board on its own.
        self.assertTrue(wait_for(lambda: "boot ok\n" in self.stream()))
        self.assertTrue(self.api.serial_send("ping", "nl"))
        self.assertTrue(wait_for(lambda: "pong\n" in self.stream()))
        self.assertTrue(self.api.serial_send("status", "both"))  # The monitor's line-ending choice.
        self.assertTrue(wait_for(lambda: "unknown command\n" in self.stream()))
        self.assertEqual(b"".join(board.received), b"ping\nstatus\r\n")
        self.assertEqual(self.notes("dim"), ["ping", "status"], "Sent commands are shown, as over USB")
        with patch("main.web_bridge.load_gui_config", return_value={}), patch("main.web_bridge.save_gui_config"):
            self.api.set_baud_rate(9600)
        self.assertIs(self.api._serial_conn, link, "A baud change leaves the Wi-Fi link alone")
        self.api._stop_serial_monitor()
        self.assertTrue(board.closed.wait(2), "Closing the monitor closes the socket")
        self.assertFalse(link.is_open)
        self.assertEqual(self.states()[-1], "disconnected")

    def test_a_refused_board_is_retried_until_its_command_server_answers(self):
        spare = socket.create_server(("127.0.0.1", 0))
        port = spare.getsockname()[1]
        spare.close()
        self.use_port(port)
        self.api._start_serial_monitor()
        self.assertEqual(self.states(), ["connecting", "reconnecting"], "Still trying, not given up")
        # The owner's sketch had ArduinoOTA but no port 5000: Upload reached it at once while the monitor read
        # "Reconnecting" forever. A refusal means the board is up, so its status and note say so.
        self.assertEqual(self.online(), [False, True])
        [note] = self.notes("warning")
        self.assertTrue(note.startswith(f"--- 127.0.0.1 is online, but its sketch serves no Serial Monitor on port {port} "),
                        note)
        self.assertIn(f"WiFiServer server({port})", note)
        self.assertTrue(wait_for(lambda: self.states().count("reconnecting") >= 4))
        self.assertEqual(len(self.notes("warning")), 1, "Reported once, not at every attempt")
        self.api._start_serial_monitor()  # Choosing the port again, Connect, or the restart after a Wi-Fi upload.
        self.assertEqual(self.notes("warning"), [note, note], "A fresh start says why the board shows nothing again")
        self.api.is_busy, self.api.active_operation = True, "clean"
        time.sleep(0.35)  # Retries that come due during another operation wait for it.
        self.api.is_busy, self.api.active_operation = False, None
        board = CommandBoard(port)
        self.addCleanup(board.stop)
        self.assertTrue(wait_for(lambda: board.sessions and self.states()[-1] == "connected"), self.states()[-6:])
        self.assertEqual(self.notes("info"), [f"--- Serial Monitor connected to 127.0.0.1:{port} over Wi-Fi ---"])
        self.assertFalse(self.online()[-1])

    def test_a_board_that_announces_itself_but_whose_monitor_port_times_out_is_reachable(self):
        # A Wi-Fi board whose monitor port does not answer read "Reconnecting" like a board that was gone,
        # though Upload reached it: while mDNS still announces it, the mark blinks yellow and the note says why.
        self.use_port(5000)
        self.api._network_ports = {"127.0.0.1": {"device": "127.0.0.1", "seen": time.monotonic(), "missed": 0}}
        with patch.object(self.api, "_open_wifi_monitor", side_effect=TimeoutError("timed out")):
            self.api._start_serial_monitor()
            self.assertEqual(self.states(), ["connecting", "reconnecting"])
            self.assertEqual(self.online(), [False, True])
            status = [payload for name, payload in self.events if name == "serial:status"][-1]
            self.assertEqual(status.get("issue"), "no_answer")
            [note] = self.notes("warning")
            self.assertIn("is on the network and Wi-Fi uploads reach it, but port 5000 does not answer", note)
            self.api._stop_serial_monitor()
        # A board missed by discovery, or seen long ago, is not called reachable.
        self.assertFalse(self.api._wifi_board_announced("127.0.0.2"))
        self.api._network_ports["127.0.0.1"]["missed"] = 1
        self.assertFalse(self.api._wifi_board_announced("127.0.0.1"))
        self.api._network_ports["127.0.0.1"].update(missed=0, seen=time.monotonic() - 120)
        self.assertFalse(self.api._wifi_board_announced("127.0.0.1"))

    def test_a_link_still_connecting_when_an_operation_starts_is_retried_after_it(self):
        # That attempt reported "disconnected" and ended the retries: the board never came back in
        # Serial Monitor until another upload restarted it (and this suite failed now and then).
        from main.core import monitor_connection
        board = self.board()
        entered, release = threading.Event(), threading.Event()

        class SlowLink(monitor_connection.WifiMonitorLink):
            def __init__(self, *args, **kwargs):
                entered.set()
                release.wait(5)
                super().__init__(*args, **kwargs)

        with patch("main.core.monitor_connection.WifiMonitorLink", SlowLink):
            starter = threading.Thread(target=self.api._start_serial_monitor)
            starter.start()
            self.assertTrue(entered.wait(2))
            self.api.is_busy, self.api.active_operation = True, "clean"
            release.set()
            starter.join(5)
            self.assertEqual(self.states(), ["connecting", "reconnecting"], "Still trying, not given up")
            time.sleep(0.35)
            self.assertNotIn("connected", self.states(), "Its retries wait for the operation")
            self.api.is_busy, self.api.active_operation = False, None
            self.assertTrue(wait_for(lambda: self.states()[-1] == "connected"), self.states()[-4:])
        self.assertEqual(self.notes("warning"), [], "Waiting for an operation is no failure to report")
        self.assertTrue(wait_for(lambda: len(board.sessions) == 2), "The link opened during the operation was let go")

    def test_a_board_that_hangs_up_is_reported_and_reconnected(self):
        board = self.board()
        self.api._start_serial_monitor()
        self.assertTrue(wait_for(lambda: board.sessions))
        board.sessions[0].shutdown(socket.SHUT_RDWR)
        self.assertTrue(wait_for(lambda: any("the board closed the connection" in note for note in self.notes("warning"))))
        self.assertTrue(wait_for(lambda: len(board.sessions) == 2 and self.states()[-1] == "connected"))
        self.assertNotIn("disconnected", self.states(), "A board that hung up is retried, not given up")
        self.assertEqual(len(self.notes("info")), 2, "The new connection is announced again")
        self.assertTrue(self.api.serial_send("ping", "nl"))
        self.assertTrue(wait_for(lambda: "pong\n" in self.stream()))

    def test_a_slow_board_never_holds_the_monitor_lock(self):
        from main.core import monitor_connection
        board = self.board()
        entered, release = threading.Event(), threading.Event()

        class SlowLink(monitor_connection.WifiMonitorLink):
            def __init__(self, *args, **kwargs):
                entered.set()
                release.wait(5)
                super().__init__(*args, **kwargs)

        with patch("main.core.monitor_connection.WifiMonitorLink", SlowLink):
            starter = threading.Thread(target=self.api._start_serial_monitor)
            starter.start()
            self.assertTrue(entered.wait(2))
            started = time.monotonic()
            self.assertFalse(self.api.serial_send("ping"), "Send answers at once while the board is away")
            self.api._stop_serial_monitor()  # Closing the window, another port or an upload.
            self.assertLess(time.monotonic() - started, 0.5)
            release.set()
            starter.join(5)
        self.assertTrue(wait_for(lambda: board.sessions) and board.closed.wait(2), "The late link is closed")
        self.assertIsNone(self.api._serial_conn)
        self.assertNotIn("connected", self.states())

    def test_an_upload_waits_for_a_monitor_link_still_connecting(self):
        from main.core import monitor_connection
        self.board()
        entered, release, closed = threading.Event(), threading.Event(), threading.Event()

        class SlowLink(monitor_connection.WifiMonitorLink):
            def __init__(self, *args, **kwargs):
                entered.set()
                release.wait(5)
                super().__init__(*args, **kwargs)

            def close(self):
                closed.set()
                super().close()

        with patch("main.core.monitor_connection.WifiMonitorLink", SlowLink):
            starter = threading.Thread(target=self.api._start_serial_monitor)
            starter.start()
            self.assertTrue(entered.wait(2))
            self.api._stop_serial_monitor()  # The upload's stop cannot reach the link still connecting.
            threading.Timer(0.3, release.set).start()
            started = time.monotonic()
            self.assertTrue(self.api._settle_wifi_monitor(timeout=5))
            # It returned only once that link had connected and closed, so the upload finds the board free.
            self.assertTrue(closed.is_set())
            self.assertGreaterEqual(time.monotonic() - started, 0.25)
            starter.join(5)
        self.assertIsNone(self.api._serial_conn)
        self.assertTrue(self.api._settle_wifi_monitor(timeout=0), "Nothing left connecting answers at once")


if __name__ == "__main__":
    unittest.main(verbosity=2)
