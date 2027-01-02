"""The radio of the emulated ESP32 boards: the WiFi networks and Bluetooth devices that they find around them.

The emulator has no radio. esp32_link/link.c takes its place in each sketch that this app compiles, and its messages
arrive here as frames of the emulator's network device. Every number of the messages is the same there. What a sketch
sends on I2C and SPI comes the same way and goes on to the parts."""

from __future__ import annotations

import re
import socket
import struct
import threading
import time
import zlib
from collections import deque
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from sim import camera
from sim.bluetooth import Ether, Phone
from sim.lan import OPEN, Gate, Lan
from sim.network import Host, Loop

ACK, HELLO, FRAME, SCAN, JOIN, LEAVE, AP, STATION, SIGNAL, HCI, BLUETOOTH, I2C, SPI, CONTACTS = range(14)
HEADER = b"\2SIM\0\2\2SIM\0\1\x88\xb5"
SOURCE = Path(__file__).resolve().parents[1] / "esp32_link" / "link.c"
NOT_FOUND, REFUSED, LOST, LEFT = 201, 202, 200, 8  # the reasons of ESP-IDF for a WiFi network that is gone


@cache
def sources(has_camera: bool = False) -> str:
    """What goes into each sketch: link.c, and behind it camera.c for a board with a camera."""
    return "".join(path.read_text(encoding="utf-8") for path in (SOURCE, SOURCE.with_name("camera.c"))[:1 + has_camera])


@cache
def linker_options(micropython: bool = False, has_camera: bool = False) -> str:
    """The linker options that send each radio function to its __wrap_ version in link.c, and those that MicroPython's
    firmware calls to the ones in micropython.c."""
    text = sources(has_camera)
    if micropython:
        text += SOURCE.with_name("micropython.c").read_text(encoding="utf-8")
    names = set(re.findall(r"\b__wrap_([a-zA-Z]\w*)\s*\(", text)) - {"esp_wifi_get_", "esp_wifi_set_", "esp_wifi_"}
    names |= {f"esp_wifi_{name}" for name in re.findall(r"^ACCEPT\((\w+)", text, re.M)}
    names |= {name for pair in re.findall(r"^SPI_NUMBER\((\w+), (\w+)", text, re.M) for name in pair}
    names |= {f"esp_wifi_{verb}_{name}" for name in re.findall(r"^KEEP\((\w+)", text, re.M) for verb in ("get", "set")}
    return "-Wl," + ",".join(f"--wrap={name}" for name in sorted(names))


def board_mac(uid: str) -> bytes:
    """The address of a board, always the same one. Its access point, Bluetooth and Ethernet have the next three."""
    return b"\x24\x0a\xc4" + (zlib.crc32(uid.encode()) & 0xFFFFFC).to_bytes(3, "big")


def mac_text(mac: bytes) -> str:
    return mac.hex(":").upper()


@dataclass(frozen=True)
class Router:
    """A WiFi router as its part on the map describes it."""
    uid: str
    ssid: str
    password: str = ""
    channel: int = 6
    signal: int = -50
    internet: bool = True
    address: str = "10.10.0.1"
    hidden: bool = False
    lan: Lan | None = None  # the real network, when the boards are to be in the one of this computer


@dataclass(frozen=True)
class Status:
    """What a board does with its radio."""
    network: str = ""  # the one that it joined
    router: str = ""  # the part on the map that makes it, or the board
    address: str = ""  # where this computer reaches it
    access_point: str = ""  # its own network
    bluetooth: bool = False
    page: int = 0  # the port at which a web server answers there
    peers: tuple = ()  # the boards and phones that it is connected to by Bluetooth
    searching: bool = False  # for a Bluetooth device
    camera: bool = False  # whether its sketch has the camera on


class Network:
    """One WiFi network: a router's, or the access point of a board (its ``owner``)."""

    def __init__(self, air: "Air", router: Router, owner: "Radio | None" = None, limit: int = 32):
        self.air, self.router, self.owner, self.limit = air, router, owner, limit
        self.bssid = owner.ap_mac if owner else b"\x02\x57\x46" + (zlib.crc32(router.uid.encode()) & 0xFFFFFF).to_bytes(3, "big")
        self.stations = []  # Radio
        self.host = None if owner else Host(air.loop, router.address, self.bssid, self.from_host, router=True,
                                            internet=router.internet, busy=self.busy,
                                            learned=air.publish, lan=router.lan)
        if self.host and router.lan:
            for radio in air.radios.values():
                self.host.prepare(radio.mac)

    def record(self) -> bytes:
        name = self.router.ssid.encode()[:32]
        return self.bssid + struct.pack("bBBB", self.router.signal, self.router.channel, 3 if self.router.password else 0,
                                        len(name)) + name.ljust(32, b"\0")

    def forward(self, frame: bytes, sender=None) -> None:
        """Bring a frame to its place: a station, the board that is the access point, or this computer."""
        target = frame[:6]
        everyone = target[0] & 1
        for station in self.stations:
            if station is not sender and (everyone or target == station.mac):
                station.send(FRAME, 0, frame)
        if self.owner not in (None, sender) and (everyone or target == self.bssid):
            self.owner.send(FRAME, 1, frame)
        if sender is self.owner is not None and self.host is None and frame[12:14] == b"\x08\x06":
            self._meet_owner(frame[28:32])
        if self.host is not None and sender is not None and (everyone or target == self.host.mac):
            self.host.frame(frame)

    def _meet_owner(self, address: bytes) -> None:
        """This computer joins the access point of a board as one more station, so that it can open its web pages."""
        if address != b"\0" * 4:
            mine = socket.inet_ntoa(address[:3] + bytes([250 if address[3] != 250 else 249]))
            self.host = Host(self.air.loop, mine, b"\2SIM\0\3", self.from_host, busy=self.busy, learned=self.air.publish)
            self.host.learn(address, self.bssid)

    def from_host(self, frame: bytes) -> None:
        self.forward(frame)

    def busy(self, address: bytes) -> bool:
        """Whether a board still has frames to take, as while it is paused."""
        mac = self.host.known.get(address)
        return any(radio.queue or radio.flying for radio in (*self.stations, *([self.owner] if self.owner else []))
                   if mac in (radio.mac, radio.ap_mac))

    def join(self, radio: "Radio") -> None:
        self.stations.append(radio)
        radio.network = self
        number = len(self.stations)
        radio.send(JOIN, number, self.record())
        if self.owner:
            self.owner.send(STATION, number, radio.mac + struct.pack("b", self.router.signal))

    def leave(self, radio: "Radio", reason: int = 0) -> None:
        """A station goes. With a reason, it did not ask to."""
        if radio in self.stations:
            self.stations.remove(radio)
            radio.network = None
            if self.host:
                self.host.forget(radio.mac)
            if reason:
                radio.send(LEAVE, reason)
            if self.owner:
                self.owner.send(STATION, 0, radio.mac)

    def close(self) -> None:
        for station in list(self.stations):
            self.leave(station, LOST)
        if self.host:
            self.host.close()


class Radio:
    """The radio of one board: its connection to the emulator, and what it takes part in."""

    def __init__(self, air: "Air", uid: str):
        self.air, self.uid = air, uid
        self.mac = board_mac(uid)
        self.ap_mac, self.bluetooth_mac = (self.mac[:5] + bytes([self.mac[5] + more]) for more in (1, 2))
        self.network = self.access_point = self.device = None
        self.queue, self.flying, self.buffers, self.sent, self._start = deque(), 0, 0, 0, 0
        self._text = b""  # the start of a long text for an I2C part
        self.joined = b""  # which pins of the board a key joins
        self.camera = camera.Camera(uid, air.camera_pins(uid), air.take)
        self._arrived, self._leaving, self._sock = bytearray(), bytearray(), None
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(1)
        self._server.setblocking(False)
        self._joining = 0
        port = self._server.getsockname()[1]
        self.options = ["-nic", f"socket,connect=127.0.0.1:{port},model=open_eth,mac={self.mac.hex(':')}"]
        air.loop.call(air.loop.watch, self._server, self._accept)

    def _accept(self) -> None:
        self._sock, _ = self._server.accept()
        self._sock.setblocking(False)
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.air.loop.drop(self._server)
        self.air.loop.watch(self._sock, self._read)

    def close(self) -> None:
        """The emulator ends. Callable from any thread."""
        self.air.loop.call(self._close)

    def _close(self) -> None:
        self.forget()
        if self.air.radios.get(self.uid) is self:
            del self.air.radios[self.uid]
        for sock in (self._server, self._sock):
            if sock is not None:
                self.air.loop.drop(sock)
        self.air.publish()

    def reset(self) -> None:
        self.air.loop.call(self.forget)

    def forget(self) -> None:
        """The board starts from the beginning, so everything it took part in ends."""
        self.queue.clear()
        self.flying = self.buffers = self.sent = 0
        self._text = b""
        self._joining += 1
        self.camera.off()
        if self.network:
            self.network.leave(self)
        self._stop_access_point()
        if self.device:
            self.device.close()
            self.device = None
        self.air.publish()

    def _stop_access_point(self) -> None:
        if network := self.access_point:
            self.access_point = None
            self.air.networks.remove(network)
            network.close()

    def _read(self) -> None:
        try:
            data = self._sock.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._close()
            return
        self._arrived += data
        while len(self._arrived) >= 4 and len(self._arrived) >= 4 + (size := int.from_bytes(self._arrived[:4], "big")):
            frame = bytes(self._arrived[4:4 + size])
            del self._arrived[:4 + size]
            if frame[12:14] == HEADER[12:] and size >= 22:
                kind, argument, length, taken, start = struct.unpack("<BBHBH", frame[14:21])
                if kind == HELLO:
                    self.forget()
                    self.buffers, self._start = frame[22], start
                    self.send(SPI, 1, struct.pack("<QB", *self.air.spi_readers(self.uid)))
                    self.send(CONTACTS, 0, self.joined)
                    self.air.publish()
                self.flying = (self.sent - taken) & 0xFF
                self._message(kind, argument, frame[22:22 + length])
                self._pump()

    def send(self, kind: int, argument: int = 0, data: bytes = b"") -> None:
        if self.buffers and (kind != FRAME or len(self.queue) < 200):  # a full radio loses frames, as a real one does
            self.queue.append(HEADER + struct.pack("<BBHBH", kind, argument, len(data), 0, self._start) + data)
            self._pump()

    def _pump(self) -> None:
        while self.queue and self.flying < self.buffers:
            frame = self.queue.popleft()
            self.sent += 1
            self.flying += 1
            self._leaving += (len(frame) + 1).to_bytes(4, "big") + frame[:21] + bytes([self.sent & 0xFF]) + frame[21:]
        if self._leaving and self._sock is not None:
            try:
                del self._leaving[:self._sock.send(self._leaving)]
            except BlockingIOError:
                pass
            except OSError:
                self._leaving.clear()
            self.air.loop.watch(self._sock, self._read, self._pump if self._leaving else None)

    def _message(self, kind: int, argument: int, data: bytes) -> None:
        if kind == FRAME:
            if network := self.access_point if argument else self.network:
                network.forward(data, self)
        elif kind == HCI:
            if self.device:
                self.device.command(data)
        elif kind == I2C and argument:  # more of the same follows
            self._text += data[6:]
        elif kind == I2C:
            sda, scl, address, wanted = struct.unpack("<bbHH", data[:6])
            text, self._text = self._text + data[6:], b""
            if address == camera.ADDRESS:
                was, answer = self.camera.on, self.camera.transfer(text, wanted)
                if self.camera.on != was:
                    self.air.publish()
            else:
                answer = self.air.i2c(self.uid, sda, scl, address, text, wanted)
            self.send(I2C, answer is None, answer or b"")
        elif kind == SPI:
            miso, runs, at = None, [], 0
            if argument & 0x80:  # it waits for the answers to the last run
                miso, data = data[-1], data[:-1]
            while at < len(data):
                sck, mosi, length, levels = struct.unpack_from("<bbHQ", data, at)
                runs.append((sck, mosi, levels, data[at + 12:at + 12 + length]))
                at += 12 + length
            answer = self.air.spi(self.uid, argument & 3 > 1, runs, miso)
            if miso is not None:
                self.send(SPI, 0, answer or b"")
        elif kind == SCAN:
            name = data[3:3 + data[2]].decode("utf-8", "replace")
            self.air.loop.later(.12 if data[0] else 1.2, self._scanned, data[0], data[1], name, self._joining)
        elif kind == JOIN:
            self._joining += 1
            if self.network:
                self.network.leave(self)
            name_end = 14 + data[13]
            self.mac = data[:6]
            self.air.loop.later(.25, self._join, data[7:13] if data[6] else None, data[14:name_end].decode("utf-8", "replace"),
                                data[name_end + 1:name_end + 1 + data[name_end]].decode("utf-8", "replace"), self._joining)
        elif kind == LEAVE:
            self._joining += 1
            if self.network:
                self.network.leave(self)
                self.air.publish()
        elif kind == AP:
            self._stop_access_point()
            if argument:
                self.ap_mac, (channel, hidden, limit, size) = data[:6], data[6:10]
                name, word = data[10:10 + size], data[11 + size:11 + size + data[10 + size]]
                self.access_point = Network(self.air, Router(self.uid, name.decode("utf-8", "replace"),
                                                             word.decode("utf-8", "replace"), channel, hidden=bool(hidden)),
                                            self, limit or 4)
                self.air.networks.append(self.access_point)
            self.air.publish()
        elif kind == STATION and self.access_point:
            for station in [one for one in self.access_point.stations if not data or one.mac == data]:
                self.access_point.leave(station, LEFT)
        elif kind == BLUETOOTH:
            if self.device:
                self.device.close()
                self.device = None
            if argument:
                self.device = self.air.ether.controller(data, lambda packet: self.send(HCI, 0, packet), self.uid)
            self.air.publish()

    def around(self) -> tuple:
        """What its Bluetooth does with others: whom it is connected to, and whether it looks for somebody."""
        if (device := self.device) is None:
            return (), False
        return tuple(link.other(device)[0].uid for link in device.links.values()), bool(device.scanning or device.wanted)

    def _around(self) -> list[Network]:
        return [network for network in self.air.networks if network.owner is not self and network.router.signal > -95]

    def _scanned(self, channel, hidden, name, joining) -> None:
        found = [network for network in self._around() if channel in (0, network.router.channel)
                 and name in ("", network.router.ssid) and (hidden or name or not network.router.hidden)]
        found.sort(key=lambda network: -network.router.signal)
        self.send(SCAN, min(len(found), 24), b"".join(network.record() for network in found[:24]))

    def _join(self, bssid, name, password, joining) -> None:
        if joining != self._joining:
            return
        found = [network for network in self._around() if network.router.ssid == name and bssid in (None, network.bssid)
                 and not (password and not network.router.password)]  # with a password, a chip takes no open network
        if not found:
            self.send(LEAVE, NOT_FOUND)
        elif (best := max(found, key=lambda network: network.router.signal)).router.password != password:
            self.send(LEAVE, REFUSED)
        elif len(best.stations) >= best.limit:
            self.send(LEAVE, 5)  # too many stations
        else:
            best.join(self)
        self.air.publish()


class Air:
    """Everything that the boards of one circuit reach by radio. ``status`` is for any thread to read."""

    LOOK_SECONDS = 2  # between two looks for the servers of the sketches
    PORTS = 80, 81, 443, 8080  # where one looks, beside the ports that a sketch names

    def __init__(self, i2c=lambda *transfer: None, spi=lambda *transfer: None, spi_readers=lambda uid: (0, False),
                 camera_pins=lambda uid: None, take=None):
        self.i2c, self.spi = i2c, spi  # the buses of the boards, which the engine carries to the parts
        self.spi_readers = spi_readers  # tells which pins of a board select a chip with an answer
        self.camera_pins, self.take = camera_pins, take  # where a board has its camera, and what takes its pictures
        self.loop = Loop()
        self.radios, self.networks = {}, []
        self.ether = Ether(self.loop, self.publish)
        self.phones = {}  # part: Phone
        self.boards = {}  # board: its name, for each board with Bluetooth on the map
        self.status = {}  # board: Status, for each one whose sketch uses the radio
        self._routers = ()
        self._doors = {}  # (board, port): a socket of this computer that leads to it
        self.ports = {}  # board: the ports that its sketch names
        self._served = {}  # board: its ports with a server
        self.gate = Gate(lambda: self.loop.call(self._open_ports))
        self._entries = {}  # (address, port): the socket at which the network reaches a board, or None while it is made
        self.loop.call(self.loop.later, self.LOOK_SECONDS, self._look_for_pages)

    def radio(self, uid: str) -> Radio:
        """A radio for a board whose emulator is about to start."""
        radio = Radio(self, uid)
        self.loop.call(self._arrive, uid, radio)
        return radio

    def _arrive(self, uid, radio) -> None:
        self.radios[uid] = radio
        for network in self.networks:
            if network.owner is None:
                network.host.prepare(radio.mac)  # so that it is there when the board asks

    def join(self, uid, groups) -> bool:
        """Tell a board which of its pins a key or a switch joins now, each as (their bits, the level they rest at). Its answer
        is whether the sketch listens, because an image that this app did not build knows nothing of it."""
        if (radio := self.radios.get(uid)) is None:
            return False
        if (joined := b"".join(struct.pack("<QB", *group) for group in groups)) != radio.joined:
            radio.joined = joined
            self.loop.call(radio.send, CONTACTS, 0, joined)
        return self.listens(uid)

    def listens(self, uid) -> bool:
        """Whether the sketch of a board takes part in that."""
        return (radio := self.radios.get(uid)) is not None and radio.buffers > 0

    def sync(self, parts, boards) -> None:
        """Take the routers, the phones and the boards of the circuit. It costs nothing when none of them changed."""
        self.boards = boards
        self.set_routers(router for part in parts if part.KIND == "wifi-router" and (router := part.router()))
        self.set_phones([part.id for part in parts if part.KIND == "ble-phone"])

    def set_routers(self, routers) -> None:
        if (routers := tuple(routers)) != self._routers:
            self._routers = routers
            self.loop.call(self._place, routers)

    def set_phones(self, uids) -> None:
        for uid in [uid for uid in self.phones if uid not in uids]:
            self.loop.call(self.phones.pop(uid).close)
        for uid in uids:
            if uid not in self.phones:
                self.phones[uid] = phone = Phone(self.ether, uid)
                self.loop.call(phone.start)

    def _place(self, routers) -> None:
        wanted = {router.uid: router for router in routers}
        for network in [network for network in self.networks if network.owner is None]:
            new = wanted.get(network.router.uid)
            if new is not None:
                same = Router(**{**vars(new), "signal": network.router.signal, "internet": network.router.internet})
                if same == network.router and new.signal > -95:
                    network.router, network.host.internet = new, new.internet
                    for station in network.stations:
                        station.send(SIGNAL, new.signal & 0xFF)
                    del wanted[new.uid]
                    continue
            self.networks.remove(network)
            network.close()
        for router in wanted.values():
            self.networks.append(Network(self, router))
        self.publish()

    def publish(self) -> None:
        self.status = {uid: Status(*((radio.network.router.ssid, radio.network.router.uid) if radio.network else ("", "")),
                                   self._address(radio) or "",
                                   radio.access_point.router.ssid if radio.access_point else "",
                                   radio.device is not None, self._page_of(uid, radio),
                                   *radio.around(), camera=radio.camera.on)
                       for uid, radio in self.radios.items() if radio.buffers}
        self._open_ports()

    def _page_of(self, uid, radio) -> int:
        served = self._served.get(uid, ())
        return next((port for port in (80, *self.ports.get(uid, ()), 8080) if port in served), 0) if self._place_of(radio) else 0

    def _place_of(self, radio) -> tuple | None:
        """Where this computer reaches a board: its host in the board's network, and the board's address."""
        return next(self._places_of(radio), None)

    @staticmethod
    def _places_of(radio):
        for network, mac in ((radio.network, radio.mac), (radio.access_point, radio.ap_mac)) if radio else ():
            if network and network.host:
                for address, owner in network.host.known.items():
                    if owner == mac:
                        yield network.host, address

    def _address(self, radio) -> str | None:
        """The address at which this computer reaches a board."""
        return socket.inet_ntoa(place[1]) if (place := self._place_of(radio)) else None

    def _look_for_pages(self) -> None:
        """Learn which boards have a server, so that nobody is sent to a page that is not there."""
        def heard(uid, port, served):
            known = self._served.setdefault(uid, set())
            if served != (port in known):
                (known.add if served else known.discard)(port)
                self.publish()

        for uid, radio in self.radios.items():
            if (place := self._place_of(radio)) and not place[0].busy(place[1]):
                for port in dict.fromkeys((*self.PORTS, *self.ports.get(uid, ()))):
                    place[0].knock(place[1], port, lambda served, uid=uid, port=port: heard(uid, port, served))
        self.loop.later(self.LOOK_SECONDS, self._look_for_pages)

    # ── the real network ─────────────────────────────────────────────────────
    def _open_ports(self) -> None:
        """While the gate is open, let the devices of the real network reach every server of a board at its own address."""
        places = {}
        for uid, radio in self.radios.items():
            network, place = radio.network, self._place_of(radio)
            if network and network.router.lan and place and place[0] is network.host:
                places[socket.inet_ntoa(place[1])] = uid
        self.gate.want(places)
        ready = self.gate.ready if self.gate.state == OPEN else ()
        wanted = {(address, port): uid for address, uid in places.items() if address in ready for port in self._served.get(uid, ())}
        for key in self._entries.keys() - wanted.keys():
            if (server := self._entries.pop(key)) is not None:
                self.loop.drop(server)
        for key in wanted.keys() - self._entries.keys():
            self._entries[key] = None
            threading.Thread(target=self._make_entry, args=(key, wanted[key]), name="esp-entry", daemon=True).start()

    def _make_entry(self, key, uid) -> None:
        server = None
        for _ in range(8):  # Windows checks a new address for some seconds before anyone may use it
            try:
                server = self.gate.listen(*key)
                server.setblocking(False)
                break
            except OSError:
                time.sleep(.7)
        self.loop.call(self._add_entry, key, uid, server)

    def _add_entry(self, key, uid, server) -> None:
        if server is None:
            self._entries.pop(key, None)
        elif self._entries.get(key, server) is not None:  # nobody waits for it any more
            server.close()
        else:
            self._entries[key] = server
            self.loop.watch(server, lambda: self._enter(server, uid, key[1]))

    def door(self, uid: str, port: int = 80) -> int:
        """A port of 127.0.0.1 that leads to a port of a board, for a browser on this computer."""
        if (uid, port) not in self._doors:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.bind(("127.0.0.1", 0))
            server.listen(16)
            server.setblocking(False)
            self._doors[uid, port] = server
            self.loop.call(self.loop.watch, server, lambda: self._enter(server, uid, port))
        return self._doors[uid, port].getsockname()[1]

    def proxy(self, uid: str) -> int:
        """A port of 127.0.0.1 with a SOCKS proxy that knows one board only, at its own addresses. A browser behind it
        shows the board's page as if it was in the network, with every port that the page asks for."""
        return self.door(uid, 0)

    def _greet(self, sock, uid, heard: bytes = b"", greeted: bool = False) -> None:
        def read():
            nonlocal heard, greeted
            try:
                data = sock.recv(512)
            except BlockingIOError:
                return
            except OSError:
                data = b""
            heard += data
            if not data or heard[0] != 5 or len(heard) > 600:
                self.loop.drop(sock)
                return
            if not greeted and len(heard) >= 2 and len(heard) >= 2 + heard[1]:
                heard, greeted = heard[2 + heard[1]:], True
                sock.send(b"\5\0")
            # The address comes as four numbers or, from Chromium, as the text of it with its length before.
            end = 4 + (4 if len(heard) < 5 or heard[3] == 1 else 1 + heard[4])
            if not greeted or len(heard) < end + 2:
                return
            port = int.from_bytes(heard[end:end + 2], "big")
            try:
                wanted = heard[4:8] if heard[3] == 1 else socket.inet_aton(heard[5:end].decode("ascii"))
            except (OSError, UnicodeError):
                wanted = b""
            radio = self.radios.get(uid)
            places = self._places_of(radio) if heard[1] == 1 else ()
            host = next((host for host, address in places if address == wanted), None)
            sock.send(bytes((5, 0 if host else 4, 0, 1)) + bytes(6))
            self.loop.watch(sock)
            if host:
                host.connect(sock, wanted, port)
            else:
                sock.close()

        self.loop.watch(sock, read)

    def _enter(self, server, uid, port) -> None:
        sock, _ = server.accept()
        sock.setblocking(False)
        if not port:
            self._greet(sock, uid)
        elif place := self._place_of(self.radios.get(uid)):
            place[0].connect(sock, place[1], port)
        else:
            sock.close()

    def close(self) -> None:
        self.gate.close()
        self.loop.close()
        for server in self._doors.values():
            server.close()
