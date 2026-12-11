"""MicroPython's WebREPL: the board's REPL over Wi-Fi, a websocket on TCP port 8266.

A MicroPython sketch that joins Wi-Fi and runs ``webrepl.start(password=...)`` takes uploads
and shows its output this way, as its USB port does. ``WebReplLink`` answers the calls
mpremote's raw REPL and the Serial Monitor's reader make on a serial port. WebREPL answers
a plain HTTP request with its client page, which identifies a board without opening its
one session.
"""
from __future__ import annotations

import base64
import os
import re
import select
import socket
import time
from pathlib import Path

PORT = 8266
_PROMPT, _CONNECTED, _DENIED = b"Password: ", b"WebREPL connected\r\n", b"Access denied"


class WebReplError(ConnectionError):
    pass


class AccessDenied(WebReplError):
    pass


class SessionBusy(WebReplError):
    """The board closed the connection before its password prompt: another WebREPL session holds it."""


def answers(host: str, timeout: float = 1.0) -> bool:
    """Whether ``host`` serves WebREPL; the board prints nothing and an open session stays."""
    try:
        with socket.create_connection((host, PORT), timeout=timeout) as sock:
            sock.sendall(b"GET / HTTP/1.0\r\n\r\n")  # No upgrade: WebREPL sends its page and closes.
            reply = b""
            while len(reply) < 1024:
                chunk = sock.recv(512)
                if not chunk:
                    break
                reply += chunk
    except OSError:
        return False
    return reply.startswith(b"HTTP/1.0 200") and b"webrepl" in reply.lower()


def _listens(host: str, timeout: float) -> bool:
    try:
        with socket.create_connection((host, PORT), timeout=timeout):
            return True
    except OSError:
        return False


def find_on_lan(timeout: float = 0.3, *, networks: int = 2, interfaces=None) -> list[str]:
    """Addresses on this computer's private /24 networks that serve WebREPL.

    A MicroPython board advertises nothing on the network, so the port list asks each
    neighbour's port 8266. A board then shows up whichever app uploaded its sketch (MCU
    Flasher or MCU Lite) and without its USB cable, as an Arduino sketch's ArduinoOTA does.
    """
    from concurrent.futures.thread import ThreadPoolExecutor
    from ipaddress import ip_address, ip_network
    if interfaces is None:
        from main.core.ota_network import _interfaces
        interfaces = _interfaces()
    own, subnets = set(), []
    for address in interfaces:
        try:
            ip = ip_address(address)
        except ValueError:
            continue
        if ip.version != 4 or not ip.is_private or ip.is_loopback or ip.is_link_local:
            continue
        own.add(address)
        subnet = ip_network(f"{address}/24", strict=False)
        if subnet not in subnets and len(subnets) < networks:
            subnets.append(subnet)
    hosts = [str(host) for subnet in subnets for host in subnet.hosts() if str(host) not in own]
    if not hosts:
        return []
    # 32 connections at a time: a wider burst loads some network drivers and firewalls.
    with ThreadPoolExecutor(max_workers=32) as pool:
        listening = [host for host, open_ in zip(hosts, pool.map(lambda h: _listens(h, timeout), hosts)) if open_]
        if not listening:
            return []
        return [host for host, served in zip(listening, pool.map(answers, listening)) if served]


def saved_password(host: str) -> str | None:
    """The password this computer's credential store keeps for the board at ``host``."""
    try:
        from main.core.credential_store import CredentialStore
        return (CredentialStore().get("webrepl:" + host) or {}).get("password") or None
    except Exception:  # pylint: disable=broad-except
        return None


def keep_password(host: str, password: str) -> None:
    """Remember a password the board accepted; without a credential store it is asked again."""
    try:
        from main.core.credential_store import CredentialStore
        store = CredentialStore()
        if store.status[0]:
            store.set("webrepl:" + host, {"password": password})
    except Exception:  # pylint: disable=broad-except
        pass


_APP_KEY = "webrepl:mcu-flasher"


def app_password() -> str:
    """The WebREPL password MCU Flasher's boot.py gives a sketch without its own: one per computer,
    made once and kept in its credential store ("" where there is none, so nothing is enabled)."""
    try:
        from main.core.credential_store import CredentialStore
        store = CredentialStore()
        if not store.status[0]:
            return ""
        password = (store.get(_APP_KEY) or {}).get("password") or ""
        if not password:
            import secrets
            import string
            password = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(9))  # WebREPL's limit
            store.set(_APP_KEY, {"password": password})
        return password
    except Exception:  # pylint: disable=broad-except
        return ""


def boot_script(password: str) -> str:
    """MCU Flasher's boot.py: WebREPL listens on whichever network ``main.py`` joins. It never raises:
    MicroPython skips main.py after a boot.py that failed."""
    return ("# boot.py from MCU Flasher: WebREPL (TCP 8266) takes uploads and shows output over Wi-Fi once\n"
            "# main.py joins a network. A boot.py in the sketch replaces this file.\n"
            "try:\n"
            "    import network\n"
            "    import webrepl\n"
            "    network.WLAN(network.STA_IF)  # WebREPL's socket needs the network stack.\n"
            f"    webrepl.start(password={password!r})\n"
            "except Exception as error:\n"
            "    print('WebREPL did not start:', error)\n")


def sketch_password(folder) -> str:
    """The WebREPL password a sketch sets, if it spells one out (webrepl.start or webrepl_cfg.py)."""
    found = ""
    for path in sorted(Path(folder).glob("*.py")) if folder else ():
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[:262144]
        except OSError:
            continue
        match = (re.search(r"""^PASS\s*=\s*(['"])(.{1,9}?)\1""", text, re.MULTILINE) if path.name == "webrepl_cfg.py"
                 else re.search(r"""webrepl\.start\([^)]*password\s*=\s*(['"])(.{1,9}?)\1""", text))
        if match:
            found = found or match.group(2)
    return found


class WebReplLink:
    """A logged-in WebREPL session read and written like a serial port.

    ``read`` waits at most ``timeout``. Once a board closed the session (a soft reboot, say)
    and everything it sent was read, ``read`` and ``in_waiting`` raise ``ConnectionError``;
    mpremote's ``inWaiting`` reads 0.
    """

    webrepl_port = PORT

    def __init__(self, host: str, password: str, *, timeout: float = 1.0, connect_timeout: float = 5.0):
        self.port, self.baudrate, self.timeout, self.write_timeout = host, None, timeout, 2.0
        self._raw, self._data, self._closed = bytearray(), bytearray(), False
        self._sock = socket.create_connection((host, PORT), timeout=connect_timeout)
        self.is_open = True
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            self._sock.sendall(f"GET / HTTP/1.1\r\nHost: {host}:{PORT}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
                               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = self._sock.recv(512)
                if not chunk or len(head) > 4096:
                    raise WebReplError(f"{host} closed the WebREPL connection.")
                head += chunk
            head, _, rest = head.partition(b"\r\n\r\n")
            if b" 101 " not in head.split(b"\r\n", 1)[0] + b" ":
                raise WebReplError(f"{host}:{PORT} answered, but not as WebREPL.")
            self._raw += rest
            try:
                self._expect(_PROMPT, connect_timeout, "did not ask for its WebREPL password")
            except WebReplError:
                if not self._closed:
                    raise
                # MicroPython's webrepl serves one session: it completes the handshake, then
                # closes a second connection without asking for a password.
                raise SessionBusy(f"{host} is already in another WebREPL session (Serial Monitor on Wi-Fi, a "
                                  "browser tab, or a session that is still closing), and it serves one at a "
                                  "time. Close that session or press the board's Reset button, then try "
                                  "again.") from None
            self.write(password.encode() + b"\r")
            reply = self._expect((_CONNECTED, _DENIED), connect_timeout, "did not finish the WebREPL login")
            if reply.endswith(_DENIED):
                raise AccessDenied(f"{host} refused the WebREPL password.")
        except BaseException:
            self.close()
            raise

    def _expect(self, endings, seconds: float, problem: str) -> bytes:
        endings = endings if isinstance(endings, tuple) else (endings,)
        deadline = time.monotonic() + seconds
        while not any(ending in self._data for ending in endings):
            if self._closed or time.monotonic() >= deadline:
                raise WebReplError(f"{self.port} {problem}.")
            self._pump(deadline - time.monotonic())
        end = min(self._data.find(ending) + len(ending) for ending in endings if ending in self._data)
        taken = bytes(self._data[:end])
        del self._data[:end]
        return taken

    def _pump(self, wait: float) -> None:
        """Take what has arrived, waiting at most ``wait`` seconds, and unpack whole frames."""
        if not self._closed:
            try:
                if select.select([self._sock], [], [], max(0.0, wait))[0]:
                    chunk = self._sock.recv(8192)
                    if chunk:
                        self._raw += chunk
                    else:
                        self._closed = True
            except (OSError, ValueError):
                self._closed = True
        while len(self._raw) >= 2:
            opcode, size, start = self._raw[0] & 0x0F, self._raw[1] & 0x7F, 2
            if size == 126:
                if len(self._raw) < 4:
                    return
                size, start = int.from_bytes(self._raw[2:4], "big"), 4
            elif size == 127:
                if len(self._raw) < 10:
                    return
                size, start = int.from_bytes(self._raw[2:10], "big"), 10
            if self._raw[1] & 0x80:
                start += 4  # Boards do not mask; a masked frame's key is skipped with its header.
            if len(self._raw) < start + size:
                return
            payload = bytes(self._raw[start:start + size])
            del self._raw[:start + size]
            if opcode == 0x8:
                self._closed = True
            elif opcode in (0x0, 0x1, 0x2):
                self._data += payload

    @property
    def ended(self) -> bool:
        """The board closed the session and everything it sent has been read."""
        self._pump(0)
        return self._closed and not self._data

    @property
    def in_waiting(self) -> int:
        self._pump(0)
        if not self._data and self._closed:
            raise ConnectionError("the board closed its WebREPL session")
        return len(self._data)

    def inWaiting(self) -> int:  # pylint: disable=invalid-name  (pyserial's name, which mpremote calls)
        try:
            return self.in_waiting
        except ConnectionError:
            return 0

    def read(self, size: int = 1) -> bytes:
        deadline = time.monotonic() + self.timeout
        while len(self._data) < size and not self._closed and time.monotonic() < deadline:
            self._pump(deadline - time.monotonic())
        if not self._data and self._closed:
            raise ConnectionError("the board closed its WebREPL session")
        taken = bytes(self._data[:size])
        del self._data[:size]
        return taken

    def write(self, data: bytes) -> int:
        """Send ``data`` as masked text frames, as a browser's WebREPL client does."""
        for offset in range(0, len(data), 1024):
            payload = data[offset:offset + 1024]
            header = bytes([0x81, 0x80 | len(payload)]) if len(payload) < 126 else (
                bytes([0x81, 0x80 | 126]) + len(payload).to_bytes(2, "big"))
            mask = os.urandom(4)
            masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
            try:
                self._sock.settimeout(self.write_timeout)
                self._sock.sendall(header + mask + masked)
            except OSError as error:
                self._closed = True
                raise ConnectionError(f"the board stopped taking WebREPL data: {error}") from None
        return len(data)

    def close(self) -> None:
        self.is_open = False
        self._closed = True
        try:
            self._sock.close()
        except OSError:
            pass
