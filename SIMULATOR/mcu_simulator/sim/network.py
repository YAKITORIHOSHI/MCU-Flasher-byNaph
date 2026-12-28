"""The network behind a simulated WiFi router: addresses, names and connections for the boards, over this computer's own.

A board runs a real TCP/IP stack and sends whole Ethernet frames. Host() is the other end of them. It answers ARP, DHCP
and DNS, and carries each TCP connection and UDP conversation over an ordinary socket, so no rights are needed on any
system. Everything here runs on the one thread of Loop."""

from __future__ import annotations

import heapq
import ipaddress
import itertools
import os
import selectors
import socket
import struct
import threading
import time
from collections import deque

from sim.lan import find_free

ARP, IPV4 = b"\x08\x06", b"\x08\x00"
BROADCAST = b"\xff" * 6
FIN, SYN, RST, PSH, ACK = 1, 2, 4, 8, 16
SEGMENT = 1460
HOLD = 65535  # bytes that wait on one side of a connection at most


class Loop:
    """One thread that waits for sockets and timers. Everything that touches the network happens on it."""

    def __init__(self):
        self._selector = selectors.DefaultSelector()
        self._timers, self._order = [], itertools.count()
        self._tasks = deque()
        self._wake, self._woken = socket.socketpair()
        for end in (self._wake, self._woken):
            end.setblocking(False)
        self.watch(self._woken, self._run_tasks)
        self._open = True
        self._thread = threading.Thread(target=self._run, name="esp-network", daemon=True)
        self._thread.start()

    def call(self, function, *arguments) -> None:
        """Run something on this thread, from any other one."""
        self._tasks.append((function, arguments))
        try:
            self._wake.send(b"\0")
        except OSError:
            pass  # it is awake already, or closing

    def later(self, seconds, function, *arguments) -> None:
        heapq.heappush(self._timers, (time.monotonic() + seconds, next(self._order), function, arguments))

    def watch(self, sock, read=None, write=None) -> None:
        events = (selectors.EVENT_READ if read else 0) | (selectors.EVENT_WRITE if write else 0)
        try:
            known = sock.fileno() >= 0 and self._selector.get_map().get(sock)
            if not events or sock.fileno() < 0:
                if known:
                    self._selector.unregister(sock)
            elif known:
                self._selector.modify(sock, events, (read, write))
            else:
                self._selector.register(sock, events, (read, write))
        except (KeyError, ValueError, OSError):
            pass

    def drop(self, sock) -> None:
        self.watch(sock)
        sock.close()

    def _run_tasks(self) -> None:
        try:
            while self._woken.recv(4096):
                pass
        except OSError:
            pass
        while self._tasks:
            function, arguments = self._tasks.popleft()
            self._guard(function, *arguments)

    @staticmethod
    def _guard(function, *arguments) -> None:
        try:
            function(*arguments)
        except Exception:  # one bad packet must never end the network of every board
            import traceback
            traceback.print_exc()

    def _run(self) -> None:
        while self._open:
            wait = max(0, self._timers[0][0] - time.monotonic()) if self._timers else None
            for key, events in self._selector.select(wait):
                read, write = key.data
                if events & selectors.EVENT_READ and read:
                    self._guard(read)
                if events & selectors.EVENT_WRITE and write:
                    self._guard(write)
            while self._timers and self._timers[0][0] <= time.monotonic():
                _, _, function, arguments = heapq.heappop(self._timers)
                self._guard(function, *arguments)
        for key in list(self._selector.get_map().values()):
            key.fileobj.close()
        self._wake.close()
        self._selector.close()

    def close(self) -> None:
        self._open = False
        self.call(int)
        if threading.current_thread() is not self._thread:
            self._thread.join(2)


def checksum(data: bytes) -> int:
    """The Internet checksum: a one's complement sum is the number modulo 65535."""
    return ~(int.from_bytes(data + b"\0" * (len(data) % 2), "big") % 65535) & 0xFFFF


def packet(protocol: int, source: bytes, target: bytes, payload: bytes, *, at: int | None = None) -> bytes:
    """An IPv4 packet. ``at`` is where the payload has a checksum that also covers the addresses."""
    if at is not None:
        covered = source + target + struct.pack("!HH", protocol, len(payload)) + payload
        payload = payload[:at] + struct.pack("!H", checksum(covered) or 0xFFFF) + payload[at + 2:]
    head = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(payload), 0, 0x4000, 64, protocol, 0, source, target)
    return head[:10] + struct.pack("!H", checksum(head)) + head[12:] + payload


def names_answer(query: bytes, addresses) -> bytes | None:
    """The DNS answer to a query, with the IPv4 ``addresses`` of its name. None as ``addresses`` means it failed."""
    code = 2 if addresses is None else 0 if addresses else 3
    end = 12
    while query[end]:
        end += query[end] + 1
    question = query[12:end + 5]
    answers = b"".join(b"\xc0\x0c\0\1\0\1\0\0\0\x3c\0\4" + socket.inet_aton(address) for address in addresses or ())
    return query[:2] + struct.pack("!HHHHH", 0x8180 | code, 1, len(addresses or ()), 0, 0) + question + answers


def asked_name(query: bytes) -> tuple[str, int]:
    """The name and the record type that a DNS query asks for."""
    labels, at = [], 12
    while length := query[at]:
        labels.append(query[at + 1:at + 1 + length].decode("ascii", "replace"))
        at += length + 1
    return ".".join(labels), int.from_bytes(query[at + 1:at + 3], "big")


def _look_up(name: str) -> list[str] | None:
    try:
        return list(dict.fromkeys(row[4][0] for row in socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_STREAM)))
    except socket.gaierror as problem:
        gone = {getattr(socket, "EAI_NONAME", None), getattr(socket, "EAI_NODATA", None), 11001, 11004}
        return [] if problem.errno in gone else None
    except (OSError, UnicodeError):
        return None


class Connection:
    """One TCP connection of a board, and the socket of this computer that carries it."""

    def __init__(self, host: "Host", key, sock, *, opened: bool):
        self.host, self.key, self.sock = host, key, sock  # key: board's address, its port, the other address, its port
        self.sequence = self.sent = self.acknowledged = int.from_bytes(os.urandom(3), "big")
        self.expected = 0  # the next byte from the board
        self.window, self.segment = 0, 536
        self.to_board, self.to_host = bytearray(), bytearray()
        self.state = "asking" if opened else "connecting"  # then "open"
        self.host_done = self.board_done = self.finished = False
        self.told_window, self.tries, self.progress = HOLD, 0, time.monotonic()

    # ---- the board's side

    def reply(self, flags, data=b"", sequence=None) -> None:
        board, board_port, other, other_port = self.key
        self.told_window = max(0, HOLD - len(self.to_host))
        options = b"\2\4" + struct.pack("!H", SEGMENT) if flags & SYN else b""
        head = struct.pack("!HHIIBBHHH", other_port, board_port, (self.sent if sequence is None else sequence) & 0xFFFFFFFF,
                           self.expected & 0xFFFFFFFF if flags & ACK else 0, (20 + len(options)) << 2, flags,
                           self.told_window, 0, 0)
        self.host.send_ip(board, packet(6, other, board, head + options + data, at=16))

    def ask(self) -> None:
        """Open a connection to the board."""
        if self.state == "asking":
            if self.tries > 5:
                self.end()
                return
            self.tries += 1
            self.reply(SYN)
            self.host.loop.later(1, self.ask)

    def segment_in(self, sequence, acknowledged, flags, window, data, options) -> None:
        if flags & RST:
            self.end()
            return
        if flags & SYN:
            at = 0
            while at < len(options) and options[at]:
                size = 1 if options[at] == 1 else max(2, options[at + 1] if at + 1 < len(options) else 2)
                if options[at] == 2 and size == 4:
                    self.segment = min(SEGMENT, int.from_bytes(options[at + 2:at + 4], "big") or 536)
                at += size
            self.window = window
            if self.state == "asking" and flags & ACK:
                self.expected = sequence + 1
                self.sent = self.acknowledged = self.sequence + 1
                self.state = "open"
                self.reply(ACK)
                # A request that is there before the sketch took the connection makes the ESP32's WebServer drop it.
                self.host.loop.later(.03, self.watch)
            elif self.state == "connecting":
                self.expected = sequence + 1
            elif self.state == "open":
                self.reply(SYN | ACK, sequence=self.sequence)  # the board did not hear the first answer
            return
        if self.state != "open":
            return
        if flags & ACK:
            passed = (acknowledged - self.acknowledged) & 0xFFFFFFFF
            if passed <= (self.sent - self.acknowledged) & 0xFFFFFFFF:
                if passed:
                    del self.to_board[:passed]  # a finished end counts as one byte that is not in here
                    self.acknowledged += passed
                    self.progress, self.tries = time.monotonic(), 0
                self.window = window
        if data or flags & FIN:
            if (sequence - self.expected) & 0xFFFFFFFF == 0 and not self.board_done:
                self.expected += len(data)
                self.to_host += data
                if flags & FIN:
                    self.expected += 1
                    self.board_done = True
                self.write()
                if self.key not in self.host.connections:
                    return
            self.reply(ACK)
        self.pump()

    def pump(self) -> None:
        """Send the board what fits in its window."""
        while self.state == "open":
            flying = self.sent - self.acknowledged
            data = bytes(self.to_board[flying:flying + min(self.segment, max(0, self.window - flying))])
            if data:
                self.reply(ACK | PSH, data)
                self.sent += len(data)
                self.wait_for_ack()
                continue
            if self.host_done and not self.finished and flying == len(self.to_board):
                self.reply(ACK | FIN)
                self.finished = True
                self.sent += 1
                self.wait_for_ack()
            break
        self.watch()
        if self.finished and self.board_done and self.sent == self.acknowledged:
            self.end()

    def wait_for_ack(self) -> None:
        self.host.loop.later(1, self.repeat)

    def repeat(self) -> None:
        """Send again what the board never confirmed, after a full second without any progress."""
        waiting = self.sent != self.acknowledged or self.to_board
        if self.host.connections.get(self.key) is not self or not waiting or time.monotonic() - self.progress < .95:
            return
        self.progress = time.monotonic()
        if self.host.busy(self.key[0]):
            self.wait_for_ack()
            return
        self.tries += 1
        if self.tries > 12:
            self.reply(RST | ACK)
            self.end()
            return
        flying = self.sent - self.acknowledged
        data = bytes(self.to_board[:min(self.segment, max(1, self.window))])
        if data:
            self.reply(ACK | PSH, data, sequence=self.acknowledged)
            if not flying:
                self.sent += len(data)
        elif self.finished:
            self.reply(ACK | FIN, sequence=self.acknowledged)
        self.wait_for_ack()

    # ---- this computer's side

    def connected(self) -> None:
        if self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
            self.reply(RST | ACK, sequence=0)
            self.end()
            return
        self.state = "open"
        self.reply(SYN | ACK)
        self.sent = self.acknowledged = self.sequence + 1
        self.watch()

    def watch(self) -> None:
        if self.state == "open":
            self.host.loop.watch(self.sock, self.read if not self.host_done and len(self.to_board) < HOLD else None,
                                 self.write if self.to_host else None)

    def read(self) -> None:
        try:
            data = self.sock.recv(16384)
        except BlockingIOError:
            return
        except OSError:
            self.reply(RST | ACK)
            self.end()
            return
        self.to_board += data
        self.host_done = not data
        self.progress = max(self.progress, time.monotonic() - .5)
        self.pump()

    def write(self) -> None:
        try:
            while self.to_host:
                del self.to_host[:self.sock.send(self.to_host)]
        except BlockingIOError:
            pass
        except OSError:
            self.reply(RST | ACK)
            self.end()
            return
        if not self.to_host and self.board_done:
            try:
                self.sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass
        if self.told_window < SEGMENT and len(self.to_host) < HOLD // 2:
            self.reply(ACK)  # there is room again
        self.watch()

    def end(self) -> None:
        self.host.connections.pop(self.key, None)
        self.state = "closed"
        self.host.loop.drop(self.sock)


class Knock(Connection):
    """Asks whether a board has a server at a port. It hangs up before the sketch hears of a connection."""

    def __init__(self, host: "Host", key, heard):
        super().__init__(host, key, None, opened=True)
        self.heard = heard

    def segment_in(self, sequence, acknowledged, flags, window, data, options) -> None:
        self.end()
        if served := bool(flags & SYN):
            self.reply(RST, sequence=self.sequence + 1)
        self.heard(served)

    def end(self) -> None:
        self.host.connections.pop(self.key, None)
        self.state = "closed"


class Host:
    """The address in a WiFi network that stands for this computer, and for the router with everything behind it.

    With ``lan`` the network is the real one that this computer is in (sim/lan.py). Then the address is the real
    router's, the boards get free addresses beside the real devices, and what they send to those devices arrives there."""

    def __init__(self, loop: Loop, address: str, mac: bytes, send, *, router=False, internet=False, busy=lambda address: False,
                 learned=lambda: None, lan=None):
        self.loop, self.mac, self.send = loop, mac, send  # send(frame) brings one to the boards
        self.address = socket.inet_aton(address)
        self.router, self.internet, self.lan = router, internet, lan
        self.network = lan.network if lan else ipaddress.IPv4Network((self.address, 24), strict=False)
        self._searching = set()  # MACs of boards for which a free address is looked for
        self.busy = busy  # busy(address): whether that board has frames it did not take yet, as while it is paused
        self.learned = learned  # called when a board has a new address
        self.known = {}  # address: MAC, for every board that said something
        self.leases = {}  # MAC: address
        self.connections, self.conversations = {}, {}
        self._waiting = {}  # address: packets that wait for its MAC
        self._ports = itertools.cycle(range(49152, 65536))

    def close(self) -> None:
        for connection in list(self.connections.values()):
            connection.end()
        for key in list(self.conversations):
            self._quiet(key)

    def forget(self, mac: bytes) -> None:
        """A board left the network."""
        gone = {address for address, owner in self.known.items() if owner == mac}
        for connection in [one for key, one in self.connections.items() if key[0] in gone]:
            connection.end()
        for key in [key for key in self.conversations if key[0] in gone]:
            self._quiet(key)
        for address in gone:
            del self.known[address]

    def send_ip(self, target: bytes, data: bytes) -> None:
        if (mac := BROADCAST if target == b"\xff" * 4 else self.known.get(target)) is None:
            self._waiting.setdefault(target, deque(maxlen=8)).append(data)
            self.send(BROADCAST + self.mac + ARP + struct.pack("!HHBBH6s4s6s4s", 1, 0x800, 6, 4, 1, self.mac, self.address,
                                                               b"\0" * 6, target))
            return
        self.send(mac + self.mac + IPV4 + data)

    def frame(self, frame: bytes) -> None:
        kind, source = frame[12:14], frame[6:12]
        if kind == ARP and len(frame) >= 42:
            operation, sender, asked = int.from_bytes(frame[20:22], "big"), frame[28:32], frame[38:42]
            self.learn(sender, source)
            if operation == 1 and (asked == self.address or sender not in (asked, bytes(4)) and self._is_real(asked)):
                self.send(source + self.mac + ARP + struct.pack("!HHBBH6s4s6s4s", 1, 0x800, 6, 4, 2, self.mac, asked,
                                                                source, sender))
        elif kind == IPV4 and len(frame) >= 34:
            size, length = (frame[14] & 15) * 4, int.from_bytes(frame[16:18], "big")
            sender, target, data = frame[26:30], frame[30:34], frame[14 + size:14 + length]
            if int.from_bytes(frame[20:22], "big") & 0x3FFF:
                return  # shortcut: a packet in fragments is dropped, no Arduino library sends one
            self.learn(sender, source)
            if frame[23] == 17 and len(data) >= 8:
                self._udp(source, sender, target, data)
            elif frame[23] == 6 and len(data) >= 20:
                self._tcp(sender, target, data)
            elif frame[23] == 1 and data[:1] == b"\x08" and target == self.address:
                # shortcut: only the router itself answers a ping, others need rights that no app has on Windows
                reply = b"\0\0\0\0" + data[4:]
                self.send_ip(sender, packet(1, self.address, sender, reply[:2] + struct.pack("!H", checksum(reply)) + reply[4:]))

    def learn(self, address: bytes, mac: bytes) -> None:
        if address != b"\0" * 4 and address != self.address:
            if self.known.get(address) != mac:
                self.known[address] = mac
                self.learned()
            for data in self._waiting.pop(address, ()):
                self.send_ip(address, data)

    def _is_real(self, address: bytes) -> bool:
        """Whether an address of this network belongs to the real one: to its router or to a device beside the boards."""
        place = ipaddress.ip_address(address)
        return (self.lan is not None and place in self.network and place not in (self.network[0], self.network[-1])
                and address not in self.known and address not in self.leases.values())

    def _outside(self, target: bytes) -> str | None:
        """Where a packet of a board goes from this computer, or None. Never to services on this computer that only
        it may use: a board of its own could not reach them either."""
        address = ipaddress.ip_address(target)
        if self.router and self._is_real(target):
            return str(address)  # also while the cable to the internet is out
        if (not self.router or not self.internet or address.is_multicast or address.is_unspecified or address.is_loopback
                or address.is_link_local or address in self.network or target[3:] == b"\xff"):
            return None
        return str(address)

    # ---- UDP, with the router's DHCP and DNS

    def _udp(self, mac, sender, target, data) -> None:
        source_port, port = struct.unpack("!HH", data[:4])
        payload = data[8:int.from_bytes(data[4:6], "big")]
        if port == 67 and self.router:
            self._dhcp(mac, payload)
        elif port == 53 and target == self.address and self.router and len(payload) > 16:
            self._name(sender, source_port, payload)
        elif (place := self._outside(target)) is not None:
            key = sender, source_port
            if (sock := self.conversations.pop(key, None)) is None:
                while len(self.conversations) >= 64:
                    self._quiet(next(iter(self.conversations)))
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setblocking(False)
                self.loop.watch(sock, lambda: self._udp_back(key, sock))
            self.conversations[key] = sock  # the one that was quiet the longest stays the first
            try:
                sock.sendto(payload, (place, port))
            except OSError:
                pass  # UDP promises nothing

    def _quiet(self, key) -> None:
        self.loop.drop(self.conversations.pop(key))

    def _udp_back(self, key, sock) -> None:
        try:
            data, (address, port) = sock.recvfrom(65535)
        except OSError:
            return
        self.answer_udp(socket.inet_aton(address), port, *key, data[:1472])

    def answer_udp(self, source, port, target, target_port, data) -> None:
        self.send_ip(target, packet(17, source, target, struct.pack("!HHHH", port, target_port, 8 + len(data), 0) + data, at=6))

    def prepare(self, mac: bytes) -> None:
        """Look for a free address in the real network. It takes a moment, in which a board asks again."""
        if self.lan is None or mac in self.leases or mac in self._searching:
            return
        self._searching.add(mac)
        taken = {socket.inet_ntoa(address) for address in (*self.leases.values(), *self.known)}

        def found(address):
            self._searching.discard(mac)
            if address is None:
                return
            if (place := socket.inet_aton(address)) in self.leases.values():
                self.prepare(mac)  # two boards that looked at the same time
            else:
                self.leases[mac] = place

        threading.Thread(target=lambda: self.loop.call(found, find_free(self.lan, mac, taken)), name="esp-lease", daemon=True).start()

    def lease(self, mac: bytes) -> bytes:
        if mac not in self.leases:
            taken = set(self.leases.values())
            self.leases[mac] = next(place for last in range(100, 250) if (place := self.address[:3] + bytes([last])) not in taken
                                    and place != self.address)
        return self.leases[mac]

    def _dhcp(self, mac, data) -> None:
        options, at = {}, 240
        while at + 1 < len(data) and data[at] != 255:
            if data[at]:
                options[data[at]] = data[at + 2:at + 2 + data[at + 1]]
                at += 1 + data[at + 1]
            at += 1
        kind = options.get(53, b"\0")[0]
        if len(data) < 240 or kind not in (1, 3):
            return
        if self.lan is not None and data[28:34] not in self.leases:
            self.prepare(data[28:34])
            return
        address = self.lease(data[28:34])
        wanted = options.get(50) or data[12:16]
        refused = kind == 3 and wanted != address
        mask = self.network.netmask.packed
        reply = [(53, bytes([2 if kind == 1 else 6 if refused else 5])), (54, self.address)]
        if not refused:
            reply += [(51, struct.pack("!I", 86400)), (1, mask), (3, self.address), (6, self.address)]
        body = (b"\2\1\6\0" + data[4:8] + b"\0\0\x80\0" + b"\0" * 4 + (b"\0" * 4 if refused else address) + self.address
                + b"\0" * 4 + data[28:44] + b"\0" * 192 + b"\x63\x82\x53\x63"
                + b"".join(bytes([number, len(value)]) + value for number, value in reply) + b"\xff")
        self.answer_udp(self.address, 67, b"\xff" * 4, 68, body)

    def _name(self, sender, port, query) -> None:
        name, kind = asked_name(query)

        def answer(addresses):
            self.answer_udp(self.address, 53, sender, port, names_answer(query, addresses))

        if not self.internet:
            answer(None)
        elif kind != 1:
            self.answer_udp(self.address, 53, sender, port, names_answer(query, [])[:2] + b"\x81\x80" + names_answer(query, [])[4:])
        else:
            threading.Thread(target=lambda: self.loop.call(answer, _look_up(name)), name="esp-names", daemon=True).start()

    # ---- TCP

    def _tcp(self, sender, target, data) -> None:
        source_port, port, sequence, acknowledged, size, flags, window = struct.unpack("!HHIIBBH", data[:16])
        size = (size >> 4) * 4
        key = sender, source_port, target, port
        connection = self.connections.get(key)
        if flags & (SYN | ACK) == SYN and (connection is None or connection.board_done):
            if connection is not None:
                connection.end()
            place = self._outside(target)
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setblocking(False)
            connection = Connection(self, key, sock, opened=False)
            connection.segment_in(sequence, acknowledged, flags, window, b"", data[20:size])
            if place is None or len(self.connections) >= 200:
                connection.reply(RST | ACK, sequence=0)
                sock.close()
                return
            self.connections[key] = connection
            sock.connect_ex((place, port))
            self.loop.watch(sock, None, connection.connected)
        elif connection is not None:
            connection.segment_in(sequence, acknowledged, flags, window, data[size:], data[20:size])
        elif not flags & RST:
            stray = Connection(self, key, None, opened=False)
            stray.expected = sequence + len(data) - size + bool(flags & FIN)
            stray.reply(RST | ACK, sequence=acknowledged if flags & ACK else 0)

    def connect(self, sock, board: bytes, port: int) -> None:
        """Carry a socket of this computer to a port of a board."""
        key = board, port, self.address, next(self._ports)
        self.connections[key] = connection = Connection(self, key, sock, opened=True)
        connection.ask()

    def knock(self, board: bytes, port: int, heard) -> None:
        """Call ``heard`` with whether a board has a server at a port. A board that says nothing calls nothing."""
        key = board, port, self.address, next(self._ports)
        self.connections[key] = knock = Knock(self, key, heard)
        knock.reply(SYN)
        self.loop.later(2, knock.end)
