"""The circuit in a process of its own: what the window sees of it, Play and Stop, and what happens when it ends or hangs.
It needs Python only. Give it names, such as `parts`, for a part of it."""

from __future__ import annotations

import itertools
import os
import pickle
import re
import subprocess
import sys
import time
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.pop("MCU_SIM_CORE", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.append(str(Path(__file__).resolve().parents[3]))  # MCU Flasher's folder, which the window has there too

from sim import own_core
from sim.engine import SimulatorEngine
from sim.firmware import load_firmware
from sim.mirror import NOTHING, Seen, ShownChip, ShownLight, Watcher, show, state_of
from sim.own_core import OwnCoreEngine
from sim.part_files import PartFiles
from sim.parts import CATALOG, create_part
from sim.pinhub import MCU

SKETCHES = Path(__file__).parent / "sketches"
G, V = (MCU, "GND"), (MCU, "5V")


def fill(engine, parts, wires):
    engine.set_live(False)
    engine.replace_circuit([create_part(kind, uid, dict(props)) for uid, (kind, props) in parts.items()], wires, board_keys={MCU: "uno"})
    return engine


def play(engine):
    engine.set_live(True)
    engine.paced(1.0, True)
    engine.set_usb_power({MCU})
    engine.start({MCU})


def wait(engine, done, seconds=5.0) -> float:
    began = time.monotonic()
    while not done():
        assert time.monotonic() - began < seconds, f"it takes too long: {engine.parts} {engine.shown.keys()}"
        time.sleep(.005)
        engine.look()
    return time.monotonic() - began


def gone(pid) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(") ")[1][0] == "Z" if sys.platform != "win32" else not _runs(pid)
    except OSError:
        return True


def _runs(pid) -> bool:
    import ctypes
    kernel, code = ctypes.windll.kernel32, ctypes.c_ulong()
    handle = kernel.OpenProcess(0x1000, False, pid)
    found = bool(handle) and bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
    kernel.CloseHandle(handle)
    return found


def test_parts() -> None:
    """The window's copy of every kind of part tells and draws the same as the part that runs."""
    for kind in CATALOG:
        parts = {"x": (kind, {})}
        pins = list(create_part(kind, "x").terminals())
        wires = [(V if pin in ("VCC", "V+", "+", "VM", "VCC2") else G if pin in ("GND", "-", "K") else (MCU, 2 + at % 12), ("x", pin))
                 for at, pin in enumerate(pins) if not CATALOG[kind].GIVES or pin == "GND"][:14]
        real, window = fill(SimulatorEngine(), parts, wires), fill(OwnCoreEngine(), parts, wires)
        real.air = window.air = None
        real.load_firmware(SKETCHES / "parts.hex")
        real.set_live(True)
        real.start()
        window.away = window.live = window.hub.live = True
        window.unos[MCU].machine, window.unos[MCU].light = ShownChip(), ShownLight()
        watcher = Watcher(real)
        for step in range(4):
            real.run_slice(400_000)
            real.advance_stress(.025)
            watcher._slowly, watcher._measured = 0.0, None
            show(window, pickle.loads(pickle.dumps(watcher.frame(), 5)))
        ours, theirs = window.parts["x"], real.parts["x"]
        if not theirs.SHOWS_WAVE:
            for path in window.hub.part_branches.get("x", ()):
                path.flows, path._means = None, path.means  # it would only be right without a wave
        said = lambda part: repr({name: value for name, value in part.state().items() if name not in ("view", "nearby")})
        # An AC supply goes on by itself, so what it shows is of the same moment only right after the frame.
        assert said(ours) == said(theirs), (kind, said(ours)[:400], said(theirs)[:400])
        assert vars(ours).keys() == vars(theirs).keys(), kind
        for pin in pins:
            assert window.hub.term_net.keys() == real.hub.term_net.keys() and abs(
                window.hub.volts(("x", pin)) - real.hub.volts(("x", pin))) < 1e-9, (kind, pin)
        assert window.measure().part("x") == real.measure().part("x"), (kind, window.measure().part("x"), real.measure().part("x"))
        assert window.measure().board(MCU) == real.measure().board(MCU), (kind, step, window.measure().board(MCU), real.measure().board(MCU))
        assert window.alerts == real.alerts and window.usb_reading(MCU) == real.usb_reading(MCU), kind
        assert window.unos[MCU].machine.pin_info(13) == real.unos[MCU].machine.pin_info(13)
        assert window.hub.mcu == real.hub.mcu and window.board_power == real.board_power
        assert window.cpu_cycles() == real.cpu_cycles() and window.running
        window.away = False
        window.close()


NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?:e-?\d+)?")


def spelled(value):
    """A value with whatever its objects hold in place of where they lie."""
    if isinstance(value, dict):
        return {name: spelled(one) for name, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [spelled(one) for one in value]
    held = getattr(value, "__dict__", None) or {name: getattr(value, name) for name in getattr(type(value), "__slots__", ()) if hasattr(value, name)}
    return {type(value).__name__: spelled(held)} if held and " at 0x" in repr(value) else value


def memory(engine, uid) -> dict:
    """Everything that a part remembers and shows, as text."""
    part, hub, reading = engine.parts[uid], engine.hub, engine.measure().part(uid)
    worked_out = "_told", "measured", "reading", "glow", "rotor", *(["_amps"] if part.KIND == "ac-supply" else [])  # anew when somebody asks
    seen = {name: value for name, value in state_of(part).items() if name not in worked_out}
    seen["glow"] = {pin: (glow.now, glow.seen) for pin, glow in getattr(part, "glow", {}).items()}
    seen["turned"] = (part.rotor.place, part.rotor.wanted) if hasattr(part, "rotor") else None
    pins = {pin: (hub.volts((uid, pin)), hub.nets[hub.term_net[uid, pin]].level) for pin in part.terminals()}
    return {name: repr(spelled(value)) for name, value in {**seen, "its pins": pins, "its state": part.state(), "it reads": reading and reading.amps}.items()}


def changes(before, after) -> dict:
    """What is another now by more than a thousandth, which a leak through a switched-off transistor stays below."""
    def same(one, other):
        return NUMBER.sub("#", one) == NUMBER.sub("#", other) and all(
            abs(float(a) - float(b)) <= max(.001, .01 * abs(float(a))) for a, b in zip(NUMBER.findall(one), NUMBER.findall(other)))
    return {name: (before.get(name), after.get(name)) for name in before.keys() | after.keys()
            if not same(before.get(name, "-"), after.get(name, "-"))}


def test_edits() -> None:
    """A change of a paused circuit leaves every other part, and the sketch, exactly as they are."""
    beside = [(V, ("new-r", "1")), (("new-r", "2"), ("new-l", "A")), (("new-l", "K"), G)]
    for kind in CATALOG:
        parts, wires, free = {"x": (kind, {})}, [], iter(range(2, 13))
        pins = list(create_part(kind, "x").terminals())
        if "VCC" in pins and "V+" in pins or CATALOG[kind].GIVES:
            pins = [pin for pin in pins if pin in ("GND", "VCC")]
        for at, pin in enumerate(pins):  # every pin on a net of its own that something holds
            if pin in ("VCC", "V+", "+", "VM", "VCC2", "VCCA", "VCCB"):
                wires.append((V, ("x", pin)))
            elif pin in ("GND", "-", "K"):
                wires.append((G, ("x", pin)))
            else:
                parts[f"hold{at}"] = "resistor", {"ohms": 10_000.0}
                wires += [(("x", pin), (f"hold{at}", "1")), ((f"hold{at}", "2"), V if at % 2 else G)]
                if (number := next(free, None)) is not None:
                    wires.append(((MCU, number), ("x", pin)))
        engine = fill(SimulatorEngine(), parts, wires)
        engine.load_firmware(SKETCHES / "parts.hex")
        engine.set_live(True)
        engine.start()
        for _ in range(4):
            engine.run_slice(400_000)
            engine.advance_stress(.025)
        engine.start(set())  # Pause
        if kind in ("ic-l293d", "uln2003"):  # shortcut: at rest these two can read wrong until the circuit is solved again
            engine.contact_changed()
        before, cpu = memory(engine, "x"), engine.machine.cpu
        chip = cpu.pc, cpu.cycles, bytes(cpu.data)
        engine.add_part(create_part("led", "new-l"))
        engine.add_part(create_part("resistor", "new-r", {"ohms": 1000.0}))
        assert not (other := changes(before, memory(engine, "x"))), ("two more parts", kind, other)
        engine.set_wires([*wires, *beside])
        assert engine.measure().part("new-l").amps > .002, (kind, "a new LED lights up at once")
        assert not (other := changes(before, memory(engine, "x"))), ("three more wires", kind, other)
        engine.set_wires([*wires, *beside[:2]])
        assert engine.measure().part("new-l").amps < 1e-6 and not changes(before, memory(engine, "x")), ("a wire less", kind)
        engine.remove_part("new-l")
        engine.remove_part("new-r")
        assert not (other := changes(before, memory(engine, "x"))), ("two parts less", kind, other)
        assert chip == (cpu.pc, cpu.cycles, bytes(cpu.data)) and engine.machine.cpu is cpu, kind


def test_regulator() -> None:
    """The card of a regulator with a load, which reads its current from its net."""
    engine = fill(OwnCoreEngine(usb_power=False), {"p": ("dc-supply", {"voltage": 9.0}), "x": ("lm7805", {}), "l": ("resistor", {"ohms": 50.0, "watts": 1.0})},
                  [(("p", "V+"), ("x", "VCC")), (("p", "GND"), ("x", "GND")), (("x", "V+"), ("l", "1")), (("l", "2"), ("x", "GND"))])
    play(engine)
    wait(engine, lambda: abs(engine.parts["x"].state()["amps"] - .1) < 1e-3)
    engine.set_live(False)
    assert "net_amps" not in vars(engine.hub) and engine.parts["x"].state()["amps"] == 0
    engine.close()


def test_play_and_stop() -> None:
    """Play hands the circuit over, its values come back, and Stop leaves everything as it is without a process."""
    engine = OwnCoreEngine(usb_power=False)
    heard, text = [], bytearray()
    engine.on("serial_tx", lambda byte, board_id: text.append(byte))
    engine.on("power_changed", lambda: heard.append("power"))
    fill(engine, {"b": ("button", {}), "l": ("led", {}), "r": ("resistor", {"ohms": 330}), "p": ("pot", {"percent": 50.0})},
         [(V, ("l", "A")), (("l", "K"), ("r", "1")), (("r", "2"), ("b", "P")), (("p", "1"), G), (("p", "3"), V), (("p", "2"), (MCU, 14))]
         if "3" in create_part("pot", "p").terminals() else [(V, ("l", "A")), (("l", "K"), ("r", "1")), (("r", "2"), ("b", "P"))])
    engine.load_firmware(SKETCHES / "eeprom.hex", start=False)
    assert not engine.away
    engine.set_slider("p", "percent", 30.0)
    play(engine)
    assert engine.parts["p"].props["percent"] == 30.0, "what somebody does just before Play counts"
    assert engine.away and engine.running and engine.powered(MCU) and "power" in heard
    pid = engine._link.pid
    wait(engine, lambda: b"\n" in text)
    assert text.startswith(b"42 7 255 123456789 "), text
    engine.press("b", True)
    took = wait(engine, lambda: engine.parts["b"].is_down)
    assert took < .1, f"a button takes {took * 1000:.0f} ms"
    wait(engine, lambda: next(iter(engine.parts["l"].glow.values())).seen > .1)
    wait(engine, lambda: engine.measure().part("l").amps > .001)
    engine.press("b", False)
    wait(engine, lambda: not engine.parts["b"].is_down)
    engine.set_slider("p", "percent", 20.0)
    engine.change_part("r", {"ohms": 1000.0})
    assert engine.parts["r"].props["ohms"] == 1000.0
    wait(engine, lambda: engine.parts["p"].props["percent"] == 20.0)

    engine.start(set())  # Pause
    engine.paced(1.0, False)
    before = engine.cpu_cycles()
    time.sleep(.05)
    engine.look()
    time.sleep(.05)
    engine.look()
    assert engine.cpu_cycles() == before and engine.live and not engine.running
    engine.start({MCU})
    engine.paced(1.0, True)
    wait(engine, lambda: engine.cpu_cycles() > before)

    engine.load_firmware(SKETCHES / "io.hex", start=False, board_id=MCU)  # an upload while it runs
    engine.start({MCU})
    assert engine.away and engine.running and Path(engine.firmware_path).name == "io.hex"
    engine.set_live(False)
    engine.reset()
    assert not engine.away and not engine.live and not engine.running and engine.cpu_cycles() == 0
    assert not engine.powered(MCU) and engine.parts["r"].props["ohms"] == 1000.0 and engine.parts["p"].props["percent"] == 20.0
    other = SimulatorEngine()
    other.load_firmware(SKETCHES / "io.hex")
    assert engine.unos[MCU].flash == other.unos[MCU].flash and engine.machine.cpu.cycles == 0
    engine.set_wires(engine.wires[1:])
    engine.remove_part("p")
    play(engine)
    assert engine.away and engine._link.pid == pid, "the next Play takes the same process"
    engine.close()
    assert wait(engine, lambda: gone(pid)) < 2


def test_blinking() -> None:
    """The digits of a display that take turns all stay lit in a paused circuit, except for the one that loses its wire."""
    wires = [wire for uid, pin in (("a", 15), ("b", 16)) for wire in (((MCU, pin), (f"r{uid}", "1")), ((f"r{uid}", "2"), (uid, "A")), ((uid, "K"), G))]
    engine = fill(SimulatorEngine(), {"a": ("led", {}), "b": ("led", {}), "ra": ("resistor", {"ohms": 330.0}), "rb": ("resistor", {"ohms": 330.0})}, wires)
    engine.load_firmware(SKETCHES / "eeprom.hex")
    engine.set_live(True)
    engine.start()
    for turn in range(200):
        for pin in 15, 16:
            engine.hub.mcu_update(pin, mode="out", level=(turn + pin) % 2)
        engine.run_slice(16_000)
    engine.start(set())

    def seen() -> list:
        for part in engine.parts.values():
            if hasattr(part, "sample_light"):
                part.sample_light(engine.cpu_cycles())
        return [round(engine.parts[uid].glow["A"].seen, 3) if uid in engine.parts else None for uid in "abc"]

    a, b, _ = seen()
    assert .3 < a / engine.parts["a"].glow["A"].past[0][-1][1] < .7 if engine.parts["a"].brightness else .1 < a < .9, a
    engine.add_part(create_part("led", "c"))
    engine.set_wires([*wires, (("ra", "2"), ("c", "A"))])
    assert seen() == [a, b, 0.0]
    engine.change_part("rb", {"ohms": 331.0})
    engine.remove_part("c")
    assert seen()[0] == a
    engine.set_wires(wires[1:])
    assert seen()[0] == 0.0 < b, "without its wire it is dark at once, also in a moment in which it is off anyway"
    engine.set_wires(wires)
    engine.start()
    engine.run_slice(16_000)
    assert engine.running


def test_change_while_paused() -> None:
    """A person changes the paused circuit in its own process: the rest stays, Play goes on, and Stop still ends it."""
    engine = fill(OwnCoreEngine(usb_power=False), {
        "l": ("led", {}), "r": ("resistor", {"ohms": 330.0}), "slow": ("resistor", {"ohms": 100_000.0}), "c": ("capacitor-electrolytic", {}),
        "b": ("battery-9v", {}), "bulb": ("resistor", {"ohms": 90.0}), "m": ("dc-motor", {}), "s": ("servo", {}), "k": ("button", {}),
        "ff": ("ic-74hc74", {}), "lcd": ("lcd-i2c", {}), "pot": ("pot", {"percent": 30.0})},
        [((MCU, 13), ("r", "1")), (("r", "2"), ("l", "A")), (("l", "K"), G), (V, ("slow", "1")), (("slow", "2"), ("c", "+")), (("c", "-"), G),
         (("b", "V+"), ("bulb", "1")), (("bulb", "2"), ("b", "GND")), (V, ("m", "M+")), (("m", "M-"), G), (V, ("s", "VCC")), (("s", "GND"), G),
         ((MCU, 9), ("s", "SIG")), (V, ("ff", "VCC")), (G, ("ff", "GND")), (V, ("lcd", "VCC")), (G, ("lcd", "GND"))])
    ends = [end for pair in engine.wires for end in pair if end[0] in engine.parts]
    assert all(pin in engine.parts[uid].terminals() for uid, pin in ends), ends
    engine.load_firmware(SKETCHES / "parts.hex", start=False)
    play(engine)
    pid = engine._link.pid
    wait(engine, lambda: engine.parts["c"].volts > .2 and engine.parts["m"].rpm > 100)
    engine.start(set())  # Pause
    engine.paced(1.0, False)
    engine.look()
    turns = engine.parts["m"].rpm
    kept, cycles, wires = list(engine.parts), engine.cpu_cycles(), list(engine.wires)
    before = {uid: memory(engine, uid) for uid in kept}

    def still(what, *but):
        time.sleep(.02)
        engine.look()
        assert engine.away and engine._link.pid == pid and not engine.running and engine.cpu_cycles() == cycles, what
        assert list(engine.parts)[:len(kept)] == kept, what
        for uid in kept:
            assert uid in but or not (other := changes(before[uid], memory(engine, uid))), (what, uid, other)

    still("nothing")
    for kind in CATALOG:
        engine.add_part(create_part(kind, "new"))
        assert set(engine.parts["new"].terminals()) <= {pin for uid, pin in engine.hub.term_net if uid == "new"}, kind
        still(("added", kind))
        engine.remove_part("new")
        assert "new" not in engine.parts and "new" not in engine.hub.part_branches, kind
    still("all of them are gone")
    engine.add_part(create_part("led", "new-l"))
    engine.add_part(create_part("resistor", "new-r", {"ohms": 1000.0}))
    engine.set_wires([*wires, (V, ("new-r", "1")), (("new-r", "2"), ("new-l", "A")), (("new-l", "K"), G)])
    wait(engine, lambda: engine.measure().part("new-l").amps > .002)
    still("a new LED")
    engine.change_part("new-r", {"ohms": 500.0})
    wait(engine, lambda: engine.measure().part("new-l").amps > .004)
    still("another resistor")
    engine.configure_boards({MCU: "uno", "two": "uno", "esp": "esp32s3"})
    engine.set_wires([*engine.wires, (("two", "GND"), G)] if ("two", "GND") in engine.hub.term_net else engine.wires)
    still("two more boards")
    engine.configure_boards({MCU: "uno", "two": "attiny85"})
    still("one of them is another")
    engine.set_wires([wire for wire in engine.wires if ("m", "M+") not in wire])
    still("the motor has no wire", "m")
    engine.set_wires([*engine.wires, (V, ("m", "M+"))])
    assert engine.parts["m"].rpm == turns > 100, "its axle still turns as fast"
    engine.remove_part("new-l")
    charge = engine.parts["c"].volts
    engine.start({MCU})
    engine.paced(1.0, True)
    wait(engine, lambda: engine.cpu_cycles() > cycles + 1_000_000)
    assert engine.parts["c"].volts >= charge > .2, "it charges on from where it was"
    engine.set_live(False)
    engine.reset()
    assert not engine.away and list(engine.parts) == [*kept, "new-r"] and engine.unos.keys() == {MCU, "two"}
    assert type(engine.unos["two"].light) is type(SimulatorEngine().unos[MCU].light) and engine.unos["two"].machine is None
    engine.close()


def test_serial_between_boards() -> None:
    """Stop comes in the middle of a byte from one Uno to the other, whose programs came while the circuit ran."""
    engine, heard, other = OwnCoreEngine(usb_power=False), bytearray(), "uno-2"
    engine.on("line_byte", lambda byte, board_id, uart: heard.append(byte))
    engine.set_live(False)
    engine.replace_circuit([], [((MCU, 12), G), ((MCU, 5), (MCU, (other, 0))), (G, (MCU, (other, "GND")))], board_keys={MCU: "uno", other: "uno"})
    engine.set_serial_lines({}, {(other, 0): ((other, 0), 9600, (5,))})
    for turn in range(7):
        engine.set_live(True)
        engine.paced(1.0, True)
        engine.set_usb_power({MCU, other})
        if turn in (0, 3, 5):
            for uid, uno in engine.unos.items():
                if turn:
                    engine.unload_firmware(uid)
                engine.load_firmware(SKETCHES / "pair.hex", start=False, board_id=uid)
        engine.start()
        assert engine.away and engine.running, turn
        heard.clear()
        wait(engine, lambda: b"ping\r\n" in heard)
        # At 9600 baud every other moment is within a byte.
        wait(engine, lambda: engine.hub.mcu[5]["mode"] == "out" and engine.hub.nets[engine.hub.term_net[MCU, (other, 0)]].level)
        if turn == 5:  # and the same when the process ends by itself
            engine._link._process.kill()
            wait(engine, lambda: not engine.away)
        engine.stop()
        engine.set_live(False)
        assert not engine.away and not engine.live and all(uno.machine is not None for uno in engine.unos.values()), turn
        assert all(reader.bit is None for reader in engine._readers.values()), "the line rests after Stop"
        engine.reset()
        assert engine.cpu_cycles() == 0
    engine.close()


def test_attiny() -> None:
    """An ATtiny answers an Uno. Its program is kept without the empty end of its memory, and Play and Stop need a whole chip."""
    engine, heard, tiny = OwnCoreEngine(usb_power=False), bytearray(), "tiny"
    engine.on("line_byte", lambda byte, board_id, uart: heard.append(byte))
    engine.set_live(False)
    engine.replace_circuit([], [((MCU, 12), G), (V, (MCU, (tiny, "5V"))), (G, (MCU, (tiny, "GND"))), ((MCU, 5), (MCU, (tiny, 1))), ((MCU, 0), (MCU, (tiny, 0)))],
                           board_keys={MCU: "uno", tiny: "attiny85"})
    engine.set_serial_lines({}, {0: ((MCU, 0), 9600, ((tiny, 0),))})
    engine.load_firmware(SKETCHES / "pair.hex", start=False)
    program = bytes(load_firmware(SKETCHES / "tiny85.hex", 8192)[0]).rstrip(b"\xff")
    for turn in range(3):
        play(engine)
        assert engine.away, f"Play {turn} left the circuit in the window"
        if not turn:
            engine.set_flash(tiny, program)
        engine.start()
        heard.clear()
        wait(engine, lambda: b"q" in heard)  # it answers "ping" with the next letter, and misses what comes while it sends
        wait(engine, lambda: engine.hub.mcu[tiny, 0]["mode"] == "out" and engine.hub.nets[engine.hub.term_net[MCU, 0]].level)
        engine.stop()
        engine.set_live(False)
        assert not engine.away and not engine.live and engine.unos[tiny].flash == program, turn
        assert engine.unos[tiny].machine is not None and engine._readers[0].bit is None, turn
        engine.reset()
    engine.close()


def test_memories() -> None:
    """The EEPROM of a board and the card of an SD module outlast Stop, and the card's file is free then."""
    with TemporaryDirectory(ignore_cleanup_errors=True) as place:
        engine = OwnCoreEngine(usb_power=False)
        engine.files, text = PartFiles(lambda: Path(place)), bytearray()
        engine.on("serial_tx", lambda byte, board_id: text.append(byte))
        lines = {"CS": 10, "SCK": 13, "MOSI": 11, "MISO": 12}
        fill(engine, {"s": ("sd-card", {})}, [(V, ("s", "VCC")), (G, ("s", "GND")), *(((MCU, pin), ("s", name)) for name, pin in lines.items())])
        engine.load_firmware(SKETCHES / "sd_card.hex", start=False)
        for starts in 1, 2:
            text.clear()
            play(engine)
            wait(engine, lambda: b"done" in text or b"no card" in text, 20)
            assert f"starts {starts} bytes 2048 wrong 0".encode() in text, text
            card = engine.parts["s"].state()
            assert card["card"] and card["writes"] and Path(card["file"]).parent.parent.parent == Path(place), card
            engine.set_live(False)
            engine.reset()
            assert not engine.parts["s"].state()["card"]
        engine.load_firmware(SKETCHES / "eeprom.hex", start=False)
        play(engine)
        time.sleep(.3)
        engine.set_live(False)
        assert engine.machine.eeprom.mem[3:6] == b"\x2a\x07\xff"
        engine.close()


def test_speed_and_limits() -> None:
    """The circuit keeps to the clock, also at another speed, and a part that burns out is told and mended."""
    engine = fill(OwnCoreEngine(usb_power=False), {"l": ("led", {})}, [(V, ("l", "A")), (G, ("l", "K"))])
    engine.load_firmware(SKETCHES / "io.hex", start=False)
    play(engine)
    for speed in 1.0, .25:
        engine.paced(speed, True)
        time.sleep(.1)
        engine._call("refresh_power")
        cycles, began = engine.cpu_cycles(), time.monotonic()
        time.sleep(.5)
        engine._call("refresh_power")
        rate = (engine.cpu_cycles() - cycles) / engine.freq / (time.monotonic() - began)
        assert abs(rate / speed - 1) < .15, (speed, rate)
    engine.paced(1.0, True)
    assert "l" in engine.alerts
    wait(engine, lambda: engine.parts["l"].broken, 10)
    assert engine.stress_alerts["l"][2]
    engine.reset()
    assert not engine.parts["l"].broken
    engine.close()


def test_lost() -> None:
    """A process that ends or hangs is noticed. The circuit comes home, the reason is told once, and Play works again."""
    engine, lost = fill(OwnCoreEngine(usb_power=False), {"l": ("led", {})}, []), []
    engine.on("circuit_lost", lambda reason: lost.append(reason))
    engine.load_firmware(SKETCHES / "io.hex", start=False)
    play(engine)
    engine._link._process.kill()
    wait(engine, lambda: lost)
    assert not engine.away and not engine.live and not engine.running and len(lost) == 1
    play(engine)
    assert engine.away
    pid, silent = engine._link.pid, own_core.SILENT
    own_core.SILENT = .5
    try:
        engine._link.tell("wait_for_ever")  # no such function, so nothing happens
        time.sleep(.1)
        engine.look()
        assert engine.away
        engine._link.tell("run_slice", 10 ** 15)
        wait(engine, lambda: len(lost) == 2)
    finally:
        own_core.SILENT = silent
    assert not engine.away and wait(engine, lambda: gone(pid)) < 2
    play(engine)
    assert engine.away and engine.running
    engine._link.tell("add_scheduled", "l", engine.cpu_cycles() + 1000, partial(divmod, 1, 0))
    wait(engine, lambda: len(lost) == 3)
    assert "ZeroDivisionError" in lost[2] and not engine.away
    play(engine)
    engine._link._process.kill()  # and it may be a call that finds it gone
    time.sleep(.1)
    engine.reset()
    assert not engine.away and len(lost) == 4
    engine.close()


def test_window_gone() -> None:
    """It ends with the window's program, however that ends."""
    window = subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "--window"], stdout=subprocess.PIPE, text=True)
    pid = int(window.stdout.readline())
    assert not gone(pid)
    window.kill()
    window.wait()
    window.stdout.close()
    ends = time.monotonic() + 5
    while not gone(pid):
        assert time.monotonic() < ends, "it stays behind"
        time.sleep(.02)


def _window() -> None:
    engine = fill(OwnCoreEngine(usb_power=False), {"l": ("led", {})}, [])
    engine.load_firmware(SKETCHES / "io.hex", start=False)
    play(engine)
    print(engine._link.pid, flush=True)
    time.sleep(60)


def test_chain() -> None:
    """Two NeoPixels in a row know each other, and the picture for an ESP32's pixels reaches both of them."""
    engine = OwnCoreEngine(usb_power=False)
    engine.set_live(False)
    engine.replace_circuit([create_part("neopixel", "a"), create_part("neopixel-strip-8", "b")],
                           [((MCU, 16), ("a", "DIN")), (("a", "DOUT"), ("b", "DIN")), *((end, (uid, pin)) for uid in "ab" for end, pin in (
                               ((MCU, "5V"), "VCC"), ((MCU, "GND"), "GND")))], board_keys={MCU: "esp32"})
    engine.set_usb_power({MCU})
    for _ in range(2):
        play(engine)
        clock = itertools.count(1_000_000, 1_000_000)  # its emulator moves the circuit's time
        wait(engine, lambda: engine.sample_esp(MCU, (next(clock), 0, 0, 0, 0, {}), {16: bytes(range(1, 10))}, lambda drive: None)
             and engine.parts["b"].colors[:6] == bytes(range(4, 10)))
        assert engine.parts["a"].colors == bytes((1, 2, 3)) and engine.away
        engine._link._process.kill()  # and the window's program goes on when that process is gone at such a moment
        time.sleep(.1)
        engine._sampling.clear()  # as after an answer
        assert not engine.sample_esp(MCU, (0, 0, 0, 0, 0, {}), {}, lambda drive: None) and not engine.away
    engine.close()


def test_small_frames() -> None:
    """Four oscilloscopes beside an AC supply remember a lot, and the window gets only what is in their pictures."""
    parts, wires = {"ac": ("ac-supply", {})}, [(("ac", "GND"), G)]
    for uid in "abcd":
        parts[uid] = "oscilloscope", {}
        wires += [(("ac", "V~"), (uid, "CH1")), (("ac", "V~"), (uid, "CH2")), (G, (uid, "GND"))]
    engine = fill(SimulatorEngine(), parts, wires)
    engine.load_firmware(SKETCHES / "io.hex")
    engine.set_live(True)
    watcher, sizes = Watcher(engine), []
    for _ in range(30):
        engine.run_slice(800_000)
        watcher._later.clear()
        sizes.append(len(pickle.dumps(watcher.frame(), 5)))
    assert len(engine.parts["a"]._seen["CH1"]) > 1000 and max(sizes[10:]) < 60_000, sizes


def test_events() -> None:
    """Play tells the window the same as without a process, and not that every board got its power anew."""
    told = []
    for kind in SimulatorEngine, OwnCoreEngine:
        for boards in (), {MCU}:
            engine = fill(kind(usb_power=False), {"l": ("led", {})}, [(V, ("l", "A"))])
            engine.set_usb_power(boards)
            heard = []
            engine.on("power_changed", lambda: heard.append("power"))
            engine.set_live(True)
            told.append(heard)
            engine.close()
    assert told[:2] == told[2:], told


def test_without() -> None:
    """Where the process does not start, the circuit runs in the window's own program."""
    program, own_core.PROGRAM = own_core.PROGRAM, Path("not there.py")
    try:
        engine = fill(OwnCoreEngine(usb_power=False), {"l": ("led", {})}, [])
        engine.load_firmware(SKETCHES / "io.hex", start=False)
        play(engine)
        assert engine.live and engine.running and not engine.away
        engine.run_slice(100_000)
        assert engine.cpu_cycles() >= 100_000
    finally:
        own_core.PROGRAM = program
    assert Seen().board(MCU) == (NOTHING, NOTHING)


if __name__ == "__main__":
    if "--window" in sys.argv:
        _window()
    for name, test in [(name, test) for name, test in globals().items() if name.startswith("test_")]:
        if not sys.argv[1:] or name.removeprefix("test_") in sys.argv[1:]:
            began = time.monotonic()
            test()
            print(f"ok {name} ({time.monotonic() - began:.1f} s)", flush=True)
