"""Bounded parsing of PlatformIO's newline-free package progress."""
import codecs
import re


_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_UF2_ALREADY_INCLUDED = "Warning! An extra UF2 bootloader image is already added!"
_UF2_NOTICE = "UF2 bootloader image already included."


def known_builder_notice(text):
    """Recognize only the standalone upstream check that skips a second image."""
    text = _ANSI.sub("", text).strip()
    if text in (_UF2_ALREADY_INCLUDED, _UF2_NOTICE):
        return _UF2_NOTICE
    return None


def output_chunks(stream):
    """Read available pipe bytes without waiting for a line or a full buffer."""
    binary = getattr(stream, "buffer", None)
    if binary is not None and hasattr(binary, "read1"):
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while chunk := binary.read1(4096):
            yield decoder.decode(chunk)
        yield decoder.decode(b"", final=True)
    elif hasattr(stream, "read"):
        while chunk := stream.read(4096):
            yield chunk
    else:
        for line in stream:  # Legacy line iterators and isolated fixtures.
            yield line if line.endswith(("\r", "\n")) else line + "\n"


def board_tools_percent(block):
    """How far the longest setup step is, for the window's own bar; None for every other progress row, such as
    the few small packages before it: their 100% would use up the step's share."""
    match = re.match(r"  Preparing — board tools \(downloaded \S+ of (\d+) MB.*\n.* (\d+)%$", block)
    return int(match[2]) if match and int(match[1]) >= 50 else None


class PackageOutput:
    """Emit log/progress events; installation confirmation completes unpacking."""
    def __init__(self, emit):
        self.emit = emit
        self.item = "PlatformIO package"
        self.phase = None
        self.percent = None
        self.detail = ""  # Shown after the item, such as "2 of 3 done, 412 of 610 MB".
        self._shown_detail = ""
        self._line = []
        self._shortened = False
        self._escape = 0
        self._phase_progress = {}

    def feed(self, chunk):
        for char in chunk:
            if self._escape:
                if self._escape == 1:
                    self._escape = 2 if char == "[" else 0
                elif "@" <= char <= "~":
                    self._escape = 0
                continue
            if char == "\x1b":
                self._escape = 1
                continue
            if char in "\r\n":
                self._flush_line()
                continue
            if len(self._line) < 3000:
                self._line.append(char)
            else:
                self._shortened = True
            if char == "%" and not self._shortened:
                text = "".join(self._line).strip()
                if re.fullmatch(r"(?:Downloading|Unpacking)\s+\d+(?:\.\d+)?%", text, re.I) or (
                    self.phase and re.fullmatch(r"\d+(?:\.\d+)?%", text)
                ):
                    self._flush_line()

    def _flush_line(self):
        text = "".join(self._line).strip()
        self._line.clear()
        shortened = self._shortened
        self._shortened = False
        if text:
            # Leave room within the existing 3,000-character event budget.
            if shortened:
                suffix = " … [display shortened; full output in setup log]"
                text = text[:3000 - len(suffix)] + suffix
            self._record(text)

    def _finish_phase(self, *, log_completion=False, interrupted=False):
        if not self.phase:
            return
        self.emit("clear", "")
        if interrupted:
            detail = f" at {self.percent}%" if self.percent is not None else ""
            self.emit("warn", f"{self.phase} {self.item} interrupted{detail}")
            self.emit("status", f"{self.phase} interrupted{detail}")
            self._phase_progress.clear()
        elif log_completion:
            past = {"Downloading": "Downloaded", "Unpacking": "Unpacked",
                    "Copying": "Copied", "Verifying": "Verified"}.get(self.phase, self.phase)
            self.emit("ok", f"{past} {self.item} — 100%")
        self.phase, self.percent = None, None
        self.detail = self._shown_detail = ""

    def _progress(self, phase, percent):
        if percent is not None:
            percent = max(0, min(100, percent))
            key = (self.item, phase)
            previous = self._phase_progress.get(key)
            if previous is not None and percent < previous:
                return
            self._phase_progress[key] = percent
        unchanged = self.detail == self._shown_detail
        if phase == self.phase and (percent is None or (self.percent is not None and percent <= self.percent)):
            if unchanged:
                return  # Parallel downloads can report earlier percentages out of order.
            percent = self.percent  # New megabytes at the same percent still show.
        self.phase, self.percent = phase, percent
        self._shown_detail = self.detail
        label = f"  {phase} — {self.item}" + (f" ({self.detail})" if self.detail else "")
        if self.percent is not None:
            width = 30
            filled = round(width * self.percent / 100)
            label += "\n  " + "▰" * filled + "▱" * (width - filled) + f"  {self.percent}%"
        self.emit("progress", label)

    def _record(self, text):
        from src.modules.library_names import hide_library_paths
        text = hide_library_paths(text)  # A library by its name and version, never its folder.
        if notice := known_builder_notice(text):
            self.emit("dim", notice)
            return
        # The silent work between "Unpacking 100%" and "has been installed".
        if files := re.fullmatch(r"Package files: (Copying|Verifying) (\d+)%", text):
            self._progress(files[1], int(files[2]))
            return
        if archives := re.fullmatch(r"Preloaded package archives: (\d+)/(\d+) \((\d+)%\)(?:, (.+))?", text):
            self.item = "package archives"
            self.detail = f"{archives[1]} of {archives[2]} done" + (f", {archives[4]}" if archives[4] else "")
            self._progress("Downloading", int(archives[3]))
            return
        if tools := re.fullmatch(r"Board tools: (\d+)% \((.+)\)", text):
            if tools[1] == "100":
                self._finish_phase()
                self.emit("ok", text)
            else:
                self.item, self.detail = "board tools", tools[2]
                self._progress("Preparing", int(tools[1]))
            return
        manager = re.match(r"(?:Tool|Platform|Library) Manager:\s*(.*)", text, re.I)
        body = manager[1] if manager else text
        if re.match(r"Warning\b|Warning!", body, re.I):
            if manager and re.search(r"\bPackage Mirror:", body, re.I):
                self._finish_phase(interrupted=True)
            self.emit("warn", text)
        elif re.match(r"(?:Error\b|Offline bootstrap failed:|Traceback\b)", body, re.I):
            self._finish_phase(interrupted=True)
            self.emit("fail", text)
            self.emit("status", "Package preparation error — see setup log")
        elif manager and re.fullmatch(r".+\s+has been installed!?", body, re.I):
            self._finish_phase()
            self.emit("ok", text)
            self.item = "PlatformIO package"
        elif re.match(r"Successfully (?:installed|built)\b", body, re.I):
            self._finish_phase()
            self.emit("ok", text)
            self.item = "PlatformIO package"
        elif body.startswith(("Preparing builder ", "Still preparing builder ", "Preparing Zephyr Git modules")):
            self.emit("dim", text)
            self.emit("status", text)
        elif body.startswith("Builder ready:"):
            self.emit("ok", text)
        elif manager and re.match(r"Installing\s+", body, re.I):
            self._finish_phase()
            self.item = re.sub(r"^Installing\s+", "", body, flags=re.I)[:2000]
            self.emit("dim", text)
        elif match := re.fullmatch(r"(Downloading|Unpacking)(?:\s+(.+)|\.{3})?", text, re.I):
            percents = re.findall(r"(\d+(?:\.\d+)?)%", match[2] or "")
            self._progress(match[1].capitalize(), int(float(percents[-1])) if percents else None)
        elif self.phase and re.fullmatch(r"\d+(?:\.\d+)?%", text):
            self._progress(self.phase, int(float(text[:-1])))
        else:
            self.emit("dim", text)

    def finish(self, *, succeeded=False):
        self._flush_line()
        self._finish_phase(log_completion=succeeded and self.percent == 100,
                           interrupted=not succeeded and self.percent != 100)
