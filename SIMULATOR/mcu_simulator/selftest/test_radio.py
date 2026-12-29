"""The radio of the ESP32 boards without an emulator: this test speaks as esp32_link/link.c does.

test_esp32.py --radio runs a compiled sketch on top of it."""

from __future__ import annotations

import re
import socket
import struct
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from sim import esp_link, lan, lan_helper, network
from sim.bluetooth import Phone, advertised
from sim.esp_link import (ACK, AP, BLUETOOTH, FRAME, HCI, HELLO, I2C, JOIN, LEAVE, SCAN, SPI, STATION, Air, Router)
from sim.parts import create_part


class Board:
    """What a sketch does with its radio, frame by frame."""

    def __init__(self, air, uid, buffers=10):
        self.radio, self.taken, self.arrived, self.buffers = air.radio(uid), 0, [], buffers
        port = int(re.search(r"connect=127\.0\.0\.1:(\d+)", self.radio.options[1])[1])
        self.sock = socket.create_connection(("127.0.0.1", port))
        self.sock.settimeout(5)
        self.mac, self.bytes, self.start = self.radio.mac, b"", 7
        self.send(HELLO, 0, bytes([buffers]))

    def send(self, kind, argument=0, data=b""):
        frame = b"\2SIM\0\1\2SIM\0\2\x88\xb5" + struct.pack("<BBHBHB", kind, argument, len(data), self.taken, self.start, 0) + data
        self.sock.sendall(len(frame).to_bytes(4, "big") + frame)

    def read(self, kind, test=lambda argument, data: True):
        """The next message of this kind that passes the test."""
        while True:
            for place, (sort, argument, data) in enumerate(self.arrived):
                if sort == kind and test(argument, data):
                    del self.arrived[place]
                    return argument, data
            while len(self.bytes) < 4 or len(self.bytes) < 4 + int.from_bytes(self.bytes[:4], "big"):
                more = self.sock.recv(65536)
                assert more, "the link closed"
                self.bytes += more
            size = int.from_bytes(self.bytes[:4], "big")
            frame, self.bytes = self.bytes[4:4 + size], self.bytes[4 + size:]
            sort, argument, length, _, start, number = struct.unpack("<BBHBHB", frame[14:22])
            assert start == self.start
            self.taken = number
            self.arrived.append((sort, argument, frame[22:22 + length]))
            self.send(ACK)

    def join(self, name, password):
        self.send(JOIN, 0, self.mac + b"\0" + b"\0" * 6 + bytes([len(name)]) + name + bytes([len(password)]) + password)

    # A small IP stack, with one address and one TCP connection.
    def ip(self, protocol, source, target, payload, at, ethernet=b"\xff" * 6):
        self.send(FRAME, 0, ethernet + self.mac + network.IPV4 + network.packet(protocol, source, target, payload, at=at))

    def heard(self, protocol, port):
        """The next packet for a port: (header of IP, the payload)."""
        def ours(_, frame):
            return frame[12:14] == network.IPV4 and frame[23] == protocol and frame[36:38] == port.to_bytes(2, "big")
        _, frame = self.read(FRAME, ours)
        assert network.checksum(frame[14:34]) in (0, 0xFFFF), "the checksum of the header"
        return frame[14:34], frame[34:14 + int.from_bytes(frame[16:18], "big")]


def wait(test, seconds=5):
    end = time.monotonic() + seconds
    while not test() and time.monotonic() < end:
        time.sleep(.01)
    assert test()


def udp(source, target, data):
    return struct.pack("!HHHH", source, target, 8 + len(data), 0) + data


def test_numbers():
    """link.c and esp_link.py count their messages in the same order, and every wrapped function has its replacement."""
    text = esp_link.SOURCE.read_text(encoding="utf-8")
    names = re.search(r"enum \{ (.*?) \}", text)[1].split(", ")
    assert [getattr(esp_link, name) for name in names] == list(range(len(names))), names
    wrapped = esp_link.linker_options().removeprefix("-Wl,").split(",")
    for name in ("esp_wifi_init", "esp_wifi_set_ps", "esp_wifi_get_ps", "esp_wifi_set_storage", "esp_bt_controller_enable",
                 "esp_vhci_host_send_packet", "i2cWrite", "spiWriteByteNL", "spiTransferLong"):
        assert f"--wrap={name}" in wrapped, name
    python = esp_link.linker_options(micropython=True).removeprefix("-Wl,").split(",")
    for name in ("esp_wifi_init", "gpio_get_level", "i2c_master_transmit", "spi_device_polling_transmit", "mp_soft_spi_transfer"):
        assert f"--wrap={name}" in python, name
    assert not any(name.endswith("_") for name in (*wrapped, *python))


def lease(board, name=b"Simulator", password=b"12345678"):
    board.join(name, password)
    board.read(JOIN)
    bootp = b"\1\1\6\0abcd" + b"\0" * 20 + board.mac + b"\0" * 202 + b"\x63\x82\x53\x63"
    board.ip(17, b"\0" * 4, b"\xff" * 4, udp(68, 67, bootp + b"\x35\1\1\xff"), 6)
    _, offer = board.heard(17, 68)
    address = offer[8 + 16:8 + 20]
    assert offer[8 + 240:8 + 243] == b"\x35\1\2"
    board.ip(17, b"\0" * 4, b"\xff" * 4, udp(68, 67, bootp + b"\x35\1\3\x32\4" + address + b"\xff"), 6)
    _, given = board.heard(17, 68)
    assert given[8 + 240:8 + 243] == b"\x35\1\5" and given[8 + 16:8 + 20] == address
    return address


def test_wifi(air):
    """Scan, a wrong password, an unknown network, an address, a name, and a connection to a server and back."""
    air.PORTS = 80,  # this board takes a frame only when the test reads it
    air.set_routers([Router("r1", "Simulator", "12345678", 6, -48), Router("r2", "Far", "", 1, -90),
                     Router("r3", "Secret", "87654321", hidden=True)])
    board = Board(air, "a")
    board.send(SCAN, 0, b"\0\0\0")
    count, found = board.read(SCAN)
    assert count == 2 and found[10:19] == b"Simulator" and struct.unpack("bBB", found[6:9]) == (-48, 6, 3)
    assert found[42 + 8] == 0, "an open network"
    for name, password, reason in ((b"Simulator", b"wrong-one", 202), (b"Nowhere", b"12345678", 201), (b"Far", b"12345678", 201)):
        board.join(name, password)
        assert board.read(LEAVE)[0] == reason
    mine, router = lease(board), socket.inet_aton("10.10.0.1")

    query = b"\x12\x34\1\0\0\1\0\0\0\0\0\0\7example\3com\0\0\1\0\1"
    with patch.object(network, "_look_up", lambda name: ["203.0.113.9"] if name == "example.com" else None):
        board.ip(17, mine, router, udp(5353, 53, query), 6)
        _, answer = board.heard(17, 5353)
    assert answer[8:12] == b"\x12\x34\x81\x80" and answer[-4:] == socket.inet_aton("203.0.113.9")
    wait(lambda: air.status["a"] == esp_link.Status("Simulator", "r1", socket.inet_ntoa(mine)))

    # A web request to the outside, which this test answers itself.
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]
    said = []

    def serve():
        peer, _ = server.accept()
        said.append(peer.recv(100))
        peer.sendall(b"x" * 5000)
        peer.close()
    threading.Thread(target=serve, daemon=True).start()
    outside = socket.inet_aton("203.0.113.9")

    def tcp(sequence, acknowledged, flags, data=b"", target=outside, ports=(4000, port), options=b""):
        board.ip(6, mine, target, struct.pack("!HHIIBBHHH", *ports, sequence, acknowledged, (20 + len(options)) << 2,
                                              flags, 3000, 0, 0) + options + data, 16)

    def segment(on=4000):
        _, data = board.heard(6, on)
        sequence, acknowledged, size, flags = struct.unpack("!IIBB", data[4:14])
        return sequence, acknowledged, flags, data[(size >> 4) * 4:]

    with patch.object(network.Host, "_outside", lambda self, target: "127.0.0.1" if target == outside else None):
        tcp(100, 0, network.SYN, options=b"\2\4\5\xb4")
        first, acknowledged, flags, _ = segment()
        assert (acknowledged, flags) == (101, network.SYN | network.ACK)
        tcp(101, first + 1, network.ACK | network.PSH, b"GET /")
        received, sequence = b"", first + 1
        while True:
            at, _, flags, data = segment()
            if at == sequence and data:
                received, sequence = received + data, sequence + len(data)
            if flags & network.FIN and at + len(data) == sequence:
                break
            tcp(106, sequence, network.ACK)
        tcp(106, sequence + 1, network.ACK | network.FIN)
        assert said == [b"GET /"] and received == b"x" * 5000, (said, len(received))
        tcp(1, 0, network.SYN, target=socket.inet_aton("203.0.113.10"), ports=(4001, 80))
        assert segment(4001)[2] & network.RST, "a place that cannot be reached"

    # The simulator looks for a web server, and hangs up before the sketch hears of a visitor.
    for reply, page in ((network.RST | network.ACK, False), (network.SYN | network.ACK, True)):
        wait(lambda: not (board.radio.queue or board.radio.flying))  # it leaves a busy board for the next look
        air.loop.call(air._look_for_pages)
        _, asked = board.heard(6, 80)
        far, sequence = struct.unpack("!H2xI", asked[:8])
        tcp(500, sequence + 1, reply, target=router, ports=(80, far))
        if page:
            at, _, flags, _ = segment(80)
            assert (at, flags) == (sequence + 1, network.RST)
        wait(lambda: air.status["a"].page == (80 if page else 0))

    # A browser on this computer opens the board's page.
    answers = []
    door = air.door("a")

    def browse():
        with socket.create_connection(("127.0.0.1", door), timeout=5) as page:
            page.sendall(b"GET / HTTP/1.0\r\n\r\n")
            answers.append(page.recv(100))
    threading.Thread(target=browse, daemon=True).start()
    _, asked = board.heard(6, 80)
    far, sequence = struct.unpack("!H2xI", asked[:8])
    tcp(500, sequence + 1, network.SYN | network.ACK, target=router, ports=(80, far))
    while not (request := segment(80))[3]:
        pass
    assert request[3].startswith(b"GET / HTTP")
    tcp(501, request[0] + len(request[3]), network.ACK | network.PSH, b"Hello", target=router, ports=(80, far))
    wait(lambda: answers == [b"Hello"])

    # The browser on the board's Web page comes through a proxy, and types the board's own address.
    for name, taken in ((mine, True), (b"\x0a\x0a\0\x63", False)):
        with socket.create_connection(("127.0.0.1", air.proxy("a")), timeout=5) as page:
            page.sendall(b"\5\1\0")
            assert page.recv(2) == b"\5\0"
            text = socket.inet_ntoa(name).encode()
            page.sendall(b"\5\1\0" + (b"\1" + name if not taken else b"\3" + bytes([len(text)]) + text) + (8080).to_bytes(2, "big"))
            assert (page.recv(10)[1] == 0) == taken
            if taken:
                assert board.heard(6, 8080), "Any port of the board, and no other place"

    host = network.Host(air.loop, "10.10.0.1", b"\2" * 6, None, router=True, internet=True)
    for closed in ("127.0.0.1", "169.254.169.254", "10.10.0.1", "10.10.0.77", "224.0.0.251", "0.0.0.0"):
        assert host._outside(socket.inet_aton(closed)) is None, f"{closed} is only for this computer"
    assert host._outside(socket.inet_aton("192.168.1.20")) == "192.168.1.20"

    air.set_routers([])
    assert board.read(LEAVE)[0] == 200
    board.radio.close()


def test_real_network(air):
    """The boards are in the network of this computer: a free address with its mask and router, real devices in reach,
    and with the gate open those devices reach a board at its own address."""
    home = lan.Lan("127.0.0.10", "127.0.0.1", 24, "test")
    free = lan.find_free
    with patch.object(lan, "is_taken", lambda name: int(name.rsplit(".", 1)[1]) % 2 == 1), patch.object(network, "find_free", free):
        names = {free(home, bytes([number])) for number in range(40)}
        assert len(names) > 5 and all(int(name.rsplit(".", 1)[1]) % 2 == 0 for name in names), names
        assert free(home, b"a") == free(home, b"a") != free(home, b"a", {free(home, b"a")})
        air.set_routers([Router("r1", "Simulator", "12345678", address=home.gateway, lan=home)])
        board = Board(air, "home")
        host = lambda: air.networks[0].host
        wait(lambda: air.networks and board.mac in host().leases)
        mine = lease(board)
        assert mine[:3] == b"\x7f\0\0" and mine[3] % 2 == 0, mine
    real, router = socket.inet_aton("127.0.0.77"), socket.inet_aton(home.gateway)

    def who_has(address, sender=mine):
        board.send(FRAME, 0, b"\xff" * 6 + board.mac + network.ARP + struct.pack("!HHBBH6s4s6s4s", 1, 0x800, 6, 4, 1, board.mac, sender, b"\0" * 6, address))

    who_has(mine, b"\0" * 4)  # as a board does before it takes an address: nobody may claim it
    who_has(real)
    _, frame = board.read(FRAME, lambda _, frame: frame[12:14] == network.ARP and frame[20:22] == b"\0\2")
    assert frame[28:32] == real and frame[22:28] == host().mac, "The router answers for the devices of the real network"
    host().internet = False
    assert host()._outside(real) == "127.0.0.77" and host()._outside(router) == home.gateway
    assert host()._outside(mine) is None and host()._outside(socket.inet_aton("127.0.0.255")) is None
    assert host()._outside(socket.inet_aton("203.0.113.9")) is None, "The cable is out"

    # The helper runs here without rights: addresses that begin with 127 belong to this computer anyway.
    done = []

    class System:
        def __init__(self, adapter, _program):
            assert adapter == "test"

        def add(self, address):
            done.append(("add", address))
            return ""

        def allow(self, address, on):
            done.append(("allow" if on else "forbid", address))

        def drop(self, address):
            done.append(("drop", address))

    def start(gate, network_):
        server = socket.create_server(("127.0.0.1", 0))
        threading.Thread(target=lan_helper.main, args=(network_.adapter, str(network_.network), server.getsockname()[1], "word", ""), daemon=True).start()
        sock, _ = server.accept()
        assert sock.recv(4) == b"word"
        server.close()
        gate._why, gate._waiting = "", None
        return sock

    port, name = 8080, socket.inet_ntoa(mine)
    with patch.object(lan_helper, "Linux", System), patch.object(lan_helper, "Windows", System), \
            patch.object(lan.Gate, "_start_linux", start), patch.object(lan.Gate, "_start_windows", start):
        air.loop.call(air._served.__setitem__, "home", {port})
        air.gate.open(home)
        wait(lambda: air.gate.state == lan.OPEN and name in air.gate.ready)
        wait(lambda: air._entries.get((name, port)) is not None)
        assert done == [("add", name), ("allow", name)], done
        with socket.create_connection((name, port), timeout=5):
            _, asked = board.heard(6, port)
            assert struct.unpack("!I", asked[4:8])[0], "A device of the network knocks at the board"
        air.gate._say({"add": "192.168.7.7"})
        wait(lambda: "not in" in air.gate.problem)
        air.gate.close()
        wait(lambda: done[2:] == [("forbid", name), ("drop", name)])
        wait(lambda: not air._entries)
    air.set_routers([])
    assert board.read(LEAVE)[0] == 200
    board.radio.close()


def test_access_point(air):
    """One board makes a network and another one joins it. Their frames go across."""
    owner, guest = Board(air, "owner"), Board(air, "guest")
    own = owner.radio.ap_mac
    owner.send(AP, 1, own + bytes([3, 0, 4, 8]) + b"BoardNet" + bytes([9]) + b"boardpass")
    wait(lambda: "owner" in air.status and air.status["owner"].access_point == "BoardNet")
    guest.join(b"BoardNet", b"boardpass")
    assert guest.read(JOIN)[1][:6] == own and owner.read(STATION) == (1, guest.mac + struct.pack("b", -50))
    guest.send(FRAME, 0, own + guest.mac + b"\x12\x34hello")
    assert owner.read(FRAME)[1] == own + guest.mac + b"\x12\x34hello"
    owner.send(FRAME, 1, b"\xff" * 6 + own + b"\x12\x34all")
    assert guest.read(FRAME)[1].endswith(b"all")
    owner.send(STATION, 0, guest.mac)
    assert guest.read(LEAVE)[0] == 8
    owner.send(AP, 0)
    wait(lambda: not air.networks)
    owner.radio.close(), guest.radio.close()


def test_flow(air):
    """No more frames are on their way than the board has buffers, and a restart begins again."""
    board = Board(air, "slow", buffers=3)
    wait(lambda: board.radio.buffers == 3)
    for number in range(300):
        air.loop.call(board.radio.send, FRAME, 0, bytes([number & 0xFF]) * 60)
    wait(lambda: len(board.radio.queue) == 200)
    assert board.radio.flying == 3
    assert [board.read(FRAME)[1][0] for _ in range(30)] == list(range(30))
    air.loop.call(board.radio.send, HCI, 0, b"never lost")
    board.read(HCI)
    board.start, board.bytes, board.taken, board.arrived = 9, b"", 0, []
    board.sock.setblocking(False)
    try:
        while board.sock.recv(65536):
            pass
    except BlockingIOError:
        board.sock.settimeout(5)
    board.send(HELLO, 0, bytes([10]))
    wait(lambda: board.radio.buffers == 10)
    air.loop.call(board.radio.send, FRAME, 0, b"new")
    assert board.read(FRAME)[1] == b"new"
    board.radio.close()


def test_buses(air):
    """I2C waits for its answer. SPI brings the levels of the pins along, and waits only when a chip has something to say."""
    calls = []
    air.i2c = lambda *transfer: calls.append(transfer) or (b"\1\2" if transfer[3] == 0x3C else None)
    air.spi = lambda *transfer: calls.append(transfer) or b"\x01\xfe"
    air.spi_readers = lambda uid: (1 << 5 | 1 << 33, uid != "bus")
    board = Board(air, "bus")
    assert board.read(SPI) == (1, struct.pack("<QB", 1 << 5 | 1 << 33, False)), "the pins that select a chip with an answer"
    board.send(I2C, 0, struct.pack("<bbHH", 21, 22, 0x3C, 2) + b"\x10")
    assert board.read(I2C) == (0, b"\1\2")
    board.send(I2C, 0, struct.pack("<bbHH", 21, 22, 0x50, 0))
    assert board.read(I2C) == (1, b"")
    board.send(SPI, 3, struct.pack("<bbHQ", 18, 23, 1, 0) + b"\x2a" + struct.pack("<bbHQ", 18, 23, 2, 1 << 33) + b"\1\2")
    wait(lambda: len(calls) == 3)
    assert calls == [("bus", 21, 22, 0x3C, b"\x10", 2), ("bus", 21, 22, 0x50, b"", 0),
                     ("bus", True, [(18, 23, 0, b"\x2a"), (18, 23, 1 << 33, b"\1\2")], None)]
    board.send(SPI, 0x80, struct.pack("<bbHQ", 18, 23, 1, 0) + b"\xff" + b"\x13")
    assert board.read(SPI) == (0, b"\x01\xfe") and calls[-1] == ("bus", False, [(18, 23, 0, b"\xff")], 19)
    board.radio.close()


class Ble(Board):
    """A board whose Bluetooth host is this test."""

    def __init__(self, air, uid):
        super().__init__(air, uid)
        self.send(BLUETOOTH, 1, self.radio.bluetooth_mac)

    def command(self, code, data=b"", answers=True):
        self.send(HCI, 0, b"\1" + struct.pack("<HB", code, len(data)) + data)
        if answers:
            return self.read(HCI, lambda _, event: event[:2] == b"\4\x0e" and event[4:6] == code.to_bytes(2, "little"))[1][6:]

    def event(self, code, meta=None):
        return self.read(HCI, lambda _, event: event[0] == 4 and event[1] == code and (meta is None or event[3] == meta))[1][3:]

    def advertise(self, data, answer=b""):
        self.command(0x2008, bytes([len(data)]) + data.ljust(31, b"\0"))
        self.command(0x2009, bytes([len(answer)]) + answer.ljust(31, b"\0"))
        self.command(0x2006, struct.pack("<HHBBB", 160, 160, 0, 0, 0) + b"\0" * 6 + b"\7\0")
        self.command(0x200A, b"\1")

    def attribute(self, handle):
        """The next request of the other side's GATT client."""
        _, packet = self.read(HCI, lambda _, packet: packet[0] == 2)
        assert int.from_bytes(packet[1:3], "little") & 0xFFF == handle
        return packet[9:]

    def reply(self, handle, data):
        self.send(HCI, 0, b"\2" + struct.pack("<HHHH", handle, len(data) + 4, len(data), 4) + data)
        self.event(0x13)


def test_bluetooth(air):
    """Two boards find each other, connect, talk and encrypt. Then a phone reads, writes and listens."""
    server, client = Ble(air, "server"), Ble(air, "client")
    assert server.command(0x0C03) == b"\0" and server.command(0x1009) == b"\0" + server.radio.bluetooth_mac[::-1]
    assert server.command(0x2002) == b"\0\xfb\0\x0a" and len(server.command(0x1002)) == 65
    server.advertise(b"\2\1\6\3\3\x0f\x18", b"\x08\x09Kitchen")
    client.command(0x200B, b"\1" + b"\0" * 6)
    client.command(0x200C, b"\1\1")
    report = client.event(0x3E, 2)
    assert report[2:10] == b"\0\0" + server.radio.bluetooth_mac[::-1] and advertised(report[11:-1])[3] == b"\x0f\x18"
    assert client.event(0x3E, 2)[2] == 4, "the answer to an active scan"
    client.command(0x200D, struct.pack("<HHBB", 96, 48, 0, 0) + server.radio.bluetooth_mac[::-1] + b"\0"
                   + struct.pack("<HHHHHH", 24, 40, 0, 400, 0, 0), answers=False)
    assert client.event(0x0F)[0] == 0
    here, there = (int.from_bytes(side.event(0x3E, 1)[2:4], "little") for side in (client, server))
    client.send(HCI, 0, b"\2" + struct.pack("<HH", here, 5) + b"hello")
    assert server.read(HCI, lambda _, packet: packet[0] == 2)[1] == b"\2" + struct.pack("<HH", there | 0x2000, 5) + b"hello"
    key = bytes(range(16))
    client.command(0x2019, struct.pack("<H", here) + b"\0" * 10 + key, answers=False)
    server.event(0x3E, 5)
    server.command(0x201A, struct.pack("<H", there) + key)
    assert client.event(8)[3] == server.event(8)[3] == 1
    client.command(0x0406, struct.pack("<HB", here, 0x13), answers=False)
    assert client.event(5)[3] == 0x16 and server.event(5)[3] == 0x13

    part = create_part("ble-phone", "phone")
    part.on_attached(type("Engine", (), {"air": air}))
    air.sync([part], {"server": "ESP32-S3", "client": "ESP32-C3", "unused": "ESP32"})
    around = lambda: [detail for _, detail, address in part.nearby() if not address]
    wait(lambda: around() == ["On, not connected", "Searching for a device", "Bluetooth is off"])
    server.command(0x200A, b"\1")
    wait(lambda: part.view.found)
    # The two boards connect, and the phone names both ends of it.
    client.command(0x200C, b"\0\0")
    client.command(0x200D, struct.pack("<HHBB", 96, 48, 0, 0) + server.radio.bluetooth_mac[::-1] + b"\0"
                   + struct.pack("<HHHHHH", 24, 40, 0, 400, 0, 0), answers=False)
    here = int.from_bytes(client.event(0x3E, 1)[2:4], "little")
    server.event(0x3E, 1)
    wait(lambda: around() == ["Connected to ESP32-C3", "Connected to ESP32-S3", "Bluetooth is off"])
    server.command(0x200A, b"\1")  # it takes another connection, and says so beside the one that it has
    wait(lambda: part.view.found)
    assert part.nearby()[0][:2] == ("Kitchen", "ESP32-S3 · Connected to ESP32-C3")
    client.command(0x0406, struct.pack("<HB", here, 0x13), answers=False)
    server.event(5)
    wait(lambda: around() == ["On, not connected", "Bluetooth is off"])
    (name, detail, address), *silent = part.nearby()
    assert (name, len(address)) == ("Kitchen", 17) and detail.startswith("ESP32-S3 · ") and part.view.state == "scanning", detail
    assert [device[0] for device in silent] == ["ESP32-C3", "ESP32"]
    server.command(0x200A, b"\0")
    wait(lambda: not part.view.found)  # it went silent
    server.command(0x200A, b"\1")
    wait(lambda: part.view.found)
    part.ask("open", address)
    handle = int.from_bytes(server.event(0x3E, 1)[2:4], "little")
    assert server.attribute(handle)[0] == 2
    server.reply(handle, b"\3\x17\0")
    assert server.attribute(handle) == b"\x10\1\0\xff\xff\0\x28"
    server.reply(handle, b"\x11\x06\x10\0\xff\xff\x0f\x18")  # the Battery service, from 0x10 on
    assert server.attribute(handle)[0] == 8
    server.reply(handle, b"\x09\x07\x11\0\x1a\x12\0\x19\x2a")  # its level, to read, write and listen to
    assert server.attribute(handle)[0] == 8
    server.reply(handle, b"\1\x08\x13\0\x0a")
    assert server.attribute(handle)[0] == 4
    server.reply(handle, b"\5\1\x13\0\2\x29")
    wait(lambda: part.view.characteristics and not part.view.message)
    level = part.view.characteristics[0]
    assert (level.uuid, level.handle, level.switch) == ("0x2A19", 0x12, 0x13)
    part.ask("read", 0x12)
    assert server.attribute(handle) == b"\x0a\x12\0"
    server.reply(handle, b"\x0b\x39")
    wait(lambda: part.view.characteristics[0].value == b"9")
    part.ask("write", 0x12, b"on")
    assert server.attribute(handle) == b"\x12\x12\0on"
    server.reply(handle, b"\1\x12\x12\0\3")
    wait(lambda: "cannot be written" in part.view.message)
    part.ask("listen_to", 0x12, True)
    assert server.attribute(handle) == b"\x12\x13\0\1\0"
    server.reply(handle, b"\x13")
    server.reply(handle, b"\x1b\x12\0\x40")
    wait(lambda: part.view.characteristics[0].value == b"\x40" and part.view.characteristics[0].listening)
    server.radio.reset()
    wait(lambda: part.view.state == "scanning" and "ended" in part.view.message)
    air.sync([], {})
    wait(lambda: not any(isinstance(device, Phone) for device in air.ether.devices))
    client.radio.close(), server.radio.close()


def test_router_part():
    """A router says what is wrong with its settings, and is off until that is right."""
    router = create_part("wifi-router", "r")
    home = lan.Lan("192.168.1.10", "192.168.1.1", 24, "wlan0")
    for found, address in ((home, "192.168.1.1"), (None, "10.10.0.1")):
        with patch.object(lan, "current", lambda: found):
            assert router.router() == Router("r", "Simulator", "12345678", address=address, lan=found)
    router.set_prop("same_network", False)
    assert router.router() == Router("r", "Simulator", "12345678")
    for name, value in (("password", "short"), ("ssid", ""), ("address", "8.8.8.8"), ("address", "10.10.0")):
        before = router.props[name]
        router.set_prop(name, value)
        assert router.problem and router.router() is None, (name, value)
        router.set_prop(name, before)
    router.set_prop("password", "")
    assert router.router().password == ""
    router.set_prop("on", False)
    assert router.router() is None and not router.problem


def main() -> int:
    failed = 0
    Air.LOOK_SECONDS = 3600  # test_wifi looks when it wants to
    for test in (test_numbers, test_router_part, test_wifi, test_real_network, test_access_point, test_flow, test_buses, test_bluetooth):
        air = Air() if test.__code__.co_argcount else None
        try:
            test(*filter(None, (air,)))
            print("ok  ", test.__name__)
        except Exception as problem:
            failed += 1
            import traceback
            traceback.print_exc()
            print("FAIL", test.__name__, repr(problem))
        finally:
            if air is not None:
                air.close()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
