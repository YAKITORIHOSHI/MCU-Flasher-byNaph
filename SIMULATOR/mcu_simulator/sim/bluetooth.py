"""Bluetooth Low Energy between the simulated boards, and a phone that connects to them.

A sketch's Bluetooth host is the real one of its library. It speaks HCI, the standard language between a host and its
radio, and Controller() is the radio: it advertises, scans, connects, carries data and switches encryption on. Phone()
is a GATT client of its own, for the app. Everything runs on the thread of sim.network.Loop."""

from __future__ import annotations

import os
import struct
import uuid
from collections import deque
from dataclasses import dataclass, field

COMPLETE, STATUS, META = 0x0E, 0x0F, 0x3E
TIMED_OUT, ENDED, ENDED_HERE, NO_SUCH, KEY_MISSING, BAD_KEY, NOT_FOUND = 0x08, 0x13, 0x16, 0x02, 0x06, 0x3D, 0x3E
SIGNAL = -50
PACKET = 251  # the most bytes of data in one packet, as LE Read Buffer Size tells a host


class Link:
    """A connection between two devices. ``ends`` are (device, handle), the one that asked for it first."""

    def __init__(self, first, second, interval):
        self.ends, self.interval, self.encrypted = ((first, first.new_handle()), (second, second.new_handle())), interval, False
        self.asked = None  # an encryption that waits for the key of the other side

    def other(self, device):
        return self.ends[1] if self.ends[0][0] is device else self.ends[0]

    def handle(self, device) -> int:
        return self.ends[0][1] if self.ends[0][0] is device else self.ends[1][1]


class Ether:
    """All devices of one circuit."""

    def __init__(self, loop, changed=lambda: None):
        self.loop, self.devices = loop, []
        self.changed = changed  # called when a device connected, disconnected or looks for something else
        self._ticking = False

    def controller(self, mac: bytes, send, uid: str) -> "Controller":
        device = Controller(self, mac, send, uid)
        self.devices.append(device)
        return device

    def advertisers(self):
        return [device for device in self.devices if device.advertising]

    def tick(self) -> None:
        """Advertisements travel ten times each second while somebody listens."""
        if not self._ticking:
            self._ticking = True
            self.loop.later(.1, self._advertise)

    def _advertise(self) -> None:
        self._ticking = False
        for device in list(self.devices):
            device.listen()
        if any(device.scanning or device.wanted for device in self.devices):
            self.tick()

    def connect(self, central, peripheral, interval=24) -> Link:
        link = Link(central, peripheral, interval)
        peripheral.advertising = False
        peripheral.links[link.handle(peripheral)] = central.links[link.handle(central)] = link
        for device, role in ((peripheral, 1), (central, 0)):
            device.connected(link, role, link.other(device)[0])
        self.changed()
        return link

    def disconnect(self, link, device, reason=ENDED) -> None:
        """``device`` ends a connection. The other side learns the reason."""
        for end, handle in link.ends:
            if end.links.pop(handle, None):
                end.disconnected(handle, ENDED_HERE if end is device else reason)
        self.changed()


class Device:
    def __init__(self, ether, mac: bytes, uid: str):
        self.ether, self.uid, self.links = ether, uid, {}
        self.address, self.random = mac[::-1], b"\0" * 6  # as HCI sends them, last byte first
        self.advertising = self.scanning = False
        self.wanted = None
        self._handles = 0

    def new_handle(self) -> int:
        self._handles = (self._handles + 1) % 0xE00
        return self._handles

    def listen(self) -> None:
        pass

    def close(self) -> None:
        for link in list(self.links.values()):
            self.ether.disconnect(link, self, TIMED_OUT)
        if self in self.ether.devices:
            self.ether.devices.remove(self)


class Controller(Device):
    """The Bluetooth radio of a board."""

    def __init__(self, ether, mac, send, uid):
        super().__init__(ether, mac, uid)
        self._send = send
        self._reset()

    def _reset(self) -> None:
        for link in list(self.links.values()):
            self.ether.disconnect(link, self, TIMED_OUT)
        self.advertising = self.scanning = False
        self.wanted = None  # the address (type and bytes) to connect to, or "list"
        self.advert, self.answer, self.kind, self.own_type = b"", b"", 0, 0
        self.active = self.once = False
        self.interval, self.scan_type = 24, 0
        self.accepted, self.told = set(), {}

    def shown(self) -> bytes:
        """The address that others see: its type and its bytes."""
        return b"\1" + self.random if self.own_type & 1 else b"\0" + self.address

    # ---- to the host

    def event(self, code: int, data: bytes) -> None:
        self._send(bytes([4, code, len(data)]) + data)

    def meta(self, code: int, data: bytes) -> None:
        self.event(META, bytes([code]) + data)

    def connected(self, link, role, peer) -> None:
        if role == 0:
            self.wanted = None
        self.meta(1, struct.pack("<BHB", 0, link.handle(self), role) + peer.shown() + struct.pack("<HHHB", link.interval, 0, 400, 0))

    def disconnected(self, handle, reason) -> None:
        self.event(5, struct.pack("<BHB", 0, handle, reason))

    def data(self, handle, first, payload) -> None:
        self._send(b"\2" + struct.pack("<HH", handle | (0x2000 if first else 0x1000), len(payload)) + payload)

    def listen(self) -> None:
        for other in self.ether.advertisers():
            if other is self:
                continue
            shown = other.shown()
            if self.scanning:
                seen = other.advert, other.answer
                if not self.once or self.told.get(shown) != seen:
                    self.told[shown] = seen
                    self._report(other.kind if other.kind != 4 else 1, shown, other.advert)
                    if self.active and other.kind in (0, 2):
                        self._report(4, shown, other.answer)
            if other.kind in (0, 1, 4) and other.advertising and self.wanted and (
                    shown == self.wanted or self.wanted == "list" and shown in self.accepted):
                self.ether.connect(self, other, self.interval)

    def _report(self, kind, shown, data) -> None:
        self.meta(2, bytes([1, kind]) + shown + bytes([len(data)]) + data + struct.pack("b", SIGNAL))

    # ---- from the host

    def command(self, packet: bytes) -> None:
        if packet[0] == 2:
            self._carry(*struct.unpack("<HH", packet[1:5]), packet[5:])
        elif packet[0] == 1:
            code, data = int.from_bytes(packet[1:3], "little"), packet[4:4 + packet[3]]
            answer = self._answer(code, data)
            if isinstance(answer, int):  # accepted or refused now, and events follow
                self.event(STATUS, struct.pack("<BBH", answer, 5, code))
                self._begin(code, data) if answer == 0 else None
            else:
                self.event(COMPLETE, struct.pack("<BH", 5, code) + answer)
            self.ether.changed()

    def _carry(self, head, length, payload) -> None:
        handle = head & 0xFFF
        if link := self.links.get(handle):
            peer, there = link.other(self)
            peer.data(there, head >> 12 & 3 != 1, payload[:length])
        self.event(0x13, struct.pack("<BHH", 1, handle, 1))

    def _answer(self, code, data) -> bytes | int:
        """What a command returns at once: its status and values, or a number when its result comes as an event."""
        ok = b"\0"
        handle = struct.unpack("<H", data[:2])[0] & 0xFFF if len(data) > 1 else 0
        if code == 0x0C03:
            self._reset()
        elif code == 0x1001:  # version: Bluetooth 4.2, by Espressif
            return ok + struct.pack("<BHBHH", 8, 0, 8, 0x02E5, 0)
        elif code == 0x1002:  # the commands: every one, so that a host asks for what it needs
            return ok + b"\xff" * 64
        elif code == 0x1003:  # features: Low Energy, and no classic Bluetooth
            return ok + b"\0\0\0\0\x60\0\0\0"
        elif code == 0x1004:
            return ok + bytes([data[0], 1]) + (b"\0\0\0\0\x60\0\0\x80" if data[0] == 0 else b"\2" + b"\0" * 7)
        elif code == 0x1005:
            return ok + struct.pack("<HBHH", 1021, 255, 10, 4)
        elif code == 0x1009:
            return ok + self.address
        elif code == 0x1405:  # signal strength of a connection
            return (ok if handle in self.links else bytes([NO_SUCH])) + struct.pack("<Hb", handle, SIGNAL)
        elif code == 0x2002:
            return ok + struct.pack("<HB", PACKET, 10)
        elif code == 0x2003:  # Low Energy features: encryption
            return ok + b"\1" + b"\0" * 7
        elif code == 0x2005:
            self.random = data[:6]
        elif code == 0x2006:
            self.kind, self.own_type = data[4], data[5]
        elif code == 0x2007:
            return ok + b"\0"
        elif code == 0x2008:
            self.advert = data[1:1 + data[0]]
        elif code == 0x2009:
            self.answer = data[1:1 + data[0]]
        elif code == 0x200A:
            self.advertising = bool(data[0])
            self.ether.tick()
        elif code == 0x200B:
            self.active = data[0] == 1
        elif code == 0x200C:
            self.scanning, self.once, self.told = bool(data[0]), bool(data[1]), {}
            self.ether.tick()
        elif code == 0x200E:  # stop connecting
            waiting, self.wanted = self.wanted, None
            if waiting:
                self.ether.loop.later(0, self.meta, 1, struct.pack("<BHB", NO_SUCH, 0, 0) + b"\0" * 14)
        elif code in (0x200F, 0x202A):
            return ok + b"\x10"
        elif code == 0x2010:
            self.accepted.clear()
        elif code == 0x2011:
            self.accepted.add(data[:7])
        elif code == 0x2012:
            self.accepted.discard(data[:7])
        elif code == 0x2018:
            return ok + os.urandom(8)
        elif code == 0x201C:
            return ok + b"\xff\xff\xff\xff\xff\x03\0\0"
        elif code == 0x2015:
            return ok + data[:2] + b"\xff\xff\xff\xff\x1f"
        elif code == 0x2023:
            return ok + struct.pack("<HH", 27, 328)
        elif code == 0x202F:
            return ok + struct.pack("<HHHH", 27, 328, 27, 328)
        elif code in (0x201A, 0x201B):
            self._key(handle, data[2:18] if code == 0x201A else None)
            return ok + data[:2]
        elif code in (0x2020, 0x2021, 0x2022, 0x2032):
            return ok + data[:2]
        elif code in (0x200D, 0x0406, 0x041D, 0x2013, 0x2016, 0x2019):
            return 0 if code == 0x200D or handle in self.links else NO_SUCH
        elif code >> 10 == 1:  # classic Bluetooth is not in here
            return 1
        return ok

    def _begin(self, code, data) -> None:
        if code == 0x200D:
            self.wanted = "list" if data[4] else data[5:12]
            self.own_type, self.interval = data[12], struct.unpack("<H", data[15:17])[0]
            self.ether.tick()
            return
        link = self.links[handle := struct.unpack("<H", data[:2])[0] & 0xFFF]
        if code == 0x0406:
            self.ether.disconnect(link, self, data[2])
        elif code == 0x041D:
            self.event(0x0C, struct.pack("<BHBHH", 0, handle, 8, 0x02E5, 0))
        elif code == 0x2016:
            self.meta(4, struct.pack("<BH", 0, handle) + b"\1" + b"\0" * 7)
        elif code == 0x2013:
            link.interval, latency, timeout = struct.unpack("<HHH", data[4:10])
            for device, there in link.ends:
                device.updated(there, link.interval, latency, timeout)
        elif code == 0x2019:
            peer, there = link.other(self)
            link.asked = data[12:28]
            peer.key_wanted(link, there, data[2:12])

    def updated(self, handle, interval, latency, timeout) -> None:
        self.meta(3, struct.pack("<BHHHH", 0, handle, interval, latency, timeout))

    def key_wanted(self, link, handle, number) -> None:
        self.meta(5, struct.pack("<H", handle) + number)

    def _key(self, handle, key) -> None:
        """This side answered with its key for an encryption that the other side asked for."""
        if (link := self.links.get(handle)) is None or link.asked is None:
            return
        asked, link.asked = link.asked, None
        if key is None:
            peer, there = link.other(self)
            peer.event(8, struct.pack("<BHB", KEY_MISSING, there, 0))
        elif key != asked:
            self.ether.disconnect(link, self, BAD_KEY)
        else:
            for device, there in link.ends:
                device.event(*((0x30, struct.pack("<BH", 0, there)) if link.encrypted else (8, struct.pack("<BHB", 0, there, 1))))
            link.encrypted = True


# ---- The phone

KNOWN = {0x1800: "Device information for connecting", 0x1801: "Attribute service", 0x180A: "Device Information",
         0x180F: "Battery", 0x180D: "Heart Rate", 0x181A: "Environmental Sensing", 0x1812: "Keyboard or mouse",
         0x2A00: "Device name", 0x2A01: "Appearance", 0x2A04: "Preferred connection", 0x2A05: "Service changed",
         0x2A19: "Battery level", 0x2A37: "Heart rate", 0x2A6E: "Temperature", 0x2A6F: "Humidity",
         0x2AA6: "Address resolution", 0x2B3A: "Server features", 0x2B29: "Client features"}
UART = {"6e400001-b5a3-f393-e0a9-e50e24dcca9e": "Serial over Bluetooth", "6e400002-b5a3-f393-e0a9-e50e24dcca9e": "To the board",
        "6e400003-b5a3-f393-e0a9-e50e24dcca9e": "From the board"}
READ, WRITE_FAST, WRITE, NOTIFY, INDICATE = 2, 4, 8, 16, 32
ERRORS = {1: "there is no such value", 2: "it cannot be read", 3: "it cannot be written", 5: "it needs pairing, which this phone cannot do",
          8: "it needs permission", 13: "the length does not fit", 14: "the sketch refused it", 15: "it needs pairing, which this phone cannot do"}


def uuid_text(data: bytes) -> str:
    return f"0x{int.from_bytes(data, 'little'):04X}" if len(data) == 2 else str(uuid.UUID(bytes=data[::-1]))


def uuid_name(text: str) -> str:
    return KNOWN.get(int(text, 16), "") if text.startswith("0x") else UART.get(text, "")


def advertised(data: bytes) -> dict[int, bytes]:
    """The fields of an advertisement, by their type."""
    fields, at = {}, 0
    while at + 1 < len(data) and data[at]:
        fields[data[at + 1]] = data[at + 2:at + 1 + data[at]]
        at += 1 + data[at]
    return fields


@dataclass
class Characteristic:
    service: str
    uuid: str
    can: int  # READ | WRITE | ...
    handle: int
    end: int = 0
    switch: int = 0  # the descriptor that turns notifications on
    value: bytes | None = None
    listening: bool = False


@dataclass(frozen=True)
class PhoneView:
    """What the app shows of a phone. A new one replaces it with each change, so any thread can read it."""
    state: str = "scanning"  # or "connecting", "connected"
    found: tuple = ()  # (address, name, signal, board), one for each device that advertises
    device: str = ""
    message: str = ""
    characteristics: tuple = field(default=())


class Phone(Device):
    """A phone with a Bluetooth app, such as nRF Connect: it scans, connects, reads, writes and listens."""

    def __init__(self, ether, uid: str):
        super().__init__(ether, b"\x5a" + os.urandom(5), uid)
        self.view, self.link = PhoneView(), None
        self._found, self._seen, self._parts = {}, {}, bytearray()
        self._ask, self._waiting = deque(), None  # requests, one at a time: (data, function of the answer)
        self._values, self._services = [], []
        self._message, self._size = "", 23

    def shown(self) -> bytes:
        return b"\1" + self.address

    def _show(self, message=None) -> None:
        if message is not None:
            self._message = message
        # What the sketch offers comes first, and what every device has comes last.
        values = sorted(self._values, key=lambda one: one.service in ("0x1800", "0x1801"))
        state = "connected" if self.link else "connecting" if self.wanted else "scanning"
        self.scanning = state == "scanning"
        if self.scanning:
            self.ether.tick()
        self.view = PhoneView(state, tuple((address, *rest) for address, rest in self._found.items()), self.view.device,
                              self._message, tuple(Characteristic(**vars(one)) for one in values))

    # ---- what a person does. Each is called on the network's thread

    def start(self) -> None:
        """Join the circuit. The phone looks for devices whenever it is not connected to one."""
        self.ether.devices.append(self)
        self._show()

    def open(self, address: str) -> None:
        name = self._found.get(address, ("",))[0]
        self.hang_up()
        self.wanted = bytes.fromhex(address.replace(":", ""))[::-1]
        self.view = PhoneView(device=name or address)
        self.ether.tick()
        self.ether.loop.later(8, self._give_up, self.wanted)
        self._show("")

    def _give_up(self, wanted) -> None:
        if self.wanted is wanted:
            self.wanted = None
            self._show("The device did not answer.")

    def hang_up(self) -> None:
        self.wanted = None
        if self.link:
            self.ether.disconnect(self.link, self)
        self._show("")

    def read(self, handle: int) -> None:
        if one := self._one(handle):
            self._more(one, b"")

    def _more(self, one, start) -> None:
        def got(answer):
            value = start + answer
            if len(answer) == self._size - 1 and len(value) < 512:
                self._more(one, value)
            else:
                one.value = value
                self._show("")
        self._request(struct.pack("<BHH", 0x0C, one.handle, len(start)) if start else struct.pack("<BH", 0x0A, one.handle), got)

    def write(self, handle: int, value: bytes) -> None:
        if one := self._one(handle):
            value = value[:512]
            if not one.can & WRITE:
                self._put(struct.pack("<BH", 0x52, handle) + value[:self._size - 3])
                self._show("Sent.")
            elif len(value) <= self._size - 3:
                self._request(struct.pack("<BH", 0x12, handle) + value, lambda _: self._show("Written."))
            else:
                step = self._size - 5
                for at in range(0, len(value), step):
                    self._request(struct.pack("<BHH", 0x16, handle, at) + value[at:at + step], lambda _: None)
                self._request(b"\x18\1", lambda _: self._show("Written."))

    def listen_to(self, handle: int, on: bool) -> None:
        if (one := self._one(handle)) and one.switch:
            def done(_):
                one.listening = on
                self._show("")
            value = (1 if one.can & NOTIFY else 2) if on else 0
            self._request(struct.pack("<BHH", 0x12, one.switch, value), done)

    def _one(self, handle) -> Characteristic | None:
        return next((one for one in self._values if one.handle == handle), None) if self.link else None

    # ---- the radio

    def listen(self) -> None:
        around = {}
        for other in self.ether.advertisers():
            shown = other.shown()
            if self.scanning:
                fields = advertised(other.advert) | (advertised(other.answer) if other.kind in (0, 2) else {})
                name = fields.get(9, fields.get(8, b"")).decode("utf-8", "replace")
                around[shown[:0:-1].hex(":").upper()] = name, SIGNAL, other.uid
            if self.wanted == shown[1:] and other.kind in (0, 1, 4):
                self.ether.connect(self, other)
        if self.scanning:
            # A device that went silent stays in the list for two seconds.
            self._seen = {one: left - 1 for one, left in self._seen.items() if left} | dict.fromkeys(around, 20)
            found = {one: around.get(one) or self._found[one] for one in self._seen}
            if found != self._found:
                self._found = found
                self._show()

    def connected(self, link, role, peer) -> None:
        self.link, self.wanted = link, None
        self._size, self._values, self._services = 23, [], []
        self._ask.clear()
        self._waiting = None
        self._show("Reading what it offers.")

        def sized(answer):
            self._size = max(23, min(247, int.from_bytes(answer[:2], "little")))
            self._find_services(1)
        self._request(struct.pack("<BH", 2, 247), sized)

    def disconnected(self, handle, reason) -> None:
        self.link = None
        self._ask.clear()
        self._waiting, self._values = None, []
        self._show("" if reason == ENDED_HERE else "The board ended the connection.")

    def updated(self, *unused) -> None:
        pass

    def key_wanted(self, *unused) -> None:
        pass  # only a central asks for a key, and this phone never pairs

    def event(self, *unused) -> None:
        pass

    # ---- GATT

    def _find_services(self, start) -> None:
        def got(answer):
            size = answer[0]
            for at in range(1, len(answer) - size + 1, size):
                first, last = struct.unpack("<HH", answer[at:at + 4])
                self._services.append((first, last, uuid_text(answer[at + 4:at + size])))
            self._find_services(last + 1) if last < 0xFFFF else self._find_values()
        self._request(struct.pack("<BHHH", 0x10, start, 0xFFFF, 0x2800), got, self._find_values)

    def _find_values(self) -> None:
        for first, last, service in self._services:
            self._find_in(first, last, service)
        self._request(None, self._find_switches)

    def _find_in(self, first, last, service) -> None:
        def got(answer):
            size = answer[0]
            for at in range(1, len(answer) - size + 1, size):
                place, can, handle = struct.unpack("<HBH", answer[at:at + 5])
                if self._values and self._values[-1].service == service:
                    self._values[-1].end = place - 1
                self._values.append(Characteristic(service, uuid_text(answer[at + 5:at + size]), can, handle, last))
            if handle < last:
                self._find_in(handle, last, service)
        self._request(struct.pack("<BHHH", 8, first, last, 0x2803), got, lambda: None, first=True)

    def _find_switches(self, _=None) -> None:
        for one in self._values:
            if one.can & (NOTIFY | INDICATE) and one.handle < one.end:
                self._find_switch(one, one.handle + 1)
        self._request(None, lambda _: self._show(""))

    def _find_switch(self, one, start) -> None:
        def got(answer):
            size = 4 if answer[0] == 1 else 18
            for at in range(1, len(answer) - size + 1, size):
                place = int.from_bytes(answer[at:at + 2], "little")
                if answer[at + 2:at + size] == b"\2\x29":
                    one.switch = place
            if not one.switch and place < one.end:
                self._find_switch(one, place + 1)
        self._request(struct.pack("<BHH", 4, start, one.end), got, lambda: None, first=True)

    def _request(self, data, got, failed=None, first=False) -> None:
        """Ask the board something. No data means: go on once everything before this was answered."""
        (self._ask.appendleft if first and self._waiting is None else self._ask.append)((data, got, failed))
        self._next()

    def _next(self) -> None:
        while self._waiting is None and self._ask and self.link:
            data, got, failed = self._ask.popleft()
            if data is None:
                got(b"")
            else:
                self._waiting = data[0], got, failed
                self._put(data)

    def _put(self, data, channel=4) -> None:
        peer, there = self.link.other(self)
        data = struct.pack("<HH", len(data), channel) + data
        for at in range(0, len(data), PACKET):
            peer.data(there, at == 0, data[at:at + PACKET])

    def data(self, handle, first, payload) -> None:
        if first:
            self._parts.clear()
        self._parts += payload
        if len(self._parts) >= 4 and len(self._parts) - 4 >= (size := int.from_bytes(self._parts[:2], "little")):
            channel, data = int.from_bytes(self._parts[2:4], "little"), bytes(self._parts[4:4 + size])
            self._parts.clear()
            if data and channel == 4:
                self._attribute(data[0], data[1:])
            elif data and channel == 5 and data[0] == 0x12:
                self._put(b"\x13" + data[1:2] + b"\2\0\0\0", 5)  # other timing: accepted
            elif data and channel == 6 and data[0] in (1, 11):
                self._put(b"\5\5", 6)  # shortcut: no pairing, until a sketch needs a phone that can

    def _attribute(self, code, data) -> None:
        if code in (0x1B, 0x1D):
            for one in self._values:
                if one.handle == int.from_bytes(data[:2], "little"):
                    one.value = data[2:]
                    self._show()
            if code == 0x1D:
                self._put(b"\x1e")
        elif code == 2:
            self._put(struct.pack("<BH", 3, 247))
        elif not code & 1 and code < 0x40:
            self._put(struct.pack("<BBHB", 1, code, int.from_bytes(data[:2], "little"), 6))  # this phone offers no values
        elif self._waiting and code in (1, self._waiting[0] + 1):
            _, got, failed = self._waiting
            self._waiting = None
            if code != 1:
                got(data)
            elif failed:
                failed()
            else:
                self._show(f"That did not work: {ERRORS.get(data[3], f'error {data[3]}') if len(data) > 3 else 'no reason given'}.")
            self._next()
