"""The window's engine, whose circuit runs in a process of its own from Play until Stop.

While the circuit is off, everything happens here as in `sim/engine.py`. Play hands the circuit over to the program in
`sim/circuit_process.py`: its parts, wires and programs. From then on what the window asks of the engine goes there, and
what a person can see comes back in frames, which `sim/mirror.py` puts into the parts and nets that the window draws.
Stop brings the circuit home. Where that program does not start, or with MCU_SIM_CORE set to `window`, the circuit runs
in the window's own program."""

from __future__ import annotations

import os
import pickle
import subprocess
import sys
import threading
import time
from collections import deque
from functools import partial
from pathlib import Path

from . import host, mirror
from .circuit_process import keep_program, receive
from .engine import SimulatorEngine
from .mirror import Seen, ShownChip, ShownLight, state_of

PROGRAM = Path(__file__).with_name("circuit_process.py")
STARTS_WITHIN = 15.0  # seconds until it has to answer for the first time
SILENT = 20.0  # seconds without an answer after which it hangs


class CircuitLost(Exception):
    """The circuit's process ended or hangs."""


class Link:
    """The circuit's process, and what goes to and fro."""

    def __init__(self):
        # Without a console window, and apart from whatever Python packages this computer has.
        quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if host.WINDOWS else {}
        self._process = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-X", "utf8", str(PROGRAM)], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **quiet)
        self.pid = self._process.pid
        host.leash(self.pid)
        self.lost, self.reason = False, ""
        self.frames = deque()  # what came and is not in the window's parts yet, in order
        self._writing, self._number, self._asked = threading.Lock(), 0, {}
        self._came = threading.Condition()
        self.looked = None  # when the window last came for the frame that it asked for and that is still to come
        self.silent = 0.0  # seconds that it waits for it by now
        threading.Thread(target=self._read, name="circuit-process", daemon=True).start()

    def _read(self) -> None:
        while (data := receive(self._process.stdout)) is not None:
            kind, number = data[:1], int.from_bytes(data[1:5], "big")
            if kind == b"X":
                self.reason = pickle.loads(memoryview(data)[5:])
                break
            if kind == b"F":
                self.frames.append((number, data))
                if not number:
                    self.looked = None
            with self._came:
                asked = self._asked.pop(number, None)
                if asked is not None:
                    asked.append(data)
                    self._came.notify_all()
            if asked is not None and callable(asked[0]):
                asked[0](data)
        self.lost = True
        with self._came:
            self._came.notify_all()

    def _send(self, how: str, name="", arguments=(), options=None, waiter=None) -> int:
        with self._writing:
            self._number = number = self._number % 0xFFFFFFFF + 1
            if waiter is not None:
                self._asked[number] = waiter
            message = pickle.dumps((how, number, name, arguments, options or {}), 5)
            try:
                self._process.stdin.write(len(message).to_bytes(4, "big") + message)
                self._process.stdin.flush()
            except (OSError, ValueError):
                self.lost = True
        if self.lost:
            raise CircuitLost
        return number

    def tell(self, name, *arguments, **options) -> None:
        """Let it do something, without waiting for it."""
        self._send("tell", name, arguments, options)

    def request(self, how: str, name: str, *arguments, within=SILENT, **options) -> tuple:
        """Let it do something and wait until it did. Returns the number and the answer."""
        waiter = [None]
        number, over = self._send(how, name, arguments, options, waiter), time.monotonic() + within
        with self._came:
            while len(waiter) == 1:
                if self.lost or not self._came.wait(over - time.monotonic()) and len(waiter) == 1:
                    raise CircuitLost
        return number, waiter[1]

    def ask(self, name: str, *arguments, **options):
        """The answer to a question, for any thread. It moves nothing in the window."""
        value, problem = pickle.loads(memoryview(self.request("ask", name, *arguments, **options)[1])[5:])
        if problem is not None:
            raise problem
        return value

    def ask_later(self, name: str, *arguments, then) -> None:
        """The same without waiting. ``then`` gets the answer on another thread, or never."""
        def came(data):
            value, problem = pickle.loads(memoryview(data)[5:])
            if problem is None:
                then(value)
        self._send("ask", name, arguments, None, [came])

    def look(self) -> None:
        """Ask for the next frame, unless it is still to come."""
        now, since = time.monotonic(), self.looked
        self.looked = now
        if since is not None:
            self.silent += min(now - since, 1.0)  # a computer that slept for hours was not waiting
            if self.silent > SILENT:
                raise CircuitLost
        else:
            self.silent = 0.0
            self._send("look")

    def close(self) -> None:
        self.lost = True
        try:
            self._process.kill()
            self._process.wait(2)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            self._process.stdin.close()
        except OSError:
            pass


def _there(name: str):
    """A function of the engine that happens where the circuit is, and shows at once what it did."""
    here = getattr(SimulatorEngine, name)

    def call(self, *arguments, **options):
        if self.away:
            try:
                return self._call(name, *arguments, **options)
            except CircuitLost:
                self._lose()
        return here(self, *arguments, **options)
    return call


def _told(name: str):
    """The same for what comes many times a second, which must not keep the window waiting."""
    here = getattr(SimulatorEngine, name)

    def tell(self, *arguments, **options):
        if self.away:
            try:
                return self._link.tell(name, *arguments, **options)
            except CircuitLost:
                self._lose()
        return here(self, *arguments, **options)
    return tell


def _asked(name: str):
    """The same for the radio's thread, which waits for the answer and leaves the window alone."""
    here = getattr(SimulatorEngine, name)

    def ask(self, *arguments):
        if self.away:
            try:
                return self._link.ask(name, *arguments)
            except CircuitLost:
                pass  # the window notices it too, and brings the circuit home
        return here(self, *arguments)
    return ask


class OwnCoreEngine(SimulatorEngine):
    def __init__(self, *arguments, **options):
        self.shown = {}
        self._link, self._home, self._paths = None, {}, {}
        self._starting, self._wanted = None, os.environ.get("MCU_SIM_CORE") != "window"
        self._pace, self._lines = (1.0, False), ({}, {})
        self._amps, self._folder, self._sampling = {}, None, set()
        super().__init__(*arguments, **options)

    # ── its process ──────────────────────────────────────────────────────────
    def prepare(self) -> None:
        """Start the process ahead of Play, on a thread of its own."""
        if self._wanted and self._link is None and self._starting is None:
            self._starting = threading.Thread(target=self._start, name="circuit-start", daemon=True)
            self._starting.start()

    def _start(self) -> None:
        try:
            link = Link()
        except OSError:
            return
        try:
            link.ask("pid", within=STARTS_WITHIN)
            self._link = link
        except CircuitLost:
            link.close()

    def _ready(self) -> bool:
        """Whether there is a process that can take the circuit."""
        if self._link is not None and self._link.lost:
            self._drop()
        self.prepare()
        if self._starting is not None:
            self._starting.join()
            self._starting = None
        return self._link is not None

    def _drop(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            link.close()

    def close(self) -> None:
        self.away = False
        if self._starting is not None:
            self._starting.join(STARTS_WITHIN)
        self._drop()

    # ── there and back ───────────────────────────────────────────────────────
    def set_live(self, live) -> None:
        if live == self.live:
            return
        if live and self._ready():
            try:
                self._go()
                return
            except CircuitLost:
                self._return(None)
        if self.away:
            try:
                self._return(self._call("leave"))
            except CircuitLost:
                self._lose()
        else:
            super().set_live(live)

    def _go(self) -> None:
        self.take_input()  # a slider that somebody moved just before Play
        self._folder = self.files._project()
        plan = {"boards": dict(self.board_keys), "parts": [(part.KIND, uid, state_of(part)) for uid in self.part_order if (part := self.parts.get(uid))],
                "wires": list(self.wires), "amps": self._amps, "held": set(self.esp_held), "lines": self._lines, "pace": self._pace,
                "usb": frozenset(self.board_keys if self._usb_boards is None else self._usb_boards),
                "programs": {uid: keep_program(uno) for uid, uno in self.unos.items() if uno.machine is not None},
                "revision": self.hub.wire_style_revision + 1, "folder": self._folder, "made": set(self.files._made)}
        self._paths, self.hub.part_branches = self.hub.part_branches, {}
        self._home = {uid: (uno.machine, uno.light, uno.flash) for uid, uno in self.unos.items()}
        for uno in self.unos.values():
            if uno.machine is not None:
                uno.machine = ShownChip(hasattr(uno.chip, "lights"))
            uno.light = ShownLight()
        self._sampling.clear()
        self.away = self.live = self.hub.live = True
        self.hub.half_waves = lambda: self.shown.get("waves", {})
        self.hub.net_amps = partial(mirror.net_amps, self.hub)
        self._link.looked = None  # Stop left the last question without an answer
        self._call("begin", plan)

    def _return(self, kept) -> None:
        """Take the circuit back as the last frame shows it, and switch it off. ``kept`` is what its boards hold."""
        programs = kept["programs"] if kept else {}
        shown, self._home = self._home, {}
        self.away = self.running = False
        self.files._made |= kept["made"] if kept else set()
        changed = []
        for uid, uno in self.unos.items():
            machine, light, flash = shown.get(uid, (None, None, b""))
            image, eeprom = programs.get(uid, (uno.flash, None))
            if uno.machine is not None and (machine is None or image != getattr(machine.cpu, "flash", flash)):
                changed.append((uno, image))
                if machine is None:  # its program came while the circuit ran. Its wires and serial lines need a chip as they go off
                    machine = uno.chip(bytearray(image.ljust(uno.chip.FLASH_BYTES, b"\xff")))
            uno.machine, uno.light = machine if uno.machine is not None else None, light or uno.light
            if machine is not None and eeprom is not None:
                machine.eeprom.mem[:] = eeprom
        for part in self.parts.values():
            for chip in (part, getattr(part, "slot", None)):
                if isinstance(getattr(chip, "image", None), mirror.ShownCard):
                    chip.image = None  # its file is closed already
        self.shown.clear()
        for name in ("half_waves", "net_amps"):
            self.hub.__dict__.pop(name, None)
        self.hub.part_branches = self._paths
        self.hub._charging, self.hub._charging_nets, self.hub._equations = {}, {}, {}
        super().set_live(False)
        self._hang_up()  # a pin that was let go looks like the start of a byte
        for uno, image in changed:
            self._build_machine(uno, bytearray(image.ljust(uno.chip.FLASH_BYTES, b"\xff")))
            if (eeprom := programs.get(uno.uid, (b"", None))[1]) is not None:
                uno.machine.eeprom.mem[:] = eeprom

    def _lose(self) -> None:
        """The process is gone, so the circuit comes home without what only it knew, and stands still."""
        if not self.away:
            return
        reason = self._link.reason if self._link is not None else ""
        self._drop()
        self._return(None)
        self.emit("circuit_lost", reason=reason)

    # ── to and fro ───────────────────────────────────────────────────────────
    def _tell(self, name, *arguments) -> None:
        try:
            self._link.tell(name, *arguments)
        except CircuitLost:
            self._lose()

    def _call(self, name, *arguments, **options):
        number, _ = self._link.request("call", name, *arguments, **options)
        return self._take(number)

    def _take(self, wanted=0):
        """Put the frames that came into the parts, in order. Returns what the call with this number gave."""
        found = None
        while self._link is not None and self._link.frames:
            number, data = self._link.frames.popleft()
            value, problem, frame = pickle.loads(memoryview(data)[5:])
            if "nets" in frame:
                mirror.show(self, frame)
            for event, data in frame["events"]:
                if event == "serial_tx":
                    for byte in data["byte"]:
                        self.emit(event, byte=byte, board_id=data["board_id"])
                else:
                    self.emit(event, **data)
            self.cpu_seconds = frame.get("cpu", 0.0)
            if number and number == wanted:
                found = value, problem
        if found is not None and found[1] is not None:
            raise found[1]
        return found and found[0]

    def look(self) -> None:
        """Bring the window's parts up to date. The window calls this before each picture, holding its lock."""
        if not self.away:
            return
        link = self._link
        try:
            if link.lost:
                raise CircuitLost
            self._take()
            if self.away and (folder := self.files._project()) != self._folder:
                self._folder = folder
                link.tell("folder", folder)
            if self.away:
                link.look()
        except CircuitLost:
            self._lose()

    # ── what the window asks for ─────────────────────────────────────────────
    start, stop, reset = _there("start"), _there("stop"), _there("reset")
    unload_firmware, set_flash = _there("unload_firmware"), _there("set_flash")
    reset_esp_circuit, change_part = _there("reset_esp_circuit"), _there("change_part")
    press, hold, press_button, hold_reset_button = _there("press"), _there("hold"), _there("press_button"), _there("hold_reset_button")
    set_slider, feed_serial, send_line = _told("set_slider"), _told("feed_serial"), _told("send_line")
    program_chip, drop_upload = _told("program_chip"), _told("drop_upload")
    esp_i2c, esp_spi, esp_spi_readers = _asked("esp_i2c"), _asked("esp_spi"), _asked("esp_spi_readers")

    def refresh_power(self, *, regroup=True) -> None:
        if self.away:
            self._refresh_there()
        else:
            super().refresh_power(regroup=regroup)

    _refresh_there, _pace_there = _there("refresh_power"), _there("paced")
    _load_there, _wire_there, _plug_there = _there("load_firmware"), _there("set_wires"), _there("set_usb_power")

    def set_usb_power(self, boards) -> None:
        self._plug_there(frozenset(boards))
        self._usb_boards = frozenset(boards)

    def load_firmware(self, path, *, board_id=None, **options) -> dict:
        away, found = self.away, self._load_there(path, board_id=board_id, **options)
        if away and self.away:
            uno = self.unos[self.uno_id if board_id is None else board_id]
            uno.firmware_path, uno.firmware_format = str(path), found["format"]
        return found

    @property
    def board_amps(self) -> dict:
        return self._amps

    @board_amps.setter
    def board_amps(self, amps: dict) -> None:
        changed, self._amps = amps != self._amps, amps
        if changed and self.away:
            self._tell("set_amps", amps)

    def hold_esp(self, uid, down) -> None:
        super().hold_esp(uid, down)
        if self.away:
            self._tell("hold_esp", uid, down)

    def paced(self, speed, circuit_active) -> None:
        changed, self._pace = (speed, circuit_active) != self._pace, (speed, circuit_active)
        if changed:
            self._pace_there(speed, circuit_active)

    def post(self, fn) -> None:
        """The circuit's process does what it is told between two steps, so nothing has to wait here."""
        if self.away:
            fn()
        else:
            super().post(fn)

    def set_serial_lines(self, sends, reads) -> None:
        changed, self._lines = (sends, reads) != self._lines, (sends, reads)
        super().set_serial_lines(sends, reads)
        if changed and self.away:
            self._tell("set_serial_lines", sends, reads)

    def sample_esp(self, uid, state, pixels, answer) -> bool:
        if not self.away:
            return super().sample_esp(uid, state, pixels, answer)
        if uid in self._sampling:
            return False

        def came(found):
            drive, groups = found
            self._sampling.discard(uid)
            if self.air is not None:
                self.air.join(uid, groups)
            answer(drive)

        self._sampling.add(uid)
        try:
            self._link.ask_later("sample_esp", uid, state, pixels, self.air is not None and self.air.listens(uid), then=came)
        except CircuitLost:
            self._lose()
            return False
        return True

    # ── another circuit ──────────────────────────────────────────────────────
    def replace_circuit(self, *arguments, **options) -> None:
        """Another circuit altogether, so the one that runs is switched off first."""
        self.set_live(self.live and not self.away)
        super().replace_circuit(*arguments, **options)

    # A person can change a circuit that is paused. Then both sides change, and what stays keeps its state.
    def change_circuit(self, parts, wires, board_keys) -> None:
        if not self.away:
            super().change_circuit(parts, wires, board_keys)
            return
        parts, boards = list(parts), dict(self.unos)
        plan = [part.id if self.parts.get(part.id) is part else (part.KIND, part.id, state_of(part)) for part in parts]
        self._exchange(parts, board_keys)
        for uid, uno in self.unos.items():
            if boards.get(uid) is not uno:  # a new board, whose chip Stop has to make
                self._home[uid], uno.light = (None, uno.light, b""), ShownLight()
        self.wires = list(wires)
        self.hub.part_branches = {uid: paths for uid, paths in self.hub.part_branches.items() if uid in self.parts}
        try:
            self._call("change_circuit", plan, self.wires, dict(board_keys))
        except CircuitLost:
            self._lose()

    def configure_boards(self, keys) -> None:
        if self.away:
            self.change_circuit(self.parts.values(), self.wires, keys)
        else:
            super().configure_boards(keys)

    def add_part(self, part) -> None:
        if self.away:
            self.change_circuit([*self.parts.values(), part], self.wires, self.board_keys)
        else:
            super().add_part(part)

    def remove_part(self, part_id) -> None:
        if self.away:
            self.change_circuit([part for uid, part in self.parts.items() if uid != part_id],
                                [wire for wire in self.wires if part_id not in (wire[0][0], wire[1][0])], self.board_keys)
        else:
            super().remove_part(part_id)

    def set_wires(self, wires, *, keep=True) -> None:
        if self.away:
            self.wires = list(wires)
            self._wire_there(self.wires)
        else:
            super().set_wires(wires, keep=keep)

    # ── what the window reads ────────────────────────────────────────────────
    def measure(self):
        return self.shown.get("seen") or Seen() if self.away else super().measure()

    @property
    def undervolt(self) -> dict:
        return self.shown.get("undervolt", {}) if self.away else super().undervolt

    @property
    def overloads(self) -> dict:
        return self.shown.get("overloads", {}) if self.away else super().overloads

    def usb_reading(self, uid) -> str:
        return self.shown.get("usb", {}).get(uid, "") if self.away else super().usb_reading(uid)
