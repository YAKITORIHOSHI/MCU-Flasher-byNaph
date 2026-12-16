"""Passive serial opens, independent of intentional programmer/reset sequences.

POSIX retains tty flags between opens. Disable hang-up-on-close during pySerial's
initial configuration (before it applies the control lines), and on subsequent
baud changes. This cannot suppress a USB driver's own transient at os.open().

A Wi-Fi (OTA) board has no serial port here: its monitor is a TCP link to the
sketch's command server (``WifiMonitorLink``), read and written like a port.
"""
from __future__ import annotations

from functools import lru_cache
from contextlib import contextmanager, suppress
import os
import socket
import threading
import time

_RETIRE_LOCK = threading.Lock()
COMMAND_PORT = 5000  # An OTA sketch's command server: WiFiServer server(5000).
WIFI_RETRY_SECONDS = 3.0  # A Wi-Fi board comes back by itself after a restart or an OTA upload.


class WifiMonitorLink:
    """The Serial Monitor's TCP link to a Wi-Fi board's command server.

    It answers the calls the monitor's reader and Send make on a serial port, so the
    board's lines and the user's commands take the USB monitor's path. ``baudrate``
    only records the monitor setting it was opened with. Keepalive notices a board that
    restarted or lost power without closing the link, so the monitor can reconnect.
    """

    def __init__(self, host: str, *, baudrate=None, timeout: float = 0.04,
                 write_timeout: float = 1.0, connect_timeout: float = 3.0):
        self.port, self.baudrate, self.write_timeout = host, baudrate, write_timeout
        self._sock = socket.create_connection((host, COMMAND_PORT), timeout=connect_timeout)
        for level, name, value in ((socket.SOL_SOCKET, "SO_KEEPALIVE", 1), (socket.IPPROTO_TCP, "TCP_KEEPIDLE", 5),
                                   (socket.IPPROTO_TCP, "TCP_KEEPINTVL", 2), (socket.IPPROTO_TCP, "TCP_KEEPCNT", 3)):
            with suppress(AttributeError, OSError):
                self._sock.setsockopt(level, getattr(socket, name), value)
        self._sock.settimeout(timeout)
        self.is_open = True

    @property
    def in_waiting(self) -> int:
        """Bytes already received, waiting at most the read timeout; the board's close shows as 0."""
        try:
            return len(self._sock.recv(2048, socket.MSG_PEEK))
        except TimeoutError:
            return 0

    def read(self, size: int = 1) -> bytes:
        try:
            data = self._sock.recv(size)
        except TimeoutError:
            return b""
        if not data:
            raise ConnectionError("the board closed the connection")
        return data

    def write(self, data: bytes) -> int:
        view, deadline = memoryview(data), time.monotonic() + self.write_timeout
        while view:
            try:
                view = view[self._sock.send(view):]
            except TimeoutError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("the board stopped taking commands") from None
        return len(data)

    def close(self) -> None:
        self.is_open = False
        self._sock.close()


def track_reader(conn):
    """Register the one reader thread that will use `conn`; it sets this on leaving."""
    left = threading.Event()
    conn._mcu_reader_left = left
    return left


def retire_connection(conn, *, timeout=1.5) -> bool:
    """Close one monitor connection exactly once, never from under its own reader.

    The operating system reuses a handle number as soon as it is closed. Closing a
    port while its reader is still inside a read lets that read land on whatever
    opened next, including one of the embedded browser's own pipes, and a second
    close can shut an unrelated handle. Wake the reader, wait for it to leave the
    driver, then close. A removed device whose driver never returns is left to a
    small owned thread, so no caller waits longer than `timeout`.
    """
    if conn is None:
        return True
    with _RETIRE_LOCK:
        done = getattr(conn, "_mcu_retired", None)
        first = done is None
        if first:
            done = conn._mcu_retired = threading.Event()
    if not first:
        return done.wait(timeout)
    left = getattr(conn, "_mcu_reader_left", None)
    if left is not None and not left.is_set():
        cancel = getattr(conn, "cancel_read", None)
        if callable(cancel):
            try:
                cancel()
            except Exception:
                pass  # The finite read timeout ends this read as well.

    def close():
        try:
            if left is not None:
                left.wait()
            conn.close()
        except Exception:
            pass  # A removed device can refuse its own close.
        finally:
            done.set()

    try:
        threading.Thread(target=close, name="MCU_SerialCloser", daemon=True).start()
    except RuntimeError:
        close()
    return done.wait(timeout)


def set_rts(conn, state: bool) -> None:
    """Set RTS so that every driver sends it. Windows' usbser.sys sends an RTS change only with a
    DTR request, so DTR is set again to its own state, as esptool does."""
    conn.rts = state
    conn.dtr = conn.dtr


@contextmanager
def idle_after_reset(conn):
    """Always attempt both idle lines, keeping an original waveform failure."""
    original = None
    try:
        yield conn
    except BaseException as exc:
        original = exc
        raise
    finally:
        cleanup = None
        # RTS first: on usbser.sys the DTR request is what carries RTS's idle state to the device.
        for line in ("rts", "dtr"):
            try:
                setattr(conn, line, False)
            except Exception as exc:
                cleanup = cleanup or exc
        if cleanup is not None and original is None:
            raise cleanup


@lru_cache(maxsize=4)
def _passive_type(factory):
    class PassiveSerial(factory):
        def _clear_idle_lines(self):
            if self._dtr_state or self._rts_state:
                return False
            import fcntl
            import struct
            from serial.serialposix import TIOCMBIC, TIOCM_DTR, TIOCM_RTS
            # Clearing the two lines separately can briefly select reset on
            # two-line auto-reset circuits. Preserve other modem-control bits.
            fcntl.ioctl(self.fd, TIOCMBIC, struct.pack('I', TIOCM_DTR | TIOCM_RTS))
            return True

        def _update_dtr_state(self):
            if not self._clear_idle_lines():
                super()._update_dtr_state()

        def _update_rts_state(self):
            if not self._clear_idle_lines():
                super()._update_rts_state()

        def _reconfigure_port(self, force_update=False):
            super()._reconfigure_port(force_update=force_update)
            import termios
            attrs = termios.tcgetattr(self.fd)
            wanted = (attrs[2] | termios.CLOCAL) & ~termios.HUPCL
            if attrs[2] != wanted:
                attrs[2] = wanted
                termios.tcsetattr(self.fd, termios.TCSANOW, attrs)

    return PassiveSerial


def open_passive_serial(factory, port, baud, *, timeout=0.04, write_timeout=1.0):
    """Open with inactive DTR/RTS; fail visibly if native tty setup fails.

    Accept the serial factory so isolated callers can supply a simulated port.
    Windows keeps its native implementation and preconfigured control lines.
    """
    if os.name == "posix" and isinstance(factory, type) and hasattr(factory, "_reconfigure_port"):
        factory = _passive_type(factory)
    conn = factory()
    try:
        conn.port, conn.baudrate = port, baud
        conn.bytesize, conn.parity, conn.stopbits = 8, "N", 1
        conn.xonxoff = conn.dsrdtr = conn.rtscts = False
        conn.timeout, conn.write_timeout = timeout, write_timeout
        conn.dtr = conn.rts = False
        conn.open()
        return conn
    except BaseException:
        try:
            conn.close()
        except Exception:
            pass  # Keep the original open/configuration failure.
        raise
