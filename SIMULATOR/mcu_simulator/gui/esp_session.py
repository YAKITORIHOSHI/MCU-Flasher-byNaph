"""One window-owned QEMU process, with QMP and UART0 on loopback.

QMP does not use the process's pipes: QEMU for Windows garbles commands there that arrive close together."""

from __future__ import annotations

import json
import tempfile
import threading
import time
from pathlib import Path
from queue import SimpleQueue

from PySide6.QtCore import QObject, QProcess, QSignalBlocker, Signal
from PySide6.QtNetwork import QAbstractSocket, QHostAddress, QTcpServer

from sim import host
from sim.esp32 import EspBoard, prepare_flash, qemu_executable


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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = "empty"
        self.filename = ""
        self._prepared = None
        self._folder = None
        self._board = None
        self._uart = None
        self._serial = bytearray()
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
        self.rgb = {}  # the colour last sent to an RGB LED, for each pin, as 0xGGRRBB

        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._attach_uart)
        self._monitor = None
        self._monitor_server = QTcpServer(self)
        self._monitor_server.newConnection.connect(self._attach_monitor)
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._process.readyRead.connect(self._read_messages)
        self._process.errorOccurred.connect(self._process_error)
        self._process.finished.connect(self._process_finished)

    @property
    def can_control(self) -> bool:
        return self._negotiated and self.state in ("running", "paused", "stopped") and not self._command

    @property
    def can_send(self) -> bool:
        return (self.state == "running" and not self._command and self._uart is not None
                and self._uart.state() == QAbstractSocket.SocketState.ConnectedState)

    @property
    def gpio_ready(self) -> bool:
        return self._gpio_version != 0

    def load(self, board: EspBoard, path: Path, storage=None) -> None:
        self.close()
        self._serial.clear()
        self.state = "preparing"
        self.filename = path.name
        self._board = board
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
            if (version not in (1, 2) or clock < 0 or len(channels) > 49 or (version == 1 and channels)
                    or not all(0 <= mask < (1 << 49) for mask in (output, high, up, down))):
                raise ValueError
            pwm, rgb = {}, {}
            for channel in channels:
                pin, period, on = map(int, channel.split(","))
                if period == 0 and 0 <= pin < 49 and 0 < on < 1 << 24:
                    rgb[pin] = on
                    continue
                if not (0 <= pin < 49 and 0 < on < period < (1 << 63)) or pin in pwm:
                    raise ValueError
                pwm[pin] = (on / period, 1_000_000_000 / period)
        except (AttributeError, ValueError):
            self._lose_gpio("This QEMU build cannot connect the ESP32's pins. " + host.SETUP_HINT)
            return
        self._gpio_version, self.rgb = version, rgb
        if probing or (self.state == "running" and not self._command):
            self.gpio_sample.emit((clock, output, high, up, down, pwm))
        if probing:
            self._execute("cont")

    def _launch(self, executable: Path, folder: tempfile.TemporaryDirectory) -> None:
        self._folder = folder
        if not self._server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0):
            self._fail(f"Could not open the virtual UART: {self._server.errorString()}")
            return
        if not self._monitor_server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0):
            self._fail(f"Could not open the emulator's control port: {self._monitor_server.errorString()}")
            return
        uart = f"tcp:127.0.0.1:{self._server.serverPort()},server=off"
        monitor = f"tcp:127.0.0.1:{self._monitor_server.serverPort()},server=off,nodelay=on"
        args = ["-machine", self._board.machine, "-display", "none", "-monitor", "none",
                "-nic", "none", "-qmp", monitor, "-serial", uart, "-S",
                "-drive", "file=flash.bin,if=mtd,format=raw"]
        if self._board.machine == "esp32c3":
            args += ["-icount", "3"]
        if self._board.machine == "esp32s3":
            args += ["-m", "8M"]
        roms = executable.parents[1] / "share" / "qemu"
        if roms.is_dir():
            args += ["-L", str(roms)]  # QEMU for Windows looks only in the folder of its program
        self.state = "starting"
        self._deadline = time.monotonic() + 8.0
        self._process.setWorkingDirectory(folder.name)
        self._process.start(str(executable), args)
        self.changed.emit()

    def _attach_monitor(self) -> None:
        self._monitor = self._monitor_server.nextPendingConnection()
        self._monitor_server.close()
        self._monitor.setSocketOption(QAbstractSocket.SocketOption.LowDelayOption, 1)
        self._monitor.readyRead.connect(self._read_qmp)
        self._read_qmp()

    def _attach_uart(self) -> None:
        self._uart = self._server.nextPendingConnection()
        self._server.close()
        self._uart.readyRead.connect(self._read_uart)
        self._uart.disconnected.connect(self.changed)
        self._read_uart()
        self.changed.emit()

    def _read_uart(self) -> None:
        self._serial.extend(bytes(self._uart.readAll()))
        del self._serial[:-65536]

    def take_serial(self) -> bytes:
        output = bytes(self._serial)
        self._serial.clear()
        return output

    def send(self, data: bytes) -> None:
        if self.can_send and self._uart.bytesToWrite() < 65536:
            self._uart.write(data)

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
            self._serial.clear()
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
                    self.rgb = {}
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
        self.rgb = {}
        with QSignalBlocker(self._process):
            if self._process.state() != QProcess.ProcessState.NotRunning:
                if self._negotiated:
                    self._monitor.write(b'{"execute":"quit"}\n')
                    self._monitor.flush()
                    self._process.waitForFinished(250)
                if self._process.state() != QProcess.ProcessState.NotRunning:
                    self._process.kill()
                    self._process.waitForFinished(500)
        self._monitor_server.close()
        if self._monitor is not None:
            self._monitor.readyRead.disconnect(self._read_qmp)
            self._monitor.abort()
            self._monitor.deleteLater()
            self._monitor = None
        self._server.close()
        if self._uart is not None:
            self._read_uart()
            self._uart.disconnected.disconnect(self.changed)
            self._uart.readyRead.disconnect(self._read_uart)
            self._uart.abort()
            self._uart.deleteLater()
            self._uart = None
        for server in (self._monitor_server, self._server):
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
