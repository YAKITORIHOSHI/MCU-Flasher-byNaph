"""Build Console presentation for the MicroPython compiler and serial REPL."""
from __future__ import annotations

from pathlib import Path
import re
import time

from main.core.upload_log import show_target_board, target_board_fields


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


class MicroPythonBuildLog:
    def __init__(self, api, project, board, port):
        self.api = api
        self.project = project
        self.board = board
        self.port = port
        self.started = time.monotonic()
        self.stage = "Compilation"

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
        suffix = f" on {self.port}."
        if line.startswith("Connected to ") and self.port and line.endswith(suffix):
            self.write("  Connected to the MicroPython REPL", "success")
            model = line[len("Connected to "):-len(suffix)]
            self.api._print_info_box("Actual Board", [("Model", model), ("Port", self.port)])
            return
        if line.startswith(("Uploaded ", "Firmware saved to ")):
            tag = "success"
        elif re.match(r"(?:warning\b|cmake warning\b)", line, re.IGNORECASE):
            tag = "warning"
        elif re.match(r"(?:fatal error\b|error\b|cmake error\b|micropython upload failed\b)", line, re.IGNORECASE):
            tag = "error"
        else:
            tag = "info" if line.startswith(("Compiling ", "Preparing ", "Building ", "Installing ")) else "dim"
        self.write(f"  {line}", tag)

    def compiled(self, count, started):
        noun = "file" if count == 1 else "files"
        self.write(f"  Compiled {count} source {noun}", "success")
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
