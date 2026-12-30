"""The program that a running circuit has for itself, so that it and the window's drawing never wait for each other.

`sim/own_core.py` starts it and talks to it over its standard input and output: a length in four bytes, then a pickle. It
holds one engine from Play until Stop, runs it at the pace of the clock, and answers with frames, see `sim/mirror.py`."""

from __future__ import annotations

import os
import pickle
import sys
import threading
import time
import traceback
from pathlib import Path
from queue import Empty, SimpleQueue

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sim.engine import EngineThread, Pace, SimulatorEngine
from sim.mirror import Watcher, put_state
from sim.part_files import PartFiles
from sim.parts import create_part

WORK = .004  # seconds of simulating before it looks at what the window wants
FRESH = .008  # seconds that it waits with a frame, which comes long enough before the window's next picture and shows more of it
LATE, SELDOM = .05, .02  # a circuit that is this far behind the clock makes fewer frames, and has more time for itself
SHARE = 5  # then it works at least this many times as long as it takes to make one


def send(stream, kind: bytes, number: int, value) -> None:
    data = kind + number.to_bytes(4, "big") + pickle.dumps(value, 5)
    stream.write(len(data).to_bytes(4, "big") + data)
    stream.flush()


def receive(stream) -> bytes | None:
    """The next message, or None when the other side is gone."""
    try:
        head = stream.read(4)
        data = stream.read(int.from_bytes(head, "big")) if len(head) == 4 else b""
    except (OSError, ValueError):
        return None
    return data if len(head) == 4 and len(data) == int.from_bytes(head, "big") else None


INPUT = {"press", "hold", "press_button", "hold_reset_button", "set_slider"}


class _Air:
    """Stands for the radio of the ESP32 boards, which stays with the window."""

    def __init__(self):
        self.groups, self.listening = {}, False

    def join(self, uid, groups) -> bool:
        self.groups[uid] = list(groups)
        return self.listening


class CircuitProcess:
    def __init__(self, stream):
        self._out, self._inbox = stream, SimpleQueue()
        self.engine = self._watcher = self._pace = None
        self._speed, self._active, self._folder = 1.0, False, None
        self._events, self._due = [], None  # when the frame goes that the window waits for
        self._takes = 0.0  # seconds to make one, lately

    # ── the circuit ──────────────────────────────────────────────────────────
    def begin(self, plan: dict) -> None:
        """Build the window's circuit once more, and switch it on."""
        engine = self.engine = SimulatorEngine(usb_power=False)
        engine.emit = self._note
        engine.air = _Air()
        self._folder = plan["folder"]
        engine.files = PartFiles(lambda: self._folder)
        engine.files._made |= plan["made"]
        engine.set_live(False)
        parts = [create_part(kind, uid, state["props"]) for kind, uid, state in plan["parts"]]
        for part, (_, _, state) in zip(parts, plan["parts"]):
            put_state(part, state)
        engine.replace_circuit(parts, plan["wires"], board_keys=plan["boards"])
        engine.board_amps, engine.esp_held = plan["amps"], plan["held"]
        for uid, (image, eeprom) in plan["programs"].items():
            uno = engine.unos[uid]
            uno.flash = image
            engine._build_machine(uno, bytearray(image.ljust(uno.chip.FLASH_BYTES, b"\xff")), keep_clock=True)
            uno.started = False
            if eeprom is not None:
                uno.machine.eeprom.mem[:] = eeprom
        engine.set_serial_lines(*plan["lines"])
        engine.hub.wire_style_revision = plan["revision"]
        engine.set_usb_power(plan["usb"])
        self._events = []  # the window knows this circuit already
        engine.set_live(True)
        self._speed, self._active = plan["pace"]
        self._pace, self._watcher = Pace(engine, WORK), Watcher(engine)

    def leave(self) -> dict:
        """Switch the circuit off for good. What outlasts that goes back: programs, EEPROMs and the files of the parts."""
        engine = self.engine
        kept = {"programs": {uid: keep_program(uno) for uid, uno in engine.unos.items() if uno.machine is not None},
                "made": engine.files._made}
        engine.set_live(False)  # closes the files of its parts
        return kept

    def change_circuit(self, plan, wires, board_keys) -> None:
        """Somebody changed the circuit while it is paused. ``plan`` has the names of the parts that stay, and how the new ones are."""
        parts = []
        for one in plan:
            if isinstance(one, str):
                parts.append(self.engine.parts[one])
            else:
                kind, uid, state = one
                parts.append(part := create_part(kind, uid, state["props"]))
                put_state(part, state)
        self.engine.change_circuit(parts, wires, board_keys)
        self._watcher = Watcher(self.engine)  # the next frame tells everything, also of a part that took over an old name

    def paced(self, speed, active) -> None:
        self._speed, self._active = speed, active

    def folder(self, path) -> None:
        """The project was saved, or saved elsewhere."""
        self._folder = path

    def set_amps(self, amps: dict) -> None:
        self.engine.board_amps = amps

    def sample_esp(self, uid, state, pixels, listening) -> tuple:
        engine, answers = self.engine, []
        engine.air.listening = listening
        engine.sample_esp(uid, state, pixels, answers.append)
        return answers[0], engine.air.groups.get(uid, [])

    def pid(self) -> int:
        return os.getpid()

    # ── the window ───────────────────────────────────────────────────────────
    def _note(self, event: str, **data) -> None:
        if event == "serial_tx" and self._events and self._events[-1][0] == event and self._events[-1][1]["board_id"] == data["board_id"]:
            self._events[-1][1]["byte"].append(data["byte"])
        else:
            self._events.append((event, data | {"byte": bytearray((data["byte"],))} if event == "serial_tx" else data))

    def _frame(self) -> dict:
        began = time.monotonic()
        frame = self._watcher.frame()
        self._takes += .2 * (time.monotonic() - began - self._takes)
        frame["events"], self._events = self._events, []
        frame["cpu"] = time.process_time()
        return frame

    def _obey(self, message: bytes) -> bool:
        how, number, name, arguments, options = pickle.loads(message)
        if how == "look":
            self._due = time.monotonic() + (0.0 if not self._active else FRESH if self._pace.behind < LATE else max(SELDOM, SHARE * self._takes))
            return True
        if how == "end":
            return False
        value, problem = None, None
        try:
            value = getattr(self if hasattr(type(self), name) else self.engine, name)(*arguments, **options)
        except Exception as error:
            problem = error if how != "tell" else None
        if name in INPUT:
            self.engine.take_input()
            self._due = time.monotonic()  # without being asked, so that a person sees at once what it does
        if how == "ask":
            send(self._out, b"A", number, (value, problem))
        elif how == "call":
            if not (self._active or self.engine.running):  # paused, so this may be the last picture for a while
                self._watcher.hurry()
            frame = self._frame() if name != "leave" else {"events": self._events}
            send(self._out, b"F", number, (value, problem, frame))
        if name == "leave":
            self.engine = self._watcher = self._pace = self._due = None
            self._events = []
        return True

    def _listen(self) -> None:
        while (message := receive(sys.stdin.buffer)) is not None:
            self._inbox.put(message)
        os._exit(0)  # the window is gone

    def run(self) -> None:
        sys.setswitchinterval(EngineThread.TURN)
        threading.Thread(target=self._listen, daemon=True).start()
        while True:
            rest = None if self._pace is None else self._pace.slice(self._speed, self._active)
            if rest and not (self._active or self.engine.running):
                rest = .05  # paused, and whatever comes from the window ends it
            if self._due is not None:
                if (left := self._due - time.monotonic()) <= 0:
                    self._due = None
                    send(self._out, b"F", 0, (None, None, self._frame()))
                else:
                    rest = left if rest is None else min(rest, left)
            try:
                message = self._inbox.get(rest != 0, rest)
                while True:
                    if not self._obey(message):
                        return
                    message = self._inbox.get_nowait()
            except Empty:
                pass


def keep_program(uno) -> tuple:
    """What a board holds without power: its program and its EEPROM."""
    machine = uno.machine
    eeprom = getattr(machine, "eeprom", None)
    # A micro:bit can write to its own flash, where MicroPython keeps its files.
    return bytes(getattr(machine.cpu, "flash", uno.flash)), None if eeprom is None else bytes(eeprom.mem)


def main() -> None:
    out, sys.stdout = sys.stdout.buffer, sys.stderr  # whatever prints here must not get between the messages
    try:
        CircuitProcess(out).run()
    except Exception:
        try:
            send(out, b"X", 0, traceback.format_exc())
        except OSError:
            pass
        os._exit(1)


if __name__ == "__main__":
    main()
