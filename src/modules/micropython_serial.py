"""Deploy saved source bytes over MicroPython's raw REPL on one selected port."""
from __future__ import annotations

from pathlib import Path
import re
import sys
import time
from uuid import uuid4

import serial
from mpremote.transport_serial import SerialTransport

# The caller uses isolated Python, so the workspace cannot shadow this module.
sys.path.append(str(Path(__file__).resolve().parents[2]))
from main.core.constants import MICROPYTHON_REPL_BAUD
from main.core.monitor_connection import open_passive_serial


class PassiveTransport(SerialTransport):
    """Use mpremote's protocol with the app's idle DTR/RTS open and close."""

    def __init__(self, port: str):
        self.device_name = port
        self.in_raw_repl = self.mounted = False
        self.use_raw_paste = True
        self.is_pty = self._is_pty_device(port)
        self.serial = open_passive_serial(serial.Serial, port, MICROPYTHON_REPL_BAUD, timeout=1, write_timeout=2)

    def close(self):
        self.serial.close()


def upload(port: str, chip: str, files: list[Path]) -> None:
    device = PassiveTransport(port)
    staged = []
    try:
        device.enter_raw_repl(soft_reset=False)
        machine = device.eval("(__import__('sys').platform, __import__('os').uname().machine)")
        actual = re.sub(r"[^a-z0-9]", "", machine[1].rsplit(" with ", 1)[-1].casefold())
        if machine[0] != ("esp8266" if chip == "esp8266" else "esp32") or actual != chip:
            raise RuntimeError(f"The selected board uses {chip}, but the MicroPython device reports {machine[1]}.")
        print(f"Connected to {machine[1]} on {port}.")
        token = uuid4().hex
        for index, file in enumerate(files):
            staging = f"/.mcu-upload-{token}-{index}.tmp"
            staged.append((staging, "/" + file.name))
            content = file.read_bytes()
            device.fs_writefile(staging, content)
            if device.fs_readfile(staging) != content:
                raise RuntimeError(f"The device did not receive all bytes of {file.name}.")
        # Dependencies are published before boot.py and main.py. Neither
        # entry point is replaced by a partially transferred file.
        while staged:
            staging, destination = staged[0]
            device.exec(f"import os\nos.rename({staging!r}, {destination!r})")
            staged.pop(0)
            print(f"Uploaded {destination.lstrip('/')}")
        device.exit_raw_repl()
        prompt = device.read_until(1, b">>> ", timeout=2, timeout_overall=3)
        if not prompt.endswith(b">>> "):
            raise RuntimeError("Files were uploaded. Press the board’s Reset button to run main.py.")
        # Ctrl-D in friendly REPL starts main.py. In raw REPL it skips main.py.
        device.serial.write(b"\x04")
        banner = device.read_until(1, b"soft reboot\r\n", timeout=3, timeout_overall=4)
        if not banner.endswith(b"soft reboot\r\n"):
            raise RuntimeError("Files were uploaded. The board’s restart could not be confirmed.")
        for line in banner.decode("utf-8", "replace").splitlines():
            if line.strip():
                print("SERIAL " + line)
        # Keep early boot output while the workspace is waiting for the port.
        deadline = time.monotonic() + 0.15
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
        if device.in_raw_repl:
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
    try:
        upload(sys.argv[1], sys.argv[2], [Path(argument) for argument in sys.argv[3:]])
    except Exception as error:
        print(f"MicroPython upload failed. {error}", file=sys.stderr)
        raise SystemExit(1)
