"""Build Console presentation for the MicroPython compiler and serial REPL."""
from __future__ import annotations

import json
from pathlib import Path
import re
import time

from main.core.upload_log import UploadLog, progress_line, show_target_board, target_board_fields


def _size(count: int) -> str:
    """Flash and RAM in the units boards are sold in: 16 MB, 8 MB, 320 KB."""
    for unit, scale in (("MB", 1 << 20), ("KB", 1 << 10)):
        if count >= scale:
            return f"{count / scale:.1f}".removesuffix(".0") + f" {unit}"
    return f"{count} bytes"


def _usage(name: str, used: int, total: int, where: str) -> str:
    """PlatformIO's RAM/Flash row, as Arduino uploads print it, plus what MicroPython measured."""
    percent = 100 * used / total if total else 0.0
    bar = "=" * min(10, round(percent / 10))
    return f"  {name + ':':<6} [{bar:<10}] {percent:5.1f}% (used {used} bytes from {total} bytes) · {where}"


# The board's own filesystem at /, by MicroPython's class for it: ESP32 builds use LittleFS v2.
_FILESYSTEMS = {"VfsLfs2": "LittleFS", "VfsLfs1": "LittleFS v1", "VfsFat": "FAT"}


def _data_size(files) -> str:
    return _size(sum(Path(path).stat().st_size for path in files))


def _data_summary(files) -> str:
    """'data/ (3 files, 12 KB)', as an Arduino sketch's LittleFS rows count its data/ folder."""
    return f"data/ ({len(files)} file{'' if len(files) == 1 else 's'}, {_data_size(files)})"


def _board_rows(facts: dict) -> list[tuple[str, str]]:
    """What the connected board reported about itself, not the selected board's catalog entry."""
    rows = []
    if facts.get("version"):
        rows.append(("MicroPython", str(facts["version"])))
    cpu = facts.get("cpu")
    cpu = cpu[0] if isinstance(cpu, list) and cpu else cpu
    if isinstance(cpu, int) and cpu > 0:
        rows.append(("CPU", f"{cpu / 1e6:g} MHz"))
    if isinstance(facts.get("flash"), int) and facts["flash"] > 0:
        rows.append(("Flash Size", _size(facts["flash"])))
    heap = facts.get("heap_used", 0) + facts.get("heap_free", 0)
    if heap:
        rows.append(("RAM", f"{_size(heap)} heap"))
    if isinstance(facts.get("fs"), int) and facts["fs"] > 0:
        kind = _FILESYSTEMS.get(facts.get("vfs"))
        rows.append(("Filesystem", _size(facts["fs"]) + (f" {kind}" if kind else "")))
    if facts.get("id"):
        rows.append(("MAC Address" if len(str(facts["id"])) == 17 else "Unique ID", str(facts["id"])))
    return rows


class MicroPythonCompileError(RuntimeError):
    def __init__(self, filename: str, returncode: int, lines: tuple[str, ...]):
        self.filename = filename
        self.lines = lines
        super().__init__(f"mpy-cross could not compile {filename} (exit code {returncode}).")

    def diagnostic(self) -> tuple[int, str] | None:
        if len(self.lines) < 2:
            return None
        file = re.fullmatch(r'File "(.+)", line (\d+)(?:, in .+)?', self.lines[-2])
        message = self.lines[-1]
        if (file is not None and Path(file[1].replace("\\", "/")).name == self.filename
                and re.match(r"(?:\w+Error|\w*Exception):", message)):
            return int(file[2]), message
        return None


# pip's informational lines that only name a folder or file on this PC.
_PIP_PATH_LINE = re.compile(r"(?:Looking in (?:links|indexes):|Requirement already satisfied:|"
                            r"Processing (?:[A-Za-z]:[\\/]|/|\\\\|\.{1,2}[\\/]))", re.IGNORECASE)


class MicroPythonBuildLog:
    def __init__(self, api, project, board, port):
        self.api = api
        self.project = project
        self.board = board
        self.port = port
        self.started = time.monotonic()
        self.stage = "Compilation"
        self._facts = {}
        self._esptool = None
        self._connections = 0
        self._connected = "  Connected to the MicroPython REPL"

    def _connection_key(self):
        return f"{getattr(self.api, '_op_session_id', 0)}:micropython-connection-{self._connections}"

    def connecting(self, text, connected="  Connected to the MicroPython REPL"):
        """One row per connection attempt: "Connecting…" now, replaced in place by its "Connected" line."""
        self._connections += 1
        self._connected = connected
        self.api.emit("console:log", {"text": text, "tag": "magenta", "newline": True,
                                      "progress_key": self._connection_key()})

    def esptool(self, info, port, speed):
        """Show the firmware write as every ESP upload shows it: the chip's box and one
        replace-in-place bar, not esptool's line per block."""
        self._esptool = UploadLog(self.api, info, self.board, port, speed, backend="esptool")
        if str(info.get("platform") or "").lower() == "espressif32":
            # ESP-IDF's three images, not Arduino's four (MicroPython has no boot_app0).
            self._esptool.use_images((("bootloader", "Bootloader", "bootloader.bin"),
                                      ("partitions", "Partitions", "partition-table.bin"),
                                      ("firmware", "Firmware", "micropython.bin")))

    def esptool_done(self):
        self._esptool = None

    def write(self, text, tag="info"):
        self.api.emit("console:log", {"text": text, "tag": tag, "newline": True})

    def progress(self, action):
        self.api.emit("console:progress", {"action": action})

    def heading(self, action, tool, *, stage, activity):
        self.stage = stage
        self.started = time.monotonic()
        self.write("")
        self.write("=" * 50, "header")
        self.write(f"   {action} ({tool})", "header")
        self.write("=" * 50, "header")
        if self.project is not None:
            self.write(f"  Sketch : {self.project}", "dim")
        self.write(f"  Tool   : {tool}", "dim")
        self.progress(activity)

    def target(self, info, *, port="", speed="", protocol=""):
        if not self.board:
            return
        fields = target_board_fields(dict(info, framework="micropython", upload_protocol=protocol), self.board,
                                     upload=bool(protocol), port=port, upload_speed=speed)
        if protocol == "MicroPython REPL" and speed:
            fields[-1] = ("Upload Speed", f"{speed} baud (MicroPython REPL)")
        # The firmware's board ID, not the devkit kept for the Schematic's pinout.
        fields = [("Target", info["micropython_board"]) if key == "Target" and info.get("micropython_board")
                  else (key, value) for key, value in fields]
        show_target_board(self.api, fields)

    def report(self, line):
        if line.startswith("SERIAL "):
            self.api.emit("serial:log", {"text": line[7:], "tag": "serial", "newline": True, "stream": False})
            return
        if self._esptool is not None and self._esptool.consume(line):
            return
        if line.startswith(("MicroPython upload failed. ", "MicroPython upload paused. ")):
            return  # The workspace reports the reason once, in its failure or recovery line.
        if _PIP_PATH_LINE.match(line):
            return  # pip's notes name folders on this PC (the wheel store, site-packages): never shown.
        if line.startswith(("BOARD ", "MEMORY ", "PROGRESS ")):
            kind, _, value = line.partition(" ")
            try:
                value = json.loads(value)
            except ValueError:
                value = None
            if isinstance(value, dict):
                getattr(self, "_" + kind.lower())(value)
                return
        suffix = f" on {self.port}."
        if line.startswith("Connected to ") and self.port and line.endswith(suffix):
            details = {"progress_key": self._connection_key()} if self._connections else {}
            self.api.emit("console:log", {"text": self._connected, "tag": "success", "newline": True, **details})
            model = line[len("Connected to "):-len(suffix)]
            self.api._print_info_box("Actual Board", [("Model", model), *_board_rows(self._facts), ("Port", self.port)])
            return
        if line.startswith("Uploaded data/"):
            tag = "littlefs"
        elif line.startswith(("Uploaded ", "Firmware saved to ")):
            tag = "success"
        elif re.match(r"(?:warning\b|cmake warning\b)", line, re.IGNORECASE):
            tag = "warning"
        elif re.match(r"(?:fatal error\b|error\b|cmake error\b|micropython upload failed\b)", line, re.IGNORECASE):
            tag = "error"
        else:
            tag = "info" if line.startswith(("Compiling ", "Preparing ", "Building ", "Installing ")) else "dim"
        self.write(f"  {line}", tag)

    def _board(self, facts):
        self._facts = facts

    def _progress(self, step):
        try:
            percent, done, size = float(step["percent"]), int(step["done"]), int(step["size"])
            detail = f"{step['file']} · {_size(done)} of {_size(size)}"
        except (KeyError, TypeError, ValueError):
            return
        text, tag = progress_line(str(step.get("label", "Writing")), percent, detail)
        self.api.emit("console:log", {"text": text, "tag": tag, "newline": True,
                                      "progress_key": f"{getattr(self.api, '_op_session_id', 0)}:upload-progress"})

    def _memory(self, memory):
        """RAM and flash use as Arduino uploads show them: the heap the stopped sketch held, and the files."""
        used, free = memory.get("heap_used"), memory.get("heap_free")
        if isinstance(used, int) and isinstance(free, int) and used + free:
            self.write(_usage("RAM", used, used + free, "MicroPython heap while the sketch was stopped"))
        total, left = memory.get("fs"), memory.get("fs_free")
        if isinstance(total, int) and isinstance(left, int) and total:
            self.write(_usage("Flash", total - left, total, "files on the board's filesystem"))

    def compiled(self, count, started, *, data=()):
        noun = "file" if count == 1 else "files"
        self.write(f"  Compiled {count} source {noun}", "success")
        if data:
            self.write(f"  {_data_summary(data)} goes to the board's /data folder with the sketch.", "littlefs")
        duration = f"{time.monotonic() - started:.2f}s"
        self.api._print_info_box("Compilation Time Breakdown", [("Total Elapsed Time", duration)])
        self.write(f"  Compilation successful! ({duration})", "success")

    def uploaded(self, started, *, files=None):
        duration = f"{time.monotonic() - started:.2f}s"
        fields = [("Result", "Written and verified" if files is not None else "Firmware uploaded")]
        if files is not None:
            fields += [("Written", f"{files} source {'file' if files == 1 else 'files'}"), ("Restart", "MicroPython soft reboot")]
        self.write("  Upload successful!", "success")
        self.api._print_info_box("Upload Time", [*fields, ("Upload Time", duration)])

    def data_written(self, data):
        """data/ as an Arduino sketch's LittleFS section shows it: on MicroPython the files go to the
        board's own filesystem, one by one, each read back to verify it."""
        if not data:
            return
        kind = _FILESYSTEMS.get(self._facts.get("vfs"))
        self.write("")
        for text in ("=" * 50, f"   {(kind or 'File System').upper()} (data/)", "=" * 50):
            self.write(text, "littlefs_header")
        self.api._print_info_box(f"{kind or 'File System'} Upload", [
            ("Result", "Written and verified"),
            ("Files", f"{len(data)} from data/ ({_data_size(data)})"),
            ("Board Folder", "/data")], tag="littlefs_header")
        where = f"the board's {kind}" if kind else "the board"
        self.write(f"  {_data_summary(data)} written to /data on {where}.", "littlefs")

    def failed(self, error) -> str:
        diagnostic = error.diagnostic() if isinstance(error, MicroPythonCompileError) else None
        if diagnostic is not None:
            line, message = diagnostic
            location = f"{error.filename}:{line}"
            self.write(f"  Error at {location}", "error")
            self.write(f"      {message}", "error")
        else:
            if isinstance(error, MicroPythonCompileError):
                for line in error.lines:
                    self.write(f"  {line}", "error")
            self.write(f"  {error}", "error")
        self.write("")
        self.write(f"  {self.stage} FAILED after {time.monotonic() - self.started:.2f}s:", "error")
        if diagnostic is not None:
            self.write(" ISSUES LISTED BY FILE:", "error")
            self.write("─" * 50, "error")
            self.write(f"  {error.filename}", "warning")
            self.write(f"     • Line {line}: {message}", "error")
            self.write("─" * 50, "error")
            return f"{location}: {message}"
        return str(error)
