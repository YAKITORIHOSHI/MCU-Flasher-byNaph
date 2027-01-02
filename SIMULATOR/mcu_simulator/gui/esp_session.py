"""One window-owned QEMU process, with QMP and its UARTs on loopback.

QMP does not use the process's pipes: QEMU for Windows garbles commands there that arrive close together."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from queue import SimpleQueue

from PySide6.QtCore import QObject, QProcess, QSignalBlocker, Signal
from PySide6.QtNetwork import QAbstractSocket, QHostAddress, QTcpServer

from sim import host
from main.core.constants import MONITOR_BAUD_RATES
from sim.esp32 import EspBoard, prepare_flash, qemu_executable
from sim.uart import UARTS, likely_rate, received


def _prepare(result: SimpleQueue, board: EspBoard, path: Path, _storage=None) -> None:
    try:
        executable = qemu_executable(board)
        folder = tempfile.TemporaryDirectory(prefix="mcu-simulator-", ignore_cleanup_errors=True)
        try:
            prepare_flash(path, board, Path(folder.name) / "flash.bin")
        except (OSError, ValueError):
            folder.cleanup()
            raise
    except (OSError, ValueError) as exc:
        result.put(str(exc))
    else:
        result.put((executable, folder))


class EspSession(QObject):
    changed = Signal()
    failed = Signal(str)
    gpio_sample = Signal(object)
    gpio_unavailable = Signal(str)
    circuit_reset = Signal()
    uarts_changed = Signal()  # a sketch gave a UART other pins or another baud rate

    def __init__(self, parent=None, *, radio=None):
        """``radio`` makes the radio of the board for each start of the emulator."""
        super().__init__(parent)
        self._make_radio, self._radio = radio, None
        self.state = "empty"
        self.filename = ""
        self._prepared = None
        self._folder = None
        self._board = None
        self._uarts = {}  # number: its connection
        self._arrived = {}  # number: bytes whose baud rate is not known yet
        self._serial = []
        self._to_send = {}  # number: [(bytes, their baud rate or None), ...]
        self._named_rates = frozenset()  # numbers in the sketch that can be a baud rate
        self._asked = set()  # what QEMU's monitor has still to answer
        self._pins_at = 0.0
        self._pin_words = {}
        self.uarts = {}  # number: (TX, RX) as GPIO numbers. RX is None where only the wiring can tell
        self.rates = {}  # number: its baud rate
        self._qmp = b""
        self._messages = b""
        self._negotiated = False
        self._command = ""
        self._stopping = False
        self._deadline = 0.0
        self._gpio_version = 0
        self._gpio_deadline = 0.0
        self._drive_pending = False
        self._last_drive = None
        self._levels = 0, 0, {}  # which pins are outputs, which of them are HIGH, and their PWM
        self.pixels = {}  # what the sketch sent to the NeoPixels on each pin since the last look
        self.rgb = {}  # the first colour of that, for each pin that the sketch ever sent one on, as 0xGGRRBB

        self._servers = []
        for number in range(max(len(chip.bases) for chip in UARTS.values())):
            server = QTcpServer(self)
            server.newConnection.connect(lambda number=number: self._attach_uart(number))
            self._servers.append(server)
        self._monitor = None
        self._monitor_server = QTcpServer(self)
        self._monitor_server.newConnection.connect(self._attach_monitor)
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._process.readyRead.connect(self._read_messages)
        self._process.errorOccurred.connect(self._process_error)
        self._process.finished.connect(self._process_finished)
        if host.WINDOWS:
            self._process.started.connect(lambda: host.leash(self._process.processId()))

    @property
    def can_control(self) -> bool:
        return self._negotiated and self.state in ("running", "paused", "stopped") and not self._command

    @property
    def can_send(self) -> bool:
        return (self.state == "running" and not self._command and 0 in self._uarts
                and self._uarts[0].state() == QAbstractSocket.SocketState.ConnectedState)

    @property
    def gpio_ready(self) -> bool:
        return self._gpio_version != 0

    def load(self, board: EspBoard, path: Path, storage=None, source: str = "") -> None:
        self.close()
        self._forget_serial()
        self.state = "preparing"
        self.filename = path.name
        self._board = board
        self._named_rates = frozenset(map(int, re.findall(r"\b[1-9]\d{2,6}\b", source)))
        self._prepared = SimpleQueue()
        # The worker holds no Qt objects, so a slow file cannot delay closing the window.
        threading.Thread(target=_prepare, args=(self._prepared, board, path, storage),
                         name="esp32-flash-image", daemon=True).start()
        self.changed.emit()

    def poll(self) -> None:
        if self._prepared is not None and not self._prepared.empty():
            prepared = self._prepared.get_nowait()
            self._prepared = None
            if isinstance(prepared, str):
                self._fail(prepared)
            else:
                self._launch(*prepared)
        if self._deadline and time.monotonic() >= self._deadline:
            command = self._command or "startup"
            self._fail(f"QEMU timed out during {command}.{self._details()}")
        if self._gpio_deadline and time.monotonic() >= self._gpio_deadline:
            self._lose_gpio("QEMU stopped answering GPIO requests.")
        if self.state == "running" and not self._command and time.monotonic() >= self._pins_at:
            self._pins_at = time.monotonic() + .3
            for name, query in UARTS[self._board.machine].queries().items():
                self._ask(name, query)
            for number in self.uarts:
                self._ask_rate(number)

    def _ask(self, name, query) -> None:
        """Read registers of the chip. The answer comes back to _read_uart_registers()."""
        if name not in self._asked:
            self._asked.add(name)
            self._send_qmp("human-monitor-command", f"uart-{name}", {"command-line": query})

    def _ask_rate(self, number) -> None:
        self._ask(f"rate{number}", UARTS[self._board.machine].rate_query(number))

    def _read_uart_registers(self, name, reply) -> None:
        self._asked.discard(name)
        words = [int(word, 16) for word in re.findall(r"\b0x([0-9a-fA-F]{8})\b", str(reply.get("return", "")))]
        chip, before = UARTS[self._board.machine], (self.uarts, dict(self.rates))
        if name.startswith("rate"):
            number = int(name[4:])
            try:
                if rates := chip.rates(words):
                    self.rates[number] = likely_rate(rates, MONITOR_BAUD_RATES, self._named_rates)
            except IndexError:
                pass  # an answer without registers: the last known rate stays
            self._sort_serial(number)
            self._deliver(number)
        else:
            if words:
                self._pin_words[name] = words
            try:
                self.uarts = chip.ports(self._board.uart_pins, self._pin_words)
            except (KeyError, IndexError):
                pass  # an answer is still on its way, or came without registers
        if (self.uarts, self.rates) != before:
            self.uarts_changed.emit()

    def _sort_serial(self, number) -> None:
        """Keep what a UART sent together with the baud rate that it was sent at."""
        if data := self._arrived.pop(number, None):
            self._serial.append((number, self.rates.get(number), bytes(data[-65536:])))
            del self._serial[:-64]

    def lamps(self) -> dict:
        """How brightly the sketch lights the board's own LEDs, 0 to 1 for each."""
        if self._board is None:
            return {}
        output, high, pwm = self._levels
        levels = {name: pwm[pin][0] if pin in pwm else float(high >> pin & 1) for name, pin, _ in self._board.lamps if output >> pin & 1}
        return {name: levels[name] if lit else 1 - levels[name] for name, _, lit in self._board.lamps if name in levels}

    def _gpio_request(self, command, prop, identifier, **arguments) -> None:
        self._send_qmp(command, identifier, {"path": "gpio", "property": prop, **arguments})

    def poll_gpio(self) -> None:
        if self.gpio_ready and self.state == "running" and not self._command and not self._gpio_deadline:
            self._sample_gpio()

    def _sample_gpio(self) -> None:
        self._gpio_deadline = time.monotonic() + 5.0
        self._gpio_request("qom-get", "circuit-state", "gpio-state")

    def drive_gpio(self, high: int, low: int, analog: tuple) -> None:
        analog = analog if self._gpio_version == 2 else ()
        drive = high, low, analog
        if self.gpio_ready and not self._drive_pending and drive != self._last_drive:
            self._drive_pending = True
            self._last_drive = drive
            value = f"{high},{low}" + "".join(f";{pin},{mv}" for pin, mv in analog)
            self._gpio_request("qom-set", "circuit-drive", "gpio-drive", value=value)

    def _lose_gpio(self, message: str) -> None:
        self._gpio_version = 0
        self._gpio_deadline = 0.0
        self.gpio_unavailable.emit(message)
        if self.state == "starting":
            self._execute("cont")

    def _read_gpio(self, reply: dict) -> None:
        probing = self.state == "starting"
        self._gpio_deadline = 0.0
        try:
            gpio, *channels = reply.get("return", "").split(";")
            version, clock, output, high, up, down = map(int, gpio.split(","))
            if (version not in (1, 2) or clock < 0 or len(channels) > 98 or (version == 1 and channels)
                    or not all(0 <= mask < (1 << 49) for mask in (output, high, up, down))):
                raise ValueError
            pwm, pixels = {}, {}
            for channel in channels:
                pin, period, on = channel.split(",")
                pin, period = int(pin), int(period)
                if period == 0 and 0 <= pin < 49:  # colors, as hex
                    pixels[pin] = bytes.fromhex(on)
                    continue
                on = int(on)
                if not (0 <= pin < 49 and 0 < on < period < (1 << 63)) or pin in pwm:
                    raise ValueError
                pwm[pin] = (on / period, 1_000_000_000 / period)
        except (AttributeError, ValueError):
            self._lose_gpio("This QEMU build cannot connect the ESP32's pins. " + host.SETUP_HINT)
            return
        self._gpio_version = version
        self.pixels |= pixels
        self.rgb |= {pin: int.from_bytes(data[:3], "big") for pin, data in pixels.items() if len(data) >= 3}
        self._levels = output, high, pwm
        if probing or (self.state == "running" and not self._command):
            self.gpio_sample.emit((clock, output, high, up, down, pwm))
        if probing:
            self._execute("cont")

    def _launch(self, executable: Path, folder: tempfile.TemporaryDirectory) -> None:
        self._folder = folder
        servers = self._servers[:len(UARTS[self._board.machine].bases)]
        for server in servers:
            if not server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0):
                self._fail(f"Could not open the virtual UART: {server.errorString()}")
                return
        if not self._monitor_server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0):
            self._fail(f"Could not open the emulator's control port: {self._monitor_server.errorString()}")
            return
        monitor = f"tcp:127.0.0.1:{self._monitor_server.serverPort()},server=off,nodelay=on"
        try:
            self._radio = self._make_radio() if self._make_radio is not None else None
        except OSError as exc:
            self._fail(f"Could not open the board's virtual radio: {exc}")
            return
        args = ["-machine", self._board.machine, "-display", "none", "-monitor", "none",
                *(self._radio.options if self._radio is not None else ("-nic", "none")), "-qmp", monitor, "-S", "-drive", "file=flash.bin,if=mtd,format=raw"]
        for server in servers:
            args += ["-serial", f"tcp:127.0.0.1:{server.serverPort()},server=off"]
        if self._board.machine == "esp32c3":
            args += ["-icount", "3"]
        if self._board.machine == "esp32s3":
            args += ["-m", "8M"]
            if self._board.psram:  # eight data lines, as on the modules with 8 MB
                args += ["-global", "driver=ssi_psram,property=is_octal,value=true"]
        elif self._board.psram:
            args += ["-m", f"{self._board.psram}M"]
        roms = executable.parents[1] / "share" / "qemu"
        if roms.is_dir():
            args += ["-L", str(roms)]  # QEMU for Windows looks only in the folder of its program
        self.state = "starting"
        self._deadline = time.monotonic() + 8.0
        self._process.setWorkingDirectory(folder.name)
        leash = None if host.WINDOWS else shutil.which("setpriv")  # Linux ends it with this app then, however that ends
        self._process.start(*(leash, ["--pdeathsig", "KILL", str(executable), *args]) if leash else (str(executable), args))
        self.changed.emit()

    def _attach_monitor(self) -> None:
        self._monitor = self._monitor_server.nextPendingConnection()
        self._monitor_server.close()
        self._monitor.setSocketOption(QAbstractSocket.SocketOption.LowDelayOption, 1)
        self._monitor.readyRead.connect(self._read_qmp)
        self._read_qmp()

    def _attach_uart(self, number) -> None:
        uart = self._uarts[number] = self._servers[number].nextPendingConnection()
        self._servers[number].close()
        uart.readyRead.connect(lambda: self._read_uart(number))
        uart.disconnected.connect(self.changed)
        self._read_uart(number)
        self.changed.emit()

    def _read_uart(self, number) -> None:
        self._arrived.setdefault(number, bytearray()).extend(bytes(self._uarts[number].readAll()))
        if self._arrived[number] and self._negotiated:
            self._ask_rate(number)

    def take_serial(self) -> list[tuple]:
        """What the UARTs sent since the last call: [(number, baud rate or None, bytes), ...]."""
        output, self._serial = self._serial, []
        return output

    def send(self, data: bytes, number: int = 0, sent: float | None = None) -> None:
        """Bring bytes to a UART that were sent at the baud rate ``sent``. The UART's own rate is read first."""
        waiting = self._to_send.setdefault(number, [])
        if self.can_send and number in self._uarts and len(waiting) < 4096:
            waiting.append((bytes(data), sent))
            self._ask_rate(number)

    def _deliver(self, number) -> None:
        uart, waiting = self._uarts.get(number), self._to_send.pop(number, ())
        if self.can_send and uart is not None and uart.bytesToWrite() < 65536:
            for data, sent in waiting:
                uart.write(received(data, sent, self.rates.get(number)))

    def play(self) -> None:
        if self.can_control and self.state != "running":
            self._execute("cont")

    def pause(self) -> None:
        if self.can_control and self.state == "running":
            self._execute("stop")

    def stop(self) -> None:
        if self.can_control and self.state != "stopped":
            self._stopping = True
            self._execute("stop" if self.state == "running" else "system_reset")

    def reset(self) -> None:
        if self.can_control:
            self._forget_serial()
            self._execute("system_reset")

    def _execute(self, command: str) -> None:
        self._command = command
        self._deadline = time.monotonic() + 5.0
        self._send_qmp(command, command)
        self.changed.emit()

    def _send_qmp(self, command, identifier, arguments=None) -> None:
        payload = {"execute": command, "id": identifier}
        if arguments is not None:
            payload["arguments"] = arguments
        self._monitor.write(json.dumps(payload).encode() + b"\n")

    def _read_qmp(self) -> None:
        lines = (self._qmp + bytes(self._monitor.readAll())).split(b"\n")
        self._qmp = lines.pop()
        if len(self._qmp) > 65536:
            self._fail("QEMU returned an oversized monitor response.")
            return
        for line in lines:
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            if not isinstance(reply, dict):
                continue
            if "QMP" in reply and self.state == "starting" and not self._command:
                self._execute("qmp_capabilities")
            elif reply.get("id") == "gpio-state" and self._gpio_deadline:
                self._read_gpio(reply)
            elif str(reply.get("id")).startswith("uart-"):
                self._read_uart_registers(reply["id"][5:], reply)
            elif reply.get("id") == "gpio-drive":
                self._drive_pending = False
                if "error" in reply:
                    self._lose_gpio("QEMU rejected a circuit GPIO update.")
            elif self._command and reply.get("id") == self._command:
                command = self._command
                self._command = ""
                self._deadline = 0.0
                if "error" in reply:
                    self._fail(f"QEMU rejected {command}: {reply['error']['desc']}")
                    return
                if command == "qmp_capabilities":
                    self._negotiated = True
                    if self._board.gpio_pins:
                        self._sample_gpio()
                    else:
                        self._execute("cont")
                elif command == "cont":
                    self.state = "running"
                elif command == "stop":
                    self.state = "paused"
                    if self._stopping:
                        self._execute("system_reset")
                elif command == "system_reset":
                    self.pixels, self.rgb, self._levels = {}, {}, (0, 0, {})
                    if self._radio is not None:
                        self._radio.reset()
                    if self._stopping:
                        self._stopping = False
                        self.state = "stopped"
                    self.circuit_reset.emit()
                self.changed.emit()
            elif not self._command and self.state in ("running", "paused"):
                event = reply.get("event")
                if event in ("STOP", "RESUME"):
                    self.state = "running" if event == "RESUME" else "paused"
                    self.changed.emit()

    def _forget_serial(self) -> None:
        self._serial.clear()
        self._arrived.clear()
        self._to_send.clear()

    def _read_messages(self) -> None:
        self._messages = (self._messages + bytes(self._process.readAll()))[-8192:]

    def _details(self) -> str:
        detail = self._messages.decode("utf-8", "replace").strip()
        return f"\n{detail}" if detail else ""

    def _process_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._fail(f"Could not start QEMU: {self._process.errorString()}")

    def _process_finished(self, code: int, status: QProcess.ExitStatus) -> None:
        self._read_messages()
        if code == 0 and status == QProcess.ExitStatus.NormalExit and self._negotiated:
            name = self.filename
            self.close()
            self.filename = name
            self.state = "stopped"
            self.circuit_reset.emit()
            self.changed.emit()
        else:
            self._fail(f"QEMU exited ({code}).{self._details()}")

    def _fail(self, message: str) -> None:
        name = self.filename
        self.close()
        self.filename = name
        self.state = "error"
        self.changed.emit()
        self.failed.emit(message)

    def close(self) -> None:
        self._prepared = None
        self._deadline = 0.0
        self._gpio_deadline = 0.0
        self._gpio_version = 0
        self._drive_pending = False
        self._last_drive = None
        self.pixels, self.rgb, self._levels = {}, {}, (0, 0, {})
        with QSignalBlocker(self._process):
            if self._process.state() != QProcess.ProcessState.NotRunning:
                if self._negotiated:
                    self._monitor.write(b'{"execute":"quit"}\n')
                    self._monitor.flush()
                    self._process.waitForFinished(250)
                if self._process.state() != QProcess.ProcessState.NotRunning:
                    self._process.kill()
                    self._process.waitForFinished(500)
        if self._radio is not None:
            self._radio.close()
            self._radio = None
        self._monitor_server.close()
        if self._monitor is not None:
            self._monitor.readyRead.disconnect(self._read_qmp)
            self._monitor.abort()
            self._monitor.deleteLater()
            self._monitor = None
        for number, uart in self._uarts.items():
            self._arrived.setdefault(number, bytearray()).extend(bytes(uart.readAll()))
            self._sort_serial(number)
            with QSignalBlocker(uart):
                uart.abort()
            uart.deleteLater()
        self._uarts = {}
        self._asked.clear()
        self._pin_words = {}
        self.uarts, self.rates = {}, {}
        for server in self._servers:
            server.close()
        for server in (self._monitor_server, *self._servers):
            while server.hasPendingConnections():
                pending = server.nextPendingConnection()
                pending.abort()
                pending.deleteLater()
        if self._folder is not None:
            self._folder.cleanup()
            self._folder = None
        self._qmp = self._messages = b""
        self._command = ""
        self._stopping = False
        self._negotiated = False
        self.state = "empty"
        self.filename = ""
