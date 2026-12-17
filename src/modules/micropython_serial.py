"""Deploy saved source bytes over MicroPython's raw REPL on one selected port: a serial port,
or a board's address on Wi-Fi, where WebREPL carries the same REPL."""
from __future__ import annotations

import ast
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import struct
import sys
import time
from uuid import uuid4

import serial
from mpremote.transport_serial import SerialTransport, TransportError

# The caller uses isolated Python, so the workspace cannot shadow this module.
sys.path.append(str(Path(__file__).resolve().parents[2]))
from main.core.constants import MICROPYTHON_REPL_BAUD
from main.core.monitor_connection import open_passive_serial, set_rts
from main.core.webrepl import AccessDenied, WebReplError, WebReplLink


class NoRepl(RuntimeError):
    """The port answers, but not as a MicroPython REPL (the board runs other firmware)."""


class WrongBuild(RuntimeError):
    """The board runs MicroPython's generic ESP32-S3 build for the other PSRAM mode."""


# esptool's ESP32-S3 get_psram_cap, read from eFuse BLOCK1 words 4 and 5 (0x60007044 + 4 * word):
# 1 (8 MB) and 3 (16 MB) are the octal PSRAM packages (R8, R8V, R16V) that need the Octal-SPIRAM build.
_OCTAL_PSRAM = ("(lambda m: (((m[0x60007054] >> 3) & 3) | (((m[0x60007058] >> 19) & 1) << 2)) in (1, 3))"
                "(__import__('machine').mem32)")


# What the board reports about itself for the Build Console, read once in the raw REPL. Each
# part is optional: ports differ (ESP8266 has no esp.flash_size before some releases).
_FACTS = """import gc, os
gc.collect()
f = {'version': os.uname().version, 'heap_used': gc.mem_alloc(), 'heap_free': gc.mem_free()}
try:
 import machine
 f['cpu'] = machine.freq()
 f['id'] = machine.unique_id()
except Exception:
 pass
try:
 import esp
 f['flash'] = esp.flash_size()
except Exception:
 pass
try:
 s = os.statvfs('/')
 f['fs'] = s[0] * s[2]
 f['fs_free'] = s[0] * s[3]
except Exception:
 pass
try:
 import vfs
 f['vfs'] = [type(m[0]).__name__ for m in vfs.mount() if m[1] == '/'][0]
except Exception:
 pass
print(repr(f))"""
_FILESYSTEM = "import os\ns = os.statvfs('/')\nprint(repr({'fs': s[0] * s[2], 'fs_free': s[0] * s[3]}))"
# Nothing mounted at /: firmware written over other data leaves a filesystem that _boot.py cannot
# mount, and MicroPython then stops in inisetup.fs_corrupted. Mount it if it can be; otherwise blank
# its first block, which fs_corrupted checks, and make it the way MicroPython's first start does.
_MOUNT_OR_MAKE_FILESYSTEM = """from flashbdev import bdev
import vfs
try:
 vfs.mount(bdev, '/')
except OSError:
 bdev.writeblocks(0, b'\\xff' * bdev.ioctl(5, 0))
 import inisetup
 inisetup.setup()
 print('made')"""


def _facts(device, code: str) -> dict:
    """The board's own report as JSON-ready values; an upload never fails for want of it."""
    try:
        value = ast.literal_eval(device.exec(code).decode("utf-8", "replace").strip())
    except Exception:
        return {}
    if not isinstance(value, dict):
        return {}
    return {key: item.hex(":") if isinstance(item, (bytes, bytearray)) else list(item) if isinstance(item, tuple)
            else item for key, item in value.items()}


# How long one raw REPL reply may take: a board on Wi-Fi answers later than one on USB.
_REPLY_SECONDS = 10.0
# Over USB an upload interrupts a running sketch for _STOP_SECONDS; if it does not stop, the board
# is restarted and interrupted for _BOOT_SECONDS while boot.py (often waiting for Wi-Fi) and main.py
# start. Each round waits _ROUND_SECONDS for the raw REPL banner.
_STOP_SECONDS = 5.0
_BOOT_SECONDS = 15.0
_ROUND_SECONDS = 0.7
# MicroPython prints this on its REPL when a WebREPL session ends (Serial Monitor's or a browser's).
# It can arrive in the middle of an upload; it is a note about that session, never a reply.
_DUPTERM_EOF = b"dupterm: EOF received, deactivating\r\n"


class _ReplReplies:
    """mpremote's raw REPL exchanges, found by their markers instead of by fixed-size reads.

    mpremote reads exactly two bytes after asking for raw-paste mode. A reply that came late
    (WebREPL on a busy network) or text that came first (MicroPython's note that a WebREPL
    session ended) made it print the reply, ``b'R\\x01\\x80\\x00\\x01'``, and stop with
    "could not enter raw repl", although the board had accepted the request. Here every reply
    is searched for in what arrives within ``_REPLY_SECONDS``, and text in front of it is the
    board's own output, kept as SERIAL lines.
    """

    def _byte(self, deadline: float, what: str) -> bytes:
        while True:
            try:
                waiting = self.serial.inWaiting()
            except ConnectionError as error:
                raise TransportError(f"{self.device_name} closed its connection before it would {what}.") from error
            # A pseudo-terminal does not report waiting bytes; its read waits up to the port's timeout.
            if waiting or self.is_pty:
                data = self.serial.read(1)
                if data:
                    return data
            if getattr(self.serial, "ended", False):
                raise TransportError(f"{self.device_name} closed its connection before it would {what}.")
            if time.monotonic() >= deadline:
                raise TransportError(f"{self.device_name} did not {what} in time.")
            time.sleep(0.002)

    def _wait_for(self, markers: tuple[bytes, ...], what: str, *, echo: bool = True,
                  seconds: float = _REPLY_SECONDS) -> bytes:
        """Read until one of ``markers`` arrives and return it; earlier text is the board's output."""
        deadline = time.monotonic() + seconds
        data = bytearray()
        try:
            while True:
                data += self._byte(deadline, what)
                for marker in markers:
                    if data.endswith(marker):
                        del data[-len(marker):]
                        return marker
        finally:
            if echo:
                self._echo(bytes(data))

    @staticmethod
    def _echo(data: bytes) -> None:
        # Protocol bytes (a late raw-paste window grant, say) are not output.
        text = data.replace(_DUPTERM_EOF, b"").translate(None, bytes(range(1, 7))).decode("utf-8", "replace")
        for line in text.splitlines():
            if line.strip():
                print("SERIAL " + line, flush=True)

    def enter_raw_repl(self, soft_reset=True, timeout_overall=_REPLY_SECONDS):
        if soft_reset:
            return super().enter_raw_repl(soft_reset, timeout_overall)
        # A sketch that catches the first Ctrl-C gets a second request.
        for attempt in range(2):
            self.serial.write(b"\r\x03")
            time.sleep(0.05)
            while self.serial.inWaiting():
                self.serial.read(self.serial.inWaiting())
            self.serial.write(b"\r\x01")
            try:
                self._wait_for((b"raw REPL; CTRL-B to exit\r\n",), "stop its sketch and open the raw REPL",
                               echo=False, seconds=timeout_overall / 2)
            except TransportError:
                if attempt:
                    raise
                continue
            self.in_raw_repl = True
            return

    def exec_raw_no_follow(self, command):
        command_bytes = command if isinstance(command, bytes) else bytes(command, encoding="utf8")
        self._wait_for((b">",), "show the raw REPL prompt")
        if self.use_raw_paste:
            self.serial.write(b"\x05A\x01")
            reply = self._wait_for((b"R\x01", b"R\x00", b"w REPL; CTRL-B to exit\r\n>"),
                                   "answer the raw-paste request")
            if reply == b"R\x01":
                return self.raw_paste_write(command_bytes)
            # The board's MicroPython has no raw-paste mode: the plain raw REPL takes the command.
            self.use_raw_paste = False
        for start in range(0, len(command_bytes), 256):
            self.serial.write(command_bytes[start:start + 256])
            time.sleep(0.01)
        self.serial.write(b"\x04")
        self._wait_for((b"OK",), "accept the command")

    def raw_paste_write(self, command_bytes):
        deadline = time.monotonic() + _REPLY_SECONDS
        header = self._byte(deadline, "send its raw-paste window") + self._byte(deadline, "send its raw-paste window")
        window = struct.unpack("<H", header)[0]
        remain, sent, stray = window, 0, bytearray()
        try:
            while sent < len(command_bytes):
                deadline = time.monotonic() + _REPLY_SECONDS
                while remain == 0 or self.serial.inWaiting():
                    byte = self._byte(deadline, "accept more of the command")
                    if byte == b"\x01":
                        remain += window
                    elif byte == b"\x04":
                        # The board ended the paste early (an error it reports in the command's output).
                        self.serial.write(b"\x04")
                        return
                    else:
                        stray += byte
                block = command_bytes[sent:sent + remain]
                self.serial.write(block)
                remain -= len(block)
                sent += len(block)
            self.serial.write(b"\x04")
            self._wait_for((b"\x04",), "confirm the end of the command")
        finally:
            self._echo(bytes(stray))

    def follow(self, timeout, data_consumer=None):
        data, error = super().follow(timeout, data_consumer)
        return data.replace(_DUPTERM_EOF, b""), error


class PassiveTransport(_ReplReplies, SerialTransport):
    """Use mpremote's protocol with the app's idle DTR/RTS open and close."""

    def __init__(self, port: str):
        self.device_name = port
        self.in_raw_repl = self.mounted = False
        self.use_raw_paste = True
        self.is_pty = self._is_pty_device(port)
        self.serial = open_passive_serial(serial.Serial, port, MICROPYTHON_REPL_BAUD, timeout=1, write_timeout=2)

    def close(self):
        self.serial.close()

    def stop_sketch(self, seconds: float) -> None:
        """Interrupt round after round until the raw REPL opens, for up to ``seconds``.

        One or two Ctrl-C are not enough over USB: a board that is still starting (or that the
        port just restarted) may be in boot.py, where a sketch often waits for Wi-Fi. A Ctrl-C
        there ends boot.py and main.py starts right after it, so the next round stops main.py.
        """
        deadline = time.monotonic() + seconds
        while True:
            self.serial.write(b"\r\x03")
            time.sleep(0.1)
            while self.serial.inWaiting():
                self.serial.read(self.serial.inWaiting())
            self.serial.write(b"\r\x01")
            try:
                self._wait_for((b"raw REPL; CTRL-B to exit\r\n",), "stop its sketch and open the raw REPL",
                               echo=False, seconds=_ROUND_SECONDS)
            except TransportError:
                if time.monotonic() >= deadline:
                    raise
                continue
            self.in_raw_repl = True
            return

    def hard_reset(self) -> None:
        """Restart the board the way esptool's hard reset does: RTS holds EN low while DTR keeps
        GPIO0 high, so it boots its own firmware again. A board without a reset circuit ignores it."""
        self.serial.dtr = False
        set_rts(self.serial, True)
        time.sleep(0.1)
        set_rts(self.serial, False)


class _UploadWebReplLink(WebReplLink):
    """Give mpremote complete protocol reads and report a lost connection immediately."""

    def inWaiting(self) -> int:
        return self.in_waiting

    def read(self, size: int = 1) -> bytes:
        data = super().read(size)
        if len(data) == size:
            return data
        closed = self.ended
        self.close()
        if closed:
            raise WebReplError("The board closed its WebREPL session mid-reply.")
        raise WebReplError(f"Timed out waiting for a complete WebREPL reply from {self.port}.")


class WebReplTransport(_ReplReplies, SerialTransport):
    """mpremote's protocol over WebREPL, so a board on Wi-Fi takes the same uploads."""

    def __init__(self, host: str, password: str):
        self.device_name = host
        self.in_raw_repl = self.mounted = False
        self.use_raw_paste = True
        self.is_pty = False
        # A late raw-paste acknowledgement must stay in the same request.
        # mpremote interprets a short read as an unsupported raw-paste command.
        self.serial = _UploadWebReplLink(host, password, timeout=10)

    def close(self):
        self.serial.close()


def _network(port: str) -> bool:
    try:
        ip_address(port)
        return True
    except ValueError:
        return False


def _webrepl(host: str) -> WebReplTransport:
    # A session that just closed (Serial Monitor's) holds the board's one WebREPL until the board
    # notices; that takes a few seconds on a busy sketch.
    deadline = time.monotonic() + 8
    while True:
        try:
            device = WebReplTransport(host, os.environ.get("MCU_WEBREPL_PASSWORD", ""))
            break
        except AccessDenied:
            raise
        except WebReplError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1.0)
        except OSError as error:
            raise WebReplError(f"{host} did not answer WebREPL on port 8266 ({error}). Its sketch joins Wi-Fi and "
                               "starts webrepl; check that it runs and that this computer is on the same network.") from None
    try:
        device.enter_raw_repl(soft_reset=False)
    except (TransportError, ConnectionError) as error:
        device.close()
        raise WebReplError(f"{host} answered WebREPL, but its REPL did not stop the running sketch.") from error
    return device


def _raw_repl(port: str, wait: float) -> PassiveTransport:
    """Enter the raw REPL; for ``wait`` seconds keep trying while freshly written firmware
    re-enumerates its USB port and formats its filesystem on the first boot."""
    deadline = time.monotonic() + wait
    while True:
        try:
            device = PassiveTransport(port)
        except serial.SerialException:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)
            continue
        try:
            try:
                device.stop_sketch(_STOP_SECONDS)
            except TransportError:
                if device.is_pty:
                    raise
                # Restart the board as esptool does and keep interrupting while it boots, so the
                # upload reaches the REPL before main.py takes the port's input over.
                print("The sketch did not stop for the REPL; restarting the board to reach it while it starts.",
                      flush=True)
                device.hard_reset()
                device.stop_sketch(_BOOT_SECONDS)
            return device
        except TransportError as error:
            device.close()
            if time.monotonic() > deadline:
                raise NoRepl("The board did not answer as a MicroPython REPL.") from error


def _reopen(device: PassiveTransport, port: str) -> PassiveTransport:
    """A new link to the raw REPL after a stalled transfer, as a fresh upload would open it.

    Seen on Windows with USB-serial bridges: the first transfer after the port opens can stop
    getting the board's raw-paste window grants, while the same file goes through on the next
    link. Ctrl-D ends the stalled paste; the board drops that partial command."""
    try:
        device.serial.write(b"\x04")
        device.serial.flush()
    except Exception:
        pass
    device.close()
    time.sleep(0.3)
    return _raw_repl(port, 5)


def upload(port: str, chip: str, files: list[Path], *, wait: float = 0, check_build: bool = True) -> None:
    network = _network(port)
    device = _webrepl(port) if network else _raw_repl(port, wait)
    staged = []
    try:
        machine = device.eval("(__import__('sys').platform, __import__('os').uname().machine)")
        actual = re.sub(r"[^a-z0-9]", "", machine[1].rsplit(" with ", 1)[-1].casefold())
        if machine[0] != ("esp8266" if chip == "esp8266" else "esp32") or actual != chip:
            raise RuntimeError(f"The selected board uses {chip}, but the MicroPython device reports {machine[1]}.")
        facts = _facts(device, _FACTS)
        print("BOARD " + json.dumps(facts))
        print(f"Connected to {machine[1]} on {port}.")
        # Only MicroPython's generic builds are swapped; a board's own firmware is left alone.
        if (check_build and not network and chip == "esp32s3"
                and machine[1].startswith("Generic ESP32S3 module")
                and device.eval(_OCTAL_PSRAM) != ("Octal-SPIRAM" in machine[1])):
            raise WrongBuild(f"{machine[1]} does not match this ESP32-S3's PSRAM.")
        if not network and facts.get("fs") == 0:
            try:
                made = b"made" in device.exec(_MOUNT_OR_MAKE_FILESYSTEM)
            except TransportError as error:
                raise RuntimeError(f"The board's MicroPython has no filesystem, and none could be made: {error}") from None
            if made:
                print("The board's MicroPython could not read its filesystem (it called it corrupted), so a new, "
                      "empty one was made, as MicroPython does on its first start.", flush=True)
        token = uuid4().hex
        contents = [file.read_bytes() for file in files]
        # Every byte is written, then read back to verify it: the bar counts both passes.
        work, done = 2 * sum(map(len, contents)) or 1, 0
        # Fewer raw-REPL round trips than mpremote's 256 bytes; the ESP8266 compiles each chunk in little RAM.
        chunk = 512 if chip == "esp8266" else 4096

        def progress(label, name, count, size, base):
            print("PROGRESS " + json.dumps({"label": label, "file": name, "done": count, "size": size,
                                            "percent": round(100 * (base + count) / work, 1)}))

        here = Path.cwd().resolve()
        for index, (file, content) in enumerate(zip(files, contents)):
            staging = f"/.mcu-upload-{token}-{index}.tmp"
            # Files keep their folder below the upload's working folder: data/index.html -> /data/index.html.
            try:
                place = Path(file).resolve().relative_to(here).as_posix()
            except ValueError:
                place = Path(file).name
            staged.append((staging, "/" + place))
            start = done
            for attempt in range(2):
                done = start
                try:
                    progress("Writing", file.name, 0, len(content), done)
                    device.fs_writefile(staging, content, chunk_size=chunk,
                                        progress_callback=lambda count, size, base=done, name=file.name:
                                        progress("Writing", name, count, len(content), base))
                    done += len(content)
                    if device.fs_readfile(staging, chunk_size=chunk,
                                          progress_callback=lambda count, size, base=done, name=file.name:
                                          progress("Verifying", name, count, len(content), base)) != content:
                        raise RuntimeError(f"The device did not receive all bytes of {file.name}.")
                    done += len(content)
                    break
                except TransportError as error:
                    # Over Wi-Fi a stall is the network's; a second stall over USB is the board's.
                    if attempt or network or device.is_pty:
                        raise
                    print(f"{error} Opening the REPL again and writing {file.name} once more.", flush=True)
                    device = _reopen(device, port)
        # Dependencies are published before boot.py and main.py. Neither
        # entry point is replaced by a partially transferred file.
        made = set()
        while staged:
            staging, destination = staged[0]
            # Every folder above the file, outermost first: data/css/site.css needs /data, then /data/css.
            parts = destination.strip("/").split("/")[:-1]
            folders = ["/" + "/".join(parts[:depth]) for depth in range(1, len(parts) + 1)]
            folders = [folder for folder in folders if folder not in made]
            if folders:
                device.exec(f"import os\nfor d in {folders!r}:\n try:\n  os.mkdir(d)\n except OSError:\n  pass")
                made.update(folders)
            device.exec(f"import os\nos.rename({staging!r}, {destination!r})")
            staged.pop(0)
            print(f"Uploaded {destination.lstrip('/')}")
        # The filesystem after this upload, and the heap the stopped sketch held, after a collection.
        memory = {key: facts[key] for key in ("heap_used", "heap_free") if key in facts}
        print("MEMORY " + json.dumps(dict(memory, **_facts(device, _FILESYSTEM))))
        device.exit_raw_repl()
        prompt = device.read_until(1, b">>> ", timeout=2, timeout_overall=3)
        if not prompt.endswith(b">>> "):
            raise RuntimeError("Files were uploaded. Press the board’s Reset button to run main.py.")
        # Ctrl-D in friendly REPL starts main.py. In raw REPL it skips main.py.
        device.serial.write(b"\x04")
        try:
            banner = device.read_until(1, b"soft reboot\r\n", timeout=3, timeout_overall=4)
        except ConnectionError:
            banner = b""
        # A soft reboot also ends the board's WebREPL session: its close confirms the restart.
        if not (banner.endswith(b"soft reboot\r\n") or (network and device.serial.ended)):
            raise RuntimeError("Files were uploaded. The board’s restart could not be confirmed.")
        for line in banner.decode("utf-8", "replace").splitlines():
            if line.strip():
                print("SERIAL " + line)
        # Keep early boot output while the workspace is waiting for the port.
        deadline = time.monotonic() + (0 if network else 0.15)
        output = bytearray()
        while time.monotonic() < deadline and len(output) < 8192:
            waiting = device.serial.in_waiting
            if waiting:
                output.extend(device.serial.read(min(waiting, 8192 - len(output))))
            else:
                time.sleep(0.01)
        if output:
            for line in output.decode("utf-8", "replace").splitlines():
                print("SERIAL " + line)
    finally:
        if device.in_raw_repl and device.serial.is_open:
            try:
                if staged:
                    removals = "\n".join(
                        f"try:\n os.remove({path!r})\nexcept OSError:\n pass"
                        for path, _ in staged)
                    device.exec("import os\n" + removals)
                device.exit_raw_repl()
            except Exception:
                pass
        device.close()


if __name__ == "__main__":
    arguments = sys.argv[1:]
    # After writing firmware the board takes a moment to start MicroPython.
    after_flash = arguments[:1] == ["--after-flash"]
    port, chip, *names = arguments[1:] if after_flash else arguments
    try:
        # Right after flashing, the build was chosen from the chip's eFuses: it is not checked twice.
        upload(port, chip, [Path(name) for name in names], wait=30 if after_flash else 0,
               check_build=not after_flash)
    except AccessDenied:
        # 4 has the workspace try its next WebREPL password, or ask for one: not a failure yet.
        raise SystemExit(4)
    except WrongBuild as error:
        print(f"MicroPython upload paused. {error}", file=sys.stderr)
        raise SystemExit(5)  # 5 asks the workspace to write the build for the chip's PSRAM, then upload.
    except Exception as error:
        print(f"MicroPython upload failed. {error}", file=sys.stderr)
        # 3 asks the workspace to write MicroPython firmware and upload again.
        raise SystemExit(3 if isinstance(error, NoRepl) and not after_flash else 1)
