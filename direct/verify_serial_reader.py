#!/usr/bin/env python3
"""Verify byte decoding and the real serial reader without hardware or stores.

Only serial monitor methods are extracted from the backend AST. Fake ports and
an event collector replace devices, Qt, recovery and notification persistence.
"""
from __future__ import annotations

import ast
from collections import deque
from pathlib import Path
import sys
import re
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from main.core.ota import is_network_port
from main.core.serial_stream import SerialTextDecoder, startup_noise


def reader_fixture():
    source = ROOT / "main/web_bridge.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"), filename=str(source))
    original = next(node for node in tree.body
                    if isinstance(node, ast.ClassDef) and node.name == "MCUWebBackendAPI")
    methods = [node for node in original.body if isinstance(node, ast.FunctionDef)
               and node.name in ("_start_serial_monitor", "_stop_serial_monitor",
                                 "flush_serial_output", "clear_serial_output",
                                 "_queue_serial_notification", "_stop_serial_notifications",
                                 "set_baud_rate", "_release_port_lines", "_reset_on_live_monitor",
                                 "_run_reset_waveform", "_serial_reset_family",
                                 "_note_board_addresses", "_open_wifi_monitor", "is_micropython",
                                 "_startup_noise")]
    fixture = ast.ClassDef(name="ReaderBackend", bases=[], keywords=[], body=methods,
                          decorator_list=[])
    module = ast.fix_missing_locations(ast.Module(body=[fixture], type_ignores=[]))
    namespace = {
        "serial": SimpleNamespace(
            Serial=Mock(), SerialException=OSError,
            EIGHTBITS=8, PARITY_NONE="N", STOPBITS_ONE=1,
        ),
        "threading": threading, "time": time, "sys": sys, "re": re,
        "ARDUINO": "arduino", "MICROPYTHON": "micropython",
        "MAX_BAUD_RATE": 921600,
        "load_gui_config": Mock(return_value={}),
        "save_gui_config": Mock(),
        "port_occupied_owner": Mock(return_value=None),
        "port_owner_window": Mock(return_value=None),
        "is_network_port": is_network_port,
    }
    exec(compile(module, str(source), "exec"), namespace)
    return namespace["ReaderBackend"], namespace["serial"]


READER_BACKEND, SERIAL = reader_fixture()
ACTIVE_BACKENDS = []


class FakePort:
    def __init__(self, chunks=(), *, close_when_empty=True):
        self.chunks = deque(chunks)
        self.close_when_empty = close_when_empty
        self.is_open = False
        self.wake = threading.Event()
        self.idle_entered = threading.Event()
        self.read_sizes = []
        self.line_changes = []
        self.input_resets = 0

    def __setattr__(self, name, value):
        if name in ("dtr", "rts") and "line_changes" in self.__dict__:
            self.line_changes.append((name, value))
        object.__setattr__(self, name, value)

    @property
    def in_waiting(self):
        return len(self.chunks[0]) if self.chunks and isinstance(self.chunks[0], bytes) else 0

    def open(self):
        self.is_open = True

    def close(self):
        self.is_open = False
        self.wake.set()

    def reset_input_buffer(self):
        self.input_resets += 1

    def read(self, size):
        self.read_sizes.append(size)
        if self.chunks:
            item = self.chunks.popleft()
            if isinstance(item, Exception):
                raise item
            data, tail = item[:size], item[size:]
            if tail:
                self.chunks.appendleft(tail)
            return data
        self.idle_entered.set()
        if self.close_when_empty:
            self.is_open = False
        else:
            self.wake.wait(self.timeout)
        return b""


def backend_fixture(port):
    api = READER_BACKEND()
    api._serial_lock = threading.Lock()
    api._serial_generation = 0
    api._serial_notice_condition = threading.Condition()
    api._serial_notice_pending = None
    api._serial_notice_active = False
    api._serial_notice_thread = None
    api._serial_notice_stopped = False
    api._serial_conn = api._serial_thread = None
    api.current_port, api.current_baud = "SIMULATED", 115200
    api.current_board = "arduino_uno"
    api._resolve_board_info = Mock(return_value={"platform": "atmelavr"})
    api.serial_running = False
    api._serial_reconnect_token = 0
    api.is_busy, api.active_operation = False, None
    api._schedule_serial_recovery = Mock()
    api._sync_project_hardware_state = Mock()
    api.pulse_dtr_reset = Mock()
    events = []
    api.emit = lambda name, payload: events.append((name, payload))
    SERIAL.Serial = Mock(return_value=port)
    ACTIVE_BACKENDS.append(api)
    return api, events


def wait_notifications(api, timeout=1):
    with api._serial_notice_condition:
        return api._serial_notice_condition.wait_for(
            lambda: not api._serial_notice_active and api._serial_notice_pending is None,
            timeout=timeout,
        )


def device_text(events):
    return "".join(payload["text"] for name, payload in events
                   if name == "serial:log" and payload.get("stream"))


# What an ESP8266 prints at 74880 baud at a reset: its boot ROM, then the sketch's loader.
ESP8266_STARTUP = (b"\n ets Jan  8 2013,rst cause:2, boot mode:(3,6)\n\nload 0x4010f000, len 3424, room 16 \ntail 0\n"
                   b"chksum 0x2e\nload 0x3fff20b8, len 40, room 8 \ntail 0\nchksum 0x2b\ncsum 0x2b\nv00084c40\n~ld\n")


def received(data, sent, rate):
    """The bytes a serial adapter at ``rate`` baud reads from a line on which ``data`` passes at ``sent`` baud (8N1)."""
    bits = [bit for byte in data for bit in (0, *(byte >> n & 1 for n in range(8)), 1)]
    level = lambda seconds: bits[int(seconds * sent)] if int(seconds * sent) < len(bits) else 1
    result, now, step, end = bytearray(), 0.0, min(1 / rate, 1 / sent) / 16, len(bits) / sent
    while now < end:
        if level(now):
            now += step
            continue
        result.append(sum(level(now + (n + 1.5) / rate) << n for n in range(8)))
        now += 9.5 / rate
        while not level(now):  # A frame without its stop bit: the next one starts at the next falling edge.
            now += step
    return bytes(result)


class StartupMessageChecks(unittest.TestCase):
    RATES = 9600, 19200, 38400, 57600, 115200, 230400, 250000, 460800, 921600, 1500000, 2000000
    LINE = re.compile(r"(?m)^\[ESP8266 startup message skipped: [\d,]+ bytes? at 74880 baud\]\n")

    def decoder(self, rate):
        self.now = 0.0
        return SerialTextDecoder(collapse=True, startup=startup_noise("espressif8266", rate), clock=lambda: self.now)

    def play(self, decoder, *parts):
        """Feed bytes and let seconds pass, as the monitor's reader does."""
        text = ""
        for part in parts:
            if isinstance(part, bytes):
                for start in range(0, len(part), 64):
                    text += decoder.feed(part[start:start + 64])
                    self.now += 0.002
            else:
                for _ in range(round(part / 0.05)):
                    self.now += 0.05
                    text += decoder.idle()
        return text

    def test_only_an_esp8266_read_at_another_rate_has_one(self):
        self.assertEqual(startup_noise("espressif8266", 74880), 0.0, "At its own rate it is text")
        self.assertGreater(startup_noise("espressif8266", 460800), 6)
        for platform in ("espressif32", "atmelavr", "", None):
            self.assertEqual(startup_noise(platform, 460800), 0.0)
        # The line model gives the bytes the owner's NodeMCU gave at 460800 baud: 0xE0 and 0x00 only.
        self.assertEqual(set(received(ESP8266_STARTUP, 74880, 460800)), {0xE0, 0x00})

    def test_every_rate_shows_one_line_and_the_whole_sketch_output(self):
        for rate in self.RATES:
            noise = received(ESP8266_STARTUP, 74880, rate)
            for lines in (b"Serial Print Only\r\nHello! Count: 1\r\n", b"Hi\r\n"):
                with self.subTest(rate=rate, lines=lines):
                    decoder = self.decoder(rate)
                    self.assertEqual(self.play(decoder, b"Hello! Count: 7\r\n"), "Hello! Count: 7\n")
                    self.assertEqual(decoder.expect_startup(), "")
                    text = self.play(decoder, b"Hello! Co", 0.05, noise, 0.15, lines, 1.0)
                    self.assertTrue(text.startswith("Hello! Co\n["), "The old program's last words come first")
                    text = text.removeprefix("Hello! Co\n")
                    self.assertRegex(text, self.LINE)
                    self.assertEqual(self.LINE.sub("", text), lines.decode().replace("\r", ""))
                    self.assertEqual(decoder.invalid_bytes, 0, "No notice about the baud rate")

    def test_the_boards_own_reset_button_and_a_crash_loop(self):
        for rate in (115200, 460800):
            with self.subTest(rate=rate):
                self.maxDiff = None
                noise, decoder = received(ESP8266_STARTUP, 74880, rate), self.decoder(rate)
                log = b"".join(b"Hello! Count: %d\r\n" % n for n in range(1, 9))
                text = self.play(decoder, noise, 0.15, log, 2.0, noise, 0.15, log, 2.0, noise, 0.15, log)
                self.assertEqual(len(self.LINE.findall(text)), 3, text)
                self.assertNotIn("check the baud rate", text)
                # At 115200 baud the message's first byte reads as a letter, shown before the rest arrives.
                shown = re.sub("(?m)^l\n", "", self.LINE.sub("", text))
                self.assertEqual(shown, log.decode().replace("\r", "") * 3)

    def test_a_wrong_baud_rate_is_still_reported(self):
        line = b"Temperature: 24.1 C, humidity: 61 %, uptime: 1234 s\r\n"
        for sketch, rate in ((115200, 460800), (9600, 115200), (115200, 9600), (460800, 115200), (115200, 250000)):
            with self.subTest(sketch=sketch, rate=rate):
                # A sketch that prints once a second, from the app's own restart on and without one.
                wrong = received(line, sketch, rate)
                for restart in (True, False):
                    decoder = self.decoder(rate)
                    if restart:
                        decoder.expect_startup()
                    text = self.play(decoder, *((received(ESP8266_STARTUP, 74880, rate), 0.2) if restart else ()),
                                     *(wrong, 1.0) * 12)
                    shown = self.LINE.sub("", text)
                    self.assertTrue("check the baud rate" in shown or "\\x" in shown, text[:300])
                    self.assertLessEqual(len(self.LINE.findall(text)), 1, text[:300])

    def test_a_restart_with_no_text_after_it_says_what_to_check(self):
        decoder = self.decoder(460800)
        decoder.expect_startup()
        noise = received(ESP8266_STARTUP, 74880, 460800)
        self.assertEqual(self.play(decoder, noise, 1.0), f"[ESP8266 startup message skipped: {len(noise)} bytes at 74880 "
                         "baud. If no text follows, check the baud rate]\n")
        # A reader that was held up gets the message and a short first line in one piece: the line stays.
        decoder = self.decoder(460800)
        decoder.expect_startup()
        text = self.play(decoder, noise[:-64]) + decoder.feed(noise[-64:] + b"Hi\n")
        self.assertTrue((text + self.play(decoder, 0.2, b"Serial Print Only\n")).endswith("]\nHi\nSerial Print Only\n"))
        # Without a restart the app knows of, silence after noise stays a baud rate to check.
        self.assertIn("(check the baud rate)", self.play(self.decoder(460800), noise, 2.0))

    def test_raw_bytes_and_binary_data_stay_as_they_were(self):
        noise = received(ESP8266_STARTUP, 74880, 460800)
        raw = SerialTextDecoder(startup=startup_noise("espressif8266", 460800))
        self.assertEqual(raw.expect_startup() + raw.feed(noise, final=True), SerialTextDecoder().feed(noise, final=True))
        data = b"".join(b"frame %02d \x02payload-%02d\x03 ok\n" % (n, n) for n in range(200))
        self.assertEqual(self.decoder(460800).feed(data, final=True), SerialTextDecoder().feed(data, final=True))

    def test_the_monitor_tells_a_reset_from_a_wrong_rate(self):
        noise = received(ESP8266_STARTUP, 74880, 460800)
        for platform, shown in (("espressif8266", "[ESP8266 startup message skipped"), ("espressif32", "(check the baud rate)")):
            with self.subTest(platform=platform):
                port = FakePort(close_when_empty=False)
                api, events = backend_fixture(port)
                api._resolve_board_info = Mock(return_value={"platform": platform})
                api.current_baud, api.current_board = 460800, "NodeMCU 1.0 (ESP-12E Module)"
                api._start_serial_monitor()
                try:
                    self.assertTrue(port.idle_entered.wait(1))
                    api._serial_log_flush.hold("--- Triggering pin reset ---", "info")
                    port.chunks.extend((noise, b"Serial Print Only\r\n"))
                    port.wake.set()
                    limit = time.monotonic() + 2
                    while port.chunks and time.monotonic() < limit:
                        time.sleep(0.005)
                    time.sleep(0.05)
                    api._serial_log_flush.release(("--- Pin reset completed successfully ---", "success"))
                finally:
                    api._stop_serial_monitor()
                text = "".join(payload["text"] + ("\n" if payload.get("newline") else "")
                               for name, payload in events if name == "serial:log")
                order = [text.index(part) for part in ("Triggering", "completed", shown, "Serial Print Only\n")]
                self.assertEqual(order, sorted(order), text)
                self.assertTrue(wait_notifications(api))
                self.assertEqual(any(name == "notification" for name, _ in events), platform == "espressif32")
                api._resolve_board_info.assert_called_once()


class DecoderChecks(unittest.TestCase):
    def test_every_byte_boundary_preserves_unicode_and_crlf(self):
        data = "Serial: café 漢字 🙂\r\nsecond\tline\n".encode("utf-8")
        expected = "Serial: café 漢字 🙂\nsecond\tline\n"
        for boundary in range(len(data) + 1):
            decoder = SerialTextDecoder()
            actual = decoder.feed(data[:boundary]) + decoder.feed(data[boundary:], final=True)
            self.assertEqual(actual, expected, boundary)
            self.assertEqual(decoder.invalid_bytes, 0)

    def test_invalid_and_control_bytes_remain_visible_in_copyable_text(self):
        decoder = SerialTextDecoder()
        self.assertEqual(decoder.feed(b"sd\x00\xff\xc0\x08\x7f\rX\n", final=True),
                         "sd\\x00\\xff\\xc0\\x08\\x7f\\x0dX\n")
        self.assertEqual(decoder.invalid_bytes, 2)

    def test_partial_final_character_and_cr_are_not_lost(self):
        decoder = SerialTextDecoder()
        self.assertEqual(decoder.feed(b"prompt \xf0\x9f"), "prompt ")
        self.assertEqual(decoder.feed(b"", final=True), "\\xf0\\x9f")
        self.assertEqual(SerialTextDecoder().feed(b"end\r", final=True), "end\\x0d")

    def test_terminal_sequences_bel_and_unicode_controls(self):
        decoder = SerialTextDecoder()
        text = "\x1b]title\x07\x1b[2J\u0080\u2028\u2029"
        self.assertEqual(decoder.feed(text.encode("utf-8"), final=True),
                         "\x1b]title\x07\x1b[2J\\u0080\\u2028\\u2029")

    def test_newline_free_stream_has_constant_decoder_state(self):
        decoder = SerialTextDecoder()
        for _ in range(1024):
            self.assertEqual(decoder.feed(b"x" * 2048), "x" * 2048)
            self.assertLessEqual(len(decoder._decoder.getstate()[0]), 3)
        self.assertEqual(decoder.feed(b"", final=True), "")


class BootingPort(FakePort):
    """A board that starts its boot log the moment EN is released."""

    BOOT = (b"ets Jul 29 2019 12:21:46\r\n\r\nrst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\n"
            b"load:0x3fff0030,len:1184\r\nload:0x40078000,len:13232\r\nload:0x40080400,len:3028\r\n"
            b"entry 0x400805e4\r\n")

    def __setattr__(self, name, value):
        held = self.__dict__.get("rts", False)
        super().__setattr__(name, value)
        if name == "rts" and held and not value and "chunks" in self.__dict__:
            # Split the way a USB driver may: mid-line, right after release.
            self.chunks.append(self.BOOT[:120])
            self.chunks.append(self.BOOT[120:])
            self.wake.set()


class ReaderChecks(unittest.TestCase):
    def test_reset_notices_precede_the_boot_output_they_cause(self):
        port = BootingPort([b"Temp: 23."], close_when_empty=False)
        api, events = backend_fixture(port)
        try:
            api._start_serial_monitor()
            limit = time.monotonic() + 1
            while "Temp: 23." not in device_text(events) and time.monotonic() < limit:
                time.sleep(0.005)
            ok = api._reset_on_live_monitor("SIMULATED", "esp", before="--- Triggering pin reset ---",
                                            after="--- Pin reset completed successfully ---")
            self.assertTrue(ok)
            limit = time.monotonic() + 2
            while "entry 0x400805e4" not in device_text(events) and time.monotonic() < limit:
                time.sleep(0.005)
        finally:
            api._stop_serial_monitor()
        sequence = []
        for name, payload in events:
            if name != "serial:log" or not payload.get("text"):
                continue
            sequence.append(("device" if payload.get("stream") else "notice", payload["text"]))
        kinds = [kind for kind, _ in sequence]
        first_boot = next(index for index, (kind, text) in enumerate(sequence) if "ets Jul" in text)
        triggering = next(index for index, (_, text) in enumerate(sequence) if "Triggering" in text)
        completed = next(index for index, (_, text) in enumerate(sequence) if "completed" in text)
        self.assertLess(triggering, completed)
        self.assertLess(completed, first_boot, "The completion notice landed inside the boot log")
        self.assertNotIn("notice", kinds[first_boot:], "A notice split the board's output")
        self.assertEqual(device_text(events), "Temp: 23." + BootingPort.BOOT.decode().replace("\r\n", "\n"))
        self.assertIn("len:13232", device_text(events))
        self.assertEqual([change for change in port.line_changes if change[1]], [("rts", True)])
        self.assertFalse(port.rts)
        self.assertFalse(port.dtr)

    def test_serial_write_timeout_is_finite(self):
        port = FakePort()
        api, _events = backend_fixture(port)
        api._start_serial_monitor()
        self.assertEqual(port.write_timeout, 1.0)

    def test_open_uses_explicit_8n1_without_flow_control_and_clears_stale_input(self):
        port = FakePort(close_when_empty=False)
        api, _events = backend_fixture(port)
        try:
            api._start_serial_monitor()
            self.assertEqual(port.baudrate, 115200)
            self.assertEqual(port.bytesize, 8)
            self.assertEqual(port.parity, "N")
            self.assertEqual(port.stopbits, 1)
            self.assertFalse(port.xonxoff)
            self.assertFalse(port.rtscts)
            self.assertFalse(port.dsrdtr)
            self.assertEqual(port.input_resets, 1)
        finally:
            api._stop_serial_monitor()

    def test_status_and_banner_keep_the_baud_used_to_open_this_connection(self):
        api, events = backend_fixture(FakePort(close_when_empty=False))
        port = SERIAL.Serial.return_value
        original_open = port.open

        def open_then_change_requested_baud():
            original_open()
            # A new request can arrive while this connection is opening.  Its
            # status must still report this port's already-configured baud.
            api.current_baud = 57600

        port.open = open_then_change_requested_baud
        try:
            api._start_serial_monitor()
            status = next(payload for name, payload in events if name == "serial:status" and payload["connected"])
            banner = next(payload for name, payload in events if name == "serial:log" and "connected to" in payload["text"])
            self.assertEqual(status["baud"], 115200)
            self.assertIn("@ 115200 baud", banner["text"])
        finally:
            api._stop_serial_monitor()

    def tearDown(self):
        while ACTIVE_BACKENDS:
            api = ACTIVE_BACKENDS.pop()
            notice_thread = api._serial_notice_thread
            api._stop_serial_notifications()
            api._stop_serial_monitor()
            if notice_thread:
                notice_thread.join(1)
                self.assertFalse(notice_thread.is_alive())

    def start_and_finish(self, port, *, collapse=True):
        api, events = backend_fixture(port)
        api.serial_collapse_noise = collapse
        api._start_serial_monitor()
        thread = api._serial_thread
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertFalse(api.serial_running)
        self.assertTrue(wait_notifications(api))
        return api, events

    def test_partial_prompts_are_delivered_without_newline_or_disconnect(self):
        port = FakePort([b"prompt> "], close_when_empty=False)
        api, events = backend_fixture(port)
        try:
            api._start_serial_monitor()
            limit = time.monotonic() + 0.5
            while not device_text(events) and time.monotonic() < limit:
                time.sleep(0.005)
            self.assertEqual(device_text(events), "prompt> ")
            self.assertTrue(api.serial_running)
        finally:
            api._stop_serial_monitor()

    def test_disconnect_flushes_split_character_and_preserves_generation(self):
        api, events = self.start_and_finish(FakePort([b"Hello \xf0", b"\x9f", b"\x99\x82", b"tail\xe2"]))
        self.assertEqual(device_text(events), "Hello 🙂tail\\xe2")
        self.assertTrue(all(payload.get("generation") == 1 for name, payload in events
                            if name.startswith("serial:")))
        self.assertEqual(len([item for item in events if item[0] == "notification"]), 1)
        self.assertEqual(len([payload for name, payload in events
                              if name == "serial:log" and payload.get("stream_end")]), 1)
        api._schedule_serial_recovery.assert_not_called()

    def test_invalid_bytes_are_warned_once_without_polluting_device_log(self):
        _, events = self.start_and_finish(FakePort([b"sd\xff\x00", b"\xfe\n"]))
        self.assertEqual(device_text(events), "sd\\xff\\x00\\xfe\n")
        notices = [payload for name, payload in events if name == "notification"]
        self.assertEqual(len(notices), 1)
        self.assertIn("binary data", notices[0]["message"])

    def test_high_rate_and_expanded_bytes_have_bounded_lossless_events(self):
        data = b"\xc2" + b"\xff" * 12000 + b"tail"
        port = FakePort([data])
        _, events = self.start_and_finish(port, collapse=False)
        self.assertEqual(device_text(events), "\\xc2" + "\\xff" * 12000 + "tail")
        self.assertLessEqual(max(port.read_sizes), 2048)
        self.assertTrue(all(len(payload["text"]) <= 8192 for name, payload in events
                            if name == "serial:log" and payload.get("stream")))

    def test_noise_floods_become_one_counted_summary_and_keep_readable_text(self):
        noise = bytes([0xff, 0xfe, 0x80, 0x0a, 0x61, 0x00]) * 400
        _, events = self.start_and_finish(FakePort([b"ready\n", noise, b"\nets Jul 29 2019 12:21:46\r\n> "]))
        text = device_text(events)
        self.assertTrue(text.startswith("ready\n\\xff\\xfe\\x80\n"), text[:80])
        self.assertEqual(text.count("unreadable byte"), 1, text)
        self.assertIn("(check the baud rate)", text)
        self.assertTrue(text.endswith("ets Jul 29 2019 12:21:46\n> "), text[-80:])
        self.assertLess(text.count("\n"), 10, "A flood must not print line after line")
        self.assertEqual(len([name for name, _ in events if name == "notification"]), 1)

    def test_isolated_control_and_binary_bytes_stay_visible(self):
        decoder = SerialTextDecoder(collapse=True)
        data = b"".join(b"frame %02d \x02payload-%02d\x03 ok\n" % (n, n) for n in range(200))
        self.assertEqual(decoder.feed(data, final=True), SerialTextDecoder().feed(data, final=True))

    def test_prompt_after_noise_appears_without_waiting_for_more_output(self):
        now = [0.0]
        decoder = SerialTextDecoder(collapse=True, clock=lambda: now[0])
        first = decoder.feed(b"\xff" * 100 + b"> ")
        self.assertNotIn("> ", first)
        self.assertEqual(decoder.idle(), "", "One pause inside a noisy stream is not its end")
        now[0] += 0.5
        self.assertEqual(decoder.idle(), "\n[92 unreadable bytes (check the baud rate)]\n> ")
        self.assertEqual(decoder.idle(), "")

    def test_continuous_noise_reports_at_growing_intervals(self):
        now = [0.0]
        decoder = SerialTextDecoder(collapse=True, clock=lambda: now[0])
        text = ""
        for _ in range(600):
            now[0] += 0.1
            text += decoder.feed(b"\xf0\xff\x00a" * 20) + decoder.idle()
        self.assertLessEqual(text.count("unreadable byte"), 4)
        self.assertEqual(text.count("check the baud rate"), 1)

    def test_per_byte_bursts_are_coalesced(self):
        _, events = self.start_and_finish(FakePort([b"x"] * 1000))
        self.assertEqual(device_text(events), "x" * 1000)
        self.assertLess(len([payload for name, payload in events
                             if name == "serial:log" and payload.get("stream")]), 30)

    def test_explicit_stop_flushes_already_read_bytes_before_generation_change(self):
        port = FakePort([b"prompt\xf0\x9f"], close_when_empty=False)
        api, events = backend_fixture(port)
        api._start_serial_monitor()
        self.assertTrue(port.idle_entered.wait(1))
        api._stop_serial_monitor()
        self.assertEqual(device_text(events), "prompt\\xf0\\x9f")
        statuses = [payload for name, payload in events if name == "serial:status"]
        self.assertEqual(statuses[-1]["generation"], 2)
        self.assertFalse(statuses[-1]["connected"])

    def test_replacement_reader_stays_connected_and_passive(self):
        old_port = FakePort([b"oldtail"], close_when_empty=False)
        new_port = FakePort([b"newtail"], close_when_empty=False)
        api, events = backend_fixture(old_port)
        try:
            api._start_serial_monitor()
            old_thread = api._serial_thread
            self.assertTrue(old_port.idle_entered.wait(1))
            SERIAL.Serial = Mock(return_value=new_port)
            api.current_port = "SIMULATED_NEW"
            api._start_serial_monitor()
            self.assertTrue(new_port.idle_entered.wait(1))
            old_thread.join(1)
            self.assertFalse(old_thread.is_alive())
            self.assertTrue(api.serial_running)
            self.assertIn("oldtail", device_text(events))
        finally:
            api._stop_serial_monitor()
        self.assertEqual(device_text(events), "oldtailnewtail")
        self.assertTrue(all(not value for port in (old_port, new_port)
                            for _, value in port.line_changes))

    def test_delayed_old_clear_does_not_clear_replacement_connection(self):
        old_port = FakePort([b"old history"], close_when_empty=False)
        new_port = FakePort([b"new history"], close_when_empty=False)
        api, events = backend_fixture(old_port)
        clear_entered, release_clear = threading.Event(), threading.Event()
        clearer = None
        try:
            api._start_serial_monitor()
            self.assertTrue(old_port.idle_entered.wait(1))
            old_flush = api._serial_log_flush

            def delayed_flush(**kwargs):
                clear_entered.set()
                release_clear.wait(1)
                old_flush(**kwargs)

            api._serial_log_flush = delayed_flush
            clearer = threading.Thread(target=api.clear_serial_output, daemon=True)
            clearer.start()
            self.assertTrue(clear_entered.wait(1))
            SERIAL.Serial = Mock(return_value=new_port)
            api.current_port = "SIMULATED_NEW"
            api._start_serial_monitor()
            self.assertTrue(new_port.idle_entered.wait(1))
            release_clear.set()
            clearer.join(1)
            self.assertFalse(clearer.is_alive())
            # idle_entered marks the next read, before its timeout publishes
            # the coalesced new text. Snapshot those already decoded bytes.
            api.flush_serial_output()
            self.assertFalse(any(name == "serial:clear" for name, _ in events))
            self.assertTrue(api.serial_running)
            self.assertEqual(device_text(events), "old historynew history")
        finally:
            release_clear.set()
            if clearer:
                clearer.join(1)
            api._stop_serial_monitor()

    def test_clear_retires_buffer_without_reset_or_losing_decoder_continuity(self):
        port = FakePort([b"old\xf0\x9f"], close_when_empty=False)
        api, events = backend_fixture(port)
        try:
            api._start_serial_monitor()
            self.assertTrue(port.idle_entered.wait(1))
            changes = list(port.line_changes)
            api.clear_serial_output()
            clear_index = next(index for index, (name, _) in enumerate(events)
                               if name == "serial:clear")
            self.assertEqual(device_text(events[:clear_index]), "old")
            self.assertEqual(port.line_changes, changes)
            self.assertEqual(api._serial_generation, 1)
            self.assertTrue(port.is_open)
            port.chunks.append(b"\x99\x82new")
            limit = time.monotonic() + 0.5
            while not device_text(events[clear_index + 1:]) and time.monotonic() < limit:
                time.sleep(0.005)
            self.assertEqual(device_text(events[clear_index + 1:]), "🙂new")
        finally:
            api._stop_serial_monitor()

    def test_copy_flushes_read_bytes_without_finalizing_character_or_touching_port(self):
        port = FakePort([b"copy prefix\xf0\x9f"], close_when_empty=False)
        api, events = backend_fixture(port)
        try:
            api._start_serial_monitor()
            self.assertTrue(port.idle_entered.wait(1))
            changes = list(port.line_changes)
            self.assertTrue(api.flush_serial_output())
            self.assertEqual(device_text(events), "copy prefix")
            self.assertFalse(any(payload.get("stream_end") for name, payload in events
                                 if name == "serial:log"))
            self.assertFalse(any(name == "serial:clear" for name, _ in events))
            self.assertEqual(port.line_changes, changes)
            self.assertEqual(api._serial_generation, 1)
            self.assertTrue(port.is_open)
            self.assertTrue(api.serial_running)
            port.chunks.append(b"\x99\x82 suffix")
            limit = time.monotonic() + 0.5
            while device_text(events) == "copy prefix" and time.monotonic() < limit:
                time.sleep(0.005)
            self.assertEqual(device_text(events), "copy prefix🙂 suffix")
            self.assertEqual(port.line_changes, changes)
            self.assertFalse(any(name == "notification" for name, _ in events))
        finally:
            api._stop_serial_monitor()

    def test_copy_and_clear_do_not_wait_for_busy_state_lock(self):
        port = FakePort([b"buffered"], close_when_empty=False)
        api, events = backend_fixture(port)
        state_locked = threading.Event()
        release_state = threading.Event()

        def slow_state_operation():
            # Port open/close owns this same lock; Copy/Clear must not join it.
            with api._serial_lock:
                state_locked.set()
                release_state.wait(1)

        holder = threading.Thread(target=slow_state_operation, daemon=True)
        try:
            api._start_serial_monitor()
            self.assertTrue(port.idle_entered.wait(1))
            holder.start()
            self.assertTrue(state_locked.wait(1))
            start = time.monotonic()
            self.assertTrue(api.flush_serial_output())
            self.assertTrue(api.clear_serial_output())
            self.assertLess(time.monotonic() - start, 0.2)
            self.assertEqual(device_text(events), "buffered")
            self.assertTrue(any(name == "serial:clear" for name, _ in events))
            self.assertTrue(port.is_open)
        finally:
            release_state.set()
            holder.join(1)
            api._stop_serial_monitor()

    def test_copy_and_clear_remain_available_during_slow_port_open(self):
        opening = threading.Event()
        release_open = threading.Event()

        class SlowOpenPort(FakePort):
            def open(self):
                opening.set()
                release_open.wait(1)
                super().open()

        port = SlowOpenPort(close_when_empty=False)
        api, events = backend_fixture(port)
        starter = threading.Thread(target=api._start_serial_monitor, daemon=True)
        try:
            starter.start()
            self.assertTrue(opening.wait(1))
            start = time.monotonic()
            self.assertTrue(api.flush_serial_output())
            self.assertTrue(api.clear_serial_output())
            self.assertLess(time.monotonic() - start, 0.2)
            self.assertTrue(any(name == "serial:clear" for name, _ in events))
            self.assertFalse(port.is_open)
        finally:
            release_open.set()
            starter.join(1)
            api._stop_serial_monitor()

    def test_warning_persistence_holds_no_serial_locks_or_blocks_copy_clear(self):
        port = FakePort([b"sd\xff"], close_when_empty=False)
        api, events = backend_fixture(port)
        notification_started = threading.Event()
        release_notification = threading.Event()
        lock_checks = []

        def emit(name, payload):
            if name == "notification":
                def check_from_other_thread():
                    # RLock acquisition must be checked from another thread;
                    # its owning thread can always reacquire it.
                    state_free = api._serial_lock.acquire(blocking=False)
                    log_free = api._serial_log_lock.acquire(blocking=False)
                    lock_checks.append((state_free, log_free))
                    if log_free:
                        api._serial_log_lock.release()
                    if state_free:
                        api._serial_lock.release()

                probe = threading.Thread(target=check_from_other_thread)
                probe.start()
                probe.join(1)
                notification_started.set()
                release_notification.wait(1)
            events.append((name, payload))

        api.emit = emit
        try:
            api._start_serial_monitor()
            self.assertTrue(notification_started.wait(1))
            self.assertEqual(lock_checks, [(True, True)])
            start = time.monotonic()
            self.assertTrue(api.flush_serial_output())
            self.assertTrue(api.clear_serial_output())
            self.assertLess(time.monotonic() - start, 0.2)
            self.assertEqual(device_text(events), "sd\\xff")
            self.assertTrue(port.is_open)
        finally:
            release_notification.set()
            api._stop_serial_monitor()

    def test_eof_warning_is_dispatched_after_state_and_log_locks_release(self):
        port = FakePort([b"tail\xf0"])
        api, events = backend_fixture(port)
        state_checks, log_checks = [], []

        def emit(name, payload):
            if name == "notification":
                state_checks.append(api._serial_lock.locked())
                log_checks.append(api._serial_log_lock._is_owned())
            events.append((name, payload))

        api.emit = emit
        api._start_serial_monitor()
        api._serial_thread.join(1)
        self.assertTrue(wait_notifications(api))
        self.assertEqual(device_text(events), "tail\\xf0")
        self.assertEqual(state_checks, [False])
        self.assertEqual(log_checks, [False])

    def test_blocked_notification_storage_does_not_stop_uart_draining(self):
        port = FakePort([b"sd\xff"], close_when_empty=False)
        api, events = backend_fixture(port)
        api.current_baud = 921600
        notification_started = threading.Event()
        release_notification = threading.Event()
        notification_threads = []

        def emit(name, payload):
            if name == "notification":
                notification_threads.append(threading.current_thread().name)
                notification_started.set()
                release_notification.wait(1)
            events.append((name, payload))

        api.emit = emit
        try:
            api._start_serial_monitor()
            self.assertTrue(notification_started.wait(1))
            latest = b"latest " + b"x" * 64000 + b"\n"
            port.chunks.append(latest)
            limit = time.monotonic() + 0.5
            expected = "sd\\xff" + latest.decode("ascii")
            while device_text(events) != expected and time.monotonic() < limit:
                time.sleep(0.005)
            self.assertEqual(device_text(events), expected)
            self.assertEqual(notification_threads, ["MCU_SerialNotice"])
            self.assertTrue(api.serial_running)
            self.assertFalse(release_notification.is_set())
        finally:
            release_notification.set()
            api._stop_serial_monitor()

    def test_notification_worker_keeps_only_latest_pending_notice(self):
        api, events = backend_fixture(FakePort())
        api._serial_generation = 1
        started = threading.Event()
        release = threading.Event()

        def emit(name, payload):
            if payload.get("message") == "active":
                started.set()
                release.wait(1)
            events.append((name, payload))

        api.emit = emit
        try:
            self.assertTrue(api._queue_serial_notification(1, {"message": "active"}))
            self.assertTrue(started.wait(1))
            worker = api._serial_notice_thread
            for index in range(1000):
                self.assertTrue(api._queue_serial_notification(1, {"message": str(index)}))
                self.assertIs(api._serial_notice_thread, worker)
            with api._serial_notice_condition:
                self.assertTrue(api._serial_notice_active)
                self.assertEqual(api._serial_notice_pending, (1, {"message": "999"}))
            self.assertFalse(api._queue_serial_notification(0, {"message": "stale"}))
            release.set()
            self.assertTrue(wait_notifications(api))
            self.assertEqual([payload["message"] for _, payload in events], ["active", "999"])
            self.assertIs(api._serial_notice_thread, worker)
            self.assertTrue(worker.is_alive())
        finally:
            release.set()

    def test_notification_worker_discards_pending_notice_after_generation_changes(self):
        api, events = backend_fixture(FakePort())
        api._serial_generation = 1
        started = threading.Event()
        release = threading.Event()

        def emit(name, payload):
            if payload.get("message") == "active":
                started.set()
                release.wait(1)
            events.append((name, payload))

        api.emit = emit
        try:
            self.assertTrue(api._queue_serial_notification(1, {"message": "active"}))
            self.assertTrue(started.wait(1))
            self.assertTrue(api._queue_serial_notification(1, {"message": "pending old connection"}))
            api._serial_generation = 2
            release.set()
            self.assertTrue(wait_notifications(api))
            self.assertEqual([payload["message"] for _, payload in events], ["active"])
            self.assertTrue(api._queue_serial_notification(2, {"message": "current"}))
            self.assertTrue(wait_notifications(api))
            self.assertEqual([payload["message"] for _, payload in events], ["active", "current"])
        finally:
            release.set()

    def test_notice_worker_allocation_failure_does_not_fail_reader(self):
        port = FakePort([b"sd\xff" + b"x" * 10000])
        api, events = backend_fixture(port)
        original_thread = threading.Thread

        def thread_factory(*args, **kwargs):
            if kwargs.get("name") == "MCU_SerialNotice":
                raise RuntimeError("no notice worker slot")
            return original_thread(*args, **kwargs)

        with patch.object(threading, "Thread", side_effect=thread_factory):
            api._start_serial_monitor()
            api._serial_thread.join(1)
        self.assertEqual(device_text(events), "sd\\xff" + "x" * 10000)
        self.assertFalse(api.serial_running)
        self.assertIsNone(api._serial_notice_pending)
        self.assertIsNone(api._serial_notice_thread)
        self.assertFalse(any(name == "notification" for name, _ in events))

    def test_notice_worker_start_failure_drops_optional_notice_cleanly(self):
        api, events = backend_fixture(FakePort())
        api._serial_generation = 1
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("no worker slot")):
            self.assertFalse(api._queue_serial_notification(1, {"message": "optional warning"}))
        self.assertIsNone(api._serial_notice_pending)
        self.assertIsNone(api._serial_notice_thread)
        self.assertFalse(api._serial_notice_active)
        self.assertFalse(events)

    def test_notice_shutdown_clears_pending_without_waiting_for_storage(self):
        api, events = backend_fixture(FakePort())
        api._serial_generation = 1
        started = threading.Event()
        release = threading.Event()

        def emit(name, payload):
            started.set()
            release.wait(1)
            events.append((name, payload))

        api.emit = emit
        try:
            self.assertTrue(api._queue_serial_notification(1, {"message": "active"}))
            self.assertTrue(started.wait(1))
            self.assertTrue(api._queue_serial_notification(1, {"message": "pending"}))
            start = time.monotonic()
            api._stop_serial_notifications()
            self.assertLess(time.monotonic() - start, 0.2)
            self.assertIsNone(api._serial_notice_pending)
            self.assertFalse(api._queue_serial_notification(1, {"message": "after stop"}))
            release.set()
            worker = api._serial_notice_thread
            if worker:
                worker.join(1)
                self.assertFalse(worker.is_alive())
            self.assertEqual([payload["message"] for name, payload in events
                              if name == "notification"], ["active"])
        finally:
            release.set()

    def test_reader_error_flushes_output_and_schedules_only_connection_recovery(self):
        api, events = self.start_and_finish(FakePort([b"tail", OSError("removed")]))
        self.assertEqual(device_text(events), "tail")
        api._schedule_serial_recovery.assert_called_once()

    def test_reader_close_failure_preserves_original_error_and_status(self):
        class BrokenClosePort(FakePort):
            def close(self):
                super().close()
                raise RuntimeError("close failed")

        port = BrokenClosePort([b"tail", OSError("device removed")])
        api, events = self.start_and_finish(port)
        self.assertEqual(device_text(events), "tail")
        statuses = [payload for name, payload in events if name == "serial:status"]
        self.assertFalse(statuses[-1]["connected"])
        api._schedule_serial_recovery.assert_called_once()
        self.assertEqual(str(api._schedule_serial_recovery.call_args.args[-1]), "device removed")

    def test_open_and_close_failures_keep_original_open_diagnostic(self):
        class BrokenOpenPort(FakePort):
            def open(self):
                raise OSError("device unavailable")

            def close(self):
                super().close()
                raise RuntimeError("close failed")

        api, events = backend_fixture(BrokenOpenPort())
        api._start_serial_monitor()
        self.assertFalse(api.serial_running)
        self.assertIsNone(api._serial_conn)
        self.assertTrue(any(name == "serial:log" and "device unavailable" in payload["text"]
                            for name, payload in events))
        api._schedule_serial_recovery.assert_called_once()
        self.assertEqual(str(api._schedule_serial_recovery.call_args.args[-1]), "device unavailable")

    def test_thread_start_failure_closes_port_and_reports_error(self):
        port = FakePort(close_when_empty=False)
        api, events = backend_fixture(port)
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("no reader slot")):
            api._start_serial_monitor()
        self.assertFalse(port.is_open)
        self.assertFalse(api.serial_running)
        self.assertIsNone(api._serial_thread)
        self.assertTrue(any(name == "serial:log" and "no reader slot" in payload["text"]
                            for name, payload in events))

    def test_thread_construction_failure_closes_port_and_reports_error(self):
        port = FakePort(close_when_empty=False)
        api, events = backend_fixture(port)
        with patch.object(threading, "Thread", side_effect=RuntimeError("cannot allocate reader")):
            api._start_serial_monitor()
        self.assertFalse(port.is_open)
        self.assertFalse(api.serial_running)
        self.assertIsNone(api._serial_thread)
        self.assertIsNone(api._serial_log_finalize)
        self.assertIsNone(api._serial_log_flush)
        self.assertTrue(any(name == "serial:log" and "cannot allocate reader" in payload["text"]
                            for name, payload in events))

    def test_serial_monitor_connection_and_disconnect_never_assert_dtr_rts(self):
        port = FakePort([b"data stream\n"], close_when_empty=False)
        api, events = backend_fixture(port)
        try:
            api._start_serial_monitor()
            self.assertTrue(port.idle_entered.wait(1))
            limit = time.monotonic() + 1.0
            while not device_text(events) and time.monotonic() < limit:
                time.sleep(0.005)
            self.assertTrue(port.is_open)
            self.assertTrue(api.serial_running)
            self.assertIn("data stream\n", device_text(events))
        finally:
            api._stop_serial_monitor()

        self.assertFalse(port.is_open)
        self.assertFalse(api.serial_running)
        self.assertTrue(len(port.line_changes) > 0)
        self.assertTrue(all(not value for _, value in port.line_changes),
                        f"Found asserted lines in: {port.line_changes}")

    def test_in_place_baud_change_updates_open_port_without_reset_or_teardown(self):
        port = FakePort([b"first baud data\n"], close_when_empty=False)
        api, events = backend_fixture(port)
        try:
            api._start_serial_monitor()
            self.assertTrue(port.idle_entered.wait(1))
            self.assertEqual(port.baudrate, 115200)

            # Change baud rate in-place
            api.set_baud_rate(57600)
            deadline = time.monotonic() + 2
            while port.baudrate != 57600 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(api.current_baud, 57600)
            self.assertEqual(port.baudrate, 57600)
            self.assertTrue(port.is_open)
            self.assertTrue(api.serial_running)
            api.pulse_dtr_reset.assert_not_called()
            self.assertTrue(all(not value for _, value in port.line_changes),
                            f"Reset asserted during baud change: {port.line_changes}")
        finally:
            api._stop_serial_monitor()

    def test_in_place_baud_change_pulses_reset_when_reset_on_baud_change_is_enabled(self):
        port = FakePort([b"stream\n"], close_when_empty=False)
        api, events = backend_fixture(port)
        try:
            api._start_serial_monitor()
            self.assertTrue(port.idle_entered.wait(1))
            api.reset_on_baud_change = True

            api.set_baud_rate(38400)
            deadline = time.monotonic() + 2
            while not api.pulse_dtr_reset.called and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(port.baudrate, 38400)
            api.pulse_dtr_reset.assert_called_once()
        finally:
            api._stop_serial_monitor()

    def test_automatic_project_baud_detection_never_uses_the_reset_preference(self):
        port = FakePort([b"running\n"], close_when_empty=False)
        api, _ = backend_fixture(port)
        try:
            api._start_serial_monitor()
            self.assertTrue(port.idle_entered.wait(1))
            generation = api._serial_generation
            api._start_serial_monitor()
            self.assertEqual(api._serial_generation, generation, "Repeated monitor request reopened the port")
            api.reset_on_baud_change = True
            api.set_baud_rate(38400, allow_reset=False)
            deadline = time.monotonic() + 2
            while port.baudrate != 38400 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(port.baudrate, 38400)
            api.pulse_dtr_reset.assert_not_called()
            self.assertTrue(all(not value for _, value in port.line_changes))
        finally:
            api._stop_serial_monitor()

    def test_delayed_baud_reset_cannot_touch_a_different_board_or_project(self):
        for change in ("board", "project"):
            port = FakePort([b"running\n"], close_when_empty=False)
            api, _ = backend_fixture(port)
            try:
                api._start_serial_monitor()
                self.assertTrue(port.idle_entered.wait(1))
                api.reset_on_baud_change = True
                api.set_baud_rate(38400)
                if change == "board":
                    api.current_board = "Another board"
                else:
                    api.sketch_dir_path = "another project"
                time.sleep(0.3)
                api.pulse_dtr_reset.assert_not_called()
                self.assertEqual(port.baudrate, 115200)
            finally:
                api._stop_serial_monitor()

    def test_held_port_never_opens_serial_monitor(self):
        port = FakePort()
        api, events = backend_fixture(port)
        with patch.dict(READER_BACKEND._start_serial_monitor.__globals__,
                        {"port_owner_window": Mock(return_value="MCU Lite (PID 42)")}):
            api._start_serial_monitor()
            self.assertFalse(api.serial_running)
            self.assertIsNone(api._serial_conn)
            self.assertIn("--- SIMULATED is selected in MCU Lite (PID 42); not connecting ---",
                          [p.get("text", "") for n, p in events if n == "serial:log"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
