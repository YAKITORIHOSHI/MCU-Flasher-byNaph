"""Find ArduinoOTA boards on the local network and send them firmware over Wi-Fi.

A sketch running ArduinoOTA announces its board over mDNS as ``_arduino._tcp``, the
service the Arduino IDE lists as network ports, with the board name, the OTA port and
whether a password is required. That identifies OTA boards directly, with no list of
Espressif MAC prefixes to keep current. The upload speaks the protocol of Espressif's
tools/espota.py (arduino-esp32), including its PBKDF2-SHA256 and older MD5 passwords.
"""
from __future__ import annotations

import hashlib
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

SERVICE = "_arduino._tcp.local"
MDNS_GROUP, MDNS_PORT = "224.0.0.251", 5353
DEFAULT_OTA_PORT = 3232
FLASH, FILESYSTEM, AUTH = 0, 100, 200  # espota.py's FLASH, SPIFFS (ArduinoOTA's U_SPIFFS / U_FS: LittleFS too) and AUTH
CHUNK = 1024
_PTR, _TXT, _SRV, _A = 12, 16, 33, 1


class OtaError(RuntimeError):
    pass


class OtaCancelled(OtaError):
    pass


# ── Discovery ────────────────────────────────────────────────────────────────

def _encode_name(name: str) -> bytes:
    return b"".join(bytes([len(part)]) + part.encode() for part in name.split(".") if part) + b"\0"


def query_packet() -> bytes:
    """One PTR question with the unicast-response bit, so boards answer this socket directly."""
    return struct.pack("!6H", 0, 0, 1, 0, 0, 0) + _encode_name(SERVICE) + struct.pack("!2H", _PTR, 0x8001)


def _read_name(data: bytes, offset: int) -> tuple[str, int]:
    labels, end, jumps = [], None, 0
    while True:
        length = data[offset]
        if length & 0xC0 == 0xC0:
            jumps += 1
            if jumps > 16:
                raise ValueError("compressed name loops")
            end = offset + 2 if end is None else end
            offset = struct.unpack_from("!H", data, offset)[0] & 0x3FFF
            continue
        offset += 1
        if not length:
            return ".".join(labels), offset if end is None else end
        labels.append(data[offset:offset + length].decode("utf-8", errors="replace"))
        offset += length


def _txt(raw: bytes) -> dict[str, str]:
    values, index = {}, 0
    while index < len(raw):
        item = raw[index + 1:index + 1 + raw[index]].decode("utf-8", errors="replace")
        index += 1 + raw[index]
        key, _, value = item.partition("=")
        if key:
            values[key.lower()] = value
    return values


def _board(address: str, instance: str, host: str, port: int, txt: dict, *, gone: bool = False) -> dict:
    return {"device": address, "instance": instance.split("._arduino")[0], "hostname": host.rstrip(".").lower(),
            "ota_port": int(port or DEFAULT_OTA_PORT), "board": txt.get("board", ""),
            "auth": txt.get("auth_upload", "").lower() == "yes", "gone": gone}


def parse_response(data: bytes, source: str) -> list[dict]:
    """The OTA boards one mDNS answer announces; ``source`` is the address it came from."""
    try:
        _, flags, questions, *counts = struct.unpack_from("!6H", data, 0)
        if not flags & 0x8000:
            return []
        offset = 12
        for _ in range(questions):
            offset = _read_name(data, offset)[1] + 4
        instances, services, texts, addresses = [], {}, {}, {}
        for _ in range(sum(counts)):
            name, offset = _read_name(data, offset)
            kind, _, ttl, length = struct.unpack_from("!HHIH", data, offset)
            start = offset + 10
            offset = start + length
            if offset > len(data):
                raise ValueError("truncated record")
            name = name.lower()
            if kind == _PTR and name == SERVICE:
                instances.append((_read_name(data, start)[0], ttl))
            elif kind == _SRV:
                services[name] = (struct.unpack_from("!H", data, start + 4)[0], _read_name(data, start + 6)[0])
            elif kind == _TXT:
                texts[name] = _txt(data[start:offset])
            elif kind == _A and length == 4:
                addresses[name] = socket.inet_ntoa(data[start:offset])
    except (IndexError, ValueError, struct.error, OSError):
        return []
    boards = []
    for instance, ttl in instances:
        port, host = services.get(instance.lower(), (0, ""))
        address = addresses.get(host.lower(), source)
        boards.append(_board(address, instance, host, port, texts.get(instance.lower(), {}), gone=not ttl))
    return boards


def _interfaces() -> list[str]:
    try:
        import psutil
        return [entry.address for entries in psutil.net_if_addrs().values() for entry in entries
                if entry.family == socket.AF_INET and not entry.address.startswith(("127.", "169.254."))]
    except Exception:
        return []


def query(timeout: float = 1.5, hosts=()) -> list[dict]:
    """Ask every IPv4 network once, and each of ``hosts`` at its own address (a network that drops
    multicast still carries that); collect the boards that answer within ``timeout`` seconds."""
    boards: dict[str, dict] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.bind(("", 0))
        sent = False
        for address in _interfaces() or [None]:
            try:
                if address:
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
                sock.sendto(query_packet(), (MDNS_GROUP, MDNS_PORT))
                sent = True
            except OSError:
                continue
        for host in hosts:
            try:
                # A question from a port other than 5353 gets its answer straight back (RFC 6762 6.7).
                sock.sendto(query_packet(), (host, MDNS_PORT))
                sent = True
            except OSError:
                continue
        deadline = time.monotonic() + timeout
        while sent and (left := deadline - time.monotonic()) > 0:
            sock.settimeout(left)
            try:
                data, (source, _port) = sock.recvfrom(9000)
            except OSError:
                break
            for board in parse_response(data, source):
                boards[board["device"]] = board
    return list(boards.values())


def parse_avahi(text: str) -> list[dict]:
    """Boards from ``avahi-browse --resolve --parsable`` output (Linux's own mDNS daemon)."""
    boards = {}
    unescape = lambda value: re.sub(r"\\(\d{3})", lambda match: chr(int(match[1])), value)  # noqa: E731
    for line in text.splitlines():
        fields = line.split(";", 9)
        if len(fields) < 10 or fields[0] != "=" or fields[2] != "IPv4":
            continue
        txt = {}
        for item in re.findall(r'"((?:[^"\\]|\\.)*)"', fields[9]):
            key, _, value = unescape(item).partition("=")
            txt[key.lower()] = value
        port = int(fields[8]) if fields[8].isdigit() else 0
        boards[fields[7]] = _board(fields[7], unescape(fields[3]), fields[6], port, txt)
    return list(boards.values())


def _avahi(timeout: float) -> list[dict]:
    tool = shutil.which("avahi-browse")
    if not tool:
        return []
    try:
        result = subprocess.run([tool, "--resolve", "--parsable", "--terminate", "--no-db-lookup", "_arduino._tcp"],
                                capture_output=True, text=True, timeout=timeout + 3)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_avahi(result.stdout) if result.returncode == 0 else []


def discover(timeout: float = 1.5, *, thorough: bool = True, hosts=()) -> list[dict]:
    """OTA boards on this computer's networks, on every OS.

    Windows accepts the boards' direct answers to the question. On Linux a
    firewall can drop them, so a ``thorough`` look also asks the desktop's avahi daemon
    when nothing answered.
    """
    try:
        boards = query(timeout, hosts)
    except OSError:
        boards = []
    if not boards and thorough and sys.platform.startswith("linux"):
        boards = _avahi(timeout)
    return [board for board in boards if not board["gone"]]


# ── Upload (tools/espota.py protocol) ────────────────────────────────────────

def auth_response(nonce: str, password: str, cnonce_text: str, *, md5_password: bool = False) -> tuple[str, str]:
    """(cnonce, response) answering the board's AUTH challenge, computed as espota.py does."""
    if len(nonce) == 32:  # ArduinoOTA before arduino-esp32 3.3.1, and ESP8266
        cnonce = hashlib.md5(cnonce_text.encode()).hexdigest()
        secret = hashlib.md5(password.encode()).hexdigest()
        return cnonce, hashlib.md5(f"{secret}:{nonce}:{cnonce}".encode()).hexdigest()
    cnonce = hashlib.sha256(cnonce_text.encode()).hexdigest()
    secret = (hashlib.md5 if md5_password else hashlib.sha256)(password.encode()).hexdigest()
    key = hashlib.pbkdf2_hmac("sha256", secret.encode(), f"{nonce}:{cnonce}".encode(), 10000).hex()
    return cnonce, hashlib.sha256(f"{key}:{nonce}:{cnonce}".encode()).hexdigest()


def _family(host: str) -> int:
    return socket.AF_INET6 if ":" in host else socket.AF_INET


def _udp_answer(remote, message: str, timeout: float, stopped, server=None) -> str | None:
    """Send ``message`` and wait for one answer; a board that already connected back counts as OK."""
    with socket.socket(_family(remote[0]), socket.SOCK_DGRAM) as sock:
        sock.sendto(message.encode(), remote)
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            if stopped():
                raise OtaCancelled("Upload stopped before the board accepted it.")
            ready = select.select([sock] + ([server] if server is not None else []), [], [], min(left, 0.25))[0]
            if sock in ready:
                try:
                    return sock.recv(128).decode("utf-8", errors="replace").strip()
                except OSError:
                    return None  # Nothing listens at that port (ICMP unreachable), so no answer.
            if server is not None and server in ready:
                return "OK"  # Its answer was lost, but it is already connecting for the data.
    return None


def send(host: str, firmware, *, port: int = DEFAULT_OTA_PORT, password=None, progress=None, stopped=None,
         log=None, tries: int = 10, invite_timeout: float = 10.0, command: int = FLASH) -> str:
    """Send ``firmware`` to the ArduinoOTA board at ``host``; returns a short result note.

    ``password(retry)`` gives the OTA password to try when the board asks for one, or None to
    give up; ``progress(sent, total)`` follows the bytes the board accepted; ``stopped()``
    cancels, which leaves the board on its current firmware. ``command=FILESYSTEM`` sends a
    LittleFS image to the board's filesystem partition instead. Failures raise OtaError.
    """
    stopped = stopped or (lambda: False)
    log = log or (lambda _text: None)
    data = Path(firmware).read_bytes()
    size, digest = len(data), hashlib.md5(data).hexdigest()
    remote = (host, int(port))
    with socket.socket(_family(host), socket.SOCK_STREAM) as server:
        server.bind(("::" if _family(host) == socket.AF_INET6 else "0.0.0.0", 0))
        server.listen(1)
        invitation = f"{command} {server.getsockname()[1]} {size} {digest}\n"

        def invite(first=False):
            log(f"Sending invitation to {host}:{port}…" if first else "Asking the board again…")
            for _ in range(tries):
                answer = _udp_answer(remote, invitation, invite_timeout, stopped, None if password_needed else server)
                if answer is not None:
                    return answer
            raise OtaError(f"No answer from {host}:{port}. Check that the board is on, joined this network "
                           "and runs a sketch that calls ArduinoOTA.handle() often.")

        password_needed = False
        answer = invite(first=True)
        if answer.startswith("AUTH"):
            password_needed = True
            _authenticate(remote, answer, invite, password, f"{Path(firmware)}{size}{digest}{host}", stopped, log)
        elif answer != "OK":
            raise OtaError(f"The board refused the upload: {answer or 'empty answer'}")
        log("Waiting for the board to connect…")
        server.settimeout(10)
        try:
            connection, _ = server.accept()
        except OSError:
            raise OtaError("The board accepted the upload but never connected back. Allow MCU Flasher's Python "
                           "through this computer's firewall on private networks, then upload again.") from None
        with connection:
            return _transfer(connection, data, progress, stopped, filesystem=command == FILESYSTEM)


def _authenticate(remote, challenge: str, invite, password, cnonce_text: str, stopped, log) -> None:
    retry = False
    while True:
        secret = password(retry) if password else None
        if secret is None:
            # Return the board to idle; it would otherwise swallow the next invitation.
            with socket.socket(_family(remote[0]), socket.SOCK_DGRAM) as sock:
                sock.sendto(f"{AUTH} 0 0\n".encode(), remote)
            raise OtaCancelled("The board asks for its OTA password; the upload was cancelled without one.")
        nonce = challenge.split()[1] if len(challenge.split()) > 1 else ""
        if len(nonce) not in (32, 64):
            raise OtaError(f"The board sent an unknown challenge: {challenge}")
        # arduino-esp32 3.3.1+ hashes the password with SHA-256; boards that stored an MD5 hash need the second try.
        for attempt, md5_password in enumerate((False,) if len(nonce) == 32 else (False, True)):
            if attempt:
                challenge = invite()
                nonce = challenge.split()[1] if challenge.startswith("AUTH ") else ""
                if len(nonce) != 64:
                    raise OtaError(f"The board did not ask for the password again: {challenge}")
            log("Checking the OTA password…")
            cnonce, response = auth_response(nonce, secret, cnonce_text, md5_password=md5_password)
            if _udp_answer(remote, f"{AUTH} {cnonce} {response}\n", 10.0, stopped) == "OK":
                return
        retry = True
        challenge = invite()
        if not challenge.startswith("AUTH"):
            raise OtaError(f"The board did not ask for the password again: {challenge}")


def _transfer(connection, data: bytes, progress, stopped, *, filesystem: bool = False) -> str:
    size, sent, answer = len(data), 0, ""
    # A filesystem write goes straight into its partition: there is no old copy to keep.
    kept = ("Its LittleFS is incomplete until data/ is sent again" if filesystem
            else "The board keeps the firmware it was running")
    connection.settimeout(10)
    try:
        for offset in range(0, size, CHUNK):
            if stopped():
                raise OtaCancelled(f"Upload stopped. {kept}.")
            chunk = data[offset:offset + CHUNK]
            connection.sendall(chunk)
            answer = connection.recv(10).decode("utf-8", errors="replace")
            sent += len(chunk)
            if progress:
                progress(sent, size)
        received = answer
        deadline = time.monotonic() + 60
        while "OK" not in received and time.monotonic() < deadline:
            connection.settimeout(max(0.1, deadline - time.monotonic()))
            more = connection.recv(64).decode("utf-8", errors="replace")
            if not more:
                break
            received += more
    except socket.timeout:
        raise OtaError(f"The board stopped answering after {sent} of {size} bytes. {kept}; "
                       "upload again when the Wi-Fi link is steady.") from None
    except OSError as error:
        raise OtaError(f"The Wi-Fi link dropped after {sent} of {size} bytes ({error}). {kept}.") from None
    if "OK" in received:
        return ("The board checked the LittleFS image and is restarting." if filesystem
                else "The board checked the new firmware and is restarting with it.")
    trailing = re.sub(r"^\d+", "", received.strip()).strip()
    if trailing and not trailing.isdigit():
        raise OtaError(f"The board rejected the {'LittleFS image' if filesystem else 'firmware'}: {trailing}")
    return "All data was sent; the board closed the link before confirming. It may already be restarting."
