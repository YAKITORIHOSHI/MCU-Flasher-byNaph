"""Incremental, clipboard-safe decoding of serial device bytes."""
from __future__ import annotations

import codecs
import re
import time

# Everything that is not shown exactly as received. ESC/BEL stay with the display.
_SPECIAL = re.compile("[\x00-\x06\x08\x0b-\x1a\x1c-\x1f\x7f-\x9f  \udc80-\udcff]")

_STARTUP_BAUD = 74880


def startup_noise(platform: str, baud: int) -> float:
    """The most bytes a monitor at ``baud`` reads for a character of an ESP8266's startup message; 0 for none.

    The chip's boot ROM prints at 74880 baud at every reset, whatever rate the sketch uses. At that rate the
    message is text; at any other it arrives as unreadable bytes before the sketch's first line.
    """
    rate = int(baud or 0) / _STARTUP_BAUD
    return rate if str(platform or "").lower() == "espressif8266" and abs(rate - 1) > 0.04 else 0.0


class SerialTextDecoder:
    """Preserve UTF-8 across reads and expose undecodable bytes explicitly.

    ESC/BEL are left for the display's incremental terminal-control parser.
    CRLF is one line ending; a standalone CR is visible in an append-only log.
    Only the codec's incomplete character (at most three bytes) and one CR can
    be retained here, independently of how long a device runs without a newline.

    With ``collapse``, a run of unreadable bytes (a wrong baud rate, a resetting
    board, a floating line) shows its first few bytes as \\xNN and then one
    counted summary instead of screens of escapes. Readable text ends the run and
    is never dropped; isolated control bytes are always shown.

    ``startup`` (``startup_noise``) is set for an ESP8266. A burst the size of its startup message that ends in
    readable text, or that follows a restart the app made (``expect_startup``), becomes one line that says so.
    Anything longer, slower or repeated is reported like other unreadable data: a wrong baud rate still shows.
    """

    NOISE_SHOWN = 8       # Escapes shown before a run is summarized.
    READABLE_RUN = 12     # Consecutive readable characters that end a run.
    SUMMARY_DELAYS = (1.0, 5.0, 15.0, 60.0)  # Summaries while a run keeps going.
    QUIET = 0.4           # Silence after which text following a first run is shown.
    LONG_QUIET = 2.0      # Silence that always shows it, however noisy the line was.
    STARTUP_CHARS = 100, 400   # An ESP8266's startup message, about 220 characters, with room on both sides.
    STARTUP_SECONDS = 1.0      # Longer noise is no startup message, which takes about 0.05 s.
    STARTUP_PAUSE = 0.03       # The sketch starts at least this long after the message's last byte.
    STARTUP_EXPECTED = 3.0     # How long after the app restarts the board its startup message may begin.
    STARTUP_AFTER = 64         # Readable characters that come first when the app did not restart the board.

    def __init__(self, *, collapse: bool = False, startup: float = 0.0, clock=time.monotonic):
        self._decoder = codecs.getincrementaldecoder("utf-8")("surrogateescape")
        self._pending_cr = False
        self.invalid_bytes = 0
        self.collapse = bool(collapse)
        self._clock = clock
        self._noise = 0          # Unreadable units in the current run.
        self._readable = self.STARTUP_AFTER  # Readable characters since the last one; a new connection starts clean.
        self._hidden = 0         # Bytes not shown yet in this run.
        self._held = ""          # Readable text waiting to prove the run ended.
        self._summaries = 0
        self._next_summary = 0.0
        self._last_noise = 0.0
        self._last_char = "\n"
        self.startup = float(startup)
        self._burst: list[tuple[str, int]] = []  # A possible startup message: (escape, bytes) or (readable text, 0).
        self._burst_bytes = 0
        self._burst_text = 0     # Readable characters after its last unreadable byte,
        self._burst_parts = 0    # and the entries that hold them.
        self._burst_end = 0      # Where the sketch's text begins in it, once a pause has shown that.
        self._burst_began = self._burst_noise = self._burst_seen = 0.0
        self._startup_until = float("-inf")

    def expect_startup(self) -> str:
        """The app restarts the board now. Returns the text received before that, to show first."""
        if not self.startup:
            return ""
        output: list[str] = []
        self._replay_burst(output)
        self._end_run(output)
        self._startup_until = self._clock() + self.STARTUP_EXPECTED
        return "".join(output)

    def feed(self, data: bytes, *, final: bool = False) -> str:
        decoded = self._decoder.decode(data, final=final)
        output: list[str] = []
        position = 0
        if self._pending_cr and decoded:
            self._pending_cr = False
            if decoded[0] == "\n":
                position = 1
                self._text("\n", output)
            else:
                self._unreadable("\\x0d", 1, output)
        for match in _SPECIAL.finditer(decoded, position):
            start = match.start()
            if start < position:
                continue  # The line feed of a CRLF was consumed with its CR.
            if start > position:
                self._text(decoded[position:start], output)
            position = match.end()
            char = match.group()
            code = ord(char)
            if char == "\r":
                if position >= len(decoded):
                    self._pending_cr = True
                elif decoded[position] == "\n":
                    position += 1
                    self._text("\n", output)
                else:
                    self._unreadable("\\x0d", 1, output)
            elif 0xDC80 <= code <= 0xDCFF:
                self._unreadable(f"\\x{code - 0xDC00:02x}", 1, output)
            elif code < 0x80:
                self._unreadable(f"\\x{code:02x}", 1, output)
            else:
                # Valid Unicode controls differ from undecodable single bytes.
                self._unreadable(f"\\u{code:04x}", len(char.encode("utf-8")), output)
        if position < len(decoded):
            self._text(decoded[position:], output)
        if final:
            if self._pending_cr:
                self._pending_cr = False
                self._unreadable("\\x0d", 1, output)
            self._end_burst(output)
            self._end_run(output)
        return "".join(output)

    def idle(self) -> str:
        """Text to show when the device goes quiet, such as a prompt after noise.

        A noisy line pauses between bursts. Waiting for real quiet keeps one stray
        readable byte per burst from printing a summary every time.
        """
        output: list[str] = []
        if self._burst:
            if self._clock() - (self._burst_noise if self._burst_bytes else self._burst_seen) >= self.QUIET:
                self._end_burst(output)
            return "".join(output)
        if not self._hidden and not self._held:
            return ""
        now = self._clock()
        quiet = now - self._last_noise
        due = now >= self._next_summary
        if self._held and (quiet >= self.LONG_QUIET or (quiet >= self.QUIET and (due or not self._summaries))):
            self._summarize(output)
            held, self._held = self._held, ""
            self._emit(held, output)
        elif self._hidden and due:
            self._summarize(output)
        return "".join(output)

    def _emit(self, text: str, output: list[str]) -> None:
        if text:
            output.append(text)
            self._last_char = text[-1]

    def _text(self, text: str, output: list[str]) -> None:
        now = self._clock() if self.startup else 0.0
        if self._burst or now < self._startup_until and self._opens_burst(now):
            if not self._burst_end and self._burst_bytes and now - self._burst_seen > self.STARTUP_PAUSE:
                # Some of the message's bytes look readable: the few right before the pause are its last ones,
                # unless they make a line, which the sketch sent while the reader was held up.
                tail = "".join(part for part, _ in self._burst[len(self._burst) - self._burst_parts:])
                line = "\n" in tail and len(tail.strip()) > 1
                self._burst_end = len(self._burst) - (self._burst_parts if line else 0)
                self._burst_text = len(tail) if line else 0
            self._burst_seen = now
            self._burst_parts += 1
            self._burst.append((text, 0))
            self._burst_text += len(text)
            if self._burst_text >= self.READABLE_RUN:
                self._end_burst(output)
            return
        self._show_text(text, output)

    def _unreadable(self, shown: str, size: int, output: list[str]) -> None:
        now = self._clock() if self.startup else 0.0
        if not self._burst and not self._opens_burst(now):
            self._show_unreadable(shown, size, output)
            return
        self._burst.append((shown, size))
        self._burst_bytes += size
        self._burst_text = self._burst_parts = self._burst_end = 0
        self._burst_noise = self._burst_seen = now
        if (self._burst_bytes > max(64, self.STARTUP_CHARS[1] * self.startup)
                or now - self._burst_began > self.STARTUP_SECONDS):
            self._replay_burst(output)

    def _opens_burst(self, now: float) -> bool:
        """Whether what arrives now can begin a startup message: on a clean line, or after the app's own restart."""
        if not (self.startup and self.collapse and not self._noise and not self._hidden and not self._held
                and (self._readable >= self.STARTUP_AFTER or now < self._startup_until)):
            return False
        self._burst_began = self._burst_seen = now
        self._burst_bytes = self._burst_text = self._burst_parts = self._burst_end = 0
        return True

    def _end_burst(self, output: list[str]) -> None:
        """Text, silence or the end of the stream follows a burst: a startup message becomes one line."""
        if not self._burst:
            return
        restarted = self._burst_began < self._startup_until
        end = self._burst_end or len(self._burst) - self._burst_parts
        text = "".join(part for part, _ in self._burst[end:])
        # A fast monitor reads one to several bytes for a character, a slow one a byte for several characters.
        least = 1 if restarted else max(self.NOISE_SHOWN + 1, self.STARTUP_CHARS[0] * min(self.startup, 1))
        if self._burst_bytes < least or not (restarted or self._burst_text >= self.READABLE_RUN):
            self._replay_burst(output)
            return
        count = sum(size or len(part.encode("utf-8", "surrogateescape")) for part, size in self._burst[:end])
        before, self._burst = self._burst[0], []
        if not before[1] and len(before[0]) > 2:  # The old program's last words, still on their way at the restart.
            count -= len(before[0].encode("utf-8", "surrogateescape"))
            self._show_text(before[0], output)
        self._startup_until = float("-inf")  # A restart has one startup message.
        self._readable = 0
        lead = "" if self._last_char == "\n" else "\n"
        plural = "" if count == 1 else "s"
        # Without text after it, the same bytes could also be a sketch's only line at another rate.
        hint = "" if len(text.strip()) > 1 else ". If no text follows, check the baud rate"
        self._emit(f"{lead}[ESP8266 startup message skipped: {count:,} byte{plural} at {_STARTUP_BAUD} baud{hint}]\n", output)
        self._show_text(text.removeprefix("\n"), output)

    def _replay_burst(self, output: list[str]) -> None:
        """Show a burst that is no startup message like any other data."""
        burst, self._burst = self._burst, []
        for part, size in burst:
            if size:
                self._show_unreadable(part, size, output)
            else:
                self._show_text(part, output)

    def _show_text(self, text: str, output: list[str]) -> None:
        self._readable += len(text)
        if not self._hidden and not self._held:
            if self._readable >= self.READABLE_RUN:
                self._noise = 0
            self._emit(text, output)
            return
        self._held += text
        if self._readable >= self.READABLE_RUN:
            self._end_run(output)

    def _show_unreadable(self, shown: str, size: int, output: list[str]) -> None:
        if size == 1 and shown >= "\\x80":
            self.invalid_bytes += 1  # Undecodable: a control byte is valid text.
        self._readable = 0
        if not self.collapse or self._noise < self.NOISE_SHOWN:
            self._noise += 1
            self._emit(shown, output)
            return
        # Characters between unreadable bytes are part of the same noise.
        now = self._last_noise = self._clock()
        if not self._hidden and not self._summaries:
            self._next_summary = now + self.SUMMARY_DELAYS[0]
        self._hidden += size + len(self._held.encode("utf-8", "surrogateescape"))
        self._held = ""
        if now >= self._next_summary:
            self._summarize(output)

    def _summarize(self, output: list[str]) -> None:
        """One counted line for bytes this run has not shown."""
        if not self._hidden:
            return
        count, self._hidden = self._hidden, 0
        lead = "" if self._last_char == "\n" else "\n"
        hint = " (check the baud rate)" if not self._summaries else ""
        plural = "" if count == 1 else "s"
        self._emit(f"{lead}[{count:,} unreadable byte{plural}{hint}]\n", output)
        self._summaries += 1
        delay = self.SUMMARY_DELAYS[min(self._summaries, len(self.SUMMARY_DELAYS) - 1)]
        self._next_summary = self._clock() + delay

    def _end_run(self, output: list[str]) -> None:
        summarized = bool(self._hidden)
        self._summarize(output)
        held, self._held = self._held, ""
        # The summary already ended its line; the noise's own line end adds nothing.
        self._emit(held.removeprefix("\n") if summarized else held, output)
        self._noise = self._summaries = 0
