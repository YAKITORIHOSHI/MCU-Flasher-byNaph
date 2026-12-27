"""The network that this computer is in, and how the simulated boards get addresses of their own there.

Reading the network needs no rights. A board that other devices can reach does: this computer has to answer for one more
address. ``Gate`` asks for those rights, through the system's own window, and sim/lan_helper.py uses them."""

from __future__ import annotations

import ipaddress
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

HELPER = Path(__file__).with_name("lan_helper.py")
KEPT = 5  # seconds that one look at the network counts for


@dataclass(frozen=True)
class Lan:
    """A network with a real router."""
    address: str  # of this computer
    gateway: str  # the real router
    prefix: int
    adapter: str  # its name on Linux, its number on Windows

    @property
    def network(self) -> ipaddress.IPv4Network:
        return ipaddress.IPv4Network((self.gateway, self.prefix), strict=False)


def _usable(address, gateway, prefix, adapter) -> Lan | None:
    lan = Lan(address, gateway, prefix, adapter)
    inside = ipaddress.IPv4Address(address) in lan.network and address != gateway
    return lan if 8 <= prefix <= 29 and inside and ipaddress.IPv4Address(gateway).is_private else None


def _read_linux(routes="/proc/net/route") -> Lan | None:
    rows = [line.split() for line in Path(routes).read_text().splitlines()[1:]]
    number = lambda text: int(text, 16).to_bytes(4, sys.byteorder)
    ways = sorted((int(row[6]), row[0], number(row[2])) for row in rows if row[1] == row[7] == "00000000" and row[2] != "00000000")
    for _metric, adapter, gateway in ways:
        for row in rows:
            mask = number(row[7])
            if row[0] != adapter or mask == bytes(4) or bytes(a & b for a, b in zip(gateway, mask)) != number(row[1]):
                continue
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect((socket.inet_ntoa(gateway), 9))  # sends nothing, and names the address that would
                address = probe.getsockname()[0]
            if lan := _usable(address, socket.inet_ntoa(gateway), int.from_bytes(mask, "big").bit_count(), adapter):
                return lan
    return None


def _table(name: str, row: str) -> list[tuple]:
    """A table of Windows' iphlpapi, whose rows are numbers of 32 bits."""
    import ctypes
    size = ctypes.c_ulong(0)
    call = getattr(ctypes.windll.iphlpapi, name)
    call(None, ctypes.byref(size), False)
    buffer = ctypes.create_string_buffer(size.value + 1024)
    size.value += 1024
    if call(buffer, ctypes.byref(size), False):
        return []
    count, step = int.from_bytes(buffer.raw[:4], "little"), struct.calcsize(row)
    return [struct.unpack_from(row, buffer.raw, 4 + index * step) for index in range(count)]


def _read_windows() -> Lan | None:
    own = [(index, address, mask) for address, index, mask in (row[:3] for row in _table("GetIpAddrTable", "<4sI4sIIHH"))]
    ways = _table("GetIpForwardTable", "<4s4sI4sIIIIIiiiii")  # target, mask, policy, gateway, adapter, kind, …, metric
    for way in sorted((way for way in ways if way[0] == way[1] == bytes(4) and way[3] != bytes(4)), key=lambda way: way[9]):
        for index, address, mask in own:
            if index == way[4]:
                if lan := _usable(socket.inet_ntoa(address), socket.inet_ntoa(way[3]), int.from_bytes(mask, "big").bit_count(), str(index)):
                    return lan
    return None


def read() -> Lan | None:
    """The network that this computer reaches the internet through, or None without one that has a router."""
    try:
        return _read_windows() if os.name == "nt" else _read_linux()
    except (OSError, ValueError, IndexError, AttributeError):
        return None


_last: list = [None, float("-inf")]


def current() -> Lan | None:
    """As ``read``, for a caller that asks all the time. A network that is gone for a moment still counts."""
    if time.monotonic() - _last[1] > KEPT:
        _last[:] = read() or _last[0], time.monotonic()
    return _last[0]


# ── a free address ───────────────────────────────────────────────────────────

def is_taken(address: str) -> bool:
    """Whether a device in the network has the address. Each one has to answer for its own, whatever its firewall says."""
    if os.name == "nt":
        import ctypes
        mac, size = ctypes.create_string_buffer(8), ctypes.c_ulong(6)
        return ctypes.windll.iphlpapi.SendARP(int.from_bytes(socket.inet_aton(address), "little"), 0, mac, ctypes.byref(size)) == 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.bind((address, 0))
            return True  # this computer has it
        except OSError:
            pass
        try:
            probe.sendto(b"", (address, 9))
        except OSError:
            return False
    deadline = time.monotonic() + .5
    while time.monotonic() < deadline:
        time.sleep(.05)
        for row in Path("/proc/net/arp").read_text().splitlines()[1:]:
            if (fields := row.split())[0] == address and int(fields[2], 16) & 2:
                return True
    return False


def find_free(lan: Lan, mac: bytes, taken=()) -> str | None:
    """An address for a board, the same one each time as long as nobody else has it. It comes from the end of the
    network, where routers seldom give any away."""
    size = lan.network.num_addresses
    room = range(size - max(3, min(size // 4, 60)), size - 2)
    first = zlib.crc32(mac) % len(room)
    names = [str(lan.network[room[(first + step) % len(room)]]) for step in range(len(room))]
    names = [name for name in names if name not in taken and name not in (lan.address, lan.gateway)]
    with ThreadPoolExecutor(4) as pool:
        for start in range(0, len(names), 4):
            some = names[start:start + 4]
            for name, used in zip(some, pool.map(is_taken, some)):
                if not used:
                    return name
    return None


# ── other devices ────────────────────────────────────────────────────────────

CLOSED, ASKING, OPEN = "closed", "asking", "open"


class Gate:
    """Lets the devices of the network reach the boards. While it is open, this computer answers for their addresses."""

    def __init__(self, changed=lambda: None):
        self.state, self.problem = CLOSED, ""
        self.ready = frozenset()  # the addresses that this computer has for boards now
        self.changed = changed  # called from another thread
        self._wanted, self._told = frozenset(), frozenset()
        self._sock, self._reading, self._guard = None, None, threading.RLock()
        self._answers, self._turn = {}, 0

    def open(self, lan: Lan) -> None:
        """Ask the person for the rights. The answer comes through ``changed``."""
        with self._guard:
            if self.state != CLOSED:
                return
            self.state, self.problem, self._turn = ASKING, "", self._turn + 1
        threading.Thread(target=self._run, args=(lan, self._turn), name="lan-gate", daemon=True).start()
        self.changed()

    def close(self) -> None:
        """Give the addresses back. The helper does it as soon as its line to this program ends."""
        with self._guard:
            sock, self._sock = self._sock, None
            self.state, self.ready, self._told, self._turn = CLOSED, frozenset(), frozenset(), self._turn + 1
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
        self.changed()

    def want(self, addresses) -> None:
        """The addresses that the boards have now."""
        with self._guard:
            self._wanted = frozenset(addresses)
            if self._sock is None or self.state != OPEN or self._wanted == self._told:
                return
            for address in self._told - self._wanted:
                self._say({"drop": address})
            for address in self._wanted - self._told:
                self._say({"add": address})
            self.ready &= self._wanted
            self._told = self._wanted

    def listen(self, address: str, port: int) -> socket.socket:
        """A socket at a port of a board's address. Linux gives the ports below 1024 to the helper only."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((address, port))
            sock.listen(16)
            return sock
        except PermissionError:
            sock.close()
        except OSError:
            sock.close()
            raise
        event = threading.Event()
        self._answers[address, port] = answer = [event, None]
        self._say({"listen": [address, port]})
        event.wait(3)
        self._answers.pop((address, port), None)
        if answer[1] is None:
            raise OSError(f"Port {port} is not free")
        return answer[1]

    def _say(self, message: dict) -> None:
        try:
            self._sock.sendall(json.dumps(message).encode() + b"\n")
        except (OSError, AttributeError):
            pass  # it is closing

    def _run(self, lan: Lan, turn: int) -> None:
        try:
            sock = self._start_windows(lan) if os.name == "nt" else self._start_linux(lan)
        except (OSError, subprocess.SubprocessError) as problem:
            self._ended(turn, str(problem))
            return
        with self._guard:
            if self._turn != turn:
                sock.close()
                return
            self._sock = sock
        self._read(sock, turn)

    def _start_linux(self, lan: Lan) -> socket.socket:
        mine, other = socket.socketpair()
        with other:
            command = [sys.executable, "-I", str(HELPER), lan.adapter, str(lan.network)]
            if os.geteuid():
                command.insert(0, "pkexec")
            try:
                process = subprocess.Popen(command, stdin=other, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            except FileNotFoundError:
                mine.close()
                raise OSError("This system has no window that asks for administrator rights (pkexec).") from None

        def wait():
            words = process.communicate()[1].strip().splitlines()
            self._why = "" if process.returncode == 0 else ("Nobody allowed it." if process.returncode in (126, 127) else
                                                            words[-1] if words else "The helper stopped.")

        self._why = ""
        self._waiting = threading.Thread(target=wait, daemon=True)
        self._waiting.start()
        return mine

    def _start_windows(self, lan: Lan) -> socket.socket:
        import ctypes
        word = secrets.token_hex(16)
        # An administrator's program does not see the drive letters of network shares, so it gets a copy on this computer.
        folder = Path(tempfile.mkdtemp(prefix="mcu-sim-lan-"))
        copy = folder / HELPER.name
        copy.write_bytes(HELPER.read_bytes())
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            server.settimeout(20)
            quiet = Path(sys.executable).with_name("pythonw.exe")
            program = str(quiet if quiet.is_file() else sys.executable)
            words = subprocess.list2cmdline(["-I", str(copy), lan.adapter, str(lan.network), str(server.getsockname()[1]), word, sys.executable])
            run = ctypes.windll.shell32.ShellExecuteW
            run.restype = ctypes.c_ssize_t
            answer = run(None, "runas", program, words, str(folder), 0)
            if answer <= 32:
                raise OSError("Nobody allowed it." if answer == 5 else "Windows could not start the helper.")
            try:
                while True:
                    sock, _ = server.accept()
                    sock.settimeout(5)
                    if sock.recv(64) == word.encode():  # nobody else on this computer knows it
                        break
                    sock.close()
            except TimeoutError:
                raise OSError("The helper did not start.") from None
            finally:
                copy.unlink(missing_ok=True)
                try:
                    folder.rmdir()
                except OSError:
                    pass
        sock.settimeout(None)
        self._why, self._waiting = "", None
        return sock

    def _read(self, sock, turn: int) -> None:
        rest = b""
        while True:
            try:
                data, files = (sock.recv(65536), []) if os.name == "nt" else socket.recv_fds(sock, 65536, 4)[:2]
            except OSError:
                data = b""
            if not data:
                break
            *lines, rest = (rest + data).split(b"\n")
            for number, line in enumerate(lines, 1):
                self._heard(json.loads(line), files if number == len(lines) else [], turn)  # a socket ends what one call reads
        if self._waiting is not None:
            self._waiting.join(5)
        self._ended(turn, self._why)

    def _heard(self, message: dict, files, turn: int) -> None:
        with self._guard:
            if self._turn != turn:
                return
            if "ready" in message:
                self.state = OPEN
                self.want(self._wanted)
            elif "has" in message:
                self.ready |= {message["has"]} & self._wanted
            elif "listens" in message:
                if (answer := self._answers.get(tuple(message["listens"]))) is not None:
                    answer[1] = socket.socket(fileno=files[0]) if files else None
                    answer[0].set()
                return
            elif "problem" in message:
                self.problem = message["problem"]
        self.changed()

    def _ended(self, turn: int, why: str) -> None:
        with self._guard:
            if self._turn != turn:
                return
            self.problem = why or self.problem
        self.close()
